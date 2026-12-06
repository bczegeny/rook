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
import subprocess
import sys
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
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
            names += [n + ("landed",) for n in flock.landed_lines(now)]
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
            rows += fm.pulse_rows(flock, [], now, None, len(rows) // 11) + shimmer_rows(flock, now) + self.extra_rows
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
             (S + 0.05, {"send": [{"id": "t0", "name": "Tech"}]}),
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

def family_still(fam, out, t=6.0, moons=2, scale=1.0, ask=False):
    """One family on its own, settled and working (or asking), with its young: (image, body centre in pixels)."""
    W, H = round(300 * scale), round(170 * scale)
    cam = Camera(W, H, scale, W / 2 / scale - 420.0, H / 2 / scale - 14)  # The presence sits far off the frame.
    st = fm.Stage(rx=420.0 / math.sin(0.9), ry=0.0, cy=0.0, size=fm.OVERLAY.size, name_scale=1.0,
                  grains=fm.OVERLAY.grains, grain_rad=fm.OVERLAY.grain_rad, stands=True)
    flock = fm.Familiars(st, loop_y=0.0, measure=cam.measure)
    flock.add("x", NAMES[fam], fam, -30.0, seat=0.9)
    for c in range(moons):
        flock.spawn("x", f"c{c}", -20.0 + c)
    if ask:
        flock.ask("x", -8.0)
    sc = new_scene(W / scale)
    sc.handle({"state": "hidden"}, 0.0)
    for f in range(-60, round(t * FPS)):
        flock.step(f / FPS)
    for b in flock.bodies.values():
        b.theta = b.seat = b.seat_from = 0.9
    flock.rows(t)
    sc.step(t)
    image = cam.frame(sc, flock, t)
    cam.close()
    return image, (W / 2, (H / 2 / scale - 14) * scale)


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


def sheet(out):
    """v3-sheet.png: each family working and asking at the main overlay's size, at 1:1 and as 4x nearest-neighbour
    crops; the asking row with one, two and three young (4x); then the main overlay's layouts at 1, 3, 6 and 10 threads
    and the always-on view, each in the real 740 x 370 window at 1:1."""
    fams = (("opus", "Claude: the Bell"), ("sol", "Codex and GPT: the Star"), ("herdr", "Herdr and Pi: the Pod"),
            ("neon", "Gemini and Antigravity: the Whorl"))
    cell, crop, tile = 465, (110, 92), (300, 170)
    tiles = [[family_still(fam, out, ask=ask) for ask in (False, True)] for fam, _ in fams]
    rows = [family_still("opus", out, ask=True, moons=m) for m in (1, 2, 3)]
    layouts = [layout_still(n, out) for n in (1, 3, 6, 10)] + [layout_still(10, out, fm.ALWAYS)]
    W = 4 * cell
    H = 40 + 2 * (24 + tile[1] + 4 * crop[1] + 16) + (24 + 3 * 76 + 16) + 3 * (24 + MAIN_H + 8)
    sheet_img = cairo.ImageSurface(cairo.FORMAT_RGB24, W, H)
    cr = cairo.Context(sheet_img)
    cr.set_source_rgb(0.02, 0.02, 0.025)
    cr.paint()

    def caption(text, x, y, size=13):
        cr.select_font_face("Noto Serif", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(size)
        cr.set_source_rgb(0.85, 0.78, 0.62)
        cr.move_to(x, y)
        cr.show_text(text)

    def zoom(img, cx, cy, size, x, y, k):
        cr.save()
        cr.rectangle(x, y, k * size[0], k * size[1])
        cr.clip()
        cr.translate(x, y)
        cr.scale(k, k)
        cr.set_source_surface(img, -(cx - size[0] / 2), -(cy - size[1] / 2))
        cr.get_source().set_filter(cairo.FILTER_NEAREST)
        cr.paint()
        cr.restore()

    caption("Familiars v3. Each family at the main overlay's size for one to three threads (33 px tall), working and "
            "asking: 1:1 above, 4x nearest-neighbour below.", 12, 26, 15)
    y = 40
    for state, k in (("working", 0), ("asking", 1)):
        for c, ((fam, label), row) in enumerate(zip(fams, tiles)):
            img, (bx, by) = row[k]
            x = c * cell
            caption(f"{label}, {state}", x + 12, y + 18)
            cr.set_source_surface(img, x + (cell - img.get_width()) / 2, y + 24)
            cr.paint()
            zoom(img, bx + (24 if k else 0), by - 4, crop, x + (cell - 4 * crop[0]) / 2, y + 24 + tile[1], 4)
        y += 24 + tile[1] + 4 * crop[1] + 16
    caption("Asking with one, two and three young: one still row on the side away from the loop, at mid-height, 3 px "
            "apart (the filament runs left to the loop). 3x.", 12, y + 18)
    for m, (img, (bx, by)) in enumerate(rows):
        zoom(img, bx + 40, by + 2, (150, 76), 12 + m * 3 * 155 + 30 * m, y + 24, 3)
    y += 24 + 3 * 76 + 16
    for k, (n, (img, flock)) in enumerate(zip((1, 3, 6, 10, 10), layouts)):
        x, yy = (k % 2) * (MAIN_W + 20) + 12, y + (k // 2) * (24 + MAIN_H + 8)
        view = "the always-on view" if flock.stage is fm.ALWAYS else "the main overlay"
        caption(f"{n} thread{'s' if n > 1 else ''} on {view}, its real {MAIN_W} x {MAIN_H} window at 1:1: "
                f"{flock.pool.total()} flights grains", x, yy + 18)
        cr.set_source_surface(img, x, yy + 24)
        cr.paint()
        cr.set_source_rgb(0.25, 0.25, 0.28)
        cr.rectangle(x - 0.5, yy + 23.5, MAIN_W + 1, MAIN_H + 1)
        cr.set_line_width(1)
        cr.stroke()
    sheet_img.write_to_png(os.path.join(out, "v3-sheet.png"))


PART, MAX_DB = 4.0, 0.2  # icons_read7._motion's limits: shape parting in px, and a lit grain's glow step per frame.


def _shapes(flock, now):
    """Slot ranges of every settled shape now: a body that has landed and is not budding, returning, crossfading or
    unwinding, and each young that has finished budding. Loose dust in flight (birth, buds, returns, the unwind, the
    hairs) is free dust, as icons_read7 leaves Gather's loose dust out."""
    out = {}
    for b in flock.bodies.values():
        busy = (b.origin is not None and now - b.born < 2.75) or b.finish_at is not None or b.old is not None or any(
            now - y.born < 1.5 or y.gone is not None for y in b.young)
        if busy:
            continue
        if b.slot is not None:
            out[b.tid] = (b.slot, len(b.grains))
        for y in b.young:
            if y.slot is not None:
                out[y.cid] = (y.slot, len(y.grains))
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
    Names are measured at 10 px a letter, a little wider than the Filament caps."""
    flock = layout_flock(n)
    for tid in ("t3", "t6"):  # More asking rows, on both sides.
        if tid in flock.bodies:
            flock.ask(tid, 1.0)
    gaps = {"loop": 1e9, "hint": 1e9, "above": 1e9, "names": 1e9, "edge": 1e9, "tether": 1e9}
    foot = flock.needed_height() - MAIN_LOOP  # The window's bottom below the loop, grown for rows under it.
    hx, hy0, hy1 = fm.HINT_BOX
    hint = (-hx, hy0, hx, hy1)
    for f in range(-120, round(seconds * FPS)):
        now = f / FPS
        flock.step(now)
        rows = flock.rows(now)
        if f < 0:
            continue
        slots = []
        for b in flock.bodies.values():
            slots += [i for s_, n_ in ((b.slot, len(b.grains)),) + tuple((y.slot, len(y.grains)) for y in b.young
                                                                       if y.slot is not None) for i in
                      fm.slot_range(s_, n_)]
        for b in flock.bodies.values():
            if b.fil is not None:
                for i in fm.slot_range(*b.fil):
                    if rows[i * 11 + 2] > 0.02:
                        gaps["tether"] = min(gaps["tether"], fm._gap((rows[i * 11], rows[i * 11 + 1]) * 2, hint))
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


def birth_flock(at=0.0):
    """A body already seated on the main overlay's right, and a new one born at `at` from a strand that landed on
    the right, whose seat is on the left: it has to go round the loop."""
    flock = fm.Familiars(fm.OVERLAY)
    flock.add("t0", "Tech", "opus", at - 30.0)
    flock.spawn("t0", "t0c0", at - 25.0)
    b = flock.add("t1", "Neon Review", "neon", at)
    b.origin, b.back = (168.0, -4.0), (-1.0, 0.0)
    return flock


def birth_room(seconds=4.0):
    """The least gap from the new body's grains to the loop's box over its birth (once it has gathered off the
    strand), and the most its name shows while the name or the body meets the loop or the hint."""
    flock = birth_flock()
    lx, ly = fm.LOOP_BOX
    hx, hy0, hy1 = fm.HINT_BOX
    keep = ((-lx, -ly, lx, ly), (-hx, hy0, hx, hy1))
    gap, leak = 1e9, 0.0
    for f in range(-60, round(seconds * FPS)):
        now = f / FPS
        flock.step(now)
        rows = flock.rows(now)
        b = flock.bodies["t1"]
        if now >= 1.0 and b.slot is not None:
            for i in fm.slot_range(b.slot, len(b.grains)):
                if rows[i * 11 + 2] > 0.02:
                    gap = min(gap, fm._gap((rows[i * 11], rows[i * 11 + 1]) * 2, keep[0]))
        x, y, _, size, _ = b.last
        top = y + b.low + fm.NAME_GAP
        r = fm.reach(b.plan) * size
        x0, x1 = b.name_span(x)
        if any(fm._gap(box, k) < 0.0 for box in ((x0, top, x1, top + 14.0),
                                                 (x - r, y - r, x + r, y + r)) for k in keep):
            leak = max([leak] + [a for name, _, _, a, _, _ in flock.names(now) if name == "Neon Review"])
    return gap, leak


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


def long_room(stage, n, seconds=8.0):
    """Over a run of n threads with long names: how many settled bodies ever lack a shown name, the most a shown name
    passes its room by, the least gap from a shown name or a body's grain to the loop or the hint, the least gap
    between shown names, and the most a body is pulled in from its seat beyond what short names give."""
    st = stage
    lx, ly = fm.LOOP_BOX
    keep = [(-lx, -ly, lx, ly)] + ([(-st.hint[0], st.hint[1], st.hint[0], st.hint[2])] if st.hint else [])
    worst = {"unnamed": 0, "over": -1e9, "loop": 1e9, "names": 1e9, "row": 1e9, "pull": 0.0}
    pulls = []
    for short in (False, True):
        flock = long_flock(stage, n, short=short)
        pull = 0.0
        for f in range(-120, round(seconds * FPS)):
            now = f / FPS
            flock.step(now)
            rows = flock.rows(now)
            if f < 60:  # A second for the count's sizes and the names' fade to settle.
                continue
            for b in flock.bodies.values():
                pull = max(pull, abs(b.way(now)[0]) - abs(b.last[0]))
            if short:
                continue
            shown = shown_names(flock, now)
            worst["unnamed"] = max(worst["unnamed"], n - sum(1 for *_, a in shown if a > 0.2))
            boxes = []
            for name, x0, top, x1, a in shown:
                worst["over"] = max(worst["over"], x1 - x0 - st.name_room)
                box = (x0, top, x1, top + 14.0 * st.name_scale)
                worst["loop"] = min([worst["loop"]] + [fm._gap(box, k) for k in keep])
                worst["names"] = min([worst["names"]] + [fm._gap(box, o) for o in boxes])
                worst["row"] = min([worst["row"]] + [max(o[0] - box[2], box[0] - o[2]) for o in boxes
                                                      if o[1] < box[3] and box[1] < o[3]])  # Names on one row.
                boxes.append(box)
            for b in flock.bodies.values():  # Bodies and young: not the orbit's trace or an asking tether.
                for slot, count in [(b.slot, len(b.grains))] + [(y.slot, len(y.grains)) for y in b.young if y.slot]:
                    for i in fm.slot_range(slot, count):
                        if rows[i * 11 + 2] > 0.02:
                            worst["loop"] = min([worst["loop"]] + [fm._gap((rows[i * 11], rows[i * 11 + 1]) * 2, k)
                                                                   for k in keep])
        pulls.append(pull)
    worst["pull"] = pulls[0] - pulls[1]
    return worst


def detail_room(stage, n):
    """Hover each body of n long-named threads in turn: the least gap from any detail line's box to another body's or
    any young's grains and hair, another name, the loop, the hint and the landed columns; and how many showed none."""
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
            slots = [(y.slot, len(y.grains)) for y in o.young if y.slot is not None] + [
                (y.hair, y.nh) for y in o.young if y.hair is not None]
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


def newborn(stage, n, way, measure=None):
    """n - 1 threads of LAYOUT seated on stage, and a new one born at 0 from the loop (way "loop") or from a send
    strand's far end right of the loop ("strand")."""
    flock = layout_flock(n - 1, stage, measure=measure)
    for f in range(-120, 0):
        flock.step(f / FPS)
        flock.rows(f / FPS)
    b = flock.add("nb", "Newborn", "neon", 0.0)
    if measure:
        b.name_half = measure(b.name) / 2.0
    if way == "loop":
        lx, ly = fm.loop_point(flock, *b.home(0.0)[:2])
        d = math.hypot(lx, ly) or 1.0
        b.origin, b.back = (lx, ly), (-lx / d, -ly / d)
    else:
        b.origin, b.back = ((168.0, -4.0) if stage.rings else (230.0, 30.0)), (-1.0, 0.0)
    return flock, b


def newborn_room(stage, n, way, seconds=3.5):
    """Over a birth, every frame: the least gap from the newborn's unfurled body (its lit grains' box) to any other
    body or young (theirs), and from its shown name to any other name; and whether it went gathered."""
    flock, b = newborn(stage, n, way)
    body, names, leak = 1e9, 1e9, 0.0
    for f in range(round(seconds * FPS)):
        now = f / FPS
        flock.step(now)
        rows = flock.rows(now)

        def box(slot, count):
            pts = [(rows[i * 11], rows[i * 11 + 1]) for i in fm.slot_range(slot, count) if rows[i * 11 + 2] > 0.02]
            return (min(x for x, _ in pts), min(y for _, y in pts), max(x for x, _ in pts),
                    max(y for _, y in pts)) if pts else None

        if b.slot is not None and b.gathered < 0.01 and (mine := box(b.slot, len(b.grains))):
            for o in flock.bodies.values():
                if o is not b and o.slot is not None:
                    for slot, count in [(o.slot, len(o.grains))] + [(y.slot, len(y.grains)) for y in o.young
                                                                     if y.slot is not None]:
                        if (other := box(slot, count)):
                            body = min(body, fm._gap(mine, other))
        ns = flock.stage.name_scale
        boxes = {name: (x0, top, x1, top + 14.0 * ns) for name, x0, top, x1, a in shown_names(flock, now) if a > 0.01}
        if "Newborn" in boxes:
            names = min([names] + [fm._gap(boxes["Newborn"], v) for k, v in boxes.items() if k != "Newborn"])
        # Below its settled light or size (not drawn, still gathering off its strand or the loop, travelling
        # gathered, or not yet unfurled), its name shows not at all.
        if b.slot is None or now < b.born + 2.0 or b.gathered > 0.01 or b.last[3] < b.size(b.last[2]) - 1e-6:
            leak = max([leak] + [a for name, *_, a in shown_names(flock, now) if name == "Newborn"])
    return body, names, b.route is None, leak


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
    """20 landed lines beside six live bodies over a whole lap, each body hovered in turn: the least gap from any shown
    landed line to any lit grain, body name or detail line, and between lines, every other frame; and how many lines
    show at the end. One line leaves half way."""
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
        lines = flock.landed_lines(now)
        if f < 0 or f % 2:
            continue
        boxes = []
        for text, x, y, a, _, anchor in lines:
            w = fm.LANDED_SCALE * flock.measure_label(text)
            x0 = x if anchor == "l" else x - w
            boxes.append((x0, y - 5.0, x0 + w, y + 5.0))
        if not boxes:
            continue
        for i, a in enumerate(boxes):
            worst = min([worst] + [fm._gap(a, b) for b in boxes[i + 1:]])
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
    shown = sum(1 for line in lines if line[3] > 0.5)
    return worst, shown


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
                       f"the orbit's halves give way ({flock.sides[0]:.2f} left, {flock.sides[1]:.2f} right)", img))
    _page(panels, os.path.join(out, "v4-landed.png"), W)


def young_still(out):
    """v4-young.png: each family working and asking with three young, at the main overlay's size: 1:1, then 4x
    nearest-neighbour crops. The loop is far to the left, so the young trail right."""
    fams = (("opus", "Bell"), ("sol", "Star"), ("herdr", "Pod"), ("neon", "Whorl"))
    crop, k = (132, 70), 4
    panels = []
    for fam, label in fams:
        shots = [family_still(fam, out, moons=3, ask=ask) for ask in (False, True)]
        row = cairo.ImageSurface(cairo.FORMAT_RGB24, 2 * 300 + 2 * k * crop[0] + 3 * 12, k * crop[1])
        cr = cairo.Context(row)
        x = 0
        for img, _ in shots:
            cr.set_source_surface(img, x, (row.get_height() - img.get_height()) / 2)
            cr.paint()
            x += 300 + 12
        for img, (bx, by) in shots:
            cr.save()
            cr.rectangle(x, 0, k * crop[0], k * crop[1])
            cr.clip()
            cr.translate(x, 0)
            cr.scale(k, k)
            cr.set_source_surface(img, -(bx + 44 - crop[0] / 2), -(by + 2 - crop[1] / 2))
            cr.get_source().set_filter(cairo.FILTER_NEAREST)
            cr.paint()
            cr.restore()
            x += k * crop[0] + 12
        panels.append((f"The {label} with three young: working, then asking, at 1:1; the same at 4x", row))
    _page(panels, os.path.join(out, "v4-young.png"), panels[0][1].get_width() + 24)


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


def v4(out):
    """The v4 stills: the stage's detail line, the main overlay's detail line and tether by LAST ANSWER, the birth
    path, the young, the landed lines, and 15 and 20 threads."""
    W, H = ov.COMPANION_STAGE
    cam = Camera(W, H, ov.COMPANION_SCALE, W / 2 / ov.COMPANION_SCALE, 344 / ov.COMPANION_SCALE)
    cam.name_grow = fm.COMPANION.name_scale
    flock = orrery_flock(fm.COMPANION, ORRERY, {"t0": 3, "t2": 2, "t3": 1}, asking=("t1",), measure=cam.measure,
                         measure_label=cam.measure_label)
    for b in flock.bodies.values():  # Turned back, so Tech sits in front, left of the loop.
        b.theta, b.seat, b.seat_from = b.theta - 1.65, b.seat - 1.65, b.seat_from - 1.65
    flock.detail("t0", model="claude-opus-5-5", doing="Writing the landing copy",
                 since=-260.0)
    flock.land("d0", "Docs Pass", -250.0)
    flock.land("d1", "Voice Takes", -70.0)
    sc = new_scene(W / ov.COMPANION_SCALE)
    sc.handle({"state": "ready"}, -8.0)
    img = _settle(cam, flock, sc, 4.0, hover="t0", hover_at=2.0)
    cam.close()
    _page([("Tech hovered left of the loop on the companion stage: its detail line ends under its name's right end and "
            "grows away from the loop, clear of the landed lines", img)], os.path.join(out, "v4-stage-detail.png"), W)

    cam = Camera(MAIN_W, MAIN_H, 1.0, MAIN_W / 2, MAIN_LOOP)
    flock = layout_flock(6, measure=cam.measure)
    flock.measure_label = cam.measure_label
    flock.detail("t0", model="claude-opus-5-5", doing="Writing the landing copy",
                 since=-260.0)
    img = _settle(cam, flock, new_scene(MAIN_W), 4.0, hover="t0", hover_at=2.0)
    cam.close()
    _page([("Six threads, Tech hovered beside LAST ANSWER; Neon Review asks, its tether clear of the hint", img)],
          os.path.join(out, "v4-hover-detail.png"), MAIN_W + 24)

    frames = []
    for t in (0.2, 1.0, 1.5, 2.0, 2.5, 3.4):
        cam = Camera(MAIN_W, MAIN_H, 1.0, MAIN_W / 2, MAIN_LOOP)
        flock = birth_flock()
        flock.measure = cam.measure
        for b in flock.bodies.values():
            b.name_half = cam.measure(b.name) / 2.0
        frames.append(_settle(cam, flock, new_scene(MAIN_W), t, pre=1.0))
        cam.close()
    _page([("Neon Review born where its strand landed, right of the loop, glides round under the loop to its seat on "
            "the left; its name holds hidden until it is clear (0.2, 1.0, 1.5, 2.0, 2.5, 3.4 s)", _tiles(frames, 2))],
          os.path.join(out, "v4-birth.png"), 2 * MAIN_W + 36)

    young_still(out)
    landed_still(out)
    shots = []
    for n in (15, 20):
        img, flock = layout_still(n, out)
        shots.append((f"{n} threads, the window grown to {img.get_height()} px; rows offset by half a column", img))
    _page(shots, os.path.join(out, "v4-15.png"), MAIN_W + 24)


def v5(out):
    """The v5 birth strips: a birth from the loop among five seated threads on the main overlay, and from a strand
    beside five on the stage, six frames each."""
    W, H = ov.COMPANION_STAGE
    for name, stage, way, size in (("main", fm.OVERLAY, "loop", (MAIN_W, MAIN_H)), ("stage", fm.COMPANION, "strand", (W, H))):
        frames = []
        for t in (0.3, 1.2, 1.6, 2.0, 2.4, 3.2):
            if stage is fm.OVERLAY:
                cam = Camera(MAIN_W, MAIN_H, 1.0, MAIN_W / 2, MAIN_LOOP)
            else:
                cam = Camera(W, H, ov.COMPANION_SCALE, W / 2 / ov.COMPANION_SCALE, 344 / ov.COMPANION_SCALE)
                cam.name_grow = fm.COMPANION.name_scale
            flock, b = newborn(stage, 6, way, measure=cam.measure)
            flock.measure_label = cam.measure_label
            sc = new_scene(size[0] / (1.0 if stage is fm.OVERLAY else ov.COMPANION_SCALE))
            for f in range(-120, round(t * FPS) + 1):
                now = f / FPS
                if now >= 0.0:
                    flock.step(now)
                    flock.rows(now)
                    flock.landed_lines(now)
                sc.step(now)
            frames.append(cam.frame(sc, flock, t, extra_names=[HINT] if flock.stage.hint else ()))
            cam.close()
        how = "gathered, small and dim, as no clear way" if b.route is None else "on a way clear of the seated bodies, as one"
        _page([(f"Newborn born from the {way} beside five seated threads on the {'main overlay' if name == 'main' else 'stage'}"
                f": it travels {how} exists; its name holds until clear (0.3, 1.2, 1.6, 2.0, 2.4, 3.2 s)",
                _tiles(frames, 2))], os.path.join(out, f"v5-birth-{name}.png"), 2 * frames[0].get_width() + 36)


NAMED = ("Audit the seat solver against real thread titles, then the name rooms, the detail line and the landed "
         "columns, at six, ten and twenty threads, on the main overlay and the stage, and report each finding")[:200], \
    "Live hover, companion mode, landing page", "Voice takes for the install", "Installer suites from a tagless clone", \
    "Seat solver at twenty seats", "Night volume and the restart report"


def v5_names(out):
    """The v5 name stills: six threads with names of 27 to 40 characters and one of 200, that one hovered, on the main
    overlay and the stage."""
    W, H = ov.COMPANION_STAGE
    for name, stage, size in (("main", fm.OVERLAY, MAIN_W), ("stage", fm.COMPANION, W)):
        if stage is fm.OVERLAY:
            cam = Camera(MAIN_W, MAIN_H, 1.0, MAIN_W / 2, MAIN_LOOP)
        else:
            cam = Camera(W, H, ov.COMPANION_SCALE, W / 2 / ov.COMPANION_SCALE, 344 / ov.COMPANION_SCALE)
            cam.name_grow = fm.COMPANION.name_scale
        flock = layout_flock(6, stage, measure=cam.measure)
        flock.measure_label = cam.measure_label
        for b, text in zip(flock.bodies.values(), NAMED):
            b.name, b.name_half = text, cam.measure(text) / 2.0
        flock.detail("t0", model="claude-opus-5-5", doing="Reading the seat solver", since=-260.0)
        img = _settle(cam, flock, new_scene(size / (1.0 if stage is fm.OVERLAY else ov.COMPANION_SCALE)), 4.0,
                      hover="t0", hover_at=2.0)
        cam.close()
        lengths = ", ".join(str(len(t)) for t in NAMED)
        _page([(f"Names of {lengths} characters, cut at their rooms; the longest hovered", img)],
              os.path.join(out, f"v5-names-{name}.png"),
              img.get_width() + 24)


def v6(out):
    """The v6 stills: six threads named with the invented real-length titles on the main overlay and the stage, as
    they rest and with a cut name hovered."""
    from flights_capture import NAMES as TITLES
    W, H = ov.COMPANION_STAGE
    for where, stage in (("main", fm.OVERLAY), ("stage", fm.COMPANION)):
        for hover in (None, "t1"):
            if stage is fm.OVERLAY:
                cam = Camera(MAIN_W, MAIN_H, 1.0, MAIN_W / 2, MAIN_LOOP)
            else:
                cam = Camera(W, H, ov.COMPANION_SCALE, W / 2 / ov.COMPANION_SCALE, 344 / ov.COMPANION_SCALE)
                cam.name_grow = fm.COMPANION.name_scale
            flock = layout_flock(6, stage, measure=cam.measure)
            flock.measure_label = cam.measure_label
            for b, text in zip(flock.bodies.values(), TITLES):
                b.name = text
            flock.detail("t1", model="claude-opus-5-5", doing="Reading the landing pass", since=-260.0)
            img = _settle(cam, flock, new_scene(MAIN_W if stage is fm.OVERLAY else W / ov.COMPANION_SCALE), 4.0,
                          hover=hover, hover_at=2.0)
            cam.close()
            name = f"v6-hover-{where}.png" if hover else f"v6-names-{where}-6.png"
            what = "one cut name hovered" if hover else "at rest"
            _page([(f"Six real-length titles, {what}", img)], os.path.join(out, name), img.get_width() + 24)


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


def lone_flock(ids, tall, xs, y=0.0):
    """A flock of planets for ids, each placed by hand at (x, y) about the presence, tall px across, no names."""
    st = fm.Stage(rx=290.0, ry=70.0, cy=0.0, size=11.0, name_scale=1.0, grain_rad=fm.OVERLAY.grain_rad,
                  grains=fm.OVERLAY.grains, stands=True, rings=fm.RINGS, names=False)
    flock = fm.Familiars(st)
    for tid, x in zip(ids, xs):
        b = flock.add(tid, tid, "opus", -30.0, later=True)
        b.xy = b.xy_from = (x, y)
        b.seat_at = -100.0
        b.phase = 0.0
    flock._rebudget(-30.0)
    for b in flock.bodies.values():
        b.grains, b.rails = fm.build_planet(b.tid, len(b.grains), tall), fm.rails(b.spec, tall)
        b.shrink = tall / fm.stands_px(1)  # Every planet tall px across, then its seed's 8% either way.
    return flock


def _crop(img, cx, cy, size, k):
    """A size x size crop of img about (cx, cy), at k times nearest-neighbour."""
    out = cairo.ImageSurface(cairo.FORMAT_RGB24, size * k, size * k)
    cr = cairo.Context(out)
    cr.scale(k, k)
    cr.set_source_surface(img, -(cx - size / 2), -(cy - size / 2))
    cr.get_source().set_filter(cairo.FILTER_NEAREST)
    cr.paint()
    return out


def _planets_row(ids, tall, pitch, t=4.0):
    """ids side by side at tall px, settled: (1:1 image, [centre x in px])."""
    W, H = pitch * len(ids), 110
    cam = Camera(W, H, 1.0, -600.0, H / 2)  # The presence sits far off the frame.
    xs = [600.0 + pitch / 2 + pitch * i for i in range(len(ids))]
    flock = lone_flock(ids, tall, xs)
    sc = new_scene(W)
    sc.handle({"state": "hidden"}, 0.0)
    for b in flock.bodies.values():  # Each on its own clock t s in; nothing else steps, so each keeps its size.
        b.phase = t
    sc.step(t)
    img = cam.frame(sc, flock, t)
    cam.close()
    img.set_device_scale(1.0, 1.0)
    return img, [x - 600.0 for x in xs], flock


def p1_sheet(out):
    """p1-sheet.png: twelve planets from twelve ids at 1:1 (33 px), then each at 4x nearest-neighbour at 33 px and at
    24 px, the main overlay's largest and smallest."""
    panels = []
    big, xs33, flock = _planets_row(SHEET_IDS, 33.0, 92)
    panels.append(("Twelve ids at 1:1, 33 px across: " + ", ".join(SHEET_IDS), big))
    small, xs24, _ = _planets_row(SHEET_IDS, 24.0, 92)
    for label, img, xs in (("33 px", big, xs33), ("24 px", small, xs24)):
        crops = [_crop(img, x, 55, 92, 4) for x in xs]
        panels.append((f"The same twelve at {label}, 4x nearest-neighbour (each crop 92 px square)",
                       _tiles(crops[:6], 6, 8)))
        panels.append(("", _tiles(crops[6:], 6, 8)))
    _page(panels, os.path.join(out, "p1-sheet.png"), max(img.get_width() for _, img in panels) + 24)
    return flock


P1_MOONS = {"oak/t0": 2, "oak/t3": 4}


def p1_six(out):
    """p1-main-6.png and p1-stage-6.png: six threads with real-length titles, two with moonlets (2 and 4), one
    asking."""
    from flights_capture import NAMES as TITLES
    W, H = ov.COMPANION_STAGE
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
        _page([(f"Six threads with real-length titles; {SHEET_IDS[0]} has 2 moonlets, {SHEET_IDS[3]} has 4, "
                f"{SHEET_IDS[1]} asks (still, breathing)", img)], os.path.join(out, f"p1-{where}-6.png"),
              img.get_width() + 24)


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
    gap, shown = landed_room()
    print(f"landed lines on the stage: {shown} of 19 show beside six bodies; least gap from a line to a grain, name, "
          f"detail line or another line {gap:.1f} px")
    ok &= shown == 19 and gap > 0.0
    worst = [1e9, 1e9, 0.0]
    for stage in (fm.OVERLAY, fm.COMPANION):
        for n in (3, 6, 10):
            for way in ("loop", "strand"):
                body, names, held, leak = newborn_room(stage, n, way)
                worst = [min(worst[0], body), min(worst[1], names), max(worst[2], leak)]
                print(f"  birth from the {way} on the {'stage' if stage is fm.COMPANION else 'main overlay'} at {n} "
                      f"threads: body {body:.0f} px, name {names:.0f} px from the others" +
                      (" (it went gathered)" if held else ""))
    print(f"births: least gap from a newborn's unfurled body to another body or young {worst[0]:.1f} px, from its "
          f"shown name to another name {worst[1]:.1f} px; its name's most alpha before its body settles "
          f"{worst[2]:.3f} (0)")
    ok &= worst[0] > 0.0 and worst[1] > 0.0 and worst[2] == 0.0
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
            where = "stage" if stage is fm.COMPANION else "main overlay"
            if short:
                print(f"hover on the {where}, whole name: name alpha {mine[0] if mine else 0.0:.2f}, detail "
                      f"{first - top if first is not None else float('nan'):.1f} px under the name's top (16 x scale)")
                ok &= bool(mine) and mine[0] > 0.2 and first is not None and abs(first - top - 16.0 * ns) <= 1.0
            else:
                print(f"hover on the {where}, cut name: name alpha {mine[0] if mine else 0.0:.2f} (0), detail's first "
                      f"line {first - top if first is not None else float('nan'):.1f} px from the name's top (0)")
                ok &= not mine and first is not None and abs(first - top) <= 1.0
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
        edge = stage.box[0] - 24.0
        for n in (6, 10, 20):
            flock = long_flock(stage, n) if n <= 10 else layout_flock(n, stage)
            changes, seen, bad = 0, None, 0
            for f in range(-60, round(2.0 * fm.TAU / fm.ORBIT * 30.0)):
                flock.step(f / 30.0)
                flock.rows(f / 30.0)
                now_shown = tuple(b.shown for b in flock.bodies.values())
                if f >= 0 and seen is not None and now_shown != seen:
                    changes += 1
                seen = now_shown
                for b in flock.bodies.values():  # Every name's stretch: in order, inside the stage, its floor wide.
                    if b.last is not None:
                        x0, x1 = b.name_span(b.last[0])
                        bad += b.span[0] > b.span[1] or x0 < -edge - 0.01 or x1 > edge + 0.01 or (
                            b.room_w < fm.NAME_FLOOR)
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
    gap, leak = birth_room()
    print(f"birth round the loop: least gap from the new body to the loop's box {gap:.0f} px (20); its name shows "
          f"{leak:.2f} at most while it meets the loop or the hint (0)")
    ok &= gap >= 20.0 and leak <= 0.01
    for n in (1, 3, 6, 10, 15, 20):
        g = room(n)
        print(f"main overlay {n:2d} threads, window {layout_flock(n).needed_height():.0f} px tall: least gap to the loop {g['loop']:.0f} px (20), to the hint {g['hint']:.0f} px "
              f"(16), below the loop's top {g['above']:.0f} px (0), between names {f"{g['names']:.0f} px" if g['names'] < 1e8 else "(one name)"}, to the window's "
              f"edge {g['edge']:.0f} px, asking tether to the hint {g['tether']:.0f} px (16)")
        ok &= g["loop"] >= 20.0 and g["hint"] >= 16.0 and g["above"] >= 0.0 and g["names"] > 0.0 and g["edge"] > 0.0 and g["tether"] >= 16.0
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
        if any(b.asking_at is not None and b.answered_at is None and b.fil is None for b in flock.bodies.values()):
            print("  an asking body has no filament")
            ok = False
        if flock.pool.total() > fm.POOL:  # Young keep the size they budded at; the pool grows rather than hide one.
            print(f"  {flock.pool.total() - fm.POOL} grains past POOL")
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
        elif mode == "family":
            scale = float(os.environ.get("FAM_SCALE", "1"))
            for fam in ("opus", "neon", "sol", "herdr"):
                for ask in (False, True):
                    img, _ = family_still(fam, out, scale=scale, ask=ask, moons=int(os.environ.get("FAM_MOONS", "2")))
                    img.write_to_png(os.path.join(out, f"fam-{fam}{'-ask' if ask else ''}-{scale:g}x.png"))
        elif mode == "layout":
            for n in (1, 3, 6, 10):
                img, flock = layout_still(n, out)
                img.write_to_png(os.path.join(out, f"layout-{n}.png"))
                print(n, "threads:", flock.pool.total(), "grains in use")
        elif mode == "v4":
            v4(out)
        elif mode == "v5":
            v5(out)
        elif mode == "v5-names":
            v5_names(out)
        elif mode == "v6":
            v6(out)
        elif mode == "young":
            young_still(out)
        elif mode == "landed":
            landed_still(out)
        elif mode == "sheet":
            sheet(out)
        elif mode == "p1":
            probe(out)
            p1_sheet(out)
            p1_six(out)
            p1_life(out)
