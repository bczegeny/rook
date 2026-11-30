"""A thin client's surface: the small HTTP endpoint a paired device may offer Rook (docs/thin-clients.md).

A device registers its surface with the phone protocol (kind "surface"): a port, a token, and the abilities it serves.
Rook calls it only at the address the device's own connection came from, never at a host the device names, so a
device cannot point Rook at another machine. Each call carries the token as a bearer token and has a short time limit.
Any failure answers None or False: a surface that is slow, gone or wrong costs a turn its screen context, never the
turn. Nothing here logs, and the token never shows in a Surface's repr.

The standard library only. Run the check: python desktop/surface.py --check
"""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import re
from urllib.parse import parse_qs, urlencode

ABILITIES = ("window", "capture", "type", "note")
# Printable ASCII with no space, so the token goes into a header as it is. 32 characters at the least, so it cannot be
# guessed.
TOKEN_RE = re.compile(r"[\x21-\x7e]{32,}")
# Each call's time limit, so a slow or gone device never holds a turn: a request waits on /window before its turn
# starts, and a capture as long as one at the desk may take (rook.py's SHOT_SECONDS). /type answers once the text is
# typed, and a device types a character at a time, so a chat line takes seconds.
WINDOW_SECONDS = 1.0
CAPTURE_SECONDS = 3.0
TYPE_SECONDS = 20.0
NOTE_SECONDS = 3.0
# The most of a device's answer Rook reads into memory: a short JSON answer, and an image as large as POST /image takes.
MAX_JSON_BYTES = 16384
MAX_JPEG_BYTES = 4 * 1024 * 1024
JPEG_MAGIC = b"\xff\xd8\xff"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
# A capture's kinds, by the first bytes of the image. JPEG is the default: small and fast for a whole window. PNG is
# for a caller that needs exact pixels, such as a small region.
CAPTURE_MAGIC = {"jpeg": JPEG_MAGIC, "png": PNG_MAGIC}


def valid_token(token):
    """Whether token may be a surface's token."""
    return isinstance(token, str) and TOKEN_RE.fullmatch(token) is not None


def plain(value):
    """A window's app or title as one line of plain text, or None."""
    if not isinstance(value, str):
        return None
    text = " ".join("".join(ch if ch.isprintable() else " " for ch in value).split())
    return text or None


