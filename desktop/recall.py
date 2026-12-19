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
import unicodedata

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
NOTE_WHOLE = 600  # Characters. A longer note paragraph shows a snippet around its match.
WHO = {"spoken": "the owner spoke", "typed": "the owner typed",
       "side": "the owner asked a side question, and a one-shot copy of Rook answered"}
NO_WORDS = "Give one or more words to search for."
MEMORY_OFF = "Rook's memory is off, so there is nothing to search."


class Stale(sqlite3.DatabaseError):
    """The index is of another version, or the journal it was built from was replaced."""


class JournalError(Exception):
    """The journal could not be read. It is not the index's fault, so the index stays as it is."""


def _read(record, sql, args=()):
    """Rows from the journal. Its faults become JournalError, so they never cost the index a rebuild."""
    try:
        yield from record.execute(sql, args)
    except sqlite3.DatabaseError as error:
        raise JournalError(type(error).__name__) from error


def index_path():
    return desk.state_dir() / "rook/search.db"


def log_path():
    return desk.state_dir() / "rook/search.jsonl"


def notes_dir():
    """The memory notes folder, None when there is none to search, or False when memory-dir fails now, so the notes
    the index knows stay. These lines mirror memory.is_shared(), memory.memory_dir() and memory.rook_workspace(),
    because importing memory costs a search 50 ms or more."""
    home = Path.home()
    if not (home / ".agents/hooks/memory-context.sh").is_file():
        return desk.data_dir() / "rook/memory"
    import subprocess  # Here: own mode does not pay for its import.
    try:  # Exit 3 means memory is off in that folder: the search covers the journal only.
        # The time-out is memory._resolve_shared_dir's own, for the same command.
        done = subprocess.run([str(home / ".agents/bin/memory-dir"), "--start", str(home / "Work")],
                              capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=15,
                              **desk.subprocess_kwargs())
    except (OSError, subprocess.TimeoutExpired):
        return False
    if done.returncode == 3:
        return None
    return Path(done.stdout.strip()) if done.returncode == 0 and done.stdout.strip() else False


