"""Rook-managed local HTTPS (Root CA + auto-renewed leaf cert + iOS .mobileconfig) with zero pip dependencies."""

from __future__ import annotations

import base64
import datetime as dt
import html
import ipaddress
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path

DEFAULT_TLS_PORT = 47327
LEAF_VALID_DAYS = 365  # Safely under Apple's 398-day maximum TLS leaf certificate lifetime.
CA_VALID_DAYS = 3650
RENEW_BEFORE_DAYS = 30


@dataclass(frozen=True)
class LocalTlsBundle:
    cert_path: Path
    key_path: Path
    ca_cert_path: Path | None
    hostnames: tuple[str, ...]
    ips: tuple[str, ...]
    external: bool = False


def _config_dir() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return base / "rook" / "tls"


def local_hostname() -> str:
    """Return a clean `<host>.local` name for LAN mDNS/Bonjour access.

    On macOS, prefer `scutil --get LocalHostName` (the real Bonjour mDNS name) over `socket.gethostname()`,
    which can differ from the advertised `.local` name.
    """
    raw = ""
    if sys.platform == "darwin":
        try:
            proc = subprocess.run(
                ["scutil", "--get", "LocalHostName"],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                raw = proc.stdout.strip().lower()
        except Exception:
            pass
    if not raw:
        raw = (socket.gethostname() or "rook").strip().lower()
    if raw.endswith(".local"):
        return raw
    short = raw.split(".", 1)[0] or "rook"
    safe = "".join(ch for ch in short if ch.isalnum() or ch == "-").strip("-") or "rook"
    return f"{safe}.local"


def _parse_ipv4_lines(text: str) -> set[str]:
    """Extract non-loopback, non-link-local IPv4 addresses from `ifconfig` or `ip -4 addr` output."""
    found: set[str] = set()
    for match in re.finditer(r"\binet\s+(\d{1,3}(?:\.\d{1,3}){3})(?:/\d+)?\b", text):
        raw = match.group(1)
        try:
            addr = ipaddress.IPv4Address(raw)
        except ValueError:
            continue
        if addr.is_loopback or addr.is_link_local or addr.is_unspecified or addr.is_multicast:
            continue
        found.add(str(addr))
    return found


def detect_lan_ips() -> tuple[str, ...]:
    """Discover all active non-loopback, non-link-local IPv4 addresses across all interfaces."""
    found: set[str] = set()
    # 1. Enumerate every active interface (catches both Wi-Fi and Ethernet simultaneously).
    for cmd in (["ifconfig"], ["ip", "-4", "addr", "show"]):
        exe = shutil.which(cmd[0])
        if not exe:
            continue
        try:
            proc = subprocess.run([exe, *cmd[1:]], capture_output=True, text=True, timeout=3)
            if proc.returncode == 0 and proc.stdout:
                found |= _parse_ipv4_lines(proc.stdout)
                if found:
                    break
        except Exception:
            pass
    # 2. Fallback / supplement via default-route UDP probe and host address info.
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 80))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127.") and not ip.startswith("169.254."):
                found.add(ip)
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and not ip.startswith("169.254."):
                found.add(ip)
    except OSError:
        pass
    return tuple(sorted(found))


def _openssl_bin() -> str:
    path = shutil.which("openssl")
    if not path:
        raise RuntimeError("openssl is required to generate local HTTPS certificates.")
    return path


def _run_openssl(args: list[str]) -> str:
    proc = subprocess.run([_openssl_bin(), *args], capture_output=True, text=True, timeout=20)
    if proc.returncode != 0:
        raise RuntimeError(f"openssl {' '.join(args[:2])} failed: {(proc.stderr or proc.stdout).strip()}")
    return proc.stdout


def _cert_needs_renewal(cert_path: Path, expected_sans: set[str]) -> bool:
    if not cert_path.is_file():
        return True
    try:
        out = _run_openssl(["x509", "-in", str(cert_path), "-noout", "-enddate", "-ext", "subjectAltName"])
    except Exception:
        return True
    end_line = next((line for line in out.splitlines() if line.startswith("notAfter=")), "")
    if not end_line:
        return True
    try:
        expiry = dt.datetime.strptime(end_line.split("=", 1)[1].strip(), "%b %d %H:%M:%S %Y %Z").replace(
            tzinfo=dt.timezone.utc
        )
    except ValueError:
        return True
    if expiry - dt.datetime.now(dt.timezone.utc) < dt.timedelta(days=RENEW_BEFORE_DAYS):
        return True
    out_lower = out.lower()
    return any(san.lower() not in out_lower for san in expected_sans)


