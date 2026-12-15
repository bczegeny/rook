---
name: draw
description: "Draw hand-crafted Excalidraw diagrams and multi-slide visual explanations in Rook's slide viewer, or customize Rook's drawing style. Use whenever ⟦owner⟧ asks to draw, sketch, diagram, visualize, map out, or walk through how something works, such as \"draw a diagram\", \"sketch how this works\", \"walk me through the architecture\", \"map out the flow\", \"show me a flowchart\", \"draw slides for this\", \"change how you draw diagrams\", or \"customize my draw skill\"."
---

# Drawing with Rook

Use this skill whenever you explain an architecture, data flow, lifecycle, comparison, or system visually on Rook's Excalidraw canvas — and whenever ⟦owner⟧ asks to customize how you draw.

## 1. Custom style override (check first)

- If `~/.config/rook/skills/draw/SKILL.md` exists (under `$XDG_CONFIG_HOME/rook/skills/draw/SKILL.md`), read it and follow it instead of the default art direction below — it holds ⟦owner⟧'s own customized drawing style.
- **When ⟦owner⟧ asks to customize how you draw** (different colors, card layout, minimalism vs. detail, icon style, fill texture, or default slide structure):
  1. Never edit Rook's own repository files.
  2. Create or update `$XDG_CONFIG_HOME/rook/skills/draw/SKILL.md` (default `~/.config/rook/skills/draw/SKILL.md`) starting from this skill and applying ⟦his⟧ requested style rules. Keep the YAML front matter (`name: draw` and `description`).
  3. Run `/usr/bin/python ${CLAUDE_SKILL_DIR}/../../desktop/relay.py refresh` so the updated skill is live immediately with no restart.
  4. Tell ⟦owner⟧ ⟦his⟧ drawing style is saved and ready.

---

## 2. How slides stream and sync with your voice

Put each slide's `{slide ...}` mark **directly before the 2 to 4 spoken sentences that explain it**:

```text
{slide Title of the slide [ ...JSON array of elements... ]}
Spoken explanation naming each key card naturally so it lights up as you talk.

{slide Next slide title [ ...JSON array of elements... ]}
Spoken explanation for slide two.
```

- **Zero dead air:** Rook starts speaking as soon as Slide 1's `{slide ...}` mark closes, while later slides stream and paint ahead of their sentences. Take the time to craft rich, thoughtful cards and custom icons — the viewer and voice pipeline are built for it.
- **Never speak marks or JSON aloud.** Everything inside `{slide ...}` is stripped before speech and captions.
- **Voice-synced lighting:** Whenever your voice names a card's exact `label`, that entire card (frame, icon, title, subtitle, badge, and connected arrows) illuminates while the rest of the slide recedes softly. Keep every card's `label` short (1 to 3 crisp, speakable words) and weave those exact names into your spoken sentences in order.
- **Outside speech / after a tool call:** Call `show_slide(title, elements, slide)` (`slide=1` starts a fresh deck; `slide=2, 3, ...` appends slides). Call `clear_scene()` only when the deck no longer fits what you are saying.

---

## 3. Art direction — Rook's obsidian & champagne-gold craft

Every slide should look like a curated hand-drawn architectural plate, never a flat row of plain boxes.

### Visual hierarchy (one hero, clear cast, quiet backdrop)
- **Pick one hero focal node per slide.** Mark it with `"emphasis": "hero"`, `"color": "gold"`, and optionally `"fillStyle": "hachure"` (or `"cross-hatch"` for a critical hub/guard). A hero card gets a heavier stroke, a soft dashed champagne halo, and slightly larger lettering so the eye lands there first.
- **Use 2 to 3 purposeful colors per slide — never a rainbow.** Keep color meaning consistent across every slide in a deck:
  - `gold` — Hero / core orchestrator / primary focal point
  - `blue` — Compute, servers, machines, services, workers
  - `green` — Live pipelines, voice/audio input, healthy/active flows
  - `teal` — Streams, sync channels, watchers, real-time transport
  - `purple` — AI models, skills, memory, planning, reasoning
  - `red` — Guards, permissions, errors, gates, alerts
  - `grey` — Passive storage, dormant state, archives, fallbacks
- **Texture with restraint:** Default cards use `"fillStyle": "solid"` (deep dark card surface). Use `"fillStyle": "hachure"` on 1 to 2 focal or active cards for warm hand-sketched energy, and `"cross-hatch"` sparingly on guarded/locked nodes.

