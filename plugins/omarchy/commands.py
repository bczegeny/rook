"""Omarchy / Hyprland live desktop state, atomic window batching, arrange, offscreen capture, and launch-and-wait."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from typing import Any
from urllib.parse import urlsplit

HELP = (
    "  relay.py omarchy-state [opts]     One-call Hyprland monitors, windows, layout, cursor, and trees (JSON)\n"
    "  relay.py omarchy-window <action>  Live Hyprland window control, atomic batch, arrange, and undo\n"
    "  relay.py omarchy-shot [opts]      Focus-free window, workspace, monitor, or region screenshot (PNG)\n"
    "  relay.py omarchy-launch [opts]    Launch an app, URL, or TUI and wait for its Hyprland window"
)

VALID_ACTIONS = (
    "list", "focus", "move_workspace", "move_monitor", "float", "fullscreen",
    "center", "resize", "swap", "split", "close", "batch", "arrange", "undo",
)
FRONT_TOOL_NAMES = frozenset({"window", "window_batch", "window_arrange", "desktop_state", "launch_app", "omarchy_shot"})
ADDR_RE = re.compile(r"^0x[0-9a-fA-F]+$")
MONITOR_RE = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")
SIZE_RE = re.compile(r"^\s*(\d{2,4})\s*[xX, ]\s*(\d{2,4})\s*$")
REGION_COMMA_RE = re.compile(r"^\s*(\d+),(\d+),(\d+),(\d+)\s*$")
REGION_GRIM_RE = re.compile(r"^\s*(\d+),(\d+)\s+(\d+)x(\d+)\s*$")
INT_DELTA_RE = re.compile(r"^[+-]?\d{1,4}$")
APP_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
DIRECTIONS = frozenset({"l", "r", "u", "d"})
OMARCHY_SLOTS_PER_MONITOR = 10
DENYLIST_CLASSES = frozenset({
    "1password", "bitwarden", "keepassxc", "gnome-keyring", "polkit",
    "polkit-gnome-authentication-agent-1", "seahorse", "kwallet", "kwalletd5", "kwalletd6",
})
_LAYOUT_MOD = None


def _layout():
    global _LAYOUT_MOD
    if _LAYOUT_MOD is None:
        path = Path(__file__).resolve().parent / "layout.py"
        spec = importlib.util.spec_from_file_location("_rook_omarchy_layout", path)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"Could not load sibling layout module at {path}")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        _LAYOUT_MOD = mod
    return _LAYOUT_MOD


def _ensure_hypr_env() -> dict[str, str]:
    """Build subprocess environment with Hyprland and Wayland sockets discovered if missing."""
    env = dict(os.environ)
    rt = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    env.setdefault("XDG_RUNTIME_DIR", rt)
    if not env.get("HYPRLAND_INSTANCE_SIGNATURE"):
        hdir = Path(rt) / "hypr"
        if hdir.is_dir():
            try:
                cands = sorted(hdir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
                for c in cands:
                    if (c / ".socket.sock").exists():
                        env["HYPRLAND_INSTANCE_SIGNATURE"] = c.name
                        break
            except OSError:
                pass
    if not env.get("WAYLAND_DISPLAY"):
        rpath = Path(rt)
        if rpath.is_dir():
            try:
                for p in sorted(rpath.glob("wayland-*")):
                    if not p.name.endswith(".lock"):
                        env["WAYLAND_DISPLAY"] = p.name
                        break
            except OSError:
                pass
    return env


def _undo_path() -> Path:
    base = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp")
    return base / "rook-omarchy-window-undo.json"


def _load_undo(path: Path | None = None) -> dict | None:
    target = path or _undo_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _save_undo(record: dict | None, path: Path | None = None):
    target = path or _undo_path()
    if record is None:
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, (json.dumps(record) + "\n").encode("utf-8"))
    finally:
        os.close(fd)
    os.replace(tmp, target)


def _exec_cmd(cmd: list[str], *, runner=None, timeout: float = 2.5, env: dict[str, str] | None = None) -> tuple[int, str, str]:
    if runner is not None:
        proc = runner(cmd, timeout)
    else:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env or _ensure_hypr_env())
    return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()


def _run_hyprctl(argv: list[str], *, runner=None, timeout: float = 2.0) -> tuple[int, str, str]:
    return _exec_cmd(["hyprctl", *argv], runner=runner, timeout=timeout)


def _hypr_json(cmd: str | list[str], *, runner=None):
    parts = [cmd] if isinstance(cmd, str) else list(cmd)
    rc, out, _ = _run_hyprctl(["-j", *parts], runner=runner)
    if rc != 0 or not out:
        return None
    try:
        return json.loads(out)
    except ValueError:
        return None


def _batch_ok(rc: int, out: str, expected: int) -> bool:
    if rc != 0:
        return False
    lines = [ln.strip().lower() for ln in (out or "").splitlines() if ln.strip()]
    if not lines:
        return False
    return len(lines) == expected and all(ln == "ok" for ln in lines)


def _hypr_batch(pairs: list[tuple[str, str]], *, runner=None, timeout: float = 3.0) -> tuple[bool, str, str]:
    """Execute (lua_cmd, legacy_cmd) dispatch pairs in one atomic hyprctl --batch frame.

    Tries Hyprland 0.57+ Lua syntax first and falls back to legacy dispatchers if Lua fails.
    Returns (ok, mode_used, error_text).
    """
    if not pairs:
        return True, "noop", ""
    lua_payload = " ; ".join(f"dispatch {lu}" for lu, _ in pairs)
    rc, out, err = _run_hyprctl(["--batch", lua_payload], runner=runner, timeout=timeout)
    if _batch_ok(rc, out, len(pairs)):
        return True, "lua", ""

    legacy_payload = " ; ".join(f"dispatch {lg}" for _, lg in pairs)
    rc2, out2, err2 = _run_hyprctl(["--batch", legacy_payload], runner=runner, timeout=timeout)
    if _batch_ok(rc2, out2, len(pairs)):
        return True, "legacy", ""
    detail = err2 or out2 or err or out or "hyprctl --batch failed"
    return False, "failed", detail


def _is_sensitive_window(win_class: str = "", win_title: str = "") -> bool:
    cls = (win_class or "").strip().casefold()
    title = (win_title or "").strip().casefold()
    if any(bad in cls for bad in DENYLIST_CLASSES):
        return True
    return any(word in title for word in ("1password", "bitwarden", "keepassxc", "password manager"))


def _logical_monitor_size(mon: dict[str, Any]) -> tuple[int, int]:
    w = max(1, int(mon.get("width") or 1920))
    h = max(1, int(mon.get("height") or 1080))
    scale = float(mon.get("scale") or 1.0)
    if scale <= 0:
        scale = 1.0
    transform = int(mon.get("transform") or 0)
    if transform % 2 == 1:
        w, h = h, w
    return max(1, round(w / scale)), max(1, round(h / scale))


def _monitor_name_map(monitors: list[dict[str, Any]]) -> dict[int, str]:
    out: dict[int, str] = {}
    for m in monitors:
        mid = m.get("id")
        name = m.get("name")
        if isinstance(mid, int) and name:
            out[mid] = str(name)
    return out


def _active_ws_ids(monitors: list[dict[str, Any]]) -> set[int]:
    ids: set[int] = set()
    for m in monitors:
        ws = m.get("activeWorkspace")
        if isinstance(ws, dict) and isinstance(ws.get("id"), int):
            ids.add(int(ws["id"]))
    return ids


def _is_window_visible(win: dict[str, Any], active_ws: set[int]) -> bool:
    lay = _layout()
    wid = lay.workspace_id_of(win)
    return (wid in active_ws) and bool(win.get("mapped", True)) and not bool(win.get("hidden", False))


def _resolve_window(
    clients: list[dict],
    active: dict | None,
    target: str,
    *,
    procs: dict[int, str] | None = None,
) -> tuple[dict | None, dict | None]:
    """Resolve spoken window name or 0x address locally against hyprctl clients. Return (window, error_dict)."""
    raw = (target or "").strip()
    if not raw:
        if active and ADDR_RE.match(str(active.get("address") or "")):
            addr = active["address"]
            for c in clients:
                if c.get("address") == addr:
                    return c, None
            return active, None
        return None, {"ok": False, "error": "No active window is focused."}

    if ADDR_RE.match(raw):
        low = raw.lower()
        for c in clients:
            if str(c.get("address") or "").lower() == low:
                return c, None
        return None, {"ok": False, "error": f"No open window has address {raw}."}

    needle = raw.casefold()
    proc_map = procs or {}
    matches = [
        c for c in clients
        if needle in (
            f"{c.get('class', '')} {c.get('initialClass', '')} "
            f"{c.get('title', '')} {c.get('initialTitle', '')} "
            f"{proc_map.get(int(c.get('pid') or 0), '')}"
        ).casefold()
    ]
    if not matches:
        return None, {"ok": False, "error": f"No open window matches {target!r}."}
    if len(matches) > 1:
        exact = [
            c for c in matches
            if needle in (str(c.get("class") or "").casefold(), str(c.get("initialClass") or "").casefold())
        ]
        if len(exact) == 1:
            return exact[0], None
        lay = _layout()
        return None, {
            "ok": False,
            "ambiguous": True,
            "error": f"Multiple windows match {target!r}. Ask which one.",
            "candidates": [
                {
                    "address": c.get("address"),
                    "class": c.get("class"),
                    "title": c.get("title"),
                    "workspace": lay.workspace_id_of(c),
                }
                for c in matches[:8]
            ],
        }
    return matches[0], None


def _rank_window_matches(
    clients: list[dict[str, Any]],
    query: str,
    active_ws: set[int],
    procs: dict[int, str],
) -> list[dict[str, Any]]:
    """Rank window matches by exact > word-boundary > substring across title/class/proc, preferring visible."""
    ql = query.strip().casefold()
    if not ql:
        return []
    word_re = re.compile(rf"(^|[^a-z0-9]){re.escape(ql)}([^a-z0-9]|$)")
    scored: list[tuple[tuple[int, int, int], dict[str, Any]]] = []
    for c in clients:
        primary = [
            str(c.get("title") or "").casefold(),
            str(c.get("class") or "").casefold(),
            str(c.get("initialTitle") or "").casefold(),
            str(c.get("initialClass") or "").casefold(),
        ]
        proc_s = procs.get(int(c.get("pid") or 0), "").casefold()
        if any(p == ql for p in primary):
            tier = 6
        elif any(word_re.search(p) for p in primary):
            tier = 5
        elif proc_s and proc_s == ql:
            tier = 4
        elif proc_s and word_re.search(proc_s):
            tier = 3
        elif any(ql in p for p in primary):
            tier = 2
        elif proc_s and ql in proc_s:
            tier = 1
        else:
            continue
        vis = _is_window_visible(c, active_ws)
        fhist = int(c.get("focusHistoryID") if c.get("focusHistoryID") is not None else 999999)
        scored.append(((0 if vis else 1, -tier, fhist), c))

    if any((-k[1]) >= 5 for k, _ in scored):
        scored = [(k, c) for k, c in scored if (-k[1]) >= 3]
    elif any((-k[1]) >= 2 for k, _ in scored):
        scored = [(k, c) for k, c in scored if (-k[1]) >= 2]
    scored.sort(key=lambda item: item[0])
    return [c for _, c in scored]


def _omarchy_workspace_id(monitors: list[dict], window: dict, slot: int) -> int:
    """Translate a visible slot (1..10) through Omarchy's per-monitor workspace block mapping."""
    if slot > OMARCHY_SLOTS_PER_MONITOR:
        return slot
    lay = _layout()
    mon_id = window.get("monitor")
    mon = next((m for m in monitors if m.get("id") == mon_id or m.get("name") == mon_id), None)
    if mon is None and monitors:
        mon = next((m for m in monitors if m.get("focused")), monitors[0])
    active_ws = ((mon or {}).get("activeWorkspace") or {}).get("id") or lay.workspace_id_of(window) or 1
    if not isinstance(active_ws, int) or active_ws < 1:
        active_ws = 1
    block = (active_ws - 1) // OMARCHY_SLOTS_PER_MONITOR
    return block * OMARCHY_SLOTS_PER_MONITOR + slot


