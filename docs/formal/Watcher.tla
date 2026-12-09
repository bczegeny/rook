----------------------------- MODULE Watcher -----------------------------
(* One T3 thread that Rook sent work to, and the thread watcher of desktop/watch.py that follows it. It checks:
     NeverDoneWhileHeld  the work entry is never marked done from a look that saw T3 hold work for the thread.
     NoExtraFinish       no finish is told once every send of Rook's is covered: the owner's own run is not told.
     NoStaleFinish       a run whose turn end with held work was told is never told again as a finish while a later
                         run is the thread's latest.
     FinishTold          every send of Rook's is in the end covered by a told finish (liveness, under fair polls,
                         deliveries and T3).
     NeedsOnce           one pending request is announced in full at most once, whatever run the thread is in. A
                         look that cannot read its ids tells the plain "a question waits" at most once, and never
                         after the full one (the full one may follow the plain one, as designed).
     NoPhantomSend       relay.py watch on a watch whose work is still open changes no send count.
   Run: npx everystate docs/formal/Watcher.tla (reads Watcher.cfg). Each Fix constant FALSE gives the code before
   that fix: FixHeld (a turn end with held work was told as a finish), FixOpen (an open held watch went silent once
   its sends were told), FixNeeds (the needs mark held the run id), FixNeedsSeen (a look that could not read the ids
   looked only for this run's marks), FixRewatch (relay.py watch always added a send), FixFloor (a look that was no
   finish rewound since, and a told held turn end could be retold), FixWakes (a wake run with a user message used up
   a send), FixCovered (the finish of a held run that ended for good with no new run used up a later send). Each one
   breaks a promise. Last confirmed against the code at the commit that changed it.
   Every run is modelled with a user message of its own, as T3's own wake runs carry one. Left out: runs without a
   user message (the "woke" path), a send whose run number is unknown, a steered or queued send, a send while a question is open (Watcher.add tells
   the question again on purpose then), stopped runs, Herdr panes, a tell that covers a run, a
   settled thread, the mailbox, and a relay.py watch after the work is told (its documented re-arm). *)
EXTENDS Naturals, Sequences, FiniteSets

CONSTANTS FixHeld, FixOpen, FixNeeds, FixNeedsSeen, FixRewatch, FixFloor, FixWakes, FixCovered, MaxRuns, MaxTasks

VARIABLES
    latest,     \* T3: the thread's latest run number. Run 1 is Rook's send.
    active,     \* T3: that run is active.
    tasks,      \* T3: background tasks that hold completion (subagents, an awaited pull request watch).
    spawns,     \* Tasks the thread may still start: MaxTasks in all, so the model stays finite.
    wakeDue,    \* T3: a task ended and T3 will start a wake run for it.
    reqOpen,    \* T3: one pending request (one request id) is open.
    reqUsed,    \* The thread asked its one question already.
    sent2,      \* Rook sent a second time.
    watched,    \* The watch entry exists.
    sends,      \* entry["sends"]
    since,      \* entry["since"]: the first run still to report.
    runs,       \* entry["runs"]: Rook's run numbers.
    wakes,      \* entry["wakes"]: runs that use up no send.
    held,       \* entry["held"]: a turn end with held work was told, and the work is still open.
    lastTasks,  \* entry["subagents"]: the last look saw held work.
    lastBusy,   \* entry["busy"]
    lastSt,     \* What the last look saw.
    announced,  \* entry["announced"]: marks told.
    queue,      \* News handed over and not yet delivered, in order: [mark, run, kind].
    work,       \* Rook's work entry: "sent", "running" or "done".
    badDone,    \* The work entry was marked done from a look that saw held work.
    stale,      \* A told held turn end was told again as a finish while a later run was the latest.
    untold,     \* Rook's runs that no told finish covers yet.
    extra,      \* Finishes told while no run of Rook's was untold.
    needsTold,  \* Full announcements of the pending request delivered, read from its request ids.
    plainTold,  \* Plain announcements delivered, from a look that could not read the ids.
    lateplain,  \* A plain announcement came after the full one.
    phantom     \* Sends relay.py watch added while the work was open.

vars == <<latest, active, tasks, spawns, wakeDue, reqOpen, reqUsed, sent2, watched, sends, since, runs, wakes, held, lastTasks,
          lastBusy, lastSt, announced, queue, work, badDone, stale, untold, extra, needsTold, plainTold, lateplain, phantom>>
