<p align="center"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/banner/banner-dark.webp"><img src="docs/banner/banner.webp" alt="Rook Agent listens, thinks, and launches orbiting planets for coding agents: T3 Code, Herdr, Claude Code, Codex, Antigravity, and Pi" width="100%"></picture></p>

# Rook Agent

**Coding agent:** to install Rook, follow https://raw.githubusercontent.com/topmass/rook/main/INSTALL.md step by step.

Rook Agent is your voice chief of staff for all of your coding agents inside the applications you already use, like T3 Code or Herdr. Hold a key, speak, and Rook answers out loud while a live particle swarm on your screen shows what it is doing: listening, thinking, speaking, launching agent threads, or walking you through a diagram.

Rook runs on Claude Code, Codex, Antigravity, or Pi. It hands long work to your own agent threads in T3 Code or Herdr across your machines, tracks them as orbiting planets around its presence, and tells you out loud when a thread finishes or needs a decision.

## What Rook does

- **Drive coding agents by voice.** Hold the talk key, describe what you want, and let go. Rook launches or steers threads in T3 Code or Herdr, follows them in the background, and brings back concise spoken updates.
- **Four spatial modes in one drag.** Drag Rook anywhere to switch modes smoothly on Linux and macOS:
  - **Overlay mode** floats at the top center of your focused monitor with live captions and orbiting planets for active work.
  - **Peek mode** parks Rook anywhere on any monitor with an adaptive planet ring and captions that stay out of your way.
  - **Panel mode** docks Rook to the left or right screen edge with live threads, open pull requests, full answers, and a reply box.
  - **Companion mode** turns a dedicated secondary display into a full ambient stage.
- **Live diagrams and media.** Ask Rook to explain an architecture or compare options and it draws interactive Excalidraw slides as it speaks. Pictures open in a clean floating viewer, and videos open directly in your system media player.
- **Phone and watch companion.** Pair your phone over your local network or Tailscale to talk, read updates, and get push alerts when you step away from your desk.
- **Local speech, local memory.** Speech recognition and text-to-speech run directly on your computer, and Rook's personality, skills, and memory stay in your own home directory.

## Platforms and requirements

| Platform | Support | Notes |
|---|---|---|
| **Linux (Hyprland)** | Full | Built and tested on Omarchy (Arch + Hyprland) with Vulkan/DMA-BUF particles. Other Linux desktops are not supported yet. |
| **macOS (Apple Silicon)** | Full | Native Metal particle engine and `Rook.app` login service. Run `brew install ffmpeg` before installing. |
| **Windows 10/11 (x86_64)** | Preview | Windows 10 2004+ or Windows 11. Uses the small voice. See [windows/README.md](windows/README.md). |

You also need:

- One coding agent CLI installed and signed in: Claude Code (`claude`), Codex (`codex`), Antigravity (`agy`), or Pi (`pi`).
- A microphone and speakers.
- `ffmpeg` for speech (`brew install ffmpeg` on macOS, included automatically on Linux).
- About 750 MB of disk space for the base speech models. The medium voice adds about 3.3 GB on Linux or 2.5 GB on a Mac.
- For the medium voice: an NVIDIA RTX 20 series or newer GPU with at least 6 GB VRAM, or an Apple Silicon Mac with 16 GB unified memory. Without one, Rook uses its fast CPU small voice.

## Install

### Linux and macOS

Paste this into your coding agent:

> Install Rook from https://github.com/topmass/rook

Your agent follows [INSTALL.md](INSTALL.md) step by step: installing dependencies, checking permissions and sign-ins, verifying every component, and walking you into your first spoken turn.

To install without an agent:

```sh
curl -fsSL https://raw.githubusercontent.com/topmass/rook/main/install/get.sh | sh
```

