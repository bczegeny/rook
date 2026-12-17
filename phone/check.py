"""The phone app's check: the app in phone/, against phone/standin.py, in a headless Chromium on a scratch profile.

    scripts/capped python phone/check.py                 the check, one pass line
    scripts/capped python phone/check.py --shots DIR     screenshots of each screen at 390 x 844 and 360 x 740

Standard library only. It drives the browser over the DevTools protocol with a small WebSocket client of its own.
The browser is headless, muted, and has its own profile in a temporary folder that the check deletes.
"""

import argparse
import base64
import json
import math
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import standin  # noqa: E402

IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 26_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
ANDROID = "Mozilla/5.0 (Linux; Android 16; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/155.0 Mobile Safari/537.36"
SIZES = [(390, 844, IPHONE, (47, 34)), (360, 740, ANDROID, (32, 16))]


class DevTools:
    """One DevTools session over a WebSocket: send a command, read until its answer, ignore events."""

    def __init__(self, url):
        parts = urlsplit(url)
        self.sock = socket.create_connection((parts.hostname, parts.port), timeout=30)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET {parts.path} HTTP/1.1\r\nHost: {parts.netloc}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        self.buf = b""
        while b"\r\n\r\n" not in self.buf:
            self.buf += self.sock.recv(4096)
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        assert b" 101 " in head.split(b"\r\n")[0], head
        self.last = 0

    def _read(self, n):
        chunks, have = [self.buf], len(self.buf)
        while have < n:
            chunk = self.sock.recv(1 << 20)
            if not chunk:
                raise ConnectionError("The browser closed the DevTools connection.")
            chunks.append(chunk)
            have += len(chunk)
        data = b"".join(chunks)
        self.buf = data[n:]
        return data[:n]

    def _message(self):
        message = b""
        while True:
            b0, b1 = self._read(2)
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            payload = self._read(n)
            if b0 & 0x0F == 8:
                raise ConnectionError("The browser closed the DevTools connection.")
            if b0 & 0x0F in (9, 10):
                continue
            message += payload
            if b0 & 0x80:
                return json.loads(message)

    def call(self, method, **params):
        self.last += 1
        data = json.dumps({"id": self.last, "method": method, "params": params}).encode()
        n = len(data)
        head = bytes([0x81]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n)
                                if n < 65536 else bytes([0x80 | 127]) + struct.pack(">Q", n))
        mask = os.urandom(4)
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))
        while True:
            reply = self._message()
            if reply.get("id") == self.last:
                if "error" in reply:
                    raise RuntimeError(f"{method}: {reply['error'].get('message')}")
                return reply.get("result", {})


class BrowserUnavailable(RuntimeError):
    """Raised when no supported Chromium binary is installed on PATH."""


def find_browser():
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
        if found := shutil.which(name):
            return found
    # Playwright installs Chrome for Testing outside PATH on Linux.
    for chrome in sorted((Path.home() / ".cache/ms-playwright").glob("chromium-*/chrome-linux64/chrome"), reverse=True):
        if os.access(chrome, os.X_OK):
            return str(chrome)
    return None


class Phone:
    """A headless Chromium with one page, sized as a phone."""

    def __init__(self, scratch, width, height, agent, insets, quiet=True):
        browser_bin = find_browser()
        if not browser_bin:
            raise BrowserUnavailable("No Chromium browser is installed on PATH.")
        self._short_dir = None
        profile = Path(scratch) / f"profile-{width}"
        # Chromium puts SingletonSocket under TMPDIR / profile; paths over ~95 bytes abort on Linux sun_path limits.
        if len(str(profile)) > 60:
            self._short_dir = Path(tempfile.mkdtemp(prefix="rkc-", dir="/tmp"))
            profile = self._short_dir / f"p{width}"
        profile.mkdir(parents=True, exist_ok=True)
        env = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY", "DISPLAY")}
        if len(env.get("TMPDIR", "")) > 40:
            env["TMPDIR"] = "/tmp"
        # Never the caller's runtime folder or session bus, where the running Rook watches media players.
        env["XDG_RUNTIME_DIR"] = str(self._short_dir or profile)
        env.pop("DBUS_SESSION_BUS_ADDRESS", None)
        self.proc = None
        try:
            self.proc = subprocess.Popen(
                [browser_bin, "--headless=new", f"--user-data-dir={profile}", "--remote-debugging-port=0",
                 "--no-first-run", "--no-default-browser-check", "--mute-audio", "--disable-gpu", "--hide-scrollbars",
                 "--disable-extensions", "--disable-sync", "--disable-background-networking", "--disable-component-update",
                 "--password-store=basic", "--use-mock-keychain",
                 # A fake microphone that grants itself, and sound that plays without a gesture, into a muted browser.
                 "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
                 "--autoplay-policy=no-user-gesture-required", "about:blank"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
            port_file = profile / "DevToolsActivePort"
            deadline = time.time() + 20
            while not (port_file.exists() and len(port_file.read_text().split()) == 2):
                if time.time() > deadline or self.proc.poll() is not None:
                    raise RuntimeError("Headless Chromium did not start.")
                time.sleep(0.05)
            port, path = port_file.read_text().split()
            browser = DevTools(f"ws://127.0.0.1:{port}{path}")
            target = browser.call("Target.createTarget", url="about:blank")["targetId"]
            self.page = DevTools(f"ws://127.0.0.1:{port}/devtools/page/{target}")
            self.page.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=3,
                           mobile=True)
            self.page.call("Emulation.setUserAgentOverride", userAgent=agent)
            try:
                top, bottom = insets
                self.page.call("Emulation.setSafeAreaInsetsOverride", insets={"top": top, "bottom": bottom})
            except RuntimeError:
                pass  # An older Chromium has no safe-area emulation; the screens then show no notch room.
            # The presence's quiet switch (see phone/presence.js): checks test the page, not the dust's pixels, which
            # headless Chromium can only render in software, at several cores' cost. The screenshots keep the real look.
            self.quiet = None
            if quiet:
                self.page.call("Page.enable")  # Scripts for new documents need the Page domain on.
                self.quiet = self.page.call("Page.addScriptToEvaluateOnNewDocument",
                                            source="window.rookCheckPresence = 'quiet';")["identifier"]
        except Exception:
            self.close()
            raise

    def unquiet(self):
        """From the next page load on, the presence draws as on a phone: the real WebGL look."""
        if self.quiet is not None:
            self.page.call("Page.removeScriptToEvaluateOnNewDocument", identifier=self.quiet)
            self.quiet = None

    def go(self, url):
        self.page.call("Page.navigate", url=url)
        self.wait("document.readyState === 'complete' && typeof app === 'object'")

    def js(self, expression):
        result = self.page.call("Runtime.evaluate", expression=expression, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in result:
            raise AssertionError(f"{expression}: {result['exceptionDetails']}")
        return result["result"].get("value")

    def wait(self, expression, timeout=8.0, why=None):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if self.js(expression):
                    return
            except (AssertionError, RuntimeError):
                pass
            time.sleep(0.05)
        raise AssertionError(why or f"Timed out waiting for: {expression}")

    def type_and_send(self, text):
        self.js(f"""(() => {{ const t = document.getElementById('ask-text'); t.value = {json.dumps(text)};
                   t.dispatchEvent(new Event('input')); document.getElementById('ask-form').requestSubmit(); }})()""")

    def files(self, selector, paths):
        """Pick files in a file input, as the phone's own picker would: the input's change event follows."""
        found = self.page.call("Runtime.evaluate", expression=f"document.querySelector({json.dumps(selector)})")
        self.page.call("DOM.setFileInputFiles", files=[str(p) for p in paths], objectId=found["result"]["objectId"])

    def post(self, path, body, headers):
        """A POST from the page itself, with the page's cookie and Origin: [status, the JSON answer or null]."""
        return self.js(f"(async () => {{ const r = await fetch({json.dumps(path)}, {{method: 'POST', "
                       f"headers: {json.dumps(headers)}, body: {body}}}); "
                       "return [r.status, await r.json().catch(() => null)]; })()")

    def pair(self, code):
        self.js(f"""(() => {{ document.getElementById('pair-code').value = {json.dumps(code)};
                   document.getElementById('pair-form').requestSubmit(); }})()""")

    def shot(self, path):
        self.js("document.activeElement?.blur()")
        self.js("new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))")
        data = self.page.call("Page.captureScreenshot", format="png")["data"]
        Path(path).write_bytes(base64.b64decode(data))

    def close(self):
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self._short_dir is not None:
            shutil.rmtree(self._short_dir, ignore_errors=True)
            self._short_dir = None


def text_of(selector):
    return f"(document.querySelector({json.dumps(selector)})?.textContent ?? '')"


def _serve_real(scratch, local_token=None):
    """Start desktop/server.py with a fake session that matches phone/standin.py."""
    import asyncio
    import threading
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "desktop"))
    import server as server_mod  # noqa: E402

    class ConformanceSession:
        def __init__(self):
            now = time.time()
            self.lock = threading.Condition()
            self.events = []
            self.seq = 100
            self.subscribers = []
            self.requests = {r["turn"]: r for r in standin.fixture_requests("full", now)}
            self.card = None
            self.state = "resting"
            self.commands = {}
            self.turns = 102
            self.answer_delay = 1.2
            self.refuse_streams = False
            self.drop_next_reply = False
            self.retry_gates = {}
            self.stream_starts = []
            self.command_ids = []
            self.card_answers = []

        def emit(self, kind, data, seq=None, live=False):
            with self.lock:
                if live:
                    ev = server_mod.Event(kind=kind, data=data, seq=None)
                elif seq is None:
                    self.seq += 1
                    seq = self.seq
                    ev = server_mod.Event(kind=kind, data=data, seq=seq)
                    self.events.append(ev)
                else:
                    ev = server_mod.Event(kind=kind, data=data, seq=seq)
                subs = list(self.subscribers)
            for cb in subs:
                cb(ev)
            return seq

        def snapshot(self, device_id):
            with self.lock:
                reqs = sorted(self.requests.values(), key=lambda r: r["at"])[-20:]
                return {"cursor": self.seq, "state": self.state, "requests": reqs, "card": self.card, "notices": [],
                        "work": standin.WORK, "mailbox": {"open": 0, "items": []}, "dark": False, "focus": None,
                        "restart": None}

        def high_water(self):
            with self.lock:
                if self.refuse_streams:
                    raise RuntimeError("Streams are refused for check.")
                return self.seq

        def events_after(self, cursor, upto):
            with self.lock:
                if self.refuse_streams:
                    raise RuntimeError("Streams are refused for check.")
                self.stream_starts.append(cursor)
                return [e for e in self.events if e.seq is not None and cursor < e.seq <= upto]

        def subscribe(self, callback):
            with self.lock:
                self.subscribers.append(callback)

        def unsubscribe(self, callback):
            with self.lock:
                if callback in self.subscribers:
                    self.subscribers.remove(callback)

        def work(self):
            return standin.WORK

        def mailbox(self):
            return {"open": 0, "items": []}

        def set_state(self, state):
            self.state = state
            self.emit("state", {"state": state, "live": True}, live=True)

        def ask(self, device_id, text, gate=None):
            with self.lock:
                self.turns += 1
                turn = f"t-{self.turns}"
                self.requests[turn] = {"turn": turn, "source": "typed", "client": device_id, "text": text,
                                       "state": "accepted", "answer": None, "at": time.time()}
            self.emit("request", {"turn": turn, "state": "accepted", "text": text})
            threading.Thread(target=self.play, args=(turn, text, gate), daemon=True).start()
            return turn

        def play(self, turn, text, gate):
            time.sleep(0.3)
            self.requests[turn]["state"] = "working"
            self.emit("request", {"turn": turn, "state": "working"})
            self.set_state("thinking")
            if gate is not None:
                gate.wait(timeout=6.0)
            time.sleep(self.answer_delay)
            answer = f"Done. You asked: {text}"
            self.requests[turn].update(state="answered", answer=answer)
            self.emit("request", {"turn": turn, "state": "answered", "answer": answer})
            self.set_state("resting")

        def resolve_card(self, card_id):
            with self.lock:
                if not self.card or self.card["id"] != card_id:
                    return False
                self.card = None
                self.lock.notify_all()
            self.emit("card", {"id": card_id, "state": "resolved"})
            return True

        def command(self, device_id, data):
            if data.get("kind") == "card":
                self.card_answers.append(data)
                ok = self.resolve_card(data.get("card"))
                return {"ok": True} if ok else {"ok": False, "error": "stale"}
            if data.get("kind") != "ask" or not str(data.get("text", "")).strip():
                raise server_mod.CommandError(400, "That command is not one Rook knows.")
            self.command_ids.append(data["id"])
            key = (device_id, data["id"])
            fingerprint = json.dumps([data["text"], data.get("mode", "queue")])
            with self.lock:
                stored = self.commands.get(key)
            if stored:
                if stored[0] != fingerprint:
                    raise server_mod.CommandError(409, "That command id was already used for another request.")
                gate = self.retry_gates.pop(stored[1]["turn"], None)
                if gate is not None:
                    gate.set()
                return dict(stored[1], status="duplicate")
            drop = self.drop_next_reply
            self.drop_next_reply = False
            gate = threading.Event() if drop else None
            turn = self.ask(device_id, data["text"], gate=gate)
            result = {"ok": True, "turn": turn, "status": "accepted"}
            with self.lock:
                self.commands[key] = (fingerprint, result)
                if gate is not None:
                    self.retry_gates[turn] = gate
            if drop:
                raise RuntimeError("Dropped reply for retry check.")
            return result

    session = ConformanceSession()
    store = server_mod.DeviceStore(Path(scratch) / "devices.db").open()
    store.create_code(code=standin.CODE)
    srv = server_mod.Server(session, store, port=0, static_dir=Path(__file__).resolve().parent, secure_cookies=False,
                            pair_on_loopback=True, local_token=local_token)
    loop = asyncio.new_event_loop()
    ready = threading.Event()

    def runner():
        asyncio.set_event_loop(loop)
        loop.run_until_complete(srv.start())
        ready.set()
        loop.run_forever()
        loop.run_until_complete(srv.close())
        loop.close()

    thread = threading.Thread(target=runner, daemon=True)
    thread.start()
    ready.wait(timeout=5.0)
    base = f"http://127.0.0.1:{srv.port}/"

    def hook(body):
        do = body.get("do")
        if do == "register_media":
            return srv.register_media(body["path"])
        if do == "set":
            for key in ("answer_delay", "refuse_streams", "drop_next_reply"):
                if key in body:
                    setattr(session, key, body[key])
        elif do == "emit":
            return {"seq": session.emit(body["kind"], body["data"], body.get("seq"), body.get("live", False))}
        elif do == "open_card":
            session.card = dict(body["card"])
            return {"seq": session.emit("card", dict(session.card, state="opened"))}
        elif do == "forget_card":
            session.card = None
        elif do == "clear":
            session.requests.clear()
        elif do == "close_card":
            session.resolve_card(body["id"])
        elif do == "cut_streams":
            done = threading.Event()
            loop.call_soon_threadsafe(lambda: (srv.close_streams(), done.set()))
            done.wait(timeout=5.0)
        elif do == "record":
            return {"stream_starts": list(session.stream_starts), "command_ids": list(session.command_ids),
                    "card_answers": list(session.card_answers), "turns": sorted(session.requests)}
        return {}

    def shutdown():
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=5.0)

    return base, hook, shutdown


