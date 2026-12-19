"""Resolve one Instant request from the target machine's T3 facts."""
from datetime import date
from difflib import get_close_matches
from pathlib import Path
import re
import sys
import tomllib

import desk
import models
import settings


def load_launch_config(raw_toml):
    raw = tomllib.loads(raw_toml) if isinstance(raw_toml, str) else raw_toml
    return {key: raw.get(key, {}) for key in ("aliases", "launch", "machines", "projects")}


def _error(message, **details):
    return {"ok": False, "error": message, **details}


def _norm(name):
    return " ".join(re.sub(r"[-_]+", " ", name or "").casefold().split())


def _effort(text):
    words = " ".join(text.casefold().split())
    match = re.search(r"(?:^|[: ])(extra high|x high|quick|small|low|medium|high|xhigh|max|ultra|ultrathink)(?: effort)?$", words)
    if not match:
        match = re.match(r"(quick|small|extra high|xhigh|high|medium|low|max|ultra|ultrathink) ", words)
    if not match:
        return words, None
    level = match[1]
    return (words[:match.start()] + words[match.end():]).strip(), {
        "quick": "medium", "small": "medium", "extra high": "xhigh", "x high": "xhigh"
    }.get(level, level)


def parse_model_spec(text, config, families, roles, live_models):
    name, effort = _effort(text)
    spec = {"ok": True, "effort": effort, "query": name, "text": text}
    aliases = config.get("aliases", {})
    role = name.replace(" ", "_")
    if role in roles:
        return dict(spec, role=role)
    if name in families:
        return dict(spec, family=name)
    name = aliases.get(name, name)
    if name in families:
        return dict(spec, family=name, query=name)
    slugs = ([m for group in live_models.values() for m in group]
             if isinstance(live_models, dict) else list(live_models))
    if name in slugs or any(row["id"] == name for row in families.values()):
        return dict(spec, slug=name)
    digits = "zero one two three four five six seven eight nine".split()
    parts = [str(digits.index(w)) if w in digits else w for w in name.replace(" point ", ".").replace(".", " ").split()]
    if len(parts) >= 2:
        family = parts[0] if parts[0] in families or parts[0] in aliases else parts[-1]
        numbers = parts[1:] if family == parts[0] else parts[:-1]
        family = aliases.get(family, family)
        if family in families and len(numbers) <= 2 and all(n.isdigit() for n in numbers):
            prefix = models._family_prefix(families[family]["id"], family)
            version = (int(numbers[0]), int(numbers[1]) if len(numbers) > 1 else 0)
            slug = next((m for m in slugs if models._family_version(m, family, prefix) == version), None)
            return dict(spec, family=family, slug=slug, version=version, query=family)
    if not re.search(r"[\d:]", name):
        close = get_close_matches(name, [*families, *roles, *slugs], n=1, cutoff=0.8)
        if close:
            key = "family" if close[0] in families else "role" if close[0] in roles else "slug"
            return dict(spec, **{key: close[0]}, query=close[0])
    return _error(f"I heard {text} and could not match it.", query=name, text=text)


def parse_prefs_rows(markdown, today):
    rows = []
    heading = ""
    work_names = {"rook's build thread": "build", "build thread": "build", "builders": "build",
                  "build thread subagents": "build_subagents", "ui design": "design_ui", "3d design": "design_3d",
                  "machine learning": "ml", "planning": "plan_lead", "plan review": "plan_review",
                  "pr review": "pr_review", "research swarms": "research_swarm"}
    for line in markdown.splitlines():
        if line.startswith("#"):
            heading = line.casefold()
        cells = [v.strip(" `*") for v in line.strip().strip("|").split("|")]
        if len(cells) < 2 or cells[1].casefold() in ("model", "family") or not cells[1].strip("-: "):
            continue
        note = heading + " " + " ".join(cells[2:]).casefold()
        temporary = bool(re.search(r"\b(?:temp(?:orary)?|until|expires?|through)\b", note))
        dates = re.findall(r"\d{4}-\d{2}-\d{2}", note)
        if temporary and dates and dates[-1] < str(today):
            continue
        work = _norm(cells[0]).replace("’", "'")
        role = work_names.get(work, work.replace(" ", "_"))
        family, effort = _effort(re.sub(r"^(?:newest|latest) ", "", cells[1].casefold()))
        if len(cells) > 2 and cells[2]:
            effort = _effort(cells[2])[1] or effort
        rows.append(dict(role=role, family=family, effort=effort or "high", temporary=temporary))
    return sorted(rows, key=lambda row: row["temporary"], reverse=True)


