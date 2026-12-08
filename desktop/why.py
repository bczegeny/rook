"""relay.py why: one causal trace from Rook's own records. It answers "why did you not tell me about X?" with one
timeline in local time: when news arrived, what held it and why, when it went into a turn, what Rook did in that turn,
and whether the owner heard the answer.

It only reads. The mailbox file opens with mode=ro, so nothing here can move a due snooze, as mailbox.items and
mailbox.list do. The turn log, the work list and the record's tables are read as they are, and the running Rook is
asked what it holds now. The output holds the owner's words, so it goes to the caller only, never to a log.
Standard library only. Its check is a case in relay_checks.py, on a scratch database.
"""
from dataclasses import dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import time

# Turn log rows that tell how a queued item waited and went, and the row an unprompted turn's hand-over leaves.
HOLD_ROWS = ("turn_waiting", "turn_held", "turn_released", "hold_visible", "turn_wait_ended")
HANDED_ROWS = ("watch", "inbox", "status", "show", "nudge", "timer", "startup")


@dataclass(frozen=True)
class Target:
    """What the trace is about: a thread id, a work entry number or name, a turn id, or words of a request."""
    kind: str  # "thread", "work", "turn" or "text".
    value: str


@dataclass(frozen=True)
class Moment:
    """One line of the timeline."""
    at: float  # Seconds since the epoch.
    what: str
    guessed: bool = False  # Joined by time, not by a link row: the record is older than the link table.


def state_dir():
    """Rook's state folder as it is at the call, not at import."""
    return Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "rook"


def parse(argv):
    """The Target argv names, or None when it names none."""
    if len(argv) == 2 and argv[0] == "--turn" and argv[1].strip():
        return Target("turn", argv[1].strip())
    if len(argv) >= 2 and argv[0] == "--text" and (words := " ".join(argv[1:]).strip()):
        return Target("text", words)
    if len(argv) == 1 and argv[0].strip() and not argv[0].startswith("--"):
        word = argv[0].strip()
        return Target("work" if word.isdigit() else "thread", word)
    return None


def epoch(value):
    """Seconds since the epoch from any clock the records keep: epoch seconds, or an ISO time, UTC or local."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def local(at, now=None):
    """A time on the 12-hour clock, with the day before it when it is not today."""
    stamp = time.localtime(at)
    clock = time.strftime("%-I:%M:%S %p", stamp).lower()
    today = time.strftime("%Y%m%d", time.localtime(now)) == time.strftime("%Y%m%d", stamp)
    return clock if today else time.strftime("%a %-d %b, ", stamp) + clock


def short(text, limit=80):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 3] + "..."


def read_only(path):
    """A read-only connection to the mailbox file, or None when there is none or it cannot open. mode=ro writes nothing."""
    target = Path(path)
    if not target.is_file():
        return None
    try:
        # Not Path.as_uri(): on Python 3.14 it imports urllib.request (see recall._open_journal).
        uri = str(target.resolve()).replace("%", "%25").replace("?", "%3f").replace("#", "%23")
        conn = sqlite3.connect(f"file:{uri}?mode=ro", uri=True, timeout=0.25)
        conn.row_factory = sqlite3.Row
        return conn
    except (OSError, sqlite3.Error):
        return None


def rows(conn, sql, args=()):
    """The rows of one query, or [] when the table is missing, as in a file an older Rook made."""
    if conn is None:
        return []
    try:
        return conn.execute(sql, args).fetchall()
    except sqlite3.Error:  # A busy or damaged file gives what it can, and the trace goes on.
        return []


def log_rows(path):
    """The turn log's rows, oldest first, each with its time in epoch seconds as "at"."""
    found = []
    try:
        with open(path, encoding="utf-8", errors="replace") as log:
            for line in log:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and (at := epoch(row.get("at"))) is not None:
                    found.append({**row, "at": at})
    except OSError:
        pass
    return found


def work_entry(value, entries):
    """The work entry a number or a name names, or None."""
    if value.isdigit():
        return next((e for e in entries if e.get("id") == int(value)), None)
    folded = value.casefold()
    return next((e for e in reversed(entries) if any(folded in str(e.get(key) or "").casefold()
                                                     for key in ("name", "title", "wish"))), None)


def has_thread(value, db, log):
    """Whether any record names value as a thread id."""
    if any(rows(db, f"SELECT 1 FROM {table} WHERE thread = ? LIMIT 1", (value,))
           for table in ("items", "sends", "item_turns")):
        return True
    return any(row.get("thread") == value and str(row.get("event", "")).startswith("watch_") for row in log)


