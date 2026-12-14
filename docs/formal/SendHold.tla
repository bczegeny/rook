---------------------------- MODULE SendHold ----------------------------
(* The activity stream and flights share one form in the particle engine. A new fan may overlap the previous
   bang. Only eligible tools replace the pending activity. Run everystate docs/formal/SendHold.tla.
   Without GuardActivity an activity arriving during the fan can replace the send. *)
VARIABLES fan, bang, latest, form, pending
CONSTANT GuardActivity
vars == <<fan, bang, latest, form, pending>>
Tools == {"loop", "read", "write"}
Held == fan \/ bang

TypeOK ==
    /\ fan \in BOOLEAN /\ bang \in BOOLEAN /\ latest \in Tools
    /\ form \in Tools \cup {"send_genesis", "breath"} /\ pending \in BOOLEAN

Init ==
    /\ fan = FALSE /\ bang = FALSE /\ latest = "loop" /\ form = "loop" /\ pending = FALSE

\* Activity selection records the tool even while a send owns the form.
Activity ==
    /\ latest' \in Tools
    /\ form' = IF Held /\ GuardActivity THEN form ELSE latest'
    /\ UNCHANGED <<fan, bang, pending>>

\* The flights writer raises or lowers either hold, including a bang that outlasts its fan.
Flights ==
    /\ fan' \in BOOLEAN /\ bang' \in BOOLEAN /\ <<fan', bang'>> # <<fan, bang>>
    /\ form' = IF bang' THEN "send_genesis" ELSE IF fan' THEN "breath" ELSE form
    /\ pending' = ~(fan' \/ bang')
    /\ UNCHANGED latest

\* The engine's next frame selects the latest eligible tool on release.
Frame ==
    /\ form' = IF Held THEN form ELSE latest
    /\ pending' = FALSE /\ UNCHANGED <<fan, bang, latest>>

Next == Activity \/ Flights \/ Frame
Spec == Init /\ [][Next]_vars /\ WF_vars(Frame)

SendWins == Held => form \in {"send_genesis", "breath"}
Restored == ~Held /\ ~pending => form = latest
NextFrame == pending ~> ~pending
=============================================================================