def check(scratch, use_server=False):
    if use_server:
        base, hook, shutdown = _serve_real(scratch)
    else:
        server, fake = standin.serve("full")
        base = f"http://127.0.0.1:{server.server_address[1]}/"
        hook = lambda body: post(base + "__test", body)
        shutdown = server.shutdown
    phone = Phone(scratch, *SIZES[0])
    try:
        # Pairing: an unpaired phone sees the pairing screen; a wrong code gets one sentence; the right code pairs.
        phone.go(base + "#code=418207")
        phone.wait("!document.getElementById('pair').hidden", why="An unpaired phone did not see the pairing screen.")
        assert phone.js("document.getElementById('pair-name').value") == "iPhone"
        assert phone.js("[document.getElementById('pair-code').value, location.hash, document.activeElement.id]") == [
            "418207", "", "pair-name"], "A pairing link did not fill in the code, focus the name, and drop the hash."
        phone.pair("000000")
        phone.wait("!document.getElementById('pair-error').hidden")
        assert "wrong or has expired" in phone.js(text_of("#pair-error"))
        phone.pair("418 207")
        phone.wait("!document.getElementById('shell').hidden", why="The right code did not pair the phone.")

        # The snapshot: both exchanges, newest first under the presence, the long answer with its list and code.
        phone.wait("document.querySelectorAll('.turn').length === 2")
        asks = phone.js("[...document.querySelectorAll('.ask')].map((e) => e.textContent)")
        assert asks == ["How did the phone build go?", "What time is my call with Dana?"], asks
        assert phone.js("document.querySelectorAll('.answer ul li').length") == 3
        assert phone.js("document.querySelectorAll('.answer code').length") >= 3
        phone.wait("app.connected")
        assert phone.js("document.getElementById('talk').scrollTop") == 0, "The newest exchange is not in view."

        # Sending: pending at once, then the answer replaces it.
        hook({"do": "set", "answer_delay": 0.8})
        phone.type_and_send("Is the build green?")
        assert phone.js("document.querySelector('article.turn:first-of-type .pending') !== null"), "A sent request is not pending."
        phone.wait(f"{text_of('article.turn:first-of-type .answer:not(.draft)')}.includes('You asked: Is the build green?')")
        assert phone.js("document.querySelector('article.turn:first-of-type .pending')") is None

        # A retry after a lost reply reuses the command id, and the request runs once.
        hook({"do": "set", "drop_next_reply": True})
        turns_before = len(hook({"do": "record"})["turns"])
        phone.type_and_send("Retry me once.")
        phone.wait(f"{text_of('article.turn:first-of-type .answer:not(.draft)')}.includes('Retry me once.')", timeout=10)
        record = hook({"do": "record"})
        assert record["command_ids"][-1] == record["command_ids"][-2], record["command_ids"][-3:]
        assert len(record["turns"]) == turns_before + 1, "The retried request ran twice."
        assert phone.js("document.querySelectorAll('.turn').length") == 4, "The retried request shows twice."

        # An event that arrives twice applies once.
        seq = hook({"do": "emit", "kind": "request", "data": {"turn": "t-101", "state": "closed", "answer": "FIRST"}})["seq"]
        phone.wait(f"{text_of(turn_of('t-101', '.answer'))} === 'FIRST'")
        hook({"do": "emit", "kind": "request", "seq": seq, "data": {"turn": "t-101", "state": "closed", "answer": "SECOND"}})
        time.sleep(0.5)
        assert phone.js(text_of(turn_of("t-101", ".answer"))) == "FIRST", "An event applied twice."

        # A live event right after a stored one applies: it has no id, and a browser repeats the last id on it.
        for state in ("thinking", "speaking"):
            hook({"do": "emit", "kind": "state", "live": True, "data": {"state": state, "live": True}})
            phone.wait(f"app.rook === '{state}'", why=f"The live state {state} did not apply.")
        assert phone.js("app.lastId") == seq, "A live event moved the cursor."

        # Answers are text: markup in an answer shows as its own characters and never runs.
        hostile = '<script>window.pwned = 1</script> and <img src=x onerror="window.pwned = 2">'
        hook({"do": "emit", "kind": "request", "data": {"turn": "t-900", "state": "answered", "text": "Show markup.",
                                                        "answer": hostile, "at": time.time()}})
        phone.wait(f"{text_of('article.turn:first-of-type .answer:not(.draft)')}.includes('<script>')")
        assert phone.js(text_of("article.turn:first-of-type .answer")) == hostile
        assert phone.js("document.querySelector('#talk img, #talk script') === null && window.pwned === undefined")

        # A waiting card: shown with its words, answered with its id; a stale answer removes it with one line.
        card = {"id": "card-a", "turn": "t-900", "tool": "Bash", "question": "rm -r build/", "options": []}
        hook({"do": "open_card", "card": card})
        phone.wait("!document.getElementById('card').hidden")
        assert "Bash" in phone.js(text_of("#card-title")) and "rm -r build/" in phone.js(text_of(".card-question"))
        phone.js("document.querySelector('#card .button-primary').click()")
        phone.wait("document.getElementById('card').hidden")
        answer = hook({"do": "record"})["card_answers"][-1]
        assert (answer["card"], answer["allow"], answer["kind"]) == ("card-a", True, "card"), answer
        hook({"do": "open_card", "card": dict(card, id="card-b")})
        phone.wait("!document.getElementById('card').hidden")
        # The same id with other words redraws: the card never keeps old words under a new ask.
        hook({"do": "open_card", "card": dict(card, id="card-b", question="rm -rf ~", count=2, live=True)})
        phone.wait(f"{text_of('.card-question')}.includes('rm -rf ~')")
        assert "1 of 2" in phone.js(text_of("#card"))
        hook({"do": "forget_card"})
        phone.js("[...document.querySelectorAll('#card .button')].find((b) => b.textContent === 'Decline').click()")
        phone.wait("document.getElementById('card').hidden && !document.getElementById('card-note').hidden")
        assert "already closed" in phone.js(text_of("#card-note"))
        assert hook({"do": "record"})["card_answers"][-1]["card"] == "card-b"

        # A question with options waits for the desk: the phone shows it with one line and no buttons.
        hook({"do": "open_card", "card": {"id": "card-q", "turn": "t-900", "tool": None, "question": "Ship tonight?",
                                           "options": ["Yes", "No"], "desk": True}})
        phone.wait("!document.getElementById('card').hidden")
        assert "at your desk" in phone.js(text_of("#card")) and phone.js("document.querySelector('#card button')") is None
        hook({"do": "close_card", "id": "card-q"})
        phone.wait("document.getElementById('card').hidden")

        # The work list: waiting first, then finished, then running, each line led by its project.
        phone.js("document.getElementById('work-open').click()")
        phone.wait("document.querySelectorAll('.work-item').length === 4")
        heads = phone.js("[...document.querySelectorAll('.work-heading')].map((e) => e.textContent)")
        assert heads == ["Waiting on you", "Finished", "Running"], heads
        assert phone.js(text_of(".work-item .work-project")) == "rook"
        phone.js("document.getElementById('work-close').click()")
        phone.wait("document.getElementById('work').hidden")

        # A reconnect resumes from the last id, and an event sent while the stream was down arrives.
        last = phone.js("app.lastId")
        starts = len(hook({"do": "record"})["stream_starts"])
        hook({"do": "cut_streams"})
        hook({"do": "emit", "kind": "request", "data": {"turn": "t-101", "state": "closed", "answer": "RESUMED"}})
        phone.wait(f"{text_of(turn_of('t-101', '.answer'))} === 'RESUMED'", timeout=10)
        resumed = hook({"do": "record"})["stream_starts"][starts:]
        assert resumed and resumed[0] == last, (resumed, last)

        # Down and refused: one honest line; typing still works, and the request sends once when Rook is back.
        hook({"do": "set", "refuse_streams": True})
        hook({"do": "cut_streams"})
        phone.wait("!document.getElementById('presence-note').hidden", timeout=10)
        assert phone.js("document.getElementById('shell').dataset.mood") == "away"
        assert "Rook is back" in phone.js(text_of("#presence-note"))
        phone.type_and_send("Send me when you can.")
        phone.wait(f"{text_of('article.turn:first-of-type .pending')} === 'Waits to send'")
        hook({"do": "set", "refuse_streams": False})
        phone.wait(f"{text_of('article.turn:first-of-type .answer:not(.draft)')}.includes('Send me when you can.')", timeout=20)
        ids = hook({"do": "record"})["command_ids"]
        assert phone.js("document.getElementById('presence-note').hidden")
        assert len(ids) == len(set(ids)) + 1, "A request queued while away was sent more than once."

        # A request in flight when the app is reopened shows as in flight, from the snapshot.
        hook({"do": "set", "answer_delay": 60})
        phone.type_and_send("Take your time.")
        phone.wait("app.exchanges.some((x) => x.text === 'Take your time.' && x.turn)")
        phone.go(base)
        phone.wait(f"{text_of('article.turn:first-of-type .ask')} === 'Take your time.' && "
                   "document.querySelector('article.turn:first-of-type .pending') !== null")

        # A request left in the outbox past its window is not sent again: it shows one line, and the owner decides.
        hook({"do": "set", "answer_delay": 0.2})
        outbox(phone, base, "[{id: 'too-old-1', text: 'From yesterday.', at: Date.now() / 1000 - 21 * 3600}]")
        phone.go(base)
        phone.wait("[...document.querySelectorAll('.turn-error')].some((e) => e.textContent === "
                   "'Not sent: too old. Send it again.')")
        time.sleep(0.5)
        assert "too-old-1" not in hook({"do": "record"})["command_ids"]
        assert phone.js("JSON.parse(localStorage.getItem('rook.outbox')).length") == 0

        if not use_server:  # Versions 2 to 4 live in the stand-in until desktop/server.py has them.
            check_live(phone, base, hook)
            check_images(phone, base, hook, scratch)
            check_voice(phone, base, hook)
        check_collapse(phone, base, hook, voice=not use_server)

        # The real look still starts: WebGL draws a few frames, then the check moves on.
        phone.unquiet()
        phone.go(base)
        phone.wait("app.connected && RookPresence.stats.gl && RookPresence.stats.frames > 3",
                   why="The WebGL presence did not start and draw.")
        phone.js("Object.defineProperty(document, 'hidden', { value: true, configurable: true }); "
                 "document.dispatchEvent(new Event('visibilitychange'))")
        frames = phone.js("RookPresence.stats.frames")
        time.sleep(0.5)
        assert phone.js("RookPresence.stats.frames") == frames and not phone.js("RookPresence.stats.running"), \
            "The WebGL presence drew on a hidden page."
        phone.js("delete document.hidden; document.dispatchEvent(new Event('visibilitychange'))")

        # No sideways scroll at 360 px.
        phone.page.call("Emulation.setDeviceMetricsOverride", width=360, height=740, deviceScaleFactor=3, mobile=True)
        assert phone.js("document.documentElement.scrollWidth <= 360"), "The page scrolls sideways at 360 px."
        check_presence(phone, scratch)
    finally:
        phone.close()
        shutdown()
    print("Phone app against desktop/server.py: all checks passed." if use_server else "Phone app: all checks passed.")