def _write_mode_0600(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    os.replace(tmp, path)


def ensure_local_tls(
    cert_dir: Path | str | None = None,
    hostnames: list[str] | tuple[str, ...] | None = None,
    ips: list[str] | tuple[str, ...] | None = None,
    override_cert: Path | str | None = None,
    override_key: Path | str | None = None,
) -> LocalTlsBundle:
    """Ensure a valid local HTTPS cert/key exists.

    If override_cert + override_key are provided (e.g. Let's Encrypt DNS-01 or custom reverse-proxy cert),
    use them directly without generating a local CA. Otherwise, maintain a persistent Rook Local Root CA
    and auto-renewed 365-day leaf cert covering localhost, `<host>.local`, and current LAN IPv4s.
    """
    ext_cert = str(override_cert or os.environ.get("ROOK_TLS_CERT", "")).strip()
    ext_key = str(override_key or os.environ.get("ROOK_TLS_KEY", "")).strip()
    if ext_cert and ext_key:
        cp, kp = Path(ext_cert).expanduser(), Path(ext_key).expanduser()
        if cp.is_file() and kp.is_file():
            return LocalTlsBundle(
                cert_path=cp,
                key_path=kp,
                ca_cert_path=None,
                hostnames=tuple(sorted(set(hostnames or (local_hostname(),)))),
                ips=tuple(sorted(set(ips or detect_lan_ips()))),
                external=True,
            )

    root = Path(cert_dir) if cert_dir else _config_dir()
    root.mkdir(parents=True, exist_ok=True)
    ca_key = root / "ca.key"
    ca_crt = root / "ca.crt"
    srv_key = root / "server.key"
    srv_crt = root / "server.crt"

    dns_names = tuple(sorted({"localhost", local_hostname(), *(hostnames or ())}))
    ip_addrs = tuple(sorted({"127.0.0.1", *(ips if ips is not None else detect_lan_ips())}))
    valid_ips: list[str] = []
    for raw_ip in ip_addrs:
        try:
            valid_ips.append(str(ipaddress.ip_address(raw_ip)))
        except ValueError:
            continue
    ip_tuple = tuple(sorted(set(valid_ips)))

    if not ca_key.is_file() or not ca_crt.is_file():
        with tempfile.TemporaryDirectory() as td:
            ca_cfg = Path(td) / "ca.cnf"
            ca_cfg.write_text(
                "[req]\n"
                "distinguished_name = dn\n"
                "x509_extensions = v3_ca\n"
                "prompt = no\n"
                "[dn]\n"
                "CN = Rook Local Root CA\n"
                "O = Rook\n"
                "[v3_ca]\n"
                "subjectKeyIdentifier = hash\n"
                "authorityKeyIdentifier = keyid:always,issuer\n"
                "basicConstraints = critical,CA:TRUE,pathlen:0\n"
                "keyUsage = critical,digitalSignature,cRLSign,keyCertSign\n",
                encoding="utf-8",
            )
            tmp_key = Path(td) / "ca.key"
            tmp_crt = Path(td) / "ca.crt"
            _run_openssl([
                "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                "-nodes", "-days", str(CA_VALID_DAYS), "-config", str(ca_cfg),
                "-keyout", str(tmp_key), "-out", str(tmp_crt),
            ])
            _write_mode_0600(ca_key, tmp_key.read_bytes())
            ca_crt.write_bytes(tmp_crt.read_bytes())

    expected_sans = {f"DNS:{name}" for name in dns_names} | {f"IP Address:{ip}" for ip in ip_tuple}
    if not srv_key.is_file() or _cert_needs_renewal(srv_crt, expected_sans):
        san_entries = [f"DNS:{name}" for name in dns_names] + [f"IP:{ip}" for ip in ip_tuple]
        with tempfile.TemporaryDirectory() as td:
            csr_path = Path(td) / "server.csr"
            ext_path = Path(td) / "server.ext"
            tmp_key = Path(td) / "server.key"
            tmp_crt = Path(td) / "server.crt"
            ext_path.write_text(
                "basicConstraints = critical,CA:FALSE\n"
                "keyUsage = critical,digitalSignature,keyEncipherment\n"
                "extendedKeyUsage = serverAuth\n"
                f"subjectAltName = {','.join(san_entries)}\n",
                encoding="utf-8",
            )
            _run_openssl([
                "req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                "-nodes", "-subj", f"/CN={dns_names[0]}/O=Rook",
                "-keyout", str(tmp_key), "-out", str(csr_path),
            ])
            _run_openssl([
                "x509", "-req", "-in", str(csr_path), "-CA", str(ca_crt), "-CAkey", str(ca_key),
                "-CAcreateserial", "-out", str(tmp_crt), "-days", str(LEAF_VALID_DAYS),
                "-sha256", "-extfile", str(ext_path),
            ])
            _write_mode_0600(srv_key, tmp_key.read_bytes())
            srv_crt.write_bytes(tmp_crt.read_bytes())

    return LocalTlsBundle(
        cert_path=srv_crt,
        key_path=srv_key,
        ca_cert_path=ca_crt,
        hostnames=dns_names,
        ips=ip_tuple,
        external=False,
    )


def build_ssl_context(cert_path: Path | str, key_path: Path | str) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
    return ctx


def pem_to_der(pem_bytes: bytes) -> bytes:
    lines = [
        line.strip()
        for line in pem_bytes.decode("ascii").splitlines()
        if line.strip() and not line.strip().startswith("-----")
    ]
    return base64.b64decode("".join(lines))


def build_mobileconfig(ca_pem: bytes, label: str = "Rook Local Root CA") -> bytes:
    """Build an iOS/macOS .mobileconfig XML profile for one-tap Root CA installation."""
    der_b64 = base64.b64encode(pem_to_der(ca_pem)).decode("ascii")
    cert_uuid = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"rook.local.ca.{der_b64[:32]}")).upper()
    root_uuid = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"rook.local.profile.{der_b64[:32]}")).upper()
    safe_label = html.escape(label)
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>PayloadContent</key>
  <array>
    <dict>
      <key>PayloadCertificateFileName</key>
      <string>rook-ca.cer</string>
      <key>PayloadContent</key>
      <data>{der_b64}</data>
      <key>PayloadDescription</key>
      <string>Trust Rook local HTTPS on your home network and VPN.</string>
      <key>PayloadDisplayName</key>
      <string>{safe_label}</string>
      <key>PayloadIdentifier</key>
      <string>com.rook.local-ca.cert</string>
      <key>PayloadType</key>
      <string>com.apple.security.root</string>
      <key>PayloadUUID</key>
      <string>{cert_uuid}</string>
      <key>PayloadVersion</key>
      <integer>1</integer>
    </dict>
  </array>
  <key>PayloadDescription</key>
  <string>Installs the Rook Local Root CA so Safari, Chrome, and PWA alerts trust Rook over local HTTPS.</string>
  <key>PayloadDisplayName</key>
  <string>{safe_label}</string>
  <key>PayloadIdentifier</key>
  <string>com.rook.local-ca</string>
  <key>PayloadOrganization</key>
  <string>Rook</string>
  <key>PayloadType</key>
  <string>Configuration</string>
  <key>PayloadUUID</key>
  <string>{root_uuid}</string>
  <key>PayloadVersion</key>
  <integer>1</integer>
