"""Rook's model routing: the catalog shipped in models.toml, the owner's sparse overrides in ~/.config/rook/models.toml,
and each role's pick among the providers installed here. Commands look it up on demand; no turn carries it."""
import json
from pathlib import Path
import re
import shutil
import sys
import tomllib

import desk
import settings
from settings import CONFIG, atomic_write_text

SHIPPED = Path(__file__).resolve().with_name("models.toml")  # Rook's defaults, updated by releases. Never written.
OWN = desk.LazyPath(lambda: CONFIG.with_name("models.toml"))  # The owner's overrides, key by key.
RELAY = Path(__file__).resolve().with_name("relay.py")
ACP = desk.LazyPath(lambda: Path.home() / ".t3/tools/antigravity-acp")  # T3 Code's own Antigravity bridge, which runs without agy on PATH.
# The roles whose pick must differ from the family of the role that did the work, when another family is here.
DIFFERS = {"checker": "build", "pr_review": "build", "plan_review": "plan_lead"}
EXTRA_EFFORTS = {"claudeAgent": ("ultrathink",), "codex": ("ultra",)}  # Above max, as models.md's voice rules name them.
USAGE = ("Usage: relay.py models | models pick ROLE|FAMILY[:EFFORT] [--for t3|herdr] | models brief | "
         "models set ROLE \"FAMILY:EFFORT,...\"")


def load(own=None):
    """The shipped catalog with the owner's file merged over it, key by key: a table row the owner gives merges into
    Rook's row, and a role's list replaces Rook's. An unreadable owner file stops the command with its reason."""
    data = tomllib.loads(SHIPPED.read_text())
    path = OWN if own is None else own
    try:
        mine = tomllib.loads(path.read_text())
    except FileNotFoundError:
        return data
    except (OSError, ValueError) as error:
        sys.exit(f"{path} is not readable TOML ({error}). Fix it, or remove it to use Rook's defaults.")
    for table, rows in mine.items():
        if isinstance(rows, dict) and isinstance(data.get(table), dict):
            for key, value in rows.items():
                old = data[table].get(key)
                data[table][key] = {**old, **value} if isinstance(old, dict) and isinstance(value, dict) else value
    return data


def available(data, which=shutil.which, acp=None):
    """The providers that run here: an explicit available = true or false decides, else the provider's CLI on PATH,
    or for Antigravity T3 Code's own bridge."""
    bridge = ACP if acp is None else acp
    return {name for name, row in data["providers"].items()
            if row.get("available", bool(which(row["cli"])) or name == "antigravity" and bridge.exists())}


def efforts(data, family):
    """The effort levels a family takes: Rook's scale and its provider's extra level, up to the family's max_effort."""
    row = data["families"][family]
    levels = [*settings.EFFORTS, *EXTRA_EFFORTS.get(row["provider"], ())]
    top = row.get("max_effort")
    return levels[:levels.index(top) + 1] if top in levels else levels


def candidate(data, text):
    """One "family[:effort]" as (family, effort), with high as the default effort. Raise ValueError with the reason."""
    family, _, effort = text.strip().lower().partition(":")
    if family not in data["families"]:
        raise ValueError(f"{family or text!r} is not a model family or role. Families: {', '.join(data['families'])}. "
                         f"Roles: {', '.join(data['roles'])}.")
    effort = effort or "high"
    if effort not in efforts(data, family):
        raise ValueError(f"{data['families'][family]['spoken']} takes the efforts {', '.join(efforts(data, family))}, "
                         f"not {effort}.")
    return family, effort


def pick(data, family, effort, fresh=False, following=None):
    """Everything a launch needs for one family at one effort."""
    row = data["families"][family]
    provider = data["providers"][row["provider"]]
    return {"family": family, "effort": effort, "provider": row["provider"], "id": row["id"], "spoken": row["spoken"],
            "option": provider["option"], "herdr": provider["herdr"], "note": row.get("note"), "fresh_context": fresh,
            "next": following}


