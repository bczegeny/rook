"""Omarchy 4.6 / Hyprland 0.57.2 live window control using validated hl.dispatch Lua templates and state-checked undo."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys

HELP = "  relay.py omarchy-window <tool>    Run a live Hyprland window action on Omarchy (JSON on stdin)"

VALID_ACTIONS = ("list", "focus", "move_workspace", "move_monitor", "float", "fullscreen", "center", "resize", "undo")
ADDR_RE = re.compile(r"^0x[0-9a-fA-F]+$")
MONITOR_RE = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")
SIZE_RE = re.compile(r"^\s*(\d{2,4})\s*[xX, ]\s*(\d{2,4})\s*$")
OMARCHY_SLOTS_PER_MONITOR = 10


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


def _run_hyprctl(argv: list[str], *, runner=None, timeout: float = 2.0) -> tuple[int, str, str]:
    exec_fn = runner or (lambda cmd, t: subprocess.run(cmd, capture_output=True, text=True, timeout=t))
    proc = exec_fn(["hyprctl", *argv], timeout)
    return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()


def _hypr_json(cmd: str, *, runner=None):
    rc, out, _ = _run_hyprctl(["-j", cmd], runner=runner)
    if rc != 0 or not out:
        return None
    try:
        return json.loads(out)
    except ValueError:
        return None


def _resolve_window(clients: list[dict], active: dict | None, target: str) -> tuple[dict | None, dict | None]:
    """Resolve spoken window name locally against hyprctl clients. Return (window, error_dict)."""
    needle = (target or "").strip().casefold()
    if not needle:
        if active and ADDR_RE.match(str(active.get("address") or "")):
            addr = active["address"]
            for c in clients:
                if c.get("address") == addr:
                    return c, None
            return active, None
        return None, {"ok": False, "error": "No active window is focused."}
    matches = [c for c in clients if needle in f"{c.get('class', '')} {c.get('initialClass', '')} {c.get('title', '')}".casefold()]
    if not matches:
        return None, {"ok": False, "error": f"No open window matches {target!r}."}
    if len(matches) > 1:
        # Prefer exact class match before asking for disambiguation.
        exact = [c for c in matches if needle in (str(c.get("class") or "").casefold(), str(c.get("initialClass") or "").casefold())]
        if len(exact) == 1:
            return exact[0], None
        return None, {
            "ok": False, "ambiguous": True,
            "error": f"Multiple windows match {target!r}. Ask which one.",
            "candidates": [{"class": c.get("class"), "title": c.get("title"),
                            "workspace": (c.get("workspace") or {}).get("id")} for c in matches[:8]],
        }
    return matches[0], None


def _omarchy_workspace_id(monitors: list[dict], window: dict, slot: int) -> int:
    """Translate a visible slot (1..10) through Omarchy's per-monitor workspace block mapping."""
    if slot > OMARCHY_SLOTS_PER_MONITOR:
        return slot
    mon_id = window.get("monitor")
    mon = next((m for m in monitors if m.get("id") == mon_id or m.get("name") == mon_id), None)
    if mon is None and monitors:
        mon = next((m for m in monitors if m.get("focused")), monitors[0])
    active_ws = ((mon or {}).get("activeWorkspace") or {}).get("id") or ((window.get("workspace") or {}).get("id") or 1)
    if not isinstance(active_ws, int) or active_ws < 1:
        active_ws = 1
    block = (active_ws - 1) // OMARCHY_SLOTS_PER_MONITOR
    return block * OMARCHY_SLOTS_PER_MONITOR + slot


def _resolve_monitor_name(monitors: list[dict], value: str) -> str | None:
    raw = (value or "").strip()
    if not raw:
        return None
    for m in monitors:
        if str(m.get("name") or "").casefold() == raw.casefold():
            return str(m["name"])
    # Support 1-based spoken monitor number sorted left-to-right by x coordinate.
    if raw.isdigit():
        idx = int(raw) - 1
        ordered = sorted(monitors, key=lambda m: (m.get("x", 0), m.get("id", 0)))
        if 0 <= idx < len(ordered):
            return str(ordered[idx]["name"])
    return None


def _snapshot(win: dict) -> dict:
    return {
        "address": win.get("address"),
        "class": win.get("class") or "",
        "title": win.get("title") or "",
        "workspace_id": (win.get("workspace") or {}).get("id"),
        "monitor": win.get("monitor"),
        "floating": bool(win.get("floating")),
        "fullscreen": int(win.get("fullscreen") or 0),
        "size": list(win.get("size") or []),
    }


