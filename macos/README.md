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