</dict>
</plist>
"""
    return xml.encode("utf-8")


def render_cert_help_html(https_urls: list[str] | tuple[str, ...]) -> bytes:
    """Render a clean pairing & certificate trust helper page for iOS, Android, and macOS."""
    links = "".join(
        f'<li><a href="{html.escape(u)}">{html.escape(u)}</a></li>' for u in https_urls if u
    ) or "<li>Use your Rook HTTPS URL</li>"
    page = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Trust Rook Local HTTPS</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      max-width: 680px; margin: 32px auto; padding: 0 20px; line-height: 1.55;
      background: #0e1116; color: #e6edf3; }}
    .card {{ background: #161b22; border: 1px solid #2a313c; border-radius: 12px; padding: 18px 20px; margin: 16px 0; }}
    a.btn {{ display: inline-block; background: #2f81f7; color: #fff; text-decoration: none;
      padding: 10px 16px; border-radius: 8px; font-weight: 600; margin: 6px 8px 6px 0; }}
    a {{ color: #58a6ff; }}
    code {{ background: #1c222b; padding: 2px 6px; border-radius: 5px; }}
  </style>
</head>
<body>
  <h1>Trust Rook Local HTTPS</h1>
  <p>Install this computer's Rook Local Root CA once so your iPhone, Android phone, or Mac trusts Rook over HTTPS on your home LAN and VPN (Teleport, Tailscale, WireGuard) — enabling PWA install, microphone access, and Web Push alerts.</p>
  <div class="card">
    <h2>1. Download Certificate</h2>
    <a class="btn" href="/cert/rook-ca.mobileconfig">iPhone / iPad / Mac (.mobileconfig)</a>
    <a class="btn" href="/cert/rook-ca.crt">Android / Linux (.crt)</a>
  </div>
  <div class="card">
    <h2>2. Enable Trust (One-Time)</h2>
    <ul>
      <li><strong>iPhone / iPad:</strong> Tap <em>Allow</em> → open <strong>Settings → General → VPN &amp; Device Management</strong> → install <em>Rook Local Root CA</em> → then open <strong>Settings → General → About → Certificate Trust Settings</strong> and toggle <strong>Full Trust</strong> ON.</li>
      <li><strong>Android:</strong> Open <strong>Settings → Security → Encryption &amp; credentials → Install a certificate → CA certificate</strong> and pick <code>rook-ca.crt</code>.</li>
      <li><strong>macOS:</strong> Double-click the downloaded profile or <code>.crt</code> and set <em>Always Trust</em> in Keychain Access.</li>
    </ul>
  </div>
  <div class="card">
    <h2>3. Add to Home Screen First, Then Pair Once</h2>
    <ul>{links}</ul>
    <p><strong>iPhone / iPad:</strong> Open the HTTPS link above in Safari, tap <strong>Share → Add to Home Screen first</strong> (before pairing), then open the installed <strong>Rook</strong> app from your Home Screen to pair once and tap <strong>Enable Alerts</strong>. <em>(iOS keeps Safari and Home Screen app cookies separate, so adding to Home Screen first avoids pairing twice.)</em></p>
    <p><strong>Android / Desktop:</strong> Open the HTTPS link, pair, use <strong>Install App</strong>, and tap <strong>Enable Alerts</strong>.</p>
  </div>
</body>
</html>
"""
    return page.encode("utf-8")
