---
name: dark
description: "Turn Rook dark, as if ⟦owner⟧ turned it off for a while, hold updates without going dark, and bring it back online. While dark, the swarm is gone, Rook takes no screenshots, and every message waits until Rook comes back. Use when ⟦owner⟧ asks Rook to go dark or quiet, to stay dark longer, to wake up or come back online, to hold or release updates, such as \"go dark for an hour\", \"go quiet until three\", \"stay dark for another hour\", \"wake up\", \"good morning, I'm up\", \"come back online\", \"hold updates for half an hour\", \"release updates\", \"what came in\", \"are you dark\" or \"I'm going to bed, keep things moving\"."
allowed-tools: Bash(/usr/bin/python ${CLAUDE_SKILL_DIR}/../../desktop/relay.py dark *), Bash(/usr/bin/python ${CLAUDE_SKILL_DIR}/../../desktop/relay.py decisions*)
---

# Going dark

The relay script is `${CLAUDE_SKILL_DIR}/../../desktop/relay.py`. Run it with `/usr/bin/python`.

| ⟦Owner⟧ says | Run |
|---|---|
| "go dark" | `relay.py dark on` |
| "go dark for an hour" | `relay.py dark on --for 1h` |
| "go quiet until three" | `relay.py dark on --until 15:00` |
| "stay dark" | nothing |
| "stay dark for another hour", "until four" | `relay.py dark on --for 1h` or `--until 16:00`. It replaces the end time. |
| "wake up", "good morning, I'm up", "come back online", "you can come back" | `relay.py dark off`. It also cancels the end time. |
| "hold updates for half an hour", "hold updates until three" | `relay.py dark hold --for 30m` or `--until 15:00` |
| "release updates", "what came in", "okay, go ahead" | `relay.py dark off` |
| "are you dark", "are you holding updates" | `relay.py dark status` |
| "I'm going to bed, keep things moving", "hands-off until seven" | `relay.py dark handsoff --until 07:00 --goal "<⟦his⟧ goal, word for word>"` |
| "what did you decide last night" | `relay.py decisions` |

Durations are written as for timers: 30m, 1h, 1h30m, up to 24h. A clock time is 12-hour with am or pm, such as 3 pm or 3:30 pm, or 24-hour, such as 15:30.

## Saying it

- Going dark: say one short line first, such as "Going dark for thirty minutes." or "Going dark until you need me." Then run the command and end the turn. Write nothing more: never confirm, and never describe the tools.
- If ⟦owner⟧ also asks for something else, do that first, and put its answer in that line, such as "Your meeting is at three. Going dark for an hour."
- If ⟦owner⟧ repeats ⟦himself⟧ before you finish, say no second line.
- Staying dark longer: the same, with the new end in the line.
- Coming back: run `relay.py dark off` first, and say nothing before it. Its output holds the brief of what came in. Give that brief at once, in the same answer.

## While dark

- The swarm is gone. It shows only while you answer ⟦owner⟧, then goes away again.
- You see no screenshot. A request says so, so never guess at the screen.
- Thread messages, watcher news, status notes, and media from threads all wait until dark ends.
- ⟦Owner⟧'s plain timers still speak, and ⟦his⟧ task timers still run as turns.
- A question from ⟦owner⟧, or a task timer, gets an answer to that alone. Its request carries a line that says you are dark. Mention nothing that waits.
- When ⟦owner⟧ clearly speaks to you to wake you, run `relay.py dark off` at once. Never ask whether to wake up first.
- Before ⟦verb:he goes|they go⟧ dark, ⟦owner⟧ can ask you to cancel ⟦his⟧ timers: `relay.py timer cancel all`.

## Holding updates

- Holding updates is dark without hiding: the swarm stays, screenshots still work, and the game watcher still runs.
- Every message that dark holds waits the same way. Timers behave as while dark.
- Say one short line first, such as "Holding updates for thirty minutes." Then run the command and end the turn.
- Dark while holding, or hold while dark, switches to the new one. Held messages stay held.
- The release comes with the brief in its output, as when you come back. Give it at once.

## Hands-off mode

- Hands-off mode is dark, but you keep ⟦owner⟧'s threads moving while ⟦verb:he sleeps|they sleep⟧. Your delegate skill's hands-off rules say what you may decide.
- Say one short line first, such as "Hands-off until seven. I'll keep things moving." Then run the command and end the turn.
- Pass ⟦his⟧ goal after `--goal` in ⟦his⟧ own words, never a summary. Without an end time, it lasts until the next 08:00.
- If its output says a permission card may wait for nobody, say that fact in the same line. Never ask ⟦him⟧ to change it.
- Thread news and a wake every 30 minutes reach you as silent turns. Nobody hears them. Your answer is the night's record.
- A request from ⟦his⟧ phone gets its answer, and the mode goes on. A key or a word at the desk ends it, and so does its end time.
- When it ends, a turn gives you the morning report. Give it first. Held news follows once ⟦verb:he has|they have⟧ heard it.

## Coming back

The output of `relay.py dark off` is the brief. Give one summary: first what needs ⟦owner⟧, then the updates. Leave out what is already settled. The brief also holds the report of a restart that dark held, in its time order. When a later message changes what an earlier one said, such as a fix after a flag, give only the current state. When nothing came in, say only a short "I'm back", or for a hold, that nothing came in. A thread's picture or video still follows on its own.

When dark or a hold ends by its end time, a turn says so and lists what came in. Give the same summary then.
