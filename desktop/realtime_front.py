"""Optional voice front end for conversation, quick reads and sends to idle T3 threads."""

from array import array
import asyncio
import base64
from contextlib import asynccontextmanager
from dataclasses import dataclass
import http.client
import inspect
import io
from itertools import chain
import json
import math
import os
from pathlib import Path
import re
import socket
import sys
import time
from urllib.parse import urlsplit
from uuid import uuid4
import wave

import desk
import jobs
import launch_resolver
import mailbox
import models
import settings
import speech
import work

ROOT = Path(__file__).resolve().parent.parent
PERSONALITY = desk.LazyPath(lambda: desk.config_dir() / "rook/personality.md")
OWNER_SKILLS = desk.LazyPath(lambda: desk.config_dir() / "rook/skills")
REALTIME_TURNS = desk.LazyPath(lambda: desk.state_dir() / "rook/realtime-turns.jsonl")
PERSONALITY_LIMIT = 12000
SEED_TURNS_LIMIT = 25
DEFAULT_URL = "http://127.0.0.1:8089/v1"
DEFAULT_MODEL = "realtime1-mini-thinker"
DEFAULT_REASONING_BUDGET = 512
DEFAULT_COMPACT_TOKENS = 150000
BUDGET_DONE_MARKER = "Enough thinking."
MAX_TOOL_ROUNDS = 10
FRONT_PROMPT_FILE = "prompts/realtime-front.md"
HANDOFF_SECTION_MARKER = "## Silent Handoff Prefix"
BACKEND_SILENT_PREFIX = (
    "Silent action-only handoff from Rook's live voice front end. Execute the requested actions, tool calls, "
    "planning, or agent delegations silently. Do not address the owner directly or add conversational filler. "
    "Return only a brief plain-English summary of what you did and the exact current state.\n\n"
)


def _split_front_prompt(root=ROOT) -> tuple[str, str]:
    try:
        raw = (Path(root) / FRONT_PROMPT_FILE).read_text(errors="replace").strip()
    except OSError:
        return "", ""
    if HANDOFF_SECTION_MARKER in raw:
        front, handoff = raw.split(HANDOFF_SECTION_MARKER, 1)
        return front.strip(), handoff.strip()
    return raw, ""


def backend_silent_prefix(root=ROOT) -> str:
    _, handoff = _split_front_prompt(root)
    return (handoff + "\n\n") if handoff else BACKEND_SILENT_PREFIX


def _load_front_prompt(root, *, owner, pronouns, me) -> str:
    raw, _ = _split_front_prompt(root)
    if not raw:
        return ""
    rendered = settings.render(raw, owner=owner, pronouns=pronouns)
    if me != settings.ASSISTANT:
        rendered = rendered.replace("You are Rook,", f"You are {me},", 1)
        rendered += f"\n\n{settings.render('⟦Owner⟧', owner=owner, pronouns=pronouns)} named you {me}, so call yourself {me}. Your software is still Rook, so skills, commands, and files say Rook."
    return rendered


def _file_stat(path):
    try:
        st = os.stat(path)
        return (str(path), st.st_mtime_ns, st.st_size)
    except OSError:
        return (str(path), None, None)


def _skill_files(root=ROOT):
    found = []
    seen = set()
    for kind, folder in (("builtin", Path(root) / "skills"), ("owner", Path(OWNER_SKILLS))):
        if not folder.is_dir():
            continue
        for md in sorted(folder.glob("*/SKILL.md")):
            resolved = md.resolve()
            if resolved not in seen:
                seen.add(resolved)
                found.append((kind, md))
    try:
        import plugin_loader
        bundled_dirs, user_dirs = plugin_loader.skill_dirs()
        for folder in (*bundled_dirs, *user_dirs):
            p = Path(folder)
            if not p.is_dir():
                continue
            for md in sorted(p.glob("*/SKILL.md")):
                resolved = md.resolve()
                if resolved not in seen:
                    seen.add(resolved)
                    found.append(("plugin", md))
    except Exception:
        pass
    return found


def _context_files():
    import memory

    return {
        "workspace": Path(OWNER_SKILLS) / "workspace/SKILL.md",
        "memory": memory.memory_dir() / "MEMORY.md",
    }


def _prompt_stamp(root=ROOT):
    watched = [
        Path(root) / "prompts/house-style.md",
        Path(root) / FRONT_PROMPT_FILE,
        Path(PERSONALITY),
        *_context_files().values(), models.OWN, models.SHIPPED,
        Path(speech.PRONUNCIATIONS),
        Path(settings.CONFIG),
    ]
    watched.extend(md for _, md in _skill_files(root))
    return tuple(_file_stat(path) for path in watched)


def _read_personality(path=None):
    target = Path(PERSONALITY) if path is None else Path(path)
    try:
        text = target.read_text(errors="replace").strip()
    except OSError:
        return ""
    if len(text) > PERSONALITY_LIMIT:
        head, tail = int(PERSONALITY_LIMIT * 0.7), int(PERSONALITY_LIMIT * 0.2)
        text = (text[:head] + f"\n\n[...cut: kept {head:,}+{tail:,} of {len(text):,} characters.]\n\n"
                + text[-tail:])
    return text


def _parse_skill_frontmatter(path):
    import baseline
    try:
        with Path(path).open(errors="replace") as src:
            text = src.read(20000)
    except OSError:
        return None, ""
    match = re.match(r"^---\s*\n(.*?)\n---", text, re.S)
    if not match:
        return Path(path).parent.name, ""
    head = match.group(1)
    name_m = re.search(r"^name:\s*(.+)$", head, re.M)
    name = name_m.group(1).strip().strip("\"'") if name_m else Path(path).parent.name
    desc = baseline.frontmatter_description(text)
    first = re.split(r"(?<=[.!?])\s+", desc, maxsplit=1)[0].strip() if desc else ""
    if len(first) > 180:
        first = first[:177].rstrip() + "..."
    return name, first


def _skill_section(root=ROOT, owner=None, pronouns=None):
    lines = []
    for kind, md in _skill_files(root):
        name, desc = _parse_skill_frontmatter(md)
        if not name:
            continue
        label = f"rook:{name}" if kind == "builtin" else name
        rendered = settings.render(desc, owner=owner, pronouns=pronouns) if desc else ""
        lines.append(f"- {label}: {rendered}" if rendered else f"- {label}")
    if not lines:
        return ""
    return ("## Skills\n\n"
            "Available skills. When you call handoff_to_rook, name the matching skill when one fits.\n\n"
            + "\n".join(lines))


def _prompt_sections(root, saved, personality_upgrade):
    if saved is None:
        saved = settings.read_settings()[0]
    owner = saved.get("owner_name") or settings.PERSON
    pronouns = saved.get("owner_pronouns") or settings.OWNER_PRONOUN
    me = saved.get("assistant_name") or settings.ASSISTANT
    render = lambda text: settings.render(text, owner=owner, pronouns=pronouns)

    front_guide = _load_front_prompt(root, owner=owner, pronouns=pronouns, me=me)
    try:
        style = (Path(root) / "prompts/house-style.md").read_text(errors="replace").strip()
    except OSError:
        style = ""
    personality = _read_personality()
    if personality_upgrade:
        personality = personality_upgrade(personality)
    personality_block = ""
    if personality:
        personality_block = render(
            f"Your personality notes follow, from {PERSONALITY}. They shape how you talk in every answer. "
            "When ⟦owner⟧ tells you to change how you talk or behave, such as \"be more playful\" or "
            "\"stop doing that when you talk to me\", send the edit through handoff_to_rook naming the rook:rook "
            "skill so that file is updated automatically. Updated personality notes load automatically on the next turn "
            "without a restart. Never tell ⟦owner⟧ that a restart is needed.\n"
        ) + "--- Personality notes ---\n" + personality + "\n--- End of personality notes ---\n\n"

    engine = "medium" if saved.get("voice_engine") == "medium" and saved.get("medium_voice_url") else "small"
    sections = {"house style": style, "personality": personality_block.strip(),
                "pronunciation": speech.sense_section(engine).strip(), "voice guide": front_guide}
    for name, path in _context_files().items():
        if name == "memory" and settings.memory_in_force(saved)[0] == "off":
            sections[name] = ""
            continue
        try:
            content = path.read_text(errors="replace").replace("\x00", "").strip()
        except OSError:
            content = ""
        sections[name] = f"## {name.capitalize()}\n\n{content}" if content else ""
    sections["skills"] = _skill_section(root, owner=owner, pronouns=pronouns)
    try:
        data = models.load()
        sections["roster"] = launch_resolver.roster_summary(data, launch_resolver.load_launch_config(data))
    except (ValueError, OSError, SystemExit):
        sections["roster"] = "Rook could not read the model settings."
    return sections


def _system_prompt(sections):
    style, personality = sections["house style"], sections["personality"]
    marker = "## The voice\n\n"
    if personality and marker in style:
        style = style.replace(marker, marker + personality + "\n\n", 1)
    elif personality:
        style = (style + "\n\n" + personality).strip()
    parts = [style, sections["pronunciation"], sections["workspace"],
             sections["roster"],
             sections["memory"], sections["skills"], sections["voice guide"]]
    return "\n\n".join(part for part in parts if part)


def build_system_prompt(root=ROOT, saved=None, personality_upgrade=None) -> str:
    return _system_prompt(_prompt_sections(root, saved, personality_upgrade))


def parse_reasoning_budget(value) -> int | None:
    """Parse a thinking token budget: 64..4096, 0/off, -1/unlimited, or default (512)."""
    if type(value) is bool:
        return None
    if isinstance(value, str):
        text = value.strip().lower()
        aliases = {"default": DEFAULT_REASONING_BUDGET, "off": 0, "none": 0,
                   "unlimited": -1, "unrestricted": -1, "max": -1}
        if text in aliases:
            return aliases[text]
        try:
            value = int(text)
        except ValueError:
            return None
    if type(value) is int and (value in (-1, 0) or 64 <= value <= 4096):
        return value
    return None


def config_from_env_and_settings(args=None, saved=None) -> dict:
    if saved is None:
        saved = settings.read_settings()[0]
    enabled = getattr(args, "realtime_front", None)
    if enabled is None:
        flag = os.getenv("ROOK_REALTIME_FRONT")
        enabled = saved.get("realtime_front") == "on" if flag is None else flag.strip().lower() in ("1", "true", "on")

    def number(name, default, saved_key=None):
        fallback = saved.get(saved_key, default) if saved_key else default
        try:
            value = type(default)(os.getenv("ROOK_REALTIME_" + name, fallback))
            return value if isinstance(value, int) or math.isfinite(value) else fallback
        except (TypeError, ValueError, OverflowError):
            return fallback

    timeout = number("TIMEOUT", 30.0)
    max_tokens = number("MAX_TOKENS", 4096)
    first_token = number("FIRST_TOKEN_TIMEOUT", 8.0, "realtime_first_token_timeout")
    compact = number("COMPACT_TOKENS", DEFAULT_COMPACT_TOKENS, "realtime_compact_tokens")
    reasoning_budget = number("REASONING_BUDGET", DEFAULT_REASONING_BUDGET, "realtime_reasoning_budget")
    if reasoning_budget not in (-1, 0):
        reasoning_budget = min(4096, max(64, reasoning_budget))
    audio_input = getattr(args, "realtime_audio_input", None)
    if audio_input is None:
        aflag = os.getenv("ROOK_REALTIME_AUDIO_INPUT")
        if aflag is None:
            audio_input = saved.get("realtime_audio_input", "on") != "off"
        else:
            audio_input = aflag.strip().lower() not in ("0", "false", "off")
    return {
        "enabled": enabled,
        "url": (getattr(args, "realtime_url", None) or os.getenv("ROOK_REALTIME_URL")
                or saved.get("realtime_front_url") or DEFAULT_URL).rstrip("/"),
        "model": (getattr(args, "realtime_model", None) or os.getenv("ROOK_REALTIME_MODEL")
                  or saved.get("realtime_front_model") or DEFAULT_MODEL),
        "api_key": os.getenv("ROOK_REALTIME_API_KEY", ""),
        "timeout": timeout if timeout > 0 else 30.0,
        "first_token_timeout": min(30.0, max(0.5, first_token)),
        "compact_tokens": min(240000, max(16000, compact)),
        "reasoning_budget": reasoning_budget,
        "audio_input": bool(audio_input),
        "warm_prefix": os.getenv("ROOK_REALTIME_WARM", "").strip().lower() in ("1", "true", "on"),
        "vision_url": (os.getenv("ROOK_VISION_URL") or saved.get("realtime_vision_url") or "").rstrip("/"),
        "max_tokens": max_tokens if max_tokens > 0 else 4096,
    }


def pcm_float32_to_wav_bytes(samples, sample_rate=16000) -> bytes:
    if hasattr(samples, "dtype") and hasattr(samples, "clip"):
        scaled = (samples.astype("float32", copy=False) * 32768.0).clip(-32768.0, 32767.0)
        raw = scaled.round().astype("<i2").tobytes()
    else:
        pcm = array("h", (max(-32768, min(32767, round(float(x) * 32768))) for x in samples))
        if sys.byteorder != "little":
            pcm.byteswap()
        raw = pcm.tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setparams((1, 2, sample_rate, 0, "NONE", "not compressed"))
        out.writeframes(raw)
    return buf.getvalue()


def capture_wav_bytes(capture, sample_rate=16000) -> bytes | None:
    try:
        samples = capture._snapshot_audio()
        return pcm_float32_to_wav_bytes(samples, sample_rate) if len(samples) else None
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def split_think(text, reasoning_content=None) -> tuple[str, str]:
    thoughts = [reasoning_content or ""]
    spoken = []
    thinking = False
    for part in re.split(r"(<\/?think\s*>)", text or "", flags=re.I):
        if part.lower().startswith("<think"):
            thinking = True
        elif part.lower().startswith("</think"):
            if not thinking:  # Some templates supply the opening tag themselves.
                thoughts.extend(spoken)
                spoken.clear()
            thinking = False
        else:
            (thoughts if thinking else spoken).append(part)
    thought = "\n".join(t.strip() for t in thoughts if t.strip())
    return re.sub(r"</?think\s*>", "", thought, flags=re.I).strip(), " ".join(spoken).strip()


def parse_xml_tool_calls(text) -> tuple[list[dict], str]:
    calls = []

    def extract(match):
        name, body = match.groups()
        args = {k: v.strip() for k, v in re.findall(
            r"<parameter=([\w-]+)>(.*?)</parameter>", body, re.S | re.I)}
        for key in ("urgent", "enabled", "duration_minutes", "seconds", "value"):
            if key in args:
                try:
                    args[key] = json.loads(args[key].lower())
                except ValueError:
                    pass
        calls.append({"id": uuid4().hex, "type": "function",
                      "function": {"name": name, "arguments": json.dumps(args)}})
        return " "

    clean = re.sub(r"<tool_call>\s*<function=([\w-]+)>(.*?)</function>\s*</tool_call>",
                   extract, text or "", flags=re.S | re.I)
    return calls, clean.strip()


def is_pass(text):
    return (text or "").strip().strip(" .!?").casefold() == "pass"


def record_realtime_turn(user_text: str, assistant_text: str, *, source: str = "spoken",
                         tools: tuple | list = (), at: float | None = None, path=None) -> None:
    """Append one completed voice front-end turn so restarts keep a combined chronological timeline."""
    user_clean = " ".join((user_text or "").split()).strip()
    asst_clean = " ".join((assistant_text or "").split()).strip()
    if not user_clean or not asst_clean:
        return
    target = Path(REALTIME_TURNS) if path is None else Path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        row = {"at": float(time.time() if at is None else at), "source": source,
               "user": user_clean, "assistant": asst_clean, "tools": list(tools or ())}
        with target.open("a", encoding="utf-8") as dst:
            dst.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        return


def load_realtime_turns(limit: int = SEED_TURNS_LIMIT, path=None) -> list[dict]:
    target = Path(REALTIME_TURNS) if path is None else Path(path)
    try:
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    rows = []
    for line in lines[-(limit * 4):]:
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict) and row.get("user") and row.get("assistant"):
            rows.append({
                "at": float(row.get("at") or 0.0),
                "origin": "voice",
                "user": str(row["user"]).strip(),
                "assistant": str(row["assistant"]).strip(),
                "tools": list(row.get("tools") or ()),
            })
    return rows[-limit:]


def _format_seed_time(ts: float, now: float | None = None) -> str:
    if not ts or ts <= 0:
        return "earlier"
    lt = time.localtime(ts)
    nt = time.localtime(time.time() if now is None else now)
    hour = lt.tm_hour % 12 or 12
    ampm = "am" if lt.tm_hour < 12 else "pm"
    clock = f"{hour}:{lt.tm_min:02d} {ampm}"
    if (lt.tm_year, lt.tm_mon, lt.tm_mday) == (nt.tm_year, nt.tm_mon, nt.tm_mday):
        return clock
    month = time.strftime("%b", lt)
    return f"{month} {lt.tm_mday}, {clock}"


def _clean_seed_reply(text: str) -> str:
    """Strip main-Rook markdown receipt blocks so restart seeds never teach fake tool-less sends."""
    text = re.sub(r"\*\*Sent\b.*?(?:\n\n|$)", " ", text or "", flags=re.S | re.I)
    text = re.sub(r"\(\s*delivery\s*:\s*[^)]+\)", "", text, flags=re.I)
    return clean_spoken(text)


def build_seed_history(entries: list[dict], *, limit: int = SEED_TURNS_LIMIT, now: float | None = None) -> list[dict]:
    """Merge chronological turns from voice and main Rook into one read-only background context pair."""
    ordered = sorted((e for e in entries if (e.get("user") or "").strip() and (e.get("assistant") or "").strip()),
                     key=lambda e: float(e.get("at") or 0.0))
    deduped = []
    for item in ordered:
        key = (int(float(item.get("at") or 0.0) // 3), " ".join(item["user"].split()).casefold())
        if deduped and deduped[-1][0] == key:
            if item.get("origin") == "voice":
                deduped[-1] = (key, item)
            continue
        deduped.append((key, item))
    picked = [item for _, item in deduped[-limit:]]
    if not picked:
        return []
    lines = [
        f"[Recent conversation timeline before this restart (last {len(picked)} turns from both voice and main Rook, "
        "chronological). Historical background only from before Rook restarted into this live realtime session. "
        "Realtime mode is already active right now. Never treat pre-restart promises about pending deploys or "
        "switching to realtime as still pending, and call get_rook_status for live deploy or service state. "
        "Never mimic send receipts or claim a send without calling send_to_t3_thread or handoff_to_rook in the current turn.]"
    ]
    for item in picked:
        stamp = _format_seed_time(float(item.get("at") or 0.0), now=now)
        origin = item.get("origin") or "main"
        user = " ".join(item["user"].split())
        reply = _clean_seed_reply(item["assistant"])
        if not reply:
            continue
        tools = [t for t in (item.get("tools") or ()) if t]
        tool_tag = f" [tools: {', '.join(tools)}]" if tools else ""
        lines.append(f"- [{stamp}, {origin}] Owner: {user}\n  Rook{tool_tag}: {reply}")
    if len(lines) == 1:
        return []
    return [
        {"role": "user", "content": "\n".join(lines)},
        {"role": "assistant", "content": "Understood. I have the recent conversation timeline."},
    ]


def clean_spoken(text) -> str:
    _, text = split_think(text)
    text = re.sub(r"<(tool_call|function|parameter)(?:=[^>]*)?>.*?(?:</\1>|$)", " ", text, flags=re.S | re.I)
    text = re.sub(r"</?(?:tool_call|function|parameter)\b[^>]*(?:>|$)", " ", text, flags=re.I)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"\*\*([^*]+)\*\*|__([^_]+)__", lambda m: m.group(1) or m.group(2), text)
    text = re.sub(r"(?<!\w)\*([^*]+)\*(?!\w)", r"\1", text)
    text = re.sub(r"(?:^|\n)\s{0,3}(?:#{1,6}\s+|[-*+]\s+)", " ", text)
    text = text.replace("**", "").replace("*", "")
    text = " ".join(text.split())
    return "" if is_pass(text) else text


TOOL_ACTIVITY = {
    "get_local_time": "",
    "list_active_work": "t3_queue",
    "get_rook_status": "service",
    "get_setting": "Read",
    "read_clipboard": "Read",
    "get_model_roster": "Read",
    "list_t3_projects": "t3_thread_list",
    "list_t3_threads": "t3_thread_list",
    "read_t3_thread": "t3_thread_read",
    "list_mailbox": "t3_queue",
    "list_timers": "timer",
    "recall_memory": "recall",
    "media_control": "media",
    "manage_timer": "timer",
    "open_url": "WebFetch",
    "set_presence_mode": "windows",
    "set_voice_setting": "service",
    "set_dark_mode": "windows",
    "send_to_t3_thread": "t3_thread_send",
    "launch_t3_thread": "t3_thread_send",
    "organize_t3_thread": "t3_thread_list",
    "organize_t3_threads": "t3_thread_list",
    "rename_t3_thread": "t3_thread_list",
    "interrupt_t3_thread": "t3_thread_send",
    "answer_t3_question": "t3_thread_read",
    "handoff_to_rook": "handoff",
}


def _tool(name, description, properties=None, required=()):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties or {}, "required": list(required)},
    }}


MEDIA_ACTIONS = ("status", "play", "pause", "toggle", "next", "prev")
PRESENCE_MODES = ("overlay", "peek", "panel")
VOICE_KEYS = ("voice_medium", "voice", "voice_engine", "cloud_voice", "voice_temperature",
              "voice_volume", "voice_pace", "voice_muted", "realtime_reasoning_budget")
