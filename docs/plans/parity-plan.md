# Plan: one Rook experience on every agent and orchestrator

Status: plan for review. No code in this plan is built yet.

The owner wants Rook to be a thin client over the tools a person already has. The day-to-day experience must be
the same whichever coding agent runs Rook and whichever tool runs the background work. This plan says what "the
same" means, where Rook differs today, and how to close each gap. It also covers first-run setup.

All code references are to `dev` at commit `c1497005`. Line numbers drift, so references name the function.
Facts about other tools were read from their docs, their source, or the installed copy. Section 6 lists what
still needs a live test.

Terms used in this plan, one per concept:

- **Main agent:** the coding agent that is Rook's own brain: Claude Code, Antigravity, Codex or Pi.
- **Orchestrator:** the tool that runs background work: T3 Code or Herdr.
- **Worker:** one background agent. In T3 Code it is a thread. In Herdr it is an agent in a pane.
- **Reporter:** a small hook or extension, shipped by Rook, that runs inside a worker and tells Rook what happened.

## 1. The four setups this plan must make equal

| # | Main agent | Orchestrator | Workers | State today |
|---|---|---|---|---|
| 1 | Claude Code or Antigravity | T3 Code | T3 threads | The benchmark. The owner's daily setup. |
| 2 | Claude Code | Herdr | Claude Code, Codex or Pi in panes | Works, with the gaps in section 4. |
| 3 | Pi | Herdr | Pi in panes | An early user's setup. The noisiest today. |
| 4 | Pi with API-key models | T3 Code | T3 threads that run Pi | Possible, but Rook cannot route to it. |

The work has three independent parts:

- **Part A, orchestrator parity:** a Herdr worker gives Rook what a T3 thread gives it. Phases 1 to 4.
- **Part B, main-agent parity:** Rook on Pi behaves like Rook on Claude Code. Phase 5.
- **Part C, setup:** install and onboarding detect what the person has, and set up what is missing. Phase 6.

Parts B and C touch different files from Part A. They can be built at the same time and merged one at a time.

## 2. Rules for every phase

- **Checks.** All checks that get a change live total under 120 seconds. Each phase names its one or two checks. A
  new check that would pass the cap replaces or speeds up an older one first.
- **Review.** Each change that is not trivial gets one final Neon Reviewer pass, blockers only, at most two rounds.
- **Every State.** A model is required where this plan says so: the held-finish queue, the send record, the answer
  path and the deploy of a reporter. Each model runs in a few seconds.
- **The LLM judges.** Code delivers facts. Rook decides whether a fact matters and whether to speak or answer PASS.
  Nothing gates news on a keyword or a pattern in text that an agent or a person wrote. This plan never picks out
  "question tools" by name. It reports the native signal and the open tool call, and Rook reads them.
- **Permissions.** Rook uses the harness's own permission modes. No phase adds a gate, a confirm card or a warning.
  Rook never answers a worker's permission request, on either orchestrator.
- **No limits.** No phase adds, lowers or changes a token allowance, a character limit, a handoff size cap, a
  context or turn cut, or a token-saving technique. Where making two paths equal would change a size rule, the
  item says so and waits for the owner. Every builder and reviewer brief carries this rule.
- **Ownership.** The installer owns only what it recorded when it created it. A rerun never widens the record.
  Rook never edits a person's own agent files without a clear yes, and it records each such step for removal.
- **Database.** New tables only. No column is added to an existing table.
- **Public repo.** No personal value in code, comments, checks or models. Write "the owner".
- **T3 Code stays the benchmark.** No phase makes the T3 path worse to make the paths equal. Where the T3 path
  changes, the item says so.

## 3. What "the same experience" means

This list is the contract. Section 4 measures today's code against it, and the parity check in Phase 3 enforces it.