thread == <<latest, active, tasks, spawns, wakeDue, reqOpen, reqUsed>>
watch == <<watched, sends, since, runs, wakes, held, lastTasks, lastBusy, lastSt, announced>>
told == <<work, badDone, stale, untold, extra, needsTold, plainTold, lateplain, phantom>>
Max(a, b) == IF a > b THEN a ELSE b
MaxOf(S) == CHOOSE x \in S : \A y \in S : x >= y
QMarks == {queue[i].mark : i \in DOMAIN queue}
StillOpen == sends > 0 \/ held                                    \* watch.still_open

TypeOK ==
    /\ latest \in 1..MaxRuns /\ active \in BOOLEAN /\ tasks \in 0..MaxTasks /\ wakeDue \in BOOLEAN
    /\ reqOpen \in BOOLEAN /\ reqUsed \in BOOLEAN /\ sent2 \in BOOLEAN /\ watched \in BOOLEAN /\ sends \in 0..3
    /\ since \in 1..MaxRuns + 1 /\ runs \subseteq 1..MaxRuns /\ wakes \subseteq 1..MaxRuns /\ held \in BOOLEAN
    /\ lastTasks \in BOOLEAN /\ lastBusy \in BOOLEAN /\ work \in {"sent", "running", "done"}
    /\ badDone \in BOOLEAN /\ stale \in BOOLEAN /\ untold \subseteq 1..MaxRuns /\ extra \in Nat /\ needsTold \in Nat

Init ==
    /\ latest = 1 /\ active = TRUE /\ tasks = 0 /\ spawns = MaxTasks /\ wakeDue = FALSE /\ reqOpen = FALSE /\ reqUsed = FALSE
    /\ sent2 = FALSE /\ watched = TRUE /\ sends = 1 /\ since = 1 /\ runs = {1} /\ wakes = {} /\ held = FALSE
    /\ lastTasks = FALSE /\ lastBusy = TRUE /\ lastSt = "busy" /\ announced = {} /\ queue = <<>> /\ work = "sent"
    /\ badDone = FALSE /\ stale = FALSE /\ untold = {1} /\ extra = 0 /\ needsTold = 0 /\ plainTold = 0
    /\ lateplain = FALSE /\ phantom = 0

\* ---- T3's side ----
Spawn == \* A run starts a subagent or a pull request watch that T3 awaits.
    /\ active /\ spawns > 0 /\ tasks' = tasks + 1 /\ spawns' = spawns - 1
    /\ UNCHANGED <<latest, active, wakeDue, reqOpen, reqUsed>>
RunEnd ==
    /\ active /\ active' = FALSE
    /\ UNCHANGED <<latest, tasks, spawns, wakeDue, reqOpen, reqUsed>>
TaskEnd == \* T3 may queue a wake run for its end.
    /\ tasks > 0 /\ tasks' = tasks - 1 /\ wakeDue' \in {wakeDue, TRUE}
    /\ UNCHANGED <<latest, active, spawns, reqOpen, reqUsed>>
Wake == \* The delegated-completion or pull request wake run, with its own user message.
    /\ wakeDue /\ ~active /\ latest < MaxRuns
    /\ latest' = latest + 1 /\ active' = TRUE /\ wakeDue' = FALSE
    /\ UNCHANGED <<tasks, spawns, reqOpen, reqUsed>>
OwnerRun ==
    /\ ~active /\ ~wakeDue /\ latest < MaxRuns /\ latest' = latest + 1 /\ active' = TRUE
    /\ UNCHANGED <<tasks, spawns, wakeDue, reqOpen, reqUsed>>
Ask ==
    /\ active /\ ~reqUsed /\ reqOpen' = TRUE /\ reqUsed' = TRUE
    /\ UNCHANGED <<latest, active, tasks, spawns, wakeDue>>
Answer ==
    /\ reqOpen /\ reqOpen' = FALSE
    /\ UNCHANGED <<latest, active, tasks, spawns, wakeDue, reqUsed>>
T3 == (Spawn \/ RunEnd \/ TaskEnd \/ Wake \/ OwnerRun \/ Ask \/ Answer) /\ UNCHANGED <<sent2, watch, queue, told>>

