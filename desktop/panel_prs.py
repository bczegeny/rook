"""Read linked pull requests and poll GitHub for the desktop Panel."""
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

_NAME = r"[A-Za-z0-9._-]+"
_PR_URL = re.compile(
    rf"(?i:https://github\.com)/({_NAME})/({_NAME})/pull/([0-9]+)(?:/(?:files|commits))?/?(?:[?#][^\s]*)?"
)
_PR_REF = re.compile(rf"({_NAME})/({_NAME})#([0-9]+)")
_REPO = re.compile(rf"({_NAME})/({_NAME})")
_PR_STATES = {"open", "draft", "merged", "closed"}
_CHECK_STATES = {"passing", "running", "failing", "none"}
_REVIEW = {"APPROVED": "approved", "CHANGES_REQUESTED": "changes", "REVIEW_REQUIRED": "review"}
_MERGED_HOURS = 48.0
_MERGE_FLASH_SECONDS = 600
_REFRESH_SECONDS = 5
_OFFLINE_SECONDS = 600
_ERROR_DELAYS = (45, 90, 180, 300)
_LINK_BATCH = 8

_PR_FIELDS = "number title url state mergedAt updatedAt repository { name nameWithOwner }"
_OPEN_FIELDS = _PR_FIELDS + """
    isDraft reviewDecision
    commits(last: 1) { nodes { commit { statusCheckRollup {
        state contexts(first: 30) {
            totalCount nodes {
                __typename
                ... on CheckRun { status conclusion }
                ... on StatusContext { state }
            }
        }
    } } } }
"""


def _ref(owner, repo, number):
    if not all(isinstance(name, str) and re.fullmatch(_NAME, name) and name not in (".", "..")
               for name in (owner, repo)):
        return None
    if isinstance(number, str) and re.fullmatch(r"[0-9]+", number):
        try:
            number = int(number.lstrip("0") or "0")
        except ValueError:
            return None
    if type(number) is int and number > 0:
        return owner, repo, number
    return None


def parse_pr_url(url) -> tuple[str, str, int] | None:
    """Return the owner, repository and number from a GitHub PR URL."""
    match = _PR_URL.fullmatch(url) if isinstance(url, str) else None
    return _ref(*match.groups()) if match else None


def _key(ref):
    owner, repo, number = ref
    return f"{owner.casefold()}/{repo.casefold()}#{number}"


def _object(value):
    return value if isinstance(value, dict) else {}


def _array(value):
    return value if isinstance(value, list) else []


def _json_object(raw):
    try:
        return _object(json.loads(raw))
    except (TypeError, ValueError, RecursionError):
        return {}


def _text(value):
    return value.encode("utf-8", "replace").decode().strip() if isinstance(value, str) else ""


def _timestamp(value):
    try:
        if isinstance(value, str):
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if isinstance(value, datetime):
            return value.replace(tzinfo=value.tzinfo or timezone.utc).timestamp()
        if type(value) in (int, float) and math.isfinite(value):
            return float(value)
    except (ValueError, OverflowError, OSError):
        pass
    return None


def _iso_time(value):
    stamp = _timestamp(value)
    if stamp is not None:
        try:
            return datetime.fromtimestamp(stamp, timezone.utc).isoformat().replace("+00:00", "Z")
        except (ValueError, OverflowError, OSError):
            pass
    return ""


def _pr(ref, title=None, url=None, **fields):
    owner, repo, number = ref
    return {
        "key": _key(ref), "repo": f"{owner}/{repo}", "short_repo": repo, "number": number,
        "title": _text(title) or f"{repo} #{number}",
        "url": url or f"https://github.com/{owner}/{repo}/pull/{number}",
        "state": "open", "checks": "none", "checks_note": "", "review": "",
        "updated_at": "", "merged_at": None, "just_merged": False, **fields,
    }


def _read_rows(path, query):
    try:
        if path.is_file():
            with closing(sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True, timeout=0.2)) as db:
                db.text_factory = lambda raw: raw.decode("utf-8", "replace")
                return db.execute(query).fetchall()
    except (OSError, ValueError, sqlite3.Error):
        pass
    return ()