def candidates(data, role, have):
    """A role's candidates whose provider runs here, in order, as (family, effort)."""
    found = [candidate(data, text) for text in data["roles"][role]]
    return [c for c in found if data["families"][c[0]]["provider"] in have]


def resolve(data, role, have, against=None):
    """A role's pick: its first candidate here. A differs role takes the first whose family did not do the work
    (against, else the pick of the role it differs from), or the first in a fresh context when none differs. None when
    no provider here runs the role. next is the following candidate, for a launch that fails."""
    found = candidates(data, role, have)
    if not found:
        return None
    if role in DIFFERS:
        base = against or (resolve(data, DIFFERS[role], have) or {}).get("family")
        other = [c for c in found if c[0] != base]
        if not other:
            return pick(data, *found[0], fresh=True)
        found = other
    return pick(data, *found[0], following=pick(data, *found[1]) if len(found) > 1 else None)


def lookup(data, text, have):
    """A role's pick, or a family's, from "role|family[:effort]". Raise ValueError with the reason."""
    name, _, effort = text.strip().lower().partition(":")
    if name not in data["roles"]:
        return pick(data, *candidate(data, text))
    chosen = resolve(data, name, have)
    if chosen is None:
        raise ValueError(f"No provider installed here runs {name}. Its models are {', '.join(data['roles'][name])}.")
    if effort:
        chosen["effort"] = candidate(data, f"{chosen['family']}:{effort}")[1]
    return chosen


def said(chosen):
    """A pick as a person says it, such as "Opus 5.5 high"."""
    return f"{chosen['spoken']} {chosen['effort']}"


def selection(chosen):
    """T3's modelSelection for a pick."""
    return {"instanceId": chosen["provider"], "model": chosen["id"],
            "options": [{"id": chosen["option"], "value": chosen["effort"]}]}


def pick_lines(chosen, where=None):
    """The lines a launch copies: the model, then T3's modelSelection and t3 flags, Herdr's flags, and the fallback."""
    lines = [f"Model: {said(chosen)}" + (", in a fresh context, since no other model here differs from the one that "
                                         "did the work" if chosen["fresh_context"] else "")
             + (f". Note: {chosen['spoken']} is {chosen['note']}" if chosen["note"] else "") + "."]
    if where in (None, "t3"):
        lines += [f"modelSelection: {json.dumps(selection(chosen))}",
                  f"t3: --provider {chosen['provider']} --model {chosen['id']} --option {chosen['option']}={chosen['effort']}"]
    if where in (None, "herdr"):
        lines.append(f"herdr: --kind {chosen['herdr']} --model {chosen['id']} --effort {chosen['effort']}")
    if chosen["next"]:
        lines.append(f"Next if it fails: {said(chosen['next'])}.")
    return lines


def render_brief_block(data=None, have=None):
    """The compact model routing block stamped into a new starter's brief, from this machine's providers. A differs
    role gives its ordered candidates with the rule in words, so a thread never checks its own work."""
    data = load() if data is None else data
    have = available(data) if have is None else have

    def name(role, **kwargs):
        chosen = resolve(data, role, have, **kwargs)
        return ("a fresh-context " if chosen["fresh_context"] else "") + said(chosen) if chosen else "none installed here"

    def first_of(role):
        found = [pick(data, *c) for c in candidates(data, role, have)]
        if not found:
            return "none installed here"
        if len({c["family"] for c in found}) == 1:
            return f"{said(found[0])}, in a fresh context that did not see the work"
        return f"first of {', '.join(said(c) for c in found)} that did not do the work"

    singles = []
    for pair in ((("build", "Build"), ("design_ui", "UI design")), (("design_3d", "3D design"),),
                 (("backend", "Backend with no AI in it"),), (("writing", "Writing"), ("ml", "machine learning")),
                 (("bulk", "Bulk fixes"), ("research", "research")), (("research_swarm", "Research swarms"),)):
        picks = [name(role) for role, _ in pair]
        if len(set(picks)) == 1:
            singles.append(f"{' and '.join(label for _, label in pair)}: {picks[0]}.")
        else:
            singles += [f"{label[0].upper() + label[1:]}: {chosen}." for (_, label), chosen in zip(pair, picks)]
    lead = resolve(data, "plan_lead", have)
    lines = ["## Model routing", "",
             "Rook's routes for the models installed on this machine, for your subagents and any thread you start. "
             "A model the owner names for one run wins.",
             " ".join(singles),
             f"Post-work checker: {first_of('checker')}.",
             f"Pre-PR review: {first_of('pr_review')}.",
             f"Planning: {name('plan_lead')} writes the plan, {name('plan_review', against=lead and lead['family'])} "
             f"reviews and adds notes, {lead['spoken'] if lead else 'the plan lead'} settles consensus and finalizes, "
             f"{name('build')} orchestrates implementation."]
    if {data["families"]["opus"]["provider"], data["families"]["neon"]["provider"]} <= have:
        lines.append(f"Work that mixes Opus and Neon: {name('orchestrate_mixed')} may coordinate both from above.")
    lines.append(f"Run `{sys.executable} {RELAY} models brief` anytime to refresh these routes after a Rook update.")
    return "\n".join(lines)