| # | The person's experience |
|---|---|
| E1 | **Start.** One request starts a worker with a brief, a model and an effort from the role table. It appears on the work list and as a planet on the overlay. |
| E2 | **Follow-up.** A message reaches an idle worker, or steers a running one. |
| E3 | **Record.** Every send is in the journal, tied to its turn and its work entry. After a restart Rook knows whether it landed. |
| E4 | **Finish.** Rook gets the worker's own final message, not a copy of its screen. The report is read the same way. |
| E5 | **Grouping.** Finishes that land close together reach Rook as one turn. |
| E6 | **Quiet.** Rook may answer PASS on a routine finish. The finish stays on the list as "finished, not yet told". |
| E7 | **Questions.** A question reaches Rook within seconds, with its text and options. Rook asks the owner and sends the answer back. |
| E8 | **Permissions.** A permission request is announced. The owner answers it in the orchestrator. Rook never answers it. |
| E9 | **Reading.** Rook can read a worker's recent history on request. |
| E10 | **Lists.** The work list, `relay.py status`, the phone and web work view, the mailbox and `relay.py inbox` show the worker. |
| E11 | **Night.** Hands-off mode's ledger and wake facts cover the worker. |
| E12 | **Restart.** Watches, untold news and uncertain sends survive a Rook restart. |
| E13 | **Session tracking.** The watch follows a worker that moves to a new session. |
| E14 | **Report-back.** A worker tells Rook with the same command and the same brief template. |

## 4. Where Rook stands today

### 4.1 Herdr workers against T3 threads

| # | T3 thread | Herdr worker | Gap |
|---|---|---|---|
| E1 | `t3_thread_launch`, role table, work entry, planet | `relay.py herdr start`, role table for Claude Code and Codex. No work entry. | No work entry. The role table has no Pi row. |
| E2 | `mode: "auto"` steers or starts | `herdr.send` refuses a working agent | No steering. |
| E3 | `sends` table, `send_receipt` after a restart | `herdr-sends.json` only | No journal row, so no work link, ledger, send fan or `why` trace. |
| E4 | Last message through `last_words` | Pi: reply text from the session file. Others: the last 6,000 characters of the screen. | Screen copies for Claude Code and Codex. No report parsing. |
| E5 | One release per poll, 15 to 60 s | Each pushed finish is released alone within about a second | Finishes arrive one by one. |
| E6 | No PASS on a fresh finish | The same | A gap on both. |
| E7 | Request text and options, answered with `t3_pending_request` | "blocked", with the screen. No answer path. | No structure, and no answer by voice. |
| E8 | Announced, answered in T3 Code | Not told apart from a question | No way to tell the two apart. |
| E9 | `t3_thread_read` | 40 screen lines, or flat Pi text that ignores branches | No clean history. |
| E10 | All lists | Mailbox item on a block only | Absent from the work list, status, the work view and the inbox. |
| E11 | Ledger and wake facts | "state unknown", no ledger rows | Broken. |
| E12 | Yes | Yes, through its own file | Equal in effect. |
| E13 | Not needed | The switch is noticed, but the old file is still read | Reads the wrong file after `/new` or `/resume`. |
| E14 | `relay.py tell` with the thread id | No protocol. A tell from a pane is labelled as a T3 thread and is told twice. | Missing. |

Other differences found: a Herdr worker that is gone is announced, and a T3 thread that is gone is dropped
silently. The watcher never updates a Herdr roster row, so a planet can show "working" for 5 minutes after a
finish. The `orchestrator` setting does not decide which tools the main agent gets. The delegate skill is written
for T3 Code only.

### 4.2 What Herdr can and cannot give

Checked against Herdr 0.9.5, its latest preview build and its source.

- Herdr knows **that** a worker waits: the `blocked` state. It never has the question's text or options. No API
  field returns them. `state_labels` is display text, capped at 80 characters.
- Herdr answers a waiting worker only with key presses: `agent send-keys` and `pane send-input`. No method answers
  a question by id. `agent prompt` refuses a blocked worker.
- For Claude Code, Codex and Antigravity, Herdr reads the state from the screen. Its own hooks report only the
  session. For Pi, Herdr's extension reports working and idle exactly.
- A Pi dialog shows as "working" in Herdr 0.9.5, because Herdr's Pi extension does not listen to Pi's
  `ui_prompt_start` and `ui_prompt_end` events. The upstream issue is open. The preview build reads Pi's terminal
  status reports, which should fix it. That is not in a stable release.
- Herdr has its own plugin system. A plugin runs commands on Herdr events. It sees nothing beyond the API, so it
  adds no question data. Rook does not need one.
- Herdr closes outside pull requests automatically. Rook cannot send a fix upstream. It can file an issue.

So the question text and the clean final message must come from the agent itself. Each agent can give them:

