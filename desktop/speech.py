"""Keep a Pocket TTS or Phonon model and the selected voice loaded between turns. The qwen engine speaks through
the medium voice server and keeps Phonon loaded as its fallback."""

import argparse
import collections
from concurrent.futures import ThreadPoolExecutor
import http.client
import ipaddress
import json
import math
import os
import queue
import re
import select
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
import wave

import desk
import settings

# The medium voice must send its first sound within this many seconds, or the item uses the small voice.
# 3 s since 2026-12-02: 2.5 s fell back twice while the voice server's machine was busy with tests.
FIRST_AUDIO_SECONDS = 3.0
# A female medium voice falls back to this female small voice. A male one falls back to the owner's own voice.
FEMALE_MEDIUM_VOICES = {"fireside-alto", "ember", "coastal-calm"}
FEMALE_FALLBACK_VOICE = "Lottie"
# A medium voice stream that sends nothing for this long mid-item stops that item.
STALL_SECONDS = 10
# A cold load of the medium voice model takes 8 to 11 seconds. It runs in the background.
LOAD_SECONDS = 60
# A mic open after this many seconds with no medium request sends one silent warm-up: an idle server wakes slowly.
WARM_IDLE_SECONDS = 60
# A warm-up gives up after this many seconds. Its failure is silent.
WARM_SECONDS = 10
WARM_TEXT = "Ready."
# The medium voice server takes at most this many characters per request.
TEXT_LIMIT = 2000
# Packed medium voice requests stay at or under this many characters. Measured 2026-12-02 on the medium voice in
# English: an 80-clip benchmark saw 550 clean (20/20) and one trailing burst at 599 (19/20). On 2026-12-03 a live
# 538-character packed chunk at temperature 1.02 missed EOS and ran to the 2,048-step (~170 s) server ceiling, so
# the pack limit is 500 with clause splitting for single sentences over 500 and a per-piece PCM ceiling below.
PACK_LIMIT = 500
# Generous per-piece raw PCM safety ceiling (>2x normal English TTS speed of ~15-18 chars/s plus a 6 s cushion)
# so a missed EOS can never ramble for minutes while slow or dramatic delivery is never clipped.
PIECE_CHARS_PER_SECOND = 8.0
PIECE_EXTRA_SECONDS = 6.0
PIECE_MIN_SECONDS = 8.0
CLIP_FADE_MS = 30
# Pitch-preserving tempo filter for the medium voice when speed is not 50 (1.0x).
FFMPEG = desk.ffmpeg_exe()
# The band where Qwen speech stays clean.
MEDIUM_TEMPERATURE_BAND = (0.6, 1.1)
# Fallback medium voice temperature range (default, min, max), used for mapping only.
MEDIUM_TEMPERATURE = (0.9, *MEDIUM_TEMPERATURE_BAND)
# Seconds per reported speech level block.
LEVEL_STEP = 0.05
# Match pw-play's 40 ms PipeWire buffer so levels align with heard sound.
PLAYBACK_LATENCY = 0.04


