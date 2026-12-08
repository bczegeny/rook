---------------------------- MODULE Deploy ----------------------------
(* One attempt of relay.py deploy (desktop/deploy.py), with the recovery tool (install/rook-recover.py) that three
   callers may run: the deploy after its wait for ready runs out, rook-failed.service once systemd stops restarting a
   build that keeps failing, and the Mac's start limit, which acts as the same hook. It checks three promises:
     AtMostOneRollback  the recovery rolls an attempt back at most once, though the deploy and the hook may both run.
     OneHolder          the deploy, a second deploy and the hook each act only while they alone hold the lock.
     EndsSafe           once no deploy or recovery step is in flight and no start runs, Rook runs ready on the build
                        that was ready before, or on a candidate that can become ready. It never stays down on a
                        candidate that cannot.
   The deploy can crash after any step, and the kernel then drops its lock. Any other restart, such as the daily one,
   may start Rook from the checkout at any time. A restart that the deploy saw fail moves only the checkout back, and
   the failure hook then starts Rook once more if a raced restart left it down on the candidate; the model found that
   case. Run: npx everystate docs/formal/Deploy.tla (reads Deploy.cfg).
   FixOnce FALSE drops the recovery's check that the attempt is unfinished, and breaks AtMostOneRollback. FixUnfinished
   FALSE rolls back only a started or failed attempt, not one the deploy left probed or moved when it crashed, and
   breaks EndsSafe. Left out: a second attempt, which a second deploy starts only after this one is finished or Rook
   is ready; a crash of the recovery tool itself; the installer's changes, which no rollback undoes. *)
EXTENDS Naturals

CONSTANTS FixOnce, FixUnfinished

VARIABLES
    pc,         \* relay.py deploy: "idle", a step that holds the lock (Held), "done", or "crashed".
    pc2,        \* A second relay.py deploy, asked meanwhile: "idle", "waiting" for the lock, "in", "done".
    hook,       \* rook-failed.service: "idle", "waiting" for the lock, "running", "done".
    lock,       \* Who holds the deploy lock: "none", "deploy", "deploy2", "hook".
    checkout,   \* The commit the live checkout holds: "prev" or "cand".
    build,      \* The commit the running Rook started from.
    up,         \* The running Rook: "ready", "starting", or "failed" once systemd gives up.
    candGood,   \* Whether the candidate can become ready. Chosen at the start.
    probeOk,    \* Whether the candidate passes rook.py --probe. Chosen at the start.
    state,      \* deploy.json's state, "none" before the record exists.
    rolledBack, \* deploy.json's rolled_back.
    rollbacks   \* How many rollbacks ran for this attempt.

vars == <<pc, pc2, hook, lock, checkout, build, up, candGood, probeOk, state, rolledBack, rollbacks>>

Held == {"locked", "probed", "movedOnly", "moved", "waiting", "recovering", "reverting"}
Builds == {"prev", "cand"}

TypeOK ==
    /\ pc \in Held \cup {"idle", "done", "crashed"} /\ pc2 \in {"idle", "waiting", "in", "done"}
    /\ hook \in {"idle", "waiting", "running", "done"} /\ lock \in {"none", "deploy", "deploy2", "hook"}
    /\ checkout \in Builds /\ build \in Builds /\ up \in {"ready", "starting", "failed"}
    /\ candGood \in BOOLEAN /\ probeOk \in BOOLEAN
    /\ state \in {"none", "probed", "moved", "started", "ready", "failed", "rolled_back"}
    /\ rolledBack \in BOOLEAN /\ rollbacks \in 0..2

Init ==
    /\ pc = "idle" /\ pc2 = "idle" /\ hook = "idle" /\ lock = "none"
    /\ checkout = "prev" /\ build = "prev" /\ up = "ready"
    /\ candGood \in BOOLEAN /\ probeOk \in BOOLEAN
    /\ state = "none" /\ rolledBack = FALSE /\ rollbacks = 0

\* rook-recover.py's UNFINISHED states, and whether it rolls the attempt back. Without FixOnce it ignores rolled_back.
Rollable == IF FixUnfinished THEN {"probed", "moved", "started", "failed"} ELSE {"started", "failed"}
MayRollBack == IF FixOnce THEN state \in Rollable /\ ~rolledBack ELSE state \in Rollable \cup {"rolled_back"}

\* rook-recover.py, run under the lock: move the checkout back, mark the record, and restart Rook once. With
\* --no-service it restarts nothing, for a deploy whose restart never happened: the old Rook still runs.
Revert == /\ checkout' = "prev" /\ state' = "rolled_back" /\ rolledBack' = TRUE
          /\ rollbacks' = (IF rollbacks < 2 THEN rollbacks + 1 ELSE 2)
Recover == IF MayRollBack THEN Revert /\ build' = "prev" /\ up' = "starting"
           ELSE UNCHANGED <<checkout, build, up, state, rolledBack, rollbacks>>
RecoverNoService == IF MayRollBack THEN Revert /\ UNCHANGED <<build, up>>
                    ELSE UNCHANGED <<checkout, build, up, state, rolledBack, rollbacks>>

\* The deploy, one step per action, as deploy.run takes them.
DLock == pc = "idle" /\ lock = "none" /\ lock' = "deploy" /\ pc' = "locked"
         /\ UNCHANGED <<pc2, hook, checkout, build, up, candGood, probeOk, state, rolledBack, rollbacks>>
DProbe == /\ pc = "locked"
          /\ IF probeOk
             THEN pc' = "probed" /\ state' = "probed" /\ UNCHANGED lock  \* The record, once the probe passed.
             ELSE pc' = "done" /\ lock' = "none" /\ UNCHANGED state     \* Nothing moves.
          /\ UNCHANGED <<pc2, hook, checkout, build, up, candGood, probeOk, rolledBack, rollbacks>>
DMove == pc = "probed" /\ checkout' = "cand" /\ pc' = "movedOnly"
         /\ UNCHANGED <<pc2, hook, lock, build, up, candGood, probeOk, state, rolledBack, rollbacks>>
DMoved == pc = "movedOnly" /\ state' = "moved" /\ pc' = "moved"
          /\ UNCHANGED <<pc2, hook, lock, checkout, build, up, candGood, probeOk, rolledBack, rollbacks>>
DRestart == pc = "moved" /\ build' = checkout /\ up' = "starting" /\ state' = "started"
            /\ pc' = "waiting"
            /\ UNCHANGED <<pc2, hook, lock, checkout, candGood, probeOk, rolledBack, rollbacks>>
DRestartFails == pc = "moved" /\ state' = "failed" /\ pc' = "reverting"  \* relay.py restart gave up.
                 /\ UNCHANGED <<pc2, hook, lock, checkout, build, up, candGood, probeOk, rolledBack, rollbacks>>
DReady == pc = "waiting" /\ up = "ready" /\ build = "cand" /\ state' = "ready" /\ lock' = "none" /\ pc' = "done"
          /\ UNCHANGED <<pc2, hook, checkout, build, up, candGood, probeOk, rolledBack, rollbacks>>
DTimeout == pc = "waiting" /\ ~(up = "ready" /\ build = "cand") /\ state' = "failed" /\ pc' = "recovering"
            /\ UNCHANGED <<pc2, hook, lock, checkout, build, up, candGood, probeOk, rolledBack, rollbacks>>
DRecover == pc = "recovering" /\ Recover /\ lock' = "none" /\ pc' = "done"  \* The tool gets the deploy's lock.
            /\ UNCHANGED <<pc2, hook, candGood, probeOk>>
DRevert == pc = "reverting" /\ RecoverNoService /\ lock' = "none" /\ pc' = "done"
           /\ UNCHANGED <<pc2, hook, candGood, probeOk>>
DCrash == pc \in Held /\ pc' = "crashed" /\ lock' = "none"
          /\ UNCHANGED <<pc2, hook, checkout, build, up, candGood, probeOk, state, rolledBack, rollbacks>>

\* Rook's own starts. A failing candidate is restarted until systemd gives up and starts the failure hook.
RReady == up = "starting" /\ (build = "prev" \/ candGood) /\ up' = "ready"
          /\ UNCHANGED <<pc, pc2, hook, lock, checkout, build, candGood, probeOk, state, rolledBack, rollbacks>>
RFail == up = "starting" /\ build = "cand" /\ ~candGood /\ up' = "failed"
         /\ hook' = (IF hook \in {"idle", "done"} THEN "waiting" ELSE hook)
         /\ UNCHANGED <<pc, pc2, lock, checkout, build, candGood, probeOk, state, rolledBack, rollbacks>>
RRestart == up = "ready" /\ up' = "starting" /\ build' = checkout  \* Any other restart, such as the daily one.
            /\ UNCHANGED <<pc, pc2, hook, lock, checkout, candGood, probeOk, state, rolledBack, rollbacks>>

HLock == hook = "waiting" /\ lock = "none" /\ lock' = "hook" /\ hook' = "running"
         /\ UNCHANGED <<pc, pc2, checkout, build, up, candGood, probeOk, state, rolledBack, rollbacks>>
\* The hook after a rollback moments ago: Rook failed anyway, as on a candidate that a failed restart still started,
\* so it starts Rook once on the build that was put back.
HRun == /\ hook = "running" /\ lock' = "none" /\ hook' = "done"
        /\ IF ~MayRollBack /\ rolledBack /\ up = "failed"
           THEN build' = checkout /\ up' = "starting" /\ UNCHANGED <<checkout, state, rolledBack, rollbacks>>
           ELSE Recover
        /\ UNCHANGED <<pc, pc2, candGood, probeOk>>

\* A second deploy, asked meanwhile. Under the lock it starts nothing on top of an unfinished attempt while Rook is
\* not ready; what it does otherwise is a second attempt, which this model leaves out.
D2Ask == pc2 = "idle" /\ pc2' = "waiting"
         /\ UNCHANGED <<pc, hook, lock, checkout, build, up, candGood, probeOk, state, rolledBack, rollbacks>>
D2Lock == pc2 = "waiting" /\ lock = "none" /\ lock' = "deploy2" /\ pc2' = "in"
          /\ UNCHANGED <<pc, hook, checkout, build, up, candGood, probeOk, state, rolledBack, rollbacks>>
D2Done == pc2 = "in" /\ lock' = "none" /\ pc2' = "done"
          /\ UNCHANGED <<pc, hook, checkout, build, up, candGood, probeOk, state, rolledBack, rollbacks>>

Next == DLock \/ DProbe \/ DMove \/ DMoved \/ DRestart \/ DRestartFails \/ DReady \/ DTimeout \/ DRecover
        \/ DRevert \/ DCrash
        \/ RReady \/ RFail \/ RRestart \/ HLock \/ HRun \/ D2Ask \/ D2Lock \/ D2Done

Spec == Init /\ [][Next]_vars

AtMostOneRollback == rollbacks <= 1

OneHolder == /\ (pc \in Held => lock = "deploy") /\ (pc2 = "in" => lock = "deploy2")
             /\ (hook = "running" => lock = "hook")

Quiet == pc \notin Held /\ pc2 # "in" /\ hook \in {"idle", "done"} /\ up # "starting"

EndsSafe == Quiet => up = "ready" /\ (build = "prev" \/ candGood)
=============================================================================
