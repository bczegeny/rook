# Rook on macOS

**Run `relay.py mac-access setup`** to grant Rook permissions. For a default installation, use this command in Terminal.

```sh
~/.local/share/rook/venv/bin/python ~/.local/share/rook/live/desktop/relay.py mac-access setup
```

**To retry one permission**, use `relay.py mac-access ask <grant>`. Choose `microphone`, `input`, `screen` or `accessibility`.

## Python host (default)

**The helper-free Python host is the default on macOS.** From a Rook checkout, run the command below. Follow the installer's instructions to start the login service.

```sh
bash install/install.sh --service yes
```

**Tier 1 (default)** runs Rook's virtual environment with private Python 3.12.14 under `~/.local/share/rook/python`. The permission entry is `python3.12`. When you run `relay.py mac-access setup`, Rook opens Finder with `python3.12` highlighted right next to System Settings so you can drag it into Input Monitoring, Screen Recording, and Accessibility and switch each one on. Add `--mac-tier 2` to copy the interpreter into `Rook.app` and use the name `Rook`. Both tiers use PyObjC and skip the helper build and signing steps.

**Check the permission name** with `relay.py mac-access check`. The command asks the running login service for its permissions. When Rook is stopped, launchd runs a temporary check. Use the setup command above to request missing permissions.

**Updates keep your choices.** The installer records the host, tier and Python version. The Python host loads `librook_particles_v2.dylib`. To use the legacy signed helper instead, run `bash install/install.sh --mac-host helper --service yes`.

## Legacy signed helper

**The optional signed app** (`--mac-host helper`) gives macOS a stable identity for its privacy permissions (TCC). The login agent starts `Rook.app`, which launches Python and its tools. macOS associates Microphone, Input Monitoring, Screen Recording, Accessibility and Automation with `com.rook.helper`.

**The app bundle** includes the microphone and Apple Events usage descriptions in `Info.plist`. The hardened runtime uses `Rook.entitlements` for microphone access and Apple Events. The native helper hosts the presence panel, renders particles with Metal when available and captures windows with ScreenCaptureKit.

**Opening Rook.app in Finder** starts its login agent or restarts the existing job through launchd. "Quit & Reopen" in System Settings restarts the same job.

## Signing

**Run `macos/RookHelper/build.sh`** to build and sign `~/Applications/Rook.app`. The first build creates a self-signed "Rook Dev" certificate in `~/Library/Keychains/rook-dev.keychain-db`. The script stores the password in `~/.config/rook/dev-keychain.pass` by default with mode `0600`. The login keychain and trust settings stay unchanged.

**Local rebuilds retain permissions** because the signing requirement binds the bundle identifier to the certificate. Keep the same certificate across builds.

**A future public release** can use an Apple Developer ID Application certificate through `ROOK_SIGN_IDENTITY`. Apple notarization with `xcrun notarytool` and `xcrun stapler` lets Gatekeeper accept the app on other Macs.

## Corporate Macs and local Rust particle builds

**The default install** downloads the verified particle library from `native-main`. If your company requires a local build, install Cargo and the Mac linker. Choose one of these commands.

```sh
# Default Python host
bash install/install.sh --build-particles --service yes

# Legacy signed helper
bash install/install.sh --mac-host helper --build-particles --service yes

# Switch or repair an existing install (persists across future relay.py update runs):
~/.local/share/rook/venv/bin/python ~/.local/share/rook/live/desktop/relay.py update --build-particles
```

Maintainers working in a developer checkout can build incrementally without `relay.py update`:

```sh
sh scripts/package-particles.sh --lib-only --out dist                  # static archive (.a)
sh scripts/package-particles.sh --lib-only --format dylib --out dist   # dynamic library (.dylib)
```

To return an installed Mac to verified prebuilt binaries, run `relay.py update --prebuilt-particles`.
