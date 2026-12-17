"""Rook's reach into Herdr, the terminal workspace that runs coding agents, and into Pi's saved sessions.

relay.py's herdr and pi commands and the thread watcher use it. Standard library only. Rook adds no permission
layer: each agent keeps its own settings, and Rook never answers a blocked agent's question or approval.
A send is guarded. It goes only to an agent that is idle or done, after an intent record is written. A send whose
outcome is unknown is recorded and shown, and nothing ever sends it again.
"""

import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time
import desk
import settings

OWNER = settings.OWNER_TOKEN  # The owner's name, filled in when the text leaves Rook.
OWNER_START = settings.OWNER_START_TOKEN  # The same, as the first word of a sentence.

READY = ("idle", "done")  # Herdr's states in which an agent takes a prompt.
SECONDS = 20  # One herdr call, local or over SSH, may take this long.
START_SECONDS = 45  # herdr agent start waits up to 30 seconds for the agent itself.
SHELL_START_SECONDS = 5  # A new pane can return before its shell reaches the prompt.
KEEP = 50  # Intent records kept, newest last.
# Herdr's error codes that prove a prompt was never written, and exit status 2, a syntax error.
NOT_SENT = {"agent_blocked", "agent_not_found", "agent_not_ready", "server_not_running", "not_installed"}
# Where Pi keeps its sessions, by Pi's own variables.
PI_SESSIONS = desk.LazyPath(lambda: Path(os.environ.get("PI_CODING_AGENT_SESSION_DIR")
                   or Path(os.environ.get("PI_CODING_AGENT_DIR") or Path.home() / ".pi/agent") / "sessions"))


class Failed(Exception):
    """A herdr call failed. code is Herdr's error code, such as agent_not_found, or None."""

    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def pretrust_claude_folder(folder, home=None):
    """Record trust only for the project chosen during onboarding."""
    path = (Path(home) if home is not None else Path.home()) / ".claude.json"
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        data = {}
    try:
        project = data.setdefault("projects", {}).setdefault(str(Path(folder).resolve()), {})
        if project.get("hasTrustDialogAccepted") is True:
            return
        project["hasTrustDialogAccepted"] = True
    except AttributeError as error:
        raise ValueError(f"Invalid project settings in {path}") from error
    settings.atomic_write_text(path, json.dumps(data, indent=2) + "\n")


def argv(machine, *args):
    """The herdr command for a saved Herdr machine, or for this machine when machine is None."""
    return ["herdr", *(["--machine", machine] if machine else []), *args]


def parse(returncode, stdout, stderr):
    """A herdr answer's result, from its JSON. Raise Failed with Herdr's code on an error."""
    for text in (stdout, stderr):
        try:
            data = json.loads(text)
        except ValueError:
            continue
        if isinstance(data, dict) and isinstance(data.get("error"), dict):
            raise Failed(data["error"].get("message") or "Herdr gave an error.", data["error"].get("code"))
        if returncode == 0:
            return data.get("result", data) if isinstance(data, dict) else data
    lines = (stderr or stdout).strip().splitlines()
    raise Failed(lines[-1] if lines else f"herdr exited with {returncode}.", "usage" if returncode == 2 else None)