class Surface:
    """One device's surface, at the address its own connection came from. Its methods never raise."""

    __slots__ = ("device_id", "name", "abilities", "base", "_host", "_port", "_token")

    def __init__(self, device_id, name, abilities, host, port, token):
        address = ipaddress.ip_address(host)  # An address only, never a name a lookup could send elsewhere.
        if not (isinstance(port, int) and not isinstance(port, bool) and 0 < port < 65536):
            raise ValueError("A surface's port is a number from 1 to 65535.")
        if not valid_token(token):
            raise ValueError("A surface's token is 32 or more printable characters.")
        self.device_id, self.name = device_id, name
        self.abilities = frozenset(ability for ability in abilities if ability in ABILITIES)
        self._host, self._port, self._token = str(address), port, token
        self.base = f"http://{f'[{address}]' if address.version == 6 else address}:{port}"

    def __repr__(self):
        return f"Surface({self.device_id!r}, {self.name!r}, {sorted(self.abilities)}, {self.base!r})"

    async def window(self):
        """The device's focused window, as {"app", "title", "width", "height"}, or None."""
        if "window" not in self.abilities:
            return None
        found = self._json(await self._call("GET", "/window", None, MAX_JSON_BYTES, WINDOW_SECONDS))
        if not isinstance(found, dict):
            return None
        width, height = found.get("width"), found.get("height")
        if not all(isinstance(n, int) and not isinstance(n, bool) and n > 0 for n in (width, height)):
            return None  # No window has focus there, or the answer is not one.
        return {"app": plain(found.get("app")), "title": plain(found.get("title")), "width": width, "height": height}

    async def capture(self, x, y, w, h, scale=1.0, kind="jpeg"):
        """A region of the focused window, scaled by scale (above 0, at most 1), as kind's bytes (jpeg, the default,
        or png), or None."""
        if "capture" not in self.abilities or kind not in CAPTURE_MAGIC:
            return None
        whole = all(isinstance(n, int) and not isinstance(n, bool) for n in (x, y, w, h))
        number = isinstance(scale, (int, float)) and not isinstance(scale, bool)
        if not (whole and x >= 0 and y >= 0 and w > 0 and h > 0 and number and 0 < scale <= 1):
            return None
        query = urlencode({"x": x, "y": y, "w": w, "h": h, "scale": f"{scale:.4g}", "kind": kind})
        answer = await self._call("GET", f"/capture?{query}", None, MAX_JPEG_BYTES, CAPTURE_SECONDS)
        if not answer or answer[0] != 200:  # 503: no frame to give.
            return None
        image = answer[1]
        return image if image.startswith(CAPTURE_MAGIC[kind]) else None

    async def type(self, text):
        """Type text the owner approved into the focused window. (ok, HTTP status), with no status when the call
        failed: then it may still have been typed."""
        if "type" not in self.abilities:
            return False, None
        return self._done(await self._call("POST", "/type", {"text": text, "approved": True}, MAX_JSON_BYTES,
                                           TYPE_SECONDS))

    async def note(self, text):
        """Hand an app on the device a note, for the app's own use. (ok, HTTP status), with no status when the call
        failed."""
        if "note" not in self.abilities:
            return False, None
        return self._done(await self._call("POST", "/note", {"text": text}, MAX_JSON_BYTES, NOTE_SECONDS))

    @staticmethod
    def _json(answer):
        if not answer or answer[0] != 200:
            return None
        try:
            return json.loads(answer[1])
        except ValueError:
            return None

    @staticmethod
    def _done(answer):
        return (answer[0] == 200, answer[0]) if answer else (False, None)

    async def _call(self, method, path, body, limit, seconds):
        """(status, body) of one request to the surface, or None when it failed or took longer than seconds."""
        try:
            return await asyncio.wait_for(self._exchange(method, path, body, limit), seconds)
        except Exception:  # Refused, reset, timed out, too large, or not HTTP: the same to every caller.
            return None

    async def _exchange(self, method, path, body, limit):
        reader, writer = await asyncio.open_connection(self._host, self._port)
        try:
            data = b"" if body is None else json.dumps(body).encode()
            head = [f"{method} {path} HTTP/1.1", f"Host: {self.base.removeprefix('http://')}",
                    f"Authorization: Bearer {self._token}", "Connection: close"]
            if method == "POST":
                head += ["Content-Type: application/json", f"Content-Length: {len(data)}"]
            writer.write(("\r\n".join(head) + "\r\n\r\n").encode("ascii") + data)
            await writer.drain()
            top = await reader.readuntil(b"\r\n\r\n")  # The reader's 64 KiB limit bounds the headers.
            lines = top.decode("latin-1").split("\r\n")
            version, status, _ = (lines[0] + "  ").split(" ", 2)
            if not version.startswith("HTTP/1.") or not (status.isascii() and status.isdigit()):
                raise ValueError("not HTTP")
            headers = {}
            for line in lines[1:]:
                name, _, value = line.partition(":")
                headers.setdefault(name.strip().lower(), []).append(value.strip())
            if "transfer-encoding" in headers:
                raise ValueError("a framing Rook does not read")  # Every surface sends Content-Length, or closes.
            sizes = headers.get("content-length", [])
            if len(sizes) > 1 or sizes and not (sizes[0].isascii() and sizes[0].isdigit()):
                raise ValueError("a bad Content-Length")
            if sizes:
                if int(sizes[0]) > limit:
                    raise ValueError("too large")
                payload = await reader.readexactly(int(sizes[0]))
            else:
                payload = await reader.read(limit + 1)
                while len(payload) <= limit and (more := await reader.read(limit + 1 - len(payload))):
                    payload += more
                if len(payload) > limit:
                    raise ValueError("too large")
            return int(status), payload
        finally:
            writer.close()


# The check: a stand-in surface on loopback, called the way Rook calls it.


