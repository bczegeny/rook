"""What T3 has in flight on this machine, read from T3's own state file, strictly read-only.

read() returns every thread with a run in flight and its running children, or None for "unknown". It opens the file
read-only with a short busy time-out, checks the tables and columns it needs first, and never writes. Standard library
only: Rook also runs this same source on another machine over SSH (python3 -c), where it prints the result as JSON.
"""
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

# How long a read waits for T3's lock. Short, so a read never holds up T3's own writes.
BUSY_SECONDS = 0.1
# T3's own "activity" run statuses: a thread with a run in one of these is in flight. Every other status has ended.
LIVE_RUNS = ("queued", "preparing", "starting", "running", "waiting")
# A child is in flight in these statuses. idle, completed, failed, cancelled and interrupted are not.
LIVE_CHILDREN = ("queued", "pending", "running", "waiting")
# The send fan's DISPATCH_RAW_CAP in overlay.py: the longest text the overlay lays out. The check holds them equal.
TEXT_CAP = 200
# Generic titles T3 uses before its title generator names a thread; planets stay unnamed until a real title arrives.
PLACEHOLDER_TITLES = frozenset({"", "new thread", "untitled", "untitled thread", "a thread"})
# The tables and columns read() reads. It checks them before each read.
NEEDS = {
    "orchestration_v2_projection_runs": {"run_id", "thread_id", "ordinal", "provider", "status", "requested_at",
                                         "payload_json"},
    "orchestration_v2_projection_threads": {"thread_id", "title", "archived_at", "deleted_at", "payload_json"},
    "orchestration_v2_projection_subagents": {"subagent_id", "thread_id", "run_id", "child_thread_id", "origin",
                                              "provider", "status", "started_at", "payload_json"},
    "orchestration_v2_projection_runtime_requests": {"thread_id", "kind", "status"},
}
problem = None  # Why the last read() gave None, for the caller's one log line.


def clean(text):
    """Text the overlay can lay out: lone surrogates replaced, control characters made spaces, runs of space made one,
    at most TEXT_CAP characters. As overlay.py's _clean_dispatch_text and _safe_utf8 do."""
    if not isinstance(text, str):
        return ""
    text = text.encode("utf-8", "replace").decode("utf-8")
    return " ".join("".join(" " if ord(c) < 32 or ord(c) == 127 else c for c in text).split())[:TEXT_CAP]


def is_placeholder_title(title):
    """Whether title is empty or a generic placeholder waiting for T3's generated thread title."""
    return clean(title).lower() in PLACEHOLDER_TITLES


def _db():
    home = os.environ.get("T3CODE_HOME")
    return (Path(home) if home else Path.home() / ".t3") / "userdata/statev2.sqlite"


def _payload(raw):
    data = json.loads(raw) if raw else {}
    if not isinstance(data, dict):
        raise ValueError("a payload is not a JSON object")
    return data


def _model(payload):
    selection = payload.get("modelSelection")
    model = selection.get("model") if isinstance(selection, dict) else payload.get("model")
    return clean(model) or None