| Worker agent | Clean finish | Question text and options | Permission request |
|---|---|---|---|
| Pi | `agent_settled`, then the session file | `ui_prompt_start` gives the kind and title. The open tool call gives the arguments. | Pi has none of its own. |
| Claude Code | `Stop` hook: `last_assistant_message`, `background_tasks` | `PreToolUse` on `AskUserQuestion`: the full questions and options | `PermissionRequest` hook |
| Codex | `Stop` hook or `notify`: the last message | Not documented. Needs a probe. | `PermissionRequest` hook |

Without a hook, the session file still gives a clean finish after the fact: Pi's session file, Claude Code's
transcript, and Codex's rollout file.

### 4.3 Rook on Pi against Rook on Claude Code

The harness contract is mostly met: speech stream, steer, stop, screenshots, send bookkeeping, usage facts and warm
resume all exist in `pi_harness.py`. A person would notice these differences, worst first:

1. **A Pi-only person loses Rook when Pi fails.** A failed setup turn kills Pi and falls back to Claude Code, even
   when Claude Code is not installed. On Claude Code the same failure is spoken as a sign-in fix.
2. **Rook cannot route work to Pi workers.** `models.toml` has no Pi provider. Role picks, starters and the build
   thread all say "none installed" on a Pi-only machine. T3 Code ships a Pi worker driver, switched off by default.
3. **An API-key setup is never checked.** No install or verify step runs `pi auth check`. A key that lives only in
   a shell profile probably does not reach Rook's login service.
4. **The person's own Pi extensions never load.** Rook runs Pi with `--no-extensions`. A model that comes from an
   extension fails with only a line in the log. Onboarding wrongly says the person's extensions can add checks.
5. **No retry and no failover.** Pi errors carry no failure kind, so the one retry and the agent switch never run.
   `agent_fallbacks` names agents, not Pi models.
6. **Many Pi model names are refused.** The name check rejects uppercase letters, `_`, `:` and `@`. Effort cannot
   be `off` or `minimal`.
7. **The sign-in fix names `/login` only.** An API-key person needs a different line.
8. **No live proof on Pi 1.8.** The last live turns ran on an older Pi and before several harness changes.
9. **Smaller differences:** no question-card tool, no side-chat, Pi is often not found under the Mac login service,
   and `relay.py set permission_mode` is accepted silently.

### 4.4 Setup today

- `get.sh` takes the first agent on PATH in a fixed order. Pi is last. A rerun without `--agent` resets a saved
  agent to the first one on PATH. Nothing checks which agent is running the install, and onboarding never
  confirms the agent aloud.
- T3 Code and Herdr are offered as "extras" late in the runbook. With neither, Rook says background work is not
  available. Nothing installs T3 Code.
- `relay.py herdr install` records nothing, so the uninstaller cannot remove Herdr. It installs no agent
  integration and starts no server.
- `relay.py verify` checks nothing about T3 Code, Herdr or the main agent's T3 sign-in.
- Each agent's T3 sign-in is done by hand, lasts 30 days and cannot refresh.

## 5. Decisions for the owner

Each decision blocks only the item named. The recommendation is the default if the owner says "your call".

