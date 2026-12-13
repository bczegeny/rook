"""relay.py deploy COMMIT: the one way to put a new build of Rook live.

Under one lock, one deploy at a time, it:
1. exports COMMIT to a private scratch folder and runs rook.py --probe from it with Rook's own Python. On a failure
   nothing moves, the running Rook goes on, and the caller gets the reason;
2. writes the deploy record, outside the checkout, so a broken checkout cannot damage it;
3. asks restart_needs what the change takes, moves the checkout, and does that one thing. A restart goes through
   Rook's restart grant, and then the deploy waits for the new Rook to answer ready with this attempt and commit.
   When it never does, the recovery tool in the data folder puts the previous commit back and restarts Rook once.

An install that is not a git checkout has no commit to move to or back to: relay.py deploy with no COMMIT probes it as
it is, restarts Rook and waits for ready, with no rollback.

Standard library only: relay.py loads it for its own command.
"""
from __future__ import annotations

import contextlib
from dataclasses import asdict, dataclass, field, replace
from fnmatch import fnmatch
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import time
from typing import Callable, Iterator, Optional
import uuid

import desk

ROOT = Path(__file__).resolve().parent.parent
STATES = ("probed", "moved", "started", "ready", "failed", "rolled_back")
READY_SECONDS = 45  # A good start answers ready in a few seconds. The cap counts toward the 2-minute rule.
PROBE_SECONDS = 90
GIT_SECONDS = 30
HANDLED_SECONDS = 120
# What the probe reads: the code, the prompt's files, and the theme manifests the overlay reads as it loads.
EXPORTED = ("desktop", "prompts", "themes")
RECOVER = "install/rook-recover.py"
# Changes that moving the checkout back cannot undo: installed packages and the Mac helper.
NOT_UNDONE = ("install/requirements-*.txt", "macos/RookHelper")

Ask = Callable[..., Optional[dict]]


def data_dir() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "rook"


@dataclass(frozen=True)
class DeployRecord:
    """One deploy attempt, as deploy.json holds it. previous and candidate are None outside a git checkout."""
    attempt: str
    previous: Optional[str]
    candidate: Optional[str]
    state: str
    rolled_back: bool
    checkout: str
    at: float
    error: Optional[str] = None
    handled: bool = field(default=False, compare=False)  # Recovery metadata does not change the deploy.

    def but(self, **changes) -> DeployRecord:
        return replace(self, at=time.time(), **changes)

    @property
    def finished(self) -> bool:
        return self.rolled_back or self.state in ("ready", "rolled_back")


def read_record(path: Path) -> Optional[DeployRecord]:
    try:
        data = json.loads(path.read_text())
        return DeployRecord(**{k: data.get(k) for k in DeployRecord.__dataclass_fields__})
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def write_record(record: DeployRecord, path: Path) -> None:
    """Replace the record in one rename, mode 0600."""
    desk.ensure_dir(path.parent)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w") as out:
            desk.fchmod(fd, 0o600)
            json.dump(asdict(record), out)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


