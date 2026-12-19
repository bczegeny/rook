---
name: headset
description: Set up, adjust, and troubleshoot Bluetooth headset click-to-talk on Linux PipeWire. Use when ⟦owner⟧ asks to "set up my AirPods button", "turn on headset click to talk", "change headset reply window", or fix a stuck headset mic profile.
---

# Bluetooth Headset Click-to-Talk

This optional plugin lets ⟦owner⟧ click a Bluetooth headset button such as AirPods to talk to Rook from away from the desk, without changing the computer's default desk microphone.

## Turn it on or off

- Enable: `⟦python⟧ desktop/relay.py plugin enable headset`
- Disable: `⟦python⟧ desktop/relay.py plugin disable headset`
- Restart Rook after enabling or disabling the plugin so the headset button reader starts or stops.

## How it works

1. While Rook is speaking aloud, thinking, or during the reply window right after Rook finishes speaking, clicking the headset button starts listening through the headset microphone (and lets ⟦owner⟧ barge in to steer a running turn just like a keyboard talk key).
2. Rook temporarily switches only that Bluetooth headset card into call mode (`save: false`), waits briefly for the headset audio path to open, plays a short start chime in the headset, and records straight from that headset's PipeWire source node. The OS default desk microphone never changes.
3. Recording finishes automatically after ⟦owner⟧ finishes speaking (using Smart Turn with trailing-clause checks after a 1.6-second quiet pause when installed, or a patient 6-second quiet pause fallback so mid-thought pauses stay uninterrupted), on a second button click for headsets that send AVRCP in call mode, or when ⟦owner⟧ taps any keyboard talk key (or presses Escape to cancel). Rook plays an end chime and immediately restores stereo playback before answering.
4. Outside the reply window (in default `reply` mode), Rook releases the headset button so normal music play and pause keep working.

## Settings

These apply right away while Rook is running:

- `headset_claim`: `reply` (default: claim the button during speech and the reply window) or `always` (claim the button whenever the headset is connected and no call is active).
- `headset_reply_seconds`: 15 to 600 seconds (default 120). How long the reply window stays open after Rook finishes speaking.
- `headset_device`: `auto` (default: match the headset that sent the click) or a specific headset name when more than one Bluetooth headset is connected.

## Diagnostics and recovery

- Check status: `⟦python⟧ desktop/relay.py headset status`
- Inspect connected headsets and matching: `⟦python⟧ desktop/relay.py headset devices`
- Run a quick non-destructive mic lease and restore test: `⟦python⟧ desktop/relay.py headset test`
- Restore a stuck headset profile after a crash: `⟦python⟧ desktop/relay.py headset recover`