def _canonical(name, table):
    if not name:
        return ""
    matches = [key for key, row in table.items()
               if any(_norm(name) == _norm(s) for s in (key, row.get("t3_label"), *row.get("aliases", [])))]
    if len(matches) > 1:
        raise ValueError(f"More than one name matches {name}.")
    return matches[0] if matches else name


def machine_name(name, config, local, links, *, write=True):
    name = _canonical(name, config.get("machines", {}))
    if not name or name.casefold() == local.casefold():
        return local
    label = config.get("machines", {}).get(name, {}).get("t3_label", name)
    matches = [key for key, link in links.items()
               if _norm(label) in (_norm(key), _norm(link.get("label"))) or name == key]
    if len(matches) != 1:
        raise ValueError(f"I could not identify the T3 machine {name}.")
    key = matches[0]
    link = links[key]
    if link.get("status", "reachable") != "reachable" or not link.get("environmentId"):
        raise ValueError(f"The T3 link to {key} is {link.get('status') or 'unreachable'}.")
    if write and link.get("access") == "read-only":
        raise ValueError(f"The T3 link to {key} is read-only.")
    return key


def focused_project(window, roster_rows):
    if isinstance(window, dict):
        return window
    title = re.match(r"^(?:com\.t3tools\.)?T3(?: ?Code)?:?\s+(.+)", window or "", re.I)
    if not title or " / " not in title[1]:
        return {}
    project, thread = title[1].rsplit(" / ", 1)
    hosts = {r["machine"] for r in roster_rows if r.get("orchestrator", "t3") == "t3"
             and r.get("project") == project and r.get("title") == thread and r.get("machine")}
    return {"project": project, "machine": next(iter(hosts)) if len(hosts) == 1 else None}


def resolve_machine_project(project, machine, *, config, local, links, projects_by_machine, roster_rows,
                            focus=None, role="build"):
    focus = focused_project(focus, roster_rows)
    launch = config.get("launch", {})
    projects = config.get("projects", {})
    scratch = (project or "").strip().casefold() == "scratch"
    try:
        host = machine_name(machine, config, local, links) if machine else None
        if scratch:
            host = host or local
            return dict(ok=True, machine=host, environment_id=links.get(host, {}).get("environmentId"),
                        project="Scratch", project_id=None, scratch=True, reasons=["You requested Scratch."])
        research = role in ("research", "research_swarm")
        project = project or (launch.get("research_project") if research else focus.get("project"))
        project = _canonical(project, projects)
        preferred = projects.get(project, {}).get("machine")
        if not host and preferred:
            try:
                host = machine_name(preferred, config, local, links, write=False)
            except ValueError:
                pass
        if host:
            machine_name(host, config, local, links)
        available = []
        for key, rows in projects_by_machine.items():
            if (host and key != host) or (key != local and links.get(key, {}).get("status") != "reachable"):
                continue
            for row in rows() if callable(rows) else rows:
                pid = row.get("project_id") or row.get("projectId") or row.get("id")
                path = row.get("workspaceRoot") or row.get("path") or ""
                base = Path(path).name
                title = row.get("title") or row.get("name") or base
                if pid and not row.get("deletedAt"):
                    available.append((key, pid, title, path, base))
        if not project and research:
            names = {p[2] for p in available if "research" in p[2].casefold()}
            project = names.pop() if len(names) == 1 else focus.get("project")
        if not project:
            return _error("Which T3 project should I use?", choices=sorted({p[2] for p in available}))
        matches = [p for p in available if (not host or host == p[0]) and
                   (project in (p[1], p[3]) or _norm(project) in (_norm(p[2]), _norm(p[4])))]
        if len(matches) > 1:
            focused = [p for p in matches if (p[0], p[2]) == (focus.get("machine"), focus.get("project"))]
            if len(focused) != 1:
                choices = [p[0] for p in matches]
                if len(set(choices)) < len(matches):
                    choices = [f"{p[0]} ({p[3] or p[1]})" for p in matches]
                return _error(f"Where should I run {project}?", choices=choices)
            matches = focused
        if not matches:
            return _error(f"I could not find the T3 project {project}.")
        key, pid, title, path, _ = matches[0]
        machine_name(key, config, local, links)
        return dict(ok=True, machine=key, environment_id=links.get(key, {}).get("environmentId"),
                    project=title, project_id=pid, project_path=path, scratch=False,
                    reasons=[f"T3 lists {title} on {key}."])
    except ValueError as error:
        return _error(str(error))


