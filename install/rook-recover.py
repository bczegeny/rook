#!/usr/bin/env python3
"""Rook's recovery tool: put back the build a deploy replaced, when the new build never became ready.

The installer copies this file to the data folder as recover.py, and relay.py deploy keeps that copy current. It runs
from there, never from the checkout, so it works when the checkout holds a build that cannot even import. Standard
library only, and it imports nothing of Rook's.

Three callers run it: relay.py deploy after its wait for ready runs out, rook-failed.service once systemd stops
restarting Rook, and the Mac's start limit. Under the deploy lock it reads the deploy record. When the record holds
an attempt that is not ready and not rolled back, and the checkout is still on that attempt's candidate, it moves the
checkout back to the previous commit, marks the attempt rolled back, leaves Rook a restart note with the last lines
of the failed start, clears the unit's start limit and restarts Rook once. A second call for the same attempt does
nothing, so an attempt rolls back at most once.

Exit 0: rolled back, now or within the last two minutes. Exit 2: nothing to roll back. Exit 1: the rollback failed.
--record, --lock, --note and --log point it at scratch files, for checks. --no-service restarts nothing.
"""
import argparse
import contextlib
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

UNFINISHED = ("probed", "moved", "started", "failed")  # Attempt states that may leave a candidate that never got ready.
LINES = 20  # The last lines of the failed start that travel in the note.
NOTE_KEEP_SECONDS = 7 * 24 * 3600  # As relay.RESTART_NOTE_KEEP_SECONDS: an older unread note is dropped.
MAC = sys.platform == "darwin"
# A failing candidate makes systemd give up in about 30 s, while the deploy waits 45 s for ready. So the failure hook
# often waits on the deploy's lock and then finds the rollback done. That failure is handled: no notice is needed.
HANDLED_SECONDS = 120


def data_dir():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "rook"


def runtime_dir():
    """Rook's runtime folder, as desk.runtime_dir() finds it, without importing desk."""
    if found := os.environ.get("XDG_RUNTIME_DIR"):
        return Path(found)
    if not MAC:
        return Path(f"/run/user/{os.getuid()}")
    candidate = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "rook/run"
    return candidate if len(str(candidate / "rook.sock")) < 100 else Path(f"/tmp/rook-{os.getuid()}")


