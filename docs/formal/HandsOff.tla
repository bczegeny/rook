------------------------------ MODULE HandsOff ------------------------------
(* Hands-off mode across one night: its turns, its holds, its end and a Rook restart at every step
   (desktop/rook.py: dark_request, delivery, submit, dark_muted, end_handsoff, notices_heard; desktop/journal.py:
   handsoff_end). It checks three promises:
     NoHandsOffSpeech  a turn that started in hands-off mode never speaks, even when the mode ends while it runs.
     ReportToldOnce    once the night ends, its morning report is owed in the record, so a restart never loses it, and
                       the owner hears it at most once.
     HeldAfterReport   news that waited is never told before the owner has heard the morning report.
   Silence belongs to the turn: submit marks it as it starts, and the mark lives as long as the turn. The end time, a
   key or a word at the desk end the mode. A request from the phone gets its answer and leaves the mode on (D14), so it
   is a turn that never speaks at the desk. The end commits the report as an owed notice first, and only then clears
   dark.json. A retry after a crash finds the night's notice and writes no second one. delivery() holds news while a
   morning report is owed, and the back turn or the startup report tells the report.
   Run: npx everystate docs/formal/HandsOff.tla (reads HandsOff.cfg).
   SilentByTurn FALSE asks the mode at each sentence, so a turn speaks once the mode ends under it: it breaks
   NoHandsOffSpeech. ReportFirst FALSE clears dark.json first, so a crash before the report is written loses it: it
   breaks ReportToldOnce. ReportGate FALSE lets held news go before the report: it breaks HeldAfterReport.
   Abstractions: hearing the report and clearing its notice are one step, as for every owed notice; a crash in the
   instant between them tells it once more. The 30-minute wake and thread news are night turns like any other. *)
EXTENDS Naturals

CONSTANTS SilentByTurn, ReportFirst, ReportGate

VARIABLES
    mode,      \* dark.json: "online" or "handsoff".
    entered,   \* The night began: hands-off mode was entered once.
    rook,      \* "up" or "down".
    turn,      \* The running turn: "none", "night" (started in hands-off mode), "day" or "phone".
    silent,    \* The running turn's own silence, marked as it started. Memory: a crash loses it with the turn.
    ending,    \* The end between its two writes: "no", "noted" (report owed, dark.json not cleared yet) or
               \* "cleared" (dark.json cleared, report not written yet, only when ReportFirst is FALSE). Memory.
    notice,    \* The morning report's notice row: "none", "owed" or "heard".
    told,      \* How many times the owner heard the report.
    news,      \* News that dark held: "none", "held" or "told". Its kept row is durable.
    spoke,     \* History: a turn that started in hands-off mode spoke.
    early      \* History: held news was told before the report was heard.

vars == <<mode, entered, rook, turn, silent, ending, notice, told, news, spoke, early>>

TypeOK ==
    /\ mode \in {"online", "handsoff"} /\ entered \in BOOLEAN /\ rook \in {"up", "down"}
    /\ turn \in {"none", "night", "day", "phone"} /\ silent \in BOOLEAN /\ ending \in {"no", "noted", "cleared"}
    /\ notice \in {"none", "owed", "heard"} /\ told \in 0..2 /\ news \in {"none", "held", "told"}
    /\ spoke \in BOOLEAN /\ early \in BOOLEAN

Init ==
    /\ mode = "online" /\ entered = FALSE /\ rook = "up" /\ turn = "none" /\ silent = FALSE /\ ending = "no"
    /\ notice = "none" /\ told = 0 /\ news = "none" /\ spoke = FALSE /\ early = FALSE

\* The owner's go-hands-off turn: one line, then the mode. That turn started online, so it may speak its one line.
Enter == /\ rook = "up" /\ ~entered /\ mode = "online" /\ turn = "none"
         /\ mode' = "handsoff" /\ entered' = TRUE
         /\ UNCHANGED <<rook, turn, silent, ending, notice, told, news, spoke, early>>

\* News that dark holds, such as a thread's picture, or news after the end while the report is owed.
NewsArrives == /\ rook = "up" /\ entered /\ news = "none" /\ news' = "held"
               /\ UNCHANGED <<mode, entered, rook, turn, silent, ending, notice, told, spoke, early>>