| # | Decision | Blocks | Recommendation |
|---|---|---|---|
| D1 | A fresh routine finish: (a) list only, never spoken, (b) one short count line that points to the list, or (c) Rook's judgment per batch. This changes the T3 path too. | Phase 1 | (c). Rook is the judgment layer. Never PASS on a question or a permission request. |
| D2 | One size rule for a finish. Today a T3 finish carries what `last_words` selects. A Pi finish carries the whole reply with no cut. Making them equal changes one of them. | Phase 3 | Use `last_words`, unchanged, for both. This applies T3's existing rule to Herdr. It is listed here because the no-limits rule requires the owner's yes. |
| D3 | May Rook answer a Herdr worker's question with key presses? Today the rule is "never send keys". | Phase 4 | Yes, for questions only. Code builds the keys from the chosen option. Never for a permission request. |
| D4 | May Rook send to a Herdr worker that is still working? | Phase 4 | Yes, where the probe shows the agent takes input in the middle of a turn. |
| D5 | May Rook install its reporter for the person's own panes? That writes one file into the Pi extensions folder, or hook entries into the person's Claude Code or Codex settings. | Phase 3, last step | Offer it once, on a clear yes, and record it for removal. Workers that Rook starts need no install. |
| D6 | May Rook run `herdr integration install` for an agent? It edits the person's own agent files. | Phase 6 | Yes, on a clear yes per agent. Removal goes through Herdr's own uninstall. |
| D7 | The default with no orchestrator: Rook's installer fetches T3 Code's official release and runs it as a service. The spoken and written line names T3 Code and says Rook is not part of it. | Phase 6 | Go. Fetch the official release at install time. Never ship or mirror a copy, and never use T3's logos. |
| D8 | The main agent's T3 sign-in lasts 30 days and cannot refresh. Choices: (a) the person signs in again each month, (b) Rook asks T3's own command line for a local session at each start, (c) Rook uses the `t3` command only. | Phase 6 | Probe (b) first. Take it if the session can carry the person's access level. Otherwise (a), with Rook saying so before the sign-in ends. |
| D9 | Other machines: T3 Connect needs a T3 account, free for up to three host machines. Pairing over the local network or Tailscale needs none. | Phase 6 | Rook states both facts and asks. No account by default. |
| D10 | T3 Code releases about twice a week. Follow its stable channel, or pin a version? | Phase 6 | Follow stable. `relay.py verify` checks that the tools Rook needs exist. |
| D11 | Where does Rook live when the person has a separate server machine? Rook's voice and overlay run where the person sits. | Phase 6 | For now: Rook and the T3 server on the desk machine, with other machines joined to T3. Rook on a server with a thin client at the desk is separate work. |
| D12 | When Pi cannot answer and no other agent is installed, Rook speaks the fix and stays on Pi. May `agent_fallbacks` also name a second Pi model? | Phase 5 | Yes to both. |
| D13 | May Rook's Pi session load named extensions of the person's own, so a model that an extension provides works? | Phase 5 | Yes, as a named list that onboarding fills. Never all of them. |
| D14 | Add Pi's `ask_question` tool to Rook's fixed Pi tool list, so Rook on Pi can raise a question card? An earlier decision fixed that list. | Phase 5 | Yes, after the probe. Leave the rest of the list alone. |
| D15 | A worker that is gone: T3 drops it silently, Herdr announces it. Which one, for both? | Phase 1 | A fact to Rook, and Rook may answer PASS. |
| D16 | In the careful and automatic permission modes, a T3 send may pass without a card while a Herdr send raises one. Make them equal? | Phase 2 | A note for the owner, as the permission rule requires. Recommend equal treatment. No mechanism is built. |
| D17 | Live proofs make real model calls and need a scratch Herdr session and a fresh-machine T3 install. | Section 6 | Yes, at a time the owner names. |
| D18 | Ultimate and Pi Durable do not use Pi's session files. Ultimate is a web app over its own database. Watching them needs a separate adapter. | Later | Not now. Ask the early user first how they run it. |

Questions for the early user, to send with the first build:

1. Which question extension and which background-task extension do you run in Pi?
2. While a Pi question is open, does `herdr agent get` show `blocked`?
3. Is your Herdr on the stable or the preview channel?
4. Do you run Ultimate inside a Herdr pane, or in its own browser window?

## 6. Probes before building

Each probe uses scratch folders and touches no live state. Probes that start an agent make real model calls (D17).

| # | Question | Decides |
|---|---|---|
| P1 | In a scratch Herdr session: is Pi's open tool call on disk while a question dialog is open? Does `ui_prompt_start` fire for dialogs that are not questions? | Phase 3 |
| P2 | Do a Pi extension loaded with `-e`, a Claude Code plugin loaded by flag, and a Codex hook or `notify` set by flag all work in a pane? Does a Codex hook need a trust step each time? | Phase 3 |
| P3 | Which keys answer a Claude Code question, a Pi select and a Pi confirm? Does the worker's own record then show the answer Rook meant? | Phase 4 |
| P4 | What happens to a prompt sent while Pi, Claude Code and Codex are working? Does Herdr's finish counter still mark the right turn? | Phase 4 |
| P5 | Does `herdr server` start agents with no client ever attached? | Phase 6 |
| P6 | On a fresh Linux machine and a fresh Mac: T3's installer and `t3 service install`. Unpacked size, unit name, port, and whether it asks for a password. | Phase 6 |
| P7 | Does a session from `t3 auth session issue` work on the MCP endpoint? Which access level does it get? Can each agent send it? | D8 |
| P8 | Which T3 tools work for a client outside T3: `t3_pending_request`, `t3_thread_organize`, `orchestrator_capabilities`? `delegate_task` does not. | Phase 6 |
| P9 | T3's Pi driver: how it is switched on, its provider id, and the model selection fields for a Pi model. | Phase 5 |
| P10 | A full live Rook turn on Pi 1.8 with an API-key model: speech, stop, a screenshot, a send from a script, warm resume. What do Pi's error events carry? What does `pi auth check` print? | Phase 5 |
| P11 | The environment markers each agent sets for its shell tool: Codex, Antigravity, and Claude Code in a plain terminal. | Phase 6 |
| P12 | Can a desktop T3 app, installed later, share its data folder with a service Rook installed? | Phase 6 |