def _resolve_monitor(monitors: list[dict], value: str) -> dict | None:
    raw = (value or "").strip()
    if not raw:
        return None
    for m in monitors:
        if str(m.get("name") or "").casefold() == raw.casefold():
            return m
    if raw.isdigit():
        idx = int(raw) - 1
        ordered = sorted(monitors, key=lambda m: (m.get("x", 0), m.get("id", 0)))
        if 0 <= idx < len(ordered):
            return ordered[idx]
    return None


def _snapshot(win: dict) -> dict:
    lay = _layout()
    return {
        "address": win.get("address"),
        "class": win.get("class") or "",
        "title": win.get("title") or "",
        "workspace_id": lay.workspace_id_of(win),
        "monitor": win.get("monitor"),
        "floating": bool(win.get("floating")),
        "fullscreen": int(win.get("fullscreen") or 0),
        "size": list(win.get("size") or []),
    }


def _find_by_addr(clients: list[dict], addr: str) -> dict | None:
    low = (addr or "").lower()
    return next((c for c in clients if str(c.get("address") or "").lower() == low), None)


def _check_recording(*, runner=None) -> bool:
    if runner is None and shutil.which("omarchy"):
        try:
            rc, _, _ = _exec_cmd(["omarchy", "capture", "screenrecording", "--status"], timeout=1.0)
            if rc == 0:
                return True
        except Exception:
            pass
    elif runner is not None:
        try:
            rc, _, _ = _exec_cmd(["omarchy", "capture", "screenrecording", "--status"], runner=runner, timeout=1.0)
            if rc == 0:
                return True
        except Exception:
            pass
    if runner is None:
        try:
            for entry in os.listdir("/proc"):
                if not entry.isdigit():
                    continue
                try:
                    comm = Path(f"/proc/{entry}/comm").read_text(encoding="utf-8", errors="ignore").strip()
                except OSError:
                    continue
                if comm in ("wf-recorder", "gpu-screen-recorder"):
                    return True
        except OSError:
            pass
    return False


# ---------- 1. One-call desktop state snapshot (`omarchy-state`) ----------


def handle_state(args: dict, *, runner=None, proc_scanner=None) -> dict:
    """Return full Hyprland desktop state in one call: monitors, windows, procs, layout, cursor, recording, trees."""
    lay = _layout()
    scope = str(args.get("scope") or "all").strip().lower()
    ws_filter_raw = str(args.get("workspace") or "").strip()
    include_proc = args.get("include_proc", True) is not False

    monitors = _hypr_json("monitors", runner=runner)
    clients = _hypr_json("clients", runner=runner)
    if not isinstance(monitors, list) or not isinstance(clients, list):
        return {"ok": False, "error": "Could not read Hyprland monitors or clients."}
    active_ws = _hypr_json("activeworkspace", runner=runner) or {}
    active_win = _hypr_json("activewindow", runner=runner) or {}
    cursor = _hypr_json("cursorpos", runner=runner) or {}
    layout_opt = _hypr_json(["getoption", "general:layout"], runner=runner) or {}
    layout_name = str(layout_opt.get("str") or "dwindle")
    recording = _check_recording(runner=runner)

    mon_names = _monitor_name_map(monitors)
    vis_ws_ids = _active_ws_ids(monitors)
    active_ws_id = active_ws.get("id") if isinstance(active_ws.get("id"), int) else None
    active_addr = str(active_win.get("address") or "")

    filtered: list[dict[str, Any]] = []
    for c in clients:
        if not c.get("mapped", True):
            continue
        wid = lay.workspace_id_of(c)
        wname = lay.workspace_name_of(c)
        if ws_filter_raw:
            if str(wid) != ws_filter_raw and wname != ws_filter_raw:
                continue
        elif scope == "active":
            if active_ws_id is not None and wid != active_ws_id:
                continue
        elif scope == "visible":
            if wid not in vis_ws_ids:
                continue
        filtered.append(c)

    filtered.sort(key=lambda c: (
        lay.workspace_id_of(c) if lay.workspace_id_of(c) is not None else 99999,
        (c.get("at") or [0, 0])[0],
        (c.get("at") or [0, 0])[1],
    ))

    procs: dict[int, str] = {}
    if include_proc:
        pids = [int(c["pid"]) for c in filtered if isinstance(c.get("pid"), int) and c["pid"] > 0]
        scan_fn = proc_scanner or lay.scan_window_procs
        procs = scan_fn(pids)

    mon_out = []
    for m in sorted(monitors, key=lambda item: (item.get("x", 0), item.get("y", 0), item.get("id", 0))):
        lw, lh = _logical_monitor_size(m)
        aws = m.get("activeWorkspace") or {}
        mon_out.append({
            "id": m.get("id"),
            "name": m.get("name"),
            "focused": bool(m.get("focused")),
            "x": int(m.get("x") or 0),
            "y": int(m.get("y") or 0),
            "width": int(m.get("width") or 0),
            "height": int(m.get("height") or 0),
            "scale": float(m.get("scale") or 1.0),
            "transform": int(m.get("transform") or 0),
            "logical_width": lw,
            "logical_height": lh,
            "active_workspace": {"id": aws.get("id"), "name": aws.get("name")},
        })

    win_out = []
    for c in filtered:
        wid = lay.workspace_id_of(c)
        mid = c.get("monitor")
        pid = c.get("pid")
        entry = {
            "address": c.get("address"),
            "stable_id": str(c.get("stableId") or ""),
            "class": c.get("class") or "",
            "title": c.get("title") or "",
            "workspace_id": wid,
            "workspace_name": lay.workspace_name_of(c),
            "monitor_id": mid,
            "monitor": mon_names.get(mid, str(mid) if mid is not None else ""),
            "visible": _is_window_visible(c, vis_ws_ids),
            "focused": bool(active_addr and c.get("address") == active_addr),
            "at": list(c.get("at") or [0, 0]),
            "size": list(c.get("size") or [0, 0]),
            "floating": bool(c.get("floating")),
            "pinned": bool(c.get("pinned")),
            "fullscreen": int(c.get("fullscreen") or 0),
            "pid": pid,
        }
        if include_proc:
            entry["proc"] = procs.get(int(pid), "") if isinstance(pid, int) else ""
        win_out.append(entry)

    # Extract dwindle trees for visible workspaces (or the requested workspace).
    tree_ws_ids = sorted(vis_ws_ids) if not ws_filter_raw else sorted({
        wid for c in filtered if (wid := lay.workspace_id_of(c)) is not None and wid > 0
    })
    trees: dict[str, str] = {}
    for wid in tree_ws_ids:
        tiled = [
            c for c in clients
            if lay.workspace_id_of(c) == wid
            and not c.get("floating", False)
            and c.get("mapped", True)
            and not c.get("hidden", False)
        ]
        expr = lay.format_extracted_tree(lay.extract_dwindle_tree(tiled))
        if expr:
            trees[str(wid)] = expr

    act_win_out = None
    if active_addr:
        act_mon = active_win.get("monitor")
        act_win_out = {
            "address": active_addr,
            "class": active_win.get("class") or "",
            "title": active_win.get("title") or "",
            "workspace_id": lay.workspace_id_of(active_win),
            "monitor": mon_names.get(act_mon, str(act_mon) if act_mon is not None else ""),
        }

    return {
        "ok": True,
        "layout": layout_name,
        "recording": recording,
        "cursor": {"x": cursor.get("x"), "y": cursor.get("y")} if isinstance(cursor, dict) and "x" in cursor else None,
        "active_workspace": {
            "id": active_ws_id,
            "name": active_ws.get("name"),
            "monitor": active_ws.get("monitor"),
        } if active_ws else None,
        "active_window": act_win_out,
        "monitors": mon_out,
        "trees": trees,
        "windows": win_out,
    }


def _format_state_text(data: dict[str, Any]) -> str:
    lines = [
        f"LAYOUT     {data.get('layout')}  recording={data.get('recording')}  cursor={data.get('cursor')}",
    ]
    for m in data.get("monitors") or []:
        star = "*" if m.get("focused") else " "
        aws = (m.get("active_workspace") or {}).get("id")
        lines.append(
            f"MON {star}      {m.get('name'):<8}  {m.get('logical_width')}x{m.get('logical_height')} "
            f"(phys {m.get('width')}x{m.get('height')} @{m.get('scale')}x) at {m.get('x')},{m.get('y')}  ws:{aws}"
        )
    for wid, expr in (data.get("trees") or {}).items():
        lines.append(f"TREE       ws:{wid}  {expr}")
    for w in data.get("windows") or []:
        star = "*" if w.get("focused") else " "
        vis = "V" if w.get("visible") else "H"
        at = w.get("at") or [0, 0]
        sz = w.get("size") or [0, 0]
        lines.append(
            f"{star}{w.get('address')}  ws:{w.get('workspace_name'):<4} {vis}  {w.get('monitor'):<6} "
            f"{at[0]},{at[1]} {sz[0]}x{sz[1]}  {w.get('class')}  [{w.get('proc', '')}]  {w.get('title', '')[:60]}"
        )
    return "\n".join(lines)


# ---------- 2. Atomic batch & declarative arrange (`omarchy-window`) ----------


def _parse_string_batch_op(raw: str) -> dict[str, Any]:
    parts = shlex.split(raw)
    if not parts:
        raise ValueError("Empty batch op string.")
    op = parts[0].lower()
    if op == "split":
        return {"op": "split", "target": parts[1] if len(parts) > 1 else ""}
    if op == "swap":
        if len(parts) == 2:
            return {"op": "swap", "direction": parts[1]}
        if len(parts) == 3:
            return {"op": "swap", "target": parts[1], "direction": parts[2]}
        raise ValueError(f"Invalid swap op: {raw!r}")
    if op == "move":
        if len(parts) == 2:
            val = parts[1]
            return {"op": "move", "direction": val} if val in DIRECTIONS else {"op": "move", "workspace": val}
        if len(parts) >= 3:
            tgt, val = parts[1], parts[2]
            follow = "--follow" in parts[3:]
            if val in DIRECTIONS:
                return {"op": "move", "target": tgt, "direction": val}
            return {"op": "move", "target": tgt, "workspace": val, "follow": follow}
        raise ValueError(f"Invalid move op: {raw!r}")
    if op == "resize":
        if len(parts) == 3:
            return {"op": "resize", "dx": parts[1], "dy": parts[2]}
        if len(parts) == 4:
            return {"op": "resize", "target": parts[1], "dx": parts[2], "dy": parts[3]}
        raise ValueError(f"Invalid resize op: {raw!r}")
    if op == "focus":
        if len(parts) != 2:
            raise ValueError(f"Invalid focus op: {raw!r}")
        return {"op": "focus", "direction": parts[1]} if parts[1] in DIRECTIONS else {"op": "focus", "target": parts[1]}
    if op in ("float", "fullscreen", "center", "close"):
        return {"op": op, "target": parts[1] if len(parts) > 1 else ""}
    raise ValueError(f"Unknown batch op {op!r}.")


