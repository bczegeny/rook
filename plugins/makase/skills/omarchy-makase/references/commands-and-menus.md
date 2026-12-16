# Makase Commands, Menus, and Panels (v0.4.2)

Makase allowlists **62 Omarchy commands** across **21 top-level groups**, **9 menus**, **8 shell panels**, and **214 menu routes**.

Tiers: `apply` runs immediately in Rook's fast voice tool. `confirm` requires an explicit owner yes first.

## Allowlisted Omarchy Commands (62)

### `audio` (3)

| Command | Tier | Summary |
|---|---|---|
| `omarchy audio output volume <one_of>` | `apply` | Volume: {} |
| `omarchy audio input mute` | `apply` | Toggle the microphone mute |
| `omarchy audio output switch` | `apply` | Switch to the next audio output |

### `bar` (3)

| Command | Tier | Summary |
|---|---|---|
| `omarchy bar position <one_of>` | `apply` | Move the bar to the {} |
| `omarchy bar background <one_of>` | `apply` | Make the bar background {} |
| `omarchy bar reset` | `confirm` | Go back to the built-in bar |

### `bluetooth` (1)

| Command | Tier | Summary |
|---|---|---|
| `omarchy bluetooth power <one_of>` | `confirm` | Bluetooth: {} |

### `brightness` (2)

| Command | Tier | Summary |
|---|---|---|
| `omarchy brightness display <percent_or>` | `apply` | Screen brightness: {} |
| `omarchy brightness keyboard <one_of>` | `apply` | Keyboard backlight: {} |

### `capture` (1)

| Command | Tier | Summary |
|---|---|---|
| `omarchy capture screenshot <one_of> <one_of>` | `apply` | Take a screenshot |

### `default` (3)

| Command | Tier | Summary |
|---|---|---|
| `omarchy default browser <one_of>` | `confirm` | Make {} the default browser |
| `omarchy default terminal <one_of>` | `confirm` | Make {} the default terminal |
| `omarchy default editor <one_of>` | `confirm` | Make {} the default editor |

### `display` (1)

| Command | Tier | Summary |
|---|---|---|
| `omarchy display text size <int_or>` | `apply` | Set text size to {} |

### `dns` (1)

| Command | Tier | Summary |
|---|---|---|
| `omarchy dns <one_of>` | `confirm` | DNS: {} |

### `dock` (4)

| Command | Tier | Summary |
|---|---|---|
| `omarchy dock position <one_of>` | `apply` | Move the dock to the {} |
| `omarchy dock autohide <one_of>` | `apply` | Dock auto-hide: {} |
| `omarchy dock pin <id>` | `apply` | Pin {} to the dock |
| `omarchy dock unpin <id>` | `apply` | Unpin {} from the dock |

### `font` (2)

| Command | Tier | Summary |
|---|---|---|
| `omarchy font set <fonts>` | `apply` | Set the font to {} |
| `omarchy font cjk <one_of>` | `apply` | Chinese, Japanese and Korean glyphs: {} |

### `hyprland` (10)

| Command | Tier | Summary |
|---|---|---|
| `omarchy hyprland corners <one_of>` | `apply` | Window corners: {} |
| `omarchy hyprland window transparency <one_of>` | `apply` | Windows: {} |
| `omarchy hyprland window gaps toggle` | `apply` | Toggle window gaps |
| `omarchy hyprland workspace layout default <one_of>` | `apply` | Default workspace layout: {} |
| `omarchy hyprland workspace layout toggle` | `apply` | Switch this workspace to the next layout |
| `omarchy hyprland window single square aspect toggle` | `apply` | Toggle the square shape for a window on its own |
| `omarchy hyprland window close all` | `confirm` | Close every window |
| `omarchy hyprland monitor scaling <one_of>` | `confirm` | Display scaling: {} |
| `omarchy hyprland monitor internal <one_of>` | `confirm` | Laptop screen: {} |
| `omarchy hyprland monitor internal mirror <one_of>` | `confirm` | Mirror the laptop screen: {} |

### `launch` (2)

| Command | Tier | Summary |
|---|---|---|
| `omarchy launch about` | `apply` | Show the About window |
| `omarchy launch screensaver` | `apply` | Start the screensaver |

### `menu` (1)

| Command | Tier | Summary |
|---|---|---|
| `omarchy menu summon <route>` | `apply` | Menu: {} |

### `network` (1)

| Command | Tier | Summary |
|---|---|---|
| `omarchy network band <one_of>` | `confirm` | Wi-Fi band: {} |

### `powerprofiles` (1)

| Command | Tier | Summary |
|---|---|---|
| `omarchy powerprofiles set <one_of> <one_of>` | `apply` | Power profile: {} |

### `reminder` (3)

| Command | Tier | Summary |
|---|---|---|
| `omarchy reminder <int 1..1440> <free>` | `apply` | Remind me in {} minutes |
| `omarchy reminder show` | `apply` | Show the reminders |
| `omarchy reminder clear` | `confirm` | Clear every reminder |

### `restart` (4)

