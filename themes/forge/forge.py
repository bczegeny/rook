#!/usr/bin/env python3
"""The forge for Rook's own hands: make an icon or a theme in ~/.config/rook/themes, in two commands.

    forge.py new <theme> <icon> [--spin 0.45] < scene.json
        A Devs pack (the default): a flat dust form for the thinking rotation, which sways gently. Standard input is a
        render-tool scene, which becomes 640 grains, or 640 [x, y, z] rows written by hand.
    forge.py new <theme> <icon> --base nova [--think] [--frames 24] [--fps 12] [--layers main,voice] < icon.glsl
        A Nova pack: a shader icon. Standard input is the GLSL.
    forge.py bake <theme> [icon ...] [--show]
        Devs: renders each dust form offscreen, a still and a loop, in about 5 seconds. Nova: bakes the shaders, checks
        that every loop closes (seam) and that nothing touches the cell's edge (edge), and renders a still and a loop.
        Prints the checks and the preview paths. With --show, and only when every check passes, it puts the loop in
        Rook's viewer for the owner.
    forge.py list
        The user's packs and their icons.

Everything it writes stays in ~/.config/rook/themes/<theme>/: Rook never edits its own code. Bakes run headless,
muted and offline, through scripts/capped under the shared heavy-job lock.
"""
import argparse
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path

FORGE = Path(__file__).resolve().parent
ROOT = FORGE.parent.parent
sys.path.insert(0, str(FORGE))
from bake import MAX_ATLAS_SIDE, THEMES, USER_THEMES, is_builtin_or_reserved, safe_user_write_path, user_themes_dir  # noqa: E402

NAME = re.compile(r"[a-z][a-z0-9_-]{0,31}")
LOCK = "/tmp/rook-heavy.lock"
MAX_SHADER = 64 * 1024
MAX_FRAMES = 120


def name(kind, value):
    """Theme and icon names become folder and file names, so they must be plain."""
    if not NAME.fullmatch(value):
        raise SystemExit(f"A {kind} name is lower case letters, digits, - or _, starting with a letter: {value!r}")
    return value


def _user_pack_folder(theme):
    if is_builtin_or_reserved(theme):
        raise SystemExit(f"{theme} is a built-in or reserved theme. Make your own pack, such as {theme}-mine, with --base {theme}.")
    return safe_user_write_path(user_themes_dir() / theme, is_dir=True)


def dust_rows(doc):
    """640 [x, y, z] rows from a render-tool scene, or the rows themselves when they were written by hand."""
    sys.path.insert(0, str(ROOT / "desktop"))
    import pack_player
    if not isinstance(doc, list):
        import render
        if getattr(render, "cairo", None) is None:
            raise SystemExit("Sampling a scene into dust rows needs Cairo. Pass 640 [x, y, z] rows directly or install python3-cairo.")
        scene, errors = render.validate(doc)
        if errors:
            raise SystemExit("\n".join(errors))
        form = render.sample(scene, budget=pack_player.FORM_ROWS, box=116)
        half = pack_player.FORM_HALF
        doc = [[round(max(-half, min(half, v)), 2) for v in (x, y)] + [0.0] for x, y in zip(form["x"], form["y"])]
    problem = pack_player.check_form_rows(doc)
    if problem:
        raise SystemExit(problem)
    return doc


