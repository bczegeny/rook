"""Rook's onboarding commands: the voice audition, the scan, the apply, one shared setup for the coding agents, and
Everystate for a build thread. relay.py imports this module only when one of those commands runs, so the commands the
assistant runs all day do not compile it."""
import contextlib
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time

import desk
import memory
import models
import relay  # When relay.py runs as the main script, it registers itself as relay first: this is the same module.
import settings
from relay import ask_rook, projects_folder_in_force
from settings import (
    CONFIG, MEDIUM_VOICES, atomic_write_text, fold, match_voice, medium_voice, read_settings, valid, voices,
    write_settings,
)

watch = relay.watch  # relay already loaded the thread watcher's module; onboarding reads its machine table.

OWNER = settings.OWNER_TOKEN  # The owner's name, filled in when the text leaves Rook.
SCRIPT = Path(__file__).resolve().with_name("relay.py")


# Each audition uses the live speed, volume and expressiveness. Only the voice differs.
OFFERED = ("sound-engineer", "ember")
SMALL_OFFERED = ("Miles", "Bryony")
SAMPLES = ("Good morning! The build passed overnight, and it seemed rather proud of itself. "
           "Shall I read you the two reviews waiting?",
           "Morning, you. Rain until noon, so the walk can wait. Better news: the research came back, and it is "
           "good. Want the highlights?")
# Seconds an audition line waits for the medium voice's first sound, instead of the usual 3 s. A busy graphics
# card was measured at about 8 s to first sound, and a cold model loads in 8 to 11 s.
AUDITION_WAIT = 15
TALK_KEYS = ("RightAlt", "RightCtrl", "CapsLock", "RightMeta", "RightShift", "F13", "F14", "F15")
MAC_TALK_KEYS = settings.MAC_TALK_KEY_NAMES
PERMISSION_MODES = ("inherit", "careful", "automatic", "full")  # inherit keeps the agent's own settings.
ONBOARDING = desk.LazyPath(lambda: CONFIG.with_name("onboarding.json"))  # A record of the last onboarding's choices.
ROOK_ROOT = SCRIPT.parent.parent  # Rook's repository, where its build thread works.
CODE_FOLDERS = ("Code", "code", "Projects", "projects", "src", "dev", "Developer", "repos", "git", "Work")
# Rehearsal stand-ins for onboard --scan --as, so each orchestrator's path can be walked with none installed. Each
# follows the shape of that tool's real answer: T3 Code's project list (title and folder), relay.py herdr agents
# (name, kind, state, folder), and relay.py pi sessions (folder). The projects are invented.
AGENT_NAMES = {"claude": "Claude Code", "antigravity": "Antigravity", "codex": "Codex", "pi": "Pi"}
CATALOG = models.load()  # The one model catalog: Rook's own agent, the build thread and the starters read it.
# The model and effort onboarding recommends for Rook's own agent, and its spoken name (the owner, 2026-11-26).
RECOMMENDED = {agent: (CATALOG["families"][family]["id"], effort, CATALOG["families"][family]["spoken"])
               for agent, (family, effort) in {"claude": ("opus", "medium"), "antigravity": ("neon", "medium"),
                                               "codex": ("sol", "high")}.items()}
TIDY_AGENTS = ("claude", "antigravity", "codex", "pi")  # memory.py's nightly tidy runs with these (relay.py dream).
STAND_INS = {
    "t3": ["T3 Code: installed and running. Its projects, with their folders:",
           "  notes-app: ~/Code/notes-app", "  website: ~/Code/website", "  scripts: ~/Code/scripts",
           "Herdr: not installed.", "Pi: not installed."],
    "herdr": ["T3 Code: not installed.",
              "Herdr: installed and running, with 2 agents:",
              "  claude-website: claude, idle, ~/projects/website", "  pi-notes: pi, done, ~/projects/notes",
              "Pi: installed. Its newest sessions are in ~/projects/notes."],
    "pi": ["T3 Code: not installed.", "Herdr: not installed.",
           "Pi: installed. Its newest sessions are in ~/dev/api and ~/dev/site."],
    "none": ["T3 Code: not installed.", "Herdr: not installed.", "Pi: not installed.",
             "Code folders: none found. Git projects directly in your home folder: 4."],
}
# With neither T3 Code nor Herdr, Rook cannot hand work to background threads, which keeps it free to talk. So
# onboarding strongly recommends one, T3 Code first, and can install Herdr (the owner, 2026-11-26).
NO_ORCHESTRATOR = (
    "Background work: neither T3 Code nor Herdr is here, so Rook cannot hand work to background threads. These turns "
    "replace the coding tool step's first line.\n"
    "  First. Say: \"One thing matters a lot here. I stay free to talk with you because I hand real work to background "
    "threads and keep track of them, and for that I need a tool that runs those threads. We highly recommend T3 Code "
    "right now, an app you download and open. I also run on Herdr, a lighter option in your terminal.\" Ask: "
    "\"Which would you like?\"\n"
    "  T3 Code. Say: \"Download T3 Code from t3 dot codes, install it, and open it.\" Ask: \"Can you tell me when "
    "it's open?\" Then run onboard --scan again. In a rehearsal, take their word. Once T3 Code runs, follow the "
    "coding tool step to connect before asking about projects. Give --orchestrator t3.\n"
    "  Herdr. Say: \"Your coding agent can install it with one command, relay.py herdr install. Then type herdr "
    "once in a terminal to start it, and I'll hand work to it after my next start.\" Give --orchestrator herdr.\n"
    "  Skip. Say: \"Okay. Background work won't be available until you add T3 Code or Herdr, so ask me any time.\" "
    "Then go on as with no tool.")
BUILD_BRIEF = ("You are Rook's build thread, set up during onboarding. Rook is {owner}'s voice assistant. Its code is "
               "the repository at {root}. Rook hands you requests by voice, such as \"add this ability\", and you "
               "build, test and ship them. Rook never changes or restarts itself. Read {root}/AGENTS.md and relevant "
               "notes under {root}/docs/local/ when present (including from the primary checkout if working in a "
               "worktree) before planning or building. Follow these rules on this computer. "
               "On Linux, run every test, check, benchmark or render under {root}/scripts/capped, which holds a job to "
               "half the processor cores and a quarter of the memory, and run one heavy job at a time. Ask {owner} "
               "before a job that may run over a minute or load the graphics card. Keep tests headless: open no "
               "window, play no sound, and never use the microphone. Point every test at scratch folders, never at "
               "{owner}'s own settings or data, and delete the scratch files when done. After a change is live, "
               "restart Rook safely with {python} {root}/desktop/relay.py restart, which waits for a quiet moment. "
               "For each request from Rook, report back as {root}/docs/build-thread.md says."
               "{subagents} Reply with one line that you are ready.")
BUILDER_TITLE = "Rook builder"
# The T3 Code providers a build thread can start on, and each one's effort option, from the catalog.
EFFORT_OPTIONS = {name: row["option"] for name, row in CATALOG["providers"].items()}
# The build thread onboarding recommends for each installed agent (its command, the --builder value, the spoken model,
# and the preferences file's family word), always at high effort, with subagents on the same model (the owner, 2026-11-26).
BUILDERS = {agent: (CATALOG["providers"][row["provider"]]["cli"], f"{row['provider']}:{row['id']}:high", row["spoken"],
                    f"newest {family.capitalize()}")
            for agent, family in {"claude": "opus", "antigravity": "neon", "codex": "sol"}.items()
            for row in [CATALOG["families"][family]]}
PREFERENCES = desk.LazyPath(lambda: CONFIG.with_name("model-preferences.md"))  # The person's model choices; rook:delegate reads it.
PREFERENCES_SECTION = "## Build thread from setup"
PREFERENCES_TEMPLATE = ("# Rook's model preferences\n\nYour choices for the threads Rook starts in T3 Code. Rook reads this "
                        "before every launch, and changes it when you state a standing or temporary preference by "
                        "voice.\n\n")
BUILDER_STARTING = desk.LazyPath(lambda: CONFIG.with_name("builder-starting"))  # Written before a build thread start, removed once it is known.
STARTING_STALE = 600  # Seconds after which a start that left no thread in T3 Code counts as failed.
T3_WAIT = 75  # Seconds every thread start of one apply may take together, so it stays under the 120 s shell limit.
STARTERS = ROOK_ROOT / "templates/starters"  # Rook's standing starter briefs. The owner's own, by the same id, win.
OWN_STARTERS = desk.LazyPath(lambda: CONFIG.with_name("starters"))
STARTER_TITLES = {"lead": "{project}", "architect": "Architect: {project}", "designer": "Designer: {project}"}
STARTER_ID = re.compile(r"[a-z][a-z0-9_-]{0,31}")
STARTER_USAGE = ("Usage: relay.py starter list | starter new ID --project FOLDER [--general] [--orchestrator t3|herdr] "
                 "[--dry-run]")
GENERAL = "All projects"  # A general starter's title word: one set that lives in one project and serves them all.


class StepFailed(Exception):
    """One apply step that did not happen. Its text is the reason, as a plain clause."""


def plain_reason(error):
    """Why a step failed, as a clause a person can hear."""
    if isinstance(error, StepFailed):
        return str(error)
    if isinstance(error, subprocess.TimeoutExpired):
        return "it did not answer in time"
    if isinstance(error, FileNotFoundError) and error.filename in ("t3", "claude"):
        return f"the {error.filename} command is not installed"
    if isinstance(error, OSError):
        return f"{(error.strerror or str(error)).rstrip('.').lower()}" + (f" at {error.filename}" if error.filename else "")
    if isinstance(error, ValueError):
        return "an answer or a file was not readable"
    return f"something went wrong ({type(error).__name__})"


def voice_words(name):
    """A medium voice's name as Rook says it."""
    return name.replace("-", " ").title()


def audition_command(argv):
    """Play the offered voices in order through the running speech worker. Save nothing."""
    replay = fold(" ".join(argv)).replace(" ", "-")
    if argv and replay not in [fold(v) for v in (*OFFERED, *SMALL_OFFERED)]:
        sys.exit("Usage: relay.py audition [sound-engineer|ember|Miles|Bryony]")
    running = ask_rook("get")
    if not running or not running.get("ok"):
        sys.exit("Rook is not running, so it cannot play the voices.")
    values = {key: (entry or {}).get("value") for key, entry in running["settings"].items()}
    engine = values.get("voice_engine")
    health = medium_voice("/health") if engine == "medium" else None
    names = (health or {}).get("voices") or ()
    medium = bool(health and health.get("loaded") and all(v in names for v in OFFERED))
    if replay:
        medium = replay in OFFERED
        if medium and not (health and health.get("loaded") and replay in names):
            sys.exit(f"Rook cannot replay {voice_words(replay)} until the medium voice is ready.")
    picks = OFFERED if medium else SMALL_OFFERED
    spoken = [voice_words(v) for v in picks]
    lines = [{**({"voice_medium": v, "first_audio": AUDITION_WAIT} if medium else {"voice": v}),
              "text": f"Voice {i + 1}, {spoken[i]}. {SAMPLES[i]}"} for i, v in enumerate(picks)]
    if replay:
        index = [fold(v) for v in picks].index(replay)
        lines, spoken = [lines[index]], [spoken[index]]
    for line, name in zip(lines, spoken):  # Each voice's name shows under the overlay while its sample plays.
        line["guide"] = {"text": name, "until": "listening"}
    answer = ask_rook("audition", json.dumps(lines), wait=110)  # Rook answers within 100 s, under the 120 s shell limit.
    relay.guide(None)
    if answer and answer.get("refused"):
        print(f"Nothing played: {answer['error']} Nothing was saved. The voice choice is not made: give onboard --voice none."
              + (" Say that the voice audition needs the desk for now." if answer["refused"] == "phone" else ""))
        return
    if not answer or not answer.get("ok"):
        sys.exit(f"Rook could not play the voices: {(answer or {}).get('error', 'Rook stopped answering.')}")
    why = ("" if medium else "Rook speaks with its cloud voice now" if engine == "cloud" else
           "Rook speaks with its small voice now" if engine != "medium" else
           "the medium voice server did not answer" if health is None else
           "the medium voice is not loaded yet" if not health.get("loaded") else
           "the medium voice server lacks one or both samples")
    lead = f"The medium voice cannot play: {why}. So Rook used its small voices. " if why and not replay else ""
    said = answer.get("lines") or []
    report = []
    for i, name in enumerate(spoken):
        if i >= len(said) or said[i].get("stopped"):
            report.append(f"{name} was stopped before it ended. Offer to replay {name} now. "
                          f"On yes, run relay.py audition {fold(name).replace(' ', '-')}. "
                          "If they want both samples, offer to play them again with relay.py audition. Nothing was saved.")
            print(lead + " ".join(report))
            return
        report.append(f"{name} spoke in its own voice." if said[i].get("spoke") else
                      f"{name} did not play: {said[i].get('problem') or 'Rook gave no report for it'}.")
    failed = any(not line.get("spoke") for line in said)
    print(lead + " ".join(report) + " The samples used the live speed, volume and expressiveness. Nothing was saved."
          + (' The voice choice is not made. Say: "I could not reach my better voice just now. We can choose the'
             ' voice later." Then go on, and give onboard --voice none.' if failed else
             " Ask which voice they want." if replay else
             f" End your turn with the question: which one, {', '.join(spoken[:-1])} or {spoken[-1]}?"))


# One shared instruction file and one shared skills folder for every coding agent: the canonical pair in ~/.agents,
# and each agent's own place as a link to it. Each agent is (name, home folder that shows it is installed,
# instruction file, skills folder). Antigravity reads its personal customizations from ~/.gemini/config.
SHARED_AGENTS = (("Claude Code", ".claude", ".claude/CLAUDE.md", ".claude/skills"),
                 ("Codex", ".codex", ".codex/AGENTS.md", ".codex/skills"),
                 ("Antigravity", ".gemini", ".gemini/config/AGENTS.md", ".gemini/config/skills"))
SHARED_FILE, SHARED_SKILLS = ".agents/AGENTS.md", ".agents/skills"


def has_content(path):
    """Whether a real file or folder (not a link) at path holds anything."""
    if path.is_symlink() or not path.exists():
        return False
    return path.stat().st_size > 0 if path.is_file() else any(path.iterdir())


def link(path, target):
    """Make path a link to target, through a temporary link and a rename, so nothing is ever half made."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.rook-link")
    temp.unlink(missing_ok=True)
    temp.symlink_to(target)
    temp.replace(path)


def exchange(a, b):
    """Swap two paths in one step where Linux allows it (renameat2), so neither name is ever missing. Return whether
    it did."""
    try:
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        return libc.renameat2(-100, os.fsencode(a), -100, os.fsencode(b), 2) == 0  # AT_FDCWD, RENAME_EXCHANGE
    except (OSError, AttributeError):
        return False


def unsafe_links(folder):
    """Links inside folder that would break, or that a copy could not follow: broken ones, and relative ones that
    point outside the folder."""
    found = []
    for root, dirs, files in os.walk(folder):
        for name in dirs + files:
            path = Path(root) / name
            if not path.is_symlink():
                continue
            target = os.readlink(path)
            inside = os.path.realpath(path).startswith(os.path.realpath(folder) + os.sep)
            if not path.exists():
                found.append(f"{path} is a broken link")
            elif not os.path.isabs(target) and not inside:
                found.append(f"{path} points outside it by a relative path")
    return found


def blocked(shared, kind):
    """Why the shared place cannot be made, or None: a broken link or a file on its way, or the wrong kind there."""
    home = Path.home()
    for parent in reversed(shared.relative_to(home).parents[:-1]):
        place = home / parent
        if place.is_symlink() and not place.exists():
            return f"{place} is a broken link"
        if place.exists() and not place.is_dir():
            return f"{place} is a file where a folder belongs"
    if shared.is_symlink() and not shared.exists():
        return f"{shared} is a broken link"
    if shared.exists() and (shared.is_dir() if kind == "instructions" else not shared.is_dir()):
        return f"{shared} is the wrong kind of thing for shared {kind}"
    return None


def shared_agents(dry):
    """Link each installed agent's instruction file and skills folder to the shared pair, losing nothing. Return
    (lines, whether anything was or would be done). An agent's own file or folder with content stays, and so does a
    link that points elsewhere. Only when exactly one place holds content, and the shared one does not exist, does
    that content move to the shared place, with a dated backup copy left beside it. Every check runs before any
    change, so the dry run says what the real run does, and a refusal leaves nothing behind."""
    home, lines, acted = Path.home(), [], False
    installed = [agent for agent in SHARED_AGENTS if (home / agent[1]).is_dir()]
    for kind, index, shared in (("instructions", 2, home / SHARED_FILE), ("skills", 3, home / SHARED_SKILLS)):
        wrong = (lambda path: path.is_dir()) if kind == "instructions" else (lambda path: path.is_file())
        places, odd = [], []
        for agent in installed:
            path = home / agent[index]
            linked = next((home / p for p in reversed(path.relative_to(home).parents[:-1]) if (home / p).is_symlink()),
                          None)
            if linked:  # Moving out of a linked folder, such as a dotfiles repo, would empty that repo.
                lines.append(f"{agent[0]} {kind}: {linked} is a link to {os.readlink(linked)}, so its {kind} stay "
                             "where they are. Move them by hand to share them.")
                continue
            (odd if not path.is_symlink() and path.exists() and wrong(path) else places).append((agent[0], path))
        lines += [f"{name} {kind}: {path} is the wrong kind of thing there, left as it is." for name, path in odd]
        own = [(name, path) for name, path in places if has_content(path)]
        if shared.is_symlink() and shared.exists():
            lines.append(f"Shared {kind}: {shared} is a link to somewhere else, so nothing changes.")
            continue
        why = blocked(shared, kind)
        if why:
            lines.append(f"Shared {kind}: {why}, so nothing changes.")
            continue
        if not shared.exists() and len(own) > 1:
            lines.append(f"Shared {kind}: {' and '.join(n for n, _ in own)} each have their own, so nothing changes.")
            continue
        mover = own[0][1] if not shared.exists() and own else None
        broken = unsafe_links(mover) if mover is not None and mover.is_dir() else []
        if broken:
            lines.append(f"Shared {kind}: {own[0][0]}'s {mover} holds links that would break if it moved ("
                         + "; ".join(broken[:3]) + "), so nothing changes. Move it by hand, or keep it as it is.")
            continue
        backup = None
        try:
            if mover is not None:  # Exactly one agent has content: it becomes the shared one.
                backup = mover.with_name(f"{mover.name}.backup-{datetime.now():%Y%m%d}")
                n = 2
                while backup.exists() or backup.is_symlink():
                    backup, n = mover.with_name(f"{mover.name}.backup-{datetime.now():%Y%m%d}-{n}"), n + 1
                if not dry:  # Copy, then swap the original for a link in one step: no moment without either.
                    shared.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        (shutil.copytree(mover, shared, symlinks=True) if mover.is_dir() else shutil.copy2(mover, shared))
                    except (OSError, shutil.Error):
                        shutil.rmtree(shared, ignore_errors=True) if shared.is_dir() else shared.unlink(missing_ok=True)
                        raise
                    temp = mover.with_name(f".{mover.name}.rook-link")
                    temp.unlink(missing_ok=True)
                    temp.symlink_to(shared)
                    if exchange(temp, mover):
                        temp.rename(backup)  # temp now holds the original: it is the backup.
                    else:
                        mover.rename(backup)
                        temp.rename(mover)
                lines.append(f"{own[0][0]} {kind}: {'would move' if dry else 'moved'} to {shared}, with a backup at "
                             f"{backup}, and linked.")
                acted = True
            elif not shared.exists() and places:  # Nothing to keep anywhere: start the shared one empty.
                if not dry:
                    shared.parent.mkdir(parents=True, exist_ok=True)
                    shared.mkdir() if kind == "skills" else shared.touch()
                lines.append(f"Shared {kind}: {'would make' if dry else 'made'} {shared}.")
            for name, path in places:
                if path == mover:
                    continue
                if path.is_symlink():
                    right = os.path.realpath(path) == os.path.realpath(shared)
                    lines.append(f"{name} {kind}: " + ("already linked." if right else
                                                       f"a link to {os.readlink(path)}, left as it is."))
                elif has_content(path) or path.is_file():
                    lines.append(f"{name} {kind}: has its own, left as it is.")
                else:  # Absent, or an empty folder: linking it loses nothing.
                    if not dry:
                        if path.is_dir():
                            path.rmdir()
                        link(path, shared)
                    lines.append(f"{name} {kind}: {'would link' if dry else 'linked'} to {shared}.")
                    acted = True
        except (OSError, shutil.Error) as error:
            lines.append(f"Shared {kind}: stopped, nothing more changed: {plain_reason(error)}.")
    if not installed:
        lines.append("No coding agent is installed, so there is nothing to share.")
    return lines, acted


# Everystate, a formal verification tool for build threads (MIT, mattzcarey/everystate). Pinned to release v0.4.1,
# commit 28fd7c5. The project publishes no checksums, so these SHA-256 sums were taken from its release files on
# 2026-11-25. The release has a prebuilt binary, so no Rust toolchain is needed.
EVERYSTATE_VERSION, EVERYSTATE_COMMIT = "v0.4.1", "28fd7c5f9069a021b7a9702007e2f2b054a789fb"
EVERYSTATE_URL = "https://github.com/mattzcarey/everystate"
EVERYSTATE_SHA256 = {
    ("Linux", "x86_64"): ("linux-x64", "347c5381c3eb1cb62b788ffa90c562ccd9a6b1df3f3f40e725db6c7b80bd5d68"),
    ("Linux", "aarch64"): ("linux-arm64", "18b1802546d2816156f6100c4582e4154bd34e6cf5499045a665f29c6de1f86b"),
    ("Darwin", "arm64"): ("darwin-arm64", "05936480d491bc3f9d0a5f058d0625950c70b8bb24021721b3ac6c8beb130221"),
    ("Darwin", "x86_64"): ("darwin-x64", "13b46ae67d4ecf613bfec4b42436afa4af340447a686a5f6d8599c2623f42774"),
}
EVERYSTATE_SKILL = {  # Each skill file at that commit, with its SHA-256, taken 2026-11-25.
    "SKILL.md": "4635cc26ecce02cd6abe96edf4a386a0e154297e6baebbb3be7c26e652593f60",
    "example/Charge.cfg": "e1c6c8811ab148999a92187d7d89e8005fe4d451527698a21cc4eae8b923b938",
    "example/Charge.tla": "f3ad94832691bfaff8e8aa3d83e2721388d5916f6cbb892d6a7dc1c737eb8c67",
    "example/ChargeBroken.cfg": "f1d7bf697af0c07beb447fa62b30a2c1c5120cbd4151343b71ce7a4794148d08",
    "example/charge-double.jsonl": "f22e38f7ae76c9d63c493f8d7ae64f6fbf372e538772ab4c9cbe67e0cafaeac3",
    "example/charge-ok.jsonl": "da1affe8df755f9b336aed0c03439c8b6c3196dc5c99c6c2b6dd1785e7c2adba",
    "example/observe.ts": "948b4a878ee19930f55a5b104e73dd3487825042f09bb7391a2b8c6e1f72f828",
}
INSTALLED = desk.LazyPath(lambda: CONFIG.with_name("installed.json"))  # What Rook installed outside itself, so it can be removed.


def build_skills_folder():
    """Where the person's build agents read skills: the shared folder, else Claude Code's, else Codex's."""
    home = Path.home()
    for place in (SHARED_SKILLS, ".claude/skills", ".codex/skills"):
        if (home / place).is_dir():
            return home / place
    return home / ".claude/skills"


