"""The file baseline: what fed the agent's instructions when its session started, so a later change can reach it by a
turn note in place of a restart.

Rook splits the inputs of its agent's instructions into two classes.

Fixed inputs are baked into the system prompt, and no note can replace them: the standing prompt in code, the house
style, the slot layout, the tool list, the harness, model and effort, the owner's name and pronouns, and the Antigravity
guard policy. One hash, fixed_hash, covers them all. A change to any of them still needs a new session.

Replaceable inputs arrive again by note: the owner's personality file, the owner's own AGENTS.md for Rook, the sense
spellings, the plugins' prompt text, and every skill, built in or the owner's own. Each is (path, digest, label). The
preferences file is left out on purpose: Companion.submit already compares its stamp each turn and sends its new text
once (prefs_update), so a baseline note would only say it twice.

Rook takes the baseline when it launches its agent, keeps it in memory, and writes it to the runtime folder, so a warm
restart can read fixed_hash and the replaceable inputs. Standard library only.
"""
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import time

import desk

FILE = "rook-baseline.json"  # In the runtime folder, beside rook-started.json.
PRELOADED = ("skill:delegate", "owner-skill:workspace")  # Setup turn and post-compaction reload carry these bodies.
ABOUT_LIMIT = 300  # Characters of a skill's description in a note: enough to tell what it does.
_STAMPS = {}  # path -> ((mtime_ns, size, ino), sha256): a file is read again only when its stat changes.


@dataclass(frozen=True)
class Input:
    """One replaceable input: where it is, a digest of what it holds, and what it is in words."""
    path: str
    digest: str
    label: str = ""  # A skill's description, or a short name for a file.


@dataclass(frozen=True)
class Baseline:
    fixed_hash: str
    files: dict = field(default_factory=dict)  # key -> Input
    at: float = 0.0

    def as_dict(self):
        return {"fixed_hash": self.fixed_hash, "at": self.at,
                "files": {key: [item.path, item.digest, item.label] for key, item in sorted(self.files.items())}}


@dataclass(frozen=True)
class Change:
    key: str
    kind: str  # "added", "changed" or "removed"
    item: Input  # The new input, or the old one when removed.


def text_digest(text):
    return hashlib.sha256(str(text).encode("utf-8", "surrogateescape")).hexdigest()


def fixed_hash(parts):
    """One hash over the fixed inputs, given as {name: text}. Any change in any part changes it."""
    return text_digest(json.dumps({name: str(value) for name, value in parts.items()}, sort_keys=True))


def file_digest(path):
    """The sha256 of a file's bytes, or "" when it is missing or unreadable. The bytes are read again only when the
    file's stat changes, so a compare on every turn costs one stat a file."""
    try:
        st = os.stat(path)
        stamp = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
        if (kept := _STAMPS.get(str(path))) and kept[0] == stamp:
            return kept[1]
        with open(path, "rb") as file:
            digest = hashlib.sha256(file.read()).hexdigest()
    except OSError:
        _STAMPS.pop(str(path), None)
        return ""
    _STAMPS[str(path)] = (stamp, digest)
    return digest


def folder_digest(folder):
    """One digest over every file in a skill folder, by relative path and content. "" when it has no SKILL.md."""
    folder = Path(folder)
    if not (folder / "SKILL.md").is_file():
        return ""
    whole = hashlib.sha256()
    for top, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for name in sorted(files):
            path = Path(top) / name
            whole.update(f"{path.relative_to(folder)}\0{file_digest(path)}\0".encode("utf-8", "surrogateescape"))
    return whole.hexdigest()


_BLOCK_SCALAR_RE = re.compile(r"^[>|][+-]?[1-9]?[+-]?(?:\s+#.*)?$")


def _unquote_yaml_scalar(value):
    text = value.strip()
    if len(text) >= 2 and text[0] == '"' and text[-1] == '"':
        return text[1:-1].replace('\\"', '"').replace("\\\\", "\\").strip()
    if len(text) >= 2 and text[0] == "'" and text[-1] == "'":
        return text[1:-1].replace("''", "'").strip()
    return text