def new(a):
    theme, icon = name("theme", a.theme), name("icon", a.icon)
    folder = _user_pack_folder(theme)
    path = folder / "manifest.json"
    try:
        have = json.loads(path.read_text()) if path.exists() else None
    except Exception:  # Not JSON, or not readable.
        have = []
    if have is not None and not (isinstance(have, dict) and isinstance(have.get("icons"), dict)
                                 and isinstance(have.get("base"), str)):
        raise SystemExit(f"The manifest of {theme} needs a base theme and an icons object. Start a new pack instead.")
    base = name("base", have["base"] if have else a.base or "devs")
    if not (THEMES / base / "manifest.json").exists():
        raise SystemExit(f"There is no built-in theme called {base}.")
    base_m = json.loads((THEMES / base / "manifest.json").read_text())
    if have and ((a.base or base) != base or have.get("kind", "points") != base_m.get("kind", "points")):
        raise SystemExit(f"{theme} is a {have.get('kind', 'points')} pack on {base}. Start a new pack for this icon.")
    if base_m.get("kind") == "points":
        return new_dust(a, theme, icon, folder, path, base)
    layers = [name("layer", x) for x in a.layers.split(",")] if a.layers else ["main"]
    if not (1 <= a.frames <= MAX_FRAMES):
        raise SystemExit(f"--frames must be between 1 and {MAX_FRAMES} (got {a.frames}).")
    if not (1 <= a.fps <= 60):
        raise SystemExit(f"--fps must be between 1 and 60 (got {a.fps}).")
    cell = int(base_m.get("cell", 256))
    side = math.ceil(math.sqrt(a.frames * len(layers))) * cell
    if side > MAX_ATLAS_SIDE:
        raise SystemExit(f"{a.frames} frames x {len(layers)} layers at {cell}px exceeds the {MAX_ATLAS_SIDE}px atlas cap.")
    src = sys.stdin.read(MAX_SHADER + 1)
    if not src.strip() or "vec4 icon(" not in src:
        raise SystemExit("Pipe the shader in on standard input. It must define vec4 icon(vec2 p, float t, int layer).")
    if len(src) > MAX_SHADER:
        raise SystemExit("The shader is over 64 KB. Keep an icon to one small file.")
    icons_dir = folder / "icons"
    shader_path = icons_dir / f"{icon}.glsl"
    safe_user_write_path(icons_dir, is_dir=True)
    safe_user_write_path(shader_path)
    safe_user_write_path(path)
    icons_dir.mkdir(parents=True, exist_ok=True)
    m = json.loads(path.read_text()) if path.exists() else {
        "name": theme, "title": theme.replace("-", " ").title(), "format": 1, "kind": "flipbook", "base": base,
        "cell": cell, "defaults": base_m.get("defaults", {}), "icons": {}, "states": {}}
    shader_path.write_text(src)
    entry = {"src": f"icons/{icon}.glsl", "frames": a.frames, "fps": a.fps}
    if a.layers:
        entry["layers"] = layers
    if a.think:
        entry["think"] = True
    m["icons"][icon] = entry
    path.write_text(json.dumps(m, indent=1) + "\n")
    print(f"Wrote {shader_path} and its entry in {path}.")
    print(f"Next: forge.py bake {theme} {icon} --show")


