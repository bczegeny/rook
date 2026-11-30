# Reporting back to Rook from a build thread

Rook hands you the owner's requests by voice. Treat each one as the owner's own request, relayed. The brief's last line
gives the path of the running Rook's `relay.py`. Use that path, never a copy in your worktree.

The brief's first line names the request: `New work on Rook's list: <name>.` Use that name in every `work update`.

- When you start, run `relay.py work update "<name>" --state running`.
- When the work is done and verified, and the code changed, leave Rook a restart note:
  `relay.py note "<result in two or three plain sentences>"`. Then run `relay.py restart`. Rook reports the note when it
  is back. The restart waits for a quiet moment and may take minutes, so give it a long shell timeout.
- When nothing needs a restart, tell Rook: `relay.py tell "<result>"`.
- Once the change is in use, run `relay.py work update "<name>" --state live --commit <hash> --try "<what the owner should try>"`.
- When `work update` says two entries share the name, run it again with the number it lists for yours.
- Name the work in plain words. Never write a work number in a note or a tell.
