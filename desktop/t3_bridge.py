"""Shared T3 MCP Streamable HTTP bridge with unrestricted pagination, idempotency, and CLI fallback."""

import base64
import contextlib
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit

import desk

PROTOCOL_VERSION = "2025-06-18"
EVENTS_VERSION = "2026-07-28"
EVENTS_EXTENSION = "io.modelcontextprotocol/events"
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
    return {
        "token": token,
        "url": str(data.get("url") or "").strip(),
        "method": str(data.get("method") or "token").strip(),
        "scope": str(data.get("scope") or "").strip(),
        "expires_at": data.get("expires_at"),
    }


def save_mcp_credential(token: str, url: str = "", path=None, *, extra: dict | None = None) -> Path:
    """Persist a dedicated mcp-client bearer credential with 0600 permissions."""
    target = Path(AUTH_FILE) if path is None else Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    record = {"token": token.strip(), "url": url.strip()}
    if isinstance(extra, dict):
        for k, v in extra.items():
            if v is not None and k not in ("token", "url"):
                record[k] = v
    payload = json.dumps(record, indent=2) + "\n"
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


def _http_json(method: str, url: str, *, body: bytes | None = None, content_type: str = "application/json",
               timeout: float = 8.0) -> tuple[int, dict]:
    parsed = urlsplit(url)
    conn_cls = {"http": http.client.HTTPConnection, "https": http.client.HTTPSConnection}.get(parsed.scheme)
    if conn_cls is None:
        raise McpHttpError(f"Unsupported URL scheme {parsed.scheme!r}.")
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    headers = {"Accept": "application/json", "User-Agent": "Rook/t3-bridge", "Connection": "close"}
    if body is not None:
        headers["Content-Type"] = content_type
    conn = conn_cls(parsed.hostname, parsed.port, timeout=timeout)
    try:
        conn.request(method, path, body=body, headers=headers)
        with conn.getresponse() as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                parsed_body = json.loads(raw) if raw.strip() else {}
            except ValueError:
                parsed_body = {"raw": raw}
            return resp.status, parsed_body if isinstance(parsed_body, dict) else {"data": parsed_body}
    finally:
        try:
            conn.close()
        except OSError:
            pass


def pkce_pair() -> tuple[str, str]:
    """Generate a standard RFC 7636 PKCE verifier and S256 challenge."""
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).decode("ascii").rstrip("=")
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
    return verifier, challenge