MODES = ("approval-required", "auto-accept-edits", "auto", "full-access")


def resolve_runtime_mode(explicit, *, config, machine, permission_mode, link_access=None, session_cap=None):
    launch = config.get("launch", {})
    mode = (explicit or config.get("machines", {}).get(machine, {}).get("runtime_mode") or launch.get("runtime_mode")
            or {"careful": MODES[0], "automatic": "auto", "full": "full-access",
                "rook": launch.get("legacy_rook_runtime_mode") or "auto"}.get(permission_mode))
    if mode == "inherit":
        mode = None
    if mode is not None and mode not in MODES:
        raise ValueError(f"I could not match the runtime mode {mode}.")
    reason = f"The runtime mode is {mode or 'inherited'}."
    for cap in (session_cap, link_access):
        if cap == "read-only":
            raise ValueError("This T3 link is read-only.")
        if cap and cap not in MODES:
            raise ValueError("I could not verify the T3 access limit.")
        if cap and ((mode and MODES.index(mode) > MODES.index(cap)) or (not mode and cap == session_cap)):
            mode = cap
            reason = f"T3 limits this launch to {cap}."
    return mode, reason


def resolve_standing_thread(role, explicit_model, new_thread, project, machine, roster_rows, config):
    if explicit_model or new_thread or role in ("research", "research_swarm"):
        return None
    template = config.get("launch", {}).get("standing", {}).get(role)
    starter = {"plan_lead": "architect", "design_ui": "designer", "design_3d": "designer", "lead": "build"}.get(role, role)
    prefs = config.get("projects", {}).get(project, {})
    tid = prefs.get(role + "_thread") or prefs.get(starter + "_thread")
    title = template.replace("{project}", project) if template else None
    rows = [r for r in roster_rows if r.get("orchestrator", "t3") == "t3" and r.get("machine") == machine
            and r.get("project") == project and not r.get("settled") and not r.get("archived")
            and not r.get("parentThreadId") and r.get("id")]
    by_id = [r for r in rows if r["id"] == tid]
    hits = by_id or [r for r in rows if title and r.get("title") == title]
    return hits[0] if len(hits) == 1 else None


def _pick_selection(chosen, meta, effort, reasons, *, explicit_effort=False):
    provider, slug = chosen["provider"], chosen["id"]
    live = meta["live_options"].get(provider, {}).get(slug)
    effort = effort or chosen["effort"]
    levels = [*settings.EFFORTS, "ultra", "ultrathink"]
    if live:
        chosen["option"] = live["id"]
        if effort not in live["values"]:
            if explicit_effort:
                offered = ", ".join(live["values"])
                raise ValueError(f"{slug} does not support {effort} effort (offered: {offered}).")
            lower = [e for e in levels[:levels.index(effort)] if e in live["values"]]
            if not lower:
                raise ValueError(f"{slug} has no supported effort at or below {effort}.")
            reasons.append(f"{slug} uses {lower[-1]} because T3 does not offer {effort}.")
            effort = lower[-1]
    chosen["effort"] = effort
    return models.selection(chosen)