| Command | Tier | Summary |
|---|---|---|
| `omarchy restart wifi` | `apply` | Restart Wi-Fi |
| `omarchy restart bluetooth` | `apply` | Restart Bluetooth |
| `omarchy restart audio` | `apply` | Restart audio |
| `omarchy restart shell` | `apply` | Restart the desktop shell |

### `shell` (1)

| Command | Tier | Summary |
|---|---|---|
| `omarchy shell shell toggle <one_of>` | `apply` | Open or close the {} panel |

### `system` (2)

| Command | Tier | Summary |
|---|---|---|
| `omarchy system lock` | `apply` | Lock the screen |
| `omarchy system <one_of>` | `confirm` | System: {} |

### `theme` (6)

| Command | Tier | Summary |
|---|---|---|
| `omarchy theme set <themes>` | `apply` | Set the theme to {} |
| `omarchy theme bg next` | `apply` | Switch to the next background |
| `omarchy theme bg set <media>` | `apply` | Set the background to {} |
| `omarchy theme bg intro <one_of>` | `apply` | Background intros: {} |
| `omarchy theme install <url>` | `confirm` | Install the theme at {} |
| `omarchy theme remove <themes>` | `confirm` | Remove the {} theme |

### `toggle` (10)

| Command | Tier | Summary |
|---|---|---|
| `omarchy toggle bar` | `apply` | Show or hide the bar |
| `omarchy toggle animations <one_of>` | `apply` | Animations: {} |
| `omarchy toggle fullscreen desktop <one_of>` | `apply` | Full screen desktop: {} |
| `omarchy toggle nightlight` | `apply` | Toggle the night light |
| `omarchy toggle touchpad <one_of>` | `confirm` | Touchpad: {} |
| `omarchy toggle touchscreen <one_of>` | `confirm` | Touchscreen: {} |
| `omarchy toggle idle <one_of>` | `apply` | Idle: {} |
| `omarchy toggle notification silencing` | `apply` | Toggle do not disturb |
| `omarchy toggle screensaver` | `apply` | Turn the screensaver on or off |
| `omarchy toggle suspend` | `apply` | Show or hide Suspend in the system menu |

## Menus (9)

- `root`: Omarchy menu
- `apps`: Apps
- `capture`: Capture menu
- `toggle`: Toggle menu
- `hardware`: Hardware menu
- `system`: System menu
- `background`: Background menu
- `theme`: Theme menu
- `share`: Share menu

## Shell Panels (8)

- `omarchy.clipboard`: Clipboard
- `omarchy.emojis`: Emojis
- `omarchy.audio`: Audio
- `omarchy.bluetooth`: Bluetooth
- `omarchy.monitor`: Monitor
- `omarchy.clock`: Clock
- `omarchy.network`: Network
- `omarchy.power`: Power

## Menu Routes (214 across 8 categories)

Routes can be opened via `omarchy menu <route>` or bound to a key with `{"kind":"menu","value":"<route>"}`.

- **`appearance` (12 routes, 1 confirm):** `appearance.theme`, `appearance.background`, `appearance.font`, `appearance.top-bar.indicators.battery-percentage-on`, `appearance.top-bar.indicators.battery-percentage-off`, `appearance.branding.about.text`, `appearance.branding.about.image`, `appearance.branding.about.default` (+4 more)
- **`install` (82 routes, 82 confirm):** `install.package`, `install.style.theme`, `install.style.background`, `install.style.font.cascadia`, `install.style.font.meslo`, `install.style.font.fira`, `install.style.font.victor`, `install.style.font.bitstream` (+74 more)
- **`learn` (2 routes, 0 confirm):** `learn.keybindings`, `learn.omarchy`
- **`remove` (60 routes, 60 confirm):** `remove.package`, `remove.theme`, `remove.webapp`, `remove.tui`, `remove.windows`, `remove.preinstalls`, `remove.security.fingerprint`, `remove.security.fido2` (+52 more)
- **`setup` (23 routes, 7 confirm):** `setup.monitors`, `setup.keybindings`, `setup.input`, `setup.typing.keyboard`, `setup.typing.input`, `setup.language`, `setup.network.dns.custom`, `setup.network.qr` (+15 more)
- **`system` (2 routes, 2 confirm):** `system.suspend`, `system.hibernate`
- **`trigger` (16 routes, 0 confirm):** `trigger.capture.screenrecord.stop`, `trigger.capture.screenrecord`, `trigger.capture.text`, `trigger.capture.qr`, `trigger.capture.color`, `trigger.capture.screenrecord.no-audio`, `trigger.capture.screenrecord.desktop-audio`, `trigger.capture.screenrecord.microphone` (+8 more)
- **`update` (17 routes, 15 confirm):** `update.omarchy`, `update.kernel`, `update.themes`, `update.firmware`, `update.timezone`, `update.time`, `update.channel.stable`, `update.channel.rc` (+9 more)

## Build Note

Run `makase doctor` on a host to see which commands exist on that Omarchy version. On Omarchy 4.6.1, four allowlisted commands may be absent: `dock autohide`, `toggle touchpad`, `toggle touchscreen`, and `launch nautilus` (use `omarchy launch files` via Main Rook for Folio/Files).