def check_presence(phone, scratch):
    """The desktop page reads through the loopback token. Only its native bridge takes decisions."""
    token = "test-local-presence"
    base, hook, shutdown = _serve_real(Path(scratch) / "presence", token)
    try:
        phone.page.call("Emulation.setDeviceMetricsOverride", width=740, height=680, deviceScaleFactor=1, mobile=False)
        phone.page.call("Network.enable")
        phone.page.call("Network.setExtraHTTPHeaders", headers={"X-Rook-Presence-Token": token})
        phone.page.call("Page.addScriptToEvaluateOnNewDocument", source="""
          window.events = []; window.commands = []; window.errors = [];
          addEventListener("error", e => errors.push(e.message));
          addEventListener("securitypolicyviolation", e => errors.push(e.violatedDirective));
          window.webkit = {messageHandlers: {
            rookPanel: {postMessage: m => events.push(m)},
            rookMetalEngine: {postMessage: async m => { commands.push(m); return true; }}
          }};
        """)
        phone.page.call("Page.navigate", url=base + "presence")
        phone.wait("window.rookPresenceHost?.info().connected && rookPresenceHost.info().metalV2")
        phone.js("""
          window.el = id => document.getElementById(id);
          window.overlay = overlay => rookPresenceHost.apply("overlay", {overlay});
          window.panel = () => events.findLast(e => e.action === "panel_state");
          window.hit = id => {
            const {left, top, width, height} = el(id).getBoundingClientRect();
            return panel().hits.some(box => box.every((v, i) => v === Math.round([left, top, width, height][i])));
          };
          window.clickLoop = (type, shiftKey) => el("swarm-hit").dispatchEvent(new MouseEvent(type, {shiftKey}));
          overlay({state:"permission", card:"A.001", tool:"Bash", who:"Claude", details:"echo <b>hello</b>", count:2});
        """)
        assert phone.js("hit('permission') && !panel().keys && !el('permission').hidden")
        assert phone.js(text_of("#permission-title")) == "Claude · Bash"
        assert phone.js(text_of("#permission-body")) == "echo <b>hello</b>"
        assert phone.js(text_of("#permission-count")) == "Card 1 of 2"
        phone.js("overlay({count:1}); el('permission').querySelector('.allow').click()")
        assert phone.js("el('permission-count').hidden")
        phone.js("""
          overlay({state:"permission", card:"stale", details:"Wait"});
          window.oldAllow = el("permission").querySelector(".allow");
          overlay({state:"permission", card:"B", tool:"AskUserQuestion", details:JSON.stringify({
            questions:[{question:"Which?", options:[{label:"Blue"}]}]})});
          oldAllow.click();
        """)
        assert phone.js("panel().keys && el('permission').querySelector('.allow').disabled")
        phone.js("el('permission').querySelector('input').focus(); rookPresenceHost.toggleQuickType()")
        assert phone.js("""!panel().quick && hit('permission') && el('permission').offsetHeight > 0 &&
            document.activeElement === el('permission').querySelector('input')""")
        phone.js("""
          el("permission-body").querySelector("button").click();
          overlay({count:3});
          el("permission").querySelector(".allow").click();
          overlay({state:"permission", card:"C", questions:[{question:"Why?"}]});
          el("permission").querySelector("footer button").click();
          overlay({state:"listening"});
        """)
        assert phone.js("events.filter(e => e.action === 'permission')") == [
            {"action": "permission", "allow": True, "card": "A.001", "answers": {}},
            {"action": "permission", "allow": True, "card": "B", "answers": {"Which?": "Blue"}},
            {"action": "permission", "allow": False, "card": "C", "answers": {}}]
        assert phone.js("el('permission').hidden && !panel().keys && panel().hits.length === 1")
        phone.js("overlay({state:'permission', card:'D', details:'Long request. '.repeat(500)})")
        assert phone.js("hit('permission') && el('permission-body').scrollHeight > el('permission-body').clientHeight")
        phone.js("overlay({state:'thinking'})")
        assert phone.js("el('permission').hidden && panel().hits.length === 1")

        phone.js("overlay({state:'ready', guide:{text:'x'.repeat(80), code:'123456789012345', seconds:600}})")
        assert phone.js("[el('guide-text').textContent.length, el('guide-code').textContent, el('guide').hidden]") == [
            75, "123456789012", False]
        phone.js("overlay({dark:true})")
        assert phone.js("el('guide').hidden")
        phone.js("overlay({dark:false, state:'hidden'})")
        assert phone.js("el('guide').hidden")
        phone.js("overlay({state:'ready', guide:{text:'Hold Right Alt', until:'listening'}})")
        assert phone.js("!el('guide').hidden && el('guide').offsetTop < 200")
        phone.js("overlay({state:'listening'})")
        assert phone.js(text_of("#guide-text")) == "Let go, or tap again, when you're done"
        assert phone.js("el('guide').offsetTop > 220")
        phone.js("overlay({state:'thinking'})")
        assert phone.js("el('guide').hidden")
        phone.js("overlay({guide:{code:'482 913', seconds:0.15}})")
        assert phone.js("!el('guide').hidden")
        phone.wait("el('guide').hidden")
        phone.js("overlay({guide:{text:'Hold'}}); overlay({guide:null})")
        assert phone.js("el('guide').hidden")

        phone.js("""
          overlay({state:"ready", answers:["First","Last"], debug_replay:true, light_dust:"umber"});
          clickLoop("contextmenu", false); clickLoop("contextmenu", true);
          overlay({replay_armed:true}); clickLoop("click", true); clickLoop("click", false);
        """)
        assert phone.js("!rookPresenceHost.info().panelOpen && el('swarm-hit').classList.contains('replay')")
        assert phone.js("el('dust').dataset.lightDust") == "umber"
        phone.page.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-color-scheme", "value": "light"}])
        # Light mode is disabled across the board: Rook stays in dark mode even when the OS prefers light.
        assert phone.js("getComputedStyle(el('dust')).filter") == "none"
        phone.page.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-color-scheme", "value": "dark"}])
        assert phone.js("getComputedStyle(el('dust')).filter") == "none"
        phone.js("""
          overlay({toggle_answer:true}); el("answer-prev").click(); overlay({toggle_answer:true});
          overlay({debug_replay:false}); clickLoop("click", false); el("answer-close").click();
          overlay({state:"speaking"}); clickLoop("contextmenu", true);
        """)
        phone.page.call("Input.dispatchMouseEvent", type="mouseMoved", x=370, y=110)
        phone.wait("!el('stop').hidden && hit('stop')")
        assert phone.js("""(() => {
            const s = el('stop').getBoundingClientRect(), h = el('swarm-hit').getBoundingClientRect();
            return Math.abs((s.left + s.right) / 2 - (h.left + h.right) / 2) < 2 &&
                s.top >= h.bottom - 30 && s.top <= h.bottom + 8;
        })()""")
        stop_x, stop_y = phone.js("""(() => {
            const s = el('stop').getBoundingClientRect();
            return [Math.round((s.left + s.right) / 2), Math.round((s.top + s.bottom) / 2)];
        })()""")
        phone.page.call("Input.dispatchMouseEvent", type="mouseMoved", x=stop_x, y=stop_y)
        for kind in ("mousePressed", "mouseReleased"):
            phone.page.call("Input.dispatchMouseEvent", type=kind, x=stop_x, y=stop_y, button="left", clickCount=1)
        assert phone.js("events.filter(e => !['panel_state','permission'].includes(e.action))") == [
            {"action": "debug_replay", "shift": True}, {"action": "loop_click", "shift": True},
            {"action": "loop_click", "shift": False}, {"action": "answer_closed", "answer": "First", "newest": False},
            {"action": "answer_closed", "answer": "Last", "newest": True}, {"action": "interrupt"}]

        # A send reopens the Orrery. A stale open layout cannot launch a throw until Rust reports a fresh one.
        phone.page.call("Input.dispatchMouseEvent", type="mouseMoved", x=10, y=10)
        phone.wait("!panel().open")
        phone.js("""
          let now = performance.now() + 900;  // Let the previous pointer's hover grace expire.
          performance.now = () => now;
          overlay({state:"ready", flights_view:"always", flights:[{id:"f", name:"Build", state:"working"}]});
          window.layout = (capabilities = [], compact_index) => RookPresence._onMetalLayout({capabilities, form:"loop", open:1, closing:false, offset_y:0,
            planets:[{id:"f", index:0, compact_index, x:100, y:40, radius:12, label_left:60, label_right:140,
                      label_top:70, label_alpha:1}]});
          layout();
        """)
        # Match Linux familiars.ALWAYS: planets stay visible in "always" view, while names stay hidden until hovered.
        assert phone.js("el('flights').textContent === '' && panel().hits.length === 2")
        phone.js("el('swarm').dispatchEvent(new PointerEvent('pointerenter')); layout()")
        assert phone.js("el('flights').textContent === 'Build' && panel().hits.length === 2")
        phone.js("el('swarm').dispatchEvent(new PointerEvent('pointerleave')); now += 900; layout()")
        assert phone.js("el('flights').textContent === ''")
        phone.js("""
          now += 2000; overlay({state:"thinking"}); overlay({send:[{id:"s", name:"Build", flight:"f"}]});
          now += 1000; overlay({planet_colors:true});
        """)
        assert phone.js("commands.filter(c => c.cmd === 'orrery').map(c => c.open).slice(-3)") == [True, False, True]
        assert not phone.js("commands.some(c => c.cmd === 'throw')")
        phone.js("layout(); layout()")
        assert phone.js("commands.filter(c => c.cmd === 'throw')") == [{"cmd": "throw", "index": 0}]
        # An activity cannot interrupt the send. Its latest replacement returns without another event.
        phone.js("""
          window.activity = kind => rookPresenceHost.apply("activity", {kind});
          window.lastForm = () => commands.findLast(c => ["state","form","activity"].includes(c.cmd));
          activity("editing"); activity("reading");
        """)
        assert phone.js("lastForm().form") == "breath"
        phone.js("now += 9000")
        phone.wait("lastForm().activity === 'Read'")
        phone.js("""
          overlay({state:"ready"}); overlay({state:"thinking", send:[{id:"launch", name:"New", outcome:"landed", launch:true}],
            flights:[{id:"f", name:"Build", state:"working"}, {id:"g", name:"New", state:"working"}]});
          now += 4100; layout(); activity("running");
        """)
        assert phone.js("lastForm().form === 'send_genesis' && commands.some(c => c.cmd === 'bang')")
        phone.js("now += 1000")
        phone.wait("lastForm().activity === 'Bash'")
        phone.js("overlay({send:[{id:'early', name:'Build', flight:'f'}]}); overlay({state:'ready'})")
        assert phone.js("lastForm().state") == "rest"
        phone.js("overlay({flights_view:'off', state:'thinking', send:[{id:'off', name:'No flight'}]}); activity('editing')")
        assert phone.js("lastForm().activity === 'Edit' && !rookPresenceHost.info().flights.fan")
        # As on Linux: Rook's exact activity picks the form, an empty one thinks plainly, and a quiet turn rests with
        # the engine's quiet glare and starts no send fan.
        phone.js("overlay({activity:'git'})")
        assert phone.js("lastForm().activity") == "git"
        phone.js("overlay({activity:''})")
        assert phone.js("lastForm().state") == "thinking"
        phone.js("""overlay({state:'ready'}); overlay({flights_view:'always', state:'thinking', quiet:true, activity:'git',
                   send:[{id:'q', name:'Quiet', launch:true}]})""")
        assert phone.js("lastForm().state === 'quiet' && !rookPresenceHost.info().flights.fan")
        # A send names itself until its fan shows, then thinks on, as on Linux.
        phone.js("overlay({state:'ready'}); overlay({state:'thinking', activity:'t3_thread_send'})")
        phone.wait("el('label').firstElementChild.textContent === 'SENDING TO AGENT'")
        phone.js("overlay({send:[{id:'s9', name:'Nine'}]})")
        phone.wait("rookPresenceHost.info().flights.fan")
        phone.js("overlay({send:[{id:'s9', outcome:'landed'}]}); now += 9000")
        phone.wait("!rookPresenceHost.info().flights.fan && el('label').firstElementChild.textContent === 'Thinking'",
                   timeout=12)
        phone.js("overlay({flights_view:'off'})")
        phone.js("""
          window.chrome.webview = {postMessage:m => events.push(m)};
          delete window.webkit.messageHandlers.rookPanel;
          overlay({state:"speaking", guide:{text:"Type this code", code:"482 913"}});
          rookPresenceHost.apply("caption", {caption:"Use this code on your phone.", seconds:2});
        """)
        assert phone.js("el('guide').offsetTop > el('caption').getBoundingClientRect().bottom")
        assert phone.js("panel().minHeight >= el('guide').getBoundingClientRect().bottom")
        phone.js("overlay({state:'permission', card:'webview2'}); el('permission').querySelector('footer button').click()")
        assert phone.js("events.at(-1)") == {"action": "permission", "allow": False, "card": "webview2", "answers": {}}
        phone.page.call("Network.setExtraHTTPHeaders", headers={})
        image = Path(scratch).resolve() / "preview.gif"
        image.write_bytes(base64.b64decode("R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw=="))
        key, kind = hook({"do": "register_media", "path": image})
        phone.js(f"overlay({{state:'ready', show:{{media_id:'{key}', kind:'{kind}', title:'<b>Test</b>'}}}})")
        phone.wait("events.some(e => e.action === 'shown' && e.width === 1 && e.kind === 'animation')")
        assert phone.js("hit('viewer') && panel().keys && el('viewer-title').textContent === '<b>Test</b>'")
        phone.js("rookPresenceHost.toggleQuickType()")
        assert phone.js("!panel().quick && el('answer-panel').hidden && hit('viewer')")
        phone.js("el('viewer-open').click(); el('viewer-content').firstChild.click()")
        assert phone.js("events.filter(e => ['open_media','closed'].includes(e.action))") == [
            {"action": "open_media", "media_id": key}, {"action": "closed", "media_id": key, "why": "click"}]
        video = Path(scratch).resolve() / "clip.mp4"
        video.write_bytes(b"\x00\x00\x00\x18ftypmp42")
        vkey, vkind = hook({"do": "register_media", "path": video})
        assert vkind == "video"
        phone.js(f"events.length = 0; overlay({{state:'ready', show:{{media_id:'{vkey}', kind:'video', title:'Clip'}}}})")
        assert phone.js("el('viewer').hidden && events.at(-1).action === 'open_media' && events.at(-1).media_id === " + json.dumps(vkey))
        phone.js("overlay({show:{path:'x',url:'https://example.org/x'}})")
        assert phone.js("events.at(-1).action === 'show_error' && el('viewer').hidden")
        phone.js("overlay({render:{id:'d',stage:true,diagram:{graph:'browser > server*'}}})")
        phone.wait("events.some(e => e.action === 'rendered' && e.id === 'd' && e.ok)")
        assert not phone.js("commands.some(c => c.cmd === 'diagram')")
        phone.js("overlay({render:{step:2}}); overlay({render:{reveal:'d'}})")
        phone.wait("commands.some(c => c.cmd === 'step' && c.index === 2)")
        phone.js("""RookPresence._onMetalLayout({form:'render', open:0, offset_y:0, planets:[],
          labels:commands.find(c => c.cmd === 'diagram').plan.labels.map((l,i) => ({...l,lit:i===1}))})""")
        assert phone.js("el('diagram-labels').querySelector('.lit').textContent") == "server"
        phone.js("overlay({render:{clear:true}, companion_screen:'DISPLAY2'})")
        phone.wait("!el('diagram-labels').childElementCount && panel().stage?.[0] < -150 && hit('swarm-hit')")
        phone.js("overlay({companion_screen:null})")
        assert phone.js("!panel().stage && hit('swarm-hit')")
        phone.wait("getComputedStyle(el('presence-form')).transform === 'none'")
        phone.js("overlay({state:'ready',guide:null}); events.length = 0")

        def pointer(kind, x, y):
            phone.page.call("Input.dispatchMouseEvent", type=kind, button="left", x=x, y=y, clickCount=1,
                            buttons=0 if kind == "mouseReleased" else 1)

        pointer("mousePressed", 370, 110)
        pointer("mouseMoved", 373, 114)
        assert not phone.js("events.some(e => e.action === 'drag')")
        pointer("mouseMoved", 370, 116)
        pointer("mouseMoved", 366, 118)
        pointer("mouseReleased", 366, 118)
        assert phone.js("events.filter(e => e.action.startsWith('drag'))") == [
            {"action": "drag", "dx": 0, "dy": 6}, {"action": "drag", "dx": -4, "dy": 2}, {"action": "drag_end"}]
        assert not phone.js("rookPresenceHost.info().panelOpen")
        # Hovering the resting loop shows LAST ANSWER; clearHover() (called when macOS/Windows re-enable click-through
        # without delivering pointerleave) clears loop, caption, and planet hover cleanly and is idempotent.
        phone.js("""
          overlay({state:"ready", answers:["First answer.", "Second answer."], details:"Second answer."});
          el("swarm").dispatchEvent(new PointerEvent("pointerenter"));
        """)
        phone.wait("el('label').firstElementChild.textContent === 'LAST ANSWER'")
        phone.js("rookPresenceHost.toggleAnswer()")
        phone.wait("rookPresenceHost.info().panelOpen && el('label').firstElementChild.textContent === ''")
        phone.js("el('answer-body').focus(); rookPresenceHost.toggleQuickType()")
        assert phone.js("panel().open && !panel().quick && document.activeElement === el('answer-compose')")
        # Popup controls (prev, next, copy, close) respond immediately while open.
        phone.js("events.length = 0; el('answer-prev').click(); el('answer-next').click(); el('answer-copy').click(); el('answer-close').click()")
        phone.wait("!rookPresenceHost.info().panelOpen")
        assert phone.js("events.some(e => e.action === 'copy_text' && e.text === 'Second answer.')")
        assert phone.js("events.filter(e => e.action === 'answer_closed').length") == 1
        # After closing, hoverLoop is still set until pointerleave or clearHover(): clearHover() drops LAST ANSWER.
        phone.wait("el('label').firstElementChild.textContent === 'LAST ANSWER'")
        phone.js("rookPresenceHost.clearHover()")
        phone.wait("el('label').firstElementChild.textContent === ''")
        phone.js("events.length = 0; rookPresenceHost.clearHover()")
        assert phone.js("events.length === 0"), "clearHover() must be a no-op when already unhovered"
        # Caption hover clears on clearHover() too.
        phone.js("""
          rookPresenceHost.apply("caption", {caption:"Click to read.", seconds:5});
          el("caption").dispatchEvent(new PointerEvent("pointerenter"));
        """)
        assert phone.js("document.body.classList.contains('caption-hover')")
        phone.js("rookPresenceHost.clearHover()")
        assert not phone.js("document.body.classList.contains('caption-hover')")
        phone.js("events.length = 0; rookPresenceHost.toggleAnswer(); rookPresenceHost.closeAnswer(); rookPresenceHost.closeAnswer()")
        assert phone.js("events.filter(e => e.action === 'answer_closed').length") == 1

        phone.page.call("Emulation.setDeviceMetricsOverride", width=360, height=680, deviceScaleFactor=1, mobile=False)
        (Path(scratch) / "presence/turns.jsonl").write_text(json.dumps({"event": "media_shown", "path": str(image)}))
        phone.js("""
          window.reads = 0;
          const read = window.fetch;
          window.fetch = async (...args) => {
            const response = await read(...args);
            if (args[0] !== "/presence-panel") return response;
            const data = await response.json();
            data.recent = Array.from({length:20}, (_, i) => ({title:"<b>Work</b> " + i}));
            data.prs = [{title:"Test", short_repo:"rook", number:1, state:"open", checks:"passing",
                         url:"https://github.com/example/rook/pull/1"}];
            data.pending = ++reads;
            return Response.json(data);
          };
          window.dockPanel = (revision, open, demo="live") =>
            rookPresenceHost.setPanelDock({revision, open, demo, width:360, monitor:"test"});
          dockPanel(1, true);
          rookPresenceHost.closeAnswer();
        """)
        phone.wait("el('panel-pending').textContent === '1 waiting'")
        assert phone.js("panel().docked && !panel().open && !panel().keys && hit('panel-dock')")
        assert phone.js("""el("panel-dock").classList.contains("has-pending") &&
            getComputedStyle(document.querySelector(".panel-horizon")).opacity === "1" &&
            el("panel-caption").getBoundingClientRect().bottom + 1 === el("panel-feed").getBoundingClientRect().top""")
        phone.js("rookPresenceHost.toggleQuickType()")
        assert phone.js("panel().docked && !panel().quick && panel().keys && document.activeElement === el('answer-compose')")
        assert phone.js("""el('panel-send').getBoundingClientRect().top > innerHeight - 60 &&
            document.elementFromPoint(180, 110) === el('swarm-hit')""")
        assert not phone.js("el('panel-recent').querySelector('b')")
        phone.js("el('panel-assets').querySelector('button').click()")
        phone.wait("panel().viewer && el('viewer-content').firstChild?.naturalWidth === 1")
        phone.js("el('viewer-close').click(); el('panel-prs').querySelector('button').click()")
        assert phone.js("events.at(-1)") == {"action": "open_url", "url": "https://github.com/example/rook/pull/1"}
        phone.js("events.length = 0")
        pointer("mousePressed", 180, 110)
        pointer("mouseMoved", 200, 115)
        pointer("mouseReleased", 200, 115)
        assert not phone.js("events.some(e => e.action.startsWith('drag'))")
        phone.js("""
          const editor = el("answer-compose"), recent = el("panel-recent").parentElement;
          recent.open = true;
          el("panel-feed").scrollTop = 120;
          editor.value = "Keep this draft";
          editor.focus(); editor.setSelectionRange(2, 7);
          const transfer = new DataTransfer();
          transfer.items.add(new File(["image"], "test.png", {type:"image/png"}));
          editor.dispatchEvent(new ClipboardEvent("paste", {clipboardData:transfer}));
          dockPanel(2, true, "orrery"); overlay({state:"listening"});
        """)
        assert phone.js("panel().keys && !panel().open && rookPresenceHost.info().flights.bodies === 4")
        assert phone.js("""!rookPresenceHost.info().flights.out && !document.querySelector('.planet-hit:not([hidden])') &&
            !commands.findLast(c => c.cmd === "orrery")?.open""")
        phone.wait("el('panel-pending').textContent === '2 waiting'")
        assert phone.js("""editor === document.activeElement && editor.value === "Keep this draft" &&
            editor.selectionStart === 2 && editor.selectionEnd === 7 && !el("answer-pasted").hidden &&
            recent.open && el("panel-feed").scrollTop === 120 && !el("panel-error").textContent""")
        phone.js("dockPanel(3, true); el('panel-close').click()")
        assert phone.js("lastForm().state === 'listening' && events.at(-1)") == {"action": "panel_close", "mode": "overlay"}
        phone.js("dockPanel(4, false); dockPanel(3, true)")
        assert phone.js("!panel().open && !panel().docked && !panel().keys && editor.value === 'Keep this draft'")
        phone.js("rookPresenceHost.toggleQuickType('open')")
        assert phone.js("""panel().quick && panel().keys && hit('answer-panel') && editor === document.activeElement &&
            !el('answer-head').offsetHeight && !el('answer-body').offsetHeight""")
        phone.js("rookPresenceHost.toggleQuickType()")
        assert phone.js("""!panel().quick && !panel().keys && el('answer-panel').hidden &&
            editor.value === 'Keep this draft' && !el('answer-pasted').hidden""")
        phone.js("dockPanel(5, true, 'think'); el('panel-send').click()")
        phone.wait("events.some(e => e.action === 'typed' && e.text === 'Keep this draft' && e.images.length === 1)")
        assert phone.js("panel().docked && !panel().open && lastForm().state === 'thinking'")
        phone.js("dockPanel(6, false)")
        assert phone.js("lastForm().state === 'listening' && !panel().docked")
        # Precedence (PeekMode.tla Priority): connected Companion Screen preempts Panel and ignores dock open.
        phone.js("dockPanel(7, true, 'orrery'); overlay({companion_screen:'Side Display'}); dockPanel(8, true, 'think')")
        assert phone.js("document.body.classList.contains('companion') && !document.body.classList.contains('docked') && !panel().docked")
        phone.js("overlay({companion_screen:'off'})")

        phone.page.call("Emulation.setDeviceMetricsOverride", width=3840, height=2160, deviceScaleFactor=1, mobile=False)
        phone.js("""
          const host = rookPresenceHost, area = {x:-3840, y:80, w:innerWidth, h:innerHeight};
          const park = (x, y) => host.setPeek({on:true, revision:1, cx:x+area.x, cy:y+area.y, area});
          const rect = id => el(id).getBoundingClientRect();
          const inside = id => {
            const r = rect(id);
            return r.width && r.height && r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight;
          };
          overlay({state:"ready", flights_view:"always", flights:[{id:"f", name:"Build", state:"working"}]});
          commands.length = 0;
          park(100,44); layout();
          RookPresence._onMetalLayout({capabilities:["orbit_fit"], form:"loop", open:0, planets:[]});
        """)
        assert phone.js("""host.info().metalV2 && !commands.some(c => ["origin","orbit_fit","orbit_fit2"].includes(c.cmd) ||
            c.cmd === "orrery" && c.open)""")
        phone.js("""
          const capable = () => RookPresence._onMetalLayout({capabilities:["orbit_fit","orbit_fit_v2","orbit_fit2","origin"], form:"loop", open:1,
            closing:false, offset_y:host.info().peek.fy, planets:[{id:"f",index:0,x:130,y:141,radius:12}]});
          capable();
        """)
        assert phone.js("commands.some(c => c.cmd === 'orrery' && c.open && c.crescent)")
        assert phone.js("""Math.abs(document.querySelector('.planet-hit').getBoundingClientRect().x + 1.95*12 - 230) < 1 &&
            el('label').style.translate.includes('56px')""")
        pointer("mousePressed", 103, 46)
        pointer("mouseMoved", 107, 47)
        pointer("mouseMoved", 112, 48)
        pointer("mouseMoved", 114, 50)
        pointer("mouseReleased", 114, 50)
        assert phone.js("events.filter(e => e.action.includes('drag'))") == [
            {"action": "peek_drag_start", "offsetX": 3, "offsetY": 2}]
        assert not phone.js("panel().open")
        phone.js("""
          overlay({state:"speaking", guide:{text:"Test guide"}});
          host.apply("caption", {caption:"The caption stays on screen.", seconds:10});
        """)
        for x in (100, 3740):
            for y in (44, 2116):
                phone.page.call("Input.dispatchMouseEvent", type="mouseMoved", x=1920, y=1080)
                phone.js(f"park({x},{y})")
                phone.page.call("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
                assert phone.js("""(() => {
                  const p = host.info().peek, s = p.surface, d = rect('dust');
                  const origin = commands.findLast(c => c.cmd === "origin");
                  const fit = commands.findLast(c => c.cmd === "orbit_fit2");
                  return d.width === s.width && d.height === s.height && d.width < 740 && d.height < 600 &&
                    d.left + origin.x === p.cx-area.x && d.top + origin.y === p.cy-area.y &&
                    panel().surface.every((v,i) => v === [d.left,d.top,d.width,d.height,origin.x,origin.y][i]) &&
                    fit.arc === p.orbit.arc && fit.span === p.orbit.span && fit.fy === p.fy && host.info().flights.drop === 0;
                })()""")
                assert phone.js("['dust','guide','caption','stop'].every(inside)")
                assert phone.js("host.info().peek.stack_side") == ("above" if y > 1080 else "below")
                assert phone.js("host.info().peek.stop_side") == ("left" if x > 1920 else "right")
                assert phone.js("rect('caption').bottom < rect('stop').top") == (y > 1080)
                assert phone.js("""Math.abs((rect('stop').left + rect('stop').right) / 2 - (rect('swarm-hit').left + rect('swarm-hit').right) / 2) < 2 &&
                    rect('stop').top >= rect('swarm-hit').bottom - 30 && rect('stop').top <= rect('swarm-hit').bottom + 8""")
                phone.js("host.toggleQuickType('open')")
                assert phone.js("inside('answer-panel') && rect('answer-panel').width === 520 && panel().quick")
                phone.js("overlay({state:'permission', card:'peek', details:'Long request. '.repeat(500)})")
                assert phone.js("!panel().quick && inside('permission') && hit('permission')")
                phone.js("overlay({state:'speaking'}); host.toggleAnswer()")
                assert phone.js("inside('answer-panel') && panel().open")
                phone.js("host.closeAnswer()")
        phone.js("""host.toggleQuickType(); editor.value = "First line\\nSecond line";
          editor.dispatchEvent(new Event("input"))""")
        phone.wait("rect('answer-panel').height > 60 && hit('answer-panel')")
        phone.js("""editor.dispatchEvent(new KeyboardEvent("keydown", {key:"Escape", bubbles:true}))""")
        assert phone.js("!panel().quick && editor.value.includes('Second line')")
        phone.js("""host.toggleQuickType(); editor.dispatchEvent(new KeyboardEvent("keydown", {key:"Enter", bubbles:true}))""")
        phone.wait("!panel().quick && events.some(e => e.action === 'typed' && e.text.includes('Second line'))")
        phone.js("""overlay({state:"thinking",send:[{id:"peek-send",name:"Build",flight:"f"}]}); capable()""")
        assert phone.js("""commands.findLast(c => c.cmd === 'orrery').open &&
            !commands.findLast(c => c.cmd === 'orrery').crescent && host.info().flights.drop === 0 &&
            commands.findLast(c => c.cmd === 'offset_y').value === host.info().peek.fy""")
        # The Metal bridge may stop sending layouts as soon as the Panel opens.
        phone.js("""
          overlay({state:"ready", flights_view:"off"});
          const build = {id:"f", name:"Build", state:"working"};
          const lastFlight = cmd => commands.findLast(c => c.cmd === cmd);
          const hoverFlights = () => {
            overlay({flights_view:"hover", flights:[build, {id:"g", name:"Test", state:"working"}]});
            el("swarm").dispatchEvent(new PointerEvent("pointerenter"));
            layout(["orbit_fit2"]);
            document.querySelector(".planet-hit").dispatchEvent(new PointerEvent("pointerenter"));
            overlay({flights:[build]});
          };
        """)
        for revision in (9, 13):
            phone.js("hoverFlights()")
            assert phone.js("""lastFlight("orrery").open && lastFlight("hover").index === 0 &&
                lastFlight("roster").planets.length === 2 && +el("flights").firstChild.style.opacity > 0""")
            phone.js(f"dockPanel({revision}, true)")
            assert phone.js("""!lastFlight("orrery").open && lastFlight("hover").index === null &&
                !lastFlight("roster").planets.length && !+el("flights").firstChild.style.opacity &&
                !document.querySelector(".planet-hit:not([hidden])")""")
            phone.js(f"dockPanel({revision + 1}, false)")
            assert phone.js("""!lastFlight("orrery").open && lastFlight("roster").planets.map(p => p.id).join() === "f" """)
            if revision == 9:
                # flights_view="peek" keeps Peek Mode open with names without hover, stays closed in Panel,
                # and behaves like hover in Overlay Mode.
                phone.js("""
                  el("swarm").dispatchEvent(new PointerEvent("pointerleave"));
                  overlay({flights_view:"peek", flights:[build]});
                  layout(["orbit_fit2"]);
                """)
                assert phone.js("""lastFlight("orrery").open && !el("flights").hidden &&
                    el("flights").firstChild.textContent === "Build" && +el("flights").firstChild.style.opacity === 1""")
                phone.js("dockPanel(11, true)")
                assert phone.js("!lastFlight('orrery').open && !+el('flights').firstChild.style.opacity")
                phone.js("dockPanel(12, false); layout(['orbit_fit2'])")
                assert phone.js("lastFlight('orrery').open && !el('flights').hidden && el('flights').firstChild.textContent === 'Build'")
                phone.js("host.setPeek({on:false, revision:2}); park(100,44); layout(['orbit_fit2'])")
                assert phone.js("!host.info().peek && rect('dust').width === 740 && !lastFlight('orrery').open")
                phone.js("overlay({flights_view:'hover'})")
        assert phone.js("""(async () => {
          const {sendCommand: send, _onMetalLayout: layout} = RookPresence;
          layout({capabilities:["scene_snapshot_v3"], form:"loop", open:0, planets:[], offset_y:0});
          await Promise.resolve();
          commands.length = 0;
          const diagram = send({cmd:"diagram", plan:{labels:[]}});
          send({cmd:"step", index:0});
          send({cmd:"speech_level", value:0.5});
          send({cmd:"manifest", manifest:null});
          send({cmd:"hover", thread_id:null});
          send({cmd:"clear"});
          send({cmd:"origin", x:120, y:80});
          send({cmd:"origin"});
          const rest = send({cmd:"theme", value:"light"});
          return await diagram && await rest &&
            commands.map(c => c.cmd).join() === "snapshot,step,snapshot,manifest,snapshot,clear,snapshot,origin,snapshot" &&
            commands[0].voice.diagram.plan && commands[2].voice.level === 0.5 &&
            [2,4].every(i => commands[i].voice.keep && !commands[i].voice.diagram) &&
            commands[6].origin === null && commands[7].x === undefined && commands[8].origin === null &&
            commands[8].voice.state === "rest";
        })()""")
        assert phone.js("""(async () => {
          const {set, setLevel, setSpeech, sendCommand: send} = RookPresence;
          commands.length = 0;
          set("listening");
          setLevel(0.25);
          await send({cmd:"effect", effect:"shimmer"});
          setLevel(0.5);
          await Promise.resolve();
          set("speaking");
          send({cmd:"roster", planets:[{id:"f"}]});
          setSpeech(0.75);
          await send({cmd:"effect", effect:"shimmer"});
          setSpeech(1);
          await Promise.resolve();
          return commands.map(c => c.cmd).join() === "snapshot,effect,mic_rms,snapshot,effect,speech_level" &&
            commands[0].voice.state === "listening" && commands[0].voice.rms === 0.25 && commands[2].value === 0.5 &&
            commands[3].voice.state === "speaking" && commands[3].voice.level === 0.75 &&
            commands[3].threads[0].id === "f" && commands[5].value === 1;
        })()""")
        # The native label cache follows the roster even when Metal sends no more coordinates.
        phone.page.call("Emulation.setDeviceMetricsOverride", width=740, height=680, deviceScaleFactor=1, mobile=False)
        phone.page.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-color-scheme", "value": "dark"}])
        phone.js("""
          const gpu = () => layout(["scene_snapshot_v3", "gpu_labels_v3", "pooled_targets_v3"]);
          const labelsFor = id => commands.filter(c => c.cmd === "set_label" && c.thread_id === id);
          const probes = () => commands.filter(c => c.cmd === "hit_test");
          const hovered = () => lastFlight("snapshot").orrery.hovered_thread_id;
          const second = {id:"g", name:"Test", state:"working"};
          const renamed = {...build, name:"Check"};
          webkit.messageHandlers.rookMetalEngine.postMessage = async m => {
            commands.push(m);
            return m.cmd === "hit_test" ? (m.x === 180 ? "g" : -1) : true;
          };
          overlay({state:"ready", flights_view:"always", flights:[build]});
          RookPresence.sendCommand({cmd:"theme", value:"dark"});
          layout();
        """)
        # Unhovered "always" view keeps planets hittable while hiding names (matching Linux familiars.ALWAYS).
        assert phone.js("""!RookPresence.stats.gpuLabels && el("flights").textContent === "" &&
            !labelsFor("f").length && document.querySelectorAll(".planet-hit:not([hidden])").length === 1""")
        phone.js("el('swarm').dispatchEvent(new PointerEvent('pointerenter')); layout()")
        assert phone.js("""!RookPresence.stats.gpuLabels && !el("flights").hidden &&
            el("flights").firstChild.textContent === "Build" && +el("flights").firstChild.style.opacity === 1 &&
            !labelsFor("f").length && document.querySelectorAll(".planet-hit:not([hidden])").length === 1""")
        phone.js('gpu(); gpu(); overlay({flights:[build, second]}); overlay({flights:[build, second]}); gpu()')
        assert phone.js("""RookPresence.stats.gpuLabels && el("flights").hidden && !el("flights").childElementCount &&
            !document.querySelector(".planet-hit:not([hidden])") && !probes().length &&
            labelsFor("f").length === 1 && labelsFor("f")[0].text === "Build" && labelsFor("g").length === 1""")
        phone.js("overlay({flights:[renamed, second]}); overlay({flights:[renamed, second]})")
        assert phone.js('labelsFor("f").map(l => l.text)') == ["Build", "Check"]
        assert phone.js('labelsFor("g").length') == 1
        phone.page.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-color-scheme", "value": "light"}])
        assert phone.js('labelsFor("f").at(-1).theme === "dark" && labelsFor("f").length === 2 && labelsFor("g").length === 1')
        phone.page.call("Emulation.setDeviceMetricsOverride", width=740, height=680, deviceScaleFactor=2, mobile=False)
        phone.js("RookPresence._onMetalScale(devicePixelRatio); RookPresence._onMetalScale(devicePixelRatio)")
        phone.wait('labelsFor("g").at(-1).scale === 2')
        assert phone.js('labelsFor("f").length === 3 && labelsFor("g").length === 2 && !probes().length')
        phone.page.call("Input.dispatchMouseEvent", type="mouseMoved", x=550, y=175)
        phone.wait('hovered() === "g"')
        assert phone.js("probes()") == [{"cmd": "hit_test", "x": 180, "y": 65}]
        # Hovering a planet under gpu_labels_v3 still renders its detail tooltip while keeping names on GPU.
        phone.js("""
          overlay({flights:[renamed, {...second, model:"Astra", doing:"Testing"}]});
          RookPresence._onMetalLayout({
            capabilities:["scene_snapshot_v3", "gpu_labels_v3", "pooled_targets_v3"],
            form:"loop", open:1, closing:false, hover:1, offset_y:0, orbit_flip:false,
            planets:[{id:"f"}, {id:"g", index:1, label_left:150, label_right:210, label_top:90, label_alpha:1}]
          });
        """)
        assert phone.js("""!el("flights").hidden && el("flights").children.length === 1 &&
            el("flights").firstChild.className === "detail" &&
            el("flights").firstChild.textContent.includes("Astra") &&
            el("flights").firstChild.textContent.includes("Testing")""")
        phone.js("gpu()")
        assert phone.js('el("flights").hidden && !el("flights").childElementCount')
        pointer("mousePressed", 560, 175)
        pointer("mouseReleased", 560, 175)
        phone.wait("hovered() === null && probes().length === 2")
        assert phone.js("probes().at(-1)") == {"cmd": "hit_test", "x": 190, "y": 65}
        phone.js("overlay({flights:[renamed]}); overlay({flights:[renamed]}); gpu()")
        assert phone.js('commands.filter(c => c.cmd === "clear_label")') == [{"cmd": "clear_label", "thread_id": "g"}]
        # The next hover must restore the title even if the last visible bitmap was a number.
        phone.js('layout(["scene_snapshot_v3", "gpu_labels_v3"], 1)')
        assert phone.js('labelsFor("f").length === 4 && labelsFor("f").at(-1).text === "1"')
        # Leaving hover in "always" view clears GPU labels after VIEW_HOVER_GRACE; re-entering re-uploads cleanly.
        phone.js("el('swarm').dispatchEvent(new PointerEvent('pointerleave')); now += 900; gpu()")
        assert phone.js('commands.filter(c => c.cmd === "clear_label").at(-1)') == {"cmd": "clear_label", "thread_id": "f"}
        phone.js("el('swarm').dispatchEvent(new PointerEvent('pointerenter')); gpu()")
        assert phone.js('labelsFor("f").length === 5 && labelsFor("f").at(-1).text === "Check"')
        # Panel round-trip empties snapshot.threads; pruning uploaded ensures labels re-upload when Overlay returns.
        phone.js("dockPanel(15, true); dockPanel(16, false); el('swarm').dispatchEvent(new PointerEvent('pointerenter')); gpu()")
        assert phone.js('labelsFor("f").length === 6 && labelsFor("f").at(-1).text === "Check"')
        phone.js("layout()")
        assert phone.js("""!el("flights").hidden && el("flights").textContent === "Check" &&
            document.querySelectorAll(".planet-hit:not([hidden])").length === 1""")
        # Exercise the fallback while a second planet and a moon are still fading.
        phone.js("""
          RookPresence._metalFailed();
          const flock = RookFlights.create(), ctx = {mode:"overlay", resting:true, drawable:true};
          flock.apply([{...build, children:[{id:"moon"}]}, {id:"g", name:"Test", state:"working"}], 0);
          flock.pointer(true, "f", 0);
          for (let i = 0; i <= 25; i++) flock.step(i / 10, ctx);
          flock.apply([build], 2.5);
        """)
        assert phone.js("""flock.info().out === 1 && flock.info().bodies === 2 &&
            flock.labels.some(l => l.kind === "detail")""")
        assert phone.js("""!flock.step(2.51, {mode:"panel"}).count && !flock.labels.length &&
            !flock.boxes().length && flock.info().bodies === 1""")
        assert phone.js("!flock.step(2.52, ctx).count && !flock.info().out")
        assert not phone.js("errors"), phone.js("errors")
        check_points(phone, base)
        check_spatial(phone, base, pointer)
    finally:
        shutdown()


def check_points(phone, base):
    """A points pack keeps the live roster while Metal reports its capabilities."""
    import mac_host_metal

    planet = dict(id="f", index=0, compact_index=3)
    layout = {"planets": [planet]}
    compact = mac_host_metal.discrete_layout(layout)
    assert layout["planets"] == [planet]
    assert compact != mac_host_metal.discrete_layout({"planets": [dict(planet, compact_index=4)]})
    script = phone.page.call("Page.addScriptToEvaluateOnNewDocument", source="""
      const originalFetch = window.fetch;
      window.neural = {name:"neural-synapse", kind:"points", choreography:"neural_synapse"};
      window.fetch = (url, ...args) => url === "/themes/neural-synapse/manifest.json"
        ? Promise.resolve(Response.json(neural)) : originalFetch(url, ...args);
    """)
    phone.page.call("Page.navigate", url=base + "presence?pack=neural-synapse")
    phone.wait("window.neural && window.rookPresenceHost?.info().connected")
    phone.page.call("Page.removeScriptToEvaluateOnNewDocument", identifier=script["identifier"])
    assert phone.js("""rookPresenceHost.info().metalV2 && rookPresenceHost.info().flights &&
        !commands.some(c => c.manifest) && !document.body.classList.contains("pack-mode")""")
    phone.js("""
      const host = rookPresenceHost, overlay = overlay => host.apply("overlay", {overlay});
      const last = cmd => commands.findLast(c => c.cmd === cmd);
      const caps = ["scene_snapshot_v3", "orbit_fit2", "gpu_labels_v3", "neural_synapse_v1"];
      const layout = (hover, capabilities = caps) => RookPresence._onMetalLayout({
        capabilities, form:"loop", open:1, closing:false, offset_y:0, hover,
        planets:[{id:"f", index:0, compact_index:capabilities.includes("neural_synapse_v1") ? 3 : null, x:0, y:60, radius:12,
                  label_left:-40, label_right:40, label_top:90, label_alpha:1}]});
      host.setPeek({on:true, revision:1, cx:370, cy:340, area:{x:0, y:0, w:740, h:680}});
      overlay({state:"ready", flights_view:"peek", planet_colors:true,
               flights:[{id:"f", name:"Build", agent:"codex", state:"asking",
                         children:[{id:"a"}, {name:"b"}, {id:"c"}, {id:"d"}, {id:"e"}, {id:"f"}, {id:"g"}]}]});
      layout(-1);
    """)
    assert phone.js("""last("manifest").manifest.choreography === "neural_synapse" &&
        last("snapshot").orrery.persistent_labels && last("snapshot").colors === "family" &&
        last("snapshot").threads.some(t => t.status === "asking" && t.family === 1 &&
          t.moons.length === 6 && t.child_ids.join() === "a,b,c,d,e,f")""")
    phone.js("layout(0); layout(-1); layout(-1)")
    assert phone.js("commands.filter(c => c.cmd === 'set_label').map(c => c.text)") == ["3", "Build", "3"]
    phone.js("overlay({state:'speaking'})")
    assert phone.js("last('snapshot').orrery.want_open && last('snapshot').orrery.persistent_labels")
    phone.js("overlay({pack:'devs', pack_manifest:null})")
    assert phone.js("last('manifest').manifest === null && !last('snapshot').orrery.persistent_labels")
    phone.js("overlay({pack:neural.name, pack_manifest:neural, state:'ready'})")
    assert phone.js("last('manifest').manifest.name === neural.name && host.info().flights.bodies === 1")
    phone.js("layout(-1, caps.filter(c => c !== 'gpu_labels_v3'))")
    assert phone.js('document.getElementById("flights").firstChild.textContent === "3"')
    phone.js("layout(-1, caps.slice(0, 2))")
    assert phone.js("""last("manifest").manifest === null && host.info().pack === "devs" &&
        document.getElementById("flights").firstChild.textContent === "Build" && !errors.length""")
    phone.js("""
      RookPresence._metalFailed();
      const fallback = RookFlights.create();
      fallback.setView("peek");
      fallback.apply([{id:"a", name:"Review", state:"asking", children:[{name:"child"}]}], 0);
      for (let i = 0; i <= 25; i++) fallback.step(i / 10, {
        mode:"peek", peek:host.info().peek.orbit, resting:true, drawable:true});
    """)
    assert phone.js('fallback.labels.some(l => l.text === "Review") && !errors.length')


def check_spatial(phone, base, pointer):
    """Drive the native sample protocol with real pointer capture and a monotonic clock."""
    phone.page.call("Emulation.setDeviceMetricsOverride", width=1200, height=800, deviceScaleFactor=1, mobile=False)
    phone.page.call("Page.addScriptToEvaluateOnNewDocument", source="window.rookSpatial = window.rookSpatialFrames = true")
    phone.page.call("Page.navigate", url=base + "presence")
    phone.wait("window.rookPresenceHost?.spatial && rookPresenceHost.info().connected && rookPresenceHost.info().metalV2")
    phone.js("""
      const host = rookPresenceHost, el = id => document.getElementById(id);
      const rect = id => el(id).getBoundingClientRect();
      const panel = () => events.findLast(e => e.action === "panel_state");
      const center = () => {const r = rect("swarm-hit"); return [r.x+r.width/2, r.y+r.height/2]};
      // Chromium rounds the scaled hit box to floats. Check the actual stage translation exactly.
      const inHero = () => Math.abs(center()[0] - rect("panel-dock").width / 2) < 0.001 &&
        Math.abs(center()[1] - 112) < 0.001 && new DOMMatrix(getComputedStyle(el("presence-form")).transform).f === 2;
      const area = {x:-1200,y:40,w:1200,h:800}, point = (x,y) => ({x:x+area.x,y:y+area.y});
      const screenInfo = {area, monitor:"7", monitor_name:"Side", width:360, home:point(600,110)};
      const frames = [{x:-1200,y:0,w:1200,h:840},{x:0,y:0,w:1600,h:900}];
      const effects = () => commands.filter(c => c.cmd === "shimmer" || c.effect === "shimmer");
      const layout = capabilities => RookPresence._onMetalLayout({capabilities, form:"loop", open:0, planets:[], offset_y:0});
      const editor = el("answer-compose");
      const origin = () => ({mode:host.info().docked ? "panel" : host.info().peek ? "peek" : "overlay",
        side:el("panel-dock").dataset.side || "right", width:360, demo:"live", displayId:"7"});
      let gen = 0, seq, start, lastDrop;
      const begin = (x,y) => {
        const e = events.findLast(m => m.action === "spatial_start");
        if (!e || e.request === start?.request) throw Error("No new spatial gesture");
        seq = 0;
        start = {request:e.request, revision:e.revision, session:"renderer", gen:++gen, dragToken:"drag"+gen,
          press:point(x,y), origin:origin(), screen:screenInfo, index:0, frames};
      };
      const landed = () => events.findLast(e => e.action === "spatial_settled" && e.dragToken === start.dragToken);
      const restore = (dragToken=start.dragToken) => host.spatialRestored({dragToken,width:innerWidth,height:innerHeight});
      const sample = (x,y,time=1) => ({...start, pointer:point(x,y), time, sampleSeq:++seq});
      const tick = (...args) => host.spatialTick(sample(...args));
      const drop = (...args) => {
        lastDrop = host.spatialDrop(sample(...args));
        host.spatialFinish(start.dragToken);
        return lastDrop;
      };
      const result = (revision, accepted, snapshot, generation=gen) =>
        host.apply("mode_result", {session:"renderer",gen:generation,revision,accepted,snapshot});
      host.apply("overlay",{state:"ready", flights_view:"off"});
      host.setPeek({on:false, revision:10});
      layout([]);
      editor.value = "draft";
    """)

    def press():
        x, y = phone.js("center()")
        pointer("mousePressed", x, y)
        pointer("mouseMoved", x + 8, y)
        pointer("mouseReleased", x + 8, y)
        phone.js(f"begin({x},{y})")

    # Hovering shows LAST ANSWER, pressing immediately clears it, spatial drag hides #label and ignores mid-drag hover.
    phone.js("""
      host.apply("overlay", {overlay:{state:"ready", answers:["First answer."], details:"First answer.", flights_view:"off"}});
      el("swarm").dispatchEvent(new PointerEvent("pointerenter"));
    """)
    phone.wait("el('label').firstElementChild.textContent === 'LAST ANSWER' && el('label').classList.contains('on')")
    x0, y0 = phone.js("center()")
    pointer("mousePressed", x0, y0)
    assert phone.js("el('label').firstElementChild.textContent === '' && !el('label').classList.contains('on')")
    pointer("mouseMoved", x0 + 8, y0)
    pointer("mouseReleased", x0 + 8, y0)
    phone.js(f"begin({x0},{y0})")
    assert phone.js("document.body.classList.contains('spatial-drag')")
    phone.js("el('swarm').dispatchEvent(new PointerEvent('pointerenter'))")
    assert phone.js("""tick(688,110).stage[0] > 31 && Math.abs(center()[0] - 631.0588235) < 0.001 &&
        el('label').firstElementChild.textContent === '' && !el('label').classList.contains('on') &&
        rect("snap-dock").width === 128 && !el("snap-dock").hidden && getComputedStyle(el("snap-dock")).pointerEvents === "none" &&
        !panel().hits.some(h => h[2] === 128) && !drop(688,110).commit && host.info().phase === "settling" """)
    phone.wait("landed() && center()[0] === 600")
    phone.js('restore("stale")')
    assert phone.js('host.info().phase === "settling" && el("presence-form").style.transform !== ""')
    phone.js("restore()")
    assert phone.js("host.info().phase === 'idle' && !document.body.classList.contains('spatial-drag') && center()[0] === 600 && el('snap-dock').hidden")
    phone.js("el('swarm').dispatchEvent(new PointerEvent('pointerenter'))")
    phone.wait("el('label').firstElementChild.textContent === 'LAST ANSWER'")
    phone.js("host.clearHover()")
    phone.wait("el('label').firstElementChild.textContent === ''")
    assert phone.js("!effects().length && !panel().open && editor.value === 'draft'")
    press()
    assert phone.js("tick(689,110).surface.length === 6 && !effects().length && host.info().phase === 'free'")
    phone.js("""window.oldSample = sample(790,300);
      el("swarm-hit").dispatchEvent(new MouseEvent("contextmenu",{shiftKey:true,bubbles:true,cancelable:true}))""")
    assert phone.js("""host.info().phase === "idle" && !host.info().peek && !events.some(e => e.action === "debug_replay") &&
        host.spatialDrop(oldSample) === null && events.some(e => e.action === "spatial_cancel") """)
    # The working icon can be far below home. A change of form cannot move the original press.
    phone.js("""host.apply("overlay",{state:"thinking"});
      RookPresence._onMetalLayout({form:"rook", open:0, offset_y:180, planets:[], capabilities:[]})""")
    assert phone.js("center()[1] === 290")
    press()
    assert phone.js("tick(622,290) && host.info().phase === 'tether'")
    phone.js("host.apply('overlay',{state:'speaking'}); layout([])")
    assert phone.js("tick(630,290) && host.info().phase === 'tether' && !drop(640,290).commit")
    press()
    phone.js("tick(820,390); host.apply('overlay',{state:'ready'})")
    assert phone.js("""new Promise(resolve => setTimeout(() => resolve(host.info().phase === "free" &&
        host.info().peek && !events.some(e => e.action === "spatial_settled" && e.dragToken === "drag" + (gen-1))), 180))""")
    phone.js("host.spatialCancel()")
    phone.js("""
      layout(["scene_snapshot_v3","shimmer","orbit_fit2"]);
      webkit.messageHandlers.rookMetalEngine.postMessage = async m => { commands.push(m); return m.effect !== "shimmer"; };
    """)
    press()
    phone.js("""const writes = () => [events.filter(e => e.action === "panel_state").length,
      commands.filter(c => c.cmd === "configure").length].join(); const beforeDrag = writes()""")
    assert phone.js("""tick(689,110).surface && host.spatialTick(oldSample) === null &&
        host.spatialTick({...sample(2,3),dragToken:"old"}) === null &&
        tick(800,350,1.1).surface && center()[0] === 800 && center()[1] === 350""")
    assert phone.js("""writes() === beforeDrag && effects().length === 1 && effects()[0].kind === "containment_break" &&
        host.info().metalV2 && !commands.some(c => c.cmd === "stop")""")
    assert phone.js("""tick(604,110,1.2) && host.info().zone === "dock" && tick(800,350,1.3) &&
        drop(800,350,1.4).commit.mode === "peek" && host.spatialDrop(sample(3,4)) === null &&
        effects().length === 1 && lastDrop.commit.origin === "overlay" && lastDrop.commit.event === "mode_commit" &&
        lastDrop.commit.revision === 10 && lastDrop.commit.monitor === "7" && lastDrop.commit.rx === 800/1200""")
    phone.wait("landed()")
    phone.js("restore(); result(11,true); result(9,false,{},gen-1)")
    assert phone.js("host.info().revision === 11 && host.info().peek.cy === 390")
    press()
    assert phone.js("""tick(1195,350,2) && el("snap-edge").hidden && tick(1195,350,2.1) &&
        !el("snap-edge").hidden && !host.info().zone && rect("snap-edge").height === 800 &&
        drop(1195,350,2.2).commit.side === "right" && host.info().docked""")
    phone.js("""result(12,false,{panel:false,mode:"peek",base:"peek",side:"right",width:360,demo:"live",monitor:"7",
        peek:{on:true,revision:12,rx:0.5,ry:0.5,monitor:"7"}})""")
    assert phone.js("!host.info().docked && host.info().peek.cx === -600 && host.info().revision === 12")
    press()
    assert phone.js("""drop(5,380).commit.side === "left" && lastDrop.commit.mode === "panel" &&
        host.info().docked && el("panel-dock").dataset.side === "left" """)
    phone.js("result(13,true)")
    phone.wait("landed()")
    assert phone.js("landed().stage[0] === -420 && landed().hero === 1 && inHero()")
    phone.js("restore()")
    assert phone.js("host.info().phase === 'idle' && el('snap-edge').hidden")
    assert phone.js("""rect("panel-dock").left === 0 && inHero() && document.elementFromPoint(...center()) === el("swarm-hit") &&
        rect("panel-status").bottom < rect("swarm-hit").top && editor.value === "draft" """)
    phone.js("""host.apply("overlay",{state:"thinking"}); el("panel-close").click()""")
    assert phone.js("""inHero() &&
        rect("panel-status").bottom < rect("swarm-hit").top &&
        rect("swarm-hit").bottom < rect("panel-feed").top && events.at(-1).event === "panel_request" &&
        events.at(-1).action === "close" && events.at(-1).mode === "overlay" && host.info().docked &&
        document.body.classList.contains("metal-host") &&
        getComputedStyle(el("panel-dock").querySelector("header")).backgroundImage === "none" """)
    phone.js("""host.apply("panel_result",{request_id:events.at(-1).request_id, revision:13, ok:false});
      host.apply("overlay",{state:"ready"})""")
    phone.js("editor.focus()")
    press()
    assert phone.js("""!tick(150,120).keys && host.info().docked && tick(9,150).stage[2] === 0.82 &&
        start.origin.mode === "panel" && center()[0] > 130 && center()[0] < 140 &&
        !host.info().docked && !host.info().zone && el("snap-edge").hidden && tick(140,170,1.05).stage[2] > 0.9 &&
        tick(9,180) && host.info().zone === "left" && rect("snap-edge").width === 360""")
    phone.js("window.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}))")
    assert phone.js("host.info().docked && !panel().keys && editor.value === 'draft' && !host.spatialTick(sample(1,1))")
    press()
    assert phone.js("""tick(400,260) && host.info().phase === "free" && tick(600,110) &&
        drop(600,110).commit.mode === "overlay" && lastDrop.commit.origin === "panel" &&
        lastDrop.commit.gen === gen && !host.info().docked && !host.info().peek && editor.value === "draft" """)
    phone.wait("landed()")
    phone.js("restore(); result(14,true); result(15,false,{},gen-1)")
    assert phone.js("host.info().revision === 15 && !panel().open && !panel().docked")
    press()
    assert phone.js("""drop(930,420).commit.mode === "peek" && lastDrop.commit.revision === 15""")
    phone.wait("landed()")
    phone.js("restore(); result(16,true)")
    press()
    assert phone.js("drop(970,500).commit.event === 'peek_parked' && host.info().peek.cy === 540")
    phone.wait("landed()")
    phone.js("restore()")
    assert not phone.js("errors"), phone.js("errors")

    # WebKit can receive the restore callback before or after its viewport changes.
    def viewport(width, height):
        phone.page.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=2, mobile=False)

    viewport(1680, 963)
    phone.js("""
      host.setPeek({on:false, revision:16});
      const relay = open => {
        const home = [0,24,1], rail = [660,2,0.82];
        start = {dragToken:open ? "opening" : "closing"};
        host.spatialDock({...start, duration:150, from:open ? home : rail, to:open ? rail : home,
          dock:{open,revision:16,width:360,side:"right",monitor:"7",demo:"live"}});
      };
      relay(true);
    """)
    phone.wait("landed()")
    assert phone.js("""landed().stage[0] === 660 && Math.abs(center()[0]-1500) < 0.01 &&
        events.some(e => e.action === "spatial_frame" && e.dragToken === "opening" && e.hero > 0 && e.hero < 1)""")
    phone.js("host.spatialRestored({...start,width:360,height:963})")
    assert phone.js("host.info().phase === 'glide' && Math.abs(center()[0]-1500) < 0.01")
    viewport(360, 963)
    phone.wait("host.info().phase === 'idle' && inHero() && panel().stage[0] === 0")
    viewport(1680, 963)
    phone.js("relay(false)")
    phone.wait("landed()")
    assert phone.js("landed().stage[1] === 24 && center()[1] === 134 && !host.info().docked")
    viewport(560, 340)
    phone.wait("center()[1] === 110")
    phone.js("restore()")
    assert phone.js("panel().hits[0][0] === 190 && document.elementFromPoint(...center()) === el('swarm-hit')")

    # Hold the springs still across three rasterizations. Only the middle frame may differ.
    pixels = """(() => {
      const dust = document.getElementById("dust"), gl = RookPresence.stats.gl && dust.getContext("webgl2");
      let ms = 100;
      performance.now = () => ms;
      function frame() {
        RookPresence.setPeek(null);
        if (!gl) return dust.getContext("2d").getImageData(0,0,dust.width,dust.height).data;
        const rgb = new Uint8Array(dust.width * dust.height * 4);
        gl.readPixels(0,0,dust.width,dust.height,gl.RGBA,gl.UNSIGNED_BYTE,rgb);
        return rgb;
      }
      try {
        const before = frame();
        RookPresence.sendCommand({cmd:"shimmer"});
        ms += 200;
        const during = frame();
        ms += 200;
        const after = frame();
        return before.some(v => v > 0) && before.some((v,i) => v !== during[i]) &&
          before.every((v,i) => v === after[i]) && (!gl || gl.getError() === gl.NO_ERROR);
      } finally { delete performance.now; }
    })()"""
    phone.js("host.setPeek({on:false, revision:16}); RookPresence._metalFailed()")
    phone.wait("RookPresence.stats.gl && RookPresence.stats.frames > 2")
    assert phone.js(pixels), "The WebGL shimmer must change the icon for 400 ms only."
    phone.js('host.setPanelDock({revision:17, open:true, width:360, monitor:"7"})')
    assert phone.js('getComputedStyle(el("panel-dock").querySelector("header")).backgroundImage.startsWith("radial-gradient")')
    phone.page.call("Emulation.setDeviceMetricsOverride", width=360, height=963, deviceScaleFactor=1, mobile=False)
    phone.wait("panel().stage[0] === 0 && inHero() && document.elementFromPoint(...center()) === el('swarm-hit')")
    phone.page.call("Emulation.setEmulatedMedia", features=[
        {"name": "prefers-reduced-motion", "value": "reduce"}, {"name": "prefers-color-scheme", "value": "light"}])
    phone.page.call("Page.addScriptToEvaluateOnNewDocument", source="window.rookCheckPresence = 'quiet'")
    phone.page.call("Page.navigate", url=base + "presence")
    phone.wait("window.rookPresenceHost?.info().connected && !RookPresence.stats.metal && !RookPresence.stats.gl")
    assert phone.js(pixels), "The 2D reduced-motion pulse must preserve the icon after 400 ms."
    assert not phone.js("errors"), phone.js("errors")