TOOLS = [
    _tool("get_local_time", "Read the local date, time and time zone."),
    _tool("list_active_work", "List open work and what it waits for."),
    _tool("get_rook_status", "Read the active agent, model, pending handoffs and mute state."),
    _tool("get_setting", "Read a public preference. Omit the key to list preferences.", {"key": {"type": "string"}}),
    _tool("get_model_roster", "Check a role, model or available models on one T3 machine.",
          {k: {"type": "string"} for k in ("machine", "role", "query")}),
    _tool("list_t3_projects", "List available T3 Code projects on the local machine or a linked remote machine.",
          {"machine": {"type": "string"}}),
    _tool("list_t3_threads",
          "Query live top-level T3 Code threads across local and linked machines. Excludes settled threads and subagent child threads by default. Pass settled or include_settled only when the owner asks to dig into settled threads, or include_subagents when inspecting child subagents.",
          {"query": {"type": "string"}, "project": {"type": "string"}, "machine": {"type": "string"},
           "settled": {"type": "boolean"}, "include_settled": {"type": "boolean"},
           "include_subagents": {"type": "boolean"}}),
    _tool("read_t3_thread", "Read the status, pending request count and recent messages.",
          {"thread_id": {"type": "string"}, "machine": {"type": "string"},
           "limit": {"type": "integer", "minimum": 1}}, ("thread_id",)),
    _tool("list_mailbox", "Read open mailbox summaries and the current focus."),
    _tool("list_timers", "List timers and scheduled jobs."),
    _tool("recall_memory", "Search past turns and notes or read one Markdown note by filename.",
          {"query": {"type": "string"}, "note": {"type": "string"}}),
    _tool("read_clipboard", "Read the desktop clipboard. Returns text directly, or detects an image and hands it off for visual inspection."),
    _tool("media_control", "Check playback or control a media player.",
          {"action": {"type": "string", "enum": list(MEDIA_ACTIONS)}, "target": {"type": "string"}}, ("action",)),
    _tool("manage_timer", "Set a timer in seconds or cancel by label or ID.",
          {"action": {"type": "string", "enum": ["set", "cancel"]}, "seconds": {"type": "integer"},
           "label": {"type": "string"}, "target": {"type": "string"}}, ("action",)),
    _tool("open_url", "Open an HTTP or HTTPS link.", {"url": {"type": "string"}}, ("url",)),
    _tool("set_presence_mode", "Choose a desktop view.",
          {"mode": {"type": "string", "enum": list(PRESENCE_MODES)}}, ("mode",)),
    _tool("set_voice_setting",
          "Change voice_medium (any Qwen voice, e.g. ember, fireside-alto, coastal-calm, late-night-architect), voice, voice_engine, cloud_voice, voice_temperature, voice_volume (0 to 1.5), voice_pace (-0.5 to 0.5), voice_muted (on or off), or realtime_reasoning_budget (512 default, 64 to 4096, 0/off, -1/unlimited). Switches immediately with no reload.",
          {"key": {"type": "string", "enum": list(VOICE_KEYS)}, "value": {"type": ["number", "string", "boolean"]}},
          ("key", "value")),
    _tool("set_dark_mode", "Enable or disable dark mode. Zero minutes means until disabled.",
          {"enabled": {"type": "boolean"}, "duration_minutes": {"type": "integer", "minimum": 0}}, ("enabled",)),
    _tool("send_to_t3_thread", "Send or steer the owner's exact words into one known T3 thread (idle or busy, never pending questions or shipping approvals).",
          {k: {"type": "string"} for k in ("thread_id", "machine", "verbatim_words", "brief_summary", "new_work_name")},
          ("thread_id", "machine", "verbatim_words")),
    _tool("launch_t3_thread",
          "Send project work to its standing thread or start a new one. Pass model or runtime_mode only on request.",
          {**{k: {"type": "string"} for k in ("project", "verbatim_words", "machine", "role", "model", "title",
                                             "brief_summary", "new_work_name")},
           "new_thread": {"type": "boolean", "default": False},
           "runtime_mode": {"type": "string", "enum": ["inherit", *launch_resolver.MODES]}},
          ("verbatim_words",)),
    _tool("organize_t3_thread",
          "Settle, unsettle, pin, unpin, archive, unarchive, snooze, unsnooze, or mark_unread one T3 thread directly.",
          {"thread_id": {"type": "string"}, "machine": {"type": "string"},
           "action": {"type": "string", "enum": ["settle", "unsettle", "pin", "unpin", "archive", "unarchive",
                                                 "snooze", "unsnooze", "mark_unread"]},
           "snoozed_until": {"type": "string"}},
          ("thread_id", "action")),
    _tool("organize_t3_threads",
          "Bulk settle, unsettle, pin, unpin, archive, unarchive, snooze, unsnooze, or mark_unread multiple T3 threads in parallel in ONE call. Pass thread_ids OR a project name (e.g. demo-research) or query (optional machine and statuses filter such as ['completed']). Always use this instead of looping organize_t3_thread for 2 or more threads.",
          {"action": {"type": "string", "enum": ["settle", "unsettle", "pin", "unpin", "archive", "unarchive",
                                                 "snooze", "unsnooze", "mark_unread"]},
           "thread_ids": {"type": "array", "items": {"type": "string"}},
           "project": {"type": "string"}, "query": {"type": "string"}, "machine": {"type": "string"},
           "statuses": {"type": "array", "items": {"type": "string"}},
           "snoozed_until": {"type": "string"}},
          ("action",)),
    _tool("rename_t3_thread", "Rename a T3 thread or regenerate its title.",
          {"thread_id": {"type": "string"}, "title": {"type": "string"}, "machine": {"type": "string"},
           "action": {"type": "string", "enum": ["rename", "regenerate_title"]}},
          ("thread_id",)),
    _tool("interrupt_t3_thread", "Interrupt a running T3 thread when the owner asks to stop it.",
          {"thread_id": {"type": "string"}, "machine": {"type": "string"}, "reason": {"type": "string"}},
          ("thread_id",)),
    _tool("answer_t3_question", "List, read, or respond to pending user questions in a T3 thread.",
          {"action": {"type": "string", "enum": ["list", "read", "respond"]},
           "thread_id": {"type": "string"}, "machine": {"type": "string"},
           "request_id": {"type": "string"}, "answers": {"type": "object"}},
          ("action",)),
    _tool("handoff_to_rook",
          "Run background desktop actions, screenshots, images, shell/coding work, new project creation, or deeper thinking.",
          {"instruction": {"type": "string"}, "context": {"type": "string"}, "urgent": {"type": "boolean"},
           "include_screenshot": {"type": "boolean"}},
          ("instruction",)),
]
LOOK_AT_SCREEN_TOOL = _tool(
    "look_at_screen",
    "Inspect what is currently on screen using the local vision sidecar. Supports focused window, current monitor, full desktop, or any named window.",
    {"question": {"type": "string"}, "target": {"type": "string", "description": "focused, monitor, full_desktop, or a window name"}},
    ("question",),
)


def _active_work():
    try:
        data, _ = work._load()
    except (work.Unreadable, OSError):
        return {"error": "Rook could not read the work list."}
    return [{k: entry.get(k) for k in ("machine", "project", "thread", "id", "state", "name", "waits_on")}
            for entry in data["entries"] if work.is_open(entry)]


def _mailbox():
    try:
        items = mailbox.items(states=("open",))
        focus = mailbox.focus_get()
    except (mailbox.MailboxError, OSError):
        return {"error": "Rook could not read the mailbox."}

    def redact(text):
        return re.sub(r"\bmb-[0-9a-z]+\b", "mailbox item", text or "", flags=re.I)

    if focus and focus.get("topic"):
        focus = {**focus, "topic": redact(focus["topic"])}
    return {"focus": focus, "items": [
        {"summary": redact(item.get("summary")), "kind": item.get("kind"), "project": item.get("project"),
         "machine": item.get("machine"), "state": item.get("state"), "waiting_since": item.get("created")}
        for item in items]}


def _live_medium_voices(saved: dict) -> list[str]:
    """Read live voice names from the configured medium voice server's /health endpoint (fast 1 s timeout)."""
    url = (os.environ.get("ROOK_MEDIUM_VOICE_URL") or saved.get("medium_voice_url") or "").strip().rstrip("/")
    if not url:
        return []
    parsed = urlsplit(url + "/health")
    conn_cls = {"http": http.client.HTTPConnection, "https": http.client.HTTPSConnection}.get(parsed.scheme)
    if conn_cls is None or not parsed.hostname:
        return []
    conn = None
    try:
        conn = conn_cls(parsed.hostname, parsed.port, timeout=1.0)
        conn.request("GET", parsed.path or "/health", headers={"Accept": "application/json", "Connection": "close"})
        with conn.getresponse() as resp:
            if resp.status != 200:
                return []
            body = json.loads(resp.read(32768).decode("utf-8", errors="replace"))
        voices = body.get("voices")
        if isinstance(voices, list):
            return [str(v).strip() for v in voices if isinstance(v, str) and v.strip()]
    except Exception:
        return []
    finally:
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass
    return []


def _preferences(key):
    saved, _ = settings.read_settings()
    safe = {k: v for k, v in saved.items() if k in settings.SETTINGS
            and not re.search("key|token|secret|password|url|owner|projects_folder", k, re.I)
            and isinstance(v, (str, bool, float, int)) and "://" not in str(v)}
    if not key or key in ("voice_medium", "voice", "voice_engine", "voices", "available_medium_voices"):
        live = _live_medium_voices(saved)
        merged = list(dict.fromkeys([*settings.MEDIUM_VOICES, *live]))
        safe["available_medium_voices"] = [
            {"id": name, "description": settings.MEDIUM_VOICE_LOOKS.get(name, name)} for name in merged
        ]
        safe["available_voice_engines"] = list(settings.VOICE_ENGINES)
    return {key: safe.get(key)} if key and key != "voices" else safe


def valid_web_url(url):
    if not isinstance(url, str) or re.search(r"[\s\x00-\x1f\\]", url):
        return False
    try:
        parsed = urlsplit(url)
        return parsed.scheme in ("http", "https") and bool(parsed.netloc and parsed.hostname)
    except ValueError:
        return False


def _recall_memory(query="", note=""):
    import recall

    if recall.memory_off():
        return {"error": recall.MEMORY_OFF}
    try:
        if note:
            folder = recall.notes_dir()
            if not folder or not note.endswith(".md") or any(c in note for c in ("/", "\\", "..", ":")):
                return {"error": "Supply one Markdown filename."}
            path = folder / note
            if path.is_symlink() or not path.is_file() or path.resolve().parent != folder.resolve():
                return {"error": "Rook could not read that note."}
            with os.fdopen(desk.open_file(path, os.O_RDONLY), errors="replace") as src:
                return src.read()
        if query:
            # The CLI prints its matches. Capture only its print calls, never the desktop's stdout.
            from types import FunctionType
            output = io.StringIO()
            search = recall.search
            if isinstance(search, FunctionType):
                search = FunctionType(search.__code__, dict(vars(recall), print=lambda text, **kw: output.write(text)),
                                      closure=search.__closure__)
            result = search(query)
            if isinstance(result, str):
                return result
            if not result:
                return output.getvalue()
    except Exception:
        return {"error": "Rook could not read memory."}
    return {"error": "Rook needs a searchable word or a note."}


def _server_root(url: str) -> str:
    return re.sub(r"/v1/?$", "", (url or DEFAULT_URL).rstrip("/"))


def probe_server_health(config, *, timeout: float = 0.3) -> dict:
    """Fast non-blocking /health check (300 ms default) for async server availability detection."""
    target = urlsplit(_server_root(config.get("url", DEFAULT_URL)) + "/health")
    connection = {"http": http.client.HTTPConnection, "https": http.client.HTTPSConnection}.get(target.scheme)
    if connection is None:
        return {"ok": False, "error": f"Unsupported scheme {target.scheme!r}."}
    headers = {"User-Agent": "Rook/realtime-front", "Connection": "close"}
    if key := config.get("api_key"):
        headers["Authorization"] = "Bearer " + key
    conn = connection(target.hostname, target.port, timeout=timeout)
    try:
        conn.request("GET", target.path, headers=headers)
        with conn.getresponse() as resp:
            raw = resp.read(2048)
            if resp.status == 200:
                return {"ok": True, "status": 200}
            return {"ok": False, "status": resp.status, "error": raw.decode("utf-8", errors="replace").strip()}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    finally:
        try:
            conn.close()
        except OSError:
            pass


def probe_server_endpoint(config, *, timeout: float = 3.0) -> dict:
    """Probe a realtime endpoint: checks llama.cpp /health first, then OpenAI-compatible /models (e.g. OpenRouter)."""
    began = time.monotonic()
    health = probe_server_health(config, timeout=timeout)
    if health.get("ok"):
        props = probe_server_props(config, timeout=min(timeout, 1.5))
        return {
            "ok": True, "kind": "llama-server", "ms": round((time.monotonic() - began) * 1000),
            **({"n_ctx": props["n_ctx"]} if props.get("ok") else {}),
        }
    base = (config.get("url") or DEFAULT_URL).rstrip("/")
    target = urlsplit(base + "/models")
    connection = {"http": http.client.HTTPConnection, "https": http.client.HTTPSConnection}.get(target.scheme)
    if connection is None:
        return {"ok": False, "error": f"Unsupported scheme {target.scheme!r}."}
    headers = {"User-Agent": "Rook/realtime-front", "Accept": "application/json", "Connection": "close"}
    if key := config.get("api_key"):
        headers["Authorization"] = "Bearer " + key
    conn = connection(target.hostname, target.port, timeout=timeout)
    try:
        conn.request("GET", target.path, headers=headers)
        with conn.getresponse() as resp:
            raw = resp.read(8192)
            if resp.status == 200:
                return {"ok": True, "kind": "openai-api", "ms": round((time.monotonic() - began) * 1000)}
            return {"ok": False, "status": resp.status, "error": f"HTTP {resp.status}: {raw.decode('utf-8', errors='replace').strip()[:160]}"}
    except Exception as exc:
        return {"ok": False, "error": health.get("error") or str(exc)}
    finally:
        try:
            conn.close()
        except OSError:
            pass


def probe_server_props(config, *, timeout: float = 1.0) -> dict:
    """Read llama-server /props once to verify n_ctx against realtime_compact_tokens without changing settings."""
    target = urlsplit(_server_root(config.get("url", DEFAULT_URL)) + "/props")
    connection = {"http": http.client.HTTPConnection, "https": http.client.HTTPSConnection}.get(target.scheme)
    if connection is None:
        return {"ok": False, "error": f"Unsupported scheme {target.scheme!r}."}
    headers = {"User-Agent": "Rook/realtime-front", "Connection": "close"}
    if key := config.get("api_key"):
        headers["Authorization"] = "Bearer " + key
    conn = connection(target.hostname, target.port, timeout=timeout)
    try:
        conn.request("GET", target.path, headers=headers)
        with conn.getresponse() as resp:
            if resp.status != 200:
                return {"ok": False, "error": f"HTTP {resp.status}"}
            body = json.loads(resp.read())
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    finally:
        try:
            conn.close()
        except OSError:
            pass
    gen_settings = body.get("default_generation_settings") or {}
    n_ctx = gen_settings.get("n_ctx") or body.get("n_ctx") or 0
    if not isinstance(n_ctx, int) or isinstance(n_ctx, bool) or n_ctx <= 0:
        return {"ok": False, "error": "Server /props did not report n_ctx."}
    compact_tokens = config.get("compact_tokens", DEFAULT_COMPACT_TOKENS)
    warn_limit = int(n_ctx * 0.85)
    return {"ok": True, "n_ctx": n_ctx, "compact_tokens": compact_tokens,
            "warn": compact_tokens > warn_limit, "warn_limit": warn_limit}


def _stream_message(lines, on_sentence, timings_out=None):
    content, reasoning, visible, calls, usage = "", "", "", {}, {}
    emitted = 0
    finished = False
    for line in lines:
        if not line.startswith(b"data:"):
            continue
        data = line[5:].strip()
        if data == b"[DONE]":
            finished = True
            break
        event = json.loads(data)
        usage = event.get("usage") or usage
        if timings_out is not None and isinstance(event.get("timings"), dict):
            timings_out.update(event["timings"])
        if not event.get("choices"):
            continue
        choice = event["choices"][0]
        finished |= bool(choice.get("finish_reason"))
        delta = choice.get("delta") or {}
        reasoning += delta.get("reasoning_content") or ""
        for part in delta.get("tool_calls") or ():
            call = calls.setdefault(part.get("index", 0), {"type": "function", "function": {"name": "", "arguments": ""}})
            if part.get("id"):
                call["id"] = part["id"]
            for key in ("name", "arguments"):
                call["function"][key] += (part.get("function") or {}).get(key) or ""
        content += delta.get("content") or ""
        if on_sentence and not calls and delta.get("content") and not re.search(r"<tool_call\b", content, re.I):
            # Keep incomplete tags and hidden text out of the sentence buffer across token boundaries.
            visible = re.sub(r"<think\s*>.*?(?:</think\s*>|$)", "", content, flags=re.S | re.I)
            visible = re.sub(r"<[^>]*(?:>|$)", "", visible)
            for match in re.compile(r"[.!?](?=\s)").finditer(visible, emitted):
                end = match.end()
                sentence = visible[emitted:end].strip()
                if re.search(r"\b(?:(?:[a-z]\.)+|(?:mr|mrs|ms|dr|prof|sr|jr|vs|etc|fig|approx|st)\.)$", sentence, re.I):
                    continue
                if spoken := clean_spoken(sentence):
                    on_sentence(spoken)
                emitted = end
    if not finished:
        raise OSError("The response stream ended early.")
    if on_sentence and not calls and not re.search(r"<tool_call\b", content, re.I):
        if tail := clean_spoken(visible[emitted:]):
            on_sentence(tail)
    message = {"content": content, "reasoning_content": reasoning}
    if calls:
        message["tool_calls"] = [calls[i] for i in sorted(calls)]
    return message, usage


@dataclass(frozen=True)
class TurnContext:
    turn_id: str
    raw_text: str
    source: str
    window_label: str
    glance_note: str
    started_at: float


def dispatch_receipt(outcomes):
    sent, started, other = [], [], []
    for name, target, status in outcomes:
        if status == "handed_off":
            other.append("Working on that now.")
        elif status == "uncertain":
            other.append(f"I couldn't confirm the result for {target}.")
        elif status == "failed":
            other.append(f"The request for {target} failed.")
        elif name == "send_to_t3_thread":
            sent.append(target)
        elif name == "launch_t3_thread":
            started.append(f"I started a new thread in {target}.")
    receipts = []
    if sent:
        titles = " and ".join(sent) if len(sent) <= 2 else ", ".join(sent[:-1]) + " and " + sent[-1]
        receipts.append(f"I sent that to {titles}.")
    return " ".join(receipts + started + other)


