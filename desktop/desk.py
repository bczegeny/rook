"""Platform seam for Rook's desk services: Linux, macOS and Windows.

Chosen once at import. On Linux, every function matches Rook's existing behaviour. On macOS,
milestone 1 provides paths, a sleep-counting monotonic clock, audio output (afplay on a
temporary WAV file), theme reading, clipboard, Tailscale CLI lookup, and launchd control;
features not built on macOS yet (overlay, global keys, window capture,
microphone-in-use) report cleanly as absent so Rook keeps running.
"""

from functools import cache
import os
from pathlib import Path
import sys
import threading

IS_WINDOWS = sys.platform == "win32"
O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
O_DIRECTORY = getattr(os, "O_DIRECTORY", 0)
O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)
IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")
NOT_YET = "Not on this system yet."
LAUNCHD_LABEL = os.environ.get("ROOK_LAUNCHD_LABEL", "com.rook.companion")


def _mach_continuous_seconds():
    """Monotonic clock on macOS that counts sleep, matching Linux CLOCK_BOOTTIME."""
    import ctypes
    import time
    libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
    libc.mach_continuous_time.restype = ctypes.c_uint64

    class Timebase(ctypes.Structure):
        _fields_ = [("numer", ctypes.c_uint32), ("denom", ctypes.c_uint32)]

    info = Timebase()
    if libc.mach_timebase_info(ctypes.byref(info)) != 0 or not info.denom:
        return time.monotonic()
    return libc.mach_continuous_time() * info.numer / info.denom / 1e9


def _unwrap_dbus(value):
    """Unwrap busctl --json=short typed values into plain Python objects."""
    if isinstance(value, dict) and set(value.keys()) == {"type", "data"}:
        kind, data = value["type"], value["data"]
        if kind == "a{sv}":
            if isinstance(data, list) and len(data) == 1 and isinstance(data[0], dict):
                return {k: _unwrap_dbus(v) for k, v in data[0].items()}
            if isinstance(data, dict):
                return {k: _unwrap_dbus(v) for k, v in data.items()}
        return _unwrap_dbus(data)
    if isinstance(value, list):
        return [_unwrap_dbus(item) for item in value]
    if isinstance(value, dict):
        return {k: _unwrap_dbus(v) for k, v in value.items()}
    return value


# Single call-classification rule for PipeWire source-outputs, shared by Rook and media.py.
#
# What counts as a call: an uncorked microphone capture stream owned by another process that is
# a known voice-chat or meeting program, a web browser capturing a microphone (not desktop/sink
# audio), or a stream carrying PipeWire media.role "communication" or "phone".
#
# What does not count as a call: corked streams, streams with no process id or no application
# name/binary (hardware remaps, loopbacks, and filter chains such as Komplete input), Rook's
# own process, speech recognisers, passive/loopback/sink-capture streams, media.role "production",
# screen/clip recorders (such as gpu-screen-recorder and OBS), DAWs, and audio meters.
#
# When unsure about an unknown program, lean "not a call". Real calls run in a browser, a known
# chat/meeting program, or declare media.role communication/phone; treating unknown Linux audio
# tools as calls silently holds timers, skips the listen window, and disables music ducking.
CALL_ROLES = frozenset({"communication", "phone"})
NON_CALL_ROLES = frozenset({"production", "music", "video", "game", "event", "notification"})
CALL_BROWSERS = frozenset({
    "chromium", "chrome", "google-chrome", "brave", "vivaldi", "edge", "microsoft-edge", "opera",
    "firefox", "zen", "librewolf", "floorp", "waterfox", "helium", "msedge",
})
CALL_APPS = frozenset({
    "discord", "vesktop", "webcord", "armcord", "legcord", "dorion", "equibop",
    "zoom", "slack", "teams", "ms-teams", "teams-for-linux",
    "telegram", "telegram-desktop", "signal", "signal-desktop",
    "element", "element-desktop", "mumble",
    "teamspeak", "ts3client_linux_amd64", "ts5client",
    "skype", "skypeforlinux", "webex", "whatsapp", "linphone",
    "jitsi", "jitsi-meet-electron", "chime", "gather", "tuple", "pop",
    "meet", "facetime", "wire", "viber", "cinny", "revolt", "guilded",
    "webrtc", "webrtc voiceengine",
})
NON_CALL_APPS = frozenset({
    # Screen, clip, remote-desktop, and audio recorders.
    "gpu-screen-recorder", "gsr", "obs", "obs-studio", "wf-recorder", "wl-screenrec",
    "kooha", "simplescreenrecorder", "vokoscreenng", "kazam", "peek", "ffmpeg",
    "sunshine", "apollo", "parsec", "parsecd", "rustdesk",
    "pw-record", "pw-cat", "parec", "parecord", "arecord", "sox", "rec",
    # Audio workstations and editors.
    "audacity", "tenacity", "ardour", "reaper", "bitwig", "bitwig-studio",
    "lmms", "carla", "qtractor", "zrythm",
    # Rook and speech recognisers.
    "rook", "airtype", "whisper", "vosk", "nerd-dictation", "speech-dispatcher",
    # Audio plumbing, patchbays, and level meters.
    "pavucontrol", "helvum", "qpwgraph", "coppwr", "easyeffects", "jamesdsp",
    "noisetorch", "cava", "waybar", "quickshell", "omarchy-shell", "pipewire", "wireplumber",
})
_NON_CALL_PREFIXES = ("gsr-", "gpu-screen-recorder", "pw-record", "pw-cat")
_LOOPBACK_PREFIXES = ("loopback-", "filter-chain-", "smart-")


def _stream_tokens(props):
    raw_app = str(props.get("application.name") or "").strip().lower()
    raw_bin = str(props.get("application.process.binary") or "").strip()
    bin_base = os.path.basename(raw_bin).lower() if raw_bin else ""
    tokens = set()
    for val in (raw_app.removesuffix(".exe"), bin_base.removesuffix(".exe")):
        if val:
            tokens.add(val)
            first = val.split()[0]
            if first:
                tokens.add(first)
    return tokens


def call_streams(streams, own_pid=None):
    """Filter raw PipeWire source-output rows to the ones that represent a live voice or video call."""
    own = str(os.getpid() if own_pid is None else own_pid)
    callers = []
    for stream in streams or ():
        if not isinstance(stream, dict) or stream.get("corked"):
            continue
        props = stream.get("properties") or {}
        owner = props.get("application.process.id")
        if owner is None or not str(owner).strip() or str(owner) == own:
            continue
        if str(props.get("node.passive") or "").lower() == "true":
            continue
        if str(props.get("stream.capture.sink") or "").lower() == "true":
            continue
        link_group = str(props.get("node.link-group") or "").strip().lower()
        if link_group.startswith(_LOOPBACK_PREFIXES):
            continue
        tokens = _stream_tokens(props)
        if not tokens:
            continue
        role = str(props.get("media.role") or "").strip().lower()
        if role in NON_CALL_ROLES:
            continue
        if (tokens & NON_CALL_APPS) or any(t.startswith(_NON_CALL_PREFIXES) for t in tokens):
            continue
        if role in CALL_ROLES or (tokens & CALL_APPS) or (tokens & CALL_BROWSERS):
            callers.append({
                "name": props.get("application.name"),
                "pid": str(owner),
                "binary": props.get("application.process.binary"),
                "stream": stream.get("index"),  # A new call opens a new stream, so a released call ends with its own.
            })
    return callers


class _PlaybackStop(threading.Event):
    """Latch a mute for this item without cancelling later items that share the caller's stop event."""

    def __init__(self, stop, muted):
        super().__init__()
        self.stop = stop
        self.muted = muted

    def is_set(self):
        if not super().is_set() and (self.stop.is_set() or self.muted.is_set()):
            self.set()
        return super().is_set()


# Trailing silence written to pw-play before EOF so downstream PipeWire filter chains and ALSA buffers finish playing
# voices that end right after the final phoneme (such as Qwen3-TTS) without clipping the last syllable.
LINUX_TAIL_PAD_SECONDS = 0.30
# Linux pausable playback slices PCM into short chunks so Pause cuts cleanly within ~20 ms, with a small
# conservative overlap on Resume so no syllable boundary is lost across the stream restart.
LINUX_SLICE_SECONDS = 0.02
LINUX_PACE_LEAD_SECONDS = 0.06
LINUX_RESUME_OVERLAP_SECONDS = 0.04
PLAYBACK_PARKED = "__parked__"


class PlaybackPause:
    """Coordinate pause, resume, parking, and frame acks between speech.py and platform play_pcm()."""

    def __init__(self, on_paused=None, on_resumed=None):
        self.cond = threading.Condition()
        self.paused = False
        self.acked_paused = False
        self.pause_seq = None
        self.resume_seq = None
        self.frame = 0
        self.rate = 0
        self.parked = None
        self._on_paused = on_paused
        self._on_resumed = on_resumed

    def request_pause(self, seq):
        with self.cond:
            self.paused = True
            self.pause_seq = seq
            self.cond.notify_all()

    def request_resume(self, seq):
        with self.cond:
            self.paused = False
            self.resume_seq = seq
            self.cond.notify_all()

    def cancel(self):
        with self.cond:
            self.paused = False
            self.cond.notify_all()

    def ack_paused(self, frame, rate, at):
        cb = None
        seq = None
        with self.cond:
            self.frame = max(0, int(frame))
            self.rate = int(rate)
            if not self.acked_paused:
                self.acked_paused = True
                seq = self.pause_seq
                cb = self._on_paused
        if cb is not None:
            cb(seq, self.frame, self.rate, at)

    def ack_resumed(self, frame, rate, at):
        cb = None
        seq = None
        with self.cond:
            self.frame = max(0, int(frame))
            self.rate = int(rate)
            if self.acked_paused:
                self.acked_paused = False
                seq = self.resume_seq
                cb = self._on_resumed
        if cb is not None:
            cb(seq, self.frame, self.rate, at)


