"""Headset plugin relay command: status, devices, test, and offline crash recovery."""
import sys
import time

import desk
import headset
import plugin_loader
import settings

HELP = "  relay.py headset <status|devices|test|recover>  Inspect, test, or recover Bluetooth headset click-to-talk"


def _format_card(card):
    active = (card.get("active_profile") or {}).get("name") or "unknown"
    call_prof = desk.select_call_profile(card.get("profiles"))
    call_name = call_prof["name"] if call_prof else "none"
    sources = len(card.get("sources") or ())
    sinks = len(card.get("sinks") or ())
    return (f"{card.get('description') or card.get('name')} "
            f"(id {card.get('device_id')}, active {active}, call {call_name}, "
            f"sources {sources}, sinks {sinks})")


def _cmd_status():
    saved, _ = settings.read_settings()
    active = plugin_loader.is_active("headset")
    claim, claim_src = settings.headset_claim_in_force(saved)
    reply_s, reply_src = settings.headset_reply_seconds_in_force(saved)
    dev_pref, dev_src = settings.headset_device_in_force(saved)
    print(f"Headset plugin: {'on' if active else 'off'}")
    print(f"headset_claim: {claim} ({claim_src})")
    print(f"headset_reply_seconds: {reply_s} ({reply_src})")
    print(f"headset_device: {dev_pref} ({dev_src})")
    guard = headset.read_guard()
    if guard:
        print(f"Crash guard: active (pid {guard.get('pid')}, card {guard.get('card_description') or guard.get('card_name')}, saved profile {guard.get('saved_profile')})")
    else:
        print("Crash guard: none")
    if not desk.IS_LINUX:
        print("Platform: non-Linux (Phase 1 headset click-to-talk runs on Linux PipeWire only)")
        return 0
    default_in = desk.default_audio_name("input") or "unknown"
    default_out = desk.default_audio_name("output") or "unknown"
    print(f"Default source: {default_in}")
    print(f"Default sink: {default_out}")
    evdevs = headset.headset_evdev_devices()
    cards = desk.bluez_cards()
    print(f"Bluetooth button devices: {len(evdevs)}")
    for ev in evdevs:
        keys = ", ".join(ev.get("keys") or ())
        print(f"  {ev['path']}: {ev['name']} ({keys})")
    if cards is None:
        print("PipeWire BlueZ5 cards: unavailable (pw-dump failed)")
    else:
        print(f"PipeWire BlueZ5 cards: {len(cards)}")
        for card in cards:
            print(f"  {_format_card(card)}")
    return 0


def _cmd_devices():
    if not desk.IS_LINUX:
        print("Headset device inspection is supported on Linux PipeWire only.")
        return 1
    saved, _ = settings.read_settings()
    dev_pref = settings.headset_device_in_force(saved)[0]
    evdevs = headset.headset_evdev_devices()
    cards = desk.bluez_cards()
    if not evdevs:
        print("No Bluetooth headset button devices found under /dev/input/event*.")
    else:
        print("Bluetooth headset button devices:")
        for ev in evdevs:
            matched, why = desk.match_headset_card(ev, cards or [], dev_pref)
            pair = f"matches {matched.get('description')} via {why}" if matched else f"no match ({why})"
            print(f"  {ev['path']}: {ev['name']} -> {pair}")
    if cards is None:
        print("Could not read PipeWire BlueZ5 cards from pw-dump.")
        return 1
    if not cards:
        print("No PipeWire BlueZ5 headset cards connected.")
    else:
        print("PipeWire BlueZ5 cards:")
        for card in cards:
            print(f"  {_format_card(card)}")
    return 0


def _cmd_recover():
    if not desk.IS_LINUX:
        print("No headset recovery needed on this platform.")
        return 0
    result = headset.recover_headset()
    outcome = result.get("outcome")
    messages = {
        "no_guard": "No active headset recovery guard found.",
        "live_owner": f"Headset guard belongs to running pid {result.get('guard_pid')}. Left untouched.",
        "card_gone": "Headset is disconnected. Cleared stale recovery guard.",
        "already_restored": f"Headset {result.get('card') or ''} is already on {result.get('saved_profile')}. Cleared guard.",
        "restored": f"Restored headset {result.get('card') or ''} back to {result.get('saved_profile')}.",
        "call_active": "Another app is using the microphone. Skipped headset recovery.",
        "mic_probe_unknown": "Could not verify whether a call is active. Skipped headset recovery.",
        "pw_dump_failed": "Could not query PipeWire via pw-dump. Kept recovery guard.",
        "saved_profile_missing": "Saved stereo profile is not listed on the headset card. Kept recovery guard.",
        "restore_failed": f"Could not restore headset profile: {result.get('error') or 'unknown error'}.",
    }
    print(messages.get(outcome, f"Headset recovery result: {outcome}"))
    return 0 if result.get("ok") else 1


def _cmd_test():
    if not desk.IS_LINUX:
        print("Headset self-test is supported on Linux PipeWire only.")
        return 1
    saved, _ = settings.read_settings()
    dev_pref = settings.headset_device_in_force(saved)[0]
    evdevs = headset.headset_evdev_devices()
    ev_info = evdevs[0] if evdevs else {}
    before_in = desk.default_audio_name("input")
    print("Acquiring temporary headset mic lease...")
    lease, reason = headset.acquire_lease(ev_info, dev_pref, generation=1)
    if lease is None:
        print(f"Headset test stopped before switching: {reason}.")
        return 1
    frames = [0]
    stream = None
    try:
        stream = desk.PipeWireInput(
            lease.source_target,
            lambda _arr, n, _t, _s: frames.__setitem__(0, frames[0] + n),
            block_frames=320,
        )
        stream.start()
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline and frames[0] < 4800 and stream.eof_error is None:
            time.sleep(0.05)
        stream.stop_accepting()
    finally:
        if stream is not None:
            stream.close()
        rel = headset.release_lease(lease)
    after_in = desk.default_audio_name("input")
    print(f"Card: {lease.card_description} ({lease.call_profile} -> {lease.saved_profile})")
    print(f"Audio frames received: {frames[0]} (error: {stream.eof_error or 'none'})")
    print(f"Restore outcome: {rel.get('outcome')}")
    print(f"Default source unchanged: {before_in == after_in} ({after_in})")
    ok = frames[0] > 0 and rel.get("ok") and (before_in == after_in)
    print("Headset test passed." if ok else "Headset test failed.")
    return 0 if ok else 1


def run_headset(argv):
    sub = argv[0].strip().lower() if argv else "status"
    if sub == "status":
        rc = _cmd_status()
    elif sub == "devices":
        rc = _cmd_devices()
    elif sub == "recover":
        rc = _cmd_recover()
    elif sub == "test":
        rc = _cmd_test()
    else:
        print("Usage: relay.py headset <status|devices|test|recover>", file=sys.stderr)
        sys.exit(2)
    if rc:
        sys.exit(rc)


COMMANDS = {"headset": run_headset}
