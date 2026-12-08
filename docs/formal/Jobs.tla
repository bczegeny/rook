------------------------------- MODULE Jobs -------------------------------
(* One watch job across its fires, failures, the brake, a pause, a resume and Rook's stops and crashes
   (desktop/jobs.py: fire, record_fire and Supervisor; relay.py job). It checks two promises:
     FireToldOnce     every fire that got its receipt, exit 0 from relay.py job fire, is told to Rook at most once,
                      and is never lost: it waits in the inbox until Rook is told.
     PausedNeverRuns  a paused or done job never starts and never commits a fire.
   And one more about the brake:
     BrakeHolds       a job never runs with more than Brake fires in the window.
   A script sees events in order and fires each until it gets a receipt. The receipt is the commit of the fire and
   its inbox row in one transaction. The reply to the script may be lost after the commit, so the script fires the
   same id again. Rook delivers an inbox row and marks it in one transaction. A crash of Rook leaves the job's process
   running as an orphan, and the next start ends the orphan's group before it starts a new run.
   Run: npx everystate docs/formal/Jobs.tla (reads Jobs.cfg). The code's brake is six fires; Jobs.cfg checks a brake of
   three over five events, which covers the brake, a resume and fires after it in under a second.
   Dedupe FALSE commits a repeated id again, and breaks FireToldOnce. StateCheck FALSE lets a paused job's process
   commit a fire before Rook ends it, and StartCheck FALSE lets Rook start a paused job: each breaks PausedNeverRuns.
   Left out: the text of a fire, which no code reads, and the failure report's lines. *)
EXTENDS Naturals

CONSTANTS MaxEvents, Brake, Failures, Dedupe, StateCheck, StartCheck

Events == 1..MaxEvents

VARIABLES
    state,      \* job.json: "running", "paused" or "done".
    reason,     \* Why it paused: "none", "owner", "brake" or "failed".
    failures,   \* Failed runs in a row.
    window,     \* Fires in the rolling hour.
    rook,       \* "up" or "down".
    proc,       \* The job's process: "none", "up" (Rook's current run) or "orphan" (left by a crash).
    next,       \* The next event the script sees.
    pending,    \* The event the script is firing, 0 for none.
    receipts,   \* The fire ids in job_fires.
    inbox,      \* Committed fires Rook was not told yet: durable rows.
    told,       \* How many times Rook was told each fire.
    ranPaused   \* History: a paused or done job started or committed a fire.

vars == <<state, reason, failures, window, rook, proc, next, pending, receipts, inbox, told, ranPaused>>

TypeOK ==
    /\ state \in {"running", "paused", "done"} /\ reason \in {"none", "owner", "brake", "failed"}
    /\ failures \in 0..Failures /\ window \in 0..(MaxEvents + 1) /\ rook \in {"up", "down"}
    /\ proc \in {"none", "up", "orphan"} /\ next \in 1..(MaxEvents + 1) /\ pending \in 0..MaxEvents
    /\ receipts \subseteq Events /\ inbox \subseteq Events /\ told \in [Events -> 0..2] /\ ranPaused \in BOOLEAN

Init ==
    /\ state = "running" /\ reason = "none" /\ failures = 0 /\ window = 0 /\ rook = "up" /\ proc = "none"
    /\ next = 1 /\ pending = 0 /\ receipts = {} /\ inbox = {} /\ told = [e \in Events |-> 0] /\ ranPaused = FALSE

Live == proc \in {"up", "orphan"}

