"""The Mac and Windows start limit: a start that keeps failing stops after five tries in 300 s, as systemd's start limit does
on Linux. launchd restarts Rook after every exit but a clean one (KeepAlive SuccessfulExit=false), so on the fifth
failure Rook first runs the recovery tool in the data folder. When it put back the build before a deploy, Rook exits 1
and launchd starts that build. Otherwise Rook posts one notification and exits 0, and launchd lets it rest. A good
start clears the count.

rook.py imports this before any of Rook's own modules, so an import error counts too. Standard library only, so
it cannot fail the way it counts. Linux never reads or writes the file.

python3 start_limit.py --check runs the self-check: scratch folders and a stand-in osascript, never the real one."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

LIMIT = 5  # Failed starts...
WINDOW = 300  # ...in this many seconds: Linux rook.service has StartLimitBurst=5, StartLimitIntervalSec=300.


def path():
    """Rook's state folder, as desk.state_dir() finds it, without importing desk."""
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "rook/start-failures.json"


def failed(now=None):
    """Count one failed start. On the fifth in WINDOW seconds, post one notification and exit 0."""
    now = time.time() if now is None else now
    target = path()
    try:
        times = [t for t in json.loads(target.read_text()) if isinstance(t, (int, float)) and 0 <= now - t < WINDOW]
    except (OSError, ValueError, TypeError):
        times = []
    times.append(now)
    if len(times) < LIMIT:
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(times))
        except OSError:
            pass
        return
    target.unlink(missing_ok=True)  # A later start by hand gets five tries again.
    if recovered():
        print("Rook failed to start after a deploy, so the recovery tool put the build before it back.",
              file=sys.stderr, flush=True)
        os._exit(1)  # launchd starts the build that was put back.
    if sys.platform == "win32":
        text = f"Rook stopped after {LIMIT} failed starts. See the details in .local/state/rook/rook.err.log."
        print(text, file=sys.stderr, flush=True)
        if helper := os.environ.get("ROOK_HELPER"):
            try:
                subprocess.run([helper, "notify", "--title", "Rook stopped", "--body", text],
                               creationflags=subprocess.CREATE_NO_WINDOW, timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                pass
        os._exit(0)
    label = os.environ.get("ROOK_LAUNCHD_LABEL") or "com.rook.companion"
    text = (f"Rook failed to start {LIMIT} times, so it stopped: the reason is in ~/Library/Logs/rook.err.log, and "
            f"launchctl kickstart gui/{os.getuid()}/{label} starts it again.")
    try:
        subprocess.run(["osascript", "-e", f'display notification "{text}" with title "Rook stopped"'],
                       capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        pass
    print(f"Rook stopped after {LIMIT} failed starts in {WINDOW // 60} minutes. {text}", file=sys.stderr, flush=True)
    os._exit(0)


def _python_exe(data_dir):
    """Resolve a runnable venv Python when invoked through the Tier 2 Rook.app shim (without importing desk)."""
    exe = Path(sys.executable)
    if len(exe.parents) > 2 and exe.parent.name == "MacOS":
        meta_path = exe.parents[1] / "Resources/rook-venv.json"
        if meta_path.is_file():
            candidates = []
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                site_pkg = meta.get("site_packages") if isinstance(meta, dict) else None
                if isinstance(site_pkg, str) and site_pkg and len(Path(site_pkg).parents) > 2:
                    candidates.append(Path(site_pkg).parents[2] / "bin/python")
            except (OSError, ValueError):
                pass
            candidates.append(data_dir / "rook/venv/bin/python")
            for candidate in candidates:
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    return str(candidate)
    return sys.executable


def recovered():
    """Run the recovery tool, which restarts nothing here: this exit does. Return whether it rolled a deploy back."""
    data_dir = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    tool = data_dir / "rook/recover.py"
    options = {}
    if sys.platform == "win32":
        tool = tool.parent / "recovery/recover.py"
        options["creationflags"] = subprocess.CREATE_NO_WINDOW
    if not tool.is_file():
        return False
    try:
        return subprocess.run([_python_exe(data_dir), str(tool), "--no-service"], capture_output=True,
                              timeout=60, **options).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def cleared():
    """A good start: forget the failures."""
    path().unlink(missing_ok=True)


def install(platform=None):
    """On macOS and Windows, count every uncaught error as a failed start. Return whether it is on."""
    if (platform or sys.platform) not in ("darwin", "win32"):
        return False
    default = sys.excepthook

    def hook(kind, error, trace):
        default(kind, error, trace)
        if not issubclass(kind, KeyboardInterrupt):
            sys.stderr.flush()
            failed()

    sys.excepthook = hook
    return True


def check():
    import shlex
    import tempfile
    here = Path(__file__).resolve()
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder)
        stand_in = base / "bin/osascript"
        stand_in.parent.mkdir()
        calls = base / "osascript.log"
        stand_in.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> {shlex.quote(str(calls))}\n")
        stand_in.chmod(0o755)
        state = base / "state"
        env = {**os.environ, "XDG_STATE_HOME": str(state), "PATH": f"{stand_in.parent}:{os.environ.get('PATH', '')}",
               "ROOK_LAUNCHD_LABEL": "com.rook.checktest"}
        record = state / "rook/start-failures.json"

        def start(platform, fail=True):
            """A start that dies before any of Rook's code runs, as an import error does."""
            code = (f"import sys; sys.path.insert(0, {str(here.parent)!r}); import start_limit; "
                    f"start_limit.install({platform!r}); " + ("import no_such_rook_module" if fail else
                                                             "start_limit.cleared()"))
            return subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=30)

        # 1. Five fast failures on a Mac: four exit 1, the fifth notifies once and exits 0, and the count is gone.
        codes = [start("darwin").returncode for _ in range(LIMIT)]
        assert codes == [1] * (LIMIT - 1) + [0], codes
        lines = calls.read_text().splitlines()
        assert len(lines) == 1 and 'with title "Rook stopped"' in lines[0] and "rook.err.log" in lines[0] \
            and "launchctl kickstart gui/" in lines[0] and "com.rook.checktest" in lines[0], lines
        assert not record.exists()
        # 2. Four failures, then a good start, clears it: four more failures stop nothing.
        calls.unlink()
        for _ in range(LIMIT - 1):
            assert start("darwin").returncode == 1
        assert len(json.loads(record.read_text())) == LIMIT - 1
        assert start("darwin", fail=False).returncode == 0 and not record.exists()
        for _ in range(LIMIT - 1):
            assert start("darwin").returncode == 1
        assert not calls.exists()
        # 3. A failure older than WINDOW seconds does not count.
        now = time.time()
        record.write_text(json.dumps([now - WINDOW - 1] * 3 + [now - 10]))
        assert start("darwin").returncode == 1 and not calls.exists()
        assert len(json.loads(record.read_text())) == 2
        # 4. A deploy that never got ready: the recovery tool rolls it back, so the fifth failure exits 1 for launchd
        # to start the build before, with no notification. A tool that finds nothing to roll back changes nothing.
        data = base / "data"
        env["XDG_DATA_HOME"] = str(data)
        (data / "rook").mkdir(parents=True)
        (data / "rook/recover.py").write_text("import sys\nsys.exit(0 if '--no-service' in sys.argv else 1)\n")
        record.unlink(missing_ok=True)
        assert [start("darwin").returncode for _ in range(LIMIT)] == [1] * LIMIT and not calls.exists()
        (data / "rook/recover.py").write_text("import sys\nsys.exit(2)\n")
        assert [start("darwin").returncode for _ in range(LIMIT)] == [1] * (LIMIT - 1) + [0] and calls.exists()
        calls.unlink()
        # 5. Linux: install does nothing, so a failed start neither counts nor notifies, and excepthook stays as it was.
        record.unlink(missing_ok=True)
        assert start("linux").returncode == 1 and not record.exists() and not calls.exists()
        before_hook = sys.excepthook
        assert install("linux") is False and sys.excepthook is before_hook
        # 6. Tier 2 Rook.app shim resolves back to the self-contained venv Python for recover.py.
        from unittest.mock import patch
        venv_py = base / "t2/venv/bin/python"
        site_pkg = base / "t2/venv/lib/python3.12/site-packages"
        shim = base / "t2/Rook.app/Contents/MacOS/Rook"
        res = base / "t2/Rook.app/Contents/Resources"
        for d in (venv_py.parent, site_pkg, shim.parent, res):
            d.mkdir(parents=True)
        venv_py.write_text("#!/bin/sh\n")
        venv_py.chmod(0o755)
        shim.write_text("#!/bin/sh\n")
        shim.chmod(0o755)
        (res / "rook-venv.json").write_text(json.dumps({"python_home": str(base / "pyhome"),
                                                        "site_packages": str(site_pkg)}))
        with patch.object(sys, "executable", str(shim)):
            assert _python_exe(data) == str(venv_py)
    print("Start limit: all checks passed.")


if __name__ == "__main__":
    if sys.argv[1:] != ["--check"]:
        sys.exit("Usage: python3 start_limit.py --check")
    import desk
    desk.refuse_real_state()
    check()