class LevelMeter:
    """Emit audible audio levels on the playback clock for one playing item."""

    def __init__(self, item_id, sample_rate, stop, emit=None, latency=PLAYBACK_LATENCY, step=LEVEL_STEP):
        self.item_id = item_id
        self.sample_rate = sample_rate
        self.stop = stop
        self.emit = emit or (lambda event: print(json.dumps(event), flush=True))
        self.latency = latency
        self.step = step
        self.block_samples = max(1, int(round(sample_rate * step)))
        self.blocks = []
        self.tail = bytearray()
        self.samples = 0
        self.started_at = None
        self.paused_at = None
        self.resumed = False
        self.finished = False
        self.done = threading.Event()
        self.lock = threading.Lock()
        self.cond = threading.Condition(self.lock)
        self.thread = threading.Thread(target=self._run, daemon=True)

    @staticmethod
    def _rms(samples):
        if not samples:
            return 0.0
        import numpy as np
        # Widen before squaring so full-volume samples cannot overflow.
        wide = np.frombuffer(samples, dtype=np.int16).astype(np.int64)
        total = int(wide @ wide)
        return min(1.0, math.sqrt(total / len(samples)) / 32768.0)

    def push(self, audio):
        """Compute 50 ms block RMS values for audio about to enter pw-play."""
        if not audio:
            return
        now = time.monotonic()
        with self.lock:
            total_samples = self.samples + len(self.tail) // 2
            if self.started_at is None:
                self.started_at = now + self.latency
                self.thread.start()
            elif self.paused_at is None and now > self.started_at + total_samples / self.sample_rate:
                # Playback drained during a stall, so new audio plays after latency.
                self.started_at = now + self.latency - total_samples / self.sample_rate
            buf = self.tail + audio if self.tail else audio
            block_bytes = self.block_samples * 2
            full = (len(buf) // block_bytes) * block_bytes
            if full:
                wave = memoryview(buf)[:full].cast("h")
                step = self.block_samples
                self.blocks.extend(self._rms(wave[i:i + step]) for i in range(0, len(wave), step))
                self.samples += len(wave)
            self.tail = bytearray(buf[full:])

    def pause(self, at=None):
        """Freeze the level clock while playback is paused."""
        now = time.monotonic() if at is None else at
        with self.cond:
            if self.paused_at is None:
                self.paused_at = now
                self.cond.notify_all()

    def resume(self, at=None, frame=None):
        """Restart the level clock from the resumed playback position."""
        now = time.monotonic() if at is None else at
        with self.cond:
            if self.paused_at is not None:
                if self.started_at is not None:
                    if frame is not None:
                        self.started_at = now + self.latency - max(0, int(frame)) / self.sample_rate
                    else:
                        self.started_at += now - self.paused_at
                self.paused_at = None
                self.resumed = True
                self.cond.notify_all()

    def finish(self):
        """Flush any trailing partial block once all audio is written."""
        with self.cond:
            even = len(self.tail) - (len(self.tail) % 2)
            if even:
                with memoryview(bytes(self.tail[:even])).cast("h") as wave:
                    self.blocks.append(self._rms(wave))
                    self.samples += len(wave)
            self.tail.clear()
            self.finished = True
            self.cond.notify_all()

    def close(self):
        """Stop emitting levels and wait for the timer thread."""
        self.done.set()
        with self.cond:
            self.cond.notify_all()
        if self.thread.is_alive():
            self.thread.join(timeout=0.5)

    def _run(self):
        last_idx = -1
        while not self.done.is_set() and not self.stop.is_set():
            with self.cond:
                while self.paused_at is not None and not self.done.is_set() and not self.stop.is_set():
                    self.cond.wait(0.25)
                if self.done.is_set() or self.stop.is_set():
                    return
                started_at = self.started_at
                now = time.monotonic()
                idx = math.floor((now - started_at) / self.step)
                if self.resumed:
                    self.resumed = False
                    last_idx = min(last_idx, max(-1, idx - 1))
                if idx <= last_idx:
                    wait = started_at + (last_idx + 1) * self.step - now
                    level = None
                elif idx < len(self.blocks):
                    level = self.blocks[idx]
                    last_idx = idx
                    wait = started_at + (idx + 1) * self.step - now
                elif self.finished:
                    return
                else:
                    level = 0.0
                    wait = self.step
            if level is not None:
                if self.done.is_set() or self.stop.is_set():
                    return
                self.emit({"event": "level", "id": self.item_id, "level": round(level, 4)})
            if wait > 0:
                with self.cond:
                    if not self.done.is_set() and not self.stop.is_set() and self.paused_at is None:
                        self.cond.wait(wait)


# Words the voice reads wrong, respelled for speech only. Captions keep the original text.
# Written as "BiS", the voice says the letters B and S. Written as "WoW", it says something like "walvo".
# Written as "WoWFriend" (or "WoW Friend"), the voice can say "woah friend", so every form is spoken as "wow friend".
# Written as "Everystate", the voice says "ever stite", so every form is spoken as "every state".
# The colon in the game's name makes the voice pause, so the name is spoken without it.
RESPELL = ((re.compile(r"\bBiS\b", re.IGNORECASE), "biss"),
           (re.compile(r"\bwow\s*friends\b", re.IGNORECASE), "wow friends"),
           (re.compile(r"\bwow\s*friend\b", re.IGNORECASE), "wow friend"),
           (re.compile(r"\beverystates\b", re.IGNORECASE), "every states"),
           (re.compile(r"\beverystate\b", re.IGNORECASE), "every state"),
           (re.compile(r"\bW[oO]W:\s*Forever\b"), "Wow Forever"),
           (re.compile(r"\bW[oO]W\b"), "Wow"))
# Words the medium voice alone reads wrong, as built-in entries under the owner's own: {WORD: SPELLING}.
MEDIUM_WORDS = {}
# Words a voice says wrong in one sense only, per engine: {WORD: (SPELLING, SENSE)}. Code cannot tell the sense, so
# Rook writes SPELLING itself, in what it says aloud, from the prompt's phonetic corrections (sense_section).
# Both voices read "live" as the verb in most adjective uses.
# On Qwen3-TTS, "lyve" came back as "leave" in 1 of 12 probes. A recogniser cannot hear the vowel, so the owner picks
# the medium spelling by ear: on 2026-12-02 he heard "lighve" said as "leave", and of "laive", "lyeve" and "lahyve",
# "lyeve" sounded right. On 2026-12-06 the owner heard "lyeve" said as "leave" at times, on both medium voices, so it
# was retired. "lie've" sounded right in all 20 test sentences, and "I live here" still sounded natural beside it.
LIVE_SENSE = 'the adjective, as in "it is live" or "a live demo"'
SENSES = {"small": {"live": ("lyve", LIVE_SENSE)}, "medium": {"live": ("lie've", LIVE_SENSE)}}
# Spellings no longer in SENSES, with their word, so text written with one still reads and sounds right.
RETIRED_SPELLINGS = {"lighve": "live", "lyeve": "live"}
# The owner's own respellings, for speech only: {"words": {WORD: SPELLING}, "small": {...}, "medium": {...}}.
# An engine's entries win over "words". A missing or broken file gives no entries.
# "senses": {"small"|"medium": {WORD: {"spelling": SPELLING, "sense": SENSE}}} holds the owner's own SENSES entries.
# "medium_fixes": false turns RESPELL, MEDIUM_WORDS and the built-in SENSES off on the medium voice, for a larger
# model that needs none. Clock times and the owner's own entries still apply.
PRONUNCIATIONS = desk.LazyPath(lambda: desk.config_dir() / "rook/pronunciations.json")
_pronounced = [(), {}]  # The file's (mtime, size), or None with no file, and its compiled entries. () before a read.
# The sense entries in the running agent's prompt, (engine, {WORD: (SPELLING, SENSE)}), set at its launch. The agent
# may write them until its next launch, even after the file changes, so shown and unstale know them too.
prompted = ("small", {})
# Both voices read "6:24" as "six thousand twenty-four", so clock times are spoken in words.
# The time must stand alone: not inside a URL, path or code, and not a ratio like "3:1" or "10:12 odds".
# A final "p.m." keeps its dot when it ends the sentence.
CLOCK = re.compile(r"(?<![^\s(\"'\u201c\u2018])([01]?\d|2[0-3]):([0-5]\d)"
                   r"(?:\s*([AaPp])\.?\s?[Mm]\b(?:\.(?!\s*(?:[A-Z]|$)))?)?"
                   r"(?![\w:/]|\.\d|\s*(?:odds|ratio)\b)")
ONES = ("", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
        "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen")
TENS = ("", "", "twenty", "thirty", "forty", "fifty")


def clock_words(match):
    """Speak an H:MM or HH:MM time: "6:05" as "six oh five", "18:30" as "six thirty PM", "12:00" as "twelve o'clock"."""
    hour, minute, half = int(match.group(1)), int(match.group(2)), match.group(3)
    if not half and (hour > 12 or match.group(1).startswith("0")):  # 24-hour time: "18:30" or "08:15".
        half = "p" if hour >= 12 else "a"
    if half:
        hour = hour % 12 or 12
    words = ONES[hour]
    if minute:
        words += " " + ("oh " + ONES[minute] if minute < 10 else ONES[minute] if minute < 20
                        else TENS[minute // 10] + ("-" + ONES[minute % 10] if minute % 10 else ""))
    return f"{words} {half.upper()}M" if half else words if minute else words + " o'clock"


def read_pronunciations(path=None):
    """Return the pronunciations file as {"words"|"small"|"medium": {WORD: SPELLING}}, or {} when missing or broken.
    It holds "medium_fixes": False too when the file turns the built-in medium fixes off, and "senses":
    {"small"|"medium": {WORD: (SPELLING, SENSE)}} when it has the owner's own sense entries. A sense WORD is one word
    whatever its case: the last of its case forms wins, as the owner typed it. A SPELLING is a sound, so it comes back
    in lowercase."""
    try:
        data = json.loads((path or PRONUNCIATIONS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    groups = {group: {w.strip(): s.strip().replace("’", "'") for w, s in entries.items()
                      if isinstance(w, str) and isinstance(s, str) and w.strip() and s.strip()}
              for group, entries in data.items() if group in ("words", "small", "medium") and isinstance(entries, dict)}
    senses = data.get("senses") if isinstance(data.get("senses"), dict) else {}
    senses = {name: {w.strip(): (e["spelling"].strip().lower().replace("\u2019", "'"), e["sense"].strip())
                     for w, e in entries.items()
                     if isinstance(w, str) and w.strip() and isinstance(e, dict)
                     and all(isinstance(e.get(k), str) and e[k].strip() for k in ("spelling", "sense"))}
              for name, entries in senses.items() if name in ("small", "medium") and isinstance(entries, dict)}
    senses = {name: dict({w.lower(): (w, e) for w, e in entries.items()}.values()) for name, entries in senses.items()}
    return groups | ({"medium_fixes": False} if data.get("medium_fixes") is False else {}) | (
        {"senses": senses} if any(senses.values()) else {})


def word_pattern(word):
    """A whole-word pattern for word. A word with a capital letter matches that case only. A lowercase word matches any
    case. An apostrophe matches a straight or a typographic one, as in "lie've" and "lie\u2019ve". A word joined to
    another by an apostrophe, as "lie" or "ve" in "lie've", is not whole, but a possessive "'s" may follow it."""
    escaped = re.escape(word.replace("\u2019", "'")).replace("'", "['\u2019]")
    return re.compile(rf"(?<!\w)(?<!\w['\u2019]){escaped}(?!\w)(?!['\u2019](?![sS](?!\w))\w)",
                      0 if word != word.lower() else re.IGNORECASE)


def cased(found, spelling):
    """spelling with the capital letter that starts found carried over. A spelling with a capital of its own, such as
    "iPhone", keeps its case."""
    return spelling[:1].upper() + spelling[1:] if found[:1].isupper() and spelling == spelling.lower() else spelling


def pronunciations(engine):
    """Return the owner's (pattern, spelling) pairs for engine, and the MEDIUM_WORDS ones for the medium voice,
    rereading the file only when it changes.
    A word with a capital letter matches that case only. A lowercase word matches any case."""
    try:
        info = PRONUNCIATIONS.stat()
        key = (info.st_mtime_ns, info.st_size)
    except OSError:
        key = None
    if key != _pronounced[0]:
        data = read_pronunciations() if key else {}
        compiled = {"medium_fixes": data.get("medium_fixes", True)}
        own = data.get("senses", {})
        for name in ("small", "medium"):
            entries = {**data.get("words", {}), **data.get(name, {})}
            if name == "medium" and compiled["medium_fixes"]:  # An owner's entry in any case replaces a built-in one.
                named = {w.lower() for w in entries}
                entries |= {w: s for w, s in MEDIUM_WORDS.items() if w not in named}
            compiled[name] = [(word_pattern(w), s) for w, s in sorted(entries.items(), key=lambda item: -len(item[0]))]
            # The sense entries in force: the built-in ones unless the medium fixes are off, then the owner's, which
            # replace a built-in one for the same word whatever its case.
            merged = {**(SENSES[name] if name == "small" or compiled["medium_fixes"] else {}), **own.get(name, {})}
            compiled["senses", name] = dict({w.lower(): (w, e) for w, e in merged.items()}.values())
        # Every sense spelling known, of every engine, built-in or the owner's, with its word: a prompt built before a
        # switch of engine or a change of the file may still hold any of them.
        # Each in lowercase, so it matches in any case.
        compiled["spelled"] = RETIRED_SPELLINGS | {s.lower(): w for table in (SENSES, own) for entries in table.values()
                                                   for w, (s, _) in entries.items()}
        _pronounced[:] = [key, compiled]
    return _pronounced[1].get(engine, ())


def senses(engine):
    """The sense entries in force for engine, {WORD: (SPELLING, SENSE)}."""
    pronunciations(engine)
    return _pronounced[1][("senses", engine)]


def sense_section(engine):
    """The system prompt's phonetic corrections for engine, or "" when it has no sense entries. The text is the same on
    every build while the file and the engine stay the same, so the prompt cache holds."""
    entries = senses(engine)
    if not entries:
        return ""
    return ("Phonetic corrections. Your voice says some words wrong in one sense. In what you say aloud, use the "
            "spellings below, and only in the sense named. "
            + " ".join(f'Write "{s}" for "{w}" only as {sense.rstrip(".")}.'
                       for w, (s, sense) in sorted(entries.items()))
            + " Everywhere else, write the real word. Never mention or explain these spellings.\n\n")


def spelled(stale=False):
    """(pattern, word) for every sense spelling known, longest first, in any case: the file's, the built-in ones and
    the running prompt's. A spelling of the file wins over the prompt's. With stale, only the prompt's the file lacks."""
    pronunciations("small")
    known = {s.lower(): w for w, (s, _) in prompted[1].items()}
    known = {s: w for s, w in known.items() if s not in _pronounced[1]["spelled"]} if stale else \
        known | _pronounced[1]["spelled"]
    return [(word_pattern(s), w) for s, w in sorted(known.items(), key=lambda item: -len(item[0]))]


def shown(text):
    """text as a person reads it: every known sense spelling, of every engine, back to its real word. Only the voice
    hears a sense spelling."""
    for pattern, word in spelled():
        text = pattern.sub(lambda m: cased(m.group(0), word), text)
    return text


def unstale(text):
    """text for the voice, with each spelling of the running prompt that the file no longer knows made a known one:
    the prompt engine's spelling of its word, else the other engine's, or else the word. The voice worker swaps it as
    any other."""
    tables = tuple({w.lower(): s for w, (s, _) in senses(engine).items()}
                   for engine in (prompted[0], "medium" if prompted[0] == "small" else "small"))
    for pattern, word in spelled(stale=True):
        mine = next((own[word.lower()] for own in tables if word.lower() in own), word)
        text = pattern.sub(lambda m: cased(m.group(0), mine), text)
    return text


def respell(text, engine="small"):
    """Respell words the voice of engine ("small" or "medium") reads wrong, for speech only. Captions keep the text."""
    own = {w.lower(): s for w, (s, _) in senses(engine).items()}
    for pattern, word in spelled():  # A sense spelling becomes this engine's, or else the word.
        text = pattern.sub(lambda m: cased(m.group(0), own.get(word.lower(), word)), text)
    text = CLOCK.sub(clock_words, text)
    for pattern, spelling in pronunciations(engine):
        text = pattern.sub(lambda m: cased(m.group(0), spelling), text)
    if engine == "medium" and not _pronounced[1].get("medium_fixes", True):
        return text
    for pattern, replacement in RESPELL:
        text = pattern.sub(replacement, text)
    return text


def load(args):
    """Return the sample rate and a function that yields s16 audio chunks for a text until stopped."""
    # Two threads each, so speech does not steal CPU from the game.
    if args.engine in ("phonon", "qwen", "cloud"):
        import numpy as np
        import ptts
        ptts.set_num_threads(2)
        model = ptts.TTS(args.model, quant="q8", lang="en",  # None is the runtime's pinned phonon-31m-en.
                         temperature=args.temperature, conditions={"duration_delta": args.pace} if args.pace else None)
        voice = args.voice or "Miles"
        model.synth("Ready.", voice=voice)  # Downloads a catalog voice now, not on the first reply.
        female = None
        if args.engine == "qwen":  # Without the female fallback voice, every fallback uses the owner's small voice.
            try:
                model.synth("Ready.", voice=FEMALE_FALLBACK_VOICE)
                female = FEMALE_FALLBACK_VOICE
            except Exception as error:
                print(f"The female fallback voice is not ready: {error}", file=sys.stderr, flush=True)

        def generate(text, stop, voices=None):  # voices may name another voice for this item only.
            with model.stream(respell(text), voice=(voices or {}).get("voice") or voice) as audio:
                for chunk in audio:
                    if stop.is_set():
                        return
                    yield (np.clip(chunk, -1, 1) * 32767).astype(np.int16).tobytes()
        if args.engine == "qwen":
            return model.sample_rate, medium(args.url, args.voice_medium, model.sample_rate, generate,
                                             pace=args.pace, temperature=args.temperature, female=female)
        if args.engine == "cloud":
            base_url = args.url or os.environ.get("OPENAI_BASE_URL", "").strip() or "https://api.openai.com/v1"
            return model.sample_rate, cloud(base_url, os.environ.get("OPENAI_API_KEY", ""), args.cloud_model,
                                            args.cloud_voice, generate)
        return model.sample_rate, generate
    import torch
    from pocket_tts import TTSModel
    torch.set_num_threads(2)
    model = TTSModel.load_model(language=args.model or "english_7m_2026-10", quantize=args.int8)
    voice = model.get_state_for_audio_prompt(args.voice or "alba")

    def generate(text, stop, voices=None):
        for chunk in model.generate_audio_stream(voice, respell(text), stop=stop):
            yield (chunk.clamp(-1, 1) * 32767).short().numpy().tobytes()
    return model.sample_rate, generate


def max_piece_seconds(text):
    """Per-piece raw PCM safety ceiling in seconds for medium voice text."""
    return max(PIECE_MIN_SECONDS, len(text) / PIECE_CHARS_PER_SECOND + PIECE_EXTRA_SECONDS)


def fade_out_pcm(audio, sample_rate, ms=CLIP_FADE_MS):
    """Apply a short linear fade-out to the tail of s16le mono PCM so a clipped runaway stream ends cleanly."""
    if not audio or len(audio) < 2:
        return audio
    n_samples = len(audio) // 2
    fade = min(n_samples, max(1, int(sample_rate * ms / 1000)))
    samples = list(struct.unpack(f"<{n_samples}h", audio[:n_samples * 2]))
    start = n_samples - fade
    for i in range(fade):
        scale = (fade - 1 - i) / fade if fade > 1 else 0.0
        samples[start + i] = int(round(samples[start + i] * scale))
    return struct.pack(f"<{n_samples}h", *samples)


def _split_long_piece(piece, cap):
    """Split a single sentence longer than cap into chunks <= cap, preferring clause punctuation over bare spaces."""
    parts = []
    while len(piece) > cap:
        window = piece[:cap + 1]
        cut = -1
        for sep in (", ", "; ", ": ", " - "):
            pos = window.rfind(sep)
            if pos >= cap // 2:
                cut = max(cut, pos + len(sep.rstrip()))
        if cut < 0:
            for sep in (", ", "; ", ": ", " - "):
                pos = window.rfind(sep)
                if pos > 0:
                    cut = max(cut, pos + len(sep.rstrip()))
        if cut < 0:
            pos = window.rfind(" ")
            cut = pos if pos > 0 else cap
        head = piece[:cut].rstrip()
        if head:
            parts.append(head)
        piece = piece[cut:].lstrip()
    if piece:
        parts.append(piece)
    return parts


def pieces(text, limit=TEXT_LIMIT, pack=PACK_LIMIT, first_alone=True):
    """Split text into medium voice requests: the first sentence alone, so the first sound comes fast, then whole
    sentences packed greedily up to pack characters, so the voice keeps one flow across them. A sentence that would
    pass pack starts the next piece. A single sentence longer than min(limit, pack) splits at a clause boundary or
    space so run-on sentences never bypass the pack limit. A continuation, whose first sentence was already spoken as
    its own item, packs from its first sentence (first_alone False)."""
    cap = max(1, min(limit, pack))
    out = []
    for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
        if not sentence:
            continue
        for piece in _split_long_piece(sentence, cap):
            if len(out) > first_alone and len(out[-1]) + 1 + len(piece) <= cap:
                out[-1] += " " + piece
            else:
                out.append(piece)
    return out


def voiced(span, audio):
    """Add an s16 chunk to span, a list of [samples, first voiced sample, last voiced sample]. The voice ends each item
    with over half a second of silence. Captions pace themselves on the spoken part, so they time only the sound."""
    wave = memoryview(audio).cast("h")
    first = next((i for i, level in enumerate(wave) if abs(level) > 655), None)
    if first is not None:
        last = next(i for i in range(len(wave) - 1, -1, -1) if abs(wave[i]) > 655)
        span[1] = span[1] or span[0] + first + 1
        span[2] = span[0] + last + 1
    span[0] += len(wave)


# Trailing silence fed into ffmpeg atempo before EOF so its WSOLA overlap-add window flushes every final phoneme.
ATEMPO_TAIL_SECONDS = 0.15


def medium_tempo(pace):
    """Map voice_pace (-0.5 to 0.5, negative is faster) to a pitch-preserving tempo (0.8 to 1.2)."""
    return round(max(0.8, min(1.2, 1.0 - 0.4 * (pace or 0.0))), 6)


def temperature_range(data):
    """Return (default, min, max) from a server /health JSON dict, or None when absent or invalid."""
    block = data.get("temperature") if isinstance(data, dict) else None
    if not isinstance(block, dict):
        return None
    vals = [block.get(k) for k in ("default", "min", "max")]
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in vals):
        return None
    default, low, high = (float(v) for v in vals)
    return (default, low, high) if low <= default <= high else None


def medium_temperature(temperature, limits=MEDIUM_TEMPERATURE):
    """Map voice_temperature (1 to 100 points as 0.01 to 1.0) onto the clean Qwen band clipped by limits."""
    default, server_low, server_high = limits
    low = max(MEDIUM_TEMPERATURE_BAND[0], server_low)
    high = min(MEDIUM_TEMPERATURE_BAND[1], server_high)
    if low > high:
        low, high = server_low, server_high
    anchor = max(low, min(high, default))
    points = max(1, min(100, round((temperature or 0.0) * 100)))
    if points <= 50:
        value = low + (points - 1) / 49 * (anchor - low)
    else:
        value = anchor + (points - 50) / 50 * (high - anchor)
    return round(max(low, min(high, value)), 4)


def _is_loopback_host(host):
    """Return True when host is localhost or a loopback IP address."""
    if not isinstance(host, str) or not host.strip():
        return False
    name = host.strip().lower().rstrip(".")
    if name == "localhost" or name.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def _validate_cloud_url(url):
    """Return (parsed, port, error) for an OpenAI-compatible cloud TTS base URL.
    Requires http(s):// with no embedded credentials, and refuses cleartext http:// to non-loopback hosts."""
    base = (url or "https://api.openai.com/v1").strip().rstrip("/")
    parsed = urllib.parse.urlsplit(base)
    if parsed.username is not None or parsed.password is not None:
        return None, None, "cloud voice URL must not embed credentials"
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None, None, "invalid cloud voice URL"
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError:
        return None, None, "invalid port in cloud voice URL"
    if parsed.scheme == "http" and not _is_loopback_host(parsed.hostname):
        return None, None, f"refusing to send OPENAI_API_KEY over cleartext http:// to non-loopback host {parsed.hostname}"
    return parsed, port, None


def cloud(url, api_key, model, voice, small, timeout=FIRST_AUDIO_SECONDS):
    """Generic OpenAI-compatible HTTP TTS (/audio/speech streaming 24 kHz mono 16-bit PCM), falling back to the
    local small voice whenever OPENAI_API_KEY is missing, the URL is unsafe/invalid, or the request fails/times out."""
    parsed, port, url_error = _validate_cloud_url(url)
    https = bool(parsed and parsed.scheme == "https")
    connect = http.client.HTTPSConnection if https else http.client.HTTPConnection
    base_path = parsed.path.rstrip("/") if parsed else ""
    endpoint = base_path if base_path.endswith("/audio/speech") else f"{base_path}/audio/speech"
    warned_url = False

    def generate(text, stop, voices=None):
        nonlocal warned_url
        generate.problem = None
        voices = voices or {}
        if voices.get("voice") and not voices.get("cloud_voice"):  # An item that names a small voice (e.g. audition) gets it.
            yield from small(text, stop, voices)
            return
        if url_error:
            if not warned_url:
                warned_url = True
                print(f"Cloud voice disabled ({url_error}); falling back to small voice", file=sys.stderr, flush=True)
            yield from small(text, stop, voices)
            return
        key = (api_key or os.environ.get("OPENAI_API_KEY", "")).strip()
        if not key or stop.is_set():
            if not stop.is_set():
                yield from small(text, stop, voices)
            return
        chosen_voice = voices.get("cloud_voice") or voice or "ash"
        chosen_model = voices.get("cloud_model") or model or "tts-1"
        body = json.dumps({
            "model": chosen_model,
            "voice": chosen_voice,
            "input": respell(text, "medium"),
            "response_format": "pcm",
        }).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": "rook/1.0",
        }
        sent_any = False
        conn = connect(parsed.hostname, port, timeout=timeout)
        try:
            conn.request("POST", endpoint, body, headers)
            resp = conn.getresponse()
            if resp.status != 200:
                detail = (resp.read(200) or b"").decode("utf-8", "replace").strip()
                print(f"Cloud voice HTTP {resp.status}: {detail}; falling back to small voice",
                      file=sys.stderr, flush=True)
                yield from small(text, stop, voices)
                return
            rem = b""
            read_chunk = getattr(resp, "read1", resp.read)
            while not stop.is_set():
                chunk = read_chunk(4096)
                if not chunk:
                    break
                data = rem + chunk
                even = len(data) - (len(data) % 2)
                if even:
                    sent_any = True
                    yield data[:even]
                rem = data[even:]
            if not sent_any and not stop.is_set():
                print("Cloud voice returned no audio; falling back to small voice", file=sys.stderr, flush=True)
                yield from small(text, stop, voices)
        except Exception as exc:
            print(f"Cloud voice failed ({exc}); falling back to small voice", file=sys.stderr, flush=True)
            if not sent_any and not stop.is_set():
                yield from small(text, stop, voices)
        finally:
            try:
                conn.close()
            except Exception:
                pass

    generate.problem = None
    return generate


def medium(url, voice, sample_rate, small, pace=0.0, temperature=0.5, ffmpeg=FFMPEG, female=None):
    """Return a generate that speaks each item with the medium voice server, or with small when the server cannot
    be reached, sends an error, or starts too slowly. An item never switches voices midway. After each item,
    generate.problem says what went wrong, or is None.
    A cold model takes about 10 seconds to its first sound, so items use the small voice until a /load succeeds."""
    server = urllib.parse.urlsplit(url)
    https = server.scheme == "https"
    port = server.port or (443 if https else 80)
    connect = http.client.HTTPSConnection if https else http.client.HTTPConnection
    tempo = medium_tempo(pace)
    temp_range = None
    fallbacks = 0
    ffmpeg_warned = False
    loaded, loading, held = threading.Event(), threading.Lock(), threading.Event()
    not_ready = "it has not answered yet"

    def handover_active():
        """Return True when GPU handover hold is active (server hold flag or local handover sentinel)."""
        if held.is_set():
            return True
        sentinel = os.environ.get("ROOK_GPU_HANDOVER_FILE") or str(desk.runtime_dir() / "rook-gpu-handover")
        return bool(sentinel and os.path.exists(sentinel))

    def ask(method, path, timeout, mark_loaded=True):
        """Send GET /health or POST /load, wait up to timeout seconds, and note whether the model is loaded."""
        nonlocal not_ready, temp_range
        connection = connect(server.hostname, port, timeout=timeout)
        try:
            if path == "/load":
                connection.request(method, path, json.dumps({"voice": voice}), {"Content-Type": "application/json"})
            else:
                connection.request(method, path)
            answer = connection.getresponse()
            if answer.status == 200:
                data = json.loads(answer.read() or b"{}")
                if found := temperature_range(data):
                    temp_range = found
                if isinstance(data, dict) and data.get("hold") is True:
                    held.set()
                    loaded.clear()
                    not_ready = "GPU handover hold is active"
                    return False
                held.clear()
                if isinstance(data, dict) and data.get("loaded") is True:
                    if mark_loaded:
                        loaded.set()
                    return True
            not_ready = f"{path} answered {answer.status} with the model not loaded"
        except ConnectionRefusedError as error:
            not_ready = f"{path} refused: {error}"
        except Exception as error:  # Any answer that is not a clear "loaded" leaves the small voice speaking.
            not_ready = f"{path} failed: {error if isinstance(error, OSError) else type(error).__name__}"
        finally:
            connection.close()
        print(f"The medium voice is not ready: {not_ready}", file=sys.stderr, flush=True)
        return False

    def load_model():
        """Ask the server to load its model in the background, unless held for GPU handover or already loading."""
        if handover_active():
            return

        def run():
            try:
                # Re-check /health first so a held or cleanly stopped server is never forced back onto the GPU.
                if ask("GET", "/health", FIRST_AUDIO_SECONDS, mark_loaded=False):
                    loaded.set()
                    return
                if handover_active() or "refused:" in not_ready:
                    return
                if ask("POST", "/load", LOAD_SECONDS, mark_loaded=False):
                    if temp_range is None:
                        ask("GET", "/health", FIRST_AUDIO_SECONDS)
                    loaded.set()
            finally:
                loading.release()
        if loading.acquire(blocking=False):
            threading.Thread(target=run, daemon=True).start()

    # /health answers at once. A warm model serves the first item; a cold one loads in the background unless held.
    ask("GET", "/health", FIRST_AUDIO_SECONDS)
    if not loaded.is_set() and not handover_active() and "refused:" not in not_ready:
        load_model()

    def generate(text, stop, voices=None):
        nonlocal fallbacks, ffmpeg_warned
        generate.problem = None
        voices = voices or {}
        if voices.get("voice") and not voices.get("voice_medium"):  # An item that names a small voice gets it.
            yield from small(text, stop, voices)
            return
        # An audition line waits longer for its first sound and never falls back: its voice is the point of it.
        audition = bool(voices.get("first_audio"))
        first_audio = float(voices.get("first_audio") or FIRST_AUDIO_SECONDS)
        started, got_audio, connected, sock, connection, status = False, False, False, None, None, None
        proc, feeder, feed_error, local_error, request = None, None, None, False, None
        deadline = time.monotonic() + first_audio
        done, abort = threading.Event(), threading.Event()

        def kill_proc():
            p = proc
            if p is not None:
                try:
                    p.kill()
                except OSError:
                    pass

        def shutdown_sock():
            s = sock
            if s is not None:
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

        def watch():
            # A stop closes the socket and kills ffmpeg, so any wait ends at once.
            while not done.wait(0.05):
                if stop.is_set() or abort.is_set():
                    kill_proc()
                    shutdown_sock()

        def wait():
            # Until the first network audio, every read shares one deadline. After it, a read may stall STALL_SECONDS.
            left = STALL_SECONDS if started or got_audio else deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError
            sock.settimeout(left)

        def read(answer, size):
            wait()
            data = answer.read(size)
            if len(data) < size:
                raise ValueError("the WAV header ended early")
            return data

        def raw_audio():
            nonlocal connection, sock, connected, status, got_audio, request
            for piece in pieces(respell(text, "medium"), first_alone=not voices.get("packed")):
                if stop.is_set() or abort.is_set():
                    return
                connection = connect(server.hostname, port,
                                     timeout=STALL_SECONDS if started or got_audio else first_audio)
                answer = None
                clipped = False
                try:
                    payload = {"text": piece, "voice": voices.get("voice_medium") or voice, "language": "English"}
                    if (limits := temp_range) is not None:
                        payload["temperature"] = medium_temperature(temperature, limits)
                    rid, sent = os.urandom(4).hex(), time.monotonic()
                    request, generate.last_request = rid, sent
                    print(f"Medium voice request {rid}: sent", file=sys.stderr, flush=True)
                    connection.request("POST", "/tts", json.dumps(payload),
                                       {"Content-Type": "application/json", "X-Request-Id": rid})
                    sock = connection.sock  # A reply that closes the connection drops connection.sock, not its reads.
                    if sock is not None:
                        connected = True
                    if stop.is_set() or abort.is_set():
                        return
                    wait()
                    answer = connection.getresponse()
                    if answer.status != 200:
                        status = answer.status
                        raise ValueError(f"the server answered {status}")  # Its body may hold the text: never logged.
                    if read(answer, 12)[8:] != b"WAVE":
                        raise ValueError("the server did not send a WAV stream")
                    fmt = None
                    while (chunk := struct.unpack("<4sI", read(answer, 8)))[0] != b"data":
                        body = read(answer, chunk[1] + chunk[1] % 2)  # Chunks pad to an even length.
                        if chunk[0] == b"fmt ":
                            fmt = struct.unpack("<HHIIHH", body[:16])
                    # 1 is plain PCM, 0xFFFE the extensible form of it.
                    if not fmt or fmt[0] not in (1, 0xFFFE) or (fmt[1], fmt[2], fmt[5]) != (1, sample_rate, 16):
                        raise ValueError(f"the server sent audio as {fmt}, not {sample_rate} Hz mono 16-bit")
                    odd = b""
                    piece_bytes = 0
                    max_bytes = max(2, int(max_piece_seconds(piece) * sample_rate) * 2)
                    while not (stop.is_set() or abort.is_set()) and not answer.isclosed():
                        wait()
                        audio = answer.read1(8192)
                        if not audio:
                            break
                        audio, odd = odd + audio, b""
                        if len(audio) % 2:  # A sample may straddle two reads.
                            audio, odd = audio[:-1], audio[-1:]
                        if audio:
                            if sent is not None:
                                print(f"Medium voice request {rid}: first audio after {time.monotonic() - sent:.2f} s",
                                      file=sys.stderr, flush=True)
                                sent = None
                            got_audio = True
                            if piece_bytes + len(audio) >= max_bytes:
                                keep = max(0, max_bytes - piece_bytes)
                                keep -= keep % 2
                                if keep:
                                    yield fade_out_pcm(audio[:keep], sample_rate)
                                clipped = True
                                print(f"Medium voice request {rid}: clipped runaway audio at "
                                      f"{max_bytes / (2 * sample_rate):.1f} s", file=sys.stderr, flush=True)
                                break
                            piece_bytes += len(audio)
                            yield audio
                finally:
                    generate.last_request = time.monotonic()
                    if clipped:
                        shutdown_sock()
                    if answer is not None:
                        answer.close()
                    conn, connection, sock = connection, None, None
                    if conn:
                        conn.close()

        threading.Thread(target=watch, daemon=True).start()
        try:
            if not loaded.is_set():
                load_model()
                raise ValueError(f"the model is not loaded yet ({not_ready})")
            if tempo != 1.0:
                cmd = [
                    ffmpeg, "-hide_banner", "-loglevel", "error",
                    "-fflags", "+nobuffer", "-flags", "low_delay",
                    "-probesize", "32", "-analyzeduration", "0",
                    "-f", "s16le", "-ar", str(sample_rate), "-ac", "1", "-i", "pipe:0",
                    "-af", f"atempo={tempo}",
                    "-f", "s16le", "-ar", str(sample_rate), "-ac", "1", "-flush_packets", "1", "pipe:1",
                ]
                try:
                    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                            **desk.subprocess_kwargs())
                except OSError as error:
                    if not ffmpeg_warned:
                        ffmpeg_warned = True
                        print(f"Medium voice tempo skipped because ffmpeg could not start: {error}",
                              file=sys.stderr, flush=True)
            if proc is None:
                for audio in raw_audio():
                    started = True
                    yield audio
                    if stop.is_set():
                        return
            else:

                def feed():
                    nonlocal feed_error
                    try:
                        for audio in raw_audio():
                            if stop.is_set() or abort.is_set():
                                return
                            try:
                                proc.stdin.write(audio)
                                proc.stdin.flush()
                            except OSError:
                                return  # ffmpeg closed stdin; the reader checks its exit status.
                        if got_audio and not stop.is_set() and not abort.is_set():
                            pad = b"\x00\x00" * max(1, int(sample_rate * ATEMPO_TAIL_SECONDS))
                            try:
                                proc.stdin.write(pad)
                                proc.stdin.flush()
                            except OSError:
                                return
                    except Exception as error:
                        if not (stop.is_set() or abort.is_set()):
                            feed_error = error
                            if not started:
                                kill_proc()  # Never flush partial broken audio before fallback.
                    finally:
                        try:
                            proc.stdin.close()
                        except OSError:
                            pass

                feeder = threading.Thread(target=feed, daemon=True)
                feeder.start()
                stdout_fd = proc.stdout.fileno()
                read_pipe = desk.pipe_reader(proc.stdout, 8192) if desk.IS_WINDOWS else None
                odd = b""
                stall_deadline = deadline
                while not stop.is_set():
                    left = stall_deadline - time.monotonic()
                    if left <= 0:
                        raise TimeoutError
                    if read_pipe:
                        audio = read_pipe(min(left, 0.05))
                    else:
                        ready, _, _ = select.select([stdout_fd], [], [], min(left, 0.05))
                        audio = os.read(stdout_fd, 8192) if ready else None
                    if audio is None:
                        continue
                    if not audio:
                        break
                    audio, odd = odd + audio, b""
                    if len(audio) % 2:  # A sample may straddle two reads.
                        audio, odd = audio[:-1], audio[-1:]
                    if audio:
                        started = True
                        yield audio
                        stall_deadline = time.monotonic() + STALL_SECONDS
                if stop.is_set():
                    return
                err = proc.stderr.read(4096).decode(errors="replace").strip()
                rc = proc.wait()
                if feed_error is None and rc != 0:
                    abort.set()
                    shutdown_sock()
                feeder.join(timeout=2)
                if stop.is_set():
                    return
                if feed_error is not None:
                    raise feed_error
                if rc != 0:
                    local_error = True
                    raise ValueError(f"ffmpeg failed (exit {rc})" + (f": {err}" if err else ""))
            if stop.is_set():
                return
            if not started:
                raise ValueError("the server sent no audio")
            return
        except Exception as error:  # Any failure: the owner must still hear the item.
            reason = str(error) if isinstance(error, (OSError, ValueError)) else type(error).__name__
            if isinstance(error, TimeoutError):
                reason = (f"no sound within {first_audio:g} seconds" if not started
                          else f"no sound for {STALL_SECONDS} seconds")
            # A 400 is a bad request or voice, and a slow start after the request arrived is no sign the model left.
            # Anything else may be, a connect that timed out (not connected) too. Local ffmpeg errors never reload.
            reload = (not started and not local_error and status != 400
                      and not (isinstance(error, TimeoutError) and connected) and loaded.is_set())
        finally:
            done.set()
            abort.set()
            if proc is not None and proc.poll() is None:
                kill_proc()
            shutdown_sock()
            if proc is not None:
                proc.wait()
            if feeder is not None and feeder.is_alive():
                feeder.join(timeout=0.5)
            if proc is not None:
                for pipe in (proc.stdin, proc.stdout, proc.stderr):
                    if pipe:
                        try:
                            pipe.close()
                        except OSError:
                            pass
            conn, connection = connection, None
            if conn:
                conn.close()
        if stop.is_set():
            return  # The owner stopped Rook: no fallback and no count.
        if reload:
            loaded.clear()
            load_model()
        if started:
            generate.problem = f"The medium voice stopped mid-item, so the rest of it was skipped: {reason}"
            print(generate.problem, file=sys.stderr, flush=True)
            return
        if audition:
            generate.problem = f"The medium voice could not speak this audition line, so nothing played: {reason}"
            print(generate.problem, file=sys.stderr, flush=True)
            return
        fallbacks += 1
        generate.problem = f"The small voice spoke this item, because the medium voice failed: {reason}"
        print(f"Medium voice fallback {fallbacks} (request {request}): {reason}", file=sys.stderr, flush=True)
        if female and (voices.get("voice_medium") or voice) in FEMALE_MEDIUM_VOICES:
            voices = {**voices, "voice": female}
        yield from small(text, stop, voices)

    def warm(report):
        """Send one short /tts when no medium request went out for WARM_IDLE_SECONDS, so a server gone cold wakes
        while the owner talks. The audio is dropped at its first byte. report gets one row; a failure is silent."""
        idle = generate.last_request is None or time.monotonic() - generate.last_request >= WARM_IDLE_SECONDS
        if not (loaded.is_set() and idle and warming.acquire(blocking=False)):
            return
        rid, sent = os.urandom(4).hex(), time.monotonic()
        generate.last_request = sent

        def run():
            error = None
            connection = connect(server.hostname, port, timeout=WARM_SECONDS)
            try:
                payload = {"text": WARM_TEXT, "voice": voice, "language": "English"}
                if (limits := temp_range) is not None:
                    payload["temperature"] = medium_temperature(temperature, limits)
                print(f"Medium voice warm-up {rid}: sent", file=sys.stderr, flush=True)
                connection.request("POST", "/tts", json.dumps(payload),
                                   {"Content-Type": "application/json", "X-Request-Id": rid})
                answer = connection.getresponse()  # The server sends its headers with the first audio.
                if answer.status != 200:
                    raise ValueError(f"the server answered {answer.status}")
                answer.read(45)  # The 44-byte WAV header and the first audio byte.
            except Exception as exc:
                error = str(exc) if isinstance(exc, (OSError, ValueError)) else type(exc).__name__
            finally:
                connection.close()
                seconds = round(time.monotonic() - sent, 2)
                generate.last_request = time.monotonic()
                warming.release()
            print(f"Medium voice warm-up {rid}: " + (f"failed after {seconds:g} s: {error}" if error
                  else f"first audio after {seconds:g} s"), file=sys.stderr, flush=True)
            report({"type": "warm", "request": rid, "seconds": seconds, "error": error})
        threading.Thread(target=run, daemon=True).start()

    warming = threading.Lock()  # At most one warm-up in flight.
    generate.problem = generate.last_request = None  # last_request: when the last /tts went out or ended.
    generate.warm = warm
    return generate


def check_words():
    """Self-check speech respellings for WoW Friend, WoW, BiS, clock times and sense spellings on both voice engines."""
    global PRONUNCIATIONS, prompted
    import http.server
    import io
    import tempfile
    scratch = tempfile.TemporaryDirectory()  # Never the owner's file. It is removed at exit, also after a failure.
    saved, PRONUNCIATIONS = PRONUNCIATIONS, type(desk.config_dir())(scratch.name) / "pronunciations.json"
    # The prompt's phonetic corrections hold the voice in use only, and the built-in entries with no file.
    lead = ("Phonetic corrections. Your voice says some words wrong in one sense. In what you say aloud, use the "
            "spellings below, and only in the sense named. ")
    end = " Everywhere else, write the real word. Never mention or explain these spellings.\n\n"
    live = 'only as the adjective, as in "it is live" or "a live demo".'
    assert sense_section("small") == lead + f'Write "lyve" for "live" {live}' + end, sense_section("small")
    assert sense_section("medium") == lead + f"Write \"lie've\" for \"live\" {live}" + end, sense_section("medium")
    assert respell("Best BiS in WoW: Forever and WoW.") == "Best biss in Wow Forever and Wow."
    assert respell("WOW and WoW's bags.") == "Wow and Wow's bags."
    # Every spelling of WoW Friend (plain, possessive, plural) reaches speech as "wow friend(s)".
    wow_friend_cases = (
        ("Open WoWFriend now.", "Open wow friend now."),
        ("Open WowFriend now.", "Open wow friend now."),
        ("Open wowfriend now.", "Open wow friend now."),
        ("Open WOWFRIEND now.", "Open wow friend now."),
        ("Open WoW Friend now.", "Open wow friend now."),
        ("Open Wow Friend now.", "Open wow friend now."),
        ("WoWFriend's strip is fresh.", "wow friend's strip is fresh."),
        ("WoWFriend\u2019s strip is fresh.", "wow friend\u2019s strip is fresh."),
        ("WowFriend's strip is fresh.", "wow friend's strip is fresh."),
        ("wowfriend's strip is fresh.", "wow friend's strip is fresh."),
        ("WoW Friend's strip is fresh.", "wow friend's strip is fresh."),
        ("Wow Friend's strip is fresh.", "wow friend's strip is fresh."),
        ("Both WoWFriends and WowFriends work.", "Both wow friends and wow friends work."),
        ("Both wowfriends and WOWFRIENDS work.", "Both wow friends and wow friends work."),
        ("WoW Friends and Wow Friends' notes.", "wow friends and wow friends' notes."),
        ("WoWFriends' notes and WoWFriends\u2019 strips.", "wow friends' notes and wow friends\u2019 strips."),
        ("Check mywowfriend and wowfriendly too.", "Check mywowfriend and wowfriendly too."),
    )
    for text, want in wow_friend_cases:
        assert respell(text) == want, (text, respell(text), want)
    assert respell("Everystate, everystate, EveryState and EVERYSTATE's Everystates.") == \
        "every state, every state, every state and every state's every states."
    assert respell("Check myeverystate and everystatement.") == "Check myeverystate and everystatement."
    # Clock times are spoken as times, not "six thousand twenty-four". Ratios, URLs, paths and code keep their digits.
    for text, want in (
        ("Meet at 6:24 PM.", "Meet at six twenty-four PM."),
        ("It starts at 6:05.", "It starts at six oh five."),
        ("Dinner at 6:00 PM.", "Dinner at six PM."),
        ("Doors at 18:30.", "Doors at six thirty PM."),
        ("Leave at 08:15.", "Leave at eight fifteen AM."),
        ("Lunch at 12:00.", "Lunch at twelve o'clock."),
        ("By 12:30 tonight.", "By twelve thirty tonight."),
        ("At 0:45 am, then 11:59 P.M. today.", "At twelve forty-five AM, then eleven fifty-nine PM today."),
        ("Call at 6:24 p.m.", "Call at six twenty-four PM."),
        ("Call at 6:24 p.m. Then rest.", "Call at six twenty-four PM. Then rest."),
        ("From 9:15am to 5:45pm (or 10:10).", "From nine fifteen AM to five forty-five PM (or ten ten)."),
        ("Odds are 3:1 and 10:12 odds.", "Odds are 3:1 and 10:12 odds."),
        ("See https://x.io/at/6:24 and http://10.0.0.1:22 now.", "See https://x.io/at/6:24 and http://10.0.0.1:22 now."),
        ("Run `a[6:24]` on line 12:30:45, at 6:24.5 s, or 24:00.", "Run `a[6:24]` on line 12:30:45, at 6:24.5 s, or 24:00."),
        ("Read main.py:12:4 and 6:24x.", "Read main.py:12:4 and 6:24x."),
    ):
        assert respell(text) == want == respell(text, "medium"), (text, respell(text), want)

    # Stand-in check: verify respelled text reaches both medium (Qwen HTTP /tts) and small-voice paths.
    wav_buf = io.BytesIO()
    with wave.open(wav_buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(24000)
        wav.writeframes(b"\x00\x00" * 240)
    wav_bytes = wav_buf.getvalue()
    med_seen, small_seen, med_fail, load_done = [], [], [False], threading.Event()
    loads = []
    small_voice = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            loaded_now = not med_fail[0] if self.path == "/health" else True
            body = json.dumps({"loaded": loaded_now}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if self.path == "/tts":
                med_seen.append(json.loads(raw)["text"])
                if med_fail[0]:
                    self.send_response(503)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(len(wav_bytes)))
                self.end_headers()
                self.wfile.write(wav_bytes)
                return
            if self.path == "/load":
                loads.append((json.loads(raw), self.headers.get("Content-Type")))
            self.do_GET()
            if self.path == "/load":
                load_done.set()

    def small_standin(text, stop, voices=None):
        small_seen.append(respell(text))
        small_voice.append((voices or {}).get("voice"))
        yield b"\x00\x00" * 240

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        gen = medium(f"http://127.0.0.1:{srv.server_address[1]}", "jarvis-poe", 24000, small_standin)
        samples = (
            ("WoWFriend, WowFriend, wowfriend, WoW Friend, Wow Friend, WoWFriend's, WoWFriends, and WoW.",
             "wow friend, wow friend, wow friend, wow friend, wow friend, wow friend's, wow friends, and Wow."),
            ("WoW: Forever with WoW Friend's strip.", "Wow Forever with wow friend's strip."),
            ("Raid at 6:24 PM.", "Raid at six twenty-four PM."),
        )
        for raw, want in samples:
            # Medium voice (desk / phone render) and audition.
            assert b"".join(gen(raw, threading.Event())) and med_seen[-1] == want, med_seen[-1]
            assert b"".join(gen(raw, threading.Event(), {"voice_medium": "velvet-wit", "first_audio": 5}))
            assert med_seen[-1] == want, med_seen[-1]
            # Direct small voice selection.
            assert b"".join(gen(raw, threading.Event(), {"voice": "Miles"})) and small_seen[-1] == want, small_seen[-1]
        # Rook writes the sense spelling, and the plain word reaches the voice as it is.
        assert b"".join(gen("It is lighve now, where I live.", threading.Event()))
        assert med_seen[-1] == "It is lie've now, where I live.", med_seen[-1]  # A retired spelling becomes today's.
        # The owner's pronunciations reach the voice text only. The caller's text, which captions and logs show,
        # stays as written. An engine's own entry wins over a shared one.
        PRONUNCIATIONS.write_text(json.dumps({"words": {"nginx": "engine x", "Nginx Plus": "engine x plus"},
                                              "medium": {"nginx": "engine ex"}}))
        caption = "Nginx is lighve on nginx."
        assert b"".join(gen(caption, threading.Event())) and med_seen[-1] == "Engine ex is lie've on engine ex."
        assert b"".join(gen(caption, threading.Event(), {"voice": "Miles"})) and \
            small_seen[-1] == "Engine x is lyve on engine x.", small_seen[-1]
        assert caption == "Nginx is lighve on nginx." and respell("Nginx Plus", "small") == "Engine x plus"
        # The first sentence goes alone; the rest pack whole up to PACK_LIMIT, and the sentence past it starts anew.
        assert b"".join(gen("Done: the list is in. It landed.", threading.Event()))
        assert med_seen[-2:] == ["Done: the list is in.", "It landed."], med_seen[-2:]
        s = [f"Sentence {i} " + "word " * 18 + "ends." for i in range(9)]  # 106 characters: 4 fit in 500.
        assert b"".join(gen(" ".join(s), threading.Event()))
        assert med_seen[-3:] == [s[0], " ".join(s[1:5]), " ".join(s[5:9])], med_seen[-3:]
        assert pieces(" ".join(s)) == med_seen[-3:] and all(len(p) <= PACK_LIMIT for p in med_seen[-3:])
        # A streamed continuation, whose first sentence was already its own item, packs from its first sentence.
        assert b"".join(gen(" ".join(s), threading.Event(), {"packed": True}))
        assert med_seen[-3:] == [" ".join(s[0:4]), " ".join(s[4:8]), s[8]], med_seen[-3:]
        # Single long sentences over PACK_LIMIT split cleanly at clause punctuation first, then spaces.
        clause_sent = ("First long clause " + "word " * 60).rstrip() + ", " + ("second long clause " + "word " * 60).rstrip() + "."
        split_clauses = pieces(clause_sent)
        assert len(split_clauses) == 2 and all(len(p) <= PACK_LIMIT for p in split_clauses), split_clauses
        assert split_clauses[0].endswith(",") and split_clauses[1].startswith("second long clause"), split_clauses
        long = "word " * 450 + "end."
        long_pieces = pieces(f"Hi. {long} Bye.")
        assert long_pieces[0] == "Hi." and all(len(p) <= PACK_LIMIT for p in long_pieces), long_pieces
        assert " ".join(long_pieces) == f"Hi. {long} Bye."
        # Runaway stream exceeding max_piece_seconds is clipped cleanly with a fade-out and closes its response
        # socket immediately so a locked streaming server releases and serves the next piece without timing out.
        stream_lock = threading.Lock()
        stream_mode = [False]
        runaway_disconnected = [False]
        orig_do_post = Handler.do_POST

        def do_post_runaway(self):
            if not stream_mode[0] or self.path != "/tts":
                return orig_do_post(self)
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            txt = json.loads(raw)["text"]
            med_seen.append(txt)
            with stream_lock:
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.end_headers()
                hdr = (b"RIFF" + struct.pack("<I", 0xFFFFFFFF) + b"WAVEfmt "
                       + struct.pack("<IHHIIHH", 16, 1, 1, 24000, 48000, 2, 16)
                       + b"data" + struct.pack("<I", 0xFFFFFFFF))
                self.wfile.write(hdr)
                self.wfile.flush()
                if txt == "Runaway.":
                    chunk = struct.pack("<h", 12000) * 4000
                    for _ in range(400):  # Streams 4 s unless the client closes its response socket early.
                        try:
                            self.wfile.write(chunk)
                            self.wfile.flush()
                        except OSError:
                            runaway_disconnected[0] = True
                            break
                        time.sleep(0.01)
                else:
                    self.wfile.write(struct.pack("<h", 5000) * 600)
                    self.wfile.flush()

        saved_max = max_piece_seconds
        try:
            Handler.do_POST = do_post_runaway
            stream_mode[0] = True
            globals()["max_piece_seconds"] = lambda _t: 0.05  # 1200 samples = 2400 bytes
            began_clip = time.monotonic()
            clipped = b"".join(gen("Runaway. Next line.", threading.Event()))
            elapsed_clip = time.monotonic() - began_clip
            assert runaway_disconnected[0] is True and elapsed_clip < 1.0, (runaway_disconnected[0], elapsed_clip)
            assert med_seen[-2:] == ["Runaway.", "Next line."], med_seen[-2:]
            assert len(clipped) == 2400 + 1200, len(clipped)
            tail_samples = struct.unpack("<4h", clipped[2400 - 8:2400])
            assert tail_samples[-1] == 0 and abs(tail_samples[0]) < 12000, tail_samples
        finally:
            stream_mode[0] = False
            Handler.do_POST = orig_do_post
            globals()["max_piece_seconds"] = saved_max
        # Each speech item, such as the text between two {step N} marks, is its own call: items never merge.
        assert b"".join(gen("Step one. Its note.", threading.Event()))
        assert b"".join(gen("Step two. Its note.", threading.Event()))
        assert med_seen[-4:] == ["Step one.", "Its note.", "Step two.", "Its note."], med_seen[-4:]
        # Medium-to-small fallback after 503.
        med_fail[0] = True
        for raw, want in samples:
            assert b"".join(gen(raw, threading.Event())) and small_seen[-1] == want, small_seen[-1]
        # The small voice speaks when the medium voice fails: the medium spelling becomes the small one.
        assert b"".join(gen("It is lighve now.", threading.Event())) and small_seen[-1] == "It is lyve now.", small_seen[-1]
        # A male medium voice falls back to the owner's small voice, and a female one to the female small voice.
        assert small_voice[-1] is None, small_voice
        assert load_done.wait(2.0) and loads[0] == ({"voice": "jarvis-poe"}, "application/json"), loads
        for ready in (FEMALE_FALLBACK_VOICE, None):  # None: the female voice could not load at start.
            female = medium(f"http://127.0.0.1:{srv.server_address[1]}", "fireside-alto", 24000, small_standin,
                            female=ready)
            assert b"".join(female("Hello.", threading.Event())) and small_voice[-1] == ready, small_voice
    finally:
        srv.shutdown()
        srv.server_close()

    # Code never guesses a sense: the plain word reaches the voice as it is, on both engines.
    whole = "Skills live inside. It's alive, olive oil lives on, and it is live."
    assert respell(whole) == respell(whole, "medium") == whole, respell(whole)
    # At the voice, a sense spelling of either engine becomes the speaking engine's, whole words only, capital carried.
    assert respell("Lighve, lyve and LIGHVE, not lighvely.") == "Lyve, lyve and Lyve, not lighvely."
    assert respell("Lyve, lighve, lyeve.", "medium") == "Lie've, lie've, lie've."
    assert respell("Lie've, LIE'VE, lie\u2019ve, lyeve and I live here.") == "Lyve, Lyve, lyve, lyve and I live here."
    # The medium spelling holds an apostrophe. A typographic one matches too, and the voice gets the straight one.
    # Other words around an apostrophe stay as they are: "I've", "lie", "lied", "lie's", "lives" and "lively".
    near = "I've lied, lie's a lie, lives, lively, liver, lie'vey, olie've."
    assert respell(f"Lie\u2019ve? LIE'VE, lie've. {near}", "medium") == f"Lie've? Lie've, lie've. {near}"
    assert respell(f"'lie've' {near}") == f"'lyve' {near}" and shown(near) == near
    # Every reader sees the word: both engines' spellings go back to it, whole words only, capital carried.
    assert shown("Lighve now, lyve later, LYVE, lyeve. Lyves and lighvely stay.") == \
        "Live now, live later, Live, live. Lyves and lighvely stay."
    assert shown("Lie've, LIE'VE, lie\u2019ve: I live here.") == "Live, Live, live: I live here."
    # The pronunciations file: whole words only. A word with a capital letter matches only that case, and a
    # lowercase word matches any case. A rewrite applies at the next sentence. A broken file gives no entries.
    PRONUNCIATIONS.write_text(json.dumps({"words": {"SQL": "sequel", "C#": "see sharp", "us": "uss"},
                                          "small": ["not", "a", "map"], "medium": {"SQL": 3}, "_note": "kept",
                                          "senses": {"small": {"live": "life"}, "big": {}}}))
    assert respell("SQL and sql, mySQL, C# and C#s. US and us.") == "Sequel and sql, mySQL, See sharp and C#s. Uss and uss."
    assert respell("SQL", "medium") == "Sequel"
    assert sense_section("small").count("Write") == 1  # The sense entry that is not a map was skipped.
    for broken in (b"{not json", b"[1, 2]", b'{"words": "nginx"}', b"\xff\xfe"):
        PRONUNCIATIONS.write_bytes(broken)
        assert respell("SQL us lighve") == "SQL us lyve", broken
    # "Rook" stays as written on both voices by default; an owner's entry still overrides for its voice.
    assert respell("Rook and rook's.", "medium") == "Rook and rook's." and respell("Rook.") == "Rook."
    PRONUNCIATIONS.write_text(json.dumps({"medium": {"Rook": "ruk"}}))
    assert respell("Rook and rook.", "medium") == "Ruk and rook."
    # Built-in MEDIUM_WORDS apply to the medium voice only; an owner's entry (in any case) or medium_fixes: False wins.
    saved_medium = dict(MEDIUM_WORDS)
    try:
        MEDIUM_WORDS["sample"] = "sahmple"
        _pronounced[:] = [(), {}]
        assert respell("Sample and sample's.", "medium") == "Sahmple and sahmple's." and respell("Sample.") == "Sample."
        PRONUNCIATIONS.write_text(json.dumps({"medium": {"Sample": "samp"}}))
        _pronounced[:] = [(), {}]
        assert respell("Sample and sample.", "medium") == "Samp and sample."
        PRONUNCIATIONS.write_text(json.dumps({"medium_fixes": False}))
        _pronounced[:] = [(), {}]
        assert respell("Sample", "medium") == "Sample"
    finally:
        MEDIUM_WORDS.clear()
        MEDIUM_WORDS.update(saved_medium)
        _pronounced[:] = [(), {}]
    # A word joined to another by an apostrophe is not whole, so no part of "lie've" or "I've" is respelled.
    PRONUNCIATIONS.write_text(json.dumps({"words": {"lie": "lye", "ve": "vee"}, "medium": {"Tear": "teer’d"}}))
    assert read_pronunciations()["medium"]["Tear"] == "teer'd"
    assert respell("It is lie've now. Don't lie. Lie's fine. I've got ve.", "medium") == \
        "It is lie've now. Don't lye. Lye's fine. I've got vee."
    # A shorter sense spelling of the other engine leaves "lie've" whole, and a typographic apostrophe becomes straight.
    PRONUNCIATIONS.write_text(json.dumps({"senses": {"small": {"fib": {"spelling": "lie", "sense": "a lie"},
                                                               "Tear": {"spelling": "TEER\u2019D", "sense": "a drop"}}}}))
    assert respell("It is lie've now.", "medium") == "It is lie've now." and senses("small")["Tear"][0] == "teer'd"
    PRONUNCIATIONS.write_text(json.dumps({"medium": {"WoW": "wow"}, "medium_fixes": False}))
    # A medium spelling from a prompt built earlier becomes the word, since the fixes are off.
    assert respell("WoW BiS is lighve at 6:05.", "medium") == "Wow BiS is live at six oh five."
    assert respell("BiS is lighve.", "small") == "biss is lyve."  # The small voice keeps its fixes.
    assert respell("Rook", "medium") == "Rook"
    assert read_pronunciations()["medium_fixes"] is False
    # With the medium fixes off and no sense entry of the owner's, the medium prompt has no section at all.
    assert sense_section("medium") == "" and "lyve" in sense_section("small")
    # The owner's sense entries: for their engine's prompt, sorted, the same bytes whatever the order in the file.
    tear = {"tear": {"spelling": "teer", "sense": "the noun for a drop from the eye."}}
    bass = {"bass": {"spelling": "bayss", "sense": "the low part in music"}}
    PRONUNCIATIONS.write_text(json.dumps({"medium_fixes": False, "senses": {"medium": tear, "small": bass}}))
    first = sense_section("small")
    assert sense_section("medium") == lead + 'Write "teer" for "tear" only as the noun for a drop from the eye.' + end
    assert first == lead + ('Write "bayss" for "bass" only as the low part in music. '
                            f'Write "lyve" for "live" {live}') + end, first
    PRONUNCIATIONS.write_text(json.dumps({"senses": {"small": bass, "medium": tear}, "medium_fixes": False}, indent=1))
    assert sense_section("small") == first and sense_section("small").encode() == first.encode()
    # The owner's spellings go back to the word for readers, and at the voice they swap as the built-in ones do.
    assert shown("Teer, bayss, lighve.") == "Tear, bass, live."
    assert respell("Teer, bayss and lyve.", "medium") == "Teer, bass and live."
    assert respell("Teer, bayss and lighve.", "small") == "Tear, bayss and lyve."
    # The running prompt's spellings stay known until the next launch, after the file changed or dropped them. The
    # voice gets the current spelling of the word, or the word, and a spelling the file still knows stays as it is.
    launched, prompted = prompted, ("small", {"bass": ("baess", "the low part"), "fern": ("furn", "the plant")})
    assert shown("Baess, furn and bayss.") == "Bass, fern and bass."
    assert unstale("Baess, furn and bayss.") == "Bayss, fern and bayss."
    # A word the launch engine dropped takes the other engine's spelling at the voice, before the plain word.
    prompted = ("small", {"tear": ("tiir", "the noun for a drop from the eye")})
    assert unstale("The tiir.") == "The teer."
    # The longest spelling goes first, whichever list it is in, so no part of it shows.
    prompted = ("small", {"live demo": ("bayss deemo", "a demo shown as it runs")})
    assert shown("A bayss deemo, and bayss.") == "A live demo, and bass."
    prompted = launched
    # A sense word is one word whatever its case, and a spelling matches whatever its case, carrying the capital.
    PRONUNCIATIONS.write_text(json.dumps({"senses": {"small": {"Live": {"spelling": "lyyve", "sense": "the adjective"},
                                                               "Lead": {"spelling": "Ledd", "sense": "the metal"}}}}))
    assert sense_section("small").count("Write") == 2 and 'Write "lyyve" for "Live"' in sense_section("small")
    assert shown("ledd, Ledd, LEDD and lyyve.") == "Lead, Lead, Lead and Live."
    assert respell("The ledd and lyve.") == "The ledd and lyyve."
    # The word shows as the owner typed it, and the voice's own words entry still finds it. A spelling is a sound,
    # so it has no case, and a real word keeps its own case inside a sentence.
    PRONUNCIATIONS.write_text(json.dumps({"words": {"SQL": "sequel", "iPhone": "eye phone"}, "senses": {"small": {
        "iPhone": {"spelling": "eyefone", "sense": "the phone"},
        "SQL": {"spelling": "esskyoo", "sense": "the language"},
        "lead": {"spelling": "Ledd", "sense": "the metal"}}}}))
    assert shown("The eyefone, esskyoo and a ledd pipe.") == "The iPhone, SQL and a lead pipe."
    assert respell("Run esskyoo.", "medium") == "Run Sequel."
    assert 'Write "ledd" for "lead"' in sense_section("small"), sense_section("small")
    # At a sentence start, a lowercase word takes the capital, and a word with a capital of its own keeps its case, so
    # the owner's case-sensitive words entry still finds it.
    assert shown("Ledd melts. Eyefone runs. Esskyoo runs.") == "Lead melts. iPhone runs. SQL runs."
    assert respell("Ledd melts. Eyefone runs. Esskyoo runs.", "medium") == "Lead melts. eye phone runs. Sequel runs."
    PRONUNCIATIONS.unlink()
    assert respell("SQL us") == "SQL us" and not pronunciations("small") and not pronunciations("medium")
    PRONUNCIATIONS = saved
    print("Speech respelling: all checks passed.")


def check_warm():
    """Self-check the silent warm-up through main() and a stand-in medium voice server. Nothing plays."""
    global load
    import http.server
    import io
    seen, small_seen, plays, warm_cfg = [], [], [], {"delay": 0, "status": 200}
    seen_changed, playing, lines, errors = threading.Condition(), threading.Event(), queue.Queue(), []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            body = json.dumps({"loaded": True}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            text = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}").get("text")
            if self.path != "/tts":
                return self.do_GET()
            with seen_changed:
                seen.append((text, self.headers.get("X-Request-Id")))
                seen_changed.notify_all()
            if text == WARM_TEXT:
                time.sleep(warm_cfg["delay"])
                if warm_cfg["status"] != 200:
                    self.send_response(warm_cfg["status"])
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"RIFF\xff\xff\xff\xffWAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 24000, 48000, 2, 16)
                             + b"data\xff\xff\xff\xff" + b"\x00\x00" * 2400)

    class Lines(io.TextIOBase):
        def __init__(self, sink):
            self.sink, self.part = sink, ""

        def write(self, text):
            self.part += text
            *done, self.part = self.part.split("\n")
            for line in done:
                self.sink(line)
            return len(text)

    def small_standin(text, stop, voices=None):
        small_seen.append(text)
        yield b"\x00\x00" * 240

    def fake_play(sample_rate, volume, generate, text, stop, voiced, on_start, on_length, played, levels=None, muted=None,
                  pause_ctrl=None):
        b"".join(generate(text, stop))
        on_start()
        plays.append(text)
        playing.set()
        stop.wait(0.6)  # The item plays for a while. No sound reaches a device.

    def row(match, seconds=5):
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            try:
                line = json.loads(lines.get(timeout=left))
            except queue.Empty:
                break
            if match(line):
                return line
        raise AssertionError("no matching row from speech.py")

    def wait_seen(count):
        with seen_changed:
            assert seen_changed.wait_for(lambda: len(seen) >= count, 5), seen

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    read_fd, write_fd = os.pipe()
    saved = (load, desk.play_pcm, sys.argv, sys.stdin, sys.stdout, sys.stderr)
    gen = medium(f"http://127.0.0.1:{srv.server_address[1]}", "jarvis-poe", 24000, small_standin)
    assert gen.last_request is None
    load, desk.play_pcm, sys.argv = (lambda args: (24000, gen)), fake_play, ["speech.py", "--engine", "qwen"]
    sys.stdin, sys.stdout, sys.stderr = os.fdopen(read_fd), Lines(lines.put), Lines(errors.append)
    runner = threading.Thread(target=main, daemon=True)
    runner.start()
    to_worker = os.fdopen(write_fd, "w")

    def say(**message):
        to_worker.write(json.dumps(message) + "\n")
        to_worker.flush()
    try:
        # 1. A mic open after 60 s idle sends one warm-up; a second mic open right after sends none.
        gen.last_request = time.monotonic() - WARM_IDLE_SECONDS - 1
        say(type="warm")
        say(type="warm")
        warm = row(lambda r: r.get("type") == "warm")
        assert warm["error"] is None and seen == [(WARM_TEXT, warm["request"])], (warm, seen)
        # 2. A mic open after 10 s idle sends none.
        gen.last_request = time.monotonic() - 10
        say(type="warm")
        time.sleep(0.3)
        assert len(seen) == 1 and not plays, (seen, plays)
        # 3. None while speech plays, even when the last request is old.
        say(type="speak", id="s1", text="Playing now.")
        assert playing.wait(5)
        gen.last_request = time.monotonic() - WARM_IDLE_SECONDS - 1
        say(type="warm")
        assert row(lambda r: r.get("id") == "s1" and "event" not in r)["error"] is None
        assert [text for text, _ in seen] == [WARM_TEXT, "Playing now."], seen
        # 4. A slow warm-up never blocks a real request, and the real request's ID reaches the server and the log.
        warm_cfg["delay"] = 1.5
        gen.last_request = time.monotonic() - WARM_IDLE_SECONDS - 1
        say(type="warm")
        wait_seen(3)
        began = time.monotonic()
        say(type="speak", id="s2", text="Real line.")
        spoke = row(lambda r: r.get("id") == "s2" and "event" not in r)
        assert spoke["error"] is None and "medium_voice" not in spoke and time.monotonic() - began < 1.4, spoke
        warm = row(lambda r: r.get("type") == "warm")
        assert warm["error"] is None and warm["seconds"] >= 1.5, warm
        (rid,) = [rid for text, rid in seen if text == "Real line."]
        assert f"Medium voice request {rid}: sent" in errors and any(
            line.startswith(f"Medium voice request {rid}: first audio after ") for line in errors), errors
        assert f"Medium voice warm-up {warm['request']}: first audio after {warm['seconds']:g} s" in errors, errors
        # 5. A failed warm-up is silent: no small voice, no fallback, and the next item still uses the medium voice.
        warm_cfg.update(delay=0, status=500)
        gen.last_request = time.monotonic() - WARM_IDLE_SECONDS - 1
        say(type="warm")
        assert row(lambda r: r.get("type") == "warm")["error"] == "the server answered 500"
        say(type="speak", id="s3", text="Still medium.")
        assert "medium_voice" not in row(lambda r: r.get("id") == "s3" and "event" not in r)
        assert seen[-1][0] == "Still medium." and not small_seen and not [e for e in errors if "fallback" in e], errors
        # Only the three spoken items played. No warm-up reached playback.
        assert plays == ["Playing now.", "Real line.", "Still medium."], plays
        to_worker.close()
        runner.join(5)
        assert not runner.is_alive()
    finally:
        load, desk.play_pcm, sys.argv, sys.stdin, sys.stdout, sys.stderr = saved
        srv.shutdown()
    check_cloud()
    # Verify GPU handover gating: hold=true suppresses POST /load and falls back cleanly to small voice.
    loads_seen = []

    class HoldHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"loaded":false,"hold":true}')

        def do_POST(self):
            loads_seen.append(self.path)
            self.send_response(200)
            self.end_headers()

    hold_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), HoldHandler)
    threading.Thread(target=hold_srv.serve_forever, daemon=True).start()
    try:
        small_out = []
        hold_gen = medium(f"http://127.0.0.1:{hold_srv.server_port}", settings.MEDIUM_VOICES[0], 24000,
                          lambda text, stop, voices=None: (small_out.append(text), iter([b"\x00\x00"]))[1])
        pcm = list(hold_gen("Handover test.", threading.Event()))
        time.sleep(0.05)
        assert pcm == [b"\x00\x00"] and small_out == ["Handover test."] and not loads_seen
    finally:
        hold_srv.shutdown()
    check_pause_worker()
    print("Medium voice warm-up: all checks passed.")


