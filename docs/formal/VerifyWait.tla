---------------------------- MODULE VerifyWait ----------------------------
(* desktop/onboard.py, verify and verify_command. Check the service, the desktop helper and one independent row.
   Both phases share Limit polling intervals. Readiness may advance between polls or never arrive.
   Run everystate docs/formal/VerifyWait.tla. Without RequireAll an unchecked row can produce a success message. *)
EXTENDS Naturals

CONSTANTS Limit, RequireAll
Rows == {"ok", "fix", "unchecked"}
VARIABLES ready, phase, ticks, service, helper, other, success
vars == <<ready, phase, ticks, service, helper, other, success>>

TypeOK ==
    /\ ready \in {"down", "starting", "inbox_up", "helper_ready"} /\ phase \in {"startup", "helper", "report", "done"}
    /\ ticks \in Nat /\ service \in Rows /\ helper \in Rows /\ other \in Rows /\ success \in BOOLEAN

Init ==
    /\ ready = "down" /\ phase = "startup" /\ ticks = 0
    /\ service = "unchecked" /\ helper = "unchecked" /\ other \in Rows /\ success = FALSE

\* The service starts, answers on the inbox, then hears from the helper.
Advance ==
    /\ phase \in {"startup", "helper"} /\ ready # "helper_ready"
    /\ ready' = CASE ready = "down" -> "starting" [] ready = "starting" -> "inbox_up" [] OTHER -> "helper_ready"
    /\ UNCHANGED <<phase, ticks, service, helper, other, success>>

InboxUp == ready \in {"inbox_up", "helper_ready"}
Available == IF phase = "startup" THEN InboxUp ELSE ready = "helper_ready"

\* startup_probes spends the remaining budget on the helper once the inbox responds.
Poll ==
    /\ phase \in {"startup", "helper"}
    /\ IF ~Available /\ ticks < Limit
       THEN /\ ticks' = ticks + 1 /\ UNCHANGED <<phase, service, helper>>
       ELSE /\ phase' = IF phase = "startup" /\ InboxUp THEN "helper" ELSE "report"
            /\ UNCHANGED ticks
            /\ service' = IF InboxUp THEN "ok" ELSE "fix"
            /\ helper' = IF phase' = "helper" THEN "unchecked" ELSE IF ready = "helper_ready" THEN "ok" ELSE "fix"
    /\ UNCHANGED <<ready, other, success>>

\* verify_command decides whether to print "Every checked piece works."
Report ==
    /\ phase = "report" /\ phase' = "done"
    /\ success' = ("fix" \notin {service, helper, other} /\ (RequireAll => "unchecked" \notin {service, helper, other}))
    /\ UNCHANGED <<ready, ticks, service, helper, other>>

Next == Advance \/ Poll \/ Report
Spec == Init /\ [][Next]_vars /\ WF_vars(Poll) /\ WF_vars(Report)

Bounded == ticks <= Limit
Readiness == phase \in {"report", "done"} =>
             /\ service = (IF InboxUp THEN "ok" ELSE "fix")
             /\ helper = (IF ready = "helper_ready" THEN "ok" ELSE "fix")
HonestReport == success => service = "ok" /\ helper = "ok" /\ other = "ok"
Terminates == <>(phase = "done")
=============================================================================
