"""Rook's nightly reflection: one agent pass over what Rook did, which leaves a short brief for the morning.

Plain code exports the facts into a private folder: every turn of the window whole, the week before it in short, plain
counts, the work list and the skills. One run of the agent Rook uses, started as memory.run_dream starts its run, reads
them with the ledger and the last brief, then rewrites brief.md and edits ledger.md. Code never reads the brief's
words: Rook judges them. The export holds the owner's words, so it stays in the private folder and goes after the run.
relay.py reflect runs a pass by hand, and relay.py daily-restart runs one each night.
Check its logic with scripts/release-checks reflect
"""

from collections import Counter
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import time

# Isolated mode (-I) omits this script's folder from sys.path; put it first so sibling imports resolve.
_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import desk  # noqa: E402
import journal  # noqa: E402
import memory  # noqa: E402
import recall  # noqa: E402
import settings  # noqa: E402
import work  # noqa: E402

DAY = 24 * 3600  # The window reaches at least this far back: the owner's design.
WEEK = 7 * DAY  # The short view covers the seven days before the window: the owner's design.
PROMPT = memory.ROOT / "prompts/reflect.md"
WORK_TIMES = ("made", "changed", "finished", "live_at", "closed", "quiet_since")  # A work entry's times, in seconds.
EXPORT = ("day.md", "week.md", "tallies.md", "work.md", "relay.md", "skills")
WORKSPACE_CHAR_BUDGET = 14_000  # Soft budget (about 3,500 tokens) for ~/.config/rook/skills/workspace/SKILL.md.  # Present only while a pass runs.
RELAY = Path(_HERE) / "relay.py"


def folder():
    """The reflection's private folder: brief.md, ledger.md and, during a pass only, the export."""
    return desk.state_dir() / "rook/reflection"


def _stamp():
    """The file whose time is the last successful pass, beside memory's own stamp."""
    return desk.state_dir() / "rook/reflect.stamp"


def when(at):
    return datetime.fromtimestamp(at).strftime("%Y-%m-%d %H:%M:%S")


def _turns(since, until):
    """The journal's requests with since <= at < until, oldest first. The journal is opened read-only."""
    uri = str(Path(journal.MAILBOX).resolve()).replace("%", "%25").replace("?", "%3f").replace("#", "%23")
    conn = sqlite3.connect(f"file:{uri}?mode=ro", uri=True)  # Not as_uri(): it imports urllib.request.
    try:
        conn.row_factory = sqlite3.Row
        return conn.execute("SELECT turn, at, source, text, tools, state, reason, answer, draft FROM requests "
                            "WHERE source != 'realtime_audit' AND at >= ? AND at < ? ORDER BY at, seq", (since, until)).fetchall()
    finally:
        conn.close()


def _calls(since, until):
    """Each turn's tool calls with since <= its at < until, as turn -> [(call, tool, target)] in call order, from
    the journal's calls table, opened read-only. call is the conversation and the call's id: a call that a steered
    run marked on several turns has one. A file from before that table gives none."""
    uri = str(Path(journal.MAILBOX).resolve()).replace("%", "%25").replace("?", "%3f").replace("#", "%23")
    conn = sqlite3.connect(f"file:{uri}?mode=ro", uri=True)  # Not as_uri(): it imports urllib.request.
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'calls'").fetchone():
            return {}
        calls = {}
        for turn, conversation, call, tool, target in conn.execute(
                "SELECT c.turn, r.conversation, c.call, c.tool, c.target FROM calls c JOIN requests r ON r.turn = c.turn "
                "WHERE r.source != 'realtime_audit' AND r.at >= ? AND r.at < ? ORDER BY c.seq", (since, until)):
            calls.setdefault(turn, []).append(((conversation, call), tool, target))
        return calls
    finally:
        conn.close()


# Programs that run another: their options are skipped, so the program they run is the head. Each has its code
# flags, which run the next word as code (-c) or a module (-m) and are the head, its one-letter flags that take a value,
# and its long options that take one.
RUNNERS = {"env": ("", "uC", ("--unset", "--chdir")), "python": ("cm", "WX", ()), "python3": ("cm", "WX", ()),
           "sh": ("c", "oO", ()), "bash": ("c", "oO", ())}
PLAIN_WORD = re.compile(r"[A-Za-z0-9_][\w.:@+-]*")  # A word that is no option, path, quoted value or shell syntax.


def command_head(command):
    """The program a command runs and the plain words after it, so one program with other arguments groups together.

    Leading VAR=value words, a leading cd and its words up to && or ;, env, and an interpreter with its options are
    skipped, and the program is named by its base name. An interpreter's -c is the head, and -m with its module. The
    head ends before the first word that starts with -, looks like a path, or is a quoted value or shell syntax. A
    command shlex cannot parse counts under its first word. A command with no program gives "".

    >>> command_head("git status --short")
    'git status'
    >>> command_head("FOO=1 env -u BAR python3 -W ignore /opt/rook/desktop/relay.py handoff --again")
    'relay.py handoff'
    >>> command_head("cd /home/alice/dashboards && git status")
    'git status'
    >>> command_head('bash -c "cd /home/alice/repo && git status"')
    'bash -c'
    >>> command_head("echo 'it is unclosed")
    'echo'
    """
    # ponytail: the first command of a line only, past a leading cd; a one-word quoted value reads as a plain word;
    # only the runners and flags in RUNNERS are known, so sudo, uv run, xargs and the like head to their own name.
    # Parse the shell grammar if the tables need it.
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        words = list(lexer)
    except ValueError:
        return command.split()[0] if command.split() else ""
    while words:
        program = os.path.basename(words[0])
        if program == "cd" and (end := next((n for n, word in enumerate(words) if word in ("&&", ";")), 0)):
            words = words[end + 1:]
        elif re.match(r"[A-Za-z_]\w*=", words[0]):
            words = words[1:]
        elif program in RUNNERS and len(words) > 1:
            code, value, long_value = RUNNERS[program]
            rest = words[1:]
            while rest and rest[0].startswith("-"):
                flag, rest = rest[0], rest[1:]
                if flag == "--":  # The end of the options: the next word is the program.
                    break
                if flag == "-" and program != "env":  # A script read from stdin. To env, - empties the environment.
                    rest = []
                    break
                if flag.startswith("--"):
                    rest = rest[1:] if flag in long_value else rest
                    continue
                for at, letter in enumerate(flag[1:], 1):  # One-letter flags, joined as in -euo or -mpytest.
                    if letter in code:
                        module = flag[at + 1:] or (rest[0] if rest else "")
                        return f"{program} -{letter}" + (f" {module}" if letter == "m" and module else "")
                    if letter in value:  # Its value is the rest of the word, or the next word.
                        rest = rest[1:] if at == len(flag) - 1 else rest
                        break
            if rest and rest[0][:1] in tuple("|&;<>()"):  # Shell syntax, not a program: the runner is the head.
                rest = []
            words = rest or words[:1]
            if program != "env" or not rest:
                break
        else:
            break
    if not words:
        return ""
    head = [os.path.basename(words[0]) or words[0]]
    for word in words[1:]:
        if "/" in word or not PLAIN_WORD.fullmatch(word):
            break
        head.append(word)
    return " ".join(head)


def _tools(row):
    return [name for name in (row["tools"] or "").split(",") if name]


def _tools_line(row):
    names = _tools(row)
    return f"Tools ({len(names)}): {', '.join(names) if names else 'none'}"


def _item(text):
    """A list item's text, with each line break indented so the text stays in its item."""
    return text.replace("\n", "\n  ")


def _calls_lines(calls):
    """One line per call, in order: the tool's name and its command or path, when it has one."""
    return f"Tool calls ({len(calls)}):\n\n" + "\n".join(
        f"- {tool}: {_item(target)}" if target else f"- {tool}" for _, tool, target in calls)


