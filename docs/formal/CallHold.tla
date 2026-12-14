---------------------------- MODULE CallHold ----------------------------
(* desktop/rook.py, microphone_busy, call_request and delivery. A probe can finish after a settings change.
   A released stream stays free until a probe sees it end or the owner chooses back. Two stream identities
   distinguish an uninterrupted call from its successor. Run everystate docs/formal/CallHold.tla.
   Without Recheck a late probe can restore a disabled hold. *)
EXTENDS Naturals

CONSTANT Recheck
Idle == 3
VARIABLES call_hold, probe, stale, stream, call_release, talking, microphone, held
vars == <<call_hold, probe, stale, stream, call_release, talking, microphone, held>>

TypeOK ==
    /\ call_hold \in {"on", "off"} /\ probe \in 0..Idle /\ stale \in BOOLEAN
    /\ stream \in 0..2 /\ call_release \in 0..2
    /\ talking \in BOOLEAN /\ microphone \in BOOLEAN /\ held \in BOOLEAN

Init ==
    /\ call_hold = "on" /\ probe = Idle /\ stale = FALSE /\ stream = 0 /\ call_release = 0
    /\ talking = FALSE /\ microphone = FALSE /\ held = FALSE

\* A microphone_streams read captures no call (0) or one stream. Its reply may wait.
ProbeStart ==
    /\ call_hold = "on" /\ probe = Idle /\ probe' \in 0..2 /\ stale' = FALSE
    /\ UNCHANGED <<call_hold, stream, call_release, talking, microphone, held>>

\* microphone_busy applies the result under the current policy and retires a missing stream's release.
ProbeEnd ==
    /\ probe # Idle /\ probe' = Idle /\ stale' = FALSE
    /\ stream' = IF Recheck /\ stale THEN 0 ELSE probe
    /\ call_release' = IF call_release = stream' THEN call_release ELSE 0
    /\ microphone' = (stream' # 0 /\ stream' # call_release)
    /\ held' = (talking \/ microphone')
    /\ UNCHANGED <<call_hold, talking>>

\* Changing call_hold clears the cached call and release. The old call_epoch stays stale through a second toggle.
Toggle ==
    /\ call_hold' = IF call_hold = "on" THEN "off" ELSE "on"
    /\ call_release' = 0 /\ stream' = 0 /\ microphone' = FALSE /\ held' = talking
    /\ stale' = (probe # Idle) /\ UNCHANGED <<probe, talking>>

\* call_request muted releases only the current stream. Back restores that hold.
Release ==
    /\ call_hold = "on" /\ stream # 0
    /\ call_release' = IF call_release = 0 THEN stream ELSE 0
    /\ microphone' = (call_release' = 0) /\ held' = (talking \/ microphone')
    /\ UNCHANGED <<call_hold, probe, stale, stream, talking>>

\* The talk key changes an independent reason in delivery.
Talk == talking' = ~talking /\ held' = (talking' \/ microphone)
        /\ UNCHANGED <<call_hold, probe, stale, stream, call_release, microphone>>

Next == ProbeStart \/ ProbeEnd \/ Toggle \/ Release \/ Talk
Spec == Init /\ [][Next]_vars

OffWins == (call_hold = "off" \/ stale) => ~microphone /\ call_release = 0
ReleaseExpires == /\ call_release \in {0, stream}
                  /\ call_hold = "on" => microphone = (stream # 0 /\ call_release = 0)
IndependentHold == held = (talking \/ microphone)
=============================================================================
