---------------------------- MODULE SpatialModes ----------------------------
(* Unified spatial drag-to-switch protocol between renderer (Linux GTK / macOS RookHelper+JS)
   and core (desktop/rook.py): correlated mode_commit / mode_result, monotonic mode_revision,
   atomic Panel detach, Companion Screen actual-connectivity priority, serialized 60 Hz JS tick/drop,
   and clean keyboard / grab / indicator cleanup with zero desktop auto-return timers. *)
EXTENDS Naturals

CONSTANTS MaxRev, MaxGen
Monitors == {1, 2}
Sides == {"left", "right"}
BaseModes == {"overlay", "peek"}

VARIABLES
  \* Core authoritative state
  base, panel, panelSide, panelMon, companionActual, modeRev, acceptedGen,
  \* Renderer state
  session, rrev, rgen, phase, origin, zone, grab, indicator, kbd, inFlightJs, draft,
  \* Pending wire messages (bounded to at most one in-flight commit and one in-flight result)
  pendingCommit, pendingResult,
  \* History witnesses
  sawSingleDragPanelToOverlay

vars == <<base, panel, panelSide, panelMon, companionActual, modeRev, acceptedGen,
          session, rrev, rgen, phase, origin, zone, grab, indicator, kbd, inFlightJs, draft,
          pendingCommit, pendingResult, sawSingleDragPanelToOverlay>>

NoMsg == [kind |-> "none"]

TypeOK ==
    /\ base \in BaseModes
    /\ panel \in BOOLEAN
    /\ panelSide \in Sides
    /\ panelMon \in Monitors
    /\ companionActual \in BOOLEAN
    /\ modeRev \in 0..MaxRev
    /\ acceptedGen \in 0..MaxGen
    /\ session \in {1, 2}
    /\ rrev \in 0..MaxRev
    /\ rgen \in 0..MaxGen
    /\ phase \in {"idle", "tether", "free", "settling", "finishing"}
    /\ origin \in {"none", "overlay", "peek", "panel"}
    /\ zone \in {"none", "dock", "left", "right"}
    /\ grab \in BOOLEAN
    /\ indicator \in {"none", "dock", "left", "right"}
    /\ kbd \in {"none", "rail", "quick"}
    /\ inFlightJs \in 0..MaxGen
    /\ draft \in BOOLEAN
    /\ sawSingleDragPanelToOverlay \in BOOLEAN

Init ==
    /\ base = "overlay" /\ panel = FALSE /\ panelSide = "right" /\ panelMon = 1
    /\ companionActual = FALSE /\ modeRev = 0 /\ acceptedGen = 0
    /\ session = 1 /\ rrev = 0 /\ rgen = 0 /\ phase = "idle" /\ origin = "none"
    /\ zone = "none" /\ grab = FALSE /\ indicator = "none" /\ kbd = "none"
    /\ inFlightJs = 0 /\ draft = FALSE
    /\ pendingCommit = NoMsg /\ pendingResult = NoMsg
    /\ sawSingleDragPanelToOverlay = FALSE

\* User types a draft in Quick-Type or Panel compose box.
ToggleDraft ==
    /\ phase = "idle"
    /\ draft' = ~draft
    /\ kbd' = IF draft' THEN (IF panel THEN "rail" ELSE "quick") ELSE "none"
    /\ UNCHANGED <<base, panel, panelSide, panelMon, companionActual, modeRev, acceptedGen,
                   session, rrev, rgen, phase, origin, zone, grab, indicator, inFlightJs,
                   pendingCommit, pendingResult, sawSingleDragPanelToOverlay>>

\* Press begins a spatial drag from current visual mode (cannot start when companion is connected).
Press ==
    /\ phase \in {"idle", "settling"} /\ rgen < MaxGen /\ ~companionActual /\ pendingCommit = NoMsg
    /\ LET curOrigin == IF panel THEN "panel" ELSE base IN
       /\ origin' = curOrigin
       /\ phase' = IF curOrigin = "peek" THEN "free" ELSE "tether"
       /\ rgen' = rgen + 1
       /\ grab' = TRUE
       /\ zone' = "none"
       /\ indicator' = IF curOrigin = "overlay" THEN "dock" ELSE "none"
       /\ kbd' = IF curOrigin = "panel" THEN "none" ELSE kbd
       /\ inFlightJs' = 0
    /\ UNCHANGED <<base, panel, panelSide, panelMon, companionActual, modeRev, acceptedGen,
                   session, rrev, draft, pendingCommit, pendingResult, sawSingleDragPanelToOverlay>>

