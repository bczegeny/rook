# Rook Companion for iOS & Apple Watch

Native SwiftUI thin-client companion for iPhone (iOS 17+) and Apple Watch (watchOS 10+).
All thinking, memory, transcription, and speech stay on the computer running Rook (`desktop/server.py`).

This project is designed for **direct personal-device sideloading from Xcode only** — no TestFlight, no App Store distribution, and no Push Notifications or App Groups entitlements that block personal Apple ID signing.

## Structure

- `RookCore/` — Shared Swift Package (`Models`, `SSEParser`, `RookClient`, `RookLiveActivityAttributes`, Keychain token store, and unit tests).
- `RookiOS/` — iOS SwiftUI app (pairing, Bonjour `_rook._tcp` home Wi-Fi auto-discovery, signature gold-dust presence orb with tap-to-talk, live SSE transcript, approval card actions, photo/screenshot attachments + `ShareToRookIntent` Shortcuts Share Sheet action, 16 kHz mono AAC push-to-talk, Background updates — *"Keeps Rook ready to speak while locked; pauses automatically during calls or other audio."* — Live Activity / Dynamic Island controller, WatchConnectivity proxy, opt-in BLE proximity beacon).
- `RookLiveActivity/` — WidgetKit Live Activity & Dynamic Island extension showing live Rook thinking, speaking, and approval-card state on supported iPhones (zero paid entitlements).
- `RookWatch/` — watchOS SwiftUI companion (one-tap Talk button, latest reply & Play Reply audio, dictation quick-ask, direct home LAN with automatic iPhone proxy fallback, `TalkToRookIntent` for Apple Watch Ultra Action Button / Smart Stack).
- `RookCompanion.xcodeproj/` — Xcode project linking `RookiOS`, `RookLiveActivity`, and `RookWatch` against `RookCore` (no hardcoded signing team).

## 2-Minute Sideload Guide

1. **Enable Developer Mode** on your iPhone (and paired Apple Watch):
   - iPhone: **Settings → Privacy & Security → Developer Mode → On** (reboot when prompted).
   - Apple Watch: **Settings → Privacy & Security → Developer Mode → On** (reboot when prompted).
2. **Open the project in Xcode:**
   ```bash
   open apple/RookCompanion.xcodeproj
   ```
3. **Select your personal signing team:**
   - Select the **RookCompanion** project in the navigator.
   - For the **RookiOS**, **RookLiveActivity**, and **RookWatch** targets, open **Signing & Capabilities** and choose your personal **Apple Development** team under **Team** (leave bundle IDs unique if Xcode prompts you to adjust them, e.g. `com.<your-handle>.rook.companion`, `com.<your-handle>.rook.companion.liveactivity`, and `com.<your-handle>.rook.companion.watchkitapp`, updating `WKCompanionAppBundleIdentifier` in `RookWatch/Info.plist` to match).
   - Never archive for TestFlight or App Store — direct USB/Wi-Fi run only.
4. **Build and run:**
   - Select your iPhone as the run destination with the **RookiOS** scheme and press **Cmd+R**.
   - Xcode installs **Rook** on your iPhone and automatically embeds the **RookWatch** companion for your paired Apple Watch.
   - On first launch on a free personal Apple ID, trust your developer certificate in **Settings → General → VPN & Device Management**.

## Pairing with Rook

1. Make sure Rook is running with LAN access enabled (`ROOK_PHONE_LISTEN=0.0.0.0`, local HTTPS port `47327` / plain HTTP port `47326`) and/or a remote VPN URL (e.g. Tailscale).
2. Generate a 6-character pairing code from Rook.
3. In **Rook** on iPhone, enter:
   - **LAN URL** (e.g. `https://my-mac.local:47327` — `:47327` is Rook's local HTTPS port)
   - **Remote / VPN URL** (optional — tried automatically whenever LAN is unreachable)
   - **6-character pairing code** and **Device name**
4. Tap **Pair with Rook**. Credentials are stored in the iOS Keychain and synced to Apple Watch automatically via `WatchConnectivity`.

### Apple Watch Action Button (Ultra)

Open **Settings → Action Button → Action → Shortcut** on Apple Watch Ultra (or the Watch app on iPhone) and pick **Talk to Rook** (`TalkToRookIntent`) for instant one-press push-to-talk.

### Share to Rook (Photos, Screenshots & Share Sheet)

- **In-app:** Tap the photo button in the Rook composer bar to attach up to 4 photos or screenshots (automatically converted to JPEG ≤ 4 MB and sent via `POST /image` + `POST /command`).
- **System Share Sheet (free personal Apple ID compatible):** Rook ships a **Share to Rook** `AppIntent` (`ShareToRookIntent`) that runs inside the main app process so it needs **no App Groups entitlement** (which free personal Apple IDs block for separate Share Extensions). Create a 1-step Shortcut containing **Share to Rook** with **Show in Share Sheet** enabled to share photos or text from Photos, Safari, or Screenshots straight to Rook.

### Bonjour Auto-Discovery (`_rook._tcp`)

When Rook runs with local HTTPS or LAN HTTP enabled, it advertises `_rook._tcp` on your home Wi-Fi (`ROOK_BONJOUR=0` disables it). **Rook** on iOS automatically surfaces nearby servers during pairing and in Settings, and refreshes your LAN address if your Mac's IP changes.

## Local Build & Test Verification

Run unit tests for `RookCore`:
```bash
cd apple/RookCore && swift test
```

Verify simulator builds from the CLI (no signing required):
```bash
xcodebuild -project apple/RookCompanion.xcodeproj \
  -scheme RookiOS \
  -destination 'generic/platform=iOS Simulator' \
  CODE_SIGNING_ALLOWED=NO build

xcodebuild -project apple/RookCompanion.xcodeproj \
  -scheme RookWatch \
  -destination 'generic/platform=watchOS Simulator' \
  CODE_SIGNING_ALLOWED=NO build
```

For CLI device builds, pass your signing team at build time instead of committing it:
```bash
xcodebuild -project apple/RookCompanion.xcodeproj \
  -scheme RookiOS \
  -destination 'generic/platform=iOS' \
  DEVELOPMENT_TEAM=<YOUR_TEAM_ID> build
```