def resolve_model(spec, *, data, pinned, explicit, target_snapshot, target_machine, is_local,
                  prefs_rows=(), search_cb=None):
    snapshot = target_snapshot or {}
    disabled = {pid for pid, row in snapshot.get("providers", {}).items() if row.get("enabled") is False}
    reasons = []
    for attempt in range(2):
        rec, have, meta = models.reconcile(data, {target_machine: snapshot}, pinned, explicit,
                                           **({} if is_local else {"which": lambda _: None, "acp": Path("/nonexistent")}))
        live = {pid: ids for pid, ids in meta["live_models"].items()
                if pid not in disabled and explicit.get(pid, True) and snapshot["providers"][pid].get("enabled") is True}
        families = rec["families"]
        text = spec if isinstance(spec, str) else spec.get("text")
        parsed = parse_model_spec(text, data, families, rec["roles"], live) if text is not None else spec
        role = parsed.get("role")
        valid = {f for f, row in families.items() if row["id"] in live.get(row["provider"], ())}
        if role:
            # Filter before DIFFERS chooses its base and builds the fallback chain.
            for key, candidates in rec["roles"].items():
                pref = next((r for r in prefs_rows if r["role"] == key), None)
                if pref:
                    family = data.get("aliases", {}).get(pref["family"], pref["family"])
                    candidates = [f"{family}:{pref['effort']}", *(v for v in candidates if v.partition(":")[0] != family)]
                    if key == role and family in valid:
                        reasons.append(f"Your model preferences select {family} for {role}.")
                rec["roles"][key] = [v for v in dict.fromkeys(candidates) if v.partition(":")[0] in valid]
            chosen = models.resolve(rec, role, have)
            if not chosen:
                return _error(f"No model for {role} is available on that machine.")
            break
        family = parsed.get("family")
        slug = parsed.get("slug")
        if slug:
            pid = next((pid for pid, ids in live.items() if slug in ids), None)
            if pid and (not family or families[family]["provider"] == pid):
                chosen = dict(provider=pid, id=slug, spoken=slug, effort="high", fresh_context=False,
                              option=rec["providers"].get(pid, {}).get("option", "effort"))
                break
        elif family in valid and "version" not in parsed:
            chosen = models.pick(rec, family, "high")
            break
        if not attempt and search_cb and parsed.get("query"):
            extra = search_cb(parsed["query"])
            if extra and isinstance(extra.get("providers"), list):
                extra = models.parse_capabilities(extra, partial=True)
            if extra:
                snapshot = models.merge_t3_snapshots(snapshot, extra)
                continue
        if not parsed.get("ok"):
            return parsed
        label = families[family]["spoken"] if family else slug
        if version := parsed.get("version"):
            label = models._spoken_version(family, version)
        return _error(f"{label} is not available on that machine.")
    explicit_effort = bool(parsed.get("effort"))
    try:
        selection = _pick_selection(chosen, meta, parsed.get("effort"), reasons, explicit_effort=explicit_effort)
    except ValueError as error:
        return _error(str(error))
    reasons.insert(0, f"{role or 'Your request'} selected {models.said(chosen)}.")
    if chosen["fresh_context"]:
        reasons.append("The reviewer needs a fresh context.")
    fallbacks = []
    if role and (following := chosen.get("next")):
        try:
            fallbacks.append(_pick_selection(following, meta, parsed.get("effort"), reasons,
                                             explicit_effort=explicit_effort))
        except ValueError as error:
            reasons.append(str(error))
    return dict(ok=True, modelSelection=selection, model=models.said(chosen), fresh_context=chosen["fresh_context"],
                explicit_model=not bool(role), fallbacks=fallbacks, reasons=reasons)


