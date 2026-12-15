"""The main agent's harness: how Rook starts the agent, writes to it, and reads from it.

Claude Code is the default harness. A second harness subclasses Harness, implements its abstract methods, and adds one
entry in HARNESSES. It takes (model, effort), each None for its own default, and keeps them as .model and .effort.
It also has ready(): None when the agent can start, or a short reason it cannot, such as "agy is not installed".

Rook's reader (Companion.read_stream and read_agent in rook.py, with watch.delegation) reads Claude Code's
stream-json messages. Claude.read passes them through untouched. Another harness's read must yield the dicts
below, and Rook reads nothing else. A key marked "required" is read with [] and must be there.

| Message | Keys Rook reads | What Rook does |
|---|---|---|
| {"type": "system", "subtype": "init"} | mcp_servers: [{name, status}] | The status of the server named "t3", such as "connected" or "needs-auth", becomes t3_status. The startup turn says when T3 needs a sign-in. |
| {"type": "result"} | user_message_uuids (a list), or user_message_uuid (one id or None); result (the final text) or errors (a list of strings); terminal_reason or subtype; is_error | Ends the turns it lists. A result that lists no turn ends the only pending one. The first result after a launch ends the warm-up. A good turn says "completed" (or "success"), or the next restart's replay forgets it. is_error shows the text as an error. |
| {"type": "stream_event", "parent_tool_use_id": None, "event": {"type": "content_block_start", "content_block": {...}}} | content_block (required): type ("text", "tool_use" or other), name | A text block starts speech. Any other block ends it. A tool_use shows the activity name.split("__")[-1], except ToolSearch, Bash and mcp__t3__t3_pending_request. |
| ... "event": {"type": "content_block_delta", "delta": {...}} | delta (required): type "text_delta", text | Adds text. A blank line speaks the first paragraph as the answer. |
| ... "event": {"type": "content_block_stop"} | none | Speaks the text block, if it has text. Text before a tool call must be its own block. |
| {"type": "assistant", "parent_tool_use_id": None, "message": {"content": [...]}} | message.content (required): tool_use blocks with name, id, input | Logs each tool name. A top-level Bash shows a form from input.command and input.run_in_background. mcp__t3__t3_pending_request shows t3_pending_request for action respond and t3_thread_read for list or read. mcp__t3__t3_thread_send, mcp__t3__t3_thread_launch, and Bash with "t3 thread" in its command are kept by id until their result. |
| {"type": "user", "message": {"content": [...]}} | tool_result blocks: tool_use_id, content (a string or a list of {"type": "text", "text"}), is_error | A kept call's result goes to watch.delegation, which adds the thread to the watch list. |
| {"type": "control_request", "request_id", "request": {...}} | request (required): subtype "can_use_tool", tool_name (required), input; input.questions for AskUserQuestion | Shows the permission card. The answer comes back through permit() with this whole message. |
| {"type": "control_cancel_request", "request_id"} | request_id | Drops the card of that ask. |
| {"type": "system", "subtype": "compact_boundary"} | none | The agent compacted its history, so earlier screenshots may be gone: the next one goes again. |
| {"type": "thought", "text"} | text | Optional opt-in live thought chunk (never answer text). Spoken only when `speak_thoughts` enables thought narration on an owner-initiated turn. |
| {"type": "quota", "windows": [{"name", "percent", "resets_at"}]} | windows: percent used, 0 to 100; resets_at in epoch seconds or None | Item 10: Rook keeps each window as a quota fact of this agent, for relay.py status, and queues one status item when a window passes 85 percent. |
| A result's failure_kind | "quota" or "transient", only on a result with is_error, and only when the provider said so in its own fields | quota: the agent cannot answer at all, so Rook takes the next agent of agent_fallbacks. transient: an owner's turn in which no tool ran is given again once. |
| The end of the stream | | The agent closed: Rook ends its turns and starts a new agent at the next turn. |

Tool names must reach Rook as Claude names them: Bash (with input.command and input.run_in_background),
ToolSearch (shown as no activity), AskUserQuestion (the questions card), and mcp__<server>__<tool> for tools from
Rook's tool servers, such as mcp__t3__t3_thread_send. Other names show as the activity name after the last "__".
"""
from abc import ABC, abstractmethod
import asyncio
import base64
import contextlib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from uuid import uuid4
import weakref

if __name__ == "__main__":  # The Windows launcher runs in isolated mode.
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import desk
import plugin_loader
import settings
OWNER = settings.OWNER_TOKEN  # The owner's name, filled in when the text leaves Rook.


def directory_link(link, target):
    """Junctions need no Developer Mode. Never replace an existing name or redirect a private parent."""
    if not desk.IS_WINDOWS:
        link.symlink_to(target, target_is_directory=True)
        return
    import _winapi
    target = link.parent / target
    desk.reject_reparse(link)
    desk.reject_reparse(target)
    if not target.is_dir() or link.exists():
        raise OSError(f"Cannot link {link} to {target}")
    _winapi.CreateJunction(str(target.absolute()), str(link.absolute()))


def unlink_link(path):
    """Remove only the link itself, including a junction whose target disappeared."""
    if desk.IS_WINDOWS:
        desk.reject_reparse(path.parent)
        if os.path.isjunction(path):
            path.rmdir()
            return
    if path.is_symlink():
        path.unlink()


def native_argv(argv, env=None):
    if not desk.IS_WINDOWS:
        return argv
    prefix = plugin_loader.cli(argv[0], env)
    if not prefix:
        raise FileNotFoundError(f"No native executable or Node entry point for {argv[0]}")
    return [*prefix, *argv[1:]]


def native_servers(servers):
    if not desk.IS_WINDOWS:
        return servers
    result = {}
    for name, spec in servers.items():
        if "command" in spec:
            command, *args = native_argv([spec["command"], *spec.get("args", [])])
            spec = {**spec, "command": command, "args": args}
        result[name] = spec
    return result


def command_units(argv):
    """CreateProcessW counts the quoted command line and its final NUL in UTF-16 code units."""
    return len(subprocess.list2cmdline(argv).encode("utf-16-le", "surrogatepass")) // 2 + 1


