import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

DESKTOP_DIR = Path(__file__).resolve().parent.parent / "desktop"
if str(DESKTOP_DIR) not in sys.path:
    sys.path.insert(0, str(DESKTOP_DIR))


class PiJsonlTailingTests(unittest.TestCase):
    def test_pi_entries_and_session_tail_incrementally_and_handle_truncation(self):
        import herdr

        with tempfile.TemporaryDirectory() as td:
            log = Path(td) / "session.jsonl"
            line1 = json.dumps({"type": "session", "id": "s1", "cwd": "/tmp/work"}) + "\n"
            line2 = json.dumps({"id": "e1", "type": "message", "message": {"role": "user", "content": [{"type": "text", "text": "hello"}]}}) + "\n"
            log.write_text(line1 + line2, encoding="utf-8")

            # 1. Initial read parses both lines.
            entries1 = herdr.pi_entries(log)
            self.assertEqual([e["id"] for e in entries1], ["e1"])
            sid, name, cwd, msgs = herdr.pi_session(log)
            self.assertEqual((sid, cwd, msgs), ("s1", "/tmp/work", [("user", "hello")]))

            # 2. Unchanged file must hit mtime+size cache with ZERO open() calls!
            with mock.patch("builtins.open", side_effect=AssertionError("must not re-open unchanged file")):
                self.assertEqual([e["id"] for e in herdr.pi_entries(log)], ["e1"])
                self.assertEqual(herdr.pi_session(log)[3], [("user", "hello")])

            # 3. Partial line being written by Pi is skipped without advancing past it; once completed it parses!
            partial = '{"id": "e2", "type": "message", "message": {"role": "assistant"'
            with open(log, "a", encoding="utf-8") as fh:
                fh.write(partial)
            self.assertEqual([e["id"] for e in herdr.pi_entries(log)], ["e1"])
            with open(log, "a", encoding="utf-8") as fh:
                fh.write(', "content": [{"type": "text", "text": "hi there"}]}}\n')
            entries2 = herdr.pi_entries(log)
            self.assertEqual([e["id"] for e in entries2], ["e1", "e2"])
            self.assertEqual(herdr.pi_session(log)[3], [("user", "hello"), ("assistant", "hi there")])

            # 4. File truncation resets cleanly to byte 0.
            line_new = json.dumps({"id": "e99", "type": "message", "message": {"role": "user", "content": [{"type": "text", "text": "fresh"}]}}) + "\n"
            log.write_text(line1 + line_new, encoding="utf-8")
            entries3 = herdr.pi_entries(log)
            self.assertEqual([e["id"] for e in entries3], ["e99"])
            self.assertEqual(herdr.pi_session(log)[3], [("user", "fresh")])


class VapidJwtCacheTests(unittest.TestCase):
    def test_auth_header_caches_per_audience_and_rotates_on_next_bucket(self):
        import webpush

        with tempfile.TemporaryDirectory() as td:
            vapid = webpush.VapidStore(Path(td) / "vapid.json")
            vapid.ensure()  # Generate keypair once before counting signing calls.

            sign_calls = []
            orig_run = webpush.subprocess.run

            def counting_run(*args, **kwargs):
                sign_calls.append(args[0])
                return orig_run(*args, **kwargs)

            base_now = 1_800_000_000.0
            with mock.patch.object(webpush.subprocess, "run", side_effect=counting_run), \
                 mock.patch.object(webpush.time, "time", return_value=base_now):
                h1 = vapid.auth_header("https://web.push.apple.com/sub-a")
                h2 = vapid.auth_header("https://web.push.apple.com/sub-b")  # Same aud -> cache hit!
                h3 = vapid.auth_header("https://fcm.googleapis.com/fcm/send/xyz")  # Different aud -> signs once.
                self.assertEqual(h1, h2)
                self.assertNotEqual(h1, h3)
                self.assertEqual(len(sign_calls), 2)

            # Advance time past the 30-min bucket -> re-signs cleanly.
            with mock.patch.object(webpush.subprocess, "run", side_effect=counting_run), \
                 mock.patch.object(webpush.time, "time", return_value=base_now + 1805.0):
                h4 = vapid.auth_header("https://web.push.apple.com/sub-a")
                self.assertNotEqual(h4, h1)
                self.assertEqual(len(sign_calls), 3)


if __name__ == "__main__":
    unittest.main()