def trace(target, db, log, entries, held, now=None):
    """The timeline for target, as (title, [Moment], notes). db is a read-only connection or None, log the turn log's
    rows, entries the work list's entries, and held the running Rook's held answer or None."""
    now = time.time() if now is None else now
    moments, notes, threads, turns, arrivals = [], [], set(), set(), set()
    title = {"thread": "thread", "work": "work entry", "turn": "turn", "text": "requests with the words"}[target.kind]
    title = f"Why: {title} {target.value}"
    entry = None
    if target.kind == "work":
        entry = work_entry(target.value, entries)
        if entry is None:
            return title, [], ["No work entry has that number or name."]
    elif target.kind == "thread" and not has_thread(target.value, db, log):
        entry = work_entry(target.value, entries)
    if entry is not None:
        title = f"Why: work entry {entry['id']}, {short(entry.get('name') or entry.get('title') or entry.get('wish'), 60)}"
        if entry.get("thread"):
            threads.add(entry["thread"])
        for key, said in (("made", "The work entry was made"), ("finished", "The work finished"),
                          ("live_at", "The work went live"), ("closed", "Rook closed the work entry")):
            if isinstance(entry.get(key), (int, float)):
                by = f" ({entry['closed_by']})" if key == "closed" and entry.get("closed_by") else ""
                moments.append(Moment(entry[key], f"{said}{by}."))
        moments.append(Moment(entry["changed"], f"Its state now: {entry['state']}."))
    elif target.kind == "thread":
        threads.add(target.value)
    elif target.kind == "turn":  # A whole id, or the first characters this trace prints.
        turns.update([r["turn"] for r in rows(db, "SELECT turn FROM requests WHERE turn LIKE ?", (target.value + "%",))]
                     or [target.value])
    else:
        words = f"%{target.value}%"
        turns.update(r["turn"] for r in rows(db, "SELECT turn FROM requests WHERE text LIKE ?", (words,)))
        threads.update(r["thread"] for r in rows(db, "SELECT thread FROM items WHERE (summary LIKE ? OR detail LIKE ?) "
                                                     "AND thread IS NOT NULL", (words, words)))
    # Mailbox items and Rook's sends of the threads.
    for thread in sorted(threads):
        for item in rows(db, "SELECT * FROM items WHERE thread = ? ORDER BY created", (thread,)):
            arrivals.add(item["created"])
            moments.append(Moment(item["created"], f"Mailbox item {item['id']} came in: a {item['kind']}, "
                                                   f"\"{short(item['summary'])}\""))
            if item["closed_at"]:
                moments.append(Moment(item["closed_at"], f"Mailbox item {item['id']} closed"
                                                         f"{': ' + short(item['resolution'], 60) if item['resolution'] else ''}."))
            if item["snoozed_until"] and item["state"] == "snoozed":
                moments.append(Moment(item["snoozed_until"], f"Mailbox item {item['id']} is snoozed until here."))
        for send in rows(db, "SELECT * FROM sends WHERE thread = ? ORDER BY at", (thread,)):
            moments.append(Moment(send["at"], f"Rook sent to the thread ({send['tool']}): {short(send['description'])}"
                                              f"{', ' + send['outcome'] if send['outcome'] else ', outcome unknown'}."))
            if send["turn"]:
                turns.add(send["turn"])
        for row in log:
            if row.get("thread") == thread and str(row.get("event", "")).startswith("watch_"):
                arrivals.add(row["at"])
                said = row.get("state") or row["event"][6:]
                moments.append(Moment(row["at"], f"The watcher saw the thread: {said}."))
    # The link table: which item went into which turn.
    linked = rows(db, f"SELECT * FROM item_turns WHERE thread IN ({','.join('?' * len(threads))}) ORDER BY at",
                  tuple(threads)) if threads else []
    linked += rows(db, f"SELECT * FROM item_turns WHERE turn IN ({','.join('?' * len(turns))}) ORDER BY at",
                   tuple(turns)) if turns else []
    for link in {r["seq"]: r for r in linked}.values():
        arrivals.add(link["arrived"])
        turns.add(link["turn"])
        moments.append(Moment(link["arrived"], f"A {link['event']} message came in for Rook to tell."))
        moments.append(Moment(link["at"], f"It went into turn {link['turn'][:8]}."))
    # Without a link, an arrival is joined to the next hand-over by time, and says so.
    if arrivals and not linked:
        rounded = {round(a) for a in arrivals}
        for row in log:
            items = row.get("items") if isinstance(row.get("items"), list) else []
            if row.get("event") in ("batch", "held_along") and any(
                    isinstance(i, dict) and i.get("arrived") in rounded for i in items) and row.get("turn"):
                turns.add(row["turn"])
                moments.append(Moment(row["at"], f"A {row['event'].replace('_', ' ')} turn {row['turn'][:8]} carried "
                                                 "a message that came in then.", guessed=True))
        for arrived in sorted(arrivals):
            handed = next((r for r in log if r.get("event") in HANDED_ROWS and r.get("turn") and
                           0 <= r["at"] - arrived <= 3600), None)
            if handed and handed["turn"] not in turns:
                turns.add(handed["turn"])
                moments.append(Moment(handed["at"], f"The next {handed['event']} turn after it was "
                                                     f"{handed['turn'][:8]}.", guessed=True))
    # What held each arrival, from the turn log.
    rounded = {round(a) for a in arrivals}
    for row in log:
        if row.get("event") in HOLD_ROWS and row.get("arrived") in rounded:
            reason = row.get("reason") or ("away" if row["event"] == "turn_held" else "")
            said = {"turn_waiting": f"It waited: {reason}.", "turn_held": "It was held: the owner was away.",
                    "turn_released": f"The hold ended after {row.get('held', '?')} s.",
                    "hold_visible": f"The hold showed as waiting: {reason}, {row.get('seconds', '?')} s so far.",
                    "turn_wait_ended": f"The wait for {reason} ended after {row.get('seconds', '?')} s."}[row["event"]]
            moments.append(Moment(row["at"], said))
    # Each turn: its request, its tools and sends, how it ended, and whether the owner heard it.
    for turn in sorted(turns):
        for request in rows(db, "SELECT * FROM requests WHERE turn = ?", (turn,)):
            moments.append(Moment(request["at"], f"Turn {turn[:8]} began, from {request['source']}: "
                                                 f"\"{short(request['text'])}\""))
            if request["state"] in ("answered", "closed") and request["answer"] is not None:
                spoken = {"ended": " The owner heard it to its end.", "cut": " Its speech was cut."}.get(
                    request["speech"], "")
                moments.append(Moment(request["updated"], f"Turn {turn[:8]} answered: \"{short(request['answer'])}\""
                                                          f"{spoken}"))
            elif request["state"] in ("interrupted", "empty"):
                moments.append(Moment(request["updated"], f"Turn {turn[:8]} ended {request['state']}"
                                                          f"{' (' + request['reason'] + ')' if request['reason'] else ''}."))
        for call in rows(db, "SELECT * FROM calls WHERE turn = ? ORDER BY at", (turn,)):
            moments.append(Moment(call["at"], f"Turn {turn[:8]} ran {call['tool']}"
                                              f"{': ' + short(call['target'], 60) if call['target'] else ''}."))
        for wait in rows(db, "SELECT * FROM waits WHERE turn = ? ORDER BY at", (turn,)):
            moments.append(Moment(wait["at"], f"Turn {turn[:8]} waited on a {wait['kind']}: {short(wait['summary'])}."))
        for spent in rows(db, "SELECT * FROM usage WHERE turn = ?", (turn,)):
            moments.append(Moment(spent["at"], f"Turn {turn[:8]} used {spent['input']} input, {spent['cache_read']} "
                                               f"cached and {spent['output']} output tokens."))
        for row in log:
            if row.get("event") == "response" and turn in (row.get("turns") or ()):
                moments.append(Moment(row["at"], f"Rook's answer to turn {turn[:8]}: "
                                                 f"\"{short(row.get('spoken') or row.get('text'))}\""))
    if not moments:
        notes.append("No record names it. It may be older than the records, or spelled another way.")
    first_log = log[0]["at"] if log else None
    if first_log is None:
        notes.append("The turn log is empty, so the holds and answers are not in this trace.")
    elif moments and min(m.at for m in moments) < first_log:
        notes.append(f"The turn log starts at {local(first_log, now)}: no record this old of holds and answers before it.")
    if any(m.guessed for m in moments):
        notes.append("Lines marked (by time) come from rows older than the link table, joined by time, not by a link.")
    if held is None:
        notes.append("Rook is not running, so what it holds now is unknown.")
    elif held.get("ok") and isinstance(held.get("held"), list):
        notes += [f"Held now: {row.get('summary')}, since {local(epoch(row.get('since')) or now, now)}. It waits for "
                  f"this: {row.get('why')}." for row in held["held"]] or ["Nothing is held now."]
    return title, sorted(moments, key=lambda m: m.at), notes


def render(title, moments, notes, now=None):
    lines = [title] + [f"{local(m.at, now)}  {m.what}{' (by time)' if m.guessed else ''}" for m in moments]
    return "\n".join(lines + ([""] + notes if notes else []))
