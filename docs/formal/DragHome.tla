---------------------------- MODULE DragHome ----------------------------
(* macos/RookHelper/main.m, cancelMotion, panelFrameOn, drag, drag_end and screensChanged.
   Two unequal displays and a unit frame. Pending callbacks can survive cancellation and race another drag.
   Run everystate docs/formal/DragHome.tla. Without CheckTimer a previous drag can start the next return. *)
EXTENDS Naturals

CONSTANTS MaxDrags, CheckTimer
Displays == {1, 2}
Width(d) == IF d = 1 THEN 4 ELSE 2
Height(d) == IF d = 1 THEN 3 ELSE 2
Home(d) == <<Width(d) \div 2, Height(d) - 1>>
Clamp(a, size) == IF a >= size THEN size - 1 ELSE a

VARIABLES screens, display, frame, state, generation, timers, returning, pin
vars == <<screens, display, frame, state, generation, timers, returning, pin>>

TypeOK ==
    /\ screens \subseteq Displays /\ display \in Displays /\ frame \in (0..4) \X (0..3)
    /\ state \in {"home", "dragging", "away", "returning", "docked"}
    /\ generation \in 0..MaxDrags /\ timers \subseteq 1..MaxDrags /\ returning \in 0..MaxDrags /\ pin \in 0..2

Init ==
    /\ screens = Displays /\ display \in screens /\ frame = Home(display) /\ state = "home"
    /\ generation = 0 /\ timers = {} /\ returning = 0 /\ pin = 0

\* Starting a drag invalidates the previous timer and cancels an active return.
Drag ==
    /\ state # "docked" /\ generation < MaxDrags
    /\ state' = "dragging" /\ generation' = generation + 1 /\ returning' = 0
    /\ \E x \in {0, 2, 4}, y \in {0, 1, 3}: frame' = <<Clamp(x, Width(display)), Clamp(y, Height(display))>>
    /\ UNCHANGED <<screens, display, timers, pin>>

Release ==
    /\ state = "dragging" /\ state' = "away" /\ timers' = timers \cup {generation}
    /\ UNCHANGED <<screens, display, frame, generation, returning, pin>>

\* A delayed returnTimer callback can arrive even while the next drag is away.
Fire ==
    /\ \E g \in timers:
         /\ timers' = timers \ {g}
         /\ IF state = "away" /\ (~CheckTimer \/ generation = g)
            THEN state' = "returning" /\ returning' = g
            ELSE UNCHANGED <<state, returning>>
    /\ UNCHANGED <<screens, display, frame, generation, pin>>

\* The return animation finishes, focus follows another display, or the owner closes the dock.
GoHome(d) == state' = "home" /\ display' = d /\ frame' = Home(d) /\ returning' = 0 /\ pin' = 0
Land == state \in {"returning", "docked"} /\ GoHome(display) /\ UNCHANGED <<screens, generation, timers>>
Follow == state = "home" /\ (\E d \in screens: GoHome(d)) /\ UNCHANGED <<screens, generation, timers>>

\* applyDock cancels motion and pins the frame to the selected display.
Dock ==
    /\ display' \in screens /\ pin' = display' /\ state' = "docked" /\ returning' = 0
    /\ frame' = <<Width(display') - 1, 0>>
    /\ UNCHANGED <<screens, generation, timers>>

\* Losing the current display cancels motion and restores a valid home on the survivor.
Lose ==
    /\ screens = Displays /\ \E d \in screens:
         /\ screens' = {d}
         /\ IF d # display THEN GoHome(d) ELSE UNCHANGED <<state, display, frame, returning, pin>>
    /\ UNCHANGED <<generation, timers>>

Next == Drag \/ Release \/ Fire \/ Land \/ Follow \/ Dock \/ Lose
Spec == Init /\ [][Next]_vars

CurrentTimer == /\ state = "returning" => returning = generation
                /\ state = "away" => generation \in timers
OnScreen == display \in screens /\ frame[1] < Width(display) /\ frame[2] < Height(display)
Pinned == pin # 0 => state = "docked" /\ display = pin /\ frame = <<Width(pin) - 1, 0>>
=============================================================================
