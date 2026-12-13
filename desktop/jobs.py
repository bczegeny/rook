"""Watch jobs: scripts the owner asked for, which Rook runs, and which tell Rook what they saw with a receipt.

A job is a folder in the state folder, jobs/NAME: an executable run script and job.json, its record. The record holds
the owner's words that asked for it, the turn that made it, its state (running, paused or done), why it paused, its
fire times, its failed runs in a row and its repairs. relay.py job manages the folders, and relay.py job fire is a
script's fire: the inbox row and the fire's receipt commit in one transaction before the command exits 0, and a
repeated id is dropped, so a script that repeats a fire until it exits 0 neither loses one nor doubles one.

Rook's Supervisor runs each running job in its own process group, and pause, removal and Rook's stop end the whole
group. It reads the job's output itself and keeps only its last lines in memory, for a failure report: no output
reaches Rook's own log or the system journal. Exit 0 ends a job. Three failed runs in a row pause it, and more than
six fires in a rolling hour (the brake) pause it, with one item for Rook each time.

Standard library only. Check it with scripts/release-checks jobs.
"""
import asyncio
from collections import deque
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time

import desk
import journal
import settings

BRAKE_FIRES = 6  # More fires than this in BRAKE_SECONDS pause the job: the brake.
BRAKE_SECONDS = 3600
FAILURES = 3  # This many failed runs in a row pause the job.
KEEP_BACKOFF = 1  # As Rook's keep(): the pause before a failed job starts again doubles each time.
TAIL_LINES = 20  # The last lines of a run's output kept in memory for its failure report.
STOP_GRACE = 2  # Seconds between SIGTERM and SIGKILL to a job's process group.
STALE = 3  # job fire's exit code for a run that must end: its job is paused, done, removed, or runs anew.
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
OWNER, OWNER_START = settings.OWNER_TOKEN, settings.OWNER_START_TOKEN
USAGE = ("Usage: relay.py job add NAME --wish TEXT [--turn ID] (--script PATH | -), job list, job pause NAME, "
         "job resume NAME, job remove NAME, job repair NAME (--script PATH | -), or job fire NAME --id ID TEXT|-")


def root():
    """The jobs folder, read at each use, so a check's scratch state applies."""
    return Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "rook/jobs"


@dataclass(frozen=True)
class Job:
    """One job's record, as job.json holds it."""
    name: str
    wish: str
    turn: str
    state: str  # running, paused or done.
    pause_reason: str | None  # owner, brake or failed.
    fire_times: tuple  # The times of its fires in the last BRAKE_SECONDS, for the brake.
    failures: int  # Failed runs in a row.
    repairs: tuple  # {"at", "sha256"} for each repair of its script.
    made: float
    updated: float


def load(name):
    """The job named name, or None when there is none."""
    try:
        data = json.loads((root() / name / "job.json").read_text())
        return Job(**{**data, "fire_times": tuple(data["fire_times"]), "repairs": tuple(data["repairs"])})
    except (OSError, ValueError, TypeError, KeyError):
        return None


def jobs():
    """Every job, by name."""
    return [job for path in sorted(root().glob("*/job.json")) if (job := load(path.parent.name))]


def save(job):
    """Write job.json whole or not at all, private to the owner."""
    settings.atomic_write_text(root() / job.name / "job.json", json.dumps(asdict(job), indent=1) + "\n")


@contextmanager
def locked():
    """Hold the jobs folder's lock: relay.py and Rook both change records, one at a time."""
    root().mkdir(mode=0o700, parents=True, exist_ok=True)
    with os.fdopen(desk.open_file(root() / ".lock", os.O_WRONLY | os.O_CREAT), "w") as lock:
        desk.lock_file(lock)
        yield


def change(name, how):
    """Apply how(job) to the job's record under the lock, and save what it returns. Return the job as saved, or as it
    is when how returns None, or None when there is no such job."""
    with locked():
        job = load(name)
        if job is None:
            return None
        new = how(job)
        if new is None or new == job:
            return job
        new = replace(new, updated=time.time())
        save(new)
        return new


def script_hash(name):
    try:
        return hashlib.sha256((root() / name / "run").read_bytes()).hexdigest()
    except OSError:
        return None


