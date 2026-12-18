"""Rook's main agent on Google's Antigravity CLI (agy), through its Agent Client Protocol server, agy acp.

ACP is JSON-RPC on stdio. This harness opens one session per agy process and turns ACP's messages into the Claude
Code stream-json shapes that harness.py lists, so Rook's reader, watcher, overlay tables and log keep their code.

Nothing of the conversation stays on disk, by the owner's rule: each request carries a screenshot of their screen. agy saves
every session, images included, under its data folder. Rook starts agy with --gemini-dir set to antigravity_home's
folder in the runtime folder, which is memory, and removes the data folder in it at each launch and when the session
ends, at a clean stop too.
The Google sign-in stays in the system keyring, which every agy data folder shares, so no credential is copied.

agy has no flag that denies a tool. antigravity_home's hook sees every tool call. It denies each tool Rook does not
have (subagents, browser, scheduling and any tool a later agy adds) and Rook's denied commands before they run,
with a reason the model reads. The session runs in agy's default mode, which asks before commands and
tool-server calls. decide() answers each ask: it rejects what Rook denies under Claude Code, allows reads, searches,
Rook's own relay.py commands, plain thread sends (SENDS) and the game-data and render tools, and shows the rest on
The owner's permission card.
agy ends its turn at a rejection, with no answer, so the result then says what was declined.

Self-check: ~/.local/share/rook/venv/bin/python desktop/agy_harness.py --check
The file is not named antigravity.py: Python's own antigravity module opens a web page when imported.
"""
import asyncio
import base64
from datetime import datetime, timedelta, timezone
from enum import Enum
import json
import ntpath
import os
from pathlib import Path
import re
import shlex
import shutil
import sqlite3
import stat
import sys
import time

import antigravity_home  # Rook's private agy folder: its skills, instructions and command guard.
import desk
import harness
from harness import Harness, image_type
import machine
import plugin_loader
import settings  # noqa: E402
import usage
OWNER = settings.OWNER_TOKEN  # The owner's name, filled in when the text leaves Rook.

ROOT = Path(__file__).resolve().parents[1]
APP = "antigravity-acp"  # agy's data folder, conversations included, under --gemini-dir. Only agy writes it.
# The owner's own agy sign-in to T3's tool server: agy keeps each tool server's OAuth sign-in here, keyed by its URL. They
# sign in once in interactive agy (/mcp, Authenticate). POSIX links the token file. Windows synchronizes it at launch,
# turn boundaries and exit inside agy's private data folder.
T3_TOKENS = desk.LazyPath(lambda: Path.home() / ".gemini/antigravity-cli/mcp_oauth_tokens.json")
# When T3 rejects that sign-in, agy drops it, and the T3 tools vanish with no error. Neon is told what that means.
T3_LOST = (f"\n\nYour T3 tools come from {OWNER}'s own Antigravity sign-in to T3. If they are gone, or a T3 tool says it "
           f"is not authorized, tell {OWNER} in one sentence that the T3 sign-in for Antigravity has ended, then use the "
           "t3 command as your delegate skill says.")
