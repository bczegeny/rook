"""Clips, stills and checks for the Familiars prototype (familiars.py), captured offscreen as docs/banner/capture.py
does: the overlay's real Scene and dust engine in a surfaceless EGL context, so no window opens. The Familiars' grains
join the engine's own extra rows (beside the send fan's), and their names are the fan's Filament lettering.

Run from the repo root, under scripts/capped with scratch XDG folders and no display (see AGENTS.md):
  /usr/bin/python desktop/familiars_capture.py check            the motion limits and the tick cost, no GL
  /usr/bin/python desktop/familiars_capture.py life OUT [T ...]  the 12 s life clip (frames, or stills at T seconds)
  /usr/bin/python desktop/familiars_capture.py orrery OUT [T ...] the 8 s six-thread companion clip
  /usr/bin/python desktop/familiars_capture.py sheet OUT         the still sheet: families at 1:1 and 4x, 3, 6, 10
"""
import copy
import ctypes
import json
import math
import os
import random
import subprocess
import sys
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
if __name__ == "__main__" and sys.argv[1:2] in ([], ["check"], ["core"], ["seats"], ["haze"], ["planets"], ["visible"]):
    import desk  # The checks refuse before overlay's import writes caches; the renders go on.
    desk.refuse_real_state()
import cairo  # noqa: E402
import familiars as fm  # noqa: E402
import overlay as ov  # noqa: E402

FPS = 60
ORIGIN = {"c": "centre", "l": "left", "r": "right"}  # Where a name's dust reveal spreads from, by its anchor.
NAMES = {"opus": "Tech", "neon": "Neon Review", "sol": "Feed", "herdr": "Herdr Pane", "pi": "Pi Agent"}


def egl_context():
    """A GL 4.4 core context with no surface, as docs/banner/capture.py makes it."""
    egl = ctypes.CDLL("libEGL.so.1")
    egl.eglGetPlatformDisplay.restype = egl.eglCreateContext.restype = ctypes.c_void_p
    egl.eglGetPlatformDisplay.argtypes = [ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    egl.eglInitialize.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    egl.eglChooseConfig.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
    egl.eglCreateContext.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    egl.eglMakeCurrent.argtypes = [ctypes.c_void_p] * 4
    dpy = egl.eglGetPlatformDisplay(0x31DD, None, None)
    cfg, n = ctypes.c_void_p(), ctypes.c_int()
    assert dpy and egl.eglInitialize(dpy, None, None) and egl.eglBindAPI(0x30A2) and egl.eglChooseConfig(
        dpy, (ctypes.c_int * 5)(0x3040, 8, 0x3033, 0, 0x3038), ctypes.byref(cfg), 1, ctypes.byref(n)) and n.value
    context = egl.eglCreateContext(dpy, cfg, None, (ctypes.c_int * 7)(0x3098, 4, 0x30FB, 4, 0x30FD, 1, 0x3038))
    assert context, "no GL 4.4 core context"
    return types.SimpleNamespace(make_current=lambda: egl.eglMakeCurrent(dpy, None, None, context),
                                 clear_current=lambda: egl.eglMakeCurrent(dpy, None, None, None))


THEME = os.environ.get("FAM_THEME", "dark")  # "light" draws the light theme's ink-gold rows on paper.


def setup_engine():
    ov._use_theme("dark")
    with open(os.path.join(HERE, "..", "themes", "devs", "manifest.json")) as f:
        pack = json.load(f)
    ov._use_pack_text(pack)  # The Devs pack's Filament lettering, as the live overlay has it.
    assert ov.LETTERING, "no Filament lettering"
    global FILAMENT
    FILAMENT = ov.LETTERING
    if THEME != "dark":  # The light theme's grains; the stills keep the Filament names only to place them.
        ov._use_theme(THEME)
    ov.FORM_FOR_STATE["listening"] = "helix"
    ov._paint_reveal_rows = lambda *_: None  # The GL frame draws the reveal grains.


class Camera:
    """One windowless frame size: W x H pixels at SCALE, the presence centred at (CX, CY) logical pixels."""
    def __init__(self, w, h, scale, cx, cy):
        self.W, self.H, self.SCALE, self.CX, self.CY = w, h, scale, cx, cy
        self.ctx = egl_context()
        self.ctx.make_current()
        self.gl = ov._DustGL(None, self.ctx)
        self.read = ctypes.CDLL("libOpenGL.so.0").glReadPixels
        self.pixels = bytearray(w * h * 4)
        gl, pixels = self.gl, self.pixels

        def build(tex, sync, bw, bh):
            assert (bw, bh) == (w, h), (bw, bh)
            gl.gl.BindFramebuffer(0x8D40, gl.out_fbo)
            self.read(0, 0, bw, bh, 0x80E1, 0x1401, (ctypes.c_char * len(pixels)).from_buffer(pixels))
            gl.free.append((tex, sync, (bw, bh)))
        gl._build = build
        self.sprites = {}
        self.hide_mark = None
        self.name_grow = 1.0
        self.no_head = False
        self.extra_rows = []  # Rows drawn with the flights' (a probe).

    def measure(self, name):
        """A name's ink width in logical px, in the stage's lettering."""
        return self._name(name, 0.0, 0.0)[1][0][2]

    def measure_label(self, text):
        """A label's ink width in logical px (the landed and detail lines)."""
        return self._name(text, 0.0, 0.0, "c", "label")[1][0][2]

    def frame(self, sc, flock, now, extra_names=()):
        """The frame at now as a Cairo image: the engine's dust with the Familiars' grains, then the labels, the
        fan's names and the Familiars' names in Filament lettering."""
        scale = self.SCALE
        names = [n + ("name",) for n in flock.names(now)] if flock else []
        cuts = list(flock.name_cuts) if flock else []
        if flock:
            parts = flock.landed_parts(now)
            names += [p[:6] + ("landed",) for p in parts]
            cuts += [p[6] for p in parts]
            names += [n + ("label",) for n in flock.details(now)]
        names += [n + ("label",) for n in extra_names]
        cuts += [None] * (len(names) - len(cuts))
        names = [n[:4] + ((-1.0,) if cut is not None else n[4:5]) + n[5:] for n, cut in zip(names, cuts)]  # No reveal.
        reveal = []
        for name, x, top, a, t_r, anchor, kind in names:
            sprite, geo, sx, sy = self._name(name, x, top, anchor, kind)
            if 0.0 <= t_r < ov.REVEAL_SECONDS:
                reveal += ov._reveal_rows(geo, t_r, ORIGIN[anchor], sx, sy)
        if flock:
            flock.light = THEME == "light"
        rows = flock.rows(now) if flock else []
        if flock:
            rows += fm.pulse_rows(flock, [], now, None, len(rows) // 11) + self.extra_rows
            if sc.form == "loop" and sc.prev == "loop":  # The stand-in rides the loop's path: never a loop not shown.
                rows += shimmer_rows(flock, now)
        orig = type(sc).dispatch_gl_rows

        def engine(n=None):
            eng = orig(sc, n)
            if self.no_head:  # The strand that becomes a familiar draws no lit head (its 14 px row): no orb.
                eng = [v for i in range(0, len(eng), 11) if eng[i + 6] != 14.0 for v in eng[i:i + 11]]
            return rows + eng + reveal
        sc.dispatch_gl_rows = engine
        self.gl.draw_main(sc, self.W / scale, self.H / scale, (self.CX, self.CY), scale,
                          sc.main_scrim(scale, self.CX, self.CY))
        del sc.dispatch_gl_rows
        dust = cairo.ImageSurface.create_for_data(self.pixels, cairo.FORMAT_ARGB32, self.W, self.H, self.W * 4)
        dust.set_device_scale(scale, scale)
        image = cairo.ImageSurface(cairo.FORMAT_RGB24, self.W, self.H)
        image.set_device_scale(scale, scale)
        cr = cairo.Context(image)
        if THEME == "light":
            cr.set_source_rgb(0.95, 0.93, 0.89)  # Paper, as a light desktop shows it.
            cr.paint()
        cr.set_source_surface(dust, 0, 0)
        cr.paint()
        sc._label(cr, self.CX, self.CY)
        if self.hide_mark is not None:
            # A thread that becomes a familiar needs no outcome mark: its body is the mark. The build would skip the
            # mark for such a row; this prototype only clips it out round the strand's end.
            cr.save()
            cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
            cr.rectangle(0, 0, self.W / scale, self.H / scale)
            cr.arc(self.CX + self.hide_mark[0], self.CY + self.hide_mark[1], 22.0, 0, 2 * math.pi)
            cr.clip()
            sc.draw_dispatch_overlay(cr, self.CX, self.CY, now)
            cr.restore()
        else:
            sc.draw_dispatch_overlay(cr, self.CX, self.CY, now)
        for (name, x, top, a, t_r, anchor, kind), cut in zip(names, cuts):
            sprite, geo, sx, sy = self._name(name, x, top, anchor, kind)
            px, py = self.CX + sx, self.CY + sy
            cr.set_source_surface(sprite, px, py)
            if cut is not None:  # Cut at its room: it fades out over its last NAME_FADE px, with no ellipsis.
                end = px + geo[0][0] + cut
                fade = cairo.LinearGradient(end - fm.NAME_FADE, 0, end, 0)
                fade.add_color_stop_rgba(0, 0, 0, 0, a)
                fade.add_color_stop_rgba(1, 0, 0, 0, 0)
                fade.set_extend(cairo.EXTEND_PAD)
                cr.mask(fade)
            elif 0.0 <= t_r < ov.REVEAL_SECONDS:
                cr.mask(ov._reveal_mask(geo[0], t_r, ORIGIN[anchor], px, py, a))
            else:
                cr.paint_with_alpha(a)
        return image

    def _name(self, name, x, top, anchor="c", kind="name"):
        ov.LETTERING = ov.LETTERING or FILAMENT  # A new light-theme scene drops the pack's lettering.
        key = (name, kind)
        if key not in self.sprites:
            probe = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1))
            # Landed lines: smaller labels. Names: NAME_SIZE of the stage's lettering, so the bodies lead.
            grow = self.name_grow * (fm.LANDED_SCALE if kind == "landed" else fm.NAME_SIZE if kind == "name" else 1.0)
            kind = "label" if kind == "landed" else kind
            text = ov._cased(name, kind)  # The whole name: no ellipsis inside a name.
            sprite = ov._lettering_sprite(probe, text, self.SCALE, kind, None, grow)[0]
            k = ov.LETTERING[kind]
            geo = ov._type_geometry(text, ov._grown(k["font"], grow), k["spacing"] * grow)
            self.sprites[key] = (sprite, geo)
        sprite, geo = self.sprites[key]
        ix, iy, iw, ih = geo[0]
        if anchor == "c":  # Centred on x, its ink's top at top.
            return sprite, geo, round(x - ix - iw / 2), round(top - iy)
        # Its ink starts (l) or ends (r) at x, centred on the height top.
        return sprite, geo, round(x - ix if anchor == "l" else x - ix - iw), round(top - iy - ih / 2)

    def close(self):
        self.ctx.clear_current()


def new_scene(width_logical):
    sc = ov.Scene(0.0)
    sc.lift, sc.rest_pad, sc.monitor_width = 0, ov.ORB / 2, width_logical
    return sc


def strand_end(sc, now):
    """The send strand's far end and its direction back toward the device, about the presence centre."""
    ds = sc.dispatch
    row = ds.rows[0]
    path = ds.row_path(row)
    ex, ey = ds._at3(path, 1.0)
    bx, by = ds._at3(path, 0.9)
    y_off = sc.dispatch_y_offset()
    d = math.hypot(ex - bx, ey - by) or 1.0
    return (ex, ey + y_off), ((bx - ex) / d, (by - ey) / d)


# ---------------------------------------------------------------------------------------------------------------------
# Scripts. Each is (scene script, events, length): scene messages at clip seconds, and Familiars events as callables.
# ---------------------------------------------------------------------------------------------------------------------

LIFE_PRE = 3.2  # Seconds of scene before the clip: the loop rests, then the send form assembles.


def life_script():
    S = -2.4  # The send form starts here; its strand fires about 2.43 s later, near the clip's start.
    scene = [(-LIFE_PRE, {"state": "ready"}), (S - 0.1, {"state": "thinking"}), (S, {"activity": "t3_thread_send"}),
             (S + 0.05, {"send": [{"id": "t0", "name": "Tech", "launch": True}]}),
             (0.9, {"send": [{"id": "t0", "outcome": "landed"}]}), (1.0, {"state": "ready"})]
    events = [
        (0.52, "birth", "t0", "Tech", "opus", 0.7),  # It takes a seat on the near arc, below and right of the loop.
        (2.9, "attend", "t0"),  # A report goes in: it tips toward the loop.
        (3.2, "spawn", "t0", "c1"), (3.5, "spawn", "t0", "c2"), (3.8, "spawn", "t0", "c3"),
        (5.0, "retire", "t0", "c2"),
        (6.0, "ask", "t0"),
        (9.2, "answered", "t0"), (9.2, "retire", "t0", "c1"), (9.32, "retire", "t0", "c3"),
        (9.6, "finish", "t0"),
    ]
    return scene, events, 12.0


def run_events(flock, sc, events, t, now):
    """Fire the events due by clip time t, at scene time now."""
    while events and events[0][0] <= t:
        e = events.pop(0)
        kind = e[1]
        if kind == "birth":
            origin, back = strand_end(sc, now)
            sc.familiar_mark = origin
            b = flock.add(e[2], e[3], e[4], now, origin=(origin[0] - 4.0, origin[1]), seat=e[5] if len(e) > 5 else None)
            b.back = back
        elif kind == "spawn":
            flock.spawn(e[2], e[3], now)
        elif kind == "retire":
            flock.retire(e[2], e[3], now)
        elif kind == "ask":
            flock.ask(e[2], now)
        elif kind == "attend":
            flock.attend(e[2], now)
        elif kind == "answered":
            flock.answered(e[2], now)
        elif kind == "finish":
            flock.finish(e[2], now)
        elif kind == "hover":
            flock.hover(e[2])


def play(cam, sc, flock, scene, events, length, pre, out, at, tag):
    """Step the scene at 60 fps from -pre to length; write the wanted frames."""
    scene = sorted(scene, key=lambda s: s[0])
    events = sorted(events, key=lambda e: e[0])
    frames = round(length * FPS)
    wanted = {round(a * FPS) for a in at} if at else set(range(frames))
    sc.spring_back = lambda: cam.gl.read_springs(sc)
    flock.tick_ms, rows = [], flock.rows

    def timed(now):  # The flights' own share of each frame, timed here: the live model keeps no record.
        began = time.perf_counter()
        out = rows(now)
        flock.tick_ms.append(1000.0 * (time.perf_counter() - began))
        return out
    flock.rows = timed
    laps = set()
    t0 = time.perf_counter()
    for step in range(round(-pre * FPS), frames):
        t = step / FPS
        while scene and scene[0][0] <= t:
            sc.handle(scene.pop(0)[1], t + pre)
        run_events(flock, sc, events, t, t + pre)
        cam.hide_mark = getattr(sc, "familiar_mark", None)
        flock.step(t + pre)
        for lap in flock.lap_at:
            if lap <= t + pre and lap not in laps:
                laps.add(lap)
                sc.replay_pulse_at = lap  # The loop takes one lap of light: the engine's own band, brightness only.
        sc.spring_gl = True
        if sc.springs_on_gpu:
            cam.gl.follow(sc)
        sc.step(t + pre)
        # Every frame is drawn, the pre-roll too, as the live tick draws them: the chip's springs and Python's copy
        # of the grains then stay in step, so no frame shows a state the live overlay would not reach.
        image = cam.frame(sc, flock, t + pre)
        if step < 0 or step not in wanted:
            continue
        name = f"{tag}{t:.2f}.png" if at else f"f{step:04d}.png"
        image.write_to_png(os.path.join(out, name))
    print(f"{tag}: {frames} frames in {time.perf_counter() - t0:.1f} s; flights tick mean "
          f"{sum(flock.tick_ms) / max(1, len(flock.tick_ms)):.2f} ms, max {max(flock.tick_ms or [0]):.2f} ms")


def hand_names_to(ids):
    """The send fan letters no name for a row that becomes a familiar: the familiar's own name takes over at the strand's
    end and rides under its body. The build skips the fan's name for such a row; this prototype hides it here."""
    reveal_at = ov.DispatchState._reveal_at

    def hidden(self, row, t):
        return -1.0 if row.get("id") in ids else reveal_at(self, row, t)
    ov.DispatchState._reveal_at = hidden


def life(out, at, plain=False):
    """The life clip in the main overlay's real window; plain plays the same send with no Familiars at all, as live
    Rook shows it today."""
    W, H, SCALE = MAIN_W, MAIN_H, 1.0
    cam = Camera(W, H, SCALE, W / 2, MAIN_LOOP)
    sc = new_scene(W)
    flock = fm.Familiars(fm.OVERLAY, measure=cam.measure)
    cam.no_head = not plain
    if not plain:
        hand_names_to({"t0"})
    scene, events, length = life_script()
    play(cam, sc, flock, scene, [] if plain else events, length, LIFE_PRE, out, at, "plain" if plain else "life")
    cam.close()


ORRERY = [("t0", "Tech", "opus"), ("t1", "Neon Review", "neon"), ("t2", "Feed", "sol"),
          ("t3", "Herdr Pane", "herdr"), ("t4", "Landing Page", "opus"), ("t5", "Pi Agent", "pi")]