def read(path=None):
    """[{thread, title, model, provider, started, questions, approvals, children: [{id, thread, title, model,
    provider, origin, started, progress}]}] for each thread in flight, or None when the file is missing, locked, of
    another shape, or holds bad JSON. A thread is in flight while it has a live run, or while a child it started is
    live. A child is live while its parent's run is live, or while its own thread has a live run: a delegated child
    runs on after its parent's turn ends, but a stale row with neither is left out. A settled, archived or deleted
    thread is left out, and so is a child's own thread: it shows only as a child of its parent."""
    global problem
    path = Path(path) if path else _db()
    if not path.is_file():
        problem = f"no T3 state file at {path}"
        return None
    conn = None
    try:
        # Not Path.as_uri(): on Python 3.14 it imports urllib.request (see recall._open_journal).
        uri = str(path.resolve()).replace("%", "%25").replace("?", "%3f").replace("#", "%23")
        conn = sqlite3.connect(f"file:{uri}?mode=ro", uri=True, timeout=BUSY_SECONDS,
                               isolation_level=None)
        conn.text_factory = lambda raw: raw.decode("utf-8", "replace")  # A bad byte never fails the whole read.
        conn.execute("PRAGMA query_only = ON")
        conn.execute("BEGIN DEFERRED")  # One read transaction: every query below sees the same moment of T3's state.
        for table, columns in NEEDS.items():
            if missing := columns - {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}:
                problem = f"T3's {table} lacks {', '.join(sorted(missing))}"
                return None
        runs, kids = ",".join("?" * len(LIVE_RUNS)), ",".join("?" * len(LIVE_CHILDREN))
        shown = ("t.archived_at IS NULL AND t.deleted_at IS NULL AND NOT EXISTS (SELECT 1 FROM "
                 "orchestration_v2_projection_subagents p WHERE p.child_thread_id = t.thread_id)")
        flights = {}

        def flight(thread, title, shell_raw, provider, started, run_raw):
            """The flight of a thread, made on first sight, or None for a thread that never shows."""
            if thread not in flights:
                shell = _payload(shell_raw)
                lineage = shell.get("lineage") if isinstance(shell.get("lineage"), dict) else {}
                if shell.get("settledOverride") == "settled" or lineage.get("relationshipToParent") == "subagent":
                    flights[thread] = None
                else:
                    flights[thread] = {"thread": thread, "title": clean(title), "model": _model(_payload(run_raw)),
                                       "provider": clean(provider), "started": started, "questions": 0,
                                       "approvals": 0, "children": []}
            return flights[thread]

        for row in conn.execute(
                "SELECT r.thread_id, t.title, t.payload_json, r.provider, r.requested_at, r.payload_json "
                "FROM orchestration_v2_projection_runs r JOIN orchestration_v2_projection_threads t USING (thread_id) "
                f"WHERE r.status IN ({runs}) AND {shown} ORDER BY r.requested_at, r.ordinal", LIVE_RUNS):
            flight(*row)
        for row in conn.execute(
                "SELECT s.thread_id, t.title, t.payload_json, r.provider, r.requested_at, r.payload_json, s.subagent_id, "
                "s.child_thread_id, s.origin, s.provider, s.started_at, s.payload_json "
                "FROM orchestration_v2_projection_subagents s "
                "JOIN orchestration_v2_projection_runs r ON r.run_id = s.run_id "
                "JOIN orchestration_v2_projection_threads t ON t.thread_id = s.thread_id "
                f"WHERE {shown} AND ((s.status IN ({kids}) AND r.status IN ({runs})) OR EXISTS (SELECT 1 FROM "
                "orchestration_v2_projection_runs c JOIN orchestration_v2_projection_threads ct USING (thread_id) "
                f"WHERE c.thread_id = s.child_thread_id AND c.status IN ({runs}) AND ct.archived_at IS NULL "
                "AND ct.deleted_at IS NULL)) "
                "ORDER BY s.started_at, s.subagent_id", [*LIVE_CHILDREN, *LIVE_RUNS, *LIVE_RUNS]):
            if parent := flight(*row[:6]):
                child, child_thread, origin, provider, started, raw = row[6:]
                payload = _payload(raw)
                parent["children"].append({
                    "id": child, "thread": child_thread, "title": clean(payload.get("title")), "model": _model(payload),
                    "provider": clean(provider), "origin": clean(origin), "started": started,
                    "progress": clean(payload.get("progress")) or None})
        flights = {thread: found for thread, found in flights.items() if found}
        if flights:
            marks = ",".join("?" * len(flights))
            for thread, kind, count in conn.execute(
                    "SELECT thread_id, kind, count(*) FROM orchestration_v2_projection_runtime_requests "
                    f"WHERE status = 'pending' AND thread_id IN ({marks}) GROUP BY thread_id, kind", list(flights)):
                flights[thread]["questions" if kind == "user_input" else "approvals"] += count
    except (sqlite3.Error, OSError, ValueError, TypeError) as error:
        problem = f"T3's state file could not be read ({type(error).__name__}: {clean(str(error))})"
        return None
    finally:
        if conn is not None:
            try:
                if conn.in_transaction:
                    conn.rollback()
            except sqlite3.Error:
                pass
            finally:
                conn.close()
    problem = None
    return list(flights.values())