def _find_by_addr(clients: list[dict], addr: str) -> dict | None:
    return next((c for c in clients if c.get("address") == addr), None)


def handle_window(args: dict, *, runner=None, undo_path: Path | None = None) -> dict:
    action = str(args.get("action") or "").strip().lower()
    target = str(args.get("target") or "").strip()
    value = str(args.get("value") or "").strip()
    if action not in VALID_ACTIONS:
        return {"ok": False, "error": f"Unsupported window action {action!r}."}

    clients = _hypr_json("clients", runner=runner)
    if not isinstance(clients, list):
        return {"ok": False, "error": "Could not read Hyprland windows."}
    monitors = _hypr_json("monitors", runner=runner) or []
    active = _hypr_json("activewindow", runner=runner) or {}

    if action == "list":
        return {
            "ok": True,
            "active": {"class": active.get("class"), "title": active.get("title"),
                       "workspace": (active.get("workspace") or {}).get("id")} if active else None,
            "windows": [{"class": c.get("class"), "title": c.get("title"),
                         "workspace": (c.get("workspace") or {}).get("id"),
                         "monitor": c.get("monitor"), "floating": bool(c.get("floating"))}
                        for c in clients if c.get("mapped", True)],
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
        if after.get("workspace_id") is not None and (cur.get("workspace") or {}).get("id") != after.get("workspace_id"):
            return {"ok": False, "error": "That window already moved again, so undo was skipped."}
        ws = before.get("workspace_id")
        if not isinstance(ws, int) or ws < 1:
            return {"ok": False, "error": "Previous window workspace is unavailable."}
        lua = f'hl.dispatch(hl.dsp.window.move({{ workspace = "{ws}", follow = true, window = "address:{addr}" }}))'
        rc, _, err = _run_hyprctl(["eval", lua], runner=runner)
        if rc != 0:
            return {"ok": False, "error": err or "Could not restore window."}
        _save_undo(None, undo_path)
        return {"ok": True, "action": "undo", "window": before.get("title") or before.get("class"), "workspace": ws}

    win, err_obj = _resolve_window(clients, active, target)
    if err_obj is not None:
        return err_obj
    addr = str(win.get("address") or "")
    if not ADDR_RE.match(addr):
        return {"ok": False, "error": "Window has an invalid Hyprland address."}
    before = _snapshot(win)

    if action == "focus":
        lua = f'hl.dispatch(hl.dsp.window.focus({{ window = "address:{addr}" }}))'
    elif action == "move_workspace":
        if not value.isdigit() or not (1 <= int(value) <= 100):
            return {"ok": False, "error": "Supply a workspace number from 1 to 100."}
        ws_id = _omarchy_workspace_id(monitors, win, int(value))
        lua = f'hl.dispatch(hl.dsp.window.move({{ workspace = "{ws_id}", follow = true, window = "address:{addr}" }}))'
    elif action == "move_monitor":
        mon_name = _resolve_monitor_name(monitors, value)
        if not mon_name or not MONITOR_RE.match(mon_name):
            return {"ok": False, "error": f"Unknown monitor {value!r}."}
        lua = f'hl.dispatch(hl.dsp.window.move({{ monitor = "{mon_name}", window = "address:{addr}" }}))'
    elif action == "float":
        lua = f'hl.dispatch(hl.dsp.window.float({{ window = "address:{addr}" }}))'
    elif action == "center":
        lua = f'hl.dispatch(hl.dsp.window.center({{ window = "address:{addr}" }}))'
    elif action == "fullscreen":
        lua = f'hl.dispatch(hl.dsp.window.fullscreen({{ window = "address:{addr}" }}))'
    elif action == "resize":
        m = SIZE_RE.match(value)
        if not m:
            return {"ok": False, "error": "Supply resize dimensions like 1280x800."}
        w, h = int(m.group(1)), int(m.group(2))
        if not (200 <= w <= 7680 and 150 <= h <= 4320):
            return {"ok": False, "error": "Resize dimensions are out of bounds."}
        lua = f'hl.dispatch(hl.dsp.window.resize({{ window = "address:{addr}", x = {w}, y = {h} }}))'
    else:
        return {"ok": False, "error": f"Unsupported window action {action!r}."}

    rc, _, err = _run_hyprctl(["eval", lua], runner=runner)
    if rc != 0:
        return {"ok": False, "error": err or f"Hyprland rejected window {action}."}

    # Post-read verification.
    after_clients = _hypr_json("clients", runner=runner) or []
    after_win = _find_by_addr(after_clients, addr)
    if not after_win:
        return {"ok": False, "error": "Window disappeared after action."}
    after = _snapshot(after_win)
    if action == "move_workspace" and after["workspace_id"] != ws_id:
        return {"ok": False, "error": f"Window did not move to workspace {ws_id}."}
    if action in ("move_workspace", "move_monitor"):
        _save_undo({"before": before, "after": after}, undo_path)
    return {"ok": True, "action": action, "window": after["title"] or after["class"],
            "workspace": after["workspace_id"], "floating": after["floating"],
            "undoable": action in ("move_workspace", "move_monitor")}


def run_omarchy_window(argv):
    raw = sys.stdin.read()
    try:
        args = json.loads(raw) if raw.strip() else {}
    except ValueError:
        args = {}
    res = handle_window(args if isinstance(args, dict) else {})
    print(json.dumps(res))
    if not res.get("ok") and not res.get("ambiguous"):
        sys.exit(1)


COMMANDS = {"omarchy-window": run_omarchy_window}


def _check():
    import tempfile
    from types import SimpleNamespace

    with tempfile.TemporaryDirectory() as td:
        ufile = Path(td) / "undo.json"
        state = {
            "monitors": [
                {"id": 0, "name": "eDP-1", "x": 0, "focused": False, "activeWorkspace": {"id": 2}},
                {"id": 1, "name": "DP-1", "x": 1920, "focused": True, "activeWorkspace": {"id": 12}},
            ],
            "clients": [
                {"address": "0xabc1", "class": "chromium", "initialClass": "chromium", "title": "Docs",
                 "workspace": {"id": 12}, "monitor": 1, "floating": False, "fullscreen": 0, "size": [1000, 700]},
                {"address": "0xabc2", "class": "chromium", "initialClass": "chromium", "title": "Mail",
                 "workspace": {"id": 11}, "monitor": 1, "floating": False, "fullscreen": 0, "size": [1000, 700]},
                {"address": "0xdef3", "class": "Alacritty", "initialClass": "Alacritty", "title": "Shell",
                 "workspace": {"id": 12}, "monitor": 1, "floating": False, "fullscreen": 0, "size": [900, 600]},
            ],
            "active": "0xdef3",
            "evals": [],
        }

        def fake_runner(cmd, timeout):
            if cmd[1] == "-j":
                what = cmd[2]
                if what == "clients":
                    return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(state["clients"]))
                if what == "monitors":
                    return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(state["monitors"]))
                if what == "activewindow":
                    act = next(c for c in state["clients"] if c["address"] == state["active"])
                    return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(act))
            if cmd[1] == "eval":
                lua = cmd[2]
                state["evals"].append(lua)
                assert lua.startswith("hl.dispatch(hl.dsp.window."), lua
                m_ws = re.search(r'workspace = "(\d+)".*address:(0x[0-9a-f]+)', lua)
                if m_ws:
                    ws_id, addr = int(m_ws.group(1)), m_ws.group(2)
                    for c in state["clients"]:
                        if c["address"] == addr:
                            c["workspace"]["id"] = ws_id
                return SimpleNamespace(returncode=0, stderr="", stdout="ok")
            return SimpleNamespace(returncode=1, stderr="bad", stdout="")

        # 1) Ambiguous Chrome match asks for disambiguation.
        r_amb = handle_window({"action": "focus", "target": "chromium"}, runner=fake_runner, undo_path=ufile)
        assert not r_amb["ok"] and r_amb["ambiguous"] and len(r_amb["candidates"]) == 2

        # 2) Move Shell to slot 3 on monitor 1 (Omarchy block 1 -> workspace 13) + verified post-read.
        r_mv = handle_window({"action": "move_workspace", "target": "Alacritty", "value": "3"},
                             runner=fake_runner, undo_path=ufile)
        assert r_mv["ok"] and r_mv["workspace"] == 13 and r_mv["undoable"]
        assert 'workspace = "13"' in state["evals"][-1]

        # 3) Injection attempt refused (never interpolated into Lua).
        r_inj = handle_window({"action": "move_workspace", "target": "Alacritty", "value": '3"}); os.execute("rm")'},
                              runner=fake_runner, undo_path=ufile)
        assert not r_inj["ok"] and "os.execute" not in " ".join(state["evals"])

        # 4) State-checked undo restores workspace 12.
        r_undo = handle_window({"action": "undo"}, runner=fake_runner, undo_path=ufile)
        assert r_undo["ok"] and r_undo["workspace"] == 12
    print("Omarchy window plugin checks passed.")


if __name__ == "__main__" and sys.argv[1:] == ["--check"]:
    _check()