def write_script(name, text):
    """Write the job's run script, executable by the owner alone, whole or not at all."""
    path = root() / name / "run"
    temp = path.with_name(".run.tmp")
    temp.unlink(missing_ok=True)
    with os.fdopen(desk.open_file(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700), "w") as file:
        file.write(text)
    os.replace(temp, path)
    return hashlib.sha256(text.encode()).hexdigest()


def process_file(name):
    return root() / name / "process.json"


def run_of(name):
    """The run id of the job's process Rook started last, or None when none runs."""
    try:
        return json.loads(process_file(name).read_text())["run"]
    except (OSError, ValueError, TypeError, KeyError):
        return None


def reap(name):
    """End a job's process group that an earlier Rook left behind, such as after a crash. Only a group whose leader
    still carries that run's id is ended; where /proc cannot say, the run's next fire ends it as stale."""
    try:
        found = json.loads(process_file(name).read_text())
        pgid, run = int(found["pgid"]), str(found["run"])
    except (OSError, ValueError, TypeError, KeyError):
        return False
    try:
        ours = f"ROOK_JOB_RUN={run}".encode() in Path(f"/proc/{pgid}/environ").read_bytes().split(b"\0")
    except OSError:
        ours = False
    if ours and not desk.IS_WINDOWS:
        with suppress(ProcessLookupError, PermissionError):
            desk.kill_tree(pgid, force=True)
    process_file(name).unlink(missing_ok=True)
    return ours


def fire_text(job, text):
    return settings.render(f"Job {job.name} fired. {OWNER_START} asked for it in these words: \"{job.wish}\". "
                           "What the job's script said:\n") + text


def record_fire(conn, client, name, fire_id, text, brake_text, allowed, at):
    """In one transaction: drop a repeated fire, refuse one from a job that must not run, or commit the fire's receipt
    and its inbox row, and the brake's own item when brake_text is set. Return "repeat", "stale" or "new"."""
    conn.execute(journal.JOB_FIRES)
    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute("SELECT 1 FROM job_fires WHERE job = ? AND fire = ?", (name, fire_id)).fetchone():
            outcome = "repeat"
        elif not allowed:
            outcome = "stale"
        else:
            conn.execute("INSERT INTO job_fires (job, fire, at) VALUES (?, ?, ?)", (name, fire_id, at))
            for item in (text, brake_text) if brake_text else (text,):
                conn.execute("INSERT INTO inbox_items (client, event, text, arrived, source) VALUES (?, 'job', ?, ?, ?)",
                             (client, item, at, json.dumps({"job": name, "fire": fire_id})))
            outcome = "new"
        conn.execute("COMMIT")
        return outcome
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def fire(name, fire_id, text, run=None, now=None, client=journal.CLIENT):
    """A script's receipted fire. Return (exit code, message): 0 once the fire is committed or was already, STALE
    when the run must end, 1 when the record could not take it, so the script tries again."""
    now = time.time() if now is None else now
    with locked():
        job = load(name)
        if job is None:
            return STALE, f"No job is named {name}."
        allowed = job.state == "running" and (run is None or run_of(name) == run)
        recent = tuple(at for at in job.fire_times if now - at < BRAKE_SECONDS) + (now,)
        braked = len(recent) > BRAKE_FIRES
        brake_text = settings.render(
            f"Job {name} fired more than {BRAKE_FIRES} times in an hour, so Rook paused it: the brake. It runs again "
            f"only after relay.py job resume {name}. {OWNER_START} asked for it in these words: \"{job.wish}\".")
        try:
            outcome = journal.with_sends(None, record_fire, client, name, fire_id, fire_text(job, text),
                                         brake_text if braked else None, allowed, now)
        except Exception as error:  # noqa: BLE001 - a busy or missing record: the script tries again.
            return 1, f"Rook's record did not take the fire ({type(error).__name__}). Try again."
        if outcome == "repeat":
            return 0, "Already fired."
        if outcome == "stale":
            return STALE, f"Job {name} is not running, so this run ends."
        # ponytail: the record and job.json are two writes under one lock; a crash between them misses one brake count.
        save(replace(job, fire_times=recent, failures=0, updated=now,
                     **({"state": "paused", "pause_reason": "brake"} if braked else {})))
        return 0, "Fired, and the job hit its brake and paused." if braked else "Fired."


def forget_fires(name):
    """Drop a removed job's receipts, so a new job of the same name starts clean."""
    def drop(conn):
        conn.execute(journal.JOB_FIRES)
        conn.execute("DELETE FROM job_fires WHERE job = ?", (name,))
    with suppress(Exception):
        journal.with_sends(None, drop)