def _day_md(rows, start, end, calls):
    out = [f"# Rook's turns from {when(start)} to {when(end)}\n\n{len(rows)} turns, oldest first.\n"]
    for row in rows:
        turn_calls = calls.get(row["turn"])  # A turn from before the calls table keeps its line of names.
        state = row["state"] + (f", reason: {row['reason']}" if row["reason"] else "")
        answer = row["answer"] if row["answer"] is not None else "(no answer)"
        draft = "\n\n(This answer is a draft: the turn ended before its final answer.)" if row["draft"] else ""
        out.append(f"## {when(row['at'])} · turn {row['turn']} · {row['source']} · {state}\n\n"
                   f"Request:\n\n{row['text']}\n\n"
                   f"{_calls_lines(turn_calls) if turn_calls else _tools_line(row)}\n\nAnswer:\n\n{answer}{draft}\n")
    return "\n".join(out)


def _week_md(rows, start, end):
    out = [f"# Rook's turns from {when(start)} to {when(end)}, the week before the window\n\n"
           f"{len(rows)} turns, oldest first. No answers.\n"]
    for row in rows:
        out.append(f"## {when(row['at'])} · {row['source']}\n\n{row['text']}\n\n{_tools_line(row)}\n")
    return "\n".join(out)


def _repeats(title, calls, key_of):
    """Every key of two or more calls, with its calls and the turns it ran in, by count. A call marked on several
    turns counts once."""
    ids, turns = {}, {}
    for turn, turn_calls in calls.items():
        for call, tool, target in turn_calls:
            if key := key_of(tool, target):
                ids.setdefault(key, set()).add(call)
                turns.setdefault(key, set()).add(turn)
    count = Counter({key: len(found) for key, found in ids.items()})
    keys = sorted((key for key in count if count[key] >= 2), key=lambda k: (-count[k], k))
    lines = [f"- {count[key]} calls in {len(turns[key])} turn{'' if len(turns[key]) == 1 else 's'}: {_item(key)}"
             for key in keys] or ["- none"]
    return f"## {title}\n\n" + "\n".join(lines) + "\n"


def _chains(calls):
    """Every in-turn sequence of two or more steps that came twice or more, by count. A step is a shell call's command
    head, or another call's tool name. A steered run that wrote the same call ids to several turns counts once. A chain
    inside a longer chain with the same count is left out."""
    occ, turns = {}, {}
    for turn, turn_calls in calls.items():
        seen, ids, steps = set(), [], []
        for call, tool, target in turn_calls:
            if call not in seen:  # A call told twice in one turn is one step.
                seen.add(call)
                ids.append(call)
                steps.append(command_head(target) or tool if tool == "Bash" and target else tool)
        for size in range(2, len(steps) + 1):
            for at in range(len(steps) - size + 1):
                chain = tuple(steps[at:at + size])
                key = tuple(ids[at:at + size])
                if key not in occ.setdefault(chain, set()):
                    occ[chain].add(key)
                    turns.setdefault(chain, set()).add(turn)
    count = {chain: len(keys) for chain, keys in occ.items() if len(keys) >= 2}
    kept = set(count)
    subsumed = {sub for longer in kept if len(longer) > 2
                for sub in (longer[1:], longer[:-1]) if count.get(sub) == count[longer]}
    kept -= subsumed
    lines = [f"- {count[c]} times in {len(turns[c])} turn{'' if len(turns[c]) == 1 else 's'}: {' -> '.join(c)}"
             for c in sorted(kept, key=lambda c: (-count[c], -len(c), c))] or ["- none"]
    return "## In-turn chains of two or more steps that came twice or more\n\n" + "\n".join(lines) + "\n"


def _responses(since, until):
    """Each response row of turns.jsonl with since <= at < until, slowest first. A missing file gives none."""
    found = []
    try:
        with (desk.state_dir() / "rook/turns.jsonl").open(errors="replace") as handle:
            for line in handle:
                if '"response"' not in line:
                    continue
                try:
                    row = json.loads(line)
                    raw_at = row.get("at")
                    if isinstance(raw_at, (int, float)) and not isinstance(raw_at, bool):
                        at = float(raw_at)
                    else:
                        at = datetime.fromisoformat(str(raw_at or "")).timestamp()
                except (ValueError, TypeError, AttributeError):
                    continue
                seconds = row.get("seconds")
                if (row.get("event") == "response" and since <= at < until
                        and isinstance(seconds, (int, float)) and not isinstance(seconds, bool)):
                    found.append(row)
    except OSError:
        return []
    return sorted(found, key=lambda row: -row["seconds"])


def _slow_section(responses, rows):
    """The window's turns by time taken, slowest first, from the turn log's own seconds and tool names."""
    sources = {row["turn"]: row["source"] for row in rows}
    lines = []
    for row in responses:
        ids = [str(turn) for turn in row.get("turns") or []] if isinstance(row.get("turns"), list) else []
        tools = row.get("tools") if isinstance(row.get("tools"), list) else []
        source = ", ".join(sorted({sources.get(turn, "unknown") for turn in ids})) or "unknown"
        lines.append(f"- {', '.join(ids) or 'no turn'}: {row['seconds']} seconds, {len(tools)} tool calls, {source}")
    return "## Turns in the window by time taken, slowest first\n\n" + "\n".join(lines or ["- none"]) + "\n"


def _relay_md():
    """relay.py's commands, read from its source and never run: the names main() dispatches, then its usage."""
    import ast
    tree = ast.parse(RELAY.read_text())
    main = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "main")
    names = []
    for node in ast.walk(main):
        if isinstance(node, ast.Compare) and "sys.argv" in ast.unparse(node.left):
            for value in node.comparators:
                words = ([ast.literal_eval(value)] if isinstance(value, ast.Constant)
                         else [ast.literal_eval(e) for e in value.elts] if isinstance(value, ast.Tuple)
                         else [" ".join(ast.literal_eval(value))] if isinstance(value, ast.List) else [])
                names += [w for w in words if isinstance(w, str) and w and not w.startswith("-") and w not in names]
    return (f"# The relay.py commands that exist\n\n{', '.join(sorted(names))}\n\n"
            "Plugins may add more. Its usage, as written in relay.py:\n\n"
            f"```\n{settings.render(ast.get_docstring(tree) or '')}\n```\n")


def _duplicate_sends(since, until):
    """Passive duplicate_transcript_send events from turns.jsonl in [since, until), oldest first."""
    path = desk.state_dir() / "rook/turns.jsonl"
    found = []
    try:
        with path.open(errors="replace") as handle:
            for line in handle:
                if '"duplicate_transcript_send"' not in line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(row, dict) or row.get("event") != "duplicate_transcript_send":
                    continue
                try:
                    ts = datetime.fromisoformat(str(row.get("at") or "")).timestamp()
                except (ValueError, TypeError):
                    continue
                if since <= ts < until:
                    found.append((ts, row))
    except OSError:
        return []
    found.sort(key=lambda item: item[0])
    return found


def _duplicate_section(day_dups, week_dups):
    if not day_dups and not week_dups:
        return "## Duplicate transcript sends across targets\n\n- none\n"
    lines = [f"- count: window {len(day_dups)}, week before {len(week_dups)}"]
    for ts, row in day_dups:
        raw_targets = row.get("targets")
        targets = len(raw_targets) if isinstance(raw_targets, (list, tuple)) else 0
        cross = "yes" if row.get("cross_project") else "no"
        raw_chars = row.get("quote_chars")
        chars = raw_chars if isinstance(raw_chars, int) and not isinstance(raw_chars, bool) else 0
        raw_projects = row.get("projects")
        projects = (", ".join(str(p) for p in raw_projects if p)
                    if isinstance(raw_projects, (list, tuple)) else "")
        detail = f" ({projects})" if projects else ""
        lines.append(f"- {when(ts)}: {targets} targets, cross-project {cross}, {chars} chars{detail}")
    return "## Duplicate transcript sends across targets\n\n" + "\n".join(lines) + "\n"


