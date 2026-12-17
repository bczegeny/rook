"""In-memory screen capture (focused window, monitor, full desktop, or named window) and stateless VLM sidecar client."""

import base64
import hashlib
import http.client
import json
import re
import subprocess
import sys
import time
from urllib.parse import urlsplit

import desk

DENYLIST_CLASSES = frozenset({
    "1password", "bitwarden", "keepassxc", "gnome-keyring", "polkit",
    "polkit-gnome-authentication-agent-1", "seahorse", "kwallet", "kwalletd5", "kwalletd6",
})
GLANCE_PROMPT = (
    "Describe what is visible on this desktop screen in plain English for a voice assistant. "
    "Name the app, active panel or document, and any key status, error, or text the user might ask about. "
    "Be concise and exact."
)


def is_sensitive_window(window_class: str = "", window_title: str = "") -> bool:
    cls = (window_class or "").strip().casefold()
    title = (window_title or "").strip().casefold()
    if any(bad in cls for bad in DENYLIST_CLASSES):
        return True
    if any(word in title for word in ("1password", "bitwarden", "keepassxc", "password manager")):
        return True
    return False


def _run_cmd(argv: list[str], *, runner=None, timeout: float = 2.0, binary: bool = False):
    exec_fn = runner or (lambda cmd, t, b: subprocess.run(cmd, capture_output=True, text=not b, timeout=t))
    return exec_fn(argv, timeout, binary)