def discover_oauth(mcp_url: str, *, timeout: float = 5.0) -> dict:
    """Discover T3 Code's MCP OAuth 2.1 endpoints via RFC 9728 and RFC 8414 well-known metadata."""
    parsed = urlsplit(mcp_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    st1, res_meta = _http_json("GET", origin + "/.well-known/oauth-protected-resource", timeout=timeout)
    if st1 != 200:
        raise McpHttpError(f"OAuth resource discovery failed (HTTP {st1}).", status=st1)
    auth_servers = res_meta.get("authorization_servers") or [origin]
    issuer = str(auth_servers[0]).rstrip("/")
    st2, auth_meta = _http_json("GET", issuer + "/.well-known/oauth-authorization-server", timeout=timeout)
    if st2 != 200:
        raise McpHttpError(f"OAuth server metadata failed (HTTP {st2}).", status=st2)
    return {
        "resource": str(res_meta.get("resource") or mcp_url),
        "issuer": str(auth_meta.get("issuer") or issuer),
        "authorization_endpoint": str(auth_meta.get("authorization_endpoint") or ""),
        "token_endpoint": str(auth_meta.get("token_endpoint") or ""),
        "registration_endpoint": str(auth_meta.get("registration_endpoint") or ""),
        "scopes": list(auth_meta.get("scopes_supported") or res_meta.get("scopes_supported")
                       or ["orchestration:read", "orchestration:operate"]),
    }


def register_oauth_client(registration_endpoint: str, redirect_uri: str, *,
                          client_name: str = "Rook Voice Front End", timeout: float = 5.0) -> str:
    """Register an ephemeral public PKCE client via RFC 7591 dynamic client registration."""
    payload = json.dumps({
        "client_name": client_name,
        "redirect_uris": [redirect_uri],
        "grant_types": ["authorization_code"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    }).encode("utf-8")
    status, data = _http_json("POST", registration_endpoint, body=payload, timeout=timeout)
    client_id = str(data.get("client_id") or "").strip()
    if status not in (200, 201) or not client_id:
        raise McpHttpError(f"OAuth client registration failed (HTTP {status}): {data.get('error_description') or data.get('error') or ''}",
                           status=status)
    return client_id


def exchange_oauth_code(token_endpoint: str, *, code: str, redirect_uri: str, client_id: str,
                        code_verifier: str, resource: str, timeout: float = 8.0) -> dict:
    """Exchange an OAuth authorization code and PKCE verifier for a bearer access token."""
    form = urlencode({
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "code_verifier": code_verifier,
        "resource": resource,
    }).encode("utf-8")
    status, data = _http_json("POST", token_endpoint, body=form,
                              content_type="application/x-www-form-urlencoded", timeout=timeout)
    token = str(data.get("access_token") or "").strip()
    if status != 200 or not token:
        raise McpHttpError(f"OAuth token exchange failed (HTTP {status}): {data.get('error_description') or data.get('error') or ''}",
                           status=status)
    return data


def _launch_browser_url(url: str) -> bool:
    """Open an approval URL in the user's browser (preferring omarchy-launch-browser on Omarchy Linux)."""
    candidates = []
    if desk.IS_LINUX:
        if exe := shutil.which("omarchy-launch-browser"):
            candidates.append([exe, url])
        if exe := shutil.which("xdg-open"):
            candidates.append([exe, url])
    elif desk.IS_MAC:
        candidates.append(["open", url])
    for cmd in candidates:
        try:
            subprocess.Popen(cmd, start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except OSError:
            continue
    return False


def oauth_pair(mcp_url: str, *, client_name: str = "Rook Voice Front End", open_browser=None,
               timeout: float = 300.0, auth_path=None, on_url=None) -> dict:
    """Run the sanctioned MCP OAuth 2.1 + PKCE browser approval flow and save the approved bearer token (0600)."""
    meta = discover_oauth(mcp_url)
    for req_key in ("authorization_endpoint", "token_endpoint", "registration_endpoint"):
        if not meta.get(req_key):
            raise McpHttpError(f"T3 OAuth metadata missing {req_key}.")
    done = threading.Event()
    outcome = {}

    class CallbackHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            parts = urlsplit(self.path)
            if parts.path != "/callback":
                self.send_response(404)
                self.end_headers()
                return
            qs = parse_qs(parts.query)
            outcome["code"] = (qs.get("code") or [""])[0]
            outcome["state"] = (qs.get("state") or [""])[0]
            outcome["error"] = (qs.get("error") or [""])[0]
            outcome["error_description"] = (qs.get("error_description") or [""])[0]
            ok = bool(outcome["code"]) and not outcome["error"]
            html = (
                "<!doctype html><html><body style='font-family:sans-serif;padding:2rem;'>"
                "<h2>Rook Voice Front End approved</h2>"
                "<p>You can close this tab and talk to Rook right away.</p></body></html>"
                if ok else
                "<!doctype html><html><body style='font-family:sans-serif;padding:2rem;'>"
                "<h2>Rook approval did not complete</h2>"
                f"<p>{outcome['error_description'] or outcome['error'] or 'Missing authorization code.'}</p></body></html>"
            )
            self.send_response(200 if ok else 400)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html.encode("utf-8"))
            done.set()

    server = HTTPServer(("127.0.0.1", 0), CallbackHandler)
    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}/callback"
    client_id = register_oauth_client(meta["registration_endpoint"], redirect_uri, client_name=client_name)
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(24)
    auth_url = meta["authorization_endpoint"] + "?" + urlencode({
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
        "scope": " ".join(meta["scopes"]),
        "resource": meta["resource"],
    })
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
    thread.start()
    try:
        if on_url:
            on_url(auth_url)
        opened = False
        if open_browser is not False:
            launcher = open_browser if callable(open_browser) else _launch_browser_url
            opened = bool(launcher(auth_url))
        if not done.wait(timeout):
            return {"ok": False, "error": f"Timed out after {int(timeout)} seconds waiting for browser approval.",
                    "auth_url": auth_url, "opened": opened}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

    if outcome.get("error"):
        return {"ok": False, "error": outcome.get("error_description") or outcome["error"], "auth_url": auth_url}
    if not outcome.get("code") or outcome.get("state") != state:
        return {"ok": False, "error": "OAuth callback state mismatch or missing code."}

    tok_data = exchange_oauth_code(
        meta["token_endpoint"], code=outcome["code"], redirect_uri=redirect_uri,
        client_id=client_id, code_verifier=verifier, resource=meta["resource"],
    )
    access_token = str(tok_data["access_token"]).strip()
    expires_in = tok_data.get("expires_in")
    expires_at = round(time.time() + float(expires_in), 1) if isinstance(expires_in, (int, float)) else None
    saved = save_mcp_credential(access_token, meta["resource"], path=auth_path, extra={
        "method": "oauth",
        "client_id": client_id,
        "token_endpoint": meta["token_endpoint"],
        "refresh_token": tok_data.get("refresh_token"),
        "expires_at": expires_at,
        "scope": tok_data.get("scope") or " ".join(meta["scopes"]),
    })
    # Verify the approved token works immediately on /mcp.
    verified = False
    try:
        bridge = T3McpBridge(meta["resource"], access_token, timeout=5.0)
        bridge.initialize()
        verified = True
    except Exception:
        verified = False
    return {"ok": True, "path": str(saved), "url": meta["resource"], "verified": verified,
            "scope": tok_data.get("scope") or " ".join(meta["scopes"])}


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

    @contextlib.contextmanager
    def _post_events(self, method, params, stop_event=None):
        """Events negotiate their own protocol on each request, outside the tools session."""
        parsed = urlsplit(self.url)
        connection = {"http": http.client.HTTPConnection, "https": http.client.HTTPSConnection}.get(parsed.scheme)
        if not connection:
            raise McpHttpError("Unsupported MCP URL.")
        path = (parsed.path or "/mcp") + ("?" + parsed.query if parsed.query else "")
        headers = {
            "Authorization": f"Bearer {self.token}", "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": EVENTS_VERSION,
            "MCP-Method": method, "User-Agent": "Rook/t3-bridge",
        }
        if "name" in params:
            headers["MCP-Name"] = params["name"]
        params["_meta"] = {
            "io.modelcontextprotocol/protocolVersion": EVENTS_VERSION,
            "io.modelcontextprotocol/clientCapabilities": {"extensions": {EVENTS_EXTENSION: {}}},
            "io.modelcontextprotocol/clientInfo": {"name": "rook", "version": "1"},
        }
        body = json.dumps({"jsonrpc": "2.0", "id": self._next_id(), "method": method, "params": params})
        conn = connection(parsed.hostname, parsed.port, timeout=self.timeout)
        done = threading.Event()
        try:
            conn.request("POST", path, body.encode(), headers)
            if method == "events/stream":
                sock = conn.sock  # getresponse can transfer ownership to the response.
                sock.settimeout(params["heartbeatMs"] / 1000 * 2 + 5)
                if stop_event is not None:
                    def interrupt():
                        while not done.wait(0.1):
                            if stop_event.is_set():
                                with contextlib.suppress(OSError):
                                    sock.shutdown(socket.SHUT_RDWR)
                                return
                    threading.Thread(target=interrupt, daemon=True).start()
            with conn.getresponse() as response:
                if response.status >= 400:
                    raise McpHttpError(f"MCP events HTTP {response.status}.", status=response.status)
                if method == "events/stream":
                    yield response
                else:
                    raw = response.read()
                    rpc = (_parse_sse_json(raw) if response.headers.get_content_type() == "text/event-stream"
                           else json.loads(raw))
                    if not isinstance(rpc, dict) or not isinstance(rpc.get("result"), dict):
                        raise McpHttpError("Invalid MCP events response.")
                    yield rpc["result"]
        finally:
            done.set()
            conn.close()

    def discover_events(self) -> bool:
        try:
            with self._post_events("server/discover", {}) as result:
                versions = result.get("supportedVersions")
                extensions = result.get("capabilities", {}).get("extensions")
                return (isinstance(versions, list) and EVENTS_VERSION in versions
                        and isinstance(extensions, dict) and EVENTS_EXTENSION in extensions)
        except (OSError, http.client.HTTPException, ValueError, AttributeError):
            return False

    def list_events(self) -> set[str]:
        with self._post_events("events/list", {}) as result:
            return {event["name"] for event in result.get("events", ())
                    if isinstance(event, dict) and event.get("name") and "push" in event.get("delivery", ())}

    def stream_events(self, name, *, cursor=None, arguments=None, heartbeat_ms=30000, stop_event=None):
        """Yield T3's SSE notifications with their parameters and a short type."""
        if stop_event is not None and stop_event.is_set():
            return
        params = {"name": name, "cursor": cursor, "arguments": arguments or {}, "heartbeatMs": heartbeat_ms}
        try:
            with self._post_events("events/stream", params, stop_event) as response:
                for line in response:
                    if stop_event is not None and stop_event.is_set():
                        return
                    if not line.startswith(b"data:"):
                        continue
                    payload = line[5:].strip()
                    if not payload:
                        continue
                    rpc = json.loads(payload)
                    prefix, _, kind = rpc.get("method", "").rpartition("/")
                    if prefix == "notifications/events" and kind in ("active", "event", "heartbeat", "terminated"):
                        yield {**rpc["params"], "type": kind}
                        if kind == "terminated":
                            return
        except (OSError, http.client.HTTPException):
            if stop_event is None or not stop_event.is_set():
                raise

    @staticmethod
    def _normalize_role(item: dict) -> str | None:
        role = item.get("role")
        if role:
            return role
        kind = str(item.get("type") or "").lower()
        if kind == "user_message":
            return "user"
        if kind == "assistant_message":
            return "assistant"
        return None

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
                item_id = item.get("itemId") or item.get("id") or item.get("messageId")
                pos = item.get("position")
                # Follow nextTextOffset chunks so long messages are never silently truncated.
                chunk_guard = 0
                while follow_full_text and item_id and isinstance(text_offset, int) and text_offset > 0 and chunk_guard < 20:
                    chunk_guard += 1
                    cont_args = {"threadId": thread_id, "itemId": item_id, "limit": 1, "textOffset": text_offset}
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
                    "role": self._normalize_role(item),
                    "runId": item.get("runId"),
                    "text": text,
                    **({"position": pos} if pos is not None else {}),
                })
            next_cursor = page.get("nextBeforePosition") or page.get("beforePosition") or page.get("earlierPosition")
            if len(collected) >= limit or not next_cursor or not items:
                break
            cursor = next_cursor
        return {
            "ok": True,
            "thread_id": thread_id,
            "title": thread_meta.get("title"),
            "status": thread_meta.get("status"),
            "settled": bool(thread_meta.get("settled")),
            "archived": bool(thread_meta.get("archived")),
            "snoozed": bool(thread_meta.get("snoozed")),
            "pinned": bool(thread_meta.get("pinned")),
            "pending_requests": thread_meta.get("pendingRequestCount") or 0,
            "thread": thread_meta,
            "messages": collected[-limit:] if limit > 0 else collected,
            "next_before_position": next_cursor,
        }

    def read_thread_show(self, thread_id: str, *, limit: int = 6,
                         environment_id: str | None = None) -> dict:
        """Return a t3 thread show --json compatible dict via MCP t3_thread_read (zero CLI/SSH)."""
        res = self.read_thread(thread_id, limit=limit, environment_id=environment_id)
        if not res.get("ok"):
            return res
        messages = [
            {"role": m.get("role") or "assistant", "runId": m.get("runId"), "text": m.get("text") or ""}
            for m in (res.get("messages") or ())
        ]
        return {"thread": res.get("thread") or {}, "messages": messages, "error": None}

    def wait_thread(self, thread_id: str, *, run_id: str | None = None, timeout_ms: int = 45000,
                    until_delegated_work_settled: bool = False, environment_id: str | None = None) -> dict:
        """Long-poll a thread's run on T3 MCP (up to 45 s per call), waking immediately on completion or wait."""
        clamped_ms = max(1000, min(int(timeout_ms), 45000))
        args = {"threadId": thread_id, "timeoutMs": clamped_ms}
        if run_id:
            args["runId"] = run_id
        if until_delegated_work_settled:
            args["untilDelegatedWorkSettled"] = True
        if environment_id:
            args["environmentId"] = environment_id
        return self.call_tool("t3_thread_wait", args, timeout=clamped_ms / 1000.0 + 10.0)

    def list_threads(self, *, all_projects: bool = True, project_id: str | None = None,
                     statuses: list[str] | None = None, title_contains: str | None = None,
                     settled: bool | None = None, include_subagents: bool = False,
                     limit: int = 100, cursor: int | None = None,
                     environment_id: str | None = None) -> dict:
        """List threads over T3 MCP (top-level only by default; pass include_subagents=True for child threads)."""
        args = {"limit": max(1, min(int(limit), 100)), "includeSubagents": bool(include_subagents)}
        if project_id:
            args["projectId"] = project_id
        elif all_projects:
            args["allProjects"] = True
        if statuses:
            args["statuses"] = list(statuses)
        if title_contains:
            args["titleContains"] = title_contains
        if settled is not None:
            args["settled"] = bool(settled)
        if cursor is not None:
            args["cursor"] = int(cursor)
        if environment_id:
            args["environmentId"] = environment_id
        return self.call_tool("t3_thread_list", args)

    def probe_capabilities(self) -> dict:
        """Inspect negotiated MCP capabilities (such as resources.subscribe) without failing."""
        info = self.initialize()
        caps = (info.get("capabilities") or {}) if isinstance(info, dict) else {}
        if not isinstance(caps, dict):
            caps = {}
        res_caps = caps.get("resources") if isinstance(caps, dict) else {}
        return {
            "protocol_version": self.protocol_version,
            "server": info.get("serverInfo") if isinstance(info, dict) else {},
            "resources_subscribe": bool(isinstance(res_caps, dict) and res_caps.get("subscribe")),
            "tools_list_changed": bool(isinstance(caps.get("tools"), dict) and caps["tools"].get("listChanged")),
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

    def list_environment_links(self) -> dict:
        return self.call_tool("t3_environment_links", {})

    def orchestrator_capabilities(self, *, environment_id=None, search=None) -> dict:
        args = {}
        if environment_id:
            args["environmentId"] = environment_id
        if search:
            args["search"] = search
        return self.call_tool("orchestrator_capabilities", args)

    def list_projects(self, *, environment_id: str | None = None) -> dict:
        """List T3 projects on the local or linked remote environment."""
        args = {}
        if environment_id:
            args["environmentId"] = environment_id
        return self.call_tool("t3_project_list", args)

    def search_threads(self, query: str, *, project_id: str | None = None, limit: int = 20,
                       environment_id: str | None = None) -> dict:
        """Search active T3 threads by title, branch, PR, project, or message text."""
        args = {"query": query, "limit": max(1, min(int(limit), 50))}
        if project_id:
            args["projectId"] = project_id
        if environment_id:
            args["environmentId"] = environment_id
        return self.call_tool("t3_thread_search", args)

    def launch_thread(self, project_id: str | None = None, *, message: str, title: str = "New thread",
                      generate_title: bool = True, model_selection: dict | None = None,
                      runtime_mode: str | None = None, interaction_mode: str = "default",
                      scratch: bool = False, environment_id: str | None = None,
                      client_request_id: str | None = None) -> dict:
        """Launch a new top-level T3 thread over MCP with idempotent clientRequestId."""
        args = {
            "title": title or "New thread",
            "message": message,
            "interactionMode": interaction_mode,
        }
        if runtime_mode is not None:
            args["runtimeMode"] = runtime_mode
        if scratch:
            args["scratch"] = True
        elif project_id:
            args["projectId"] = project_id
        if generate_title:
            args["generateTitle"] = True
        if isinstance(model_selection, dict) and model_selection:
            args["modelSelection"] = model_selection
        if environment_id:
            args["environmentId"] = environment_id
        if client_request_id:
            args["clientRequestId"] = client_request_id
        res = self.call_tool("t3_thread_launch", args, request_sent_is_uncertain=True)
        if res.get("ok") is False and "error" in res:
            return res
        return {
            "ok": True,
            "thread_id": res.get("threadId") or res.get("id") or "",
            "run_id": res.get("runId") or res.get("latestRunId") or "",
            "title": res.get("title") or title or "New thread",
            "link": res.get("link") or "",
            "raw": res,
        }

    def organize_thread(self, thread_id: str, action: str, *, snoozed_until: str | None = None,
                        environment_id: str | None = None) -> dict:
        """Settle, unsettle, pin, unpin, snooze, unsnooze, archive, unarchive, or mark a thread unread."""
        args = {"threadId": thread_id, "action": action}
        if snoozed_until:
            args["snoozedUntil"] = snoozed_until
        if environment_id:
            args["environmentId"] = environment_id
        res = self.call_tool("t3_thread_organize", args)
        if res.get("ok") is False and "error" in res:
            return res
        return {"ok": True, "thread_id": thread_id, "action": action, "raw": res}

    def update_thread(self, thread_id: str, action: str = "rename", *, title: str | None = None,
                      environment_id: str | None = None, client_request_id: str | None = None) -> dict:
        """Rename a thread or regenerate its title."""
        args = {"threadId": thread_id, "action": action}
        if title:
            args["title"] = title
        if environment_id:
            args["environmentId"] = environment_id
        if client_request_id:
            args["clientRequestId"] = client_request_id
        res = self.call_tool("t3_thread_update", args)
        if res.get("ok") is False and "error" in res:
            return res
        return {"ok": True, "thread_id": thread_id, "title": res.get("title") or title or "", "raw": res}

    def interrupt_thread(self, thread_id: str, *, reason: str | None = None,
                         environment_id: str | None = None, client_request_id: str | None = None) -> dict:
        """Interrupt a thread's running turn (never passes stop)."""
        args = {"threadId": thread_id}
        if reason:
            args["reason"] = reason
        if environment_id:
            args["environmentId"] = environment_id
        if client_request_id:
            args["clientRequestId"] = client_request_id
        res = self.call_tool("t3_thread_interrupt", args, request_sent_is_uncertain=True)
        if res.get("ok") is False and "error" in res:
            return res
        return {"ok": True, "thread_id": thread_id, "raw": res}

    def pending_request(self, action: str, *, thread_id: str | None = None, request_id: str | None = None,
                        answers: dict | None = None, environment_id: str | None = None) -> dict:
        """List, read, or respond to pending user questions in a T3 thread."""
        args = {"action": action}
        if thread_id:
            args["threadId"] = thread_id
        if request_id:
            args["requestId"] = request_id
        if answers is not None:
            args["answers"] = answers
        if environment_id:
            args["environmentId"] = environment_id
        return self.call_tool("t3_pending_request", args, request_sent_is_uncertain=action == "respond")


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

        def do_GET(self):
            origin = f"http://127.0.0.1:{self.server.server_port}"
            if self.path == "/.well-known/oauth-protected-resource":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"resource": origin + "/mcp", "authorization_servers": [origin],
                                             "scopes_supported": ["orchestration:read", "orchestration:operate"]}).encode())
                return
            if self.path == "/.well-known/oauth-authorization-server":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({
                    "issuer": origin,
                    "authorization_endpoint": origin + "/oauth/mcp/authorize",
                    "token_endpoint": origin + "/oauth/mcp/token",
                    "registration_endpoint": origin + "/oauth/mcp/register",
                    "scopes_supported": ["orchestration:read", "orchestration:operate"],
                }).encode())
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self):
            if self.path == "/oauth/mcp/register":
                reg = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                assert reg["token_endpoint_auth_method"] == "none" and reg["redirect_uris"]
                self.send_response(201)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"client_id": "cid-rook-1"}).encode())
                return
            if self.path == "/oauth/mcp/token":
                form = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8"))
                assert form["grant_type"] == ["authorization_code"] and form["client_id"] == ["cid-rook-1"]
                assert form["code"] == ["auth-code-9"] and form["code_verifier"][0]
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"access_token": "good-token", "token_type": "Bearer",
                                             "expires_in": 3600, "scope": "orchestration:read orchestration:operate"}).encode())
                return
            assert self.path == "/mcp"
            auth = self.headers.get("Authorization")
            if auth != "Bearer good-token":
                self.send_response(401)
                self.end_headers()
                return
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append(body)
            method = body.get("method")
            if method in ("server/discover", "events/list", "events/stream"):
                params = body["params"]
                assert self.headers["MCP-Method"] == method and self.headers.get("MCP-Name") == params.get("name")
                assert self.headers["MCP-Protocol-Version"] == "2026-07-28"
                assert self.headers["Content-Type"] == "application/json"
                assert self.headers["Accept"] == "application/json, text/event-stream"
                assert params["_meta"] == {
                    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                    "io.modelcontextprotocol/clientCapabilities": {"extensions": {"io.modelcontextprotocol/events": {}}},
                    "io.modelcontextprotocol/clientInfo": {"name": "rook", "version": "1"},
                }
                if isinstance(mode_flag[0], int):
                    self.send_error(mode_flag[0])
                    return
                self.send_response(200)
                if method == "events/stream":
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    for kind, fields in (("active", {"cursor": "1", "truncated": True}),
                                         ("event", {"eventId": "e", "data": {"threadId": "t"}}),
                                         ("heartbeat", {"cursor": "2"}), ("terminated", {"error": {"code": -32024}})):
                        msg = {"jsonrpc": "2.0", "method": "notifications/events/" + kind, "params": fields}
                        self.wfile.write(b"data: " + json.dumps(msg).encode() + b"\n\n")
                        if mode_flag[0] == "idle":
                            self.connection.settimeout(3)
                            self.rfile.read(1)
                            return
                    return
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                result = ({"supportedVersions": [PROTOCOL_VERSION if mode_flag[0] == "old" else EVENTS_VERSION],
                           "capabilities": {"extensions": {} if mode_flag[0] == "missing" else {EVENTS_EXTENSION: {}}}}
                          if method == "server/discover" else
                          {"events": [{"name": "thread.needs_input", "delivery": ["poll", "push"]},
                                      {"name": "other", "delivery": ["poll"]}]})
                self.wfile.write(json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": result}).encode())
                return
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
                        assert args.get("itemId") == "m2" and "messageId" not in args
                        payload = {"thread": {"title": "Build", "status": "busy", "settled": False, "pendingRequestCount": 0},
                                   "items": [{"itemId": "m2", "type": "assistant_message", "runId": "r2", "text": "PART2", "position": 2}]}
                    elif args.get("beforePosition") == 2:
                        payload = {"thread": {"title": "Build", "status": "busy", "settled": False, "pendingRequestCount": 0},
                                   "items": [{"itemId": "m1", "type": "user_message", "runId": "r1", "text": "OLDER", "position": 1}]}
                    else:
                        payload = {"thread": {"title": "Build", "status": "busy", "settled": False, "pendingRequestCount": 0},
                                   "items": [{"itemId": "m2", "type": "assistant_message", "runId": "r2", "text": "PART1-", "position": 2,
                                              "nextTextOffset": 10}],
                                   "nextBeforePosition": 2}
                elif name == "t3_thread_wait":
                    payload = {"threadId": args["threadId"], "runId": "r2", "status": "completed", "timedOut": False}
                elif name == "t3_thread_list":
                    payload = {"threads": [{"threadId": "t1", "title": "Build", "status": "completed", "settled": False}]}
                elif name == "t3_environment_links":
                    payload = {"links": [{"environmentId": "e", "status": "expired", "access": "read-only"}]}
                elif name == "orchestrator_capabilities":
                    payload = args
                elif name == "t3_project_list":
                    payload = {"projects": [{"projectId": "p1", "name": "demo-research", "path": "/tmp/demo-research"}]}
                elif name == "t3_thread_launch":
                    assert args["projectId"] == "p1" and args.get("generateTitle") is True
                    payload = {"threadId": "t-new", "runId": "run:1", "title": "New thread"}
                elif name == "t3_thread_organize":
                    payload = {"threadId": args["threadId"], "action": args["action"]}
                elif name == "t3_thread_update":
                    payload = {"threadId": args["threadId"], "title": args.get("title") or "Renamed"}
                elif name == "t3_thread_interrupt":
                    assert "stop" not in args
                    payload = {"threadId": args["threadId"], "interrupted": True}
                elif name == "t3_pending_request":
                    payload = {"requestIds": ["q1"]} if args["action"] == "list" else {"ok": True}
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

            # 2) Read with both nextTextOffset continuation, beforePosition pagination, settled, and role normalization.
            bridge = T3McpBridge(url, "good-token", timeout=0.15)
            assert bridge.discover_events() and bridge.list_events() == {"thread.needs_input"}
            args = {"includeSubagentChildren": True}
            events = list(bridge.stream_events("thread.needs_input", cursor="0", arguments=args))
            assert [e["type"] for e in events] == ["active", "event", "heartbeat", "terminated"]
            assert events[0]["truncated"] and events[1]["data"]["threadId"] == "t"
            assert events[2]["cursor"] == "2" and events[3]["error"]["code"] == -32024
            params = calls[-1]["params"]
            assert params["cursor"] == "0" and params["arguments"] == args and params["heartbeatMs"] == 30000
            for mode in (400, 404, 405, "old", "missing"):
                mode_flag[0] = mode
                assert not bridge.discover_events()
            mode_flag[0] = "idle"
            stop = threading.Event()
            stream = bridge.stream_events("thread.needs_input", stop_event=stop)
            assert next(stream)["type"] == "active"
            timer = threading.Timer(0.05, stop.set)
            timer.start()
            started = time.monotonic()
            assert list(stream) == [] and time.monotonic() - started < 2
            timer.join()
            mode_flag[0] = "json"
            assert bridge.protocol_version == PROTOCOL_VERSION and not bridge._initialized
            got = bridge.read_thread("t1", limit=2)
            assert got["ok"] and got["settled"] is False and len(got["messages"]) == 2
            assert got["messages"][0]["text"] == "PART1-PART2" and got["messages"][0]["role"] == "assistant"
            assert got["messages"][1]["text"] == "OLDER" and got["messages"][1]["role"] == "user"
            show_got = bridge.read_thread_show("t1", limit=2)
            assert show_got["thread"]["title"] == "Build" and show_got["messages"][0]["role"] == "assistant"
            w_got = bridge.wait_thread("t1", timeout_ms=2000)
            assert w_got["status"] == "completed" and w_got["timedOut"] is False
            l_got = bridge.list_threads(limit=5)
            assert l_got["threads"][0]["threadId"] == "t1"
            p_got = bridge.list_projects()
            assert p_got["projects"][0]["projectId"] == "p1"
            ln_got = bridge.launch_thread("p1", message="Research TTS", generate_title=True,
                                          model_selection={"instanceId": "antigravity", "model": "gemini-4-neon"})
            assert ln_got["ok"] and ln_got["thread_id"] == "t-new"
            assert "runtimeMode" not in calls[-1]["params"]["arguments"]
            bridge.launch_thread("p1", message="Check", environment_id="e", runtime_mode="auto")
            assert calls[-1]["params"]["arguments"]["runtimeMode"] == "auto"
            assert bridge.list_environment_links()["links"][0] == {"environmentId": "e", "status": "expired", "access": "read-only"}
            assert bridge.orchestrator_capabilities(environment_id="e", search="sol") == {"environmentId": "e", "search": "sol"}
            bridge.list_projects(environment_id="e")
            assert calls[-1]["params"]["arguments"] == {"environmentId": "e"}
            assert bridge.organize_thread("t1", "settle")["ok"]
            assert bridge.update_thread("t1", "rename", title="Architect")["title"] == "Architect"
            assert bridge.interrupt_thread("t1", reason="Owner asked to stop")["ok"]
            assert bridge.pending_request("list", thread_id="t1")["requestIds"] == ["q1"]
            caps = bridge.probe_capabilities()
            assert caps["protocol_version"] == PROTOCOL_VERSION and caps["resources_subscribe"] is False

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

            for action, uncertain in ((lambda: bridge.interrupt_thread("t1"), True),
                                      (lambda: bridge.pending_request("respond", request_id="q1"), True),
                                      (lambda: bridge.pending_request("list"), False)):
                try:
                    action()
                    raise AssertionError("Expected timeout")
                except McpHttpError as exc:
                    assert exc.uncertain == uncertain

            # 5) Shipping and contextual approval guards.
            assert needs_shipping_approval("Merge dev into main")
            assert needs_shipping_approval("yes, go ahead", awaiting_decision=True)
            assert needs_shipping_approval("Fix the button color", awaiting_decision=False) is None
            assert needs_shipping_approval("yes, fix the button color", awaiting_decision=False) is None

            # 6) Credential save/load with 0600 perms.
            saved_path = save_mcp_credential("secret-tok", url)
            assert (os.stat(saved_path).st_mode & 0o777) == 0o600
            loaded = load_mcp_credential(saved_path)
            assert loaded["token"] == "secret-tok" and loaded["url"] == url

            # 7) Full OAuth 2.1 + PKCE discovery, registration, callback, exchange, and /mcp verify.
            def sim_browser(auth_url):
                qs = parse_qs(urlsplit(auth_url).query)
                assert qs["code_challenge_method"] == ["S256"] and qs["client_id"] == ["cid-rook-1"]
                cb = qs["redirect_uri"][0] + "?" + urlencode({"code": "auth-code-9", "state": qs["state"][0]})
                def hit():
                    cb_u = urlsplit(cb)
                    c = http.client.HTTPConnection(cb_u.hostname, cb_u.port, timeout=2)
                    c.request("GET", cb_u.path + "?" + cb_u.query)
                    r = c.getresponse()
                    assert r.status == 200
                    r.read()
                    c.close()
                threading.Thread(target=hit, daemon=True).start()
                return True

            oauth_res = oauth_pair(url, open_browser=sim_browser, timeout=5.0, auth_path=saved_path)
            assert oauth_res["ok"] and oauth_res["verified"]
            assert load_mcp_credential(saved_path)["token"] == "good-token"
        finally:
            srv.shutdown()
            t.join()
    print("T3 bridge checks passed.")


if __name__ == "__main__" and sys.argv[1:] == ["--check"]:
    _check()