def _searches(since, until):
    """Each memory search with since <= at < until, oldest first, from recall.py's search log. A missing or unreadable
    file gives none."""
    found = []
    try:
        with recall.log_path().open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                at = row.get("at") if isinstance(row, dict) else None
                if isinstance(at, (int, float)) and not isinstance(at, bool) and since <= at < until:
                    found.append(row)
    except OSError:
        return []
    return sorted(found, key=lambda row: row["at"])


def _searches_section(day_searches, week_searches):
    if not day_searches and not week_searches:
        return "## Memory searches\n\n- none\n"
    misses = [sum(1 for row in rows if row.get("match") == "none") for rows in (day_searches, week_searches)]
    words = {"all": "all words", "any": "any word", "none": "no match"}
    lines = [f"- window {len(day_searches)} searches, week before {len(week_searches)}. With no hits: window "
             f"{misses[0]}, week before {misses[1]}."]
    lines += [f'- {when(row["at"])}: "{_item(str(row.get("query")))}", {words.get(match, match) if isinstance(match := row.get("match"), str) else match}, '
              f'{row.get("notes")} notes, {row.get("turns")} turns, {row.get("ms")} ms' for row in day_searches]
    return "## Memory searches\n\n" + "\n".join(lines) + "\n"


def _tallies_md(day_rows, week_rows, calls, day_dups=(), week_dups=(), day_searches=(), week_searches=(),
                responses=()):
    def table(title, key_of, sort=None):
        day, week = Counter(), Counter()
        for rows, count in ((day_rows, day), (week_rows, week)):
            for row in rows:
                for key in key_of(row):
                    count[key] += 1
        keys = sorted(day.keys() | week.keys(), key=sort or (lambda k: (-(day[k] + week[k]), str(k))))
        lines = [f"- {key}: window {day[key]}, week before {week[key]}" for key in keys] or ["- none"]
        return f"## {title}\n\n" + "\n".join(lines) + "\n"
    return "\n".join([
        "# Plain counts over the window and the week before it\n",
        table("Turns per day", lambda r: [datetime.fromtimestamp(r["at"]).strftime("%Y-%m-%d")], sort=str),
        table("Tool calls per turn", lambda r: [len(_tools(r))], sort=int),
        table("Calls per tool name", _tools),
        table("Turns per source", lambda r: [r["source"]]),
        table("Stops and failures by state and reason",
              lambda r: [f"{r['state']}, reason {r['reason'] or 'none'}"] if r["state"] != "closed" or r["reason"]
              else []),
        _slow_section(responses, day_rows),
        _duplicate_section(day_dups, week_dups),
        _searches_section(day_searches, week_searches),
        "# Repeated calls over the window and the week before it, together\n\n"
        "Only calls since the calls table began are here. Repeated means two or more calls.\n",
        _repeats("Commands run in two or more calls", calls,
                 lambda tool, target: target if tool == "Bash" and target else None),
        _repeats("Command heads in two or more calls", calls,
                 lambda tool, target: command_head(target) if tool == "Bash" and target else None),
        _repeats("Files and folders touched in two or more calls", calls,
                 lambda tool, target: target if tool != "Bash" and target else None),
        _chains(calls),
    ])


def _work_md(since):
    try:
        entries = work.load()["entries"]
    except work.Unreadable as error:
        return f"# Rook's work list\n\n{error}\n"
    kept = [{key: when(value) if key in WORK_TIMES and isinstance(value, (int, float))
             and not isinstance(value, bool) else value
             for key, value in e.items()} for e in entries if work.is_open(e) or (e.get("changed") or 0) >= since]
    return (f"# Rook's work list: the entries still open and those changed since {when(since)}\n\n"
            f"{len(kept)} entries.\n\n"
            + "\n\n".join("```json\n" + json.dumps(e, ensure_ascii=False, indent=1) + "\n```" for e in kept) + "\n")


def _description(text):
    import baseline
    return baseline.frontmatter_description(text)


def _wow_active():
    """Whether the running Rook started with --wow, read from its start record and its command line."""
    import restart_needs
    try:
        pid = int(restart_needs.started()["pid"])
        return b"--wow" in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    except (OSError, TypeError, ValueError, KeyError):  # No running Rook, or no /proc, as on a Mac.
        return False


# Where each agent's harness finds an allowed host skill, first folder first, by plugin_loader.host_skill_dirs() keys:
# harness.claude_settings_data (Claude Code's own folder), antigravity_home.skills_entries, codex_harness's skills
# folder, and pi_harness.skill_dirs.
HOST_SKILL_ORDER = {"claude": ("claude",), "antigravity": ("agents", "gemini"), "codex": ("agents", "gemini", "codex"),
                    "pi": ("agents", "claude", "gemini", "codex")}


def _skill_sources():
    """Each skill folder Rook can load, with its kind, from the code a running Rook uses. It only reads:
    harness.plugin_user_skills() would write in the live Rook's runtime folder, so the user plugins' folders are read
    as plugin_loader names them."""
    import harness  # Loads only for a pass.
    import plugin_loader
    folders = ([("built in", Path(folder)) for folder in harness.skill_sources(wow=_wow_active())]
               + [("a user plugin's", Path(folder)) for folder in plugin_loader.skill_dirs()[1]]
               + [("the owner's own", harness.rook_skills_dir())])
    skills = [(kind, skill_md.parent) for kind, folder in folders
              for skill_md in (sorted(folder.glob("*/SKILL.md")) if folder.is_dir() else ())]
    places, agent = plugin_loader.host_skill_dirs(), settings.read_settings()[0].get("agent", "claude")
    for name in plugin_loader.host_skills_allow():
        skills += next(([("a host skill", places[key] / name)] for key in HOST_SKILL_ORDER.get(agent, ())
                        if (places[key] / name / "SKILL.md").is_file()), [])
    return skills


def _skills(target):
    """Copy every skill Rook can load into target, each with all its Markdown files and sub-folders, and an index
    that lists each skill once."""
    memory._ensure_private_dir(target)
    index, done = ["# Skills Rook can load\n"], set()
    for kind, skill in _skill_sources():
        skill_md = skill / "SKILL.md"
        if skill.resolve() in done:
            continue
        done.add(skill.resolve())
        copy, number = target / skill.name, 2
        while copy.exists():  # Two sources may hold skills of one name.
            copy, number = target / f"{skill.name}-{number}", number + 1
        files = [file for file in sorted(skill.rglob("*.md")) if file.is_file()]
        for file in files:
            memory._write_private_atomic(copy / file.relative_to(skill), file.read_text(errors="replace"))
        skill_text = skill_md.read_text(errors="replace")
        chars = len(skill_text)
        budget_note = ""
        if kind == "the owner's own" and skill.name == "workspace":
            approx_tokens = round(chars / 4)
            if chars > WORKSPACE_CHAR_BUDGET:
                budget_note = (f" Informational size note (size alone gives no permission to suggest or make cuts): "
                               f"{chars:,} characters (about {approx_tokens:,} tokens, above the "
                               f"{WORKSPACE_CHAR_BUDGET:,}-character reference, about 3,500 tokens).")
            else:
                budget_note = (f" Informational size note: {chars:,} characters (about {approx_tokens:,} tokens, "
                               f"{WORKSPACE_CHAR_BUDGET:,}-character reference).")
        index.append(f"- {skill.name} ({kind}): {_description(skill_text)} "
                     f"Source: {skill}. SKILL.md: {skill_md.stat().st_size} bytes, {chars:,} characters.{budget_note} "
                     f"Copy: skills/{copy.name}/, "
                     f"with {', '.join(str(file.relative_to(skill)) for file in files)}.")
    memory._write_private_atomic(target / "index.md", "\n".join(index) + "\n")


