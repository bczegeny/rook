"""What a deploy needs, worked out from the code: nothing, a reload of a child Rook supervises, or a restart.

relay.py needs FROM [TO] compares two commits, and relay.py needs --files PATH... takes the changed files. Each
long-lived process is an entry file in PROCESSES. A process needs new code only when a module it loads changes in a
part it can reach: its import-time code, or a function, class or value that its code names. Both commits are read,
so a name that either one reaches counts. Code that runs only under a --check flag never runs in a live process, so
it counts as unreached. Anything this module cannot read or does not know needs a restart.

Standard library only. Run this file with --check to check it.
"""
import ast
from collections import deque
from fnmatch import fnmatch
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent

# The long-lived processes, by entry file, and the smallest step that loads new code into each. A restart starts every
# one of them again. The check fails when a process starts a Python file that this table and PER_USE do not name.
# Rook swaps its speech worker only for a voice change, and that swap stops speech that runs past a minute, so it is no
# safe reload. The tool servers run under the agent, so only a new agent session, a restart, starts them again.
PROCESSES = (
    ("desktop/rook.py", "Rook itself", "restart"),
    ("desktop/overlay.py", "the overlay", "reload overlay"),
    ("desktop/speech.py", "the speech worker", "restart"),
    ("desktop/render_tool.py", "the render tool server", "restart"),
    ("wow/gamedata.py", "the game tool server", "restart"),
)
# Files that run as a new process for each use, so the next use loads the code on disk. relay.py loads the game part's
# commands for each command, and plugin_loader reads both files' text afresh at each call. Antigravity runs
# antigravity_home.py's guard as a new process for each tool call.
PER_USE = ("desktop/relay.py", "wow/relay_commands.py", "desktop/antigravity_home.py")
# Paths that are not modules, first match first. The step is a step, or the modules that cache those files, and then
# the step is what each process that loads one of them needs. A path that matches no row needs a restart.
FILES = (
    (("docs/*", "README.md", "INSTALL.md", "LICENSE", ".gitignore"), "nothing", "no running process reads it"),
    (("scripts/*",), "nothing", "Rook never runs the build and check tools"),
    (("memory/*",), "nothing", "Rook does not read its copy of the shared memory system; relay.py memory "
                               "install-shared installs it"),
    (("phone/*",), "nothing", "the phone server reads each app file from disk when a phone asks for it"),
    (("themes/*",), ("desktop/pack_player.py", "desktop/devs_pack.py"), "the modules that load theme packs keep them"),
    (("skills/*", "plugin/*", "plugins/*"), "restart", "the agent gets its copy of the skills when it starts"),
    (("prompts/*",), "restart", "Rook builds the prompt when the agent starts"),
)
STEPS = ("nothing", "reload overlay", "restart")  # Weakest first. A restart also starts a new overlay.
ALL = "all"  # A module whose every part counts as reached.


def is_module(path):
    """Whether a repository path is a module this analysis reads: desktop/*.py, or the local game plugin's wow/*.py."""
    return bool(re.fullmatch(r"(desktop|wow)/\w+\.py", path))


def _negates(test):
    return any(isinstance(node, (ast.Not, ast.Or, ast.NotEq, ast.NotIn, ast.IsNot)) for node in ast.walk(test))


def check_only(test):
    """Whether an if test can hold only for a process started with a --check flag: it names one, with no not or or."""
    return not _negates(test) and any(isinstance(node, ast.Constant) and isinstance(node.value, str)
                                      and node.value.startswith("--check") for node in ast.walk(test))


def main_only(test):
    """Whether an if test holds only when the module runs as __main__."""
    return not _negates(test) and any(isinstance(node, ast.Constant) and node.value == "__main__"
                                      for node in ast.walk(test))


def _plain(value):
    """Whether a value has no call in it, so binding it has no effect but the name."""
    return value is None or not any(isinstance(node, (ast.Call, ast.Await, ast.Yield, ast.YieldFrom, ast.NamedExpr))
                                    for node in ast.walk(value))


