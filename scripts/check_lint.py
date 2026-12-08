#!/usr/bin/env python3
"""Fast static lint: Rook's own AST rules, then ruff's bug rules from ruff.toml. It reads only the repo.

Rook's rules:
  relay-sqlite   desktop/relay.py never calls sqlite3.connect. It reaches the database through the daemon or journal.
  t3-timeout     A desktop module never gives a t3 command to subprocess.run with a timeout. A timeout there kills t3
                 with SIGKILL, and the AppImage mount stays. watch.run ends it with TERM first.
  bare-except    No bare "except:" in desktop/ or scripts/.
  submit-await   Companion.submit in desktop/rook.py has no await between the take of the held report and
                 self.harness.turn, so nothing can come between the take, the registration and the send.
ruff runs from PATH, else through "uvx --offline ruff". Without either, the ruff part is skipped with a note.
BASELINE holds the ruff findings that were in the code when this check began. It may only shrink.
"""
import ast
from collections import Counter
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
FOLDERS = ("desktop", "scripts")
# Functions that ran t3 under subprocess.run with a timeout before this check began. Move each to watch.run.
T3_TIMEOUT_KNOWN = {("desktop/onboard.py", "t3_starters"), ("desktop/onboard.py", "onboard_command.builder_threads"),
                    ("desktop/onboard.py", "onboard_command.start_builder"),
                    ("desktop/onboard.py", "onboard_command.make_first_project")}
# "path code name": count. Each name is the first `quoted` word of ruff's message.
BASELINE = Counter("""\
desktop/agent_inbox.py F401 shutil
desktop/agy_harness.py F821 check
desktop/familiars_capture.py F841 st
desktop/familiars_capture.py F841 w
desktop/flights_capture.py F821 step
desktop/flights_capture.py F841 rclock
desktop/icons_read.py F841 done
desktop/overlay.py F821 Path
desktop/overlay.py F841 z
desktop/relay.py F401 settings.DATA
desktop/relay.py F401 settings.DEFAULT_THEME_PACK
desktop/relay.py F401 settings.FONTS
desktop/relay.py F401 settings.LISTEN_AFTER
desktop/relay.py F401 settings.OVERLAY
desktop/relay.py F401 settings.RECORDING_MINUTES
desktop/relay.py F401 settings.SMART_TURN
desktop/relay.py F401 settings.SMART_TURN_THRESHOLD
desktop/relay.py F401 settings.SPEAK_THOUGHTS
desktop/relay.py F401 settings.THEMES_DIR
desktop/relay.py F401 settings._LIGHT_DUSTS_CACHE
desktop/relay.py F401 settings.voice_python
desktop/relay.py F821 run_check
desktop/render.py F841 size
desktop/rook.py F402 machine
desktop/rook.py F402 machine
desktop/rook.py F402 machine
desktop/rook.py F821 run_check
desktop/rook.py F841 st_warm_task
desktop/rook_checks.py F841 old_bt
desktop/rook_checks.py F841 real_render
desktop/rook_checks.py F841 render_calls_before
desktop/speech.py F401 shutil
desktop/watch.py F841 run
""".splitlines())


def sources():
    """Each (repo-relative path, text) of the Python files in FOLDERS."""
    for folder in FOLDERS:
        for path in sorted((ROOT / folder).glob("*.py")):
            yield path.relative_to(ROOT).as_posix(), path.read_text()


