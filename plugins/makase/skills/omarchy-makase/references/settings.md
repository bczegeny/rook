# Makase Typed Desktop Settings (v0.4.2)

Makase manages **61 typed settings** across **14 groups**. Relative values such as `up 20%`, `down 2`, and `reset` (when supported) are accepted in `to`.

Named colors (19): `red`, `orange`, `yellow`, `green`, `lime`, `teal`, `cyan`, `blue`, `navy`, `purple`, `violet`, `magenta`, `pink`, `brown`, `gold`, `white`, `silver`, `gray`, `black`.

Keyboard layouts (49): `us`, `us-intl`, `dvorak`, `colemak`, `colemak-dh`, `workman`, `gb`, `ie`, `ca`, `au`, `de`, `at`, `ch`, `fr`, `be`, `nl`, `es`, `latam`, `pt`, `br`, `it`, `dk`, `se`, `no`, `fi`, `is`, `pl`, `cz`, `sk`, `hu`, `ro`, `hr`, `si`, `ee`, `lv`, `lt`, `tr`, `gr`, `bg`, `rs`, `ru`, `ua`, `il`, `ara`, `ir`, `in`, `th`, `jp`, `kr`.

## `audio` (1)

| Key | Label | Type and Range | Reset | Tier |
|---|---|---|---|---|
| `audio.volume` | Volume | percent | no | `apply` |

## `binds` (1)

| Key | Label | Type and Range | Reset | Tier |
|---|---|---|---|---|
| `binds.workspace_back_and_forth` | Workspace key pressed twice goes back | bool (`on`/`off`) | yes | `apply` |

## `clock` (3)

| Key | Label | Type and Range | Reset | Tier |
|---|---|---|---|---|
| `clock.hours` | Clock | choice: `12`, `24` | no | `apply` |
| `clock.seconds` | Seconds on the clock | choice: `on`, `off` | no | `apply` |
| `clock.style` | Clock shows | choice: `time`, `weekday`, `date`, `iso` | no | `apply` |

## `cursor` (4)

| Key | Label | Type and Range | Reset | Tier |
|---|---|---|---|---|
| `cursor.inactive_timeout` | Seconds before an idle pointer hides | float 0.0..20.0 (step 1.0) | yes | `apply` |
| `cursor.hide_on_key_press` | Pointer hidden while typing | bool (`on`/`off`) | yes | `apply` |
| `cursor.no_warps` | Pointer stays put on focus changes | bool (`on`/`off`) | yes | `apply` |
| `cursor.zoom_factor` | Screen zoom | float 1.0..10.0 (step 0.5) | yes | `apply` |

## `decoration` (10)

| Key | Label | Type and Range | Reset | Tier |
|---|---|---|---|---|
| `decoration.rounding` | Corner radius | int 0..20 (step 2) | yes | `apply` |
| `decoration.active_opacity` | Opacity of the active window | float 0.1..1.0 (step 0.05) | yes | `apply` |
| `decoration.inactive_opacity` | Opacity of other windows | float 0.1..1.0 (step 0.05) | yes | `apply` |
| `decoration.dim_inactive` | Dimming of other windows | bool (`on`/`off`) | yes | `apply` |
| `decoration.dim_strength` | Dimming strength | float 0.0..1.0 (step 0.1) | yes | `apply` |
| `decoration.blur.enabled` | Blur behind windows | bool (`on`/`off`) | yes | `apply` |
| `decoration.blur.size` | Blur size | int 1..20 (step 2) | yes | `apply` |
| `decoration.blur.passes` | Blur passes | int 1..4 (step 1) | yes | `apply` |
| `decoration.shadow.enabled` | Window shadows | bool (`on`/`off`) | yes | `apply` |
| `decoration.shadow.range` | Shadow size | int 0..50 (step 4) | yes | `apply` |

## `dwindle` (2)

| Key | Label | Type and Range | Reset | Tier |
|---|---|---|---|---|
| `dwindle.force_split` | Side new windows open on | choice: `auto`, `left`, `right` | yes | `apply` |
| `dwindle.preserve_split` | Keep window splits as they are | bool (`on`/`off`) | yes | `apply` |

## `general` (8)

| Key | Label | Type and Range | Reset | Tier |
|---|---|---|---|---|
| `general.gaps_in` | Gaps between windows | int 0..50 (step 2) | yes | `apply` |
| `general.gaps_out` | Gaps at the screen edge | int 0..100 (step 5) | yes | `apply` |
| `general.border_size` | Window border width | int 0..20 (step 1) | yes | `apply` |
| `general.col.active_border` | Border of the active window | color (hex or named) | yes | `apply` |
| `general.col.inactive_border` | Border of other windows | color (hex or named) | yes | `apply` |
| `general.resize_on_border` | Resize by dragging borders | bool (`on`/`off`) | yes | `apply` |
| `general.snap.enabled` | Snapping for floating windows | bool (`on`/`off`) | yes | `apply` |
| `general.allow_tearing` | Screen tearing | bool (`on`/`off`) | yes | `apply` |

