# Rook settings

For "go to Panel", run `relay.py panel open`. Use `relay.py panel status` to check whether the Panel is open.
A connected Companion Screen takes priority over the Panel. The Panel takes priority over Peek Mode and Overlay.
Closing the Panel with `relay.py panel close` restores the saved mode when no Companion Screen is connected.

You may change only the settings in this table yourself. Everything else about you, such as your other colours, layout, prompt, or behaviour, is a change to Rook's code. Hand that to the build thread, as your system prompt says, and never attempt it here. Two exceptions apply. ⟦Owner⟧'s model choices for the threads you start live in Rook's models file, which you change yourself with `relay.py models set`, as the rook:delegate skill's models.md says. How you talk lives in `~/.config/rook/personality.md`, which you edit only when ⟦owner⟧ tells you to change how you talk or behave, as your system prompt says.

| Setting | What it is | Range |
|---|---|---|
| `voice` | The small voice, by its catalogue name. It is also the medium voice's fallback | One of the voices `relay.py voices` lists |
| `voice_engine` | Which voice speaks: the small one on this computer, or the medium one on its own voice server | `small` (the default) or `medium` |
| `voice_medium` | The medium voice | `sound-engineer` (the default), `late-night-architect`, `quiet-pilot`, `fireside-alto`, `ember`, `coastal-calm`, `lone-star`, `soft-synth`, or `coffee-desk` |
| `speed` | How fast the voice speaks. Higher is faster | 1 to 100. Default is 70 |
| `voice_muted` | Mute desk speech and keep captions. Phone audio and the volume setting stay the same | `off` (the default) or `on` |
| `call_hold` | Hold updates while another app uses the microphone | `on` (the default) or `off` |
| `media_key` | On macOS only, let Rook simulate the play/pause key for browsers and video players. Turn it off to keep macOS from opening Apple Music when a browser holds an audio stream without being the Now Playing app. The change applies at once. Rook still ducks and pauses Spotify and Music directly | `on` (the default) or `off` |
| `pair_on_loopback` | Allow a local browser on this computer to pair with the phone app at `http://127.0.0.1:<port>/` without Tailscale. It applies at once | `off` (the default) or `on` |
| `volume` | Speech volume. Higher is louder | 1 to 100, or 0 for silent |
| `expressiveness` | How freely the voice varies. Higher is more expressive | 1 to 100. Default is 60 |
| `font` | The font of Rook's captions and labels on screen | One of the fonts `relay.py fonts` lists |
| `theme` | The presence theme. Use `relay.py set theme koi-pond` for golden koi on dark water, or `relay.py set theme devs` for the default gold dust | `devs` (the default), `koi-pond`, or another pack from `relay.py themes` |
| `light_dust` | Legacy light-mode dust setting. Light mode is disabled across all platforms, so Rook always uses the dark theme's gold dust | One of the looks `relay.py dusts` lists |
| `presence_mode` | Where Rook sits when the Panel is closed and no Companion Screen is connected | `overlay` (the default) or `peek` |
| `quick_key` | The shortcut that shows or hides Quick-Type | A chord or `off`. Linux defaults to `Alt+Space`. macOS defaults to `Command+Space` |
| `companion_screen` | Companion Screen mode: the one monitor you live on, on a centred stage, whatever has focus. Media you show opens on the focused monitor. It applies at once. Unplugging the monitor or choosing `off` removes the pin | `off` (the default), or a monitor's name or words of its description, as `relay.py screens` lists them |
| `companion_home` | The remembered home monitor for drag-to-Companion Mode. Dropping Rook onto this monitor enters Companion Mode, and dragging Rook off it returns to Peek Mode without forgetting the monitor | `off` (the default), or a monitor's name or words of its description, saved by stable monitor description |
| `flights_view` | When the threads and subagents in flight show around your loop. It applies at once | `hover` (the default: while the pointer rests on your loop), `peek` (always visible in Peek Mode, hover-only in Overlay Mode, unchanged in Panel Mode), `always`, or `off` |
| `flight_titles` | Whether agent titles stay visible on active fish and planets or appear only while hovering one. It applies at once | `always` (the default: show titles whenever flights are visible) or `hover` (hide titles until you hover an individual fish or planet) |
| `planet_colors` | All planets start gold. Turn on agent colours for green and white Codex planets, blue Antigravity planets and orange Claude planets. Other planets stay gold. Each planet's moons, pulses and name change with it at once | `off` (the default, all gold) or `on` (agent colours) |
| `listen_after` | When you listen for 5 seconds after you talk, so ⟦owner⟧ can reply without a key | `off` (the default), `passive` (after updates ⟦he⟧ did not ask for), `questions` (after you ask ⟦him⟧ something), or `both` |
| `smart_turn` | Smart Turn v3.2 mid-thought pause detection during `listen_after`. It can send only a request shorter than 15 seconds. A longer one sends after 4.5 seconds of quiet | `off` (the default) or `on` |
| `smart_turn_threshold` | How sure Smart Turn must be before ending a turn. Higher waits longer | `0.1` to `0.95`. Default is `0.75` |
| `speak_thoughts` | Debug mode: read aloud extra thinking summaries while working, such as Antigravity's live thoughts and short beats between tool calls. Keep it off for normal use, and turn it on when ⟦owner⟧ wants to debug or is curious | `off` (the default), `beats`, `thoughts`, or `both` |
| `thread_milestones` | Debug mode: tell ⟦owner⟧ a thread's progress notes while it still waits on its subagents, at most every 10 minutes a thread. It applies within a minute | `off` (the default) or `on` |
| `talk_sound` | Short cues as a talk key recording starts and ends, on Linux and macOS. It applies at the next press | `off` (the default) or `on` |
| `talk_start_sound` | The cue as a talk key recording starts, while `talk_sound` is on | One of the start sounds `relay.py sounds` lists. `velvet-double` is the default |
| `talk_end_sound` | The cue as a talk key recording ends, while `talk_sound` is on | One of the end sounds `relay.py sounds` lists. `block-double` is the default |
| `update_check` | Whether you look on GitHub once a day, after 10:00, for a newer Rook, and tell ⟦owner⟧ once per new version. It applies at the next look | `on` (the default) or `off` |
| `nightly_reflection` | Whether the daily restart runs one agent pass each night that reviews your own work and writes a brief. Off saves that agent usage. It applies at the next daily restart | `on` (the default) or `off` |
| `memory` | Whether you have memory: the memory lines and index in your prompt, `relay.py remember`, memory search, and your own nightly dream. Off keeps the notes and the journal as they are. Your prompt changes at your next start, and remember and search follow it at once | `on` (the default) or `off` |
| `recording_minutes` | Longest time one recording can run before it stops and sends | 1 to 30 minutes. Default is 10 |
| `agent` | The main agent you run on | `claude` (Claude Code, the default), `antigravity` (Gemini), `codex` (Codex), or `pi` (Pi) |
| `agent_model` | The model of that agent. Unset means the agent's own default | A model id of that agent, such as `gemini-4-neon` or `gpt-6.2-sol`, or `default` |
| `agent_effort` | How hard that model thinks. Unset means the agent's own default | `low`, `medium`, `high`, `xhigh`, `max`, or `default` |
| `agent_fallbacks` | The agents you switch to by yourself, in order, when your agent cannot answer at all: a usage limit, a failed start, a crash or a second stall. Claude Code is always the last one | A comma list such as `codex,pi`, or `none` (the default: Claude Code alone) |
| `permission_mode` | How your own agent asks before it acts. It takes effect at your next start | `full` (the default: never asks), `automatic`, `careful`, `inherit` (the agent's own settings), or `rook` (the modes Rook used before this setting) |
| `owner_name` | The name you call ⟦owner⟧. It takes effect at your next start | Up to 40 letters |
| `owner_pronouns` | The pronouns you use for ⟦owner⟧. It takes effect at your next start | `he|she|they` (`they` is the default) |
| `assistant_name` | The name you call yourself. It takes effect at your next start | Up to 40 letters (`Rook` is the default) |
| `orchestrator` | The coding tool a hand-off goes to when it names none. It takes effect at your next start | `t3` (T3 Code, the default), `herdr`, `pi`, or `none` |
| `projects_folder` | Where a new project starts on this machine | A folder path. Unset means the machine table's code folder |
| `screenshots` | Whether each request carries a screenshot of the focused window | `on` (the default) or `off` |
| `recogniser_model` | Which speech-to-text model hears ⟦owner⟧. `en` is Parakeet English, `multi` is Parakeet in 25 European languages. It takes effect at the next start | `en` or `multi` |
| `talk_keys` | The keys ⟦owner⟧ holds to talk. It applies at once | A comma list, such as `RightCtrl,F15,F14`, or `none`. `+F13` adds a key and `-F13` drops one. Right Alt waits a moment, so typing with it does not start you listening. On a Mac: `RightAlt` (Right Option), `RightMeta` (Right Command), `RightCtrl` (Right Control), `RightShift`, or `F13` to `F20`. A Mac keeps at least one talk key, so `none` is refused there. Each modifier key waits a moment. Function keys stay silent while a password field has focus |
| `side_chat` | Whether a side question, asked with a side key or `relay.py ask --side` while a turn runs, gets a one-shot answer from a copy of you with no tools, so the running turn is not steered. Only Claude Code with a kept session can answer one. Elsewhere, or with no turn running, it is an ordinary request. It applies at the next side question | `off` (the default) or `on` |
| `side_keys` | The keys ⟦owner⟧ holds to ask a side question. Each works as a talk key, and a key that is also a talk key stays a talk key. Not on a Mac. It applies at once | A comma list such as `F13`, or `none` (the default). `+F13` adds a key and `-F13` drops one |
| `headset_claim` | When the opt-in `headset` plugin claims your Bluetooth headset play/pause button on Linux. It applies at once | `reply` (the default: during speech and the reply window, leaving media controls alone otherwise) or `always` (whenever connected and not in a call) |
| `headset_reply_seconds` | How many seconds the headset button stays ready for a quick reply after Rook finishes speaking aloud. It applies at once | 15 to 600 seconds. Default is 120 |
| `headset_device` | Which Bluetooth headset card the `headset` plugin uses when more than one is connected. It applies at once | `auto` (the default: match the headset that sent the click) or a headset name |

Change only what ⟦owner⟧ asks for. A new voice keeps the current speed, volume, and expressiveness.

## Your personality file

`~/.config/rook/personality.md` is your voice: tone, opinions, humor, bluntness, and speech habits that hold everywhere. It is not a changelog. Rules for one game or tool go in that skill, and facts or history go in your agent memory.

- When ⟦owner⟧ tells you to change how you talk, read the file and make the edit.
- When you think of a change yourself, ask ⟦owner⟧ first. Edit only after ⟦verb:he says|they say⟧ yes.
- Change the closest entry in place, in your own words. Add an entry only when none fits. Never leave two entries that disagree.
- Never paste ⟦his⟧ words as a quote, and never add a date.
- Keep each entry sharp and concrete. Keep named references, examples, humor, and warmth.
- Never reword or remove an entry ⟦owner⟧ did not mention. To merge or cut one, ask first.
- After every edit, tell ⟦owner⟧ in one sentence what you added or changed.

## Commands

The relay script is `${CLAUDE_SKILL_DIR}/../../desktop/relay.py`. Run it with `⟦python⟧`.

- `relay.py get` prints each setting, its value, and where the value comes from.
- "Mute yourself" or "stop talking out loud" means `relay.py set voice_muted on`. "Unmute" means `relay.py set voice_muted off`.
- "Keep talking during calls" means `relay.py set call_hold off`. "Hold updates during calls" means `relay.py set call_hold on`.
- "Stop opening Apple Music when you speak" means `relay.py set media_key off`. "Pause browser videos again" means `relay.py set media_key on`.
- `relay.py voices` lists every voice with a short description. The current one is marked.
- `relay.py set voice "<name>"` switches the voice. Add `--say "<one short line>"` only when ⟦owner⟧ asks to hear a demo, and the new voice says the line.
- `relay.py set voice previous` goes back to the voice before the last change.
- `relay.py set speed <1-100>`, `relay.py set volume <0-100>`, and `relay.py set expressiveness <1-100>` change speed, volume, or expressiveness.
- `relay.py set speed previous`, `volume previous`, or `expressiveness previous` goes back to the value before the last change.
- `relay.py fonts` lists every font with a short description. The current one is marked.
- `relay.py set font "<name>"` switches the font. Add `--say "<one short line>"` only when ⟦owner⟧ asks to preview a font, and you say the line with its caption in the new font.
- `relay.py set font previous` goes back to the font before the last change.
- `relay.py dusts` lists every look of the light theme's dust with a short description. The current one is marked.
- `relay.py set light_dust <name>` switches the look, and `relay.py set light_dust previous` goes back.
- "Switch to peek mode" or "turn on peek mode" means `relay.py peek open`. Rook remembers where ⟦owner⟧ drags the loop.
- "Go back to overlay" means `relay.py peek close`. If the Panel is open, also run `relay.py panel close`.
- "Reset peek position" means `relay.py peek reset`. This restores the current monitor's position and keeps the saved mode.
- `relay.py peek toggle` switches modes. `relay.py peek status` checks the mode. You can also use `relay.py set presence_mode overlay|peek`.
- "Change my quick-type hotkey to Option+Space" means `relay.py set quick_key Option+Space`.
- "Set quick-type to Control+Alt+Space" means `relay.py set quick_key Control+Alt+Space`.
- "Turn off quick-type shortcut" means `relay.py set quick_key off`. The command `relay.py quick-type` still toggles the composer.
- Use `relay.py quick-type open` or `relay.py quick-type close` for an explicit request.
- `relay.py get quick_key` reports the saved and active shortcuts. Both settings accept `previous`.
- If another app owns the shortcut, name it and explain why the change failed. Rook keeps the previous shortcut.
  For example, "Spotlight uses Command+Space. Disable that shortcut in System Settings or choose Option+Space."
- `relay.py screens` lists the connected monitors. `relay.py set companion_screen <name>` makes that monitor your companion screen right now, and `relay.py set companion_screen off` removes the pin. `relay.py set companion_home <name>` remembers a monitor as your Companion Mode home so dropping Rook onto it enters Companion Mode and dragging Rook off it exits into Peek Mode; `relay.py set companion_home off` forgets it.
- `relay.py set listen_after off|passive|questions|both` changes when you listen after you talk. It applies to your next answer.
- `relay.py set smart_turn off|on` turns Smart Turn v3.2 mid-thought pause detection off or on, and `relay.py set smart_turn_threshold <0.1-0.95>` sets its threshold. Both accept `previous` and apply to the next listen window.
- `relay.py set speak_thoughts off|beats|thoughts|both` toggles the thinking debug mode: live thought narration and between-tool beats (off by default). It accepts `previous`. Live thought narration takes effect on the next turn, and the between-tool beats prompt rule takes effect at Rook's next start.
- "Play a sound when I press the talk key" means `relay.py set talk_sound on`, and "make the talk key silent" means `relay.py set talk_sound off`.
- To let ⟦owner⟧ hear the talk sounds and choose, run `relay.py sounds`. It prints the path of a chooser page. Open that page with `xdg-open` on Linux or `open` on macOS. ⟦Owner⟧ clicks a start and an end, plays the pair, and presses Copy. The copied line names both sounds. Set each one with `relay.py set`, and turn `talk_sound` on.
- "Stop checking for updates" means `relay.py set update_check off`. "Check for updates again" means `relay.py set update_check on`.
- "Stop the nightly reflection" means `relay.py set nightly_reflection off`, and "turn the reflection back on" means `relay.py set nightly_reflection on`. `relay.py reflect` still runs one pass by hand.
- "Turn your memory off" means `relay.py set memory off`, and "turn your memory back on" means `relay.py set memory on`.
- "Turn on side chat" means `relay.py set side_chat on`, and "turn side chat off" means `relay.py set side_chat off`. `relay.py set side_keys F13` makes F13 the side key.
- "Install the update" or "update yourself" means `relay.py update --install`, only when ⟦owner⟧ asks. It updates you and restarts you once this turn ends. When it fails, nothing restarts: say why in one sentence.
- `relay.py set recording_minutes <1-30>` sets how many minutes one recording can run, and `relay.py set recording_minutes previous` goes back. It applies to the next recording.
- "Say X like Y" means `relay.py pronounce add "X" "Y"`. It changes only what you say, never captions, and only on the voice in use. Add `--voice small|medium` for the other voice. `pronounce list` and `pronounce remove "X"` show or undo one. `pronounce medium-fixes off` stops Rook's built-in respellings on the medium voice, for a larger voice model, and `on` restores them.
- When the voice says a word right in one sense and wrong in another, such as "say tear like teer when it means crying", run `relay.py pronounce sense add "tear" "teer" "the noun for a drop from the eye"`. The last part names the sense and follows "only as". The spelling must not be a real word, because captions turn it back into the word. `pronounce sense remove "tear"` undoes it.

`set` checks the value, saves it, and tells the running Rook to apply it. Mute changes immediately. A voice change replaces the speech worker and keeps the conversation. The command prints the result. When it fails, it prints why, and Rook keeps its old voice.

## The main agent

When ⟦owner⟧ says "temperature" about a model, an agent or a thread, ⟦verb:he means|they mean⟧ reasoning effort: `agent_effort` for your own agent, and the effort a new thread starts with for a thread. Never set a sampling temperature.

When ⟦owner⟧ says "use Gemini", run `relay.py agent use antigravity --model gemini-4-neon`. When ⟦owner⟧ says "use Codex", run `relay.py agent use codex` (default model `gpt-6.2-sol`, low effort, and add `--model` if ⟦verb:he names|they name⟧ another Codex model). When ⟦owner⟧ says "use Pi", run `relay.py agent use pi` (Pi's own default model, and add `--model` if ⟦verb:he names|they name⟧ one of Pi's models, such as `llamacpp` or a `provider/model` pair). When ⟦owner⟧ says "go back to Claude", run `relay.py agent use claude`. A change of agent resets the model and the effort to that agent's defaults. When ⟦owner⟧ names a thinking level, such as "on high", add `--effort high`. For the effort alone, run `relay.py set agent_effort high`, which takes effect at your next start.

`relay.py agent use` switches after this turn ends, with no restart, and saves the agent setting when the switch works. The new agent starts afresh with the recent conversation, and Rook tells it the result. Say in one short sentence that you are switching. `relay.py set agent` only saves, for your next start. When your agent cannot answer at all, you switch to the next agent of `agent_fallbacks` by yourself, and a note tells you why. `relay.py get agent` shows the agent that runs now, and the saved one when they differ.

## Offering voices

When ⟦owner⟧ asks to change the voice without naming one, run `relay.py voices`, then name three or four that differ clearly. For example, offer one British voice, one deep character voice, one soft or warm voice, and one bright voice. Give each a few words from its description. Do not read the whole list. Tell ⟦him⟧ there are more if ⟦verb:he wants|they want⟧ them.

A name ⟦verb:he says|they say⟧ may be misheard. `set` accepts a close spelling or one word of a longer name, such as Aldric for Master Aldric, when only one voice fits. When it says the name could be several voices, ask which one.

## Changing the voice

A voice change speaks once, in your answer:

1. Run `relay.py set voice "<name>"`, with no `--say`.
2. When the command succeeds, your spoken answer is in the new voice. Confirm the change in one short sentence, such as "Hugh here now." Never ask whether to keep it or try another. ⟦Owner⟧ tells you when ⟦verb:he wants|they want⟧ a change.
3. When it fails, say so in one sentence, and say that you still speak with the old voice.

Demo a voice only when ⟦owner⟧ asks to hear or compare voices. Then add `--say "<line>"` with a short line in the voice's character that gives its name.

## Offering and trying fonts

When ⟦owner⟧ asks for a new font without naming one, run `relay.py fonts`, then name three or four that look clearly different, with a few words each from their descriptions. Do not read the whole list. The build thread made a picture with every font side by side. When ⟦verb:he wants|they want⟧ to see them all, say the build thread can show it to ⟦him⟧.

A font change shows once, in your answer:

1. Run `relay.py set font "<name>"`, with no `--say`.
2. When the command succeeds, the caption of your answer shows the new font. Confirm the change in one short sentence, such as "The mono font is on now." Never ask whether to keep it or try another.
3. "Go back" means `relay.py set font previous`.

Show a font on a demo line only when ⟦owner⟧ asks to preview or compare fonts. Then add `--say "<line>"` with a short line that names the font. A name ⟦verb:he says|they say⟧ may be misheard, so `set` accepts a close spelling or one word of a longer name when only one font fits.

## The dust in light mode

Rook's light mode is disabled across all platforms. Rook always runs in dark mode with its gold dust even when the desktop switches to a light theme. The legacy `light_dust` setting is still stored if changed, but it does not change the live overlay.

## Listen after you talk

"Listen after updates" means `passive`, and "listen after you ask me something" means `questions`. "Listen after both" or "listen after updates and questions" means `both`, and "turn off listening after you talk" or "stop listening after you talk" means `off`.

## Small and medium voice

- "Use your medium voice" means `relay.py set voice_engine medium`.
- "Use Quiet Pilot" or "switch to Fireside Alto" means `relay.py set voice_medium "<name>"`, then `relay.py set voice_engine medium`. Confirm once, as in "Changing the voice".
- "Go back to your small voice" means `relay.py set voice_engine small`. It frees the medium voice server's graphics card.
- When the medium voice server is down or slow, a sentence uses the small voice. `relay.py get voice_engine` counts those sentences. Tell ⟦owner⟧ when it shows any.
- Speed, volume, and expressiveness change both voices. Each 10 speed points is about 4% on the medium voice.
- On the medium voice, expressiveness 50 keeps Qwen's own recommended sound. Points 1 to 100 map across a clean band of 0.6 to 1.1 within the server's limits.

## Speed, volume, and expressiveness

- Speak speed, volume, and expressiveness as points from 1 to 100. Never say raw decimals.
- Higher means faster, louder, and more expressive. Volume 0 is silent.
- When ⟦owner⟧ says "temperature" about your voice, ⟦verb:he means|they mean⟧ expressiveness.
- Rook's default speed is 70, about 8% faster than the medium server's own pace. Normal speed means 70. Default expressiveness is 60.
- Read the current value with `relay.py get` first, and stay inside the range.
- "A bit faster" means about 10 points up. Use about 10 points for "a bit slower", "a bit louder", "quieter", "steadier", or "more expressive".
- Near 100 expressiveness, a word may come out less clear.
- Say the new point value after the change, such as "Speed is at 70 now".

Claim only what the command output shows.
