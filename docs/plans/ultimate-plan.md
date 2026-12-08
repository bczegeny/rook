# Plan: the Ultimate ideas for Rook

Status: final plan, cross-reviewed, ready to build. No code in this plan is built yet.

This plan covers fourteen ideas that the owner approved. They come from an audit of the Ultimate project
(`HazAT/ultimate`). Rook takes the mechanisms, not the code. All code references are to `dev` at commit `981e48a1`.
Line numbers drift, so references name the function.

The plan was written by the build thread, reviewed by a second model family, and revised. Section 9 records each
review point and what was done with it.

## 1. What this plan must deliver

- A deploy stops being a memory loss. Rook keeps its conversation across a planned restart.
- A build that cannot start is put back without a person, with bounded downtime.
- Skills and prompt files change without a restart.
- Rook can watch a condition or a schedule for the owner, and can keep work moving while the owner sleeps.
- Rook can explain its own behaviour from its own records.

What must not get worse. These are Rook's strengths, and every phase protects them:

- Local voice and end-of-turn detection. No cloud speech.
- One agent contract over Claude Code, Codex, Antigravity and Pi. Every feature names what it does on each.
- The attention model: holds, dark mode, call and video detection, the restart grant that never cuts a recording.
- Delegation: T3 Code and Herdr own worktrees and editing. Rook builds no coding surface.
- Privacy: screenshots stay off disk, and voice and memory stay local.
- Speed: no latency the owner would notice on a turn or a tool.

## 2. Rules for every phase

- **Checks.** All checks that get a change live total under 120 seconds. That total includes cache lookups and the
  wait for readiness after a restart. A phase names its one or two checks. A new check that would pass the cap
  replaces or speeds up an older one first.
- **Review.** Each change that is not trivial gets one final Neon Reviewer pass, blockers only, at most two rounds.
- **Every State.** A model is required where this plan says so: turn notes, the session record, deploys, jobs,
  hands-off mode and the side-chat. Each model runs in a few seconds.
- **The LLM judges.** Code delivers facts. Rook decides whether a fact matters and whether to speak or answer PASS.
  Nothing gates news on a keyword or a pattern in text that an agent or a person wrote.
- **Permissions.** Rook uses the harness's own permission modes. No phase adds a gate, a confirm card or a warning.
- **Limits.** The owner approved these with the shortlist: six fires an hour per job, a warning at 85 percent of a
  quota, a 30-minute wake in hands-off mode, and a ping 55 minutes after the last turn. Any other new limit is
  listed in section 4 for the owner, or names its measured reason.
- **Database.** New tables only, made with `CREATE TABLE IF NOT EXISTS`. No column is added to an existing table and
  no schema version changes. Older code must still start after a rollback, and each item says what older code does
  with the new table: it ignores it.
- **Public repo.** No personal value in code, comments, checks or models. Write "the owner".
- **Mac.** Each item says what the Mac gets. The Mac's runtime folder is on disk, so a RAM-only promise does not hold
  there until a RAM-backed folder exists.
- **Explain first.** This plan is the explanation the owner agreed to. Section 4 lists what still needs the owner's
  word before its item starts.

## 3. Shared building blocks

Build each once.

### B1. Turn notes: a line that rides the next turn

Used by items 1, 2, 6, 8 and 10.

- **Today.** `relay.py note` is read only at the next start. `take_restart_note` deletes a note older than 600 seconds
  unread. Two near-copies of the idea exist in `Companion.submit`: the preferences stamp (`prefs_update`) and the
  in-memory `strike_notes`.
- **Build.** One journal table, `turn_lines`: id, text, source, made, state, turn. `submit` takes every owed line into
  the turn's preamble, under one heading that says these lines are not from the owner and nobody has heard them. The
  line records the turn id that carried it.
- **When a line counts as delivered.** `harness.turn` returns after only queuing the input on Codex, Pi and
  Antigravity, and Claude Code's pipe gives no receipt. So a return is not delivery. A line settles when its turn's
  request row reaches `working` or `answered`, which means the agent produced output for that turn. When the turn ends
  interrupted before that, or Rook restarts with the line unsettled, the line is owed again.
- **At least once.** A crash between the agent's output and the database write can deliver a line twice. A repeated
  note is harmless. A lost note is not. The heading says a line may repeat.
- **Silent means:** no speech of its own, no wake-up, no nudge, not in the held list. Rook judges whether to mention it.
- **Kept apart.** A build thread's restart note is a report owed to the owner. It stays in `notices`, owed until
  heard, as today. Turn notes are for Rook. An unsettled line expires after 7 days, the same as a notice.
- **Leave alone.** `prefs_update` and `strike_notes` keep working as they do. Do not migrate them.
- **Model.** Extend `docs/formal/TurnNews.tla` with one line state. Invariant: a line is never lost.

### B2a. The file baseline

Used by items 1 and 2. Built with item 2.

- A record of the files that feed Rook's instructions, with one hash each, taken when the agent session starts. It
  lives in memory and in the runtime folder, so it survives a warm restart.
- It splits the inputs into two classes. **Fixed inputs** are baked into the system prompt and cannot be replaced by
  a note: the standing prompt in code, the house style, the slot layout, the tool list, the harness, model and effort.
  **Replaceable inputs** arrive again by note: the personality file, the owner's `AGENTS.md`, the preferences file,
  skills, sense spellings and plugin prompt text.
- The standing prompt gains one fixed sentence that sets the order: a later note that says a replaceable file changed
  replaces what the prompt holds from that file. Without that sentence a note cannot overrule the prompt.

### B2b. The agent session record

Used by items 1, 6 and 7. Built with item 1.

- **Three ids, not one.** Today `self.session` is Rook's run id, the agent's session id and the journal's
  `conversation` key at once, and Rook already makes a new one when its agent dies without a core restart.
  `journal.settle_start` closes the open rows of every other conversation, so a reused id would leave an earlier run's
  rows open for ever. The record separates the core run id, the agent process id and the provider's resume id.
- **Written once, read once.** The stop path writes the record only for one specific granted stop, after every turn
  has settled, no silent turn is pending, and the harness has flushed its session. The next start reads it and
  deletes it before it tries to resume. A crash therefore finds no record, and a record from an earlier success can
  never be used again.
