"""Zero-dependency RFC 8292 VAPID Web Push sender and subscription store for Rook PWA clients."""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


DEFAULT_VAPID_SUBJECT = os.environ.get("ROOK_VAPID_SUBJECT", "").strip() or "mailto:rook@example.com"


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _config_dir() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return base / "rook"


def _openssl_bin() -> str:
    path = shutil.which("openssl")
    if not path:
        raise RuntimeError("openssl is required for VAPID Web Push signing.")
    return path


def _der_sig_to_raw_rs(der: bytes, size: int = 32) -> bytes:
    """Convert an ASN.1 DER-encoded ECDSA signature into raw 64-byte (r || s) for JWT ES256."""
    if len(der) < 8 or der[0] != 0x30:
        raise ValueError("Invalid DER ECDSA signature")
    idx = 2
    if der[1] & 0x80:
        idx += der[1] & 0x7F
    if der[idx] != 0x02:
        raise ValueError("Expected INTEGER r")
    r_len = der[idx + 1]
    r_bytes = der[idx + 2 : idx + 2 + r_len]
    idx = idx + 2 + r_len
    if der[idx] != 0x02:
        raise ValueError("Expected INTEGER s")
    s_len = der[idx + 1]
    s_bytes = der[idx + 2 : idx + 2 + s_len]
    r_int = int.from_bytes(r_bytes, "big")
    s_int = int.from_bytes(s_bytes, "big")
    return r_int.to_bytes(size, "big") + s_int.to_bytes(size, "big")


def _extract_uncompressed_pub_from_pem(priv_pem: str) -> bytes:
    """Extract the 65-byte uncompressed P-256 public key point (0x04 || X || Y) from a private key PEM."""
    proc = subprocess.run(
        [_openssl_bin(), "ec", "-pubout", "-outform", "DER"],
        input=priv_pem.encode("utf-8"),
        capture_output=True,
        timeout=10,
    )
    if proc.returncode != 0 or len(proc.stdout) < 65:
        raise RuntimeError(f"openssl ec -pubout failed: {proc.stderr.decode('utf-8', 'replace').strip()}")
    # SubjectPublicKeyInfo for P-256 ends with the 65-byte uncompressed point starting with 0x04.
    pub = proc.stdout[-65:]
    if pub[0] != 0x04:
        raise ValueError("Unexpected P-256 public key format")
    return pub