def install_everystate(dry, fetch=None):
    """Install Everystate's binary to ~/.local/bin and its skill into the build agents' skills folder, for this user
    only. Return one line, or raise StepFailed. Every file is checked against its pinned sum before it is placed, and
    recorded in installed.json as soon as it is placed. A file Rook did not place, or one changed since, stays."""
    import hashlib
    import http.client
    import io
    import platform
    import tarfile
    import urllib.request
    fetch = fetch or (lambda url: urllib.request.urlopen(url, timeout=30).read())
    asset = EVERYSTATE_SHA256.get((platform.system(), platform.machine()))
    if not asset:
        raise StepFailed(f"Everystate has no release for {platform.system()} on {platform.machine()}")
    binary = Path.home() / ".local/bin/everystate"
    skill = build_skills_folder() / "formal-verification"
    try:
        record = json.loads(INSTALLED.read_text()) if INSTALLED.exists() else {}
        placed = dict((record.get("everystate") or {}).get("files") or {})
    except (OSError, ValueError, AttributeError):
        raise StepFailed(f"Rook's record of what it installed, {INSTALLED}, is not readable") from None
    if not isinstance(record, dict):
        raise StepFailed(f"Rook's record of what it installed, {INSTALLED}, is not readable")

    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()
    wanted = {str(skill / name): sum_ for name, sum_ in EVERYSTATE_SKILL.items()}
    for path in [binary, *map(Path, wanted)]:
        if path.is_symlink() or path.exists() and str(path) not in placed:
            raise StepFailed(f"{path} is already there, and not Rook's, so I left it")
        if path.exists() and digest(path) != placed[str(path)]:
            raise StepFailed(f"{path} changed since Rook installed it, so I left it")
    if binary.exists() and all(Path(path).exists() and placed.get(path) == sum_ for path, sum_ in wanted.items()) \
            and (record.get("everystate") or {}).get("version") == EVERYSTATE_VERSION:
        return f"Everystate {EVERYSTATE_VERSION} is already installed."
    if dry:
        return (f"download Everystate {EVERYSTATE_VERSION} for {asset[0]}, check every file's SHA-256, and install "
                f"{binary} and the skill at {skill}")
    try:
        data = fetch(f"{EVERYSTATE_URL}/releases/download/{EVERYSTATE_VERSION}/everystate-{asset[0]}.tar.gz")
        if hashlib.sha256(data).hexdigest() != asset[1]:
            raise StepFailed("the download did not match its pinned checksum")
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            files = {str(binary): archive.extractfile("everystate").read()}
        for name in EVERYSTATE_SKILL:
            body = fetch(f"https://raw.githubusercontent.com/mattzcarey/everystate/{EVERYSTATE_COMMIT}/skills/"
                         f"formal-verification/{name}")
            if hashlib.sha256(body).hexdigest() != EVERYSTATE_SKILL[name]:
                raise StepFailed(f"the skill file {name} did not match its pinned checksum")
            files[str(skill / name)] = body
    except (OSError, KeyError, AttributeError, tarfile.TarError, ValueError, http.client.HTTPException) as error:
        raise StepFailed(f"the download failed: {plain_reason(error)}") from None
    entry = {"version": EVERYSTATE_VERSION, "commit": EVERYSTATE_COMMIT, "binary": str(binary), "skill": str(skill),
             "installed": datetime.now().isoformat(timespec="seconds"), "files": placed}
    INSTALLED.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    for path, body in files.items():  # Each file goes in whole, then into the record, before the next.
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(f".{target.name}.rook-new")
        temp.write_bytes(body)
        temp.chmod(0o755 if target == binary else 0o644)
        temp.replace(target)
        placed[path] = hashlib.sha256(body).hexdigest()
        atomic_write_text(INSTALLED, json.dumps({**record, "everystate": entry}, indent=2) + "\n")
    return f"Installed Everystate {EVERYSTATE_VERSION} at {binary}, with its skill at {skill}."


def everystate_command(argv):
    """relay.py everystate install [--dry-run]: Everystate for a build thread, offered once during setup."""
    if argv not in (["install"], ["install", "--dry-run"]):
        sys.exit("Usage: relay.py everystate install [--dry-run]")
    try:
        line = install_everystate(dry="--dry-run" in argv)
    except StepFailed as error:
        sys.exit(f"Everystate did not install: {error}.")
    print(line if line.endswith(".") else f"Dry run: nothing changed. A real install would {line}.")


def shared_agents_command(argv):
    """relay.py shared-agents [--dry-run]: link every coding agent's instructions and skills to one shared pair."""
    if argv not in ([], ["--dry-run"]):
        sys.exit("Usage: relay.py shared-agents [--dry-run]")
    lines, _ = shared_agents(bool(argv))
    print("\n".join(lines))


def build_thread_line(t3=True):
    """The scan's build thread line: the model to recommend from the agents installed here. A build thread runs in
    T3 Code, so without it there is nothing to offer."""
    have = [agent for agent, (command, *_) in BUILDERS.items() if shutil.which(command)]
    helpers = ("You can change which models its helpers use any time by telling me, for good or just for one job, "
               "and I'll remember it.")
    if not have:
        return "Build thread: no Claude Code, Antigravity or Codex is here to run one. Give --builder skip."
    if not t3:
        return "Build thread: it needs T3 Code, which is not here. Ask nothing, and give --builder skip."
    picks = [agent for agent in ("claude", "antigravity") if agent in have] or have
    if len(picks) > 1:
        (_, opus, opus_said, _), (_, neon, neon_said, _) = BUILDERS["claude"], BUILDERS["antigravity"]
        return ("Build thread: Claude Code and Antigravity are both here. Say: \"You have Claude Code and Antigravity, "
                f"so it's your call: {opus_said} or {neon_said}, both at high effort. {helpers}\" Ask: \"Which "
                f"would you like?\" Opus: give --builder {opus} --subagents {opus.split(':')[1]}. "
                f"Neon: give --builder {neon} --subagents {neon.split(':')[1]}.")
    _, builder, spoken, _ = BUILDERS[picks[0]]
    return (f"Build thread: Say: \"I'd run it on {spoken} at high effort, with {spoken} helpers at high too. {helpers}\" "
            f"Ask: \"Sound good?\" On yes, give --builder {builder} --subagents {builder.split(':')[1]}.")


def write_build_preferences(parts, subagents):
    """Write the build thread and its subagents into the person's model preferences, in one section of their own.
    A missing file starts from a short template. Return one line."""
    family = {builder.split(":")[1]: word for _, builder, _, word in BUILDERS.values()}
    section = (f"{PREFERENCES_SECTION}\n\n| Work | Model | Effort | Note |\n|---|---|---|---|\n"
               f"| Rook's build thread | {family.get(parts[1], parts[1])} | {parts[2]} | Chosen in setup on "
               f"{datetime.now():%Y-%m-%d}. |\n"
               + (f"| Build thread subagents | {family.get(subagents, subagents)} | high | Chosen in setup. Change it by "
                  "voice any time, for good or for one job. |\n" if subagents else ""))
    text = PREFERENCES.read_text() if PREFERENCES.exists() else PREFERENCES_TEMPLATE
    start = text.find(PREFERENCES_SECTION)
    if start < 0:
        text = text.rstrip("\n") + "\n\n" + section
    else:
        end = text.find("\n## ", start + 1)
        text = text[:start] + section + ("\n" + text[end + 1:] if end >= 0 else "")
    atomic_write_text(PREFERENCES, text)
    return f"Saved the build thread choice in {PREFERENCES}."


def starter_ids():
    """Every starter's id, Rook's own and the owner's, lead first."""
    found = {p.stem for d in (STARTERS, OWN_STARTERS) if d.is_dir() for p in d.glob("*.md") if STARTER_ID.fullmatch(p.stem)}
    return sorted(found, key=lambda sid: (sid != "lead", sid))


def starter_title(sid, folder, general=False):
    """A starter's thread title, by which T3 Code also tells whether it exists."""
    return STARTER_TITLES.get(sid, sid.capitalize() + ": {project}").replace("{project}",
                                                                            GENERAL if general else Path(folder).name)


def starter_pick(sid, have):
    """The model a starter starts on: its own role's pick, else the build role's. Raise ValueError when none runs here."""
    return models.lookup(CATALOG, sid if sid in CATALOG["roles"] else "build", have)


def starter_brief(sid, folder, have, general=None):
    """A starter's brief: the owner's template or Rook's, with its project and folder put in plainly, so a stray brace in
    an edited template stays as it is, then the owner tokens filled, then the model routing block. general is the
    projects folder of a general set, whose thread lives in folder and serves every project."""
    own = OWN_STARTERS / f"{sid}.md"
    text = (own if own.is_file() else STARTERS / f"{sid}.md").read_text()
    project, where = ("all of ⟦owner⟧'s projects", general) if general else (Path(folder).name, folder)
    text = text.replace("{project}", project).replace("{folder}", where)
    if general:
        text = (text.rstrip() + f"\n\nYou are a general thread, not tied to one project. Your thread lives in the T3 Code "
                f"project at {folder}. For work on any project, work in that project's own folder.")
    text = settings.render(text)
    return text.rstrip() + "\n\n" + models.render_brief_block(CATALOG, have) + "\n"


def starter_folder(path, saved, projects=None, exists=True):
    """A starter's project folder as an absolute path, or exit. The home folder, the projects folder and any folder that
    holds either are refused: a T3 project there takes over the thread lists of every project inside it."""
    folder = os.path.abspath(os.path.expanduser(path))
    roots = (Path.home(), Path(os.path.expanduser(projects or projects_folder_in_force(saved)[0])))
    if any(root.resolve().is_relative_to(Path(folder).resolve()) for root in roots):
        sys.exit(f"{folder} holds the home folder or the projects folder, so a T3 project there would take over the "
                 "threads of every project inside it. Give one project's own folder.")
    if exists and not os.path.isdir(folder):
        sys.exit(f"{folder} is not a folder. Give a project's folder.")
    return folder


def left(deadline, most=20):
    """Seconds one call may take: at most most, and never past the apply's shared deadline."""
    return max(0, min(most, deadline - time.monotonic()))