def _names(node):
    """The names a top-level statement binds and nothing else, or () for a statement whose running matters itself.
    A decorated definition runs its decorator at import, so it counts as import-time code."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and not node.decorator_list:
        return (node.name,)
    if isinstance(node, (ast.Assign, ast.AnnAssign)) and _plain(node.value):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        flat = [t for target in targets for t in (target.elts if isinstance(target, ast.Tuple) else [target])]
        if all(isinstance(t, ast.Name) for t in flat):
            return tuple(t.id for t in flat)
    return ()


class Module:
    """One module's parts: named parts, import-time code, and what each import binds."""

    def __init__(self, path, source, entry, tree):
        self.path, self.entry = path, entry
        parsed = ast.parse(source, path)
        self.modules, self.imported = {}, {}  # local name -> module path; local name -> (module path, name)
        # One pass makes the module as a live process runs it: what only a --check flag runs goes, and in a module that
        # is not the process's entry, so does what only runs as __main__, before the pass looks inside.
        todo = deque([parsed])
        while todo:
            node = todo.popleft()
            if isinstance(node, ast.If) and (check_only(node.test) or not entry and main_only(node.test)):
                node.body = [ast.Pass()]
            for kind, local, target in imports(node, tree):
                (self.modules if kind == "module" else self.imported)[local] = target
            todo.extend(ast.iter_child_nodes(node))
        self.named, self.body = {}, []
        for node in parsed.body:
            names = _names(node)
            for name in names:
                self.named.setdefault(name, []).append(node)
            if not names:
                self.body.append(node)
        self.tree, self._events = tree, {}

    def dumps(self):
        """Each named part's text as the parser reads it, and the import-time code's, to compare two versions."""
        return ({name: [ast.dump(node) for node in nodes] for name, nodes in self.named.items()},
                sorted(ast.dump(node) for node in self.body))

    def events(self, node):
        """What reaching one top-level statement reaches next, worked out once: ("chain", alias, attrs) for
        module.a.b, ("name", name), ("self",) for a lookup of this module's own names, ("module", path) or
        ("all", path) or ("take", (path, name)) for an import, and ("text", string) for a string."""
        if id(node) in self._events:
            return self._events[id(node)]
        found, inner, done = [], set(), set()
        for sub in ast.walk(node):  # Breadth first, so the outermost part of a.b.c comes before the inner ones.
            if isinstance(sub, ast.Attribute):
                inner.add(id(sub.value))
            if isinstance(sub, ast.Attribute) and id(sub) not in inner:  # The outermost part of a.b.c.
                attrs, base = [], sub
                while isinstance(base, ast.Attribute):
                    attrs.insert(0, base.attr)
                    base = base.value
                if isinstance(base, ast.Name):
                    done.add(id(base))
                    if base.id == "sys" and attrs[:1] == ["modules"]:  # A module looked up by name.
                        found.append(("self",))
                    elif base.id in self.modules:
                        found.append(("chain", base.id, attrs))
                    else:
                        found.append(("name", base.id))
            elif isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Load) and id(sub) not in done:
                found.append(("self",) if sub.id in ("globals", "vars") else ("name", sub.id))
            elif isinstance(sub, (ast.Import, ast.ImportFrom)):
                for kind, local, target in imports(sub, self.tree):
                    found.append(("take" if kind == "name" else kind, target))
                for alias in sub.names:  # Every name it imports, found or not, so the check knows a module from a script.
                    found.append(("tried", f"{sub.module}.{alias.name}" if isinstance(sub, ast.ImportFrom) else alias.name))
                if isinstance(sub, ast.ImportFrom) and sub.module:
                    found.append(("tried", sub.module))
            elif (isinstance(sub, ast.Call) and sub.args and isinstance(sub.args[0], ast.Constant)
                  and isinstance(sub.args[0].value, str) and (getattr(sub.func, "id", None) == "__import__"
                                                               or getattr(sub.func, "attr", None) == "import_module")):
                if path := module_path(sub.args[0].value, self.tree):  # A module loaded by its name.
                    found.append(("all", path))
            elif (isinstance(sub, ast.Call) and getattr(sub.func, "attr", None) == "with_name" and sub.args
                  and isinstance(sub.args[0], ast.Constant) and str(sub.args[0].value).endswith(".py")):
                found.append(("text", f"{Path(self.path).parent}/{sub.args[0].value}"))  # A file beside this module.
            elif isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                found.append(("text", sub.value))
        self._events[id(node)] = found = list(dict.fromkeys(map(_hashable, found)))
        return found


def _hashable(event):
    return tuple(tuple(part) if isinstance(part, list) else part for part in event)


def module_path(name, tree):
    """The file of a local module name, or None for the standard library or a package."""
    path = f"{name.replace('.', '/')}.py" if "." in name else f"desktop/{name}.py"
    return path if path in tree else None


def imports(node, tree):
    """What an import statement binds: ("module", local, path), ("name", local, (path, name)), or ("all", None, path)."""
    if isinstance(node, ast.Import):
        for alias in node.names:
            if path := module_path(alias.name, tree):
                yield "module", alias.asname or alias.name.split(".")[0], path
    elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
        for alias in node.names:
            if sub := module_path(f"{node.module}.{alias.name}", tree):
                yield "module", alias.asname or alias.name, sub
            elif path := module_path(node.module, tree):
                yield ("all", None, path) if alias.name == "*" else ("name", alias.asname or alias.name, (path, alias.name))