ORRERY_EVENTS = [(1.4, "spawn", "t4", "t4c0"), (3.0, "attend", "t5"), (3.4, "hover", "t0"), (4.5, "finish", "t2"),
                 (6.6, "hover", None)]


def orrery_flock(stage, threads, moons, asking=(), start=-8.0, measure=None, measure_label=None):
    flock = fm.Familiars(stage, measure=measure, measure_label=measure_label)
    for k, (tid, name, fam) in enumerate(threads):
        flock.add(tid, name, fam, start - 30.0, seat=0.55 + fm.TAU * k / len(threads))
    for tid, n in moons.items():
        for c in range(n):
            flock.spawn(tid, f"{tid}c{c}", start - 20.0 + 0.4 * c)
    for tid in asking:
        flock.ask(tid, start - 6.0)
    shrink, spread = fm.count_scale(len(threads))
    if stage.stands:
        shrink = fm.stands_px(len(threads)) / fm.stands_px(1)
    for b in flock.bodies.values():
        b.shrink, b.spread = shrink, spread
    return flock


def orrery(out, at):
    W, H = ov.COMPANION_STAGE
    SCALE = ov.COMPANION_SCALE
    cam = Camera(W, H, SCALE, W / 2 / SCALE, 344 / SCALE)
    cam.name_grow = fm.COMPANION.name_scale
    sc = new_scene(W / SCALE)
    flock = orrery_flock(fm.COMPANION, ORRERY, {"t0": 3, "t2": 2, "t3": 1}, asking=("t1",), measure=cam.measure,
                         measure_label=cam.measure_label)
    flock.detail("t0", model="claude-opus-5-5", doing="Writing the landing copy", since=-260.0)
    flock.land("d0", "Docs Pass", -250.0)  # Two earlier flights, landed 4 min and 1 min ago.
    flock.land("d1", "Voice Takes", -70.0)
    pre = 8.0
    play(cam, sc, flock, [(-pre, {"state": "ready"})], list(ORRERY_EVENTS), 8.0, pre, out, at,
         "orrery")
    cam.close()


# ---------------------------------------------------------------------------------------------------------------------
# The sheet.
# ---------------------------------------------------------------------------------------------------------------------

MAIN_W, MAIN_H, MAIN_LOOP = 740, 370, 67  # The main overlay's window and its resting loop's height in it.
HINT = ("Last answer", 0.0, 41.0, 0.85, 9.0, "c")  # The hint the overlay letters under the loop.


def layout_still(n, out, stage=None):
    W, H = MAIN_W, round(layout_flock(n, stage).needed_height())  # The window, grown for rows under it.
    cam = Camera(W, H, 1.0, W / 2, MAIN_LOOP)
    flock = layout_flock(n, stage, cam.measure)
    sc = new_scene(W)
    t = 4.0
    for f in range(round(-8 * FPS), round(t * FPS)):
        flock.step(f / FPS)
        sc.step(f / FPS + 8)
    flock.rows(t)
    image = cam.frame(sc, flock, t + 8, extra_names=[HINT] if flock.stage.names else ())
    cam.close()
    return image, flock


PART, MAX_DB = 4.0, 0.2  # icons_read7._motion's limits: shape parting in px, and a lit grain's glow step per frame.


def _shapes(flock, now):
    """Slot ranges of every settled shape now: a planet that has condensed and is not crossfading or thinning, and each
    moonlet that has condensed. Loose dust (condensing, thinning) is free dust, as icons_read7 leaves Gather's loose
    dust out."""
    out = {}
    for b in flock.bodies.values():
        busy = (b.origin is not None and now - b.born < fm.CONDENSE) or b.finish_at is not None or b.old is not None or any(
            now - y.born < 1.5 or y.gone is not None for y in b.young)
        if busy:
            continue
        if b.slot is not None:
            out[b.tid] = (b.slot, len(b.grains))
        for y in b.young:
            if y.slot is not None:
                out[y.cid] = (y.slot, y.grains)
    return out


def simulate(sc, flock, scene, events, length, pre, sink):
    """Step the scene and the flock at 60 fps with no GL, handing each frame's rows to sink(t, rows)."""
    scene = sorted(scene, key=lambda s: s[0])
    events = sorted(events, key=lambda e: e[0])
    laps = set()
    for step in range(round(-pre * FPS), round(length * FPS)):
        t = step / FPS
        while scene and scene[0][0] <= t:
            sc.handle(scene.pop(0)[1], t + pre)
        run_events(flock, sc, events, t, t + pre)
        flock.step(t + pre)
        for lap in flock.lap_at:
            if lap <= t + pre and lap not in laps:
                laps.add(lap)
                sc.replay_pulse_at = lap
        sc.step(t + pre)
        rows = flock.rows(t + pre)
        if step >= 0:
            sink(t, rows, _shapes(flock, t + pre))


class Motion:
    """The two limits of icons_read7._motion over a run: the most a settled shape's grain parts from its shape on
    the overlay's springs (0.037 v + 0.0016 a px, with v and a measured against the shape's own centre, since the
    whole shape moves as one group), and the largest glow step of any lit grain in 1/60 s."""
    def __init__(self, tag):
        self.tag, self.prev, self.prev_v, self.part, self.step, self.raw = tag, None, {}, (0.0, 0.0), (0.0, 0.0), \
            (0.0, 0.0)

    def __call__(self, t, rows, shapes):
        if self.prev is not None:
            prev_rows, prev_shapes = self.prev
            n = min(len(rows), len(prev_rows)) // 11
            for i in range(n):
                b, b0 = rows[i * 11 + 2], prev_rows[i * 11 + 2]
                if b > 0.05 or b0 > 0.05:
                    d = abs(b - b0)
                    if d > self.step[0]:
                        self.step = (d, t)
            vel = {}
            for key, (start, count) in shapes.items():
                if prev_shapes.get(key) != (start, count):
                    continue
                lit = [i for i in fm.slot_range(start, count) if rows[i * 11 + 2] > 0.05]
                if not lit:
                    continue
                cx = sum(rows[i * 11] - prev_rows[i * 11] for i in lit) / len(lit) * FPS
                cy = sum(rows[i * 11 + 1] - prev_rows[i * 11 + 1] for i in lit) / len(lit) * FPS
                for i in lit:
                    vx = (rows[i * 11] - prev_rows[i * 11]) * FPS
                    vy = (rows[i * 11 + 1] - prev_rows[i * 11 + 1]) * FPS
                    vel[i] = (vx - cx, vy - cy, vx, vy)
                    if i in self.prev_v:
                        pv = self.prev_v[i]
                        a = math.hypot(vel[i][0] - pv[0], vel[i][1] - pv[1]) * FPS
                        ar = math.hypot(vx - pv[2], vy - pv[3]) * FPS
                        part = 0.037 * math.hypot(vel[i][0], vel[i][1]) + 0.0016 * a
                        raw = 0.037 * math.hypot(vx, vy) + 0.0016 * ar
                        if part > self.part[0]:
                            self.part = (part, t)
                        if raw > self.raw[0]:
                            self.raw = (raw, t)
            self.prev_v = vel
        self.prev = (rows, shapes)

    def report(self):
        print(f"{self.tag}: shape parting {self.part[0]:.2f} px at {self.part[1]:.2f} s (limit {PART}); "
              f"glow step {self.step[0]:.3f} at {self.step[1]:.2f} s (limit {MAX_DB}); "
              f"whole-body glide on raw springs {self.raw[0]:.2f} px at {self.raw[1]:.2f} s (not a shape tear)")
        return self.part[0] <= PART and self.step[0] <= MAX_DB


LAYOUT = [("Tech", "opus"), ("Neon Review", "neon"), ("Feed", "sol"), ("Herdr Pane", "herdr"),
          ("Landing Page", "opus"), ("Pi Agent", "pi"), ("Architect", "neon"), ("Voices", "sol"), ("Site", "opus"),
          ("Docs", "herdr"), ("Installer", "pi"), ("Phone App", "opus"), ("Wake Word", "sol"), ("Memory", "neon"),
          ("Talk Keys", "herdr"), ("Parity", "opus"), ("Lettering", "sol"), ("Restart", "pi"), ("Budget", "neon"),
          ("Seats", "opus")]


def layout_flock(n, stage=None, measure=None):
    """n threads of LAYOUT on the main overlay (or stage), with young, and the second thread asking."""
    threads = [(f"t{k}",) + LAYOUT[k] for k in range(n)]
    moons = {"t0": 3, "t2": 1, "t4": 2} if n >= 6 else {"t0": 2}
    if n >= 10:
        moons.update({"t7": 2, "t8": 1})
    if n >= 15:
        moons.update({"t11": 2, "t13": 1})
    return orrery_flock(stage or fm.OVERLAY, threads, moons, asking=("t1",) if n >= 3 else (), measure=measure)


def room(n, seconds=8.0):
    """The least gaps over a run of n threads on the main overlay, every frame, from any body or young grain (and any
    name) to the loop's outline, to the "LAST ANSWER" hint, and above the loop's top; and any two names that meet.
    Names are measured at 10 px a letter, a little wider than the Filament caps. Every planet sends one pulse: the
    least gap from a pulse's grain to the hint."""
    flock = layout_flock(n)
    for tid in ("t3", "t6"):  # More asking, on both sides: each sends a pulse.
        if tid in flock.bodies:
            flock.ask(tid, 1.0)
    gaps = {"loop": 1e9, "hint": 1e9, "above": 1e9, "names": 1e9, "edge": 1e9, "pulse": 1e9}
    foot = flock.needed_height() - MAIN_LOOP  # The window's bottom below the loop, grown for rows under it.
    hx, hy0, hy1 = fm.HINT_BOX
    hint = (-hx, hy0, hx, hy1)
    for f in range(-120, round(seconds * FPS)):
        now = f / FPS
        flock.step(now)
        rows = flock.rows(now)
        if f == 0:
            for k, tid in enumerate(flock.bodies):  # Every planet reports once, a little apart.
                flock.beam(tid, "in", 0.1 * k)
        if f < 0:
            continue
        pulse = fm.pulse_rows(flock, [], now)
        for i in range(0, len(pulse), 11):
            if pulse[i + 2] > 0.02:
                gaps["pulse"] = min(gaps["pulse"], fm._gap((pulse[i], pulse[i + 1]) * 2, hint))
        slots = []
        for b in flock.bodies.values():
            slots += [i for s_, n_ in ((b.slot, len(b.grains)),) + tuple((y.slot, y.grains) for y in b.young
                                                                       if y.slot is not None) for i in
                      fm.slot_range(s_, n_)]
        for i in slots:
            x, y, a = rows[i * 11], rows[i * 11 + 1], rows[i * 11 + 2]
            if a < 0.02:
                continue
            gaps["loop"] = min(gaps["loop"], min(math.hypot(x - lx, y - ly) for lx, ly in fm.LOOP_OUTLINE[::2]))
            gaps["hint"] = min(gaps["hint"], fm._gap((x, y, x, y), hint))
            gaps["above"] = min(gaps["above"], y - fm.LOOP_TOP)
        boxes = []
        for name, x0, top, x1, a in shown_names(flock, now):
            box = (x0, top, x1, top + 8.0)
            gaps["hint"] = min(gaps["hint"], fm._gap(box, hint))
            gaps["names"] = min([gaps["names"]] + [fm._gap(box, o) for o in boxes])
            gaps["edge"] = min(gaps["edge"], 370.0 - max(-x0, x1), foot - top - 8.0)
            boxes.append(box)
    return gaps


LONG = ("Landing Copy", "Voice takes for the install", "Live hover, companion mode, landing page",
        ("Audit the seat solver against real thread titles, then the name rooms, the detail line and the landed "
         "columns, at six, ten and twenty threads, on the main overlay and the stage, and report each finding with "
         "its frame")[:200])


def long_flock(stage, n, measure=None, short=False):
    """n threads of LAYOUT on stage, named in turn with names of 12, 27, 40 and 200 characters (or LAYOUT's own short
    names), each prefixed with its number so no two are the same."""
    flock = layout_flock(n, stage, measure=measure)
    for k, b in enumerate(flock.bodies.values()):
        if not short:
            b.name = f"{k} {LONG[k % 4]}"[:len(LONG[k % 4])]
            b.name_half = flock.measure(b.name) / 2.0
    return flock


def long_room(stage, n, seconds=8.0, landed=0):
    """Over a run of n threads with long names: how many settled bodies ever lack a shown name, the most a shown name
    passes its room by, the least gap from a shown name or a body's grain to the loop or the hint, the least gap
    between shown names, and the most a body is pulled in from its seat beyond what short names give. landed: that
    many landed lines beside them, and the least gap from a shown name to a landed stack (LANDED_GAP)."""
    st = stage
    lx, ly = fm.LOOP_BOX
    keep = [(-lx, -ly, lx, ly)] + ([(-st.hint[0], st.hint[1], st.hint[0], st.hint[2])] if st.hint else [])
    worst = {"unnamed": 0, "over": -1e9, "loop": 1e9, "names": 1e9, "row": 1e9, "pull": 0.0, "landed": 1e9}
    pulls = []
    for short in (False, True):
        flock = long_flock(stage, n, short=short)
        for k in range(landed):
            flock.land(f"l{k}", LANDED_NAMES[k % len(LANDED_NAMES)], -900.0 + 60.0 * k)
        pull = 0.0
        for f in range(-120, round(seconds * FPS)):
            now = f / FPS
            flock.step(now)
            rows = flock.rows(now)
            if f < 60:  # A second for the count's sizes and the names' fade to settle.
                continue
            for b in flock.bodies.values():
                pull = max(pull, abs(b.home(now)[0]) - abs(b.last[0]))
            if short:
                continue
            shown = shown_names(flock, now)
            worst["unnamed"] = max(worst["unnamed"], n - sum(1 for *_, a in shown if a > 0.2))
            boxes = []
            for name, x0, top, x1, a in shown:
                worst["over"] = max(worst["over"], x1 - x0 - st.name_room)
                box = (x0, top, x1, top + 14.0 * st.name_scale)
                worst["loop"] = min([worst["loop"]] + [fm._gap(box, k) for k in keep])
                worst["landed"] = min([worst["landed"]] + [fm._gap(box, c) for c in flock.landed_boxes() if c])
                worst["names"] = min([worst["names"]] + [fm._gap(box, o) for o in boxes])
                worst["row"] = min([worst["row"]] + [max(o[0] - box[2], box[0] - o[2]) for o in boxes
                                                      if o[1] < box[3] and box[1] < o[3]])  # Names on one row.
                boxes.append(box)
            for b in flock.bodies.values():  # Bodies and young: not the orbit's trace or an asking tether.
                for slot, count in [(b.slot, len(b.grains))] + [(y.slot, y.grains) for y in b.young if y.slot]:
                    for i in fm.slot_range(slot, count):
                        if rows[i * 11 + 2] > 0.02:
                            worst["loop"] = min([worst["loop"]] + [fm._gap((rows[i * 11], rows[i * 11 + 1]) * 2, k)
                                                                   for k in keep])
        pulls.append(pull)
    worst["pull"] = pulls[0] - pulls[1]
    return worst


def orbit_names(stage, n, orbits=2.0):
    """n threads on stage over that many full orbits: how many times a shown text changed, and in how many frames a name's
    stretch was out of order, left the stage or was under its floor."""
    edge = stage.box[0] - 24.0
    flock = long_flock(stage, n) if n <= 10 else layout_flock(n, stage)
    changes, seen, bad = 0, None, 0
    for f in range(-60, round(orbits * fm.TAU / fm.ORBIT * 30.0)):
        flock.step(f / 30.0)
        flock.rows(f / 30.0)
        now_shown = tuple(b.shown for b in flock.bodies.values())
        if f >= 0 and seen is not None and now_shown != seen:
            changes += 1
        seen = now_shown
        for b in flock.bodies.values():  # Every name's stretch: in order, inside the stage, its floor wide.
            if b.last is not None:
                x0, x1 = b.name_span(b.last[0])
                bad += b.span[0] > b.span[1] or x0 < -edge - 0.01 or x1 > edge + 0.01 or b.room_w < fm.NAME_FLOOR
    return changes, bad