class _Linux:
    supports_overlay = True
    supports_capture = True
    supports_hyprland = True
    supports_speech_pause = True
    media_key_enabled = True

    def runtime_dir(self):
        return Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")

    def config_dir(self):
        return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")

    def state_dir(self):
        return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")

    def data_dir(self):
        return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")

    def cache_dir(self):
        return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")

    def python_exe(self):
        for path in ("/usr/bin/python", "/usr/bin/python3"):
            if os.path.exists(path):
                return path
        return sys.executable

    def python3_exe(self):
        return "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable

    def false_exe(self):
        return "/bin/false"

    def ffmpeg_exe(self):
        return "/usr/bin/ffmpeg"

    def find_tool(self, name):
        import shutil
        return shutil.which(name)

    def tailscale_exe(self):
        return "tailscale"

    def uptime_seconds(self):
        import time
        return time.clock_gettime(time.CLOCK_BOOTTIME)

    def process_cwd(self, pid, fallback=None):
        if pid:
            try:
                return os.readlink(f"/proc/{pid}/cwd")
            except OSError:
                pass
        return fallback or os.getcwd()

    def hyprland_session(self, timeout=0.2):
        """Whether a Hyprland session is reachable now on its command socket within one total deadline."""
        import socket
        import time
        sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", "").strip()
        if not sig:
            return False
        sock_path = os.path.join(str(self.runtime_dir()), "hypr", sig, ".socket.sock")
        deadline = time.monotonic() + timeout
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    return False
                sock.settimeout(rem)
                sock.connect(sock_path)
                rem = deadline - time.monotonic()
                if rem <= 0:
                    return False
                sock.settimeout(rem)
                sock.sendall(b"j/version")
                rem = deadline - time.monotonic()
                if rem <= 0:
                    return False
                sock.settimeout(rem)
                chunk = sock.recv(4096)
            return chunk[:1] in (b"{", b"[")
        except (OSError, TimeoutError):
            return False

    def wayland_globals(self, timeout=0.2):
        """Frozenset of Wayland registry interface names offered by the current display within one total deadline."""
        import socket
        import struct
        import time
        display = os.environ.get("WAYLAND_DISPLAY", "wayland-0")
        if not display or not display.strip():
            return None
        sock_path = os.path.join(str(self.runtime_dir()), display)
        deadline = time.monotonic() + timeout
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    return None
                sock.settimeout(rem)
                sock.connect(sock_path)
                rem = deadline - time.monotonic()
                if rem <= 0:
                    return None
                sock.settimeout(rem)
                # wl_display.get_registry(new_id=2), then wl_display.sync(callback=3).
                sock.sendall(struct.pack("<IHHI", 1, 1, 12, 2) + struct.pack("<IHHI", 1, 0, 12, 3))
                buf = b""
                names = set()
                while True:
                    while len(buf) >= 8:
                        obj, op, size = struct.unpack_from("<IHH", buf)
                        if size < 8:
                            return None
                        if len(buf) < size:
                            break
                        body, buf = buf[8:size], buf[size:]
                        if obj == 3:
                            return frozenset(names)
                        if obj == 2 and op == 0 and len(body) >= 8:  # wl_registry.global
                            n, = struct.unpack_from("<I", body, 4)
                            if 8 + n <= len(body) and n > 0:
                                names.add(body[8:7 + n].decode(errors="replace"))
                    rem = deadline - time.monotonic()
                    if rem <= 0:
                        return None
                    sock.settimeout(rem)
                    chunk = sock.recv(65536)
                    if not chunk:
                        return None
                    buf += chunk
        except (OSError, TimeoutError, struct.error, ValueError):
            return None

    def desktop_capabilities(self, timeout=1.0):
        """Probe Hyprland, Wayland layer-shell overlay, and grim+toplevel capture within one total deadline."""
        import time
        deadline = time.monotonic() + timeout
        hypr_budget = min(timeout / 2, max(0.01, deadline - time.monotonic()))
        hypr = self.hyprland_session(timeout=hypr_budget)
        wl_budget = deadline - time.monotonic()
        wl = self.wayland_globals(timeout=wl_budget) if wl_budget > 0 else None
        grim = bool(self.find_tool("grim"))
        return {
            "hyprland": hypr,
            "overlay": bool(wl and "zwlr_layer_shell_v1" in wl),
            "capture": bool(grim and wl and "ext_foreign_toplevel_list_v1" in wl),
            "grim": grim,
        }

    def find_session(self):
        """Set HYPRLAND_INSTANCE_SIGNATURE and WAYLAND_DISPLAY when they are missing, from the live sockets in the
        runtime folder: the newest that takes a connection. A variable that is set is never changed. Return the
        names it set. For a service whose systemd manager never got the session's variables."""
        import glob
        set_now = []
        run = str(self.runtime_dir())
        for name, pattern, value in (("HYPRLAND_INSTANCE_SIGNATURE", "hypr/*/.socket.sock", lambda p: p.split("/")[-2]),
                                     ("WAYLAND_DISPLAY", "wayland-[0-9]*", os.path.basename)):
            if os.environ.get(name, "").strip():
                continue
            def mtime(path):
                try:
                    return os.stat(path).st_mtime
                except OSError:  # Gone since the listing: it sorts last, and the connect below finds it dead.
                    return 0
            for path in sorted((p for p in glob.glob(f"{run}/{pattern}") if not p.endswith(".lock")), key=mtime,
                               reverse=True):
                if self.socket_alive(path):
                    os.environ[name] = value(path)
                    set_now.append(name)
                    break
        return set_now

    def socket_alive(self, path):
        """Whether a Unix socket at path takes a connection now."""
        import socket
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(0.2)
                sock.connect(path)
            return True
        except OSError:
            return False

    def has_keys(self):
        return True

    def has_media(self):
        return True

    def stage_command(self):
        """The stage host's launch command (stage/host.py), or None when this system cannot show it as a layer: it
        needs WebKitGTK 4.1 and the GTK 3 layer-shell library (gtk-layer-shell), under the system Python."""
        typelibs = Path("/usr/lib/girepository-1.0")
        if not all((typelibs / name).exists() for name in ("WebKit2-4.1.typelib", "GtkLayerShell-0.1.typelib")):
            return None
        return [self.python_exe(), str(Path(__file__).resolve().parent.parent / "stage" / "host.py")]

    def draw_browser(self, draw_dir):
        """The Chromium or Chrome that shows Rook's Excalidraw slides, or None. Hyprland places its window, so it needs
        a Hyprland session, and the viewer page in draw_dir."""
        if not (draw_dir / "index.html").is_file() or not self.hyprland_session():
            return None
        return next(filter(None, map(self.find_tool, DRAW_BROWSERS)), None)

    def open_draw(self, browser, url, profile, timeout=0.5):
        """Open the slide viewer: a Chromium app window that Hyprland floats, centred under Rook's loop on the focused
        monitor, which never takes focus or moves the pointer. A runtime rule of Hyprland's places it; the owner's
        config files are never touched. Return the browser's process, the leader of its own group. Raise
        RuntimeError or OSError with why it did not open."""
        import subprocess
        monitor = next((m for m in self.hyprland_json("monitors", timeout) or () if isinstance(m, dict)
                        and m.get("focused")), None)
        if monitor is None:
            raise RuntimeError("Hyprland named no focused monitor")
        global _draw_rules
        _draw_rules += 1
        done = subprocess.run(["hyprctl", "eval", draw_rule(monitor, _draw_rules)], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=timeout)
        said = (done.stdout + done.stderr).strip()
        if done.returncode or "error" in said.lower():
            raise RuntimeError(f"Hyprland refused the window rule: {said[:200] or done.returncode}")
        return subprocess.Popen(draw_command(browser, url, profile), stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

    def open_video(self, path, title=None, timeout=0.5):
        """Open a video in the OS default media player. On Omarchy/Hyprland, registers a live Lua window rule via
        hyprctl eval so the player opens floating, appropriately sized, and dead-center on the focused monitor without
        touching config files or reloading Hyprland. Keeps playback open at the end for mpv and vlc."""
        import subprocess
        video_path = str(Path(path).resolve())
        monitor = None
        vsize = None
        if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", "").strip():
            monitor = next((m for m in self.hyprland_json("monitors", timeout) or ()
                            if isinstance(m, dict) and m.get("focused")), None)
            if monitor is not None:
                vsize = _probe_video_size(video_path, find_tool=self.find_tool, timeout=timeout)
        size = video_box(monitor, vsize)[:2] if monitor is not None else None
        cmd, match_class, dedicated = linux_video_command(
            video_path, title=title, size=size, hyprland=monitor is not None, find_tool=self.find_tool)
        if monitor is not None and match_class:
            global _video_rules
            _video_rules += 1
            rule_id = _video_rules
            try:
                done = subprocess.run(
                    ["hyprctl", "eval", video_rule(monitor, rule_id, match_class, vsize)],
                    stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
                said = (done.stdout + done.stderr).strip()
                if done.returncode == 0 and "error" not in said.lower() and not dedicated:
                    def _clear(rid=rule_id):
                        try:
                            subprocess.run(
                                ["hyprctl", "eval",
                                 f"if rook_video_rule and rook_video_rule_id == {rid} then "
                                 "rook_video_rule:set_enabled(false) end"],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=timeout)
                        except (OSError, subprocess.TimeoutExpired):
                            pass
                    timer = threading.Timer(6.0, _clear)
                    timer.daemon = True
                    timer.start()
            except (OSError, subprocess.TimeoutExpired):
                pass
        return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)

    def _has_user_bus(self):
        if os.environ.get("ROOK_DISABLE_MEDIA") == "1":
            return False
        addr = os.environ.get("DBUS_SESSION_BUS_ADDRESS")
        if addr is not None:
            return bool(addr.strip())
        return (self.runtime_dir() / "bus").exists()

    def mpris_list(self, timeout=0.5):
        import json
        import subprocess
        if not self._has_user_bus():
            return []
        try:
            done = subprocess.run(
                ["busctl", "--user", "--json=short", "list"],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
            )
            if done.returncode != 0 or not done.stdout.strip():
                return []
            rows = json.loads(done.stdout)
        except (OSError, subprocess.TimeoutExpired, ValueError):
            return []
        if not isinstance(rows, list):
            return []
        players = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = str(row.get("name") or "")
            if not name.startswith("org.mpris.MediaPlayer2."):
                continue
            pid = row.get("pid")
            players.append({
                "bus": name,
                "pid": int(pid) if isinstance(pid, int) and not isinstance(pid, bool) else None,
                "process": str(row.get("process") or ""),
            })
        return players

    def mpris_properties(self, bus_name, interface, timeout=0.5):
        import json
        import subprocess
        if not self._has_user_bus():
            return {}
        try:
            done = subprocess.run(
                ["busctl", "--user", "--json=short", "call", bus_name, "/org/mpris/MediaPlayer2",
                 "org.freedesktop.DBus.Properties", "GetAll", "s", interface],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
            )
            if done.returncode != 0 or not done.stdout.strip():
                return {}
            parsed = _unwrap_dbus(json.loads(done.stdout))
            return parsed if isinstance(parsed, dict) else {}
        except (OSError, subprocess.TimeoutExpired, ValueError):
            return {}

    def mpris_call(self, bus_name, method, timeout=1.0):
        import subprocess
        if method not in ("Pause", "Play", "PlayPause", "Next", "Previous"):
            return False, f"Unsupported media method {method!r}."
        if not self._has_user_bus():
            return False, "No user D-Bus session is available."
        try:
            done = subprocess.run(
                ["busctl", "--user", "call", bus_name, "/org/mpris/MediaPlayer2",
                 "org.mpris.MediaPlayer2.Player", method],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            return False, f"Could not run busctl: {error}"
        if done.returncode != 0:
            msg = (done.stderr or done.stdout or "").strip()
            return False, msg or f"busctl exited with code {done.returncode}."
        return True, None

    def hyprland_json(self, command, timeout=0.5):
        import json
        import socket
        import subprocess
        sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", "").strip()
        if not sig:
            return None
        sock_path = os.path.join(str(self.runtime_dir()), "hypr", sig, ".socket.sock")
        output = b""
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(timeout)
                sock.connect(sock_path)
                sock.sendall(f"j/{command}".encode())
                chunks = []
                while chunk := sock.recv(65536):
                    chunks.append(chunk)
                output = b"".join(chunks)
        except OSError:
            output = b""
        if output[:1] not in (b"{", b"["):
            try:
                done = subprocess.run(
                    ["hyprctl", command, "-j"],
                    stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                )
                output = done.stdout if done.returncode == 0 else b""
            except (OSError, subprocess.TimeoutExpired):
                return None
        try:
            return json.loads(output) if output[:1] in (b"{", b"[") else None
        except ValueError:
            return None

    def sink_inputs(self, timeout=0.5):
        import json
        import subprocess
        try:
            done = subprocess.run(
                ["pactl", "-f", "json", "list", "sink-inputs"],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
            )
            if done.returncode != 0:
                return None
            if not done.stdout.strip():
                return []
            rows = json.loads(done.stdout)
        except (OSError, subprocess.TimeoutExpired, ValueError):
            return None
        if not isinstance(rows, list):
            return None
        streams = []
        for row in rows:
            if not isinstance(row, dict) or "index" not in row:
                continue
            props = row.get("properties") or {}
            vol_map = row.get("volume") or {}
            volumes = [int(ch["value"]) for ch in vol_map.values()
                       if isinstance(ch, dict) and isinstance(ch.get("value"), (int, float))]
            raw_pid = props.get("application.process.id")
            streams.append({
                "index": int(row["index"]),
                "corked": bool(row.get("corked")),
                "mute": bool(row.get("mute")),
                "volumes": volumes,
                "app": str(props.get("application.name") or ""),
                "binary": str(props.get("application.process.binary") or ""),
                "pid": int(raw_pid) if str(raw_pid or "").isdigit() else None,
                "media": str(props.get("media.name") or ""),
                "title": str(props.get("media.title") or props.get("node.description") or ""),
                "node": str(props.get("node.name") or ""),
                "passive": str(props.get("node.passive") or "").lower() == "true",
                "virtual": str(props.get("node.virtual") or "").lower() == "true",
            })
        return streams

    sound_settings = "your sound settings"  # Where a person picks the microphone, in one plain phrase.

    # relay.py verify's checks of this system, one function each. A Mac returns None from any it does not check yet,
    # and verify then says so, rather than passing it.
    def service_health(self, timeout=5.0):
        """Rook's login service now: {"active": bool, "restarts": int or None}, or None when there is no unit."""
        import subprocess
        try:
            done = subprocess.run(["systemctl", "--user", "show", "rook.service", "-p", "LoadState", "-p",
                                   "ActiveState", "-p", "NRestarts"], stdin=subprocess.DEVNULL, capture_output=True,
                                  text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired):
            return None
        fields = dict(line.split("=", 1) for line in done.stdout.splitlines() if "=" in line)
        if done.returncode or fields.get("LoadState") != "loaded":
            return None
        restarts = fields.get("NRestarts", "")
        return {"active": fields.get("ActiveState") == "active", "restarts": int(restarts) if restarts.isdigit() else None}

    def talk_key_access(self):
        """Whether this process may read the keyboards for the talk key: the input group. Run inside Rook, it is
        Rook's own groups, which change only at a new login. In a rootless container, such as a distrobox, the host's
        input group keeps its access but shows under another name (nobody), so an input device that opens for reading
        counts too."""
        import grp
        names = set()
        for gid in os.getgroups():
            try:
                names.add(grp.getgrgid(gid).gr_name)
            except KeyError:
                pass
        if "input" in names:
            return True
        try:
            return any(os.access(path, os.R_OK) for path in Path("/dev/input").glob("event*"))
        except OSError:  # No /dev/input, or one this process may not list: no keyboard it can read.
            return False

    def mic_access(self):
        """Whether this process may record. Linux has no microphone permission."""
        return True

    def audio_device(self, direction="input", timeout=2.0):
        """The default input (or output) device, as {"name": ..., "kind": ...}. kind is real, virtual (a monitor of an
        output, or the sound server's own dummy device: nothing a person speaks into or hears), none (no such device
        at all), or unknown (cannot tell, such as a noise filter or effects node in front of real hardware). Only a
        device positively known to be a loopback is virtual, so a real setup never reads as broken."""
        import json
        import subprocess
        kind = "source" if direction == "input" else "sink"
        try:
            default = subprocess.run(["pactl", f"get-default-{kind}"], stdin=subprocess.DEVNULL, capture_output=True,
                                     text=True, timeout=timeout).stdout.strip()
            listed = subprocess.run(["pactl", "-f", "json", "list", f"{kind}s"], stdin=subprocess.DEVNULL,
                                    capture_output=True, text=True, timeout=timeout)
            rows = json.loads(listed.stdout) if listed.returncode == 0 and listed.stdout.strip() else None
        except (OSError, subprocess.TimeoutExpired, ValueError):
            return {"name": None, "kind": "unknown"}
        if not isinstance(rows, list):
            return {"name": None, "kind": "unknown"}
        row = next((r for r in rows if isinstance(r, dict) and r.get("name") == default), None)
        if row is None:
            real = [r for r in rows if isinstance(r, dict)
                    and (r.get("properties") or {}).get("device.class") != "monitor"]
            return {"name": None, "kind": "none" if not real else "unknown"}
        props = row.get("properties") or {}
        name = row.get("description") or default
        if props.get("device.class") == "monitor" or default in ("auto_null", "auto_null.monitor"):
            return {"name": name, "kind": "virtual"}
        return {"name": name, "kind": "real" if props.get("device.api") else "unknown", "muted": row.get("mute") is True}

    def microphone_busy(self, timeout=0.4):
        import json
        import subprocess
        try:
            done = subprocess.run(
                ["pactl", "-f", "json", "list", "source-outputs"],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
            )
            if done.returncode != 0:
                return None
            if not done.stdout.strip():
                return []
            rows = json.loads(done.stdout)
        except (OSError, subprocess.TimeoutExpired, ValueError):
            return None
        if not isinstance(rows, list):
            return None
        return call_streams(rows)

    def set_sink_input_volume(self, index, values, timeout=0.5):
        import subprocess
        if not values:
            return False, "No channel volumes given."
        clamped = [str(max(0, min(131072, int(v)))) for v in values]
        try:
            done = subprocess.run(
                ["pactl", "set-sink-input-volume", str(int(index)), *clamped],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            return False, f"Could not run pactl: {error}"
        if done.returncode != 0:
            msg = (done.stderr or done.stdout or "").strip()
            return False, msg or f"pactl exited with code {done.returncode}."
        return True, None

    def sink_input_watch_command(self):
        import shutil
        return ["pactl", "subscribe"] if shutil.which("pactl") else None

    def desktop_theme(self):
        import subprocess
        try:
            scheme = subprocess.run(["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"],
                                    capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.TimeoutExpired):
            return None
        return "light" if "prefer-light" in scheme else "dark" if scheme.strip() else None

    def play_pcm(self, sample_rate, volume, generate, text, stop, voiced, on_start, on_length, played, levels=None, muted=None, pause_ctrl=None):
        import queue
        import subprocess
        import threading
        import time
        if muted is not None:
            stop = _PlaybackStop(stop, muted)
            if stop.is_set():
                return None
        if pause_ctrl is None:
            error = None
            with subprocess.Popen(
                ["pw-play", "--raw", "--rate", str(sample_rate),
                 "--channels", "1", "--format", "s16", "--latency", "40ms",
                 "--volume", str(volume), "-"],
                stdin=subprocess.PIPE, stderr=subprocess.DEVNULL,
            ) as player:
                def stop_player():
                    while player.poll() is None:
                        if stop.wait(0.01) or stop.is_set():
                            player.terminate()
                            return

                threading.Thread(target=stop_player, daemon=True).start()
                # Generation runs ahead of playback: Phonon at about 14x real time, Qwen at about 5x. So the
                # item's real length is known long before it ends, and the caption re-times to it.
                chunks, made, finished, halt = queue.Queue(), [0, 0, 0], threading.Event(), threading.Event()

                def produce():
                    try:
                        for audio in generate(text, stop):
                            if stop.is_set() or halt.is_set():
                                return
                            voiced(made, audio)
                            chunks.put(audio)
                        finished.set()
                    except Exception as exc:
                        chunks.put(exc)
                    finally:
                        chunks.put(None)

                producer = threading.Thread(target=produce, daemon=True)
                producer.start()
                told = False
                try:
                    while (audio := chunks.get()) is not None:
                        if isinstance(audio, Exception):
                            raise audio
                        if stop.is_set():
                            break
                        if not played[0]:
                            on_start()
                        if levels is not None:
                            levels.push(audio)
                        if stop.is_set():
                            break
                        player.stdin.write(audio)
                        player.stdin.flush()
                        if stop.is_set():
                            break
                        voiced(played, audio)
                        if finished.is_set() and not told:
                            told = True
                            on_length(round(made[2] / sample_rate, 2))
                    if finished.is_set() and not told and not stop.is_set():
                        told = True
                        on_length(round(made[2] / sample_rate, 2))
                    if levels is not None:
                        levels.finish()
                    if played[0] and not stop.is_set():
                        tail = b"\x00\x00" * max(1, int(sample_rate * LINUX_TAIL_PAD_SECONDS))
                        player.stdin.write(tail)
                        player.stdin.flush()
                    player.stdin.close()
                    if player.wait() and not stop.is_set():
                        error = "PipeWire could not play the reply."
                except BrokenPipeError:
                    # A terminated player can also reject the buffered writer's final flush.
                    try:
                        player.stdin.close()
                    except BrokenPipeError:
                        pass
                    if not stop.is_set():
                        error = "PipeWire closed the audio stream."
                finally:
                    if levels is not None:
                        levels.close()
                    halt.set()
                    producer.join()  # One item generates at a time, and its problem is read after playback.
            return error

        # Pausable Linux path: producer streams uninterrupted into chunks while consumer paces 20 ms slices
        # into pw-play, drops the 300 ms EOF tail pad on Pause, and parks once generation finishes.
        chunks, made, finished, halt = queue.Queue(), [0, 0, 0], threading.Event(), threading.Event()
        producer_done = threading.Event()

        def produce():
            try:
                for audio in generate(text, stop):
                    if stop.is_set() or halt.is_set():
                        return
                    voiced(made, audio)
                    chunks.put(audio)
                finished.set()
            except Exception as exc:
                chunks.put(exc)
            finally:
                producer_done.set()
                chunks.put(None)

        producer = threading.Thread(target=produce, daemon=True)
        producer.start()
        return self._play_linux_pausable(
            sample_rate, volume, stop, voiced, on_start, on_length, played, levels, pause_ctrl,
            chunks=chunks, made=made, finished=finished, halt=halt, producer=producer,
            pending=bytearray(), base_frames=0, told=False,
        )

    def _play_linux_pausable(self, sample_rate, volume, stop, voiced, on_start, on_length, played, levels,
                             pause_ctrl, *, chunks=None, made=None, finished=None, halt=None, producer=None,
                             pending=None, base_frames=0, told=False):
        import queue
        import subprocess
        import threading
        import time

        error = None
        parked = False
        pending = bytearray() if pending is None else pending
        slice_bytes = max(2, int(sample_rate * LINUX_SLICE_SECONDS) * 2)
        lead_frames = max(1, int(sample_rate * LINUX_PACE_LEAD_SECONDS))
        overlap_frames = max(0, int(sample_rate * LINUX_RESUME_OVERLAP_SECONDS))
        history_cap = max(slice_bytes * 4, int(sample_rate * 0.4) * 2)
        history = bytearray()
        player = None
        player_stop = None
        stream_start = None
        written_frames = base_frames
        eof_chunks = chunks is None

        def close_player(*, drain_tail):
            nonlocal player, player_stop
            proc, player = player, None
            if player_stop is not None:
                player_stop.set()
                player_stop = None
            if proc is None:
                return None
            rc_err = None
            try:
                if drain_tail and proc.stdin and not proc.stdin.closed:
                    tail = b"\x00\x00" * max(1, int(sample_rate * LINUX_TAIL_PAD_SECONDS))
                    proc.stdin.write(tail)
                    proc.stdin.flush()
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.close()
                if not drain_tail and proc.poll() is None:
                    proc.terminate()
                rc = proc.wait()
                if drain_tail and rc and not stop.is_set():
                    rc_err = "PipeWire could not play the reply."
            except BrokenPipeError:
                try:
                    if proc.stdin and not proc.stdin.closed:
                        proc.stdin.close()
                except BrokenPipeError:
                    pass
                if drain_tail and not stop.is_set():
                    rc_err = "PipeWire closed the audio stream."
            return rc_err

        def open_player():
            nonlocal player, player_stop, stream_start
            proc = subprocess.Popen(
                ["pw-play", "--raw", "--rate", str(sample_rate),
                 "--channels", "1", "--format", "s16", "--latency", "40ms",
                 "--volume", str(volume), "-"],
                stdin=subprocess.PIPE, stderr=subprocess.DEVNULL,
            )
            ev = threading.Event()
            player, player_stop, stream_start = proc, ev, time.monotonic()

            def watch_stop():
                while proc.poll() is None and not ev.is_set():
                    if stop.wait(0.01) or stop.is_set():
                        proc.terminate()
                        return

            threading.Thread(target=watch_stop, daemon=True).start()

        def drain_ready_chunks(block=False):
            nonlocal eof_chunks, told
            if eof_chunks:
                return
            while True:
                try:
                    item = chunks.get(timeout=0.05) if (block and not pending) else chunks.get_nowait()
                except queue.Empty:
                    return
                if item is None:
                    eof_chunks = True
                    if finished is not None and finished.is_set() and not told and not stop.is_set():
                        told = True
                        on_length(round(made[2] / sample_rate, 2))
                    return
                if isinstance(item, Exception):
                    raise item
                pending.extend(item)
                block = False
                if finished is not None and finished.is_set() and not told and not stop.is_set():
                    told = True
                    on_length(round(made[2] / sample_rate, 2))

        try:
            while not stop.is_set():
                drain_ready_chunks(block=not pending and not eof_chunks and not pause_ctrl.paused)
                if stop.is_set():
                    break
                if pause_ctrl.paused:
                    now = time.monotonic()
                    if player is not None:
                        est = max(base_frames, min(written_frames, base_frames + int((now - stream_start) * sample_rate)))
                        close_player(drain_tail=False)
                        unplayed = max(0, written_frames - est)
                        rewind_frames = min(len(history) // 2, unplayed + overlap_frames)
                        if rewind_frames > 0:
                            rewind_bytes = bytes(history[-(rewind_frames * 2):])
                            pending[:0] = rewind_bytes
                        base_frames = max(0, written_frames - rewind_frames)
                        written_frames = base_frames
                        history.clear()
                    else:
                        est = base_frames
                    if levels is not None:
                        levels.pause(now)
                    pause_ctrl.ack_paused(est, sample_rate, time.time())
                    # Keep draining producer chunks until either resumed, stopped, or generation finishes (then park).
                    while pause_ctrl.paused and not stop.is_set():
                        drain_ready_chunks(block=False)
                        if eof_chunks:
                            pause_ctrl.parked = {
                                "backend": "linux",
                                "remaining": pending,
                                "sample_rate": sample_rate,
                                "volume": volume,
                                "base_frames": base_frames,
                                "frame": est,
                                "played": played,
                                "levels": levels,
                                "voiced": voiced,
                                "on_start": on_start,
                                "on_length": on_length,
                                "told": told,
                            }
                            parked = True
                            return PLAYBACK_PARKED
                        with pause_ctrl.cond:
                            if pause_ctrl.paused and not stop.is_set():
                                pause_ctrl.cond.wait(0.02)
                    if stop.is_set():
                        break
                    resume_now = time.monotonic()
                    if levels is not None:
                        levels.resume(resume_now, frame=base_frames)
                    pause_ctrl.ack_resumed(est, sample_rate, time.time())
                    continue

                if not pending:
                    if eof_chunks:
                        break
                    continue

                if not played[0]:
                    on_start()
                if player is None:
                    open_player()

                # Pace writes slightly ahead of real time so Pause stops cleanly with minimal buffered audio.
                while not stop.is_set() and not pause_ctrl.paused:
                    now = time.monotonic()
                    est_played = base_frames + int((now - stream_start) * sample_rate)
                    if written_frames - est_played <= lead_frames:
                        break
                    with pause_ctrl.cond:
                        if not pause_ctrl.paused and not stop.is_set():
                            pause_ctrl.cond.wait(0.01)
                if stop.is_set() or pause_ctrl.paused:
                    continue

                chunk = bytes(pending[:slice_bytes])
                del pending[:len(chunk)]
                if levels is not None:
                    levels.push(chunk)
                try:
                    player.stdin.write(chunk)
                    player.stdin.flush()
                except BrokenPipeError:
                    if pause_ctrl.paused or stop.is_set():
                        continue
                    error = "PipeWire closed the audio stream."
                    break
                voiced(played, chunk)
                written_frames += len(chunk) // 2
                history.extend(chunk)
                if len(history) > history_cap:
                    del history[:len(history) - history_cap]

            if not parked:
                if finished is not None and finished.is_set() and not told and not stop.is_set():
                    told = True
                    on_length(round(made[2] / sample_rate, 2))
                if levels is not None:
                    levels.finish()
                tail_err = close_player(drain_tail=bool(played[0]) and not stop.is_set() and error is None)
                error = error or tail_err
        except Exception as exc:
            if not stop.is_set():
                error = f"PipeWire could not play the reply: {exc}"
        finally:
            if not parked:
                close_player(drain_tail=False)
                if levels is not None:
                    levels.close()
                if halt is not None:
                    halt.set()
            if producer is not None:
                producer.join()
        return error

    def resume_parked(self, parked, stop, pause_ctrl):
        import time
        levels = parked.get("levels")
        base_frames = parked["base_frames"]
        frame = parked["frame"]
        sample_rate = parked["sample_rate"]
        if levels is not None:
            levels.resume(time.monotonic(), frame=base_frames)
        pause_ctrl.ack_resumed(frame, sample_rate, time.time())
        return self._play_linux_pausable(
            sample_rate, parked["volume"], stop, parked["voiced"], parked["on_start"], parked["on_length"],
            parked["played"], levels, pause_ctrl,
            pending=parked["remaining"], base_frames=base_frames, told=parked.get("told", True),
        )

    def copy_clipboard(self, text):
        import subprocess
        writer, _ = self._clipboard_commands()
        if not writer:
            return "Install wl-clipboard, xclip or xsel to copy text."
        try:
            result = subprocess.run(writer, input=text.encode("utf-8"), stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, timeout=5, **subprocess_kwargs())
        except (OSError, UnicodeError, subprocess.TimeoutExpired):
            return "Could not copy to the clipboard."
        return None if result.returncode == 0 else "Could not copy to the clipboard."

    def read_clipboard(self):
        import subprocess
        _, reader = self._clipboard_commands()
        if not reader:
            return None
        try:
            result = subprocess.run(reader, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, timeout=2, **subprocess_kwargs())
            return result.stdout.decode("utf-8") if result.returncode == 0 else None
        except (OSError, UnicodeError, subprocess.TimeoutExpired):
            return None

    def _clipboard_commands(self):
        if (os.environ.get("WAYLAND_DISPLAY") or not os.environ.get("DISPLAY")) and self.find_tool("wl-copy"):
            return ["wl-copy"], ["wl-paste", "-n"]
        if self.find_tool("xclip"):
            return ["xclip", "-selection", "clipboard"], ["xclip", "-selection", "clipboard", "-out"]
        if self.find_tool("xsel"):
            return ["xsel", "--clipboard", "--input"], ["xsel", "--clipboard", "--output"]
        return None, None

    def service_state(self, unit):
        return "inactive"

    def service_restart(self, try_only=False):
        return 1, NOT_YET

    def exit_process(self, code):
        # Skip exit handlers so PortAudio's JACK backend cannot abort on shutdown.
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(code)


_MAC_AUDIO_LIBS = {}
_MAC_UNKNOWN_PROPERTY = 0x77686F3F  # 'who?' (kAudioHardwareUnknownPropertyError)
_MAC_BAD_PROP_SIZE = 0x2173697A  # '!siz' (kAudioHardwareBadPropertySizeError)


def _mac_fourcc(code):
    import struct
    return struct.unpack(">I", code.encode("ascii"))[0]


# ctypes keeps pointer and callback types alive. Reuse their structures across polls and playbacks.
@cache
def _mac_address_type():
    from ctypes import Structure, c_uint32

    class _Addr(Structure):
        _fields_ = [("mSelector", c_uint32), ("mScope", c_uint32), ("mElement", c_uint32)]

    return _Addr


@cache
def _mac_queue_types():
    import ctypes

    class _ASBD(ctypes.Structure):
        _fields_ = [
            ("mSampleRate", ctypes.c_double), ("mFormatID", ctypes.c_uint32),
            ("mFormatFlags", ctypes.c_uint32), ("mBytesPerPacket", ctypes.c_uint32),
            ("mFramesPerPacket", ctypes.c_uint32), ("mBytesPerFrame", ctypes.c_uint32),
            ("mChannelsPerFrame", ctypes.c_uint32), ("mBitsPerChannel", ctypes.c_uint32),
            ("mReserved", ctypes.c_uint32),
        ]

    class _AQBuf(ctypes.Structure):
        _fields_ = [
            ("mAudioDataBytesCapacity", ctypes.c_uint32), ("mAudioData", ctypes.c_void_p),
            ("mAudioDataByteSize", ctypes.c_uint32), ("mUserData", ctypes.c_void_p),
            ("mPacketDescriptionCapacity", ctypes.c_uint32), ("mPacketDescriptions", ctypes.c_void_p),
            ("mPacketDescriptionCount", ctypes.c_uint32),
        ]

    class _SMPTETime(ctypes.Structure):
        _fields_ = [
            ("mSubframes", ctypes.c_int16), ("mSubframeDivisor", ctypes.c_int16),
            ("mCounter", ctypes.c_uint32), ("mType", ctypes.c_uint32),
            ("mFlags", ctypes.c_uint32), ("mHours", ctypes.c_int16),
            ("mMinutes", ctypes.c_int16), ("mSeconds", ctypes.c_int16),
            ("mFrames", ctypes.c_int16),
        ]

    class _AudioTimeStamp(ctypes.Structure):
        _fields_ = [
            ("mSampleTime", ctypes.c_double), ("mHostTime", ctypes.c_uint64),
            ("mRateScalar", ctypes.c_double), ("mWordClockTime", ctypes.c_uint64),
            ("mSMPTETime", _SMPTETime), ("mFlags", ctypes.c_uint32),
            ("mReserved", ctypes.c_uint32),
        ]

    return _ASBD, _AQBuf, _AudioTimeStamp


def _mac_load_libs():
    """Load and bind CoreAudio and CoreMediaIO with explicit ctypes argtypes/restype."""
    import ctypes
    from ctypes import c_int32, c_uint32, c_void_p

    if "ca" not in _MAC_AUDIO_LIBS:
        ca = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
        ca.AudioObjectGetPropertyDataSize.argtypes = [c_uint32, c_void_p, c_uint32, c_void_p, c_void_p]
        ca.AudioObjectGetPropertyDataSize.restype = c_int32
        ca.AudioObjectGetPropertyData.argtypes = [c_uint32, c_void_p, c_uint32, c_void_p, c_void_p, c_void_p]
        ca.AudioObjectGetPropertyData.restype = c_int32
        _MAC_AUDIO_LIBS["ca"] = ca
    if "cmio" not in _MAC_AUDIO_LIBS:
        cmio = ctypes.CDLL("/System/Library/Frameworks/CoreMediaIO.framework/CoreMediaIO")
        cmio.CMIOObjectGetPropertyDataSize.argtypes = [c_uint32, c_void_p, c_uint32, c_void_p, c_void_p]
        cmio.CMIOObjectGetPropertyDataSize.restype = c_int32
        cmio.CMIOObjectGetPropertyData.argtypes = [c_uint32, c_void_p, c_uint32, c_void_p, c_uint32, c_void_p, c_void_p]
        cmio.CMIOObjectGetPropertyData.restype = c_int32
        _MAC_AUDIO_LIBS["cmio"] = cmio
    return _MAC_AUDIO_LIBS["ca"], _MAC_AUDIO_LIBS["cmio"]


def _mac_pid_commands(pids, timeout=0.4):
    """Resolve full command lines for a list of PIDs in one bounded ps call. Returns {pid: cmdline}."""
    import subprocess
    if not pids:
        return {}
    pid_arg = ",".join(str(int(p)) for p in pids)
    try:
        done = subprocess.run(["/bin/ps", "-p", pid_arg, "-o", "pid=,command="],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    out = {}
    for line in done.stdout.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[0].isdigit():
            out[int(parts[0])] = parts[1].strip()
    return out


def _mac_pid_parents(pids, timeout=0.4):
    """The parent of each live pid in one bounded ps call: {pid: parent pid}. None when ps fails, runs past timeout
    or exits non-zero, so a caller never reads it as silence."""
    import subprocess
    pids = [p for p in pids if int(p) > 0]  # ps -p refuses a whole list that holds one.
    if not pids:
        return {}
    try:
        done = subprocess.run(["/bin/ps", "-o", "pid=,ppid=", "-p", ",".join(str(int(p)) for p in pids)],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode != 0:
        return None
    rows = (line.split() for line in done.stdout.splitlines())
    return {int(row[0]): int(row[1]) for row in rows if len(row) == 2 and row[0].isdigit() and row[1].isdigit()}


def _mac_filter_mic_apps(entries, ignore_raw="", own_pid=None):
    """Filter (pid, command_line) pairs of processes capturing macOS mic input into Linux-compatible caller dicts
    {name, pid, binary}. Drops Rook's own PID and any comma-separated case-insensitive substrings in ignore_raw."""
    own = os.getpid() if own_pid is None else own_pid
    ignores = [part.strip().lower() for part in (ignore_raw or "").split(",") if part.strip()]
    callers = []
    for pid, cmd in entries:
        if pid is not None and pid == own:
            continue
        low = (cmd or "").lower()
        if any(tok in low for tok in ignores):
            continue
        exe = (cmd.split()[0] if cmd else "")
        label = Path(exe).name if exe else (f"pid:{pid}" if pid is not None else "microphone")
        if label.lower() in NON_CALL_APPS:
            continue
        callers.append({"name": label, "pid": str(pid) if pid is not None else None, "binary": label})
    return callers


def _mac_audio_u32_list(ca, obj_id, addr):
    """Read a uint32 CoreAudio property array, retrying once if it grows between Size and Data, and slicing to the
    returned byte count so a shrinking list never yields trailing zero IDs. Returns list[int], 'unsupported', or None."""
    from ctypes import c_uint32, byref

    for _attempt in range(2):
        size = c_uint32(0)
        rc = ca.AudioObjectGetPropertyDataSize(obj_id, byref(addr), 0, None, byref(size))
        if rc == _MAC_UNKNOWN_PROPERTY:
            return "unsupported"
        if rc != 0:
            return None
        if size.value == 0:
            return []
        alloc_count = size.value // 4
        buf = (c_uint32 * alloc_count)()
        rc = ca.AudioObjectGetPropertyData(obj_id, byref(addr), 0, None, byref(size), buf)
        if rc == _MAC_BAD_PROP_SIZE:
            continue
        if rc != 0:
            return None
        actual_count = min(alloc_count, size.value // 4)
        return [buf[i] for i in range(actual_count)]
    return None


def _mac_input_device_running(ca):
    """Fallback for macOS 14.0/14.1 where kAudioHardwarePropertyProcessObjectList (prs#) is unavailable: check whether
    any CoreAudio device with input streams is running somewhere. Returns list[dict] or None on error."""
    from ctypes import c_uint32, byref

    _Addr = _mac_address_type()

    devs = _mac_audio_u32_list(ca, 1, _Addr(_mac_fourcc("dev#"), _mac_fourcc("glob"), 0))
    if not isinstance(devs, list):
        return None
    in_streams = _Addr(_mac_fourcc("stm#"), _mac_fourcc("inpt"), 0)
    running_addr = _Addr(_mac_fourcc("gone"), _mac_fourcc("inpt"), 0)
    for dev in devs:
        ssize = c_uint32(0)
        if ca.AudioObjectGetPropertyDataSize(dev, byref(in_streams), 0, None, byref(ssize)) != 0 or ssize.value == 0:
            continue
        rval, rsize = c_uint32(0), c_uint32(4)
        if ca.AudioObjectGetPropertyData(dev, byref(running_addr), 0, None, byref(rsize), byref(rval)) == 0 and rval.value:
            return _mac_filter_mic_apps([(None, "microphone")], os.environ.get("ROOK_MIC_IGNORE", ""))
    return []


# Dedicated macOS call apps that only run CoreAudio output (`piro == 1`) during an active call.
# Detecting active output catches calls (e.g. Tuple, Zoom, FaceTime) even when the user mutes their mic!
_MAC_CALL_OUTPUT_APPS = ("tuple", "zoom.us", "facetime", "webex")


def _is_mac_call_output_cmd(cmd):
    low = (cmd or "").lower()
    if not low:
        return False
    base = os.path.basename(low.split()[0])
    return any(tok in base or f"/{tok}.app/" in low for tok in _MAC_CALL_OUTPUT_APPS)


def _mac_mic_apps(timeout=0.4):
    """Return structured caller dicts for non-ignored processes capturing macOS CoreAudio mic input (or dedicated
    call apps like Tuple with active call audio output even while muted), [] when idle, or None when the query fails."""
    from ctypes import c_int32, c_uint32, byref

    _Addr = _mac_address_type()

    try:
        ca, _ = _mac_load_libs()
        procs = _mac_audio_u32_list(ca, 1, _Addr(_mac_fourcc("prs#"), _mac_fourcc("glob"), 0))
        if procs == "unsupported":
            return _mac_input_device_running(ca)
        if procs is None:
            return None
        running_in_addr = _Addr(_mac_fourcc("piri"), _mac_fourcc("glob"), 0)
        running_out_addr = _Addr(_mac_fourcc("piro"), _mac_fourcc("glob"), 0)
        pid_addr = _Addr(_mac_fourcc("ppid"), _mac_fourcc("glob"), 0)
        own_pid = os.getpid()
        own_in = False
        active_in_pids = []
        active_out_pids = []
        unknown_count = 0
        for po in procs:
            rin, rs = c_uint32(0), c_uint32(4)
            in_ok = ca.AudioObjectGetPropertyData(po, byref(running_in_addr), 0, None, byref(rs), byref(rin)) == 0 and bool(rin.value)
            rout, ros = c_uint32(0), c_uint32(4)
            out_ok = (not in_ok) and ca.AudioObjectGetPropertyData(po, byref(running_out_addr), 0, None, byref(ros), byref(rout)) == 0 and bool(rout.value)
            if not in_ok and not out_ok:
                continue
            pid, ps = c_int32(0), c_uint32(4)
            if ca.AudioObjectGetPropertyData(po, byref(pid_addr), 0, None, byref(ps), byref(pid)) != 0:
                if in_ok:
                    unknown_count += 1
                continue
            if pid.value == own_pid:
                if in_ok:
                    own_in = True
                continue
            if in_ok:
                active_in_pids.append(pid.value)
            elif out_ok:
                active_out_pids.append(pid.value)
        all_pids = list(dict.fromkeys(active_in_pids + active_out_pids))
        cmds = _mac_pid_commands(all_pids, timeout=timeout) if all_pids else {}
        entries = [(pid, cmds.get(pid, "")) for pid in active_in_pids] + [(None, "")] * unknown_count
        # Dedicated call apps (e.g. Tuple) with active CoreAudio output count as busy even when the user mutes their mic.
        for pid in active_out_pids:
            cmd = cmds.get(pid, "")
            if _is_mac_call_output_cmd(cmd):
                entries.append((pid, cmd))
        filtered = _mac_filter_mic_apps(entries, os.environ.get("ROOK_MIC_IGNORE", ""), own_pid=own_pid)
        if filtered:
            return filtered
        # Safety net: if no process (including Rook itself) reported `piri == 1`, check whether any CoreAudio
        # input device is running somewhere (catches VoiceProcessingIO / aggregate capture).
        if not active_in_pids and not own_in and unknown_count == 0:
            fallback = _mac_input_device_running(ca)
            if fallback:
                return fallback
        return []
    except (OSError, AttributeError):
        return None


def mac_default_input_device():
    """Return the current macOS CoreAudio default input AudioDeviceID (int), or None on non-macOS or error."""
    signature = mac_default_input_signature()
    return signature[0] if signature is not None else None


def mac_default_input_signature():
    """Return the default input's device ID and nominal rate. The rate can change while the ID stays the same."""
    import ctypes
    from ctypes import c_double, c_uint32, byref

    _Addr = _mac_address_type()

    try:
        ca, _ = _mac_load_libs()
        dev, size = c_uint32(0), c_uint32(4)
        addr = _Addr(_mac_fourcc("dIn "), _mac_fourcc("glob"), 0)
        if ca.AudioObjectGetPropertyData(1, byref(addr), 0, None, byref(size), byref(dev)) != 0 or not dev.value:
            return None
        for scope in ("glob", "inpt"):
            rate, size = c_double(), c_uint32(ctypes.sizeof(c_double))
            addr = _Addr(_mac_fourcc("nsrt"), _mac_fourcc(scope), 0)
            if ca.AudioObjectGetPropertyData(dev.value, byref(addr), 0, None, byref(size), byref(rate)) == 0:
                return dev.value, rate.value
        return dev.value, None
    except (OSError, AttributeError):
        return None


def _mac_camera_active():
    """Return True when any macOS CoreMediaIO camera device is running, False when idle, or None on query error."""
    from ctypes import c_uint32, byref

    _Addr = _mac_address_type()

    try:
        _, cmio = _mac_load_libs()
        addr = _Addr(_mac_fourcc("dev#"), _mac_fourcc("glob"), 0)
        devs = None
        for _attempt in range(2):
            size = c_uint32(0)
            if cmio.CMIOObjectGetPropertyDataSize(1, byref(addr), 0, None, byref(size)) != 0:
                return None
            if size.value == 0:
                return False
            alloc_count = size.value // 4
            buf = (c_uint32 * alloc_count)()
            used = c_uint32(0)
            rc = cmio.CMIOObjectGetPropertyData(1, byref(addr), 0, None, size.value, byref(used), buf)
            if rc == _MAC_BAD_PROP_SIZE:
                continue
            if rc != 0:
                return None
            devs = [buf[i] for i in range(min(alloc_count, used.value // 4))]
            break
        if devs is None:
            return None
        running_addr = _Addr(_mac_fourcc("gone"), _mac_fourcc("glob"), 0)
        for dev in devs:
            rval, rsize = c_uint32(0), c_uint32(0)
            if cmio.CMIOObjectGetPropertyData(dev, byref(running_addr), 0, None, 4, byref(rsize), byref(rval)) == 0 and rval.value:
                return True
        return False
    except (OSError, AttributeError):
        return None


def _mac_output_apps(everyone=False):
    """Other processes that play sound now, from CoreAudio's process list (macOS 14.2 and later), as (object id, pid,
    bundle id) rows, without Rook's own process. With everyone, also those that are silent now. [] below 14.2, which
    has no such list, and None when the query fails."""
    import ctypes
    from ctypes import c_int32, c_uint32, c_void_p, byref

    _Addr = _mac_address_type()

    try:
        ca, _ = _mac_load_libs()
        procs = _mac_audio_u32_list(ca, 1, _Addr(_mac_fourcc("prs#"), _mac_fourcc("glob"), 0))
        if procs == "unsupported":
            return []
        if procs is None:
            return None
        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        cf.CFStringGetCString.argtypes = [c_void_p, ctypes.c_char_p, ctypes.c_long, c_uint32]
        cf.CFStringGetCString.restype = ctypes.c_bool
        cf.CFRelease.argtypes = [c_void_p]
        cf.CFRelease.restype = None
        running_addr = _Addr(_mac_fourcc("piro"), _mac_fourcc("glob"), 0)
        pid_addr = _Addr(_mac_fourcc("ppid"), _mac_fourcc("glob"), 0)
        bundle_addr = _Addr(_mac_fourcc("pbid"), _mac_fourcc("glob"), 0)
        own_pid = os.getpid()
        rows = []
        for po in procs:
            out, size = c_uint32(0), c_uint32(4)
            if not everyone and (ca.AudioObjectGetPropertyData(po, byref(running_addr), 0, None, byref(size),
                                                                byref(out)) != 0 or not out.value):
                continue
            pid, size = c_int32(0), c_uint32(4)
            if ca.AudioObjectGetPropertyData(po, byref(pid_addr), 0, None, byref(size), byref(pid)) != 0 or pid.value == own_pid:
                continue  # A process with no pid could be Rook's own: a failed read counts as silence.
            if pid.value <= 0:  # ps -p refuses a whole list that holds one.
                continue
            ref, size, bundle = c_void_p(), c_uint32(ctypes.sizeof(c_void_p)), ""
            if ca.AudioObjectGetPropertyData(po, byref(bundle_addr), 0, None, byref(size), byref(ref)) == 0 and ref.value:
                buf = ctypes.create_string_buffer(512)
                if cf.CFStringGetCString(ref, buf, 512, 0x08000100):  # kCFStringEncodingUTF8
                    bundle = buf.value.decode("utf-8", "replace")
                cf.CFRelease(ref)
            rows.append((int(po), pid.value, bundle))
        return rows
    except (OSError, AttributeError):
        return None


# Scripts for the scriptable players, in JavaScript for Automation. Each is a fixed text: bundle ids and commands come
# in as arguments, and what a player answers comes back as data. A player that is not running is never addressed, so
# it never starts. The read answers JSON with every character past ASCII escaped, so any track title parses.
_MAC_READ_PLAYERS = """function run(argv) {
  var out = {};
  argv.forEach(function (id) {
    try {
      var app = Application(id);
      if (!app.running()) return;
      var row = {state: app.playerState(), volume: app.soundVolume()};
      try { var t = app.currentTrack; row.title = t.name(); row.artist = t.artist(); row.album = t.album(); } catch (e) {}
      out[id] = row;
    } catch (e) {}
  });
  return JSON.stringify(out).replace(/[\\u007f-\\uffff]/g, function (c) {
    return "\\\\u" + ("000" + c.charCodeAt(0).toString(16)).slice(-4);
  });
}"""
_MAC_PLAYER_COMMAND = """function run(argv) {
  var app = Application(argv[0]);
  if (!app.running()) return "absent";
  if (argv[1] === "volume") app.soundVolume = Number(argv[2]);
  else if (argv[1] === "Pause") app.pause();
  else if (argv[1] === "Play") app.play();
  else if (argv[1] === "PlayPause") app.playpause();
  else return "unknown";
  return "ok";
}"""


# The bus of a Mac browser or video player that only the system play/pause key reaches, before its name below.
MAC_KEY_BUS = "mac.app."
# Those apps, by bundle id. A helper process of one (com.google.Chrome.helper) counts as that app.
# Safari is left out: its sound comes from com.apple.WebKit.GPU, which every app with a web view shares.
# Firefox may play from org.mozilla.plugincontainer, which Thunderbird shares too: left out until a real Mac shows it.
MAC_KEY_APPS = {"com.google.Chrome": "Chrome", "org.mozilla.firefox": "Firefox", "com.microsoft.edgemac": "Edge",
                "com.brave.Browser": "Brave Browser", "company.thebrowser.Browser": "Arc",
                "com.vivaldi.Vivaldi": "Vivaldi", "com.operasoftware.Opera": "Opera",
                "org.chromium.Chromium": "Chromium", "org.videolan.vlc": "VLC", "com.colliderli.iina": "IINA",
                "io.mpv": "mpv"}


_SESSION_LOCKED = "CGSSessionScreenIsLocked"  # Long used, but Apple does not document it.
_SESSION_ON_CONSOLE = "kCGSSessionOnConsoleKey"  # The string behind Apple's kCGSessionOnConsoleKey.


def _session_locked(session):
    """Whether the owner is away from the Mac's screen, from the session values _mac_session reads. True when the
    screen is locked, or when another user's session is in front by fast user switching. None with no session.
    A missing key counts as unlocked and on the console."""
    if session is None:
        return None
    return session.get(_SESSION_LOCKED) is True or session.get(_SESSION_ON_CONSOLE) is False


def _mac_session(keys):
    """The current window server session's values for keys, as booleans, or None with no session. Over ssh, with the
    owner logged in at the screen, it still reads the console session.
    A key that is missing, or holds something other than a boolean or a number, is left out."""
    import ctypes
    from ctypes import byref, c_char_p, c_int64, c_long, c_uint8, c_uint32, c_ulong, c_void_p
    cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    cg.CGSessionCopyCurrentDictionary.argtypes = []
    cg.CGSessionCopyCurrentDictionary.restype = c_void_p
    cf.CFStringCreateWithCString.argtypes = [c_void_p, c_char_p, c_uint32]
    cf.CFStringCreateWithCString.restype = c_void_p
    cf.CFDictionaryGetValue.argtypes = [c_void_p, c_void_p]
    cf.CFDictionaryGetValue.restype = c_void_p
    cf.CFGetTypeID.argtypes = [c_void_p]
    cf.CFGetTypeID.restype = c_ulong
    cf.CFBooleanGetTypeID.argtypes = []
    cf.CFBooleanGetTypeID.restype = c_ulong
    cf.CFBooleanGetValue.argtypes = [c_void_p]
    cf.CFBooleanGetValue.restype = c_uint8  # Apple's Boolean is an unsigned char.
    cf.CFNumberGetTypeID.argtypes = []
    cf.CFNumberGetTypeID.restype = c_ulong
    cf.CFNumberGetValue.argtypes = [c_void_p, c_long, c_void_p]
    cf.CFNumberGetValue.restype = c_uint8  # Apple's Boolean is an unsigned char.
    cf.CFRelease.argtypes = [c_void_p]
    cf.CFRelease.restype = None
    info = cg.CGSessionCopyCurrentDictionary()  # The Copy rule: released below.
    if not info:
        return None
    values = {}
    try:
        for key in keys:
            name = cf.CFStringCreateWithCString(None, key.encode(), 0x08000100)  # kCFStringEncodingUTF8
            if not name:
                continue
            try:
                value = cf.CFDictionaryGetValue(info, name)  # The Get rule: the dictionary keeps it.
            finally:
                cf.CFRelease(name)
            if not value:
                continue
            kind = cf.CFGetTypeID(value)
            if kind == cf.CFBooleanGetTypeID():
                values[key] = bool(cf.CFBooleanGetValue(value))
            elif kind == cf.CFNumberGetTypeID():
                number = c_int64(0)
                if cf.CFNumberGetValue(value, 4, byref(number)):  # kCFNumberSInt64Type
                    values[key] = bool(number.value)
    finally:
        cf.CFRelease(info)
    return values


def uses_helper():
    return IS_MAC or IS_WINDOWS


MAC_HOST = Path(__file__).resolve().with_name("mac_host.py")


def mac_host_mode():
    if os.environ.get("ROOK_HELPER") or os.environ.get("ROOK_MAC_HELPER"):
        return "helper"
    return "helper" if os.environ.get("ROOK_MAC_HOST") == "helper" else "python"


def mac_install():
    """The login agent's host and permission name, also available from a separate Terminal."""
    import json
    try:
        saved = json.loads((data_dir() / "rook/install-manifest.json").read_text())
    except (OSError, ValueError):
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    mode = mac_host_mode()
    if not any(os.environ.get(k) for k in ("ROOK_HELPER", "ROOK_MAC_HELPER", "ROOK_MAC_HOST")):
        mode = saved.get("mac_host", mode)
    if mode != "python":
        return "helper", "Rook.app"
    tier = os.environ.get("ROOK_MAC_TIER") or saved.get("mac_tier", 1)
    return "python", "Rook" if str(tier) == "2" else "python3.12"


def mac_tier2_env(app=None):
    """Read PYTHONHOME and ROOK_SITE_PACKAGES recorded inside a Tier 2 Rook.app bundle."""
    import json
    bundle = Path(app) if app else mac_app()
    try:
        meta = json.loads((bundle / "Contents/Resources/rook-venv.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(meta, dict):
        return {}
    env = {}
    if isinstance(meta.get("python_home"), str) and meta["python_home"]:
        env["PYTHONHOME"] = meta["python_home"]
    if isinstance(meta.get("site_packages"), str) and meta["site_packages"]:
        env["ROOK_SITE_PACKAGES"] = meta["site_packages"]
    return env


def helper_exe():
    if path := os.environ.get("ROOK_HELPER") or os.environ.get("ROOK_MAC_HELPER"):
        return path
    if IS_MAC:
        return str(mac_app() / "Contents/MacOS/RookHelper")
    native = data_dir() / "rook/native/rook-helper.exe"
    installed = data_dir() / "rook/rook-helper.exe"
    return str(installed if not native.is_file() and installed.is_file() else native)


class _HelperDesktop(_Linux):
    def helper_command(self, *args):
        return [helper_exe(), *args]

    def _helper_command(self, *args):
        return self.helper_command(*args)

    def _helper_env(self):
        return None

    def draw_browser(self, draw_dir):
        return None  # The slide viewer needs Hyprland to place its window: Linux only, for now.

    async def capture_focused(self, max_width, timeout):
        """Return the focused window's name and JPEG, or None. Reap the helper on timeout or cancellation."""
        import asyncio
        import contextlib
        import json
        try:
            proc = await asyncio.create_subprocess_exec(
                *self._helper_command("--capture-focused", "--max-width", str(int(max_width))),
                env=self._helper_env(), stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, **subprocess_kwargs())
        except OSError:
            return None
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout)
        except BaseException as exc:  # A hung helper, or a caller that stopped waiting, never leaves it running.
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
            if isinstance(exc, TimeoutError):
                return None
            raise
        try:
            item = json.loads(out.decode().strip().splitlines()[-1])
        except (ValueError, IndexError):
            return None
        return self.focused_image(item) if proc.returncode == 0 else None

    @staticmethod
    def focused_image(item):
        import base64
        try:
            jpeg = base64.b64decode(item["jpeg"], validate=True)
        except (ValueError, KeyError, TypeError):
            return None
        app, title = item.get("app"), item.get("title")
        named = f"{app}: {title}" if app and title and app != title else app or title or "no name"
        return (named, jpeg) if jpeg else None

    @staticmethod
    def scale_pcm(data, volume):
        if volume == 1.0 or not data:
            return data
        from array import array
        arr = array("h")
        arr.frombytes(data)
        for idx in range(len(arr)):
            val = int(round(arr[idx] * volume))
            arr[idx] = -32768 if val < -32768 else (32767 if val > 32767 else val)
        return arr.tobytes()

    @staticmethod
    def _play_queued(sink, backend, sample_rate, generate, text, stop, voiced, on_start, on_length, played, levels,
                     pause_ctrl=None):
        import queue
        import time
        error = None
        parked = False
        chunks, made, finished, halt = queue.Queue(), [0, 0, 0], threading.Event(), threading.Event()
        done_playing = threading.Event()
        pending = []

        def stop_player():
            while not done_playing.is_set():
                if stop.wait(0.01) or stop.is_set():
                    sink.abort()
                    chunks.put(None)
                    if pause_ctrl is not None:
                        pause_ctrl.cancel()
                    return

        stopper = threading.Thread(target=stop_player, daemon=True)
        stopper.start()

        def produce():
            try:
                for audio in generate(text, stop):
                    if stop.is_set() or halt.is_set():
                        return
                    voiced(made, audio)
                    chunks.put(audio)
                finished.set()
            except Exception as exc:
                chunks.put(exc)
            finally:
                chunks.put(None)

        producer = threading.Thread(target=produce, daemon=True)
        producer.start()
        told = False
        eof_chunks = False

        def handle_pause_if_requested():
            nonlocal eof_chunks, told, parked
            if pause_ctrl is None or not pause_ctrl.paused or stop.is_set():
                return False
            frame = sink.pause() if hasattr(sink, "pause") else 0
            if levels is not None:
                levels.pause(time.monotonic())
            pause_ctrl.ack_paused(frame, sample_rate, time.time())
            while pause_ctrl.paused and not stop.is_set():
                while not eof_chunks:
                    try:
                        nxt = chunks.get_nowait()
                    except queue.Empty:
                        break
                    if nxt is None:
                        eof_chunks = True
                        if finished.is_set() and not told and not stop.is_set():
                            told = True
                            on_length(round(made[2] / sample_rate, 2))
                    elif isinstance(nxt, Exception):
                        raise nxt
                    else:
                        pending.append(nxt)
                if eof_chunks:
                    pause_ctrl.parked = {
                        "backend": backend,
                        "sink": sink,
                        "remaining": pending,
                        "sample_rate": sample_rate,
                        "frame": frame,
                        "played": played,
                        "levels": levels,
                        "voiced": voiced,
                        "on_start": on_start,
                        "on_length": on_length,
                        "told": told,
                    }
                    parked = True
                    return True
                with pause_ctrl.cond:
                    if pause_ctrl.paused and not stop.is_set():
                        pause_ctrl.cond.wait(0.02)
            if stop.is_set():
                return False
            resumed_frame = sink.resume() if hasattr(sink, "resume") else frame
            if levels is not None:
                levels.resume(time.monotonic(), frame=resumed_frame)
            pause_ctrl.ack_resumed(resumed_frame, sample_rate, time.time())
            return False

        try:
            while not stop.is_set():
                if handle_pause_if_requested():
                    return PLAYBACK_PARKED
                if stop.is_set():
                    break
                if pending:
                    audio = pending.pop(0)
                elif eof_chunks:
                    break
                else:
                    try:
                        audio = chunks.get(timeout=0.05)
                    except queue.Empty:
                        continue
                    if audio is None:
                        eof_chunks = True
                        break
                    if isinstance(audio, Exception):
                        raise audio
                if stop.is_set():
                    break
                if not played[0]:
                    on_start()
                if levels is not None:
                    levels.push(audio)
                if stop.is_set():
                    break
                sink.write(audio, stop)
                if stop.is_set():
                    break
                voiced(played, audio)
                if finished.is_set() and not told:
                    told = True
                    on_length(round(made[2] / sample_rate, 2))
            if not parked:
                if finished.is_set() and not told and not stop.is_set():
                    told = True
                    on_length(round(made[2] / sample_rate, 2))
                while not stop.is_set():
                    if handle_pause_if_requested():
                        return PLAYBACK_PARKED
                    if not hasattr(sink, "drain_step") or pause_ctrl is None:
                        if not stop.is_set():
                            sink.drain(stop)
                        break
                    if sink.drain_step(stop, pause_ctrl):
                        break
                if not parked and levels is not None:
                    levels.finish()
        except Exception as exc:
            if not stop.is_set():
                error = f"{backend} could not play the reply: {exc}"
        finally:
            done_playing.set()
            stopper.join()
            if not parked:
                halt.set()
                if stop.is_set() or error:
                    sink.abort()
                sink.close()
                if levels is not None:
                    levels.close()
            producer.join()  # The next item shares the same voice model.
        return error

    def resume_parked(self, parked, stop, pause_ctrl):
        import time
        sink = parked["sink"]
        backend = parked["backend"]
        sample_rate = parked["sample_rate"]
        levels = parked.get("levels")
        voiced = parked["voiced"]
        played = parked["played"]
        pending = parked["remaining"]
        error = None
        re_parked = False
        done_playing = threading.Event()

        def stop_player():
            while not done_playing.is_set():
                if stop.wait(0.01) or stop.is_set():
                    sink.abort()
                    if pause_ctrl is not None:
                        pause_ctrl.cancel()
                    return

        stopper = threading.Thread(target=stop_player, daemon=True)
        stopper.start()
        try:
            resumed_frame = sink.resume() if hasattr(sink, "resume") else parked["frame"]
            if levels is not None:
                levels.resume(time.monotonic(), frame=resumed_frame)
            pause_ctrl.ack_resumed(resumed_frame, sample_rate, time.time())
            while not stop.is_set():
                if pause_ctrl.paused:
                    frame = sink.pause() if hasattr(sink, "pause") else resumed_frame
                    if levels is not None:
                        levels.pause(time.monotonic())
                    pause_ctrl.ack_paused(frame, sample_rate, time.time())
                    parked["frame"] = frame
                    pause_ctrl.parked = parked
                    re_parked = True
                    return PLAYBACK_PARKED
                if pending:
                    audio = pending.pop(0)
                    if not played[0]:
                        parked["on_start"]()
                    if levels is not None:
                        levels.push(audio)
                    sink.write(audio, stop)
                    if stop.is_set():
                        break
                    voiced(played, audio)
                else:
                    if hasattr(sink, "drain_step"):
                        if sink.drain_step(stop, pause_ctrl):
                            break
                    else:
                        sink.drain(stop)
                        break
            if not re_parked and levels is not None:
                levels.finish()
        except Exception as exc:
            if not stop.is_set():
                error = f"{backend} could not play the reply: {exc}"
        finally:
            done_playing.set()
            stopper.join()
            if not re_parked:
                if stop.is_set() or error:
                    sink.abort()
                sink.close()
                if levels is not None:
                    levels.close()
        return error


class _Mac(_HelperDesktop):
    media_key_rpc = None

    def helper_command(self, *args):
        if mac_host_mode() == "python":
            return [sys.executable, str(MAC_HOST), *args]
        return super().helper_command(*args)

    def _helper_env(self):
        if mac_host_mode() == "python":
            exe = Path(sys.executable)
            if len(exe.parents) > 2 and exe.parent.name == "MacOS" and (exe.parents[1] / "Resources/rook-venv.json").is_file():
                if extra := mac_tier2_env(exe.parents[2]):
                    return {**os.environ, **extra}
        return None

    supports_overlay = False
    supports_capture = False
    supports_hyprland = False
    supports_speech_pause = True

    def runtime_dir(self):
        if env_rt := os.environ.get("XDG_RUNTIME_DIR"):
            return Path(env_rt)
        # Keep the AF_UNIX socket path well under macOS's 104-byte sun_path limit.
        candidate = self.cache_dir() / "rook/run"
        if len(str(candidate / "rook.sock")) < 100:
            return candidate
        return Path(f"/tmp/rook-{os.getuid()}")

    def python_exe(self):
        exe = Path(sys.executable)
        if len(exe.parents) > 2 and exe.parent.name == "MacOS" and (exe.parents[1] / "Resources/rook-venv.json").is_file():
            site_pkg = mac_tier2_env(exe.parents[2]).get("ROOK_SITE_PACKAGES")
            candidates = [Path(site_pkg).parents[2] / "bin/python"] if site_pkg and len(Path(site_pkg).parents) > 2 else []
            candidates.append(self.data_dir() / "rook/venv/bin/python")
            for candidate in candidates:
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    return str(candidate)
        return sys.executable

    python3_exe = python_exe

    def false_exe(self):
        import shutil
        return "/usr/bin/false" if os.path.exists("/usr/bin/false") else (shutil.which("false") or "/usr/bin/false")

    def find_tool(self, name):
        import shutil
        found = shutil.which(name)
        if found:
            return found
        extras = [str(Path.home() / ".local/bin" / name), f"/opt/homebrew/bin/{name}", f"/usr/local/bin/{name}"]
        if name == "tailscale":
            extras.append("/Applications/Tailscale.app/Contents/MacOS/Tailscale")
        for path in extras:
            if os.path.isfile(path) and os.access(path, os.X_OK):
                return path
        return None

    def ffmpeg_exe(self):
        return self.find_tool("ffmpeg") or "ffmpeg"

    def tailscale_exe(self):
        return self.find_tool("tailscale") or "tailscale"

    def uptime_seconds(self):
        import time
        try:
            return _mach_continuous_seconds()
        except OSError:
            return time.monotonic()

    def process_cwd(self, pid, fallback=None):
        import subprocess
        if pid:
            try:
                done = subprocess.run(
                    ["/usr/sbin/lsof", "-a", "-p", str(int(pid)), "-d", "cwd", "-Fn"],
                    stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=1.0,
                )
                if done.returncode == 0:
                    for line in done.stdout.splitlines():
                        if line.startswith("n/"):
                            return line[1:]
            except (OSError, subprocess.TimeoutExpired, ValueError):
                pass
        return fallback or os.getcwd()

    def screen_locked(self):
        """True when the screen is locked or another user's session is in front, False when not, and None when the
        session cannot be read."""
        try:
            return _session_locked(_mac_session((_SESSION_LOCKED, _SESSION_ON_CONSOLE)))
        except (OSError, AttributeError):
            return None

    def seconds_since_key(self):
        """Seconds since any key press on this Mac, read from the HID system state, or None when it cannot be read.
        Only hardware keys count, not keys sent by remote control. With none since boot, it is about the uptime."""
        try:
            import ctypes
            cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
            cg.CGEventSourceSecondsSinceLastEventType.argtypes = [ctypes.c_int32, ctypes.c_uint32]
            cg.CGEventSourceSecondsSinceLastEventType.restype = ctypes.c_double
            return cg.CGEventSourceSecondsSinceLastEventType(1, 10)  # kCGEventSourceStateHIDSystemState, kCGEventKeyDown
        except (OSError, AttributeError):
            return None

    def desktop_capabilities(self, timeout=1.0):
        return {"hyprland": False, "overlay": False, "capture": False, "grim": False}

    def find_session(self):
        return []

    def has_keys(self):
        return False

    def has_media(self):
        return True

    def stage_command(self):
        return None

    # The players Rook scripts through their own dictionaries (macOS asks the Mac user once per app, for Automation):
    # (bus, name, bundle id, stream index). The bus is the MPRIS name media.py's rules read as spotify and music. The
    # index is negative, so it never meets a CoreAudio object id.
    _players = (("org.mpris.MediaPlayer2.spotify", "Spotify", "com.spotify.client", -1),
                ("org.mpris.MediaPlayer2.music", "Music", "com.apple.Music", -2))
    # Per thread, the last mpris_list read by bundle id, and when it goes stale: after the read's own time-out.
    # mpris_properties uses each row once.
    _player_pass = threading.local()

    def _mac_players(self, timeout):
        """Read every running scriptable player in one osascript call: {bundle id: {status, volume, title, artist,
        album}}. None when the call fails or runs past timeout, so the players count as absent for that pass."""
        import json
        import subprocess
        if os.environ.get("ROOK_DISABLE_MEDIA") == "1":
            return None
        try:
            done = subprocess.run(["osascript", "-l", "JavaScript", "-e", _MAC_READ_PLAYERS, *(p[2] for p in self._players)],
                                  stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace",
                                  timeout=timeout)
            rows = json.loads(done.stdout) if done.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired, ValueError):
            return None
        if not isinstance(rows, dict):
            return None
        players = {}
        for _, _, bundle, _ in self._players:
            row = rows.get(bundle)
            volume = row.get("volume") if isinstance(row, dict) else None
            if isinstance(volume, bool) or not isinstance(volume, (int, float)):
                continue
            players[bundle] = {
                "status": {"playing": "Playing", "paused": "Paused"}.get(row.get("state"), "Stopped"),
                "volume": max(0, min(100, round(volume))),
                **{key: row[key] if isinstance(row.get(key), str) else "" for key in ("title", "artist", "album")},
            }
        return players

    def _mac_player_command(self, player, args, timeout):
        import subprocess
        if os.environ.get("ROOK_DISABLE_MEDIA") == "1":
            return False, "Media control is off."
        try:
            done = subprocess.run(["osascript", "-l", "JavaScript", "-e", _MAC_PLAYER_COMMAND, player[2], *args],
                                  stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace",
                                  timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as error:
            return False, f"Could not run osascript: {error}"
        if done.returncode != 0:
            msg = (done.stderr or done.stdout or "").strip()
            return False, msg or f"osascript exited with code {done.returncode}."
        if done.stdout.strip() != "ok":
            return False, f"{player[1]} is not running."
        return True, None

    def _mac_other_output(self, timeout):
        """Every app that plays sound now, from CoreAudio, as (object id, pid, bundle id) rows, without Rook. Rook
        speaks from its own child process (speech.py), so a child of Rook is Rook too. A pid that ps cannot place
        counts as silence. None when CoreAudio or ps cannot tell, and [] below macOS 14.2."""
        rows = _mac_output_apps()
        if rows is None:
            return None
        parents = _mac_pid_parents([pid for _, pid, _ in rows], timeout=timeout)
        if parents is None:
            return None
        return [row for row in rows if parents.get(row[1]) not in (None, os.getpid())]

    @staticmethod
    def _key_name(bundle):
        """The MAC_KEY_APPS name of a bundle id, or of the app whose helper process it is, else None."""
        return next((name for prefix, name in MAC_KEY_APPS.items()
                     if bundle == prefix or bundle.startswith(prefix + ".")), None)

    def _mac_apps(self, rows):
        """The apps that rows of _mac_other_output make sound for: a MAC_KEY_APPS name, else the bundle id, else the
        pid. None stays None: unknown."""
        return None if rows is None else {self._key_name(b) or b or f"pid {pid}" for _, pid, b in rows}

    def _key_state(self, name, heard):
        """Playing while the app makes sound, Paused while it is silent and still running, else None: it quit, or
        CoreAudio or ps cannot tell. So Rook never presses Play for an app that quit."""
        apps = self._mac_apps(heard)
        if apps is None:
            return None
        if name in apps:
            return "Playing"
        running = _mac_output_apps(everyone=True)
        return "Paused" if running and any(self._key_name(b) == name for _, _, b in running) else None

    def _media_key(self, name, method, timeout):
        """Press the system play/pause key for one browser or video player, through the Mac host. The key is a
        toggle that macOS sends to its own Now Playing app, which may be another app, so it goes only when the result
        is clear: Pause when this app alone plays sound, Play when no app plays and this one still runs. Spotify or
        Music playing counts as another app. A refused Accessibility grant is the helper's error, for this call only."""
        import json
        import subprocess
        import time
        deadline = time.monotonic() + timeout
        if os.environ.get("ROOK_DISABLE_MEDIA") == "1":
            return False, "Media control is off."
        if not self.media_key_enabled:
            return False, "The play/pause media key is off."
        if not (os.environ.get("ROOK_MAC_HELPER") or os.environ.get("ROOK_HELPER")
                or os.environ.get("ROOK_MAC_HOST") == "python"):
            return False, "The play/pause key needs Rook.app's helper."
        heard = self._mac_other_output(timeout)
        apps = self._mac_apps(heard)
        if apps is None:
            return False, "Could not read which apps play sound."
        if apps - {name}:
            return False, "Another app plays sound, so the play/pause key could reach the wrong app."
        if (method == "Pause" and not apps) or (method == "Play" and apps):
            return False, f"{name} is {'not playing' if method == 'Pause' else 'already playing'}."
        if not apps and self._key_state(name, heard) is None:
            return False, f"{name} is not running."
        left = deadline - time.monotonic()
        if left <= 0:  # A helper killed as it runs out could still press the key.
            return False, "Timed out before pressing the play/pause key."
        try:
            if rpc := self.media_key_rpc:
                answer = rpc(left)
                return (True, None) if answer and answer.get("ok") else (False, "The media key failed.")
            done = subprocess.run(self.helper_command("--media-key", "play"), env=self._helper_env(),
                                  stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=left)
            answer = json.loads(done.stdout.strip().splitlines()[-1])
        except (OSError, RuntimeError, subprocess.TimeoutExpired, ValueError, IndexError) as error:
            return False, f"Could not run the Mac host: {error}"
        if done.returncode == 0 and isinstance(answer, dict) and answer.get("ok") is True:
            return True, None
        error = answer.get("error") if isinstance(answer, dict) else None
        return False, error if isinstance(error, str) and error else f"The Mac host exited with code {done.returncode}."

    def mpris_list(self, timeout=0.5):
        import time
        deadline = time.monotonic() + timeout
        rows = self._mac_players(timeout) or {}
        mine = self._player_pass
        mine.rows, mine.stale_at, mine.heard = rows, time.monotonic() + timeout, None
        listed = [{"bus": bus, "pid": None, "process": name} for bus, name, bundle, _ in self._players
                  if bundle in rows]
        left = deadline - time.monotonic()
        if not self.media_key_enabled or os.environ.get("ROOK_DISABLE_MEDIA") == "1" or left <= 0:
            return listed
        heard = self._mac_other_output(left)
        # A browser or video player is a player only while it alone makes sound, decided once here, before anything
        # pauses. So pausing Spotify first never leaves the play/pause key free to start Spotify again.
        apps = self._mac_apps(heard)
        if apps and len(apps) == 1 and (name := next(iter(apps))) in MAC_KEY_APPS.values():
            pid = next(pid for _, pid, bundle in heard if self._key_name(bundle) == name)
            listed.append({"bus": MAC_KEY_BUS + name, "pid": pid, "process": name})
            mine.heard = (name, heard)  # mpris_properties uses it once, for this player, in this pass.
        return listed

    def mpris_properties(self, bus_name, interface, timeout=0.5):
        if bus_name.startswith(MAC_KEY_BUS):
            if not self.media_key_enabled:
                return {}
            name = bus_name[len(MAC_KEY_BUS):]
            if name not in MAC_KEY_APPS.values():
                return {}
            if interface == "org.mpris.MediaPlayer2":
                return {"Identity": name}
            import time
            mine = self._player_pass
            cached, mine.heard = getattr(mine, "heard", None), None
            fresh = cached is not None and cached[0] == name and getattr(mine, "stale_at", 0) >= time.monotonic()
            state = self._key_state(name, cached[1] if fresh else self._mac_other_output(timeout))
            return {"PlaybackStatus": state} if state else {}
        player = next((p for p in self._players if p[0] == bus_name), None)
        if player is None:
            return {}
        if interface == "org.mpris.MediaPlayer2":
            return {"Identity": player[1]}
        import time
        mine = self._player_pass
        row = mine.rows.pop(player[2], None) if getattr(mine, "stale_at", 0) >= time.monotonic() else None
        if row is None:  # Not read in this pass, such as resume_if_still_paused's check: read it now.
            row = (self._mac_players(timeout) or {}).get(player[2])
        if row is None:
            return {}
        return {"PlaybackStatus": row["status"], "Metadata": {
            "xesam:title": row["title"], "xesam:artist": [row["artist"]], "xesam:album": row["album"]}}

    def mpris_call(self, bus_name, method, timeout=1.0):
        if method not in ("Pause", "Play", "PlayPause"):
            return False, f"Unsupported media method {method!r}."
        if bus_name.startswith(MAC_KEY_BUS) and bus_name[len(MAC_KEY_BUS):] in MAC_KEY_APPS.values():
            return self._media_key(bus_name[len(MAC_KEY_BUS):], method, timeout)
        player = next((p for p in self._players if p[0] == bus_name), None)
        if player is None:
            return False, NOT_YET
        return self._mac_player_command(player, (method,), timeout)

    def hyprland_json(self, command, timeout=0.5):
        return None

    def sink_inputs(self, timeout=0.5, include_fixed=True):
        """Spotify and Music with their own volume, then every other app that plays sound now, from CoreAudio. macOS
        has no volume per app, so another app is marked fixed: media.py counts it as audible but never ducks it. None
        when the player read fails, so a restore keeps its note and tries again."""
        rows = self._mac_players(timeout)
        if rows is None:
            return None
        streams = [{"index": index, "corked": row["status"] != "Playing", "mute": False,
                    "volumes": [round(row["volume"] * 65536 / 100)], "app": name, "binary": "", "pid": None, "media": "",
                    "title": row["title"], "node": "", "passive": False, "virtual": False}
                   for _, name, bundle, index in self._players if (row := rows.get(bundle))]
        if not include_fixed:
            return streams
        # A player read above is a stream already. One that could not be read (refused Automation, a failed event)
        # stays here as a fixed stream: audible, never ducked. None or below 14.2: other sound is unknown.
        for obj, pid, bundle in self._mac_other_output(timeout) or ():
            if bundle not in rows:
                streams.append({"index": obj, "corked": False, "mute": False, "volumes": [65536],
                                "app": bundle or f"pid {pid}", "binary": "", "pid": pid, "media": "", "title": "",
                                "node": "", "passive": False, "virtual": False, "fixed": True})
        return streams

    def microphone_busy(self, timeout=0.4):
        """Return active macOS call blockers as Linux-compatible caller dicts ({name, pid, binary}), [] when idle,
        or None when either probe fails (which hush paths treat as busy)."""
        mics = _mac_mic_apps(timeout=timeout)
        cam = _mac_camera_active()
        if mics is None or cam is None:
            return None
        busy = list(mics)
        if cam:
            busy.append({"name": "camera", "pid": None, "binary": "camera"})
        return busy

    sound_settings = "System Settings, Sound, Input"

    def service_health(self, timeout=5.0):
        """launchd's job state. launchd keeps no restart count that verify reads, so restarts is None."""
        return {"active": self.service_state("rook.service") == "active", "restarts": None}

    def helper_access(self, timeout=10.0):
        """Read permissions from a child of the running Mac host without prompting."""
        import json
        import subprocess
        if not (os.environ.get("ROOK_MAC_HELPER") or os.environ.get("ROOK_HELPER")
                or os.environ.get("ROOK_MAC_HOST") == "python"):
            return None
        try:
            done = subprocess.run(self.helper_command("--check-access"), env=self._helper_env(),
                                  stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
            state = json.loads(done.stdout.strip().splitlines()[-1])
        except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
            return None
        return state if isinstance(state, dict) else None

    def talk_key_access(self):
        """Whether Input Monitoring is in force for this build of Rook.app. A switch left on for an older build that was
        signed differently reads false here, which is the truth: the key stays deaf."""
        state = self.helper_access()
        return None if state is None else state.get("input") is True

    def mic_access(self):
        """Whether Rook.app may record."""
        state = self.helper_access()
        return None if state is None else state.get("microphone") == "allowed"

    def audio_device(self, direction="input", timeout=10.0):
        """The default input (or output) device, from system_profiler: virtual for a CoreAudio virtual device such as
        a loopback driver, real for built-in, USB, Bluetooth and other hardware, unknown for an aggregate."""
        import json
        import subprocess
        try:
            done = subprocess.run(["system_profiler", "SPAudioDataType", "-json"], stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, timeout=timeout)
            groups = json.loads(done.stdout).get("SPAudioDataType") or []
        except (OSError, subprocess.TimeoutExpired, ValueError, AttributeError):
            return {"name": None, "kind": "unknown"}
        flag, count = (("coreaudio_default_audio_input_device", "coreaudio_device_input") if direction == "input" else
                       ("coreaudio_default_audio_output_device", "coreaudio_device_output"))
        devices = [d for g in groups if isinstance(g, dict) for d in g.get("_items") or () if isinstance(d, dict)]
        device = next((d for d in devices if d.get(flag) == "spaudio_yes"), None)
        if device is None:
            return {"name": None, "kind": "none" if not any(d.get(count) for d in devices) else "unknown"}
        transport = str(device.get("coreaudio_device_transport") or "")
        kind = ("virtual" if transport.endswith("_virtual") else "unknown" if transport.endswith("_aggregate") or not transport
                else "real")
        return {"name": device.get("_name"), "kind": kind}

    def set_sink_input_volume(self, index, values, timeout=0.5):
        """Set Spotify's or Music's own volume (0 to 100) from a stream volume (0 to 65536)."""
        if not values:
            return False, "No channel volumes given."
        player = next((p for p in self._players if p[3] == index), None)
        if player is None:
            return False, NOT_YET
        return self._mac_player_command(player, ("volume", str(max(0, min(100, round(max(values) * 100 / 65536))))),
                                        timeout)

    def sink_input_watch_command(self):
        return None

    def desktop_theme(self):
        import subprocess
        try:
            done = subprocess.run(["defaults", "read", "-g", "AppleInterfaceStyle"],
                                  capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if done.returncode == 0 and "dark" in done.stdout.lower():
            return "dark"
        if done.returncode == 1:
            return "light"
        return None

    def _mac_output_uid(self, wanted=None):
        import ctypes
        ca = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")

        _Addr = _mac_address_type()

        ca.AudioObjectGetPropertyDataSize.argtypes = [
            ctypes.c_uint32, ctypes.POINTER(_Addr), ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32),
        ]
        ca.AudioObjectGetPropertyDataSize.restype = ctypes.c_int32
        ca.AudioObjectGetPropertyData.argtypes = [
            ctypes.c_uint32, ctypes.POINTER(_Addr), ctypes.c_uint32, ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p,
        ]
        ca.AudioObjectGetPropertyData.restype = ctypes.c_int32
        cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
        cf.CFStringGetCString.restype = ctypes.c_bool
        cf.CFRelease.argtypes = [ctypes.c_void_p]

        def fourcc(tag):
            return int.from_bytes(tag.encode("ascii"), "big")

        glob, outp = fourcc("glob"), fourcc("outp")

        def get_u32(obj, tag, scope=glob):
            addr = _Addr(fourcc(tag), scope, 0)
            val, size = ctypes.c_uint32(0), ctypes.c_uint32(4)
            st = ca.AudioObjectGetPropertyData(obj, ctypes.byref(addr), 0, None, ctypes.byref(size), ctypes.byref(val))
            return val.value if st == 0 else None

        def get_str(obj, tag):
            addr = _Addr(fourcc(tag), glob, 0)
            ref = ctypes.c_void_p()
            size = ctypes.c_uint32(ctypes.sizeof(ref))
            st = ca.AudioObjectGetPropertyData(obj, ctypes.byref(addr), 0, None, ctypes.byref(size), ctypes.byref(ref))
            if st != 0 or not ref.value:
                return None
            buf = ctypes.create_string_buffer(512)
            ok = cf.CFStringGetCString(ref, buf, 512, 0x08000100)
            cf.CFRelease(ref)
            return buf.value.decode("utf-8", "replace") if ok else None

        def has_output(dev):
            addr = _Addr(fourcc("stm#"), outp, 0)
            size = ctypes.c_uint32(0)
            return ca.AudioObjectGetPropertyDataSize(dev, ctypes.byref(addr), 0, None, ctypes.byref(size)) == 0 and size.value > 0

        default_id = get_u32(1, "dOut")
        if not wanted and default_id and has_output(default_id):
            transport = get_u32(default_id, "tran")
            if transport is not None and transport != fourcc("virt") and get_u32(default_id, "livn"):
                return None
        addr = _Addr(fourcc("dev#"), glob, 0)
        size = ctypes.c_uint32(0)
        if ca.AudioObjectGetPropertyDataSize(1, ctypes.byref(addr), 0, None, ctypes.byref(size)) != 0 or size.value < 4:
            return wanted
        ids = (ctypes.c_uint32 * (size.value // 4))()
        if ca.AudioObjectGetPropertyData(1, ctypes.byref(addr), 0, None, ctypes.byref(size), ids) != 0:
            return wanted
        devices = []
        for dev in ids:
            if not has_output(dev):
                continue
            tt = get_u32(dev, "tran")
            devices.append({
                "id": int(dev),
                "name": get_str(dev, "lnam") or "",
                "uid": get_str(dev, "uid ") or "",
                "transport": tt.to_bytes(4, "big").decode("ascii", "replace") if tt is not None else "",
                "alive": get_u32(dev, "livn") != 0,
            })
        return self._choose_output_uid(devices, default_id, wanted=wanted)

    @staticmethod
    def _choose_output_uid(devices, default_id, wanted=None):
        """Pick a CoreAudio output device UID, skipping virtual defaults (e.g. BlackHole) when hardware output exists."""
        want = (wanted or "").strip()
        if want:
            low = want.lower()
            for dev in devices:
                if dev.get("uid") == want or dev.get("name", "").lower() == low:
                    return dev.get("uid") or want
            return want
        default_dev = next((d for d in devices if d.get("id") == default_id), None)
        if default_dev and default_dev.get("alive", True) and default_dev.get("transport") != "virt":
            return None
        hardware = [d for d in devices if d.get("alive", True) and d.get("transport") != "virt" and d.get("uid")]
        for dev in hardware:
            if dev.get("transport") == "bltn":
                return dev["uid"]
        return hardware[0]["uid"] if hardware else None

    def play_pcm(self, sample_rate, volume, generate, text, stop, voiced, on_start, on_length, played, levels=None, muted=None, pause_ctrl=None):
        import ctypes
        import time
        import wave
        if muted is not None:
            stop = _PlaybackStop(stop, muted)
            if stop.is_set():
                return None
        # Stream 16-bit mono PCM through native CoreAudio AudioQueue (no PortAudio), or a null/file sink when ROOK_AUDIO_OUT is set.
        sink_spec = (os.environ.get("ROOK_AUDIO_OUT") or "").strip()

        class _FileSink:
            def __init__(self):
                self._wav = None
                self._raw = None
                self._closed = False
                self._frames = 0
                if sink_spec == "null":
                    return
                path = Path(sink_spec)
                path.parent.mkdir(parents=True, exist_ok=True)
                if path.suffix.lower() == ".wav":
                    w = wave.open(str(path), "wb")
                    w.setnchannels(1)
                    w.setsampwidth(2)
                    w.setframerate(sample_rate)
                    self._wav = w
                else:
                    self._raw = open(path, "wb")

            def write(self, data, _stop):
                if self._closed or not data:
                    return
                scaled = _HelperDesktop.scale_pcm(data, volume)
                self._frames += len(data) // 2
                if self._wav is not None:
                    self._wav.writeframes(scaled)
                elif self._raw is not None:
                    self._raw.write(scaled)

            def pause(self):
                return self._frames

            def resume(self):
                return self._frames

            def drain(self, _stop):
                return

            def drain_step(self, _stop, _pause_ctrl):
                return True

            def abort(self):
                self._closed = True

            def close(self):
                self._closed = True
                if self._wav is not None:
                    self._wav.close()
                    self._wav = None
                if self._raw is not None:
                    self._raw.close()
                    self._raw = None

        mac_self = self

        class _AudioQueueSink:
            _leaked_callbacks = []

            def __init__(self):
                self._at = ctypes.CDLL("/System/Library/Frameworks/AudioToolbox.framework/AudioToolbox")
                self._cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")

                _ASBD, _AQBuf, _AudioTimeStamp = _mac_queue_types()
                self._ts_type = _AudioTimeStamp
                aq_ref = ctypes.c_void_p
                buf_ptr = ctypes.POINTER(_AQBuf)
                cb_type = ctypes.CFUNCTYPE(None, ctypes.c_void_p, aq_ref, buf_ptr)
                at, cf = self._at, self._cf
                at.AudioQueueNewOutput.argtypes = [
                    ctypes.POINTER(_ASBD), cb_type, ctypes.c_void_p, ctypes.c_void_p,
                    ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(aq_ref),
                ]
                at.AudioQueueNewOutput.restype = ctypes.c_int32
                at.AudioQueueSetProperty.argtypes = [aq_ref, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32]
                at.AudioQueueSetProperty.restype = ctypes.c_int32
                at.AudioQueueSetParameter.argtypes = [aq_ref, ctypes.c_uint32, ctypes.c_float]
                at.AudioQueueSetParameter.restype = ctypes.c_int32
                at.AudioQueueAllocateBuffer.argtypes = [aq_ref, ctypes.c_uint32, ctypes.POINTER(buf_ptr)]
                at.AudioQueueAllocateBuffer.restype = ctypes.c_int32
                at.AudioQueueEnqueueBuffer.argtypes = [aq_ref, buf_ptr, ctypes.c_uint32, ctypes.c_void_p]
                at.AudioQueueEnqueueBuffer.restype = ctypes.c_int32
                at.AudioQueueFreeBuffer.argtypes = [aq_ref, buf_ptr]
                at.AudioQueueFreeBuffer.restype = ctypes.c_int32
                at.AudioQueueStart.argtypes = [aq_ref, ctypes.c_void_p]
                at.AudioQueueStart.restype = ctypes.c_int32
                at.AudioQueuePause.argtypes = [aq_ref]
                at.AudioQueuePause.restype = ctypes.c_int32
                at.AudioQueueGetCurrentTime.argtypes = [
                    aq_ref, ctypes.c_void_p, ctypes.POINTER(_AudioTimeStamp), ctypes.POINTER(ctypes.c_uint8),
                ]
                at.AudioQueueGetCurrentTime.restype = ctypes.c_int32
                at.AudioQueueStop.argtypes = [aq_ref, ctypes.c_uint8]
                at.AudioQueueStop.restype = ctypes.c_int32
                at.AudioQueueDispose.argtypes = [aq_ref, ctypes.c_uint8]
                at.AudioQueueDispose.restype = ctypes.c_int32
                cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
                cf.CFStringCreateWithCString.restype = ctypes.c_void_p
                cf.CFRelease.argtypes = [ctypes.c_void_p]

                self._buf_ptr = buf_ptr
                self._op_lock = threading.Lock()
                self._cond = threading.Condition()
                self._pending = 0
                self._queued_bytes = 0
                self._consumed_bytes = 0
                self._returned = []
                self._started = False
                self._paused = False
                self._aborted = False
                self._closed = False
                self._start_hung = False
                self._gain = max(0.0, min(1.0, float(volume)))
                self._q = aq_ref()

                @cb_type
                def _on_buf_done(_user_data, _aq, buf):
                    nbytes = int(buf.contents.mAudioDataByteSize) if buf else 0
                    with self._cond:
                        self._pending = max(0, self._pending - 1)
                        self._queued_bytes = max(0, self._queued_bytes - nbytes)
                        self._consumed_bytes += nbytes
                        if buf:
                            self._returned.append(buf)
                        self._cond.notify_all()

                self._cb = _on_buf_done
                asbd = _ASBD(float(sample_rate), 0x6C70636D, 4 | 8, 2, 1, 2, 1, 16, 0)
                st = at.AudioQueueNewOutput(ctypes.byref(asbd), self._cb, None, None, None, 0, ctypes.byref(self._q))
                if st != 0 or not self._q.value:
                    raise OSError(f"AudioQueueNewOutput failed ({st})")

                wanted = (os.environ.get("ROOK_AUDIO_DEVICE") or "").strip() or None
                try:
                    device_uid = mac_self._mac_output_uid(wanted)
                except OSError:
                    device_uid = wanted
                if device_uid:
                    cf_uid = cf.CFStringCreateWithCString(None, device_uid.encode("utf-8"), 0x08000100)
                    if cf_uid:
                        ptr = ctypes.c_void_p(cf_uid)
                        at.AudioQueueSetProperty(self._q, 0x61716364, ctypes.byref(ptr), ctypes.sizeof(ptr))
                        cf.CFRelease(cf_uid)
                at.AudioQueueSetParameter(self._q, 1, ctypes.c_float(self._gain))

            def _free_returned_locked(self):
                with self._cond:
                    stale, self._returned = self._returned, []
                for buf in stale:
                    self._at.AudioQueueFreeBuffer(self._q, buf)

            def _current_frame_locked(self):
                if self._q.value and self._started:
                    ts = self._ts_type()
                    st = self._at.AudioQueueGetCurrentTime(self._q, None, ctypes.byref(ts), None)
                    if st == 0 and (ts.mFlags & 1) and ts.mSampleTime >= 0:
                        return int(round(ts.mSampleTime))
                with self._cond:
                    return self._consumed_bytes // 2

            def pause(self):
                with self._cond:
                    self._paused = True
                    self._cond.notify_all()
                ramped = False
                with self._op_lock:
                    if self._q.value and self._started and not self._closed and not self._aborted and not self._start_hung:
                        # Parameter 4 = kAudioQueueParam_VolumeRampTime (15 ms soft fade to avoid click).
                        self._at.AudioQueueSetParameter(self._q, 4, ctypes.c_float(0.015))
                        self._at.AudioQueueSetParameter(self._q, 1, ctypes.c_float(0.0))
                        ramped = True
                if ramped and not stop.is_set():
                    time.sleep(0.016)
                with self._op_lock:
                    if self._q.value and self._started and not self._closed and not self._aborted and not self._start_hung:
                        self._at.AudioQueuePause(self._q)
                    return self._current_frame_locked()

            def resume(self):
                with self._op_lock:
                    frame = self._current_frame_locked()
                    if self._q.value and self._started and not self._closed and not self._aborted and not self._start_hung:
                        self._at.AudioQueueSetParameter(self._q, 4, ctypes.c_float(0.015))
                        self._at.AudioQueueSetParameter(self._q, 1, ctypes.c_float(self._gain))
                        st = self._at.AudioQueueStart(self._q, None)
                        if st != 0:
                            raise OSError(f"AudioQueueStart failed ({st})")
                        frame = self._current_frame_locked()
                with self._cond:
                    self._paused = False
                    self._cond.notify_all()
                return frame

            def _start_bounded(self, timeout=3.0):
                result = [None]

                def go():
                    result[0] = self._at.AudioQueueStart(self._q, None)

                starter = threading.Thread(target=go, daemon=True)
                starter.start()
                starter.join(timeout)
                if starter.is_alive():
                    self._start_hung = True
                    self._leaked_callbacks.append(self._cb)
                    raise TimeoutError("CoreAudio timed out starting playback.")
                if result[0] != 0:
                    raise OSError(f"AudioQueueStart failed ({result[0]})")

            def write(self, data, stop_ev):
                if not data or self._closed or self._aborted or stop_ev.is_set():
                    return
                max_queued = max(4096, int(sample_rate * 2))  # ~1s lookahead for gapless streaming and prompt barge-in.
                with self._cond:
                    deadline = time.monotonic() + 5.0
                    while (self._pending >= 2 and self._queued_bytes >= max_queued
                           and not self._aborted and not self._closed and not stop_ev.is_set()):
                        if self._paused:
                            self._cond.wait(0.1)
                            deadline = time.monotonic() + 5.0
                            continue
                        rem = deadline - time.monotonic()
                        if rem <= 0:
                            raise TimeoutError("CoreAudio stalled during playback.")
                        self._cond.wait(min(rem, 0.1))
                if self._closed or self._aborted or stop_ev.is_set():
                    return
                need_start = False
                with self._op_lock:
                    if self._closed or self._aborted or not self._q.value:
                        return
                    self._free_returned_locked()
                    buf = self._buf_ptr()
                    st = self._at.AudioQueueAllocateBuffer(self._q, len(data), ctypes.byref(buf))
                    if st != 0:
                        raise OSError(f"AudioQueueAllocateBuffer failed ({st})")
                    ctypes.memmove(buf.contents.mAudioData, data, len(data))
                    buf.contents.mAudioDataByteSize = len(data)
                    with self._cond:
                        self._pending += 1
                        self._queued_bytes += len(data)
                    st = self._at.AudioQueueEnqueueBuffer(self._q, buf, 0, None)
                    if st != 0:
                        with self._cond:
                            self._pending = max(0, self._pending - 1)
                            self._queued_bytes = max(0, self._queued_bytes - len(data))
                        self._at.AudioQueueFreeBuffer(self._q, buf)
                        raise OSError(f"AudioQueueEnqueueBuffer failed ({st})")
                    need_start = not self._started
                if need_start:
                    self._start_bounded()
                    with self._op_lock:
                        self._started = True
                        if (self._aborted or stop_ev.is_set()) and self._q.value:
                            self._at.AudioQueueStop(self._q, 1)

            def drain(self, stop_ev):
                with self._cond:
                    wait_budget = max(5.0, (self._queued_bytes / max(1, sample_rate * 2)) + 5.0)
                    deadline = time.monotonic() + wait_budget
                    while self._pending > 0 and not self._aborted and not self._closed and not stop_ev.is_set():
                        if self._paused:
                            self._cond.wait(0.1)
                            deadline = time.monotonic() + wait_budget
                            continue
                        rem = deadline - time.monotonic()
                        if rem <= 0:
                            raise TimeoutError("CoreAudio timed out finishing playback.")
                        self._cond.wait(min(rem, 0.1))

            def drain_step(self, stop_ev, pause_ctrl):
                with self._cond:
                    wait_budget = max(5.0, (self._queued_bytes / max(1, sample_rate * 2)) + 5.0)
                    deadline = time.monotonic() + wait_budget
                    while self._pending > 0 and not self._aborted and not self._closed and not stop_ev.is_set():
                        if pause_ctrl is not None and pause_ctrl.paused:
                            return False
                        rem = deadline - time.monotonic()
                        if rem <= 0:
                            raise TimeoutError("CoreAudio timed out finishing playback.")
                        self._cond.wait(min(rem, 0.05))
                return True

            def abort(self):
                with self._cond:
                    self._aborted = True
                    self._paused = False
                    self._cond.notify_all()
                with self._op_lock:
                    if self._q.value and self._started and not self._closed and not self._start_hung:
                        self._at.AudioQueueStop(self._q, 1)

            def close(self):
                with self._cond:
                    self._closed = True
                    self._paused = False
                    self._cond.notify_all()
                with self._op_lock:
                    q, self._q = self._q, ctypes.c_void_p()
                    if q.value and not self._start_hung:
                        if self._started:
                            self._at.AudioQueueStop(q, 1 if (stop.is_set() or self._aborted) else 0)
                        self._at.AudioQueueDispose(q, 1)

        try:
            sink = _FileSink() if sink_spec else _AudioQueueSink()
        except Exception as exc:
            return None if stop.is_set() else f"CoreAudio could not play the reply: {exc}"
        return self._play_queued(sink, "CoreAudio", sample_rate, generate, text, stop, voiced, on_start,
                                 on_length, played, levels, pause_ctrl=pause_ctrl)

    def _clipboard_commands(self):
        return ["/usr/bin/pbcopy"], ["/usr/bin/pbpaste"]

    def copy_clipboard(self, text):
        if error := super().copy_clipboard(text):
            return error
        if self.read_clipboard() != text:
            return "Clipboard did not hold the copied text."
        return None

    def service_state(self, unit):
        import subprocess
        if unit != "rook.service":
            return "inactive"
        target = f"gui/{os.getuid()}/{LAUNCHD_LABEL}"
        try:
            done = subprocess.run(["launchctl", "print", target], capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            return "inactive"
        return "active" if done.returncode == 0 and "state = running" in done.stdout else "inactive"

    def service_restart(self, try_only=False):
        import subprocess
        if try_only and self.service_state("rook.service") != "active":
            return 0, ""
        target = f"gui/{os.getuid()}/{LAUNCHD_LABEL}"
        try:
            done = subprocess.run(["launchctl", "kickstart", "-k", target], capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired) as error:
            return 1, str(error)
        return done.returncode, (done.stderr or done.stdout or "").strip()

    def exit_process(self, code):
        sys.stdout.flush()
        sys.stderr.flush()
        sys.exit(code)

    def open_video(self, path, title=None):
        """Open a video in macOS's default media player (QuickTime Player or user default)."""
        import subprocess
        return subprocess.Popen(["open", str(Path(path).resolve())], stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


class _Windows(_HelperDesktop):
    supports_overlay = supports_capture = supports_hyprland = supports_speech_pause = False

    def runtime_dir(self):
        return self.cache_dir() / "rook/run"

    def python_exe(self):
        return sys.executable

    python3_exe = python_exe

    def find_tool(self, name):
        import shutil
        return shutil.which(name) if Path(name).suffix else shutil.which(f"{name}.exe") or shutil.which(name)

    def ffmpeg_exe(self):
        return self.find_tool("ffmpeg") or "ffmpeg.exe"

    def tailscale_exe(self):
        installed = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale/tailscale.exe"
        return str(installed) if installed.is_file() else self.find_tool("tailscale") or "tailscale.exe"

    def uptime_seconds(self):
        import ctypes
        tick = ctypes.windll.kernel32.GetTickCount64
        tick.restype = ctypes.c_uint64
        return tick() / 1000.0

    def process_cwd(self, pid, fallback=None):
        return fallback or os.getcwd()

    def desktop_capabilities(self, timeout=1.0):
        return {"hyprland": False, "overlay": False, "capture": Path(helper_exe()).is_file(), "grim": False}

    def find_session(self):
        return []

    sound_settings = "Windows Settings > System > Sound"
    _player_pass = threading.local()

    def has_keys(self):
        return Path(helper_exe()).is_file()

    def has_media(self):
        return os.environ.get("ROOK_DISABLE_MEDIA") != "1" and Path(helper_exe()).is_file()

    def stage_command(self):
        return None

    def open_video(self, path, title=None):
        """Open a video in Windows's default media player."""
        os.startfile(str(Path(path).resolve()))
        return None

    def seconds_since_key(self):
        import ctypes as c
        info = (c.c_uint32 * 2)(8, 0)  # LASTINPUTINFO has a size and a 32-bit tick count.
        if c.windll.user32.GetLastInputInfo(info):
            return ((round(self.uptime_seconds() * 1000) - info[1]) & 0xffffffff) / 1000
        return None

    def screen_locked(self):
        import ctypes as c
        user = c.WinDLL("user32", use_last_error=True)
        user.OpenInputDesktop.restype = c.c_void_p
        desktop = c.c_void_p(user.OpenInputDesktop(0, False, 0x0100))  # DESKTOP_SWITCHDESKTOP
        if not desktop:
            return True if c.get_last_error() == 5 else None
        try:
            return not user.SwitchDesktop(desktop)
        finally:
            user.CloseDesktop(desktop)

    def hyprland_json(self, command, timeout=0.5):
        if command != "monitors":
            return None
        import ctypes as c
        from ctypes import wintypes as w
        user = c.windll.user32
        monitors = []
        callback = c.WINFUNCTYPE(w.BOOL, w.HANDLE, w.HDC, c.POINTER(w.RECT), w.LPARAM)

        class MonitorInfo(c.Structure):
            _fields_ = [("size", w.DWORD), ("bounds", w.RECT), ("work", w.RECT), ("flags", w.DWORD),
                        ("device", w.WCHAR * 32)]

        @callback
        def collect(handle, dc, rect, data):
            info = MonitorInfo(c.sizeof(MonitorInfo))
            if user.GetMonitorInfoW(w.HANDLE(handle), c.byref(info)):
                name = info.device.removeprefix("\\\\.\\")
                monitors.append({"name": name, "description": info.device + (" (primary)" if info.flags & 1 else "")})
            return True

        return monitors if user.EnumDisplayMonitors(None, None, collect, 0) else None

    def _helper(self, *args, timeout):
        import subprocess
        try:
            result = subprocess.run(self._helper_command(*args), stdin=subprocess.DEVNULL, capture_output=True,
                                    timeout=timeout, **subprocess_kwargs())
        except (OSError, subprocess.TimeoutExpired) as error:
            return None, str(error)
        if result.returncode:
            return None, result.stderr.decode(errors="replace").strip() or "The helper failed."
        return result.stdout, None

    def _rows(self, *args, timeout):
        import json
        output, _ = self._helper(*args, timeout=timeout)
        try:
            rows = json.loads(output) if output else None
        except ValueError:
            return None
        return rows if isinstance(rows, list) and all(isinstance(r, dict) for r in rows) else None

    def sink_inputs(self, timeout=0.5):
        return self._rows("audio", "sessions", timeout=timeout)

    def set_sink_input_volume(self, index, values, timeout=0.5):
        if isinstance(values, (list, tuple)):
            if not values:
                return False, "No channel volumes given."
            values = max(values)
        output, error = self._helper("audio", "set-volume", str(index), str(int(values)), timeout=timeout)
        return output is not None, error

    def sink_input_watch_command(self):
        return self._helper_command("audio", "watch") if self.has_media() else None

    def talk_key_access(self):
        return self.has_keys()

    def microphone_busy(self, timeout=0.4):
        rows = self._rows("audio", "capture-sessions", timeout=timeout)
        if rows is None or any(not isinstance(row.get("properties"), dict) or "index" not in row for row in rows):
            return None
        return call_streams(rows)

    def mpris_list(self, timeout=0.5):
        import time
        rows = self._rows("media", "list", timeout=timeout) or []
        self._player_pass.rows = {row["bus"]: row for row in rows if row.get("bus")}
        self._player_pass.stale_at = time.monotonic() + timeout
        return [{"bus": bus, "pid": row.get("pid"), "process": row.get("app")}
                for bus, row in self._player_pass.rows.items()]

    def mpris_properties(self, bus_name, interface="org.mpris.MediaPlayer2.Player", timeout=0.5):
        import time
        mine = self._player_pass
        if time.monotonic() >= getattr(mine, "stale_at", 0) or bus_name not in mine.rows:
            self.mpris_list(timeout)
        row = mine.rows.get(bus_name)
        if not row:
            return {}
        if interface == "org.mpris.MediaPlayer2":
            return {"Identity": row.get("app")}
        mine.rows.pop(bus_name)
        return {"PlaybackStatus": row.get("status"), "Metadata": {
            "xesam:title": row.get("title"), "xesam:artist": [row.get("artist")], "xesam:album": row.get("album")}}

    def mpris_call(self, bus_name, method, timeout=1.0):
        if method == "PlayPause":
            status = self.mpris_properties(bus_name, timeout=timeout).get("PlaybackStatus")
            if not status:
                return False, "The player did not report its playback state."
            method = "Pause" if status == "Playing" else "Play"
        if method not in ("Pause", "Play"):
            return False, NOT_YET
        self._player_pass.stale_at = 0
        output, error = self._helper("media", method.lower(), bus_name, timeout=timeout)
        return output is not None, error

    def audio_device(self, direction="input", timeout=2.0):
        try:
            import sounddevice as sd
            device = sd.query_devices(kind=direction)
        except (ImportError, OSError):
            return {"name": None, "kind": "unknown"}
        except sd.PortAudioError:
            return {"name": None, "kind": "none"}
        name = device["name"]
        virtual = ("stereo mix", "what u hear", "virtual audio cable", "vb-audio virtual cable", "cable output",
                   "voicemeeter output", "loopback")
        return {"name": name, "kind": "virtual" if any(v in name.lower() for v in virtual) else "real"}

    def mic_access(self):
        try:
            import winreg
            path = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
            for root, key in ((winreg.HKEY_LOCAL_MACHINE, path), (winreg.HKEY_CURRENT_USER, path + r"\NonPackaged")):
                with winreg.OpenKey(root, key) as handle:
                    if winreg.QueryValueEx(handle, "Value")[0] == "Deny":
                        return False
            return True
        except OSError:
            return None

    def desktop_theme(self):
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
                return "light" if winreg.QueryValueEx(key, "AppsUseLightTheme")[0] else "dark"
        except OSError:
            return None

    def service_health(self, timeout=5.0):
        return {"active": self.service_state("rook.service") == "active", "restarts": None}

    def play_pcm(self, sample_rate, volume, generate, text, stop, voiced, on_start, on_length, played, levels=None,
                 muted=None, pause_ctrl=None):
        if muted is not None:
            stop = _PlaybackStop(stop, muted)
        if stop.is_set():
            return None
        stream = None
        try:
            import sounddevice as sd
            device = next((api["default_output_device"] for api in sd.query_hostapis()
                           if api["name"] == "Windows WASAPI"), -1)
            if device < 0:
                return "Windows has no default WASAPI output device."
            stream = sd.RawOutputStream(device=device, samplerate=sample_rate, channels=1, dtype="int16",
                                        extra_settings=sd.WasapiSettings(auto_convert=True))
            stream.start()
            if levels is not None:
                levels.latency = stream.latency
        except Exception as exc:
            if stream is not None:
                stream.close()
            return None if stop.is_set() else f"WASAPI could not play the reply: {exc}"

        class WasapiSink:
            aborted = False

            def write(self, audio, stop):
                pcm = _HelperDesktop.scale_pcm(audio, volume)
                if not stop.is_set():
                    stream.write(pcm)

            def drain(self, stop):
                if not stop.is_set():
                    stream.stop()

            def abort(self):
                if not self.aborted:
                    self.aborted = True
                    stream.abort()

            def close(self):
                stream.close()

        return self._play_queued(WasapiSink(), "WASAPI", sample_rate, generate, text, stop, voiced, on_start,
                                 on_length, played, levels)

    def _clipboard_commands(self):
        ps = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command"]
        return (ps + ["[Console]::InputEncoding = [Text.Encoding]::UTF8; $v = [Console]::In.ReadToEnd(); "
                      "if ($v.Length) { Set-Clipboard -Value $v -ErrorAction Stop } "
                      "else { Set-Clipboard -Value $null -ErrorAction Stop }"],
                ps + ["[Console]::OutputEncoding = [Text.Encoding]::UTF8; [Console]::Write((Get-Clipboard -Raw -ErrorAction Stop))"])

    def service_state(self, unit):
        if unit == "rook.service":
            import relay
            if relay.ask_rook("ready", wait=2) is not None:
                return "active"
        return "inactive"

    def service_restart(self, try_only=False):
        import relay
        answer = relay.ask_rook("restart", wait=5)
        if answer is None:
            return (0, "") if try_only else (1, "Rook is not running.")
        return (0, "") if answer.get("ok") else (1, answer.get("error", "Rook did not restart."))


PLATFORM = _Windows() if IS_WINDOWS else _Mac() if IS_MAC else _Linux()


def local_date(pattern, at=None):
    """Format the local day without a leading zero on every platform."""
    import time
    local = time.localtime(at)
    return time.strftime(pattern.replace("{day}", str(local.tm_mday)), local)


def venv_python(venv_dir):
    return Path(venv_dir) / ("Scripts/python.exe" if IS_WINDOWS else "bin/python")


def pid_alive(pid):
    if pid <= 0 or pid > 0xffffffff:
        return False
    if IS_WINDOWS:
        import ctypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = ctypes.c_void_p
        handle = ctypes.c_void_p(kernel.OpenProcess(0x1000, False, pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5  # Access denied.
        try:
            code = ctypes.c_ulong()
            return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except (OSError, OverflowError):
        return False
    return True


def subprocess_kwargs(new_group=False):
    if IS_WINDOWS:
        import subprocess
        return {"creationflags": subprocess.CREATE_NO_WINDOW | (subprocess.CREATE_NEW_PROCESS_GROUP if new_group else 0)}
    return {"start_new_session": True} if new_group else {}


def group_alive(pgid):
    if IS_WINDOWS:
        return pid_alive(pgid)
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    return True


def kill_tree(proc, force=False):
    import signal
    if not IS_WINDOWS:
        os.killpg(proc if isinstance(proc, int) else proc.pid, signal.SIGKILL if force else signal.SIGTERM)
        return
    if proc.returncode is not None:
        return
    if not force:
        if proc.stdin and not getattr(proc.stdin, "closed", False):
            proc.stdin.close()
        return
    import subprocess
    try:
        taskkill = Path(os.environ["SystemRoot"]) / "System32/taskkill.exe"
        done = subprocess.run([str(taskkill), "/T", "/F", "/PID", str(proc.pid)], capture_output=True,
                              timeout=5, **subprocess_kwargs())
        if not done.returncode:
            return
    except (OSError, subprocess.TimeoutExpired):
        pass
    proc.kill()


def lock_file(fd_or_file, wait=True):
    if not IS_WINDOWS:
        import fcntl
        fcntl.flock(fd_or_file, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        return
    _windows_lock(fd_or_file, wait)


def unlock_file(fd_or_file):
    if not IS_WINDOWS:
        import fcntl
        fcntl.flock(fd_or_file, fcntl.LOCK_UN)
        return
    _windows_lock(fd_or_file, None)


def _windows_lock(file, wait):
    """Lock the first byte on a synchronous handle. LockFileEx waits without a retry limit."""
    import ctypes
    import msvcrt
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = ctypes.c_void_p(msvcrt.get_osfhandle(file if isinstance(file, int) else file.fileno()))
    position = ctypes.create_string_buffer(32)  # Zeroed OVERLAPPED, offset 0 on both 32- and 64-bit Windows.
    if wait is None:
        ok = kernel.UnlockFileEx(handle, 0, 1, 0, position)
    else:
        ok = kernel.LockFileEx(handle, 2 if wait else 3, 0, 1, 0, position)
    if not ok:
        error = ctypes.get_last_error()
        if wait is False and error == 33:  # ERROR_LOCK_VIOLATION
            raise BlockingIOError("Another process holds the lock.")
        raise ctypes.WinError(error)


def pipe_reader(stream, size):
    """Return a timed pipe read for Windows, where select only accepts sockets."""
    import queue
    chunks = queue.SimpleQueue()

    def pump():
        try:
            while chunk := os.read(stream.fileno(), size):
                chunks.put(chunk)
        except (OSError, ValueError) as error:
            chunks.put(error)
        finally:
            chunks.put(b"")

    def read(timeout):
        try:
            chunk = chunks.get(timeout=timeout)
        except queue.Empty:
            return None
        if isinstance(chunk, Exception):
            raise chunk
        return chunk

    threading.Thread(target=pump, daemon=True).start()
    return read


def reject_reparse(path):
    """Reject redirected Windows ancestors as well as the final name, including broken links."""
    import stat
    path = Path(path).absolute()
    for part in (*reversed(path.parents), path) if IS_WINDOWS else (path,):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise OSError(f"Refusing redirected path {part}")


def _windows_private(handle, directory=False):
    """Set a protected DACL containing only the current token's user. The handle needs WRITE_DAC."""
    import ctypes as c
    kernel = c.WinDLL("kernel32", use_last_error=True)
    security = c.WinDLL("advapi32", use_last_error=True)
    handle = c.c_void_p(handle)
    attrs = (c.c_ulong * 2)()
    if not kernel.GetFileInformationByHandleEx(handle, 9, attrs, c.sizeof(attrs)):  # FileAttributeTagInfo
        raise c.WinError(c.get_last_error())
    if attrs[0] & 0x400 or bool(attrs[0] & 0x10) != directory:
        raise OSError("Refusing a reparse point or unexpected file type.")
    flags = c.c_ulong()
    if not kernel.GetVolumeInformationByHandleW(handle, None, 0, None, None, c.byref(flags), None, 0):
        raise c.WinError(c.get_last_error())
    if not flags.value & 8:  # FILE_PERSISTENT_ACLS
        raise OSError("The volume cannot store private file permissions.")
    user = c.create_string_buffer(512)  # TOKEN_USER and its SID.
    length = c.c_ulong()
    if not security.GetTokenInformation(c.c_void_p(-4), 1, user, len(user), c.byref(length)):
        raise c.WinError(c.get_last_error())
    sid = c.c_void_p.from_buffer(user)
    default_owner = c.create_string_buffer(512)  # An elevated token can create files owned by Administrators.
    if not security.GetTokenInformation(c.c_void_p(-4), 4, default_owner, len(default_owner), c.byref(length)):
        raise c.WinError(c.get_last_error())
    owner_sid = c.c_void_p.from_buffer(default_owner)
    owner, descriptor = c.c_void_p(), c.c_void_p()
    result = security.GetSecurityInfo(handle, 1, 1, c.byref(owner), None, None, None, c.byref(descriptor))
    if result:
        raise c.WinError(result)
    try:
        if not owner or not (security.EqualSid(owner, sid) or security.EqualSid(owner, owner_sid)):
            raise PermissionError("The current user does not own this path.")
    finally:
        kernel.LocalFree(descriptor)
    acl = c.create_string_buffer(512)
    if not security.InitializeAcl(acl, len(acl), 2) or not security.AddAccessAllowedAceEx(
            acl, 2, 3 if directory else 0, 0x1f01ff, sid):  # FILE_ALL_ACCESS, inheritable for folders.
        raise c.WinError(c.get_last_error())
    result = security.SetSecurityInfo(handle, 1, c.c_ulong(0x80000004), None, None, acl, None)  # Protected DACL.
    if result:
        raise c.WinError(result)


def _windows_open(path, flags, directory=False):
    import _winapi
    import msvcrt
    reject_reparse(path)
    access = 0x80  # FILE_READ_ATTRIBUTES
    if directory or flags & (os.O_WRONLY | os.O_RDWR):
        access |= 0x60000  # READ_CONTROL | WRITE_DAC
    if not directory:
        access |= 0xc0000000 if flags & os.O_RDWR else 0x40000000 if flags & os.O_WRONLY else 0x80000000
    disposition = 1 if flags & os.O_EXCL else 4 if flags & os.O_CREAT else 3
    # OPEN_REPARSE_POINT also protects the final name if it changed since lstat. Truncate only after validation.
    handle = _winapi.CreateFile(str(path), access, 7, 0, disposition, 0x02200000, 0)
    try:
        if directory or flags & (os.O_WRONLY | os.O_RDWR):
            _windows_private(handle, directory)
        else:
            import ctypes
            attrs = (ctypes.c_ulong * 2)()
            if not ctypes.windll.kernel32.GetFileInformationByHandleEx(ctypes.c_void_p(handle), 9, attrs, 8) \
                    or attrs[0] & 0x410:
                raise OSError(f"Refusing unsafe file {path}")
        if directory:
            return
        fd = msvcrt.open_osfhandle(handle, os.O_BINARY | flags & (os.O_APPEND | os.O_RDWR | os.O_WRONLY))
        handle = None  # The descriptor now owns the handle.
        if flags & os.O_TRUNC:
            try:
                os.ftruncate(fd, 0)
            except BaseException:
                os.close(fd)
                raise
        return fd
    finally:
        if handle is not None:
            _winapi.CloseHandle(handle)


def open_file(path, flags, mode=0o600):
    """Open a private file without following a link."""
    if IS_WINDOWS:
        return _windows_open(path, flags)
    return os.open(path, flags | O_NOFOLLOW, mode)


def fchmod(fd, mode):
    if not IS_WINDOWS:
        return os.fchmod(fd, mode)
    import ctypes
    import msvcrt
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.ReOpenFile.restype = ctypes.c_void_p
    handle = kernel.ReOpenFile(ctypes.c_void_p(msvcrt.get_osfhandle(fd)), 0x60080, 7, 0x00200000)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        _windows_private(handle)
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


def ensure_private_file(path):
    """Require an existing regular file and restrict it to this user."""
    import stat
    path = Path(path)
    reject_reparse(path)
    if not stat.S_ISREG(path.lstat().st_mode):
        raise OSError(f"Refusing unsafe file {path}")
    fd = open_file(path, os.O_WRONLY | O_NONBLOCK)
    try:
        if not IS_WINDOWS:
            fchmod(fd, 0o600)
    finally:
        os.close(fd)
    return path


def ensure_dir(path):
    """Create a private directory (mode 0700) owned by this user, refusing symlinks."""
    import stat
    folder = Path(path)
    if IS_WINDOWS:
        reject_reparse(folder)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        _windows_open(folder, 0, directory=True)
        return folder
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = folder.lstat()
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise OSError(f"Refusing unsafe runtime folder {folder}")
    folder.chmod(0o700)
    return folder


def tcp_inbox():
    return IS_WINDOWS or os.environ.get("ROOK_FORCE_TCP_INBOX") == "1"


def inbox_file(path):
    return Path(f"{path}.json") if tcp_inbox() else Path(path)


async def serve_inbox(path, handler):
    """Authenticate loopback clients before the normal request reader sees any bytes."""
    import asyncio
    import hmac
    import json
    import secrets
    import tempfile
    if not tcp_inbox():
        server = await asyncio.start_unix_server(handler, path)
        Path(path).chmod(0o600)
        return server

    token = secrets.token_hex(32)

    async def accept(reader, writer):
        try:
            try:
                header = json.loads(await asyncio.wait_for(reader.readline(), 2))
            except (OSError, ValueError, RecursionError):
                return
            key = header.get("token") if isinstance(header, dict) else None
            if isinstance(key, str) and key.isascii() and hmac.compare_digest(key, token):
                await handler(reader, writer)
        finally:
            writer.close()

    target = inbox_file(path)
    reject_reparse(target)
    server = await asyncio.start_server(accept, "127.0.0.1", 0)
    try:
        fd, temp = tempfile.mkstemp(dir=target.parent, prefix=".rook-inbox-")
        try:
            with os.fdopen(fd, "w") as out:
                fchmod(fd, 0o600)
                json.dump({"port": server.sockets[0].getsockname()[1], "token": token}, out)
            os.replace(temp, target)
        finally:
            Path(temp).unlink(missing_ok=True)
    except BaseException:
        server.close()
        raise
    return server


def _inbox_address(path):
    import json
    with os.fdopen(open_file(inbox_file(path), os.O_RDONLY), "rb") as file:
        try:
            record = json.loads(file.read(4096))
            port, token = record["port"], record["token"]
            if type(port) is int and 0 < port <= 65535 and isinstance(token, str) and token:
                return ("127.0.0.1", port), (json.dumps({"token": token}) + "\n").encode()
        except (ValueError, KeyError, TypeError, RecursionError):
            pass
    raise OSError("The inbox address is invalid.")


def connect_inbox(path, timeout):
    import socket
    if tcp_inbox():
        address, header = _inbox_address(path)
        sock = socket.socket(socket.AF_INET)
    else:
        address, header = str(path), None
        sock = socket.socket(socket.AF_UNIX)
    try:
        sock.settimeout(timeout)
        sock.connect(address)
        if header:
            sock.sendall(header)
        return sock
    except BaseException:
        sock.close()
        raise


async def open_inbox(path):
    import asyncio
    if not tcp_inbox():
        return await asyncio.open_unix_connection(path)
    address, header = _inbox_address(path)
    reader, writer = await asyncio.open_connection(*address)
    try:
        writer.write(header)
        await writer.drain()
    except BaseException:
        writer.close()
        raise
    return reader, writer


def paste_folder():
    """A descriptor of $XDG_RUNTIME_DIR/rook-paste, where the overlay leaves pasted images for Rook: made 0700 when
    missing, never reached through a link, and only when this user owns it. Every open, listing and removal in it goes
    through this descriptor. None without XDG_RUNTIME_DIR or when the folder is not safe: then nothing is pasted."""
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if IS_WINDOWS or not runtime:
        return None
    path = os.path.join(runtime, "rook-paste")
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        pass
    except OSError:
        return None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        if os.fstat(fd).st_uid == os.getuid():
            os.fchmod(fd, 0o700)
            return fd
    except OSError:
        pass
    os.close(fd)
    return None


def runtime_dir():
    return PLATFORM.runtime_dir()


def config_dir():
    return PLATFORM.config_dir()


def state_dir():
    return PLATFORM.state_dir()


def data_dir():
    return PLATFORM.data_dir()


def cache_dir():
    return PLATFORM.cache_dir()


AIRTYPE_PINS = ("XDG_CONFIG_HOME", "XDG_CACHE_HOME")
_AIRTYPE_LOCK = threading.RLock()


def airtype_env(base=None) -> dict[str, str]:
    env = dict(os.environ if base is None else base)
    if IS_MAC:
        env.update(XDG_CONFIG_HOME=str(config_dir()), XDG_CACHE_HOME=str(cache_dir()))
    return env


def import_airtype():
    """AirType reads config paths at import and resolves its model directory later."""
    if not IS_MAC:
        import airtype
        return airtype
    with _AIRTYPE_LOCK:
        previous = {key: os.environ.get(key) for key in AIRTYPE_PINS}
        try:
            os.environ.update(airtype_env({}))
            import airtype.config
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        airtype.config.model_base_dir = lambda: cache_dir() / "airtype" / "models"
        return airtype


class LazyPath(os.PathLike):
    """A module's path, worked out from the environment each time it is used, never once at import. Code uses it as
    a Path: it passes to open() and Path(), joins with /, and reads any Path attribute. A self-check that points HOME
    or an XDG folder at scratch after the import gets the scratch path. A real run gets the same path as before."""

    __slots__ = ("_make",)

    def __init__(self, make):
        self._make = make

    def __fspath__(self):
        return os.fspath(self._make())

    def __getattr__(self, name):
        return getattr(self._make(), name)

    def __str__(self):
        return str(self._make())

    def __repr__(self):
        return repr(self._make())

    def __format__(self, spec):
        return format(self._make(), spec)

    def __truediv__(self, other):
        return self._make() / other

    def __rtruediv__(self, other):
        return other / self._make()

    def __eq__(self, other):
        return self._make() == (other._make() if isinstance(other, LazyPath) else other)

    def __hash__(self):
        return hash(self._make())


CHECK_SCRATCH_MARK = ".rook-check-scratch"  # A check run leaves this file in each scratch folder it makes.
CHECK_FOLDERS = ("HOME", "XDG_STATE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR")
# The agents' own folders. Unset, they sit under HOME. Set, each must be scratch too.
CHECK_AGENT_FOLDERS = ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "PI_CODING_AGENT_DIR", "PI_CODING_AGENT_SESSION_DIR")
# The variables that point git at a repository. Others, such as GIT_EDITOR, say how git behaves, not where.
CHECK_GIT_LOCATORS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                      "GIT_ALTERNATE_OBJECT_DIRECTORIES")


def refuse_real_state():
    """Stop a self-check at once, before it writes anything, if it could reach the owner's real state. HOME, every
    XDG folder, the folders Rook works out from them, and the working folder must each sit inside a scratch folder
    that the check run made and marked. No variable that locates a project may be set, and the owner's user bus may
    not be named. Every check calls this first.

    It does not cover HF_HOME, UV_CACHE_DIR, UV_PYTHON_INSTALL_DIR, or the recogniser and voice folders that
    release-checks links into each scratch folder. They point at the real caches on purpose: they hold model files
    that a check only reads, and a copy per check would cost hundreds of MB. A working folder inside a git repository
    is refused even when that repository is the home folder itself, because git and the memory tools would then work
    on that repository."""
    def refuse(problem):
        sys.exit(f"Check refused: {problem}. Run checks through scripts/release-checks.")

    for name in ("CLAUDE_PROJECT_DIR", *CHECK_GIT_LOCATORS):
        if name in os.environ:
            refuse(f"{name} is set, and it can lead a check to a real project")
    if IS_WINDOWS:
        import ctypes
        profile = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 40, None, 0, profile):  # CSIDL_PROFILE
            refuse("Windows could not identify the user profile")
        real = [Path(profile.value).resolve()]
    else:
        import pwd
        uid = os.getuid()
        real = [Path(f"/run/user/{uid}")]
        if f"/run/user/{uid}/" in os.environ.get("DBUS_SESSION_BUS_ADDRESS", ""):
            refuse(f"DBUS_SESSION_BUS_ADDRESS names the user bus in /run/user/{uid}, which reaches the owner's desktop")
        try:
            real.append(Path(os.path.realpath(pwd.getpwuid(uid).pw_dir)))
        except KeyError:  # No passwd entry, as in some containers. HOME is the scratch one here, so it cannot stand in.
            pass
    folders = {name: os.environ.get(name) for name in CHECK_FOLDERS}
    if IS_WINDOWS:
        folders = {name: value for name, value in folders.items() if value is not None}
        folders["USERPROFILE"] = os.environ.get("USERPROFILE") or Path.home()
        folders["the home folder"] = Path.home()
    folders |= {name: os.environ[name] for name in CHECK_AGENT_FOLDERS if name in os.environ}
    folders |= {"the working folder": os.getcwd(), "the runtime folder": runtime_dir(), "the config folder": config_dir(),
                "the state folder": state_dir(), "the data folder": data_dir(), "the cache folder": cache_dir()}
    for label, folder in folders.items():
        if not folder:
            refuse(f"{label} is not set")
        path = Path(os.path.realpath(folder))
        base = next((p for p in (path, *path.parents) if (p / CHECK_SCRATCH_MARK).is_file()), None)
        if IS_WINDOWS and base:
            reject_reparse(base / CHECK_SCRATCH_MARK)
        if base is None or (not IS_WINDOWS and base.stat().st_uid != uid) or any(r == base or base in r.parents for r in real):
            refuse(f"{label} {path} is not inside a check's scratch folder")
    work = Path(os.path.realpath(os.getcwd()))
    for folder in (work, *work.parents):
        if (folder / ".git").exists() or (folder / ".agent-memory").exists():
            refuse(f"the working folder {work} is inside the project {folder}")


def python_exe():
    return PLATFORM.python_exe()


def python3_exe():
    return PLATFORM.python3_exe()


def false_exe():
    return PLATFORM.false_exe()


def ffmpeg_exe():
    return PLATFORM.ffmpeg_exe()


def find_tool(name):
    return PLATFORM.find_tool(name)


def tailscale_exe():
    return PLATFORM.tailscale_exe()


def uptime_seconds():
    return PLATFORM.uptime_seconds()


def process_cwd(pid, fallback=None):
    """The folder a process runs in, else fallback, else Rook's own folder."""
    return PLATFORM.process_cwd(pid, fallback)


def desktop_capabilities(timeout=1.0):
    return PLATFORM.desktop_capabilities(timeout=timeout)


def find_session():
    return PLATFORM.find_session()


def wayland_alive():
    """Whether the Wayland socket named by WAYLAND_DISPLAY still takes a connection."""
    display = os.environ.get("WAYLAND_DISPLAY", "").strip()
    return bool(display) and PLATFORM.socket_alive(os.path.join(str(PLATFORM.runtime_dir()), display))


def has_keys():
    return PLATFORM.has_keys()


def stage_command():
    return PLATFORM.stage_command()


# Rook's Excalidraw slide viewer (draw/, desktop/draw.py): a Chromium app window that Hyprland places.
DRAW_DIR = Path(__file__).resolve().parent.parent / "draw"
DRAW_BROWSERS = ("chromium", "google-chrome-stable", "google-chrome", "chromium-browser")
DRAW_CLASS = "rook-draw"
# The window's class: --class sets it under X11. Under Wayland, Chromium names an --app window chrome-<host>_<path>-
# <profile>, so the rule matches that name for the viewer's page too.
DRAW_MATCH = rf"^({DRAW_CLASS}|chrome-127\.0\.0\.1__draw_-Default)$"
# The window's size, at most, and its place: under Rook's loop, whose working forms start at 15% of the monitor's
# height (overlay.TOP_SHARE) and stand about 200 px tall, with a margin round it. Calibration knobs.
DRAW_SIZE, DRAW_TOP, DRAW_LOOP, DRAW_MARGIN = (1280, 760), 0.15, 200, 48
_draw_rules = 0  # Each window gets a rule of its own name, and the rule before it is turned off.


def draw_rule(monitor, n):
    """The Lua that hyprctl eval runs to place the viewer's next window on this monitor of Hyprland's monitors list:
    floating, without the focus on map, sized to fit, centred under Rook's loop."""
    width, height, scale = monitor.get("width") or 0, monitor.get("height") or 0, monitor.get("scale") or 1
    if (monitor.get("transform") or 0) % 2:  # Turned a quarter: its width and height swap.
        width, height = height, width
    width, height = int(width / scale), int(height / scale)
    w = max(1, min(DRAW_SIZE[0], width - 2 * DRAW_MARGIN))
    top = int(height * DRAW_TOP) + DRAW_LOOP
    h = min(DRAW_SIZE[1], height - top - DRAW_MARGIN)
    if h < DRAW_SIZE[1] // 2:  # A short monitor: the window rises over the loop rather than shrink to a strip.
        h = max(1, min(DRAW_SIZE[1], height - 2 * DRAW_MARGIN))
        top = height - h - DRAW_MARGIN
    import json
    return ("if rook_draw_rule then rook_draw_rule:set_enabled(false) end "
            f"rook_draw_rule = hl.window_rule({{name = \"rook-draw-{n}\", match = {{class = {json.dumps(DRAW_MATCH)}}}, "
            f"float = true, no_initial_focus = true, monitor = {json.dumps(str(monitor.get('name') or ''))}, "
            f"size = {{{w}, {h}}}, move = {{{(width - w) // 2}, {max(0, top)}}}}})")


def draw_command(browser, url, profile):
    """The browser's command for the viewer's app window, with its own profile and no first-run prompts."""
    return [browser, f"--app={url}", f"--class={DRAW_CLASS}", f"--user-data-dir={profile}", "--no-first-run",
            "--no-default-browser-check", "--password-store=basic"]


def draw_preview_command(browser, url, profile, width=1280, height=732):
    """Headless Chromium command for off-screen Excalidraw draft previews (never steals focus or opens a window)."""
    return [browser, "--headless=new", "--disable-gpu", f"--window-size={width},{height}",
            f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
            "--password-store=basic", "--hide-scrollbars", url]


def draw_browser(draw_dir=DRAW_DIR):
    """Whether Rook's Excalidraw slide viewer can show here: the browser for it, or None."""
    return PLATFORM.draw_browser(Path(draw_dir))


def open_draw(browser, url, profile):
    return PLATFORM.open_draw(browser, url, profile)


def open_draw_preview(browser, url, profile, width=1280, height=732):
    """Start a persistent headless Chromium preview worker for draft_slide screenshots."""
    import subprocess
    return subprocess.Popen(draw_preview_command(browser, url, profile, width, height),
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True)


def close_draw(process):
    """End the slide viewer's browser and its children, if it still runs."""
    if process.poll() is None:
        try:
            kill_tree(process)
        except ProcessLookupError:
            pass


# OS default video player launcher: keeps playback open at end and floats centered on Omarchy/Hyprland.
VIDEO_CLASS = "rook-video"
VIDEO_MAX_SIZE = (1280, 760)
VIDEO_MIN_SIZE = (640, 360)
VIDEO_MARGIN = 48
VIDEO_MIME = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
}
_video_rules = 0


def video_box(monitor, video_size=None):
    """Floating window (w, h, x, y) for a video centered on a Hyprland monitor, fitted to video_size or 16:9."""
    width, height, scale = monitor.get("width") or 0, monitor.get("height") or 0, monitor.get("scale") or 1
    if (monitor.get("transform") or 0) % 2:
        width, height = height, width
    width, height = max(1, int(width / scale)), max(1, int(height / scale))
    max_w = max(1, min(VIDEO_MAX_SIZE[0], int(width * 0.72), width - 2 * VIDEO_MARGIN))
    max_h = max(1, min(VIDEO_MAX_SIZE[1], int(height * 0.78), height - 2 * VIDEO_MARGIN))
    vw, vh = (video_size if video_size and video_size[0] > 0 and video_size[1] > 0 else (0, 0))
    if vw and vh:
        min_w, min_h = min(VIDEO_MIN_SIZE[0], max_w), min(VIDEO_MIN_SIZE[1], max_h)
        if vw <= max_w and vh <= max_h and (vw >= min_w or vh >= min_h):
            w, h = int(vw), int(vh)
        elif vw <= max_w and vh <= max_h:
            factor = min(max_w / vw, max_h / vh, max(min_w / vw, min_h / vh))
            w, h = max(1, round(vw * factor)), max(1, round(vh * factor))
        elif vw / vh >= max_w / max_h:
            w, h = max_w, max(1, round(max_w * vh / vw))
        else:
            h, w = max_h, max(1, round(max_h * vw / vh))
    else:
        if 16 / 9 >= max_w / max_h:
            w, h = max_w, max(1, round(max_w * 9 / 16))
        else:
            h, w = max_h, max(1, round(max_h * 16 / 9))
    x, y = max(0, (width - w) // 2), max(0, (height - h) // 2)
    return w, h, x, y


def video_rule(monitor, n, match_class=None, video_size=None):
    """Lua snippet for hyprctl eval: float, size, and dead-center the OS video player on the focused monitor."""
    import json
    w, h, x, y = video_box(monitor, video_size)
    pattern = match_class or rf"^{VIDEO_CLASS}$"
    return ("if rook_video_rule then rook_video_rule:set_enabled(false) end "
            f"rook_video_rule_id = {n} "
            f"rook_video_rule = hl.window_rule({{name = \"rook-video-{n}\", match = {{class = {json.dumps(pattern)}}}, "
            f"float = true, monitor = {json.dumps(str(monitor.get('name') or ''))}, "
            f"size = {{{w}, {h}}}, move = {{{x}, {y}}}}})")


def _probe_video_size(path, *, find_tool=None, timeout=0.5):
    """Return (width, height) for a video via ffprobe, respecting 90/270 degree rotation, or None."""
    import json
    import subprocess
    ffprobe = (find_tool or PLATFORM.find_tool)("ffprobe")
    if not ffprobe:
        return None
    try:
        done = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height:stream_tags=rotate:stream_side_data=rotation",
             "-of", "json", str(path)],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
        if done.returncode != 0 or not done.stdout.strip():
            return None
        streams = json.loads(done.stdout).get("streams") or []
        if not streams:
            return None
        stream = streams[0]
        w, h = int(stream.get("width") or 0), int(stream.get("height") or 0)
        if w <= 0 or h <= 0:
            return None
        rot = 0
        raw_rot = (stream.get("tags") or {}).get("rotate")
        if raw_rot is not None:
            rot = int(float(raw_rot))
        else:
            for sd in stream.get("side_data_list") or ():
                if isinstance(sd, dict) and sd.get("rotation") is not None:
                    rot = int(float(sd["rotation"]))
                    break
        if abs(rot) % 180 == 90:
            w, h = h, w
        return w, h
    except (OSError, subprocess.TimeoutExpired, ValueError, TypeError):
        return None


def _desktop_app_dirs():
    """Standard XDG and Flatpak .desktop directories in lookup priority order."""
    data_home = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local/share"))
    raw_dirs = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    dirs = [data_home / "applications"]
    for entry in raw_dirs.split(":"):
        if entry:
            dirs.append(Path(entry) / "applications")
    dirs.append(Path.home() / ".local/share/flatpak/exports/share/applications")
    dirs.append(Path("/var/lib/flatpak/exports/share/applications"))
    seen, out = set(), []
    for d in dirs:
        s = str(d)
        if s not in seen:
            seen.add(s)
            out.append(d)
    return out


def _parse_desktop_entry(desktop_id, app_dirs=None):
    """Read Exec and StartupWMClass from the [Desktop Entry] section of a .desktop file, or None."""
    if not desktop_id or "/" in desktop_id or "\\" in desktop_id:
        return None
    candidates = [desktop_id]
    if "-" in desktop_id:
        candidates.append(desktop_id.replace("-", "/", 1))
    for base in (app_dirs if app_dirs is not None else _desktop_app_dirs()):
        for rel in candidates:
            target = base / rel
            if not target.is_file():
                continue
            try:
                lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            in_entry, exec_line, wm_class = False, None, None
            for raw in lines:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("["):
                    if in_entry:
                        break
                    in_entry = line == "[Desktop Entry]"
                    continue
                if not in_entry or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key, val = key.strip(), val.strip()
                if key == "Exec" and exec_line is None:
                    exec_line = val
                elif key == "StartupWMClass" and wm_class is None:
                    wm_class = val
            if exec_line:
                return {"exec": exec_line, "wm_class": wm_class}
    return None


def _default_linux_desktop_id(path, *, find_tool=None, timeout=0.5):
    """Ask xdg-mime for the default .desktop handler for this video's MIME type."""
    import subprocess
    xdg_mime = (find_tool or PLATFORM.find_tool)("xdg-mime")
    if not xdg_mime:
        return None
    mime = VIDEO_MIME.get(Path(path).suffix.lower(), "video/mp4")
    for candidate in dict.fromkeys((mime, "video/mp4")):
        try:
            done = subprocess.run(
                [xdg_mime, "query", "default", candidate],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
            found = done.stdout.strip().splitlines()[0].strip() if done.returncode == 0 and done.stdout.strip() else ""
            if found.endswith(".desktop"):
                return found
        except (OSError, subprocess.TimeoutExpired):
            return None
    return None


def _expand_desktop_exec(exec_line, path):
    """Expand an XDG Desktop Entry Exec= line for a single local file path."""
    import shlex
    try:
        tokens = shlex.split(exec_line)
    except ValueError:
        return []
    out, inserted = [], False
    for tok in tokens:
        if tok in ("%f", "%F", "%u", "%U"):
            out.append(str(path))
            inserted = True
        elif tok in ("%i", "%c", "%k", "%d", "%D", "%n", "%N", "%v", "%m"):
            continue
        elif "%" in tok:
            replaced = tok
            for code in ("%f", "%F", "%u", "%U"):
                if code in replaced:
                    replaced = replaced.replace(code, str(path))
                    inserted = True
            for code in ("%i", "%c", "%k", "%d", "%D", "%n", "%N", "%v", "%m"):
                replaced = replaced.replace(code, "")
            replaced = replaced.replace("%%", "%")
            if replaced:
                out.append(replaced)
        else:
            out.append(tok)
    if out and not inserted:
        out.append(str(path))
    return out


def _player_kind(cmd):
    """Identify the underlying player ('mpv', 'vlc', or binary basename) even behind env or flatpak run."""
    if not cmd:
        return ""
    i = 0
    while i < len(cmd) and Path(cmd[i]).name == "env":
        i += 1
        while i < len(cmd) and ("=" in cmd[i] or cmd[i].startswith("-")):
            i += 1
    if i >= len(cmd):
        return ""
    head = Path(cmd[i]).name.lower()
    if head == "flatpak":
        for tok in cmd[i + 1:]:
            if not tok.startswith("-") and tok != "run":
                low = tok.lower()
                if low == "io.mpv.mpv" or low.endswith(".mpv"):
                    return "mpv"
                if low == "org.videolan.vlc" or low.endswith(".vlc"):
                    return "vlc"
                return tok
    if head == "mpv":
        return "mpv"
    if head in ("vlc", "cvlc", "qvlc"):
        return "vlc"
    return head


def _exec_exists(program, find_tool):
    p = Path(program)
    if p.is_absolute():
        return p.is_file() and os.access(p, os.X_OK)
    return bool(find_tool(program))


def linux_video_command(path, title=None, *, desktop_id=None, entry=None, app_dirs=None,
                        size=None, hyprland=False, find_tool=None):
    """Build (argv, hyprland_match_class, dedicated_class) for opening a video in the OS default Linux player.
    Adds stay-open flags for mpv (--keep-open=yes) and vlc (--play-and-pause), plus Wayland app-id and autofit
    sizing for mpv so Hyprland floats and centers it cleanly."""
    import re
    tool_lookup = find_tool or PLATFORM.find_tool
    video_path = str(path)
    resolved_id = desktop_id
    resolved_entry = entry
    if resolved_entry is None:
        if resolved_id is None:
            resolved_id = _default_linux_desktop_id(video_path, find_tool=tool_lookup)
        if resolved_id:
            resolved_entry = _parse_desktop_entry(resolved_id, app_dirs=app_dirs)
    cmd = _expand_desktop_exec(resolved_entry["exec"], video_path) if resolved_entry else []
    if cmd and not _exec_exists(cmd[0], tool_lookup):
        cmd = []
    if not cmd:
        xdg_open = tool_lookup("xdg-open")
        if xdg_open:
            return [xdg_open, video_path], None, False
        mpv_bin = tool_lookup("mpv")
        if mpv_bin:
            cmd = [mpv_bin, "--", video_path]
            resolved_entry = {"exec": "mpv", "wm_class": "mpv"}
        else:
            raise OSError("No media player or xdg-open is available on this system.")
    kind = _player_kind(cmd)
    # Insert player flags before "--" (if present) or before the video path, so they override desktop profiles
    # such as mpv's --player-operation-mode=pseudo-gui without ever landing after "--".
    if "--" in cmd:
        insert_at = cmd.index("--")
    elif video_path in cmd:
        insert_at = cmd.index(video_path)
    else:
        insert_at = len(cmd)
    if kind == "mpv":
        existing = " ".join(cmd[:insert_at])
        extra = []
        if "--keep-open" not in existing:
            extra.append("--keep-open=yes")
        if "--force-window" not in existing:
            extra.append("--force-window=immediate")
        if hyprland:
            if "--wayland-app-id" not in existing:
                extra.append(f"--wayland-app-id={VIDEO_CLASS}")
            if "--x11-name" not in existing:
                extra.append(f"--x11-name={VIDEO_CLASS}")
        if size and "--autofit" not in existing and "--geometry" not in existing:
            extra.append(f"--autofit={size[0]}x{size[1]}")
        clean_title = " ".join(str(title or "").split())[:120]
        if clean_title:
            if "--force-media-title" not in existing:
                extra.append(f"--force-media-title={clean_title}")
            if "--title" not in existing:
                extra.append(f"--title={clean_title}")
        cmd = cmd[:insert_at] + extra + cmd[insert_at:]
        return cmd, (rf"^{VIDEO_CLASS}$" if hyprland else None), True
    if kind == "vlc":
        if "--play-and-pause" not in cmd[:insert_at]:
            cmd = cmd[:insert_at] + ["--play-and-pause"] + cmd[insert_at:]
        wm = (resolved_entry or {}).get("wm_class") or "vlc"
        pats = list(dict.fromkeys([wm, "vlc", "Vlc", "org.videolan.VLC"]))
        match = rf"^({'|'.join(re.escape(p) for p in pats)})$"
        return cmd, match, False
    wm = (resolved_entry or {}).get("wm_class") or ""
    stem = Path(resolved_id).stem if resolved_id else ""
    prog = Path(cmd[0]).name if cmd else ""
    pats = list(dict.fromkeys(p for p in (wm, stem, prog) if p and p not in ("env", "flatpak", "xdg-open")))
    match = rf"^({'|'.join(re.escape(p) for p in pats)})$" if pats else None
    return cmd, match, False


def open_video(path, title=None):
    """Open a video file in the OS default media player."""
    return PLATFORM.open_video(path, title=title)


def has_media():
    return PLATFORM.has_media()


def mpris_list(timeout=0.5):
    return PLATFORM.mpris_list(timeout=timeout)


def mpris_properties(bus_name, interface, timeout=0.5):
    return PLATFORM.mpris_properties(bus_name, interface, timeout=timeout)


def mpris_call(bus_name, method, timeout=1.0):
    return PLATFORM.mpris_call(bus_name, method, timeout=timeout)


def hyprland_json(command, timeout=0.5):
    return PLATFORM.hyprland_json(command, timeout=timeout)


def stable_monitor_name(monitor):
    """Stable monitor description without any trailing (connector) suffix, falling back to connector name."""
    if not isinstance(monitor, dict):
        return ""
    name = str(monitor.get("name") or "").strip()
    desc = str(monitor.get("description") or "").strip()
    if desc and name and desc.endswith(f" ({name})"):
        desc = desc[:-len(f" ({name})")].strip()
    return desc or name


def monitor_matches(wanted, name="", description=""):
    """Whether a monitor with connector/id name and description matches wanted (off never matches)."""
    wanted = (wanted or "").strip().casefold()
    if not wanted or wanted == "off":
        return False
    return (str(name or "").strip().casefold() == wanted
            or wanted in str(description or "").strip().casefold())


def companion_screen_monitor(monitors, wanted):
    """The monitor in Hyprland's monitor list that the companion_screen setting names, or None. wanted is the connector
    name, such as DP-2, or text in the monitor's description, in any case, since a port can change on a replug."""
    wanted = (wanted or "").strip().casefold()
    if not wanted or wanted == "off" or not isinstance(monitors, list):
        return None
    mons = [m for m in monitors if isinstance(m, dict)]
    return (next((m for m in mons if str(m.get("name", "")).casefold() == wanted), None)
            or next((m for m in mons if wanted in str(m.get("description", "")).casefold()), None))


def sink_inputs(timeout=0.5):
    return PLATFORM.sink_inputs(timeout=timeout)


_DEFAULT_SINK_INPUTS = sink_inputs


def controllable_sink_inputs(timeout=0.5):
    if sink_inputs is _DEFAULT_SINK_INPUTS and isinstance(PLATFORM, _Mac):
        return PLATFORM.sink_inputs(timeout=timeout, include_fixed=False)
    return sink_inputs(timeout=timeout)


def microphone_busy(timeout=0.4):
    return PLATFORM.microphone_busy(timeout=timeout)


def audio_device(direction="input"):
    """The default input or output device: {"name": str or None, "kind": "real" | "virtual" | "none" | "unknown"}."""
    return PLATFORM.audio_device(direction)


def input_problem(device=None):
    """Why Rook cannot hear the person, as the one sentence Rook says, or None when the input is real or cannot be
    told. device is an audio_device("input") result, looked up when not given. The turn path and relay.py verify share
    these words."""
    device = device or audio_device("input")
    if device["kind"] == "none":
        return f"I can't hear you: this computer has no microphone. Plug one in, or pick it in {PLATFORM.sound_settings}."
    if device["kind"] == "virtual":
        return (f"I can't hear you: the only input here is {device['name']}, which is not a microphone. Plug one in, "
                f"or pick it in {PLATFORM.sound_settings}.")
    return None


def silence_sentence(device=None):
    """What Rook says after a recording of pure digital silence: a dead or virtual input. device as in input_problem."""
    device = device or audio_device("input")
    heard = f"from {device['name']}" if device.get("name") else "from the microphone"
    return (f"I heard only silence {heard}. If that is not your microphone, pick a real one in "
            f"{PLATFORM.sound_settings}, then try again.")


def set_sink_input_volume(index, values, timeout=0.5):
    return PLATFORM.set_sink_input_volume(index, values, timeout=timeout)


def sink_input_watch_command():
    return PLATFORM.sink_input_watch_command()


def desktop_theme():
    return PLATFORM.desktop_theme()


TALK_CUE_RATE = 48000


@cache
def talk_cue(kind, name):
    """A talk key cue as mono 16-bit PCM at TALK_CUE_RATE, from assets/sounds/<kind>/<name>.wav: kind is start or end,
    and name is one of settings.TALK_SOUNDS."""
    import wave
    with wave.open(str(Path(__file__).resolve().parent.parent / f"assets/sounds/{kind}/{name}.wav")) as cue:
        return cue.readframes(cue.getnframes())


def supports_speech_pause():
    return bool(getattr(PLATFORM, "supports_speech_pause", False))


def play_pcm(sample_rate, volume, generate, text, stop, voiced, on_start, on_length, played, levels=None, muted=None,
             pause_ctrl=None):
    kwargs = {"levels": levels, "muted": muted}
    if pause_ctrl is not None:
        kwargs["pause_ctrl"] = pause_ctrl
    return PLATFORM.play_pcm(sample_rate, volume, generate, text, stop, voiced, on_start, on_length, played,
                             **kwargs)


def resume_parked(parked, stop, pause_ctrl):
    return PLATFORM.resume_parked(parked, stop, pause_ctrl)


def close_parked(parked):
    """Release any live sink or level meter held by a parked playback record on stop or shutdown."""
    if not parked:
        return
    if sink := parked.get("sink"):
        try:
            sink.abort()
        finally:
            sink.close()
    if levels := parked.get("levels"):
        levels.close()


def copy_clipboard(text):
    return PLATFORM.copy_clipboard(text)


def read_clipboard() -> str | None:
    return PLATFORM.read_clipboard()


def service_state(unit):
    return PLATFORM.service_state(unit)


def service_restart(try_only=False):
    return PLATFORM.service_restart(try_only=try_only)


def remote_size_command(path):
    """Portable command to print a file's byte size (following symlinks) on Linux or macOS."""
    return ["sh", "-c", 'stat -L -c %s -- "$1" 2>/dev/null || stat -L -f %z -- "$1"', "sh", path]


def mac_app():
    """Find the signed helper or Python shim in the launch agent's program path."""
    import plistlib
    label = os.environ.get("ROOK_LAUNCHD_LABEL") or "com.rook.companion"
    try:
        with open(Path.home() / "Library/LaunchAgents" / f"{label}.plist", "rb") as plist:
            program = plistlib.load(plist)["ProgramArguments"][0]
        if isinstance(program, str) and program.endswith(("/Contents/MacOS/RookHelper", "/Contents/MacOS/Rook")):
            return Path(program).parents[2]
    except (OSError, ValueError, KeyError, IndexError, TypeError, plistlib.InvalidFileException):
        pass
    return Path.home() / "Applications/Rook.app"


def exit_process(code):
    PLATFORM.exit_process(code)


# ---- Linux PipeWire / BlueZ5 headset helpers (Phase 1 Headset Talk) ----

_CALL_PROFILE_PREF = ("headset-head-unit", "headset-head-unit-msbc", "headset-head-unit-cvsd")


def parse_hex_id(value):
    """Parse a PipeWire/evdev vendor or product id ('0x2030', 'bluetooth:004c', 0x004c) into an int, or None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if not isinstance(value, str):
        return None
    text = value.strip()
    if ":" in text:
        text = text.rsplit(":", 1)[-1].strip()
    if not text:
        return None
    try:
        parsed = int(text, 16)
    except ValueError:
        return None
    return parsed if parsed > 0 else None


def normalize_mac(value):
    """Normalize a Bluetooth MAC string into uppercase colon-separated AA:BB:CC:DD:EE:FF, or '' if invalid."""
    import re
    if not isinstance(value, str):
        return ""
    hex_only = re.sub(r"[^0-9a-fA-F]", "", value)
    if len(hex_only) != 12:
        return ""
    return ":".join(hex_only[i:i + 2].upper() for i in range(0, 12, 2))


def strip_avrcp_name(name):
    """Strip trailing AVRCP tags from a Bluetooth evdev device name ('AirPods (AVRCP)' -> 'AirPods')."""
    import re
    if not isinstance(name, str):
        return ""
    cleaned = re.sub(r"\s*\(?\s*AVRCP\s*\)?\s*$", "", name.strip(), flags=re.I)
    return " ".join(cleaned.split())


def is_call_profile(name):
    """Return True when a BlueZ5 profile name is a bidirectional call/headset profile (HFP/HSP)."""
    low = (name or "").strip().casefold()
    return low.startswith(("headset-head-unit", "handsfree", "hfp", "hsp"))


def select_call_profile(profiles):
    """Choose the best available call profile: LC3/headset-head-unit > mSBC > CVSD > any other call profile."""
    avail = [p for p in (profiles or ()) if isinstance(p, dict) and p.get("available") != "no" and p.get("name")]
    by_name = {p["name"]: p for p in avail}
    for wanted in _CALL_PROFILE_PREF:
        if wanted in by_name:
            return by_name[wanted]
    for prof in avail:
        if is_call_profile(prof["name"]):
            return prof
    return None


def parse_pw_bluez_cards(objects):
    """Parse pw-dump JSON objects into BlueZ5 card dicts with profiles and linked Audio/Source and Audio/Sink nodes."""
    if not isinstance(objects, list):
        return []
    cards = {}
    cards_by_mac = {}
    nodes = []
    for obj in objects:
        if not isinstance(obj, dict):
            continue
        otype = obj.get("type")
        info = obj.get("info") if isinstance(obj.get("info"), dict) else {}
        props = info.get("props") if isinstance(info.get("props"), dict) else {}
        if otype == "PipeWire:Interface:Device" and (
                props.get("device.api") == "bluez5" or props.get("api.bluez5.address")):
            dev_id = obj.get("id")
            if not isinstance(dev_id, int):
                continue
            params = info.get("params") if isinstance(info.get("params"), dict) else {}
            active_list = params.get("Profile") if isinstance(params.get("Profile"), list) else []
            active_raw = next((p for p in active_list if isinstance(p, dict) and p.get("name")), None)
            active_profile = ({"index": int(active_raw["index"]), "name": str(active_raw["name"])}
                              if active_raw and isinstance(active_raw.get("index"), int) else None)
            enum_list = params.get("EnumProfile") if isinstance(params.get("EnumProfile"), list) else []
            profiles = []
            for p in enum_list:
                if isinstance(p, dict) and isinstance(p.get("index"), int) and p.get("name"):
                    profiles.append({
                        "index": int(p["index"]),
                        "name": str(p["name"]),
                        "description": str(p.get("description") or p["name"]),
                        "available": str(p.get("available") or "unknown"),
                    })
            mac = normalize_mac(str(props.get("api.bluez5.address") or ""))
            card = {
                "device_id": dev_id,
                "serial": props.get("object.serial") if isinstance(props.get("object.serial"), int) else None,
                "name": str(props.get("device.name") or ""),
                "description": str(props.get("device.description") or props.get("device.nick")
                                   or props.get("device.name") or ""),
                "mac": mac,
                "vendor": parse_hex_id(props.get("device.vendor.id")),
                "product": parse_hex_id(props.get("device.product.id")),
                "active_profile": active_profile,
                "profiles": profiles,
                "sources": [],
                "sinks": [],
            }
            cards[dev_id] = card
            if mac:
                cards_by_mac[mac] = card
        elif otype == "PipeWire:Interface:Node":
            mclass = str(props.get("media.class") or "")
            if mclass in ("Audio/Source", "Audio/Sink"):
                nodes.append((obj, info, props, mclass))
    for obj, info, props, mclass in nodes:
        dev_id = props.get("device.id")
        mac = normalize_mac(str(props.get("api.bluez5.address") or ""))
        card = cards.get(dev_id) if isinstance(dev_id, int) else None
        if card is None and mac:
            card = cards_by_mac.get(mac)
        if card is None:
            continue
        entry = {
            "id": obj.get("id"),
            "serial": props.get("object.serial") if isinstance(props.get("object.serial"), int) else None,
            "name": str(props.get("node.name") or ""),
            "profile": str(props.get("api.bluez5.profile") or ""),
            "state": str(info.get("state") or ""),
        }
        if not entry["name"] and entry["serial"] is None:
            continue
        if mclass == "Audio/Source":
            card["sources"].append(entry)
        else:
            card["sinks"].append(entry)
    return list(cards.values())


def match_headset_card(evdev_info, cards, preferred_name=""):
    """Strictly match a Bluetooth AVRCP evdev device to one PipeWire BlueZ5 card. Never guess from default sink."""
    if not cards:
        return None, "no_bluez_cards"
    pref = (preferred_name or "").strip()
    if pref and pref.casefold() != "auto":
        pref_cf = pref.casefold()
        exact = [c for c in cards if c.get("description", "").casefold() == pref_cf
                 or c.get("name", "").casefold() == pref_cf]
        if len(exact) == 1:
            return exact[0], "preferred_exact"
        if len(exact) > 1:
            return None, "ambiguous_preferred"
        sub = [c for c in cards if pref_cf in c.get("description", "").casefold()
               or pref_cf in c.get("name", "").casefold()]
        if len(sub) == 1:
            return sub[0], "preferred_substring"
        return None, "ambiguous_preferred" if len(sub) > 1 else "preferred_not_found"

    ev = evdev_info or {}
    mac = normalize_mac(str(ev.get("uniq") or ev.get("mac") or ""))
    if mac:
        by_mac = [c for c in cards if c.get("mac") == mac]
        if len(by_mac) == 1:
            return by_mac[0], "mac"
        if len(by_mac) > 1:
            return None, "ambiguous_mac"
        return None, "mac_not_found"

    vendor = parse_hex_id(ev.get("vendor"))
    product = parse_hex_id(ev.get("product"))
    stripped = strip_avrcp_name(str(ev.get("name") or "")).casefold()
    if vendor and product and stripped:
        exact_vp = [c for c in cards
                    if c.get("vendor") == vendor and c.get("product") == product
                    and strip_avrcp_name(c.get("description", "")).casefold() == stripped]
        if len(exact_vp) == 1:
            return exact_vp[0], "vendor_product_name"
        if len(exact_vp) > 1:
            return None, "ambiguous_vendor_product_name"
    if stripped:
        by_name = [c for c in cards if strip_avrcp_name(c.get("description", "")).casefold() == stripped
                   and (not vendor or not c.get("vendor") or c.get("vendor") == vendor)
                   and (not product or not c.get("product") or c.get("product") == product)]
        if len(by_name) == 1:
            return by_name[0], "name"
        if len(by_name) > 1:
            return None, "ambiguous_name"
    return None, "no_card_match"


def pw_dump(timeout=1.5):
    """Run pw-dump and return parsed JSON list, or None on failure or timeout."""
    if not IS_LINUX:
        return None
    import json
    import subprocess
    try:
        done = subprocess.run(["pw-dump"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
        if done.returncode != 0 or not done.stdout.strip():
            return None
        parsed = json.loads(done.stdout)
        return parsed if isinstance(parsed, list) else None
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None


def bluez_cards(timeout=1.5):
    """Return list of PipeWire BlueZ5 cards, or None if pw-dump failed or timed out."""
    raw = pw_dump(timeout=timeout)
    return parse_pw_bluez_cards(raw) if raw is not None else None


def parse_proc_bus_input_devices(text, matcher, key_names, button_codes, *, word_bits=None):
    """Stdlib fallback parser for /proc/bus/input/devices when python-evdev is not installed."""
    import ctypes
    import re
    bits_per_word = int(word_bits) if word_bits else ctypes.sizeof(ctypes.c_ulong) * 8
    found = []
    for block in (text or "").split("\n\n"):
        bus = vendor = product = None
        name = uniq = event_dev = ""
        key_codes = set()
        for raw_line in block.splitlines():
            line = raw_line.strip()
            if line.startswith("I:"):
                m_bus = re.search(r"Bus=([0-9a-fA-F]+)", line)
                m_ven = re.search(r"Vendor=([0-9a-fA-F]+)", line)
                m_pro = re.search(r"Product=([0-9a-fA-F]+)", line)
                if m_bus:
                    bus = int(m_bus.group(1), 16)
                if m_ven:
                    vendor = int(m_ven.group(1), 16)
                if m_pro:
                    product = int(m_pro.group(1), 16)
            elif line.startswith("N:"):
                m_name = re.search(r'Name="(.*)"', line)
                if m_name:
                    name = m_name.group(1)
            elif line.startswith("U:"):
                m_uniq = re.search(r"Uniq=(.*)", line)
                if m_uniq:
                    uniq = m_uniq.group(1).strip()
            elif line.startswith("H:"):
                m_ev = re.search(r"\b(event\d+)\b", line)
                if m_ev:
                    event_dev = f"/dev/input/{m_ev.group(1)}"
            elif line.startswith("B: KEY="):
                words = line.split("=", 1)[1].strip().split()
                for word_idx, hex_word in enumerate(reversed(words)):
                    try:
                        val = int(hex_word, 16)
                    except ValueError:
                        continue
                    base = word_idx * bits_per_word
                    while val:
                        lsb = val & -val
                        key_codes.add(base + lsb.bit_length() - 1)
                        val ^= lsb
        if bus is None or not event_dev:
            continue
        if not matcher(bus, key_codes):
            continue
        found.append({
            "path": event_dev,
            "name": name,
            "bus": bus,
            "vendor": vendor or 0,
            "product": product or 0,
            "uniq": uniq,
            "keys": [key_names[c] for c in button_codes if c in key_codes],
        })
    return found


def headset_evdev_devices(matcher, key_names, button_codes):
    """Return Bluetooth AVRCP headset evdev candidate dicts on Linux, with /proc/bus/input/devices fallback."""
    if not IS_LINUX:
        return []
    try:
        from evdev import InputDevice, ecodes, list_devices
    except ImportError:
        try:
            proc_text = Path("/proc/bus/input/devices").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        return parse_proc_bus_input_devices(proc_text, matcher, key_names, button_codes)
    found = []
    for path in list_devices():
        dev = None
        try:
            dev = InputDevice(path)
            keys = dev.capabilities().get(ecodes.EV_KEY, [])
            if not matcher(dev.info.bustype, keys):
                continue
            found.append({
                "path": path,
                "name": dev.name or "",
                "bus": int(dev.info.bustype),
                "vendor": int(dev.info.vendor),
                "product": int(dev.info.product),
                "uniq": dev.uniq or "",
                "keys": [key_names[c] for c in button_codes if c in keys],
            })
        except OSError:
            continue
        finally:
            if dev is not None:
                try:
                    dev.close()
                except OSError:
                    pass
    return found


def set_card_profile(device_id, profile_index, timeout=1.5):
    """Switch a PipeWire BlueZ5 card profile ephemerally (save: false) via pw-cli set-param."""
    if not IS_LINUX:
        return False, "Headset profile switching is supported on Linux PipeWire only."
    import subprocess
    param = f"{{ index: {int(profile_index)}, save: false }}"
    try:
        done = subprocess.run(
            ["pw-cli", "set-param", str(int(device_id)), "Profile", param],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, f"pw-cli set-param failed: {error}"
    if done.returncode != 0:
        msg = (done.stderr or done.stdout or "").strip()
        return False, msg or f"pw-cli exited with code {done.returncode}."
    return True, None


def default_audio_name(direction="input", timeout=0.8):
    """Read-only snapshot of the current PipeWire/Pulse default source or sink name for diagnostic logs."""
    if not IS_LINUX:
        return None
    import subprocess
    kind = "source" if direction == "input" else "sink"
    try:
        done = subprocess.run(
            ["pactl", f"get-default-{kind}"],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
        )
        return done.stdout.strip() or None if done.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def sink_muted(sink_name, timeout=0.8):
    """Read-only snapshot of a sink's mute state for diagnostic logs. Never writes mute state."""
    if not IS_LINUX or not sink_name:
        return None
    import subprocess
    try:
        done = subprocess.run(
            ["pactl", "get-sink-mute", str(sink_name)],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
        )
        if done.returncode != 0:
            return None
        low = done.stdout.strip().casefold()
        if "yes" in low:
            return True
        if "no" in low:
            return False
        return None
    except (OSError, subprocess.TimeoutExpired):
        return None


def headset_stereo_ready(card_id=None, mac="", saved_profile="", timeout=1.0):
    """Return (ready, card) where ready is True when the card reports saved_profile and has an Audio/Sink node."""
    cards = bluez_cards(timeout=timeout)
    if cards is None:
        return False, None
    norm = normalize_mac(mac)
    card = None
    if norm:
        card = next((c for c in cards if c.get("mac") == norm), None)
    if card is None and card_id is not None:
        card = next((c for c in cards if c.get("device_id") == card_id), None)
    if card is None:
        return False, None
    active = (card.get("active_profile") or {}).get("name") or ""
    ready = bool(active and active == saved_profile and card.get("sinks"))
    return ready, card


def play_targeted_cue(kind, cue_name, target, volume=0.5, timeout=2.5, *, lead_silence_ms=120, trail_silence_ms=120):
    """Play one start or end cue directly on a targeted PipeWire sink with dont-reconnect and dont-fallback.

    Prepends and appends brief silence so Bluetooth HFP SCO speakers open cleanly without clipping the first or last note.
    """
    if not IS_LINUX:
        return "Targeted PipeWire cues are supported on Linux only."
    if not target:
        return "No target headset sink for cue."
    import subprocess
    try:
        pcm = talk_cue(kind, cue_name)
    except Exception as exc:
        return f"Could not load cue {kind}/{cue_name}: {exc}"
    lead = b"\x00\x00" * int(TALK_CUE_RATE * max(0, int(lead_silence_ms)) / 1000)
    trail = b"\x00\x00" * int(TALK_CUE_RATE * max(0, int(trail_silence_ms)) / 1000)
    payload = lead + pcm + trail
    cmd = [
        "pw-play", "--raw", "--rate", str(TALK_CUE_RATE),
        "--channels", "1", "--format", "s16", "--latency", "40ms",
        "--target", str(target), "--volume", str(max(0.0, min(1.5, float(volume)))),
        "-P", "{ node.dont-reconnect = true node.dont-fallback = true }", "-",
    ]
    proc = None
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        _, stderr = proc.communicate(input=payload, timeout=timeout)
        if proc.returncode != 0:
            err = (stderr or b"").decode("utf-8", errors="replace").strip()
            return err or f"pw-play exited with code {proc.returncode}"
        return None
    except subprocess.TimeoutExpired:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                proc.kill()
        return f"pw-play cue timed out after {timeout:.1f}s"
    except OSError as exc:
        return f"pw-play failed: {exc}"


class PipeWireInput:
    """sounddevice.InputStream-compatible wrapper around pw-record locked to one PipeWire source node.

    Never falls back to or reconnects onto the OS default microphone. Buffers partial stdout reads to
    exact float32 sample-frame alignment before calling AirType's _audio_cb(indata, frames, time_info, status).
    """

    def __init__(self, target, callback, *, samplerate=16000, channels=1, block_frames=320,
                 on_first_audio=None, on_error=None, popen=None):
        if not target:
            raise ValueError("PipeWireInput requires an explicit target source serial or node name.")
        self.target = str(target)
        self.callback = callback
        self.samplerate = int(samplerate)
        self.channels = int(channels)
        self.block_frames = max(1, int(block_frames))
        self.on_first_audio = on_first_audio
        self.on_error = on_error
        self._popen = popen
        self._proc = None
        self._reader = None
        self._stderr_reader = None
        self._stderr_lines = []
        self._stop_event = threading.Event()
        self._accepting = threading.Event()
        self._accepting.set()
        self.first_audio_event = threading.Event()
        self.frames_seen = 0
        self.eof_error = None
        self._closed = False
        self._lock = threading.Lock()

    def command(self):
        return [
            "pw-record", "--raw", "--target", self.target,
            "--rate", str(self.samplerate), "--channels", str(self.channels),
            "--format", "f32",
            "-P", "{ node.dont-reconnect = true node.dont-fallback = true }",
            "-",
        ]

    def stop_accepting(self):
        """Immediately stop forwarding audio frames to callback while keeping shutdown clean."""
        self._accepting.clear()

    def start(self):
        import subprocess
        with self._lock:
            if self._proc is not None or self._closed:
                return
            self._stop_event.clear()
            self._accepting.set()
            spawn = self._popen or subprocess.Popen
            self._proc = spawn(
                self.command(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self._stderr_reader = threading.Thread(target=self._drain_stderr, name="pw-record-stderr", daemon=True)
            self._reader = threading.Thread(target=self._read_loop, name="pw-record-stdout", daemon=True)
            self._stderr_reader.start()
            self._reader.start()

    def _drain_stderr(self):
        proc = self._proc
        err = getattr(proc, "stderr", None)
        if err is None:
            return
        try:
            for raw in iter(err.readline, b""):
                line = raw.decode("utf-8", errors="replace").strip()
                if line and len(self._stderr_lines) < 32:
                    self._stderr_lines.append(line[:240])
        except (OSError, ValueError):
            pass

    def _emit_frames(self, raw_bytes):
        if not raw_bytes or not self._accepting.is_set():
            return
        frame_bytes = 4 * self.channels
        n_frames = len(raw_bytes) // frame_bytes
        if n_frames <= 0:
            return
        try:
            import numpy as np
            arr = np.frombuffer(raw_bytes, dtype="<f4").reshape(n_frames, self.channels).copy()
        except ImportError:
            import struct
            vals = struct.unpack(f"<{n_frames * self.channels}f", raw_bytes)
            arr = [[vals[i * self.channels + c] for c in range(self.channels)] for i in range(n_frames)]
        first = not self.first_audio_event.is_set()
        self.frames_seen += n_frames
        if first:
            self.first_audio_event.set()
            if self.on_first_audio is not None:
                try:
                    self.on_first_audio()
                except Exception:
                    pass
        if self.callback is not None and self._accepting.is_set():
            try:
                self.callback(arr, n_frames, None, None)
            except Exception:
                pass

    def _read_loop(self):
        proc = self._proc
        out = getattr(proc, "stdout", None)
        if out is None:
            return
        frame_bytes = 4 * self.channels
        chunk_bytes = self.block_frames * frame_bytes
        buf = bytearray()
        try:
            while not self._stop_event.is_set():
                chunk = out.read(chunk_bytes)
                if not chunk:
                    break
                buf.extend(chunk)
                aligned = (len(buf) // frame_bytes) * frame_bytes
                if aligned > 0:
                    self._emit_frames(bytes(buf[:aligned]))
                    del buf[:aligned]
        except (OSError, ValueError) as exc:
            if not self._stop_event.is_set():
                self.eof_error = f"pw-record read error: {exc}"
        finally:
            if not self._stop_event.is_set():
                rc = proc.poll() if proc is not None else None
                if rc is None and proc is not None:
                    try:
                        rc = proc.wait(timeout=0.25)
                    except Exception:
                        rc = proc.poll()
                if buf:
                    self.eof_error = self.eof_error or f"truncated audio frame ({len(buf)} trailing bytes)"
                elif rc not in (None, 0):
                    tail = "; ".join(self._stderr_lines[-3:])
                    self.eof_error = self.eof_error or f"pw-record exited with code {rc}" + (f" ({tail})" if tail else "")
                elif self.frames_seen == 0:
                    tail = "; ".join(self._stderr_lines[-3:])
                    self.eof_error = self.eof_error or ("pw-record ended before delivering audio"
                                                        + (f" ({tail})" if tail else ""))
                if self.eof_error and self.on_error is not None:
                    try:
                        self.on_error(self.eof_error)
                    except Exception:
                        pass

    def _shutdown(self, *, force=False):
        with self._lock:
            self._accepting.clear()
            self._stop_event.set()
            proc = self._proc
            reader = self._reader
            err_reader = self._stderr_reader
        if proc is not None and proc.poll() is None:
            try:
                (proc.kill if force else proc.terminate)()
            except OSError:
                pass
            try:
                proc.wait(timeout=0.5 if force else 1.2)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=0.5)
                except Exception:
                    pass
        if reader is not None and reader is not threading.current_thread():
            reader.join(timeout=1.5)
        if err_reader is not None and err_reader is not threading.current_thread():
            err_reader.join(timeout=0.5)

    def stop(self):
        self._shutdown(force=False)

    def abort(self):
        self._shutdown(force=True)

    def close(self):
        self._shutdown(force=False)
        with self._lock:
            if self._closed:
                return
            self._closed = True
            proc = self._proc
            self._proc = None
        if proc is not None:
            for stream in (getattr(proc, "stdout", None), getattr(proc, "stderr", None)):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass


class MacTalkRouter:
    """Translate RookHelper talk_key events (down, up, chord_cancel) into hold-to-talk, tap-to-toggle, and cancel."""

    def __init__(self, tap_seconds=0.35, on_start=None, on_stop=None, on_cancel=None, on_listen_end=None,
                 is_talking=None, clock=None):
        import time
        self.tap_seconds = tap_seconds
        self.on_start = on_start
        self.on_stop = on_stop
        self.on_cancel = on_cancel
        self.on_listen_end = on_listen_end
        self.is_talking = is_talking or (lambda: False)
        self.clock = clock or time.monotonic
        self.mode = None  # "held" or "toggle"
        self.down_at = 0.0
        self.key = None

    def handle(self, event):
        if not isinstance(event, dict) or event.get("type") != "talk_key":
            return None
        action = event.get("action")
        key = event.get("key") or "RightOption"
        now = event["ts"] if isinstance(event.get("ts"), (int, float)) else self.clock()
        if action == "down":
            if self.on_listen_end and self.on_listen_end():
                return "listen_ended"
            if not self.is_talking():
                if self.on_start and self.on_start(key):
                    self.mode, self.down_at, self.key = "held", now, key
                    return "started"
                return "ignored"
            if self.mode == "toggle":
                self.mode = self.key = None
                if self.on_stop:
                    self.on_stop()
                return "stopped"
            return "ignored"
        if action == "chord_cancel":
            if self.mode == "held" and self.key == key:
                self.mode = self.key = None
                if self.on_cancel:
                    self.on_cancel()
                return "cancelled"
            return "ignored"
        if action == "up":
            if self.mode == "held" and self.key == key:
                held = event["held"] if isinstance(event.get("held"), (int, float)) else (now - self.down_at)
                if held >= self.tap_seconds:
                    self.mode = self.key = None
                    if self.on_stop:
                        self.on_stop()
                    return "stopped"
                self.mode = "toggle"
                return "toggled"
            return "ignored"
        return None


def _check_portability():
    import asyncio
    import json
    import socket
    import tempfile
    import time
    from unittest.mock import Mock, patch
    import relay

    with patch.dict(globals(), IS_MAC=True), patch.dict(os.environ, {"ROOK_MAC_HOST": "python"}):
        os.environ.pop("ROOK_MAC_HELPER", None)
        os.environ.pop("ROOK_HELPER", None)
        os.environ.pop("ROOK_MAC_TIER", None)
        os.environ.pop("ROOK_PYTHON", None)
        with patch.object(Path, "read_text", return_value="{}"):
            assert mac_install() == ("python", "python3.12")
        with patch.object(Path, "read_text", return_value='{"mac_tier":2}'):
            assert mac_install() == ("python", "Rook")
        if not IS_WINDOWS:
            import plistlib
            import subprocess
            launch = MAC_HOST.parents[1] / "launchd/install.sh"
            plist = plistlib.loads(subprocess.check_output(["sh", str(launch), "--print"]))
            assert plist["EnvironmentVariables"]["ROOK_MAC_TIER"] == "1"
            assert plist["ProgramArguments"][0].endswith("/.venv/bin/python")
            plist2 = plistlib.loads(subprocess.check_output(["sh", str(launch), "--print", "--tier", "2"]))
            assert plist2["EnvironmentVariables"]["ROOK_MAC_TIER"] == "2"
            assert plist2["ProgramArguments"][0].endswith("/Rook.app/Contents/MacOS/Rook")
        mac = _Mac()
        assert uses_helper() and mac._helper_command("--smoke") == [sys.executable, str(MAC_HOST), "--smoke"]
        import json as _json
        with tempfile.TemporaryDirectory(prefix="rook-tier2-desk-") as td:
            base = Path(td)
            venv_py = base / "venv/bin/python"
            site_pkg = base / "venv/lib/python3.12/site-packages"
            app = base / "Rook.app"
            shim = app / "Contents/MacOS/Rook"
            res = app / "Contents/Resources"
            for d in (venv_py.parent, site_pkg, shim.parent, res):
                d.mkdir(parents=True)
            venv_py.write_text("#!/bin/sh\n")
            venv_py.chmod(0o755)
            shim.write_text("#!/bin/sh\n")
            shim.chmod(0o755)
            (res / "rook-venv.json").write_text(_json.dumps({"python_home": str(base / "pyhome"),
                                                             "site_packages": str(site_pkg)}))
            assert mac_tier2_env(app) == {"PYTHONHOME": str(base / "pyhome"), "ROOK_SITE_PACKAGES": str(site_pkg)}
            with patch.object(sys, "executable", str(shim)):
                assert mac.python_exe() == str(venv_py) and mac.python3_exe() == str(venv_py)
                env = mac._helper_env()
                assert env["PYTHONHOME"] == str(base / "pyhome") and env["ROOK_SITE_PACKAGES"] == str(site_pkg)
        del os.environ["ROOK_MAC_HOST"]
        with patch.object(Path, "is_file", lambda path: path == MAC_HOST):
            assert mac_host_mode() == "python"
        with patch.object(Path, "is_file", return_value=True):
            assert mac_host_mode() == "python"
        os.environ["ROOK_MAC_HOST"] = "helper"
        assert mac_host_mode() == "helper" and mac.helper_command() == [str(mac_app() / "Contents/MacOS/RookHelper")]
        os.environ["ROOK_MAC_HOST"] = "python"
        os.environ["ROOK_MAC_HELPER"] = "/test/helper"
        assert mac_host_mode() == "helper" and mac.helper_command("--smoke") == ["/test/helper", "--smoke"]
        os.environ["ROOK_HELPER"] = "/test/override"
        assert mac.helper_command() == ["/test/override"]

    assert stable_monitor_name({"name": "DP-1", "description": "Graphica Computer 12.3FHD (DP-1)"}) == "Graphica Computer 12.3FHD"
    assert stable_monitor_name({"name": "DP-1", "description": "Graphica Computer 12.3FHD"}) == "Graphica Computer 12.3FHD"
    assert stable_monitor_name({"name": "DP-1", "description": ""}) == "DP-1"
    assert monitor_matches("Graphica Computer 12.3FHD", "DP-3", "Graphica Computer 12.3FHD (DP-3)")
    assert not monitor_matches("off", "DP-1", "off")
    assert not monitor_matches("Graphica Computer 12.3FHD", "DP-2", "Samsung Odyssey G91SD")
    windows = _Windows()
    base = {"XDG_CONFIG_HOME": "caller", "OTHER": "kept"}
    for mac in (False, True):
        with patch.dict(globals(), IS_MAC=mac):
            env = airtype_env(base)
            assert env is not base and base == {"XDG_CONFIG_HOME": "caller", "OTHER": "kept"}
            assert env == ({**base, "XDG_CONFIG_HOME": str(config_dir()), "XDG_CACHE_HOME": str(cache_dir())}
                           if mac else base)
    with patch.dict(globals(), IS_MAC=True), patch.dict(os.environ, XDG_CONFIG_HOME=""):
        os.environ.pop("XDG_CACHE_HOME", None)
        module = Mock()
        with patch.dict(sys.modules, {"airtype": module, "airtype.config": module.config}):
            assert import_airtype() is module
            assert module.config.model_base_dir() == cache_dir() / "airtype" / "models"
        assert os.environ["XDG_CONFIG_HOME"] == "" and "XDG_CACHE_HOME" not in os.environ

    sample = "private test text\n"
    for platform, writer, reader in ((_Linux(), "wl-copy", "wl-paste"), (_Linux(), "xclip", "xclip"),
                                     (_Linux(), "xsel", "xsel"), (_Mac(), "/usr/bin/pbcopy", "/usr/bin/pbpaste"),
                                     (windows, "powershell.exe", "powershell.exe")):
        with patch.dict(globals(), PLATFORM=platform), patch.dict(os.environ, WAYLAND_DISPLAY="test"), \
                patch.object(platform, "find_tool", side_effect=lambda name: name == writer), patch("subprocess.run") as run:
            run.return_value = Mock(returncode=0, stdout=sample.encode())
            assert copy_clipboard(sample) is None and read_clipboard() == sample
            first, last = run.call_args_list[0], run.call_args_list[-1]
            assert first.args[0][0] == writer and first.kwargs["input"] == sample.encode()
            assert last.args[0][0] == reader and all(sample.strip() not in " ".join(call.args[0]) for call in run.call_args_list)
            run.return_value = Mock(returncode=0, stdout=b"")
            assert copy_clipboard("") is None
            clear_call = next(call for call in reversed(run.call_args_list) if call.args[0][0] == writer)
            assert clear_call.kwargs["input"] == b""
            if platform is windows:
                assert "Set-Clipboard -Value $null" in " ".join(clear_call.args[0])
            run.return_value = Mock(returncode=1, stderr=sample.encode())
            assert sample not in copy_clipboard(sample) and read_clipboard() is None

    with patch.dict(os.environ):
        for key in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"):
            os.environ.pop(key, None)
        assert windows.runtime_dir() == Path.home() / ".cache/rook/run"
        assert windows.config_dir() == Path.home() / ".config"
        assert windows.data_dir() == Path.home() / ".local/share"
        assert windows.state_dir() == Path.home() / ".local/state"
        assert windows.process_cwd(1, "fallback") == "fallback"
        assert windows.python_exe() == windows.python3_exe() == sys.executable
    for win, rel in ((True, "Scripts/python.exe"), (False, "bin/python")):
        with patch.dict(globals(), IS_WINDOWS=win):
            assert venv_python("voice") == Path("voice") / rel
    assert pid_alive(os.getpid()) and not pid_alive(0)
    at = time.mktime((2025, 4, 3, 14, 5, 6, 0, 0, -1))
    assert local_date("{day} %m", at) == "3 04"
    assert relay.time_of_day(at, seconds=True).startswith("2:05:06")

    with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, ROOK_DISABLE_MEDIA="0"):
        helper = Path(folder) / "rook-helper.py"
        helper.write_text("""import json, os, sys
args = sys.argv[1:]
if args == ["audio", "sessions"]:
    print('[{"index":9,"app":"Spotify","volumes":[65536]}]')
elif args == ["audio", "capture-sessions"]:
    if os.environ.get("FAIL_CAPTURE"):
        sys.exit(1)
    print(json.dumps([{"index": i, "properties": {"application.name": app, "application.process.id": "9999999"}}
                      for i, app in enumerate(["Discord", "OBS", "Discord"])]))
elif args == ["media", "list"]:
    print('[{"bus":"org.mpris.MediaPlayer2.VLC","app":"VLC","status":"Playing","title":"Film"}]')
elif args == ["--capture-focused", "--max-width", "800"]:
    print('{"app":"Editor","title":"Note","jpeg":"YWJj"}')
elif args not in (["audio", "set-volume", "9", "32768"], ["media", "pause", "org.mpris.MediaPlayer2.VLC"],
                  ["media", "play", "org.mpris.MediaPlayer2.VLC"]):
    sys.exit(2)
""")
        os.environ["ROOK_HELPER"] = str(helper)
        assert windows.sink_input_watch_command() == [str(helper), "audio", "watch"]
        with patch.object(windows, "_helper_command", lambda *args: [sys.executable, helper_exe(), *args]):
            assert windows.sink_inputs()[0]["volumes"] == [65536]
            assert windows.set_sink_input_volume(9, [32768]) == (True, None)
            assert [row["stream"] for row in windows.microphone_busy()] == [0, 2]
            with patch.dict(os.environ, FAIL_CAPTURE="1"):
                assert windows.microphone_busy() is None
            assert windows.microphone_busy(timeout=0.001) is None
            bus = windows.mpris_list()[0]["bus"]
            assert windows.mpris_properties(bus)["Metadata"]["xesam:title"] == "Film"
            assert all(windows.mpris_call(bus, method)[0] for method in ("Pause", "Play"))
            assert asyncio.run(windows.capture_focused(800, 2)) == ("Editor: Note", b"abc")

    sd = Mock()
    sd.query_hostapis.return_value = [{"name": "Windows WASAPI", "default_output_device": 4}]
    stream, levels = sd.RawOutputStream.return_value, Mock()
    stream.latency = 0.027
    pcm = b"\x00\x10" * 1200

    def voiced(span, audio):
        span[0] += len(audio) // 2
        span[2] = span[0]

    with patch.dict(sys.modules, sounddevice=sd):
        stop, played, started, lengths = threading.Event(), [0, 0, 0], [], []
        args = (24000, 0.5, lambda *_: [pcm], "Hi", stop, voiced, lambda: started.append(1), lengths.append, played)
        assert windows.play_pcm(*args, levels=levels) is None
        sd.WasapiSettings.assert_called_once_with(auto_convert=True)
        sd.RawOutputStream.assert_called_once_with(device=4, samplerate=24000, channels=1, dtype="int16",
                                                   extra_settings=sd.WasapiSettings.return_value)
        assert levels.latency == stream.latency and started == [1] and lengths == [0.05] and played[0] == 1200
        stream.write.assert_called_once_with(b"\x00\x08" * 1200)
        stream.stop.assert_called_once()
        for muted in (None, threading.Event()):
            stream.reset_mock()
            stop.clear()
            aborted = threading.Event()

            def blocked_write(audio):
                (stop if muted is None else muted).set()
                assert aborted.wait(1)

            stream.write.side_effect = blocked_write
            stream.abort.side_effect = aborted.set
            with patch.dict(globals(), PLATFORM=windows):
                assert play_pcm(*args[:2], lambda *_: [pcm, pcm], *args[3:], muted=muted) is None
                assert play_pcm(*args, muted=muted) is None
            stream.write.assert_called_once()
            stream.abort.assert_called_once()
            stream.stop.assert_not_called()
            stream.close.assert_called_once()
            assert stop.is_set() == (muted is None) and played[0] == 1200

    # Linux play_pcm appends a trailing silence drain pad to pw-play before EOF (and skips it when stopped).
    written_lin = []

    class FakePwPlayer:
        def __init__(self, *_a, **_k):
            self.stdin = Mock()
            self.stdin.write.side_effect = written_lin.append
            self._rc = None

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def poll(self):
            return self._rc

        def wait(self):
            self._rc = 0
            return 0

        def terminate(self):
            self._rc = -15

    with patch("subprocess.Popen", FakePwPlayer):
        l_stop, l_played, l_started, l_lengths = threading.Event(), [0, 0, 0], [], []
        assert _Linux().play_pcm(24000, 0.5, lambda *_: [pcm], "Hi", l_stop, voiced,
                                 lambda: l_started.append(1), l_lengths.append, l_played) is None
        expected_pad = b"\x00\x00" * int(24000 * LINUX_TAIL_PAD_SECONDS)
        assert written_lin == [pcm, expected_pad] and l_played[0] == 1200 and l_lengths == [0.05], (written_lin, l_played, l_lengths)

    # Linux pausable play_pcm: pause drops tail pad, parks once producer finishes, and resume_parked() replays with overlap + EOF pad.
    written_p, terminated_p = [], []

    class FakePausablePwPlayer:
        def __init__(self, *_a, **_k):
            self.stdin = Mock()
            self.stdin.closed = False
            self.stdin.write.side_effect = written_p.append
            self._rc = None

        def poll(self):
            return self._rc

        def wait(self, timeout=None):
            self._rc = 0
            return 0

        def terminate(self):
            terminated_p.append(1)
            self._rc = -15

        def kill(self):
            terminated_p.append(2)
            self._rc = -9

    with patch("subprocess.Popen", FakePausablePwPlayer):
        lin = _Linux()
        p_events = []
        p_ctrl = PlaybackPause(
            on_paused=lambda seq, frame, rate, at: p_events.append(("paused", seq, frame, rate)),
            on_resumed=lambda seq, frame, rate, at: p_events.append(("resumed", seq, frame, rate)),
        )
        p_stop, p_played, p_began = threading.Event(), [0, 0, 0], threading.Event()
        # 0.2 s of non-zero PCM (4800 frames = 9600 bytes) in 5 chunks so pause hits cleanly mid-stream.
        big_pcm = b"\x00\x04" * 960

        def gen_pause(_text, _stop):
            for idx in range(5):
                yield big_pcm
                if idx == 1:
                    p_began.wait(1.0)
                    time.sleep(0.03)
                    p_ctrl.request_pause(1)

        res = lin.play_pcm(24000, 0.5, gen_pause, "Pause me", p_stop, voiced, p_began.set, lambda _l: None,
                           p_played, pause_ctrl=p_ctrl)
        assert res == PLAYBACK_PARKED and p_ctrl.acked_paused and p_events == [("paused", 1, p_ctrl.frame, 24000)], (res, p_events)
        assert expected_pad not in written_p, "Pause must drop the 300ms EOF tail pad"
        assert terminated_p, "Pause must terminate the active pw-play process"
        p_ctrl.request_resume(2)
        res2 = lin.resume_parked(p_ctrl.parked, p_stop, p_ctrl)
        assert res2 is None and not p_ctrl.acked_paused, (res2, p_ctrl.acked_paused)
        assert p_events[-1][0] == "resumed" and p_events[-1][1] == 2, p_events
        assert written_p[-1] == expected_pad, "Normal EOF after resume must restore the 300ms tail pad"
        close_parked(p_ctrl.parked)

    async def inbox_check(path):
        received = []

        async def echo(reader, writer):
            received.append(await reader.read())
            writer.write(b"ok")
            await writer.drain()
            writer.close()

        async with await serve_inbox(path, echo) as server:
            meta = json.loads(inbox_file(path).read_text())
            assert server.sockets[0].getsockname() == ("127.0.0.1", meta["port"])
            if not IS_WINDOWS:
                assert inbox_file(path).stat().st_mode & 0o777 == 0o600
            for header in (b"{}", b'{"token":"wrong"}', b'{"token":null}', b"rook-settings:stop"):
                reader, writer = await asyncio.open_connection("127.0.0.1", meta["port"])
                writer.write(header + b"\nprivate")
                writer.write_eof()
                assert await asyncio.wait_for(reader.read(), 1) == b""
                writer.close()
            assert not received
            reader, writer = await open_inbox(path)
            writer.write(b"first")
            writer.write_eof()
            assert await asyncio.wait_for(reader.read(), 1) == b"ok"
            writer.close()

            def send():
                with connect_inbox(path, 2) as sock:
                    sock.sendall(b"second")
                    sock.shutdown(socket.SHUT_WR)
                    assert sock.recv(8) == b"ok"

            await asyncio.to_thread(send)
            assert received == [b"first", b"second"]

    with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, ROOK_FORCE_TCP_INBOX="1"):
        run = ensure_dir(Path(folder) / "run")
        lock = run / "rook.lock"
        with os.fdopen(open_file(lock, os.O_CREAT | os.O_WRONLY), "w") as first, open(lock, "a") as second:
            lock_file(first.fileno())
            try:
                lock_file(second, wait=False)
            except BlockingIOError:
                pass
            else:
                raise AssertionError("The second lock succeeded while the first was held.")
            acquired = threading.Event()

            def wait():
                lock_file(second)
                acquired.set()
                unlock_file(second)

            thread = threading.Thread(target=wait, daemon=True)
            thread.start()
            assert not acquired.wait(0.05)
            unlock_file(first)
            thread.join(2)
            assert acquired.is_set()
        ensure_private_file(lock)
        if not IS_WINDOWS:
            link = run / "link"
            link.symlink_to(lock)
            try:
                ensure_private_file(link)
            except OSError:
                pass
            else:
                raise AssertionError("A link was accepted as a private file.")
        asyncio.run(inbox_check(run / "rook.sock"))


def _check():
    """Self-check platform paths, clock, size command, Linux seam, macOS streaming playback, and Mac talk key."""
    import json
    import socket
    import subprocess
    import tempfile
    import threading
    import wave
    from unittest.mock import patch
    assert runtime_dir() and config_dir() and state_dir() and data_dir() and cache_dir()
    assert uptime_seconds() > 0
    assert Path(python_exe()).exists()
    assert Path(python3_exe()).exists()
    _check_portability()
    if IS_WINDOWS:
        print("Desk platform seam: all checks passed.")
        return
    assert Path(false_exe()).exists()
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="rkd-") as folder:
        base = Path(folder)
        sample = base / "sample.bin"
        sample.write_bytes(b"hello world")
        got = subprocess.run(remote_size_command(str(sample)), capture_output=True, text=True, check=True)
        assert got.stdout.strip() == "11", got.stdout
        wav_out = base / "streamed.wav"
        fake_bin = base / "bin"
        fake_bin.mkdir()
        rt_dir = base / "rt"
        rt_dir.mkdir(mode=0o700)
        saved_env = {k: os.environ.get(k) for k in (
            "PATH", "XDG_RUNTIME_DIR", "HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY", "DISPLAY", "ROOK_AUDIO_OUT",
            "ROOK_DISABLE_MEDIA", "ROOK_MAC_HELPER")}
        os.environ["PATH"] = f"{fake_bin}:{saved_env['PATH'] or ''}"
        os.environ["XDG_RUNTIME_DIR"] = str(rt_dir)
        for k in ("HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY", "DISPLAY", "ROOK_DISABLE_MEDIA", "ROOK_MAC_HELPER"):
            os.environ.pop(k, None)
        try:
            # Real desktop probes: without a live Hyprland socket or Wayland display they return False.
            import struct
            import time
            linux = _Linux()
            caps0 = linux.desktop_capabilities(timeout=0.2)
            assert not caps0["hyprland"] and not caps0["overlay"] and not caps0["capture"], caps0
            assert linux.has_keys() is True, "desk._Linux.has_keys: expected True"
            assert linux.has_media() is True, "desk._Linux.has_media: expected True"

            # Start-order pin for desk._Linux.hyprland_json: without HYPRLAND_INSTANCE_SIGNATURE it returns
            # None without invoking hyprctl; with a signature before the socket exists it falls back to hyprctl;
            # once the stand-in socket appears late it reads directly from the socket.
            hypr_log = base / "hyprctl.log"
            fake_hyprctl = fake_bin / "hyprctl"
            fake_hyprctl.write_text(
                f"#!{sys.executable}\nimport json, pathlib, sys\n"
                f"with pathlib.Path({str(hypr_log)!r}).open('a') as f: f.write(json.dumps(sys.argv[1:]) + '\\n')\n"
                "print(json.dumps({'source': 'cli', 'cmd': sys.argv[1]}))\n"
            )
            fake_hyprctl.chmod(0o755)
            assert linux.hyprland_json("activewindow") is None, "hyprland_json: missing signature must return None"
            assert not hypr_log.exists(), "hyprland_json: missing signature must not invoke hyprctl CLI"

            os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = "late"
            empty_bin = base / "empty_bin"
            empty_bin.mkdir()
            os.environ["PATH"] = str(empty_bin)
            assert linux.hyprland_json("activewindow") is None, "hyprland_json: absent socket and no CLI returns None"
            assert linux.desktop_capabilities(timeout=0.2)["hyprland"] is False, "absent socket must return False"

            os.environ["PATH"] = str(fake_bin)
            cli_reply = linux.hyprland_json("activewindow")
            assert cli_reply == {"source": "cli", "cmd": "activewindow"}, f"hyprland_json CLI fallback: {cli_reply}"
            assert linux.desktop_capabilities(timeout=0.2)["hyprland"] is False, "must probe live socket, not CLI"

            # Bring up the stand-in Hyprland socket late at the same signature.
            hypr_dir = rt_dir / "hypr" / "late"
            hypr_dir.mkdir(parents=True)
            sock_path = hypr_dir / ".socket.sock"
            stop_srv = threading.Event()
            hang_hypr = threading.Event()
            release_hypr = threading.Event()
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(str(sock_path))
            srv.listen(4)
            srv.settimeout(0.05)

            def _serve():
                while not stop_srv.is_set():
                    try:
                        conn, _ = srv.accept()
                    except TimeoutError:
                        continue
                    except OSError:
                        break
                    with conn:
                        req = conn.recv(4096).decode(errors="replace").strip()
                        if hang_hypr.is_set():
                            release_hypr.wait(timeout=2.0)
                            continue
                        conn.sendall(json.dumps({"source": "socket", "req": req}).encode())

            srv_thread = threading.Thread(target=_serve, daemon=True)
            srv_thread.start()
            try:
                calls_before = hypr_log.read_text() if hypr_log.exists() else ""
                sock_reply = linux.hyprland_json("activewindow")
                assert sock_reply == {"source": "socket", "req": "j/activewindow"}, f"hyprland_json late socket: {sock_reply}"
                assert (hypr_log.read_text() if hypr_log.exists() else "") == calls_before, (
                    "hyprland_json: late socket reply must not invoke hyprctl CLI"
                )
                assert linux.desktop_capabilities(timeout=0.2)["hyprland"] is True, "live socket must return True"
                hang_hypr.set()
                t0 = time.monotonic()
                assert linux.hyprland_session(timeout=0.12) is False, "hyprland_session: hung socket must return False"
                assert time.monotonic() - t0 < 0.4, "hyprland_session: hung socket exceeded total deadline"
                hang_hypr.clear()
                release_hypr.set()
            finally:
                stop_srv.set()
                release_hypr.set()
                srv.close()
                srv_thread.join(timeout=1.0)

            # The slide viewer's launcher, against a stand-in hyprctl and browser: the exact rule and command, and a
            # close that ends the browser's whole group. The socket is closed, so hyprland_json asks the CLI.
            draw_bin, draw_log = base / "draw_bin", base / "draw.log"
            draw_bin.mkdir()
            (draw_bin / "hyprctl").write_text(
                f"#!{sys.executable}\nimport json, pathlib, sys\n"
                f"pathlib.Path({str(draw_log)!r}).open('a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
                "print(json.dumps([{'name': 'DP-9', 'focused': False}, {'name': 'DP-2', 'focused': True, "
                "'width': 2560, 'height': 1440, 'scale': 1.25, 'transform': 0}]) if sys.argv[1] == 'monitors' else 'ok')\n")
            (draw_bin / "browser").write_text(
                f"#!{sys.executable}\nimport json, pathlib, sys, time\n"
                f"pathlib.Path({str(draw_log)!r}).open('a').write(json.dumps(sys.argv[1:]) + '\\n')\ntime.sleep(30)\n")
            for name in ("hyprctl", "browser"):
                (draw_bin / name).chmod(0o755)
            os.environ["PATH"] = str(draw_bin)
            proc = linux.open_draw(str(draw_bin / "browser"), "http://127.0.0.1:9/draw/?token=t", str(base / "p"))
            try:
                for _ in range(200):
                    if draw_log.exists() and len(draw_log.read_text().splitlines()) >= 3:
                        break
                    time.sleep(0.02)
                calls = [json.loads(line) for line in draw_log.read_text().splitlines()]
                assert calls[:2] == [["monitors", "-j"], ["eval", (
                    'if rook_draw_rule then rook_draw_rule:set_enabled(false) end rook_draw_rule = hl.window_rule('
                    '{name = "rook-draw-1", match = {class = "^(rook-draw|chrome-127\\\\.0\\\\.0\\\\.1__draw_-Default)$"}, '
                    'float = true, no_initial_focus = true, monitor = "DP-2", size = {1280, 732}, move = {384, 372}})')]], calls
                assert calls[2] == ["--app=http://127.0.0.1:9/draw/?token=t", "--class=rook-draw",
                                    f"--user-data-dir={base / 'p'}", "--no-first-run", "--no-default-browser-check",
                                    "--password-store=basic"], calls
            finally:
                close_draw(proc)
                assert proc.wait(timeout=5) is not None and not group_alive(proc.pid), "the viewer's group must end"
            small = draw_rule({"name": "eDP-1", "width": 1366, "height": 768, "scale": 1, "transform": 1}, 2)
            assert small.endswith('size = {672, 760}, move = {48, 404}})') and draw_browser(base / "none") is None, small

            # OS default video launcher: sizing, .desktop parsing, mpv/vlc stay-open flags, and Omarchy Lua float rule.
            uw = {"name": "DP-1", "width": 3440, "height": 1440, "scale": 1, "transform": 0}
            assert video_box(uw, (1920, 1080)) == (1280, 720, 1080, 360), video_box(uw, (1920, 1080))
            assert video_box(uw, (1080, 1920)) == (428, 760, 1506, 340), video_box(uw, (1080, 1920))
            assert video_box(uw, (854, 480)) == (854, 480, 1293, 480), video_box(uw, (854, 480))
            assert video_box(uw, (320, 180)) == (640, 360, 1400, 540), video_box(uw, (320, 180))
            assert video_box({"name": "eDP-1", "width": 1366, "height": 768, "scale": 1, "transform": 0}) == (
                983, 553, 191, 107)
            vid_apps = base / "apps"
            vid_apps.mkdir()
            (vid_apps / "mpv.desktop").write_text(
                "[Desktop Entry]\nName=mpv\nExec=mpv --player-operation-mode=pseudo-gui -- %U\n"
                "[Desktop Action new]\nExec=mpv --no-config %U\n")
            (vid_apps / "vlc.desktop").write_text(
                "[Desktop Entry]\nName=VLC\nExec=vlc --started-from-file %U\nStartupWMClass=vlc\n")
            mpv_cmd, mpv_match, mpv_ded = linux_video_command(
                "/tmp/demo.mp4", title="Demo clip", desktop_id="mpv.desktop", app_dirs=[vid_apps],
                size=(1280, 720), hyprland=True, find_tool=lambda n: f"/usr/bin/{n}")
            assert mpv_ded and mpv_match == "^rook-video$", (mpv_cmd, mpv_match, mpv_ded)
            assert mpv_cmd.index("--player-operation-mode=pseudo-gui") < mpv_cmd.index("--keep-open=yes") < mpv_cmd.index("--"), mpv_cmd
            assert "--wayland-app-id=rook-video" in mpv_cmd and "--autofit=1280x720" in mpv_cmd and mpv_cmd[-1] == "/tmp/demo.mp4", mpv_cmd
            vlc_cmd, vlc_match, vlc_ded = linux_video_command(
                "/tmp/demo.mp4", desktop_id="vlc.desktop", app_dirs=[vid_apps], hyprland=True,
                find_tool=lambda n: f"/usr/bin/{n}")
            assert not vlc_ded and "vlc" in vlc_match and vlc_cmd == [
                "vlc", "--started-from-file", "--play-and-pause", "/tmp/demo.mp4"], (vlc_cmd, vlc_match)
            fb_cmd, fb_match, fb_ded = linux_video_command(
                "/tmp/demo.mp4", desktop_id="missing.desktop", app_dirs=[vid_apps],
                find_tool=lambda n: "/usr/bin/xdg-open" if n == "xdg-open" else None)
            assert fb_cmd == ["/usr/bin/xdg-open", "/tmp/demo.mp4"] and fb_match is None and not fb_ded
            # Live _Linux.open_video against stand-in hyprctl, xdg-mime, ffprobe, and mpv.
            vid_bin, vid_log = base / "vid_bin", base / "vid.log"
            vid_bin.mkdir()
            vid_file = base / "clip.mp4"
            vid_file.write_bytes(b"\x00\x00\x00\x18ftypmp42")
            (vid_bin / "hyprctl").write_text(
                f"#!{sys.executable}\nimport json, pathlib, sys\n"
                f"pathlib.Path({str(vid_log)!r}).open('a').write(json.dumps(['hyprctl', *sys.argv[1:]]) + '\\n')\n"
                "print(json.dumps([{'name': 'DP-2', 'focused': True, 'width': 3440, 'height': 1440, "
                "'scale': 1, 'transform': 0}]) if sys.argv[1] == 'monitors' else 'ok')\n")
            (vid_bin / "xdg-mime").write_text(f"#!{sys.executable}\nprint('mpv.desktop')\n")
            (vid_bin / "ffprobe").write_text(
                f"#!{sys.executable}\nimport json\n"
                "print(json.dumps({'streams': [{'width': 1920, 'height': 1080}]}))\n")
            (vid_bin / "mpv").write_text(
                f"#!{sys.executable}\nimport json, pathlib, sys\n"
                f"pathlib.Path({str(vid_log)!r}).open('a').write(json.dumps(['mpv', *sys.argv[1:]]) + '\\n')\n")
            for name in ("hyprctl", "xdg-mime", "ffprobe", "mpv"):
                (vid_bin / name).chmod(0o755)
            vid_data = base / "vid_xdg"
            (vid_data / "applications").mkdir(parents=True)
            (vid_data / "applications/mpv.desktop").write_text(
                "[Desktop Entry]\nName=mpv\nExec=mpv --player-operation-mode=pseudo-gui -- %U\n")
            saved_xdg_data = os.environ.get("XDG_DATA_HOME")
            try:
                os.environ["PATH"] = str(vid_bin)
                os.environ["XDG_DATA_HOME"] = str(vid_data)
                vproc = linux.open_video(vid_file, title="Boss fight")
                vproc.wait(timeout=5)
                vcalls = [json.loads(line) for line in vid_log.read_text().splitlines()]
                assert vcalls[0] == ["hyprctl", "monitors", "-j"], vcalls
                assert vcalls[1][0:2] == ["hyprctl", "eval"] and "hl.window_rule(" in vcalls[1][2], vcalls[1]
                assert 'match = {class = "^rook-video$"}' in vcalls[1][2] and "float = true" in vcalls[1][2], vcalls[1]
                assert "size = {1280, 720}, move = {1080, 360}" in vcalls[1][2], vcalls[1]
                assert vcalls[2][0] == "mpv" and "--keep-open=yes" in vcalls[2] and "--wayland-app-id=rook-video" in vcalls[2], vcalls[2]
                assert "--force-media-title=Boss fight" in vcalls[2] and vcalls[2][-1] == str(vid_file.resolve()), vcalls[2]
            finally:
                if saved_xdg_data is None:
                    os.environ.pop("XDG_DATA_HOME", None)
                else:
                    os.environ["XDG_DATA_HOME"] = saved_xdg_data

            # Stand-in Wayland socket for desktop_capabilities() and total-deadline trickle bound.
            wl_globals = ["zwlr_layer_shell_v1", "ext_foreign_toplevel_list_v1"]
            wl_trickle = threading.Event()
            wl_stop = threading.Event()
            wl_path = rt_dir / "wl-desk"
            wl_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            wl_srv.bind(str(wl_path))
            wl_srv.listen(4)
            wl_srv.settimeout(0.05)

            def _serve_wl():
                def _s(t):
                    b = t.encode() + b"\0"
                    return struct.pack("<I", len(b)) + b + b"\0" * (-len(b) % 4)
                def _m(o, op, p=b""):
                    return struct.pack("<IHH", o, op, 8 + len(p)) + p
                while not wl_stop.is_set():
                    try:
                        conn, _ = wl_srv.accept()
                    except TimeoutError:
                        continue
                    except OSError:
                        break
                    with conn:
                        conn.settimeout(0.5)
                        buf = b""
                        try:
                            while True:
                                chunk = conn.recv(4096)
                                if not chunk:
                                    break
                                buf += chunk
                                if wl_trickle.is_set():
                                    # Trickle partial bytes every 40 ms without sync done; total deadline must stop it.
                                    for _ in range(12):
                                        if wl_stop.is_set():
                                            break
                                        conn.sendall(b"\x02\x00")
                                        time.sleep(0.04)
                                    break
                                while len(buf) >= 8:
                                    obj, op, sz = struct.unpack_from("<IHH", buf)
                                    if len(buf) < sz:
                                        break
                                    body, buf = buf[8:sz], buf[sz:]
                                    if obj == 1 and op == 1:
                                        reg_id, = struct.unpack_from("<I", body)
                                        for idx, iface in enumerate(wl_globals, start=10):
                                            conn.sendall(_m(reg_id, 0, struct.pack("<I", idx) + _s(iface) + struct.pack("<I", 1)))
                                    elif obj == 1 and op == 0:
                                        cb_id, = struct.unpack_from("<I", body)
                                        conn.sendall(_m(cb_id, 0, struct.pack("<I", 1)))
                        except OSError:
                            pass

            wl_thread = threading.Thread(target=_serve_wl, daemon=True)
            wl_thread.start()
            os.environ["WAYLAND_DISPLAY"] = "wl-desk"
            fake_grim = fake_bin / "grim"
            fake_grim.write_text("#!/bin/sh\nexit 0\n")
            fake_grim.chmod(0o755)
            try:
                os.environ["PATH"] = str(empty_bin)
                c_nogrim = linux.desktop_capabilities(timeout=0.2)
                assert c_nogrim["overlay"] is True and c_nogrim["capture"] is False and c_nogrim["grim"] is False, c_nogrim
                os.environ["PATH"] = str(fake_bin)
                c_ok = linux.desktop_capabilities(timeout=0.2)
                assert c_ok["overlay"] is True and c_ok["capture"] is True and c_ok["grim"] is True, c_ok
                wl_globals[:] = ["wl_compositor"]
                c_none = linux.desktop_capabilities(timeout=0.2)
                assert c_none["overlay"] is False and c_none["capture"] is False, c_none
                # Total deadline bound on trickling Wayland socket.
                wl_trickle.set()
                t0 = time.monotonic()
                assert linux.wayland_globals(timeout=0.15) is None, "wayland_globals: trickle must time out"
                assert time.monotonic() - t0 < 0.35, "wayland_globals: trickle exceeded total deadline"
                t0 = time.monotonic()
                caps = linux.desktop_capabilities(timeout=0.2)
                assert not caps["overlay"] and not caps["capture"] and time.monotonic() - t0 < 0.4, caps
            finally:
                wl_stop.set()
                wl_srv.close()
                wl_thread.join(timeout=1.0)
                os.environ.pop("WAYLAND_DISPLAY", None)

            os.environ["PATH"] = f"{fake_bin}:{saved_env['PATH'] or ''}"
            mac = _Mac()
            assert not mac.supports_overlay and not mac.supports_capture and not mac.supports_hyprland
            assert not mac.has_keys() and mac.desktop_capabilities() == {
                "hyprland": False, "overlay": False, "capture": False, "grim": False,
            }
            assert mac.stage_command() is None
            os.environ["PATH"] = str(empty_bin)  # No osascript, not even a real one: a failed read.
            # A real Mac may also list a browser that plays now, from its real CoreAudio list.
            assert mac.has_media() and not [p for p in mac.mpris_list() if not p["bus"].startswith(MAC_KEY_BUS)]
            assert mac.sink_inputs() is None
            os.environ["PATH"] = f"{fake_bin}:{saved_env['PATH'] or ''}"
            # Mac media: Spotify and Music through a stand-in osascript, other apps through a stand-in CoreAudio list.
            osa_state, osa_log = base / "osa.json", base / "osa.log"
            fake_osa = fake_bin / "osascript"
            fake_osa.write_text(
                f"#!{sys.executable}\nimport json, pathlib, sys, time\n"
                f"state_file, log = pathlib.Path({str(osa_state)!r}), pathlib.Path({str(osa_log)!r})\n"
                "st = json.loads(state_file.read_text())\n"
                "assert sys.argv[1:4] == ['-l', 'JavaScript', '-e'], sys.argv\n"
                "script, args = sys.argv[4], sys.argv[5:]\n"
                "with log.open('a') as f: f.write(json.dumps([script, *args]) + '\\n')\n"
                "if st.get('answer') is not None: print(st['answer']); sys.exit(0)\n"
                "time.sleep(st.get('sleep', 0))\n"
                "running = st['running']\n"
                "if 'playerState' in script: print(json.dumps({b: running[b] for b in args if b in running})); sys.exit(0)\n"
                "row = running.get(args[0])\n"
                "if row is None: print('absent'); sys.exit(0)\n"
                "if args[1] == 'volume': row['volume'] = int(args[2])\n"
                "else: row['state'] = {'Pause': 'paused', 'Play': 'playing'}.get(args[1], 'paused' if row['state'] == 'playing' else 'playing')\n"
                "state_file.write_text(json.dumps(st)); print('ok')\n"
            )
            fake_osa.chmod(0o755)

            def osa(**state):
                osa_state.write_text(json.dumps(state))
                osa_log.unlink(missing_ok=True)

            def osa_calls():
                calls = [json.loads(line) for line in osa_log.read_text().splitlines()] if osa_log.exists() else []
                assert all(c[0] in (_MAC_READ_PLAYERS, _MAC_PLAYER_COMMAND) for c in calls), "a script was not fixed text"
                return [c[1:] for c in calls]

            # Every Apple Event waits on running(), so a player that is not running never starts.
            assert _MAC_READ_PLAYERS.index("running()") < _MAC_READ_PLAYERS.index("playerState")
            assert _MAC_PLAYER_COMMAND.index("running()") < _MAC_PLAYER_COMMAND.index("soundVolume")
            spotify, music = "org.mpris.MediaPlayer2.spotify", "org.mpris.MediaPlayer2.music"
            ids = ["com.spotify.client", "com.apple.Music"]
            title = 'Say "hi",\n|} ok\\ \u00e9\U0001f3b5'  # A title holds any character: it stays data.
            orig_out, orig_parents = _mac_output_apps, _mac_pid_parents
            assert _mac_pid_parents([0, -1, os.getpid()]) == {os.getpid(): os.getppid()}  # The real ps; Linux has it.
            try:
                # 504 is Rook's own voice (a child of Rook), and ps cannot place 505: both count as silence.
                globals()["_mac_output_apps"] = lambda everyone=False: [
                    (77, 501, "com.apple.WebKit.GPU"), (78, 502, ""), (79, 503, "com.spotify.client"),
                    (80, 504, "org.python"), (81, 505, "com.example.gone")]
                globals()["_mac_pid_parents"] = lambda pids, timeout=0.4: {501: 1, 502: 1, 503: 1, 504: os.getpid()}
                osa(running={})
                assert mac.mpris_list() == [] and osa_calls() == [ids]
                osa(running={"com.spotify.client": {"state": "playing", "volume": 80, "title": title, "artist": "A",
                                                    "album": "B"}})
                assert mac.mpris_list() == [{"bus": spotify, "pid": None, "process": "Spotify"}]
                assert mac.mpris_properties(spotify, "org.mpris.MediaPlayer2") == {"Identity": "Spotify"}
                assert mac.mpris_properties(spotify, "org.mpris.MediaPlayer2.Player") == {
                    "PlaybackStatus": "Playing", "Metadata": {"xesam:title": title, "xesam:artist": ["A"],
                                                              "xesam:album": "B"}}
                assert len(osa_calls()) == 1, "a media pass must read the players once"
                assert mac.mpris_properties(spotify, "org.mpris.MediaPlayer2.Player")["PlaybackStatus"] == "Playing"
                assert len(osa_calls()) == 2, "a read outside a pass must be fresh"
                mac.mpris_list()
                other = threading.Thread(target=mac.mpris_properties, args=(spotify, "org.mpris.MediaPlayer2.Player"))
                other.start()
                other.join()
                mac._player_pass.stale_at = 0  # This thread's row is past its read's time-out.
                assert mac.mpris_properties(spotify, "org.mpris.MediaPlayer2.Player")["PlaybackStatus"] == "Playing"
                assert len(osa_calls()) == 5, "another thread's read, or a stale one, must be fresh"
                assert mac.mpris_properties(music, "org.mpris.MediaPlayer2.Player") == {}
                streams = mac.sink_inputs()
                assert streams[0] == {"index": -1, "corked": False, "mute": False, "volumes": [52429], "app": "Spotify",
                                      "binary": "", "pid": None, "media": "", "title": title, "node": "",
                                      "passive": False, "virtual": False}, streams[0]
                assert [(s["index"], s["app"], s["pid"], s.get("fixed")) for s in streams[1:]] == [
                    (77, "com.apple.WebKit.GPU", 501, True), (78, "pid 502", 502, True)], streams
                osa_log.unlink()
                assert mac.set_sink_input_volume(-1, [13107]) == (True, None)  # 25 percent of 80 is 20.
                assert osa_calls() == [["com.spotify.client", "volume", "20"]]
                assert mac.sink_inputs()[0]["volumes"] == [13107]
                assert mac.mpris_call(spotify, "Pause") == (True, None) and mac.sink_inputs()[0]["corked"] is True
                osa_log.unlink()
                ok, said = mac.mpris_call(music, "Play")  # Music is not running: the command says so and starts nothing.
                assert not ok and said == "Music is not running." and osa_calls() == [["com.apple.Music", "Play"]]
                assert mac.set_sink_input_volume(-2, [65536])[0] is False
                assert mac.mpris_call(spotify, "Stop") == (False, "Unsupported media method 'Stop'.")
                # A failed, slow or odd answer counts as no player and a failed stream list, never a wrong action.
                for broken in ({"answer": "not json"}, {"answer": '{"com.spotify.client": {"state": "playing"}}'},
                               {"running": {}, "sleep": 1}):
                    osa(**broken)
                    listed, raw = mac.mpris_list(timeout=0.3), mac.sink_inputs(timeout=0.3)
                    assert listed == [] and (raw is None if "sleep" in broken or broken["answer"] == "not json"
                                             else [s["index"] for s in raw] == [77, 78, 79]), (broken, raw)
                # Both players refused Automation (the read answers nothing) while CoreAudio hears Spotify: Spotify
                # counts once, as a fixed stream, so it is audible but never ducked.
                osa(running={})
                heard = [s for s in mac.sink_inputs() if s["app"] == "com.spotify.client" or s["index"] < 0]
                assert [(s["index"], s.get("fixed")) for s in heard] == [(79, True)], heard
                assert mac.sink_inputs(include_fixed=False) == []
                with patch.dict(globals(), PLATFORM=mac, sink_inputs=lambda timeout=0.5: [{"index": 99}]):
                    assert controllable_sink_inputs() == [{"index": 99}]
                os.environ["ROOK_DISABLE_MEDIA"] = "1"
                osa(running={"com.spotify.client": {"state": "playing", "volume": 80}})
                assert mac.mpris_list() == [] and mac.sink_inputs() is None and mac.mpris_call(spotify, "Pause")[0] is False
                assert osa_calls() == [], "media control off must not run osascript"
                os.environ.pop("ROOK_DISABLE_MEDIA")
                globals()["_mac_output_apps"] = lambda everyone=False: []  # Below 14.2: Spotify and Music only.
                assert [s["index"] for s in mac.sink_inputs()] == [-1]

                # The play/pause key, through a stand-in helper that logs each run and never posts a key.
                key_log, key_reply = base / "key.log", base / "key.json"
                fake_helper = fake_bin / "RookHelper"
                fake_helper.write_text(
                    f"#!{sys.executable}\nimport json, pathlib, sys\n"
                    f"with pathlib.Path({str(key_log)!r}).open('a') as f: f.write(json.dumps(sys.argv[1:]) + '\\n')\n"
                    f"code, reply = json.loads(pathlib.Path({str(key_reply)!r}).read_text())\n"
                    "print(json.dumps(reply)); sys.exit(code)\n")
                fake_helper.chmod(0o755)
                key_reply.write_text(json.dumps([0, {"ok": True}]))

                def keys():
                    runs = [json.loads(line) for line in key_log.read_text().splitlines()] if key_log.exists() else []
                    key_log.unlink(missing_ok=True)
                    return runs

                # What CoreAudio hears now, and which other audio apps still run. 609 is Rook's voice, a child of Rook.
                heard, alive, parents_ok, player = [], [], [True], "org.mpris.MediaPlayer2.Player"

                def output_apps(everyone=False):
                    return list(heard) + (list(alive) if everyone else [])
                globals()["_mac_output_apps"] = output_apps
                globals()["_mac_pid_parents"] = lambda pids, timeout=0.4: {
                    p: os.getpid() if p == 609 else 1 for p in pids} if parents_ok[0] else None
                chrome, game, voice = (90, 601, "com.google.Chrome.helper"), (91, 602, ""), (92, 609, "org.python")
                key_bus, play_key = MAC_KEY_BUS + "Chrome", [["--media-key", "play"]]
                assert [_Mac._key_name(b) for b in ("com.microsoft.edgemac.helper", "org.videolan.vlc",
                                                    "org.example.zen", "com.apple.WebKit.GPU",
                                                    "com.google.Chromecast")] == ["Edge", "VLC", None, None, None]
                os.environ["ROOK_MAC_HELPER"] = str(fake_helper)
                heard[:] = [chrome, voice]
                # With the key off, a browser stream never makes it a player. Spotify still answers directly.
                osa(running={"com.spotify.client": {"state": "paused", "volume": 80}})
                mac.media_key_enabled = False
                assert [p["bus"] for p in mac.mpris_list()] == [spotify] and mac._player_pass.heard is None
                assert mac.mpris_properties(key_bus, "org.mpris.MediaPlayer2") == {}
                assert mac.mpris_properties(key_bus, player) == {}
                for method in ("Pause", "Play", "PlayPause"):
                    assert mac.mpris_call(key_bus, method) == (False, "The play/pause media key is off.")
                assert keys() == []
                # With the key back on, one key pauses the browser before speech, and one plays it after.
                mac.media_key_enabled = True
                osa(running={})
                assert mac.mpris_list() == [{"bus": key_bus, "pid": 601, "process": "Chrome"}]
                assert mac.mpris_properties(key_bus, "org.mpris.MediaPlayer2") == {"Identity": "Chrome"}
                assert mac.mpris_properties(key_bus, player) == {"PlaybackStatus": "Playing"}
                assert mac.mpris_call(key_bus, "Pause") == (True, None) and keys() == play_key
                heard[:], alive[:] = [voice], [chrome]  # Silent now, and still running.
                assert mac.mpris_properties(key_bus, player) == {"PlaybackStatus": "Paused"}
                assert mac.mpris_call(key_bus, "Play") == (True, None) and keys() == play_key
                # PlayPause pauses it while it alone plays, and plays it while nothing plays.
                for now in ([chrome], []):
                    heard[:] = now
                    assert mac.mpris_call(key_bus, "PlayPause") == (True, None) and keys() == play_key, now
                # Its main process and its helper both play: one app, so it is still a player.
                heard[:] = [(93, 600, "com.google.Chrome"), chrome]
                assert mac.mpris_list() == [{"bus": key_bus, "pid": 600, "process": "Chrome"}]
                mac._player_pass.stale_at = 0  # Later reads are outside that pass, as a resume is.
                # The owner played it again during the speech, or another app started: no key after.
                for now in ([chrome], [game]):
                    heard[:] = now
                    assert mac.mpris_call(key_bus, "Play")[0] is False and keys() == [], now
                # The owner quit it during the speech: it is not Paused, and Play sends no key.
                heard[:], alive[:] = [], []
                assert mac.mpris_properties(key_bus, player) == {}
                assert mac.mpris_call(key_bus, "Play")[0] is False and keys() == []
                # ps fails, or CoreAudio fails: unknown is never silence, so no player and no key.
                alive[:] = [chrome]
                for broken in ("ps", "coreaudio"):
                    parents_ok[0] = broken != "ps"
                    globals()["_mac_output_apps"] = output_apps if broken == "ps" else lambda everyone=False: None
                    assert mac.mpris_list() == [] and mac.mpris_properties(key_bus, player) == {}, broken
                    assert mac.mpris_call(key_bus, "Play")[0] is False and keys() == [], broken
                    assert mac.sink_inputs() == [], broken  # Other sound is unknown, as below 14.2.
                parents_ok[0], globals()["_mac_output_apps"] = True, output_apps
                # A pass that lists no browser leaves no read behind, whether it heard silence or could not tell. So
                # a status read right after, on the same thread, is fresh: Chrome plays now.
                alive[:] = [chrome]
                for before, ps_works in (([], True), ([chrome], False)):
                    heard[:], parents_ok[0] = before, ps_works
                    assert mac.mpris_list() == []
                    heard[:], parents_ok[0] = [chrome], True
                    assert mac.mpris_properties(key_bus, player) == {"PlaybackStatus": "Playing"}, before
                # No time left: no CoreAudio read in the list, and no helper run.
                assert mac.mpris_list(timeout=0) == []
                assert mac.mpris_call(key_bus, "Pause", timeout=0) == (
                    False, "Timed out before pressing the play/pause key.") and keys() == []
                # Two apps other than Spotify and Music play: no player and no key, since it could reach either.
                heard[:] = [chrome, game]
                assert mac.mpris_list() == []
                assert mac.mpris_call(key_bus, "Pause")[0] is False and keys() == []
                # Spotify plays with the browser: the browser is no player, so relay.py media pause stops Spotify by
                # script and never sends the key after. The browser stays at full volume. Spotify ducks.
                osa(running={"com.spotify.client": {"state": "playing", "volume": 80}})
                heard[:] = [chrome, (79, 503, "com.spotify.client")]
                assert [p["bus"] for p in mac.mpris_list()] == [spotify]
                assert mac.mpris_call(key_bus, "Pause")[0] is False and keys() == []
                assert [(s["index"], s.get("fixed")) for s in mac.sink_inputs()] == [(-1, None), (90, True)]
                # Accessibility refused: the helper says so, nothing pauses, and nothing raises.
                osa(running={})
                heard[:] = [chrome]
                key_reply.write_text(json.dumps([1, {"error": "Accessibility is not allowed for Rook.app."}]))
                assert mac.mpris_call(key_bus, "Pause") == (False, "Accessibility is not allowed for Rook.app.")
                assert keys() == play_key
                # No helper (outside Rook.app), or media control off: no key, and no player when off.
                os.environ.pop("ROOK_MAC_HELPER")
                assert mac.mpris_call(key_bus, "Pause")[0] is False and keys() == []
                os.environ["ROOK_DISABLE_MEDIA"] = "1"
                assert mac.mpris_list() == [] and mac.mpris_call(key_bus, "Pause")[0] is False and keys() == []
            finally:
                globals()["_mac_output_apps"] = orig_out
                globals()["_mac_pid_parents"] = orig_parents
                os.environ.pop("ROOK_DISABLE_MEDIA", None)
                os.environ.pop("ROOK_MAC_HELPER", None)
                fake_osa.unlink()
            # The Mac lock read through a stand-in session: locked, unlocked, another user in front, no session, and a
            # failed load. Missing keys read as unlocked. Off a Mac the key time cannot be read.
            orig_session = _mac_session

            def failing(error):
                def read(keys):
                    raise error()
                return read
            try:
                for session, want in (({_SESSION_LOCKED: True, _SESSION_ON_CONSOLE: True}, True),
                                      ({_SESSION_LOCKED: False, _SESSION_ON_CONSOLE: True}, False),
                                      ({_SESSION_ON_CONSOLE: False}, True), ({}, False), (None, None)):
                    globals()["_mac_session"] = lambda keys, session=session: session
                    assert mac.screen_locked() is want, (session, want)
                for error in (OSError, AttributeError):
                    globals()["_mac_session"] = failing(error)
                    assert mac.screen_locked() is None, error
            finally:
                globals()["_mac_session"] = orig_session
            assert IS_MAC or mac.seconds_since_key() is None
            # Verify macOS microphone_busy matches Linux caller-dict / None-on-error contract and ROOK_MIC_IGNORE.
            orig_mic, orig_cam = _mac_mic_apps, _mac_camera_active
            try:
                globals()["_mac_mic_apps"] = lambda timeout=0.4: []
                globals()["_mac_camera_active"] = lambda: False
                assert mac.microphone_busy() == []
                globals()["_mac_mic_apps"] = lambda timeout=0.4: [{"name": "Google Chrome", "pid": "101", "binary": "Google Chrome"}]
                assert mac.microphone_busy() == [{"name": "Google Chrome", "pid": "101", "binary": "Google Chrome"}]
                globals()["_mac_camera_active"] = lambda: True
                assert mac.microphone_busy() == [
                    {"name": "Google Chrome", "pid": "101", "binary": "Google Chrome"},
                    {"name": "camera", "pid": None, "binary": "camera"},
                ]
                globals()["_mac_mic_apps"] = lambda timeout=0.4: []
                assert mac.microphone_busy() == [{"name": "camera", "pid": None, "binary": "camera"}]
                globals()["_mac_mic_apps"] = lambda timeout=0.4: None
                assert mac.microphone_busy() is None
                globals()["_mac_mic_apps"] = lambda timeout=0.4: []
                globals()["_mac_camera_active"] = lambda: None
                assert mac.microphone_busy() is None
            finally:
                globals()["_mac_mic_apps"] = orig_mic
                globals()["_mac_camera_active"] = orig_cam
            assert _mac_filter_mic_apps([(os.getpid(), "/usr/bin/python3"), (4242, "/Applications/Zoom.app/zoom.us"),
                                         (4243, "/Users/me/dictation-helper/python3"),
                                         (4244, "/opt/homebrew/bin/sunshine"),
                                         (4245, "/Applications/OBS.app/Contents/MacOS/obs")],
                                        ignore_raw="dictation-helper") == [
                {"name": "zoom.us", "pid": "4242", "binary": "zoom.us"},
            ]
            assert mac.mpris_call("org.mpris.MediaPlayer2.test", "Pause") == (False, NOT_YET)
            assert mac.set_sink_input_volume(1, [65536]) == (False, NOT_YET)
            assert mac.hyprland_json("activewindow") is None
            assert _unwrap_dbus({"type": "a{sv}", "data": [{"PlaybackStatus": {"type": "s", "data": "Playing"}}]}) == {
                "PlaybackStatus": "Playing",
            }
            # Verify the single call-classification rule across non-calls and real calls.
            sample_streams = [
                {"corked": False, "properties": {"media.name": "Komplete input", "node.passive": "true",
                                                 "node.link-group": "loopback-1685576-12"}},
                {"corked": False, "properties": {"application.name": "gsr-default_output", "application.process.id": "101",
                                                 "application.process.binary": "gpu-screen-recorder",
                                                 "media.role": "production", "stream.capture.sink": "true"}},
                {"corked": False, "properties": {"application.name": "gsr-default_input", "application.process.id": "101",
                                                 "application.process.binary": "gpu-screen-recorder",
                                                 "media.role": "production"}},
                {"corked": False, "properties": {"application.name": "OBS", "application.process.id": "102",
                                                 "application.process.binary": "obs"}},
                {"corked": False, "properties": {"application.name": "Chromium", "application.process.id": "103",
                                                 "application.process.binary": "chromium", "stream.capture.sink": "true"}},
                {"corked": False, "properties": {"application.name": "MysteryTool", "application.process.id": "104",
                                                 "application.process.binary": "mystery-tool"}},
                {"corked": False, "properties": {"application.name": "WEBRTC VoiceEngine", "application.process.id": "105",
                                                 "application.process.binary": "Discord"}},
                {"corked": False, "properties": {"application.name": "Chromium", "application.process.id": "106",
                                                 "application.process.binary": "chromium"}},
                {"corked": False, "properties": {"application.name": "MeetApp", "application.process.id": "107",
                                                 "application.process.binary": "meetapp", "media.role": "communication"}},
                {"corked": True, "properties": {"application.name": "Zoom", "application.process.id": "108",
                                                "application.process.binary": "zoom"}},
            ]
            assert [c["pid"] for c in call_streams(sample_streams, own_pid=999)] == ["105", "106", "107"]
            assert call_streams(sample_streams, own_pid=105) == [
                {"name": "Chromium", "pid": "106", "binary": "chromium", "stream": None},
                {"name": "MeetApp", "pid": "107", "binary": "meetapp", "stream": None},
            ]
            # Verify macOS CoreAudio output selection skips virtual defaults (like BlackHole) when hardware output exists.
            mac_devs = [
                {"id": 79, "name": "BlackHole 2ch", "uid": "BlackHole2ch_UID", "transport": "virt", "alive": True},
                {"id": 73, "name": "Mac mini Speakers", "uid": "BuiltInSpeakerDevice", "transport": "bltn", "alive": True},
            ]
            assert mac._choose_output_uid(mac_devs, 79) == "BuiltInSpeakerDevice"
            assert mac._choose_output_uid(mac_devs, 73) is None
            assert mac._choose_output_uid(mac_devs, 79, wanted="BlackHole 2ch") == "BlackHole2ch_UID"
            assert mac._choose_output_uid(mac_devs, 79, wanted="BuiltInSpeakerDevice") == "BuiltInSpeakerDevice"
            assert mac._choose_output_uid(mac_devs[:1], 79) is None

            from ctypes import c_double, c_uint32, cast, POINTER
            from types import SimpleNamespace

            def output_property(obj, addr, _unused_size, _unused_data, size, out=None):
                tag = addr._obj.mSelector.to_bytes(4, "big").decode()
                queries.append((obj, tag))
                if tag == "dev#":
                    return -1
                if tag == "stm#":
                    size._obj.value = 4
                    return 0
                value = properties[tag]
                if value is None:
                    return -1
                out._obj.value = value
                return 0

            with patch("ctypes.CDLL") as library:
                library.return_value.AudioObjectGetPropertyData.side_effect = output_property
                library.return_value.AudioObjectGetPropertyDataSize.side_effect = output_property
                properties = {"dOut": 73, "tran": _mac_fourcc("bltn"), "livn": 1}
                queries = []
                assert mac._mac_output_uid() is None
                assert queries == [(1, "dOut"), (73, "stm#"), (73, "tran"), (73, "livn")]
                for transport, alive, wanted in (("virt", 1, None), ("bltn", 0, None), ("bltn", None, None),
                                                  (None, 1, None), ("bltn", 1, "BlackHole 2ch")):
                    queries.clear()
                    properties.update(tran=_mac_fourcc(transport) if transport else None, livn=alive)
                    assert mac._mac_output_uid(wanted) == wanted and (1, "dev#") in queries

            def input_property(obj, addr, _unused_size, _unused_data, size, out):
                if addr._obj.mSelector == _mac_fourcc("dIn "):
                    assert obj == 1 and cast(size, POINTER(c_uint32))[0] == 4
                    cast(out, POINTER(c_uint32))[0] = 17
                    return 0
                assert obj == 17 and addr._obj.mSelector == _mac_fourcc("nsrt")
                assert cast(size, POINTER(c_uint32))[0] == 8
                if addr._obj.mScope != _mac_fourcc("inpt"):
                    return -1
                cast(out, POINTER(c_double))[0] = 44100.0
                return 0

            core_audio = SimpleNamespace(AudioObjectGetPropertyData=input_property)
            with patch(__name__ + "._mac_load_libs", return_value=(core_audio, None)):
                assert mac_default_input_signature() == (17, 44100.0)
                assert mac_default_input_device() == 17
            with patch(__name__ + "._mac_load_libs", side_effect=OSError):
                assert mac_default_input_signature() is None and mac_default_input_device() is None

            # Verify macOS streaming player against a file-backed WAV sink and null sink (zero speaker output).
            os.environ["ROOK_AUDIO_OUT"] = str(wav_out)
            started, lengths, span = [], [], [0, 0, 0]
            pcm = b"\x00\x10" * 1200  # 4096 amplitude, two streamed chunks = 2400 frames = 0.1s at 24kHz.

            def fake_voiced(s, data):
                s[0] += len(data) // 2
                s[1] = s[1] or 1
                s[2] = s[0]

            err = mac.play_pcm(
                24000, 0.5, lambda _t, _s: iter([pcm, pcm]), "Hi", threading.Event(),
                fake_voiced, lambda: started.append(1), lengths.append, span,
            )
            assert err is None and started == [1] and lengths == [0.1] and span[0] == 2400, (err, started, lengths, span)
            with wave.open(str(wav_out), "rb") as w:
                assert w.getframerate() == 24000 and w.getnframes() == 2400 and w.getnchannels() == 1
                raw = w.readframes(4)
                first_sample = int.from_bytes(raw[:2], "little", signed=True)
                assert first_sample == 2048, first_sample  # 4096 scaled by volume 0.5.

            # Verify null sink and barge-in stop mid-stream.
            os.environ["ROOK_AUDIO_OUT"] = "null"
            stop_ev, played_first = threading.Event(), threading.Event()
            stopped_span = [0, 0, 0]

            def halting_gen(_t, ev):
                yield pcm
                played_first.wait(1.0)
                ev.set()
                yield pcm

            err2 = mac.play_pcm(
                24000, 1.0, halting_gen, "Stop", stop_ev,
                fake_voiced, played_first.set, lambda _l: None, stopped_span,
            )
            assert err2 is None and stopped_span[0] == 1200, (err2, stopped_span)

            # Verify macOS pause -> park -> resume_parked() on _FileSink with frame clock tracking.
            os.environ["ROOK_AUDIO_OUT"] = "null"
            mac_events = []
            mac_ctrl = PlaybackPause(
                on_paused=lambda seq, frame, rate, at: mac_events.append(("paused", seq, frame, rate)),
                on_resumed=lambda seq, frame, rate, at: mac_events.append(("resumed", seq, frame, rate)),
            )
            mac_span = [0, 0, 0]
            mac_stop = threading.Event()

            def mac_pause_gen(_t, _ev):
                yield pcm
                mac_ctrl.request_pause(11)
                yield pcm

            err3 = mac.play_pcm(
                24000, 0.5, mac_pause_gen, "Mac pause", mac_stop,
                fake_voiced, lambda: None, lambda _l: None, mac_span, pause_ctrl=mac_ctrl,
            )
            assert err3 == PLAYBACK_PARKED and mac_ctrl.acked_paused and mac_events == [("paused", 11, mac_ctrl.frame, 24000)], (err3, mac_events)
            mac_ctrl.request_resume(12)
            err4 = mac.resume_parked(mac_ctrl.parked, mac_stop, mac_ctrl)
            assert err4 is None and not mac_ctrl.acked_paused and mac_events[-1][:2] == ("resumed", 12), (err4, mac_events)
            assert mac_span[0] == 2400, mac_span
            close_parked(mac_ctrl.parked)
        finally:
            for k, v in saved_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    # Verify MacTalkRouter hold, tap-toggle, and Right Option chord-cancel rules with a stand-in event source.
    log, talking = [], [False]

    def _start(_key):
        talking[0] = True
        log.append("start")
        return True

    def _stop():
        talking[0] = False
        log.append("stop")

    def _cancel():
        talking[0] = False
        log.append("cancel")

    router = MacTalkRouter(tap_seconds=0.35, on_start=_start, on_stop=_stop, on_cancel=_cancel,
                           is_talking=lambda: talking[0])
    # 1. Hold >= 0.35s then release stops recording.
    assert router.handle({"type": "talk_key", "action": "down", "key": "RightAlt", "ts": 1.0}) == "started"
    assert router.handle({"type": "talk_key", "action": "up", "key": "RightAlt", "held": 0.6, "ts": 1.6}) == "stopped"
    # 2. Quick tap switches to toggle; next press stops.
    assert router.handle({"type": "talk_key", "action": "down", "key": "RightAlt", "ts": 2.0}) == "started"
    assert router.handle({"type": "talk_key", "action": "up", "key": "RightAlt", "held": 0.1, "ts": 2.1}) == "toggled"
    assert talking[0] is True
    assert router.handle({"type": "talk_key", "action": "down", "key": "RightAlt", "ts": 3.0}) == "stopped"
    # 3. Chord cancel (another key pressed while Right Option held) discards silently.
    assert router.handle({"type": "talk_key", "action": "down", "key": "RightAlt", "ts": 4.0}) == "started"
    assert router.handle({"type": "talk_key", "action": "chord_cancel", "key": "RightAlt", "ts": 4.05}) == "cancelled"
    assert router.handle({"type": "talk_key", "action": "up", "key": "RightAlt", "held": 0.2, "ts": 4.2}) == "ignored"
    # 4. Several armed keys: only the key that started the talk stops it.
    assert router.handle({"type": "talk_key", "action": "down", "key": "RightMeta", "ts": 5.0}) == "started"
    assert router.handle({"type": "talk_key", "action": "up", "key": "F13", "held": 0.5, "ts": 5.5}) == "ignored"
    assert router.handle({"type": "talk_key", "action": "up", "key": "RightMeta", "held": 0.6, "ts": 5.6}) == "stopped"
    assert log == ["start", "stop", "start", "stop", "start", "cancel", "start", "stop"], log

    # find_session: live sockets only, newest first, and a variable that is set never changes.
    import socket
    import tempfile
    saved = {k: os.environ.get(k) for k in ("XDG_RUNTIME_DIR", "HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY")}
    with tempfile.TemporaryDirectory(prefix="dk-", dir="/tmp") as run, patch.dict(globals(), PLATFORM=_Linux()):
        servers = []
        for path in (f"{run}/hypr/old/.socket.sock", f"{run}/hypr/live/.socket.sock", f"{run}/wayland-1"):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            server = socket.socket(socket.AF_UNIX)
            server.bind(path)
            server.listen()
            servers.append(server)
        servers.pop(0).close()  # hypr/old: a socket file nothing listens on, made newest below.
        os.utime(f"{run}/hypr/old/.socket.sock", (2e9, 2e9))
        try:
            os.environ["XDG_RUNTIME_DIR"] = run
            os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
            os.environ.pop("WAYLAND_DISPLAY", None)
            assert PLATFORM.find_session() == ["HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY"]
            assert os.environ["HYPRLAND_INSTANCE_SIGNATURE"] == "live" and os.environ["WAYLAND_DISPLAY"] == "wayland-1"
            assert wayland_alive() and PLATFORM.find_session() == []
            os.environ["WAYLAND_DISPLAY"] = "wayland-9"  # Set by the session: kept, even though it is dead.
            assert PLATFORM.find_session() == [] and os.environ["WAYLAND_DISPLAY"] == "wayland-9" and not wayland_alive()
        finally:
            for server in servers:
                server.close()
            for key, value in saved.items():
                os.environ.pop(key, None) if value is None else os.environ.__setitem__(key, value)
    _check_setup_helpers()
    print("Desk platform seam: all checks passed.")


def _check_setup_helpers():
    """audio_device, input_problem, silence_sentence and the agents' signin_status, against stand-in pactl,
    system_profiler, claude and codex programs in a scratch folder: never the real ones, never a real credential."""
    import json
    import stat
    import tempfile
    import harness
    import codex_harness

    def stand_in(folder, name, out, code=0):
        script = Path(folder) / name
        data = Path(folder) / f"{name}.out"
        data.write_text(out)
        script.write_text(f"#!/bin/sh\ncat '{data}'\nexit {code}\n")
        script.chmod(script.stat().st_mode | stat.S_IEXEC)

    saved_path = os.environ.get("PATH", "")
    with tempfile.TemporaryDirectory(prefix="dk-") as folder:
        os.environ["PATH"] = f"{folder}:/usr/bin:/bin"
        try:
            linux = _Linux()

            def pactl(default, rows):
                script = Path(folder) / "pactl"
                (Path(folder) / "default").write_text(default + "\n")
                (Path(folder) / "rows").write_text(json.dumps(rows))
                script.write_text(f"#!/bin/sh\ncase \"$1\" in get-default-*) cat '{folder}/default' ;; "
                                  f"*) cat '{folder}/rows' ;; esac\n")
                script.chmod(0o755)
                return linux.audio_device("input")
            mic = {"name": "alsa_input.mic", "description": "USB Mic", "properties": {"device.api": "alsa",
                                                                                        "device.class": "sound"}}
            monitor = {"name": "out.monitor", "description": "Monitor of Speakers",
                       "properties": {"device.api": "alsa", "device.class": "monitor"}}
            fil = {"name": "mono_mic", "description": "Mono Mic", "properties": {"device.class": "filter"}}
            assert pactl("alsa_input.mic", [mic, monitor]) == {"name": "USB Mic", "kind": "real", "muted": False}
            assert pactl("alsa_input.mic", [{**mic, "mute": True}])["muted"] is True
            assert pactl("out.monitor", [mic, monitor]) == {"name": "Monitor of Speakers", "kind": "virtual"}
            assert pactl("mono_mic", [fil, mic])["kind"] == "unknown"  # A filter in front of a real microphone.
            assert pactl("", [monitor]) == {"name": None, "kind": "none"}
            effects = {"name": "denoise", "description": "Noise Canceling Source",
                       "properties": {"factory.name": "support.null-audio-sink", "media.class": "Audio/Source/Virtual"}}
            assert pactl("denoise", [effects, mic])["kind"] == "unknown"  # In front of a real microphone: say nothing.
            dummy = {"name": "auto_null", "description": "Dummy Output", "properties": {"factory.name": "support.null-audio-sink"}}
            assert pactl("auto_null", [dummy]) == {"name": "Dummy Output", "kind": "virtual"}
            mac = _Mac()
            blackhole = {"_name": "BlackHole 2ch", "coreaudio_default_audio_input_device": "spaudio_yes",
                         "coreaudio_default_audio_output_device": "spaudio_yes", "coreaudio_device_input": 2,
                         "coreaudio_device_output": 2, "coreaudio_device_transport": "coreaudio_device_type_virtual"}
            speakers = {"_name": "Mac mini Speakers", "coreaudio_device_output": 2,
                        "coreaudio_device_transport": "coreaudio_device_type_builtin"}
            stand_in(folder, "system_profiler", json.dumps({"SPAudioDataType": [{"_items": [blackhole, speakers]}]}))
            assert mac.audio_device("input") == {"name": "BlackHole 2ch", "kind": "virtual"}
            assert mac.audio_device("output") == {"name": "BlackHole 2ch", "kind": "virtual"}
            builtin = {**blackhole, "_name": "MacBook Pro Microphone",
                       "coreaudio_device_transport": "coreaudio_device_type_builtin"}
            stand_in(folder, "system_profiler", json.dumps({"SPAudioDataType": [{"_items": [builtin]}]}))
            assert mac.audio_device("input") == {"name": "MacBook Pro Microphone", "kind": "real"}
            assert "BlackHole 2ch, which is not a microphone" in input_problem({"name": "BlackHole 2ch", "kind": "virtual"})
            assert "no microphone" in input_problem({"name": None, "kind": "none"})
            assert input_problem({"name": "USB Mic", "kind": "real"}) is None
            assert input_problem({"name": None, "kind": "unknown"}) is None
            assert silence_sentence({"name": "USB Mic", "kind": "real"}).startswith("I heard only silence from USB Mic.")
            claude, codex = harness.Claude(), codex_harness.Codex()
            assert claude.signin_status() == ("unknown", None) and codex.signin_status() == ("unknown", None)  # None here.
            stand_in(folder, "claude", json.dumps({"loggedIn": False}), 1)
            state, said = claude.signin_status()
            assert state == "out" and said == (f"Claude Code is not signed in. Run {folder}/claude auth login in a "
                                               "terminal on this computer, then ask again."), said
            stand_in(folder, "claude", json.dumps({"loggedIn": True, "loginExpiresAt": "2001-01-01T00:00:00.000Z"}))
            assert claude.signin_status()[0] == "out" and "sign-in has ended" in claude.signin_problem()
            stand_in(folder, "claude", json.dumps({"loggedIn": True, "loginExpiresAt": "2999-01-01T00:00:00.000Z"}))
            assert claude.signin_status() == ("in", None) and claude.signin_problem() is None
            stand_in(folder, "claude", "error: unknown command 'status'", 1)  # An older Claude Code: no answer.
            assert claude.signin_status() == ("unknown", None)
            stand_in(folder, "codex", "Logged in using ChatGPT")
            assert codex.signin_status() == ("in", None)
            stand_in(folder, "codex", "Not logged in", 1)
            assert codex.signin_status()[0] == "out" and f"{folder}/codex login" in codex.signin_problem()
            stand_in(folder, "codex", "config error", 1)
            assert codex.signin_status() == ("unknown", None)
        finally:
            os.environ["PATH"] = saved_path


if __name__ == "__main__":
    refuse_real_state()
    _check()