def _windows_agent():
    """Apply the child's environment without a shell. Killing this launcher must also stop the agent."""
    import ctypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = ctypes.c_void_p
    job = ctypes.c_void_p(kernel.CreateJobObjectW(None, None))
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION on win_amd64. Assign before spawning so the child inherits the job.
    limits = (ctypes.c_uint32 * 36)()
    limits[4] = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if (not job or not kernel.SetInformationJobObject(job, 9, limits, ctypes.sizeof(limits))
            or not kernel.AssignProcessToJobObject(job, ctypes.c_void_p(-1))):
        raise ctypes.WinError(ctypes.get_last_error())
    return subprocess.run(sys.argv[3:], env={**os.environ, **json.loads(sys.argv[2])},
                          stdin=sys.stdin, stdout=sys.stdout, stderr=sys.stderr, **desk.subprocess_kwargs()).returncode


def _credential(path):
    try:
        with os.fdopen(desk.open_file(path, os.O_RDONLY), "rb") as stream:
            return stream.read()
    except FileNotFoundError:
        return None


def _remove_private(path):
    desk.reject_reparse(path)
    path.unlink(missing_ok=True)


def _replace_private(path, data, *, expected=...):
    """Publish a complete credential with a private ACL, including the first sign-in."""
    desk.reject_reparse(path)
    if data is None:
        _remove_private(path)
        return
    temp = path.with_name(f".{path.name}.{uuid4()}.tmp")
    with contextlib.ExitStack() as cleanup:
        with os.fdopen(desk.open_file(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL), "wb") as stream:
            cleanup.callback(_remove_private, temp)
            stream.write(data)
        if expected is ... or _credential(path) == expected:
            temp.replace(path)


class Credential:
    """Windows agents can replace a link itself when refreshing. Track only named credentials in private homes.

    A missing file stays absent until sign-in. The owner's change wins a conflict. A disappearing private
    file never deletes the owner's sign-in. At exit publish the last refresh and remove the private file.
    """
    def __init__(self, source, private):
        self.source, self.private = Path(source), Path(private)
        original = _credential(self.source)
        self.digest = self._digest(original)
        _replace_private(self.private, original)

    @staticmethod
    def _digest(data):
        return hashlib.sha256(data).digest() if data is not None else None

    def refresh(self):
        current = _credential(self.source)
        if self._digest(current) != self.digest:
            _replace_private(self.private, current)
        elif (updated := _credential(self.private)) is not None and updated != current:
            try:
                if not isinstance(json.loads(updated), dict):
                    return
            except ValueError:
                return  # A writer may still be filling this file.
            if not self.source.parent.exists():
                desk.ensure_dir(self.source.parent)
            _replace_private(self.source, updated, expected=current)
            current = updated
        self.digest = self._digest(current)

    def close(self):
        try:
            self.refresh()
        finally:
            _remove_private(self.private)


class LaunchArgs(list):
    """Keep private launch files alive until begin takes ownership, or discard them if spawn fails."""