class Reach:
    """What one process can reach in one version of the code: {module path: set of names, or ALL}."""

    def __init__(self, entry, tree):
        self.tree, self.entry, self.mods = tree, entry, {}
        self.reached, self.scripts, self.tried, self.work = {}, set(), set(), []
        self.load(entry)
        while self.work:
            path, name = self.work.pop()
            module = self.module(path)
            if name is None:
                self.walk(module, module.body)
            elif name is ALL:
                self.walk(module, module.body + [n for nodes in module.named.values() for n in nodes])
            elif name in module.named:
                self.walk(module, module.named[name])
            elif name in module.modules:
                self.take_all(module.modules[name])
            elif name in module.imported:
                self.take(*module.imported[name])

    def module(self, path):
        if path not in self.mods:
            self.mods[path] = parse(path, self.tree.get(path, ""), path == self.entry, self.tree)
        return self.mods[path]

    def load(self, path):
        if path not in self.reached:
            self.reached[path] = set()
            self.work.append((path, None))

    def take(self, path, name):
        self.load(path)
        if self.reached[path] is not ALL and name not in self.reached[path]:
            self.reached[path].add(name)
            self.work.append((path, name))

    def take_all(self, path):
        self.load(path)
        if self.reached[path] is not ALL:
            self.reached[path] = ALL
            self.work.append((path, ALL))

    def chain(self, path, attrs):
        """Follow module.a.b: through each name that is a module there, then take the first name that is not."""
        module = self.module(path)
        name = attrs[0]
        if name in module.modules:
            return self.chain(module.modules[name], attrs[1:]) if len(attrs) > 1 else self.take_all(module.modules[name])
        if name in module.imported:
            return self.take(*module.imported[name])
        self.take(path, name)

    def walk(self, module, nodes):
        for node in nodes:
            for event in module.events(node):
                kind = event[0]
                if kind == "chain":
                    self.chain(module.modules[event[1]], event[2])
                elif kind == "name":
                    self.name(module, event[1])
                elif kind == "self":
                    self.take_all(module.path)
                elif kind == "module":
                    self.load(event[1])
                elif kind == "all":
                    self.take_all(event[1])
                elif kind == "take":
                    self.take(*event[1])
                elif kind == "tried":
                    self.tried.add(event[1])
                else:
                    self.constant(event[1])

    def name(self, module, name):
        if name in module.named:
            self.take(module.path, name)
        elif name in module.modules:  # The module itself passed on: any part of it may be used.
            self.take_all(module.modules[name])
        elif name in module.imported:
            self.take(*module.imported[name])

    def constant(self, text):
        """A string "module.ClassName" can load a module, as the harness table does. A plain word such as "overlay", or a
        file name such as "work.json", stays a string. One that names desktop/x.py or wow/x.py may start a process,
        which the check compares with PROCESSES."""
        if re.fullmatch(r"(desktop|wow)/\w+\.py", text):
            self.scripts.add(text)
        elif (found := re.fullmatch(r"(\w+)\.[A-Z]\w*", text)) and (path := module_path(found[1], self.tree)):
            self.take_all(path)


_PARSED, _REACHED = {}, {}  # Each module is parsed once per source, and each process reached once per version.


def parse(path, source, entry, tree):
    key = (path, hash(source), entry, frozenset(tree))
    if key not in _PARSED:
        _PARSED[key] = Module(path, source, entry, tree)
    return _PARSED[key]


def reach(entry, tree):
    """The Reach of a process in one version of the code."""
    key = (entry, tuple(sorted((path, hash(source)) for path, source in tree.items())))
    if key not in _REACHED:
        _REACHED[key] = Reach(entry, tree)
    return _REACHED[key]


def touched(entry, old, new, path):
    """The changed parts of the module at path that the process with this entry reaches in either version, as a
    list of names, with "code that runs at import" for import-time code. Empty when it reaches none."""
    reached = []
    for tree in (old, new):
        found = reach(entry, tree).reached.get(path)
        if found is not None:
            reached.append(found)
    if not reached:
        return []
    before = parse(path, old.get(path, ""), path == entry, old)
    after = parse(path, new.get(path, ""), path == entry, new)
    (named_before, body_before), (named_after, body_after) = before.dumps(), after.dumps()
    hit = ["code that runs at import"] if body_before != body_after else []
    changed = sorted(name for name in named_before.keys() | named_after.keys()
                     if named_before.get(name) != named_after.get(name))
    if any(r is ALL for r in reached):
        return hit + changed
    return hit + [name for name in changed if any(name in r for r in reached)]