def t3_launch(folder, title, chosen, brief):
    """Begin a t3 thread start in folder on a pick, and hand it its brief at once, so several starts run side by side."""
    proc = subprocess.Popen(["t3", "thread", "start", folder, "-", "--json", "--title", title, "--provider",
                             chosen["provider"], "--model", chosen["id"], "--option", f"{chosen['option']}={chosen['effort']}"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            **desk.subprocess_kwargs())
    with contextlib.suppress(BrokenPipeError):  # A start that stopped early says why in its answer.
        proc.stdin.write(brief)
        proc.stdin.close()
    return proc


def t3_started(proc, deadline):
    """The thread id a t3 thread start printed. A start with no answer by deadline is stopped, and
    subprocess.TimeoutExpired goes up. A refusal raises StepFailed."""
    try:
        out, error = proc.communicate(timeout=left(deadline, T3_WAIT))
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise
    thread = json.loads(out).get("threadId") if proc.returncode == 0 else None
    if not thread:
        raise StepFailed("T3 Code refused it: " + ((error or out).strip()[:160] or "no reason given"))
    return thread


def t3_starters(sids, folder, deadline, have, general=None):
    """Add folder to T3 Code, then begin a start for each starter whose title its threads lack. Return the lines for
    the ones that exist, and (id, title, process) for each start begun. Raise StepFailed when T3 Code cannot list them."""
    subprocess.run(["t3", "project", "add", folder], capture_output=True, text=True,
                   timeout=left(deadline), **desk.subprocess_kwargs())  # Already there is fine.
    listed = subprocess.run(["t3", "thread", "list", "--project", folder, "--json"], capture_output=True, text=True,
                            timeout=left(deadline), **desk.subprocess_kwargs())
    if listed.returncode != 0:  # Without the list, a start could make a second thread.
        raise StepFailed("T3 Code could not list its threads, so I could not check for one started earlier")
    titles = {t.get("title"): t.get("threadId") for t in json.loads(listed.stdout)}
    lines, begun = [], []
    for sid in sids:
        title = starter_title(sid, folder, general)
        if title in titles:
            lines.append(f"The {sid} starter thread {titles[title]} already exists, so I started no other.")
        else:
            begun.append((sid, title, t3_launch(folder, title, starter_pick(sid, have),
                                                starter_brief(sid, folder, have, general))))
    return lines, begun


def starter_started(sid, title, folder, proc, deadline, general=False):
    """The line for a starter start begun with t3_launch, once T3 Code answers."""
    try:
        thread = t3_started(proc, deadline)
    except subprocess.TimeoutExpired:
        raise StepFailed(f"T3 Code did not answer in time. It may still start: run relay.py starter new {sid} --project "
                         f"{folder}{' --general' if general else ''} in a few minutes, and it starts no second one") from None
    return f"Started the {sid} starter thread {thread}, titled \"{title}\", in T3 Code."


def herdr_starters(sids, folder, deadline, have):
    """Start each starter in Herdr, one at a time in the order given, through relay.py herdr start, so its send guard
    and its trust question handling apply. An agent that exists stays; one whose brief never went gets it through
    relay.py herdr send. With less time left than one Herdr start may take, stop. Return the lines done and not done."""
    import herdr
    try:
        agents = {a.get("name") for a in herdr.call(None, "agent", "list", timeout=left(deadline)).get("agents") or ()}
    except herdr.Failed as error:
        return [], [f"I could not start the starter agents, because Herdr did not answer: {str(error).rstrip('.')}."]
    done, missed = [], []
    for at, sid in enumerate(sids):
        if deadline - time.monotonic() < herdr.START_SECONDS:
            missed.append(f"I had no time left to start {', '.join(sids[at:])}. Start each later with relay.py starter "
                          f"new ID --project {folder} --orchestrator herdr.")
            break
        name = herdr.free_name(f"{sid}-{Path(folder).name}", ())
        if name in agents and herdr.last_send(None, name):
            done.append(f"The Herdr agent {name} already exists, so I started no other.")
            continue
        chosen = starter_pick(sid, have)
        if name not in agents and chosen["herdr"] == "claude":
            herdr.pretrust_claude_folder(folder)
        argv = (["herdr", "send", name, "-"] if name in agents else
                ["herdr", "start", folder, "--kind", chosen["herdr"], "--model", chosen["id"], "--effort", chosen["effort"],
                 "--name", name, "-"])
        try:
            ran = subprocess.run([sys.executable, str(SCRIPT), *argv], input=starter_brief(sid, folder, have),
                                 capture_output=True, text=True, timeout=left(deadline, T3_WAIT),
                                 **desk.subprocess_kwargs())
        except subprocess.TimeoutExpired:
            missed.append(f"I could not start the {sid} starter, because Herdr did not answer in time.")
            continue
        words = " ".join((ran.stdout + ran.stderr).split())
        (done if ran.returncode == 0 else missed).append(words if ran.returncode == 0 else
                                                         f"I could not start the {sid} starter: {words}")
    return done, missed


def research_project(deadline):
    """Make the research project with relay.py project new research. One that exists already counts as made."""
    ran = subprocess.run([sys.executable, str(SCRIPT), "project", "new", "research"], capture_output=True, text=True,
                         timeout=left(deadline, T3_WAIT), **desk.subprocess_kwargs())
    words = ran.stdout.split()
    if ran.returncode or words[:1] not in (["created"], ["exists"]):
        raise StepFailed((ran.stderr or ran.stdout).strip().rstrip(".") or "relay.py project new gave no answer")
    return (f"Made the research project at {words[-1]}." if words[0] == "created" else
            f"The research project at {words[-1]} already exists.")


def starter_runs():
    """The spoken models the starters run on here, and the turn that asks to set them up, or None with no model."""
    have = models.available(CATALOG)
    try:
        picks = {sid: starter_pick(sid, have) for sid in ("architect", "lead", "designer")}
    except ValueError:
        return None
    labels = {"architect": "Architect", "lead": "Tech Builder", "designer": "Designer"}
    runs = ", ".join(f"the {labels[sid]} on {p['spoken']} at {p['effort']} effort" for sid, p in picks.items())
    plan_lead = models.resolve(CATALOG, "plan_lead", have)
    plan_review = models.resolve(CATALOG, "plan_review", have, against=plan_lead["family"]) if plan_lead else None
    if plan_lead and plan_review and not plan_review["fresh_context"]:
        planning = f" For planning, {plan_lead['spoken']} writes the plan and {plan_review['spoken']} reviews it."
    elif plan_lead:
        planning = f" For planning, {plan_lead['spoken']} writes the plan and reviews it in a fresh pass."
    else:
        planning = ""
    costly = {p["spoken"] for p in (*picks.values(), plan_lead, plan_review) if p and p["note"]}
    notes = "".join(f" {spoken} costs more, so it stays for that one job." for spoken in sorted(costly))
    return (f"  Models: \"I'd run {runs}.{planning}{notes} You can change these any time in the models file in my "
            "settings folder, or just by asking me.\" Share this in the same starter-threads turn (naming only the "
            "roles offered or chosen, and including the planning line for Architect).\n")


# The offer of starters bundled into one turn.
STARTER_OFFER = ("  Offer the recommended Architect (planning) and Tech Builder (building) pair (plus optional "
                 "Designer), where new builds are planned with the strongest available model and checked by another "
                 "model when available before coding starts. You can always add them later.\n")
NO_STARTERS = "Starter threads: no Claude Code, Antigravity or Codex is here to run one. Ask nothing, and give no --starters."


def starter_line():
    """The scan's starter thread lines: with Herdr, standing threads for the project the person works on most, on the
    models this machine runs, bundled into one turn. With T3 Code, relay.py onboard --projects gives them."""
    runs = starter_runs()
    if runs is None:
        return NO_STARTERS
    return ("Starter threads: only with T3 Code or Herdr from the coding tool step. With Pi or no tool, ask nothing and "
            "give no --starters. With T3 Code, follow the Starter threads lines of relay.py onboard --projects. With "
            "Herdr, bundle into one turn:\n"
            + STARTER_OFFER
            + "  Ask: \"Want me to start the recommended Architect and Tech Builder threads (or another mix), and "
              "which project do you work on most?\" If they have none, ask for a first project name and use its "
              "folder for --main-project.\n"
            + runs + "  Values: --starters architect,lead[,designer] --main-project <folder>.")


def project_root(folder):
    """The folder a project lives in, as a person names it: the first folder under home, such as ~/Code, else its
    parent."""
    path, home = Path(os.path.abspath(os.path.expanduser(folder))), Path.home()
    inside = path.relative_to(home).parts if path.is_relative_to(home) else ()
    return home / inside[0] if len(inside) > 1 else path.parent


def projects_lines(folders):
    """The coding tool and starter thread lines from T3 Code's projects, the folders t3_project_list gave: how many
    there are, and whether most live in one folder. While projects exist, onboarding makes no new project: the
    starters go into projects the person picks, or one general set lives in one of them, never in the folder that
    holds them. With none, the person chooses one main folder, and onboarding makes the first project there."""
    runs = starter_runs()
    if not folders:
        return ("T3 Code projects: none yet, so T3 Code may be new here.\n"
                "  Coding tool. Instead of its question, Say: \"You don't have any projects in T3 Code yet, so let's "
                "choose one main folder for your coding and work projects, like a Code folder or a Work folder.\" Ask: "
                "\"Where would you like it?\" Values: --orchestrator t3 --projects-folder <folder>.\n"
                "Starter threads: bundle into one turn.\n"
                "  Ask: \"What should your first project be called, and should I start the recommended Architect and "
                "Tech Builder threads in it? If nothing comes to mind, I'll make a research project instead.\" A name: "
                "give --first-project <projects folder>/<name>. Nothing in mind: give --research-project and no "
                "--starters.\n"
                + ("" if runs is None else STARTER_OFFER + runs +
                   "  Values: --starters architect,lead[,designer] --main-project <the first project's folder>."))
    roots = [project_root(folder) for folder in folders]
    top = max(dict.fromkeys(roots), key=roots.count)  # The most common, the first seen on a tie.
    most = roots.count(top) * 2 > len(roots)
    noticed = "your home folder" if top == Path.home() else f"your {top.name} folder"
    new = Path.home() / "Code" if top == Path.home() else top  # New projects get a folder of their own, never home.
    lines = [f"T3 Code projects: {len(folders)}. " + (f"Most live in {top}." if most else
                                                      f"They live in {len(set(roots))} different folders."),
             "  Coding tool. Say: \"" + (f"I notice most of your projects live in {noticed}." if most else
                                         "I notice your projects live in a few different folders.") + "\" Ask: \"Shall I "
             f"send work to T3 Code, and start new projects in your {new.name} folder?\" Values: --orchestrator t3 "
             f"--projects-folder {new}, or the folder they name."]
    if runs is None:
        return "\n".join(lines + [NO_STARTERS])
    lines += ["Starter threads: standing helper threads inside the projects they already have. Make no new project for "
              "them, and give no --research-project unless they ask for a research project. Bundle into one turn.",
              "  Say: \"I can also set up my recommended Architect for planning and Tech Builder for coding (plus an "
              "optional Designer), either inside the projects you pick, or I can make one general set that works across "
              "all your projects. You can always ask me for them later.\"",
              "  Ask: \"Want those set up now, and if so, which projects should get them or which project should hold "
              "one general set?\" Keep each project's folder for --main-project, and give --general for one general "
              "set. Only ask a quick follow-up if they pick a general set without naming the project.",
              runs.rstrip("\n"),
              "  Values: --starters architect,lead[,designer] --main-project <folder>[,<folder>] [--general]."]
    return "\n".join(lines)


def require_t3_pair(saved):
    state, _ = relay.t3_pair_status(saved.get("agent", "claude"))
    if state != "paired":
        sys.exit(f"T3 Code: {state}. Run relay.py t3-pair before creating projects or starting threads.")


def starter_command(argv):
    """relay.py starter list, and relay.py starter new ID --project FOLDER [--orchestrator t3|herdr] [--dry-run]: one
    standing starter thread, never recorded as a build thread."""
    have = models.available(CATALOG)
    if argv == ["list"]:
        for sid in starter_ids():
            where = OWN_STARTERS if (OWN_STARTERS / f"{sid}.md").is_file() else STARTERS
            try:
                runs = models.said(starter_pick(sid, have))
            except ValueError:
                runs = "no model installed here"
            print(f"{sid}: from {where}, titled \"{starter_title(sid, 'PROJECT')}\", on {runs}.")
        return
    args = [a for a in argv if a not in ("--dry-run", "--general")]
    dry, general = "--dry-run" in argv, "--general" in argv
    project = relay.take_option(args, "--project")
    tool = relay.take_option(args, "--orchestrator")
    if len(args) != 2 or args[0] != "new" or not project or tool not in (None, "t3", "herdr"):
        sys.exit(STARTER_USAGE)
    sid = args[1]
    if sid not in starter_ids():
        sys.exit(f"There is no starter named {sid!r}. Starters: {', '.join(starter_ids())}.")
    saved = read_settings()[0]
    tool = (tool or saved.get("orchestrator") or settings.ORCHESTRATOR).lower()
    if tool not in ("t3", "herdr"):
        sys.exit(f"Starter threads need T3 Code or Herdr, and the coding tool now is {tool}. Give --orchestrator t3 or herdr.")
    if general and tool != "t3":
        sys.exit("A general starter set needs T3 Code. Give --orchestrator t3, or leave out --general.")
    folder = starter_folder(project, saved, exists=not dry)
    general = os.path.expanduser(projects_folder_in_force(saved)[0]) if general else None
    try:
        chosen = starter_pick(sid, have)
    except ValueError as error:
        sys.exit(str(error))
    title = starter_title(sid, folder, general)
    if dry:
        print("Dry run: nothing changed. A real start would " + (
            f"add {folder} to T3 Code with t3 project add {folder}, look for a thread titled \"{title}\", and if there is "
            f"none, start it with t3 thread start {folder} - --json --title \"{title}\" --provider {chosen['provider']} "
            f"--model {chosen['id']} --option {chosen['option']}={chosen['effort']}" if tool == "t3" else
            f"start a Herdr agent for it in {folder} with relay.py herdr start --kind {chosen['herdr']} --model "
            f"{chosen['id']} --effort {chosen['effort']}, unless one exists") + f", on {models.said(chosen)}, with its "
            "brief and the model routing block.")
        return
    if tool == "t3":
        require_t3_pair(saved)
    deadline = time.monotonic() + T3_WAIT
    try:
        if tool == "t3":
            lines, begun = t3_starters([sid], folder, deadline, have, general)
            lines += [starter_started(s, t, folder, proc, deadline, bool(general)) for s, t, proc in begun]
            missed = []
        else:
            lines, missed = herdr_starters([sid], folder, deadline, have)
    except Exception as error:  # noqa: BLE001 - one plain line, never a traceback.
        sys.exit(f"I could not start the {sid} starter, because {plain_reason(error)}.")
    if missed:
        sys.exit(" ".join(lines + missed))
    print(" ".join(lines))


MAKASE_PLUGIN_URL = "https://github.com/itsthecsguy/omarchy-makase"


def detect_omarchy():
    """Return (is_omarchy, has_makase, has_omarchy_cli) on Linux, else (False, False, False)."""
    if not sys.platform.startswith("linux"):
        return False, False, False
    has_cli = bool(shutil.which("omarchy"))
    is_omarchy = bool(
        has_cli or shutil.which("omarchy-launch-browser") or Path("/usr/share/omarchy").is_dir()
    )
    has_makase = bool(shutil.which("makase"))
    return is_omarchy, has_makase, has_cli


def onboard_scan(as_tool=None):
    """Print what onboarding needs to know before it asks: the system, Rook's agent and memory, the coding tools that
    are installed or running, the machines, and where code lives. as_tool prints a rehearsal stand-in instead of the
    real tools. Reads only."""
    import platform
    saved = read_settings()[0]
    agent = saved.get("agent", "claude")
    print(f"System: {platform.system()}. Rook's agent: {AGENT_NAMES.get(agent, agent)}.")
    keys = settings.talk_keys_in_force(saved, settings.HOLD_KEYS)[0]
    mac_keys = [k for k in keys if k in settings.MAC_TALK_KEY_NAMES] or [settings.MAC_TALK_KEY]
    if desk.IS_MAC and mac_keys != keys:  # RookHelper hears only the keys a Mac has, and never none.
        print(f"Talk keys saved: {', '.join(keys) or 'none'}, which do not all work on a Mac. Say once: \"The talk "
              f"key you saved doesn't work on a Mac, so I listen for {' and '.join(map(settings.key_words, mac_keys))}"
              f".\" The apply sets {','.join(mac_keys)}.")
        keys = mac_keys
    if desk.IS_WINDOWS:
        keys = settings.helper_talk_keys(keys)
        print("Windows talk keys: " + ", ".join(settings.WINDOWS_TALK_KEY_NAMES) + ".")
    print(f"Talk keys now: {', '.join(keys) or 'none'}.")
    if desk.IS_MAC:
        print("Talk keys to offer on a Mac, by name and value: " + ", ".join(
            f"{settings.key_words(k)} ({k})" for k in MAC_TALK_KEYS) + ".")
    name, shown = None, False
    if keys:  # The overlay shows the key until Rook listens. No overlay: nothing.
        name = settings.key_words(keys[0])
        shown = relay.guide({"text": f"Hold {name} to answer", "until": "listening"})
    print("Hello. Say: \"Hi, I'm Rook. Well, that's my name, but you can call me whatever you want. I'm going to "
          "live on your computer and work alongside you, so let's take a few minutes to get to know each other. "
          "Anything we set up now, you can change later just by asking."
          + (f" When you want to talk to me, hold {name} while you speak, or tap it once to start and again to stop."
             if name else "") + (" It's written under me on screen." if shown and platform.system() != "Darwin" else "")
          + "\"")
    # Each part's words for the person, so the skill says them as written.
    mode = saved.get("permission_mode")
    if agent == "pi":  # Pi has no permission modes, so Rook offers none. The person's own Pi extensions can ask.
        print("Permissions now: Pi has no permission modes, so give no --permissions. Say: \"On Pi I can take actions "
              "automatically when you ask me to, because Pi has no permission settings. Pi's own extensions can add "
              "checks, if you want them.\"")
    else:
        later = " We can change that now or any time, if you'd rather "
        automatic = ("Right now I can take actions on my own when you ask me to, and your coding agent's safety check "
                     "stops risky ones." + later + "I ask first.")
        print(f"Permissions now: {mode or 'none saved, so full'}. Say: \"" + {
            "careful": "Right now I ask you first before I change files or run commands, through your coding agent."
                       + later + "I act on my own.",
            "automatic": automatic, "rook": automatic,
            "inherit": "Right now I follow your coding agent's own permission settings. We can change that now or any "
                       "time."}.get(
            mode, "Right now I can take actions automatically when you ask me to, because I run with full permissions "
                  "through your coding agent." + later + "I ask first.") + "\"")
    pick = RECOMMENDED.get(agent)
    if not pick:
        print(f"Model: {AGENT_NAMES.get(agent, agent)} picks its own, so give no --model or --effort.")
    elif (saved.get("agent_model"), saved.get("agent_effort")) == pick[:2]:
        print(f"Model: already {pick[2]} at {pick[1]} effort, the one we recommend. Give no --model or --effort.")
    else:
        print(f"Model: now {saved.get('agent_model') or 'the agent default'}. Say: \"Right now, I think best on "
              "Claude Opus on medium or Gemini Neon at medium. Would you like me to set "
              f"{pick[2]} at {pick[1]} effort for your current agent?\" On yes, give --model {pick[0]} --effort {pick[1]}.")
    # Window capture needs the platform's support and Hyprland's window list. Rook's agent may have started before the
    # session's variables reached Rook, so the scan looks for the session itself.
    desk.find_session()
    # On a Mac, the grant belongs to the login service. Terminal may have different permissions.
    access, host, identity = None, None, "Rook"
    if desk.IS_MAC:
        host, identity = desk.mac_install()
        if host == "python":
            access = (relay.ask_rook("mac-access", wait=12) or {}).get("access")
        else:
            access = desk.PLATFORM.helper_access()
    capture = (access is not None and access.get("screen") is True if desk.IS_MAC else
               Path(desk.helper_exe()).is_file() if desk.IS_WINDOWS else
               desk.PLATFORM.supports_capture and bool(os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")))
    # Each claim is true in the code: no harness keeps a session on disk (Antigravity's copy sits in the runtime
    # folder, which is memory on Linux but disk on a Mac, and is wiped at each launch and session end).
    # The agent's session keeps each shot in its context, and Rook keeps the last one, until Rook restarts.
    kept = ("Screenshots stay on disk only until the session ends" if desk.IS_MAC and agent == "antigravity" else
            "Screenshots aren't saved to disk")
    monthly = (" From macOS 15 on, macOS asks about once a month whether I may keep seeing your screen. Allow it to "
               "keep screenshots." if desk.IS_MAC else "")
    tier1_mac = desk.IS_MAC and host == "python" and identity != "Rook"
    print("Screenshots: " + (
        "Rook can take one of the focused window here. Say: \"When you talk to me, I see a screenshot of your focused "
        f"window. It gives me the context I need. {kept}, and I forget them when I restart.{monthly}\"" if capture else
        "Rook cannot read its Screen Recording permission from here, so this scan cannot tell whether screenshots "
        "work. Run relay.py mac-access to read it." if desk.IS_MAC and access is None else
        f"Run relay.py mac-access setup. Say: \"I'll open System Settings and a Finder window highlighting {identity}. "
        f"Drag {identity} from Finder into the Input Monitoring and Screen Recording lists (or click +), turn both on, "
        f"and choose Later if macOS asks to quit. I'll restart once after setup.{monthly}\"" if tier1_mac else
        f"Run relay.py mac-access setup. Say: \"Enable Input Monitoring and Screen Recording for {identity} in System "
        f"Settings. Choose Later if macOS asks to quit. I'll restart once after setup.{monthly}\"" if desk.IS_MAC else
        "Rook cannot take screenshots on this system yet. Say: \"On this computer I can't see your screen yet, so I "
        "work from your words. I send nothing to the people who made me.\" Give --screenshots on."))
    is_omarchy, has_makase, _ = detect_omarchy()
    if is_omarchy and not has_makase:
        print("Omarchy desktop: detected (Makase not installed). Say: \"I see you're running Omarchy. You can "
              "optionally install the Omarchy Makase tool, which gives me fast local-LLM control to move windows "
              "around, change themes, and adjust desktop settings for you. Want me to install it during setup, or "
              "skip it?\" On yes, give --omarchy-tools yes. On no, give --omarchy-tools no.")
    elif is_omarchy:
        print("Omarchy desktop: detected (Makase installed). Optional Omarchy and Makase plugins are ready "
              "(disable any time with relay.py plugin disable omarchy or makase).")
    if desk.IS_MAC:  # The play/pause key pauses a browser or video player while Rook speaks. It needs no restart.
        print("Play/pause key: " + (
            "Rook can pause a browser or video player while it speaks, and play it again after."
            if access is not None and access.get("accessibility") is True else
            "Rook cannot read its Accessibility permission from here. Run relay.py mac-access to read it."
            if access is None else
            "Rook needs macOS's Accessibility permission to pause a browser or video player while it speaks, and it is "
            f"not on. Run relay.py mac-access open accessibility, and tell the person: \"Drag the highlighted {identity} "
            "file from Finder into the Accessibility list in System Settings (or click +) and turn it on.\" Then run "
            "relay.py mac-access wait accessibility." if tier1_mac else
            "Rook needs macOS's Accessibility permission to pause a browser or video player while it speaks, and it is "
            "not on. Run relay.py mac-access ask accessibility, and tell the person: \"Click Open System Settings, and "
            "turn on Rook in Accessibility.\" Then run relay.py mac-access wait accessibility."))
    tidy, claude = agent in TIDY_AGENTS, bool(shutil.which("claude"))
    print("Memory: " + ("the shared memory system is installed here." if memory.is_shared() else
                        "Rook's own memory. " + ("Its nightly tidy runs with this agent." if tidy else
                                                 f"Its nightly tidy does not run with {AGENT_NAMES.get(agent, agent)} yet.")
                        + ("" if claude else " The shared system needs Claude Code, which is not installed."))
          + " The coding agent offers the shared memory during setup, so ask nothing about it.")
    print(build_thread_line(as_tool == "t3" if as_tool else bool(shutil.which("t3"))))
    print(starter_line())
    if as_tool:
        print(f"Rehearsal stand-in for {as_tool}, not this machine:")
        print("\n".join(STAND_INS[as_tool]))
        if as_tool == "t3":  # The stand-in's projects, as relay.py onboard --projects reads them.
            print("T3 pairing: paired (rehearsal).")
            print(projects_lines([line.split(": ", 1)[1] for line in STAND_INS["t3"] if line.startswith("  ")]))
        if as_tool in ("pi", "none"):
            print(NO_ORCHESTRATOR)
        return
    pairing, _ = relay.t3_pair_status(agent)
    t3 = {"absent": "not installed", "stopped": "installed, not running"}.get(pairing, "installed and running")
    print(f"T3 pairing: {pairing}.")
    if pairing == "paired":
        t3 += ". Read its projects with t3_project_list, then run relay.py onboard --projects with each project's folder"
    elif pairing != "absent":
        t3 += ". Run relay.py t3-pair before reading projects or starting threads"
    print(f"T3 Code: {t3}.")
    line = "not installed"
    if shutil.which("herdr"):
        import herdr
        try:
            agents = herdr.call(None, "agent", "list", timeout=5).get("agents") or []
            line = f"installed and running, with {len(agents)} agents" + "".join(
                f"\n  {a.get('name')}: {a.get('kind')}, {a.get('state')}, {a.get('cwd') or a.get('folder') or '?'}"
                for a in agents[:8])
        except Exception:
            line = "installed, not running"
    print(f"Herdr: {line}." + (" Say: \"Herdr's here, it just isn't running. Open a terminal and type herdr once to "
                               "start it.\" Ask: \"Can you tell me when it's going?\" Then run onboard --scan again."
                               if line == "installed, not running" and not t3.startswith("installed and running") else ""))
    sessions = sorted((Path.home() / ".pi/agent/sessions").glob("*/*.jsonl"))
    print("Pi: " + ("not installed." if not shutil.which("pi") else f"installed, with {len(sessions)} saved sessions."))
    if t3 == line == "not installed":
        print(NO_ORCHESTRATOR)
    print(f"Machines Rook can reach: {', '.join(watch.machines())} (this one: {watch.local_machine()}).")
    found = []
    for name in CODE_FOLDERS:
        folder = Path.home() / name
        if folder.is_dir():
            repos = sum(1 for child in folder.iterdir() if (child / ".git").exists())
            found.append(f"~/{name} ({repos} git projects)")
    loose = sum(1 for child in Path.home().iterdir() if child.is_dir() and (child / ".git").exists())
    print(f"Code folders: {', '.join(found) or 'none found'}. Git projects directly in your home folder: {loose}.")
    folder, source = projects_folder_in_force(saved)
    print(f"New projects start in: {folder} ({source}).")


TOUR = (  # The optional tour after setup: one sentence and one thing to try per feature, or None.
    ("I hand coding work to your coding tool's threads, and tell you when one finishes or needs you.",
     "start a thread in one of your projects to fix a small typo"),
    ("Questions from your threads wait in my mailbox until you answer them.", "what needs me?"),
    ("Say go dark, and I stay quiet until you call me back.", None),
    ("I set timers, draw diagrams, show pictures and videos, and pause what's playing.", "set a timer for five minutes"),
    ("I keep my own small set of skills and don't load the rest of your computer's, so I stay quick, and you can "
     "ask me for a new ability.", None),
    ("You can change my voice, or the agent I run on, whenever you like.", "try a different voice"))


def onboard_command(argv):
    """Check every onboarding choice, then apply them. One settings write holds every setting, so a refused apply
    leaves them as they were. The voice, the talk key and screenshots apply at once; the name, the pronouns and
    the permission mode at Rook's next start. A talk key or permission mode left out keeps a saved one. Then, as asked: the projects folder is made when missing, the shared
    memory is installed, and a build thread, the starter threads and the research project are started in T3 Code,
    side by side within one T3_WAIT, or the starters one at a time in Herdr. --dry-run prints what it would do and
    changes nothing. --scan prints what onboarding detects, and --as KIND makes it a rehearsal stand-in. --projects
    FOLDER... prints the coding tool and starter lines for T3 Code's projects."""
    if argv[:1] == ["--scan"]:
        rest = argv[1:]
        if rest and (len(rest) != 2 or rest[0] != "--as" or rest[1] not in STAND_INS):
            sys.exit("Usage: relay.py onboard --scan [--as t3|herdr|pi|none]")
        return onboard_scan(rest[1] if rest else None)
    if argv[:1] == ["--projects"]:  # T3 Code's project folders, from t3_project_list: reads nothing else.
        return print(projects_lines(argv[1:]))
    if argv == ["--tour"]:
        print("Give one feature per turn in one sentence, with its \"Try it now\" when it has one, and ask \"More?\" "
              "between features. \"Stop\" ends the tour at once.")
        for number, (line, attempt) in enumerate(TOUR, 1):
            print(f"{number}. {line}" + (f" Try it now: \"{attempt}\"" if attempt else ""))
        return
    choices = {"name": None, "assistant-name": None, "pronouns": None, "key": None, "permissions": None, "voice": OFFERED[0],
               "model": None, "effort": None, "orchestrator": None, "projects-folder": None, "memory": None, "screenshots": None,
               "builder": "skip", "subagents": None, "as": None, "everystate": "no", "shared-agents": "no",
               "omarchy-tools": None,
               "starters": None, "main-project": None, "first-project": None}
    dry = "--dry-run" in argv
    research = "--research-project" in argv
    general = "--general" in argv  # One general starter set, in the one --main-project.
    args = [a for a in argv if a not in ("--dry-run", "--research-project", "--general")]
    while args:
        flag = args.pop(0)
        if flag[2:] not in choices or not flag.startswith("--") or not args:
            sys.exit("Usage: relay.py onboard [--name NAME] [--assistant-name NAME] [--pronouns he|she|they] [--key KEY[,KEY]] [--permissions MODE] "
                     "[--model MODEL] [--effort EFFORT] [--voice VOICE] [--orchestrator t3|herdr|pi|none] [--projects-folder PATH] [--memory shared|rook] "
                     "[--screenshots on|off] [--builder skip|THREAD|PROVIDER:MODEL:EFFORT] [--subagents MODEL] "
                     "[--everystate yes|no] [--shared-agents yes|no] [--omarchy-tools yes|no] [--starters ID[,ID]] [--main-project FOLDER[,FOLDER]] "
                     "[--general] [--first-project FOLDER] [--research-project] [--as t3|herdr|pi|none] [--dry-run]")
        choices[flag[2:]] = args.pop(0).strip()
    saved = read_settings()[0]
    name = choices["name"]
    if name is not None and not valid({"owner_name": name}):
        sys.exit(f"{name!r} is not a name Rook can use. Give a name of up to 40 letters.")
    me = choices["assistant-name"]
    if me is not None and not valid({"assistant_name": me}):
        sys.exit(f"{me!r} is not a name Rook can take. Give a name of up to 40 letters.")
    pronouns = choices["pronouns"] and choices["pronouns"].lower()
    if pronouns is not None and pronouns not in settings.OWNER_PRONOUNS:
        sys.exit(f"{pronouns} are not pronouns Rook knows. Choose {', '.join(settings.OWNER_PRONOUNS)}.")
    # Left out, the talk keys and the permission mode keep what is saved (rook included), else the defaults.
    keys = settings.talk_keys_in_force(saved, settings.HOLD_KEYS)[0] if choices["key"] is None else None  # "Keep it".
    if desk.uses_helper() and keys is not None:
        keys = settings.helper_talk_keys(keys)
    offered = MAC_TALK_KEYS if desk.IS_MAC else settings.WINDOWS_TALK_KEY_NAMES if desk.IS_WINDOWS else TALK_KEYS
    wanted = [offered[0]] if choices["key"] is None else [k.strip() for k in choices["key"].split(",") if k.strip()]
    key = [settings.talk_key_name(name) for name in wanted]
    if not key or any(k not in offered for k in key):
        sys.exit(f"{choices['key']} is not a talk key Rook offers. Choose {', '.join(offered)}.")
    key = list(dict.fromkeys(key))
    mode = (saved.get("permission_mode", settings.PERMISSION_MODE) if choices["permissions"] is None
            else choices["permissions"].lower())
    if mode not in PERMISSION_MODES and not (choices["permissions"] is None and mode in settings.PERMISSION_MODES):
        sys.exit(f"{mode} is not a permission mode. Choose {', '.join(PERMISSION_MODES)}.")
    model, effort = choices["model"], choices["effort"]  # Rook's own agent, from the next start.
    if model is not None and "agent_model" not in valid({"agent": saved.get("agent", "claude"), "agent_model": model}):
        sys.exit(f"{model} is not a model of Rook's agent, {saved.get('agent', 'claude')}.")
    if effort is not None and effort not in settings.EFFORTS:
        sys.exit(f"--effort takes {', '.join(settings.EFFORTS)}.")
    if choices["as"] and (not dry or choices["as"] not in STAND_INS):
        sys.exit("--as takes t3, herdr, pi or none, and only with --dry-run: a rehearsal changes nothing.")
    orchestrator = (choices["orchestrator"] or choices["as"] or saved.get("orchestrator") or settings.ORCHESTRATOR).lower()
    if orchestrator not in settings.ORCHESTRATORS:
        sys.exit(f"{orchestrator} is not a coding tool Rook knows. Choose {', '.join(settings.ORCHESTRATORS)}.")
    folder = choices["projects-folder"]
    if folder is not None:
        folder = os.path.abspath(os.path.expanduser(folder))
        if os.path.exists(folder) and not os.path.isdir(folder):
            sys.exit(f"{folder} is a file, not a folder. Choose another place for projects.")
    shared = choices["memory"]
    if shared not in (None, "shared", "rook"):
        sys.exit("--memory takes shared or rook.")
    if shared == "shared" and not shutil.which("claude"):
        sys.exit("The shared memory needs Claude Code for your projects, and it is not installed. Keep Rook's own "
                 "memory: give --memory rook.")
    # Left out, screenshots keep the saved value, else on.
    shots = (saved.get("screenshots") if saved.get("screenshots") in settings.SCREENSHOTS else settings.SCREENSHOTS[0]) \
        if choices["screenshots"] is None else choices["screenshots"].lower()
    if shots not in settings.SCREENSHOTS:
        sys.exit("--screenshots takes on or off.")
    builder = choices["builder"]
    parts = builder.split(":")
    word = r"[A-Za-z0-9][\w.-]*"  # Never a flag: no leading dash, no spaces.
    t3_build = (len(parts) == 3 and parts[0] in EFFORT_OPTIONS and re.fullmatch(word, parts[1])
                and parts[2] in settings.EFFORTS)
    if builder != "skip" and not t3_build and not re.fullmatch(rf"{word}(:{word})?", builder):
        sys.exit("--builder takes skip, a thread id, or provider:model:effort, such as claudeAgent:claude-opus-5-5:high, "
                 f"with a provider of {' or '.join(EFFORT_OPTIONS)} and an effort of {', '.join(settings.EFFORTS)}.")
    if choices["everystate"] not in ("yes", "no") or choices["shared-agents"] not in ("yes", "no"):
        sys.exit("--everystate and --shared-agents take yes or no.")
    starters = list(dict.fromkeys(s.strip().lower() for s in (choices["starters"] or "").split(",") if s.strip()))
    if any(sid not in starter_ids() for sid in starters):
        sys.exit(f"--starters takes {', '.join(starter_ids())}, separated by commas.")
    if starters and orchestrator not in ("t3", "herdr"):
        sys.exit(f"Starter threads need T3 Code or Herdr, so give no --starters with {orchestrator}.")
    first = choices["first-project"]
    if first is not None and orchestrator not in ("t3", "herdr"):
        sys.exit(f"A first project needs T3 Code or Herdr, so give no --first-project with {orchestrator}.")
    first = starter_folder(first, saved, folder, exists=False) if first else None
    mains = list(dict.fromkeys(  # ponytail: a folder name with a comma cannot be given; none is expected.
        starter_folder(m, saved, folder, exists=not dry and os.path.abspath(os.path.expanduser(m.strip())) != first)
        for m in (choices["main-project"] or "").split(",") if m.strip()))
    if starters and not mains:
        if not first:
            sys.exit("--starters needs --main-project, the folder of the project the person works on most.")
        mains = [first]
    if general and (orchestrator != "t3" or not starters or len(mains) != 1):
        sys.exit("--general needs T3 Code, --starters and one --main-project, the project that holds the general set.")
    general = os.path.expanduser(folder or projects_folder_in_force(saved)[0]) if general else None
    have = models.available(CATALOG)
    try:
        picks = {sid: starter_pick(sid, have) for sid in starters}
    except ValueError as error:
        sys.exit(str(error))
    unchosen = fold(choices["voice"]) == "none"  # The audition could not play: the voice stays as it is.
    voice = None if unchosen else (match_voice(choices["voice"], [{"name": m} for m in MEDIUM_VOICES])[0]
                                   or settings.renamed_voice(choices["voice"]))  # An old name, such as Southern Ember.
    setting = "voice_medium" if voice else "voice"
    if not voice and not unchosen:
        catalogue, error = voices()
        voice, problem = match_voice(choices["voice"], catalogue) if catalogue else (None, error)
        if not voice:
            sys.exit(f"There is no voice named {choices['voice']!r}. The medium voices are {', '.join(MEDIUM_VOICES)}. "
                     f"{problem}")
    engine = "medium" if setting == "voice_medium" else "small"
    now = {"talk_keys": keys if keys is not None else key, "screenshots": shots, **({} if unchosen else {setting: voice, "voice_engine": engine}),
           **({"projects_folder": folder} if folder else {})}
    omarchy_tools = choices["omarchy-tools"] and choices["omarchy-tools"].lower()
    if omarchy_tools not in (None, "yes", "no"):
        sys.exit("--omarchy-tools takes yes or no.")
    later = {"permission_mode": mode, "orchestrator": orchestrator, **({"owner_name": name.strip()} if name else {}),
             **({"owner_pronouns": pronouns} if pronouns else {}),
             **({"assistant_name": me.strip()} if me else {}),
             **({"agent_model": model} if model else {}), **({"agent_effort": effort} if effort else {})}
    if omarchy_tools is not None:
        later["plugins"] = {**(saved.get("plugins") or {}),
                            "omarchy": omarchy_tools == "yes", "makase": omarchy_tools == "yes"}
    words = ", ".join(f"{k} {', '.join(v) if isinstance(v, list) else v}" for k, v in {**later, **now}.items())
    timing = ("The voice, the talk key and screenshots apply at once" if not unchosen else "The talk key and "
              "screenshots apply at once, and the voice stays as it is") + "; the name, the pronouns, the permission mode " \
        "and the coding tool at Rook's next start."
    py = f"{sys.executable} {SCRIPT}"
    steps = []  # What a real apply does after the settings, in order.
    permissions_note = ""
    if orchestrator == "herdr" and mode == "full" and (
            saved.get("agent", "claude") == "claude" or any(p["herdr"] == "claude" for p in picks.values())):
        permissions_note = (" Herdr's Claude Code agents keep their own permissions. Only on request, Rook can set "
                            'permissions.defaultMode to "bypassPermissions" in ~/.claude/settings.json. '
                            "This affects all Claude Code projects and skips permission prompts.")
    if t3_build and orchestrator == "t3" and settings.build_thread_details(saved).get("builder"):
        steps.append("start no build thread, because Rook already has one")
    elif t3_build and orchestrator == "t3":
        steps.append(f"add Rook's folder to T3 Code with t3 project add {ROOK_ROOT} --title Rook, if it is missing, then "
                     f"start its build thread with t3 thread start {ROOK_ROOT} - --json --title \"Rook builder\" "
                     f"--provider {parts[0]} --model {parts[1]} --option {EFFORT_OPTIONS[parts[0]]}={parts[2]}")
    elif t3_build:
        steps.append("record the build thread choice for later: " + ("there is no coding tool yet" if orchestrator == "none"
                     else f"{orchestrator} cannot start one with a chosen model yet"))
    elif builder != "skip":
        steps.append(f"record thread {builder} as Rook's build thread")
    if first:
        steps.append(f"make the folder {first} if it is missing, and add it to T3 Code with t3 project add {first}"
                     if orchestrator == "t3" else f"prepare {first} as a Git project for Herdr and trust it in Claude Code")
    for main in mains if starters else ():
        starting = ", ".join(f"the {sid} starter \"{starter_title(sid, main, bool(general))}\" on {models.said(p)}"
                             for sid, p in picks.items())
        steps.append(f"add {main} to T3 Code with t3 project add {main}, then start {starting} with t3 thread start, "
                     f"beside the build thread and within {T3_WAIT} seconds in all, unless its title is there already"
                     if orchestrator == "t3" else
                     f"start {starting} in Herdr with relay.py herdr start, one at a time, unless its agent is there "
                     "already")
    if research:
        steps.append(f"make the research project with {py} project new research" if orchestrator == "t3" else
                     "make no research project, because it needs T3 Code")
    if t3_build:
        steps.append(f"write the build thread choice to {PREFERENCES}")
    if folder and not os.path.isdir(folder):
        steps.append(f"make the folder {folder}")
    if shared == "shared" and not memory.is_shared():
        steps.append(f"install the shared memory with {py} memory install-shared")
    if choices["shared-agents"] == "yes":
        steps.append("link the coding agents to one shared setup: " + " ".join(shared_agents(dry=True)[0]))
    if omarchy_tools == "yes":
        _, has_makase_now, has_omarchy_cli = detect_omarchy()
        if not has_makase_now:
            if has_omarchy_cli:
                steps.append(f"install the Omarchy Makase tool with omarchy plugin add {MAKASE_PLUGIN_URL} --enable")
            else:
                steps.append("not install Makase automatically, because the omarchy CLI was not found on PATH")
    if choices["everystate"] == "yes":
        try:
            if not (t3_build or builder != "skip" or settings.build_thread_details(saved).get("builder")):
                raise StepFailed("there is no build thread for it")
            steps.append(install_everystate(dry=True))
        except StepFailed as error:
            steps.append(f"not install Everystate, because {error}")
    if dry:
        print(f"Dry run: nothing changed. A real apply sets {words}. {timing}{permissions_note}"
              + (" Then it would " + "; then ".join(steps) + "." if steps else "")
              + (" The shared memory is already installed here." if shared == "shared" and memory.is_shared() else "")
              + (" Rook keeps its own memory." if shared == "rook" else ""))
        return
    if orchestrator == "t3" and (first or t3_build or starters or research):
        require_t3_pair(saved)
    old = CONFIG.read_text() if CONFIG.exists() else None
    saved, previous = read_settings()
    old_mode = stat.S_IMODE(CONFIG.stat().st_mode) if old is not None else 0o600
    changed = {**later, **now}
    try:
        write_settings({**saved, **changed},
                       {**previous, **{k: saved[k] for k in changed if k in saved and saved[k] != changed[k]}})
    except (OSError, ValueError) as exc:
        sys.exit(f"Could not save the choices, so nothing changed: {str(exc).rstrip('.')}.")
    answer = ask_rook("apply") if ask_rook("get") else {"ok": True, "stopped": True}
    if not answer or not answer.get("ok"):
        if old is None:
            CONFIG.unlink(missing_ok=True)
        else:
            atomic_write_text(CONFIG, old, mode=old_mode)
        sys.exit(f"Rook could not apply the choices, so nothing changed: "
                 f"{(answer or {}).get('error', 'Rook stopped answering.')}")
    done = [f"Set {words}. " + ("Rook is not running, so all of it takes effect at its next start."
                                if answer.get("stopped") else timing)]
    missed = []

    def step(what, action):
        """Run one step alone. A failure becomes one plain line, and the steps after it still run."""
        try:
            line = action()
            if line:
                done.append(line)
            return True
        except Exception as error:  # noqa: BLE001 - no step may stop the others, or reach the person as a traceback.
            missed.append(f"I could not {what}, because {plain_reason(error)}.")
            return False

    def make_folder():
        if folder and not os.path.isdir(folder):
            os.makedirs(folder)
            return f"Made the projects folder {folder}."
        return None

    def install_memory():
        if memory.is_shared():
            return "The shared memory is already installed here."
        ok, message = memory.install_shared()
        if not ok:
            raise StepFailed(message.rstrip(".").removeprefix("Refused: "))
        return message

    def record_builder(entry):
        saved_now, previous_now = read_settings()
        write_settings({**saved_now, "build_threads": {**saved_now.get("build_threads", {}), "builder": entry}},
                       previous_now, updated={"build_threads"}, updated_build_threads={"builder"})

    def builder_threads():
        """Rook's build threads in T3 Code, newest first, by their title. Raise StepFailed when T3 Code cannot say."""
        listed = subprocess.run(["t3", "thread", "list", "--project", str(ROOK_ROOT), "--json"], capture_output=True,
                                text=True, timeout=left(deadline), **desk.subprocess_kwargs())
        if listed.returncode != 0:  # Without the list, a start could make a second thread.
            raise StepFailed("T3 Code could not list its threads, so I could not check for one started earlier")
        return [t["threadId"] for t in json.loads(listed.stdout) if t.get("title") == BUILDER_TITLE]

    deadline = time.monotonic() + T3_WAIT  # One budget for every start below, so the apply stays under the shell limit.
    batch = []  # (what, finish) for each T3 Code start begun, collected once all of them run side by side.

    def start_builder():
        existing = settings.build_thread_details(read_settings()[0]).get("builder")
        if existing:
            thread = existing if isinstance(existing, str) else existing["thread"]
            return f"Rook's build thread {thread} already exists, so I started no other."
        entry = {"machine": watch.local_machine(), "provider": parts[0], "model": parts[1], "effort": parts[2],
                 **({"subagents": choices["subagents"]} if choices["subagents"] else {})}
        if BUILDER_STARTING.exists():  # An earlier apply began a start: find its thread before starting another.
            found = builder_threads()
            if found:
                record_builder({**entry, "thread": found[0]})
                BUILDER_STARTING.unlink(missing_ok=True)
                return f"Found the build thread {found[0]} that an earlier setup started, and recorded it."
            if time.time() - BUILDER_STARTING.stat().st_mtime < STARTING_STALE:
                raise StepFailed("an earlier start may still be under way in T3 Code. Ask me again in a few minutes")
        subprocess.run(["t3", "project", "add", str(ROOK_ROOT), "--title", "Rook"], capture_output=True, text=True,
                       timeout=left(deadline), **desk.subprocess_kwargs())  # Already there is fine.
        brief = BUILD_BRIEF.format(owner=name or OWNER, root=ROOK_ROOT, python=sys.executable,
                                   subagents=f" Use {choices['subagents']} at high effort for your sub-agents, unless told otherwise."
                                   if choices["subagents"] else "")
        atomic_write_text(BUILDER_STARTING, datetime.now().isoformat(timespec="seconds") + "\n")
        try:  # T3 Code's own default access for new threads: Rook names no mode.
            proc = t3_launch(str(ROOK_ROOT), BUILDER_TITLE, {"provider": parts[0], "id": parts[1], "effort": parts[2],
                                                             "option": EFFORT_OPTIONS[parts[0]]}, settings.render(brief))
        except BaseException:
            BUILDER_STARTING.unlink(missing_ok=True)
            raise

        def finish():
            try:
                thread = t3_started(proc, deadline)
            except subprocess.TimeoutExpired:
                raise StepFailed("T3 Code did not answer in time. The thread may still start: ask me to run setup "
                                 "again in a few minutes, and I will find it") from None
            except BaseException:
                BUILDER_STARTING.unlink(missing_ok=True)
                raise
            record_builder({**entry, "thread": thread})  # At once, before any other step.
            BUILDER_STARTING.unlink(missing_ok=True)
            return f"Started Rook's build thread {thread} in T3 Code."
        batch.append(("start the build thread", finish))
        return None

    def start_starters(main):
        lines, begun = t3_starters(starters, main, deadline, have, general)
        batch.extend((f"start the {sid} starter thread", lambda row=(sid, title, proc): starter_started(
            row[0], row[1], main, row[2], deadline, bool(general))) for sid, title, proc in begun)
        return " ".join(lines) or None

    def start_herdr_starters(main):
        lines, not_done = herdr_starters(starters, main, deadline, have)
        missed.extend(not_done)
        return " ".join(lines) or None

    def make_first_project():
        made = not os.path.isdir(first)
        project = Path(first)
        project.mkdir(parents=True, exist_ok=True)
        if not (project / ".git").exists():
            git = subprocess.run(["git", "init", "-q", first], capture_output=True, text=True, timeout=left(deadline),
                                 **desk.subprocess_kwargs())
            if git.returncode:
                raise StepFailed(f"git init failed in {first}: {git.stderr.strip()[:160]}")
        if made or orchestrator == "herdr":
            import herdr
            herdr.pretrust_claude_folder(first)
        if orchestrator == "herdr":
            return f"Prepared your first project, {first}, for Herdr."
        ran = subprocess.run(["t3", "project", "add", first], capture_output=True, text=True, timeout=left(deadline),
                             **desk.subprocess_kwargs())
        if ran.returncode and "already exists" not in ran.stdout + ran.stderr:
            raise StepFailed("T3 Code refused it: " + ((ran.stderr or ran.stdout).strip()[:160] or "no reason given"))
        return f"{'Made' if made else 'Added'} your first project, {first}, in T3 Code."

    step("make the projects folder", make_folder)  # First: the first project and the research project go inside it.
    if first and not step("make your first project", make_first_project):
        mains = [main for main in mains if main != first]
    if t3_build and orchestrator == "t3":
        step("start the build thread", start_builder)
    elif t3_build:
        done.append("Recorded the build thread choice. " + ("There is no coding tool yet" if orchestrator == "none" else
                    f"{orchestrator} cannot start one with a chosen model yet") + ", so it is set up later.")
    elif builder != "skip":
        def record_named():
            record_builder({"thread": builder, "machine": watch.local_machine()})
            return f"Recorded thread {builder} as Rook's build thread."
        step("record the build thread", record_named)
    for main in mains if starters and orchestrator == "t3" else ():
        step("start the starter threads", lambda main=main: start_starters(main))
    if research and orchestrator == "t3":
        step("make the research project", lambda: research_project(deadline))
    elif research:
        done.append("Made no research project, because it needs T3 Code.")
    for what, finish in batch:  # Never written to build_threads: a starter is no build thread.
        step(what, finish)
    for main in mains if starters and orchestrator == "herdr" else ():
        step("start the starter agents", lambda main=main: start_herdr_starters(main))
    if t3_build:
        step("save the build thread choice", lambda: write_build_preferences(parts, choices["subagents"]))
    if shared == "shared":
        step("install the shared memory", install_memory)
    if choices["shared-agents"] == "yes":  # Before Everystate, so its skill lands in the shared folder.
        def link_agents():
            lines = shared_agents(dry=False)[0]
            missed.extend(f"I could not finish the shared setup: {line}" for line in lines if "stopped" in line)
            return " ".join(line for line in lines if "stopped" not in line)
        step("link the shared setup", link_agents)
    if omarchy_tools == "yes":
        def install_makase():
            _, has_makase_now, has_omarchy_cli = detect_omarchy()
            if has_makase_now:
                return "Makase is already installed here, and the Omarchy and Makase plugins are enabled."
            if not has_omarchy_cli:
                raise StepFailed("the omarchy CLI is not on PATH. Run omarchy plugin add "
                                 f"{MAKASE_PLUGIN_URL} --enable once available")
            done_proc = subprocess.run(
                ["omarchy", "plugin", "add", MAKASE_PLUGIN_URL, "--enable"],
                capture_output=True, text=True, timeout=120, **desk.subprocess_kwargs())
            if done_proc.returncode != 0:
                msg = (done_proc.stderr or done_proc.stdout or f"exit {done_proc.returncode}").strip().splitlines()[-1]
                raise StepFailed(msg)
            return "Installed the Omarchy Makase tool and enabled the Omarchy and Makase plugins."
        step("install the Omarchy Makase tool", install_makase)
    if choices["everystate"] == "yes":
        def everystate():
            if not settings.build_thread_details(read_settings()[0]).get("builder"):
                raise StepFailed("there is no build thread for it")
            return install_everystate(dry=False)
        step("install Everystate", everystate)
    step("save the onboarding record", lambda: atomic_write_text(ONBOARDING, json.dumps({
        "recorded": datetime.now().isoformat(timespec="seconds"), "applied_now": now, "at_next_start": later,
        "memory": shared, "builder": builder, "subagents": choices["subagents"], "result": done[1:],
        "not_done": missed}, indent=2) + "\n"))
    print(" ".join(done) + permissions_note + ("" if not missed else " Not done: " + " ".join(missed)
                            + " Everything else is done. To finish the rest later, ask me to run setup again: "
                              "it keeps what is already done."))
    relay.guide(None)  # Setup is over: the overlay drops its guide.


# relay.py verify: the checks a coding agent runs after the install and after each fix, until every piece of a first
# turn works. Each row checks the real thing where it can. Checks that must run as Rook runs them go through the
# running Rook (its probe request). It never reads a credential, and never clicks or approves anything.
VERIFY_ROWS = ("python", "models", "speech", "service", "desktop", "particles", "agent", "input", "output", "mic", "keys")
if desk.IS_WINDOWS:
    VERIFY_ROWS += ("rook-helper", "webview2", "voice")
VERIFY_START_WAIT = 45
VERIFY_SETTLE = 10  # Seconds between the two reads of the service's restart count: it must stay up.
TALK_SECONDS = 150  # How long --talk waits for the first spoken turn and its answer (onboarding starts there).
TALK_EARLY = 120  # A spoken turn that began up to this many seconds before the command still counts: the person may
                  # say hello a moment before the agent starts the command.
TALK_SENTENCE = "Rook is ready to talk."
INPUT_DIR = Path("/dev/input")  # Where the keyboards appear on Linux.


def rook_python(ctx):
    """Rook's own interpreter: the running Rook's, else the installer's environment, else this one."""
    installed = desk.venv_python(settings.DATA / "rook/venv")
    return Path(ctx.get("python") or (installed if installed.exists() else sys.executable))


def voice_python(ctx):
    """The small voice's interpreter, wherever Rook finds it."""
    found = ctx.get("voice") or settings.voice_python()
    return Path(found) if found else desk.venv_python(settings.DATA / "rook/voice-phonon")


def mac_app():
    """Rook.app where the installer put it, as Rook's launchd agent runs it."""
    return desk.mac_app()


def turns_rows(since=0, newer_than=None):
    """Rook's log rows from byte offset since, and the offset at the end. When Rook trimmed the log below since, it
    reads from the start again and keeps only rows at or after newer_than (an ISO time)."""
    path = desk.state_dir() / "rook/turns.jsonl"
    try:
        with open(path, "rb") as log:
            trimmed = log.seek(0, os.SEEK_END) < since
            log.seek(0 if trimmed else since)
            data = log.read()
            data = data[:data.rfind(b"\n") + 1]  # A line Rook is still writing waits for the next read.
            since = 0 if trimmed else since
    except OSError:
        return [], since
    rows = []
    for line in data.decode(errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and not (trimmed and newer_than and str(row.get("at", "")) < newer_than):
            rows.append(row)
    return rows, since + len(data)


def rows_before(end, newer_than):
    """The log rows in the last 512 KB before byte offset end whose time is at or after newer_than (an ISO time)."""
    path = desk.state_dir() / "rook/turns.jsonl"
    try:
        with open(path, "rb") as log:
            start = max(0, end - 512 * 1024)
            log.seek(start)
            data = log.read(end - start)
    except OSError:
        return []
    rows = []
    for line in data.decode(errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue  # Includes the line the 512 KB start cut in half.
        if isinstance(row, dict) and str(row.get("at", "")) >= newer_than:
            rows.append(row)
    return rows


def this_start_rows():
    """The log rows of Rook's current start: every row with the session of the newest service_started row."""
    rows = turns_rows()[0]
    session = next((row.get("session") for row in reversed(rows) if row.get("event") == "service_started"), None)
    return [row for row in rows if session and row.get("session") == session]


def bounded(argv, timeout, env=None):
    """(exit code, output) of argv with no input, or (None, why) when it could not run in time."""
    try:
        done = subprocess.run([str(a) for a in argv], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              timeout=timeout, env=env, **desk.subprocess_kwargs())
    except subprocess.TimeoutExpired:
        return None, f"did not finish in {timeout} s"
    except OSError as error:
        return None, error.strerror or str(error)
    return done.returncode, (done.stdout + done.stderr).strip()


def install_again():
    return "Run the install again, as in step 3 of INSTALL.md."


def row_helper(ctx):
    helper = Path(desk.helper_exe())
    if not helper.is_file():
        return False, f"Rook cannot find rook-helper.exe at {helper}.", install_again()
    return True, f"Rook uses {helper}.", None


def row_webview2(ctx):
    import winreg
    client = r"\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for base in (r"SOFTWARE\WOW6432Node", "SOFTWARE"):
            with contextlib.suppress(OSError):
                with winreg.OpenKey(root, base + client) as key:
                    version = winreg.QueryValueEx(key, "pv")[0]
                    if version and version != "0.0.0.0":
                        return True, f"Windows has WebView2 {version}.", None
    return False, "Rook cannot find WebView2.", "Run winget install Microsoft.EdgeWebView2Runtime."


def row_voice(ctx):
    python = voice_python(ctx)
    if not python.is_file() or bounded([python, "-c", "import ptts, sounddevice, numpy"], 15)[0] != 0:
        return False, f"Rook cannot load the voice packages with {python}.", install_again()
    return True, f"The voice environment loads at {python}.", None


def row_python(ctx):
    python = rook_python(ctx)
    if not python.exists():
        return False, f"Rook's Python environment is missing at {python}.", install_again()
    modules = "airtype, sounddevice, soundfile" + ("" if desk.uses_helper() else ", evdev")
    code, out = bounded([python, "-c", f"import {modules}"], 60)
    if code != 0:
        return False, f"Rook's Python cannot load its packages: {out.splitlines()[-1] if out else 'no answer'}.", install_again()
    uv = shutil.which("uv")
    version = bounded([uv, "--version"], 10)[1] if uv else "missing"
    return True, f"Rook's Python loads its packages (uv: {version}).", None


def row_models(ctx):
    saved = ctx["saved"]
    missing = []
    recogniser = settings.RECOGNISER_MODELS.get(saved.get("recogniser_model") or "en")
    code, out = bounded([rook_python(ctx), "-c", "import sys, airtype.asr as a, airtype.registry as r; "
                         "print('yes' if a.model_exists(r.get_model_spec(sys.argv[1])) else 'no')", recogniser], 30,
                        env=desk.airtype_env())
    if code != 0 or out.splitlines()[-1:] != ["yes"]:
        missing.append(f"the speech recogniser ({recogniser})")
    # The cache the running Rook reads, which may differ from this shell's.
    if ctx.get("running") and ctx.get("cache"):
        hub = Path(ctx.get("hf_home") or Path(ctx["cache"]) / "huggingface") / "hub"
    else:
        hub = Path(os.environ.get("HF_HOME") or desk.cache_dir() / "huggingface") / "hub"
    for repo in ("models--gradium--phonon-31m-en", "models--gradium--phonon-voices"):
        if not any((hub / repo / "snapshots").glob("*/*")):
            missing.append(f"the small voice ({repo.split('--')[-1]})")
    # Rook speaks with the medium voice at medium_voice_url. The installer points it at its own server on loopback;
    # any other address is a server on another computer, which needs no model here.
    from urllib.parse import urlparse
    host = urlparse(settings.medium_voice_url(saved)).hostname
    medium = saved.get("voice_engine") == "medium"
    remote = medium and host not in (None, "127.0.0.1", "localhost", "::1")
    local = medium and not remote
    if local and desk.IS_LINUX:
        if not any((settings.DATA / "rook/medium-voice/models").glob("*.gguf")):
            missing.append("the medium voice")
    if local and desk.IS_MAC and os.environ.get("ROOK_MEDIUM_QUANT", "8bit") == "8bit":
        # The 8-bit model's files at their pinned sizes; the install checked their SHA-256 when it fetched them.
        pinned = json.loads((ROOK_ROOT / "install/medium-voice-model-8bit.json").read_text())
        snapshot = (settings.DATA / "rook/medium-voice/models" / ("models--" + pinned["repo"].replace("/", "--"))
                    / "snapshots" / pinned["revision"])
        wrong = [name for name, (size, _sha) in pinned["files"].items()
                 if not (snapshot / name).is_file() or (snapshot / name).stat().st_size != size]
        if wrong:
            missing.append(f"the medium voice ({wrong[0]})")
    if missing:
        return False, "Missing on disk: " + ", ".join(missing) + ".", install_again()
    if remote:
        return True, (f"Every model is on disk. The medium voice runs on another computer ({host}), so it needs "
                      "none here."), None
    return True, "Every model is on disk.", None


def row_speech(ctx):
    """A round trip with no sound and no microphone: the small voice writes a sentence to a file, and the recogniser
    must read the same words back. It proves both models load and work."""
    import tempfile
    ffmpeg = desk.find_tool("ffmpeg")
    if not ffmpeg:
        command = ("winget install Gyan.FFmpeg" if desk.IS_WINDOWS else
                   "brew install ffmpeg" if desk.IS_MAC else "sudo pacman -S --needed ffmpeg")
        return False, "The speech round trip needs ffmpeg.", f"Install ffmpeg: {command}"
    if not row_models(ctx)[0]:  # Never a download: the recogniser's loader fetches a missing model by itself.
        return False, "The speech round trip needs every model on disk first.", install_again()
    if not voice_python(ctx).exists():
        return False, f"The small voice's environment is missing at {voice_python(ctx)}.", install_again()
    env = {**os.environ, "HF_HUB_OFFLINE": "1"}
    env["PATH"] = os.pathsep.join([str(Path(ffmpeg).absolute().parent), *os.get_exec_path(env)])
    if desk.uses_helper():  # A fresh install can verify speech before the launcher starts.
        desk.ensure_dir(desk.runtime_dir())
    with tempfile.TemporaryDirectory(prefix="rook-verify-", dir=desk.runtime_dir()) as folder:
        wav = Path(folder) / "speech.wav"
        code, out = bounded([voice_python(ctx), "-c", (
            "import sys, wave, numpy as np, ptts\n"
            "ptts.set_num_threads(2)\n"
            "m = ptts.TTS(None, quant='q8', lang='en')\n"
            "with m.stream(sys.argv[2], voice=sys.argv[3]) as audio:\n"
            "    data = np.concatenate([np.asarray(c, dtype=np.float32).ravel() for c in audio])\n"
            "with wave.open(sys.argv[1], 'wb') as w:\n"
            "    w.setnchannels(1); w.setsampwidth(2); w.setframerate(m.sample_rate)\n"
            "    w.writeframes((np.clip(data, -1, 1) * 32767).astype(np.int16).tobytes())\n"),
            wav, TALK_SENTENCE, ctx["saved"].get("voice") or "Miles"], 120, env)
        if code != 0 or not wav.exists():
            return False, f"The small voice could not speak: {out.splitlines()[-1] if out else 'no answer'}.", install_again()
        recogniser = settings.RECOGNISER_MODELS.get(ctx["saved"].get("recogniser_model") or "en")
        code, heard = bounded([rook_python(ctx), "-c", (
            "import sys, airtype.asr as a, airtype.registry as r\n"
            "a.active_model_spec = lambda: r.get_model_spec(sys.argv[2])\n"
            "model = a.load_model()\n"
            "model = model[0] if isinstance(model, tuple) else model\n"
            "print(a.transcribe_file(model, sys.argv[1]))\n"), wav, recogniser], 120, env=desk.airtype_env(env))
    words = set(re.findall(r"[a-z]+", heard.splitlines()[-1].lower())) if code == 0 and heard else set()
    wanted = set(re.findall(r"[a-z]+", TALK_SENTENCE.lower()))
    if len(words & wanted) < 3:
        return False, f"The recogniser heard {heard.splitlines()[-1] if heard else 'nothing'!r} for the test sentence.", install_again()
    return True, "The small voice spoke a test sentence to a file, and the recogniser read it back.", None


def row_service(ctx):
    state = desk.PLATFORM.service_health()
    running = ctx["running"]
    if desk.IS_WINDOWS:
        if not running or not state["active"]:
            return False, "The Windows launcher has no running Rook session.", "Start Rook and run relay.py verify again."
        time.sleep(ctx["settle"])
        if not desk.PLATFORM.service_health()["active"]:
            return False, "Rook stopped during the check.", "Check the launcher log in .local/state/rook."
        return True, "Rook answers through the Windows launcher.", None
    start = ("launchctl kickstart -k gui/$(id -u)/com.rook.companion" if desk.IS_MAC else
             "systemctl --user start rook.service")
    if state is None:
        return (True if running else False), ("Rook runs, with no login service." if running else
                                              "Rook is not running, and no login service is installed."), (
            None if running else install_again())
    if not state["active"]:
        return False, "Rook's service is not running.", f"Start it: {start}"
    time.sleep(ctx["settle"])
    later = desk.PLATFORM.service_health() or {}
    if not later.get("active") or later.get("restarts") != state["restarts"]:
        return False, "Rook keeps restarting.", ("Read why: tail -n 40 ~/Library/Logs/rook.err.log" if desk.IS_MAC else
                                                 "Read why: journalctl --user -u rook.service -o cat --since -5min")
    if not running:
        return False, "Rook's service runs, but Rook does not answer on its socket.", \
            ("Restart it: " + MAC_KICK if desk.IS_MAC else "Restart it: systemctl --user restart rook.service")
    return True, f"Rook's service is up and stayed up for {ctx['settle']} s.", None


def runtime_failure(detail):
    restart = MAC_KICK if desk.IS_MAC else "relay.py restart" if desk.IS_WINDOWS else "systemctl --user restart rook.service"
    return False, detail, f"Start or restart Rook: {restart}"


def row_desktop(ctx):
    probe = ctx["desktop"]
    if desk.IS_MAC and desk.mac_install()[0] == "python":
        if probe.get("panel"):
            return True, "Rook's Python desktop host is running.", None
        return runtime_failure("Rook's Python desktop host is not running.")
    if desk.uses_helper():
        if probe.get("panel"):
            return True, "Rook's panel runs, at the top centre of the screen.", None
        return runtime_failure("Rook's panel is not running.")
    if probe.get("overlay") is None:
        return runtime_failure("Rook did not report its desktop.")
    if probe.get("overlay"):
        return True, "Rook's overlay is up" + (" in a Hyprland session." if probe.get("hyprland") else "."), None
    if not probe.get("hyprland"):
        return False, "Rook found no Hyprland desktop session in its service.", \
            "Log out and in once, so the session starts Rook. Then run relay.py verify again."
    return False, "Rook's overlay is not running.", "Restart Rook: systemctl --user restart rook.service"


def row_particles(_ctx):
    native_dir = settings.DATA / "rook/native"
    override = os.environ.get("ROOK_PARTICLES_LIB")
    lib = Path(override) if (not desk.IS_MAC and not desk.IS_WINDOWS and override and os.path.isabs(override)) \
        else native_dir / "librook_particles_v2.so"
    marker = next((p for p in (lib.with_name("use-gl"), native_dir / "use-gl") if p.exists()), None)
    if os.environ.get("ROOK_PARTICLES") == "gl" or marker is not None:
        why = "ROOK_PARTICLES=gl is set" if os.environ.get("ROOK_PARTICLES") == "gl" else f"{marker} exists"
        target_marker = marker or (native_dir / "use-gl")
        return False, f"Native Rust particles are disabled ({why}; using legacy fallback).", \
            f"Remove {target_marker} and unset ROOK_PARTICLES, then restart Rook."
    if desk.IS_WINDOWS:
        helper = Path(desk.helper_exe())
        if helper.is_file() and helper.stat().st_size > 0:
            return True, f"Native Rust particle helper is installed at {helper}.", None
        return False, f"Native Rust particle helper is missing at {helper}.", install_again()
    if desk.IS_MAC:
        if desk.mac_install()[0] == "python":
            dylib = native_dir / "librook_particles_v2.dylib"
            if override and os.path.isabs(override) and Path(override).is_file():
                dylib = Path(override)
            if dylib.is_file() and dylib.stat().st_size > 0:
                return True, f"Rook's Metal particle library is installed at {dylib}.", None
            return False, f"Rook's Metal particle library is missing at {dylib}.", install_again()
        static_lib = native_dir / "librook_particles.a"
        app_bin = mac_app() / "Contents/MacOS/RookHelper"
        metal_linked = None
        if app_bin.is_file() and shutil.which("otool"):
            code, out = bounded(["otool", "-L", str(app_bin)], 5)
            if code == 0:
                metal_linked = "Metal.framework" in out
        if metal_linked is True:
            return True, f"Native Rust Metal particles are linked into {app_bin}.", None
        if metal_linked is False:
            if static_lib.is_file() and static_lib.stat().st_size > 0:
                return False, f"{app_bin} was built without Metal (WebKit fallback), though {static_lib} is present.", \
                    "Rebuild Rook.app with macos/RookHelper/build.sh (or re-run install/install.sh) to link Metal."
            return False, f"{app_bin} was built without native Rust Metal particles (WebKit fallback).", install_again()
        if static_lib.is_file() and static_lib.stat().st_size > 0:
            return True, f"Native Rust Metal particle library is staged at {static_lib}.", None
        return False, f"Native Rust Metal particle library is missing at {static_lib} (WebKit fallback).", install_again()
    if lib.is_file() and lib.stat().st_size > 0:
        return True, f"Native Rust Vulkan particle library is installed at {lib}.", None
    return False, f"Native Rust Vulkan particle library is missing at {lib} (OpenGL fallback).", install_again()


MIN_CLAUDE_VERSION = "2.1.280"


def row_agent(ctx):
    import harness
    if ctx["running"]:
        probe = ask_rook("probe agent") or {}
        if not probe.get("ok"):
            return None, "Rook did not answer the sign-in probe.", None
        if probe.get("fallback"):
            return False, f"Rook runs on Claude Code for now: {probe['fallback']}", \
                "Fix the chosen agent, or set agent to claude, then restart Rook."
        name, state, sentence, where = probe.get("agent"), probe.get("state"), probe.get("sentence"), "in Rook's own session"
    else:
        chosen, problem = harness.pick(ctx["saved"])
        if problem:
            return False, problem, "Install the chosen agent, then run relay.py verify again."
        name, (state, sentence), where = chosen.name, chosen.signin_status(), "in this shell, since Rook is not running"
    if name == "Claude Code":
        ran = harness.status_run(["claude", "--version"])
        version = re.search(r"(?m)^(\d+\.\d+\.\d+)", ran[1]) if ran and ran[0] == 0 else None
        if version and tuple(map(int, version[1].split("."))) < tuple(map(int, MIN_CLAUDE_VERSION.split("."))):
            return False, (f"Claude Code {version[1]} is older than {MIN_CLAUDE_VERSION}; "
                           "run 'claude update' or 'brew upgrade --cask claude-code'."), None
    if state == "out":
        return False, sentence, "When that is done, run relay.py verify --only agent again."
    if state == "in":
        return True, f"{name} is signed in, checked {where}.", None
    return None, (f"{name}'s status command gave no plain answer." if name in ("Claude Code", "Codex") else
                  f"{name} has no sign-in status to check."), "Step 10's relay.py verify --only talk proves it with one real turn."


def row_output(ctx):
    device = desk.audio_device("output")
    if device["kind"] == "virtual":
        return False, f"Rook's voice goes to {device['name']}, which is not a speaker.", \
            f"Pick your speakers or headphones in {desk.PLATFORM.sound_settings}."
    if device["kind"] == "none":
        return False, "This computer has no sound output.", "Plug in speakers or headphones."
    if device.get("muted"):
        return False, f"{device['name'] or 'The default output'} is muted.", \
            f"Unmute it in {desk.PLATFORM.sound_settings}, then run relay.py verify again."
    return (True if device["kind"] == "real" else None), \
        f"Sound goes to {device['name'] or 'the default output'}" + ("." if device["kind"] == "real" else
                                                                   ", which cannot be told apart from a virtual one."), None


def row_input(ctx):
    device = desk.audio_device("input")
    problem = desk.input_problem(device)
    if problem:
        return False, problem, (f"Plug in a microphone, or pick it in {desk.PLATFORM.sound_settings}. Then run "
                                "relay.py verify again.")
    if device.get("muted"):
        return False, f"{device['name'] or 'The default input'} is muted.", \
            f"Unmute it in {desk.PLATFORM.sound_settings}, then run relay.py verify again."
    return (True if device["kind"] == "real" else None), \
        f"The microphone is {device['name'] or 'the default input'}" + ("." if device["kind"] == "real" else
                                                                        ", which cannot be told apart from a virtual one."), None


MAC_KICK = "launchctl kickstart -k gui/$(id -u)/com.rook.companion"


def row_mic_mac(ctx):
    """The microphone permission for this Rook.app, asked inside Rook: from the agent's shell, macOS would answer for
    that shell instead."""
    access = ctx["mic"].get("access")
    if access is None:
        return runtime_failure("Rook did not report microphone access.")
    if not access:
        return False, "Rook may not use the microphone.", (
            "Run relay.py mac-access ask microphone, and have the person click Allow. If no "
            f"dialog appears, they turn on {desk.mac_install()[1]} in System Settings, Privacy & Security, Microphone.")
    return True, "Rook may use the microphone.", None


def row_keys_mac(ctx):
    """Input Monitoring in force for this build, and the helper's key tap live, both from inside Rook. A switch that
    shows on for an older, differently signed Rook.app reads false here, which is the truth: the key stays deaf."""
    probe = ctx["keys"]
    access, ready = probe.get("access"), probe.get("ready")
    if access is None:
        return runtime_failure("Rook did not report Input Monitoring access.")
    if not access:
        host, identity = desk.mac_install()
        if host == "python":
            if identity != "Rook":
                return False, f"Input Monitoring is off for {identity}.", (
                    f"Run relay.py mac-access setup. It opens System Settings and highlights {identity} in Finder so the "
                    f"person can drag {identity} into Input Monitoring and Screen Recording (or click +) and turn both on. "
                    "Choose Later if macOS asks to quit. Rook restarts once after setup.")
            return False, f"Input Monitoring is off for {identity}.", (
                f"Run relay.py mac-access setup. Enable Input Monitoring and Screen Recording for {identity}. "
                "Choose Later if macOS asks to quit. Rook restarts once after setup.")
        return False, "Input Monitoring is not on for this Rook, so it cannot hear its talk key.", (
            f"Run relay.py mac-access setup. If needed, run open -R {mac_app()} and tell the person: \"Turn on Rook in "
            "Input Monitoring. If Rook is not in the list, drag it in from the Finder window I opened, or click + "
            "and pick it.\" And: \"If Rook already shows on there, remove that entry with -, then add this one.\" "
            "Resume with relay.py mac-access setup.")
    if ready is None:  # The helper never said whether its key listener started.
        return False, "Rook's key listener is not running.", f"Restart Rook: {MAC_KICK}"
    if not ready:
        if "not granted" in str(probe.get("reason") or ""):
            return False, "Input Monitoring is on, but Rook's key listener started before it.", f"Restart Rook: {MAC_KICK}"
        return False, f"Rook's key listener could not start: {str(probe.get('reason') or 'no reason given').rstrip('.')}.", \
            f"Restart Rook: {MAC_KICK}"
    keys = probe.get("keys")
    heard = " and ".join(map(settings.key_words, keys)) if isinstance(keys, list) and keys else "its talk key"
    return True, f"Input Monitoring is on for this Rook, and it listens for {heard}.", None


def row_mic(ctx):
    if desk.IS_MAC:
        return row_mic_mac(ctx)
    access = ctx["mic"].get("access")
    if access is None and desk.IS_WINDOWS and ctx["mic"].get("ok"):
        return None, "Windows did not report microphone access.", "Check Settings > Privacy & security > Microphone."
    if access is None:
        return runtime_failure("Rook did not report microphone access.")
    if not access:
        return False, "Rook may not use the microphone.", "Allow it for Rook in your system's privacy settings."
    return True, "Rook may use the microphone.", None


def row_keys(ctx):
    if desk.IS_MAC:
        return row_keys_mac(ctx)
    probe = ctx["keys"]
    if desk.IS_WINDOWS:
        if probe.get("ready") is None:
            return runtime_failure("The Windows helper has not reported its talk keys.")
        if not probe["ready"]:
            return False, probe.get("reason") or "The talk key listener failed.", "Run relay.py restart."
        return True, "Rook listens for " + ", ".join(map(settings.key_words, probe.get("keys") or ())) + ".", None
    access = probe.get("access")
    if access is None:
        return runtime_failure("Rook did not report keyboard access.")
    if not access:
        return False, "Rook's service is not in the input group, so the talk key cannot reach it.", \
            "Run sudo usermod -aG input \"$USER\" in your own terminal, then log out and in again."
    if "no_keyboard" in [row.get("event") for row in this_start_rows()]:
        if not any(INPUT_DIR.glob("event*")):  # No device at all, as in a container or a remote session.
            return False, "This computer shows Rook no keyboard at all: there is no device under /dev/input.", \
                ("Plug a keyboard into this computer. In a virtual machine or a container, pass the input devices "
                 "through. Until then the talk key cannot work on this computer: tell the person, and if they agree, go on "
                 "with the other steps.")
        return False, "Rook is in the input group but opened no keyboard.", \
            "Check that a keyboard is plugged in, then restart Rook: systemctl --user restart rook.service"
    return True, "Rook reads the keyboards for the talk key.", None


def early_turns(rows):
    """The spoken turns in rows from before the command: (whether one was answered with no failure and spoken, the
    turns still waiting for their answer, the last failure Rook said for one). A failed turn never counts."""
    turns, failure = set(), None
    for row in rows:
        event = row.get("event")
        if event == "request" and row.get("source") == "spoken":
            turns.add(row.get("turn"))
        elif event == "response" and turns.intersection(row.get("turns") or []):
            if row.get("failure"):
                turns.difference_update(row["turns"])
                failure = row["failure"]
            else:
                turns.update(row["turns"])
        elif event == "speech" and row.get("turn") in turns and not row.get("error"):
            return True, turns, failure
    return False, turns, failure


def row_talk(ctx):
    """One real first turn: the person holds the talk key and speaks; Rook's own log shows each link of the chain."""
    key = settings.talk_keys_in_force(ctx["saved"], settings.HOLD_KEYS)[0]
    if desk.uses_helper():
        key = settings.helper_talk_keys(key)
    name = settings.key_words(key[0]) if key else "the talk key"
    if desk.uses_helper() and not ctx["keys"].get("ready"):
        return row_keys(ctx)
    since = ctx.get("since", turns_rows()[1])
    ctx["say"](f"Waiting for one spoken turn: hold {name}, say hello, and let go. Rook answers out loud.")
    passed = True, "Rook heard you, its agent answered, and its voice spoke.", None
    ok, turns, failure = early_turns(ctx.get("early") or ())  # A hello said a moment before the command started.
    if ok:
        return passed
    deadline, empty = time.monotonic() + ctx["talk_seconds"], False
    while time.monotonic() < deadline:
        rows, since = turns_rows(since, ctx.get("started_at"))
        for row in rows:
            event = row.get("event")
            if event == "mic_silent" and not turns:  # Pure digital silence, as the turn path measures it.
                return False, desk.silence_sentence(), "Pick a real microphone, then run relay.py verify --only talk again."
            if event == "empty_transcript":
                empty = True  # A press with no words: a short or quiet press. Keep waiting for a real one.
            if event == "request" and row.get("source") == "spoken":
                turns.add(row.get("turn"))
            if event == "response" and turns.intersection(row.get("turns") or []):
                if row.get("failure"):
                    return False, f"Rook heard you, but its agent failed, and Rook said: {row['failure']}", \
                        "Fix what Rook said, then run relay.py verify --only talk again."
                turns.update(row["turns"])  # A second press joins the first: its answer speaks for either.
            if event == "speech" and row.get("turn") in turns:
                if row.get("error"):
                    return False, f"Rook answered, but its voice failed: {row['error']}", install_again()
                return passed
        time.sleep(0.3)
    if not turns and empty:
        return False, "Rook got the key press but heard no words, or no sound.", \
            "Hold the key the whole time you speak. If you did, run relay.py verify --only input."
    if not turns and failure:  # Rook heard the earlier try: say what happened to it.
        return False, f"Rook heard your earlier try, but its agent failed, and Rook said: {failure}", \
            "Fix what Rook said, then run relay.py verify --only talk again and say hello once more."
    if not turns:
        return False, "Nothing reached Rook from the talk key.", "Run relay.py verify --only keys,mic,input."
    return False, "Rook heard you, but no answer was spoken in time.", "Run relay.py verify --only agent."


ROW_CHECKS = {"python": row_python, "models": row_models, "speech": row_speech, "service": row_service,
              "desktop": row_desktop, "particles": row_particles, "agent": row_agent, "input": row_input,
              "output": row_output, "mic": row_mic, "keys": row_keys, "talk": row_talk}
if desk.IS_WINDOWS:
    ROW_CHECKS.update({"rook-helper": row_helper, "webview2": row_webview2, "voice": row_voice})


def startup_probes(rows, say):
    """The inbox may answer before the helper has started. Poll unfinished probes on one clock."""
    if not set(rows).intersection(("service", "desktop", "keys", "mic", "talk")):
        return {"running": bool((ask_rook("get", wait=5) or {}).get("ok"))}
    deadline = time.monotonic() + VERIFY_START_WAIT
    pending = [name for name in ("desktop", "keys", "mic") if name in rows or
               (name == "keys" and "talk" in rows and desk.uses_helper())]
    probes = {"running": False, **{name: {} for name in pending}}
    waiting = False
    while (left := deadline - time.monotonic()) > 0:
        if not probes["running"]:
            answer = ask_rook("get", wait=min(5, left))
            probes["running"] = bool(answer and answer.get("ok"))
        if probes["running"]:
            for name in pending.copy():
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                probe = ask_rook(f"probe {name}", wait=min(5, left)) or {}
                probes[name] = probe
                if name == "desktop":
                    ready = probe.get("panel") is True if desk.uses_helper() else probe.get("overlay") is not None
                elif name == "keys" and desk.uses_helper():
                    permission = desk.IS_WINDOWS or probe.get("access") is not None
                    ready = probe.get("access") is False or (permission and probe.get("ready") is not None)
                else:
                    ready = probe.get("access") is not None or (desk.IS_WINDOWS and probe.get("ok"))
                if ready:
                    pending.remove(name)
            if not pending:
                break
        left = deadline - time.monotonic()
        if left <= 0 or not (desk.PLATFORM.service_health(timeout=min(5, left)) or {}).get("active"):
            break
        if not waiting:
            say("Waiting for Rook to start...")
            waiting = True
        time.sleep(max(0, min(0.5, deadline - time.monotonic())))
    return probes


def verify(rows, say=print, settle=VERIFY_SETTLE, talk_seconds=TALK_SECONDS):
    """Run the named rows in order: [{"id", "ok": True | False | None, "seconds", "detail", "fix"}]. ok None means
    not checked or cannot tell, which never fails the run."""
    from datetime import timedelta, timezone
    now = datetime.now(timezone.utc)
    since = turns_rows()[1]  # First of all: a hello said as the command starts is never missed.
    # The talk window opens TALK_EARLY seconds before the command. A trimmed log is reread from the command on, since
    # the early rows were read here already.
    early = rows_before(since, (now - timedelta(seconds=TALK_EARLY)).isoformat())
    started_at = now.isoformat()
    ctx = {"saved": read_settings()[0], **startup_probes(rows, say), "settle": settle, "say": say,
           "talk_seconds": talk_seconds, "since": since, "started_at": started_at, "early": early}
    if ctx["running"] and set(rows).intersection(("python", "models", "speech", "voice")):
        found = ask_rook("probe python", wait=5) or {}
        ctx.update(python=found.get("python"), voice=found.get("voice"), hf_home=found.get("hf_home"),
                   cache=found.get("cache"))
    # Nothing in verify downloads: the speech row runs only after the models row found every model on disk.
    needs = {"models": ("python",), "speech": ("python", "models"), "desktop": ("service",), "mic": ("service",),
             "keys": ("service",), "talk": ("service",)}
    results, failed = [], set()
    for name in rows:
        blocked = next((need for need in needs.get(name, ()) if need in failed), None)
        if blocked:
            results.append({"id": name, "ok": None, "seconds": 0.0, "fix": None,
                            "detail": f"Skipped: the {blocked} row must pass first."})
            failed.add(name)
            continue
        started = time.monotonic()
        try:
            if not ctx["running"] and name in ("desktop", "mic", "keys", "talk"):
                ok, detail, fix = runtime_failure("Rook is not running or did not answer.")
            else:
                ok, detail, fix = ROW_CHECKS[name](ctx)
        except Exception as error:  # noqa: BLE001 - a broken check is one failed row, never a traceback.
            ok, detail, fix = False, f"The check itself failed ({type(error).__name__}: {error}).", None
        if ok is False:
            failed.add(name)
        results.append({"id": name, "ok": ok, "seconds": round(time.monotonic() - started, 1), "detail": detail,
                        "fix": fix})
    return results


def verify_command(argv):
    """relay.py verify [--json] [--only ROW[,ROW]] [--talk]"""
    usage = f"Usage: relay.py verify [--json] [--only ROW[,ROW]] [--talk]. Rows: {', '.join(VERIFY_ROWS)}, talk."
    args, as_json, only, talk = list(argv), False, None, False
    while args:
        arg = args.pop(0)
        if arg == "--json":
            as_json = True
        elif arg == "--talk":
            talk = True
        elif arg == "--only" and args:
            only = [name.strip() for name in args.pop(0).split(",") if name.strip()]
            if any(name not in ROW_CHECKS for name in only):
                sys.exit(usage)
        else:
            sys.exit(usage)
    rows = (only or list(VERIFY_ROWS)) + (["talk"] if talk and "talk" not in (only or ()) else [])
    results = verify(rows, say=(lambda text: print(text, file=sys.stderr, flush=True)) if as_json else print)
    failed = any(row["ok"] is False for row in results)
    unchecked = [row["id"] for row in results if row["ok"] is None]
    if as_json:
        print(json.dumps({"ok": not failed, "rows": results, "unchecked": unchecked}))
    else:
        for row in results:
            mark = {True: "ok   ", False: "FIX  ", None: "--   "}[row["ok"]]
            print(f"{mark} {row['id']}: {row['detail']} ({row['seconds']} s)")
            if row["ok"] is False and row["fix"]:
                print(f"      Fix: {row['fix']}")
            elif row["ok"] is None and row["fix"]:
                print(f"      By hand: {row['fix']}")
        if failed:
            print("Fix the rows marked FIX, then run relay.py verify again.")
        elif unchecked:
            print(f"No row needs a fix. Not checked: {', '.join(unchecked)}. Do what each row says by hand.")
        else:
            print("Every checked piece works.")
    sys.exit(1 if failed else 0)


def check_verify():
    """relay.py verify, first through the real small voice and recogniser, read-only and offline, when
    ROOK_CHECK_REAL_SPEECH=1 is set and the release runner linked their models into this check's scratch folders as it
    does for rook-speech (else it says it skipped); then against stand-ins: Rook's environments, systemctl, pactl and Claude Code are scripts in a scratch
    folder, Rook's socket is a stand-in server, and its log a scratch file. It runs no service, agent or sound, and
    writes no real state."""
    import io
    import socket
    import tempfile
    import threading
    from unittest.mock import patch
    with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, HOME=home, XDG_CONFIG_HOME=home), \
            patch.object(models, "available", return_value={"claudeAgent"}), patch.object(relay, "guide"), \
            patch.dict(globals(), ask_rook=lambda *a: None), \
            patch.object(sys.modules[__name__], "herdr_starters", return_value=([], [])) as start, \
            contextlib.redirect_stdout(io.StringIO()) as output:
        first = Path(home) / "Code/first"
        config = Path(home) / ".claude.json"
        config.write_text(json.dumps({"other": 1, "projects": {str(first.resolve()): {"keep": True}}}))
        original = config.stat().st_ino
        args = ["--orchestrator", "herdr", "--first-project", str(first), "--starters", "lead",
                "--key", "RightCmd,RightOption", "--voice", "none", "--permissions", "full"]
        onboard_command([*args, "--dry-run"])
        assert not first.exists() and config.stat().st_ino == original
        onboard_command(args)
        assert (first / ".git").is_dir() and config.stat().st_ino != original
        assert json.loads(config.read_text()) == {"other": 1, "projects": {
            str(first.resolve()): {"keep": True, "hasTrustDialogAccepted": True}}}
        assert start.call_args.args[:2] == (["lead"], str(first))
        assert read_settings()[0]["talk_keys"] == ["RightMeta", "RightAlt"]
        assert "bypassPermissions" in output.getvalue() and not (Path(home) / ".claude/settings.json").exists()
    real = {"saved": {"voice": "Miles", "recogniser_model": "en"}, "python": sys.executable,
            "voice": settings.voice_python()}
    try:
        import airtype  # noqa: F401 - only Rook's own Python has it.
        has_models = row_models(real)[0]
    except ImportError:
        has_models = False
    if os.environ.get("ROOK_CHECK_REAL_SPEECH") != "1":  # Loading both real models takes most of this check's time.
        print("relay.py verify: the real round trip was skipped. Set ROOK_CHECK_REAL_SPEECH=1 to run it.")
    elif real["voice"] and has_models:
        ok, detail, _ = row_speech(real)
        assert ok, detail
        print("relay.py verify: the real small voice and recogniser passed the round trip.")
    else:
        print("relay.py verify: the real round trip was skipped: this machine lacks Rook's Python, the small voice or "
              "the recogniser model.")
    saved_env = dict(os.environ)
    saved_paths = (relay.INBOX, settings.DATA, settings.CONFIG)
    # These rows exercise systemd, PipeWire and Hyprland. Keep them on the Linux stand-ins even on a Mac.
    with tempfile.TemporaryDirectory(prefix="rv-", dir="/tmp") as scratch, \
            patch.multiple(desk, IS_MAC=False, IS_LINUX=True, PLATFORM=desk._Linux()):
        base = Path(scratch)
        bin_dir, data, run_dir = base / "bin", base / "data/rook", base / "run"  # data: Rook's own folder.
        for folder in (bin_dir, data / "venv/bin", data / "voice-phonon/bin", data / "native", run_dir,
                       base / "state/rook", base / "config/rook", base / "cache/huggingface/hub"):
            folder.mkdir(parents=True, exist_ok=True)
        (data / "native/librook_particles_v2.so").write_bytes(b"elf")
        run_dir.chmod(0o700)

        def script(path, body):
            path.write_text("#!/bin/sh\n" + body + "\n")
            path.chmod(0o755)
        script(desk.venv_python(data / "venv"), 'case "$2" in *model_exists*) echo yes ;; '
               '*transcribe_file*) echo "Rook is ready to talk." ;; esac')
        script(desk.venv_python(data / "voice-phonon"), ': > "$3"')
        for repo in ("models--gradium--phonon-31m-en", "models--gradium--phonon-voices"):
            (base / "cache/huggingface/hub" / repo / "snapshots/abc").mkdir(parents=True)
            (base / "cache/huggingface/hub" / repo / "snapshots/abc/model.bin").write_text("x")
        service = base / "service.txt"
        script(bin_dir / "systemctl", f'cat "{service}"')
        script(bin_dir / "uv", "echo uv 0.13.10")
        script(bin_dir / "ffmpeg", "exit 0")
        script(bin_dir / "claude", 'echo \'{"loggedIn": false}\'; exit 1')
        rows = json.dumps([{"name": "mic", "description": "USB Mic", "properties": {"device.api": "alsa"}},
                           {"name": "spk", "description": "Speakers", "properties": {"device.api": "alsa"}}])
        script(bin_dir / "pactl", f'case "$1" in get-default-source) echo mic ;; get-default-sink) echo spk ;; '
               f"*) echo '{rows}' ;; esac")
        (base / "config/rook/settings.json").write_text('{"agent": "claude", "talk_keys": ["RightAlt"]}\n')
        os.environ.update(PATH=f"{bin_dir}:/usr/bin:/bin", XDG_STATE_HOME=str(base / "state"),
                          XDG_CONFIG_HOME=str(base / "config"), XDG_CACHE_HOME=str(base / "cache"),
                          XDG_DATA_HOME=str(base / "data"), XDG_RUNTIME_DIR=str(run_dir))
        os.environ.pop("HF_HOME", None)
        relay.INBOX, settings.DATA, settings.CONFIG = run_dir / "rook.sock", data.parent, base / "config/rook/settings.json"
        log = base / "state/rook/turns.jsonl"
        log.write_text(json.dumps({"session": "s1", "event": "no_keyboard"}) + "\n"
                       + json.dumps({"session": "s2", "event": "service_started"}) + "\n")  # An earlier start's row.
        said = []
        try:
            def by_id(results):
                return {row["id"]: row for row in results}

            # 1. Rook is not running: the service row says so, and the agent is checked in this shell.
            service.write_text("LoadState=loaded\nActiveState=inactive\nNRestarts=0\n")
            got = by_id(verify(list(VERIFY_ROWS), say=said.append, settle=0))
            assert [got[name]["ok"] for name in ("python", "models", "speech", "input", "output")] == [True] * 5, got
            assert got["service"]["ok"] is False and "systemctl --user start rook.service" in (got["service"]["fix"] or ""), got
            assert got["desktop"]["ok"] is None and got["mic"]["ok"] is None and got["keys"]["ok"] is None, got  # Skipped: no service.
            assert got["agent"]["ok"] is False and f"{bin_dir}/claude auth login" in got["agent"]["detail"], got
            assert "in a terminal on this computer" in got["agent"]["detail"], got
            assert got["agent"]["fix"] == "When that is done, run relay.py verify --only agent again.", got
            for version, ok in (("2.1.116", False), ("2.1.280", True), ("2.1.332", True)):
                script(bin_dir / "claude", f'if [ "$1" = --version ]; then echo "{version} (Claude Code)"; '
                       'else echo \'{"loggedIn": true}\'; fi')
                row = row_agent({"running": False, "saved": {"agent": "claude"}})
                assert row[0] is ok and (ok or "older than 2.1.280" in row[1]), row

            for is_mac, command in ((False, "sudo pacman -S --needed ffmpeg"), (True, "brew install ffmpeg")):
                with patch.object(desk, "IS_MAC", is_mac), patch.object(desk, "find_tool", return_value=None):
                    got = by_id(verify(["speech"], say=said.append, settle=0))
                assert got["speech"]["ok"] is False and got["speech"]["fix"] == f"Install ffmpeg: {command}", got

            for name in ("desktop", "mic", "keys", "talk"):
                row = verify([name], say=said.append, settle=0)[0]
                assert row["ok"] is False and "systemctl --user restart" in row["fix"], row

            # The inbox starts first. The panel and key listener answer on different polls of the same clock.
            clock = [0.0]
            replies = {"get": [None, {"ok": True}], "probe desktop": [{}, {"panel": False}, {"panel": True}],
                       "probe keys": [{"access": True, "ready": None}, {"access": True, "ready": True}]}

            def startup(command, wait):
                assert 0 < wait <= min(5, VERIFY_START_WAIT - clock[0])
                return replies[command].pop(0) if replies[command] else {}

            with patch.object(desk, "IS_MAC", True), patch.object(desk, "uses_helper", return_value=True), \
                    patch.object(desk.PLATFORM, "service_health", return_value={"active": True}), \
                    patch.object(time, "monotonic", side_effect=lambda: clock[0]), \
                    patch.object(time, "sleep", side_effect=lambda delay: clock.__setitem__(0, clock[0] + delay)), \
                    patch.dict(globals(), ask_rook=startup):
                got = verify(["desktop", "keys"], say=said.append)
                assert all(row["ok"] for row in got) and said.count("Waiting for Rook to start...") == 1, got
                clock[0] = 0
                replies["get"] = [{"ok": True}]
                got = verify(["keys", "desktop"], say=said.append)
                assert clock[0] == VERIFY_START_WAIT and all(row["ok"] is False and MAC_KICK in row["fix"] for row in got)

            # 2. Rook runs: its own process answers the probes, and the service stays up.
            answers = {"get": {"ok": True, "settings": {}},
                       "probe agent": {"ok": True, "agent": "Claude Code", "state": "in", "sentence": None,
                                       "fallback": None},
                       "probe keys": {"ok": True, "access": True}, "probe mic": {"ok": True, "access": True},
                       "probe desktop": {"ok": True, "overlay": True, "hyprland": True},
                       "probe python": {"ok": True, "python": str(base / "alt/python"), "voice": str(base / "alt/voice")}}
            (base / "alt").mkdir()
            script(base / "alt/ffmpeg", "exit 0")
            script(base / "alt/python", f': > "{base}/alt/used-python"; case "$2" in *model_exists*) echo yes ;; '
                   f'*transcribe_file*) command -v ffmpeg > "{base}/alt/used-ffmpeg"; '
                   'echo "Rook is ready to talk." ;; esac')
            script(base / "alt/voice", f': > "{base}/alt/used-voice"; : > "$3"')
            asked = []
            server = socket.socket(socket.AF_UNIX)
            server.bind(str(relay.INBOX))
            server.listen()

            def serve():
                while True:
                    try:
                        conn, _ = server.accept()
                    except OSError:
                        return
                    with conn:
                        data_in = b""
                        while chunk := conn.recv(65536):
                            data_in += chunk
                        command = data_in.decode()[len(relay.REQUEST):].partition("\n")[0].strip()
                        asked.append(command)
                        conn.sendall(json.dumps(answers.get(command, {"ok": False, "error": "no"})).encode())
            threading.Thread(target=serve, daemon=True).start()
            service.write_text("LoadState=loaded\nActiveState=active\nNRestarts=0\n")
            with patch.object(desk, "find_tool", return_value=str(base / "alt/ffmpeg")):
                got = by_id(verify(list(VERIFY_ROWS), say=said.append, settle=0))
            assert all(row["ok"] is True for row in got.values()), got
            # Particles row: flags missing library and use-gl fallback clearly on Linux and macOS.
            so_path = data / "native/librook_particles_v2.so"
            marker_path = data / "native/use-gl"
            marker_path.write_text("")
            got_p = by_id(verify(["particles"], say=said.append, settle=0))
            assert got_p["particles"]["ok"] is False and "disabled" in got_p["particles"]["detail"], got_p
            marker_path.unlink()
            so_path.unlink()
            got_p = by_id(verify(["particles"], say=said.append, settle=0))
            assert got_p["particles"]["ok"] is False and "missing" in got_p["particles"]["detail"], got_p
            so_path.write_bytes(b"elf")
            # Relative ROOK_PARTICLES_LIB is ignored (matching overlay.py), and override's sibling use-gl disables it.
            alt_native = base / "alt-native"
            alt_native.mkdir()
            alt_so = alt_native / "librook_particles_v2.so"
            alt_so.write_bytes(b"elf")
            with patch.dict(os.environ, {"ROOK_PARTICLES_LIB": "relative/lib.so"}):
                got_p = by_id(verify(["particles"], say=said.append, settle=0))
                assert got_p["particles"]["ok"] is True and str(so_path) in got_p["particles"]["detail"], got_p
            (alt_native / "use-gl").write_text("")
            with patch.dict(os.environ, {"ROOK_PARTICLES_LIB": str(alt_so)}):
                got_p = by_id(verify(["particles"], say=said.append, settle=0))
                assert got_p["particles"]["ok"] is False and "disabled" in got_p["particles"]["detail"], got_p
            (alt_native / "use-gl").unlink()
            # macOS uses mac_app() (e.g. /Applications/Rook.app) and inspects otool -L when RookHelper exists.
            custom_app = base / "Applications/Rook.app"
            with patch.object(desk, "IS_MAC", True), patch.object(desk, "mac_app", return_value=custom_app), \
                    patch.dict(os.environ, ROOK_MAC_HOST="helper"):
                got_p = by_id(verify(["particles"], say=said.append, settle=0))
                assert got_p["particles"]["ok"] is False and "WebKit fallback" in got_p["particles"]["detail"], got_p
                (data / "native/librook_particles.a").write_bytes(b"ar")
                got_p = by_id(verify(["particles"], say=said.append, settle=0))
                assert got_p["particles"]["ok"] is True and "Metal" in got_p["particles"]["detail"], got_p
                helper_bin = custom_app / "Contents/MacOS/RookHelper"
                helper_bin.parent.mkdir(parents=True)
                helper_bin.write_bytes(b"macho")
                otool_out = base / "otool.txt"
                script(bin_dir / "otool", f'cat "{otool_out}"')
                otool_out.write_text("\t/System/Library/Frameworks/WebKit.framework/WebKit\n")
                got_p = by_id(verify(["particles"], say=said.append, settle=0))
                assert got_p["particles"]["ok"] is False and "without Metal" in got_p["particles"]["detail"], got_p
                otool_out.write_text("\t/System/Library/Frameworks/Metal.framework/Versions/A/Metal\n")
                got_p = by_id(verify(["particles"], say=said.append, settle=0))
                assert got_p["particles"]["ok"] is True and str(helper_bin) in got_p["particles"]["detail"], got_p
                with patch.dict(os.environ, ROOK_MAC_HOST="python"):
                    assert not row_particles({})[0]
                    dylib = data / "native/librook_particles_v2.dylib"
                    dylib.write_bytes(b"metal")
                    assert row_particles({})[0] and str(dylib) in row_particles({})[1]
                    dylib.unlink()
                (data / "native/librook_particles.a").unlink()
                (bin_dir / "otool").unlink()
            assert {"probe agent", "probe keys", "probe mic", "probe desktop", "probe python"} <= set(asked), asked
            assert (base / "alt/used-python").exists() and (base / "alt/used-voice").exists(), "verify did not use Rook's own"
            assert (base / "alt/used-ffmpeg").read_text().strip() == str(base / "alt/ffmpeg")
            # On a Mac, the keys row names the keys RookHelper armed, by their Mac names.
            answers["probe keys"] = {"ok": True, "access": True, "ready": True, "keys": ["RightAlt", "RightMeta"]}
            was_mac, desk.IS_MAC = desk.IS_MAC, True
            try:
                ok, detail, _ = row_keys_mac({"running": True, "keys": answers["probe keys"]})
            finally:
                desk.IS_MAC = was_mac
            assert ok is True and detail.endswith("listens for Right Option and Right Command."), detail
            answers["probe agent"] = {**answers["probe agent"], "state": "out",
                                      "sentence": "Claude Code's sign-in has ended. Run /x/claude auth login in a "
                                                  "terminal on this computer, then ask again."}
            answers["probe keys"] = {"ok": True, "access": False}
            answers["probe desktop"] = {"ok": True, "overlay": False, "hyprland": False}
            got = by_id(verify(["agent", "keys", "desktop"], say=said.append, settle=0))
            assert got["agent"]["ok"] is False and "sign-in has ended" in got["agent"]["detail"], got
            assert got["keys"]["ok"] is False and "usermod -aG input" in got["keys"]["fix"], got
            assert got["desktop"]["ok"] is False and "no Hyprland desktop session" in got["desktop"]["detail"], got
            answers["probe keys"] = {"ok": True, "access": True}
            with open(log, "a") as out:  # This start's own no_keyboard row, before its service_started row.
                out.write(json.dumps({"session": "s3", "event": "no_keyboard"}) + "\n"
                          + json.dumps({"session": "s3", "event": "service_started"}) + "\n")
            with patch.dict(globals(), INPUT_DIR=base / "input"):
                INPUT_DIR.mkdir()
                event = INPUT_DIR / "event0"
                event.touch()
                got = by_id(verify(["keys"], say=said.append, settle=0))
                assert got["keys"]["ok"] is False and "opened no keyboard" in got["keys"]["detail"], got
                event.unlink()  # A machine with no input devices at all.
                got = by_id(verify(["keys"], say=said.append, settle=0))
            assert got["keys"]["ok"] is False and "no device under /dev/input" in got["keys"]["detail"] \
                and "go on with the other steps" in got["keys"]["fix"], got

            # A missing model: nothing downloads, the speech row never runs the loader.
            model_file = base / "cache/huggingface/hub/models--gradium--phonon-31m-en/snapshots/abc/model.bin"
            model_file.unlink()
            got = by_id(verify(["python", "models", "speech"], say=said.append, settle=0))
            assert got["models"]["ok"] is False and got["speech"]["ok"] is None, got
            got = by_id(verify(["speech"], say=said.append, settle=0))
            assert got["speech"]["ok"] is False and "needs every model on disk" in got["speech"]["detail"], got
            model_file.write_text("x")
            # The medium voice on a server elsewhere: no local model is asked for. On loopback it is this computer's.
            os.environ.pop("ROOK_MEDIUM_VOICE_URL", None)
            settings_file, real_url = base / "config/rook/settings.json", settings.MEDIUM_VOICE_URL
            settings.MEDIUM_VOICE_URL = ""
            for url in ("https://voice.example:8090", "http://127.0.0.1:8090"):
                settings_file.write_text(json.dumps({"agent": "claude", "talk_keys": ["RightAlt"], "voice_engine": "medium",
                                                     "medium_voice_url": url}) + "\n")
                got = by_id(verify(["models", "speech"], say=said.append, settle=0))
                if url.startswith("https"):
                    assert got["models"]["ok"] is True and "another computer (voice.example)" in got["models"]["detail"] \
                        and got["speech"]["ok"] is True, got
                else:
                    assert got["models"]["ok"] is False and "the medium voice" in got["models"]["detail"], got
            settings.MEDIUM_VOICE_URL = real_url
            settings_file.write_text('{"agent": "claude", "talk_keys": ["RightAlt"]}\n')
            muted = json.dumps([{"name": "mic", "description": "USB Mic", "mute": True, "properties": {"device.api": "alsa"}},
                                {"name": "spk", "description": "Speakers", "mute": True, "properties": {"device.api": "alsa"}}])
            script(bin_dir / "pactl", f'case "$1" in get-default-source) echo mic ;; get-default-sink) echo spk ;; '
                   f"*) echo '{muted}' ;; esac")
            got = by_id(verify(["input", "output"], say=said.append, settle=0))
            assert got["input"]["ok"] is False and got["input"]["detail"] == "USB Mic is muted." \
                and got["output"]["ok"] is False and got["output"]["detail"] == "Speakers is muted.", got
            script(bin_dir / "pactl", f'case "$1" in get-default-source) echo mic ;; get-default-sink) echo spk ;; '
                   f"*) echo '{rows}' ;; esac")

            # 3. --talk reads Rook's own log: each link, or the first that broke.
            def speak_later(new_rows, delay=0.4):
                def write():
                    time.sleep(delay)
                    with open(log, "a") as out:
                        out.write("".join(json.dumps(row) + "\n" for row in new_rows))
                threading.Thread(target=write, daemon=True).start()
            speak_later([{"event": "request", "turn": "t1", "source": "spoken", "text": "testing one two three"},
                         {"event": "response", "turns": ["t1"], "status": "completed"},
                         {"event": "speech", "turn": "t1", "error": None}])
            got = by_id(verify(["talk"], say=said.append, settle=0, talk_seconds=5))
            assert got["talk"]["ok"] is True, got
            assert said[-1].startswith("Waiting for one spoken turn: hold Right Alt, say hello"), said
            speak_later([{"event": "empty_transcript"}])
            got = by_id(verify(["talk"], say=said.append, settle=0, talk_seconds=1.5))
            assert got["talk"]["ok"] is False and got["talk"]["detail"].startswith("Rook got the key press but heard no"), got
            speak_later([{"event": "empty_transcript"}, {"event": "mic_silent", "peak": 0.0}])
            got = by_id(verify(["talk"], say=said.append, settle=0, talk_seconds=5))
            assert got["talk"]["ok"] is False and got["talk"]["detail"].startswith("I heard only silence from USB Mic"), got
            # The turn path's own decision counts, not the status: a failed turn whose tool still said "success".
            speak_later([{"event": "request", "turn": "t2", "source": "spoken", "text": "hi"},
                         {"event": "response", "turns": ["t2"], "status": "success",
                          "failure": "I couldn't reach Claude Code: its sign-in expired."}])
            got = by_id(verify(["talk"], say=said.append, settle=0, talk_seconds=5))
            assert got["talk"]["ok"] is False and "its sign-in expired" in got["talk"]["detail"], got
            speak_later([{"event": "request", "turn": "t4", "source": "spoken", "text": "hi"},
                         {"event": "response", "turns": ["t4"], "status": "api_error", "failure": None},
                         {"event": "speech", "turn": "t4", "error": None}])
            got = by_id(verify(["talk"], say=said.append, settle=0, talk_seconds=5))
            assert got["talk"]["ok"] is True, got  # An answer was spoken: the status alone never fails it.
            # A second press before the answer: one answer, spoken for the second turn, covers both.
            speak_later([{"event": "request", "turn": "t7", "source": "spoken", "text": "hi"},
                         {"event": "request", "turn": "t8", "source": "spoken", "text": "are you there"},
                         {"event": "response", "turns": ["t8"], "status": "completed"},
                         {"event": "speech", "turn": "t8", "error": None}])
            got = by_id(verify(["talk"], say=said.append, settle=0, talk_seconds=5))
            assert got["talk"]["ok"] is True, got
            # A hello said as the command starts, while an earlier row still runs, is still caught.
            def hello_at_once():
                time.sleep(0.2)
                with open(log, "a") as out:
                    out.write("".join(json.dumps(row) + "\n" for row in (
                        {"event": "request", "turn": "t5", "source": "spoken", "text": "hello"},
                        {"event": "response", "turns": ["t5"], "status": "completed"},
                        {"event": "speech", "turn": "t5", "error": None})))
            threading.Thread(target=hello_at_once, daemon=True).start()
            got = by_id(verify(["service", "talk"], say=said.append, settle=1, talk_seconds=3))
            assert got["talk"]["ok"] is True, got
            got = by_id(verify(["talk"], say=said.append, settle=0, talk_seconds=0.5))
            assert got["talk"]["ok"] is False and got["talk"]["detail"] == "Nothing reached Rook from the talk key.", got
            # Rook trims its log during the wait: the rows after the trim, newer than the command, still count.
            def trim_then_hello():
                from datetime import timezone
                time.sleep(0.5)
                now = datetime.now(timezone.utc).isoformat()
                log.write_text("".join(json.dumps({"at": now, **row}) + "\n" for row in (
                    {"event": "request", "turn": "t6", "source": "spoken", "text": "hello"},
                    {"event": "response", "turns": ["t6"], "status": "completed"},
                    {"event": "speech", "turn": "t6", "error": None})))
            with open(log, "a") as out:  # Make the log long, so the trim leaves it shorter than the saved offset.
                out.write(json.dumps({"event": "padding", "text": "x" * 4000}) + "\n")
            threading.Thread(target=trim_then_hello, daemon=True).start()
            got = by_id(verify(["talk"], say=said.append, settle=0, talk_seconds=5))
            assert got["talk"]["ok"] is True, got
            from datetime import timedelta, timezone

            def said_at(seconds_ago, turn):  # Each case alone: the log holds only its own turn.
                at = (datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)).isoformat()
                with open(log, "w") as out:
                    out.write("".join(json.dumps({"at": at, **row}) + "\n" for row in (
                        {"event": "request", "turn": turn, "source": "spoken", "text": "hello"},
                        {"event": "response", "turns": [turn], "status": "completed"},
                        {"event": "speech", "turn": turn, "error": None})))
            said_at(60, "early")  # A hello a minute before the command: it counts.
            got = by_id(verify(["talk"], say=said.append, settle=0, talk_seconds=2))
            assert got["talk"]["ok"] is True, got
            at = (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat()
            with open(log, "w") as out:  # An early turn that failed, and an early silent press: neither counts.
                out.write("".join(json.dumps({"at": at, **row}) + "\n" for row in (
                    {"event": "mic_silent", "peak": 0.0},
                    {"event": "request", "turn": "bad", "source": "spoken", "text": "hello"},
                    {"event": "response", "turns": ["bad"], "status": "error", "failure": "Its sign-in expired."},
                    {"event": "speech", "turn": "bad", "error": None})))
            got = by_id(verify(["talk"], say=said.append, settle=0, talk_seconds=0.5))
            assert got["talk"]["ok"] is False and got["talk"]["detail"].startswith("Rook heard your earlier try") \
                and "Its sign-in expired." in got["talk"]["detail"], got
            speak_later([{"event": "request", "turn": "good", "source": "spoken", "text": "hello again"},
                         {"event": "response", "turns": ["good"], "status": "completed"},
                         {"event": "speech", "turn": "good", "error": None}])
            got = by_id(verify(["talk"], say=said.append, settle=0, talk_seconds=5))
            assert got["talk"]["ok"] is True, got  # The person tried again after the fix.
            with open(log, "w") as out:  # A hello said before the command, whose answer lands after it starts.
                out.write(json.dumps({"at": at, "event": "request", "turn": "slow", "source": "spoken",
                                      "text": "hello"}) + "\n")
            speak_later([{"event": "response", "turns": ["slow"], "status": "completed"},
                         {"event": "speech", "turn": "slow", "error": None}])
            got = by_id(verify(["talk"], say=said.append, settle=0, talk_seconds=5))
            assert got["talk"]["ok"] is True, got

            def trim_later():  # Rook trims its log during the wait: the early failed turn must not come back.
                time.sleep(0.5)
                log.write_text("".join(json.dumps({"at": at, **row}) + "\n" for row in (
                    {"event": "request", "turn": "bad", "source": "spoken", "text": "hello"},
                    {"event": "response", "turns": ["bad"], "status": "error", "failure": "Its sign-in expired."})))
            with open(log, "w") as out:
                out.write("".join(json.dumps({"at": at, **row}) + "\n" for row in (
                    {"event": "request", "turn": "bad", "source": "spoken", "text": "hello"},
                    {"event": "response", "turns": ["bad"], "status": "error", "failure": "Its sign-in expired."},
                    {"event": "padding", "text": "x" * 4000})))
            threading.Thread(target=trim_later, daemon=True).start()
            later = (datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat()  # Written after the command starts.
            speak_later([{"at": later, **row} for row in (
                {"event": "request", "turn": "retry", "source": "spoken", "text": "hello"},
                {"event": "response", "turns": ["retry"], "status": "completed"},
                {"event": "speech", "turn": "retry", "error": None})], delay=0.8)  # After trim_later's trim.
            got = by_id(verify(["talk"], say=said.append, settle=0, talk_seconds=5))
            assert got["talk"]["ok"] is True, got
            said_at(200, "old")  # Older than the window: it never counts.
            got = by_id(verify(["talk"], say=said.append, settle=0, talk_seconds=0.5))
            assert got["talk"]["ok"] is False and got["talk"]["detail"] == "Nothing reached Rook from the talk key.", got
            at = (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat()
            with open(log, "w") as out:  # A typed turn a moment ago, answered aloud: never the spoken test.
                out.write("".join(json.dumps({"at": at, **row}) + "\n" for row in (
                    {"event": "request", "turn": "typed", "source": "typed", "text": "hello"},
                    {"event": "response", "turns": ["typed"], "status": "completed"},
                    {"event": "speech", "turn": "typed", "error": None})))
            got = by_id(verify(["talk"], say=said.append, settle=0, talk_seconds=0.5))
            assert got["talk"]["ok"] is False, got
            server.close()
            relay.INBOX.unlink()  # A thread blocked in accept keeps the socket open: remove its name too.
            # Without a running Rook, --only talk says so at once instead of waiting.
            service.write_text("LoadState=loaded\nActiveState=inactive\nNRestarts=0\n")
            got = by_id(verify(["talk"], say=said.append, settle=0, talk_seconds=30))
            assert got["talk"]["ok"] is False and "Rook is not running" in got["talk"]["detail"] \
                and got["talk"]["seconds"] < 5, got

            # 4. The command line: a manual check is neither a fix nor a clean pass.
            with patch.dict(ROW_CHECKS, agent=lambda ctx: (None, "No status.", "Speak to Rook.")):
                for flags in ([], ["--json"]):
                    with contextlib.redirect_stdout(io.StringIO()) as report:
                        try:
                            verify_command(["--only", "agent", *flags])
                        except SystemExit as exit_status:
                            assert exit_status.code == 0
                    if flags:
                        assert json.loads(report.getvalue())["unchecked"] == ["agent"]
                    else:
                        assert "No row needs a fix. Not checked: agent. Do what each row says by hand." in report.getvalue()
                        assert "Every checked piece works." not in report.getvalue()
            env = {**os.environ}
            done = subprocess.run([sys.executable, str(SCRIPT), "verify", "--json", "--only", "input,output"],
                                  capture_output=True, text=True, env=env, timeout=60)
            assert done.returncode == 0 and [row["id"] for row in json.loads(done.stdout)["rows"]] == ["input", "output"], \
                done.stdout + done.stderr
            done = subprocess.run([sys.executable, str(SCRIPT), "verify", "--only", "nonsense"], capture_output=True,
                                  text=True, env=env, timeout=60)
            assert done.returncode != 0 and "Usage: relay.py verify" in done.stderr, done.stderr
        finally:
            os.environ.clear()
            os.environ.update(saved_env)
            relay.INBOX, settings.DATA, settings.CONFIG = saved_paths
    # Voice benchmark formatting: first_speech is pure thinking time (no double-subtraction), active engine matched.
    bench_rep = {
        "voices": [
            {"label": "Fast local voice", "engine": "small", "voice": "Miles", "ttfa": 0.15, "total": 0.40},
            {"label": "Richer local voice", "engine": "medium", "voice": settings.MEDIUM_VOICES[0], "ttfa": 0.45, "total": 1.20},
        ],
        "timing": {"first_speech": 2.4, "total": 5.1},
        "effort": "medium",
        "active_engine": "medium",
        "local_slow": False,
    }
    bench_out = format_voice_bench(bench_rep)
    assert "about 2.4s thinking (effort: medium) plus 0.45s generating voice (about 2.9s to first audio)" in bench_out, bench_out
    bench_empty = format_voice_bench({"voices": [], "timing": {"first_speech": 1.8, "total": 3.0}, "effort": "high",
                                      "active_engine": "small", "local_slow": True})
    assert "about 1.8s thinking (effort: high)." in bench_empty and "OPENAI_API_KEY" in bench_empty, bench_empty
    with tempfile.TemporaryDirectory() as tmpdir:
        turns = Path(tmpdir) / "turns.jsonl"
        turns.write_text(json.dumps({"event": "response", "status": "completed", "first_speech": 1.74, "seconds": 4.26}) + "\n")
        assert _last_turn_timing(turns) == {"first_speech": 1.7, "total": 4.3}
    skill_text = (Path(__file__).resolve().parent.parent / "skills/onboarding/SKILL.md").read_text(encoding="utf-8")
    assert "relay.py voice *)" in skill_text.splitlines()[3], skill_text.splitlines()[:6]
    assert "Bundle related choices" in skill_text and "[--pronouns <he|she|they>]" in skill_text
    assert "should I say he, she or they" not in skill_text
    print("relay.py verify: all checks passed.")


VOICE_BENCH_SAMPLE = "Your build finished and all tests passed."
VOICE_BENCH_SLOW_SECONDS = 3.0


def _bench_small_voice(voice="Miles"):
    """Silently warm up the local small voice, then time a second conversational sentence."""
    vpy = relay.voice_python(settings.DATA)
    if vpy is None:
        return None
    code = (
        "import json, sys, time, ptts\n"
        "voice, sample = sys.argv[1], sys.argv[2]\n"
        "ptts.set_num_threads(2)\n"
        "m = ptts.TTS(None, quant='q8', lang='en')\n"
        "with m.stream('Ready.', voice=voice) as a:\n"
        "    for _ in a: pass\n"
        "t0 = time.monotonic()\n"
        "ttfa = None\n"
        "with m.stream(sample, voice=voice) as a:\n"
        "    for _ in a:\n"
        "        if ttfa is None: ttfa = time.monotonic() - t0\n"
        "tot = time.monotonic() - t0\n"
        "print(json.dumps({'ttfa': round(ttfa if ttfa is not None else tot, 2), 'total': round(tot, 2)}))\n"
    )
    try:
        done = subprocess.run([str(vpy), "-c", code, voice, VOICE_BENCH_SAMPLE],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=45,
                              **desk.subprocess_kwargs())
        if done.returncode != 0 or not done.stdout.strip():
            return None
        row = json.loads(done.stdout.strip().splitlines()[-1])
        return {"label": "Fast local voice", "engine": "small", "voice": voice,
                "ttfa": row["ttfa"], "total": row["total"]}
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError):
        return None


def _bench_medium_voice(url, voice=settings.MEDIUM_VOICES[0]):
    """Silently warm up a configured medium voice server, then time a second conversational sentence."""
    import urllib.request
    base = settings.valid_medium_voice_url(url) if url else ""
    if not base:
        return None
    try:
        with urllib.request.urlopen(f"{base}/health", timeout=3.0) as r:
            health = json.loads(r.read().decode("utf-8", "replace") or "{}")
            if not health.get("loaded"):
                return None
    except Exception:
        return None

    def _call(text):
        req = urllib.request.Request(
            f"{base}/tts",
            data=json.dumps({"text": text, "voice": voice}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        t0 = time.monotonic()
        with urllib.request.urlopen(req, timeout=15.0) as r:
            r.read(4096)
            ttfa = time.monotonic() - t0
            r.read()
            tot = time.monotonic() - t0
        return round(ttfa, 2), round(tot, 2)

    try:
        _call("Ready.")  # Silent warm-up.
        ttfa, tot = _call(VOICE_BENCH_SAMPLE)
        return {"label": "Richer local voice", "engine": "medium", "voice": voice, "ttfa": ttfa, "total": tot}
    except Exception:
        return None


def _last_turn_timing(turns_path=None):
    """Return the latest completed response's thinking and total timing from turns.jsonl, or None."""
    path = Path(turns_path) if turns_path else (desk.state_dir() / "rook/turns.jsonl")
    if not path.is_file():
        return None
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-80:]
    except OSError:
        return None
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("event") == "response" and row.get("status") == "completed":
            first_speech = row.get("first_speech")
            total = row.get("seconds")
            if isinstance(first_speech, (int, float)) or isinstance(total, (int, float)):
                return {
                    "first_speech": round(float(first_speech), 1) if isinstance(first_speech, (int, float)) else None,
                    "total": round(float(total), 1) if isinstance(total, (int, float)) else None,
                }
    return None


def voice_bench(small_fn=None, medium_fn=None, timing_fn=None):
    """Benchmark available local voices (after silent warm-up) and summarize thinking vs voice time."""
    saved = relay.read_settings()[0]
    voice = saved.get("voice") or "Miles"
    med_url = settings.MEDIUM_VOICE_URL or saved.get("medium_voice_url") or settings.medium_voice_url()
    med_voice = saved.get("voice_medium") or settings.MEDIUM_VOICES[0]
    effort = saved.get("agent_effort") or "default"
    active_engine = saved.get("voice_engine") or "small"
    results = []
    small = (small_fn or _bench_small_voice)(voice)
    if small:
        results.append(small)
    medium = (medium_fn or _bench_medium_voice)(med_url, med_voice)
    if medium:
        results.append(medium)
    timing = (timing_fn or _last_turn_timing)()
    slow = all(r["total"] > VOICE_BENCH_SLOW_SECONDS for r in results) if results else True
    return {"voices": results, "timing": timing, "effort": effort, "active_engine": active_engine, "local_slow": slow}


def format_voice_bench(report):
    """Render a plain-English voice & response-time summary suitable for speaking or showing during onboarding."""
    voices = report.get("voices") or []
    lines = []
    if voices:
        parts = [f"{v['label']} ({v['voice']}): {v['total']:.2f}s (first audio {v['ttfa']:.2f}s)" for v in voices]
        lines.append("Local voice speed test: " + "; ".join(parts) + ".")
    else:
        lines.append("No local voice model could be tested on this computer.")
    timing = report.get("timing")
    effort = report.get("effort") or "default"
    if timing and timing.get("first_speech") is not None:
        # turns.jsonl records first_speech right before self.say(...), so it is pure thinking time.
        think_s = max(0.0, round(float(timing["first_speech"]), 1))
        active_engine = report.get("active_engine")
        matched = next((v for v in voices if v.get("engine") == active_engine), voices[0] if voices else None)
        if matched is not None:
            voice_s = float(matched["ttfa"])
            lines.append(
                f"Recent reply breakdown: about {think_s:.1f}s thinking (effort: {effort}) "
                f"plus {voice_s:.2f}s generating voice (about {think_s + voice_s:.1f}s to first audio). "
                "Lowering agent_effort speeds up thinking."
            )
        else:
            lines.append(
                f"Recent reply breakdown: about {think_s:.1f}s thinking (effort: {effort}). "
                "Lowering agent_effort speeds up thinking."
            )
    else:
        lines.append(
            f"Current thinking level: {effort}. Lowering agent_effort makes replies start faster."
        )
    if report.get("local_slow"):
        lines.append("Local voice was slow on this computer; a cloud voice is available with OPENAI_API_KEY if you want faster replies.")
    else:
        lines.append("Ask if that feels fast enough, or if they want to switch between the fast local voice, richer local voice, or a cloud voice.")
    return "\n".join(lines)


def voice_bench_command(argv):
    args = list(argv)
    as_json = False
    if "--json" in args:
        args.remove("--json")
        as_json = True
    if args != ["bench"]:
        relay.leave("Usage: relay.py voice bench [--json]")
    report = voice_bench()
    if as_json:
        print(json.dumps(report, indent=2))
    else:
        print(format_voice_bench(report))