def capture_in_memory(target: str = "focused", *, runner=None, screenshots_allowed: bool = True,
                      dark_mode: bool = False, locked: bool = False) -> dict:
    """Capture screen bytes strictly in memory (zero disk writes) across focused, monitor, full_desktop, or named window."""
    if not screenshots_allowed:
        return {"ok": False, "blocked": True, "reason": "Screenshots are turned off in settings."}
    if dark_mode:
        return {"ok": False, "blocked": True, "reason": "Dark mode is active."}
    if locked:
        return {"ok": False, "blocked": True, "reason": "Screen is locked."}

    req = (target or "focused").strip()
    low = req.casefold()
    if not desk.IS_LINUX and runner is None:
        return {"ok": False, "use_handoff": True, "reason": "In-memory Wayland capture is Linux-only."}

    def hypr_json(what):
        proc = _run_cmd(["hyprctl", "-j", what], runner=runner, timeout=1.5, binary=False)
        if proc.returncode != 0 or not (proc.stdout or "").strip():
            return None
        try:
            return json.loads(proc.stdout)
        except ValueError:
            return None

    geom = None
    output_mon = None
    toplevel_id = None
    win_class = ""
    win_title = ""
    label = req

    if low in ("full", "desktop", "full_desktop", "all", "screen"):
        # Check active window denylist even on full-screen capture to protect password managers.
        active = hypr_json("activewindow") or {}
        if is_sensitive_window(active.get("class", ""), active.get("title", "")):
            return {"ok": False, "blocked": True, "reason": "Sensitive password-manager window is focused."}
        label = "full desktop"
    elif low in ("monitor", "current_monitor", "active_monitor"):
        active = hypr_json("activewindow") or {}
        if is_sensitive_window(active.get("class", ""), active.get("title", "")):
            return {"ok": False, "blocked": True, "reason": "Sensitive password-manager window is focused."}
        monitors = hypr_json("monitors") or []
        focused_mon = next((m for m in monitors if m.get("focused")), monitors[0] if monitors else None)
        if focused_mon and focused_mon.get("name"):
            output_mon = str(focused_mon["name"])
            label = f"monitor {output_mon}"
    elif low in ("focused", "active", "window", ""):
        active = hypr_json("activewindow") or {}
        win_class = str(active.get("class") or "")
        win_title = str(active.get("title") or "")
        if is_sensitive_window(win_class, win_title):
            return {"ok": False, "blocked": True, "reason": "Sensitive password-manager window is focused."}
        at, size = active.get("at"), active.get("size")
        if (isinstance(at, list) and len(at) == 2 and isinstance(size, list) and len(size) == 2
                and size[0] > 0 and size[1] > 0):
            geom = f"{int(at[0])},{int(at[1])} {int(size[0])}x{int(size[1])}"
            label = f"{win_class}: {win_title}".strip(": ") or "focused window"
    else:
        # Named window lookup across all open clients (offscreen windows use grim -T <stableId>).
        clients = hypr_json("clients") or []
        monitors = hypr_json("monitors") or []
        active_ws_ids = {
            int(m["activeWorkspace"]["id"])
            for m in monitors
            if isinstance(m.get("activeWorkspace"), dict) and isinstance(m["activeWorkspace"].get("id"), int)
        }
        matches = [c for c in clients if low in f"{c.get('class', '')} {c.get('initialClass', '')} {c.get('title', '')}".casefold()]
        if not matches:
            return {"ok": False, "error": f"No open window matches {req!r}."}
        chosen = matches[0]
        win_class = str(chosen.get("class") or "")
        win_title = str(chosen.get("title") or "")
        if is_sensitive_window(win_class, win_title):
            return {"ok": False, "blocked": True, "reason": "Target window is a password manager."}
        ws_id = (chosen.get("workspace") or {}).get("id") if isinstance(chosen.get("workspace"), dict) else None
        is_hidden_ws = bool(active_ws_ids) and isinstance(ws_id, int) and ws_id not in active_ws_ids
        stable_id = str(chosen.get("stableId") or "").strip()
        label = f"{win_class}: {win_title}".strip(": ")
        if is_hidden_ws and stable_id:
            toplevel_id = stable_id
        else:
            at, size = chosen.get("at"), chosen.get("size")
            if (isinstance(at, list) and len(at) == 2 and isinstance(size, list) and len(size) == 2
                    and size[0] > 0 and size[1] > 0):
                geom = f"{int(at[0])},{int(at[1])} {int(size[0])}x{int(size[1])}"

    cmd = ["grim", "-t", "jpeg", "-q", "82"]
    if toplevel_id:
        cmd.extend(["-T", toplevel_id])
    elif geom:
        cmd.extend(["-g", geom])
    elif output_mon:
        cmd.extend(["-o", output_mon])
    cmd.append("-")
    try:
        proc = _run_cmd(cmd, runner=runner, timeout=2.0, binary=True)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "error": f"In-memory capture failed: {exc}"}
    if proc.returncode != 0 or not proc.stdout:
        return {"ok": False, "error": "Screen capture returned no image bytes."}
    raw = proc.stdout if isinstance(proc.stdout, (bytes, bytearray)) else proc.stdout.encode("latin1")
    digest = hashlib.sha256(f"{win_class}|{win_title}|{label}|".encode() + raw).hexdigest()
    return {
        "ok": True,
        "image_bytes": bytes(raw),
        "mime": "image/jpeg",
        "window_class": win_class,
        "window_title": win_title,
        "label": label,
        "digest": digest,
    }


