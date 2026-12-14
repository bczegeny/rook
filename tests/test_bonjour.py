import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "desktop"))

import bonjour


class BonjourTests(unittest.TestCase):
    def test_bonjour_enabled_defaults_true_and_respects_opt_out(self):
        self.assertTrue(bonjour.bonjour_enabled({}))
        self.assertTrue(bonjour.bonjour_enabled({"ROOK_BONJOUR": "1"}))
        self.assertFalse(bonjour.bonjour_enabled({"ROOK_BONJOUR": "0"}))
        self.assertFalse(bonjour.bonjour_enabled({"ROOK_BONJOUR": "false"}))
        self.assertFalse(bonjour.bonjour_enabled({"ROOK_BONJOUR": "off"}))

    def test_build_advertise_command_macos_uses_dns_sd(self):
        argv = bonjour.build_advertise_command(
            "Rook (Studio)",
            47327,
            scheme="https",
            platform="darwin",
            which=lambda name: "/usr/bin/dns-sd" if name == "dns-sd" else None,
        )
        self.assertIsNotNone(argv)
        self.assertEqual(
            argv[1:],
            ["-R", "Rook (Studio)", "_rook._tcp", "local", "47327", "scheme=https", "path=/"],
        )

    def test_build_advertise_command_linux_uses_avahi(self):
        argv = bonjour.build_advertise_command(
            "Rook (Desk)",
            47326,
            scheme="http",
            platform="linux",
            which=lambda name: "/usr/bin/avahi-publish-service" if name == "avahi-publish-service" else None,
        )
        self.assertEqual(
            argv,
            ["/usr/bin/avahi-publish-service", "Rook (Desk)", "_rook._tcp", "47326", "scheme=http", "path=/"],
        )

    def test_build_advertise_command_returns_none_when_unavailable_or_bad_port(self):
        self.assertIsNone(
            bonjour.build_advertise_command(
                "Rook",
                47326,
                scheme="http",
                platform="linux",
                which=lambda _: None,
            )
        )
        self.assertIsNone(bonjour.build_advertise_command("Rook", 0, platform="darwin"))
        self.assertIsNone(bonjour.build_advertise_command("Rook", 70000, platform="darwin"))


if __name__ == "__main__":
    unittest.main()
