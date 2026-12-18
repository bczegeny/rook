---
name: omarchy-windows
description: "Inspect live Hyprland monitors and windows, run atomic multi-window batches and declarative dwindle layouts, take focus-free offscreen window or workspace screenshots, and launch apps or URLs and wait for their window address on Omarchy Linux. Use when ⟦owner⟧ says things like \"arrange my windows\", \"move Slack to my main monitor\", \"take a screenshot of that window\", \"what is open on workspace 4\", or \"open this URL on the left\"."
---

# Omarchy Live Windows, State, Offscreen Capture, and Launch

Use this plugin for live Hyprland desktop state, window tiling, offscreen screenshots, and launch-and-wait placement. Keep system settings, themes, fonts, bar toggles, keybindings, and autostart in `omarchy-makase` (`makase`).

## Four Relay Commands

Run all commands through `relay.py` (never guess monitor sizes or switch workspaces just to peek):

- **One-call state (`relay.py omarchy-state`):** Returns JSON with every monitor (physical and logical dimensions, position, scale, focused flag, active workspace), all windows (hex address, `stable_id`, class, title, running `/proc` command, workspace, monitor name, geometry), active window, cursor, layout (`dwindle`), recording status, and dwindle split trees. Run this first whenever monitor size, workspace layout, or window addresses matter.
- **Atomic window control (`relay.py omarchy-window`):** Supports single actions (`list`, `focus`, `move_workspace`, `move_monitor`, `float`, `fullscreen`, `center`, `resize`, `swap`, `split`, `close`, `undo`), **`batch`** (pack multiple ops into one atomic `hyprctl --batch` compositor frame with automatic focus restore), and **`arrange`** (declarative dwindle tree layout using `|` columns, `/` stacks, `(...)`, and `:weight` ratios in one frame).
- **Focus-free offscreen screenshots (`relay.py omarchy-shot`):** Captures a window (`--window ADDR|QUERY`), workspace (`--workspace ID|NAME`), monitor (`--monitor NAME`), or region (`--region X,Y,W,H`) to a private PNG inside `rook-shots` without touching the clipboard, switching workspaces, or stealing focus. Respects Rook's `screenshots` setting and dark mode automatically. Offscreen windows use `grim -T <stableId>`, and offscreen workspaces composite their windows onto the monitor's logical dimensions. Only pass `--peek` if offscreen capture fails and ⟦owner⟧ is fine with a brief workspace switch.
- **Launch and wait (`relay.py omarchy-launch`):** Launches a single app (`--app`), http(s) URL (`--url`), or TUI app (`--tui`) and with `--wait` polls until the new Hyprland window maps, returning its address and geometry immediately so you can move, resize, or arrange it in the same turn. CLI launches go through normal permission checks.

## Voice Front End Parity

When Realtime Rook is active, the same capabilities are available as local tools: `desktop_state`, `window`, `window_batch`, `window_arrange`, and `launch_app`, while `look_at_screen` also uses `grim -T` for offscreen named windows.

## Safety Rules

- Always inspect `omarchy-state` before picking a monitor so small companion displays are never confused with the primary monitor.
- Never run `hyprctl reload` from these commands.
- Password manager windows (`1Password`, `Bitwarden`, `KeePassXC`, keyrings) are blocked from screenshot capture automatically.
- Keep `omarchy-makase` for settings, themes, fonts, keybindings, and autostart, and keep `omarchy-windows` for live windows and captures.

## On-Demand Reference

Read `references/workflows.md` for exact CLI flags, `batch` JSON schemas, `arrange` DSL examples, and `omarchy-shot` options.