\* Rook sends once more, and the new run starts at once. Watcher.add, with a fresh entry when the watch was let go.
RookSend ==
    /\ ~sent2 /\ ~active /\ ~wakeDue /\ ~reqOpen /\ latest < MaxRuns
    /\ latest' = latest + 1 /\ active' = TRUE /\ sent2' = TRUE
    /\ untold' = untold \cup {latest + 1}
    /\ work' = IF work = "done" THEN "sent" ELSE work
    /\ IF watched
       THEN /\ sends' = sends + 1 /\ runs' = runs \cup {latest + 1}
            /\ announced' = {m \in announced : m[2] # "needs"}
            /\ lastSt' = "busy"                                    \* finished_at is None again: no keep drop now
            /\ UNCHANGED <<watched, since, wakes, held, lastTasks, lastBusy>>
       ELSE /\ watched' = TRUE /\ sends' = 1 /\ since' = latest + 1 /\ runs' = {latest + 1} /\ wakes' = {}
            /\ held' = FALSE /\ lastTasks' = FALSE /\ lastBusy' = FALSE /\ lastSt' = "busy" /\ announced' = {}
    /\ UNCHANGED <<tasks, spawns, wakeDue, reqOpen, reqUsed, queue, badDone, stale, extra, needsTold, plainTold, lateplain,
                   phantom>>

\* ---- The watcher: Watcher.poll_one, one look, as one step ----
Obs == IF reqOpen THEN "needs"                                            \* classify, with "between" for a run that
       ELSE IF active \/ (wakeDue /\ latest < MaxRuns) THEN "busy"         \* ended while T3 still holds work
       ELSE IF tasks > 0 THEN "between" ELSE "done"

Poll ==
    /\ watched
    /\ \E idsRead \in BOOLEAN :     \* pending_requests() may fail: a database lock or an SSH timeout.
       \E kept \in BOOLEAN :        \* KEEP_SECONDS passed since a look before this one first saw it not busy.
       LET st == Obs
           \* floor: the held run that ended for good, with no new run, still has its finish to tell.
           s0 == IF held /\ st # "between" /\ (FixFloor => st = "done") /\ latest = since - 1 THEN since - 1 ELSE since
           base == IF FixFloor THEN since ELSE s0                         \* the saved since
           ours == {n \in runs : n >= base}
           retarget == st \in {"between", "done"} /\ ours # {} /\ latest > MaxOf(ours)
                       /\ (FixHeld => <<MaxOf(ours), "held">> \notin QMarks)
                       /\ (FixFloor => <<MaxOf(ours), "held">> \notin announced)
           r == IF retarget THEN MaxOf(ours) ELSE latest
           kind == IF st = "needs" THEN "needs" ELSE IF FixHeld /\ st = "between" THEN "held" ELSE "finished"
           seen == {m \in announced \cup QMarks : m[2] = "needs" /\ (FixNeedsSeen \/ m[1] = latest)}
           mark == IF st # "needs" THEN <<r, kind>>
                   ELSE IF idsRead THEN (IF FixNeeds THEN <<0, "needs">> ELSE <<latest, "needs">>)
                   ELSE IF seen # {} THEN CHOOSE m \in seen : TRUE ELSE <<latest, "needs">>
           idle == st \in {"between", "done"} /\ ~retarget /\ sends <= 0 /\ (~FixOpen \/ ~held)   \* the owner's run
           unheard == FixHeld /\ st # "needs" /\ \E i \in DOMAIN queue : queue[i].kind = "finished"
           tell == st # "busy" /\ ~idle /\ r >= s0 /\ mark \notin announced /\ mark \notin QMarks /\ ~unheard
           outcome == st = "done" \/ (st = "between" /\ latest >= base /\ <<latest, "held">> \notin announced)
           holding == (held /\ latest >= base \/ \E i \in DOMAIN queue : queue[i].kind = "held" /\ queue[i].run < latest)
                      /\ Cardinality(ours) >= sends
           drop == kept /\ lastSt \in {"between", "done"} /\ st \in {"between", "done"} /\ tasks = 0 /\ ~tell
                   /\ queue = <<>>                                 \* the keep drop at the end of the look
       IN /\ since' = base
          /\ watched' = ~drop
          /\ wakes' = IF FixWakes /\ holding /\ latest \notin runs /\ outcome THEN wakes \cup {latest} ELSE wakes
          /\ lastTasks' = (tasks > 0) /\ lastBusy' = (st = "busy") /\ lastSt' = st
          /\ announced' = IF reqOpen THEN announced ELSE {m \in announced : m[2] # "needs"}
          /\ queue' = IF tell THEN Append(queue, [mark |-> mark, run |-> r, kind |-> kind, full |-> idsRead])
                      ELSE queue
          /\ work' = IF st = "busy" /\ work = "sent" THEN "running"
                     ELSE IF tell /\ kind = "held" /\ work # "done" THEN "running"
                     ELSE IF tell /\ kind = "finished" THEN "done" ELSE work
          /\ badDone' = (badDone \/ (tell /\ kind = "finished" /\ work # "done" /\ tasks > 0))
          /\ stale' = (stale \/ (tell /\ kind = "finished" /\ r < latest /\ <<r, "held">> \in announced \cup QMarks))
    /\ UNCHANGED <<thread, sent2, sends, runs, held, untold, extra, needsTold, plainTold, lateplain, phantom>>

