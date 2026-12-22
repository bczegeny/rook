"""Rook's session for clients that attach over HTTP, such as the owner's phone: the real session behind desktop/server.py.

It reads the record (desktop/journal.py) for what is durable, and the companion's memory for what is only live: Rook's
state, a waiting card, dark, and a waiting restart. A command from a device is admitted in the record before it runs,
so a retry with the same id never runs it twice, and a dropped connection leaves the work running.

A paired device has the same access as the desk: Rook is one system. Nothing here assumes the session lives on this
desktop. A request's client is the device that sent it, and what needs the desk (a screenshot, speech, the overlay)
stays behind the companion's own calls.
"""

import asyncio
from collections import OrderedDict, deque
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import time
from uuid import uuid4

import ble_proximity
import desk
import journal
import local_tls
import mailbox
import relay
import server
import speech
import surface
import webpush
import work
OWNER = relay.settings.OWNER_TOKEN  # The owner's name, filled in when the text leaves Rook.
OWNER_START = relay.settings.OWNER_START_TOKEN  # The same, as the first word of a sentence.


def pn(phrase, they=None):
    """The owner token for a phrase written with he, such as \"his\" or \"he asks\". A phrase with a verb
    gives its they form too."""
    return relay.settings.token(phrase, they)



PORT = 47326  # The phone server's port on loopback. tailscale serve forwards the tailnet HTTPS name to it.
SERVE_PORT = 8447  # The HTTPS port tailscale serve gives the phone, so the server accepts that Host too.
# Opt in: the phone server also listens on this home LAN IPv4 address (or 0.0.0.0 for every one), in plain HTTP, for a
# device with no tailnet. ROOK_PHONE_PORT gives it a port of its own; else it is PORT.
LAN_ENV, LAN_PORT_ENV = "ROOK_PHONE_LISTEN", "ROOK_PHONE_PORT"
TLS_ENV, TLS_PORT_ENV = "ROOK_PHONE_TLS", "ROOK_PHONE_TLS_PORT"
BLE_PROXIMITY_ENV = "ROOK_BLE_PROXIMITY"
DESKTOP_ROUTE_IDLE_SECONDS = 120  # Route proactive Web Push updates after 2 min of desktop inactivity (or screen lock).
BLE_AWAY_MIN_IDLE_SECONDS = 10.0  # Instant walk-away routing when BLE beacon is away and HID is idle >= 10 s.
PHONE_SESSION_TTL_SECONDS = 900.0  # Keep active phone-session routing for 15 min unless owner returns to the laptop.
AT_DESK_RETURN_IDLE_SECONDS = 15.0  # Fresh Mac HID input after a phone turn (within 15s) snaps routing back to desktop.
TAILSCALE_SECONDS = 3  # How long one read of the tailnet name may wait for tailscale status.
NAME_RETRY_SECONDS = 60  # A request with an unknown Host reads the tailnet name again, at most this often.
ADMIT_SECONDS = 5  # A command whose admission write takes longer is refused with a 5xx, and the app retries it.
LIST_POLL_SECONDS = 5  # While a client is attached, the work list and the mailbox are checked this often for changes.
PHONE_LABEL = f"Images: none. {OWNER_START} typed this on {pn('his')} phone."
PHONE_SPOKEN_LABEL = f"Images: none. {OWNER_START} said this to {pn('his')} phone."
NO_IMAGES = "Images: none."
# A request from a device with a surface carries that device's focused window, as a request at the desk carries the
# desk's, and then one of these, followed by the device's name, which say where it came from.
DEVICE_LABEL = f"{OWNER_START} typed this on {pn('his')}"
DEVICE_SPOKEN_LABEL = f"{OWNER_START} said this to {pn('his')}"
PROTOCOL = 4  # The snapshot's protocol version: 4 adds images (POST /image) and surfaces (docs/thin-clients.md).
# Images live in memory only, so these bound the memory a paired device can make Rook hold, never a request's count.
# An image no request claimed within this time is dropped: a request that never comes cannot keep it forever. A
# retry of the same image starts the time again, and a request that names more images than Rook holds is refused, so
# the device sends them again (ImageAttach model).
IMAGE_SECONDS = 600
DEVICE_IMAGE_BYTES = 16 * 1024 * 1024  # One device's images that wait for their requests, or for their turn.
IMAGE_BYTES = 32 * 1024 * 1024  # Every device's images together.
IMAGES_MISSING = "images"  # A request's refusal when Rook holds fewer of its images than it names: send them again.
SURFACE_LOOK = frozenset({"window", "capture"})  # What a surface needs to give a request its focused window.
TEXT_LIMIT = 20000
AUDIO_EXTENSIONS = {"audio/webm": ".webm", "audio/ogg": ".ogg", "audio/mp4": ".m4a"}
SPEECH_MAX_CLIPS = 32  # Cap on rendered audio pieces kept in memory across devices.
SPEECH_MAX_BYTES = 16 * 1024 * 1024  # Cap on total rendered audio bytes kept in memory.
SPEECH_TTL_SECONDS = 300  # Rendered pieces expire after five minutes.
DRAFT_SECONDS = 0.25  # A client gets the answer so far at most four times a second.
ACTIVITY_LINES = 8  # The running turn's latest activity lines that a snapshot carries.
DETAIL_CHARACTERS = 80  # A shell command's detail is its first 80 characters, on one line.

# What Rook starts doing in a turn, as clients show it: each key's kind, from the protocol's table, and one plain
# sentence in Rook's voice. The kind also names the app's icon. Correct the words here, in one place.
ACTIVITY = {
    "thinking": ("thinking", "Thinking it over."),
    "speaking": ("speaking", "Saying the answer at the desk."),
    "card": ("waiting", f"Waiting for {OWNER} to answer a card."),
    "held": ("waiting", "Waiting for a command that runs in the background."),
    "wait thread": ("waiting", "Waiting for a thread to finish."),
    "read file": ("reading", "Reading a file."),
    "read thread": ("reading", "Reading a thread."),
    "read web": ("reading", "Reading a web page."),
    "read mailbox": ("reading", "Checking the mailbox."),
    "read skill": ("reading", "Reading a skill."),
    "search files": ("searching", "Searching the files."),
    "search web": ("searching", "Searching the web."),
    "search threads": ("searching", "Looking through the threads."),
    "run": ("running", "Running a command."),
    "edit file": ("editing", "Editing a file."),
    "edit work": ("editing", "Updating the work list."),
    "brief": ("editing", "Writing a brief for a build thread."),
    "steps": ("tool", "Keeping track of the steps."),
    "send": ("sending", "Sending a message to a thread."),
    "send build": ("sending", "Sending this to the {who} build thread."),
    "answer": ("sending", f"Sending {OWNER}'s answer to a thread."),
    "launch": ("launching", "Starting a new thread."),
    "show": ("showing", "Showing it on the desk."),
    "draw": ("drawing", "Drawing a diagram on the desk."),
    "clear": ("drawing", "Clearing the diagram from the desk."),
    "timer": ("timing", "Setting a timer."),
    "game": ("game", "Checking the game."),
    "t3": ("tool", "Using T3 Code."),
    "tool": ("tool", "Using a tool."),
}
FILE_TOOLS = {"Read": "read file", "NotebookRead": "read file", "Edit": "edit file", "MultiEdit": "edit file",
              "Write": "edit file", "NotebookEdit": "edit file"}
BUILT_INS = {"Grep": "search files", "Glob": "search files", "LS": "search files", "WebSearch": "search web",
             "WebFetch": "read web", "Skill": "read skill", "TodoWrite": "steps"}
def _build_names():
    return {thread: who.capitalize() for who, thread in relay.active_build_threads().items()}  # Said by name, never by id.
QUIET_TOOLS = ("ToolSearch", "AskUserQuestion")  # Loading tools says nothing, and a question shows as its card.
RELAY_KEYS = (("relay.py timer", "timer"), ("relay.py mailbox", "read mailbox"), ("relay.py work", "edit work"),
              ("relay.py handoff", "brief"), ("relay.py show", "show"), ("t3 thread send", "send"),
              ("t3 thread start", "launch"))