def check_pause_worker():
    """Self-check LevelMeter pause/resume and speech.py main() pause, alarm bypass, render while parked, and stop."""
    global load
    import io
    import tempfile

    # 1. LevelMeter freezes while paused and shifts clock on resume.
    lm_events = []
    lm_stop = threading.Event()
    lm = LevelMeter("lm1", 24000, lm_stop, emit=lm_events.append, latency=0.0, step=0.02)
    loud = struct.pack("<h", 16000) * 2400  # 0.1 s
    lm.push(loud)
    time.sleep(0.03)
    lm.pause()
    count_paused = len(lm_events)
    time.sleep(0.06)
    assert len(lm_events) == count_paused, f"LevelMeter emitted while paused: {lm_events[count_paused:]}"
    lm.resume(frame=960)
    lm.finish()
    time.sleep(0.08)
    lm.close()
    assert len(lm_events) > count_paused, "LevelMeter did not resume emitting"

    # 2. Worker main(): pause -> park -> alarm speaks through -> render succeeds while parked -> unknown ignored -> resume completes.
    class Lines(io.TextIOBase):
        def __init__(self, sink):
            self.sink, self.part = sink, ""

        def write(self, text):
            self.part += text
            *done, self.part = self.part.split("\n")
            for line in done:
                self.sink(line)
            return len(text)

    out_q = queue.Queue()
    parked_ref = [None]
    alarms_played = []

    def stub_gen(text, stop, voices=None):
        yield struct.pack("<h", 4000) * 1200

    def fake_play(sample_rate, volume, generate, text, stop, voiced, on_start, on_length, played, levels=None,
                  muted=None, pause_ctrl=None):
        b"".join(generate(text, stop))
        on_start()
        on_length(1.0)
        played[:] = [24000, 1, 24000]
        if pause_ctrl is None:
            alarms_played.append(text)
            return None
        # Wait briefly for pause command from test.
        with pause_ctrl.cond:
            pause_ctrl.cond.wait_for(lambda: pause_ctrl.paused or stop.is_set(), timeout=2.0)
        if pause_ctrl.paused and not stop.is_set():
            pause_ctrl.ack_paused(12000, sample_rate, time.monotonic())
            pause_ctrl.parked = {"rate": sample_rate}
            parked_ref[0] = pause_ctrl.parked
            return desk.PLAYBACK_PARKED
        return None

    def fake_resume(parked_data, stop, pause_ctrl):
        assert parked_data is parked_ref[0] and parked_data is pause_ctrl.parked
        parked_ref[0] = None
        pause_ctrl.ack_resumed(12000, parked_data["rate"], time.monotonic())
        return None

    def fake_close(parked_data):
        parked_ref[0] = None

    read_fd, write_fd = os.pipe()
    saved = (load, desk.play_pcm, desk.resume_parked, desk.close_parked, sys.argv, sys.stdin, sys.stdout)
    load = lambda _args: (24000, stub_gen)
    desk.play_pcm, desk.resume_parked, desk.close_parked = fake_play, fake_resume, fake_close
    sys.argv = ["speech.py"]
    sys.stdin, sys.stdout = os.fdopen(read_fd), Lines(out_q.put)
    worker = threading.Thread(target=main, daemon=True)
    worker.start()
    writer = os.fdopen(write_fd, "w")

    def tell(**msg):
        writer.write(json.dumps(msg) + "\n")
        writer.flush()

    def expect(pred, timeout=15.0):
        end = time.monotonic() + timeout
        while (left := end - time.monotonic()) > 0:
            row = json.loads(out_q.get(timeout=left))
            if pred(row):
                return row
        raise AssertionError("timed out waiting for speech worker event")

    try:
        with tempfile.TemporaryDirectory() as td:
            render_path = os.path.join(td, "phone.bin")
            tell(type="speak", id="sp1", text="Long paused answer.")
            expect(lambda r: r.get("id") == "sp1" and r.get("event") == "start")
            tell(type="pause", id="sp1", seq=1)
            p_ack = expect(lambda r: r.get("event") == "paused" and r.get("id") == "sp1")
            assert p_ack["seq"] == 1 and p_ack["frame"] == 12000, p_ack
            # Unknown command must be ignored (must NOT stop parked speech).
            tell(type="unknown_future_cmd", foo=1)
            # Plain alarm plays right through parked speech.
            tell(type="speak", id="al1", text="Timer is up.", alarm=True)
            al_done = expect(lambda r: r.get("id") == "al1" and "event" not in r)
            assert al_done.get("alarm") is True and alarms_played == ["Timer is up."], (al_done, alarms_played)
            # Phone render completes while desk speech is parked.
            tell(type="render", id="r1", text="Phone reply.", path=render_path)
            r_done = expect(lambda r: r.get("type") == "render" and r.get("id") == "r1")
            assert r_done.get("error") is None and os.path.isfile(render_path), r_done
            # Resume finishes sp1 cleanly.
            tell(type="resume", id="sp1", seq=2)
            r_ack = expect(lambda r: r.get("event") == "resumed" and r.get("id") == "sp1")
            assert r_ack["seq"] == 2, r_ack
            sp_done = expect(lambda r: r.get("id") == "sp1" and "event" not in r)
            assert sp_done.get("error") is None, sp_done
        writer.close()
        worker.join(5)
        assert not worker.is_alive()
    finally:
        load, desk.play_pcm, desk.resume_parked, desk.close_parked, sys.argv, sys.stdin, sys.stdout = saved


