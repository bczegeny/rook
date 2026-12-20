"""Rook's work list: one entry per wish the owner handed to a T3 thread, kept across restarts and days.

relay.py work adds, changes and lists the entries. The thread watcher moves an entry when its thread runs, asks, stops
or finishes. The startup turn carries a few lines from it. The file holds the owner's words, so it stays private (mode 0600)
and never leaves this machine. Standard library only, so watch.py and relay.py can use it. Check its
logic with scripts/release-checks work
"""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import socket
import time
import desk
import settings  # noqa: E402
OWNER = settings.OWNER_TOKEN  # The owner's name, filled in when the text leaves Rook.
OWNER_START = settings.OWNER_START_TOKEN  # The same, as the first word of a sentence.


def worklist():
    """The work list file, under the state folder as it is at the call, not at import."""
    return Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "rook/work.json"


def _local_machine():
    """Name of the local machine from user machines.json (empty run prefix), else this host's short name."""
    cfg = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "rook/machines.json"
    try:
        table = json.loads(cfg.read_text())
    except (OSError, ValueError):
        table = None
    if isinstance(table, dict):
        for name, entry in table.items():
            if (isinstance(name, str) and name.strip() and isinstance(entry, dict)
                    and entry.get("t3") and not (entry.get("run") or [])):
                return one_line(name)
    try:
        host = socket.gethostname().split(".")[0].strip()
    except OSError:
        host = ""
    return host or "local"
STATES = ("drafted", "sent", "running", "waiting", "done", "live", "dropped")
OPEN = ("drafted", "sent", "running", "waiting")
FINISHED = ("done", "live")
# A finished entry leaves the default listing this long after it finished. It stays in the file.
WEEK = 7 * 86400
STALE_FAILED_DRAFT = 86400  # Failed unsent drafts auto-retire after 24 hours.
STALE_UNCONFIRMED_DRAFT = 6 * 3600  # Attempted sends never confirmed in T3 Code auto-retire after 6 hours.
STALE_RUNNING = 3 * 86400  # Unwatched running/sent entries auto-close after 3 days.
STALE_COMPLETED_RUNNING = 2 * 3600  # Unwatched running/sent entries whose thread completed in T3 close after 2 hours.
STALE_UNSENT_DRAFT = STALE_RUNNING  # Unsent drafts with no send auto-retire after 3 days.
STALE_ORPHAN = 5 * 86400  # Running/sent entries with no change for 5 days auto-close even without watcher state.
SETTLED_GRACE_SECONDS = 300  # Allow post-send watcher bookkeeping right after settledAt.
LINE = 300  # A one-line field is cut to this many characters.
BRIEF = 20000  # The longest brief the list keeps.
# The watcher's words for what a thread waits on: a question or approval in T3 Code, one that may have lapsed when
# the run ended after it, and a decision its report asks for. The first two name no one, so a plain match finds them.
NEEDS = "an answer or approval in T3 Code"
LAPSED = "a check of a question the thread asked before its run ended"
DECISION = f"{OWNER_START}'s decision: "


def asks(waits_on):
    """Whether an entry waits on the owner's answer to a thread's question."""
    return waits_on in (NEEDS, LAPSED)


class Unreadable(Exception):
    """The file exists but is not a work list. Nothing writes over it, so no entry is lost."""


def empty():
    return {"next_id": 1, "entries": []}


def well_formed(entry):
    """Whether an entry has every field the list's code reads, each of a type it can use. A hand edit can break that.
    Null or blank machine is accepted here and normalized to the local machine on load so legacy drafts never brick
    work.json."""
    def number(value):
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return (isinstance(entry, dict) and isinstance(entry.get("id"), int) and not isinstance(entry.get("id"), bool)
            and entry.get("state") in STATES
            and isinstance(entry.get("machine"), (str, type(None)))
            and isinstance(entry.get("thread"), (str, type(None)))
            and number(entry.get("changed")) and (entry["state"] not in FINISHED or number(entry.get("finished")))
            and all(entry.get(key) is None or number(entry[key]) for key in ("finished", "live_at", "quiet_since"))
            and all(isinstance(entry.get(key), (str, type(None))) for key in ("news", "try", "waits_on", "name", "send")))


def _heal_entry(entry):
    """Normalize null/blank machine and missing nullable thread on an entry. Return True when modified."""
    if not isinstance(entry, dict):
        return False
    healed = False
    raw_machine = entry.get("machine")
    if not isinstance(raw_machine, str) or not raw_machine.strip():
        entry["machine"] = _local_machine()
        healed = True
    if "thread" not in entry:
        entry["thread"] = None
        healed = True
    return healed


def _load(path=None):
    """Read and validate the list, returning (data, healed). A missing file is an empty list. A damaged one, or one
    with an odd entry, raises Unreadable, so every reader leaves it out and nothing writes over it."""
    path = worklist() if path is None else path
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return empty(), False
    except (OSError, ValueError) as error:
        raise Unreadable(f"Rook's work list at {path} cannot be read ({error}), so nothing changed.") from None
    if not (isinstance(data, dict) and isinstance(data.get("next_id"), int) and not isinstance(data.get("next_id"), bool)
            and isinstance(data.get("entries"), list) and all(well_formed(e) for e in data["entries"])):
        raise Unreadable(f"Rook's work list at {path} is not in the list's shape, so nothing changed.")
    healed = False
    for entry in data["entries"]:
        if _heal_entry(entry):
            healed = True
    return data, healed


def load(path=None):
    """The list, as {"next_id", "entries"}. A missing file is an empty list. Legacy entries with null/blank machine
    self-heal to the local machine on load instead of bricking the whole file. A genuinely damaged file raises
    Unreadable, so every reader leaves it out and nothing writes over it."""
    return _load(path)[0]