def detail_room(stage, n):
    """Hover each body of n long-named threads in turn: the least gap from any detail line's box to another body's or
    any young's grains and hair, another name, the loop, the hint and the landed stacks; and how many showed none."""
    st, ns = stage, stage.name_scale
    lx, ly = fm.LOOP_BOX
    keep = [(-lx, -ly, lx, ly)] + ([(-st.hint[0], st.hint[1], st.hint[0], st.hint[2])] if st.hint else [])
    flock = long_flock(stage, n)
    for f in range(-120, 0):
        flock.step(f / FPS)
        flock.rows(f / FPS)
    least, empty, f = 1e9, 0, 0
    for tid, b in flock.bodies.items():
        flock.hover(tid)
        for _ in range(36):  # Its detail settles in, then is measured over the last frames.
            now = f / FPS
            f += 1
            flock.step(now)
            rows = flock.rows(now)
            lines = flock.details(now)  # As the overlay asks for it each frame.
        shown = [a for name, *_, a in shown_names(flock, now) if name == b.shown]
        empty += not lines and not (shown and shown[0] > 0.2)  # Its detail, or else its own name, says whose it is.
        empty += len({(round(x, 1), anchor) for _, x, _, _, _, anchor in lines}) > 1  # One alignment for all lines.
        boxes = []
        for text, x, yy, _, _, anchor in lines:
            w = flock.measure_label(text)
            x0 = x - w if anchor == "r" else x if anchor == "l" else x - w / 2.0
            t = yy - (4.0 * ns if anchor != "c" else 0.0)
            boxes.append((x0, t, x0 + w, t + 11.0 * ns))
        others = list(keep) + [c for c in flock.landed_boxes() if c]
        others += [(x0, top, x1, top + 14.0 * ns) for name, x0, top, x1, a in shown_names(flock, now) if name != b.shown]
        for o in flock.bodies.values():
            slots = [(y.slot, y.grains) for y in o.young if y.slot is not None]
            if o is not b:
                slots.append((o.slot, len(o.grains)))
            others += [(rows[i * 11], rows[i * 11 + 1]) * 2 for s_, c in slots for i in fm.slot_range(s_, c)
                       if rows[i * 11 + 2] > 0.02]
        least = min([least] + [fm._gap(bx, o) for bx in boxes for o in others])
    return least, empty


def word_cuts(stage, titles, n):
    """Run n threads named from titles in turn: the shown texts that end inside a word (other than a lone word too
    wide for its room), the most a shown text passes its room by, and the settled bodies that ever lack a name."""
    flock = layout_flock(n, stage)
    for k, b in enumerate(flock.bodies.values()):
        b.name = titles[k % len(titles)]
    mid, over, unnamed = [], -1e9, 0
    for f in range(-120, 120):
        now = f / FPS
        flock.step(now)
        flock.rows(now)
        if f < 0:
            continue
        shown = {name: (x1 - x0, a) for name, x0, top, x1, a in shown_names(flock, now)}
        unnamed = max(unnamed, n - sum(1 for _, a in shown.values() if a > 0.2))
        for b in flock.bodies.values():
            whole = b.name == b.shown or b.name.startswith(b.shown + " ")
            if not whole and not (b.cut is not None and b.shown == b.name.split(" ")[0]) and b.name not in mid:
                mid.append(b.name)
            if b.shown in shown:
                over = max(over, shown[b.shown][0] - stage.name_room)
    return mid, over, unnamed


def shown_names(flock, now):
    """(name, left, top, right, alpha) for each name as it draws, cut at its room."""
    out = []
    for (name, x, top, a, _, _), cut in zip(flock.names(now), flock.name_cuts):
        w = flock.measure(name)
        out.append((name, x - w / 2.0, top, x - w / 2.0 + (w if cut is None else cut), a))
    return out


LANDED_NAMES = ["Docs Pass", "Voice Takes", "Installer", "Release Notes", "Parity Gate", "Herdr Pane Sync", "Pi Agent",
                "Phone App", "Wake Word", "Memory Prune", "Talk Keys", "Neon Review", "Landing Page Copy", "Feed",
                "Tailscale Check", "Lettering", "Night Volume", "Restart Report", "Grain Budget", "Seat Solver"]


