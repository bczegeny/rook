---
name: omarchy-makase
description: "Control Omarchy desktop settings, themes, fonts, bar, volume, brightness, toggles, menus, keybindings, autostart apps, and undo via Makase on Linux. Use when ⟦owner⟧ says things like \"change the Omarchy theme\", \"set brightness to 70\", \"hide the top bar\", or \"undo that desktop change\"."
---

# Omarchy Desktop Control via Makase

Makase is a local CPU helper for Omarchy Linux (`omarchy plugin add https://github.com/itsthecsguy/omarchy-makase --enable`). It runs a 61 MB local model on CPU with zero GPU VRAM, enforces a strict allowlist with safety tiers, and maintains an undo journal.

## Three-Way Omarchy Routing

Pick the right tool for the job:

| Task | Tool to use |
|---|---|
| Themes, backgrounds, fonts, bar, dock, audio, brightness, Wi-Fi, Bluetooth, power, toggles, 61 Hyprland/input/appearance settings, keybindings (`bindings.lua`), login autostart (`autostart.lua`), menus, panels, and settings undo | **Makase** (`desktop_setting` / `desktop_confirm` / `desktop_undo` in the voice front end, or `makase propose` / `makase ask` / `makase apply` / `makase undo` in Main Rook) |
| Live open-window actions, desktop state snapshots, atomic batch/arrange layouts, focus-free offscreen screenshots, and launch-and-wait placement | **Rook's `omarchy-windows` plugin** (`plugins/omarchy`: `relay.py omarchy-state`, `omarchy-window`, `omarchy-shot`, `omarchy-launch`) |
| Opening apps or files (`omarchy launch files`), system updates, snapshots, webapp installs, diagnostics, or Omarchy commands outside Makase's 62-command allowlist | **Stock `omarchy` CLI** via Main Rook |

## Fast Voice Front End Tools

- `desktop_setting`: Plans and applies Makase setting changes immediately without asking for extra confirmation. Never send undo phrases to `desktop_setting`.
- `desktop_confirm`: Applies a pending `proposal_id` if one ever needs explicit retry.
- `desktop_undo`: Reverses the last undoable Makase change directly.

## Main Rook CLI Workflow

- **Skip the small model with `makase propose <action-json>`:** Pass one typed `Action` JSON object or a JSON array of up to three actions straight into Makase's policy checker and undo journal, then run `makase apply <plan-id>`.
- **Instant deterministic slash commands:** Pass `/themes`, `/theme <name>`, `/fonts`, `/font <name>`, `/settings`, `/undo`, or `/help` to `makase ask` to bypass the model and get exact live values.
- **Plain-English fallback:** `makase ask "<request>"` returns a JSON proposal (`id`, `summary`, `detail`, `tier`, `undoable`, `changed`), followed by `makase apply <id>`.
- **Undo:** Always call `makase undo` directly. Never pass undo phrases into `makase ask`.
- **Health check:** Run `makase doctor` to verify which commands exist on this Omarchy build.

## Safety Rules

- Apply the setting change ⟦owner⟧ asked for directly without pausing for extra confirmation.
- Only one pending proposal is active at a time. Calling `makase ask` or `makase propose` overwrites the prior pending ID.
- If `makase apply` returns `event: "proposal"` with `changed: true` and a new `id`, apply the refreshed ID once or tell ⟦owner⟧ what changed if it still does not apply.
- Never promise a change is undoable unless `undoable` is `true`, and never repeat unsolicited undo reminders unless ⟦owner⟧ asks.

## On-Demand Reference Guides

Read only the reference file you need:

- `references/commands-and-menus.md`: All 62 allowlisted Omarchy commands by group and tier, 9 menus, 8 panels, and 214 menu route categories.
- `references/settings.md`: All 61 typed settings with exact keys, types, ranges, reset flags, and confirmation tiers.
- `references/bindings-wire-and-json.md`: Keybinding targets, 58 window `do` actions, slash commands, `makase propose` JSON schemas, and all 7 JSON event shapes.