def save(data, path=None):
    """Write the list atomically, private to the owner. Normalizes entries so null/blank machine is never written."""
    for entry in data.get("entries") or ():
        _heal_entry(entry)
    path = worklist() if path is None else path
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    with os.fdopen(desk.open_file(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as out:
        desk.fchmod(out.fileno(), 0o600)
        json.dump(data, out, indent=1)
    temp.replace(path)


@contextmanager
def changing(path=None):
    """Load the list under a lock, let the caller change it, and save it when it changed (or self-healed on load).
    relay.py and the watcher both write it, so each change holds the lock from its read to its write."""
    path = worklist() if path is None else path
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with os.fdopen(desk.open_file(path.with_suffix(".lock"), os.O_WRONLY | os.O_CREAT, 0o600), "w") as lock:
        desk.lock_file(lock)
        data, healed = _load(path)
        before = json.dumps(data)
        yield data
        if healed or json.dumps(data) != before:
            save(data, path)


def one_line(text):
    text = " ".join(str(text).split())
    return text if len(text) <= LINE else text[:LINE - 3] + "..."


def wish_form(text):
    """A wish in the one form the list keeps, as add() saves it, or None when it is empty. Every path compares wishes
    in this form, so a send's own draft is always found."""
    return one_line(text) if str(text or "").strip() else None


def find(data, number):
    return next((e for e in data["entries"] if e["id"] == number), None)


def is_open(entry):
    """Open means not closed by Rook and not dropped. A finished entry stays open until Rook tells the owner."""
    return not entry.get("closed") and entry.get("state") != "dropped"


def _machine_name(machine):
    """Return a non-empty single-line machine name, falling back to this host's local machine."""
    return one_line(machine) if isinstance(machine, str) and machine.strip() else _local_machine()


def change(entry, fields, by, now):
    """Apply fields to an entry. link adds one link. Leaving waiting clears what it waited on, and reaching done or
    live records when."""
    for key, value in fields.items():
        if key == "link":
            entry["links"] = [link for link in entry.get("links") or () if link != value] + [value]
        elif key == "machine":
            if isinstance(value, str) and value.strip():
                entry["machine"] = one_line(value)
            elif not isinstance(entry.get("machine"), str) or not entry["machine"].strip():
                entry["machine"] = _local_machine()
        elif key in ("brief", "name"):  # A name stays as written, so the thread's exact match still finds it.
            entry[key] = name_form(value) if key == "name" else value
        else:
            entry[key] = one_line(value) if isinstance(value, str) else value
    if entry["state"] != "waiting" and "waits_on" not in fields:
        entry["waits_on"] = None
    if entry["state"] != "running":
        entry.pop("quiet_since", None)
    if entry["state"] in FINISHED:
        entry["finished"] = entry.get("finished") or now
    elif entry["state"] in OPEN:
        entry["finished"] = None
    if entry["state"] == "live":
        entry["live_at"] = entry.get("live_at") or now
    entry["changed"], entry["changed_by"] = now, by
    return entry


def add(data, fields, by, now):
    """Add an entry. A wish Rook adds is a draft until its send works. A thread's own entry is running."""
    entry = {"id": data["next_id"], "wish": None, "project": None, "machine": _local_machine(), "thread": None, "title": None,
             "thread_link": None, "done_means": None, "state": "running" if by.startswith("thread ") else "drafted",
             "waits_on": None, "links": [], "news": None, "brief": None, "commit": None, "try": None,
             "made": now, "changed": now, "finished": None, "live_at": None, "closed": None, "by": by, "changed_by": by}
    data["next_id"] += 1
    data["entries"].append(entry)
    return change(entry, fields, by, now)


def named(message):
    """The work number a brief names in its "Work N on Rook's list." line, or None."""
    found = re.search(r"^Work (\d+) on Rook's list\.", str(message or ""), re.M)
    return int(found[1]) if found else None


# The line that begins a brief of new work, with the short name Voice gives it, and the brief's quote of the owner
# and its done line, from which Rook's code fills the entry of a send it sees.
# One pattern for the marker: any case and spacing, a straight or curly apostrophe, and the rest of the line as the name.
NEW_WORK = re.compile(r"\bnew[ \t]+work[ \t]+on[ \t]+rook['’]s[ \t]+list\b[ \t]*(?::[ \t]*([^\n]*))?", re.I)
SAID = re.compile(r"^[^\n]*?\bsaid: [\"“](.+)[\"”][ \t]*$", re.M | re.I)
DONE_MEANS = re.compile(r"\bDone means: ([^\n]+)")
# The brief template's line for a new request in a continued thread, which answers no wait of the thread's earlier
# work, on the work list or in the mailbox. Any other send to the thread, such as one that says "This continues the
# work above.", answers it.
NEW_REQUEST = re.compile(r"\bthis[ \t]+is[ \t]+a[ \t]+new[ \t]+request[ \t]+in[ \t]+this[ \t]+thread\b", re.I)
SUPERSEDED = "answered, and later work on its thread carries it on"
# Boilerplate headers in handoff briefs that should never become the entry's displayed wish or title.
BOILERPLATE_LINE = re.compile(
    r"^(?:"
    r"(?:[^\n:]{1,40}['’]s\s+)?(?:verbatim\s+)?words(?:\s*\([^)]*\))?:?"
    r"|rook['’]s\s+reading(?:\s+and\s+[^\n:]{1,40})?:?"
    r"|from\s+rook(?:,[^\n]*)?\.?"
    r"|this\s+(?:is\s+a\s+new\s+request\s+in\s+this\s+thread|continues\s+the\s+work\s+above)\.?"
    r")\s*$",
    re.I,
)


def is_boilerplate(text):
    """Whether text is only a handoff header such as "Owner's verbatim words:" rather than a real task summary."""
    return bool(isinstance(text, str) and BOILERPLATE_LINE.match(text.strip()))


def _clean_utterance(line_text):
    """Strip list bullets and wrapping quote pairs from a fallback brief line before sentence splitting."""
    text = re.sub(r"^[-*•]\s+", "", line_text.strip())
    if len(text) >= 2 and ((text[0] == '"' and text[-1] == '"') or (text[0] == "“" and text[-1] == "”")):
        text = text[1:-1].strip()
    return text


def display_title(entry):
    """Short human title for an entry: its explicit work name (or marker in brief), else a non-boilerplate wish,
    else the first meaningful line recovered from brief, else the thread title."""
    raw_name = entry.get("name")
    raw_brief = entry.get("brief")
    name = (name_form(raw_name) if isinstance(raw_name, str) else "") or (
        marked(raw_brief) if isinstance(raw_brief, str) else ""
    ) or ""
    if name:
        return one_line(name)
    raw_wish = entry.get("wish")
    wish = wish_form(raw_wish) if isinstance(raw_wish, str) else None
    if wish and not is_boilerplate(wish):
        return wish
    if isinstance(raw_brief, str) and raw_brief:
        recovered = from_send(raw_brief).get("wish")
        if recovered and not is_boilerplate(recovered):
            return recovered
    raw_title = entry.get("title")
    title = wish_form(raw_title) if isinstance(raw_title, str) else None
    if title and not is_boilerplate(title):
        return title
    return None if is_boilerplate(wish) else wish


def name_form(text):
    """A work name in the one form it is kept and looked up by: as written, without the white space around it and the
    periods that end it."""
    return str(text or "").strip().rstrip(".").rstrip()


def marked(message):
    """The name on a brief's "New work on Rook's list: <name>." line, in name_form: "" when the line has none, None
    without the line."""
    found = NEW_WORK.search(str(message or ""))
    return None if not found else name_form(found[1])


def from_send(message):
    """The entry fields a send's brief gives: the owner's words it quotes, its done line, and its short name."""
    text = str(message or "")
    said = SAID.search(text)
    body_lines = [rest for part in NEW_WORK.sub("", text, count=1).splitlines()
                  if (rest := part.strip()) and not is_boilerplate(rest)]
    first_line = _clean_utterance(body_lines[0]) if body_lines else ""
    first = re.split(r"(?<=[.!?])\s", first_line, maxsplit=1)[0]  # Without a said line: first meaningful sentence.
    fields = {"wish": wish_form(said[1] if said else first), "brief": text if len(text) <= BRIEF else None}
    if done := DONE_MEANS.search(text):
        fields["done_means"] = done[1]
    if name := marked(text):
        fields["name"] = name
    if NEW_REQUEST.search(text):  # Kept apart, since a brief too long to keep would lose it.
        fields["new_request"] = True
    return fields


def for_send(data, tool, machine, thread, title, message, key, by, now, project=None):
    """The entry a send to a T3 thread belongs to, added when it is new work, or None for an answer to a question
    with no entry. tool is the T3 tool's short name. An entry this send adds, or a draft it takes, keeps the send's key.
    A brief that names "Work N on Rook's list." joins N. A launch takes an untaken draft with its title, as work add
    --role leaves it. A brief marked as new work takes an untaken draft for its thread, else adds one. Any other send,
    such as a follow-up or a correction, joins the thread's newest open entry, and adds one when the thread has no open
    entry, so every send has its entry and a busy thread is always on the list."""
    machine = _machine_name(machine)
    if (number := named(message)) and (entry := find(data, number)):
        return entry
    if entry := next((e for e in data["entries"] if key and e.get("send") == key), None):
        return entry
    mine = [e for e in data["entries"] if e["machine"] == machine and thread and e["thread"] == thread]
    if tool == "t3_pending_request":
        return next((e for e in reversed(mine) if is_open(e) and e["state"] == "waiting"), None)
    untaken = [e for e in data["entries"] if is_open(e) and e["state"] == "drafted" and not e.get("send")
               and e["machine"] == machine and (e["thread"] == thread if thread else title and e["title"] == title)]
    if tool == "t3_thread_launch" or marked(message) is not None:
        entry = untaken[-1] if untaken else None
    else:
        if entry := next((e for e in reversed(mine) if is_open(e) and e["state"] in OPEN), None):
            return entry
    fields = {key_: value for key_, value in from_send(message).items() if value}
    if entry:
        for field, value in fields.items():
            if field == "brief" or not entry.get(field):
                entry[field] = value
    else:
        entry = add(data, {**fields, "project": project, "thread": thread, "title": title, "machine": machine}, by, now)
    entry["send"] = key
    return entry


def send_failed(data, key):
    """The send that owns a draft failed: the draft says so, and stays a draft."""
    for entry in data["entries"]:
        if key and entry.get("send") == key and entry["state"] == "drafted":
            entry["failed"] = True


def failed_draft(data, machine, thread, wish):
    """The open draft whose own send failed with this wish to this thread, which a retry takes over, or None. An empty
    wish matches nothing."""
    machine = _machine_name(machine)
    if not (wish := wish_form(wish)):
        return None
    return next((e for e in reversed(data["entries"]) if e.get("failed") and e["state"] == "drafted" and is_open(e)
                 and (e["machine"], e["thread"], wish_form(e.get("wish"))) == (machine, thread, wish)), None)


def supersede(data, kept, now):
    """A send that landed took over the drafts whose own sends failed with the same wish to the same thread: an exact
    retry. Each is dropped and closed, so it stays in the file but not in the list. An empty wish matches nothing."""
    wish = wish_form(kept.get("wish"))
    for entry in data["entries"]:
        if (wish and entry is not kept and entry.get("failed") and entry["state"] == "drafted" and is_open(entry)
                and (entry["machine"], entry["thread"], wish_form(entry.get("wish"))) == (kept["machine"], kept["thread"], wish)):
            change(entry, {"state": "dropped", "news": "sent again"}, "rook", now)
            entry["closed"], entry["closed_by"] = now, "sent again"


def unheard(data, machine=None, thread=None):
    """Finished entries the owner has not heard yet: done or live, and not closed. machine and thread limit them to one
    thread."""
    if thread is not None:
        machine = _machine_name(machine)
    return [e for e in data["entries"] if e["state"] in FINISHED and not e.get("closed")
            and (thread is None or (e["machine"], e["thread"]) == (machine, thread))]


def heard(data, ids, now):
    """The owner heard a turn that carried these entries' outcomes to its end: each one still finished closes. Closing
    keeps the entry in the file, and changes no state. Return the ids it closed."""
    closed = []
    for entry in data["entries"]:
        if entry["id"] in ids and entry["state"] in FINISHED and not entry.get("closed"):
            entry["closed"], entry["closed_by"] = now, "heard"
            closed.append(entry["id"])
    return closed


def close_by_ids(ids, *, conn, path=None, now=None):
    """Close finished work and its promises during the mailbox write. A retry also settles outstanding promises."""
    import journal
    now = time.time() if now is None else now
    wanted = {str(number) for number in ids if number is not None}
    if not wanted:
        return []
    with changing(path) as data:
        finished = [e for e in data["entries"] if str(e["id"]) in wanted and e["state"] in FINISHED]
        closed = heard(data, {e["id"] for e in finished}, now)
        journal.close_promises(conn, [e["id"] for e in finished if e.get("closed_by") == "heard"], now)
        return closed


def landing_line(entry):
    """One line for an entry that went live: its project, what landed and its commit."""
    about = (entry.get("name") if isinstance(entry.get("name"), str) and entry.get("name").strip() else None) or display_title(entry)
    text = f"Landed in {where(entry)}: {sentence(about)}" if about else f"Landed in {where(entry)}."
    return text + (f" Commit {entry['commit']}." if entry.get("commit") else "")


def landings(data, project, since):
    """The project's entries that went live since then, oldest first."""
    return sorted((e for e in data["entries"] if e["state"] == "live" and e.get("project") == project
                   and (e.get("live_at") or e["changed"]) >= since), key=lambda e: e.get("live_at") or e["changed"])


def with_commit(data, machine, thread, number=None):
    """The entry a send to a thread resumes, when it carries a commit: the entry the brief names, else the thread's
    newest entry with a commit. None without one."""
    machine = _machine_name(machine)
    named = find(data, number) if number is not None else None
    if named and named.get("commit"):
        return named
    return next((e for e in reversed(data["entries"]) if e.get("commit") and thread
                 and (e["machine"], e["thread"]) == (machine, thread)), None)


def overlap_line(entry, commits):
    """The line a resume carries: the later commits on the default branch that touch the files the entry's commit
    changed, by subject. It claims nothing more."""
    return (f"Later commits on the default branch of {where(entry)} touch files that commit {entry['commit']} changed: "
            + "; ".join(commits) + ". A branch commit is not a landing, and a squash merge lists the thread's own change.")


def thread_sent(data, machine, thread, title, delivery, now, number=None):
    """A send to a thread worked. A draft for that thread, or for a new thread with that title, is sent: running when
    the send started or steered a run, else sent. number, from the brief, limits that to the one entry it names.
    Without it, a draft that one send owns is left to that send's own result, so a failed send's draft stays a draft.
    The send is the owner's answer to the thread, unless it starts the draft of a new request in the thread. It
    answers each entry of the thread that waits on the owner: the entry it names, or with no number every such entry,
    runs again, and each other one closes as done, superseded, since newer work carries it on. A number whose entry is
    gone or closed changes nothing, since a late look at an old send answers nothing now."""
    machine = _machine_name(machine)
    own = find(data, number) if number is not None else None
    if number is not None and not (own and is_open(own)):
        return
    answers = not (own and own["state"] == "drafted" and (
        own.get("new_request") or NEW_REQUEST.search(own.get("brief") or "")))
    for entry in data["entries"]:
        if not is_open(entry) or entry["machine"] != machine:
            continue
        answered = answers and entry["thread"] == thread and owner_wait(entry)
        if number is not None and entry is not own:
            if answered:
                supersede_wait(entry, now)
        elif (answered or entry["state"] == "drafted" and (
                (number is not None and (entry["thread"] == thread or not entry["thread"]))
                or (number is None and not entry.get("send") and (
                    entry["thread"] == thread or not entry["thread"] and title and entry["title"] == title)))):
            fields = {"thread": thread, "state": "running" if delivery in ("started", "steered") else "sent"}
            if title and not entry.get("title"):
                fields["title"] = title
            change(entry, fields, "watcher", now)


def thread_title(data, machine, thread, title, now):
    """Update the stored T3 title on open entries for (machine, thread) once T3 generates or renames the thread."""
    if not thread or not isinstance(title, str) or not (clean_title := " ".join(title.split())):
        return
    machine = _machine_name(machine)
    for entry in data["entries"]:
        if is_open(entry) and entry["machine"] == machine and entry["thread"] == thread and entry.get("title") != clean_title:
            change(entry, {"title": clean_title}, "watcher", now)


def owner_wait(entry):
    """Whether an open entry waits on the owner in a way a send to its thread answers: the thread's own wait text, a
    decision, a stop, or a question that may have lapsed. A question still open in T3 Code waits for T3 to take its
    answer, since a send queues behind it."""
    return is_open(entry) and entry["state"] == "waiting" and entry.get("waits_on") != NEEDS


def supersede_wait(entry, now):
    """The owner answered the entry's wait, and later work on its thread carries it on: it closes as done."""
    change(entry, {"state": "done", "news": SUPERSEDED}, "watcher", now)
    entry["closed"], entry["closed_by"] = now, "superseded"


def thread_news(data, machine, thread, state, news, outcome, now):
    """The watcher read a thread. state is the watcher's: busy, needs, decision, finished, held, a stopped state, or
    news. outcome is its words for that state, for a decision the question, and for held what the thread still waits
    on. A busy thread moves sent entries, and the waits the watcher set, to running. held, a turn end while T3 still
    holds work for the thread, keeps sent and running entries running with what it waits on, never done. news, from a
    delegated child, changes only the news. Any other state moves
    sent, running and waiting entries: finished to done, the rest to waiting on the owner. A finish never ends a wait
    on the owner, since only the owner's answer does: an entry that waits on the thread's question waits on a check of
    it instead, since the request may have lapsed, and any other wait stays as it is. The watcher sends busy first
    when a user message shows the owner answered. A draft and a finished entry stay as they are."""
    machine = _machine_name(machine)
    for entry in data["entries"]:
        if not is_open(entry) or entry["machine"] != machine or entry["thread"] != thread:
            continue
        if state == "busy":
            if entry["state"] == "sent" or entry["state"] == "waiting" and entry.get("changed_by") == "watcher":
                change(entry, {"state": "running"}, "watcher", now)
        elif state == "news":
            if news and entry["state"] in OPEN:
                entry["news"] = one_line(news)
        elif state == "held":
            if entry["state"] in ("sent", "running"):
                change(entry, {"state": "running", "waits_on": outcome, **({"news": news} if news else {})}, "watcher", now)
        elif entry["state"] in ("sent", "running", "waiting"):
            asked = entry["state"] == "waiting" and asks(entry.get("waits_on")) and state != "needs"
            if state == "finished" and entry["state"] == "waiting" and not asked:
                continue
            # Rook's own words render as they are saved; the thread's outcome stays as it came.
            fields = {"state": "waiting", "waits_on": settings.render(DECISION) + outcome} if state == "decision" else {
                "state": "waiting", "waits_on": LAPSED} if asked else {"state": "done"} if state == "finished" else {
                "state": "waiting", "waits_on": NEEDS if state == "needs" else settings.render(f"{OWNER}, since the thread ") + outcome}
            if news:
                fields["news"] = news
            change(entry, fields, "watcher", now)


def thread_quiet(data, machine, thread, since, now):
    """The watcher's silent mark on a running entry: since when its thread has shown nothing new, or None. Nothing
    else changes, so the entry keeps its state and its place in the list."""
    machine = _machine_name(machine)
    for entry in data["entries"]:
        if is_open(entry) and entry["state"] == "running" and entry["machine"] == machine and entry["thread"] == thread:
            if since:
                entry["quiet_since"] = since
            else:
                entry.pop("quiet_since", None)


def thread_gone(data, machine, thread, reason, now):
    """The watcher dropped a thread because it is gone/deleted: drop its open running/sent work entries without
    stamping closed so promise_item can still deliver any open promises on that thread."""
    machine = _machine_name(machine)
    dropped = []
    for entry in data["entries"]:
        if (is_open(entry) and entry["state"] in ("running", "sent")
                and entry["machine"] == machine and entry["thread"] == thread):
            change(entry, {"state": "dropped", "news": reason or "Thread is no longer available."}, "watcher", now)
            dropped.append(entry["id"])
    return dropped


def thread_settled(data, machine, thread, now, settled_at=None):
    """A thread was settled in T3 Code: close open work entries for (machine, thread). When settled_at is given,
    skip a brand-new entry created well after settled_at (so a fresh follow-up waking a settled build thread stays
    open), while still retiring entries predating settled_at, post-send bookkeeping within SETTLED_GRACE_SECONDS, or
    entries idle for at least STALE_UNCONFIRMED_DRAFT."""
    if not thread:
        return []
    machine = _machine_name(machine)
    closed = []
    for entry in data["entries"]:
        if not is_open(entry) or entry["state"] not in OPEN:
            continue
        if entry["machine"] != machine or entry["thread"] != thread:
            continue
        if (settled_at is not None and entry["changed"] > settled_at + SETTLED_GRACE_SECONDS
                and now - entry["changed"] < STALE_UNCONFIRMED_DRAFT):
            continue
        if entry["state"] == "drafted":
            change(entry, {"state": "dropped", "news": "Thread settled."}, "watcher", now)
        else:
            fields = {"state": "done"}
            if not entry.get("news"):
                fields["news"] = "Thread settled."
            change(entry, fields, "watcher", now)
        entry["closed"], entry["closed_by"] = now, "settled"
        closed.append(entry["id"])
    return closed


def _commit_merged(commit, merged_commits):
    if not commit or not isinstance(commit, str):
        return False
    c = commit.strip().lower()
    if len(c) < 7 or not re.fullmatch(r"[0-9a-f]+", c):
        return False
    return any(len(m) >= 7 and (m.startswith(c) or c.startswith(m)) for m in merged_commits)


def reconcile(data, active_threads=None, now=None, merged_commits=None, settled_threads=None, gone_threads=None,
              completed_threads=None):
    """Heal boilerplate wishes on open entries and retire stale drafts, stale unwatched/idle running entries,
    settled, completed, or deleted threads, and entries whose commits have merged. Returns the list of entry ids modified."""
    now = time.time() if now is None else now
    active = None if active_threads is None else {(_machine_name(m), t) for m, t in active_threads if t}
    merged = {str(c).strip().lower() for c in (merged_commits or ()) if len(str(c).strip()) >= 7}
    if isinstance(settled_threads, dict):
        settled_map = {(_machine_name(m), t): ts for (m, t), ts in settled_threads.items() if t}
    else:
        settled_map = {(_machine_name(m), t): None for m, t in (settled_threads or ()) if t}
    if isinstance(completed_threads, dict):
        completed_map = {(_machine_name(m), t): ts for (m, t), ts in completed_threads.items() if t}
    else:
        completed_map = {(_machine_name(m), t): None for m, t in (completed_threads or ()) if t}
    gone = {(_machine_name(m), t) for m, t in (gone_threads or ()) if t}
    touched = []
    for (m, t), ts in settled_map.items():
        touched.extend(thread_settled(data, m, t, now, settled_at=ts))
    for entry in data["entries"]:
        if not is_open(entry):
            continue
        changed = False
        # 1. Heal boilerplate wish / missing name from brief on existing open entries.
        if entry.get("brief") and (is_boilerplate(entry.get("wish")) or not entry.get("name")):
            parsed = from_send(entry["brief"])
            if not entry.get("name") and parsed.get("name"):
                entry["name"] = parsed["name"]
                changed = True
            if is_boilerplate(entry.get("wish")) and parsed.get("wish") and not is_boilerplate(parsed["wish"]):
                entry["wish"] = parsed["wish"]
                changed = True
        age = now - entry["changed"]
        state = entry["state"]
        key = (entry["machine"], entry.get("thread"))
        # 1b. Retire open entries whose T3 thread is confirmed deleted/gone.
        if key in gone and state in OPEN:
            change(entry, {"state": "dropped", "news": "Retired automatically: thread is no longer available."},
                   "rook", now)
            entry["closed"], entry["closed_by"] = now, "gone"
            touched.append(entry["id"])
            continue
        # 2. Auto-retire stale failed, unconfirmed, or forgotten unsent drafts.
        if state == "drafted":
            if entry.get("failed") and age >= STALE_FAILED_DRAFT:
                change(entry, {"state": "dropped", "news": "Retired stale failed draft."}, "rook", now)
                entry["closed"], entry["closed_by"] = now, "stale draft"
                touched.append(entry["id"])
                continue
            if entry.get("send") and not entry.get("failed") and age >= STALE_UNCONFIRMED_DRAFT:
                change(entry, {"state": "dropped", "news": "Retired automatically: send was never confirmed in T3 Code."},
                       "rook", now)
                entry["closed"], entry["closed_by"] = now, "stale send"
                touched.append(entry["id"])
                continue
            if (not entry.get("send") and age >= STALE_UNSENT_DRAFT
                    and entry.get("kind") != "wish" and not entry.get("mailbox_id")):
                change(entry, {"state": "dropped", "news": "Retired stale unsent draft."}, "rook", now)
                entry["closed"], entry["closed_by"] = now, "stale draft"
                touched.append(entry["id"])
                continue
        # 3. Auto-close running/sent (or aged finished) entries whose commit is already merged into main;
        # never auto-close a wait on the owner or a fresh unheard finish.
        if merged and _commit_merged(entry.get("commit"), merged) and (
                state in ("running", "sent")
                or (state in FINISHED and now - (entry.get("finished") or entry["changed"]) >= STALE_FAILED_DRAFT)):
            if state not in FINISHED:
                change(entry, {"state": "done", "news": "Closed automatically: commit is on main."}, "rook", now)
            entry["closed"], entry["closed_by"] = now, "merged"
            touched.append(entry["id"])
            continue
        # 4. Auto-retire multi-day stale running/sent entries whose thread is no longer actively watched.
        # Drop rather than stamping done so abandoned threads never crowd Panel Recent Work or --since today.
        is_watched = active is not None and key in active
        if state in ("running", "sent") and not is_watched and (
                (active is not None and age >= STALE_RUNNING) or age >= STALE_ORPHAN):
            change(entry, {"state": "dropped", "news": "Retired automatically: thread idle or unwatched for days."},
                   "rook", now)
            entry["closed"], entry["closed_by"] = now, "stale"
            touched.append(entry["id"])
            continue
        # 4b. Auto-close unwatched running/sent entries (such as idle needs_only build threads) once T3 confirms the
        # thread completed with no active run, no pending requests, and no held work for STALE_COMPLETED_RUNNING.
        if state in ("running", "sent") and not is_watched and key in completed_map and age >= STALE_COMPLETED_RUNNING:
            comp_ts = completed_map[key]
            if comp_ts is None or comp_ts >= entry["changed"] - SETTLED_GRACE_SECONDS:
                fields = {"state": "done"}
                if not entry.get("news"):
                    fields["news"] = "Closed automatically: thread completed in T3 Code."
                change(entry, fields, "watcher", now)
                entry["closed"], entry["closed_by"] = now, "completed"
                touched.append(entry["id"])
                continue
        if changed:
            touched.append(entry["id"])
    return touched


def when(at, now):
    """A time to read aloud: the clock today, the day and clock this week, else the date."""
    if time.strftime("%Y%m%d", time.localtime(at)) == time.strftime("%Y%m%d", time.localtime(now)):
        return time.strftime("%H:%M", time.localtime(at))
    return desk.local_date("%A %H:%M" if now - at < WEEK - 86400 else "{day} %B", at)


def sentence(text):
    text = text.strip()
    return text if text.endswith((".", "!", "?", "...")) else text + "."


def where(entry):
    """The entry's project, with its machine when it is not this machine."""
    project = entry.get("project") or "No project"
    return project if entry["machine"] == _local_machine() else f"{project} on {entry['machine']}"


def line(entry, now, prefer_name=False):
    """One short line for an entry, made to be read aloud or pasted."""
    drafted = ("Drafted and not sent" if not entry.get("send") else "Drafted and not sent: its send failed"
               if entry.get("failed") else "Sent, and Rook has not seen it arrive yet")
    state = {"drafted": drafted, "waiting": f"Waiting on {entry.get('waits_on') or settings.render(OWNER)}",
             "live": f"Live since {when(entry.get('live_at') or entry['changed'], now)}"}.get(
                 entry["state"], entry["state"].capitalize())
    if entry["state"] == "running" and entry.get("waits_on"):  # Its thread's turn ended, and T3 still holds its work.
        state = f"Running, and its thread waits on {entry['waits_on']}"
    source = ", from its thread" if str(entry.get("by")).startswith("thread ") else ""
    place = where(entry)
    raw_wish = wish_form(entry.get("wish"))
    about = display_title(entry) if (prefer_name or not raw_wish or is_boilerplate(raw_wish)) else raw_wish
    wish = sentence(about) if about else ""
    text = f"{place}: {wish}" if wish else f"{place}."
    text += f" {sentence(state + source)}"
    if entry.get("commit"):
        text += f" Commit {entry['commit']}."
    if entry.get("try"):
        text += f" Try: {sentence(entry['try'])}"
    elif entry.get("news"):
        text += f" News: {sentence(entry['news'])}"
    if entry["state"] == "running" and entry.get("quiet_since"):
        text += f" Quiet since {when(entry['quiet_since'], now)}."
    if entry["state"] != "live":
        text += f" Changed {when(entry['changed'], now)}."
    return f"{text} [id {entry['id']}]"


# The default listing's order: what waits on the owner, then drafts, then what finished, then what runs.
RANK = {"waiting": 0, "drafted": 1, "done": 2, "live": 2, "running": 3, "sent": 3}


def listing(data, now, everything=False, since=None):
    """The entries a listing shows. By default: open entries, without finished ones older than a week. since: what
    finished or went live since then, closed or not. everything: every entry."""
    entries = data["entries"]
    if everything:
        return sorted(entries, key=lambda e: e["id"])
    if since is not None:
        return sorted((e for e in entries if e["state"] in FINISHED and (e.get("finished") or 0) >= since),
                      key=lambda e: e["finished"])
    return sorted((e for e in entries if is_open(e) and not (e["state"] in FINISHED and now - (e.get("finished") or now) > WEEK)),
                  key=lambda e: (RANK.get(e["state"], 9), e["changed"]))


def catch_up(data, since, now):
    """The startup turn's lines from the list, or "" when nothing is open: what waits on the owner, what finished that
    they have not heard yet, and what still runs. since is kept for callers: a finished entry shows until it is heard."""
    shown = listing(data, now)
    groups = ((settings.render(f"Waits on {OWNER}"), [e for e in shown if e["state"] in ("waiting", "drafted")]),
              (settings.render(f"Finished, not yet told to {OWNER}"), sorted(unheard(data), key=lambda e: e["finished"])),
              ("Still running", [e for e in shown if e["state"] in ("sent", "running")]))
    lines = []
    for name, entries in groups:
        if entries:
            lines.append(f"{name}:")
            lines += [f"- {line(e, now, prefer_name=True)}" for e in entries]
    return "\n".join(lines)


def finished_ids(text):
    """The ids of the entries a turn's text lists under catch_up's "Finished, not yet told" heading."""
    found = re.search(r"^Finished, not yet told to [^\n]*:\n((?:- [^\n]*\n?)*)", str(text or ""), re.M)
    return [int(n) for n in re.findall(r"\[id (\d+)\]$", found[1], re.M)] if found else []


def check():
    """The self-check of the list's logic, on a scratch folder."""
    import tempfile
    assert asks(NEEDS) and asks(LAPSED) and not asks("other")
    now = time.time()
    data = empty()
    a = add(data, {"wish": "fix the export rounding", "project": "acme-demo", "machine": "nimbus-pc",
                   "thread": "t-1", "brief": "Brief A"}, "rook", now)
    b = add(data, {"wish": "add a dark theme", "project": "acme-demo", "machine": "nimbus-pc",
                   "title": "Dark theme"}, "rook", now)
    c = add(data, {"wish": "rename the settings page", "project": "zz-shop"}, "rook", now)
    assert [e["id"] for e in data["entries"]] == [1, 2, 3] and a["state"] == "drafted" and a["brief"] == "Brief A"
    thread_sent(data, "nimbus-pc", "t-1", None, "steered", now)  # A send to a thread its draft names.
    thread_sent(data, "nimbus-pc", "t-2", "Dark theme", "queued", now)  # A launch, matched by its title.
    thread_sent(data, "oak", "t-9", "Other", "started", now)  # No draft fits: nothing changes.
    assert (a["state"], b["state"], b["thread"], c["state"]) == ("running", "sent", "t-2", "drafted")
    thread_news(data, "nimbus-pc", "t-2", "busy", None, None, now)
    thread_news(data, "nimbus-pc", "t-1", "needs", "Which file?", "is waiting", now + 1)
    assert b["state"] == "running" and a["state"] == "waiting" and a["waits_on"] == NEEDS and a["news"] == "Which file?"
    thread_news(data, "nimbus-pc", "t-1", "busy", None, None, now + 2)  # The owner answered: running again.
    assert a["state"] == "running" and a["waits_on"] is None
    thread_news(data, "nimbus-pc", "t-1", "failed", "", "stopped with a failure", now + 3)
    assert a["state"] == "waiting" and "failure" in a["waits_on"] and a["news"] == "Which file?"
    change(a, {"state": "waiting", "waits_on": "a reviewer's approval"}, "rook", now + 4)
    thread_news(data, "nimbus-pc", "t-1", "busy", None, None, now + 5)  # A wait Rook set stays.
    assert a["state"] == "waiting" and a["waits_on"] == "a reviewer's approval"
    # A turn end while T3 still holds work is not a finish: the entry runs on, with what its thread waits on.
    thread_news(data, "nimbus-pc", "t-2", "held", "Two helpers out.", "2 subagents", now + 6)
    assert b["state"] == "running" and b["waits_on"] == "2 subagents" and "its thread waits on 2 subagents" in line(b, now)
    thread_news(data, "nimbus-pc", "t-2", "finished", "PR 12 is open.", "finished its turn", now + 6)
    assert b["state"] == "done" and b["finished"] == now + 6 and b["news"] == "PR 12 is open."
    thread_news(data, "nimbus-pc", "t-2", "needs", "Again?", "is waiting", now + 7)  # A finished entry stays done.
    assert b["state"] == "done"
    change(c, {"state": "live", "commit": "abc1234", "try": "open Settings"}, "thread t-3", now + 8)
    assert c["live_at"] == c["finished"] == now + 8 and c["changed_by"] == "thread t-3"
    assert line(c, now + 8) == (f"zz-shop: rename the settings page. Live since {when(now + 8, now + 8)}. "
                                "Commit abc1234. Try: open Settings. [id 3]"), line(c, now + 8)
    assert [e["id"] for e in listing(data, now + 9)] == [1, 2, 3]  # Waiting first, then finished by when.
    assert [e["id"] for e in listing(data, now + 9, since=now + 7)] == [3]
    text = catch_up(data, now + 7, now + 9)
    assert text.index(settings.render(f"Waits on {OWNER}")) < text.index("Finished, not yet told") < text.index("- zz-shop: ")
    assert "acme-demo on nimbus-pc: add a dark theme." in text  # Finished before since, and still not heard.
    for entry in listing(data, now + 9):
        formatted = line(entry, now + 9)
        assert not re.match(r"^\d", formatted) and not re.search(r"\bWork \d+\b", formatted), formatted
        assert formatted.startswith(entry["project"]) and formatted.endswith(f" [id {entry['id']}]"), formatted
    for row in text.splitlines():
        if row.startswith("- "):
            body = row[2:]
            assert not re.match(r"^\d", body) and not re.search(r"\bWork \d+\b", body), row
            assert re.search(r" \[id \d+\]$", body), row
    assert named("Work 29 on Rook's list.\n\nFix it.") == 29
    change(a, {"state": "done"}, "rook", now + 10)
    a["closed"] = now + 10
    assert [e["id"] for e in listing(data, now + 9 + WEEK)] == [] and len(listing(data, now, everything=True)) == 3
    # A finish more than a week old that no one heard is still told at a start, so it can close.
    assert "- zz-shop: rename the settings page." in catch_up(data, 0, now + 9 + WEEK)
    # The watcher's rules for code days, on one entry.
    data = empty()
    d = add(data, {"wish": "pick a chart style", "project": "acme-demo", "thread": "t-4"}, "rook", now)
    local = d["machine"]
    thread_sent(data, local, "t-4", None, "started", now)
    thread_news(data, local, "t-4", "decision", "Tested: x", "Line or bar chart?", now + 1)
    assert d["state"] == "waiting" and d["waits_on"] == settings.render(DECISION) + "Line or bar chart?" and d["news"] == "Tested: x"
    thread_news(data, local, "t-4", "busy", None, None, now + 2)  # The owner chose, through Rook: running again.
    assert d["state"] == "running"
    thread_quiet(data, local, "t-4", now + 2, now + 2402)
    assert d["quiet_since"] == now + 2 and f"Quiet since {when(now + 2, now + 2402)}." in line(d, now + 2402)
    thread_quiet(data, local, "t-4", None, now + 2403)
    assert "quiet_since" not in d and "Quiet" not in line(d, now + 2403)
    thread_quiet(data, local, "t-4", now + 2, now + 2404)
    thread_news(data, local, "t-4", "needs", None, "is waiting", now + 2405)  # Any other state ends the mark.
    assert d["state"] == "waiting" and d["waits_on"] == NEEDS and "quiet_since" not in d
    thread_news(data, local, "t-4", "news", "A child thread finished its turn: ok.", "finished its turn", now + 2406)
    assert d["state"] == "waiting" and d["waits_on"] == NEEDS and d["news"].startswith("A child")
    thread_news(data, local, "t-4", "finished", "Stopped: no password.", "finished its turn", now + 2407)
    assert d["state"] == "waiting" and d["waits_on"] == LAPSED and d["news"] == "Stopped: no password."
    assert settings.render(f"Waits on {OWNER}") in catch_up(data, now, now + 2408)
    thread_sent(data, local, "t-4", None, "queued", now + 2409)  # Rook carried the owner's answer.
    assert d["state"] == "sent" and d["waits_on"] is None
    thread_news(data, local, "t-4", "needs", None, "is waiting", now + 2410)
    thread_news(data, local, "t-4", "busy", None, None, now + 2411)  # The watcher saw the owner's answer as a user message.
    thread_news(data, local, "t-4", "finished", "Done.", "finished its turn", now + 2411)
    assert d["state"] == "done" and "did not" not in LAPSED and "unanswered" not in LAPSED
    # A send Rook sees: new work adds one entry, a follow-up joins it, and every send has its entry.
    data = empty()
    brief = ("New work on Rook's list: export rounding.\n\nFrom Rook. Test Owner said: \"the totals round wrong\"\n\n"
             "Goal: fix it. Done means: totals match the invoice.")
    e = for_send(data, "t3_thread_send", "oak", "t-5", None, brief, "call:1", "rook", now, "acme-demo")
    assert (e["id"], e["wish"], e["done_means"], e["name"], e["send"], e["state"], e["project"]) == (
        1, "the totals round wrong", "totals match the invoice.", "export rounding", "call:1", "drafted", "acme-demo"), e
    assert for_send(data, "t3_thread_send", "oak", "t-5", None, brief, "call:1", "rook", now) is e  # The same call.
    assert for_send(data, "t3_thread_send", "oak", "t-5", None, "Follow-up from Test Owner: \"also cents\"", "call:2",
                    "rook", now) is e and len(data["entries"]) == 1  # A follow-up joins the open entry.
    second = for_send(data, "t3_thread_send", "oak", "t-5", None, brief.replace("export rounding", "tax"), "call:3",
                      "rook", now)
    assert second["id"] == 2 and second["name"] == "tax"  # New work to a busy thread: its own entry, never e's.
    assert for_send(data, "t3_pending_request", "oak", "t-5", None, "", "answer:t-5:r1", "rook", now) is None
    assert for_send(data, "t3_thread_send", "oak", "t-6", None, "Hi again.", "call:4", "rook", now)["wish"] == "Hi again."
    named_one = add(data, {"wish": "by hand", "project": "rook", "thread": "t-5"}, "rook", now)
    assert for_send(data, "t3_thread_send", "oak", "t-5", None, f"Work {named_one['id']} on Rook's list.\n\nGo.",
                    "call:5", "rook", now) is named_one and "send" not in named_one
    drafted = add(data, {"wish": "a new page", "project": "zz-shop", "title": "New page", "machine": "oak"}, "rook", now)
    assert for_send(data, "t3_thread_launch", "oak", None, "New page", "New work on Rook's list.\n\nGo.", "call:6",
                    "rook", now) is drafted and drafted["send"] == "call:6" and marked("New work on Rook's list.") == ""
    assert marked("Hi.") is None and marked("New work on Rook's list: Halo fix.") == "Halo fix"
    retry = for_send(data, "t3_thread_send", "oak", "t-5", None, brief, "call:7", "rook", now)  # e's send failed.
    assert retry is not e and retry["wish"] == e["wish"]
    send_failed(data, "call:1")
    assert "its send failed" in line(e, now) and "has not seen it arrive" in line(retry, now)
    assert failed_draft(data, "oak", "t-5", e["wish"]) is e
    supersede(data, retry, now + 1)
    assert (e["state"], e["closed"], e["closed_by"]) == ("dropped", now + 1, "sent again") and second["state"] == "drafted"
    # A plan's entry that the thread itself set waiting on the owner. A new request to its thread leaves it waiting, and
    # so does one on another thread. New work that continues the work above carries the owner's answer: once it lands,
    # the plan's entry closes as done. Each later send to the thread answers whatever waits on the owner there.
    plans = empty()
    plan = add(plans, {"wish": "plan the halo", "project": "rook", "thread": "t-p", "machine": "oak"}, "rook", now)
    elsewhere = add(plans, {"wish": "plan the dust", "project": "rook", "thread": "t-q", "machine": "oak"}, "rook", now)
    for entry, thread in ((plan, "t-p"), (elsewhere, "t-q")):
        thread_sent(plans, "oak", thread, None, "started", now, entry["id"])
        change(entry, {"state": "waiting", "waits_on": "Test Owner's five decisions"}, f"thread {thread}", now + 1)
    separate = for_send(plans, "t3_thread_send", "oak", "t-p", None, "New work on Rook's list: logs.\nThis is a new "
                        "request in this thread.\nRotate the logs.", "call:30", "rook", now + 2)
    thread_sent(plans, "oak", "t-p", None, "steered", now + 3, separate["id"])
    assert separate["state"] == "running" and plan["state"] == "waiting" and not plan.get("closed"), plan
    build = for_send(plans, "t3_thread_send", "oak", "t-p", None, "New work on Rook's list: build the halo.\nThis "
                     "continues the work above.\nTest Owner said: \"yes to all five, build it\"", "call:31", "rook", now + 4)
    assert build is not plan and plan["state"] == "waiting"  # Not until the send lands.
    thread_sent(plans, "oak", "t-p", None, "steered", now + 5, build["id"])
    assert (plan["state"], plan["closed"], plan["closed_by"]) == ("done", now + 5, "superseded"), plan
    assert elsewhere["state"] == "waiting" and not elsewhere.get("closed") and plan not in unheard(plans), elsewhere
    assert build["state"] == "running" and not separate.get("closed") and listing(plans, now + 5) == [elsewhere, separate, build]
    change(separate, {"state": "waiting", "waits_on": "Test Owner"}, "thread t-p", now + 6)
    thread_sent(plans, "oak", "t-p", None, "steered", now + 7, build["id"])  # A follow-up to the build answers it too.
    assert separate["closed_by"] == "superseded" and elsewhere["state"] == "waiting", separate
    # The owner's rule of 2026-11-30: a finish never closes a wait on the owner, and neither does newer work that
    # finishes. His answer does: a send to the thread that is not a new request in it, with either line or neither.
    for brief_line in ("Go build it.", "This continues the work above."):
        waits = empty()
        plan = add(waits, {"wish": "plan it", "project": "rook", "thread": "t-r", "machine": "oak"}, "rook", now)
        elsewhere = add(waits, {"wish": "plan more", "project": "rook", "thread": "t-u", "machine": "oak"}, "rook", now)
        for entry in (plan, elsewhere):
            change(entry, {"state": "waiting", "waits_on": "Test Owner's five decisions"}, f"thread {entry['thread']}", now + 1)
        thread_news(waits, "oak", "t-r", "finished", "Planned.", "finished its turn", now + 2)  # The plan's own run ends.
        separate = for_send(waits, "t3_thread_send", "oak", "t-r", None, "New work on Rook's list: logs.\nThis is a new "
                            "request in this thread.\nRotate the logs.", "call:40", "rook", now + 3)
        thread_sent(waits, "oak", "t-r", None, "started", now + 4, separate["id"])
        thread_news(waits, "oak", "t-r", "finished", "Rotated.", "finished its turn", now + 5)
        change(separate, {"state": "live"}, "thread t-r", now + 6)
        assert separate["state"] == "live" and (plan["state"], plan["waits_on"], plan.get("closed")) == (
            "waiting", "Test Owner's five decisions", None), plan
        newer = for_send(waits, "t3_thread_send", "oak", "t-r", None, f"New work on Rook's list: build it.\n{brief_line}",
                         "call:41", "rook", now + 7)
        assert newer is not plan and plan["state"] == "waiting"  # Not until the send lands.
        thread_sent(waits, "oak", "t-r", None, "steered", now + 8, newer["id"])  # The send that answers it.
        assert (plan["state"], plan["closed_by"], plan["news"], newer["state"]) == (
            "done", "superseded", SUPERSEDED, "running"), (brief_line, plan)
        assert elsewhere["state"] == "waiting" and not elsewhere.get("closed") and plan not in unheard(waits), elsewhere
    # A follow-up that joins the waiting entry answers it, whatever it waits on. A question still open in T3 Code
    # waits through a send, which queues behind it, and runs again once T3 takes the answer.
    answers = empty()
    decided, question = (add(answers, {"wish": wish, "project": "rook", "thread": thread, "machine": "oak"}, "rook", now)
                         for wish, thread in (("d", "t-s"), ("q", "t-t")))
    change(decided, {"state": "waiting", "waits_on": settings.render(DECISION) + "Line or bar?"}, "watcher", now + 1)
    change(question, {"state": "waiting", "waits_on": NEEDS}, "watcher", now + 1)
    for entry in (decided, question):
        joined = for_send(answers, "t3_thread_send", "oak", entry["thread"], None, "Bar.", f"call:5{entry['id']}", "rook",
                          now + 2)
        assert joined is entry, joined
        thread_sent(answers, "oak", entry["thread"], None, "steered", now + 3, joined["id"])
    thread_sent(answers, "oak", "t-t", None, "steered", now + 3)  # An unnumbered send leaves it too.
    assert (decided["state"], decided["waits_on"], question["state"]) == ("running", None, "waiting"), answers
    thread_news(answers, "oak", "t-t", "busy", None, None, now + 4)  # T3 took the answer: the thread runs again.
    assert question["state"] == "running", question
    # A new request is new only as its draft starts: once it runs and waits, the owner's follow-up that joins it answers
    # it. Its line counts even in a brief too long to keep.
    for text in ("Rotate the logs.", "x" * BRIEF):
        fresh = empty()
        older = add(fresh, {"wish": "plan", "project": "rook", "thread": "t-n", "machine": "oak"}, "rook", now)
        change(older, {"state": "waiting", "waits_on": "a decision"}, "thread t-n", now + 1)
        new = for_send(fresh, "t3_thread_send", "oak", "t-n", None, "New work on Rook's list: logs.\nThis is a new "
                       f"request in this thread.\n{text}", "call:70", "rook", now + 2)
        thread_sent(fresh, "oak", "t-n", None, "started", now + 3, new["id"])
        assert (new["state"], older["state"], new.get("brief") is None) == ("running", "waiting", len(text) == BRIEF), new
        change(new, {"state": "waiting", "waits_on": settings.render(DECISION) + "Daily or weekly?"}, "watcher", now + 4)
        joined = for_send(fresh, "t3_thread_send", "oak", "t-n", None, "Daily.", "call:71", "rook", now + 5)
        assert joined is new, joined
        thread_sent(fresh, "oak", "t-n", None, "steered", now + 6, joined["id"])
        assert (new["state"], older.get("closed_by")) == ("running", "superseded"), (new, older)
    # A number whose entry is closed, or gone, changes nothing: a late look at an old send answers no wait now.
    stale = empty()
    gone, kept = (add(stale, {"wish": wish, "project": "rook", "thread": "t-m", "machine": "oak"}, "rook", now)
                  for wish in ("gone", "kept"))
    change(kept, {"state": "waiting", "waits_on": "a decision"}, "thread t-m", now + 1)
    change(gone, {"state": "done"}, "rook", now + 1)
    gone["closed"] = now + 1
    for number in (gone["id"], 999):
        thread_sent(stale, "oak", "t-m", None, "steered", now + 2, number)
    assert kept["state"] == "waiting" and not kept.get("closed"), kept
    # An unnumbered send answers each wait of its thread, and runs it again. A draft its own send owns stays a draft,
    # and a wait on another thread stays.
    answers = empty()
    bare_wait, decided, owned, other = (
        add(answers, {"wish": wish, "project": "rook", "thread": thread, "machine": "oak"}, "rook", now)
        for wish, thread in (("w", "t-s"), ("d", "t-s"), ("o", "t-s"), ("x", "t-o")))
    for entry in (bare_wait, other):
        change(entry, {"state": "waiting"}, "rook", now + 1)
    change(decided, {"state": "waiting", "waits_on": "a decision"}, "thread t-s", now + 1)
    owned["send"] = "call:51"
    thread_sent(answers, "oak", "t-s", None, "steered", now + 2)
    assert (bare_wait["state"], decided["state"], owned["state"], other["state"]) == (
        "running", "running", "drafted", "waiting"), answers["entries"]
    # A wish has one form on every path: a long one with runs of white space still finds its own failed draft, and a
    # draft a send takes over gets the same form.
    side = empty()  # Its own list, so the counts below stay as they are.
    spaced = "New work on Rook's list: wide.\nTest Owner said: \"make  the   halo " + "glow " * 80 + "\""
    wide = for_send(side, "t3_thread_send", "oak", "t-8", None, spaced, "call:20", "rook", now)
    send_failed(side, "call:20")
    assert failed_draft(side, "oak", "t-8", from_send(spaced)["wish"]) is wide, (wide["wish"], from_send(spaced)["wish"])
    bare = add(side, {"project": "zz-shop", "thread": "t-9", "machine": "oak"}, "rook", now)
    assert for_send(side, "t3_thread_send", "oak", "t-9", None, spaced, "call:21", "rook", now) is bare
    assert bare["wish"] == wide["wish"] and len(bare["wish"]) <= LINE, bare["wish"]
    # An empty wish matches nothing: a later brief that is only the marker never drops another failed draft.
    lone = for_send(side, "t3_thread_send", "oak", "t-10", None, "New work on Rook's list: one.", "call:22", "rook", now)
    send_failed(side, "call:22")
    other = for_send(side, "t3_thread_send", "oak", "t-10", None, "New work on Rook's list: two.", "call:23", "rook", now)
    supersede(side, other, now + 1)
    assert lone["state"] == "drafted" and failed_draft(side, "oak", "t-10", None) is None, lone
    # Closing on heard: only finished entries close, state stays, and the entry stays in the file.
    change(second, {"state": "live"}, "thread t-5", now + 2)
    change(retry, {"state": "running"}, "watcher", now + 2)
    assert unheard(data) == [second] and unheard(data, "oak", "t-6") == []
    assert heard(data, {second["id"], retry["id"]}, now + 3) == [second["id"]]
    assert (second["state"], second["closed"], second["closed_by"]) == ("live", now + 3, "heard") and not retry.get("closed")
    change(retry, {"state": "done"}, "watcher", now + 4)
    change(named_one, {"state": "done"}, "watcher", now + 4)
    heard(data, {retry["id"]}, now + 5)
    assert len(data["entries"]) == data["next_id"] - 1 and all(well_formed(entry) for entry in data["entries"])
    assert catch_up(data, now, now + 7).count("- ") == 3  # Every entry shows: no cap.
    # One marker for the entry: no final period, a period inside the name, a curly apostrophe, any case and spacing.
    # The name stays as written, however long, quotes and all.
    for brief_line, name in (("New work on Rook's list: halo glow", "halo glow"), ("new  work on ROOK’S list: v1.2 fix.",
                             "v1.2 fix"), ("Treat it so. New work on Rook's list.", ""), ("Work 4 on Rook’s list.", None)):
        assert marked(brief_line) == name, brief_line
    assert marked("Yes.") is None
    long_name = "a \"quoted\" name " * 30
    kept = for_send(data, "t3_thread_send", "oak", "t-7", None, f"New work on Rook's list: {long_name}", "call:8", "rook", now)
    assert kept["name"] == long_name.strip() and not kept["wish"]  # No said line, and nothing after the marker.
    # Without a said line, the wish is the brief's first sentence after the marker, never a quoted file name.
    assert from_send("New work on Rook's list: logs.\nRotate the logs daily. Keep \"app.log\" small.")["wish"] == (
        "Rotate the logs daily.")
    # A follow-up to a thread whose entries all finished starts a new entry, so a busy thread is on the list.
    change(kept, {"state": "done"}, "thread t-7", now)
    again = for_send(data, "t3_thread_send", "oak", "t-7", None, "Also add the tests.", "call:9", "rook", now)
    assert again is not kept and again["state"] == "drafted" and again["wish"] == "Also add the tests."
    # A heard entry that goes live later stays heard: it is not told twice.
    heard(data, {kept["id"]}, now + 8)
    change(kept, {"state": "live"}, "thread t-7", now + 9)
    assert kept["closed"] == now + 8 and kept not in unheard(data)
    # Landings and the entry a resume continues: a live entry of the project, and the thread's newest with a commit.
    change(kept, {"commit": "abc1234"}, "thread t-7", now + 9)
    assert landings(data, kept["project"], now + 9) == [kept] and landings(data, "elsewhere", 0) == []
    assert landing_line(kept) == f"Landed in {where(kept)}: {sentence(kept['name'])} Commit abc1234."
    assert with_commit(data, "oak", "t-7") is kept and with_commit(data, "oak", "t-7", again["id"]) is kept
    assert with_commit(data, "oak", "t-6") is None and with_commit(data, "oak", None) is None
    assert overlap_line(kept, ["d1 Fix it", "e2 Tidy"]).startswith(f"Later commits on the default branch of {where(kept)} "
                                                                   "touch files that commit abc1234 changed: d1 Fix it; e2 Tidy.")
    told = "Intro.\n\n" + settings.render(catch_up(data, now, now + 7)) + "\n\nTell them."
    assert finished_ids(told) == [named_one["id"]] and finished_ids("No list.") == [], told
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "rook/work.json"
        assert load(path) == empty()  # Missing: an empty list.
        with changing(path) as saved:
            add(saved, {"wish": "x", "project": "acme-demo"}, "terminal", now)
        assert path.stat().st_mode & 0o777 == 0o600 and load(path)["next_id"] == 2
        path.write_text("{not json")
        try:
            with changing(path) as saved:
                raise AssertionError("A damaged list must not load.")
        except Unreadable:
            pass
        assert path.read_text() == "{not json"  # Nothing wrote over it.
        for odd in ({"id": 1}, {"id": True, "state": "drafted", "machine": "oak", "changed": now},
                    {**data["entries"][0], "machine": 42}, {**data["entries"][0], "changed": "noon"},
                    {**data["entries"][0], "news": 5}, {**data["entries"][0], "state": "done", "finished": None}):
            path.write_text(json.dumps({"next_id": 2, "entries": [odd]}))
            try:  # An odd entry reads as damaged, so no reader raises anything else.
                load(path)
                raise AssertionError(f"An odd entry must not load: {odd}")
            except Unreadable:
                pass
        assert load(Path(folder) / "rook/missing.json") == empty() and all(well_formed(e) for e in data["entries"])
        # A list from before this build loads: the flag of the one-time close that ran, and a wait on a question saved
        # with the owner's name. That wait is now a plain wait, which the owner's next send to its thread answers.
        old = {**data["entries"][0], "id": 1, "machine": "oak", "thread": "t-old", "state": "waiting", "closed": None,
               "waits_on": "Test Owner's answer or approval in T3 Code"}
        path.write_text(json.dumps({"next_id": 2, "closing": 1, "entries": [old]}))
        with changing(path) as saved:
            assert not asks(old["waits_on"]) and owner_wait(saved["entries"][0])
            thread_sent(saved, "oak", "t-old", None, "steered", now)
        assert load(path)["entries"][0]["state"] == "running"
        # None or empty machine never writes a malformed entry: add/change/for_send/thread_sent fall back to local machine.
        local = _local_machine()
        with changing(path) as saved:
            added = add(saved, {"wish": "null machine", "machine": None}, "rook", now)
            assert added["machine"] == local and well_formed(added)
            change(added, {"machine": None}, "rook", now)
            assert added["machine"] == local
            change(added, {"machine": "oak"}, "rook", now)
            change(added, {"machine": ""}, "rook", now)
            assert added["machine"] == "oak"  # Empty/None never clobbers a valid machine.
            sent_null = for_send(saved, "t3_thread_send", None, "t-null", None,
                                 "New work on Rook's list: review patch.\n\nGo.", "call:null", "rook", now)
            assert sent_null["machine"] == local and well_formed(sent_null)
            thread_sent(saved, None, "t-null", None, "started", now, sent_null["id"])
            assert sent_null["state"] == "running"
        reloaded = load(path)
        assert all(well_formed(e) for e in reloaded["entries"])
        # Legacy/corrupted drafts with null, blank, or missing machine self-heal on load and persist on changing().
        legacy = {
            "next_id": 25,
            "entries": [
                {"id": 22, "state": "drafted", "project": None, "machine": None, "changed": now},
                {"id": 23, "state": "drafted", "project": "rook", "machine": "   ", "changed": now},
                {"id": 24, "state": "drafted", "project": "rook", "changed": now},
            ],
        }
        path.write_text(json.dumps(legacy))
        healed = load(path)
        assert [e["machine"] for e in healed["entries"]] == [local, local, local], healed
        assert all(e["thread"] is None and well_formed(e) for e in healed["entries"])
        assert all(line(e, now) for e in listing(healed, now))
        with changing(path) as saved:
            pass  # Even a no-op changing() persists the healed machine fields atomically.
        on_disk = json.loads(path.read_text())
        assert [e["machine"] for e in on_disk["entries"]] == [local, local, local], on_disk
        # save() itself never writes null or blank machine even if a caller mutates an entry directly.
        healed["entries"][0]["machine"] = None
        save(healed, path)
        assert json.loads(path.read_text())["entries"][0]["machine"] == local
        # Boilerplate headers never become the title/wish; explicit work name leads display_title() and catch_up().
        vb = ("New work on Rook's list: Fix work-list titles and stale cleanup.\n\n"
              "From Rook, Test Owner's voice assistant on oak.\n\n"
              "Test Owner's verbatim words:\n\"So what's going into things with those verbatim headers?\"\n\n"
              "Rook's reading:\nClean it up.")
        parsed_vb = from_send(vb)
        assert parsed_vb["name"] == "Fix work-list titles and stale cleanup", parsed_vb
        assert parsed_vb["wish"] == "So what's going into things with those verbatim headers?", parsed_vb
        assert not is_boilerplate(parsed_vb["wish"]) and is_boilerplate("Test Owner's verbatim words:")
        assert is_boilerplate("Test Owner's words:") and is_boilerplate("Test Owner's verbatim words (7:31 AM):")
        assert is_boilerplate("From Rook, Test Owner's voice assistant on oak.")
        long_preamble = (
            "From Rook, Test Owner's voice assistant on oak. The owner asked by voice while working on another screen; "
            "the verbatim transcript below is authoritative and any summary lines are Rook's reading of the context."
        )
        assert is_boilerplate(long_preamble)
        parsed_long = from_send(f"{long_preamble}\n\nTest Owner's verbatim words:\n\"Ship the fix cleanly.\"")
        assert parsed_long["wish"] == "Ship the fix cleanly.", parsed_long
        assert display_title({"id": 9, "wish": "Test Owner's verbatim words:"}) is None
        assert display_title({"id": 10, "name": ["bad"], "wish": 42}) is None
        # Reconcile heals existing boilerplate wishes, retires stale failed drafts (>24h), drops stale unwatched
        # running entries (>3d) while keeping watched ones open, and closes running/sent (never waiting) merged commits.
        rec = empty()
        e_heal = add(rec, {"wish": "Test Owner's verbatim words:", "brief": vb, "project": "rook", "thread": "t-live",
                           "machine": "oak", "state": "running"}, "rook", now - 60)
        e_fail_old = add(rec, {"wish": "old failed launch", "project": "rook", "machine": "oak"}, "rook",
                         now - STALE_FAILED_DRAFT - 10)
        e_fail_old["failed"] = True
        e_fail_fresh = add(rec, {"wish": "fresh failed launch", "project": "rook", "machine": "oak"}, "rook", now - 60)
        e_fail_fresh["failed"] = True
        e_stale = add(rec, {"wish": "dec 5 task", "project": "rook", "thread": "t-dec5", "machine": "oak",
                            "state": "running"}, "rook", now - STALE_RUNNING - 60)
        e_watched = add(rec, {"wish": "long watched task", "project": "rook", "thread": "t-active", "machine": "oak",
                              "state": "running"}, "rook", now - STALE_RUNNING - 60)
        e_merged = add(rec, {"wish": "merged branch", "project": "rook", "thread": "t-m", "machine": "oak",
                             "state": "running", "commit": "abc1234"}, "rook", now - 60)
        e_wait_merged = add(rec, {"wish": "waiting on owner", "project": "rook", "thread": "t-w", "machine": "oak",
                                  "state": "waiting", "waits_on": "decision", "commit": "abc1234"}, "rook", now - 60)
        e_unheard_merged = add(rec, {"wish": "just finished", "project": "rook", "thread": "t-u", "machine": "oak",
                                     "state": "done", "commit": "def5678"}, "rook", now - 60)
        touched = reconcile(rec, active_threads={("oak", "t-active"), ("oak", "t-live")}, now=now,
                            merged_commits={"abc1234567890", "def5678901234"})
        assert e_heal["name"] == "Fix work-list titles and stale cleanup" and not is_boilerplate(e_heal["wish"])
        assert display_title(e_heal) == "Fix work-list titles and stale cleanup", display_title(e_heal)
        assert "Fix work-list titles and stale cleanup" in line(e_heal, now, prefer_name=True), line(e_heal, now, prefer_name=True)
        assert line(e_heal, now).startswith("rook on oak: So what's going into things"), line(e_heal, now)
        assert (e_fail_old["state"], e_fail_old["closed_by"]) == ("dropped", "stale draft"), e_fail_old
        assert e_fail_fresh["state"] == "drafted" and not e_fail_fresh.get("closed"), e_fail_fresh
        assert (e_stale["state"], e_stale["closed_by"]) == ("dropped", "stale"), e_stale
        assert e_stale not in listing(rec, now, since=now - 3600), "stale entry must not appear in --since today"
        assert e_watched["state"] == "running" and not e_watched.get("closed"), e_watched
        assert (e_merged["state"], e_merged["closed_by"]) == ("done", "merged"), e_merged
        assert e_wait_merged["state"] == "waiting" and not e_wait_merged.get("closed"), e_wait_merged
        assert e_unheard_merged["state"] == "done" and not e_unheard_merged.get("closed"), e_unheard_merged
        assert e_heal["id"] in touched and e_stale["id"] in touched
        # thread_title updates open entries once T3 generates the thread title without touching closed entries.
        e_auto = add(rec, {"wish": "auto title task", "project": "rook", "thread": "t-auto", "machine": "oak",
                           "state": "running"}, "rook", now - 30)
        thread_title(rec, "oak", "t-auto", "Auto-name Orrery Planets", now)
        assert e_auto["title"] == "Auto-name Orrery Planets", e_auto
        # thread_gone drops open running/sent entries without stamping closed so promise_item still delivers open promises.
        gone_ids = thread_gone(rec, "oak", "t-active", "404 not found", now)
        assert gone_ids == [e_watched["id"]] and e_watched["state"] == "dropped" and not e_watched.get("closed")
        assert not is_open(e_watched)
        # Stale unconfirmed sends (>6h), stale unsent drafts (>3d), settled threads, and gone threads retire cleanly
        # without closing a fresh follow-up on an older settled thread.
        e_unconf_old = add(rec, {"wish": "stuck launch", "project": "rook", "machine": "oak"}, "rook",
                           now - STALE_UNCONFIRMED_DRAFT - 60)
        e_unconf_old["send"] = "call:stuck"
        e_unconf_fresh = add(rec, {"wish": "fresh launch", "project": "rook", "machine": "oak"}, "rook", now - 60)
        e_unconf_fresh["send"] = "call:fresh"
        e_unsent_old = add(rec, {"wish": "old unsent", "project": "rook", "machine": "oak"}, "rook",
                           now - STALE_UNSENT_DRAFT - 60)
        wishes = [add(rec, fields, "rook", now - STALE_UNSENT_DRAFT - 60)
                  for fields in ({"kind": "wish"}, {"mailbox_id": "mb-wish"})]
        e_settled_wait = add(rec, {"wish": "settled decision", "project": "rook", "thread": "t-set", "machine": "oak",
                                   "state": "waiting", "waits_on": "decision"}, "rook", now - 3600)
        e_settled_book = add(rec, {"wish": "post-settle bookkeeping", "project": "rook", "thread": "t-set2",
                                   "machine": "oak", "state": "sent"}, "rook", now - 3600)
        e_settled_fresh = add(rec, {"wish": "woke settled build", "project": "rook", "thread": "t-set-wake",
                                    "machine": "oak", "state": "running"}, "rook", now - 30)
        e_gone = add(rec, {"wish": "deleted thread", "project": "rook", "thread": "t-gone", "machine": "oak",
                           "state": "waiting", "waits_on": "check"}, "rook", now - 60)
        reconcile(rec, active_threads=set(), now=now,
                  settled_threads={("oak", "t-set"): now - 3500, ("oak", "t-set2"): now - 3720,
                                   ("oak", "t-set-wake"): now - 86400},
                  gone_threads={("oak", "t-gone")})
        assert (e_unconf_old["state"], e_unconf_old["closed_by"]) == ("dropped", "stale send"), e_unconf_old
        assert e_unconf_fresh["state"] == "drafted" and is_open(e_unconf_fresh), e_unconf_fresh
        assert all(e["state"] == "drafted" and is_open(e) for e in wishes)
        assert (e_unsent_old["state"], e_unsent_old["closed_by"]) == ("dropped", "stale draft"), e_unsent_old
        assert (e_settled_wait["state"], e_settled_wait["closed_by"]) == ("done", "settled") and not is_open(e_settled_wait)
        assert (e_settled_book["state"], e_settled_book["closed_by"]) == ("done", "settled") and not is_open(e_settled_book)
        assert e_settled_fresh["state"] == "running" and is_open(e_settled_fresh), e_settled_fresh
        assert (e_gone["state"], e_gone["closed_by"]) == ("dropped", "gone") and not is_open(e_gone)
        assert thread_settled(rec, "oak", "t-set-wake", now) == [e_settled_fresh["id"]]
        assert not is_open(e_settled_fresh) and e_settled_fresh["closed_by"] == "settled"
        # generateTitle launch: thread_sent binds threadId directly by work entry number even when both stored and
        # incoming titles are None, so subsequent thread_news and thread_settled match by thread ID.
        gen = empty()
        e_gen = for_send(gen, "t3_thread_launch", "oak", None, None,
                         "New work on Rook's list: Research voice.\n\nGo.", "call:gen1", "rook", now, "demo-research")
        assert e_gen["thread"] is None and e_gen["title"] is None and e_gen["state"] == "drafted"
        thread_sent(gen, "oak", "mcp:launch:abc123", None, "started", now + 1, e_gen["id"])
        assert e_gen["thread"] == "mcp:launch:abc123" and e_gen["state"] == "running", e_gen
        thread_title(gen, "oak", "mcp:launch:abc123", "Voice Front End Research", now + 2)
        assert e_gen["title"] == "Voice Front End Research"
        thread_news(gen, "oak", "mcp:launch:abc123", "finished", "Done.", "finished its turn", now + 3)
        assert e_gen["state"] == "done", e_gen
        # Unwatched running entry whose T3 thread completed hours ago closes as done/completed, while a fresh one stays open.
        e_comp_old = add(rec, {"wish": "old completed build", "project": "rook", "thread": "t-comp-old", "machine": "oak",
                               "state": "running"}, "rook", now - STALE_COMPLETED_RUNNING - 120)
        e_comp_fresh = add(rec, {"wish": "fresh completed build", "project": "rook", "thread": "t-comp-fresh", "machine": "oak",
                                 "state": "running"}, "rook", now - 300)
        e_comp_stale_ts = add(rec, {"wish": "restarted build after old completion", "project": "rook", "thread": "t-comp-older-ts",
                                    "machine": "oak", "state": "running"}, "rook", now - STALE_COMPLETED_RUNNING - 120)
        reconcile(rec, active_threads=set(), now=now,
                  completed_threads={("oak", "t-comp-old"): now - STALE_COMPLETED_RUNNING,
                                     ("oak", "t-comp-fresh"): now - 60,
                                     ("oak", "t-comp-older-ts"): now - STALE_COMPLETED_RUNNING - 3600})
        assert (e_comp_old["state"], e_comp_old["closed_by"]) == ("done", "completed") and not is_open(e_comp_old), e_comp_old
        assert e_comp_fresh["state"] == "running" and is_open(e_comp_fresh), e_comp_fresh
        assert e_comp_stale_ts["state"] == "running" and is_open(e_comp_stale_ts), e_comp_stale_ts
        assert all(well_formed(e) for e in rec["entries"])
    print("Work list: all checks passed.")


if __name__ == "__main__":
    desk.refuse_real_state()
    check()
