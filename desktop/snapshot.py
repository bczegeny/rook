"""Snapshot and restore, stage 1: relay.py snapshot FILE and relay.py restore FILE, a local file encrypted with age.

A snapshot packs a manifest of named files, never a whole folder, so a file added later is not packed by accident.
Each entry has a class: data, text the agent reads, or executable content (skills, plugins and job scripts). The
mailbox is copied with SQLite's backup API, under the work list's and the jobs' locks, so the databases, the work list
and the jobs show one moment. It never packs sign-ins, the device
database, the machine routes, the search index, virtual environments, models, the live checkout or the runtime folder.

A restore takes rook.lock, so Rook cannot run during it. It checks every path, class, size and hash against the
manifest before it writes anything. It writes into a staging folder, keeps a copy of all it will replace, switches,
verifies, and only then removes the copy. Executable content is restored only with --include-executable. Restored
jobs come back paused, overdue timers are listed and dropped, not fired, and unsettled sends are marked unknown.

Standard library only, plus the optional age tool (ROOK_AGE_BIN names another). Check it with
scripts/release-checks snapshot.
"""
import argparse
from contextlib import ExitStack, redirect_stdout
from dataclasses import asdict, dataclass
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid

import desk
import jobs
import journal
import work

VERSION = 1
CLASSES = ("data", "text", "executable")
AGE_MAGIC = (b"age-encryption.org/", b"-----BEGIN AGE ENCRYPTED FILE-----")
DATA = {("state", "mailbox.db"), ("state", "work.json"), ("state", "dark.json")}
TEXT = {("config", "settings.json"), ("config", "personality.md"), ("config", "model-preferences.md"),
        ("config", "AGENTS.md"), ("state", "reflection/brief.md"), ("state", "reflection/ledger.md")}
# The only top folders a pack walks into, per area. Everything else in an area is a named file or is left out.
WALK = {"config": {"skills", "plugins"}, "state": {"jobs", "reflection"}, "data": {"memory"}}
# Never packed and never written, wherever they sit: the device database, machine routes and the search index.
NEVER = {"devices.db", "machines.json", "recall.db", "search.db"}
SKIP_PARTS = {".git", ".venv", "venv", "__pycache__", "node_modules"}  # Environments and caches inside a plugin.
STATE_CLOCK = ("mailbox.db", "mailbox.db-wal", "work.json")  # The files whose mtime dates the local state.
MACHINE_BOUND = ("agent", "agent_model", "medium_voice_url", "talk_keys", "recogniser_model")


class SnapshotError(Exception):
    """A snapshot or restore that stopped. Its message is for the owner."""


@dataclass(frozen=True)
class Entry:
    name: str  # area/relpath, the file's name in the pack.
    area: str  # config, state or data: the rook folder under that XDG folder.
    relpath: str
    cls: str  # data, text or executable.
    sha256: str
    size: int
    mode: int


@dataclass(frozen=True)
class Manifest:
    version: int
    snapshot_id: str
    machine_id: str
    created_at: float
    state_mtime: float
    entries: tuple


def areas():
    return {"config": desk.config_dir() / "rook", "state": desk.state_dir() / "rook", "data": desk.data_dir() / "rook"}


def safe_relpath(text):
    """text as a strictly relative path with no empty, . or .. part, no never-packed name and no environment folder,
    or None."""
    if not isinstance(text, str) or not text or "\\" in text or "\0" in text or text.startswith("/"):
        return None
    if desk.IS_WINDOWS and ":" in text:
        return None
    parts = text.split("/")
    if any(part in ("", ".", "..") for part in parts) or NEVER & set(parts) or SKIP_PARTS & set(parts):
        return None
    return PurePosixPath(text)


def classify(area, rel):
    """The class of the file at area/rel, or None when the manifest never holds it."""
    parts, key = rel.parts, (area, rel.as_posix())
    if key in DATA:
        return "data"
    if key in TEXT:
        return "text"
    if area == "state" and len(parts) == 3 and parts[0] == "jobs" and jobs.NAME.fullmatch(parts[1]):
        return {"job.json": "data", "run": "executable"}.get(parts[2])
    if area == "data" and parts[0] == "memory" and len(parts) > 1 and rel.suffix == ".md":
        return "text"
    if area == "config" and parts[0] in ("skills", "plugins") and len(parts) > 1:
        return "executable"
    return None


