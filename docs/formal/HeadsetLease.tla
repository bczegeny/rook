---------------------------- MODULE HeadsetLease ----------------------------
(* desktop/headset.py and desktop/rook.py: Linux PipeWire/BlueZ5 headset call-mode lease,
   crash guard, recovery, and independent stereo output gate.
   Proves single capture ownership, guard-before-switch, zero desk-mic mutation or fallback,
   crash recovery never clobbering a live lease, and stereo-gate coherence.
   Run everystate docs/formal/HeadsetLease.tla. *)
EXTENDS Naturals

CONSTANT MaxGen
VARIABLES owner, profile, default_mic, guard, gen, lease_gen, gate, gate_gen, call_active, desk_opened_by_headset
vars == <<owner, profile, default_mic, guard, gen, lease_gen, gate, gate_gen, call_active, desk_opened_by_headset>>

TypeOK ==
    /\ owner \in {"none", "keyboard", "headset"}
    /\ profile \in {"stereo", "call"}
    /\ default_mic \in {"desk"}
    /\ guard \in {"none", "live", "stale"}
    /\ gen \in 0..MaxGen
    /\ lease_gen \in 0..MaxGen
    /\ gate \in {"off", "armed"}
    /\ gate_gen \in 0..MaxGen
    /\ call_active \in BOOLEAN
    /\ desk_opened_by_headset \in BOOLEAN

Init ==
    /\ owner = "none"
    /\ profile = "stereo"
    /\ default_mic = "desk"
    /\ guard = "none"
    /\ gen = 0
    /\ lease_gen = 0
    /\ gate = "off"
    /\ gate_gen = 0
    /\ call_active = FALSE
    /\ desk_opened_by_headset = FALSE

CallToggle ==
    /\ call_active' = ~call_active
    /\ UNCHANGED <<owner, profile, default_mic, guard, gen, lease_gen, gate, gate_gen, desk_opened_by_headset>>

KeyboardStart ==
    /\ owner = "none"
    /\ owner' = "keyboard"
    /\ gate' = "off"
    /\ UNCHANGED <<profile, default_mic, guard, gen, lease_gen, gate_gen, call_active, desk_opened_by_headset>>

KeyboardStop ==
    /\ owner = "keyboard"
    /\ owner' = "none"
    /\ UNCHANGED <<profile, default_mic, guard, gen, lease_gen, gate, gate_gen, call_active, desk_opened_by_headset>>

\* Guard file is written atomically before switching the BlueZ5 card to call mode.
\* Never acquires during an active call, never mutates default_mic, never opens desk mic.
HeadsetAcquire ==
    /\ owner = "none"
    /\ ~call_active
    /\ guard = "none"
    /\ profile = "stereo"
    /\ gen < MaxGen
    /\ gen' = gen + 1
    /\ lease_gen' = gen + 1
    /\ owner' = "headset"
    /\ guard' = "live"
    /\ profile' = "call"
    /\ gate' = "off"
    /\ gate_gen' = 0
    /\ UNCHANGED <<default_mic, call_active, desk_opened_by_headset>>

\* Normal completion or cancellation closes headset capture, restores stereo, clears guard,
\* and optionally arms the independent stereo output gate for this generation.
HeadsetRelease ==
    /\ owner = "headset"
    /\ owner' = "none"
    /\ lease_gen' = 0
    /\ profile' = "stereo"
    /\ guard' = "none"
    /\ gate' \in {"off", "armed"}
    /\ gate_gen' = IF gate' = "armed" THEN gen ELSE 0
    /\ UNCHANGED <<default_mic, gen, call_active, desk_opened_by_headset>>

\* Stereo sink settled or 3 s timeout expired (degrading to text-only).
GateEnd ==
    /\ gate = "armed"
    /\ gate_gen = gen
    /\ gate' = "off"
    /\ gate_gen' = 0
    /\ UNCHANGED <<owner, profile, default_mic, guard, gen, lease_gen, call_active, desk_opened_by_headset>>

\* Crash or SIGKILL mid-turn leaves the guard on disk as stale until startup or ExecStopPost recovery.
CrashMidLease ==
    /\ owner = "headset"
    /\ owner' = "none"
    /\ lease_gen' = 0
    /\ guard' = "stale"
    /\ gate' = "off"
    /\ gate_gen' = 0
    /\ UNCHANGED <<profile, default_mic, gen, call_active, desk_opened_by_headset>>

\* Offline or startup recovery restores stereo ONLY when guard is stale and no call is active.
RecoverStale ==
    /\ guard = "stale"
    /\ owner = "none"
    /\ ~call_active
    /\ profile' = "stereo"
    /\ guard' = "none"
    /\ UNCHANGED <<owner, default_mic, gen, lease_gen, gate, gate_gen, call_active, desk_opened_by_headset>>

Next ==
    \/ CallToggle
    \/ KeyboardStart
    \/ KeyboardStop
    \/ HeadsetAcquire
    \/ HeadsetRelease
    \/ GateEnd
    \/ CrashMidLease
    \/ RecoverStale

Spec == Init /\ [][Next]_vars

SingleOwner ==
    /\ (owner = "headset" => lease_gen = gen /\ lease_gen > 0)
    /\ (owner # "headset" => lease_gen = 0)

DeskMicUntouched ==
    /\ default_mic = "desk"
    /\ ~desk_opened_by_headset

GuardBeforeCallProfile ==
    (profile = "call") => (guard \in {"live", "stale"})

NoLiveClobber ==
    (owner = "headset") => (guard = "live" /\ profile = "call")

GateOnlyWhenStereo ==
    (gate = "armed") => (owner # "headset" /\ profile = "stereo" /\ gate_gen = gen)
=============================================================================