\* The supervisor starts a run: at Rook's start, or after a resume, a repair or a failure's backoff.
Start == /\ rook = "up" /\ proc = "none" /\ (StartCheck => state = "running")
         /\ proc' = "up" /\ ranPaused' = (ranPaused \/ state # "running")
         /\ UNCHANGED <<state, reason, failures, window, rook, next, pending, receipts, inbox, told>>

\* The script sees its next event and starts to fire it.
See == /\ Live /\ pending = 0 /\ next <= MaxEvents /\ pending' = next /\ next' = next + 1
       /\ UNCHANGED <<state, reason, failures, window, rook, proc, receipts, inbox, told, ranPaused>>

\* relay.py job fire, under the jobs lock, in one transaction. A repeated id is dropped. A job that must not run
\* refuses it, and the script ends (exit 3). Otherwise the fire and its row commit, and the brake may pause the job.
Commit == /\ Live /\ pending # 0
          /\ IF Dedupe /\ pending \in receipts
             THEN UNCHANGED vars
             ELSE IF StateCheck /\ state # "running"
             THEN /\ proc' = "none" /\ pending' = 0
                  /\ UNCHANGED <<state, reason, failures, window, rook, next, receipts, inbox, told, ranPaused>>
             ELSE /\ receipts' = receipts \cup {pending} /\ inbox' = inbox \cup {pending}
                  /\ window' = window + 1 /\ failures' = 0
                  /\ IF window + 1 > Brake
                     THEN state' = "paused" /\ reason' = "brake"
                     ELSE UNCHANGED <<state, reason>>
                  /\ ranPaused' = (ranPaused \/ state # "running")
                  /\ UNCHANGED <<rook, proc, next, pending, told>>

\* The script gets exit 0 for a committed fire. Before this, a lost reply makes it fire the same id again.
Ack == /\ Live /\ pending \in receipts /\ pending' = 0
       /\ UNCHANGED <<state, reason, failures, window, rook, proc, next, receipts, inbox, told, ranPaused>>

\* Rook tells a fire and marks its row delivered in one transaction.
Deliver == /\ rook = "up" /\ \E e \in inbox: inbox' = inbox \ {e} /\ told' = [told EXCEPT ![e] = IF @ < 2 THEN @ + 1 ELSE 2]
           /\ UNCHANGED <<state, reason, failures, window, rook, proc, next, pending, receipts, ranPaused>>

\* The script exits 0: the job is done. An exit while the job is not running changes nothing in its record.
Finish == /\ proc = "up" /\ pending = 0 /\ proc' = "none"
          /\ state' = (IF state = "running" THEN "done" ELSE state)
          /\ UNCHANGED <<reason, failures, window, rook, next, pending, receipts, inbox, told, ranPaused>>

\* The script fails. Its unreceipted event is gone. Failures in a row pause the job.
Fail == /\ proc = "up" /\ proc' = "none" /\ pending' = 0
        /\ IF state = "running"
           THEN /\ failures' = (IF failures + 1 >= Failures THEN Failures ELSE failures + 1)
                /\ IF failures + 1 >= Failures THEN state' = "paused" /\ reason' = "failed"
                   ELSE UNCHANGED <<state, reason>>
           ELSE UNCHANGED <<state, reason, failures>>
        /\ UNCHANGED <<window, rook, next, receipts, inbox, told, ranPaused>>

\* relay.py job pause writes the record. Rook ends the group at its next sync (StopRun).
Pause == /\ state = "running" /\ state' = "paused" /\ reason' = "owner"
         /\ UNCHANGED <<failures, window, rook, proc, next, pending, receipts, inbox, told, ranPaused>>

\* Rook's sync ends the group of a job whose record no longer runs.
StopRun == /\ rook = "up" /\ proc = "up" /\ state # "running" /\ proc' = "none" /\ pending' = 0
           /\ UNCHANGED <<state, reason, failures, window, rook, next, receipts, inbox, told, ranPaused>>

\* Only relay.py job resume runs a paused job again. The brake's window and the failures start again.
Resume == /\ state = "paused" /\ state' = "running" /\ reason' = "none" /\ failures' = 0 /\ window' = 0
          /\ UNCHANGED <<rook, proc, next, pending, receipts, inbox, told, ranPaused>>

\* Time passes, and older fires leave the rolling hour.
Hour == /\ window > 0 /\ \E w \in 0..(window - 1): window' = w
        /\ UNCHANGED <<state, reason, failures, rook, proc, next, pending, receipts, inbox, told, ranPaused>>

\* A clean stop ends the group. A crash leaves it running as an orphan.
RookStop == /\ rook = "up" /\ rook' = "down"
            /\ proc' = (IF proc = "up" THEN "none" ELSE proc) /\ pending' = (IF proc = "up" THEN 0 ELSE pending)
            /\ UNCHANGED <<state, reason, failures, window, next, receipts, inbox, told, ranPaused>>
RookCrash == /\ rook = "up" /\ rook' = "down" /\ proc' = (IF proc = "up" THEN "orphan" ELSE proc)
             /\ UNCHANGED <<state, reason, failures, window, next, pending, receipts, inbox, told, ranPaused>>
\* A start ends an orphan's group first (jobs.reap). The inbox rows wait in the record.
RookStart == /\ rook = "down" /\ rook' = "up"
             /\ proc' = (IF proc = "orphan" THEN "none" ELSE proc)
             /\ pending' = (IF proc = "orphan" THEN 0 ELSE pending)
             /\ UNCHANGED <<state, reason, failures, window, next, receipts, inbox, told, ranPaused>>

Next == Start \/ See \/ Commit \/ Ack \/ Deliver \/ Finish \/ Fail \/ Pause \/ StopRun \/ Resume \/ Hour
        \/ RookStop \/ RookCrash \/ RookStart

Spec == Init /\ [][Next]_vars

FireToldOnce == \A e \in Events: told[e] <= 1 /\ (e \in receipts => e \in inbox \/ told[e] = 1)

PausedNeverRuns == ~ranPaused

BrakeHolds == state = "running" => window <= Brake
============================================================================