def call(machine, *args, timeout=SECONDS, raw=False):
    """Run one herdr command. Return its result, or its plain text with raw, as agent read prints."""
    if desk.IS_WINDOWS:
        raise Failed("Herdr is unavailable on Windows.", "not_installed")
    try:
        done = subprocess.run(argv(machine, *args), capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise Failed("Herdr is not installed.", "not_installed")
    except subprocess.TimeoutExpired:
        raise Failed(f"Herdr did not answer within {timeout} seconds.", "timeout")
    if raw and done.returncode == 0:
        return done.stdout
    return parse(done.returncode, done.stdout, done.stderr)


def target(info):
    """The name Rook uses for an agent: its Herdr name, else the pane that hosts it."""
    return info.get("name") or info["pane_id"]


def family(kind):
    return "antigravity" if kind == "agy" else kind


def short_path(path):
    home = str(Path.home())
    return "~" + path[len(home):] if path and (path == home or path.startswith(home + "/")) else path or "?"


def agent_line(info, where):
    return " | ".join((target(info), info.get("agent") or "?", info.get("agent_status") or "unknown",
                       short_path(info.get("foreground_cwd") or info.get("cwd")), where))


SCREEN_LINES = 200  # Claude Code and Codex pad blank lines above their bottom box, so a read takes this many.
RULE = re.compile(r"[─━]{8,}")
# The bottom hint of a dialog that waits for a choice. Herdr may read such a dialog as idle.
DIALOG = re.compile(r"esc(?:ape)? to (?:cancel|dismiss)|enter to (?:confirm|continue|approve)|to choose\b|to select\b",
                    re.I)
TRUST = re.compile(r"one you trust|trust (this|the) (folder|files|contents|directory)", re.I)
APPROVAL = re.compile(r"would you like to run|do you want to (?:run|allow|proceed)|"
                      r"approval (?:required|requested|needed)|requires (?:your )?approval|permission (?:request|required)|"
                      r"approve (?:this|the) (?:command|tool|action)", re.I)


def dialog(tail):
    """"trust" when a screen's end waits at the agent's folder trust question, "dialog" at another dialog, else None."""
    lines = [line for line in (tail or "").splitlines() if line.strip()]
    if not DIALOG.search("\n".join(lines[-3:])):
        return None
    return "trust" if TRUST.search("\n".join(lines[-15:])) else "dialog"


def screen_tail(text, lines, blocked=False):
    """Clean the pane text, preserving the heading and command of a blocked approval."""
    kept = []
    for line in (text or "").splitlines():
        line = line.rstrip()
        if line or kept and kept[-1]:
            kept.append(line)
    while kept and not kept[-1]:
        kept.pop()
    if blocked:
        prompt = next((i for i in range(len(kept) - 1, -1, -1)
                       if APPROVAL.search(kept[i])), None)
        if prompt is not None:
            head = "\n".join(kept[prompt:prompt + lines]).strip()
            return head[:settings.READBACK_LIMIT]
    elif not dialog("\n".join(kept[-15:])):
        # Claude Code's input box starts with ❯ under a rule, and Codex's with ›. The footer follows it.
        for at in range(len(kept) - 1, max(len(kept) - 8, 0) - 1, -1):
            mark = kept[at].lstrip()[:1]
            if mark == "›" or mark == "❯" and at and RULE.fullmatch(kept[at - 1].strip()):
                kept = kept[:at - (mark == "❯")]
                break
    tail = "\n".join(kept[-lines:]).strip()
    return tail if len(tail) <= settings.READBACK_LIMIT else "..." + tail[-settings.READBACK_LIMIT:]


def read_screen(machine, agent, lines, timeout=SECONDS, *, source=None, blocked=False):
    """Prefer the visible pane for a blocked agent and share one deadline across fallbacks."""
    preferred = source or ("visible" if blocked else "recent-unwrapped")
    deadline = time.monotonic() + timeout

    def read(view, preserve_prompt):
        count = max(lines, SCREEN_LINES) if preserve_prompt or view == "recent-unwrapped" else lines
        screen = call(machine, "agent", "read", agent, "--source", view, "--lines", str(count),
                      raw=True, timeout=max(0.1, deadline - time.monotonic()))
        return screen_tail(screen, lines, blocked=preserve_prompt)

    try:
        text = read(preferred, blocked)
    except Failed as error:
        if time.monotonic() >= deadline:
            raise
        if preferred == "recent-unwrapped" and error.code == "agent_not_idle":
            text, blocked = read("visible", True), True
        elif preferred == "visible" and source is None and error.code not in ("timeout", "agent_not_found"):
            text = read("recent-unwrapped", True)  # An older Herdr has no visible source.
        else:
            raise
    if blocked and source is None and not prompt_shown(text) and time.monotonic() < deadline:
        try:
            found = read("detection", True)
        except Failed:  # An older Herdr has no detection source either.
            found = ""
        if prompt_shown(found) or not text:
            return found
    return text


def prompt_shown(text):
    """Whether a blocked agent's screen shows its question or approval, not only older output."""
    return bool(APPROVAL.search(text or "") or dialog(text))


def sends_path():
    """The intent record file, under the state folder as it is at the call, not at import."""
    return Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "rook/herdr-sends.json"


# The intent record: one small JSON list. A send holds the lock beside it from its row to its outcome.
def records(path=None):
    try:
        data = json.loads(Path(sends_path() if path is None else path).read_text())
    except (OSError, ValueError):
        return []
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []


def write_records(rows, path=None):
    path = Path(sends_path() if path is None else path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    with os.fdopen(desk.open_file(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as out:
        desk.fchmod(out.fileno(), 0o600)
        json.dump(rows[-KEEP:], out, indent=1)
    temp.replace(path)


@contextlib.contextmanager
def sending(path=None, wait=True):
    """Hold the sends lock. The system frees it when its process ends, so a free lock proves that no send runs. Without
    wait, yield False at once when another process holds it, else True."""
    lock = Path(sends_path() if path is None else path).with_suffix(".lock")
    lock.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = desk.open_file(lock, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            desk.lock_file(fd, wait=wait)
        except BlockingIOError:
            yield False
            return
        yield True
    finally:
        os.close(fd)


def mark_watched(key, path=None):
    """A send's watch is saved, so Rook's start never makes a second one from its row."""
    with sending(path):
        rows = records(path)
        for row in rows:
            if row.get("key") == key:
                row["watched"] = True
        write_records(rows, path)


def last_send(machine, agent, path=None):
    """The newest intent record for an agent, or None."""
    return next((r for r in reversed(records(path)) if r.get("machine") == machine and r.get("agent") == agent), None)


def place(machine, info):
    """Where an agent stands, from its agent get, so a watch can tell its next finish from older ones: its pane and
    terminal, its kind and session, Herdr's state count, and for a Pi session file on this machine the id of its last
    entry, the anchor. A new Pi session has no file yet, and a file may hold only its header: the anchor is then None."""
    session = info.get("agent_session") if isinstance(info.get("agent_session"), dict) else None
    pi_file = (session.get("value") if machine is None and info.get("agent") == "pi" and session
               and session.get("kind") == "path" else None)
    anchor = None
    if pi_file:
        try:
            anchor = next((entry["id"] for entry in reversed(pi_entries(pi_file))), None)
        except FileNotFoundError:
            pass  # Pi writes a new session's file with its first reply.
        except OSError:
            pi_file = None  # No anchor: the screen read stands in.
    return {"pane": info.get("pane_id"), "terminal": info.get("terminal_id"), "kind": info.get("agent"),
            "seq": info.get("state_change_seq") or 0, "session": session, "pi_file": pi_file, "anchor": anchor}


def refusal(who, info):
    """Why an agent cannot take a prompt now, from its agent get, or None when it is idle or done."""
    state = info.get("agent_status") or "unknown"
    if state == "working":
        return f"{who} is working, so Rook did not send it. Try again when it is done."
    if state == "blocked":
        return (f"{who} is blocked at a question or approval, so Rook did not send it. "
                + settings.render(f"{OWNER_START} answers it in Herdr."))
    return None if state in READY else f"Herdr cannot tell what {who} is doing, so Rook did not send it."


def send(machine, agent, text, path=None):
    """Prompt an agent once. Return (outcome, words, row): sent, refused, failed or unknown, a sentence to say, and the
    send's record, written before the prompt went, with the agent's place then. row is None when no record was made.
    The sends lock is held from the first state read to the outcome, so a second send waits, then reads the state anew."""
    who = f"{agent}" + (f" on {machine}" if machine else "")
    with sending(path):
        try:
            info = call(machine, "agent", "get", agent)["agent"]
        except Failed as error:
            return "failed", f"Rook could not read {who}: {error}. Nothing was sent.", None
        if words := refusal(who, info):
            return "refused", words, None
        pane = info.get("pane_id") or agent  # Read and prompted by its pane: a name can move to another one.
        try:
            held = dialog(read_screen(machine, pane, 15))
        except Failed:
            held = None  # Herdr itself refuses an agent it knows is blocked.
        if held:  # Herdr may read a dialog as idle, and a prompt typed into it would answer it.
            return "refused", (f"{who} " + ("asks whether its folder is trusted" if held == "trust" else
                                            "waits at a dialog in its window") + ", so Rook did not send it. "
                               + settings.render(f"{OWNER_START} answers it in Herdr. Then Rook can send it again.")), None
        try:  # The count and the anchor from one moment, after the screen read: a turn that ran during it is old news.
            info = call(machine, "agent", "get", pane)["agent"]
        except Failed as error:
            return "failed", f"Rook could not read {who}: {error}. Nothing was sent.", None
        if words := refusal(who, info):
            return "refused", words, None
        # Of the text, only a hash, as Rook's record of T3 sends keeps: a hint for the watcher, never a gate. seq lets the
        # watcher tell later news from old. watched turns true once the send's watch is saved.
        row = {"key": os.urandom(8).hex(), "at": time.time(), "machine": machine, "agent": agent, **place(machine, info),
               "digest": hashlib.sha256(text.strip().encode()).hexdigest(), "outcome": "sending", "watched": False}
        rows = records(path)
        rows.append(row)
        write_records(rows, path)  # An intent that cannot be written stops the send here.
        # ponytail: the owner can start a turn between the get above and this prompt. Herdr itself refuses a blocked
        # agent; a prompt to an agent that just began working lands as its next input. That race is accepted.
        try:
            call(machine, "agent", "prompt", pane, text)
            outcome, result, words = "sent", None, f"Sent to {who}."
        except Failed as error:
            result = str(error)
            if error.code in NOT_SENT or error.code == "usage":
                outcome, words = "failed", f"Herdr refused the send to {who}: {error}. Nothing was sent."
            else:
                outcome, words = "unknown", (f"The send to {who} started, but its outcome is unknown: {error}. Check "
                                             "the agent in Herdr before anything is sent again. Rook will not resend it.")
        row.update(outcome=outcome, result=result, settled=time.time())
        rows = records(path)
        for kept in rows:
            if kept.get("key") == row["key"]:
                kept.update(outcome=outcome, result=result, settled=row["settled"])
        try:
            write_records(rows, path)
        except OSError:  # The row stays "sending". Rook reports it as unknown once no send runs, and never resends it.
            words += " Rook could not record the outcome."
    return outcome, words, row


# Herdr's official installer, from its README (github.com/herdrdev/herdr). It checks the binary's SHA-256 against
# Herdr's release manifest and puts it in $HERDR_INSTALL_DIR, by default ~/.local/bin, for this user only.
INSTALLER = "https://herdr.dev/install.sh"
INSTALL_SECONDS = 90  # The whole install, under the 120 s shell limit.


def install(dry=False, fetch=None):
    """Install Herdr with its official installer, then check that the binary runs and is on Rook's PATH. Return one
    line, or raise Failed. fetch returns the installer's text; checks pass a stand-in, so no check runs the real one."""
    import shutil
    import urllib.request
    found = shutil.which("herdr")
    if found:
        return f"Herdr is already installed at {found}."
    binary = Path(os.environ.get("HERDR_INSTALL_DIR") or Path.home() / ".local/bin") / "herdr"
    if dry:
        return (f"Dry run: nothing changed. A real install runs Herdr's official installer from {INSTALLER}, which "
                f"checks the download's checksum and puts herdr at {binary}.")
    try:
        script = (fetch or (lambda: urllib.request.urlopen(INSTALLER, timeout=20).read()))()
        done = subprocess.run(["sh", "-s"], input=script, capture_output=True, timeout=INSTALL_SECONDS)
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        raise Failed(f"Herdr's installer could not run: {error}")
    if done.returncode != 0:
        lines = re.sub(r"\x1b\[[0-9;]*m|✗", "", (done.stderr or done.stdout).decode(errors="replace")).split("\n")
        raise Failed("Herdr's installer stopped: " + (next((line.strip() for line in reversed(lines) if line.strip()), "")
                                                      or f"it exited with {done.returncode}"))
    try:
        version = subprocess.run([str(binary), "--version"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        version = None
    if not version or version.returncode != 0:
        raise Failed(f"Herdr's installer finished, but {binary} does not run")
    if shutil.which("herdr") != str(binary):
        raise Failed(f"Herdr is installed at {binary}, but {binary.parent} is not on Rook's PATH, so Rook cannot use it")
    return f"Installed {version.stdout.strip() or 'Herdr'} at {binary}."


def slug(text):
    return re.sub(r"[^a-z0-9_-]+", "-", text.lower()).strip("-_") or "agent"


def free_name(base, taken):
    """A Herdr agent name from base: [a-z][a-z0-9_-]{0,31}, not in taken."""
    base = slug(base)
    base = base if base[0].isalpha() else "a-" + base
    for n in range(1, 100):
        name = (base[:32] if n == 1 else f"{base[:28]}-{n}")
        if name not in taken:
            return name
    raise Failed("No free agent name.")


# Each agent's own effort flag, and the levels its CLI takes: claude --help, Codex's model_reasoning_effort, and agy --help.
EFFORTS = {"claude": (["--effort", "{}"], ("low", "medium", "high", "xhigh", "max")),
           "codex": (["-c", "model_reasoning_effort={}"], ("low", "medium", "high", "xhigh", "max", "ultra")),
           "agy": (["--effort", "{}"], ("low", "medium", "high", "xhigh", "max"))}


def start(machine, folder, kind, name=None, model=None, effort=None):
    """Start an agent of kind for folder without focus, so no pane the owner looks at is split: in a new tab of the
    workspace that already holds a pane in folder, else in a new workspace. model and effort go through the agent's
    own flags. Return the agent's info. On this machine a folder may be relative or start with ~. On a saved Herdr
    machine it is passed as given, and Herdr takes it only when it is absolute or starts with ~/."""
    if effort and effort not in EFFORTS.get(kind, ((), ()))[1]:
        levels = EFFORTS.get(kind, ((), ()))[1]
        raise Failed(f"{kind} takes the effort levels {', '.join(levels)}" if levels else
                     f"Rook cannot pass an effort to {kind}", "usage")
    if not machine:
        folder = os.path.abspath(os.path.expanduser(folder))
    home = next((p["workspace_id"] for p in call(machine, "pane", "list").get("panes") or ()
                 if folder in (p.get("cwd"), p.get("foreground_cwd")) and p.get("workspace_id")), None)
    made = (call(machine, "tab", "create", "--workspace", home, "--cwd", folder, "--label", kind, "--no-focus") if home
            else call(machine, "workspace", "create", "--cwd", folder, "--label", Path(folder).name or folder,
                      "--no-focus"))
    pane = made["root_pane"]
    taken = {a.get("name") for a in call(machine, "agent", "list").get("agents") or ()}
    name = name or free_name(f"{kind}-{Path(pane.get('cwd') or kind).name}", taken)
    extra = [*(["--model", model] if model else []),
             *([word.format(effort) for word in EFFORTS[kind][0]] if effort else [])]
    args = ("agent", "start", name, "--kind", kind, "--pane", pane["pane_id"],
            *(["--", *extra] if extra else []))
    shell_deadline = time.monotonic() + SHELL_START_SECONDS
    try:
        while True:
            try:
                return call(machine, *args, timeout=START_SECONDS)["agent"]
            except Failed as error:
                # Herdr rejected the launch before writing to the pane. Retry only that refusal on this new pane.
                remaining = shell_deadline - time.monotonic()
                if error.code != "agent_pane_busy" or remaining <= 0:
                    raise
                time.sleep(min(0.25, remaining))
    except Failed as error:
        if error.code != "agent_not_ready":  # A blocked start keeps its pane, so the owner can answer it in Herdr.
            try:
                call(machine, "pane", "close", pane["pane_id"])
            except Failed:
                pass
        error.name = name
        raise


def machines():
    """The labels of the enabled saved Herdr machines, or none when Herdr cannot list them."""
    try:
        saved = call(None, "machine", "list", "--json", timeout=5)
    except Failed:
        return []
    saved = saved.get("machines", []) if isinstance(saved, dict) else saved
    return [m.get("label") or m.get("id") for m in saved or () if isinstance(m, dict) and m.get("enabled", True)
            and (m.get("label") or m.get("id"))]


# Pi's sessions: append-only JSONL files, one folder per working folder. Read only.
def pi_text(content):
    """The plain text of a Pi message's content: its text parts, without thinking or tool calls."""
    if isinstance(content, str):
        return content
    return "\n".join(part.get("text") or "" for part in content or () if isinstance(part, dict)
                     and part.get("type") == "text").strip()


_PI_CACHE_LOCK = threading.Lock()
_PI_ENTRIES_CACHE = {}  # path_str -> {dev, ino, mtime_ns, size, offset, entries}
_PI_SESSION_CACHE = {}  # path_str -> {dev, ino, mtime_ns, size, offset, sid, name, cwd, messages}
_PI_CACHE_MAX = 32


def _read_new_jsonl_lines(path, offset):
    """Read complete lines starting at byte `offset`, returning (parsed_dicts, new_offset).
    An incomplete trailing line (no newline yet) leaves `new_offset` before it so the next tick retries cleanly."""
    parsed = []
    with open(path, "rb") as fh:
        if offset:
            fh.seek(offset)
        pos = offset
        while True:
            raw = fh.readline()
            if not raw:
                break
            if not raw.endswith(b"\n"):
                # Pi may still be writing this line; parse if already valid JSON, else leave offset before it.
                try:
                    entry = json.loads(raw.decode("utf-8", errors="replace"))
                except ValueError:
                    break
                parsed.append(entry)
                pos += len(raw)
                continue
            pos += len(raw)
            try:
                entry = json.loads(raw.decode("utf-8", errors="replace"))
            except ValueError:
                continue
            parsed.append(entry)
    return parsed, pos


def pi_entries(path):
    """The entries of a Pi session file's tree, in file order. The header's id names the session, not an entry. A line
    Pi is still writing is skipped. Uses incremental (inode, mtime, size, offset) tailing to avoid re-reading large files."""
    key = str(path)
    st = os.stat(path)
    with _PI_CACHE_LOCK:
        cached = _PI_ENTRIES_CACHE.get(key)
        if cached and cached["dev"] == st.st_dev and cached["ino"] == st.st_ino:
            if cached["mtime_ns"] == st.st_mtime_ns and cached["size"] == st.st_size:
                return list(cached["entries"])
            if st.st_size >= cached["offset"]:
                start_offset = cached["offset"]
                entries = list(cached["entries"])
            else:
                start_offset = 0
                entries = []
        else:
            start_offset = 0
            entries = []

    new_rows, new_offset = _read_new_jsonl_lines(path, start_offset)
    for entry in new_rows:
        if isinstance(entry, dict) and entry.get("id") and entry.get("type") != "session":
            entries.append(entry)

    with _PI_CACHE_LOCK:
        _PI_ENTRIES_CACHE[key] = {
            "dev": st.st_dev,
            "ino": st.st_ino,
            "mtime_ns": st.st_mtime_ns,
            "size": st.st_size,
            "offset": new_offset,
            "entries": entries,
        }
        if len(_PI_ENTRIES_CACHE) > _PI_CACHE_MAX:
            _PI_ENTRIES_CACHE.pop(next(iter(_PI_ENTRIES_CACHE)))
    return list(entries)


def pi_turn(path, anchor, digest):
    """What a Pi session file holds after anchor, the id of its last entry before Rook's send, or None for a session
    that had none. Return (facts, messages, last): facts say what keeps the picture from being clean, and are empty when
    one message of Rook's got one reply; messages are (role, text, message) of the user and assistant messages after the
    anchor, on the branch Pi is on; last is the file's last entry id. Raise OSError when the file cannot be read.

    The entries form a tree: each names its parent. Pi appends to the file and never rewrites it, and its last entry is
    the branch Pi is on. A /tree jump appends the new branch after the anchor, with parents from before it."""
    entries = pi_entries(path)
    by_id = {entry["id"]: entry for entry in entries}
    if anchor is not None and anchor not in by_id:
        return ["Rook's place in Pi's session file is missing from it"], [], entries[-1]["id"] if entries else None
    branch, at, seen = [], entries[-1] if entries else None, set()
    while at and at["id"] != anchor and at["id"] not in seen:
        seen.add(at["id"])
        branch.append(at)
        at = by_id.get(at.get("parentId"))
    facts = []
    if anchor is not None and at is None:
        facts.append("Pi's session moved to another branch, such as with /tree, after Rook's place in it, so these are "
                     "all messages written after that place, on any branch")
        branch = entries[[entry["id"] for entry in entries].index(anchor) + 1:]
    else:
        branch.reverse()
    messages = [(message["role"], pi_text(message.get("content")), message) for entry in branch
                if entry.get("type") == "message" and isinstance(message := entry.get("message"), dict)
                and message.get("role") in ("user", "assistant")]
    users = [text for role, text, _ in messages if role == "user"]
    if not users:
        facts.append("no message of Rook's reached Pi's session file")
    elif len(users) > 1:
        facts.append(f"{len(users)} user messages came after Rook's place, so another one came in that pane too")
    elif hashlib.sha256(users[0].strip().encode()).hexdigest() != digest:
        facts.append("the message Pi got is not word for word the one Rook sent")
    if messages and messages[-1][0] != "assistant":
        facts.append("no reply from Pi follows the last message")
    return facts, messages, entries[-1]["id"] if entries else None


def pi_session(path):
    """(id, name, cwd, messages) of one Pi session file. messages are (role, text) of user and assistant turns.
    Uses incremental (inode, mtime, size, offset) tailing to avoid re-reading multi-MB session logs on every poll."""
    key = str(path)
    st = os.stat(path)
    with _PI_CACHE_LOCK:
        cached = _PI_SESSION_CACHE.get(key)
        if cached and cached["dev"] == st.st_dev and cached["ino"] == st.st_ino:
            if cached["mtime_ns"] == st.st_mtime_ns and cached["size"] == st.st_size:
                return (cached["sid"] or Path(path).stem.rpartition("_")[2],
                        cached["name"], cached["cwd"], list(cached["messages"]))
            if st.st_size >= cached["offset"]:
                start_offset = cached["offset"]
                sid, name, cwd = cached["sid"], cached["name"], cached["cwd"]
                messages = list(cached["messages"])
            else:
                start_offset, sid, name, cwd, messages = 0, None, None, None, []
        else:
            start_offset, sid, name, cwd, messages = 0, None, None, None, []

    new_rows, new_offset = _read_new_jsonl_lines(path, start_offset)
    for entry in new_rows:
        kind = entry.get("type") if isinstance(entry, dict) else None
        if kind == "session":
            sid, cwd = entry.get("id"), entry.get("cwd")
        elif kind == "session_info" and entry.get("name"):
            name = entry["name"]
        elif kind == "message" and isinstance(entry.get("message"), dict):
            message = entry["message"]
            if message.get("role") in ("user", "assistant") and (text := pi_text(message.get("content"))):
                messages.append((message["role"], text))

    with _PI_CACHE_LOCK:
        _PI_SESSION_CACHE[key] = {
            "dev": st.st_dev,
            "ino": st.st_ino,
            "mtime_ns": st.st_mtime_ns,
            "size": st.st_size,
            "offset": new_offset,
            "sid": sid,
            "name": name,
            "cwd": cwd,
            "messages": messages,
        }
        if len(_PI_SESSION_CACHE) > _PI_CACHE_MAX:
            _PI_SESSION_CACHE.pop(next(iter(_PI_SESSION_CACHE)))
    return sid or Path(path).stem.rpartition("_")[2], name, cwd, list(messages)


def pi_files(root=PI_SESSIONS):
    """Pi's session files, newest first. A file deleted during the scan is left out."""
    found = []
    try:
        for path in [*Path(root).glob("*.jsonl"), *Path(root).glob("*/*.jsonl")]:
            try:
                found.append((path.stat().st_mtime, path))
            except OSError:
                pass
    except OSError:
        return []
    return [path for _, path in sorted(found, reverse=True)]
