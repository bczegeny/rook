"""Core Linux PipeWire/BlueZ5 headset click-to-talk lease, recovery, output gate, and key state machine.

Stdlib-only plus desktop/desk.py so this module stays in core boundaries and can run its unit tests
with system Python outside any desktop session or Bluetooth hardware.
"""
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time

import desk

CLAIM_MODES = ("reply", "always")
DEFAULT_CLAIM = "reply"
DEFAULT_REPLY_SECONDS = 120
REPLY_SECONDS_RANGE = (15, 600)
DEFAULT_DEVICE = "auto"

DEBOUNCE_SECONDS = 0.35
NO_SPEECH_CANCEL_SECONDS = 12.0
POST_SPEECH_SILENCE_SECONDS = 6.0
SMART_TURN_HEADSET_PAUSE_SECONDS = 1.6
SMART_TURN_HEADSET_MIN_THRESHOLD = 0.85
START_CUE_SETTLE_SECONDS = 0.25
STEREO_SETTLE_MARGIN = 0.20
STEREO_GATE_TIMEOUT = 3.0
SOURCE_POLL_INTERVAL = 0.10
SOURCE_POLL_TIMEOUT = 3.0
CALL_HOLD_POLL_INTERVAL = 0.50

BT_BUS_BLUETOOTH = 0x0005
KEY_A_CODE = 30
KEY_MUTE_CODE = 113
KEY_NEXTSONG_CODE = 163
KEY_PLAYPAUSE_CODE = 164
KEY_PREVIOUSSONG_CODE = 165
KEY_STOPCD_CODE = 166
KEY_PLAYCD_CODE = 200
KEY_PAUSECD_CODE = 201

HEADSET_BUTTON_CODES = (KEY_PLAYCD_CODE, KEY_PAUSECD_CODE, KEY_PLAYPAUSE_CODE)
HEADSET_STOP_CODES = (KEY_PLAYCD_CODE, KEY_PAUSECD_CODE, KEY_PLAYPAUSE_CODE, KEY_STOPCD_CODE, KEY_MUTE_CODE)
MEDIA_NAV_CODES = {KEY_NEXTSONG_CODE: "next", KEY_PREVIOUSSONG_CODE: "previous"}
KEY_NAMES = {
    KEY_MUTE_CODE: "KEY_MUTE",
    KEY_PLAYCD_CODE: "KEY_PLAYCD",
    KEY_PAUSECD_CODE: "KEY_PAUSECD",
    KEY_PLAYPAUSE_CODE: "KEY_PLAYPAUSE",
    KEY_STOPCD_CODE: "KEY_STOPCD",
    KEY_NEXTSONG_CODE: "KEY_NEXTSONG",
    KEY_PREVIOUSSONG_CODE: "KEY_PREVIOUSSONG",
}


def is_headset_evdev_device(bus, key_codes):
    """Return True when an evdev device is a Bluetooth headset AVRCP controller (not a keyboard)."""
    if bus != BT_BUS_BLUETOOTH:
        return False
    codes = set(key_codes or ())
    if KEY_A_CODE in codes:
        return False
    return any(code in codes for code in HEADSET_BUTTON_CODES)


def headset_evdev_devices():
    """Return Bluetooth AVRCP headset evdev candidate dicts on Linux via the platform seam."""
    return desk.headset_evdev_devices(is_headset_evdev_device, KEY_NAMES, HEADSET_BUTTON_CODES)


def guard_path():
    """Path to the crash-recovery guard file for an active headset profile lease."""
    return desk.state_dir() / "rook/headset-guard.json"


