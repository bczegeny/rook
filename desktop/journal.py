"""Rook's request journal: one durable row per request, and the notices the owner is owed after a restart.

The rows and notices live in the mailbox's database file, in two tables of their own. The mailbox checks and
migrates the file when this module opens it, and its schema version stays the mailbox's. This module creates its
tables only when they are missing, so an older Rook ignores them, and a rollback and a redeploy both just work. A
later change to these tables adds columns when they are missing, the same way, or gives them a version of their own
then. This module keeps one long-lived connection, because a request's first write is on Rook's hot path. It knows nothing of the microphone,
the overlay or this machine: the client is a column, so a phone or a remote laptop can write rows too.
Check its logic with scripts/release-checks journal
"""

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
import sqlite3
import threading
import time
from pathlib import Path

FRONT_RELAY_SOURCES = frozenset({"watch", "inbox", "status", "job", "batch", "back", "timer", "nudge", "startup"})
SILENT_FRONT_SOURCES = frozenset({"realtime_handoff", "realtime_audit"})

ENDED = ("closed", "interrupted", "empty")  # A row in any of these states owes the owner nothing.
TABLES = (
    """
    CREATE TABLE IF NOT EXISTS requests (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        turn TEXT NOT NULL UNIQUE,
        conversation TEXT NOT NULL,
        client TEXT NOT NULL,
        source TEXT NOT NULL,
        text TEXT NOT NULL,
        at REAL NOT NULL,
        state TEXT NOT NULL,
        tools TEXT NOT NULL DEFAULT '',
        tools_known INTEGER NOT NULL DEFAULT 1,
        answer TEXT,
        draft INTEGER NOT NULL DEFAULT 0,
        speech TEXT,
        heard TEXT,
        unheard TEXT,
        delivery TEXT,
        reason TEXT,
        updated REAL NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_requests_state ON requests (state)",
    """
    CREATE TABLE IF NOT EXISTS notices (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        client TEXT NOT NULL,
        kind TEXT NOT NULL,
        text TEXT NOT NULL,
        at REAL NOT NULL,
        offered INTEGER NOT NULL DEFAULT 0,
        partly INTEGER NOT NULL DEFAULT 0,
        cleared REAL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS journal_meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS front_turns (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        client TEXT NOT NULL,
        brain TEXT NOT NULL,
        turn_id TEXT NOT NULL UNIQUE,
        at REAL NOT NULL,
        source TEXT NOT NULL DEFAULT 'spoken',
        user_text TEXT NOT NULL DEFAULT '',
        assistant_text TEXT NOT NULL DEFAULT '',
        delivery TEXT,
        tools TEXT NOT NULL DEFAULT ''
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_front_turns_scope ON front_turns (client, brain, seq)",
    """
    CREATE TABLE IF NOT EXISTS timers (
        id TEXT PRIMARY KEY,
        label TEXT NOT NULL DEFAULT '',
        due REAL NOT NULL,
        seconds INTEGER,
        clock TEXT,
        kind TEXT NOT NULL,
        task TEXT,
        set_at REAL NOT NULL,
        called INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS inbox_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        client TEXT NOT NULL,
        event TEXT NOT NULL,
        text TEXT NOT NULL,
        arrived REAL NOT NULL,
        source TEXT,
        delivered REAL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_inbox_items_open ON inbox_items (client, delivered)",
    """
    CREATE TABLE IF NOT EXISTS waits (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        client TEXT NOT NULL,
        conversation TEXT NOT NULL,
        kind TEXT NOT NULL,
        key TEXT NOT NULL,
        turn TEXT,
        tool TEXT NOT NULL DEFAULT '',
        summary TEXT NOT NULL DEFAULT '',
        at REAL NOT NULL,
        cleared REAL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_waits_open ON waits (client, cleared)",
    # One row per tool call of the main agent and turn, for the nightly reflection: an id Rook makes for the call (a
    # steered run's call has the same one on each turn), the tool's name and its command or file path (call_target),
    # never its other input and never its result. No event, client or log line carries it.
    """
    CREATE TABLE IF NOT EXISTS calls (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        turn TEXT NOT NULL,
        call TEXT NOT NULL,
        at REAL NOT NULL,
        tool TEXT NOT NULL,
        target TEXT,
        UNIQUE (turn, call)
    )
    """,
)
# Where each agent's harness puts a call's command or file path, by the tool name Rook's reader sees (each harness
# names its tools as Claude Code does) and the input keys it passes on. The first string found is the target. Only
# Bash holds a command; every other key holds a file or folder path. A search pattern, written content or edit text
# is never named here. Sources: Claude Code's tool schemas; agy_harness.claude_tool and NAMES (agy's own keys, with
# run_command's CommandLine copied to command); codex_harness._item_started; pi_harness.tool_use (Pi's own keys).
CALL_TARGETS = {
    "claude": {"Bash": ("command",), "Read": ("file_path",), "Write": ("file_path",), "Edit": ("file_path",),
               "MultiEdit": ("file_path",), "NotebookEdit": ("notebook_path",), "Glob": ("path",), "Grep": ("path",),
               "LS": ("path",)},
    "antigravity": {"Bash": ("command",), "Read": ("AbsolutePath", "Path"), "Write": ("Path", "TargetFile", "FilePath"),
                    "Edit": ("Path", "TargetFile", "FilePath"), "Grep": ("SearchPath",),
                    "Glob": ("SearchDirectory", "DirectoryPath")},
    "codex": {"Bash": ("command",), "Edit": ("file_path",), "Read": ("file_path",)},
    "pi": {"Bash": ("command",), "Read": ("path",), "Write": ("path",), "Edit": ("path",), "Grep": ("path",),
           "Glob": ("path",), "LS": ("path",)},
}
# Rook's sends to T3 threads: a row before each send and its outcome after, so a restart between them never sends
# twice blindly and never loses one silently. key is the send's clientRequestId, which T3 keys its receipt by. Rows
# keep ids, destinations, outcomes and one-line descriptions. brief keeps Rook's own framed handoff only until the
# send settles. digest is a hash of the sent text, never the text: a restart looks for it among the thread's messages.
# told is the outcome a notice already gave, so a notice is given once.
SEND_TABLES = (
    """
    CREATE TABLE IF NOT EXISTS audit_dispatches (
        id TEXT PRIMARY KEY, turn_id TEXT, at REAL, state TEXT, audit_turn TEXT, payload_json TEXT,
        front_note TEXT, front_note_delivered INTEGER NOT NULL DEFAULT 0
    )
    """,
    "CREATE INDEX IF NOT EXISTS audit_state ON audit_dispatches (state, at)",
    """
    CREATE TABLE IF NOT EXISTS sends (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        client TEXT NOT NULL,
        key TEXT NOT NULL,
        conversation TEXT NOT NULL DEFAULT '',
        turn TEXT,
        tool TEXT NOT NULL,
        machine TEXT,
        thread TEXT,
        project TEXT,
        work INTEGER,
        description TEXT NOT NULL DEFAULT '',
        digest TEXT,
        brief TEXT,
        at REAL NOT NULL,
        outcome TEXT,
        result TEXT,
        told TEXT,
        settled REAL,
        UNIQUE (client, key)
    )
    """,
)
# The session's events, for clients that attach, such as the owner's phone. A stored event is written in the same
# transaction as the change it describes, so it costs no extra commit, and goes to subscribers after that commit, in
# commit order. seq only grows: AUTOINCREMENT keeps the highest across pruning. A command from a device is admitted
# here, by its id and a fingerprint of its input, before it runs, so a retry never runs it twice.
EVENT_TABLES = (
    """
    CREATE TABLE IF NOT EXISTS events (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        at REAL NOT NULL,
        conversation TEXT NOT NULL DEFAULT '',
        kind TEXT NOT NULL,
        turn TEXT,
        client TEXT NOT NULL,
        body TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_events_at ON events (at)",
    """
    CREATE TABLE IF NOT EXISTS commands (
        device TEXT NOT NULL,
        id TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        kind TEXT NOT NULL,
        turn TEXT,
        status TEXT NOT NULL,
        result TEXT,
        at REAL NOT NULL,
        updated REAL NOT NULL,
        PRIMARY KEY (device, id)
    )
    """,
)
# The thread roster: one row per open, unsettled or recently active thread or agent, so a restart keeps it. watch.Roster
# owns its rules; the rows are only kept here.
ROSTER_TABLES = (
    """
    CREATE TABLE IF NOT EXISTS roster (
        orchestrator TEXT NOT NULL,
        machine TEXT NOT NULL,
        id TEXT NOT NULL,
        project TEXT NOT NULL DEFAULT '',
        title TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT '',
        settled INTEGER NOT NULL DEFAULT 0,
        snoozed INTEGER NOT NULL DEFAULT 0,
        updated_at REAL NOT NULL DEFAULT 0,
        scope TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (orchestrator, machine, id)
    )
    """,
)
ROSTER_COLUMNS = ("orchestrator", "machine", "id", "project", "title", "status", "settled", "snoozed", "updated_at", "scope")
# Turn notes, usage facts and the link from a queued item to the turn that told it. New tables only, so an older Rook
# ignores them after a rollback.
# turn_lines: a line for Rook that rides its next turn. owed, then carried by a turn, then settled once that turn's
# agent produced output. A turn that ends before its output, or a restart, makes a carried line owed again: a line may
# repeat, and is never lost. An unsettled line expires after NOTE_KEEP_SECONDS.
# usage: numbers only, one row per finished agent turn.
# item_turns: which queued item went into which turn, written at every hand-over, batch and ride-along, for relay.py
# why. Ids and times only, never the item's words.
# handoffs: the agent's own note to its next session, written inside a restart grant before a cold start Rook foresaw,
# bound to that stop's grant id. The next start reads it once, ahead of the replay, and marks it used.
LINE_TABLES = (
    """
    CREATE TABLE IF NOT EXISTS turn_lines (
        id TEXT PRIMARY KEY,
        text TEXT NOT NULL,
        source TEXT NOT NULL,
        made REAL NOT NULL,
        state TEXT NOT NULL,
        turn TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_turn_lines_state ON turn_lines (state)",
    """
    CREATE TABLE IF NOT EXISTS usage (
        turn TEXT PRIMARY KEY,
        at REAL NOT NULL,
        input INTEGER,
        cache_read INTEGER,
        cache_write INTEGER,
        output INTEGER,
        context INTEGER,
        idle REAL,
        first_output REAL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS item_turns (
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        turn TEXT NOT NULL,
        event TEXT NOT NULL,
        arrived REAL NOT NULL,
        item TEXT,
        machine TEXT,
        thread TEXT,
        at REAL NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_item_turns_thread ON item_turns (thread)",
    "CREATE INDEX IF NOT EXISTS idx_item_turns_turn ON item_turns (turn)",
    "CREATE TABLE IF NOT EXISTS handoffs (id TEXT PRIMARY KEY, stop_id TEXT, text TEXT NOT NULL, made REAL NOT NULL, "
    "used REAL)",
    # A recurring timer. rule is "every SECONDS" or "daily HH:MM" with an optional comma list of weekdays, read in the
    # wall clock of tz. Each occurrence becomes a one-shot timer row, r<id>.<count>, in the transaction that moves
    # next_due. An older Rook ignores this table, so after a rollback a recurring timer pauses and nothing breaks.
    """
    CREATE TABLE IF NOT EXISTS timer_repeats (
        id TEXT PRIMARY KEY,
        label TEXT NOT NULL DEFAULT '',
        kind TEXT NOT NULL,
        task TEXT,
        rule TEXT NOT NULL,
        tz TEXT NOT NULL DEFAULT '',
        next_due REAL NOT NULL,
        count INTEGER NOT NULL DEFAULT 0,
        made REAL NOT NULL,
        active INTEGER NOT NULL DEFAULT 1
    )
    """,
)
# One row per receipted job fire: a repeated (job, fire) is dropped. jobs.py writes it with the fire's inbox row.
JOB_FIRES = ("CREATE TABLE IF NOT EXISTS job_fires (job TEXT NOT NULL, fire TEXT NOT NULL, at REAL NOT NULL, "
             "PRIMARY KEY (job, fire))")
LINE_TABLES += (JOB_FIRES,)
# Hands-off mode: one row per night, the turns that ran in it, and the mailbox items a hands-off turn sent to. An item
# stays open: only the owner closes it, after the morning report. report_notice is the owed notice of the morning
# report, written in the same transaction that ends the night. New tables only, so an older Rook ignores them.
HANDSOFF_TABLES = (
    "CREATE TABLE IF NOT EXISTS handsoff (id TEXT PRIMARY KEY, started REAL NOT NULL, until REAL NOT NULL, ended REAL, "
    "goal TEXT NOT NULL, report_notice INTEGER)",
    "CREATE TABLE IF NOT EXISTS handsoff_turns (handsoff_id TEXT NOT NULL, turn TEXT NOT NULL, at REAL NOT NULL, "
    "PRIMARY KEY (handsoff_id, turn))",
    "CREATE TABLE IF NOT EXISTS handsoff_items (handsoff_id TEXT NOT NULL, item_id TEXT NOT NULL, turn TEXT, "
    "at REAL NOT NULL, PRIMARY KEY (handsoff_id, item_id))",
)
LINE_TABLES += HANDSOFF_TABLES
# promises: what Rook promised the owner about a work entry, from relay.py notify. A row closes only when the owner
# hears that entry's outcome, by the path that closes the entry. New table only, so an older Rook ignores it.
PROMISES = ("CREATE TABLE IF NOT EXISTS promises (id INTEGER PRIMARY KEY AUTOINCREMENT, work INTEGER NOT NULL, "
            "text TEXT NOT NULL, made REAL NOT NULL, closed REAL)")
LINE_TABLES += (PROMISES,)
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def zone(tz=""):
    """The time zone named tz, or this machine's own zone, read from TZ or /etc/localtime, for wall-clock rules."""
    from zoneinfo import ZoneInfo
    for name in (tz, os.environ.get("TZ", "").lstrip(":")):
        if name:
            try:
                return ZoneInfo(name)
            except (ValueError, OSError):
                pass
    try:
        with open("/etc/localtime", "rb") as file:
            return ZoneInfo.from_file(file)
    except (OSError, ValueError):
        from datetime import timezone
        return timezone.utc


def zone_name():
    """The name of this machine's zone, to store with a daily rule, or "" when only the file says it."""
    name = os.environ.get("TZ", "").lstrip(":")
    if not name:
        target = os.path.realpath("/etc/localtime")
        name = target.split("zoneinfo/", 1)[1] if "zoneinfo/" in target else ""
    try:
        zone_ok = bool(name) and zone(name).key == name
    except AttributeError:
        zone_ok = False
    return name if zone_ok else ""


def wall_time(day, hour, minute, tz):
    """The timestamp of HH:MM on a date in tz. A time a clock change skips moves to the next minute that exists. A
    time that happens twice is its first."""
    from datetime import datetime, timedelta, timezone
    naive = datetime(day.year, day.month, day.day, hour, minute)
    while True:
        aware = naive.replace(tzinfo=tz)
        if aware.astimezone(timezone.utc).astimezone(tz).replace(tzinfo=None) == naive:
            return aware.timestamp()
        naive += timedelta(minutes=1)


def repeat_due(rule, tz, after, last=None):
    """The first due time of rule later than after. An every rule counts whole periods on from last, its last due
    time, or from after for a new one. A daily rule finds the next allowed day's wall-clock time."""
    from datetime import datetime, timedelta
    kind, *rest = rule.split()
    if kind == "every":
        seconds = int(rest[0])
        if last is None:
            return after + seconds
        return last + seconds * (int(max(0.0, after - last) // seconds) + 1)
    hour, minute = map(int, rest[0].split(":"))
    days = set(rest[1].split(",")) if len(rest) > 1 else set(WEEKDAYS)
    zone_now = zone(tz)
    today = datetime.fromtimestamp(after, zone_now).date()
    for offset in range(9):
        day = today + timedelta(days=offset)
        if WEEKDAYS[day.weekday()] in days and (due := wall_time(day, hour, minute, zone_now)) > after:
            return due
    raise ValueError(f"no due time for {rule!r}")


@dataclass(frozen=True)
class TurnLine:
    """One turn note, as its row holds it."""
    id: str
    text: str
    source: str
    made: float
    state: str
    turn: str | None = None


def owed_lines(conn, now=None):
    """The owed turn lines on conn, oldest first, as TurnLine records. One older than NOTE_KEEP_SECONDS is never
    given. Rook reads them on a reader connection of its own, which never waits on the record's writer."""
    now = time.time() if now is None else now
    return [TurnLine(*row) for row in conn.execute(
        "SELECT id, text, source, made, state, turn FROM turn_lines WHERE state = 'owed' AND made >= ? "
        "ORDER BY made, id", (now - NOTE_KEEP_SECONDS,)).fetchall()]


def add_line(conn, text, source, made=None, line=None):
    """Insert one owed turn line on conn and return its id. It makes the table when an older Rook's open did not, so
    relay.py can leave a line for the next turn of any Rook. A blank text is refused. line is the id, when the caller
    already carries the line in a turn it sends before this write runs."""
    if not str(text).strip():
        raise ValueError("a turn line needs words")
    for statement in LINE_TABLES[:2]:
        conn.execute(statement)
    line = line or os.urandom(8).hex()
    conn.execute("INSERT INTO turn_lines (id, text, source, made, state) VALUES (?, ?, ?, ?, 'owed')",
                 (line, str(text).strip(), str(source or "unknown")[:80], time.time() if made is None else made))
    return line
def add_promise(conn, work, text, made=None):
    """Keep one promise on work entry work, on conn, and return its id. It makes the table when an older Rook's open
    did not. A blank text is refused."""
    if not str(text).strip():
        raise ValueError("a promise needs words")
    conn.execute(PROMISES)
    return conn.execute("INSERT INTO promises (work, text, made) VALUES (?, ?, ?)",
                        (int(work), str(text).strip(), time.time() if made is None else made)).lastrowid


def close_promises(conn, works, now=None):
    """Close open promises on works, on conn."""
    works = [int(work) for work in works]
    if not works:
        return
    conn.execute(PROMISES)
    conn.execute(f"UPDATE promises SET closed = ? WHERE closed IS NULL AND work IN ({','.join('?' * len(works))})",
                 (time.time() if now is None else now, *works))
EVENT_KEEP_SECONDS = 7 * 24 * 3600  # Events older than this are pruned at each start, a batch at a time.
COMMAND_KEEP_SECONDS = 24 * 3600  # A device's command row, kept long past any retry of it.
EVENT_PRUNE_BATCH = 500
IN_FLIGHT = ("hearing", "queued", "accepted", "handed", "working")  # A request in one of these states has no final outcome yet.
SNAPSHOT_EXCHANGES = 20  # A snapshot carries the requests in flight and this many of the latest others.
SEND_KEEP_SECONDS = 7 * 24 * 3600  # A settled send's row is dropped after this long.
SEND_RETRY_SECONDS = 24 * 3600  # Each start looks up an unsettled send for this long, then settles it as unknown.
BUSY_SECONDS = 0.25  # A write that waits longer for the file's lock fails, and Rook goes on without it.
# A notice the owner never heard stops being owed after this long, so nothing comes back forever: a build thread's
# restart note after a week, and a notice of a cut request or answer after a day.
NOTE_KEEP_SECONDS = 7 * 24 * 3600
CUT_KEEP_SECONDS = 24 * 3600


CLIENT = "desktop"  # This machine's Rook. A phone or a remote laptop would write rows as another client.


def _delivery_json(delivery):
    """Playback reports the state. Only a successful, unmuted completion can be played."""
    if delivery is None:
        return None
    for piece in delivery.get("pieces", ()):
        state = piece["state"]
        if state not in ("queued", "played", "muted", "failed", "cut"):
            raise ValueError(f"Unknown playback state {state!r}.")
        if state == "played" and (piece.get("error") is not None or piece.get("muted", False) is not False):
            raise ValueError("Muted or failed speech cannot count as played.")
    return json.dumps(delivery)


class Journal:
    def __init__(self, path=None, client=CLIENT):
        self.path, self.client = path, client  # client names this brain: the Rook that owns the session.
        self.conn = None
        self.file = None  # The database file, once open, for readers on their own connections.
        self.high = 0  # The highest committed event seq.
        self.on_event = None  # Called as on_event(seq, kind, data) after each commit, in commit order.
        self.pending = []  # Events of the open transaction, published after its commit.
        self.lock = threading.Lock()  # The event loop and the one worker thread share the connection.

    def open(self):
        """Check and migrate the file the mailbox's way, then keep one connection. Raise mailbox.Unavailable when
        the file is damaged, newer or unreadable: nothing here writes over such a file."""
        import mailbox  # Here, not at the top: relay.py imports this module on a handoff's path, and needs no mailbox.
        with mailbox._connect(self.path):
            pass
        conn = sqlite3.connect(str(mailbox._db_path(self.path)), timeout=BUSY_SECONDS, isolation_level=None,
                               check_same_thread=False)
        conn.row_factory = sqlite3.Row
        # A delivered inbox row keeps no words: the owner got them, and the row stays only to tell a repeat.
        conn.create_function("gone", 1, gone, deterministic=True)
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("BEGIN IMMEDIATE")
        try:
            # created says this open made the tables: the first start with a record, whose cuts are still in the log.
            self.created = not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'requests'"
                                            ).fetchone()
            for statement in TABLES + SEND_TABLES + EVENT_TABLES + ROSTER_TABLES + LINE_TABLES:
                conn.execute(statement)
            # brain names the Rook that owns a request, which recovers it at a restart; client is who sent it.
            if "brain" not in {row[1] for row in conn.execute("PRAGMA table_info(requests)")}:
                conn.execute("ALTER TABLE requests ADD COLUMN brain TEXT")
            for table in ("requests", "front_turns"):
                if "delivery" not in {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN delivery TEXT")
            conn.execute("UPDATE sends SET tool = 't3_thread_launch', project = thread, thread = NULL "
                         "WHERE tool = 'realtime_t3_launch' AND outcome IS NULL")
            high = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'events'").fetchone()
            self.high = high[0] if high else 0
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        self.conn = conn
        self.file = mailbox._db_path(self.path)
        return self

    def event(self, kind, data, turn=None, client=None):
        """Store an event in the open transaction. The caller holds the lock; the commit publishes it."""
        if turn and self.conn.execute("SELECT 1 FROM requests WHERE turn = ? AND source = 'realtime_audit'",
                                      (turn,)).fetchone():
            return
        cur = self.conn.execute(
            "INSERT INTO events (at, conversation, kind, turn, client, body) VALUES (?, coalesce((SELECT conversation "
            "FROM requests WHERE turn = ?), ''), ?, ?, ?, ?)",
            (time.time(), turn, kind, turn, client or self.client, json.dumps(data, separators=(",", ":"))))
        self.pending.append((cur.lastrowid, kind, data))

    def committed(self):
        """Commit the open transaction, then publish its events in order."""
        self.conn.execute("COMMIT")
        events, self.pending = self.pending, []
        for seq, kind, data in events:
            self.high = seq
            if self.on_event:
                try:
                    self.on_event(seq, kind, data)
                except Exception:  # A subscriber never breaks the record.
                    pass

    def rolled_back(self):
        self.pending = []
        self.conn.execute("ROLLBACK")

    @contextmanager
    def transaction(self):
        """One write transaction whose events publish after its commit. The caller holds the lock."""
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.rolled_back()
            raise
        self.committed()

    def write(self, sql, args=()):
        with self.lock:
            return self.conn.execute(sql, args)

    def read(self, sql, args=()):
        with self.lock:
            return self.conn.execute(sql, args).fetchall()

    def accept(self, turn, conversation, source, text, at=None, tools_known=True, inbox_ids=(), client=None):
        """The row of a request Rook accepted, written before the request goes to the agent. It is the one write
        on the hot path, so it alone waits for the disk (synchronous FULL): a power loss cannot drop it.
        tools_known says the agent's harness marks a tool before the tool can run. When inbox_ids are given, those
        kept inbox rows are marked delivered in the same transaction so a crash cannot deliver them twice."""
        now = time.time() if at is None else at
        with self.lock:
            self.conn.execute("PRAGMA synchronous = FULL")
            try:
                self.conn.execute("BEGIN IMMEDIATE")
                try:
                    sender = client or self.client
                    added = self.conn.execute(
                        "INSERT OR IGNORE INTO requests (turn, conversation, client, brain, source, text, at, state, "
                        "updated, tools_known) VALUES (?, ?, ?, ?, ?, ?, ?, 'accepted', ?, ?)",
                        (turn, conversation, sender, self.client, source or "unknown", text, now, now,
                         int(tools_known))).rowcount
                    if added:
                        self.event("request", {"turn": turn, "state": "accepted", "text": text,
                                               "source": source or "unknown", "client": sender, "at": now}, turn, sender)
                    else:  # A device's command admitted it as queued: it reached the agent now.
                        self.conn.execute("UPDATE requests SET state = 'accepted', updated = ? WHERE turn = ? AND "
                                          "state = 'queued'", (now, turn))
                    for inbox_id in inbox_ids:
                        self.conn.execute(
                            "UPDATE inbox_items SET delivered = ?, text = gone(text) WHERE id = ? AND delivered IS NULL",
                            (now, inbox_id))
                    self.committed()
                except BaseException:
                    self.rolled_back()
                    raise
            finally:
                self.conn.execute("PRAGMA synchronous = NORMAL")

    def handed(self, turn):
        self.write("UPDATE requests SET state = 'handed', updated = ? WHERE turn = ? AND state = 'accepted'",
                   (time.time(), turn))

    def tools(self, turn, names):
        """A tool call started in this turn: its names, never its inputs."""
        self.write("UPDATE requests SET tools = trim(tools || ',' || ?, ','), updated = ?, state = CASE WHEN "
                   "state IN ('accepted', 'handed') THEN 'working' ELSE state END WHERE turn = ?",
                   (",".join(names), time.time(), turn))

    def calls(self, turn, calls):
        """Tool calls of one agent message in this turn, as (call id, tool, target), in one commit. A call id the
        turn has already is the same call told again, and is skipped."""
        now = time.time()
        with self.lock, self.transaction():
            self.conn.executemany("INSERT OR IGNORE INTO calls (turn, call, at, tool, target) VALUES (?, ?, ?, ?, ?)",
                                  [(turn, call, now, tool, target) for call, tool, target in calls])

    def draft(self, turn, text):
        """The answer as it streams, at most once a second from Rook. It may be commentary before a tool call."""
        self.write("UPDATE requests SET answer = ?, draft = 1, updated = ? WHERE turn = ? AND draft != 0 OR "
                   "turn = ? AND answer IS NULL", (text, time.time(), turn, turn))

    def answer(self, turns, text):
        """The final answer of these turns, each with its outcome event in the same transaction."""
        for turn in turns:
            with self.lock, self.transaction():
                if self.conn.execute("UPDATE requests SET answer = ?, draft = 0, updated = ?, state = CASE WHEN state "
                                     "IN ('closed', 'interrupted', 'empty') THEN state ELSE 'answered' END WHERE turn = ?",
                                     (text, time.time(), turn)).rowcount:
                    state = self.conn.execute("SELECT state FROM requests WHERE turn = ?", (turn,)).fetchone()[0]
                    self.event("request", {"turn": turn, "state": state, "answer": text}, turn)

    def speech(self, turn, state, heard=None, unheard=None):
        """Speech of the turn's answer: started, ended, or cut, with what the owner heard and did not hear."""
        self.write("UPDATE requests SET speech = ?, heard = coalesce(?, heard), unheard = coalesce(?, unheard), "
                   "updated = ? WHERE turn = ?", (state, heard, unheard, time.time(), turn))

    def close(self, turns, state="closed", reason=None):
        """These turns owe the owner nothing more: answered and heard, or interrupted by Stop or an agent error. A client
        already has an answered turn's outcome, so only a turn that ends without an answer gets an event."""
        for turn in turns:
            with self.lock, self.transaction():
                was = self.conn.execute("SELECT state FROM requests WHERE turn = ?", (turn,)).fetchone()
                if was and was[0] not in ENDED:
                    self.conn.execute("UPDATE requests SET state = ?, reason = ?, updated = ? WHERE turn = ?",
                                      (state, reason, time.time(), turn))
                    if was[0] != "answered":
                        self.event("request", {"turn": turn, "state": state}, turn)
                self.release_lines(turn)  # A line its agent never answered with output is owed again.

    def settle_start(self, conversation, notes, describe, cuts=(), describe_wait=None):
        """At a start, in one transaction: each restart note becomes an owed notice, once, and each open row of an
        earlier conversation of this client becomes the notice describe(row) gives, if any, and ends as interrupted
        by the restart. Any leftover waiting card or held background command from an earlier conversation becomes
        the notice describe_wait(row) gives and is cleared. Another client's rows are its own. cuts, (time, text),
        become cut notices too: on the first start with a record, they are what the turn log says the last stop cut.
        Last, notices past their age bound and old settled rows are dropped."""
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                for at, text in notes:
                    if not self.conn.execute("SELECT 1 FROM notices WHERE client = ? AND kind = 'note' AND at = ? AND "
                                             "text = ?", (self.client, at, text)).fetchone():
                        self.owed_notice("note", text, at)
                # This brain recovers every request it owned, whoever sent it: a phone's request too.
                rows = self.conn.execute("SELECT * FROM requests WHERE state NOT IN ('closed', 'interrupted', 'empty') "
                                         "AND conversation != ? AND coalesce(brain, client) = ? ORDER BY seq",
                                         (conversation, self.client)).fetchall()
                for at, text in cuts:
                    self.owed_notice("cut", text, at)
                for row in rows:
                    if found := describe(row):
                        self.owed_notice("cut", found[1], found[0])
                    self.conn.execute("UPDATE requests SET state = 'interrupted', reason = 'restart', updated = ? "
                                      "WHERE seq = ?", (time.time(), row["seq"]))
                    self.event("request", {"turn": row["turn"], "state": "interrupted"}, row["turn"])
                now = time.time()
                open_waits = self.conn.execute(
                    "SELECT * FROM waits WHERE cleared IS NULL AND conversation != ? AND client = ? ORDER BY id",
                    (conversation, self.client)).fetchall()
                for row in open_waits:
                    if describe_wait and (found := describe_wait(row)):
                        self.owed_notice("cut", found[1], found[0])
                    self.conn.execute("UPDATE waits SET cleared = ? WHERE id = ?", (now, row["id"]))
                    if row["kind"] == "card":
                        self.event("card", {"id": row["key"], "state": "resolved"}, row["turn"])
                self.conn.execute("UPDATE notices SET cleared = ? WHERE cleared IS NULL AND client = ? AND (kind = "
                                  "'note' AND at < ? OR kind = 'cut' AND at < ?)",
                                  (now, self.client, now - NOTE_KEEP_SECONDS, now - CUT_KEEP_SECONDS))
                self.conn.execute("DELETE FROM inbox_items WHERE client = ? AND delivered IS NOT NULL AND delivered < ?",
                                  (self.client, now - NOTE_KEEP_SECONDS))
                self.conn.execute("DELETE FROM waits WHERE client = ? AND cleared IS NOT NULL AND cleared < ?",
                                  (self.client, now - NOTE_KEEP_SECONDS))
                # A line a turn of the last run carried and never settled is owed again: the agent may not have read it.
                self.conn.execute("UPDATE turn_lines SET state = 'owed', turn = NULL WHERE state = 'carried'")
                self.conn.execute("DELETE FROM turn_lines WHERE state IN ('settled', 'expired') AND made < ?",
                                  (now - NOTE_KEEP_SECONDS,))
                self.conn.execute("DELETE FROM usage WHERE at < ?", (now - NOTE_KEEP_SECONDS,))
                self.conn.execute("DELETE FROM item_turns WHERE at < ?", (now - NOTE_KEEP_SECONDS,))
                self.conn.execute("DELETE FROM handoffs WHERE made < ?", (now - NOTE_KEEP_SECONDS,))
                self.committed()
            except BaseException:
                self.rolled_back()
                raise

    def add_turn_line(self, text, source, line=None):
        """Leave one line for Rook's next turn. Return its id."""
        with self.lock, self.transaction():
            return add_line(self.conn, text, source, line=line)

    def open_promises(self, works):
        """The open promises on these work entries, oldest first, as (id, work, text, made) rows."""
        works = [int(work) for work in works]
        return [tuple(row) for row in self.read(
            f"SELECT id, work, text, made FROM promises WHERE closed IS NULL AND work IN ({','.join('?' * len(works))}) "
            "ORDER BY made, id", works)] if works else []

    def close_promises(self, works, now=None):
        """The owner heard the outcome of these work entries: their open promises close."""
        works = [int(work) for work in works]
        if works:
            with self.lock, self.transaction():
                self.conn.execute(f"UPDATE promises SET closed = ? WHERE closed IS NULL AND work IN "
                                  f"({','.join('?' * len(works))})", (time.time() if now is None else now, *works))

    def save_handoff(self, stop_id, text, made=None):
        """Keep the agent's handoff for the start after the stop stop_id. Return its id."""
        handoff = os.urandom(8).hex()
        with self.lock, self.transaction():
            self.conn.execute("INSERT INTO handoffs (id, stop_id, text, made) VALUES (?, ?, ?, ?)",
                              (handoff, stop_id, text, time.time() if made is None else made))
        return handoff

    def take_handoff(self, stop_id=None, now=None):
        """The newest unused handoff for the stop stop_id, or of any stop with None, once: it is marked used. "" when
        there is none. One older than NOTE_KEEP_SECONDS is never given."""
        now = time.time() if now is None else now
        with self.lock, self.transaction():
            row = self.conn.execute("SELECT id, text FROM handoffs WHERE used IS NULL AND made >= ? AND (? IS NULL OR "
                                    "stop_id = ?) ORDER BY made DESC LIMIT 1",
                                    (now - NOTE_KEEP_SECONDS, stop_id, stop_id)).fetchone()
            if row is None:
                return ""
            self.conn.execute("UPDATE handoffs SET used = ? WHERE id = ?", (now, row["id"]))
            return row["text"]

    def owed_turn_lines(self, now=None):
        """The owed turn lines, as owed_lines gives them, on the record's own connection."""
        with self.lock:
            return owed_lines(self.conn, now)

    def take_turn_lines(self, turn, ids, now=None):
        """The turn carried these lines: each still owed is now carried by it. Unsettled lines past their age
        bound expire here too. Return how many it took."""
        now = time.time() if now is None else now
        with self.lock, self.transaction():
            self.conn.execute("UPDATE turn_lines SET state = 'expired' WHERE state IN ('owed', 'carried') AND made < ?",
                              (now - NOTE_KEEP_SECONDS,))
            return sum(self.conn.execute("UPDATE turn_lines SET state = 'carried', turn = ? WHERE id = ? AND "
                                         "state = 'owed'", (turn, line)).rowcount for line in ids)

    def settle_turn_lines(self, turns):
        """The agent produced output in these turns, so the lines they carried reached it."""
        with self.lock, self.transaction():
            for turn in turns:
                self.conn.execute("UPDATE turn_lines SET state = 'settled' WHERE turn = ? AND state = 'carried'",
                                  (turn,))

    def release_lines(self, turn):
        """In the open transaction: the lines this turn carried and never settled are owed again. close() runs it for
        every turn it ends, so a turn cut before its agent's output gives its lines to a later turn."""
        self.conn.execute("UPDATE turn_lines SET state = 'owed', turn = NULL WHERE turn = ? AND state = 'carried'",
                          (turn,))

    def record_usage(self, turn, numbers, at=None):
        """One finished turn's usage.TurnUsage. Numbers only."""
        self.write("INSERT OR REPLACE INTO usage (turn, at, input, cache_read, cache_write, output, context, idle, "
                   "first_output) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (turn, time.time() if at is None else at, numbers.input_tokens, numbers.cache_read,
                    numbers.cache_write, numbers.output_tokens, numbers.context_size, numbers.idle_seconds,
                    numbers.first_output_seconds))

    def latest_usage(self):
        """The last turn's usage row, or None."""
        rows = self.read("SELECT * FROM usage ORDER BY at DESC LIMIT 1")
        return dict(rows[0]) if rows else None

    def link_items(self, turn, items, at=None):
        """Which queued items went into this turn: (event, arrived, mailbox item id, machine, thread) each."""
        now = time.time() if at is None else at
        with self.lock, self.transaction():
            self.conn.executemany("INSERT INTO item_turns (turn, event, arrived, item, machine, thread, at) VALUES "
                                  "(?, ?, ?, ?, ?, ?, ?)", [(turn, *item, now) for item in items])

    def owed_notice(self, kind, text, at):
        """Insert an owed notice and its event in the open transaction. A client learns of it, not its words."""
        notice = self.conn.execute("INSERT INTO notices (client, kind, text, at) VALUES (?, ?, ?, ?)",
                                   (self.client, kind, text, at)).lastrowid
        self.event("notice", {"id": notice, "kind": kind, "state": "owed"})
        return notice

    def notice(self, kind, text, at=None):
        with self.lock, self.transaction():
            self.owed_notice(kind, text, time.time() if at is None else at)

    def notices(self, offered=False):
        """The notices the owner is still owed, oldest first. offered limits them to those a turn already carried. A
        morning report reads its night's ledger again, so a turn that ran on past the end is in it too. The text
        written at the end stays when the night's row is gone."""
        with self.lock:
            rows = [dict(row) for row in self.conn.execute(
                "SELECT * FROM notices WHERE cleared IS NULL AND client = ?" + (" AND offered > 0" if offered else "")
                + " ORDER BY at, id", (self.client,)).fetchall()]
            for row in rows:
                night = row["kind"] == "handsoff" and self.conn.execute(
                    "SELECT id FROM handsoff WHERE report_notice = ?", (row["id"],)).fetchone()
                if night:
                    row["text"] = handsoff_ledger(self.conn, night["id"], morning=True)
        return rows

    def offered(self, ids):
        for notice in ids:
            self.write("UPDATE notices SET offered = offered + 1 WHERE id = ?", (notice,))

    def partly(self, ids):
        """Speech of the turn that carried these notices started. The owner may have heard part of them."""
        for notice in ids:
            self.write("UPDATE notices SET partly = 1 WHERE id = ?", (notice,))

    def clear(self, ids):
        """The owner heard these notices to the end of the turn that carried them."""
        for notice in ids:
            with self.lock, self.transaction():
                if self.conn.execute("UPDATE notices SET cleared = ? WHERE id = ? AND cleared IS NULL",
                                     (time.time(), notice)).rowcount:
                    self.event("notice", {"id": notice, "state": "cleared"})

    def _timer_row(self, row):
        timer = {
            "id": row["id"], "label": row["label"], "due": row["due"],
            "seconds": row["seconds"], "clock": row["clock"],
            "kind": row["kind"], "task": row["task"], "set_at": row["set_at"],
        }
        if row["called"]:
            timer["call"] = True
        return timer

    def import_timers(self, timers, next_id):
        """Import the timers of a legacy timers.json, as a Rook without this store wrote it, in one transaction. It
        runs whenever the file exists, so timers set during a rollback come back after a redeploy. A timer already
        stored, by its label, due time and time set, is skipped, and one whose id is taken gets a new id. Return the
        number of entries that could not be read, which are skipped."""
        skipped = 0
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                row = self.conn.execute("SELECT value FROM journal_meta WHERE key = 'timer_next'").fetchone()
                ids = {r["id"] for r in self.conn.execute("SELECT id FROM timers")}
                max_next = max([int(row["value"]) if row else 1, int(next_id or 1)]
                               + [int(i) + 1 for i in ids if i.isdigit()])
                for timer in timers:
                    try:
                        due = float(timer["due"])
                        label = str(timer.get("label") or "")
                        set_at = float(timer.get("set_at") or due)
                        values = (label, due, int(timer["seconds"]) if timer.get("seconds") is not None else None,
                                  timer.get("clock") or None,
                                  timer.get("kind") or ("task" if timer.get("task") else "announce"),
                                  timer.get("task") or None, set_at, 1 if timer.get("call") else 0)
                    except (KeyError, TypeError, ValueError):
                        skipped += 1
                        continue
                    if self.conn.execute("SELECT 1 FROM timers WHERE label = ? AND due = ? AND set_at = ?",
                                         (label, due, set_at)).fetchone():
                        continue
                    tid = str(timer.get("id"))
                    if tid in ids or not tid.isdigit():
                        tid = str(max_next)
                    max_next = max(max_next, int(tid) + 1)
                    ids.add(tid)
                    self.conn.execute("INSERT INTO timers (id, label, due, seconds, clock, kind, task, set_at, called) "
                                      "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (tid, *values))
                self.conn.execute("INSERT OR REPLACE INTO journal_meta (key, value) VALUES ('timer_next', ?)",
                                  (str(max_next),))
                self.conn.execute("COMMIT")
                return skipped
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise

    def load_timers(self):
        """Return (timers, next_id) from the database, ordered by due time."""
        with self.lock:
            rows = self.conn.execute("SELECT * FROM timers ORDER BY due, id").fetchall()
            meta = self.conn.execute("SELECT value FROM journal_meta WHERE key = 'timer_next'").fetchone()
        timers = [self._timer_row(row) for row in rows]
        next_id = int(meta["value"]) if meta else 1
        next_id = max([next_id] + [int(t["id"]) + 1 for t in timers if str(t.get("id")).isdigit()])
        return timers, next_id

    def save_timer(self, timer, next_id=None):
        """Store or update one timer and advance timer_next in one transaction."""
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                self.conn.execute(
                    "INSERT OR REPLACE INTO timers (id, label, due, seconds, clock, kind, task, set_at, called) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (str(timer["id"]), str(timer.get("label") or ""), float(timer["due"]),
                     int(timer["seconds"]) if timer.get("seconds") is not None else None,
                     timer.get("clock") or None,
                     timer.get("kind") or ("task" if timer.get("task") else "announce"),
                     timer.get("task") or None,
                     float(timer.get("set_at", timer["due"])),
                     1 if timer.get("call") else 0))
                if next_id is not None:
                    self.conn.execute("INSERT OR REPLACE INTO journal_meta (key, value) VALUES ('timer_next', ?)",
                                      (str(int(next_id)),))
                self.conn.execute("COMMIT")
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise

    def delete_timer(self, timer_id):
        self.write("DELETE FROM timers WHERE id = ?", (str(timer_id),))

    def clear_timers(self):
        self.write("DELETE FROM timers")

    def delete_timers(self, ids):
        with self.lock, self.transaction():
            for timer_id in ids:
                self.conn.execute("DELETE FROM timers WHERE id = ?", (str(timer_id),))

    def mark_timer_call(self, timer_id):
        self.write("UPDATE timers SET called = 1 WHERE id = ?", (str(timer_id),))

    def handsoff_start(self, night, started, until, goal):
        """Open a hands-off night, or move the end of the open one. A new goal replaces the old one, and none keeps it."""
        self.write("INSERT INTO handsoff (id, started, until, goal) VALUES (?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET "
                   "until = excluded.until, goal = CASE excluded.goal WHEN '' THEN goal ELSE excluded.goal END",
                   (night, started, until, goal))

    def handsoff_turn(self, night, turn, at=None):
        """A turn that started in the night's hands-off mode."""
        self.write("INSERT OR IGNORE INTO handsoff_turns (handsoff_id, turn, at) VALUES (?, ?, ?)",
                   (night, turn, time.time() if at is None else at))

    def handsoff_items(self, night, turn, machine, thread, at=None):
        """Mark the open mailbox items of a thread that a hands-off turn answered as answered by Rook. They stay open."""
        self.write("INSERT OR IGNORE INTO handsoff_items (handsoff_id, item_id, turn, at) SELECT ?, id, ?, ? FROM items "
                   "WHERE state = 'open' AND machine = ? AND thread = ?",
                   (night, turn, time.time() if at is None else at, machine, thread))

    def handsoff_end(self, night, now=None):
        """End the night and owe the morning report, in one transaction, and return the notice's id. A night already
        ended returns its notice again, so a retry after a lost answer writes no second report."""
        now = time.time() if now is None else now
        with self.lock, self.transaction():
            row = self.conn.execute("SELECT report_notice FROM handsoff WHERE id = ?", (night,)).fetchone()
            if row and row["report_notice"]:
                return row["report_notice"]
            self.conn.execute("UPDATE handsoff SET ended = coalesce(ended, ?) WHERE id = ?", (now, night))
            notice = self.owed_notice("handsoff", handsoff_ledger(self.conn, night, morning=True), now)
            self.conn.execute("UPDATE handsoff SET report_notice = ? WHERE id = ?", (notice, night))
        return notice

    def morning_owed(self):
        """The ids of the morning reports the owner has not heard yet."""
        return [row["id"] for row in self.read("SELECT id FROM notices WHERE cleared IS NULL AND client = ? AND "
                                               "kind = 'handsoff'", (self.client,))]

    def handsoff_facts(self):
        """The open mailbox items, and when Rook last sent to each thread, for the hands-off wake."""
        items = [dict(row) for row in self.read("SELECT id, kind, summary, machine, thread, created FROM items WHERE "
                                                "state = 'open' ORDER BY created, id")]
        sent = {(row["machine"], row["thread"]): row["at"] for row in self.read(
            "SELECT machine, thread, max(at) AS at FROM sends WHERE client = ? AND thread IS NOT NULL GROUP BY machine, "
            "thread", (self.client,))}
        return {"items": items, "sent": sent}

    def load_repeats(self):
        """The active recurring timers, as dicts, by next due time."""
        return [dict(row) for row in self.read("SELECT * FROM timer_repeats WHERE active = 1 ORDER BY next_due, id")]

    def add_repeat(self, label, kind, task, rule, tz, now=None):
        """Store a new recurring timer, with its first due time and the next free id r<n>, and return it."""
        now = time.time() if now is None else now
        with self.lock, self.transaction():
            taken = [int(row[0][1:]) for row in self.conn.execute("SELECT id FROM timer_repeats")
                     if row[0][1:].isdigit()]
            repeat = {"id": f"r{max(taken, default=0) + 1}", "label": label, "kind": kind, "task": task,
                      "rule": rule, "tz": tz, "next_due": repeat_due(rule, tz, now), "count": 0, "made": now,
                      "active": 1}
            self.conn.execute("INSERT INTO timer_repeats (id, label, kind, task, rule, tz, next_due, count, made, "
                              "active) VALUES (:id, :label, :kind, :task, :rule, :tz, :next_due, :count, :made, "
                              ":active)", repeat)
        return repeat

    def cancel_repeat(self, repeat_id):
        """Stop a recurring timer. Its occurrences already queued stay. Return whether one was active."""
        with self.lock:
            return bool(self.conn.execute("UPDATE timer_repeats SET active = 0 WHERE id = ? AND active = 1",
                                          (str(repeat_id),)).rowcount)

    def fire_repeat(self, repeat_id, due, now=None):
        """Queue the occurrence of a recurring timer that came due at due, as a one-shot timer row r<id>.<count>, and
        move next_due past now, in one transaction. Runs missed while Rook was down make one occurrence. A call for a
        due time already moved on, such as a retry of a write that landed late, queues nothing again. Return
        {"repeat": row, "timer": the occurrence's timer or None}, or None when the repeat is gone or stopped."""
        now = time.time() if now is None else now
        with self.lock, self.transaction():
            row = self.conn.execute("SELECT * FROM timer_repeats WHERE id = ? AND active = 1",
                                    (str(repeat_id),)).fetchone()
            if row is None:
                return None
            if row["next_due"] == due:
                count = row["count"] + 1
                timer_id = f"{row['id']}.{count}"
                rule = row["rule"].split()
                self.conn.execute(
                    "INSERT OR IGNORE INTO timers (id, label, due, seconds, clock, kind, task, set_at, called) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)",
                    (timer_id, row["label"], due, int(rule[1]) if rule[0] == "every" else None,
                     rule[1] if rule[0] == "daily" else None, row["kind"], row["task"], row["made"]))
                self.conn.execute("UPDATE timer_repeats SET next_due = ?, count = ? WHERE id = ?",
                                  (repeat_due(row["rule"], row["tz"], max(now, due), due), count, row["id"]))
                row = self.conn.execute("SELECT * FROM timer_repeats WHERE id = ?", (row["id"],)).fetchone()
            timer = self.conn.execute("SELECT * FROM timers WHERE id = ?",
                                      (f"{row['id']}.{row['count']}",)).fetchone()
        return {"repeat": dict(row), "timer": self._timer_row(timer) if timer else None}

    def fire_task_timer(self, timer_id, event, text, arrived):
        """Remove a due task timer and insert its kept inbox entry in one transaction. Return the inbox row id. The
        row names its timer, so a second call after a write that landed late returns the same row: "given" when it
        was delivered already, and False only when neither the timer nor its row is in the store."""
        marker = json.dumps({"timer": str(timer_id)})
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                cur = self.conn.execute("DELETE FROM timers WHERE id = ?", (str(timer_id),))
                if cur.rowcount == 0:
                    row = self.conn.execute("SELECT id, delivered FROM inbox_items WHERE client = ? AND event = ? "
                                            "AND source = ? ORDER BY id DESC", (self.client, event, marker)).fetchone()
                    self.conn.execute("ROLLBACK")
                    return False if row is None else row["id"] if row["delivered"] is None else "given"
                inserted = self.conn.execute(
                    "INSERT INTO inbox_items (client, event, text, arrived, source) VALUES (?, ?, ?, ?, ?)",
                    (self.client, event, text, float(arrived), marker))
                inbox_id = inserted.lastrowid
                self.conn.execute("COMMIT")
                return inbox_id
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise

    def import_inbox(self, entries):
        """Import the kept entries of a legacy inbox.json in one transaction, whenever the file exists. An entry
        already stored, by its event, text and arrival time, is skipped. Return the number that could not be read."""
        skipped = 0
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                for entry in entries:
                    try:
                        event, text, arrived = str(entry["event"]), str(entry["text"]), float(entry["arrived"])
                        source = json.dumps(entry["source"]) if "source" in entry else None
                    except (KeyError, TypeError, ValueError):
                        skipped += 1
                        continue
                    if not self.conn.execute("SELECT 1 FROM inbox_items WHERE client = ? AND event = ? AND arrived = ? "
                                             "AND text IN (?, ?)", (self.client, event, arrived, text,
                                                                    gone(text))).fetchone():
                        self.conn.execute("INSERT INTO inbox_items (client, event, text, arrived, source) VALUES "
                                          "(?, ?, ?, ?, ?)", (self.client, event, text, arrived, source))
                self.conn.execute("COMMIT")
                return skipped
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise

    def load_inbox(self):
        """Return undelivered kept inbox entries for this client, oldest first."""
        rows = self.read("SELECT * FROM inbox_items WHERE client = ? AND delivered IS NULL ORDER BY id",
                         (self.client,))
        entries = []
        for row in rows:
            item = {"id": row["id"], "event": row["event"], "text": row["text"], "arrived": row["arrived"]}
            if row["source"] is not None and row["event"] == "inbox":  # A task timer's row names only its timer.
                try:
                    parsed = json.loads(row["source"])
                    if isinstance(parsed, dict):
                        item["source"] = parsed
                except ValueError:
                    pass
            entries.append(item)
        return entries

    def add_inbox(self, event, text, arrived, source=None):
        """Insert one kept inbox item and return its row id."""
        raw_source = json.dumps(source) if source is not None else None
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO inbox_items (client, event, text, arrived, source) VALUES (?, ?, ?, ?, ?)",
                (self.client, event, text, float(arrived), raw_source))
            return cur.lastrowid

    def deliver_inbox(self, ids):
        """Mark these kept inbox rows delivered."""
        now = time.time()
        with self.lock:
            for row_id in ids:
                self.conn.execute(
                    "UPDATE inbox_items SET delivered = ?, text = gone(text) WHERE id = ? AND delivered IS NULL",
                    (now, row_id))

    def take_startup_notes(self):
        """Mark and return (arrived, text) for undelivered startup notes of this client, oldest first."""
        now = time.time()
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                rows = self.conn.execute(
                    "SELECT id, arrived, text FROM inbox_items WHERE client = ? AND event = 'startup' "
                    "AND delivered IS NULL ORDER BY id", (self.client,)).fetchall()
                for row in rows:
                    self.conn.execute("UPDATE inbox_items SET delivered = ?, text = gone(text) WHERE id = ?",
                                      (now, row["id"]))
                self.conn.execute("COMMIT")
                return [(row["arrived"], row["text"]) for row in rows]
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise

    def set_wait(self, conversation, kind, key, turn, tool, summary, at=None, announce=True):
        """Record a waiting permission card or held background command. Never store raw tool inputs. A card that waits
        behind the one shown is recorded with announce False: clients hear of it in card_shown, when it shows."""
        now = time.time() if at is None else at
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                self.conn.execute(
                    "UPDATE waits SET cleared = ? WHERE client = ? AND kind = ? AND key = ? AND cleared IS NULL",
                    (now, self.client, kind, key or ""))
                self.conn.execute(
                    "INSERT INTO waits (client, conversation, kind, key, turn, tool, summary, at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (self.client, conversation, kind, key or "", turn, tool or "", summary or "", now))
                if kind == "card" and announce:  # Its summary, never the tool's input: the phone gets the rest live.
                    self.event("card", card_event(key or "", turn, tool, summary), turn)
                self.committed()
            except BaseException:
                self.rolled_back()
                raise

    def card_shown(self, key):
        """A waiting card has come to the front: clients hear of it now, from its record."""
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                row = self.conn.execute("SELECT turn, tool, summary FROM waits WHERE client = ? AND kind = 'card' "
                                        "AND key = ? AND cleared IS NULL", (self.client, key)).fetchone()
                if row:
                    self.event("card", card_event(key, row["turn"], row["tool"], row["summary"]), row["turn"])
                self.committed()
            except BaseException:
                self.rolled_back()
                raise

    def clear_wait(self, key=None, turn=None, kind=None, turns=None):
        """Clear matching open waiting cards or held commands for this client."""
        now = time.time()
        clauses = ["client = ?", "cleared IS NULL"]
        params = [now, self.client]
        if key is not None:
            clauses.append("key = ?")
            params.append(key)
        if turn is not None:
            clauses.append("turn = ?")
            params.append(turn)
        if kind is not None:
            clauses.append("kind = ?")
            params.append(kind)
        if turns is not None:
            turn_list = [t for t in turns if t]
            if not turn_list:
                return
            clauses.append(f"turn IN ({','.join('?' for _ in turn_list)})")
            params.extend(turn_list)
        where = " AND ".join(clauses)
        with self.lock, self.transaction():
            cards = self.conn.execute(f"SELECT key, turn FROM waits WHERE kind = 'card' AND {where}",
                                      tuple(params[1:])).fetchall()
            self.conn.execute(f"UPDATE waits SET cleared = ? WHERE {where}", tuple(params))
            for card in cards:
                self.event("card", {"id": card["key"], "state": "resolved"}, card["turn"])

    def lists_changed(self, name):
        """The work list or the mailbox changed: a client reads it again."""
        with self.lock, self.transaction():
            self.event("lists", {"list": name})

    def admit(self, device, command_id, fingerprint, kind, turn=None, conversation="", text=None, source="typed"):
        """Admit a device's command durably before it runs, in one transaction. An ask inserts its request row as
        queued; a speak inserts its row as hearing with no text yet. Return (status, turn, row): "accepted" for a
        new command, "duplicate" for the same id and input, with the command row, or "conflict" for other input."""
        now = time.time()
        with self.lock, self.transaction():
            row = self.conn.execute("SELECT * FROM commands WHERE device = ? AND id = ?", (device, command_id)).fetchone()
            if row:
                return ("duplicate" if row["fingerprint"] == fingerprint else "conflict"), row["turn"], dict(row)
            if kind == "speak" and self.conn.execute(
                    "SELECT 1 FROM requests WHERE client = ? AND state = 'hearing' LIMIT 1", (device,)).fetchone():
                return "busy", None, None
            self.conn.execute("INSERT INTO commands (device, id, fingerprint, kind, turn, status, at, updated) VALUES "
                              "(?, ?, ?, ?, ?, 'admitted', ?, ?)", (device, command_id, fingerprint, kind, turn, now, now))
            if kind == "ask":
                self.conn.execute(
                    "INSERT INTO requests (turn, conversation, client, brain, source, text, at, state, updated, "
                    "tools_known) VALUES (?, ?, ?, ?, ?, ?, ?, 'queued', ?, 1)",
                    (turn, conversation, device, self.client, source, text, now, now))
                self.event("request", {"turn": turn, "state": "queued", "text": text, "source": source,
                                       "client": device, "at": now}, turn, device)
            elif kind == "speak":
                self.conn.execute(
                    "INSERT INTO requests (turn, conversation, client, brain, source, text, at, state, updated, "
                    "tools_known) VALUES (?, ?, ?, ?, ?, '', ?, 'hearing', ?, 1)",
                    (turn, conversation, device, self.client, source or "spoken", now, now))
                self.event("request", {"turn": turn, "state": "hearing", "text": "", "source": source or "spoken",
                                       "client": device, "at": now}, turn, device)
        return "accepted", turn, None

    def heard(self, turn, text):
        """A phone recording produced words: store its text, move from hearing to queued, and emit its event."""
        now = time.time()
        with self.lock, self.transaction():
            changed = self.conn.execute(
                "UPDATE requests SET text = ?, state = 'queued', updated = ? WHERE turn = ? AND state = 'hearing'",
                (text, now, turn)).rowcount
            if not changed:
                return False
            row = self.conn.execute("SELECT source, client, at FROM requests WHERE turn = ?", (turn,)).fetchone()
            self.event("request", {"turn": turn, "state": "queued", "text": text, "source": row["source"],
                                   "client": row["client"], "at": row["at"]}, turn, row["client"])
            return True

    def empty_audio(self, turn, reason="empty"):
        """A phone recording held no words or could not be decoded: settle it as empty and emit its event."""
        now = time.time()
        with self.lock, self.transaction():
            changed = self.conn.execute(
                "UPDATE requests SET state = 'empty', reason = ?, updated = ? WHERE turn = ? AND state = 'hearing'",
                (reason, now, turn)).rowcount
            if not changed:
                return False
            self.event("request", {"turn": turn, "state": "empty", "reason": reason}, turn)
            return True

    def command_done(self, device, command_id, status, result=None):
        """A command ran, or could not run: its status, and for a card its answer, kept for a retry."""
        self.write("UPDATE commands SET status = ?, result = coalesce(?, result), updated = ? WHERE device = ? AND "
                   "id = ?", (status, None if result is None else json.dumps(result), time.time(), device, command_id))

    def prune_events(self, now=None):
        """Drop events and commands past their age, a batch per transaction. The highest seq stays."""
        now = time.time() if now is None else now
        cutoff = now - EVENT_KEEP_SECONDS
        while True:
            with self.lock, self.transaction():
                gone_events = self.conn.execute("DELETE FROM events WHERE seq IN (SELECT seq FROM events WHERE at < ? "
                                                "ORDER BY seq LIMIT ?)", (cutoff, EVENT_PRUNE_BATCH)).rowcount
                gone_commands = self.conn.execute("DELETE FROM commands WHERE rowid IN (SELECT rowid FROM commands "
                                                  "WHERE updated < ? LIMIT ?)",
                                                  (now - COMMAND_KEEP_SECONDS, EVENT_PRUNE_BATCH)).rowcount
            if gone_events < EVENT_PRUNE_BATCH and gone_commands < EVENT_PRUNE_BATCH:
                return

    def set_delivery(self, turn, delivery, *, front=False):
        """Keep playback facts independently of whether the request or speech stream has ended."""
        table, key = ("front_turns", "turn_id") if front else ("requests", "turn")
        self.write(f"UPDATE {table} SET delivery = ? WHERE {key} = ? AND coalesce(brain, client) = ?",
                   (_delivery_json(delivery), turn, self.client))

    def get_delivery(self, turn, *, front=False):
        table, key = ("front_turns", "turn_id") if front else ("requests", "turn")
        rows = self.read(f"SELECT delivery FROM {table} WHERE {key} = ? AND coalesce(brain, client) = ?",
                         (turn, self.client))
        return json.loads(rows[0][0]) if rows and rows[0][0] else None

    def pending_deliveries(self, *, client=None):
        """Include stopped and interrupted turns until the owner hears or retires them."""
        rows = self.read(
            "SELECT * FROM (SELECT turn, 0 AS front, at, source, text AS user_text, delivery, client "
            "FROM requests WHERE coalesce(brain, client) = ? AND delivery IS NOT NULL UNION ALL "
            "SELECT turn_id, 1, at, source, user_text, delivery, client FROM front_turns "
            "WHERE brain = ? AND delivery IS NOT NULL) WHERE (? IS NULL OR client = ?) "
            "AND json_type(delivery, '$.pending') = 'true' ORDER BY at, front, turn",
            (self.client, self.client, client, client))
        return [dict(turn=r["turn"], front=bool(r["front"]), at=r["at"], source=r["source"],
                     user_text=r["user_text"], delivery=json.loads(r["delivery"])) for r in rows]

    def clear_deliveries(self, turns=None):
        ids = None if turns is None else tuple(turns)
        if ids == ():
            return
        with self.lock, self.transaction():
            for table, key in (("requests", "turn"), ("front_turns", "turn_id")):
                selected = f" AND {key} IN ({','.join('?' * len(ids))})" if ids else ""
                self.conn.execute(
                    f"UPDATE {table} SET delivery = json_set(delivery, '$.pending', json('false')) "
                    "WHERE coalesce(brain, client) = ? AND delivery IS NOT NULL "
                    "AND json_type(delivery, '$.pending') = 'true'" + selected, (self.client, *(ids or ())))

    def front_turn_start(self, turn_id, *, at=None, source="voice", user_text="", delivery=None, client=None):
        """Reserve the turn before playback or a tool call can be interrupted."""
        self.write("INSERT OR IGNORE INTO front_turns (client, brain, turn_id, at, source, user_text, delivery) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?)",
                   (client or self.client, self.client, str(turn_id), time.time() if at is None else at,
                    source, user_text, _delivery_json(delivery)))

    def record_front_turn(self, turn_id, user_text, assistant_text, *, source="spoken", tools=(),
                          at=None, client=None):
        """Record a completed real-time front-end turn cleanly so Main Rook digests survive restarts."""
        now = time.time() if at is None else at
        sender = client or self.client
        tool_list = ",".join(str(t) for t in (tools or ()) if t)
        reply_text = assistant_text or ""
        with self.lock, self.transaction():
            existing = self.conn.execute(
                "SELECT at, source, user_text, assistant_text, tools, delivery, brain "
                "FROM front_turns WHERE turn_id = ?", (str(turn_id),),
            ).fetchone()
            if existing is None:
                self.conn.execute(
                    "INSERT INTO front_turns (client, brain, turn_id, at, source, user_text, "
                    "assistant_text, tools) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (sender, self.client, str(turn_id), now, source or "spoken", user_text or "",
                     reply_text, tool_list),
                )
            elif (existing["brain"] == self.client and not existing["assistant_text"] and not existing["tools"]
                  and (reply_text or tool_list)):
                # Move a completed placeholder to a fresh seq so main_cursor never skips it, keeping its delivery.
                self.conn.execute("DELETE FROM front_turns WHERE turn_id = ?", (str(turn_id),))
                self.conn.execute(
                    "INSERT INTO front_turns (client, brain, turn_id, at, source, user_text, "
                    "assistant_text, delivery, tools) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (sender, self.client, str(turn_id), existing["at"], existing["source"] or source or "spoken",
                     existing["user_text"] or user_text or "", reply_text, existing["delivery"], tool_list),
                )

    def _cursor_key(self, kind, client=None):
        return f"{kind}:{client or self.client}:{self.client}"

    def _get_cursor(self, key):
        row = self.conn.execute("SELECT value FROM journal_meta WHERE key = ?", (key,)).fetchone()
        if not row:
            return None
        try:
            return int(row["value"])
        except (TypeError, ValueError):
            return None

    def _set_cursor(self, key, value):
        self.conn.execute("INSERT OR REPLACE INTO journal_meta (key, value) VALUES (?, ?)", (key, str(int(value))))

    def sync_front_cursor_to_latest(self, *, client=None):
        """Pin front_cursor to the current highest requests rowid after building the 25-turn seed."""
        key = self._cursor_key("front_cursor", client)
        with self.lock:
            row = self.conn.execute("SELECT COALESCE(MAX(rowid), 0) AS hi FROM requests WHERE client = ? AND brain = ?",
                                    (client or self.client, self.client)).fetchone()
            hi = int(row["hi"]) if row else 0
            self._set_cursor(key, hi)
            return hi

    def peek_front_turns_since_cursor(self, *, client=None, limit=25):
        """Return (rows, max_seq) of front-end turns completed since Main Rook's committed cursor."""
        sender = client or self.client
        key = self._cursor_key("main_cursor", sender)
        with self.lock:
            cur = self._get_cursor(key) or 0
            rows = self.conn.execute(
                "SELECT seq, turn_id, at, source, user_text, assistant_text, tools FROM front_turns "
                "WHERE client = ? AND brain = ? AND seq > ? AND (assistant_text != '' OR tools != '') "
                "ORDER BY seq ASC LIMIT ?",
                (sender, self.client, cur, limit),
            ).fetchall()
            items = [dict(r) for r in rows]
            max_seq = items[-1]["seq"] if items else cur
            return items, max_seq

    def advance_main_cursor(self, seq, *, client=None):
        key = self._cursor_key("main_cursor", client)
        with self.lock:
            if int(seq) > (self._get_cursor(key) or 0):
                self._set_cursor(key, int(seq))

    def read_main_turns_since_cursor(self, *, client=None, limit=15):
        """Read the oldest complete page. Stop before the first unfinished request in this conversation."""
        sender = client or self.client
        key = self._cursor_key("front_cursor", sender)
        with self.lock:
            cur = self._get_cursor(key)
            scope = "client = ? AND brain = ? AND rowid > ?"
            params = (sender, self.client, cur or 0)
            visible = f"source NOT IN {tuple(sorted(SILENT_FRONT_SOURCES))}"
            safe_hi = self.conn.execute(
                f"SELECT COALESCE(MIN(CASE WHEN state IN {IN_FLIGHT} AND {visible} THEN rowid END) - 1, "
                f"MAX(rowid), ?) FROM requests WHERE {scope}", (cur or 0, *params),
            ).fetchone()[0]
            if cur is None:
                self._set_cursor(key, safe_hi)
                return [], safe_hi
            rows = self.conn.execute(
                "SELECT rowid AS seq, turn, at, source, text, answer, tools FROM requests "
                f"WHERE {scope} AND rowid <= ? AND state IN ('closed', 'answered') AND {visible} "
                "ORDER BY rowid ASC LIMIT ?", (*params, safe_hi, limit),
            ).fetchall()
            items = [dict(r) for r in rows]
            return items, items[-1]["seq"] if items else safe_hi

    def advance_front_cursor(self, seq, *, client=None):
        key = self._cursor_key("front_cursor", client)
        with self.lock:
            if int(seq) > (self._get_cursor(key) or 0):
                self._set_cursor(key, int(seq))

    def record_audit_dispatch(self, turn_id, payload):
        self.write("INSERT INTO audit_dispatches (id, turn_id, at, state, payload_json) VALUES (?, ?, ?, 'pending', ?)",
                   (payload["id"], turn_id, time.time(), json.dumps(payload, ensure_ascii=False)))

    def pending_audits(self):
        return self.read("SELECT * FROM audit_dispatches WHERE state = 'pending' ORDER BY at, rowid")

    def claim_audits(self, ids, turn):
        with self.lock, self.transaction():
            if not ids or any(not self.conn.execute(
                    "SELECT 1 FROM audit_dispatches WHERE id = ? AND state = 'pending'", (key,)).fetchone()
                    for key in ids):
                return False
            self.conn.executemany("UPDATE audit_dispatches SET state = 'running', audit_turn = ? WHERE id = ?",
                                  [(turn, key) for key in ids])
            return True

    def finish_audits(self, turn, escalated=False, front_note=None):
        with self.lock, self.transaction():
            changed = self.conn.execute("UPDATE audit_dispatches SET state = ? WHERE audit_turn = ? AND state = 'running'",
                                        ("escalated" if escalated else "done", turn)).rowcount
            if changed and front_note:
                self.conn.execute("UPDATE audit_dispatches SET front_note = ? WHERE rowid = "
                                  "(SELECT min(rowid) FROM audit_dispatches WHERE audit_turn = ?)", (front_note, turn))
            return bool(changed)

    def audit_notes(self):
        return self.read("SELECT id, front_note FROM audit_dispatches WHERE front_note IS NOT NULL "
                         "AND front_note_delivered = 0 ORDER BY at, rowid")

    def deliver_audit_notes(self, ids):
        with self.lock, self.transaction():
            self.conn.executemany("UPDATE audit_dispatches SET front_note_delivered = 1 WHERE id = ?",
                                  [(key,) for key in ids])

    def recover_audits(self):
        """Only run while the backend is idle. One landed correction cannot prove the entire batch finished."""
        with self.lock, self.transaction():
            for row in self.conn.execute("SELECT * FROM audit_dispatches WHERE state = 'running'").fetchall():
                turn = (row["audit_turn"],)
                sends = [dict(r) for r in self.conn.execute(
                    "SELECT key, tool, machine, project, thread, outcome, result FROM sends WHERE turn = ?", turn)]
                calls = [dict(r) for r in self.conn.execute(
                    "SELECT tool, target FROM calls WHERE turn = ? ORDER BY seq", turn)]
                answer = self.conn.execute("SELECT answer FROM requests WHERE turn = ? AND draft = 0 "
                                           "AND state IN ('answered', 'closed')", turn).fetchone()
                if answer and (answer[0] or "").strip() == "PASS" and all(s["outcome"] == "landed" for s in sends):
                    self.conn.execute("UPDATE audit_dispatches SET state = 'done' WHERE id = ?", (row["id"],))
                    continue
                payload = json.loads(row["payload_json"])
                if sends or calls:
                    payload.setdefault("prior_actions", []).append({"audit_turn": turn[0], "sends": sends, "calls": calls})
                self.conn.execute("UPDATE audit_dispatches SET state = 'pending', audit_turn = NULL, payload_json = ? "
                                  "WHERE id = ?", (json.dumps(payload, ensure_ascii=False), row["id"]))

    def send_intent(self, key, tool, machine, thread, conversation, turn, description="", text=None, project=None,
                    work=None):
        """A send to a T3 thread, seen as its tool call starts, with the work entry Rook linked it to. A row relay.py
        wrote first keeps its brief."""
        with self.lock:
            intend(self.conn, self.client, key, tool, machine, thread, conversation=conversation, turn=turn,
                   description=description, text_digest=None if text is None else digest(text), project=project,
                   work=work)

    def send_settle(self, key, outcome, result):
        """A send's outcome. A send that landed also settles an open handoff row of the same text to the same thread:
        the agent sent that brief under a key of its own."""
        with self.lock:
            settle(self.conn, self.client, key, outcome, result)
            sent = self.conn.execute("SELECT thread, digest FROM sends WHERE client = ? AND key = ?",
                                     (self.client, key)).fetchone()
            if outcome == "landed" and sent and sent["digest"]:
                self.conn.execute("UPDATE sends SET outcome = ?, result = ?, settled = ?, brief = NULL WHERE client = ? "
                                  "AND tool = 'handoff' AND outcome IS NULL AND thread = ? AND digest = ? AND key != ?",
                                  (outcome, result, time.time(), self.client, sent["thread"], sent["digest"], key))

    def sends_open(self, before):
        """The sends from before this start whose outcome is not known."""
        return self.read("SELECT * FROM sends WHERE client = ? AND outcome IS NULL AND at < ? ORDER BY id",
                         (self.client, before))

    def send_told(self, key, outcome):
        self.write("UPDATE sends SET told = ? WHERE client = ? AND key = ?", (outcome, self.client, key))

    def sends_prune(self, now=None):
        """Settle as unknown the sends looked up too long, and drop settled rows past their age. Return the rows
        settled now that no notice told."""
        now = time.time() if now is None else now
        with self.lock:
            untold = self.conn.execute("SELECT * FROM sends WHERE client = ? AND outcome IS NULL AND at < ? AND told "
                                       "IS NULL", (self.client, now - SEND_RETRY_SECONDS)).fetchall()
            self.conn.execute("UPDATE sends SET outcome = coalesce(told, 'unknown'), settled = ?, brief = NULL WHERE "
                              "client = ? AND outcome IS NULL AND at < ?", (now, self.client, now - SEND_RETRY_SECONDS))
            self.conn.execute("DELETE FROM sends WHERE client = ? AND settled < ?", (self.client, now - SEND_KEEP_SECONDS))
        return untold

    def roster(self):
        """The saved roster rows."""
        return [{**dict(row), "settled": bool(row["settled"]), "snoozed": bool(row["snoozed"])}
                for row in self.read("SELECT * FROM roster")]

    def roster_save(self, puts, drops):
        """Write changed roster rows and delete closed ones, in one transaction."""
        with self.lock, self.transaction():
            self.conn.executemany(f"INSERT OR REPLACE INTO roster ({', '.join(ROSTER_COLUMNS)}) VALUES "
                                  f"({', '.join('?' for _ in ROSTER_COLUMNS)})",
                                  [tuple(row[column] for column in ROSTER_COLUMNS) for row in puts])
            self.conn.executemany("DELETE FROM roster WHERE orchestrator = ? AND machine = ? AND id = ?", drops)

    def cut_notice(self, at, text):
        """Replace the text of the cut notice from this time that no turn carried yet. Return whether one was."""
        return self.write("UPDATE notices SET text = ? WHERE client = ? AND kind = 'cut' AND at = ? AND offered = 0 "
                          "AND cleared IS NULL", (text, self.client, at)).rowcount > 0


def handsoff_ledger(conn, night=None, every=False, morning=False):
    """The hands-off ledger as text: the night's turns with Rook's answer, which is its record, and each send of each
    turn with its outcome, which code supplies even when the answer gives no reason, then the mailbox items Rook sent
    to. night names one night, else the latest; every gives them all. morning adds what still waits on the owner.
    Text only: the record keeps no screenshot."""
    def at(stamp):
        return time.strftime("%a %d %b %H:%M", time.localtime(stamp))
    conn.row_factory = sqlite3.Row  # relay.py's own connection reads rows by name too.
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'handsoff'").fetchone():
        return "Rook keeps no hands-off night yet."
    nights = conn.execute("SELECT * FROM handsoff" + (" WHERE id = ?" if night else "") + " ORDER BY started" + (
        "" if every or night else " DESC LIMIT 1"), (night,) if night else ()).fetchall()
    if not nights:
        return f"Rook keeps no hands-off night {night}." if night else "Rook keeps no hands-off night yet."
    parts = []
    for row in nights:
        lines = [f"Hands-off night {row['id']}: from {at(row['started'])} until {at(row['until'])}, "
                 + (f"ended {at(row['ended'])}." if row["ended"] else "still on."),
                 "The owner's goal: " + (row["goal"] if row["goal"] else "none stated.")]
        turns = conn.execute("SELECT t.turn, t.at, r.source, r.answer, r.state FROM handsoff_turns t LEFT JOIN requests "
                             "r ON r.turn = t.turn WHERE t.handsoff_id = ? ORDER BY t.at, t.turn", (row["id"],)).fetchall()
        tally = {}
        lines.append(f"Turns Rook ran in it: {len(turns)}." if turns else "Rook ran no turn in it.")
        for turn in turns:
            lines.append(f"- {at(turn['at'])}, {turn['source'] or 'unrecorded'} turn. Rook's answer, its record: "
                         + (turn["answer"] if turn["answer"] else f"none recorded ({turn['state'] or 'no request row'})."))
            for send in conn.execute("SELECT * FROM sends WHERE turn = ? ORDER BY at, id", (turn["turn"],)).fetchall():
                outcome = send["outcome"] or "not settled yet"
                tally[outcome] = tally.get(outcome, 0) + 1
                lines.append(f"  Send: {send['tool']} to thread {send['thread'] or 'none'}"
                             + (f" ({send['project']})" if send["project"] else "")
                             + (f" on {send['machine']}" if send["machine"] else "") + f" at {at(send['at'])}: {outcome}"
                             + (f" ({send['result']})" if send["result"] and outcome != "landed" else "") + "."
                             + (f" {send['description']}" if send["description"] else ""))
        if tally:
            lines.append("Sends: " + ", ".join(f"{count} {outcome}" for outcome, count in sorted(tally.items())) + ".")
        items = conn.execute("SELECT h.item_id, h.at, i.kind, i.summary, i.state FROM handsoff_items h LEFT JOIN items i "
                             "ON i.id = h.item_id WHERE h.handsoff_id = ? ORDER BY h.at, h.item_id", (row["id"],)).fetchall()
        if items:
            lines.append("Mailbox items Rook answered at night. Each stays open until the owner closes it:")
            lines += [f"- {item['item_id']}, answered_by_rook at {at(item['at'])}: {item['kind'] or 'item'}, "
                      f"{item['summary'] or 'no summary'} (now {item['state'] or 'gone'})." for item in items]
        if morning:
            waiting = conn.execute("SELECT id, kind, summary, detail FROM items WHERE state = 'open' ORDER BY created, id"
                                   ).fetchall()
            lines.append("Open in the mailbox now, waiting on the owner, permission requests among them:" if waiting
                         else "Nothing is open in the mailbox now.")
            lines += [f"- {item['id']}, {item['kind']}: {item['summary']}"
                      + (f" {item['detail']}" if item["detail"] else "") for item in waiting]
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


def card_event(key, turn, tool, summary):
    """A waiting card as a client sees it, from what the record keeps: never the tool's input. A question with
    options is answered at the desk."""
    ask = tool == "AskUserQuestion"
    return {"id": key, "turn": turn, "tool": None if ask else tool, "question": summary, "options": [],
            "desk": ask, "state": "opened"}


def reader(file):
    """A connection of its own for a reader on another thread, such as the phone server's."""
    conn = sqlite3.connect(str(file), timeout=BUSY_SECONDS, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def read_snapshot(file, brain):
    """The durable part of a snapshot and its cursor, read in one read transaction: the requests in flight and the
    latest others, and the owed notices. Live fields come from the companion's memory."""
    conn = reader(file)
    try:
        conn.execute("BEGIN")
        high = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'events'").fetchone()
        rows = conn.execute(
            f"SELECT * FROM requests WHERE coalesce(brain, client) = ? AND source != 'realtime_audit' AND state != 'empty' AND (state IN {IN_FLIGHT} "
            f"OR seq IN (SELECT seq FROM requests WHERE coalesce(brain, client) = ? AND state NOT IN {IN_FLIGHT} "
            "AND state != 'empty' AND source != 'realtime_audit' ORDER BY seq DESC LIMIT ?)) ORDER BY seq",
            (brain, brain, SNAPSHOT_EXCHANGES)).fetchall()
        notices = conn.execute("SELECT id, kind, at FROM notices WHERE cleared IS NULL AND client = ? ORDER BY at, id",
                               (brain,)).fetchall()
        conn.execute("COMMIT")
    finally:
        conn.close()
    return {"cursor": high[0] if high else 0,
            "requests": [{"turn": r["turn"], "source": r["source"], "client": r["client"], "text": r["text"],
                          "state": r["state"], "answer": None if r["draft"] else r["answer"], "at": r["at"]}
                         for r in rows],
            "notices": [dict(n) for n in notices]}


def read_events(file, cursor, upto):
    """Stored events with cursor < seq <= upto, as (seq, kind, data), or None when the cursor is older than what is
    kept, so the client must read a snapshot again."""
    if cursor > upto:
        return None
    conn = reader(file)
    try:
        conn.execute("BEGIN")
        oldest = conn.execute("SELECT min(seq) FROM events").fetchone()[0]
        if cursor < upto and (oldest is None or cursor < oldest - 1):
            return None
        rows = conn.execute("SELECT seq, kind, body FROM events WHERE seq > ? AND seq <= ? "
                            "AND NOT EXISTS (SELECT 1 FROM requests r WHERE r.turn = events.turn "
                            "AND r.source = 'realtime_audit') ORDER BY seq",
                            (cursor, upto)).fetchall()
        conn.execute("COMMIT")
    finally:
        conn.close()
    return [(row["seq"], row["kind"], json.loads(row["body"])) for row in rows]


def call_target(agent, name, tool_input):
    """A tool call's command or file path, by CALL_TARGETS, or None: for any other tool, an unknown agent or an input
    of another shape. A command keeps nothing after its first <<."""
    if not isinstance(name, str) or not isinstance(tool_input, dict):
        return None
    keys = CALL_TARGETS.get(agent, {}).get(name, ())
    target = next((value for key in keys if isinstance(value := tool_input.get(key), str) and value), None)
    if target and name == "Bash":
        # A heredoc's body or a <<< string is content, and no pattern finds every shell form of one. So a command
        # ends at its first <<: the text after a heredoc, or after a << shift, goes too. That is the price of never
        # storing content.
        head, found, _ = target.partition("<<")
        return head + found
    return target


def gone(text):
    """What a delivered inbox row keeps of its text: a hash, so an import can tell it again, and no words."""
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def digest(text):
    """The sent text's hash. T3 keeps the text without its outer white space."""
    return hashlib.sha256(text.strip().encode()).hexdigest()


def handoff_key():
    """A new clientRequestId for each handoff, so a brief sent twice on purpose is two messages. Its row keeps it, and
    relay.py handoff --again prints it for a send again."""
    return "rook-" + os.urandom(12).hex()


def intend(conn, client, key, tool, machine, thread, at=None, conversation="", turn=None, work=None, description="",
           text_digest=None, brief=None, project=None):
    conn.execute(
        "INSERT INTO sends (client, key, conversation, turn, tool, machine, thread, project, work, description, "
        "digest, brief, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (client, key) DO UPDATE SET "
        "conversation = CASE excluded.conversation WHEN '' THEN conversation ELSE excluded.conversation END, "
        "turn = coalesce(excluded.turn, turn), digest = coalesce(excluded.digest, digest), "
        "work = coalesce(work, excluded.work)",
        (client, key, conversation, turn, tool, machine, thread, project, work, description[:200], text_digest, brief,
         time.time() if at is None else at))


def settle(conn, client, key, outcome, result):
    """The send's outcome: landed, failed, or missing. Its brief goes at once."""
    conn.execute("UPDATE sends SET outcome = ?, result = ?, settled = ?, brief = NULL, "
                 "thread = CASE WHEN tool = 't3_thread_launch' AND ? = 'landed' THEN ? ELSE thread END "
                 "WHERE client = ? AND key = ? AND outcome IS NULL", (outcome, result, time.time(), outcome, result, client, key))


# The mailbox's file, as mailbox.MAILBOX names it, and the mailbox schema version this code knows, which check()
# keeps equal to mailbox.SCHEMA_VERSION.
KNOWN_SCHEMA = 2


def __getattr__(name):
    """journal.MAILBOX: read at each use, as mailbox.MAILBOX is. A check pins another file by assigning it."""
    if name == "MAILBOX":
        return Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "rook/mailbox.db"
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def with_sends(path, write, *args, **kwargs):
    """One write of relay.py, on a connection of its own. It is on a handoff's path, so it skips the mailbox's full
    check: it writes only to a file of the schema it knows, whose send table Rook's own open made after that check.
    Raise sqlite3.Error otherwise, and write nothing."""
    target = Path(path) if path is not None else globals().get("MAILBOX") or __getattr__("MAILBOX")
    if not target.exists():
        raise sqlite3.OperationalError("no mailbox file")
    conn = sqlite3.connect(str(target), timeout=BUSY_SECONDS, isolation_level=None)
    try:
        if conn.execute("PRAGMA user_version").fetchone()[0] != KNOWN_SCHEMA or not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sends'").fetchone():
            raise sqlite3.DatabaseError("not a record this code knows")
        conn.execute("PRAGMA synchronous = NORMAL")  # The file is in WAL mode: a crash of Rook loses no commit.
        return write(conn, *args, **kwargs)
    finally:
        conn.close()


def check():
    import ast
    import mailbox
    import re
    import settings
    import subprocess
    import sys
    import tempfile
    assert KNOWN_SCHEMA == mailbox.SCHEMA_VERSION and __getattr__("MAILBOX") == mailbox.MAILBOX
    # relay.py imports this module on a handoff's path, so importing it loads no mailbox and nothing heavy.
    loaded = subprocess.run([sys.executable, "-c", "import sys, journal; print(' '.join(sys.modules))"],
                            cwd=Path(__file__).parent, capture_output=True, text=True, check=True).stdout.split()
    assert not {"mailbox", "agent_inbox", "asyncio", "tempfile"} & set(loaded), loaded
    # Two builders add to this file: no table, function or method is defined twice.
    tree = ast.parse(Path(__file__).read_text())
    journal_class = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Journal")
    for scope in (tree.body, journal_class.body):
        names = [node.name for node in scope if isinstance(node, ast.FunctionDef)]
        assert len(names) == len(set(names)), names
    tables = re.findall(r"CREATE (?:TABLE|INDEX) IF NOT EXISTS (\w+)", "".join(TABLES + SEND_TABLES + LINE_TABLES))
    assert len(tables) == len(set(tables)), tables
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "rook/mailbox.db"
        visa = mailbox.observe("reminder", "Renew the visa.", path=path)  # A mailbox file without the record's tables.
        try:  # relay.py writes a send only to a file whose send table Rook's own open made.
            with_sends(path, intend, CLIENT, "k0", "handoff", "oak", "t")
            raise AssertionError("with_sends wrote to a file Rook never opened")
        except sqlite3.DatabaseError:
            pass
        mailbox.dismiss(visa["id"], "test", path=path)
        record = Journal(path).open()
        with_sends(path, intend, CLIENT, "k0", "handoff", "oak", "t", text_digest=digest("Hi.\n"), brief="Hi.")
        with_sends(path, settle, CLIENT, "k0", "landed", "m")
        assert tuple(record.read("SELECT outcome, brief, digest FROM sends")[0]) == ("landed", None, digest("Hi."))
        record.write("DELETE FROM sends")
        base = time.time()
        record.accept("t1", "s1", "spoken", "Fix the halo.", at=base)
        record.accept("t2", "s1", "spoken", "Send it to Fable.", at=base + 1)
        record.accept("t3", "s1", "typed", "What time is it?", at=base + 2)
        record.handed("t1")
        record.tools("t2", ["Bash"])
        record.tools("t2", ["mcp__t3__t3_thread_send"])
        record.draft("t3", "It is ten")
        record.answer(["t3"], "It is ten past two.")
        record.speech("t3", "started")
        rows = {row["turn"]: row for row in record.read("SELECT * FROM requests")}
        assert [rows[t]["seq"] for t in ("t1", "t2", "t3")] == [1, 2, 3] and rows["t1"]["client"] == "desktop"
        assert rows["t1"]["state"] == "handed" and rows["t2"]["state"] == "working"
        assert rows["t2"]["tools"] == "Bash,mcp__t3__t3_thread_send"
        assert (rows["t3"]["state"], rows["t3"]["answer"], rows["t3"]["draft"]) == ("answered", "It is ten past two.", 0)
        # Each agent's tool calls, as its harness hands them to Rook's reader: the command of a shell call, the path
        # of a file call, and nothing for any other tool. A marker sits in every other field; none may reach the file.
        long_command = "python3 /home/alice/dashboards/build.py " + "--flag " * 3000 + "END"
        # A heredoc's body and a <<< string are content: a command keeps only what comes before its first <<, in every
        # shell form, and the body's marker never reaches the file.
        heredocs = ["cat > /home/alice/notes.md <<'EOF'\nMARK-33\nEOF\ngit status", "cat <<\\EOF\nMARK-40\nEOF",
                    "cat <<-\\EOF\n-\nMARK-41\n\tEOF", "bash -c \"cat <<\\\"EOF\\\"\nMARK-42\nEOF\"",
                    "bash -c $'cat <<EOF\\nMARK-43\\nEOF'", "cat <<'END OF FILE'\nMARK-44\nEND OF FILE",
                    "cat <<'==='\nMARK-45\n===", "cat <<''EOF\nMARK-46\nEOF", "echo $((1 << 2)) MARK-47; cat <<'EOF'\nx\nEOF",
                    "cat <<'EOF'\r\nMARK-48\r\nEOF\r\n", "git status <<< MARK-35",
                    "t3 thread send t1 - <<'BRIEF'\nMARK-34\nBRIEF"]
        shapes = {
            "claude": [("Bash", {"command": long_command, "description": "MARK-1"}, long_command),
                       *(("Bash", {"command": here}, here.partition("<<")[0] + "<<") for here in heredocs),
                       ("Read", {"file_path": "/home/alice/a.md", "offset": 1}, "/home/alice/a.md"),
                       ("Write", {"file_path": "/home/alice/b.md", "content": "MARK-2"}, "/home/alice/b.md"),
                       ("Edit", {"file_path": "/home/alice/c.md", "old_string": "MARK-3", "new_string": "MARK-4"},
                        "/home/alice/c.md"),
                       ("MultiEdit", {"file_path": "/home/alice/d.md", "edits": [{"old_string": "MARK-5"}]},
                        "/home/alice/d.md"),
                       ("NotebookEdit", {"notebook_path": "/home/alice/e.ipynb", "new_source": "MARK-6"},
                        "/home/alice/e.ipynb"),
                       ("Grep", {"pattern": "MARK-7", "path": "/home/alice"}, "/home/alice"),
                       ("Grep", {"pattern": "MARK-8"}, None),
                       ("Glob", {"pattern": "MARK-9", "path": "/home/bob"}, "/home/bob"),
                       ("WebSearch", {"query": "MARK-10"}, None),
                       ("mcp__t3__t3_thread_send", {"threadId": "t", "message": "MARK-11"}, None),
                       ("Agent", {"prompt": "MARK-12"}, None)],
            "antigravity": [("Bash", {"CommandLine": "ls -la", "command": "ls -la", "Cwd": "/home/alice"}, "ls -la"),
                            ("Read", {"AbsolutePath": "/home/alice/a.md"}, "/home/alice/a.md"),
                            ("Read", {"Path": "/home/alice/f.md"}, "/home/alice/f.md"),
                            ("Write", {"TargetFile": "/home/alice/b.md", "CodeContent": "MARK-13"}, "/home/alice/b.md"),
                            ("Write", {"Path": "/home/alice/g.md", "Content": "MARK-37"}, "/home/alice/g.md"),
                            ("Edit", {"Path": "/home/alice/h.md", "Edits": [{"Path": "/x", "New": "MARK-38"}]},
                             "/home/alice/h.md"),
                            ("Bash", {"CommandLine": "tee x <<'EOF'\nMARK-39\nEOF", "command": "tee x <<'EOF'\nMARK-39\nEOF"},
                             "tee x <<"),
                            ("Edit", {"TargetFile": "/home/alice/c.md", "TargetContent": "MARK-14",
                                      "ReplacementContent": "MARK-15", "ReplacementChunks": [{"x": "MARK-16"}]},
                             "/home/alice/c.md"),
                            ("Grep", {"SearchPath": "/home/alice", "Query": "MARK-17"}, "/home/alice"),
                            ("Glob", {"SearchDirectory": "/home/bob", "Pattern": "MARK-18"}, "/home/bob"),
                            ("Glob", {"DirectoryPath": "/home/bob/x"}, "/home/bob/x"),
                            ("WebFetch", {"Url": "MARK-19"}, None),
                            ("mcp__t3__t3_thread_send", {"threadId": "t", "message": "MARK-20"}, None),
                            ("command_status", {"CommandId": "MARK-21"}, None)],
            "codex": [("Bash", {"command": "git status", "run_in_background": False}, "git status"),
                      ("Bash", {"command": "cat <<EOF\nMARK-49\nEOF"}, "cat <<"),
                      ("Edit", {"file_path": "/home/alice/c.md", "changes": [{"path": "/home/alice/c.md",
                                                                             "diff": "MARK-22"}]}, "/home/alice/c.md"),
                      ("Edit", {"file_path": "", "changes": [{"diff": "MARK-23"}]}, None),
                      ("Read", {"file_path": "/home/alice/shot.png"}, "/home/alice/shot.png"),
                      ("WebSearch", {"query": "MARK-24"}, None),
                      ("mcp__t3__t3_thread_send", {"threadId": "t", "message": "MARK-25"}, None)],
            "pi": [("Bash", {"command": "ls", "run_in_background": False}, "ls"),
                   ("Bash", {"command": "cat <<EOF\nMARK-50\nEOF"}, "cat <<"),
                   ("Read", {"path": "/home/alice/a.md", "offset": 3}, "/home/alice/a.md"),
                   ("Write", {"path": "/home/alice/b.md", "content": "MARK-26"}, "/home/alice/b.md"),
                   ("Edit", {"path": "/home/alice/c.md", "edits": [{"oldText": "MARK-27", "newText": "MARK-28"}]},
                    "/home/alice/c.md"),
                   ("Grep", {"pattern": "MARK-29", "path": "/home/alice"}, "/home/alice"),
                   ("Glob", {"pattern": "MARK-30", "path": "/home/bob"}, "/home/bob"),
                   ("LS", {"path": "/home/bob"}, "/home/bob"),
                   ("codemode", {"code": "MARK-31"}, None),
                   ("mcp__t3__t3_thread_send", {"threadId": "t", "message": "MARK-32"}, None)],
        }
        assert set(shapes) == set(CALL_TARGETS) == set(settings.AGENTS)
        # Only a command key or a path key may be named: a content key added later fails here.
        assert all(keys and set(keys) <= ({"command"} if name == "Bash" else {
            "file_path", "notebook_path", "path", "Path", "AbsolutePath", "TargetFile", "FilePath", "SearchPath",
            "SearchDirectory", "DirectoryPath"}) for table in CALL_TARGETS.values() for name, keys in table.items())
        for agent, calls in shapes.items():
            got = [(name, call_target(agent, name, tool_input)) for name, tool_input, _ in calls]
            assert got == [(name, want) for name, _, want in calls], (agent, got)
            record.calls("t2", [(f"{agent}-{n}", *call) for n, call in enumerate(got)])  # One message, one commit.
        record.calls("t2", [("claude-0", "Bash", "a twin")])  # The same call told again: still one row.
        # An unknown agent, an unknown tool, and inputs of another shape give no target, never an error.
        for args in (("hermes", "Bash", {"command": "ls"}), ("claude", "Bash", None), ("claude", "Bash", "ls"),
                     ("claude", "Read", {"file_path": ["/x"]}), ("claude", None, {}), ("pi", "Bash", {"command": 3}),
                     ("claude", ["Bash"], {"command": "ls"}), ("claude", {"x": 1}, {})):
            assert call_target(*args) is None, args
        stored = record.read("SELECT tool, target, at FROM calls WHERE turn = 't2' ORDER BY seq")
        assert [(r["tool"], r["target"]) for r in stored] == [(n, w) for c in shapes.values() for n, _, w in c]
        assert stored[0]["target"] == long_command  # Whole: no cut.
        assert len({r["at"] for r in stored[:len(shapes["claude"])]}) == 1  # The batch landed in one write.
        assert "MARK-" not in "".join(map(str, sum(map(tuple, stored), ())))
        assert not record.read("SELECT 1 FROM events WHERE body LIKE '%home/alice%'")  # No event carries a call.
        assert b"MARK-" not in b"".join(file.read_bytes() for file in path.parent.glob("mailbox.db*"))
        record.draft("t3", "late draft")  # A draft never replaces a final answer.
        assert record.read("SELECT answer FROM requests WHERE turn = 't3'")[0][0] == "It is ten past two."
        # A start turns the earlier conversation's open rows into notices, once, and notes once each.
        record.settle_start("s2", [(base - 10, "Fixed the dust.")], lambda row: (row["at"], f"cut {row['turn']}"))
        record.settle_start("s2", [(base - 10, "Fixed the dust.")], lambda row: (row["at"], f"cut {row['turn']}"))
        assert [(n["kind"], n["text"]) for n in record.notices()] == [
            ("note", "Fixed the dust."), ("cut", "cut t1"), ("cut", "cut t2"), ("cut", "cut t3")]
        assert {row["state"] for row in record.read("SELECT state FROM requests")} == {"interrupted"}
        ids = [n["id"] for n in record.notices()]
        record.offered(ids[:2])
        record.partly(ids[:1])
        assert [n["id"] for n in record.notices(offered=True)] == ids[:2]
        record.clear(ids[:1])
        assert [n["id"] for n in record.notices()] == ids[1:]
        record.accept("t4", "s2", "spoken", "Hello.")
        record.close(["t4"])
        record.answer(["t4"], "Hi.")  # An answer after the end keeps the row ended.
        assert record.read("SELECT state FROM requests WHERE turn = 't4'")[0][0] == "closed"
        # Timers and kept inbox: an import that never doubles, transactional task fire, atomic accept + deliver.
        legacy_timer = {"id": "3", "label": "Tea", "due": base + 60, "seconds": 60, "clock": None,
                        "kind": "task", "task": "Check the kettle.", "set_at": base}
        assert record.import_timers([legacy_timer], 4) == 0
        assert record.import_timers([legacy_timer], 4) == 0  # Imported again, as after a rollback: no second row.
        timers, next_id = record.load_timers()
        assert len(timers) == 1 and timers[0]["id"] == "3" and next_id == 4, (timers, next_id)
        # A rollback's timer whose id is taken gets a new one; a bad entry is skipped and counted; no set_at is fine.
        assert record.import_timers([{**legacy_timer, "label": "Rice", "set_at": None}, {"id": "9"}], 4) == 1
        assert [(t["id"], t["label"]) for t in record.load_timers()[0]] == [("3", "Tea"), ("4", "Rice")]
        record.delete_timer("4")
        fired_id = record.fire_task_timer("3", "timer", "Check the kettle.", base + 60)
        assert isinstance(fired_id, int) and fired_id > 0
        assert record.fire_task_timer("3", "timer", "Check the kettle.", base + 60) == fired_id  # A late retry.
        assert record.fire_task_timer("8", "timer", "Gone.", base + 60) is False
        assert record.load_timers()[0] == []
        inbox = record.load_inbox()
        assert len(inbox) == 1 and inbox[0]["id"] == fired_id and inbox[0]["event"] == "timer", inbox
        assert "source" not in inbox[0]  # Its row names its timer, which is not a thread's source.
        # A legacy inbox import keeps source dicts and never doubles.
        assert record.import_inbox([{"event": "inbox", "text": "Build done.", "arrived": base + 5,
                                     "source": {"machine": "oak", "thread": "t-1"}}]) == 0
        assert record.import_inbox([{"event": "inbox", "text": "Build done.", "arrived": base + 5}, {"x": 1}]) == 1
        inbox = record.load_inbox()
        assert len(inbox) == 2 and inbox[1]["source"]["thread"] == "t-1", inbox
        # Delivering via accept marks the inbox row delivered in the same transaction.
        record.accept("t5", "s2", "timer", "Check the kettle.", inbox_ids=[fired_id])
        remaining = record.load_inbox()
        assert [e["text"] for e in remaining] == ["Build done."], remaining
        assert record.read("SELECT text FROM inbox_items WHERE id = ?", (fired_id,))[0][0] == gone("Check the kettle.")
        record.deliver_inbox([remaining[0]["id"]])
        assert not record.read("SELECT 1 FROM inbox_items WHERE text LIKE '%Build done%'")
        assert record.import_inbox([{"event": "inbox", "text": "Build done.", "arrived": base + 5}]) == 0
        assert record.load_inbox() == []  # A delivered entry imported again is told by its hash: no repeat.
        record.add_inbox("startup", "Fixed the dust.", base + 6)
        assert record.take_startup_notes() == [(base + 6, "Fixed the dust.")]
        assert not record.read("SELECT 1 FROM inbox_items WHERE text LIKE '%dust%'")
        record.close(["t5"])
        # Waiting cards and held commands settle into owed notices across a restart, and never twice.
        record.set_wait("s2", "card", "req-1", "t6", "Bash", "Claude requests Bash.", at=base + 10)
        record.set_wait("s2", "held", "held-t6", "t6", "Bash", "Bash", at=base + 11)
        record.set_wait("s2", "card", "req-2", "t7", "Edit", "Claude requests Edit.", at=base + 12)
        record.clear_wait(key="req-2")
        record.settle_start("s3", [], lambda row: None,
                            describe_wait=lambda row: (row["at"], f"wait {row['kind']} {row['tool']}"))
        wait_notices = [n["text"] for n in record.notices() if n["text"].startswith("wait ")]
        assert wait_notices == ["wait card Bash", "wait held Bash"], wait_notices
        record.settle_start("s4", [], lambda row: None,
                            describe_wait=lambda row: (row["at"], f"wait {row['kind']} {row['tool']}"))
        assert [n["text"] for n in record.notices() if n["text"].startswith("wait ")] == wait_notices
        # Turn lines: owed, carried by a turn, settled by its agent's output. A turn closed before output and a restart
        # make a carried line owed again, and a line past its age bound is never given.
        lines = Journal(Path(folder) / "lines/mailbox.db").open()
        lines.add_turn_line("The skill changed.", "test")
        with_sends(lines.file, add_line, "From relay.", "relay")  # relay.py's own write, on its own connection.
        old = lines.add_turn_line("An old line.", "test")
        lines.write("UPDATE turn_lines SET made = ? WHERE id = ?", (time.time() - NOTE_KEEP_SECONDS - 1, old))
        owed = lines.owed_turn_lines()
        assert [line.text for line in owed] == ["The skill changed.", "From relay."], owed
        assert isinstance(owed[0], TurnLine) and owed[0].state == "owed" and owed[1].source == "relay"
        for turn in ("l1", "l2", "l3"):
            lines.accept(turn, "s1", "typed", "Hi.")
        assert lines.take_turn_lines("l1", [line.id for line in owed] + [old]) == 2 and not lines.owed_turn_lines()
        assert lines.read("SELECT state FROM turn_lines WHERE id = ?", (old,))[0][0] == "expired"
        lines.close(["l1"], "interrupted", "stop")  # No output came: both are owed again.
        assert [line.id for line in lines.owed_turn_lines()] == [line.id for line in owed]
        lines.take_turn_lines("l2", [owed[0].id])
        lines.take_turn_lines("l3", [owed[1].id])
        lines.settle_turn_lines(["l2"])
        lines.close(["l2", "l3"])
        assert [line.id for line in lines.owed_turn_lines()] == [owed[1].id]
        lines.take_turn_lines("l3", [owed[1].id])
        lines.settle_start("s2", [], lambda row: None)  # A restart: what a turn of the last run carried is owed again.
        assert [line.id for line in lines.owed_turn_lines()] == [owed[1].id]
        # Promises: open until closed for their work entry, whatever else happens.
        first = with_sends(lines.file, add_promise, 7, " Tell when it lands. ")  # relay.py notify's own write.
        with_sends(lines.file, add_promise, 8, "Say when the review ends.")
        assert [row[1:3] for row in lines.open_promises([7, 8, 9])] == [(7, "Tell when it lands."),
                                                                        (8, "Say when the review ends.")]
        lines.close_promises([8])
        assert [row[0] for row in lines.open_promises([7, 8])] == [first] and lines.open_promises([]) == []
        # Usage: numbers only, the latest first. Links: ids and times only.
        import usage
        lines.record_usage("l2", usage.TurnUsage(10, 200, 5, 30, 245, 12.0, 1.5), at=time.time() - 5)
        lines.record_usage("l3", usage.TurnUsage(input_tokens=7))
        assert lines.latest_usage()["input"] == 7 and lines.latest_usage()["first_output"] is None
        lines.link_items("l2", [("watch", 1.5, "item-1", None, "thread-1")])
        assert tuple(lines.read("SELECT turn, event, item, thread FROM item_turns")[0]) == ("l2", "watch", "item-1",
                                                                                           "thread-1")
        # The mailbox keeps its own schema version, so a Rook without the journal opens the file, and a redeploy
        # opens it again with every row.
        with mailbox._connect(path) as conn:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == mailbox.SCHEMA_VERSION == 2
            # A file from a Rook that had the retired action ledger opens as before, and its rows stay.
            conn.execute("CREATE TABLE actions (id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE, state TEXT)")
            conn.execute("INSERT INTO actions (key, state) VALUES ('act-1', 'confirmed')")
            conn.execute("INSERT INTO journal_meta (key, value) VALUES ('action_seq', '1')")
        mailbox.observe("reminder", "Renew the passport.", path=path)
        # An older Rook opens the file with the calls table in it: the version is the same, and its own statements,
        # all of them but the calls table's, run as they always did.
        with mailbox._connect(path) as conn:
            for statement in TABLES + SEND_TABLES + EVENT_TABLES + ROSTER_TABLES:
                if "calls" not in statement:
                    conn.execute(statement)
            assert conn.execute("SELECT count(*) FROM calls").fetchone()[0] > 0
        again = Journal(path).open()
        assert len(again.read("SELECT * FROM requests")) == 5 and mailbox.items(path=path)[0]["kind"] == "reminder"
        assert [tuple(row) for row in again.read("SELECT key, state FROM actions")] == [("act-1", "confirmed")]
        audit = Journal(Path(folder) / "audit/mailbox.db").open()
        audit.sync_front_cursor_to_latest()
        for key in ("a", "b"):
            audit.record_audit_dispatch("voice", {"id": key, "brief": "Exact words."})
        assert not audit.claim_audits(["a", "missing"], "bad") and len(audit.pending_audits()) == 2
        assert audit.claim_audits(["a", "b"], "review") and not audit.claim_audits(["a"], "race")
        audit.accept("review", "s1", "realtime_audit", "Private prompt")
        audit.calls("review", [("1", "t3_thread_send", "Build")])
        audit.send_intent("launch", "t3_thread_launch", "oak", None, "s1", "review", project="p1")
        audit.send_settle("launch", "landed", "tid")
        audit.write("UPDATE audit_dispatches SET at = 1")
        audit.conn.close()
        audit = Journal(audit.file).open()
        audit.recover_audits()
        assert len(audit.pending_audits()) == 2
        prior = json.loads(audit.pending_audits()[0]["payload_json"])["prior_actions"][0]
        assert prior["calls"][0]["target"] == "Build" and prior["sends"][0]["thread"] == "tid"
        assert prior["sends"][0]["project"] == "p1" and prior["sends"][0]["outcome"] == "landed"
        assert audit.claim_audits(["a", "b"], "retry")
        assert audit.finish_audits("retry", front_note="Build has the change.")
        audit.conn.close()
        audit = Journal(audit.file).open()
        assert len(audit.audit_notes()) == 1 and audit.audit_notes()[0]["front_note"] == "Build has the change."
        audit.deliver_audit_notes(["a"])
        assert not audit.audit_notes()
        audit.record_audit_dispatch("voice", {"id": "c"})
        assert audit.claim_audits(["c"], "review")
        audit.answer(["review"], "PASS")
        audit.close(["review"])
        audit.recover_audits()
        assert not audit.pending_audits() and audit.read("SELECT state FROM audit_dispatches WHERE id = 'c'")[0][0] == "done"
        assert not audit.high and not read_snapshot(audit.file, CLIENT)["requests"]
        assert not audit.read_main_turns_since_cursor()[0]
        audit.conn.close()
        # Events: each beside the change it describes, published after the commit in order, two for a turn.
        record = Journal(Path(folder) / "events/mailbox.db").open()
        heard = []
        record.on_event = lambda seq, kind, data: heard.append((seq, kind, data.get("state")))
        record.accept("e1", "s9", "spoken", "Dim the lights.")
        record.answer(["e1"], "Done.")
        record.close(["e1"])  # Answered already: no third event.
        assert [k for _, k, _ in heard] == ["request", "request"] and record.high == heard[-1][0]
        assert read_events(record.file, 0, record.high) == [(heard[0][0], "request", {
            "turn": "e1", "state": "accepted", "text": "Dim the lights.", "source": "spoken", "client": "desktop",
            "at": record.read("SELECT at FROM requests WHERE turn = 'e1'")[0][0]}), (heard[1][0], "request", {
            "turn": "e1", "state": "answered", "answer": "Done."})]
        # A device's command is admitted once: the same id again is a duplicate, other input a conflict.
        assert record.admit("dev-1", "c1", "f1", "ask", "e2", "s9", "Is it raining?") == ("accepted", "e2", None)
        assert record.admit("dev-1", "c1", "f1", "ask", "e3", "s9", "Is it raining?")[:2] == ("duplicate", "e2")
        assert record.admit("dev-1", "c1", "f2", "ask", "e4", "s9", "Other words.")[0] == "conflict"
        assert record.read("SELECT state, client, brain FROM requests WHERE turn = 'e2'")[0][:] == (
            "queued", "dev-1", "desktop")
        record.accept("e2", "s9", "typed", "Is it raining?", client="dev-1")  # It reached the agent.
        snap = read_snapshot(record.file, "desktop")
        assert snap["cursor"] == record.high and [(r["turn"], r["state"], r["client"]) for r in snap["requests"]] == [
            ("e1", "closed", "desktop"), ("e2", "accepted", "dev-1")]
        # A card's event keeps its summary, never the tool's input; clearing it resolves it.
        record.set_wait("s9", "card", "req-9", "e2", "Bash", "Claude requests Bash.")
        record.clear_wait("req-9")
        assert [d for _, k, d in heard if k == "card"] == ["opened", "resolved"]
        # Recovery belongs to the brain: a restart ends the phone's request too, with its event.
        record.settle_start("s10", [], lambda row: None)
        assert record.read("SELECT state FROM requests WHERE turn = 'e2'")[0][0] == "interrupted"
        assert heard[-1][1:] == ("request", "interrupted")
        # Voice upload admission (speak): hearing -> queued with text, hearing -> empty, restart while hearing.
        assert record.admit("dev-1", "s-ok", "h1", "speak", "v1", "s10", "", "spoken") == ("accepted", "v1", None)
        assert record.admit("dev-1", "s-ok", "h1", "speak", "v1b", "s10", "", "spoken")[:2] == ("duplicate", "v1")
        assert record.admit("dev-1", "s-ok", "h2", "speak", "v1c", "s10", "", "spoken")[0] == "conflict"
        assert record.read("SELECT state, text, source FROM requests WHERE turn = 'v1'")[0][:] == ("hearing", "", "spoken")
        assert record.heard("v1", "Check the gate.") is True
        assert record.read("SELECT state, text FROM requests WHERE turn = 'v1'")[0][:] == ("queued", "Check the gate.")
        assert record.admit("dev-1", "s-empty", "h3", "speak", "v2", "s10", "", "spoken") == ("accepted", "v2", None)
        assert record.empty_audio("v2") is True
        assert record.read("SELECT state FROM requests WHERE turn = 'v2'")[0][0] == "empty"
        assert record.admit("dev-1", "s-cut", "h4", "speak", "v3", "s10", "", "spoken") == ("accepted", "v3", None)
        snap = read_snapshot(record.file, "desktop")
        assert any(r["turn"] == "v3" and r["state"] == "hearing" for r in snap["requests"]), snap
        record.settle_start("s11", [], lambda row: (row["at"], f"cut {row['turn']} {row['state']}"))
        assert record.read("SELECT state FROM requests WHERE turn = 'v2'")[0][0] == "empty"
        assert record.read("SELECT state FROM requests WHERE turn = 'v3'")[0][0] == "interrupted"
        assert any("cut v3 hearing" in n["text"] for n in record.notices())
        # Pruning drops old events in batches and keeps the highest seq.
        high = record.high
        record.prune_events(now=time.time() + EVENT_KEEP_SECONDS + 60)
        assert not record.read("SELECT * FROM events") and Journal(record.file).open().high == high
        assert read_events(record.file, 1, high) is None and read_events(record.file, high, high) == []
        # Item 1's handoffs: bound to their stop, read once, never past a week, and pruned at a start.
        record.save_handoff("stop-1", "Watch the build thread.")
        record.save_handoff("stop-old", "Too old.", made=time.time() - NOTE_KEEP_SECONDS - 60)
        assert record.take_handoff("stop-2") == "" and record.take_handoff("stop-old") == ""
        assert record.take_handoff("stop-1") == "Watch the build thread." and record.take_handoff("stop-1") == ""
        record.save_handoff("stop-3", "Newest.")
        assert record.take_handoff() == "Newest." and record.take_handoff() == ""
        record.settle_start("s12", [], lambda row: None)
        assert [row["stop_id"] for row in record.read("SELECT stop_id FROM handoffs ORDER BY stop_id")] == [
            "stop-1", "stop-3"]
        playback = Journal(Path(folder) / "playback.db").open()
        playback.write("ALTER TABLE requests DROP COLUMN delivery")
        playback.write("ALTER TABLE front_turns DROP COLUMN delivery")
        playback.conn.close()
        playback = Journal(playback.path).open()
        piece = {"id": "a", "text": "One two", "state": "cut", "heard": "One", "middle": "", "unheard": "two"}
        delivery = {"pending": True, "pieces": [piece], "mailbox_ids": [], "at": base, "source": "voice"}
        playback.accept("main", "old", "voice", "Count", at=base, client="phone")
        playback.set_delivery("main", delivery)
        for failure in ({"muted": True}, {"error": "output failed"}):
            try:
                playback.set_delivery("main", {**delivery, "pieces": [{**piece, "state": "played", **failure}]})
                raise AssertionError("Inaudible speech counted as played")
            except ValueError:
                pass
        playback.speech("main", "stopped")
        playback.front_turn_start("front", at=base + 1, user_text="Again", delivery=delivery)
        # In-flight placeholder must stay invisible to main_cursor and must not inject a blank digest.
        assert playback.peek_front_turns_since_cursor() == ([], 0)
        playback.front_turn_start("fallback-only", at=base + 1.5, user_text="Fallback", delivery=delivery)
        playback.record_front_turn("front", "Again", "One two", tools=["count"])
        playback.conn.close()
        playback = Journal(playback.path).open()
        playback.settle_start("new", [], lambda row: None)
        assert playback.read("SELECT state FROM requests")[0][0] == "interrupted"
        assert playback.get_delivery("front", front=True) == playback.get_delivery("main") == delivery
        front_rows, front_seq = playback.peek_front_turns_since_cursor()
        assert len(front_rows) == 1 and front_rows[0]["turn_id"] == "front" and front_seq == front_rows[0]["seq"]
        front = front_rows[0]
        assert (front["assistant_text"], front["tools"], front["at"]) == ("One two", "count", base + 1)
        playback.advance_main_cursor(front_seq)
        assert playback.peek_front_turns_since_cursor()[0] == []
        # Even if a placeholder started earlier completes later, it gets a fresh seq above main_cursor.
        playback.record_front_turn("fallback-only", "Fallback", "Later reply")
        late_rows, late_seq = playback.peek_front_turns_since_cursor()
        assert [r["turn_id"] for r in late_rows] == ["fallback-only"] and late_seq > front_seq
        assert [(r["turn"], r["front"]) for r in playback.pending_deliveries()] == [
            ("main", False), ("front", True), ("fallback-only", True)]
        assert [r["turn"] for r in playback.pending_deliveries(client="phone")] == ["main"]
        other = Journal(playback.path, client="other").open()
        assert not other.pending_deliveries()
        other.clear_deliveries()
        other.conn.close()
        playback.clear_deliveries(["main", "fallback-only"])
        assert playback.get_delivery("main") == {**delivery, "pending": False}
        assert [r["turn"] for r in playback.pending_deliveries()] == ["front"]
        playback.clear_deliveries()
        assert not playback.pending_deliveries()
        playback.conn.close()
        # Real-time front_turns and committed client/brain cursors survive restarts.
        record.record_front_turn("ft-1", "What time is it?", "It is noon.", tools=("get_local_time",))
        record.record_front_turn("ft-1", "Duplicate ignored", "Ignored.")
        frows, fmax = record.peek_front_turns_since_cursor()
        assert len(frows) == 1 and frows[0]["turn_id"] == "ft-1" and fmax == frows[0]["seq"]
        record.record_front_turn("ft-2", "Next?", "Yes.")
        assert record.peek_front_turns_since_cursor(limit=1) == (frows, fmax)
        record.advance_main_cursor(fmax)
        frows, fmax = record.peek_front_turns_since_cursor()
        assert [r["turn_id"] for r in frows] == ["ft-2"]
        record.advance_main_cursor(fmax)
        assert record.peek_front_turns_since_cursor()[0] == []
        # Uninitialized front_cursor must pin to MAX(rowid) and NEVER replay ancient turns from rowid=1.
        mrows_init, mmax_init = record.read_main_turns_since_cursor()
        assert mrows_init == [] and mmax_init > 0
        # A brand-new Main Rook turn after initialization IS returned cleanly.
        record.accept("e-fresh", "s12", "spoken", "Fresh question")
        record.answer(["e-fresh"], "Fresh answer.")
        record.close(["e-fresh"])
        mrows, mmax = record.read_main_turns_since_cursor()
        assert [r["turn"] for r in mrows] == ["e-fresh"] and mmax > mmax_init
        record.advance_front_cursor(mmax)
        assert record.read_main_turns_since_cursor()[0] == []
        # sync_front_cursor_to_latest pins cursor cleanly past any newly added turns.
        record.accept("e-seeded", "s12", "spoken", "Already in seed")
        record.answer(["e-seeded"], "Seeded.")
        record.close(["e-seeded"])
        record.sync_front_cursor_to_latest()
        assert record.read_main_turns_since_cursor()[0] == []
        record.accept("other", "s12", "spoken", "Waiting", client="other")
        for n in range(18):
            turn = f"page-{n}"
            record.accept(turn, "s12", "watch", "News")
            if n != 16:
                record.answer([turn], "Done.")
        for expected in (range(15), [15], []):
            page, seq = record.read_main_turns_since_cursor()
            assert [r["turn"] for r in page] == [f"page-{n}" for n in expected]
            record.advance_front_cursor(seq)
        record.answer(["page-16"], "Late.")
        page, seq = record.read_main_turns_since_cursor()
        assert [r["turn"] for r in page] == ["page-16", "page-17"]
        record.advance_front_cursor(seq)
        for source in SILENT_FRONT_SOURCES:
            record.accept(source, "s12", source, "Private")
            record.answer([source], "PASS")
        page, hi = record.read_main_turns_since_cursor()
        assert not page and hi > seq
    print("Request journal: all checks passed.")


if __name__ == "__main__":
    import desk
    desk.refuse_real_state()
    check()
