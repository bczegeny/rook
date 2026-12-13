"""The Panel reads local snapshots. Only the companion delivers the inbox."""
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit


def _text(value):
    return value.encode("utf-8", "replace").decode().strip() if isinstance(value, str) else ""


def _json(raw):
    try:
        return json.loads(raw)
    except (ValueError, TypeError, RecursionError):
        return None


def environments(path):
    """Only configured T3 environment identifiers belong in thread links."""
    try:
        machines = _json(path.read_bytes())
    except OSError:
        return {}
    if not isinstance(machines, dict):
        return {}
    return {name: env for name, entry in machines.items()
            if isinstance(entry, dict) and re.fullmatch(r"[a-zA-Z0-9_-]+", env := _text(entry.get("environmentId")))}


def _entries(path, key=None):
    try:
        data = _json(path.read_bytes())
    except OSError:
        return []
    if key:
        data = data.get(key) if isinstance(data, dict) else None
    return [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []


def _mail(path):
    items, inbox = [], []
    failed = False
    try:
        path.lstat()
    except FileNotFoundError:
        return items, inbox, False
    except OSError:
        return items, inbox, True
    try:
        with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=0)) as db:
            db.row_factory = sqlite3.Row
            # The journal creates waits and inbox_items independently of the mailbox.
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            for table, rows, query in (
                ("waits", items, "SELECT summary, CASE WHEN tool = 'AskUserQuestion' THEN 'question' ELSE 'permission' END AS kind "
                        "FROM waits WHERE client = 'desktop' AND kind = 'card' AND cleared IS NULL ORDER BY id"),
                ("items", items, "SELECT * FROM items WHERE state IN ('open', 'snoozed') ORDER BY updated DESC"),
                ("inbox_items", inbox, "SELECT event, text FROM inbox_items WHERE client = 'desktop' AND delivered IS NULL "
                        "AND event IN ('show', 'inbox') ORDER BY id DESC"),
            ):
                if table != "items" and table not in tables:
                    continue
                try:
                    rows.extend(map(dict, db.execute(query)))
                except sqlite3.Error:
                    failed = True
    except (OSError, ValueError, sqlite3.Error):
        failed = True
    items.sort(key=lambda item: item.get("kind") not in ("decision", "question"))
    return items, inbox, failed


_URL = re.compile(r"""https?://[^\s<>"'`\\\x00-\x1f]+""", re.I)
_PREVIEW = re.compile(r"\b(?:preview|demo)(?:\s+(?:link|url|at|is|here))?[\s:*\]()<>-]*$", re.I)
_VIDEO = (".mp4", ".webm", ".mov", ".mkv")
_MEDIA = _VIDEO + (".png", ".jpg", ".jpeg", ".gif", ".webp")


def _link(value):
    url = _text(value)
    if _URL.fullmatch(url):
        try:
            parts = urlsplit(url)
            if parts.hostname and parts.username is None and parts.port != 0:
                return url
        except ValueError:
            pass
    return ""


def _urls(text):
    for match in _URL.finditer(text):
        url = match[0].rstrip(".,;:!?]")
        while url.endswith(")") and url.count(")") > url.count("("):
            url = url[:-1]
        if _link(url):
            yield url, bool(_PREVIEW.search(text, 0, match.start()))


def _preview(url, labelled=False):
    parts = urlsplit(url)
    host = parts.hostname
    if host in ("github.com", "www.github.com") or "/pull/" in parts.path:
        return False
    return (labelled or host.startswith(("preview.", "demo."))
            or host.endswith((".pages.dev", ".vercel.app", ".netlify.app"))
            or parts.path.lstrip("/").partition("/")[0] in ("preview", "demo")
            or parts.port and (host in ("localhost", "127.0.0.1", "::1") or host.endswith(".ts.net")))


def _history(path):
    # Rook rotates this log. Skip unrelated turns before decoding their JSON.
    try:
        with path.open("rb") as log:
            for line in log:
                if b"media_shown" in line or b"http" in line and (b"request" in line or b"response" in line):
                    row = _json(line)
                    if isinstance(row, dict):
                        yield row
    except OSError:
        pass