class RealtimeFront:
    def __init__(self, config, *, dispatch_backend, on_speak, on_thought=None, status_cb=None, root=ROOT,
                 t3_list_cb=None, t3_read_cb=None, t3_send_cb=None,
                 model_roster_cb=None, t3_projects_cb=None, t3_launch_cb=None, t3_organize_cb=None, t3_organize_many_cb=None,
                 t3_update_cb=None, t3_interrupt_cb=None, t3_pending_cb=None,
                 timers_cb=None, personality_upgrade=None,
                 initial_turns=(), on_speak_chunk=None, media_cb=None, timer_manage_cb=None, open_url_cb=None,
                 presence_cb=None, voice_setting_cb=None, dark_cb=None, clipboard_cb=None,
                 can_speak_cb=None, can_deliver_cb=None, delivery_blocks_cb=None, on_status=None, on_event=None,
                 drain_main_delta_cb=None, commit_main_delta_cb=None, audit_cb=None,
                 vision_cb=None, plugin_tools=(), plugin_tool_cb=None):
        self.config = config
        self.dispatch_backend = dispatch_backend
        self.on_speak = on_speak
        self.on_speak_chunk = on_speak_chunk
        self.can_speak_cb = can_speak_cb
        self.can_deliver_cb = can_deliver_cb
        self.delivery_blocks_cb = delivery_blocks_cb
        self._inflight_dispatches = set()
        self.audit_cb = audit_cb
        self._playing_update = None
        self.speaking_turn = None
        self._queued_chunks = {}
        self.on_status = on_status
        self.on_event = on_event
        self.drain_main_delta_cb = drain_main_delta_cb
        self.commit_main_delta_cb = commit_main_delta_cb
        self.vision_cb = vision_cb
        self.plugin_tool_cb = plugin_tool_cb
        self.clipboard_cb = clipboard_cb
        self.tools = list(TOOLS)
        reserved = {t["function"]["name"] for t in self.tools}
        if vision_cb is not None:
            self.tools.append(LOOK_AT_SCREEN_TOOL)
            reserved.add("look_at_screen")
        self._plugin_tools = {}
        for spec in plugin_tools or ():
            name = spec.get("name")
            if not name or name in reserved:
                continue
            reserved.add(name)
            self._plugin_tools[name] = spec
            self.tools.append({"type": "function", "function": {
                "name": name, "description": spec["description"], "parameters": spec["parameters"]}})
        self.actions = {"media_control": media_cb, "manage_timer": timer_manage_cb, "open_url": open_url_cb,
                        "set_presence_mode": presence_cb, "set_voice_setting": voice_setting_cb, "set_dark_mode": dark_cb}
        self._backend_digest = []
        self._deferred_updates = []
        self._compact_task = None
        self._compact_socket = None
        self._compact_gen = 0
        self._compact_retry_at = 0
        self._warm_task = None
        self._warm_socket = None
        self._warm_gen = 0
        self._health_task = None
        self.server_healthy = None
        self.server_health_at = 0.0
        self._stream_conn = None
        self._active_socket = None
        self._active_turn_task = None
        self._turn_gen = 0
        self.busy = False
        self.last_prompt_tokens = 0
        self.last_compact_ms = None
        self.on_thought = on_thought
        self.status_cb = status_cb
        self.t3_list_cb = t3_list_cb
        self.t3_read_cb = t3_read_cb
        self.t3_send_cb = t3_send_cb
        self.model_roster_cb = model_roster_cb
        self.t3_projects_cb = t3_projects_cb
        self.t3_launch_cb = t3_launch_cb
        self.t3_organize_cb = t3_organize_cb
        self.t3_organize_many_cb = t3_organize_many_cb
        self.t3_update_cb = t3_update_cb
        self.t3_interrupt_cb = t3_interrupt_cb
        self.t3_pending_cb = t3_pending_cb
        self.timers_cb = timers_cb
        self.personality_upgrade = personality_upgrade
        self.root = Path(root)
        self._prompt_key = _prompt_stamp(self.root)
        self._sections = _prompt_sections(self.root, None, self.personality_upgrade)
        self.history = [{"role": "system", "content": _system_prompt(self._sections)}, *initial_turns]
        self.active_handoffs = set()
        self._lock = asyncio.Lock()
        self._closed = False

    def _can_speak_now(self) -> bool:
        return not self._closed and (self.can_speak_cb is None or bool(self.can_speak_cb()))

    def _emit_status(self, state, activity=""):
        if self.on_status and not self._closed:
            self.on_status(state, activity=activity)

    def _drop_stream_conn(self):
        conn, self._stream_conn = self._stream_conn, None
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass

    def cancel_warm(self):
        """Cancel any isolated background prefix warm-up without touching active turn or compaction sockets."""
        self._warm_gen += 1
        if sock := self._warm_socket:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        if (task := self._warm_task) and not task.done():
            task.cancel()

    def schedule_warm(self):
        """Schedule an isolated background warm-up ping (max_tokens=1) if warm_prefix is enabled."""
        if self._closed or not self.config.get("warm_prefix") or self.busy:
            return None
        if self._compact_task and not self._compact_task.done():
            return None
        self.cancel_warm()
        gen = self._warm_gen
        snapshot = list(self.history)
        self._warm_task = asyncio.create_task(self._warm(snapshot, gen))
        return self._warm_task

    async def _warm(self, snapshot, gen):
        began = time.monotonic()
        warm_messages = [*snapshot, {"role": "user", "content": "."}]
        url = urlsplit(self.config["url"] + "/chat/completions")
        conn_cls = {"http": http.client.HTTPConnection, "https": http.client.HTTPSConnection}.get(url.scheme)
        if conn_cls is None:
            return
        payload = {"model": self.config["model"], "messages": warm_messages, "tools": self.tools, "stream": False,
                   "max_tokens": 1, "temperature": 0.0}
        headers = {"Content-Type": "application/json", "User-Agent": "Rook/realtime-front-warm", "Connection": "close"}
        if key := self.config.get("api_key"):
            headers["Authorization"] = "Bearer " + key
        body = json.dumps(payload).encode("utf-8")
        ok, cancelled, timings = False, False, {}

        def run_warm():
            nonlocal ok, cancelled, timings
            if self._closed or gen != self._warm_gen:
                cancelled = True
                return
            conn = conn_cls(url.hostname, url.port, timeout=self.config.get("timeout", 30.0))
            try:
                conn.request("POST", url.path, body, headers)
                self._warm_socket = conn.sock
                if self._closed or gen != self._warm_gen:
                    cancelled = True
                    return
                with conn.getresponse() as resp:
                    if resp.status == 200:
                        data = json.loads(resp.read())
                        if isinstance(data.get("timings"), dict):
                            timings = data["timings"]
                        ok = True
            except OSError:
                if self._closed or gen != self._warm_gen:
                    cancelled = True
            finally:
                self._warm_socket = None
                try:
                    conn.close()
                except OSError:
                    pass

        try:
            await asyncio.to_thread(run_warm)
        except asyncio.CancelledError:
            cancelled = True
        finally:
            if self.on_event:
                extra = {k: timings[k] for k in ("cache_n", "prompt_n") if k in timings}
                self.on_event("realtime_warm", ms=round((time.monotonic() - began) * 1000),
                              ok=ok, cancelled=cancelled, **extra)

    def schedule_health_probe(self, timeout: float = 0.3):
        """Run an asynchronous 300 ms /health check without blocking recording start."""
        if self._closed or (self._health_task and not self._health_task.done()):
            return self._health_task

        async def _probe():
            res = await asyncio.to_thread(probe_server_health, self.config, timeout=timeout)
            self.server_healthy = bool(res.get("ok"))
            self.server_health_at = time.monotonic()
            return res

        self._health_task = asyncio.create_task(_probe())
        return self._health_task

    def interrupt(self):
        """Immediately abort any in-flight front-end stream and invalidate queued sentence callbacks."""
        self.cancel_warm()
        self._turn_gen += 1
        if sock := self._active_socket:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self._drop_stream_conn()
        if (task := self._active_turn_task) and not task.done():
            task.cancel()

    def _remember(self, label, text):
        self._backend_digest.append(f"{label}: {' '.join(text.split())}")

    def peek_backend_digest(self) -> str:
        if not self._backend_digest:
            return ""
        return "[Recent voice front-end context since your last turn]\n" + "\n".join(self._backend_digest)

    def drain_backend_digest(self) -> str:
        digest = self.peek_backend_digest()
        self._backend_digest.clear()
        return digest

    def _check_prompt_updates(self):
        stamp = _prompt_stamp(self.root)
        if stamp == self._prompt_key:
            return ""
        sections = _prompt_sections(self.root, None, self.personality_upgrade)
        notes = [f"[Updated {key} notes]\n{value or '(removed)'}" for key, value in sections.items()
                 if value != self._sections[key]]
        self._prompt_key, self._sections = stamp, sections
        return "\n\n".join(notes)

    def _request(self, messages, tools, *, stream=False, on_sentence=None, gen=None, timings_out=None):
        url = urlsplit(self.config["url"] + "/chat/completions")
        connection = {"http": http.client.HTTPConnection, "https": http.client.HTTPSConnection}[url.scheme]
        timeout = self.config["timeout"]
        first_timeout = self.config.get("first_token_timeout", 8.0)
        payload = {"model": self.config["model"], "messages": messages, "tools": tools, "stream": stream,
                   "max_tokens": self.config.get("max_tokens", 4096), "temperature": 0.6, "top_p": 0.9}
        budget = self.config.get("reasoning_budget", 512)
        if stream and isinstance(budget, int) and budget >= 0:
            payload["reasoning_budget_tokens"] = budget
            if budget > 0:
                payload["reasoning_budget_message"] = "\nEnough thinking. Call the tool or answer concisely now.\n"
        if stream:
            payload["stream_options"] = {"include_usage": True}
        else:
            payload.update(tool_choice="none", chat_template_kwargs={"enable_thinking": False},
                           reasoning_budget_tokens=0, max_tokens=1024, temperature=0.2)
        headers = {"Content-Type": "application/json", "User-Agent": "Rook/realtime-front",
                   "Connection": "keep-alive" if stream else "close"}
        if key := self.config.get("api_key"):
            headers["Authorization"] = "Bearer " + key
        body_bytes = json.dumps(payload).encode()
        attempts = 2 if stream else 1
        for attempt in range(attempts):
            reused = stream and attempt == 0 and self._stream_conn is not None
            conn = self._stream_conn if reused else connection(
                url.hostname, url.port, timeout=first_timeout if stream else timeout)
            if reused:
                self._stream_conn = None
                conn.timeout = first_timeout
                if conn.sock is not None:
                    conn.sock.settimeout(first_timeout)
            keep = False
            got_response = False
            try:
                if not stream and gen is not None and gen != self._compact_gen:
                    raise OSError("The owner interrupted compaction.")
                conn.request("POST", url.path, body_bytes, headers)
                sock = conn.sock
                if stream:
                    self._active_socket = sock
                    if self._closed or (gen is not None and gen != self._turn_gen):
                        raise OSError("The voice turn was interrupted.")
                else:
                    self._compact_socket = sock
                    if self._closed or (gen is not None and gen != self._compact_gen):
                        raise OSError("Compaction was interrupted.")
                with conn.getresponse() as response:
                    if response.status != 200:
                        raise OSError(f"The voice server returned HTTP {response.status}.")
                    first_line = response.readline()
                    if not first_line:
                        raise OSError("The voice server returned an empty response.")
                    got_response = True
                    if stream and sock.fileno() >= 0:
                        sock.settimeout(timeout)
                    if response.headers.get_content_type() == "text/event-stream":
                        if not stream:
                            raise ValueError("Expected a non-streaming summary.")
                        result = _stream_message(chain([first_line], response), on_sentence, timings_out=timings_out)
                        if not response.will_close:
                            try:
                                sock.settimeout(0.05)
                                response.read()
                            except OSError:
                                pass
                    else:
                        body = json.loads(first_line + response.read())
                        if timings_out is not None and isinstance(body.get("timings"), dict):
                            timings_out.update(body["timings"])
                        choice = body["choices"][0]
                        if not stream and choice.get("finish_reason") != "stop":
                            raise ValueError(f"Invalid summary finish_reason: {choice.get('finish_reason')!r}")
                        result = choice["message"], body.get("usage") or {}
                    keep = (stream and not self._closed and (gen is None or gen == self._turn_gen)
                            and not response.will_close and response.isclosed() and conn.sock is not None)
                    return result
            except (http.client.HTTPException, BrokenPipeError, ConnectionResetError, OSError):
                if reused and not got_response and not self._closed and (gen is None or gen == self._turn_gen):
                    continue
                raise
            finally:
                if stream:
                    self._active_socket = None
                else:
                    self._compact_socket = None
                if keep:
                    self._stream_conn = conn
                else:
                    try:
                        conn.close()
                    except OSError:
                        pass

    def _complete_stream(self, messages, tools, *, on_sentence=None, gen=None, timings_out=None):
        message, usage = self._request(messages, tools, stream=True, on_sentence=on_sentence, gen=gen,
                                       timings_out=timings_out)
        self.last_prompt_tokens = usage.get("prompt_tokens") or sum(len(json.dumps(m)) for m in messages) // 4
        return message

    def _maybe_schedule_compaction(self):
        limit = self.config.get("compact_tokens", DEFAULT_COMPACT_TOKENS)
        if (self._closed or self.last_prompt_tokens < limit or time.monotonic() < self._compact_retry_at
                or self._compact_task and not self._compact_task.done()):
            return
        tail_start = len(self.history)
        tokens = tail_tokens = 0
        # Keep whole recent turns. Always summarize at least the oldest turn.
        for i in range(tail_start - 1, 1, -1):
            tokens += (len(json.dumps(self.history[i])) + 3) // 4
            if tokens > limit // 5:
                break
            if self.history[i]["role"] == "user":
                tail_start, tail_tokens = i, tokens
        if tail_start > 1:
            self._compact_task = asyncio.create_task(self._compact(
                self.history[:tail_start], tail_start, tail_tokens, self._compact_gen))
            self._compact_task.add_done_callback(lambda _: self.schedule_warm())

    def _preempt_compaction(self):
        if self._compact_task and not self._compact_task.done():
            self._compact_gen += 1
            if sock := self._compact_socket:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    async def _compact(self, messages, tail_start, tail_tokens, gen):
        began = time.monotonic()
        before_tokens = self.last_prompt_tokens
        messages.append({"role": "user", "content": "Summarize the earlier conversation for your next turn. Keep "
                         "decisions, requests, actions, results and open questions. Use plain text and no tools."})
        reason, error, summary_tokens = "interrupted", None, 0
        try:
            message, _ = await asyncio.to_thread(self._request, messages, self.tools, gen=gen)
            content = message.get("content") or ""
            if message.get("tool_calls") or message.get("function_call") or re.search(r"<tool_call\b", content, re.I):
                reason, error = "tool_call", "The summary contained a tool call."
                return
            summary = clean_spoken(content)
            if not summary:
                reason, error = "empty", "The summary was empty."
                return
            summary_tokens = (len(summary) + 3) // 4
            async with self._lock:
                if self._closed or gen != self._compact_gen:
                    return
                stamp = _prompt_stamp(self.root)
                sections = _prompt_sections(self.root, None, self.personality_upgrade)
                self.history = [{"role": "system", "content": _system_prompt(sections)},
                                {"role": "user", "content": "[Compacted earlier conversation]\n" + summary},
                                {"role": "assistant", "content": "Understood."}, *self.history[tail_start:]]
                self._prompt_key, self._sections = stamp, sections
                self.last_prompt_tokens = 0
                reason = "compacted"
        except Exception as exc:
            reason = "interrupted" if gen != self._compact_gen else "request_failed"
            error = repr(exc)
        finally:
            ok = reason == "compacted"
            if not ok:
                self._compact_retry_at = time.monotonic() + 60
            self.last_compact_ms = round((time.monotonic() - began) * 1000)
            if self.on_event:
                self.on_event("realtime_compact", ms=self.last_compact_ms, ok=ok, reason=reason, error=error,
                              tail_start=tail_start, before_tokens=before_tokens, tail_tokens=tail_tokens,
                              summary_tokens=summary_tokens)

    async def _desktop_action(self, name, args, turn_context):
        callback = self.actions[name]
        if not callback:
            return {"error": "This desktop action is unavailable."}
        action = args.get("action")
        if not all(isinstance(args.get(k, ""), str) for k in ("target", "label")):
            return {"error": "Supply a text target or label."}
        if name == "media_control" and action in MEDIA_ACTIONS:
            values = action, args.get("target", "")
        elif name == "manage_timer" and action in ("set", "cancel"):
            seconds = args.get("seconds", 0)
            if action == "set" and (type(seconds) is not int or seconds < 1):
                return {"error": "Supply a positive number of seconds."}
            values = action, seconds, args.get("label", ""), args.get("target", "")
        elif name == "open_url" and valid_web_url(args.get("url")):
            values = (args["url"],)
        elif name == "set_presence_mode" and args.get("mode") in PRESENCE_MODES:
            values = (args["mode"],)
        elif name == "set_voice_setting" and args.get("key") in VOICE_KEYS and "value" in args:
            values = args["key"], args["value"]
        elif name == "set_dark_mode" and type(args.get("enabled")) is bool:
            minutes = args.get("duration_minutes", 0)
            if type(minutes) is not int or not 0 <= minutes <= 1440:
                return {"error": "Supply zero to 1440 minutes."}
            values = args["enabled"], minutes
        else:
            return {"error": "Invalid desktop action or value."}
        result = callback(*values, turn_context=turn_context)
        return await result if inspect.isawaitable(result) else result

    def _dispatch_done(self, task):
        self._inflight_dispatches.discard(task)
        if not task.cancelled() and (exc := task.exception()) is not None:
            if self.on_event:
                self.on_event("realtime_dispatch_failed", tool=task.get_name(), error=repr(exc))
            else:
                asyncio.get_running_loop().call_exception_handler({"message": task.get_name(), "exception": exc})

    async def _dispatch_t3(self, name, args, handoffs, context, manifest):
        """Finish the journal write inside the shield, even if the owner interrupted the voice turn."""
        result = dict(await self._call(name, args, handoffs, False, context))
        details = result.pop("_audit", {})
        if self.audit_cb and (result.get("uncertain") or
                              result.get("ok") and not result.get("use_handoff") and not result.get("error")):
            dispatch = {key: result.get(key, args.get(key)) for key in
                        ("machine", "environment_id", "project", "thread_id", "title", "delivery", "run_id",
                         "req_key", "modelSelection", "runtimeMode", "brief")}
            dispatch.update(id=uuid4().hex, tool=name, arguments=args, uncertain=bool(result.get("uncertain")),
                            redirected=bool(result.get("redirected")), reasons=[], fallbacks=[])
            dispatch.update(details)
            manifest.append(dispatch)
            try:
                self.audit_cb(context, manifest)
            except Exception as exc:
                if self.on_event:
                    self.on_event("realtime_audit_failed", error=repr(exc))
        return result

    async def _call(self, name, args, handoffs, followup, turn_context=None):
        if name == "get_local_time":
            return desk.local_date("%A, %B {day}, %Y, %I:%M %p %Z").replace(", 0", ", ")
        if name == "list_active_work":
            return await asyncio.to_thread(_active_work)
        if name == "get_rook_status":
            return self.status_cb() if self.status_cb else {}
        if name == "get_setting":
            return await asyncio.to_thread(_preferences, args.get("key", ""))
        if name == "get_model_roster":
            if not self.model_roster_cb:
                return {"error": "The T3 model roster is unavailable."}
            res = self.model_roster_cb(**{key: args.get(key, "") for key in ("machine", "role", "query")})
            return await res if inspect.isawaitable(res) else res
        if name == "list_t3_projects":
            if not self.t3_projects_cb:
                return {"ok": False, "use_handoff": True, "reason": "T3 project list is unavailable."}
            res = self.t3_projects_cb(machine=args.get("machine", ""))
            return await res if inspect.isawaitable(res) else res
        if name == "list_t3_threads":
            if not self.t3_list_cb:
                return {"error": "T3 thread directory is unavailable."}
            kw = {"query": args.get("query", ""), "machine": args.get("machine", "")}
            if args.get("project"):
                kw["project"] = args["project"]
            if "settled" in args and isinstance(args["settled"], bool):
                kw["settled"] = args["settled"]
            if args.get("include_settled") is True:
                kw["include_settled"] = True
            if args.get("include_subagents") is True:
                kw["include_subagents"] = True
            res = self.t3_list_cb(**kw)
            return await res if inspect.isawaitable(res) else res
        if name == "answer_t3_question" and args.get("action") in ("list", "read"):
            if not self.t3_pending_cb:
                return {"ok": False, "use_handoff": True, "reason": "T3 pending request access is unavailable."}
            res = self.t3_pending_cb(action=args["action"], thread_id=args.get("thread_id", ""),
                                     machine=args.get("machine", ""), request_id=args.get("request_id", ""))
            return await res if inspect.isawaitable(res) else res
        if name == "list_mailbox":
            return await asyncio.to_thread(_mailbox)
        if name == "read_t3_thread":
            if not self.t3_read_cb or not args.get("thread_id"):
                return {"error": "T3 thread is unavailable."}
            try:
                limit = max(1, int(args.get("limit", 4)))
            except (TypeError, ValueError):
                return {"error": "Supply a message count."}
            return await self.t3_read_cb(thread_id=args["thread_id"], machine=args.get("machine", ""), limit=limit)
        if name == "list_timers":
            timers = self.timers_cb() if self.timers_cb else []
            try:
                scheduled = await asyncio.to_thread(jobs.jobs)
            except (OSError, ValueError):
                return {"timers": timers, "error": "Rook could not read the jobs."}
            return {"timers": timers, "jobs": [{"name": j.name, "schedule": j.wish[:200], "enabled": j.state == "running"}
                                                for j in scheduled]}
        if name == "recall_memory":
            return await asyncio.to_thread(_recall_memory, args.get("query", ""), args.get("note", ""))
        if name == "read_clipboard":
            if not self.clipboard_cb:
                return {"error": "Clipboard access is unavailable."}
            result = self.clipboard_cb()
            return await result if inspect.isawaitable(result) else result
        if name == "look_at_screen":
            if not self.vision_cb:
                return {"ok": False, "use_handoff": True, "reason": "Local vision sidecar is unavailable."}
            question = str(args.get("question") or "").strip()
            if not question:
                return {"error": "Supply a question about the screen."}
            target = str(args.get("target") or "focused").strip()
            result = self.vision_cb(question=question, target=target)
            return await result if inspect.isawaitable(result) else result
        if followup:
            return {"error": "Action tools are disabled during completion follow-ups."}
        if name == "handoff_to_rook" and handoffs:
            return {"error": "Rook already accepted a handoff this turn."}
        if self._closed:
            return {"error": "This tool is unavailable."}
        if name in self._plugin_tools:
            if not self.plugin_tool_cb:
                return {"error": "Plugin tool runner is unavailable."}
            spec = self._plugin_tools[name]
            result = self.plugin_tool_cb(spec["plugin"], spec["relay_command"], name, args, spec.get("timeout_s", 3.0),
                                         turn_context=turn_context)
            return await result if inspect.isawaitable(result) else result
        if name in self.actions:
            return await self._desktop_action(name, args, turn_context)
        if name == "send_to_t3_thread":
            if any(not isinstance(args.get(k), str) or not args[k].strip()
                   for k in ("thread_id", "machine", "verbatim_words")):
                return {"error": "Supply the thread ID, machine and exact words."}
            if not self.t3_send_cb:
                return {"ok": False, "use_handoff": True, "reason": "Direct T3 send is unavailable."}
            return await self.t3_send_cb(turn_context=turn_context, thread_id=args["thread_id"].strip(), machine=args["machine"].strip(),
                                         verbatim_words=args["verbatim_words"], brief_summary=args.get("brief_summary", ""),
                                         new_work_name=args.get("new_work_name", ""))
        if name == "launch_t3_thread":
            if not isinstance(args.get("verbatim_words"), str) or not args["verbatim_words"].strip():
                return {"error": "Supply the exact words."}
            if not self.t3_launch_cb:
                return {"ok": False, "use_handoff": True, "reason": "Direct T3 thread launch is unavailable."}
            res = self.t3_launch_cb(
                turn_context=turn_context,
                project=args.get("project", "").strip(), verbatim_words=args["verbatim_words"],
                machine=args.get("machine", ""), role=args.get("role", ""),
                model=args.get("model", ""), new_thread=args.get("new_thread", False),
                title=args.get("title", ""), brief_summary=args.get("brief_summary", ""),
                new_work_name=args.get("new_work_name", ""), runtime_mode=args.get("runtime_mode"))
            return await res if inspect.isawaitable(res) else res
        if name == "organize_t3_thread":
            if any(not isinstance(args.get(k), str) or not args[k].strip() for k in ("thread_id", "action")):
                return {"error": "Supply the thread ID and action."}
            if not self.t3_organize_cb:
                return {"ok": False, "use_handoff": True, "reason": "Direct T3 thread organize is unavailable."}
            res = self.t3_organize_cb(
                turn_context=turn_context,
                thread_id=args["thread_id"].strip(), action=args["action"].strip(),
                machine=args.get("machine", ""), snoozed_until=args.get("snoozed_until", ""))
            return await res if inspect.isawaitable(res) else res
        if name == "organize_t3_threads":
            if not isinstance(args.get("action"), str) or not args["action"].strip():
                return {"error": "Supply an action."}
            tids = args.get("thread_ids")
            if tids is not None and not isinstance(tids, list):
                return {"error": "thread_ids must be a list of thread ID strings."}
            statuses = args.get("statuses")
            if statuses is not None and not isinstance(statuses, list):
                return {"error": "statuses must be a list of status strings."}
            if not (tids or (isinstance(args.get("project"), str) and args["project"].strip())
                    or (isinstance(args.get("query"), str) and args["query"].strip())):
                return {"error": "Supply thread_ids, project, or query."}
            if not self.t3_organize_many_cb:
                return {"ok": False, "use_handoff": True, "reason": "Bulk T3 thread organize is unavailable."}
            res = self.t3_organize_many_cb(
                turn_context=turn_context,
                action=args["action"].strip(), thread_ids=tids,
                project=args.get("project", ""), query=args.get("query", ""),
                machine=args.get("machine", ""), statuses=statuses,
                snoozed_until=args.get("snoozed_until", ""))
            return await res if inspect.isawaitable(res) else res
        if name == "rename_t3_thread":
            if not isinstance(args.get("thread_id"), str) or not args["thread_id"].strip():
                return {"error": "Supply the thread ID."}
            if not self.t3_update_cb:
                return {"ok": False, "use_handoff": True, "reason": "Direct T3 thread rename is unavailable."}
            res = self.t3_update_cb(
                turn_context=turn_context,
                thread_id=args["thread_id"].strip(), title=args.get("title", ""),
                machine=args.get("machine", ""), action=args.get("action", "rename"))
            return await res if inspect.isawaitable(res) else res
        if name == "interrupt_t3_thread":
            if not isinstance(args.get("thread_id"), str) or not args["thread_id"].strip():
                return {"error": "Supply the thread ID."}
            if not self.t3_interrupt_cb:
                return {"ok": False, "use_handoff": True, "reason": "Direct T3 thread interrupt is unavailable."}
            res = self.t3_interrupt_cb(
                turn_context=turn_context,
                thread_id=args["thread_id"].strip(), machine=args.get("machine", ""),
                reason=args.get("reason", ""))
            return await res if inspect.isawaitable(res) else res
        if name == "answer_t3_question":
            if args.get("action") != "respond" or not isinstance(args.get("request_id"), str) or not args["request_id"].strip():
                return {"error": "Supply action respond and request_id."}
            if not self.t3_pending_cb:
                return {"ok": False, "use_handoff": True, "reason": "Direct T3 question response is unavailable."}
            res = self.t3_pending_cb(
                turn_context=turn_context,
                action="respond", thread_id=args.get("thread_id", ""), machine=args.get("machine", ""),
                request_id=args["request_id"].strip(), answers=args.get("answers"))
            return await res if inspect.isawaitable(res) else res
        if name != "handoff_to_rook":
            return {"error": "This tool is unavailable."}
        instruction = args.get("instruction")
        if not isinstance(instruction, str) or not instruction.strip():
            return {"error": "Supply an instruction."}
        handoff_id = uuid4().hex
        extra_kwargs = {"turn_context": turn_context}
        if args.get("include_screenshot"):
            extra_kwargs["include_screenshot"] = True
        if args.get("_extra_shots"):
            extra_kwargs["extra_shots"] = args["_extra_shots"]
        if args.get("_shots_cb"):
            extra_kwargs["shots_cb"] = args["_shots_cb"]
        task = asyncio.create_task(self._dispatch(
            handoff_id, instruction, args.get("context", ""), args.get("urgent") is True, **extra_kwargs))
        self.active_handoffs.add(task)
        task.add_done_callback(self.active_handoffs.discard)
        handoffs.append(handoff_id)
        return {"accepted": True, "handoff_id": handoff_id, "status": "running_silently"}

    async def _dispatch(self, handoff_id, instruction, context, urgent, **extra_kwargs):
        try:
            result = await self.dispatch_backend(
                instruction, context=context, urgent=urgent, handoff_id=handoff_id, **extra_kwargs)
        except Exception as exc:
            result = {"ok": False, "error": str(exc)}
        await self._on_backend_done(handoff_id, instruction, result)

    async def _on_backend_done(self, handoff_id, instruction, result):
        summary = result.get("summary") or result.get("error") or "No summary returned."
        update = {"handoff_id": handoff_id, "instruction": instruction, "ok": result["ok"], "summary": summary}
        await self._turn("Completion update: " + json.dumps(update), details=summary)

    async def handle_turn(self, text="", *, audio_wav=None, source="spoken", context_note="",
                          glance_note="", shots_cb=None, turn_context=None) -> dict:
        turn_context = turn_context or TurnContext(uuid4().hex, text, source, "", glance_note, time.monotonic())
        combined_ctx = "\n\n".join(filter(None, (context_note, glance_note)))
        return await self._turn(text, audio_wav=audio_wav if source == "spoken" else None,
                                context_note=combined_ctx, shots_cb=shots_cb, turn_context=turn_context)

    def schedule_rook_update(self, *, spoken, details="", source="watch", on_delivered=None, turn=None, delivery=None):
        if self._closed:
            return None
        task = asyncio.create_task(self.deliver_rook_update(
            spoken=spoken, details=details, source=source, on_delivered=on_delivered, turn=turn, delivery=delivery))
        self.active_handoffs.add(task)
        task.add_done_callback(self.active_handoffs.discard)
        return task

    def _run_delivered(self, callback):
        if callable(callback):
            try:
                callback()
            except Exception:
                pass

    def can_deliver_now(self):
        return not self.busy and self._can_play_update()

    def _can_play_update(self, continuing=False):
        if self._playing_update is not None or not self._can_speak_now():
            return False
        if self.can_deliver_cb is None or self.can_deliver_cb():
            return True
        # A stream's own queued speech blocks new updates, but its next sentence can still play.
        return (continuing and self.delivery_blocks_cb is not None
                and set(self.delivery_blocks_cb()) <= {"voice_id", "voice_texts", "playing"})

    def _log_deferred(self, item):
        if not self.on_event:
            return
        why = []
        if not self._can_speak_now():
            why.append("recording")
        if self.busy:
            why.append("busy")
        if self._playing_update is not None:
            why.append("playing_update")
        if self.delivery_blocks_cb:
            why.extend(self.delivery_blocks_cb())
        elif self.can_deliver_cb and not self.can_deliver_cb():
            why.append("can_deliver_cb")
        self.on_event("realtime_rook_update", status="deferred", source=item["source"],
                      spoken_chars=len(item["spoken"]), why=why)

    def settle_carried_updates(self, items, heard=""):
        """Only a complete update in the played answer settles its original delivery callback."""
        remaining = []
        played = " " + clean_spoken(heard).casefold() + " "
        for item in items:
            if f" {item['spoken'].casefold()} " in played:
                self._run_delivered(item["on_delivered"])
            else:
                remaining.append(item)
        if remaining:
            self._deferred_updates[:0] = remaining
            self.schedule_flush_deferred()

    def record_spoken_event(self, spoken, *, source, details=""):
        # Relay pairs and audit notes only append. Compaction alone replaces the cached prefix.
        self.history.extend([{"role": "user", "content": f"[Update from main Rook ({source})]\n{details or spoken}"},
                             {"role": "assistant", "content": spoken}])

    def queue_audio(self, turn_id, callback, text, *, delivery=None, **kwargs):
        self.speaking_turn = (turn_id, delivery)
        try:
            return callback(text, **kwargs)
        finally:
            self.speaking_turn = None

    def playback_finished(self, speech_id, heard):
        if speech_id is None:
            self._queued_chunks.clear()
        elif queued := self._queued_chunks.pop(speech_id, None):
            text, audible = queued
            if heard:
                audible.append(text)
        if not self._playing_update or (speech_id is not None and self._playing_update[0] != speech_id):
            return
        (_, item), self._playing_update = self._playing_update, None
        if speech_id and heard:
            self._run_delivered(item["on_delivered"])

    async def deliver_rook_update(self, *, spoken, details="", source="watch", on_delivered=None, turn=None, delivery=None) -> dict:
        if self._closed:
            return {"ok": False}
        clean = clean_spoken(spoken) or spoken
        item = {"spoken": clean, "details": details or clean, "source": source, "on_delivered": on_delivered,
                "turn": turn, "delivery": delivery}
        self._deferred_updates.append(item)
        if any(sent is item for sent in await self.flush_deferred_updates()):
            return {"ok": True, "spoken": clean, "verbatim": True}
        self._log_deferred(item)
        return {"ok": True, "spoken": "", "deferred": True, "verbatim": True}

    async def flush_deferred_updates(self) -> list[dict]:
        delivered = []
        if not self.can_deliver_now():
            return delivered
        async with self._lock:
            while self._deferred_updates and self.can_deliver_now():
                item = self._deferred_updates[0]
                spoken, details, source = item["spoken"], item["details"], item["source"]
                try:
                    speech_id = self.queue_audio(item.get("turn"), self.on_speak, spoken, delivery=item.get("delivery"),
                                                 details=details, answer=True)
                except Exception as exc:
                    if self.on_event:
                        self.on_event("realtime_speech_failed", error=type(exc).__name__)
                    break
                if not speech_id:
                    break
                self._deferred_updates.pop(0)
                if not item.get("recorded"):
                    self.record_spoken_event(spoken, details=details, source=source)
                    item["recorded"] = True
                self._playing_update = (speech_id, item)
                if self.on_event:
                    self.on_event("realtime_rook_update", status="flushed", source=source, spoken_chars=len(spoken))
                delivered.append(item)
        return delivered

    def schedule_flush_deferred(self):
        if self._closed or not self._deferred_updates:
            return None
        task = asyncio.create_task(self.flush_deferred_updates())
        self.active_handoffs.add(task)
        task.add_done_callback(self.active_handoffs.discard)
        return task

    @asynccontextmanager
    async def _turn_slot(self):
        async with self._lock:
            self.busy = True
            try:
                self._active_turn_task = asyncio.current_task()
                yield
            finally:
                self.busy = False
                self._active_turn_task = None
                self.schedule_flush_deferred()

    async def _turn(self, text, *, audio_wav=None, details=None, context_note="", shots_cb=None, turn_context=None):
        turn_context = turn_context or TurnContext(uuid4().hex, text, "spoken", "", "", time.monotonic())
        expected_gen = self._turn_gen
        self.cancel_warm()
        async with self._turn_slot():
            if self._closed:
                return {"ok": False, "error": "The voice agent has stopped."}
            followup = details is not None
            if not followup:
                self._preempt_compaction()
            if not followup and expected_gen != self._turn_gen:
                return {"ok": False, "interrupted": True, "spoken": "", "thought": "", "tools": [], "handoffs": []}
            gen = self._turn_gen
            previous = self._prompt_key, self._sections
            delta = await asyncio.to_thread(self._check_prompt_updates)
            main_delta_note, main_delta_seq = "", 0
            if not followup and self.drain_main_delta_cb:
                try:
                    main_delta_note, main_delta_seq = self.drain_main_delta_cb()
                except Exception:
                    main_delta_note, main_delta_seq = "", 0
            combined_note = "\n\n".join(filter(None, (context_note, main_delta_note, delta)))
            content = "\n".join(filter(None, (combined_note, text or "[spoken audio turn]")))
            user = {"role": "user", "content": content}
            prefix_len = len(self.history)
            messages = [*self.history, user]
            if audio_wav and self.config.get("audio_input", True):
                audio = {"data": base64.b64encode(audio_wav).decode("ascii"), "format": "wav"}
                parts = []
                if combined_note:
                    parts.append({"type": "text", "text": combined_note})
                parts.append({"type": "input_audio", "input_audio": audio})
                messages[-1] = {"role": "user", "content": parts}
            used, handoffs, thoughts, chunks, audible, failed_audio = [], [], [], [], [], []

            def queue(callback, sentence, **kwargs):
                speech_id = self.queue_audio(None if followup else turn_context.turn_id, callback, sentence, **kwargs)
                if speech_id:
                    self._queued_chunks[speech_id] = (sentence, audible)
                else:
                    failed_audio.append(sentence)

            outcomes, manifest, seen = [], [], set()
            acted = False
            interrupted = False
            rounds = 0
            round_ms = []
            tool_ms_total = 0.0
            budget_hits = 0
            last_timings = {}
            compacting = bool(self._compact_task and not self._compact_task.done())
            loop = asyncio.get_running_loop()
            turn = asyncio.current_task()

            def build_telemetry():
                info = {"rounds": rounds, "round_ms": round_ms, "tool_ms": round(tool_ms_total),
                        "budget_hits": budget_hits, "compacting": compacting}
                if last_timings:
                    if "cache_n" in last_timings:
                        info["cache_n"] = last_timings["cache_n"]
                    if "prompt_n" in last_timings:
                        info["prompt_n"] = last_timings["prompt_n"]
                    if "prompt_ms" in last_timings:
                        info["prompt_ms"] = round(float(last_timings["prompt_ms"]), 1)
                    if "predicted_per_second" in last_timings:
                        info["tok_per_s"] = round(float(last_timings["predicted_per_second"]), 1)
                return info

            def enqueue(sentence):
                loop.call_soon_threadsafe(speak, sentence)

            held_chunks = []

            def speak(sentence):
                if followup and (held_chunks or not self._can_play_update(continuing=bool(chunks))):
                    held_chunks.append(sentence)
                    return
                if (gen == self._turn_gen and self._can_speak_now()
                        and not turn.cancelling() and not turn.done()):
                    chunks.append(sentence)
                    queue(self.on_speak_chunk, sentence, first=len(chunks) == 1, answer=followup or not handoffs)

            if not followup:
                self._emit_status("thinking", "")
            try:
                for round_no in range(MAX_TOOL_ROUNDS + 1):
                    # Check the thread name before speaking a direct send receipt.
                    callback = enqueue if self.on_speak_chunk and not outcomes else None
                    round_began = time.monotonic()
                    round_timings = {}
                    rounds += 1
                    message = await asyncio.to_thread(self._complete_stream, messages, self.tools,
                                                      on_sentence=callback, gen=gen, timings_out=round_timings)
                    round_ms.append(round((time.monotonic() - round_began) * 1000))
                    if round_timings:
                        last_timings = round_timings
                    if BUDGET_DONE_MARKER in (message.get("reasoning_content") or ""):
                        budget_hits += 1
                    if self._closed or gen != self._turn_gen:
                        interrupted = True
                        break
                    if not followup and round_no == 0:
                        self._remember("Owner", text or "[spoken audio turn]")
                    thought, content = split_think(message.get("content"), message.get("reasoning_content"))
                    if thought:
                        thoughts.append(thought)
                        if self.on_thought:
                            self.on_thought(thought)
                    xml_calls, content = parse_xml_tool_calls(content)
                    calls = message.get("tool_calls") or xml_calls
                    spoken = clean_spoken(content)
                    if not calls:
                        if not spoken and any(status in ("failed", "uncertain") for _, _, status in outcomes):
                            spoken = dispatch_receipt(outcomes)
                        if not spoken and not is_pass(content):
                            raise ValueError("The server returned no answer.")
                        messages.append({"role": "assistant", "content": spoken or "PASS"})
                        break
                    if round_no == MAX_TOOL_ROUNDS:
                        raise ValueError("The voice agent reached its tool limit.")
                    messages.append({"role": "assistant", "content": spoken, "tool_calls": calls})
                    round_terminal_only = bool(calls) and not followup
                    restricted = followup or bool(handoffs) or any(
                        name in ("send_to_t3_thread", "launch_t3_thread") or status == "uncertain"
                        for name, _, status in outcomes)
                    round_had_error = False
                    for call in calls:
                        if self._closed or gen != self._turn_gen:
                            interrupted = True
                            break
                        function = call["function"]
                        name = function["name"]
                        if name not in ("send_to_t3_thread", "launch_t3_thread", "handoff_to_rook", "read_clipboard"):
                            round_terminal_only = False
                        self._emit_status("thinking", TOOL_ACTIVITY.get(name, ""))
                        try:
                            args = json.loads(function.get("arguments") or "{}")
                            if not isinstance(args, dict):
                                raise ValueError("Arguments must be a JSON object.")
                        except (TypeError, ValueError) as exc:
                            result = {"error": f"Invalid tool arguments: {exc}"}
                            round_had_error = True
                            if name in ("send_to_t3_thread", "launch_t3_thread", "handoff_to_rook"):
                                outcomes.append((name, "that target", "failed"))
                        else:
                            used.append(name)
                            mutating_t3 = name in ("send_to_t3_thread", "launch_t3_thread", "organize_t3_thread",
                                                   "organize_t3_threads", "rename_t3_thread", "interrupt_t3_thread") or (
                                                   name == "answer_t3_question" and args.get("action") == "respond")
                            if not restricted and (name in self.actions or mutating_t3):
                                acted = True
                            call_args = dict(args)
                            if name == "handoff_to_rook" and shots_cb is not None and call_args.get("include_screenshot"):
                                call_args["_shots_cb"] = shots_cb
                            tool_began = time.monotonic()
                            if mutating_t3 and not restricted:
                                target = args.get("thread_id") or args.get("thread_ids") or args.get("project")
                                words = args.get("verbatim_words") or json.dumps(args, sort_keys=True)
                                key = (name, str(args.get("machine", "")).strip().casefold(), str(target).strip(),
                                       " ".join(str(words).casefold().split()))
                                if key in seen:
                                    result = {"error": "Duplicate dispatch in this turn."}
                                else:
                                    seen.add(key)
                                    action = self._dispatch_t3(name, call_args, handoffs, turn_context, manifest)
                                    task = asyncio.create_task(action, name=name)
                                    self._inflight_dispatches.add(task)
                                    task.add_done_callback(self._dispatch_done)
                                    await asyncio.shield(asyncio.gather(task, return_exceptions=True))
                                    try:
                                        result = task.result()
                                    except Exception as exc:
                                        result = {"error": str(exc) or "The dispatch failed."}
                            else:
                                result = await self._call(name, call_args, handoffs, restricted, turn_context)
                            original = result
                            tool_ms_total += (time.monotonic() - tool_began) * 1000
                            if (name in self.actions or mutating_t3) and isinstance(result, dict) and result.get("ok"):
                                self._remember(name, f"{result.get('title', '')} {json.dumps(args, ensure_ascii=False)}")
                            if name == "read_clipboard" and result.get("kind") == "image" and result.get("use_handoff"):
                                img_bytes = result.pop("image_bytes", None)
                                used.append("handoff_to_rook")
                                result = await self._call("handoff_to_rook", {
                                    "instruction": text or "Inspect the image copied to the clipboard.",
                                    "context": result.get("reason", "Owner copied an image to the clipboard."),
                                    "_extra_shots": (img_bytes,) if img_bytes else (),
                                }, handoffs, False, turn_context)
                            elif name == "read_clipboard":
                                round_terminal_only = False
                            elif name == "look_at_screen" and result.get("use_handoff"):
                                used.append("handoff_to_rook")
                                result = await self._call("handoff_to_rook", {
                                    "instruction": args.get("question") or text or "Inspect what is on screen.",
                                    "context": result.get("reason", "Local vision sidecar escalated screenshot."),
                                    "include_screenshot": True,
                                    **({"_shots_cb": shots_cb} if shots_cb is not None else {}),
                                }, handoffs, False, turn_context)
                            elif name == "look_at_screen":
                                round_terminal_only = False
                            elif name == "send_to_t3_thread" and result.get("use_handoff") and not result.get("uncertain"):
                                work_note = f" Work item name: {args['new_work_name']}." if args.get("new_work_name") else ""
                                context = (f"Use rook:delegate for T3 thread {args['thread_id']} on {args['machine']}. "
                                           f"{result.get('reason', '')}{work_note} {args.get('brief_summary', '')}").strip()
                                used.append("handoff_to_rook")
                                result = await self._call("handoff_to_rook", {
                                    "instruction": args["verbatim_words"], "context": context}, handoffs, False, turn_context)
                            elif name == "launch_t3_thread" and result.get("use_handoff") and not result.get("uncertain"):
                                role_note = f" Role/model: {args.get('model') or args.get('role') or 'default'}."
                                mach_note = f" on {args['machine']}" if args.get("machine") else ""
                                context = (f"Use rook:delegate to launch a T3 thread on project {args.get('project') or 'from context'}{mach_note}."
                                           f"{role_note} {result.get('reason', '')} {args.get('brief_summary', '')}").strip()
                                used.append("handoff_to_rook")
                                result = await self._call("handoff_to_rook", {
                                    "instruction": args["verbatim_words"], "context": context}, handoffs, False, turn_context)
                            elif (isinstance(result, dict) and result.get("use_handoff") and not result.get("uncertain")
                                  and name not in ("send_to_t3_thread", "launch_t3_thread", "read_clipboard", "look_at_screen")):
                                context = (f"Realtime tool {name} handed off ({result.get('reason') or result.get('error') or 'unavailable'}). "
                                           f"Tool args: {json.dumps(args, ensure_ascii=False)}").strip()
                                used.append("handoff_to_rook")
                                result = await self._call("handoff_to_rook", {
                                    "instruction": text or f"Complete {name}.", "context": context}, handoffs, False, turn_context)
                            if mutating_t3 and result is not original:
                                result = {**result, "dispatch": original}
                                round_had_error = True
                            if isinstance(result, dict):
                                failed = result.get("error") or result.get("ok") is False or result.get("uncertain")
                                if failed:
                                    round_had_error = True
                                if mutating_t3 or name == "handoff_to_rook" or result.get("accepted"):
                                    status = ("uncertain" if result.get("uncertain") else "handed_off" if result.get("accepted")
                                              else "confirmed" if result.get("ok") and not failed else "failed")
                                    kind = "send_to_t3_thread" if result.get("redirected") else name
                                    field = "project" if kind == "launch_t3_thread" else "title"
                                    target = result.get(field) or args.get(field) or args.get("thread_id") or "that target"
                                    outcomes.append((kind, target, status))
                                    if result.get("notice"):
                                        round_terminal_only = False
                                    if status in ("failed", "uncertain"):
                                        round_had_error = True
                        messages.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(result)})
                    if interrupted:
                        break
                    # Verified deterministic local receipt on confirmed terminal actions (saves a full LLM round).
                    if round_terminal_only and not round_had_error and outcomes:
                        spoken = dispatch_receipt(outcomes)
                        messages.append({"role": "assistant", "content": spoken})
                        break
            except asyncio.CancelledError:
                interrupted = True
            except Exception as exc:
                if gen != self._turn_gen or self._closed:
                    interrupted = True
                # A later failure must never replay an action or a sentence.
                elif chunks:
                    spoken = " ".join(chunks)
                elif outcomes:
                    spoken = dispatch_receipt(outcomes) or "I couldn't confirm the result."
                elif handoffs:
                    spoken = "Working on that now."
                elif acted:
                    spoken = "I couldn't confirm the result."
                else:
                    self._prompt_key, self._sections = previous
                    return {"ok": False, "fallback": not followup, "error": str(exc), "telemetry": build_telemetry()}
                if not interrupted:
                    messages[prefix_len:] = [user, {"role": "assistant", "content": spoken}]
            if interrupted:
                spoken = " ".join(chunks)
                self.history.extend([user, {"role": "assistant", "content": spoken or "[interrupted]"}])
                return {"ok": False, "interrupted": True, "spoken": spoken, "audible": audible,
                        "failed_audio": failed_audio, "thought": "\n".join(thoughts),
                        "tools": used, "handoffs": handoffs, "telemetry": build_telemetry()}
            # Keep text transcripts in history. Audio belongs only to the live request.
            messages[prefix_len] = user
            self.history.extend(messages[prefix_len:])
            if main_delta_seq and self.commit_main_delta_cb:
                try:
                    self.commit_main_delta_cb(main_delta_seq)
                except Exception:
                    pass
            if spoken:
                self._remember("Rook", spoken)
                if followup and (held_chunks or not chunks and not self._can_play_update()):
                    remaining = " ".join(held_chunks) if chunks else spoken
                    item = {"spoken": remaining, "details": details or spoken, "source": "handoff", "on_delivered": None}
                    self._deferred_updates.append(item)
                    self._log_deferred(item)
                elif not chunks and self._can_speak_now():
                    queue(self.on_speak, spoken, details=details or spoken, answer=followup or not handoffs)
            self._maybe_schedule_compaction()
            if audio_wav and self.config.get("warm_prefix"):
                loop.call_soon(self.schedule_warm)
            return {"ok": True, "spoken": spoken, "audible": audible,
                    "failed_audio": failed_audio, "thought": "\n".join(thoughts), "tools": used, "handoffs": handoffs,
                    "telemetry": build_telemetry()}

    async def close(self):
        self._closed = True
        self.interrupt()
        tasks = list(self.active_handoffs)
        if self._warm_task:
            tasks.append(self._warm_task)
        if self._health_task:
            tasks.append(self._health_task)
        if self._compact_task:
            tasks.append(self._compact_task)
            self._preempt_compaction()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.active_handoffs.clear()