def collect_local_prs(state_dir, t3_db=None) -> list[dict]:
    """Read PRs linked in local work, the mailbox and T3, newest first."""
    state_dir = Path(state_dir)
    if t3_db is None:
        t3_home = os.environ.get("T3CODE_HOME")
        t3_db = (Path(t3_home) if t3_home else Path.home() / ".t3") / "userdata/statev2.sqlite"
    found = {}

    def add(ref, when, title=None, url=None, **fields):
        if ref is None:
            return
        stamp = _timestamp(when)
        freshness = -math.inf if stamp is None else stamp
        key = _key(ref)
        if key not in found or freshness > found[key][0]:
            found[key] = freshness, _pr(ref, title, url, owner=ref[0], updated_at=_iso_time(when), **fields)

    try:
        work = _json_object((state_dir / "work.json").read_bytes())
    except OSError:
        work = {}
    for entry in map(_object, _array(work.get("entries"))):
        if entry.get("state") != "dropped":
            for url in _array(entry.get("links")):
                add(parse_pr_url(url), entry.get("changed") or entry.get("made"),
                    entry.get("title") or entry.get("name") or entry.get("wish"), url)

    # The mailbox state belongs to its inbox item, and its PR is usually stored as owner/repo#number.
    for summary, project, pr, _state, updated in _read_rows(
            state_dir / "mailbox.db",
            "SELECT summary, project, pr, state, updated FROM items "
            "WHERE pr IS NOT NULL AND pr != '' ORDER BY updated DESC LIMIT 30"):
        ref = parse_pr_url(pr)
        match = _PR_REF.fullmatch(pr) if isinstance(pr, str) else None
        add(ref or (_ref(*match.groups()) if match else None), updated, summary or project, pr if ref else None)

    for repo, number, url, linked, raw in _read_rows(
            Path(t3_db),
            "SELECT repository, number, url, linked_at, snapshot_json FROM projection_thread_pull_requests"):
        ref = parse_pr_url(url)
        match = _REPO.fullmatch(repo) if isinstance(repo, str) else None
        snapshot = _json_object(raw)
        state = _text(snapshot.get("state")).lower()
        if state == "open" and snapshot.get("isDraft") is True:
            state = "draft"
        checks = snapshot.get("checks")
        if isinstance(checks, dict):
            checks, note = summarize_checks(checks)
        else:
            checks = _text(checks).lower()
            note = _text(snapshot.get("checks_note"))
        merged = snapshot.get("merged_at") or snapshot.get("mergedAt")
        updated = snapshot.get("updated_at") or snapshot.get("updatedAt")
        when = updated if _timestamp(updated) is not None else linked
        add(ref or (_ref(*match.groups(), number) if match else None), when, snapshot.get("title"),
            url if ref else None, state=state if state in _PR_STATES else "open",
            checks=checks if checks in _CHECK_STATES else "none", checks_note=note,
            merged_at=_iso_time(merged) or None)

    return [pr for _, pr in sorted(found.values(), key=lambda item: item[0], reverse=True)]


