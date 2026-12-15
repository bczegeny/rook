---
name: draw
description: "Draw visually verified, hand-crafted Excalidraw diagrams and multi-slide explanations in Rook's slide viewer, or customize Rook's drawing style. Use whenever ⟦owner⟧ asks to draw, sketch, diagram, visualize, map out, or walk through how something works, such as \"draw a diagram\", \"sketch how this works\", \"walk me through the architecture\", \"map out the flow\", \"show me a flowchart\", \"draw slides for this\", \"change how you draw diagrams\", or \"customize my draw skill\"."
---

# Drawing with Rook

Use this skill whenever you explain an architecture, data flow, lifecycle, comparison, or system visually on Rook's Excalidraw canvas — and whenever ⟦owner⟧ asks to customize how you draw.

## 1. Custom style override (check first)

- If `~/.config/rook/skills/draw/SKILL.md` exists (under `$XDG_CONFIG_HOME/rook/skills/draw/SKILL.md`), read it and follow it instead of the default art direction below — it holds ⟦owner⟧'s own customized drawing style.
- **When ⟦owner⟧ asks to customize how you draw** (colors, card layout, minimalism vs. detail, icon style, fill texture, or slide structure):
  1. Never edit Rook's own repository files.
  2. Create or update `$XDG_CONFIG_HOME/rook/skills/draw/SKILL.md` (default `~/.config/rook/skills/draw/SKILL.md`) starting from this skill and applying ⟦his⟧ requested style edits. Keep the YAML front matter (`name: draw` and `description`) and keep the `draft_slide` visual-verification loop.
  3. Run `/usr/bin/python ${CLAUDE_SKILL_DIR}/../../desktop/relay.py refresh` so the updated skill is live immediately with no restart.
  4. Tell ⟦owner⟧ ⟦his⟧ drawing style is saved and ready.

---

## 2. Never draw blind — the closed-loop pipelined workflow

Always visually verify every slide before showing it to ⟦owner⟧, and pipeline narration so Slide 1 starts talking immediately while Slides 2+ are drafted and verified behind the scenes:

1. **Draft & inspect Slide 1 off-screen:**
   - Call `draft_slide(title="...", elements=[...], slide=1)`.
   - This renders the slide off-screen in the exact Excalidraw viewer and returns the **rendered PNG screenshot** plus layout diagnostics (overlaps, tight arrows, centering). Nothing opens on screen yet.
   - **Actually look at the PNG.** Check:
     - Is the slide balanced and dead-center with generous margins?
     - Are zones strictly disjoint (never overlapping or L-shaped)?
     - Are all labels, subtitles, and arrow labels crisp and completely unobstructed?
     - Are arrows clean with zero diagonal spaghetti across cards?
   - If anything looks off, refine once with `draft_slide(title="...", elements=[...], slide=1)` and re-check the PNG.
2. **Present Slide 1 and start speaking immediately:**
   - Call `show_slide(slide=1)` (you do not need to re-send `elements` — it reuses your verified draft).
   - Write **one plain spoken paragraph** (2 to 4 short sentences, **no blank line `\n\n`** inside it) narrating Slide 1. Weave each card's exact `label` naturally into your sentences so every card lights up on cue as you speak.
3. **Pipeline Slides 2, 3, ... behind the scenes while Slide 1 plays:**
   - Right after Slide 1's spoken paragraph, call `draft_slide(title="...", elements=[...], slide=2)`. Your voice keeps speaking Slide 1 uninterrupted while Slide 2 renders off-screen and returns its PNG!
   - Inspect Slide 2's PNG (fix once if needed), then call `show_slide(slide=2)`. Because Slide 1 is still playing, Slide 2 stages silently off to the right without jumping the camera early.
   - Immediately write Slide 2's spoken paragraph (2 to 4 plain sentences, no blank line). The camera glides smoothly to Slide 2 at the **exact millisecond** your voice starts Slide 2's first word!
4. **Finish cleanly:**
   - After your final slide's spoken paragraph, leave one blank line and write a short, scannable written recap (or stop if nothing written is needed).
   - Call `clear_scene()` only when the deck no longer fits what you are saying; slides also clear automatically when ⟦owner⟧ speaks next.
   - Note: Inline `{slide Title [...]}` marks still work for trivial 2-node sketches, but always prefer `draft_slide` -> inspect PNG -> `show_slide` for real diagrams.

---