def failed_text(job, tail):
    lines = "\n".join(tail) or "(none)"
    return settings.render(
        f"Job {job.name} failed {FAILURES} times in a row, so Rook paused it. {OWNER_START} asked for it in these "
        f"words: \"{job.wish}\". Its script is {root() / job.name / 'run'}. The last lines it printed:\n{lines}\n"
        f"Repair the script for the same request with relay.py job repair {job.name}, or tell {OWNER}.")


async def stop_group(proc):
    """End a job's whole process group: SIGTERM, then SIGKILL after STOP_GRACE seconds."""
    with suppress(ProcessLookupError, PermissionError):
        desk.kill_tree(proc)
    with suppress(TimeoutError):
        await asyncio.wait_for(asyncio.shield(proc.wait()), STOP_GRACE)
    with suppress(ProcessLookupError, PermissionError):
        if desk.IS_WINDOWS:
            await asyncio.to_thread(desk.kill_tree, proc, force=True)
        else:
            desk.kill_tree(proc, force=True)
    await proc.wait()


class Supervisor:
    """Runs each running job in Rook's event loop. tell(text) queues one job item for Rook. log(event, **fields) logs
    counts and events only, never a job's output. env is the jobs' environment."""

    def __init__(self, tell, log, env):
        self.tell, self.log, self.env = tell, log, env
        self.runs = {}  # name -> (task, the script's hash when it started)
        self.lock = asyncio.Lock()
        self.closed = False  # After Rook's stop, no sync starts a job.

    async def sync(self):
        """Stop each run whose job no longer runs, or whose script changed, then start each running job that is not
        running. A stop ends the group before a new run of the same job starts."""
        async with self.lock:
            if self.closed:
                return
            wanted = {job.name: script_hash(job.name) for job in jobs() if job.state == "running"}
            stopping = []
            for name, (task, digest) in list(self.runs.items()):
                if task.done() or wanted.get(name) != digest:
                    task.cancel()
                    stopping.append(task)
                    del self.runs[name]
            await asyncio.gather(*stopping, return_exceptions=True)
            for name, digest in wanted.items():
                if name not in self.runs:
                    self.runs[name] = (asyncio.create_task(self.run(name)), digest)

    async def start(self):
        """At Rook's start: end groups an earlier Rook left, then start the running jobs."""
        for job in jobs():
            if reap(job.name):
                self.log("job_reaped", job=job.name)
        await self.sync()

    async def close(self):
        """At Rook's stop: end every job's group. Their records stay, so the next start runs them again."""
        async with self.lock:
            self.closed = True
            tasks = [task for task, _ in self.runs.values()]
            self.runs.clear()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def run(self, name):
        """Run the job until it ends with exit 0, pauses, or this task is cancelled."""
        while True:
            job = load(name)
            if job is None or job.state != "running":
                return
            run_id, tail = os.urandom(8).hex(), deque(maxlen=TAIL_LINES)
            code = await self.run_once(name, run_id, tail)
            if code == 0:
                change(name, lambda job: replace(job, state="done") if job.state == "running" else None)
                return
            job = change(name, lambda job: replace(job, failures=job.failures + 1, **(
                {"state": "paused", "pause_reason": "failed"} if job.failures + 1 >= FAILURES else {}))
                if job.state == "running" else None)
            if job is None or job.state != "running":
                if job is not None and job.pause_reason == "failed" and job.failures >= FAILURES:
                    self.log("job_paused", job=name, reason="failed")
                    self.tell(failed_text(job, tail))
                return
            await asyncio.sleep(KEEP_BACKOFF * 2 ** (job.failures - 1))

    async def run_once(self, name, run_id, tail):
        """One run of the job's script. Return its exit code, or None when it could not start."""
        folder = root() / name
        try:
            proc = await asyncio.create_subprocess_exec(
                str(folder / "run"), cwd=folder, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT, **desk.subprocess_kwargs(new_group=True),
                env={**self.env, "ROOK_JOB": name, "ROOK_JOB_RUN": run_id})
        except OSError as error:
            tail.append(f"The script could not start: {error}")
            self.log("job_ended", job=name, code=None, lines=0)
            return None
        settings.atomic_write_text(process_file(name), json.dumps({"pgid": proc.pid, "run": run_id}))
        self.log("job_started", job=name)
        lines = [0]

        async def read():
            rest = b""
            while chunk := await proc.stdout.read(65536):
                *done, rest = (rest + chunk).split(b"\n")
                tail.extend(line.decode(errors="replace") for line in done)
                lines[0] += len(done)
            if rest:
                tail.append(rest.decode(errors="replace"))
                lines[0] += 1
        reader = asyncio.create_task(read())
        try:
            code = await proc.wait()
        finally:
            await stop_group(proc)
            await asyncio.wait({reader}, timeout=1)  # A member that left the group may hold the pipe open.
            reader.cancel()
            if run_of(name) == run_id:
                process_file(name).unlink(missing_ok=True)
            self.log("job_ended", job=name, code=proc.returncode, lines=lines[0])
        return code