def _clear_export(where):
    for name in EXPORT:
        path = where / name
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)


def _version(path):
    """What tells a rewrite of path apart: its inode, size and change time. None when it is missing."""
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_ino, st.st_size, st.st_mtime_ns


def _filled(path):
    try:
        return bool(path.read_text(errors="replace").strip())
    except OSError:
        return False


def _in_check():
    """Whether this runs inside a self-check: under scripts/release-checks, or with its state in a check's scratch."""
    state = Path(os.path.realpath(desk.state_dir()))
    return bool(os.environ.get("ROOK_RELEASE_CHECKS_CAPPED")) or any(
        (folder / desk.CHECK_SCRATCH_MARK).is_file() for folder in (state, *state.parents))


def _run_agent(where, prompt_text, timeout):
    """One run of the agent Rook uses, in where, as memory.run_dream starts its run. Return (ok, problem, output):
    problem names the failure in Rook's own words, and output is what the agent or its runner said, which may hold
    the owner's words, or None when no agent ran."""
    saved = settings.read_settings()[0]
    agent = saved.get("agent", "claude")
    if _in_check() and not os.environ.get("ROOK_DREAM_COMMAND", "").strip():
        return False, "a check must name a stand-in agent in ROOK_DREAM_COMMAND, so no agent started.", None
    if env_cmd := os.environ.get("ROOK_DREAM_COMMAND", "").strip():
        cmd = shlex.split(env_cmd)
    elif agent in ("antigravity", "codex"):
        name, exe = ("agy", desk.find_tool("agy")) if agent == "antigravity" else ("codex", desk.find_tool("codex"))
        if not exe:
            return False, f"{name} is not installed.", None
        runner = memory._run_antigravity_dream if agent == "antigravity" else memory._run_codex_dream
        ok, detail = runner(exe, saved, where, prompt_text, timeout=timeout)
        return ok, f"the {name} run failed", None if ok else detail
    else:
        cmd, skip_reason = memory.build_agent_command(saved, where)
        if not cmd:
            return False, skip_reason, None
    try:
        done = subprocess.run(cmd, input=prompt_text, cwd=str(where), capture_output=True, text=True, timeout=timeout,
                              **desk.subprocess_kwargs())
    except (OSError, subprocess.TimeoutExpired) as error:
        said = [f"{name}:\n{text.decode(errors='replace') if isinstance(text, bytes) else text}"
                for name in ("stdout", "stderr") if (text := getattr(error, name, None))]
        return False, f"the agent run failed ({type(error).__name__})", "\n\n".join([str(error), *said])
    if done.returncode != 0:
        return False, f"the agent run failed (exit {done.returncode})", \
            f"stdout:\n{done.stdout}\n\nstderr:\n{done.stderr}"
    return True, "", None


def run(now=None, timeout=memory.DREAM_TIMEOUT):
    """One reflection pass. Return (ok, message, brief): brief is the text this pass wrote, "" when none. A pass that
    fails, or is stopped, leaves an empty brief and moves no window, so an old brief is never delivered twice. A pass
    refused because another one runs touches nothing."""
    now = time.time() if now is None else now
    state = memory._ensure_private_dir(desk.state_dir() / "rook")
    lock_fd = desk.open_file(state / "reflect.lock", os.O_WRONLY | os.O_CREAT, 0o600)
    where = None
    try:
        desk.fchmod(lock_fd, 0o600)
        try:
            desk.lock_file(lock_fd, wait=False)
        except BlockingIOError:
            return False, "Another reflection is already running.", ""
        where = memory._ensure_private_dir(folder())
        _clear_export(where)  # A pass killed midway left its export.
        try:
            last = _stamp().stat().st_mtime
        except OSError:
            last = None
        start = min(last, now - DAY) if last else now - DAY
        brief, ledger = where / "brief.md", where / "ledger.md"
        try:
            day_rows, week_rows = _turns(start, now), _turns(start - WEEK, start)
            calls = _calls(start - WEEK, now)
        except sqlite3.Error as error:
            if brief.exists():
                memory._write_private_atomic(brief, "")
            return False, f"Reflection failed: the journal could not be read ({error}).", ""
        day_dups, week_dups = _duplicate_sends(start, now), _duplicate_sends(start - WEEK, start)
        day_searches, week_searches = _searches(start, now), _searches(start - WEEK, start)
        memory._write_private_atomic(where / "day.md", _day_md(day_rows, start, now, calls))
        memory._write_private_atomic(where / "week.md", _week_md(week_rows, start - WEEK, start))
        memory._write_private_atomic(where / "tallies.md", _tallies_md(day_rows, week_rows, calls, day_dups, week_dups,
                                                                     day_searches, week_searches,
                                                                     _responses(start, now)))
        memory._write_private_atomic(where / "work.md", _work_md(start))
        memory._write_private_atomic(where / "relay.md", _relay_md())
        _skills(where / "skills")
        before = _version(brief)
        try:
            ledger_copy = ledger.read_text(errors="replace")
        except OSError:
            ledger_copy = None
        prompt_text = (settings.render(PROMPT.read_text()).strip()
                       + f"\n\nToday is {datetime.fromtimestamp(now).strftime('%Y-%m-%d')}. Your working folder is "
                         f"{where}. day.md covers {when(start)} to {when(now)}. week.md covers {when(start - WEEK)} "
                         f"to {when(start)}.\n")
        ok, problem, output = False, "the pass stopped", None
        try:
            ok, problem, output = _run_agent(where, prompt_text, timeout)
        finally:  # Also when a stop signal ends the run.
            # An old brief is never delivered twice, and a failed pass delivers nothing.
            if not (ok and _version(brief) not in (None, before)) and brief.exists():
                memory._write_private_atomic(brief, "")
            # A failed pass raised nothing, so its ledger lines go too.
            if ledger_copy is not None and (not ok or not _filled(ledger)):
                memory._write_private_atomic(ledger, ledger_copy)
            elif ledger_copy is None and not ok:  # A failed first night leaves no half ledger.
                ledger.unlink(missing_ok=True)
            for path in (brief, ledger):
                if path.is_file() and not path.is_symlink():
                    path.chmod(0o600)
        error_file = where / "last-error.txt"
        if not ok:
            if output is None:  # No agent ran, so the problem is Rook's own words.
                return False, "Reflection failed: " + problem.replace("Skipped dream: ", ""), ""
            # What a failed agent said may hold the owner's words, so it stays here, out of the system journal.
            memory._write_private_atomic(error_file, output if isinstance(output, str) else str(output))
            return False, f"Reflection failed: {problem}. Its output is in {error_file}.", ""
        error_file.unlink(missing_ok=True)
        stamp = _stamp()
        stamp.touch(mode=0o600, exist_ok=True)
        os.utime(stamp, (now, now))
        try:  # Read under the lock, so a pass started by hand later cannot change what this one hands back.
            words = brief.read_text(errors="replace").strip()
        except OSError:
            words = ""
        return True, (f"Reflected on {len(day_rows)} turns since {when(start)}, and {len(week_rows)} in the week "
                      f"before. The brief is {'ready' if words else 'empty'} at {brief}."), words
    finally:
        if where is not None:
            _clear_export(where)
        os.close(lock_fd)