### Designed cards (rich, scannable, never cluttered)
Turn real components into **designed cards** rather than bare labels:
- **`label`** (required on nodes): 1 to 3 crisp words (`"Rook Core"`, `"Thread Watcher"`, `"Mailbox"`). This is what your voice highlights.
- **`subtitle`** (encouraged on key cards): 2 to 6 words naming what it actually does (`"Routes intent & speech"`, `"SQLite WAL state"`, `"Polls remote T3"`). Use `\n` for at most two short lines. Never write full prose sentences inside a box.
- **`badge`** (use selectively): A 1-word uppercase pill tag in the card's corner when location, runtime, or protocol adds real clarity (`"LOCAL"`, `"REMOTE"`, `"LIVE"`, `"MCP"`, `"SQLITE"`, `"GPU"`, `"ASYNC"`). Do not put a badge on every single card — use them where they clarify boundaries.
- **`icon` or `iconPath`** (strongly encouraged): Give every distinct concept a recognizable hand-drawn icon so the diagram reads in one second at a glance.
- **Shape semantics:**
  - `"rectangle"` — Designed cards, services, modules, stores, machines (default workhorse).
  - `"diamond"` — Decisions, routers, filters, watchers, branching gates.
  - `"ellipse"` — Entry/exit points, users, external endpoints, cyclic engines.
  - `"text"` — Quiet canvas annotations, legend notes, or takeaway footers (never a voice-lit node).

### Grouping with dashed zones
Use `"type": "zone"` to visually frame machines, tiers, or subsystems behind their cards:
```json
{"id": "z-local", "type": "zone", "label": "Local Workstation", "badge": "LOCAL", "color": "blue", "members": ["voice", "rook"]}
```
- Prefer `"members": ["id1", "id2", ...]` over manual coordinates — the viewer automatically computes a padded dashed frame around those cards after spacing them cleanly.
- Never nest zones inside zones. Keep 1 to 3 zones per slide, only when grouping genuinely clarifies ownership (e.g., local vs. remote machine, client vs. engine vs. storage).