A probe that answers "no" removes that piece for that agent. It does not block the phase for the others.

## 7. The phases

### Phase 1. Quiet and visible

Small changes that stop the noise for a person who runs many Herdr workers. No new design.

#### 1a. Group Herdr finishes

- **Today.** `Watcher.push` marks the pushed pane, and `poll(only=dirty)` releases its news at once.
- **Build.** A pushed read still runs at once. A worker that waits on the owner is released at once. A routine
  finish goes into the held list and leaves with the next full poll, 15 to 60 seconds later, as T3 news does.
- **Hole.** A push must never delay the timed full poll. That rule exists and stays.
- **Model.** The held list with pushes, full polls and a restart. Invariants: no finish is lost, none is told twice,
  and a waiting worker is never held.

#### 1b. PASS on a routine finish (D1)

- **Today.** The finish text ends "Tell the owner what was done". PASS is offered only for news that waited.
- **Build.** One function builds the closing instruction for both orchestrators. It lets Rook tell the finish or
  answer PASS. `news_turn` gets the same change for fresh batches. A worker that waits on the owner never gets the
  PASS line.
- **This changes the T3 path.** The owner hears the new behaviour on the benchmark setup first.

#### 1c. Herdr workers on the lists

- **Build.** `Watcher.add` and `Watcher.drop` stop skipping Herdr. A Herdr send makes or links a work entry the way
  a T3 send does. The entry's worker id is `herdr:NAME`. `relay.py status` counts Herdr's `working` as running.
  The phone and web work view then show Herdr workers with no new code, because they read the same file.
- A finish that Rook answered PASS on stays under "finished, not yet told".
- **Small fixes in the same change.** The watcher updates a Herdr roster row on a finish and on a block.
  `queue_wake` matches a Herdr watch to its roster row. The work list's "in T3 Code" wording names the right tool.

#### 1d. A worker that is gone (D15)

- **Build.** One text for both orchestrators, delivered as a fact.

#### 1e. Report-back from a pane

- **Today.** `relay.py tell` and `relay.py work update` identify the caller by `T3CODE_THREAD_ID`.
- **Build.** With no T3 thread id, they read `HERDR_PANE_ID`, which Herdr sets in every pane. The tell is linked to
  the Herdr worker, labelled as one, and quiets the watcher's own report of that turn, as it does for T3.

- **Checks for the phase.** `watch` and `work`, plus the model.

### Phase 2. One record

#### 2a. Herdr sends in the journal

- **Today.** A Herdr send lives only in `herdr-sends.json`. Rook's core learns of it when `relay.py` calls the
  socket's `watch` verb.
- **Build.** That handler writes a `sends` row for the send, with the turn that made it. It uses the existing
  columns. The worker id is `herdr:NAME`. `herdr-sends.json` stays as the guard that is written before the prompt
  goes out. After a restart, `send_receipt` asks the Herdr record for a Herdr row. It never asks T3 about it.
- **What this turns on with no further code:** the work link, the hands-off ledger, the overlay's send fan,
  promises, the landing tally and the sends part of `relay.py why`.
- **Model.** One send across both records, with a crash at each step. Invariant: an uncertain send is told once and
  never sent again.

#### 2b. Mailbox and inbox

- **Build.** A Herdr worker's decision line and its question make the same mailbox items as a T3 thread's.
  `relay.py inbox` lists Herdr workers that wait on the owner. `mailbox.sync` checks live Herdr workers.

#### 2c. One delegate skill

- **Today.** `skills/delegate` is written for T3 Code. Herdr has its own skill in the Herdr plugin. The prompt never
  says plainly which orchestrator this Rook uses.
- **Build.** The delegate skill's steps become neutral: start a worker, send, read, answer, report back. Each
  orchestrator keeps one flat reference file with its commands. The brief template is shared. One prompt line
  states the default orchestrator and which ones are present.