def _compile_single_op(
    op_obj: dict[str, Any],
    clients: list[dict[str, Any]],
    monitors: list[dict[str, Any]],
    active: dict[str, Any] | None,
    procs: dict[int, str],
    cur_addr: str,
) -> tuple[list[tuple[str, str]], str, str | None]:
    """Compile one batch op into (dispatch_pairs, new_cur_addr, error_or_none)."""
    op = str(op_obj.get("op") or op_obj.get("action") or "").strip().lower()
    target = str(op_obj.get("target") or "").strip()
    pairs: list[tuple[str, str]] = []

    def focus_if_needed(addr: str):
        nonlocal cur_addr
        if addr and addr != cur_addr:
            pairs.append((f'hl.dsp.focus({{ window = "address:{addr}" }})', f"focuswindow address:{addr}"))
            cur_addr = addr

    def need_win() -> tuple[dict | None, str | None]:
        win, err = _resolve_window(clients, active, target, procs=procs)
        if err is not None:
            return None, err.get("error") or "Could not resolve window."
        addr = str(win.get("address") or "")
        if not ADDR_RE.match(addr):
            return None, "Window has an invalid Hyprland address."
        return win, None

    if op == "focus":
        direction = str(op_obj.get("direction") or op_obj.get("value") or "").strip().lower()
        if not target and direction in DIRECTIONS:
            pairs.append((f'hl.dsp.focus({{ direction = "{direction}" }})', f"movefocus {direction}"))
            cur_addr = ""
            return pairs, cur_addr, None
        win, err = need_win()
        if err:
            return [], cur_addr, err
        addr = str(win["address"])
        pairs.append((f'hl.dsp.focus({{ window = "address:{addr}" }})', f"focuswindow address:{addr}"))
        return pairs, addr, None

    if op == "split":
        if target:
            win, err = need_win()
            if err:
                return [], cur_addr, err
            focus_if_needed(str(win["address"]))
        pairs.append(('hl.dsp.layout("togglesplit")', "layoutmsg togglesplit"))
        return pairs, cur_addr, None

    if op == "swap":
        direction = str(op_obj.get("direction") or op_obj.get("value") or "").strip().lower()
        if direction not in DIRECTIONS:
            return [], cur_addr, "swap requires direction l, r, u, or d."
        if target:
            win, err = need_win()
            if err:
                return [], cur_addr, err
            focus_if_needed(str(win["address"]))
        pairs.append((f'hl.dsp.window.swap({{ direction = "{direction}" }})', f"swapwindow {direction}"))
        return pairs, cur_addr, None

    if op in ("move", "move_workspace", "move_monitor"):
        win, err = need_win()
        if err:
            return [], cur_addr, err
        addr = str(win["address"])
        direction = str(op_obj.get("direction") or "").strip().lower()
        monitor_val = str(op_obj.get("monitor") or (op_obj.get("value") if op == "move_monitor" else "") or "").strip()
        ws_val = str(op_obj.get("workspace") or (op_obj.get("value") if op == "move_workspace" else "") or "").strip()
        follow = bool(op_obj.get("follow", op == "move_workspace"))

        if direction:
            if direction not in DIRECTIONS:
                return [], cur_addr, "move direction must be l, r, u, or d."
            focus_if_needed(addr)
            pairs.append((f'hl.dsp.window.move({{ direction = "{direction}" }})', f"movewindow {direction}"))
            return pairs, cur_addr, None
        if monitor_val:
            mon = _resolve_monitor(monitors, monitor_val)
            if not mon or not MONITOR_RE.match(str(mon.get("name") or "")):
                return [], cur_addr, f"Unknown monitor {monitor_val!r}."
            mon_ws = (mon.get("activeWorkspace") or {}).get("id")
            if isinstance(mon_ws, int) and mon_ws > 0:
                f_lua = "true" if follow else "false"
                leg = "movetoworkspace" if follow else "movetoworkspacesilent"
                pairs.append((
                    f'hl.dsp.window.move({{ workspace = "{mon_ws}", follow = {f_lua}, window = "address:{addr}" }})',
                    f"{leg} {mon_ws},address:{addr}",
                ))
            else:
                mon_name = str(mon["name"])
                focus_if_needed(addr)
                pairs.append((f'hl.dsp.window.move({{ monitor = "{mon_name}", window = "address:{addr}" }})', f"movewindow mon:{mon_name}"))
            return pairs, cur_addr, None
        if ws_val:
            if not ws_val.isdigit() or not (1 <= int(ws_val) <= 100):
                return [], cur_addr, "Supply a workspace number from 1 to 100."
            ws_id = _omarchy_workspace_id(monitors, win, int(ws_val))
            f_lua = "true" if follow else "false"
            leg = "movetoworkspace" if follow else "movetoworkspacesilent"
            pairs.append((
                f'hl.dsp.window.move({{ workspace = "{ws_id}", follow = {f_lua}, window = "address:{addr}" }})',
                f"{leg} {ws_id},address:{addr}",
            ))
            return pairs, cur_addr, None
        return [], cur_addr, "move requires workspace, monitor, or direction."

    if op == "resize":
        win, err = need_win()
        if err:
            return [], cur_addr, err
        addr = str(win["address"])
        focus_if_needed(addr)
        size_str = str(op_obj.get("size") or op_obj.get("value") or "").strip()
        if "width" in op_obj and "height" in op_obj:
            size_str = f"{op_obj['width']}x{op_obj['height']}"
        if size_str:
            m = SIZE_RE.match(size_str)
            if not m:
                return [], cur_addr, "Supply resize dimensions like 1280x800."
            w, h = int(m.group(1)), int(m.group(2))
            if not (200 <= w <= 7680 and 150 <= h <= 4320):
                return [], cur_addr, "Resize dimensions are out of bounds."
            pairs.append((
                f"hl.dsp.window.resize({{ x = {w}, y = {h}, exact = true }})",
                f"resizeactive exact {w} {h}",
            ))
            return pairs, cur_addr, None
        dx_raw = str(op_obj.get("dx", "")).strip()
        dy_raw = str(op_obj.get("dy", "")).strip()
        if INT_DELTA_RE.match(dx_raw) and INT_DELTA_RE.match(dy_raw):
            dx, dy = int(dx_raw), int(dy_raw)
            if not (-4000 <= dx <= 4000 and -4000 <= dy <= 4000):
                return [], cur_addr, "Resize delta is out of bounds."
            pairs.append((
                f"hl.dsp.window.resize({{ x = {dx}, y = {dy}, relative = true }})",
                f"resizeactive {dx} {dy}",
            ))
            return pairs, cur_addr, None
        return [], cur_addr, "resize requires size ('1280x800') or relative dx and dy."

    if op == "float":
        win, err = need_win()
        if err:
            return [], cur_addr, err
        addr = str(win["address"])
        mode = str(op_obj.get("mode") or op_obj.get("value") or "toggle").strip().lower()
        if mode not in ("toggle", "set", "unset"):
            return [], cur_addr, "float mode must be toggle, set, or unset."
        leg = {"toggle": "togglefloating", "set": "setfloating", "unset": "settiled"}[mode]
        pairs.append((f'hl.dsp.window.float({{ action = "{mode}", window = "address:{addr}" }})', f"{leg} address:{addr}"))
        return pairs, cur_addr, None

    if op == "fullscreen":
        win, err = need_win()
        if err:
            return [], cur_addr, err
        addr = str(win["address"])
        mode = str(op_obj.get("mode") or op_obj.get("value") or "fullscreen").strip().lower()
        if mode not in ("fullscreen", "maximized"):
            return [], cur_addr, "fullscreen mode must be fullscreen or maximized."
        focus_if_needed(addr)
        leg_arg = "0" if mode == "fullscreen" else "1"
        pairs.append((
            f'hl.dsp.window.fullscreen({{ mode = "{mode}", action = "toggle", window = "address:{addr}" }})',
            f"fullscreen {leg_arg}",
        ))
        return pairs, cur_addr, None

    if op == "center":
        win, err = need_win()
        if err:
            return [], cur_addr, err
        focus_if_needed(str(win["address"]))
        pairs.append(("hl.dsp.window.center()", "centerwindow"))
        return pairs, cur_addr, None

    if op == "close":
        win, err = need_win()
        if err:
            return [], cur_addr, err
        addr = str(win["address"])
        pairs.append((f'hl.dsp.window.close({{ window = "address:{addr}" }})', f"closewindow address:{addr}"))
        return pairs, cur_addr, None

    return [], cur_addr, f"Unsupported batch op {op!r}."


def handle_batch(args: dict, *, runner=None, proc_scanner=None) -> dict:
    """Execute multiple validated Hyprland window ops in one atomic hyprctl --batch frame."""
    lay = _layout()
    raw_ops = args.get("ops")
    if not isinstance(raw_ops, list) or not raw_ops:
        return {"ok": False, "error": "Supply a non-empty 'ops' list for batch."}
    if len(raw_ops) > 40:
        return {"ok": False, "error": "Batch is limited to 40 operations per call."}
    restore_focus = args.get("restore_focus", True) is not False
    dry_run = bool(args.get("dry_run", False))

    clients = _hypr_json("clients", runner=runner)
    if not isinstance(clients, list):
        return {"ok": False, "error": "Could not read Hyprland windows."}
    monitors = _hypr_json("monitors", runner=runner) or []
    active = _hypr_json("activewindow", runner=runner) or {}
    pids = [int(c["pid"]) for c in clients if isinstance(c.get("pid"), int) and c["pid"] > 0]
    procs = (proc_scanner or lay.scan_window_procs)(pids)

    prev_addr = str(active.get("address") or "")
    cur_addr = prev_addr
    pairs: list[tuple[str, str]] = []
    last_op = ""

    for idx, item in enumerate(raw_ops):
        try:
            op_obj = _parse_string_batch_op(item) if isinstance(item, str) else item
        except ValueError as exc:
            return {"ok": False, "error": f"Op #{idx + 1}: {exc}"}
        if not isinstance(op_obj, dict):
            return {"ok": False, "error": f"Op #{idx + 1} must be an object or op string."}
        last_op = str(op_obj.get("op") or op_obj.get("action") or "").strip().lower()
        step_pairs, cur_addr, err = _compile_single_op(op_obj, clients, monitors, active, procs, cur_addr)
        if err:
            return {"ok": False, "error": f"Op #{idx + 1}: {err}"}
        pairs.extend(step_pairs)

    if restore_focus and prev_addr and ADDR_RE.match(prev_addr) and cur_addr != prev_addr and last_op != "focus":
        pairs.append((f'hl.dsp.focus({{ window = "address:{prev_addr}" }})', f"focuswindow address:{prev_addr}"))

    if dry_run:
        return {
            "ok": True,
            "action": "batch",
            "dry_run": True,
            "op_count": len(raw_ops),
            "dispatch_count": len(pairs),
            "dispatches": [lu for lu, _ in pairs],
        }

    ok, mode, err = _hypr_batch(pairs, runner=runner)
    if not ok:
        return {"ok": False, "error": f"Atomic batch failed: {err}"}
    return {
        "ok": True,
        "action": "batch",
        "mode": mode,
        "op_count": len(raw_ops),
        "dispatch_count": len(pairs),
        "restored_focus": restore_focus and last_op != "focus" and bool(prev_addr),
    }


def _recover_staged(target_ws: int, *, runner=None) -> None:
    lay = _layout()
    clients = _hypr_json("clients", runner=runner) or []
    pairs: list[tuple[str, str]] = []
    for c in clients:
        if lay.workspace_name_of(c) == lay.STAGE_WORKSPACE:
            addr = str(c.get("address") or "")
            if ADDR_RE.match(addr):
                pairs.append((
                    f'hl.dsp.window.move({{ workspace = "{target_ws}", follow = false, window = "address:{addr}" }})',
                    f"movetoworkspacesilent {target_ws},address:{addr}",
                ))
    if pairs:
        _hypr_batch(pairs, runner=runner)