- The record names the restart attempt, the fixed-input hash from B2a, and the last context size.

### B3. Usage facts per turn

Used by items 4, 7, 9 and 10.

- **Today.** Antigravity and Codex print input, cached and context numbers to stderr only. Rook reads no usage from
  Claude Code's `result`. Pi's `get_session_stats` is unused. The turn log has no token fields.
- **Build.** Each harness reports the same small record per turn: input, cache read, cache write, output, context
  size, seconds idle before the turn, and seconds to first output. Rook keeps the last record in memory, shows it in
  `relay.py status`, and writes numbers only, no text, to a `usage` table.

### B4. A one-shot fork of the live session

Used by items 6 and 7. It exists only after item 1, because today no harness keeps a session to fork.

- `harness.fork_once(text)` starts a short second process on a copy of the live conversation, returns its answer and
  deletes the copy. A harness that cannot fork says so, and the callers do nothing on that harness.
- The probes must show that a fork reads a consistent copy while the main turn is still writing.

## 4. Decisions for the owner

Each decision blocks only the item named. The recommendation is the default if the owner says "your call".

| # | Decision | Blocks | Recommendation |
|---|---|---|---|
| D1 | In hands-off mode, which decisions stay the owner's? Today the delegate skill says Rook never answers a thread's question from its own judgment. | Item 5 | Rook may pick between options a thread offers when the owner's stated goal covers it, tell a stuck thread to go on, and answer questions of fact. Rook never releases to `main`, deploys to production, deletes data, spends money or answers a permission request. |
| D2 | Side-chat: how does the owner say "this is a side question"? | Item 6 | A separate key or a second press. It adds no delay and cannot misroute. The other choice is that a fork judges each remark, which delays every real correction by the fork's first word. |
| D3 | A "watch this" recording must exist as a file. May it sit in RAM until the send, and may T3 keep its copy as an attachment? | Item 12 | Yes to both. Rook's copy is deleted after the send. |
| D4 | Antigravity's policy refuses the T3 attachment tool. Allow it? | Item 12 | Yes, for files Rook made in that turn. |
| D5 | Snapshot encryption needs a tool Rook does not depend on today. | Item 13 | `age`, as an optional tool. No new Python package. |
| D6 | A snapshot holds the full text of requests and answers. May it leave the machine, encrypted? | Item 13, stage 2 | Stage 1 writes a local file only. Stage 2 uploads only after the owner's yes. |
| D7 | A keep-warm ping reads the whole cached context. That counts against the plan's usage. | Item 7 | Ping only while a key was pressed in the last 30 minutes, and only on a harness where B3 shows it helps. |
| D8 | Probes P1 to P4 make real model calls in scratch folders. | Items 1, 6, 7, 10 | Yes. One short session per agent. |
| D9 | Should the hands-off ledger hold screenshots? That would put screenshots on disk. | Item 5 | No. Text only. |
| D10 | May Rook store more than a tool's name plus its command or path, so the nightly reflection can see inside T3 and web calls? | Item 9 | No. The first version works without it. |
| D11 | Who holds the push key when the native phone app is built? | Item 14 | Decide when the app work starts. |
| D12 | Should a session past a set size start fresh at the next planned restart? | Item 1 | No limit now. The daily restart already bounds a session. Show the size in `relay.py status`. |
| D13 | When the main agent cannot answer at all, may Rook switch to the next agent in the owner's list without asking? Today it switches to Claude Code by itself after a second stall. | Item 10 | Yes. An agent that cannot answer cannot ask. Rook says once that it switched and why. |
| D14 | Does a request from the phone end hands-off mode? | Item 5 | No. The phone gets its answer and the mode goes on. A key or a word at the desk ends it, and so does the end time. |

## 5. Probes before building

Each probe runs under `scripts/capped` with scratch XDG folders and touches no live state.

| # | Question | Decides |
|---|---|---|
| P1 | Antigravity: does `initialize` advertise resume? Does `session/resume` work in a new `agy` process on a kept data folder? Does it accept a changed system prompt? | Items 1, 6 |
| P2 | Claude Code: does `--resume` work with `-p --input-format stream-json`? Does it follow a transcript folder linked into RAM? What does `--fork-session` cost in seconds? After a fork, does the next main turn read the cache? What fields does `rate_limit_event` carry? | Items 1, 6, 7, 10 |
| P3 | Pi: do `--session-dir` and `--session` work in RPC mode? Does its own cache warming run there? | Items 1, 7 |
| P4 | Codex: does a thread that is not ephemeral resume from a private home in RAM? What does `account/rateLimits` return? | Items 1, 10 |
| P5 | Linux: can `gpu-screen-recorder` capture one Hyprland window? A GPU job: it needs D3, the owner's go and a time. | Item 12 |
| P6 | T3: can Rook read the screenshots a thread took, through T3's own tools? | Item 12 |
| P7 | From B3, over a few days: does idle time predict a slow first word, per harness? No extra cost. | Item 7 |

P1 to P4 each send one synthetic inline image and then list every file the agent wrote, with its location. That is
the proof that a kept session holds no image on disk. A probe that answers "no" removes that harness from the item.
It does not block the item on the others.

## 6. The phases

### Phase 1. Foundations and quick wins

Small, independent pieces. They make every later phase cheaper to build and to debug.

#### Item 11. `relay.py why`: one causal trace

- **Outcome.** One command answers "why did you not tell me about X?": arrived, held and why, released, spoken, heard.
- **Today.** The facts sit in five stores. The turn id joins `requests`, the turn log, `sends`, `calls`, `waits` and
  `events`. The thread id joins `sends`, mailbox items, work entries, the roster and the `watch_*` log rows. An inbox
  row has no link to the turn that told it. On one hand-over path its `delivered` time equals the turn's time, and on
  the others it does not.
- **Build.**
  1. A link table, `item_turns`: which queued item went into which turn. Written at every hand-over, batch and
     ride-along. This is the join key from now on.
  2. A read-only command: `relay.py why THREAD|WORK|--turn ID|--text WORDS`. It opens `mailbox.db` with `mode=ro`,
     reads the turn log and `work.json`, and asks the live `held` verb for what waits now. It prints one timeline in
     local time. For rows older than the link table it falls back to the time match and says so.
  3. One log row per change of hold reason, not only the first.