def machine_id():
    """This machine's id, made once and kept private in the state folder."""
    path = areas()["state"] / "machine-id"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        return str(uuid.UUID(path.read_text().strip()))
    except FileNotFoundError:
        pass
    except ValueError:
        raise SnapshotError(f"{path} does not hold a machine id. Remove it, and a new one is made.") from None
    made = str(uuid.uuid4())
    try:
        with os.fdopen(desk.open_file(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
            file.write(made + "\n")
    except FileExistsError:  # Another command made it first.
        return machine_id()
    return made


def state_mtime():
    state = areas()["state"]
    return max((p.stat().st_mtime for p in (state / name for name in STATE_CLOCK) if p.exists()), default=0.0)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def lock(stack, path, wait=True):
    """Hold an flock on path for the life of stack. False when wait is False and another process holds it."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = desk.open_file(path, os.O_WRONLY | os.O_CREAT, 0o600)
    stack.callback(os.close, fd)
    try:
        desk.lock_file(fd, wait=wait)
    except BlockingIOError:
        return False
    return True


def rook_lock():
    """rook.lock, the lock a running Rook holds, as rook.py names it."""
    desk.ensure_dir(desk.runtime_dir())
    return desk.runtime_dir() / "rook.lock"


def db_copy(path, scratch):
    """The mailbox's bytes at one moment, through SQLite's backup API, never a raw copy of a live WAL file."""
    target = Path(scratch) / "mailbox.db"
    source = sqlite3.connect(str(path), timeout=10)
    try:
        copy = sqlite3.connect(str(target))
        try:
            source.backup(copy)
        finally:
            copy.close()
    finally:
        source.close()
    return target.read_bytes()


def gather(scratch):
    """Every file the manifest names, as (area, relpath, class, bytes, mode)."""
    found = []
    for area, root in areas().items():
        if not root.is_dir():
            continue
        for folder, dirs, files in os.walk(root):
            here = Path(folder)
            if desk.IS_WINDOWS:
                desk.reject_reparse(here)
            dirs[:] = sorted(d for d in dirs if not (here / d).is_symlink() and d not in SKIP_PARTS
                             and (here != root or d in WALK[area]))
            for name in sorted(files):
                path = here / name
                rel = safe_relpath(path.relative_to(root).as_posix())
                if rel is None or path.is_symlink() or not path.is_file() or not (cls := classify(area, rel)):
                    continue
                if desk.IS_WINDOWS:
                    desk.reject_reparse(path)
                data = db_copy(path, scratch) if (area, rel.as_posix()) == ("state", "mailbox.db") else path.read_bytes()
                found.append((area, rel.as_posix(), cls, data, path.stat().st_mode & 0o777))
    return found


def pack(manifest, blobs):
    """A tar of manifest.json and files/NAME for each entry, with no owner name or time of its own."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for name, data in [("manifest.json", json.dumps(manifest, indent=1).encode())] + \
                          [(f"files/{name}", data) for name, data in blobs.items()]:
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o600
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def age_bin():
    found = os.environ.get("ROOK_AGE_BIN") or shutil.which("age")
    if not found:
        raise SnapshotError("A snapshot is encrypted with age, which is not installed. Install age "
                            "(https://age-encryption.org) and run this again.")
    return found


def snapshot(path, recipients=(), plain=False):
    """Write the snapshot to path, encrypted to recipients, or with a passphrase when there are none. Return the
    manifest."""
    path = Path(path)
    if path.exists():
        raise SnapshotError(f"{path} exists. Give a new file name.")
    age = None if plain else age_bin()
    state = areas()["state"]
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with ExitStack() as stack:
        # Not rook.lock: a Rook that starts mid-pack would find it held and stay down. The backup API, the work list's
        # lock and the jobs' lock give one moment whether Rook runs or not.
        lock(stack, work.worklist().with_suffix(".lock"))
        lock(stack, jobs.root() / ".lock")
        created = time.time()
        scratch = stack.enter_context(tempfile.TemporaryDirectory(dir=state, prefix=".snapshot-"))
        found = gather(scratch)
        # After the backup: its connection's close can checkpoint the WAL, which moves the mailbox's mtime on.
        # ponytail: a Rook write between the backup and this read counts as packed; later writes still count as newer.
        clock = state_mtime()
    entries = tuple(Entry(f"{area}/{rel}", area, rel, cls, sha256(data), len(data), mode)
                    for area, rel, cls, data, mode in found)
    manifest = Manifest(VERSION, str(uuid.uuid4()), machine_id(), created, clock, entries)
    blob = pack(asdict(manifest), {entry.name: item[3] for entry, item in zip(entries, found)})
    temp = path.with_name(f".{path.name}.part")
    temp.unlink(missing_ok=True)
    try:
        if plain:
            with os.fdopen(desk.open_file(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
                file.write(blob)
        else:
            if any(not isinstance(r, str) or not r or r.startswith("-") for r in recipients):
                raise SnapshotError("An age recipient must not be empty or start with '-'.")
            keys = [arg for r in recipients for arg in ("-r", r)] or ["-p"]
            done = subprocess.run([age, *keys, "-o", os.path.abspath(temp)], input=blob, stdout=subprocess.DEVNULL,
                                  **desk.subprocess_kwargs())
            if done.returncode:
                raise SnapshotError(f"age stopped with exit {done.returncode}, so no snapshot was written.")
            desk.ensure_private_file(temp)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    return manifest


def open_snapshot(path, identity=None, plain=False):
    """The manifest and each entry's bytes, every one checked. Raise SnapshotError on anything else in the file."""
    raw = Path(path).read_bytes()
    if raw.startswith(AGE_MAGIC):
        keys = ["-i", os.path.abspath(identity)] if identity else []
        done = subprocess.run([age_bin(), "-d", *keys, "--", os.path.abspath(path)], stdout=subprocess.PIPE,
                              **desk.subprocess_kwargs())
        if done.returncode:
            raise SnapshotError(f"age could not decrypt {path} (exit {done.returncode}). Nothing was changed.")
        raw = done.stdout
    elif not plain:
        raise SnapshotError(f"{path} is not an age file. Nothing was changed.")
    try:
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as tar:
            members = tar.getmembers()
            if len({m.name for m in members}) != len(members) or any(not m.isfile() for m in members):
                raise SnapshotError("The snapshot holds a link, a folder or a repeated name. Nothing was changed.")
            blobs = {m.name: tar.extractfile(m).read() for m in members}
        data = json.loads(blobs.pop("manifest.json"))
        if data.get("version") != VERSION:
            raise SnapshotError(f"The snapshot's version is {data.get('version')!r}; this Rook reads {VERSION}.")
        entries = tuple(Entry(**entry) for entry in data["entries"])
        manifest = Manifest(**{**data, "entries": entries})
        uuid.UUID(manifest.snapshot_id), uuid.UUID(manifest.machine_id)
        if not all(isinstance(t, (int, float)) for t in (manifest.created_at, manifest.state_mtime)):
            raise ValueError("times")
    except SnapshotError:
        raise
    except (tarfile.TarError, KeyError, TypeError, ValueError, AttributeError) as error:
        raise SnapshotError(f"The snapshot cannot be read ({type(error).__name__}). Nothing was changed.") from None
    files = {}
    for entry in entries:
        rel = safe_relpath(entry.relpath)
        data = blobs.pop(f"files/{entry.name}", None)
        if (rel is None or not isinstance(entry.area, str) or entry.area not in WALK or entry.name != f"{entry.area}/{entry.relpath}"
                or entry.cls not in CLASSES or classify(entry.area, rel) != entry.cls or entry.name in files
                or not isinstance(entry.mode, int) or data is None or len(data) != entry.size
                or sha256(data) != entry.sha256):
            raise SnapshotError(f"The snapshot's entry {entry.name!r} fails its check. Nothing was changed.")
        files[entry.name] = data
    if blobs:
        raise SnapshotError(f"The snapshot holds files its manifest does not name: {sorted(blobs)[:3]}. "
                            "Nothing was changed.")
    return manifest, files


def target(entry):
    """Where entry goes. Refuse a symlink anywhere under the area's folder, so no write leaves it."""
    path = areas()[entry.area]
    for part in PurePosixPath(entry.relpath).parts:
        path = path / part
        if desk.IS_WINDOWS:
            desk.reject_reparse(path)
        if path.is_symlink():
            raise SnapshotError(f"{path} is a symlink, so the restore will not write through it. Nothing was changed.")
    return path


def settle_mailbox(path, now):
    """Drop the overdue timers and move overdue repeats on, so none fires on start, and mark unsettled sends
    unknown. Return a line for each overdue timer."""
    lines = []
    conn = sqlite3.connect(str(path))
    try:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        with conn:
            if "timers" in tables:
                for timer_id, label, due in conn.execute("SELECT id, label, due FROM timers WHERE due < ? ORDER BY due",
                                                         (now,)).fetchall():
                    lines.append(f"Overdue timer {timer_id} ({label or 'no label'}), due "
                                 f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(due))}: dropped, not fired.")
                conn.execute("DELETE FROM timers WHERE due < ?", (now,))
            if "timer_repeats" in tables:
                for repeat_id, label, rule, tz, due in conn.execute(
                        "SELECT id, label, rule, tz, next_due FROM timer_repeats WHERE active = 1 AND next_due < ?",
                        (now,)).fetchall():
                    lines.append(f"Overdue repeat {repeat_id} ({label or 'no label'}): moved to its next time.")
                    conn.execute("UPDATE timer_repeats SET next_due = ? WHERE id = ?",
                                 (journal.repeat_due(rule, tz, now, due), repeat_id))
            if "sends" in tables:
                count = conn.execute("UPDATE sends SET outcome = 'unknown', settled = ?, brief = NULL "
                                     "WHERE outcome IS NULL", (now,)).rowcount
                if count:
                    lines.append(f"{count} unsettled send(s) marked unknown: the snapshot cannot tell if they landed.")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    return lines


def pause_job(data):
    """A restored job's record, paused so it never starts on its own. A done job stays done."""
    record = json.loads(data)
    if isinstance(record, dict) and record.get("state") != "done":
        record.update(state="paused", pause_reason="restored")
    return (json.dumps(record, indent=1) + "\n").encode()


def restore(path, include_executable=False, force=False, identity=None, plain=False):
    """Restore the snapshot at path over this machine's Rook folders. Return the lines to print."""
    with ExitStack() as stack:
        if not lock(stack, rook_lock(), wait=False):
            raise SnapshotError("Rook is running. Stop Rook first, then restore. Nothing was changed.")
        lock(stack, work.worklist().with_suffix(".lock"))  # relay.py work and job commands wait for the restore.
        lock(stack, jobs.root() / ".lock")
        manifest, files = open_snapshot(path, identity, plain)
        lines, now = [], time.time()
        if manifest.machine_id == machine_id():
            if state_mtime() > max(manifest.created_at, manifest.state_mtime) and not force:
                raise SnapshotError("This machine's state is newer than the snapshot. Pass --force to replace it. "
                                    "Nothing was changed.")
        else:
            lines.append("This snapshot comes from another machine. Paired phones must pair again here.")
        chosen = []
        for entry in manifest.entries:
            if entry.cls == "executable":
                lines.append(f"Executable: {entry.name}" + ("" if include_executable else
                                                            " (skipped; pass --include-executable to restore it)"))
                if not include_executable:
                    continue
            chosen.append((entry, target(entry)))
        state = areas()["state"]
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        work_dir = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=state, prefix=".restore-")))
        if desk.IS_WINDOWS:
            desk.ensure_dir(work_dir)
        stage, saved = work_dir / "stage", work_dir / "backup"
        stage.mkdir()
        saved.mkdir()
        expected = []  # (entry, place, staged file, sha256 of what lands)
        for index, (entry, place) in enumerate(chosen):
            staged = stage / str(index)
            data = files[entry.name]
            if entry.area == "state" and PurePosixPath(entry.relpath).name == "job.json":
                data = pause_job(data)
            staged.write_bytes(data)
            if (entry.area, entry.relpath) == ("state", "mailbox.db"):
                lines += settle_mailbox(staged, now)
            staged.chmod(0o700 if entry.cls == "executable" and (entry.mode & 0o100) else 0o600)
            expected.append((entry, place, staged, sha256(staged.read_bytes())))
        # Keep a copy of all the restore replaces or removes: each target, and the mailbox's WAL side files, which
        # belong to the old file and would spoil the new one.
        kept = []  # (place, copy or None when nothing was there)
        sides = [place.with_name(place.name + s) for entry, place, *_ in expected
                 if (entry.area, entry.relpath) == ("state", "mailbox.db") for s in ("-wal", "-shm")]
        for place in [place for _, place, *_ in expected] + sides:
            copy = None
            if place.is_file():
                copy = saved / str(len(kept))
                shutil.copy2(place, copy)
            kept.append((place, copy))
        try:
            for side in sides:
                side.unlink(missing_ok=True)
            for _, place, staged, _ in expected:
                place.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                temp = place.with_name(f".{place.name}.restore")
                shutil.copy2(staged, temp)
                os.replace(temp, place)
            for entry, place, _, digest in expected:
                if sha256(place.read_bytes()) != digest:
                    raise SnapshotError(f"{place} did not verify after the switch.")
        except BaseException as error:
            try:
                for place, copy in kept:
                    if copy is None:
                        place.unlink(missing_ok=True)
                    else:
                        shutil.copy2(copy, place.with_name(f".{place.name}.restore"))
                        os.replace(place.with_name(f".{place.name}.restore"), place)
            except OSError:
                stack.pop_all()  # Keep the copies for the owner.
                raise SnapshotError(f"The restore failed ({error}) and putting the old files back failed too. The "
                                    f"old files are in {saved}.") from error
            if isinstance(error, SnapshotError) or not isinstance(error, Exception):
                raise
            raise SnapshotError(f"The restore failed ({type(error).__name__}: {error}). The old files are back.") \
                from error
    lines.append(f"Restored {len(expected)} file(s) from snapshot {manifest.snapshot_id}.")
    settings = files.get("config/settings.json")
    try:
        saved_settings = json.loads(settings) if settings else {}
    except ValueError:
        saved_settings = {}
    lines.append("Review these machine-bound settings:")
    lines += [f"  {key}: {json.dumps(saved_settings[key]) if key in saved_settings else '(not set)'}"
              for key in MACHINE_BOUND]
    return lines