_CONTEXT_STATE = {
    "SUCCESS": "passing", "PENDING": "running", "EXPECTED": "running", "FAILURE": "failing", "ERROR": "failing",
}
_RUNNING = {"QUEUED", "IN_PROGRESS", "WAITING", "PENDING", "REQUESTED"}
_PASSING = {"SUCCESS", "NEUTRAL", "SKIPPED"}
_FAILING = {"FAILURE", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE", "CANCELLED", "STALE"}


def summarize_checks(rollup) -> tuple[str, str]:
    """Return the check state and a short count when GitHub provides one."""
    rollup = _object(rollup)
    contexts = _object(rollup.get("contexts"))
    nodes = _array(contexts.get("nodes"))
    aggregate = _CONTEXT_STATE.get(_text(rollup.get("state")).upper(), "none")
    if not nodes:
        return aggregate, "running" if aggregate == "running" else ""
    total = contexts.get("totalCount")
    total = max(total, len(nodes)) if type(total) is int else len(nodes)
    passed = failed = running = 0
    for node in map(_object, nodes):
        if node.get("__typename") == "CheckRun":
            status = _text(node.get("status")).upper()
            conclusion = _text(node.get("conclusion")).upper()
            if status in _RUNNING:
                running += 1
            elif conclusion in _PASSING:
                passed += 1
            elif conclusion in _FAILING:
                failed += 1
        elif node.get("__typename") == "StatusContext":
            state = _CONTEXT_STATE.get(_text(node.get("state")).upper())
            passed += state == "passing"
            failed += state == "failing"
            running += state == "running"
    if failed or aggregate == "failing":
        return "failing", f"{failed}/{total} failed" if failed else ""
    if running or aggregate == "running":
        return "running", f"{passed}/{total}" if passed else "running"
    if passed == total:
        return "passing", f"{total}/{total}"
    return aggregate, ""


def find_gh() -> str | None:
    """Find the GitHub CLI on PATH."""
    return shutil.which("gh")


def _github_query(extra_refs, cursor=None):
    after = ", after: $cursor" if cursor else ""
    fields = [
        'open: search(query: "is:pr is:open author:@me sort:updated-desc", type: ISSUE, '
        f"first: 50{after}) {{ issueCount pageInfo {{ hasNextPage endCursor }} "
        f"nodes {{ ... on PullRequest {{ {_OPEN_FIELDS} }} }} }}",
    ]
    if not cursor:
        fields.append('merged: search(query: "is:pr is:merged author:@me sort:updated-desc", type: ISSUE, first: 8) '
                      f"{{ nodes {{ ... on PullRequest {{ {_PR_FIELDS} }} }} }}")
    declarations = ["$cursor: String!"] if cursor else []
    variables = {"cursor": cursor} if cursor else {}
    seen = set()
    for candidate in extra_refs:
        if not isinstance(candidate, (tuple, list)) or len(candidate) != 3:
            continue
        ref = _ref(*candidate)
        # GitHub's GraphQL Int is signed and 32-bit.
        if ref is None or ref[2] >= 2**31 or _key(ref) in seen:
            continue
        i = len(seen)
        seen.add(_key(ref))
        declarations.extend((f"$owner_{i}: String!", f"$repo_{i}: String!", f"$number_{i}: Int!"))
        variables.update({f"owner_{i}": ref[0], f"repo_{i}": ref[1], f"number_{i}": ref[2]})
        fields.append(f"extra_{i}: repository(owner: $owner_{i}, name: $repo_{i}) "
                      f"{{ pullRequest(number: $number_{i}) {{ {_OPEN_FIELDS} }} }}")
        if len(seen) == _LINK_BATCH:
            break
    args = "(" + ", ".join(declarations) + ")" if declarations else ""
    return json.dumps({"query": "query PanelPRs" + args + " {\n" + "\n".join(fields) + "\n}",
                       "variables": variables}), len(seen)


def _github_pr(node):
    repo = _object(node.get("repository"))
    name = _text(repo.get("nameWithOwner"))
    match = _REPO.fullmatch(name)
    ref = _ref(*match.groups(), node.get("number")) if match else None
    state = _text(node.get("state")).lower()
    if ref is None or state not in _PR_STATES:
        return None
    if state == "open" and node.get("isDraft") is True:
        state = "draft"
    commits = _array(_object(node.get("commits")).get("nodes"))
    commit = _object(_object(commits[-1]).get("commit")) if commits else {}
    checks, note = summarize_checks(commit.get("statusCheckRollup"))
    url = node.get("url")
    url_ref = parse_pr_url(url)
    return _pr(ref, node.get("title"), url if url_ref and _key(url_ref) == _key(ref) else None,
               state=state, short_repo=_text(repo.get("name")) or ref[1],
               checks=checks, checks_note=note, review=_REVIEW.get(_text(node.get("reviewDecision")), ""),
               updated_at=_iso_time(node.get("updatedAt")), merged_at=_iso_time(node.get("mergedAt")) or None)


def _visible_prs(prs, merged_hours, now):
    def order(pr):
        if pr["state"] in ("open", "draft"):
            tier = {"failing": 0, "running": 1}.get(pr["checks"], 2 if pr["review"] == "approved" else 3)
        else:
            tier = 4 if pr["state"] == "merged" else 5
        stamp = _timestamp(pr["merged_at"] if tier == 4 else pr["updated_at"])
        return tier, math.inf if stamp is None else -stamp

    cutoff = now - merged_hours * 3600
    visible = []
    for pr in prs:
        if pr["state"] == "merged" and not pr["just_merged"]:
            merged = _timestamp(pr["merged_at"])
            if merged_hours != math.inf and (merged is None or merged < cutoff):
                continue
        visible.append(pr)
    return sorted(visible, key=order)


def fetch_github_prs(extra_refs=(), gh_bin=None, timeout=12.0, merged_hours=_MERGED_HOURS,
                     now=None) -> tuple[list[dict] | None, str]:
    """Page through authored PRs. Only the first page includes merges and linked PRs."""
    gh_bin = find_gh() if gh_bin is None else gh_bin
    if not gh_bin:
        return None, "missing_gh"
    command = [gh_bin, "api", "graphql", "--input", "-", "-X", "POST", "--hostname", "github.com",
               "-H", "Content-Type: application/json", "-H", "User-Agent: OpenAI File Downloader, XaiImageApiFetch/1.0"]
    deadline = time.monotonic() + timeout
    cursor = None
    cursors = set()
    prs = {}
    authored = set()
    status = "ok"
    while True:
        payload, linked = _github_query(() if cursor else extra_refs, cursor)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None, "error"
        try:
            result = subprocess.run(command, input=payload, capture_output=True, text=True, timeout=remaining)
        except FileNotFoundError:
            return None, "missing_gh"
        except (OSError, UnicodeError, subprocess.SubprocessError):
            return None, "error"

        response = _json_object(result.stdout)
        data = _object(response.get("data"))
        errors = response.get("errors")
        if result.returncode or errors:
            stderr = (result.stderr or "").lower()
            if "gh auth login" in stderr or "not logged into" in stderr or re.search(r"\b401\b", stderr):
                return None, "unauthenticated"
            # An inaccessible link must not suppress the owner's other PRs.
            paths = [_array(_object(error).get("path")) for error in _array(errors)]
            if not paths or any(not path or not _text(path[0]).startswith("extra_") for path in paths):
                return None, "error"
            for path in paths:
                data.pop(path[0], None)
            status = "partial"

        opened = _object(data.get("open"))
        for search in (opened,) if cursor else (opened, _object(data.get("merged"))):
            if not isinstance(search.get("nodes"), list):
                return None, "error"
            for node in search["nodes"]:
                pr = _github_pr(_object(node))
                if not pr:
                    return None, "error"
                prs[pr["key"]] = pr
                if search is opened:
                    authored.add(pr["key"])
        for i in range(linked):
            node = _object(data.get(f"extra_{i}")).get("pullRequest")
            if pr := _github_pr(_object(node)):
                prs[pr["key"]] = pr
            else:
                status = "partial"
        page = _object(opened.get("pageInfo"))
        if type(page.get("hasNextPage")) is not bool:
            return None, "error"
        if not page["hasNextPage"]:
            if opened.get("issueCount", len(authored)) != len(authored):
                return None, "error"
            break
        cursor = _text(page.get("endCursor"))
        if not cursor or cursor in cursors:
            return None, "error"
        cursors.add(cursor)
    now = _timestamp(now)
    return _visible_prs(prs.values(), merged_hours, time.time() if now is None else now), status


class PullRequestPoller:
    """Keep a PR snapshot for the Panel. Callbacks run on the worker thread.

    The worker calls fetch_fn(refs) and local_fn(state_dir, t3_db).
    """

    def __init__(self, state_dir, t3_db=None, on_update=None, fetch_fn=None, local_fn=None,
                 active_interval=45.0, idle_interval=90.0):
        self._state_dir = state_dir
        self._t3_db = t3_db
        self._on_update = on_update
        self._fetch = fetch_fn if fetch_fn is not None else self._fetch_for_panel
        self._local = local_fn if local_fn is not None else collect_local_prs
        self._active_interval = active_interval
        self._idle_interval = idle_interval
        self._condition = threading.Condition()
        self._thread = None
        self._stopping = False
        self._refresh = False
        self._last_fetch = -math.inf
        self._snapshot = {"prs": [], "updated": None, "status": "idle"}
        self._last_good = {}
        self._link_order = {}
        self._seen_open = set()
        self._recent_merges = {}
        self._errors = 0

    @staticmethod
    def _fetch_for_panel(refs):
        # The poller decides which merges stay visible after checking for a live transition.
        return fetch_github_prs(refs, merged_hours=math.inf)

    def start(self):
        """Start the worker and request its first poll."""
        with self._condition:
            if self._thread is not None and not self._stopping:
                return
            self._stopping = False
            self._refresh = True
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="panel-prs", daemon=True)
                self._thread.start()
            self._condition.notify_all()

    def stop(self, wait=False):
        """Signal the worker to stop. By default, return while a fetch finishes."""
        with self._condition:
            thread = self._thread
            self._stopping = True
            self._condition.notify_all()
            if wait and thread is not threading.current_thread():
                self._condition.wait_for(lambda: self._thread is not thread or not self._stopping or thread is None)

    def refresh_now(self):
        """Request an early poll if the previous fetch started at least five seconds ago."""
        with self._condition:
            elapsed = time.monotonic() - self._last_fetch
            if self._thread is not None and not self._stopping and elapsed >= _REFRESH_SECONDS:
                self._refresh = True
                self._condition.notify_all()

    def snapshot(self) -> dict:
        """A stale row lacks confirmation from this poll. Updated tracks row or status changes."""
        with self._condition:
            return {**self._snapshot, "prs": [pr.copy() for pr in self._snapshot["prs"]]}

    def _run(self):
        delay = 0
        while True:
            with self._condition:
                self._condition.wait_for(lambda: self._stopping or self._refresh, timeout=delay)
                if self._stopping:
                    self._thread = None
                    self._condition.notify_all()
                    return
                self._refresh = False
            delay = self._poll()

    def _poll(self):
        local_error = False
        try:
            local = self._local(self._state_dir, self._t3_db)
        except Exception:
            local = []
            local_error = True
        prs = {pr["key"]: pr for pr in local}
        # Keep pending links ahead of new arrivals even if the local sort order changes.
        self._link_order = {key: ref for key, ref in self._link_order.items() if key in prs}
        for key, pr in prs.items():
            if self._last_good.get(key, {}).get("state") == "merged":
                self._link_order.pop(key, None)
            elif key not in self._link_order and (ref := parse_pr_url(pr["url"])) and ref[2] < 2**31:
                self._link_order[key] = ref
        batch = list(self._link_order)[:_LINK_BATCH]
        refs = [self._link_order[key] for key in batch]
        with self._condition:
            if self._stopping:
                return 0
            self._refresh = False
            self._last_fetch = time.monotonic()
        try:
            github, status = self._fetch(refs)
        except Exception:
            github, status = None, "error"

        now = time.time()
        tick = time.monotonic()
        fresh = set()
        if status in ("ok", "partial") and github is not None:
            for key in batch:
                self._link_order[key] = self._link_order.pop(key)
            if local_error:
                status = "partial"
            else:
                self._last_good = {key: pr for key, pr in self._last_good.items() if key in prs}
            self._errors = 0
            for pr in github:
                key = pr["key"]
                fresh.add(key)
                self._last_good[key] = pr
                if pr["state"] in ("open", "draft"):
                    self._seen_open.add(key)
                    self._recent_merges.pop(key, None)
                else:
                    if pr["state"] == "merged" and key in self._seen_open:
                        self._recent_merges[key] = tick + _MERGE_FLASH_SECONDS, pr
                    elif pr["state"] == "merged" and key in self._recent_merges:
                        self._recent_merges[key] = self._recent_merges[key][0], pr
                    else:
                        self._recent_merges.pop(key, None)
                    self._seen_open.discard(key)
            self._seen_open.intersection_update(self._last_good)
        elif status not in ("missing_gh", "unauthenticated"):
            status = "error"
        if status not in ("missing_gh", "unauthenticated"):
            prs.update(self._last_good)
        self._recent_merges = {key: record for key, record in self._recent_merges.items() if record[0] > tick}
        for key, (_, pr) in self._recent_merges.items():
            prs[key] = {**pr, "just_merged": True}
        visible = _visible_prs(prs.values(), _MERGED_HOURS, now)
        for i, pr in enumerate(visible):
            if pr["key"] not in fresh:
                visible[i] = {**pr, "stale": True}
                if status == "ok":
                    status = "partial"
        self._publish(visible, status)

        if status in ("missing_gh", "unauthenticated"):
            return _OFFLINE_SECONDS
        if status == "error":
            delay = _ERROR_DELAYS[self._errors]
            self._errors = min(self._errors + 1, len(_ERROR_DELAYS) - 1)
            return delay
        if any(pr["key"] in fresh and pr["state"] in ("open", "draft") and pr["checks"] == "running"
               for pr in visible):
            return self._active_interval
        return self._idle_interval

    def _publish(self, prs, status):
        with self._condition:
            if self._stopping or (prs == self._snapshot["prs"] and status == self._snapshot["status"]):
                return
            self._snapshot = {"prs": prs, "updated": time.time(), "status": status}
        if self._on_update is not None:
            try:
                self._on_update()
            except Exception:
                pass