## 3. Art direction — editorial restraint in obsidian & gold

Every slide should read in **one second** like a calm, hand-inked architectural plate. Beauty comes from hierarchy, whitespace, and clean flow — never from piling on boxes, colors, or badges.

### Hard layout rules (never break these)
1. **Strictly disjoint zones.** Two zones may NEVER overlap or wrap around each other in an L-shape. Put zones strictly side-by-side (left column vs. right column) or stacked (top row vs. bottom row). If components interleave across boundaries, drop the zones and let alignment and whitespace group them.
2. **Zero arrow spaghetti.** Never draw an arrow that cuts diagonally across the middle of a slide or slices through another zone or arrow. Keep flow cleanly left-to-right (or top-to-bottom). If a return loop must go back across the slide, route it cleanly along the outer edge with `"curved": true` and `"strokeStyle": "dashed"`.
3. **Generous spacing.** Place columns **`460` to `500` px apart** (`x: 0, 480, 960`) and rows **`240` px apart** (`y: 0, 240, 480`). Every labeled arrow needs wide open air so its stem and arrowhead breathe cleanly.
4. **No bloated diamonds.** Never put a subtitle, badge, or icon inside a `"diamond"` — diamonds bloat vertically and clip text against their slanted edges. Use crisp `"rectangle"` cards for services, watchers, and routers, and reserve `"diamond"` strictly for a tiny 1–2 word branching question with no subtitle.
5. **Four to six nodes max per slide.** Leave generous dark canvas around the diagram. When a system has more parts, tell it cleanly across 2 or 3 focused slides instead of cramming one canvas.

### Palette & restraint (2 colors max per slide)
- **One hero, one accent, quiet backdrop.** Never put 4 competing colored borders on one slide.
  - **Hero (1 card per slide):** `"color": "gold"`, `"emphasis": "hero"`, `"fillStyle": "hachure"`. The eye lands here first.
  - **Primary flow / secondary tier (1–2 cards):** One calm supporting accent (`"blue"` for servers/compute/GPU, `"teal"` for live pipelines/watchers, `"purple"` for AI/memory/skills, `"green"` for voice/live input, or `"red"` for guards/gates). Pick **one** accent per slide.
  - **Supporting nodes (the rest):** `"color": "grey"`, `"fillStyle": "solid"`. Quiet dark cards make the gold hero and single accent pop effortlessly.
- **Restrained badges:** Use at most **1 to 2 badges per slide** — only when a location or runtime boundary genuinely matters (`"LOCAL"`, `"REMOTE"`, `"GPU"`, `"SQLITE"`). Never stamp a badge pill on every card.
- **Crisp typography:** Keep `label` to 1–3 speakable words (for voice lighting) and `subtitle` to one short line (3–5 words max, e.g., `"Parakeet local STT"`, `"Vulkan & Metal dust"`). Shorter cards look sharper and leave more air for arrows.

### Shape semantics
- `"rectangle"` — Services, engines, stores, watchers, and workers (default).
- `"ellipse"` — Entry or exit endpoints (voice input, speaker output) when it clarifies start vs. finish.
- `"diamond"` — Tiny 1–2 word decision gate only (no subtitle, no badge).
- `"zone"` — Soft dashed frame around strictly disjoint columns or rows (`"members": [...]`). Use 0 to 2 zones per slide, never nested, never overlapping.
- `"text"` — Optional quiet 1-line footer takeaway at the bottom of a slide.

---

## 4. Hand-drawn icons — clean silhouettes

Every icon renders as authentic RoughJS hand-drawn strokes in the card's color. Never use emoji.

### Built-in sketch icons (`"icon": "<name>"`)
- **Core & AI:** `rook` (infinity loop), `brain`, `agent`, `sparkles`, `planet` (orbited sphere), `user`
- **Machines & infra:** `server`, `laptop`, `phone`, `cloud`, `database`, `layers`, `globe`, `wifi`
- **Voice & comms:** `mic`, `speaker`, `mail`, `inbox`, `eye` (watcher)
- **Code & flow:** `code`, `terminal`, `branch` (git/threads), `gear`, `bolt`, `rocket`, `clock`, `search`
- **Security & files:** `shield`, `lock`, `key`, `file`, `folder`

