---------------------------- MODULE T3Pair ----------------------------
(* Two relay.py t3-pair attempts, with a rehearsal or a live apply. The user can replace the clipboard
   before cleanup. Model the credential as a token and the clipboard comparison and clear as one operation.
   Run everystate docs/formal/T3Pair.tla. Without Compare the cleanup can erase a later copy. *)
EXTENDS Naturals

CONSTANT Compare
States == {"absent", "stopped", "unregistered", "needs_auth", "paired"}
Jobs == {"starter", "builder", "research"}
VARIABLES t3, rehearsal, attempts, configured, minted, reminted, clipboard, cleanup, erased, output, log, started
vars == <<t3, rehearsal, attempts, configured, minted, reminted, clipboard, cleanup, erased, output, log, started>>

TypeOK ==
    /\ t3 \in States /\ rehearsal \in BOOLEAN /\ attempts \in 0..2
    /\ configured \in BOOLEAN /\ minted \in 0..2 /\ reminted \in BOOLEAN
    /\ clipboard \in {"empty", "credential", "other"} /\ cleanup \in BOOLEAN /\ erased \in BOOLEAN
    /\ output \in States \cup {"credential"} /\ log \in States \cup {"credential"} /\ started \subseteq Jobs

Init ==
    /\ t3 \in States /\ rehearsal \in BOOLEAN /\ attempts = 0 /\ configured = FALSE
    /\ minted = 0 /\ reminted = FALSE /\ clipboard = "empty" /\ cleanup = FALSE /\ erased = FALSE
    /\ output = t3 /\ log = t3 /\ started = {}

\* The owner installs or starts T3 independently of Rook.
Available ==
    /\ t3 \in {"absent", "stopped"} /\ t3' \in {"unregistered", "needs_auth", "paired"}
    /\ UNCHANGED <<rehearsal, attempts, configured, minted, reminted, clipboard, cleanup, erased, output, log, started>>

\* A live attempt registers a missing client and copies the credential for authentication.
Pair ==
    /\ attempts < 2 /\ ~cleanup /\ attempts' = attempts + 1
    /\ LET issue == ~rehearsal /\ t3 \in {"unregistered", "needs_auth"}
       IN /\ configured' = (configured \/ (~rehearsal /\ t3 = "unregistered"))
          /\ t3' = IF issue THEN "needs_auth" ELSE t3
          /\ minted' = IF issue THEN minted + 1 ELSE minted
          /\ reminted' = (reminted \/ (issue /\ t3 = "paired"))
          /\ clipboard' = IF issue THEN "credential" ELSE clipboard
          /\ cleanup' = issue
    /\ output' = t3' /\ log' = t3'
    /\ UNCHANGED <<rehearsal, erased, started>>

\* The user completes authentication or leaves the attempt unfinished.
Authenticate ==
    /\ t3 = "needs_auth" /\ minted > 0 /\ t3' = "paired"
    /\ UNCHANGED <<rehearsal, attempts, configured, minted, reminted, clipboard, cleanup, erased, output, log, started>>

\* Another copy can race the expiry of the private clipboard.
Copy == cleanup /\ clipboard' = "other"
        /\ UNCHANGED <<t3, rehearsal, attempts, configured, minted, reminted, cleanup, erased, output, log, started>>
Expire ==
    /\ cleanup /\ cleanup' = FALSE
    /\ clipboard' = IF Compare /\ clipboard # "credential" THEN clipboard ELSE "empty"
    /\ erased' = (erased \/ (clipboard = "other" /\ clipboard' = "empty"))
    /\ UNCHANGED <<t3, rehearsal, attempts, configured, minted, reminted, output, log, started>>

\* Each onboarding launch needs a live paired client.
Launch ==
    /\ ~rehearsal /\ t3 = "paired" /\ \E job \in Jobs: started' = started \cup {job}
    /\ UNCHANGED <<t3, rehearsal, attempts, configured, minted, reminted, clipboard, cleanup, erased, output, log>>

Next == Available \/ Pair \/ Authenticate \/ Copy \/ Expire \/ Launch
Spec == Init /\ [][Next]_vars /\ WF_vars(Expire)

PairedFirst == started # {} => t3 = "paired"
ReadOnly == rehearsal => ~configured /\ minted = 0 /\ started = {}
Private == output # "credential" /\ log # "credential"
Idempotent == ~reminted
KeepNewCopy == ~erased /\ (~cleanup => clipboard # "credential")
ClipboardExpires == <>[](clipboard # "credential")
=============================================================================