def status_lines(now=None):
    """One line for each job, for relay.py status and job list."""
    now = time.time() if now is None else now
    found = jobs()
    if not found:
        return ["No jobs."]
    lines = []
    for job in found:
        state = job.state + (f" ({job.pause_reason})" if job.state == "paused" and job.pause_reason else "")
        fires = sum(now - at < BRAKE_SECONDS for at in job.fire_times)
        lines.append(f"Job {job.name}: {state}, {fires} fire{'s' * (fires != 1)} in the last hour"
                     + (f", {job.failures} failed run{'s' * (job.failures != 1)} in a row" if job.failures else "")
                     + (f", repaired {len(job.repairs)} time{'s' * (len(job.repairs) != 1)}" if job.repairs else "")
                     + f". Asked for: \"{job.wish}\"" + (f" (turn {job.turn})" if job.turn else "") + ".")
    return lines


def _script(args):
    """(script text, the rest of args) from --script PATH, or - for stdin. Exit with the usage when neither is there."""
    if "--script" in args and args.index("--script") + 1 < len(args):
        at = args.index("--script")
        return Path(args[at + 1]).read_text(), args[:at] + args[at + 2:]
    if "-" in args:
        return sys.stdin.read(), [arg for arg in args if arg != "-"]
    sys.exit(USAGE)


def _option(args, flag):
    """(the value after flag or None, args without both)."""
    if flag in args and args.index(flag) + 1 < len(args):
        at = args.index(flag)
        return args[at + 1], args[:at] + args[at + 2:]
    return None, args


def command(argv, ask):
    """relay.py job. ask(command, body, wait) asks the running Rook, and returns None when it is not running."""
    verb, args = (argv[0] if argv else ""), list(argv[1:])
    name = args.pop(0) if args else ""
    if verb == "list" and not name:
        print("\n".join(status_lines()))
        return
    if verb not in ("add", "pause", "resume", "remove", "repair", "fire") or not NAME.fullmatch(name):
        sys.exit(USAGE)

    def sync():
        answer = ask("jobs sync", "", 15)
        return "" if answer and answer.get("ok") else " Rook is not running, so it takes effect at Rook's next start."
    if verb == "fire":
        fire_id, args = _option(args, "--id")
        text = " ".join(args).strip() if args != ["-"] else sys.stdin.read().strip()
        if not fire_id or not text:
            sys.exit(USAGE)
        code, message = fire(name, fire_id, text, os.environ.get("ROOK_JOB_RUN") or None)
        if code == 0 and message != "Already fired.":
            ask("jobs sync", "", 15)  # Rook takes the item now; when not running, at its next start.
        print(message, file=sys.stderr if code else sys.stdout)
        sys.exit(code)
    if verb == "add":
        wish, args = _option(args, "--wish")
        turn, args = _option(args, "--turn")
        text, args = _script(args)
        if not wish or not wish.strip() or args or not text.strip():
            sys.exit(USAGE)
        with locked():
            if (root() / name).exists():
                sys.exit(f"A job named {name} exists. Remove it first, or repair its script.")
            (root() / name).mkdir(mode=0o700)
            write_script(name, text)
            now = time.time()
            save(Job(name, wish.strip(), turn or "", "running", None, (), 0, (), now, now))
        print(f"Job {name} is set and runs now.{sync()}")
        return
    if load(name) is None:
        sys.exit(f"No job is named {name}.")
    if verb == "pause":
        change(name, lambda job: replace(job, state="paused", pause_reason="owner"))
        print(f"Job {name} is paused.{sync()}")
    elif verb == "resume":  # The brake's window and the failures start again: the resume is the owner's word.
        change(name, lambda job: replace(job, state="running", pause_reason=None, fire_times=(), failures=0))
        print(f"Job {name} runs again.{sync()}")
    elif verb == "repair":
        text, args = _script(args)
        if args or not text.strip():
            sys.exit(USAGE)
        with locked():
            digest = write_script(name, text)
            job = load(name)
            save(replace(job, repairs=(*job.repairs, {"at": time.time(), "sha256": digest}), updated=time.time(), **(
                {"state": "running", "pause_reason": None, "failures": 0}
                if job.state == "paused" and job.pause_reason == "failed" else {})))
        print(f"Job {name}'s script is repaired.{sync()}")
    else:  # remove: Rook ends its group first, then the folder and its receipts go.
        change(name, lambda job: replace(job, state="paused", pause_reason="removed"))
        sync()
        reap(name)
        forget_fires(name)
        shutil.rmtree(root() / name)
        print(f"Job {name} is removed.")