def handle_arrange(args: dict, *, runner=None, proc_scanner=None) -> dict:
    """Declaratively arrange workspace windows in one atomic dwindle hyprctl --batch frame."""
    lay = _layout()
    spec = str(args.get("spec") or args.get("value") or "").strip()
    if not spec:
        return {"ok": False, "error": "Supply a layout 'spec', for example 'code/alacritty | chromium'."}
    ws_arg = str(args.get("workspace") or "active").strip()
    append_rest = bool(args.get("append_rest", False))
    focus_target = str(args.get("focus") or "").strip()
    restore_focus = args.get("restore_focus", True) is not False
    dry_run = bool(args.get("dry_run", False))

    clients = _hypr_json("clients", runner=runner)
    if not isinstance(clients, list):
        return {"ok": False, "error": "Could not read Hyprland windows."}
    active_ws = _hypr_json("activeworkspace", runner=runner) or {}
    active_win = _hypr_json("activewindow", runner=runner) or {}
    layout_opt = _hypr_json(["getoption", "general:layout"], runner=runner) or {}
    layout_name = str(layout_opt.get("str") or "dwindle").lower()

    if ws_arg == "active" or not ws_arg:
        target_ws = int(active_ws.get("id") or 1)
    elif ws_arg.isdigit() and 1 <= int(ws_arg) <= 100:
        target_ws = int(ws_arg)
    else:
        return {"ok": False, "error": f"Invalid workspace ID {ws_arg!r}."}

    if layout_name != "dwindle" and not dry_run:
        return {"ok": False, "error": f"arrange requires Hyprland dwindle layout (current layout is {layout_name!r})."}

    pids = [int(c["pid"]) for c in clients if isinstance(c.get("pid"), int) and c["pid"] > 0]
    procs = (proc_scanner or lay.scan_window_procs)(pids)

    try:
        parsed = lay.parse_spec(spec)
        tree, by_addr = lay.resolve_tree(parsed, clients, target_ws, append_rest=append_rest, procs=procs)
        restore_addr: str | None = None
        if focus_target:
            restore_addr = str(lay.resolve_selector(focus_target, clients, target_ws=target_ws, procs=procs)["address"])
        elif restore_focus:
            orig = str(active_win.get("address") or "")
            if ADDR_RE.match(orig):
                restore_addr = orig
    except lay.SpecError as exc:
        return {"ok": False, "error": str(exc)}

    pairs = lay.plan_arrange_ops(tree, by_addr, target_ws, restore_focus=restore_addr)
    planned_tree = lay.format_node(tree)

    if dry_run:
        return {
            "ok": True,
            "action": "arrange",
            "dry_run": True,
            "workspace": target_ws,
            "tree": planned_tree,
            "dispatch_count": len(pairs),
            "dispatches": [lu for lu, _ in pairs],
        }

    ok, mode, err = _hypr_batch(pairs, runner=runner, timeout=4.0)
    if not ok:
        _recover_staged(target_ws, runner=runner)
        return {"ok": False, "error": f"Arrange batch failed (staged windows recovered): {err}"}

    updated = _hypr_json("clients", runner=runner) or []
    ws_wins = [c for c in updated if lay.workspace_id_of(c) == target_ws]
    ws_wins.sort(key=lambda c: ((c.get("at") or [0, 0])[0], (c.get("at") or [0, 0])[1]))
    final_tree = lay.format_extracted_tree(
        lay.extract_dwindle_tree([c for c in ws_wins if not c.get("floating", False)])
    )
    return {
        "ok": True,
        "action": "arrange",
        "mode": mode,
        "workspace": target_ws,
        "tree": final_tree or planned_tree,
        "dispatch_count": len(pairs),
        "windows": [
            {
                "address": c.get("address"),
                "class": c.get("class"),
                "title": c.get("title"),
                "at": c.get("at"),
                "size": c.get("size"),
            }
            for c in ws_wins
        ],
    }


def handle_window(args: dict, *, runner=None, undo_path: Path | None = None, proc_scanner=None) -> dict:
    action = str(args.get("action") or "").strip().lower()
    if action == "batch":
        return handle_batch(args, runner=runner, proc_scanner=proc_scanner)
    if action == "arrange":
        return handle_arrange(args, runner=runner, proc_scanner=proc_scanner)
    if action not in VALID_ACTIONS:
        return {"ok": False, "error": f"Unsupported window action {action!r}."}

    target = str(args.get("target") or "").strip()
    value = str(args.get("value") or "").strip()
    lay = _layout()

    clients = _hypr_json("clients", runner=runner)
    if not isinstance(clients, list):
        return {"ok": False, "error": "Could not read Hyprland windows."}
    monitors = _hypr_json("monitors", runner=runner) or []
    active = _hypr_json("activewindow", runner=runner) or {}

    if action == "list":
        mon_names = _monitor_name_map(monitors)
        return {
            "ok": True,
            "active": {
                "address": active.get("address"),
                "class": active.get("class"),
                "title": active.get("title"),
                "workspace": lay.workspace_id_of(active),
            } if active else None,
            "windows": [
                {
                    "address": c.get("address"),
                    "class": c.get("class"),
                    "title": c.get("title"),
                    "workspace": lay.workspace_id_of(c),
                    "monitor": mon_names.get(c.get("monitor"), c.get("monitor")),
                    "floating": bool(c.get("floating")),
                }
                for c in clients if c.get("mapped", True)
            ],
        }

    if action == "undo":
        saved = _load_undo(undo_path)
        if not saved or not ADDR_RE.match(str(saved.get("before", {}).get("address") or "")):
            return {"ok": False, "error": "Nothing to undo."}
        before, after = saved["before"], saved.get("after") or {}
        addr = before["address"]
        cur = _find_by_addr(clients, addr)
        if not cur:
            _save_undo(None, undo_path)
            return {"ok": False, "error": "That window is no longer open."}
        if after.get("workspace_id") is not None and lay.workspace_id_of(cur) != after.get("workspace_id"):
            return {"ok": False, "error": "That window already moved again, so undo was skipped."}
        ws = before.get("workspace_id")
        if not isinstance(ws, int) or ws < 1:
            return {"ok": False, "error": "Previous window workspace is unavailable."}
        ok, _, err = _hypr_batch([(
            f'hl.dsp.window.move({{ workspace = "{ws}", follow = true, window = "address:{addr}" }})',
            f"movetoworkspace {ws},address:{addr}",
        )], runner=runner)
        if not ok:
            return {"ok": False, "error": err or "Could not restore window."}
        _save_undo(None, undo_path)
        return {"ok": True, "action": "undo", "window": before.get("title") or before.get("class"), "workspace": ws}

    pids = [int(c["pid"]) for c in clients if isinstance(c.get("pid"), int) and c["pid"] > 0]
    procs = (proc_scanner or lay.scan_window_procs)(pids) if target and not ADDR_RE.match(target) else {}
    win, err_obj = _resolve_window(clients, active, target, procs=procs)
    if err_obj is not None:
        return err_obj
    addr = str(win.get("address") or "")
    if not ADDR_RE.match(addr):
        return {"ok": False, "error": "Window has an invalid Hyprland address."}
    before = _snapshot(win)

    prev_addr = str(active.get("address") or "")
    op_obj: dict[str, Any] = {"op": action, "target": addr, "value": value}
    if action == "move_workspace":
        op_obj["follow"] = args.get("follow", True) is not False
    elif action == "move_monitor":
        op_obj["follow"] = args.get("follow", False) is True
    pairs, cur_addr, err = _compile_single_op(op_obj, clients, monitors, active, procs, prev_addr)
    if err:
        return {"ok": False, "error": err}

    # Restore focus on non-focus actions that had to focus a background target window.
    restore_after = (
        action in ("split", "swap", "center", "resize")
        and prev_addr and ADDR_RE.match(prev_addr)
        and cur_addr != prev_addr
        and args.get("restore_focus", True) is not False
    )
    if restore_after:
        pairs.append((f'hl.dsp.focus({{ window = "address:{prev_addr}" }})', f"focuswindow address:{prev_addr}"))

    ok, mode, b_err = _hypr_batch(pairs, runner=runner)
    if not ok:
        return {"ok": False, "error": b_err or f"Hyprland rejected window {action}."}

    if action == "close":
        return {"ok": True, "action": "close", "mode": mode, "window": before["title"] or before["class"]}

    after_clients = _hypr_json("clients", runner=runner) or []
    after_win = _find_by_addr(after_clients, addr)
    if not after_win:
        return {"ok": False, "error": "Window disappeared after action."}
    after = _snapshot(after_win)
    if action == "move_workspace":
        expected_ws = _omarchy_workspace_id(monitors, win, int(value))
        if after["workspace_id"] != expected_ws:
            return {"ok": False, "error": f"Window did not move to workspace {expected_ws}."}
    if action in ("move_workspace", "move_monitor"):
        _save_undo({"before": before, "after": after}, undo_path)
    return {
        "ok": True,
        "action": action,
        "mode": mode,
        "address": addr,
        "window": after["title"] or after["class"],
        "workspace": after["workspace_id"],
        "floating": after["floating"],
        "undoable": action in ("move_workspace", "move_monitor"),
    }


# ---------- 3. Focus-free offscreen screenshots (`omarchy-shot`) ----------


def _png_dimensions(path: Path) -> tuple[int, int]:
    try:
        header = path.read_bytes()[:24]
        if len(header) >= 24 and header[:8] == b"\x89PNG\r\n\x1a\n" and header[12:16] == b"IHDR":
            return struct.unpack(">II", header[16:24])
    except OSError:
        pass
    return 0, 0


def _grim_has_toplevel(*, runner=None) -> bool:
    try:
        rc, out, err = _exec_cmd(["grim", "-h"], runner=runner, timeout=1.5)
        text = f"{out}\n{err}"
        return "-T" in text or "--toplevel" in text
    except Exception:
        return False


def _scale_png(path: Path, max_width: int, *, runner=None) -> bool:
    w, h = _png_dimensions(path)
    if w > 0 and w <= max_width:
        return True
    if runner is None:
        try:
            from PIL import Image
            with Image.open(path) as im:
                if im.width > max_width:
                    nh = max(1, round(im.height * (max_width / im.width)))
                    im.resize((max_width, nh), Image.Resampling.LANCZOS).save(path, "PNG")
            return True
        except Exception:
            pass
    if shutil.which("magick") or runner is not None:
        rc, _, _ = _exec_cmd(["magick", str(path), "-resize", f"{max_width}x>", str(path)], runner=runner, timeout=5.0)
        if rc == 0:
            return True
    if shutil.which("ffmpeg") or runner is not None:
        tmp = path.with_suffix(".scaled.png")
        if tmp.is_symlink():
            return False
        rc, _, _ = _exec_cmd(
            ["ffmpeg", "-y", "-v", "error", "-i", str(path), "-vf", f"scale='min({max_width},iw)':-2", str(tmp)],
            runner=runner, timeout=5.0,
        )
        if rc == 0 and tmp.exists() and not tmp.is_symlink():
            os.replace(tmp, path)
            return True
        if not tmp.is_symlink():
            tmp.unlink(missing_ok=True)
    return False


def _composite_workspace_png(
    out_path: Path,
    mon: dict[str, Any],
    entries: list[dict[str, Any]],
    *,
    runner=None,
) -> bool:
    mx = int(mon.get("x") or 0)
    my = int(mon.get("y") or 0)
    mw, mh = _logical_monitor_size(mon)
    captured_entries = [e for e in entries if e.get("file") and Path(e["file"]).is_file() and Path(e["file"]).stat().st_size > 0]
    if not captured_entries:
        return False

    if runner is None:
        try:
            from PIL import Image, ImageDraw
            canvas = Image.new("RGB", (mw, mh), (18, 18, 22))
            draw = ImageDraw.Draw(canvas)
            for e in entries:
                rx, ry = int(e["x"]) - mx, int(e["y"]) - my
                rw, rh = max(1, int(e["w"])), max(1, int(e["h"]))
                fpath = e.get("file")
                if fpath and Path(fpath).is_file() and Path(fpath).stat().st_size > 0:
                    try:
                        with Image.open(fpath) as im:
                            im = im.convert("RGB")
                            if im.size != (rw, rh):
                                im = im.resize((rw, rh), Image.Resampling.LANCZOS)
                            canvas.paste(im, (rx, ry))
                            continue
                    except Exception:
                        pass
                draw.rectangle([rx, ry, rx + rw - 1, ry + rh - 1], fill=(34, 36, 44), outline=(96, 104, 122), width=2)
            canvas.save(out_path, "PNG")
            return out_path.is_file() and out_path.stat().st_size > 0
        except Exception:
            pass

    if shutil.which("magick") or runner is not None:
        cmd = ["magick", "-size", f"{mw}x{mh}", "xc:#121216"]
        for e in captured_entries:
            rx, ry = int(e["x"]) - mx, int(e["y"]) - my
            rw, rh = max(1, int(e["w"])), max(1, int(e["h"]))
            ox = f"+{rx}" if rx >= 0 else str(rx)
            oy = f"+{ry}" if ry >= 0 else str(ry)
            cmd.extend(["(", str(e["file"]), "-resize", f"{rw}x{rh}!", ")", "-geometry", f"{ox}{oy}", "-composite"])
        cmd.append(str(out_path))
        rc, _, _ = _exec_cmd(cmd, runner=runner, timeout=6.0)
        if rc == 0 and (out_path.is_file() and out_path.stat().st_size > 0 or runner is not None):
            return True

    if shutil.which("ffmpeg") or runner is not None:
        cmd = ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"color=c=#121216:s={mw}x{mh}"]
        for e in captured_entries:
            cmd.extend(["-i", str(e["file"])])
        filters: list[str] = []
        prev = "[0:v]"
        for i, e in enumerate(captured_entries, start=1):
            rx, ry = int(e["x"]) - mx, int(e["y"]) - my
            rw, rh = max(1, int(e["w"])), max(1, int(e["h"]))
            filters.append(f"[{i}:v]scale={rw}:{rh}[w{i}]")
            nxt = f"[c{i}]"
            filters.append(f"{prev}[w{i}]overlay={rx}:{ry}{nxt}")
            prev = nxt
        cmd.extend(["-filter_complex", ";".join(filters), "-map", prev, "-frames:v", "1", str(out_path)])
        rc, _, _ = _exec_cmd(cmd, runner=runner, timeout=6.0)
        if rc == 0 and (out_path.is_file() and out_path.stat().st_size > 0 or runner is not None):
            return True
    return False


