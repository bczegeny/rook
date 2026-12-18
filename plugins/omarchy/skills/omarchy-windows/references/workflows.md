# Omarchy Windows Workflows and Schemas

## 1. One-Call Desktop State (`omarchy-state`)

```bash
relay.py omarchy-state
relay.py omarchy-state --scope visible
relay.py omarchy-state --workspace 4
relay.py omarchy-state --text
```

Key fields in the JSON output:

- `monitors`: sorted left-to-right with `name`, `focused`, `x`, `y`, `width`, `height`, `scale`, `logical_width`, `logical_height`, and `active_workspace`. Compare `logical_width` and `logical_height` before placing windows so companion bar displays are never picked as a main workspace.
- `windows`: includes `address`, `stable_id`, `class`, `title`, `proc` (foreground command inside terminals with secrets redacted), `workspace_id`, `workspace_name`, `monitor`, `visible`, `focused`, `at`, `size`, `floating`, `fullscreen`, and `pid`.
- `trees`: readable dwindle split expression for each visible workspace (for example `"0xabc1 | 0xdef3"`).
- `layout`, `recording`, `cursor`, `active_workspace`, and `active_window`.

## 2. Atomic Batch (`omarchy-window batch`)

Packs multiple operations into one `hyprctl --batch` compositor frame (Hyprland 0.57+ Lua `hl.dsp.*` with automatic legacy fallback), skipping redundant focus switches and restoring the prior focused window at the end of the frame unless `restore_focus` is false or the last op is `focus`.

JSON payload via stdin or `window_batch`:

```json
{
  "ops": [
    {"op": "move", "target": "Slack", "monitor": "eDP-1"},
    {"op": "split", "target": "0xabc1"},
    {"op": "swap", "target": "0xabc1", "direction": "r"},
    {"op": "resize", "target": "0xabc1", "dx": 160, "dy": 0}
  ],
  "restore_focus": true
}
```

Compact CLI string ops are also accepted:

```bash
relay.py omarchy-window batch "split 0xabc1" "swap 0xabc1 r" "resize 0xabc1 +160 0"
relay.py omarchy-window batch --dry-run "move 0xabc1 3" "focus 0xdef3"
```

Supported ops: `split`, `swap` (`direction: l|r|u|d`), `move` (`workspace`, `monitor`, or `direction`, plus optional `follow`), `resize` (`width`/`height` or `size: "1280x800"` or relative `dx`/`dy`), `float` (`mode: toggle|set|unset`), `fullscreen` (`mode: fullscreen|maximized`), `center`, `focus` (`target` or `direction`), and `close`.

## 3. Declarative Dwindle Arrange (`omarchy-window arrange`)

Builds a target dwindle layout tree in one atomic compositor frame using an invisible staging workspace (`special:rook_arrange_stage`), restoring focus at the end and recovering staged windows automatically if Hyprland rejects the batch.

Syntax:

- `|` creates side-by-side columns.
- `/` stacks windows vertically inside a column.
- `(...)` groups subtrees.
- `:weight` sets relative width or height ratio (for example `code:65 | (alacritty/chromium):35`).
- `rest` or `*` places all other tiled windows on the target workspace into that slot.

Examples:

```bash
relay.py omarchy-window arrange "0xabc1:65 | 0xdef3:35" --workspace 1
relay.py omarchy-window arrange "T3Code | (Slack/Discord)" --workspace 5 --append-rest
relay.py omarchy-window arrange "code/alacritty | chromium" --dry-run
```

## 4. Focus-Free Offscreen Screenshots (`omarchy-shot`)

Captures to PNG without switching workspaces, stealing focus, or touching the clipboard:

```bash
relay.py omarchy-shot --window Slack
relay.py omarchy-shot --window 0x564c7523de60 --scale 1600
relay.py omarchy-shot --workspace 4
relay.py omarchy-shot --monitor DP-2
relay.py omarchy-shot --region 0,0,1280,720
```

- Visible windows use `grim -g` and return `mode: "window-visible"`.
- Hidden windows on inactive workspaces use `grim -T <stableId>` and return `mode: "window-offscreen"`.
- Hidden workspaces capture each window via `grim -T <stableId>` and composite them onto the monitor's logical dimensions (`mode: "workspace-offscreen"`).
- Pass `--peek` only when an idle offscreen window refuses `grim -T` and a brief switch-and-restore is acceptable.
- Captures stay inside the private `rook-shots` runtime directory and honor Rook's `screenshots` and dark mode settings.
- Read the returned `path` directly with your file-reading tool.

## 5. Launch and Wait (`omarchy-launch`)

Launches a single app name, http(s) URL, or TUI app cleanly with no shell interpolation and waits for the Hyprland window address:

```bash
relay.py omarchy-launch --url https://example.com --wait
relay.py omarchy-launch --app spotify --wait --timeout 10
relay.py omarchy-launch --tui btop --wait
```

Use the returned `window.address` immediately in `omarchy-window` (`move_monitor`, `batch`, or `arrange`) in the same turn.