def write_private(path, text):
    """Replace path with text in one rename, mode 0600."""
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w") as out:
            out.write(text)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def git(checkout, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    done = subprocess.run(["git", "-C", str(checkout), *args], capture_output=True, text=True, timeout=30,
                          env={**env, "GIT_TERMINAL_PROMPT": "0"})
    return done.returncode, (done.stdout.strip() if done.returncode == 0 else done.stderr.strip())


def last_lines(log):
    """The last lines of the failed start: a given file, else the journal on Linux or the error log on a Mac."""
    path = Path(log) if log else Path.home() / "Library/Logs/rook.err.log" if MAC else None
    if path is not None:
        try:
            return path.read_text(errors="replace").splitlines()[-LINES:]
        except OSError:
            return []
    try:
        done = subprocess.run(["journalctl", "--user", "-u", "rook.service", "-n", str(LINES), "--no-pager", "-o",
                               "cat"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return done.stdout.splitlines()[-LINES:]


def leave_note(note, text):
    """Add text to Rook's restart note, as relay.py note does: a fresh unread note is kept, under its lock."""
    note.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(os.open(note.with_name(note.name + ".lock"), os.O_WRONLY | os.O_CREAT, 0o600), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            if time.time() - note.stat().st_mtime <= NOTE_KEEP_SECONDS and (unread := note.read_text().strip()):
                text = f"{unread}\n\n{text}"
        except OSError:
            pass
        write_private(note, text)


def rook_active():
    """Whether systemd runs or is starting Rook now. On a Mac the start limit restarts Rook by its own exit."""
    if MAC:
        return True
    try:
        done = subprocess.run(["systemctl", "--user", "is-active", "rook.service"],
                              capture_output=True, text=True, timeout=15)
        return done.stdout.strip() in ("active", "activating")
    except (OSError, subprocess.TimeoutExpired):
        return True


def restart_rook():
    """Clear the start limit and start Rook once. Return an error, or None."""
    try:
        if MAC:
            label = os.environ.get("ROOK_LAUNCHD_LABEL") or "com.rook.companion"
            done = subprocess.run(["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{label}"], capture_output=True,
                                  text=True, timeout=15)
        else:
            subprocess.run(["systemctl", "--user", "reset-failed", "rook.service"], capture_output=True, timeout=15)
            done = subprocess.run(["systemctl", "--user", "restart", "--no-block", "rook.service"], capture_output=True,
                                  text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as error:
        return str(error)
    return (done.stderr or done.stdout or "it failed").strip() if done.returncode else None


def recover(record_path, lock, lock_fd, note, log, service):
    with contextlib.ExitStack() as stack:
        if lock_fd is None:
            lock.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            held = stack.enter_context(open(os.open(lock, os.O_WRONLY | os.O_CREAT, 0o600), "w"))
        else:
            held = stack.enter_context(os.fdopen(lock_fd, "w", closefd=False))  # The caller's lock, held already.
        fcntl.flock(held, fcntl.LOCK_EX)
        try:
            record = json.loads(record_path.read_text())
        except FileNotFoundError:
            print("No deploy record, so there is nothing to roll back.")
            return 2
        except (OSError, ValueError) as error:
            print(f"The deploy record at {record_path} is unreadable: {error}", file=sys.stderr)
            return 1
        if not isinstance(record, dict):
            print(f"The deploy record at {record_path} is not an object.", file=sys.stderr)
            return 1
        previous, candidate, checkout = record.get("previous"), record.get("candidate"), record.get("checkout")
        if record.get("rolled_back") and isinstance(record.get("at"), (int, float)) \
                and 0 <= time.time() - record["at"] < HANDLED_SECONDS:
            if service:
                if rook_active():
                    if not record.get("handled"):
                        record["handled"] = True
                        write_private(record_path, json.dumps(record))
                    print(f"Deploy attempt {record.get('attempt')} was rolled back moments ago, so this failure is handled.")
                    return 0
                # A restart that reported a failure may still have started the candidate. Then the checkout is back, but
                # Rook failed on the candidate: start it strictly once on the build that was put back.
                if not record.get("restarted"):
                    record["restarted"] = True
                    record["handled"] = True
                    write_private(record_path, json.dumps(record))
                    if failed := restart_rook():
                        print(f"Rook could not be restarted: {failed}", file=sys.stderr)
                        return 1
                    print(f"Deploy attempt {record.get('attempt')} was rolled back moments ago, so this failure is handled.")
                    return 0
                print(f"Deploy attempt {record.get('attempt')} was already restarted after rollback and is not running.")
                return 2
            if not record.get("handled"):
                record["handled"] = True
                write_private(record_path, json.dumps(record))
                print(f"Deploy attempt {record.get('attempt')} was rolled back moments ago, so this failure is handled.")
                return 0
            print(f"Deploy attempt {record.get('attempt')} was already handled after rollback.")
            return 2
        if record.get("rolled_back") or record.get("state") not in UNFINISHED:
            print(f"Deploy attempt {record.get('attempt')} is {record.get('state')}, so there is nothing to roll back.")
            return 2
        if not (previous and candidate and checkout):
            print("The deploy record names no previous commit, as for an install that is not a git checkout, so there "
                  "is nothing to roll back to.")
            return 2
        code, head = git(checkout, "rev-parse", "HEAD")
        if code or head not in (candidate, previous):  # The checkout moved on by other means: it is not ours to move.
            print(f"The checkout is on {head[:7] if not code else 'an unknown commit'}, not on candidate "
                  f"{candidate[:7]}, so the recovery leaves it alone.")
            return 2
        lines = last_lines(log)
        code, error = git(checkout, "checkout", "-q", "--detach", previous)
        if code:
            record.update(state="failed", error=f"the rollback to {previous[:7]} failed: {error}", at=time.time())
            write_private(record_path, json.dumps(record))
            print(f"Could not move the checkout back to {previous[:7]}: {error}", file=sys.stderr)
            return 1
        reason = record.get("error") or "the new build did not become ready"
        record.update(state="rolled_back", rolled_back=True, restarted=bool(service), handled=False,
                      at=time.time(), error=reason)
        write_private(record_path, json.dumps(record))
        leave_note(note, f"A deploy of {candidate[:7]} failed, so the recovery tool put Rook back on {previous[:7]}: "
                         f"{reason}. Tell the owner in one or two short sentences, and offer the details below. The "
                         "last lines of the failed start:\n" + ("\n".join(lines) or "(none were found)"))
        print(f"Rolled Rook back from {candidate[:7]} to {previous[:7]}.")
        if service and (failed := restart_rook()):
            print(f"The checkout is back on {previous[:7]}, but Rook could not be restarted: {failed}", file=sys.stderr)
            return 1
        return 0


def main():
    parser = argparse.ArgumentParser(description="Roll back a Rook deploy that never became ready.")
    parser.add_argument("--record", type=Path, default=data_dir() / "deploy.json")
    parser.add_argument("--lock", type=Path, default=data_dir() / "deploy.lock")
    parser.add_argument("--lock-fd", type=int, help="A deploy lock the caller holds and passes on.")
    parser.add_argument("--note", type=Path, default=runtime_dir() / "rook-restart-note")
    parser.add_argument("--log", help="Read the failed start's last lines from this file.")
    parser.add_argument("--no-service", action="store_true",
                        help="Restart nothing: the caller restarts Rook, as the Mac's start limit does by its exit.")
    args = parser.parse_args()
    sys.exit(recover(args.record, args.lock, args.lock_fd, args.note, args.log, not args.no_service))


if __name__ == "__main__":
    main()
