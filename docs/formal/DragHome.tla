---------------------------- MODULE DragHome ----------------------------
(* Spatial drag-to-switch desktop Overlay tether settle and display changes (Linux & macOS).
   Desktop 4-second auto-return timers are gone: releasing inside Overlay tether starts a direct
   150 ms interruptible settle back to home; releasing outside tether commits Peek Mode permanently.
   Pending settle completions can survive cancellation and race a newer drag.
   Run everystate docs/formal/DragHome.tla. Without CheckSettle a stale settle completion can snap a new drag home. *)
EXTENDS Naturals

CONSTANTS MaxDrags, CheckSettle
Displays == {1, 2}
Width(d) == IF d = 1 THEN 4 ELSE 2
Height(d) == IF d = 1 THEN 3 ELSE 2
Home(d) == <<Width(d) \div 2, Height(d) - 1>>
Clamp(a, size) == IF a >= size THEN size - 1 ELSE a

VARIABLES screens, display, frame, state, generation, settles, settling, pin, mode
vars == <<screens, display, frame, state, generation, settles, settling, pin, mode>>

TypeOK ==
    /\ screens \subseteq Displays /\ display \in Displays /\ frame \in (0..4) \X (0..3)
    /\ mode \in {"overlay", "peek"} /\ state \in {"home", "tether", "free", "settling", "docked", "parked"}
    /\ generation \in 0..MaxDrags /\ settles \subseteq 1..MaxDrags /\ settling \in 0..MaxDrags /\ pin \in 0..2

Init ==
    /\ screens = Displays /\ display \in screens /\ frame = Home(display) /\ state = "home" /\ mode = "overlay"
    /\ generation = 0 /\ settles = {} /\ settling = 0 /\ pin = 0

\* Starting a drag interrupts any active tether settle and invalidates prior settle callbacks.
Drag ==
    /\ state \in {"home", "settling", "parked"} /\ generation < MaxDrags
    /\ state' = (IF mode = "peek" THEN "free" ELSE "tether")
    /\ generation' = generation + 1 /\ settling' = 0
    /\ \E x \in {0, 2, 4}, y \in {0, 1, 3}: frame' = <<Clamp(x, Width(display)), Clamp(y, Height(display))>>
    /\ UNCHANGED <<screens, display, settles, pin, mode>>

\* Breaking free from Overlay tether enters free Peek drag (no desktop return timer).
BreakFree ==
    /\ state = "tether"
    /\ state' = "free"
    /\ UNCHANGED <<screens, display, frame, generation, settles, settling, pin, mode>>

\* Release inside tether starts a 150 ms interruptible settle; release in free commits Peek permanently.
Release ==
    /\ state \in {"tether", "free"}
    /\ IF state = "tether"
       THEN state' = "settling" /\ settling' = generation /\ settles' = settles \cup {generation} /\ UNCHANGED mode
       ELSE state' = "parked" /\ mode' = "peek" /\ settling' = 0 /\ UNCHANGED settles
    /\ UNCHANGED <<screens, display, frame, generation, pin>>

\* A settle completion callback arrives (possibly stale after a newer drag interrupted it).
SettleDone ==
    /\ \E g \in settles:
         /\ settles' = settles \ {g}
         /\ IF ~CheckSettle \/ (state = "settling" /\ settling = g /\ generation = g)
            THEN state' = "home" /\ frame' = Home(display) /\ settling' = 0
            ELSE UNCHANGED <<state, frame, settling>>
    /\ UNCHANGED <<screens, display, generation, pin, mode>>

\* Focus follows another display at rest, or the owner closes the Panel dock.
GoHome(d) == state' = (IF mode = "peek" THEN "parked" ELSE "home") /\ display' = d /\ frame' = Home(d) /\ settling' = 0 /\ pin' = 0
Undock == state = "docked" /\ GoHome(display) /\ UNCHANGED <<screens, generation, settles, mode>>
Follow == state = "home" /\ (\E d \in screens: GoHome(d)) /\ UNCHANGED <<screens, generation, settles, mode>>

\* Panel dock cancels motion and pins the frame to the selected display.
Dock ==
    /\ display' \in screens /\ pin' = display' /\ state' = "docked" /\ settling' = 0
    /\ frame' = <<Width(display') - 1, 0>>
    /\ UNCHANGED <<screens, generation, settles, mode>>

\* Losing the current display cancels motion and restores a valid home on the survivor.
Lose ==
    /\ screens = Displays /\ \E d \in screens:
         /\ screens' = {d}
         /\ IF d # display THEN GoHome(d) ELSE UNCHANGED <<state, display, frame, settling, pin>>
    /\ UNCHANGED <<generation, settles, mode>>

\* A base-mode change cancels motion and leaves a dock pinned until the owner closes it.
Switch ==
    /\ mode' = IF mode = "peek" THEN "overlay" ELSE "peek"
    /\ settling' = 0
    /\ IF state = "docked" THEN UNCHANGED <<state, frame>>
       ELSE IF mode' = "peek" THEN state' = "parked" /\ UNCHANGED frame
            ELSE state' = "home" /\ frame' = Home(display)
    /\ UNCHANGED <<screens, display, generation, settles, pin>>

Next == Switch \/ Drag \/ BreakFree \/ Release \/ SettleDone \/ Undock \/ Follow \/ Dock \/ Lose
Spec == Init /\ [][Next]_vars

CurrentSettle == state = "settling" => (settling = generation /\ generation \in settles /\ mode = "overlay")
Parked == /\ mode = "peek" => state \in {"parked", "free", "docked"} /\ settling = 0
          /\ state = "parked" => mode = "peek" /\ settling = 0
OnScreen == display \in screens /\ frame[1] < Width(display) /\ frame[2] < Height(display)
Pinned == pin # 0 => state = "docked" /\ display = pin /\ frame = <<Width(pin) - 1, 0>>
=============================================================================
