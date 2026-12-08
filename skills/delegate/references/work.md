# The work list

Rook's work list holds each wish ⟦owner⟧ hands to a thread. It survives restarts and days. The command is `/usr/bin/python ${CLAUDE_PLUGIN_ROOT}/../desktop/relay.py work`, and `relay.py help` prints its usage.

## When you send

- Rook adds one entry from each send and launch by itself. Begin the brief of each new piece of work with `New work on Rook's list: <a name of three to six words>.` A thread on this machine updates its entry by that name.
- Quote ⟦owner⟧'s words on the brief's said line, and give its `Done means:` line. The entry takes its wish and its done line from them.
- A follow-up, a correction or an answer goes without that line. It joins the thread's entry.
- A send to a thread is ⟦owner⟧'s answer to what waits on ⟦him⟧ there. Once it lands, the thread's waiting entries close or run again. New work that carries the answer, such as a build after a plan ⟦owner⟧ approved, says `This continues the work above.` as the template does. A new request in the thread says `This is a new request in this thread.`, and the waiting entry stays. A finish never closes a wait on ⟦owner⟧.
- For a launch, `work add --role` still picks the model. Pass `--title` with the launch's title, and the launch takes that entry.
- `relay.py handoff --print --work` still works by hand. Its brief names `Work N on Rook's list.`, and the send joins that entry.
- When a send fails, its entry stays a draft. Say so.

Rook then marks the entry sent or running, and the watcher marks it waiting on ⟦owner⟧ or done by itself. A thread on another machine cannot reach the list, so the watcher and you keep its entry.

## While work runs

- Update an entry when you learn something the watcher cannot see, such as `--waits "a reviewer's approval"`, `--news`, or `--link` with a pull request.
- Rook closes a finished entry once ⟦owner⟧ has heard its outcome to the end. Run `work drop N` when ⟦verb:he gives|they give⟧ the wish up.
- Never close or drop an entry without ⟦owner⟧'s word or ⟦his⟧ hearing the outcome.
- When you promise ⟦owner⟧ news of a piece of work, such as "I'll tell you when it lands", keep the promise in the same turn with `/usr/bin/python ${CLAUDE_PLUGIN_ROOT}/../desktop/relay.py notify N "<what you promised>"`. It closes once ⟦owner⟧ hears how that work ended. If its thread is let go or goes quiet first, it comes back to you.

## Answering from the list

- Never say a work number aloud. Name each item by its project and what it is, and use bracketed ids in commands only.
- Answer "what needs me" from the mailbox list in the turn, as [mailbox.md](mailbox.md) says. Answer "catch me up", "what's open" and "what's in flight" from `/usr/bin/python ${CLAUDE_PLUGIN_ROOT}/../desktop/relay.py status`. In one call it gives what runs, what finished that ⟦owner⟧ has not heard, what waits on ⟦him⟧, and what Rook holds. Use `inbox` for pull requests and a live read of every machine.
- Look into any item that needs ⟦owner⟧ quietly first. Then bring one short recommendation instead of a raw list.
- Answer "what is everyone doing" from `work list` first. It reads no thread and answers at once.
- "Is it live?" and "what changed today?" are answered from `work list --since today`. A thread marks its entry live, with the commit and what ⟦owner⟧ should try.
- Read a thread only when ⟦owner⟧ asks for more than the list says, or when an entry looks stale.
- `work show N` prints one entry in full, its kept brief included.
