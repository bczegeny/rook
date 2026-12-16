"""Shared T3 MCP Streamable HTTP bridge with unrestricted pagination, idempotency, and CLI fallback."""

import http.client
import json
import os
from pathlib import Path
import re
import socket
import sys
from urllib.parse import urlsplit

import desk

PROTOCOL_VERSION = "2025-06-18"
AUTH_FILE = desk.LazyPath(lambda: desk.state_dir() / "rook/t3-mcp-auth.json")
SHIPPING_OR_DESTRUCTIVE = re.compile(
    r"\b(?:ship|merge|deploy|release|promote|force[-\s]+push|push\s+--force|"
    r"delete\s+(?:(?:the|a)\s+)?branch|close\s+(?:(?:the|a)\s+)?(?:pr|pull\s+request)|"
    r"destructive\s+migration|reset\s+--hard|rm\s+-(?:rf|fr))\b",
    re.I,
)
CONTEXTUAL_APPROVAL = re.compile(
    r"^\s*(?:yes|yep|yeah|sure|ok|okay|do it|go ahead|approved|approve|proceed|confirm|confirmed|ship it|merge it)\b",
    re.I,
)


def load_mcp_credential(path=None) -> dict | None:
    """Load a dedicated mcp-client credential from env or 0600 state file. Never logs the token."""
    env_token = os.environ.get("ROOK_T3_MCP_TOKEN", "").strip()
    env_url = os.environ.get("ROOK_T3_MCP_URL", "").strip()
    if env_token:
        return {"token": env_token, "url": env_url or ""}
    target = Path(AUTH_FILE) if path is None else Path(path)
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    token = str(data.get("access_token") or data.get("token") or "").strip()
    if not token:
        return None
    return {"token": token, "url": str(data.get("url") or "").strip()}


def save_mcp_credential(token: str, url: str = "", path=None) -> Path:
    """Persist a dedicated mcp-client bearer credential with 0600 permissions."""
    target = Path(AUTH_FILE) if path is None else Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"token": token.strip(), "url": url.strip()}, indent=2) + "\n"
    tmp = target.with_suffix(target.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, payload.encode("utf-8"))
    finally:
        os.close(fd)
    os.replace(tmp, target)
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return target


def needs_shipping_approval(verbatim_words: str, brief_summary: str = "", new_work_name: str = "",
                            *, awaiting_decision: bool = False) -> str | None:
    """Return a handoff reason when words trigger shipping/destructive rules or contextual approval."""
    combined = f"{verbatim_words}\n{brief_summary}\n{new_work_name}"
    if SHIPPING_OR_DESTRUCTIVE.search(combined):
        return "Shipping or destructive actions must go through main Rook."
    if awaiting_decision and CONTEXTUAL_APPROVAL.search(verbatim_words or ""):
        return "Contextual approval for a waiting decision must go through main Rook."
    return None


def _parse_sse_json(raw: bytes) -> dict:
    """Extract the last JSON-RPC message payload from a text/event-stream response."""
    last_obj = None
    data_lines = []
    for raw_line in raw.splitlines():
        line = raw_line.decode("utf-8", errors="replace")
        if not line.strip():
            if data_lines:
                joined = "\n".join(data_lines).strip()
                data_lines = []
                if joined and joined != "[DONE]":
                    try:
                        parsed = json.loads(joined)
                    except ValueError:
                        continue
                    if isinstance(parsed, dict):
                        last_obj = parsed
            continue
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
    if data_lines:
        joined = "\n".join(data_lines).strip()
        if joined and joined != "[DONE]":
            parsed = json.loads(joined)
            if isinstance(parsed, dict):
                last_obj = parsed
    if last_obj is None:
        raise ValueError("MCP SSE response contained no JSON-RPC payload.")
    return last_obj