\* An unprompted turn starts: a thread's news or the wake at night, or any turn by day. submit marks its silence.
StartTurn == /\ rook = "up" /\ turn = "none"
             /\ turn' = (IF mode = "handsoff" THEN "night" ELSE "day") /\ silent' = (mode = "handsoff")
             /\ UNCHANGED <<mode, entered, rook, ending, notice, told, news, spoke, early>>

\* A request from the phone: its answer goes to the phone, never to the desk, and the mode goes on (D14).
StartPhone == /\ rook = "up" /\ turn = "none" /\ turn' = "phone" /\ silent' = TRUE
              /\ UNCHANGED <<mode, entered, rook, ending, notice, told, news, spoke, early>>

\* A sentence of the running turn reaches the voice. dark_muted() asks the turn's own mark.
Speak == /\ rook = "up" /\ turn \in {"night", "day"}
         /\ IF SilentByTurn THEN ~silent ELSE mode = "online"
         /\ spoke' = (spoke \/ turn = "night")
         /\ UNCHANGED <<mode, entered, rook, turn, silent, ending, notice, told, news, early>>

EndTurn == /\ rook = "up" /\ turn # "none" /\ turn' = "none" /\ silent' = FALSE
           /\ UNCHANGED <<mode, entered, rook, ending, notice, told, news, spoke, early>>

\* The end time, a key or a word at the desk: the first write. handsoff_end returns the night's notice when it has one.
EndFirst == /\ rook = "up" /\ mode = "handsoff" /\ ending = "no"
            /\ IF ReportFirst
               THEN /\ notice' = (IF notice = "none" THEN "owed" ELSE notice) /\ ending' = "noted"
                    /\ UNCHANGED mode
               ELSE /\ mode' = "online" /\ ending' = "cleared" /\ UNCHANGED notice
            /\ UNCHANGED <<entered, rook, turn, silent, told, news, spoke, early>>

\* The second write: dark.json cleared after the report, or the report after dark.json.
EndSecond == /\ rook = "up" /\ ending # "no"
             /\ IF ending = "noted"
                THEN /\ mode' = "online" /\ UNCHANGED notice
                ELSE /\ notice' = (IF notice = "none" THEN "owed" ELSE notice) /\ UNCHANGED mode
             /\ ending' = "no"
             /\ UNCHANGED <<entered, rook, turn, silent, told, news, spoke, early>>

\* The back turn, or a startup report after a restart, tells the owed report, and the owner hears it to its end.
TellReport == /\ rook = "up" /\ mode = "online" /\ notice = "owed" /\ turn = "none"
              /\ notice' = "heard" /\ told' = told + 1
              /\ UNCHANGED <<mode, entered, rook, turn, silent, ending, news, spoke, early>>

\* Held news goes back to the queue and is told, once delivery() lets it.
TellNews == /\ rook = "up" /\ mode = "online" /\ news = "held" /\ turn = "none"
            /\ (ReportGate => notice # "owed")
            /\ news' = "told" /\ early' = (early \/ notice # "heard")
            /\ UNCHANGED <<mode, entered, rook, turn, silent, ending, notice, told, spoke>>

\* Rook stops or crashes at any step: the running turn and the half-done end are gone; the record and dark.json stay.
Crash == /\ rook = "up" /\ rook' = "down" /\ turn' = "none" /\ silent' = FALSE /\ ending' = "no"
         /\ UNCHANGED <<mode, entered, notice, told, news, spoke, early>>

Restart == /\ rook = "down" /\ rook' = "up"
           /\ UNCHANGED <<mode, entered, turn, silent, ending, notice, told, news, spoke, early>>

Next == Enter \/ NewsArrives \/ StartTurn \/ StartPhone \/ Speak \/ EndTurn \/ EndFirst \/ EndSecond
        \/ TellReport \/ TellNews \/ Crash \/ Restart

Spec == Init /\ [][Next]_vars

NoHandsOffSpeech == ~spoke

ReportToldOnce == /\ told <= 1
                  /\ (entered /\ mode = "online" /\ ending = "no") => notice # "none"

HeldAfterReport == ~early
=============================================================================