def image_type(shot):
    """An image's media type by its first bytes. A desk capture is JPEG; a device may send PNG or WebP too."""
    if shot.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if shot[:4] == b"RIFF" and shot[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


def send(process, message):
    process.stdin.write((json.dumps(message) + "\n").encode())


def skill_sources(wow=False, plugin_skills=None):
    """Return skill source folders: skills/, plus wow/skills only when wow is active and present, then the
    skills folders of active bundled plugins. Their skills stand beside Rook's own, as rook:<name>."""
    root = Path(__file__).resolve().parent.parent
    sources = [root / "skills" if plugin_skills is None else Path(plugin_skills)]
    wow_skills = root / "wow/skills"
    if wow and (wow_skills / "wow/SKILL.md").is_file():
        sources.append(wow_skills)
    sources.extend(Path(folder) for folder in plugin_loader.skill_dirs()[0])
    return tuple(sources)


def plugin_user_skills():
    """Return the skills folders of active user plugins. Their skills join the user's own, as rook-user:<name>.
    A folder whose skills hold Rook's tokens comes back as a copy in the runtime folder, filled in as Rook's own
    skills are: ${CLAUDE_SKILL_DIR}, ${CLAUDE_PLUGIN_ROOT} and the owner tokens."""
    copies = desk.runtime_dir() / "rook-user-plugins"
    folders = tuple(_rendered_skills(Path(folder), copies) for folder in plugin_loader.skill_dirs()[1])
    for old in sorted(copies.iterdir()) if copies.is_dir() else ():
        if old not in folders:  # A copy for a plugin turned off or removed since.
            shutil.rmtree(old, ignore_errors=True)
    return folders


def _rendered_skills(folder, copies):
    try:
        files = [file for file in sorted(folder.rglob("*"))
                 if file.is_file() and "__pycache__" not in file.relative_to(folder).parts]
        raw = {file: file.read_text(encoding="utf-8") for file in files if file.suffix == ".md"}
        texts = {file: settings.render(text.replace("${CLAUDE_SKILL_DIR}", str(folder / file.relative_to(folder).parts[0]))
                                       .replace("${CLAUDE_PLUGIN_ROOT}", str(Path(__file__).resolve().parent.parent / "plugin")))
                 for file, text in raw.items()}
        if texts == raw:
            return folder
        target = copies / hashlib.sha1(str(folder).encode()).hexdigest()[:12]
        shutil.rmtree(target, ignore_errors=True)
        for file in files:
            out = target / file.relative_to(folder)
            out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            out.write_text(texts[file], encoding="utf-8") if file in texts else shutil.copy2(file, out)
        return target
    except (OSError, ValueError) as error:  # Rook still starts, with the skills as written.
        print(f"plugin skills: rendering {folder} failed ({type(error).__name__})", file=sys.stderr)
        return folder


def _has_skill(name):
    """Return whether a built-in or optional plugin skill exists in this checkout."""
    return any((folder / name / "SKILL.md").is_file() for folder in skill_sources(wow=True))


def rook_skills_dir():
    """Return Rook's own skills folder, honoring XDG_CONFIG_HOME."""
    return desk.config_dir() / "rook/skills"


def claude_config_dir():
    """Return Claude Code's user config folder, honoring CLAUDE_CONFIG_DIR."""
    return plugin_loader.host_skill_dirs()["claude"].parent


def claude_runtime_dir():
    """Return Rook's private runtime folder for generated Claude Code files."""
    return desk.runtime_dir() / "rook-claude"


def claude_settings_data(claude_dir=None, host_skills=None):
    """Build per-session Claude Code settings that hide user skills except the active plugins' allowed host skills,
    and disable user plugins."""
    claude_dir = claude_config_dir() if claude_dir is None else Path(claude_dir)
    allowed = frozenset(plugin_loader.host_skills_allow() if host_skills is None else host_skills)
    overrides, plugins = {}, {}
    user_skills = claude_dir / "skills"
    try:
        entries = sorted(user_skills.iterdir()) if user_skills.is_dir() else []
    except OSError:
        entries = []
    for entry in entries:
        if entry.name.startswith(".") or entry.name in allowed:
            continue
        skill_md = entry / "SKILL.md"
        manifest = entry / ".claude-plugin/plugin.json"
        try:
            is_skill = skill_md.is_file()
            is_plugin = manifest.is_file()
        except OSError:
            continue
        if is_skill:
            overrides[entry.name] = "off"
            try:
                found = re.search(r"(?m)^name:\s*(.+?)\s*$", skill_md.read_text(errors="replace")[:1024])
            except OSError:
                found = None
            if found:
                name = found.group(1).strip().strip("\"'")
                if name and name not in allowed:
                    overrides[name] = "off"
        if is_plugin:
            try:
                plugin_name = json.loads(manifest.read_text(errors="replace")).get("name")
            except (OSError, ValueError, AttributeError):
                plugin_name = None
            if isinstance(plugin_name, str) and plugin_name and plugin_name not in allowed:
                plugins[f"{plugin_name}@skills-dir"] = False
    user_settings = claude_dir / "settings.json"
    try:
        has_settings = user_settings.is_file()
    except OSError:
        has_settings = False
    if has_settings:
        try:
            enabled = json.loads(user_settings.read_text(errors="replace")).get("enabledPlugins") or {}
        except (OSError, ValueError, AttributeError):
            enabled = {}
        if isinstance(enabled, dict):
            for key in enabled:
                plugins[key] = False
    # The person's global coding instructions stay out of Rook's session: their user CLAUDE.md, also through a link,
    # and their user rules. Rook's own prompt carries what Rook needs, such as the memory lines. Proven on Claude Code
    # 2.1.332 through --settings, naming both the link and its target: with it, the session no longer saw the file.
    instructions = claude_dir / "CLAUDE.md"
    excludes = list(dict.fromkeys((str(instructions), os.path.realpath(instructions), str(claude_dir / "rules/**"),
                                   os.path.join(os.path.realpath(claude_dir / "rules"), "**"))))
    return {"skillOverrides": overrides, "enabledPlugins": plugins, "syncClaudeAiSkills": False,
            "claudeMdExcludes": excludes}


def write_claude_files(runtime_dir=None, claude_dir=None, skills_dir=None, plugin_skills=None, host_skills=None):
    """Write Rook's private Claude Code settings file and custom plugin folder. Return (settings_path, plugin_dir).
    With skills from user plugins, the folder's skills is a folder of links to each skill, the user's own first."""
    runtime = claude_runtime_dir() if runtime_dir is None else Path(runtime_dir)
    desk.ensure_dir(runtime)
    settings_path = runtime / "settings.json"
    temp = settings_path.with_suffix(".tmp")
    with os.fdopen(desk.open_file(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC), "w") as out:
        desk.fchmod(out.fileno(), 0o600)
        json.dump(claude_settings_data(claude_dir, host_skills), out, indent=2)
    temp.replace(settings_path)
    skills = rook_skills_dir() if skills_dir is None else Path(skills_dir)
    extra = plugin_user_skills() if plugin_skills is None else tuple(Path(folder) for folder in plugin_skills)
    custom_plugin = None
    if skills.is_dir() or extra:
        custom_plugin = runtime / "plugin"
        manifest_dir = custom_plugin / ".claude-plugin"
        desk.ensure_dir(manifest_dir)
        (manifest_dir / "plugin.json").write_text(json.dumps({
            "name": "rook-user",
            "version": "0.1.0",
            "description": "User skills for Rook.",
        }, indent=2) + "\n")
        link = custom_plugin / "skills"
        unlink_link(link)
        if link.is_file():
            link.unlink()
        elif link.is_dir():
            shutil.rmtree(link)
        if not extra:
            directory_link(link, skills)
            return settings_path, custom_plugin
        link.mkdir(mode=0o700)
        for folder in (skills, *extra):
            for entry in sorted(folder.iterdir()) if folder.is_dir() else ():
                if not entry.name.startswith(".") and (entry / "SKILL.md").is_file() and not (link / entry.name).exists():
                    directory_link(link / entry.name, entry)
    return settings_path, custom_plugin


def owned_plugin(plugin):
    """Rook's plugin as Claude Code reads it, with the owner tokens in its skills filled in. A copy Rook already made
    in its runtime folder (the --wow copy) is filled in place. Rook's own plugin is copied beside links to the rest of
    the repository, so each skill's relative paths, such as ${CLAUDE_PLUGIN_ROOT}/../desktop, still resolve."""
    source, runtime = Path(plugin), claude_runtime_dir()
    files = [file for file in sorted(source.rglob("*"))
             if file.is_file() and "__pycache__" not in file.relative_to(source).parts]
    if all(settings.render(text) == text for text in (file.read_text(encoding="utf-8") for file in files if file.suffix == ".md")):
        return plugin
    try:
        if source.resolve().is_relative_to(runtime.resolve()):
            for file in files:
                if file.suffix == ".md":
                    file.write_text(settings.render(file.read_text(encoding="utf-8")), encoding="utf-8")
            return plugin
        return _write_owned_plugin(source, runtime / "rook-owned", files)
    except OSError as error:  # Rook still starts, with the skills as written.
        print(f"claude: owned_plugin failed ({type(error).__name__})", file=sys.stderr)
        return plugin


def _write_owned_plugin(source, target, files):
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(mode=0o700, parents=True)
    for entry in source.resolve().parent.iterdir():  # The repository's other folders, as links.
        if entry.name != source.name:
            if entry.is_dir():
                directory_link(target / entry.name, entry)
            elif not desk.IS_WINDOWS:
                (target / entry.name).symlink_to(entry)
    for file in files:
        out = target / source.name / file.relative_to(source)
        out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if file.suffix == ".md":
            out.write_text(settings.render(file.read_text(encoding="utf-8")), encoding="utf-8")
        else:
            shutil.copyfile(file, out)
    return target / source.name


def swap_folder(link, fill):
    """Make a folder with fill(folder) in link's next numbered sibling, such as skills.3, then point the link at it.
    Windows needs two renames. A reader never sees a half-built copy. A rename cannot replace a folder that
    holds files, so the name a reader uses is a link. The previous copy stays for a reader still inside it, and older
    ones go. A real folder an older Rook left at link goes just before the first switch. Returns link."""
    link = Path(link)
    desk.ensure_dir(link.parent)

    def number(path):
        tail = path.name[len(link.name) + 1:]
        return int(tail) if path.name.startswith(link.name + ".") and tail.isdigit() else None
    copies = sorted((n, path) for path in link.parent.iterdir() if (n := number(path)) is not None)
    target = link.with_name(f"{link.name}.{copies[-1][0] + 1 if copies else 1}")
    target.mkdir(mode=0o700)
    temp = link.with_name(f".{link.name}.{os.getpid()}.link")
    previous = None
    try:
        fill(target)
        unlink_link(temp)
        directory_link(temp, target.name)
        if desk.IS_WINDOWS and (os.path.isjunction(link) or link.is_symlink()):
            previous = link.rename(link.with_name(f".{link.name}.{uuid4()}.old"))
        elif link.is_dir() and not link.is_symlink():
            desk.reject_reparse(link)
            shutil.rmtree(link)
        os.replace(temp, link)
    except BaseException:
        if previous:
            previous.rename(link)
        shutil.rmtree(target, ignore_errors=True)
        raise
    finally:
        unlink_link(temp)
    if previous:
        unlink_link(previous)
    for _, old in copies[:-1]:
        shutil.rmtree(old, ignore_errors=True)
    return link


def _write_wow_plugin(plugin, runtime_dir=None, wow=True):
    """Build Rook's plugin in its runtime folder: plugin's manifest with skills/, plus wow/skills when --wow is
    active, and the skills of active bundled plugins, keeping rook:<name> as their names and naming the owner. The
    skills folder is switched whole, so a running agent can read it while Rook renders it again."""
    plugin = Path(plugin)
    sources = skill_sources(wow=wow)
    runtime = claude_runtime_dir() if runtime_dir is None else Path(runtime_dir)
    target = runtime / "rook-plugin"
    desk.ensure_dir(target / ".claude-plugin")
    shutil.copyfile(plugin / ".claude-plugin/plugin.json", target / ".claude-plugin/plugin.json")

    def fill(skills):
        for source in sources:
            for file in sorted(source.rglob("*")):
                rel = file.relative_to(source)
                if not file.is_file() or "__pycache__" in rel.parts:
                    continue
                out = skills / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                if file.suffix == ".md":
                    text = (file.read_text(encoding="utf-8").replace("${CLAUDE_SKILL_DIR}", str(source / rel.parts[0]))
                            .replace("${CLAUDE_PLUGIN_ROOT}", str(plugin)))
                    out.write_text(settings.render(text), encoding="utf-8")
                else:
                    shutil.copy2(file, out)
    swap_folder(target / "skills", fill)
    return target


def skill_grants(*files):
    """The allowed-tools entries of these SKILL.md files' frontmatter, as Claude Code reads that line: a missing or
    unreadable file gives none."""
    grants = []
    for file in files:
        try:
            text = Path(file).read_text(errors="replace")
        except OSError:
            continue
        front = text[4:].split("\n---", 1)[0] if text.startswith("---\n") else ""
        found = re.search(r"(?m)^allowed-tools:[ \t]*(.+)$", front)
        if found:  # Entries part at commas outside brackets, such as Bash(python3 x.py *), Read(~/notes.md).
            grants += [entry.strip() for entry in re.findall(r"(?:[^,(]|\([^)]*\))+", found.group(1)) if entry.strip()]
    return grants


def bare_skill_names(text):
    """Rook's own text naming its skills by bare name, such as delegate for rook:delegate: how Antigravity, Codex and Pi
    list them. Only Claude Code lists plugin skills as rook:<name>. Only the name of a skill Rook ships changes, so
    a path or a word such as rook:latest stays. Never pass it a person's words, a file or a tool's output."""
    root = Path(__file__).resolve().parent.parent
    folders = list(skill_sources(wow=True))
    folders.extend(root.glob("plugins/*/skills"))
    names = sorted({md.parent.name for folder in folders for md in Path(folder).glob("*/SKILL.md")},
                   key=len, reverse=True)
    return re.sub(r"\brook:(" + "|".join(map(re.escape, names)) + r")(?![\w-])", r"\1", text) if names else text


class Harness(ABC):
    """Base interface for Rook's main agent harnesses.

    Subclasses set name, short, marks_tools_first, model, and effort, and implement the seven
    abstract methods below. A harness with its own setup wait limits may also define setup_quiet
    and setup_limit as class attributes; leave them unset to use Rook's SETUP_SECONDS.
    """

    name = ""  # Full name for error messages and startup lines.
    short = "Rook"  # Short name shown on permission cards.
    marks_tools_first = True  # True when the stream announces a tool before it can run.
    model = None  # Default model id when settings name none.
    effort = None  # Default effort level when settings name none.
    setup_problem = None  # One-sentence launch failure reason for Rook's fallback note.
    permission_mode = settings.PERMISSION_MODE  # The permission_mode setting, from pick(). See settings.PERMISSION_MODES.
    narrate_thoughts = False  # Opt-in: emit {"type": "thought", "text": ...} from live thought chunks.
    narrate_beats = False  # Opt-in: prompt allows brief spoken beats between later tool calls.
    heard = 0  # Monotonic timestamp of the last message received from the agent.
    rook_prefix = False  # True when the agent lists Rook's skills as rook:<name>. Otherwise they go by bare name.
    rendered_skills = None  # Rook's skills folder as this agent reads it, set by command().
    # B2b. Rook sets keep_sessions when its runtime folder is in RAM: the agent then keeps its session there. resume is
    # the provider's id to resume at this launch, set before command(), else None. resume_id is the running session's
    # id once known, for the session record. keep_on_stop, set at a planned stop, keeps the session files at the end.
    keep_sessions = False
    resume = None
    resume_id = None
    keep_on_stop = False
    # B4. Whether this agent can answer one side question from a copy of its live session while a turn runs. Only
    # Claude Code can: its fork reads the kept session warm, as probe P2 showed. Every other agent says no.
    can_fork = False

    def __init__(self, model=None, effort=None):
        self.model, self.effort = model or self.model, effort or self.effort

    def launch(self, argv, env=None, credentials=()):
        """Keep rook.py's argv interface. Windows has no env utility and cannot run npm batch shims safely."""
        argv = native_argv(argv)
        if env:
            if desk.IS_WINDOWS:
                argv = [sys.executable, "-I", str(Path(__file__).resolve()), "--agent", json.dumps(env), *argv]
            else:
                argv = ["env", *(f"{key}={value}" for key, value in env.items()), *argv]
        if not desk.IS_WINDOWS:  # rook.py handles MAX_ARG_STRLEN and the retry on Linux.
            return argv
        args = LaunchArgs(argv)
        with contextlib.ExitStack() as cleanup:
            if "--append-system-prompt" in args:
                at = args.index("--append-system-prompt")
                folder = desk.ensure_dir(desk.runtime_dir() / "rook-prompts")
                path = folder.absolute() / f"{uuid4()}.txt"
                with os.fdopen(desk.open_file(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL), "wb") as out:
                    cleanup.callback(_remove_private, path)
                    out.write(args[at + 1].encode("utf-8"))
                if isinstance(self, Claude):
                    args[at] += "-file"
                args[at + 1] = str(path)
            if command_units(args) > 32767:
                raise ValueError("The agent command exceeds the Windows limit of 32,767 UTF-16 units.")
            args.credentials = []
            for source, target in credentials:
                account = Credential(source, target)
                args.credentials.append(account)
                cleanup.callback(account.close)
            args.close = weakref.finalize(args, cleanup.pop_all().close)
            self._pending = weakref.ref(args)
        return args

    def launched(self):
        """The caller still holds argv here. Transfer cleanup to the stream reader."""
        if pending := getattr(self, "_pending", None):
            self._active = pending()
            self._pending = None

    def finish_launch(self):
        if active := getattr(self, "_active", None):
            self._active = None
            active.close()

    def refresh_credentials(self):
        if active := getattr(self, "_active", None):
            for account in active.credentials:
                account.refresh()

    def preload(self):
        """The setup turn's skill bodies: Rook's delegate skill as this agent reads it, and the person's own workspace
        skill when there is one. A restart loses every skill body read, so the session starts with these two and the
        agent saves a tool round trip. The frontmatter stays out: the agent's skill list already gives it. The
        skills' reference files are not preloaded."""
        skills = [(f"{'rook:' if self.rook_prefix else ''}delegate",
                   self.rendered_skills and Path(self.rendered_skills) / "delegate/SKILL.md"),
                  (f"{'rook-user:' if self.rook_prefix else ''}workspace", rook_skills_dir() / "workspace/SKILL.md")]
        bodies, names = [], []
        for name, path in skills:
            try:
                text = path.read_text(errors="replace") if path else None
            except OSError:
                text = None
            if text:
                body = re.sub(r"\A---\n.*?\n---\n", "", text, count=1, flags=re.S).strip()
                bodies.append(f"--- The {name} skill, from {path.parent} ---\n{body}\n--- End of the {name} skill ---")
                names.append(name)
        if not bodies:
            return ""
        loaded = (f"The {names[0]} skill is loaded below. Do not load it again unless a note says it changed."
                  if len(names) == 1 else f"The {names[0]} and {names[1]} skills are loaded below. Do not load either "
                  "again unless a note says it changed.")
        return f"\n\n{loaded}\n\n" + "\n\n".join(bodies)

    def ready(self):
        """Return None when the agent can start, or one short sentence on why it cannot."""
        return None

    def resumable(self, resume_id):
        """Whether this agent kept the session resume_id names, so a warm start can resume it. None keeps nothing."""
        return False

    def refresh_skills(self):
        """Render the running agent's skill copies again, switched whole, for relay.py refresh and a changed skill. A
        harness whose agent reads the skill files where they are has no copies, and does nothing."""

    def fork_ready(self):
        """B4: whether fork_once can run now, beside the live session. An agent that cannot fork says no."""
        return False

    async def fork_once(self, text, cwd=None, env=None):
        """B4: answer text from a short second process on a copy of the live session, with no tools, and delete the
        copy. Return the answer, or None when this agent cannot fork or the fork failed. cwd and env are the live
        agent's. A cancel kills the process and still deletes the copy."""
        return None

    def signin_status(self, env=None):
        """Whether the agent is signed in, by the tool's own status command run with env (Rook's own environment when
        None): ("in" | "out" | "unknown", the sentence for "out" or None). A tool with no status command, or one that
        does not answer plainly, is "unknown". It never reads a credential, and keeps none of the status output."""
        return "unknown", None

    def signin_problem(self, env=None):
        """The sentence Rook says when the agent is signed out or its sign-in ended, or None. The turn path and
        relay.py verify share these words."""
        state, sentence = self.signin_status(env)
        return sentence if state == "out" else None

    @abstractmethod
    def command(self, prompt, servers, session, plugin, denied):
        """Return the argv list to launch the agent process.

        servers maps Rook's MCP server names to their configs. denied lists T3 tools that must never run.
        """

    @abstractmethod
    def setup(self, start, later, wow):
        """Return the text for the initial setup turn.

        start maps server names to eager tools, later lists on-demand hints, and wow enables the wow skill.
        """

    @abstractmethod
    def begin(self, process, session, uuid, text):
        """Start the session on process and send the setup turn with id uuid."""

    @abstractmethod
    def turn(self, process, session, uuid, text, shots, steer):
        """Send one user turn with JPEG byte payloads in shots. steer folds it into a running turn."""

    @abstractmethod
    def interrupt(self, process):
        """Cancel the running turn and any queued turns on process."""

    @abstractmethod
    def permit(self, process, ask, allowed, answers=None, reason=None):
        """Answer a permission or question control_request ask. answers holds AskUserQuestion choices. reason, for a
        decline, tells the agent why, where its protocol carries one."""

    @abstractmethod
    def read(self, messages):
        """Yield Rook's stream-json message dicts from the agent's parsed stdout stream."""


def signin_sentence(tool, command, ended=False):
    """The one sentence for a signed-out agent. command is the full login command."""
    return (f"{tool}'s sign-in has ended" if ended else f"{tool} is not signed in") + \
        f". Run {command} in a terminal on this computer, then ask again."


LOGIN = {"claude": ("claude", "auth login"), "codex": ("codex", "login")}  # Each agent's own sign-in command.


def login_command(agent):
    """The full sign-in command for agent, with the tool's own path, for printed fixes only (a spoken line says
    LOGIN's plain words), or None when the agent has none or is not on PATH. It runs nothing."""
    program, words = LOGIN.get(agent, (None, None))
    found = program and plugin_loader.cli(program)
    return f"{subprocess.list2cmdline(found)} {words}" if found else None


def status_run(argv, env=None, timeout=10):
    """Run a tool's own status command with no input, for at most timeout seconds: (exit code, output) or None."""
    try:
        done = subprocess.run(native_argv(argv, env), env=env, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=timeout, **desk.subprocess_kwargs())
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.returncode, done.stdout + done.stderr


class Claude(Harness):
    name = "Claude Code"  # In "Claude Code closed" and other errors.
    rook_prefix = True  # Its plugin skills list as rook:<name>.
    short = "Claude"  # In the permission card: "Claude requests Bash."
    # Its stream names a tool before the tool can run, so a request with no tool mark ran no tool.
    marks_tools_first = True
    model, effort = "claude-opus-5-5", "medium"  # The defaults, when the settings name none.
    can_fork = True

    def signin_status(self, env=None):
        """claude auth status --json: loggedIn, and loginExpiresAt, the end of the sign-in itself. An ended sign-in can
        say loggedIn while every turn fails with "OAuth session expired", so the end time counts too. Only those two
        fields are read; the rest of the output is dropped. A sign-in that cannot be refreshed for another reason (a
        keychain the service cannot read) still reads as "in": only a real turn shows that."""
        from datetime import datetime, timezone
        program = plugin_loader.cli("claude", env)
        ran = program and status_run([*program, "auth", "status", "--json"], env=env)
        if not ran:
            return "unknown", None
        try:
            data = json.loads(ran[1])
        except ValueError:
            return "unknown", None
        if not isinstance(data, dict) or not isinstance(data.get("loggedIn"), bool):
            return "unknown", None
        login = f"{subprocess.list2cmdline(program)} auth login"
        if not data["loggedIn"]:
            return "out", signin_sentence(self.name, login)
        try:
            ends = datetime.fromisoformat(str(data.get("loginExpiresAt")).replace("Z", "+00:00"))
            if ends.tzinfo and ends <= datetime.now(timezone.utc):
                return "out", signin_sentence(self.name, login, ended=True)
        except ValueError:
            pass  # No end time, or an older Claude Code: loggedIn alone decides.
        return "in", None

    def command(self, prompt, servers, session, plugin, denied):
        """The argv. servers are Rook's MCP servers by name. denied are T3 tools that must never run."""
        t3 = "t3" in servers
        self.wow, plugin_dir = "wow" in servers, plugin
        try:
            settings_path, custom_plugin = write_claude_files()
            plugin_dir = _write_wow_plugin(plugin, wow="wow" in servers)
        except OSError as exc:
            print(f"claude: write_claude_files failed ({type(exc).__name__})", file=sys.stderr)
            settings_path, custom_plugin = None, None
        owned = owned_plugin(plugin_dir)
        # Only Rook's runtime copy has its paths filled in, so the setup turn preloads nothing from anywhere else.
        self.rendered_skills = Path(owned) / "skills" if plugin_dir is not plugin else None
        # The preloaded skills' allowed-tools: the grant the Skill tool would give, as the agent may never load them.
        grants = skill_grants(*(folder / "SKILL.md" for folder in (
            *([self.rendered_skills / "delegate"] if self.rendered_skills else []), rook_skills_dir() / "workspace")))
        kept = self.keep_sessions and self.link_sessions()  # Transcripts go to RAM, or nowhere.
        self.resume_id = (self.resume or session) if kept else None
        try:
            shots_dir = desk.ensure_dir(desk.runtime_dir() / "rook-shots")
        except OSError:
            shots_dir = None
        return self.launch([
            "claude", "-p", "--model", self.model, "--effort", self.effort,
            # The overlay answers every permission request that the mode leaves.
            *self.permission_flags(), "--permission-prompt-tool", "stdio",
            # Agent starts subagents, which Rook must not use. The list is never empty, so the flag never swallows
            # the next argument.
            "--disallowedTools", "Agent", *(f"mcp__t3__{tool}" for tool in denied if t3),
            *(f"mcp__{spec['name']}__{tool}" for spec in plugin_loader.servers() if spec["name"] in servers
              for tool in spec["denied_tools"]),
            # The owner's own answer to a thread's question goes through unreviewed: the prompt says it is always theirs.
            *(["--allowedTools", *(["mcp__t3__t3_pending_request"] if t3 else []), *grants] if t3 or grants else []),
            "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
            "--include-partial-messages",
            "--append-system-prompt", prompt,
            *(["--resume", self.resume] if kept and self.resume else ["--session-id", session]),
            # Rook's own skills, from skills/ (with rook:wow added only when --wow is active), naming the owner.
            "--plugin-dir", str(owned),
            # The owner's custom skills live in ~/.config/rook/skills and load as rook-user:<name>.
            *(["--plugin-dir", str(custom_plugin)] if custom_plugin else []),
            # Allow Read access to Rook's ephemeral per-turn screenshots without permission prompts.
            *(["--add-dir", str(shots_dir)] if shots_dir else []),
            # Hide user coding skills and plugins while keeping user hooks such as DCG.
            *(["--settings", str(settings_path)] if settings_path else []),
            # Claude Code would otherwise keep every screenshot in its session history on disk.
            *([] if kept else ["--no-session-persistence"]),
            *(["--mcp-config", json.dumps({"mcpServers": native_servers(servers)})] if servers else []),
        ])

    def sessions_link(self):
        """(link, target): Claude Code's transcript folder for the agent's working folder, and Rook's RAM folder for it.
        None when the folder name would be cut and hashed, which Rook does not work out."""
        slug = re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(getattr(self, "workspace", None) or os.getcwd()))
        if desk.IS_WINDOWS or len(slug) > 200:  # The Windows runtime is on disk. Never keep transcripts there.
            return None
        return claude_config_dir() / "projects" / slug, desk.runtime_dir() / "rook-claude-sessions" / slug

    def link_sessions(self):
        """Point Claude Code's transcript folder for the working folder at Rook's RAM folder. A folder or link that is
        not Rook's stays as it is, and the session keeps no transcript: return False."""
        pair = self.sessions_link()
        if not pair:
            return False
        link, target = pair
        try:
            if link.is_symlink():
                if not Path(os.readlink(link)).is_relative_to(desk.runtime_dir() / "rook-claude-sessions"):
                    return False  # The person's own link.
            elif link.exists():
                return False  # The person's own folder.
            target.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not link.is_symlink() or os.readlink(link) != str(target):
                temp = link.with_name(f".{link.name}.{os.getpid()}.link")
                unlink_link(temp)
                link.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                directory_link(temp, target)
                os.replace(temp, link)
        except OSError as error:
            print(f"claude: no kept session ({type(error).__name__})", file=sys.stderr)
            return False
        return True

    def resumable(self, resume_id):
        pair = self.sessions_link() if resume_id and self.keep_sessions else None
        return bool(pair and pair[0].is_symlink() and os.readlink(pair[0]) == str(pair[1])
                    and (pair[1] / f"{resume_id}.jsonl").is_file())

    def fork_ready(self):
        """B4: a kept session in RAM that Claude Code can resume. A Mac keeps none, so it never forks."""
        return bool(self.can_fork and not desk.IS_MAC and self.resume_id and self.resumable(self.resume_id))

    async def fork_once(self, text, cwd=None, env=None):
        """B4: claude -p --resume --fork-session on the live session, as probe P2 ran it. The fork gets a fresh session
        id and no tools at all: no built-in tool, no MCP server and no skill, so it can send nothing and the send
        bookkeeping in read_stream never misses a send. Its copy of the session goes the moment it ends, or is
        killed. The live session's own file is never touched."""
        if not self.fork_ready():
            return None
        folder, fork, found = self.sessions_link()[1], str(uuid4()), None
        settings_path = claude_runtime_dir() / "settings.json"
        argv = ["claude", "-p", "--model", self.model, "--effort", self.effort,
                "--resume", self.resume_id, "--fork-session", "--session-id", fork,
                "--tools", "", "--strict-mcp-config", "--disable-slash-commands",
                *(["--settings", str(settings_path)] if settings_path.is_file() else []),
                "--output-format", "json"]
        process = None
        try:
            process = await asyncio.create_subprocess_exec(
                *native_argv(argv, env), cwd=cwd, env=env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, **desk.subprocess_kwargs())
            out, _ = await process.communicate(text.encode())
            try:
                data = json.loads(out)
            except ValueError:
                return None
            if not isinstance(data, dict):
                return None
            found = data.get("session_id") if isinstance(data.get("session_id"), str) else None
            if data.get("is_error") or not isinstance(data.get("result"), str):
                return None
            return data["result"]
        finally:
            if process and process.returncode is None:  # Cut: the fork ends here, and its answer is dropped.
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
                await process.wait()
            for name in {fork, found} - {self.resume_id, None}:
                if re.fullmatch(r"[\w-]+", name):
                    (folder / f"{name}.jsonl").unlink(missing_ok=True)
                    shutil.rmtree(folder / name, ignore_errors=True)

    def refresh_skills(self):
        if self.rendered_skills:  # Only Rook's runtime copy is rendered; a start without one reads the repository.
            _write_wow_plugin(Path(__file__).resolve().parent.parent / "plugin", wow=getattr(self, "wow", False))

    def permission_flags(self):
        """The --permission-mode flag for permission_mode. rook is what Rook forced before: auto, whose classifier
        reviews risky actions. inherit sends no flag, so the person's own Claude Code settings decide."""
        mode = {"careful": "default", "automatic": "auto", "full": "bypassPermissions", "rook": "auto"}.get(
            self.permission_mode)
        return ["--permission-mode", mode] if mode else []

    def setup(self, start, later, wow=False):
        """The setup turn's text. start maps a server to the tools to load now. later names what to find on first
        use. wow enables loading the optional rook:wow skill when installed."""
        # Claude Code loads MCP tool schemas and skills on first use. A loaded schema stays in the context, so
        # load now only what most sessions use.
        start = [f"mcp__{server}__{tool}" for server, tools in start.items() for tool in tools]
        load_wow = "load the rook:wow skill, " if wow and _has_skill("wow") else ""
        return settings.render(f"Setup, not a request from {OWNER}: " + (f"call ToolSearch with select:{','.join(start)}, " if start else "")
                + load_wow + "then reply ready."
                + (f" Find these with ToolSearch when you first need one: {'; '.join(later)}." if later else "")
                + " When a tool you used before is missing, search for it again.")

    def begin(self, process, session, uuid, text):
        """Send the setup turn. The first result on this process belongs to it."""
        send(process, {"type": "user", "session_id": self.resume_id or session, "parent_tool_use_id": None,
                       "uuid": uuid, "message": {"role": "user", "content": text}})
        self.launched()

    def turn(self, process, session, uuid, text, shots, steer):
        """Send one turn: the images, then the text. steer folds it into the running turn."""
        content = [{"type": "image", "source": {"type": "base64", "media_type": image_type(shot),
                                                "data": base64.b64encode(shot).decode()}}
                   for shot in shots] + [{"type": "text", "text": text}]
        send(process, {"type": "user", "session_id": self.resume_id or session, "parent_tool_use_id": None,
                       "uuid": uuid, "origin": {"kind": "human"}, "priority": "now" if steer else "next",
                       "message": {"role": "user", "content": content}})

    def interrupt(self, process):
        """Cancel the running turn and any queued ones."""
        send(process, {"type": "control_request", "request_id": str(uuid4()),
                       "request": {"subtype": "interrupt", "cancel_queued": True}})

    def permit(self, process, ask, allowed, answers=None, reason=None):
        """Answer a permission ask, the control_request message. answers are AskUserQuestion's answers."""
        tool_input = ask["request"].get("input", {})
        if answers is not None:
            tool_input = {**tool_input, "answers": answers}
        decision = ({"behavior": "allow", "updatedInput": tool_input} if allowed else
                    {"behavior": "deny", "message": reason or "The user declined this request."})
        send(process, {"type": "control_response", "response": {
            "subtype": "success", "request_id": ask["request_id"], "response": decision}})

    async def read(self, messages):
        """Rook's messages from the agent's parsed stdout. Claude's stream is the contract, so it passes through. Item 10
        adds two facts: each rate_limit_event also comes as a quota message, and a failed result names its failure_kind
        when the stream said it, by the rate limit's status or the assistant message's error field. No text is read."""
        try:
            async for message in self._read(messages):
                yield message
        finally:
            self.finish_launch()

    async def _read(self, messages):
        refused = kind = None
        async for message in messages:
            if message.get("type") == "rate_limit_event":
                raw_info = message.get("rate_limit_info")
                info = raw_info if isinstance(raw_info, dict) else {}
                if info.get("status") == "rejected":
                    refused = True
                if windows := claude_windows(info):
                    yield {"type": "quota", "windows": windows}
            elif message.get("type") == "assistant" and isinstance(message.get("error"), str):
                kind = CLAUDE_FAILURES.get(message["error"])
            elif message.get("type") == "result":
                self.finish_launch()  # Claude has consumed the prompt.
                if message.get("is_error") and (refused or kind):
                    message = {**message, "failure_kind": "quota" if refused else kind}
                refused = kind = None
            yield message


