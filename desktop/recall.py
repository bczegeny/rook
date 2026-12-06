"""Rook's memory search: words in the journal's requests and answers, and in the memory notes, found in one step.

The index lives in its own file, search.db, beside the journal. Each search first catches it up from the journal,
which it opens read-only, and from the notes folder. Deleting the file costs only a rebuild at the next search. Each
search adds one line to search.jsonl in the same private folder, which the nightly reflection reads.
Rook runs recall.py search <words...>. recall.py rebuild builds the index again from nothing.
Check its logic with scripts/release-checks recall
"""

from datetime import datetime
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time

# Isolated mode (-I) omits this script's folder from sys.path; put it first so sibling imports resolve.
_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import desk  # noqa: E402
import journal  # noqa: E402  Standard library only, so it costs a search nothing. Never import memory or relay here.

VERSION = 1  # An index of another version, or of the other kind of turns table, is deleted and built again.
TOKENIZE = "porter unicode61 remove_diacritics 2"  # Stemming lets "decided" find "decide". remove_diacritics 2 needs 3.27.
# contentless_delete needs SQLite 3.43. An older SQLite keeps a copy of the turns' words in the index instead, which
# makes the file 2 to 3 times larger: measured 8 MB against 4 MB for nine days, 268 MB against 94 MB for a year.
# Output reads the words from the journal either way.
CONTENTLESS = sqlite3.sqlite_version_info >= (3, 43, 0)
BUSY_SECONDS = 2  # A second search waits this long for the first one's catch-up, which takes milliseconds.
SETTLE_SECONDS = 3600  # journal.answer() may still write to an ended row within seconds. An hour is far past that.
RECENCY_DAYS = 365  # A turn this old needs about twice the relevance to beat a fresh one. A tuning value, not a cap.
# The output goes into Rook's context, which costs tokens and time on every later step of the turn. These keep it under
# about 9 KB, about 2,000 tokens. Rook can search again with other words.
MOST_NOTES = 5
MOST_TURNS = 8
REQUEST_WHOLE = 400  # Characters. A longer request shows as a snippet of REQUEST_TOKENS tokens.
REQUEST_TOKENS = 32
ANSWER_TOKENS = 48
NOTE_WHOLE = 600  # Characters. A longer note paragraph shows its start and " …".
WHO = {"spoken": "the owner spoke", "typed": "the owner typed"}
NO_WORDS = "Give one or more words to search for."


class Stale(sqlite3.DatabaseError):
    """The index is of another version, or the journal it was built from was replaced."""


def index_path():
    return desk.state_dir() / "rook/search.db"


def log_path():
    return desk.state_dir() / "rook/search.jsonl"


def notes_dir():
    """The memory notes folder, or None when there is none to search. These lines mirror memory.is_shared(),
    memory.memory_dir() and memory.rook_workspace(), because importing memory costs a search 50 ms or more."""
    home = Path.home()
    if not (home / ".agents/hooks/memory-context.sh").is_file():
        return desk.data_dir() / "rook/memory"
    import subprocess  # Here: own mode does not pay for its import.
    try:  # Exit 3 means memory is off in that folder: the search covers the journal only.
        done = subprocess.run([str(home / ".agents/bin/memory-dir"), "--start", str(home / "Work")],
                              capture_output=True, text=True, stdin=subprocess.DEVNULL)
    except OSError:
        return None
    return Path(done.stdout.strip()) if done.returncode == 0 and done.stdout.strip() else None


def _version():
    return f"{VERSION} {'contentless' if CONTENTLESS else 'stored'}"