def summary(data, have):
    """Every role's pick here, the cost notes, and how to change a role."""
    lines = [f"Providers here: {', '.join(p for p in data['providers'] if p in have) or 'none'}."]
    for role in data["roles"]:
        chosen = resolve(data, role, have)
        lines.append(f"{role}: " + ((said(chosen) + (", in a fresh context" if chosen["fresh_context"] else ""))
                                    if chosen else "no installed provider runs it") + ".")
    lines += [f"{row['spoken']} is {row['note']}." for row in data["families"].values() if row.get("note")]
    lines.append(f"Change a role with relay.py models set ROLE \"family:effort,...\", or edit {OWN}.")
    return "\n".join(lines)


def set_role(role, value, own=None):
    """Save one role's candidates in the owner's file. Only that role's one-line list under [roles] changes, or the
    line is added; comments and every other line stay. The new file must parse to exactly the old one with that role
    changed, or nothing is written. Return one line."""
    path = OWN if own is None else own
    data = load(path)
    if role not in data["roles"]:
        sys.exit(f"{role!r} is not a role. Roles: {', '.join(data['roles'])}.")
    try:
        picks = [candidate(data, part) for part in value.split(",") if part.strip()]
    except ValueError as error:
        sys.exit(f"{error} Nothing changed.")
    if not picks:
        sys.exit("Give at least one family:effort, such as \"sol:high,opus:high\".")
    items = [f"{family}:{effort}" for family, effort in picks]
    text = path.read_text() if path.exists() else ""
    before = tomllib.loads(text)
    line = f"{role} = {json.dumps(items)}"
    lines = text.splitlines()
    start = next((i for i, row in enumerate(lines) if re.fullmatch(r"\s*\[roles\]\s*(#.*)?", row)), None)
    if start is None:
        new = text.rstrip("\n") + ("\n\n" if text.strip() else "") + f"[roles]\n{line}\n"
    else:
        end = next((i for i in range(start + 1, len(lines)) if re.match(r"\s*\[", lines[i])), len(lines))
        at = next((i for i in range(start + 1, end) if re.match(rf"\s*{re.escape(role)}\s*=", lines[i])), None)
        if at is None:
            lines.insert(max(i for i in range(start, end) if lines[i].strip()) + 1, line)
        else:
            kept = re.fullmatch(rf"\s*{re.escape(role)}\s*=\s*\[[^\]]*\]\s*(#.*)?", lines[at])
            if not kept:
                sys.exit(f"{role} in {path} is not a one-line list, so Rook changed nothing. Edit that line yourself.")
            lines[at] = line + (f"  {kept.group(1)}" if kept.group(1) else "")
        new = "\n".join(lines) + "\n"
    try:
        after = tomllib.loads(new)
    except ValueError:
        after = None
    if after != {**before, "roles": {**before.get("roles", {}), role: items}}:
        sys.exit(f"Rook could not change {role} in {path} without touching another key, so it changed nothing. "
                 "Edit the file yourself.")
    atomic_write_text(path, new)
    return f"Saved {role}: {', '.join(said(pick(data, *p)) for p in picks)}, in {path}. New threads use it from now on."