- **Holes.**
  - `mailbox.items` and `list` can move a due snooze. The command must not call them.
  - Clocks differ: ISO UTC in the log, epoch seconds in the journal, rounded times in batch rows. Normalise once.
  - The turn log is cut by size, at about 2 MiB, not by age. The command says "no record this old" past its start.
  - The output holds the owner's words. It goes to the caller only, never to the system journal.
- **Check.** One new case in `relay_checks.py` on a scratch database.

#### Item 14b. A cache for `scripts/release-checks`

- **Outcome.** A repeat run of a check on an unchanged tree is instant.
- **Build.** Each check may declare itself **pure**: its result depends only on the tree and the interpreter. Only a
  pure check is cached. A check that links real voice models, reads the owner variables, needs a display or asserts on
  wall-clock time stays uncached.
- **The key.** The tree hash from a temporary index, so uncommitted and untracked files count, including the local-only
  folders. The check's name and arguments. The interpreter's path and version, and a hash of the pinned requirements.
- **Safety.** Git is pointed at this checkout by path, with a private index and a private object folder, so a
  variable set by the caller cannot aim it at another checkout and no object is written into the repository. Git
  filters are off for the hash. The hash is taken before the script unsets its `GIT_*` variables.
- **Rules.** A failure is never stored. A cached pass prints its age. `--no-cache` forces a run. A copy with no `.git`
  gets no cache. A release from `dev` to `main` runs with `--no-cache`.
- **Check.** The script's own run: a second run reports a cached pass, and an edit to a file's content misses. A
  touch that changes no content must still hit.

#### B1 with item 8c. Notes ride the next turn

- **Build.** B1. Then change `relay.py note`: outside a restart, a note becomes a turn note and reaches Rook with its
  next turn. Before a restart it stays a restart note, told in the startup report as today. A note is no longer
  deleted unread after 600 seconds. The command's printed line says which of the two will happen.
- **Check.** `rook-journal`, with the extended model.

#### B3. Usage facts

- **Build.** As in section 3. No behaviour changes.
- **Check.** One case per harness in its own check file, on a recorded stream line.

### Phase 2. Invisible deploys

Order inside the phase: item 2 with B2a, then item 3, then item 1 with B2b. Item 3 goes before item 1 so that the
riskiest change in the plan ships behind a working rollback.

#### Item 2. Change notes in place of restarts

- **Outcome.** A new or changed skill, the personality file, pronunciations and plugin prompt text reach Rook on its
  next turn, with no restart and no lost context.
- **Today.** Every agent fixes its system prompt when its session starts, and no path changes it later. So the prompt
  cache stays warm by itself, and a changed file cannot reach the prompt until a new session. The preferences file
  already works the wanted way: `submit` compares a stat stamp each turn and adds the new text once. Owner skills are
  live files or links for all four agents.
- **Build.**
  1. B2a, with the one fixed sentence in the standing prompt.
  2. Compare the replaceable inputs with the baseline on each turn. On a change, add one turn note: what changed, its
     path and its description. A removed skill or file gets a note too: it says the thing is gone and must not be
     used. The note carries no file body. The agent reads the file itself, so a half-saved file costs at most a second
     note on the next turn, and a large personality file costs one read, not every later turn.
  3. For the preloaded `delegate` and `workspace` skills the note says the preloaded copy is stale and must be read
     again. Today the setup turn says "Never load it again".
  4. `restart_needs.py` gains a fourth answer below restart: **note**. It applies to repo `skills/*` and `prompts/*`
     when nothing else needs a restart. `relay.py needs` prints it.
  5. `relay.py refresh` asks Rook to render the skill copies again. Render into a new numbered folder and switch one
     symbolic link to it in a single rename. A rename cannot replace a folder that holds files, and today's code
     removes the tree and rebuilds it in place, which a reading agent can see half built. Under Codex the command also
     links a new owner skill.
  6. `skills/extend` step 5 says the skill is usable now.
- **Stays a restart.** Python modules. Plugin activation, plugin commands, MCP servers and tool grants, because the
  loader caches activation per process and the agents take grants as launch arguments. The Antigravity guard policy.
  The owner's name and pronouns. Any change to a fixed input. Anything `restart_needs.py` does not know. With item 1
  such a restart is warm unless a fixed input changed.
- **Holes.**
  - A skill's name may not be callable through the agent's skill tool until a new session. The note gives the path,
    and a plain read works on every agent.
  - A note is weaker than a system prompt. That is why the fixed sentence exists, and why a fixed input never
    arrives by note.
- **Check.** `rook-agent` for the compare and the note, and the `restart_needs` check for the new answer.

#### Item 3. A safe core swap

- **Outcome.** A build that cannot start is caught before it replaces a build that runs. A build that starts and then
  fails is put back without a person. Downtime is bounded. It is not zero.
- **Today.** The build guide moves the live checkout first and runs `relay.py restart` after. `relay.py update` also
  moves it, and can reinstall dependencies or rebuild the Mac helper. `relay.py restart` prints "Restarted Rook." when
  `systemctl` exits 0, and nothing checks that the new process started. The unit is `Type=simple`. The start record is
  written before `Companion` starts. A build that fails at import is retried every 5 seconds, five times, and then a
  desktop notice shows. The Mac's start limiter is Python inside the build that failed. Rollback is by hand.
- **Why not two cores side by side now.** A second Rook exits at once on `rook.lock`. The phone port accepts one
  listener. The talk keys are read without a grab, so two processes would both record one press. Each start wipes its
  agent's private folder and marks the other run's journal rows as interrupted. A true standby needs most of the start
  sequence rewritten. With item 1 a restart costs seconds and loses nothing, so the plan reaches the outcome in two
  cheaper steps and keeps the full swap as step 3c.