def _screenshots_allowed() -> bool:
    """Honor Rook's screenshots setting from settings.json."""
    cfg_dir = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "rook"
    path = cfg_dir / "settings.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    if isinstance(data, dict) and str(data.get("screenshots") or "").strip().lower() == "off":
        return False
    return True


def _rook_is_dark() -> bool:
    """Honor Rook's active dark mode from dark.json (matching rook.py gone_dark: active and not hold)."""
    state_dir = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "rook"
    path = state_dir / "dark.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict) or data.get("hold"):
        return False
    until = data.get("until")
    if until is not None:
        try:
            if float(until) <= time.time():
                return False
        except (TypeError, ValueError):
            return False
    return "since" in data


def _shots_dir() -> Path:
    rt = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    base = Path(rt) / "rook-shots"
    if base.is_symlink():
        raise OSError("rook-shots must not be a symlink")
    base.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(base, 0o700)
    except OSError:
        pass
    return base.resolve()


def _default_shot_path() -> Path:
    base = _shots_dir()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return base / f"omarchy-shot-{stamp}-{os.getpid()}.png"


def _resolve_shot_path(out_raw: str) -> tuple[Path | None, str | None]:
    """Keep every omarchy-shot output strictly inside rook-shots as a regular .png path."""
    try:
        base = _shots_dir()
    except OSError as exc:
        return None, f"Could not prepare rook-shots directory: {exc}"
    if not out_raw:
        return _default_shot_path(), None
    if any(ch in out_raw for ch in ("\x00", "\n", "\r")):
        return None, "Invalid screenshot output path."
    raw = Path(out_raw).expanduser()
    if ".." in raw.parts:
        return None, "Output path must stay inside the rook-shots directory."
    candidate = raw if raw.is_absolute() else (base / raw)
    if candidate.suffix.lower() != ".png":
        return None, "Output path must end with .png inside the rook-shots directory."
    if candidate.is_symlink():
        return None, "Output path must not target a symlink."
    resolved_parent = candidate.parent.resolve(strict=False)
    resolved = resolved_parent / candidate.name
    if not resolved.is_relative_to(base) or resolved == base:
        return None, f"Output path must stay inside {base}."
    # Reject any symlink component inside rook-shots (both raw and resolved segments).
    for check_rel in (resolved.relative_to(base),):
        cur = base
        for part in check_rel.parts:
            cur = cur / part
            if cur.is_symlink():
                return None, "Output path must not traverse or target a symlink."
    if candidate.is_relative_to(base):
        cur = base
        for part in candidate.relative_to(base).parts:
            cur = cur / part
            if cur.is_symlink():
                return None, "Output path must not traverse or target a symlink."
    if resolved.exists() and (resolved.is_dir() or resolved.is_symlink()):
        return None, "Output path must be a regular .png file inside rook-shots."
    return resolved, None


def handle_shot(
    args: dict,
    *,
    runner=None,
    proc_scanner=None,
    screenshots_allowed: bool | None = None,
    dark_mode: bool | None = None,
) -> dict:
    """Take a focus-free Wayland screenshot via grim (visible or offscreen grim -T), zero clipboard touch."""
    lay = _layout()
    allowed = _screenshots_allowed() if screenshots_allowed is None else bool(screenshots_allowed)
    if not allowed:
        return {"ok": False, "blocked": True, "error": "Screenshots are turned off in Rook's settings."}
    is_dark = _rook_is_dark() if dark_mode is None else bool(dark_mode)
    if is_dark:
        return {"ok": False, "blocked": True, "error": "Screenshots are blocked while Rook is in dark mode."}

    win_q = str(args.get("window") or args.get("match") or "").strip()
    ws_q = str(args.get("workspace") or "").strip()
    mon_q = str(args.get("monitor") or "").strip()
    region_q = str(args.get("region") or "").strip()
    peek = bool(args.get("peek", False))
    scale_raw = args.get("scale")
    out_raw = str(args.get("out") or "").strip()

    selectors = sum(bool(x) for x in (win_q, ws_q, mon_q, region_q))
    if selectors > 1:
        return {"ok": False, "error": "Specify only one of window, workspace, monitor, or region."}

    scale_w: int | None = None
    if scale_raw not in (None, ""):
        try:
            scale_w = int(scale_raw)
        except (TypeError, ValueError):
            return {"ok": False, "error": f"Invalid scale width {scale_raw!r}."}
        if not (160 <= scale_w <= 7680):
            return {"ok": False, "error": "scale width must be between 160 and 7680."}

    if runner is None and not shutil.which("grim"):
        return {"ok": False, "error": "grim is required for omarchy-shot."}

    out_path, out_err = _resolve_shot_path(out_raw)
    if out_err or out_path is None:
        return {"ok": False, "blocked": True, "error": out_err or "Invalid screenshot output path."}
    out_path.parent.mkdir(parents=True, exist_ok=True)

    monitors = _hypr_json("monitors", runner=runner) or []
    clients = _hypr_json("clients", runner=runner) or []
    vis_ws_ids = _active_ws_ids(monitors)
    mon_names = _monitor_name_map(monitors)

    target_desc = ""
    capture_mode = ""
    resolved_ws: int | None = None
    resolved_mon = ""
    win_meta: dict[str, Any] | None = None
    match_count = 1

    if win_q:
        if ADDR_RE.match(win_q):
            win = _find_by_addr(clients, win_q)
            if not win:
                return {"ok": False, "error": f"Window not found: {win_q}"}
        else:
            pids = [int(c["pid"]) for c in clients if isinstance(c.get("pid"), int) and c["pid"] > 0]
            procs = (proc_scanner or lay.scan_window_procs)(pids)
            ranked = _rank_window_matches(clients, win_q, vis_ws_ids, procs)
            if not ranked:
                return {"ok": False, "error": f"No open window matches {win_q!r}."}
            match_count = len(ranked)
            win = ranked[0]

        if _is_sensitive_window(str(win.get("class") or ""), str(win.get("title") or "")):
            return {"ok": False, "blocked": True, "error": "Refused to capture a password manager window."}

        addr = str(win.get("address") or "")
        at = win.get("at") or [0, 0]
        sz = win.get("size") or [0, 0]
        geom = f"{int(at[0])},{int(at[1])} {int(sz[0])}x{int(sz[1])}"
        stable_id = str(win.get("stableId") or "")
        is_vis = _is_window_visible(win, vis_ws_ids)
        resolved_ws = lay.workspace_id_of(win)
        resolved_mon = mon_names.get(win.get("monitor"), "")
        target_desc = f"window:{addr}"
        win_meta = {
            "address": addr,
            "class": win.get("class") or "",
            "title": win.get("title") or "",
            "workspace_id": resolved_ws,
            "visible": is_vis,
        }

        if is_vis and int(sz[0]) > 0 and int(sz[1]) > 0:
            rc, _, err = _exec_cmd(["grim", "-g", geom, str(out_path)], runner=runner, timeout=3.0)
            if rc != 0:
                return {"ok": False, "error": err or f"grim failed capturing visible window {addr}."}
            capture_mode = "window-visible"
        else:
            captured = False
            if stable_id and _grim_has_toplevel(runner=runner):
                rc, _, _ = _exec_cmd(["grim", "-T", stable_id, str(out_path)], runner=runner, timeout=3.5)
                if rc == 0 and (runner is not None or (out_path.is_file() and out_path.stat().st_size > 0)):
                    captured = True
                    capture_mode = "window-offscreen"
            if not captured:
                out_path.unlink(missing_ok=True)
                if not peek:
                    return {
                        "ok": False,
                        "error": (
                            f"Window {addr} ({win.get('class')}) is on hidden workspace {resolved_ws} "
                            "and offscreen capture did not return a frame. Pass peek=true to briefly switch and restore."
                        ),
                    }
                if resolved_ws is None:
                    return {"ok": False, "error": "Cannot peek a window without a numeric workspace ID."}
                act_ws = _hypr_json("activeworkspace", runner=runner) or {}
                act_win = _hypr_json("activewindow", runner=runner) or {}
                prev_ws = act_ws.get("id")
                prev_focus = str(act_win.get("address") or "")
                try:
                    ok_go, _, _ = _hypr_batch([(
                        f'hl.dsp.focus({{ workspace = "{resolved_ws}" }})',
                        f"workspace {resolved_ws}",
                    )], runner=runner)
                    if not ok_go:
                        return {"ok": False, "error": f"Could not switch to workspace {resolved_ws} for peek."}
                    if runner is None:
                        time.sleep(0.15)
                    live = _find_by_addr(_hypr_json("clients", runner=runner) or [], addr) or win
                    lat, lsz = live.get("at") or at, live.get("size") or sz
                    lgeom = f"{int(lat[0])},{int(lat[1])} {int(lsz[0])}x{int(lsz[1])}"
                    rc, _, err = _exec_cmd(["grim", "-g", lgeom, str(out_path)], runner=runner, timeout=3.0)
                    if rc != 0:
                        return {"ok": False, "error": err or "grim failed during peek."}
                    capture_mode = "window-peek"
                finally:
                    restore_pairs: list[tuple[str, str]] = []
                    if isinstance(prev_ws, int):
                        restore_pairs.append((f'hl.dsp.focus({{ workspace = "{prev_ws}" }})', f"workspace {prev_ws}"))
                    if prev_focus and ADDR_RE.match(prev_focus):
                        restore_pairs.append((f'hl.dsp.focus({{ window = "address:{prev_focus}" }})', f"focuswindow address:{prev_focus}"))
                    if restore_pairs:
                        _hypr_batch(restore_pairs, runner=runner)

    elif ws_q:
        vis_mon = next(
            (m for m in monitors
             if str((m.get("activeWorkspace") or {}).get("id")) == ws_q
             or str((m.get("activeWorkspace") or {}).get("name") or "") == ws_q),
            None,
        )
        if vis_mon:
            mon_name = str(vis_mon["name"])
            resolved_mon = mon_name
            resolved_ws = (vis_mon.get("activeWorkspace") or {}).get("id")
            rc, _, err = _exec_cmd(["grim", "-o", mon_name, str(out_path)], runner=runner, timeout=3.0)
            if rc != 0:
                return {"ok": False, "error": err or f"grim failed capturing monitor {mon_name}."}
            target_desc = f"workspace:{resolved_ws}:{mon_name}"
            capture_mode = "workspace-visible"
        else:
            workspaces = _hypr_json("workspaces", runner=runner) or []
            ws_obj = next((w for w in workspaces if str(w.get("id")) == ws_q or str(w.get("name") or "") == ws_q), None)
            if ws_obj is None and not ws_q.lstrip("-").isdigit():
                return {"ok": False, "error": f"Workspace not found: {ws_q}"}
            resolved_ws = int(ws_obj["id"]) if ws_obj and isinstance(ws_obj.get("id"), int) else int(ws_q)
            mon_name = str((ws_obj or {}).get("monitor") or "")
            mon_obj = next((m for m in monitors if m.get("name") == mon_name), None)
            if mon_obj is None and monitors:
                mon_obj = next((m for m in monitors if m.get("focused")), monitors[0])
            if mon_obj is None:
                return {"ok": False, "error": f"No monitor found for workspace {ws_q}."}
            resolved_mon = str(mon_obj["name"])
            ws_wins = [
                c for c in clients
                if (lay.workspace_id_of(c) == resolved_ws or lay.workspace_name_of(c) == ws_q)
                and c.get("mapped", True) and not c.get("hidden", False)
            ]
            ws_wins.sort(key=lambda c: (
                2 if c.get("fullscreen") else (1 if c.get("floating") else 0),
                -int(c.get("focusHistoryID") or 0),
            ))
            captured = False
            if ws_wins and _grim_has_toplevel(runner=runner):
                with tempfile.TemporaryDirectory(prefix="rook-ws-shot-") as tmp_dir:
                    entries: list[dict[str, Any]] = []
                    for idx, c in enumerate(ws_wins):
                        if _is_sensitive_window(str(c.get("class") or ""), str(c.get("title") or "")):
                            continue
                        sid = str(c.get("stableId") or "")
                        wfile = Path(tmp_dir) / f"w{idx}.png"
                        got_file = ""
                        if sid:
                            rc, _, _ = _exec_cmd(["grim", "-T", sid, str(wfile)], runner=runner, timeout=2.5)
                            if rc == 0 and (runner is not None or (wfile.is_file() and wfile.stat().st_size > 0)):
                                got_file = str(wfile)
                        at = c.get("at") or [0, 0]
                        sz = c.get("size") or [1, 1]
                        entries.append({
                            "file": got_file,
                            "x": int(at[0]),
                            "y": int(at[1]),
                            "w": int(sz[0]),
                            "h": int(sz[1]),
                            "class": c.get("class") or "",
                            "title": c.get("title") or "",
                        })
                    if _composite_workspace_png(out_path, mon_obj, entries, runner=runner):
                        captured = True
                        capture_mode = "workspace-offscreen"
            if not captured:
                out_path.unlink(missing_ok=True)
                if not peek:
                    return {
                        "ok": False,
                        "error": (
                            f"Workspace {resolved_ws} is hidden and offscreen compositing returned no frame. "
                            "Pass peek=true to briefly switch, capture, and restore."
                        ),
                    }
                prev_ws = (mon_obj.get("activeWorkspace") or {}).get("id")
                prev_focus = str((_hypr_json("activewindow", runner=runner) or {}).get("address") or "")
                try:
                    ok_go, _, _ = _hypr_batch([(
                        f'hl.dsp.focus({{ workspace = "{resolved_ws}" }})',
                        f"workspace {resolved_ws}",
                    )], runner=runner)
                    if not ok_go:
                        return {"ok": False, "error": f"Could not switch to workspace {resolved_ws} for peek."}
                    if runner is None:
                        time.sleep(0.15)
                    rc, _, err = _exec_cmd(["grim", "-o", resolved_mon, str(out_path)], runner=runner, timeout=3.0)
                    if rc != 0:
                        return {"ok": False, "error": err or "grim failed during workspace peek."}
                    capture_mode = "workspace-peek"
                finally:
                    restore_pairs = []
                    if isinstance(prev_ws, int):
                        restore_pairs.append((f'hl.dsp.focus({{ workspace = "{prev_ws}" }})', f"workspace {prev_ws}"))
                    if prev_focus and ADDR_RE.match(prev_focus):
                        restore_pairs.append((f'hl.dsp.focus({{ window = "address:{prev_focus}" }})', f"focuswindow address:{prev_focus}"))
                    if restore_pairs:
                        _hypr_batch(restore_pairs, runner=runner)
            target_desc = f"workspace:{resolved_ws}:{resolved_mon}"

    elif region_q:
        m_c = REGION_COMMA_RE.match(region_q)
        m_g = REGION_GRIM_RE.match(region_q)
        if m_c:
            geom = f"{m_c.group(1)},{m_c.group(2)} {m_c.group(3)}x{m_c.group(4)}"
        elif m_g:
            geom = f"{m_g.group(1)},{m_g.group(2)} {m_g.group(3)}x{m_g.group(4)}"
        else:
            return {"ok": False, "error": "Supply region as X,Y,W,H or 'X,Y WxH'."}
        rc, _, err = _exec_cmd(["grim", "-g", geom, str(out_path)], runner=runner, timeout=3.0)
        if rc != 0:
            return {"ok": False, "error": err or "grim failed capturing region."}
        target_desc = f"region:{geom}"
        capture_mode = "region"

    else:
        mon = _resolve_monitor(monitors, mon_q) if mon_q else next((m for m in monitors if m.get("focused")), monitors[0] if monitors else None)
        if not mon or not MONITOR_RE.match(str(mon.get("name") or "")):
            return {"ok": False, "error": f"Monitor not found: {mon_q or 'focused'}"}
        resolved_mon = str(mon["name"])
        resolved_ws = (mon.get("activeWorkspace") or {}).get("id")
        rc, _, err = _exec_cmd(["grim", "-o", resolved_mon, str(out_path)], runner=runner, timeout=3.0)
        if rc != 0:
            return {"ok": False, "error": err or f"grim failed capturing monitor {resolved_mon}."}
        target_desc = f"monitor:{resolved_mon}"
        capture_mode = "monitor"

    if scale_w is not None:
        _scale_png(out_path, scale_w, runner=runner)

    if out_path.is_file():
        try:
            os.chmod(out_path, 0o600)
        except OSError:
            pass
    w, h = _png_dimensions(out_path)
    nbytes = out_path.stat().st_size if out_path.is_file() else 0
    res: dict[str, Any] = {
        "ok": True,
        "path": str(out_path),
        "target": target_desc,
        "mode": capture_mode,
        "width": w,
        "height": h,
        "bytes": nbytes,
    }
    if resolved_ws is not None:
        res["workspace_id"] = resolved_ws
    if resolved_mon:
        res["monitor"] = resolved_mon
    if win_meta is not None:
        res["window"] = win_meta
    if match_count > 1:
        res["matches"] = match_count
    return res


