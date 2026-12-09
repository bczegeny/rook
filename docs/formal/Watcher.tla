----------------------------- MODULE Watcher -----------------------------
(* One T3 thread that Rook sent work to, and the thread watcher of desktop/watch.py that follows it. It checks:
     NeverDoneWhileHeld  the work entry is never marked done from a look that saw T3 hold work for the thread.
     FinishOnce          the finish of Rook's work is told at most once: a run the owner starts after it is not told.
     FinishTold          the finish of Rook's work is always told (liveness, under fair polls, deliveries and T3).
     NeedsOnce           one pending request is announced at most once, whatever run the thread is in.
     NoPhantomSend       relay.py watch on a watch whose work is still open changes no send count.
   Run: npx everystate docs/formal/Watcher.tla (reads Watcher.cfg). Each Fix constant FALSE gives the code before
   that fix: FixHeld (a turn end with held work was told as a finish), FixOpen (an open held watch went silent once
   its sends were told), FixNeeds (the needs mark held the run id), FixRewatch (relay.py watch always added a send).
   Each one breaks a promise. Last confirmed against the code at the commit that added it.
   Every run is modelled with a user message of its own, as T3's own wake runs carry one. Left out: runs without a
   user message (the "woke" path), a steered send, more than one Rook send, Herdr panes, a tell that covers a run,
   a settled thread, the mailbox, and a relay.py watch after the work is told (its documented re-arm). *)
EXTENDS Naturals, Sequences

CONSTANTS FixHeld, FixOpen, FixNeeds, FixRewatch, MaxRuns, MaxTasks

VARIABLES
    latest,     \* T3: the thread's latest run number. Run 1 is Rook's send.
    active,     \* T3: that run is active.
    tasks,      \* T3: background tasks that hold completion (subagents, an awaited pull request watch).
    wakeDue,    \* T3: a task ended and T3 will start a wake run for it.
    reqOpen,    \* T3: one pending request (one request id) is open.
    reqUsed,    \* The thread asked its one question already.
    watched,    \* The watch entry exists.
    sends,      \* entry["sends"]
    since,      \* entry["since"]: the first run still to report.
    held,       \* entry["held"]: a turn end with held work was told, and the work is still open.
    lastTasks,  \* entry["subagents"]: the last look saw held work.
    lastBusy,   \* entry["busy"]
    lastSt,     \* What the last look saw.
    announced,  \* entry["announced"]: marks told.
    queue,      \* News handed over and not yet delivered, in order: [mark, run, kind].
    work,       \* Rook's work entry: "sent", "running" or "done".
    badDone,    \* The work entry was marked done from a look that saw held work.
    finishTold, \* Finishes delivered for Rook's work.
    needsTold,  \* Announcements of the pending request delivered.
    phantom     \* Sends relay.py watch added while the work was open.

vars == <<latest, active, tasks, wakeDue, reqOpen, reqUsed, watched, sends, since, held, lastTasks, lastBusy, lastSt,
          announced, queue, work, badDone, finishTold, needsTold, phantom>>
thread == <<latest, active, tasks, wakeDue, reqOpen, reqUsed>>
Max(a, b) == IF a > b THEN a ELSE b
QMarks == {queue[i].mark : i \in DOMAIN queue}
StillOpen == sends > 0 \/ held                                    \* watch.still_open

TypeOK ==
    /\ latest \in 1..MaxRuns /\ active \in BOOLEAN /\ tasks \in 0..MaxTasks /\ wakeDue \in BOOLEAN
    /\ reqOpen \in BOOLEAN /\ reqUsed \in BOOLEAN /\ watched \in BOOLEAN /\ sends \in 0..2
    /\ since \in 1..MaxRuns + 1 /\ held \in BOOLEAN /\ lastTasks \in BOOLEAN /\ lastBusy \in BOOLEAN
    /\ work \in {"sent", "running", "done"} /\ badDone \in BOOLEAN /\ finishTold \in Nat /\ needsTold \in Nat

Init ==
    /\ latest = 1 /\ active = TRUE /\ tasks = 0 /\ wakeDue = FALSE /\ reqOpen = FALSE /\ reqUsed = FALSE
    /\ watched = TRUE /\ sends = 1 /\ since = 1 /\ held = FALSE /\ lastTasks = FALSE /\ lastBusy = TRUE
    /\ lastSt = "busy" /\ announced = {} /\ queue = <<>> /\ work = "sent" /\ badDone = FALSE
    /\ finishTold = 0 /\ needsTold = 0 /\ phantom = 0

\* ---- T3's side ----
Spawn == \* A run starts a subagent or a pull request watch that T3 awaits.
    /\ active /\ tasks < MaxTasks /\ tasks' = tasks + 1
    /\ UNCHANGED <<latest, active, wakeDue, reqOpen, reqUsed>>
RunEnd ==
    /\ active /\ active' = FALSE
    /\ UNCHANGED <<latest, tasks, wakeDue, reqOpen, reqUsed>>
TaskEnd == \* T3 queues a wake run for its end.
    /\ tasks > 0 /\ tasks' = tasks - 1 /\ wakeDue' = TRUE
    /\ UNCHANGED <<latest, active, reqOpen, reqUsed>>
Wake == \* The delegated-completion or pull request wake run, with its own user message.
    /\ wakeDue /\ ~active /\ latest < MaxRuns
    /\ latest' = latest + 1 /\ active' = TRUE /\ wakeDue' = FALSE
    /\ UNCHANGED <<tasks, reqOpen, reqUsed>>
OwnerRun ==
    /\ ~active /\ ~wakeDue /\ latest < MaxRuns /\ latest' = latest + 1 /\ active' = TRUE
    /\ UNCHANGED <<tasks, wakeDue, reqOpen, reqUsed>>
