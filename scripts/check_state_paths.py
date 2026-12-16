#!/usr/bin/env python3
"""Two checks that a self-check cannot reach the owner's real state.

  check_state_paths.py --paths PYTHON...   Paths are worked out when they are used. Each Python imports every module
                                           in desktop/, plugins/ and scripts/ with HOME and the XDG folders in scratch
                                           folder A, then moves them to scratch folder B. Every path a module holds
                                           must now answer under B. A path still under A was fixed at import. A module
                                           that no Python here can import fails the check, unless SKIP names it.
                                           It sees module names, class names, default arguments, and what tuples,
                                           lists, sets and dicts hold. It cannot see a path held on an object made at
                                           import (an instance's own attributes), in a closure, or in a cache filled
                                           by a later call.
  check_state_paths.py --guard PYTHON...   The check guard. It finds every check entry point: each one that
                                           scripts/release-checks runs, each "--check..." flag a desktop module holds,
                                           and each module whose __main__ block calls check(), _check() or
                                           _self_check(). Each must call desk.refuse_real_state(), and refuse to start
                                           with HOME outside scratch, with CLAUDE_PROJECT_DIR set, with a working
                                           folder outside scratch, or with the owner's user bus. It refuses before it
                                           writes anything. A self-check written inline in a __main__ block, as in the
                                           icons_*.py files, is not found.
"""
import ast
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
DESKTOP = ROOT / "desktop"
FOLDERS = {"HOME": "home", "XDG_STATE_HOME": "state", "XDG_CONFIG_HOME": "config", "XDG_DATA_HOME": "data",
           "XDG_CACHE_HOME": "cache", "XDG_RUNTIME_DIR": "run", "CLAUDE_CONFIG_DIR": "claude", "CODEX_HOME": "codex",
           "PI_CODING_AGENT_DIR": "pi"}
MARK = ".rook-check-scratch"  # desk.CHECK_SCRATCH_MARK: the file a check run leaves in the scratch folder it made.
# Modules the path check may leave out when no Python here imports them, each with its reason.
SKIP = {"render_tool": "it needs the mcp package, which only a Rook venv has"}
# Check entry points the guard check leaves alone, each with its reason.
EXEMPT = {"desktop/constellation.py": "its check is layout maths: it reads no file and no environment",
          "desktop/draw.py": "its check is pure in-memory slide parsing and Board queues: it reads no file and no environment",
          "desktop/filament.py": "its check is drawing maths: it reads no file and no environment",
          "desktop/mac_host.py": "--check-access is a runtime macOS TCC query and --self-check only uses a temp dir"}


def modules():
    """Each (name, path) the path check imports: desktop/, scripts/ and every plugin's Python files."""
    found = [(p.stem, p) for p in sorted(DESKTOP.glob("*.py"))]
    found += [(f"scripts_{p.stem}", p) for p in sorted((ROOT / "scripts").glob("*.py"))]
    found += [("plugins_" + "_".join(p.relative_to(ROOT / "plugins").with_suffix("").parts), p)
              for p in sorted((ROOT / "plugins").rglob("*.py"))]
    return found


def point_at(base):
    """Make each folder under base, and point the environment at it."""
    for name, sub in FOLDERS.items():
        os.makedirs(f"{base}/{sub}", mode=0o700, exist_ok=True)
        os.environ[name] = f"{base}/{sub}"
    os.environ.pop("PI_CODING_AGENT_SESSION_DIR", None)


def held_paths(value, seen):
    """Yield every str or path inside value, through every container it holds. seen stops a loop of containers."""
    if isinstance(value, (str, os.PathLike)):
        yield os.fspath(value) if isinstance(value, os.PathLike) else value
    elif isinstance(value, (tuple, list, set, frozenset, dict)) and id(value) not in seen:
        seen.add(id(value))
        for item in (value if not isinstance(value, dict) else [x for pair in value.items() for x in pair]):
            yield from held_paths(item, seen)