# ---------- 4. Launch and wait for Hyprland window (`omarchy-launch`) ----------


def _validate_url(url: str) -> str | None:
    clean = url.strip()
    if any(ch.isspace() or ord(ch) < 32 for ch in clean):
        return None
    parsed = urlsplit(clean)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return None
    return clean


def handle_launch(
    args: dict,
    *,
    runner=None,
    spawner=None,
    sleeper=None,
    allow_tui: bool = True,
) -> dict:
    """Launch a single named app, http(s) URL, or TUI app and optionally wait until its Hyprland window maps."""
    lay = _layout()
    target = str(args.get("target") or "").strip()
    if not target or any(ch in target for ch in ("\n", "\r", "\x00")):
        return {"ok": False, "error": "Supply a valid non-empty launch target."}

    kind = str(args.get("kind") or "").strip().lower()
    if not kind:
        kind = "url" if target.lower().startswith(("http://", "https://")) else "app"
    allowed_kinds = ("app", "url", "tui") if allow_tui else ("app", "url")
    if kind not in allowed_kinds:
        return {
            "ok": False,
            "error": f"Unsupported launch kind {kind!r} (use {', '.join(allowed_kinds)}).",
        }

    wait_win = args.get("wait", True) is not False
    try:
        timeout_s = float(args.get("timeout_s", args.get("timeout", 8.0)))
    except (TypeError, ValueError):
        return {"ok": False, "error": "timeout_s must be a number."}
    timeout_s = max(0.5, min(30.0, timeout_s))

    argv: list[str]
    if kind == "url":
        clean_url = _validate_url(target)
        if not clean_url:
            return {"ok": False, "error": "URL launch requires a valid http:// or https:// URL."}
        if shutil.which("omarchy-launch-browser") or spawner is not None:
            argv = ["omarchy-launch-browser", "--new-window", clean_url]
        else:
            argv = ["xdg-open", clean_url]
    elif kind == "tui":
        if not APP_NAME_RE.fullmatch(target):
            return {"ok": False, "error": "TUI launch requires a single app name with no arguments or flags."}
        if shutil.which("omarchy-launch-tui") or spawner is not None:
            argv = ["omarchy-launch-tui", target]
        else:
            return {"ok": False, "error": "omarchy-launch-tui is required to launch TUI apps."}
    else:
        if not APP_NAME_RE.fullmatch(target):
            return {"ok": False, "error": "App launch requires a single app name with no arguments or flags."}
        if shutil.which("omarchy-launch-or-focus") or spawner is not None:
            argv = ["omarchy-launch-or-focus", target]
        else:
            return {"ok": False, "error": "omarchy-launch-or-focus is required to launch apps."}

    before_clients = _hypr_json("clients", runner=runner) or [] if wait_win else []
    before_addrs = {str(c.get("address") or "") for c in before_clients}
    before_active = str((_hypr_json("activewindow", runner=runner) or {}).get("address") or "") if wait_win else ""

    t0 = time.monotonic()
    try:
        if spawner is not None:
            spawner(argv)
        else:
            subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env=_ensure_hypr_env(),
            )
    except OSError as exc:
        return {"ok": False, "error": f"Could not launch {argv[0]}: {exc}"}

    if not wait_win:
        return {"ok": True, "launched": True, "waited": False, "kind": kind, "argv": argv}

    monitors = _hypr_json("monitors", runner=runner) or []
    mon_names = _monitor_name_map(monitors)
    sleep_fn = sleeper or time.sleep
    deadline = t0 + timeout_s

    while True:
        cur_clients = _hypr_json("clients", runner=runner) or []
        for c in cur_clients:
            addr = str(c.get("address") or "")
            if addr and addr not in before_addrs and c.get("mapped", True):
                elapsed_ms = round((time.monotonic() - t0) * 1000)
                return {
                    "ok": True,
                    "launched": True,
                    "waited": True,
                    "kind": kind,
                    "elapsed_ms": elapsed_ms,
                    "window": {
                        "address": addr,
                        "class": c.get("class") or "",
                        "title": c.get("title") or "",
                        "workspace_id": lay.workspace_id_of(c),
                        "monitor": mon_names.get(c.get("monitor"), str(c.get("monitor") or "")),
                        "at": list(c.get("at") or [0, 0]),
                        "size": list(c.get("size") or [0, 0]),
                        "pid": c.get("pid"),
                    },
                }
        if kind == "app":
            cur_act = _hypr_json("activewindow", runner=runner) or {}
            act_addr = str(cur_act.get("address") or "")
            if act_addr and act_addr != before_active:
                hay = f"{cur_act.get('class', '')} {cur_act.get('title', '')}".casefold()
                if any(tok.casefold() in hay for tok in shlex.split(target)):
                    elapsed_ms = round((time.monotonic() - t0) * 1000)
                    return {
                        "ok": True,
                        "launched": True,
                        "waited": True,
                        "focused_existing": True,
                        "kind": kind,
                        "elapsed_ms": elapsed_ms,
                        "window": {
                            "address": act_addr,
                            "class": cur_act.get("class") or "",
                            "title": cur_act.get("title") or "",
                            "workspace_id": lay.workspace_id_of(cur_act),
                            "monitor": mon_names.get(cur_act.get("monitor"), str(cur_act.get("monitor") or "")),
                            "at": list(cur_act.get("at") or [0, 0]),
                            "size": list(cur_act.get("size") or [0, 0]),
                            "pid": cur_act.get("pid"),
                        },
                    }
        if time.monotonic() >= deadline:
            break
        sleep_fn(0.1)

    return {
        "ok": False,
        "launched": True,
        "timed_out": True,
        "kind": kind,
        "error": f"Timed out after {timeout_s:g}s waiting for a new Hyprland window.",
    }


# ---------- Relay CLI + front_tools entrypoints ----------


def _read_stdin_json() -> dict[str, Any]:
    if sys.stdin.isatty():
        return {}
    raw = sys.stdin.read()
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def run_omarchy_state(argv: list[str]):
    if not argv or (len(argv) == 1 and argv[0] in FRONT_TOOL_NAMES):
        args = _read_stdin_json()
        as_text = False
    else:
        args = {}
        as_text = False
        i = 0
        while i < len(argv):
            tok = argv[i]
            if tok in ("-s", "--scope") and i + 1 < len(argv):
                args["scope"] = argv[i + 1]
                i += 2
            elif tok.startswith("--scope="):
                args["scope"] = tok.split("=", 1)[1]
                i += 1
            elif tok in ("-w", "--workspace") and i + 1 < len(argv):
                args["workspace"] = argv[i + 1]
                i += 2
            elif tok.startswith("--workspace="):
                args["workspace"] = tok.split("=", 1)[1]
                i += 1
            elif tok == "--no-proc":
                args["include_proc"] = False
                i += 1
            elif tok == "--text":
                as_text = True
                i += 1
            elif tok in ("-j", "--json"):
                as_text = False
                i += 1
            else:
                print(json.dumps({"ok": False, "error": f"Unknown option {tok!r}."}))
                sys.exit(1)
    res = handle_state(args)
    if as_text and res.get("ok"):
        print(_format_state_text(res))
    else:
        print(json.dumps(res))
    if not res.get("ok"):
        sys.exit(1)


