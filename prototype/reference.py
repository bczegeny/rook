"""Bake static Linux seeds and compare native frames with the 306e50bc GL renderer.

Use a scratch XDG environment on Linux. The standalone native player embeds world.z.
"""
import copy
import os
import struct
import sys
import zlib
from time import perf_counter_ns
from pathlib import Path

if not all(os.environ.get(f"XDG_{kind}_HOME", "").startswith("/tmp/") for kind in ("CACHE", "DATA", "CONFIG", "STATE")):
    sys.exit("Use temporary XDG cache, data, config and state folders under /tmp.")

import cairo
import gi
import gi.repository

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "desktop"))
# The offscreen camera never creates a layer surface.
require = gi.require_version
try:
    require("Gtk4LayerShell", "1.0")
except ValueError:
    gi.repository.Gtk4LayerShell = None
    gi.require_version = lambda name, v: None if name == "Gtk4LayerShell" else require(name, v)
import familiars_capture as cap
from familiars_capture import fm, ov

gi.require_version = require
cap.setup_engine()
names = "Oak Elm Ash Fir Pine Yew Bay Ivy Fig Rye".split()
threads = [(f"t{i}", name, ("star", "whorl", "bell", "pod")[i % 4]) for i, name in enumerate(names)]
state = ov.FlightsState()
flock = cap.orrery_flock(fm.ORRERY, threads, {tid: 2 for tid, *_ in threads},
                         measure=lambda s: state.width(s, fm.NAME_SIZE))
flock.trace_spread = fm.count_scale(10)[1]
flock.spin = 1.
scene = cap.new_scene(768)
scene.handle({"state": "ready"}, 0.)
for tick in range(361):
    scene.step(tick / 60)
    if tick % 6 == 0:
        flock.step(tick / 60)
flock.rows(6.)
flock.step(6.)
flock.rows(6.)
bodies = list(flock.bodies.values())


