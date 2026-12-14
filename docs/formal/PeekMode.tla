----------------------------- MODULE PeekMode -----------------------------
(* desktop/rook.py and renderer peek_parked messages. Display 1 stays connected.
   One renderer restart, two drag sequence numbers per session and one reset.
   Delivery can replay any earlier revision, session or sequence in any order. *)
EXTENDS Naturals

VARIABLES base, panel, companion, connected, mode, desired, current, intended,
          revision, session, seq, stale
view == <<base, panel, companion, connected>>
clock == <<revision, session, seq>>
vars == <<view, mode, desired, current, intended, clock, stale>>

TypeOK ==
    /\ base \in {"overlay", "peek"} /\ panel \in BOOLEAN /\ companion \in BOOLEAN /\ connected \in BOOLEAN
    /\ mode \in {"overlay", "peek", "panel", "companion"}
    /\ desired \in 1..2 /\ current \in 1..2 /\ intended \in 1..2
    /\ revision \in 0..1 /\ session \in 0..1 /\ seq \in 0..2 /\ stale \in BOOLEAN

Init ==
    /\ base = "overlay" /\ panel = FALSE /\ companion = FALSE /\ connected = TRUE /\ mode = base
    /\ desired = 1 /\ current = 1 /\ intended = 1
    /\ revision = 0 /\ session = 0 /\ seq = 0 /\ stale = FALSE

\* Recompute the visible mode and the active parking monitor on each display notification.
Refresh ==
    /\ mode' = IF companion' /\ connected' THEN "companion" ELSE IF panel' THEN "panel" ELSE base'
    /\ current' = IF connected' THEN desired' ELSE 1

Change ==
    /\ \/ /\ base' = IF base = "peek" THEN "overlay" ELSE "peek"
          /\ UNCHANGED <<panel, companion, connected>>
       \/ /\ panel' = ~panel /\ UNCHANGED <<base, companion, connected>>
       \/ /\ companion' = ~companion /\ UNCHANGED <<base, panel, connected>>
       \/ /\ connected' = ~connected /\ UNCHANGED <<base, panel, companion>>
    /\ UNCHANGED <<desired, intended, clock, stale>>
    /\ Refresh

\* A reset invalidates pending messages even if the renderer stays alive.
Reset ==
    /\ revision = 0 /\ revision' = 1 /\ desired' = 1 /\ intended' = 1
    /\ UNCHANGED <<view, session, seq, stale>>
    /\ Refresh

Restart ==
    /\ session = 0 /\ session' = 1 /\ seq' = 0
    /\ UNCHANGED <<view, mode, revision, desired, current, intended, stale>>

\* Only an intentional, current drag can replace the saved destination during fallback.
Deliver ==
    /\ mode = "peek"
    /\ \E r \in 0..revision, id \in 0..session, n \in 1..2, d \in 1..2:
         /\ d = 1 \/ connected
         /\ LET accept == r = revision /\ id = session /\ n > seq
                old == r < revision \/ id < session \/ n <= seq
            IN /\ desired' = IF accept THEN d ELSE desired
               /\ seq' = IF accept THEN n ELSE seq
               /\ intended' = IF old THEN intended ELSE d
               /\ stale' = (old /\ accept)
    /\ UNCHANGED <<view, revision, session>>
    /\ Refresh

Next == Change \/ Reset \/ Restart \/ Deliver
Spec == Init /\ [][Next]_vars

Priority == CASE companion /\ connected -> mode = "companion"
              [] ~(companion /\ connected) /\ panel -> mode = "panel"
              [] OTHER -> mode = base
ParkedDisplay == desired = intended /\ current = (IF intended = 2 /\ ~connected THEN 1 ELSE intended)
FreshDrag == ~stale
=============================================================================
