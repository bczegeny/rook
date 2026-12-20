"""Discover, validate and load point theme packs."""

from __future__ import annotations

import json
import math
import os
import re
import stat

_HERE = os.path.dirname(os.path.abspath(__file__))
THEMES_DIR = os.path.normpath(os.path.join(_HERE, "..", "themes"))
DEFAULT_PACK = "devs"
PACK_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
MAX_FONT_FILE_BYTES = 2 * 1024 * 1024  # Max font file a built-in pack's text block may name (2 MiB).

_PACK_CACHE: dict[tuple[str, str, str], dict] = {}


def user_themes_dir() -> str:
    """User's own theme packs folder ($XDG_CONFIG_HOME/rook/themes, default ~/.config/rook/themes)."""
    cfg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.normpath(os.path.join(cfg, "rook", "themes"))


def _contained_dir(root: str, name: str) -> str:
    """Return pack folder inside root; refuse invalid names, symlinked pack folders, or path escapes."""
    if not isinstance(name, str) or not PACK_NAME_RE.fullmatch(name):
        raise ValueError(f"invalid theme pack name '{name}'")
    cand = os.path.join(root, name)
    if os.path.islink(cand):
        raise ValueError(f"pack '{name}' folder may not be a symlink")
    real_root = os.path.realpath(root)
    real_cand = os.path.realpath(cand)
    try:
        inside = os.path.commonpath([real_root, real_cand]) == real_root and real_cand != real_root
    except ValueError:
        inside = False
    if not inside:
        raise ValueError(f"pack '{name}' resolves outside themes directory")
    return real_cand


def _contained_file(pdir: str, rel_path: str, label: str) -> str:
    """Resolve rel_path strictly to a regular file inside pdir (following symlinks); reject absolute paths and escapes."""
    if not isinstance(rel_path, str) or not rel_path or os.path.isabs(rel_path) or "\x00" in rel_path:
        raise ValueError(f"{label} must be a relative path inside the pack")
    real_root = os.path.realpath(pdir)
    real_file = os.path.realpath(os.path.join(real_root, rel_path))
    try:
        inside = os.path.commonpath([real_root, real_file]) == real_root and real_file != real_root
    except ValueError:
        inside = False
    if not inside:
        raise ValueError(f"{label} escapes pack directory")
    try:
        st = os.stat(real_file)
    except OSError as exc:
        raise ValueError(f"{label} missing or unreadable: {exc}") from exc
    if not stat.S_ISREG(st.st_mode):
        raise ValueError(f"{label} must be a regular file")
    return real_file


def _resolve_pack_dir(name: str, themes_dir: str = THEMES_DIR, user_dir: str | None = None) -> tuple[str, bool]:
    """Locate a pack in repo themes_dir first, then user_dir; returns (pack_dir, is_user)."""
    if not isinstance(name, str) or not PACK_NAME_RE.fullmatch(name):
        raise ValueError(f"invalid theme pack name '{name}'")
    repo_cand = os.path.join(themes_dir, name)
    if os.path.exists(repo_cand) or os.path.islink(repo_cand):
        repo = _contained_dir(themes_dir, name)
        if os.path.isfile(os.path.join(repo, "manifest.json")):
            return repo, False
    udir = user_themes_dir() if user_dir is None else user_dir
    if udir:
        upath = os.path.join(udir, name)
        if os.path.exists(upath) or os.path.islink(upath):
            u_real = _contained_dir(udir, name)
            if os.path.isfile(os.path.join(u_real, "manifest.json")):
                return u_real, True
    return repo_cand, False