def bake():
    assert scene.home and scene.rest_dim == 1 and len(scene.idx) == 640
    data = bytearray()

    def put(*values):
        data.extend(struct.pack(f"<{len(values)}f", *values))

    put(scene.intensity, scene.share, ov.PALETTE["size"], scene.size_k)
    for b in bodies:
        sp = b.spec
        roll = sp.tilt if sp.rings == "none" else sp.ring_roll
        put(b.seat, b.phase, b.rhythm, sp.size, sp.lap, sp.moon_at, roll / 4,
            *(m.spec.size for m in b.young), b.name_half, b.behind, b.low)
    # Four vec4s per slot. Unallocated slots preserve gl_InstanceID.
    rows = [(0.,) * 16] * (len(flock.rows(6.)) // 11)
    for i, slot in enumerate(fm.slot_range(flock.trace_slot, fm.TRACE)):
        rows[slot] = (1, 0, i, 0, fm.TAU * i / fm.TRACE + flock.trace_phase, *([0.] * 11))
    for index, b in enumerate(bodies):
        sp = b.spec
        hue = fm.HUES.get(b.family, 0)
        terrain = hue or 1 + int(3 * sp.phase / fm.TAU)
        fixed = fm._still(b.grains, b.mats())
        attenuation = {o // 11: v for o, v in flock._sparks(b)}
        j = 0
        for i, slot in enumerate(fm.slot_range(b.slot, len(b.grains))):
            gx, gy, gz, _, part, _, base, order = b.grains[i]
            held, tone, size = fixed[i]
            tint = fm.WHITE_DUST if hue == 1 else tone
            if isinstance(held, tuple):
                kind = 3 if part == 2 else 4
                geom = held
            else:
                kind = 5
                j += 1
                geom = (j, 0, 0, 0)
                if j % 4 and hue:
                    tint = 4 * hue + (1 if j % 7 else 0) + .999
            rows[slot] = (kind, index, i, order, *geom, size, base, tone, tint, sp.phase, sp.tilt,
                          4 * gx + 3 * gz if kind == 4 else sp.pitch, attenuation.get(i, 1.))
            if not i:
                rows[slot] = (2, index, 0, order, terrain, hue, sp.phase, sp.tilt, *([0.] * 8))
        for k, m in enumerate(b.young):
            ms = m.spec
            body = 10 + 2 * index + k
            pts = fm._moon_grains(ms, m.at[3], m.grains, m.limb)
            for i, slot in enumerate(fm.slot_range(m.slot, m.grains)):
                if not i:
                    rows[slot] = (2, body, 0, 0, terrain, hue, ms.phase, sp.tilt, *([0.] * 8))
                elif i < len(pts):
                    tone = min(2, ms.tone + fm.TONE_LIFT)
                    tinted = (4 * hue + 1.999 if i >= m.limb and hue else
                              fm.WHITE_DUST if hue == 1 else tone)
                    rows[slot] = (6, body, i, i / (m.grains - 1), *pts[i], m.limb, 1, .5, tone, tinted,
                                  ms.phase, 0, 0, fm.SPARK_KEEP if fm._spark(slot) else 1.)
    put(len(rows), 0, 0, 0)
    for i, (along, offset) in enumerate(ov._form("loop")):
        put(along, offset, scene.omega[i], scene.freq[i], scene.phase[i], scene.depth[i], scene.base[i],
            scene.size[i], scene.tone[i], scene.blue_rank[i], 0, 0, scene.x[i], scene.y[i], scene.vx[i], scene.vy[i])
    for row in rows:
        assert len(row) == 16
        put(*row)
    # Cache the same Pango lettering on both platforms, including family label colours.
    for b in bodies:
        ix, iy, iw, _ = state.geometry(b.name, fm.NAME_SIZE)[0]
        put(ix + iw / 2, iy, 0, 0)
    for scale in (1, 2):
        atlas = cairo.ImageSurface(cairo.FORMAT_ARGB32, 256, 80 * scale * 20)
        atlas.set_device_scale(scale, scale)
        cr = cairo.Context(atlas)
        for family in (False, True):
            fm.PLANET_HUES = family
            for i, b in enumerate(bodies):
                sprite = ov._flight_sprite(cr, b.name, scale, fm.NAME_SIZE, color=ov._name_tint(b.family))
                assert sprite.get_width() <= 128 * scale and sprite.get_height() <= 80 * scale
                cr.set_source_surface(sprite, 0, (i + 10 * family) * 80)
                cr.paint()
        data.extend(atlas.get_data())
    (HERE / "world.z").write_bytes(zlib.compress(data, 9))
    print(len(scene.idx), len(rows), flock.nb, flock.ny, scene.intensity, ov.PALETTE["size"])


def benchmark(scale):
    """Measure the old CPU path through GL submission without camera readback or Cairo labels."""
    for name, w, h, cy in (("rest", 192, 112, 56), ("gold", 768, 320, 128), ("family", 768, 320, 128)):
        cam = cap.Camera(w * scale, h * scale, scale, w // 2, cy)
        cam.gl._build = lambda tex, sync, width, height: cam.gl.free.append((tex, sync, (width, height)))
        fm.PLANET_HUES = name == "family"
        sc = copy.copy(scene)
        sc.spring_gl = True
        orbit = copy.deepcopy(flock) if name != "rest" else None
        if orbit:
            orbit.stage = fm.ORRERY
            for b in orbit.bodies.values():
                b.stage = fm.ORRERY
        times = []
        for frame in range(1, 211):
            now = sc.last + 1 / 60
            start = perf_counter_ns()
            sc.step(now)
            rows = []
            if orbit:
                if frame % 60 == 1:
                    orbit.throw("t2", now - 1 / 60)
                if frame in (45, 105):
                    orbit.hover("t2" if frame == 45 else None)
                orbit.step(now)
                rows = orbit.rows(now)
                rows += fm.pulse_rows(orbit, (), now, start=len(rows) // 11)
                orbit.names(now)
            sc.dispatch_gl_rows = lambda _: rows
            cam.gl.draw_main(sc, w, h, (w // 2, cy), scale, None)
            if frame > 30:
                times.append((perf_counter_ns() - start) / 1e6)
        print(name, "GL CPU submit p95 ms", round(sorted(times)[170], 4))
        cam.close()


def compare(directory, scale):
    import numpy as np
    from PIL import Image

    cameras = [cap.Camera(w * scale, h * scale, scale, w // 2, cy)
               for w, h, cy in [(192, 112, 56), (768, 320, 128)]]
    for frame in range(1, 121):
        now = 6 + frame / 60
        if frame % 60 == 1:
            flock.throw("t2", now - 1 / 60)
        if frame in (45, 105):
            flock.hover("t2" if frame == 45 else None)
        scene.step(now)
        flock.step(now)
        rows = flock.rows(now)
        if frame not in (20, 60, 120):
            continue
        loops = np.array([scene.x, scene.y, scene.depth, scene.z, scene.vx, scene.vy]).T
        for name in ("rest", "gold", "family"):
            cam = cameras[int(name != "rest")]
            fm.PLANET_HUES = name == "family"
            rows = flock.rows(now) if name != "rest" else []
            if rows:
                rows += fm.pulse_rows(flock, (), now, start=len(rows) // 11)
            scene.dispatch_gl_rows = lambda _: rows
            cam.ctx.make_current()
            cam.gl.springs_owned = False
            cam.gl.draw_main(scene, cam.W / scale, cam.H / scale, (cam.CX, cam.CY), scale, None)
            image = cairo.ImageSurface.create_for_data(cam.pixels, cairo.FORMAT_ARGB32, cam.W, cam.H)
            image.set_device_scale(scale, scale)
            cr = cairo.Context(image)
            if rows:
                for (text, x, y, a, _, _), family in zip(flock.names(now), flock.name_families):
                    sprite = ov._flight_sprite(cr, text, scale, fm.NAME_SIZE, color=ov._name_tint(family))
                    geo = state.geometry(text, fm.NAME_SIZE)
                    sx, sy = state.corner(geo, x, y, "c")
                    cr.set_source_surface(sprite, cam.CX + round(sx * scale) / scale, cam.CY + round(sy * scale) / scale)
                    cr.paint_with_alpha(a)
            image.flush()
            key = directory / f"{name}-{frame}"
            image.write_to_png(str(key) + "-gl.png")
            native = np.fromfile(key.with_suffix(".bgra"), np.uint8).reshape(cam.H, cam.W, 4)
            ref = np.frombuffer(cam.pixels, np.uint8).reshape(native.shape)
            Image.fromarray(native[:, :, 2::-1]).save(str(key) + "-native.png")
            lit = (native[:, :, 3] > 0) | (ref[:, :, 3] > 0)
            delta = np.abs(native.astype(float) - ref)[lit, :3]
            expected = np.vstack((loops, np.array(rows).reshape(-1, 11)[:, :6]))
            actual = np.fromfile(key.with_suffix(".rows"), "<f4").reshape(-1, 12)[:len(expected)]
            motion = np.linalg.norm(actual[:, :2] - expected[:, :2], axis=1)[expected[:, 2] > .002]
            print(key.name, "lit RGB MAE", round(delta.mean(), 3), "p95", np.percentile(delta, 95),
                  "motion p95/max px", np.round([np.percentile(motion, 95), motion.max()], 5))
    for cam in cameras:
        cam.close()


if __name__ == "__main__":
    if len(sys.argv) == 1:
        bake()
    elif sys.argv[1] == "--bench":
        benchmark(2 if "--2x" in sys.argv else 1)
    else:
        compare(Path(sys.argv[1]), 2 if "--2x" in sys.argv else 1)