- **Build.**
  - **3a. One deploy command.** `relay.py deploy COMMIT` owns the whole change. Nothing else moves the live
    checkout: the build guide and `relay.py update` both call it. One deploy runs at a time, under a lock.
    1. Export the candidate commit to a scratch folder and run `rook.py --probe` from it. The probe imports every
       module of every long-lived process, renders the system prompt, reads the settings and opens the databases
       read-only. It takes no lock, opens no socket, reads no key and starts no agent. On failure nothing moves, the
       old Rook keeps running, and the caller gets the reason.
    2. Write a deploy record outside the checkout: attempt id, previous commit, candidate commit, state.
    3. Ask `restart_needs` what the change takes: nothing, note, reload overlay or restart. Then move the checkout
       and do that one thing, through the restart grant where a restart is needed.
  - **3b. Readiness and rollback.**
    1. **Ready** means: the new process holds the lock, opened its databases, bound its listeners, started or
       reported its voice worker, launched its agent process, and answers a `ready` verb with this attempt id, its
       commit and its process id. A provider outage, dark mode or a held startup report does not fail it. Whether the
       agent answers is health, which is item 10, not readiness.
    2. The deploy command waits for `ready` up to a fixed time. On a timeout or a start failure it runs the recovery.
    3. **The recovery tool is not part of the checkout.** The installer puts a small standard-library script in the
       data folder. It reads the deploy record, moves the checkout back to the previous commit, clears the unit's
       start limit, restarts once and marks the attempt as rolled back. It rolls back at most once per attempt.
    4. The unit's failure hook and the Mac's launcher call the same tool, so a rollback does not need the deploy
       command's shell to stay alive, and does not need the failed build to import.
    5. After a rollback Rook holds a notice with the last lines of the failed start, and tells it as it tells a
       restart note.
  - **3c. Side by side, later.** Only if measured downtime after 3a and 3b still matters. It needs a per-instance
    lock, socket, runtime folder and journal client name, and every listener held until the hand-over.
- **Holes.**
  - A deploy that changes dependencies or rebuilds the Mac helper is probed but not rolled back by itself. Moving
    the checkout cannot undo an installed package. The command says so before it starts, and reports a failure
    loudly.
  - A database change. The rule "new tables only" keeps older code able to start, and the probe refuses a build
    that changes a schema version.
  - An install with no git checkout has no previous commit. It gets the probe and the readiness check, and no
    rollback.
- **Model.** One deploy attempt: probed, moved, started, ready, failed, rolled back, with a crash possible at each
  step and a second deploy asked meanwhile. Invariants: at most one rollback per attempt, and every path ends with a
  build that was ready before or is ready now.
- **Checks.** `relay_checks.py` with a scratch checkout: a candidate that fails the probe, one that never becomes
  ready, and one that is ready.

#### Item 1. Warm session resume and written handoffs

- **Outcome.** After a planned restart Rook is the same conversation. After a cold start that Rook could foresee, it
  opens with a handoff that it wrote itself.
- **Today.** Claude Code runs with `--no-session-persistence`, Pi with `--no-session`, Codex with ephemeral threads.
  Antigravity's data folder is wiped twice at every start: in `agy_harness.command()` and in `Companion.__init__`.
  The setup turn replays 25 exchanges and preloads two skills.
- **Build, in this order.**
  1. B2b, the session record.
  2. **A warm start needs all of these:** a session record for this exact stop; the same harness, model and effort;
     an unchanged fixed-input hash; a restart that is not the daily one; a runtime folder in RAM. Otherwise the start
     is cold, as today.
  3. **Audit before keeping anything.** For each harness, list every file it writes at start, during a turn and at
     stop, every folder Rook wipes, and every credential link. The image probe in section 5 is the proof.
  4. **Antigravity first.** Keep the data folder and skip both wipes on a warm start. Send `session/resume` in place
     of `session/new`. It restores without replaying history. `session/load` replays everything and is not used.
  5. **Claude Code.** Start with `--resume`. Its transcripts are written under the config folder, on disk, and no
     setting moves only them. Link Rook's own transcript folder into the runtime folder so the bytes stay in RAM. If
     P2 shows this does not hold, Claude Code keeps fresh restarts.
  6. **Pi and Codex** follow, one small step each, if P3 and P4 pass.
  7. **On a warm start** the setup turn leaves out the replay and the skill preload. The startup report still runs,
     so a restart note is still told. Changed replaceable inputs arrive as turn notes from item 2.
  8. **Resume failure.** One deadline covers the resume. On a failure or a timeout Rook starts a fresh session on the
     same agent with the journal replay, and logs the reason. It never tries the resume twice.
- **The handoff.**
  1. **When.** Before a cold start that the restart path can foresee: the daily restart, or a deploy that changes a
     fixed input.
  2. **How.** A dedicated quiet request made inside the restart reservation. It is not an ordinary `submit`, which
     could collect held news or steer a running turn. It is never spoken and is not an owner turn.
  3. **What.** What is open, what Rook promised the owner, and what to watch.
  4. **Storage.** One journal row bound to the intended next start. That start reads it once, ahead of the replay,
     and marks it used. A later start never sees it.
  5. **Without one.** A crash, a failed resume, a first install, a missing database and a change of agent by hand all
     have no handoff. They use the existing journal recovery and replay, which stay exactly as they are.
  6. The wait is bounded. When the request fails or times out the restart goes on without a handoff.
- **Why a changed fixed input means a cold start.** A resumed Claude Code session keeps its old system prompt until
  compaction. Antigravity's behaviour is unknown until P1. A deploy that changes Rook's standing instructions must
  take effect, so that start is cold, with the handoff. A later step may keep the session on a harness that can swap
  the prompt.
- **What bounds a session.** The daily restart stays cold. See D12.
- **Holes.**
  - A crash is never resumed. No record exists, so no half-finished tool call is carried into the next run.
  - A restart grant alone is not proof of a settled agent. The record is written only after the stop path has seen
    every turn settle.
  - Screenshots. The promise holds only while every session file is in RAM. The proof must be repeated after each
    upgrade of an agent's CLI.
  - The Mac's runtime folder is on disk. The Mac keeps fresh restarts.
  - Code that assumes a new session per start: card ids, the duplicate-screenshot key, `roster_given`,
    `speech.prompted`, `prefs_stamp`, `names_unanswered()`. Each moves to the right one of the three ids.