def check_cloud():
    """Self-check cloud() HTTP TTS streaming, audition small-voice bypass, URL safety, and fallbacks."""
    import contextlib
    import http.server
    import io
    requests_seen, small_seen = [], []
    cfg = {"status": 200, "chunks": [b"\x01\x02\x03", b"\x04\x05\x06"]}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            requests_seen.append((self.path, self.headers.get("Authorization"), body))
            if cfg["status"] != 200:
                self.send_response(cfg["status"])
                self.send_header("Content-Length", "4")
                self.end_headers()
                self.wfile.write(b"oops")
                return
            self.send_response(200)
            self.end_headers()
            for part in cfg["chunks"]:
                self.wfile.write(part)
                self.wfile.flush()

    def small_standin(text, stop, voices=None):
        small_seen.append((text, voices))
        yield b"\xaa\xbb"

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{srv.server_address[1]}/v1"
        gen = cloud(base, "sk-test-key", "tts-1", "ash", small_standin, timeout=2.0)
        stop = threading.Event()
        # 1. Loopback HTTP streams 16-bit PCM with odd-byte reassembly and Authorization header.
        out = b"".join(gen("Hello world.", stop))
        assert out == b"\x01\x02\x03\x04\x05\x06", out
        assert len(requests_seen) == 1 and requests_seen[0][0] == "/v1/audio/speech", requests_seen
        assert requests_seen[0][1] == "Bearer sk-test-key", requests_seen
        assert requests_seen[0][2]["model"] == "tts-1" and requests_seen[0][2]["voice"] == "ash"
        assert requests_seen[0][2]["response_format"] == "pcm"
        # 2. Audition / small-voice override honors voices["voice"] without hitting cloud.
        out_small = b"".join(gen("Audition line.", stop, {"voice": "Bryony"}))
        assert out_small == b"\xaa\xbb" and len(requests_seen) == 1, (out_small, requests_seen)
        assert small_seen[-1] == ("Audition line.", {"voice": "Bryony"}), small_seen
        # 3. Non-200 HTTP falls back to small voice.
        cfg["status"] = 500
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            out_err = b"".join(gen("Fallback please.", stop))
        assert out_err == b"\xaa\xbb" and "sk-test-key" not in err.getvalue(), (out_err, err.getvalue())
        cfg["status"] = 200
        # 4. Missing API key falls back to small voice without hitting server.
        before_req = len(requests_seen)
        saved_key = os.environ.pop("OPENAI_API_KEY", None)
        try:
            gen_nokey = cloud(base, "", "tts-1", "ash", small_standin, timeout=2.0)
            assert b"".join(gen_nokey("No key.", stop)) == b"\xaa\xbb"
            assert len(requests_seen) == before_req
        finally:
            if saved_key is not None:
                os.environ["OPENAI_API_KEY"] = saved_key
        # 5. Cleartext non-loopback HTTP, embedded credentials, and bad schemes/ports never leak secrets or connect.
        for bad_url in (
            "http://remote.example/v1",
            "https://user:secretpw@api.openai.com/v1",
            "ftp://user:secretpw@api.openai.com/v1",
            "https://api.openai.com:badport/v1?api_key=secretpw",
        ):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                gen_bad = cloud(bad_url, "sk-test-key", "tts-1", "ash", small_standin, timeout=2.0)
                assert b"".join(gen_bad("Refused.", stop)) == b"\xaa\xbb"
            assert "secretpw" not in err.getvalue() and "sk-test-key" not in err.getvalue(), err.getvalue()
    finally:
        srv.shutdown()


