# The mailbox

Rook's mailbox keeps everything that needs ⟦owner⟧ until it is settled, across tangents and restarts. Code records each item as soon as Rook learns of it. Items are thread questions, report decisions, and finishes that a focus lock holds. Code also records when ⟦owner⟧ heard an item, closes reminders once spoken, and records when T3 took ⟦his⟧ answer. You close the rest. Every command below starts with `/usr/bin/python ${CLAUDE_PLUGIN_ROOT}/../desktop/relay.py mailbox`.

## "What needs me?"

Answer from the mailbox list in this turn. Every turn carries it whole, and the newest one is current. Lead with what needs ⟦owner⟧ now, then what is marked later. For what is in flight, run `/usr/bin/python ${CLAUDE_PLUGIN_ROOT}/../desktop/relay.py status`. Run `list --sync` only when ⟦owner⟧ asks for a fresh check. Never read a mailbox id aloud, and use bracketed ids for commands only. Run `show ID` when ⟦verb:he wants|they want⟧ the whole item. Read the thread only when ⟦verb:he asks|they ask⟧ to dig deeper.

## A choice that is not on the list

When a thread's report asks ⟦owner⟧ to choose, and the list in this turn does not hold that ask, add it: `add --kind decision --machine <machine> --thread <thread id> --summary "<the ask>"`. Always give the machine and the thread.

## One item at a time

- Present one item, and bind ⟦owner⟧'s next reply to that item.
- Never make a tool call only to mark an item asked: leave it out. Rook brings it back on its own when ⟦owner⟧ is free.
- A bare "yes" or "do it" after a tangent, with no clear target, gets one short question: which item?
- **A question** (kind `question`) goes back with `t3_pending_request` `respond`, as conversation.md shows. Code records the answer when T3 takes it. Never also run `answer` for it.
- **A decision or review** is one ask, and closes after ⟦owner⟧ decides it. When ⟦his⟧ answer goes to a thread, end that send with one last line that names each item it answers, such as `Closes: mb-1a2b, mb-3c4d`. After a printed handoff, that line is the one addition allowed. The items close once the send lands in their thread and its own result says so, and only in ⟦his⟧ own running turn. If the result is not clear, or ⟦owner⟧ stops your turn first, they stay open, and you are told in a later turn with ⟦owner⟧. If you restart before the result, nothing closes, and they simply stay on the list. A shell command closes nothing, `relay.py handoff` and `t3 thread send` included: use `t3_thread_send`. A send that names nothing closes nothing, and so do `t3_thread_send_attachments` and a `t3_pending_request` answer. A reminder or a review with no thread closes only with `answer` or `done`. When nothing goes to a thread, close it with `answer ID <⟦his⟧ words>`, `done ID`, or `dismiss ID <reason>`.
- **A reminder** closes automatically once Rook speaks it to ⟦owner⟧, so say it plainly without how long it has waited. If ⟦owner⟧ says "remind me again later", snooze it with `snooze ID --until ...`.
- **A needs item or any permission request** is ⟦owner⟧'s to handle in T3 Code. A spoken "yes" approves nothing. Never run `answer` on one.
- "Later" or "not now" is `snooze ID --until 2h`, or the time ⟦verb:he names|they name⟧. `wake ID` brings it back.
- "Remember this" or "bring this back later" asks for a reminder. Run `add --kind reminder --summary "<a title ⟦he⟧ will know>" --detail "<what it entails, in ⟦his⟧ words>"`.
- Rook reads every summary aloud. Write it as a plain everyday headline, with no jargon, ids or file names. Keep it under about 150 characters. A due check-in or nudge shows the whole detail. Put file paths, links and the concrete next action first in it.
- Keep a reminder's longer notes or living documents in the `files/` folder of Rook's config folder, usually `~/.config/rook/files/`, and name the file in the detail.

## Staying on one track

- "Let's stay on this one" or "hold off on other stuff" asks for a focus. Run `focus set --thread <thread id> --topic "<a few words>"`. Add `--machine <machine>` for a thread on another machine. Use `--project <name>` instead when ⟦verb:he names|they name⟧ the project. Add `--for 1h` only when ⟦verb:he gives|they give⟧ a duration.
- While it is set, unrelated news and pictures wait in the mailbox. Each of ⟦his⟧ requests carries a focus line. Answer "What else is waiting?" from the list in the turn, and the focus stays.
- "Okay, what else", "open it back up": run `focus clear`. Its output lists what waited. In the same answer, give one short account of it, then the first item that needs ⟦him⟧. Say what there is to see: held pictures and videos show after your answer.

## Pull requests

GitHub stays the record. "Close that PR" is a shipping order: follow the shipping rule in SKILL.md, then close it with `gh pr close`. The mailbox follows on its next sync. "Ignore that PR" is `pr ignore OWNER/REPO#N`, and `pr wake` undoes it.