- **Model.** Start kinds: granted stop, crash, daily, changed fixed input, changed agent, failed resume, and a second
  stop after a resume. Invariants: no start resumes without a record written for its own stop, and every path ends in
  a working session.
- **Checks.** `rook-agent` and the Antigravity harness check, on recorded streams.

### Phase 3. Automations and the night

Item 4 before item 5. Item 5 also needs item 1's handoff, because the daily restart falls inside the night.

#### Item 4. Watch anything

- **Outcome.** "Tell me when CI goes green." "When the render finishes." "Every weekday at 9, brief me."
- **Today.** `watch.py` watches only T3 threads and Herdr panes. Timers are one-shot and at most 24 hours. A task
  timer deletes its row and queues an inbox row in one transaction, keyed by the timer id. A plugin's event command
  is the only supervised child. It stops in dark mode and its events go stale after 30 seconds. `keep()` counts
  failures in a rolling window and turns an optional task off for good.
- **Build.**
  1. **Recurring timers.** A new table, `timer_repeats`: the rule (`every DURATION`, or `daily HH:MM` with optional
     weekdays), the next due time and a count. Standard library only. Each occurrence gets its own id, and the
     transaction that queues it also moves the next due time. Times are local wall-clock times: a daily timer keeps
     its clock time across a clock change, and a time that a change skips fires at the next valid minute. Runs missed
     while Rook was down fire once, not once per miss. Older code ignores the table, so after a rollback a recurring
     timer pauses and nothing breaks. A scheduled task turn still waits for the owner's presence.
  2. **Jobs.** A job is a folder in the state folder: an executable `run`, and a record of the owner's words, the
     turn that asked for it, its state, its pause reason and its fire times. Rook's agent writes the script in a
     turn, guided by one short flat skill that carries a template.
  3. **A fire has a receipt.** A script fires by running `relay.py job fire NAME --id ID "text"`. Rook commits a
     kept item keyed on the job and the id, and only then does the command exit 0. A script repeats a fire until it
     gets that exit. A repeated id is dropped. So a crash at any point neither loses a fire nor doubles one. The
     template gives the script two shell functions, `fire` and `done`. `done`, or exit code 0, ends the job. This
     keeps the FIRE and DONE protocol and gives it the receipt that a printed line cannot have.
  4. **The supervisor** lives in Rook. It reuses only the backoff arithmetic of `keep()`. Jobs start with Rook and
     keep running in dark mode. Each job runs in its own process group, and pause, removal and shutdown end the whole
     group. After three failures in a row the job pauses, and Rook gets one item with the last error lines. Rook may
     repair the script for the same request, or tell the owner. A repair is recorded on the job: when, and the
     script's new hash.
  5. **The brake.** More than six fires in a rolling hour pauses the job, and Rook is told once. A paused job starts
     again only by `relay.py job resume`. The pause and the fire times are stored, so a restart does not reset them.
  6. **A fire reaching Rook.** It is a kept item with its own source, `job`, among the batched kinds. It survives a
     restart and obeys every hold. Its label says it is the output of a job the owner asked for, not the owner's
     words and not a thread's message. No decision pattern runs on its text. Rook judges it under the existing
     "judge each, answer PASS when none matters" instruction.
  7. **Commands.** `relay.py job add|list|pause|resume|remove|fire`, and jobs in `relay.py status`.
  8. **Context size as a trigger.** B3 gives the size. When it passes a size the owner has set, Rook queues one
     `status` item with the fact. A queued item can start a turn while Rook is idle. A note cannot. No default size.
- **On the keyword rule.** A fire comes from a script through a command. It is a wire format, like a watcher's
  completion count. The rule is kept as long as code never drops or ranks news by a fire's text.
- **Holes.**
  - A job is a script that outlives the conversation and runs with the owner's rights. Rook adds no gate. The record
    names the request that made it, `job list` shows every job, and the standing prompt already says a thread's
    message is not the owner's request.
  - A script's output must not reach the system journal. The supervisor reads the pipes itself, keeps the last
    lines in memory for a repair, and logs counts only.
- **Model.** A job across fires, failures, the brake and a Rook restart. Invariants: a fire with a receipt is told
  once, and a paused job never runs.
- **Checks.** `rook-journal` for recurring timers, and one new named check for the supervisor with a stub script.

#### Item 5. Hands-off mode

- **Outcome.** "I am going to bed, keep things moving." Rook stays silent, answers routine thread questions by its own
  judgment, keeps a record of each decision and its reason, and tells the owner in the morning.
- **Needs D1 and D14 first.** Today's rule forbids the core of this feature.
- **Today.** Dark mode lives in `dark.json` and survives a restart. It holds every unprompted turn except timers. The
  away hold also holds turns while the owner is gone. The dark mute still lets the first sentence of the go-dark turn
  through. Plain alarms speak through their own path. `end_dark` clears the mode file before it adds the `back` turn
  to memory. Rook never mutes the system audio.
- **Build.**
  1. **The mode.** `dark.json` gains a mode, the owner's goal in the owner's words, and a required end time. No end
     time means the next morning. The existing 24-hour ceiling applies. A `handsoff` table holds one row per night
     and the turns that ran in it.
  2. **Delivery.** In this mode, batched news reaches Rook as turns despite the dark and away holds.
  3. **Silence is a property of the turn.** A turn that starts in the mode is silent to its end, even when the mode
     ends while it runs. The one sentence that confirms the mode is the only speech. Rook does not touch the system
     audio: it simply does not speak. An alarm the owner set still rings, as in dark mode, and this exception is
     written into the delivery rule, not left to the separate speech path.
  4. **The fact line.** Each hands-off turn says since when, until when, that nobody hears, and the goal.
  5. **The rules.** The standing prompt, the delegate skill and its conversation reference gain one hands-off
     section each, changed together from D1. A free-text message that Rook sends from its own judgment says so in
     its first line. A structured answer to a question card has no first line, so the ledger is its record.
  6. **Failure at night.** Hands-off mode has its own recovery line. When a send or an answer fails, Rook records it
     and leaves it for the morning. It does not interrupt a thread, which the daytime reference recommends.
  7. **The ledger needs no extra call.** Every send from a hands-off turn is already in `sends`, with its thread, its
     digest and whether it landed, failed or cannot be told. The turn's own answer is stored in `requests`. The
     instruction for a hands-off turn is: your answer is the record, so say what was asked, what you picked and
     why. The ledger is those two tables joined on the turn. A send with no reason still shows, because code
     supplies it.
  8. **Mailbox items.** An item that Rook answered at night stays open and is marked as answered by Rook. Only the
     owner closes it, by the existing rule, after hearing the morning report.
  9. **The wake.** A recurring timer from item 4, every 30 minutes, exempt from the away hold in this mode. Its turn
     carries facts: each watched thread's state and idle time, open mailbox items, and when Rook last sent to each
     thread. Rook judges whether to nudge or answer PASS.
  10. **The end.** At the end time, or at a key or a word at the desk. See D14 for the phone. The morning report is
      written as a notice owed until heard before the mode file is cleared, so a restart between the two cannot lose
      it. The held news stays in the queue until the owner has heard the report. `relay.py decisions` prints the
      full ledger.