def scan():
    """Child: import every module under base A, move to base B, and print what still answers under A."""
    import importlib.util
    import types
    with tempfile.TemporaryDirectory(prefix="rk-a-") as a, tempfile.TemporaryDirectory(prefix="rk-b-") as b:
        point_at(a)
        os.chdir(a)
        sys.path.insert(0, str(DESKTOP))
        imported, missing = {}, {}
        for name, path in modules():
            try:
                if path.parent == DESKTOP:
                    imported[name] = importlib.import_module(name)
                else:
                    spec = importlib.util.spec_from_file_location(name, path)
                    module = importlib.util.module_from_spec(spec)
                    sys.modules[name] = module
                    spec.loader.exec_module(module)
                    imported[name] = module
            except BaseException as error:  # Another Python may import it. The parent fails it if none does.
                missing[name] = f"{type(error).__name__}: {error}"
        point_at(b)
        os.chdir(b)
        fixed, unread = [], []
        for name, module in imported.items():
            values = []
            for attr, value in vars(module).items():
                values.append((attr, value))
                if isinstance(value, types.FunctionType) and value.__module__ == module.__name__:
                    values += [(f"{attr}() default", d) for d in (value.__defaults__ or ())]
                    values += [(f"{attr}() default {k}", d) for k, d in (value.__kwdefaults__ or {}).items()]
                elif isinstance(value, type) and value.__module__ == module.__name__:
                    values += [(f"{attr}.{k}", v) for k, v in vars(value).items()]
            for attr, value in values:
                try:
                    found = [text for text in held_paths(value, set()) if a in text]
                except Exception as error:
                    unread.append(f"{name}.{attr}: {type(error).__name__}: {error}")
                    continue
                if found:
                    fixed.append(f"{name}.{attr} = {found[0].replace(a, '<A>')}")
        print(json.dumps({"imported": sorted(imported), "missing": missing, "fixed": sorted(set(fixed)),
                          "unread": sorted(set(unread))}))


def check_paths(pythons):
    imported, missing, fixed, unread = set(), {}, set(), set()
    for python in pythons:
        done = subprocess.run([python, "-I", "-B", __file__, "--scan"], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL)
        if done.returncode != 0:
            sys.exit(f"The scan under {python} failed:\n{done.stderr[-2000:]}")
        out = json.loads(done.stdout.splitlines()[-1])
        imported |= set(out["imported"])
        missing |= {name: f"{error} (under {python})" for name, error in out["missing"].items()}
        fixed |= set(out["fixed"])
        unread |= set(out["unread"])
    failed = sorted(set(missing) - imported - set(SKIP))
    for name in sorted(set(missing) & set(SKIP) - imported):
        print(f"skipped: {name}, because {SKIP[name]} ({missing[name]})")
    for name in failed:
        print(f"NOT IMPORTED: {name}: {missing[name]}")
    for line in sorted(unread):
        print(f"COULD NOT READ: {line}")
    for line in sorted(fixed):
        print(f"FIXED AT IMPORT: {line}")
    assert imported, "no module imported"
    assert not failed, f"{len(failed)} modules could not be imported, so their paths were not checked"
    assert not unread, f"{len(unread)} values could not be read"
    assert not fixed, f"{len(fixed)} paths were fixed at import"
    print(f"State paths: {len(imported)} modules imported, and every path they hold is worked out when it is used.")


def runner_entries():
    """Each (python, file, args) that scripts/release-checks runs, read from its run lines."""
    text = (ROOT / "scripts/release-checks").read_text()
    found = []
    for flags in re.findall(r"^for flag in ([a-z ]+);", text, re.M):
        found += [("PY", "desktop/rook.py", [f"--check-{flag}"]) for flag in flags.split()]
    for python, file, args in re.findall(r'^\s*(?:run|run_pure|named) [\w-]+ "\$(PY|SYS_PY)" (desktop/\S+\.py) ?(.*)$', text, re.M):
        found.append((python, file, args.split()))  # The scripts/ checks read only the repo, so they are left out.
    return found


def entry_points():
    """Every check entry point: the runner's, plus each one found by reading the desktop modules."""
    found = runner_entries()
    python_of = {file: python for python, file, _ in found}
    for path in sorted(DESKTOP.glob("*.py")):
        file = f"desktop/{path.name.replace('_checks.py', '.py')}"  # A module's flags, its check file's included.
        tree = ast.parse(path.read_text())
        flags = sorted({node.value for node in ast.walk(tree) if isinstance(node, ast.Constant)
                        and isinstance(node.value, str) and re.fullmatch(r"--check[\w-]*", node.value)})
        main = [node for node in tree.body if isinstance(node, ast.If) and "__main__" in ast.dump(node.test)]
        calls_check = any(isinstance(node, ast.Name) and node.id in ("check", "_check", "_self_check")
                          for block in main for node in ast.walk(block))
        python = python_of.get(file, "SYS_PY")
        found += [(python, file, [flag]) for flag in flags]
        if calls_check and not flags and file not in python_of:
            found.append((python, file, []))
    unique = {(file, tuple(args)): (python, file, args) for python, file, args in found if file not in EXEMPT}
    return list(unique.values())


