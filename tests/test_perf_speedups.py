import asyncio
import os
import struct
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

DESKTOP_DIR = Path(__file__).resolve().parent.parent / "desktop"
if str(DESKTOP_DIR) not in sys.path:
    sys.path.insert(0, str(DESKTOP_DIR))


class MailboxPerfTests(unittest.TestCase):
    def test_pre_turn_read_matches_three_separate_calls_and_caches_quick_check(self):
        import mailbox

        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "mailbox.db"
            now = 1_700_000_000.0
            mailbox.observe("reminder", "Check deploy", path=db)
            mailbox.focus_set(topic="deploy", now=now - 30, path=db)

            # First open verifies inode and records it in _CHECKED_INODES.
            f1, open1 = mailbox.open_with_focus(now, touch=True, path=db)
            self.assertIsNotNone(f1)
            self.assertEqual(f1["topic"], "deploy")
            self.assertEqual(len(open1), 1)
            self.assertEqual(open1[0]["summary"], "Check deploy")

            # Subsequent calls on the same inode must match and stay cached in _CHECKED_INODES.
            st = os.stat(db)
            self.assertIn((st.st_dev, st.st_ino, mailbox.SCHEMA_VERSION), mailbox._CHECKED_INODES)
            f2, open2 = mailbox.open_with_focus(now + 5, touch=True, path=db)
            self.assertEqual(f2["topic"], "deploy")
            self.assertEqual(len(open2), 1)

            # Swapping in a corrupt file on a new inode must STILL raise Unavailable!
            corrupt = Path(td) / "corrupt.db"
            corrupt.write_bytes(b"not sqlite")
            with self.assertRaises(mailbox.Unavailable):
                mailbox.open_with_focus(now, touch=True, path=corrupt)


class MacHotPathTests(unittest.TestCase):
    def test_mac_pid_commands_uses_libproc_without_spawning_ps(self):
        import desk

        if not desk.IS_MAC:
            self.skipTest("macOS-only libproc path")
        with mock.patch("subprocess.run", side_effect=AssertionError("ps must not be spawned")):
            cmds = desk._mac_pid_commands([os.getpid()])
        self.assertIn(os.getpid(), cmds)
        self.assertTrue(cmds[os.getpid()].endswith("python") or "python" in cmds[os.getpid()].lower())

    def test_mac_players_skips_osascript_when_coreaudio_shows_no_scriptable_output(self):
        import desk

        mac = desk._Mac()
        mac._player_pass.were_playing = False
        with mock.patch.object(mac, "_mac_scriptable_player_outputting", return_value=False), \
             mock.patch("subprocess.run", side_effect=AssertionError("osascript must not run when silent")):
            self.assertEqual(mac._mac_players(0.5), {})


class M4ACacheTests(unittest.TestCase):
    def test_handle_speech_caches_m4a_transcode_across_ios_range_requests(self):
        import server
        import speech

        async def run():
            with tempfile.TemporaryDirectory() as td:
                td_path = Path(td)
                pcm = struct.pack("<" + "h" * 2400, *([0] * 2400))
                ct, err = speech.encode_render(pcm, 24000, td_path / "c.ogg", threading.Event(), fmt="ogg")
                self.assertIsNone(err)
                ogg_bytes = (td_path / "c.ogg").read_bytes()

                store = server.DeviceStore(td_path / "devices.db").open()
                sess = types.SimpleNamespace(
                    snapshot=lambda d: {},
                    subscribe=lambda cb: None,
                    unsubscribe=lambda cb: None,
                    speech=lambda dev, sid: (ct, ogg_bytes) if sid == "clip-1" else None,
                )
                srv = server.Server(sess, store, port=0)
                dev = server.Device(id="dev-1", name="iPhone", created_at=0.0, last_seen=0.0)
                calls = []
                orig = server._transcode_bytes_to_m4a

                def counting_transcode(data):
                    calls.append(len(data))
                    return orig(data)

                sent = []
                async def fake_send_bytes(writer, status, body, ctype, headers=()):
                    sent.append((status, ctype, len(body)))
                srv._send_bytes = fake_send_bytes

                req1 = server._Request("GET", "/speech/clip-1", "format=m4a", "127.0.0.1:47326", {"range": ["bytes=0-1"]}, None, bytearray(), time.monotonic())
                req2 = server._Request("GET", "/speech/clip-1", "format=m4a", "127.0.0.1:47326", {}, None, bytearray(), time.monotonic())

                with mock.patch.object(server, "_transcode_bytes_to_m4a", side_effect=counting_transcode):
                    await srv._handle_speech(req1, dev, "clip-1", None)
                    await srv._handle_speech(req2, dev, "clip-1", None)

                # iOS sends two Range requests -> ffmpeg MUST only run ONCE!
                self.assertEqual(len(calls), 1, f"Expected 1 ffmpeg transcode, got {len(calls)}")
                self.assertEqual(sent[0][0], 206)
                self.assertEqual(sent[0][1], "audio/mp4")
                self.assertEqual(sent[1][0], 200)
                self.assertEqual(sent[1][1], "audio/mp4")

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