def check():
    """Self-check on a scratch SQLite file this check makes. It never opens T3's real file."""
    import re
    import tempfile
    overlay = Path(__file__).with_name("overlay.py").read_text()
    assert int(re.search(r"^DISPATCH_RAW_CAP = (\d+)", overlay, re.M).group(1)) == TEXT_CAP
    with tempfile.TemporaryDirectory() as scratch:
        db = Path(scratch) / "statev2.sqlite"
        assert read(db) is None and "no T3 state file" in problem  # A missing file is unknown.
        conn = sqlite3.connect(db)
        conn.execute("PRAGMA journal_mode = WAL")  # As T3 keeps it.
        for table, columns in NEEDS.items():
            conn.execute(f"CREATE TABLE {table} ({', '.join(sorted(columns | {'extra'}))})")

        def thread(tid, title, **shell):
            conn.execute("INSERT INTO orchestration_v2_projection_threads (thread_id, title, payload_json) VALUES "
                         "(?, CAST(? AS TEXT), ?)", (tid, title, json.dumps({"lineage": {}, **shell})))

        def run(tid, ordinal, status, model="claude-opus-5-5", provider="claudeAgent"):
            rid = f"run:{tid}:ordinal:{ordinal}"
            conn.execute("INSERT INTO orchestration_v2_projection_runs (run_id, thread_id, ordinal, provider, status, "
                         "requested_at, payload_json) VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (rid, tid, ordinal, provider, status, f"2026-12-05T10:0{ordinal}:00Z",
                          json.dumps({"modelSelection": {"model": model}})))
            return rid

        def child(sid, tid, rid, status, origin="app_owned", **payload):
            conn.execute("INSERT INTO orchestration_v2_projection_subagents (subagent_id, thread_id, run_id, "
                         "child_thread_id, origin, provider, status, started_at, payload_json) VALUES "
                         "(?, ?, ?, ?, ?, ?, ?, ?, ?)", (sid, tid, rid, f"child:{sid}", origin, "claudeAgent", status,
                                                         f"2026-12-05T11:00:{sid[-1]}Z", json.dumps(payload)))

        # A running thread with three running children, one native with its progress line, and one finished child.
        thread("t-main", "Build the feed")
        main = run("t-main", 2, "running", model="claude-fable-5-2")
        run("t-main", 1, "completed")
        child("c1", "t-main", main, "running", title="Design A", model="claude-opus-5-5")
        child("c2", "t-main", main, "pending", title="Design B")
        child("c3", "t-main", main, "running", "provider_native", title="Fetch notes", model="claude-haiku-5-5",
              progress="Reading\tthe\nnotes")
        child("c4", "t-main", main, "completed", title="Done already")
        # The children's own threads run too, but they show only under their parent.
        for sid in ("c1", "c2"):
            thread(f"child:{sid}", f"child thread {sid}", lineage={"relationshipToParent": "subagent"})
            run(f"child:{sid}", 1, "running")
        # A thread that waits on a question and on an approval; one resolved question counts for nothing.
        thread("t-ask", "Asks the owner")
        run("t-ask", 3, "waiting", provider="codex", model="gpt-6.2-sol")
        conn.executemany("INSERT INTO orchestration_v2_projection_runtime_requests (thread_id, kind, status) VALUES "
                         "(?, ?, ?)", [("t-ask", "user_input", "pending"), ("t-ask", "command", "pending"),
                                       ("t-ask", "user_input", "resolved")])
        # A finished run, an interrupted run, a settled thread and an archived one are not in flight.
        thread("t-done", "Finished")
        run("t-done", 1, "completed")
        thread("t-cut", "Interrupted")
        run("t-cut", 1, "interrupted")
        thread("t-settled", "Settled", settledOverride="settled")
        run("t-settled", 1, "running")
        thread("t-archived", "Archived")
        run("t-archived", 1, "running")
        conn.execute("UPDATE orchestration_v2_projection_threads SET archived_at = 'x' WHERE thread_id = 't-archived'")
        # An orphan: its child row still says running, but its parent's run ended. Neither shows.
        thread("t-old", "Old parent")
        old = run("t-old", 1, "completed")
        child("c5", "t-old", old, "running", title="Orphan")
        thread("child:c5", "orphan thread", lineage={"relationshipToParent": "subagent"})
        run("child:c5", 1, "interrupted")
        # A parent whose turn ended while the child it delegated still runs in its own thread: both show. A native
        # child of that ended run has no thread of its own, so it ended with the run and does not show.
        thread("t-wait", "Waits on its delegate")
        ended = run("t-wait", 1, "completed")
        child("c7", "t-wait", ended, "running", title="Still delegated")
        thread("child:c7", "delegate thread", lineage={"relationshipToParent": "subagent"})
        run("child:c7", 1, "running")
        # A reused delegated child whose subagent row went idle between turns still keeps its parent live while queued.
        child("c10", "t-wait", ended, "idle", title="Queued follow-up delegate")
        thread("child:c10", "queued delegate thread", lineage={"relationshipToParent": "subagent"})
        run("child:c10", 1, "queued")
        child("c8", "t-wait", ended, "running", "provider_native", title="Stale native")
        child("c9", "t-wait", ended, "running", title="Archived delegate")
        thread("child:c9", "archived delegate thread", lineage={"relationshipToParent": "subagent"})
        run("child:c9", 1, "running")
        conn.execute("UPDATE orchestration_v2_projection_threads SET archived_at = 'x' WHERE thread_id = 'child:c9'")
        # Hostile text: a lone surrogate (as raw bytes in the column, escaped in the JSON), control characters and a
        # huge title.
        thread("t-hostile", b"x\xed\xa0\x80y\x00z\x1b[31m" + b"w" * 5000)
        hostile = run("t-hostile", 4, "running", model="m\ud800")
        child("c6", "t-hostile", hostile, "running", title="\x07bell " + "q" * 900, progress="\ud83d")
        conn.commit()

        started = time.perf_counter()
        got = read(db)
        took = time.perf_counter() - started
        assert got is not None, problem
        by = {f["thread"]: f for f in got}
        assert set(by) == {"t-main", "t-ask", "t-hostile", "t-wait"}, sorted(by)
        assert [c["id"] for c in by["t-wait"]["children"]] == ["c10", "c7"] and by["t-wait"]["model"] == "claude-opus-5-5"
        main_flight = by["t-main"]
        assert main_flight["title"] == "Build the feed" and main_flight["model"] == "claude-fable-5-2"
        assert [c["title"] for c in main_flight["children"]] == ["Design A", "Design B", "Fetch notes"]
        assert main_flight["children"][2] == {"id": "c3", "thread": "child:c3", "title": "Fetch notes",
                                              "model": "claude-haiku-5-5", "provider": "claudeAgent",
                                              "origin": "provider_native", "started": "2026-12-05T11:00:3Z",
                                              "progress": "Reading the notes"}
        assert main_flight["children"][1]["model"] is None and main_flight["questions"] == 0
        assert (by["t-ask"]["questions"], by["t-ask"]["approvals"], by["t-ask"]["provider"]) == (1, 1, "codex")
        bad = by["t-hostile"]
        for text in (bad["title"], bad["model"], bad["children"][0]["title"], bad["children"][0]["progress"]):
            assert len(text) <= TEXT_CAP and text.encode("utf-8") and not any(ord(c) < 32 for c in text), text
        assert bad["title"].startswith("x\ufffd") and bad["title"].endswith("w") and len(bad["title"]) == TEXT_CAP
        json.dumps(got, ensure_ascii=False).encode("utf-8")  # No lone surrogate is left anywhere.

        # T3 writes while Rook reads: the read sees one state or the next, never fails, and never blocks the write.
        writer = sqlite3.connect(db, timeout=0)
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("UPDATE orchestration_v2_projection_runs SET status = 'completed' WHERE run_id = ?", (main,))
        assert [c["id"] for c in next(f for f in read(db) if f["thread"] == "t-main")["children"]] == ["c1", "c2", "c3"]
        writer.commit()
        # Its run ended: the native child ended with it, and the delegates that run in their own threads stay.
        assert [c["id"] for c in next(f for f in read(db) if f["thread"] == "t-main")["children"]] == ["c1", "c2"]
        writer.close()

        # Bad JSON in a payload is unknown, not a partial list.
        conn.execute("UPDATE orchestration_v2_projection_threads SET payload_json = '{oops' WHERE thread_id = 't-ask'")
        conn.commit()
        assert read(db) is None and "could not be read" in problem
        # A changed schema is unknown: a missing column, then a missing table.
        conn.execute("UPDATE orchestration_v2_projection_threads SET payload_json = '{}' WHERE thread_id = 't-ask'")
        conn.execute("ALTER TABLE orchestration_v2_projection_subagents DROP COLUMN origin")
        conn.commit()
        assert read(db) is None and "lacks origin" in problem, problem
        conn.execute("DROP TABLE orchestration_v2_projection_subagents")
        conn.commit()
        assert read(db) is None and "lacks" in problem, problem
        conn.close()
        before = db.stat().st_mtime_ns
        read(db)
        assert db.stat().st_mtime_ns == before  # The read never wrote.
        assert all(is_placeholder_title(t) for t in ("", "  ", "New thread", "new thread", "Untitled", "A thread"))
        assert not is_placeholder_title("Auto-name Orrery Planets") and not is_placeholder_title("Tech: rook")
    print(f"t3_state check passed (one read of the scratch file took {took * 1000:.1f} ms)")


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        import desk  # Here only: another machine runs this file alone over SSH, with no desk beside it.
        desk.refuse_real_state()
        check()
    else:  # Another machine runs this source over SSH: print what is in flight there, or null.
        print(json.dumps(read()))
