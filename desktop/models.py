"""Rook's model routing: the catalog shipped in models.toml, the owner's sparse overrides in ~/.config/rook/models.toml,
live T3 Code model reconciliation, and each role's pick among the providers installed here."""
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sys
import threading
import time
import tomllib

import desk
import settings
from settings import CONFIG, atomic_write_text

SHIPPED = Path(__file__).resolve().with_name("models.toml")  # Rook's defaults, updated by releases. Never written.
OWN = desk.LazyPath(lambda: CONFIG.with_name("models.toml"))  # The owner's overrides, key by key.
T3_USERDATA = desk.LazyPath(lambda: Path(os.environ.get("T3CODE_HOME") or Path.home() / ".t3") / "userdata")
LIVE_CACHE = desk.LazyPath(lambda: desk.state_dir() / "rook/t3-models.json")
RELAY = Path(__file__).resolve().with_name("relay.py")
ACP = desk.LazyPath(lambda: Path.home() / ".t3/tools/antigravity-acp")  # T3 Code's own Antigravity bridge, which runs without agy on PATH.
# The roles whose pick must differ from the family of the role that did the work, when another family is here.
DIFFERS = {"checker": "build", "pr_review": "build", "plan_review": "plan_lead"}
EXTRA_EFFORTS = {"claudeAgent": ("ultrathink",), "codex": ("ultra",)}  # Above max, as models.md's voice rules name them.
EFFORT_OPTIONS = ("effort", "reasoningEffort", "thought_level")
LIVE_MODEL_CAP = 12  # Max live T3 model slugs printed per provider in the injected prompt block.
_CACHE_LOCK = threading.Lock()
USAGE = ("Usage: relay.py models | models pick ROLE|FAMILY[:EFFORT] [--for t3|herdr] | models brief | "
         "models table | models alias machine|project|model NAME ALIAS | models set ROLE \"FAMILY:EFFORT,...\"")


def load_with_overrides(own=None):
    """Load the merged catalog plus (pinned_families, explicit_providers) set by the owner's models.toml."""
    data = tomllib.loads(SHIPPED.read_text())
    path = OWN if own is None else own
    try:
        mine = tomllib.loads(path.read_text())
    except FileNotFoundError:
        return data, set(), {}
    except (OSError, ValueError) as error:
        sys.exit(f"{path} is not readable TOML ({error}). Fix it, or remove it to use Rook's defaults.")
    pinned_families = {k for k, v in (mine.get("families") or {}).items() if isinstance(v, dict) and "id" in v}
    explicit_providers = {k: bool(v["available"]) for k, v in (mine.get("providers") or {}).items()
                          if isinstance(v, dict) and "available" in v}
    for table, rows in mine.items():
        if isinstance(rows, dict) and isinstance(data.get(table), dict):
            for key, value in rows.items():
                old = data[table].get(key)
                data[table][key] = {**old, **value} if isinstance(old, dict) and isinstance(value, dict) else value
    return data, pinned_families, explicit_providers


def load(own=None):
    """The shipped catalog with the owner's file merged over it, key by key: a table row the owner gives merges into
    Rook's row, and a role's list replaces Rook's. An unreadable owner file stops the command with its reason."""
    return load_with_overrides(own)[0]