\* Pull breaks tether into free Peek drag (for Panel, clears rail keyboard immediately).
Pull ==
    /\ phase = "tether"
    /\ phase' = "free"
    /\ indicator' = "none"
    /\ kbd' = IF origin = "panel" THEN "none" ELSE kbd
    /\ UNCHANGED <<base, panel, panelSide, panelMon, companionActual, modeRev, acceptedGen,
                   session, rrev, rgen, origin, zone, grab, inFlightJs, draft,
                   pendingCommit, pendingResult, sawSingleDragPanelToOverlay>>

\* Serialized 60 Hz JS tick: at most one in-flight call stamped with current rgen.
TickSent ==
    /\ phase = "free" /\ inFlightJs = 0
    /\ inFlightJs' = rgen
    /\ UNCHANGED <<base, panel, panelSide, panelMon, companionActual, modeRev, acceptedGen,
                   session, rrev, rgen, phase, origin, zone, grab, indicator, kbd, draft,
                   pendingCommit, pendingResult, sawSingleDragPanelToOverlay>>

\* Stale tick callbacks (inFlightJs # rgen) are ignored; live ticks update zone & indicator.
TickReturn ==
    /\ inFlightJs > 0
    /\ inFlightJs' = 0
    /\ IF phase = "free" /\ inFlightJs = rgen
       THEN \E z \in {"none", "dock", "left", "right"}:
              zone' = z /\ indicator' = z
       ELSE UNCHANGED <<zone, indicator>>
    /\ UNCHANGED <<base, panel, panelSide, panelMon, companionActual, modeRev, acceptedGen,
                   session, rrev, rgen, phase, origin, grab, kbd, draft,
                   pendingCommit, pendingResult, sawSingleDragPanelToOverlay>>

\* Release inside tether settles locally (150 ms) with zero core commit; release in free emits ONE correlated commit.
Release ==
    /\ phase \in {"tether", "free"} /\ grab
    /\ IF phase = "tether" THEN
         /\ phase' = "settling" /\ grab' = FALSE /\ indicator' = "none" /\ zone' = "none"
         /\ inFlightJs' = 0
         /\ UNCHANGED <<pendingCommit, sawSingleDragPanelToOverlay>>
       ELSE
         /\ phase' = "idle" /\ grab' = FALSE /\ indicator' = "none" /\ zone' = "none"
         /\ inFlightJs' = 0
         /\ \E m \in Monitors:
              LET targetMode == IF zone = "dock" THEN "overlay"
                                ELSE IF zone \in Sides THEN "panel"
                                ELSE "peek"
                  targetSide == IF zone \in Sides THEN zone ELSE panelSide
              IN
              /\ pendingCommit' = [kind |-> "commit", session |-> session, rev |-> rrev, gen |-> rgen,
                                   origin |-> origin, mode |-> targetMode, mon |-> m, side |-> targetSide]
              /\ sawSingleDragPanelToOverlay' = (sawSingleDragPanelToOverlay \/ (origin = "panel" /\ targetMode = "overlay"))
    /\ origin' = "none"
    /\ UNCHANGED <<base, panel, panelSide, panelMon, companionActual, modeRev, acceptedGen,
                   session, rrev, rgen, kbd, draft, pendingResult>>

SettleFinish ==
    /\ phase = "settling"
    /\ phase' = "idle"
    /\ UNCHANGED <<base, panel, panelSide, panelMon, companionActual, modeRev, acceptedGen,
                   session, rrev, rgen, origin, zone, grab, indicator, kbd, inFlightJs, draft,
                   pendingCommit, pendingResult, sawSingleDragPanelToOverlay>>

\* Cancel (Escape / right-click / hotplug) clears grab, indicator, and in-flight JS with zero core mutation.
Cancel ==
    /\ phase \in {"tether", "free", "settling"}
    /\ phase' = "idle" /\ origin' = "none" /\ zone' = "none" /\ grab' = FALSE /\ indicator' = "none"
    /\ inFlightJs' = 0
    /\ UNCHANGED <<base, panel, panelSide, panelMon, companionActual, modeRev, acceptedGen,
                   session, rrev, rgen, kbd, draft, pendingCommit, pendingResult, sawSingleDragPanelToOverlay>>

\* Core delivers mode_commit: accepts only matching session, current modeRev, and no active Companion Screen.
DeliverCommit ==
    /\ pendingCommit.kind = "commit" /\ pendingResult = NoMsg
    /\ pendingCommit' = NoMsg
    /\ IF pendingCommit.session = session /\ pendingCommit.rev = modeRev /\ ~companionActual /\ modeRev < MaxRev THEN
         /\ modeRev' = modeRev + 1
         /\ acceptedGen' = pendingCommit.gen
         /\ IF pendingCommit.mode = "panel" THEN
              /\ panel' = TRUE /\ panelSide' = pendingCommit.side /\ panelMon' = pendingCommit.mon
              /\ UNCHANGED base
            ELSE
              /\ panel' = FALSE /\ base' = pendingCommit.mode
              /\ UNCHANGED <<panelSide, panelMon>>
         /\ pendingResult' = [kind |-> "result", session |-> pendingCommit.session, rev |-> modeRev + 1,
                              gen |-> pendingCommit.gen, accepted |-> TRUE]
       ELSE
         /\ pendingResult' = [kind |-> "result", session |-> pendingCommit.session, rev |-> modeRev,
                              gen |-> pendingCommit.gen, accepted |-> FALSE]
         /\ UNCHANGED <<base, panel, panelSide, panelMon, modeRev, acceptedGen>>
    /\ UNCHANGED <<companionActual, session, rrev, rgen, phase, origin, zone, grab, indicator, kbd,
                   inFlightJs, draft, sawSingleDragPanelToOverlay>>

