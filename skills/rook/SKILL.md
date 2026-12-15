---
name: rook
description: "How Rook works, where Rook keeps files, and how to check or change Rook's settings, modes, voice, hotkeys, main agent, personality, and updates. Load only when ⟦owner⟧ asks how Rook works, asks where Rook stores something, or asks to check, change, compare, or revert a Rook setting or mode. Trigger examples: \"how do you work\", \"where do you keep my timers\", \"switch to peek mode\", \"open panel\", \"change my quick-type hotkey\", \"change your voice\", \"talk slower\", \"mute yourself\", \"use Gemini\", \"which model are you on\", \"be more friendly\", or \"install the update\". Skip for normal coding, delegation, or general questions. Changes to Rook's code, prompt, or look go to a build thread without this skill."
allowed-tools: Bash(⟦python⟧ ${CLAUDE_SKILL_DIR}/../../desktop/relay.py peek *), Bash(⟦python⟧ ${CLAUDE_SKILL_DIR}/../../desktop/relay.py quick-type*), Bash(⟦python⟧ ${CLAUDE_SKILL_DIR}/../../desktop/relay.py panel *), Bash(⟦python⟧ ${CLAUDE_SKILL_DIR}/../../desktop/relay.py get*), Bash(⟦python⟧ ${CLAUDE_SKILL_DIR}/../../desktop/relay.py voices*), Bash(⟦python⟧ ${CLAUDE_SKILL_DIR}/../../desktop/relay.py fonts*), Bash(⟦python⟧ ${CLAUDE_SKILL_DIR}/../../desktop/relay.py dusts*), Bash(⟦python⟧ ${CLAUDE_SKILL_DIR}/../../desktop/relay.py screens*), Bash(⟦python⟧ ${CLAUDE_SKILL_DIR}/../../desktop/relay.py set *), Bash(⟦python⟧ ${CLAUDE_SKILL_DIR}/../../desktop/relay.py agent use *), Bash(⟦python⟧ ${CLAUDE_SKILL_DIR}/../../desktop/relay.py pronounce *), Bash(⟦python⟧ ${CLAUDE_SKILL_DIR}/../../desktop/relay.py update --install), Read(~/.config/rook/personality.md), Edit(~/.config/rook/personality.md)
---

# Rook

Answer everyday questions about how Rook works from the quick reference below before searching source files. For any settings change, mode switch, personality edit, or architecture question, read the matching reference file first.

## Quick reference

- **Speech controls.** Tapping the talk key with nothing said silences Rook's voice while the running turn keeps going. Saying "stop" or "cancel", or clicking Stop, cancels the running turn.
- **Live config.** Run `⟦python⟧ ${CLAUDE_SKILL_DIR}/../../desktop/relay.py get` to inspect every setting, its value, and where it comes from, including saved versus active values.
- **Modes and keys.** Priority order is Companion Screen, then Panel, then Peek Mode, then Overlay. Quick-Type defaults to `Alt+Space` on Linux and `Command+Space` on macOS, and `relay.py quick-type` toggles it directly. Default talk keys are `RightCtrl` on Linux and `RightAlt` (Right Option) on macOS, which stay distinct from ⟦owner⟧'s active binding in `relay.py get talk_keys`.
- **Voices.** The local CPU small voice ships 37 English voices. The GPU medium voice ships 9 voices: warm and conversational (`sound-engineer`, `fireside-alto`, `ember`, `coffee-desk`), calm and focused (`late-night-architect`, `quiet-pilot`, `coastal-calm`), and dry or distinctive (`lone-star`, `soft-synth`). Run `relay.py voices` for the live catalog.
- **Change timing.** Immediate: voice, speed, volume, expressiveness, mute, call hold, font, light dust, Panel, Peek, Overlay, Quick-Type hotkey, talk keys, side keys, companion screen, flights view, planet colors, and loopback pairing. Next turn or listen window: `listen_after`, `smart_turn`, `smart_turn_threshold`, `recording_minutes`, `side_chat`, live `speak_thoughts`, and `relay.py agent use`. Next start: `agent` via `set`, `agent_effort`, `permission_mode`, names, `orchestrator`, `recogniser_model`, `memory` prompt lines, and `relay.py update --install`.
- **Routing.** Settings, modes, voice, hotkeys, personality, and updates stay in this skill. New skills go to the rook:extend skill. Coding, research, and work for another thread go to the rook:delegate skill. Changes to Rook's code, prompt, or look go to a build thread. Never edit or restart yourself.
- **Source policy.** Answer stable documented behavior from this skill instead of grepping `desktop/rook.py`. Check live state with `relay.py get` for current config. Inspect source code only when behavior is unclear or may have changed.

## References

- **Settings, modes, voices, hotkeys, personality, and updates:** read [references/settings.md](references/settings.md) before changing or reverting any setting, mode, or `~/.config/rook/personality.md`.
- **Internals and file layout:** read [references/architecture.md](references/architecture.md) when ⟦owner⟧ asks how Rook works inside, how the prompt is built, where code, config, state, data, or runtime files live, or which file owns a feature.