Ask ==
    /\ active /\ ~reqUsed /\ reqOpen' = TRUE /\ reqUsed' = TRUE
    /\ UNCHANGED <<latest, active, tasks, wakeDue>>
Answer ==
    /\ reqOpen /\ reqOpen' = FALSE
    /\ UNCHANGED <<latest, active, tasks, wakeDue, reqUsed>>
T3 == (Spawn \/ RunEnd \/ TaskEnd \/ Wake \/ OwnerRun \/ Ask \/ Answer)
      /\ UNCHANGED <<watched, sends, since, held, lastTasks, lastBusy, lastSt, announced, queue, work, badDone,
                     finishTold, needsTold, phantom>>

\* ---- The watcher: Watcher.poll_one, one look, as one step ----
Obs == IF reqOpen THEN "needs"                                            \* classify, with "between" for a run that
       ELSE IF active \/ (wakeDue /\ latest < MaxRuns) THEN "busy"         \* ended while T3 still holds work
       ELSE IF tasks > 0 THEN "between" ELSE "done"

Poll ==
    /\ watched
    /\ LET st == Obs
           s0 == IF FixHeld /\ held /\ st = "done" /\ latest = since - 1 THEN since - 1 ELSE since
           retarget == st \in {"between", "done"} /\ since <= 1 /\ latest > 1   \* Rook's run 1, still untold,
                       /\ (FixHeld => <<1, "held">> \notin QMarks)                \* and no held update queued for it
           r == IF retarget THEN 1 ELSE latest
           kind == IF st = "needs" THEN "needs" ELSE IF FixHeld /\ st = "between" THEN "held" ELSE "finished"
           mark == IF st = "needs" THEN (IF FixNeeds THEN <<0, "needs">> ELSE <<latest, "needs">>) ELSE <<r, kind>>
           idle == st \in {"between", "done"} /\ ~retarget /\ sends <= 0 /\ (~FixOpen \/ ~held)   \* the owner's run
           unheard == FixHeld /\ st # "needs" /\ \E i \in DOMAIN queue : queue[i].kind = "finished"
           tell == st # "busy" /\ ~idle /\ r >= s0 /\ mark \notin announced /\ mark \notin QMarks /\ ~unheard
       IN /\ since' = s0
          /\ lastTasks' = (tasks > 0) /\ lastBusy' = (st = "busy") /\ lastSt' = st
          /\ announced' = IF reqOpen THEN announced ELSE {m \in announced : m[2] # "needs"}
          /\ queue' = IF tell THEN Append(queue, [mark |-> mark, run |-> r, kind |-> kind]) ELSE queue
          /\ work' = IF st = "busy" /\ work = "sent" THEN "running"
                     ELSE IF tell /\ kind = "held" /\ work # "done" THEN "running"
                     ELSE IF tell /\ kind = "finished" THEN "done" ELSE work
          /\ badDone' = (badDone \/ (tell /\ kind = "finished" /\ work # "done" /\ tasks > 0))
    /\ UNCHANGED <<thread, watched, sends, held, finishTold, needsTold, phantom>>

\* Watcher.delivered and Watcher.finished: the owner heard the head of the queue.
Deliver ==
    /\ queue # <<>>
    /\ LET q == Head(queue) IN
       /\ queue' = Tail(queue)
       /\ needsTold' = needsTold + (IF q.kind = "needs" THEN 1 ELSE 0)
       /\ finishTold' = finishTold + (IF q.kind = "finished" THEN 1 ELSE 0)
       /\ IF watched THEN
            /\ announced' = announced \cup {q.mark}
            /\ IF q.kind = "needs" THEN UNCHANGED <<sends, since, held, watched>>
               ELSE /\ held' = (q.kind = "held")
                    /\ sends' = Max(0, sends - 1)
                    /\ since' = q.run + 1
                    /\ watched' = ~(sends' = 0 /\ ~held' /\ ~lastTasks /\ ~lastBusy)
          ELSE UNCHANGED <<announced, sends, since, held, watched>>
    /\ UNCHANGED <<thread, lastTasks, lastBusy, lastSt, work, badDone, phantom>>

\* The watch kept for KEEP_SECONDS after a finish with nothing out and nothing queued is let go.
KeepDrop ==
    /\ watched /\ lastSt = "done" /\ ~lastTasks /\ queue = <<>> /\ watched' = FALSE
    /\ UNCHANGED <<thread, sends, since, held, lastTasks, lastBusy, lastSt, announced, queue, work, badDone,
                   finishTold, needsTold, phantom>>

\* relay.py watch, as Rook re-arms a watch whose work is still open (the socket verb and ask_watch).
RelayWatch ==
    /\ watched /\ StillOpen /\ sends < 2
    /\ IF FixRewatch THEN UNCHANGED <<sends, phantom>> ELSE (sends' = sends + 1 /\ phantom' = phantom + 1)
    /\ UNCHANGED <<thread, watched, since, held, lastTasks, lastBusy, lastSt, announced, queue, work, badDone,
                   finishTold, needsTold>>

Next == T3 \/ Poll \/ Deliver \/ KeepDrop \/ RelayWatch
Spec == Init /\ [][Next]_vars /\ WF_vars(Poll) /\ WF_vars(Deliver) /\ WF_vars(RunEnd /\ UNCHANGED <<watched, sends,
        since, held, lastTasks, lastBusy, lastSt, announced, queue, work, badDone, finishTold, needsTold, phantom>>)
        /\ WF_vars(T3 /\ (TaskEnd \/ Wake \/ Answer))

NeverDoneWhileHeld == ~badDone
FinishOnce == finishTold <= 1
NeedsOnce == needsTold <= 1
NoPhantomSend == phantom = 0
FinishTold == <>(finishTold = 1)
=============================================================================