def outbox(phone, base, items):
    """Leave requests in the outbox from a page with no app on it, so no running app can write over them first."""
    phone.page.call("Page.navigate", url=base + "no-app-here")
    phone.wait("document.readyState === 'complete' && typeof app === 'undefined'")
    phone.js(f"localStorage.setItem('rook.outbox', JSON.stringify({items}))")


def turn_of(turn, selector=""):
    return f"article[data-turn={json.dumps(turn)}] {selector}".strip()


def texts(selector):
    return f"[...document.querySelectorAll({json.dumps(selector)})].map((e) => e.textContent)"


def live(hook, event, **data):
    hook({"do": "emit", "kind": event, "live": True, "data": dict(data, live=True)})


def check_live(phone, base, hook):
    """Version 2: the trail of what Rook does, its fold, drafts, stop, and a mid-turn attach."""
    # Stop: the turn still running from the reopen case offers Stop in the send control's place, and stops it.
    turn = phone.js("app.exchanges.find((x) => x.text === 'Take your time.').turn")
    phone.wait("!document.getElementById('ask-stop').hidden && document.getElementById('ask-send').hidden",
               why="A running turn did not offer Stop.")
    phone.js("document.getElementById('ask-stop').click()")
    phone.wait(f"{text_of(turn_of(turn, '.turn-note'))} === 'Rook stopped before it answered.'", timeout=10)
    phone.wait("document.getElementById('ask-stop').hidden && !document.getElementById('ask-send').hidden")
    sent = hook({"do": "record"})["stop_commands"][-1]
    assert (sent["kind"], sent["turn"]) == ("stop", turn) and sent["id"], sent

    # A stale stop removes the control quietly: no line, no error.
    hook({"do": "emit", "kind": "request", "data": {"turn": "t-ghost", "state": "working", "text": "A turn that ended.",
                                                    "at": time.time()}})
    phone.wait("document.getElementById('ask-stop').dataset.turn === 't-ghost'")
    phone.js("document.getElementById('ask-stop').click()")
    phone.wait("document.getElementById('ask-stop').hidden")
    assert phone.js("document.getElementById('card-note').hidden")
    assert phone.js(f"document.querySelector({json.dumps(turn_of('t-ghost', '.turn-error'))}) === null")
    hook({"do": "emit", "kind": "request", "data": {"turn": "t-ghost", "state": "closed", "answer": "It had ended."}})

    # A scripted turn: four steps in order with their icons and details; the tool call clears the draft before it.
    hook({"do": "set", "answer_delay": 2.0, "hold": True})
    phone.type_and_send("Show me the steps.")
    phone.wait("app.exchanges.some((x) => x.text === 'Show me the steps.' && x.turn)")
    turn = phone.js("app.exchanges.find((x) => x.text === 'Show me the steps.').turn")
    phone.wait(f"document.querySelectorAll({json.dumps(turn_of(turn, '.step'))}).length === 4", timeout=10)
    labels = phone.js(texts(turn_of(turn, ".step-label")))
    assert labels == [s["label"] for s in standin.STEPS], labels
    icons = phone.js(f"[...document.querySelectorAll({json.dumps(turn_of(turn, '.step use'))})]"
                     ".map((u) => u.getAttribute('href'))")
    assert icons == ["#i-thinking", "#i-reading", "#i-running", "#i-sending"], icons
    assert phone.js(texts(turn_of(turn, ".step-detail"))) == ["phone/app.js", "scripts/capped python3 phone/check.py",
                                                             "Rook build (Opus)"]
    assert phone.js(f"document.querySelector({json.dumps(turn_of(turn, '.draft'))}) === null"), "A tool call left a draft."
    assert phone.js(f"document.querySelectorAll({json.dumps(turn_of(turn, '.step-now'))}).length") == 1
    assert phone.js(text_of("#presence-label")) == "Sending to a thread", phone.js(text_of("#presence-label"))

    # A phone that attaches mid-turn shows the snapshot's activity at once.
    phone.go(base)
    phone.wait(f"document.querySelectorAll({json.dumps(turn_of(turn, '.step'))}).length === 4",
               why="A mid-turn attach did not show the turn's activity.")

    # The answer folds the trail into one line, which opens again and stays open through a redraw.
    hook({"do": "set", "hold": False})
    phone.wait(f"{text_of(turn_of(turn, '.answer:not(.draft)'))}.includes('You asked: Show me the steps.')", timeout=10)
    said = phone.js(text_of(turn_of(turn, ".trail-said")))
    assert said == "Rook read, ran one command and sent one message.", said
    assert phone.js(f"document.querySelector({json.dumps(turn_of(turn, 'details.trail'))}).open") is False
    assert phone.js(f"document.querySelector({json.dumps(turn_of(turn, '.step'))}).checkVisibility()") is False
    phone.js(f"document.querySelector({json.dumps(turn_of(turn, '.trail summary'))}).click()")
    phone.wait(f"document.querySelector({json.dumps(turn_of(turn, 'details.trail'))}).open")
    live(hook, "state", state="thinking")
    live(hook, "state", state="resting")
    time.sleep(0.3)
    assert phone.js(f"document.querySelector({json.dumps(turn_of(turn, 'details.trail'))}).open"), "A redraw closed the fold."
    assert phone.js(f"document.querySelector({json.dumps(turn_of(turn, '.step'))}).checkVisibility()") is True

    # Drafts: shown in the answer's place, replaced whole, cleared by a tool call, replaced for good by the answer.
    hook({"do": "emit", "kind": "request", "data": {"turn": "t-draft", "state": "working", "text": "Write it out.",
                                                    "at": time.time()}})
    draft = turn_of("t-draft", ".answer.draft")
    live(hook, "draft", turn="t-draft", text="The first words")
    phone.wait(f"{text_of(draft)} === 'The first words' && document.querySelector({json.dumps(draft + ' .draft-grain')}) !== null")
    live(hook, "draft", turn="t-draft", text="The first words and then more")
    phone.wait(f"{text_of(draft)} === 'The first words and then more'")
    assert phone.js(f"document.querySelectorAll({json.dumps(draft)}).length") == 1
    live(hook, "activity", turn="t-draft", kind="searching", label="Searching the web.", icon="zeppelin",
         detail='<img src=x onerror="window.pwned = 3"> and <b>bold</b>')
    phone.wait(f"document.querySelector({json.dumps(draft)}) === null", why="A tool call did not clear the draft.")
    assert phone.js(f"document.querySelector({json.dumps(turn_of('t-draft', '.step use'))}).getAttribute('href')") == "#i-dot"
    assert phone.js(text_of(turn_of("t-draft", ".step-detail"))) == '<img src=x onerror="window.pwned = 3"> and <b>bold</b>'
    assert phone.js("document.querySelector('#talk img, #talk b') === null && window.pwned === undefined")
    live(hook, "activity", turn="t-draft", kind="hovering", label="Doing something new.")
    phone.wait(f"document.querySelectorAll({json.dumps(turn_of('t-draft', '.step use'))})[1]?.getAttribute('href') === '#i-dot'")

    # No scroll jump: when the owner has scrolled down to older exchanges, the newest draft growing above them leaves
    # what they read where it is.
    older = json.dumps(turn_of("t-101", ".ask"))
    phone.js(f"document.querySelector({older}).scrollIntoView({{block: 'center'}})")
    time.sleep(0.2)
    before = phone.js(f"document.querySelector({older}).getBoundingClientRect().top")
    for words in ("Now the draft", "Now the draft grows\n\nby a paragraph", "Now the draft grows\n\nby a paragraph\n\nand one more"):
        live(hook, "draft", turn="t-draft", text=words)
        phone.wait(f"{text_of(draft)}.endsWith({json.dumps(words.split(chr(10))[-1])})")
    after = phone.js(f"document.querySelector({older}).getBoundingClientRect().top")
    assert abs(after - before) < 2, f"A draft moved what the owner was reading by {after - before} px."
    phone.js("document.getElementById('talk').scrollTop = 0")

    hook({"do": "emit", "kind": "request", "data": {"turn": "t-draft", "state": "answered", "answer": "The final words."}})
    phone.wait(f"{text_of(turn_of('t-draft', '.answer:not(.draft)'))} === 'The final words.'")
    live(hook, "draft", turn="t-draft", text="A late draft")
    time.sleep(0.3)
    assert phone.js(f"document.querySelector({json.dumps(draft)}) === null"), "A late draft covered the answer."
    assert phone.js(text_of(turn_of("t-draft", ".trail-said"))) == "Rook searched and used one tool."