def _check_local(folder):
    url = "https://github.com/owner/Project/pull/"
    for suffix in ("", "/", "/files", "/commits/?tab=ci#top", "?tab=ci#top"):
        assert parse_pr_url(url + "3" + suffix) == ("owner", "Project", 3)
    for bad in (None, url + "0", url + "-1", url + "１２", url + "1/other", url + "1\n",
                url.replace("https:", "http:") + "1", url.replace("owner", 'owner"') + "1",
                url.replace("owner", "%22") + "1", url.replace("github.com", "github.com.example.org") + "1",
                url.replace("github.com/", "github.com@elsewhere.example/") + "1",
                url.replace("Project", "..") + "1"):
        assert parse_pr_url(bad) is None, bad

    mailbox = folder / "mailbox.db"
    t3 = folder / "state%?#.sqlite"
    work = folder / "work.json"
    assert collect_local_prs(folder, t3) == []
    work.write_text(json.dumps({"entries": [
        None, {"links": "damaged"},
        {"links": [url + "1", url + "2/files"], "state": "running", "title": "The work", "changed": 1},
        {"links": [url + "6"], "state": "dropped", "changed": 10},
    ]}))
    with closing(sqlite3.connect(mailbox)) as db, db:
        db.execute("CREATE TABLE items (summary, project, pr, state, updated)")
        db.executemany("INSERT INTO items VALUES (?, ?, ?, ?, ?)", [
            ("The mailbox item", "Project", "OWNER/project#2", "done", 2),
            ("The mailbox link", "Project", url + "3", "open", 3),
        ])
    with closing(sqlite3.connect(t3)) as db, db:
        db.execute("CREATE TABLE projection_thread_pull_requests (repository, number, url, linked_at, snapshot_json)")
        db.executemany("INSERT INTO projection_thread_pull_requests VALUES (?, ?, ?, ?, ?)", [
            ("owner/Project", 3, url + "3", "1970-01-01T00:00:04Z",
             '{"title":"The T3 link","state":"DRAFT","checks":"running"}'),
            ("owner/Project", 4, None, 5, "{damaged"),
            ("owner/Project", 5, url + "5", 6, "[]"),
        ])
    prs = collect_local_prs(folder, t3)
    assert [pr["number"] for pr in prs] == [5, 4, 3, 2, 1], prs
    assert (prs[1]["owner"], prs[1]["repo"], prs[1]["url"]) == ("owner", "owner/Project", url + "4")
    assert (prs[2]["title"], prs[2]["state"], prs[2]["checks"]) == ("The T3 link", "draft", "running")
    assert (prs[3]["title"], prs[3]["state"], prs[4]["title"]) == ("The mailbox item", "open", "The work")

    with closing(sqlite3.connect(mailbox)) as writer:
        writer.execute("BEGIN EXCLUSIVE")
        assert [pr["title"] for pr in collect_local_prs(folder, t3)][-2:] == ["The work", "The work"]
    work.write_bytes(b"\xff")
    t3.write_bytes(b"damaged")
    assert [pr["number"] for pr in collect_local_prs(folder, t3)] == [3, 2]
    assert work.read_bytes() == b"\xff" and t3.read_bytes() == b"damaged"
    with closing(sqlite3.connect(folder / "empty.sqlite")):
        assert len(collect_local_prs(folder, folder / "empty.sqlite")) == 2