## `gesture` (1)

| Key | Label | Type and Range | Reset | Tier |
|---|---|---|---|---|
| `gesture.workspace_swipe` | Swipe between workspaces | choice: `off`, `3`, `4` | no | `apply` |

## `idle` (2)

| Key | Label | Type and Range | Reset | Tier |
|---|---|---|---|---|
| `idle.lock` | Lock when idle for | seconds | no | `apply` |
| `idle.screensaver` | Screensaver when idle for | seconds | no | `apply` |

## `input` (19)

| Key | Label | Type and Range | Reset | Tier |
|---|---|---|---|---|
| `input.sensitivity` | Pointer speed | float -1.0..1.0 (step 0.1) | yes | `apply` |
| `input.accel_profile` | Pointer acceleration | choice: `adaptive`, `flat` | yes | `apply` |
| `input.left_handed` | Left-handed mouse | bool (`on`/`off`) | yes | `apply` |
| `input.natural_scroll` | Natural scrolling on the mouse | bool (`on`/`off`) | yes | `apply` |
| `input.scroll_factor` | Mouse scroll speed | float 0.1..2.0 (step 0.1) | yes | `apply` |
| `input.follow_mouse` | Focus follows the pointer | choice: `on`, `off` | yes | `apply` |
| `input.touchpad.natural_scroll` | Natural scrolling on the touchpad | bool (`on`/`off`) | yes | `apply` |
| `input.touchpad.scroll_factor` | Touchpad scroll speed | float 0.1..2.0 (step 0.1) | yes | `apply` |
| `input.touchpad.tap_to_click` | Tap to click | bool (`on`/`off`) | yes | `apply` |
| `input.touchpad.tap_and_drag` | Tap and drag | bool (`on`/`off`) | yes | `apply` |
| `input.touchpad.drag_lock` | Drag lock | choice: `on`, `off` | yes | `apply` |
| `input.touchpad.disable_while_typing` | Touchpad off while typing | bool (`on`/`off`) | yes | `apply` |
| `input.touchpad.clickfinger_behavior` | Two-finger click as right click | bool (`on`/`off`) | yes | `apply` |
| `input.touchpad.middle_button_emulation` | Middle click with both buttons | bool (`on`/`off`) | yes | `apply` |
| `input.touchpad.drag_3fg` | Three-finger drag | choice: `off`, `3`, `4` | yes | `apply` |
| `input.repeat_rate` | Key repeat rate | int 1..100 (step 5) | yes | `apply` |
| `input.repeat_delay` | Key repeat delay | int 100..2000 (step 50) | yes | `apply` |
| `input.numlock_by_default` | Num Lock at startup | bool (`on`/`off`) | yes | `apply` |
| `input.kb_layout` | Keyboard layout | layouts | no | `confirm` |

## `keyboard` (5)

| Key | Label | Type and Range | Reset | Tier |
|---|---|---|---|---|
| `keyboard.caps_lock` | Caps Lock | choice: `default`, `escape`, `ctrl`, `super`, `backspace`, `swap_escape`, `swap_ctrl`, `off` | no | `confirm` |
| `keyboard.swap_alt_super` | Alt and Super swapped | choice: `on`, `off` | no | `confirm` |
| `keyboard.swap_ctrl_alt` | Left Ctrl and left Alt swapped | choice: `on`, `off` | no | `confirm` |
| `keyboard.compose` | Compose key | choice: `default`, `ralt`, `rsuper`, `rctrl`, `menu` | no | `apply` |
| `keyboard.layout_switch` | Keys that switch layout | choice: `both_alts`, `alt_shift`, `super_space`, `ctrl_shift`, `caps_lock` | no | `apply` |

## `misc` (3)

| Key | Label | Type and Range | Reset | Tier |
|---|---|---|---|---|
| `misc.focus_on_activate` | Apps may take focus | bool (`on`/`off`) | yes | `apply` |
| `misc.middle_click_paste` | Middle-click paste | bool (`on`/`off`) | yes | `apply` |
| `misc.vrr` | Variable refresh rate | choice: `off`, `on`, `fullscreen` | yes | `apply` |

## `scrolling` (1)

| Key | Label | Type and Range | Reset | Tier |
|---|---|---|---|---|
| `scrolling.column_width` | Column width in the scrolling layout | float 0.1..1.0 (step 0.1) | yes | `apply` |

## `xwayland` (1)

| Key | Label | Type and Range | Reset | Tier |
|---|---|---|---|---|
| `xwayland.force_zero_scaling` | Unscaled XWayland apps | bool (`on`/`off`) | yes | `apply` |