def landed_flock(n, start=-8.0):
    """The stage with ORRERY's six bodies and n landed lines: most landed minutes before, and the last few (four of
    twenty) land in the first seconds."""
    flock = orrery_flock(fm.COMPANION, ORRERY, {"t0": 3, "t2": 2, "t3": 1}, asking=("t1",), start=start)
    late = max(1, n // 5)
    for k in range(n):
        flock.land(f"l{k}", LANDED_NAMES[k % len(LANDED_NAMES)],
                   -1500.0 + 1400.0 * k / n if k < n - late else 1.5 * (k - n + late + 1))
    return flock


def landed_room(n=20, seconds=120.0):
    """n landed lines beside six live bodies over a whole lap, each body hovered in turn: the least gap from any shown
    landed part to any lit grain, body name or detail line, and between lines, every other frame; how many lines show
    at the end; and whether those lines and the fold's count add up to the lines landed. One line leaves half way."""
    flock = landed_flock(n)
    st, ns = flock.stage, flock.stage.name_scale
    tids = list(flock.bodies)
    for tid in tids:
        flock.detail(tid, model="claude-opus-5-5", doing="Writing the landing copy for the new release page",
                     since=-260.0)
    worst, gone = 1e9, False
    for f in range(-120, round(seconds * FPS)):
        now = f / FPS
        if not gone and now >= seconds / 2:
            flock.unland("l3")
            gone = True
        flock.hover(tids[max(0, f) // 600 % len(tids)])
        flock.step(now)
        rows = flock.rows(now)
        parts = flock.landed_parts(now)
        if f < 0 or f % 2:
            continue
        boxes = []
        for text, x, y, a, _, anchor, cut in parts:
            w, h = fm.LANDED_SCALE * flock.measure_label(text), fm.LANDED_INK * ns / 2.0  # Its ink.
            w = w if cut is None else cut
            x0 = x if anchor == "l" else x - w
            boxes.append((x0, y - h, x0 + w, y + h))
        if not boxes:
            continue
        for i, a in enumerate(boxes):  # A line's name and age share its row.
            worst = min([worst] + [fm._gap(a, b) for b in boxes[i + 1:] if abs(a[1] - b[1]) > 0.5])
        others = []
        for name, x0, top, x1, a in shown_names(flock, now):
            others.append((x0, top, x1, top + 14.0 * ns))
        for text, x, yy, _, _, anchor in flock.details(now):
            w = flock.measure_label(text)
            x0 = x - w if anchor == "r" else x if anchor == "l" else x - w / 2.0
            t = yy - (4.0 * ns if anchor != "c" else 0.0)
            others.append((x0, t, x0 + w, t + 11.0 * ns))
        for i in range(0, len(rows), 11):
            if rows[i + 2] > 0.02:
                others.append((rows[i], rows[i + 1], rows[i], rows[i + 1]))
        for side in (True, False):  # Each column on its own: only what comes near it is measured against its lines.
            col = [b for b in boxes if (b[0] < 0.0) == side]
            if col:
                around = (min(b[0] for b in col) - 40.0, min(b[1] for b in col) - 40.0, max(b[2] for b in col) + 40.0,
                          max(b[3] for b in col) + 40.0)
                near = [o for o in others if fm._gap(o, around) < 0.0]
                for b in col:
                    worst = min([worst] + [fm._gap(b, o) for o in near])
    names = [p for p in parts if p[3] > 0.5 and not p[0].startswith("\u00b7")]
    folded = int(flock.fold.name.split()[0]) if flock.fold is not None and flock.fold.gone is None else 0
    shown = len(names) - (folded > 0)
    return worst, shown, shown + folded == sum(1 for o in flock.landed.values() if o.gone is None)


def _page(panels, path, width):
    """Panels [(caption, image)] one under another, each captioned above, written to path."""
    H = 12 + sum(30 + img.get_height() + 12 for _, img in panels)
    for _, img in panels:
        img.set_device_scale(1.0, 1.0)  # Every panel at its full pixel size.
    page = cairo.ImageSurface(cairo.FORMAT_RGB24, width, H)
    cr = cairo.Context(page)
    cr.set_source_rgb(0.02, 0.02, 0.025)
    cr.paint()
    y = 12
    for text, img in panels:
        cr.select_font_face("Noto Serif", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(15)
        cr.set_source_rgb(0.85, 0.78, 0.62)
        cr.move_to(12, y + 20)
        cr.show_text(text)
        cr.set_source_surface(img, (width - img.get_width()) / 2, y + 30)
        cr.paint()
        y += 30 + img.get_height() + 12
    page.write_to_png(path)


def landed_still(out):
    """v4-landed.png: the companion stage with ORRERY's six bodies and 4, then 20, landed lines."""
    W, H = ov.COMPANION_STAGE
    panels = []
    for n in (4, 20):
        cam = Camera(W, H, ov.COMPANION_SCALE, W / 2 / ov.COMPANION_SCALE, 344 / ov.COMPANION_SCALE)
        cam.name_grow = fm.COMPANION.name_scale
        flock = landed_flock(n)
        flock.measure, flock.measure_label = cam.measure, cam.measure_label
        for b in flock.bodies.values():
            b.name_half = cam.measure(b.name) / 2.0
        sc = new_scene(W / ov.COMPANION_SCALE)
        sc.handle({"state": "ready"}, -8.0)
        t = 12.0
        for f in range(round(-8 * FPS), round(t * FPS)):
            flock.step(f / FPS)
            flock.rows(f / FPS)
            flock.landed_lines(f / FPS)
            sc.step(f / FPS)
        img = cam.frame(sc, flock, t)
        cam.close()
        panels.append((f"{n} landed lines beside six bodies on the companion stage ({W} x {H}): every line shows, "
                       "in the free corners' stacks", img))
    _page(panels, os.path.join(out, "v4-landed.png"), W)


def _settle(cam, flock, sc, t, pre=8.0, hover=None, hover_at=None):
    """Step the flock and the scene from -pre to t at FPS (hovering hover from hover_at) and take the frame at t."""
    for f in range(round(-pre * FPS), round(t * FPS) + 1):
        now = f / FPS
        if hover is not None and now >= hover_at:
            flock.hover(hover)
        flock.step(now)
        flock.rows(now)
        flock.landed_lines(now)
        flock.details(now)  # As the overlay asks for it each frame.
        sc.step(now)
    return cam.frame(sc, flock, t, extra_names=[HINT] if flock.stage.hint else ())


def _tiles(images, cols, gap=12):
    """Images in a grid, cols wide, on the page's ground."""
    w, h = images[0].get_width(), images[0].get_height()
    rows = -(-len(images) // cols)
    out = cairo.ImageSurface(cairo.FORMAT_RGB24, cols * w + (cols - 1) * gap, rows * h + (rows - 1) * gap)
    cr = cairo.Context(out)
    cr.set_source_rgb(0.02, 0.02, 0.025)
    cr.paint()
    for k, img in enumerate(images):
        img.set_device_scale(1.0, 1.0)
        cr.set_source_surface(img, (k % cols) * (w + gap), (k // cols) * (h + gap))
        cr.paint()
    return out


def shimmer_rows(flock, now, n=240):
    """A stand-in for the loop's shimmer, which the overlay's engine draws: grains on the loop's path, as bright as
    the shimmer's share of a rest grain, added over the loop's own grains. Positions never move."""
    out = []
    if not flock.hits:
        return out
    for i in range(n):
        u = i / n
        g = flock.shimmer(u, now)
        if g > 0.01:
            a = fm.TAU * u
            out.extend((60.0 * math.sin(a), flock.loop_y + 52.0 * math.sin(a) * math.cos(a), g * fm.LOOP_REST, 0.3,
                        0.0, 0.0, 1.1, 0.5, 1.0, 1.0, 1.0))
    return out


SHEET_IDS = [f"oak/t{k}" for k in range(12)]  # The ids the stills and the flights capture use, in order.


def lone_flock(ids, tall, xs, y=0.0, moons=None):
    """A flock of planets for ids, each placed by hand at (x, y) about the presence, tall px across, no names; moons
    maps an id to its count of moons."""
    st = fm.Stage(rx=290.0, ry=70.0, cy=0.0, size=11.0, name_scale=1.0, grain_rad=fm.OVERLAY.grain_rad,
                  grains=fm.OVERLAY.grains, stands=True, rings=fm.RINGS, names=False)
    flock = fm.Familiars(st)
    for tid, x in zip(ids, xs):
        b = flock.add(tid, tid, "opus", -30.0, later=True)
        b.xy = b.xy_from = (x, y)
        b.seat_at = -100.0
        b.phase = 0.0
    for tid, n in (moons or {}).items():
        for c in range(n):
            flock.spawn(tid, f"{tid}c{c}", -30.0)
    flock._rebudget(-30.0)
    flock._tall = lambda b: tall * b.spec.size  # Built as drawn, as the live flock builds for its count.
    for b in flock.bodies.values():
        b.grains, b.rails = flock._grains(b, len(b.grains))
        b.old = None  # Settled: no crossfade from the grains it was added with.
        b.shrink = tall / fm.stands_px(1)  # Every planet tall px across, then its seed's 8% either way.
    return flock


def _crop(img, cx, cy, size, k, tall=None):
    """A size x size (or size x tall) crop of img about (cx, cy), at k times nearest-neighbour."""
    tall = tall or size
    out = cairo.ImageSurface(cairo.FORMAT_RGB24, size * k, tall * k)
    cr = cairo.Context(out)
    cr.scale(k, k)
    cr.set_source_surface(img, -(cx - size / 2), -(cy - tall / 2))
    cr.get_source().set_filter(cairo.FILTER_NEAREST)
    cr.paint()
    return out


def _planets_row(ids, tall, pitch, t=4.0, moons=None):
    """ids side by side at tall px, settled: (1:1 image, [centre x in px])."""
    W, H = pitch * len(ids), 110
    cam = Camera(W, H, 1.0, -600.0, H / 2)  # The presence sits far off the frame.
    xs = [600.0 + pitch / 2 + pitch * i for i in range(len(ids))]
    flock = lone_flock(ids, tall, xs, moons=moons)
    sc = new_scene(W)
    sc.handle({"state": "hidden"}, 0.0)
    for b in flock.bodies.values():  # Each on its own clock t s in; nothing else steps, so each keeps its size.
        b.phase = t
    sc.step(t)
    img = cam.frame(sc, flock, t)
    cam.close()
    img.set_device_scale(1.0, 1.0)
    return img, [x - 600.0 for x in xs], flock


def _quarters(img, cx, cy, half):
    """The light in the upper-left and lower-right quarters of a square 2 * half px about (cx, cy) on img."""
    img.flush()
    w, stride, data = img.get_width(), img.get_stride(), img.get_data()
    sums = [0, 0]
    for y in range(round(cy - half), round(cy + half)):
        for x in range(round(cx - half), round(cx + half)):
            if (x < cx) == (y < cy):
                o = y * stride + x * 4
                sums[x >= cx] += data[o] + data[o + 1] + data[o + 2]
    return sums


def p1_sheet(out, ids=SHEET_IDS, name="p1-sheet.png", note="", moon_id=None):
    """p1-sheet.png: twelve planets from twelve ids at 1:1 (33 px), then each at 4x nearest-neighbour at 33 px and at
    24 px, the main overlay's largest and smallest. Prints each crop's upper-left light over its lower-right."""
    panels = []
    cols = (len(ids) + 1) // 2
    big, xs33, flock = _planets_row(ids, 33.0, 92)
    at33 = [(flock.bodies[t].last[0] - 600.0, flock.bodies[t].last[1] + 55.0) for t in ids]  # Drift moves them a little.
    panels.append((f"{len(ids)} ids at 1:1, 33 px across: " + ", ".join(ids) + note, big))
    small, xs24, flock24 = _planets_row(ids, 24.0, 92)
    at24 = [(flock24.bodies[t].last[0] - 600.0, flock24.bodies[t].last[1] + 55.0) for t in ids]
    for label, img, xs, at in (("33 px", big, xs33, at33), ("24 px", small, xs24, at24)):
        print(label, "upper-left light over lower-right about each body's centre, per id:",
              ", ".join(f"{t} {a / max(1, b):.1f}" for t, (a, b) in zip(ids, (_quarters(img, x, y, 44) for x, y in at))))
        crops = [_crop(img, x, 55, 92, 4) for x in xs]
        panels.append((f"The same at {label}, 4x nearest-neighbour (each crop 92 px square)",
                       _tiles(crops[:cols], cols, 8)))
        panels.append(("", _tiles(crops[cols:], cols, 8)))
    if moon_id:  # One world with 1, 2, 4 and 6 children, at 1:1 and at 4x.
        for tall in (33.0, 24.0):
            shots = [_planets_row([moon_id], tall, 92, moons={moon_id: n})[0] for n in MOON_COUNTS]
            panels.append((f"{moon_id} with {', '.join(map(str, MOON_COUNTS))} children at {tall:.0f} px, 1:1",
                           _tiles([_crop(im, 46, 55, 92, 1) for im in shots], len(shots), 8)))
            panels.append(("The same at 4x", _tiles([_crop(im, 46, 55, 92, 4) for im in shots], len(shots), 8)))
    if "oak/t23" in ids:  # Two rings at the smallest size that keeps their gap.
        sp = fm.planet_spec("oak/t23")
        tall = math.ceil(2.0 * (fm.RING_GAP + fm.GRAIN_INK) / ((sp.ring_r[1] - sp.ring_r[0]) * math.sin(sp.ring_pitch))
                         / sp.size * 2.0) / 2.0
        im = _planets_row(["oak/t23"], tall, 92)[0]
        panels.append((f"oak/t23 at {tall * sp.size:.1f} px, the smallest that draws both rings: 1:1, then 4x",
                       _crop(im, 46, 55, 92, 1)))
        panels.append(("", _crop(im, 46, 55, 92, 4)))
    _page(panels, os.path.join(out, name), max(img.get_width() for _, img in panels) + 24)
    return flock


MOON_COUNTS = (1, 2, 4, 6)


P1_MOONS = {"oak/t0": 2, "oak/t3": 4}


def _p90(img, box, mean=False):
    """The 90th-percentile drawn pixel (its brightest channel, 0 to 1) inside box (x0, y0, x1, y1) on img, or with
    mean the drawn pixels' mean."""
    img.flush()
    w, h, st, d = img.get_width(), img.get_height(), img.get_stride(), img.get_data()
    vals = sorted(v for y in range(max(0, round(box[1])), min(h, round(box[3])))
                  for x in range(max(0, round(box[0])), min(w, round(box[2])))
                  for v in (max(d[y * st + x * 4], d[y * st + x * 4 + 1], d[y * st + x * 4 + 2]) / 255.0,) if v > 0.08)
    if mean:
        return sum(vals) / len(vals) if vals else 0.0
    return vals[int(0.9 * (len(vals) - 1))] if vals else 0.0


def bloom_input(rows, x0, y0, w, h):
    """The engine's bloom input over the box (x0, y0, w, h) at scale 1, from dust rows (instance 0 first): each grain's
    soft sprite and a sparkle's boosted core and halo in linear luminance, then the soft-knee downsample's 5-tap filter
    at half resolution (as _DustGL and _kawase_down). A sparkle with no other grain within 1.5 px (one under a tenth
    of its light, fading in or out, does not count) draws as a plain grain: its lone glitter may bloom, as on the loop.
    Returns the half-resolution grid."""
    lum = [0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in ov.devs_pack.LOOK["dark"]["tones_lin"]]
    sr, sg, sb = ov.devs_pack.LOOK["dark"]["spark_lin"]
    spark_lum = 0.2126 * sr + 0.7152 * sg + 0.0722 * sb
    lit = [(rows[i], rows[i + 1], rows[i + 2]) for i in range(0, len(rows), 11) if rows[i + 2] > 0.002]
    hdr = [0.0] * (w * h)

    def splat(x, y, r, k, v):
        lx, ly = x - x0, y - y0
        for py in range(max(0, int(ly - r)), min(h, int(ly + r) + 2)):
            dy = py + 0.5 - ly
            for px in range(max(0, int(lx - r)), min(w, int(lx + r) + 2)):
                dx = px + 0.5 - lx
                u2 = (dx * dx + dy * dy) / (r * r)
                if u2 < 1.0:
                    hdr[py * w + px] += v * math.exp(-k * u2) * (1.0 - u2)
    for i in range(0, len(rows), 11):
        x, y, d, _, _, _, rad, base, _, tone, rank = rows[i:i + 11]
        if d <= 0.002:
            continue
        nb = min(1.0, max(0.0, (base - 0.18) / 0.82))
        if rank < 0:  # The surface never sparkles. Assume a bright crest across the entire face.
            splat(x, y, rad, 0.0, d)
        elif fm._spark(i // 11) and sum(1 for px, py, pd in lit if (px - x) ** 2 + (py - y) ** 2 < 2.25
                                      and pd >= 0.1 * d) > 1:
            splat(x, y, rad, 3.95, spark_lum * (0.72 + 0.28 * nb) * 2.25 * 1.24 * d * 1.22)  # Twinkle at its peak.
            splat(x, y, 3.5, 3.4, spark_lum * 0.28 * 1.24 * d)
        else:
            splat(x, y, rad, 3.95, lum[min(2, int(tone))] * (0.38 + 0.5 * nb) * d * 1.22)

    def at(cx, cy):
        ix, iy = math.floor(cx), math.floor(cy)
        fx, fy = cx - ix, cy - iy
        v = 0.0
        for xx, yy, wt in ((ix, iy, (1 - fx) * (1 - fy)), (ix + 1, iy, fx * (1 - fy)), (ix, iy + 1, (1 - fx) * fy),
                           (ix + 1, iy + 1, fx * fy)):
            v += hdr[min(h - 1, max(0, yy)) * w + min(w - 1, max(0, xx))] * wt
        return v
    return [[(4.0 * at(cx, cy) + at(cx - 1, cy - 1) + at(cx + 1, cy - 1) + at(cx - 1, cy + 1) + at(cx + 1, cy + 1))
             / 8.0 for cx in ((x + 0.5) * 2.0 - 0.5 for x in range((w + 1) // 2))]
            for cy in ((y + 0.5) * 2.0 - 0.5 for y in range((h + 1) // 2))]


HAZE_CAP = 2.4  # Stacked planet grains' bloom input against the caps' aim (one lit grain): 2.2 at most today.


def haze_check(count=200):
    """11: planet grains bloom as the loop does (the caps aim BLOOM_AIM times the engine's bloom knee), and stacked
    grains never pass HAZE_CAP times that aim, so no cluster spreads into haze: count ids at 24 and 33 px, each with
    two moons, at two moments of its spin."""
    worst, over = (0.0, ""), []
    for tall in (24.0, 33.0):
        for k in range(count):
            tid = f"oak/t{k}"
            flock = lone_flock([tid], tall, [0.0], moons={tid: 2})
            b = flock.bodies[tid]
            for t in (4.0, 11.0):
                b.phase = t
                flock.step(t)
                b.shrink = tall / fm.stands_px(1)  # Held at tall: a step eases it toward one thread's size.
                rows = flock.rows(t)
                half = int(fm.SYSTEM * tall / 2 * 1.1) + 4
                grid = bloom_input(rows, b.last[0] - half, b.last[1] - half, 2 * half, 2 * half)
                v = max(max(r) for r in grid)
                worst = max(worst, (v, f"{tid} at {tall:.0f} px"))
                if v > HAZE_CAP * fm.BLOOM_AIM * fm.BLOOM_KNEE:
                    over.append(f"{tid} {tall:.0f} px {v:.2f}")
    print(f"test 11: {2 * count} worlds with two moons, two moments each: the highest bloom input from stacked planet grains "
          f"{worst[0]:.3f} ({worst[1]}), {len(over)} over {HAZE_CAP * fm.BLOOM_AIM * fm.BLOOM_KNEE:.2f}" +
          (": " + ", ".join(over[:12]) if over else ""))
    return not over


def seats_check(seed=7):
    """12: stable seats on the main overlay. Twelve threads join one at a time, then end in a random order; two of
    them gain a first moon and lose it again on the way. A seated
    body moves only when the flock takes a narrower name room; no two names meet on any frame; every body's system and
    every name stays inside the window (its width, and its height as needed_height grows it)."""
    flock = fm.Familiars(fm.OVERLAY)
    order = list(range(12))
    random.Random(seed).shuffle(order)
    events = [(1.0 + 2.5 * k, "add", k) for k in range(12)] + [(35.0 + 2.5 * i, "end", k) for i, k in enumerate(order)]
    events += [(9.0, "moon", 1), (14.0, "unmoon", 1), (24.0, "moon", 5), (31.0, "unmoon", 5)]  # A first moon, a last.
    events.sort()
    hw, top, _ = fm.OVERLAY.box
    seen, room = {}, None
    stray = needed = meets = outside = frames = 0
    for f in range(round((events[-1][0] + 6.0) * FPS)):
        now = f / FPS
        for at, kind, k in events:
            if now <= at < now + 1.0 / FPS:
                if kind == "add":
                    flock.add(f"t{k}", *LAYOUT[k], now)
                elif kind == "moon":
                    flock.spawn(f"t{k}", f"t{k}m", now)
                elif kind == "unmoon":
                    flock.retire(f"t{k}", f"t{k}m", now)
                else:
                    flock.finish(f"t{k}", now)
        flock.step(now)
        flock.rows(now)
        moved = [b for b in flock.bodies.values() if b.xy is not None and seen.get(b.tid, b.xy) != b.xy]
        if flock.room != room:
            needed += len(moved)
        else:
            stray += len(moved)
        room = flock.room
        seen = {b.tid: b.xy for b in flock.bodies.values() if b.xy is not None}
        boxes = [(x0, t, x1, t + 14.0) for _, x0, t, x1, a in shown_names(flock, now) if a > 0.01]
        frames += 1
        meets += any(fm._gap(p, q) < 0.0 for i, p in enumerate(boxes) for q in boxes[i + 1:])
        bottom = top + flock.needed_height()
        sys_out = any(abs(b.last[0]) + fm.SYSTEM * b.last[3] > hw or b.last[1] - fm.SYSTEM_TALL * b.last[3] < top
                      or b.last[1] + fm.SYSTEM_TALL * b.last[3] > bottom for b in flock.bodies.values()
                      if b.last is not None and b.finish_at is None)
        outside += sys_out or any(x0 < -hw or x1 > hw or t < top or t + 14.0 > bottom for x0, t, x1, _ in boxes)
    print(f"test 12: twelve threads join (two gain a first moon and lose it), then end in a random order: {stray} moves not needed (0), {needed} moves "
          f"when the name room narrowed; {meets} of {frames} frames with names that meet (0); {outside} frames with a "
          f"body or name outside the window (0)")
    return stray == 0 and meets == 0 and outside == 0


LIT_P90, DRAWN_MEAN = 0.78, 0.60  # Each world's lit-quarter p90 and its disc's drawn mean, at least, against the loop's.


def p1_six(out, prefix="p1"):
    """p1-main-6.png and p1-stage-6.png: six threads with real-length titles, two with moonlets (2 and 4), one
    asking. Prints, per planet with moonlets, how many show apart from its disc and the least gaps in px."""
    from flights_capture import NAMES as TITLES
    W, H = ov.COMPANION_STAGE
    good = True
    threads = [(SHEET_IDS[k], TITLES[k], "opus") for k in range(6)]
    for where, stage in (("main", fm.OVERLAY), ("stage", fm.COMPANION)):
        if stage is fm.OVERLAY:
            cam = Camera(MAIN_W, MAIN_H, 1.0, MAIN_W / 2, MAIN_LOOP)
        else:
            cam = Camera(W, H, ov.COMPANION_SCALE, W / 2 / ov.COMPANION_SCALE, 344 / ov.COMPANION_SCALE)
            cam.name_grow = fm.COMPANION.name_scale
        flock = orrery_flock(stage, threads, P1_MOONS, asking=("oak/t1",), measure=cam.measure,
                             measure_label=cam.measure_label)
        img = _settle(cam, flock, new_scene(MAIN_W if stage is fm.OVERLAY else W / ov.COMPANION_SCALE), 4.0)
        cam.close()
        k = cam.SCALE
        loop = _p90(img, ((cam.CX - 70) * k, (cam.CY - 32) * k, (cam.CX + 70) * k, (cam.CY + 32) * k))
        lit = {o.tid: _p90(img, ((cam.CX + o.last[0] - o.last[3]) * k, (cam.CY + o.last[1] - o.last[3]) * k,
                                 (cam.CX + o.last[0]) * k, (cam.CY + o.last[1]) * k)) for o in flock.bodies.values()}
        loop_mean = _p90(img, ((cam.CX - 70) * k, (cam.CY - 32) * k, (cam.CX + 70) * k, (cam.CY + 32) * k), mean=True)
        mean = {o.tid: _p90(img, ((cam.CX + o.last[0] - 1.1 * o.last[3]) * k, (cam.CY + o.last[1] - 1.1 * o.last[3]) * k,
                                  (cam.CX + o.last[0] + 1.1 * o.last[3]) * k, (cam.CY + o.last[1] + 1.1 * o.last[3]) * k),
                            mean=True) for o in flock.bodies.values()}
        asking = [t for t in lit if flock.bodies[t].asking_at is not None]
        low = [t for t in lit if t not in asking and (lit[t] < LIT_P90 * loop or mean[t] < DRAWN_MEAN * loop_mean)]
        good &= not low
        print(f"{where}: the loop's p90 pixel {loop:.2f}, its drawn mean {loop_mean:.2f}; each world's lit-quarter p90 "
              f"against the loop's ({LIT_P90}): " + ", ".join(f"{t} {v / loop:.2f}" for t, v in lit.items()) +
              f"; each disc's drawn mean against the loop's ({DRAWN_MEAN}): " +
              ", ".join(f"{t} {v / loop_mean:.2f}" for t, v in mean.items()) +
              (f"; {', '.join(low)} FAILED" if low else "; ok") + (f" ({', '.join(asking)} asks: not judged here)"
                                                                     if asking else ""))
        for tid, n in P1_MOONS.items():
            b = flock.bodies[tid]
            size = b.last[3] * (ov.COMPANION_SCALE if stage is fm.COMPANION else 1.0)
            spots = [(yg.at[0] * size, yg.at[1] * size, yg.at[3] / b.last[3] * size) for yg in b.young
                     if yg.at is not None and not (yg.at[2] < 0.0 and math.hypot(*yg.at[:2]) < 1.0 + yg.at[3] / b.last[3])]
            limb = min([math.hypot(x, y) - size - r for x, y, r in spots] or [0.0])
            apart = min([math.hypot(p[0] - q[0], p[1] - q[1]) - p[2] - q[2] for i, p in enumerate(spots)
                         for q in spots[i + 1:]] or [0.0])
            print(f"{where} {tid} ({b.name}): {len(spots)} of {n} moonlets clear of the disc; the least gap to the "
                  f"limb {limb:.1f} px, between two {apart:.1f} px; clump {2 * min(r for *_, r in spots):.1f} to "
                  f"{2 * max(r for *_, r in spots):.1f} px across")
        _page([(f"Six threads with real-length titles; {SHEET_IDS[0]} has 2 moonlets, {SHEET_IDS[3]} has 4, "
                f"{SHEET_IDS[1]} asks (still, breathing)", img)], os.path.join(out, f"{prefix}-{where}-6.png"),
              img.get_width() + 24)
    return good


def p1_life(out):
    """p1-life.png: on the main overlay beside three seated threads, a fourth condenses at its seat (4 frames), one
    pulses to the loop and the loop shimmers (4 frames), and one lands and thins (3 frames)."""
    cam = Camera(MAIN_W, MAIN_H, 1.0, MAIN_W / 2, MAIN_LOOP)
    from flights_capture import NAMES as TITLES
    threads = [(SHEET_IDS[k], TITLES[k], "opus") for k in range(3)]
    flock = orrery_flock(fm.OVERLAY, threads, {SHEET_IDS[0]: 2}, measure=cam.measure, measure_label=cam.measure_label)
    sc = new_scene(MAIN_W)
    shots = {0.15: "condense 0.15 s", 0.5: "0.5 s", 0.9: "0.9 s", 1.6: "1.6 s, settled; name in",
             3.15: "pulse 0.15 s", 3.35: "0.35 s, it lands", 3.7: "shimmer 0.35 s", 4.2: "0.85 s",
             5.3: "landing: pulse", 5.9: "thinning", 6.6: "gone"}
    frames = []
    for f in range(round(-8 * FPS), round(6.6 * FPS) + 1):
        now = f / FPS
        if f == 0:
            b = flock.add(SHEET_IDS[3], TITLES[3], "opus", now, origin=(0.0, 0.0))
        if f == round(3.0 * FPS):
            flock.beam(SHEET_IDS[1], "in", now)
        if f == round(5.0 * FPS):
            flock.finish(SHEET_IDS[2], now)
        flock.step(now)
        flock.rows(now)
        flock.landed_lines(now)
        flock.details(now)
        sc.step(now)
        for t, label in shots.items():
            if f == round(t * FPS):
                frames.append(cam.frame(sc, flock, now, extra_names=[HINT]))
    cam.close()
    groups = [("A new thread condenses at its seat out of sparse dust (0.15, 0.5, 0.9, 1.6 s)", frames[:4]),
              ("A report: one straight packet to the loop's nearest point, then the shimmer runs both ways "
               "(0.15, 0.35, 0.7, 1.2 s after it leaves)", frames[4:8]),
              ("A landing: one pulse, then the planet thins into dust at its seat (0.3, 0.9, 1.6 s)", frames[8:])]
    crops = []
    for text, imgs in groups:
        for img in imgs:
            img.set_device_scale(1.0, 1.0)
        crops.append((text, _tiles([_crop(img, MAIN_W / 2, 150, 440, 1) for img in imgs], 4, 8)))
        if imgs is groups[1][1]:  # The loop at 3x, so the shimmer's brightness shows.
            crops.append(("The same four, the loop at 3x", _tiles([_crop(img, MAIN_W / 2, MAIN_LOOP, 146, 3)
                                                                   for img in imgs], 4, 8)))
    _page(crops, os.path.join(out, "p1-life.png"), 4 * 440 + 3 * 8 + 24)
    return b


def p1_strip(out):
    """The 6 fps strip on the main overlay, every frame drawn as the live tick draws it: a send becomes a planet that
    condenses at its seat; a second send fans out while a seated planet pulses to the loop, and the loop shimmers; one
    asks (its pulse, then stillness and a breath) and is answered; one lands. Writes each 6 fps frame, and one page per
    part of strip-*.png."""
    from flights_capture import NAMES as TITLES
    cam = Camera(MAIN_W, MAIN_H, 1.0, MAIN_W / 2, MAIN_LOOP)
    threads = [(SHEET_IDS[k], TITLES[k], "opus") for k in range(6)]
    flock = orrery_flock(fm.OVERLAY, threads, P1_MOONS, measure=cam.measure, measure_label=cam.measure_label)
    sc = new_scene(MAIN_W)
    hand_names_to({"new"})
    S = -2.4  # As life_script: the send form starts here, and its strand fires near 0.
    scene = [(-LIFE_PRE, {"state": "ready"}), (S - 0.1, {"state": "thinking"}), (S, {"activity": "t3_thread_send"}),
             (S + 0.05, {"send": [{"id": "new", "name": TITLES[6], "launch": True}]}),
             (0.9, {"send": [{"id": "new", "outcome": "landed"}]}), (1.0, {"state": "ready"}),
             (2.6, {"state": "thinking"}), (2.7, {"activity": "t3_thread_send"}),
              (2.75, {"send": [{"id": "f1", "name": "Docs Pass", "launch": True}, {"id": "f2", "name": "Voice Takes", "launch": True}]}),
              (5.3, {"send": [{"id": "f1", "outcome": "landed"}, {"id": "f2", "outcome": "landed"}]}),
              (5.4, {"state": "ready"})]
    scene.sort(key=lambda s: s[0])
    events = [(0.52, "birth", "new", TITLES[6], "opus"), (3.4, "pulse", SHEET_IDS[1]), (6.6, "ask", SHEET_IDS[3]),
              (10.4, "answered", SHEET_IDS[3]), (10.8, "finish", SHEET_IDS[2])]
    length, pre = 12.6, LIFE_PRE
    sc.spring_back = lambda: cam.gl.read_springs(sc)
    shots = []
    for step in range(round(-pre * FPS), round(length * FPS) + 1):
        t = step / FPS
        while scene and scene[0][0] <= t:
            sc.handle(scene.pop(0)[1], t + pre)
        while events and events[0][1] == "pulse" and events[0][0] <= t:
            flock.beam(events.pop(0)[2], "in", t + pre)
        run_events(flock, sc, events, t, t + pre)
        cam.no_head = t < 1.5  # The strand that becomes a planet draws no lit head; the second fan's do.
        flock.step(t + pre)
        sc.spring_gl = True
        if sc.springs_on_gpu:
            cam.gl.follow(sc)
        sc.step(t + pre)
        image = cam.frame(sc, flock, t + pre, extra_names=[HINT])
        if step >= 0 and step % (FPS // 6) == 0:
            image.write_to_png(os.path.join(out, f"strip-{t:05.2f}.png"))
            asker = flock.bodies[SHEET_IDS[3]].last
            shots.append((t, image, (MAIN_W / 2 + asker[0], MAIN_LOOP + asker[1])))
    cam.close()
    parts = [("birth", "A send becomes a planet: it condenses at its seat, its name once it has", 0.0, 2.5),
             ("pulse-fan", "A second send fans out (curved strands, lettered) while a seated planet pulses to the "
              "loop (one straight packet)", 3.0, 4.3),
             ("shimmer", "The pulse lands and the shimmer runs both ways round the loop (the loop at 3x below)", 3.7,
              5.2),
             ("ask", "One asks: a pulse, then its spin and moonlets stop and its limb and bands breathe; the others "
              "settle to 0.8; answered at 10.4 s", 6.5, 10.6),
             ("land", "One lands: a pulse, then it thins into dust at its seat", 10.8, 12.6)]
    for key, text, t0, t1 in parts:
        imgs = [img for t, img, _ in shots if t0 - 1e-6 <= t <= t1 + 1e-6]
        spots = [at for t, _, at in shots if t0 - 1e-6 <= t <= t1 + 1e-6]
        for img in imgs:
            img.set_device_scale(1.0, 1.0)
        panels = [(f"{text} ({t0:.1f} to {t1:.1f} s, every 1/6 s)",
                   _tiles([_crop(img, MAIN_W / 2, 150, 440, 1) for img in imgs], 5, 8))]
        if key == "pulse-fan":
            panels.append(("The same frames at 2x about the loop", _tiles([_crop(img, MAIN_W / 2, MAIN_LOOP + 30, 220, 2)
                                                                            for img in imgs], 5, 8)))
        if key == "ask":
            panels.append(("The asking planet at 3x", _tiles([_crop(img, x, y, 90, 3) for img, (x, y) in
                                                              zip(imgs, spots)], 5, 8)))
            panels.append(("Its pulse lands and the loop shimmers, the loop at 3x (6.5 to 7.8 s)", _tiles(
                [_crop(img, MAIN_W / 2, MAIN_LOOP, 146, 3) for img in imgs[:9]], 5, 8)))
        if key == "shimmer":
            panels.append(("The same frames, the loop at 3x", _tiles([_crop(img, MAIN_W / 2, MAIN_LOOP, 146, 3)
                                                                       for img in imgs], 5, 8)))
        _page(panels, os.path.join(out, f"strip-{key}.png"), 5 * 440 + 4 * 8 + 24)


CLIP_FPS, SEAM = 30, 1.0  # The clips' frame rate, and the crossfade that closes each loop, in seconds.


def _clip_run(cam, flock, sc, events, length, frames, keep=None, names=()):
    """Step flock and scene at FPS from -LIFE_PRE s, drawing every frame as the live tick does, and write each
    CLIP_FPS frame from 0 to length + SEAM to frames/f0000.png on. events are (t, callable(now)); keep(t, img) sees
    every drawn frame from 0 (at FPS). Then the last SEAM s crossfade into the first, so the clip loops with no seam."""
    os.makedirs(frames, exist_ok=True)
    events = sorted(events, key=lambda e: e[0])
    every, n, k = FPS // CLIP_FPS, round(length * CLIP_FPS), round(SEAM * CLIP_FPS)
    path = lambda i: os.path.join(frames, f"f{i:04d}.png")  # noqa: E731
    sc.spring_back = lambda: cam.gl.read_springs(sc)
    for f in range(round(-LIFE_PRE * FPS), (n + k) * every):
        now = f / FPS
        while events and events[0][0] <= now:
            events.pop(0)[1](now)
        flock.step(now)
        sc.spring_gl = True
        if sc.springs_on_gpu:
            cam.gl.follow(sc)
        sc.step(now)
        img = cam.frame(sc, flock, now, extra_names=names)
        if f < 0:
            continue
        img.set_device_scale(1.0, 1.0)
        if f % every == 0:
            img.write_to_png(path(f // every))
        if keep:
            keep(now, img)
    for j in range(k):  # The seam: frame n + j fades into frame j.
        a = cairo.ImageSurface.create_from_png(path(n + j))
        cr = cairo.Context(a)
        cr.set_source_surface(cairo.ImageSurface.create_from_png(path(j)))
        cr.paint_with_alpha(j / k)
        a.write_to_png(path(j))
        os.remove(path(n + j))


def clips(out):
    """The looping clips' frames (30 fps, each loop closed by a 1 s crossfade) under out/<clip>/, and the strips for
    the Designer: planets-main, planets-stage (with a two-ring world), planets-birth and planets-ask. Prints the asking world's lit-quarter p90 and
    drawn mean against the loop's at each breath's peak."""
    from flights_capture import NAMES as TITLES
    main = lambda: Camera(MAIN_W, MAIN_H, 1.0, MAIN_W / 2, MAIN_LOOP)  # noqa: E731
    six = [(SHEET_IDS[k], TITLES[k], "opus") for k in range(6)]
    one, three = (2.0, SHEET_IDS[1]), [(7.0, SHEET_IDS[2]), (7.4, SHEET_IDS[4]), (7.8, SHEET_IDS[5])]
    loop12 = []  # The loop at 3x, 12 fps, around each report.

    def beams(flock, shots):
        return [(t, lambda now, tid=tid: flock.beam(tid, "in", now)) for t, tid in shots]
    # The main overlay: one report, later three within a second.
    cam = main()
    flock = orrery_flock(fm.OVERLAY, six, P1_MOONS, measure=cam.measure, measure_label=cam.measure_label)

    def keep_loop(t, img):
        if (1.9 <= t <= 3.6 or 6.9 <= t <= 9.0) and round(t * FPS) % 5 == 0:
            loop12.append((t, _crop(img, MAIN_W / 2, MAIN_LOOP + 40, 300, 2, 200)))
    _clip_run(cam, flock, new_scene(MAIN_W), beams(flock, [one] + three), 12.0, os.path.join(out, "planets-main"),
              keep_loop, [HINT])
    cam.close()
    # The stage: six with a two-ring world among them, the same reports.
    W, H = ov.COMPANION_STAGE
    cam = Camera(W, H, ov.COMPANION_SCALE, W / 2 / ov.COMPANION_SCALE, 344 / ov.COMPANION_SCALE)
    cam.name_grow = fm.COMPANION.name_scale
    flock = orrery_flock(fm.COMPANION, six[:5] + [("oak/t23", TITLES[6], "opus")], P1_MOONS, measure=cam.measure,
                         measure_label=cam.measure_label)
    _clip_run(cam, flock, new_scene(W / ov.COMPANION_SCALE), beams(flock, [one] + three), 12.0,
              os.path.join(out, "planets-stage"))
    cam.close()
    # Birth: five seated; a sixth condenses at its free seat; later it lands and thins there. Nobody else moves.
    cam = main()
    flock = orrery_flock(fm.OVERLAY, six[:5], P1_MOONS, measure=cam.measure, measure_label=cam.measure_label)
    born, seats = [], {}

    def keep6(t, img):
        if round(t * FPS) % 10 == 0:
            born.append((t, _crop(img, MAIN_W / 2, MAIN_H / 2, MAIN_W, 1, MAIN_H)))
        for b in flock.bodies.values():
            if b.tid != SHEET_IDS[5] and b.last is not None:
                seats.setdefault(b.tid, set()).add((round(b.last[0], 1), round(b.last[1], 1)))
    events = [(1.5, lambda now: flock.add(SHEET_IDS[5], TITLES[5], "opus", now, origin=(0.0, 0.0))),
              (7.0, lambda now: flock.finish(SHEET_IDS[5], now))]
    _clip_run(cam, flock, new_scene(MAIN_W), events, 10.0, os.path.join(out, "planets-birth"), keep6, [HINT])
    cam.close()
    print("birth: the five seated move by", max(max(math.dist(p, q) for p in v for q in v) for v in seats.values()),
          "px at most while the sixth comes and goes (drift included)")
    # Ask: one asks, breathes three times, and is answered.
    cam = main()
    flock = orrery_flock(fm.OVERLAY, six, P1_MOONS, measure=cam.measure, measure_label=cam.measure_label)
    asker, asked, peaks = SHEET_IDS[3], [], []
    at = 1.5
    tops = [at + fm.ASK_RISE + fm.ASK_BREATH * i for i in range(3)]

    def keep_ask(t, img):
        b = flock.bodies[asker]
        x, y, size = MAIN_W / 2 + b.last[0], MAIN_LOOP + b.last[1], b.last[3]
        if round(t * FPS) % 10 == 0:
            asked.append((t, _crop(img, MAIN_W / 2, MAIN_H / 2, MAIN_W, 1, MAIN_H), _crop(img, x, y, 90, 3)))
        if any(abs(t - p) < 0.5 / FPS for p in tops):
            loop = _p90(img, (MAIN_W / 2 - 70, MAIN_LOOP - 32, MAIN_W / 2 + 70, MAIN_LOOP + 32))
            mean = _p90(img, (MAIN_W / 2 - 70, MAIN_LOOP - 32, MAIN_W / 2 + 70, MAIN_LOOP + 32), mean=True)
            peaks.append((t, _p90(img, (x - size, y - size, x, y)) / loop,
                          _p90(img, (x - 1.1 * size, y - 1.1 * size, x + 1.1 * size, y + 1.1 * size), mean=True) / mean))
    events = [(at, lambda now: flock.ask(asker, now)), (at + 3 * fm.ASK_BREATH + 0.2, lambda now: flock.answered(asker, now))]
    _clip_run(cam, flock, new_scene(MAIN_W), events, 10.5, os.path.join(out, "planets-ask"), keep_ask, [HINT])
    cam.close()
    print(f"ask: {asker} at each breath's peak, lit-quarter p90 and drawn mean against the loop's: " +
          ", ".join(f"{t:.1f} s {p:.2f} / {m:.2f}" for t, p, m in peaks))
    # The strips.
    panels = [("The resting loop at 2x, 12 fps: one report leaves at 2.0 s and the loop shimmers both ways",
               _tiles([im for t, im in loop12 if t < 5.0], 6, 8)),
              ("Three reports within a second (7.0, 7.4, 7.8 s), the loop at 2x, 12 fps",
               _tiles([im for t, im in loop12 if t > 5.0], 6, 8))]
    _page(panels, os.path.join(out, "strip-shimmer-loop.png"), 6 * 600 + 5 * 8 + 24)
    _page([("Five seated; a sixth condenses at its free seat at 1.5 s; nobody else moves (6 fps)",
            _tiles([im for t, im in born if t < 7.0], 4, 8))], os.path.join(out, "strip-birth-stable.png"),
          4 * MAIN_W + 3 * 8 + 24)
    _page([("It lands at 7.0 s: a pulse, then it thins at its seat (6 fps)", _tiles([im for t, im in born if t >= 6.8], 4, 8))],
          os.path.join(out, "strip-land.png"), 4 * MAIN_W + 3 * 8 + 24)
    _page([(f"{asker} asks at {at} s, breathes three times and is answered at {at + 3 * fm.ASK_BREATH + 0.2:.1f} s (6 fps)",
            _tiles([w for _, w, _ in asked], 4, 8)), ("The asking planet at 3x", _tiles([z for *_, z in asked], 10, 8))],
          os.path.join(out, "strip-ask.png"), 4 * MAIN_W + 3 * 8 + 24)


def body_shapes(b):
    """b's body as drawn on its last frame, without its moons: its disc, and its outermost ring's ellipse, each as
    (cx, cy, a, b, c, d), the outline (cx + a cos t + b sin t, cy + c cos t + d sin t)."""
    x, y, _, s = b.last[:4]
    out = [(x, y, s, 0.0, 0.0, s)]
    if b.spec.ring_r:
        m1, rr = b.mats()[1], max(b.spec.ring_r) * s
        out.append((x, y, m1[0] * rr, m1[2] * rr, m1[3] * rr, m1[5] * rr))
    return out


def _outline(e, k=48):
    cx, cy, a, b, c, d = e
    return [(cx + a * math.cos(fm.TAU * i / k) + b * math.sin(fm.TAU * i / k),
             cy + c * math.cos(fm.TAU * i / k) + d * math.sin(fm.TAU * i / k)) for i in range(k)]


def _inside(e, px, py):
    cx, cy, a, b, c, d = e
    det = a * d - b * c
    u, v = (d * (px - cx) - b * (py - cy)) / det, (a * (py - cy) - c * (px - cx)) / det
    return u * u + v * v <= 1.0


def body_gap(p, q):
    """The least gap in px between two bodies' shapes (see body_shapes) on screen, up to 10; -1 where they overlap."""
    best = 10.0
    for e in body_shapes(p):
        for f in body_shapes(q):
            reach = math.sqrt(sum(v * v for v in e[2:])) + math.sqrt(sum(v * v for v in f[2:]))
            if math.hypot(e[0] - f[0], e[1] - f[1]) - reach > best:
                continue
            oe, of = _outline(e), _outline(f)
            if any(_inside(f, *pt) for pt in oe) or any(_inside(e, *pt) for pt in of):
                return -1.0
            best = min(best, min(math.hypot(ax - bx, ay - by) for ax, ay in oe for bx, by in of))
    return best


def box_meets_body(box, b):
    """Whether a box (x0, y0, x1, y1) meets b's body (see body_shapes)."""
    x0, y0, x1, y1 = box
    for e in body_shapes(b):
        if any(x0 <= px <= x1 and y0 <= py <= y1 for px, py in _outline(e)) or any(
                _inside(e, px, py) for px in (x0, x1) for py in (y0, y1)):
            return True
    return False


def landing_seats_check():
    """12b: a landing moves nothing on the stage. Two runs of six threads with moons, the same but for landed lines:
    in one, an unrelated id lands first, then a seated thread finishes and lands, and more land until twenty have; in
    the other the thread only finishes. Every body, the lander as it thins too, keeps the same place in both runs,
    at the first line and at the twentieth."""
    runs = [layout_flock(6, fm.COMPANION) for _ in range(2)]
    worst, at = 0.0, None
    for f in range(round(-2.0 * FPS), round(24.0 * FPS)):
        now = f / FPS
        for k, flock in enumerate(runs):
            if abs(now - 2.0) < 0.5 / FPS:
                flock.finish("t5", now)
            if k == 0:
                if abs(now - 1.0) < 0.5 / FPS:
                    flock.land("other", "A thread that landed earlier", now)
                if abs(now - 2.0) < 0.5 / FPS:
                    flock.land("t5", "Pi Agent", now)
                for j in range(18):  # Then one a second, up to twenty lines.
                    if abs(now - (4.0 + j)) < 0.5 / FPS:
                        flock.land(f"l{j}", LANDED_NAMES[j], now)
            flock.step(now)
            flock.rows(now)
            flock.names(now)
            flock.landed_lines(now)
        for tid, b in runs[0].bodies.items():
            o = runs[1].bodies.get(tid)
            if b.last is not None and o is not None and o.last is not None:
                d = math.hypot(b.last[0] - o.last[0], b.last[1] - o.last[1])
                if d > worst:
                    worst, at = d, (round(now, 2), tid)
    fold = runs[0].fold
    shown = sum(1 for line in runs[0].landed_lines(24.0) if line[3] > 0.2) - (fold is not None)
    shown += int(fold.name.split()[0]) if fold is not None else 0
    print(f"test 12b: six threads with moons on the stage, a landing of an unrelated id, a finish and twenty lines: "
          f"{shown} lines show or are counted in the fold (20); the most a body or the lander stands apart from the "
          f"same run with no lines {worst:.2f} px{f' at {at}' if at else ''} (0)")
    return shown == 20 and worst <= 0.01


def visible_case(stage, n, moons):
    """One case of test 14 (see visible_check): n threads with moons each on stage, the last condensing among the
    others. A dict: when it first showed lit (None: not within 3 s), whether it waited out SEAT_WAIT, the least body
    gap (up to 10 px) and when, the newborn's least body gap while it condensed, the least gap between names and
    when, every (time, name, body) where a name crossed another world's body, and how many frames showed a moon over
    another world's disc, of how many."""
    flock = fm.Familiars(stage)
    for k in range(n):
        if k == n - 1:
            for f in range(-60, 0):  # The others settle first.
                flock.step(f / 30)
                flock.rows(f / 30)
        tid = f"oak/t{k}"
        at = -3.0 if k < n - 1 else 0.0
        b = flock.add(tid, LAYOUT[k][0], LAYOUT[k][1], at, origin=(0.0, 0.0) if k == n - 1 else None)
        for c in range(moons):
            flock.spawn(tid, f"{tid}c{c}", at)
    out = {"seen": None, "body": (10.0, None), "born": 10.0, "names": (1e9, None), "over": [], "crossed": 0,
           "frames": 0}
    run = 3.0 + (fm.TAU / n / fm.ORBIT if stage is fm.COMPANION and n > 1 else 3.0)  # One seat's turn.
    times = [f / 30 for f in range(0, 91)] + [3.0 + f / 5 for f in range(1, round((run - 3.0) * 5) + 1)]
    for now in times:
        flock.step(now)
        flock.rows(now)
        if out["seen"] is None and b.last is not None and any(b.last[4][i] > 0.05 for i in range(2, len(b.last[4]), 11)):
            out["seen"] = now
        # The newborn once it condenses: while it waits for its place its birth moves with the clock and it draws
        # nothing.
        live = [o for o in flock.bodies.values() if o.last is not None and (o is not b or now > b.born)]
        out["frames"] += 1
        for i, p in enumerate(live):
            for q in live[i + 1:]:
                g = body_gap(p, q)
                if b in (p, q) and now < b.born + fm.CONDENSE:
                    out["born"] = min(out["born"], g)
                if g < out["body"][0]:
                    out["body"] = (g, (round(now, 2), p.tid, q.tid))
        shown = [(name, (x0, top, x1, top + 14.0 * stage.name_scale)) for name, x0, top, x1, a in shown_names(flock, now)
                 if a > 0.01]
        for i, (pn, p) in enumerate(shown):
            for qn, q in shown[i + 1:]:
                g = fm._gap(p, q)
                if g < out["names"][0]:
                    out["names"] = (g, (round(now, 2), pn, qn))
        owner = {o.shown: o for o in live}
        out["over"] += [(round(now, 2), pn, o.tid) for pn, p in shown for o in live
                        if o is not owner.get(pn) and box_meets_body(p, o)]
        if moons and any(math.hypot(y.at[0] - o.last[0], y.at[1] - o.last[1]) < o.last[3] + y.at[3]
                         for p in live for y in p.young if y.at and y.slot is not None and y.gone is None
                         for o in live if o is not p):
            out["crossed"] += 1
    out["waited"] = b.born - b.joined >= fm.SEAT_WAIT - 0.05
    return out


def visible_check():
    """14: every thread shows, and no two bodies meet: for 1 to 15 threads on the main overlay and the stage, each with
    0, 2 or 4 moons, the last to join condenses among the others. It has a lit body within 3 s, and is never placed on
    top of another body. Then, over the run (on the stage, as far round the orbit as one seat's turn), no two bodies
    (disc and rings, not the moons' orbit) come within 2 px at one moment, no two names meet, no name crosses another
    world's body, and a moon that passes
    over another world's disc is counted. Returns whether every hard bar held."""
    bad, slow, capped, close, met, born_on, crossed, frames, over = [], 0.0, [], {}, {}, [], {}, 0, {}
    least, least_names, least_born = 10.0, 1e9, 10.0
    for stage in (fm.OVERLAY, fm.COMPANION):
        where = "main" if stage is fm.OVERLAY else "stage"
        for moons in (0, 2, 4):
            for n in range(1, 16):
                c = visible_case(stage, n, moons)
                case = (where, n, moons)
                frames += c["frames"]
                least, least_born, least_names = min(least, c["body"][0]), min(least_born, c["born"]), min(
                    least_names, c["names"][0])
                if c["body"][0] < 2.0:
                    close[case] = (round(c["body"][0], 1), c["body"][1])
                if c["born"] < 0.0:
                    born_on.append(case)
                if c["names"][0] <= 0.0:
                    met[case] = (round(c["names"][0], 1), c["names"][1])
                if c["over"]:
                    over[case] = (len(c["over"]), c["over"][0])
                if c["crossed"]:
                    crossed[case] = c["crossed"]
                if c["seen"] is None:
                    bad.append(case)
                else:
                    slow = max(slow, c["seen"])
                    if c["waited"]:  # It found no clear place and took its seat anyway.
                        capped.append(case)
    print(f"test 14: 1 to 15 threads, 0, 2 and 4 moons each, main overlay and stage: {len(bad)} of 90 newborns without "
          f"a lit body within 3 s (0); the slowest showed after {slow:.2f} s; {len(capped)} took their seat after the "
          f"{fm.SEAT_WAIT} s wait with no clear place" + (f" {capped}" if capped else "") +
          (f"; failed: {bad}" if bad else ""))
    print(f"test 14: least gap between two bodies (disc and rings) at one moment {least:.1f} px (2), under 2 px in "
          f"{len(close)} cases {sorted(close.items())}; a newborn's least gap while it condenses {least_born:.1f} px "
          f"(0), on top of a body in {len(born_on)} cases; least gap between names {least_names:.1f} px (0), "
          f"{len(met)} cases where two met {sorted(met.items())}; a name over another world's body in {len(over)} "
          f"cases (0) {sorted(over.items())}; a moon over another world's disc in "
          f"{sum(crossed.values())} of {frames} frames, {sorted(crossed.items())}")
    return not bad and not close and not born_on and not met and not over

def probe(out):
    """The loop's rest grains against a probe row of brightness 1.0: their brightest pixels, as a ratio."""
    cam = Camera(MAIN_W, MAIN_H, 1.0, MAIN_W / 2, MAIN_LOOP)
    flock = fm.Familiars(fm.OVERLAY)
    sc = new_scene(MAIN_W)
    for f in range(round(-8 * FPS), 1):
        sc.step(f / FPS)
    cam.extra_rows = [v for k in range(30) for v in (200.0 + 4.0 * k, 0.0, 1.0, 0.3, 0.0, 0.0, fm.OVERLAY.grain_rad
                                                    * 1.15, 0.6, 1.0, 1.0, 1.0)]
    img = cam.frame(sc, flock, 0.0)
    cam.close()
    img.set_device_scale(1.0, 1.0)
    data, stride = img.get_data(), img.get_stride()

    def peak(x0, x1, y0, y1):
        vals = sorted(max(data[y * stride + x * 4:y * stride + x * 4 + 3]) for y in range(y0, y1) for x in range(x0, x1))
        return vals[-1], vals[int(len(vals) * 0.99)]
    loop = peak(MAIN_W // 2 - 70, MAIN_W // 2 + 70, MAIN_LOOP - 34, MAIN_LOOP + 34)
    row = peak(MAIN_W // 2 + 195, MAIN_W // 2 + 320, MAIN_LOOP - 4, MAIN_LOOP + 4)
    print(f"loop peak {loop[0]} (99th pct {loop[1]}); probe row at 1.0: peak {row[0]} (99th pct {row[1]})")


def condense_check(stage, n):
    """A planet with two moonlets condenses among n - 1 seated ones: how near the centre frame one's nearest lit grain
    is and how far its farthest (in its radii), how long after it began to condense its limb's, bands', rings' and moonlets' grains have settled,
    its name's alpha before then, and the least gap from its grains to another planet's system."""
    flock = layout_flock(n - 1, stage) if n > 1 else fm.Familiars(stage)
    for f in range(-120, 0):
        flock.step(f / FPS)
        flock.rows(f / FPS)
    b = flock.add("oak/new", "Newborn", "opus", 0.0, origin=(0.0, 0.0))
    for c in range(2):
        flock.spawn("oak/new", f"oak/new/c{c}", 0.0)
    out = {"first": None, "far": 0.0, "leak": 0.0, "gap": 1e9}
    done = {}
    parts = {}
    for f in range(0, round(4.5 * FPS)):  # It may wait a second or so for its seat to open.
        now = f / FPS
        flock.step(now)
        flock.rows(now)
        if b.slot is None or b.last is None:
            continue
        x, y, _, size, pts = b.last
        lit = [(pts[i], pts[i + 1]) for i in range(0, len(pts), 11) if pts[i + 2] > 0.02]
        if lit and out["first"] is None:
            out["first"] = min(math.hypot(px - x, py - y) for px, py in lit) / size
        if now < fm.CONDENSE:
            out["far"] = max([out["far"]] + [math.hypot(px - x, py - y) / size for px, py in lit])
            for name, *_, a in shown_names(flock, now):
                if name == b.shown:
                    out["leak"] = max(out["leak"], a)
        if b.old is not None:  # Crossfading to a new grain count: not settled yet.
            continue
        if parts.get("of") is not b.grains:  # Its parts, again whenever its grains are rebuilt for the count.
            parts = {"of": b.grains, "limb": [i for i, g in enumerate(b.grains) if g[4] == 2 and g[3]],
                     "bands": [i for i, g in enumerate(b.grains) if g[4] in (0, 3) and g[3]],
                     "rings": [i for i, g in enumerate(b.grains) if g[4] == 1 and g[3]]}
        light = fm.LOOP_REST * stage.dim * (1.0 - 0.45 * fm.smooth(b.behind))  # As _body_rows lights it.
        if b.breath(now) == 1.0 and flock.quiet:
            light *= (1.0 - (1.0 - fm.QUIET) * flock.quiet) ** fm.SCREEN_GAMMA
        settled = fm._planet_shape(b.grains, b.mats(), x, y, size, light, b.breath(now), 1.0)
        for o, k in flock._sparks(b):  # Its sparkle slots, evened out as _body_rows draws them.
            settled[o] *= k
        flock._surface(settled, b, x, y, size, light * b.breath(now) ** fm.SCREEN_GAMMA, b.spec.phase)
        for part, idx in parts.items():
            if part != "of" and part not in done and idx and all(math.hypot(pts[i * 11] - settled[i * 11], pts[i * 11 + 1] - settled[
                    i * 11 + 1]) < 0.5 and abs(pts[i * 11 + 2] - settled[i * 11 + 2]) < 0.002 for i in idx):
                done[part] = now - b.born
        moons = [y_ for y_ in b.young if y_.slot is not None]
        if "moons" not in done and moons and all(now - max(y_.born, b.born + 0.8 * fm.CONDENSE) >= fm.MOON_CONDENSE
                                                 for y_ in moons):
            done["moons"] = now - b.born
        for o in flock.bodies.values():
            if o is not b and o.last is not None:
                w, h = o.system()  # Its box as the seats see it: what the world has now.
                box = (o.last[0] - w * o.last[3], o.last[1] - h * o.last[3], o.last[0] + w * o.last[3],
                       o.last[1] + h * o.last[3])
                out["gap"] = min([out["gap"]] + [fm._gap((px, py, px, py), box) for px, py in lit])
    for part in ("limb", "bands", "rings", "moons"):
        out[part] = done.get(part, 0.0 if part == "rings" and not parts.get("rings") else 9.9)
    if not parts.get("rings"):
        out["rings"] = out["bands"]
    out["first"] = out["first"] or 0.0
    return out


def lit_night(count=200):
    """Test 1 over the first count ids: whether it holds (see planet_checks)."""
    # 1: at 24 and 33 px every planet shows its limb and a curved band; it is lit from the upper
    # left (its lit grains 1.1 to 2.0 times its night ones, as NIGHT_FLOOR 0.6 allows), bright enough beside the
    # loop, its centre never brighter than its lit side, and
    # nothing behind it shows across its disc (band grains on the far side, rings behind it).
    worst_c, worst_q, most_q, back, bare, means = 0.0, 1e9, 0.0, 0.0, [], []
    for tall in (24.0, 33.0):
        for k in range(count):
            tid = f"oak/t{k}"
            sp = fm.planet_spec(tid)
            bands, storm = fm.rails(sp, tall)
            if bands < 1:  # A ringless world goes without a storm 20% of the time: its bands carry it.
                bare.append((tid, tall))
            b = fm.Body(tid, tid, "opus", 0.0, None, 0.0, fm.OVERLAY, 7)
            for ph in (0.0, 7.0, 19.0):
                b.phase = ph
                grains = fm.build_planet(tid, 160, tall)
                pts = fm._planet_shape(grains, b.mats(), 0.0, 0.0, tall / 2, 1.0, 1.0, 1.0)
                rows = [(pts[i], pts[i + 1], pts[i + 2], g[4]) for i, g in zip(range(0, len(pts), 11), grains)]
                centre = max([v for x, y, v, _ in rows if math.hypot(x, y) < 0.35 * tall / 2] or [0.0])
                worst_c = max(worst_c, centre / max(v for *_, v, _ in rows))
                # Per grain, on screen (the overlay writes sRGB): lit surface grains (n . L over 0.3) against night
                # ones (under -0.3), and the mean of every drawn grain against a loop rest grain (1).
                r0, lit, night = tall / 2, [], []
                for (x, y, v, part), zn in zip(rows, pts[3::11]):
                    if part != 1 and v > 0.002:
                        face = x / r0 * fm._LIGHT[0] + y / r0 * fm._LIGHT[1] + min(1.0, zn / 0.45) * fm._LIGHT[2]
                        (lit if face > 0.3 else night if face < -0.3 else []).append(v ** (1 / 2.2))
                if lit and night:
                    q = (sum(lit) / len(lit)) / (sum(night) / len(night))
                    worst_q, most_q = min(worst_q, q), max(most_q, q)
                drawn = [v ** (1 / 2.2) for v in pts[2::11] if v > 0.002]
                means.append(sum(drawn) / len(drawn))
                for (x, y, v, part), zn, held in zip(rows, pts[3::11], fm._still(grains, b.mats())):
                    if part == 1 and held[2] < 0.0 and math.hypot(held[0], held[1]) < 0.95:
                        back = max(back, v)  # A ring behind the planet, inside its disc.
                    elif part in (0, 3) and zn < 0.0:
                        back = max(back, v)  # A band or storm grain on the far side.
    print(f"test 1: {2 * count} planets at 24 and 33 px: {len(bare)} lack a band; upper-left "
          f"lit grains {worst_q:.2f} to {most_q:.2f} times the night ones on screen (1.1 to 2.0); its drawn grains' mean on screen "
          f"{min(means):.2f} of a loop rest grain at least (judged against the loop in the p3 frames); centre at most {worst_c:.2f} of the brightest "
          f"grain (1.00 or less: the lit side may match it, never pass it); brightest grain behind the disc {back:.3f} (0)")
    return not bare and worst_c <= 1.0 and back <= 0.001 and 1.1 <= worst_q and most_q <= 2.0


def planet_checks():
    """The Designer's tests the model can measure without GL: 1 (centre and peak), 2 (no grain between bodies), 3
    (neighbour pairs), 4 (two processes), 5 (moonlets hide and count), 8 (shimmer), 9 (asking) and 10 (grains)."""
    ok = True
    ok &= lit_night()
    glow = world_glow()
    print(f"glow: the twelve worlds' total light on screen, in loop rest grains: {sum(t for t, _ in glow) / 12:.1f} on average "
          f"(least {min(t for t, _ in glow):.1f}); 90th-percentile grain {sum(p for _, p in glow) / 12:.2f}")
    # 3: neighbour pairs.
    rng = random.Random(7)
    pairs = [(f"x{rng.getrandbits(40)}", f"x{rng.getrandbits(40)}") for _ in range(5000)]

    def differ(a, b):
        tilt = (a.tilt > 0) != (b.tilt > 0) or abs(math.degrees(a.tilt - b.tilt)) >= 20.0
        return (a.rings != b.rings) + tilt + (fm.rails(a, 33.0)[0] != fm.rails(b, 33.0)[0]) >= 2  # Bands shown.
    good = sum(differ(fm.planet_spec(a), fm.planet_spec(b)) for a, b in pairs)
    print(f"test 3: {good} of {len(pairs)} random pairs differ in 2 of the 3 silhouette cues "
          f"({100.0 * good / len(pairs):.1f}%; 90 wanted, the rules' ceiling about 90.3)")
    ok &= good >= 0.89 * len(pairs)
    # 4: the same ids give the same rows in another process.
    code = ("import sys, hashlib; sys.path.insert(0, 'desktop'); import familiars_capture as c; "
            "print(c.planet_digest())")
    other = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=os.path.join(HERE, ".."))
    same = other.stdout.strip() == planet_digest()
    print(f"test 4: twelve ids' rows over a settled run, in two processes: {'identical' if same else 'DIFFERENT'}")
    ok &= same
    # 2, 5 and 10 over a run of ten threads with moonlets (6 on one planet), every report pulsing.
    flock = layout_flock(10)
    for c in range(6):
        flock.spawn("t5", f"t5c{c}", -20.0)
    stray, hidden_lit, apart, frames, pool, clear = 0.0, 0.0, 0, 0, 0, 1e9
    over, middle, level, run = 0.0, 0, 0.0, {}  # Moon peak past its parent's; grains in a moon's middle; level pairs.
    for f in range(-120, round(24.0 * FPS)):
        now = f / FPS
        flock.step(now)
        rows = flock.rows(now)
        if f < 0:
            continue
        pool = max(pool, flock.pool.total())
        for b in flock.bodies.values():
            x, y, _, size, pts = b.last
            for yg in b.young:
                if yg.slot is None or yg.at is None:
                    continue
                xv, yv, zv, s = yg.at
                seg = [rows[i * 11 + 2] for i in fm.slot_range(yg.slot, yg.grains) if i * 11 + 2 < len(rows)]
                if zv < 0.0 and math.hypot(xv, yv) < 1.0 - s / size:  # Wholly behind the disc.
                    hidden_lit = max([hidden_lit] + seg)
                if zv >= 0.0 and yg.k < fm.DEBRIS:  # In front: its gap to the limb, px.
                    clear = min(clear, (math.hypot(xv, yv) - 1.0) * size - s)
                over = max([over] + [d - max(p[2] for p in zip(*[iter(pts)] * 11)) for d in seg])
                mx, my = x + xv * size, y + yv * size
                middle += sum(1 for i in fm.slot_range(yg.slot, yg.grains) if rows[i * 11 + 2] > 0.02
                              and math.hypot(rows[i * 11] - mx, rows[i * 11 + 1] - my) < 0.35 * s)
            moons = [yg for yg in b.young if yg.at is not None and yg.k < fm.DEBRIS]
            for i, p_ in enumerate(moons):  # Two moons level on either side of the disc, both in view.
                for q in moons[i + 1:]:
                    key = (b.tid, p_.k, q.k)
                    flat = [abs(math.atan2(m.at[1], abs(m.at[0]))) < math.radians(15.0) for m in (p_, q)]
                    if all(flat) and p_.at[0] * q.at[0] < 0.0 and min(p_.at[2], q.at[2]) > -0.2:
                        run[key] = run.get(key, 0.0) + 1.0 / FPS
                        level = max(level, run[key])
                    else:
                        run[key] = 0.0
        b = flock.bodies["t0"]  # Three moonlets: apart enough to count, each a moonlet's width from the others.
        spots = [(b.last[0] + yg.at[0] * b.last[3], b.last[1] + yg.at[1] * b.last[3]) for yg in b.young
                 if yg.at is not None and not (yg.at[2] < 0.0 and math.hypot(*yg.at[:2]) < 1.0)]
        frames += 1
        apart += all(math.dist(p, q) >= 7.0 for i, p in enumerate(spots)
                     for q in spots[i + 1:])
        centres = [(o.last[0], o.last[1], fm.SYSTEM * o.last[3] + 1.0) for o in flock.bodies.values()]
        for i in range(0, len(rows), 11):
            if rows[i + 2] > 0.02:
                stray = max(stray, min(math.hypot(rows[i] - cx, rows[i + 1] - cy) - r for cx, cy, r in centres))
    print(f"test 2: the farthest lit grain outside its planet's system {stray:.2f} px (0: nothing between bodies)")
    print(f"test 5: brightest moonlet grain wholly behind its disc {hidden_lit:.3f} (0); three moonlets countable "
          f"(7 px apart, hidden ones aside) in {100.0 * apart / frames:.0f}% of frames; a moonlet in front clears the "
          f"limb by {clear:.1f} px at least (3); six on one planet: "
          f"{sum(1 for y_ in flock.bodies['t5'].young if y_.k >= fm.DEBRIS)} of them small; a moon's peak past its "
          f"parent's by {max(0.0, over):.3f} at most (0); {middle} lit grains in a moon's middle (0); two moons level on "
          f"either side for {level:.1f} s at a stretch at most")
    print(f"test 10: ten threads with {sum(len(o.young) for o in flock.bodies.values())} moonlets take {pool} slots "
          f"(1800)")
    ok &= stray <= 0.01 and hidden_lit <= 0.01 and pool <= fm.POOL and clear >= 3.0 and over <= 0.0 and not middle
    # 8: one hit peaks at +55%; three in one second at one point stay at +70% or less; all ends within 1.4 s.
    flock = fm.Familiars(fm.OVERLAY)
    flock.hits = [(0.2, 0.0, fm.SHIMMER_PEAK)]
    lone = max(flock.shimmer(u / 400, 0.0) for u in range(400))
    flock.hits = [(0.2, 0.0, fm.SHIMMER_PEAK), (0.2, 0.4, fm.SHIMMER_PEAK), (0.2, 0.8, fm.SHIMMER_PEAK)]
    most = max(flock.shimmer(u / 200, t / 30) for u in range(200) for t in range(0, 70))
    flock.hits = [(0.2, 0.0, fm.SHIMMER_PEAK)] * 3  # Three at once, at one place: the soft clip's ceiling.
    once = max(flock.shimmer(u / 400, 0.0) for u in range(400))
    late = max(flock.shimmer(u / 200, 0.8 + 1.4) for u in range(200))
    far = max(flock.shimmer(0.7, t / 60) for t in range(0, 72))  # Half the path from the hit.
    print(f"test 8: one hit peaks at +{100 * lone:.0f}% (55); three in a second at +{100 * most:.0f}% at most, three at "
          f"once +{100 * once:.1f}% (70); "
          f"+{100 * late:.1f}% 1.4 s after the last (0); half the path away +{100 * far:.1f}% at most (faint)")
    ok &= abs(lone - 0.55) < 0.005 and most <= 0.7001 and 0.6 < once <= 0.7001 and late == 0.0
    # 9: six planets, one asking: in every 2 s window its limb is 1.4 times every other limb at least once, and it is
    # the only still planet.
    flock = layout_flock(6)
    asker = flock.bodies["t1"]
    asker.asking_at = None
    for f in range(-120, round(12.0 * FPS)):
        now = f / FPS
        if f == 0:
            flock.ask("t1", 0.0)
        flock.step(now)
        rows = flock.rows(now)
        if f == 0:
            limbs, still, total = [], [], []
        if f < 0:
            continue
        peaks = {}
        for o in flock.bodies.values():
            idx = [i for i, g in zip(fm.slot_range(o.slot, len(o.grains)), o.grains) if g[4] == 2 and g[3]]
            peaks[o.tid] = max(rows[i * 11 + 2] for i in idx)
        limbs.append((now, peaks["t1"] / max(v for k, v in peaks.items() if k != "t1")))
        total.append((now, sum(rows[i * 11 + 2] for i in fm.slot_range(asker.slot, len(asker.grains))) +
                      sum(rows[i * 11 + 2] for yg in asker.young if yg.slot is not None
                          for i in fm.slot_range(yg.slot, yg.grains))))
        still.append((now, asker.rate, min(o.rate for o in flock.bodies.values() if o is not asker)))
    windows = [max(r for t, r in limbs if w <= t < w + 2.0) for w in [k * 0.5 for k in range(21)]]
    swing = max(min(v for t, v in total if w <= t < w + 2.0) / max(v for t, v in total if w <= t < w + 2.0)
                for w in [k * 0.5 for k in range(21)])
    print(f"test 9: the asking limb against the brightest other, best in each 2 s window: least {min(windows):.2f} "
          f"(1.4); its total light's least over its most in any 2 s window, at most {swing:.2f} (0.45); "
          f"its spin rate after 1.3 s {max(r for t, r, _ in still if t > 1.3):.2f} (0), the others' least "
          f"{min(o for _, _, o in still):.2f}")
    ok &= min(windows) >= 1.4 and swing <= 0.45 and max(r for t, r, _ in still if t > 1.3) == 0.0 and min(o for _, _, o in still) > 0.5
    return ok


def world_glow(mod=fm, ids=SHEET_IDS, tall=33.0):
    """Each world's light on screen against the loop's rest grain (1.0): (total over its grains, its 90th-percentile
    drawn grain), one id after another at 33 px and 160 slots, phase 4 s. The overlay writes sRGB, so a grain of value
    v shows as v ** (1 / 2.2). mod: the familiars module to measure, so another commit compares."""
    out = []
    for tid in ids:
        b = mod.Body(tid, tid, "opus", 0.0, None, 0.0, mod.OVERLAY, 7)
        b.phase = 4.0
        pts = mod._planet_shape(mod.build_planet(tid, 160, tall), b.mats(), 0.0, 0.0, tall / 2, mod.LOOP_REST, 1.0, 1.0)
        seen = sorted((v / mod.LOOP_REST) ** (1.0 / 2.2) for v in pts[2::11] if v > 0.002)
        out.append((sum(seen), seen[int(0.9 * (len(seen) - 1))]))
    return out


def planet_digest():
    """A digest of twelve ids' rows over a settled run on the main overlay: the same in every process."""
    import hashlib
    flock = orrery_flock(fm.OVERLAY, [(SHEET_IDS[k], f"Thread {k}", "opus") for k in range(12)], P1_MOONS)
    for f in range(0, 120):
        flock.step(f / FPS)
        rows = flock.rows(f / FPS)
    return hashlib.sha256(repr([round(v, 9) for v in rows]).encode()).hexdigest()


def core(count=30):
    """The fast core: one honest sample of each guard that has caught a real fault, for every deploy (about 20 s on
    the build machine). check stays the full sweep, run by hand. count: the ids for the lit/night ratio and the bloom
    cap, at their fixed sizes. Returns whether every bar held."""
    ok = lit_night(count)
    ok &= haze_check(count)
    changes, bad = orbit_names(fm.COMPANION, 10, 0.5)  # Every body passes five seats' places.
    print(f"names over half an orbit on the stage at 10 threads: {changes} changes of a shown text (0); {bad} frames a "
          f"name's stretch was out of order, left the stage or was under its floor (0)")
    ok &= not changes and not bad
    gap, shown, honest = landed_room(20, 60.0)  # Each of the six hovered once.
    print(f"landed lines on the stage: 20 land and one leaves; {shown} show, and with the fold's count they "
          f"{'add up' if honest else 'DO NOT add up'} to the 19 landed; least gap {gap:.1f} px")
    ok &= honest and gap > 0.0
    ok &= landing_seats_check()
    for n in (6, 10, 15):  # A birth shows within 3 s; no name crosses another body; names and bodies keep apart.
        c = visible_case(fm.COMPANION, n, 2)
        good = c["seen"] is not None and c["born"] >= 0.0 and c["body"][0] >= 2.0 and c["names"][0] > 0.0 and (
            not c["over"])
        print(f"the stage at {n} threads, two moons each: the newborn lit after {c['seen']} s; least body gap "
              f"{c['body'][0]:.1f} px (2); least name gap {c['names'][0]:.1f} px (0); {len(c['over'])} frames a name "
              f"crossed another body (0)" + ("" if good else " FAILED"))
        ok &= good
    least, empty = detail_room(fm.COMPANION, 6)
    print(f"hover detail on the stage at 6 threads: least gap {least:.1f} px ({8.0 * fm.COMPANION.name_scale:.1f}); "
          f"{empty} showed nothing or broke one alignment (0)")
    ok &= least >= 8.0 * fm.COMPANION.name_scale - 0.01 and not empty
    return ok


def check(timed=True):
    """The motion limits over the whole life script and the orrery, and the flights tick at 0, 3, 6 and 10 threads.
    Exits non-zero if a limit is broken or, when timed, the tick goes over budget."""
    from array import array
    ok = True
    sc = new_scene(760)
    flock = fm.Familiars(fm.OVERLAY)
    scene, events, length = life_script()
    m = Motion("life")
    simulate(sc, flock, scene, events, length, LIFE_PRE, m)
    ok &= m.report()
    sc = new_scene(770)
    flock = orrery_flock(fm.COMPANION, ORRERY, {"t0": 3, "t2": 2, "t3": 1}, asking=("t1",))
    m = Motion("orrery")
    simulate(sc, flock, [(-8.0, {"state": "ready"})], list(ORRERY_EVENTS), 8.0, 8.0, m)
    ok &= m.report()
    # A body asks, is answered and asks again: the second ask shows as fully as the first.
    flock = fm.Familiars(fm.OVERLAY)
    flock.add("a", "Again", "opus", 0.0)
    peaks = []
    for at, what in ((1.0, "ask"), (4.0, "answered"), (4.4, "ask"), (8.0, "answered")):
        while (flock.last_t or 0.0) < at:
            flock.step((flock.last_t or 0.0) + 1 / FPS)
            flock.rows(flock.last_t)
        peaks.append(flock.bodies["a"].asking(flock.last_t))
        getattr(flock, what)("a", at)
    print(f"ask again: asking {peaks[1]:.2f} before the answer, {peaks[3]:.2f} before the second answer")
    ok &= peaks[1] > 0.99 and peaks[3] > 0.99
    # An agent kind with no model picks its family by its own name, camel case and all.
    kinds = {("claudeAgent", None): "bell", ("codex", None): "star", ("codexAgent", None): "star",
             ("antigravity", None): "whorl", ("antigravityAgent", None): "whorl", ("piAgent", None): "pod",
             ("herdr", None): "pod", ("pi", "claude-opus-5-5"): "bell", ("antigravity", "claude-sonnet-5-5"): "bell",
             ("claudeAgent", "gpt-6.2-sol"): "star", ("someAgent", None): "pod"}
    wrong = {k: fm.family_of(*k) for k, want in kinds.items() if fm.family_of(*k) != want}
    print(f"families: {len(kinds) - len(wrong)} of {len(kinds)} agent and model pairs right" +
          (f"; wrong: {wrong}" if wrong else ""))
    ok &= not wrong
    # Each body hovered in turn, on the stage over a whole lap and on the main overlay at 10 threads: its detail line
    # stays 24 px inside, at most DETAIL_WIDE a line, and 16 px off the loop's box and the hint.
    for flock in (orrery_flock(fm.COMPANION, ORRERY, {"t0": 3, "t2": 2, "t3": 1}, asking=("t1",)), layout_flock(10)):
        st = flock.stage
        edge, worst, shown = st.box[0] - 24.0, 1e9, 0
        lx, ly = fm.LOOP_BOX
        keep_off = [(-lx - 16.0, -ly - 16.0, lx + 16.0, ly + 16.0)]
        if st.hint:
            keep_off.append((-st.hint[0] - 16.0, st.hint[1] - 16.0, st.hint[0] + 16.0, st.hint[2] + 16.0))
        tids = list(flock.bodies)
        for tid in tids:
            flock.detail(tid, model="claude-opus-5-5", doing="Writing the landing copy for the new release page",
                         since=-260.0)
        for f in range(0, round(60.0 * FPS), 5):
            now = f / FPS
            flock.hover(tids[f // 300 % len(tids)])
            flock.step(now)
            flock.rows(now)
            for text, x, yy, _, _, anchor in flock.details(now):
                shown += 1
                w = flock.measure_label(text)
                x0 = x - w if anchor == "r" else x if anchor == "l" else x - w / 2.0
                t = yy - (4.0 * st.name_scale if anchor != "c" else 0.0)
                box = (x0, t, x0 + w, t + 11.0 * st.name_scale)
                worst = min([worst, edge - (x0 + w), x0 + edge, fm.DETAIL_WIDE - w] + [-1.0 for o in keep_off if
                                                                                    fm._gap(box, o) < 0.0])
        where = "stage" if st is fm.COMPANION else "main overlay"
        print(f"detail line on the {where}: {shown} lines shown; least room inside the 24 px margin, the "
              f"{fm.DETAIL_WIDE:.0f} px width and clear of the loop and hint {worst:.3f} px")
        ok &= worst >= -0.01 and shown > 0  # A line may touch its margin exactly.
    for n in (11, 20, 40):
        gap, shown, honest = landed_room(n)
        print(f"landed lines on the stage: {n} land and one leaves; {shown} show beside six bodies, and with the fold's "
              f"count they {'add up' if honest else 'DO NOT add up'} to the {n - 1} landed; least gap from a line to a "
              f"grain, name, detail line or another line {gap:.1f} px")
        ok &= honest and gap > 0.0
    for stage in (fm.OVERLAY, fm.COMPANION):
        for n in (3, 6, 10):
            c = condense_check(stage, n)
            where = "stage" if stage is fm.COMPANION else "main overlay"
            print(f"birth on the {where} at {n} threads: frame one's nearest lit grain {c['first']:.2f} R from the "
                  f"centre (1.0 or more: no ball); farthest {c['far']:.2f} R (3.0); settled at limb {c['limb']:.2f} s, "
                  f"bands {c['bands']:.2f} s, rings {c['rings']:.2f} s, moonlets {c['moons']:.2f} s; its name's most "
                  f"alpha before it settles {c['leak']:.3f} (0); least gap to another planet's system {c['gap']:.1f} px")
            # Its whole system's box clear of the others' only where the stage can hold every box apart: always on
            # the main overlay's seats, and on the stage's orbit up to 4 threads (its moons give it the orbit box).
            ok &= c["first"] >= 1.0 and c["far"] <= 3.01 and c["leak"] == 0.0 and (
                c["gap"] > 0.0 or stage is fm.COMPANION and n > 4)
            ok &= c["limb"] <= c["bands"] <= c["rings"] <= c["moons"] <= 1.6 + fm.MOON_CONDENSE
    for stage in (fm.OVERLAY, fm.COMPANION):
        for n in (6, 10):
            w = long_room(stage, n)
            print(f"long names on the {'stage' if stage is fm.COMPANION else 'main overlay'} at {n} threads: "
                  f"{w['unnamed']} settled bodies without a name; a name passes its room by {w['over']:.1f} px at most; "
                  f"least gap to the loop or the hint {w['loop']:.1f} px; between names {w['names']:.1f} px, on one row "
                  f"{w['row']:.1f} px ({fm.NAME_SPACE * stage.name_scale:.1f}); "
                  f"pulled in {w['pull']:.1f} px more than with short names")
            ok &= w["unnamed"] == 0 and w["over"] <= 0.01 and w["loop"] > 0.0 and w["names"] > 0.0 and w["pull"] <= 0.5
            ok &= w["row"] >= fm.NAME_SPACE * stage.name_scale - 0.5
    for n in (6, 10):  # A name never runs into a landed line: it ends LANDED_GAP short of the columns.
        w = long_room(fm.COMPANION, n, landed=12)
        print(f"long names beside 12 landed lines on the stage at {n} threads: {w['unnamed']} settled bodies without a "
              f"name; least gap from a name to a landed stack {w['landed']:.1f} px ({fm.LANDED_GAP:.0f}); between "
              f"names {w['names']:.1f} px")
        ok &= w["unnamed"] == 0 and w["landed"] >= fm.LANDED_GAP - 0.5 and w["names"] > 0.0
    for stage in (fm.OVERLAY, fm.COMPANION):  # Hovered, a cut name gives way to its detail; an uncut one stays.
        for short in (False, True):
            flock = long_flock(stage, 6, short=short)
            b = flock.bodies["t3"]  # 200 characters: cut.
            for f in range(-120, 60):
                if f == 0:
                    flock.hover("t3")
                flock.step(f / FPS)
                flock.rows(f / FPS)
                flock.details(f / FPS)  # As the overlay asks for it each frame.
            now = 59 / FPS
            ns = stage.name_scale
            mine = [a for name, *_, a in shown_names(flock, now) if name == b.shown]
            lines = flock.details(now)
            first = lines[0][2] - (4.0 * ns if lines and lines[0][5] != "c" else 0.0) if lines else None
            top = b.last[1] + b.low + fm.NAME_GAP
            want = 16.0 * ns if short else 0.0  # A whole name's detail goes under it; a cut name's takes its place.
            where = "stage" if stage is fm.COMPANION else "main overlay"
            # Its place is that one, or, when that is blocked, above its own body: next to it, and over no other body,
            # young or name. Blocked as details() keeps off them: each grown by 8 px at name scale 1. With no room
            # anywhere it shows nothing and its name stays lit (the builder's hover survey bounds how often).
            if not lines:
                place, fit = "none, its name lit", bool(mine) and mine[0] > 0.2
            elif abs(first - top - want) <= 1.0:
                place, fit = "its own", True
            else:
                r, g = fm.reach(b.plan) * b.last[3], 8.0 * ns
                block = []
                for text, x, yy, _, _, anchor in lines:
                    w = flock.measure_label(text)
                    x0 = x - w if anchor == "r" else x if anchor == "l" else x - w / 2.0
                    t = yy - (4.0 * ns if anchor != "c" else 0.0)
                    block.append((x0, t, x0 + w, t + 11.0 * ns))
                bodies = [(o.last[0] - fm.reach(o.plan) * o.last[3], o.last[1] - fm.reach(o.plan) * o.last[3],
                           o.last[0] + fm.reach(o.plan) * o.last[3], o.last[1] + fm.reach(o.plan) * o.last[3])
                          for o in flock.bodies.values() if o is not b and o.last is not None]
                bodies += [yg.box[:4] for o in flock.bodies.values() for yg in o.young if yg.slot is not None and yg.box]
                names = [(x0, t, x1, t + 14.0 * ns) for name, x0, t, x1, a in shown_names(flock, now)
                         if a > 0.01 and name != b.shown]
                grown = [(o[0] - g, o[1] - g, o[2] + g, o[3] + g) for o in bodies + names]
                below = [(c[0] - 4.0, c[1] - 2.0 + top + want - first, c[2] + 4.0, c[3] + 2.0 * ns + top + want - first)
                         for c in block]  # A line's box as details() fits it: 4 px each side, 2 over, 13 x scale.
                blocked = any(fm._gap(c, o) < 0.0 for c in below for o in grown)
                gap = b.last[1] - r - max(c[3] for c in block)  # Its last line's foot to its own body's top.
                beside = min(c[0] for c in block) < b.last[0] + r and b.last[0] - r < max(c[2] for c in block)
                covers = any(fm._gap(c, o) < 0.0 for c in block for o in bodies + names)
                fit = blocked and 0.0 < gap <= 16.0 and beside and not covers
                place = (f"above (its own blocked {blocked}, {gap:.1f} px over its own body, beside it {beside}, "
                         f"over another body, young or name {covers})")
            print(f"hover on the {where}, {'whole' if short else 'cut'} name: name alpha "
                  f"{mine[0] if mine else 0.0:.2f}, detail's first line "
                  f"{first - top if first is not None else float('nan'):.1f} px under the name's top "
                  f"({want:.1f} at its own place); its place {place}")
            ok &= fit and (bool(mine) and mine[0] > 0.2 if short or not lines else not mine)
    from flights_capture import NAMES as TITLES  # The builder's invented thread titles, at real length.
    titles = list(TITLES) + [LONG[3], "AntidisestablishmentarianismFloccinaucinihilipilificationism"]
    for stage in (fm.OVERLAY, fm.COMPANION):
        for k in range(0, len(titles), 10):
            group = titles[k:k + 10]
            mid, over, unnamed = word_cuts(stage, group, len(group))
            print(f"word cuts on the {'stage' if stage is fm.COMPANION else 'main overlay'}, titles {k + 1} to "
                  f"{k + len(group)}: {len(mid)} shown texts end inside a word{(' ' + repr(mid)) if mid else ''}; a text "
                  f"passes its room by {over:.1f} px at most; {unnamed} settled bodies without a name")
            ok &= not mid and over <= 0.01 and not unnamed
    for stage in (fm.OVERLAY, fm.COMPANION):  # Names stay still: over two full orbits, no shown text changes.
        for n in (6, 10, 20):
            changes, bad = orbit_names(stage, n)
            print(f"names over two orbits on the {'stage' if stage is fm.COMPANION else 'main overlay'} at {n} threads:"
                  f" {changes} changes of a shown text (0); {bad} frames a name's stretch was out of order, left the "
                  f"stage or was under its floor (0)")
            ok &= not changes and not bad
    # Two bodies closer than the row gap: the name stays whole, inside the stage, at least its floor wide.
    for stage, xs in ((fm.COMPANION, (352.0, 348.0)), (fm.COMPANION, (300.0, 260.0))):
        flock = long_flock(stage, 2)
        for f in range(-60, 0):
            flock.step(f / FPS)
            flock.rows(f / FPS)
        a, b = flock.bodies.values()
        for o, x in zip((a, b), xs):
            o.last = (x, 40.0) + o.last[2:]
        flock._cut()
        x0, x1 = a.name_span(xs[0])
        edge = stage.box[0] - 24.0
        good = a.span[0] <= a.span[1] and -edge - 0.01 <= x0 and x1 <= edge + 0.01 and a.room_w >= fm.NAME_FLOOR
        print(f"bodies at x = {xs[0]:.0f} and {xs[1]:.0f} on the stage: the name draws {x0:.1f} to {x1:.1f} "
              f"({x1 - x0:.1f} px, room {a.room_w:.0f}), inside the stage: {good}")
        ok &= good
    flock = long_flock(fm.OVERLAY, 3)  # A finishing body passes 10 px from a seated one: the seated name stays centred.
    for f in range(-60, 0):
        flock.step(f / FPS)
        flock.rows(f / FPS)
    a, b = list(flock.bodies.values())[:2]
    flock.finish(b.tid, -0.5)
    b.last = (a.last[0] + 10.0, a.last[1]) + b.last[2:]
    flock._cut()
    x0, x1 = a.name_span(a.last[0])
    print(f"a finishing body 10 px from a seated one: its name's middle {((x0 + x1) / 2.0 - a.last[0]):+.1f} px from "
          f"its body (0)")
    ok &= abs((x0 + x1) / 2.0 - a.last[0]) < 0.5
    # A hovered cut body lands, is dropped and resumes: its name shows. One whose detail finds no room keeps its name.
    for spaced in (True, False):
        flock = long_flock(fm.OVERLAY, 6)
        if not spaced:
            flock.measure_label = lambda text: 1e4
        b = flock.bodies["t3"]
        for f in range(-60, 60):
            if f == 0:
                flock.hover("t3")
            flock.step(f / FPS)
            flock.rows(f / FPS)
            flock.details(f / FPS)
        if spaced:
            name, plan = b.name, b.family
            flock.finish("t3", 1.0)
            fm.drop_now(flock, "t3")
            b = flock.add("t3", name, plan, 1.2)
            for f in range(72, 360):
                flock.step(f / FPS)
                flock.rows(f / FPS)
                flock.details(f / FPS)
        now = flock.last_t
        shown = [a for name, *_, a in shown_names(flock, now) if name == b.shown]
        what = "landed, dropped and resumed" if spaced else "hovered with no room for its detail"
        print(f"a cut body {what}: its name's alpha {shown[0] if shown else 0.0:.2f}; hovered "
              f"{flock.hovered is not None}")
        ok &= bool(shown) and shown[0] > 0.2
    flock = fm.Familiars(fm.OVERLAY)  # One birth among 100 threads: its frame's cost.
    for k in range(100):
        flock.add(f"h{k}", f"Thread {k}", "opus", -30.0, later=True)
    flock.placed(-30.0)
    for f in range(-60, 0):
        flock.step(f / FPS)
        flock.rows(f / FPS)
    nb = flock.add("nb", "Newborn", "neon", 0.0)
    nb.origin, nb.back = (168.0, -4.0), (-1.0, 0.0)
    began = time.perf_counter()
    flock.step(0.0)
    flock.rows(0.0)
    print(f"one birth frame among 100 threads: {1000 * (time.perf_counter() - began):.1f} ms")
    for stage in (fm.OVERLAY, fm.COMPANION):
        for n in (6, 10):
            least, empty = detail_room(stage, n)
            print(f"hover detail on the {'stage' if stage is fm.COMPANION else 'main overlay'} at {n} threads, each "
                  f"body in turn: least gap to bodies, young, hair, names, the loop, the hint and landed lines "
                  f"{least:.1f} px ({8.0 * stage.name_scale:.1f}); {empty} showed nothing or broke one alignment")
            ok &= least >= 8.0 * stage.name_scale - 0.01 and not empty
    st = copy.deepcopy(fm.OVERLAY)  # A fresh main overlay: none of its seats solved yet.
    st._seats, st._boxes, st._rows, st._bottoms, st._under, st._next_rank = [], [], [], [], None, 0
    began = time.perf_counter()
    for k in range(500):
        st.seat(k)
    took, began = time.perf_counter() - began, time.perf_counter()
    st.seat(500)
    last = time.perf_counter() - began
    print(f"seats: 500 on the main overlay solved in {took:.2f} s, the 501st in {1000 * last:.1f} ms; rows go "
          f"{max(y for _, y in st._seats):.0f} px under the loop")
    ok &= took < 20.0 and last < 0.5
    for n in (1, 3, 6, 10, 15, 20):
        g = room(n)
        print(f"main overlay {n:2d} threads, window {layout_flock(n).needed_height():.0f} px tall: least gap to the loop {g['loop']:.0f} px (20), to the hint {g['hint']:.0f} px "
              f"(16), below the loop's top {g['above']:.0f} px (0), between names {f"{g['names']:.0f} px" if g['names'] < 1e8 else "(one name)"}, to the window's "
              f"edge {g['edge']:.0f} px, a pulse to the hint {g['pulse']:.0f} px (8)")
        ok &= g["loop"] >= 20.0 and g["hint"] >= 16.0 and g["above"] >= 0.0 and g["names"] > 0.0 and g["edge"] > 0.0 and g["pulse"] >= 8.0
    fams = ["opus", "neon", "sol", "herdr", "pi"]
    for stage, n in ((fm.OVERLAY, 0), (fm.OVERLAY, 3), (fm.OVERLAY, 6), (fm.OVERLAY, 10), (fm.COMPANION, 10),
                     (fm.ALWAYS, 10), (fm.OVERLAY, 15), (fm.OVERLAY, 20)):
        threads = [(f"t{k}", f"Thread {k}", fams[k % 5]) for k in range(n)]
        moons = {f"t{k}": (3, 1, 2, 0)[k % 4] for k in range(n)}
        # Young arrive between bodies, in the order the live list may bring them.
        flock = fm.Familiars(stage)
        for k, (tid, name, fam) in enumerate(threads):
            flock.add(tid, name, fam, -38.0 + k, seat=0.55 + fm.TAU * k / max(1, n))
            for c in range(moons[tid]):
                flock.spawn(tid, f"{tid}c{c}", -37.5 + k + 0.1 * c)
        for tid in ("t1", "t3") if n > 3 else ():
            flock.ask(tid, -6.0)
        for f in range(-120, 0):
            flock.step(f / FPS)
            flock.rows(f / FPS)
        ticks, uploads = [], []
        for f in range(240):
            now = f / FPS
            began = time.perf_counter()
            flock.step(now)
            rows = flock.rows(now)
            mid = time.perf_counter()
            array("f", rows)  # What _DustGL._upload does with them.
            ticks.append(1000 * (mid - began))
            uploads.append(1000 * (time.perf_counter() - mid))
        ticks.sort()
        lit = sum(1 for i in range(2, len(rows), 11) if rows[i] > 0.002)
        young = sum(len(b.young) for b in flock.bodies.values())
        where = {id(fm.OVERLAY): "overlay", id(fm.COMPANION): "stage", id(fm.ALWAYS): "always"}[id(stage)]
        drawn = sum(1 for b in flock.bodies.values() if b.slot is not None) + sum(
            1 for b in flock.bodies.values() for y in b.young if y.slot is not None)
        if drawn != n + young:
            bodies = sum(1 for b in flock.bodies.values() if b.slot is not None)
            print(f"  only {drawn} of {n + young} bodies and young have slots ({bodies} of {n} bodies)")
            ok = False
        if flock.pool.total() > fm.POOL:  # Past ten threads the pool grows rather than hide a planet or moonlet.
            print(f"  {flock.pool.total() - fm.POOL} grains past POOL")
            ok &= n > 10
        print(f"{where:7s} {n:2d} threads, {young:2d} subagents: {flock.pool.total():4d} grains in slots, {lit:4d} lit; tick mean "
              f"{sum(ticks) / len(ticks):.2f} ms, p95 {ticks[int(0.95 * len(ticks))]:.2f} ms, max {ticks[-1]:.2f} ms; "
              f"array for upload {sum(uploads) / len(uploads):.2f} ms")
        # The tick budget holds to ten threads; past that, every body and young still has its slots.
        ok &= not timed or n > 10 or ticks[int(0.95 * len(ticks))] < 2.0
    print("ok" if ok else "FAILED")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    setup_engine()
    mode, rest = sys.argv[1], sys.argv[2:]
    if mode == "check":
        check()
    elif mode == "core":  # The fast core for every deploy (see core).
        good = core()
        print("ok" if good else "FAILED")
        sys.exit(0 if good else 1)
    elif mode == "seats":
        good = all([seats_check(seed) for seed in (7, 11, 23)] + [landing_seats_check()])
        print("ok" if good else "FAILED")
        sys.exit(0 if good else 1)
    elif mode == "haze":  # About 40 s.
        good = haze_check()
        print("ok" if good else "FAILED")
        sys.exit(0 if good else 1)
    elif mode == "planets":  # The Designer's tests apart from check, so each run stays short.
        good = planet_checks()
        print("ok" if good else "FAILED")
        sys.exit(0 if good else 1)
    else:
        out = os.path.abspath(rest[0])
        os.makedirs(out, exist_ok=True)
        at = [float(a) for a in rest[1:]]
        if mode == "life":
            life(out, at)
        elif mode == "plain":
            life(out, at, plain=True)
        elif mode == "orrery":
            orrery(out, at)
        elif mode == "layout":
            for n in (1, 3, 6, 10):
                img, flock = layout_still(n, out)
                img.write_to_png(os.path.join(out, f"layout-{n}.png"))
                print(n, "threads:", flock.pool.total(), "grains in use")
        elif mode == "landed":
            landed_still(out)
        elif mode == "p1":
            probe(out)
            p1_sheet(out)
            p1_six(out)
            p1_life(out)
        elif mode in ("p2", "p3"):
            p1_sheet(out, SHEET_IDS + ["oak/t23", "oak/t16"], f"{mode}-sheet.png",
                     "; oak/t23 has two rings, oak/t16 a halo", moon_id="oak/t0")
            good = p1_six(out, mode)
            print("main overlay window for 12 threads:", round(layout_flock(12).needed_height()), "px (370)")
            sys.exit(0 if good else 1)
        elif mode == "visible":
            good = visible_check()
            print("ok" if good else "FAILED")
            sys.exit(0 if good else 1)
        elif mode == "clips":  # Long (minutes): run it on the build machine.
            clips(out)
        elif mode == "strip":  # Every frame drawn for about 16 s: a long job (see p1_strip).
            p1_strip(out)