- **Holes.**
  - A wrong answer reaches a thread at once. The ledger, the first-line mark and D1's limits are the mitigation.
  - Rook cannot answer a T3 permission request. Such a thread waits for the morning, and the report says so.
  - If the owner's permission mode is not full, Rook's own agent can raise a card that nobody clicks. Entering the
    mode tells the owner this as a fact. It adds no gate.
  - The daily restart happens inside the mode. The goal is in `dark.json` and in every fact line, and the handoff of
    item 1 carries the rest.
- **Model.** The mode, the holds, the end and a restart at each step. Invariants: no speech from a hands-off turn,
  the mode always ends, the report is told once, and held news is told once after it.
- **Checks.** The dark-mode cases in `rook-journal`, plus the model.

### Phase 4. Delegation and self-knowledge

#### Item 8. Richer delegation context

- **8a. Landing tally.** A brief for a build thread is framed by `relay.py handoff`. A brief for any other project
  is written by Rook itself from `skills/delegate/references/brief.md`, and code never sees it before the send. So
  the tally reaches Rook, not the brief. When a work entry goes live, Rook gets one turn note: project, what landed,
  the commit. `relay.py handoff` adds the project's last landings to a build brief in code. `brief.md` gains one
  line: add the project's recent landings under Rook's own reading, apart from the owner's quote. No extra round trip.
- **8c.** Done in phase 1.
- **8d. Promises.** `relay.py notify WORK "what was promised"` writes a `promises` row on a work entry. The row
  closes through the path that already closes a work entry once the owner has heard it. It does not close on any
  finish from the thread. A row still open when the watcher drops the thread, or after a build thread goes quiet,
  becomes one item for Rook with the facts. Rook judges.
- **8b. Overlap on resume, last.** When Rook sends to a thread whose work entry has a commit, add one line: which
  later commits on the default branch touch the files that commit changed. The repository is identified by its
  machine and path, from the owner's project table. Skip silently when the commit or the path is missing. A branch
  commit is not a landing, and a squash merge will list the thread's own change, so the line shows commit subjects
  and claims nothing more. Build this only after a count shows how many work entries carry a commit.
- **Check.** `relay_checks.py` and `rook-mailbox`.

#### Item 9. Self-upgrade dreaming

- **Today.** `reflect.py` already reads calls in order, tallies repeated commands and paths, and its prompt already
  knows a round trip costs 10 to 16 seconds. It has no duration. A call's stored time is when its batch was written,
  so gaps between calls do not measure a tool.
- **Build.** In `_tallies_md`: a chains table of in-turn sequences of tool and command head, and a slow-turns table
  from `response.seconds` and the tool count in the turn log. Export `relay.py`'s command list, so the agent knows
  what exists. The brief already has marks for a new skill and a skill fix. Add one mark, "new relay command", with a
  draft and the evidence turns. At most three pitches a night across all marks.
- **How the owner gets and accepts a pitch.** Rook offers it with the morning brief, as it offers the others today.
  On a yes to a skill, Rook writes it through `skills/extend`, live at once by item 2. On a yes to a relay command,
  Rook hands it to a build thread. The reflection itself still edits no skill and no prompt.
- **Not touched.** Nothing in the owner's dreaming tool, and nothing under `memory/shared/`.
- **Holes.** Chains cannot see inside MCP and web calls (D10). A shell command is stored with its arguments, so a
  chain can show inline text. The brief must still fit the restart note.
- **Check.** The reflection's own check with a scratch database.

#### Item 10. Provider health, quota and failover

- **Today.** An Antigravity quota refusal is spoken every turn with no fallback. `fall_back()` only sets fields and
  queues a note, and it can only name Claude Code. Rook stores no quota data. Codex documents `account/rateLimits`.
  Claude Code's `rate_limit_event` is unproven. Antigravity does not mark a tool before it runs.
- **Build.**
  1. **Health facts.** Per harness, in memory and in `relay.py status`: last good turn, failures in a row, the first
     failure's time, the last error. A quota refusal counts as a failure.
  2. **Quota facts**, where the provider gives them: Codex first, Claude Code after P2. Antigravity gives only an
     error text. Rook keeps that text as the fact and parses nothing from it.
  3. **Telling Rook.** A change of state becomes one `status` item: healthy to failing, or usage past 85 percent.
     Rook judges whether to speak and whether to offer a switch.
  4. **A real switch.** `agent_fallbacks`, an ordered list the owner sets. `relay.py agent use NAME` switches at an
     idle moment, in the running process: stop the old agent and its reader, settle its cards and waits as a stop
     does, start the new agent cold from the journal replay, and report one clear result. When the new agent fails
     to start, Rook says so and keeps the old setting.
  5. **When the agent cannot answer at all,** D13 decides whether Rook takes the next agent in the list by itself.
  6. **One retry.** An owner's turn that fails with a transient provider error is given again once, only on a
     harness that proves no tool ran. That is the rule the stall watchdog already uses, and it excludes Antigravity.
     A failed news turn already gives its news back to the queue.
- **Not built.** A ladder of retries at 1, 5, 15 and 30 minutes. A spoken request answered 15 minutes late is worse
  than a clear failure line.
- **Check.** One case per harness check file.