def _write_json_0600(path: Path, payload: dict | list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(json.dumps(payload, indent=2).encode("utf-8"))
    os.replace(tmp, path)


class VapidStore:
    """Generates and persists a P-256 VAPID keypair and signs RFC 8292 ES256 Authorization headers."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path else (_config_dir() / "vapid.json")
        self._lock = threading.Lock()
        self._private_pem: str | None = None
        self._public_b64u: str | None = None
        self._jwt_cache: dict[tuple[str, str, int, int], str] = {}

    def ensure(self) -> tuple[str, str]:
        with self._lock:
            if self._private_pem and self._public_b64u:
                return self._private_pem, self._public_b64u
            if self.path.is_file():
                try:
                    data = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and data.get("private_pem") and data.get("public_key"):
                        self._private_pem = str(data["private_pem"])
                        self._public_b64u = str(data["public_key"])
                        return self._private_pem, self._public_b64u
                except Exception:
                    pass
            proc = subprocess.run(
                [_openssl_bin(), "ecparam", "-name", "prime256v1", "-genkey", "-noout"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if proc.returncode != 0 or "BEGIN EC PRIVATE KEY" not in proc.stdout:
                raise RuntimeError(f"openssl ecparam failed: {proc.stderr.strip()}")
            priv_pem = proc.stdout
            pub_b64u = _b64u(_extract_uncompressed_pub_from_pem(priv_pem))
            _write_json_0600(self.path, {"private_pem": priv_pem, "public_key": pub_b64u})
            self._private_pem = priv_pem
            self._public_b64u = pub_b64u
            return priv_pem, pub_b64u

    @property
    def public_key(self) -> str:
        _, pub = self.ensure()
        return pub

    def auth_header(self, endpoint: str, subject: str | None = None, exp_seconds: int = 3600) -> str:
        priv_pem, pub_b64u = self.ensure()
        sub = (subject or os.environ.get("ROOK_VAPID_SUBJECT", "").strip() or DEFAULT_VAPID_SUBJECT)
        parsed = urllib.parse.urlsplit(endpoint)
        aud = f"{parsed.scheme}://{parsed.netloc}"
        now = int(time.time())
        # Cache signed ES256 JWT per ~30-minute bucket (or exp_seconds // 2 for shorter expiries) so burst pushes
        # reuse the signed token without forking openssl on every request while remaining valid past the bucket.
        bucket_secs = min(1800, max(60, exp_seconds // 2))
        bucket = now // bucket_secs
        cache_key = (aud, sub, exp_seconds, bucket)
        with self._lock:
            cached = self._jwt_cache.get(cache_key)
            if cached is not None:
                return cached
        exp = (bucket + 1) * bucket_secs + max(exp_seconds - bucket_secs, 60)
        header = _b64u(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode("utf-8"))
        claims = _b64u(
            json.dumps(
                {"aud": aud, "exp": exp, "sub": sub},
                separators=(",", ":"),
            ).encode("utf-8")
        )
        signing_input = f"{header}.{claims}".encode("ascii")
        with tempfile.NamedTemporaryFile("wb", delete=False) as kf:
            kf.write(priv_pem.encode("utf-8"))
            key_file = kf.name
        try:
            proc = subprocess.run(
                [_openssl_bin(), "dgst", "-sha256", "-sign", key_file],
                input=signing_input,
                capture_output=True,
                timeout=10,
            )
            if proc.returncode != 0 or not proc.stdout:
                raise RuntimeError(f"openssl dgst sign failed: {proc.stderr.decode('utf-8', 'replace').strip()}")
        finally:
            try:
                os.unlink(key_file)
            except OSError:
                pass
        sig = _b64u(_der_sig_to_raw_rs(proc.stdout))
        token_hdr = f"vapid t={header}.{claims}.{sig}, k={pub_b64u}"
        with self._lock:
            # Drop stale buckets for this (aud, sub, exp_seconds) and bound total cache entries.
            stale = [k for k in self._jwt_cache if k[:3] == (aud, sub, exp_seconds) and k[3] != bucket]
            for k in stale:
                self._jwt_cache.pop(k, None)
            self._jwt_cache[cache_key] = token_hdr
            if len(self._jwt_cache) > 64:
                self._jwt_cache.pop(next(iter(self._jwt_cache)))
        return token_hdr


class SubscriptionStore:
    """Stores paired Web Push subscriptions per endpoint in mode-0600 JSON."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path else (_config_dir() / "push-subscriptions.json")
        self._lock = threading.Lock()

    def _load(self) -> dict[str, dict]:
        if not self.path.is_file():
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def add(self, device_id: str, subscription: dict, user_agent: str = "") -> dict:
        endpoint = str(subscription.get("endpoint") or "").strip()
        parsed = urllib.parse.urlsplit(endpoint)
        if parsed.scheme != "https" or not parsed.netloc:
            raise ValueError("Subscription endpoint must be a valid https:// URL.")
        keys = subscription.get("keys") if isinstance(subscription.get("keys"), dict) else {}
        entry = {
            "device_id": device_id,
            "endpoint": endpoint,
            "keys": {"p256dh": str(keys.get("p256dh") or ""), "auth": str(keys.get("auth") or "")},
            "user_agent": user_agent[:200],
            "updated_at": time.time(),
        }
        with self._lock:
            subs = self._load()
            subs[endpoint] = entry
            _write_json_0600(self.path, subs)
        return entry

    def remove(self, endpoint: str) -> bool:
        with self._lock:
            subs = self._load()
            if endpoint not in subs:
                return False
            del subs[endpoint]
            _write_json_0600(self.path, subs)
            return True

    def list(self) -> list[dict]:
        with self._lock:
            return list(self._load().values())


def send_push(
    subscription: dict,
    vapid: VapidStore,
    *,
    subject: str | None = None,
    ttl: int = 300,
    urgency: str = "high",
    timeout: float = 8.0,
) -> tuple[int, str]:
    """Send an RFC 8292 VAPID wake push (empty body; zero PII/content ever leaves the LAN to push servers).

    Returns (http_status, detail). A 404 or 410 indicates the subscription expired and should be pruned.
    """
    endpoint = str(subscription.get("endpoint") or "").strip()
    auth = vapid.auth_header(endpoint, subject=subject)
    req = urllib.request.Request(
        endpoint,
        data=b"",
        method="POST",
        headers={
            "Authorization": auth,
            "TTL": str(int(ttl)),
            "Urgency": urgency,
            "Content-Length": "0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.status), ""
    except urllib.error.HTTPError as err:
        detail = (err.read(200) or b"").decode("utf-8", "replace").strip()
        return int(err.code), detail
    except Exception as exc:
        return 0, str(exc)


def notify_all(
    store: SubscriptionStore,
    vapid: VapidStore,
    *,
    ttl: int = 300,
    urgency: str = "high",
) -> dict[str, int]:
    """Send a wake push to all subscribed PWA clients and prune expired (404/410) endpoints."""
    sent = failed = pruned = 0
    for sub in store.list():
        status, detail = send_push(sub, vapid, ttl=ttl, urgency=urgency)
        if 200 <= status < 300:
            sent += 1
        elif status in (404, 410):
            store.remove(sub["endpoint"])
            pruned += 1
            print(f"rook: webpush pruned expired subscription ({status})", file=sys.stderr)
        else:
            failed += 1
            host = urllib.parse.urlsplit(sub.get("endpoint") or "").netloc
            print(f"rook: webpush failed ({status}) for {host}: {detail}", file=sys.stderr)
    return {"sent": sent, "failed": failed, "pruned": pruned}