def command(verb, argv):
    """relay.py snapshot FILE [-r RECIPIENT]... | relay.py restore FILE [--include-executable] [--force] [-i PATH]"""
    parser = argparse.ArgumentParser(prog=f"relay.py {verb}")
    parser.add_argument("file")
    parser.add_argument("--plain", action="store_true", help=argparse.SUPPRESS)  # Unencrypted, for local debugging.
    if verb == "snapshot":
        parser.add_argument("-r", "--recipient", action="append", default=[],
                            help="An age recipient. Without one, age asks for a passphrase.")
        parser.add_argument("-p", "--passphrase", action="store_true", help="Encrypt with a passphrase (the default).")
    else:
        parser.add_argument("-i", "--identity", help="An age identity file. Without one, age asks for the passphrase.")
        parser.add_argument("--include-executable", action="store_true", help="Restore skills, plugins and job scripts.")
        parser.add_argument("--force", action="store_true", help="Replace newer state on the machine that made it.")
    args = parser.parse_args(argv)
    try:
        if verb == "snapshot":
            made = snapshot(args.file, [] if args.passphrase else args.recipient, args.plain)
            counts = {cls: sum(e.cls == cls for e in made.entries) for cls in CLASSES}
            print(f"Wrote snapshot {made.snapshot_id} to {args.file}: "
                  + ", ".join(f"{n} {cls}" for cls, n in counts.items()) + ".")
        else:
            print("\n".join(restore(args.file, args.include_executable, args.force, args.identity, args.plain)))
    except (SnapshotError, OSError, ValueError, sqlite3.Error) as error:
        sys.exit(f"relay.py {verb}: {error}")


