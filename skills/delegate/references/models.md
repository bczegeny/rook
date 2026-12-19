# Models for T3 threads

⟦Owner⟧'s standing model rules are in the workspace skill, when it names them. Rook's model catalog maps each kind of work, and each family name ⟦owner⟧ says, to a provider, a model id and an effort option. A thread's own agent reads its own instructions and picks its subagents' models itself, so Rook chooses only the model of a new thread.

## Looking a model up

Your context already carries the **Live T3 model table** (reconciled automatically from the connected T3 server(s) and `models.toml`, and refreshed mid-session whenever T3 updates or adds models). **Trust the injected table directly** for `t3_thread_launch`: copy the exact `modelSelection` JSON for the role or family + effort in one shot with zero lookup calls. `relay.py` here is `/usr/bin/python ${CLAUDE_PLUGIN_ROOT}/../desktop/relay.py`.

- **For a launch,** copy `modelSelection` straight from the injected Live T3 model table. Only run `relay.py models pick <role|family[:effort]>` (or pass `--role` to `relay.py work add`) if a requested model/version is missing from the injected table or you need Herdr / `t3` CLI flags.
- **A family name,** such as Sol or Fable, means the newest live version in the injected table. When ⟦owner⟧ names an exact version, such as "six point one Sol" or "Fable five one", use that exact slug if it appears in the injected `Live T3 models` line (or substitute that version into the family's slug, e.g. `gpt-6.1-sol` or `claude-fable-5-1`).
- **A name that matches no family and no live T3 model** starts nothing. Tell ⟦owner⟧ the name you heard and that you could not match it.
- **When a launch rejects a requested model or effort,** report the rejection to ⟦owner⟧ without substituting another model or effort. Call `orchestrator_capabilities` with the machine's `environmentId` and `search` set to the family name (Rook automatically captures its result to update the live table), and wait for ⟦owner⟧ to pick another model or effort.
- **Effort.** Always pass the effort in `modelSelection.options`, because T3's own default for most Codex models is low.

## Instant launches

Instant checks each model against the target machine. Use `get_model_roster` to check a role or a named model.
A named model or `new_thread: true` starts a fresh thread. Research always starts fresh.
Other requests can continue in a matching standing thread after Rook checks for pending questions.

The private file `~/.config/rook/models.toml` overrides individual defaults.

- `[aliases]` maps spoken model names to families.
- `[launch]` sets the default role, research role, research project and runtime mode.
- `[launch.standing]` gives each role its exact thread title. Use `{project}` for the project name.
- `[machines]` holds one table per machine. Each table can specify `aliases`, `t3_label` and `runtime_mode`.
- `[projects]` holds one table per project. Each can specify `aliases`, `machine`, `build_thread`, `architect_thread` and `designer_thread`.

Use `relay.py realtime setup --dry-run` to preview missing entries. Run `relay.py realtime setup` to save them.
Enabling Instant also runs setup. Run it again after pairing T3 if you started offline.
Rook keeps existing values and comments. Transport details stay in `machines.json`.

Use `relay.py models alias machine NAME "ALIAS"` to save a spoken machine name.
Replace `machine` with `project` for a project or `model` for a model family.

## Roles

Pick the role that fits the work. The pick depends on the providers installed on this machine.

| Role | Work |
|---|---|
| `build` | Most work: frontend, implementation, taste, agentic architecture, orchestration |
| `design_ui`, `design_3d` | UI design, and 3D design |
| `writing`, `ml` | Warmer, friendlier prose, and machine learning |
| `backend` | Deterministic backend work with no AI in it |
| `checker` | A quick check after work for regressions and sabotage, on a family that did not build it |
| `pr_review` | An independent review before a pull request, on a family that did not build it |
| `plan_lead`, `plan_review` | Big-picture planning, and its review on another family |
| `orchestrate_mixed` | A coordinator for work that mixes Opus and Neon |
| `lead`, `architect`, `designer` | The standing starter threads of a project |
| `bulk`, `research` | Bulk small fixes, big sweeps, and cheap research |
| `research_swarm` | Huge, long, multi-angle research swarms, never implementation |

Rook starts the main thread, so the main thread is almost always `build`. Pick another role only when ⟦owner⟧ asks for that kind of thread, such as "get Fable to review the plan", or when the work plainly is that kind.

## ⟦owner⟧'s choices

- **A model ⟦owner⟧ names for one run,** such as "for this one", wins for that run. Pass its family as `--role`, such as `--role sol:xhigh`. It changes no file.
- **A standing choice,** such as "from now on use Sol for reviews", changes Rook's models file. Run `relay.py models set <role> "<family:effort>,<family:effort>"`, with the models in order of preference. The command changes only that role in `~/.config/rook/models.toml`, and keeps every comment. Then confirm in one short spoken sentence, such as "Done. Reviews use Sol from now on." When you cannot tell whether ⟦verb:he means|they mean⟧ one run or a saved rule, ask ⟦him⟧. Never change a role unless ⟦verb:he asks|they ask⟧.
- **A temporary choice,** such as "this week, use Neon for builders", goes in `~/.config/rook/model-preferences.md`, marked temporary, with its reason and end. That file also holds the build thread's routing.
- **A legacy row** in `model-preferences.md` for other work still wins over the models file for that work, until ⟦owner⟧ removes it.
- **These are preferences,** like your voice, so you change them yourself. They never go to the build thread, and never go in the memory folder.

## Spoken names

- **A family name** maps to that family's newest model: Opus, Fable, Sonnet, Haiku, Sol, Astra, Terra, Luna, or Neon.
- **"Codex" or "GPT"** with no family name means Sol.
- **"Claude"** with no family name means Opus.

Speech recognition may write "soul" or "sole" for Sol, "terror" or "tera" for Terra, "opus" as "office", "fable" as "fabel", and "astra" as "astro" or "extra".

## Effort by voice

| ⟦Owner⟧ says | Effort |
|---|---|
| Nothing about effort | high |
| "a quick one", "quickly", "simple", "small" | medium |
| "extra high", "x high", "think hard" | xhigh |
| "at max effort", "max", "go all out" | max |
| "ultra" on a Codex model, "ultrathink" on a Claude model | ultra or ultrathink |

"A quick one" changes the effort, not the family. ⟦Owner⟧ picks the model by name. Use an effort above high only when ⟦owner⟧ asks for it, because ⟦his⟧ rules say to ask first.

## Mixed models in one request

When ⟦owner⟧ splits the work between models, such as "use Sol for the backend and Opus for the UI", the work still goes to one main thread. It is the project's existing main thread, or a new one on the `build` role. Look each part's model up with one `relay.py models pick` call per family, made side by side. Put one delegation line per part in the constraints:

> ⟦Owner⟧ asked for this split. Delegate the backend work to provider codex, model gpt-6.2-sol, with reasoningEffort=high. Delegate the UI work to provider claudeAgent, model claude-opus-5-5, with effort=high. You orchestrate, integrate, and verify both parts yourself.

When ⟦owner⟧ names a model that matches no family and no role, start nothing. Tell ⟦him⟧ the name you heard and that you could not match it. The `pi` provider also exists. Use it only when ⟦owner⟧ names Pi.

## A different model for an existing thread

Sending never changes a thread's model. When ⟦owner⟧ names a model for work that belongs in an existing thread, look it up with `relay.py models pick`, and send the brief to that thread with this line in the constraints:

> ⟦Owner⟧ asked for this work to run on <family and version>. Run it as a delegate on provider <provider>, model <model>, with <option>, and review its result yourself.

T3 threads can delegate to any enabled provider. Start a new thread on the named model only when ⟦owner⟧ asks for a new thread, or wants to talk with that model directly. Then name the old thread's id in the brief, so the new agent can read it with `t3_thread_read`.