# Item 10. The assistant message's error field, as the Agent SDK names it, by Rook's failure_kind. Other errors, such
# as a sign-in or a bad request, are neither: a retry or another agent would not help.
CLAUDE_FAILURES = {"rate_limit": "quota", "billing_error": "quota", "server_error": "transient"}


def claude_windows(info):
    """Claude Code's rate_limit_info as quota windows: each of unifiedWindows, and the top-level utilization under its
    rateLimitType. Utilization is 0 to 1."""
    if not isinstance(info, dict):
        return []
    unified = info.get("unifiedWindows")
    found = [(name, window) for name, window in unified.items() if isinstance(window, dict)] if isinstance(unified, dict) else []
    if "utilization" in info:
        found.append((info.get("rateLimitType") or "current", info))
    return [{"name": str(name), "percent": round(window["utilization"] * 100, 1), "resets_at": window.get("resetsAt")}
            for name, window in found if isinstance(window.get("utilization"), (int, float))
            and not isinstance(window["utilization"], bool)]


# Each agent by its name in the agent setting. A "module.Class" string loads only when that agent is chosen, and only
# from module.py beside this file, so a missing or broken harness cannot stop Rook, and no other module of that name
# loads. Never name one after a standard module: Python's own antigravity opens a browser.
HARNESSES = {"claude": Claude, "antigravity": "agy_harness.Antigravity", "codex": "codex_harness.Codex", "pi": "pi_harness.Pi"}