def tool_activity(name, args, title_of):
    """What a tool call starts, as (activity key, detail) or None to say nothing. detail is only a thread's title, a
    file's name, or a shell command's first 80 characters: nothing else of a tool's input. title_of(thread) gives a
    thread's title, or None; a build thread's key carries its name instead."""
    args = args if isinstance(args, dict) else {}
    if name in QUIET_TOOLS:
        return None
    if name in FILE_TOOLS:
        path = args.get("file_path") or args.get("notebook_path")
        return FILE_TOOLS[name], os.path.basename(path) if isinstance(path, str) and path else None
    if name in BUILT_INS:
        return BUILT_INS[name], None
    if name == "Bash":
        command = args.get("command")
        if not isinstance(command, str):  # Under Antigravity the input may come late: say only what is known.
            return "run", None
        key = next((key for marker, key in RELAY_KEYS if marker in command), "run")
        return key, " ".join(command.split())[:DETAIL_CHARACTERS] or None
    if name.startswith("mcp__"):
        server_name, tool = name.split("__")[1], name.split("__")[-1]
        thread = args.get("threadId") if isinstance(args.get("threadId"), str) else None
        if server_name == "render":
            return ("clear" if tool == "clear_scene" else "draw"), None
        if server_name == "wow":
            return "game", None
        if server_name != "t3":
            return "tool", None
        if tool == "t3_thread_launch":
            title = args.get("title")
            return "launch", title[:DETAIL_CHARACTERS] if isinstance(title, str) and title.strip() else None
        if tool == "t3_pending_request":
            return ("answer" if args.get("action") == "respond" else "read thread"), thread and title_of(thread)
        key = {"t3_thread_send": "send", "t3_thread_read": "read thread", "t3_thread_wait": "wait thread",
               "t3_thread_list": "search threads", "t3_thread_search": "search threads"}.get(tool, "t3")
        return key, thread and title_of(thread)
    return "tool", None


def devices_path():
    """The paired devices' file, beside the record's."""
    return journal.MAILBOX.with_name("devices.db")


def tailnet_name():
    """This machine's Tailscale HTTPS name, or None without Tailscale. Runs in a worker: it may wait."""
    try:
        done = subprocess.run([desk.tailscale_exe(), "status", "--json"], capture_output=True, text=True,
                              timeout=TAILSCALE_SECONDS, stdin=subprocess.DEVNULL)
        name = json.loads(done.stdout)["Self"]["DNSName"].rstrip(".") if done.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError, AttributeError):
        return None
    return name or None


def card_question(request):
    """What a waiting card asks, in words a phone can show: its questions, or the tool's input as the desk shows it."""
    data = request.get("input") or {}
    if request.get("tool_name") == "AskUserQuestion" and isinstance(data, dict):
        return "\n".join(q["question"] for q in data.get("questions") or [] if isinstance(q, dict)
                         and isinstance(q.get("question"), str))
    return json.dumps(request.get("input"), indent=2)


_WORK_UNREADABLE_LOGGED = None


def read_work():
    """The open work list for a client, led by project. A person reads no work number in it."""
    global _WORK_UNREADABLE_LOGGED
    try:
        entries = [e for e in work.load()["entries"] if work.is_open(e)]
        _WORK_UNREADABLE_LOGGED = None
    except work.Unreadable as error:
        msg = str(error)
        if _WORK_UNREADABLE_LOGGED != msg:
            _WORK_UNREADABLE_LOGGED = msg
            print(f"rook: {msg}", file=sys.stderr)
        return []
    entries.sort(key=lambda e: (e.get("project") or "", -(e.get("changed") or 0)))
    return [{"id": e["id"], "project": e.get("project"),
             "wish": work.display_title(e) or (None if work.is_boilerplate(e.get("wish")) else e.get("wish")),
             "state": e.get("state"), "news": e.get("news"), "try": e.get("try")} for e in entries]


def read_mailbox():
    items = mailbox.items(("open",))
    return {"open": len(items), "items": [{"id": i["id"], "kind": i["kind"], "summary": i["summary"],
                                           "detail": i["detail"]} for i in items]}  # Data: Rook rendered its own words.


def list_marks(file):
    """What tells that the work list or the mailbox changed, cheap enough to check every few seconds."""
    try:
        work_mark = os.stat(work.worklist()).st_mtime_ns
    except OSError:
        work_mark = None
    conn = journal.reader(file)
    try:
        mail_mark = tuple(conn.execute("SELECT count(*), max(updated) FROM items").fetchone())
    except Exception:
        mail_mark = None
    finally:
        conn.close()
    return {"work": work_mark, "mailbox": mail_mark}


def write_audio_file(directory, turn, suffix, body):
    """Write an uploaded phone recording to a private 0600 temp file in directory and return its path."""
    folder = Path(directory)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder.chmod(0o700)
    path = folder / f"{turn}-{secrets.token_hex(6)}{suffix}"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(body)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


class SpeechStore:
    """Bounded in-memory store for rendered phone speech clips, scoped by device and turn, with TTL."""

    def __init__(self, max_clips=SPEECH_MAX_CLIPS, max_bytes=SPEECH_MAX_BYTES, ttl_seconds=SPEECH_TTL_SECONDS):
        self.max_clips = max_clips
        self.max_bytes = max_bytes
        self.ttl_seconds = ttl_seconds
        self._items = OrderedDict()  # speech_id -> (device_id, turn, content_type, data, created_mono)
        self._bytes = 0
        self._lock = threading.Lock()

    def _prune(self, now):
        cutoff = now - self.ttl_seconds
        expired = [sid for sid, entry in self._items.items() if entry[4] < cutoff]
        for sid in expired:
            entry = self._items.pop(sid)
            self._bytes -= len(entry[3])
        while self._items and (len(self._items) > self.max_clips or self._bytes > self.max_bytes):
            _, entry = self._items.popitem(last=False)
            self._bytes -= len(entry[3])

    def put(self, device_id, turn, content_type, data, now=None):
        """Store one rendered clip and return its opaque id, or None if it exceeds max_bytes."""
        if not isinstance(data, bytes) or len(data) > self.max_bytes:
            return None
        stamp = time.monotonic() if now is None else now
        speech_id = secrets.token_urlsafe(18)
        with self._lock:
            self._prune(stamp)
            self._items[speech_id] = (device_id, turn, content_type, data, stamp)
            self._bytes += len(data)
            self._prune(stamp)
        return speech_id

    def get(self, device_id, speech_id, now=None):
        """Return (content_type, bytes) for this device and id, or None when absent, expired, or another device's."""
        stamp = time.monotonic() if now is None else now
        with self._lock:
            self._prune(stamp)
            entry = self._items.get(speech_id)
            if entry is None or entry[0] != device_id:
                return None
            return (entry[2], entry[3])

    def drop_turn(self, turn):
        """Drop every stored clip belonging to turn."""
        with self._lock:
            gone = [sid for sid, entry in self._items.items() if entry[1] == turn]
            for sid in gone:
                entry = self._items.pop(sid)
                self._bytes -= len(entry[3])
            return len(gone)

    def has_turn(self, turn, now=None):
        stamp = time.monotonic() if now is None else now
        with self._lock:
            self._prune(stamp)
            return any(entry[1] == turn for entry in self._items.values())

    def clear(self):
        with self._lock:
            self._items.clear()
            self._bytes = 0

    def stats(self, now=None):
        stamp = time.monotonic() if now is None else now
        with self._lock:
            self._prune(stamp)
            return len(self._items), self._bytes


def lan_listen():
    """The LAN listener's Server options from LAN_ENV and LAN_PORT_ENV, or {} when it is off or a value is wrong. A
    wrong value turns off the LAN listener only, with one line, and never the loopback and tailnet path."""
    address, port = os.environ.get(LAN_ENV, "").strip(), os.environ.get(LAN_PORT_ENV, "").strip()
    if not address:
        return {}
    try:
        # IPv4 only: on a dual-stack "::" a loopback proxy's connection arrives from an IPv4-mapped address, which
        # would read as a LAN connection.
        address = str(ipaddress.IPv4Address(address))
        number = int(port) if port else None
        if number is not None and not 0 < number < 65536:
            raise ValueError(port)
    except ValueError:
        print(f"rook: {LAN_ENV} takes an IPv4 address and {LAN_PORT_ENV} a port from 1 to 65535. The phone server "
              "listens on loopback only.", file=sys.stderr)
        return {}
    return {"lan": address, "lan_port": number}