def encode_render(pcm, sample_rate, dest_path, stop, fmt="ogg"):
    """Encode s16le mono PCM to Ogg Opus (32 kbps) or AAC-in-M4A (64 kbps) when ffmpeg is on PATH, else WAV,
    writing mode 0600 to dest_path. Return (content_type, error). Never opens pw-play."""
    if stop.is_set():
        return None, "cancelled"
    if not pcm:
        return None, "No audio was generated."
    dest = str(dest_path)
    tmp = f"{dest}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        ffmpeg = desk.find_tool("ffmpeg")
        if ffmpeg:
            if fmt == "m4a":
                m4a_tmp = f"{tmp}.m4a"
                cmd = [
                    ffmpeg, "-v", "error", "-y", "-f", "s16le", "-ar", str(sample_rate), "-ac", "1", "-i", "pipe:0",
                    "-c:a", "aac", "-b:a", "64k", "-movflags", "+faststart", "-f", "ipod", m4a_tmp,
                ]
                proc = subprocess.Popen(
                    cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    **desk.subprocess_kwargs(),
                )
                try:
                    proc.communicate(pcm, timeout=30)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    try:
                        os.unlink(m4a_tmp)
                    except OSError:
                        pass
                    return None, "ffmpeg timed out while encoding audio."
                if stop.is_set() or proc.returncode != 0 or not os.path.isfile(m4a_tmp):
                    try:
                        os.unlink(m4a_tmp)
                    except OSError:
                        pass
                    return None, "cancelled" if stop.is_set() else "ffmpeg could not encode audio."
                os.chmod(m4a_tmp, 0o600)
                os.replace(m4a_tmp, dest)
                return "audio/mp4", None
            cmd = [
                ffmpeg, "-v", "error", "-f", "s16le", "-ar", str(sample_rate), "-ac", "1", "-i", "pipe:0",
                "-c:a", "libopus", "-b:a", "32k", "-application", "voip", "-f", "ogg", "pipe:1",
            ]
            ctype = "audio/ogg"
            proc = subprocess.Popen(
                cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                **desk.subprocess_kwargs(),
            )
            try:
                out, _ = proc.communicate(pcm, timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                return None, "ffmpeg timed out while encoding audio."
            if stop.is_set():
                return None, "cancelled"
            if proc.returncode != 0 or not out:
                return None, "ffmpeg could not encode audio."
            fd = desk.open_file(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(out)
            os.replace(tmp, dest)
            return ctype, None
        fd = desk.open_file(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as handle:
            with wave.open(handle, "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(sample_rate)
                wav.writeframes(pcm)
        if stop.is_set():
            return None, "cancelled"
        os.replace(tmp, dest)
        return "audio/wav", None
    except Exception as exc:
        return None, f"{type(exc).__name__}"
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check-words", action="store_true", help="Check speech respellings and exit.")
    parser.add_argument("--check-warm", action="store_true", help="Check the medium voice warm-up and exit.")
    parser.add_argument("--engine", choices=("pocket", "phonon", "qwen", "cloud"), default="pocket",
                        help="qwen speaks through the medium voice server; cloud speaks through an OpenAI-compatible "
                             "/audio/speech endpoint (OPENAI_API_KEY + optional OPENAI_BASE_URL), with Phonon fallback.")
    parser.add_argument("--url", help="qwen or cloud. Server or OpenAI-compatible base URL.")
    parser.add_argument("--voice-medium", default=settings.MEDIUM_VOICES[0],
                        help="qwen only. The medium voice server's voice.")
    parser.add_argument("--cloud-model", default="tts-1",
                        help="cloud only. OpenAI-compatible TTS model (default: tts-1).")
    parser.add_argument("--cloud-voice", default="ash",
                        help="cloud only. OpenAI-compatible voice name (default: ash).")
    parser.add_argument("--model", help="Default: english_7m_2026-10 for Pocket TTS, phonon-31m-en for Phonon.")
    parser.add_argument("--voice", help="Default: alba for Pocket TTS, Miles for Phonon.")
    parser.add_argument("--int8", action="store_true", help="Pocket TTS only. Phonon always loads its 8-bit weights.")
    parser.add_argument("--pace", type=float, default=0.0,
                        help="Phonon and qwen. Negative speaks faster, positive slower. It works from about -0.5 to 0.5.")
    parser.add_argument("--temperature", type=float, default=0.3,
                        help="Phonon and qwen. Lower is steadier, higher is more varied. 0 is the same every time on Phonon.")
    parser.add_argument("--volume", type=float, default=0.5, help="Speech volume for pw-play. 0 is silent.")
    args = parser.parse_args()
    if args.check_words or args.check_warm:
        desk.refuse_real_state()
    if args.check_words:
        return check_words()
    if args.check_warm:
        return check_warm()
    sample_rate, generate = load(args)
    lock = threading.Condition()
    speaks = collections.deque()
    alarm_speaks = collections.deque()
    renders = collections.deque()
    render_stops = {}
    active_render_id = None
    active_render_stop = None
    active_pause = None
    parked = None
    eof = False
    busy = False  # The model loop is speaking or rendering an item.
    current = threading.Event()
    alarm_stop = threading.Event()
    muted = threading.Event()
    stdout_lock = threading.Lock()
    encoders = ThreadPoolExecutor(max_workers=2, thread_name_prefix="speech-encode")

    def emit(payload):
        with stdout_lock:
            print(json.dumps(payload), flush=True)

    def emit_done(message, volume, error, played, item_mute, problem, is_alarm=False):
        emit({
            "id": message["id"],
            "volume": volume,
            "error": error,
            "seconds": 0 if item_mute.is_set() else round(max(0, played[2] - played[1]) / sample_rate, 2),
            **({"alarm": True} if is_alarm else {}),
            "muted": item_mute.is_set() or volume <= 0,
            **({"medium_voice": problem} if problem else {}),
        })

    def commands():
        # Desk speak items share the stop event of their generation, so one desk stop skips only queued desk speech.
        # Renders each carry their own stop event, so desk stop never cancels a render and cancel_render never stops speech.
        nonlocal current, alarm_stop, muted, eof
        for line in sys.stdin:
            message = json.loads(line)
            kind = message.get("type")
            reack = None
            warm_now = False
            with lock:
                if kind == "speak":
                    if message.get("alarm"):
                        alarm_speaks.append((message, alarm_stop))
                        if active_render_stop is not None:
                            active_render_stop.set()
                    else:
                        speaks.append((message, current))
                        if active_render_stop is not None and parked is None:
                            active_render_stop.set()
                elif kind == "pause":
                    req_id = message.get("id")
                    seq = int(message.get("seq") or 0)
                    if active_pause is not None and (req_id is None or active_pause["id"] == req_id):
                        ctrl = active_pause["ctrl"]
                        if parked is not None and parked["ctrl"] is ctrl and ctrl.acked_paused:
                            reack = {"event": "paused", "id": active_pause["id"], "seq": seq,
                                     "frame": ctrl.frame, "rate": ctrl.rate or sample_rate, "at": time.monotonic()}
                        else:
                            ctrl.request_pause(seq)
                elif kind == "resume":
                    req_id = message.get("id")
                    seq = int(message.get("seq") or 0)
                    if active_pause is not None and (req_id is None or active_pause["id"] == req_id):
                        active_pause["ctrl"].request_resume(seq)
                        if active_render_stop is not None:
                            active_render_stop.set()
                        if speaks and not muted.is_set() and hasattr(generate, "warm"):
                            warm_now = True
                elif kind == "render":
                    stop = threading.Event()
                    render_stops[message["id"]] = stop
                    renders.append((message, stop))
                elif kind == "mute":
                    if message["on"]:
                        muted.set()
                    elif muted.is_set():
                        muted = threading.Event()  # The playing item keeps its mute even after a quick unmute.
                elif kind == "warm":  # The owner opened the mic. Only an idle medium voice warms up.
                    if not (muted.is_set() or speaks or alarm_speaks or renders or busy or parked is not None) \
                            and hasattr(generate, "warm"):
                        warm_now = True
                elif kind == "cancel_render":
                    rid = message.get("id")
                    if stop := render_stops.get(rid):
                        stop.set()
                        if active_render_stop is not None and active_render_id == rid:
                            active_render_stop.set()
                elif kind == "stop":
                    current.set()
                    current = threading.Event()
                    alarm_stop.set()
                    alarm_stop = threading.Event()
                    if active_pause is not None:
                        active_pause["ctrl"].cancel()
                lock.notify()
            if reack is not None:
                emit(reack)
            if warm_now:
                generate.warm(emit)
        with lock:
            eof = True
            current.set()
            alarm_stop.set()
            if active_pause is not None:
                active_pause["ctrl"].cancel()
            lock.notify()

    def finish_render(rid, pcm, dest_path, seconds, stop, problem=None):
        extra = {"medium_voice": problem} if problem else {}
        try:
            content_type, error = encode_render(pcm, sample_rate, dest_path, stop)
            if error == "cancelled":
                emit({"type": "render", "id": rid, "cancelled": True, "error": "cancelled", **extra})
            elif error:
                emit({"type": "render", "id": rid, "error": error, **extra})
            else:
                emit({"type": "render", "id": rid, "content_type": content_type, "seconds": seconds, "error": None,
                      **extra})
        finally:
            with lock:
                render_stops.pop(rid, None)

    def wait_muted(read, started_at, stop, pause_ctrl):
        """Wait out muted caption reading time, freezing its clock when paused."""
        elapsed = max(0.0, time.monotonic() - started_at)
        last = time.monotonic()
        while not stop.is_set() and elapsed < read:
            if pause_ctrl is not None and pause_ctrl.paused:
                now = time.monotonic()
                pause_ctrl.ack_paused(int(elapsed * sample_rate), sample_rate, now)
                with pause_ctrl.cond:
                    while pause_ctrl.paused and not stop.is_set():
                        pause_ctrl.cond.wait(0.05)
                if stop.is_set():
                    return
                last = time.monotonic()
                pause_ctrl.ack_resumed(int(elapsed * sample_rate), sample_rate, last)
                continue
            rem = read - elapsed
            if rem <= 0:
                break
            stop.wait(min(rem, 0.05))
            now = time.monotonic()
            elapsed += max(0.0, now - last)
            last = now

    threading.Thread(target=commands, daemon=True).start()
    while True:
        pcm = audio = None  # Release the previous clip before the worker waits for another request.
        with lock:
            busy = False
            while True:
                can_stop_parked = parked is not None and (parked["stop"].is_set() or eof)
                can_resume_parked = parked is not None and not parked["ctrl"].paused
                if can_stop_parked or alarm_speaks or renders or can_resume_parked or (parked is None and speaks) or eof:
                    break
                lock.wait()
            busy = True
            if parked is not None and (parked["stop"].is_set() or eof):
                kind = "drop_parked"
                item = parked
                parked = None
                active_pause = None
            elif alarm_speaks:
                kind = "alarm"
                message, stop = alarm_speaks.popleft()
                item_mute = muted
            elif renders:
                kind = "render"
                message, stop = renders.popleft()
            elif parked is not None and not parked["ctrl"].paused:
                kind = "resume_parked"
                item = parked
                parked = None
            elif parked is None and speaks:
                kind = "speak"
                message, stop = speaks.popleft()
                item_mute = muted
            else:
                break
        if kind == "drop_parked":
            desk.close_parked(item["ctrl"].parked)
            item["ctrl"].parked = None
            emit_done(item["message"], item["volume"], None, item["played"], item["item_mute"], item["problem"])
            continue
        if kind == "resume_parked":
            error = None
            try:
                error = desk.resume_parked(item["ctrl"].parked, item["stop"], item["ctrl"])
            except Exception as exc:
                error = str(exc)
            if error == desk.PLAYBACK_PARKED:
                drop_now = False
                with lock:
                    if item["stop"].is_set() or eof:
                        active_pause = None
                        drop_now = True
                    else:
                        parked = item
                if drop_now:
                    desk.close_parked(item["ctrl"].parked)
                    item["ctrl"].parked = None
                    emit_done(item["message"], item["volume"], None, item["played"], item["item_mute"], item["problem"])
                continue
            item["ctrl"].parked = None
            with lock:
                if active_pause is not None and active_pause["ctrl"] is item["ctrl"]:
                    active_pause = None
            emit_done(item["message"], item["volume"], error, item["played"], item["item_mute"], item["problem"])
            continue
        if kind == "render":
            rid = message["id"]
            if stop.is_set():
                with lock:
                    render_stops.pop(rid, None)
                emit({"type": "render", "id": rid, "cancelled": True, "error": "cancelled"})
                continue
            run_stop = threading.Event()
            with lock:
                if alarm_speaks or (parked is None and speaks) or (parked is not None and not parked["ctrl"].paused):
                    renders.appendleft((message, stop))
                    continue
                active_render_id = rid
                active_render_stop = run_stop
                if stop.is_set():
                    run_stop.set()
            pcm = bytearray()
            error = None
            preempted = False
            try:
                for audio in generate(message["text"], run_stop):
                    if stop.is_set():
                        break
                    with lock:
                        if alarm_speaks or (parked is None and speaks) or (parked is not None and not parked["ctrl"].paused):
                            preempted = True
                            run_stop.set()
                            break
                    pcm.extend(audio)
            except Exception as exc:
                error = type(exc).__name__
            finally:
                with lock:
                    if not stop.is_set() and (preempted or run_stop.is_set()):
                        preempted = True
                    active_render_id = None
                    active_render_stop = None
            problem, generate.__dict__["problem"] = getattr(generate, "problem", None), None
            extra = {"medium_voice": problem} if problem else {}
            if stop.is_set():
                with lock:
                    render_stops.pop(rid, None)
                emit({"type": "render", "id": rid, "cancelled": True, "error": "cancelled", **extra})
                continue
            if preempted:
                with lock:
                    renders.appendleft((message, stop))
                continue
            if error:
                with lock:
                    render_stops.pop(rid, None)
                emit({"type": "render", "id": rid, "error": error, **extra})
                continue
            seconds = round(len(pcm) / (2 * sample_rate), 2)
            # Encode off the model loop so a desk speak request queued meanwhile starts immediately.
            encoders.submit(finish_render, rid, pcm, message["path"], seconds, stop, problem)
            continue
        is_alarm = (kind == "alarm")
        error = None
        played = [0, 0, 0]
        started = None
        item_id = message["id"]
        pause_ctrl = None
        if not is_alarm:
            pause_ctrl = desk.PlaybackPause(
                on_paused=lambda seq, frame, rate, at, iid=item_id: emit(
                    {"event": "paused", "id": iid, "seq": seq, "frame": frame, "rate": rate, "at": at}
                ),
                on_resumed=lambda seq, frame, rate, at, iid=item_id: emit(
                    {"event": "resumed", "id": iid, "seq": seq, "frame": frame, "rate": rate, "at": at}
                ),
            )
            with lock:
                active_pause = {"id": item_id, "ctrl": pause_ctrl, "stop": stop}

        def start():
            nonlocal started
            started = time.monotonic()
            emit({"id": item_id, "event": "start", **({"alarm": True} if is_alarm else {}),
                  **({"muted": True} if item_mute.is_set() else {})})

        def length(seconds):
            emit({"id": item_id, "event": "length", "seconds": seconds, **({"alarm": True} if is_alarm else {})})

        volume = message.get("volume", args.volume)
        try:
            if not stop.is_set() and volume > 0 and not item_mute.is_set():
                levels = LevelMeter(item_id, sample_rate, stop, emit=emit)
                error = desk.play_pcm(
                    # An item's own voices, such as an audition line's, reach generate with it.
                    sample_rate, volume, lambda text, stop: generate(text, stop, {**(message.get("voices") or {}), "packed": True}
                                                                     if message.get("packed") else message.get("voices")),
                    message["text"], stop, voiced, start, length, played, levels=levels, muted=item_mute,
                    pause_ctrl=pause_ctrl,
                )
            # A mute stops playback only. Keep the caption until its reading time ends or the owner interrupts.
            if item_mute.is_set() and not stop.is_set() and message.get("volume") != 0:
                read = message.get("read", max(0.4, len(message["text"]) * 0.055))
                if started is None:
                    start()
                length(read)
                wait_muted(read, started, stop, pause_ctrl)
        except Exception as exc:
            error = str(exc)
        problem, generate.__dict__["problem"] = getattr(generate, "problem", None), None
        if not is_alarm and error == desk.PLAYBACK_PARKED:
            park_item = {
                "message": message,
                "stop": stop,
                "item_mute": item_mute,
                "played": played,
                "ctrl": pause_ctrl,
                "volume": volume,
                "problem": problem,
            }
            drop_now = False
            with lock:
                if stop.is_set() or eof:
                    active_pause = None
                    drop_now = True
                else:
                    parked = park_item
            if drop_now:
                desk.close_parked(pause_ctrl.parked)
                pause_ctrl.parked = None
                emit_done(message, volume, None, played, item_mute, problem)
            continue
        if not is_alarm:
            with lock:
                if active_pause is not None and active_pause["ctrl"] is pause_ctrl:
                    active_pause = None
        emit_done(message, volume, error, played, item_mute, problem, is_alarm=is_alarm)
    if parked is not None:
        desk.close_parked(parked["ctrl"].parked)
        parked["ctrl"].parked = None
    encoders.shutdown(wait=True)


if __name__ == "__main__":
    main()
