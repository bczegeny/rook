"""Export the desktop swarm's forms for the phone, from desktop/overlay.py itself.

    scripts/capped env -u WAYLAND_DISPLAY -u DISPLAY /usr/bin/python phone/forms.py            writes phone/forms.json
    scripts/capped env -u WAYLAND_DISPLAY -u DISPLAY /usr/bin/python phone/forms.py --check    fails if it, or the
                                                                    engine's activities.txt, drifts from Linux
    scripts/capped env -u WAYLAND_DISPLAY -u DISPLAY /usr/bin/python phone/forms.py --desktop DIR
                                                                    also draws the desktop's own swarm per state

It imports the overlay as a module and never runs it, so no window opens and nothing plays. The overlay needs the
system Python (PyGObject, cairo). The phone's canvas reads forms.json: each grain's own constants (its spring, delay,
shimmer, brightness, size and tone), and each form's points in the desktop's coordinates. Numbers are packed as
little-endian int16 in base64, at a fixed scale per field, to keep the file small.

The Devs look (the soft gold grains, their sparkles and glow) and the forms it rebuilt in 3D (the loop, the halo with
its rays, the helix) come from desktop/devs_pack.py and themes/devs/manifest.json. Until those are merged, they are
read from the branch DEVS_REF with git show, into a temporary folder, without touching the checkout.
"""

import base64
import json
import random
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "desktop"))
import overlay  # noqa: E402

DEVS_REF = "engine/round1-particles"


def devs_pack():
    """desktop/devs_pack.py with its manifest, from the checkout once merged, else from DEVS_REF."""
    if (HERE.parent / "desktop" / "devs_pack.py").exists():
        import devs_pack as pack
        return pack
    root = Path(tempfile.mkdtemp(prefix="rook-devs-"))
    for path in ("desktop/devs_pack.py", "themes/devs/manifest.json"):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(subprocess.run(["git", "-C", str(HERE.parent), "show", f"{DEVS_REF}:{path}"],
                                                 check=True, capture_output=True).stdout)
    sys.path.insert(0, str(root / "desktop"))
    sys.dont_write_bytecode = True
    import devs_pack as pack
    for path in ("desktop/devs_pack.py", "themes/devs/manifest.json"):
        (root / path).unlink()
    for folder in ("themes/devs", "themes", "desktop", ""):
        (root / folder).rmdir()
    return pack


def devs_forms(pack, n):
    """The forms exported dynamically for the phone: restored flat loop and 3D helix. The desktop has no halo now."""
    seed = lambda name: random.Random(sum(map(ord, name)))
    loop_pts = overlay._form("loop")
    helix = pack.build_helix_3d(n, seed("helix"))
    return {
        "loop": {"type": "loop2", "along": pack_(p[0] for p in loop_pts), "off": pack_(p[1] for p in loop_pts)},
        "helix": {"type": "helix3", "u": pack_((p[2] for p in helix), 10000), "turn": pack_((p[3] > 0 for p in helix), 1),
                  "rung": pack_((p[4] is not None for p in helix), 1), "v": pack_((p[4] or 0 for p in helix)),
                  "oy": pack_(p[5] for p in helix), "oz": pack_(p[6] for p in helix)},
    }


def pack_(values, scale=1000):
    return pack(list(values), scale)

# The phone's forms: the spinning lattice, rook and sphere (the loop and helix come from devs_forms), the
# states' own forms, plain thinking's rotation, and every form an activity takes on the desktop (ACTIVITY_FORMS).
SPIN_FORMS = ["lattice", "rook", "sphere"]


def activities():
    """Each activity's forms as the desktop shows them while thinking, rotations kept. A send's form shows only with
    its fan, so the send tools are left out: the page shows them from the send's own kind."""
    out = {}
    for name, forms in overlay.ACTIVITY_FORMS.items():
        forms = list(forms) if isinstance(forms, tuple) else [forms]
        if not set(forms) & set(overlay.devs_pack.SEND_FORMS):
            out[name] = forms
    return out


def think_forms():
    """Plain thinking's rotation: the anchor, then each of the theme's thinking forms in turn."""
    return [overlay.devs_pack.THINK_ANCHOR, *overlay.devs_pack.THINK_OTHERS]


def still_forms():
    named = [overlay.FORM_FOR_STATE[s] for s in ("transcribing", "permission", "error")]
    named += think_forms() + [f for forms in activities().values() for f in forms]
    return list(dict.fromkeys(f for f in named if f not in SPIN_FORMS))


def pack(values, scale):
    return base64.b64encode(struct.pack(f"<{len(values)}h", *(max(-32767, min(32767, round(v * scale)))
                                                                 for v in values))).decode()


