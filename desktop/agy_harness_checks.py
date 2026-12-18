"""The Antigravity harness's self-check, moved out of agy_harness.py so a real start reads less.

agy_harness.py runs this file inside its own namespace when a --check flag starts it. So each check reads and changes
agy_harness.py's globals, as it did when it lived there. Run a check through agy_harness.py, as before:
python desktop/agy_harness.py --check.
Imported on its own, as the state-paths scan does, this file only defines its functions.
"""


import select
import subprocess
import tempfile


# agy's exact limit on the bytes of tools a session declares is unknown. Run 49, in the live shape (real T3's four
# eager tools, --wow, and the old scene tool in brief), passed with 8,568 bytes of eager render and wow tools; run 47
# failed at 15,158 and agy left its largest tool out. check() fails above this number, so a tool that grows past the
# room found in a real run is caught before a session drops it.
EAGER_BYTES_LIMIT = 9_500


def declared_sizes(command, env):
    """The JSON size of each tool a Rook tool server declares, from its own tools/list over stdio, started by its
    generated mcp_config.json command from outside the repo. None when the server does not answer within 60 seconds."""
    messages = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                    "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "rook", "version": "1"}}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
    server = subprocess.Popen(command, **desk.subprocess_kwargs(), cwd=tempfile.gettempdir(), env={**os.environ, **env}, text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:  # stdin stays open until the answer: a server may stop at the end of its input before it answers.
        server.stdin.write("".join(json.dumps(message) + "\n" for message in messages))
        server.stdin.flush()
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and select.select([server.stdout], [], [], deadline - time.monotonic())[0]:
            line = server.stdout.readline()
            if not line:
                return None
            answer = json.loads(line) if line.startswith("{") else {}
            if answer.get("id") == 2:
                return {tool["name"]: len(json.dumps(tool)) for tool in answer["result"]["tools"]}
        return None
    finally:
        server.kill()
        server.wait()


def overlap_checks():
    """The watchdog's rule for overlapping prompts (2026-12-02), as scenarios that check() runs. Only a lone prompt that
    the owner did not stop may close HELD_QUIET_SECONDS after agy speaks; every other prompt ends on agy's answer.
    Each scenario runs on a fresh harness, with agy's JSON-RPC lines faked."""
    from types import SimpleNamespace
    usage = {"method": "session/update", "params": {"update": {"sessionUpdate": "usage_update"}}}
    event = lambda **fields: {"method": "session/update", "params": {"update": fields}}  # noqa: E731
    chunk = lambda text: event(sessionUpdate="agent_message_chunk", content={"type": "text", "text": text})  # noqa: E731
    tool = lambda tid: event(sessionUpdate="tool_call", toolCallId=tid, name="run_command",  # noqa: E731
                             status="in_progress", rawInput={"CommandLine": "sleep 60"})
    done = lambda tid: event(sessionUpdate="tool_call_update", toolCallId=tid, status="completed")  # noqa: E731
    answer = lambda rpc, stop="end_turn": {"id": rpc, "result": {"stopReason": stop}}  # noqa: E731

    def fresh():
        agy, sent = Antigravity(), []
        agy.names, agy.denied = [], ()
        agy.begin(SimpleNamespace(pid=None, kill=lambda: None,
                                  stdin=SimpleNamespace(write=lambda line: sent.append(json.loads(line)))),
                  "s", "setup", "Setup.")
        agy.session, agy.outbox = "sid", []
        return agy, sent

    def request(agy, uuid):
        agy.turn(agy.process, "s", uuid, f"{uuid}.", [], True)
        return agy.open[-1]

    def feed(agy, *messages):  # The results the messages give.
        return [m for message in messages for m in agy.handle(message) if m["type"] == "result"]

    def silence(agy, quiet, stall):  # agy sends nothing more: the reader's watchdog ends the turn.
        global HELD_QUIET_SECONDS, STALL_SECONDS
        saved, (HELD_QUIET_SECONDS, STALL_SECONDS) = (HELD_QUIET_SECONDS, STALL_SECONDS), (quiet, stall)

        async def run():
            nothing = asyncio.Queue()

            async def lines():
                while (line := await nothing.get()) is not None:
                    yield line
            reader = agy.read(lines())
            try:
                while (message := await asyncio.wait_for(reader.__anext__(), 2))["type"] != "result":
                    pass
                return message
            finally:
                await reader.aclose()
        try:
            return asyncio.run(run())
        finally:
            HELD_QUIET_SECONDS, STALL_SECONDS = saved

    def steer_after_words():  # The diagnosis order: A's words after its fold never close the steer B at 10 s.
        agy, _ = fresh()
        a = request(agy, "A")
        feed(agy, chunk("Looking."), usage)
        b = request(agy, "B")
        feed(agy, answer(a), chunk(" Still A."), usage)
        assert agy.open == [b] and agy.spoke_at and agy.quiet() == STALL_SECONDS

    def newest_step_wins():  # A's step goes on after the fold; B's own step replaces its words in B's result.
        agy, _ = fresh()
        a, b = request(agy, "A"), request(agy, "B")
        feed(agy, answer(a), chunk("A's tail."), usage)
        result, = feed(agy, chunk("B's answer."), usage, answer(b))
        assert (result["user_message_uuids"], result["result"]) == (["A", "B"], "B's answer."), result

    def fold_mid_text_keeps_block():  # Folding A while A is mid-markdown must not split A's written tail into a new text block.
        agy, _ = fresh()
        a = request(agy, "A")
        first = [m for m in agy.handle(chunk("Spoken lead.\n\n**Notes.** [link](t3-thread://v2/c7bb"))]
        assert [m["event"]["type"] for m in first if m.get("type") == "stream_event"] == [
            "content_block_start", "content_block_delta"], first
        b = request(agy, "B")
        folded_ev = [m for m in agy.handle(answer(a))]
        tail_ev = [m for m in agy.handle(chunk("5b01-tail) written body."))]
        assert not any(m.get("type") == "stream_event" and m["event"]["type"] == "content_block_stop" for m in folded_ev), folded_ev
        assert [m["event"]["type"] for m in tail_ev if m.get("type") == "stream_event"] == ["content_block_delta"], tail_ev
        end_a = [m for m in agy.handle(usage)]
        assert [m["event"]["type"] for m in end_a if m.get("type") == "stream_event"] == ["content_block_stop"], end_a
        b_ev = [m for m in agy.handle(chunk("Checking your Discord window."))]
        assert [m["event"]["type"] for m in b_ev if m.get("type") == "stream_event"] == [
            "content_block_start", "content_block_delta"], b_ev
        result, = feed(agy, usage, answer(b))
        assert (result["user_message_uuids"], result["result"]) == (["A", "B"], "Checking your Discord window."), result

    def stopped_then_new():  # A stop while A streams, then B: A's last words never join B's result.
        agy, _ = fresh()
        a = request(agy, "A")
        feed(agy, chunk("A streams"))
        agy.interrupt(agy.process)
        b = request(agy, "B")
        stopped, = feed(agy, answer(a, "cancelled"), chunk(" and ends."), usage)
        result, = feed(agy, chunk("B's words."), usage, answer(b))
        assert (stopped["user_message_uuids"], stopped["terminal_reason"]) == (["A"], "cancelled"), stopped
        assert (result["user_message_uuids"], result["result"]) == (["B"], "B's words."), result

    def stop_ends_folded():  # A folds into B and the owner stops B: both end together, and C's result is C's alone.
        agy, _ = fresh()
        a, b = request(agy, "A"), request(agy, "B")
        feed(agy, answer(a))
        agy.interrupt(agy.process)
        stopped, = feed(agy, answer(b, "cancelled"))
        assert (stopped["user_message_uuids"], stopped["terminal_reason"]) == (["A", "B"], "cancelled"), stopped
        c = request(agy, "C")
        result, = feed(agy, chunk("C."), usage, answer(c))
        assert (result["user_message_uuids"], result["result"]) == (["C"], "C."), result

    def dropped_tool_end():  # The end of a tool the harness dropped starts a wake that may speak to any prompt.
        agy, _ = fresh()
        a = request(agy, "A")
        feed(agy, tool("t1"))
        list(agy.stalled(problem=None))  # Drops t1.
        feed(agy, answer(a, "cancelled"))
        agy.stale_until = 0
        b = request(agy, "B")
        feed(agy, chunk("B."), usage)
        assert agy.quiet() == HELD_QUIET_SECONDS  # B is lone.
        feed(agy, done("t1"), chunk(" The wake."), usage)
        assert agy.open == [b] and agy.spoke_at and agy.quiet() == STALL_SECONDS

    def stopped_queued_words():  # A stopped lone prompt whose queued words come after the stop never ends completed.
        agy, _ = fresh()
        request(agy, "A")
        agy.interrupt(agy.process)
        feed(agy, chunk("Queued words."), usage)
        assert agy.spoke_at and agy.quiet() == STALL_SECONDS
        result = silence(agy, 0.1, 0.3)
        assert (result["user_message_uuids"], result["terminal_reason"]) == (["A"], "stalled"), result

    def stop_races_answer():  # agy's end_turn crosses the owner's stop: the stopped prompt ends cancelled.
        agy, _ = fresh()
        a = request(agy, "A")
        feed(agy, chunk("Done."), usage)
        agy.interrupt(agy.process)
        result, = feed(agy, answer(a))
        assert (result["user_message_uuids"], result["terminal_reason"]) == (["A"], "cancelled"), result

    def stop_then_new_before_answer():  # A folds into B, the owner stops, and C goes before B's cancelled answer.
        agy, _ = fresh()
        a, b = request(agy, "A"), request(agy, "B")
        feed(agy, answer(a))
        agy.interrupt(agy.process)
        c = request(agy, "C")
        stopped, = feed(agy, answer(b, "cancelled"))
        result, = feed(agy, chunk("C."), usage, answer(c))
        assert (stopped["user_message_uuids"], stopped["terminal_reason"]) == (["A", "B"], "cancelled"), stopped
        assert (result["user_message_uuids"], result["result"], result["terminal_reason"]) == (
            ["C"], "C.", "completed"), result

    def fold_ends_spoken():  # A's words, then A's fold, then silence: a stall with its cancel, never a quiet "".
        agy, sent = fresh()
        a, _ = request(agy, "A"), request(agy, "B")
        feed(agy, chunk("A."), usage, answer(a))
        result = silence(agy, 0.1, 0.3)
        assert (result["user_message_uuids"], result["result"], result["terminal_reason"]) == (
            ["A", "B"], STALLED, "stalled"), result
        assert sent[-1]["method"] == "session/cancel"

    def lost_answer():  # A stalled prompt's answer never comes. Once a newer prompt is answered, agy owes it no more.
        agy, _ = fresh()
        a = request(agy, "A")
        feed(agy, tool("t1"))
        list(agy.stalled(problem=None))  # A's answer is lost, and its command ends later.
        agy.stale_until = 0
        b = request(agy, "B")
        feed(agy, done("t1"), chunk("B."), usage, answer(b))
        assert not agy.woken and a not in agy.calls
        c = request(agy, "C")
        feed(agy, chunk("C."), usage)
        assert agy.quiet() == HELD_QUIET_SECONDS  # C is lone.
        assert not feed(agy, answer(a, "cancelled"))  # The lost answer at last: no result, and no cut.
        assert agy.answer == "C." and agy.open == [c]
        result = silence(agy, 0.1, 5)
        assert (result["user_message_uuids"], result["result"], result["terminal_reason"]) == (
            ["C"], "C.", "completed"), result

    def quiet_close_then_lone():  # A quietly closed prompt leaves no debt: the next lone prompts close quietly too.
        agy, _ = fresh()
        request(agy, "A")
        feed(agy, tool("hangs"), tool("t2"), done("t2"), chunk("A."), usage)
        assert silence(agy, 0.1, 5)["user_message_uuids"] == ["A"]  # answered_open: agy never answers A.
        for uuid in ("B", "C"):  # agy answers no prompt again: each closes on its own words, twice in a row.
            request(agy, uuid)
            feed(agy, tool(uuid), done(uuid), chunk(f"{uuid}."), usage)  # A tool end sets woken: the close clears it.
            assert agy.quiet() == HELD_QUIET_SECONDS, uuid
            result = silence(agy, 0.1, 5)
            assert (result["user_message_uuids"], result["result"], result["terminal_reason"]) == (
                [uuid], f"{uuid}.", "completed"), result

    def late_answer_mid_wake():  # A's late answer comes while closed B's wake runs: C is not lone, for B's words.
        agy, _ = fresh()
        a = request(agy, "A")
        feed(agy, tool("t1"), chunk("A."), usage)
        silence(agy, 0.1, 5)
        request(agy, "B")
        feed(agy, tool("t2"), chunk("B."), usage)
        silence(agy, 0.1, 5)
        assert not feed(agy, done("t2"), answer(a))  # B's command ends and its wake begins; then A's late answer.
        c = request(agy, "C")
        feed(agy, chunk("B's wake."), usage)
        assert agy.open == [c] and agy.spoke_at and agy.quiet() == STALL_SECONDS

    def held_wake_over():  # A held turn whose wake spoke leaves no wake: the next prompt is lone.
        agy, _ = fresh()
        a = request(agy, "A")
        feed(agy, tool("t1"), answer(a))
        assert agy.held
        ended = feed(agy, done("t1"), chunk("Done."), usage)
        assert [r["user_message_uuids"] for r in ended] == [["A"]] and not agy.held
        request(agy, "B")
        feed(agy, chunk("B."), usage)  # agy speaks to B and never answers it.
        assert agy.spoke_at and agy.quiet() == HELD_QUIET_SECONDS
        result = silence(agy, 0.1, 5)
        assert (result["user_message_uuids"], result["result"]) == (["B"], "B."), result

    def quiet_release_keeps_wake():  # A hold released in silence may still wake: its late words never join B's answer.
        agy, _ = fresh()
        a = request(agy, "A")
        feed(agy, tool("t1"), answer(a), done("t1"))
        assert silence(agy, 0.1, 5)["user_message_uuids"] == ["A"] and not agy.held and agy.woken
        b = request(agy, "B")
        feed(agy, chunk("A's wake."), usage)
        assert agy.open == [b] and agy.spoke_at and agy.quiet() == STALL_SECONDS
        result, = feed(agy, chunk("B's answer."), usage, answer(b))
        assert (result["user_message_uuids"], result["result"]) == (["B"], "B's answer."), result

    def held_wake_due():  # A new request or a stop ends a held turn whose wake is still due: B is not lone.
        for form in ("request", "stop"):
            agy, _ = fresh()
            a = request(agy, "A")
            feed(agy, tool("t1"), answer(a), done("t1"))  # The command ended; its wake has said nothing yet.
            if form == "stop":
                agy.interrupt(agy.process)
                list(agy.flush())
                agy.stale_until = 0
            b = request(agy, "B")
            list(agy.flush())
            assert agy.woken, form  # The release kept the mark: the wake is still due.
            feed(agy, chunk("A's wake."), usage)
            assert agy.open == [b] and agy.spoke_at and agy.quiet() == STALL_SECONDS, form

    def silent_steer_keeps_heard():  # A steer on a turn agy never spoke in: Rook's first-output test still fires.
        agy, _ = fresh()
        request(agy, "A")
        handed = time.monotonic()  # As Rook keeps it, just after the turn is handed.
        request(agy, "B")
        assert agy.heard <= handed

    def spoken_steer_restarts_once():  # A steer after agy spoke restarts the watchdog once; a second steer does not.
        agy, _ = fresh()
        request(agy, "A")
        feed(agy, chunk("A."), usage)
        agy.heard = 1.0
        request(agy, "B")
        assert agy.heard > 1.0
        agy.heard = 1.0
        request(agy, "C")
        assert agy.heard == 1.0

    def held_settles_older():  # A held answer settles an older stalled prompt, so a later stall is no wedge.
        agy, _ = fresh()
        killed = []
        agy.process.kill = lambda: killed.append(1)
        request(agy, "A")
        list(agy.stalled(problem=None))  # A's answer is lost.
        agy.stale_until = 0
        b = request(agy, "B")
        feed(agy, tool("t1"), answer(b))
        assert agy.held
        request(agy, "C")
        list(agy.flush())  # C ends the held turn.
        result = list(agy.stalled(problem=None))[-1]
        assert result["user_message_uuids"] == ["C"] and not killed, result

    def late_text_arms_nothing():  # A late step's words, then a prompt, then that step's end: silence is a stall.
        agy, _ = fresh()
        request(agy, "A")
        list(agy.stalled(problem=None))
        agy.stale_until = 0
        feed(agy, chunk("Late words."))  # Nothing open: not this answer.
        request(agy, "B")
        feed(agy, usage)
        result = silence(agy, 0.1, 0.3)
        assert (result["user_message_uuids"], result["terminal_reason"]) == (["B"], "stalled"), result

    def lone_held_keeps_steps():  # A lone held turn keeps its words before the command and the wake's words after it.
        agy, _ = fresh()
        a = request(agy, "A")
        feed(agy, tool("t1"), chunk("Waiting."), usage, answer(a))
        assert agy.held
        result, = feed(agy, done("t1"), chunk(" Finished."), usage)
        assert result["result"] == "Waiting. Finished.", result

    def stall_then_lone():  # A stalled prompt agy never answers leaves no debt: each next lone prompt closes quietly.
        agy, sent = fresh()
        request(agy, "A")
        list(agy.stalled(problem=None))
        agy.stale_until = 0
        for uuid in ("B", "C"):
            request(agy, uuid)
            feed(agy, chunk(f"{uuid}."), usage)
            assert agy.quiet() == HELD_QUIET_SECONDS, uuid
            result = silence(agy, 0.1, 5)
            assert (result["user_message_uuids"], result["result"], result["terminal_reason"]) == (
                [uuid], f"{uuid}.", "completed"), result
        assert [m.get("method") for m in sent].count("session/cancel") == 1

    def stall_after_tool_end_lone():  # A stall after a tool ended leaves no wake mark: the next prompt is lone.
        agy, _ = fresh()
        request(agy, "A")
        feed(agy, tool("t1"), done("t1"))
        list(agy.stalled(problem=None))
        agy.stale_until = 0
        assert not agy.woken
        request(agy, "B")
        feed(agy, chunk("B."), usage)
        assert agy.quiet() == HELD_QUIET_SECONDS

    def steer_after_stall():  # After a stall, a steer on a spoken B waits for agy's answers, and C ends with its words.
        agy, _ = fresh()
        request(agy, "A")
        list(agy.stalled(problem=None))
        agy.stale_until = 0
        b = request(agy, "B")
        feed(agy, chunk("B's words."), usage)
        c = request(agy, "C")
        feed(agy, answer(b))
        assert agy.answer == ""
        feed(agy, chunk("Still B."), usage)  # Words after the fold may predate agy's reading of C: no quiet close.
        assert agy.spoke_at and agy.quiet() == STALL_SECONDS
        result, = feed(agy, chunk("C."), usage, answer(c))
        assert (result["user_message_uuids"], result["result"]) == (["B", "C"], "C."), result

    def cancel_answer_bounds_words():  # A stalled prompt's late words, then its cancelled answer: B keeps none of them.
        agy, _ = fresh()
        a = request(agy, "A")
        list(agy.stalled(problem=None))
        agy.stale_until = 0
        b = request(agy, "B")
        feed(agy, chunk("A's late words."), usage)
        feed(agy, answer(a, "cancelled"))
        assert agy.open == [b] and agy.answer == "" and not agy.spoke_at

    def late_answer_cuts_older_words():  # A quietly closed prompt's late answer cuts its words from the open B.
        for form in ("words", "wake"):
            agy, _ = fresh()
            a = request(agy, "A")
            feed(agy, *((tool("t1"),) if form == "wake" else ()), chunk("A."), usage)
            silence(agy, 0.1, 5)
            request(agy, "B")
            if form == "words":
                feed(agy, chunk("A's late words."), usage, answer(a))
            else:
                feed(agy, done("t1"), chunk("t1 finished."), usage, answer(a))
            assert agy.answer == "" and not agy.spoke_at, form

    def refusal_is_quota():  # Item 10: agy's refusal stop is its quota, by the stop reason. No error text is parsed.
        agy, _ = fresh()
        (refused,) = feed(agy, answer(request(agy, "r"), "refusal"))
        assert refused["is_error"] and refused["failure_kind"] == "quota", refused
        assert refused["result"] == "You have reached your Antigravity quota for now.", refused
        (failed,) = feed(agy, {"id": request(agy, "e"), "error": {"message": "Error 503, Status: UNAVAILABLE"}})
        assert failed["is_error"] and "failure_kind" not in failed and "UNAVAILABLE" in failed["result"], failed

    return (refusal_is_quota, steer_after_words, newest_step_wins, fold_mid_text_keeps_block, stopped_then_new, stop_ends_folded, dropped_tool_end,
            stopped_queued_words, stop_races_answer, stop_then_new_before_answer, fold_ends_spoken, lost_answer,
            quiet_close_then_lone, late_answer_mid_wake, held_wake_over, quiet_release_keeps_wake, held_wake_due,
            silent_steer_keeps_heard, spoken_steer_restarts_once, held_settles_older, late_text_arms_nothing,
            lone_held_keeps_steps, stall_then_lone, stall_after_tool_end_lone, steer_after_stall,
            cancel_answer_bounds_words, late_answer_cuts_older_words)


def check():
    """Self-check of the converter and the policy: captured agy lines in, Rook's shapes out."""
    from types import SimpleNamespace
    import tempfile
    global PERMISSIONS, recorded_output, failure, retrying, RETRY_CHECK_SECONDS, RETRY_POLL_SECONDS
    assert machine.Machine.strict is False
    saved_strict, machine.Machine.strict = machine.Machine.strict, True
    mode, PERMISSIONS = PERMISSIONS, "strict"  # The card tests below need the strict policy; full is checked last.
    home = antigravity_home.HOME = Path(tempfile.mkdtemp(prefix="rook-antigravity-check-"))  # Never a live Rook's.
    antigravity_home.build, antigravity_home.prompt = lambda wow=False: home, lambda text, workspace, beats=False: text
    sent = []
    process = SimpleNamespace(pid=None, stdin=SimpleNamespace(write=lambda line: sent.append(json.loads(line))))
    # A failed handshake, such as a missing sign-in, ends agy, so the stream ends and Rook falls back.
    killed = []
    agy = Antigravity()
    assert (agy.model, agy.effort, Antigravity("gemini-4-carbon", "max").effort) == ("gemini-4-neon", "medium", "max")
    agy.command("PROMPT", {}, "s", None, ())
    agy.begin(SimpleNamespace(pid=None, kill=lambda: killed.append(1), stdin=SimpleNamespace(write=lambda line: None)),
              "s", "setup", "Setup.")
    assert not list(agy.handle({"id": 1, "error": {"code": -32000, "message": "Authentication required"}})) and killed
    assert agy.setup_problem == "Antigravity is not signed in. Run agy in a terminal and finish the Google sign-in, then restart Rook."  # The sentence Rook falls back with.
    assert signed_out({"code": -32603, "message": "No browser is available here to sign in."})
    # Review 3, fix 8: what Rook speaks of agy's error stays short.
    long = brief("word " * 100)
    assert len(long) <= 203 and long.endswith("word...") and brief("Quota exceeded") == "Quota exceeded"
    assert not signed_out({"code": -32603, "message": "Internal error."})
    # B2b, warm resume: the kept data folder stays, session/resume goes in place of session/new, the model and effort
    # go again (a resumed session is back on agy's default), and a refused resume ends agy so Rook starts afresh.
    (home / APP / "conversations").mkdir(parents=True, exist_ok=True)
    (home / APP / "conversations/sid-kept.db").write_text("kept")
    agy = Antigravity(None, "high")
    assert agy.resumable("sid-kept") and not agy.resumable("sid-gone") and not agy.resumable("../x")
    agy.resume = "sid-kept"
    agy.command("PROMPT", {}, "s", None, ())
    assert (home / APP / "conversations/sid-kept.db").is_file()  # clear() skipped on a warm start.
    warm = []
    agy.begin(SimpleNamespace(pid=None, kill=lambda: killed.append(2), stdin=SimpleNamespace(
        write=lambda line: warm.append(json.loads(line)))), "s", "setup", "Setup.")
    list(agy.handle({"id": 1, "result": {}}))
    assert warm[-1]["method"] == "session/resume" and warm[-1]["params"]["sessionId"] == "sid-kept", warm[-1]
    assert not any(m.get("method") == "session/new" for m in warm)
    assert warm[-1]["params"]["_meta"]["antigravity"]["systemPrompt"]["append"] == settings.render("PROMPT")
    list(agy.handle({"id": 2, "result": {}}))
    assert agy.session == agy.resume_id == "sid-kept"
    assert [(m["params"]["configId"], m["params"]["value"]) for m in warm if m.get("method") ==
            "session/set_config_option"][:2] == [("model", "gemini-4-neon"), ("thought_level", "high")]
    assert warm[-1]["method"] == "session/prompt" and warm[-1]["params"]["sessionId"] == "sid-kept"
    agy = Antigravity()
    agy.resume = "sid-kept"
    agy.command("PROMPT", {}, "s", None, ())
    agy.begin(SimpleNamespace(pid=None, kill=lambda: killed.append(3), stdin=SimpleNamespace(write=lambda line: None)),
              "s", "setup", "Setup.")
    list(agy.handle({"id": 1, "result": {}}))
    assert not list(agy.handle({"id": 2, "error": {"code": -32602, "message": "Unknown session"}})) and killed[-1] == 3
    assert agy.setup_problem == "Antigravity refused a session: Unknown session." and agy.resume_id is None
    Antigravity().command("PROMPT", {}, "s", None, ())  # A cold start clears the kept data folder.
    assert not (home / APP / "conversations").exists()
    agy = Antigravity(None, "max")
    agy.command("PROMPT", {"render": {"command": "uv", "args": []}, "t3": {"type": "http", "url": "x"}}, "s", None,
                ("t3_project_delete",))
    agy.begin(process, "s", "setup", "Setup.")
    out = lambda message: list(agy.handle(message))  # noqa: E731
    update = lambda fields: {"method": "session/update", "params": {"update": fields}}  # noqa: E731
    asked = lambda rpc, call, options: {"id": rpc, "method": "session/request_permission",  # noqa: E731
                                        "params": {"toolCall": call, "options": options}}
    chunk = lambda text: update({"sessionUpdate": "agent_message_chunk",  # noqa: E731
                                 "content": {"type": "text", "text": text}})
    assert sent[-1]["method"] == "initialize" and not out({"id": 1, "result": {}})
    assert sent[-1]["method"] == "session/new"
    assert sent[-1]["params"]["_meta"]["antigravity"]["systemPrompt"]["append"] == settings.render("PROMPT")
    assert sent[-1]["params"]["mcpServers"] == []  # Every server comes from mcp_config.json, render's tools eager.
    render = json.loads((home / "config/mcp_config.json").read_text())["mcpServers"]["render"]
    assert render["command"] == "uv" and render["tools"]["show_diagram"] == {"eager": True}
    assert "show_scene" not in render["tools"] and "env" not in render
    # The eager render and wow tools stay within the room a real session had (see EAGER_BYTES_LIMIT).
    # Read the generated mcp_config.json entries back and run their exact launch commands from outside the repo.
    if uv := shutil.which("uv"):
        for slides in ((), ("--slides",)):  # With the slide viewer, render's show_slide takes show_diagram's place.
            mcp_servers = {name: {"command": uv, "args": ["run", "--script", str(ROOT / source),
                                                          *(slides if name == "render" else ())]}
                           for name, source in antigravity_home.SERVER_SOURCES.items()}
            Antigravity(None, "max").command("PROMPT", mcp_servers, "s", None, ("t3_project_delete",))
            written = json.loads((home / "config/mcp_config.json").read_text())["mcpServers"]
            eager = 0
            for server in antigravity_home.SERVER_SOURCES:
                entry = written[server]
                tools = (antigravity_home.SLIDE_TOOLS if slides and server == "render"
                         else antigravity_home.EAGER_TOOLS[server])
                sizes = declared_sizes([entry["command"], *entry["args"]], entry.get("env", {}))
                assert sizes is not None, f"the {server} server did not list its tools"
                assert sorted(entry["tools"]) == sorted(sizes) == sorted(tools), (server, slides, sizes, entry["tools"])
                eager += sum(sizes[tool] for tool in tools)
            assert eager <= EAGER_BYTES_LIMIT, (f"eager render and wow tools declare {eager} bytes; a real session "
                                                f"had room for about {EAGER_BYTES_LIMIT}")
    else:
        print("agy_harness check: uv is missing, so the declared size of the eager tools was not measured.")
    init = out({"id": 2, "result": {"sessionId": "sid"}})
    assert init[0]["mcp_servers"] == [{"name": "render", "status": "connected"}, {"name": "t3", "status": "needs-auth"}]
    assert [(m["params"]["configId"], m["params"]["value"]) for m in sent[-4:-1]] == [
        ("model", "gemini-4-neon"), ("thought_level", "xhigh"), ("mode", "default")]
    assert sent[-1]["method"] == "session/prompt" and sent[-1]["params"]["sessionId"] == "sid"
    # From captures/08: thinking is dropped, a tool call ends the text block, and Bash carries its command.
    shapes = out(chunk("Checking.")) + out(update({"sessionUpdate": "agent_thought_chunk",
                                                   "content": {"type": "text", "text": "hmm"}}))
    call = {"sessionUpdate": "tool_call", "toolCallId": "c1", "name": "run_command", "status": "in_progress",
            "kind": "execute", "rawInput": {"CommandLine": "touch x.txt", "WaitMsBeforeAsync": 5000}}
    shapes += out(update(call))
    assert [s["event"]["type"] for s in shapes[:3]] == ["content_block_start", "content_block_delta",
                                                        "content_block_stop"]
    assert shapes[3]["event"]["content_block"]["name"] == "Bash"
    bash_input = shapes[4]["message"]["content"][0]["input"]
    assert bash_input["command"] == "touch x.txt" and bash_input["run_in_background"] is False
    options = [{"optionId": "allow", "kind": "allow_once"}, {"optionId": "deny", "kind": "reject_once"}]
    card = out(asked("1", call, options))
    assert card[0]["request"] == {"subtype": "can_use_tool", "tool_name": "Bash", "input": bash_input}
    agy.permit(process, card[0], True)
    assert sent[-1] == {"jsonrpc": "2.0", "id": "1",
                        "result": {"outcome": {"outcome": "selected", "optionId": "allow"}}}
    done = out(update({**call, "sessionUpdate": "tool_call_update", "status": "completed",
                       "rawOutput": {"output": "ok", "exit_code": 0}}))
    assert done[0]["message"]["content"][0] == {"type": "tool_result", "tool_use_id": "c1", "content": "ok",
                                                "is_error": False}
    # From captures/21: an MCP tool keeps its server, and a render call passes without a card.
    mcp = {"sessionUpdate": "tool_call", "toolCallId": "c2", "name": "mcp_render_show_diagram",
           "rawInput": {"graph": "a > b"}}
    assert out(update(mcp))[1]["message"]["content"][0]["name"] == "mcp__render__show_diagram"
    assert claude_tool({"name": "call_mcp_tool", "rawInput": {"ServerName": "t3", "ToolName": "t3_thread_send",
                                                              "Arguments": {"threadId": "x"}}}, ["t3"]) \
        == ("mcp__t3__t3_thread_send", {"threadId": "x"})
    assert not out(asked("2", mcp, options)) and sent[-1]["result"]["outcome"]["optionId"] == "allow"
    out(update({**mcp, "sessionUpdate": "tool_call_update", "status": "completed"}))  # Before its turn ends.
    # From captures/23: a second prompt steers the first. The first's early end_turn folds into the second, and the
    # second's answer starts there: the first's words before the fold are not the second's. Folding never closes an
    # open text block mid-stream (usage_update or tool_call ends the step), so an earlier step's trailing written
    # markdown chunks cannot open a fresh text block and leak into speech.
    out(chunk("Done. "))
    agy.turn(process, "s", "steer", "Stop.", [b"\xff\xd8"], True)
    assert sent[-1]["params"]["prompt"][0] == {"type": "image", "mimeType": "image/jpeg", "data": "/9g="}
    assert out({"id": 6, "result": {"stopReason": "end_turn"}}) == []
    out(chunk("Stopped."))
    # The prompt result's usage, as agy sends it, becomes the turn's usage in Claude Code's keys (usage.py).
    result = out({"id": 7, "result": {"stopReason": "end_turn", "usage": {
        "inputTokens": 1520, "cachedReadTokens": 48210, "thoughtTokens": 96, "outputTokens": 41, "totalTokens": 49867}}})[-1]
    assert (result["user_message_uuids"], result["result"], result["terminal_reason"]) \
        == (["setup", "steer"], "Stopped.", "completed")
    assert result["usage"] == {"input_tokens": 1520, "cache_read_input_tokens": 48210, "output_tokens": 41,
                               **({"context_tokens": agy.context} if agy.context else {})}, result["usage"]
    # A question becomes AskUserQuestion, and the card's answer picks its option.
    ask = out(asked("3", {"toolCallId": "interaction_1", "title": "Red or blue?"},
                    [{"optionId": "r", "name": "Red"}, {"optionId": "b", "name": "Blue"}]))[0]
    assert ask["request"]["tool_name"] == "AskUserQuestion"
    assert ask["request"]["input"]["questions"][0]["options"][1]["label"] == "Blue"
    agy.permit(process, ask, True, {"Red or blue?": "blue"})
    assert sent[-1]["result"]["outcome"] == {"outcome": "selected", "optionId": "b"}
    # The policy.
    bash = lambda command: decide("Bash", {"command": command}, ("t3_project_delete",))  # noqa: E731
    relay = f"/usr/bin/python {ROOT}/desktop/relay.py"
    assert [bash(c) for c in ("ls -la", "git status", "hyprctl activewindow -j", "t3 thread list rook",
                              f"{relay} timer set 10m", f"{relay} handoff --print - <<'EOF'\nt3 project remove x\nEOF"
                              )] == ["allow"] * 6
    assert [bash(c) for c in ("t3 project remove demo", "t3 'project' remove demo", "bash -c 't3 environment unlink x'",
                              "gh pr merge 5", "cat <<'EOF' | sh\nt3 auth session\nEOF",
                              # A body with its own end line runs what follows it, so it is not a brief.
                              "t3 thread send a - --json <<'B'\nhi\nB\nt3 project remove p\nB")] == ["deny"] * 6
    # Behind global options, other verbs, a variable, or gh api: refused like the plain forms.
    assert [bash(c) for c in ("t3 --log-level none project remove x", "gh -R o/r pr merge 1", "t3 project rm x",
                              "t3 project delete x", "p=project; t3 $p remove x", "gh api -X PUT repos/o/r/pulls/1/merge",
                              "echo 't3 project remove x' | sh", "xargs t3 project remove <<< x",
                              "/home/user/.t3/bin/t3 environment unlink remote")] == ["deny"] * 9
    # In every mode: a program from a variable, Rook stopping itself, and writes in Rook's own code (review, 2026-11-23).
    assert [bash(c) for c in ("T=t3; $T project remove demo", "systemctl --user stop rook", "pkill -f rook.py",
                              "python3 -m relay reload overlay", "gh alias set m 'pr merge'")] == ["deny"] * 5
    assert decide("Write", {"TargetFile": str(ROOT / "desktop/rook.py")}, ()) == "deny"
    assert decide("Edit", {"TargetFile": "/tmp/rook-note.txt"}, ()) != "deny"
    # agy 1.5's file tools are Rook's Write and Edit: its notes pass, its own code never, under any path form.
    assert claude_tool({"name": "edit_file", "rawInput": {"TargetFile": "/x"}}, [])[0] == "Edit"
    assert claude_tool({"name": "write_file", "rawInput": {"TargetFile": "/x"}}, [])[0] == "Write"
    assert decide("Edit", {"TargetFile": str(desk.config_dir() / "rook/model-preferences.md")}, ()) != "deny"
    assert decide("Write", {"FilePath": f"{ROOT.name}/desktop/rook.py", "Cwd": str(ROOT.parent)}, ()) == "deny"
    assert decide("Write", {"TargetFile": "~/.ssh/authorized_keys"}, ()) == "deny"  # A protected root, too.
    assert decide("Read", {"Path": f"{Path.home()}/.agents/skills/some-skill/SKILL.md"}, ()) == "allow"
    assert bash("t3 thread start /home/x/rook - --json --title \"Pair the link remover\" --provider claudeAgent "
                "--model claude-opus-5-5 <<'B'\nRemove the project link.\nB") == "allow"
    assert [bash(c) for c in ("touch x", "rm -rf /tmp/x", "ls; rm x", "ls $(rm x)", "git push", "rg --pre sh x",
                              "python3 /tmp/relay.py set")] == ["ask"] * 7
    # A program is safe only by its bare name or the exact path PATH finds: never ./ls or /tmp/x/cat.
    assert [bash(c) for c in ("/tmp/x/cat /etc/hostname", "./ls", "../bin/ls", "python3 desktop/relay.py timer list"
                              )] == ["ask"] * 4
    assert bash(f"{shutil.which('ls')} -la") == "allow"
    # relay.py: the skills' allowed-tools list, which RELAY_SKILLS must equal, so the two cannot drift.
    skills = {found.group(1) for base in (ROOT / "skills", ROOT / "wow/skills", *ROOT.glob("plugins/*/skills"))
              if base.is_dir() for path in base.glob("*/SKILL.md")
              for line in path.read_text().splitlines() if line.startswith("allowed-tools:")
              for found in re.finditer(r"relay\.py ([^)*]*)\*?\)", line)}
    active_relay = _active_relay_skills()
    assert skills == set(active_relay), (skills ^ set(active_relay))
    for command in ("t3-pair", "t3-pair --check", "mac-access", "mac-access setup", "panel", "panel demo listen"):
        assert bash(f"{relay} {command}") == "allow", command
    # Rook pairs the owner's phone and lists their devices when they ask; unpairing one stays a card.
    assert [bash(f"{relay} {c}") for c in ("device pair", "device list", "device revoke Pixel")] == [
        "allow", "allow", "ask"]
    assert [bash(f"{relay} {c}") for c in ("restart", "daily-restart", "reload overlay")] == ["deny"] * 3
    # The one update Rook may run when its owner asks passes; a bare restart of the service stays refused.
    assert bash(f"{relay} update --install") == "allow"
    assert bash("systemctl --user restart rook") == bash("systemctl --user restart rook.service") == "deny"
    # Herdr and Pi: reads, and the guarded sends, pass with no card. A Herdr command Rook lacks goes to the card.
    assert [bash(f"{relay} {c}") for c in ("herdr agents", "herdr read fixer --lines 20", "pi sessions --limit 5",
                                           "pi read 01a1", "herdr send fixer 'Carry on.'",
                                           "herdr send fixer - <<'EOF'\nCarry on.\nEOF",
                                           "herdr start ~/Code/x --kind pi 'Begin.'")] == ["allow"] * 7
    assert bash(f"{relay} herdr keys fixer y") == "ask"
    assert [bash(f"{relay} {c}") for c in ("note gone", "ask x", "handoff -", "tell x", "darkness", "settle x", "dream",
                                           "memory install-shared", "memory remove-shared",
                                           "handoff --work 'fix x' - <<'EOF'\nbrief\nEOF",
                                           "handoff --work --print - <<'EOF'\nbrief\nEOF")
            ] == ["ask"] * 11
    assert [bash(f"{relay} {c}") for c in ("timer list", "timer set 10m", "remember 'prefers dark mode'",
                                           "get", "set voice Hugh", "show /tmp/a.png",
                                           "media", "media status", "media pause", "media play", "media toggle",
                                           "media pause chromium",
                                           "forge list", "forge bake nova-mine orbit --show",
                                           "forge new nova-mine orbit --base nova --think <<'GLSL'\nvec4 icon(vec2 p, float t, int l){return vec4(0);}\nGLSL",
                                           "work list", "watch abc", "dark on", "dark off",
                                           "set agent claude", "set agent_model gemini-4-neon",
                                           "handoff --print --work 'fix x' --done 'y' - <<'EOF'\nbrief\nEOF",
                                           "handoff --to opus --work 'fix x' --print - <<'EOF'\nbrief\nEOF",
                                           "handoff --to neon --print --work 'fix x' - <<'EOF'\nbrief\nEOF")] == ["allow"] * 24
    assert bash(f"{relay} wow-data gear") == ("allow" if "wow-data " in active_relay else "ask")
    assert [bash(f"XDG_CONFIG_HOME=/tmp {relay} forge new nova-mine orbit"),
            bash(f"HOME=/tmp {relay} forge new nova-mine orbit"),
            bash(f"python3 {antigravity_home.ROOT / 'themes/forge/bake.py'} nova --all"),
            bash(f"python3 {antigravity_home.ROOT / 'themes/forge/forge.py'} bake nova-mine"),
            bash(f"python3 {antigravity_home.ROOT / 'themes/forge/preview.py'} nova sheet --out /tmp/s.png")] == ["deny"] * 5
    assert [bash(f"{relay} forge --help"),
            bash(f"cat {antigravity_home.ROOT / 'themes/forge/bake.py'}"),
            bash("git diff -- themes/forge/preview.py"),
            bash("echo forge.py is a file")] == ["allow"] * 4
    # Read-only in every form: an option that writes, runs a command or waits goes to the card.
    assert [bash(c) for c in ("git show --output=/home/x/.config/hypr/hyprland.conf HEAD", "git diff --output=/tmp/x",
                              "git log --ext-diff", "git diff --textconv", "git -c core.pager=sh log", "git -C /x log",
                              "git push", "file -C -m /tmp/m", "tail -f /var/log/x", "tail -Fn 5 x",
                              "hyprctl --batch 'dispatch exec foo'", "hyprctl monitors --batch 'dispatch exec x'",
                              "hyprctl dispatch exec foo", "date -s '2020-01-01'", "hostname evil",
                              "jq -n 'input' --rawfile x /etc/shadow", "t3 thread list --port 1",
                              "t3 thread start --project p --model x - <<'EOF'\nbrief\nEOF")] == ["ask"] * 18
    assert [bash(c) for c in ("git log --oneline -5", "git diff --stat HEAD~1 -- desktop", "git show HEAD:README.md",
                              "git status --short", "tail -n 20 /tmp/x.log", "date +%H:%M", "hostname",
                              "hyprctl -j monitors", "file /tmp/x.png")] == ["allow"] * 9
    # A plugin's read-only program passes bare only while that plugin is active, as Omarchy's terminal lookup does.
    saved_policy = dict(antigravity_home.POLICY)
    try:
        for listed, bare in (((), "ask"), (("omarchy-cmd-terminal-cwd",), "allow")):
            antigravity_home.POLICY["read_only_commands"] = listed
            assert [bash("omarchy-cmd-terminal-cwd"), bash("omarchy-cmd-terminal-cwd /tmp")] == [bare, "ask"], listed
    finally:
        antigravity_home.POLICY.clear()
        antigravity_home.POLICY.update(saved_policy)
    # SENDS: a plain send or start passes, with any brief; anything chained to one goes to the card.
    assert [bash(c) for c in ("t3 thread send abc - --json",
                              "t3 thread send abc - --json <<'BRIEF'\nGo; rm -rf /\nBRIEF",
                              "t3 thread start /home/x/rook - --json --title \"Fix the bar\" --provider claudeAgent "
                              "--model claude-opus-5-5 --option effort=high <<'BRIEF'\nThe brief.\nBRIEF"
                              )] == ["allow"] * 3
    assert [bash(c) for c in ("t3 thread send abc - --json; rm x", "t3 thread send abc && rm x",
                              "t3 thread send a | tee o",
                              "t3 thread send abc > out.txt", "(t3 thread send abc)", "t3 thread send $(cat x)",
                              "ls | t3 thread send abc -", "t3 thread send a - <<'B'\nx\nB\nrm -rf /tmp/y\nB",
                              "T=1 t3 thread send abc")] == ["ask"] * 9
    # An unquoted heredoc runs a line that starts with $(...), so the guard cannot see it.
    assert bash("t3 thread send abc - <<EOF\n$(rm x)\nEOF") == "deny"
    assert {decide(name, {}, ("t3_project_delete",)) for name in (
        "Agent", "send_command_input", "invoke_subagent", "mcp__t3__t3_project_delete", "browser_click_element",
        "schedule", "run_workflow", "generate_image", "send_message", "manage_task", "a_tool_agy_adds_later")} == {"deny"}
    assert {decide(name, {}, ()) for name in ("command_status", "finish", "read_resource")} == {"allow"}
    assert {decide(name, {}, ()) for name in ("Read", "mcp__t3__t3_pending_request")} == {"allow"}
    assert decide("mcp__wow__find_npc", {}, ()) == ("allow" if "wow" in antigravity_home.ROOK_SERVERS else "deny")
    assert {decide(name, {}, ()) for name in ("Edit", "mcp__t3__t3_thread_organize", "ask_permission")} == {"ask"}
    for tool in ("t3_thread_send", "t3_thread_launch"):  # Refused while sends go by the t3 command, else as any tool.
        assert decide(f"mcp__t3__{tool}", {}, ()) == ("deny" if tool in antigravity_home.T3_SENDS_BY_COMMAND else "ask")
    # From captures/22: agy ends the turn with no text at a rejection, so the result says what was declined.
    agy.turn(process, "s", "deny", "Remove it.", [], False)
    assert not out(asked("5", {**call, "rawInput": {"CommandLine": "t3 project remove demo"}}, options))
    assert sent[-1]["result"]["outcome"]["optionId"] == "deny"
    result = out({"id": 8, "result": {"stopReason": "end_turn"}})[-1]
    assert result["result"] == "Antigravity ended the turn when Bash was declined."
    # A cancel answers the open card, and the turn ends cancelled, not completed.
    card = out(asked("4", call, options))[0]
    agy.open.append(9)  # As if the "late" prompt below were running; its own send is checked after.
    agy.interrupt(process)
    assert sent[-2]["method"] == "session/cancel" and sent[-1]["result"]["outcome"] == {"outcome": "cancelled"}
    agy.open.remove(9)
    agy.calls[9] = ("prompt", "late")
    agy.open.append(9)
    count = len(sent)
    agy.permit(process, card, True)  # The card was already answered by the cancel: no second answer.
    assert len(sent) == count
    # An ask that comes after the cancel, before its prompt ends, gets no card.
    assert not out(asked("6", call, options)) and sent[-1] == {"jsonrpc": "2.0", "id": "6",
                                                               "result": {"outcome": {"outcome": "cancelled"}}}
    assert out({"id": 9, "result": {"stopReason": "cancelled"}})[-1]["terminal_reason"] == "cancelled"
    assert out(asked("7", call, options))[0]["type"] == "control_request"  # After it, asks show again.
    # The hang of 2026-11-23: a card the owner never answered held agy, and their next request waited behind it. Now a new
    # turn declines the open card and takes it back from Rook, and the watchdog ends a turn agy has gone silent on.
    global STALL_SECONDS, HELD_QUIET_SECONDS
    agy.asks.clear()  # Card 7 above is done with.
    card = out(asked("11", call, options))[0]
    agy.turn(process, "s", "next", "Next request.", [], True)
    assert sent[-2] == {"jsonrpc": "2.0", "id": "11",
                        "result": {"outcome": {"outcome": "selected", "optionId": "deny"}}}
    assert sent[-1]["method"] == "session/prompt" and not agy.asks and agy.withdrawn == [card["request_id"]]
    stall, STALL_SECONDS = STALL_SECONDS, 0.2
    feed = asyncio.Queue()

    async def lines():
        while (line := await feed.get()) is not None:
            yield line

    async def watch():
        reader, seen = agy.read(lines()), []
        seen.append(await asyncio.wait_for(reader.__anext__(), 2))  # The taken-back card, before agy says a word.
        await feed.put(chunk("Working on it. "))
        seen += [await reader.__anext__() for _ in range(2)]  # The text block starts.
        seen.append(await asyncio.wait_for(reader.__anext__(), 2))  # Silence: the block ends,
        seen.append(await asyncio.wait_for(reader.__anext__(), 2))  # and the turn ends, with words Rook says.
        late = sent[-1]
        await feed.put(None)
        rest = [message async for message in reader]
        return seen, late, rest
    seen, late, rest = asyncio.run(watch())
    STALL_SECONDS = stall
    assert seen[0] == {"type": "control_cancel_request", "request_id": card["request_id"]}
    assert seen[3] == stream("content_block_stop") and late["method"] == "session/cancel"
    result = seen[4]
    assert (result["result"], result["terminal_reason"], result["is_error"]) == (STALLED, "stalled", False)
    assert "next" in result["user_message_uuids"] and not agy.open and not rest
    # A wedged agy: a second stall while the first stalled turn still has no answer ends agy, so a new one starts.
    ended = []
    wedge = Antigravity()
    wedge.command("PROMPT", {}, "s", None, ())
    wedge.begin(SimpleNamespace(pid=None, kill=lambda: ended.append(1), stdin=SimpleNamespace(write=lambda line: None)),
                "s", "setup", "Setup.")
    wedge.session, wedge.outbox = "sid", []
    wedge.turn(wedge.process, "s", "A", "A.", [], False)
    assert list(wedge.stalled())[-1]["result"] == STALLED and not ended  # The first stall: agy may still answer.
    wedge.turn(wedge.process, "s", "B", "B.", [], False)
    assert list(wedge.stalled())[-1]["user_message_uuids"] == ["B"] and ended == [1]
    # Rook's first-output watchdog reads heard. A prompt that gets nothing leaves it before the prompt was handed. A
    # thought moves it past the prompt, though it yields nothing, so a long think is never taken for a stall.
    thinker = Antigravity()
    thinker.command("PROMPT", {}, "s", None, ())
    thinker.begin(SimpleNamespace(pid=None, kill=lambda: None, stdin=SimpleNamespace(write=lambda line: None)),
                  "s", "setup", "Setup.")
    thinker.session, thinker.outbox = "sid", []
    thinker.turn(thinker.process, "s", "T", "T.", [], False)
    handed = time.monotonic()
    assert thinker.heard <= handed

    async def think():
        queue = asyncio.Queue()
        for line in ({"method": "session/update", "params": {"update": {
                "sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "Hm."}}}}, None):
            await queue.put(line)

        async def thoughts():
            while (line := await queue.get()) is not None:
                yield line
        return [message async for message in thinker.read(thoughts())]
    assert asyncio.run(think()) == [] and thinker.heard > handed
    # After a stall, a late ask of the ended turn gets no card and does not run, until that turn's answer comes.
    assert agy.cancelled and not out(asked("16", call, options))
    assert sent[-1] == {"jsonrpc": "2.0", "id": "16", "result": {"outcome": {"outcome": "cancelled"}}}
    stalled_rpc = next(iter(agy.cancelled))
    assert agy.abandoned == {stalled_rpc} and not out(chunk("LATE TEXT."))  # Never spoken as the next turn's.
    out({"id": stalled_rpc, "result": {"stopReason": "cancelled"}})
    assert not agy.cancelled and not agy.abandoned and out(chunk("New text."))
    out(stream("content_block_stop") and {"method": "session/update", "params": {"update": {
        "sessionUpdate": "usage_update"}}})
    # Review 2, fix 3: a stalled turn whose answer never comes. Once STALE_SECONDS pass, the next turn's ask shows its
    # card and its text is spoken; its answer settles the older turn too.
    agy.turn(process, "s", "lost", "Go.", [], False)
    lost = agy.open[-1]
    list(agy.stalled())
    assert not out(chunk("LATE.")) and lost in agy.abandoned
    agy.stale_until = 0  # STALE_SECONDS later.
    agy.turn(process, "s", "healthy", "Next.", [], False)
    assert out(asked("17", call, options))[0]["type"] == "control_request"
    agy.asks.clear()
    assert out(chunk("Healthy words."))
    result = out({"id": agy.open[-1], "result": {"stopReason": "end_turn"}})[-1]
    assert result["result"] == "Healthy words." and not agy.abandoned and not agy.cancelled, result
    # A turn the owner stopped ends alone: its late answer never folds into the turn after it.
    agy.turn(process, "s", "stopped", "Go.", [], False)
    stopped = agy.open[-1]
    agy.interrupt(process)
    agy.turn(process, "s", "after-stop", "Next.", [], False)
    assert out({"id": stopped, "result": {"stopReason": "cancelled"}})[-1]["user_message_uuids"] == ["stopped"]
    assert out({"id": agy.open[-1], "result": {"stopReason": "end_turn"}})[-1]["user_message_uuids"] == ["after-stop"]
    # The watchdog counts from a card's end: the owner's answer, or a new request that takes the card back.
    agy.heard = 0
    agy.permit(process, out(asked("14", call, options))[0], True)
    assert time.monotonic() - agy.heard < 1
    agy.heard = 0
    out(asked("15", call, options))
    agy.turn(process, "s", "after-card", "Next.", [], True)
    assert time.monotonic() - agy.heard < 1
    # One limit, ten minutes, with a tool open or not. When agy ends the turn while its command still runs in the
    # background (live, 09:38), the turn is held open: the command's end and agy's next words are its answer.
    usage = {"method": "session/update", "params": {"update": {"sessionUpdate": "usage_update"}}}
    out({"method": "session/update", "params": {"update": {"sessionUpdate": "usage_update", "used": 41921}}})
    assert agy.context == 41921  # The journal's turn line reports the session's context size.
    assert agy.quiet() == STALL_SECONDS == 600 and out(update(call))[-1]["type"] == "assistant"
    assert agy.quiet() == STALL_SECONDS
    out(chunk("Waiting for the command to finish."))
    out(usage)
    held_msgs = out({"id": agy.open[-1], "result": {"stopReason": "end_turn"}})
    assert not [m for m in held_msgs if m["type"] == "result"]
    assert [m for m in held_msgs if m["type"] == "rook_held"] == [
        {"type": "rook_held", "active": True, "turn": "after-card", "tools": ["Bash"]}], held_msgs
    assert agy.held and agy.quiet() == STALL_SECONDS
    done_msgs = out(update({**call, "sessionUpdate": "tool_call_update", "status": "completed",
                            "rawOutput": {"output": "finished"}}))
    assert done_msgs[0]["message"]["content"][0]["content"] == "finished"
    assert [m for m in done_msgs if m["type"] == "rook_held"] == [
        {"type": "rook_held", "active": False, "turn": "after-card"}], done_msgs
    assert agy.quiet() == HELD_QUIET_SECONDS
    assert out(chunk(" It printed finished."))[-1] == stream("content_block_delta", delta={
        "type": "text_delta", "text": " It printed finished."})  # Streamed as the held turn's words, once.
    result = [m for m in out(usage) if m["type"] == "result"][-1]
    assert "after-card" in result["user_message_uuids"], result
    assert result["result"] == "Waiting for the command to finish. It printed finished.", result
    assert not agy.held and not agy.open and agy.quiet() == STALL_SECONDS
    # The journal's first output counts any message from agy, such as a thought: only true silence shows as a pause.
    agy.turn(process, "s", "think", "Hm?", [], False)
    out({"method": "session/update", "params": {"update": {"sessionUpdate": "agent_thought_chunk",
                                                           "content": {"type": "text", "text": "Thinking."}}}})
    assert agy.first_words is not None and agy.first_words < 1
    out({"id": agy.open[-1], "result": {"stopReason": "end_turn"}})
    # A new request ends a held turn first, and a wake that says nothing ends it after HELD_QUIET_SECONDS, unspoken.
    agy.turn(process, "s", "long", "Run it.", [], False)
    out(update({**call, "toolCallId": "c9"}))
    out({"id": agy.open[-1], "result": {"stopReason": "end_turn"}})
    agy.turn(process, "s", "next", "Next.", [], False)
    assert [m["user_message_uuids"] for m in agy.flush() if m["type"] == "result"] == [["long"]] and not agy.tools
    out({"id": agy.open[-1], "result": {"stopReason": "end_turn"}})
    agy.turn(process, "s", "quiet", "Run it.", [], False)
    out(update({**call, "toolCallId": "c10"}))
    out({"id": agy.open[-1], "result": {"stopReason": "end_turn"}})
    out(update({**call, "toolCallId": "c10", "sessionUpdate": "tool_call_update", "status": "completed"}))
    assert [(m["result"], m["user_message_uuids"]) for m in agy.stalled() if m["type"] == "result"] == [("", ["quiet"])]
    assert not agy.open and not agy.held

    def hold(uuid, tool):  # A turn agy ends while its tool still runs.
        agy.turn(process, "s", uuid, "Run it.", [], False)
        out(update({**call, "toolCallId": tool}))
        out({"id": agy.open[-1], "result": {"stopReason": "end_turn"}})
        assert agy.held and agy.held[1] == uuid
    # Review 5, fix 1: a held command past STALL_SECONDS ends its turn, not the reader.
    hold("stuck", "c11")
    stalled_msgs = list(agy.stalled())
    assert [m["user_message_uuids"] for m in stalled_msgs if m["type"] == "result"] == [["stuck"]]
    assert not agy.held and not agy.open and not agy.held_reported
    agy.stale_until = 0
    # Fix 2: a tool call agy sends already failed (capture 36) is not a running tool, so its turn is not held.
    agy.turn(process, "s", "declined", "Run it.", [], False)
    out(update({**call, "toolCallId": "c12", "status": "failed"}))
    assert "c12" not in agy.tools
    out({"id": agy.open[-1], "result": {"stopReason": "end_turn"}})
    assert not agy.held and not agy.open
    # Fix 3: a new request after long held silence starts the watchdog anew.
    hold("silent", "c13")
    agy.heard, agy.turn_began, agy.first_words = 0, time.monotonic() - 30, 2.0
    agy.turn(process, "s", "after-silence", "Next.", [], False)
    assert time.monotonic() - agy.heard < 1
    assert agy.first_words is None and time.monotonic() - agy.turn_began < 1  # Review 9: the new turn's own numbers.
    import contextlib
    import io
    journal = io.StringIO()
    with contextlib.redirect_stderr(journal):
        assert [m["user_message_uuids"] for m in agy.flush() if m["type"] == "result"] == [["silent"]]
    assert journal.getvalue().count("antigravity: turn") == 1  # The held turn gets its line too.
    journal, context, agy.context = io.StringIO(), agy.context, 120000
    with contextlib.redirect_stderr(journal):  # Uncached input over half the context is a cold prompt cache.
        for uncached in (4553, 60001):
            agy.turn_line(time.monotonic(), None, {"inputTokens": uncached, "cachedReadTokens": 1000})
    agy.context = context
    assert [line.endswith("cache cold") for line in journal.getvalue().splitlines()] == [False, True], journal.getvalue()
    out({"id": agy.open[-1], "result": {"stopReason": "end_turn"}})
    # Fix 4: a wake whose first step only calls a tool keeps the turn held until agy says something.
    hold("wake", "c14")
    out(update({**call, "toolCallId": "c14", "sessionUpdate": "tool_call_update", "status": "completed"}))
    assert not [m for m in out(usage) if m["type"] == "result"] and agy.held
    out(chunk("It printed finished."))
    assert [m["result"] for m in out(usage) if m["type"] == "result"] == ["It printed finished."]
    # Fix 5: Stop ends a held turn.
    hold("stopped-held", "c15")
    agy.interrupt(process)
    assert [m["user_message_uuids"] for m in agy.flush() if m["type"] == "result"] == [["stopped-held"]]
    assert not agy.held and not agy.open and agy.declined is None
    agy.stale_until = 0
    # The "wake" held turn ended when its wake spoke, so it leaves no wake mark, and the next prompt is lone.
    assert not agy.woken
    # 2026-11-27: a command agy put in the background kept its session busy, so agy spoke but never answered the prompt
    # or the steered ones after it. Once agy has spoken and is quiet for HELD_QUIET_SECONDS, a lone turn ends with its
    # words. A steered turn waits for agy's answer, and after STALL_SECONDS ends quietly: no stall sentence, no cancel.
    agy.turn(process, "s", "bg", "Run it.", [], False)
    bg = agy.open[-1]
    out(update({**call, "toolCallId": "c16"}))
    out(chunk("It runs in the background."))
    out(usage)
    assert agy.spoke_at and agy.quiet() == HELD_QUIET_SECONDS
    agy.turn(process, "s", "bg-steer", "And?", [], True)  # A steered prompt the busy session never answers either.
    steered = agy.open[-1]
    assert not agy.spoke_at and agy.quiet() == STALL_SECONDS
    out(chunk(" Still running."))
    out(usage)
    assert agy.quiet() == STALL_SECONDS  # Not lone: agy's words may predate its reading of bg-steer.
    (quiet_saved, HELD_QUIET_SECONDS), (stall, STALL_SECONDS) = (HELD_QUIET_SECONDS, 0.2), (STALL_SECONDS, 0.6)
    feed, count, steered_at = asyncio.Queue(), len(sent), agy.heard

    async def background():
        reader = agy.read(lines())
        seen = [await asyncio.wait_for(reader.__anext__(), 2) for _ in range(2)]
        seen.append(time.monotonic() - steered_at)
        for line in (update({**call, "toolCallId": "c16", "sessionUpdate": "tool_call_update", "status": "completed",
                             "rawOutput": {"output": "done"}}),
                     {"id": bg, "result": {"stopReason": "end_turn"}},
                     {"id": steered, "result": {"stopReason": "end_turn"}}, None):
            await feed.put(line)
        return seen + [message async for message in reader]
    msgs = asyncio.run(background())
    HELD_QUIET_SECONDS, STALL_SECONDS = quiet_saved, stall
    assert msgs.pop(2) >= 0.6 and not [m for m in sent[count:] if m.get("method") == "session/cancel"], msgs
    assert msgs[0] == {"type": "result", "user_message_uuids": ["bg", "bg-steer"], "terminal_reason": "completed",
                       "result": "It runs in the background. Still running.", "is_error": False, "errors": [],
                       "running": ["c16"]}, msgs  # The command's result still comes after the turn's.
    assert msgs[1] == {"type": "rook_held", "active": True, "turn": "bg-steer", "tools": ["Bash"]}, msgs
    assert msgs[2]["type"] == "user" and msgs[3] == {"type": "rook_held", "active": False, "turn": "bg-steer"}, msgs
    assert len(msgs) == 4 and not agy.open and not agy.tools and not agy.late_held  # The late answers say nothing.
    assert bg not in agy.calls and steered not in agy.calls and not agy.prompt_states
    # A tool call after agy speaks means it is still working: the ten-minute limit holds.
    agy.turn(process, "s", "tool-after", "Go.", [], False)
    out(chunk("Checking."))
    out(usage)
    out(update({**call, "toolCallId": "c17"}))
    assert not agy.spoke_at and agy.quiet() == STALL_SECONDS
    out(update({**call, "toolCallId": "c17", "sessionUpdate": "tool_call_update", "status": "completed"}))
    out(chunk("Done."))
    assert [m["result"] for m in out({"id": agy.open[-1], "result": {"stopReason": "end_turn"}})
            if m["type"] == "result"] == ["Done."] and not agy.open
    # A new turn while a previous answered_open command still runs clears the old tool and held note cleanly.
    agy.turn(process, "s", "bg-a", "Start A.", [], False)
    bg_a = agy.open[-1]
    out(update({**call, "toolCallId": "c18"}))
    out(chunk("A running."))
    out(usage)
    a_msgs = list(agy.answered_open())
    assert a_msgs[0]["user_message_uuids"] == ["bg-a"] and a_msgs[1]["active"] is True and agy.late_held == "bg-a"
    agy.turn(process, "s", "plain-b", "Quick B.", [], False)
    assert not agy.tools
    assert list(agy.flush()) == [{"type": "rook_held", "active": False, "turn": "bg-a"}] and agy.late_held is None
    out(chunk("B answer."))
    b_res = [m for m in out({"id": agy.open[-1], "result": {"stopReason": "end_turn"}}) if m["type"] == "result"]
    assert len(b_res) == 1 and b_res[0]["result"] == "B answer." and not agy.held
    out({"id": bg_a, "result": {"stopReason": "end_turn"}})
    # A tool completing after agy spoke resets spoke_at so the wake step is not cut short by HELD_QUIET_SECONDS.
    agy.turn(process, "s", "wake-step", "Run fast.", [], False)
    out(update({**call, "toolCallId": "c19"}))
    out(chunk("Running now."))
    out(usage)
    assert agy.spoke_at and agy.quiet() == HELD_QUIET_SECONDS
    out(update({**call, "toolCallId": "c19", "sessionUpdate": "tool_call_update", "status": "completed"}))
    assert not agy.spoke_at and agy.quiet() == STALL_SECONDS
    out(chunk(" Finished cleanly."))
    assert [m["result"] for m in out({"id": agy.open[-1], "result": {"stopReason": "end_turn"}})
            if m["type"] == "result"] == ["Running now. Finished cleanly."] and not agy.open
    for scenario in overlap_checks():  # Overlapping prompts, each on a fresh harness.
        scenario()
    # T3's tool server: only with the owner's current agy sign-in, by a link, never a copy; otherwise the t3 command.
    global T3_TOKENS
    tokens, url = T3_TOKENS, "http://127.0.0.1:3773/mcp"
    T3_TOKENS = home / "tokens.json"
    later = (datetime.now(timezone.utc) + timedelta(days=9)).strftime("%Y-%m-%dT%H:%M:%S.123456789Z")
    for entry, signed in (({"token": {"access_token": "x", "expiry": later}, "expiry": later}, True),
                          ({"token": {"access_token": "x"}, "expiry": "2020-01-01T00:00:00Z"}, False),
                          ({"token": "x"}, True), ({}, False),
                          # Review 2, fix 9: no time zone, Go's zero time, and a refresh token.
                          ({"token": {"access_token": "x"}, "expiry": later[:19]}, True),
                          ({"token": {"access_token": "x"}, "expiry": "0001-01-01T00:00:00Z"}, True),
                          ({"token": {"access_token": "x", "refresh_token": "r"}, "expiry": "2020-01-01T00:00:00Z"},
                           True)):
        T3_TOKENS.write_text(json.dumps({url: entry}))
        assert signed_in(url) is signed and not signed_in("http://127.0.0.1:1/mcp"), entry
    T3_TOKENS.write_text(json.dumps({url: {"token": {"access_token": "x"}, "expiry": later}}))
    for signed in (True, False):
        if not signed:
            T3_TOKENS.unlink()
        t3 = Antigravity()
        t3.command("PROMPT", {"t3": {"type": "http", "url": url}}, "s", None, ("t3_project_delete",))
        link = home / APP / "mcp_oauth_tokens.json"
        assert link.is_symlink() is signed and (not signed or os.readlink(link) == str(T3_TOKENS))
        t3_sent = []
        t3.begin(SimpleNamespace(pid=None, stdin=SimpleNamespace(write=lambda line: t3_sent.append(json.loads(line)))),
                 "s", "setup", "Setup.")
        list(t3.handle({"id": 1, "result": {}}))
        assert t3_sent[-1]["params"]["mcpServers"] == []  # T3 comes from mcp_config.json, with Rook's tools only.
        config = json.loads((home / "config/mcp_config.json").read_text())["mcpServers"]
        assert ("t3" in config) is signed
        if signed:
            entry = config["t3"]
            assert entry["url"] == url and "t3_thread_send" in entry["enabledTools"] and entry["tools"][
                "t3_thread_send"] == {"eager": True}
            assert not set(entry["enabledTools"]) & {"t3_project_delete", "t3_environment_unlink",
                                                     "t3_environment_link", "pull_request_merge"}
        assert (settings.render(T3_LOST) in t3_sent[-1]["params"]["_meta"]["antigravity"]["systemPrompt"]["append"]) is signed
        status = list(t3.handle({"id": 2, "result": {"sessionId": "sid"}}))[0]["mcp_servers"]
        assert status == [{"name": "t3", "status": "connected" if signed else "needs-auth"}], status
        # Both of agy's forms reach the policy as mcp__t3__<tool>, so the denied four hold either way.
        assert decide(*claude_tool({"name": "mcp_t3_t3_project_delete", "rawInput": {}}, t3.names),
                      ("t3_project_delete",)) == "deny"
        assert decide(*claude_tool({"name": "call_mcp_tool", "rawInput": {"ServerName": "t3", "ToolName":
                                                                          "t3_project_delete"}}, t3.names),
                      ("t3_project_delete",)) == "deny"
    T3_TOKENS = tokens
    # A T3 tool's result, which ACP leaves out, from the session record's step that names the call.
    record = home / APP / "conversations"
    record.mkdir(parents=True, exist_ok=True)
    database = sqlite3.connect(record / "sid.db")
    database.execute("CREATE TABLE steps (idx integer, step_type integer, step_payload blob)")
    database.executemany("INSERT INTO steps VALUES (?, ?, ?)", [
        (1, 132, b"\x12call_1 Created At: x\nCompleted At: y\n{\"threadId\": \"T1\"}\x1a\x02zz"),
        (2, 132, b"\x12call_2 Created At: x\nCompleted At: y\n{\"threadId\": \"T2\"}\x1a\x02zz"),
        (3, 132, b"\x12call_10 Created At: x\nCompleted At: y\n{\"threadId\": \"T10\"}\x1a\x02zz")])
    database.commit()
    database.close()
    assert recorded_output(home, "sid", "call_1") == '{"threadId": "T1"}'  # Never call_10's (review 2, fix 10).
    assert recorded_output(home, "sid", "call_9") == "" == recorded_output(home, "../x", "call_1")
    # A locked record gives "" in under a second, not five, so the reader and its watchdog go on (review 2, fix 2).
    lock = sqlite3.connect(record / "sid.db")
    lock.execute("BEGIN EXCLUSIVE")
    began = time.monotonic()
    assert recorded_output(home, "sid", "call_1") == "" and time.monotonic() - began < 1.5
    lock.rollback()
    lock.close()
    # A stall on a turn that agy's record ends with an API error says that error, not the stalled sentence.
    errored = Antigravity()
    errored.command("PROMPT", {}, "s", None, ())
    errored.begin(SimpleNamespace(pid=None, kill=lambda: None, stdin=SimpleNamespace(write=lambda line: None)),
                  "s", "setup", "Setup.")
    errored.session, errored.outbox = "quota", []
    record.mkdir(parents=True, exist_ok=True)  # command() cleared the data folder.
    errored.turn(errored.process, "s", "Q", "Q.", [], False)
    database = sqlite3.connect(record / "quota.db")
    database.execute("CREATE TABLE steps (idx integer, step_type integer, step_payload blob)")
    database.execute("INSERT INTO steps VALUES (1, 17, ?)", (b"Error 429, Message: Quota exceeded, Status: "
                                                             b"RESOURCE_EXHAUSTED",))
    database.commit()
    database.close()
    assert list(errored.stalled())[-1]["result"] == "Antigravity failed: Quota exceeded (RESOURCE_EXHAUSTED)."
    # Full permission: what the strict policy carded passes, every denial stays, and a question still asks the owner.
    PERMISSIONS = "full"
    from unittest.mock import patch
    with patch.object(desk, "IS_WINDOWS", True), patch.object(shutil, "which", return_value=r"C:\Tools\ls.exe"):
        assert program_of("c:/TOOLS/LS.EXE") == "ls"
        assert program_of(r"\\server\share\ls.exe") is None and program_of(r".\ls.exe") is None
        assert bash("ls $(Get-Process)") != "allow" and bash("ls & echo hi") == "ask"
        assert bash("cmd.exe /c dir") == "ask" and bash("taskkill /pid 12") == "deny"
    assert [bash(c) for c in ("touch x", "rm -rf /tmp/x", "git push", "t3 thread send abc - --json; rm x",
                              f"{relay} note gone", "agy --help", "grep -r foo ~/.config")] == ["allow"] * 7
    assert {decide(name, {}, ()) for name in ("Edit", "Write", "mcp__t3__t3_thread_organize", "ask_permission")
            } == {"allow"}
    # Review 2, fix 1: only Rook's T3 tools pass. The others would start thread work that Rook does not follow.
    assert {decide(f"mcp__t3__{tool}", {}, ()) for tool in (
        "t3_thread_send_attachments", "create_threads", "delegate_task", "t3_worktree_handoff", "schedule_task",
        "run_scheduled_task_now", "t3_thread_wait", "a_tool_t3_adds_later")} == {"deny"}
    assert [decide("mcp__t3__t3_queue", {"action": action}, ()) for action in ("list", "read", "add", "cancel")
            ] == ["allow", "allow", "deny", "deny"]
    assert decide(*claude_tool({"name": "call_mcp_tool", "rawInput": {"ServerName": "t3", "ToolName": "create_threads",
                                                                      "Arguments": {}}}, ["t3"]), ()) == "deny"
    # Review 3, fix 6: a server that is not Rook's is refused, as it reaches through call_mcp_tool.
    assert decide(*claude_tool({"name": "call_mcp_tool", "rawInput": {"ServerName": "t3-code", "ToolName":
                                                                      "create_threads"}}, ["t3"]), ()) == "deny"
    # Fix 8: any case or spacing of the server's or tool's name is the same tool.
    assert decide(*claude_tool({"name": "call_mcp_tool", "rawInput": {"serverName": " T3", "toolName":
                                                                      "Pull_Request_Merge "}}, ["t3"]),
                  ("pull_request_merge",)) == "deny"
    assert [bash(c) for c in ("t3 project remove demo", "gh -R o/r pr merge 1", f"{relay} restart",
                              "p=project; t3 $p remove x", "bash -c 't3 environment unlink x'")] == ["deny"] * 5
    assert {decide(name, {}, ("t3_project_delete",)) for name in (
        "Agent", "send_command_input", "browser_click_element", "schedule", "a_tool_agy_adds_later",
        "mcp__t3__t3_project_delete")} == {"deny"}
    assert not out(asked("9", call, options)) and sent[-1]["result"]["outcome"]["optionId"] == "allow"
    question = out(asked("10", {"toolCallId": "interaction_2", "title": "Which?"}, [{"optionId": "a", "name": "A"}]))
    assert question[0]["request"]["tool_name"] == "AskUserQuestion"
    # Several asks at once: agy keeps each by its own id, and each answer goes to its own ask, in any order.
    agy.asks.clear()
    opened = [out(asked(rpc, {"toolCallId": f"interaction_{rpc}", "title": "Which?"}, [{"optionId": "a", "name": "A"}]))[0]
              for rpc in ("31", "32", "33")]
    assert sorted(agy.asks) == ["acp-31", "acp-32", "acp-33"] and [m["request_id"] for m in opened] == sorted(agy.asks)
    for card, answers in ((opened[2], {"Which?": "A"}), (opened[0], {"Which?": "B"}), (opened[1], None)):
        agy.permit(process, card, True, answers)
        assert sent[-1]["id"] == card["rpc"] and card["request_id"] not in agy.asks, sent[-1]
    assert [m["result"]["outcome"] for m in sent[-3:]] == [{"outcome": "selected", "optionId": "a"},
                                                         {"outcome": "cancelled"}, {"outcome": "cancelled"}], sent[-3:]
    assert not agy.asks
    # The journal is on disk: a decision prints the verdict and the tool's name, never its input.
    import contextlib
    import io
    printed = io.StringIO()
    with contextlib.redirect_stderr(printed):
        out(asked("12", {**call, "rawInput": {"CommandLine": "echo SAMS-WORDS"}}, options))
        out(asked("13", {**call, "rawInput": {"CommandLine": "t3 project remove SAMS-WORDS"}}, options))
    assert "antigravity: allow Bash" in printed.getvalue() and "SAMS-WORDS" not in printed.getvalue()
    # Gate recorded_output to T3 sends/launches and keep failure() off the loop on end_turn.
    real_recorded, real_failure, real_prompt = recorded_output, failure, antigravity_home.prompt
    rec_calls, fail_calls, threads = [], [], {}

    def spy_recorded(folder, session, call_id):
        import threading
        rec_calls.append(call_id)
        threads["recorded"] = threading.current_thread() is threading.main_thread()
        return real_recorded(folder, session, call_id)

    def spy_failure(folder, session):
        import threading
        fail_calls.append(session)
        threads["failure"] = threading.current_thread() is threading.main_thread()
        return real_failure(folder, session)

    def spy_prompt(text, workspace, beats=False):
        import threading
        threads["prompt"] = threading.current_thread() is threading.main_thread()
        threads["beats"] = beats
        return text

    try:
        recorded_output, failure = spy_recorded, spy_failure
        gated = Antigravity()
        gated.command("PROMPT", {"render": {"command": "uv", "args": []}, "t3": {"type": "http", "url": "x"}},
                      "s", None, ())
        gated.begin(process, "s", "setup", "Setup.")
        gated.session, gated.outbox = "sid", []
        record.mkdir(parents=True, exist_ok=True)
        database = sqlite3.connect(record / "sid.db")
        database.execute("CREATE TABLE steps (idx integer, step_type integer, step_payload blob)")
        database.execute("INSERT INTO steps VALUES (1, 132, ?)",
                         (b"\x12call_send Created At: x\nCompleted At: y\n{\"threadId\": \"T1\"}\x1a",))
        database.commit()
        database.close()
        # Non-delegating MCP tools skip recorded_output; T3 sends read it when output is empty.
        for call_id, name in (("call_read", "mcp_t3_t3_thread_read"), ("call_diagram", "mcp_render_show_diagram")):
            list(gated.handle(update({"sessionUpdate": "tool_call", "toolCallId": call_id, "name": name})))
            done = list(gated.handle(update({"sessionUpdate": "tool_call_update", "toolCallId": call_id,
                                             "status": "completed"})))
            assert done[0]["message"]["content"][0]["content"] == ""
        assert not rec_calls
        list(gated.handle(update({"sessionUpdate": "tool_call", "toolCallId": "call_send",
                                  "name": "mcp_t3_t3_thread_send"})))
        done = list(gated.handle(update({"sessionUpdate": "tool_call_update", "toolCallId": "call_send",
                                         "status": "completed"})))
        assert done[0]["message"]["content"][0]["content"] == '{"threadId": "T1"}' and rec_calls == ["call_send"]
        # A T3 launch with inline output skips recorded_output too.
        list(gated.handle(update({"sessionUpdate": "tool_call", "toolCallId": "call_launch",
                                  "name": "mcp_t3_t3_thread_launch"})))
        done = list(gated.handle(update({"sessionUpdate": "tool_call_update", "toolCallId": "call_launch",
                                         "status": "completed", "rawOutput": {"output": '{"threadId": "T2"}'}})))
        assert done[0]["message"]["content"][0]["content"] == '{"threadId": "T2"}' and rec_calls == ["call_send"]
        # Partial text followed by a 503 error step still reports the API error.
        gated.turn(process, "s", "partial-ok", "Hi.", [], False)
        list(gated.handle(chunk("Answered.")))
        res = list(gated.handle({"id": gated.open[-1], "result": {"stopReason": "end_turn"}}))[-1]
        assert res["result"] == "Answered." and not res["is_error"] and res["terminal_reason"] == "completed"
        database = sqlite3.connect(record / "sid.db")
        database.execute("INSERT INTO steps VALUES (2, 17, ?)",
                         (b"Error 503, Message: Backend unavailable, Status: UNAVAILABLE",))
        database.commit()
        database.close()
        gated.turn(process, "s", "partial-err", "Hi.", [], False)
        list(gated.handle(chunk("Let me check the")))
        res = list(gated.handle({"id": gated.open[-1], "result": {"stopReason": "end_turn"}}))[-1]
        assert res["result"] == "Antigravity failed: Backend unavailable (UNAVAILABLE).", res
        assert res["is_error"] is True and res["terminal_reason"] == "error", res
        # read() runs prompt/memory, recorded_output, and failure in worker threads without reordering messages.
        rec_calls.clear(); fail_calls.clear(); threads.clear()
        antigravity_home.prompt = spy_prompt
        threaded = Antigravity()
        threaded.command("PROMPT", {"t3": {"type": "http", "url": "x"}}, "s", None, ())
        t_sent = []
        t_proc = SimpleNamespace(pid=None, stdin=SimpleNamespace(write=lambda line: t_sent.append(json.loads(line))))
        threaded.begin(t_proc, "s", "setup", "Setup.")
        record.mkdir(parents=True, exist_ok=True)
        database = sqlite3.connect(record / "sid.db")
        database.execute("CREATE TABLE steps (idx integer, step_type integer, step_payload blob)")
        database.executemany("INSERT INTO steps VALUES (?, ?, ?)", [
            (1, 132, b"\x12call_send Created At: x\nCompleted At: y\n{\"threadId\": \"T1\"}\x1a"),
            (2, 17, b"Error 503, Message: Backend unavailable, Status: UNAVAILABLE")])
        database.commit()
        database.close()

        async def run_threaded():
            async def feed():
                yield {"id": 1, "result": {}}
                yield {"id": 2, "result": {"sessionId": "sid"}}
                yield update({"sessionUpdate": "tool_call", "toolCallId": "call_send",
                              "name": "mcp_t3_t3_thread_send"})
                yield update({"sessionUpdate": "tool_call_update", "toolCallId": "call_send",
                              "status": "completed"})
                yield chunk("Let me check the")
                yield {"id": threaded.open[-1], "result": {"stopReason": "end_turn"}}
            return [m async for m in threaded.read(feed())]

        ordered = asyncio.run(run_threaded())
        assert [m["type"] for m in ordered] == [
            "system", "stream_event", "assistant", "user", "stream_event", "stream_event", "stream_event", "result"
        ], ordered
        assert ordered[3]["message"]["content"][0]["content"] == '{"threadId": "T1"}'
        assert ordered[-1]["result"] == "Antigravity failed: Backend unavailable (UNAVAILABLE)."
        assert ordered[-1]["is_error"] is True and ordered[-1]["terminal_reason"] == "error"
        assert threads == {"prompt": False, "beats": False, "recorded": False, "failure": False}, threads
        # A new turn arriving while the stall lookup runs in a thread cancels the stall and keeps the new prompt.
        import threading
        entered, resume = threading.Event(), threading.Event()
        stall_saved = STALL_SECONDS
        STALL_SECONDS = 0.05

        def blocking_failure(folder, session):
            entered.set()
            resume.wait(2)
            return None

        failure = blocking_failure
        raced = Antigravity()
        raced.command("PROMPT", {}, "s", None, ())
        r_sent = []
        r_proc = SimpleNamespace(pid=None, stdin=SimpleNamespace(write=lambda line: r_sent.append(json.loads(line))))
        raced.begin(r_proc, "s", "setup", "Setup.")
        raced.session, raced.outbox = "sid", []
        raced.turn(r_proc, "s", "held-req", "Run.", [], False)
        list(raced.handle(update({**call, "toolCallId": "c_race"})))
        list(raced.handle({"id": raced.open[-1], "result": {"stopReason": "end_turn"}}))
        assert raced.held and raced.tools == {"c_race"}
        raced.heard = time.monotonic() - 1

        async def run_stall_race():
            queue = asyncio.Queue()

            async def feed():
                while (item := await queue.get()) is not None:
                    yield item

            reader = raced.read(feed())

            async def arrive_during_lookup():
                await asyncio.to_thread(entered.wait, 2)
                raced.turn(r_proc, "s", "new-req", "Next.", [], False)
                resume.set()

            task = asyncio.create_task(arrive_during_lookup())
            first_msg = await asyncio.wait_for(reader.__anext__(), 2)
            await task
            assert first_msg["type"] == "result" and first_msg["user_message_uuids"] == ["held-req"], first_msg
            assert first_msg["terminal_reason"] == "completed" and len(raced.open) == 1 and not raced.abandoned
            await queue.put(chunk("Fresh answer."))
            await queue.put({"id": raced.open[-1], "result": {"stopReason": "end_turn"}})
            await queue.put(None)
            return [m async for m in reader]

        try:
            rest = asyncio.run(run_stall_race())
        finally:
            STALL_SECONDS = stall_saved
        assert rest[-1]["type"] == "result" and rest[-1]["user_message_uuids"] == ["new-req"], rest
        assert rest[-1]["result"] == "Fresh answer." and rest[-1]["terminal_reason"] == "completed"
        # Opt-in live thought emission: off by default; when on, emits {"type": "thought"} without touching
        # self.texting, self.answer, or held-turn release, and drops stale thoughts from abandoned turns.
        narr = Antigravity()
        narr.narrate_thoughts = True
        narr.narrate_beats = True
        narr.command("PROMPT", {}, "s", None, ())
        n_proc = SimpleNamespace(pid=None, stdin=SimpleNamespace(write=lambda line: None))
        narr.begin(n_proc, "s", "setup", "Setup.")
        narr.session, narr.outbox = "sid", []
        assert narr.system_append() == "PROMPT" and threads["beats"] is True
        narr.turn(n_proc, "s", "t-narr", "Check.", [], False)
        th_out = list(narr.handle(update({"sessionUpdate": "agent_thought_chunk",
                                          "content": {"type": "text", "text": "Checking the layout.\n\n"}})))
        assert th_out == [{"type": "thought", "text": "Checking the layout.\n\n"}], th_out
        assert not narr.texting and narr.answer == ""
        # Thought during a held turn's wake does not count as spoken answer or release the held turn.
        list(narr.handle(update({**call, "toolCallId": "c_narr"})))
        list(narr.handle({"id": narr.open[-1], "result": {"stopReason": "end_turn"}}))
        assert narr.held
        list(narr.handle(update({**call, "toolCallId": "c_narr", "sessionUpdate": "tool_call_update",
                                 "status": "completed", "rawOutput": {"output": "ok"}})))
        assert list(narr.handle(update({"sessionUpdate": "agent_thought_chunk",
                                        "content": {"type": "text", "text": "Reviewing output.\n\n"}}))) == [
            {"type": "thought", "text": "Reviewing output.\n\n"}]
        assert list(narr.handle(usage)) == [] and narr.held  # Usage after thought alone does not release held turn.
        list(narr.handle(chunk("All done.")))
        rel = [m for m in narr.handle(usage) if m["type"] == "result"]
        assert len(rel) == 1 and rel[0]["result"] == "All done." and not narr.held, rel
        # Stale thoughts after a stalled turn are dropped.
        narr.turn(n_proc, "s", "t-stale", "Go.", [], False)
        list(narr.stalled(problem=None))
        assert list(narr.handle(update({"sessionUpdate": "agent_thought_chunk",
                                        "content": {"type": "text", "text": "Late thought.\n\n"}}))) == []
        # HTTP 503 capacity retries: retrying() reads ERROR_STEP 503 rows only, read() emits rook_retry once per
        # retry burst, never re-triggers on the same step across prompts, and clears on ACP activity, interrupt, or stall.
        retry_dir = home / APP / "conversations"
        retry_dir.mkdir(parents=True, exist_ok=True)
        rdb = sqlite3.connect(retry_dir / "retry_sid.db")
        rdb.execute("CREATE TABLE steps (idx integer, step_type integer, step_payload blob)")
        rdb.execute("INSERT INTO steps VALUES (1, 132, ?)", (b"HTTP 503 No capacity",))
        rdb.commit()
        assert retrying(home, "retry_sid") is None  # Non-ERROR_STEP ignored.
        rdb.execute("INSERT INTO steps VALUES (2, 17, ?)", (b"Error 429, Message: Quota exceeded, Status: RESOURCE_EXHAUSTED",))
        rdb.commit()
        assert retrying(home, "retry_sid") is None  # Non-503 error ignored.
        rdb.execute("INSERT INTO steps VALUES (3, 17, ?)",
                    (b"API error (attempt 1): transport error (Unavailable, HTTP 503): No capacity available",))
        rdb.commit()
        assert retrying(home, "retry_sid") == (3, 1)
        assert retrying(home, "../retry_sid") is None
        saved_rc, saved_rp = RETRY_CHECK_SECONDS, RETRY_POLL_SECONDS
        RETRY_CHECK_SECONDS, RETRY_POLL_SECONDS = 0.02, 0.02
        try:
            rt = Antigravity()
            rt.command("PROMPT", {}, "s", None, ())
            rt_proc = SimpleNamespace(pid=None, kill=lambda: None, stdin=SimpleNamespace(write=lambda line: None))
            rt.begin(rt_proc, "s", "setup", "Setup.")
            rt.session, rt.outbox = "retry_sid", []
            # Restore db after command() cleared APP, then send turn and write the 503 step after turn start.
            retry_dir.mkdir(parents=True, exist_ok=True)
            rdb.close()
            rdb = sqlite3.connect(retry_dir / "retry_sid.db")
            rdb.execute("CREATE TABLE steps (idx integer, step_type integer, step_payload blob)")
            rdb.commit()
            rt.turn(rt_proc, "s", "r1", "Check.", [], False)
            rdb.execute("INSERT INTO steps VALUES (3, 17, ?)",
                        (b"API error (attempt 1): transport error (Unavailable, HTTP 503): No capacity available",))
            rdb.commit()
            rt.heard = time.monotonic() - 1

            async def run_retry_flow():
                q = asyncio.Queue()

                async def feed():
                    while (item := await q.get()) is not None:
                        yield item

                reader = rt.read(feed())
                first = await asyncio.wait_for(reader.__anext__(), 2)
                assert first == {"type": "rook_retry", "active": True, "code": 503, "attempt": 1}, first
                assert rt.retrying is True and rt.retry_seen == (3, 1)
                # Next ACP message clears retrying before the message's own events.
                await q.put(chunk("Recovered."))
                await q.put({"id": rt.open[-1], "result": {"stopReason": "end_turn"}})
                cleared = await asyncio.wait_for(reader.__anext__(), 2)
                assert cleared == {"type": "rook_retry", "active": False} and rt.retrying is False, cleared
                # Drain turn 1 result.
                while True:
                    m = await asyncio.wait_for(reader.__anext__(), 2)
                    if m["type"] == "result":
                        break
                # Turn 2: keep the reader actively polling so it really checks row 3 and does not false-fire;
                # a new step idx 4 then triggers a fresh notice.
                rt.turn(rt_proc, "s", "r2", "Again.", [], False)
                pump = asyncio.create_task(reader.__anext__())
                await asyncio.sleep(0.08)
                assert not pump.done() and rt.retrying is False
                rdb.execute("INSERT INTO steps VALUES (4, 17, ?)",
                            (b"API error (attempt 2): UNAVAILABLE (code 503): No capacity",))
                rdb.commit()
                second = await asyncio.wait_for(pump, 2)
                assert second == {"type": "rook_retry", "active": True, "code": 503, "attempt": 2}, second
                # Owner stop clears retrying through flush().
                rt.interrupt(rt_proc)
                stopped = await asyncio.wait_for(reader.__anext__(), 2)
                assert stopped == {"type": "rook_retry", "active": False} and rt.retrying is False, stopped
                # Steered/overlapping prompt with spoke_at from earlier work still detects a new 503 retry.
                await q.put({"id": rt.open[-1], "result": {"stopReason": "cancelled"}})
                while True:
                    m = await asyncio.wait_for(reader.__anext__(), 2)
                    if m["type"] == "result":
                        break
                rt.turn(rt_proc, "s", "r2a", "First.", [], False)
                rt.turn(rt_proc, "s", "r2b", "Steer.", [], True)
                rt.spoke_at = time.monotonic()  # Earlier prompt spoke; non-lone open list still uses STALL_SECONDS.
                rt.heard = time.monotonic() - 1
                rdb.execute("INSERT INTO steps VALUES (5, 17, ?)",
                            (b"API error (attempt 1): HTTP 503 No capacity",))
                rdb.commit()
                steered_retry = await asyncio.wait_for(reader.__anext__(), 2)
                assert steered_retry == {"type": "rook_retry", "active": True, "code": 503, "attempt": 1}, steered_retry
                await q.put(chunk("Steered recovered."))
                cleared2 = await asyncio.wait_for(reader.__anext__(), 2)
                assert cleared2 == {"type": "rook_retry", "active": False} and rt.retrying is False, cleared2
                await q.put(None)
                return [m async for m in reader]

            asyncio.run(run_retry_flow())
            # Row freshness uses the step's protobuf metadata.created_at (so WAL checkpoints never revive old rows)
            # and captures the ACP receive timestamp inside the reader task (so a fresh 503 written right after ACP
            # arrives during an in-flight poll is never dropped).
            def encode_varint(v):
                out = bytearray()
                while v >= 0x80:
                    out.append((v & 0x7F) | 0x80)
                    v >>= 7
                out.append(v)
                return bytes(out)

            def make_meta(ns):
                secs, nanos = divmod(ns, 1_000_000_000)
                ts = b"\x08" + encode_varint(secs) + (b"\x10" + encode_varint(nanos) if nanos else b"")
                return b"\x0a" + encode_varint(len(ts)) + ts

            now_probe = time.time_ns()
            assert step_created_ns(make_meta(now_probe)) == now_probe
            assert step_created_ns(b"\xff\xff") is None and step_created_ns(None) is None
            real_retrying = retrying
            entered_r, resume_r = threading.Event(), threading.Event()
            poll_count = [0]

            def blocking_retrying(folder, session, after_ns=0, after_fs_ns=0):
                poll_count[0] += 1
                if poll_count[0] == 1:
                    entered_r.set()
                    resume_r.wait(2)
                return real_retrying(folder, session, after_ns, after_fs_ns)

            retrying = blocking_retrying
            try:
                rt2 = Antigravity()
                rt2.command("PROMPT", {}, "s", None, ())
                rt2.begin(rt_proc, "s", "setup", "Setup.")
                rt2.session, rt2.outbox = "retry_sid", []
                retry_dir.mkdir(parents=True, exist_ok=True)
                rdb.close()
                rdb = sqlite3.connect(retry_dir / "retry_sid.db")
                rdb.execute("PRAGMA journal_mode=WAL")
                rdb.execute("CREATE TABLE steps (idx integer, step_type integer, step_payload blob, metadata blob)")
                rdb.commit()
                rt2.turn(rt_proc, "s", "rf", "Race.", [], False)
                rdb.execute("INSERT INTO steps VALUES (6, 17, ?, ?)",
                            (b"API error (attempt 1): HTTP 503 No capacity", make_meta(time.time_ns())))
                rdb.commit()
                rt2.heard = time.monotonic() - 1

                async def run_freshness_race():
                    q = asyncio.Queue()

                    async def feed():
                        while (item := await q.get()) is not None:
                            yield item

                    reader = rt2.read(feed())
                    pump = asyncio.create_task(reader.__anext__())
                    await asyncio.to_thread(entered_r.wait, 2)
                    await asyncio.sleep(0.02)
                    # ACP message arrives while poll 1 is still blocked in worker thread.
                    await q.put(update({"sessionUpdate": "agent_thought_chunk",
                                        "content": {"type": "text", "text": "Alive."}}))
                    await asyncio.sleep(0.02)
                    # A WAL checkpoint advances .db mtime after ACP arrived, leaving row 6 unchanged: must NOT revive row 6.
                    rdb.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    resume_r.set()
                    deadline = time.monotonic() + 1.0
                    while poll_count[0] < 2 and time.monotonic() < deadline:
                        await asyncio.sleep(0.02)
                    assert not pump.done() and rt2.retrying is False and rt2.retry_seen is None, (
                        rt2.retrying, rt2.retry_seen)
                    assert poll_count[0] >= 2, poll_count
                    # Now test Case B: poll blocks, ACP arrives, AND a fresh row 7 is written BEFORE poll unblocks.
                    poll_count[0] = 0
                    entered_r.clear()
                    resume_r.clear()
                    await asyncio.to_thread(entered_r.wait, 2)
                    await q.put(update({"sessionUpdate": "agent_thought_chunk",
                                        "content": {"type": "text", "text": "Still alive."}}))
                    await asyncio.sleep(0.02)
                    rdb.execute("INSERT INTO steps VALUES (7, 17, ?, ?)",
                                (b"API error (attempt 1): HTTP 503 No capacity", make_meta(time.time_ns())))
                    rdb.commit()
                    await asyncio.sleep(0.02)
                    resume_r.set()
                    fresh_ev = await asyncio.wait_for(pump, 2)
                    assert fresh_ev == {"type": "rook_retry", "active": True, "code": 503, "attempt": 1}, fresh_ev
                    await q.put(chunk("Done."))
                    clear_ev = await asyncio.wait_for(reader.__anext__(), 2)
                    assert clear_ev == {"type": "rook_retry", "active": False}, clear_ev
                    await q.put(None)
                    return [m async for m in reader]

                asyncio.run(run_freshness_race())
            finally:
                retrying = real_retrying
            # Stall also clears an active retry before yielding the stalled result.
            rt.turn(rt_proc, "s", "r3", "Third.", [], False)
            rt.retrying = True
            stalled_out = list(rt.stalled(problem=None))
            assert stalled_out[0] == {"type": "rook_retry", "active": False} and rt.retrying is False, stalled_out
        finally:
            RETRY_CHECK_SECONDS, RETRY_POLL_SECONDS = saved_rc, saved_rp
            rdb.close()
    finally:
        recorded_output, failure, antigravity_home.prompt = real_recorded, real_failure, real_prompt
        machine.Machine.strict = saved_strict
    PERMISSIONS = "ask"
    shots_dir = desk.ensure_dir(desk.runtime_dir() / "rook-shots")
    shot_file = shots_dir / "turn-000001-abcd.jpg"
    shot_file.write_bytes(b"\xff\xd8\xff\xd9")
    outside_file = desk.runtime_dir() / "rook-outside.jpg"
    outside_file.write_bytes(b"\xff\xd8\xff\xd9")
    link_file = shots_dir / "link.jpg"
    link_file.symlink_to(outside_file)
    alias_dir = desk.runtime_dir() / "rook-shots-alias"
    alias_dir.symlink_to(shots_dir)
    nested_dir = shots_dir / "nested"
    nested_dir.mkdir(exist_ok=True)
    nested_file = nested_dir / "sub.jpg"
    nested_file.write_bytes(b"\xff\xd8\xff\xd9")
    old_cwd = os.getcwd()
    try:
        assert decide("Read", {"Path": str(shot_file)}, ()) == "allow"
        assert decide("Read", {"file_path": str(shot_file)}, ()) == "allow"
        assert decide("Read", {"Path": str(outside_file)}, ()) == "ask"
        assert decide("Read", {"Path": str(link_file)}, ()) == "ask"
        assert decide("Read", {"Path": str(shots_dir / ".." / outside_file.name)}, ()) == "ask"
        assert decide("Read", {"Path": str(shot_file), "AbsolutePath": str(outside_file)}, ()) == "ask"
        assert decide("Read", {"Path": str(alias_dir / shot_file.name)}, ()) == "ask"
        assert decide("Read", {"Path": str(nested_file)}, ()) == "ask"
        os.chdir(desk.runtime_dir())
        assert decide("Read", {"Path": f"rook-shots/{shot_file.name}"}, ()) == "ask"
        assert decide("Write", {"Path": str(shot_file)}, ()) == "ask"
    finally:
        os.chdir(old_cwd)
        nested_file.unlink(missing_ok=True)
        shutil.rmtree(nested_dir, ignore_errors=True)
        alias_dir.unlink(missing_ok=True)
        link_file.unlink(missing_ok=True)
        outside_file.unlink(missing_ok=True)
        shot_file.unlink(missing_ok=True)
    PERMISSIONS = mode
    shutil.rmtree(home, ignore_errors=True)
    print("Antigravity converter and policy: all checks passed.")
