---------------------------- MODULE WarmResume ----------------------------
(* Warm session resume across Rook's stops and starts (desktop/session_record.py, Companion.warm_or_cold and
   Companion.leave_session_record in desktop/rook.py). It checks two promises:
     NoUnauthoredResume  a start resumes a session only from a record that a granted stop wrote for that session,
                         with every turn settled, and it uses each record at most once.
     AlwaysWorking       every start ends with a working agent: a failed resume falls back to a cold start on the
                         same agent, once, and never leaves Rook without one.
   The kinds of stop: a granted restart with every turn settled, which keeps the session; a granted restart with a
   turn still open, which keeps none; the daily restart, which keeps none; and a crash, which writes no record. A
   reboot may remove the kept sessions from RAM while Rook is stopped. A start may find the agent, model, effort or a
   fixed input changed, and the resume itself may fail. Stops repeat, so a second stop after a resume is covered.
   Run: npx everystate docs/formal/WarmResume.tla (reads WarmResume.cfg).
   TakeOnce FALSE leaves the record in place at the start instead of deleting it before the resume, so a crash after
   a resume resumes from the same record again, and breaks NoUnauthoredResume. FallBack FALSE leaves Rook with no
   agent after a failed resume, and breaks AlwaysWorking. Left out: the handoff text, which the journal check covers,
   and the runtime folder on disk, which only makes every start cold. *)
EXTENDS Naturals

CONSTANTS TakeOnce, FallBack, MaxStops

NoRecord == [stop |-> 0, resume |-> 0, daily |-> FALSE]
Stops == 1..MaxStops
Sessions == 0..(2 * MaxStops + 1)

VARIABLES
    phase,      \* Rook: "up" with a working agent, "stopped", "resuming" a kept session, or "down" with no agent.
    sid,        \* The agent's session id. A new spawn makes a new one; a resume keeps the old one.
    spawns,     \* How many sessions were made, so each new one has its own id.
    ram,        \* The session ids kept in the runtime folder in RAM.
    file,       \* rook-session.json: the stop that wrote it, the session it kept (0 for none), and the daily flag.
    stops,      \* How many stops happened.
    authored,   \* For each stop, the session that a granted settled stop kept for a resume, else 0.
    uses,       \* For each stop, how many starts resumed from its record.
    resumeFrom  \* The stop whose record the running session resumed from, 0 for a cold start.

vars == <<phase, sid, spawns, ram, file, stops, authored, uses, resumeFrom>>

TypeOK ==
    /\ phase \in {"up", "stopped", "resuming", "down"} /\ sid \in Sessions /\ spawns \in Sessions
    /\ ram \subseteq Sessions /\ file.stop \in 0..MaxStops /\ file.resume \in Sessions /\ file.daily \in BOOLEAN
    /\ stops \in 0..MaxStops /\ authored \in [Stops -> Sessions] /\ uses \in [Stops -> 0..2]
    /\ resumeFrom \in 0..MaxStops

Init ==
    /\ phase = "up" /\ sid = 1 /\ spawns = 1 /\ ram = {1} /\ file = NoRecord /\ stops = 0
    /\ authored = [s \in Stops |-> 0] /\ uses = [s \in Stops |-> 0] /\ resumeFrom = 0

\* A granted restart. With every turn settled it keeps the session and names it in the record. With a turn still
\* open it writes a record that keeps none and wipes the kept sessions.
StopKept == /\ phase = "up" /\ stops < MaxStops /\ stops' = stops + 1 /\ phase' = "stopped"
            /\ file' = [stop |-> stops + 1, resume |-> sid, daily |-> FALSE]
            /\ authored' = [authored EXCEPT ![stops + 1] = sid]
            /\ UNCHANGED <<sid, spawns, ram, uses, resumeFrom>>
StopUnsettled == /\ phase = "up" /\ stops < MaxStops /\ stops' = stops + 1 /\ phase' = "stopped"
                 /\ file' = [stop |-> stops + 1, resume |-> 0, daily |-> FALSE] /\ ram' = {}
                 /\ UNCHANGED <<sid, spawns, authored, uses, resumeFrom>>
\* The daily restart writes a record only for its handoff, and keeps no session.
StopDaily == /\ phase = "up" /\ stops < MaxStops /\ stops' = stops + 1 /\ phase' = "stopped"
             /\ file' = [stop |-> stops + 1, resume |-> 0, daily |-> TRUE] /\ ram' = {}
             /\ UNCHANGED <<sid, spawns, authored, uses, resumeFrom>>
\* A crash, also while a resume runs, writes no record and leaves the folder in RAM as it is.
Crash == /\ phase \in {"up", "resuming"} /\ stops < MaxStops /\ stops' = stops + 1 /\ phase' = "stopped"
         /\ UNCHANGED <<sid, spawns, ram, file, authored, uses, resumeFrom>>
\* A reboot while Rook is stopped empties RAM.
Reboot == phase = "stopped" /\ ram # {} /\ ram' = {}
          /\ UNCHANGED <<phase, sid, spawns, file, stops, authored, uses, resumeFrom>>

\* A cold start: the kept sessions are wiped and a new session begins.
Cold == /\ phase' = "up" /\ ram' = {spawns + 1} /\ sid' = spawns + 1 /\ spawns' = spawns + 1 /\ resumeFrom' = 0

\* A start reads the record and deletes it before any resume. It resumes only when the record kept a session, it is
\* not the daily one, nothing changed (same agent, model, effort and fixed inputs) and the session is still in RAM.
\* "same" FALSE stands for a changed agent, model, effort or fixed input.
Start == /\ phase = "stopped"
         /\ file' = (IF TakeOnce THEN NoRecord ELSE file)
         /\ \E same \in BOOLEAN:
              IF file.stop # 0 /\ ~file.daily /\ file.resume # 0 /\ same /\ file.resume \in ram
              THEN /\ phase' = "resuming" /\ sid' = file.resume /\ resumeFrom' = file.stop
                   /\ uses' = [uses EXCEPT ![file.stop] = (IF @ < 2 THEN @ + 1 ELSE 2)]
                   /\ UNCHANGED <<spawns, ram>>
              ELSE Cold /\ UNCHANGED uses
         /\ UNCHANGED <<stops, authored>>

ResumeOk == phase = "resuming" /\ phase' = "up"
            /\ UNCHANGED <<sid, spawns, ram, file, stops, authored, uses, resumeFrom>>
\* A failed or timed-out resume: wipe and start cold on the same agent. It never tries the resume again.
ResumeFails == /\ phase = "resuming"
               /\ IF FallBack THEN Cold ELSE phase' = "down" /\ UNCHANGED <<sid, spawns, ram, resumeFrom>>
               /\ UNCHANGED <<file, stops, authored, uses>>

Next == StopKept \/ StopUnsettled \/ StopDaily \/ Crash \/ Reboot \/ Start \/ ResumeOk \/ ResumeFails

Spec == Init /\ [][Next]_vars

NoUnauthoredResume ==
    /\ \A s \in Stops: uses[s] <= 1 /\ (uses[s] > 0 => authored[s] # 0)
    /\ (phase \in {"up", "resuming"} /\ resumeFrom # 0) => sid = authored[resumeFrom]

AlwaysWorking == phase # "down"
=============================================================================