def read(state: Path) -> dict:
    """Return open and snoozed requests, available media and previews, and the eight most recent work entries."""
    state = Path(state)
    needs, later, recent, media, previews = [], [], [], {}, {}

    def show(item, source):
        if not isinstance(item, dict):
            return
        path = Path(_text(item.get("path")))
        if not path.is_absolute() or path in media:
            return
        kind = item.get("kind")
        suffix = path.suffix.lower()
        if kind not in ("image", "animation", "video") and suffix not in _MEDIA:
            return
        try:
            if not path.is_file():
                return
        except (OSError, ValueError):
            return
        video = kind == "video" or not kind and suffix in _VIDEO
        media[path] = dict(title=_text(item.get("title")) or path.name, kind="Video" if video else "Image",
                           path=str(path), link="", source=source)

    def preview(url, title, source, labelled=False):
        if url not in previews and _preview(url, labelled):
            previews[url] = dict(title=title or urlsplit(url).netloc, kind="Preview", path="", link=url, source=source)

    items, inbox, mail_error = _mail(state / "mailbox.db")
    for entry in inbox + _entries(state / "inbox.json"):
        if entry.get("event") == "show":
            show(_json(entry.get("text")), "Queued")
        elif entry.get("event") == "inbox":
            for url, labelled in _urls(_text(entry.get("text"))):
                preview(url, "", "Report", labelled)

    for item in items:
        title, detail = _text(item.get("summary")), _text(item.get("detail"))
        source = _text(item.get("project")) or _text(item.get("kind"))
        if item.get("kind") == "review" and _text(item.get("run")).startswith("show-"):
            # A video hold can leave only the review. A focus hold also keeps the inbox row.
            path = Path(detail.rpartition("\nFile: ")[2])
            show({"path": str(path), "title": title}, "Held")
            if path in media:
                media[path]["source"] = "Held"
                if item.get("state") != "snoozed":
                    continue
        urls = set()
        for url, labelled in _urls(f"{title}\n{detail}"):
            urls.add(url)
            preview(url, title, source, labelled)
        link = _link(item.get("pr")) or (next(iter(urls)) if len(urls) == 1 else "")
        request = _json(item.get("request"))
        request_id = _text(request.get("id")) if isinstance(request, dict) else ""
        ids = " · ".join(filter(None, (_text(item.get("id")), request_id)))
        rows = later if item.get("state") == "snoozed" else needs
        until = item.get("snoozed_until")
        rows.append(dict(id=_text(item.get("id")), title=title, detail="\n\n".join(filter(None, (title, detail, ids))),
                         source=source, link=link, kind=_text(item.get("kind")),
                         until=until if isinstance(until, (int, float)) else None))

    work = [e for e in _entries(state / "work.json", "entries") if e.get("state") != "dropped"]
    work.sort(key=lambda e: e.get("changed") if isinstance(e.get("changed"), (int, float)) else 0, reverse=True)
    for entry in work[:8]:
        title = (_text(entry.get("title")) or _text(entry.get("name")) or _text(entry.get("wish"))
                 or f"Work {entry.get('id')}")
        source = _text(entry.get("state"))
        links = entry.get("links")
        links = list(filter(None, map(_link, links))) if isinstance(links, list) else []
        for url in links:
            preview(url, title, source)
        for key in ("news", "try"):
            report = _text(entry.get(key))
            for url, labelled in _urls(report):
                preview(url, title, source, labelled or key == "try" and url == report)
        link = next((url for url in links if "/pull/" in url), links[0] if links else "")
        recent.append(dict(title=title, source=source, link=link))

    for row in reversed(list(_history(state / "turns.jsonl"))):
        if row.get("event") == "media_shown":
            show(row, "Shown")
        elif row.get("event") == "response" or (row.get("event") == "request"
                                                and row.get("source") in ("watch", "inbox", "batch", "back")):
            for url, labelled in _urls(_text(row.get("text"))):
                if labelled or row.get("event") == "request":
                    preview(url, "", "Report", labelled)
    watched = {}
    for item in _entries(state / "watching.json"):
        machine, thread = _text(item.get("machine")), _text(item.get("thread"))
        if thread:
            watched[f"{machine}/{thread}"] = dict(title=_text(item.get("title")) or thread,
                                                  source="asking" if item.get("asked") else "watching", link="")
    return dict(needs=needs, later=later, mail_error=mail_error, assets=[*media.values(), *previews.values()],
                recent=recent, watched=watched)
