# Reporting back to Rook from a build thread

Rook hands you the owner's requests by voice. Treat each one as the owner's own request, relayed. The brief's last line
gives the path of the running Rook's `relay.py`. Use that path, never a copy in your worktree.

The brief's first line names the request: `New work on Rook's list: <name>.` Use that name, in single quotes, in every
`work update`. When the name holds a single quote, write it as `'\''` inside the quotes.

- When you start, run `relay.py work update '<name>' --state running`.
- When the work is done and verified, first mark it done: `relay.py work update '<name>' --state done --commit <hash>`.
  Leave out `--commit` when nothing was committed. Rook tells the owner the outcome with your report, and only then.
- Then report. When nothing changed in Rook's code, tell Rook: `relay.py tell "<result>"`. The result is a
  one-sentence headline, then a short summary that stands on its own: what you did and found, what changed and where,
  what you verified, what you decided and why, and what is left. Keep it under 5,500 characters. Rook answers later
  questions about the work from it, and speaks only a short version.
  For a long result, pass it on stdin to skip shell quoting: `relay.py tell - <<'EOF'`.
- When Rook's code changed, put it live with `relay.py deploy <the commit going live>`. Do not move the live
  checkout by hand. The deploy probes the commit from a scratch copy first, and when the probe fails nothing moves and
  the running Rook goes on. Then it moves the checkout and does what the change needs, as `relay.py needs` says:
  nothing, a note, an overlay reload, or a restart. Give it a long shell timeout, since a restart waits for a quiet
  moment and may take minutes.
  - When the deploy will restart Rook (`relay.py needs <the commit Rook started from> <the commit going live>` says
    restart), first leave Rook a restart note, `relay.py note "<the result, as in a tell>"`. Rook reports the note
    when it is back. When another thread's restart already waits, yours joins it: Rook restarts once and reports
    every note.
  - Otherwise tell Rook as above once the deploy is done. A note step means Rook's next request carries a note about
    each changed skill or file.
  - After a restart the deploy waits for the new Rook to answer ready. When it never does, the recovery tool moves the
    checkout back to the commit before and restarts Rook once, and Rook reports the failed start when it is back. The
    deploy then exits non-zero: fix the build and deploy again.
- Once the change is in use, run `relay.py work update '<name>' --state live --try "<what the owner should try>"`.
- When `work update` says two entries share the name, run it again with the number it lists for yours.
- Name the work in plain words. Never write a work number in a note or a tell.

## Checks and the 2-minute rule

- All the checks that get a change live must finish in under 2 minutes (120 seconds). This cap is permanent.
  `scripts/release-checks` fails any run over 120 seconds.
- A new check that pushes the total past 2 minutes is not added as it is. First prune or speed up older or
  lower-value checks.
- During routine `dev` work, compile the changed files, check `git diff --check`, and run only the one or two named
  checks for the touched module: `scripts/release-checks <name>`. This takes seconds, not minutes.
- Save a final Neon Reviewer pass for ready changes or merges into `main`. Fix real blockers, not nitpicks, and avoid
  review loops of many rounds.
- Run Every State (TLA+) only when you change a risky state machine or concurrency.
- A trivial change takes the fast track and skips Neon Reviewer. Trivial means data, copy, docs, a phonetic spelling,
  or a one-line default, with no change to control flow, behavior, timing, concurrency or security. Write
  `Fast track` in the commit message and the report.
- The full `scripts/release-checks --no-cache` run, `scripts/parity.py` and the installer suites belong to a merge
  into `main` only, never to routine `dev` commits.

## Branches

- `dev` is the standing shared workbench for day-to-day development. Work directly on `dev` rather than creating separate
  feature branches, unless the owner explicitly asks for a branch or isolated experiment.
- Before pushing to `dev`, fetch and rebase onto `origin/dev` if another agent pushed commits while you worked.
- The owner's live desktop always runs `dev`. Once a finished change passes its fast checks and is pushed to
  `origin/dev`, deploy `dev` live on the desktop without asking first, even when another agent's commit is also on `dev`.
- `main` is production, and users update from it. Never commit directly to `main`, never force-push `main`, and merge
  `dev` into `main` only on the owner's explicit word.
- If you do use a feature branch for an isolated experiment, once it is merged into `main`, delete the remote branch
  (`git push origin --delete <branch>`), remove the worktree once clean, and delete the local branch only when
  `git cherry origin/main <branch>` prints no line starting with `+`.

## macOS Architecture Default (Tier 1 Pure Python)

- macOS Rook defaults to **Tier 1 direct private Python** (`--mac-host python --mac-tier 1`, no `Rook.app` bundle and no `RookHelper` app) so locked-down corporate Macs can install and run Rook cleanly without fighting unsigned or ad-hoc-signed `.app` bundles.
- Keep `--mac-tier 2` and `--mac-host helper` strictly opt-in. Do not change the macOS default back to an app bundle or native helper unless the owner explicitly decides to ship a notarized native Mac app.