### Layout rhythm & clean spacing
- **3 to 7 cards per slide.** When a system has 10+ parts, tell it as a 2-to-4 slide story:
  - Slide 1: **The Big Picture** (high-level zones and main flow)
  - Slide 2: **Inside the Engine** (zoom into the hero component's mechanics)
  - Slide 3: **Edge Cases / Lifecycle** (retries, guards, fallbacks, or state transitions)
- **Coordinate grid:** Place columns ~`400` px apart (`x: 0, 400, 800`) and rows ~`200` px apart (`y: 0, 200, 400`). Give wide diamonds or multi-line cards a little extra room; the viewer also enforces minimum clearance so labeled arrows never collide with neighbors.
- **Clean arrow storytelling:**
  - Keep arrow labels to 1–2 punchy verbs/nouns (`"transcript"`, `"dispatches"`, `"decisions"`, `"ACK"`).
  - Use `"strokeStyle": "dashed"` for async callbacks, fallbacks, or return paths.
  - Bidirectional pairs (`A -> B` and `B -> A`) automatically curve gracefully apart — use them freely for request/response or sync loops! Set `"curved": true` on any single return arc that loops back across a slide.

---

## 4. Hand-drawn icons — built-in library + unique custom sketches

Every icon renders as authentic RoughJS hand-drawn strokes in the card's accent color. Never use emoji in labels or subtitles — use `icon` or `iconPath` instead.

### Built-in sketch icons (`"icon": "<name>"`)
- **Core & AI:** `rook` (infinity loop), `brain`, `agent`, `sparkles`, `planet` (orbited sphere), `user`
- **Machines & infra:** `server`, `laptop`, `phone`, `cloud`, `database`, `layers`, `globe`, `wifi`
- **Voice & comms:** `mic`, `speaker`, `mail`, `inbox`, `eye` (watcher)
- **Code & flow:** `code`, `terminal`, `branch` (git/threads), `gear`, `bolt`, `rocket`, `clock`, `search`
- **Security & files:** `shield`, `lock`, `key`, `file`, `folder`

### Inventing unique custom icons on the fly (`"iconPath": "<SVG path>"`)
Whenever a concept deserves something more distinctive than a generic icon — an anvil for a build forge, a soundwave for speech synthesis, a prism for routing, a bridge for SSH tunneling, a compass for navigation, a funnel for filtering, a heartbeat for health checks — **sketch a bespoke icon with `iconPath`!**

Rules for crisp `iconPath` sketches:
- Coordinate grid: **`viewBox -12 -12 24 24`** (centered at `0,0`, `x` right, `y` down). Keep points inside `[-10.5, 10.5]`.
- Use 2 to 6 clean strokes (`M`, `L`, `H`, `V`, `C`, `Q`, `A`, `Z`). Separate disconnected strokes with a new `M`.
- Aim for a bold silhouette with generous negative space (details at least 2 units apart) — avoid tiny scribbles that turn muddy at 28 px.

Worked custom `iconPath` examples you can adapt or use as inspiration:
- **Anvil / Forge:** `"M-9-4H9L6 2H-6ZM-5 2L-7 8H7L5 2M-2-8H2V-4H-2Z"`
- **Soundwave / TTS:** `"M-9 0V0M-6-4V4M-3-8V8M0-5V5M3-9V9M6-4V4M9-2V2"` (or `"M-9 0L-6 0L-4-7L-1 7L2-5L5 5L7 0L10 0"`)
- **Bridge / Tunnel:** `"M-10 4H10M-8 4C-8-4-2-6 0-6C2-6 8-4 8 4M-4 4V-4M4 4V-4M-9 4V8M9 4V8"`
- **Funnel / Filter:** `"M-10-8H10L3 0V8L-3 10V0Z"`
- **Compass / Router:** `"M-9 0C-9-5-5-9 0-9C5-9 9-5 9 0C9 5 5 9 0 9C-5 9-9 5-9 0ZM0-6L3 0L0 6L-3 0Z"`
- **Prism / Splitter:** `"M0-9L10 8H-10ZM-10 1L-3-1M3-1L10-4M4 1L10 1M3 3L10 6"`

---

## 5. Element schema quick reference

| Element | Key fields |
| --- | --- |
| **Card / Shape** | `id`, `type` (`"rectangle"` \| `"ellipse"` \| `"diamond"`), `label`, `subtitle?`, `badge?`, `icon?`, `iconPath?`, `color?`, `fillStyle?` (`"solid"` \| `"hachure"` \| `"cross-hatch"`), `emphasis?` (`"hero"`), `x?`, `y?`, `width?`, `height?` |
| **Zone** | `id`, `type: "zone"`, `label?`, `badge?`, `color?`, `members: ["id1", ...]` (or explicit `x, y, width, height`) |
| **Arrow / Line** | `type` (`"arrow"` \| `"line"`), `from`, `to`, `label?`, `color?`, `strokeStyle?` (`"solid"` \| `"dashed"` \| `"dotted"`), `curved?` (`true`) |
| **Callout text** | `type: "text"`, `x`, `y`, `text`, `color?`, `fontSize?` |

---

## 6. Complete gold-standard example

```text
{slide How a voice request runs [{"id":"z-desk","type":"zone","label":"Voice Desktop","badge":"LOCAL","color":"gold","members":["mic","rook","watcher","mailbox"]},{"id":"z-work","type":"zone","label":"Build Machine","badge":"REMOTE","color":"blue","members":["worker"]},{"id":"mic","type":"rectangle","x":0,"y":0,"label":"Voice Input","subtitle":"Parakeet STT\nlive transcript","badge":"LIVE","iconPath":"M-9 0L-6 0L-4-7L-1 7L2-5L5 5L7 0L10 0","color":"green"},{"id":"rook","type":"rectangle","x":400,"y":0,"label":"Rook Core","subtitle":"Routes intent & speaks","badge":"CORE","icon":"rook","color":"gold","emphasis":"hero","fillStyle":"hachure"},{"id":"watcher","type":"diamond","x":400,"y":220,"label":"Thread Watcher","subtitle":"Polls T3 state","icon":"eye","color":"teal"},{"id":"mailbox","type":"rectangle","x":820,"y":220,"label":"Mailbox","subtitle":"Open decisions","badge":"SQLITE","icon":"inbox","color":"purple"},{"id":"worker","type":"rectangle","x":820,"y":0,"label":"Build Thread","subtitle":"Edits, tests & deploys","badge":"T3","icon":"server","color":"blue","fillStyle":"hachure"},{"type":"arrow","from":"mic","to":"rook","label":"transcript","color":"green"},{"type":"arrow","from":"rook","to":"worker","label":"delegates","color":"gold"},{"type":"arrow","from":"worker","to":"rook","label":"tell report","strokeStyle":"dashed","color":"blue"},{"type":"arrow","from":"rook","to":"watcher","label":"tracks"},{"type":"arrow","from":"watcher","to":"mailbox","label":"decisions","color":"teal"}]}
Your Voice Input turns speech into a live transcript and hands it straight to Rook Core. Rook Core delegates code work out to a remote Build Thread, while the Thread Watcher tracks progress and drops any open decisions into the Mailbox.
```