\* Renderer receives correlated mode_result: always advance rrev monotonically for this session;
\* only apply visual rejection rollback when the result matches the latest generation.
DeliverResult ==
    /\ pendingResult.kind = "result"
    /\ pendingResult' = NoMsg
    /\ IF pendingResult.session = session THEN
         /\ rrev' = IF pendingResult.rev > rrev THEN pendingResult.rev ELSE rrev
         /\ IF pendingResult.gen = rgen /\ ~pendingResult.accepted THEN
              phase' = "idle" /\ grab' = FALSE /\ indicator' = "none" /\ zone' = "none" /\ origin' = "none"
            ELSE UNCHANGED <<phase, grab, indicator, zone, origin>>
       ELSE UNCHANGED <<rrev, phase, grab, indicator, zone, origin>>
    /\ UNCHANGED <<base, panel, panelSide, panelMon, companionActual, modeRev, acceptedGen,
                   session, rgen, kbd, inFlightJs, draft, pendingCommit, sawSingleDragPanelToOverlay>>

\* External command (relay.py / voice tool) bumps modeRev and cancels any local drag.
ExternalCommand ==
    /\ modeRev < MaxRev /\ pendingCommit = NoMsg /\ pendingResult = NoMsg
    /\ modeRev' = modeRev + 1 /\ rrev' = modeRev + 1
    /\ \E nextBase \in BaseModes, nextPanel \in BOOLEAN:
         base' = nextBase /\ panel' = nextPanel
    /\ phase' = "idle" /\ origin' = "none" /\ zone' = "none" /\ grab' = FALSE /\ indicator' = "none"
    /\ inFlightJs' = 0
    /\ kbd' = IF kbd = "rail" /\ ~panel' THEN "none" ELSE kbd
    /\ UNCHANGED <<panelSide, panelMon, companionActual, acceptedGen, session, rgen, draft,
                   pendingCommit, pendingResult, sawSingleDragPanelToOverlay>>

\* Companion Screen connects/disconnects (actual connectivity gates commits and cancels drags).
CompanionToggle ==
    /\ modeRev < MaxRev
    /\ companionActual' = ~companionActual
    /\ modeRev' = modeRev + 1 /\ rrev' = modeRev + 1
    /\ IF companionActual' THEN
         phase' = "idle" /\ origin' = "none" /\ zone' = "none" /\ grab' = FALSE /\ indicator' = "none" /\ inFlightJs' = 0
       ELSE UNCHANGED <<phase, origin, zone, grab, indicator, inFlightJs>>
    /\ UNCHANGED <<base, panel, panelSide, panelMon, acceptedGen, session, rgen, kbd, draft,
                   pendingCommit, pendingResult, sawSingleDragPanelToOverlay>>

Next ==
    ToggleDraft \/ Press \/ Pull \/ TickSent \/ TickReturn \/ Release \/ SettleFinish
    \/ Cancel \/ DeliverCommit \/ DeliverResult \/ ExternalCommand \/ CompanionToggle

Fairness == WF_vars(DeliverCommit) /\ WF_vars(DeliverResult) /\ WF_vars(SettleFinish)
Spec == Init /\ [][Next]_vars /\ Fairness

\* Safety invariants
NoGrabLeak == phase = "idle" => (~grab /\ indicator = "none" /\ zone = "none" /\ origin = "none")
NoKeyboardStrand == (phase \in {"tether", "free"} /\ origin = "panel") => kbd # "rail"
CompanionPriority == companionActual => (phase = "idle" /\ ~grab)
RevisionMonotonic == rrev <= modeRev
ModeCoherence == (phase = "idle" /\ pendingCommit = NoMsg /\ pendingResult = NoMsg) => rrev = modeRev
NoLateTick == inFlightJs <= rgen
OneCommit == pendingCommit.kind = "commit" => pendingCommit.gen <= rgen
PanelDetachAtomic == (pendingCommit.kind = "commit" /\ pendingCommit.origin = "panel" /\ pendingCommit.mode # "panel") => ~grab
NoDesktopReturn == phase # "away"
=============================================================================