def png(path, width, height):
    """A plain RGB PNG of a gradient, written with the standard library."""
    import zlib
    row = b"\0" + bytes(v for x in range(width) for v in (x * 255 // width, 120, 200 - x * 200 // width))
    chunk = lambda tag, data: (struct.pack(">I", len(data)) + tag + data
                               + struct.pack(">I", zlib.crc32(tag + data)))
    Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
                           + chunk(b"IDAT", zlib.compress(row * height, 6)) + chunk(b"IEND", b""))


# A JPEG made in the page, its EXIF saying the camera was turned a quarter (Orientation 6): drawn upright it is tall.
TURNED_JPEG = """(async () => {
  const c = document.createElement('canvas'); c.width = 400; c.height = 200;
  const g = c.getContext('2d'); g.fillStyle = '#c80'; g.fillRect(0, 0, 400, 200);
  const jpeg = new Uint8Array(await (await new Promise((d) => c.toBlob(d, 'image/jpeg', 0.9))).arrayBuffer());
  const exif = [0xFF, 0xE1, 0x00, 0x22, 0x45, 0x78, 0x69, 0x66, 0x00, 0x00, 0x4D, 0x4D, 0x00, 0x2A, 0x00, 0x00, 0x00,
                0x08, 0x00, 0x01, 0x01, 0x12, 0x00, 0x03, 0x00, 0x00, 0x00, 0x01, 0x00, 0x06, 0x00, 0x00, 0x00, 0x00,
                0x00, 0x00];
  const out = new Uint8Array(jpeg.length + exif.length);
  out.set(jpeg.subarray(0, 2)); out.set(exif, 2); out.set(jpeg.subarray(2), 2 + exif.length);
  await addPhotos([new File([out], 'turned.jpg', { type: 'image/jpeg' })]);
  return [photos.tray.at(-1).width, photos.tray.at(-1).height];
})()"""


def check_images(phone, base, hook, scratch):
    """Version 4: photos go with a request, typed or spoken; the tray, its limits, and the stand-in's /image rules."""
    wide, small, words = (Path(scratch) / name for name in ("wide.png", "small.png", "notes.txt"))
    png(wide, 2400, 1800)
    png(small, 300, 200)
    words.write_text("Not a photo.")
    tray = "document.querySelectorAll('#photos .photo:not(.photo-busy)').length"
    attach = "document.getElementById('attach')"
    presence_note = "document.getElementById('presence-note').textContent"
    first_answer = "article.turn:first-of-type .answer:not(.draft)"
    hook({"do": "set", "answer_delay": 0.6, "hold": False})

    # Below protocol 4 there is no attach control; from 4 there is, in the field.
    hook({"do": "set", "protocol": 3})
    phone.go(base)
    phone.wait("app.connected && app.protocol === 3")
    assert phone.js(f"{attach}.hidden"), "Protocol 3 offered photos."
    hook({"do": "set", "protocol": 4})
    phone.go(base)
    phone.wait(f"app.connected && !{attach}.hidden", why="Protocol 4 did not offer photos.")
    assert phone.js(f"{attach}.closest('.composer') !== null && {attach}.getAttribute('aria-label')") == "Attach a photo"

    # Two photos and typed words: the wide one is drawn again at 1600 px, both as JPEG. Each uploads under the
    # request's command id with its label, then the request goes, and its turn looks at two images.
    phone.files("#attach-file", [wide, small])
    phone.wait(f"{tray} === 2 && photos.busy === 0", why="Two photos did not reach the tray.")
    assert phone.js("photos.tray.map((p) => [p.width, p.height, p.blob.type])") == [
        [1600, 1200, "image/jpeg"], [300, 200, "image/jpeg"]], phone.js("photos.tray.map((p) => [p.width, p.height])")
    assert phone.js(f"{attach}.getAttribute('aria-label')") == "Attach a photo, two photos attached"
    assert phone.js("[...document.querySelectorAll('#photos .photo-remove')].map((b) => b.getAttribute('aria-label'))") \
        == ["Remove photo 1 of 2", "Remove photo 2 of 2"]
    assert phone.js("document.querySelector('#photos img') === null"), "A preview is an image the page policy refuses."
    uploads = len(hook({"do": "record"})["image_uploads"])
    phone.type_and_send("What is in these?")
    phone.wait(f"{tray} === 0 && document.getElementById('photos').hidden", why="Sending did not take the tray.")
    phone.wait(f"{text_of(first_answer)}.includes('What is in these?')", timeout=10)
    record = hook({"do": "record"})
    command = record["command_ids"][-1]
    sent = [(u["command"], u["type"], u["label"], u["status"]) for u in record["image_uploads"][uploads:]]
    assert sent == [(command, "image/jpeg", "a photo", 200)] * 2, sent
    assert record["image_claims"][-1] == [command, 2], record["image_claims"]
    turn = phone.js(f"app.exchanges.find((x) => x.cmd === {json.dumps(command)}).turn")
    assert phone.js(texts(turn_of(turn, ".step-label")))[0] == "Looking at 2 images."
    assert phone.js(text_of(turn_of(turn, ".step-detail"))) == "a photo, a photo"
    assert phone.js(text_of(turn_of(turn, ".ask-meta"))).endswith("This phone · two photos")

    # A photo turned in the camera is drawn upright: its EXIF orientation applies.
    assert phone.js(TURNED_JPEG) == [200, 400], "A turned photo was not drawn upright."

    # Removal before sending: of three, the middle one goes, the focus stays in the tray, and only two are sent.
    phone.files("#attach-file", [small])
    phone.wait(f"{tray} === 2 && photos.busy === 0")
    phone.files("#attach-file", [wide])
    phone.wait(f"{tray} === 3 && photos.busy === 0")
    kept = phone.js("[photos.tray[0].blob.size, photos.tray[2].blob.size]")
    phone.js("document.querySelectorAll('#photos .photo-remove')[1].focus()")
    phone.js("document.activeElement.click()")
    phone.wait(f"{tray} === 2")
    assert phone.js("document.activeElement.getAttribute('aria-label')") == "Remove photo 2 of 2", \
        "Removing a photo lost the focus."
    assert phone.js("[photos.tray[0].blob.size, photos.tray[1].blob.size]") == kept

    # Two photos and a recording: they go before the recording, under its command id, and its turn looks at them.
    uploads = len(hook({"do": "record"})["image_uploads"])
    phone.js("document.getElementById('presence').click()")
    phone.wait("voice.phase === 'recording'", why="A tap did not start a recording.")
    time.sleep(1.2)
    phone.js("document.getElementById('presence').click()")
    phone.wait(f"{tray} === 0")
    phone.wait(f"{text_of('article.turn:first-of-type .ask')} === {json.dumps(standin.HEARD)}", timeout=10)
    phone.wait("voice.pending === null && voice.phase === 'idle'", timeout=10)
    record = hook({"do": "record"})
    command = record["audio_uploads"][-1][0]
    sent = [(u["command"], u["size"], u["status"]) for u in record["image_uploads"][uploads:]]
    assert sent == [(command, kept[0], 200), (command, kept[1], 200)], (sent, kept)
    assert record["image_claims"][-1] == [command, 2], record["image_claims"]
    turn = phone.js(f"app.exchanges.find((x) => x.cmd === {json.dumps(command)}).turn")
    phone.wait(f"{texts(turn_of(turn, '.step-label'))}[0] === 'Looking at 2 images.'", timeout=10)
    assert phone.js(text_of(turn_of(turn, ".ask-meta"))).endswith("Spoken on this phone · two photos")
    phone.wait(f"{text_of(turn_of(turn, '.answer:not(.draft)'))} !== ''", timeout=10)
    phone.js("stopSpeech()")

    # No count of photos is Rook's to set: five picked are five in the tray, and the page still fits the phone.
    phone.files("#attach-file", [small, wide, small, wide, small])
    phone.wait(f"{tray} === 5 && photos.busy === 0")
    assert phone.js("document.documentElement.scrollWidth <= 390"), "Five photos make the page scroll sideways."
    for _ in range(5):  # Removing them all leaves the focus on the attach control.
        phone.js("document.querySelector('#photos .photo-remove').click()")
    phone.wait(f"{tray} === 0 && document.getElementById('photos').hidden && document.activeElement === {attach}")

    # The stand-in's rules: five images for one request are five; the same bytes again are the same image.
    phone.js("window.testJpeg = new Promise((done) => { const c = document.createElement('canvas'); "
             "c.width = c.height = 8; c.toBlob(done, 'image/jpeg'); })")
    jpeg = lambda n: f"new Blob([await testJpeg, new Uint8Array([{n}])])"
    head = lambda command, **more: dict({"Content-Type": "image/jpeg", "X-Rook-Command": command,
                                         "X-Rook-Image-Label": "a photo"}, **more)
    answers = [phone.post("/image", jpeg(n), head("five-images")) for n in range(5)]
    assert [a[0] for a in answers] == [200] * 5 and all(a[1]["ok"] and a[1]["image"] for a in answers), answers
    again = phone.post("/image", jpeg(0), head("five-images"))
    assert again == [200, answers[0][1]], again
    assert hook({"do": "record"})["held_images"]["five-images"] == 5

    # A file that is not a photo is left out with one sentence; the stand-in refuses a body that is not its type.
    phone.files("#attach-file", [words])
    phone.wait(f"{presence_note}.includes('not a photo')", why="A file that is not a photo was not refused.")
    assert phone.js(tray) == 0
    assert phone.post("/image", jpeg(0), head("wrong-type", **{"Content-Type": "image/png"}))[0] == 415
    assert phone.post("/image", "'just words'", head("wrong-type", **{"Content-Type": "text/plain"}))[0] == 415
    assert phone.post("/image", jpeg(0), head("wrong-type", **{"X-Rook-Image-Label": "a\tb"}))[0] == 400
    assert phone.post("/image", jpeg(0), {"Content-Type": "image/jpeg"})[0] == 400

    # Too large: a photo that will not fit even made smaller is left out; the stand-in refuses over 4 MB; and a photo
    # Rook refuses at send ends its request with Rook's sentence, and the request is never sent.
    phone.js("photos.maxBytes = 2000")
    phone.files("#attach-file", [wide])
    phone.wait(f"{presence_note}.includes('too large to send')", why="A photo too large to send was not refused.")
    assert phone.js(tray) == 0
    phone.js("photos.maxBytes = 4 * 1024 * 1024")
    big = "new Blob([new Uint8Array([0xFF, 0xD8, 0xFF]), new Uint8Array(4 * 1024 * 1024)])"
    assert phone.post("/image", big, head("too-large"))[0] == 413
    hook({"do": "set", "refuse_next_image": "The image is larger than 4 MB."})
    phone.files("#attach-file", [small])
    phone.wait(f"{tray} === 1 && photos.busy === 0")
    asked = len(hook({"do": "record"})["command_ids"])
    phone.type_and_send("Can you see this one?")
    phone.wait(f"{text_of('article.turn:first-of-type .turn-error')} === "
               "'Rook did not take this request. The image is larger than 4 MB.'", timeout=10,
               why="A refused photo did not end its request with Rook's sentence.")
    assert len(hook({"do": "record"})["command_ids"]) == asked, "A request went without its refused photo."
    assert phone.js("JSON.parse(localStorage.getItem('rook.outbox')).length") == 0

    # A photo whose answer is lost is sent again with the same command id; Rook holds it once, and the request runs.
    hook({"do": "set", "drop_next_image": True})
    phone.files("#attach-file", [small])
    phone.wait(f"{tray} === 1 && photos.busy === 0")
    uploads = len(hook({"do": "record"})["image_uploads"])
    phone.type_and_send("Retry the photo.")
    phone.wait(f"{text_of(first_answer)}.includes('Retry the photo.')", timeout=15)
    record = hook({"do": "record"})
    command = record["command_ids"][-1]
    assert [u["command"] for u in record["image_uploads"][uploads:]] == [command, command]
    assert record["image_claims"][-1] == [command, 1], record["image_claims"]

    # Rook lost the photo after it took it, as in a restart: it refuses the request, which names one photo, so the
    # app sends the photo again and then the request, and the turn looks at it (ImageAttach model).
    hook({"do": "set", "lose_next_images": True})
    phone.files("#attach-file", [small])
    phone.wait(f"{tray} === 1 && photos.busy === 0")
    uploads = len(hook({"do": "record"})["image_uploads"])
    phone.type_and_send("After a restart?")
    phone.wait(f"{text_of(first_answer)}.includes('After a restart?')", timeout=15,
               why="A request whose photo Rook lost never ran with it.")
    record = hook({"do": "record"})
    command = record["command_ids"][-1]
    assert [u["command"] for u in record["image_uploads"][uploads:]] == [command, command], record["image_uploads"]
    assert record["image_claims"][-1] == [command, 1], record["image_claims"]

    # A reload drops the photos, and says so: a request that had photos is not sent, and the tray's are gone.
    outbox(phone, base, "[{id: 'with-photos-1', text: 'Look at this.', at: Date.now() / 1000, images: 2}]")
    phone.js("localStorage.setItem('rook.tray', '3')")
    phone.go(base)
    phone.wait("[...document.querySelectorAll('.turn-error')].some((e) => e.textContent === 'Not sent: its photos "
               "were dropped when the page reloaded. Attach them and send it again.')",
               why="A request whose photos a reload dropped did not say so.")
    phone.wait(f"app.connected && {presence_note}.includes('photos you attached were dropped')")
    time.sleep(0.5)
    assert "with-photos-1" not in hook({"do": "record"})["command_ids"]
    assert phone.js("JSON.parse(localStorage.getItem('rook.outbox')).length") == 0
    assert phone.js(tray) == 0 and phone.js("localStorage.getItem('rook.tray')") == "0"

    # The stand-in's surface command: stored with the abilities it knows, refused without a proper token, removed.
    surface = lambda body: phone.post("/command", json.dumps(json.dumps(body)), {"Content-Type": "application/json"})
    token = "t" * 40
    assert surface({"id": "surf-1", "kind": "surface", "port": 47330, "token": token,
                    "abilities": ["window", "capture", "hover"]}) == [200, {"ok": True}]
    stored = hook({"do": "record"})["surfaces"]
    assert [(s["port"], s["abilities"], s["token"]) for s in stored] == [(47330, ["window", "capture"], token)], stored
    assert surface({"id": "surf-2", "kind": "surface", "port": 47330, "token": "short"})[0] == 400
    assert surface({"id": "surf-3", "kind": "surface", "port": 0, "token": token})[0] == 400
    assert surface({"id": "surf-4", "kind": "surface", "port": None}) == [200, {"ok": True}]
    assert hook({"do": "record"})["surfaces"] == []


def check_voice(phone, base, hook):
    """Version 3: the presence from the desktop's forms, tap to talk and tap to send, Rook's voice on the phone."""
    phone.go(base)
    phone.wait("app.connected && RookPresence.forms().length > 0", why="The presence did not load its forms.")
    assert not phone.js("RookPresence.stats.gl"), "The check's presence is not the quiet one."
    forms = set(phone.js("RookPresence.forms()"))
    assert {"loop", "helix", "rows", "lattice", "rook", "sphere", "question", "sink", "prompt2_c", "read7_a",
            "git4_d"} <= forms, forms
    hook({"do": "set", "answer_delay": 0.6, "tone_seconds": 0.35, "hold": False})

    # Every form a mood or an activity can take draws in the quiet mode: the grains reach the canvas.
    phone.js("window.keptRender = renderPresence; renderPresence = () => {}")  # The check drives the presence.
    lit = ("(() => { const c = document.getElementById('dust'); const d = c.getContext('2d')"
           ".getImageData(0, 0, c.width, c.height).data; let n = 0; for (let i = 3; i < d.length; i += 4) "
           "n += d[i] > 0; return n; })()")
    moods = [("resting", None, "loop"), ("listening", None, "helix"), ("resting", None, "loop"),
             ("listening", None, "helix"), ("transcribing", None, "rows"), ("speaking", None, "sphere"),
             ("waiting", None, "question"), ("error", None, "sink"), ("thinking", "sending", "breath"),
             ("thinking", "reading", "read7_a"), ("thinking", "launching", "send_genesis")]
    moods += [("thinking", kind, None) for kind in ("reading", "searching", "running", "editing", "launching",
                                                     "waiting", "showing", "drawing", "timing", "game", "tool")]
    for mood, kind, form in moods:
        phone.js(f"RookPresence.set({json.dumps(mood)}, {json.dumps(kind)}, {json.dumps(kind and 'line')})")
        shape = f"=== {json.dumps(form)}" if form else "!== 'lattice' && RookPresence.form() !== 'rook'"
        phone.wait(f"RookPresence.form() {shape}", why=f"{mood} {kind} did not take its form.")
        time.sleep(0.6)  # The grains have flown: a form that cannot be drawn leaves the canvas empty.
        assert phone.js(lit) > 40, f"The {phone.js('RookPresence.form()')} form drew nothing."

    # The speaking globe moves as the desk's does: a wave for each syllable of Rook's voice. With no level on the
    # phone (the desk speaks) a stand-in rhythm drives it; a level played here drives it, and silence stills it.
    phone.js("RookPresence.set('speaking')")
    phone.wait("RookPresence.form() === 'sphere'")
    phone.wait("RookPresence.waves() > 0", timeout=4, why="The speaking globe made no waves without a level.")
    phone.js("window.saying = setInterval(() => RookPresence.setSpeech(0), 50)")
    phone.wait("RookPresence.waves() === 0", timeout=4, why="Silence on the phone did not still the globe.")
    phone.js("clearInterval(saying); window.saying = setInterval(() => "
             "RookPresence.setSpeech(Math.sin(performance.now() / 40) > 0 ? 0.8 : 0), 50)")
    phone.wait("RookPresence.waves() > 0", timeout=4, why="Rook's level on the phone made no waves.")
    phone.js("clearInterval(saying)")
    phone.js("RookPresence.set('resting'); renderPresence = keptRender; renderPresence()")

    # The right form for each state: resting is the loop, a desk turn's thinking the rook, a card the question.
    phone.wait("RookPresence.form() === 'loop'", timeout=15, why="Resting is not the loop.")
    assert phone.js(text_of("#presence-label")) == ""
    live(hook, "state", state="thinking")
    phone.wait("RookPresence.form() === 'rook' && document.getElementById('presence-label').textContent === 'Thinking'")
    hook({"do": "open_card", "card": {"id": "card-v", "turn": "t-101", "tool": "Bash", "question": "ls", "options": []}})
    phone.wait("RookPresence.form() === 'question'")
    hook({"do": "close_card", "id": "card-v"})
    live(hook, "state", state="resting")
    phone.wait("RookPresence.form() === 'loop'")

    # At rest the presence draws at a low rate, and nothing at all while the page is hidden.
    time.sleep(3.5)
    frames = phone.js("RookPresence.stats.frames")
    time.sleep(1.0)
    rate = phone.js("RookPresence.stats.frames") - frames
    assert rate <= 24, f"The resting presence drew {rate} frames in a second."
    phone.js("""(() => { window.rafAsked = 0; const ask = window.requestAnimationFrame.bind(window);
                window.requestAnimationFrame = (f) => { window.rafAsked += 1; return ask(f); };
                Object.defineProperty(document, 'hidden', { value: true, configurable: true });
                document.dispatchEvent(new Event('visibilitychange')); })()""")
    frames = phone.js("RookPresence.stats.frames")
    time.sleep(1.0)
    assert phone.js("window.rafAsked") == 0 and phone.js("RookPresence.stats.frames") == frames, "A hidden page drew."
    assert phone.js("RookPresence.stats.running") is False
    phone.js("delete document.hidden; document.dispatchEvent(new Event('visibilitychange'))")
    phone.wait("RookPresence.stats.running")

    # A tap starts a recording: the ring, LISTENING. A second tap sends it with its type and its command id.
    uploads = len(hook({"do": "record"})["audio_uploads"])
    phone.js("document.getElementById('presence').click()")
    phone.wait("voice.phase === 'recording'", why="A tap did not start a recording.")
    phone.wait("RookPresence.form() === 'helix' && document.getElementById('presence-label').textContent === 'Listening'")
    time.sleep(1.2)
    phone.js("document.getElementById('presence').click()")
    phone.wait(f"{text_of('article.turn:first-of-type .ask')} === {json.dumps(standin.HEARD)}", timeout=10)
    command, kind, size = hook({"do": "record"})["audio_uploads"][uploads]
    assert kind.startswith("audio/webm") and size > 0, (kind, size)
    turn = phone.js(f"app.exchanges.find((x) => x.cmd === {json.dumps(command)}).turn")
    assert turn and phone.js(text_of(turn_of(turn, ".ask-meta"))).endswith("Spoken on this phone")

    # Its answer is spoken: the pieces play in order, one at a time, and the presence is the sphere while they do.
    phone.js("""(() => { window.mostPlaying = 0; window.overlapWatch = setInterval(() => {
                const now = voice.els.filter((e) => !e.paused).length; window.mostPlaying = Math.max(window.mostPlaying, now);
                }, 10); })()""")
    phone.wait(f"voice.played.length >= 3 && voice.played.at(-1) === {json.dumps(turn + '-2')}", timeout=15,
               why="The spoken answer did not play through.")
    assert phone.js("voice.played.slice(-3)") == [f"{turn}-0", f"{turn}-1", f"{turn}-2"]
    assert phone.js("window.mostPlaying") == 1, "Two pieces played at once."
    phone.js("clearInterval(window.overlapWatch)")

    # A recording in state hearing shows as in flight and keeps the presence on its transcribing form.
    hook({"do": "emit", "kind": "request", "data": {"turn": "t-hear", "state": "hearing", "text": "",
                                                    "source": "spoken", "client": "dev-phone", "at": time.time()}})
    phone.wait(f"{text_of(turn_of('t-hear', '.pending'))} === 'Transcribing' && RookPresence.form() === 'rows' && "
               "document.getElementById('shell').dataset.mood === 'transcribing'",
               why="A hearing recording did not show as in flight on the transcribing form.")
    hook({"do": "emit", "kind": "request", "data": {"turn": "t-hear", "state": "empty"}})
    phone.wait(f"document.querySelector({json.dumps(turn_of('t-hear'))}) === null && RookPresence.form() === 'loop'")

    # A speech piece plays only for this device's id, and never for a turn older than the newest turn.
    played_before = len(phone.js("voice.played"))
    valid_clip = f"{turn}-0"
    now = time.time()
    hook({"do": "emit", "kind": "request", "data": {"turn": "t-sp-old", "state": "answered", "text": "Old.",
                                                    "answer": "Old answer.", "at": now - 0.05}})
    hook({"do": "emit", "kind": "request", "data": {"turn": "t-sp-new", "state": "answered", "text": "New.",
                                                    "answer": "New answer.", "at": now}})
    phone.wait("app.exchanges.some((x) => x.turn === 't-sp-new')")
    live(hook, "speech", turn="t-sp-new", index=0, id=valid_clip, text="Other phone.", device="dev-other")
    live(hook, "speech", turn="t-sp-new", index=0, id=valid_clip, text="No device.")
    live(hook, "speech", turn="t-sp-old", index=0, id=valid_clip, text="Older turn.", device="dev-phone")
    time.sleep(0.4)
    assert len(phone.js("voice.played")) == played_before and not phone.js("voice.playing"), "Wrong device or old turn played."
    # Switching to a newer turn never switches back when a late piece for the superseded turn arrives.
    live(hook, "speech", turn="t-sp-new", index=0, id=valid_clip, text="New turn.", device="dev-phone")
    phone.wait(f"voice.played.length === {played_before + 1}")
    live(hook, "speech", turn="t-sp-newer", index=0, id=f"{turn}-1", text="Even newer.", device="dev-phone")
    phone.wait(f"voice.played.length === {played_before + 2} && voice.queue?.turn === 't-sp-newer'")
    live(hook, "speech", turn="t-sp-new", index=1, id=f"{turn}-2", text="Late from old.", device="dev-phone")
    time.sleep(0.4)
    assert phone.js("voice.played.length") == played_before + 2 and phone.js("voice.queue?.turn") == "t-sp-newer"
    phone.js("stopSpeech(false)")

    # A typed request with "answer aloud" carries voice; a tap while Rook speaks stops it at once and records.
    hook({"do": "set", "tone_seconds": 20})
    phone.js("document.getElementById('ask-voice').click()")
    assert phone.js("document.getElementById('ask-voice').getAttribute('aria-pressed')") == "true"
    phone.type_and_send("Read me the plan.")
    phone.wait("voice.playing", timeout=15)
    assert hook({"do": "record"})["ask_voice"][-1] is True
    phone.wait("RookPresence.form() === 'sphere'")
    phone.js("document.getElementById('presence').click()")
    phone.wait("voice.phase === 'recording' && voice.els.every((e) => e.paused) && !voice.playing",
               why="A tap while Rook spoke did not stop it and record.")
    phone.js("document.getElementById('ask-voice').click()")
    hook({"do": "set", "tone_seconds": 0.35, "empty_next_audio": True})

    # A recording with no words in it: no exchange, one quiet line.
    time.sleep(0.8)
    count = phone.js("app.exchanges.length")
    phone.js("document.getElementById('presence').click()")
    phone.wait("!document.getElementById('presence-note').hidden && "
               "document.getElementById('presence-note').textContent.includes('heard no words')", timeout=10)
    phone.wait(f"app.exchanges.length === {count}")

    # A recording whose transcription failed says so clearly instead of "heard no words".
    hook({"do": "emit", "kind": "request", "data": {"turn": "t-fail-aud", "state": "hearing", "text": "",
                                                    "source": "spoken", "client": "dev-phone", "at": time.time()}})
    phone.wait(f"document.querySelector({json.dumps(turn_of('t-fail-aud'))}) !== null")
    hook({"do": "emit", "kind": "request", "data": {"turn": "t-fail-aud", "state": "empty", "reason": "failed"}})
    phone.wait(f"document.querySelector({json.dumps(turn_of('t-fail-aud'))}) === null && "
               "document.getElementById('presence-note').textContent.includes('did not go through')",
               why="A failed recording did not show the retry message.")

    # A 429 while still hearing the last recording shows a calm line, then succeeds on retry.
    hook({"do": "set", "busy_next_audio": True})
    phone.js("document.getElementById('presence').click()")
    phone.wait("voice.phase === 'recording'")
    time.sleep(0.8)
    phone.js("document.getElementById('presence').click()")
    phone.wait("document.getElementById('presence-note').textContent.includes('still hearing')", timeout=8,
               why="A 429 upload did not show the still-hearing line.")
    phone.wait("voice.pending === null && voice.phase === 'idle'", timeout=15)

    # An upload whose answer is lost is sent again with the same command id, and runs once.
    hook({"do": "set", "drop_next_audio": True})
    before = hook({"do": "record"})
    phone.js("document.getElementById('presence').click()")
    phone.wait("voice.phase === 'recording'")
    time.sleep(0.8)
    phone.js("document.getElementById('presence').click()")
    phone.wait("voice.pending === null && voice.phase === 'idle'", timeout=15)
    after = hook({"do": "record"})
    retried = after["audio_uploads"][len(before["audio_uploads"]):]
    assert len(retried) == 2 and retried[0][0] == retried[1][0], retried
    assert len(after["turns"]) == len(before["turns"]) + 1, "The retried recording ran twice."

    # A recording that runs to its limit ends itself and is sent.
    phone.js("voice.maxSeconds = 1")
    phone.js("document.getElementById('presence').click()")
    phone.wait("voice.phase === 'uploading' || voice.phase === 'idle'", timeout=5, why="A long recording did not end.")
    phone.wait("document.getElementById('presence-note').textContent.includes('five minutes')")
    phone.js("voice.maxSeconds = RECORD_MAX_SECONDS")

    # A refused microphone: one plain sentence, and typing still works.
    phone.js("navigator.mediaDevices.getUserMedia = () => Promise.reject(new DOMException('No.', 'NotAllowedError'))")
    phone.js("document.getElementById('presence').click()")
    phone.wait("document.getElementById('presence-note').textContent.includes('cannot use the microphone')")
    assert phone.js("voice.phase") == "idle" and phone.js("document.getElementById('ask-text').disabled") is False


def check_collapse(phone, base, hook, voice):
    """Presence only: the handle tucks the text away, the arrow brings it back as it was, and the phone keeps the choice."""
    shell = "document.getElementById('shell').classList.contains('collapsed')"
    flag = "!document.getElementById('expand-flag').hidden"
    label = "document.getElementById('expand').getAttribute('aria-label')"
    expanded = "[...document.querySelectorAll('#collapse, #expand')].map((b) => b.getAttribute('aria-expanded'))"
    work = [dict(w) for w in standin.WORK]
    for w in standin.WORK:  # Nothing waits on the owner until the case for it below.
        w["state"] = "done" if w["state"] == "waiting" else w["state"]
    phone.go(base)
    phone.wait("app.connected && document.querySelectorAll('.turn').length > 1")
    # A turn still answering would rightly mark the arrow. Against desktop/server.py the reopen case's turn runs its
    # full minute, since nothing stops it there.
    phone.wait("!app.exchanges.some((x) => IN_FLIGHT.has(x.state) || x.phase)", timeout=75,
               why="Earlier turns did not settle.")
    phone.js("""(() => { const t = document.getElementById('ask-text'); t.value = 'Half a thought';
               t.dispatchEvent(new Event('input')); document.getElementById('talk').scrollTop = 90; })()""")
    top = phone.js("document.getElementById('talk').scrollTop")
    assert top > 0, "The conversation is too short to scroll."

    # A tap on the handle tucks the text away; the arrow brings it back with its scroll and its unsent words.
    phone.js("document.getElementById('collapse').click()")
    phone.wait(f"{shell} && document.getElementById('talk').inert && !document.getElementById('expand').inert")
    assert phone.js("localStorage.getItem('rook.collapsed')") == "true"
    assert phone.js(expanded) == ["false", "false"], phone.js(expanded)
    phone.js("document.getElementById('expand').click()")
    phone.wait(f"!{shell} && !document.getElementById('talk').inert")
    assert phone.js(expanded) == ["true", "true"], phone.js(expanded)
    assert phone.js("document.getElementById('ask-text').value") == "Half a thought", "The unsent words were lost."
    assert phone.js("document.getElementById('talk').scrollTop") == top, "The scroll moved."

    # A pull down on the handle tucks it away too, once the handle has slid back in.
    time.sleep(0.6)
    x, y = phone.js("""(() => { const r = document.getElementById('collapse').getBoundingClientRect();
                       return [r.x + r.width / 2, r.y + r.height / 2]; })()""")
    for kind, dy in (("touchStart", 0), ("touchMove", 20), ("touchMove", 60), ("touchEnd", 60)):
        phone.page.call("Input.dispatchTouchEvent", type=kind,
                        touchPoints=[] if kind == "touchEnd" else [{"x": x, "y": y + dy}])
    phone.wait(shell, why="A pull down on the handle did not tuck the text away.")

    # Rook only: a push up anywhere brings the text back, and a pull down on Rook tucks it away again. Neither starts
    # a recording, and only Rook and its captions stay in view.
    def drag(selector, dy):
        time.sleep(0.6)  # The last change has settled.
        x, y = phone.js(f"""(() => {{ const r = document.querySelector({json.dumps(selector)}).getBoundingClientRect();
                           return [r.x + r.width / 2, r.y + r.height / 2]; }})()""")
        for kind, k in (("touchStart", 0), ("touchMove", 0.3), ("touchMove", 0.7), ("touchMove", 1), ("touchEnd", 1)):
            phone.page.call("Input.dispatchTouchEvent", type=kind,
                            touchPoints=[] if kind == "touchEnd" else [{"x": x, "y": y + dy * k}])

    drag("#presence", -90)
    phone.wait(f"!{shell}", why="A push up did not bring the text back.")
    drag("#presence", 30)  # Short of the threshold: nothing changes.
    time.sleep(0.3)
    assert not phone.js(shell), "A short pull tucked the text away."
    drag("#presence", 90)
    phone.wait(shell, why="A pull down on Rook did not leave Rook alone.")
    hidden = ("[...document.querySelectorAll('#collapse, #talk, .dock')].every((e) => "
              "getComputedStyle(e).visibility === 'hidden')")
    phone.wait(hidden, why="Rook-only view left other parts in view.")
    assert phone.js("getComputedStyle(document.getElementById('presence')).visibility") == "visible"
    assert phone.js("voice.phase") == "idle", "A pull started a recording."

    # The choice survives a reload, and what the phone opens on is not marked new.
    phone.go(base)
    phone.wait(f"app.connected && {shell}", why="A reload forgot the presence-only view.")
    time.sleep(0.4)
    assert not phone.js(flag), "Old replies were marked new."

    # Voice works as before while the text is away: a tap on Rook starts a recording, a second sends it.
    if voice:
        x, y = phone.js("""(() => { const r = document.getElementById('presence').getBoundingClientRect();
                           return [r.x + r.width / 2, r.y + r.height / 2]; })()""")
        for kind in ("touchStart", "touchEnd"):
            phone.page.call("Input.dispatchTouchEvent", type=kind,
                            touchPoints=[] if kind == "touchEnd" else [{"x": x, "y": y}])
        phone.wait("voice.phase === 'recording' && document.getElementById('presence-label').textContent === 'Listening'")
        time.sleep(0.8)
        phone.js("document.getElementById('presence').click()")
        phone.wait("voice.phase !== 'recording'")
        phone.wait("voice.pending === null && voice.phase === 'idle'", timeout=15)
        phone.wait(shell)
    else:
        # A reply that arrives while the text is away marks the arrow.
        hook({"do": "emit", "kind": "request", "data": {"turn": "t-tuck", "state": "answered", "text": "Tucked?",
                                                        "answer": "Yes.", "at": time.time()}})
    phone.wait(flag, timeout=20, why="A reply that arrived while collapsed set no sign.")
    assert "new repl" in phone.js(label)

    # Live captions: Rook's newest words show under it while the text is away, as text.
    hook({"do": "emit", "kind": "request", "data": {"turn": "t-caption", "state": "answered", "text": "Caption?",
                                                    "answer": "The build is **green**.", "at": time.time() + 5}})
    phone.wait(f"{text_of('#caption')} === 'The build is green.' && !document.getElementById('caption').hidden",
               why="A new answer showed no caption in Rook-only view.")

    # A request that ends with no answer marks the arrow too.
    phone.js("document.getElementById('expand').click()")
    phone.js("document.getElementById('collapse').click()")
    phone.wait(f"{shell} && !({flag})")
    hook({"do": "emit", "kind": "request", "data": {"turn": "t-tuck-2", "state": "closed", "text": "Never mind.",
                                                    "at": time.time()}})
    phone.wait(flag, why="A request closed without an answer set no sign.")

    # So does a typed request that was not sent: here, one left in the outbox past its window.
    outbox(phone, base, "[{id: 'too-old-2', text: 'From last week.', at: Date.now() / 1000 - 30 * 3600}]")
    phone.go(base)
    phone.wait(f"app.connected && {shell}")
    phone.wait(f"{flag} && app.exchanges.some((x) => x.cmd === 'too-old-2' && x.phase === 'failed')",
               why="A request Rook did not take set no sign.")

    # A card cannot wait unseen: it opens the text, and once it is answered the text tucks away again.
    phone.js("document.getElementById('expand').click()")
    phone.js("document.getElementById('collapse').click()")
    hook({"do": "open_card", "card": {"id": "card-t", "turn": "t-101", "tool": "Bash", "question": "ls", "options": []}})
    phone.wait(f"!document.getElementById('card').hidden && !{shell}", why="A card waited behind the collapsed text.")
    assert phone.js(expanded) == ["true", "true"], phone.js(expanded)
    hook({"do": "close_card", "id": "card-t"})
    phone.wait(shell)

    # A stale answer's note keeps the text open until it has been read, then the text tucks away again.
    hook({"do": "open_card", "card": {"id": "card-u", "turn": "t-101", "tool": "Bash", "question": "ls", "options": []}})
    phone.wait("!document.getElementById('card').hidden")
    hook({"do": "forget_card"})
    phone.js("[...document.querySelectorAll('#card .button')].find((b) => b.textContent === 'Decline').click()")
    phone.wait(f"document.getElementById('card').hidden && !document.getElementById('card-note').hidden && !{shell}")
    time.sleep(3)
    assert not phone.js(shell), "The stale-card note hid before it could be read."
    phone.wait(shell, timeout=10, why="The text did not tuck away again after the note.")

    # Work that waits on the owner marks the arrow.
    standin.WORK[:] = work
    hook({"do": "emit", "kind": "lists", "data": {"list": "work"}})
    phone.wait(f"{flag} && {label}.includes('waits on you')", why="Waiting work set no sign while collapsed.")

    # The arrow brings the text back and clears the sign.
    phone.js("document.getElementById('expand').click()")
    phone.wait(f"!{shell}")
    phone.wait(f"!{label}.includes('new repl')")
    assert phone.js("localStorage.getItem('rook.collapsed')") == "false"


def post(url, body):
    import urllib.request
    request = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=10) as res:
        return json.loads(res.read() or b"{}")