# Rook's effort names, as Claude Code takes them, and agy's thinking levels. Neon has no max, so max is xhigh.
EFFORTS = {"low": "low", "medium": "medium", "high": "high", "xhigh": "xhigh", "max": "xhigh"}
# No update of the owner's agy install, and no browser: a missing sign-in shows as an error instead.
ENV = {"AGY_CLI_DISABLE_AUTO_UPDATE": "1", "BROWSER": desk.false_exe()}
INITIALIZE = {"protocolVersion": 1, "clientInfo": {"name": "rook", "version": "1"},
              "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}}
# The watchdog: a turn ends when agy has sent nothing for this long with a prompt open and no card waiting on the owner.
# Ten minutes, as Claude Code's own limit for a command (the owner's call, 2026-11-23). agy sends nothing while a command
# runs (58.7 s during sleep 75, run 38) or while it compacts a large session (23 to 25 s in a scratch run, over 60 s
# live, where a 60 s limit cancelled it three turns in a row). On 2026-11-23 a turn hung for nine minutes on a card.
STALL_SECONDS = 600
STALLED = "Antigravity stopped answering, so I stopped that turn. Ask again."
# After Rook cancels a turn (the owner's stop or the watchdog), late text and asks belong to that turn, and Rook drops
# them, for this long. agy answers a cancel within about a second. When its answer never comes, a newer turn's text
# and asks are then its own, so one lost answer cannot mute every turn after it (review 2).
STALE_SECONDS = 5
# agy puts a long command in the background after 10 s, may end its turn while it runs, and then wakes with the
# command's result and more text, though no prompt is open (09:38 live test, run 38). Rook holds such a turn open,
# as Claude Code waits for a command, until agy's next model step ends with no tool open, or it is this quiet.
HELD_QUIET_SECONDS = 10
MODE = "default"  # agy asks before edits, commands and tool-server calls. Its "auto" would run them unseen.
# The owner's call, 2026-11-23, after repeated cards: "full" lets every tool and command that Rook does not deny pass with
# no card, as under Claude Code. The denials in decide() and the hook, and DCG, stay. An agent's question still shows
# its card. "strict" brings back the read-only list and the owner's card for everything else; no mode picks it now. "ask"
# shows the card for every ask that Rook does not deny, so agy's own mode alone decides what it asks.
PERMISSIONS = "full"
# agy's own session mode for each permission_mode. inherit sends none, so the person's own agentMode rules. full
# also starts agy with --dangerously-skip-permissions, agy's always-proceed.
AGY_MODES = {"rook": MODE, "careful": "default", "automatic": "auto", "full": "default"}
# The person's own agy settings that decide how it asks, copied into Rook's private agy folder for inherit.
OWN_SETTINGS = desk.LazyPath(lambda: Path.home() / ".gemini/antigravity-cli/settings.json")
OWN_KEYS = ("agentMode", "toolPermission", "enableTerminalSandbox", "allowNonWorkspaceAccess", "permissions")

# agy's tool names, as Rook's reader knows them from Claude Code. Others keep agy's name.
NAMES = {"run_command": "Bash", "view_file": "Read", "read_file": "Read", "write_file": "Write", "edit_file": "Edit",
         "write_to_file": "Write",
         "replace_file_content": "Edit", "multi_replace_file_content": "Edit", "sed_file": "Edit",
         "grep_search": "Grep", "find_by_name": "Glob", "list_dir": "Glob", "search_web": "WebSearch",
         "read_url_content": "WebFetch", "ask_question": "AskUserQuestion", "invoke_subagent": "Agent",
         "define_subagent": "Agent", "manage_subagents": "Agent", "browser_subagent": "Agent"}
READS = {"Read", "Glob", "Grep", "WebSearch", "WebFetch"}
RAW_READS = {"command_status", "list_resources", "read_resource", "list_permissions", "finish", "wait", "wait_5_seconds"}
T3_READS = {"t3_pending_request", "t3_thread_read", "t3_thread_list", "t3_thread_search", "t3_project_list",
            "t3_project_read", "t3_environment_links", "t3_environment_read", "orchestrator_capabilities"}
# Shell commands that only read, in every form: none of these programs has an option that writes, runs a command
# or waits. A command with any other shell syntax goes to the card. read_only() below holds the programs that do
# have such options, each allowed only in its safe forms.
SAFE_PROGRAMS = {"ls", "cat", "head", "wc", "grep", "stat", "pwd", "echo", "which", "uname", "df", "free", "uptime",
                 "ps", "whoami", "realpath"}
# git log, diff and show: refs, paths and these display options only. No --output, --ext-diff, --textconv or -c.
GIT_SUBCOMMANDS = ("status", "log", "diff", "show")
GIT_FLAGS = {"--", "-s", "--short", "--porcelain", "-b", "--branch", "--oneline", "--stat", "-p", "--patch", "--cached",
             "--staged", "--name-only", "--name-status", "--graph", "--decorate", "--all", "--no-color", "-q",
             "--no-ext-diff", "--no-textconv"}
GIT_PREFIXES = ("--format=", "--pretty=", "--since=", "--until=", "--author=", "--grep=", "--max-count=", "-n")
HYPRCTL_READS = {"activewindow", "clients", "monitors", "workspaces", "activeworkspace", "version"}
T3_READS_CLI = (["thread", "list"], ["thread", "show"], ["environment", "list"])


def short_flag(word, letters):
    """Whether a word is a cluster of short options, such as -fn, that holds one of the letters."""
    return bool(re.fullmatch(r"-[A-Za-z0-9]+", word)) and bool(set(word[1:]) & set(letters))


def read_only(program, args):
    """Whether this program with these arguments only reads and ends by itself."""
    if program in SAFE_PROGRAMS:
        return True
    if program == "tail":  # -f and -F wait for more lines, which would hold the turn open.
        return not any(short_flag(a, "fF") or a.startswith(("--follow", "--retry", "--pid")) for a in args)
    if program == "file":  # -C compiles a magic file, which writes one.
        return not any(short_flag(a, "C") or a.startswith("--compile") for a in args)
    if program == "date":  # -s sets the clock.
        return all(a.startswith("+") or a in ("-u", "--utc", "-R", "-I") or a.startswith(("--iso-8601", "-I"))
                   for a in args)
    if program == "hostname":  # hostname NAME sets it.
        return not args
    if program == "git":
        return bool(args) and args[0] in GIT_SUBCOMMANDS and all(
            not a.startswith("-") or a in GIT_FLAGS or re.fullmatch(r"-\d+", a) or a.startswith(GIT_PREFIXES)
            for a in args[1:])
    if program == "hyprctl":  # One read and nothing else: no --batch, dispatch or keyword.
        return len(reads := [a for a in args if a != "-j"]) == 1 and reads[0] in HYPRCTL_READS
    if program == "t3":
        return args[:2] in T3_READS_CLI and all(not a.startswith("-") or a == "--json" for a in args[2:])
    # An active plugin's read-only program, with no arguments. Last, so it only adds: no built-in rule changes.
    return program in antigravity_home.POLICY["read_only_commands"] and not args
SCRIPTS = {ROOT / "desktop/relay.py", ROOT / "skills/delegate/scripts/t3_threads.py"}
# relay.py subcommands that pass with no card, as prefixes the way Claude Code matches its skills' allowed-tools
# lines. RELAY_SKILLS is exactly those lines' list; check() compares the two. RELAY_CARD holds skill entries that
# would show a card under agy anyway; it is empty, so dark and set pass as under Claude Code (the review agreed:
# going dark is reversible, and set only saves a checked setting for the next start). RELAY_PROMPT are the prompt's own
# commands. restart, reload and daily-restart are refused outright, by antigravity_home: Rook never restarts itself.
RELAY_SKILLS = ("peek ", "quick-type", "panel ", "get", "voices", "fonts", "dusts", "screens", "set ", "agent use ", "show ", "dark ", "decisions", "job ", "media", "forge ", "wow-note ", "wow-data ", "project new ",
                "watch ", "work ", "notify ", "status", "models", "inbox", "threads", "mailbox ", "handoff --print ", "clip ", "audition", "voice ", "onboard ",
                "starter ", "t3-pair", "mac-access",
                "herdr agents", "herdr read ", "pi ", "update --install", "pronounce ")
RELAY_CARD = ()
RELAY_PROMPT = ("timer ", "remember ")
# Phone pairing passes with no card, though no shipped skill offers it: the owner's own workspace skill does.
RELAY_OWNER = ("device pair", "device list")
# relay.py's guarded sends to Herdr agents pass with no card here, like a thread send (SENDS below). They stay out
# of the skill's allowed-tools: under Claude Code they meet the person's own permission mode, as a T3 send does.
RELAY_SENDS = ("herdr send ", "herdr start ")
_OPTIONAL_SKILL_RELAY = {"wow": ("wow-note ", "wow-data ", "clip ")}


def _active_relay_skills():
    dropped = {cmd for skill, cmds in _OPTIONAL_SKILL_RELAY.items()
               if not any((folder / skill / "SKILL.md").is_file()
                          for folder in (ROOT / "skills", ROOT / "wow/skills"))
               for cmd in cmds}
    return tuple(cmd for cmd in RELAY_SKILLS if cmd not in dropped)


def handoff_prints(args):
    """Return whether relay.py handoff args include the --print flag."""
    if args[:1] != ["handoff"]:
        return False
    skip = False
    for arg in args[1:]:
        if skip:
            skip = False
        elif arg == "--print":
            return True
        elif arg.startswith("--"):
            skip = True
    return False


def relay_allowed(args):
    words = " ".join(args) + " "
    plugin = tuple(f"{name} " for name in antigravity_home.POLICY["relay_commands"])  # Active plugins' own commands.
    return not words.startswith(RELAY_CARD) and (words.startswith(_active_relay_skills() + RELAY_PROMPT + RELAY_SENDS
                                                                  + RELAY_OWNER + plugin) or handoff_prints(args))


# DECISION, Fable for the owner, 2026-11-22, for their review: a thread send or start passes without a card, as under Claude
# Code, where a send never shows one. Only a plain t3 thread send or start counts, alone on its command line, with
# its brief in a quoted heredoc. To put sends back on the card, make this ().
SENDS = ("thread send", "thread start")
# How agy's saved session names an API failure that it reported as a normal answer (from T3 Code's driver).
ERROR_STEP = 17
API_ERROR = re.compile(r"Error (\d{3}), Message: (.+?), Status: ([A-Z_]+|\d{3}[^,\n]*)", re.S)
STATUS_ERROR = re.compile(r"(?<![A-Z_])([A-Z_]+) \(code (\d{3})\): ([^\x00-\x1f]+)")
# While agy waits silently on an HTTP 503 capacity retry, its session record already holds the retry step.
RETRY_CHECK_SECONDS = 6
RETRY_POLL_SECONDS = 5
RETRY_ERROR = re.compile(r"API error \(attempt (\d+)\).*?(?:HTTP 503|\bcode 503\b|\bUNAVAILABLE\b|No capacity)",
                         re.S | re.I)
RETRY_503 = re.compile(r"HTTP 503|\bcode 503\b|\bError 503\b|\bUNAVAILABLE\b|No capacity", re.I)


def send(process, message):
    process.stdin.write((json.dumps({"jsonrpc": "2.0", **message}) + "\n").encode())


def stream(kind, **fields):
    return {"type": "stream_event", "parent_tool_use_id": None, "event": {"type": kind, **fields}}


def claude_tool(call, servers):
    """Return (name, input) for an ACP tool call, named as Claude Code names it."""
    name = call.get("name") or call.get("title") or "tool"
    tool_input = call.get("rawInput") if isinstance(call.get("rawInput"), dict) else call.get("args") or {}
    if name == "call_mcp_tool":  # agy loads a tool on demand through this one.
        server, tool, arguments = antigravity_home.mcp_call(tool_input)
        return f"mcp__{server}__{tool}", arguments
    if server := next((server for server in servers if name.startswith(f"mcp_{server}_")), None):
        return f"mcp__{server}__{name[len(server) + 5:]}", tool_input
    if name == "run_command":
        tool_input = {**tool_input, "command": tool_input.get("CommandLine", ""),
                      "run_in_background": tool_input.get("IsDaemon") is True}
    return NAMES.get(name, name), tool_input


def program_of(word):
    """The program a command word starts: a bare name, or a path that is exactly the one PATH finds for its name.
    Any other path, such as ./ls or /tmp/x/cat, gives None, so it is never taken for the safe program."""
    if desk.IS_WINDOWS or "\\" in word or ntpath.splitdrive(word)[0]:
        name = ntpath.basename(word).lower()
        if name.endswith((".bat", ".cmd", ".ps1")) or ":" in name:
            return None
        if ntpath.dirname(word):
            found = shutil.which(name)
            if not ntpath.isabs(word) or not any(
                    path and ntpath.normcase(word) == ntpath.normcase(path) for path in (found, sys.executable)):
                return None
        return name.removesuffix(".exe")
    name = os.path.basename(word)
    if "/" not in word or word == shutil.which(name) or word in ("/usr/bin/python", "/usr/bin/python3", sys.executable):
        return name
    return None


def safe_shell(command):
    """Whether a shell command only reads, is one of Rook's own scripts, or is a thread send (SENDS)."""
    if desk.IS_WINDOWS and antigravity_home.unsupported_shell(command):
        return False
    head = command[:found.start()] if (found := antigravity_home.heredoc(command)) else command
    if re.search(r"[;&<>`$()\\\n]", head):
        return False
    parts = head.split("|")
    for part in parts:
        try:
            words = shlex.split(part)
        except ValueError:
            return False
        if not words or not (program := program_of(words[0])):
            return False
        rest = words[1:]
        if found and not program.startswith("python") and program != "t3":
            return False
        if program == "t3" and any(rest[:2] == send.split() for send in SENDS):
            # Only the skill's form, t3 thread send ID - or start PATH -, alone on its command line.
            if len(parts) > 1 or len(rest) < 4 or rest[2].startswith("-") or rest[3] != "-":
                return False
            continue
        if not found and read_only(program, rest):
            continue
        if not (program.startswith("python") and len(words) > 1 and os.path.isabs(words[1])
                and (script := Path(words[1]).resolve()) in SCRIPTS):
            return False
        if script.name == "relay.py" and not relay_allowed(words[2:]):
            return False
    return True


def rook_shot_read(name, tool_input):
    """Whether this Read call opens a regular ephemeral screenshot inside Rook's private rook-shots folder."""
    if name != "Read" or not isinstance(tool_input, dict):
        return False
    paths = [tool_input[key] for key in ("Path", "AbsolutePath", "file_path", "path")
             if tool_input.get(key) is not None]
    if len(paths) != 1 or not isinstance(paths[0], str) or not paths[0]:
        return False
    try:
        target = Path(paths[0])
        if not target.is_absolute() or ".." in target.parts:
            return False
        shots_dir = desk.runtime_dir() / "rook-shots"
        dir_info = shots_dir.lstat()
        if not stat.S_ISDIR(dir_info.st_mode) or (not desk.IS_WINDOWS and dir_info.st_uid != os.getuid()):
            return False
        if desk.IS_WINDOWS:
            desk.reject_reparse(shots_dir)
            desk.reject_reparse(target)
        root = Path(os.path.realpath(shots_dir))
        if target.parent not in (shots_dir, root):
            return False
        info = target.lstat()
        if not stat.S_ISREG(info.st_mode) or (not desk.IS_WINDOWS and info.st_uid != os.getuid()):
            return False
        return Path(os.path.realpath(target)).parent == root
    except OSError:
        return False


def decide(name, tool_input, denied):
    """Answer an ask by the fixed policy: "deny", "allow", or "ask" the owner on the card. The hook in antigravity_home
    denies the same tools and commands first, so that the model hears why; this is the second line."""
    tool = name.split("__")[-1].strip().lower()
    raw = name not in NAMES.values() and not name.startswith("mcp__")  # A built-in agy tool Rook has no name for.
    if (name == "Agent" or raw and not antigravity_home.allowed_tool(name)
            or name.startswith("mcp__") and (name.split("__")[1] not in antigravity_home.servers()
                                             or antigravity_home.plugin_denied(name.split("__")[1], tool))
            or name.startswith("mcp__t3__") and (tool in denied or not antigravity_home.t3_allowed(tool, tool_input))
            or name in ("Write", "Edit", "notebook_edit") and antigravity_home.writes_rook(tool_input, tool_input.get("Cwd"))
            or name == "Bash" and (antigravity_home.denied_command(command := tool_input.get("command") or "")
                                   or antigravity_home.hidden_program(command)
                                   or antigravity_home.shell_writes_rook(command, tool_input.get("Cwd")))):
        return "deny"
    if name == "Bash" and desk.IS_WINDOWS and antigravity_home.unsupported_shell(command):
        return "ask"
    if PERMISSIONS == "full" or rook_shot_read(name, tool_input):
        return "allow"
    if PERMISSIONS == "ask":
        return "ask"
    if name in RAW_READS:
        return "allow"
    if name == "Bash":
        command = tool_input.get("command") or ""
        return "deny" if antigravity_home.denied_command(command) else "allow" if safe_shell(command) else "ask"
    own_mcp = tuple(f"mcp__{server}__" for server in antigravity_home.servers() if server != "t3")
    if (name in READS or name.startswith(own_mcp)
            or name.startswith("mcp__t3__") and tool in T3_READS):
        return "allow"
    return "ask"


TOOL_STEP = 132  # A tool's step in agy's session record, which holds the tool's output.
# Rook reads tool_result content only for these MCP calls: the watcher for a send, the mailbox for pending requests.
RECORDED_TOOLS = ("mcp__t3__t3_thread_send", "mcp__t3__t3_thread_launch", "mcp__t3__t3_pending_request")
UNSET = object()


def tool_output(update):
    """Return text output from an ACP tool_call_update, or empty string."""
    raw = update.get("rawOutput")
    return (raw["output"] if isinstance(raw, dict) and isinstance(raw.get("output"), str) else
            "".join(str((item.get("content") or {}).get("text", "")) for item in update.get("content") or ()
                    if isinstance(item, dict)) or (json.dumps(raw) if raw else ""))


def recorded_output(folder, session, call_id):
    """A tool's output from agy's in-memory session record: ACP's update for an MCP tool carries none, and the
    watcher needs what t3_thread_send returned. The step that names this tool call wins; "" when none does."""
    if not re.fullmatch(r"[\w-]+", session or "") or not call_id:
        return ""
    for attempt in range(3):  # agy may send the update just before it writes the step. Each try waits 0.3 s at most.
        if attempt:
            time.sleep(0.1)
        try:  # A short timeout: a locked record must not hold Rook's reader, and with it the watchdog.
            database = sqlite3.connect(f"file:{folder / APP / 'conversations' / session}.db?mode=ro", uri=True,
                                       timeout=0.2)
            try:
                rows = database.execute("SELECT step_payload FROM steps WHERE step_type = ? ORDER BY idx DESC "
                                        "LIMIT 20", (TOOL_STEP,)).fetchall()
            finally:
                database.close()
        except sqlite3.Error:
            continue
        for (payload,) in rows:
            text = bytes(payload or b"").decode(errors="replace")
            if re.search(re.escape(call_id) + r"(?!\d)", text) and (found := re.search(r"Completed At: [^\n]*\n(.*?)(?:\x1a|$)", text, re.S)):
                output = found[1].lstrip()
                try:  # A JSON answer, such as a send's, ends where its value ends, not at the record's next field.
                    return output[:json.JSONDecoder().raw_decode(output)[1]]
                except ValueError:
                    return found[1]
    return ""


def brief(text, limit=200):
    """agy's error text, cut at a word near limit characters: Rook speaks it."""
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0].rstrip(",;:.") + "..."