def resolve_launch(request, facts):
    data = facts["data"]
    config = facts.get("config") or load_launch_config(data)
    launch = config["launch"]
    role = (request.get("role") or launch.get("role") or "build").strip().casefold()
    target = resolve_machine_project(request.get("project"), request.get("machine"), config=config, role=role,
                                     **{k: facts[k] for k in ("local", "links", "projects_by_machine", "roster_rows")},
                                     focus=facts.get("focus"))
    if not target["ok"]:
        return target
    host, project = target["machine"], target["project"]
    model = request.get("model")
    if not target["scratch"]:
        standing = resolve_standing_thread(role, model, request.get("new_thread"), project, host,
                                           facts["roster_rows"], config)
        if standing:
            target["reasons"].append(f"The standing thread is {standing['title']}.")
            return dict(target, redirected=True, thread_id=standing["id"], title=standing["title"], fallbacks=[])
    try:
        mode, why = resolve_runtime_mode(request.get("runtime_mode"), config=config, machine=host,
                                         permission_mode=facts.get("permission_mode"),
                                         link_access=facts["links"].get(host, {}).get("access"),
                                         session_cap=facts.get("session_caps", {}).get(host))
        spec = model or (launch.get("research_role") if role == "research" else None) or role
        snapshot, search = facts.get("target_snapshot"), facts.get("search_cb")
        if facts.get("catalog"):
            snapshot, search = facts["catalog"](host, target["environment_id"])
        pick = resolve_model(spec, data=data, pinned=facts.get("pinned", ()), explicit=facts.get("explicit", {}),
                             target_snapshot=snapshot, target_machine=host, is_local=host == facts["local"],
                             prefs_rows=facts.get("prefs_rows", ()), search_cb=search)
    except ValueError as error:
        return _error(str(error))
    if not pick["ok"]:
        return pick
    title = (request.get("title") or "").strip()
    reasons = target["reasons"] + pick["reasons"] + [why]
    return {**target, **pick, "reasons": reasons, "runtimeMode": mode, "title": title or "New thread",
            "generateTitle": not title, "redirected": False}


def roster_summary(data, launch_config):
    projects = list(launch_config.get("projects", {}))
    research = launch_config.get("launch", {}).get("research_project")
    if research and research not in projects:
        projects.append(research)
    categories = {"Machines": launch_config.get("machines", {}), "Projects": projects,
                  "Roles": data["roles"], "Families": data["families"]}
    return "T3 roster. " + ". ".join(f"{key}: {', '.join(names) or 'none saved'}" for key, names in categories.items()) + "."


def preferences():
    try:
        text = (desk.config_dir() / "rook/model-preferences.md").read_text()
    except FileNotFoundError:
        return []
    return parse_prefs_rows(text, date.today())


DEFAULT_PROJECT_RULE = '"Deploy" means the project\'s default target, never production, unless ⟦owner⟧ says "production".'
_LIMITS_HEADING = re.compile(r"^#{1,6}\s+No unapproved token, context or character limits\s*$", re.I | re.M)
_MISSING_LIMITS_NOTICE = (
    "Preserve all context. The private project rule source is unavailable, so the "
    "unapproved token, context, or character limits rule could not be copied verbatim. "
    "Report the missing source."
)


def _primary_checkout_root(path):
    """Return the repository root for path, resolving a linked git worktree back to its primary checkout."""
    if not path:
        return None
    root = Path(path).expanduser()
    git_marker = root / ".git"
    if git_marker.is_file():
        try:
            first = git_marker.read_text(encoding="utf-8", errors="replace").splitlines()[0].strip()
        except (OSError, IndexError):
            return root
        if first.lower().startswith("gitdir:"):
            gitdir = Path(first.split(":", 1)[1].strip())
            if not gitdir.is_absolute():
                gitdir = (root / gitdir).resolve()
            if gitdir.parent.name == "worktrees" and gitdir.parent.parent.name == ".git":
                return gitdir.parent.parent.parent
    return root


def _find_agents_md(project_path="", *, fallback_root=None):
    """Locate private AGENTS.md for project_path, resolving a linked worktree to its primary checkout when needed."""
    candidates = []
    for raw in (project_path, fallback_root):
        if not raw:
            continue
        p = Path(raw).expanduser()
        candidates.append(p / "AGENTS.md")
        primary = _primary_checkout_root(p)
        if primary and primary != p:
            candidates.append(primary / "AGENTS.md")
    seen = set()
    for cand in candidates:
        key = str(cand)
        if key in seen:
            continue
        seen.add(key)
        if cand.is_file():
            return cand
    return None


def extract_limits_paragraph(agents_text):
    """Return the exact verbatim paragraph beginning 'Never add, lower or change' under the limits heading, or None."""
    match = _LIMITS_HEADING.search(agents_text or "")
    if not match:
        return None
    rest = agents_text[match.end():]
    next_heading = re.search(r"^#{1,6}\s+", rest, re.M)
    section = rest[:next_heading.start()] if next_heading else rest
    for block in re.split(r"\r?\n\s*\r?\n", section):
        para = block.strip()
        if para.startswith("Never add, lower or change"):
            return para
    return None