def shots(scratch, out):
    """The screens at both sizes, and at 390 px each presence form alone, for the side-by-side with the desktop."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for width, height, agent, insets in SIZES:
        server, fake = standin.serve("full")
        base = f"http://127.0.0.1:{server.server_address[1]}/"
        hook = lambda body: post(base + "__test", body)
        phone = Phone(scratch, width, height, agent, insets, quiet=False)
        name = lambda n: out / f"v3-{width}x{height}-{n}.png"
        try:
            phone.go(base)
            phone.wait("!document.getElementById('pair').hidden")
            phone.shot(name("8-pairing"))
            phone.pair("418207")
            phone.wait("!document.getElementById('shell').hidden && app.connected && RookPresence.forms().length > 0")
            time.sleep(3.2)
            phone.shot(name("1-resting"))
            hook({"do": "set", "answer_delay": 60, "hold": True, "tone_seconds": 30})
            phone.js("document.getElementById('presence').click()")
            phone.wait("voice.phase === 'recording'")
            time.sleep(1.6)
            phone.shot(name("2-listening"))
            phone.js("document.getElementById('presence').click()")
            phone.wait("app.exchanges.some((x) => x.voice && x.text)", timeout=10)
            phone.wait("RookPresence.form() === 'lattice'", timeout=10)
            time.sleep(1.2)
            phone.shot(name("3-thinking"))
            phone.wait("document.querySelectorAll('article.turn:first-of-type .step').length === 4", timeout=90)
            time.sleep(1.4)
            phone.shot(name("5-activity"))
            hook({"do": "set", "hold": False})
            phone.wait("voice.playing", timeout=90)
            time.sleep(1.4)
            phone.shot(name("4-speaking"))
            phone.js("stopSpeech()")
            phone.js("(() => { const t = document.getElementById('ask-text'); t.value = 'Start the phone build on the "
                     "Opus thread and tell me when it is green.'; t.dispatchEvent(new Event('input')); t.focus(); })()")
            time.sleep(1.0)
            data = phone.page.call("Page.captureScreenshot", format="png")["data"]  # The field keeps its focus.
            name("6-typing").write_bytes(base64.b64decode(data))
            phone.js("(() => { const t = document.getElementById('ask-text'); t.value = ''; t.dispatchEvent(new Event('input')); })()")
            hook({"do": "open_card", "card": {"id": "card-s", "turn": "t-102", "tool": "Bash", "options": [],
                                              "question": "git -C ~/Code/rook push origin t3/phone-web-app\n"
                                                          "Push the phone app's branch to GitHub."}})
            phone.wait("!document.getElementById('card').hidden")
            time.sleep(1.4)
            phone.shot(name("7-card"))
            hook({"do": "close_card", "id": "card-s"})
            if width == 390:
                clip = phone.js("(() => { const r = document.getElementById('dust').getBoundingClientRect(); "
                                "return [r.x, r.y, r.width, r.height]; })()")
                for state, mood, kind, wait in (("resting", "resting", None, 3.2), ("listening", "listening", None, 1.6),
                                                ("transcribing", "transcribing", None, 1.6),
                                                ("thinking", "thinking", None, 1.6), ("thinking-rook", "thinking", None, 5.6),
                                                ("speaking", "speaking", None, 1.6), ("sending", "thinking", "sending", 1.6),
                                                ("running", "thinking", "running", 1.6)):
                    phone.js("renderPresence = () => {}; RookPresence.set('resting')")  # The check drives the presence.
                    time.sleep(0.2)
                    phone.js(f"RookPresence.set({json.dumps(mood)}, {json.dumps(kind)}, {json.dumps(state)})")
                    deadline = time.time() + wait
                    while time.time() < deadline:
                        if mood == "listening":
                            phone.js(f"RookPresence.setLevel({0.25 + 0.5 * abs(math.sin(time.time() * 7))})")
                        time.sleep(0.03)
                    x, y, w, h = clip
                    data = phone.page.call("Page.captureScreenshot", format="png",
                                           clip={"x": x, "y": y, "width": w, "height": h, "scale": 1})["data"]
                    (out / f"v3-presence-{state}.png").write_bytes(base64.b64decode(data))
        finally:
            phone.close()
            server.shutdown()
    print(f"Phone app: screenshots in {out}")


def main():
    parser = argparse.ArgumentParser(description="Check the phone app, or take its screenshots.")
    parser.add_argument("--shots", metavar="DIR")
    parser.add_argument("--server", action="store_true", help="Test against desktop/server.py.")
    args = parser.parse_args()
    scratch = tempfile.mkdtemp(prefix="rook-phone-check-")
    try:
        shots(scratch, args.shots) if args.shots else check(scratch, use_server=args.server)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    main()