def failure(folder, session):
    """The error text when agy ended the turn on an API failure, which it reports as a normal answer."""
    if not re.fullmatch(r"[\w-]+", session or ""):
        return None
    try:
        database = sqlite3.connect(f"file:{folder / APP / 'conversations' / session}.db?mode=ro", uri=True,
                                   timeout=0.2)  # The reader waits on it: a locked record must not hold it.
        try:
            row = database.execute("SELECT step_type, substr(step_payload, 1, 16384) FROM steps "
                                   "ORDER BY idx DESC LIMIT 1").fetchone()
        finally:
            database.close()
    except sqlite3.Error:
        return None
    if not row or row[0] != ERROR_STEP:
        return None
    text = bytes(row[1] or b"").decode(errors="replace") if not isinstance(row[1], str) else row[1]
    if found := API_ERROR.search(text):
        return f"Antigravity failed: {brief(found[2])} ({brief(found[3], 40)})."
    if found := STATUS_ERROR.search(text):
        return f"Antigravity failed: {brief(found[3])} ({brief(found[1], 40)})."
    return "Antigravity stopped this turn because of an error."


def fs_now_ns():
    """Current wall time on the coarse clock Linux uses for file mtimes, used only when a step has no metadata."""
    return (time.clock_gettime_ns(time.CLOCK_REALTIME_COARSE)
            if hasattr(time, "CLOCK_REALTIME_COARSE") else time.time_ns())


def step_created_ns(meta):
    """Epoch nanoseconds from a step's protobuf metadata.created_at (field 1 Timestamp), or None."""
    if not isinstance(meta, (bytes, bytearray, memoryview)) or not meta:
        return None
    buf = bytes(meta)

    def read_varint(data, pos):
        val = shift = 0
        while pos < len(data):
            byte = data[pos]
            pos += 1
            val |= (byte & 0x7F) << shift
            if not (byte & 0x80):
                return val, pos
            shift += 7
            if shift > 63:
                return None, len(data)
        return None, len(data)

    pos = 0
    while pos < len(buf):
        tag, pos = read_varint(buf, pos)
        if tag is None:
            return None
        field, wire = tag >> 3, tag & 7
        if wire == 0:
            val, pos = read_varint(buf, pos)
            if val is None:
                return None
        elif wire == 1:
            pos += 8
        elif wire == 5:
            pos += 4
        elif wire == 2:
            size, pos = read_varint(buf, pos)
            if size is None or pos + size > len(buf):
                return None
            sub = buf[pos:pos + size]
            pos += size
            if field == 1:
                spos, secs, nanos = 0, None, 0
                while spos < len(sub):
                    stag, spos = read_varint(sub, spos)
                    if stag is None or (stag & 7) != 0:
                        return None
                    sval, spos = read_varint(sub, spos)
                    if sval is None:
                        return None
                    if (stag >> 3) == 1:
                        secs = sval
                    elif (stag >> 3) == 2:
                        nanos = sval
                if secs is not None and secs > 0 and 0 <= nanos < 1_000_000_000:
                    return secs * 1_000_000_000 + nanos
                return None
        else:
            return None
    return None


