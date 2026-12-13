# Rook on Windows

**The Windows preview** supports x86_64 Windows 10 version 2004 and later, including Windows 11. Follow the [Windows installation steps](../INSTALL.md#windows-1011-x86_64) with Claude Code or Codex.

## Desktop helper

**The login entry** runs `rook-helper.exe --launch <python> <checkout>\desktop\rook.py --keys` under your account. The launcher gives each Python session its own Windows Job Object. Exit code 75 requests a restart. The launcher swaps `rook-helper.exe.new` into place before it starts the next session. Exit code 0 stops the launcher.

**The presence panel** uses DirectComposition to display DX12 particles below a WebView2 composition controller. The helper forwards input to the shared presence page. Set `$env:ROOK_WINDOWS_STACKED = '1'` before a manual launch to try separate stacked windows.

**The helper listens** for Right Control by default. WASAPI reports active microphone sessions and controls audio levels. System Media Transport Controls (SMTC) pause and resume media. Windows Graphics Capture (WGC) captures the focused window, with PrintWindow as a fallback.

## Local build

**The preview executable is unsigned.** The installer checks the ZIP against the release's `SHA256SUMS.txt`. A checksum identifies the file, but cannot verify the publisher. Review any Windows warning yourself.

**Install Rust for MSVC** and the Visual Studio C++ build tools with a Windows SDK. Run these commands from the repository root.

```powershell
cargo test --locked --manifest-path windows/rook-helper/Cargo.toml
cargo build --release --locked --manifest-path windows/rook-helper/Cargo.toml
.\install\install.ps1 -Source $PWD -HelperPath .\windows\rook-helper\target\release\rook-helper.exe -Yes
```

**The installer clones** the local repository's committed files. Use `-BuildHelper` to compile during installation. For a release ZIP, pass `-HelperPath` with the matching `SHA256SUMS.txt` beside the archive. Use `-Service no` to skip login registration and automatic startup on a new install.

**To test a branch**, replace the repository and branch below with a source you trust.

```powershell
$env:ROOK_REPO = 'topmass/rook'
$env:ROOK_REF = 'feat/windows-support'
irm "https://raw.githubusercontent.com/$env:ROOK_REPO/$env:ROOK_REF/install/get.ps1" | iex
```
