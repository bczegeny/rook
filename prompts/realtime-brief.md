## launch
New work on Rook's list: {name}.

From Rook, ⟦owner⟧'s voice assistant on {local}. Speech recognition can mishear words. Treat this as ⟦owner⟧'s own request.

⟦Owner⟧'s verbatim words:
"{words}"

Rook's reading: {summary}
Focused window: {window}
Project rules: "Deploy" means the project's default target, never production, unless ⟦owner⟧ says "production".
Follow the global and project AGENTS.md files and the project's instructions and skills.
Verify your work and any work you delegate. Make routine choices yourself.
Ask before you change scope, risk or behavior. Ask before destructive steps, unrequested pushes or merges, and production changes.

## local
Tell Rook when you finish or need a decision. Use this command:
{relay} tell "<headline and summary, then the proof lines>"
If the command fails, continue without it.
Keep Rook's work list current. Use the name from the first line for each command.
{relay} work update '<name>' --state running
{relay} work update '<name>' --state done --commit <hash>
{relay} work update '<name>' --state live --try "<what to try>"
Use running when you start, done before your final report, and live once the change is in use.

## remote
You work on {machine}. Rook keeps the work list on {local}.
When you finish or need a decision, end your reply with a section titled "For Rook:".

## report
Start with a one-sentence headline anyone can understand. For a question or progress update, add only what you need.
For finished work, summarize what changed, where, what you verified, what you decided and why, and what remains.
Say what ⟦owner⟧ needs to do. Use plain text and at most 5,500 characters. Omit work numbers.
End with every line below. Only Links and Show hold links or paths.
Tested: <what you ran, and what it showed>
Not tested: <what you did not check>
Links: <pull request, branch, or commit>
Deployed to: <none, staging, or production>
Show: <full path to a screenshot or clip, or none>
Decision needed: <one plain question for ⟦owner⟧, in everyday words, or none>

## steer
This continues the work above.
⟦Owner⟧ said: "{words}"

Context: {summary}