class _FakeSurface:
    """A surface on 127.0.0.1 that answers as a thin client's would, and records what it was asked."""

    def __init__(self, token):
        self.token, self.asked, self.mode = token, [], {}
        self.server = None

    async def start(self):
        self.server = await asyncio.start_server(self.handle, "127.0.0.1", 0)
        return self.server.sockets[0].getsockname()[1]

    async def handle(self, reader, writer):
        try:
            top = (await reader.readuntil(b"\r\n\r\n")).decode()
            lines = top.split("\r\n")
            method, target, _ = lines[0].split(" ")
            headers = {k.strip().lower(): v.strip() for k, _, v in (line.partition(":") for line in lines[1:] if line)}
            body = await reader.readexactly(int(headers.get("content-length", "0")))
            path, _, query = target.partition("?")
            self.asked.append((method, path, parse_qs(query), headers, body))
            status, kind, payload = self.answer(path, headers, body)
            mode = self.mode.get(path)
            if mode == "slow":
                await asyncio.sleep(5)
            if mode == "garbage":
                writer.write(b"SSH-2.0-not-http\r\n\r\n")
            elif mode == "chunked":
                writer.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\n{}\r\n0\r\n\r\n")
            else:
                length = "" if mode == "no-length" else f"Content-Length: {len(payload)}\r\n"
                writer.write(f"HTTP/1.1 {status} X\r\nContent-Type: {kind}\r\n{length}Connection: close\r\n\r\n".encode()
                             + payload)
            await writer.drain()
        except Exception:
            pass
        finally:
            writer.close()

    def answer(self, path, headers, body):
        if headers.get("authorization") != f"Bearer {self.token}":
            return 401, "application/json", b'{"ok":false}'
        mode = self.mode.get(path)
        if path == "/window":
            if mode == "none":
                return 200, "application/json", b'{"app":null,"title":null,"width":0,"height":0}'
            if mode == "long":  # A long title, and a window wider than any screen: both pass as they are.
                return 200, "application/json", json.dumps({"app": "Notes", "title": "word " * 300,
                                                            "width": 40000, "height": 800}).encode()
            return 200, "application/json", json.dumps({"app": "Notes", "title": "Shopping\x07 list",
                                                        "width": 1280, "height": 800}).encode()
        if path == "/capture":
            if mode == "busy":
                return 503, "application/json", b'{"ok":false}'
            if mode == "big":
                return 200, "image/jpeg", JPEG_MAGIC + b"x" * MAX_JPEG_BYTES
            if mode == "png":
                return 200, "image/jpeg", b"\x89PNG\r\n\x1a\nnot a jpeg"
            return 200, "image/jpeg", JPEG_MAGIC + b"\xe0fake-jpeg"
        if path in ("/type", "/note"):
            if mode:
                return int(mode), "application/json", b'{"ok":false}'
            return 200, "application/json", b'{"ok":true}'
        return 404, "application/json", b'{"ok":false}'

    async def close(self):
        self.server.close()
        await self.server.wait_closed()