@contextlib.contextmanager
def held(lock: Path, wait=True) -> Iterator[int]:
    """Hold the deploy lock, waiting for a deploy or recovery that holds it. Yields its file descriptor."""
    desk.ensure_dir(lock.parent)
    fd = desk.open_file(lock, os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        desk.fchmod(fd, 0o600)
        desk.lock_file(fd, wait=wait)
        yield fd
    finally:
        os.close(fd)


def git(checkout: Path, *args: str, text: bool = True) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(["git", "-C", str(checkout), *args], capture_output=True, text=text, timeout=GIT_SECONDS,
                          env={**env, "GIT_TERMINAL_PROMPT": "0"}, **desk.subprocess_kwargs())


def commit_of(checkout: Path, rev: str) -> Optional[str]:
    done = git(checkout, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
    return done.stdout.strip() if done.returncode == 0 and done.stdout.strip() else None


def export(checkout: Path, commit: str, folder: Path) -> None:
    """The parts of commit that the probe reads, into folder."""
    held = git(checkout, "ls-tree", "--name-only", commit).stdout.split()
    if "desktop" not in held:
        raise ValueError(f"{commit[:7]} has no desktop folder")
    done = git(checkout, "archive", "--format=tar", commit, "--", *(name for name in EXPORTED if name in held),
               text=False)
    if done.returncode:
        raise ValueError(done.stderr.decode(errors="replace").strip() or "git archive failed")
    with tarfile.open(fileobj=io.BytesIO(done.stdout)) as tar:
        if hasattr(tarfile, "data_filter"):
            tar.extractall(folder, filter="data")
        else:
            tar.extractall(folder)  # An older Python on a Mac. The archive is a commit of this checkout.


def probe(root: Path, python: str) -> Optional[str]:
    """Run root's rook.py --probe. Return None when it passes, else the reason."""
    try:
        done = subprocess.run([python, str(root / "desktop/rook.py"), "--probe"], cwd=root, capture_output=True,
                              text=True, timeout=PROBE_SECONDS, stdin=subprocess.DEVNULL, **desk.subprocess_kwargs())
    except subprocess.TimeoutExpired:
        return f"the probe took over {PROBE_SECONDS} seconds"
    except OSError as error:
        return f"the probe could not start: {error}"
    if done.returncode == 0:
        return None
    lines = (done.stderr.strip() or done.stdout.strip() or f"exit {done.returncode}").splitlines()
    return "\n".join(lines[-12:])


def sync_recover(source: Path, target: Path) -> None:
    """Copy the candidate's recovery tool to the data folder, when it parses: a broken copy would undo nothing."""
    try:
        text = source.read_text(encoding="utf-8")
        compile(text, str(source), "exec")
    except (OSError, SyntaxError, ValueError):
        return
    with contextlib.suppress(OSError):
        if target.read_text(encoding="utf-8") == text:
            return
    desk.ensure_dir(target.parent)
    fd, temp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            desk.fchmod(fd, 0o600)
            out.write(text)
        os.replace(temp, target)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def step_for(checkout: Path, previous: Optional[str], candidate: Optional[str]) -> tuple[str, str]:
    """restart_needs' answer for the move, or restart when it cannot tell."""
    if not (previous and candidate):
        return "restart", "this install is not a git checkout, so what changed is unknown"
    import restart_needs
    try:
        return restart_needs.answer([previous, candidate], root=checkout)
    except (ValueError, OSError, SyntaxError) as error:
        return "restart", f"what the change takes is unknown: {error}"


# Fixed inputs a deploy may change that Rook can see from the file list: prompt files the agent's start bakes in, and
# plugins. A change to Rook's standing prompt in rook.py cannot be told from the list: its caller passes --cold.
FIXED = ("prompts/*", "plugin/*", "plugins/*")
NOT_FIXED = ("prompts/personality.md", "prompts/memory-writer.md", "prompts/reflect.md")


def changes_fixed(checkout: Path, previous: Optional[str], candidate: Optional[str]) -> bool:
    """Whether the move may change a fixed input of the agent's start, so the next start is cold."""
    if not (previous and candidate):
        return False
    files = git(checkout, "diff", "--name-only", previous, candidate).stdout.split()
    return any(fnmatch(path, pattern) for path in files if path not in NOT_FIXED for pattern in FIXED)


def not_undone(checkout: Path, previous: Optional[str], candidate: Optional[str]) -> list[str]:
    """The changed files that a rollback cannot undo."""
    if not (previous and candidate):
        return []
    done = git(checkout, "diff", "--name-only", previous, candidate, "--", *NOT_UNDONE)
    return done.stdout.split() if done.returncode == 0 else []


def wait_ready(ask: Ask, attempt: str, candidate: Optional[str], seconds: float, poll: float = 0.5) -> bool:
    """Whether Rook answers ready with this attempt, and this commit in a git checkout, within seconds."""
    deadline = time.monotonic() + seconds
    while True:
        answer = ask("ready", wait=5)
        if (isinstance(answer, dict) and answer.get("ready") is True and answer.get("attempt") == attempt
                and (candidate is None or answer.get("commit") == candidate)):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(poll)


def rook_python(ask: Ask) -> str:
    """The Python the running Rook uses, else the installer's, else this one."""
    answer = ask("probe python", wait=5)
    if isinstance(answer, dict) and answer.get("ok") and answer.get("python") and Path(answer["python"]).exists():
        return answer["python"]
    venv = desk.venv_python(data_dir() / "venv")
    return str(venv) if venv.exists() else sys.executable


@dataclass(frozen=True)
class Steps:
    """What a deploy does to the running Rook. relay.py gives its own commands; checks give stand-ins. Each raises
    SystemExit with a message on failure, as relay.py's commands do."""
    ask: Ask
    restart: Callable[..., None]  # (reason, cold=False)
    reload_overlay: Callable[[str], None]


def failed(stop: SystemExit) -> Optional[str]:
    """The message of a SystemExit that means a failure, else None."""
    if stop.code in (None, 0):
        return None
    return stop.code if isinstance(stop.code, str) else f"exit {stop.code}"


def _probe_candidate(checkout: Path, is_git: bool, candidate: Optional[str], python: str, recover: Optional[Path]) -> Optional[str]:
    """Export candidate (in a git checkout) and run its rook.py --probe. Sync recover.py when it passes."""
    with tempfile.TemporaryDirectory(prefix="rook-probe-") as folder:
        root = Path(folder) if is_git else checkout
        try:
            if is_git:
                export(checkout, candidate, root)
            problem = probe(root, python)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            problem = f"the export failed: {error}"
        if problem:
            return (f"The probe of {candidate[:7] if candidate else 'this install'} failed, so nothing moved and the "
                    f"running Rook goes on:\n{problem}")
        if recover and is_git and desk.IS_WINDOWS:
            # The recovery copy must work even when the new checkout no longer imports.
            desk.ensure_dir(recover.parent)
            sync_recover(Path(desk.__file__), recover.with_name("desk.py"))
            sync_recover(Path(__file__), recover)
        elif recover and is_git and (text := git(checkout, "show", f"{candidate}:{RECOVER}").stdout):
            (root / "rook-recover.py").write_text(text)
            sync_recover(root / "rook-recover.py", recover)
    return None


def recovery_path():
    return data_dir() / ("recovery/recover.py" if desk.IS_WINDOWS else "recover.py")


def recovery_command(recover):
    if desk.IS_WINDOWS:
        python, script = (str(path).replace("'", "''") for path in (sys.executable, recover))
        return f"& '{python}' '{script}'"
    return f"python3 {recover}"


def windows_ready(attempt, commit):
    """A helper restart ends the update worker with the old job. The new generation confirms its own attempt."""
    path = data_dir() / "deploy.json"
    with contextlib.suppress(BlockingIOError):  # An external deploy still holds the lock and checks ready itself.
        with held(data_dir() / "deploy.lock", wait=False):
            record = read_record(path)
            if (record and record.attempt == attempt and record.candidate == commit
                    and record.state in ("moved", "started")):
                write_record(record.but(state="ready"), path)


def windows_rollback(path, say=print, *, handled=False):
    """The caller holds deploy.lock throughout the check and the move. Never roll back an unrelated checkout."""
    record = read_record(path)
    if not record or not record.previous or not record.candidate:
        return False
    if record.finished:
        return False
    if record.state not in ("probed", "moved", "started", "failed"):
        return False
    checkout = Path(record.checkout)
    if commit_of(checkout, "HEAD") != record.candidate:
        return False
    done = git(checkout, "checkout", "-q", "--detach", record.previous)
    if done.returncode:
        say(done.stderr.strip())
        return False
    write_record(record.but(state="rolled_back", rolled_back=True, handled=handled), path)
    say(f"Rolled Rook back to {record.previous[:7]}.")
    return True


def preflight(commit: Optional[str], checkout: Path, steps: Steps, *, python: Optional[str] = None,
              record_path: Optional[Path] = None, lock: Optional[Path] = None,
              recover: Optional[Path] = None) -> Optional[str]:
    """Check unfinished records, git state and rook.py --probe synchronously before a detached deploy.
    Return None when ready to proceed, else the error message for the caller."""
    record_path = record_path or data_dir() / "deploy.json"
    lock = lock or data_dir() / "deploy.lock"
    recover = recover or recovery_path()
    is_git = (checkout / ".git").exists()
    with held(lock):
        if (old := read_record(record_path)) and not old.finished:
            answer = steps.ask("ready", wait=5)
            if not (isinstance(answer, dict) and answer.get("ready") is True):
                return (f"Deploy attempt {old.attempt} did not finish, and Rook is not ready. Roll it back first with: "
                        f"{recovery_command(recover)}")
        candidate = None
        if is_git:
            if git(checkout, "status", "--porcelain", "--untracked-files=no").stdout.strip():
                return f"{checkout} has local changes, so nothing moved."
            candidate = commit_of(checkout, commit) if commit else None
            if not candidate:
                return f"{commit} is not a commit in {checkout}. Fetch it first."
        return _probe_candidate(checkout, is_git, candidate, python or rook_python(steps.ask), recover)


def run(commit: Optional[str], checkout: Path, steps: Steps, *, python: Optional[str] = None,
        ready_seconds: float = READY_SECONDS, record_path: Optional[Path] = None, lock: Optional[Path] = None,
        recover: Optional[Path] = None, recover_args: tuple[str, ...] = (), always_restart: bool = False,
        skip_probe: bool = False, say: Callable[[str], None] = print, cold: bool = False) -> int:
    """One deploy. Return the exit code; say() gets each line for the caller. recover_args go to the recovery tool,
    so a check can point it at scratch files. relay.py update asks for always_restart, so Rook always reports a new
    version."""
    record_path = record_path or data_dir() / "deploy.json"
    lock = lock or data_dir() / "deploy.lock"
    recover = recover or recovery_path()
    is_git = (checkout / ".git").exists()
    if is_git and not commit:
        say("Usage: relay.py deploy COMMIT")
        return 2
    if commit and not is_git:
        say(f"{checkout} is not a git checkout, so there is no commit to move to. Run relay.py deploy with no commit "
            "to probe and restart it as it is.")
        return 2
    with held(lock) as lock_fd:
        if (old := read_record(record_path)) and not old.finished:
            answer = steps.ask("ready", wait=5)
            if not (isinstance(answer, dict) and answer.get("ready") is True):
                say(f"Deploy attempt {old.attempt} did not finish, and Rook is not ready. Roll it back first with: "
                    f"{recovery_command(recover)}")
                return 1
        previous = candidate = None
        if is_git:
            if git(checkout, "status", "--porcelain", "--untracked-files=no").stdout.strip():
                say(f"{checkout} has local changes, so nothing moved.")
                return 1
            previous, candidate = commit_of(checkout, "HEAD"), commit_of(checkout, commit)
            if not candidate:
                say(f"{commit} is not a commit in {checkout}. Fetch it first.")
                return 1
            if candidate == previous:
                say(f"Rook is already at {candidate[:7]}.")
                return 0
        python = python or rook_python(steps.ask)
        if not skip_probe:
            if problem := _probe_candidate(checkout, is_git, candidate, python, recover):
                say(problem)
                return 1
            say(f"The probe of {candidate[:7] if candidate else 'this install'} passed.")
        attempt = uuid.uuid4().hex[:12]
        record = DeployRecord(attempt, previous, candidate, "probed", False, str(checkout), time.time())
        write_record(record, record_path)
        step, reason = ("restart", "an update always restarts") if always_restart else step_for(checkout, previous,
                                                                                                 candidate)
        if loose := not_undone(checkout, previous, candidate):
            say(f"WARNING: this deploy changes {', '.join(loose)}. Run the installer for them, as relay.py update "
                "does. A rollback moves the checkout back, but it cannot undo what the installer changes.")
        if is_git:
            done = git(checkout, "checkout", "-q", "--detach", candidate)
            if done.returncode:
                write_record(record.but(state="failed", error=done.stderr.strip()), record_path)
                say(f"Could not move the checkout to {candidate[:7]}: {done.stderr.strip()}")
                return 1
            say(f"Moved Rook from {previous[:7]} to {candidate[:7]}. {step.capitalize()}: {reason}.")
        record = record.but(state="moved")
        write_record(record, record_path)
        if step == "nothing":
            write_record(record.but(state="ready"), record_path)
            return 0
        if step == "note":
            answer = steps.ask("refresh", wait=30)
            if isinstance(answer, dict) and not answer.get("ok"):
                say(f"Rook could not refresh its skills: {answer.get('error')}. Its next start reads them afresh.")
            write_record(record.but(state="ready"), record_path)
            return 0
        if step == "reload overlay":
            try:
                steps.reload_overlay(f"a deploy of {candidate[:7]}")
            except SystemExit as stop:
                if why := failed(stop):  # Rook itself runs on: the overlay keeps its old code until a restart.
                    say(f"The overlay reload failed: {why}. Rook runs on, and its next restart loads the new overlay.")
                    write_record(record.but(state="ready", error=f"the overlay reload failed: {why}"), record_path)
                    return 1
            write_record(record.but(state="ready"), record_path)
            return 0
        error = None
        label = f"a deploy of {candidate[:7] if candidate else 'this install'}"
        try:
            if cold or changes_fixed(checkout, previous, candidate):  # The agent writes a handoff first.
                steps.restart(label, cold=True)
            else:
                steps.restart(label)
        except SystemExit as stop:
            error = failed(stop)
        restarted = error is None
        if restarted:
            record = record.but(state="started")
            write_record(record, record_path)
            if wait_ready(steps.ask, attempt, candidate, ready_seconds):
                write_record(record.but(state="ready"), record_path)
                say(f"Rook is ready on {candidate[:7] if candidate else 'this install'}.")
                return 0
            error = f"Rook did not answer ready within {ready_seconds:g} seconds"
        write_record(record.but(state="failed", error=error), record_path)
        if not candidate:
            say(f"{error}. This install is not a git checkout, so there is no build to roll back to.")
            return 1
        say(f"{error}. Rolling back to {previous[:7]}.")
        if desk.IS_WINDOWS:
            # Retain this process's lock. A separate recovery process would deadlock trying to acquire it.
            if windows_rollback(record_path, say) and restarted and "--no-service" not in recover_args:
                with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                    if (steps.ask("restart", wait=5) or {}).get("ok"):
                        return 1
                say("Rook did not answer. The launcher will use the restored build on its next start.")
            return 1
        tool = recover if recover.exists() else checkout / RECOVER
        # A restart that never happened, such as one whose wait ran out, left the old Rook running: only the checkout
        # moves back.
        quiet = () if restarted or "--no-service" in recover_args else ("--no-service",)
        done = subprocess.run([sys.executable, str(tool), "--record", str(record_path), "--lock-fd", str(lock_fd),
                               *recover_args, *quiet], pass_fds=(lock_fd,), capture_output=True, text=True,
                              timeout=120)
        say((done.stdout + done.stderr).strip() or f"The recovery tool exited {done.returncode}.")
        return 1


def _restart_running():
    """The recovery copy has desk.py and no checkout imports."""
    import socket
    try:
        with desk.connect_inbox(desk.runtime_dir() / "rook.sock", timeout=5) as sock:
            sock.sendall(b"rook-settings:restart\n")
            sock.shutdown(socket.SHUT_WR)
            with sock.makefile("rb") as reply:
                return json.load(reply).get("ok") is True
    except (OSError, ValueError, AttributeError):
        return False


def windows_recover(args):
    if args not in ([], ["--no-service"]):
        return 2
    path = data_dir() / "deploy.json"
    with held(data_dir() / "deploy.lock"):
        record = read_record(path)
        if record and record.rolled_back and not record.handled and isinstance(record.at, (int, float)) \
                and 0 <= time.time() - record.at < HANDLED_SECONDS:
            write_record(replace(record, handled=True), path)
            return 0
        if not windows_rollback(path, handled=bool(args)):
            return 2
        if not args and not _restart_running():
            print("Rook did not answer. Its next start will use the restored build.")
        return 0


def _check_windows_recovery():
    from unittest.mock import patch
    with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, XDG_DATA_HOME=folder):
        path = data_dir() / "deploy.json"
        record = DeployRecord("test", "previous", "candidate", "probed", False, folder, time.time())
        write_record(record, path)
        real_read = read_record

        def locked_read(path):
            try:
                with held(path.with_name("deploy.lock"), wait=False):
                    raise AssertionError("Recovery read the record outside the lock.")
            except BlockingIOError:
                return real_read(path)

        with patch.dict(globals(), read_record=locked_read, commit_of=lambda *_: "candidate"), \
                patch(__name__ + ".git", return_value=subprocess.CompletedProcess([], 0)) as move, \
                patch(__name__ + "._restart_running") as restart:
            assert windows_recover([]) == 0 and real_read(path).rolled_back
            move.assert_called_once_with(Path(folder), "checkout", "-q", "--detach", "previous")
            restart.assert_called_once_with()
            assert windows_recover(["--no-service"]) == 0
            assert windows_recover(["--no-service"]) == 2
            write_record(replace(record, rolled_back=True, at=time.time() - HANDLED_SECONDS), path)
            assert windows_recover(["--no-service"]) == 2
            write_record(record, path)
            assert windows_recover(["--no-service"]) == 0 and restart.call_count == 1
    print("Windows recovery checks passed.")


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        desk.refuse_real_state()
        _check_windows_recovery()
    elif desk.IS_WINDOWS and (sys.argv[1:] or Path(__file__).name == "recover.py"):
        sys.exit(windows_recover(sys.argv[1:]))