def run_omarchy_window(argv: list[str]):
    if not argv or (len(argv) == 1 and argv[0] in FRONT_TOOL_NAMES):
        args = _read_stdin_json()
        if argv and argv[0] == "window_batch":
            args["action"] = "batch"
        elif argv and argv[0] == "window_arrange":
            args["action"] = "arrange"
    else:
        sub = argv[0].strip().lower()
        rest = argv[1:]
        if sub == "batch":
            if rest and rest[0].startswith("{"):
                args = json.loads(rest[0])
                args["action"] = "batch"
            elif rest:
                ops = [a for a in rest if not a.startswith("--")]
                args = {
                    "action": "batch",
                    "ops": ops,
                    "restore_focus": "--no-restore" not in rest,
                    "dry_run": "--dry-run" in rest,
                }
            else:
                args = _read_stdin_json()
                args["action"] = "batch"
        elif sub == "arrange":
            args = {"action": "arrange"}
            i = 0
            while i < len(rest):
                tok = rest[i]
                if tok in ("-w", "--workspace") and i + 1 < len(rest):
                    args["workspace"] = rest[i + 1]
                    i += 2
                elif tok.startswith("--workspace="):
                    args["workspace"] = tok.split("=", 1)[1]
                    i += 1
                elif tok == "--append-rest":
                    args["append_rest"] = True
                    i += 1
                elif tok == "--focus" and i + 1 < len(rest):
                    args["focus"] = rest[i + 1]
                    i += 2
                elif tok == "--no-restore":
                    args["restore_focus"] = False
                    i += 1
                elif tok == "--dry-run":
                    args["dry_run"] = True
                    i += 1
                elif not tok.startswith("-") and "spec" not in args:
                    args["spec"] = tok
                    i += 1
                else:
                    print(json.dumps({"ok": False, "error": f"Unknown arrange option {tok!r}."}))
                    sys.exit(1)
        else:
            args = {"action": sub}
            i = 0
            pos: list[str] = []
            while i < len(rest):
                tok = rest[i]
                if tok in ("-t", "--target") and i + 1 < len(rest):
                    args["target"] = rest[i + 1]
                    i += 2
                elif tok in ("-v", "--value") and i + 1 < len(rest):
                    args["value"] = rest[i + 1]
                    i += 2
                elif tok == "--no-restore":
                    args["restore_focus"] = False
                    i += 1
                elif tok == "--follow":
                    args["follow"] = True
                    i += 1
                elif tok == "--silent":
                    args["follow"] = False
                    i += 1
                else:
                    pos.append(tok)
                    i += 1
            if pos and "target" not in args:
                args["target"] = pos[0]
            if len(pos) > 1 and "value" not in args:
                args["value"] = pos[1]

    res = handle_window(args if isinstance(args, dict) else {})
    print(json.dumps(res))
    if not res.get("ok") and not res.get("ambiguous"):
        sys.exit(1)


def run_omarchy_shot(argv: list[str]):
    if not argv or (len(argv) == 1 and argv[0] in FRONT_TOOL_NAMES):
        args = _read_stdin_json()
    else:
        args = {}
        i = 0
        while i < len(argv):
            tok = argv[i]
            if tok in ("-w", "--window", "--match") and i + 1 < len(argv):
                args["window"] = argv[i + 1]
                i += 2
            elif tok.startswith(("--window=", "--match=")):
                args["window"] = tok.split("=", 1)[1]
                i += 1
            elif tok in ("-W", "--workspace") and i + 1 < len(argv):
                args["workspace"] = argv[i + 1]
                i += 2
            elif tok.startswith("--workspace="):
                args["workspace"] = tok.split("=", 1)[1]
                i += 1
            elif tok in ("-m", "--monitor") and i + 1 < len(argv):
                args["monitor"] = argv[i + 1]
                i += 2
            elif tok.startswith("--monitor="):
                args["monitor"] = tok.split("=", 1)[1]
                i += 1
            elif tok in ("-r", "--region") and i + 1 < len(argv):
                args["region"] = argv[i + 1]
                i += 2
            elif tok.startswith("--region="):
                args["region"] = tok.split("=", 1)[1]
                i += 1
            elif tok in ("-s", "--scale") and i + 1 < len(argv):
                args["scale"] = argv[i + 1]
                i += 2
            elif tok.startswith("--scale="):
                args["scale"] = tok.split("=", 1)[1]
                i += 1
            elif tok in ("-o", "--out") and i + 1 < len(argv):
                args["out"] = argv[i + 1]
                i += 2
            elif tok.startswith("--out="):
                args["out"] = tok.split("=", 1)[1]
                i += 1
            elif tok == "--peek":
                args["peek"] = True
                i += 1
            elif tok in ("-j", "--json"):
                i += 1
            else:
                print(json.dumps({"ok": False, "error": f"Unknown shot option {tok!r}."}))
                sys.exit(1)

    res = handle_shot(args)
    print(json.dumps(res))
    if not res.get("ok"):
        sys.exit(1)


def run_omarchy_launch(argv: list[str]):
    from_front_tool = not argv or (len(argv) == 1 and argv[0] in FRONT_TOOL_NAMES)
    if from_front_tool:
        args = _read_stdin_json()
    else:
        args = {"wait": False}
        parts: list[str] = []
        i = 0
        while i < len(argv):
            tok = argv[i]
            if tok in ("--url", "--webapp"):
                args["kind"] = "url"
                i += 1
            elif tok == "--tui":
                args["kind"] = "tui"
                i += 1
            elif tok == "--app":
                args["kind"] = "app"
                i += 1
            elif tok == "--wait":
                args["wait"] = True
                i += 1
            elif tok == "--no-wait":
                args["wait"] = False
                i += 1
            elif tok == "--timeout" and i + 1 < len(argv):
                args["timeout_s"] = argv[i + 1]
                i += 2
            elif tok.startswith("--timeout="):
                args["timeout_s"] = tok.split("=", 1)[1]
                i += 1
            elif tok in ("-j", "--json"):
                i += 1
            elif tok == "--":
                parts.extend(argv[i + 1:])
                break
            elif tok.startswith("-"):
                print(json.dumps({"ok": False, "error": f"Unknown launch option {tok!r}."}))
                sys.exit(1)
            else:
                parts.append(tok)
                i += 1
        args["target"] = " ".join(parts)

    res = handle_launch(args, allow_tui=not from_front_tool)
    print(json.dumps(res))
    if not res.get("ok"):
        sys.exit(1)


COMMANDS = {
    "omarchy-state": run_omarchy_state,
    "omarchy-window": run_omarchy_window,
    "omarchy-shot": run_omarchy_shot,
    "omarchy-launch": run_omarchy_launch,
}


# ---------- Unit checks (`scripts/release-checks omarchy-window`) ----------


def _make_tiny_png(w: int, h: int) -> bytes:
    """Minimal valid 24-byte PNG header with IHDR dimensions for testing."""
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", w, h) + b"\x08\x02\x00\x00\x00"


