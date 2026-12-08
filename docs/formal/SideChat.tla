---------------------------- MODULE SideChat ----------------------------
(* Item 6, side-chat while busy: two turns and one voice in desktop/rook.py. The main turn runs on the live agent.
   A side question goes to a one-shot fork of its session (harness.fork_once), and the fork's answer goes through
   the one speech queue. It checks five promises:
     OneSpeakerAtATime  the side answer never enters the voice inside the main answer, so the two never mix.
     NotOverOwner       nothing speaks while the owner talks: a press cuts the queue, and a side answer waits.
     StopCutsBoth       right after a stop (the stop word or the Stop button), the main turn, the side fork and
                        every queued piece are gone.
     OneFork            at most one fork process lives: a new side question kills the one still running.
     MainEndKeepsSide   the main turn's end never drops a side answer: when the main turn ends first, the fork
                        still gives its answer.
   Run: npx everystate docs/formal/SideChat.tla (reads SideChat.cfg). Each Fix constant FALSE gives the code without
   that guard, and breaks one promise:
     FixGap   side_waits checks that the main turn streams its answer (turn_answer_started), so a side answer never
              falls into the gap between two of its pieces.
     FixTalk  side_waits checks that the owner talks.
     FixStop  interrupt() and heed_stop call cut_side, so a stop kills the fork.
     FixOne   start_side cuts the side question that still runs.
     FixKeep  the main turn's end leaves the side task alone. FALSE cuts it there.
   Left out: a failed fork (it says one line, as an answer does), the turn note, the records, a restart. *)
EXTENDS Naturals, Sequences

CONSTANTS FixGap, FixTalk, FixStop, FixOne, FixKeep

PIECES == 2  \* The main answer's pieces, queued one by one as its stream flushes sentences.

VARIABLES
    main,     \* "idle", "working" (no answer yet), "answering" (its answer streams, turn_answer_started).
    pieces,   \* The main answer's pieces streamed so far in this turn.
    side,     \* "none", "forking" (its fork runs), "waiting" (its answer waits for the voice).
    forks,    \* Fork processes alive.
    queue,    \* The speech queue, oldest first: "main" or "side" pieces. The head plays.
    talking,  \* The owner holds a talk key.
    split,    \* A side piece entered the queue while more of the main answer could follow.
    stopped,  \* The last step was a stop.
    lost      \* Why a side answer was last dropped: "none", "stop", "replace" or "mainEnd".

vars == <<main, pieces, side, forks, queue, talking, split, stopped, lost>>

TypeOK ==
    /\ main \in {"idle", "working", "answering"} /\ pieces \in 0..PIECES
    /\ side \in {"none", "forking", "waiting"} /\ forks \in Nat
    /\ queue \in Seq({"main", "side"}) /\ talking \in BOOLEAN /\ split \in BOOLEAN /\ stopped \in BOOLEAN
    /\ lost \in {"none", "stop", "replace", "mainEnd"}

Init ==
    /\ main = "idle" /\ pieces = 0 /\ side = "none" /\ forks = 0 /\ queue = <<>> /\ talking = FALSE
    /\ split = FALSE /\ stopped = FALSE /\ lost = "none"

\* submit: a new main turn.
MainStart ==
    /\ main = "idle" /\ main' = "working" /\ pieces' = 0 /\ stopped' = FALSE
    /\ UNCHANGED <<side, forks, queue, talking, split, lost>>

\* read_stream flushes one sentence of the main answer into the queue. While the owner talks it is not spoken.
MainStream ==
    /\ main \in {"working", "answering"} /\ pieces < PIECES
    /\ main' = "answering" /\ pieces' = pieces + 1
    /\ queue' = IF talking THEN queue ELSE Append(queue, "main")
    /\ stopped' = FALSE
    /\ UNCHANGED <<side, forks, talking, split, lost>>

\* The main turn's result. With FixKeep, a side question goes on by itself.
MainEnd ==
    /\ main # "idle" /\ main' = "idle" /\ stopped' = FALSE
    /\ IF FixKeep \/ side = "none"
       THEN UNCHANGED <<side, forks, lost>>
       ELSE /\ side' = "none" /\ lost' = "mainEnd"
            /\ forks' = IF side = "forking" THEN forks - 1 ELSE forks
    /\ UNCHANGED <<pieces, queue, talking, split>>

\* A side key or relay.py ask --side while a turn runs (side_ready). start_side cuts the side question still running.
SideAsk ==
    /\ main # "idle" /\ side' = "forking" /\ stopped' = FALSE
    /\ forks' = IF side = "forking" /\ FixOne THEN forks ELSE forks + 1
    /\ lost' = IF side # "none" THEN "replace" ELSE lost
    /\ UNCHANGED <<main, pieces, queue, talking, split>>

\* fork_once returns: its process has ended, and the answer waits for the voice.
ForkAnswer ==
    /\ side = "forking" /\ side' = "waiting" /\ forks' = forks - 1 /\ stopped' = FALSE
    /\ UNCHANGED <<main, pieces, queue, talking, split, lost>>

\* side_waits is false: say_side queues the answer, and the side task ends.
SideSpeak ==
    /\ side = "waiting" /\ queue = <<>>
    /\ ~(FixTalk /\ talking)
    /\ ~(FixGap /\ main = "answering")
    /\ queue' = Append(queue, "side") /\ side' = "none" /\ stopped' = FALSE
    /\ split' = (split \/ (main \in {"working", "answering"} /\ pieces > 0 /\ pieces < PIECES))
    /\ UNCHANGED <<main, pieces, forks, talking, lost>>

\* The speech worker plays the head of the queue to its end.
Play ==
    /\ queue # <<>> /\ queue' = Tail(queue) /\ stopped' = FALSE
    /\ UNCHANGED <<main, pieces, side, forks, talking, split, lost>>

\* A talk key press: record() calls stop_voice, which drops every queued piece. The words steer the main turn, and
\* the fork goes on.
Press ==
    /\ ~talking /\ talking' = TRUE /\ queue' = <<>> /\ stopped' = FALSE
    /\ UNCHANGED <<main, pieces, side, forks, split, lost>>

Release ==
    /\ talking /\ talking' = FALSE /\ stopped' = FALSE
    /\ UNCHANGED <<main, pieces, side, forks, queue, split, lost>>

\* The stop word or the Stop button: interrupt() cuts the main turn and stops the voice. With FixStop it calls
\* cut_side, which kills the fork and drops its answer.
Stop ==
    /\ main' = "idle" /\ queue' = <<>> /\ stopped' = TRUE
    /\ IF FixStop
       THEN /\ side' = "none" /\ lost' = IF side # "none" THEN "stop" ELSE lost
            /\ forks' = IF side = "forking" THEN forks - 1 ELSE forks
       ELSE UNCHANGED <<side, forks, lost>>
    /\ UNCHANGED <<pieces, talking, split>>

Next == MainStart \/ MainStream \/ MainEnd \/ SideAsk \/ ForkAnswer \/ SideSpeak \/ Play \/ Press \/ Release \/ Stop

Spec == Init /\ [][Next]_vars

OneSpeakerAtATime == ~split

NotOverOwner == talking => \A i \in 1..Len(queue) : queue[i] # "side"

StopCutsBoth == stopped => main = "idle" /\ side = "none" /\ forks = 0 /\ queue = <<>>

OneFork == forks <= 1

MainEndKeepsSide == lost # "mainEnd"

Bounds == forks <= 3 /\ Len(queue) <= PIECES + 1
=============================================================================