def _check_github():
    from unittest.mock import patch

    runs = [{"__typename": "CheckRun", "status": "COMPLETED", "conclusion": conclusion}
            for conclusion in ("SUCCESS", "NEUTRAL", "SKIPPED", "FAILURE", "CANCELLED")]
    pending = {"__typename": "CheckRun", "status": "IN_PROGRESS", "conclusion": None}
    status = {"__typename": "StatusContext", "state": "SUCCESS"}

    def checks(nodes, state="SUCCESS", total=None):
        return {"state": state, "contexts": {"totalCount": len(nodes) if total is None else total, "nodes": nodes}}

    assert summarize_checks(checks([*runs[:3], status])) == ("passing", "4/4")
    assert summarize_checks(checks([runs[0], status, pending, {**status, "state": "EXPECTED"}])) == ("running", "2/4")
    assert summarize_checks(checks([*runs[:4], pending])) == ("failing", "1/5 failed")
    assert summarize_checks(checks([runs[-1], {**status, "state": "ERROR"}])) == ("failing", "2/2 failed")
    assert summarize_checks(checks([status], "FAILURE", 31)) == ("failing", "")
    assert summarize_checks(checks([status], "PENDING", 31)) == ("running", "1/31")
    for state, expected in (("ERROR", ("failing", "")), ("EXPECTED", ("running", "running")),
                            ("SUCCESS", ("passing", ""))):
        assert summarize_checks(checks([], state)) == expected
    assert summarize_checks(None) == ("none", "")

    def node(number, **fields):
        return {"number": number, "title": f"PR {number}", "state": "OPEN", "updatedAt": "2026-12-09T12:00:00Z",
                "repository": {"name": "Project", "nameWithOwner": "owner/Project"}, **fields}

    def with_checks(rollup):
        return {"nodes": [{"commit": {"statusCheckRollup": rollup}}]}

    open_nodes = [node(1, reviewDecision="APPROVED"), node(2, isDraft=True, commits=with_checks(checks([pending])))]
    merged_nodes = [
        node(3, state="MERGED", mergedAt="2026-12-07T12:00:00Z"),
        node(4, state="MERGED", mergedAt="2026-12-07T11:59:59Z"),
    ]
    data = {"open": {"nodes": open_nodes, "pageInfo": {"hasNextPage": False}},
            "merged": {"nodes": merged_nodes}, "extra_0": None,
            "extra_1": {"pullRequest": node(5, commits=with_checks(checks([runs[3]])))},
            "extra_2": {"pullRequest": node(1, title="The linked PR", reviewDecision="APPROVED")},
            "extra_3": {"pullRequest": node(6, state="CLOSED")}}
    partial = json.dumps({"data": data, "errors": [{"type": "NOT_FOUND", "path": ["extra_0"]}]})
    with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 1, partial, "not found")) as run:
        refs = [('unsafe"', "Project", 1), ("owner", "../unsafe", 1), ("owner", "Project", 2**31),
                ("owner", "Project", 0), ("owner", "Project", True), ("owner", "Project", 1),
                ("OWNER", "project", 1), *(("owner", "Project", n) for n in range(2, 12))]
        prs, status = fetch_github_prs(refs, gh_bin="fake-gh", now="2026-12-09T12:00:00Z")
        assert status == "partial" and [pr["number"] for pr in prs] == [5, 2, 1, 3, 6], prs
        assert [(pr["state"], pr["checks"], pr["review"]) for pr in prs] == [
            ("open", "failing", ""), ("draft", "running", ""), ("open", "none", "approved"),
            ("merged", "none", ""), ("closed", "none", ""),
        ]
        assert prs[2]["title"] == "The linked PR" and prs[2]["key"] == "owner/project#1"
        run.assert_called_once()
        assert run.call_args.args[0][:5] == ["fake-gh", "api", "graphql", "--input", "-"]
        payload = json.loads(run.call_args.kwargs["input"])
        assert "extra_7:" in payload["query"] and "extra_8:" not in payload["query"]
        assert payload["variables"] == {
            field: value
            for i in range(8)
            for field, value in ((f"owner_{i}", "owner"), (f"repo_{i}", "Project"), (f"number_{i}", i + 1))
        }
    with patch.object(shutil, "which", return_value=None), patch.object(subprocess, "run") as run:
        assert fetch_github_prs() == (None, "missing_gh")
        run.assert_not_called()
    with patch.object(subprocess, "run", side_effect=FileNotFoundError):
        assert fetch_github_prs(gh_bin="fake-gh") == (None, "missing_gh")
    with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("fake-gh", 12)):
        assert fetch_github_prs(gh_bin="fake-gh") == (None, "error")
    for stderr in ("gh auth login", "Not logged into any hosts", "HTTP 401", "HTTP 500"):
        with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 1, "", stderr)):
            expected = "error" if stderr == "HTTP 500" else "unauthenticated"
            assert fetch_github_prs(gh_bin="fake-gh") == (None, expected)