def command(argv):
    """relay.py models: the summary, a pick, the brief block, or a saved role."""
    if argv[:1] == ["set"]:
        if len(argv) != 3:
            sys.exit(USAGE)
        print(set_role(argv[1], argv[2]))
        return
    data = load()
    have = available(data)
    if not argv:
        print(summary(data, have))
    elif argv == ["brief"]:
        print(render_brief_block(data, have))
    elif argv[:1] == ["pick"]:
        args, where = argv[1:], None
        if "--for" in args:
            at = args.index("--for")
            where, args = (args[at + 1] if at + 1 < len(args) else ""), args[:at] + args[at + 2:]
        if len(args) != 1 or where not in (None, "t3", "herdr"):
            sys.exit(USAGE)
        try:
            print("\n".join(pick_lines(lookup(data, args[0], have), where)))
        except ValueError as error:
            sys.exit(str(error))
    else:
        sys.exit(USAGE)


def check():
    """Self-check the routing on the shipped catalog in five provider setups, the pick, the brief block, the
    comment-safe set, and available = false, in a scratch folder only."""
    import tempfile
    data = load(Path("/nonexistent/models.toml"))
    every = {"claudeAgent", "codex", "antigravity"}

    def got(have, role, **kwargs):
        chosen = resolve(data, role, have, **kwargs)
        return chosen and (chosen["family"], chosen["effort"]) + (("fresh",) if chosen["fresh_context"] else ())

    setups = {
        "all three": (every, {"build": "opus", "lead": "opus", "designer": "opus", "architect": "neon",
                              "writing": "neon", "ml": "neon", "backend": "sol", "checker": "neon", "pr_review": "neon",
                              "plan_lead": "fable", "plan_review": "astra", "bulk": "terra", "research": "terra",
                              "research_swarm": ("luna", "max")}),
        "Claude and Codex": ({"claudeAgent", "codex"}, {"build": "opus", "lead": "opus", "architect": "opus",
                                                         "designer": "opus", "backend": "sol", "checker": "sol",
                                                         "pr_review": "astra", "plan_lead": "fable", "plan_review": "astra",
                                                         "bulk": "terra", "research": "terra",
                                                         "research_swarm": ("luna", "max")}),
        "Codex only": ({"codex"}, {"build": "sol", "lead": "sol", "backend": "sol", "writing": "sol", "ml": "sol",
                                   "design_3d": "astra", "designer": "astra", "architect": "astra", "plan_lead": "astra",
                                   "plan_review": "sol", "checker": "terra", "pr_review": "astra", "bulk": "terra",
                                   "research": "terra", "research_swarm": ("luna", "max")}),
        "Claude only": ({"claudeAgent"}, {"build": "opus", "lead": "opus", "architect": "opus", "designer": "opus",
                                          "backend": "opus", "plan_lead": "fable", "plan_review": "opus",
                                          "checker": ("opus", "high", "fresh"), "pr_review": ("opus", "high", "fresh"),
                                          "bulk": "sonnet", "research": "sonnet", "research_swarm": "sonnet"}),
        "Gemini only": ({"antigravity"}, {"build": "neon", "lead": "neon", "architect": "neon", "designer": "neon",
                                          "plan_lead": "neon", "checker": ("neon", "high", "fresh"),
                                          "pr_review": ("neon", "high", "fresh"), "plan_review": ("neon", "high", "fresh"),
                                          "bulk": ("neon", "medium"), "research": ("neon", "medium"),
                                          "research_swarm": ("neon", "medium")}),
    }
    for setup, (have, expected) in setups.items():
        for role, want in expected.items():
            want = (want, "high") if isinstance(want, str) else want
            assert got(have, role) == want, (setup, role, got(have, role), want)
        for role in DIFFERS:  # The differs rule: another family when one is here, else a fresh context of the same.
            chosen, base = resolve(data, role, have), resolve(data, DIFFERS[role], have)
            assert chosen["fresh_context"] or chosen["family"] != base["family"], (setup, role)
    # Against a named builder: the checker and the reviewer never take the family that did the work.
    assert got(every, "checker", against="neon") == ("sol", "high")
    assert got(every, "pr_review", against="sol") == ("opus", "high")
    assert got(every, "pr_review", against="opus") == ("neon", "high")
    assert got({"claudeAgent", "codex"}, "checker", against="sol") == ("terra", "high")
    assert got({"claudeAgent", "codex"}, "pr_review", against="opus") == ("astra", "high")
    assert got(set(), "build") is None
    # pick: a role, a family, a family at an effort, a role at an effort, and refusals with their reasons.
    assert (lookup(data, "sol", every)["id"], lookup(data, "sol", every)["effort"]) == ("gpt-6.2-sol", "high")
    assert lookup(data, "Sol:xhigh", every)["effort"] == "xhigh" and lookup(data, "build:medium", every)["effort"] == "medium"
    assert lookup(data, "sol:ultra", every)["effort"] == "ultra" and lookup(data, "opus:ultrathink", every)
    for bad, words in (("luna:ultra", "Luna 6 takes the efforts low, medium, high, xhigh, max, not ultra"),
                       ("neon:max", "not max"), ("gpt", "'gpt' is not a model family or role"),
                       ("checker:huge", "not huge")):
        try:
            lookup(data, bad, every)
            raise AssertionError(bad)
        except ValueError as error:
            assert words in str(error), (bad, error)
    try:
        lookup(data, "research_swarm", set())
        raise AssertionError("nothing here")
    except ValueError as error:
        assert "No provider installed here runs research_swarm" in str(error), error
    lines = pick_lines(lookup(data, "terra", every))
    assert lines == ["Model: Terra 6.1 high.",
                     'modelSelection: {"instanceId": "codex", "model": "gpt-6.1-terra", "options": '
                     '[{"id": "reasoningEffort", "value": "high"}]}',
                     "t3: --provider codex --model gpt-6.1-terra --option reasoningEffort=high",
                     "herdr: --kind codex --model gpt-6.1-terra --effort high"], lines
    lines = pick_lines(lookup(data, "build", every), "herdr")
    assert lines == ["Model: Opus 5.5 high.", "herdr: --kind claude --model claude-opus-5-5 --effort high",
                     "Next if it fails: Neon high."], lines
    assert "Note: Fable 5.2 is expensive" in pick_lines(lookup(data, "plan_lead", every))[0]
    assert "fresh context" in pick_lines(lookup(data, "checker", {"claudeAgent"}))[0]
    assert pick_lines(lookup(data, "neon", every), "t3")[1].endswith('[{"id": "thought_level", "value": "high"}]}')
    # The brief block: single picks, ordered candidates for the differs roles, the planning line, and the mixed line
    # only when Opus and Neon are both here.
    block = render_brief_block(data, every)
    for words in ("## Model routing", "Build and UI design: Opus 5.5 high.", "3D design: Opus 5.5 high.",
                  "Backend with no AI in it: Sol 6.2 high.", "Writing and machine learning: Neon high.",
                  "Bulk fixes and research: Terra 6.1 high.", "Research swarms: Luna 6 max.",
                  "Post-work checker: first of Neon high, Sol 6.2 high, Terra 6.1 high, Opus 5.5 high that did not do "
                  "the work.", "Pre-PR review: first of Opus 5.5 high, Neon high, Astra 6.2 high, Sol 6.2 high that did "
                  "not do the work.", "Planning: Fable 5.2 high writes the plan, Astra 6.2 high reviews and adds notes, "
                  "Fable 5.2 settles consensus and finalizes, Opus 5.5 high orchestrates implementation.",
                  "Work that mixes Opus and Neon: Fable 5.2 high may coordinate both", "models brief` anytime"):
        assert words in block, (words, block)
    assert len(block.splitlines()) <= 10 and "⟦" not in block, block
    alone = render_brief_block(data, {"claudeAgent"})
    assert "Post-work checker: Opus 5.5 high, in a fresh context that did not see the work." in alone, alone
    assert "Planning: Fable 5.2 high writes the plan, Opus 5.5 high reviews" in alone and "mixes" not in alone, alone
    gemini = render_brief_block(data, {"antigravity"})
    assert "a fresh-context Neon high reviews" in gemini and "Bulk fixes and research: Neon medium." in gemini, gemini
    assert "Work that mixes" not in render_brief_block(data, {"claudeAgent", "codex"})
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder)
        own = base / "models.toml"
        assert own != OWN and OWN.parent != base, "The check writes only in its scratch folder."
        # available: the CLI on PATH, T3's Antigravity bridge, and available = false over an installed CLI.
        assert available(data, which=lambda cli: None, acp=base / "acp") == set()
        assert available(data, which=lambda cli: f"/bin/{cli}", acp=base / "acp") == every
        (base / "acp").touch()
        assert available(data, which=lambda cli: None, acp=base / "acp") == {"antigravity"}
        own.write_text("# Mine.\n[providers.codex]\navailable = false\n\n[providers.claudeAgent]\navailable = true\n")
        mine = load(own)
        assert mine["providers"]["codex"] == {**data["providers"]["codex"], "available": False}, mine["providers"]
        assert available(mine, which=lambda cli: f"/bin/{cli}", acp=base / "none") == {"claudeAgent", "antigravity"}
        assert available(mine, which=lambda cli: None, acp=base / "none") == {"claudeAgent"}
        # set: comments and other keys stay, the line is replaced in place or added, and the file parses back.
        own.write_text("# The owner's routes.\n[roles]\n# Reviews.\npr_review = [\"sol:high\"]  # since Monday\n\n"
                       "[providers.codex]\navailable = false\n")
        assert "Saved checker: Sol 6.2 high, Opus 5.5 xhigh" in set_role("checker", "sol, opus:xhigh", own)
        text = own.read_text()
        assert text == ("# The owner's routes.\n[roles]\n# Reviews.\npr_review = [\"sol:high\"]  # since Monday\n"
                        "checker = [\"sol:high\", \"opus:xhigh\"]\n\n[providers.codex]\navailable = false\n"), text
        set_role("pr_review", "neon:high", own)
        assert "pr_review = [\"neon:high\"]  # since Monday\n" in own.read_text()
        assert load(own)["roles"]["pr_review"] == ["neon:high"] and load(own)["roles"]["build"] == data["roles"]["build"]
        assert load(own)["providers"]["codex"]["available"] is False
        own.write_text("# Only a comment.\n")
        set_role("build", "neon", own)
        assert own.read_text() == "# Only a comment.\n\n[roles]\nbuild = [\"neon:high\"]\n", own.read_text()
        own.unlink()
        set_role("bulk", "sonnet:medium", own)
        assert own.read_text() == "[roles]\nbulk = [\"sonnet:medium\"]\n" and own.stat().st_mode & 0o777 == 0o600
        # Refusals: each leaves the file as it was.
        for setup, args, words in (
                ("roles = { build = [\"opus:high\"] }\n", ("checker", "sol"), "without touching another key"),
                ("[roles]\nbuild = [\n  \"opus:high\",\n]\n", ("build", "sol"), "not a one-line list"),
                ("[roles]\nbuild = [\"opus:high\"]\n", ("build", "sol:huge"), "not huge"),
                ("[roles]\nbuild = [\"opus:high\"]\n", ("nope", "sol"), "'nope' is not a role"),
                ("[roles]\nbuild = [\"opus:high\"]\n", ("build", " , "), "at least one")):
            own.write_text(setup)
            try:
                set_role(*args, own)
                raise AssertionError(args)
            except SystemExit as error:
                assert words in str(error) and own.read_text() == setup, (args, error, own.read_text())
        own.write_text("[roles\n")
        try:
            load(own)
            raise AssertionError("broken file")
        except SystemExit as error:
            assert "is not readable TOML" in str(error), error
    print("Models: all checks passed.")


if __name__ == "__main__":
    if sys.argv[1:] == ["--check"]:
        desk.refuse_real_state()
        check()
    else:
        command(sys.argv[1:])