### Phase 5. Session forks

Both items need item 1 and B4. Both are skipped on a harness whose probe fails.

#### Item 7. Prompt-cache keep-warm

- **Today.** Claude Code on a subscription has a one-hour cache inside plan usage. Pi warms its own cache. The cache
  lifetime on Antigravity and Codex is not confirmed.
- **Build.** A one-shot fork (B4) with a one-word input, 55 minutes after the last turn. It adds nothing to the main
  conversation. Conditions: the owner pressed a key in the last 30 minutes, Rook is idle, not dark, no hold. A failed
  ping stops further pings until the next real turn.
- **Why not a normal turn.** A turn through `submit` adds an exchange, blocks the restart grant, arms the 90-second
  watchdog that can kill the agent, and catches the owner's next words as a steer.
- **Gate.** Build it only where P7 shows that idle time predicts a slow first word, and P2 shows that the main
  session's next turn reads the cache after a fork. A cache read by the fork itself proves nothing. Never on Pi.
- **Check.** The harness check, on a recorded stream.

#### Item 6. Side-chat while busy

- **Outcome.** While a long turn runs, the owner asks something else and hears the answer at once. The running turn is
  not steered.
- **This is not the second agent the owner ruled out.** It is the same harness and model, lives for one answer, and
  has no send tools.
- **Build.**
  1. **The trigger is the owner's, by D2.** A side press starts a side question. An ordinary press steers the
     running turn, as today. Nothing has to guess, and a correction to the running turn is never delayed.
  2. **The fork** (B4) gets the owner's words and three facts: what the main turn was asked, what it has said, and
     how long it has run.
  3. **Read-only** by the harness's own modes, with no send tools. So the send bookkeeping in `read_stream` is never
     skipped. A harness with no such mode gets a fork with no tools, or no side-chat.
  4. **One voice.** The fork's answer goes through the one speech queue. The stop word and the talk key cut both.
  5. **Races.** When the main turn ends first, the fork still gives its answer. When the owner stops, the fork is
     cut and its answer dropped. When no turn runs, a side press is an ordinary request.
  6. **Records.** The exchange is logged with its own source, `side`. It is not an owner exchange in the replay,
     and it does count as the owner's presence. Whatever reads the turn log, including the nightly jobs, learns the
     new row kind in the same change.
  7. **Fold back.** One turn note for the main agent: what was asked and what was answered.
- **Holes.**
  - A cold fork takes 11 to 17 seconds. The feature ships only where the probes show a warm fork.
  - A fork must read a consistent copy while the main turn writes. The probe must show it.
- **Model.** Two turns and one voice. Invariants: one speaker at a time, and a stop cuts both.
- **Default.** Off until the owner has tried it.

### Phase 6. Media and moving house

#### Item 12. "Watch this" and thread reels

- **12b first: the reel.** It is assembly. Rook can already render its voice to a file, and the viewer already plays
  video with sound. `relay.py reel THREAD` takes the thread's own screenshots (P6), a caption that Rook writes per
  image, a voice clip per caption, and `ffmpeg` builds one video. Render the voice as WAV: the current 32 kbps setting
  is too low for a reel. Use video, not animated images, which hold every frame in memory.
- **12a: watch this.** `relay.py record` captures the focused window for a set length (P5) with the microphone.
  `transcribe_file` already transcribes a file. `ffmpeg` cuts a few key frames, which reach Rook the way screenshots do
  and obey the `screenshots` setting. Rook writes the brief and attaches the clip or the frames.
- **Where the bytes live.** Capture, assembly and the finished file all stay in the runtime folder. Each is deleted
  after the send or the show, and a start deletes any that a crash left. The raw microphone audio never leaves the
  machine. Only its transcript does. Only files Rook made for that request are attached. What T3 keeps is D3.
- **Holes.** D3 and D4 come before P5. `transcribe_file` stops at 300 seconds and returns nothing past that, so the
  command refuses a longer recording up front. A recording is a GPU job and obeys the owner's rule for those. The
  Mac's runtime folder is on disk and its helper captures stills only: the Mac gets neither part until it has a
  RAM-backed folder, and then the reel only.
- **Check.** A named check with stub files. No capture, no sound and no window in a check.

#### Item 13. Snapshot and restore

- **Stage 1: a local file.** `relay.py snapshot FILE`.
  - **A manifest of named files, with a version.** Not a whole folder, so a file added later is not packed by
    accident. Each entry has a class: data, text the agent reads, or executable content. Skills, plugins with
    commands and job scripts are executable content.
  - SQLite files are copied with the backup API. The pack is taken while Rook holds its lock at an idle moment, so
    the databases, the work list and the memory show one moment. The search index is left out. It rebuilds.
  - The manifest carries a snapshot id and a machine id.
  - The pack is encrypted with `age` (D5).
- **Never packed.** Agent and T3 sign-ins, the device database, virtual environments, models, the live checkout and
  anything in the runtime folder.
- **`relay.py restore FILE`.**
  - It takes `rook.lock`, the same exclusion a start uses, so Rook cannot run during a restore.
  - It checks every path and file type against the manifest, writes into a staging folder, keeps a copy of all it
    will replace, switches, verifies, and only then removes the copy.
  - It never writes sign-ins, the device database or the machine routes.
  - Executable content is listed and restored only with an explicit flag.
  - Restored jobs come back paused. Overdue timers are listed, not fired. Unsettled sends are marked "cannot tell".
  - Lineage comes from the snapshot id and the machine id. On the machine that made the snapshot, a restore over
    newer state is refused without a flag. Event replay already detects a client cursor above the current
    sequence, so a phone asks for a fresh snapshot. On a new machine, phones pair again.
  - It prints the machine-bound settings to review: voice server address, talk keys, recogniser model.
- **Stage 2: the owner's own Worker,** after D6. A small Worker and a bucket in the owner's account, kept in a
  private repository. The key never leaves the machine.
- **Check.** A named check: snapshot and restore between two scratch folder sets.

#### Item 14a. Phone protocol inputs

The web app is frozen and a native app is wanted. This item is a specification, written into
`docs/thin-clients.md`. No server code is built until the app work starts. Push is deferred with it.