- **The `orchestrator` setting becomes real.** It decides the default for a hand-off that names no tool. Tools
  still attach by detection, so a person with both can name either. The old value `pi` stays valid in saved files
  and means Herdr with Pi workers.
- **Not built.** A neutral tool layer over both orchestrators. It would hide T3's own tools and change the
  benchmark.

- **Checks for the phase.** `rook-mailbox` and `relay-herdr`, plus the model.

### Phase 3. Clean finishes and real questions

This phase replaces screen copies with the worker's own record.

#### 3a. One reader for session files

- **Build.** One module with three readers that return the same shape: the final reply, how the turn ended, the
  open tool calls with their arguments, the model, and the session file.
  - **Pi.** Walk from the last line to the root by `parentId`. Skip the header line. Keep tool calls and tool
    results. An open tool call is one with no result on the branch.
  - **Claude Code.** The transcript for the session id that Herdr reports.
  - **Codex.** The rollout file. Its turn-complete record holds the last message.
- It replaces `herdr.pi_text`, `herdr.pi_turn` and `herdr.pi_session`. `relay.py herdr read` and `relay.py pi read`
  use it, so reading a worker's history is clean and follows the live branch.
- **Session switch.** When Herdr reports a new session for the pane, the watch moves to the new file. Rook is told
  once what became of its own message in the old session.
- **Size rule.** See D2. Nothing else about size changes.

#### 3b. The reporter

- **What it is.** One small piece per agent that sends facts to Rook's socket through one command,
  `relay.py worker report`. The command reads the agent's own event on standard input and maps it.
  - **Pi:** an extension. It reports a dialog opening and closing with its kind and title, the tool call that was
    running when the dialog opened, the final reply at `agent_settled`, and each session change. It also raises
    Herdr's own `blocked` signal, so Herdr 0.9.5 shows a Pi dialog as waiting.
  - **Claude Code:** a plugin with hooks for `Stop`, `PreToolUse` and `PostToolUse` on `AskUserQuestion`,
    `PermissionRequest` and `SessionStart`.
  - **Codex:** the hooks or `notify` that P2 shows to work.
- **No install by default.** A worker that Rook starts gets its reporter by a launch flag: Pi's `-e`, Claude
  Code's plugin flag. Nothing is written into the person's own agent folders.
- **The person's own panes.** A pane the person started has no reporter. It gets the session-file reader, then the
  screen. D5 offers a one-time install so those panes report too.
- **The poll stays the source of truth.** A report only adds facts and speed. When Rook is not running, a report is
  dropped, and the next poll reads the session file. No spool file.
- **No question list.** The reporter never decides that a tool "is a question" by its name. It sends the native
  signal and the open call. Rook reads them.
- **Holes.**
  - After a Herdr restart, Herdr resumes an agent without Rook's flag. That worker falls back to the reader.
  - A dialog raised by another extension gives only its kind and title. The options are not visible to any
    observer. Rook then reads the screen for them.
  - A report from a pane must be tied to its pane and session, so an old report cannot be taken for a new turn.

#### 3c. One path for worker news

- **Today.** `poll_one` builds T3 news and `read_herdr` builds Herdr news, with different texts and different side
  effects.
- **Build.** Both fill one record: worker, state, final reply, question with options, permission request, session.
  One function writes the text for Rook from that record. One function applies the effects: work entry, mailbox
  items, roster row, decision capture. The only difference in the text is the name of the tool.
- A Herdr finish is read through `last_words`, as a T3 finish is, once D2 is settled. A decision line then gets
  the same lead on both.
- A question and a permission request are told apart on Herdr, because the reporter says which one it is.

#### 3d. The parity check

- One list of scripted cases: start, finish, two finishes together, a PASS, a question, an answer, a permission
  request, a steer, a worker gone, a session change, a restart in the middle of a turn, and a night turn.
- It runs each case against the stand-in T3 and the stand-in Herdr. It asserts the same text for Rook apart from
  the tool's name, and the same work, mailbox, roster and journal effects.
- It replaces the overlapping cases in `watch` and `relay-herdr`, so the total run time does not grow.
- From then on, a change that makes the two orchestrators differ fails this check.

- **Checks for the phase.** The parity check and `watch`.

### Phase 4. Answer and steer