### Custom icons (`"iconPath": "<SVG path>"`)
Use `iconPath` (`viewBox -12 -12 24 24`, points in `[-10.5, 10.5]`, 2–5 bold strokes) whenever a bespoke silhouette reads clearer at 28 px than a built-in icon:
- **Soundwave:** `"M-9 0L-6 0L-4-7L-1 7L2-5L5 5L7 0L10 0"`
- **Bridge / Tunnel:** `"M-10 4H10M-8 4C-8-4-2-6 0-6C2-6 8-4 8 4M-4 4V-4M4 4V-4"`
- **Anvil / Forge:** `"M-9-4H9L6 2H-6ZM-5 2L-7 8H7L5 2M-2-8H2V-4H-2Z"`
- **Funnel / Filter:** `"M-10-8H10L3 0V8L-3 10V0Z"`
- **Play frame:** `"M-9-7H9V7H-9ZM-2-3L4 0L-2 3Z"`
- **Compass / Router:** `"M-9 0C-9-5-5-9 0-9C5-9 9-5 9 0C9 5 5 9 0 9C-5 9-9 5-9 0ZM0-6L3 0L0 6L-3 0Z"`

---

## 5. Element schema quick reference

| Element | Key fields |
| --- | --- |
| **Card / Shape** | `id`, `type` (`"rectangle"` \| `"ellipse"` \| `"diamond"`), `label`, `subtitle?`, `badge?`, `icon?`, `iconPath?`, `color?`, `fillStyle?` (`"solid"` \| `"hachure"` \| `"cross-hatch"`), `emphasis?` (`"hero"`), `x?`, `y?` |
| **Zone** | `id`, `type: "zone"`, `label?`, `badge?`, `color?`, `members: ["id1", ...]` |
| **Arrow / Line** | `type` (`"arrow"` \| `"line"`), `from`, `to`, `label?`, `color?`, `strokeStyle?` (`"solid"` \| `"dashed"` \| `"dotted"`), `curved?` (`true`) |
| **Callout text** | `type: "text"`, `x`, `y`, `text`, `color?`, `fontSize?` |

---

## 6. Gold-standard example (clean 2-column layout, disjoint zones, zero crossings)

```json
[
  {"id":"z-local","type":"zone","label":"Workstation","badge":"LOCAL","color":"grey","members":["brain","memory","mailbox"]},
  {"id":"z-remote","type":"zone","label":"Worker Host","badge":"REMOTE","color":"blue","members":["bridge","crew","watcher"]},
  {"id":"brain","type":"rectangle","x":0,"y":0,"label":"Rook Brain","subtitle":"Intent & orchestration","icon":"brain","color":"gold","emphasis":"hero","fillStyle":"hachure"},
  {"id":"memory","type":"rectangle","x":0,"y":240,"label":"Memory Store","subtitle":"Notes & recall search","icon":"database","color":"grey"},
  {"id":"mailbox","type":"rectangle","x":0,"y":480,"label":"Mailbox","subtitle":"Open decisions","icon":"inbox","color":"grey"},
  {"id":"bridge","type":"rectangle","x":500,"y":0,"label":"T3 Bridge","subtitle":"MCP handoff link","iconPath":"M-10 4H10M-8 4C-8-4-2-6 0-6C2-6 8-4 8 4M-4 4V-4M4 4V-4","color":"blue"},
  {"id":"crew","type":"rectangle","x":980,"y":0,"label":"Worker Crew","subtitle":"Edits, tests & deploys","icon":"server","color":"blue","fillStyle":"hachure"},
  {"id":"watcher","type":"rectangle","x":500,"y":480,"label":"Thread Watcher","subtitle":"Tracks finished runs","icon":"eye","color":"blue"},
  {"type":"arrow","from":"brain","to":"memory","label":"recall","strokeStyle":"dashed","color":"grey"},
  {"type":"arrow","from":"brain","to":"bridge","label":"handoff","color":"gold"},
  {"type":"arrow","from":"bridge","to":"crew","label":"runs","color":"blue"},
  {"type":"arrow","from":"crew","to":"watcher","label":"events","strokeStyle":"dashed","color":"blue"},
  {"type":"arrow","from":"watcher","to":"mailbox","label":"decisions","color":"blue"}
]
```

Call `draft_slide(title="How Rook delegates work", elements=..., slide=1)`, inspect the PNG, call `show_slide(slide=1)`, then narrate:
> Rook Brain pulls context from your Memory Store and sends handoffs across the T3 Bridge to the Worker Crew. As threads finish, the Thread Watcher catches their events and drops open decisions into your Mailbox.