def pick(settings):
    """Return (harness, problem) for the agent that the settings choose. problem is None, or one sentence on why the
    chosen agent cannot run. Then the harness is Claude Code with its defaults."""
    name = settings.get("agent", "claude")
    try:
        chosen = HARNESSES[name]
        if isinstance(chosen, str):
            module, _, cls = chosen.rpartition(".")
            path = Path(__file__).with_name(f"{module}.py")
            if not path.is_file():
                raise FileNotFoundError(f"{path.name} is missing")
            spec = importlib.util.spec_from_file_location(module, path)
            loaded = importlib.util.module_from_spec(spec)
            sys.modules[module] = loaded  # Code that looks its own module up, such as a dataclass, finds it.
            spec.loader.exec_module(loaded)
            chosen = getattr(loaded, cls)
        chosen = chosen(settings.get("agent_model"), settings.get("agent_effort"))
        problem = chosen.ready() if name != "claude" else None
    except Exception as exc:  # A missing or broken harness.
        problem = f"its harness did not load ({exc!r})"
    if problem:
        chosen, problem = Claude(), f"{name.title()} could not start: {problem.rstrip('.')}."
    chosen.permission_mode = settings.get("permission_mode") or Harness.permission_mode
    return chosen, problem


if __name__ == "__main__" and desk.IS_WINDOWS and sys.argv[1:2] == ["--agent"]:
    sys.exit(_windows_agent())