def retrying(folder, session, after_ns=0, after_fs_ns=0):
    """(idx, attempt) when agy's latest session step is an HTTP 503 capacity retry written at or after the boundary."""
    if not re.fullmatch(r"[\w-]+", session or ""):
        return None
    db_path = folder / APP / "conversations" / f"{session}.db"
    mtime_ns = 0
    for path in (db_path, Path(f"{db_path}-wal")):
        try:
            mtime_ns = max(mtime_ns, path.stat().st_mtime_ns)
        except OSError:
            pass
    if not mtime_ns:
        return None
    try:
        database = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True,
                                   timeout=0.2)  # The reader waits on it: a locked record must not hold it.
        try:
            try:
                row = database.execute("SELECT idx, step_type, substr(step_payload, 1, 16384), metadata FROM steps "
                                       "ORDER BY idx DESC LIMIT 1").fetchone()
            except sqlite3.OperationalError:
                short = database.execute("SELECT idx, step_type, substr(step_payload, 1, 16384) FROM steps "
                                         "ORDER BY idx DESC LIMIT 1").fetchone()
                row = (*short, None) if short else None
        finally:
            database.close()
    except sqlite3.Error:
        return None
    if not row or row[1] != ERROR_STEP:
        return None
    created_ns = step_created_ns(row[3])
    if created_ns is not None:
        if after_ns and created_ns < after_ns:
            return None
    elif after_fs_ns and mtime_ns < after_fs_ns:
        return None
    text = bytes(row[2] or b"").decode(errors="replace") if not isinstance(row[2], str) else row[2]
    if found := RETRY_ERROR.search(text):
        return (row[0], int(found[1]))
    if RETRY_503.search(text):
        return (row[0], None)
    return None


def clear():
    if desk.IS_WINDOWS:
        desk.reject_reparse(antigravity_home.HOME / APP)
    shutil.rmtree(antigravity_home.HOME / APP, ignore_errors=True)


def signed_in(url):
    """Whether the owner's own agy sign-in to the tool server at url is there and not expired. Only the entry's presence
    and expiry are used; the token is never printed, logged or copied."""
    try:
        if desk.IS_WINDOWS:
            desk.reject_reparse(T3_TOKENS)
        entry = json.loads(T3_TOKENS.read_text()).get(url)
    except (OSError, ValueError, AttributeError):
        return False
    if not isinstance(entry, dict) or not entry.get("token"):
        return False
    token = entry["token"] if isinstance(entry["token"], dict) else {}
    if token.get("refresh_token"):
        return True  # agy renews an expired access token with it.
    expiry = entry.get("expiry") or token.get("expiry")
    if not expiry or str(expiry).startswith("0001-01-01"):
        return True  # A token with no expiry, or Go's zero time for none, does not end by time.
    try:  # Go writes nanoseconds and Z; Python reads six digits and an offset.
        when = datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", str(expiry)).replace("Z", "+00:00"))
        if when.tzinfo is None:  # No time zone: Go's own times are UTC.
            when = when.replace(tzinfo=timezone.utc)
        return when > datetime.now(timezone.utc) + timedelta(minutes=5)
    except (ValueError, TypeError, OverflowError):
        return False


def signed_out(error):
    # -32603 with "No browser is available here": agy has no sign-in and, under Rook, no browser to open (T3 Code's
    # antigravityAuthSupport.ts reads it the same way).
    return (error.get("code") == -32000 or "authenticat" in str(error.get("message")).lower()
            or error.get("code") == -32603 and str(error.get("message")).startswith("No browser is available here"))


class Prompt(Enum):
    """Lifecycle states of one ACP prompt sent to agy."""

    OPEN = 1
    HELD = 2
    FOLDED = 3
    CANCELLED = 4
    ABANDONED = 5
    DONE = 6


PROMPT_MOVES = {
    Prompt.OPEN: {Prompt.HELD, Prompt.FOLDED, Prompt.CANCELLED, Prompt.ABANDONED, Prompt.DONE},
    Prompt.HELD: {Prompt.CANCELLED, Prompt.DONE},
    Prompt.FOLDED: {Prompt.DONE},
    Prompt.CANCELLED: {Prompt.CANCELLED, Prompt.ABANDONED, Prompt.DONE},
    Prompt.ABANDONED: {Prompt.DONE},
    Prompt.DONE: set(),
}


