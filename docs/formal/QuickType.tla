----------------------------- MODULE QuickType -----------------------------
(* relay.py set quick_key, renderer registration and the Quick-Type focus contract.
   One default chord, one replacement and off. The OS can permit an override,
   refuse registration or deny focus. A draft represents any unsent text. *)
Keys == {"default", "other", "off"}
VARIABLES configured, armed, pending, confirmed, modal, visible, focus, draft, unsent, outside
binding == <<configured, armed, pending, confirmed>>
ui == <<modal, visible, focus, draft, unsent, outside>>
vars == <<binding, ui>>

TypeOK ==
    /\ configured \in Keys /\ armed \in Keys /\ confirmed \in Keys /\ pending \in Keys \cup {"none"}
    /\ modal \in {"none", "permission", "viewer"} /\ visible \in BOOLEAN
    /\ focus \in {"app", "composer", "clicked", "modal"}
    /\ draft \in BOOLEAN /\ unsent \in BOOLEAN /\ outside \in BOOLEAN

Init ==
    /\ configured = "default" /\ confirmed = "default" /\ armed \in {"off", "default"} /\ pending = "none"
    /\ modal = "none" /\ visible = FALSE /\ focus = "app" /\ draft = FALSE /\ unsent = FALSE /\ outside = FALSE

\* The old setting and binding survive until the renderer acknowledges the request.
Request ==
    /\ pending = "none" /\ pending' \in Keys
    /\ UNCHANGED <<configured, armed, confirmed, ui>>
Register ==
    /\ pending # "none" /\ pending' = "none"
    /\ \E result \in {"free", "override", "refused", "timeout"}:
         /\ confirmed' = IF result \in {"refused", "timeout"} THEN confirmed ELSE pending
         /\ IF result \in {"free", "override"}
            THEN armed' = pending /\ configured' = armed'
            ELSE UNCHANGED <<configured, armed>>
    /\ UNCHANGED ui

\* A repeat toggles the composer closed. A denied activation leaves focus alone.
Press ==
    /\ armed # "off" /\ modal = "none"
    /\ IF visible THEN visible' = FALSE /\ focus' = "app" /\ outside' = FALSE
       ELSE \/ /\ visible' = TRUE /\ focus' = "composer" /\ outside' = FALSE
            \/ UNCHANGED <<visible, focus, outside>>
    /\ UNCHANGED <<binding, modal, draft, unsent>>

\* Permission and viewer surfaces preempt the composer. Dismissal does not reopen it.
Modal ==
    /\ modal' \in {"permission", "viewer", "none"} /\ modal' # modal
    /\ visible' = FALSE /\ focus' = IF modal' = "none" THEN "app" ELSE "modal"
    /\ outside' = FALSE /\ UNCHANGED <<binding, draft, unsent>>

Type ==
    /\ visible /\ draft' = TRUE /\ unsent' = TRUE
    /\ UNCHANGED <<binding, modal, visible, focus, outside>>
Close ==
    /\ visible /\ visible' = FALSE
    /\ \E reason \in {"send", "escape", "outside"}:
         /\ outside' = (reason = "outside")
         /\ focus' = IF outside' THEN "clicked" ELSE "app"
         /\ draft' = IF reason = "send" THEN FALSE ELSE draft
         /\ unsent' = (unsent /\ reason # "send")
    /\ UNCHANGED <<binding, modal>>

Next == Request \/ Register \/ Press \/ Modal \/ Type \/ Close
Spec == Init /\ [][Next]_vars

Binding == configured = confirmed /\ (armed = configured \/ (armed = "off" /\ configured = "default"))
Priority == modal # "none" => ~visible /\ focus = "modal"
Focus == visible = (focus = "composer") /\ (modal = "none" /\ ~visible /\ ~outside => focus = "app")
DraftKept == unsent => draft
NoReclaim == outside => focus = "clicked"
=============================================================================