#### 4a. Answer a question by voice (D3)

- **Build.** `relay.py herdr answer WORKER --question ID --option N`, or `--text`. Code turns the choice into key
  presses for that agent and dialog kind, from the table P3 produces, and sends them with Herdr's own key
  command. The main agent never writes key names.
- **Proof of the answer.** The reporter's closing event carries the answer the worker recorded. When it differs
  from the choice, Rook gets that fact. When no closing event comes, Rook is told the answer is not confirmed.
- **Never for a permission request.** The command refuses one. Rook announces it and the owner answers in Herdr,
  as with T3 Code.
- **A worker with no reporter** has no question id. Rook asks the owner to answer in Herdr, as today.
- `mailbox.answer` then accepts a Herdr question the way it accepts a T3 one.
- **Model.** Question open, answer sent, closed or not confirmed, with the owner answering in the pane at the same
  moment. Invariant: Rook sends keys only into the dialog it read.

#### 4b. Steer a working worker (D4)

- **Build.** `herdr.send` accepts a working worker for the agents that P4 clears. The send is recorded as a steer.
  The finish that follows covers the run, as a steered T3 turn does.
- A worker that shows a dialog is still refused, because a typed prompt would answer the dialog.

#### 4c. A worker that runs again by itself

- **Build.** A Herdr watch lasts as long as a T3 watch: until 30 minutes of quiet. A later finish on the same
  watch is told as a follow-up. This covers background tasks that wake a worker, with no task list from the agent.
  Claude Code's own list of running background tasks is added as a fact where the hook gives it.

- **Checks for the phase.** The parity check and `relay-herdr`, plus the model.

### Phase 5. Rook on Pi

#### 5a. Never lose Rook on a Pi-only machine (D12)

- **Build.** `harness.pick` checks that a fallback agent is installed before it is used. A failed Pi setup turn is
  spoken as the fix, as on Claude Code, and Rook stays up on Pi. `agent_fallbacks` accepts an entry with a model,
  so a person can fall back from one Pi model to another.
- The fix line has two forms: one for a sign-in, one for an API key.

#### 5b. Pi in the role table

- **Build.** `models.toml` gains a Pi provider, with its Herdr kind and its T3 provider id from P9. Pi models are
  the person's own, so the shipped row means "Pi's default model". The person's own table names others.
- Role picks, starters and the build-thread step then work on a Pi-only machine. Review roles still pick a
  different model family when the table names one.
- `relay.py herdr start` accepts an effort for Pi and passes it as Pi's thinking level.

#### 5c. Keys, names and extensions

- **Build.** `relay.py verify` gets a real agent row for Pi from `pi auth check`. The runbook tells an API-key
  person to store the key with Pi's own login command, so the login service sees it. It says a key in a shell
  profile does not reach Rook.
- The model name check accepts the characters Pi model names use. The effort setting accepts Pi's levels.
- A named list of the person's own Pi extensions loads in Rook's Pi session (D13). Onboarding fills it when the
  chosen model does not load without one. The wrong onboarding sentence about extensions is corrected.
- On a Mac, Rook finds Pi the way it finds its other tools.

#### 5d. Failure kinds

- **Build.** The Pi harness sets a failure kind from the fields that P10 finds in Pi's error events. The one retry
  and the agent switch then work on Pi as they do on Claude Code. No kind is guessed from free text.

#### 5e. The question card (D14) and the live proof

- **Build.** After the probe, `ask_question` joins Rook's Pi tool list and maps to Rook's existing card.
- **The proof.** P10 is repeated as a named live run before the phase is called done.
- **Not built now.** A side-chat on Pi. Codex and Antigravity lack it too.

- **Checks for the phase.** `pi-harness` and `models`.

### Phase 6. Setup

The order a new person goes through. Stage one is the runbook, run by their own coding agent. Stage two is Rook's
spoken onboarding.

#### 6a. Know the agent

- **Build.** `get.sh` picks the agent in this order: an explicit `--agent`, then the environment markers of the
  agent that is running the install, then the PATH order. A rerun with no `--agent` keeps the saved agent.
- Onboarding says which agent Rook runs on and asks once whether to keep it.

#### 6b. Know the orchestrator

- **Build.** The scan looks for T3 Code and Herdr, including the markers that show the install itself runs inside
  one of them. One found: Rook uses it. Both found: Rook asks which is the default, and both stay usable.