def needs(changed, old, new):
    """(step, reason) for a list of changed paths, given {path: source} of every module before and after."""
    found = []  # (step, reason)
    quiet = []  # reasons for nothing
    for path in sorted(set(changed)):
        if is_module(path):
            hits = []
            for entry, label, step in PROCESSES:
                try:
                    names = touched(entry, old, new, path)
                except SyntaxError as error:
                    return "restart", f"{path} does not parse at line {error.lineno}, so what it changes is unknown"
                if names:
                    hits.append((step, f"{path} changes {_list(names)}, which {label} uses"))
            found += hits
            if not hits:
                quiet.append(f"no running process uses what changed in {path}"
                             + ("; each command loads it fresh" if path in PER_USE else ""))
            continue
        row = next((row for row in FILES if any(fnmatch(path, pattern) for pattern in row[0])), None)
        if row is None:
            found.append(("restart", f"{path} is not a file this command knows to be read fresh"))
        elif isinstance(row[1], tuple):
            steps = [(step, label) for entry, label, step in PROCESSES
                     if any(loader in reach(entry, new).reached for loader in row[1])]
            for step, label in steps:
                found.append((step, f"{path} changed, and {row[2]}: {label} loads one"))
            if not steps:
                quiet.append(f"no running process keeps {path}")
        elif row[1] == "nothing":
            quiet.append(f"{path}: {row[2]}")
        else:
            found.append((row[1], f"{path} changed, and {row[2]}"))
    if not found:
        return "nothing", (quiet[0] + (f", and {len(quiet) - 1} more changed paths need nothing" if len(quiet) > 1 else "")
                           if quiet else "nothing changed")
    top = max(STEPS.index(step) for step, _ in found)
    reasons = [reason for step, reason in found if STEPS.index(step) == top]
    return STEPS[top], reasons[0] + (f", and {len(reasons) - 1} more" if len(reasons) > 1 else "")


def _list(names):
    shown = ", ".join(names[:3])
    return shown + (f" and {len(names) - 3} more" if len(names) > 3 else "")


def _git(*args, data=None):
    done = subprocess.run(["git", "-C", str(ROOT), *args], input=data, capture_output=True)
    if done.returncode:
        raise ValueError((done.stderr or b"").decode(errors="replace").strip() or f"git {args[0]} failed")
    return done.stdout


def local_modules():
    """The modules on disk in this checkout, including the local game plugin, which git does not track."""
    return {str(p.relative_to(ROOT)): p.read_text(errors="replace")
            for folder in ("desktop", "wow") for p in sorted((ROOT / folder).glob("*.py"))}


def tree_at(rev):
    """Every module at a commit, as {path: source}, read in one git cat-file run. The local game plugin's files are
    not in git, so they come from disk."""
    names = [n for n in _git("ls-tree", "-r", "--name-only", rev).decode().splitlines() if is_module(n)]
    out = _git("cat-file", "--batch", data="".join(f"{rev}:{n}\n" for n in names).encode())
    tree, at = {}, 0
    for name in names:
        header_end = out.index(b"\n", at)
        size = int(out[at:header_end].split()[2])
        tree[name] = out[header_end + 1:header_end + 1 + size].decode(errors="replace")
        at = header_end + 1 + size + 1
    return {**{p: s for p, s in local_modules().items() if p.startswith("wow/")}, **tree}


def answer(argv):
    """The one line relay.py needs prints, from its arguments. Raises ValueError on a wrong argument."""
    if argv[:1] == ["--files"]:
        files = [str(Path(f).resolve().relative_to(ROOT)) if Path(f).is_absolute() else f for f in argv[1:]]
        if not files:
            raise ValueError("Give the changed files after --files.")
        new = local_modules()
        old = {**new, **{f: "" for f in files if is_module(f)}}  # Without the old text, every part counts as changed.
        if missing := next((f for f in files if is_module(f) and f not in new), None):
            return "restart", f"{missing} is not on disk, so what loaded it cannot be checked"
        return needs(files, old, new)
    if not 1 <= len(argv) <= 2:
        raise ValueError("Usage: relay.py needs FROM [TO] | needs --files PATH...")
    start, end = argv[0], argv[1] if len(argv) == 2 else "HEAD"
    changed = _git("diff", "--name-only", "--no-renames", start, end).decode().splitlines()
    return needs(changed, tree_at(start), tree_at(end))


