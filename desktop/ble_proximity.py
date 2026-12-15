"""Mac-side Bluetooth LE proximity tracker and opt-in CoreBluetooth scanner.

Uses only Python stdlib plus Apple-signed `/usr/bin/osascript -l JavaScript` (`ObjC.import("CoreBluetooth")`)
so it needs zero pip dependencies and never ships an unsigned native binary.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import threading
import time

ROOK_BEACON_SERVICE_UUID = "7E57C0DE-524F-4F4B-0001-000000000001"

_OSASCRIPT_BIN = "/usr/bin/osascript"


def _build_jxa_scanner_script(service_uuid: str) -> str:
    """Return a JXA script that scans for `service_uuid` and emits JSON lines to stdout."""
    uuid_literal = json.dumps(service_uuid)
    return f"""
ObjC.import("Foundation");
ObjC.import("CoreBluetooth");
ObjC.import("stdlib");

var TARGET_UUID = {uuid_literal};

function emit(obj) {{
  var line = JSON.stringify(obj) + "\\n";
  var data = $(line).dataUsingEncoding($.NSUTF8StringEncoding);
  $.NSFileHandle.fileHandleWithStandardOutput.writeData(data);
}}

ObjC.registerSubclass({{
  name: "RookBleCentralDelegate",
  superclass: "NSObject",
  protocols: ["CBCentralManagerDelegate"],
  methods: {{
    "centralManagerDidUpdateState:": {{
      types: ["void", ["id"]],
      implementation: function(central) {{
        var st = Number(central.state);
        if (st === 5) {{
          var uuid = $.CBUUID.UUIDWithString($(TARGET_UUID));
          var scanOpts = $.NSDictionary.dictionaryWithObjectForKey(
            $.NSNumber.numberWithBool(true),
            $.CBCentralManagerScanOptionAllowDuplicatesKey
          );
          central.scanForPeripheralsWithServicesOptions($([uuid]), scanOpts);
        }} else if (st === 4) {{
          emit({{error: "Bluetooth is off"}});
        }} else if (st === 3) {{
          emit({{error: "Bluetooth permission denied"}});
          $.exit(0);
        }} else if (st === 2) {{
          emit({{error: "Bluetooth LE is unsupported on this Mac"}});
          $.exit(0);
        }}
      }}
    }},
    "centralManager:didDiscoverPeripheral:advertisementData:RSSI:": {{
      types: ["void", ["id", "id", "id", "id"]],
      implementation: function(central, peripheral, advData, rssi) {{
        emit({{rssi: Number(rssi.intValue)}});
      }}
    }}
  }}
}});