- The orchestrator step moves from the runbook's extras to its own step, because background work is core.

#### 6c. None found: T3 Code by default (D7 to D11)

- **Build.** On a yes, the runbook fetches T3 Code's official installer, checks it the way T3's own script does,
  and installs T3's background service. It installs nothing on Intel Macs, which T3 does not support.
- **Ownership.** One install record holds what Rook created: the launcher, the service, the version folders. Rook
  takes ownership only when none of them existed before. Removal calls T3's own uninstall, and only for an install
  Rook made. T3's data folder, with the person's projects and threads, is never removed.
- **The person still needs T3's screen.** The service serves T3's own web app. The runbook prints the pairing link
  from T3's command so the person can open it. Rook says once that worker agents are set up there.
- **Worker agents.** Every agent that runs workers must be installed and signed in on that machine. For a Pi-only
  person, the runbook switches T3's Pi driver on by the method P9 finds.
- **The main agent's sign-in.** By D8.
- **Other machines.** By D9. Rook cannot link machines itself. It walks the person through T3's own command.
- **Wording.** Plain and factual: T3 Code is an app by T3 Tools, installed from its official release, and Rook is
  not part of it. The owner approves the exact line.
- **Hole.** Rook never turns on T3's own remote-access options by itself. On a machine that already serves
  something on its Tailscale name, they could collide.

#### 6d. Herdr by choice (D6)

- **Build.** `relay.py herdr install` records what it installed. Where P5 passes, Rook also sets up Herdr's
  headless server as a login service, so a person never has to open Herdr's full-screen view first.
- For each agent the person uses as a worker, Rook offers Herdr's own integration, says which of the person's
  files it edits, and runs it on a clear yes. The step is recorded.
- The reporter needs no install for workers Rook starts. D5 covers the person's own panes.

#### 6e. Pi by choice

- **Build.** With `--agent pi`: the checks of 5c, a model pick from Pi's own model list, and the T3 sign-in for Pi
  when T3 Code is the orchestrator. Onboarding states that Pi acts without asking, as it does today.

#### 6f. Verify

- **Build.** `relay.py verify` gains two rows. `orchestrator`: the T3 server answers and the main agent can reach
  its tools, or Herdr's server answers. `workers`: at least one worker agent can start.
- Each row prints the one command that fixes it.

- **Checks for the phase.** The onboarding check and the installer's own cases for the new record. A fresh-machine
  walk in a container is run once for the phase, on the owner's go. It is a proof, not a check for each change.

### Later, not in this plan's build

- **Herdr workers on another machine.** They are polled, read from the screen, and get no reporter. Parity needs
  the session file read over the link, and one list of machines in place of two.
- **Build threads and research dives on Herdr.** They need T3 Code today.
- **Ultimate and Pi Durable.** See D18.
- **A side-chat on Pi, Codex and Antigravity.**

## 8. Order and dependencies

| Phase | Items, in build order | Needs |
|---|---|---|
| 1 | 1a, 1b, 1c, 1d, 1e | D1, D15 |
| 2 | 2a, 2b, 2c | Phase 1; D16 as a note |
| 3 | 3a, 3b, 3c, 3d | Phase 2; P1, P2; D2; D5 for the last step |
| 4 | 4a, 4b, 4c | Phase 3; P3, P4; D3, D4 |
| 5 | 5a, 5b, 5c, 5d, 5e | P9, P10; D12, D13, D14 |
| 6 | 6a, 6b, 6c, 6d, 6e, 6f | P5 to P8, P11, P12; D6 to D11 |

Phase 1 ships first because it fixes what a person with many Herdr workers hears today. Phases 5 and 6 do not
depend on phases 2 to 4. Each item ships to `dev` by itself, behind its own check, so the owner sees it live
before the next one starts. The builder may raise concerns on any item before starting it.

## 9. What parity will not cover

These differences come from the tools themselves. Rook says them plainly and does not hide them.

- Herdr has no screen for a phone and no web app. T3 Code has both.
- A person who starts their own pane and declines the reporter gets clean finishes, but questions from the
  screen.
- Pi has no permission modes. Rook maps none and says so.
- Pi has no web search tool. Rook on Pi uses the shell for it.
- T3 Code's sign-in rules are T3's. Rook can remind, and cannot change them.

## 10. Review record

To be filled after the cross-review: each point, kept or dropped, and why.