async def _check_companion():
    # Run the real methods without importing the desktop audio stack into system Python.
    import ast
    from pathlib import Path
    import time
    from unittest.mock import AsyncMock, Mock
    import journal
    import t3_bridge

    path = Path(__file__).with_name("rook.py")
    tree = ast.parse(path.read_bytes())
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Companion")
    methods = {"link_send", "keep_work", "sent_work", "failed_work", "new_delivery", "can_speak_stream",
               "can_speak_thought", "can_phone_voice", "read_stream", "submit_backend_handoff"}
    methods.update({"start_realtime_backend", "queue_realtime_backend", "realtime_backend_loop", "realtime_can_deliver",
                    "realtime_delivery_blocks",
                    "realtime_direct_t3_send", "realtime_list_t3_threads", "realtime_read_t3_thread",
                    "_norm_t3_name", "_t3_query_matches", "_upsert_roster_row",
                    "_t3_linked_environments", "_t3_environment_id", "_t3_catalog", "_t3_project_list",
                    "_realtime_brief", "realtime_get_model_roster",
                    "_resolve_t3_machine", "_t3_bridge_for_machine",
                    "realtime_list_t3_projects", "realtime_launch_t3_thread",
                    "realtime_organize_t3_thread", "realtime_organize_t3_threads", "realtime_update_t3_thread",
                    "realtime_interrupt_t3_thread", "realtime_t3_pending_request",
                    "realtime_list_timers", "realtime_set_voice_setting", "is_listening",
                    "realtime_speak", "realtime_speak_chunk", "realtime_drain_main_delta",
                    "launch_realtime_front", "_realtime_task_done", "handle_realtime_front"})
    tree.body = [n for n in cls.body if getattr(n, "name", None) in methods]
    env = dict(mailbox=Mock(), asyncio=asyncio, os=os, uuid4=uuid4, realtime_front=sys.modules[__name__], time=time, Path=Path,
               re=re, watch=Mock(), t3_state=Mock(), t3_bridge=t3_bridge, journal=journal, models=models, work=work,
               ROOT=ROOT, _desk=desk, launch_resolver=launch_resolver,
               settings=settings, relay=Mock(settings=settings), OWNER=settings.OWNER_TOKEN,
               OWNER_START=settings.OWNER_START_TOKEN,
               messages=Mock(), DIAGRAM_MARK=re.compile("never"), undiagrammed=str, unmarked=str, spoken_lead=str,
               passed=is_pass, speech=Mock(shown=str), lead_sentences=list, SPOKEN_SENTENCES=1,
               failure_line=Mock(return_value="Failed."), SIGNIN_ERROR=re.compile("never"))
    exec(compile(tree, str(path), "exec"), env)
    c = Mock(loop=asyncio.get_running_loop(), waiters={}, backend_silent_turns=set(), handsoff_turns=set(),
             front_relay_turns=set(), replay_rec=None, viewer=None, pending_video=None, journal=None,
             pending_turns=set(), phone_turns=set(), turn_clients={}, permission=None, silenced_turn=None,
             warming=False, handoff=None, cut_waiting=False, turn_reply=None, turn_spoken=[], spoken_from=0,
             turn_started=0, stamp=None, stream_text=None, turn_answer_started=False, speak_thoughts="both",
             turn_source="typed", turn_sent_quotes={}, pending_quote_calls={}, strip_pass=str)
    env["relay"].active_build_threads.return_value = {}
    c.deliveries, c.reply_to = {}, ()
    c.new_delivery = env["new_delivery"].__get__(c)
    for method in ("link_send", "keep_work", "sent_work", "failed_work"):
        setattr(c, method, env[method].__get__(c))
    c._t3_mcp_bridge.return_value = None
    c.voice.returncode = None
    c.dark_muted.return_value = c._away_routed_proactive.return_value = False
    c.can_speak_stream = lambda: env["can_speak_stream"](c)
    c.turn_lock = asyncio.Lock()
    c.realtime_backend_task = None
    c.realtime_backend_ready = asyncio.Event()
    c.realtime_backend_queue = {source: [] for source in journal.SILENT_FRONT_SOURCES}
    c.start_realtime_backend = lambda: env["start_realtime_backend"](c)
    c.realtime_backend_loop = lambda: env["realtime_backend_loop"](c)
    c.queue_realtime_backend = lambda *args: env["queue_realtime_backend"](c, *args)
    c.exit.is_set.return_value = False
    ctx = TurnContext("turn", "Check it exactly.", "typed", "Editor", "", time.monotonic())
    c.list_read = AsyncMock(return_value=[])

    c.no_images = Mock(return_value="")
    submitted_shots = []

    async def submit(prompt, label="Images: none.", shots=(), *, source=None, turn=None, listed=None, backend_waiter=None):
        assert c.turn_lock.locked() and not c.pending_turns
        assert prompt.startswith(backend_silent_prefix()) and source == "realtime_handoff"
        if not shots:
            assert f'Owner\'s exact words this turn: "{ctx.raw_text}"' in prompt
        c.backend_silent_turns.add(turn)
        c.waiters[turn] = backend_waiter
        submitted_shots.append((label, tuple(shots)))
        c.latest_turn = turn
        c.pending_turns.add(turn)
        assert not c.can_speak_stream() and not env["can_speak_thought"](c) and not env["can_phone_voice"](c)
        await env["read_stream"](c)
        assert turn not in c.waiters and turn not in c.backend_silent_turns

    async def read(stream):
        yield {"type": "result", "user_message_uuid": c.latest_turn, "result": answer, "is_error": failed}

    answer = "Summary."
    c.submit, c.harness.read = submit, read
    for failed in (False, True):
        result = await asyncio.wait_for(env["submit_backend_handoff"](c, "Check it.", turn_context=ctx), 2)
        assert result["ok"] == (not failed) and result["summary"] == "Summary."
        c.say.assert_not_called()
        c.speak.assert_not_called()
        c.phone.queue_speech.assert_not_called()
        c.note_unplayed.assert_not_called()
        assert not any(call.args[0] == "speaking" for call in c.show.call_args_list)

    # Verify screenshot pass-through and clipboard image attachment on submit_backend_handoff.
    failed = False
    submitted_shots.clear()
    shot_calls = []

    async def fake_shots():
        shot_calls.append(1)
        return ("Images: 1 is a screenshot.", [b"PNG_SCREEN"])

    res_shot = await env["submit_backend_handoff"](
        c, "Look at my screen and clipboard.", include_screenshot=True, shots_cb=fake_shots, extra_shots=(b"PNG_CLIP",))
    assert res_shot["ok"] and len(shot_calls) == 1
    assert submitted_shots[-1][1] == (b"PNG_SCREEN", b"PNG_CLIP")
    assert "clipboard" in submitted_shots[-1][0]

    # An owner turn wins during admission. The queue retries the handoff before the earlier audit.
    attempts = []
    c.pending_turns.add("owner")
    c.list_read.side_effect = [OSError("Temporary failure"), [], [], []]

    async def contested(prompt, label, shots, *, source, turn, listed, backend_waiter):
        assert not c.waiters and not c.backend_silent_turns and c.turn_lock.locked()
        attempts.append(source)
        if len(attempts) == 1:
            c.waiters[turn] = backend_waiter
            c.backend_silent_turns.add(turn)
            return False
        backend_waiter.set_result({"ok": True, "answer": prompt})

    c.submit = contested
    audit = asyncio.create_task(c.queue_realtime_backend("realtime_audit", "Audit"))
    handoff = asyncio.create_task(c.queue_realtime_backend("realtime_handoff", "Handoff"))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert not attempts
    c.pending_turns.clear()
    c.realtime_backend_ready.set()
    results = await asyncio.wait_for(asyncio.gather(audit, handoff), 2)
    assert attempts == ["realtime_handoff", "realtime_handoff", "realtime_audit"]
    assert [r["answer"] for r in results] == ["Audit", "Handoff"]
    assert any(call.args[0] == "realtime_backend_error" for call in c.log.call_args_list)
    c.list_read.side_effect = None
    c.turn_source, failed = "watch", False
    schedule = c.realtime_front.schedule_rook_update = Mock()
    for answer in ("The build passed.", "PASS"):
        c.latest_turn = uuid4().hex
        c.pending_turns.add(c.latest_turn)
        c.front_relay_turns.add(c.latest_turn)
        assert not c.can_speak_stream() and not env["can_phone_voice"](c) and not env["can_speak_thought"](c)
        await env["read_stream"](c)
        assert not c.front_relay_turns
        c.say.assert_not_called()
        c.speak.assert_not_called()
        c.phone.queue_speech.assert_not_called()
        if answer != "PASS":
            update_turn = c.latest_turn
            delivery = schedule.call_args.kwargs["delivery"]
            assert delivery["ready"] and not delivery["pieces"]
        schedule.assert_called_once_with(spoken="The build passed.", details="The build passed.", source="watch",
                                         turn=update_turn, delivery=delivery)

    env["watch"].local_machine.return_value = "local"
    env["watch"].still_open.side_effect = lambda entry: bool(entry and entry.get("sends"))
    env["watch"].classify.side_effect = lambda row: "needs" if row.get("pendingRequestCount") else "idle"
    env["watch"].ordinal.return_value = 3
    c.roster.rows = {("t3", "local", "test"): {"title": "Build", "project": "Demo"}}
    c.roster.directory.return_value = {("t3", "local", "test"): ("Build", "Demo", False)}
    c.watcher.entries = {}
    c.watcher.send_thread = AsyncMock(return_value=({"runId": "run:thread:test:ordinal:3"}, None))
    send = env["realtime_direct_t3_send"]
    words = "Check the new build."
    assert (await send(c, "unknown", "local", words))["use_handoff"]
    assert (await send(c, "test", "local", "Merge and deploy."))["use_handoff"]
    env["t3_state"].read.return_value = [{"thread": "test", "questions": 1}]
    c._norm_t3_name = env["_norm_t3_name"]
    c._t3_query_matches = env["_t3_query_matches"]
    c._upsert_roster_row = lambda *a, **kw: env["_upsert_roster_row"](c, *a, **kw)
    c._t3_linked_environments = lambda bridge: env["_t3_linked_environments"](c, bridge)
    c._t3_env_cache, c._t3_projects, c._t3_catalogs, c._t3_session_caps = None, {}, {}, {}
    for method in ("_t3_environment_id", "_t3_catalog", "_t3_project_list", "_realtime_brief", "realtime_direct_t3_send"):
        setattr(c, method, env[method].__get__(c))
    assert (await env["realtime_list_t3_threads"](c, "demo"))[0]["waiting_on_owner"]
    assert (await send(c, "test", "local", words))["use_handoff"]
    env["t3_state"].read.return_value = []
    c.watcher.entries["local", "test"] = {"sends": 1}
    c.watcher.show = AsyncMock(return_value=({"thread": {"status": "waiting", "pendingRequestCount": 1},
                                             "messages": [{"role": "assistant", "text": "x" * 700}]}, None))
    detail = await env["realtime_read_t3_thread"](c, "test")
    assert detail["pending_requests"] == 1 and len(detail["messages"][0]["text"]) == 700
    assert (await send(c, "test", "local", words))["use_handoff"]
    c.watcher.send_thread.assert_not_awaited()
    c.watcher.entries.clear()
    data = work.empty()
    c.watcher.keep_work.side_effect = lambda step: step(data, time.time())
    c.journal = Mock()
    def check_intent(*args):
        assert data["entries"][0]["state"] == "drafted"
        assert c.recorded.call_args.args[0] == "send_intent"
        assert c.recorded.call_args.args[1][-1] == data["entries"][0]["id"]
        return c.watcher.send_thread.return_value
    c.watcher.send_thread.side_effect = check_intent
    receipt = await send(c, "test", "local", words, "Latest build", "Check build.")
    c.watcher.send_thread.side_effect = c.journal = None
    assert receipt["ok"] and receipt["title"] == "Build"
    brief = c.watcher.send_thread.await_args.args[2]
    assert brief.startswith("New work on Rook's list: Check build.\n\n")
    assert f'verbatim words:\n"{words}"\n\nRook\'s reading: Latest build\n' in brief and "relay.py tell" in brief
    c.watcher.add.assert_called_once_with("test", "local", "Build", since=3, delivery="started", mark_work=False)
    assert data["entries"][0]["state"] == "running" and data["entries"][0]["thread"] == "test"
    c.roster.rows[("t3", "remote", "rtest")] = {"title": "Remote Build", "project": "Demo"}
    c.watcher.show = AsyncMock(return_value=({"thread": {"status": "idle", "pendingRequestCount": 0}}, None))
    assert (await send(c, "rtest", "remote", words))["use_handoff"]
    bridge = Mock()
    bridge.read_thread.return_value = {"ok": True, "status": "idle"}
    bridge.send_thread.return_value = {"ok": True, "delivery": "started"}
    c._t3_mcp_bridge.return_value = bridge
    env["watch"].linked_environments.return_value = {"remote": {"environmentId": "e", "status": "reachable",
                                                                "access": "read-only"}}
    assert "read-only" in (await send(c, "rtest", "remote", words))["error"]
    bridge.send_thread.assert_not_called()
    c._t3_env_cache["remote"]["access"] = "auto"
    assert (await send(c, "rtest", "remote", words))["ok"]
    remote_brief = bridge.send_thread.call_args.args[1]
    assert work.from_send(remote_brief)["wish"] == words and "For Rook:" not in remote_brief and "relay.py tell" not in remote_brief
    assert (await send(c, "rtest", "remote", words, new_work_name="Review build"))["ok"]
    assert "For Rook:" in bridge.send_thread.call_args.args[1]
    c._t3_env_cache = None
    c._t3_mcp_bridge.return_value = None
    c.timers = [{"label": "Tea", "due": time.time() - 1}]
    assert env["realtime_list_timers"](c) == [{"label": "Tea", "due_in_seconds": 0}]

    # Verify listening suppression, thinking transition, and cut_note forwarding on barge-in.
    c.talking.return_value = False
    c.recording = True
    c.capture_finished.is_set.return_value = True
    c.is_listening = lambda: env["is_listening"](c)
    c.say.reset_mock()
    c.speak.reset_mock()
    c.show.reset_mock()
    env["realtime_speak"](c, "Do not talk over mic.", details="Do not talk over mic.")
    env["realtime_speak_chunk"](c, "Chunk over mic.", first=True)
    c.say.assert_not_called()
    c.speak.assert_not_called()
    c.recording = False
    c.voice_id, c.voice_texts, c.playing = None, {}, set()
    c.dark, c.speech_pause, c.realtime_tasks = None, None, frozenset()
    c.pending_turns = set()
    c.realtime_delivery_blocks = lambda: env["realtime_delivery_blocks"](c)
    for field in ("voice_id", "voice_texts", "playing", "dark", "speech_pause", "realtime_tasks", "pending_turns"):
        original = getattr(c, field)
        setattr(c, field, True)
        assert not env["realtime_can_deliver"](c)
        setattr(c, field, original)
    assert env["realtime_can_deliver"](c)
    c.pending_turns, c.turn_source = {c.latest_turn}, "realtime_audit"
    assert env["realtime_can_deliver"](c)
    c.pending_turns.add("owner")
    assert not env["realtime_can_deliver"](c)
    c.pending_turns, c.turn_source = {c.latest_turn}, "realtime_handoff"
    assert not env["realtime_can_deliver"](c)
    c.pending_turns, c.turn_source = set(), "typed"
    c.deliveries = {"first": {"at": 1, "why": "cut"}}
    c.cut_lines.return_value = 'Your voice was cut off.\nTester heard: "Hi"\nTester did not hear: "Rest"'
    c.realtime_front.handle_turn = AsyncMock(return_value={"ok": True, "spoken": "Got it."})
    await env["handle_realtime_front"](c, "Wait a second", source="spoken")
    assert "first" in c.deliveries
    assert any(call.args == ("thinking",) and call.kwargs.get("quiet") is False for call in c.show.call_args_list)
    assert any(call.args == ("realtime_turn",) for call in c.log.call_args_list)
    assert "Tester did not hear" in c.realtime_front.handle_turn.await_args.kwargs["context_note"]

    c.journal = Mock()
    async def interrupted(**kwargs):
        assert c.journal.front_turn_start.call_args.args == (kwargs["turn_context"].turn_id,)
        assert c.journal.front_turn_start.call_args.kwargs["delivery"]["pending"]
        return {"interrupted": True, "tools": ["send_to_t3_thread"]}
    c.realtime_front.handle_turn = AsyncMock(side_effect=interrupted)
    await env["handle_realtime_front"](c, "Send the report.", window={"class": "T3", "title": "Rook"})
    context = c.realtime_front.handle_turn.await_args.kwargs["turn_context"]
    assert context.window_label == "T3 Rook"
    c.journal.record_front_turn.assert_called_once_with(context.turn_id, "Send the report.", "", source="spoken",
                                                       tools=["send_to_t3_thread"])
    c.journal = None

    # Verify launch_realtime_front decouples from recording_task, shows non-quiet thinking, and updates full details.
    c.realtime_tasks = frozenset()
    c.voice = Mock(returncode=None)
    c.last_reply = {}
    c.overlay_last = {}
    c.handle_realtime_front = lambda *a, **kw: env["handle_realtime_front"](c, *a, **kw)
    c._realtime_task_done = lambda task: env["_realtime_task_done"](c, task)
    spoken_during_turn = []

    async def fake_turn(**kw):
        assert not c.is_listening(), "is_listening() must be False after record() returns"
        env["realtime_speak_chunk"](c, "Hello Sam.", first=True)
        c.overlay_last = {"state": "speaking"}
        env["realtime_speak_chunk"](c, "All systems green.", first=False)
        spoken_during_turn.append("Hello Sam. All systems green.")
        return {"ok": True, "spoken": "Hello Sam. All systems green."}

    c.realtime_front.handle_turn = AsyncMock(side_effect=fake_turn)
    c.say.reset_mock()
    c.show.reset_mock()
    launched = []

    async def fake_record():
        launched.append(env["launch_realtime_front"](c, "Can you hear me?", source="spoken"))

    rec_task = asyncio.create_task(fake_record())
    c.talking = lambda: bool(rec_task and not rec_task.done())
    await rec_task
    assert len(launched) == 1
    await launched[0]
    await asyncio.sleep(0)
    assert spoken_during_turn == ["Hello Sam. All systems green."]
    assert c.say.call_count == 2
    assert any(call.args == (None,) and call.kwargs.get("details") == "Hello Sam. All systems green."
               for call in c.show.call_args_list)
    assert not c.realtime_tasks

    # Verify realtime_drain_main_delta skips raw batch prompt wrappers, startup greetings, and already-relayed turns,
    # and stamps timestamps/age when present so older updates never read as happening right now.
    c._front_relayed_turns = {"relayed-1"}
    c.journal = Mock()
    now_ts = time.time()
    c.journal.audit_notes.return_value = []
    c.journal.read_main_turns_since_cursor.return_value = ([
        {"seq": 9, "turn": "startup-0", "source": "startup", "at": now_ts - 3600, "text": "BOOT", "answer": "Old startup greeting."},
        {"seq": 10, "turn": "relayed-1", "source": "batch", "at": now_ts - 3500, "text": "HUGE WRAPPER", "answer": "Already spoken."},
        {"seq": 11, "turn": "batch-2", "source": "batch", "at": now_ts - 120, "text": "HUGE WRAPPER 2", "answer": "Fresh batch answer."},
        {"seq": 12, "turn": "spoken-3", "source": "spoken", "text": "Real question", "answer": "Real answer."},
    ], 12)
    delta_text, delta_seq = env["realtime_drain_main_delta"](c)
    assert delta_seq == 12
    assert "Old startup greeting." not in delta_text
    assert "Already spoken." not in delta_text and "HUGE WRAPPER" not in delta_text
    assert "2 min ago" in delta_text and "Rook: Fresh batch answer." in delta_text
    assert "- (spoken) Owner: Real question | Rook: Real answer." in delta_text
    c.journal = None
    # Verify handle_realtime_front updates presence fields (last_request, last_matt_wall, matt_turn_seq, save_presence).
    c.matt_turn_seq = 0
    c.save_presence = Mock()
    c.away_asked = 123.0
    c.realtime_front.handle_turn = AsyncMock(return_value={"ok": True, "spoken": "Here."})
    await env["handle_realtime_front"](c, "Ping", source="spoken")
    assert c.matt_turn_seq == 1 and c.away_asked is None and c.save_presence.call_count == 1

    # Verify realtime_reasoning_budget parsing and live voice setting updates (default 512, off=0, unlimited=-1).
    assert parse_reasoning_budget(512) == 512
    assert parse_reasoning_budget("1024") == 1024
    assert parse_reasoning_budget("off") == 0
    assert parse_reasoning_budget("unlimited") == -1
    assert parse_reasoning_budget("default") == 512
    assert parse_reasoning_budget(32) is None and parse_reasoning_budget(True) is None
    env["relay"].read_settings = Mock(return_value=({"realtime_reasoning_budget": 512}, {}))
    env["relay"].write_settings = Mock()
    c.settings_request = AsyncMock(return_value={"ok": True})
    res = await env["realtime_set_voice_setting"](c, "realtime_reasoning_budget", "1024")
    assert res == {"ok": True, "realtime_reasoning_budget": 1024}
    env["relay"].write_settings.assert_called_once()
    c.settings_request.assert_awaited_once_with("apply", "")
    # Verify voice_medium switches directly (normalizing friendly names like "Ember" -> "ember").
    env["relay"].write_settings.reset_mock()
    c.settings_request.reset_mock()
    res_vm = await env["realtime_set_voice_setting"](c, "voice_medium", "Ember")
    assert res_vm == {"ok": True, "voice_medium": "ember"}
    env["relay"].write_settings.assert_called_once()
    c.settings_request.assert_awaited_once_with("apply", "")
    prefs_voices = _preferences("voices")
    assert any(v["id"] == "ember" for v in prefs_voices["available_medium_voices"])
    bad = await env["realtime_set_voice_setting"](c, "realtime_reasoning_budget", 12)
    assert not bad["ok"]

    # Verify full T3 MCP delegation methods on Companion (projects, launch with config defaults, organize, rename, interrupt, pending).
    c._resolve_t3_machine = lambda thread_id="", machine="": env["_resolve_t3_machine"](c, thread_id=thread_id, machine=machine)
    c._t3_bridge_for_machine = env["_t3_bridge_for_machine"].__get__(c)
    bridge = Mock()
    bridge.list_projects.return_value = {"projects": [{"id": "p1", "title": "demo-research", "workspaceRoot": "/tmp/demo-research", "deletedAt": None}]}
    bridge.launch_thread.return_value = {"ok": True, "thread_id": "t-launched", "run_id": "run:thread:t-launched:ordinal:1", "title": "New thread"}
    bridge.organize_thread.return_value = {"ok": True, "thread_id": "t-launched", "action": "settle"}
    bridge.update_thread.return_value = {"ok": True, "thread_id": "t-launched", "title": "GPU Research"}
    bridge.interrupt_thread.return_value = {"ok": True, "thread_id": "t-launched"}
    bridge.pending_request.return_value = {"requestIds": ["q-1"]}
    c._t3_mcp_bridge.return_value = bridge
    c.watcher.add.reset_mock()
    c.watcher.note_settled = Mock()
    launch_data = work.empty()
    c.watcher.keep_work.side_effect = lambda step: step(launch_data, time.time())
    projs = await env["realtime_list_t3_projects"](c)
    assert projs["ok"] and projs["projects"][0] == {"project_id": "p1", "name": "demo-research", "path": "/tmp/demo-research"}
    # Verify live MCP realtime_list_t3_threads finds unsettled completed threads across linked machines and matches hyphen/space names.
    env["watch"].linked_environments.return_value = {
        "workstation-pc": {"label": "workstation-pc", "environmentId": "env-1", "status": "reachable", "access": "auto"}}
    bridge.orchestrator_capabilities.return_value = {"providers": [
        {"providerInstanceId": "codex", "models": [{"id": "gpt-6.1-terra"}, {"id": "gpt-6.2-sol"}]},
        {"providerInstanceId": "claudeAgent", "models": [{"id": "claude-sonnet-5-5"}]}]}
    bridge.list_threads.return_value = {
        "threads": [
            {"threadId": "t-done-1", "projectId": "p1", "title": "Research test 1", "status": "completed", "settled": False},
            {"threadId": "t-done-2", "projectId": "p1", "title": "Research test 2", "status": "completed", "settled": False},
        ],
        "nextCursor": None,
    }
    live_rr = await env["realtime_list_t3_threads"](c, project="demo research", machine="workstation")
    assert len(live_rr) == 2 and all(t["status"] == "completed" and t["settled"] is False and t["machine"] == "workstation-pc" for t in live_rr)
    assert ("t3", "workstation-pc", "t-done-1") in c.roster.rows
    # Regression guard: every roster row written by realtime tools must keep full watch.ROSTER_ROW keys (snoozed, scope, id, etc.).
    import watch as real_watch
    row_done = c.roster.rows[("t3", "workstation-pc", "t-done-1")]
    assert set(real_watch.ROSTER_ROW).issubset(row_done.keys()), row_done
    assert real_watch.Roster([row_done]).directory()
    live_rr_q = await env["realtime_list_t3_threads"](c, query="demo research", machine="workstation-pc")
    assert len(live_rr_q) == 2
    # Verify compound spoken query matching ("Acme Portal orchestrator" -> "AcmePortal Orchestrator (6.3)"),
    # default exclusion of subagents and settled threads, and no arbitrary 30-thread cap on top-level threads.
    c._t3_projects.clear()
    bridge.list_projects.return_value = {"projects": [{"id": "p-1", "title": "acmeportal", "workspaceRoot": "/tmp/acmeportal", "deletedAt": None}]}
    bridge.list_threads.return_value = {
        "threads": [
            {"threadId": "t-orch", "projectId": "p-1", "title": "AcmePortal Orchestrator (6.3)", "status": "waiting", "settled": False,
             "pendingBackgroundTasks": [{"kind": "subagent", "description": "Review Worker stack", "childThreadId": "t-sub-1"}]},
            {"threadId": "t-sub-1", "projectId": "p-1", "title": "Child subagent review", "status": "running", "settled": False,
             "parentThreadId": "t-orch", "relationshipToParent": "subagent"},
            {"threadId": "t-old-1", "projectId": "p-1", "title": "Settled PR thread", "status": "completed", "settled": True},
        ],
        "nextCursor": None,
    }
    bridge.search_threads.return_value = {
        "matches": [
            {"threadId": "t-orch", "projectId": "p-1", "title": "AcmePortal Orchestrator (6.3)", "status": "waiting", "settled": False},
            {"threadId": "t-sub-2", "projectId": "p-1", "title": "AcmePortal Orchestrator subagent", "status": "running", "settled": False,
             "parentThreadId": "t-orch", "relationshipToParent": "subagent"},
        ],
    }
    top_only = await env["realtime_list_t3_threads"](c, machine="workstation-pc")
    assert [t["thread_id"] for t in top_only] == ["t-orch"]
    assert top_only[0]["in_flight"] is True and top_only[0]["waiting_on_owner"] is False
    assert top_only[0]["active_subagents"] == [{"thread_id": "t-sub-1", "description": "Review Worker stack"}]
    assert bridge.list_threads.call_args.kwargs.get("include_subagents") is False
    assert bridge.list_threads.call_args.kwargs.get("settled") is False
    orch = await env["realtime_list_t3_threads"](c, query="Acme Portal orchestrator", machine="workstation-pc")
    assert [t["thread_id"] for t in orch] == ["t-orch"]
    with_subs = await env["realtime_list_t3_threads"](c, machine="workstation-pc", include_subagents=True)
    assert {t["thread_id"] for t in with_subs} == {"t-orch", "t-sub-1"}
    with_settled = await env["realtime_list_t3_threads"](c, machine="workstation-pc", include_settled=True)
    assert {t["thread_id"] for t in with_settled} == {"t-orch", "t-old-1"}
    c._t3_projects.clear()
    # Restore demo-research mock for launch/organize assertions below.
    bridge.list_projects.return_value = {"projects": [{"id": "p1", "title": "demo-research", "workspaceRoot": "/tmp/demo-research", "deletedAt": None}]}
    bridge.list_threads.return_value = {
        "threads": [
            {"threadId": "t-done-1", "projectId": "p1", "title": "Research test 1", "status": "completed", "settled": False},
            {"threadId": "t-done-2", "projectId": "p1", "title": "Research test 2", "status": "completed", "settled": False},
        ],
        "nextCursor": None,
    }
    launch = env["realtime_launch_t3_thread"].__get__(c)
    assert (await launch("demo-research", words))["choices"] == ["local", "workstation-pc"]
    launched = await launch("", "Research GPU tuning.", role="research", machine="local")
    audit = launched["_audit"]
    assert audit["project_id"] == "p1" and audit["brief"] == bridge.launch_thread.call_args.kwargs["message"]
    assert audit["modelSelection"] == bridge.launch_thread.call_args.kwargs["model_selection"]
    assert audit["req_key"] == bridge.launch_thread.call_args.kwargs["client_request_id"]
    assert launched["ok"] and launched["thread_id"] == "t-launched" and launched["project"] == "demo-research"
    assert bridge.launch_thread.call_args.kwargs["generate_title"] is True
    assert isinstance(bridge.launch_thread.call_args.kwargs["model_selection"], dict)
    assert ("t3", "local", "t-launched") in c.roster.rows and c.roster.rows[("t3", "local", "t-launched")]["settled"] is False
    c.watcher.add.assert_called_once()
    assert launch_data["entries"][0]["thread"] == "t-launched"
    assert "Decision needed:" in audit["brief"] and "relay.py tell" in audit["brief"]
    assert (await env["realtime_get_model_roster"](c, role="research"))["modelSelection"] == audit["modelSelection"]
    bridge.orchestrator_capabilities.assert_called_once()
    success = bridge.launch_thread.return_value
    bridge.launch_thread.reset_mock()
    bridge.launch_thread.side_effect = [{"ok": False, "error": "runtime_mode_escalation_denied"},
                                        {"ok": False, "error": "model_not_found"}, success]
    retry = await launch("demo-research", words, role="research", machine="workstation-pc")
    attempts = [call.kwargs for call in bridge.launch_thread.call_args_list]
    assert len({a["client_request_id"] for a in attempts}) == 3
    assert attempts[0]["runtime_mode"] == "auto" and attempts[1]["runtime_mode"] == "approval-required"
    assert attempts[2]["model_selection"] == retry["_audit"]["fallbacks"][0] and "approval" in retry["notice"]
    assert bridge.orchestrator_capabilities.call_args.kwargs["environment_id"] == "env-1"
    # Explicit model rejection must NOT substitute or launch an alternate fallback model.
    bridge.launch_thread.reset_mock()
    bridge.launch_thread.side_effect = [{"ok": False, "error": "model_not_found"}]
    rejected_explicit = await launch("demo-research", words, model="sol", machine="local")
    assert not rejected_explicit["ok"] and "model_not_found" in rejected_explicit["error"]
    assert bridge.launch_thread.call_count == 1
    bridge.launch_thread.reset_mock()
    bridge.launch_thread.side_effect = t3_bridge.McpHttpError("Timeout", uncertain=True)
    assert (await launch("demo-research", words, machine="workstation-pc", role="research"))["uncertain"]
    assert bridge.launch_thread.call_count == 1 and bridge.launch_thread.call_args.kwargs["runtime_mode"] == "approval-required"
    c._upsert_roster_row("local", "standing", title="demo-research", project="demo-research", status="idle")
    bridge.read_thread.return_value = {"ok": True, "title": "demo-research", "settled": False, "pending_requests": 1,
                                       "thread": {"projectId": "p1", "threadId": "standing", "settled": False,
                                                  "pendingRequestCount": 1}}
    assert not (await launch("demo-research", words, machine="local"))["ok"]
    bridge.send_thread.assert_not_called()
    bridge.read_thread.return_value["pending_requests"] = 0
    bridge.read_thread.return_value["thread"]["pendingRequestCount"] = 0
    bridge.read_thread.return_value["thread"]["projectId"] = "other"
    assert not (await launch("demo-research", words, machine="local"))["ok"]
    bridge.read_thread.return_value["thread"]["projectId"] = "p1"
    bridge.send_thread.return_value = {"ok": True, "delivery": "steered"}
    redirected = await launch("demo-research", words, machine="local")
    assert redirected["redirected"] and redirected["ok"] and redirected["_audit"]["reasons"]
    assert bridge.launch_thread.call_count == 1 and "New work" not in bridge.send_thread.call_args.args[1]
    assert (await env["realtime_launch_t3_thread"](c, "demo-research", "Merge and deploy to main."))["use_handoff"]
    assert not (await env["realtime_launch_t3_thread"](c, "demo-research", "Test", role="nonexistent_model_xyz", machine="local"))["ok"]
    settled = await env["realtime_organize_t3_thread"](c, "t-launched", "settle")
    assert settled["ok"] and c.roster.rows[("t3", "local", "t-launched")]["settled"] is True
    c.watcher.note_settled.assert_called_once_with("local", "t-launched")
    # Verify bulk realtime_organize_t3_threads settles multiple threads in parallel by project or explicit thread_ids.
    c.realtime_list_t3_threads = lambda **kw: env["realtime_list_t3_threads"](c, **kw)
    c.watcher.note_settled.reset_mock()
    bulk = await env["realtime_organize_t3_threads"](c, "settle", project="demo research", machine="workstation")
    assert bulk["ok"] and bulk["matched"] == 2 and bulk["succeeded"] == 2 and bulk["failed"] == 0
    assert c.roster.rows[("t3", "workstation-pc", "t-done-1")]["settled"] is True
    assert c.roster.rows[("t3", "workstation-pc", "t-done-2")]["settled"] is True
    assert c.watcher.note_settled.call_count == 2
    assert not (await env["realtime_organize_t3_threads"](c, "settle"))["ok"]
    renamed = await env["realtime_update_t3_thread"](c, "t-launched", "GPU Research")
    assert renamed["ok"] and c.roster.rows[("t3", "local", "t-launched")]["title"] == "GPU Research"
    interrupted = await env["realtime_interrupt_t3_thread"](c, "t-launched")
    assert interrupted["ok"]
    pending = await env["realtime_t3_pending_request"](c, action="list", thread_id="t-launched")
    assert pending["ok"] and pending["requestIds"] == ["q-1"]
    bridge.interrupt_thread.side_effect = bridge.pending_request.side_effect = t3_bridge.McpHttpError("Timeout", uncertain=True)
    for response in (await env["realtime_interrupt_t3_thread"](c, "t-launched"),
                     await env["realtime_t3_pending_request"](c, "respond", "t-launched", request_id="q-1")):
        assert response["uncertain"] and not response.get("use_handoff") and response["_audit"]["req_key"]
    c._t3_mcp_bridge.return_value = None