- **Share to Rook** needs nothing new: `POST /image` per file, then `ask` with the count. A share with no text needs a
  default sentence, because `ask` refuses empty text. Images live in memory only, so after a 409 or a restart the
  client uploads them again.
- **Approve** is the existing `card` command with the card id. A stale card already answers 409, and the client
  shows that the card is gone. A question card can be answered at the desk only, so it gets no Approve action.
- **Reply** is a new `ask`, a new turn. It is not an answer to the card.
- **Command ids** stay the same across a client's retries, so a repeat is admitted once.
- **Dismiss everywhere.** The stored `card` event with state `resolved` already reaches every client.
- **A push is a hint.** Its payload holds ids only, because push services are third parties. Before any action the
  client fetches the live card over its paired connection. A push token is registered by a paired device, stored with
  that device and removed with it. D11 decides who holds the key.
- **A native client** must send the cookie and the Origin header as a browser does, or the server gains a bearer
  header. Decide with the app.

## 7. Order and dependencies

| Phase | Items, in build order | Needs |
|---|---|---|
| 1 | 11, 14b, B1 with 8c, B3 | nothing |
| 2 | 2 with B2a, 3a, 3b, 1 with B2b | B1; D8 and P1 to P4 for item 1 |
| 3 | 4, 5 | B1, B3; item 1's handoff for item 5; D1, D14 |
| 4 | 8a, 8d, 9, 10, 8b | B1, B3; item 2 for item 9; P2 and P4 for item 10; D13 |
| 5 | 7, 6 | item 1, B4, B3; P1, P2, P7; D2, D7 |
| 6 | 12b, 12a, 13, 14a | D3 and D4 before P5; P6; D5, D6, D11 |

Each item ships to `dev` by itself, behind its own check, so the owner sees it live before the next one starts. The
builder may raise concerns on any item before starting it.

## 8. What this plan does not build

- No coding surface, worktree lander or review screen. T3 and Herdr own those.
- No cloud speech, cloud classifier or cloud video model.
- No live transcription while the talk key is held.
- No permanent second agent, and no second agent with send tools.
- No change to the personality file, the house style or the owner's dreaming tool.
- No retry ladder that answers a spoken request many minutes late.
- No two cores side by side until 3a and 3b are measured.
- No automatic rollback of installed packages.

## 9. Review record

The reviewer raised eighteen points against the first draft. Fifteen were kept in full, and three in part.

| # | Point | Decision | What changed |
|---|---|---|---|
| 1 | The checkout moves before `relay.py restart`, so a probe inside `restart` protects nothing. | Kept, in part | One `relay.py deploy` now owns the probe, the move and the restart, under a lock. Dropped: keeping copies of installed packages. A deploy that changes dependencies is probed and reported, not rolled back. |
| 2 | Readiness could not be told from a slow start, and "a completed turn" is not a health signal. | Kept | Readiness is a `ready` answer tied to the attempt, commit and process, and does not depend on a provider. The recovery tool lives outside the checkout. One rollback per attempt. The outcome now says bounded downtime. |
| 3 | A `clean` flag could outlive the stop it described. | Kept | The record is written for one stop and deleted on read. Three separate ids. Each harness is audited, and the probes send an image and list every file written. |
| 4 | A note was marked delivered when `turn()` returned, which is only a queue on three harnesses. | Kept | A line settles when its turn's request row shows agent output. Delivery is at least once. Turn notes are kept apart from restart notes. |
| 5 | A printed FIRE line has no identity and no receipt. | Kept, different fix | A fire is a command with an id that exits 0 only after the commit. Pause and brake state are stored. Process groups are cleaned up. A repair is recorded. |
| 6 | A `repeat` column breaks the new-tables-only rule. | Kept | A `timer_repeats` table, an id per occurrence, defined clock-change and missed-run behaviour. |
| 7 | An optional `decide` call could not account for every night decision. | Kept, simpler fix | No extra call. The ledger is `sends` joined with the turn's stored answer. Night mode has its own failure rule, and the prompt and both delegate files change together. |
| 8 | A whole config folder in a snapshot can restore executable or inconsistent state. | Kept | A versioned manifest of named files with classes, a restore staged under the start lock, a recovery copy, defined handling of jobs, timers and sends, lineage by id. |
| 9 | Capture retention was undefined. | Kept, in part | A RAM-only path with crash cleanup, raw audio stays local, the Mac result is conditional. Dropped: a separate approval for frames sent to the provider. They follow the existing `screenshots` setting. |
| 10 | A retry could repeat a side effect, and `fall_back()` does not switch a live agent. | Kept | The retry needs proof that no tool ran. The switch is specified end to end. D13 was added. |
| 11 | Item 2 needs its baseline before B2, and hashing the whole prompt would force cold starts. | Kept | B2 is split. Fixed and replaceable inputs are defined, with one fixed sentence for precedence. Removals get notes. Plugin activation and tool grants stay a restart. The render switches a link. |
| 12 | The handoff needs a life cycle. | Kept | A dedicated quiet request inside the restart reservation, bound to one start and used once, with every no-handoff case named. |
| 13 | One fork does not prove both keep-warm and side-chat. | Kept | P2 measures the next main turn. B3 gained idle and first-output seconds. The side-chat trigger is now the owner's key (D2), and its races are defined. |
| 14 | The morning report was not durable. | Kept | The report is a notice owed until heard, written before the mode file clears. Silence belongs to the turn. End triggers are defined. D14 was added. |
| 15 | Items 8, 9 and 11 needed better evidence links. | Kept | The tally reaches Rook as a turn note, because code never sees a general brief. Promises hang on work entries. Call gaps are no longer used as durations. `why` gets a link table. |
| 16 | The check cache could store a false pass. | Kept | Only checks declared pure are cached. Git is scoped to the checkout with a private index and object folder. The test edits content. |
| 17 | The phone item needed action semantics. | Kept | 409 handling, desk-only question cards, Reply as a new turn, stable command ids, push as a hint, tokens bound to a device. |
| 18 | Some decisions were not the owner's, some limits had no basis, and the order had gaps. | Kept | The approved limits are named in section 2. The 2-second file rule was removed. The context trigger is a queued item. The phase table shows the corrected order. |