def _extract_tool_json(result: dict) -> dict:
    """Unwrap structuredContent or text JSON from an MCP tools/call result."""
    if not isinstance(result, dict):
        return {"ok": False, "error": "Unexpected MCP tool response."}
    if result.get("isError"):
        parts = [c.get("text", "") for c in result.get("content") or () if isinstance(c, dict)]
        return {"ok": False, "error": " ".join(p for p in parts if p).strip() or "MCP tool returned an error."}
    if isinstance(result.get("structuredContent"), dict):
        return result["structuredContent"]
    for item in result.get("content") or ():
        if isinstance(item, dict) and item.get("type") == "text":
            text = (item.get("text") or "").strip()
            if text.startswith("{") or text.startswith("["):
                try:
                    parsed = json.loads(text)
                    if isinstance(parsed, dict):
                        return parsed
                    return {"items": parsed}
                except ValueError:
                    pass
            return {"text": text}
    return result


class McpHttpError(OSError):
    def __init__(self, message: str, *, status: int | None = None, fallback_cli: bool = False,
                 uncertain: bool = False):
        super().__init__(message)
        self.status = status
        self.fallback_cli = fallback_cli
        self.uncertain = uncertain


class T3McpBridge:
    """Minimal JSON-RPC 2.0 client over MCP Streamable HTTP (POST /mcp)."""

    def __init__(self, url: str, token: str, *, timeout: float = 8.0):
        self.url = url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self.session_id = ""
        self.protocol_version = PROTOCOL_VERSION
        self._req_id = 0
        self._initialized = False

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    def _post(self, payload: dict, *, expect_reply: bool = True, timeout: float | None = None,
              request_sent_is_uncertain: bool = False) -> dict | None:
        parsed = urlsplit(self.url)
        conn_cls = {"http": http.client.HTTPConnection, "https": http.client.HTTPSConnection}.get(parsed.scheme)
        if conn_cls is None:
            raise McpHttpError(f"Unsupported MCP scheme {parsed.scheme!r}.", fallback_cli=True)
        path = parsed.path or "/mcp"
        if parsed.query:
            path = f"{path}?{parsed.query}"
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": self.protocol_version,
            "User-Agent": "Rook/t3-bridge",
            "Connection": "close",
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        body = json.dumps(payload).encode("utf-8")
        conn = conn_cls(parsed.hostname, parsed.port, timeout=timeout or self.timeout)
        sent = False
        try:
            conn.connect()
            conn.request("POST", path, body, headers)
            sent = True
            with conn.getresponse() as resp:
                if sid := resp.getheader("Mcp-Session-Id"):
                    self.session_id = sid.strip()
                raw = resp.read()
                if resp.status in (401, 403):
                    raise McpHttpError(f"MCP auth rejected (HTTP {resp.status}).", status=resp.status,
                                       fallback_cli=True)
                if resp.status == 202 and not expect_reply:
                    return None
                if resp.status >= 400:
                    raise McpHttpError(f"MCP HTTP {resp.status}.", status=resp.status,
                                       fallback_cli=resp.status in (404, 405, 502, 503))
                if not expect_reply or not raw.strip():
                    return None
                ctype = (resp.headers.get_content_type() or "").lower()
                if ctype == "text/event-stream":
                    rpc = _parse_sse_json(raw)
                else:
                    rpc = json.loads(raw.decode("utf-8"))
        except McpHttpError:
            raise
        except (ConnectionRefusedError, socket.gaierror) as exc:
            raise McpHttpError(f"MCP server unreachable: {exc}", fallback_cli=True) from exc
        except (TimeoutError, socket.timeout, http.client.HTTPException, OSError, ValueError) as exc:
            if sent and request_sent_is_uncertain:
                raise McpHttpError(f"MCP send outcome uncertain after transmission: {exc}", uncertain=True) from exc
            raise McpHttpError(f"MCP request failed: {exc}", fallback_cli=not sent) from exc
        finally:
            try:
                conn.close()
            except OSError:
                pass
        if isinstance(rpc, dict) and rpc.get("error"):
            err = rpc["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            raise McpHttpError(f"MCP RPC error: {msg}")
        return rpc.get("result") if isinstance(rpc, dict) else None

    def initialize(self) -> dict:
        result = self._post({
            "jsonrpc": "2.0",
            "id": self._next_id(),
            "method": "initialize",
            "params": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "rook", "version": "1"},
            },
        })
        if isinstance(result, dict) and result.get("protocolVersion"):
            self.protocol_version = str(result["protocolVersion"])
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}, expect_reply=False)
        self._initialized = True
        return result or {}

    def call_tool(self, name: str, arguments: dict, *, timeout: float | None = None,
                  request_sent_is_uncertain: bool = False) -> dict:
        if not self._initialized:
            self.initialize()
        result = self._post({
            "jsonrpc": "2.0",
            "id": self._next_id(),
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }, timeout=timeout, request_sent_is_uncertain=request_sent_is_uncertain)
        return _extract_tool_json(result or {})

    def read_thread(self, thread_id: str, *, limit: int = 4, before_position=None,
                    environment_id: str | None = None, follow_full_text: bool = True,
                    max_pages: int = 10) -> dict:
        """Read thread messages without artificial truncation, following both message pages and nextTextOffset."""
        collected = []
        cursor = before_position
        thread_meta = {}
        next_cursor = None
        pages = 0
        while pages < max_pages:
            pages += 1
            remaining = max(1, limit - len(collected))
            args = {"threadId": thread_id, "limit": min(remaining, 100)}
            if cursor is not None:
                args["beforePosition"] = cursor
            if environment_id:
                args["environmentId"] = environment_id
            page = self.call_tool("t3_thread_read", args)
            if page.get("ok") is False and "error" in page:
                return page
            if isinstance(page.get("thread"), dict):
                thread_meta = page["thread"]
            items = list(page.get("messages") or page.get("items") or ())
            for item in items:
                text = item.get("text") or ""
                text_offset = item.get("nextTextOffset")
                msg_id = item.get("id") or item.get("messageId")
                pos = item.get("position")
                # Follow nextTextOffset chunks so long messages are never silently truncated.
                chunk_guard = 0
                while follow_full_text and isinstance(text_offset, int) and text_offset > 0 and chunk_guard < 20:
                    chunk_guard += 1
                    cont_args = {"threadId": thread_id, "limit": 1, "textOffset": text_offset}
                    if msg_id:
                        cont_args["messageId"] = msg_id
                    elif pos is not None:
                        cont_args["position"] = pos
                    if environment_id:
                        cont_args["environmentId"] = environment_id
                    cont = self.call_tool("t3_thread_read", cont_args)
                    cont_items = list(cont.get("messages") or cont.get("items") or ())
                    if not cont_items:
                        break
                    piece = cont_items[0].get("text") or ""
                    if not piece:
                        break
                    text += piece
                    next_off = cont_items[0].get("nextTextOffset")
                    if not isinstance(next_off, int) or next_off <= text_offset:
                        break
                    text_offset = next_off
                collected.append({
                    "role": item.get("role"),
                    "text": text,
                    **({"position": pos} if pos is not None else {}),
                })
            next_cursor = page.get("nextBeforePosition") or page.get("beforePosition")
            if len(collected) >= limit or not next_cursor or not items:
                break
            cursor = next_cursor
        return {
            "ok": True,
            "thread_id": thread_id,
            "title": thread_meta.get("title"),
            "status": thread_meta.get("status"),
            "pending_requests": thread_meta.get("pendingRequestCount") or 0,
            "messages": collected[-limit:] if limit > 0 else collected,
            "next_before_position": next_cursor,
        }

    def send_thread(self, thread_id: str, message: str, *, client_request_id: str,
                    mode: str = "auto", environment_id: str | None = None) -> dict:
        """Send via t3_thread_send with clientRequestId idempotency. Never auto-retries on uncertain timeout."""
        args = {
            "threadId": thread_id,
            "message": message,
            "mode": mode,
            "clientRequestId": client_request_id,
        }
        if environment_id:
            args["environmentId"] = environment_id
        res = self.call_tool("t3_thread_send", args, request_sent_is_uncertain=True)
        if res.get("ok") is False and "error" in res:
            return res
        return {
            "ok": True,
            "run_id": res.get("runId") or res.get("run_id"),
            "delivery": res.get("delivery") or "started",
            "raw": res,
        }