async def _check():
    desk.refuse_real_state()
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading
    import time
    import recall
    from unittest.mock import AsyncMock, Mock, patch

    requests, replies, speech, thoughts, dispatched, events = [], [], [], [], [], []
    props_ctx = [196608]
    health_ok = [True]
    ready = asyncio.Event()
    heard, hold, summarizing, resume = threading.Event(), threading.Event(), threading.Event(), threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/props":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"default_generation_settings": {"n_ctx": props_ctx[0]}}).encode())
                return
            if self.path == "/health":
                self.send_response(200 if health_ok[0] else 503)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"status":"ok"}' if health_ok[0] else b'{"status":"loading"}')
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self):
            assert self.path == "/v1/chat/completions" and self.headers.get("Authorization") == "Bearer test"
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(request)
            if not request.get("stream") and request.get("max_tokens") == 1:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({
                    "choices": [{"message": {"content": "."}}],
                    "timings": {"cache_n": 21500, "prompt_n": 1},
                }).encode())
                return
            reply = replies.pop(0)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream" if isinstance(reply, list) else "application/json")
            if not request["stream"]:
                assert self.headers["Connection"] == "close"
                choice = {"message": reply, "finish_reason": reply.pop("finish_reason", "stop")}
                body = json.dumps({"choices": [choice]}).encode()
                self.send_header("Connection", "close")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                summarizing.set()
                assert resume.wait(0.8)
                self.wfile.write(body)
                return
            self.end_headers()
            if reply == "stall":
                time.sleep(0.6)
                return
            if isinstance(reply, list):
                for delta in reply:
                    if delta == "wait":
                        assert heard.wait(0.8)
                        continue
                    if delta == "hold":
                        hold.wait(0.8)
                        continue
                    if delta == "disconnect":
                        return
                    event = {"choices": [{"delta": delta}]}
                    self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
                self.wfile.write(
                    b'data: {"choices":[],"usage":{"prompt_tokens":198000},'
                    b'"timings":{"cache_n":195000,"prompt_n":3000,"prompt_ms":42.5,"predicted_per_second":315.4}}\n\n'
                    b'data: [DONE]\n\n')
                return
            self.wfile.write(json.dumps({"choices": [{"message": reply}]}).encode())

    def call(name, **args):
        return {"id": uuid4().hex, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}

    async def dispatch(instruction, **kwargs):
        dispatched.append((instruction, kwargs["handoff_id"]))
        await ready.wait()
        return {"ok": True, "summary": "Checks passed."}

    with patch.dict(os.environ, {}, clear=True):
        config = config_from_env_and_settings(saved={})
        assert not config["enabled"] and config["url"] == DEFAULT_URL
        assert not config_from_env_and_settings(saved={"realtime_front": "true"})["enabled"]
        assert config_from_env_and_settings(saved={"realtime_front": "on"})["enabled"]
        assert (config["max_tokens"], config["compact_tokens"], config["first_token_timeout"],
                config["reasoning_budget"]) == (4096, DEFAULT_COMPACT_TOKENS, 8.0, 512)
        assert config["enabled"] is False and config["audio_input"] is True
        assert config_from_env_and_settings(saved={"realtime_audio_input": "off"})["audio_input"] is False
        assert settings.valid({"realtime_audio_input": "off"}) == {"realtime_audio_input": "off"}
        assert not settings.valid({"realtime_audio_input": "maybe"})
        saved = {"realtime_compact_tokens": 198000, "realtime_first_token_timeout": 1.5, "realtime_reasoning_budget": 384}
        assert settings.valid(saved) == saved and config_from_env_and_settings(saved=saved)["compact_tokens"] == 198000
        assert settings.valid({"realtime_reasoning_budget": -1}) == {"realtime_reasoning_budget": -1}
        assert settings.valid({"realtime_reasoning_budget": 0}) == {"realtime_reasoning_budget": 0}
        for value in (True, 0, 240001, float("inf"), float("nan")):
            assert not settings.valid(dict.fromkeys(("realtime_compact_tokens", "realtime_first_token_timeout"), value))
        for value in (True, -2, 32, 4097, float("inf"), float("nan")):
            assert not settings.valid({"realtime_reasoning_budget": value})
        os.environ.update(ROOK_REALTIME_COMPACT_TOKENS="300000", ROOK_REALTIME_FIRST_TOKEN_TIMEOUT="0.1",
                          ROOK_REALTIME_REASONING_BUDGET="-1")
        tuned = config_from_env_and_settings(saved=saved)
        assert tuned["compact_tokens"] == 240000 and tuned["first_token_timeout"] == 0.5 and tuned["reasoning_budget"] == -1
    # Verify House Style, personality.md weaving, medium-voice senses, skills, and live personality hot-reload.
    pers_path = Path(PERSONALITY)
    pers_path.parent.mkdir(parents=True, exist_ok=True)
    pers_path.write_text("Keep replies crisp and warm with a dry sense of humor.\n")
    owner_skill = Path(OWNER_SKILLS) / "coffee" / "SKILL.md"
    owner_skill.parent.mkdir(parents=True, exist_ok=True)
    owner_skill.write_text("---\nname: coffee\ndescription: \"Brew notes for ⟦owner⟧.\"\n---\n# Coffee\n")
    for name, file in _context_files().items():
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(f"Sample {name}. Full context preserved.")
    prompt = build_system_prompt(saved={"voice_engine": "medium", "medium_voice_url": "http://127.0.0.1:8090",
                                        "owner_name": "Tester", "owner_pronouns": "they"})
    assert "# How you talk and write" in prompt
    assert "--- Personality notes ---\nKeep replies crisp and warm" in prompt
    assert prompt.index("## The voice") < prompt.index("--- Personality notes ---") < prompt.index("## Before and after")
    assert "lie've" in prompt and "- rook:rook:" in prompt and "- coffee: Brew notes for Tester." in prompt
    assert "## One unified Rook" in prompt and "Full context preserved." in prompt
    assert "## Your proactive side" in prompt
    assert "one or two quick searches" in prompt and "full request verbatim" in prompt
    audit = (ROOT / "prompts/realtime-audit.md").read_text()
    assert "Shadow audit" in audit and "Silent action-only handoff" in audit and not re.search("[—–;]", audit)
    assert "already started work or file edits" in audit and "move the work to the right thread" in audit
    assert "merges to main" in audit and "production deploys" in audit and "data deletion" in audit
    assert "Never use em dashes" in prompt and "## Completion updates" in prompt
    assert "already running live in realtime mode" in prompt
    assert "Never repeat or restate an explanation you just spoke in the previous turn." in prompt
    assert "Never guess or invent a machine name" in prompt
    assert "T3 roster." in prompt and "get_model_roster" in prompt
    assert "## Live T3 model table" not in prompt and "--- Live model table ---" not in prompt
    assert "## Model preferences" not in prompt
    assert all(ch not in (ROOT / FRONT_PROMPT_FILE).read_text() for ch in ("—", "–", ";"))
    assert "Silent action-only handoff" in backend_silent_prefix()
    assert all(f"Sample {name}." in prompt for name in _context_files())
    assert "Sample memory." not in build_system_prompt(saved={"memory": "off"})
    # Verify combined 25-turn timestamped restart seed (voice + main Rook, no fake receipt poisoning).
    now = 1797446400.0
    for i in range(15):
        record_realtime_turn(f"Voice Q {i}", f"Voice A {i}", at=now - 3000 + i * 60, tools=["list_t3_threads"])
    voice_rows = load_realtime_turns(limit=25)
    assert len(voice_rows) == 15 and voice_rows[-1]["user"] == "Voice Q 14"
    main_rows = [{"at": now - 2970 + i * 60, "origin": "main", "user": f"Main Q {i}",
                  "assistant": f"Architect has it.\n\n**Sent to [Architect: rook](x) (delivery: started).**",
                  "tools": ["mcp__t3__t3_thread_send"]} for i in range(15)]
    seed_history = build_seed_history(voice_rows + main_rows, limit=25, now=now)
    assert len(seed_history) == 2 and seed_history[0]["role"] == "user" and seed_history[1]["role"] == "assistant"
    assert "last 25 turns" in seed_history[0]["content"]
    assert "Realtime mode is already active right now." in seed_history[0]["content"]
    assert "Voice Q 14" in seed_history[0]["content"] and "Main Q 14" in seed_history[0]["content"]
    assert "delivery: started" not in seed_history[0]["content"] and "**Sent" not in seed_history[0]["content"]

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        config.update(url=f"http://127.0.0.1:{server.server_port}/v1", api_key="test", timeout=1)
        target = {"thread_id": "test", "machine": "local"}
        directory = Mock(return_value=[{**target, "title": "Build", "status": "idle"}])
        read = AsyncMock(return_value={"ok": True, "messages": [], "pending_requests": 0})
        send = AsyncMock(return_value={"ok": True, "delivery": "started", "title": "Build"})
        seed = [{"role": "user", "content": "Earlier?"}, {"role": "assistant", "content": "Earlier."}]
        media, timer, link = [Mock(return_value={"ok": True}) for _ in range(3)]
        presence, voice, dark = [AsyncMock(return_value={"ok": True}) for _ in range(3)]
        front = RealtimeFront(config, dispatch_backend=dispatch, on_thought=thoughts.append,
                              t3_list_cb=directory, t3_read_cb=read, t3_send_cb=send,
                              initial_turns=seed, media_cb=media, timer_manage_cb=timer, open_url_cb=link,
                              presence_cb=presence, voice_setting_cb=voice, dark_cb=dark,
                              timers_cb=lambda: [{"label": "Tea", "due_in_seconds": 4}],
                              personality_upgrade=lambda text: text + " Updated.",
                              on_event=lambda name, **kw: events.append((name, kw)),
                              on_speak=lambda text, **kw: speech.append((text, kw)) or "voice")
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        try:
            replies.append({"reasoning_content": "First", "content": "<think>Second</think>Hello."})
            result = await front.handle_turn("Hi", source="typed")
            assert result["spoken"] == speech[-1][0] == "Hello." and thoughts == ["First\nSecond"]
            assert "Keep replies crisp and warm" in requests[-1]["messages"][0]["content"]
            assert split_think("Okay.<think>hidden") == ("hidden", "Okay.")
            assert clean_spoken("**Handed to main Rook.** Check `rook` and [docs](https://example.com).") == (
                "Handed to main Rook. Check rook and docs.")

            pers_path.write_text("Be extra playful and upbeat today.\n")
            replies.append({"content": "Playful mode on."})
            await front.handle_turn("Check tone", source="typed")
            assert requests[0]["messages"][1:3] == seed
            assert requests[-1]["messages"][0] == requests[0]["messages"][0]
            assert "today. Updated." in requests[-1]["messages"][-1]["content"]

            wav = pcm_float32_to_wav_bytes([-2, 0.0, 2])
            with wave.open(io.BytesIO(wav)) as audio:
                assert audio.getparams()[:4] == (1, 2, 16000, 3)
                assert audio.readframes(3) == b"\x00\x80\x00\x00\xff\x7f"
            replies.append({"content": "Yes."})
            await front.handle_turn("Can you hear me?", audio_wav=wav)
            encoded = base64.b64encode(wav).decode()
            assert requests[-1]["messages"][-1]["content"] == [
                {"type": "input_audio", "input_audio": {"format": "wav", "data": encoded}}]
            assert encoded not in json.dumps(front.history) and front.history[-2]["content"] == "Can you hear me?"

            replies.extend([{"tool_calls": [call("get_local_time"), call("list_active_work")]}, {"content": "No work."}])
            with patch.object(work, "_load", return_value=(work.empty(), False)):
                result = await front.handle_turn("Time and work?")
            assert result["tools"] == ["get_local_time", "list_active_work"] and not dispatched
            assert requests[-1]["messages"][-1]["content"] == "[]" and encoded not in json.dumps(requests[-1])

            replies.extend([{"content": "<tool_call><function=get_setting><parameter=key>voice</parameter>"
                                        "</function></tool_call>"}, {"content": "The default voice."}])
            with patch.object(settings, "read_settings", return_value=({"voice": "default", "token": "private"}, {})):
                result = await front.handle_turn("Which voice?")
            assert result["tools"] == ["get_setting"] and not dispatched
            assert json.loads(requests[-1]["messages"][-1]["content"]) == {"voice": "default"}

            replies.extend([{"tool_calls": [call("list_t3_threads", query="Build"), call("read_t3_thread", **target, limit=99),
                                            call("list_mailbox"), call("list_timers")]}, {"content": "Tea is due."}])
            item = {"id": "mb-1234", "summary": "Review mb-1234.", "created": 17}
            job = Mock(wish="Every hour", state="running")
            job.name = "hourly"
            with (patch.object(mailbox, "items", return_value=[item]),
                  patch.object(mailbox, "focus_get", return_value={"topic": "Build"}),
                  patch.object(jobs, "jobs", return_value=[job])):
                await front.handle_turn("Check the build, mail and timers.")
            directory.assert_called_once_with(query="Build", machine="")
            read.assert_awaited_once_with(**target, limit=99)
            rows, detail, mail, timers = [json.loads(m["content"]) for m in requests[-1]["messages"][-4:]]
            assert rows == directory.return_value and detail == read.return_value
            assert "mb-" not in json.dumps(mail) and mail["items"][0]["waiting_since"] == 17
            assert mail["focus"]["topic"] == "Build" and timers["timers"][0]["label"] == "Tea"
            assert timers["jobs"] == [{"name": "hourly", "schedule": "Every hour", "enabled": True}]

            async def tool(name, **args):
                return await front._call(name, args, [], False)

            with patch.object(recall, "search", return_value="x" * 3000) as search:
                assert await tool("recall_memory", query="prior") == "x" * 3000
                search.assert_called_once_with("prior")
            with patch.object(recall, "notes_dir", return_value=pers_path.parent):
                assert "extra «playful» and upbeat" in await tool("recall_memory", query="playful")
                assert await tool("recall_memory", note="personality.md") == pers_path.read_text()
                for bad in ("../secret.md", "/secret.md", "settings.json"):
                    assert "error" in await tool("recall_memory", note=bad)
                if not desk.IS_WINDOWS:
                    (pers_path.parent / "escape.md").symlink_to(_context_files()["memory"])
                    assert "error" in await tool("recall_memory", note="escape.md")
            assert "error" in await tool("open_url", url="file:///secret")
            assert "error" in await tool("open_url", url="https:///missing")
            assert "error" in await tool("set_voice_setting", key="agent", value="test")
            assert "error" in await tool("media_control", action="unknown")
            assert "error" in await tool("set_presence_mode", mode="other")
            assert "error" in await tool("set_dark_mode", enabled="false")
            url = "https://example.org/"
            replies.extend([{"tool_calls": [call("media_control", action="pause"), call("manage_timer", action="set",
                            seconds=60, label="Tea"), call("open_url", url=url), call("set_presence_mode", mode="peek"),
                            call("set_voice_setting", key="voice_volume", value=0.5),
                            call("set_dark_mode", enabled=True, duration_minutes=10)]}, {"content": "Done."}])
            await front.handle_turn("Pause and adjust the desktop.")
            ctx = media.call_args.kwargs["turn_context"]
            assert ctx.raw_text == "Pause and adjust the desktop."
            media.assert_called_once_with("pause", "", turn_context=ctx)
            timer.assert_called_once_with("set", 60, "Tea", "", turn_context=ctx)
            link.assert_called_once_with(url, turn_context=ctx)
            presence.assert_awaited_once_with("peek", turn_context=ctx)
            voice.assert_awaited_once_with("voice_volume", 0.5, turn_context=ctx)
            dark.assert_awaited_once_with(True, 10, turn_context=ctx)
            assert len(front._backend_digest) >= 12
            digest = front.drain_backend_digest()
            assert all(item in digest for item in ("Pause and adjust", "Done.", "manage_timer", "Tea", "media_control"))
            assert not front.drain_backend_digest()

            words = "Check the build exactly once."
            direct = call("send_to_t3_thread", **target, verbatim_words=words)
            # Verified deterministic local receipt: 1 LLM round, zero wasted second round.
            replies.append({"tool_calls": [direct]})
            result = await front.handle_turn(words)
            ctx = send.await_args.kwargs["turn_context"]
            assert ctx.raw_text == words and ctx.source == "spoken"
            send.assert_awaited_once_with(**target, verbatim_words=words, brief_summary="", new_work_name="",
                                          turn_context=ctx)
            assert not dispatched and result["tools"] == ["send_to_t3_thread"]
            assert result["telemetry"]["rounds"] == 1 and speech[-1][0] == "I sent that to Build."
            other = call("send_to_t3_thread", thread_id="art", machine="local", verbatim_words=words)
            launch = call("launch_t3_thread", project="Rook", verbatim_words=words)
            front.t3_launch_cb = AsyncMock(return_value={"ok": True, "project": "Rook", "thread_id": "new"})
            confirmed = send.return_value
            audited = []
            front.audit_cb = lambda ctx, items: audited.append((ctx.raw_text, items[-1]["tool"]))
            for calls, expected in (([direct, other], "I sent that to Build and Designer."),
                                    ([direct, launch], "I sent that to Build. I started a new thread in Rook."),
                                    ([launch], "I started a new thread in Rook.")):
                send.side_effect = [confirmed, {"ok": True, "title": "Designer"}]
                replies.append({"tool_calls": calls})
                result = await front.handle_turn(words)
                assert result["telemetry"]["rounds"] == 1 and result["spoken"] == expected, result
            assert len(audited) == 5 and audited[-1] == (words, "launch_t3_thread")
            duplicate = call("send_to_t3_thread", **target, verbatim_words="  " + words.upper())
            for second, failure in ((other, {"ok": False, "error": "No thread."}),
                                    (other, {"ok": False, "uncertain": True, "error": "Timeout."}),
                                    (duplicate, {"error": "Duplicate dispatch in this turn."})):
                before = len(audited)
                send.side_effect = [confirmed, failure]
                explanation = "I sent the first request. I could not confirm the second."
                replies.extend([{"tool_calls": [direct, second]}, {"content": explanation}])
                result = await front.handle_turn(words)
                assert result["telemetry"]["rounds"] == 2 and result["spoken"] == explanation
                assert [json.loads(m["content"]) for m in requests[-1]["messages"][-2:]] == [confirmed, failure]
                assert len(audited) == before + 1 + bool(failure.get("uncertain"))
            send.side_effect = None
            # Uncertain send timeout must NOT escalate to handoff_to_rook (zero auto-resend).
            send.return_value = {"ok": False, "uncertain": True, "title": "Build", "error": "Timed out."}
            replies.extend([{"tool_calls": [direct]}, {"content": "I could not confirm delivery to Build yet."}])
            r_uncertain = await front.handle_turn(words)
            assert not dispatched and r_uncertain["tools"] == ["send_to_t3_thread"]
            assert "confirm delivery" in speech[-1][0]
            send.return_value = {"ok": False, "use_handoff": True, "reason": "Busy."}
            replies.extend([{"tool_calls": [direct]}, {"content": "Working on that now."}, {"content": "PASS"}])
            result = await front.handle_turn(words)
            assert result["tools"] == ["send_to_t3_thread", "handoff_to_rook"]
            assert result["telemetry"]["rounds"] == 2 and speech[-1][0] == "Working on that now."
            ready.set()
            await asyncio.gather(*front.active_handoffs)
            assert dispatched == [(words, result["handoffs"][0])]

            assert len(audited) == 10
            front.audit_cb = None
            ready.clear()
            send.return_value = confirmed
            hand = call("handoff_to_rook", instruction="Run checks.")
            replies.extend([{"tool_calls": [hand, direct]}, {"content": "PASS"}])
            result = await front.handle_turn(words)
            assert result["telemetry"]["rounds"] == 1 and "Build" in result["spoken"] and len(result["handoffs"]) == 1
            ready.set()
            await asyncio.gather(*front.active_handoffs)
            ready.clear()
            replies.extend([{"tool_calls": [hand, hand]}, {"content": "One request is running."}, {"content": "PASS"}])
            result = await front.handle_turn(words)
            assert result["telemetry"]["rounds"] == 2 and len(result["handoffs"]) == 1
            ready.set()
            await asyncio.gather(*front.active_handoffs)
            for update in ("<think>Done</think>Checks passed.", " PASS. "):
                ready.clear()
                replies.extend([{"tool_calls": [call("handoff_to_rook", instruction="Run checks.")]},
                                {"content": update}])
                result = await asyncio.wait_for(front.handle_turn("Check it."), 1)
                await asyncio.sleep(0)
                assert result["telemetry"]["rounds"] == 1 and speech[-1][0] == "Working on that now."
                assert dispatched[-1] == ("Run checks.", result["handoffs"][0])
                receipt = json.loads(front.history[-2]["content"])
                assert receipt == {"accepted": True, "handoff_id": result["handoffs"][0], "status": "running_silently"}
                count = len(speech)
                ready.set()
                await asyncio.gather(*front.active_handoffs)
                assert requests[-1]["tools"] == TOOLS
                assert "Checks passed." in requests[-1]["messages"][-1]["content"]
                assert speech[count:] == ([] if is_pass(update) else [
                    ("Checks passed.", {"details": "Checks passed.", "answer": True})])
            replies.extend([{"tool_calls": [call("open_url", url=url)]}, {"content": "PASS"}])
            await front._turn("Completion update", details="Done.")
            assert json.loads(requests[-1]["messages"][-1]["content"]) == {
                "error": "Action tools are disabled during completion follow-ups."}
            link.assert_called_once()
            count = len(requests)
            result = await front.deliver_rook_update(spoken="Timer ended.", details="Tea timer ended.", source="timer")
            assert len(requests) == count and result == {"ok": True, "spoken": "Timer ended.", "verbatim": True}
            assert speech[-1] == ("Timer ended.", {"details": "Tea timer ended.", "answer": True})
            assert front.history[-2:] == [{"role": "user", "content": "[Update from main Rook (timer)]\nTea timer ended."},
                                          {"role": "assistant", "content": "Timer ended."}]
            assert len(front.history) > 25 and front.history[1:3] == seed
            front.playback_finished("voice", True)

            chunks = []

            def chunk(sentence, *, first, answer):
                chunks.append((sentence, first, answer))
                heard.set()
                return len(chunks)

            front.on_speak_chunk = chunk
            config["compact_tokens"] = 240000
            replies.append([{"reasoning_content": "Private."}, {"content": "<thi"}, {"content": "nk>Hidden. "},
                            {"content": "</think>Try e.g. tea. "}, "wait", {"content": "Ready?"}])
            result = await front.handle_turn("Which timer?")
            assert chunks == [("Try e.g. tea.", True, True), ("Ready?", False, True)]
            assert result["audible"] == []
            front.playback_finished(1, True)
            front.playback_finished(2, False)
            assert result["audible"] == ["Try e.g. tea."]
            assert result["thought"] == "Private.\nHidden." and front.last_prompt_tokens == 198000
            assert requests[-1]["stream_options"] == {"include_usage": True}
            assert requests[-1]["messages"][-2]["content"] == "Timer ended."

            listening = [True]
            statuses = []
            front.can_speak_cb = lambda: not listening[0]
            front.on_status = lambda state, activity="": statuses.append((state, activity))
            prior_speech = len(speech)
            deferred = await front.deliver_rook_update(spoken="**Build done.**", details="Build done.", source="watch")
            assert deferred["deferred"] and len(speech) == prior_speech
            listening[0] = False
            flushed = await front.flush_deferred_updates()
            assert len(flushed) == 1 and speech[-1][0] == "Build done."
            front.playback_finished("voice", True)
            listening[0] = True
            await front.deliver_rook_update(spoken="Second notice.", details="Second notice.", source="watch")
            listening[0] = False
            replies.append({"content": "All caught up."})
            await front.handle_turn("What happened?", source="typed")
            assert "Second notice." not in requests[-1]["messages"][-1]["content"]
            await asyncio.gather(*front.active_handoffs)
            assert speech[-1][0] == "Second notice."
            front.playback_finished("voice", True)
            assert ("thinking", "") in statuses
            front.can_speak_cb = None
            front.on_status = None
            replies.extend([[{"tool_calls": [{"index": 0, "id": "test", "function": {"name": "get_set",
                              "arguments": '{"key":'}}]}, {"tool_calls": [{"index": 0, "function": {
                                  "name": "ting", "arguments": '"voice"}'}}]}], [{"content": "PASS."}]])
            assert (await front.handle_turn("Voice?"))["tools"] == ["get_setting"] and len(chunks) == 2
            replies.append([{"content": "I heard you. "}, "disconnect"])
            result = await front.handle_turn("Hello?")
            assert result["ok"] and result["spoken"] == "I heard you." and len(chunks) == 3

            heard.clear()
            hold.clear()
            replies.append([{"content": "First sentence. "}, "hold", {"content": "Should not speak."}])
            task = asyncio.create_task(front.handle_turn("Tell me a story."))
            assert await asyncio.to_thread(heard.wait, 0.8)
            front.interrupt()
            hold.set()
            interrupted = await task
            assert interrupted.get("interrupted") and not any("Should not speak." in c[0] for c in chunks)
            config["first_token_timeout"] = 0.15
            replies.append("stall")
            started = time.monotonic()
            result = await front.handle_turn("Slow")
            assert not result["ok"] and result["fallback"] and time.monotonic() - started < 0.5
            config["first_token_timeout"] = 3.0

            config["compact_tokens"] = 150000
            replies.extend([[{"content": "Sure."}], {"content": "We discussed tea."}])
            await front.handle_turn("Remember this.")
            assert await asyncio.to_thread(summarizing.wait, 0.5)
            assert not requests[-1]["stream"] and requests[-1]["messages"][0] == requests[0]["messages"][0]
            assert requests[-1].items() >= dict(tools=front.tools, tool_choice="none", max_tokens=1024,
                                               temperature=0.2, reasoning_budget_tokens=0,
                                               chat_template_kwargs={"enable_thinking": False}).items()
            tail_start = len(requests[-1]["messages"]) - 1
            tail = front.history[tail_start:]
            assert len(tail) >= 6 and tail[0]["role"] == "user"
            await front.deliver_rook_update(spoken="Another update.")
            front.playback_finished("voice", True)
            resume.set()
            await front._compact_task
            assert front.last_prompt_tokens == 0 and "today. Updated." in front.history[0]["content"]
            assert front.history[1:3] == [{"role": "user", "content": "[Compacted earlier conversation]\nWe discussed tea."},
                                          {"role": "assistant", "content": "Understood."}]
            assert front.history[3:-2] == tail and front.history[-1]["content"] == "Another update."
            assert len([m for m in front.history if m["role"] == "system"]) == 1

            # One large tool turn must fit in the summary even when there is no older turn.
            large = RealtimeFront(dict(config, compact_tokens=1000), dispatch_backend=dispatch, on_speak=Mock(),
                                  on_event=lambda name, **kw: events.append((name, kw)))
            large.history.extend([{"role": "user", "content": "Find it."},
                                  {"role": "assistant", "tool_calls": [call("recall_memory")]},
                                  {"role": "tool", "content": "data" * 1200},
                                  {"role": "assistant", "content": "Found it."}])
            large.last_prompt_tokens = 1500
            original = large.history.copy()
            for invalid in ({"content": "Partial.", "finish_reason": "length"}, {"content": ""},
                            {"content": "<tool_call>bad</tool_call>"}, {"tool_calls": [call("recall_memory")]}):
                large._compact_retry_at = 0
                replies.append(invalid)
                large._maybe_schedule_compaction()
                failed = large._compact_task
                await failed
                event, fields = events[-1]
                assert event == "realtime_compact" and not fields["ok"] and fields["reason"] and fields["error"]
                assert fields["tail_start"] == len(original) and fields["tail_tokens"] == 0
                large._maybe_schedule_compaction()
                assert large.history == original and large._compact_task is failed
            large._compact_retry_at = 0
            large.config["warm_prefix"] = True
            replies.append({"content": "The search succeeded."})
            large._maybe_schedule_compaction()
            await large._compact_task
            await large._warm_task
            assert requests[-2]["messages"][:-1] == original and requests[-1]["max_tokens"] == 1
            assert len(large.history) == 3 and "The search succeeded." in large.history[1]["content"]
            large.config["warm_prefix"] = False
            large.last_prompt_tokens = 1500
            summarizing.clear()
            resume.clear()
            replies.extend([{"content": "Stale summary."}, {"content": "Ready."}])
            large._maybe_schedule_compaction()
            assert await asyncio.to_thread(summarizing.wait, 0.5)
            assert (await large.handle_turn("Are you there?"))["spoken"] == "Ready."
            await asyncio.wait_for(large._compact_task, 0.5)
            resume.set()
            assert events[-1][1]["reason"] == "interrupted" and large.history[-1]["content"] == "Ready."
            await large.close()

            # Verify read_clipboard text direct + image auto-escalation, and fake-send guard (retry + fallback).
            clip_state = [{"ok": True, "kind": "text", "text": "hello clipboard"}]
            front.clipboard_cb = lambda: clip_state[0]
            replies.extend([{"tool_calls": [call("read_clipboard")]}, {"content": "Your clipboard says hello clipboard."}])
            r_clip = await front.handle_turn("What is on my clipboard?", source="typed")
            assert r_clip["ok"] and r_clip["tools"] == ["read_clipboard"]
            clip_state[0] = {"ok": True, "kind": "image", "use_handoff": True, "image_bytes": b"PNGDATA",
                             "reason": "Clipboard holds an image."}
            dispatched_extra = []
            orig_dispatch = front.dispatch_backend

            async def track_dispatch(instruction, **kw):
                dispatched_extra.append((instruction, kw))
                return await orig_dispatch(instruction, **kw)

            front.dispatch_backend = track_dispatch
            ready.set()
            replies.extend([{"tool_calls": [call("read_clipboard")]}, {"content": "PASS"}])
            r_img = await front.handle_turn("Look at what I copied.", source="typed")
            await asyncio.gather(*list(front.active_handoffs), return_exceptions=True)
            assert r_img["ok"] and r_img["telemetry"]["rounds"] == 1 and "handoff_to_rook" in r_img["tools"]
            assert dispatched_extra and dispatched_extra[-1][1].get("extra_shots") == (b"PNGDATA",)
            front.dispatch_backend = orig_dispatch

            ready.clear()
            replies.append({"tool_calls": [call("handoff_to_rook", instruction="Check again.")]})
            await front.handle_turn("Check again.")
            assert front.active_handoffs and not replies
            assert all(request["tools"] == TOOLS for request in requests)
            # Phase 0 & 1 checks: /props, /health probe, context_note-before-audio order, warm_prefix, journal delta.
            props_ok = probe_server_props(config)
            assert props_ok["ok"] and props_ok["n_ctx"] == 196608 and not props_ok["warn"]
            props_ctx[0] = 98304
            props_warn = probe_server_props(config)
            assert props_warn["ok"] and props_warn["n_ctx"] == 98304 and props_warn["warn"]
            assert config["compact_tokens"] == 150000
            h_res = await front.schedule_health_probe(timeout=0.3)
            assert h_res["ok"] and front.server_healthy is True
            health_ok[0] = False
            h_down = await front.schedule_health_probe(timeout=0.3)
            assert not h_down["ok"] and front.server_healthy is False
            health_ok[0] = True
            committed_seqs = []
            front.drain_main_delta_cb = lambda: ("[Main delta] Build green.", 42)
            front.commit_main_delta_cb = committed_seqs.append
            replies.append([{"reasoning_content": "Hmm.\nEnough thinking. Call the tool or answer concisely now.\n",
                             "content": "Measured."}])
            replies.append({"content": "Earlier telemetry."})
            r_tel = await front.handle_turn("Measure me.", audio_wav=wav, context_note="Time: noon.")
            # Verify context_note text precedes input_audio for prefix alignment.
            audio_parts = requests[-1]["messages"][-1]["content"]
            assert isinstance(audio_parts, list) and audio_parts[0]["type"] == "text" and audio_parts[1]["type"] == "input_audio"
            assert "[Main delta] Build green." in audio_parts[0]["text"] and committed_seqs == [42]
            front.drain_main_delta_cb = None
            front.commit_main_delta_cb = None
            tel = r_tel["telemetry"]
            assert tel["rounds"] == 1 and tel["budget_hits"] == 1 and tel["cache_n"] == 195000
            assert tel["prompt_n"] == 3000 and tel["prompt_ms"] == 42.5 and tel["tok_per_s"] == 315.4
            assert any(name == "realtime_compact" and kw.get("ok") for name, kw in events)
            if front._compact_task and not front._compact_task.done():
                config["warm_prefix"] = True
                assert front.schedule_warm() is None  # Never competes with active compaction.
                resume.set()
                await front._compact_task
            config["warm_prefix"] = True
            warm_task = front.schedule_warm()
            assert warm_task is not None
            await warm_task
            assert any(name == "realtime_warm" and kw.get("ok") and kw.get("cache_n") == 21500 for name, kw in events)
            config["warm_prefix"] = False
            # Phase 2 glue check: look_at_screen (direct + escalation) and active plugin front_tools dispatch.
            plugin_calls = []
            vision_calls = []
            front_ext = RealtimeFront(
                config, dispatch_backend=dispatch, on_speak=lambda text, **kw: speech.append((text, kw)),
                vision_cb=lambda question, target="focused": (
                    vision_calls.append((question, target))
                    or ({"ok": True, "answer": "Green check on DP-1."} if target != "offline"
                        else {"ok": False, "use_handoff": True, "reason": "Sidecar down."})),
                plugin_tools=[{"plugin": "omarchy", "name": "window", "description": "Window control",
                               "parameters": {"type": "object", "properties": {"action": {"type": "string"}}},
                               "relay_command": "omarchy-window", "timeout_s": 3.0}],
                plugin_tool_cb=lambda pid, rcmd, tname, a, t, turn_context: (
                    plugin_calls.append((pid, rcmd, tname, a)) or {"ok": True, "window": "Shell"}))
            assert any(t["function"]["name"] == "look_at_screen" for t in front_ext.tools)
            assert any(t["function"]["name"] == "window" for t in front_ext.tools)
            replies.extend([{"tool_calls": [call("look_at_screen", question="Status?", target="monitor"),
                                            call("window", action="center", target="Shell")]},
                            {"content": "It is green and centered."}])
            r_ext = await front_ext.handle_turn("Check monitor and center Shell.", source="typed",
                                                glance_note="[Screen glance (DP-1)]\nTerminal visible.")
            assert r_ext["ok"] and r_ext["tools"] == ["look_at_screen", "window"]
            assert vision_calls == [("Status?", "monitor")]
            assert plugin_calls == [("omarchy", "omarchy-window", "window", {"action": "center", "target": "Shell"})]
            assert "[Screen glance (DP-1)]" in requests[-2]["messages"][-1]["content"]
            # Verify deferred proactive update is NOT swallowed by a deterministic 1-round send receipt,
            # flushes immediately afterward, and runs on_delivered once actually spoken.
            speak_allowed = [False]
            delivered_marks = []
            front_def = RealtimeFront(
                dict(config, compact_tokens=240000), dispatch_backend=dispatch,
                on_speak=lambda text, **kw: speech.append((text, kw)) or "audit",
                can_speak_cb=lambda: speak_allowed[0],
                t3_send_cb=AsyncMock(return_value={"ok": True, "title": "Architect", "delivery": "started"}),
                on_event=lambda name, **kw: events.append((name, kw)))
            def_res = await front_def.deliver_rook_update(
                spoken="Architect finished auditing Makase.", details="Full Makase audit.", source="batch",
                on_delivered=lambda: delivered_marks.append("closed"))
            assert def_res["deferred"] and not delivered_marks and len(front_def._deferred_updates) == 1
            assert events[-1][1]["why"] == ["recording"]
            speak_allowed[0] = True
            replies.append({"tool_calls": [call("send_to_t3_thread", thread_id="t1", machine="workstation-pc",
                                                verbatim_words="Check status.")]})
            r_rec = await front_def.handle_turn("Tell Architect to check status.", source="typed")
            assert r_rec["ok"] and r_rec["spoken"] == "I sent that to Architect."
            await asyncio.gather(*list(front_def.active_handoffs), return_exceptions=True)
            assert not delivered_marks and not front_def._deferred_updates
            front_def.playback_finished("audit", True)
            assert delivered_marks == ["closed"]
            assert speech[-2][0] == "I sent that to Architect."
            assert speech[-1][0] == "Architect finished auditing Makase."
            # Verify _on_backend_done (followup) defers spoken reply when owner is listening instead of dropping it.
            speak_allowed[0] = False
            replies.append({"content": "Background handoff finished."})
            await front_def._on_backend_done("h-def", "Run task", {"ok": True, "summary": "Done."})
            assert len(front_def._deferred_updates) == 1
            speak_allowed[0] = True
            flushed = await front_def.flush_deferred_updates()
            assert len(flushed) == 1 and speech[-1][0] == "Background handoff finished."
            front_def.playback_finished("audit", True)
            front_def.can_deliver_cb = lambda: False
            front_def.on_speak_chunk = Mock()
            replies.append([{"content": "Hold this. "}, {"content": "And this."}])
            await front_def._on_backend_done("blocked", "Run task", {"ok": True, "summary": "Done."})
            front_def.on_speak_chunk.assert_not_called()
            assert len(front_def._deferred_updates) == 1 and "can_deliver_cb" in events[-1][1]["why"]
            front_def.can_deliver_cb = lambda: not front_def.on_speak_chunk.called
            await front_def.flush_deferred_updates()
            assert speech[-1][0] == "Hold this. And this."
            front_def.playback_finished("audit", True)
            replies.append([{"content": "Start now. "}, {"content": "Wait here."}])
            await front_def._on_backend_done("paused", "Run task", {"ok": True, "summary": "Done."})
            front_def.on_speak_chunk.assert_called_once_with("Start now.", first=True, answer=True)
            assert [item["spoken"] for item in front_def._deferred_updates] == ["Wait here."]
            front_def.can_deliver_cb = front_def.on_speak_chunk = None
            await front_def.flush_deferred_updates()
            front_def.playback_finished("audit", True)
            # A silent reply releases held news without including it in the prompt.
            speak_allowed[0] = False
            await front_def.deliver_rook_update(spoken="News after PASS.")
            speak_allowed[0] = True
            replies.append({"content": "PASS"})
            await front_def.handle_turn("Anything else?")
            await asyncio.gather(*front_def.active_handoffs)
            assert "News after PASS." not in requests[-1]["messages"][-1]["content"]
            assert speech[-1][0] == "News after PASS."
            front_def.playback_finished("audit", True)
            # A cut clears the playing update without replaying it. Only the matching playback end closes its stamp.
            front_def.on_speak = Mock(side_effect=["cut", "next"])
            await front_def.deliver_rook_update(spoken="First.", on_delivered=lambda: delivered_marks.append("first"))
            await front_def.deliver_rook_update(spoken="Next.", on_delivered=lambda: delivered_marks.append("next"))
            front_def.playback_finished("cut", False)
            await front_def.flush_deferred_updates()
            front_def.playback_finished("cut", True)
            assert delivered_marks == ["closed"]
            front_def.playback_finished("next", True)
            assert delivered_marks == ["closed", "next"]
            assert [c.args[0] for c in front_def.on_speak.call_args_list] == ["First.", "Next."]

            front_def.on_speak = Mock(return_value=None)
            missing = await front_def.deliver_rook_update(spoken="Missing.", on_delivered=lambda: delivered_marks.append("bad"))
            assert missing["deferred"] and front_def._deferred_updates.pop()["spoken"] == "Missing."
            assert "bad" not in delivered_marks
            front_def.on_speak = Mock(side_effect=OSError("No output"))
            assert (await front_def.deliver_rook_update(spoken="No output."))["deferred"]
            assert front_def._deferred_updates.pop()["spoken"] == "No output."
            front_def.on_speak = Mock(return_value="quiet")
            entered, release = threading.Event(), threading.Event()
            with patch.object(front_def, "_check_prompt_updates", lambda: entered.set() or release.wait(1)):
                refresh = asyncio.create_task(front_def.handle_turn("Refresh"))
                assert await asyncio.to_thread(entered.wait, 1)
                assert (await front_def.deliver_rook_update(spoken="Wait for quiet."))["deferred"]
                front_def.interrupt()
                release.set()
                await asyncio.gather(refresh, return_exceptions=True)
                assert not front_def.busy and front_def._active_turn_task is None
                await asyncio.gather(*front_def.active_handoffs)
                front_def.on_speak.assert_called_once_with("Wait for quiet.", details="Wait for quiet.", answer=True)
                front_def.playback_finished("quiet", True)

            started, finish = asyncio.Event(), asyncio.Event()
            async def slow_send(**kw):
                started.set()
                await finish.wait()
                assert kw["turn_context"].raw_text == "Send this."
                raise OSError("Late dispatch failure")

            front_def.t3_send_cb = slow_send
            replies.append({"tool_calls": [direct]})
            dispatching = asyncio.create_task(front_def.handle_turn("Send this."))
            await asyncio.wait_for(started.wait(), 1)
            front_def.interrupt()
            assert (await dispatching)["interrupted"] and len(front_def._inflight_dispatches) == 1
            replies.append({"content": "PASS"})
            await front_def.handle_turn("Another turn.")
            loop = asyncio.get_running_loop()
            handler, failures = loop.get_exception_handler(), []
            loop.set_exception_handler(lambda _, context: failures.append(context))
            try:
                finish.set()
                await asyncio.gather(*front_def._inflight_dispatches, return_exceptions=True)
                await asyncio.sleep(0)
                assert not failures, failures
            finally:
                loop.set_exception_handler(handler)
            assert not front_def._inflight_dispatches
            assert any(name == "realtime_dispatch_failed" and "Late dispatch failure" in kw["error"]
                       for name, kw in events)
            await front_def.close()

            # Verify direct T3 MCP delegation tools (list projects, launch, multi-thread settle, rename, interrupt, pending).
            proj_cb = AsyncMock(return_value={"ok": True, "machine": "local", "projects": [{"project_id": "p1", "name": "demo-research"}]})
            launch_cb = AsyncMock(return_value={"ok": True, "thread_id": "t-9", "title": "New thread", "project": "demo-research", "model": "Opus 5.5 high"})
            org_cb = AsyncMock(return_value={"ok": True, "thread_id": "t-1", "action": "settle", "title": "Research 1"})
            org_many_cb = AsyncMock(return_value={"ok": True, "action": "settle", "matched": 9, "succeeded": 9, "failed": 0, "titles": ["R1"]})
            upd_cb = AsyncMock(return_value={"ok": True, "thread_id": "t-9", "title": "GPU Notes"})
            int_cb = AsyncMock(return_value={"ok": True, "thread_id": "t-9", "title": "GPU Notes"})
            pend_cb = AsyncMock(return_value={"ok": True, "action": "list", "requestIds": ["q1"]})
            front_t3 = RealtimeFront(
                config, dispatch_backend=dispatch, on_speak=lambda text, **kw: speech.append((text, kw)),
                model_roster_cb=AsyncMock(return_value={"ok": True}), t3_projects_cb=proj_cb, t3_launch_cb=launch_cb, t3_organize_cb=org_cb,
                t3_organize_many_cb=org_many_cb,
                t3_update_cb=upd_cb, t3_interrupt_cb=int_cb, t3_pending_cb=pend_cb)
            replies.extend([
                {"tool_calls": [
                    call("list_t3_projects"),
                    call("launch_t3_thread", project="demo-research", verbatim_words="Look into GPU tuning.", role="research"),
                    call("organize_t3_thread", thread_id="t-1", action="settle"),
                    call("organize_t3_threads", action="settle", project="demo-research"),
                    call("rename_t3_thread", thread_id="t-9", title="GPU Notes"),
                    call("interrupt_t3_thread", thread_id="t-9"),
                    call("answer_t3_question", action="list", thread_id="t-9"),
                ]},
                {"content": "Launched the research thread and settled all nine old ones."},
            ])
            r_t3 = await front_t3.handle_turn("Start GPU research and settle the old ones.", source="typed")
            assert r_t3["ok"] and r_t3["spoken"] == "Launched the research thread and settled all nine old ones."
            assert proj_cb.await_count == 1 and launch_cb.await_count == 1 and org_cb.await_count == 1 and org_many_cb.await_count == 1
            assert upd_cb.await_count == 1 and int_cb.await_count == 1 and pend_cb.await_count == 1
            # Read-only T3 tools allowed during followups, mutating T3 tools blocked.
            assert (await front_t3._call("get_model_roster", {"role": "build"}, [], True))["ok"]
            assert launch_cb.await_args.kwargs["runtime_mode"] is None and not launch_cb.await_args.kwargs["new_thread"]
            assert (await front_t3._call("launch_t3_thread", {"verbatim_words": "Research", "role": "research",
                                                               "model": "sol", "new_thread": True}, [], False))["ok"]
            assert launch_cb.await_args.kwargs["new_thread"] and launch_cb.await_args.kwargs["model"] == "sol"
            assert (await front_t3._call("list_t3_projects", {}, [], True))["ok"]
            assert (await front_t3._call("answer_t3_question", {"action": "list"}, [], True))["ok"]
            assert "error" in await front_t3._call("launch_t3_thread", {"project": "p1", "verbatim_words": "Hi"}, [], True)
            assert "error" in await front_t3._call("organize_t3_thread", {"thread_id": "t-1", "action": "settle"}, [], True)
            assert "error" in await front_t3._call("organize_t3_threads", {"action": "settle", "project": "demo-research"}, [], True)
            await front_t3.close()

            await front_ext.close()
        finally:
            server.shutdown()
            thread.join()
    result = await front.handle_turn("Offline")
    assert not result["ok"] and result["fallback"]
    await front.deliver_rook_update(spoken="Build complete.", details="All checks passed.")
    assert speech[-1] == ("Build complete.", {"details": "All checks passed.", "answer": True})
    assert front.history[-1]["content"] == "Build complete." and "All checks passed." in front.history[-2]["content"]
    await front.close()
    assert not front.active_handoffs and await front.deliver_rook_update(spoken="Closed.") == {"ok": False}
    await _check_companion()
    print("Realtime front checks passed.")


if __name__ == "__main__" and sys.argv[1:] == ["--check"]:
    asyncio.run(_check())