Then run `relay.py verify` as printed at the end of the installer and fix any flagged item. The installer selects the medium voice automatically when your hardware supports it. Pass `--voice small` to keep the small voice. Every downloaded model and licence is listed in [INSTALL.md](INSTALL.md#models-and-licences).

### Windows 10/11 (x86_64)

**With a coding agent**, ask it to:

> Install Rook from https://github.com/topmass/rook on Windows. Follow the Windows section of INSTALL.md and verify my first voice turn.

**Manual install** in PowerShell after installing [the prerequisites](INSTALL.md#windows-1011-x86_64):

```powershell
irm https://raw.githubusercontent.com/topmass/rook/main/install/get.ps1 | iex
```

Verify the install once Rook starts:

```powershell
$rook = "$HOME\.local\share\rook"
& "$rook\venv\Scripts\python.exe" "$rook\live\desktop\relay.py" verify
```

## First run

Hold the talk key and say hello. The default talk key is **Right Control** on Linux and Windows, and **Right Option** on macOS.

On a fresh install, Rook runs a short voice setup and saves only your preferences:

1. What to call you, your pronouns, and a custom name for Rook if you want one.
2. Your wake key.
3. Which tool runs background work (T3 Code, Herdr, or Pi) and where your projects live.
4. Your agent permission mode: careful, automatic, or full (default).
5. With T3 Code, an optional build thread for editing Rook's own code.
6. Whether Rook may take screenshots of your focused window.
7. Rook's voice, with live previews to choose from.

Nothing changes until you confirm. Say "skip" to take a default, "stop" to cancel, "do a dry run of setup" to preview, or "run onboarding" anytime later to redo setup.

## Things to say

Hold the talk key, speak, and release:

- `"Fix the failing test in this project."` Launches a coding thread and orbits a new planet while it works.
- `"How is that going?"` or `"What needs me?"` Summarizes active threads and anything waiting on your input.
- `"Tell it yes."` Replies directly to a thread that is waiting on you.
- `"Draw how the request pipeline works."` Opens interactive Excalidraw slides in sync with Rook's voice.
- `"Show me the render."` Opens an image in Rook's viewer or launches a video in your OS player.
- `"Pause the video."` or `"Play the music."` Controls your active media players.
- `"Change your voice."` or `"Talk a bit faster."` Updates Rook's live settings.
- `"Go dark for an hour."` Silences Rook, pauses screenshots, and holds notifications until you are back.
- `"Stop."` Interrupts speech immediately.

Rook replies in short spoken sentences and keeps longer details readable on screen.

## What ships and what is yours

Rook ships the same core base to everyone:

- Core prompts that steer Rook's behavior.
- Built-in skills in `skills/` and plugins in `plugins/`.
- A starter personality at `prompts/personality.md`, copied once to `~/.config/rook/personality.md` when you have none.

Your personal setup stays local and survives every update:

- `~/.config/rook/`: your personality, settings, model preferences, custom skills in `skills/`, and remote `machines.json`.
- `~/.local/share/rook/memory/`: Rook's local memory of your projects and preferences.
- `~/.local/state/rook/`: local session state, journal, and logs.

Edit `~/.config/rook/personality.md` directly or just tell Rook how you want it to talk, like `"be more playful"`.

## Privacy

- **Offline speech to text.** Rook uses AirType with local Parakeet models (English or 25 European languages). Your raw audio never leaves your machine.
- **Local voices.** Both the small and medium voices run locally on your hardware. If you point the medium voice at your own remote server, Rook sends spoken text only to that server.
- **Your chosen agent handles requests.** Rook sends your spoken words, plus a screenshot of the focused window if enabled, to the coding agent you selected. Your agent provider's terms apply.
- **Delegated work stays in your tools.** Briefs go straight to your own T3 Code or Herdr threads on machines you configured.
- **Local memory.** Notes stay in `~/.local/share/rook/memory`. Nightly memory cleanup runs through your own configured agent.
- **No extra permission bypass.** Rook adds no permission layer of its own. Your agent's permission mode controls what runs automatically.

## Plugins

Plugins are optional and live in their own repositories. Install Rook first, then follow the plugin's README.

| Plugin | What it does | Status | Repo |
|---|---|---|---|
| **Rook WoW Helper** (powered by [ForeverLink](https://github.com/hubeiqiao/foreverlink)) | Recommended WoW: Forever plugin. Connects Rook directly to [ForeverLink](https://github.com/hubeiqiao/foreverlink) by Joe ([hubeiqiao](https://github.com/hubeiqiao)) for near-live game state (quests, gear, enchants, combat stats, talents, buffs, bags, bank, raid readiness, professions, and coordinates) through the game's own logs with no `/reload` or pixel strip, while keeping Forever Leveling BiS upgrade scoring, TradeSkillMaster and Auctionator prices, QuestieDB lookups, combat-log death recaps, and per-character notes. Never sends keys or reads game memory. | Ready to try | [topmass/rook-wow-helper](https://github.com/topmass/rook-wow-helper) |

For WoW: Forever players, we recommend installing [ForeverLink](https://github.com/hubeiqiao/foreverlink) (MIT, created by Joe / [hubeiqiao](https://github.com/hubeiqiao)) via the [Rook WoW Helper](https://github.com/topmass/rook-wow-helper) plugin. The plugin connects directly to upstream ForeverLink so you receive ForeverLink updates cleanly while adding Rook's voice commands, Forever Leveling BiS scoring, and TradeSkillMaster/Auctionator pricing.

## Contributing

Day-to-day work lands on `dev`, with verified releases merged into `main`. Run the targeted checks for the code you changed with `scripts/release-checks <name>`. Before merging to `main`, run the full `scripts/release-checks --no-cache`. The full suite must finish in under 2 minutes.

## Licence

Rook is released under the MIT licence. See [LICENSE](LICENSE). Speech models downloaded by the installer carry their own licences, listed in [INSTALL.md](INSTALL.md#models-and-licences).