def memory_off():
    """True when the memory setting is off. It mirrors settings.memory_in_force(), because importing settings costs a
    search 20 ms or more."""
    try:
        value = json.loads((desk.config_dir() / "rook/settings.json").read_text(encoding="utf-8")).get("memory")
    except (OSError, ValueError, AttributeError):
        return False
    return isinstance(value, str) and value.strip().lower() == "off"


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
    fd = desk.open_file(path, os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        desk.fchmod(fd, 0o600)  # SQLite gives -wal and -shm this mode.
    finally:
        os.close(fd)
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
    try:
        conn = sqlite3.connect(f"file:{uri}?mode=ro", uri=True)
    except sqlite3.DatabaseError as error:
        raise JournalError(type(error).__name__) from error
    try:
        if next(_read(conn, "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'requests'"), None):
            return conn
    except BaseException:
        conn.close()
        raise
    conn.close()
    return None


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


def _note_files(folder):
    """Each note in folder, as path -> (mtime_ns, size), or None when the folder cannot be listed now, so the notes
    the index knows stay. Links are skipped, as memory.py skips them."""
    found = {}
    if folder is False:
        return None
    if not folder:
        return found
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if not entry.name.endswith(".md") or entry.name.startswith(".") or entry.name == "MEMORY.md":
                    continue
                try:
                    if entry.is_file(follow_symlinks=False):
                        info = entry.stat(follow_symlinks=False)
                        found[entry.path] = (info.st_mtime_ns, info.st_size)
                except FileNotFoundError:  # Gone since the listing. Any other error is the folder's.
                    pass
    except (FileNotFoundError, NotADirectoryError):  # No folder: its notes are gone.
        return {}
    except OSError:
        return None
    return found


def _catch_up(conn, record, folder, now):
    """Bring the index up to the journal and the notes folder, in the open transaction, and commit."""
    settled = int((conn.execute("SELECT value FROM meta WHERE key = 'settled'").fetchone() or (0,))[0])
    high = max(settled, conn.execute("SELECT max(seq) FROM seen").fetchone()[0] or 0)  # What the index holds.
    if record:
        if (next(_read(record, "SELECT max(seq) FROM requests"))[0] or 0) < high:
            raise Stale("the journal was replaced")
        moving = True
        for seq, at, updated, state, text, answer, source in _read(
                record, "SELECT seq, at, updated, state, text, answer, source FROM requests WHERE seq > ? ORDER BY seq",
                (settled,)):
            was = conn.execute("SELECT updated FROM seen WHERE seq = ?", (seq,)).fetchone()
            keep = source != "realtime_audit" and state not in ("empty", "hearing")  # No words, or words not yet transcribed.
            if was and (not keep or was[0] != updated):
                conn.execute("DELETE FROM turns WHERE rowid = ?", (seq,))
                conn.execute("DELETE FROM seen WHERE seq = ?", (seq,))
            if keep and (not was or was[0] != updated):
                conn.execute("INSERT INTO turns (rowid, text, answer) VALUES (?, ?, ?)", (seq, text, answer or ""))
                conn.execute("INSERT INTO seen (seq, updated, at) VALUES (?, ?, ?)", (seq, updated, at))
            # A row stuck in flight holds settled back only until Rook's next start ends it (journal.settle_start).
            moving = moving and (source == "realtime_audit" or state in journal.ENDED and updated < now - SETTLE_SECONDS)
            settled = seq if moving else settled
    elif high:
        raise Stale("the journal is gone")
    conn.execute("INSERT OR REPLACE INTO meta VALUES ('settled', ?)", (settled,))
    known = {path: (mtime, size) for path, mtime, size in conn.execute("SELECT path, mtime_ns, size FROM files")}
    found = _note_files(folder)
    found = known if found is None else found
    for path in known.keys() - found.keys():
        conn.execute("DELETE FROM notes WHERE path = ?", (path,))
        conn.execute("DELETE FROM files WHERE path = ?", (path,))
    for path, mark in found.items():
        if known.get(path) == mark:
            continue
        conn.execute("DELETE FROM notes WHERE path = ?", (path,))
        conn.execute("DELETE FROM files WHERE path = ?", (path,))
        try:
            with open(desk.open_file(path, os.O_RDONLY), encoding="utf-8", errors="replace") as handle:
                text = handle.read()
        except OSError:  # Gone, or replaced by a link, since the scan: the next search sees it.
            continue
        conn.executemany("INSERT INTO notes (path, line, body) VALUES (?, ?, ?)",
                         [(path, line, body) for line, body in _paragraphs(text)])
        conn.execute("INSERT INTO files VALUES (?, ?, ?)", (path, *mark))
    conn.execute("COMMIT")


def _indexed(work, fresh=False):
    """work(index, journal, now) on a caught-up index, built from nothing when fresh. A damaged or stale index is
    deleted and built once more. Return (code, result): code 0 with work's result, or 1 after one plain line on
    stderr."""
    folder = notes_dir()  # Before the index's write lock: in shared mode it runs a command.
    for attempt in (1, 2):
        conn = record = None
        try:
            if fresh:
                _delete_index()
            now = time.time()
            conn = _open_index()
            record = _open_journal()
            _catch_up(conn, record, folder, now)
            return 0, work(conn, record, now)
        except JournalError as error:  # Never the index's fault, so it stays.
            print(f"Search failed: the journal could not be read ({error}).", file=sys.stderr)
            return 1, None
        except OSError as error:
            print(f"Search failed: {error}.", file=sys.stderr)
            return 1, None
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
        finally:  # Closed before the next attempt deletes the file.
            for open_conn in (record, conn):
                if open_conn:
                    open_conn.close()
        fresh = True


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
            "JOIN seen ON seen.seq = t.rowid ORDER BY t.score / (1 + max(0.0, ? - seen.at) / 86400.0 / ?)",
            (match, now, RECENCY_DAYS))
        for (seq,) in ranked:
            row = next(_read(record, "SELECT at, source, text, answer, draft FROM requests WHERE seq = ?", (seq,)), None)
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
        rows = [(body, "") for _, _, body in notes] + [(text, answer or "") for _, _, text, answer, _ in turns]
        mem.executemany("INSERT INTO t (rowid, a, b) VALUES (?, ?, ?)", [(n, *row) for n, row in enumerate(rows)])
        marks = {n: found for n, *found in mem.execute(
            "SELECT rowid, highlight(t, 0, '«', '»'), snippet(t, 0, '«', '»', '…', ?), snippet(t, 0, '«', '»', '…', ?), "
            "snippet(t, 1, '«', '»', '…', ?) FROM t WHERE t MATCH ?", (REQUEST_TOKENS, ANSWER_TOKENS, ANSWER_TOKENS, match))}
    finally:
        mem.close()

    def flat(text):
        return " ".join(text.split())
    out = []
    for n, (a, b) in enumerate(rows):
        cut = a[:NOTE_WHOLE] + " …" if len(a) > NOTE_WHOLE else a
        whole, request, note, answer = marks.get(n, (a, cut, cut, b))  # Plain, if a row ever fails to match.
        if n < len(notes):  # A long paragraph shows the words around its match.
            out.append(flat(whole if len(a) <= NOTE_WHOLE else note))
        else:
            out.append((flat(whole if len(a) <= REQUEST_WHOLE else request), flat(answer) if b.strip() else ""))
    return out[:len(notes)], out[len(notes):]


