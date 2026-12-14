---------------------------- MODULE PanelDock ----------------------------
(* desktop/rook.py, panel_request and read_mac_helper, with RookHelper's applyDock and screensChanged.
   A request can time out and leave a delayed panel_applied reply. Each command gets one revision.
   Display loss includes delivery of the helper's close for the lost screen. One demo represents all previews.
   Run everystate docs/formal/PanelDock.tla. Without CheckRevision a stale reply can change the panel. *)
EXTENDS Naturals

CONSTANTS MaxRevision, CheckRevision
Displays == {1, 2}
Modes == {"live", "demo"}
Commands == {"open", "close", "toggle", "demo"}

VARIABLES screens, revision, replies, pin, mode, poller, stale
vars == <<screens, revision, replies, pin, mode, poller, stale>>
panel == <<pin, mode, poller>>

TypeOK ==
    /\ screens \subseteq Displays /\ revision \in 0..MaxRevision
    /\ replies \subseteq [rev : 1..MaxRevision, display : 0..2, demo : Modes]
    /\ pin \in 0..2 /\ mode \in Modes /\ poller \in BOOLEAN /\ stale \in BOOLEAN

Init ==
    /\ screens = Displays /\ revision = 0 /\ replies = {}
    /\ pin = 0 /\ mode = "live" /\ poller = FALSE /\ stale = FALSE

\* panel_request resolves toggle against the last acknowledged state. A timeout permits another command.
Command ==
    /\ revision < MaxRevision /\ revision' = revision + 1
    /\ \E action \in Commands, screen \in screens, preview \in Modes:
         LET open == action = "open" \/ (action = "toggle" /\ pin = 0)
                     \/ (action = "demo" /\ (pin # 0 \/ preview # "live"))
             target == IF open THEN screen ELSE 0
             demo == IF ~open THEN "live" ELSE IF action = "demo" THEN preview ELSE mode
         IN replies' = replies \cup {[rev |-> revision', display |-> target, demo |-> demo]}
    /\ UNCHANGED <<screens, panel, stale>>

\* panel_docked updates the feed poller. A missing display produces a closed, live reply.
Apply(d, preview) ==
    /\ pin' = IF d \in screens THEN d ELSE 0
    /\ mode' = IF pin' = 0 THEN "live" ELSE preview
    /\ poller' = (pin' # 0)

\* read_mac_helper can receive an earlier panel_applied after another request.
Ack ==
    /\ \E r \in replies:
         /\ replies' = replies \ {r}
         /\ IF CheckRevision /\ r.rev # revision THEN UNCHANGED panel ELSE Apply(r.display, r.demo)
         /\ stale' = (stale \/ (r.rev < revision /\ panel' # panel))
    /\ UNCHANGED <<screens, revision>>

\* screensChanged closes a pinned panel when its monitor disappears, even if it showed a demo.
Lose ==
    /\ screens = Displays /\ \E d \in screens:
         /\ screens' = screens \ {d}
         /\ IF pin = d THEN Apply(0, "live") ELSE UNCHANGED panel
    /\ UNCHANGED <<revision, replies, stale>>

Next == Command \/ Ack \/ Lose
Spec == Init /\ [][Next]_vars

IgnoreStale == ~stale
ClosedIsLive == pin = 0 => mode = "live" /\ ~poller
FeedFollowsPanel == poller = (pin # 0)
ValidDisplay == pin = 0 \/ pin \in screens
=============================================================================