def list_packs(themes_dir: str = THEMES_DIR, user_dir: str | None = None) -> tuple[str, ...]:
    """Return sorted theme pack names across repo themes/ and ~/.config/rook/themes/."""
    udir = user_themes_dir() if user_dir is None else user_dir
    found: set[str] = set()
    for root in (themes_dir, udir):
        if not root or not os.path.isdir(root):
            continue
        for entry in os.listdir(root):
            if not PACK_NAME_RE.fullmatch(entry):
                continue
            cand = os.path.join(root, entry)
            if os.path.islink(cand):
                continue
            try:
                pdir = _contained_dir(root, entry)
                with open(_contained_file(pdir, "manifest.json", "manifest.json"), encoding="utf-8") as f:
                    manifest = json.load(f)
                if not isinstance(manifest, dict) or manifest.get("kind", "points") != "points":
                    continue
            except (OSError, ValueError):
                continue
            found.add(entry)
    return tuple(sorted(found)) or (DEFAULT_PACK,)


def validate_pack(name: str, themes_dir: str = THEMES_DIR, user_dir: str | None = None) -> dict:
    """Validate the point pack manifest and return it with its base applied."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("theme pack name must be a non-empty string")
    udir = user_themes_dir() if user_dir is None else user_dir
    pdir, is_user = _resolve_pack_dir(name, themes_dir=themes_dir, user_dir=udir)
    mpath = _contained_file(pdir, "manifest.json", f"manifest.json for pack '{name}'")
    try:
        with open(mpath, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError) as exc:
        raise ValueError(f"unreadable manifest.json for pack '{name}': {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"manifest for pack '{name}' must be a JSON object")
    base_name = raw.get("base")
    if base_name is not None:
        if not isinstance(base_name, str) or not base_name.strip() or "/" in base_name or ".." in base_name:
            raise ValueError(f"pack '{name}' has invalid base '{base_name}'")
        base_manifest = os.path.join(themes_dir, base_name, "manifest.json")
        if not os.path.isfile(base_manifest):
            raise ValueError(f"pack '{name}' references unknown base theme '{base_name}'")
    icons = raw.get("icons")
    states = raw.get("states")
    if not isinstance(icons, dict) or not isinstance(states, dict):
        raise ValueError(f"pack '{name}' must define object 'icons' and 'states'")
    tr_raw = raw.get("transition")
    if tr_raw is not None:
        if not isinstance(tr_raw, dict):
            raise ValueError(f"pack '{name}' transition must be an object")
        if "seconds" in tr_raw and float(tr_raw["seconds"]) <= 0:
            raise ValueError(f"pack '{name}' transition.seconds must be positive")
    for st_name, st_val in states.items():
        if not isinstance(st_val, (str, dict)):
            raise ValueError(f"pack '{name}' state '{st_name}' has invalid type")
    return load_pack(name, themes_dir=themes_dir, reload=True, user_dir=udir)


def _load_pack_icons(pdir: str, pack: dict) -> dict:
    icons_raw = pack.get("icons")
    if not isinstance(icons_raw, dict):
        raise ValueError(f"manifest in '{pdir}' missing icons dict")
    for iname, spec in icons_raw.items():
        if not isinstance(spec, dict):
            raise ValueError(f"icon '{iname}' in '{pdir}' must be an object")
    return icons_raw


def load_pack(name: str = DEFAULT_PACK, themes_dir: str = THEMES_DIR, reload: bool = False,
              user_dir: str | None = None) -> dict:
    """Load a theme pack manifest (repo or ~/.config/rook/themes/), resolving its optional base."""
    udir = user_themes_dir() if user_dir is None else user_dir
    key = (themes_dir, udir, name)
    if not reload and key in _PACK_CACHE:
        return _PACK_CACHE[key]
    pdir, _is_user = _resolve_pack_dir(name, themes_dir=themes_dir, user_dir=udir)
    mpath = os.path.join(pdir, "manifest.json")
    with open(mpath, "r", encoding="utf-8") as f:
        raw = json.load(f)
    if not isinstance(raw, dict):
        raise ValueError(f"manifest for '{name}' is not a JSON object")
    raw = {k: v for k, v in raw.items() if not str(k).startswith("_")}  # Keys starting "_" are the loader's own.
    own_icons = _load_pack_icons(pdir, raw)
    base_name = raw.get("base")
    if isinstance(base_name, str) and base_name.strip():
        if base_name == name or "/" in base_name or ".." in base_name:
            raise ValueError(f"invalid base theme '{base_name}' in pack '{name}'")
        base_dir = os.path.join(themes_dir, base_name)
        base_mpath = os.path.join(base_dir, "manifest.json")
        if not os.path.isfile(base_mpath):
            raise ValueError(f"missing base theme '{base_name}' for pack '{name}'")
        with open(base_mpath, "r", encoding="utf-8") as bf:
            base_raw = json.load(bf)
        if not isinstance(base_raw, dict):
            raise ValueError(f"base manifest '{base_name}' is not a JSON object")
        base_raw = {k: v for k, v in base_raw.items() if not str(k).startswith("_")}
        base_icons = _load_pack_icons(base_dir, base_raw)
        pack = dict(base_raw)
        pack.update({k: v for k, v in raw.items() if k not in ("icons", "states", "palette", "transition")})
        # Keep base palette unless user overrides; merge dict palettes cleanly.
        merged_pal = dict(base_raw.get("palette") or {})
        if isinstance(raw.get("palette"), dict):
            merged_pal.update(raw["palette"])
        pack["palette"] = merged_pal
        if isinstance(raw.get("transition"), dict):
            merged_tr = dict(base_raw.get("transition") or {})
            merged_tr.update(raw["transition"])
            pack["transition"] = merged_tr
        merged_icons = dict(base_icons)
        merged_icons.update(own_icons)
        pack["icons"] = merged_icons
        merged_states = dict(base_raw.get("states") or {})
        if isinstance(raw.get("states"), dict):
            merged_states.update(raw["states"])
        pack["states"] = merged_states
        pack["_dir"] = pdir
        pack["_base_dir"] = base_dir
    else:
        pack = dict(raw)
        pack["_dir"] = pdir
        pack["icons"] = own_icons
    if pack.get("kind", "points") != "points":
        raise ValueError(f"unsupported pack kind in '{name}'")
    if not isinstance(pack.get("choreography", ""), str):
        raise ValueError(f"pack '{name}' choreography must be a string")
    pack["_user"] = _is_user
    pack["_own"] = tuple(own_icons)  # The icons this pack's own manifest names, not its base's.
    _PACK_CACHE[key] = pack
    return pack


FORM_ROWS = 640  # A dust form's grains: the dust engine's GRAINS.
FORM_HALF = 62.0  # Half the 124 px form box, in logical px.
MAX_FORM_BYTES = 64 * 1024
MAX_PACK_FORMS = 4  # Dust forms a pack may add to the thinking rotation; Devs has four thinking forms of its own.
MAX_FORM_TRIES = 4 * MAX_PACK_FORMS  # Form files read per pack load, good or bad, so a huge pack cannot stall it.


def _plain(text) -> str:
    """A name from a pack, safe to put in a log line: printable characters only, and short."""
    return "".join(c if c.isprintable() else "?" for c in str(text))[:60]


def check_form_rows(rows) -> str | None:
    """One plain sentence on what is wrong with a dust form's [x, y, z] rows, or None when they are good. It only
    compares numbers, so no value can make it raise."""
    if not isinstance(rows, list) or len(rows) != FORM_ROWS:
        return f"The form has {len(rows) if isinstance(rows, list) else 0} rows, and a form needs exactly {FORM_ROWS}."
    for k, row in enumerate(rows, 1):
        if not (isinstance(row, list) and len(row) == 3 and all(
                isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != math.inf for v in row)):
            return f"Row {k} of the form is not three plain numbers."
        if not all(abs(v) <= FORM_HALF for v in row):
            return f"Row {k} of the form lies outside the 124 px form box."
    return None


def pack_forms(pack: dict) -> tuple[dict, list]:
    """A user dust pack's own forms for the thinking rotation: ({key: (points, spin)}, problems). Each problem is one
    plain sentence, and its icon is left out, so thinking keeps the built-in forms. At most MAX_PACK_FORMS are read."""
    forms, problems, over, tries = {}, [], 0, 0
    if pack.get("kind") != "points" or not pack.get("_user"):
        return forms, problems
    for iname in pack.get("_own", ()):
        spec = pack["icons"].get(iname)
        rel = spec.get("form") if isinstance(spec, dict) and spec.get("think") else None
        if not (isinstance(rel, str) and rel.endswith(".json")):
            problems.append(f"Icon {_plain(iname)} keeps the built-in forms. A dust icon needs a .json form file and "
                            "think set to true.")
            continue
        if len(forms) >= MAX_PACK_FORMS or tries >= MAX_FORM_TRIES:
            over += 1
            continue
        tries += 1
        shown = _plain(rel)
        spin, rows = spec.get("spin", 0.45), None
        try:
            path = _contained_file(pack["_dir"], rel, rel)
            if os.path.getsize(path) > MAX_FORM_BYTES:
                problem = f"The form file {shown} is over {MAX_FORM_BYTES // 1024} KB."
            else:
                with open(path, encoding="utf-8") as f:
                    rows = json.load(f)
                problem = check_form_rows(rows)
        except Exception as exc:  # Every way a form file can fail ends in one sentence, never a dropped pack.
            text = str(exc)
            problem = (f"The form file {shown} is not JSON." if isinstance(exc, (json.JSONDecodeError, UnicodeDecodeError))
                       else f"The form file {shown} is missing." if "missing" in text
                       else f"The form file {shown} is not a file inside the pack folder." if isinstance(exc, ValueError)
                       else f"The form file {shown} cannot be read as a form.")
        if problem is None and not (isinstance(spin, (int, float)) and not isinstance(spin, bool) and abs(spin) <= 2):
            problem = "The icon's spin must be a number from -2 to 2."
        if problem:
            problems.append(f"Icon {_plain(iname)} keeps the built-in forms. {problem}")
            continue
        points = sorted((tuple(map(float, r)) for r in rows), key=lambda p: math.atan2(p[1], p[0]))
        forms[f"pack:{os.path.basename(pack['_dir'])}/{iname}"] = (points, float(spin))
    if over:
        problems.append(f"{over} more icons keep the built-in forms, because a pack holds at most {MAX_PACK_FORMS} "
                        "dust forms.")
    return forms, problems


def pack_font_file(pack: dict) -> str | None:
    """The font file a pack's text block names, checked, or None when it names none. Only a built-in pack may bring
    one, because FreeType parses it inside the overlay: a user pack's "font" is ignored. The file must be a regular
    .ttf or .otf file inside the pack folder, under the size cap, with no symlink on its path. Raises ValueError."""
    text = pack.get("text")
    rel = text.get("font") if isinstance(text, dict) else None
    if rel is None or pack.get("_user", True):
        return None
    pdir = pack.get("_dir")
    if not isinstance(pdir, str) or not isinstance(rel, str) or not rel.lower().endswith((".ttf", ".otf")):
        raise ValueError("text.font must be a .ttf or .otf file inside the pack")
    step = pdir
    for part in rel.split("/"):
        step = os.path.join(step, part)
        if os.path.islink(step):
            raise ValueError("text.font may not be or pass through a symlink")
    path = _contained_file(pdir, rel, "text.font")
    if os.path.getsize(path) > MAX_FONT_FILE_BYTES:
        raise ValueError(f"text.font is larger than {MAX_FONT_FILE_BYTES} bytes")
    return path


def _hex_rgb(code: str, fallback: tuple[float, float, float]) -> tuple[float, float, float]:
    s = (code or "").strip().lstrip("#")
    if len(s) == 6:
        try:
            return int(s[0:2], 16) / 255.0, int(s[2:4], 16) / 255.0, int(s[4:6], 16) / 255.0
        except ValueError:
            pass
    return fallback


# The activities that show the "find" state: file search tools, search commands, and WoW waypoints.
FIND_ACTIVITIES = ("Grep", "Glob", "find", "waypoint")