def _schema():
    turns = ", content = '', contentless_delete = 1" if CONTENTLESS else ""
    return (f"CREATE VIRTUAL TABLE turns USING fts5(text, answer, tokenize = '{TOKENIZE}'{turns})",  # rowid = seq
            "CREATE TABLE seen (seq INTEGER PRIMARY KEY, updated REAL NOT NULL, at REAL NOT NULL)",
            f"CREATE VIRTUAL TABLE notes USING fts5(path UNINDEXED, line UNINDEXED, body, tokenize = '{TOKENIZE}')",
            "CREATE TABLE files (path TEXT PRIMARY KEY, mtime_ns INTEGER NOT NULL, size INTEGER NOT NULL)",
            "CREATE TABLE meta (key TEXT PRIMARY KEY, value)")


def _delete_index():
    path = index_path()
    for name in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
        name.unlink(missing_ok=True)


def _open_index():
    """search.db, private and in WAL mode, with its tables, inside an open write transaction."""
    path = index_path()
    desk.ensure_dir(path.parent)
    os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600))  # SQLite gives -wal and -shm its mode.
    conn = sqlite3.connect(str(path), timeout=BUSY_SECONDS, isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")  # A crash costs at most a rebuild.
        conn.execute("BEGIN IMMEDIATE")
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'meta'").fetchone():
            for statement in _schema():
                conn.execute(statement)
            conn.execute("INSERT INTO meta VALUES ('version', ?)", (_version(),))
        elif (conn.execute("SELECT value FROM meta WHERE key = 'version'").fetchone() or (None,))[0] != _version():
            raise Stale("another version")
    except BaseException:
        conn.close()
        raise
    return conn


def _open_journal():
    """The journal, read-only, or None when it has no requests yet."""
    path = Path(journal.MAILBOX)
    if not path.is_file():
        return None
    # Not Path.as_uri(): on Python 3.14 it imports urllib.request, which costs a search 30 ms or more.
    uri = str(path.resolve()).replace("%", "%25").replace("?", "%3f").replace("#", "%23")
    conn = sqlite3.connect(f"file:{uri}?mode=ro", uri=True)
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'requests'").fetchone():
        conn.close()
        return None
    return conn


def _paragraphs(text):
    """Each paragraph of a note, split at blank lines, with the number of its first line."""
    first, lines = 0, []
    for number, line in enumerate(text.splitlines(), 1):
        if line.strip():
            first = first if lines else number
            lines.append(line)
        elif lines:
            yield first, "\n".join(lines)
            lines = []
    if lines:
        yield first, "\n".join(lines)


def _catch_up(conn, record, now):
    """Bring the index up to the journal and the notes folder, in the open transaction, and commit."""
    settled = int((conn.execute("SELECT value FROM meta WHERE key = 'settled'").fetchone() or (0,))[0])
    if record:
        if (record.execute("SELECT max(seq) FROM requests").fetchone()[0] or 0) < settled:
            raise Stale("the journal was replaced")
        moving = True
        for seq, at, updated, state, text, answer in record.execute(
                "SELECT seq, at, updated, state, text, answer FROM requests WHERE seq > ? ORDER BY seq", (settled,)):
            was = conn.execute("SELECT updated FROM seen WHERE seq = ?", (seq,)).fetchone()
            keep = state not in ("empty", "hearing")  # No words, or words not yet transcribed.
            if was and (not keep or was[0] != updated):
                conn.execute("DELETE FROM turns WHERE rowid = ?", (seq,))
                conn.execute("DELETE FROM seen WHERE seq = ?", (seq,))
            if keep and (not was or was[0] != updated):
                conn.execute("INSERT INTO turns (rowid, text, answer) VALUES (?, ?, ?)", (seq, text, answer or ""))
                conn.execute("INSERT INTO seen (seq, updated, at) VALUES (?, ?, ?)", (seq, updated, at))
            # A row stuck in flight holds settled back only until Rook's next start ends it (journal.settle_start).
            moving = moving and state in journal.ENDED and updated < now - SETTLE_SECONDS
            settled = seq if moving else settled
    elif settled:
        raise Stale("the journal is gone")
    conn.execute("INSERT OR REPLACE INTO meta VALUES ('settled', ?)", (settled,))
    folder, found = notes_dir(), {}
    try:
        for entry in list(os.scandir(folder)) if folder else ():
            if entry.name.endswith(".md") and not entry.name.startswith(".") and entry.name != "MEMORY.md" \
                    and entry.is_file():
                info = entry.stat()
                found[entry.path] = (info.st_mtime_ns, info.st_size)
    except OSError:  # No folder yet, or a file gone since the scan: the next search sees it.
        pass
    known = {path: (mtime, size) for path, mtime, size in conn.execute("SELECT path, mtime_ns, size FROM files")}
    for path in known.keys() - found.keys():
        conn.execute("DELETE FROM notes WHERE path = ?", (path,))
        conn.execute("DELETE FROM files WHERE path = ?", (path,))
    for path, mark in found.items():
        if known.get(path) == mark:
            continue
        conn.execute("DELETE FROM notes WHERE path = ?", (path,))
        conn.execute("DELETE FROM files WHERE path = ?", (path,))
        try:
            text = Path(path).read_text(errors="replace")
        except OSError:  # Gone since the scan: the next search sees it gone.
            continue
        conn.executemany("INSERT INTO notes (path, line, body) VALUES (?, ?, ?)",
                         [(path, line, body) for line, body in _paragraphs(text)])
        conn.execute("INSERT INTO files VALUES (?, ?, ?)", (path, *mark))
    conn.execute("COMMIT")


def _indexed(work):
    """work(index, journal, now) on a caught-up index. A damaged or stale index is deleted and built once more.
    Return (code, result): code 0 with work's result, or 1 after one plain line on stderr."""
    for attempt in (1, 2):
        conn = record = None
        try:
            now = time.time()
            conn = _open_index()
            record = _open_journal()
            _catch_up(conn, record, now)
            return 0, work(conn, record, now)
        except sqlite3.DatabaseError as error:
            # The message can hold the query's words, which stay out of stderr and the system journal.
            if "locked" in str(error):
                print("Another search is updating the search index. Try again in a moment.", file=sys.stderr)
                return 1, None
            if not _fts5_works():
                print(f"Search needs SQLite 3.27 or newer with FTS5 full-text search. This Python's SQLite "
                      f"{sqlite3.sqlite_version} cannot run it.", file=sys.stderr)
                return 1, None
            if attempt == 2:
                print(f"Search failed: the search index could not be built ({type(error).__name__}).", file=sys.stderr)
                return 1, None
            _delete_index()
        finally:
            for open_conn in (record, conn):
                if open_conn:
                    open_conn.close()


def _fts5_works():
    try:
        sqlite3.connect(":memory:").execute(f"CREATE VIRTUAL TABLE t USING fts5(x, tokenize = '{TOKENIZE}')")
        return True
    except sqlite3.Error:
        return False


def _match(words, any_word):
    """An FTS5 query of these words, each a quoted string, so no operator, column filter or bracket reaches the parser."""
    return (" OR " if any_word else " ").join('"' + word.replace('"', '""') + '"' for word in words)


def _hits(conn, record, match, now):
    """The best note paragraphs and the best turns for match. A turn whose journal row is gone is left out."""
    notes = conn.execute("SELECT path, line, body FROM notes WHERE notes MATCH ? ORDER BY bm25(notes) LIMIT ?",
                         (match, MOST_NOTES)).fetchall()
    turns = []
    if record:
        # The request's words count double: they are short, and usually the owner's.
        ranked = conn.execute(
            "SELECT t.rowid FROM (SELECT rowid, bm25(turns, 2.0, 1.0) AS score FROM turns WHERE turns MATCH ?) t "
            "JOIN seen ON seen.seq = t.rowid ORDER BY t.score / (1 + (? - seen.at) / 86400.0 / ?)",
            (match, now, RECENCY_DAYS))
        for (seq,) in ranked:
            row = record.execute("SELECT at, source, text, answer, draft FROM requests WHERE seq = ?", (seq,)).fetchone()
            if row:
                turns.append(row)
                if len(turns) == MOST_TURNS:
                    break
    return notes, turns


def _marked(notes, turns, match):
    """The words to print, with the matched words in « and », from a temporary in-memory table of only these rows."""
    mem = sqlite3.connect(":memory:")
    try:
        mem.execute(f"CREATE VIRTUAL TABLE t USING fts5(a, b, tokenize = '{TOKENIZE}')")
        rows = [(body[:NOTE_WHOLE], "") for _, _, body in notes] + [(text, answer or "") for _, _, text, answer, _ in turns]
        mem.executemany("INSERT INTO t (rowid, a, b) VALUES (?, ?, ?)", [(n, *row) for n, row in enumerate(rows)])
        marks = {n: found for n, *found in mem.execute(
            "SELECT rowid, highlight(t, 0, '«', '»'), snippet(t, 0, '«', '»', '…', ?), snippet(t, 1, '«', '»', '…', ?) "
            "FROM t WHERE t MATCH ?", (REQUEST_TOKENS, ANSWER_TOKENS, match))}
    finally:
        mem.close()

    def flat(text):
        return " ".join(text.split())
    out = []
    for n, (a, b) in enumerate(rows):
        whole, part, answer = marks.get(n, (a, a, b))  # A note cut before its match shows plain.
        if n < len(notes):
            out.append(flat(whole) + (" …" if len(notes[n][2]) > NOTE_WHOLE else ""))
        else:
            out.append((flat(whole if len(a) <= REQUEST_WHOLE else part), flat(answer) if b.strip() else ""))
    return out[:len(notes)], out[len(notes):]


def _plural(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def _shown(path):
    home = str(Path.home()) + os.sep
    return "~/" + path[len(home):] if path.startswith(home) else path


def search(query):
    """Print the notes and turns that match query, log the search, and return the exit code."""
    words = re.findall(r"\w+", query)
    if not words:
        print(NO_WORDS, file=sys.stderr)
        return 2
    shown, start = " ".join(words), time.perf_counter()

    def work(conn, record, now):
        for any_word in (False, True):
            match = _match(words, any_word)
            notes, turns = _hits(conn, record, match, now)
            if notes or turns or len(words) == 1:
                break
        return any_word, match, notes, turns, (time.perf_counter() - start) * 1000
    code, found = _indexed(work)
    if code:
        return code
    any_word, match, notes, turns, ms = found
    _log({"at": time.time(), "query": shown, "match": "none" if not (notes or turns) else "any" if any_word else "all",
          "turns": len(turns), "notes": len(notes), "ms": round(ms, 1), "note_files": [path for path, _, _ in notes]})
    if not (notes or turns):
        print(f'No turn or note matches "{shown}", with all the words or with any of them.')
        return 0
    note_words, turn_words = _marked(notes, turns, match)
    out = [f'Search for "{shown}" ({"any word" if any_word else "all words"}): {_plural(len(notes), "note")}, '
           f'{_plural(len(turns), "turn")}, {ms:.0f} ms.']
    if notes:
        out += ["", "Notes, best match first:"]
        out += [f"- {_shown(path)}, line {line}:\n  {text}" for (path, line, _), text in zip(notes, note_words)]
    if turns:
        out += ["", "Turns, best match first:"]
        for (at, source, _, _, draft), (request, answer) in zip(turns, turn_words):
            out.append(f"- {datetime.fromtimestamp(at).strftime('%Y-%m-%d %a %H:%M')}, "
                       f"{WHO.get(source, f'a message from {source}')}:\n  Request: {request}")
            if answer:
                out.append(f"  Rook{' (unfinished answer)' if draft else ''}: {answer}")
    print("\n".join(out))
    return 0


def _log(row):
    """One line in search.jsonl for the nightly reflection. The query is the owner's words: it stays in this file."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW
    try:
        with os.fdopen(os.open(log_path(), flags, 0o600), "a") as out:
            os.fchmod(out.fileno(), 0o600)
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as error:
        print(f"Could not write the search log: {error.strerror}.", file=sys.stderr)


def rebuild():
    _delete_index()
    code, counts = _indexed(lambda conn, record, now: [conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                                                       for table in ("seen", "notes")])
    if not code:
        print(f"Rebuilt the search index: {_plural(counts[0], 'turn')} and {_plural(counts[1], 'note paragraph')}.")
    return code


def main(argv):
    if argv[:1] == ["search"]:
        return search(" ".join(argv[1:]))
    if argv == ["rebuild"]:
        return rebuild()
    print("Usage: recall.py search <words...>, or recall.py rebuild", file=sys.stderr)
    return 2


def check():
    import contextlib
    import hashlib
    import io
    import shutil
    global BUSY_SECONDS, CONTENTLESS, TOKENIZE
    base = Path.cwd()  # The check's scratch working folder.

    def run(*argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def logged():
        try:
            return [json.loads(line) for line in log_path().read_text().splitlines()]
        except FileNotFoundError:
            return []

    def found(*words):
        code, out, err = run("search", *words)
        assert code == 0 and not err, (words, code, out, err)
        return out

    for contentless in (True, False):  # Both kinds of turns table: an older SQLite gets the stored one.
        CONTENTLESS = contentless
        for name in ("XDG_STATE_HOME", "XDG_DATA_HOME"):
            os.environ[name] = str(base / f"{name.lower()}-{contentless}")
        now = time.time()
        record = journal.Journal().open()

        def turn(name, source, text, answer, at, end="closed"):
            record.accept(name, "s1", source, text, at=at)
            if answer is not None:
                record.answer([name], answer)
            if end:
                record.close([name], end)
        turn("t1", "spoken", "Should we move the dashboards to Postgres before the migration?",
             "I would wait until the migration lands, then switch the dashboards.", now - 2 * 86400)
        turn("t2", "typed", "What did we decide about the zebra crossing?", "You chose the north side.", now - 3600)
        turn("t3", "watch", "The build thread finished the migration script.", None, now - 60, end=None)
        record.draft("t3", "Reading the thread's")
        turn("t4", "spoken", "", None, now - 50, end="empty")
        notes = desk.data_dir() / "rook/memory"
        notes.mkdir(parents=True)
        (notes / "decisions.md").write_text("# Decisions\n\nThe owner chose Postgres over SQLite\nfor the dashboards.\n\n"
                                            "Tea at four.\n")
        (notes / "MEMORY.md").write_text("- Postgres is in the index already.\n")
        (notes / ".hidden.md").write_text("Postgres in a dot file.\n")
        (notes / "sub").mkdir()
        (notes / "sub/deep.md").write_text("Postgres in a subfolder.\n")
        (notes / "long.md").write_text("Pelican " + "word " * 200 + "albatross at the end.\n")
        record.conn.close()
        db = Path(journal.MAILBOX)
        before = hashlib.sha256(db.read_bytes()).hexdigest()

        # A search finds a request and a note paragraph, reads the journal read-only, and changes nothing in it.
        connects, real_connect = [], sqlite3.connect
        sqlite3.connect = lambda *a, **k: connects.append(a[0]) or real_connect(*a, **k)
        try:
            out = found("postgres", "migration!")
        finally:
            sqlite3.connect = real_connect
        journal_opens = [c for c in connects if "mailbox.db" in str(c)]
        assert journal_opens and all(c.endswith("?mode=ro") for c in journal_opens), connects
        assert hashlib.sha256(db.read_bytes()).hexdigest() == before
        assert out.startswith('Search for "postgres migration" (all words): 0 notes, 1 turn, '), out
        assert "\n- " in out and "the owner spoke:\n  Request: Should we move the dashboards to «Postgres» before " \
               "the «migration»?\n  Rook: I would wait until the «migration» lands" in out, out
        out = found("Postgres")
        assert f"- {notes / 'decisions.md'}, line 3:\n  The owner chose «Postgres» over SQLite for the dashboards." in out
        assert "index already" not in out and "dot file" not in out and "subfolder" not in out, out
        assert out.startswith('Search for "Postgres" (all words): 1 note, 1 turn,') and "Notes, best match" in out, out
        # An answer's words, the stemmed form, and a message from another source with its unfinished answer.
        assert "the owner typed:\n  Request: What did we decide about the zebra crossing?\n  Rook: You chose the " \
               "«north» side." in found("north")
        out = found("migrations")
        assert "a message from watch:\n  Request: The build thread finished the «migration» script.\n  Rook (unfinished " \
               "answer): Reading the thread's" in out and ", 2 turns," in out, out
        # A long note shows its start, cut; a match past the cut shows plain.
        out = found("albatross")
        assert "«Pelican» word word" in found("pelican") and out.endswith(" wo …\n") and "«" not in out, out
        # No turn has all the words, so any word ranks, and none at all prints the no-match line.
        assert found("zebra", "kumquat").startswith('Search for "zebra kumquat" (any word): 0 notes, 1 turn,')
        assert found("xylophone") == 'No turn or note matches "xylophone", with all the words or with any of them.\n'

        # A row whose answer changes after it was indexed is found by its new words, and no longer by its old ones.
        record = journal.Journal().open()
        record.answer(["t2"], "You chose the south side, by the kumquat stand.")
        record.answer(["t3"], "The migration script is merged.")
        record.close(["t3"])
        assert "«kumquat» stand" in found("kumquat") and "zebra" not in found("north")
        assert "Rook: The migration script is «merged»." in found("merged")
        # An edited note is read again, and a deleted one leaves the results.
        (notes / "decisions.md").write_text("The owner chose Postgres, and a kiwi.\n")
        assert "line 1:\n  The owner chose Postgres, and a «kiwi»." in found("kiwi")
        (notes / "decisions.md").unlink()
        assert "Notes," not in found("postgres") and found("kiwi").startswith("No turn or note matches")

        # No input reaches FTS5's parser as syntax.
        for query in ('"', '""', "*", "NEAR(a b)", "-x", "a:b", "text:postgres", "(", ")", "^a", "AND", "OR NOT",
                      "a\"b", "'", "{text}", "+", "postgres*", "NEAR"):
            code, out, err = run("search", query)
            assert code in (0, 2) and (out or err) and "Error" not in err and "Traceback" not in err, (query, out, err)
        assert "«Postgres»" in found("postgres*")
        for words in ((), ("*", "--", "!")):
            assert run("search", *words) == (2, "", NO_WORDS + "\n"), words

        # One log row per search, private, with the query; a failed search and a rebuild add none.
        rows = logged()
        assert rows and all(set(row) == {"at", "query", "match", "turns", "notes", "ms", "note_files"} for row in rows)
        assert rows[0]["query"] == "postgres migration" and rows[0]["match"] == "all" and rows[0]["turns"] == 1, rows[0]
        assert {"any", "none"} <= {row["match"] for row in rows}
        assert any(row["note_files"] == [str(notes / "decisions.md")] for row in rows), rows
        count = len(rows)
        code, out, err = run("rebuild")
        assert code == 0 and out == "Rebuilt the search index: 3 turns and 1 note paragraph.\n", (out, err)
        assert len(logged()) == count
        for path in (index_path(), log_path()):
            assert path.stat().st_mode & 0o777 == 0o600, path

        # The leading rows that ended over an hour ago settle; the first row still in flight stops it.
        record.accept("t5", "s1", "spoken", "Is the walrus fed?", at=now - 40)  # In flight.
        record.write("UPDATE requests SET updated = updated - 7200")

        def settled():
            conn = sqlite3.connect(index_path())
            try:
                return conn.execute("SELECT value FROM meta WHERE key = 'settled'").fetchone()[0]
            finally:
                conn.close()
        found("walrus")
        assert settled() == 4, settled()
        record.answer(["t5"], "The walrus is fed.")  # Its answer, written later, is still caught.
        assert "The walrus is «fed»." in found("fed")

        # A row removed from the journal never prints, and a rebuild purges its words.
        record.write("DELETE FROM requests WHERE turn = 't2'")
        assert found("kumquat").startswith("No turn or note matches") and run("rebuild")[0] == 0
        conn = sqlite3.connect(index_path())
        assert conn.execute("SELECT count(*) FROM turns WHERE turns MATCH 'kumquat'").fetchone()[0] == 0
        conn.close()

        # A damaged index is deleted and built again.
        _delete_index()
        index_path().write_bytes(b"not a database " * 300)
        assert "«walrus»" in found("walrus") and index_path().stat().st_mode & 0o777 == 0o600
        # A replaced journal, lower than what settled, builds the index again: old words find nothing.
        record.conn.close()
        for suffix in ("", "-wal", "-shm"):
            Path(str(db) + suffix).unlink(missing_ok=True)
        record = journal.Journal().open()
        record.accept("n1", "s2", "typed", "A fresh start.", at=now)
        assert settled() == 4 and found("walrus").startswith("No turn or note matches") and settled() == 0
        assert "«fresh»" in found("fresh")
        record.conn.close()

    # A search that waits too long for another one's catch-up says so, and keeps the index.
    BUSY_SECONDS = 0.1
    holder = sqlite3.connect(index_path(), isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    count = len(logged())
    code, out, err = run("search", "fresh")
    holder.execute("ROLLBACK")
    holder.close()
    BUSY_SECONDS = 2
    assert (code, out) == (1, "") and err == "Another search is updating the search index. Try again in a moment.\n"
    assert len(logged()) == count and "«fresh»" in found("fresh")

    # Without FTS5, one plain line, exit 1, and nothing logged. Here a tokenizer that does not exist stands in for it.
    TOKENIZE, count = "no-such-tokenizer", len(logged())
    _delete_index()
    code, out, err = run("search", "secret words")
    TOKENIZE = "porter unicode61 remove_diacritics 2"
    assert (code, out) == (1, "") and "Search needs SQLite 3.27 or newer with FTS5" in err and "secret" not in err, err
    assert len(logged()) == count

    # Shared mode: the notes come from the folder memory-dir prints, and exit 3 leaves the journal only.
    shared = base / "shared-notes"
    shared.mkdir()
    (shared / "people.md").write_text("Ada runs the observatory.\n")
    agents = Path.home() / ".agents"
    (agents / "hooks").mkdir(parents=True)
    (agents / "hooks/memory-context.sh").write_text("")
    (agents / "bin").mkdir()
    memory_dir = agents / "bin/memory-dir"
    for code in (0, 3):
        memory_dir.write_text(f'#!/bin/sh\n[ "$1 $2" = "--start {Path.home() / "Work"}" ] || exit 9\n'
                              f'echo {shared}\nexit {code}\n')
        memory_dir.chmod(0o700)
        out = found("observatory")
        assert ("«observatory»" in out) == (code == 0), (code, out)
    shutil.rmtree(agents)

    # The command line: no words is exit 2.
    import subprocess
    done = subprocess.run([sys.executable, __file__, "search"], capture_output=True, text=True)
    assert (done.returncode, done.stdout, done.stderr) == (2, "", NO_WORDS + "\n"), done
    print(f"Recall: all checks passed, with the contentless and the stored turns table "
          f"(SQLite {sqlite3.sqlite_version}).")


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        desk.refuse_real_state()
        check()
    else:
        sys.exit(main(sys.argv[1:]))