class PhoneSession:
    """The session interface of server.py, over the companion. Stored events come from the record after their
    commit; live events come from the companion's loop. Subscribers are the server's stream pushes: they return at
    once and are safe from any thread."""

    def __init__(self, companion):
        self.c = companion
        self.subscribers = []
        self.lock = threading.Lock()
        self.running = set()  # (device, command id) of asks dispatched in this run.
        self.tasks = set()
        self.server = None
        self.local_ready = asyncio.Event()
        self.lists_task = None
        self.marks = None  # The lists' marks as a client last read them, the watcher's baseline.
        self.lines = deque(maxlen=ACTIVITY_LINES)  # The running turn's activity, while a client is attached.
        self.draft_at = 0.0  # When the last draft went out, on the monotonic clock.
        self.draft_timer = None  # A draft that waits for the end of its window.
        self.drafted = (None, None)  # The turn and text of the last draft sent.
        self.speech_store = SpeechStore()  # Rendered phone audio clips, bounded in count, bytes, and age.
        self.voice_turns = {}  # turn: device_id for phone turns whose answers should be rendered as speech.
        self.speech_workers = {}  # turn: (device_id, asyncio.Queue, asyncio.Task) for ordered rendering.
        self.named_at = None  # When the tailnet name was last read, on the monotonic clock.
        self.local_presence_token = secrets.token_urlsafe(24) if desk.IS_MAC or desk.IS_WINDOWS else None
        self.images = {}  # (device_id, command id): the images sent for that request, until it claims them.
        self.pinned = set()  # (device_id, command id) of admitted requests: their images wait for the turn, unpruned.
        self.recount = {}  # (device_id, command id): when expect_images cleared its images, so each upload counts.
        self.registered = None  # device_id: server.SurfaceRow, read from the device store on first use.
        self.revoked = set()  # Devices revoked in this run: no surface of theirs is kept again, whatever finishes late.
        self.vapid = webpush.VapidStore()
        self.push_subs = webpush.SubscriptionStore()
        self.latest_turn_info = {"turn": None, "preview": "", "speech_id": None}
        self._turn_speech = {}  # turn_id: speech_id
        self._turn_text = {}  # turn_id: spoken text for lazy re-render after SpeechStore TTL expires.
        self._turn_origin = {}  # turn_id: {"client": ..., "source": ...} for smart push gating.
        self._phone_session_at = None  # Monotonic time of last phone-origin turn; cleared when owner returns to laptop.
        self._event_routes = {}  # seq: "phone" | "desktop" remembered for SSE reconnect replay.
        self._desktop_spoken_turns = deque(maxlen=64)  # Turns already spoken on Mac speakers: never replay on phone.
        self.proximity = ble_proximity.ProximityTracker()
        self.ble_scanner = None

    # Events.
    def publish(self, event):
        with self.lock:
            subscribers = list(self.subscribers)
        for push in subscribers:
            push(event)

    def stored(self, seq, kind, data):
        """The record's hook: an event committed, on the record's worker, in commit order."""
        route = None
        push_always = os.environ.get("ROOK_PUSH_ALWAYS", "").strip() == "1"
        if isinstance(data, dict):
            turn = data.get("turn")
            if data.get("source") == "realtime_audit":
                self._turn_origin[turn] = {"source": "realtime_audit"}
            if self._turn_origin.get(turn, {}).get("source") == "realtime_audit":
                return
            if kind == "speech" and turn and data.get("id"):
                self._turn_speech[turn] = data["id"]
                if self.latest_turn_info.get("turn") == turn:
                    self.latest_turn_info["speech_id"] = data["id"]
            elif kind == "request" and data.get("state") == "accepted" and turn:
                client_name = str(data.get("client") or "")
                source_name = str(data.get("source") or "")
                self._turn_origin[turn] = {
                    "client": client_name,
                    "source": source_name,
                }
                if len(self._turn_origin) > 64:
                    self._turn_origin.pop(next(iter(self._turn_origin)))
                if client_name and client_name != "desktop":
                    self._phone_session_at = time.monotonic()
                elif client_name == "desktop" and source_name in ("spoken", "typed"):
                    self._phone_session_at = None
            elif kind == "request" and data.get("state") == "answered" and turn:
                route = self._event_route(turn, "request")
                raw_answer = (data.get("answer") or data.get("spoken") or data.get("text") or "").strip()
                if raw_answer and raw_answer.upper() != "PASS":
                    spoken = raw_answer.split("\n\n", 1)[0].strip() or raw_answer
                    self._turn_text[turn] = spoken
                    if len(self._turn_text) > 32:
                        self._turn_text.pop(next(iter(self._turn_text)))
                    if route == "phone" or push_always:
                        self.latest_turn_info = {
                            "turn": turn,
                            "preview": spoken[:240],
                            "speech_id": self._turn_speech.get(turn),
                        }
                    self._maybe_send_web_push(turn=turn, kind="request")
            elif kind in ("answer", "reply", "done") and turn:
                route = self._event_route(turn, kind)
                text = (data.get("spoken") or data.get("answer") or data.get("text") or "").strip()
                if text and text.upper() != "PASS":
                    spoken = text.split("\n\n", 1)[0].strip() or text
                    self._turn_text[turn] = spoken
                    if len(self._turn_text) > 32:
                        self._turn_text.pop(next(iter(self._turn_text)))
                    if route == "phone" or push_always:
                        self.latest_turn_info = {
                            "turn": turn,
                            "preview": spoken[:240],
                            "speech_id": self._turn_speech.get(turn),
                        }
                    self._maybe_send_web_push(turn=turn, kind=kind)
            elif kind == "notice":
                route = self._event_route(turn, "notice")
                text = (data.get("text") or data.get("summary") or "").strip()
                if text:
                    if turn:
                        self._turn_text[turn] = text
                        if len(self._turn_text) > 32:
                            self._turn_text.pop(next(iter(self._turn_text)))
                    if route == "phone" or push_always:
                        self.latest_turn_info = {
                            "turn": turn or self.latest_turn_info.get("turn"),
                            "preview": text[:240],
                            "speech_id": self._turn_speech.get(turn) if turn else None,
                        }
                    self._maybe_send_web_push(turn=turn, kind="notice")
        out_data = self._annotate_route(kind, data, replay=False, seq=seq, route=route)
        if self.subscribers:
            self.publish(server.Event(kind, out_data, seq))

    def _annotate_route(self, kind, data, *, replay=False, seq=None, route=None):
        if isinstance(data, dict) and (
            (kind == "request" and data.get("state") in ("answered", "closed")) or kind == "notice"
        ):
            if route is None and seq is not None and seq in self._event_routes:
                route = self._event_routes[seq]
            if route is None:
                route = self._event_route(data.get("turn"), kind, replay=replay)
            if not replay and seq is not None:
                self._event_routes[seq] = route
                if len(self._event_routes) > 256:
                    self._event_routes.pop(next(iter(self._event_routes)))
            return {**data, "route": route}
        return data

    def mark_spoken_on_desktop(self, turn_id):
        """Record that desktop speakers already spoke this turn so phone clients never take over or echo it."""
        if turn_id and turn_id not in self._desktop_spoken_turns:
            self._desktop_spoken_turns.append(turn_id)

    def _event_route(self, turn, kind="request", *, replay=False):
        """Return 'phone' when thin clients should auto-play/notify for this event, else 'desktop'."""
        if turn and turn in self._desktop_spoken_turns:
            return "desktop"
        origin = self._turn_origin.get(turn) if turn else None
        if origin:
            client = origin.get("client") or ""
            source = origin.get("source") or ""
            # Turns spoken/typed at the desktop already played on desktop speakers: never echo on phone.
            if client == "desktop" and source in ("spoken", "typed"):
                return "desktop"
            # Turns originated from a paired phone/watch always route back to the phone.
            if client and client != "desktop":
                return "phone"
        elif replay and kind != "notice":
            # On SSE reconnect replay, unknown historical request turns fail closed to 'desktop' so reconnecting
            # never replays old desk turns onto phone speakers.
            return "desktop"
        # Proactive watcher / timer / notice turns route to phone only when desktop is away (BLE/lock/idle).
        return "phone" if self._desktop_away() else "desktop"

    def _desktop_idle_seconds(self):
        """Return seconds since desktop input, preferring OS-wide HID idle time when available."""
        candidates = []
        platform = getattr(desk, "PLATFORM", None)
        hid_fn = getattr(platform, "seconds_since_key", None)
        if callable(hid_fn):
            try:
                hid = hid_fn()
                if isinstance(hid, (int, float)) and hid >= 0:
                    candidates.append(float(hid))
            except Exception:
                pass
        last_key = getattr(self.c, "last_key", None)
        if isinstance(last_key, (int, float)) and last_key > 0:
            candidates.append(max(0.0, time.monotonic() - last_key))
        return min(candidates) if candidates else float(DESKTOP_ROUTE_IDLE_SECONDS)

    def _has_recent_phone_session(self):
        """True when a phone-origin turn happened within PHONE_SESSION_TTL_SECONDS and owner has not returned to laptop."""
        if self._phone_session_at is None:
            return False
        since_phone = max(0.0, time.monotonic() - self._phone_session_at)
        if since_phone > PHONE_SESSION_TTL_SECONDS:
            self._phone_session_at = None
            return False
        idle = self._desktop_idle_seconds()
        # Fresh input on the laptop *after* the phone turn (within AT_DESK_RETURN_IDLE_SECONDS) means the owner
        # sat back down at the desk -> clear phone-session routing immediately.
        if idle < since_phone and idle < AT_DESK_RETURN_IDLE_SECONDS:
            self._phone_session_at = None
            return False
        return True

    def _phone_session_active(self):
        """True when the owner's last turn came from a paired phone and they have not actively returned to the laptop."""
        if not self._has_recent_phone_session() or not self.can_deliver_away():
            return False
        return self._desktop_idle_seconds() >= BLE_AWAY_MIN_IDLE_SECONDS

    def _desktop_away(self):
        """True when the desktop screen is locked, an active phone session is underway, BLE proximity is away with >=10s idle, or HID idle exceeds threshold."""
        platform = getattr(desk, "PLATFORM", None)
        lock_fn = getattr(platform, "screen_locked", None)
        if callable(lock_fn):
            try:
                if lock_fn() is True:
                    return True
            except Exception:
                pass
        if self._phone_session_active():
            return True
        idle = self._desktop_idle_seconds()
        if self.proximity.is_away() and idle >= BLE_AWAY_MIN_IDLE_SECONDS:
            return True
        return idle >= DESKTOP_ROUTE_IDLE_SECONDS

    def _device_connected(self, device_id):
        srv = self.server
        if not srv or not device_id:
            return False
        streams = getattr(srv, "_streams_by_device", None)
        if not isinstance(streams, dict):
            return False
        return any(not getattr(s, "closed", False) for s in streams.get(device_id, ()))

    def has_connected_client(self):
        """True when any paired non-local device (e.g. RookiOS) has an open, non-closed SSE stream."""
        srv = self.server
        if not srv:
            return False
        streams = getattr(srv, "_streams_by_device", None)
        if not isinstance(streams, dict):
            return False
        for device_id, bucket in streams.items():
            if not device_id or device_id == "local-presence":
                continue
            if any(not getattr(s, "closed", False) for s in bucket):
                return True
        return False

    def has_push_subscription(self):
        """True when at least one paired mobile client has an active Web Push subscription."""
        subs = getattr(self, "push_subs", None)
        if not subs:
            return False
        try:
            return bool(subs.list())
        except Exception:
            return False

    def can_deliver_away(self):
        """True when proactive updates can reach a paired mobile client via open SSE, Web Push, or an active phone session."""
        return bool(
            self.has_connected_client()
            or self.has_push_subscription()
            or self._has_recent_phone_session()
        )

    def is_away_routed(self):
        """True when proactive speech should route to a paired mobile client and stay quiet on desktop speakers."""
        if not self.can_deliver_away():
            return False
        platform = getattr(desk, "PLATFORM", None)
        lock_fn = getattr(platform, "screen_locked", None)
        if callable(lock_fn):
            try:
                if lock_fn() is True:
                    return True
            except Exception:
                pass
        if self._phone_session_active():
            return True
        return bool(self.proximity.is_away() and self._desktop_idle_seconds() >= BLE_AWAY_MIN_IDLE_SECONDS)

    def _should_send_web_push(self, turn=None, kind="request"):
        if not self.push_subs.list():
            return False
        if os.environ.get("ROOK_PUSH_ALWAYS", "").strip() == "1":
            return True
        if turn and turn in self._desktop_spoken_turns:
            return False
        # When a paired client (e.g. RookiOS) already holds an active SSE stream, it handles its own native
        # notification and audio playback — suppress duplicate PWA Web Push notifications.
        if self.has_connected_client():
            return False
        origin = self._turn_origin.get(turn) if turn else None
        if origin:
            client = origin.get("client") or ""
            source = origin.get("source") or ""
            # Never push desktop-origin human turns back to the phone while the owner is at the desk.
            if client == "desktop" and source in ("spoken", "typed"):
                return False
            # Phone-origin turns only need a push if the phone closed/backgrounded before the reply finished.
            if client and client != "desktop":
                return not self._device_connected(client)
        # Proactive watcher / notice / startup updates push only when away from the desk.
        return self._desktop_away()

    def _maybe_send_web_push(self, turn=None, kind="request"):
        if not self._should_send_web_push(turn=turn, kind=kind):
            return
        threading.Thread(
            target=webpush.notify_all,
            args=(self.push_subs, self.vapid),
            daemon=True,
        ).start()

    # PWA Web Push & lazy turn audio endpoints.
    def push_key(self):
        return self.vapid.public_key

    def push_subscribe(self, device_id, body, user_agent=""):
        entry = self.push_subs.add(device_id, body, user_agent=user_agent)
        return {"endpoint": entry["endpoint"]}

    def push_unsubscribe(self, device_id, endpoint):
        return self.push_subs.remove(endpoint)

    def push_latest(self, device_id):
        return dict(self.latest_turn_info)

    async def speech_for_turn(self, device_id, turn_id, fmt="ogg"):
        """Return cached speech for turn_id (transcoding to faststart m4a if requested), or lazily render if expired."""
        fmt_key = f"{turn_id}:{fmt}"
        for key in (fmt_key, turn_id):
            speech_id = self._turn_speech.get(key)
            if not speech_id:
                continue
            found = self.speech(device_id, speech_id)
            if found is None:
                continue
            ctype, data = found
            if fmt == "m4a" and ctype != "audio/mp4":
                converted = await asyncio.to_thread(server._transcode_bytes_to_m4a, data)
                if converted:
                    new_id = self.speech_store.put(device_id, turn_id, "audio/mp4", converted)
                    if new_id:
                        self._turn_speech[fmt_key] = new_id
                    return "audio/mp4", converted
            return ctype, data

        text = self._turn_text.get(turn_id)
        render = getattr(self.c, "render_speech", None)
        if not text or not callable(render):
            return None
        try:
            rendered = await render(text)
            if not isinstance(rendered, tuple) or len(rendered) != 2:
                return None
            ctype, data = rendered
            if not isinstance(ctype, str) or not isinstance(data, bytes) or not data:
                return None
            if fmt == "m4a" and ctype != "audio/mp4":
                converted = await asyncio.to_thread(server._transcode_bytes_to_m4a, data)
                if converted:
                    ctype, data = "audio/mp4", converted
            new_id = self.speech_store.put(device_id, turn_id, ctype, data)
            if new_id:
                self._turn_speech[fmt_key] = new_id
                self._turn_speech.setdefault(turn_id, new_id)
            return ctype, data
        except Exception as exc:
            print(f"rook: speech_for_turn({turn_id}) failed: {type(exc).__name__}: {exc}", file=sys.stderr)
            return None

    def live(self, kind, data):
        """A live event, with no id: Rook's state, or a waiting card's full words. It is never stored."""
        if self.subscribers:
            if kind in ("draft", "speech") and isinstance(data.get("text"), str):  # The reply's text: no sense spelling.
                data = {**data, "text": speech.shown(data["text"])}
            self.publish(server.Event(kind, {**data, "live": True}))

    # Live activity and drafts. Each is called only when a client is attached: the caller checks subscribers first.
    def title_of(self, thread):
        """A thread's title for a person: from the watch list, then the work list. Never its id."""
        for (_, watched), entry in self.c.watcher.entries.items():
            if watched == thread and entry.get("title"):
                return entry["title"][:DETAIL_CHARACTERS]
        try:
            entries = work.load()["entries"]
        except Exception:
            return None
        return next((e["title"][:DETAIL_CHARACTERS] for e in reversed(entries)
                     if e.get("thread") == thread and e.get("title")), None)

    def activity(self, turn, key, detail=None, thread=None):
        """Push one activity line for this turn, and keep it for a snapshot. Never stored, never logged."""
        kind, label = ACTIVITY[key]
        build_names = _build_names()
        if key == "send" and thread in build_names:
            kind, label = ACTIVITY["send build"][0], ACTIVITY["send build"][1].format(who=build_names[thread])
            detail = None
        line = {"turn": turn, "kind": kind, "label": relay.settings.render(label), "icon": kind,
                **({"detail": detail} if detail else {})}
        if self.lines and self.lines[-1] == line:  # The same thing again, such as thinking after a card.
            return
        self.lines.append(line)
        self.live("activity", line)

    def tool(self, turn, name, args):
        """A tool call started in this turn."""
        found = tool_activity(name, args, self.title_of)
        if found:
            thread = args.get("threadId") if isinstance(args, dict) else None
            self.activity(turn, found[0], found[1], thread)

    def draft(self, turn, text, force=False):
        """The answer so far, whole, at most four times a second: a draft inside the window waits for its end, so a
        pause never leaves the phone behind. force sends it at once, as an empty draft when a tool call clears the
        commentary before it."""
        now = time.monotonic()
        if self.draft_timer:
            self.draft_timer.cancel()
            self.draft_timer = None
        if (turn, text) == self.drafted:  # Nothing new, such as a second tool call in a row.
            return
        if force or turn != self.drafted[0] or now - self.draft_at >= DRAFT_SECONDS:
            self.draft_at, self.drafted = now, (turn, text)
            self.live("draft", {"turn": turn, "text": text})
        else:
            self.draft_timer = self.c.loop.call_later(self.draft_at + DRAFT_SECONDS - now, self.draft, turn, text, True)

    def turn_ended(self):
        """No turn runs any more: its activity lines go, and a draft still waiting is dropped."""
        self.lines.clear()
        if self.draft_timer:
            self.draft_timer.cancel()
            self.draft_timer = None

    # Phone voice rendering and clip serving.
    def wants_voice(self, turn):
        return turn in self.voice_turns

    def has_speech(self, turn):
        return turn in self.speech_workers or self.speech_store.has_turn(turn)

    def queue_speech(self, turn, parts):
        """Queue spoken text pieces for ordered rendering and live speech announcements for turn's device."""
        device_id = self.voice_turns.get(turn)
        if not device_id or not parts:
            return
        cleaned = [part.strip() for part in parts if isinstance(part, str) and part.strip()]
        if not cleaned:
            return
        worker = self.speech_workers.get(turn)
        if worker is None:
            q = asyncio.Queue()
            task = self.c.loop.create_task(self._render_speech_worker(turn, device_id, q))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)
            worker = (device_id, q, task)
            self.speech_workers[turn] = worker
        for part in cleaned:
            worker[1].put_nowait(part)

    def finish_speech_queue(self, turn):
        """Signal that no more spoken pieces will arrive for turn; let queued renders drain in order."""
        self.voice_turns.pop(turn, None)
        worker = self.speech_workers.get(turn)
        if worker is not None:
            worker[1].put_nowait(None)

    async def _render_speech_worker(self, turn, device_id, q):
        index = 0
        try:
            while True:
                text = await q.get()
                if text is None:
                    return
                has_voice = bool(self.c.voice and self.c.voice.returncode is None)
                rendered = await self.c.render_speech(text)
                if rendered is None:
                    if not has_voice:
                        print("rook: speech render skipped: voice unavailable", file=sys.stderr)
                    continue
                content_type, data = rendered
                speech_id = self.speech_store.put(device_id, turn, content_type, data)
                if speech_id is None:
                    print("rook: speech render skipped: clip exceeds store cap", file=sys.stderr)
                    continue
                self.live("speech", {"turn": turn, "index": index, "id": speech_id, "text": text, "device": device_id})
                index += 1
        except asyncio.CancelledError:
            raise
        finally:
            current = self.speech_workers.get(turn)
            if current is not None and current[1] is q:
                del self.speech_workers[turn]

    def stop_speech(self, turn):
        """Cancel queued or active speech renders for turn and drop its stored clips."""
        self.voice_turns.pop(turn, None)
        worker = self.speech_workers.pop(turn, None)
        if worker is not None:
            worker[2].cancel()
        self.speech_store.drop_turn(turn)

    def stop_device_speech(self, device_id):
        """Stop the speech of every turn that plays on this device, and nothing at the desk."""
        for turn in {turn for turn, worker in self.speech_workers.items() if worker[0] == device_id} | {
                turn for turn, device in self.voice_turns.items() if device == device_id}:
            self.stop_speech(turn)

    def speech(self, device_id, speech_id):
        """Return (content_type, bytes) for one rendered piece only to the device that asked, while kept."""
        return self.speech_store.get(device_id, speech_id)

    def subscribe(self, callback):
        with self.lock:
            self.subscribers.append(callback)
        if self.lists_task is None or self.lists_task.done():
            self.lists_task = self.c.loop.create_task(self.watch_lists())

    def unsubscribe(self, callback):
        with self.lock:
            if callback in self.subscribers:
                self.subscribers.remove(callback)

    def high_water(self):
        return self.c.journal.high

    async def events_after(self, cursor, upto):
        rows = await asyncio.to_thread(journal.read_events, self.c.journal.file, cursor, upto)
        if rows is None:
            return None
        out = []
        for seq, kind, data in rows:
            if isinstance(data, dict) and kind == "request" and data.get("state") == "accepted" and data.get("turn"):
                self._turn_origin.setdefault(
                    data["turn"],
                    {"client": str(data.get("client") or ""), "source": str(data.get("source") or "")},
                )
            if isinstance(data, dict) and (data.get("source") == "realtime_audit" or
                    self._turn_origin.get(data.get("turn"), {}).get("source") == "realtime_audit"):
                continue
            out.append(server.Event(kind, self._annotate_route(kind, data, replay=True, seq=seq), seq))
        return out

    async def watch_lists(self):
        """While a client is attached, note when the work list or the mailbox changed, as a stored event, so a
        client that reconnects reads it again. Its baseline is the marks taken before the last snapshot read the
        lists, so a change made in between is noted too. A client reads the work list again when its stream opens."""
        if self.marks is None:
            self.marks = await asyncio.to_thread(list_marks, self.c.journal.file)
        while self.subscribers and self.server:
            await asyncio.sleep(LIST_POLL_SECONDS)
            now = await asyncio.to_thread(list_marks, self.c.journal.file)
            for name in ("work", "mailbox"):
                if now[name] != self.marks[name]:
                    try:
                        self.c.journal_write("lists_changed", name)
                    except RuntimeError:  # Rook stopped, and the record's worker with it.
                        return
            self.marks = now

    # Reads.
    def card(self):
        """The waiting card from the companion's memory, with its id, or None."""
        message = self.c.permission
        if not message:
            return None
        request = message.get("request") or {}
        ask = request.get("tool_name") == "AskUserQuestion"
        options = [option.get("label", "") for question in ((request.get("input") or {}).get("questions") or [])
                   if isinstance(question, dict) for option in question.get("options") or [] if isinstance(option, dict)]
        return {"id": message.get("card"), "turn": self.c.latest_turn,
                "tool": None if ask else request.get("tool_name"), "question": card_question(request),
                "options": options, "desk": ask, "count": self.c.card_count()}

    def running_activity(self):
        """The running turn's latest activity lines. A client that attaches mid-turn, with none kept while nobody was
        attached, gets one line from what the desk shows now, as it is known."""
        turn = self.c.latest_turn if self.c.latest_turn in self.c.pending_turns else None
        if turn is None:
            return []
        if self.lines:
            return [line for line in self.lines if line["turn"] == turn]
        state = self.c.overlay_last.get("state")
        key = {"thinking": "thinking", "permission": "card", "speaking": "speaking"}.get(state)
        if state == "thinking" and self.c.overlay_last.get("activity"):
            found = tool_activity(self.c.overlay_last["activity"], {}, lambda thread: None)
            key = found[0] if found else key
        if not key:
            return []
        kind, label = ACTIVITY[key]
        return [{"turn": turn, "kind": kind, "label": relay.settings.render(label.format(who="build")), "icon": kind}]

    def restart(self):
        grant, wait = self.c.restart_grant if self.c.stopping() else None, self.c.active_restart_wait()
        if grant:
            return {"kind": grant.get("kind"), "reason": grant.get("reason"), "waiting": False}
        if wait:
            return {"kind": wait.get("kind"), "reason": wait.get("reason"), "waiting": True}
        return None

    async def _safe_side_read(self, label, fn, default, timeout=3.0):
        try:
            return await asyncio.wait_for(asyncio.to_thread(fn), timeout=timeout)
        except Exception as exc:
            print(f"rook: snapshot {label} read degraded ({type(exc).__name__})", file=sys.stderr)
            return default

    async def snapshot(self, device_id):
        if not (self.lists_task and not self.lists_task.done()):  # A running watcher's baseline is older still.
            self.marks = await asyncio.to_thread(list_marks, self.c.journal.file)  # Before the lists are read.
        durable = await asyncio.to_thread(journal.read_snapshot, self.c.journal.file, self.c.journal.client)
        dark = bool(self.c.dark) and not self.c.dark.get("hold")  # Holding updates keeps the swarm: it is not dark.
        sp = getattr(self.c, "speech_pause", None)
        live = {"state": "dark" if dark and self.c.overlay_last.get("state") in (None, "ready", "hidden", "result")
                else self.c.overlay_last.get("state") or "ready",
                "paused": isinstance(sp, dict) and sp.get("phase") == "paused",
                "card": self.card(), "dark": dark, "restart": self.restart(),
                "held": getattr(self.c, "held_waiting", None)}
        listed, mail, focus = await asyncio.gather(
            self._safe_side_read("work", read_work, {"open": 0, "items": []}),
            self._safe_side_read("mailbox", read_mailbox, {"open": 0, "items": []}),
            self._safe_side_read("focus", mailbox.focus_get, None),
        )
        live["activity"] = self.running_activity()
        return {"protocol": PROTOCOL, **durable, **live, "work": listed, "mailbox": mail,
                "focus": focus and {"topic": focus.get("topic"), "until": focus.get("until")}}

    def panel_flights(self):
        return self.c.flights_sent or []

    @property
    def panel_media(self):
        return self.c.panel_media

    async def work(self):
        return await asyncio.to_thread(read_work)

    async def mailbox(self):
        return await asyncio.to_thread(read_mailbox)

    # Commands.
    async def admit(self, *args):
        """Admit a command in the record, before it runs. A write that fails or is slow refuses the command: the app
        sends it again with the same id."""
        future = self.c.journal_writes.submit(self.c.journal.admit, *args)
        try:
            return await asyncio.wait_for(asyncio.wrap_future(future), ADMIT_SECONDS)
        except Exception as error:
            raise RuntimeError("The command could not be admitted.") from error

    async def command(self, device_id, body):
        if body.get("kind") == "surface":  # A registration: nothing to record, so it needs no record.
            return await self.register_surface(device_id, body)
        if not self.c.journal:
            raise server.CommandError(503, "Rook's record is unavailable, so it takes no commands now.")
        if body.get("kind") == "ask":
            return await self.ask(device_id, body)
        if body.get("kind") == "card":
            return await self.answer_card(device_id, body)
        if body.get("kind") == "stop":
            return await self.stop_command(device_id, body)
        raise server.CommandError(400, "Rook does not know that command.")

    async def ask(self, device_id, body):
        text, mode = body.get("text"), body.get("mode", "queue")
        if not isinstance(text, str) or not text.strip() or len(text) > TEXT_LIMIT:
            raise server.CommandError(400, "Type a request of up to twenty thousand characters.")
        made = body.get("at")  # When the app first made it: a resend older than the record's memory of ids is refused.
        if isinstance(made, (int, float)) and not isinstance(made, bool) and \
                time.time() - made > journal.COMMAND_KEEP_SECONDS:
            raise server.CommandError(400, "Not sent: too old. Send it again.")
        if mode == "steer":  # A device's turn would silence the desk's answer until answers go to each client.
            raise server.CommandError(400, "The phone cannot join Rook's running turn yet. Send it as a new request.")
        if mode != "queue":
            raise server.CommandError(400, "The mode is queue.")
        text = text.strip()
        voice = body.get("voice") is True
        key = (device_id, body["id"])
        self.expect_images(key, body.get("images", 0))
        fingerprint = hashlib.sha256(json.dumps(["ask", text, mode, voice]).encode()).hexdigest()
        turn = str(uuid4())
        status, turn, row = await self.admit(device_id, body["id"], fingerprint, "ask", turn, self.c.run_id, text)
        if status == "conflict":
            raise server.CommandError(409, "That command id was already used for another request.")
        answer = {"ok": True, "turn": turn, "status": status}
        if status == "duplicate":
            state = await asyncio.to_thread(self.request_state, turn)
            answer["state"] = state
            # An admission that timed out on the way may have landed: a retry runs it, once, if it never ran.
            if state != "queued" or key in self.running or row["status"] != "admitted":
                if key not in self.pinned:  # It ran already: images sent again with it go nowhere.
                    self.images.pop(key, None)
                return answer
        if voice:
            self.voice_turns[turn] = device_id
        self.running.add(key)
        self.pinned.add(key)
        task = self.c.loop.create_task(self.run_ask(device_id, body["id"], turn, text))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return answer

    async def audio(self, device_id, command_id, content_type, body, images=0):
        """Admit a phone voice recording durably in state hearing, then transcribe and dispatch off the loop. images
        is how many images the device sent for it first."""
        if not self.c.journal:
            raise server.CommandError(503, "Rook's record is unavailable, so it takes no recordings now.")
        if not isinstance(body, (bytes, bytearray)) or not body:
            raise server.CommandError(400, "The audio recording is empty.")
        raw = bytes(body)
        fingerprint = hashlib.sha256(raw).hexdigest()
        key = (device_id, command_id)
        self.expect_images(key, images)
        turn = str(uuid4())
        status, turn, row = await self.admit(device_id, command_id, fingerprint, "speak", turn, self.c.run_id, "", "spoken")
        if status == "conflict":
            raise server.CommandError(409, "That command id was already used for another recording.")
        if status == "busy":
            raise server.CommandError(429, "Rook is still hearing your last recording.")
        answer = {"ok": True, "turn": turn, "status": status}
        if status == "duplicate":
            state = await asyncio.to_thread(self.request_state, turn)
            answer["state"] = state
            if state != "hearing" or key in self.running or row["status"] != "admitted":
                if key not in self.pinned:
                    self.images.pop(key, None)
                return answer
        self.running.add(key)
        self.pinned.add(key)
        task = self.c.loop.create_task(self.run_audio(device_id, command_id, turn, content_type, raw))
        body = raw = None
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return answer

    async def run_audio(self, device_id, command_id, turn, content_type, body):
        """Write an uploaded recording to a private temp file, transcribe it, delete the file, and dispatch if spoken."""
        path = None
        text = None
        try:
            mime = (content_type or "").split(";", 1)[0].strip().lower()
            suffix = AUDIO_EXTENSIONS.get(mime, ".bin")
            path = await asyncio.to_thread(write_audio_file, self.c.audio_dir(), turn, suffix, body)
            body = None
            text = await self.c.transcribe_file(path, content_type=content_type)
        except Exception as error:
            print(f"rook: phone audio failed: {type(error).__name__}", file=sys.stderr)
            text = None
        finally:
            body = None
            if path is not None:
                path.unlink(missing_ok=True)
        if text is None:
            self.release_images(device_id, command_id)
            self.c.journal_write("empty_audio", turn, "failed")
            self.c.journal_write("command_done", device_id, command_id, "failed")
            return
        cleaned = text.strip()[:TEXT_LIMIT]
        if not cleaned:
            self.release_images(device_id, command_id)
            self.c.journal_write("empty_audio", turn, "empty")
            self.c.journal_write("command_done", device_id, command_id, "empty")
            return
        self.voice_turns[turn] = device_id
        future = self.c.journal_write("heard", turn, cleaned)
        moved = False
        if future is not None:
            try:
                moved = await asyncio.wrap_future(future) is True
            except Exception:
                moved = False
        if not moved:
            self.release_images(device_id, command_id)
            self.voice_turns.pop(turn, None)
            self.c.journal_write("command_done", device_id, command_id, "failed")
            return
        await self.run_ask(device_id, command_id, turn, cleaned, label=PHONE_SPOKEN_LABEL, source="spoken")

    # Images sent with a request (POST /image), kept in memory only until the request claims them.
    def image(self, device_id, command_id, content_type, label, body):
        """Keep one image for the request with this command id. The server checked its type and size. The same image
        sent again, as by a retry, is kept once, and its time starts again."""
        self.prune_images()
        kept = self.images.get((device_id, command_id), [])
        digest = hashlib.sha256(body).hexdigest()
        if same := next((image for image in kept if image["digest"] == digest), None):
            same["at"], same["copies"] = time.monotonic(), same["copies"] + 1
            self.c.loop.call_later(IMAGE_SECONDS + 1, self.prune_images)
            return {"ok": True, "image": same["id"]}
        if sum(len(image["data"]) for image in kept) + len(body) > DEVICE_IMAGE_BYTES:  # Never fits: no retry.
            raise server.CommandError(413, f"A request's images may hold {DEVICE_IMAGE_BYTES // (1024 * 1024)} MB "
                                           "together. Send fewer.")
        mine = [image for (device, _), images in self.images.items() if device == device_id for image in images]
        if sum(len(image["data"]) for image in mine) + len(body) > DEVICE_IMAGE_BYTES:
            raise server.CommandError(429, "This device has too many images waiting for their requests.")
        if sum(len(image["data"]) for images in self.images.values() for image in images) + len(body) > IMAGE_BYTES:
            raise server.CommandError(503, "Rook holds too many images now. Send the request again soon.")
        image = {"id": secrets.token_urlsafe(9), "type": content_type, "label": label, "data": bytes(body),
                 "digest": digest, "at": time.monotonic(), "copies": 1}
        self.images.setdefault((device_id, command_id), []).append(image)
        self.c.loop.call_later(IMAGE_SECONDS + 1, self.prune_images)
        return {"ok": True, "image": image["id"]}

    def expect_images(self, key, expected):
        """Refuse a request that names more images than Rook holds for it, as after a restart or a drop, before it is
        admitted: the device sends them again, then the request. A request this run took already is not checked.
        The same photo attached twice is kept once, and a lost answer's retry looks the same, so fewer distinct images
        than named is not proof of a loss. Such a request is refused once, and its images are cleared; the device then
        sends every image again, and each upload since counts, a duplicate too (ImageAttach model)."""
        if not (isinstance(expected, int) and not isinstance(expected, bool) and expected >= 0):
            raise server.CommandError(400, "images is how many images were sent for the request.")
        self.prune_images()
        held = self.images.get(key, [])
        recounted = key in self.recount and sum(image["copies"] for image in held) >= expected
        if expected > len(held) and not recounted and key not in self.running:
            self.images.pop(key, None)
            self.recount[key] = time.monotonic()
            raise server.CommandError(409, IMAGES_MISSING)
        self.recount.pop(key, None)
        for image in held:  # Their time starts again, so none lapses while the request is admitted.
            image["at"] = time.monotonic()

    def prune_images(self):
        """Drop the images no request claimed within IMAGE_SECONDS. A request's images go together, so it never holds
        some of them only. An admitted request's images wait for its turn."""
        cutoff = time.monotonic() - IMAGE_SECONDS
        for key in list(self.images):
            if key not in self.pinned and any(image["at"] <= cutoff for image in self.images[key]):
                del self.images[key]
        for key in [key for key, at in self.recount.items() if at <= cutoff]:
            del self.recount[key]

    def claim_images(self, device_id, command_id):
        """The images sent for this request, which leave the store as its turn goes."""
        self.pinned.discard((device_id, command_id))
        return self.images.pop((device_id, command_id), [])

    def release_images(self, device_id, command_id):
        """A request that ends without a turn lets its images go."""
        self.claim_images(device_id, command_id)

    # Surfaces (docs/thin-clients.md, Offering a surface).
    async def register_surface(self, device_id, body):
        """Register the device's surface, or remove it with port null. It lives in the device store, so it survives a
        restart, and goes when the device is revoked."""
        if not self.server:
            raise server.CommandError(503, "The phone server is not running.")
        port, token, abilities = body.get("port"), body.get("token"), body.get("abilities", [])
        if port is not None:
            if not (isinstance(port, int) and not isinstance(port, bool) and 0 < port < 65536):
                raise server.CommandError(400, "A surface's port is a number from 1 to 65535.")
            if not surface.valid_token(token):
                raise server.CommandError(400, "A surface's token is 32 or more printable characters, with no spaces.")
            if not (isinstance(abilities, list) and all(isinstance(a, str) for a in abilities)):
                raise server.CommandError(400, "A surface's abilities are a list of names.")
        # An ability Rook does not know is left out, so a newer client still registers the ones it shares.
        kept = tuple(ability for ability in surface.ABILITIES if ability in abilities) if port is not None else ()
        try:
            row = await asyncio.to_thread(self.server.store.set_surface, device_id, port, token, kept,
                                          self.server.peer(device_id))
        except server.StoreUnavailable as error:
            raise server.CommandError(503, str(error)) from None
        if device_id in self.revoked:  # Revoked while the store wrote: nothing of it is kept (SurfaceReg model).
            row = None
        if self.registered is not None:
            self.registered.pop(device_id, None)
            if row:
                self.registered[device_id] = row
        if port is None:
            self.c.log("surface", device=device_id, removed=True)
            return {"ok": True, "surface": None}
        if row is None:  # Revoked meanwhile.
            raise server.CommandError(401, "This device is not paired.")
        reachable = self.surface(device_id) is not None
        self.c.log("surface", device=device_id, abilities=list(kept), reachable=reachable)
        return {"ok": True, "surface": {"abilities": list(kept), "reachable": reachable}}

    def surfaces(self):
        """The surfaces Rook may call now: each registered one at the LAN address its device's own connection came
        from, while that is fresh. It is synchronous. Before the server starts,
        the device store is read here once, so a surface registered before a restart is known at once."""
        if self.registered is None:
            try:
                self.registered = {row.device_id: row for row in server.DeviceStore(devices_path()).open().surfaces()}
            except server.StoreUnavailable:
                return []
        found = []
        for row in self.registered.values():
            if row.device_id in self.revoked:
                continue
            peer = self.server.peer(row.device_id) if self.server else None
            if not peer and row.peer and row.peer_seen and time.time() - row.peer_seen < server.PEER_FRESH_SECONDS:
                peer = row.peer  # Seen just before this start, and not yet again.
            if peer:
                try:
                    found.append(surface.Surface(row.device_id, row.name, row.abilities, peer, row.port, row.token))
                except ValueError:
                    pass
        return found

    def surface(self, device_id):
        """The surface of this device that Rook may call now, or None: none registered, or registered but idle."""
        return next((found for found in self.surfaces() if found.device_id == device_id), None)

    async def revoke(self, device_id):
        """Unpair a device: its surface goes at once, before the store write, so no call reaches it meanwhile and a
        registration that finishes later keeps nothing. Its streams close at once too."""
        self.revoked.add(device_id)
        if self.registered is not None:
            self.registered.pop(device_id, None)
        return await self.server.revoke_device(device_id)

    async def device_name(self, device_id):
        """A paired device's name, or "phone"."""
        try:
            devices = await asyncio.to_thread(self.server.store.list_devices)
        except Exception:  # The device store is busy or gone: the request still goes.
            devices = []
        return next((device.name for device in devices if device.id == device_id), "phone")

    async def request_label(self, device_id, label, source, images):
        """(label, shots) for a device's request as it goes to the agent. A device whose surface gives its window and
        a capture gives its own focused window, and the label then names the device. The images the owner sent with
        the request follow, and go while Rook may see nothing, dark too, as the owner's own words are answered while
        dark: dark only stops Rook capturing the device's window. With screenshots off they are dropped."""
        found = None
        if (here := self.surface(device_id)) and SURFACE_LOOK <= here.abilities:
            found = await self.c.surface_shots(here)
        rendered = relay.settings.render(label)
        if found:
            first, _, data = found[0].partition("\n")  # Only Rook's own first line is rendered.
            shots = list(found[1])
            said = relay.settings.render(DEVICE_SPOKEN_LABEL if source == "spoken" else DEVICE_LABEL) + f" {here.name}."
        else:
            first, data, shots = NO_IMAGES, "", []
            said = rendered[len(NO_IMAGES):].strip() if rendered.startswith(NO_IMAGES) else rendered
        if images:
            name = here.name if here else await self.device_name(device_id)
            if refused := self.c.no_images():
                first += " " + relay.settings.render(f"{OWNER_START} sent {len(images)} "
                                                     f"image{'s' * (len(images) > 1)}, dropped since {refused}.")
            else:
                sent = relay.settings.render(f"{OWNER} sent from the")
                listed = " ".join(f"{n} is {image['label'] or 'an image'} {sent} {name}."
                                  for n, image in enumerate(images, len(shots) + 1))
                first = first.replace(NO_IMAGES, f"Images: {listed}", 1) if not shots else f"{first} {listed}"
                shots += [image["data"] for image in images]
        return f"{first} {said}".rstrip() + (f"\n{data}" if data else ""), shots

    def request_state(self, turn):
        conn = journal.reader(self.c.journal.file)
        try:
            row = conn.execute("SELECT state FROM requests WHERE turn = ?", (turn,)).fetchone()
        finally:
            conn.close()
        return row[0] if row else None

    async def run_ask(self, device_id, command_id, turn, text, label=PHONE_LABEL, source="typed"):
        """Give a phone's request to the agent. It waits its turn as a typed ask does: the turn lock, then an idle
        Rook. No screenshot of the desk: the desk is not the device. A device with a surface gives its own window
        instead (request_label). A stop word cuts the running turn first, as at the desk. Its images stay in the store,
        counted and unpruned, until the turn goes."""
        images = None
        try:
            heeded = await self.c.heed_stop(text, client=device_id) if source == "spoken" else None
            if heeded is True:  # A bare stop: nothing goes to the agent.
                self.voice_turns.pop(turn, None)
                self.c.journal_write("close", [turn], "closed", "stop")
                self.c.journal_write("command_done", device_id, command_id, "done")
                return
            async with self.c.turn_lock:
                await self.c.ensure_agent()
                while True:  # A turn that started inside submit sends this one back here, to wait again.
                    while not self.c.idle():
                        await asyncio.sleep(0.25)
                    if self.c.exit.is_set():  # Rook is stopping: its row stays queued, and the next start gives it.
                        self.voice_turns.pop(turn, None)
                        return
                    if images is None:
                        images = self.claim_images(device_id, command_id)
                    sending = await self.request_label(device_id, label, source, images)
                    if await self.c.submit(text, *sending, source=source, note=heeded or None, turn=turn,
                                           client=device_id) is not False:
                        break
        except Exception as error:  # Its row stays queued, and the next start gives it again.
            self.voice_turns.pop(turn, None)
            self.c.log("phone_ask_failed", turn=turn, error=repr(error))
            self.c.journal_write("command_done", device_id, command_id, "failed")
            return
        finally:
            self.release_images(device_id, command_id)
        self.c.journal_write("command_done", device_id, command_id, "dispatched")

    async def stop_command(self, device_id, body):
        """Stop the turn the device names, as the desk's Stop does, if it is the one running. Every device has the
        desk's access, so a phone stops a desk turn too. A turn that ended answers stale."""
        turn = body.get("turn")
        if not isinstance(turn, str) or not turn:
            raise server.CommandError(400, "A stop names its turn.")
        fingerprint = hashlib.sha256(json.dumps(["stop", turn]).encode()).hexdigest()
        status, _, row = await self.admit(device_id, body["id"], fingerprint, "stop")
        if status == "conflict":
            raise server.CommandError(409, "That command id was already used for another command.")
        if status == "duplicate":
            return json.loads(row["result"]) if row["result"] else {
                "ok": False, "error": "Rook stopped before it took that stop. Stop the turn again if it still runs."}
        result = {"ok": True} if self.c.stop_turn(turn) else {"ok": False, "error": "stale"}
        self.c.journal_write("command_done", device_id, body["id"], "done", result)
        return result

    async def answer_card(self, device_id, body):
        card_id, allow = body.get("card"), body.get("allow")
        if not isinstance(card_id, str) or not card_id or not isinstance(allow, bool):
            raise server.CommandError(400, "A card answer names its card and says allow or decline.")
        fingerprint = hashlib.sha256(json.dumps(["card", card_id, allow]).encode()).hexdigest()
        status, _, row = await self.admit(device_id, body["id"], fingerprint, "card")
        if status == "conflict":
            raise server.CommandError(409, "That command id was already used for another answer.")
        if status == "duplicate":
            return json.loads(row["result"]) if row["result"] else {
                "ok": False, "error": "Rook stopped before it took that answer. Answer again if the card still waits."}
        # The card is compared and consumed in one step on the loop, with no await between.
        message = self.c.permission
        request = (message or {}).get("request") or {}
        if not message or message.get("card") != card_id:
            result = {"ok": False, "error": "stale"}
        elif request.get("tool_name") == "AskUserQuestion":
            result = {"ok": False, "error": "Answer this question at your desk."}
        else:
            self.c.answer_permission(allow, None, card=card_id)
            result = {"ok": True}
        self.c.journal_write("command_done", device_id, body["id"], "done", result)
        return result

    # The server's life.
    async def start(self, port=PORT, secure_cookies=True, pair_on_loopback=False):
        """Start the server on loopback, then learn the tailnet name. Rook starts it as a task of its own, after the
        agent, so it never holds Rook up. A server that cannot start leaves Rook working, with one journal line."""
        self.local_ready.clear()
        try:
            store = await asyncio.to_thread(lambda: server.DeviceStore(devices_path()).open())
            self.registered = {row.device_id: row for row in await asyncio.to_thread(store.surfaces)}
            extra = {"local_token": self.local_presence_token} if self.local_presence_token else {}
            if getattr(self.c, "board", None) is not None:  # The slide viewer's page and its events.
                extra["draw"] = self.c.board
            lan = lan_listen()
            tls_extra = {}
            tls_flag = os.environ.get(TLS_ENV, "").strip().lower()
            want_tls = tls_flag in ("1", "true", "yes") or (bool(lan) and tls_flag not in ("0", "false", "no"))
            if want_tls:
                try:
                    tls_port = int(os.environ.get(TLS_PORT_ENV) or local_tls.DEFAULT_TLS_PORT)
                    bundle = await asyncio.to_thread(local_tls.ensure_local_tls)
                    ssl_ctx = local_tls.build_ssl_context(bundle.cert_path, bundle.key_path)
                    tls_extra = {"tls_port": tls_port, "ssl_context": ssl_ctx, "tls_bundle": bundle}
                except Exception as error:
                    print(f"rook: local HTTPS did not start ({error}); continuing over HTTP.", file=sys.stderr)
            while True:
                try:
                    self.server = await server.Server(self, store, port=port, on_unknown_host=self.unknown_host,
                                                      on_paired=lambda: self.c.phone_paired(),
                                                      static_dir=Path(__file__).resolve().parent.parent / "phone",
                                                      secure_cookies=secure_cookies, pair_on_loopback=pair_on_loopback,
                                                      **extra, **lan, **tls_extra).start()
                    break
                except OSError as error:  # The LAN address is not this computer's, or its port is taken.
                    if tls_extra:
                        print(f"rook: local HTTPS port unavailable ({error.strerror or error}); retrying without TLS.",
                              file=sys.stderr)
                        tls_extra = {}
                        continue
                    if not lan:
                        raise
                    print(f"rook: the phone server does not listen on {lan['lan']}: {error.strerror or error}. It "
                          "listens on loopback only.", file=sys.stderr)
                    lan = {}
            if self.server:
                http_ports = {self.server.port}
                if self.server.lan_port:
                    http_ports.add(self.server.lan_port)
                if tls_extra and tls_extra.get("tls_bundle"):
                    bundle = tls_extra["tls_bundle"]
                    tport = self.server.tls_port or tls_extra["tls_port"]
                    tls_hosts = [f"{h}:{tport}" for h in bundle.hostnames] + [f"{ip}:{tport}" for ip in bundle.ips]
                    http_hosts = [
                        f"{host}:{hp}"
                        for hp in http_ports
                        for host in (*bundle.hostnames, *bundle.ips)
                    ]
                    self.server.allow_hosts(tls_hosts + http_hosts)
                    primary = next((h for h in bundle.hostnames if h != "localhost"), "localhost")
                    print(f"rook: local HTTPS ready at https://{primary}:{tport} (cert setup: /cert)", file=sys.stderr)
                elif lan:
                    local_host = await asyncio.to_thread(local_tls.local_hostname)
                    self.server.allow_hosts([f"{local_host}:{hp}" for hp in http_ports])
            self.c.journal.on_event = self.stored
        except Exception as error:
            print(f"rook: the phone server did not start: {type(error).__name__}", file=sys.stderr)
            self.server = None
            return None
        finally:
            self.local_ready.set()
        await self.read_name()
        if os.environ.get(BLE_PROXIMITY_ENV, "").strip().lower() in ("1", "true", "yes"):
            scanner = ble_proximity.MacBleScanner(self.proximity)
            if scanner.start():
                self.ble_scanner = scanner
        return self.server

    async def read_name(self):
        """Read the tailnet name off the loop, and let the server accept it. No Tailscale: loopback only."""
        self.named_at = time.monotonic()
        name = await asyncio.to_thread(tailnet_name)
        if name and self.server:
            self.server.allow_hosts([name, f"{name}:{SERVE_PORT}"])

    def unknown_host(self, host):
        """A request came with a Host the server refused: read the tailnet name again, at most once a minute, so a
        Tailscale that came up after Rook heals without a restart."""
        if self.named_at is None or time.monotonic() - self.named_at >= NAME_RETRY_SECONDS:
            self.named_at = time.monotonic()
            self.c.loop.create_task(self.read_name())

    async def stop(self):
        if self.ble_scanner:
            scanner, self.ble_scanner = self.ble_scanner, None
            scanner.stop()
        if self.lists_task:
            self.lists_task.cancel()
        for turn in list(self.speech_workers):
            self.stop_speech(turn)
        self.speech_store.clear()
        self.images.clear()
        if self.server:
            server, self.server = self.server, None
            await server.close()