class Antigravity(Harness):
    name = "Antigravity"  # In "Antigravity closed" and other errors.
    short = "Antigravity"  # In the permission card: "Antigravity requests Bash."
    # agy reports a tool call after it has started the tool, so a request with no tool mark may have run one.
    marks_tools_first = False
    # The defaults, when the settings name none. The owner chose medium over low (2026-12-05), though on one turn Neon
    # took 14.7 seconds at low and 22.1 at medium. agent_effort low trades thinking for speed.
    model, effort = "gemini-4-neon", "medium"
    # Rook's setup deadline (rook.py setup_deadline): agy falls back when it has sent nothing for setup_quiet seconds,
    # or at setup_limit in all. A working agy streams something every few seconds: in every captured turn its first
    # message came within 6 seconds. The first start of a day took over 30 seconds, and the next one 12.
    setup_quiet, setup_limit = 45, 90
    setup_problem = None  # Why the launch failed, such as a missing sign-in, for Rook's fallback sentence.
    permission_mode = "rook"  # pick() sets the setting's value at a start. A bare harness, as in the checks, is as before.

    def __init__(self, model=None, effort=None):
        super().__init__(model, effort)
        self.reset_connection()

    def refresh_skills(self):
        if self.rendered_skills:
            antigravity_home.refresh_skills(wow="wow" in getattr(self, "servers", {}))

    def ready(self):
        """None when agy is installed, else why not, in one sentence, which also goes to the journal. Rook starts no
        agy to check: each start unpacks about 1 GB. The real launch reports a missing sign-in itself, and Rook then
        falls back with setup_problem's sentence."""
        if plugin_loader.cli("agy"):
            return None
        print("antigravity: not ready: agy is not installed.", file=sys.stderr)
        return "agy is not installed. Install the Antigravity CLI, or ask Rook to use Claude Code."

    def command(self, prompt, servers, session, plugin, denied):
        """The argv. It also rebuilds Rook's private agy folder, with no data folder. ACP takes the prompt and the
        servers in the session, so they wait here. T3's tool server comes along only when the owner's agy sign-in to it
        is there and current; otherwise Rook reaches T3 through the t3 command, as before.
        A ValueError from antigravity_home means its tables no longer match Rook's text."""
        global PERMISSIONS
        if "permission_mode" in vars(self):  # A start, by the setting: Rook's own allow policy only for rook.
            # Each mode is agy's own: full and rook pass what agy asks, and every other mode shows agy's own asks as
            # cards. Rook adds no allow list of its own (the owner, 2026-11-25).
            PERMISSIONS = "full" if self.permission_mode in ("rook", "full") else "ask"
        self.prompt, self.denied = prompt, denied
        self.servers = harness.native_servers({name: server for name, server in servers.items() if "command" in server})
        self.names, self.t3 = list(servers), "t3" in servers
        url = servers.get("t3", {}).get("url")
        self.t3_url = url if url and signed_in(url) else None
        home = antigravity_home.build(wow="wow" in self.servers)
        self.rendered_skills = home / "config/plugins/rook/skills"
        eager = {spec["name"]: spec["eager_tools"] for spec in plugin_loader.servers()}  # Active plugins' tool servers.
        if not self.resume:  # A warm start keeps the data folder, its session in it.
            clear()
        # Rook's servers go in the private mcp_config.json, the one place where agy takes which tools it declares
        # up front (eager) and which it allows: in session/new, agy decides that itself.
        entries = {name: {"command": server["command"], "args": server.get("args", []),
                          "tools": {tool: {"eager": True} for tool in (
                              antigravity_home.SLIDE_TOOLS if name == "render" and "--slides" in server.get("args", [])
                              else antigravity_home.EAGER_TOOLS.get(name, eager.get(name, ())))}}
                   for name, server in self.servers.items()}
        credentials = []
        if self.t3_url:
            tokens = desk.ensure_dir(home / APP) / "mcp_oauth_tokens.json"
            if desk.IS_WINDOWS:
                credentials.append((T3_TOKENS, tokens))
            else:
                tokens.unlink(missing_ok=True)
                tokens.symlink_to(T3_TOKENS)
            entries["t3"] = {"url": self.t3_url, "enabledTools": list(antigravity_home.T3_TOOLS),
                             "tools": {name: {"eager": True} for name in antigravity_home.T3_EAGER}}
        config = home / "config/mcp_config.json"
        config.parent.mkdir(parents=True, exist_ok=True)
        with os.fdopen(desk.open_file(config, os.O_WRONLY | os.O_CREAT | os.O_TRUNC), "w") as out:
            json.dump({"mcpServers": entries}, out)
        if self.permission_mode == "inherit":  # The private folder hides the person's own settings: copy how agy asks.
            try:
                own = json.loads(OWN_SETTINGS.read_text())
            except (OSError, ValueError):
                own = {}
            own = {key: own[key] for key in OWN_KEYS if isinstance(own, dict) and key in own}
            if own:
                path = desk.ensure_dir(home / APP) / "settings.json"
                with os.fdopen(desk.open_file(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC), "w") as out:
                    json.dump(own, out)
        return self.launch(["agy", "acp", "--gemini-dir", str(home), "--app-data-dir", APP,
                            *(["--dangerously-skip-permissions"] if self.permission_mode == "full" else [])],
                           ENV, credentials)

    def resumable(self, resume_id):
        """Whether agy's data folder still holds the session resume_id names."""
        try:
            return bool(resume_id and re.fullmatch(r"[\w-]+", resume_id)
                        and next((antigravity_home.HOME / APP).glob(f"**/*{resume_id}*"), None))
        except OSError:
            return False

    def setup(self, start, later, wow):
        """The setup turn's text. agy has every tool of the session's servers from the start."""
        return antigravity_home.setup(wow)

    def reset_connection(self, process=None, uuid=None):
        self.process, self.session, self.resume_id = process, None, None
        self.next_id, self.calls, self.outbox, self.open, self.folded = 0, {}, [], [], []
        self.texting, self.answer, self.tools, self.asks, self.declined = False, "", set(), {}, None
        self.tool_names = {}  # Each tool call's name, by its id.
        self.cancelled = set()  # Prompts cancelled whose answers have not come yet.
        self.withdrawn = []  # Cards that a new request took back, for control_cancel_request.
        self.held = None  # (rpc, uuid) of a turn agy ended while its tool still ran, held open for the result.
        self.held_reported = False  # Whether Rook was notified that a background command is held.
        self.retrying, self.retry_seen, self.retry_checked, self.clear_retry = False, None, 0.0, False
        self.retry_after, self.retry_after_fs = 0, 0
        self.woke = self.release_now = False  # The held tool finished; a new request ends the held turn.
        self.abandoned = set()  # Prompts the watchdog ended whose answers have not come yet.
        self.spoke_at = None  # When agy's last step spoke with no tool call: its answer, if its prompt stays open.
        # Only a lone prompt, sent while agy owed nothing, held nothing and had no tool end since its last answer,
        # may close HELD_QUIET_SECONDS after agy speaks: agy's words before it read a later prompt are not its answer.
        self.alone = None  # The rpc of the lone prompt, else None.
        self.woken = False  # A tool ended, and no answer that ended all of agy's work has come since.
        self.step_ended = False  # A step that spoke ended outside a lone turn: the next text starts the answer anew.
        self.late_held = None  # The turn ended that way while its background command still runs.
        self.prompt_states = {}  # rpc -> Machine tracking each prompt's life in log-only mode.
        self.folded_rpcs = []  # rpcs folded into self.folded until the steered turn ends.
        self.context, self.turn_began, self.first_words = 0, time.monotonic(), None  # For one journal line a turn.
        self.stale_until = 0  # Until then, late text and asks belong to a turn Rook cancelled.
        # How far the setup got, for one journal line: stage names and seconds, tool names, never the owner's words.
        self.began = self.heard = time.monotonic()
        self.setup_uuid, self.setup_done, self.stages, self.setup_tools = uuid, False, {}, []

    def begin(self, process, session, uuid, text):
        """Start the handshake, and queue the setup turn until the session exists."""
        self.reset_connection(process, uuid)
        self.cwd = desk.process_cwd(getattr(process, "pid", None), getattr(self, "workspace", None))
        self.call("initialize", INITIALIZE)
        self.outbox.append((uuid, [{"type": "text", "text": text}]))
        self.launched()

    def turn(self, process, session, uuid, text, shots, steer):
        """Send one turn: the images, then the text. A prompt sent while one runs steers it."""
        self.refresh_credentials()
        blocks = [{"type": "image", "mimeType": image_type(shot), "data": base64.b64encode(shot).decode()}
                  for shot in shots] + [{"type": "text", "text": text}]
        # A card still open means the owner moved on without answering it, perhaps without seeing it. agy waits for that
        # answer before it reads this turn, so the card is declined and taken back, and this turn goes ahead.
        for request_id, (rpc, options) in list(self.asks.items()):
            self.choose(rpc, options, "reject_once", process)
            self.withdrawn.append(request_id)
            self.heard = time.monotonic()  # And from the card's end, when this turn took it back.
        self.asks.clear()
        if self.held:  # A new request ends the held turn first, with what it has, and the watchdog counts anew.
            self.release_now, self.first_words = True, None  # The new turn's journal numbers start now.
            self.heard = self.turn_began = time.monotonic()
        if self.session:
            self.prompt_now(uuid, blocks)
        else:
            self.outbox.append((uuid, blocks))

    def quiet(self):
        """How long agy may send nothing before the watchdog ends the turn."""
        return (HELD_QUIET_SECONDS if self.held and not self.tools
                or self.spoke_at and not self.held and self.open == [self.alone] else STALL_SECONDS)

    def held_tools(self):
        """Names of tools still running in the background of a held turn, never their inputs."""
        return list(dict.fromkeys(self.tool_names.get(tid, "command") for tid in sorted(self.tools)))

    def log_move(self, event, **fields):
        """Log an untabled prompt state move to stderr without any user text."""
        why = f" ({fields['why']})" if fields.get("why") else ""
        print(f"antigravity: {event} {fields.get('machine')} {fields.get('old')} -> {fields.get('new')}{why}",
              file=sys.stderr)

    def prompt_move(self, rpc, state, why=""):
        """Record a prompt state move in log-only mode and drop finished entries."""
        slot = self.prompt_states.get(rpc)
        if slot is None:
            slot = self.prompt_states[rpc] = machine.Machine("prompt", Prompt.OPEN, PROMPT_MOVES, self.log_move)
        slot.to(state, why)
        if state is Prompt.DONE:
            self.prompt_states.pop(rpc, None)

    def finish_folded(self, why):
        """Mark all folded prompts done when the turn they joined finishes."""
        for rpc in self.folded_rpcs:
            self.prompt_move(rpc, Prompt.DONE, why)
        self.folded_rpcs.clear()

    def end_retry(self):
        """Clear an active HTTP 503 retry notice once agy answers, stalls, or is stopped."""
        if self.retrying:
            self.retrying = False
            yield {"type": "rook_retry", "active": False}

    def release(self):
        """End a held turn: its result is the text since its last tool call, as Claude Code's is."""
        rpc, uuid = self.held
        self.prompt_move(rpc, Prompt.DONE, "release")
        self.finish_folded("release")
        self.turn_line(*self.held_line)  # The held turn's own numbers, kept when it was held.
        self.held, self.woke, self.release_now, self.declined, self.held_reported = None, False, False, None, False
        self.step_ended = False
        if rpc in self.open:
            self.open.remove(rpc)
        self.tools.clear()  # A command still running when a new request came is not the next turn's.
        yield from self.end_retry()
        yield from self.close_text()
        uuids, self.folded, answer, self.answer = self.folded + [uuid], [], self.answer, ""
        yield {"type": "result", "user_message_uuids": uuids, "result": answer, "terminal_reason": "completed",
               "is_error": False, "errors": [], "usage": usage.from_acp(self.held_line[2], self.context)}

    def turn_line(self, began, first, usage):
        """One journal line a turn: speed and size, never content. A slowdown shows here before the owner feels it.
        A turn whose uncached input is over half the context is tagged cache cold, so a prompt-cache miss stands out."""
        cold = "; cache cold" if self.context and (usage.get("inputTokens") or 0) > self.context / 2 else ""
        print(f"antigravity: turn {round(time.monotonic() - began, 1)} s, first output "
              f"{'none' if first is None else round(first, 1)} s; context {self.context} tokens; input "
              f"{usage.get('inputTokens')}, cached {usage.get('cachedReadTokens')}, thinking {usage.get('thoughtTokens')}, "
              f"output {usage.get('outputTokens')}{cold}", file=sys.stderr)

    def flush(self):
        """What Rook's side asked for since the last message: cards taken back, and a held turn to end."""
        for request_id in self.withdrawn:
            yield {"type": "control_cancel_request", "request_id": request_id}
        self.withdrawn.clear()
        if self.release_now and self.held:
            yield from self.release()
        if self.clear_retry:
            self.clear_retry = False
            yield from self.end_retry()
        if self.late_held and not self.tools:  # The command of a turn that ended while it ran is done.
            yield {"type": "rook_held", "active": False, "turn": self.late_held}
            self.late_held = None

    def answered_open(self):
        """End a turn agy has spoken its answer to but never answered, since a command it put in the background keeps
        its session busy (2026-11-27). Its words are the answer; its prompts' late answers are ignored."""
        print(f"antigravity: agy spoke, then sent nothing for {self.quiet()} s with its prompt open; "
              "the turn ends", file=sys.stderr)
        uuids = self.folded + [self.calls[rpc][1] for rpc in self.open]
        for rpc in self.open:
            self.calls[rpc] = ("late", self.calls[rpc][1])
            self.prompt_move(rpc, Prompt.DONE, "spoke")
        self.finish_folded("spoke")
        self.turn_line(self.turn_began, self.first_words, {})
        self.open, self.folded, self.spoke_at, self.declined = [], [], None, None
        self.woken = False  # Its tools' wake steps were this answer's. A tool still running drops at the next prompt.
        answer, self.answer = self.answer, ""
        yield from self.end_retry()
        yield from self.close_text()
        yield {"type": "result", "user_message_uuids": uuids, "result": answer, "terminal_reason": "completed",
               "is_error": False, "errors": [], "running": list(self.tools)}  # Calls whose results still come.
        if self.tools:  # After the result, which clears the turn's notes: this one stays until the command ends.
            self.late_held = uuids[-1]
            yield {"type": "rook_held", "active": True, "turn": uuids[-1], "tools": self.held_tools()}

    def stalled(self, problem=UNSET):
        """End the open turn when agy has sent nothing for STALL_SECONDS: tell the owner in words Rook speaks, cancel the
        prompt so the session stays usable, and drop any late answer to it. Steered turns end with it, not silently."""
        if self.held and not self.tools:  # agy ended this turn itself; its wake said nothing more. No stall.
            yield from self.release()
            return
        if self.held:  # Its command ran past STALL_SECONDS. Its prompt was answered: no late answer comes.
            self.prompt_move(self.held[0], Prompt.DONE, "held_stalled")
            self.open.remove(self.held[0])
            self.folded.append(self.held[1])  # handle() already dropped its calls entry.
            self.held, self.woke, self.held_reported = None, False, False
        uuids = self.folded + [self.calls[rpc][1] for rpc in self.open]
        if problem is UNSET:
            problem = failure(antigravity_home.HOME, self.session)  # A quota or API error should sound like one.
        wedged = bool(self.abandoned)  # An earlier stalled turn never got its answer: agy has stopped for good.
        print(f"antigravity: no word from agy for {self.quiet()} s with a turn open; the turn ends"
              + ("; agy is wedged, so it ends too" if wedged else ""), file=sys.stderr)
        send(self.process, {"method": "session/cancel", "params": {"sessionId": self.session}})
        for rpc in self.open:
            self.calls[rpc] = ("abandoned", self.calls[rpc][1])
            self.prompt_move(rpc, Prompt.ABANDONED, "stalled")
        self.cancelled.update(self.open)  # Its late asks are answered cancelled: no card, and they do not run.
        self.abandoned.update(self.open)  # Its late text is dropped: it would be spoken as the next turn's.
        self.woken = False  # A wake from a tool that ended before the stall belongs to the step the cancel stops.
        self.stale_until = time.monotonic() + STALE_SECONDS
        self.open, self.folded, self.answer = [], [], ""
        self.finish_folded("stalled")
        self.tools.clear()
        yield from self.end_retry()
        yield from self.close_text()
        yield {"type": "result", "user_message_uuids": uuids, "result": problem or STALLED, "terminal_reason": "stalled",
               "is_error": False, "errors": []}
        if wedged:  # Rook's reader then sees it closed; the next request starts a new agy.
            try:
                self.process.kill()
            except ProcessLookupError:
                pass

    def stale(self):
        """Whether late text and asks still belong to a turn Rook cancelled. STALE_SECONDS says why it ends."""
        return time.monotonic() < self.stale_until

    def settle(self, rpc):
        """A prompt's answer came. agy answers prompts in order, so every older cancelled prompt is done too."""
        settled = {older for older in self.cancelled | self.abandoned if older <= rpc}
        self.cancelled = {older for older in self.cancelled if older > rpc}
        self.abandoned = {older for older in self.abandoned if older > rpc}
        for older in sorted(settled):
            if older in self.prompt_states:
                self.prompt_move(older, Prompt.DONE, "settled")

    def interrupt(self, process):
        """Cancel the running turn and any queued ones. A permission ask still open is answered cancelled, and so is
        any ask that comes before the cancelled prompts end."""
        self.outbox.clear()
        self.spoke_at, self.alone = None, None  # A stopped prompt never closes as answered at HELD_QUIET_SECONDS.
        self.retry_checked, self.clear_retry = 0.0, True
        if self.held:  # Stop ends a held turn too, with what it has.
            self.release_now = True
        if self.session:
            send(process, {"method": "session/cancel", "params": {"sessionId": self.session}})
            for rpc in self.open:
                self.prompt_move(rpc, Prompt.CANCELLED, "interrupt")
            self.cancelled.update(self.open)
            self.stale_until = time.monotonic() + STALE_SECONDS
        for rpc, options in self.asks.values():
            send(process, {"id": rpc, "result": {"outcome": {"outcome": "cancelled"}}})
        self.asks.clear()

    def permit(self, process, ask, allowed, answers=None, reason=None):
        """Answer a permission ask that the owner's card decided. answers are the card's answers to a question. An ask
        that a cancel already answered gets no second answer. ACP's answer carries no reason, so reason goes unsaid."""
        if ask["request_id"] not in self.asks:
            return
        rpc, options = self.asks.pop(ask["request_id"])
        self.heard = time.monotonic()  # The watchdog counts from the owner's answer, not from before the card.
        if answers is not None:
            wanted = {str(answer).strip().lower() for answer in answers.values()}
            option = next((option for option in options
                           if (option.get("name") or option.get("optionId", "")).strip().lower() in wanted), None)
            outcome = ({"outcome": "selected", "optionId": option["optionId"]} if option else {"outcome": "cancelled"})
            send(process, {"id": rpc, "result": {"outcome": outcome}})
        else:
            self.declined = None if allowed else ask["request"]["tool_name"]
            self.choose(rpc, options, "allow_once" if allowed else "reject_once", process)

    async def read(self, messages):
        """Rook's messages, in Claude Code's shapes, from agy's JSON-RPC. It also answers agy's requests, through
        the process that begin() kept. When agy closes, or Rook stops and cancels this reader, the session's files
        go. Rook leaves with os._exit, which runs no exit handlers, so this is the clean stop's removal."""
        process, waiting = self.process, None
        if process is None:
            return
        stream = messages.__aiter__()

        async def next_message():
            return await stream.__anext__(), time.time_ns(), fs_now_ns()

        try:
            while True:
                for converted in self.flush():
                    yield converted
                # The watchdog: a prompt open, no card waiting on the owner, and nothing from agy for STALL_SECONDS. It
                # looks again each second, since a prompt or a take-back from Rook's side does not wake this wait.
                watching = self.open and not self.asks
                limit = min(1, RETRY_POLL_SECONDS, max(0.1, self.heard + self.quiet() - time.monotonic())) if watching else 1
                waiting = waiting or asyncio.ensure_future(next_message())
                if not (await asyncio.wait({waiting}, timeout=limit))[0]:
                    if watching and time.monotonic() - self.heard >= self.quiet():
                        problem = (None if self.held and not self.tools
                                   or self.spoke_at and not self.held and not set(self.open) & self.cancelled
                                   else await asyncio.to_thread(failure, antigravity_home.HOME, self.session))
                        if self.open and not self.asks and not self.release_now and time.monotonic() - self.heard >= self.quiet():
                            # A turn agy spoke in ends quietly, unless the owner stopped it.
                            for converted in (self.answered_open() if self.spoke_at and not self.held
                                              and not set(self.open) & self.cancelled
                                              else self.stalled(problem=problem)):
                                yield converted
                    elif (watching and not self.held and not self.tools
                          and not (self.spoke_at and self.open == [self.alone])
                          and not (set(self.open) & self.cancelled) and self.session):
                        now = time.monotonic()
                        if now - self.heard >= RETRY_CHECK_SECONDS and now - self.retry_checked >= RETRY_POLL_SECONDS:
                            self.retry_checked = now
                            session, after_ns, after_fs = self.session, self.retry_after, self.retry_after_fs
                            retry = await asyncio.to_thread(
                                retrying, antigravity_home.HOME, session, after_ns, after_fs)
                            if (retry is not None and retry != self.retry_seen and self.session == session
                                    and not waiting.done() and self.open and not self.asks and not self.held
                                    and not self.tools and not (self.spoke_at and self.open == [self.alone])
                                    and not (set(self.open) & self.cancelled) and not self.clear_retry):
                                self.retry_seen = retry
                                attempt = f" (attempt {retry[1]})" if retry[1] is not None else ""
                                print(f"antigravity: retrying after HTTP 503{attempt}", file=sys.stderr)
                                if not self.retrying:
                                    self.retrying = True
                                    yield {"type": "rook_retry", "active": True, "code": 503, "attempt": retry[1]}
                    continue
                try:
                    message, recv_ns, recv_fs = waiting.result()
                except StopAsyncIteration:
                    break
                waiting = None
                self.heard = time.monotonic()  # Rook's setup deadline waits while agy keeps sending.
                self.retry_after, self.retry_after_fs = recv_ns, recv_fs
                for converted in self.end_retry():
                    yield converted
                if not self.setup_done:
                    self.trace(message)
                for converted in self.flush():  # Before agy's next words, which may belong to the new request.
                    yield converted
                prepared = await self.prepare(message)
                for converted in self.flush():  # Flush anything queued while the worker thread ran.
                    yield converted
                for converted in self.handle(message, prepared):
                    if converted["type"] == "result":
                        self.refresh_credentials()
                    if (converted["type"] == "result" and not self.setup_done
                            and self.setup_uuid in converted["user_message_uuids"]):
                        self.setup_done = True
                        print(f"antigravity: setup answered {self.progress()}", file=sys.stderr)
                    yield converted
        finally:
            if waiting is not None:
                waiting.cancel()
            if self.process is process and not self.setup_done:
                print(f"antigravity: setup ended unanswered {self.progress()}", file=sys.stderr)
            if self.process is process:
                self.finish_launch()
            if self.process is process and not self.keep_on_stop:  # Not the files of a newer launch, or a kept session.
                clear()

    def trace(self, message):
        """Note the first time each setup stage happened."""
        at = round(time.monotonic() - self.began, 1)
        kind = message.get("method") or self.calls.get(message.get("id"), (None,))[0]
        update = ((message.get("params") or {}).get("update") or {})
        stage = ({"initialize": "initialized", "session/new": "session opened", "session/resume": "session resumed",
                  "prompt": "answer"}.get(kind)
                 or {"agent_thought_chunk": "first thought", "agent_message_chunk": "first text"}.get(
                     update.get("sessionUpdate")))
        if stage and "error" in message:  # Such as a missing sign-in: say so, with the error's code only.
            stage = f"{kind} failed ({(message.get('error') or {}).get('code')})"
        if stage:
            self.stages.setdefault(stage, at)
        if update.get("sessionUpdate") == "tool_call":
            self.setup_tools.append(f"{update.get('name')} at {at}")

    def progress(self):
        stages = ", ".join(f"{stage} {at}" for stage, at in self.stages.items()) or "nothing from agy"
        return (f"after {round(time.monotonic() - self.began, 1)} s: {stages}"
                + (f"; tools: {', '.join(self.setup_tools)}" if self.setup_tools else ""))

    # ---- the converter ----

    def call(self, method, params, kind=None, uuid=None):
        self.next_id += 1
        self.calls[self.next_id] = (kind or method, uuid)
        send(self.process, {"id": self.next_id, "method": method, "params": params})
        return self.next_id

    def owed(self):
        """Whether agy still owes an answer to a prompt, open or ended by Rook."""
        return any(kind in ("prompt", "late", "abandoned") for kind, _ in self.calls.values())

    def prompt_now(self, uuid, blocks):
        # A prompt answered_open() or the watchdog closed does not count: agy may never answer it.
        lone = not (any(kind == "prompt" for kind, _ in self.calls.values()) or self.held or self.woken)
        if not self.open:
            # Text agy wrote with no prompt open, such as a late wake, is not this answer.
            self.answer, self.step_ended = "", False
            self.turn_began = time.monotonic()
            self.first_words = None
            self.tools.clear()  # A command of a turn that ended open is not this turn's; flush() clears its note.
        # The watchdog counts from the prompt, not an old message. A steer restarts it only when agy has spoken, once:
        # on a silent turn, Rook's first-output watchdog needs heard to stay at or before the turn's start.
        if not self.open or self.spoke_at:
            self.heard = time.monotonic()
        self.spoke_at = None  # agy has not spoken to this prompt yet.
        self.retry_checked, self.retry_after, self.retry_after_fs = 0.0, time.time_ns(), fs_now_ns()
        if uuid == self.setup_uuid:
            self.stages.setdefault("setup sent", round(time.monotonic() - self.began, 1))
        rpc = self.call("session/prompt", {"sessionId": self.session or "", "prompt": blocks},
                        "prompt", uuid)
        self.open.append(rpc)
        self.alone = rpc if lone else None
        self.prompt_states[rpc] = machine.Machine("prompt", Prompt.OPEN, PROMPT_MOVES, self.log_move)

    def choose(self, rpc, options, kind, process=None):
        option = next((option for option in options if option.get("kind") == kind), None)
        send(process or self.process, {"id": rpc, "result": {"outcome": (
            {"outcome": "selected", "optionId": option["optionId"]} if option else {"outcome": "cancelled"})}})

    def close_text(self):
        if self.texting:
            self.texting = False
            yield stream("content_block_stop")

    def system_append(self):
        """Build the system prompt append, including project memory lines."""
        return (antigravity_home.prompt(self.prompt, self.cwd, beats=self.narrate_beats)
                + settings.render(T3_LOST if self.t3_url else ""))

    def needs_recorded(self, update):
        """Return whether this tool update needs a session-record lookup."""
        call_id = update.get("toolCallId")
        return (update.get("sessionUpdate") == "tool_call_update" and update.get("status") == "completed"
                and call_id in self.tools and self.tool_names.get(call_id) in RECORDED_TOOLS
                and not tool_output(update))

    def needs_failure(self, kind, rpc, message):
        """Return whether this prompt response needs a session-record error lookup."""
        if kind != "prompt" or message.get("error"):
            return False
        if (message.get("result") or {}).get("stopReason") != "end_turn":
            return False
        held = bool(self.tools and self.open == [rpc] and rpc not in self.cancelled and not self.held)
        folded = len(self.open) > 1 and rpc not in self.cancelled
        return not held and not folded

    async def prepare(self, message):
        """Run blocking lookups for one ACP message in a worker thread."""
        method, rpc = message.get("method"), message.get("id")
        if method == "session/update":
            update = (message.get("params") or {}).get("update") or {}
            if self.needs_recorded(update):
                return {"recorded": await asyncio.to_thread(
                    recorded_output, antigravity_home.HOME, self.session, update["toolCallId"])}
        elif not method and rpc in self.calls:
            kind = self.calls[rpc][0]
            if kind == "initialize" and not message.get("error"):
                return {"append": await asyncio.to_thread(self.system_append)}
            if self.needs_failure(kind, rpc, message):
                return {"problem": await asyncio.to_thread(failure, antigravity_home.HOME, self.session)}
        return {}

    def handle(self, message, prepared=None):
        prepared = prepared or {}
        method, rpc = message.get("method"), message.get("id")
        if method == "session/update":
            yield from self.update((message.get("params") or {}).get("update") or {}, prepared)
        elif method == "session/request_permission":
            yield from self.ask(rpc, message.get("params") or {})
        elif method:
            if rpc is not None:
                send(self.process, {"id": rpc, "error": {"code": -32601, "message": "Rook does not offer this."}})
        elif rpc in self.calls:
            yield from self.answered(*self.calls.pop(rpc), rpc, message, prepared)

    def answered(self, kind, uuid, rpc, message, prepared=None):
        prepared = prepared or {}
        error = message.get("error")
        if kind in ("prompt", "late", "abandoned"):  # agy answers in order: an older ended prompt's answer is lost.
            for older in [old for old, (was, _) in self.calls.items() if was in ("late", "abandoned") and old < rpc]:
                del self.calls[older]  # Should it still come, handle() drops it as an unknown id.
        if kind == "initialize" and not error:
            append = prepared["append"] if "append" in prepared else self.system_append()
            # A warm start resumes the kept session: session/resume restores it with no replay, as session/load would.
            self.call("session/resume" if self.resume else "session/new",
                      {**({"sessionId": self.resume} if self.resume else {}), "cwd": self.cwd,
                       "_meta": {"antigravity": {"systemPrompt": {"append": append}}},
                       "mcpServers": []})  # Rook's servers come from mcp_config.json.
        elif kind in ("session/new", "session/resume") and not error:
            # A resumed session is back on agy's default model, so the options below go again.
            self.session = (message.get("result") or {}).get("sessionId") or self.resume
            self.resume_id = self.session
            mode = AGY_MODES.get(self.permission_mode)  # None for inherit: the person's own agentMode rules.
            for option, value in (("model", self.model), ("thought_level", EFFORTS.get(self.effort, "low")),
                                  *((("mode", mode),) if mode else ())):
                self.call("session/set_config_option", {"sessionId": self.session, "configId": option, "value": value})
            yield {"type": "system", "subtype": "init",
                   "mcp_servers": [{"name": name, "status": "connected"} for name in self.servers]
                   + ([{"name": "t3", "status": "connected" if self.t3_url else "needs-auth"}] if self.t3 else [])}
            for uuid, blocks in self.outbox:
                self.prompt_now(uuid, blocks)
            self.outbox.clear()
        elif kind in ("initialize", "session/new", "session/resume"):
            # With no session, agy is no use. A failed resume ends it too, and Rook starts a fresh session. Ending it ends the stream before the setup answer, so Rook falls back.
            print(f"antigravity: {kind} failed{', not signed in' if signed_out(error) else ''}: {error}",
                  file=sys.stderr)
            self.setup_problem = ("Antigravity is not signed in. Run agy in a terminal and finish the Google sign-in, "
                                  "then restart Rook." if signed_out(error)
                                  else f"Antigravity refused a session: {brief((error or {}).get('message'))}.")
            self.process.kill()
        elif kind == "session/set_config_option" and error:
            print(f"antigravity: an option was refused: {error}", file=sys.stderr)
        elif kind in ("abandoned", "late"):  # The late answer to a turn the watchdog or answered_open() ended.
            self.settle(rpc)
            if self.open:  # The text before it is older work's: the open prompt's own text comes after.
                self.answer, self.step_ended, self.spoke_at = "", False, None
        elif kind == "prompt":
            if ((message.get("result") or {}).get("stopReason") == "end_turn" and not error and self.tools
                    and self.open == [rpc] and rpc not in self.cancelled and not self.held):
                self.prompt_move(rpc, Prompt.HELD, "held")
                self.held = (rpc, uuid)  # agy ended the turn with its command in the background: hold it open.
                self.held_line = (self.turn_began, self.first_words, (message.get("result") or {}).get("usage") or {})
                self.held_reported = True
                self.settle(rpc)  # Older stopped or stalled prompts are done too. rpc itself is not cancelled.
                yield from self.close_text()
                yield {"type": "rook_held", "active": True, "turn": uuid, "tools": self.held_tools()}
                return
            self.open.remove(rpc)
            if not self.open:  # A tool agy never finished must not hold the next turn open.
                self.tools.clear()
            interrupted = rpc in self.cancelled
            self.settle(rpc)
            if self.open and not interrupted:  # A later prompt steered this one: its text belongs to that prompt.
                self.prompt_move(rpc, Prompt.FOLDED, "folded")
                self.folded_rpcs.append(rpc)
                self.folded.append(uuid)
                # Keep self.texting open across a fold while the earlier step is still streaming chunks; closing it
                # mid-sentence would split written notes into a fresh text block and leak them into TTS.
                self.answer, self.step_ended, self.spoke_at = "", False, None  # The later prompt's answer starts here.
                return
            yield from self.close_text()
            if not interrupted:
                self.prompt_move(rpc, Prompt.DONE, "answered")
            # A turn the owner stopped never folds into the next one. The prompts folded into it end with it.
            self.finish_folded("cancelled" if interrupted else "answered")
            uuids, self.folded = self.folded + [uuid], []
            stop = (message.get("result") or {}).get("stopReason")
            problem = (f"Antigravity refused the request: {error.get('message')}" if error else
                       "You have reached your Antigravity quota for now." if stop == "refusal" else
                       (prepared["problem"] if "problem" in prepared
                        else failure(antigravity_home.HOME, self.session))
                       if stop == "end_turn" else None)
            answer, self.answer, declined, self.declined = self.answer, "", self.declined, None
            self.step_ended, self.spoke_at = False, None
            self.turn_line(self.turn_began, self.first_words, (message.get("result") or {}).get("usage") or {})
            if declined and not answer.strip() and not problem and stop == "end_turn":
                answer = f"Antigravity ended the turn when {declined} was declined."  # agy says nothing then.
            yield {"type": "result", "user_message_uuids": uuids, "result": problem or answer,
                   "terminal_reason": "error" if problem else "cancelled" if interrupted
                   else "completed" if stop == "end_turn" else stop,
                   "is_error": bool(problem), "errors": [problem] if problem else [],
                   "usage": usage.from_acp((message.get("result") or {}).get("usage"), self.context),
                   # Item 10: the refusal stop is agy's quota, by its stop reason. Its error text is kept, never parsed.
                   **({"failure_kind": "quota"} if stop == "refusal" and not error else {})}
        if kind in ("prompt", "late", "abandoned") and not (self.open or self.held or self.owed()):
            self.woken = False  # agy has answered everything: its wake steps are over.

    def update(self, update, prepared=None):
        prepared = prepared or {}
        kind = update.get("sessionUpdate")
        if self.first_words is None and self.open:  # agy's first sign of life, of any kind, such as a thought.
            self.first_words = time.monotonic() - self.turn_began
        if kind == "agent_message_chunk":
            text = (update.get("content") or {}).get("text")
            if not isinstance(text, str) or not text or self.abandoned and self.stale():  # An ended turn's.
                return
            if not self.texting:
                self.texting = True
                yield stream("content_block_start", content_block={"type": "text", "text": ""})
            if self.step_ended:  # An earlier step's words may predate the open prompt: the newest step wins.
                self.answer, self.step_ended = "", False
            self.answer += text
            yield stream("content_block_delta", delta={"type": "text_delta", "text": text})
        elif kind == "agent_thought_chunk":  # Dropped by default; opt-in emits non-answer thought events.
            if not self.narrate_thoughts:
                return
            text = (update.get("content") or {}).get("text")
            if isinstance(text, str) and text and not (self.abandoned and self.stale()):
                yield {"type": "thought", "text": text}
        elif kind == "tool_call":
            yield from self.close_text()
            self.spoke_at = None  # A tool step: agy is still working.
            name, tool_input = claude_tool(update, self.names)
            self.answer, self.step_ended = "", False  # Like Claude Code's result: the text after the last tool call.
            if update.get("status") not in ("completed", "failed"):  # agy sends a declined call's twin born failed.
                self.tools.add(update.get("toolCallId"))
            self.tool_names[update.get("toolCallId")] = name
            yield stream("content_block_start", content_block={"type": "tool_use", "id": update.get("toolCallId"),
                                                               "name": name, "input": {}})
            born = {"status": update["status"]} if update.get("status") in ("completed", "failed") else {}
            yield {"type": "assistant", "parent_tool_use_id": None, "message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": update.get("toolCallId"), "name": name, "input": tool_input, **born}]}}
        elif kind == "tool_call_update" and update.get("status") in ("completed", "failed"):
            self.woken, self.spoke_at = True, None  # A tool result starts another step: agy is not done.
            if update.get("toolCallId") not in self.tools:  # A closed turn's tool: its wake may speak to any prompt.
                self.alone = None
                return
            self.tools.discard(update["toolCallId"])
            self.woke = self.woke or bool(self.held and not self.tools)  # The held turn's command finished.
            output = tool_output(update)
            if (not output and update["status"] == "completed"
                    and self.tool_names.get(update["toolCallId"]) in RECORDED_TOOLS):
                output = (prepared["recorded"] if "recorded" in prepared
                          else recorded_output(antigravity_home.HOME, self.session, update["toolCallId"]))
            yield {"type": "user", "parent_tool_use_id": None, "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": update["toolCallId"], "content": output,
                 "is_error": update["status"] == "failed"}]}}
            if self.held and not self.tools and self.held_reported:
                self.held_reported = False
                yield {"type": "rook_held", "active": False, "turn": self.held[1]}
        elif kind == "usage_update":  # The end of one model step: text after it is a new block, as in Claude Code.
            used = update.get("used")
            if used and used < self.context:  # agy marks no compaction: its context only shrinks when it compacts.
                yield {"type": "system", "subtype": "compact_boundary"}
            self.context = used or self.context  # Tokens in the session's context now.
            spoke = self.texting  # A step that only called a tool, such as command_status, has said nothing yet.
            yield from self.close_text()
            # Spoken words that this answer no longer holds, such as an older step's cut away, arm no close.
            self.spoke_at = time.monotonic() if spoke and self.answer and self.open and not self.held else None
            if spoke and not self.held and self.open != [self.alone]:
                self.step_ended = True
            if self.held and self.woke and not self.tools and spoke:  # agy's wake after the held command has spoken.
                self.woken = False  # Only here is the wake over. A silent, stopped or overtaken hold keeps it due.
                yield from self.release()

    def ask(self, rpc, params):
        call, options = params.get("toolCall") or {}, params.get("options") or []
        if self.cancelled and self.stale():  # It belongs to a turn Rook cancelled: no card, and it does not run.
            send(self.process, {"id": rpc, "result": {"outcome": {"outcome": "cancelled"}}})
            return
        if str(call.get("toolCallId", "")).startswith("interaction_"):  # A question for the owner, not an approval.
            name, verdict = "AskUserQuestion", "ask"
            tool_input = {"questions": [{"question": call.get("title") or "Choose an option.", "header": "Question",
                                         "multiSelect": False, "options": [
                                             {"label": option.get("name") or option.get("optionId"), "description": ""}
                                             for option in options]}]}
        else:
            name, tool_input = claude_tool(call, self.names)
            verdict = decide(name, tool_input, self.denied)
        if verdict != "ask":
            # The journal is on disk: the verdict and the tool's name only, never its input, which holds the owner's words.
            print(f"antigravity: {verdict} {name}", file=sys.stderr)
            self.declined = name if verdict == "deny" else self.declined
            self.choose(rpc, options, "allow_once" if verdict == "allow" else "reject_once")
            return
        request_id = f"acp-{rpc}"
        self.asks[request_id] = (rpc, options)
        yield {"type": "control_request", "request_id": request_id, "rpc": rpc, "options": options,
               "request": {"subtype": "can_use_tool", "tool_name": name, "input": tool_input}}


if __name__ == "__main__" and sys.argv[1:2] == ["--check"]:
    desk.refuse_real_state()
    # The self-checks live in agy_harness_checks.py, run in this module's namespace to see and change its globals.
    checks = Path(__file__).with_name("agy_harness_checks.py")
    exec(compile(checks.read_bytes(), str(checks), "exec"), globals())
    check()