def frontmatter_description(text):
    """Extract a SKILL.md YAML frontmatter description on one clean line, including multiline >, >-, |, |- blocks."""
    lines = str(text or "").splitlines()
    if not lines or lines[0].strip() != "---":
        return ""
    front = []
    for line in lines[1:]:
        if line.strip() in ("---", "..."):
            break
        front.append(line)
    else:
        return ""
    for idx, line in enumerate(front):
        match = re.match(r"^description:[ \t]*(.*)$", line)
        if not match:
            continue
        rest = match.group(1).strip()
        if not rest or _BLOCK_SCALAR_RE.match(rest):
            parts = []
            for cont in front[idx + 1:]:
                if not cont.strip():
                    continue
                if cont[0] not in (" ", "\t"):
                    break
                parts.append(cont.strip())
            return " ".join(" ".join(parts).split())
        # Single-line scalar, optionally continued on indented lines.
        parts = [rest]
        for cont in front[idx + 1:]:
            if not cont.strip() or cont[0] not in (" ", "\t"):
                break
            parts.append(cont.strip())
        joined = _unquote_yaml_scalar(" ".join(parts))
        return " ".join(joined.split())
    return ""


def skill_about(skill_md):
    """A skill's frontmatter description on one line, cut at ABOUT_LIMIT, or "" when it has none."""
    try:
        with open(skill_md, encoding="utf-8", errors="replace") as file:
            head = file.read(8192)
    except OSError:
        return ""
    about = frontmatter_description(head)
    return about[:ABOUT_LIMIT].rstrip() + ("..." if len(about) > ABOUT_LIMIT else "")


def skills(folders, prefix, shown=None):
    """{prefix:name: Input} for every skill folder in folders, first folder first. shown maps a skill name to the path
    the agent should read, such as its rendered copy; any other skill names its own SKILL.md."""
    found = {}
    for folder in folders:
        try:
            entries = sorted(Path(folder).iterdir())
        except OSError:
            continue
        for entry in entries:
            key = f"{prefix}:{entry.name}"
            if entry.name.startswith(".") or key in found or not (digest := folder_digest(entry)):
                continue
            path = (shown or {}).get(entry.name) or entry / "SKILL.md"
            found[key] = Input(str(path), digest, skill_about(entry / "SKILL.md"))
    return found


def diff(before, after):
    """The changes from one {key: Input} to the next, as Change records in key order."""
    changes = []
    for key in sorted(before.keys() | after.keys()):
        old, new = before.get(key), after.get(key)
        if old is None:
            changes.append(Change(key, "added", new))
        elif new is None:
            changes.append(Change(key, "removed", old))
        elif old.digest != new.digest:
            changes.append(Change(key, "changed", new))
    return changes


def _what(key, item):
    kind, _, name = key.partition(":")
    about = f" It says: {item.label}" if item.label and kind.endswith("skill") else ""
    if kind == "skill":
        return f'Your built-in skill "{name}"', about
    if kind in ("owner-skill", "plugin-skill"):
        return f'Your skill "{name}"', about
    if kind == "plugin":
        plugin, _, slot = name.partition(":")
        return f"The {plugin} plugin's prompt text for its {slot} part", ""
    return {"personality": "Your personality notes", "agents_md": "Your own instructions file, AGENTS.md",
            "senses": "Your phonetic corrections, the senses part of the pronunciations file"}.get(key, key), ""


def note(change):
    """One turn note for a change: what it is, its path, and for a skill its description. Never the file's body: the
    agent reads the file itself, so a half-saved file costs at most a second note."""
    what, about = _what(change.key, change.item)
    path = change.item.path
    if change.kind == "removed":
        return f"{path} is gone. It held {what[0].lower()}{what[1:]}. Do not use it, or anything you read from it before."
    if change.kind == "added":
        tail = (" It may not show in your skill list until your next start, so read that file to use it."
                if change.key.split(":")[0].endswith("skill") else " Read it now.")
        return f"{what} is new, at {path}.{about}{tail}"
    stale = (" The copy loaded in your setup turn is stale: read the file again before you follow it."
             if change.key in PRELOADED else " Read it again before you use it.")
    return f"{what} changed, at {path}. It replaces what your prompt holds from that file.{about}{stale}"


def compact_reload(body):
    """Wrap fresh preloaded skill bodies for the first turn after context compaction, or "" when none loaded."""
    body = (body or "").strip()
    if not body:
        return ""
    return "Context was compacted, so your preloaded skills were reloaded fresh below.\n\n" + body


def save(baseline, path):
    """Write the baseline atomically, private to the owner. A failure leaves the last one and returns False."""
    path = Path(path)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with os.fdopen(desk.open_file(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as out:
            json.dump(baseline.as_dict(), out)
        os.replace(temp, path)
    except OSError:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        return False
    return True


def load(path):
    """The baseline written at path, or None when there is none or it does not read."""
    try:
        data = json.loads(Path(path).read_text())
        return Baseline(str(data["fixed_hash"]), {key: Input(*map(str, value)) for key, value in data["files"].items()},
                        float(data.get("at", 0)))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def take(fixed, files, at=None):
    return Baseline(fixed_hash(fixed), dict(files), time.time() if at is None else at)
