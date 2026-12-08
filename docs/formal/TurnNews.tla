---------------------------- MODULE TurnNews ----------------------------
(* One queued message (a thread's message or watcher news) on its way to the owner, through the turns of
   desktop/rook.py. It checks two promises:
     NotLost       the message is never settled by an answer that was not its own, and never vanishes untold.
     NoDoubleTell  no turn plays it to its end twice, unless an unheard end came between: a cut, or an answer
                   that came while the owner talked. Telling cut-off speech again is the owner's design.
   Run: npx everystate docs/formal/TurnNews.tla (reads TurnNews.cfg). FixSteer, FixNote and FixJoin FALSE give the
   code before each fix; each breaks a promise. Last confirmed against the code at the commit that added it.
   Left out: phone turns and a stopped voice (the note's messages then stay in the queue), dark mode, a restart.
   A second part, beside the message and sharing no variable with it, checks one turn line (journal.turn_lines),
   through a turn of its own, restarts included:
     LineNotLost   a line is settled only once a turn that carried it reached the agent and the agent produced
                   output. A line may be given twice, never lost. FixSettle FALSE settles it when the turn is
                   handed over, as a first draft did; that breaks the promise. Left out: the seven-day expiry. *)
EXTENDS Naturals

CONSTANTS FixSteer, FixNote, FixJoin, FixSettle

VARIABLES
    q,          \* In the inbox queue, or deliver_one's head, and its kept row.
    holder,     \* Whose stamp holds it: "none", "news" (its own turn's stamp), "owner" (an owner turn's along).
    run,        \* The agent's run: "idle", "running", or "ended" with its answer still to play.
    ownerRun,   \* The run holds an owner turn (Companion.matt_turn).
    talking,    \* The owner records (capture_finished is clear).
    note,       \* The cut note shows the answer that carried it, unheard (cut_note with its entries).
    shows,      \* The running owner turn took that note, so its answer shows the message again.
    told,       \* Settled: Inbox.done, or used up.
    toldBy,     \* "none", "own" (a turn that carried it), "merged" (the owner's merged answer), "used", "stop".
    tells,      \* Turns played to their end that told it, since the last unheard end.
    timerLine,  \* An owner turn joined a timer's run and was told its result is not told yet.
    line,       \* The turn line: "owed", "carried" by the line turn, or "settled".
    lineRun,    \* The line turn: "idle", "sent" (handed to the agent), "output" (the agent produced output).
    delivered   \* The agent produced output in a turn that carried the line, so it read the line.

msgVars == <<q, holder, run, ownerRun, talking, note, shows, told, toldBy, tells, timerLine>>
lineVars == <<line, lineRun, delivered>>
vars == <<q, holder, run, ownerRun, talking, note, shows, told, toldBy, tells, timerLine, line, lineRun, delivered>>

TypeOK ==
    /\ q \in BOOLEAN /\ holder \in {"none", "news", "owner"} /\ run \in {"idle", "running", "ended"}
    /\ ownerRun \in BOOLEAN /\ talking \in BOOLEAN /\ note \in BOOLEAN /\ shows \in BOOLEAN
    /\ told \in BOOLEAN /\ toldBy \in {"none", "own", "merged", "used", "stop"} /\ tells \in 0..3
    /\ timerLine \in BOOLEAN
    /\ line \in {"owed", "carried", "settled"} /\ lineRun \in {"idle", "sent", "output"} /\ delivered \in BOOLEAN

Init ==
    /\ q = TRUE /\ holder = "none" /\ run = "idle" /\ ownerRun = FALSE /\ talking = FALSE
    /\ note = FALSE /\ shows = FALSE /\ told = FALSE /\ toldBy = "none" /\ tells = 0 /\ timerLine = FALSE
    /\ line = "owed" /\ lineRun = "idle" /\ delivered = FALSE

\* The note an owner turn takes in submit: with FixNote its message leaves the queue and rides along.
TakeNote ==
    IF note
    THEN /\ note' = FALSE
         /\ IF FixNote /\ q
            THEN q' = FALSE /\ holder' = "owner" /\ shows' = FALSE
            ELSE UNCHANGED <<q, holder>> /\ shows' = TRUE
    ELSE UNCHANGED <<q, holder, note>> /\ shows' = FALSE

\* deliver() -> deliver_one -> hand_over: only while Rook is idle and the owner does not record.
Deliver ==
    /\ q /\ run = "idle" /\ ~talking
    /\ q' = FALSE /\ holder' = "news" /\ run' = "running" /\ ownerRun' = FALSE /\ shows' = FALSE
    /\ UNCHANGED <<talking, note, told, toldBy, tells, timerLine>>

\* A due task timer's turn: a run that does not hold the message.
TimerRuns ==
    /\ run = "idle" /\ ~talking /\ holder = "none"
    /\ run' = "running" /\ ownerRun' = FALSE /\ shows' = FALSE
    /\ UNCHANGED <<q, holder, talking, note, told, toldBy, tells, timerLine>>

\* The owner's own turn while Rook is idle: submit with no steer.
OwnerTurn ==
    /\ run = "idle"
    /\ run' = "running" /\ ownerRun' = TRUE /\ talking' = FALSE
    /\ TakeNote
    /\ UNCHANGED <<told, toldBy, tells, timerLine>>

\* The owner's words join a running news turn: submit with steer, which takes the note too. With FixJoin a note
\* that lists the news turn's message moves it to his turn. Otherwise, with FixSteer, its news goes back to wait.
Steer ==
    /\ run = "running" /\ ~ownerRun /\ holder = "news"
    /\ ownerRun' = TRUE /\ talking' = FALSE /\ note' = FALSE
    /\ IF note /\ FixNote /\ FixJoin
       THEN holder' = "owner" /\ shows' = FALSE /\ UNCHANGED q
       ELSE /\ shows' = note
            /\ IF FixSteer THEN q' = TRUE /\ holder' = "none" ELSE UNCHANGED <<q, holder>>
    /\ UNCHANGED <<run, told, toldBy, tells, timerLine>>

\* The owner's words join a timer's running job: one line for Rook, and nothing on the queue changes.
TimerJoin ==
    /\ run = "running" /\ ~ownerRun /\ holder = "none"
    /\ ownerRun' = TRUE /\ talking' = FALSE /\ timerLine' = TRUE
    /\ TakeNote
    /\ UNCHANGED <<run, told, toldBy, tells>>

\* The talk key: a press while the answer plays cuts it (stop_voice), and its news goes back (unheard).
Press ==
    /\ ~talking /\ talking' = TRUE
    /\ IF run = "ended"
       THEN /\ run' = "idle" /\ shows' = FALSE /\ tells' = 0
            /\ IF holder # "none" THEN q' = TRUE /\ holder' = "none" ELSE UNCHANGED <<q, holder>>
       ELSE UNCHANGED <<run, shows, tells, q, holder>>
    /\ UNCHANGED <<ownerRun, note, told, toldBy, timerLine>>

\* A stop word over the playing answer: the owner chose not to hear it, and settle_cut settles its news.
StopSettles ==
    /\ run = "ended" /\ holder = "news"
    /\ run' = "idle" /\ holder' = "none" /\ told' = TRUE /\ toldBy' = "stop" /\ shows' = FALSE
    /\ UNCHANGED <<q, ownerRun, talking, note, tells, timerLine>>

StopTalking == talking /\ talking' = FALSE /\ UNCHANGED <<q, holder, run, ownerRun, note, shows, told, toldBy, tells, timerLine>>

\* The run's result in read_stream. While he talks, the answer never plays: its news goes back and the note
\* shows it (note_unplayed). Otherwise PASS uses its own news up, or the answer waits to play.
EndTurn ==
    /\ run = "running"
    /\ IF talking
       THEN /\ run' = "idle" /\ shows' = FALSE
            /\ IF holder # "none"
               THEN q' = TRUE /\ holder' = "none" /\ note' = TRUE /\ tells' = 0
               ELSE UNCHANGED <<q, holder, note, tells>>
            /\ UNCHANGED <<told, toldBy>>
       ELSE \E pass \in BOOLEAN :
            IF pass /\ ~ownerRun
            THEN /\ run' = "idle" /\ shows' = FALSE
                 /\ IF holder = "news" THEN holder' = "none" /\ told' = TRUE /\ toldBy' = "used"
                    ELSE UNCHANGED <<holder, told, toldBy>>
                 /\ UNCHANGED <<q, note, tells>>
            ELSE run' = "ended" /\ UNCHANGED <<q, holder, note, shows, told, toldBy, tells>>
    /\ UNCHANGED <<ownerRun, talking, timerLine>>

\* The answer plays to its end: heard_check settles what the stamp holds, and with FixNote drops a note that
\* lists it. The owner's merged answer is his own: it does not tell a news turn's message (the reviewed
\* incidents), so settling that message loses it.
PlayEnd ==
    /\ run = "ended" /\ ~talking
    /\ run' = "idle" /\ shows' = FALSE
    /\ tells' = IF (holder = "news" /\ ~ownerRun) \/ holder = "owner" \/ shows THEN tells + 1 ELSE tells
    /\ IF holder # "none"
       THEN holder' = "none" /\ told' = TRUE /\ note' = (note /\ ~FixNote)
            /\ toldBy' = IF holder = "news" /\ ownerRun THEN "merged" ELSE "own"
       ELSE UNCHANGED <<holder, told, toldBy, note>>
    /\ UNCHANGED <<q, ownerRun, talking, timerLine>>

\* ---- The turn line: Companion.submit, read_stream and journal.Journal, through one turn at a time. ----

\* submit, for a new turn only: an owed line rides it. A steered turn takes no line, so output the run made before
\* the steer can never settle it. With FixSettle FALSE the hand-over itself counts as delivery.
LineSubmit ==
    /\ lineRun = "idle" /\ lineRun' = "sent"
    /\ line' = IF line = "owed" THEN (IF FixSettle THEN "carried" ELSE "settled") ELSE line
    /\ UNCHANGED delivered

\* read_stream: the agent's first output in the turn, so it read what the turn carried.
LineOutput ==
    /\ lineRun = "sent" /\ lineRun' = "output"
    /\ delivered' = (delivered \/ line = "carried")
    /\ UNCHANGED line

\* note_output's settle write lands, on the record's worker. A restart or the turn's end can come first.
LineSettle ==
    /\ lineRun = "output" /\ line = "carried" /\ line' = "settled"
    /\ UNCHANGED <<lineRun, delivered>>

\* The turn ends: answered, cut by a stop, an error or a stall. Journal.close makes a line it carried and never
\* settled owed again. A crash between the output and the settle write lands here too: the line is given again.
LineEnd ==
    /\ lineRun # "idle" /\ lineRun' = "idle"
    /\ line' = IF line = "carried" THEN "owed" ELSE line
    /\ UNCHANGED delivered

\* A restart, at any moment: settle_start makes every carried line owed again.
LineRestart ==
    /\ lineRun' = "idle"
    /\ line' = IF line = "carried" THEN "owed" ELSE line
    /\ UNCHANGED delivered

LineNext == LineSubmit \/ LineOutput \/ LineSettle \/ LineEnd \/ LineRestart

MsgNext == Deliver \/ TimerRuns \/ OwnerTurn \/ Steer \/ TimerJoin \/ Press \/ StopSettles \/ StopTalking
        \/ EndTurn \/ PlayEnd

Next == (MsgNext /\ UNCHANGED lineVars) \/ (LineNext /\ UNCHANGED msgVars)

Spec == Init /\ [][Next]_vars

NotLost == /\ toldBy # "merged"
           /\ told \/ q \/ holder # "none"

NoDoubleTell == tells <= 1

\* Held in one place at a time, and gone from every place once told.
OnePlace == /\ ~(q /\ holder # "none")
            /\ told => ~q /\ holder = "none"

TellsBound == tells <= 3

LineNotLost == line = "settled" => delivered
=============================================================================
