---------------------------- MODULE Mute ----------------------------
(* Two queued items in desktop/rook.py and desk.play_pcm. Mute cuts audio for the rest of the current item.
   The worker still sends captions and an end. Stop or replacement can race a late end from the old worker.
   Fairness assumes the worker eventually starts and finishes each remaining item.
   Run everystate docs/formal/Mute.tla. Without CheckOwner a late end counts twice. *)
EXTENDS Naturals

CONSTANT CheckOwner
Items == 1..2
Active == {"playing", "silent"}

VARIABLES item, state, muted, started, ends, captions, stopped, late, leaked
vars == <<item, state, muted, started, ends, captions, stopped, late, leaked>>

TypeOK ==
    /\ item \in 1..3 /\ state \in [Items -> Active \cup {"queued", "done"}]
    /\ muted \in BOOLEAN /\ started \subseteq Items /\ ends \in [Items -> 0..2]
    /\ captions \subseteq Items /\ stopped \in BOOLEAN /\ late \subseteq Items /\ leaked \in BOOLEAN

Init ==
    /\ item = 1 /\ state = [i \in Items |-> "queued"] /\ muted = FALSE
    /\ started = {} /\ ends = [i \in Items |-> 0] /\ captions = {} /\ stopped = FALSE
    /\ late = {} /\ leaked = FALSE

\* The voice worker starts the next item and publishes its caption even during mute.
Start ==
    /\ item \in Items /\ state[item] = "queued"
    /\ state' = [state EXCEPT ![item] = IF muted THEN "silent" ELSE "playing"]
    /\ started' = started \cup {item} /\ captions' = captions \cup {item}
    /\ UNCHANGED <<item, muted, ends, stopped, late, leaked>>

\* The mute acknowledgement latches _PlaybackStop. Unmute applies to subsequent items.
MuteOn ==
    /\ ~muted /\ muted' = TRUE
    /\ state' = [i \in Items |-> IF state[i] = "playing" THEN "silent" ELSE state[i]]
    /\ UNCHANGED <<item, started, ends, captions, stopped, late, leaked>>
MuteOff == muted /\ muted' = FALSE /\ UNCHANGED <<item, state, started, ends, captions, stopped, late, leaked>>

\* play_pcm submits a chunk only for a playing item.
ChunkPlay ==
    /\ item \in Items /\ state[item] \in Active
    /\ leaked' = (leaked \/ (muted /\ state[item] = "playing"))
    /\ UNCHANGED <<item, state, muted, started, ends, captions, stopped, late>>

\* A normal item_end or a replacement that settles this item before its worker replies.
Finish ==
    /\ item \in Items /\ state[item] \in Active
    /\ ends' = [ends EXCEPT ![item] = @ + 1] /\ state' = [state EXCEPT ![item] = "done"]
    /\ item' = item + 1 /\ UNCHANGED <<muted, started, captions, stopped, leaked>>
ItemEnd == Finish /\ UNCHANGED late
WorkerReplace == Finish /\ late' = late \cup {item}
LateEnd ==
    /\ \E i \in late:
         /\ late' = late \ {i}
         /\ ends' = IF CheckOwner /\ i # item THEN ends ELSE [ends EXCEPT ![i] = @ + 1]
    /\ UNCHANGED <<item, state, muted, started, captions, stopped, leaked>>

\* interrupt cancels the queue. A silent item still owes its end.
Stop ==
    /\ item \in Items /\ stopped' = TRUE /\ item' = 3
    /\ state' = [i \in Items |-> "done"]
    /\ ends' = [i \in Items |-> IF state[i] \in Active THEN ends[i] + 1 ELSE ends[i]]
    /\ late' = IF item \in started THEN late \cup {item} ELSE late
    /\ UNCHANGED <<muted, started, captions, leaked>>

Next == Start \/ MuteOn \/ MuteOff \/ ChunkPlay \/ ItemEnd \/ Stop \/ WorkerReplace \/ LateEnd
Spec == Init /\ [][Next]_vars /\ WF_vars(Start) /\ WF_vars(ItemEnd)

OneEnd == \A i \in Items: ends[i] = (IF i \in started /\ state[i] = "done" THEN 1 ELSE 0)
MuteIsSilent == ~leaked
StopCancels == stopped => \A i \in Items: state[i] = "done"
CaptionsKept == captions = started
AllEnded == <>[](item = 3 /\ \A i \in started: ends[i] = 1)
=============================================================================