def _check_poller(folder):
    from queue import Queue
    from types import SimpleNamespace
    from unittest.mock import Mock, patch

    wall = 1796817600
    tick = 100.0
    clock = SimpleNamespace(monotonic=lambda: tick, time=lambda: wall)
    ref = ("owner", "project", 1)
    open_pr = _pr(ref, "The GitHub title", checks="running")
    old_merge = {**open_pr, "state": "merged", "checks": "passing", "merged_at": "2026-12-01T12:00:00Z"}
    local = [_pr(ref, "The local title"), _pr(("owner", "project", 2))]
    unverified = [{**pr, "stale": True} for pr in local]
    t3 = folder / "t3.sqlite"
    collect = Mock(return_value=local)
    fetch = Mock(return_value=([open_pr], "ok"))
    update = Mock(side_effect=RuntimeError("The callback failed."))
    poller = PullRequestPoller(folder, t3, update, fetch, collect)
    done = Queue()
    poll = poller._poll

    def observed_poll():
        delay = poll()
        done.put(delay)
        return delay

    with patch.object(sys.modules[__name__], "time", clock), patch.object(poller, "_poll", observed_poll):
        assert poller.snapshot() == {"prs": [], "updated": None, "status": "idle"}
        poller.start()
        try:
            assert done.get(timeout=2) == 45
            collect.assert_called_once_with(folder, t3)
            fetch.assert_called_once_with([ref, ("owner", "project", 2)])
            first = poller.snapshot()
            assert first["prs"] == [open_pr, unverified[1]] and first["status"] == "partial"
            first["prs"][0]["title"] = "A changed copy"
            assert poller.snapshot()["prs"][0] == open_pr
            poller.start()
            tick += 4
            poller.refresh_now()
            with poller._condition:
                assert not poller._refresh and fetch.call_count == 1
            tick += 1
            poller.refresh_now()
            assert done.get(timeout=2) == 45 and update.call_count == 1
            assert poller.snapshot()["updated"] == first["updated"]

            fetch.return_value = None, "error"
            for delay in (45, 90, 180, 300, 300):
                tick += 5
                poller.refresh_now()
                assert done.get(timeout=2) == delay
                assert poller.snapshot()["prs"] == [{**open_pr, "stale": True}, unverified[1]]
            assert update.call_count == 2 and poller.snapshot()["status"] == "error"

            fetch.return_value = [old_merge], "ok"
            tick += 5
            poller.refresh_now()
            assert done.get(timeout=2) == 90
            assert poller.snapshot()["prs"] == [unverified[1], {**old_merge, "just_merged": True}]
            fetch.return_value = [], "ok"
            tick += 599
            poller.refresh_now()
            assert done.get(timeout=2) == 90
            assert poller.snapshot()["prs"][-1]["just_merged"]
            tick += 5
            fetch.return_value = [old_merge], "ok"
            poller.refresh_now()
            assert done.get(timeout=2) == 90
            assert poller.snapshot()["prs"] == [unverified[1]]

            fetch.return_value = None, "error"
            tick += 5
            poller.refresh_now()
            assert done.get(timeout=2) == 45
            for status in ("missing_gh", "unauthenticated"):
                fetch.return_value = None, status
                tick += 5
                poller.refresh_now()
                assert done.get(timeout=2) == 600
                assert poller.snapshot()["status"] == status and poller.snapshot()["prs"] == unverified
        finally:
            poller.stop(wait=True)
        assert poller._thread is None

        entered = threading.Event()
        release = threading.Event()

        def blocked_fetch(_refs):
            entered.set()
            release.wait()
            return [], "ok"

        blocked = PullRequestPoller(folder, t3, fetch_fn=blocked_fetch, local_fn=collect)
        blocked.start()
        try:
            assert entered.wait(timeout=2)
            blocked.stop()
            assert blocked.snapshot()["status"] == "idle"
        finally:
            release.set()
            blocked.stop(wait=True)
        assert blocked.snapshot()["status"] == "idle"


def _check():
    import desk
    from tempfile import TemporaryDirectory

    desk.refuse_real_state()
    with TemporaryDirectory(prefix="rook-panel-prs-") as scratch:
        _check_local(Path(scratch))
        _check_github()
        _check_poller(Path(scratch))
    print("Panel pull requests: all checks passed.")


if __name__ == "__main__" and "--check" in sys.argv:
    _check()