def _plural(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def _shown(path):
    home = str(Path.home()) + os.sep
    return "~/" + path[len(home):] if path.startswith(home) else path


def search(query):
    """Print the notes and turns that match query, log the search, and return the exit code."""
    # NFC first, so a letter and its combining accent are one word. The tokenizer splits words at "_", so this does.
    words = re.findall(r"[^\W_]+", unicodedata.normalize("NFC", query))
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
        ms = (time.perf_counter() - start) * 1000
        return any_word, notes, turns, ms, _marked(notes, turns, match) if notes or turns else ((), ())
    code, found = _indexed(work)
    if code:
        return code
    any_word, notes, turns, ms, (note_words, turn_words) = found
    _log({"at": time.time(), "query": shown, "match": "none" if not (notes or turns) else "any" if any_word else "all",
          "turns": len(turns), "notes": len(notes), "ms": round(ms, 1), "note_files": [path for path, _, _ in notes]})
    if not (notes or turns):
        print(f'No turn or note matches "{shown}", with all the words or with any of them.')
        return 0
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
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
    try:
        with os.fdopen(desk.open_file(log_path(), flags, 0o600), "a", encoding="utf-8") as out:
            desk.fchmod(out.fileno(), 0o600)
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as error:
        print(f"Could not write the search log: {error.strerror}.", file=sys.stderr)


def rebuild():
    code, counts = _indexed(lambda conn, record, now: [conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                                                       for table in ("seen", "notes")], fresh=True)
    if not code:
        print(f"Rebuilt the search index: {_plural(counts[0], 'turn')} and {_plural(counts[1], 'note paragraph')}.")
    return code


def main(argv):
    if argv[:1] == ["search"] or argv == ["rebuild"]:
        if memory_off():  # Nothing is built or logged.
            print(MEMORY_OFF)
            return 0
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

    modes = (True, False) if CONTENTLESS else (False,)  # Each kind of turns table this SQLite can run.
    for contentless in modes:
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
                                            "Tea at four, on a naïve plan.\n")
        (notes / "MEMORY.md").write_text("- Postgres is in the index already.\n")
        (notes / ".hidden.md").write_text("Postgres in a dot file.\n")
        (notes / "sub").mkdir()
        (notes / "sub/deep.md").write_text("Postgres in a subfolder.\n")
        (notes / "long.md").write_text("Pelican " + "word " * 200 + "albatross at the end.\n")
        (base / f"outside-{contentless}.md").write_text("A quokka lives outside the notes folder.\n")
        (notes / "linked.md").symlink_to(base / f"outside-{contentless}.md")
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
        # A long note shows the words around its match, even past its first 600 characters.
        out = found("albatross")
        assert "«Pelican» word word" in found("pelican") and "word «albatross» at the end." in out, out
        # A letter with a combining accent is one word, as the tokenizer reads it. A linked note is not read.
        assert "on a «naïve» plan." in found("nai\u0308ve")
        assert found("quokka").startswith("No turn or note matches")
        # A note that vanishes during the scan leaves the others in the index.
        real_scandir = os.scandir

        class Vanished:
            def __init__(self, entry):
                self.entry, self.name, self.path = entry, entry.name, entry.path

            def is_file(self, follow_symlinks=True):
                return self.entry.is_file(follow_symlinks=follow_symlinks)

            def stat(self, follow_symlinks=True):
                if self.name == "a-gone.md":
                    raise FileNotFoundError(self.path)
                return self.entry.stat(follow_symlinks=follow_symlinks)

        @contextlib.contextmanager
        def vanishing(path):
            with real_scandir(path) as entries:
                yield [Vanished(entry) for entry in sorted(entries, key=lambda entry: entry.name)]
        (notes / "a-gone.md").write_text("Gone.\n")
        os.scandir = vanishing
        try:
            assert "«Pelican»" in found("pelican") and "«Tea»" in found("tea")
        finally:
            os.scandir = real_scandir
        (notes / "a-gone.md").unlink()
        # A folder that can be listed but not entered keeps the notes the index knows.
        notes.chmod(0o400)
        try:
            assert "«Pelican»" in found("pelican")
        finally:
            notes.chmod(0o700)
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
        record.accept("private", "s1", "realtime_audit", "Secret persimmon")
        record.answer(["private"], "NOTE: Apricots.")
        assert found("persimmon").startswith("No turn") and found("apricots").startswith("No turn")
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
        for words in ((), ("*", "--", "!"), ("___",)):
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
        assert settled() == 5, settled()  # The private row advances the cursor without entering the index.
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
        assert settled() == 5 and found("walrus").startswith("No turn or note matches") and settled() == 0
        assert "«fresh»" in found("fresh")
        record.conn.close()

    # An index built for the other kind of turns table is built again.
    if len(modes) == 2:
        CONTENTLESS = True
        assert "«fresh»" in found("fresh")
        conn = sqlite3.connect(index_path())
        assert conn.execute("SELECT value FROM meta WHERE key = 'version'").fetchone()[0] == f"{VERSION} contentless"
        conn.close()

    # A journal that is not a database fails the search in one line, and leaves the index as it was.
    index = index_path().read_bytes()
    db.rename(db.with_name("kept.db"))
    db.write_bytes(b"not a journal " * 300)
    code, out, err = run("search", "fresh")
    db.with_name("kept.db").replace(db)
    assert (code, out, err) == (1, "", "Search failed: the journal could not be read (DatabaseError).\n"), err
    assert index_path().read_bytes() == index
    # A search.db that is a link fails in one line, and nothing follows the link.
    _delete_index()
    target = base / "elsewhere.db"
    index_path().symlink_to(target)
    code, out, err = run("search", "fresh")
    assert code == 1 and not out and err.startswith("Search failed: ") and err.count("\n") == 1, err
    assert not target.exists()
    index_path().unlink()

    # A journal replaced before any row settled still builds the index again.
    os.environ["XDG_STATE_HOME"] = str(base / "replaced-state")
    record = journal.Journal().open()
    record.accept("r1", "s3", "typed", "An ocelot passed.", at=time.time())
    record.accept("r2", "s3", "typed", "A lynx passed.", at=time.time())
    assert "«lynx»" in found("lynx")
    record.conn.close()
    for suffix in ("", "-wal", "-shm"):
        Path(str(journal.MAILBOX) + suffix).unlink(missing_ok=True)
    record = journal.Journal().open()
    record.accept("r3", "s4", "typed", "A heron passed.", at=time.time())
    record.conn.close()
    assert "«heron»" in found("heron")
    conn = sqlite3.connect(index_path())
    assert conn.execute("SELECT count(*) FROM seen").fetchone()[0] == 1
    conn.close()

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
    assert len(logged()) == count and "«heron»" in found("heron")

    # Without FTS5, one plain line, exit 1, and nothing logged. Here a tokenizer that does not exist stands in for it.
    TOKENIZE, count = "no-such-tokenizer", len(logged())
    _delete_index()
    code, out, err = run("search", "secret words")
    TOKENIZE = "porter unicode61 remove_diacritics 2"
    assert (code, out) == (1, "") and "Search needs SQLite 3.27 or newer with FTS5" in err and "secret" not in err, err
    assert len(logged()) == count

    # Shared mode: the notes come from the folder memory-dir prints, exit 3 leaves the journal only, and a failing
    # memory-dir keeps the notes the index knows.
    shared = base / "shared-notes"
    shared.mkdir()
    (shared / "people.md").write_text("Ada runs the observatory.\n")
    agents = Path.home() / ".agents"
    (agents / "hooks").mkdir(parents=True)
    (agents / "hooks/memory-context.sh").write_text("")
    (agents / "bin").mkdir()
    memory_dir = agents / "bin/memory-dir"
    for code in (0, 1, 3):
        memory_dir.write_text(f'#!/bin/sh\n[ "$1 $2" = "--start {Path.home() / "Work"}" ] || exit 9\n'
                              f'echo {shared}\nexit {code}\n')
        memory_dir.chmod(0o700)
        out = found("observatory")
        assert ("«observatory»" in out) == (code != 3), (code, out)
    shutil.rmtree(agents)

    # With the memory setting off, a search or a rebuild prints one line, and nothing is built or logged.
    config = desk.config_dir() / "rook/settings.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps({"memory": "Off"}))
    index, rows = index_path().read_bytes(), log_path().read_bytes()  # A rebuild leaves an existing index as it was.
    assert run("rebuild") == (0, MEMORY_OFF + "\n", "") and index_path().read_bytes() == index
    assert log_path().read_bytes() == rows
    _delete_index()
    log_path().unlink(missing_ok=True)
    for argv in (("search", "heron"), ("rebuild",)):
        assert run(*argv) == (0, MEMORY_OFF + "\n", ""), argv
    assert not index_path().exists() and not log_path().exists()
    config.write_text(json.dumps({"memory": "on"}))
    assert "«heron»" in found("heron")
    # memory_off() agrees with settings.memory_in_force() on every kind of file. settings costs only the check.
    import settings
    for text in (None, '{"memory":"off"}', '{"memory":" Off "}', '{"memory":"on"}', '{"memory":"maybe"}',
                 '{"memory":false}', '{"previous":{"memory":"off"}}', "[]", "{"):
        if text is None:
            config.unlink(missing_ok=True)
        else:
            config.write_text(text, encoding="utf-8")
        assert memory_off() == (settings.memory_in_force(settings.read_settings()[0])[0] == "off"), text
    config.unlink()

    # The command line: no words is exit 2.
    import subprocess
    done = subprocess.run([sys.executable, __file__, "search"], capture_output=True, text=True)
    assert (done.returncode, done.stdout, done.stderr) == (2, "", NO_WORDS + "\n"), done
    print(f"Recall: all checks passed, with the {' and the '.join('contentless' if m else 'stored' for m in modes)} "
          f"turns table (SQLite {sqlite3.sqlite_version}).")


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        desk.refuse_real_state()
        check()
    else:
        sys.exit(main(sys.argv[1:]))