class VisionSidecar:
    """Stateless OpenAI-compatible VLM sidecar client with client-side delta caching."""

    def __init__(self, url: str, *, model: str = "vision", api_key: str = ""):
        self.url = (url or "").rstrip("/")
        self.model = model
        self.api_key = api_key
        self._last_digest = ""
        self._last_card = ""
        self._last_at = 0.0

    def _ask_vlm(self, image_bytes: bytes, prompt: str, *, mime: str = "image/jpeg",
                 max_tokens: int | None = None, timeout: float = 2.0) -> dict:
        if not self.url:
            return {"ok": False, "use_handoff": True, "reason": "No local vision sidecar URL is configured."}
        endpoint = self.url if self.url.endswith("/chat/completions") else (
            self.url + "/chat/completions" if self.url.endswith("/v1") else self.url + "/v1/chat/completions")
        parsed = urlsplit(endpoint)
        conn_cls = {"http": http.client.HTTPConnection, "https": http.client.HTTPSConnection}.get(parsed.scheme)
        if conn_cls is None:
            return {"ok": False, "use_handoff": True, "reason": f"Unsupported vision scheme {parsed.scheme!r}."}
        b64 = base64.b64encode(image_bytes).decode("ascii")
        payload = {
            "model": self.model,
            "stream": False,
            "temperature": 0.2,
            "presence_penalty": 0.5,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                    {"type": "text", "text": prompt},
                ],
            }],
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        headers = {"Content-Type": "application/json", "User-Agent": "Rook/vision-glance", "Connection": "close"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        conn = conn_cls(parsed.hostname, parsed.port, timeout=timeout)
        began = time.monotonic()
        try:
            conn.request("POST", parsed.path, json.dumps(payload).encode("utf-8"), headers)
            with conn.getresponse() as resp:
                if resp.status != 200:
                    return {"ok": False, "use_handoff": True, "reason": f"Vision sidecar returned HTTP {resp.status}."}
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            return {"ok": False, "use_handoff": True, "reason": f"Vision sidecar unavailable: {exc}"}
        finally:
            try:
                conn.close()
            except OSError:
                pass
        msg = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        text = " ".join(re.sub(r"<think>.*?</think>", "", msg, flags=re.S).split())
        if not text:
            return {"ok": False, "use_handoff": True, "reason": "Vision sidecar returned an empty description."}
        return {"ok": True, "text": text, "ms": round((time.monotonic() - began) * 1000)}

    def glance(self, capture: dict, *, timeout: float = 1.5, max_tokens: int = 120) -> dict:
        """Return a <=120-token screen card for turn-tail injection, skipping VLM work when frame hash is unchanged."""
        if not capture.get("ok"):
            return capture
        digest = capture.get("digest") or ""
        if digest and digest == self._last_digest and self._last_card:
            return {"ok": True, "unchanged": True, "card": self._last_card, "label": capture.get("label", ""), "ms": 0}
        prompt = GLANCE_PROMPT
        if lbl := capture.get("label"):
            prompt = f"Window or target: {lbl}.\n{prompt}"
        res = self._ask_vlm(capture["image_bytes"], prompt, mime=capture.get("mime", "image/jpeg"),
                            max_tokens=max_tokens, timeout=timeout)
        if not res.get("ok"):
            return res
        self._last_digest = digest
        self._last_card = res["text"]
        self._last_at = time.time()
        return {"ok": True, "unchanged": False, "card": res["text"], "label": capture.get("label", ""),
                "ms": res["ms"]}

    def inspect_screen(self, capture: dict, question: str, *, timeout: float = 6.0) -> dict:
        """On-demand full answer about a captured window, monitor, or full desktop (unrestricted token cap)."""
        if not capture.get("ok"):
            return capture
        lbl = capture.get("label") or "screen"
        prompt = (f"Target: {lbl}. Answer the user's question accurately in plain English prose (no HTML or code blocks) "
                  f"from the screenshot. Read exact text, errors, or numbers when asked.\nQuestion: {question.strip()}")
        res = self._ask_vlm(capture["image_bytes"], prompt, mime=capture.get("mime", "image/jpeg"),
                            max_tokens=None, timeout=timeout)
        if not res.get("ok"):
            return res
        return {"ok": True, "answer": res["text"], "target": lbl, "ms": res["ms"]}


def _check():
    desk.refuse_real_state()
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading
    from types import SimpleNamespace

    vlm_calls = []

    class MockVlm(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            vlm_calls.append(body)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            reply = "Terminal showing pytest green." if body.get("max_tokens") == 120 else "The error on line 42 says KeyError."
            self.wfile.write(json.dumps({"choices": [{"message": {"content": reply}}]}).encode())

    img_data = [b"\xff\xd8\xffFAKEJPG1"]
    grim_cmds = []

    def fake_runner(cmd, timeout, binary):
        if cmd[:2] == ["hyprctl", "-j"]:
            what = cmd[2]
            if what == "activewindow":
                return SimpleNamespace(returncode=0, stdout=json.dumps({
                    "class": active_cls[0], "title": "Editor", "at": [10, 20], "size": [800, 600]}), stderr="")
            if what == "monitors":
                return SimpleNamespace(returncode=0, stdout=json.dumps([
                    {"name": "DP-1", "focused": True, "activeWorkspace": {"id": 1}}]), stderr="")
            if what == "clients":
                return SimpleNamespace(returncode=0, stdout=json.dumps([
                    {"class": "chromium", "initialClass": "chromium", "title": "Dashboard",
                     "workspace": {"id": 1}, "at": [0, 0], "size": [1920, 1080]},
                    {"class": "Slack", "initialClass": "Slack", "title": "Team Chat", "stableId": "18000abc",
                     "workspace": {"id": 4}, "at": [0, 0], "size": [1920, 1080]}]), stderr="")
        if cmd[0] == "grim":
            grim_cmds.append(cmd)
            assert cmd[-1] == "-"  # Strictly in-memory stdout, zero disk writes!
            return SimpleNamespace(returncode=0, stdout=img_data[0], stderr=b"")
        return SimpleNamespace(returncode=1, stdout=b"" if binary else "", stderr=b"" if binary else "")

    active_cls = ["Alacritty"]
    # 1) Denylist blocks password managers.
    active_cls[0] = "1Password"
    blocked = capture_in_memory("focused", runner=fake_runner)
    assert not blocked["ok"] and blocked["blocked"]
    active_cls[0] = "Alacritty"

    # 2) Respects screenshots_allowed=False and dark_mode=True.
    assert capture_in_memory("focused", runner=fake_runner, screenshots_allowed=False)["blocked"]
    assert capture_in_memory("focused", runner=fake_runner, dark_mode=True)["blocked"]

    # 3) Supports focused, monitor, full_desktop, visible named window, and offscreen grim -T window captures.
    cap_f = capture_in_memory("focused", runner=fake_runner)
    cap_m = capture_in_memory("monitor", runner=fake_runner)
    cap_d = capture_in_memory("full_desktop", runner=fake_runner)
    cap_n = capture_in_memory("Dashboard", runner=fake_runner)
    cap_off = capture_in_memory("Slack", runner=fake_runner)
    assert all(c["ok"] and c["image_bytes"] == img_data[0] for c in (cap_f, cap_m, cap_d, cap_n, cap_off))
    assert "DP-1" in cap_m["label"] and "Dashboard" in cap_n["label"]
    assert ["-T", "18000abc"] == grim_cmds[-1][-3:-1], grim_cmds[-1]

    with ThreadingHTTPServer(("127.0.0.1", 0), MockVlm) as srv:
        t = threading.Thread(target=srv.serve_forever, args=(0.01,))
        t.start()
        try:
            sidecar = VisionSidecar(f"http://127.0.0.1:{srv.server_port}/v1")
            g1 = sidecar.glance(cap_f)
            assert g1["ok"] and not g1["unchanged"] and "pytest green" in g1["card"] and len(vlm_calls) == 1
            # Same frame hash -> zero second VLM call!
            g2 = sidecar.glance(cap_f)
            assert g2["ok"] and g2["unchanged"] and len(vlm_calls) == 1
            # On-demand look_at_screen has no 120-token cap.
            ans = sidecar.inspect_screen(cap_n, "What is the error?")
            assert ans["ok"] and "KeyError" in ans["answer"] and "max_tokens" not in vlm_calls[-1]
        finally:
            srv.shutdown()
            t.join()
    print("Vision glance checks passed.")


if __name__ == "__main__" and sys.argv[1:] == ["--check"]:
    _check()
