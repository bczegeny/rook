"""Unit tests for Mac-side BLE proximity tracking and PhoneSession walk-away routing."""

from __future__ import annotations

import asyncio
import io
import os
from pathlib import Path
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

DESKTOP_DIR = Path(__file__).resolve().parent.parent / "desktop"
if str(DESKTOP_DIR) not in sys.path:
    sys.path.insert(0, str(DESKTOP_DIR))


class ProximityTrackerTests(unittest.TestCase):
    def setUp(self):
        import ble_proximity

        self.bp = ble_proximity

    def test_service_uuid_matches_ios_beacon(self):
        self.assertEqual(
            self.bp.ROOK_BEACON_SERVICE_UUID,
            "7E57C0DE-524F-4F4B-0001-000000000001",
        )

    def test_initial_state_unknown_and_ignores_bogus_rssi(self):
        tracker = self.bp.ProximityTracker()
        self.assertEqual(tracker.state(now=100.0), "unknown")
        self.assertFalse(tracker.is_away(now=100.0))
        self.assertFalse(tracker.is_near(now=100.0))

        for bogus in (127, 0, 5, None, True, float("nan"), float("inf"), float("-inf")):
            tracker.observe(bogus, now=101.0)
            self.assertEqual(tracker.state(now=101.0), "unknown")

        status = tracker.status(now=101.0)
        self.assertEqual(status["state"], "unknown")
        self.assertIsNone(status["smoothed_rssi"])
        self.assertEqual(status["observations"], 0)

    def test_ema_smoothing_and_hysteresis_no_flap(self):
        tracker = self.bp.ProximityTracker(
            away_rssi=-76.0, near_rssi=-64.0, alpha=0.35, lost_seconds=12.0
        )

        # First strong reading puts tracker into "near".
        tracker.observe(-58, now=10.0)
        self.assertEqual(tracker.state(now=10.0), "near")
        self.assertTrue(tracker.is_near(now=10.0))
        self.assertAlmostEqual(tracker.status(now=10.0)["smoothed_rssi"], -58.0, places=4)

        # Second reading updates EMA: 0.35 * (-72) + 0.65 * (-58) = -62.9.
        tracker.observe(-72, now=11.0)
        self.assertAlmostEqual(tracker.status(now=11.0)["smoothed_rssi"], -62.9, places=4)
        self.assertEqual(tracker.state(now=11.0), "near")

        # Oscillate inside (-76, -64) hysteresis band: must HOLD "near" and never flap.
        for i, rssi in enumerate((-74, -75, -72, -74, -75), start=12):
            tracker.observe(rssi, now=float(i))
            smoothed = tracker.status(now=float(i))["smoothed_rssi"]
            self.assertGreater(smoothed, -76.0)
            self.assertEqual(tracker.state(now=float(i)), "near")

        # Drive EMA below away_rssi (-76.0).
        t = 20.0
        for _ in range(8):
            tracker.observe(-84, now=t)
            t += 1.0
        self.assertEqual(tracker.state(now=t), "away")
        self.assertTrue(tracker.is_away(now=t))
        self.assertLessEqual(tracker.status(now=t)["smoothed_rssi"], -76.0)

        # Bounce back into the hysteresis band (-76, -64): must HOLD "away" and never flap.
        for rssi in (-66, -68, -66):
            t += 1.0
            tracker.observe(rssi, now=t)
            smoothed = tracker.status(now=t)["smoothed_rssi"]
            if smoothed < -64.0:
                self.assertEqual(tracker.state(now=t), "away")

        # Strong near readings snap back cleanly to "near".
        for _ in range(6):
            t += 1.0
            tracker.observe(-56, now=t)
        self.assertEqual(tracker.state(now=t), "near")
        self.assertTrue(tracker.is_near(now=t))

    def test_lost_beacon_timeout_and_snapback(self):
        tracker = self.bp.ProximityTracker(
            away_rssi=-76.0, near_rssi=-64.0, alpha=0.35, lost_seconds=12.0
        )
        # 1. Strong on-desk RSSI (-58 >= -64): if iOS locks and pauses BLE advertising, degrade to "unknown"
        #    (NOT "away") so a locked iPhone sitting 1 ft from the MacBook never triggers false walk-away!
        tracker.observe(-58, now=100.0)
        self.assertEqual(tracker.state(now=100.0), "near")
        self.assertEqual(tracker.state(now=111.9), "near")
        self.assertEqual(tracker.state(now=112.0), "unknown")
        self.assertFalse(tracker.is_away(now=112.0))

        # 2. Weakening RSSI as user walks away (drops below near_rssi -64 -> -68) then disappears:
        #    silence after weakening transitions cleanly to "away"!
        tracker.observe(-58, now=120.0)
        tracker.observe(-74, now=121.0)
        tracker.observe(-74, now=122.0)  # EMA now < -64, still in hysteresis band (-76, -64)
        self.assertEqual(tracker.state(now=122.0), "near")
        self.assertEqual(tracker.state(now=134.0), "away")
        self.assertTrue(tracker.is_away(now=134.0))

        # 3. Strong beacon reappears -> snaps back to "near".
        tracker.observe(-55, now=140.0)
        self.assertEqual(tracker.state(now=140.0), "near")
        self.assertTrue(tracker.is_near(now=140.0))

    def test_scanner_handles_lines_and_errors_gracefully(self):
        tracker = self.bp.ProximityTracker()
        scanner = self.bp.MacBleScanner(tracker)

        stderr_buf = io.StringIO()
        with mock.patch.object(sys, "stderr", stderr_buf):
            scanner._handle_output_line('{"rssi": -59}\n')
            self.assertEqual(tracker.state(), "near")
            scanner._handle_output_line("not-json-at-all\n")
            scanner._handle_output_line('{"error": "Bluetooth permission denied"}\n')
            scanner._handle_output_line('{"error": "Bluetooth permission denied"}\n')

        # Error logged concisely once, never crashes.
        err_lines = [line for line in stderr_buf.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(err_lines), 1)
        self.assertIn("Bluetooth permission denied", err_lines[0])

    def test_scanner_noop_on_non_darwin(self):
        tracker = self.bp.ProximityTracker()
        scanner = self.bp.MacBleScanner(tracker)
        with mock.patch.object(self.bp.sys, "platform", "linux"):
            self.assertFalse(scanner.start())


class PhoneSessionProximityTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": self._tmp.name}, clear=False)
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()

    def _make_session(self):
        import session

        fake_companion = types.SimpleNamespace(
            last_key=0.0,
            journal=types.SimpleNamespace(on_event=None),
            loop=None,
            phone_paired=lambda: None,
        )
        ps = session.PhoneSession(fake_companion)
        ps.push_subs = types.SimpleNamespace(list=lambda: [])
        return session, ps

    def test_desktop_away_uses_ble_proximity_after_10s_idle(self):
        session_mod, phone_session = self._make_session()
        now = time.monotonic()

        with mock.patch.object(
            session_mod.desk,
            "PLATFORM",
            types.SimpleNamespace(screen_locked=lambda: False),
        ):
            # 1) Unknown BLE + 15s idle -> NOT away.
            with mock.patch.object(phone_session, "_desktop_idle_seconds", return_value=15.0):
                self.assertFalse(phone_session._desktop_away())

            # 2) BLE near + 15s idle -> NOT away.
            phone_session.proximity.observe(-55, now=now)
            with mock.patch.object(phone_session, "_desktop_idle_seconds", return_value=15.0):
                self.assertFalse(phone_session._desktop_away())

            # 3) Drive BLE to away.
            for i in range(10):
                phone_session.proximity.observe(-85, now=now + 0.1 * i)
            self.assertTrue(phone_session.proximity.is_away())

            # 4) BLE away + 5s idle (< 10s) -> NOT away (still typing at desk).
            with mock.patch.object(phone_session, "_desktop_idle_seconds", return_value=5.0):
                self.assertFalse(phone_session._desktop_away())

            # 5) BLE away + 10s idle (>= 10s) -> instant away!
            with mock.patch.object(phone_session, "_desktop_idle_seconds", return_value=10.0):
                self.assertTrue(phone_session._desktop_away())

            # 6) Existing 120s idle threshold stays intact even if BLE is near.
            for i in range(10):
                phone_session.proximity.observe(-54, now=now + 2.0 + 0.1 * i)
            self.assertTrue(phone_session.proximity.is_near())
            with mock.patch.object(
                phone_session,
                "_desktop_idle_seconds",
                return_value=float(session_mod.DESKTOP_ROUTE_IDLE_SECONDS),
            ):
                self.assertTrue(phone_session._desktop_away())

        # 7) Existing screen_locked() check stays intact even with 0s idle and BLE near.
        with mock.patch.object(
            session_mod.desk,
            "PLATFORM",
            types.SimpleNamespace(screen_locked=lambda: True),
        ), mock.patch.object(phone_session, "_desktop_idle_seconds", return_value=0.0):
            self.assertTrue(phone_session._desktop_away())

    def test_start_allows_local_http_host_and_toggles_ble_scanner(self):
        session_mod, phone_session = self._make_session()
        allowed: list[str] = []
        scanner_events: list[str] = []

        class FakeServerInstance:
            port = 47326
            lan_port = None
            tls_port = 47327

            async def start(self):
                return self

            def allow_hosts(self, hosts):
                allowed.extend(hosts)

            async def close(self):
                pass

        class FakeScanner:
            def __init__(self, tracker, service_uuid=None):
                self.tracker = tracker

            def start(self):
                scanner_events.append("start")
                return True

            def stop(self):
                scanner_events.append("stop")

        fake_bundle = types.SimpleNamespace(
            cert_path=Path("/tmp/cert.pem"),
            key_path=Path("/tmp/key.pem"),
            hostnames=("my-mac.local", "localhost"),
            ips=("192.168.1.50",),
        )

        class FakeStore:
            def open(self):
                return self

            def surfaces(self):
                return []

        async def run():
            with tempfile.TemporaryDirectory() as tmpdir:
                with mock.patch.dict(
                    os.environ,
                    {
                        "ROOK_PHONE_LISTEN": "0.0.0.0",
                        "ROOK_PHONE_TLS": "1",
                        "ROOK_BLE_PROXIMITY": "1",
                    },
                    clear=False,
                ), mock.patch.object(
                    session_mod, "devices_path", return_value=Path(tmpdir) / "devices.db"
                ), mock.patch.object(
                    session_mod.server, "DeviceStore", return_value=FakeStore()
                ), mock.patch.object(
                    session_mod.server, "Server", return_value=FakeServerInstance()
                ), mock.patch.object(
                    session_mod.local_tls, "ensure_local_tls", return_value=fake_bundle
                ), mock.patch.object(
                    session_mod.local_tls, "build_ssl_context", return_value=object()
                ), mock.patch.object(
                    session_mod, "tailnet_name", return_value=None
                ), mock.patch.object(
                    session_mod.ble_proximity, "MacBleScanner", FakeScanner
                ):
                    srv = await phone_session.start()
                    self.assertIsNotNone(srv)
                    await phone_session.stop()

        asyncio.run(run())
        self.assertIn("my-mac.local:47327", allowed)
        self.assertIn("my-mac.local:47326", allowed)
        self.assertEqual(scanner_events, ["start", "stop"])

    def test_has_connected_client_ignores_local_presence_and_closed_streams(self):
        _, phone_session = self._make_session()

        class FakeStream:
            def __init__(self, closed=False):
                self.closed = closed

        open_stream = FakeStream(closed=False)
        closed_stream = FakeStream(closed=True)

        # No server attached yet.
        self.assertFalse(phone_session.has_connected_client())

        # Only local-presence overlay stream -> still no paired remote client.
        phone_session.server = types.SimpleNamespace(
            _streams_by_device={"local-presence": {open_stream}}
        )
        self.assertFalse(phone_session.has_connected_client())

        # Paired client whose stream is already closed -> False.
        phone_session.server = types.SimpleNamespace(
            _streams_by_device={
                "local-presence": {open_stream},
                "dev-iphone": {closed_stream},
            }
        )
        self.assertFalse(phone_session.has_connected_client())

        # Paired non-local client with an open SSE stream -> True.
        phone_session.server = types.SimpleNamespace(
            _streams_by_device={
                "local-presence": {open_stream},
                "dev-iphone": {closed_stream, open_stream},
            }
        )
        self.assertTrue(phone_session.has_connected_client())

    def test_web_push_suppressed_when_paired_client_connected(self):
        session_mod, phone_session = self._make_session()
        phone_session.push_subs = types.SimpleNamespace(
            list=lambda: [{"endpoint": "https://push.example/sub-1"}]
        )

        class FakeStream:
            def __init__(self, closed=False):
                self.closed = closed

        open_stream = FakeStream(closed=False)

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ROOK_PUSH_ALWAYS", None)
            with mock.patch.object(phone_session, "_desktop_away", return_value=True):
                # No paired SSE client (only local-presence) -> PWA Web Push fires when away.
                phone_session.server = types.SimpleNamespace(
                    _streams_by_device={"local-presence": {open_stream}}
                )
                self.assertTrue(phone_session._should_send_web_push(turn="t-watch", kind="request"))
                self.assertTrue(phone_session._should_send_web_push(turn="t-notice", kind="notice"))

                # Paired RookiOS client connected over SSE -> suppress duplicate PWA Web Push.
                phone_session.server = types.SimpleNamespace(
                    _streams_by_device={
                        "local-presence": {open_stream},
                        "dev-iphone": {open_stream},
                    }
                )
                self.assertFalse(phone_session._should_send_web_push(turn="t-watch", kind="request"))
                self.assertFalse(phone_session._should_send_web_push(turn="t-notice", kind="notice"))

        # Explicit ROOK_PUSH_ALWAYS=1 override continues to work even with connected client.
        with mock.patch.dict(os.environ, {"ROOK_PUSH_ALWAYS": "1"}, clear=False):
            self.assertTrue(phone_session._should_send_web_push(turn="t-watch", kind="request"))

    def test_is_away_routed_requires_ble_away_idle_10s_and_connected_client(self):
        session, phone_session = self._make_session()
        now = time.monotonic()

        class FakeStream:
            def __init__(self, closed=False):
                self.closed = closed

        open_stream = FakeStream(closed=False)

        # Start with paired client connected, but BLE unknown + 15s idle -> False.
        phone_session.server = types.SimpleNamespace(
            _streams_by_device={"dev-iphone": {open_stream}}
        )
        with mock.patch.object(session.desk.PLATFORM, "screen_locked", return_value=False, create=True), \
             mock.patch.object(phone_session, "_desktop_idle_seconds", return_value=15.0):
            self.assertFalse(phone_session.is_away_routed())

        # BLE near + 15s idle + connected client -> False.
        phone_session.proximity.observe(-55, now=now)
        with mock.patch.object(session.desk.PLATFORM, "screen_locked", return_value=False, create=True), \
             mock.patch.object(phone_session, "_desktop_idle_seconds", return_value=15.0):
            self.assertFalse(phone_session.is_away_routed())

        # Drive BLE to away.
        for i in range(10):
            phone_session.proximity.observe(-85, now=now + 0.1 * i)
        self.assertTrue(phone_session.proximity.is_away())

        # BLE away + connected client, but idle < 10s -> False.
        with mock.patch.object(session.desk.PLATFORM, "screen_locked", return_value=False, create=True), \
             mock.patch.object(phone_session, "_desktop_idle_seconds", return_value=9.9):
            self.assertFalse(phone_session.is_away_routed())

        # BLE away + idle >= 10s, but only local-presence connected -> False.
        phone_session.server = types.SimpleNamespace(
            _streams_by_device={"local-presence": {open_stream}}
        )
        with mock.patch.object(phone_session, "_desktop_idle_seconds", return_value=10.0):
            self.assertFalse(phone_session.is_away_routed())

        # All 3 conditions met: BLE away + idle >= 10s + paired client connected -> True!
        phone_session.server = types.SimpleNamespace(
            _streams_by_device={"dev-iphone": {open_stream}}
        )
        with mock.patch.object(phone_session, "_desktop_idle_seconds", return_value=10.0):
            self.assertTrue(phone_session.is_away_routed())

    def test_proactive_away_routing_mutes_mac_speakers_but_keeps_desktop_turns(self):
        import rook

        comp = rook.Companion.__new__(rook.Companion)
        comp.phone = types.SimpleNamespace(is_away_routed=lambda: True)
        comp.warming = False
        comp.latest_turn = "t-1"
        comp.pending_turns = {"t-1"}
        comp.capture_finished = types.SimpleNamespace(is_set=lambda: True)
        comp.permission = None
        comp.voice = types.SimpleNamespace(returncode=None)
        comp.silenced_turn = None
        comp.handsoff_turns = frozenset()
        comp.dark_turn = None
        comp.turn_spoken = []
        comp.phone_turns = set()

        # Proactive / watcher turns stay quiet on Mac speakers when away-routed.
        for source in ("watch", "startup", "batch", "timer", None):
            comp.turn_source = source
            self.assertTrue(comp._away_routed_proactive())
            self.assertFalse(comp.can_speak_stream())

        # Desktop human turns still speak on Mac normally.
        for source in ("spoken", "typed"):
            comp.turn_source = source
            self.assertFalse(comp._away_routed_proactive())
            self.assertTrue(comp.can_speak_stream())

        # When not away-routed, proactive turns speak on Mac normally.
        comp.phone = types.SimpleNamespace(is_away_routed=lambda: False)
        comp.turn_source = "watch"
        self.assertFalse(comp._away_routed_proactive())
        self.assertTrue(comp.can_speak_stream())

    def test_stored_publishes_authoritative_route_for_desk_phone_and_proactive(self):
        import session
        ps = session.PhoneSession(types.SimpleNamespace(last_key=0.0))
        published = []
        ps.subscribers.append(published.append)

        # 1. Desktop spoken turn ALWAYS publishes route="desktop", even if BLE goes away mid-turn!
        ps.proximity.observe(-84, now=10.0)
        with mock.patch.object(session.desk.PLATFORM, "screen_locked", return_value=False, create=True), \
             mock.patch.object(session.desk.PLATFORM, "seconds_since_key", return_value=30.0, create=True):
            ps.stored(1, "request", {"turn": "t-desk", "state": "accepted", "client": "desktop", "source": "spoken"})
            ps.stored(2, "request", {"turn": "t-desk", "state": "answered", "answer": "Setting timer now."})
            self.assertEqual(published[-1].data.get("route"), "desktop")

        # 2. Phone-origin turn ALWAYS publishes route="phone".
        with mock.patch.object(session.desk.PLATFORM, "screen_locked", return_value=False, create=True), \
             mock.patch.object(session.desk.PLATFORM, "seconds_since_key", return_value=1.0, create=True):
            ps.stored(3, "request", {"turn": "t-phone", "state": "accepted", "client": "dev-iphone", "source": "spoken"})
            ps.stored(4, "request", {"turn": "t-phone", "state": "answered", "answer": "Got it from phone."})
            self.assertEqual(published[-1].data.get("route"), "phone")

        # 3. Proactive watcher turn: route="desktop" at desk, route="phone" when BLE away + >=10s idle.
        with mock.patch.object(session.desk.PLATFORM, "screen_locked", return_value=False, create=True), \
             mock.patch.object(session.desk.PLATFORM, "seconds_since_key", return_value=2.0, create=True):
            ps.stored(5, "request", {"turn": "t-watch-desk", "state": "accepted", "client": "desktop", "source": "watch"})
            ps.stored(6, "request", {"turn": "t-watch-desk", "state": "answered", "answer": "Watcher update."})
            self.assertEqual(published[-1].data.get("route"), "desktop")

        with mock.patch.object(session.desk.PLATFORM, "screen_locked", return_value=False, create=True), \
             mock.patch.object(session.desk.PLATFORM, "seconds_since_key", return_value=25.0, create=True):
            ps.stored(7, "request", {"turn": "t-watch-away", "state": "accepted", "client": "desktop", "source": "watch"})
            ps.stored(8, "request", {"turn": "t-watch-away", "state": "answered", "answer": "Away watcher update."})
            self.assertEqual(published[-1].data.get("route"), "phone")
            ps.stored(9, "notice", {"text": "PR merged!"})
            self.assertEqual(published[-1].data.get("route"), "phone")

    def test_phone_session_routes_proactive_to_phone_and_clears_on_laptop_return(self):
        import session
        import time

        ps = session.PhoneSession(types.SimpleNamespace(last_key=0.0))
        ps.server = types.SimpleNamespace(
            _streams_by_device={"dev-iphone": [types.SimpleNamespace(closed=False)]}
        )
        # Even when BLE is still "near" (~10 ft in same room), a phone turn activates phone-session routing.
        ps.proximity.observe(-58, now=10.0)
        self.assertTrue(ps.proximity.is_near(now=10.0))

        ps.stored(1, "request", {"turn": "t-p1", "state": "accepted", "client": "dev-iphone", "source": "spoken"})
        # Simulate phone turn happened 20s ago and Mac has been idle for 45s (no keypress since leaving desk).
        ps._phone_session_at = time.monotonic() - 20.0
        with mock.patch.object(session.desk.PLATFORM, "screen_locked", return_value=False, create=True), \
             mock.patch.object(session.desk.PLATFORM, "seconds_since_key", return_value=45.0, create=True):
            self.assertTrue(ps._phone_session_active())
            self.assertTrue(ps.is_away_routed())
            self.assertEqual(ps._event_route("t-watch", "request"), "phone")

        # Now Ben sits back down at the laptop and presses a key (idle=2s < since_phone=20s):
        # phone-session routing clears immediately and snaps back to desktop!
        with mock.patch.object(session.desk.PLATFORM, "screen_locked", return_value=False, create=True), \
             mock.patch.object(session.desk.PLATFORM, "seconds_since_key", return_value=2.0, create=True):
            self.assertFalse(ps._phone_session_active())
            self.assertIsNone(ps._phone_session_at)
            self.assertFalse(ps.is_away_routed())
            self.assertEqual(ps._event_route("t-watch", "request"), "desktop")

    def test_ble_thresholds_default_and_env_override(self):
        import ble_proximity
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ROOK_BLE_AWAY_RSSI", None)
            os.environ.pop("ROOK_BLE_NEAR_RSSI", None)
            t = ble_proximity.ProximityTracker()
            self.assertEqual(t.away_rssi, -70.0)
            self.assertEqual(t.near_rssi, -60.0)
        with mock.patch.dict(os.environ, {"ROOK_BLE_AWAY_RSSI": "-74", "ROOK_BLE_NEAR_RSSI": "-62"}):
            t2 = ble_proximity.ProximityTracker()
            self.assertEqual(t2.away_rssi, -74.0)
            self.assertEqual(t2.near_rssi, -62.0)

    def test_events_after_annotates_route_and_fails_closed_on_unknown_replay(self):
        import session

        fake_journal = types.SimpleNamespace(file="/tmp/fake-journal.db")
        ps = session.PhoneSession(types.SimpleNamespace(last_key=0.0, journal=fake_journal))
        rows = [
            (10, "request", {"turn": "t-desk", "state": "accepted", "client": "desktop", "source": "spoken"}),
            (11, "request", {"turn": "t-desk", "state": "answered", "answer": "Desk answer."}),
            (12, "request", {"turn": "t-phone", "state": "accepted", "client": "dev-iphone", "source": "spoken"}),
            (13, "request", {"turn": "t-phone", "state": "answered", "answer": "Phone answer."}),
            (14, "request", {"turn": "t-unknown", "state": "answered", "answer": "Old historical turn."}),
        ]
        # Even if desktop were away, desktop turn & unknown historical replay MUST fail closed to 'desktop'!
        with mock.patch.object(session.journal, "read_events", return_value=rows), \
             mock.patch.object(session.desk.PLATFORM, "screen_locked", return_value=True, create=True):
            replayed = asyncio.run(ps.events_after(9, 14))
        by_seq = {ev.seq: ev.data for ev in replayed}
        self.assertEqual(by_seq[11].get("route"), "desktop")
        self.assertEqual(by_seq[13].get("route"), "phone")
        self.assertEqual(by_seq[14].get("route"), "desktop")

    def test_desktop_spoken_turn_never_routes_to_phone_mid_speech(self):
        import session

        ps = session.PhoneSession(types.SimpleNamespace(last_key=0.0))
        published = []
        ps.subscribers.append(published.append)
        ps.stored(1, "request", {"turn": "t-batch", "state": "accepted", "client": "desktop", "source": "batch"})
        # Mac speakers already started speaking this batch turn!
        ps.mark_spoken_on_desktop("t-batch")
        # Even if screen locks or BLE flips away before the turn finishes, it MUST stay route="desktop".
        with mock.patch.object(session.desk.PLATFORM, "screen_locked", return_value=True, create=True):
            ps.stored(2, "request", {"turn": "t-batch", "state": "answered", "answer": "Batch reply."})
            self.assertEqual(published[-1].data.get("route"), "desktop")
            self.assertFalse(ps._should_send_web_push("t-batch"))

    def test_companion_say_marks_non_streamed_proactive_turn_spoken_on_desktop(self):
        import rook
        import session

        ps = session.PhoneSession(types.SimpleNamespace(last_key=0.0))
        comp = rook.Companion.__new__(rook.Companion)
        comp.phone = ps
        comp.latest_turn = "t-watch-whole"
        comp.replay_note = lambda *a, **kw: None
        comp.diagram_names = None
        comp.diagram_seen = False
        comp.spoke_turn = None
        comp.voice_id = None
        comp.answer_items = frozenset()
        comp.stamp = None
        comp.pending_turns = set()
        comp.reply_said = {}
        comp.voice_texts = {}
        comp.note_speech_queued = lambda *a, **kw: None
        comp.staged = False
        comp.staged_item = None
        comp.voice_steps = {}
        comp.scene_steps = 0
        comp.speech_rate = 0.05
        comp.step_loop = None
        comp.speech = lambda text, packed=False: {"text": text}
        comp.send_speech = lambda payload: None

        # Non-streamed watcher turn speaks via Companion.say() before settle_request() commits 'answered':
        comp.say("Another ResourceFlow lane just wrapped up.")
        with mock.patch.object(session.desk.PLATFORM, "screen_locked", return_value=True, create=True):
            self.assertEqual(ps._event_route("t-watch-whole", "request"), "desktop")
            self.assertFalse(ps._should_send_web_push("t-watch-whole"))

    def test_proactive_delivers_to_phone_when_mac_locked_or_idle_while_muting_desktop(self):
        import rook
        import session

        comp = rook.Companion.__new__(rook.Companion)
        comp.last_key = 0.0
        comp.last_request = 0.0
        comp.turn_source = "watch"
        ps = session.PhoneSession(comp)
        comp.phone = ps

        # 1. Locked Mac with NO paired SSE client and NO Web Push sub: stays held ("away").
        ps.server = types.SimpleNamespace(_streams_by_device={})
        ps.push_subs = types.SimpleNamespace(list=lambda: [])
        self.assertFalse(comp.matt_here(True))
        self.assertFalse(comp.proactive_reachable("watch", True))
        self.assertEqual(rook.delivery("watch", away=not comp.proactive_reachable("watch", True)), ("hold", "away"))

        # 2. Locked Mac + active phone SSE stream: startup, watch & timer all deliver (no startup HOL block), desktop stays muted!
        ps.server = types.SimpleNamespace(
            _streams_by_device={"dev-iphone": [types.SimpleNamespace(closed=False)]}
        )
        self.assertTrue(comp.proactive_reachable("startup", True))
        self.assertTrue(comp.proactive_reachable("watch", True))
        self.assertTrue(comp.proactive_reachable("timer", True))
        self.assertEqual(rook.delivery("startup", away=not comp.proactive_reachable("startup", True)), ("deliver", None))
        self.assertEqual(rook.delivery("watch", away=not comp.proactive_reachable("watch", True)), ("deliver", None))
        with mock.patch.object(session.desk.PLATFORM, "screen_locked", return_value=True, create=True):
            self.assertTrue(ps.is_away_routed())
            self.assertTrue(comp._away_routed_proactive())
            self.assertEqual(ps._event_route("t-watch-sse", "request"), "phone")

        # 2b. Native iOS briefly drops SSE in background during an active phone session (no Web Push sub):
        # proactive updates still deliver for SSE reconnect replay and keep desktop speakers muted!
        ps.server = types.SimpleNamespace(_streams_by_device={})
        ps.push_subs = types.SimpleNamespace(list=lambda: [])
        ps._phone_session_at = time.monotonic() - 30.0
        with mock.patch.object(session.desk.PLATFORM, "screen_locked", return_value=True, create=True), \
             mock.patch.object(session.desk.PLATFORM, "seconds_since_key", return_value=60.0, create=True), \
             mock.patch.object(session.desk.PLATFORM, "seconds_since_input", return_value=60.0, create=True):
            self.assertTrue(ps.can_deliver_away())
            self.assertTrue(comp.proactive_reachable("watch", True))
            self.assertTrue(ps.is_away_routed())
            self.assertTrue(comp._away_routed_proactive())
            self.assertEqual(ps._event_route("t-watch-bg-ios", "request"), "phone")
        ps._phone_session_at = None

        # 3. Locked Mac + Web Push subscription ONLY (no open SSE): watch delivers, Mac stays muted, Web Push fires!
        ps.server = types.SimpleNamespace(_streams_by_device={})
        ps.push_subs = types.SimpleNamespace(list=lambda: [{"endpoint": "https://web.push.apple.com/sub-1"}])
        self.assertTrue(comp.proactive_reachable("watch", True))
        with mock.patch.object(session.desk.PLATFORM, "screen_locked", return_value=True, create=True):
            self.assertTrue(ps.is_away_routed())
            self.assertTrue(comp._away_routed_proactive())
            self.assertEqual(ps._event_route("t-watch-push", "request"), "phone")
            self.assertTrue(ps._should_send_web_push("t-watch-push", "request"))

        # 4. Unlocked Mac idle past PRESENCE_SECONDS + Web Push: watch delivers & desktop speakers stay muted.
        with mock.patch.object(session.desk.PLATFORM, "screen_locked", return_value=False, create=True), \
             mock.patch.object(session.desk.PLATFORM, "seconds_since_key", return_value=900.0, create=True), \
             mock.patch.object(session.desk.PLATFORM, "seconds_since_input", return_value=900.0, create=True):
            self.assertFalse(comp.matt_here(False))
            self.assertTrue(comp.proactive_reachable("watch", False))
            self.assertTrue(comp._away_routed_proactive())
            self.assertEqual(ps._event_route("t-watch-idle", "request"), "phone")


if __name__ == "__main__":
    unittest.main()