def export():
    scene = overlay.Scene(0.0)
    n = overlay.GRAINS
    forms = {}
    for name in SPIN_FORMS:
        points = overlay._form(name)
        k, dx, dy = overlay.FORM_FIT.get(name, (1.0, 0.0, 0.0))
        forms[name] = {"type": "spin", "spin": overlay.SPIN[name], "fit": [k, dx, dy],
                       "x": pack([p[0] for p in points], 10), "y": pack([p[1] for p in points], 10),
                       "z": pack([p[2] for p in points], 10)}
    for name in still_forms():
        # The desktop's own targets, settled: a flowing send or the hourglass is taken five seconds in, mid-flow.
        scene.state, scene.state_at, scene.form, scene.form_at = "transcribing", -99.0, name, 0.0
        tx, ty, tb = scene._targets(name, 5.0)
        forms[name] = {"type": "still", "x": pack(tx, 10), "y": pack(ty, 10), "b": pack(tb, 1000)}
    devs = devs_pack()
    forms.update(devs_forms(devs, n))
    fresh = overlay.Scene(0.0)
    grains = {"omega": pack(fresh.omega, 1000), "delay": pack(fresh.delay, 1000), "curl": pack(fresh.curl, 1000),
              "freq": pack(fresh.freq, 1000), "phase": pack(fresh.phase, 1000), "base": pack(fresh.base, 1000),
              "size": pack(fresh.size, 1000), "tone": pack(fresh.tone, 1), "blue": pack(fresh.blue_rank, 1000)}
    dark = overlay.THEMES["dark"]
    data = {
        "grains": n, "restEvery": 1,  # The Devs look draws every grain at rest, as the desktop now does.
        "loopPeriod": overlay.LOOP_PERIOD, "tilt": overlay.TILT,
        "thinkTurn": overlay.THINK_TURN, "depthFloor": dark["depth_floor"],
        "tones": [list(t) for t in dark["tones"]], "blueTone": list(dark["blue"]), "spark": list(dark["spark"]),
        "sparkAlpha": dark["spark_alpha"], "ember": list(dark["ember"]),
        "labels": {**overlay.LABELS}, "grain": grains, "forms": forms,
        "activities": activities(), "activityLabels": overlay.ACTIVITY_LABELS, "thinkForms": think_forms(),
        "look": {**devs.LOOK, "world": overlay.WORLD_GLSL}, "meta": {"helix": devs.FORMS_META["helix"]},
    }
    return json.dumps(data, separators=(",", ":")) + "\n"


def check():
    """Mac, Windows and the phone show what Linux shows: forms.json is baked from the desktop's forms as they are now,
    and the native engine's activity table (scripts/particles/reference.py writes it) matches ACTIVITY_FORMS."""
    saved_text = (HERE / "forms.json").read_text()
    fresh_text = export()
    if saved_text != fresh_text:
        saved, fresh = json.loads(saved_text), json.loads(fresh_text)
        has_noto_serif = any(f.get_name() == "Noto Serif" for f in overlay.PangoCairo.FontMap.get_default().list_families())
        if not has_noto_serif:
            # The question glyph uses Noto Serif via Pango; without that OS font, compare every other form byte-for-byte.
            q = fresh["forms"].pop("question", None)
            saved["forms"].pop("question", None)
            assert isinstance(q, dict) and len(base64.b64decode(q["x"])) == overlay.GRAINS * 2, "invalid question form"
        diff_top = [k for k in sorted(set(saved) | set(fresh)) if saved.get(k) != fresh.get(k)]
        diff_forms = [k for k in sorted(set(saved.get("forms", {})) | set(fresh.get("forms", {})))
                      if saved.get("forms", {}).get(k) != fresh.get("forms", {}).get(k)]
        assert not diff_top, f"phone/forms.json is stale (keys={diff_top}, forms={diff_forms}): run phone/forms.py"
    want = []
    for activity, forms in sorted(overlay.ACTIVITY_FORMS.items()):
        forms = overlay.SEND_CYCLE if forms in overlay.devs_pack.SEND_FORMS else forms
        want.append(" ".join([activity, *([forms] if isinstance(forms, str) else forms)]))
    have = (HERE.parent / "scripts" / "particles" / "activities.txt").read_text().splitlines()
    assert have == want, f"scripts/particles/activities.txt differs from ACTIVITY_FORMS: {set(have) ^ set(want)}"
    print("phone forms: forms.json and the engine's activities match the desktop.")


# The desktop's own swarm for each phone state, drawn offscreen on black for the side-by-side comparison.
DESKTOP_STATES = [
    ("resting", [(0.0, {"state": "ready"})], 12.0),
    ("listening", [(0.0, {"state": "ready"}), (0.5, {"state": "listening"})], 2.6),
    ("transcribing", [(0.0, {"state": "listening"}), (1.0, {"state": "transcribing"})], 2.6),
    ("thinking", [(0.0, {"state": "transcribing"}), (0.5, {"state": "thinking"})], 3.0),
    ("thinking-rook", [(0.0, {"state": "transcribing"}), (0.5, {"state": "thinking"})], 6.5),
    ("speaking", [(0.0, {"state": "thinking"}), (0.5, {"state": "speaking"})], 3.0),
    ("sending", [(0.0, {"state": "thinking"}), (0.3, {"state": "thinking", "activity": "t3_thread_send"})], 3.0),
    ("running", [(0.0, {"state": "thinking"}), (0.3, {"state": "thinking", "activity": "Bash"})], 3.0),
]


def desktop(out, scale=3):
    import cairo
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    overlay.FORM_FOR_STATE["listening"] = "helix"  # Listening is the helix on the desktop and the phone.
    for name, script, at in DESKTOP_STATES:
        scene, t = overlay._simulate(script, at, overlay._phrase if name == "listening" else overlay._speech, 0)
        w, h = overlay.ORB_W, overlay.ORB_H
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w * scale, h * scale)
        surface.set_device_scale(scale, scale)
        cr = cairo.Context(surface)
        cr.set_source_rgb(0.043, 0.047, 0.059)  # The phone's background, TERM_BG.
        cr.paint()
        scene.draw_swarm(cr, w, t)
        surface.write_to_png(str(out / f"desktop-{name}.png"))
    print(f"Desktop forms drawn in {out}.")


if __name__ == "__main__":
    if "--check" in sys.argv:
        sys.exit(check())
    out = HERE / "forms.json"
    out.write_text(export())
    print(f"Wrote {out} ({out.stat().st_size // 1024} KiB).")
    if "--desktop" in sys.argv:
        desktop(sys.argv[sys.argv.index("--desktop") + 1])