def _check():
    desk.refuse_real_state()
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading
    import time

    calls = []
    mode_flag = ["json"]

    class MockMcp(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            assert self.path == "/mcp"
            auth = self.headers.get("Authorization")
            if auth != "Bearer good-token":
                self.send_response(401)
                self.end_headers()
                return
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append(body)
            method = body.get("method")
            if method == "initialize":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Mcp-Session-Id", "sess-1")
                self.end_headers()
                self.wfile.write(json.dumps({"jsonrpc": "2.0", "id": body["id"],
                                             "result": {"protocolVersion": PROTOCOL_VERSION}}).encode())
                return
            if method == "notifications/initialized":
                self.send_response(202)
                self.end_headers()
                return
            if method == "tools/call":
                params = body["params"]
                name, args = params["name"], params["arguments"]
                if mode_flag[0] == "hang":
                    time.sleep(0.4)
                    return
                if name == "t3_thread_read":
                    if args.get("textOffset") == 10:
                        payload = {"thread": {"title": "Build", "status": "busy", "pendingRequestCount": 0},
                                   "messages": [{"id": "m2", "role": "assistant", "text": "PART2", "position": 2}]}
                    elif args.get("beforePosition") == 2:
                        payload = {"thread": {"title": "Build", "status": "busy", "pendingRequestCount": 0},
                                   "messages": [{"id": "m1", "role": "user", "text": "OLDER", "position": 1}]}
                    else:
                        payload = {"thread": {"title": "Build", "status": "busy", "pendingRequestCount": 0},
                                   "messages": [{"id": "m2", "role": "assistant", "text": "PART1-", "position": 2,
                                                 "nextTextOffset": 10}],
                                   "nextBeforePosition": 2}
                elif name == "t3_thread_send":
                    assert args["mode"] == "auto" and args["clientRequestId"] == "req-123"
                    payload = {"runId": "run:42", "delivery": "steered"}
                else:
                    payload = {}
                rpc = {"jsonrpc": "2.0", "id": body["id"], "result": {"structuredContent": payload}}
                self.send_response(200)
                if mode_flag[0] == "sse":
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    self.wfile.write(f"event: message\ndata: {json.dumps(rpc)}\n\n".encode())
                else:
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps(rpc).encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), MockMcp) as srv:
        t = threading.Thread(target=srv.serve_forever, args=(0.01,))
        t.start()
        try:
            url = f"http://127.0.0.1:{srv.server_port}/mcp"
            # 1) Reject 401 -> fallback_cli=True.
            bad = T3McpBridge(url, "bad-token")
            try:
                bad.initialize()
                raise AssertionError("Expected 401 error")
            except McpHttpError as exc:
                assert exc.status == 401 and exc.fallback_cli and not exc.uncertain

            # 2) Read with both nextTextOffset continuation and beforePosition pagination.
            bridge = T3McpBridge(url, "good-token", timeout=0.15)
            got = bridge.read_thread("t1", limit=2)
            assert got["ok"] and len(got["messages"]) == 2
            assert got["messages"][0]["text"] == "PART1-PART2" and got["messages"][1]["text"] == "OLDER"

            # 3) SSE response on busy steer.
            mode_flag[0] = "sse"
            sent = bridge.send_thread("t1", "Steer words", client_request_id="req-123", mode="auto")
            assert sent["ok"] and sent["delivery"] == "steered" and sent["run_id"] == "run:42"

            # 4) Timeout after send -> uncertain=True, fallback_cli=False (never auto-resend).
            mode_flag[0] = "hang"
            try:
                bridge.send_thread("t1", "Steer words", client_request_id="req-123", mode="auto")
                raise AssertionError("Expected uncertain timeout")
            except McpHttpError as exc:
                assert exc.uncertain and not exc.fallback_cli

            # 5) Shipping and contextual approval guards.
            assert needs_shipping_approval("Merge dev into main")
            assert needs_shipping_approval("yes, go ahead", awaiting_decision=True)
            assert needs_shipping_approval("Fix the button color", awaiting_decision=False) is None
            assert needs_shipping_approval("yes, fix the button color", awaiting_decision=False) is None

            # 6) Credential save/load with 0600 perms.
            saved_path = save_mcp_credential("secret-tok", url)
            assert (os.stat(saved_path).st_mode & 0o777) == 0o600
            loaded = load_mcp_credential(saved_path)
            assert loaded == {"token": "secret-tok", "url": url}
        finally:
            srv.shutdown()
            t.join()
    print("T3 bridge checks passed.")


if __name__ == "__main__" and sys.argv[1:] == ["--check"]:
    _check()
