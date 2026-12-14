# Installing Rook (runbook for a coding agent)

A person pasted something like "install Rook from https://github.com/topmass/rook" into you, their coding agent (Claude Code, Codex, Antigravity or Pi). Set Rook up with them, step by step, until `relay.py verify` says every piece works. After that, Rook's own voice onboarding only asks their preferences.

**On Windows**, follow the rules and the [Windows steps](#windows-1011-x86_64) only.

On Linux and macOS, `relay.py` means `"${XDG_DATA_HOME:-$HOME/.local/share}/rook/venv/bin/python" "${XDG_DATA_HOME:-$HOME/.local/share}/rook/live/desktop/relay.py"`.

## Rules

- Do the steps in order. Run every command yourself, except the ones marked **the person**.
- After each step, run its check. Each row says one of three things:
  - `ok`: go on.
  - `FIX`: it prints the fix. Do it, then check again. Go on only when it says `ok`. The one exception: the row's own fix says the piece cannot work on this computer, and the person agrees. Then tell them, and go on with the other steps. A device they can plug in or pick is never that case.
  - `--`: not checked on this system. It prints what to do by hand, if anything: do that, as the step says, then go on.
- Never read, print or paste a password, a token or a key.
- Never click, approve or script a permission for the person. Tell them what to click, and wait.
- Offer each optional extra once. Install it only after a clear yes.

## Windows 10/11 (x86_64)

**Use a normal PowerShell window** on Windows 10 build 19041 or later. The installer refuses Administrator sessions.

1. **Check the prerequisites.** Run `Get-Command git, uv, ffmpeg, claude, codex, pi -ErrorAction SilentlyContinue`. Rook needs one signed-in agent. Ask the person to sign in with `claude auth login` or `codex login` if needed. Pi also works with `-Agent pi`.

2. **Install missing tools** with the commands below. The person handles any elevation prompts. Open a new PowerShell window after installation. Git for Windows includes the required `sh.exe`.

   ```powershell
   winget install --id Git.Git -e
   winget install --id astral-sh.uv -e
   winget install --id Gyan.FFmpeg -e
   winget install --id Microsoft.EdgeWebView2Runtime -e
   ```

3. **Install Rook** with the first available CLI in this order, Claude Code, Codex, then Pi. Tell the person the installer downloads about 1 GB and starts Rook at login.

   ```powershell
   irm https://raw.githubusercontent.com/topmass/rook/main/install/get.ps1 | iex
   ```

   **To select a specific agent**, use these commands instead. Replace `codex` with the person's choice.

   ```powershell
   git clone --depth 1 https://github.com/topmass/rook.git rook-source
   .\rook-source\install\install.ps1 -Yes -Agent codex -Service yes
   ```

   **The preview helper is unsigned.** If Defender or SmartScreen warns, pause for the person to review the source and release checksum. Never disable protection or approve a warning for them. If the release lacks a Windows ZIP, follow the [local build instructions](windows/README.md).

4. **Verify the installation** after Rook starts. Repeat the check after each fix.

   ```powershell
   $rook = "$HOME\.local\share\rook"
   $python = "$rook\venv\Scripts\python.exe"
   $relay = "$rook\live\desktop\relay.py"
   & $python $relay verify
   ```

   - **A blank panel** can indicate a missing WebView2 Evergreen Runtime. Install it with the command above and restart Rook.
   - **For microphone access**, open `Start-Process ms-settings:privacy-microphone`. Ask the person to allow desktop apps and select the correct input under Sound.
   - **For a silent talk key**, run `& $python $relay get talk_keys`. Check for conflicting shortcuts and confirm `Get-Process rook-helper` finds the helper.

5. **Test a voice turn.** Ask the person to hold Right Control, say hello, then release it. Run `& $python $relay verify --only talk` with a three-minute timeout. Confirm they heard the answer. Stop here on Windows.

**For an update**, run `& "$rook\live\install\install.ps1" -Upgrade -Yes`. A running launcher swaps the staged helper when Rook restarts.

**To remove Rook**, run `& "$rook\live\install\uninstall.ps1" -DryRun` from outside the checkout. Review the paths, then repeat without `-DryRun`. Add `-KeepData` to retain models. Rook keeps settings, notes and logs.

## Linux and macOS steps

1. **System.** Run `uname -sm`, and on Linux `cat /etc/os-release`. Rook runs on Arch Linux with Hyprland, and on an Apple Silicon Mac. On anything else, stop and say so.

2. **System packages (the person).** Linux: ask them to run this in their own terminal, because it needs their password:
   ```sh
   sudo pacman -S --needed base-devel linux-api-headers python gtk4 gtk4-layer-shell python-gobject python-cairo grim \
     pipewire-audio libpulse wl-clipboard ffmpeg libnotify git portaudio libsndfile uv python-dbus noto-fonts
   sudo usermod -aG input "$USER"
   ```
   Tell them first that the `input` group lets any program they run read every key press. Rook uses it only for the talk key. On a Mac, the default signed helper needs the Xcode Command Line Tools. If `xcode-select -p` fails, run `xcode-select --install` or choose the [Python host](#python-host-on-macos). Install ffmpeg with `brew install ffmpeg`.

3. **Install.** Tell the person what it downloads: Rook and its speech models, about 1 GB. When this computer can run the medium voice, it gets that too: 3.3 GB more, or 2.5 GB on a Mac. To skip it, add `--voice small` after the agent. The install can outlast your shell's time limit, so run it in the background with a log. Use the agent the person uses with Rook (`claude`, `codex`, `antigravity` or `pi`):
   ```sh
   nohup sh -c 'curl -fsSL https://raw.githubusercontent.com/topmass/rook/main/install/get.sh -o ~/rook-get.sh && sh ~/rook-get.sh --agent claude; echo "install exit=$?"' > ~/rook-install.log 2>&1 < /dev/null & echo $! > ~/rook-install.pid
   ```
   Then run `tail -n 5 ~/rook-install.log` every 30 seconds until it shows `install exit=`. If that is not `install exit=0`, the log says why: fix that, then run the same command again. The log can stay quiet for many minutes while the medium voice downloads, because that download shows no progress. So while `kill -0 "$(cat ~/rook-install.pid)" 2>/dev/null` succeeds, the install is still running: keep waiting, and never start a second one. If it still runs after 60 minutes, tell the person how long it has run and the log's last line, and ask whether to keep waiting; ask again every 60 minutes after that. Only when that check fails and the log has no `install exit=`, the install stopped before it finished. Then ask the person to run, in their own terminal, `sh ~/rook-get.sh` with the same options you started it with, such as `--agent claude` and `--voice small`. After `install exit=0`, run `rm ~/rook-get.sh ~/rook-install.log ~/rook-install.pid`. Check: `relay.py verify --only python,models,speech`.

4. **Service.** On a Mac, run `relay.py verify --only service,desktop`. On Linux, run `relay.py verify --only service,desktop,keys,mic`. On Linux, the first time, the person logs out and in once, so the `input` group and the desktop session reach Rook. The logout ends this session too, so tell them first how to bring you back. They open a terminal in this same folder and run `claude --continue` (Codex: `codex resume --last`, Antigravity: `agy --continue`, Pi: `pi --continue`). Then they say "carry on with step 4". Then check again.

5. **Sign-in (the person).** Check: `relay.py verify --only agent`. If it marks FIX, ask the person to run the command it prints in their own terminal on this computer. On a Mac, they sign in from Terminal on this Mac, not over ssh: over ssh the Mac keeps the sign-in where Rook's own session cannot read it, and this check, run inside Rook, then marks FIX. Antigravity and Pi have no sign-in status to check: step 10 proves them.

6. **Connect T3 Code.** Ask whether the person wants T3 Code for background work. If so, have them install it from https://t3.codes and open it. Run `relay.py t3-pair --check`. If the agent needs pairing, tell them to paste the clipboard into the browser when it asks. Run `relay.py t3-pair` with a timeout longer than five minutes. Never ask them to share the code. For Antigravity, have them run `agy`, type `/mcp`, choose `t3` and select Authenticate. Check again with `relay.py t3-pair --check`. If the command requests a restart, run `relay.py restart` before using the tools.

7. **Mac permissions.** Run `relay.py mac-access check` to see which name to select in System Settings. Allow the microphone and enable that entry in Input Monitoring, Screen & System Audio Recording and Accessibility. Ask the person to choose Later if macOS offers to quit Rook. Run `relay.py mac-access setup`. The wizard skips existing grants and restarts Rook once after changes. Repeat the command to resume. For one prompt, use `relay.py mac-access ask microphone`, `input`, `screen` or `accessibility`.

   Check with `relay.py verify --only mic,keys`. If Input Monitoring shows an older Rook, run `relay.py mac-access open input`. For an app install, use `open -R <Rook.app>` to locate the current app. Ask them to replace the old entry. Restart Rook and check again.

8. **Microphone and speakers.** Run `relay.py verify --only input,output`. If the command reports a virtual device, ask them to choose a real microphone and speakers.

9. **Extras, offered once.** Ask about each one in a single sentence. Run it only on a yes.
   - For background work with Herdr, run `relay.py herdr install`.
   - The same memory for all their Claude Code projects: `relay.py memory install-shared`.
   - One shared instruction file and skills folder for all their coding agents (only with two or more agents): `relay.py shared-agents`.
   - Everystate, a free checker for a Rook build thread in T3 Code (only with T3 Code): `relay.py everystate install`.

10. **First real turn (the person).** You see a command's output only when it ends, so tell them first. Run `relay.py get talk_keys` to learn the key (on a Mac, RightAlt is Right Option, the Option key on the right of the space bar, and RightMeta is Right Command). Then say: "Hold <that key>, say hello to Rook, and let go. Rook answers out loud and starts getting to know you." Then run `relay.py verify --only talk`, with a time limit of at least 3 minutes (the steps before proved the rest). It waits for that one spoken turn and its answer. It must say every piece works. Then ask the person whether they heard Rook answer. If they did not, run `relay.py verify --only output` and fix what it says.

11. **Done.** That hello started Rook's own voice setup, which only saves their preferences: their name, the voice, how they like to work. Tell them: "Rook takes it from here. Answer its questions by voice." Your part is done.

## Updating and removing

- Update: `relay.py update`. It moves Rook to the newest code and restarts it at a quiet moment.
  The update does not restart the local medium voice server. When an update adds or removes voices, restart it: `systemctl --user restart rook-medium-voice.service` on Linux, or `launchctl kickstart -k gui/$(id -u)/com.rook.medium-voice` on a Mac.
- Remove: `bash "${XDG_DATA_HOME:-$HOME/.local/share}/rook/live/install/uninstall.sh" --dry-run`, then without `--dry-run`. Add `--purge` to remove settings and logs too. It prints each cache it leaves, with its size and how to remove it.
- `install/install.sh --help` lists every install option, such as `--voice small`, `--service no` or `--dry-run`.

## Python host on macOS

**The helper-free Python host is the default on macOS.** From a Rook checkout, run this command. The installer needs Git, Python 3, uv and ffmpeg — no Xcode Command Line Tools or helper signing required.

```sh
bash install/install.sh --service yes
```

**Tier 1 (default)** uses Rook's private Python 3.12.14. Select `python3.12` in System Settings. Add `--mac-tier 2` to give the same interpreter a zero-compile `Rook.app` folder and the name `Rook`. Neither tier compiles or signs a helper. Updates keep the selected host, tier and Python version. (To use the legacy signed Objective-C helper instead, pass `--mac-host helper`.)

**On corporate Macs**, use this command if policy requires a local particle build. Cargo needs the Mac linker.

```sh
bash install/install.sh --build-particles --service yes
```

**Start the login service** with the command the installer prints. Then follow [the Mac permission steps](macos/README.md).

## Native particles

**The standard install** verifies the SHA-256 hash of the particle library from the `native-main` GitHub release. Linux loads `librook_particles_v2.so`. macOS loads `librook_particles_v2.dylib` from Rook's native directory (the legacy signed Mac helper links `librook_particles.a`). Use `--no-particles` to preserve existing files and your saved mode.

**Corporate Macs and local builds (`--build-particles`):** If your company security policy blocks downloaded unsigned binaries, or you prefer building the Rust particle engine yourself with local Cargo, install with:

```sh
bash "${XDG_DATA_HOME:-$HOME/.local/share}/rook/live/install/install.sh" --build-particles
```

Or switch/repair an existing install at any time (even when already on the latest commit):

```sh
~/.local/share/rook/venv/bin/python ~/.local/share/rook/live/desktop/relay.py update --build-particles
```

- `--build-particles` (or `ROOK_BUILD_PARTICLES=1`) skips GitHub Releases downloads completely, compiles locally with `cargo --locked --release`, and records `"particles_mode": "local"` in `install-manifest.json`.
- Future `relay.py update` runs remember `local` mode, resolve `~/.cargo/bin` even under `launchd`, and recompile only when `scripts/particles/`, `scripts/package-particles.sh`, or `themes/devs/manifest.json` changed.
- Rook never runs an unasked implicit Cargo build if a prebuilt download fails. To switch back to verified prebuilt binaries later, run `relay.py update --prebuilt-particles` (or `install/install.sh --prebuilt-particles`).

**Contributors and maintainers (developer checkouts):** `relay.py update` intentionally leaves developer-owned or modified git checkouts alone. To compile the particle engine incrementally from your own checkout (requires Rust/Cargo and, on macOS, the Apple command-line linker):

```sh
# Build the native library for this machine (Linux .so or macOS .a):
sh scripts/package-particles.sh --lib-only --out dist

# On macOS, build the dynamic library (librook_particles.dylib) directly:
sh scripts/package-particles.sh --lib-only --format dylib --out dist
```

**For an offline install**, put the matching `.tar.gz` and trusted release `SHA256SUMS.txt` in `DIR/particles/`. Pass `--from-cache DIR`. Alternatively, set `ROOK_PARTICLES_TARBALL` to the archive path. A custom HTTPS `ROOK_PARTICLES_URL` needs the archive hash in `ROOK_PARTICLES_SHA256` or a matching installer pin. For a `.tar.zst` archive, install zstd and supply its own SHA-256 hash. With `--build-particles --from-cache`, Cargo uses its existing offline cache.

**To package a release**, run `scripts/package-particles.sh --version 0.1.0 --out dist` (or `--format dylib` on macOS). Use `--check` to inspect the target without Cargo, or `--fingerprint` to print the engine source fingerprint. Each archive contains the library, its `SHA256SUMS.txt`, and `particles-manifest.json` (ABI 2, target, version, filename, `artifact_format`, SHA-256, and sizes). Pushing to `main` updates `native-main` whenever particle sources change; pushing a `particles-v<version>` tag publishes all Linux, macOS (static + transitional dylib), and Windows archives together.

## Python package storage

**Keep the uv cache** on the same filesystem as Rook so uv can share package data. The Rook and small voice environments now use one NumPy 2.5.5 wheel per platform. This avoids a separate 56,387,772-byte unpacked NumPy 2.5.4 cache entry on Linux x86-64 with Python 3.12.

**The default link mode** and `--link-mode=hardlink` each used 172,032 exclusive bytes for two NumPy environments in a Btrfs test. The installer preserves your uv settings and shared cache. Disabling or pruning that cache can prevent offline reinstalls.

## Models and licences

Rook ships no model weights. It downloads these at install, or when you turn an optional feature on. Each keeps its own licence.

| Model or tool | Used for | Licence | Source |
|---|---|---|---|
| Phonon 31M (`gradium/phonon-31m-en`) and its voices (`gradium/phonon-voices`) | The small voice | Apache-2.0 | [model card](https://huggingface.co/gradium/phonon-31m-en), [voices](https://huggingface.co/gradium/phonon-voices) |
| `ptts` 0.7.1 | Runs the small voice | MIT or Apache-2.0 | [repo](https://github.com/gradium-ai/xn-ptts) |
| Qwen3-TTS 12Hz 0.6B Base | The medium voice | Apache-2.0 | [model card](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base) |
| Its GGUF build (`Serveurperso/Qwen3-TTS-GGUF`), on Linux | The medium voice | Apache-2.0 | [model card](https://huggingface.co/Serveurperso/Qwen3-TTS-GGUF) |
| Its MLX builds (`mlx-community/Qwen3-TTS-12Hz-0.6B-Base-8bit` and `-4bit`), on a Mac | The medium voice | Apache-2.0 | [8-bit](https://huggingface.co/mlx-community/Qwen3-TTS-12Hz-0.6B-Base-8bit), [4-bit](https://huggingface.co/mlx-community/Qwen3-TTS-12Hz-0.6B-Base-4bit) |
| `qwentts-cpp-python` 0.5.0 (Linux) and `mlx-audio` 0.6.8 (Mac) | Run the medium voice | MIT | [qwentts-cpp-python](https://github.com/andimarafioti/qwentts-cpp-python), [mlx-audio](https://github.com/Blaizzy/mlx-audio) |
| Parakeet Unified EN 0.6B (`nvidia/parakeet-unified-en-0.6b`) | Speech to text in English (the default) | NVIDIA Open Model License | [model card](https://huggingface.co/nvidia/parakeet-unified-en-0.6b), [licence](https://www.nvidia.com/en-us/agreements/enterprise-software/nvidia-open-model-license/) |
| Parakeet TDT 0.6B v3 (`nvidia/parakeet-tdt-0.6b-v3`) | Speech to text in 25 European languages (`--recogniser-model multi`) | CC-BY-4.0 | [model card](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3) |
| AirType | Runs speech to text | MIT | [repo](https://github.com/topmass/airtype-for-omarchy) |
| Smart Turn v3.2 (`pipecat-ai/smart-turn-v3`) | Optional end-of-turn detection | BSD-2-Clause | [model card](https://huggingface.co/pipecat-ai/smart-turn-v3) |
| Everystate v0.4.1 | Optional checker for the build thread | MIT | [repo](https://github.com/mattzcarey/everystate) |

The NVIDIA Open Model License is not an open-source licence. Read it before you use the recogniser commercially. AirType fetches an int8 ONNX build of Parakeet from [`csukuangfj2/sherpa-onnx-nemo-parakeet-unified-en-0.6b-int8-non-streaming`](https://huggingface.co/csukuangfj2/sherpa-onnx-nemo-parakeet-unified-en-0.6b-int8-non-streaming). That build states no licence of its own, so NVIDIA's licence applies to it. The multilingual model comes from [`csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8`](https://huggingface.co/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8), an int8 ONNX build under CC-BY-4.0 like NVIDIA's original.

The repo holds seven medium voice reference clips in `assets/voices/medium/`, each with its reference line in a `.txt` file when it differs from the default. They were made with Qwen3-TTS VoiceDesign ([model card](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign), Apache-2.0).