var delegate = $.RookBleCentralDelegate.alloc.init;
var initOpts = $.NSDictionary.dictionaryWithObjectForKey(
  $.NSNumber.numberWithBool(false),
  $.CBCentralManagerOptionShowPowerAlertKey
);
var manager = $.CBCentralManager.alloc.initWithDelegateQueueOptions(delegate, $(), initOpts);
$.NSRunLoop.currentRunLoop.run();
"""


DEFAULT_AWAY_RSSI = -70.0  # ~8-10+ ft away across the room or another room.
DEFAULT_NEAR_RSSI = -60.0  # ~0-4 ft right at the laptop desk (10 dB hysteresis prevents flapping).


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        val = float(raw)
        return val if math.isfinite(val) else default
    except ValueError:
        return default


class ProximityTracker:
    """EMA-smoothed BLE RSSI proximity tracker with hysteresis and lost-beacon timeout."""

    def __init__(
        self,
        away_rssi: float | None = None,
        near_rssi: float | None = None,
        alpha: float = 0.35,
        lost_seconds: float = 12.0,
        away_stale_seconds: float = 300.0,
    ) -> None:
        self.away_rssi = _env_float("ROOK_BLE_AWAY_RSSI", DEFAULT_AWAY_RSSI) if away_rssi is None else float(away_rssi)
        self.near_rssi = _env_float("ROOK_BLE_NEAR_RSSI", DEFAULT_NEAR_RSSI) if near_rssi is None else float(near_rssi)
        self.alpha = float(alpha)
        self.lost_seconds = float(lost_seconds)
        self.away_stale_seconds = float(away_stale_seconds)

        self._lock = threading.Lock()
        self._smoothed: float | None = None
        self._state: str = "unknown"
        self._last_seen: float | None = None
        self._last_rssi: float | None = None
        self._observations: int = 0

    def _effective_state_locked(self, stamp: float) -> str:
        if self._last_seen is None:
            return "unknown"
        age = stamp - self._last_seen
        if self._state == "near" and age >= self.lost_seconds:
            # On iOS, locking a phone sitting right on the desk pauses BLE advertising while RSSI was still strong
            # (>= near_rssi). Only treat silence as "away" if RSSI had already weakened below near_rssi as the user
            # walked away; otherwise degrade to "unknown" so Rook stays on desktop speakers.
            if self._smoothed is not None and self._smoothed < self.near_rssi:
                return "away"
            return "unknown"
        if self._state == "away" and age >= self.away_stale_seconds:
            # Never keep an hours-old walk-away sample stuck as "away" once the beacon has gone silent.
            return "unknown"
        return self._state

    def clear_stale_away(self, now: float | None = None) -> None:
        """Reset a stale 'away' state back to 'unknown' when the owner actively uses the desktop."""
        stamp = time.monotonic() if now is None else float(now)
        with self._lock:
            if self._state == "away" and (self._last_seen is None or (stamp - self._last_seen) >= self.lost_seconds):
                self._state = "unknown"

    def observe(self, rssi, now: float | None = None) -> str:
        """Record one RSSI sample (dBm) and return the updated proximity state."""
        stamp = time.monotonic() if now is None else float(now)
        if isinstance(rssi, bool) or not isinstance(rssi, (int, float)):
            return self.state(now=stamp)
        value = float(rssi)
        if not math.isfinite(value) or value == 127.0 or value >= 0.0:
            return self.state(now=stamp)

        with self._lock:
            if (
                self._last_seen is not None
                and self._state == "near"
                and (stamp - self._last_seen) >= self.lost_seconds
            ):
                self._state = "away" if (self._smoothed is not None and self._smoothed < self.near_rssi) else "unknown"

            if self._smoothed is None:
                self._smoothed = value
            else:
                self._smoothed = self.alpha * value + (1.0 - self.alpha) * self._smoothed

            self._last_seen = stamp
            self._last_rssi = value
            self._observations += 1

            if self._smoothed >= self.near_rssi:
                self._state = "near"
            elif self._smoothed <= self.away_rssi:
                self._state = "away"
            # Inside (away_rssi, near_rssi): hold current state to prevent flapping.
            return self._state

    def state(self, now: float | None = None) -> str:
        """Return `"unknown"`, `"near"`, or `"away"`."""
        stamp = time.monotonic() if now is None else float(now)
        with self._lock:
            return self._effective_state_locked(stamp)

    def is_away(self, now: float | None = None) -> bool:
        return self.state(now=now) == "away"

    def is_near(self, now: float | None = None) -> bool:
        return self.state(now=now) == "near"

    def status(self, now: float | None = None) -> dict:
        """Return a diagnostic snapshot of the tracker state."""
        stamp = time.monotonic() if now is None else float(now)
        with self._lock:
            age = None if self._last_seen is None else max(0.0, stamp - self._last_seen)
            return {
                "state": self._effective_state_locked(stamp),
                "smoothed_rssi": self._smoothed,
                "last_rssi": self._last_rssi,
                "age_seconds": age,
                "observations": self._observations,
                "near_rssi": self.near_rssi,
                "away_rssi": self.away_rssi,
                "lost_seconds": self.lost_seconds,
            }


class MacBleScanner:
    """Opt-in macOS background CoreBluetooth scanner powered by Apple-signed osascript (JXA)."""

    def __init__(
        self,
        tracker: ProximityTracker,
        service_uuid: str = ROOK_BEACON_SERVICE_UUID,
    ) -> None:
        self.tracker = tracker
        self.service_uuid = service_uuid
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._thread: threading.Thread | None = None
        self._stopping = False
        self._logged_error = False

    def _log_once(self, message: str) -> None:
        if not self._logged_error:
            self._logged_error = True
            print(f"rook: BLE proximity scanner: {message}", file=sys.stderr)

    def _handle_output_line(self, line: str) -> None:
        raw = line.strip()
        if not raw:
            return
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return
        if not isinstance(payload, dict):
            return
        if "rssi" in payload:
            self.tracker.observe(payload.get("rssi"))
        elif "error" in payload:
            self._log_once(str(payload["error"]))

    def start(self) -> bool:
        """Start the background scanner on macOS. Returns False cleanly if unavailable."""
        if sys.platform != "darwin":
            return False
        if not os.path.isfile(_OSASCRIPT_BIN):
            self._log_once("osascript not found; BLE proximity disabled.")
            return False

        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return True
            self._stopping = False
            self._logged_error = False
            script = _build_jxa_scanner_script(self.service_uuid)
            try:
                proc = subprocess.Popen(
                    [_OSASCRIPT_BIN, "-l", "JavaScript", "-e", script],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    bufsize=1,
                )
            except Exception as error:
                self._log_once(f"failed to start ({error}).")
                return False
            self._proc = proc
            thread = threading.Thread(
                target=self._read_loop,
                args=(proc,),
                name="rook-ble-proximity",
                daemon=True,
            )
            self._thread = thread
            thread.start()
            return True

    def _read_loop(self, proc: subprocess.Popen[str]) -> None:
        try:
            stdout = proc.stdout
            if stdout is not None:
                for line in stdout:
                    if self._stopping:
                        break
                    self._handle_output_line(line)
            code = proc.wait()
            if not self._stopping and code not in (0, None):
                detail = ""
                if proc.stderr is not None:
                    try:
                        detail = proc.stderr.read().strip().splitlines()[-1]
                    except Exception:
                        detail = ""
                self._log_once(detail or f"exited with status {code}.")
        except Exception as error:
            if not self._stopping:
                self._log_once(f"stopped unexpectedly ({error}).")

    def stop(self) -> None:
        """Stop the background scanner process cleanly."""
        with self._lock:
            self._stopping = True
            proc, self._proc = self._proc, None
            thread, self._thread = self._thread, None

        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=1.0)
            except Exception:
                pass
            for pipe in (proc.stdout, proc.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except Exception:
                        pass

        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.0)
