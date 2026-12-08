"""B2b: the agent session record, which lets a planned restart resume the agent's conversation.

Rook keeps three ids apart. The run id is new at each start of Rook, and the journal's conversation key: a start closes
the open rows of every other run. The agent id is new at each launch of the agent process. The resume id is the
provider's own session, thread or file, which a warm start resumes.

The record is written once and read once. Rook writes it in the runtime folder only at a stop under a restart grant,
after every turn settled and the agent process ended by itself. The next start reads it and deletes it before it tries
anything, so a crash finds no record, and no record is ever used twice. A daily stop writes one too, marked daily, so
the next start finds its handoff; a daily start is always cold.

A warm start needs: a record with a resume id, not daily; the same harness, model and effort; the same fixed-input
hash (B2a); a runtime folder in RAM; and the agent's kept session still there. Otherwise the start is cold, and the
kept session folders go. Standard library only.
"""
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
import shutil
import sys

FILE = "rook-session.json"  # In the runtime folder, beside rook-baseline.json.
# The folders under the runtime folder that hold a kept session, and the agents' private temporary folder. A cold start
# removes them all, whichever agent wrote them.
KEPT = ("rook-claude-sessions", "rook-pi-sessions", "rook-codex", "rook-antigravity/antigravity-acp", "rook-tmp")
TMP = "rook-tmp"  # The agents' TMPDIR on a RAM runtime folder: Codex opens a temporary file at start, on disk otherwise.
RAM_TYPES = ("tmpfs", "ramfs")


@dataclass(frozen=True)
class Record:
    stop_id: str  # The restart grant's id.
    harness: str
    model: str | None
    effort: str | None
    resume_id: str  # "" when the stop kept no session: then only a handoff can follow.
    fixed_hash: str
    context_size: int | None
    at: float
    daily: bool


def mounts(text):
    """(mount point, file system type) for each line of /proc/mounts. Spaces and the like come escaped as octal."""
    found = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 3:
            found.append((re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), parts[1]), parts[2]))
    return found


def is_ram_dir(path, table=None):
    """Whether path lies on a tmpfs or ramfs, by the longest mount point above it in /proc/mounts. Never on a Mac, whose
    runtime folder is on disk: it keeps fresh starts. table, (mount point, type) pairs, stands in for /proc/mounts."""
    if table is None:
        if not sys.platform.startswith("linux"):
            return False
        try:
            table = mounts(Path("/proc/mounts").read_text())
        except OSError:
            return False
    real = os.path.realpath(path)
    best, kind = "", None
    for point, fstype in table:
        if (real == point or real.startswith(point.rstrip("/") + "/")) and len(point) >= len(best):
            best, kind = point, fstype
    return kind in RAM_TYPES


def write(record, path):
    """Write the record atomically, private to the owner. Return False when it could not be written."""
    path = Path(path)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "w") as out:
            json.dump(asdict(record), out)
        os.replace(temp, path)
    except OSError:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        return False
    return True


def take(path):
    """Read the record once and delete it before anything uses it. None when there is none or it does not read."""
    path = Path(path)
    try:
        text = path.read_text()
    except OSError:
        return None
    try:
        path.unlink(missing_ok=True)
    except OSError:
        return None  # A record that cannot be deleted could be used twice: never use it.
    try:
        data = json.loads(text)
        return Record(str(data["stop_id"]), str(data["harness"]), data.get("model"), data.get("effort"),
                      str(data.get("resume_id") or ""), str(data["fixed_hash"]), data.get("context_size"),
                      float(data["at"]), bool(data["daily"]))
    except (ValueError, KeyError, TypeError):
        return None


def cold_reason(record, harness, model, effort, fixed_hash, ram, kept):
    """Why this start must be cold, in a few words, or None for a warm start. kept says whether the agent still holds
    the session the record names."""
    if record is None:
        return "no session record"
    if record.daily:
        return "the daily restart"
    if not record.resume_id:
        return "the stop kept no session"
    if record.harness != harness:
        return "the agent changed"
    if (record.model, record.effort) != (model, effort):
        return "the model or effort changed"
    if record.fixed_hash != fixed_hash:
        return "a fixed input changed"
    if not ram:
        return "the runtime folder is not in RAM"
    if not kept:
        return "the kept session is gone"
    return None


def wipe(runtime):
    """Remove every kept session folder and the agents' temporary folder under runtime."""
    for name in KEPT:
        shutil.rmtree(Path(runtime) / name, ignore_errors=True)


def tmpdir(runtime):
    """The agents' private temporary folder, made 0700. None when it cannot be made."""
    folder = Path(runtime) / TMP
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder.chmod(0o700)
    except OSError:
        return None
    return folder


def check():
    import tempfile
    table = [("/", "ext4"), ("/tmp", "tmpfs"), ("/run/user/1000", "tmpfs"), ("/tmp/disk", "ext4"),
             ("/mnt/my disk", "ramfs")]
    assert mounts("tmpfs /mnt/my\\040disk ramfs rw 0 0\n") == [("/mnt/my disk", "ramfs")]
    assert is_ram_dir("/tmp/x", table) and is_ram_dir("/run/user/1000", table) and is_ram_dir("/mnt/my disk/a", table)
    assert not is_ram_dir("/tmp/disk/x", table) and not is_ram_dir("/home/x", table) and not is_ram_dir("/tmpx", table)
    record = Record("grant-1", "Claude Code", "m", "e", "sid", "h", 1200, 1.0, False)
    assert cold_reason(record, "Claude Code", "m", "e", "h", True, True) is None
    for change, reason in ((dict(daily=True), "the daily restart"), (dict(resume_id=""), "the stop kept no session"),
                           (dict(harness="Codex"), "the agent changed"), (dict(effort="x"), "the model or effort changed"),
                           (dict(fixed_hash="h2"), "a fixed input changed")):
        assert cold_reason(Record(**{**asdict(record), **change}), "Claude Code", "m", "e", "h", True, True) == reason
    assert cold_reason(record, "Claude Code", "m", "e", "h", False, True) == "the runtime folder is not in RAM"
    assert cold_reason(record, "Claude Code", "m", "e", "h", True, False) == "the kept session is gone"
    assert cold_reason(None, "Claude Code", "m", "e", "h", True, True) == "no session record"
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / FILE
        assert write(record, path) and path.stat().st_mode & 0o777 == 0o600
        assert take(path) == record and not path.exists() and take(path) is None  # Read once: gone before its use.
        path.write_text("{not json")
        assert take(path) is None and not path.exists()  # A damaged record goes too.
        for name in KEPT:
            (Path(folder) / name).mkdir(parents=True)
        assert tmpdir(folder).stat().st_mode & 0o777 == 0o700
        wipe(folder)
        assert not any((Path(folder) / name).exists() for name in KEPT)
    print("Session record: all checks passed.")


if __name__ == "__main__":
    import desk
    desk.refuse_real_state()
    check()