def check():
    """A snapshot and restore between two scratch folder sets, with a stub age that base64s its input."""
    desk.refuse_real_state()
    started = time.monotonic()
    with tempfile.TemporaryDirectory() as scratch:
        scratch = Path(scratch)

        def use(name):
            base = scratch / name
            for var, sub in (("HOME", "home"), ("XDG_STATE_HOME", "state"), ("XDG_CONFIG_HOME", "config"),
                             ("XDG_DATA_HOME", "data"), ("XDG_RUNTIME_DIR", "run")):
                (base / sub).mkdir(mode=0o700, parents=True, exist_ok=True)
                os.environ[var] = str(base / sub)
            return areas()

        def put(path, text, mode=0o600):
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            path.write_text(text)
            path.chmod(mode)

        def tree(base):
            return {str(p): p.read_bytes() for p in sorted((scratch / base).rglob("*")) if p.is_file()}

        age = scratch / "age"
        put(age, f"#!{sys.executable}\nimport base64, sys\na = sys.argv[1:]\nhead = b'age-encryption.org/v1\\n'\n"
                 "if '-d' in a:\n    data = open(a[-1], 'rb').read()\n    try:\n"
                 "        sys.stdout.buffer.write(base64.b64decode(data[len(head):], validate=True))\n"
                 "    except ValueError:\n        sys.exit(1)\n"
                 "else:\n    assert '-r' in a or '-p' in a\n"
                 "    open(a[a.index('-o') + 1], 'wb').write(head + base64.b64encode(sys.stdin.buffer.read()))\n", 0o700)
        os.environ["ROOK_AGE_BIN"] = str(age)

        a = use("a")
        now = time.time()
        record = journal.Journal().open()
        record.conn.close()
        conn = sqlite3.connect(str(a["state"] / "mailbox.db"))
        with conn:
            conn.executemany("INSERT INTO timers (id, label, due, kind, set_at) VALUES (?, ?, ?, 'plain', ?)",
                             [("1", "Old tea", now - 600, now - 900), ("2", "Later", now + 3600, now)])
            conn.execute("INSERT INTO sends (client, key, tool, at) VALUES ('rook', 'k1', 'send', ?)", (now,))
        conn.close()
        put(a["state"] / "work.json", '{"next_id": 1, "entries": []}')
        put(a["state"] / "dark.json", '{"since": 1, "until": null}')
        put(a["state"] / "jobs/ci/job.json", json.dumps({"name": "ci", "state": "running", "pause_reason": None}))
        put(a["state"] / "jobs/ci/run", "#!/bin/sh\nexit 0\n", 0o700)
        put(a["state"] / "jobs/ci/process.json", "{}")
        put(a["state"] / "reflection/brief.md", "Brief.\n")
        put(a["config"] / "settings.json", json.dumps({"agent": "claude", "talk_keys": ["KEY_RIGHTALT"]}))
        put(a["config"] / "personality.md", "Calm.\n")
        put(a["config"] / "skills/demo/SKILL.md", "A skill.\n")
        put(a["data"] / "memory/notes.md", "A note.\n")
        put(a["data"] / "memory/deep/more.md", "More.\n")
        put(a["data"] / "memory/incoming.jsonl", "{}\n")
        never = {"state/devices.db": a["state"] / "devices.db", "state/search.db": a["state"] / "search.db",
                 "config/machines.json": a["config"] / "machines.json", "data/venv": a["data"] / "venv/bin/python",
                 "data/recall.db": a["data"] / "recall.db", "run": scratch / "a/run/rook.sock"}
        for path in never.values():
            put(path, "never")
        (a["data"] / "memory/link.md").symlink_to(a["config"] / "personality.md")

        snap = scratch / "one.age"
        made = snapshot(snap, ["age1stub"])
        names = {e.name: e.cls for e in made.entries}
        assert snap.read_bytes().startswith(AGE_MAGIC[0]) and snap.stat().st_mode & 0o777 == 0o600
        assert names == {"config/personality.md": "text", "config/settings.json": "text",
                         "config/skills/demo/SKILL.md": "executable", "data/memory/deep/more.md": "text",
                         "data/memory/notes.md": "text", "state/dark.json": "data", "state/jobs/ci/job.json": "data",
                         "state/jobs/ci/run": "executable", "state/mailbox.db": "data",
                         "state/reflection/brief.md": "text", "state/work.json": "data"}, names
        try:
            snapshot(snap, ["age1stub"])
            raise AssertionError("a snapshot overwrote a file")
        except SnapshotError:
            pass

        b = use("b")
        put(b["state"] / "devices.db", "b-devices")
        put(b["config"] / "machines.json", "b-routes")
        out = restore(snap)
        text = "\n".join(out)
        assert "pair again" in text and "Old tea" in text and "Later" not in text, text
        assert "Executable: state/jobs/ci/run (skipped" in text and "agent: \"claude\"" in text, text
        assert "recogniser_model: (not set)" in text, text
        for name in ("work.json", "dark.json", "reflection/brief.md"):
            assert (b["state"] / name).read_bytes() == (a["state"] / name).read_bytes(), name
        assert (b["config"] / "personality.md").read_text() == "Calm.\n"
        assert (b["data"] / "memory/deep/more.md").read_text() == "More.\n"
        assert not (b["data"] / "memory/link.md").exists() and not (b["data"] / "memory/incoming.jsonl").exists()
        assert (b["state"] / "devices.db").read_text() == "b-devices"
        assert (b["config"] / "machines.json").read_text() == "b-routes"
        assert not (b["state"] / "search.db").exists() and not (b["data"] / "venv").exists()
        assert not (b["state"] / "jobs/ci/run").exists() and not (b["config"] / "skills").exists()
        job = json.loads((b["state"] / "jobs/ci/job.json").read_text())
        assert job["state"] == "paused" and job["pause_reason"] == "restored", job
        conn = sqlite3.connect(str(b["state"] / "mailbox.db"))
        assert [r[0] for r in conn.execute("SELECT id FROM timers")] == ["2"]
        assert conn.execute("SELECT outcome FROM sends").fetchall() == [("unknown",)]
        conn.close()
        assert not [p for p in b["state"].iterdir() if p.name.startswith((".restore-", ".snapshot-"))]

        out = restore(snap, include_executable=True)
        assert os.access(b["state"] / "jobs/ci/run", os.X_OK) and (b["config"] / "skills/demo/SKILL.md").is_file()

        # Rook running: the restore refuses before it reads anything.
        with ExitStack() as held:
            assert lock(held, rook_lock(), wait=False)
            before = tree("b")
            try:
                restore(snap)
                raise AssertionError("a restore ran beside Rook")
            except SnapshotError as error:
                assert "Stop Rook first" in str(error)
            assert tree("b") == before

        # Tampered, a bad hash, a path out of the folder, a link, and a broken age payload: refused, nothing changed.
        manifest, files = open_snapshot(snap)
        bad = scratch / "bad"
        cases = [(asdict(manifest), {**files, "state/work.json": b"tampered"})]
        out_of = Entry("config/../escape.md", "config", "../escape.md", "text", sha256(b"x"), 1, 0o600)
        cases.append(({**asdict(manifest), "entries": [asdict(out_of)]}, {out_of.name: b"x"}))
        devices = Entry("state/devices.db", "state", "devices.db", "data", sha256(b"x"), 1, 0o600)
        cases.append(({**asdict(manifest), "entries": [asdict(devices)]}, {devices.name: b"x"}))
        cases.append(({**asdict(manifest), "version": 2}, files))
        for case, (data, blobs) in enumerate(cases):
            bad.write_bytes(pack(data, blobs))
            try:
                restore(bad, include_executable=True, force=True, plain=True)
                raise AssertionError(f"tampered case {case} restored")
            except SnapshotError:
                pass
        linked = io.BytesIO()
        with tarfile.open(fileobj=linked, mode="w") as tar:
            info = tarfile.TarInfo("manifest.json")
            info.type, info.linkname = tarfile.SYMTYPE, "/etc/passwd"
            tar.addfile(info)
        broken = snap.read_bytes()
        for blob, plain in ((linked.getvalue(), True), (broken[:40] + b"!!" + broken[42:], False),
                            (pack(asdict(manifest), files), False)):
            bad.write_bytes(blob)
            try:
                restore(bad, include_executable=True, force=True, plain=plain)
                raise AssertionError("a bad file restored")
            except SnapshotError:
                pass
        assert tree("b") == before and not (scratch / "b/config/escape.md").exists()

        # The machine that made it: newer state is refused without --force.
        use("a")
        later = time.time() + 60
        os.utime(a["state"] / "work.json", (later, later))
        try:
            restore(snap)
            raise AssertionError("a restore replaced newer state")
        except SnapshotError as error:
            assert "--force" in str(error)
        out = restore(snap, force=True)
        assert "pair again" not in "\n".join(out)

        # The command line, through the relay hook's entry point.
        with redirect_stdout(io.StringIO()) as printed:
            command("snapshot", [str(scratch / "two.age"), "-r", "age1stub"])
        assert "Wrote snapshot" in printed.getvalue()
        del os.environ["ROOK_AGE_BIN"]
        os.environ["PATH"] = str(scratch / "nowhere")
        try:
            snapshot(scratch / "three.age")
            raise AssertionError("a snapshot ran without age")
        except SnapshotError as error:
            assert "Install age" in str(error) and not (scratch / "three.age").exists()
    print(f"snapshot: ok ({time.monotonic() - started:.2f} s)")


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        check()
    else:
        sys.exit("Usage: snapshot.py --check. The commands are relay.py snapshot and relay.py restore.")
