"""Makase relay command for fast local CPU Omarchy settings with strict proposal binding and undo safety."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

HELP = "  relay.py makase-front <tool>      Run a Makase desktop setting, confirm, or undo action (JSON on stdin)"

UNDO_PHRASE = re.compile(r"\b(?:undo|revert|roll\s*back|put\s+it\s+back|change\s+it\s+back)\b", re.I)


def _pending_path() -> Path:
    base = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp")
    return base / "rook-makase-pending.json"


def _load_pending(path: Path | None = None) -> dict | None:
    target = path or _pending_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _save_pending(record: dict | None, path: Path | None = None):
    target = path or _pending_path()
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


def _run_makase(argv: list[str], *, runner=None, timeout: float = 3.5) -> tuple[int, dict, str]:
    exec_fn = runner or (lambda cmd, t: subprocess.run(cmd, capture_output=True, text=True, timeout=t))
    proc = exec_fn(["makase", *argv], timeout)
    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    parsed = {}
    if out:
        try:
            loaded = json.loads(out)
            if isinstance(loaded, dict):
                parsed = loaded
        except ValueError:
            parsed = {"raw": out}
    return proc.returncode, parsed, err


def handle_tool(tool_name: str, args: dict, *, runner=None, pending_path: Path | None = None) -> dict:
    """Execute desktop_setting, desktop_confirm, or desktop_undo with full main.rs protocol safeguards."""
    if tool_name == "desktop_undo":
        rc, parsed, err = _run_makase(["undo"], runner=runner)
        if rc != 0:
            return {"ok": False, "status": "error", "error": err or parsed.get("message") or parsed.get("error") or "Makase undo failed."}
        _save_pending(None, pending_path)
        return {"ok": True, "status": "undone", "summary": parsed.get("summary") or parsed.get("message") or parsed.get("raw") or "Undid the last change."}

    if tool_name == "desktop_setting":
        req = str(args.get("request") or "").strip()
        turn_id = str(args.get("turn_id") or "")
        if not req:
            return {"ok": False, "status": "error", "error": "Supply a desktop setting request."}
        # Upstream main.rs:60-73 executes recognized undo phrases inside `makase ask` before returning a proposal.
        if UNDO_PHRASE.search(req):
            return {"ok": False, "status": "route_undo", "route_to": "desktop_undo",
                    "error": "Use desktop_undo for undo requests instead of desktop_setting."}
        rc, parsed, err = _run_makase(["ask", req], runner=runner)
        if rc != 0:
            return {"ok": False, "status": "error", "error": err or parsed.get("message") or parsed.get("error") or "Makase could not plan that."}
        kind = str(parsed.get("event") or parsed.get("kind") or parsed.get("status") or "proposal").lower()
        if kind == "error":
            return {"ok": False, "status": "error", "error": parsed.get("message") or parsed.get("error") or "Makase error."}
        if kind == "question":
            return {"ok": True, "status": "question", "question": parsed.get("question") or parsed.get("message") or ""}
        if kind == "handoff":
            return {"ok": False, "status": "handoff", "use_handoff": True,
                    "reason": parsed.get("reason") or parsed.get("message") or "Request is outside Makase's allowlist."}
        if kind == "undone":
            _save_pending(None, pending_path)
            return {"ok": True, "status": "undone", "summary": parsed.get("summary") or "Undid the previous change."}
        pid = str(parsed.get("id") or parsed.get("proposal_id") or "").strip()
        diff = parsed.get("summary") or parsed.get("detail") or parsed.get("diff") or parsed.get("changes") or ""
        detail = parsed.get("detail") or ""
        tier = str(parsed.get("tier") or parsed.get("risk") or "confirm").lower()
        undoable = bool(parsed.get("undoable", True if tier == "apply" else False))
        if not pid:
            return {"ok": False, "status": "error", "error": "Makase returned a proposal with no id."}
        record = {"proposal_id": pid, "diff": diff, "detail": detail, "turn_id": turn_id, "undoable": undoable, "at": time.time()}
        _save_pending(record, pending_path)
        # Apply ordinary tier ("apply" / "safe") immediately unless confirm is requested; hold "confirm" tier for owner yes.
        if tier not in ("apply", "safe") or parsed.get("confirm") is True:
            return {"ok": True, "status": "proposal", "needs_confirmation": True, "proposal_id": pid,
                    "diff": diff, "detail": detail, "undoable": undoable}
        return _apply_bound(pid, record, runner=runner, pending_path=pending_path)

    if tool_name == "desktop_confirm":
        pid = str(args.get("proposal_id") or "").strip()
        record = _load_pending(pending_path)
        if not pid or not record or record.get("proposal_id") != pid:
            return {"ok": False, "status": "stale_proposal",
                    "error": "That proposal is no longer active. Plan the change again first."}
        return _apply_bound(pid, record, runner=runner, pending_path=pending_path)

    return {"ok": False, "status": "error", "error": f"Unknown Makase tool {tool_name!r}."}


def _apply_bound(pid: str, record: dict, *, runner=None, pending_path: Path | None = None) -> dict:
    rc, parsed, err = _run_makase(["apply", pid], runner=runner)
    if rc != 0:
        return {"ok": False, "status": "error", "error": err or parsed.get("message") or parsed.get("error") or "Makase apply failed."}
    kind = str(parsed.get("event") or parsed.get("kind") or parsed.get("status") or "applied").lower()
    if kind == "error":
        return {"ok": False, "status": "error", "error": parsed.get("message") or parsed.get("error") or "Makase apply failed."}
    # Upstream main.rs:632-653 can exit 0 while returning a CHANGED proposal instead of applying.
    new_pid = str(parsed.get("id") or parsed.get("proposal_id") or "").strip()
    new_diff = parsed.get("diff") or parsed.get("changes") or ""
    if (kind == "proposal" or parsed.get("changed") is True
            or (new_pid and new_pid != pid)
            or (new_diff and record.get("diff") and new_diff != record["diff"])):
        updated = {"proposal_id": new_pid or pid, "diff": new_diff or parsed.get("summary") or "",
                   "detail": parsed.get("detail") or record.get("detail") or "",
                   "turn_id": record.get("turn_id", ""),
                   "undoable": bool(parsed.get("undoable", False)), "at": time.time()}
        _save_pending(updated, pending_path)
        return {"ok": False, "status": "changed_proposal", "needs_confirmation": True,
                "proposal_id": updated["proposal_id"], "diff": updated["diff"], "undoable": updated["undoable"]}
    _save_pending(None, pending_path)
    undoable = bool(parsed.get("undoable", record.get("undoable")))
    return {"ok": True, "status": "applied", "proposal_id": pid,
            "summary": parsed.get("summary") or record.get("diff") or "Applied setting change.",
            "undoable": undoable}


def run_makase_front(argv):
    tool = argv[0] if argv else "desktop_setting"
    raw = sys.stdin.read()
    try:
        args = json.loads(raw) if raw.strip() else {}
    except ValueError:
        args = {}
    res = handle_tool(tool, args if isinstance(args, dict) else {})
    print(json.dumps(res))
    if not res.get("ok") and res.get("status") == "error":
        sys.exit(1)


COMMANDS = {"makase-front": run_makase_front}


def _check():
    import tempfile
    from types import SimpleNamespace

    with tempfile.TemporaryDirectory() as td:
        pfile = Path(td) / "pending.json"
        seen = []

        def fake_runner(cmd, timeout):
            seen.append(cmd)
            if cmd[1] == "ask":
                return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps({
                    "event": "proposal", "id": "p1", "summary": "Set theme to Tokyo Night",
                    "detail": "omarchy theme set tokyo-night", "tier": "confirm", "undoable": True, "changed": False}))
            if cmd[1] == "apply" and cmd[2] == "p1":
                # Simulate upstream changed proposal on exit 0.
                return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps({
                    "event": "proposal", "id": "p2", "summary": "Set theme to Catppuccin",
                    "undoable": False, "changed": True}))
            if cmd[1] == "apply" and cmd[2] == "p2":
                return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps({
                    "event": "applied", "id": "p2", "summary": "Theme updated.", "undoable": False}))
            if cmd[1] == "undo":
                return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps({
                    "event": "undone", "summary": "Restored previous theme."}))
            return SimpleNamespace(returncode=1, stderr="bad", stdout="")

        # 1) Undo phrase rejected BEFORE calling makase ask.
        r_undo = handle_tool("desktop_setting", {"request": "undo the last change"}, runner=fake_runner, pending_path=pfile)
        assert not r_undo["ok"] and r_undo["route_to"] == "desktop_undo" and not seen

        # 2) Confirm-tier plan stays unapplied and binds proposal_id.
        r_plan = handle_tool("desktop_setting", {"request": "switch theme", "turn_id": "t1"}, runner=fake_runner, pending_path=pfile)
        assert r_plan["ok"] and r_plan["needs_confirmation"] and r_plan["proposal_id"] == "p1" and r_plan["undoable"]

        # 3) Stale proposal ID rejected.
        r_bad = handle_tool("desktop_confirm", {"proposal_id": "wrong"}, runner=fake_runner, pending_path=pfile)
        assert not r_bad["ok"] and r_bad["status"] == "stale_proposal"

        # 4) Changed proposal on exit 0 requires fresh confirmation.
        r_chg = handle_tool("desktop_confirm", {"proposal_id": "p1"}, runner=fake_runner, pending_path=pfile)
        assert not r_chg["ok"] and r_chg["status"] == "changed_proposal" and r_chg["proposal_id"] == "p2"

        # 5) Fresh confirm on p2 succeeds and reports undoable=False honestly.
        r_ok = handle_tool("desktop_confirm", {"proposal_id": "p2"}, runner=fake_runner, pending_path=pfile)
        assert r_ok["ok"] and r_ok["status"] == "applied" and r_ok["undoable"] is False

        # 6) Explicit desktop_undo works.
        r_u = handle_tool("desktop_undo", {}, runner=fake_runner, pending_path=pfile)
        assert r_u["ok"] and r_u["status"] == "undone"

    # 7) Bundled optional omarchy-makase skill and 3 reference guides exist and follow House Style.
    skill_dir = Path(__file__).resolve().parent / "skills" / "omarchy-makase"
    for rel in ("SKILL.md", "references/commands-and-menus.md", "references/settings.md",
                "references/bindings-wire-and-json.md"):
        doc = skill_dir / rel
        assert doc.is_file(), f"Missing {doc}"
        text = doc.read_text(encoding="utf-8")
        assert all(ch not in text for ch in ("—", "–", ";")), f"House Style punctuation violation in {rel}"
    print("Makase plugin checks passed.")


if __name__ == "__main__" and sys.argv[1:] == ["--check"]:
    _check()