def new_dust(a, theme, icon, folder, path, base):
    try:
        doc = json.loads(sys.stdin.read(MAX_SHADER + 1))
    except Exception:  # Bad JSON, or JSON nested too deep to read.
        raise SystemExit("Pipe a render-tool scene, or 640 [x, y, z] rows, in on standard input as JSON.")
    if not abs(a.spin) <= 2:
        raise SystemExit("--spin must be a number from -2 to 2.")
    rows = dust_rows(doc)
    form_path = folder / "forms" / f"{icon}.json"
    for target in (folder / "forms", form_path, path):
        safe_user_write_path(target, is_dir=target.name == "forms")
    form_path.parent.mkdir(parents=True, exist_ok=True)
    m = json.loads(path.read_text()) if path.exists() else {
        "name": theme, "title": theme.replace("-", " ").title(), "format": 1, "kind": "points", "base": base,
        "icons": {}, "states": {}}
    form_path.write_text(json.dumps(rows, separators=(",", ":")) + "\n")
    m["icons"][icon] = {"form": f"forms/{icon}.json", "spin": a.spin, "think": True}
    path.write_text(json.dumps(m, indent=1) + "\n")
    print(f"Wrote {form_path} and its entry in {path}.")
    print(f"Next: forge.py bake {theme} {icon} --show")


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def bake(a):
    theme = name("theme", a.theme)
    folder = _user_pack_folder(theme)
    manifest_path = folder / "manifest.json"
    if not manifest_path.exists():
        raise SystemExit(f"There is no pack called {theme} in {user_themes_dir()}. Start one with forge.py new.")
    safe_user_write_path(folder / "baked", is_dir=True)
    safe_user_write_path(folder / "pack.js")
    previews = folder / "previews"
    safe_user_write_path(previews, is_dir=True)
    m = json.loads(manifest_path.read_text())
    icons = [name("icon", i) for i in a.icons] or list(m["icons"])
    for icon in icons:
        safe_user_write_path(previews / f"{icon}.png")
        safe_user_write_path(previews / f"{icon}.webm")
    if os.environ.get("FORGE_LOCKED") != "1":
        # Take the shared lock and the resource cap, then run this same command inside them. Other renders may hold
        # the lock for minutes, so say so first: a silent wait looks like a hang.
        import fcntl
        with open(LOCK, "a") as probe:
            try:
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(probe, fcntl.LOCK_UN)
            except BlockingIOError:
                print("Another render is running. Waiting for it to finish, up to 15 minutes, then baking.", flush=True)
        cmd = ["flock", "-w", "900", LOCK, str(ROOT / "scripts/capped"), sys.executable, __file__, *sys.argv[1:]]
        os.execve("/usr/bin/flock", cmd, {**os.environ, "FORGE_LOCKED": "1"})
    py, ok = sys.executable, True
    previews.mkdir(exist_ok=True)
    if m.get("kind") == "points":
        shown = []
        for icon in icons:
            code, out = run([py, str(FORGE / "dust_preview.py"), theme, icon, str(previews)])
            print(out)
            ok = ok and code == 0
            shown.append((icon, previews / f"{icon}.webm"))
        return show(a, ok, shown)
    code, out = run([py, str(FORGE / "bake.py"), "--user-only", theme, *icons])
    print(out)
    if code != 0:
        ok = False
    code, out = run([py, str(FORGE / "bake.py"), "--user-only", theme, *icons, "--seam"])
    print(out)
    if "SEAM" in out or code != 0:
        ok = False
    shown = []
    for icon in icons:
        still, loop = previews / f"{icon}.png", previews / f"{icon}.webm"
        safe_user_write_path(still)
        safe_user_write_path(loop)
        common = [py, str(FORGE / "preview.py"), theme, "--pack-dir", str(folder)]
        # A still at three voice levels for an icon that answers the voice, else one frame on dark and on light.
        levels = "0,0.5,1" if m["icons"].get(icon, {}).get("voice") else "0"
        run(common + ["levels", "--icon", icon, "--levels", levels, "--scale", "2", "--out", str(still)])
        run(common + ["film", "--icon", icon, "--seconds", "4", "--fps", "24", "--size", "280", "--webm-only",
                      "--chunk", "4", "--out", str(loop)])
        print(f"{icon}: still {still}")
        print(f"{icon}: loop {loop}")
        shown.append((icon, loop))
    return show(a, ok, shown)


def show(a, ok, shown):
    if not ok:
        print("A check failed: fix it and bake again. Nothing was shown.")
        return 1
    print("All checks passed.")
    if a.show and shown:
        icon, loop = shown[-1]
        code, out = run(["/usr/bin/python", str(ROOT / "desktop/relay.py"), "show", str(loop), "--title", f"{icon}, new icon"])
        print(out)
    return 0


def listing(_a):
    if not USER_THEMES.exists():
        print("No packs yet.")
        return
    for folder in sorted(p for p in USER_THEMES.iterdir() if (p / "manifest.json").exists()):
        m = json.loads((folder / "manifest.json").read_text())
        print(f"{folder.name} (on {m.get('base', 'its own')}): {', '.join(m.get('icons', {})) or 'no icons'}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("new")
    n.add_argument("theme")
    n.add_argument("icon")
    n.add_argument("--base", help="a new pack's built-in theme: devs (the default) or nova")
    n.add_argument("--spin", type=float, default=0.45, help="Devs: the pace of its sway, in radians per second")
    n.add_argument("--think", action="store_true", help="join the thinking rotation")
    n.add_argument("--frames", type=int, default=24)
    n.add_argument("--fps", type=int, default=12)
    n.add_argument("--layers", help="comma-separated, such as main,voice")
    b = sub.add_parser("bake")
    b.add_argument("theme")
    b.add_argument("icons", nargs="*")
    b.add_argument("--show", action="store_true")
    sub.add_parser("list")
    a = ap.parse_args()
    return {"new": new, "bake": bake, "list": listing}[a.cmd](a) or 0


if __name__ == "__main__":
    sys.exit(main())