def scoped(tree):
    """Yield (qualified name of the enclosing function or class, node) for every node in tree."""
    def walk(node, scope):
        for child in ast.iter_child_nodes(node):
            inner = f"{scope}.{child.name}".lstrip(".") if isinstance(
                child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else scope
            yield scope, child
            yield from walk(child, inner)
    yield from walk(tree, "")


def is_t3_argv(node):
    """Whether node is a t3 argv: a literal list starting with "t3", or a call of t3_on."""
    if isinstance(node, (ast.List, ast.Tuple)) and node.elts:
        return isinstance(node.elts[0], ast.Constant) and node.elts[0].value == "t3"
    if isinstance(node, ast.Call):
        func = node.func
        return (isinstance(func, ast.Name) and func.id == "t3_on") or (
            isinstance(func, ast.Attribute) and func.attr == "t3_on")
    return False


def submit_problems(tree):
    """The awaits in Companion.submit between the take of the held report and self.harness.turn."""
    company = next((n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Companion"), None)
    submit = company and next((n for n in company.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "submit"),
                              None)
    if not submit:
        return ["Companion.submit was not found: update the submit-await rule"]
    takes = [n.lineno for n in ast.walk(submit) if isinstance(n, ast.Assign) and any(
        isinstance(t, ast.Tuple) and "self.held_note" in map(ast.unparse, t.elts) for t in n.targets)]
    sends = [n.lineno for n in ast.walk(submit) if isinstance(n, ast.Call) and ast.unparse(n.func) == "self.harness.turn"]
    if not takes or not sends:
        return ["Companion.submit has no take of self.held_note or no self.harness.turn: update the submit-await rule"]
    start, end = min(takes), min(sends)
    return [f"line {n.lineno}: an await between the held report's take (line {start}) and self.harness.turn "
            f"(line {end})" for n in ast.walk(submit)
            if isinstance(n, (ast.Await, ast.AsyncFor, ast.AsyncWith)) and start < n.lineno < end]


def rook_rules():
    """Rook's AST rules. Each file is parsed only when its text could break a rule."""
    problems = []
    for rel, text in sources():
        bare = re.search(r"\bexcept\s*:", text)
        sqlite = rel == "desktop/relay.py" and "connect" in text
        t3 = (rel.startswith("desktop/") and not rel.endswith("_checks.py")
              and re.search(r"subprocess\.run\(\s*(\[\s*[\"']t3[\"']|(\w+\.)?t3_on\()", text))
        if not (bare or sqlite or t3 or rel == "desktop/rook.py"):
            continue
        tree = ast.parse(text, rel)
        for scope, node in scoped(tree) if bare or sqlite or t3 else ():
            if bare and isinstance(node, ast.ExceptHandler) and node.type is None:
                problems.append(f"{rel}:{node.lineno}: bare-except: name the exceptions to catch")
            if not isinstance(node, ast.Call):
                continue
            call = ast.unparse(node.func)
            if sqlite and call == "sqlite3.connect":
                problems.append(f"{rel}:{node.lineno}: relay-sqlite: go through the daemon or journal")
            if (t3 and call == "subprocess.run" and node.args and is_t3_argv(node.args[0])
                    and any(k.arg == "timeout" for k in node.keywords) and (rel, scope) not in T3_TIMEOUT_KNOWN):
                problems.append(f"{rel}:{node.lineno}: t3-timeout: in {scope or 'module'}, use watch.run, which "
                                "ends t3 with TERM so its mount does not stay")
        if rel == "desktop/rook.py":
            problems += [f"{rel}: submit-await: {line}" for line in submit_problems(tree)]
    return problems


def ruff_command():
    """The argv that runs ruff, or None."""
    if found := shutil.which("ruff"):
        return [found]
    if found := shutil.which("uvx"):
        return [found, "--offline", "ruff"]
    return None


def ruff_problems():
    """ruff's findings past BASELINE, and a note when ruff did not run."""
    command = ruff_command()
    if not command:
        return [], "ruff skipped: neither ruff nor uvx is on PATH"
    done = subprocess.run([*command, "check", "--no-cache", "--exit-zero", "--output-format", "json", *FOLDERS],
                          cwd=ROOT, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    try:
        found = json.loads(done.stdout)
    except ValueError:
        if command[-1] == "ruff" and len(command) == 3 and done.returncode == 1:  # uvx found no ruff offline.
            return [], f"ruff skipped: uvx has no ruff offline ({done.stderr.strip().splitlines()[0]})"
        return [f"ruff failed (exit {done.returncode}): {done.stderr.strip()[-500:]}"], None
    left = Counter(BASELINE)
    problems = []
    for item in found:
        rel = Path(item["filename"]).resolve().relative_to(ROOT).as_posix()
        name = re.search(r"`([^`]*)`", item["message"])
        key = f"{rel} {item['code']} {name.group(1) if name else ''}"
        if left[key] > 0:
            left[key] -= 1
        else:
            problems.append(f"{rel}:{item['location']['row']}: {item['code']}: {item['message']}")
    return problems, None


def main():
    problems = rook_rules()
    found, note = ruff_problems()
    problems += found
    for line in problems:
        print(f"FAIL: {line}")
    if note:
        print(note)
    if problems:
        sys.exit(f"Lint: {len(problems)} problem(s).")
    print(f"Lint: Rook's 4 rules{'' if note else ' and ruff'} pass over {', '.join(FOLDERS)}.")


if __name__ == "__main__":
    main()
