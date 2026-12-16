# Makase Keybindings, Autostart, Slash Commands, and JSON Contract (v0.4.2)

## Keybindings and Autostart

- `bind` adds a keybinding to `~/.config/hypr/bindings.lua` (`confirm` tier, undo removes the marked line).
- `unbind` removes a keybinding (`confirm` tier, undo restores the line).
- `start` adds a login autostart entry to `~/.config/hypr/autostart.lua` (`confirm` tier, undo removes the marked line).
- Every Makase action is constrained to typed `Action` variants. There is no raw shell execution.

### Keybinding Targets (`BindTarget`)

| `kind` | `value` example | Meaning |
|---|---|---|
| `omarchy` | `"browser"` | Omarchy default launcher (`browser`, `terminal`, `editor`, `nautilus`, `spotify`, `signal`, `1password`) |
| `launch` | `"spotify"` | Desktop app command name |
| `webapp` | `"https://youtube.com"` | HTTPS URL opened as a web app (`162` built-in webapp aliases) |
| `tui` | `"btop"` | Terminal app launched in the default terminal |
| `menu` | `"system.suspend"` | Omarchy menu route |
| `panel` | `"omarchy.network"` | Omarchy shell panel ID |
| `key` | `"HOME"` or `"CTRL + LEFT"` | Remap to another key press |
| `do` | `"close-window"` | Hyprland window action from the 58-item `do` list (keybindings only, never runs live on open windows) |
| `run` | `["toggle", "nightlight"]` | Any allowlisted Omarchy command |

### Special Keys (29)

`RETURN`, `SPACE`, `TAB`, `ESCAPE`, `BACKSPACE`, `DELETE`, `INSERT`, `HOME`, `END`, `PAGEUP`, `PAGEDOWN`, `LEFT`, `RIGHT`, `UP`, `DOWN`, `COMMA`, `PERIOD`, `SLASH`, `BACKSLASH`, `SEMICOLON`, `APOSTROPHE`, `GRAVE`, `MINUS`, `EQUAL`, `BRACKETLEFT`, `BRACKETRIGHT`, `PRINT`, `CAPSLOCK`, `MENU`

### Window Actions for Keybindings (`do`, 58 actions)

These are valid only inside `bind` targets. For live open-window moves, resizing, floating, centering, or focus, use Rook's `plugins/omarchy` `window` tool (`relay.py omarchy-window`).

`close-window`, `close-all-windows`, `fullscreen`, `maximize`, `toggle-floating`, `toggle-split`, `pop-window`, `minimize`, `focus-left`, `focus-right`, `focus-up`, `focus-down`, `swap-left`, `swap-right`, `swap-up`, `swap-down`, `wider`, `narrower`, `taller`, `shorter`, `next-window`, `previous-window`, `next-workspace`, `previous-workspace`, `last-workspace`, `next-monitor`, `previous-monitor`, `window-to-left-monitor`, `window-to-right-monitor`, `scratchpad`, `window-to-scratchpad`, `toggle-group`, `cycle-layout`, `color-picker`, `show-keybindings`, `play-pause`, `next-track`, `previous-track`, `workspace-1`, `window-to-workspace-1`, `workspace-2`, `window-to-workspace-2`, `workspace-3`, `window-to-workspace-3`, `workspace-4`, `window-to-workspace-4`, `workspace-5`, `window-to-workspace-5`, `workspace-6`, `window-to-workspace-6`, `workspace-7`, `window-to-workspace-7`, `workspace-8`, `window-to-workspace-8`, `workspace-9`, `window-to-workspace-9`, `workspace-10`, `window-to-workspace-10`

## Zero-Model Slash Commands

Passing a slash command to `makase ask` skips the 61 MB model and returns deterministic output immediately:

- `/themes` or `/theme` lists installed themes and shows the active one.
- `/theme <name>` plans switching directly to that theme.
- `/fonts` or `/font` lists installed fonts.
- `/font <name>` plans switching directly to that font.
- `/settings` lists all 61 typed settings and their current values.
- `/undo` routes directly to `makase undo`.
- `/help` or `/?` prints available slash commands.
- `/colors`, `/color <name> <color>`, and `/reset` work on Omarchy builds that expose theme color overrides.

## Direct Action Bypass (`makase propose <action-json>`)

Main Rook can bypass the 61 MB local model completely and still run through Makase's policy checker, safety tiers, and undo journal by passing one `Action` JSON object or a JSON array of up to three `Action` objects:

```bash
makase propose '{"type":"cmd","argv":["theme","set","kanagawa"]}'
makase propose '{"type":"set","key":"general.gaps_in","to":"up 50%"}'
makase propose '{"type":"bind","keys":"SUPER + N","label":"Night light","target":{"kind":"run","value":["toggle","nightlight"]}}'
makase propose '{"type":"unbind","keys":"SUPER + N"}'
makase propose '{"type":"start","program":"slack"}'
```

Batch up to three changes in one proposal with a JSON array:

```bash
makase propose '[{"type":"set","key":"decoration.rounding","to":"12"},{"type":"cmd","argv":["toggle","nightlight"]}]'
```

Then apply the returned `id` with `makase apply <plan-id>`.

## JSON Output Contract (7 Events)

Every `makase` CLI subcommand prints a single JSON object with an `event` field:

- `proposal`: `id`, `summary`, `detail`, `tier` (`"apply"` or `"confirm"`), `undoable`, `changed`.
- `applied`: `id`, `summary`, `undoable`.
- `undone`: `summary`.
- `question`: `question` (the request was ambiguous).
- `handoff`: `reason` (outside Makase's allowlist, handle via Rook's `window` tool or stock `omarchy` CLI).
- `error`: `message`.
- `setup`: setup status output.

## Critical Protocol Rules

- **Never send undo phrases to `makase ask`:** `makase ask` executes recognized undo phrases immediately instead of returning a proposal. Always use `desktop_undo` or `makase undo` directly.
- **One active pending plan:** Calling `makase ask` or `makase propose` again overwrites the previous pending plan ID.
- **Check `changed: true` on `makase apply`:** `makase apply <plan-id>` can exit `0` and return a new `proposal` with `changed: true` if desktop state shifted before apply. Always ask the owner again before applying the new ID.
- **Undo walks backward:** `makase undo` reverses the last undoable change recorded in Makase's journal. Non-undoable actions (such as lock, suspend, or restart) report `undoable: false`.