def is_rook_project(project="", *, project_path="", rook_root=None):
    """Return True only when the selected project identity itself is Rook (never infer from message keywords)."""
    norm = _norm(project)
    if norm == "rook" or norm.startswith("rook on "):
        return True
    if project_path:
        cand = _primary_checkout_root(project_path)
        if cand is not None:
            if cand.name.casefold() == "rook":
                return True
            if rook_root is not None:
                try:
                    if cand.resolve() == _primary_checkout_root(rook_root).resolve():
                        return True
                except OSError:
                    pass
    return False


def resolve_project_rules(project="", *, project_path="", rook_root=None, is_rook=None):
    """Resolve the Project rules block for a selected project identity without leaking private rules across projects."""
    rook_selected = is_rook if is_rook is not None else is_rook_project(
        project, project_path=project_path, rook_root=rook_root)
    lines = [f"Project rules: {DEFAULT_PROJECT_RULE}"]
    if not rook_selected:
        return "\n".join(lines)
    lines.append("Read the project's private AGENTS.md and relevant docs/local/ notes on the target host, including from worktrees.")
    agents_path = _find_agents_md(project_path, fallback_root=rook_root)
    para = None
    if agents_path is not None:
        try:
            para = extract_limits_paragraph(agents_path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            para = None
    lines.append(para if para is not None else _MISSING_LIMITS_NOTICE)
    return "\n".join(lines)


def format_brief(template_text, *, kind, words, summary="", name="", window="", local="", machine="", relay="",
                 project_rules="", steer_rules=""):
    sections = dict(re.findall(r"^## (\w+)\n(.*?)(?=^## |\Z)", template_text, re.M | re.S))
    frame = sections[kind]
    if kind == "launch":
        frame += sections["local" if machine == local else "remote"] + sections["report"]
    rendered_project_rules = settings.render(
        project_rules.strip() if project_rules else f"Project rules: {DEFAULT_PROJECT_RULE}")
    rendered_steer_rules = ("\n\n" + settings.render(steer_rules.strip())) if steer_rules and steer_rules.strip() else ""
    return settings.render(frame.strip()).format(
        words=words, summary=summary.strip() or "Follow the request above.",
        name=name.strip().rstrip(".") or " ".join(words.split()[:6]).rstrip("."),
        window=window or "Unknown", local=local, machine=machine, relay=relay,
        project_rules=rendered_project_rules, steer_rules=rendered_steer_rules)


def check():
    desk.refuse_real_state()
    data = models.load()
    config = load_launch_config(data)
    config["machines"]["host-b"] = {"aliases": ["second"], "t3_label": "Other"}
    config["projects"]["Example"] = {"aliases": ["sample"]}
    links = {"host-b": {"label": "Other", "environmentId": "e", "access": "auto", "status": "reachable"}}
    rows = [{"machine": "host-b", "project": "Example", "title": "Architect: Example", "id": "t"}]
    projects = {"host-a": [{"title": "Example", "id": "p1"}], "host-b": [{"title": "Example", "id": "p2"},
                                                                         {"title": "Research", "id": "r"}]}
    sol = data["families"]["sol"]["id"]
    snap = {"providers": {"codex": {"enabled": True, "models": [sol, data["families"]["astra"]["id"]],
                                     "options": {sol: {"id": "effort", "values": ["low", "medium"]}}}}}
    facts = dict(data=data, config=config, local="host-a", links=links, projects_by_machine=projects,
                 roster_rows=rows, target_snapshot=snap, permission_mode="full")

    def plan(**args):
        return resolve_launch(args, facts)

    assert plan(project="sample")["choices"] == ["host-a", "host-b"]
    facts["focus"] = "com.t3tools.T3Code Example / Architect: Example"
    assert focused_project("T3 Code", rows) == {}
    assert focused_project("Editor Example / Architect: Example", rows) == {}
    assert focused_project(facts["focus"], rows + [dict(rows[0], machine="host-a")])["machine"] is None
    assert plan(role="architect")["thread_id"] == "t"
    assert plan(project="Example", machine="second", model="sole")["project_id"] == "p2"
    assert plan(project="sample", machine="Other", new_thread=True)["runtimeMode"] == "auto"
    assert plan(role="architect", new_thread=True)["generateTitle"]
    assert plan(project="Scratch", model="sol")["scratch"]
    assert not plan(project="Example", machine="missing")["ok"]
    config["projects"]["Example"]["machine"] = "host-a"
    assert plan(project="sample")["project_id"] == "p1"
    assert plan(role="research", machine="second", model="sol")["project_id"] == "r"
    assert plan(project="sample", model="sol", title="Notes")["generateTitle"] is False
    config["projects"]["Example"]["architect_thread"] = "t"
    rows[0]["title"] = "Planning"
    assert plan(machine="second", project="sample", role="architect")["redirected"]
    rows[0]["settled"] = True
    assert not plan(machine="second", project="sample", role="architect")["redirected"]
    links["host-b"]["access"] = "read-only"
    assert "read-only" in plan(project="Example", machine="second")["error"]
    config["projects"]["Example"]["machine"] = "second"
    assert "read-only" in plan(project="Example")["error"]
    config["projects"]["Example"]["machine"] = "host-a"
    links["host-b"].update(status="expired", access="auto")
    assert "expired" in plan(project="Example", machine="second")["error"]
    links["host-b"]["status"] = "reachable"
    for permission, expected in (("inherit", None), ("careful", "approval-required"), ("automatic", "auto"),
                                 ("full", "full-access"), ("rook", "auto")):
        assert resolve_runtime_mode(None, config=config, machine="host-a", permission_mode=permission)[0] == expected
    assert resolve_runtime_mode("full-access", config=config, machine="host-b", permission_mode="full",
                                session_cap="approval-required")[0] == "approval-required"
    prefs = parse_prefs_rows("""| Work | Model | Effort | Note |
|---|---|---|---|
| Rook's build thread | newest Sol | high | Chosen in setup. |
| Build thread subagents | newest Opus | high | Chosen in setup. |
| build | neon | high | Temporary until 2024-01-01 |
| build | sol | medium | Temporary until 2026-01-01 |
| backend | terra:high | high | Legacy |""", date(2025, 1, 1))
    assert [r["family"] for r in prefs] == ["sol", "sol", "opus", "terra"] and prefs[0]["temporary"]
    for text, level in (("soul extra high", "xhigh"), ("small sol", "medium"), ("sol:quick", "medium"),
                        ("fabel max", "max"), ("sol ultra", "ultra"), ("opus ultrathink", "ultrathink")):
        assert parse_model_spec(text, config, data["families"], data["roles"], [])["effort"] == level
    facts["prefs_rows"] = [dict(role="build", family="astra", effort="medium")]
    assert plan(project="sample")["modelSelection"]["model"] == data["families"]["astra"]["id"]
    assert plan(project="sample", model="sol")["modelSelection"]["model"] == sol
    assert plan(project="sample", model="sol")["explicit_model"] is True
    assert plan(project="sample", model="sol")["fallbacks"] == []
    # Explicit unsupported effort must fail cleanly without substituting a lower effort.
    bad_effort = plan(project="sample", model="sol xhigh")
    assert not bad_effort["ok"] and "does not support xhigh effort" in bad_effort["error"], bad_effort
    facts["prefs_rows"] = []
    pick = plan(project="sample", machine="second", role="checker")
    assert pick["fresh_context"] and pick["modelSelection"]["options"] == {"effort": "medium"}
    assert any("medium" in r for r in pick["reasons"])
    assert "not available" in plan(project="sample", machine="second", model="neon")["error"]
    calls = []

    def search(query):
        calls.append(query)
        return {"providers": {"codex": {"enabled": True, "models": ["gpt-6.1-sol", "special-1"]}}}

    facts["search_cb"] = search
    assert plan(project="sample", model="sol six point one")["modelSelection"]["model"] == "gpt-6.1-sol"
    assert plan(project="sample", model="special-1")["modelSelection"]["model"] == "special-1"
    assert plan(project="sample", model="unlisted")["error"] == "I heard unlisted and could not match it."
    assert calls == ["sol", "special-1", "unlisted"]
    facts["target_snapshot"] = {"providers": {"codex": {"enabled": False, "models": []}}}
    assert not plan(project="sample", model="special-1")["ok"]
    facts.update(explicit={"codex": False}, search_cb=None, target_snapshot=snap)
    assert not plan(project="sample", model="sol")["ok"]
    facts.update(explicit={}, target_snapshot=None)
    assert not plan(project="sample", machine="second")["ok"]
    template = (Path(__file__).resolve().parents[1] / "prompts/realtime-brief.md").read_text()
    remote = format_brief(template, kind="launch", words="Do {this}", local="a", machine="b")
    assert "For Rook:" in remote and "Not tested:" in remote and "Do {this}" in remote and "work update" not in remote
    assert "For Rook:" not in format_brief(template, kind="steer", words="Continue")

    # Private rule resolution: synthetic fixture byte-for-byte check across local, remote, worktree, absent, unrelated,
    # and follow-up (steer) paths.
    import tempfile
    synthetic_para = (
        "Never add, lower or change synthetic token caps or synthetic character limits "
        "without explicit approval. Preserve all synthetic fixture context byte for byte."
    )
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        rook_repo = base / "rook"
        (rook_repo / ".git" / "worktrees" / "wt-1").mkdir(parents=True)
        (rook_repo / "AGENTS.md").write_text(
            "# Synthetic Rules\n\n## No unapproved token, context or character limits\n\n"
            "Intro line.\n\n" + synthetic_para + "\n\n## Next section\n\nOther.\n",
            encoding="utf-8",
        )
        worktree = base / "wt-1"
        worktree.mkdir()
        (worktree / ".git").write_text(f"gitdir: {rook_repo / '.git' / 'worktrees' / 'wt-1'}\n", encoding="utf-8")
        empty_rook = base / "empty-rook"
        empty_rook.mkdir()
        other_repo = base / "example"
        other_repo.mkdir()

        # Local and remote Rook launch briefs carry the exact synthetic paragraph byte-for-byte once.
        rook_rules = resolve_project_rules("rook", project_path=str(rook_repo), rook_root=rook_repo)
        assert rook_rules.count(synthetic_para) == 1
        local_brief = format_brief(template, kind="launch", words="Ship fix", local="a", machine="a",
                                   relay="/usr/bin/python /opt/rook/desktop/relay.py", project_rules=rook_rules)
        assert local_brief.startswith("New work on Rook's list:")
        assert local_brief.count(synthetic_para) == 1 and "work update" in local_brief and "Tested:" in local_brief
        remote_brief = format_brief(template, kind="launch", words="Ship fix", local="a", machine="b",
                                    project_rules=rook_rules)
        assert remote_brief.startswith("New work on Rook's list:")
        assert remote_brief.count(synthetic_para) == 1 and "For Rook:" in remote_brief and "work update" not in remote_brief

        # Isolated worktree with no local AGENTS.md resolves back to primary checkout's AGENTS.md.
        wt_rules = resolve_project_rules("rook", project_path=str(worktree), rook_root=empty_rook)
        assert wt_rules.count(synthetic_para) == 1

        # Absent private instructions preserve full context and report the missing source.
        missing_rules = resolve_project_rules("rook", project_path=str(empty_rook), rook_root=empty_rook)
        assert "Preserve all context" in missing_rules and "missing source" in missing_rules
        assert synthetic_para not in missing_rules

        # Unrelated project never receives Rook's private rules even if user words mention "rook".
        other_rules = resolve_project_rules("Example", project_path=str(other_repo), rook_root=rook_repo)
        other_brief = format_brief(template, kind="launch", words="Compare with rook later", local="a", machine="a",
                                   project_rules=other_rules)
        assert synthetic_para not in other_brief and "docs/local/" not in other_brief
        assert '"Deploy" means the project\'s default target' in other_brief

        # Follow-up (steer) carries resolved Rook rules once for Rook, and omits them for unrelated projects.
        rook_steer = format_brief(template, kind="steer", words="Start a new Rook plan",
                                  project_rules=rook_rules, steer_rules=rook_rules)
        assert rook_steer.count(synthetic_para) == 1
        other_steer = format_brief(template, kind="steer", words="Continue rook mention in example")
        assert synthetic_para not in other_steer
    print("Launch resolver: all checks passed.")


if __name__ == "__main__" and sys.argv[1:] == ["--check"]:
    check()
