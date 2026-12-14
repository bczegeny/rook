# Rook on macOS

**Run `relay.py mac-access setup`** to grant Rook permissions. For a default installation, use this command in Terminal.

```sh
~/.local/share/rook/venv/bin/python ~/.local/share/rook/live/desktop/relay.py mac-access setup
```

**To retry one permission**, use `relay.py mac-access ask <grant>`. Choose `microphone`, `input`, `screen` or `accessibility`.

## Why Rook.app stays native

**The signed app** gives macOS a stable identity for its privacy permissions (TCC). The login agent starts `Rook.app`, which launches Python and its tools. macOS associates Microphone, Input Monitoring, Screen Recording, Accessibility and Automation with `com.rook.helper`.

**The app bundle** includes the microphone and Apple Events usage descriptions in `Info.plist`. The hardened runtime uses `Rook.entitlements` for microphone access and Apple Events. The native helper hosts the presence panel, renders particles with Metal when available and captures windows with ScreenCaptureKit.

**Opening Rook.app in Finder** starts its login agent or restarts the existing job through launchd. "Quit & Reopen" in System Settings restarts the same job.

## Signing

**Run `macos/RookHelper/build.sh`** to build and sign `~/Applications/Rook.app`. The first build creates a self-signed "Rook Dev" certificate in `~/Library/Keychains/rook-dev.keychain-db`. The script stores the password in `~/.config/rook/dev-keychain.pass` by default with mode `0600`. The login keychain and trust settings stay unchanged.

**Local rebuilds retain permissions** because the signing requirement binds the bundle identifier to the certificate. Keep the same certificate across builds.

**A future public release** can use an Apple Developer ID Application certificate through `ROOK_SIGN_IDENTITY`. Apple notarization with `xcrun notarytool` and `xcrun stapler` lets Gatekeeper accept the app on other Macs.

## Corporate Macs and local Rust particle builds

Standard Mac installs download the verified prebuilt Rust particle library from `native-main` (no Rust/Cargo needed). On corporate Macs where downloaded binaries are blocked — or on contributor machines — switch to persisted local Cargo builds:

```sh
# Fresh install using local Cargo (skips GitHub Releases download):
bash install/install.sh --build-particles

# Switch or repair an existing install (persists across future relay.py update runs):
~/.local/share/rook/venv/bin/python ~/.local/share/rook/live/desktop/relay.py update --build-particles
```

Maintainers working in a developer checkout can build incrementally without `relay.py update`:

```sh
sh scripts/package-particles.sh --lib-only --out dist                  # static archive (.a)
sh scripts/package-particles.sh --lib-only --format dylib --out dist   # dynamic library (.dylib)
```

To return an installed Mac to verified prebuilt binaries, run `relay.py update --prebuilt-particles`.