def read_guard(path=None):
    """Read headset-guard.json, or return None if absent or unreadable."""
    target = Path(path) if path is not None else guard_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def write_guard(record, path=None):
    """Atomically write headset-guard.json with 0600 permissions before switching any card profile."""
    target = Path(path) if path is not None else guard_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".headset-guard.", dir=str(target.parent))
    try:
        os.chmod(tmp_name, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(record, handle, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target


def clear_guard(path=None):
    """Remove headset-guard.json when the card is confirmed restored or disconnected."""
    target = Path(path) if path is not None else guard_path()
    try:
        target.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _pid_alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _node_target(node):
    if not isinstance(node, dict):
        return ""
    serial = node.get("serial")
    if isinstance(serial, int) and serial > 0:
        return str(serial)
    return str(node.get("name") or "")


def _find_card(cards, *, mac="", card_id=None):
    norm = desk.normalize_mac(mac)
    if norm:
        for card in cards or ():
            if card.get("mac") == norm:
                return card
    if card_id is not None:
        for card in cards or ():
            if card.get("device_id") == card_id:
                return card
    return None


def _profile_index_by_name(card, profile_name):
    if not card or not profile_name:
        return None
    for prof in card.get("profiles") or ():
        if prof.get("name") == profile_name and isinstance(prof.get("index"), int):
            return prof["index"]
    return None


def _emit_log(log, event, **fields):
    if log is None:
        return
    try:
        log(event, **fields)
    except Exception:
        pass


@dataclass
class HeadsetLease:
    """Single-owner temporary PipeWire call-profile lease for one spoken headset turn."""

    generation: int
    card_id: int
    mac: str
    card_name: str
    card_description: str
    saved_profile: str
    saved_profile_index: int | None
    call_profile: str
    call_profile_index: int | None
    borrowed: bool
    was_default_sink: bool
    source_target: str
    sink_target: str
    default_source_before: str | None = None
    default_sink_before: str | None = None
    sink_mute_before: bool | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event)
    released: bool = False
    started_at: float = 0.0
    guard_file: Path | None = None


def acquire_lease(
    evdev_info,
    preferred_device=DEFAULT_DEVICE,
    *,
    generation=1,
    cancel_event=None,
    mic_busy_fn=None,
    cards_fn=None,
    set_profile_fn=None,
    default_name_fn=None,
    sink_muted_fn=None,
    sleep_fn=None,
    clock=None,
    guard_file=None,
    log=None,
):
    """Acquire a temporary call-mode lease on the matched BlueZ5 card without touching OS defaults.

    Returns (HeadsetLease, None) on success or (None, reason_str) on clean refusal/cancellation.
    """
    now_fn = clock or time.monotonic
    sleep = sleep_fn or time.sleep
    cancel = cancel_event or threading.Event()
    busy_check = mic_busy_fn or (lambda timeout=0.5: desk.microphone_busy(timeout=timeout))
    read_cards = cards_fn or desk.bluez_cards
    switch_profile = set_profile_fn or desk.set_card_profile
    read_default = default_name_fn or desk.default_audio_name
    read_muted = sink_muted_fn or desk.sink_muted
    gpath = Path(guard_file) if guard_file is not None else guard_path()

    t0 = now_fn()

    def fail(reason, **extra):
        _emit_log(log, "headset_lease", phase="acquire_failed", generation=generation,
                  reason=reason, elapsed_ms=round((now_fn() - t0) * 1000, 1), **extra)
        return None, reason

    if cancel.is_set():
        return fail("cancelled")

    busy = busy_check(timeout=0.5)
    if busy is None:
        return fail("mic_probe_unknown")
    if busy:
        return fail("call_active", callers=[c.get("name") for c in busy[:4] if isinstance(c, dict)])
    if cancel.is_set():
        return fail("cancelled")

    cards = read_cards()
    if cards is None:
        return fail("pw_dump_failed")
    card, match_reason = desk.match_headset_card(evdev_info, cards, preferred_device)
    if card is None:
        return fail(match_reason)
    if cancel.is_set():
        return fail("cancelled", card=card.get("description"))

    default_source_before = read_default("input")
    default_sink_before = read_default("output")
    card_sink_names = {s.get("name") for s in card.get("sinks") or () if s.get("name")}
    was_default_sink = bool(default_sink_before and default_sink_before in card_sink_names)
    sink_mute_before = read_muted(default_sink_before) if default_sink_before else None

    active = card.get("active_profile") or {}
    active_name = str(active.get("name") or "")
    active_index = active.get("index") if isinstance(active.get("index"), int) else None
    if not active_name:
        return fail("no_active_profile", card=card.get("description"))

    borrowed = desk.is_call_profile(active_name)
    switch_ms = 0.0
    source_wait_ms = 0.0
    call_profile_name = active_name
    call_profile_index = active_index
    matched_card = card

    if not borrowed:
        call_prof = desk.select_call_profile(card.get("profiles"))
        if call_prof is None:
            return fail("no_call_profile", card=card.get("description"), saved_profile=active_name)
        call_profile_name = call_prof["name"]
        call_profile_index = call_prof["index"]
        if cancel.is_set():
            return fail("cancelled", card=card.get("description"))

        guard_record = {
            "pid": os.getpid(),
            "generation": int(generation),
            "device_id": int(card["device_id"]),
            "mac": card.get("mac") or "",
            "card_name": card.get("name") or "",
            "card_description": card.get("description") or "",
            "saved_profile": active_name,
            "saved_profile_index": active_index,
            "call_profile": call_profile_name,
            "ts": round(time.time(), 3),
        }
        write_guard(guard_record, path=gpath)

        t_sw = now_fn()
        ok, err = switch_profile(card["device_id"], call_profile_index)
        switch_ms = round((now_fn() - t_sw) * 1000, 1)
        if not ok:
            # Verify card did not actually switch before clearing the guard.
            check_cards = read_cards()
            check_card = _find_card(check_cards, mac=card.get("mac") or "", card_id=card["device_id"]) if check_cards else None
            if check_card is None or (check_card.get("active_profile") or {}).get("name") == active_name:
                clear_guard(path=gpath)
            return fail("profile_switch_failed", card=card.get("description"), error=err, switch_ms=switch_ms)

        # Poll until BlueZ exposes the Audio/Source node for this headset card.
        t_wait = now_fn()
        deadline = t_wait + SOURCE_POLL_TIMEOUT
        matched_card = None
        while True:
            if cancel.is_set():
                _restore_aborted_switch(
                    card_id=card["device_id"], mac=card.get("mac") or "", saved_profile=active_name,
                    saved_profile_index=active_index, cards_fn=read_cards, set_profile_fn=switch_profile,
                    guard_file=gpath,
                )
                return fail("cancelled", card=card.get("description"), switch_ms=switch_ms)
            polled = read_cards()
            if polled is not None:
                found = _find_card(polled, mac=card.get("mac") or "", card_id=card["device_id"])
                if found is None:
                    clear_guard(path=gpath)
                    return fail("card_gone", card=card.get("description"), switch_ms=switch_ms)
                if found.get("sources"):
                    matched_card = found
                    break
            if now_fn() >= deadline:
                _restore_aborted_switch(
                    card_id=card["device_id"], mac=card.get("mac") or "", saved_profile=active_name,
                    saved_profile_index=active_index, cards_fn=read_cards, set_profile_fn=switch_profile,
                    guard_file=gpath,
                )
                return fail("source_timeout", card=card.get("description"), switch_ms=switch_ms)
            sleep(SOURCE_POLL_INTERVAL)
        source_wait_ms = round((now_fn() - t_wait) * 1000, 1)
        if cancel.is_set():
            _restore_aborted_switch(
                card_id=matched_card["device_id"], mac=matched_card.get("mac") or "", saved_profile=active_name,
                saved_profile_index=active_index, cards_fn=read_cards, set_profile_fn=switch_profile,
                guard_file=gpath,
            )
            return fail("cancelled", card=card.get("description"), switch_ms=switch_ms, source_wait_ms=source_wait_ms)

    sources = matched_card.get("sources") or []
    sinks = matched_card.get("sinks") or []
    source_target = _node_target(sources[0]) if sources else ""
    sink_target = _node_target(sinks[0]) if sinks else ""
    if not source_target:
        if not borrowed:
            _restore_aborted_switch(
                card_id=matched_card["device_id"], mac=matched_card.get("mac") or "", saved_profile=active_name,
                saved_profile_index=active_index, cards_fn=read_cards, set_profile_fn=switch_profile,
                guard_file=gpath,
            )
        return fail("no_headset_source", card=card.get("description"))

    lease = HeadsetLease(
        generation=int(generation),
        card_id=int(matched_card["device_id"]),
        mac=matched_card.get("mac") or "",
        card_name=matched_card.get("name") or "",
        card_description=matched_card.get("description") or "",
        saved_profile=active_name,
        saved_profile_index=active_index,
        call_profile=call_profile_name,
        call_profile_index=call_profile_index,
        borrowed=borrowed,
        was_default_sink=was_default_sink,
        source_target=source_target,
        sink_target=sink_target,
        default_source_before=default_source_before,
        default_sink_before=default_sink_before,
        sink_mute_before=sink_mute_before,
        cancel_event=cancel,
        released=False,
        started_at=now_fn(),
        guard_file=gpath,
    )
    _emit_log(
        log, "headset_lease", phase="acquired", generation=lease.generation,
        card=lease.card_description, mac=lease.mac, match=match_reason,
        saved_profile=lease.saved_profile, call_profile=lease.call_profile,
        borrowed=lease.borrowed, was_default_sink=lease.was_default_sink,
        source_target=lease.source_target, sink_target=lease.sink_target,
        switch_ms=switch_ms, source_wait_ms=source_wait_ms,
        default_source_before=default_source_before, sink_mute_before=sink_mute_before,
        outcome="ok",
    )
    return lease, None


def _restore_aborted_switch(*, card_id, mac, saved_profile, saved_profile_index,
                            cards_fn, set_profile_fn, guard_file):
    cards = cards_fn()
    if cards is None:
        return False
    card = _find_card(cards, mac=mac, card_id=card_id)
    if card is None:
        clear_guard(path=guard_file)
        return True
    if (card.get("active_profile") or {}).get("name") == saved_profile:
        clear_guard(path=guard_file)
        return True
    idx = _profile_index_by_name(card, saved_profile)
    if idx is None:
        idx = saved_profile_index
    if idx is None:
        return False
    ok, _ = set_profile_fn(card["device_id"], idx)
    if ok:
        clear_guard(path=guard_file)
    return ok


def release_lease(
    lease,
    *,
    cards_fn=None,
    set_profile_fn=None,
    default_name_fn=None,
    sink_muted_fn=None,
    clock=None,
    log=None,
):
    """Idempotently release a headset call-profile lease and restore stereo without touching OS defaults."""
    if lease is None or lease.released:
        return {"ok": True, "outcome": "already_released"}
    lease.released = True
    now_fn = clock or time.monotonic
    read_cards = cards_fn or desk.bluez_cards
    switch_profile = set_profile_fn or desk.set_card_profile
    read_default = default_name_fn or desk.default_audio_name
    read_muted = sink_muted_fn or desk.sink_muted
    gpath = lease.guard_file or guard_path()

    t0 = now_fn()
    if lease.borrowed:
        default_source_after = read_default("input")
        default_sink_after = read_default("output")
        sink_mute_after = read_muted(default_sink_after) if default_sink_after else None
        _emit_log(
            log, "headset_lease", phase="released", generation=lease.generation,
            card=lease.card_description, mac=lease.mac, borrowed=True,
            default_source_before=lease.default_source_before, default_source_after=default_source_after,
            sink_mute_before=lease.sink_mute_before, sink_mute_after=sink_mute_after,
            restore_ms=0.0, outcome="borrowed_noop",
        )
        return {"ok": True, "outcome": "borrowed_noop"}

    cards = read_cards()
    outcome = "restored"
    err = None
    ok = False
    if cards is None:
        outcome = "pw_dump_failed"
    else:
        card = _find_card(cards, mac=lease.mac, card_id=lease.card_id)
        if card is None:
            clear_guard(path=gpath)
            outcome = "card_gone"
            ok = True
        elif (card.get("active_profile") or {}).get("name") == lease.saved_profile:
            clear_guard(path=gpath)
            outcome = "already_restored"
            ok = True
        else:
            idx = _profile_index_by_name(card, lease.saved_profile)
            if idx is None:
                outcome = "saved_profile_missing"
            else:
                ok, err = switch_profile(card["device_id"], idx)
                if ok:
                    clear_guard(path=gpath)
                    outcome = "restored"
                else:
                    outcome = "restore_failed"

    restore_ms = round((now_fn() - t0) * 1000, 1)
    default_source_after = read_default("input")
    default_sink_after = read_default("output")
    sink_mute_after = read_muted(default_sink_after) if default_sink_after else None
    _emit_log(
        log, "headset_lease", phase="released", generation=lease.generation,
        card=lease.card_description, mac=lease.mac, borrowed=False,
        saved_profile=lease.saved_profile, restore_ms=restore_ms,
        default_source_before=lease.default_source_before, default_source_after=default_source_after,
        sink_mute_before=lease.sink_mute_before, sink_mute_after=sink_mute_after,
        outcome=outcome, error=err,
    )
    return {"ok": ok, "outcome": outcome, "error": err, "restore_ms": restore_ms}


def recover_headset(
    *,
    current_pid=None,
    pid_alive_fn=None,
    mic_busy_fn=None,
    cards_fn=None,
    set_profile_fn=None,
    guard_file=None,
    log=None,
):
    """Restore any stale headset-guard.json left behind after a crash, kill, or failed restore."""
    gpath = Path(guard_file) if guard_file is not None else guard_path()
    record = read_guard(path=gpath)
    if record is None:
        return {"ok": True, "outcome": "no_guard"}

    own_pid = os.getpid() if current_pid is None else current_pid
    alive_fn = pid_alive_fn or _pid_alive
    guard_pid = record.get("pid")
    if isinstance(guard_pid, int) and guard_pid != own_pid and alive_fn(guard_pid):
        _emit_log(log, "headset_recover", outcome="live_owner", guard_pid=guard_pid)
        return {"ok": True, "outcome": "live_owner", "guard_pid": guard_pid}

    busy_check = mic_busy_fn or (lambda timeout=0.5: desk.microphone_busy(timeout=timeout))
    busy = busy_check(timeout=0.5)
    if busy is None:
        _emit_log(log, "headset_recover", outcome="mic_probe_unknown")
        return {"ok": False, "outcome": "mic_probe_unknown"}
    if busy:
        _emit_log(log, "headset_recover", outcome="call_active")
        return {"ok": False, "outcome": "call_active"}

    read_cards = cards_fn or desk.bluez_cards
    switch_profile = set_profile_fn or desk.set_card_profile
    cards = read_cards()
    if cards is None:
        _emit_log(log, "headset_recover", outcome="pw_dump_failed")
        return {"ok": False, "outcome": "pw_dump_failed"}

    mac = str(record.get("mac") or "")
    dev_id = record.get("device_id") if isinstance(record.get("device_id"), int) else None
    saved_profile = str(record.get("saved_profile") or "")
    card = _find_card(cards, mac=mac, card_id=dev_id)
    if card is None:
        clear_guard(path=gpath)
        _emit_log(log, "headset_recover", outcome="card_gone", mac=mac)
        return {"ok": True, "outcome": "card_gone"}

    active_name = (card.get("active_profile") or {}).get("name") or ""
    if saved_profile and active_name == saved_profile:
        clear_guard(path=gpath)
        _emit_log(log, "headset_recover", outcome="already_restored", card=card.get("description"), saved_profile=saved_profile)
        return {"ok": True, "outcome": "already_restored"}

    idx = _profile_index_by_name(card, saved_profile)
    if idx is None:
        _emit_log(log, "headset_recover", outcome="saved_profile_missing", card=card.get("description"), saved_profile=saved_profile)
        return {"ok": False, "outcome": "saved_profile_missing"}

    ok, err = switch_profile(card["device_id"], idx)
    if ok:
        clear_guard(path=gpath)
        _emit_log(log, "headset_recover", outcome="restored", card=card.get("description"), saved_profile=saved_profile)
        return {"ok": True, "outcome": "restored", "card": card.get("description"), "saved_profile": saved_profile}
    _emit_log(log, "headset_recover", outcome="restore_failed", card=card.get("description"), error=err)
    return {"ok": False, "outcome": "restore_failed", "error": err}


class HeadsetOutputGate:
    """Independent nonblocking stereo-restore gate ahead of media ducking in send_speech().

    Never shares media.py's speech_held list. Holds normal spoken replies while the headset A2DP
    sink settles after call-mode release, capped at STEREO_GATE_TIMEOUT so replies degrade cleanly
    to text-only instead of speaking on desk speakers.
    """

    def __init__(self, *, timeout_s=STEREO_GATE_TIMEOUT, settle_s=STEREO_SETTLE_MARGIN, clock=None):
        self.timeout_s = float(timeout_s)
        self.settle_s = float(settle_s)
        self._clock = clock or time.monotonic
        self.active = False
        self.generation = 0
        self.held = []
        self.armed_at = 0.0

    def arm(self, generation=None):
        """Begin holding non-alarm replies until stereo output is ready or timeout fires."""
        if generation is None:
            self.generation += 1
        else:
            self.generation = int(generation)
        self.active = True
        self.held = []
        self.armed_at = self._clock()
        return self.generation

    def enqueue(self, message):
        """Hold a send_speech payload while stereo is settling. Alarms always bypass the gate."""
        if not self.active:
            return False
        if isinstance(message, dict) and message.get("alarm"):
            return False
        self.held.append(message)
        return True

    def invalidate(self, reason="invalidated", *, log=None):
        """Cancel any armed gate and bump generation so stale background timers do nothing."""
        dropped = list(self.held)
        was_active = self.active
        self.active = False
        self.held = []
        self.generation += 1
        if was_active:
            wait_ms = round((self._clock() - self.armed_at) * 1000, 1)
            _emit_log(log, "headset_output_gate", outcome="invalidated", reason=reason,
                      dropped=len(dropped), wait_ms=wait_ms, generation=self.generation)
        return dropped

    def flush_ready(self, generation, deliver_fn, *, active_ids=None, log=None):
        """Deliver still-live held messages in FIFO order when stereo settles for this generation."""
        if not self.active or int(generation) != self.generation:
            return 0
        items = list(self.held)
        wait_ms = round((self._clock() - self.armed_at) * 1000, 1)
        self.active = False
        self.held = []
        delivered = 0
        dropped = 0
        for msg in items:
            msg_id = msg.get("id") if isinstance(msg, dict) else None
            if active_ids is not None and msg_id is not None and msg_id not in active_ids:
                dropped += 1
                continue
            deliver_fn(msg)
            delivered += 1
        _emit_log(log, "headset_output_gate", outcome="ready", delivered=delivered,
                  dropped_cancelled=dropped, wait_ms=wait_ms, generation=generation)
        return delivered

    def timeout_drop(self, generation, on_text_only_fn=None, *, log=None):
        """Expire the gate after STEREO_GATE_TIMEOUT, keeping held replies text-only (no desk fallback)."""
        if not self.active or int(generation) != self.generation:
            return 0
        items = list(self.held)
        wait_ms = round((self._clock() - self.armed_at) * 1000, 1)
        self.active = False
        self.held = []
        if on_text_only_fn is not None and items:
            on_text_only_fn(items)
        _emit_log(log, "headset_output_gate", outcome="headset_output_late",
                  dropped_to_text_only=True, held=len(items), wait_ms=wait_ms, generation=generation)
        return len(items)


class HeadsetEngine:
    """Pure state machine for reply-window grab policy, key down tracking, SYN_DROPPED, and click routing."""

    def __init__(self, *, claim_mode=DEFAULT_CLAIM, reply_seconds=DEFAULT_REPLY_SECONDS,
                 device_pref=DEFAULT_DEVICE, debounce_s=DEBOUNCE_SECONDS):
        self.claim_mode = claim_mode if claim_mode in CLAIM_MODES else DEFAULT_CLAIM
        self.reply_seconds = max(REPLY_SECONDS_RANGE[0], min(REPLY_SECONDS_RANGE[1], int(reply_seconds)))
        self.device_pref = (device_pref or DEFAULT_DEVICE).strip() or DEFAULT_DEVICE
        self.debounce_s = float(debounce_s)

        self.speaking_audible = False
        self.thinking_active = False
        self.reply_until = 0.0
        self.turn_active = False
        self.output_settling = False
        self.call_active = False
        self.connected = False
        self.grabbed = False
        self.down_codes = set()
        self.last_trigger_at = -1e9

    def configure(self, *, claim_mode=None, reply_seconds=None, device_pref=None):
        if claim_mode in CLAIM_MODES:
            self.claim_mode = claim_mode
        if reply_seconds is not None:
            self.reply_seconds = max(REPLY_SECONDS_RANGE[0], min(REPLY_SECONDS_RANGE[1], int(reply_seconds)))
        if device_pref is not None:
            self.device_pref = (str(device_pref).strip() or DEFAULT_DEVICE)

    def note_connected(self, connected):
        self.connected = bool(connected)
        if not self.connected:
            self.grabbed = False
            self.down_codes.clear()

    def note_call_active(self, active):
        self.call_active = bool(active)

    def note_speech_started(self, now):
        self.speaking_audible = True

    def note_speech_ended(self, now):
        self.speaking_audible = False
        self.reply_until = max(self.reply_until, float(now) + self.reply_seconds)

    def note_thinking_active(self, active):
        self.thinking_active = bool(active)

    def note_turn_started(self):
        self.turn_active = True

    def note_turn_ended(self, now, *, extend_reply=True):
        self.turn_active = False
        if extend_reply:
            self.reply_until = max(self.reply_until, float(now) + self.reply_seconds)

    def note_output_settling(self, settling):
        self.output_settling = bool(settling)

    def on_syn_dropped(self):
        """Reset tracked held keys after an evdev SYN_DROPPED so grab/ungrab never stays wedged."""
        self.down_codes.clear()

    def should_grab(self, now):
        if not self.connected or self.call_active:
            return False
        if self.claim_mode == "always":
            return True
        return bool(
            self.speaking_audible
            or self.thinking_active
            or self.turn_active
            or self.output_settling
            or float(now) < self.reply_until
        )

    def desired_grab_action(self, now):
        """Return 'grab', 'ungrab', or None. Defers transitions while any button is physically held."""
        if self.down_codes:
            return None
        want = self.should_grab(now)
        if want and not self.grabbed:
            return "grab"
        if not want and self.grabbed:
            return "ungrab"
        return None

    def apply_grab_result(self, grabbed):
        self.grabbed = bool(grabbed)

    def handle_key_event(
        self,
        code,
        value,
        now,
        *,
        is_speaking=False,
        is_headset_recording=False,
        is_keyboard_recording=False,
        is_busy_non_speaking=False,
        is_stopping=False,
        listen_after_open=False,
    ):
        """Process one evdev EV_KEY event and return (action, reason, log_payload)."""
        key_name = KEY_NAMES.get(code, f"KEY_{code}")
        payload = {"code": int(code), "key": key_name, "value": int(value), "grabbed": self.grabbed}
        if value == 2:
            return "ignore", "repeat", {**payload, "action": "ignore", "reason": "repeat"}
        if value == 0:
            self.down_codes.discard(code)
            return "ignore", "key_up", {**payload, "action": "ignore", "reason": "key_up"}
        if value != 1:
            return "ignore", "unknown_value", {**payload, "action": "ignore", "reason": "unknown_value"}

        self.down_codes.add(code)

        if code in MEDIA_NAV_CODES:
            nav = MEDIA_NAV_CODES[code]
            return "media", nav, {**payload, "action": "media", "reason": nav}
        allowed_codes = HEADSET_STOP_CODES if is_headset_recording else HEADSET_BUTTON_CODES
        if code not in allowed_codes:
            return "ignore", "unhandled_key", {**payload, "action": "ignore", "reason": "unhandled_key"}

        now_f = float(now)
        if now_f - self.last_trigger_at < self.debounce_s:
            return "ignore", "debounced", {**payload, "action": "ignore", "reason": "debounced"}
        if is_keyboard_recording:
            return "ignore", "keyboard_recording", {**payload, "action": "ignore", "reason": "keyboard_recording"}
        if is_stopping:
            return "ignore", "stopping", {**payload, "action": "ignore", "reason": "stopping"}
        if is_headset_recording:
            self.last_trigger_at = now_f
            return "stop", "stop_recording", {**payload, "action": "stop", "reason": "stop_recording"}
        if self.call_active:
            return "ignore", "call_active", {**payload, "action": "ignore", "reason": "call_active"}
        if not self.grabbed and not self.should_grab(now_f):
            return "ignore", "outside_window", {**payload, "action": "ignore", "reason": "outside_window"}
        if is_speaking:
            self.last_trigger_at = now_f
            return "cut_and_start", "barge_in", {**payload, "action": "cut_and_start", "reason": "barge_in"}

        self.last_trigger_at = now_f
        reason = (
            "listen_after_takeover"
            if listen_after_open
            else "barge_in_thinking"
            if is_busy_non_speaking
            else "reply_window"
        )
        return "start", reason, {**payload, "action": "start", "reason": reason}


def _sample_pw_dump(mac="00:11:22:33:44:55", active_profile="a2dp-sink", active_index=131076,
                    include_source=False, include_sink=True, device_id=77, description="Headset Pro"):
    """Synthetic pw-dump objects using an invented MAC address for offline unit tests."""
    objs = [
        {
            "id": device_id,
            "type": "PipeWire:Interface:Device",
            "info": {
                "props": {
                    "device.api": "bluez5",
                    "device.name": f"bluez_card.{mac.replace(':', '_')}",
                    "device.description": description,
                    "api.bluez5.address": mac,
                    "device.vendor.id": "bluetooth:004c",
                    "device.product.id": "0x2030",
                    "object.serial": 900 + device_id,
                },
                "params": {
                    "Profile": [{"index": active_index, "name": active_profile}],
                    "EnumProfile": [
                        {"index": 131076, "name": "a2dp-sink", "description": "High Fidelity Playback (A2DP Sink)", "available": "yes"},
                        {"index": 65540, "name": "headset-head-unit-cvsd", "description": "Handsfree (CVSD)", "available": "yes"},
                        {"index": 65541, "name": "headset-head-unit-msbc", "description": "Handsfree (mSBC)", "available": "yes"},
                        {"index": 65542, "name": "headset-head-unit", "description": "Handsfree (LC3)", "available": "yes"},
                    ],
                },
            },
        },
    ]
    if include_sink:
        objs.append({
            "id": device_id + 100,
            "type": "PipeWire:Interface:Node",
            "info": {
                "state": "running",
                "props": {
                    "device.id": device_id,
                    "api.bluez5.address": mac,
                    "media.class": "Audio/Sink",
                    "node.name": f"bluez_output.{mac.replace(':', '_')}.1",
                    "object.serial": 5000 + device_id,
                },
            },
        })
    if include_source:
        objs.append({
            "id": device_id + 200,
            "type": "PipeWire:Interface:Node",
            "info": {
                "state": "running",
                "props": {
                    "device.id": device_id,
                    "api.bluez5.address": mac,
                    "media.class": "Audio/Source",
                    "node.name": f"bluez_input.{mac.replace(':', '_')}.0",
                    "object.serial": 6000 + device_id,
                },
            },
        })
    return objs


def check():
    """Offline unit test suite for desktop/headset.py and desk.py PipeWire headset helpers."""
    import io
    import struct

    # 1. Evdev filter: Bluetooth headset AVRCP accepted; USB or keyboard (KEY_A) rejected.
    assert is_headset_evdev_device(BT_BUS_BLUETOOTH, [KEY_PLAYCD_CODE, KEY_PAUSECD_CODE])
    assert is_headset_evdev_device(BT_BUS_BLUETOOTH, [KEY_PLAYPAUSE_CODE])
    assert not is_headset_evdev_device(0x0003, [KEY_PLAYPAUSE_CODE])  # USB media keys ignored
    assert not is_headset_evdev_device(BT_BUS_BLUETOOTH, [KEY_PLAYPAUSE_CODE, KEY_A_CODE])  # BT keyboard ignored

    # 1b. /proc/bus/input/devices stdlib fallback parser extracts AVRCP devices and ignores keyboards.
    proc_sample = (
        "I: Bus=0005 Vendor=004c Product=2030 Version=215e\n"
        'N: Name="Headset Pro (AVRCP)"\n'
        "U: Uniq=00:11:22:33:44:55\n"
        "H: Handlers=kbd event28 \n"
        "B: EV=3\n"
        "B: KEY=300 0 0 0\n\n"
        "I: Bus=0003 Vendor=1234 Product=5678 Version=0100\n"
        'N: Name="USB Keyboard"\n'
        "H: Handlers=kbd event3 \n"
        "B: KEY=40000000\n"
    )
    parsed_proc = desk.parse_proc_bus_input_devices(
        proc_sample, is_headset_evdev_device, KEY_NAMES, HEADSET_BUTTON_CODES, word_bits=64,
    )
    assert len(parsed_proc) == 1 and parsed_proc[0]["path"] == "/dev/input/event28"
    assert parsed_proc[0]["vendor"] == 0x004C and parsed_proc[0]["product"] == 0x2030
    assert "KEY_PLAYCD" in parsed_proc[0]["keys"] and "KEY_PAUSECD" in parsed_proc[0]["keys"]

    # 2. PipeWire card parsing, profile preference (LC3 > mSBC > CVSD), and strict matching.
    cards = desk.parse_pw_bluez_cards(_sample_pw_dump(include_source=False))
    assert len(cards) == 1 and cards[0]["mac"] == "00:11:22:33:44:55"
    assert cards[0]["vendor"] == 0x004C and cards[0]["product"] == 0x2030
    assert desk.select_call_profile(cards[0]["profiles"])["name"] == "headset-head-unit"
    msbc_only = [p for p in cards[0]["profiles"] if p["name"] != "headset-head-unit"]
    assert desk.select_call_profile(msbc_only)["name"] == "headset-head-unit-msbc"

    card, reason = desk.match_headset_card({"uniq": "00:11:22:33:44:55", "name": "Headset Pro (AVRCP)"}, cards)
    assert card is not None and reason == "mac"
    card, reason = desk.match_headset_card({"uniq": "", "vendor": 0x004C, "product": 0x2030, "name": "Headset Pro (AVRCP)"}, cards)
    assert card is not None and reason == "vendor_product_name"
    # Unknown MAC must fail cleanly rather than falling back to another card or default mic.
    card, reason = desk.match_headset_card({"uniq": "AA:BB:CC:DD:EE:FF", "name": "Headset Pro (AVRCP)"}, cards)
    assert card is None and reason == "mac_not_found"
    # Ambiguous cards with same name and no MAC must fail cleanly.
    dup_cards = desk.parse_pw_bluez_cards(
        _sample_pw_dump(mac="00:11:22:33:44:55", device_id=77)
        + _sample_pw_dump(mac="00:11:22:33:44:66", device_id=78)
    )
    card, reason = desk.match_headset_card({"uniq": "", "vendor": 0x004C, "product": 0x2030, "name": "Headset Pro (AVRCP)"}, dup_cards)
    assert card is None and reason == "ambiguous_vendor_product_name"
    # Preferred device override resolves uniquely.
    card, reason = desk.match_headset_card({"uniq": ""}, dup_cards, preferred_name="bluez_card.00_11_22_33_44_66")
    assert card is not None and card["mac"] == "00:11:22:33:44:66" and reason == "preferred_exact"

    # 3. Lease acquire/release, guard lifecycle, borrow-mode no-op, and cancellation during switch/poll.
    with tempfile.TemporaryDirectory(prefix="hs-") as tmp:
        gpath = Path(tmp) / "headset-guard.json"
        profile_state = {"name": "a2dp-sink", "index": 131076, "polls": 0, "switches": [], "fail_restore": False}
        events = []

        def fake_cards():
            profile_state["polls"] += 1
            in_call = desk.is_call_profile(profile_state["name"])
            # Source appears on the second poll after switching into call mode.
            has_src = in_call and profile_state["polls"] >= 2
            return desk.parse_pw_bluez_cards(_sample_pw_dump(
                active_profile=profile_state["name"], active_index=profile_state["index"],
                include_source=has_src, include_sink=True,
            ))

        def fake_switch(dev_id, idx):
            if profile_state["fail_restore"] and idx == 131076:
                return False, "simulated restore error"
            profile_state["switches"].append((dev_id, idx))
            if idx == 65542:
                profile_state["name"] = "headset-head-unit"
                profile_state["index"] = idx
                profile_state["polls"] = 0
            elif idx == 131076:
                profile_state["name"] = "a2dp-sink"
                profile_state["index"] = idx
            return True, None

        def fake_log(ev, **kw):
            events.append((ev, kw))

        # Active call refusal: never switches profile.
        lease, err = acquire_lease(
            {"uniq": "00:11:22:33:44:55"}, generation=1,
            mic_busy_fn=lambda timeout=0.5: [{"name": "Zoom"}],
            cards_fn=fake_cards, set_profile_fn=fake_switch,
            default_name_fn=lambda d: "alsa_input.desk" if d == "input" else "bluez_output.00_11_22_33_44_55.1",
            sink_muted_fn=lambda s: False, sleep_fn=lambda _: None, guard_file=gpath, log=fake_log,
        )
        assert lease is None and err == "call_active" and profile_state["switches"] == []

        # Unknown mic probe refusal.
        lease, err = acquire_lease(
            {"uniq": "00:11:22:33:44:55"}, generation=1,
            mic_busy_fn=lambda timeout=0.5: None,
            cards_fn=fake_cards, set_profile_fn=fake_switch,
            default_name_fn=lambda d: "alsa_input.desk", sink_muted_fn=lambda s: False,
            sleep_fn=lambda _: None, guard_file=gpath, log=fake_log,
        )
        assert lease is None and err == "mic_probe_unknown"

        # Normal acquire writes 0600 guard before switch, polls source, preserves desk default source.
        lease, err = acquire_lease(
            {"uniq": "00:11:22:33:44:55"}, generation=2,
            mic_busy_fn=lambda timeout=0.5: [],
            cards_fn=fake_cards, set_profile_fn=fake_switch,
            default_name_fn=lambda d: "alsa_input.desk" if d == "input" else "bluez_output.00_11_22_33_44_55.1",
            sink_muted_fn=lambda s: False, sleep_fn=lambda _: None, guard_file=gpath, log=fake_log,
        )
        assert lease is not None and err is None
        assert lease.source_target == "6077" and lease.sink_target == "5077"
        assert lease.was_default_sink is True and lease.borrowed is False
        assert gpath.exists() and (gpath.stat().st_mode & 0o777) == 0o600

        # Release restores stereo and clears guard; second call is idempotent no-op.
        rel = release_lease(
            lease, cards_fn=fake_cards, set_profile_fn=fake_switch,
            default_name_fn=lambda d: "alsa_input.desk", sink_muted_fn=lambda s: False, log=fake_log,
        )
        assert rel["ok"] and rel["outcome"] == "restored" and not gpath.exists()
        assert profile_state["name"] == "a2dp-sink"
        assert release_lease(lease, cards_fn=fake_cards, set_profile_fn=fake_switch)["outcome"] == "already_released"

        # Borrow mode: card already in call mode -> no switch, no guard, release is a no-op.
        profile_state.update(name="headset-head-unit", index=65542, polls=5, switches=[])
        lease_b, err_b = acquire_lease(
            {"uniq": "00:11:22:33:44:55"}, generation=3,
            mic_busy_fn=lambda timeout=0.5: [],
            cards_fn=fake_cards, set_profile_fn=fake_switch,
            default_name_fn=lambda d: "alsa_input.desk", sink_muted_fn=lambda s: False,
            sleep_fn=lambda _: None, guard_file=gpath, log=fake_log,
        )
        assert lease_b is not None and err_b is None and lease_b.borrowed is True
        assert not gpath.exists() and profile_state["switches"] == []
        rel_b = release_lease(
            lease_b, cards_fn=fake_cards, set_profile_fn=fake_switch,
            default_name_fn=lambda d: "alsa_input.desk", sink_muted_fn=lambda s: False,
        )
        assert rel_b["outcome"] == "borrowed_noop" and profile_state["name"] == "headset-head-unit"

        # Cancellation during source poll restores stereo immediately and clears guard.
        profile_state.update(name="a2dp-sink", index=131076, polls=0, switches=[])
        cancel_ev = threading.Event()

        def cancel_on_sleep(_):
            cancel_ev.set()

        lease_c, err_c = acquire_lease(
            {"uniq": "00:11:22:33:44:55"}, generation=4, cancel_event=cancel_ev,
            mic_busy_fn=lambda timeout=0.5: [],
            cards_fn=fake_cards, set_profile_fn=fake_switch,
            default_name_fn=lambda d: "alsa_input.desk", sink_muted_fn=lambda s: False,
            sleep_fn=cancel_on_sleep, guard_file=gpath, log=fake_log,
        )
        assert lease_c is None and err_c == "cancelled"
        assert profile_state["name"] == "a2dp-sink" and not gpath.exists()

        # Failed restore keeps guard on disk; recover_headset respects live owner and active call, then restores.
        profile_state.update(name="a2dp-sink", index=131076, polls=0, switches=[], fail_restore=True)
        lease_f, _ = acquire_lease(
            {"uniq": "00:11:22:33:44:55"}, generation=5,
            mic_busy_fn=lambda timeout=0.5: [],
            cards_fn=fake_cards, set_profile_fn=fake_switch,
            default_name_fn=lambda d: "alsa_input.desk", sink_muted_fn=lambda s: False,
            sleep_fn=lambda _: None, guard_file=gpath,
        )
        assert lease_f is not None
        rel_f = release_lease(
            lease_f, cards_fn=fake_cards, set_profile_fn=fake_switch,
            default_name_fn=lambda d: "alsa_input.desk", sink_muted_fn=lambda s: False,
        )
        assert not rel_f["ok"] and rel_f["outcome"] == "restore_failed" and gpath.exists()

        # Live owner guard refusal (different PID still alive).
        rec = read_guard(gpath)
        rec["pid"] = 999999
        write_guard(rec, gpath)
        assert recover_headset(
            current_pid=12345, pid_alive_fn=lambda p: p == 999999,
            mic_busy_fn=lambda timeout=0.5: [], cards_fn=fake_cards, set_profile_fn=fake_switch, guard_file=gpath,
        )["outcome"] == "live_owner"
        assert gpath.exists()

        # Active call refusal during recovery.
        assert recover_headset(
            current_pid=12345, pid_alive_fn=lambda p: False,
            mic_busy_fn=lambda timeout=0.5: [{"name": "Meet"}], cards_fn=fake_cards, set_profile_fn=fake_switch, guard_file=gpath,
        )["outcome"] == "call_active"
        assert gpath.exists()

        # Successful crash recovery restores stereo and removes guard.
        profile_state["fail_restore"] = False
        rec_res = recover_headset(
            current_pid=12345, pid_alive_fn=lambda p: False,
            mic_busy_fn=lambda timeout=0.5: [], cards_fn=fake_cards, set_profile_fn=fake_switch, guard_file=gpath,
        )
        assert rec_res["ok"] and rec_res["outcome"] == "restored"
        assert profile_state["name"] == "a2dp-sink" and not gpath.exists()

    # 4. Output gate: independent FIFO ordering, alarm bypass, cancelled ID filter, stale generation, and 3s text-only drop.
    now_box = [100.0]
    gate = HeadsetOutputGate(timeout_s=3.0, settle_s=0.2, clock=lambda: now_box[0])
    gen = gate.arm(10)
    assert gate.enqueue({"id": 1, "text": "first"}) is True
    assert gate.enqueue({"id": 2, "text": "cancelled"}) is True
    assert gate.enqueue({"id": 3, "text": "third"}) is True
    assert gate.enqueue({"id": 4, "text": "alarm", "alarm": True}) is False  # Alarms bypass
    delivered = []
    assert gate.flush_ready(gen - 1, delivered.append, active_ids={1, 3}) == 0  # Stale timer ignored
    now_box[0] = 100.4
    assert gate.flush_ready(gen, delivered.append, active_ids={1, 3}) == 2
    assert [m["id"] for m in delivered] == [1, 3]

    # Timeout drops held items to text-only callback (never speaks on desk speakers).
    gen2 = gate.arm(11)
    assert gate.enqueue({"id": 5, "text": "late reply"}) is True
    now_box[0] = 103.5
    late_dropped = []
    assert gate.timeout_drop(gen2, late_dropped.extend) == 1
    assert [m["id"] for m in late_dropped] == [5] and not gate.active

    # Invalidation bumps generation so an in-flight timer cannot flush.
    gen3 = gate.arm(12)
    gate.enqueue({"id": 6, "text": "interrupted"})
    gate.invalidate("owner_cut")
    assert gate.flush_ready(gen3, delivered.append) == 0

    # 5. HeadsetEngine key routing, reply window, deferred grab while key down, SYN_DROPPED, and media nav.
    eng = HeadsetEngine(claim_mode="reply", reply_seconds=120, debounce_s=0.35)
    eng.note_connected(True)
    assert eng.desired_grab_action(10.0) is None
    eng.note_speech_started(10.0)
    assert eng.desired_grab_action(10.0) == "grab"
    eng.apply_grab_result(True)
    # Barge-in click during speech.
    act, reason, _ = eng.handle_key_event(KEY_PLAYPAUSE_CODE, 1, 10.5, is_speaking=True)
    assert (act, reason) == ("cut_and_start", "barge_in")
    # While key is still down, ungrab is deferred even after speech ends and window expires.
    eng.note_speech_ended(11.0)
    assert eng.desired_grab_action(200.0) is None
    # Key up releases down_codes; debounce blocks immediate duplicate press.
    assert eng.handle_key_event(KEY_PLAYPAUSE_CODE, 0, 10.6)[:2] == ("ignore", "key_up")
    assert eng.handle_key_event(KEY_PLAYPAUSE_CODE, 1, 10.7, is_headset_recording=True)[:2] == ("ignore", "debounced")
    assert eng.handle_key_event(KEY_PLAYPAUSE_CODE, 0, 10.75)[:2] == ("ignore", "key_up")
    # Valid second click stops recording (including KEY_STOPCD / KEY_MUTE while recording).
    assert eng.handle_key_event(KEY_PLAYPAUSE_CODE, 1, 11.2, is_headset_recording=True)[:2] == ("stop", "stop_recording")
    assert eng.handle_key_event(KEY_PLAYPAUSE_CODE, 0, 11.25)[:2] == ("ignore", "key_up")
    assert eng.handle_key_event(KEY_MUTE_CODE, 1, 12.0, is_headset_recording=True)[:2] == ("stop", "stop_recording")
    assert eng.handle_key_event(KEY_MUTE_CODE, 0, 12.05)[:2] == ("ignore", "key_up")
    # Next/previous track forward while grabbed.
    assert eng.handle_key_event(KEY_NEXTSONG_CODE, 1, 12.5)[:2] == ("media", "next")
    assert eng.handle_key_event(KEY_NEXTSONG_CODE, 0, 12.55)[:2] == ("ignore", "key_up")
    # Clicking while Rook is thinking barges in cleanly (just like keyboard talk keys),
    # and thinking_active keeps the headset grabbed even past reply_until.
    eng.note_thinking_active(True)
    assert eng.should_grab(250.0) is True
    assert eng.handle_key_event(KEY_PLAYPAUSE_CODE, 1, 250.0, is_busy_non_speaking=True)[:2] == ("start", "barge_in_thinking")
    assert eng.handle_key_event(KEY_PLAYPAUSE_CODE, 0, 250.05)[:2] == ("ignore", "key_up")
    eng.note_thinking_active(False)
    # SYN_DROPPED clears stuck down_codes so ungrab proceeds when window expires.
    eng.down_codes.add(KEY_PLAYCD_CODE)
    assert eng.desired_grab_action(200.0) is None
    eng.on_syn_dropped()
    assert eng.desired_grab_action(200.0) == "ungrab"
    eng.apply_grab_result(False)
    # Always mode grabs even outside reply window unless a call is active.
    eng.configure(claim_mode="always")
    assert eng.desired_grab_action(300.0) == "grab"
    eng.note_call_active(True)
    assert eng.should_grab(300.0) is False

    # 6. PipeWireInput partial-byte framing, on_first_audio, stop_accepting, and early EOF detection.
    pcm_raw = struct.pack("<6f", 0.1, 0.2, 0.3, 0.4, 0.5, 0.6)
    chunks = [pcm_raw[:3], pcm_raw[3:10], pcm_raw[10:24]]  # Unaligned splits across float32 boundary!

    class _FakeStdout:
        def __init__(self, pieces):
            self._pieces = list(pieces)

        def read(self, _n):
            return self._pieces.pop(0) if self._pieces else b""

        def close(self):
            pass

    class _FakeProc:
        def __init__(self, pieces, rc=0, err=b""):
            self.stdout = _FakeStdout(pieces)
            self.stderr = io.BytesIO(err)
            self._rc = rc

        def poll(self):
            return self._rc

        def wait(self, timeout=None):
            return self._rc

        def terminate(self):
            pass

        def kill(self):
            pass

    got_frames = []
    first_hits = []
    pwi = desk.PipeWireInput(
        "6077",
        lambda arr, frames, _t, _s: got_frames.append(frames),
        block_frames=4,
        on_first_audio=lambda: first_hits.append(1),
        popen=lambda *a, **kw: _FakeProc(chunks, rc=0),
    )
    pwi.start()
    pwi._reader.join(timeout=2.0)
    pwi.close()
    assert sum(got_frames) == 6 and first_hits == [1] and pwi.eof_error is None, (got_frames, first_hits, pwi.eof_error)

    # Early non-zero exit with zero frames reports eof_error cleanly.
    errors = []
    pwi_err = desk.PipeWireInput(
        "6077",
        lambda *a: None,
        on_error=errors.append,
        popen=lambda *a, **kw: _FakeProc([], rc=1, err=b"no target node\n"),
    )
    pwi_err.start()
    pwi_err._reader.join(timeout=2.0)
    pwi_err.close()
    assert pwi_err.eof_error and "no target node" in pwi_err.eof_error and len(errors) == 1

    # Truncated trailing bytes at unexpected EOF reports eof_error.
    pwi_trunc = desk.PipeWireInput(
        "6077",
        lambda *a: None,
        popen=lambda *a, **kw: _FakeProc([b"\x00\x01\x02"], rc=0),
    )
    pwi_trunc.start()
    pwi_trunc._reader.join(timeout=2.0)
    pwi_trunc.close()
    assert pwi_trunc.eof_error and "truncated" in pwi_trunc.eof_error

    print("Headset engine: all checks passed.")


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        desk.refuse_real_state()
        check()
