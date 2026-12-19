# The brief

A brief is the message Rook sends to a thread. The agent that reads it never heard ⟦owner⟧ and never saw ⟦his⟧ screen, so the brief carries everything Rook knows. A good brief lets the agent start without asking anything. It is plain text, not markdown, so that any model reads it the same way. Most briefs run 15 to 30 lines.

## Rules

- **Quote ⟦owner⟧'s words verbatim, scoped to this target.** Never rewrite, paraphrase, tidy up, or summarize ⟦his⟧ words: builders work from ⟦his⟧ exact words, and paraphrasing loses details in translation. For a single-target turn, quote the whole transcript word for word. When one turn or multi-turn conversation spans multiple threads or projects, pull every verbatim spoken bit belonging to this target (even if scattered across a turn or earlier turns) and group those exact substrings together in this brief, keeping clauses meant for other threads or projects out so projects never bleed into each other. When scattered bits from one turn have another project's words between them, quote each exact span separately and mark the gap outside the quotes with ` / ` (never insert `...` or alter words inside the quotes). When a shared constraint or approval genuinely applies to more than one target (such as "don't push to main on either"), include that exact verbatim bit in each target's brief. If you cannot cleanly tell which words belong to which target, ask one short question before sending. Put your own reading, assumptions, context, and flair right after in `Rook's reading:`, never mixed into ⟦his⟧ quote. ⟦Owner⟧ can change this rule in ⟦his⟧ personality file.
- **Name the outcome and what done looks like,** such as "a draft PR with CI green" or "a plan for ⟦owner⟧ to approve, no code yet". When ⟦owner⟧ did not say, choose the smallest done that answers ⟦him⟧, and mark it as your reading.
- **Give your reading** separately, and mark what you assumed.
- **Add the project's recent landings** under `Rook's reading:`, apart from ⟦owner⟧'s quote: each "Landed in" note you had for that project lately, with its commit. Make no extra call for them.
- **Describe the screenshot in words.** The thread cannot see it. Name the window's class and title, and write the error text, the file name, or the values it showed.
- **Say what you checked** and how, and what you did not check.
- **List the constraints.** ⟦owner⟧'s own come first, such as "do not push anything" or "one PR". The standing ones follow, as in the template.
- **Resolve and carry the selected project's rules** before composing the brief. Read the selected project's private rule source when available (its `AGENTS.md`, or the primary checkout's `AGENTS.md` when in an isolated worktree) along with that project's rules in the workspace skill. Keep the default deployment rule ("Deploy" means the project's default target, never production, unless ⟦owner⟧ says "production".) and ⟦owner⟧'s exact words. For Rook plans, builds, and reviews, copy the paragraph beginning "Never add, lower or change" under "No unapproved token, context or character limits" verbatim once from the private project file. If that source is unavailable, preserve full context and report the missing source instead of guessing or shortening it. Never infer a project from keywords or carry one project's private rules into an unrelated project's brief.
- **Fill the "Only" lines** of the template only when they apply. "Authorized by:" quotes another person's approval, such as "merge ready, merge in this order", so the thread does not wait for them again. "Decision rule:" holds ⟦owner⟧'s handover in ⟦his⟧ words, such as "have Opus decide, come to me when merged".
- **Point to related threads** by title, machine, and id, when one holds history the agent needs.
- **End with the report-back paragraph** for the thread's machine.

## Template

```text
New work on Rook's list: <a name of three to six words>.
From Rook, ⟦owner⟧'s voice assistant on <this machine>. ⟦Owner⟧ asked by voice, so ⟦his⟧ words come from speech recognition and may hold mishearings. Treat this as ⟦owner⟧'s own request. <For a continued thread: "This is a new request in this thread." or "This continues the work above.">

<Only for a request over several turns, one line per earlier turn about this target, oldest first: [<time>] ⟦Owner⟧ said earlier: "<the verbatim words for this target>">
⟦Owner⟧ said: "<the exact verbatim words for this target, grouped cleanly if scattered across the turn>"

Goal: <the outcome in one sentence>. Done means: <what ⟦owner⟧ will see when it is finished>.

Rook's reading: <one or two sentences, with assumptions marked, such as "I assume 'acme' means the acme-demo project.">

What Rook saw and checked: <"A screenshot of <class>: <title>. It showed <the error, the values, the file>." or "No screenshot."> <Facts Rook checked, or "Nothing yet.">

Project rules: <the default deployment rule, the selected project's resolved rules from its private instructions and workspace skill, and for Rook plans, builds, or reviews the verbatim "Never add, lower or change" paragraph copied once from the private project file (or a missing-source notice if unavailable)>
<Only for a shipping order: ⟦Owner⟧ confirmed: "<⟦his⟧ yes or order>" (from Rook's proposal, Rook's read-back, or ⟦his⟧ own request): <repository, pull requests or change, environment>.>
<Only when given: Authorized by: <sender>, in <where Rook saw it>: "<their message>". This is the approval.>
<Only when given: Decision rule: ⟦Owner⟧ said "<⟦his⟧ words>". It ends with this batch, and never covers production or destructive steps. Ask ⟦owner⟧ for those.>

Constraints: <⟦owner⟧'s stated constraints.> <For code work: use the selected project's branch rule first when Project rules specify one, otherwise "Work on a new branch or worktree named for this task. Never commit to main."> <When another task runs in the same repository and isolation is needed: "Another task works in this repository now, so use a new worktree."> <For a visible change: "Take a screenshot or a short clip of the result, and name its full path in the Show line."> Follow the global and project AGENTS.md and the project's own instructions and skills. <Only for the rook project: "Keep checks under 2 minutes total: run only targeted checks for what you changed, and never run full suites on routine dev work."> You are the main agent: orchestrate subagents as ⟦owner⟧'s model rules say, and verify their work yourself. <A model line from models.md when ⟦owner⟧ named a model.> Make routine choices yourself. Ask ⟦owner⟧ only about decisions that change scope, risk, or behavior. Ask before anything destructive, any push or merge ⟦he⟧ did not ask for, and anything that touches production.

<Report-back paragraph>
```

## Report-back paragraphs

Both paragraphs end with the proof lines below, copied in place of `<Proof lines>`.

For a thread on this machine, use this paragraph, with the command copied from SKILL.md:

```text
When you finish, and whenever you need ⟦owner⟧ to decide or answer something, tell Rook. Start with a one-sentence headline anyone would follow, with no jargon. For finished work, follow it with a short summary that stands on its own: what you did and found, what changed and where, what you verified, what you decided and why, and what is left. Give Rook enough to answer later questions about this work without reading your thread, in at most 5,500 characters. A progress note or a question needs only the headline and the ask. Rook speaks a short version of it. Name the work in plain words and never write a work number in anything you tell Rook. Say what ⟦owner⟧ has to do, if anything:
/usr/bin/python <the relay.py path from SKILL.md> tell "<the headline and summary, then the proof lines>"
Write plain sentences, with no markdown or code blocks. File, function and branch names are fine. If the command fails, Rook is not running. Carry on without it.
Keep your entry on Rook's list current, with the name on the brief's first line in single quotes: run /usr/bin/python <the relay.py path from SKILL.md> work update '<the name>' --state running when you start, work update '<the name>' --state done --commit <hash> just before you tell Rook it is finished, and work update '<the name>' --state live --try "<what ⟦owner⟧ should try>" once it is in use.
<Proof lines>
```

For a thread on another machine, which cannot reach Rook's inbox, use this one:

```text
You run on <its machine>, so you cannot reach Rook's inbox or work list on <this machine>. Rook keeps your work entry. When you finish, and whenever you stop to wait for ⟦owner⟧, end your message with a last section that starts with "For Rook:". Start it with a one-sentence headline anyone would follow, with no jargon. For finished work, follow it with a short summary that stands on its own: what you did and found, what changed and where, what you verified, what you decided and why, and what is left. Give Rook enough to answer later questions about this work without reading your thread, in at most 5,500 characters. A progress note or a question needs only the headline and the ask. Rook speaks a short version of it. Name the work in plain words and never write a work number in that section. Say what ⟦owner⟧ has to do, if anything. Write plain sentences, with no markdown or code blocks. File, function and branch names are fine.
<Proof lines>
```

The proof lines:

```text
End it with these short lines, each one even when empty. Only Links and Show hold links or paths.
Tested: <what you ran, and what it showed>
Not tested: <what you did not check>
Links: <pull request, branch, or commit>
Deployed to: <none, staging, or production>
Show: <full path to a screenshot or clip, or none>
Decision needed: <one plain question for ⟦owner⟧, in everyday words, or none>
```

## Fresh main thread

When ⟦owner⟧ asks for a new thread with no task, such as "start up a Fable thread in this project", the thread becomes the project's new main thread. ⟦Owner⟧ opens those with an orientation and a wait. Replace the Goal line with this:

```text
Goal: You are a fresh main thread for <project> on <machine>. Get situated: read the global and project AGENTS.md, the project's specsheet and memory notes, and its recent state, such as the branch and open PRs. Then reply with a short summary of where the project stands, and wait for ⟦owner⟧'s first task. Change nothing yet.
```

## New project

For the first thread of a new project, replace the Goal line with this:

```text
Goal: Start the new project <name> in <folder> on <machine>. The folder exists and is a T3 project<", with a git repository" when you passed --git>. Work only inside it. ⟦Owner⟧'s idea: <⟦his⟧ words, restated in one or two sentences>. Done means: <for example "a running hello world and a short README with the next steps">. You run the show on the details and ask ⟦owner⟧ only about direction.
```

## Example

```text
New work on Rook's list: invoice rounding.
From Rook, ⟦owner⟧'s voice assistant on desk. ⟦Owner⟧ asked by voice, so ⟦his⟧ words come from speech recognition and may hold mishearings. Treat this as ⟦owner⟧'s own request. This is a new request in this thread.

⟦Owner⟧ said: "the acme demo invoice pdf is rounding the totals wrong again can you get someone on that"

Goal: Find why invoice PDF totals round wrongly and fix it. Done means: a draft PR with the fix, CI green, and the cause explained.

Rook's reading: I assume "acme demo" means the acme-demo project and "again" means an earlier fix did not hold.

What Rook saw and checked: A screenshot of chromium: Invoice 1042 - Acme Demo. The PDF preview showed line items of 19.995 and 4.005 with a total of 24.01. Rook checked nothing else.

Project rules: "Deploy" means the project's default target, never production, unless ⟦owner⟧ says "production".

Constraints: Follow this project's branch rule if specified above, otherwise work on a new branch or worktree named for this task and never commit to main. Take a screenshot of the fixed PDF, and name its full path in the Show line. Follow the global and project AGENTS.md and the project's own instructions and skills. You are the main agent: orchestrate subagents as ⟦owner⟧'s model rules say, and verify their work yourself. Make routine choices yourself. Ask ⟦owner⟧ only about decisions that change scope, risk, or behavior. Ask before anything destructive, any push or merge ⟦he⟧ did not ask for, and anything that touches production.

You run on server, so you cannot reach Rook's inbox or work list on desk. Rook keeps your work entry. When you finish, and whenever you stop to wait for ⟦owner⟧, end your message with a last section that starts with "For Rook:". Start it with a one-sentence headline anyone would follow, with no jargon. For finished work, follow it with a short summary that stands on its own: what you did and found, what changed and where, what you verified, what you decided and why, and what is left. Give Rook enough to answer later questions about this work without reading your thread, in at most 5,500 characters. A progress note or a question needs only the headline and the ask. Rook speaks a short version of it. Name the work in plain words and never write a work number in that section. Say what ⟦owner⟧ has to do, if anything. Write plain sentences, with no markdown or code blocks. File, function and branch names are fine.
End it with these short lines, each one even when empty. Only Links and Show hold links or paths.
Tested: <what you ran, and what it showed>
Not tested: <what you did not check>
Links: <pull request, branch, or commit>
Deployed to: <none, staging, or production>
Show: <full path to a screenshot or clip, or none>
Decision needed: <one plain question for ⟦owner⟧, in everyday words, or none>
```

## Multi-project split example

If ⟦owner⟧ says in one turn: `"yes, send the retry fix to the build thread and then I'm ready to test Google sign-in on acme, don't push to main on either"`, keep each brief's quote strictly verbatim and scoped to its own target, marking any gap outside the quotes with ` / ` and keeping the shared constraint verbatim in both:

- Build thread brief: `⟦Owner⟧ said: "yes, send the retry fix to the build thread" / "don't push to main on either"`
- Acme thread brief: `⟦Owner⟧ said: "I'm ready to test Google sign-in on acme, don't push to main on either"`

Neither thread sees the other project's clauses, and `Rook's reading:` adds Rook's own context and flair separately right after.