def _safe_json(path):
    try:
        data = json.loads(Path(path).read_text(errors="replace"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _file_stat(path):
    try:
        st = Path(path).stat()
        return (st.st_mtime_ns, st.st_size, st.st_ino)
    except OSError:
        return None


def stat_stamp(own=None, userdata=None, cache=None):
    """Light stat stamp across models.toml, T3 userdata files, and the live cache; zero file reads when unchanged."""
    own_path = OWN if own is None else Path(own)
    t3_dir = T3_USERDATA if userdata is None else Path(userdata)
    cache_path = LIVE_CACHE if cache is None else Path(cache)
    return (
        _file_stat(own_path),
        _file_stat(t3_dir / "server-runtime.json"),
        _file_stat(t3_dir / "model-manifest.json"),
        _file_stat(t3_dir / "settings.json"),
        _file_stat(cache_path),
    )


def _dedupe(items):
    seen, out = set(), []
    for item in items:
        if isinstance(item, str) and item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def read_t3_userdata(userdata=None):
    """Read live non-secret model metadata from T3 Code's local userdata directory, or None when absent."""
    base = T3_USERDATA if userdata is None else Path(userdata)
    runtime = _safe_json(base / "server-runtime.json")
    manifest_doc = _safe_json(base / "model-manifest.json")
    t3_settings = _safe_json(base / "settings.json")
    if runtime is None and manifest_doc is None and t3_settings is None:
        return None
    manifest = manifest_doc.get("manifest") if isinstance((manifest_doc or {}).get("manifest"), dict) else {}
    providers = {}

    def slot(pid):
        return providers.setdefault(pid, {"enabled": None, "models": [], "options": {}})

    # 1. Explicit providerInstances enabled/disabled flags from settings.json.
    instances = (t3_settings or {}).get("providerInstances")
    if isinstance(instances, dict):
        for pid, row in instances.items():
            if isinstance(pid, str) and isinstance(row, dict) and isinstance(row.get("enabled"), bool):
                slot(pid)["enabled"] = row["enabled"]
    # 2. Favorites from settings.json often include newly probed models (e.g. gpt-6.2-sol, gemini-4-neon).
    for fav in (t3_settings or {}).get("favorites") or ():
        if isinstance(fav, dict) and isinstance(fav.get("provider"), str) and isinstance(fav.get("model"), str):
            slot(fav["provider"])["models"].append(fav["model"])
    # 3. Current models from model-manifest.json.
    current_map = manifest.get("currentModels")
    if isinstance(current_map, dict):
        for pid, slugs in current_map.items():
            if isinstance(pid, str) and isinstance(slugs, list):
                slot(pid)["models"].extend(s for s in slugs if isinstance(s, str))
    m_providers = manifest.get("providers")
    if isinstance(m_providers, dict):
        for pid, pinfo in m_providers.items():
            if not isinstance(pid, str) or not isinstance(pinfo, dict):
                continue
            profiles = pinfo.get("profiles") if isinstance(pinfo.get("profiles"), dict) else {}
            for mrow in pinfo.get("models") or ():
                if not isinstance(mrow, dict) or not isinstance(mrow.get("slug"), str):
                    continue
                if mrow.get("status") == "current":
                    slot(pid)["models"].append(mrow["slug"])
                prof = profiles.get(mrow.get("profile")) if isinstance(mrow.get("profile"), str) else None
                descs = ((prof or {}).get("capabilities") or {}).get("optionDescriptors") if isinstance(prof, dict) else None
                if isinstance(descs, list):
                    for desc in descs:
                        if isinstance(desc, dict) and desc.get("id") in EFFORT_OPTIONS:
                            vals = [o["id"] for o in desc.get("options") or ()
                                    if isinstance(o, dict) and isinstance(o.get("id"), str)]
                            if vals:
                                slot(pid)["options"][mrow["slug"]] = {"id": desc["id"], "values": vals}
    for row in providers.values():
        row["models"] = _dedupe(row["models"])
    return {
        "source": "t3-disk",
        "server_version": runtime.get("serverVersion") if isinstance(runtime, dict) else None,
        "started_at": runtime.get("startedAt") if isinstance(runtime, dict) else None,
        "manifest_updated": manifest.get("updatedAt") if isinstance(manifest, dict) else None,
        "providers": providers,
    }


def parse_capabilities(payload, partial=False):
    """Parse an orchestrator_capabilities MCP tool result (dict, JSON string, or MCP content blocks) into a live snapshot.
    When partial=True (e.g. a search-filtered query), empty models without an explicit disabled constraint leave
    enabled=None so callers preserve existing provider state."""
    data = payload
    if isinstance(data, list):
        parts = [b.get("text", "") for b in data if isinstance(b, dict) and b.get("type") == "text"]
        data = "\n".join(parts)
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            return None
    if not isinstance(data, dict) or not isinstance(data.get("providers"), list):
        return None
    providers = {}
    for prow in data["providers"]:
        if not isinstance(prow, dict):
            continue
        pid = prow.get("providerInstanceId") or prow.get("driverKind")
        if not isinstance(pid, str) or not pid:
            continue
        constraints = [str(c).lower() for c in (prow.get("constraints") or ())]
        explicit_disabled = any("disabled" in c for c in constraints)
        models_out, options_out = [], {}
        for mrow in prow.get("models") or ():
            if not isinstance(mrow, dict) or not isinstance(mrow.get("id"), str):
                continue
            mid = mrow["id"]
            models_out.append(mid)
            for opt in mrow.get("options") or ():
                if isinstance(opt, dict) and opt.get("id") in EFFORT_OPTIONS and isinstance(opt.get("values"), list):
                    vals = [str(v) for v in opt["values"] if isinstance(v, str)]
                    if vals:
                        options_out[mid] = {"id": opt["id"], "values": vals}
        if partial:
            enabled = False if explicit_disabled else (True if models_out else None)
        else:
            disabled = explicit_disabled or (prow.get("canRunChildTask") is False and not prow.get("models"))
            enabled = not disabled
        providers[pid] = {
            "enabled": enabled,
            "models": _dedupe(models_out),
            "options": options_out,
        }
    return {"source": "t3-mcp", "providers": providers} if providers else None


def load_live_cache(path=None):
    """Load the persisted live T3 models cache, returning {'machines': {...}}."""
    doc = _safe_json(LIVE_CACHE if path is None else path)
    if not doc or not isinstance(doc.get("machines"), dict):
        return {"machines": {}}
    return doc


def save_live_cache(cache, path=None):
    """Atomically write the live T3 models cache with 0600 permissions."""
    target = LIVE_CACHE if path is None else Path(path)
    atomic_write_text(target, json.dumps(cache, indent=2, sort_keys=True) + "\n")


def merge_t3_snapshots(disk_snap, mcp_snap):
    """Merge an on-disk T3 userdata snapshot with a live orchestrator_capabilities MCP snapshot (MCP wins when fresh)."""
    if not disk_snap and not mcp_snap:
        return None
    if not mcp_snap:
        return disk_snap
    if not disk_snap:
        return mcp_snap
    # If T3's server version changed since the MCP snapshot was captured, prefer fresh disk metadata for new models
    # while keeping MCP's probed models until the next orchestrator_capabilities call.
    disk_ver = disk_snap.get("server_version")
    mcp_ver = mcp_snap.get("server_version")
    stale_mcp = bool(disk_ver and mcp_ver and disk_ver != mcp_ver)
    providers = {}
    all_pids = _dedupe([*(mcp_snap.get("providers") or ()), *(disk_snap.get("providers") or ())])
    for pid in all_pids:
        m = (mcp_snap.get("providers") or {}).get(pid) or {}
        d = (disk_snap.get("providers") or {}).get(pid) or {}
        if stale_mcp:
            enabled = d.get("enabled") if d.get("enabled") is not None else m.get("enabled")
            models_list = _dedupe([*(d.get("models") or ()), *(m.get("models") or ())])
        else:
            enabled = m.get("enabled") if m.get("enabled") is not None else d.get("enabled")
            models_list = _dedupe([*(m.get("models") or ()), *(d.get("models") or ())])
        options = {**(d.get("options") or {}), **(m.get("options") or {})}
        providers[pid] = {"enabled": enabled, "models": models_list, "options": options}
    return {
        "source": "t3-mcp+disk",
        "server_version": disk_ver or mcp_ver,
        "started_at": disk_snap.get("started_at") or mcp_snap.get("started_at"),
        "manifest_updated": disk_snap.get("manifest_updated"),
        "providers": providers,
    }


def _family_prefix(slug, family):
    """Extract the leading vendor prefix (e.g. 'claude', 'gpt', 'gemini') from a family's catalog slug."""
    m = re.match(rf"^([a-z]+)-(?:{re.escape(family)}-\d|\d)", slug.lower())
    return m.group(1) if m else slug.lower().split("-", 1)[0]


def _family_version(slug, family, prefix):
    """Return numeric version tuple (major, minor) if slug cleanly names <prefix>-<ver>-<family> or <prefix>-<family>-<ver>."""
    low = slug.lower()
    fam = re.escape(family.lower())
    pre = re.escape(prefix.lower())
    # Style A: gpt-6.3-astra, gpt-6-luna, gemini-4-neon, gemini-4.5-neon
    m = re.fullmatch(rf"{pre}-(\d+)(?:[.-](\d+))?-{fam}", low)
    if m:
        return (int(m.group(1)), int(m.group(2) or 0))
    # Style B: claude-opus-5-5, claude-fable-5-2, claude-opus-5
    m = re.fullmatch(rf"{pre}-{fam}-(\d+)(?:[.-](\d+))?", low)
    if m:
        return (int(m.group(1)), int(m.group(2) or 0))
    return None


def _spoken_version(family, ver):
    """Format an auto-upgraded spoken label such as 'Astra 6.4' or 'Opus 5.6'."""
    name = family[0].upper() + family[1:]
    return f"{name} {ver[0]}.{ver[1]}" if ver[1] else f"{name} {ver[0]}"


def reconcile(data, live_by_machine=None, pinned_families=(), explicit_providers=None, which=shutil.which, acp=None):
    """Reconcile models.toml against live T3 provider/model snapshots across local and linked machines.
    Returns (reconciled_data, available_providers, meta)."""
    explicit_providers = explicit_providers or {}
    rec = {
        "families": {k: dict(v) for k, v in data["families"].items()},
        "providers": {k: dict(v) for k, v in data["providers"].items()},
        "roles": {k: list(v) for k, v in data["roles"].items()},
    }
    have = set(available(rec, which=which, acp=acp))
    snaps = {m: s for m, s in (live_by_machine or {}).items() if isinstance(s, dict) and s.get("providers")}
    t3_live = bool(snaps)
    # Aggregate live providers and models across all reporting T3 machines.
    live_models = {}
    live_options = {}
    enabled_seen = {}  # pid -> set of bools across machines
    per_machine_models = {}
    versions = {}
    for machine, snap in snaps.items():
        if ver := snap.get("server_version"):
            versions[machine] = ver
        pm = {}
        for pid, prow in (snap.get("providers") or {}).items():
            if not isinstance(prow, dict):
                continue
            en = prow.get("enabled")
            if en is not None:
                enabled_seen.setdefault(pid, set()).add(bool(en))
            if en is False:
                continue
            ms = _dedupe(prow.get("models") or ())
            if ms:
                pm[pid] = ms
                live_models[pid] = _dedupe([*live_models.get(pid, ()), *ms])
            for mid, opt in (prow.get("options") or {}).items():
                if isinstance(opt, dict) and opt.get("id") and opt.get("values"):
                    live_options.setdefault(pid, {})[mid] = opt
        per_machine_models[machine] = pm
    # Reconcile provider availability: live T3 enabled/disabled wins unless the owner explicitly pinned available in models.toml.
    for pid in rec["providers"]:
        if pid in explicit_providers:
            continue
        flags = enabled_seen.get(pid, set())
        if True in flags or live_models.get(pid):
            have.add(pid)
        elif flags == {False}:
            have.discard(pid)
    # Auto-upgrade unpinned family slugs when live T3 exposes a strictly newer version of the same family.
    upgraded = {}
    for fam, row in rec["families"].items():
        if fam in pinned_families:
            continue
        pid = row["provider"]
        prefix = _family_prefix(row["id"], fam)
        cur_ver = _family_version(row["id"], fam, prefix)
        if cur_ver is None:
            continue
        best_ver, best_slug = cur_ver, row["id"]
        for slug in live_models.get(pid, ()):
            ver = _family_version(slug, fam, prefix)
            if ver is not None and ver > best_ver:
                best_ver, best_slug = ver, slug
        if best_slug != row["id"]:
            upgraded[fam] = (row["id"], best_slug)
            row["id"] = best_slug
            row["spoken"] = _spoken_version(fam, best_ver)
    # Detect meaningful per-machine model differences only when 2+ machines report.
    machine_diffs = {}
    if len(per_machine_models) >= 2:
        union_by_pid = {pid: set(ms) for pid, ms in live_models.items()}
        for machine, pm in per_machine_models.items():
            missing = []
            for pid, all_ms in union_by_pid.items():
                if pid not in rec["providers"]:
                    continue
                have_m = set(pm.get(pid, ()))
                diff = [m for m in live_models[pid] if m not in have_m and m in {r["id"] for r in rec["families"].values()}]
                if diff:
                    missing.extend(diff)
            if missing:
                machine_diffs[machine] = missing
    meta = {
        "t3_live": t3_live,
        "machines": list(snaps),
        "versions": versions,
        "live_models": live_models,
        "live_options": live_options,
        "upgraded": upgraded,
        "machine_diffs": machine_diffs,
    }
    return rec, have, meta


def canonical_snapshot(data, have, meta):
    """Canonical JSON-safe snapshot used to detect real model/role/T3 catalog changes between turns."""
    roles = {}
    for role in data["roles"]:
        chosen = resolve(data, role, have)
        roles[role] = ([chosen["provider"], chosen["id"], chosen["effort"], chosen["fresh_context"]]
                       if chosen else None)
    families = {fam: [row["provider"], row["id"], row["spoken"]] for fam, row in data["families"].items()}
    live = {pid: list(ms[:LIVE_MODEL_CAP]) for pid, ms in sorted((meta.get("live_models") or {}).items())}
    return {
        "t3_live": bool(meta.get("t3_live")),
        "versions": dict(sorted((meta.get("versions") or {}).items())),
        "roles": roles,
        "families": families,
        "live_models": live,
    }


def render_prompt_table(data=None, live_by_machine=None, own=None, updated=False, which=shutil.which, acp=None):
    """Render the compact zero-lookup model table block for Rook's prompt. Returns (snapshot, block_text)."""
    if data is None:
        raw, pinned, explicit = load_with_overrides(own)
    else:
        raw, pinned, explicit = data, set(), {}
    rec, have, meta = reconcile(raw, live_by_machine, pinned, explicit, which=which, acp=acp)
    snap = canonical_snapshot(rec, have, meta)
    vers = _dedupe(meta["versions"].values())
    if meta["t3_live"]:
        ver_note = f"T3 {', '.join(f'v{v}' for v in vers)} + models.toml" if vers else "live T3 + models.toml"
        header = (f"Live T3 model table ({ver_note}; use directly for t3_thread_launch with zero lookup calls — "
                  "skip read_file models.md and relay.py models pick unless a requested model/version is missing):")
    else:
        header = ("Model table (T3 unreachable; using models.toml defaults — use directly for t3_thread_launch with "
                  "zero lookup calls unless a requested model/version is missing):")
    if updated:
        header = "Updated " + header[0].lower() + header[1:]

    # Group roles with identical resolved picks to keep the table super compact.
    groups = []
    group_map = {}
    for role in rec["roles"]:
        chosen = resolve(rec, role, have)
        if chosen is None:
            key = ("none", None, None, None, None, None)
        else:
            sel_json = json.dumps(selection(chosen), separators=(",", ":"))
            next_txt = said(chosen["next"]) if chosen["next"] else ""
            diff_tag = f"differs from {DIFFERS[role]}" if role in DIFFERS else ""
            key = (sel_json, said(chosen), chosen["fresh_context"], next_txt, chosen.get("note") or "", diff_tag)
        if key not in group_map:
            group_map[key] = [role]
            groups.append((key, group_map[key]))
        else:
            group_map[key].append(role)

    lines = [header, "--- Live model table ---", "Roles (copy modelSelection JSON into t3_thread_launch):"]
    for key, roles in groups:
        role_names = ", ".join(roles)
        if key[0] == "none":
            lines.append(f"- {role_names}: unavailable (no enabled provider)")
            continue
        sel_json, spoken_eff, fresh, next_txt, note, diff_tag = key
        extras = []
        if diff_tag:
            extras.append(diff_tag)
        if fresh:
            extras.append("fresh context")
        if note:
            extras.append(note.split(";", 1)[0].strip())
        if next_txt:
            extras.append(f"next: {next_txt}")
        suffix = f" ({'; '.join(extras)})" if extras else ""
        lines.append(f"- {role_names}: {spoken_eff} -> {sel_json}{suffix}")

    lines.append("Families (swap effort value for low/medium/high/xhigh/max; voice defaults: none=high, quick/small=medium):")
    for pid, prow in rec["providers"].items():
        if pid not in have:
            continue
        fams = []
        for fam, frow in rec["families"].items():
            if frow["provider"] != pid:
                continue
            cap = f" [max:{frow['max_effort']}]" if frow.get("max_effort") else ""
            fams.append(f"{fam}={frow['id']}{cap}")
        if fams:
            all_lvls = [*settings.EFFORTS, *EXTRA_EFFORTS.get(pid, ())]
            max_idx = max(all_lvls.index(efforts(rec, fam)[-1]) for fam, frow in rec["families"].items()
                          if frow["provider"] == pid)
            lines.append(f"- {pid} ({prow['option']}: {all_lvls[0]}..{all_lvls[max_idx]}): {', '.join(fams)}")

    if meta["live_models"]:
        parts = []
        for pid in (*rec["providers"], *(p for p in meta["live_models"] if p not in rec["providers"])):
            ms = meta["live_models"].get(pid)
            if not ms:
                continue
            shown = ms[:LIVE_MODEL_CAP]
            more = f" +{len(ms) - len(shown)} more" if len(ms) > len(shown) else ""
            parts.append(f"{pid}=[{', '.join(shown)}{more}]")
        if parts:
            where = f" ({', '.join(meta['machines'])})" if meta["machines"] else ""
            lines.append(f"Live T3 models{where}: {'; '.join(parts)}")
    if meta["machine_diffs"]:
        diffs = "; ".join(f"{m} lacks {', '.join(ms)}" for m, ms in sorted(meta["machine_diffs"].items()))
        lines.append(f"Per-machine notes: {diffs}")
    lines.append("Voice aliases: Codex/GPT=sol, Claude=opus; Pi=provider \"pi\" only when named.")
    lines.append("--- End of live model table ---")
    return snap, "\n".join(lines)


def render_table_delta(before, after, table_text):
    """Return a compact turn change-note when the live model snapshot changed mid-session, else ''."""
    if before == after:
        return ""
    changes = []
    if before and before.get("versions") != after.get("versions") and after.get("versions"):
        vers = ", ".join(f"{m}=v{v}" for m, v in sorted(after["versions"].items()))
        changes.append(f"T3 version {vers}")
    if before:
        for fam, row in after.get("families", {}).items():
            old = before.get("families", {}).get(fam)
            if old and old[1] != row[1]:
                changes.append(f"upgraded {fam} {old[1]} -> {row[1]}")
        added, removed = [], []
        all_pids = sorted(set(before.get("live_models", {})) | set(after.get("live_models", {})))
        for pid in all_pids:
            old_m = set(before.get("live_models", {}).get(pid, ()))
            new_m = set(after.get("live_models", {}).get(pid, ()))
            if inc := sorted(new_m - old_m):
                added.append(f"{pid}: {', '.join(inc[:4])}" + (f" (+{len(inc) - 4})" if len(inc) > 4 else ""))
            if dec := sorted(old_m - new_m):
                removed.append(f"{pid}: {', '.join(dec[:4])}" + (f" (+{len(dec) - 4})" if len(dec) > 4 else ""))
        if added:
            changes.append("added " + "; ".join(added))
        if removed:
            changes.append("removed " + "; ".join(removed))
        role_diff = [r for r in after.get("roles", {}) if before.get("roles", {}).get(r) != after["roles"][r]]
        if role_diff and not any(c.startswith("upgraded ") for c in changes):
            changes.append("roles changed: " + ", ".join(role_diff[:5]))
    summary_line = ("Live T3 model table changed (" + "; ".join(changes) + "). Use this updated table from now on."
                    if changes else "Live T3 model table updated. Use this updated table from now on.")
    return f"{summary_line}\n{table_text}"


def collect_local_live(userdata=None, cache_path=None, local_name="local"):
    """Build {machine: merged_snapshot} from local T3 userdata and the persisted live cache."""
    cache = load_live_cache(cache_path)
    out = {}
    for machine, entry in (cache.get("machines") or {}).items():
        if isinstance(entry, dict) and entry.get("providers"):
            out[machine] = entry
    disk = read_t3_userdata(userdata)
    if disk is not None:
        out[local_name] = merge_t3_snapshots(disk, out.get(local_name))
    return out


def record_capabilities(payload, machine="local", environment_id="", server_version=None, cache_path=None, partial=False):
    """Parse an orchestrator_capabilities payload and persist it into the live T3 cache. Returns True if cached.
    When partial=True (filtered via search=...), union returned models/options into existing providers instead of
    replacing the machine's provider dict."""
    parsed = parse_capabilities(payload, partial=partial)
    if not parsed:
        return False
    with _CACHE_LOCK:
        cache = load_live_cache(cache_path)
        existing = cache["machines"].get(machine) if isinstance(cache["machines"].get(machine), dict) else {}
        if partial:
            providers = {
                pid: {
                    "enabled": prow.get("enabled"),
                    "models": list(prow.get("models") or ()),
                    "options": dict(prow.get("options") or {}),
                }
                for pid, prow in (existing.get("providers") or {}).items()
                if isinstance(prow, dict)
            }
            for pid, prow in parsed["providers"].items():
                cur = providers.get(pid)
                if cur is not None:
                    en = prow.get("enabled")
                    providers[pid] = {
                        "enabled": cur.get("enabled") if en is None else en,
                        "models": _dedupe([*(cur.get("models") or ()), *(prow.get("models") or ())]),
                        "options": {**(cur.get("options") or {}), **(prow.get("options") or {})},
                    }
                elif prow.get("models") or prow.get("enabled") is not None:
                    providers[pid] = {
                        "enabled": True if prow.get("enabled") is None else prow["enabled"],
                        "models": list(prow.get("models") or ()),
                        "options": dict(prow.get("options") or {}),
                    }
            if not providers:
                return False
            prev_src = str(existing.get("source") or "")
            source = "t3-mcp+disk" if prev_src == "t3-disk" else (prev_src if "t3-mcp" in prev_src else "t3-mcp")
        else:
            providers = parsed["providers"]
            source = "t3-mcp"
        cache["machines"][machine] = {
            **existing,
            "environment_id": environment_id or existing.get("environment_id", ""),
            "server_version": server_version or existing.get("server_version"),
            "updated_at": round(time.time(), 1),
            "source": source,
            "providers": providers,
        }
        save_live_cache(cache, cache_path)
    return True


def merge_probed_machines(probed, cache_path=None):
    """Merge freshly probed {machine: (disk_snapshot, environment_id)} into the latest live cache under lock.
    Returns the sorted list of cached machines if the cache changed, else []."""
    with _CACHE_LOCK:
        cache = load_live_cache(cache_path)
        before = {m: {k: v for k, v in e.items() if k != "updated_at"}
                  for m, e in (cache.get("machines") or {}).items() if isinstance(e, dict)}
        updated = dict(cache.get("machines") or {})
        for name, (disk_snap, env_id) in (probed or {}).items():
            if disk_snap is None:
                continue
            prev = updated.get(name) if isinstance(updated.get(name), dict) else None
            prev_mcp = prev if prev and "t3-mcp" in str(prev.get("source") or "") else None
            merged = merge_t3_snapshots(disk_snap, prev_mcp)
            if merged:
                updated[name] = {
                    **merged,
                    "environment_id": env_id or (prev.get("environment_id", "") if prev else ""),
                    "updated_at": round(time.time(), 1),
                }
        after = {m: {k: v for k, v in e.items() if k != "updated_at"}
                 for m, e in updated.items() if isinstance(e, dict)}
        if after == before:
            return []
        save_live_cache({"machines": updated}, cache_path)
        return sorted(updated)


def available(data, which=shutil.which, acp=None):
    """The providers that run here: an explicit available = true or false decides, else the provider's CLI on PATH,
    or for Antigravity T3 Code's own bridge."""
    bridge = ACP if acp is None else acp
    return {name for name, row in data["providers"].items()
            if row.get("available", bool(which(row["cli"])) or name == "antigravity" and bridge.exists())}


def efforts(data, family):
    """The effort levels a family takes: Rook's scale and its provider's extra level, up to the family's max_effort."""
    row = data["families"][family]
    levels = [*settings.EFFORTS, *EXTRA_EFFORTS.get(row["provider"], ())]
    top = row.get("max_effort")
    return levels[:levels.index(top) + 1] if top in levels else levels


def candidate(data, text):
    """One "family[:effort]" as (family, effort), with high as the default effort. Raise ValueError with the reason."""
    family, _, effort = text.strip().lower().partition(":")
    if family not in data["families"]:
        raise ValueError(f"{family or text!r} is not a model family or role. Families: {', '.join(data['families'])}. "
                         f"Roles: {', '.join(data['roles'])}.")
    effort = effort or "high"
    if effort not in efforts(data, family):
        raise ValueError(f"{data['families'][family]['spoken']} takes the efforts {', '.join(efforts(data, family))}, "
                         f"not {effort}.")
    return family, effort


def pick(data, family, effort, fresh=False, following=None):
    """Everything a launch needs for one family at one effort."""
    row = data["families"][family]
    provider = data["providers"][row["provider"]]
    return {"family": family, "effort": effort, "provider": row["provider"], "id": row["id"], "spoken": row["spoken"],
            "option": provider["option"], "herdr": provider["herdr"], "note": row.get("note"), "fresh_context": fresh,
            "next": following}


def candidates(data, role, have):
    """A role's candidates whose provider runs here, in order, as (family, effort)."""
    found = [candidate(data, text) for text in data["roles"][role]]
    return [c for c in found if data["families"][c[0]]["provider"] in have]


def resolve(data, role, have, against=None):
    """A role's pick: its first candidate here. A differs role takes the first whose family did not do the work
    (against, else the pick of the role it differs from), or the first in a fresh context when none differs. None when
    no provider here runs the role. next is the following candidate, for a launch that fails."""
    found = candidates(data, role, have)
    if not found:
        return None
    if role in DIFFERS:
        base = against or (resolve(data, DIFFERS[role], have) or {}).get("family")
        other = [c for c in found if c[0] != base]
        if not other:
            return pick(data, *found[0], fresh=True)
        found = other
    return pick(data, *found[0], following=pick(data, *found[1]) if len(found) > 1 else None)


def lookup(data, text, have):
    """A role's pick, or a family's, from "role|family[:effort]". Raise ValueError with the reason."""
    name, _, effort = text.strip().lower().partition(":")
    if name not in data["roles"]:
        return pick(data, *candidate(data, text))
    chosen = resolve(data, name, have)
    if chosen is None:
        raise ValueError(f"No provider installed here runs {name}. Its models are {', '.join(data['roles'][name])}.")
    if effort:
        chosen["effort"] = candidate(data, f"{chosen['family']}:{effort}")[1]
    return chosen


def said(chosen):
    """A pick as a person says it, such as "Opus 5.5 high"."""
    return f"{chosen['spoken']} {chosen['effort']}"


def selection(chosen):
    """T3's modelSelection for a pick (t3_thread_launch expects options as an object)."""
    return {"instanceId": chosen["provider"], "model": chosen["id"],
            "options": {chosen["option"]: chosen["effort"]}}


def pick_lines(chosen, where=None):
    """The lines a launch copies: the model, then T3's modelSelection and t3 flags, Herdr's flags, and the fallback."""
    lines = [f"Model: {said(chosen)}" + (", in a fresh context, since no other model here differs from the one that "
                                         "did the work" if chosen["fresh_context"] else "")
             + (f". Note: {chosen['spoken']} is {chosen['note']}" if chosen["note"] else "") + "."]
    if where in (None, "t3"):
        lines += [f"modelSelection: {json.dumps(selection(chosen))}",
                  f"t3: --provider {chosen['provider']} --model {chosen['id']} --option {chosen['option']}={chosen['effort']}"]
    if where in (None, "herdr"):
        lines.append(f"herdr: --kind {chosen['herdr']} --model {chosen['id']} --effort {chosen['effort']}")
    if chosen["next"]:
        lines.append(f"Next if it fails: {said(chosen['next'])}.")
    return lines


def render_brief_block(data=None, have=None):
    """The compact model routing block stamped into a new starter's brief, from this machine's providers. A differs
    role gives its ordered candidates with the rule in words, so a thread never checks its own work."""
    data = load() if data is None else data
    have = available(data) if have is None else have

    def name(role, **kwargs):
        chosen = resolve(data, role, have, **kwargs)
        return ("a fresh-context " if chosen["fresh_context"] else "") + said(chosen) if chosen else "none installed here"

    def first_of(role):
        found = [pick(data, *c) for c in candidates(data, role, have)]
        if not found:
            return "none installed here"
        if len({c["family"] for c in found}) == 1:
            return f"{said(found[0])}, in a fresh context that did not see the work"
        return f"first of {', '.join(said(c) for c in found)} that did not do the work"

    singles = []
    for pair in ((("build", "Build"), ("design_ui", "UI design")), (("design_3d", "3D design"),),
                 (("backend", "Backend with no AI in it"),), (("writing", "Writing"), ("ml", "machine learning")),
                 (("bulk", "Bulk fixes"), ("research", "research")), (("research_swarm", "Research swarms"),)):
        picks = [name(role) for role, _ in pair]
        if len(set(picks)) == 1:
            singles.append(f"{' and '.join(label for _, label in pair)}: {picks[0]}.")
        else:
            singles += [f"{label[0].upper() + label[1:]}: {chosen}." for (_, label), chosen in zip(pair, picks)]
    lead = resolve(data, "plan_lead", have)
    lines = ["## Model routing", "",
             "Rook's routes for the models installed on this machine, for your subagents and any thread you start. "
             "A model the owner names for one run wins.",
             " ".join(singles),
             f"Post-work checker: {first_of('checker')}.",
             f"Pre-PR review: {first_of('pr_review')}.",
             f"Planning: {name('plan_lead')} writes the plan, {name('plan_review', against=lead and lead['family'])} "
             f"reviews and adds notes, {lead['spoken'] if lead else 'the plan lead'} settles consensus and finalizes, "
             f"{name('build')} orchestrates implementation."]
    if {data["families"]["opus"]["provider"], data["families"]["neon"]["provider"]} <= have:
        lines.append(f"Work that mixes Opus and Neon: {name('orchestrate_mixed')} may coordinate both from above.")
    lines.append(f"Run `{sys.executable} {RELAY} models brief` anytime to refresh these routes after a Rook update.")
    return "\n".join(lines)


def summary(data, have):
    """Every role's pick here, the cost notes, and how to change a role."""
    lines = [f"Providers here: {', '.join(p for p in data['providers'] if p in have) or 'none'}."]
    for role in data["roles"]:
        chosen = resolve(data, role, have)
        lines.append(f"{role}: " + ((said(chosen) + (", in a fresh context" if chosen["fresh_context"] else ""))
                                    if chosen else "no installed provider runs it") + ".")
    lines += [f"{row['spoken']} is {row['note']}." for row in data["families"].values() if row.get("note")]
    lines.append(f"Change a role with relay.py models set ROLE \"family:effort,...\", or edit {OWN}.")
    return "\n".join(lines)


def add_rows(rows, own=None, *, dry_run=False):
    """Add missing keys under tuple paths. Preserve the original text and verify the entire result."""
    path = OWN if own is None else own
    text = path.read_text() if path.exists() else ""
    expected = tomllib.loads(text)
    changes = []

    def quote(key):
        return key if re.fullmatch(r"[A-Za-z0-9_]+", key) else json.dumps(key, ensure_ascii=False)

    for parts, fields in rows.items():
        table = expected
        for part in parts[:-1]:
            table = table.setdefault(part, {})
        missing = parts[-1] not in table
        target = table.setdefault(parts[-1], {})
        header = ".".join(map(quote, parts))
        additions = {k: v for k, v in fields.items() if k not in target}
        aliases = [a for a in fields.get("aliases", []) if a not in target.get("aliases", [])] if parts[0] in (
            "machines", "projects") else []
        extend = aliases and "aliases" in target
        if not (missing or additions or extend):
            continue
        # Parse headers so quoted names and dots refer to the same keys as the user's file.
        at = None
        for line in re.finditer(r"(?m)^[ \t]*\[.+\][ \t]*(?:#.*)?$", text):
            try:
                parsed = tomllib.loads(line.group())
            except ValueError:
                continue
            for part in parts:
                parsed = parsed.get(part) if isinstance(parsed, dict) else None
            if parsed == {}:
                at = line.end()
                break
        if at is None:
            text += ("\n" if text.endswith("\n") else "\n\n") if text else ""
            text += f"[{header}]"
            at = len(text)
        if extend:
            found = re.search(r'(?m)^[ \t]*(?:aliases|"aliases"|\'aliases\')[ \t]*=[ \t]*\[', text[at:])
            if not found:
                raise ValueError(f"Cannot extend aliases in {header} safely.")
            pos = at + found.end()
            text = text[:pos] + json.dumps(aliases, ensure_ascii=False)[1:-1] + ", " + text[pos:]
            target["aliases"] = aliases + target["aliases"]
        target.update(additions)
        lines = "".join(f"\n{quote(k)} = {json.dumps(v, ensure_ascii=False)}" for k, v in additions.items())
        text = text[:at] + lines + text[at:]
        if not text.endswith("\n"):
            text += "\n"
        changes.append(f"[{header}]" + lines)
    if tomllib.loads(text) != expected:
        raise ValueError("Rook could not preserve the existing model settings.")
    if changes and not dry_run:
        atomic_write_text(path, text)
    return changes


def save_alias(kind, name, alias):
    data = load()
    alias = alias.strip().casefold()
    if not alias or not name.strip():
        sys.exit(USAGE)
    if kind == "model":
        name = name.casefold()
        if name not in data["families"]:
            sys.exit(f"I could not match the model family {name}.")
        if (alias in data["roles"] or alias in data["families"] and alias != name
                or alias in data["aliases"] and data["aliases"][alias] != name):
            sys.exit(f"The alias {alias} already names another model.")
        rows = {("aliases",): {alias: name}}
    elif kind in ("machine", "project"):
        section = kind + "s"
        for key, row in data[section].items():
            if key != name and alias in [v.casefold() for v in (key, *row.get("aliases", []))]:
                sys.exit(f"The alias {alias} already names {key}.")
        rows = {(section, name): {"aliases": [alias]}}
    else:
        sys.exit(USAGE)
    try:
        add_rows(rows)
    except (ValueError, OSError) as error:
        sys.exit(str(error))
    print(f"Rook knows {alias} as {name}.")


def set_role(role, value, own=None):
    """Save one role's candidates in the owner's file. Only that role's one-line list under [roles] changes, or the
    line is added; comments and every other line stay. The new file must parse to exactly the old one with that role
    changed, or nothing is written. Return one line."""
    path = OWN if own is None else own
    data = load(path)
    if role not in data["roles"]:
        sys.exit(f"{role!r} is not a role. Roles: {', '.join(data['roles'])}.")
    try:
        picks = [candidate(data, part) for part in value.split(",") if part.strip()]
    except ValueError as error:
        sys.exit(f"{error} Nothing changed.")
    if not picks:
        sys.exit("Give at least one family:effort, such as \"sol:high,opus:high\".")
    items = [f"{family}:{effort}" for family, effort in picks]
    text = path.read_text() if path.exists() else ""
    before = tomllib.loads(text)
    line = f"{role} = {json.dumps(items)}"
    lines = text.splitlines()
    start = next((i for i, row in enumerate(lines) if re.fullmatch(r"\s*\[roles\]\s*(#.*)?", row)), None)
    if start is None:
        new = text.rstrip("\n") + ("\n\n" if text.strip() else "") + f"[roles]\n{line}\n"
    else:
        end = next((i for i in range(start + 1, len(lines)) if re.match(r"\s*\[", lines[i])), len(lines))
        at = next((i for i in range(start + 1, end) if re.match(rf"\s*{re.escape(role)}\s*=", lines[i])), None)
        if at is None:
            lines.insert(max(i for i in range(start, end) if lines[i].strip()) + 1, line)
        else:
            kept = re.fullmatch(rf"\s*{re.escape(role)}\s*=\s*\[[^\]]*\]\s*(#.*)?", lines[at])
            if not kept:
                sys.exit(f"{role} in {path} is not a one-line list, so Rook changed nothing. Edit that line yourself.")
            lines[at] = line + (f"  {kept.group(1)}" if kept.group(1) else "")
        new = "\n".join(lines) + "\n"
    try:
        after = tomllib.loads(new)
    except ValueError:
        after = None
    if after != {**before, "roles": {**before.get("roles", {}), role: items}}:
        sys.exit(f"Rook could not change {role} in {path} without touching another key, so it changed nothing. "
                 "Edit the file yourself.")
    atomic_write_text(path, new)
    return f"Saved {role}: {', '.join(said(pick(data, *p)) for p in picks)}, in {path}. New threads use it from now on."


def command(argv):
    """relay.py models: the summary, a pick, the brief block, or a saved role."""
    if argv[:1] == ["alias"]:
        if len(argv) != 4:
            sys.exit(USAGE)
        return save_alias(*argv[1:])
    if argv[:1] == ["set"]:
        if len(argv) != 3:
            sys.exit(USAGE)
        print(set_role(argv[1], argv[2]))
        return
    data = load()
    have = available(data)
    if not argv:
        print(summary(data, have))
    elif argv == ["brief"]:
        print(render_brief_block(data, have))
    elif argv == ["table"]:
        _, block = render_prompt_table(live_by_machine=collect_local_live(
            local_name=socket.gethostname().split(".")[0] or "local"))
        print(block)
    elif argv[:1] == ["pick"]:
        args, where = argv[1:], None
        if "--for" in args:
            at = args.index("--for")
            where, args = (args[at + 1] if at + 1 < len(args) else ""), args[:at] + args[at + 2:]
        if len(args) != 1 or where not in (None, "t3", "herdr"):
            sys.exit(USAGE)
        try:
            print("\n".join(pick_lines(lookup(data, args[0], have), where)))
        except ValueError as error:
            sys.exit(str(error))
    else:
        sys.exit(USAGE)


def check():
    """Self-check the routing on the shipped catalog in five provider setups, the pick, the brief block, the
    comment-safe set, and available = false, in a scratch folder only."""
    import tempfile
    data = load(Path("/nonexistent/models.toml"))
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "models.toml"
        path.write_text('[launch.standing] # keep\nbuild = "Custom"\n[machines."a.b-c d"]\naliases = ["first"] # note\n')
        rows = {("machines", "a.b-c d"): {"aliases": ["second"], "t3_label": "a"},
                ("launch",): {"research_project": "Research"}, ("projects", "x.y"): {}}
        assert add_rows(rows, path, dry_run=True) and "second" not in path.read_text()
        assert add_rows(rows, path) and not add_rows(rows, path)
        merged = load(path)
        assert merged["launch"]["standing"]["build"] == "Custom" and "designer" in merged["launch"]["standing"]
        assert merged["machines"]["a.b-c d"]["aliases"] == ["second", "first"]
        assert "# keep" in path.read_text() and "# note" in path.read_text()
        assert not add_rows({("launch",): {"research_project": "Other"}}, path)
        path.write_text("[broken")
        try:
            add_rows(rows, path)
            raise AssertionError("Invalid TOML accepted")
        except ValueError:
            assert path.read_text() == "[broken"
    every = {"claudeAgent", "codex", "antigravity"}

    def got(have, role, **kwargs):
        chosen = resolve(data, role, have, **kwargs)
        return chosen and (chosen["family"], chosen["effort"]) + (("fresh",) if chosen["fresh_context"] else ())

    setups = {
        "all three": (every, {"build": "opus", "lead": "opus", "designer": "opus", "architect": "neon",
                              "writing": "neon", "ml": "neon", "backend": "sol", "checker": "neon", "pr_review": "neon",
                              "plan_lead": "fable", "plan_review": "astra", "bulk": "terra", "research": "terra",
                              "research_swarm": ("luna", "max")}),
        "Claude and Codex": ({"claudeAgent", "codex"}, {"build": "opus", "lead": "opus", "architect": "opus",
                                                         "designer": "opus", "backend": "sol", "checker": "sol",
                                                         "pr_review": "astra", "plan_lead": "fable", "plan_review": "astra",
                                                         "bulk": "terra", "research": "terra",
                                                         "research_swarm": ("luna", "max")}),
        "Codex only": ({"codex"}, {"build": "sol", "lead": "sol", "backend": "sol", "writing": "sol", "ml": "sol",
                                   "design_3d": "astra", "designer": "astra", "architect": "astra", "plan_lead": "astra",
                                   "plan_review": "sol", "checker": "terra", "pr_review": "astra", "bulk": "terra",
                                   "research": "terra", "research_swarm": ("luna", "max")}),
        "Claude only": ({"claudeAgent"}, {"build": "opus", "lead": "opus", "architect": "opus", "designer": "opus",
                                          "backend": "opus", "plan_lead": "fable", "plan_review": "opus",
                                          "checker": ("opus", "high", "fresh"), "pr_review": ("opus", "high", "fresh"),
                                          "bulk": "sonnet", "research": "sonnet", "research_swarm": "sonnet"}),
        "Gemini only": ({"antigravity"}, {"build": "neon", "lead": "neon", "architect": "neon", "designer": "neon",
                                          "plan_lead": "neon", "checker": ("neon", "high", "fresh"),
                                          "pr_review": ("neon", "high", "fresh"), "plan_review": ("neon", "high", "fresh"),
                                          "bulk": ("neon", "medium"), "research": ("neon", "medium"),
                                          "research_swarm": ("neon", "medium")}),
    }
    for setup, (have, expected) in setups.items():
        for role, want in expected.items():
            want = (want, "high") if isinstance(want, str) else want
            assert got(have, role) == want, (setup, role, got(have, role), want)
        for role in DIFFERS:  # The differs rule: another family when one is here, else a fresh context of the same.
            chosen, base = resolve(data, role, have), resolve(data, DIFFERS[role], have)
            assert chosen["fresh_context"] or chosen["family"] != base["family"], (setup, role)
    # Against a named builder: the checker and the reviewer never take the family that did the work.
    assert got(every, "checker", against="neon") == ("sol", "high")
    assert got(every, "pr_review", against="sol") == ("opus", "high")
    assert got(every, "pr_review", against="opus") == ("neon", "high")
    assert got({"claudeAgent", "codex"}, "checker", against="sol") == ("terra", "high")
    assert got({"claudeAgent", "codex"}, "pr_review", against="opus") == ("astra", "high")
    assert got(set(), "build") is None
    # pick: a role, a family, a family at an effort, a role at an effort, and refusals with their reasons.
    assert (lookup(data, "sol", every)["id"], lookup(data, "sol", every)["effort"]) == ("gpt-6.2-sol", "high")
    assert lookup(data, "Sol:xhigh", every)["effort"] == "xhigh" and lookup(data, "build:medium", every)["effort"] == "medium"
    assert lookup(data, "sol:ultra", every)["effort"] == "ultra" and lookup(data, "opus:ultrathink", every)
    for bad, words in (("luna:ultra", "Luna 6 takes the efforts low, medium, high, xhigh, max, not ultra"),
                       ("neon:max", "not max"), ("gpt", "'gpt' is not a model family or role"),
                       ("checker:huge", "not huge")):
        try:
            lookup(data, bad, every)
            raise AssertionError(bad)
        except ValueError as error:
            assert words in str(error), (bad, error)
    try:
        lookup(data, "research_swarm", set())
        raise AssertionError("nothing here")
    except ValueError as error:
        assert "No provider installed here runs research_swarm" in str(error), error
    lines = pick_lines(lookup(data, "terra", every))
    assert lines == ["Model: Terra 6.1 high.",
                     'modelSelection: {"instanceId": "codex", "model": "gpt-6.1-terra", "options": '
                     '{"reasoningEffort": "high"}}',
                     "t3: --provider codex --model gpt-6.1-terra --option reasoningEffort=high",
                     "herdr: --kind codex --model gpt-6.1-terra --effort high"], lines
    lines = pick_lines(lookup(data, "build", every), "herdr")
    assert lines == ["Model: Opus 5.5 high.", "herdr: --kind claude --model claude-opus-5-5 --effort high",
                     "Next if it fails: Neon high."], lines
    assert "Note: Fable 5.2 is expensive" in pick_lines(lookup(data, "plan_lead", every))[0]
    assert "fresh context" in pick_lines(lookup(data, "checker", {"claudeAgent"}))[0]
    assert pick_lines(lookup(data, "neon", every), "t3")[1].endswith('"options": {"thought_level": "high"}}')
    # The brief block: single picks, ordered candidates for the differs roles, the planning line, and the mixed line
    # only when Opus and Neon are both here.
    block = render_brief_block(data, every)
    for words in ("## Model routing", "Build and UI design: Opus 5.5 high.", "3D design: Opus 5.5 high.",
                  "Backend with no AI in it: Sol 6.2 high.", "Writing and machine learning: Neon high.",
                  "Bulk fixes and research: Terra 6.1 high.", "Research swarms: Luna 6 max.",
                  "Post-work checker: first of Neon high, Sol 6.2 high, Terra 6.1 high, Opus 5.5 high that did not do "
                  "the work.", "Pre-PR review: first of Opus 5.5 high, Neon high, Astra 6.3 high, Sol 6.2 high that did "
                  "not do the work.", "Planning: Fable 5.2 high writes the plan, Astra 6.3 high reviews and adds notes, "
                  "Fable 5.2 settles consensus and finalizes, Opus 5.5 high orchestrates implementation.",
                  "Work that mixes Opus and Neon: Fable 5.2 high may coordinate both", "models brief` anytime"):
        assert words in block, (words, block)
    assert len(block.splitlines()) <= 10 and "⟦" not in block, block
    alone = render_brief_block(data, {"claudeAgent"})
    assert "Post-work checker: Opus 5.5 high, in a fresh context that did not see the work." in alone, alone
    assert "Planning: Fable 5.2 high writes the plan, Opus 5.5 high reviews" in alone and "mixes" not in alone, alone
    gemini = render_brief_block(data, {"antigravity"})
    assert "a fresh-context Neon high reviews" in gemini and "Bulk fixes and research: Neon medium." in gemini, gemini
    assert "Work that mixes" not in render_brief_block(data, {"claudeAgent", "codex"})
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder)
        own = base / "models.toml"
        assert own != OWN and OWN.parent != base, "The check writes only in its scratch folder."
        # available: the CLI on PATH, T3's Antigravity bridge, and available = false over an installed CLI.
        assert available(data, which=lambda cli: None, acp=base / "acp") == set()
        assert available(data, which=lambda cli: f"/bin/{cli}", acp=base / "acp") == every
        (base / "acp").touch()
        assert available(data, which=lambda cli: None, acp=base / "acp") == {"antigravity"}
        own.write_text("# Mine.\n[providers.codex]\navailable = false\n\n[providers.claudeAgent]\navailable = true\n")
        mine = load(own)
        assert mine["providers"]["codex"] == {**data["providers"]["codex"], "available": False}, mine["providers"]
        assert available(mine, which=lambda cli: f"/bin/{cli}", acp=base / "none") == {"claudeAgent", "antigravity"}
        assert available(mine, which=lambda cli: None, acp=base / "none") == {"claudeAgent"}
        # set: comments and other keys stay, the line is replaced in place or added, and the file parses back.
        own.write_text("# The owner's routes.\n[roles]\n# Reviews.\npr_review = [\"sol:high\"]  # since Monday\n\n"
                       "[providers.codex]\navailable = false\n")
        assert "Saved checker: Sol 6.2 high, Opus 5.5 xhigh" in set_role("checker", "sol, opus:xhigh", own)
        text = own.read_text()
        assert text == ("# The owner's routes.\n[roles]\n# Reviews.\npr_review = [\"sol:high\"]  # since Monday\n"
                        "checker = [\"sol:high\", \"opus:xhigh\"]\n\n[providers.codex]\navailable = false\n"), text
        set_role("pr_review", "neon:high", own)
        assert "pr_review = [\"neon:high\"]  # since Monday\n" in own.read_text()
        assert load(own)["roles"]["pr_review"] == ["neon:high"] and load(own)["roles"]["build"] == data["roles"]["build"]
        assert load(own)["providers"]["codex"]["available"] is False
        own.write_text("# Only a comment.\n")
        set_role("build", "neon", own)
        assert own.read_text() == "# Only a comment.\n\n[roles]\nbuild = [\"neon:high\"]\n", own.read_text()
        own.unlink()
        set_role("bulk", "sonnet:medium", own)
        assert own.read_text() == "[roles]\nbulk = [\"sonnet:medium\"]\n" and own.stat().st_mode & 0o777 == 0o600
        # Refusals: each leaves the file as it was.
        for setup, args, words in (
                ("roles = { build = [\"opus:high\"] }\n", ("checker", "sol"), "without touching another key"),
                ("[roles]\nbuild = [\n  \"opus:high\",\n]\n", ("build", "sol"), "not a one-line list"),
                ("[roles]\nbuild = [\"opus:high\"]\n", ("build", "sol:huge"), "not huge"),
                ("[roles]\nbuild = [\"opus:high\"]\n", ("nope", "sol"), "'nope' is not a role"),
                ("[roles]\nbuild = [\"opus:high\"]\n", ("build", " , "), "at least one")):
            own.write_text(setup)
            try:
                set_role(*args, own)
                raise AssertionError(args)
            except SystemExit as error:
                assert words in str(error) and own.read_text() == setup, (args, error, own.read_text())
        own.write_text("[roles\n")
        try:
            load(own)
            raise AssertionError("broken file")
        except SystemExit as error:
            assert "is not readable TOML" in str(error), error
        # Live T3 reconciliation, prompt table rendering, auto-upgrades, pins, MCP capture, and deltas.
        own.unlink()
        t3_dir = base / "t3-userdata"
        t3_dir.mkdir()
        cache_file = base / "t3-models.json"
        # Graceful offline fallback when T3 userdata and cache are absent.
        off_snap, off_block = render_prompt_table(
            own=own, live_by_machine={}, which=lambda cli: f"/bin/{cli}", acp=base / "none")
        assert not off_snap["t3_live"] and "T3 unreachable" in off_block and "claude-opus-5-5" in off_block, off_block
        assert len(off_block) < 3500, len(off_block)
        # On-disk T3 userdata reader (runtime + manifest + settings).
        (t3_dir / "server-runtime.json").write_text(json.dumps({"serverVersion": "0.1.18", "startedAt": "2026-12-14T10:00:00Z"}))
        (t3_dir / "settings.json").write_text(json.dumps({
            "providerInstances": {"antigravity": {"enabled": True}, "cursor": {"enabled": False}},
            "favorites": [{"provider": "codex", "model": "gpt-6.4-astra"}, {"provider": "antigravity", "model": "gemini-4-neon"}],
        }))
        (t3_dir / "model-manifest.json").write_text(json.dumps({
            "manifest": {
                "updatedAt": "2026-12-14T09:00:00Z",
                "currentModels": {
                    "codex": ["gpt-6.3-astra", "gpt-6.2-sol", "gpt-6.1-terra", "gpt-6-luna"],
                    "claudeAgent": ["claude-opus-5-6", "claude-fable-5-2", "claude-sonnet-5-5", "claude-haiku-5-5"],
                    "antigravity": ["gemini-4-carbon", "gemini-4-hydrogen"],
                },
            }
        }))
        disk = read_t3_userdata(t3_dir)
        assert disk["server_version"] == "0.1.18" and "gpt-6.4-astra" in disk["providers"]["codex"]["models"]
        assert disk["providers"]["cursor"]["enabled"] is False
        # MCP orchestrator_capabilities capture & persistence.
        mcp_payload = [{"type": "text", "text": json.dumps({
            "providers": [
                {"providerInstanceId": "codex", "canRunChildTask": True, "constraints": [],
                 "models": [{"id": "gpt-6.4-astra", "options": [{"id": "reasoningEffort", "values": ["low", "high", "ultra"]}]},
                            {"id": "gpt-6.2-sol"}, {"id": "gpt-6.1-terra"}, {"id": "gpt-6-luna"}]},
                {"providerInstanceId": "claudeAgent", "canRunChildTask": True, "constraints": [],
                 "models": [{"id": "claude-opus-5-6"}, {"id": "claude-fable-5-2"}, {"id": "claude-sonnet-5-5"}]},
                {"providerInstanceId": "antigravity", "canRunChildTask": True, "constraints": [],
                 "models": [{"id": "gemini-4-neon"}, {"id": "gemini-pro-orchestrator-neon"}, {"id": "gemini-4-hydrogen"}]},
                {"providerInstanceId": "cursor", "canRunChildTask": False, "models": [],
                 "constraints": ["Provider instance is disabled."]},
            ]
        })}]
        assert record_capabilities(mcp_payload, machine="host-a", environment_id="env-a",
                                   server_version="0.1.18", cache_path=cache_file)
        assert cache_file.stat().st_mode & 0o777 == 0o600
        live = collect_local_live(userdata=t3_dir, cache_path=cache_file, local_name="host-a")
        snap1, block1 = render_prompt_table(
            own=own, live_by_machine=live, which=lambda _: None, acp=base / "none")
        assert snap1["t3_live"] and snap1["versions"] == {"host-a": "0.1.18"}
        # Auto-upgrades astra -> gpt-6.4-astra and opus -> claude-opus-5-6, while ignoring gemini-pro-orchestrator-neon!
        assert snap1["families"]["astra"][1] == "gpt-6.4-astra", snap1["families"]["astra"]
        assert snap1["families"]["opus"][1] == "claude-opus-5-6", snap1["families"]["opus"]
        assert snap1["families"]["neon"][1] == "gemini-4-neon", snap1["families"]["neon"]
        assert '"model":"claude-opus-5-6"' in block1 and "gemini-4-hydrogen" in block1
        assert len(block1) < 3500, len(block1)
        # Every embedded modelSelection JSON in the table parses cleanly with options as an object (t3_thread_launch schema).
        embedded = re.findall(r'-> (\{[^\n]+\})', block1)
        assert embedded, block1
        for found in embedded:
            parsed = json.loads(found)
            opts = parsed.get("options")
            assert set(parsed) == {"instanceId", "model", "options"}, parsed
            assert isinstance(opts, dict) and len(opts) == 1, parsed
            opt_key, opt_val = next(iter(opts.items()))
            assert opt_key in EFFORT_OPTIONS and isinstance(opt_val, str) and opt_val, parsed
        # Owner explicit family pin and provider disable are respected over live T3.
        own.write_text('[families.opus]\nid = "claude-opus-5-5"\n[providers.codex]\navailable = false\n')
        snap_pin, block_pin = render_prompt_table(
            own=own, live_by_machine=live, which=lambda _: None, acp=base / "none")
        assert snap_pin["families"]["opus"][1] == "claude-opus-5-5" and snap_pin["roles"]["backend"][0] != "codex"
        own.unlink()
        # Delta detection: identical snapshot emits "", added/upgraded model emits a concise change-note.
        assert render_table_delta(snap1, snap1, block1) == ""
        delta = render_table_delta(off_snap, snap1, block1)
        assert "upgraded opus claude-opus-5-5 -> claude-opus-5-6" in delta and "--- Live model table ---" in delta, delta
        # stat_stamp changes when a watched file changes.
        st1 = stat_stamp(own=own, userdata=t3_dir, cache=cache_file)
        (t3_dir / "server-runtime.json").write_text(json.dumps({"serverVersion": "0.1.19"}))
        st2 = stat_stamp(own=own, userdata=t3_dir, cache=cache_file)
        assert st1 != st2
        # Filtered orchestrator_capabilities(search=...) merges without wiping other providers/models or disabling empties.
        filtered_payload = [{"type": "text", "text": json.dumps({
            "providers": [
                {"providerInstanceId": "codex", "canRunChildTask": False, "constraints": [], "models": []},
                {"providerInstanceId": "antigravity", "canRunChildTask": True, "constraints": [],
                 "models": [{"id": "gemini-4.5-neon", "options": [{"id": "thought_level", "values": ["low", "high"]}]}]},
            ]
        })}]
        assert record_capabilities(filtered_payload, machine="host-a", environment_id="env-a",
                                   server_version="0.1.18", cache_path=cache_file, partial=True)
        cached_a = load_live_cache(cache_file)["machines"]["host-a"]["providers"]
        assert cached_a["codex"]["enabled"] is True and "gpt-6.4-astra" in cached_a["codex"]["models"], cached_a["codex"]
        assert "claude-opus-5-6" in cached_a["claudeAgent"]["models"], cached_a["claudeAgent"]
        assert "gemini-4-neon" in cached_a["antigravity"]["models"] and "gemini-4.5-neon" in cached_a["antigravity"]["models"]
        # merge_probed_machines reloads the latest cache and preserves concurrent MCP captures.
        changed_machines = merge_probed_machines({"host-a": (disk, "env-a")}, cache_path=cache_file)
        assert changed_machines == ["host-a"], changed_machines
        after_merge = load_live_cache(cache_file)["machines"]["host-a"]["providers"]
        assert "gemini-4.5-neon" in after_merge["antigravity"]["models"] and "gemini-4-carbon" in after_merge["antigravity"]["models"]
        assert merge_probed_machines({"host-a": (disk, "env-a")}, cache_path=cache_file) == []
    print("Models: all checks passed.")


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        desk.refuse_real_state()
        check()
    else:
        command(sys.argv[1:])
