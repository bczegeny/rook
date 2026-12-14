"""Minimal, zero-dependency Bonjour / mDNS advertisement for Rook's phone server (`_rook._tcp`).

Uses Apple's built-in `/usr/bin/dns-sd` on macOS (Santa-safe system binary) and
`avahi-publish-service` on Linux when available. Quietly no-ops everywhere else.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys

SERVICE_TYPE = "_rook._tcp"
BONJOUR_ENV = "ROOK_BONJOUR"


def bonjour_enabled(environ=None) -> bool:
    """Return True unless ROOK_BONJOUR explicitly disables advertisement."""
    env = os.environ if environ is None else environ
    raw = str(env.get(BONJOUR_ENV, "")).strip().lower()
    return raw not in ("0", "false", "no", "off")


def default_service_name() -> str:
    """Return a clean human-friendly Bonjour instance name for this computer."""
    host = socket.gethostname().strip()
    if host.endswith(".local"):
        host = host[: -len(".local")]
    host = host.split(".")[0].strip()
    return f"Rook ({host})" if host else "Rook"


def build_advertise_command(
    service_name: str,
    port: int,
    *,
    scheme: str = "https",
    platform: str | None = None,
    which=None,
) -> list[str] | None:
    """Return the subprocess argv to advertise `_rook._tcp`, or None if unsupported."""
    if not isinstance(port, int) or port <= 0 or port > 65535:
        return None
    plat = sys.platform if platform is None else platform
    resolver = shutil.which if which is None else which
    clean_name = " ".join((service_name or "Rook").split()) or "Rook"
    clean_scheme = "https" if scheme == "https" else "http"
    txt = [f"scheme={clean_scheme}", "path=/"]

    if plat == "darwin":
        dns_sd = "/usr/bin/dns-sd" if os.path.exists("/usr/bin/dns-sd") else resolver("dns-sd")
        if not dns_sd:
            return None
        return [dns_sd, "-R", clean_name, SERVICE_TYPE, "local", str(port), *txt]

    if plat.startswith("linux"):
        avahi = resolver("avahi-publish-service")
        if not avahi:
            return None
        return [avahi, clean_name, SERVICE_TYPE, str(port), *txt]

    return None


class BonjourAdvertiser:
    """Manages a background `_rook._tcp` advertisement subprocess."""

    def __init__(self, port: int, *, scheme: str = "https", service_name: str | None = None):
        self.port = port
        self.scheme = scheme
        self.service_name = service_name or default_service_name()
        self._proc: subprocess.Popen | None = None

    def start(self) -> bool:
        if self._proc is not None and self._proc.poll() is None:
            return True
        if not bonjour_enabled():
            return False
        argv = build_advertise_command(self.service_name, self.port, scheme=self.scheme)
        if not argv:
            return False
        try:
            self._proc = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        except OSError:
            self._proc = None
            return False

    def stop(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
        except OSError:
            pass