def check_guard(py, sys_py, only=()):
    """Run each check entry point started the wrong way, and see it refuse at once and write nothing."""
    # Check the runner's PATH before trying either command, so a missing guard never runs the real tool.
    if scratch_root := next((p for p in Path.cwd().parents if (p / MARK).is_file()), None):
        for tool in ("launchctl", "systemctl"):
            found = shutil.which(tool)
            guard = scratch_root / "guard" / tool
            assert found and Path(found).resolve() == guard.resolve(), (tool, found)
            done = subprocess.run([guard], capture_output=True, text=True)
            assert done.returncode == 97 and done.stderr.strip() == f"guard: a check called the real {tool}", done
    entries = [e for e in entry_points() if not only or f"{e[1]} {' '.join(e[2])}".strip() in only]
    assert entries, "no check entry point was found"
    unguarded = sorted({file for _, file, _ in entries
                        if "refuse_real_state()" not in (ROOT / file).read_text()})
    assert not unguarded or only, f"check entry points that do not call desk.refuse_real_state(): {unguarded}"
    with tempfile.TemporaryDirectory(prefix="rk-guard-") as scratch:
        good = Path(scratch, "good")
        good.mkdir()
        Path(good, MARK).touch()
        point_at(good)
        os.chdir(good)
        for name in [n for n in os.environ if n.startswith("GIT_") or n == "CLAUDE_PROJECT_DIR"]:
            del os.environ[name]
        os.environ.pop("DBUS_SESSION_BUS_ADDRESS", None)
        # The bus case names a socket that does not exist in the real runtime folder, so a check that fails to refuse
        # cannot reach the owner's bus.
        cases = {"the real HOME": ("HOME", "decoy-home"), "CLAUDE_PROJECT_DIR set": ("CLAUDE_PROJECT_DIR", "decoy-project"),
                 "a working folder outside scratch": ("cwd", "decoy-work"),
                 "the owner's user bus": ("DBUS_SESSION_BUS_ADDRESS", "decoy-bus")}

        def check_entry(entry):
            python, file, args = entry
            problems = []
            for case, (name, decoy) in cases.items():
                folder = Path(scratch, f"{decoy}-{Path(file).stem}-{'-'.join(args)}")
                folder.mkdir()
                env = dict(os.environ)
                if name == "HOME":  # A HOME with no scratch mark, as the owner's own is, with every folder under it.
                    env |= {key: str(folder / sub) for key, sub in FOLDERS.items() if key != "HOME"}
                    env["HOME"] = str(folder)
                elif name == "CLAUDE_PROJECT_DIR":
                    env[name] = str(folder)
                elif name == "DBUS_SESSION_BUS_ADDRESS":
                    env[name] = f"unix:path=/run/user/{os.getuid()}/rook-check-decoy-bus-{os.getpid()}"
                done = subprocess.run([py if python == "PY" else sys_py, str(ROOT / file), *args], env=env,
                                      cwd=folder if name == "cwd" else good, capture_output=True, text=True,
                                      stdin=subprocess.DEVNULL)
                lines = (done.stderr.strip() or done.stdout.strip()).splitlines()
                wrote = [str(p.relative_to(folder)) for p in folder.rglob("*")]
                label = f"{file} {' '.join(args)}".strip()
                if done.returncode == 0 or not lines or not lines[-1].startswith("Check refused:"):
                    problems.append(f"{label} with {case} did not refuse (exit {done.returncode}): "
                                    f"{lines[-1] if lines else 'no output'}")
                elif name in ("HOME", "cwd") and str(folder) not in lines[-1]:
                    problems.append(f"{label} with {case} refused without naming {folder}: {lines[-1]}")
                if wrote:
                    problems.append(f"{label} with {case} wrote {wrote[:3]} into the decoy")
            return problems

        # Each entry has its own decoys. Report failures in the original order.
        with ThreadPoolExecutor(max_workers=4) as pool:
            problems = [line for result in pool.map(check_entry, entries) for line in result]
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
