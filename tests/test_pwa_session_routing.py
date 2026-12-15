import asyncio
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

DESKTOP_DIR = Path(__file__).resolve().parent.parent / "desktop"
if str(DESKTOP_DIR) not in sys.path:
    sys.path.insert(0, str(DESKTOP_DIR))


class PwaSessionRoutingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": self._tmp.name}, clear=False)
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()

    def _make_session(self):
        import session
        companion = types.SimpleNamespace(
            last_key=0.0,
            journal=types.SimpleNamespace(file="/tmp/fake-journal.db", high=0),
        )
        ps = session.PhoneSession(companion)
        ps.push_subs = types.SimpleNamespace(list=lambda: [])
        return session, ps

    def test_stored_publishes_authoritative_route_for_desk_phone_and_proactive(self):
        session, ps = self._make_session()
        published = []
        ps.subscribers.append(published.append)

        # 1. Desktop spoken turn ALWAYS publishes route="desktop", even if screen later locks.
        with mock.patch.object(session.desk.PLATFORM, "screen_locked", return_value=True, create=True):
            ps.stored(1, "request", {"turn": "t-desk", "state": "accepted", "client": "desktop", "source": "spoken"})
            ps.stored(2, "request", {"turn": "t-desk", "state": "answered", "answer": "Setting timer now."})
            self.assertEqual(published[-1].data.get("route"), "desktop")

        # 2. Phone-origin turn ALWAYS publishes route="phone".
        with mock.patch.object(session.desk.PLATFORM, "screen_locked", return_value=False, create=True), \
             mock.patch.object(session.desk.PLATFORM, "seconds_since_key", return_value=1.0, create=True):
            ps.stored(3, "request", {"turn": "t-phone", "state": "accepted", "client": "dev-pwa", "source": "spoken"})
            ps.stored(4, "request", {"turn": "t-phone", "state": "answered", "answer": "Got it from phone."})
            self.assertEqual(published[-1].data.get("route"), "phone")

        # 3. Proactive watcher / notice: route="desktop" at desk, route="phone" when locked or idle >= 120s.
        with mock.patch.object(session.desk.PLATFORM, "screen_locked", return_value=False, create=True), \
             mock.patch.object(session.desk.PLATFORM, "seconds_since_key", return_value=2.0, create=True):
            ps.stored(5, "request", {"turn": "t-watch-desk", "state": "accepted", "client": "desktop", "source": "watch"})
            ps.stored(6, "request", {"turn": "t-watch-desk", "state": "answered", "answer": "Watcher update."})
            self.assertEqual(published[-1].data.get("route"), "desktop")

        with mock.patch.object(session.desk.PLATFORM, "screen_locked", return_value=True, create=True):
            ps.stored(7, "request", {"turn": "t-watch-away", "state": "accepted", "client": "desktop", "source": "watch"})
            ps.stored(8, "request", {"turn": "t-watch-away", "state": "answered", "answer": "Away watcher update."})
            self.assertEqual(published[-1].data.get("route"), "phone")
            ps.stored(9, "notice", {"turn": "t-notice", "text": "PR merged!"})
            self.assertEqual(published[-1].data.get("route"), "phone")

    def test_events_after_replays_authoritative_route(self):
        session, ps = self._make_session()

        # Commit a proactive turn while at the desk (route="desktop"), and a desk spoken turn.
        with mock.patch.object(session.desk.PLATFORM, "screen_locked", return_value=False, create=True), \
             mock.patch.object(session.desk.PLATFORM, "seconds_since_key", return_value=1.0, create=True):
            ps.stored(10, "request", {"turn": "t-watch-desk", "state": "accepted", "client": "desktop", "source": "watch"})
            ps.stored(11, "request", {"turn": "t-watch-desk", "state": "answered", "answer": "Desk watcher."})

        # Simulate reconnect after the Mac is now locked:
        # - seq 11 must preserve its recorded "desktop" route rather than flipping to "phone".
        # - seq 21 (an uncached turn from before restart) infers desktop origin from seq 20 in the same replay batch.
        # - seq 23 (uncached phone turn) routes to "phone".
        # - seq 24 (uncached away notice) routes to "phone".
        fake_rows = [
            (11, "request", {"turn": "t-watch-desk", "state": "answered", "answer": "Desk watcher."}),
            (20, "request", {"turn": "t-old-desk", "state": "accepted", "client": "desktop", "source": "typed"}),
            (21, "request", {"turn": "t-old-desk", "state": "answered", "answer": "Old desk reply."}),
            (22, "request", {"turn": "t-old-phone", "state": "accepted", "client": "dev-pwa", "source": "spoken"}),
            (23, "request", {"turn": "t-old-phone", "state": "closed", "answer": "Old phone reply."}),
            (24, "notice", {"turn": "t-away-notice", "text": "Deploy finished."}),
        ]

        with mock.patch.object(session.desk.PLATFORM, "screen_locked", return_value=True, create=True), \
             mock.patch.object(session.journal, "read_events", return_value=fake_rows):
            events = asyncio.run(ps.events_after(10, 24))

        by_seq = {e.seq: e for e in events}
        self.assertEqual(by_seq[11].data.get("route"), "desktop")
        self.assertNotIn("route", by_seq[20].data)
        self.assertEqual(by_seq[21].data.get("route"), "desktop")
        self.assertEqual(by_seq[23].data.get("route"), "phone")
        self.assertEqual(by_seq[24].data.get("route"), "phone")

    def test_push_latest_excludes_desktop_turns_and_caches_notice_turn_text(self):
        session, ps = self._make_session()

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ROOK_PUSH_ALWAYS", None)

            with mock.patch.object(session.desk.PLATFORM, "screen_locked", return_value=True, create=True):
                ps.stored(1, "request", {"turn": "t-away", "state": "accepted", "client": "desktop", "source": "watch"})
                ps.stored(2, "request", {"turn": "t-away", "state": "answered", "answer": "Build finished.\n\nDetails."})
                self.assertEqual(ps.push_latest("dev-pwa")["turn"], "t-away")
                self.assertEqual(ps.push_latest("dev-pwa")["preview"], "Build finished.")

            # Desktop human spoken turn must NOT overwrite latest_turn_info.
            with mock.patch.object(session.desk.PLATFORM, "screen_locked", return_value=False, create=True), \
                 mock.patch.object(session.desk.PLATFORM, "seconds_since_key", return_value=1.0, create=True):
                ps.stored(3, "request", {"turn": "t-desk", "state": "accepted", "client": "desktop", "source": "spoken"})
                ps.stored(4, "request", {"turn": "t-desk", "state": "answered", "answer": "Desk reply."})
                self.assertEqual(ps.push_latest("dev-pwa")["turn"], "t-away")

            # Notice with a turn caches _turn_text and updates latest_turn_info when away.
            with mock.patch.object(session.desk.PLATFORM, "screen_locked", return_value=True, create=True):
                ps.stored(5, "notice", {"turn": "t-notice", "text": "Timer complete."})
                self.assertEqual(ps._turn_text.get("t-notice"), "Timer complete.")
                self.assertEqual(ps.push_latest("dev-pwa")["turn"], "t-notice")
                self.assertEqual(ps.push_latest("dev-pwa")["preview"], "Timer complete.")

    def test_tls_bind_failure_cleans_up_http_listener_for_fallback(self):
        import socket
        import tempfile
        import local_tls
        import server

        async def run():
            with tempfile.TemporaryDirectory() as td:
                td_path = Path(td)
                bundle = local_tls.ensure_local_tls(cert_dir=td_path / "tls", hostnames=["localhost"], ips=["127.0.0.1"])
                ctx = local_tls.build_ssl_context(bundle.cert_path, bundle.key_path)
                store = server.DeviceStore(td_path / "devices.db").open()
                _, ps = self._make_session()

                # Occupy a port so the TLS bind fails with EADDRINUSE.
                blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                blocker.bind(("0.0.0.0", 0))
                blocker.listen(1)
                busy_port = blocker.getsockname()[1]

                # Pick an explicit free HTTP port to verify it is released cleanly on TLS failure.
                probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                probe.bind(("127.0.0.1", 0))
                http_port = probe.getsockname()[1]
                probe.close()

                try:
                    srv = server.Server(
                        ps, store, port=http_port, tls_port=busy_port, ssl_context=ctx, tls_bundle=bundle
                    )
                    with self.assertRaises(OSError):
                        await srv.start()
                    self.assertIsNone(srv._server)
                    self.assertIsNone(srv._tls_server)

                    # HTTP fallback on the exact same http_port must succeed without EADDRINUSE!
                    srv_http = server.Server(ps, store, port=http_port)
                    await srv_http.start()
                    await srv_http.close()
                finally:
                    blocker.close()

        asyncio.run(run())

    def test_lan_http_allows_local_mdns_host_but_rejects_loopback_and_tailnet(self):
        import tempfile
        import server

        async def run():
            with tempfile.TemporaryDirectory() as td:
                store = server.DeviceStore(Path(td) / "devices.db").open()
                _, ps = self._make_session()
                srv = server.Server(ps, store, port=0, lan="0.0.0.0")
                srv._loopback_host = "127.0.0.1:47326"
                srv.allow_hosts(["my-mac.local:47326", "oak.tail.ts.net:8447"])

                async def check_host(host_hdr):
                    reader = asyncio.StreamReader()
                    reader.feed_data(f"GET /cert HTTP/1.1\r\nHost: {host_hdr}\r\n\r\n".encode())
                    reader.feed_eof()
                    return await srv._read_request(reader, lan_host="192.168.1.5:47326", peer="192.168.1.9", tls=False)

                req_ip = await check_host("192.168.1.5:47326")
                self.assertEqual(req_ip.host, "192.168.1.5:47326")
                req_mdns = await check_host("my-mac.local:47326")
                self.assertEqual(req_mdns.host, "my-mac.local:47326")
                for bad in ("127.0.0.1:47326", "oak.tail.ts.net:8447"):
                    with self.assertRaises(server._HttpError) as ctx:
                        await check_host(bad)
                    self.assertEqual(ctx.exception.status, 403)

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