def check():
    """The receipt, the brake, failures, process groups and the commands, with stub scripts in scratch state."""
    import subprocess
    import tempfile
    global KEEP_BACKOFF
    desk.refuse_real_state()
    KEEP_BACKOFF = 0.05  # The real backoff's arithmetic, faster.
    started = time.monotonic()
    with tempfile.TemporaryDirectory() as scratch:
        os.environ["XDG_STATE_HOME"] = scratch
        conn_holder = journal.Journal().open()  # Makes the record's file and tables, as Rook's start does.
        relay = Path(__file__).with_name("relay.py")

        def cli(*argv, stdin="", env=None):
            return subprocess.run([sys.executable, str(relay), "job", *argv], input=stdin, capture_output=True,
                                  text=True, env={**os.environ, **(env or {})}, timeout=30)

        def rows(event="job"):
            return [row["text"] for row in conn_holder.read(
                "SELECT text FROM inbox_items WHERE event = ? ORDER BY id", (event,))]

        # Add, list, the receipt and its repeat.
        done = cli("add", "ci", "--wish", "tell me when CI goes green", "--turn", "t-1", "-", stdin="#!/bin/sh\nexit 0\n")
        assert done.returncode == 0 and "runs now" in done.stdout and "not running" in done.stdout, done
        assert oct((root() / "ci" / "run").stat().st_mode & 0o777) == "0o700"
        assert oct((root() / "ci" / "job.json").stat().st_mode & 0o777) == "0o600"
        assert cli("add", "ci", "--wish", "x", "-", stdin="exit 0\n").returncode == 1
        assert cli("add", "Bad Name", "--wish", "x", "-", stdin="exit 0\n").returncode == 1
        done = cli("fire", "ci", "--id", "run-41", "CI is green on main.")
        assert done.returncode == 0 and done.stdout.strip() == "Fired.", done
        assert cli("fire", "ci", "--id", "run-41", "CI is green on main.").stdout.strip() == "Already fired."
        told = rows()
        assert len(told) == 1 and told[0].endswith("What the job's script said:\nCI is green on main."), told
        assert "tell me when CI goes green" in told[0] and "⟦" not in told[0], told
        assert "Job ci: running, 1 fire in the last hour" in cli("list").stdout
        # A fire from a stale run, a paused job, or no job ends the run; its receipt, once given, still holds.
        assert cli("fire", "ci", "--id", "x1", "t", env={"ROOK_JOB_RUN": "old"}).returncode == STALE
        assert cli("pause", "ci").returncode == 0 and load("ci").pause_reason == "owner"
        assert cli("fire", "ci", "--id", "x2", "t").returncode == STALE
        assert cli("fire", "ci", "--id", "run-41", "again").returncode == 0
        assert cli("fire", "nobody", "--id", "x3", "t").returncode == STALE
        assert cli("resume", "ci").returncode == 0 and load("ci").state == "running" and not load("ci").fire_times
        # The brake: the seventh fire in an hour is told, the job pauses, and Rook gets one brake item.
        base = time.time()
        save(replace(load("ci"), fire_times=tuple(base - 3000 + n for n in range(6))))
        assert fire("ci", "n7", "seventh", now=base) == (0, "Fired, and the job hit its brake and paused.")
        job = load("ci")
        assert job.state == "paused" and job.pause_reason == "brake" and len(job.fire_times) == 7, job
        assert [text.startswith("Job ci fired more than 6") for text in rows()] == [False, False, True], rows()
        assert fire("ci", "n8", "eighth", now=base + 1)[0] == STALE and len(rows()) == 3
        # Old fires leave the window: six in the last hour and an older one do not brake.
        save(replace(job, state="running", pause_reason=None, fire_times=(base - 4000,) + tuple(
            base - 3000 + n for n in range(5))))
        assert fire("ci", "n9", "fine", now=base + 2) == (0, "Fired.") and load("ci").state == "running"
        # A crash between the receipt and the reply: the script repeats the fire, and it is told once.
        save(replace(load("ci"), fire_times=()))
        before = len(rows())
        assert fire("ci", "crash-1", "once", now=base + 3)[0] == 0
        assert fire("ci", "crash-1", "once", now=base + 4) == (0, "Already fired.") and len(rows()) == before + 1
        # Repair records when and the new hash, and resumes a job that failures paused.
        save(replace(load("ci"), state="paused", pause_reason="failed", failures=3))
        assert cli("repair", "ci", "-", stdin="#!/bin/sh\nexit 0\n").returncode == 0
        job = load("ci")
        assert job.state == "running" and job.failures == 0 and len(job.repairs) == 1, job
        assert job.repairs[0]["sha256"] == script_hash("ci")
        assert "Job ci: running" in subprocess.run([sys.executable, str(relay), "status"], capture_output=True,
                                                   text=True, timeout=30).stdout
        # The supervisor: exit 0 ends a job; failures pause it with one item and the last lines; a pause ends the
        # whole process group; the output never reaches the log.
        told, logged = [], []

        async def supervise():
            sup = Supervisor(told.append, lambda event, **fields: logged.append((event, fields)), dict(os.environ))
            for name, script in (("done", "#!/bin/sh\necho fine\nexit 0\n"),
                                 ("fails", "#!/bin/sh\necho secret-output-line\necho broken >&2\nexit 2\n"),
                                 ("loops", "#!/bin/sh\nsleep 300 &\necho $! > child.pid\nwhile :; do sleep 1; done\n")):
                (root() / name).mkdir(mode=0o700)
                write_script(name, script)
                save(Job(name, f"watch {name}", "", "running", None, (), 0, (), time.time(), time.time()))
            await sup.start()
            for _ in range(100):
                if load("fails").state == "paused" and load("done").state == "done" and (
                        root() / "loops/child.pid").exists():
                    break
                await asyncio.sleep(0.05)
            assert load("done").state == "done", load("done")
            job = load("fails")
            assert job.state == "paused" and job.pause_reason == "failed" and job.failures == 3, job
            assert len(told) == 1 and "failed 3 times in a row" in told[0] and "broken" in told[0], told
            assert "secret-output-line" in told[0] and "⟦" not in told[0]
            assert "secret" not in json.dumps(logged), logged
            assert [fields["code"] for event, fields in logged if event == "job_ended"].count(2) == 3
            async def ended(pgid):  # A killed member may stay a zombie a moment, until its new parent reaps it.
                for _ in range(60):
                    if not desk.group_alive(pgid):
                        return True
                    await asyncio.sleep(0.05)
                return False
            child = int((root() / "loops/child.pid").read_text())
            pgid = os.getpgid(child)
            assert pgid != os.getpgid(0) and run_of("loops")
            change("loops", lambda job: replace(job, state="paused", pause_reason="owner"))
            await sup.sync()
            assert await ended(pgid), "the paused job's process group still runs"
            assert run_of("loops") is None
            # A resume starts it again, and Rook's stop ends the group but keeps the record running for the next start.
            change("loops", lambda job: replace(job, state="running", pause_reason=None))
            await sup.sync()
            for _ in range(60):
                if run_of("loops"):
                    break
                await asyncio.sleep(0.05)
            again = json.loads(process_file("loops").read_text())["pgid"]
            await sup.close()
            assert await ended(again), "Rook's stop left a job's group running"
            await sup.sync()
            assert not sup.runs, "a sync after Rook's stop started a job"
            assert load("loops").state == "running"
        asyncio.run(supervise())
        assert cli("remove", "ci").returncode == 0 and not (root() / "ci").exists() and load("ci") is None
        assert not conn_holder.read("SELECT 1 FROM job_fires WHERE job = 'ci'")
        conn_holder.conn.close()
    print(f"jobs: all checks passed in {time.monotonic() - started:.1f} s.")


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        check()
    else:
        sys.exit("Run relay.py job, or jobs.py --check.")