\* Watcher.delivered and Watcher.finished: the owner heard the head of the queue.
Deliver ==
    /\ queue # <<>>
    /\ LET q == Head(queue)
           done == q.run + 1
           known == Cardinality({n \in runs : since <= n /\ n < done})
           used == IF FixCovered /\ done <= since THEN 0
                   ELSE IF known > 0 THEN known ELSE IF q.run \in wakes THEN 0 ELSE Max(1, done - since)
       IN /\ queue' = Tail(queue)
          /\ needsTold' = needsTold + (IF q.kind = "needs" /\ q.full THEN 1 ELSE 0)
          /\ plainTold' = plainTold + (IF q.kind = "needs" /\ ~q.full THEN 1 ELSE 0)
          /\ lateplain' = (lateplain \/ (q.kind = "needs" /\ ~q.full /\ needsTold > 0))
          /\ extra' = extra + (IF q.kind = "finished" /\ untold = {} THEN 1 ELSE 0)
          /\ untold' = IF q.kind = "finished" THEN {n \in untold : n > q.run} ELSE untold
          /\ IF watched THEN
               /\ announced' = announced \cup {q.mark}
               /\ IF q.kind = "needs" THEN UNCHANGED <<sends, since, held, watched>>
                  ELSE /\ held' = (q.kind = "held")
                       /\ sends' = Max(0, sends - used)
                       /\ since' = IF FixCovered THEN Max(since, done) ELSE done
                       /\ watched' = ~(sends' = 0 /\ ~held' /\ ~lastTasks /\ ~lastBusy)
             ELSE UNCHANGED <<announced, sends, since, held, watched>>
    /\ UNCHANGED <<thread, sent2, runs, wakes, lastTasks, lastBusy, lastSt, work, badDone, stale, phantom>>

\* relay.py watch, as Rook re-arms a watch whose work is still open (the socket verb and ask_watch).
RelayWatch ==
    /\ watched /\ StillOpen /\ sends < 2
    /\ IF FixRewatch THEN UNCHANGED <<sends, phantom>> ELSE (sends' = sends + 1 /\ phantom' = phantom + 1)
    /\ UNCHANGED <<thread, sent2, watched, since, runs, wakes, held, lastTasks, lastBusy, lastSt, announced, queue,
                   work, badDone, stale, untold, extra, needsTold, plainTold, lateplain>>

Next == T3 \/ RookSend \/ Poll \/ Deliver \/ RelayWatch
Spec == Init /\ [][Next]_vars /\ WF_vars(Poll) /\ WF_vars(Deliver)
        /\ WF_vars(T3 /\ RunEnd) /\ WF_vars(T3 /\ TaskEnd) /\ WF_vars(T3 /\ Wake) /\ WF_vars(T3 /\ Answer)

NeverDoneWhileHeld == ~badDone
NoExtraFinish == extra = 0
NoStaleFinish == ~stale
NeedsOnce == needsTold <= 1 /\ plainTold <= 1 /\ ~lateplain
NoPhantomSend == phantom = 0
FinishTold == <>[](untold = {})
=============================================================================