def _check():
    from types import SimpleNamespace

    lay = _layout()
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        ufile = td_path / "undo.json"
        state = {
            "monitors": [
                {"id": 0, "name": "eDP-1", "x": 5120, "y": 190, "width": 3200, "height": 2000,
                 "scale": 1.6, "transform": 0, "focused": False, "activeWorkspace": {"id": 5, "name": "5"}},
                {"id": 1, "name": "DP-1", "x": 1790, "y": 1440, "width": 1540, "height": 720,
                 "scale": 1.0, "transform": 0, "focused": False, "activeWorkspace": {"id": 6, "name": "6"}},
                {"id": 2, "name": "DP-2", "x": 0, "y": 0, "width": 5120, "height": 1440,
                 "scale": 1.0, "transform": 0, "focused": True, "activeWorkspace": {"id": 12, "name": "12"}},
            ],
            "clients": [
                {"address": "0xabc1", "stableId": "18000001", "class": "chromium", "initialClass": "chromium",
                 "title": "Docs", "workspace": {"id": 12, "name": "12"}, "monitor": 2, "at": [0, 0], "size": [2560, 1440],
                 "floating": False, "fullscreen": 0, "mapped": True, "hidden": False, "pid": 101, "focusHistoryID": 1},
                {"address": "0xabc2", "stableId": "18000002", "class": "chromium", "initialClass": "chromium",
                 "title": "Mail", "workspace": {"id": 11, "name": "11"}, "monitor": 2, "at": [0, 0], "size": [2560, 1440],
                 "floating": False, "fullscreen": 0, "mapped": True, "hidden": False, "pid": 102, "focusHistoryID": 3},
                {"address": "0xdef3", "stableId": "18000003", "class": "Alacritty", "initialClass": "Alacritty",
                 "title": "Shell", "workspace": {"id": 12, "name": "12"}, "monitor": 2, "at": [2560, 0], "size": [2560, 1440],
                 "floating": False, "fullscreen": 0, "mapped": True, "hidden": False, "pid": 103, "focusHistoryID": 0},
                {"address": "0x9999", "stableId": "18000009", "class": "org.omarchy.agent", "initialClass": "org.omarchy.agent",
                 "title": "qconsole", "workspace": {"name": "special:qconsole", "type": "special"}, "monitor": 0,
                 "at": [5200, 210], "size": [1200, 600], "floating": False, "fullscreen": 0, "mapped": True, "hidden": False, "pid": 109},
                {"address": "0x7777", "stableId": "18000007", "class": "1password", "initialClass": "1password",
                 "title": "1Password", "workspace": {"id": 5, "name": "5"}, "monitor": 0, "at": [5120, 190], "size": [900, 700],
                 "floating": False, "fullscreen": 0, "mapped": True, "hidden": False, "pid": 107},
            ],
            "workspaces": [
                {"id": 11, "name": "11", "monitor": "DP-2"},
                {"id": 12, "name": "12", "monitor": "DP-2"},
            ],
            "active": "0xdef3",
            "batches": [],
            "grims": [],
            "magicks": [],
            "fail_lua": False,
            "fail_all_batch": False,
            "recording": False,
            "launch_polls": 0,
        }

        def fake_procs(pids):
            mapping = {101: "chromium", 102: "chromium", 103: "nvim main.py", 109: "codex"}
            return {p: mapping[p] for p in pids if p in mapping}

        def fake_runner(cmd, timeout):
            if cmd[0] == "omarchy" and cmd[1:4] == ["capture", "screenrecording", "--status"]:
                return SimpleNamespace(returncode=0 if state["recording"] else 1, stderr="", stdout="")
            if cmd[0] == "grim":
                state["grims"].append(cmd)
                if "-h" in cmd:
                    return SimpleNamespace(returncode=0, stderr="  -T <identifier> foreign toplevel", stdout="")
                out_f = Path(cmd[-1])
                out_f.write_bytes(_make_tiny_png(640, 480))
                return SimpleNamespace(returncode=0, stderr="", stdout="")
            if cmd[0] == "magick":
                state["magicks"].append(cmd)
                Path(cmd[-1]).write_bytes(_make_tiny_png(5120, 1440))
                return SimpleNamespace(returncode=0, stderr="", stdout="")
            if cmd[0] == "hyprctl" and cmd[1] == "-j":
                what = cmd[2]
                if what == "clients":
                    return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(state["clients"]))
                if what == "monitors":
                    return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(state["monitors"]))
                if what == "workspaces":
                    return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(state["workspaces"]))
                if what == "activeworkspace":
                    return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps({"id": 12, "name": "12", "monitor": "DP-2"}))
                if what == "activewindow":
                    act = next((c for c in state["clients"] if c["address"] == state["active"]), {})
                    return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(act))
                if what == "cursorpos":
                    return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps({"x": 1200, "y": 400}))
                if what == "getoption" and len(cmd) > 3 and cmd[3] == "general:layout":
                    return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps({"str": "dwindle"}))
            if cmd[0] == "hyprctl" and cmd[1] == "--batch":
                payload = cmd[2]
                state["batches"].append(payload)
                parts = [p.strip() for p in payload.split(" ; ") if p.strip()]
                if state["fail_all_batch"]:
                    return SimpleNamespace(returncode=1, stderr="simulated batch failure", stdout="")
                if state["fail_lua"] and any("hl.dsp." in p for p in parts):
                    return SimpleNamespace(returncode=0, stderr="", stdout="\n".join("invalid dispatcher" for _ in parts))
                for p in parts:
                    m_lua = re.search(r'workspace = "([^"]+)".*address:(0x[0-9a-f]+)', p)
                    m_leg = re.search(r'movetoworkspace(?:silent)? ([^,]+),address:(0x[0-9a-f]+)', p)
                    m = m_lua or m_leg
                    if m:
                        ws_raw, addr = m.group(1), m.group(2)
                        for c in state["clients"]:
                            if c["address"] == addr:
                                if ws_raw.isdigit():
                                    c["workspace"] = {"id": int(ws_raw), "name": ws_raw}
                                else:
                                    c["workspace"] = {"name": ws_raw}
                    m_foc = re.search(r'(?:hl\.dsp\.focus\(\{ window = "|focuswindow )address:(0x[0-9a-f]+)', p)
                    if m_foc:
                        state["active"] = m_foc.group(1)
                return SimpleNamespace(returncode=0, stderr="", stdout="\n".join("ok" for _ in parts))
            return SimpleNamespace(returncode=1, stderr="bad", stdout="")

        # 1) One-call state snapshot handles special workspaces, logical scaled dimensions, procs, trees.
        st = handle_state({"scope": "all"}, runner=fake_runner, proc_scanner=fake_procs)
        assert st["ok"] and st["layout"] == "dwindle" and st["recording"] is False
        edp = next(m for m in st["monitors"] if m["name"] == "eDP-1")
        assert edp["logical_width"] == 2000 and edp["logical_height"] == 1250, edp
        assert st["trees"]["12"] == "0xabc1 | 0xdef3", st["trees"]
        qwin = next(w for w in st["windows"] if w["address"] == "0x9999")
        assert qwin["workspace_id"] is None and qwin["workspace_name"] == "special:qconsole"
        shell_w = next(w for w in st["windows"] if w["address"] == "0xdef3")
        assert shell_w["proc"] == "nvim main.py" and shell_w["monitor"] == "DP-2" and shell_w["visible"] is True

        # 2) Ambiguous Chrome match asks for disambiguation.
        r_amb = handle_window({"action": "focus", "target": "chromium"}, runner=fake_runner, undo_path=ufile, proc_scanner=fake_procs)
        assert not r_amb["ok"] and r_amb["ambiguous"] and len(r_amb["candidates"]) == 2

        # 3) Move Shell to slot 3 on monitor 2 (Omarchy block 1 -> workspace 13) + verified post-read.
        r_mv = handle_window({"action": "move_workspace", "target": "Alacritty", "value": "3"},
                             runner=fake_runner, undo_path=ufile, proc_scanner=fake_procs)
        assert r_mv["ok"] and r_mv["workspace"] == 13 and r_mv["undoable"] and r_mv["mode"] == "lua"
        assert 'workspace = "13"' in state["batches"][-1]

        # 4) Injection attempt refused.
        prev_n = len(state["batches"])
        r_inj = handle_window({"action": "move_workspace", "target": "Alacritty", "value": '3"}); os.execute("rm")'},
                              runner=fake_runner, undo_path=ufile, proc_scanner=fake_procs)
        assert not r_inj["ok"] and len(state["batches"]) == prev_n

        # 5) State-checked undo restores workspace 12, including legacy fallback when Lua fails.
        state["fail_lua"] = True
        r_undo = handle_window({"action": "undo"}, runner=fake_runner, undo_path=ufile, proc_scanner=fake_procs)
        assert r_undo["ok"] and r_undo["workspace"] == 12
        assert "movetoworkspace 12,address:0xdef3" in state["batches"][-1]
        state["fail_lua"] = False

        # 6) Atomic batch packs multiple ops into ONE frame and restores previous focus automatically.
        state["active"] = "0xdef3"
        r_bat = handle_window({
            "action": "batch",
            "ops": [
                {"op": "split", "target": "0xabc1"},
                {"op": "swap", "target": "0xabc1", "direction": "r"},
                "resize 0xabc1 +100 0",
            ],
        }, runner=fake_runner, proc_scanner=fake_procs)
        assert r_bat["ok"] and r_bat["op_count"] == 3 and r_bat["restored_focus"] is True
        bat_str = state["batches"][-1]
        assert 'hl.dsp.focus({ window = "address:0xabc1" })' in bat_str
        assert bat_str.endswith('hl.dsp.focus({ window = "address:0xdef3" })'), bat_str
        # Redundant focuses on 0xabc1 are skipped (only 1 focus to 0xabc1, plus 1 restore to 0xdef3).
        assert bat_str.count("hl.dsp.focus(") == 2, bat_str

        # 7) Declarative arrange DSL compiles weights + staging + focus restore into one atomic batch.
        r_arr = handle_window({
            "action": "arrange",
            "spec": "0xabc1:65 | 0xdef3:35",
            "workspace": "12",
        }, runner=fake_runner, proc_scanner=fake_procs)
        assert r_arr["ok"] and r_arr["workspace"] == 12 and r_arr["mode"] == "lua", r_arr
        arr_str = state["batches"][-1]
        assert lay.STAGE_WORKSPACE in arr_str and 'preselect r' in arr_str and 'splitratio exact 1.3' in arr_str, arr_str

        # 8) Focus-free offscreen window screenshot uses grim -T <stableId> (zero workspace switch) inside rook-shots.
        env_saved = {k: os.environ.get(k) for k in ("XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_STATE_HOME")}
        try:
            rt_dir = td_path / "rt"
            cfg_dir = td_path / "cfg"
            st_dir = td_path / "state"
            rt_dir.mkdir()
            (cfg_dir / "rook").mkdir(parents=True)
            (st_dir / "rook").mkdir(parents=True)
            os.environ["XDG_RUNTIME_DIR"] = str(rt_dir)
            os.environ["XDG_CONFIG_HOME"] = str(cfg_dir)
            os.environ["XDG_STATE_HOME"] = str(st_dir)

            shots_root = rt_dir / "rook-shots"
            state["grims"].clear()
            r_off = handle_shot({"window": "Mail", "out": "mail.png"}, runner=fake_runner, proc_scanner=fake_procs)
            assert r_off["ok"] and r_off["mode"] == "window-offscreen" and r_off["width"] == 640 and r_off["height"] == 480, r_off
            assert Path(r_off["path"]).resolve().is_relative_to(shots_root.resolve()), r_off
            assert (Path(r_off["path"]).stat().st_mode & 0o777) == 0o600
            assert any(cmd[:3] == ["grim", "-T", "18000002"] for cmd in state["grims"]), state["grims"]

            # 8b) --out outside rook-shots, traversal, non-PNG, and symlinks are blocked without touching outside files.
            outside = td_path / "victim.png"
            outside.write_bytes(b"keep-me")
            for bad_out in (str(outside), "../victim.png", "note.txt"):
                r_bad = handle_shot({"window": "Mail", "out": bad_out}, runner=fake_runner, proc_scanner=fake_procs)
                assert not r_bad["ok"] and r_bad.get("blocked") is True, (bad_out, r_bad)
            link_out = shots_root / "escape.png"
            link_out.symlink_to(outside)
            r_sym = handle_shot({"window": "Mail", "out": str(link_out)}, runner=fake_runner, proc_scanner=fake_procs)
            assert not r_sym["ok"] and r_sym.get("blocked") is True, r_sym
            assert outside.read_bytes() == b"keep-me"

            # 8c) screenshots=off and active dark mode (not hold) block capture.
            (cfg_dir / "rook" / "settings.json").write_text(json.dumps({"screenshots": "off"}), encoding="utf-8")
            r_off_set = handle_shot({"window": "Mail"}, runner=fake_runner, proc_scanner=fake_procs)
            assert not r_off_set["ok"] and r_off_set.get("blocked") is True, r_off_set
            (cfg_dir / "rook" / "settings.json").write_text(json.dumps({"screenshots": "on"}), encoding="utf-8")

            (st_dir / "rook" / "dark.json").write_text(json.dumps({"since": time.time() - 5, "until": None, "hold": False}), encoding="utf-8")
            r_dark = handle_shot({"window": "Mail"}, runner=fake_runner, proc_scanner=fake_procs)
            assert not r_dark["ok"] and r_dark.get("blocked") is True, r_dark
            # Hold mode (not full dark) still permits explicit capture.
            (st_dir / "rook" / "dark.json").write_text(json.dumps({"since": time.time() - 5, "until": None, "hold": True}), encoding="utf-8")
            r_hold = handle_shot({"window": "Mail", "out": "hold-ok.png"}, runner=fake_runner, proc_scanner=fake_procs)
            assert r_hold["ok"], r_hold
            (st_dir / "rook" / "dark.json").unlink()

            # 9) Password manager window capture is blocked.
            r_blk = handle_shot({"window": "1Password", "out": "pw.png"}, runner=fake_runner, proc_scanner=fake_procs)
            assert not r_blk["ok"] and r_blk.get("blocked") is True

            # 10) Offscreen workspace compositing uses grim -T + magick without workspace switching.
            state["grims"].clear()
            state["magicks"].clear()
            r_ws = handle_shot({"workspace": "11", "out": str(shots_root / "ws11.png")}, runner=fake_runner, proc_scanner=fake_procs)
            assert r_ws["ok"] and r_ws["mode"] == "workspace-offscreen" and len(state["magicks"]) == 1, r_ws
        finally:
            for k, v in env_saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

        # 11) launch --wait polls until new window appears, blocks exec/arbitrary args, and keeps manifest locked down.
        r_bad_url = handle_launch({"kind": "url", "target": "javascript:alert(1)"}, runner=fake_runner, spawner=lambda a: None)
        assert not r_bad_url["ok"]
        for bad_args in (
            {"kind": "exec", "target": "sh -c id"},
            {"kind": "app", "target": "sh -c id"},
            {"kind": "app", "target": "/bin/sh"},
            {"kind": "app", "target": "--flag"},
            {"kind": "tui", "target": "sh -c id"},
        ):
            r_bad_l = handle_launch(bad_args, runner=fake_runner, spawner=lambda a: (_ for _ in ()).throw(AssertionError(a)))
            assert not r_bad_l["ok"], (bad_args, r_bad_l)
        r_no_tui = handle_launch({"kind": "tui", "target": "btop"}, runner=fake_runner, spawner=lambda a: None, allow_tui=False)
        assert not r_no_tui["ok"], r_no_tui

        manifest = json.loads((Path(__file__).resolve().parent / "plugin.json").read_text(encoding="utf-8"))
        assert "omarchy-launch" not in manifest["hook_policy"]["relay_commands"], manifest["hook_policy"]
        launch_tool = next(t for t in manifest["front_tools"] if t["name"] == "launch_app")
        assert launch_tool["parameters"]["properties"]["kind"]["enum"] == ["app", "url"], launch_tool

        spawned: list[list[str]] = []

        def fake_spawn(argv):
            spawned.append(argv)

        def fake_sleep(_dt):
            state["launch_polls"] += 1
            if state["launch_polls"] == 2:
                state["clients"].append({
                    "address": "0xfeed1", "stableId": "18000099", "class": "chromium", "initialClass": "chromium",
                    "title": "Example", "workspace": {"id": 12, "name": "12"}, "monitor": 2,
                    "at": [0, 0], "size": [1280, 720], "floating": False, "fullscreen": 0, "mapped": True, "pid": 202,
                })

        r_l = handle_launch(
            {"kind": "url", "target": "https://example.com", "wait": True, "timeout_s": 2.0},
            runner=fake_runner, spawner=fake_spawn, sleeper=fake_sleep,
        )
        assert r_l["ok"] and r_l["waited"] and r_l["window"]["address"] == "0xfeed1", r_l
        assert spawned == [["omarchy-launch-browser", "--new-window", "https://example.com"]], spawned

        # 12) Secret redaction in /proc cmdline sanitizer.
        assert lay.sanitize_cmdline(["curl", "--token", "secret123", "--api-key=xyz", "https://x"]) == [
            "curl", "--token", "<REDACTED>", "--api-key=<REDACTED>", "https://x"
        ]

    print("Omarchy plugin checks passed.")


if __name__ == "__main__" and sys.argv[1:] == ["--check"]:
    _check()