def check():
    """Every case on a copy of today's code, plus the rule that keeps PROCESSES whole."""
    base = local_modules()
    assert "desktop/rook.py" in base and "desktop/overlay.py" in base, sorted(base)

    def edit(path, old_text, new_text):
        assert base[path].count(old_text) == 1, (path, old_text)
        return {**base, path: base[path].replace(old_text, new_text)}

    def case(changed, new, expect, words=()):
        step, reason = needs(changed, base, new)
        assert step == expect and all(w in reason for w in words), (changed, step, reason)
        print(f"{', '.join(changed)}: {step}: {reason}")

    # A skill alone: the agent copies skills when it starts.
    case(["skills/delegate/SKILL.md"], base, "restart", ["agent gets its copy"])
    # relay.py alone, in a command only relay.py runs: nothing, since each command loads it fresh.
    case(["desktop/relay.py"], edit("desktop/relay.py", 'def timer_command(argv):\n',
                                    'def timer_command(argv):\n    argv = list(argv)\n'),
         "nothing", ["fresh"])
    # relay.py in a function Rook itself calls: a restart.
    case(["desktop/relay.py"], edit("desktop/relay.py", "def time_of_day(at=None, seconds=False):\n",
                                    "def time_of_day(at=None, seconds=False):\n    at = at\n"),
         "restart", ["time_of_day", "Rook itself"])
    # relay.py check code only: nothing.
    case(["desktop/relay.py"], edit("desktop/relay.py", "def check_herdr():\n", "def check_herdr():\n    pass\n"),
         "nothing")
    # The overlay alone: a reload of the overlay.
    case(["desktop/overlay.py"], edit("desktop/overlay.py", "def main():\n", "def main():\n    pass\n"),
         "reload overlay", ["the overlay"])
    # rook.py at runtime: a restart. rook.py check code only: nothing.
    case(["desktop/rook.py"], edit("desktop/rook.py", "    def child_died(self, child):\n",
                                   "    def child_died(self, child):\n        pass\n"), "restart", ["Companion"])
    case(["desktop/rook.py"], edit("desktop/rook.py", "def check_dark():\n", "def check_dark():\n    pass\n"), "nothing")
    # A harness, which Rook loads by name from its table: a restart.
    case(["desktop/agy_harness.py"], edit("desktop/agy_harness.py", "\nclass Antigravity(", "\nX = 1\n\n\nclass Antigravity("),
         "restart", ["Rook itself"])
    # Mixed: the overlay and docs need less than rook.py, so the line names the restart.
    mixed = {**edit("desktop/overlay.py", "def main():\n", "def main():\n    pass\n")}
    mixed["desktop/rook.py"] = edit("desktop/rook.py", "    def child_died(self, child):\n",
                                    "    def child_died(self, child):\n        pass\n")["desktop/rook.py"]
    case(["docs/thin-clients.md", "desktop/overlay.py", "desktop/rook.py"], mixed, "restart", ["desktop/rook.py"])
    case(["docs/thin-clients.md", "desktop/overlay.py"], mixed, "reload overlay", ["desktop/overlay.py"])
    # A path never seen: a restart. A new module nothing imports: nothing, since nothing loads it.
    case(["newfolder/thing.dat"], base, "restart", ["not a file this command knows"])
    case(["desktop/brand_new.py"], {**base, "desktop/brand_new.py": "import os\nX = os.getcwd()\n"}, "nothing")
    # A module that does not parse: a restart.
    case(["desktop/work.py"], {**base, "desktop/work.py": "def broken(:\n"}, "restart", ["does not parse"])
    # Themes: the overlay keeps packs it loaded.
    case(["themes/devs/manifest.json"], base, "reload overlay", ["the overlay"])

    # PROCESSES stays whole: every Python file a long-lived process names, as a script it may start, is in the table.
    known = {entry for entry, _, _ in PROCESSES} | set(PER_USE)
    for entry, label, _ in PROCESSES:
        if entry not in base:
            continue  # The game plugin is local; a checkout without it has no game tool server.
        found = reach(entry, base)
        for script in sorted(found.scripts):
            imported = script.removesuffix(".py").replace("/", ".") in found.tried  # Such as wow.game, a package module.
            if script not in known and not imported:
                raise AssertionError(f"{label} names {script}, which PROCESSES and PER_USE do not list. Add it, with "
                                     "the step that loads its new code.")
    print("Restart needs: all checks passed.")


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import desk
        desk.refuse_real_state()
        check()
    else:
        sys.exit("Run relay.py needs FROM [TO], or this file with --check.")
