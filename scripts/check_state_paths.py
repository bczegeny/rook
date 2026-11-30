#!/usr/bin/env python3
"""Two checks that a self-check cannot reach the owner's real state.

  check_state_paths.py --paths PYTHON...   Paths are worked out when they are used. Each Python imports every module
                                           in desktop/ with HOME and the XDG folders in scratch folder A, then moves
                                           them to scratch folder B. Every path a module holds must now answer under
                                           B. A path still under A was fixed when the module was imported.
  check_state_paths.py --guard PYTHON...   The check guard. Every check that scripts/release-checks runs calls
                                           desk.refuse_real_state() on its own entry point, and refuses to start with
                                           HOME outside scratch, with CLAUDE_PROJECT_DIR set, or with a working folder
                                           outside scratch. It refuses before it writes anything.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
DESKTOP = ROOT / "desktop"
FOLDERS = {"HOME": "home", "XDG_STATE_HOME": "state", "XDG_CONFIG_HOME": "config", "XDG_DATA_HOME": "data",
           "XDG_CACHE_HOME": "cache", "XDG_RUNTIME_DIR": "run", "CLAUDE_CONFIG_DIR": "claude", "CODEX_HOME": "codex",
           "PI_CODING_AGENT_DIR": "pi"}
MARK = ".rook-check-scratch"  # desk.CHECK_SCRATCH_MARK: the file a check run leaves in the scratch folder it made.


def point_at(base):
    """Make each folder under base, and point the environment at it."""
    for name, sub in FOLDERS.items():
        os.makedirs(f"{base}/{sub}", mode=0o700, exist_ok=True)
        os.environ[name] = f"{base}/{sub}"
    os.environ.pop("PI_CODING_AGENT_SESSION_DIR", None)


def held_paths(value, depth=0):
    """Yield every str or path inside value, through containers a few levels down."""
    if isinstance(value, (str, os.PathLike)):
        yield os.fspath(value) if isinstance(value, os.PathLike) else value
    elif depth < 3 and isinstance(value, (tuple, list, set, frozenset)):
        for item in value:
            yield from held_paths(item, depth + 1)
    elif depth < 3 and isinstance(value, dict):
        for key, item in value.items():
            yield from held_paths(key, depth + 1)
            yield from held_paths(item, depth + 1)


def scan():
    """Child: import every module under base A, move to base B, and print what still answers under A."""
    import importlib
    import types
    with tempfile.TemporaryDirectory(prefix="rk-a-") as a, tempfile.TemporaryDirectory(prefix="rk-b-") as b:
        point_at(a)
        os.chdir(a)
        sys.path.insert(0, str(DESKTOP))
        imported, missing = {}, {}
        for path in sorted(DESKTOP.glob("*.py")):
            try:
                imported[path.stem] = importlib.import_module(path.stem)
            except ModuleNotFoundError as error:  # A third-party module this Python lacks. Another Python covers it.
                missing[path.stem] = str(error)
        point_at(b)
        os.chdir(b)
        fixed = []
        for name, module in imported.items():
            values = []
            for attr, value in vars(module).items():
                values.append((attr, value))
                if isinstance(value, types.FunctionType) and value.__module__ == name:
                    values += [(f"{attr}() default", d) for d in (value.__defaults__ or ())]
                    values += [(f"{attr}() default {k}", d) for k, d in (value.__kwdefaults__ or {}).items()]
                elif isinstance(value, type) and value.__module__ == name:
                    values += [(f"{attr}.{k}", v) for k, v in vars(value).items()]
            for attr, value in values:
                try:
                    found = [text for text in held_paths(value) if a in text]
                except Exception:  # A held path that cannot be worked out here is not one fixed under A.
                    continue
                if found:
                    fixed.append(f"{name}.{attr} = {found[0].replace(a, '<A>')}")
        print(json.dumps({"imported": sorted(imported), "missing": missing, "fixed": sorted(set(fixed))}))


def check_paths(pythons):
    imported, missing, fixed = set(), {}, set()
    for python in pythons:
        done = subprocess.run([python, "-I", "-B", __file__, "--scan"], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL)
        if done.returncode != 0:
            sys.exit(f"The scan under {python} failed:\n{done.stderr[-2000:]}")
        out = json.loads(done.stdout.splitlines()[-1])
        imported |= set(out["imported"])
        missing |= out["missing"]
        fixed |= set(out["fixed"])
    for name in sorted(set(missing) - imported):
        print(f"not imported by any Python here, so not checked: {name} ({missing[name]})")
    for line in sorted(fixed):
        print(f"FIXED AT IMPORT: {line}")
    assert imported, "no module imported"
    assert not fixed, f"{len(fixed)} paths were fixed at import"
    print(f"State paths: {len(imported)} modules imported, and every path they hold is worked out when it is used.")


def entry_points():
    """Each (python, file, args) that scripts/release-checks runs, read from its run lines."""
    text = (ROOT / "scripts/release-checks").read_text()
    found = []
    for flags in re.findall(r"^for flag in ([a-z ]+);", text, re.M):
        found += [("PY", "desktop/rook.py", [f"--check-{flag}"]) for flag in flags.split()]
    for python, file, args in re.findall(r'^\s*run [\w-]+ "\$(PY|SYS_PY)" (desktop/\S+\.py) ?(.*)$', text, re.M):
        found.append((python, file, args.split()))  # The scripts/ checks read only the repo, so they are left out.
    return found


def check_guard(py, sys_py, only=()):
    """Run each check entry point started the wrong way, and see it refuse at once and write nothing."""
    entries = [e for e in entry_points() if not only or f"{e[1]} {' '.join(e[2])}".strip() in only]
    assert entries, "no check entry point was found in scripts/release-checks"
    unguarded = sorted({file for _, file, _ in entries
                        if "refuse_real_state()" not in (ROOT / file).read_text()})
    assert not unguarded or only, f"check entry points that do not call desk.refuse_real_state(): {unguarded}"
    problems = []
    with tempfile.TemporaryDirectory(prefix="rk-guard-") as scratch:
        good = Path(scratch, "good")
        good.mkdir()
        Path(good, MARK).touch()
        point_at(good)
        os.chdir(good)
        for name in [n for n in os.environ if n.startswith("GIT_") or n == "CLAUDE_PROJECT_DIR"]:
            del os.environ[name]
        cases = {"the real HOME": ("HOME", "decoy-home"), "CLAUDE_PROJECT_DIR set": ("CLAUDE_PROJECT_DIR", "decoy-project"),
                 "a working folder outside scratch": ("cwd", "decoy-work")}
        for python, file, args in entries:
            for case, (name, decoy) in cases.items():
                folder = Path(scratch, f"{decoy}-{Path(file).stem}-{'-'.join(args)}")
                folder.mkdir()
                env = dict(os.environ)
                if name == "HOME":  # A HOME with no scratch mark, as the owner's own is, with every folder under it.
                    env |= {key: str(folder / sub) for key, sub in FOLDERS.items() if key != "HOME"}
                    env["HOME"] = str(folder)
                elif name == "CLAUDE_PROJECT_DIR":
                    env[name] = str(folder)
                done = subprocess.run([py if python == "PY" else sys_py, str(ROOT / file), *args], env=env,
                                      cwd=folder if name == "cwd" else good, capture_output=True, text=True,
                                      stdin=subprocess.DEVNULL)
                lines = (done.stderr.strip() or done.stdout.strip()).splitlines()
                wrote = [str(p.relative_to(folder)) for p in folder.rglob("*")]
                label = f"{file} {' '.join(args)}".strip()
                if done.returncode == 0 or not lines or not lines[-1].startswith("Check refused:"):
                    problems.append(f"{label} with {case} did not refuse (exit {done.returncode}): "
                                    f"{lines[-1] if lines else 'no output'}")
                elif str(folder) not in lines[-1] and name != "CLAUDE_PROJECT_DIR":
                    problems.append(f"{label} with {case} refused without naming {folder}: {lines[-1]}")
                if wrote:
                    problems.append(f"{label} with {case} wrote {wrote[:3]} into the decoy")
    for line in problems:
        print(f"FAIL: {line}")
    assert not problems, f"{len(problems)} checks were not refused before a write"
    print(f"Check guard: {len(entries)} check entry points each refuse {len(cases)} wrong starts and write nothing.")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--scan"]:
        scan()
    elif sys.argv[1:2] == ["--paths"] and len(sys.argv) > 2:
        check_paths(sys.argv[2:])
    elif sys.argv[1:2] == ["--guard"] and len(sys.argv) > 3:
        check_guard(sys.argv[2], sys.argv[3], tuple(sys.argv[4:]))
    else:
        sys.exit(__doc__)