def check():
    import hashlib
    import relay
    base = Path.cwd()  # The check's scratch working folder.
    seen = base / "seen"
    standin = base / "standin.py"
    standin.write_text(
        "import os, shutil, sys\n"
        "from pathlib import Path\n"
        "sys.stdin.read()\n"
        "mode, seen = os.environ['REFLECT_MODE'], Path(os.environ['REFLECT_SEEN'])\n"
        "shutil.rmtree(seen, ignore_errors=True)\n"
        "shutil.copytree('.', seen)\n"
        "if mode == 'fail':\n"
        "    Path('brief.md').write_text('half a brief')\n"
        "    Path('ledger.md').write_text('a half ledger')\n"
        "    print('OWNER-WORDS ' * 3000 + 'END', file=sys.stderr)\n"
        "    sys.exit(3)\n"
        "if mode in ('write', 'wipe-ledger'):\n"
        "    Path('brief.md').write_text('- Friction: a test item, on 1 turn.\\n')\n"
        "if mode == 'empty':\n"
        "    Path('brief.md').write_text('')\n"
        "Path('ledger.md').write_text('' if mode == 'wipe-ledger' else '- ' + mode + ' night\\n')\n")
    os.environ["ROOK_DREAM_COMMAND"] = f"{sys.executable} {standin}"
    os.environ["REFLECT_SEEN"] = str(seen)
    where = folder()

    def text(name):
        return (seen / name).read_text()

    def brief_text():
        try:
            return (where / "brief.md").read_text().strip()
        except OSError:
            return ""

    def pass_(mode, now, **kwargs):
        os.environ["REFLECT_MODE"] = mode
        shutil.rmtree(seen, ignore_errors=True)
        ok, message, words = run(now=now, **kwargs)
        assert not any((where / name).exists() for name in EXPORT), (mode, list(where.iterdir()))
        assert words == brief_text(), (words, brief_text())  # The pass hands back what it wrote.
        return ok, message

    now = time.time()
    record = journal.Journal().open()
    long_request = "Please check the dashboards build. " * 4000 + "END-OF-REQUEST"
    long_answer = "The build is green on oak. " * 4000 + "END-OF-ANSWER"
    turns = (("t1", now - 3600, "spoken", long_request, ["Bash", "Read", "Bash"], long_answer, "closed", None),
             ("t2", now - 23 * 3600, "typed", "Turn twenty-three hours ago.", ["Read"], "Answer t2.", "closed", None),
             ("t3", now - 30 * 3600, "spoken", "Turn thirty hours ago.", ["WebSearch"], "Answer t3.", "closed", None),
             ("t4", now - 3 * DAY, "inbox", "Turn three days ago.", [], "Answer t4.", "interrupted", "stopped"),
             ("t5", now - 9 * DAY, "spoken", "Turn nine days ago.", ["Bash"], "Answer t5.", "closed", None))
    long_command = "python3 /home/alice/dashboards/build.py " + "--flag " * 3000 + "END-OF-COMMAND"
    readme = "/home/alice/dashboards/README.md"
    # t2 comes from before the calls table: names only. c9 is one call a steered run marked on t1 and t4, and told
    # twice: it counts once.
    calls = {"t1": [[("c1", "Bash", long_command)], [("c2", "Bash", "git status"), ("c3", "Read", readme)],
                    [("c4", "Bash", "git status --short"), ("c5", "Bash", "cat <<'EOF'\nline two\nEOF"),
                     ("c6", "Bash", long_command)], [("c9", "Bash", "make lint")], [("c9", "Bash", "make lint")]],
             "t3": [[("c7", "Bash", "git status"), ("c8", "Read", readme), ("c10", "mcp__t3__t3_thread_send", None)]],
             "t4": [[("c9", "Bash", "make lint")]],
             "t5": [[("c11", "Bash", "git status")]]}
    for turn, at, source, words, tools, answer, end, reason in turns:
        record.accept(turn, "s1", source, words, at=at)
        if tools:
            record.tools(turn, tools)
        for message in calls.get(turn, ()):
            record.calls(turn, message)
        record.answer([turn], answer)
        record.close([turn], end, reason)
    record.accept("private", "s1", "realtime_audit", "Private.", at=now - 60)
    record.calls("private", [("c99", "Bash", "private")])
    record.answer(["private"], "NOTE: Private.")
    record.conn.close()
    assert "private" not in _calls(now - DAY, now)
    assert all(r["turn"] != "private" for r in _turns(now - DAY, now))
    work.save({"next_id": 4, "entries": [
        {"id": 1, "state": "running", "machine": "oak", "thread": "a", "changed": now - 9 * DAY, "wish": "OPEN-WISH",
         "closed": False},
        {"id": 2, "state": "done", "closed": True, "machine": "oak", "thread": "b", "changed": now - 9 * DAY,
         "finished": now - 9 * DAY, "wish": "OLD-WISH"},
        {"id": 3, "state": "done", "closed": True, "machine": "oak", "thread": "c", "changed": now - 7200,
         "finished": now - 7200, "wish": "FRESH-WISH " + "x" * 5000}]})
    own = desk.config_dir() / "rook/skills/demo"
    own.mkdir(parents=True)
    (own / "SKILL.md").write_text('---\nname: demo\ndescription: "A test skill."\n---\n' + "Step one. " * 3000)
    (own / "references").mkdir()
    (own / "references/deep.md").write_text("A reference, two folders down.")
    # An active bundled plugin's skills and an active user plugin's skills, as plugin_loader names them.
    import plugin_loader
    plugins = {}
    for kind in ("bundled", "user"):
        plugins[kind] = base / f"{kind}-plugin/skills"
        (plugins[kind] / f"{kind}-skill").mkdir(parents=True)
        (plugins[kind] / f"{kind}-skill/SKILL.md").write_text(f'---\ndescription: "A {kind} plugin skill."\n---\n')
    plugin_loader.skill_dirs = lambda: ((str(plugins["bundled"]),), (str(plugins["user"]),))
    # Host skills: only the allowed ones, from the folder the agent in use (Claude Code here) loads them from.
    places = plugin_loader.host_skill_dirs()
    for key, name, about in (("claude", "omarchy", "Claude's omarchy."), ("agents", "omarchy", "Another omarchy."),
                             ("claude", "hidden", "Not allowed.")):
        (places[key] / name / "references").mkdir(parents=True, exist_ok=True)
        if key == "claude" and name == "omarchy":
            (places[key] / name / "SKILL.md").write_text(
                "---\nname: omarchy\ndescription: >\n  Claude's omarchy.\n  Triggers: Hyprland, keybindings, themes.\n---\n"
            )
        else:
            (places[key] / name / "SKILL.md").write_text(f'---\ndescription: "{about}"\n---\n')
        (places[key] / name / "references/how.md").write_text(f"How, from {key}.")
    plugin_loader.host_skills_allow = lambda: ("omarchy", "absent")
    runtime = desk.runtime_dir()
    runtime.mkdir(parents=True, exist_ok=True)
    assert not (runtime / "rook-user-plugins").exists(), "the user plugins' runtime copies must not be written"
    db = Path(journal.MAILBOX)
    db_hash = hashlib.sha256(db.read_bytes()).hexdigest()

    # First pass: 24 hours back. The journal is opened read-only and stays as it was.
    connects, real_connect = [], sqlite3.connect
    sqlite3.connect = lambda *a, **k: connects.append((a, k)) or real_connect(*a, **k)
    try:
        ok, message = pass_("write", now)
    finally:
        sqlite3.connect = real_connect
    assert ok, message
    assert connects and all(a[0].endswith("?mode=ro") and k.get("uri") for a, k in connects), connects
    assert hashlib.sha256(db.read_bytes()).hexdigest() == db_hash
    day, week = text("day.md"), text("week.md")
    assert long_request in day and long_answer in day, "the turn is cut"
    assert (f"Tool calls (7):\n\n- Bash: {long_command}\n- Bash: git status\n- Read: {readme}\n"
            "- Bash: git status --short\n- Bash: cat <<'EOF'\n  line two\n  EOF\n- Bash: " + long_command
            + "\n- Bash: make lint\n") in day, day
    assert "· turn t1 · spoken · closed\n" in day, day
    assert "Tools (1): Read" in day and "Tools (3)" not in day  # A turn from before the calls table keeps its names.
    assert "Turn twenty-three hours ago." in day and "Turn thirty hours ago." not in day
    assert "Turn thirty hours ago." in week and "Turn three days ago." in week and "Turn nine days ago." not in week
    assert "Answer t3." not in week and "Answer t4." not in week and "Turn nine days ago." not in day
    assert "Tools (1): WebSearch" in week and "git status" not in week and readme not in week  # No call lines.
    tallies = text("tallies.md")
    repeats = tallies.split("# Repeated calls")[1]
    assert ("## Commands run in two or more calls\n\n- 2 calls in 2 turns: git status\n"
            f"- 2 calls in 1 turn: {long_command}\n\n") in repeats, repeats
    assert ("## Command heads in two or more calls\n\n- 3 calls in 2 turns: git status\n"
            "- 2 calls in 1 turn: build.py\n\n") in repeats, repeats
    assert f"## Files and folders touched in two or more calls\n\n- 2 calls in 2 turns: {readme}\n" in repeats
    assert "--short" not in repeats and "line two" not in repeats and "t3_thread_send" not in repeats, repeats
    assert "make" not in repeats.split("# In-turn chains")[0], repeats  # One call, marked on two turns, told twice.
    assert ("## In-turn chains of two or more steps that came twice or more\n\n"
            "- 2 times in 2 turns: git status -> Read\n") in tallies, tallies
    assert "## Turns in the window by time taken, slowest first\n\n- none\n" in tallies, tallies  # No turn log.
    relay_md = text("relay.md")
    names = relay_md.split("\n\n")[1].split(", ")
    assert all(name in names for name in ("status", "why", "deploy", "note", "refresh", "work", "mailbox", "handoff",
                                          "reload overlay", "daily-restart", "set", "watching")), names
    assert "--check" not in relay_md.split("```")[0] and "relay.py handoff" in relay_md, relay_md
    assert "\u27e6" not in relay_md, relay_md  # The usage is rendered.
    for command, head in (('python3 -c "import json, sys; print(1/2)"', "python3 -c"),
                          ('bash -c "cd /home/alice/repo && git status"', "bash -c"),
                          ("bash -euo pipefail /opt/rook/scripts/release-checks journal", "release-checks journal"),
                          ("python3 -W ignore /opt/rook/desktop/relay.py status", "relay.py status"),
                          ("env -u FOO python3 /opt/rook/desktop/relay.py status", "relay.py status"),
                          ("python3 -m pytest -q", "python3 -m pytest"), ("cd dir && make", "make"),
                          ("FOO=1", ""), ("", ""), ("   ", ""), ("# just a comment", ""), ("env", "env"),
                          ("python3 -u", "python3"), ("bash -o", "bash"), ("env -u", "env"), ("cd", "cd"),
                          ("echo 'it is unclosed", "echo"), ("<<<", "<<<"), ("--", "--"), (")", ")"),
                          ("python3 - <<", "python3"), ("bash -- -c foo", "-c foo"), ('python3 -c"print(1)"', "python3 -c"),
                          ("python3 -mpytest -q", "python3 -m pytest"), ("env --unset FOO git status", "git status"),
                          ("cd -P /tmp && git status", "git status"), ("env - FOO=1 git log", "git log"),
                          ("bash -lc 'make'", "bash -c"), ("python3 -Wignore x.py", "x.py"), ("python3 -m", "python3 -m"),
                          ("-", "-"), ("env -", "env"), ("cd /x &&", ""), ("python3 <<", "python3"),
                          ("bash <<", "bash"), ("sh <<", "sh"), ("python3 -u <<", "python3"), ("bash -e <<", "bash"),
                          ("bash -s <<", "bash"), ("env | grep PATH", "env"), ("python3 < script.py", "python3"),
                          ("env -- --help", "--help"), ("env -- -u FOO git status", "-u FOO git status"), ("env - git log", "git log"),
                          ("bash ''", ""), ("env ''", "")):
        assert command_head(command) == head, (command, command_head(command), head)
    import doctest
    runner = doctest.DocTestRunner()
    for test in doctest.DocTestFinder().find(command_head, globs={"command_head": command_head}):
        runner.run(test)
    assert runner.summarize(verbose=False) == (0, 5), "command_head's examples"
    assert "- Bash: window 2, week before 0" in tallies, tallies
    assert "## Memory searches\n\n- none\n" in tallies, tallies  # No search log yet.
    assert "- interrupted, reason stopped: window 0, week before 1" in tallies, tallies
    work_md = text("work.md")
    assert "OPEN-WISH" in work_md and "FRESH-WISH " + "x" * 5000 in work_md and "OLD-WISH" not in work_md
    assert '"closed": false' in work_md, work_md
    index = text("skills/index.md")
    assert "- demo (the owner's own): A test skill." in index and "- delegate (built in)" in index, index
    assert "- bundled-skill (built in): A bundled plugin skill." in index, index
    assert "- user-skill (a user plugin's): A user plugin skill." in index, index
    assert "- omarchy (a host skill): Claude's omarchy. Triggers: Hyprland, keybindings, themes." in index \
        and "Another omarchy" not in index, index
    assert _description("---\ndescription: |-\n  Line one.\n  Line two.\n---\n") == "Line one. Line two."
    assert _description("---\ndescription: >-\n  Folded one.\n\n  Folded two.\nname: x\n---\n") == "Folded one. Folded two."
    import baseline
    assert baseline.skill_about(places["claude"] / "omarchy/SKILL.md").startswith("Claude's omarchy. Triggers: Hyprland")
    assert "- hidden (" not in index and "- absent (" not in index, index
    assert text("skills/omarchy/references/how.md") == "How, from claude."
    assert all(index.count(f"- {name} (") == 1 for name in ("demo", "delegate", "bundled-skill", "user-skill"))
    assert text("skills/demo/SKILL.md") == (own / "SKILL.md").read_text()
    assert text("skills/demo/references/deep.md") == "A reference, two folders down."
    for reference in sorted((memory.ROOT / "skills/delegate/references").glob("*.md")):
        assert text(f"skills/delegate/references/{reference.name}") == reference.read_text(), reference
    assert not (runtime / "rook-user-plugins").exists(), "the user plugins' runtime copies must not be written"
    # The Antigravity and Pi guard reads at any depth of the folder, and writes only flat .md files in it.
    for tool, args in (("view_file", {"AbsolutePath": str(where / "skills/demo/references/deep.md")}),
                       ("list_dir", {"DirectoryPath": str(where / "skills/demo")}),
                       ("grep_search", {"SearchPath": str(where / "skills")})):
        assert memory._dream_guard_decision(tool, args, where)[0], tool
    assert not memory._dream_guard_decision("write_file", {"TargetFile": str(where / "skills/x.md")}, where)[0]
    assert memory._dream_guard_decision("write_file", {"TargetFile": str(where / "brief.md")}, where)[0]
    assert brief_text() == "- Friction: a test item, on 1 turn." and _stamp().stat().st_mtime == now
    assert (where / "ledger.md").read_text() == "- write night\n"
    assert all(oct(p.stat().st_mode & 0o777) == "0o600" for p in where.iterdir() if p.is_file())
    assert where.stat().st_mode & 0o777 == 0o700
    note = relay.daily_note()  # The note carries the brief whole.
    assert note.startswith(relay.DAILY_NOTE + "\n\n") and note.endswith("\n\n- Friction: a test item, on 1 turn."), note
    assert str(where) in note

    # A second pass within the day still reads 24 hours back.
    ok, message = pass_("write", now + 2 * 3600)
    assert ok, message
    assert "Turn twenty-three hours ago." in text("week.md") and "Turn twenty-three hours ago." not in text("day.md")

    # A pass after a gap reads back to the last pass.
    os.utime(_stamp(), (now - 40 * 3600, now - 40 * 3600))
    ok, message = pass_("write", now)
    assert ok, message
    assert "Turn thirty hours ago." in text("day.md") and "Turn thirty hours ago." not in text("week.md")

    # A run that writes no brief empties the old one, so it is never delivered twice.
    ok, message = pass_("none", now)
    assert ok and brief_text() == "" and (where / "brief.md").read_text() == "", message
    assert relay.daily_note() == relay.DAILY_NOTE

    # An empty brief adds nothing.
    pass_("write", now)
    ok, message = pass_("empty", now)
    assert ok and brief_text() == "" and relay.daily_note() == relay.DAILY_NOTE, message

    # A run that empties the ledger gets it back.
    pass_("write", now)
    ok, message = pass_("wipe-ledger", now)
    assert ok and (where / "ledger.md").read_text() == "- write night\n", message
    assert brief_text() == "- Friction: a test item, on 1 turn."

    # A failed run: no brief, the ledger as it was, the window where it was.
    os.utime(_stamp(), (now - 5, now - 5))
    ok, message = pass_("fail", now)
    assert not ok and message.startswith("Reflection failed: "), message
    assert brief_text() == "" and (where / "ledger.md").read_text() == "- write night\n"
    assert _stamp().stat().st_mtime == now - 5
    # What the failed agent said stays whole in a private file, and the message names only the failure and the file.
    error_file = where / "last-error.txt"
    assert "OWNER-WORDS" not in message and "exit 3" in message and str(error_file) in message, message
    assert "OWNER-WORDS " * 3000 + "END" in error_file.read_text() and error_file.stat().st_mode & 0o777 == 0o600
    assert relay.daily_note() == relay.DAILY_NOTE

    # A failed first night leaves no half ledger.
    (where / "ledger.md").unlink()
    ok, message = pass_("fail", now)
    assert not ok and not (where / "ledger.md").exists(), message

    # A missing agent fails the same way. A run that succeeds removes the last error.
    pass_("write", now)
    assert not (where / "last-error.txt").exists()
    os.environ["ROOK_DREAM_COMMAND"] = str(base / "no-such-agent")
    assert relay.daily_note() == relay.DAILY_NOTE and brief_text() == ""
    assert not any((where / name).exists() for name in EXPORT)
    os.environ["ROOK_DREAM_COMMAND"] = f"{sys.executable} {standin}"

    # A pass that raises never stops the daily restart.
    import reflect  # The module relay.py uses: this file runs as __main__.

    def broken(*a, **k):
        raise RuntimeError("broken pass")
    real_run, reflect.run = reflect.run, broken
    try:
        assert relay.daily_note() == relay.DAILY_NOTE
    finally:
        reflect.run = real_run
    sys.modules["reflect"] = None  # Nor does a module that fails to import.
    try:
        assert relay.daily_note() == relay.DAILY_NOTE
    finally:
        sys.modules["reflect"] = reflect

    # A stopped Rook costs no reflection run.
    ran = []
    saved = reflect.run, relay.unit_state, memory.run_dream
    reflect.run = lambda *a, **k: ran.append(1) or (True, "ran", "")
    relay.unit_state, memory.run_dream = (lambda unit: "inactive"), (lambda: (True, ""))
    try:
        relay.daily_restart()
    finally:
        reflect.run, relay.unit_state, memory.run_dream = saved
    assert not ran

    # wow/skills counts only when the running Rook started with --wow.
    import restart_needs
    import signal
    assert not _wow_active()
    for flags, expected in (([], False), (["--wow"], True)):
        child = subprocess.Popen(
            [sys.executable, "-c", "import sys, time; sys.stdout.write('ok\\n'); sys.stdout.flush(); time.sleep(60)", *flags],
            stdout=subprocess.PIPE,
        )
        try:
            assert child.stdout.readline() == b"ok\n"
            restart_needs.record_path().write_text(json.dumps({"commit": None, "at": now, "pid": child.pid}))
            assert _wow_active() is expected, flags
        finally:
            child.kill()
            child.wait()
    restart_needs.record_path().unlink()

    # A pass while another holds the lock runs no agent and touches nothing of the running pass.
    lock = desk.open_file(desk.state_dir() / "rook/reflect.lock", os.O_WRONLY)
    desk.lock_file(lock)
    (where / "day.md").write_text("the running pass's export")
    try:
        os.environ["REFLECT_MODE"] = "write"
        shutil.rmtree(seen, ignore_errors=True)
        assert run(now=now) == (False, "Another reflection is already running.", "")
        assert not seen.exists() and (where / "day.md").read_text() == "the running pass's export"
    finally:
        os.close(lock)
        (where / "day.md").unlink()

    # A check that names no stand-in agent starts no agent.
    del os.environ["ROOK_DREAM_COMMAND"]
    ok, message = pass_("write", now)
    assert not ok and "stand-in" in message and not seen.exists(), message
    os.environ["ROOK_DREAM_COMMAND"] = f"{sys.executable} {standin}"

    # A stop signal during the agent run unwinds the pass: the export goes, and no brief is left to deliver.
    pass_("write", now)

    def stopped(*a, **k):
        (where / "brief.md").write_text("half a brief")
        raise relay.StopSignal(signal.SIGTERM)
    real_agent, reflect._run_agent = reflect._run_agent, stopped
    try:
        try:
            reflect.run(now=now)
            raise AssertionError("the stop did not unwind the pass")
        except relay.StopSignal:
            pass
        assert brief_text() == "" and not any((where / name).exists() for name in EXPORT)
        # In the daily restart, the stop ends the job, and the signal handlers come back.
        handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
        saved = relay.unit_state, memory.run_dream
        relay.unit_state, memory.run_dream = (lambda unit: "active"), (lambda: (True, ""))
        try:
            relay.daily_restart()
            raise AssertionError("the daily restart went on after a stop")
        except SystemExit as stop:
            assert "stopped on SIGTERM" in str(stop.code), stop.code
        finally:
            relay.unit_state, memory.run_dream = saved
        assert handlers == {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}

        # A real SIGTERM during a pass run by hand unwinds it the same way.
        def killed(*a, **k):
            (where / "brief.md").write_text("half a brief")
            os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(5)
            raise AssertionError("the SIGTERM did not stop the pass")
        reflect._run_agent = killed
        try:
            relay.reflect_command([])
            raise AssertionError("relay.py reflect went on after a stop")
        except SystemExit as stop:
            assert "stopped on SIGTERM" in str(stop.code), stop.code
        assert brief_text() == "" and not any((where / name).exists() for name in EXPORT)
        assert handlers == {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
    finally:
        reflect._run_agent = real_agent

    # The restart note carries the brief this pass wrote, even when a pass by hand changes the file after it.
    real_run = reflect.run

    def raced(*a, **k):
        result = real_run(*a, **k)
        (where / "brief.md").write_text("a later pass's half brief")
        return result
    os.environ["REFLECT_MODE"] = "write"
    reflect.run = raced
    try:
        note = relay.daily_note()
    finally:
        reflect.run = real_run
    assert note.endswith("\n\n- Friction: a test item, on 1 turn.") and "a later pass" not in note, note

    # Duplicate transcript sends logged in turns.jsonl surface in tallies.md for reflection.
    tlog = desk.state_dir() / "rook/turns.jsonl"
    tlog.parent.mkdir(parents=True, exist_ok=True)
    dup_at = datetime.fromtimestamp(now - 600).astimezone().isoformat()
    old_dup_at = datetime.fromtimestamp(now - DAY - 600).astimezone().isoformat()
    tlog.write_text("\n".join([
        json.dumps({"at": old_dup_at, "event": "duplicate_transcript_send", "targets": ["a:t1", "b:t2"],
                    "projects": ["a:p1", "b:p2"], "cross_project": True, "quote_chars": 92}),
        json.dumps({"at": dup_at, "event": "duplicate_transcript_send", "targets": ["a:t1", "b:t2"],
                    "projects": ["a:p1", "b:p2"], "cross_project": True, "quote_chars": 118}),
        json.dumps({"at": dup_at, "event": "duplicate_transcript_send", "targets": 3,
                    "projects": "bad", "cross_project": False, "quote_chars": "bad"}),
        "not-json",
    ]) + "\n")
    tallies_dups = _tallies_md([], [], {}, _duplicate_sends(now - DAY, now), _duplicate_sends(now - DAY - WEEK, now - DAY))
    assert "count: window 2, week before 1" in tallies_dups, tallies_dups
    assert "2 targets, cross-project yes, 118 chars (a:p1, b:p2)" in tallies_dups, tallies_dups
    assert "0 targets, cross-project no, 0 chars" in tallies_dups, tallies_dups
    # The slow-turns table reads each response's own seconds and tool names, never gaps between calls.
    with tlog.open("a") as log:
        for row in ({"at": dup_at, "event": "response", "turns": ["t1"], "seconds": 42.5, "tools": ["Bash", "Read"]},
                    {"at": dup_at, "event": "response", "turns": ["t2", "tx"], "seconds": 80, "tools": []},
                    {"at": old_dup_at, "event": "response", "turns": ["t3"], "seconds": 99.0, "tools": ["Read"]},
                    {"at": dup_at, "event": "response", "turns": ["t4"], "tools": ["Read"]},
                    {"at": dup_at, "event": "response", "turns": ["t5"], "seconds": True, "tools": ["Read"]},
                    {"at": dup_at, "event": "request", "turns": ["t1"], "seconds": 500}):
            log.write(json.dumps(row) + "\n")
    assert _slow_section(_responses(now - DAY, now), _turns(now - DAY, now)) == (
        "## Turns in the window by time taken, slowest first\n\n- t2, tx: 80 seconds, 0 tool calls, typed, unknown\n"
        "- t1: 42.5 seconds, 2 tool calls, spoken\n"), _responses(now - DAY, now)
    tlog.unlink()

    assert _responses(now - DAY, now) == []  # No turn log.

    # A chain counts each distinct run of a step sequence, once per told call, and a longer chain hides its parts.
    # Steered/batched turns that share the same call ids count as one run, not a repeat.
    steps1 = [("a1", "Bash", "git status"), ("b1", "Read", "x"), ("c1", "Bash", "make lint"), ("c1", "Bash", "make lint")]
    steps2 = [("a2", "Bash", "git status"), ("b2", "Read", "x"), ("c2", "Bash", "make lint")]
    assert _chains({"t1": steps1, "t2": steps2}).endswith(
        "\n\n- 2 times in 2 turns: git status -> Read -> make lint\n"), _chains({"t1": steps1, "t2": steps2})
    assert _chains({"t1": steps1, "t2": steps1}).endswith("\n\n- none\n"), _chains({"t1": steps1, "t2": steps1})
    twice = [("a", "Bash", "ls"), ("b", "Grep", None), ("c", "Bash", "ls -l"), ("d", "Grep", None)]
    assert _chains({"t1": twice}).endswith("\n\n- 2 times in 1 turn: ls -> Grep\n"), _chains({"t1": twice})
    assert _chains({}).endswith("\n\n- none\n")
    prompt = PROMPT.read_text()
    assert '"new relay command"' in prompt and "At most three pitches a night" in prompt, "the brief's marks"
    assert "relay.md" in prompt and "skills/extend" in prompt and "build thread" in prompt
    assert "14,000-character reference" in prompt and "Size alone gives no permission to suggest or make cuts" in prompt
    assert "A size warning alone must never create a proposal." in prompt and "OVER BUDGET" not in prompt

    # Workspace skill informational size check: exact Python character and token counts with no cut permission.
    ws_dir = own.parent / "workspace"
    ws_dir.mkdir(parents=True, exist_ok=True)
    ws_md = ws_dir / "SKILL.md"
    ws_out = where / "ws-budget-check"
    try:
        under = '---\nname: workspace\ndescription: "Owner workspace."\n---\n\n# Workspace\n\nShort setup.\n'
        ws_md.write_text(under)
        _skills(ws_out)
        ws_index = (ws_out / "index.md").read_text()
        assert f"Informational size note: {len(under):,} characters" in ws_index
        assert f"about {round(len(under) / 4):,} tokens" in ws_index
        assert f"{WORKSPACE_CHAR_BUDGET:,}-character reference" in ws_index
        assert "OVER BUDGET" not in ws_index and "no permission to suggest or make cuts" not in ws_index, ws_index
        shutil.rmtree(ws_out)
        over = '---\nname: workspace\ndescription: "Owner workspace."\n---\n\n' + ("Valid fact line.\n" * 900)
        assert len(over) > WORKSPACE_CHAR_BUDGET
        ws_md.write_text(over)
        _skills(ws_out)
        ws_index = (ws_out / "index.md").read_text()
        assert f"Informational size note (size alone gives no permission to suggest or make cuts): {len(over):,} characters" in ws_index, ws_index
        assert f"about {round(len(over) / 4):,} tokens" in ws_index, ws_index
        assert f"above the {WORKSPACE_CHAR_BUDGET:,}-character reference" in ws_index, ws_index
        assert "OVER BUDGET" not in ws_index and "cut or move" not in ws_index, ws_index
    finally:
        shutil.rmtree(ws_out, ignore_errors=True)
        shutil.rmtree(ws_dir, ignore_errors=True)

    # Memory searches from recall.py's log surface in tallies.md: each one in the window, and counts for the week.
    recall.log_path().write_text("\n".join([
        json.dumps({"at": now - DAY - 600, "query": "older words", "match": "all", "turns": 1, "notes": 0, "ms": 3.0,
                    "note_files": []}),
        json.dumps({"at": now - 600, "query": "postgres migration", "match": "all", "turns": 3, "notes": 2, "ms": 6.1,
                    "note_files": ["/notes/decisions.md"]}),
        json.dumps({"at": now - 300, "query": "kumquat", "match": "none", "turns": 0, "notes": 0, "ms": 2.4,
                    "note_files": []}),
        json.dumps({"at": "bad"}), "[1]", "not-json",
    ]) + "\n")
    searched = _tallies_md([], [], {}, (), (), _searches(now - DAY, now), _searches(now - DAY - WEEK, now - DAY))
    assert ("## Memory searches\n\n- window 2 searches, week before 1. With no hits: window 1, week before 0.\n"
            f'- {when(now - 600)}: "postgres migration", all words, 2 notes, 3 turns, 6.1 ms\n'
            f'- {when(now - 300)}: "kumquat", no match, 0 notes, 0 turns, 2.4 ms\n') in searched, searched
    assert "older words" not in searched
    recall.log_path().unlink()

    # An unreadable journal ends the pass with a message, and leaves no old brief.
    db.rename(db.with_name("moved.db"))
    try:
        (where / "brief.md").write_text("yesterday's brief")
        ok, message = pass_("write", now)
        assert not ok and "journal could not be read" in message and brief_text() == "", message
    finally:
        db.with_name("moved.db").rename(db)
    print("Reflection: all checks passed.")


if __name__ == "__main__":
    desk.refuse_real_state()
    check()