async def _run_check():
    loop = asyncio.get_running_loop()
    token = "t" * 40
    fake = _FakeSurface(token)
    port = await fake.start()
    try:
        surface = Surface("dev-1", "Tablet", ["window", "capture", "type", "note", "teleport"], "127.0.0.1", port, token)
        assert surface.abilities == frozenset(ABILITIES) and surface.base == f"http://127.0.0.1:{port}"
        assert token not in repr(surface) and "Tablet" in repr(surface), repr(surface)

        # The focused window, its text on one plain line, with the token as a bearer token and the address as Host.
        assert await surface.window() == {"app": "Notes", "title": "Shopping list", "width": 1280, "height": 800}
        method, path, _, headers, _ = fake.asked[-1]
        assert (method, path, headers["host"]) == ("GET", "/window", f"127.0.0.1:{port}"), fake.asked[-1]
        fake.mode["/window"] = "none"
        assert await surface.window() is None  # No window has focus there.
        fake.mode["/window"] = "long"
        assert await surface.window() == {"app": "Notes", "title": " ".join(["word"] * 300), "width": 40000,
                                          "height": 800}
        fake.mode.clear()

        # A capture: the region and scale in the query, JPEG by its first bytes, nothing on 503 or a wrong type.
        assert await surface.capture(0, 0, 1280, 800, scale=0.5) == JPEG_MAGIC + b"\xe0fake-jpeg"
        assert fake.asked[-1][2] == {"x": ["0"], "y": ["0"], "w": ["1280"], "h": ["800"], "scale": ["0.5"],
                                     "kind": ["jpeg"]}, fake.asked[-1][2]
        for mode in ("busy", "big", "png", "chunked", "garbage"):
            fake.mode["/capture"] = mode
            assert await surface.capture(0, 0, 10, 10) is None, mode
        fake.mode["/capture"] = "no-length"  # A body that ends when the surface closes is read to its end.
        assert await surface.capture(0, 0, 10, 10) == JPEG_MAGIC + b"\xe0fake-jpeg"
        # PNG on request: kind=png in the query, PNG by its first bytes. A JPEG answer to it, or an unknown kind, is None.
        fake.mode["/capture"] = "png"
        assert await surface.capture(0, 0, 10, 10, kind="png") == b"\x89PNG\r\n\x1a\nnot a jpeg"
        assert fake.asked[-1][2]["kind"] == ["png"], fake.asked[-1][2]
        fake.mode.clear()
        assert await surface.capture(0, 0, 10, 10, kind="png") is None
        calls = len(fake.asked)
        assert await surface.capture(0, 0, 10, 10, kind="gif") is None and len(fake.asked) == calls
        asked = len(fake.asked)
        for bad in ((-1, 0, 10, 10, 1.0), (0, 0, 0, 10, 1.0), (0, 0, 10, 10, 0), (0, 0, 10, 10, 1.5),
                    (0, 0, True, 10, 1.0), (0, 0, 10.5, 10, 1.0), (0, 0, 10, 10, True)):
            assert await surface.capture(*bad[:4], scale=bad[4]) is None, bad
        assert len(fake.asked) == asked, "a bad region reached the surface"

        # Typing and notes: the approved text, and the surface's status as it answered.
        assert await surface.type("hi there") == (True, 200)
        assert json.loads(fake.asked[-1][4]) == {"text": "hi there", "approved": True}
        assert fake.asked[-1][3]["content-type"] == "application/json"
        fake.mode["/type"] = "409"
        assert await surface.type("again") == (False, 409)
        assert await surface.note("Hello") == (True, 200) and json.loads(fake.asked[-1][4]) == {"text": "Hello"}
        fake.mode["/note"] = "404"
        assert await surface.note("Hello") == (False, 404)
        fake.mode.clear()

        # A wrong token is refused, and reads as no window and no picture.
        wrong = Surface("dev-1", "Tablet", ABILITIES, "127.0.0.1", port, "w" * 32)
        assert await wrong.window() is None and await wrong.capture(0, 0, 10, 10) is None
        assert await wrong.type("hi") == (False, 401)

        # A surface without an ability is never called for it.
        asked = len(fake.asked)
        bare = Surface("dev-2", "Phone", ["note"], "127.0.0.1", port, token)
        assert await bare.window() is None and await bare.capture(0, 0, 10, 10) is None
        assert await bare.type("hi") == (False, None) and len(fake.asked) == asked

        # A slow surface costs at most its time limit.
        fake.mode["/window"] = "slow"
        began = loop.time()
        assert await surface.window() is None
        assert WINDOW_SECONDS <= loop.time() - began < WINDOW_SECONDS + 0.5, loop.time() - began
        fake.mode.clear()

        # A surface that is gone answers at once.
        await fake.close()
        began = loop.time()
        assert await surface.window() is None and await surface.note("x") == (False, None)
        assert loop.time() - began < 0.5, loop.time() - began
    finally:
        if fake.server.is_serving():
            await fake.close()

    # Only an address and a sane port and token make a surface: never a host name.
    for bad in (("tablet.local", 1, token), ("127.0.0.1", 0, token), ("127.0.0.1", True, token),
                ("127.0.0.1", 47330, "short"), ("127.0.0.1", 47330, "x" * 31 + " ")):
        try:
            Surface("dev-1", "Tablet", ABILITIES, *bad)
        except ValueError:
            continue
        raise AssertionError(f"a surface was made from {bad[:2]}")
    assert Surface("d", "n", (), "::1", 47330, token).base == "http://[::1]:47330"
    return "Surface: calls, time limits, refusals and checks of what comes back all passed."


def main():
    parser = argparse.ArgumentParser(description="Run the hermetic check for a thin client's surface.")
    parser.add_argument("--check", action="store_true", help="Run the hermetic surface check.")
    parser.parse_args()
    import desk
    desk.refuse_real_state()
    print(asyncio.run(_run_check()))


if __name__ == "__main__":
    main()
