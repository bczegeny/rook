"""Clips, stills, tick times and the named check of the live flights (FlightsState in overlay.py), offscreen as
docs/banner/capture.py does: the overlay's real Scene, CompanionStage and dust engine in a surfaceless EGL context, so
no window opens. A scripted list goes in as JSON lines through Scene.handle, the path the overlay's stdin takes, and the
pointer through FlightsState.pointer, the call the overlay's loop hover makes.

Run from the repo root, under scripts/capped with scratch XDG folders and no display (see AGENTS.md):
  /usr/bin/python desktop/flights_capture.py check                the named check: sampled cases, no GL, under a minute
  /usr/bin/python desktop/flights_capture.py sweep                by hand: every count, the big lists and the model's
                                                                  full self-check (several minutes)
  /usr/bin/python desktop/flights_capture.py hover OUT [T ...]    a full life on the main overlay, hover view
  /usr/bin/python desktop/flights_capture.py always OUT [T ...]   the always view, then a hover over it
  /usr/bin/python desktop/flights_capture.py stage OUT [T ...]    six threads on the companion stage
  /usr/bin/python desktop/flights_capture.py sheet OUT            stills at 3, 6, 10 and 15 threads, both surfaces
  /usr/bin/python desktop/flights_capture.py families OUT         sheet-4x.png: each family, working and asking, 4x
  /usr/bin/python desktop/flights_capture.py gsk OUT              the names through GSK, as live, against Cairo
  /usr/bin/python desktop/flights_capture.py planets OUT [T ...]  six threads on each surface: a report's pulse and shimmer
  /usr/bin/python desktop/flights_capture.py clip OUT [--2x]     a life on each surface, 30 fps frames for a clip
  /usr/bin/python desktop/flights_capture.py perf [N ...]         Python tick times at 0, 3, 6, 10 and 20 threads, or N
With T, only stills at those seconds; without, every frame at 60 fps as fNNNN.png. --light draws the light theme.
"""
import atexit
import ctypes
import inspect
import json
import math
import os
import signal
import subprocess
import sys
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
if __name__ == "__main__" and [a for a in sys.argv[1:] if a not in ("--light", "--2x")][:1] in ([], ["check"],
                                                                                          ["cases"]):
    import desk  # The check refuses before overlay's import writes caches; renders and perf go on.
    desk.refuse_real_state()
import cairo  # noqa: E402
import familiars as fm  # noqa: E402
import familiars_capture as fc  # noqa: E402  (the windowless GL context and the engine's set-up)
import overlay as ov  # noqa: E402

FPS = 60
REST_PAD, LIFT = 72, 172  # The resting loop and the working canvas on a 1440 px tall monitor, as _placement gives.
PAPER = (0.91, 0.895, 0.86)  # A light desktop behind the light theme's stills.
LIGHT = "--light" in sys.argv
SCALE = 2.0 if "--2x" in sys.argv else 1.0  # The camera's scale, for the clip mode's 2x frames.
SWEEP = False  # The sweep mode: every count, the big lists and the model's full self-check (see check).
FAMILIES = [("claudeAgent", "claude-opus-5-5"), ("antigravity", "gemini-3-pro"), ("codex", "gpt-6.2-sol"),
            ("herdr", None), ("claudeAgent", "claude-fable-5-2"), ("pi", None), ("codex", "gpt-6.1-terra"),
            ("antigravity", "claude-opus-5-5"), ("claudeAgent", "claude-haiku-5-5"), ("herdr", None)]
NAMES = [  # Invented thread titles at real length, 27 to 45 characters.
    "Installer suites from a tagless clone", "Neon review of the landing pass",
    "Feed reader keeps its place on reload", "Herdr pane titles follow the thread",
    "Landing page copy and the pricing table", "Pi agent answers through the relay",
    "Parity gate against the main branch", "Docs pass on the onboarding guide", "Voice takes for the restart report",
    "Night build of phone assets", "Dust shader keeps its grain count steady", "Settings sync between two desktops",
    "Update check reads the release tag", "Caption area wraps a long last answer",
    "Subagent counts in the detail under its name", "Memory notes pruned by the nightly job",
    "Talk key holds while the window moves", "Release checks from a fresh worktree",
    "Stage stills at four times their size", "Landed lines fade once they are read"]
T0 = round(time.time())


def flight(k, state="working", young=0):
    agent, model = FAMILIES[k % len(FAMILIES)]
    return {"id": f"oak/t{k}", "name": NAMES[k % len(NAMES)], "agent": agent, "model": model, "machine": "oak",
            "state": state, "since": T0 - 420 * (k + 1), "finished": T0 - 90 * max(0, k - 6) if state == "landed" else None,
            "doing": f"{NAMES[k % len(NAMES)]} pass", "children": [
                {"id": f"oak/t{k}c{c}", "name": f"Helper {c}", "model": model, "state": "working", "since": T0,
                 "doing": "A subagent"} for c in range(young)]}


def roster(ids, asking=(), young=None, landed=()):
    young = young or {}
    return [flight(k, "asking" if k in asking else "working", young.get(k, 0)) for k in ids] + [
        flight(k, "landed") for k in landed]


def setup():
    fc.setup_engine()
    if LIGHT:
        ov._use_theme("light")


class Camera:
    """One windowless frame: w x h logical px at scale; draw() puts the engine's dust and the labels in an image."""
    def __init__(self, w, h, scale):
        self.w, self.h, self.scale = w, h, scale
        self.ctx = fc.egl_context()
        self.ctx.make_current()
        self.gl = ov._DustGL(None, self.ctx)
        W, H = round(w * scale), round(h * scale)
        self.pixels = bytearray(W * H * 4)
        read, gl, pixels = ctypes.CDLL("libOpenGL.so.0").glReadPixels, self.gl, self.pixels

        def build(tex, sync, bw, bh):
            assert (bw, bh) == (W, H), (bw, bh)
            gl.gl.BindFramebuffer(0x8D40, gl.out_fbo)
            read(0, 0, bw, bh, 0x80E1, 0x1401, (ctypes.c_char * len(pixels)).from_buffer(pixels))
            gl.free.append((tex, sync, (bw, bh)))
        gl._build = build
        self.W, self.H = W, H
        self.probe = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1))
        self.sprites = {}

    def dust(self, sc, centre, k=1.0):
        cx, cy = centre
        self.gl.draw_main(sc, self.w / k, self.h / k, centre, self.scale * k, sc.main_scrim(self.scale * k, cx, cy))
        return cairo.ImageSurface.create_for_data(self.pixels, cairo.FORMAT_ARGB32, self.W, self.H, self.W * 4)

    def draw(self, sc, centre, k=1.0, names=True):
        """The frame as an RGB image. centre is the working centre in units of k logical px (the stage's zoom)."""
        cx, cy = centre
        dust = self.dust(sc, centre, k)
        image = cairo.ImageSurface(cairo.FORMAT_RGB24, self.W, self.H)
        cr = cairo.Context(image)
        cr.set_source_rgb(*(PAPER if LIGHT else (0, 0, 0)))
        cr.paint()
        cr.set_source_surface(dust, 0, 0)
        cr.paint()
        cr.scale(self.scale * k, self.scale * k)
        sc._label(cr, cx, cy)
        sc.draw_dispatch_overlay(cr, cx, cy, sc.last)
        if names:
            self.names(cr, sc, cx, cy + sc.rest_y_offset(), self.scale * k)
        return image

    def names(self, cr, sc, cx, cy, scale):
        """The flights' names as the overlay's _append_flight_names lays them, in Cairo."""
        fl = sc.flights
        for text, x, top, alpha, t_r, anchor, grow, kind, cut, tint in fl.spots if fl is not None else ():
            key = (text, scale, grow, kind, tint)
            if key not in self.sprites:
                self.sprites[key] = ov._flight_sprite(self.probe, text, scale, grow, kind, tint)
            sprite, geo = self.sprites[key], fl.geometry(text, grow, kind)
            sx, sy = fl.corner(geo, x, top, anchor)
            px, py = round((cx + sx) * scale) / scale, round((cy + sy) * scale) / scale
            cr.set_source_surface(sprite, px, py)  # The sprite carries its own device scale.
            tail, reveal = fl.tail(geo, sx, cut), 0.0 <= t_r < ov.REVEAL_SECONDS
            if tail is not None and reveal:  # A cut name revealing: the reveal first, then its fade.
                cr.push_group()
                cr.mask(ov._reveal_mask(geo[0], t_r, ov.FLIGHT_NAME_ORIGIN[anchor], px, py, alpha))
                cr.pop_group_to_source()
            if tail is not None:  # A cut name, or a line too wide for the stage, fades out.
                fade = cairo.LinearGradient(cx + tail[0], 0, cx + tail[1], 0)
                fade.add_color_stop_rgba(0, 0, 0, 0, 1.0 if reveal else alpha)
                fade.add_color_stop_rgba(1, 0, 0, 0, 0)
                cr.mask(fade)
            elif reveal:
                cr.mask(ov._reveal_mask(geo[0], t_r, ov.FLIGHT_NAME_ORIGIN[anchor], px, py, alpha))
            else:
                cr.paint_with_alpha(alpha)

    def close(self):
        self.ctx.clear_current()


def feed(sc, msg, now):
    """One stdin line, through the overlay's own parsing: JSON text in, Scene.handle out."""
    sc.handle(json.loads(json.dumps(msg) + "\n"), now)


def main_scene():
    sc = ov.Scene(0.0)
    sc.lift, sc.rest_pad, sc.monitor_width = LIFT, REST_PAD, 2560
    return None, sc


def stage_scene():
    st = ov.CompanionStage()
    sc = ov.Scene(0.0)
    sc.lift, sc.rest_pad, sc.monitor_width = round(st.horizon()) - ov.ORB // 2, round(st.horizon()), st.w
    sc.flights_staged = True
    return st, sc


def point(sc, now, on_loop=False, tid=None):
    """The pointer: on the loop, on a body (by id), or gone (neither). As _loop_pointer calls it."""
    fl = sc.flights
    if fl is None:
        return
    at = None
    if tid is not None and (b := fl.flock.bodies.get(tid)) is not None and b.last is not None:
        at = b.last[:2]
    elif on_loop:
        at = (0.0, 0.0)
    sc.rest_hint = on_loop  # As _loop_pointer sets it when there is a last answer.
    fl.pointer(on_loop, now, at)


def tick(cam, st, sc, now):
    """One frame's Python side, as Overlay._tick and the draw run it. Returns the presence's centre and zoom."""
    if st is not None:
        st.step(sc, now)
    sc.spring_gl = True
    if sc.springs_on_gpu:
        cam.gl.follow(sc)
    sc.step(now)
    if st is None:
        return (cam.w / 2, sc.lift + ov.ORB / 2), 1.0
    return st.box(now, cam.scale, wide=True)[1], st.zoom


def run(cam, st, sc, script, length, out, at, tag):
    """Step at 60 fps from 0 to length; play each (t, message or pointer call) as it comes; write wanted frames."""
    script = sorted(script, key=lambda s: s[0])
    frames = round(length * FPS)
    wanted = {round(a * FPS) for a in at} if at else set(range(frames))
    sc.spring_back = lambda: cam.gl.read_springs(sc)
    began = time.perf_counter()
    for step in range(frames):
        now = step / FPS
        while script and script[0][0] <= now:
            what = script.pop(0)[1]
            what(sc, now) if callable(what) else feed(sc, what, now)
        centre, k = tick(cam, st, sc, now)
        if step not in wanted:
            sc.dispatch_gl_rows(now)  # The draw's Python side, so the model's state stays as a real frame leaves it.
            continue
        cam.draw(sc, centre, k).write_to_png(os.path.join(out, f"{tag}{now:05.2f}.png" if at else f"f{step:04d}.png"))
    print(f"{tag}: {frames} frames in {time.perf_counter() - began:.1f} s")


def at_loop(on):
    return lambda sc, now: point(sc, now, on_loop=on)


def at_body(tid):
    return lambda sc, now: point(sc, now, tid=tid)


def pulse(fid, way):
    return {"flight_pulse": {"id": f"oak/t{fid}", "way": way}}


def hover(out, at):
    """A full life on the main overlay: the view opens; the owner's send to a new thread plays (flights give way to
    the turn); back home its planet condenses, works, gains three moons, is spoken to, asks, lands and thins away."""
    setup()
    cam = Camera(ov.WIDTH, LIFT + ov.ORB_H, 1.0)
    st, sc = main_scene()
    base = [1, 3]
    script = [
        (0.0, {"state": "ready"}), (0.0, {"flights_view": "hover"}), (0.0, {"flights": roster(base)}),
        (0.6, at_loop(True)),
        (1.6, {"state": "thinking"}), (1.7, {"activity": "t3_thread_send"}),
        (1.75, {"send": [{"id": "k0", "name": NAMES[0], "flight": "oak/t0", "outcome": "pending"}]}),
        (4.6, {"send": [{"id": "k0", "outcome": "landed"}]}), (5.4, {"state": "ready"}), (8.0, at_loop(True)),
        (8.4, {"flights": roster([0] + base)}),
        (10.4, {"flights": roster([0] + base, young={0: 1})}), (10.7, {"flights": roster([0] + base, young={0: 2})}),
        (11.0, {"flights": roster([0] + base, young={0: 3})}),
        (12.0, pulse(0, "out")),
        (12.8, {"flights": roster([0] + base, asking=(0,), young={0: 3})}),
        (13.4, at_body("oak/t1")),
        (15.8, {"flights": roster([0] + base, young={0: 2})}), (15.8, at_loop(True)),
        (16.4, pulse(0, "in")),
        (17.4, {"flights": roster(base, landed=(0,))}),
        (21.0, at_loop(False)),
    ]
    run(cam, st, sc, script, 23.5, out, at, "hover")
    cam.close()


def always(out, at):
    """The always view: six threads, relaxed and dimmed with no names; a report comes in; then a hover opens it."""
    setup()
    cam = Camera(ov.WIDTH, LIFT + ov.ORB_H, 1.0)
    st, sc = main_scene()
    six = range(6)
    script = [(0.0, {"state": "ready"}), (0.0, {"flights_view": "always"}),
              (0.0, {"flights": roster(six, asking=(1,), young={0: 2, 2: 1})}),
              (3.0, pulse(2, "in")), (5.5, at_loop(True)), (9.0, at_loop(False)),
              (10.5, {"flights": roster(range(5), asking=(1,), young={0: 2, 2: 1}, landed=(5,))})]
    run(cam, st, sc, script, 14.0, out, at, "always")
    cam.close()


def stage(out, at):
    """The companion stage: five threads, one asking, then the owner's send to a sixth, born from its strand; a young
    buds, a report comes in, one finishes and its landed line condenses; the pointer rests on a body."""
    setup()
    st, sc = stage_scene()
    cam = Camera(st.w, st.h, 1.0)
    five, landed = [0, 1, 2, 3, 4], (7, 8)
    script = [
        (0.0, {"state": "ready"}), (0.0, {"flights": roster(five, asking=(1,), young={0: 3, 3: 1}, landed=landed)}),
        (1.4, {"state": "thinking"}), (1.5, {"activity": "t3_thread_send"}),
        (1.55, {"send": [{"id": "k5", "name": NAMES[5], "flight": "oak/t5", "outcome": "pending"}]}),
        (4.3, {"flights": roster(five + [5], asking=(1,), young={0: 3, 3: 1}, landed=landed)}),
        (4.6, {"send": [{"id": "k5", "outcome": "landed"}]}), (6.8, {"state": "ready"}),
        (8.0, {"flights": roster(five + [5], asking=(1,), young={0: 3, 2: 1, 3: 1}, landed=landed)}),
        (9.0, pulse(3, "in")),
        (10.5, {"flights": roster([0, 1, 3, 4, 5], asking=(1,), young={0: 3, 3: 1}, landed=(2,) + landed)}),
        (13.5, at_body("oak/t0")), (16.5, lambda sc, now: point(sc, now)),
    ]
    run(cam, st, sc, script, 18.0, out, at, "stage")
    cam.close()


def planets(out, at):
    """Six real-length threads on each surface, two with two moons and one asking, the view open on the main overlay:
    one reports at 3.0 s (its pulse flies to the loop, and the loop shimmers both ways from where it lands), one lands
    at 5.5 s. Tags main and stage."""
    setup()
    six = range(6)
    for staged in (False, True):
        st, sc = stage_scene() if staged else main_scene()
        cam = Camera(st.w, st.h, 1.0) if staged else Camera(ov.WIDTH, LIFT + ov.ORB_H + grown(6), 1.0)
        script = [(0.0, {"state": "ready"}), (0.0, {"flights": roster(six, asking=(4,), young={0: 2, 3: 2})}),
                  (1.0, at_loop(not staged)), (3.0, pulse(2, "in")),
                  (5.5, {"flights": roster(range(5), asking=(4,), young={0: 2, 3: 2}, landed=(5,))})]
        tag = "stage" if staged else "main"
        frames = out if at else os.path.join(out, tag)  # Every frame: one folder per surface.
        os.makedirs(frames, exist_ok=True)
        run(cam, st, sc, script, 8.0, frames, at, tag)
        cam.close()


def clip(out):
    """A life on each surface, frames at 30 fps into out/main and out/stage: five threads, two with moons; the owner's
    send to a sixth, born from its strand on the stage (on the main overlay at its own seat, as the turn ends); a
    report and the loop's shimmer; a report while Rook speaks, which shimmers the speaking form; an ask; a landing.
    With --2x, at twice the size."""
    setup()
    five = [0, 1, 2, 3, 4]
    for staged in (False, True):
        st, sc = stage_scene() if staged else main_scene()
        cam = (Camera(st.w, st.h, SCALE) if staged else
               Camera(ov.WIDTH, LIFT + ov.ORB_H + grown(6), SCALE))
        moons = {0: 2, 3: 2}
        script = [
            (0.0, {"state": "ready"}), (0.0, {"flights": roster(five, young=moons)}),
            (1.5, {"state": "thinking"}), (1.6, {"activity": "t3_thread_send"}),
            (1.65, {"send": [{"id": "k5", "name": NAMES[5], "flight": "oak/t5", "outcome": "pending"}]}),
            (4.2, {"flights": roster(five + [5], young=moons)}),
            (4.6, {"send": [{"id": "k5", "outcome": "landed"}]}), (5.4, {"state": "ready"}),
            (8.0, pulse(2, "in")),
            (9.6, {"state": "speaking"}), (10.4, pulse(3, "in")), (12.0, {"state": "ready"}),
            (13.4, {"flights": roster(five + [5], asking=(4,), young=moons)}),
            (16.0, {"flights": roster([0, 2, 3, 4, 5], asking=(4,), young=moons, landed=(1,))}),
        ]
        if not staged:  # The main overlay's view opens on a hover of the loop, and every turn closes it.
            script += [(0.8, at_loop(True)), (6.6, at_loop(True)), (12.8, at_loop(True))]
        tag = "stage" if staged else "main"
        frames = os.path.join(out, tag)
        os.makedirs(frames, exist_ok=True)
        run(cam, st, sc, script, 18.0, frames, [k / 30 for k in range(18 * 30)], tag)
        cam.close()


def settled(n, staged, landed=0):
    """A scene with n threads, one asking and young on the first three, and landed flights, with the view on."""
    st, sc = stage_scene() if staged else main_scene()
    feed(sc, {"state": "ready"}, 0.0)
    feed(sc, {"flights_view": "always"}, 0.0)
    feed(sc, {"flights": roster(range(n), asking=(1,) if n > 1 else (), young={0: 3, 2: 2, 3: 1},
                                landed=range(100, 100 + landed))}, 0.0)
    return st, sc


def grown(n):
    """How far the main overlay's window grows for n threads with the view open (FlightsState.extra_height), found
    on a scene with no GL, so the still's camera has the real window's height."""
    _, sc = settled(n, False)
    for step in range(round(6.0 * FPS)):
        if step == FPS:
            point(sc, step / FPS, on_loop=True)
        sc.spring_gl = True
        sc.step(step / FPS)
        sc.dispatch_gl_rows(step / FPS)
    return sc.flights.extra_height()


def still(n, staged, landed=0, body=None):
    """One still in the real window: n threads settled with the view open (on the main overlay the pointer comes to
    the loop once home has settled; the stage needs none), then on a body's box when body is given ("cut": the first with a cut name)."""
    st, sc = settled(n, staged, landed)
    cam = Camera(st.w, st.h, 1.0) if staged else Camera(ov.WIDTH, LIFT + ov.ORB_H + grown(n), 1.0)
    sc.spring_back = lambda: cam.gl.read_springs(sc)
    for step in range(round(6.0 * FPS)):
        if step == FPS and not staged:
            point(sc, step / FPS, on_loop=True)
        if step == round(3.0 * FPS) and body is not None:
            if body == "cut":  # The first body whose name shows only some of its words.
                body = next(t for t, b in sc.flights.flock.bodies.items() if b.shown != b.name)
            point(sc, step / FPS, tid=body)  # Its detail line shows.
        centre, k = tick(cam, st, sc, step / FPS)
        sc.dispatch_gl_rows(step / FPS)
    image = cam.draw(sc, centre, k)
    cam.close()
    return image


def board(tiles, path):
    """Tiles stacked top to bottom, 2 px apart, each at its own height."""
    w = max(t.get_width() for t in tiles)
    out = cairo.ImageSurface(cairo.FORMAT_RGB24, w, sum(t.get_height() + 2 for t in tiles))
    cr, y = cairo.Context(out), 0
    for tile in tiles:
        cr.set_source_surface(tile, 0, y)
        cr.paint()
        y += tile.get_height() + 2
    out.write_to_png(path)


def sheet(out):
    """The dark stills and sheets: the main overlay at 3, 6, 10, 15 and 20 threads; the stage at 6 threads with 4 and
    with 20 landed lines; a detail line on each. With --light, one light still per surface."""
    setup()
    if LIGHT:
        still(6, False).write_to_png(os.path.join(out, "still-main-6-light.png"))
        still(6, True, landed=4).write_to_png(os.path.join(out, "still-stage-6-landed4-light.png"))
        return
    tiles = []
    for n in (3, 6, 10, 15, 20):
        tiles.append(still(n, False))
        tiles[-1].write_to_png(os.path.join(out, f"still-main-{n}-dark.png"))
    board(tiles, os.path.join(out, "sheet-main-dark.png"))
    tiles = []
    for landed in (4, 20):
        tiles.append(still(6, True, landed=landed))
        tiles[-1].write_to_png(os.path.join(out, f"still-stage-6-landed{landed}-dark.png"))
    board(tiles, os.path.join(out, "sheet-stage-dark.png"))
    still(6, False, body="oak/t2").write_to_png(os.path.join(out, "still-main-detail-dark.png"))
    still(6, True, landed=4, body="oak/t2").write_to_png(os.path.join(out, "still-stage-detail-dark.png"))
    still(6, False, body="cut").write_to_png(os.path.join(out, "still-main-cut-hover-dark.png"))
    still(6, True, landed=4, body="cut").write_to_png(os.path.join(out, "still-stage-cut-hover-dark.png"))


def births(out):
    """Six frames of a live-path birth on each surface, left to right then down: on the main overlay a new thread
    born from the loop among five seated; on the stage the owner's send to a sixth, born from its strand."""
    setup()
    for staged in (False, True):
        st, sc = stage_scene() if staged else main_scene()
        cam = Camera(st.w, st.h, 1.0) if staged else Camera(ov.WIDTH, LIFT + ov.ORB_H, 1.0)
        five = [0, 1, 2, 3, 4]
        if staged:
            script = [(0.0, {"state": "ready"}), (0.0, {"flights": roster(five, asking=(1,), young={0: 3, 3: 1})}),
                      (1.4, {"state": "thinking"}), (1.5, {"activity": "t3_thread_send"}),
                      (1.55, {"send": [{"id": "k5", "name": NAMES[5], "flight": "oak/t5", "outcome": "pending"}]}),
                      (4.3, {"flights": roster(five + [5], asking=(1,), young={0: 3, 3: 1})}),
                      (4.6, {"send": [{"id": "k5", "outcome": "landed"}]}), (6.8, {"state": "ready"})]
            at = [4.35, 4.7, 5.1, 5.6, 6.2, 7.0]
        else:
            script = [(0.0, {"state": "ready"}), (0.0, {"flights_view": "hover"}),
                      (0.0, {"flights": roster(five, young={0: 2})}), (1.0, at_loop(True)),
                      (3.0, {"flights": roster(five + [5], young={0: 2})})]
            at = [3.05, 3.4, 3.8, 4.3, 4.9, 5.7]
        tag = "stage" if staged else "main"
        frames = os.path.join(out, f"births-{tag}")
        os.makedirs(frames, exist_ok=True)
        run(cam, st, sc, script, at[-1] + 0.05, frames, at, tag)
        cam.close()
        shots = sorted(os.listdir(frames))
        tiles = [cairo.ImageSurface.create_from_png(os.path.join(frames, f)) for f in shots]
        w, h = tiles[0].get_width(), tiles[0].get_height()
        strip = cairo.ImageSurface(cairo.FORMAT_RGB24, 3 * w + 4, 2 * h + 2)
        cr = cairo.Context(strip)
        for i, tile in enumerate(tiles):
            cr.set_source_surface(tile, (i % 3) * (w + 2), (i // 3) * (h + 2))
            cr.paint()
        strip.write_to_png(os.path.join(out, f"birth-{tag}-dark.png"))
        for f in shots:
            os.remove(os.path.join(frames, f))
        os.rmdir(frames)


def families(out):
    """sheet-4x.png: each family alone on the main overlay at its largest size, working and then asking, cropped
    about its body and enlarged 4x with no smoothing, as the real overlay draws it."""
    setup()
    crop_w, crop_h, zoom = 160, 110, 4
    picks = [(0, "bell"), (1, "whorl"), (2, "star"), (5, "pod")]
    board = cairo.ImageSurface(cairo.FORMAT_RGB24, 2 * crop_w * zoom + 8, len(picks) * (crop_h * zoom + 8))
    bcr = cairo.Context(board)
    for row, (k, plan) in enumerate(picks):
        st, sc = main_scene()
        cam = Camera(ov.WIDTH, LIFT + ov.ORB_H, 1.0)
        sc.spring_back = lambda sc=sc, cam=cam: cam.gl.read_springs(sc)
        feed(sc, {"state": "ready"}, 0.0)
        feed(sc, {"flights_view": "always"}, 0.0)
        feed(sc, {"flights": [flight(k, young=2)]}, 0.0)
        for col, state in enumerate(("working", "asking")):
            if state == "asking":
                feed(sc, {"flights": [flight(k, "asking", young=2)]}, step / FPS)
            for step in range(round(6.0 * FPS) * col, round(6.0 * FPS) * (col + 1)):
                centre, kz = tick(cam, st, sc, step / FPS)
                sc.dispatch_gl_rows(step / FPS)
            b = sc.flights.flock.bodies[f"oak/t{k}"]
            assert fm.family_of(*FAMILIES[k]) == plan and b.family == plan
            image = cam.draw(sc, centre, kz)
            bx, by = centre[0] + b.last[0], centre[1] + sc.rest_y_offset() + b.last[1]
            bcr.save()
            bcr.translate(col * (crop_w * zoom + 8), row * (crop_h * zoom + 8))
            bcr.rectangle(0, 0, crop_w * zoom, crop_h * zoom)
            bcr.clip()
            bcr.scale(zoom, zoom)
            bcr.set_source_surface(image, -(bx - crop_w / 2), -(by - crop_h / 2 + 10))
            bcr.get_source().set_filter(cairo.FILTER_NEAREST)
            bcr.paint()
            bcr.restore()
        cam.close()
    board.write_to_png(os.path.join(out, "sheet-4x.png"))


def gsk(out):
    """The names through GSK, the live overlay's own path (Overlay._append_flight_names, as _snapshot_main and
    _snapshot_stage call it), rendered offscreen, against this capture's Cairo names of the same frame."""
    gi = __import__("gi")
    gi.require_version("Gsk", "4.0")
    from gi.repository import Gdk, GLib, Graphene, Gsk, Gtk
    setup()
    for staged in (False, True):
        st, sc = settled(6, staged)
        cam = Camera(st.w, st.h, 1.0) if staged else Camera(ov.WIDTH, LIFT + ov.ORB_H, 1.0)
        sc.spring_back = lambda sc=sc, cam=cam: cam.gl.read_springs(sc)
        for step in range(round(6.0 * FPS)):
            if step == FPS and not staged:  # The stage needs no pointer to show its view.
                point(sc, step / FPS, on_loop=True)  # Once home has settled, as a pointer moving on the loop.
            centre, k = tick(cam, st, sc, step / FPS)
            sc.dispatch_gl_rows(step / FPS)
        cairo_image = cam.draw(sc, centre, k)
        plain = cam.draw(sc, centre, k, names=False)  # The same frame with no names, under GSK's.
        plain.flush()
        snap = Gtk.Snapshot()
        snap.append_texture(Gdk.MemoryTexture.new(cam.W, cam.H, Gdk.MemoryFormat.B8G8R8X8, GLib.Bytes.new(
            bytes(plain.get_data())), plain.get_stride()), Graphene.Rect().init(0, 0, cam.w, cam.h))
        stub = types.SimpleNamespace(scene=sc, _name_textures={}, _probe_cr=cam.probe)
        stub._flight_names = lambda *a: ov.Overlay._flight_names(stub, *a)
        if staged:  # As _snapshot_stage: at the presence's size, about its box's corner (the whole stage here).
            snap.save()
            snap.scale(k, k)
            ov.Overlay._append_flight_names(stub, snap, centre[0], centre[1] + sc.rest_y_offset(), cam.scale * k)
            snap.restore()
        else:  # As _append_labels.
            ov.Overlay._append_flight_names(stub, snap, centre[0], centre[1] + sc.rest_y_offset(), cam.scale)
        renderer = Gsk.CairoRenderer()
        renderer.realize(None)
        texture = renderer.render_texture(snap.to_node(), Graphene.Rect().init(0, 0, cam.w, cam.h))
        renderer.unrealize()
        tag = "stage" if staged else "main"
        texture.save_to_png(os.path.join(out, f"gsk-{tag}.png"))
        cairo_image.write_to_png(os.path.join(out, f"cairo-{tag}.png"))
        a = cairo.ImageSurface.create_from_png(os.path.join(out, f"gsk-{tag}.png"))
        b = cairo.ImageSurface.create_from_png(os.path.join(out, f"cairo-{tag}.png"))
        da, db = bytes(a.get_data()), bytes(b.get_data())
        diffs = [abs(da[i] - db[i]) for i in range(0, min(len(da), len(db))) if i % 4 != 3]
        print(f"{tag}: GSK against Cairo, mean channel difference {sum(diffs) / len(diffs):.3f}, "
              f"max {max(diffs)}, {sum(1 for d in diffs if d > 24)} channels over 24")
        cam.close()


def perf(counts=(0, 3, 6, 10, 20)):
    """The Python side of a tick (the stage's step, the scene's step and the draw's rows) at each count of threads,
    with two moons on each and one asking, on the main overlay (hover open), the stage, and the main overlay with the
    view never opened. One thread reports every 2 s, so a pulse and its shimmer run most of the time."""
    setup()
    cam = Camera(ov.WIDTH, LIFT + ov.ORB_H, 1.0)  # The springs run on the GL context, as live.
    result = {}
    for surface in ("main", "stage", "never opened"):
        for n in counts:
            st, sc = stage_scene() if surface == "stage" else main_scene()
            sc.spring_back = lambda sc=sc: cam.gl.read_springs(sc)
            feed(sc, {"state": "ready"}, 0.0)
            if n:
                feed(sc, {"flights": roster(range(n), asking=(1,), young={k: 2 for k in range(n)})}, 0.0)
            ticks = []
            for step in range(round(14 * FPS)):
                now = step / FPS
                if step == FPS and surface != "never opened":
                    point(sc, now, on_loop=True)  # Once home has settled, as a pointer moving on the loop.
                if n and step % (2 * FPS) == FPS:
                    feed(sc, pulse(0, "in"), now)
                began = time.perf_counter()
                tick(cam, st, sc, now)
                rows = sc.dispatch_gl_rows(now)
                if step >= 4 * FPS:  # After the births and the open have settled.
                    ticks.append(1000 * (time.perf_counter() - began))
            ticks.sort()
            result[f"{surface} {n}"] = {"tick_mean": round(sum(ticks) / len(ticks), 3),
                                        "tick_p95": round(ticks[int(0.95 * len(ticks))], 3),
                                        "flights_on": sc.flights is not None, "rows": len(rows) // 11}
            print(surface, n, result[f"{surface} {n}"], flush=True)
    cam.close()
    return result


def check():
    """A scripted FlightsState case with no display and no GL: birth, a young that buds and goes home, asking and its
    answer, landing, pulses, the views, the pointer's region, a hostile string and an empty list; then the named cases.
    The model's fast core runs beside them in its own process. The sweep (SWEEP) runs the model's full self-check
    first instead, and every count in the cases."""
    fc.setup_engine()
    core = apart = None
    if SWEEP:
        try:
            fc.check(timed=False)  # It asserts no wall-clock time; perf mode measures it.
        except SystemExit as done:
            assert not done.code, "the Familiars model's self-check failed"
    else:
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # A stopped check still reaps its children.
        core = child(os.path.abspath(fc.__file__), "core")
        apart = child(os.path.abspath(__file__), "cases")  # CASES_APART, beside this process's own.
    assert fm.family_of("claudeAgent", "claude-opus-5-5") == "bell" and fm.family_of("antigravity", None) == "whorl"
    assert fm.family_of("antigravity", "claude-opus-5-5") == "bell" and fm.family_of("codex", "gpt-6.2-sol") == "star"
    assert fm.family_of("herdr", None) == fm.family_of(None, None) == fm.family_of("pi", "x") == "pod"
    assert [fm.family_of(agent, None) for agent in ("claudeAgent", "codex", "antigravity", "pi")] == [
        "bell", "star", "whorl", "pod"], "an agent kind with no model"
    assert fm.family_of("codex", "o3-mini") == fm.family_of(None, "o4") == "star", "OpenAI's o models are Codex's"
    _, sc = main_scene()
    t = [0.0]

    def run_for(seconds):
        for _ in range(round(seconds * FPS)):
            t[0] += 1 / FPS
            sc.spring_gl = True  # As the overlay sets it while the GL frame draws the swarm.
            sc.step(t[0])
            rows = sc.dispatch_gl_rows(t[0])
            assert all(math.isfinite(v) for v in rows)
        return rows

    feed(sc, {"state": "ready"}, 0.0)
    feed(sc, {"flights": []}, 0.0)
    run_for(1.0)
    assert sc.flights is None and sc.dispatch_gl_rows(t[0]) == [], "an empty list makes nothing"
    feed(sc, {"flights": roster([0, 1])}, t[0])
    fl = sc.flights
    run_for(1.0)
    assert set(fl.flock.bodies) == {"oak/t0", "oak/t1"} and not fl.visible(), "hidden at rest in the hover view"
    assert fl.settled and all(b.name_half == 0.0 for b in fl.flock.bodies.values()), "unseen, nothing is measured"
    feed(sc, {"flight_pulse": {"id": "oak/t0", "way": "in"}}, t[0])
    assert [h[0] for h in fl.flock.hits] and sc.replay_pulse_at == -math.inf, "unseen, a report still shimmers"
    point(sc, t[0], on_loop=True)
    rows = run_for(1.5)
    assert all(b.name_half > 0.0 for b in fl.flock.bodies.values()), "names measured once the view shows"
    assert fl.out == 1.0 and fl.flock.stage is fm.CRESCENT and rows and fl.spots, "the hover opens the view"
    boxes = fl.boxes
    assert len(boxes) == 2
    win = types.SimpleNamespace(get_x=lambda: 0, get_y=lambda: 0, get_width=lambda: ov.WIDTH, get_height=lambda: 370)
    widget = types.SimpleNamespace(compute_bounds=lambda _w: (True, win), get_visible=lambda: False,
                                   get_width=lambda: ov.WIDTH)
    stub = types.SimpleNamespace(scene=sc, companion_stage=None, area=widget, win=None, card=widget, answer="a",
                                 in_game=False, details="", answer_open=False, caption_area=widget,
                                 _canvas_cx=lambda w: w / 2, _viewer_drawing=lambda: False, _devs_card=lambda: False,
                                 _rail_pinned=lambda: False)
    assert len(ov.Overlay._input_rects(stub)) == 3, "the region grows by each body's box while the view is open"
    point(sc, t[0], tid="oak/t1")
    run_for(0.6)
    assert fl.flock.hovered == "oak/t1" and fl.hover_on and any(s[7] == "label" for s in fl.spots), "a body's detail line"
    # Births, young, asking and pulses while the view is open.
    flights = roster([0, 1, 2], asking=(1,), young={0: 2})
    flights[0]["children"][0]["model"] = "gpt-6.3-astra"
    flights[0]["children"][1]["model"] = None
    feed(sc, {"flights": flights}, t[0])
    b0, b1 = fl.flock.bodies["oak/t0"], fl.flock.bodies["oak/t1"]
    assert "oak/t2" in fl.flock.bodies and fl.flock.bodies["oak/t2"].origin is not None, "born on screen"
    assert len([y for y in b0.young if y.gone is None]) == 2 and b1.asking_at == t[0] and b1.answered_at is None
    run_for(1.0)

    def hues(b, moons=False):
        rows = fl.flock.rows(t[0])
        sets = [(y.slot, y.grains) for y in b.young if y.slot is not None] if moons else [(b.slot, len(b.grains))]
        return [{int(rows[i * 11 + 9] // fm.HUE_STEP) for i in fm.slot_range(slot, n) if rows[i * 11 + 2] > 0}
                for slot, n in sets]

    def names():  # Each shown name's colour, by its text.
        return {s[0]: s[9] for s in fl.spots if s[7] == "name"}
    gold, look = [{0}], ov.devs_pack.LOOK["hues"]
    claude, codex = look[fm.HUES["bell"] - 1], look[fm.HUES["star"] - 1]
    assert claude["agent"] == "claude" and codex["agent"] == "codex", "the Devs look's hues in familiars.HUES' order"
    assert hues(b0) == gold and hues(b0, True) == gold * 2, "planets and moons start gold"
    feed(sc, {"planet_colors": True}, t[0])
    run_for(0.1)
    assert hues(b0)[0] == {0, fm.HUES["bell"]}, "orange lakes within a gold shell"
    moons = hues(b0, True)
    assert len(moons) == 2 and all(m == {0, fm.HUES["bell"]} for m in moons), "both inherit their planet"
    assert b0.young[0].spec.phase != b0.young[1].spec.phase, "siblings have distinct markings"
    assert names().get(ov._cased(b0.shown, "name")) == tuple(claude["label"]), ("a name in its agent's colour", names())
    before = fl.flock.rows(t[0])
    feed(sc, {"planet_colors": False}, t[0])
    after = fl.flock.rows(t[0])
    for i in range(0, len(before), 11):
        assert before[i:i + 9] == after[i:i + 9], "a palette switch preserves motion and light"
        if before[i + 10] < 0:
            assert after[i + 10] == -4 - ((-before[i + 10] - 1) % 3), "the same terrain in gold"
    assert sum(rank < 0 for rank in after[10::11]) == 5, "three worlds and two moons"
    run_for(0.1)
    assert hues(b0) == gold and hues(b0, True) == gold * 2, "off: at once, planets and moons all Rook's gold"
    assert set(names().values()) == {None}, "and every name the theme's own colour"
    feed(sc, {"planet_colors": True}, t[0])
    ov._use_theme("light")
    assert ov._name_tint("bell") == tuple(claude["light_label"]) and ov._name_tint("pod") is None, "light: deep ink"
    ov._use_theme("dark")
    assert ov._name_tint("star") == tuple(codex["label"]) and ov._name_tint(None) is None, "dark: pale"
    # The shell leads the burst. The moving dust vanishes on the far side of the sphere.
    for b in fl.flock.bodies.values():
        hue = fm.HUES[b.family]
        assert b.grains.phase == fm._phase(b.tid)
        rows = fm._planet_shape(b.grains, b.mats(), 0, 0, 1, 1, 1, 1, tint=hue)
        mats = (*b.mats()[:3], b.mats()[3] - 0.12)
        later = fm._planet_shape(b.grains, mats, 0, 0, 1, 1, 1, 1, tint=hue)
        assert len(rows) == 11 * len(b.grains) and min(rows[10::11]) >= 0
        shell = [i * 11 for i, g in enumerate(b.grains) if g[4] in (1, 2) and g[3]]
        assert all(rows[i + 9] == fm.WHITE_DUST if hue == 1 else rows[i + 9] < fm.HUE_STEP for i in shell)
        colour = [i for i in range(0, len(rows), 11) if rows[i + 9] >= fm.HUE_STEP and rows[i + 9] != fm.WHITE_DUST]
        assert colour and all(int(rows[i + 9] // fm.HUE_STEP) == hue and math.hypot(*rows[i:i + 2]) < 1 for i in colour)
        assert any(math.dist(rows[i:i + 2], later[i:i + 2]) > 0.1 for i in colour), "moving interior"
        assert any(rows[i + 3] < 0 for i in colour) and any(rows[i + 2] > 0 for i in colour)
        assert all(rows[i + 2] == 0 for i in colour if rows[i + 3] <= 0), "far side hidden"
        burst = fm._bang(rows, b.grains.orders, 0, 0, 1, fm.BANG_SEED + 0.1)
        assert min(burst[i + 2] for i in shell) > max(burst[i + 2] for i in colour)
    assert all(t is None for t in map(fm.Familiars.tint, ("pod", None))), "Herdr, Pi or unknown: pure gold"
    feed(sc, {"flights": roster([0, 1, 2], young={0: 1})}, t[0])
    assert len([y for y in b0.young if y.gone is None]) == 1 and b1.answered_at == t[0], "a young home, an answer"
    feed(sc, {"flights": roster([0, 1, 2], asking=(1,), young={0: 1})}, t[0])
    assert b1.answered_at is None and b1.asking_at == t[0], "a second ask shows again"
    feed(sc, {"flight_pulse": {"id": "oak/t0", "way": "out"}}, t[0])
    feed(sc, {"flight_pulse": {"id": "oak/t0", "way": "in"}}, t[0])
    feed(sc, {"flight_pulse": {"id": "oak/none", "way": "sideways"}}, t[0])
    assert b0.attend[-1] == t[0] and [bm[0] for bm in fl.flock.beams].count("oak/t0") == 1, "one pulse: in"
    run_for(0.2)
    assert fm.pulse_rows(fl.flock, (), t[0]), "the pulse flies"
    # Landing: it thins in place, and the stage's lines would list it.
    feed(sc, {"flights": roster([1, 2], asking=(1,), landed=(0,))}, t[0])
    assert b0.finish_at is not None and fl.flock.landed["oak/t0"].name == NAMES[0]
    run_for(0.5 + fm.UNWIND + fm.FLIGHT + fm.SETTLE + 0.3)  # Its moonlet thins, it unwinds, then the ripple ends.
    assert "oak/t0" not in fl.flock.bodies and sc.replay_pulse_at == -math.inf, "it thinned, and no lap ran"
    # A hostile string: cleaned, capped, and laid out with no error.
    evil = "\ud800<b>x</b>\x00\x07‮" + "W" * 5000
    feed(sc, {"flights": roster([1, 2]) + [{"id": evil, "name": evil, "agent": evil, "model": None,
                                            "state": "working", "since": "soon", "doing": evil, "children": "x"},
                                           {"id": "", "state": "working"}, "junk", {"id": "z", "state": "gone"}]},
         t[0])
    run_for(3.0)
    hostile = [b for b in fl.flock.bodies.values() if b.tid not in ("oak/t1", "oak/t2")]
    assert len(hostile) == 1 and len(hostile[0].name) <= ov.DISPATCH_RAW_CAP
    for s in fl.spots:
        s[0].encode("utf-8")
        assert not any(ord(c) < 32 for c in s[0])
    # Leaving: the view closes after the grace, and the region shrinks back to the loop's box.
    point(sc, t[0])
    run_for(ov.VIEW_HOVER_GRACE + ov.DISPATCH_OUT + 0.2)
    assert not fl.visible() and fl.boxes == [] and len(ov.Overlay._input_rects(stub)) == 1, "closed, region back"
    # The views: always keeps them out with no names; off drops everything; an unknown view changes nothing.
    feed(sc, {"flights_view": "always"}, t[0])
    run_for(1.0)
    assert fl.visible() and fl.flock.stage is fm.ALWAYS and not fl.spots, "always: the relaxed stage, no names"
    point(sc, t[0], on_loop=True)
    run_for(ov.DISPATCH_OUT + ov.DISPATCH_TRAVEL + 0.4)
    assert fl.flock.stage is fm.CRESCENT and fl.out == 1.0 and fl.spots, "a hover opens the full view from the loop"
    point(sc, t[0])
    run_for(ov.VIEW_HOVER_GRACE + ov.DISPATCH_OUT + ov.DISPATCH_TRAVEL + 0.4)
    assert fl.flock.stage is fm.ALWAYS and fl.visible() and not fl.spots, "and folds back to the relaxed stage"
    feed(sc, {"flights_view": "sideways"}, t[0])
    assert sc.flights_view == "always"
    feed(sc, {"state": "listening"}, t[0])
    run_for(1.0)
    assert not fl.visible(), "flights give way to a turn"
    feed(sc, {"state": "ready"}, t[0])
    sc.spring_gl = False
    sc.step(t[0] + 3.0)
    assert not fl.visible() or fl.give < 1.0, "Cairo drawing the swarm hides them"
    feed(sc, {"flights": []}, t[0])
    run_for(5.0)
    assert not fl.flock.bodies and not fl.visible(), "an empty list: every flight pours home"
    feed(sc, {"flights_view": "off"}, t[0])
    feed(sc, {"flights": roster([0])}, t[0])
    assert sc.flights is None and sc.dispatch_gl_rows(t[0]) == [], "off: nothing, and no cost"
    assert "KeyboardMode" not in inspect.getsource(ov.FlightsState), "flights never take the keyboard"
    run_cases([c for c in CASES if SWEEP or c.__name__ not in CASES_APART])
    if apart is not None:
        said = apart.communicate()[0].strip()
        assert apart.returncode == 0, "the cases in the child process failed:\n" + said[-3000:]
        print(said, flush=True)
    if core is not None:
        said = core.communicate()[0]
        assert core.returncode == 0, "the Familiars model's fast core failed:\n" + said[-3000:]
    print("flights: ok")


def child(*args):
    """A child process of the named check, its output merged: on Linux it dies with the check, and it is killed and
    reaped on any exit of the check, a failed case or an interrupt too, so none outlives it."""
    linux = sys.platform.startswith("linux")
    kid = subprocess.Popen([sys.executable, *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                           preexec_fn=(lambda: ctypes.CDLL(None).prctl(1, signal.SIGKILL)) if linux else None)
    atexit.register(lambda: (kid.kill(), kid.wait()))  # PR_SET_PDEATHSIG is 1.
    return kid


def run_cases(cases):
    """The named cases in their order, after one line naming them; a failed case is named before its traceback."""
    print(f"flights cases in process {os.getpid()}:", " ".join(c.__name__ for c in cases), flush=True)
    for case in cases:
        try:
            case()
        except BaseException:
            print(f"flights case failed: {case.__name__}", flush=True)
            raise


def live(ids=(0, 1), view="hover", staged=False):
    """A scene at rest with these flights, and run(seconds) to step it as the overlay does, 60 times a second."""
    sc = stage_scene()[1] if staged else main_scene()[1]
    clock = types.SimpleNamespace(t=0.0)

    def run(seconds):
        rows = []
        for _ in range(round(seconds * FPS)):
            clock.t += 1 / FPS
            sc.spring_gl = True
            sc.step(clock.t)
            rows = sc.dispatch_gl_rows(clock.t)
        return rows
    feed(sc, {"state": "ready"}, 0.0)
    feed(sc, {"flights_view": view}, 0.0)
    feed(sc, {"flights": roster(ids)}, 0.0)
    run(1.0)
    return sc, clock, run


def rects(sc, stage=None):
    """The overlay's input rects for sc, through Overlay._input_rects with stand-ins for its widgets."""
    win = types.SimpleNamespace(get_x=lambda: 0, get_y=lambda: 0, get_width=lambda: ov.WIDTH, get_height=lambda: 370)
    widget = types.SimpleNamespace(compute_bounds=lambda _w: (True, win), get_visible=lambda: False,
                                   get_width=lambda: ov.WIDTH)
    stub = types.SimpleNamespace(scene=sc, companion_stage=stage, area=widget, win=None, card=widget, answer="a",
                                 in_game=False, details="", answer_open=False, caption_area=widget,
                                 _canvas_cx=lambda w: w / 2, _viewer_drawing=lambda: False, _devs_card=lambda: False,
                                 _rail_pinned=lambda: False)
    return ov.Overlay._input_rects(stub)


def check_pool():
    """Past 30 bodies and young each moon holds its slots, rows keep every slot in place, a fold touches
    only its own slots, a crowd past the budget's floors grows the pool and hides no one, and (in the sweep) at 100
    threads with no young, or 30 with 60 young and one asking, every body and young has slots and every body a name."""
    flock, clock = fm.Familiars(fm.OVERLAY), types.SimpleNamespace(t=0.0)

    def frames(n):
        rows = []
        for _ in range(n):
            clock.t += 1 / FPS
            flock.step(clock.t)
            rows = flock.rows(clock.t)
            end = max((s + n for s, n in flock.pool.used), default=0)
            assert len(rows) % 11 == 0 and len(rows) <= 11 * end, "rows keep every grain in its own slot"
        return rows
    for k in range(12):
        flock.add(f"p{k}", f"Pool {k}", "bell", clock.t)
    for k in range(12):
        for c in range(2):
            flock.spawn(f"p{k}", f"p{k}c{c}", clock.t)
    rows = frames(30)
    young = [y for b in flock.bodies.values() for y in b.young]
    assert len(young) == 24 and all(y.slot is not None for y in young), "each moon has its slots"
    rows = frames(30)  # Each moon whole: a fold just short of open leaves it whole, as its planet is.
    near = fm.fold(flock, list(rows), clock.t, 0.999)
    for y in young:
        lit = [sum(r[i + 2] for i in fm._rows_at(r, y.slot, y.grains)) for r in (rows, near)]
        assert lit[1] >= 0.95 * lit[0], ("a moon holds half-formed at the fold's edge", lit)
    fm.fold(flock, rows, clock.t, 0.5)
    assert len(rows) <= fm.POOL * 11
    for k in range(12, 100):
        flock.add(f"p{k}", f"Pool {k}", "bell", clock.t)
    rows = frames(3)
    fm.fold(flock, rows, clock.t, 0.5)
    assert flock.pool.size > fm.POOL and all(b.slot is not None for b in flock.bodies.values()), "the pool grows"
    for tid in list(flock.bodies)[:50]:
        fm.drop_now(flock, tid)
    frames(3)
    assert flock.bodies and all(b.slot is not None for b in flock.bodies.values()), "every body keeps its slots"
    for n, young, asking in ((100, {}, ()), (30, {k: 2 for k in range(30)}, (1,))) if SWEEP else ():
        sc, clock, run = live(range(n))
        feed(sc, {"flights": roster(range(n), asking=asking, young=young)}, clock.t)
        point(sc, clock.t, on_loop=True)
        run(3.0)
        flock = sc.flights.flock
        bodies = list(flock.bodies.values())
        named = {name for name, *_ in flock.names(clock.t)}
        assert len(bodies) == n and all(b.slot is not None and b.last is not None for b in bodies), n
        assert sum(1 for b in bodies for y in b.young if y.slot is not None) == 2 * len(young)
        assert all(b.shown in named for b in bodies), ("every body has a name", n)


def check_strand_birth():
    """On the stage, a send's flight is born at its strand's end, and the fan row's name, mark and lit head give way:
    the head (the engine's 14 px row) never draws once the planet is in, while a twin send that failed with the
    flights off, where the strands are the only picture, draws it."""
    heads = []
    for planet in (True, False):
        sc, clock, run = live(ids=(0, 1), staged=True, view="hover" if planet else "off")
        feed(sc, {"state": "thinking"}, clock.t)
        outcome = "pending" if planet else "failed"
        feed(sc, {"send": [{"id": "k5", "name": NAMES[5], "flight": "oak/t5", "outcome": outcome}]}, clock.t)
        run(0.3)
        if planet:
            feed(sc, {"flights": roster([0, 1, 5])}, clock.t)
            row, body = sc.dispatch.rows[0], sc.flights.flock.bodies["oak/t5"]
            assert row["familiar"] and body.origin is not None, "born from it"
        drawn = 0
        for _ in range(round(2.4 * FPS)):
            run(1 / FPS)
            drawn += sum(1 for v in sc.dispatch.eval_gl_rows(clock.t)[6::11] if v == 14.0)
        heads.append(drawn)
        if planet:
            assert sc.dispatch.reveal_rows(clock.t) == [], "no fan name for it"
    assert heads[0] == 0 < heads[1], ("no lit head once it is a planet", heads)


def check_wake_send():
    """A send that wakes a thread with no planet in flight shows as its planet alone: with other planets in flight or
    none yet, and with a Bash call beside it. No strand, head or name draws, the genesis form holds (never an old send
    form), and nothing bangs: the thread exists, so its planet condenses and takes the ball's beam. A send to a planet
    in flight is thrown as a comet, with no strand.
    A wake that failed has no planet, and its row draws nothing either."""
    wake = {"id": "k5", "name": NAMES[5], "flight": "oak/t5", "outcome": "pending"}
    for ids, wakes in (((0, 1), 1.2), ((), 1.2), ((), 2.4), ((0, 1), 2.8)):  # Its planet before, near or after the fire.
        sc, clock, run = live(ids=ids)
        assert (sc.flights is None) == (not ids)
        feed(sc, {"state": "thinking", "activity": "t3_thread_send"}, clock.t)
        feed(sc, {"send": [dict(wake)]}, clock.t)
        feed(sc, {"activity": "Bash"}, clock.t)  # A command beside it, and the list again as the calls stream in.
        feed(sc, {"send": [dict(wake)]}, clock.t)
        row = sc.dispatch.rows[0]
        assert row.get("held") and sc.send_burst == 0.0, (ids, "the wake is held for its planet, with no big bang")
        for k in range(round(3.5 * FPS)):
            if k == round(wakes * FPS):
                assert sc.dispatch_active(clock.t), ids
                feed(sc, {"send": [{"id": "k5", "outcome": "landed"}]}, clock.t)
                feed(sc, {"flights": roster([*ids, 5])}, clock.t)
                flock = sc.flights.flock
                assert flock.bodies["oak/t5"].bang_at is None and not flock.shocks, (ids, "no big bang")
            run(1 / FPS)
            assert sc.form not in ("send_turbine", "send_array"), (ids, sc.form)
            ds = sc.dispatch
            if ds is not None:
                assert ds.eval_gl_rows(clock.t) == [] and ds.reveal_rows(clock.t) == [], (ids, clock.t, "a strand")
                assert sc.form == "send_genesis" or not sc.dispatch_active(clock.t), (ids, sc.form)
        assert [th[0] for th in sc.flights.flock.throws] == ["oak/t5"], (ids, "the ball's beam lands in it")
    sc, clock, run = live(ids=(0, 1))  # A send to a planet in flight: a comet.
    feed(sc, {"state": "thinking", "activity": "t3_thread_send"}, clock.t)
    feed(sc, {"send": [{"id": "k0", "name": NAMES[0], "flight": "oak/t0", "outcome": "pending"}]}, clock.t)
    feed(sc, {"activity": "Bash"}, clock.t)
    assert not sc.dispatch.rows[0].get("held") and sc.send_burst == 0.0, "a send to a planet in flight"
    for _ in range(round(2.0 * FPS)):
        run(1 / FPS)
        assert sc.dispatch is None or sc.dispatch.eval_gl_rows(clock.t) == [], (clock.t, "a strand over the comet")
    assert sc.dispatch.rows[0]["thrown"] and [th[0] for th in sc.flights.flock.throws] == ["oak/t0"], "the comet"
    sc, clock, run = live(ids=(0, 1))  # A wake that failed: no planet, and no row of its own.
    feed(sc, {"state": "thinking", "activity": "t3_thread_send"}, clock.t)
    feed(sc, {"send": [dict(wake)]}, clock.t)
    run(0.5)
    feed(sc, {"send": [{"id": "k5", "outcome": "failed"}]}, clock.t)
    assert sc.dispatch.rows[0]["outcome"] == "not-landed" and sc.dispatch.orrery
    for _ in range(round(2.0 * FPS)):
        run(1 / FPS)
        ds = sc.dispatch
        assert ds is None or ds.eval_gl_rows(clock.t) == [] and ds.reveal_rows(clock.t) == [], "a failed wake's row"


def check_launch_ten():
    """Ten launches in one turn on the main overlay's orrery: as one list whose threads arrive as the fan ends, and as
    Rook sends it while the calls stream in (the list again with each new call, its known outcomes and flights kept).
    No fan strand, head, name or "and N more" draws over the big bangs, a failed launch's row included, no launch is
    thrown into its own planet, the genesis form holds until the last planet has formed, every launch rides the turn's
    one burst and wave, and every landed launch bangs."""
    for waves in (False, True):
        sc, clock, run = live(ids=(0, 1))
        feed(sc, {"state": "thinking", "activity": "t3_thread_launch"}, clock.t)
        sent = [{"id": f"k{i}", "name": NAMES[10 + i], "outcome": "pending", "launch": True} for i in range(10)]
        failed = {} if waves else {3: "unknown", 7: "failed"}
        events = ([(0.3 * i, "send", i + 1) for i in range(10)] + [(0.3 * i + 1.0, "land", i) for i in range(10)]
                  if waves else [(0.0, "send", 10)] + [(1.5, "land", i) for i in range(10)] + [(None, "late", 0)])
        start, born, ever = clock.t, set(), set()
        while events or any(clock.t < b.bang_at + fm.BANG for b in sc.flights.flock.bodies.values() if b.bang_at):
            ds = sc.dispatch  # The threads arrive just before the fan would end: their bangs outlast it.
            late = ds is not None and ds.end_at < math.inf and clock.t >= ds.t0 + ds.end_at - 0.2
            for ev in [e for e in events if (late if e[0] is None else start + e[0] <= clock.t)]:
                events.remove(ev)
                if ev[1] == "send":
                    feed(sc, {"send": [dict(row) for row in sent[:ev[2]]]}, clock.t)
                    assert sc.send_burst == 1.0, (ev, "a new launch bursts the loop")
                elif ev[1] == "land":
                    i = ev[2]
                    sent[i]["outcome"] = failed.get(i, "landed")
                    if i not in failed:
                        sent[i]["flight"] = f"oak/t{10 + i}"
                        born.add(10 + i)
                    feed(sc, {"send": [{k: v for k, v in sent[i].items() if k != "name"}]}, clock.t)
                if ev[1] == "late" or ev[1] == "land" and waves:
                    feed(sc, {"flights": roster([0, 1, *sorted(born)])}, clock.t)
            run(1 / FPS)
            ds, flock = sc.dispatch, sc.flights.flock
            banging = [b.tid for b in flock.bodies.values() if b.bang_at and b.bang_at <= clock.t < b.bang_at + fm.BANG]
            ever.update(banging)
            assert not banging or (sc.form == "send_genesis" and ds is not None), (waves, clock.t, sc.form, banging)
            assert flock.throws == [], (waves, clock.t, "a launch thrown into its own planet")
            assert len(flock.shocks) <= 1, (waves, clock.t, "a second wave", flock.shocks)
            if ds is None:
                continue
            shown = {r["id"] for r in ds.rows if not r["familiar"] and not r["more"]} | {
                r["id"] for r in ds.folded_rows if not r.get("held")}
            assert shown <= {f"k{i}" for i in failed}, (waves, clock.t, "a launch's own row", shown)
            assert ds.orrery and ds.eval_gl_rows(clock.t) == [] and ds.reveal_rows(clock.t) == [], (waves, clock.t)
        assert ever >= {f"oak/t{k}" for k in born} and len(born) == 10 - len(failed), (waves, ever, born)


def check_launch_retry():
    """One big bang a thinking turn. Three launches, one fails, and Rook launches it again about 2 s later in the same
    turn: no fan strand, head, name or mark draws at any point, the loop bursts once and one wave runs out, and all
    three planets bang on the ring, the late one at its seat with no new wave. A new turn gets its own big bang. A
    send to a planet in flight throws its comet, and a launch after it in the same turn still bursts the loop."""
    def turn(sc, clock, run, script, length):
        """script's (seconds, message) fed in time over length seconds. Returns what was seen: each burst's fire and
        form start, every wave, and every planet a comet was thrown into."""
        start, seen = clock.t, {"fires": set(), "forms": set(), "waves": set(), "thrown": set()}
        script = list(script)
        while clock.t < start + length:
            while script and start + script[0][0] <= clock.t:
                feed(sc, script.pop(0)[1], clock.t)
            run(1 / FPS)
            ds, flock = sc.dispatch, sc.flights.flock
            assert ds is None or ds.orrery and ds.eval_gl_rows(clock.t) == [] and ds.reveal_rows(clock.t) == [], (
                clock.t, "a fan row drew over the orrery")
            if sc.form == "send_genesis" and sc.send_burst >= 1.0:
                seen["fires"].add(sc.send_clock(clock.t)[0])
                seen["forms"].add(sc.form_at)
            seen["waves"].update(flock.shocks)
            seen["thrown"].update(th[0] for th in flock.throws)
        return seen
    for at, name in ((3.4, NAMES[13]), (6.6, NAMES[12])):  # While the fan shows, and after it, under the same name.
        sc, clock, run = live(ids=(0, 1))
        feed(sc, {"state": "thinking", "activity": "t3_thread_launch"}, clock.t)
        run(0.5)  # Rook streams a call after its turn starts: the presence has left its rest.
        sent = [{"id": f"k{i}", "name": NAMES[10 + i], "outcome": "pending", "launch": True} for i in range(3)]
        landed = [{"id": "k0", "outcome": "landed", "flight": "oak/t10"},
                  {"id": "k1", "outcome": "landed", "flight": "oak/t11"}]
        again = [*[dict(r, **o) for r, o in zip(sent, landed)], dict(sent[2], outcome="not-landed"),
                 {"id": "k3", "name": name, "outcome": "pending", "launch": True}]
        start = clock.t
        seen = turn(sc, clock, run, [
            (0.0, {"send": [dict(r) for r in sent]}),
            (1.2, {"send": [*landed, {"id": "k2", "outcome": "failed"}]}),
            (1.2, {"flights": roster([0, 1, 10, 11])}),
            (at, {"send": again}),  # After the burst: Rook sends the turn's list again with the new call.
            (at + 0.5, {"send": [{"id": "k3", "outcome": "landed", "flight": "oak/t12"}]}),
            (at + 0.5, {"flights": roster([0, 1, 10, 11, 12])}),
        ], at + 3.6)
        assert len(seen["fires"]) == 1 and len(seen["waves"]) == 1, (at, "the loop burst again", seen)
        assert at > 5 or len(seen["forms"]) == 1, (at, "the genesis form started again", seen)
        assert not seen["thrown"], (at, "a launch thrown into its own planet")
        flock = sc.flights.flock
        for tid in ("oak/t10", "oak/t11", "oak/t12"):
            b = flock.bodies[tid]
            assert b.bang_at is not None and clock.t > b.bang_at + fm.BANG and b.last is not None, (at, tid)
        assert flock.bodies["oak/t12"].bang_at < start + at + 1.5, (at, "the late planet waited for a wave")
    feed(sc, {"state": "ready"}, clock.t)  # A new turn bursts again.
    run(0.5)
    feed(sc, {"state": "thinking", "activity": "t3_thread_launch"}, clock.t)
    run(0.5)
    seen = turn(sc, clock, run, [(0.0, {"send": [{"id": "k4", "name": NAMES[14], "outcome": "pending", "launch": True}]})], 3.0)
    assert len(seen["fires"]) == 1 and len(sc.flights.flock.shocks) == 2, ("a new turn's big bang", seen)
    sc, clock, run = live(ids=(0, 1))  # A comet to a planet in flight, then a launch in the same turn.
    feed(sc, {"state": "thinking", "activity": "t3_thread_send"}, clock.t)
    run(0.5)
    comet = {"id": "k0", "name": NAMES[0], "flight": "oak/t0", "outcome": "pending"}
    seen = turn(sc, clock, run, [
        (0.0, {"send": [dict(comet)]}),
        (3.0, {"send": [dict(comet, outcome="landed"), {"id": "k5", "name": NAMES[15], "outcome": "pending", "launch": True}]}),
        (3.5, {"send": [{"id": "k5", "outcome": "landed", "flight": "oak/t15"}]}),
        (3.5, {"flights": roster([0, 1, 15])}),
    ], 6.5)
    assert "oak/t0" in seen["thrown"] and len(seen["fires"]) == len(seen["waves"]) == 1, ("the comet, one bang", seen)
    assert sc.flights.flock.bodies["oak/t15"].bang_at is not None, "the launch's planet bangs"


def check_list_edges():
    """A repeated id counts once, a rename re-measures the name, and a press on a body's box carries nothing."""
    sc, clock, run = live(ids=())
    twice = flight(0, young=2)
    twice["children"] += twice["children"]
    feed(sc, {"flights": [twice, dict(flight(0), name="Other"), flight(1)]}, clock.t)
    flock = sc.flights.flock
    assert len(flock.bodies) == 2 and len(flock.bodies["oak/t0"].young) == 2 and flock.bodies["oak/t0"].name == NAMES[0]
    opened(sc, clock, run)
    half = flock.bodies["oak/t0"].name_half
    feed(sc, {"flights": [dict(flight(0), name="Docs"), flight(1)]}, clock.t)
    run(1 / FPS)
    b = flock.bodies["oak/t0"]
    assert b.shown == "Docs" and 0.0 < b.name_half < half, "a rename re-measures its shown text"
    _, bx, by, bw, bh = sc.flights.boxes[0]
    stub = types.SimpleNamespace(scene=sc, carry="before", _flights_at=lambda x, y: (x, y), _on_loop=lambda x, y: False)
    ov.Overlay._carry_begin(stub, None, bx + bw / 2, by + bh / 2)
    assert stub.carry is None, "a press on a body's box carries nothing"
    ov.Overlay._carry_update(stub, None, 300.0, 0.0)
    ov.Overlay._carry_end(stub, None, 300.0, 0.0)


def check_answers():
    """An answer ends the asking stillness and the planet spins again; one that comes unseen ends the pose at once. A
    stage change seats an asking planet afresh, still asking."""
    sc, clock, run = live()
    opened(sc, clock, run)
    feed(sc, {"flights": roster([0, 1], asking=(0,))}, clock.t)
    run(2.5)
    b = sc.flights.flock.bodies["oak/t0"]
    assert b.ask_p == 1.0 and b.rate == 0.0
    feed(sc, {"flights": roster([0, 1])}, clock.t)
    run(2.5)
    assert b.ask_p == 0.0 and b.rate > 0.5, "it spins again"
    feed(sc, {"flights": roster([0, 1], asking=(0,))}, clock.t)
    run(2.5)
    feed(sc, {"state": "thinking"}, clock.t)
    run(ov.REST_OUT + 0.1)
    feed(sc, {"flights": roster([0, 1])}, clock.t)
    assert not sc.flights.visible() and b.ask_p == 0.0, "an unseen answer"
    sc, clock, run = live(view="always")
    feed(sc, {"flights": roster([0, 1, 2], asking=(0, 2))}, clock.t)  # oak/t2 is born asking.
    run(1.0)
    opened(sc, clock, run)  # The hover seats every body afresh on the full stage.
    b = sc.flights.flock.bodies["oak/t0"]
    assert sc.flights.flock.stage is fm.CRESCENT and b.asking_at is not None and b.answered_at is None, "still asking"
    assert sc.flights.flock.bodies["oak/t2"].asking_at is not None, "born asking"


def check_long_name():
    """A 200 character name keeps its body inside the stage, and on both surfaces shows the whole words that fit its
    room, inside the stage, with no cut and no ellipsis; one 60 character word is cut there and fades out before the
    stage's edge."""
    word = "Installersuitesfromataglesscloneandtheparitygateagainstmains"  # One word, 60 characters.
    for staged in (False, True):
        for text in (" ".join(["Long"] * 40), word):
            sc, clock, run = live(ids=(), staged=staged)
            feed(sc, {"flights": [dict(flight(0), name=text), flight(1)]}, clock.t)
            opened(sc, clock, run)
            in_front(sc, run)
            fl = sc.flights
            hw = fl.flock.stage.box[0]
            b = fl.flock.bodies["oak/t0"]
            assert abs(b.last[0]) <= hw - ov.FLIGHT_MARGIN, "its body stays inside"
            assert all(abs(box[1]) <= hw and abs(box[1] + box[3]) <= hw for box in fl.boxes), "and so does its box"
            name = next(s for s in fl.spots if s[7] == "name" and s[0].upper().startswith(text[:4].upper()))
            geo = fl.geometry(name[0], name[6], name[7])
            sx = fl.corner(geo, name[1], name[2], name[5])[0]
            left, tail = sx + geo[0][0], fl.tail(geo, sx, name[8])
            assert left >= -fl.edge - 1.0, "its ink starts inside the stage"
            if text == word:
                assert name[8] is not None and tail is not None and tail[1] <= fl.edge + 0.5, "the word is cut, fading"
                point(sc, clock.t, tid=b.tid)
                run(0.8)
                lines = "".join(s[0] for s in fl.spots if s[7] == "label" and s[6] == fl.flock.stage.name_scale)
                assert lines.startswith(ov._cased(word, "label")), ("hovered, the whole word shows", lines)
            else:
                shown = ov._cased(b.shown, "name")
                assert name[8] is None and name[0] == shown and (text + " ").startswith(b.shown + " "), "whole words"
                assert b.shown != text and left + geo[0][2] <= fl.edge + 0.5, "inside the stage"


def check_name_cache():
    """With more than 64 names on screen, a second frame makes no sprite again."""
    fs = ov.FlightsState()
    fs.spots = [(f"NAME {k}", 0.0, 0.0, 1.0, -1.0, "c", 1.0, "name", None, None) for k in range(80)]
    made, sprite, to_texture = [], ov._flight_sprite, ov.DispatchState._surface_to_texture
    ov._flight_sprite = lambda *a: made.append(a) or sprite(*a)
    ov.DispatchState._surface_to_texture = staticmethod(lambda _sprite: None)
    noop = types.SimpleNamespace(push_opacity=lambda *_: None, append_texture=lambda *_: None, pop=lambda: None)
    stub = types.SimpleNamespace(scene=types.SimpleNamespace(flights=fs), _name_textures={},
                                 _probe_cr=cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1)))
    try:
        ov.Overlay._flight_names(stub, noop, 0.0, 0.0, 1.0)
        first = len(made)
        ov.Overlay._flight_names(stub, noop, 0.0, 0.0, 1.0)
    finally:
        ov._flight_sprite, ov.DispatchState._surface_to_texture = sprite, to_texture
    assert first == 80 and len(made) == 80, "the second frame reuses every texture"


def check_reused_ids():
    """An id that comes back while its body or young is still going home, and then the view hides, stays."""
    sc, clock, run = live(ids=(0, 1))
    feed(sc, {"flights": roster([0, 1], young={0: 1})}, clock.t)
    opened(sc, clock, run)
    feed(sc, {"flights": roster([1])}, clock.t)  # Oak/t0 leaves and starts to pour home...
    feed(sc, {"flights": roster([0, 1], young={1: 1})}, clock.t)  # ...and comes back at once.
    feed(sc, {"flights": roster([0, 1])}, clock.t)  # Oak/t1's young goes home...
    feed(sc, {"flights": roster([0, 1], young={1: 1})}, clock.t)  # ...and the same id buds again.
    feed(sc, {"state": "thinking"}, clock.t)  # The view hides as flights give way to a turn.
    run(ov.REST_OUT + 0.1)
    flock = sc.flights.flock
    assert not sc.flights.visible()
    assert "oak/t0" in flock.bodies and flock.bodies["oak/t0"].finish_at is None, "the flight that came back"
    assert [y.cid for y in flock.bodies["oak/t1"].young] == ["oak/t1c0"], "the young that came back"


def check_bounded():
    """Nothing the model keeps grows with time: events drop past their windows, a landed line goes with its flight,
    and drawing keeps no record."""
    flock = fm.Familiars(fm.OVERLAY)
    flock.add("a", "A", "bell", 0.0)
    flock.add("b", "B", "star", 0.0)
    for k in range(3000):
        now = k * 0.5
        flock.attend("a", now)
        flock.beam("b", "in", now)
        flock.land(f"d{k}", f"Done {k}", now)
        flock.unland(f"d{k - 2}")
        flock.step(now)
        flock.rows(now)
        flock.landed_lines(now)
    a = flock.bodies["a"]
    assert len(a.attend) <= 6 and len(flock.beams) <= 4 and len(flock.hits) <= 4 and len(flock.landed) <= 4
    assert not hasattr(flock, "tick_ms")


def check_crescent_wrap():
    """A planet round either end of the crescent fades whole: every grain of it and its moons in place, all lit by
    one factor, rising smoothly from 0 to 1 as it comes in at the left and falling smoothly to 0 as it leaves at the
    right, never pieced together or scattered into dust."""
    flock = fm.Familiars(fm.CRESCENT)
    flock.add("a", "A", "bell", 0.0)
    flock.spawn("a", "a1", 0.0)
    for k in range(90):
        flock.step(k / FPS)
        flock.rows(k / FPS)
    b, now = flock.bodies["a"], 1.5
    for u0, step, last in ((0.0, 1.0, 0.0), (1.0 - 2.0 * fm.EDGE_U, -1.0, 1.0)):  # In at the left, out at the right.
        for k in range(41):
            b.theta = fm.TAU * (u0 + 2.0 * fm.EDGE_U * k / 40 - 0.5)
            chunks, used = flock._body_rows(b, now), dict(flock.pool.used)
            assert len(chunks) == 2, "its moon draws beside it"
            rows, f = flock.rows(now), []
            for slot, data in chunks:
                for j, i in enumerate(grains(slot, used)):
                    assert rows[11 * i:11 * i + 2] == data[11 * j:11 * j + 2], ("every grain holds its place", u0, k)
                    if data[11 * j + 2] > 1e-4:
                        f.append(rows[11 * i + 2] / data[11 * j + 2])
            assert max(f) - min(f) < 1e-9, ("one fade for every grain and moon", u0, k)
            d = step * (f[0] - last)
            assert -1e-9 <= d <= 0.12, ("it fades smoothly one way, with no pop", u0, k, last, f[0])
            last = f[0]
        assert abs(last - (1.0 if step > 0 else 0.0)) < 1e-9, (u0, last)


def check_orrery_spiral():
    """A big bang on the orrery, then its send ending while Rook thinks on and while the turn ends. The ring holds
    still while the wave runs out, and starts to turn from rest as the wave meets it, its pace easing up with no jump.
    When the fan ends the orrery is not faded in place: it keeps turning, faster, as it draws in toward the presence
    and fades, a newborn's name drawing in with it, while the send's form holds where it is and the flights' anchor
    holds still. Only once it has gone does the next form start: the resting loop then rises."""
    # A turning grain can cross more of the screen as its radius falls. Follow each radius on the widest ellipse.
    st = fm.ORRERY
    _, spread = fm.count_scale(12)
    rx, ry = st.rx * spread, st.ry * (0.6 + 0.4 * spread ** 2)
    body = types.SimpleNamespace(last=(rx, st.cy), theta=fm.TAU / 4, finish_at=None,
                                 spread=spread, slot=0, grains=range(32), old=None, young=[])
    probe = types.SimpleNamespace(stage=st, closing=True, return_seats=None, loop_y=0, trace_slot=len(body.grains),
                                  trace_spread=spread, trace_phase=0.0, trace_a=1.0, bodies={0: body})
    trace = [v for j in range(st.trace) for v in (*st.at(fm.TAU * j / st.trace, spread)[:2], 1.0, *([0.0] * 8))]
    radii = [1.0] * len(body.grains)
    for step in range(1, 101):
        k = 1.0 - step / 100
        probe.open_k = k
        rows = fm.fold(probe, [rx, st.cy, 1.0, *([0.0] * 8)] * len(body.grains) + trace, 0.0, k)
        rim = rows[probe.trace_slot * 11:]
        radii_now = [math.hypot(x / rx, (y - st.cy) / ry) for x, y in zip(rim[::11], rim[1::11])]
        if step <= 10:
            assert all(abs(r - 1) < 1e-6 for r in radii_now), "the ring spins at full radius"
        if step == 40:  # It swirls first and draws in after, so a tail is inside by 40%.
            assert min(radii_now) < 0.85 and max(radii_now) > 0.999 and min(rim[2::11]) > 0, "lit tails feed the beams"
            assert sum(r < 0.9 <= radii_now[i - 1] for i, r in enumerate(radii_now)) == 1, "one planet, one inward arc"
        if step in (35, 45):
            angles = sorted(math.atan2(x / rx, (y - st.cy) / ry)
                            for x, y, v, r in zip(rim[::11], rim[1::11], rim[2::11], radii_now)
                            if r > 0.99 and v > 0.01)
            assert len(angles) > 8 and max((a - angles[i - 1]) % fm.TAU for i, a in enumerate(angles)) < fm.TAU / 8, (
                step, "the lit rim still surrounds the loop as one planet draws its trail")
        if step == 100:
            assert not any(rim[::11] + rim[1::11] + rim[2::11]), "the ring ends at the loop"
        rows = rows[:probe.trace_slot * 11]
        cy = fm.infold_scale(probe) * st.cy
        points = [(x / rx, (y - cy) / ry) for x, y in zip(rows[::11], rows[1::11])]
        for j, (x, y) in enumerate(points):
            radius = math.hypot(x, y)
            assert radii[j] - 0.03 < radius <= radii[j] + 1e-9, (step, j, "each grain draws in smoothly")
            radii[j] = radius
        if step == 65:
            angles = [math.atan2(-y, x) for x, y in points]
            assert max(angles) - min(angles) > 0.4 and max(radii) - min(radii) > 0.2, "a curved dust trail"
    for end in (None, "ready"):
        sc, clock, run = live(ids=(0, 1))
        fl = sc.flights
        feed(sc, {"state": "thinking", "activity": "t3_thread_launch"}, clock.t)
        run(0.5)
        feed(sc, {"send": [{"id": f"k{i}", "name": NAMES[10 + i], "outcome": "pending", "launch": True}
                           for i in range(3)]}, clock.t)
        run(1.2)
        feed(sc, {"send": [{"id": f"k{i}", "outcome": "landed", "flight": f"oak/t1{i}"} for i in range(3)]}, clock.t)
        feed(sc, {"flights": roster([0, 1, 10, 11, 12])}, clock.t)
        if end:
            run(1.8)
            feed(sc, {"state": end}, clock.t)
        flock, spin, seats, hit, closing = fl.flock, 0.0, None, None, None
        assert flock.stage is fm.ORRERY and flock.shocks, (end, "the orrery opens on a big bang")
        while fl.visible() and clock.t < 20.0:
            run(1 / FPS)
            now, turn = clock.t, flock.trace_phase  # How far the whole ring has turned.
            assert closing or abs(flock.spin - spin) < 0.02, (end, now, "the pace eased, with no jump", flock.spin)
            if any(now < s + fm.WAVE_TRAVEL for s in flock.shocks):
                assert flock.spin < 1e-3 and (seats is None or turn == seats), (end, now, "still")
            elif hit is None:
                hit = now
                assert flock.spin < 0.01, (end, now, "it starts to turn from rest", flock.spin)
            if flock.closing and closing is None:
                assert hit is not None and flock.spin > 0.6, (end, now, "it turns before it closes", flock.spin)
                closing = {"form": sc.form, "y": fl.y_anchor, "seen": []}
            if closing is not None and fl.visible():
                rows = fl.gl_rows(now, 0.0)
                lit = [i for i in range(0, len(rows), 11) if rows[i + 2] > 1e-3]
                hw, top, bottom = fm.ORRERY.box
                assert all(abs(rows[i]) < hw and top < rows[i + 1] < bottom for i in lit), (end, now, "inside the stage")
                closing["seen"].append((max((abs(rows[i]) for i in lit), default=0.0), sum(rows[i + 2] for i in lit)))
                assert flock.closing and fl.give == 1.0 and sc.dispatch is not None and sc.form == closing["form"], (
                    end, now, "the orrery spirals in, not cut in place, the send's form held")
                assert fl.y_anchor == closing["y"], (end, now, "the anchor holds")
                ring = fm.ORRERY.rx * flock.trace_spread * fm.infold_scale(flock)
                assert fl.out > 0.7 or not fl.spots, (end, now, "a newborn's name fades as it draws in")
                assert all(abs(spot[1]) < ring for spot in fl.spots), (end, now, "and draws in with it")
                assert sc.dispatch_y_offset() == 0.0, (end, now, "Rook holds at the send's place")
                assert turn > seats, (end, now, "it keeps turning as it draws in")
            seats, spin = turn, flock.spin
        seen = closing and closing["seen"]
        assert seen and 1.5 < len(seen) / FPS < 2.5, (end, "it spirals in over about familiars.INFOLD s")
        assert seen[-1][0] < 0.3 * seen[0][0] and seen[-1][1] < 0.05 * seen[0][1], (end, "drawn in and faded", seen[-1])
        assert all(a0 - a1 < 0.12 * seen[0][1] for (_, a0), (_, a1) in zip(seen, seen[1:])), (end, "a smooth fade")
        run(1 / FPS)  # Gone: the turn's next form starts; the resting loop's rises to its rest, well above.
        assert sc.form not in ov.devs_pack.SEND_FORMS and (end is None or sc.form == "loop"), (end, sc.form)
        assert end is None or sc.dispatch is None and sc.rest_y_offset() < -50.0, (end, "the loop rises after")
    # Idle desk (flights created lazily after fire): the wave still registers while within SHOCK_LINK, and an abrupt
    # interrupt (listening) drops give immediately instead of holding the orrery for INFOLD s.
    sc, clock, run = live(ids=())
    assert sc.flights is None
    feed(sc, {"state": "thinking", "activity": "t3_thread_launch"}, clock.t)
    run(0.5)
    feed(sc, {"send": [{"id": "k0", "name": NAMES[10], "outcome": "pending", "launch": True}]}, clock.t)
    run(ov.devs_pack.SEND_FIRE + fm.WAVE_LAG + 0.08)  # First flights arrives slightly after fire, mid-wave.
    feed(sc, {"flights": roster([10])}, clock.t)
    fl = sc.flights
    assert fl is not None and len(fl.flock.shocks) == 1, ("idle-desk wave registered", fl and fl.flock.shocks)
    assert fl.flock.bodies["oak/t10"].bang_at is not None, "planet still big-bangs from idle desk"
    run(0.3)
    # A fast-ending riding retry within 0.2 s of the state change must never schedule a second wave.
    feed(sc, {"send": [{"id": "k0", "name": NAMES[10], "outcome": "landed", "flight": "oak/t10"},
                       {"id": "k1", "name": NAMES[11], "outcome": "pending"}]}, clock.t)
    run(0.1)
    feed(sc, {"state": "ready"}, clock.t)
    run(0.2)
    assert len(fl.flock.shocks) == 1, ("no spurious second wave on fast-ending retry", fl.flock.shocks)
    # Abrupt interrupt clears dispatch and drops give promptly without holding for INFOLD s.
    before = fl.give
    feed(sc, {"state": "listening"}, clock.t)
    run(0.2)
    assert sc.dispatch is None and fl.give == 0.0 and fl.give < before, (
        "abrupt listening drops give promptly", sc.dispatch, before, fl.give)


def check_landed_lines():
    """On the stage six landed flights give six lines; one leaving the feed takes exactly its line; a renamed one
    keeps one line, with its new name."""
    assert [fm._duration(t) for t in (59, 60, 3599, 3600, 3900)] == ["<1m", "1m", "59m", "1h", "1h 05m"]
    six = tuple(range(10, 16))
    sc, clock, run = live((0, 1), staged=True)
    feed(sc, {"flights": roster([0, 1], landed=six)}, clock.t)
    run(3.0)
    flock = sc.flights.flock

    def lines():
        return [text for text, *_ in flock.landed_lines(clock.t)]
    assert len(lines()) == 6 and set(flock.landed) == {f"oak/t{k}" for k in six}, lines()
    feed(sc, {"flights": roster([0, 1], landed=six[1:])}, clock.t)
    run(1.0)
    assert len(lines()) == 5 and set(flock.landed) == {f"oak/t{k}" for k in six[1:]}, "exactly its line goes"
    renamed = roster([0, 1], landed=six[1:])
    renamed[2]["name"] = "Renamed Pass"
    feed(sc, {"flights": renamed}, clock.t)
    run(1.0)
    assert len(lines()) == 5 and flock.landed[renamed[2]["id"]].name == "Renamed Pass", lines()
    assert sum("Renamed Pass" in text for text in lines()) == 1, "a renamed flight keeps one line"
    back = roster([0, 1, 12], landed=(11, 13, 14, 15))  # oak/t12 works again.
    feed(sc, {"flights": back}, clock.t)
    run(1.0)
    assert "oak/t12" in flock.bodies and "oak/t12" not in flock.landed and len(lines()) == 4, "resumed: no line"
    feed(sc, {"flights": roster([0, 1, 12], landed=(11, 14, 15))}, clock.t)
    run(0.1)
    assert flock.landed["oak/t13"].gone is not None, "it fades"
    feed(sc, {"flights": back}, clock.t)  # Landed again inside the fade, with the same name.
    run(1.0)
    assert flock.landed["oak/t13"].gone is None and len(lines()) == 4, "back inside its fade: its line stays"
    assert any(line.w is not None for line in flock.landed.values())
    sc.refont()
    assert all(line.w is None for line in flock.landed.values()), "a new font measures the lines again"


def check_landed_stacks():
    """On the stage at 1, 10 and 20 landed lines: every landed part draws inside the 1540 x 720 window and meets no
    planet, moon or name; the shown lines plus the fold's count equal the landed count. A first landed line moves no
    seat and not the loop: a twin with no landed line is the reference."""
    k = ov.COMPANION_SCALE
    for n in (1, 10, 20):
        sc, clock, run = live(range(6), staged=True)
        feed(sc, {"flights": roster(range(6), landed=range(30, 30 + n))}, clock.t)
        run(4.0)
        fl, st = sc.flights, ov.CompanionStage()
        flock, (cx, cy) = fl.flock, st.centre(0.0)
        off = sc.rest_y_offset()
        left, top, right, bottom = -cx / k, -cy / k - off, (st.w - cx) / k, (st.h - cy) / k - off
        small = flock.stage.name_scale * fm.LANDED_SCALE
        parts = [sp for sp in fl.spots if sp[7] == "label" and sp[6] == small]
        others = []
        for b in flock.bodies.values():
            r = fm.reach(b.plan) * b.last[3]
            others.append((b.last[0] - r, b.last[1] - r, b.last[0] + r, b.last[1] + r, "planet"))
            others += [tuple(y.box[:4]) + ("moon",) for y in b.young if y.slot is not None and y.box]
        boxes = []
        for sp in fl.spots:
            geo = fl.geometry(sp[0], sp[6], sp[7])
            sx, sy = fl.corner(geo, sp[1], sp[2], sp[5])
            w = geo[0][2] if sp[8] is None else min(geo[0][2], sp[8])  # A cut name shows only its cut width.
            box = (sx + geo[0][0], sy + geo[0][1], sx + geo[0][0] + w, sy + geo[0][1] + geo[0][3])
            if sp in parts:
                boxes.append((sp[0], box))
            elif sp[7] == "name":
                others.append(box + ("name",))
        for text, box in boxes:
            assert left <= box[0] and box[2] <= right and top <= box[1] and box[3] <= bottom, ("inside", n, text, box)
            for o in others:
                gap = max(o[0] - box[2], box[0] - o[2], o[1] - box[3], box[1] - o[3])
                assert gap > 0.0, ("a landed part meets a " + o[4], n, text, round(gap, 1))
        model = flock.landed_parts(clock.t)
        fold = [int(p[0].split()[0]) for p in model if p[0].split()[0].isdigit() and len(p[0].split()) == 2]
        lines = (len(model) - len(fold)) // 2
        assert lines + sum(fold) == n and len(parts) == len(model), ("the count is true", n, lines, fold, len(parts))
    (sc, clock, run), (ref, rclock, rrun) = live(range(6), staged=True), live(range(6), staged=True)
    feed(sc, {"flights": roster(range(6), landed=(30,))}, clock.t)
    for _ in range(round(3.0 * FPS)):
        run(1 / FPS)
        rrun(1 / FPS)
        bodies, rbodies = sc.flights.flock.bodies, ref.flights.flock.bodies
        assert sc.rest_y_offset() == ref.rest_y_offset(), "the loop stays"
        for tid, b in bodies.items():
            o = rbodies[tid]
            assert (b.seat, b.seat_k) == (o.seat, o.seat_k) and math.dist(b.last[:2], o.last[:2]) <= 0.5, (
                "no seat moves at the first landing", tid)


def check_stage_foot():
    """On the stage at 10 threads, two moons each and 12 landed lines: Rook works on a tool, then talks with a full
    line, then listens with the held guide. The presence stays at the stage's middle; the tool's label, the caption
    and the guide, each alone on the foot line, cross no planet, moon or landed part, and every name in the line's band
    (COMPANION_BAND) has faded whole."""
    sc, clock, run = live(range(10), staged=True)
    feed(sc, {"flights": roster(range(10), young={k: 2 for k in range(10)}, landed=range(30, 42))}, clock.t)
    st, column = ov.CompanionStage(), ov.CAPTION_COLUMN
    ov.CAPTION_COLUMN = ov.COMPANION_COLUMN  # As _use_stage sets it: the stage's column, one line a page.
    long = "This sentence runs long on purpose, so that it fills the whole line a caption page holds on the stage."
    try:
        for msg, seconds in (({"state": "thinking", "activity": "recall"}, 2.0),  # CHECKING THE NOTEBOOK, the widest.
                             ({"state": "speaking", "caption": long, "seconds": 30.0}, 3.0),
                             ({"guide": {"text": "Hold Right Alt to answer", "until": "listening"},
                               "state": "listening"}, 1.5)):  # The held guide, which takes the line from the label.
            feed(sc, msg, clock.t)
            for _ in range(round(seconds * FPS)):
                st.step(sc, clock.t + 1 / FPS)
                run(1 / FPS)
                st.caption_image(sc, clock.t, 1.0)  # As the stage draws it, so its pages are laid out.
                assert st.centre(clock.t) == (st.w / 2, st.horizon()), st.centre(clock.t)
            fl = sc.flights
            lines = [f for f in fl.foot if f[4] > 0.5]
            assert len(lines) == 1, ("one line shows", msg, fl.foot)
            assert abs(lines[0][0] + lines[0][2]) < 1.0, ("centred on the middle", msg, lines[0])
            others = []
            for b in fl.flock.bodies.values():
                r = fm.reach(b.plan) * b.last[3]
                others.append((b.last[0] - r, b.last[1] - r, b.last[0] + r, b.last[1] + r, "planet"))
                others += [tuple(y.box[:4]) + ("moon",) for y in b.young if y.slot is not None and y.box]
            small = fl.flock.stage.name_scale * fm.LANDED_SCALE
            others += [fl.box(sp) + ("landed",) for sp in fl.spots if sp[7] == "label" and sp[6] == small]
            for o in others:
                assert fm._gap(lines[0], o) > 0.0, ("the foot line meets a " + o[4], msg, lines[0], o)
            fx, fy, fw, _ = st.foot()  # The band: the column's width, from COMPANION_BAND px above the line down.
            k, off = st.zoom, sc.rest_y_offset()
            band = ((fx - st.w / 2) / k, (fy - ov.COMPANION_BAND - st.horizon()) / k - off, (fx + fw - st.w / 2) / k,
                    (st.h - st.horizon()) / k - off)
            assert fl.band[:4] == band, (fl.band, band)
            under = [sp for sp in fl.spots if sp[7] == "name" and fm._gap(fl.box(sp), band) < 0.0]
            assert under and all(sp[3] < 0.05 for sp in under), ("names in the band fade", [(sp[0], sp[3]) for sp in under])
    finally:
        ov.CAPTION_COLUMN = column


def check_window_height():
    """At 20 threads with the view open, every body's box and name sits inside the main overlay's drawing area, which
    grows downward if it must; once the view closes, the area and the input region are today's again."""
    sc, clock, run = live(range(20))
    opened(sc, clock, run)
    run(2.0)
    fl = sc.flights
    extra = fl.extra_height()
    top, bottom = -sc.rest_pad, sc.lift + ov.ORB_H + extra - sc.rest_pad  # The drawn area, loop-relative.
    assert extra >= 0 and len(fl.boxes) == 20, (extra, len(fl.boxes))
    for _, bx, by, bw, bh in fl.boxes:
        assert -ov.WIDTH / 2 <= bx and bx + bw <= ov.WIDTH / 2 and top <= by and by + bh <= bottom, (by + bh, bottom)
    names = [s for s in fl.spots if s[7] == "name"]
    front = sum(1 for b in fl.flock.bodies.values()  # Behind the loop, at a crescent's end, or with no room: no name.
                if b.last[2] > -0.1 and fm.whole(fl.flock.stage, b.theta) > 0.1 and (b.fit is None or b.fit >= fm.NAME_FADE))
    assert 0 < front <= len(names) <= 20, (front, len(names))
    for text, x, y, _a, _t, anchor, grow, kind, cut, _ in names:
        geo = fl.geometry(text, grow, kind)
        sx, sy = fl.corner(geo, x, y, anchor)
        ix, iy, iw, ih = geo[0]
        drawn = iw if cut is None else cut  # A cut name draws only to its cut.
        assert -ov.WIDTH / 2 <= sx + ix and sx + ix + drawn <= ov.WIDTH / 2 and sy + iy + ih <= bottom, text
    point(sc, clock.t)
    run(ov.VIEW_HOVER_GRACE + 3.0)
    assert not fl.visible() and fl.extra_height() == 0 and fl.boxes == [], "closed: today's area"
    loop = (ov.WIDTH / 2 - ov.LOOP_HIT[0] / 2, sc.rest_pad - ov.LOOP_HIT[1] / 2, *ov.LOOP_HIT)
    assert rects(sc) == [tuple(int(round(v)) for v in loop)], rects(sc)


def check_grow_bounded():
    """The drawing area never grows past the monitor's bottom (1440 px tall when unknown), a fault in the size turns
    flights off, and (in the sweep) a list of 500 threads raises nothing."""
    sc, clock, run = live((0, 1))
    stub = types.SimpleNamespace(scene=sc, bounds=(0, 0, 2560, 1440), top=8)
    sc.flights.extra_height = lambda: 13700
    assert sc.lift + ov.ORB_H + ov.Overlay._flights_grow(stub) == 1440 - 8, "the monitor's bottom"
    stub.bounds = None
    assert sc.lift + ov.ORB_H + ov.Overlay._flights_grow(stub) == 1440, "a monitor not known"

    def boom():
        raise RuntimeError("a test fault")
    sc.flights.extra_height = boom
    assert ov.Overlay._flights_grow(stub) == 0 and sc.flights is None and sc.flights_faulted, "contained"
    if not SWEEP:  # A new body costs about 0.1 s to build: 500 of them are for the sweep.
        return
    sc, clock, run = live((0, 1))
    feed(sc, {"flights": roster(range(500))}, clock.t)
    opened(sc, clock, run)
    assert sc.flights is not None and not sc.flights_faulted and len(sc.flights.flock.bodies) == 500, "500 threads"
    stub = types.SimpleNamespace(scene=sc, bounds=(0, 0, 2560, 1440), top=8)
    grow = ov.Overlay._flights_grow(stub)
    assert sc.lift + ov.ORB_H + grow <= 1440 - 8, grow


def check_name_cut():
    """A 60 character word draws only to its room's end and fades over the last NAME_FADE px, with no ink past it; a
    12 character name draws whole; the Cairo and the GSK paths draw them alike. A renamed body's shown text cross-fades.
    A name showing some of its words gives way, hovered, to its detail, which starts with the whole name."""
    gi = __import__("gi")
    gi.require_version("Gsk", "4.0")
    from gi.repository import Gdk, Graphene, Gsk
    sc, clock, run = live(())
    long, short = "Installersuitesfromataglesscloneandtheparitygateagainstmains", "Docs refresh"
    feed(sc, {"flights": [dict(flight(0), name=long), dict(flight(1), name=short)]}, clock.t)
    opened(sc, clock, run)
    in_front(sc, run, (-0.3, 1.0))  # The short name on a higher row, clear of the cut one's row.
    run(2.0)
    fl, w, h = sc.flights, ov.WIDTH, LIFT + ov.ORB_H
    spots = {s[0]: s for s in fl.spots if s[7] == "name"}
    cut_spot, whole_spot = spots[ov._cased(long, "name")], spots[ov._cased(short, "name")]
    assert cut_spot[8] is not None and whole_spot[8] is None, (cut_spot[8], whole_spot[8])
    cx, cy = w / 2, sc.rest_pad
    image = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    cr = cairo.Context(image)
    cr.set_source_rgb(0, 0, 0)
    cr.paint()
    Camera.names(types.SimpleNamespace(sprites={}, probe=cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1))),
                 cr, sc, cx, cy, 1.0)
    image.flush()
    data, stride = bytes(image.get_data()), image.get_stride()

    def ink(x0, x1, y0, y1):
        """The brightest channel in that box, 0 to 255."""
        return max((data[y * stride + 4 * x + c] for y in range(max(0, y0), min(h, y1)) for x in range(max(0, x0),
                    min(w, x1)) for c in range(3)), default=0)
    for spot, cut in ((cut_spot, True), (whole_spot, False)):
        text, x, top, _a, _t, anchor, grow, kind, width, _ = spot
        geo = fl.geometry(text, grow, kind)
        sx, sy = fl.corner(geo, x, top, anchor)
        ix, iy, iw, ih = geo[0]
        left, ys = cx + sx + ix, (int(cy + sy + iy) - 2, int(cy + sy + iy + ih) + 3)
        if cut:
            end = left + width
            assert iw > width + fm.NAME_FADE and ink(math.ceil(end) + 1, w, *ys) == 0, "no ink past the room's end"
            body = ink(int(left), int(end - fm.NAME_FADE), *ys)
            assert body > 100 and ink(int(end - 4), math.ceil(end), *ys) < 0.35 * body, "it fades to its end"
        else:
            assert fl.tail(geo, sx, width) is None and ink(int(left + iw - 6), math.ceil(left + iw), *ys) > 60, "whole"
    snap = __import__("gi.repository.Gtk", fromlist=["Gtk"]).Snapshot()
    snap.append_color(Gdk.RGBA(red=0, green=0, blue=0, alpha=1), Graphene.Rect().init(0, 0, w, h))
    stub = types.SimpleNamespace(scene=sc, _name_textures={}, _probe_cr=cairo.Context(
        cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1)))
    ov.Overlay._flight_names(stub, snap, cx, cy, 1.0)
    renderer = Gsk.CairoRenderer()
    renderer.realize(None)
    texture = renderer.render_texture(snap.to_node(), Graphene.Rect().init(0, 0, w, h))
    renderer.unrealize()
    got, got_stride = Gdk.TextureDownloader.new(texture).download_bytes()
    got = got.get_data()
    worst = max(abs(got[y * got_stride + i] - data[y * stride + i]) for y in range(h) for i in range(4 * w) if i % 4 != 3)
    assert worst <= 24, f"Cairo and GSK differ by {worst}"
    # A cut name revealing (a pack's lettering): its grains stop at the cut, and both paths still draw it alike.
    revealing = cut_spot[:4] + (0.3,) + cut_spot[5:]
    fl.spots = []
    plain = fl.gl_rows(clock.t, 0.0)
    fl.spots = [revealing]
    grains = fl.gl_rows(clock.t, 0.0)[len(plain):]
    geo = fl.geometry(*revealing[:1], revealing[6], revealing[7])
    end = fl.corner(geo, revealing[1], revealing[2], revealing[5])[0] + geo[0][0] + revealing[8]
    assert grains and max(grains[0::11]) <= end, "no reveal grain past the cut"
    image = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    cr = cairo.Context(image)
    cr.set_source_rgb(0, 0, 0)
    cr.paint()
    Camera.names(types.SimpleNamespace(sprites={}, probe=stub._probe_cr), cr, sc, cx, cy, 1.0)
    image.flush()
    data = bytes(image.get_data())
    snap = __import__("gi.repository.Gtk", fromlist=["Gtk"]).Snapshot()
    snap.append_color(Gdk.RGBA(red=0, green=0, blue=0, alpha=1), Graphene.Rect().init(0, 0, w, h))
    ov.Overlay._flight_names(stub, snap, cx, cy, 1.0)
    renderer.realize(None)
    texture = renderer.render_texture(snap.to_node(), Graphene.Rect().init(0, 0, w, h))
    renderer.unrealize()
    got = Gdk.TextureDownloader.new(texture).download_bytes()[0].get_data()
    worst = max(abs(got[y * got_stride + i] - data[y * stride + i]) for y in range(h) for i in range(4 * w) if i % 4 != 3)
    assert worst <= 24 and max(data) > 0, f"a revealing cut name: Cairo and GSK differ by {worst}"
    # Renamed, its shown text cross-fades over 0.4 s: the old out, the new in, then the new alone.
    words = "Installer suites from a tagless clone now"
    feed(sc, {"flights": [dict(flight(0), name=words), dict(flight(1), name=short)]}, clock.t)
    b = fl.flock.bodies[flight(0)["id"]]
    run(0.2)
    names = {s[0]: s[3] for s in fl.spots if s[7] == "name"}
    assert b.shown != words and cut_spot[0] in names and ov._cased(b.shown, "name") in names, ("both, mid-fade", names)
    run(0.4)
    names = [s[0] for s in fl.spots if s[7] == "name"]
    assert cut_spot[0] not in names and ov._cased(b.shown, "name") in names, ("the new text alone", names)
    word_spot = next(s for s in fl.spots if s[0] == ov._cased(b.shown, "name"))
    foot = b.last[1] + b.low  # Where its name hangs from: on the orrery a hovered planet lifts, and its foot drops.
    # Hovered, that name goes out and its detail, which starts with the whole name, takes its place: drawn once.
    point(sc, clock.t, tid=flight(0)["id"])
    run(0.6)
    labels = [s for s in fl.spots if s[7] == "label"]
    assert not [s for s in fl.spots if s[7] == "name" and s[0] == word_spot[0]], "the shortened name is not drawn"
    assert " ".join(s[0] for s in labels).startswith(ov._cased(words, "label")), "the detail starts with the whole name"
    top = [fl.corner(fl.geometry(s[0], s[6], s[7]), s[1], s[2], s[5])[1] for s in (labels[0], word_spot)]
    shift = b.last[1] + b.low - foot
    assert abs(top[0] - top[1] - shift) < 2.0 and ov._cased(short, "name") in [s[0] for s in fl.spots], "in its place"


def check_early_landing():
    """A flight that lands, shown, before its first frame is drawn pours home with no fault."""
    sc, clock, run = live(view="always")
    run(1.0)
    feed(sc, {"flights": roster([0, 1, 5])}, clock.t)
    feed(sc, {"flights": roster([0, 1], landed=(5,))}, clock.t)
    assert sc.flights.flock.bodies["oak/t5"].last is None
    run(fm.UNWIND + fm.FLIGHT + fm.SETTLE + 0.3)  # It unwinds, then its ripple ends.
    assert sc.flights is not None and "oak/t5" not in sc.flights.flock.bodies
    point(sc, clock.t, on_loop=True)
    run(3.0)  # The always view folds and opens again with names.
    assert sc.flights.flock.landed and sc.flights.spots and all(
        "\u00b7" not in text for text, *_ in sc.flights.spots), "the main overlay draws no landed line"


def check_give_way():
    """Flights give way to the answer panel, but at rest on the desktop it holds the hover view open; on the main overlay
    a send fan holds the orrery, even one from a quiet turn."""
    sc, clock, run = live()
    opened(sc, clock, run)
    sc.flights_panel = True
    run(1.0)
    assert not sc.flights.visible() and sc.flights.boxes == [], "the answer panel"
    # At rest on the desktop the panel holds the hover view instead (Overlay._tick sets flights_card), with the pointer
    # gone to the panel; its close starts the view's close as a leave does.
    sc, clock, run = live()
    opened(sc, clock, run)
    sc.flights_card = True
    point(sc, clock.t)
    run(ov.VIEW_HOVER_GRACE + ov.DISPATCH_OUT + 0.5)
    assert sc.flights.out == 1.0 and sc.flights.boxes, "the open panel holds the view and its boxes"
    sc.flights_card = False
    run(ov.VIEW_HOVER_GRACE - 0.1)
    assert sc.flights.out == 1.0, "a leave's grace"
    run(ov.DISPATCH_OUT + 0.2)
    assert not sc.flights.visible() and sc.flights.boxes == [], "then a leave's close"
    sc, clock, run = live(view="always")
    run(1.0)
    assert sc.home and sc.flights.visible()
    feed(sc, {"state": "thinking"}, clock.t)  # A send as the turn starts: the fan anchors at the resting loop's height.
    feed(sc, {"send": [{"id": "k0", "name": NAMES[0], "flight": "oak/t0", "outcome": "pending"}]}, clock.t)
    run(1.0)
    assert sc.dispatch.rest_anchor and sc.dispatch_active(clock.t) and sc.flights.visible(), "a send fan"
    # The companion stage keeps its planets through a turn, but gives way to a diagram, and to a card or the stage's
    # own panel (Overlay._tick sets flights_panel for those).
    sc, clock, run = live(staged=True)
    run(1.0)
    assert sc.flights.visible(), "the stage shows its planets"
    assert sc.render_command({"diagram": {"graph": "a > b", "title": ""}}, clock.t).get("ok", True) is not False
    run(1.0)
    assert sc.form == "render" and not sc.flights.visible() and not sc.flights.spots, "a diagram on the stage"
    sc.render_command({"clear": True}, clock.t)
    sc.flights_panel = True
    run(1.0)
    assert not sc.flights.visible() and not sc.flights.spots, "a card or the stage's panel"


def check_land_again():
    """A flight that works again and lands again while its body still pours in keeps its landed line, on both
    surfaces; one first seen landed with no finished time gets its line too."""
    for staged in (True, False):
        sc, clock, run = live(staged=staged)
        if not staged:
            opened(sc, clock, run)
        flock, fid = sc.flights.flock, flight(0)["id"]
        feed(sc, {"flights": [flight(0, state="landed"), flight(1)]}, clock.t)
        run(0.2)
        feed(sc, {"flights": [flight(0), flight(1)]}, clock.t)  # Working again: its body keeps unwinding.
        run(0.8)
        assert fid not in flock.landed and flock.bodies[fid].finish_at is not None, "its line went, its body pours in"
        feed(sc, {"flights": [flight(0, state="landed"), flight(1)]}, clock.t)
        run(4.0)
        assert fid not in flock.bodies and fid in flock.landed, f"landed again: its line stays (staged={staged})"
        feed(sc, {"flights": [flight(0, state="landed"), flight(1), dict(flight(2, state="landed"), finished=None)]},
             clock.t)
        assert flight(2)["id"] in flock.landed, "first seen landed, with no finished time"


def check_give_way_hover():
    """On the stage a give-way shorter than the fade still ends the hover: the shortened name is lit again, no
    detail."""
    sc, clock, run = live(ids=(), staged=True)
    feed(sc, {"flights": [dict(flight(0), name=" ".join(NAMES[:4])), flight(1)]}, clock.t)
    run(2.0)
    fl = sc.flights
    b = fl.flock.bodies[flight(0)["id"]]
    shown = lambda: [s for s in fl.spots if s[7] == "name" and s[0] == ov._cased(b.shown, "name")]
    assert b.shown != b.name and shown(), "its name shows some of its words"
    point(sc, clock.t, tid=flight(0)["id"])
    run(0.6)
    assert fl.flock.hovered == flight(0)["id"] and not shown(), "hovered, it gives way to its detail"
    sc.flights_panel = True
    run(0.1)
    sc.flights_panel = False
    run(1.0)
    assert fl.visible() and fl.flock.hovered is None, "the give-way ends the hover"
    assert shown() and not fl.flock.details(clock.t), "lit again"


def check_small_words():
    """A shortened name drops a small word it would end on: its, through and the like."""
    flock = fm.Familiars(fm.OVERLAY, measure=lambda text: 10.0 * len(text))
    assert flock._shown("Feed reader keeps its place on reload", 370.0, 215.0)[0] == "Feed reader keeps"
    assert flock._shown("Pi agent answers through the relay", 340.0, 245.0)[0] == "Pi agent answers"
    word = " Installersuitesfromataglesscloneandtheparitygateagainstmains"
    assert flock._shown(word, 610.0, 150.0)[0] and flock._shown("Feed  reader keeps", 180.0, 100.0)[0], "never empty"


def check_room_change_height():
    """Landings that change the main overlay's name room while a body still unwinds (4 to 2, 7 to 5, and 4 to none
    live) leave the window's height sound: no fault, flights still on."""
    for n, lands in ((4, ((0,), (3,))), (7, ((0,), (6,))), (4, ((0, 1, 2), (3,)))):
        sc, clock, run = live(range(n))
        opened(sc, clock, run)
        stub = types.SimpleNamespace(scene=sc, bounds=(0, 0, 1920, 1440), top=0)
        landed = set()
        for group in lands:
            landed |= set(group)
            feed(sc, {"flights": [flight(k, state="landed" if k in landed else "working") for k in range(n)]}, clock.t)
            for _ in range(round(0.5 * FPS)):
                run(1 / FPS)
                ov.Overlay._flights_grow(stub)
        for _ in range(round(3.5 * FPS)):
            run(1 / FPS)
            ov.Overlay._flights_grow(stub)
        assert sc.flights is not None and not sc.flights_faulted, (n, lands)


def hover_survey(n, staged, young=None):
    """Each body hovered in turn among n (young on some, and on the stage four landed columns): (whole name, model
    line, nothing) counts, the least gap in px from a detail line's ink to another body, its own body, any young, a
    name, the loop, the hint or a landed column, and the bodies with no detail. Every detail line's ink stays inside
    the window (as grown, for a rest pad of 62 or 72 px on the main overlay); a shortened name shows exactly when its
    detail does not."""
    sc, clock, run = live(ids=(), staged=staged)
    feed(sc, {"flights": roster(range(n), young=young or {0: 3, 2: 2}, landed=tuple(range(n, n + 4)) if staged else ())},
         clock.t)
    if not staged:
        opened(sc, clock, run)
    run(3.0)
    fl = sc.flights
    flock = fl.flock
    counts, least, empty = [0, 0, 0], (1e9, None), []
    lx, ly = fm.LOOP_BOX
    hw, top, bottom = flock.stage.box
    if staged:
        y0, y1 = top, bottom
    else:
        grow = fl.extra_height()
        y0, y1 = max(top, -62.0), min(bottom + grow, LIFT + ov.ORB_H + grow - 72.0)
    for tid in [t for t in flock.bodies if t.startswith("oak/") and int(t[5:]) < n]:
        point(sc, clock.t, tid=tid)
        run(0.6)
        b = flock.bodies[tid]
        labels = [s for s in fl.spots if s[7] == "label" and s[6] == flock.stage.name_scale]
        texts = [s[0] for s in labels]
        cut = b.shown != b.name or b.cut is not None
        bare = lambda text: text.replace(" ", "")
        model = ov._cased(fm.model_label(b.model) or "", "label")
        if cut:
            want, k, got = bare(ov._cased(b.name, "label")), 0, ""
            while k < len(texts) and want.startswith(got + bare(texts[k])) and len(got) < len(want):
                got, k = got + bare(texts[k]), k + 1
            whole, rest = got == want, texts[k:]
        else:
            whole, rest = True, texts
        lit = any(s[7] == "name" and s[0] == ov._cased(b.shown, "name") for s in fl.spots)
        if cut:
            assert lit != bool(labels), ("a shortened name shows exactly when its detail does not", tid, lit, texts)
        counts[0] += whole and bool(labels or not cut)
        counts[1] += bool(model) and any(model in line for line in rest)
        counts[2] += not labels
        if not labels:
            empty.append(tid)
        others = [(-lx, flock.loop_y - ly, lx, flock.loop_y + ly, "loop")]
        if flock.stage.hint:
            hx, hy0, hy1 = flock.stage.hint
            others.append((-hx, flock.loop_y + hy0, hx, flock.loop_y + hy1, "hint"))
        others += [tuple(c[:4]) + ("landed",) for c in flock.landed_boxes() if c]
        for o in flock.bodies.values():
            if o.last is not None:
                r = fm.reach(o.plan) * o.last[3]
                whose = "own " if o is b else ""
                others.append((o.last[0] - r, o.last[1] - r, o.last[0] + r, o.last[1] + r, whose + "body"))
                others += [tuple(yg.box[:4]) + (whose + "young",) for yg in o.young if yg.slot is not None and yg.box]
        for s in fl.spots:
            geo = fl.geometry(s[0], s[6], s[7])
            sx, sy = fl.corner(geo, s[1], s[2], s[5])
            box = (sx + geo[0][0], sy + geo[0][1], sx + geo[0][0] + geo[0][2], sy + geo[0][1] + geo[0][3])
            if s[7] == "name" and s[0] != ov._cased(b.shown, "name"):
                cut = box[0] + s[8] if s[8] is not None else box[2]  # A cut name draws only to its cut.
                others.append((box[0], box[1], min(box[2], cut), box[3], "name"))
            elif s in labels:
                assert -hw <= box[0] and box[2] <= hw and y0 <= box[1] and box[3] <= y1, ("inside the window", tid, s[0],
                                                                                         box, (hw, y0, y1))
        for s in labels:
            geo = fl.geometry(s[0], s[6], s[7])
            sx, sy = fl.corner(geo, s[1], s[2], s[5])
            box = (sx + geo[0][0], sy + geo[0][1], sx + geo[0][0] + geo[0][2], sy + geo[0][1] + geo[0][3])
            for o in others:
                if o[4] == "own body" and box[3] > b.last[1]:
                    continue  # Below: in its name's own place, NAME_GAP under the body's foot; its own box counts above.
                least = min(least, (max(o[0] - box[2], box[0] - o[2], o[1] - box[3], box[1] - o[3]), o[4]))
        point(sc, clock.t)  # The pointer leaves.
        run(0.6)
    return counts, least, empty


def check_balanced_wrap():
    """A doing text that wraps to two lines leaves no word alone on its last line when a balanced wrap exists."""
    measure = lambda text: 10.0 * len(text)
    text = "Installer suites from a tagless clone pass"
    assert fm._wrap([text], 370.0, measure)[-1] == "pass", "unbalanced, one word is left alone"
    lines = fm._balanced(text, 370.0, measure)
    assert len(lines) == 2 and len(lines[-1].split()) > 1 and max(map(measure, lines)) <= 370.0, lines


def check_hover_survey():
    """Hovering each body at 3, 6 and 10 threads on both surfaces (young on two, four landed columns on the stage): at
    least as many as today show their whole name (the rest keep their name lit), every detail line stays inside the
    window, and none comes within 5 px of another body, any young, a name, the loop, the hint or a landed column."""
    # Some have no honest room (see details).
    whole = {False: {3: 3, 6: 6, 10: 7, 15: 6}, True: {3: 3, 6: 6, 10: 9}}  # The main overlay's orrery at 15: 6.
    for staged in (False, True):
        # At 15 the main window has grown. The named check hovers the main overlay at 15 (the core hovers the stage at
        # 6); the sweep, every count on both.
        for n in ((3, 6, 10) + (() if staged else (15,))) if SWEEP else () if staged else (15,):
            counts, least, _ = hover_survey(n, staged)
            print("hover", "stage" if staged else "main", n, "whole name, model line, nothing:", counts,
                  "least gap", round(least[0], 1), "to", least[1], flush=True)
            assert counts[0] >= whole[staged][n] and least[0] >= 5.0, (staged, n, counts, least)


def check_theme_wraps():
    """A body named "PR 42 API" with a mixed-case doing text, hovered with a pack that uses capitals,
    then turned light through Overlay._set_theme: on both surfaces its detail is a fresh wrap in the new
    lettering, never the old one's kept wraps."""
    area = types.SimpleNamespace(queue_draw=lambda: None)
    stub = types.SimpleNamespace(_caption_key=None, area=area, caption_area=area, _theme_shown="dark",
                                 _stage_context=lambda: None)
    words = "Installer suites from a tagless clone and the parity gate against main pass".split()
    for staged in (False, True):
        sc, clock, run = live(ids=(), staged=staged)
        assert ov._cased("Astra · <1m", "label") == "Astra · <1m"
        ov._use_pack_text({"text": {"label": {"case": "upper"}}})
        assert ov._cased("a", "label") == "A", "the pack letters labels in capitals"
        stub.scene, differ = sc, 0
        for k in range(4, len(words) + 1):  # Some of these take two lines in capitals and one as written.
            fs = [dict(flight(0), name="PR 42 API", doing=" ".join(words[:k])), flight(1), flight(2)]
            feed(sc, {"flights": fs}, clock.t)
            if k == 4:
                run(2.0)  # Born and seated.
            if not staged and not sc.flights.hover_on:
                opened(sc, clock, run)
                in_front(sc, run)
            point(sc, clock.t, tid=flight(0)["id"])
            run(0.8)
            flock = sc.flights.flock
            dark = [d[:3] for d in flock.details(clock.t)]
            try:
                ov.Overlay._set_theme(stub, "light")
                run(0.2)
                got = [d[:3] for d in flock.details(clock.t)]
                flock._wraps = (None, {})
                assert got and got == [d[:3] for d in flock.details(clock.t)], ("a fresh wrap in the new lettering",
                                                                                 staged, k, got)
                differ += [d[0] for d in got] != [d[0] for d in dark]
            finally:
                ov.Overlay._set_theme(stub, "dark")
        ov._use_pack_text(sc.pack)
        assert differ, ("some doing text wraps otherwise in the new lettering", staged)


def check_wide_words():
    """Hovered at 3 threads on both surfaces, a 200 character word (and, in the sweep, a 72), and an 80 character word
    then "fix"; and at 10 threads the 200 character word on the lowest body. The stage shows the whole name at 3, and at
    least a first part on its lowest body at 10. The main overlay shows the whole name, a first part of more than one
    word or piece holding at least what the name shows, or leaves the name lit; never both, never neither. Every detail
    line stays inside the window. A name of only spaces raises nothing."""
    long = "Installersuitesfromataglesscloneandtheparitygateagainstmainandthephonebundle" * 3
    outcomes = []
    for staged in (False, True):
        sweep = ((3, long[:72]),) if SWEEP else ()
        for n, name in sweep + ((3, long[:200]), (3, long[:80] + " fix"), (10, long[:200])):
            sc, clock, run = live(ids=(), staged=staged)
            feed(sc, {"flights": [flight(k) for k in range(n)]}, clock.t)
            if not staged:
                opened(sc, clock, run)
            run(2.0)
            fl = sc.flights
            low = max((o for o in fl.flock.bodies.values() if o.last), key=lambda o: o.last[1]) if n == 10 else None
            k0 = int(low.tid[5:]) if low else 0
            feed(sc, {"flights": [dict(flight(k), name=name) if k == k0 else flight(k) for k in range(n)]}, clock.t)
            run(2.0)
            b = fl.flock.bodies[flight(k0)["id"]]
            point(sc, clock.t, tid=b.tid)
            run(0.8)
            spots = [s for s in fl.spots if s[7] == "label" and s[6] == fl.flock.stage.name_scale]
            labels = [s[0] for s in spots]
            model = ov._cased(fm.model_label(b.model), "label")
            head = labels[:next((k for k, line in enumerate(labels) if model in line), len(labels))]
            want, at = ov._cased(name, "label"), 0
            for line in head:  # Lines break between words (a space) or inside a word (none): nothing is dropped.
                at += 1 if want[at:at + 1] == " " and not want[at:].startswith(line) else 0
                assert want[at:].startswith(line), ("the name's own letters, in order", staged, n, len(name), head)
                at += len(line)
            lit = any(s[7] == "name" and s[0] == ov._cased(b.shown, "name") for s in fl.spots)
            assert lit != bool(labels), ("the name or its detail, never both, never neither", staged, n, lit, labels)
            shown = ov._cased(b.shown, "label")
            if head and at == len(want):
                outcome = "whole"
            elif head:
                assert len(head) > 1 or " " in head[0], ("a first part of more than one piece", staged, n, head)
                least = len(shown) if b.cut is None else len(fm._letters(b.shown, b.cut, fl.flock.measure, 1, False)[0])
                assert at >= least, ("no less than the name shows", staged, n, head, b.shown)
                outcome = "first part"
            else:
                outcome = "lit name"
            if staged:  # The stage's lowest of 10 has no room for 4 lines. The main overlay may show any of the three.
                assert outcome == "whole" if n == 3 else outcome != "lit name", (staged, n, len(name), outcome)
            hw, top, bottom = fl.flock.stage.box
            grow = 0.0 if staged else fl.extra_height()
            y0, y1 = (top, bottom) if staged else (max(top, -62.0), min(bottom + grow, LIFT + ov.ORB_H + grow - 72.0))
            for s in spots:
                geo = fl.geometry(s[0], s[6], s[7])
                sx, sy = fl.corner(geo, s[1], s[2], s[5])
                box = (sx + geo[0][0], sy + geo[0][1], sx + geo[0][0] + geo[0][2], sy + geo[0][1] + geo[0][3])
                assert -hw <= box[0] and box[2] <= hw and y0 <= box[1] and box[3] <= y1, ("inside the window", staged, n,
                                                                                         s[0], box, (hw, y0, y1))
            outcomes.append(f"{'stage' if staged else 'main'} {n}/{len(name)}: {outcome}")
    print("wide words hovered:", "; ".join(outcomes), flush=True)
    sc, clock, run = live(ids=(0, 1, 2))
    opened(sc, clock, run)
    flock = sc.flights.flock
    flock.bodies[flight(0)["id"]].name = "   "
    flock.hover(flight(0)["id"])
    for _ in range(30):
        clock.t += 1 / FPS
        flock.step(clock.t)
        flock.names(clock.t)
        flock.details(clock.t)


def grains(slot, used):
    """The pool indices a body's or moon's slot holds: one run (its start), or a list of (start, count) runs."""
    runs = slot if isinstance(slot, list) else [(slot, used[slot])]
    return [k for start, count in runs for k in range(start, start + count)]


def lit_and_bodied(sc, clock, run, n, why):
    """Rook's own dust is lit, and every one of the n threads has a seated, drawn body."""
    run(1.5)
    if not sc.flights_staged:
        opened(sc, clock, run)
    run(1.5)
    depth = [b for _, _, b in goals(sc).values()]
    assert sc.swarm_vis > 0.99 and sum(depth) / len(depth) > 0.2, (why, "Rook's own dust is lit")
    flock = sc.flights.flock
    bodies = [b for b in flock.bodies.values() if b.finish_at is None]
    assert len(bodies) == n and all(b.slot is not None and b.last is not None for b in bodies), (why, "every body")
    rows, used = flock.rows(clock.t), dict(flock.pool.used)
    assert all(max(rows[11 * k + 2] for k in grains(b.slot, used)) > 0.05 for b in bodies), (
        why, "every body draws")


def check_bodies():
    """Fifteen threads all have bodies, on the main overlay (and, in the sweep, on the stage: the model's core has
    the stage at 15, and check_hidden_paths the stage lit)."""
    for staged in (False, True) if SWEEP else (False,):
        sc, clock, run = live(range(15), staged=staged)
        lit_and_bodied(sc, clock, run, 15, "stage" if staged else "main")


def check_hidden_paths():
    """The overlay starts dark with a list, then dark ends; hidden, the monitors change twice, then it shows; it comes
    back from hidden with reports queued. While hidden the overlay steps nothing (Overlay._tick returns early). In each,
    on both surfaces, Rook's own dust is lit and every thread has a body."""
    for staged in (False, True):
        sc, clock, run = live((), staged=staged)
        feed(sc, {"dark": True}, clock.t)
        feed(sc, {"flights": roster(range(6))}, clock.t)
        sc.flights_hidden, clock.t = True, clock.t + 40.0
        feed(sc, {"dark": False}, clock.t)
        sc.flights_hidden = False
        lit_and_bodied(sc, clock, run, 6, "dark start")
        sc, clock, run = live(range(6), staged=staged)
        sc.flights_hidden = True
        run(1 / FPS)
        win = types.SimpleNamespace(get_visible=lambda: False, set_visible=lambda _v: None)
        stub = types.SimpleNamespace(win=win, scene=sc, _place=lambda _why: None, monitor=None, left=0, top=0,
                                     _rail_push=lambda _p: None, _rail_cancel_remap=lambda: None)
        for _ in range(2):
            ov.Overlay._replace(stub, "the monitors changed")
            clock.t += 0.3
        sc.flights_hidden = False
        lit_and_bodied(sc, clock, run, 6, "replaced twice while hidden")
        sc, clock, run = live(range(6), staged=staged)
        sc.flights_hidden = True
        run(1 / FPS)
        for k in (0, 0, 3):
            feed(sc, pulse(k, "in"), clock.t)
            clock.t += 0.5
        sc.flights_hidden = False
        assert len(sc.flights.flock.hits) == 3, "the reports queued while hidden still land"
        lit_and_bodied(sc, clock, run, 6, "back from hidden with reports queued")
        sc, clock, run = live(range(6), staged=staged)
        sc.flights_hidden = True
        run(1 / FPS)
        for why in ("hidden", "dark"):  # Neither steps the scene, so the model's own step prunes nothing.
            if why == "dark":
                feed(sc, {"dark": True}, clock.t)
            for k in range(200):
                feed(sc, pulse(k % 6, "in"), clock.t)
                feed(sc, pulse(k % 6, "out"), clock.t)
                clock.t += 0.5
            flock = sc.flights.flock
            most = max(len(b.attend) for b in flock.bodies.values())
            assert len(flock.beams) < 12 and len(flock.hits) < 12 and most < 12, f"200 pulses {why} stay bounded"


def goals(sc):
    """This frame's place and brightness goal of each drawn grain, by index: what the springs (on the chip, as live,
    or in Python) pull it to, and the light it draws at."""
    if not sc.springs_on_gpu:
        return {i: (sc.x[i], sc.y[i], sc.depth[i]) for i in sc.idx}
    g = sc.spring_steps[-1][8]
    return {i: (g[4 * k], g[4 * k + 1], g[4 * k + 2]) for k, i in enumerate(sc.idx)}


def twin_frame(run, rrun, sc, ref):
    """One frame of a scene and its reference twin: both rows, and each grain's goals, checked not to move."""
    rows, rrows = run(1 / FPS), rrun(1 / FPS)
    g, r = goals(sc), goals(ref)
    assert max(max(abs(g[i][0] - r[i][0]), abs(g[i][1] - r[i][1])) for i in g) <= 0.5, "no grain moves"
    return rows, rrows, {i: g[i][2] / r[i][2] if r[i][2] > 0.0 else 1.0 for i in g}


def loop_u(sc, now):
    """Each drawn grain's place along the resting loop, 0 to 1, as the loop's targets put it (u = a / 2 pi)."""
    points, tau = ov._form("loop"), 2 * math.pi
    flow = now * tau / ov.LOOP_PERIOD
    return {i: (points[i][0] + flow) / tau % 1.0 for i in sc.idx}


def check_pulses():
    """A report ("in") flies a pulse from the planet to the loop, and a shimmer runs both ways round the loop from where
    it lands: brightness only, no loop grain moves. A send ("out") draws nothing new. A twin scene with no pulse is the
    reference."""
    (sc, clock, run), (ref, rclock, rrun) = live(), live()
    for s, c, r in ((sc, clock, run), (ref, rclock, rrun)):
        opened(s, c, r)
    feed(sc, pulse(0, "out"), clock.t)
    assert run(0.3) == rrun(0.3) and goals(sc) == goals(ref) and not sc.flights.flock.hits, "a send draws nothing"
    feed(sc, pulse(0, "in"), clock.t)
    u0, hit = sc.flights.flock.hits[0][:2]
    flew, spread = False, []
    while clock.t < hit + 1.0:
        rows, rrows, light = twin_frame(run, rrun, sc, ref)
        flew |= clock.t < hit and len(rows) > len(rrows)
        if clock.t >= hit:
            u = loop_u(sc, clock.t)
            lit = [(u[i] - u0 + 0.5) % 1.0 - 0.5 for i in sc.idx if light[i] > 1.03]
            peak = max(sc.idx, key=lambda i: light[i])
            spread.append((clock.t - hit, lit, (u[peak] - u0 + 0.5) % 1.0 - 0.5))
    assert flew, "the pulse flies before it lands"
    t, lit, peak = spread[0]
    assert t < 1.5 / FPS and lit and abs(peak) < 0.06, "it starts at the hit point"
    reach = [(t, min(lit), max(lit)) for t, lit, _ in spread if lit and t < 0.5]
    assert all(lo < -0.1 and hi > 0.1 for t, lo, hi in reach if t > 0.1), "it runs both ways"
    assert reach[-1][2] - reach[-1][1] > reach[0][2] - reach[0][1] + 0.3, "and travels"
    assert not [lit for t, lit, _ in spread if t > fm.SHIMMER_TIME + 0.05 and lit], "then it is gone"


def check_form_shimmer():
    """A report during a send or while Rook speaks brightens that form's own grains, moves none, and draws no loop and
    no pulse while Rook speaks: the flights give way to the turn, but a send holds the orrery round it. Each frame's targets are taken again with no hit live, as the
    reference."""
    send = [{"state": "thinking"}, {"activity": "t3_thread_send"},
            {"send": [{"id": "k5", "name": NAMES[5], "flight": "oak/t5", "outcome": "pending"}]}]
    for msgs in ([{"state": "speaking"}], send):
        sc, clock, run = live()
        for m in msgs:
            feed(sc, m, clock.t)
        run(1.5)
        flock = sc.flights.flock
        assert sc.form != "loop" and sc.flights.visible() == (msgs is send), msgs[0]
        feed(sc, pulse(0, "in"), clock.t)
        hit, brighter = flock.hits[0][1], 0
        while clock.t < hit + 0.6:
            run(1 / FPS)
            assert msgs is send or sc.flights.gl_rows(clock.t, 0.0) == [], "no ghost loop and no pulse"
            tx, ty, tb = sc._targets(sc.form, clock.t)
            assert all(abs(tb[i] - g[2]) < 1e-9 for i, g in goals(sc).items()), "the frame drew these targets"
            hits, flock.hits = flock.hits, []
            rx, ry, rb = sc._targets(sc.form, clock.t)
            flock.hits = hits
            assert max(max(abs(tx[i] - rx[i]), abs(ty[i] - ry[i])) for i in sc.idx) <= 0.5, "no grain moves"
            brighter = max(brighter, sum(1 for i in sc.idx if tb[i] > 1.05 * rb[i]))
        assert brighter >= 20, (sc.form, "the form's own grains shimmer")


def check_ask_and_land():
    """Asking stops the planet's spin and it breathes; a landed planet leaves nothing once it has unwound into the loop."""
    sc, clock, run = live((0, 1, 2))
    opened(sc, clock, run)
    feed(sc, {"flights": roster((0, 1, 2), asking=(1,))}, clock.t)
    run(1.5)
    flock = sc.flights.flock
    asker, others = flock.bodies["oak/t1"], [flock.bodies["oak/t0"], flock.bodies["oak/t2"]]
    breath = []
    for _ in range(FPS):
        run(1 / FPS)
        breath.append(asker.breath(clock.t))
        assert asker.rate == 0.0 and min(b.rate for b in others) > 0.5, "the asker holds still, the others spin"
    assert max(breath) - min(breath) > 0.1, "and it breathes"
    feed(sc, {"flights": roster((1, 2), asking=(1,), landed=(0,))}, clock.t)
    run(flock.bodies["oak/t0"].finish_at + fm.RETURN + 0.1 - clock.t)  # It unwinds from the moment its last pulse lands.
    b, rows, used = flock.bodies.get("oak/t0"), flock.rows(clock.t), dict(flock.pool.used)
    slots = [] if b is None else [s for s in [b.slot] + [y.slot for y in b.young] if s is not None]
    assert all(rows[11 * k + 2] < 0.005 for s in slots for k in grains(s, used) if 11 * k < len(rows)), "nothing left"


def check_faults():
    """A fault in a list, a pulse, the pointer or the names turns flights off, and the rest of the message and the
    frame go on."""
    def boom(*_args):
        raise RuntimeError("a test fault")
    for message in ({"flights": roster([0])}, {"flight_pulse": {"id": "oak/t0", "way": "in"}}):
        sc, clock, run = live()
        sc.flights.apply = sc.flights.pulse = boom
        feed(sc, dict(message, activity="t3_thread_send"), clock.t)
        assert sc.flights is None and sc.activity == "t3_thread_send", f"{list(message)[0]}: contained"
    sc, clock, run = live()
    sc.flights.pointer = boom
    stub = types.SimpleNamespace(scene=sc, answer="", companion_stage=None, _on_loop=lambda x, y: True,
                                 _flights_at=lambda x, y: (0.0, 0.0))
    ov.Overlay._loop_pointer(stub, 10, 10)
    assert sc.flights is None, "the pointer: contained"
    sc, clock, run = live()
    ov.Overlay._append_flight_names(types.SimpleNamespace(scene=sc, _flight_names=boom), None, 0.0, 0.0, 1.0)
    assert sc.flights is None and run(0.1) == [], "the names: contained"
    feed(sc, {"flights": roster([0, 1])}, clock.t)
    assert sc.flights is None, "flights stay off after a fault until the overlay restarts"


def in_front(sc, run, angles=None):
    """Behind the loop on the orrery, or at a crescent's ends, a planet shows no name: a case about names turns every
    planet to the front, or to these angles of the drawn orbit (0 straight below the loop)."""
    flock = sc.flights.flock
    st = flock.stage
    if st in fm.MAIN_ORBITS:
        for i, b in enumerate(flock.bodies.values()):
            th = angles[i] if angles else -1.0 + 2.0 * (i + 0.5) / len(flock.bodies)
            b.theta = b.seat = b.seat_from = 0.5 * fm.math.sin(th) / fm.math.sin(st.arc) * fm.TAU if st.arc else th
        run(1.0)


def opened(sc, clock, run):
    point(sc, clock.t, on_loop=True)
    run(1.5)
    assert sc.flights.visible() and sc.flights.boxes and sc.flights.hover_on


def check_hover_ends():
    """No leave may come on Wayland: the hover ends, and the region shrinks, when the stage toggles, when flights give
    way, and at once when the overlay hides. On the stage, a turn takes no body's box."""
    sc, clock, run = live()
    opened(sc, clock, run)
    sc.flights_staged = True
    run(0.1)
    assert not sc.flights.hover_on, "a stage toggle ends the hover"
    sc, clock, run = live()
    opened(sc, clock, run)
    sc.flights_hidden = True
    run(1 / FPS)
    assert sc.flights.boxes == [] and not sc.flights.hover_on, "hiding drops the boxes on the same tick"
    sc.flights_hidden = False
    run(ov.VIEW_HOVER_GRACE + 1.5)
    assert not sc.flights.visible() and sc.flights.boxes == [], "and the view does not come back on its own"
    sc, clock, run = live()
    opened(sc, clock, run)
    feed(sc, {"state": "thinking"}, clock.t)
    run(0.1)
    assert not sc.flights.hover_on, "a turn ends the hover"
    sc, clock, run = live(staged=True)
    run(1.5)
    assert sc.flights.boxes, "the stage shows its bodies' boxes"
    stage = types.SimpleNamespace(centre=lambda _t: (770.0, 360.0), zoom=1.0, caption_rect=lambda _s: None)
    feed(sc, {"state": "thinking"}, clock.t)
    run(0.05)
    assert len(rects(sc, stage)) == 1, "a turn on the stage takes no body's box"


# The named cases, in the order they run. The named check runs CASES_APART in a child process beside its own (and
# beside the model's core), so its wall time is about the longest of the three; the two groups cost about the same.
# Each case builds its own scene and restores any module value it changes, so none relies on another.
CASES = (check_pulses, check_form_shimmer, check_ask_and_land, check_bodies, check_hidden_paths, check_hover_ends,
         check_faults, check_give_way, check_pool, check_early_landing, check_landed_lines, check_landed_stacks,
         check_stage_foot, check_window_height, check_grow_bounded, check_name_cut, check_land_again,
         check_give_way_hover, check_small_words, check_room_change_height, check_wide_words, check_theme_wraps,
         check_hover_survey, check_balanced_wrap, check_bounded, check_reused_ids, check_name_cache, check_long_name,
         check_answers, check_list_edges, check_strand_birth, check_wake_send, check_launch_ten, check_launch_retry,
         check_crescent_wrap, check_orrery_spiral)
CASES_APART = {"check_faults", "check_early_landing", "check_landed_lines", "check_landed_stacks", "check_stage_foot",
               "check_window_height", "check_grow_bounded", "check_name_cut", "check_land_again", "check_small_words",
               "check_wide_words", "check_balanced_wrap", "check_bounded", "check_long_name", "check_list_edges",
               "check_strand_birth", "check_wake_send", "check_launch_ten", "check_launch_retry"}

if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a not in ("--light", "--2x")]
    mode = args[0]
    if mode in ("check", "sweep"):
        SWEEP = mode == "sweep"
        check()
    elif mode == "cases":  # The named check's CASES_APART, in a child process of check.
        fc.setup_engine()
        run_cases([c for c in CASES if c.__name__ in CASES_APART])
    elif mode == "perf":
        print(json.dumps(perf(tuple(int(a) for a in args[1:]) or (0, 3, 6, 10, 20)), indent=1))
    else:
        out = os.path.abspath(args[1])
        os.makedirs(out, exist_ok=True)
        at = [float(a) for a in args[2:]]
        {"hover": lambda: hover(out, at), "always": lambda: always(out, at), "stage": lambda: stage(out, at),
         "sheet": lambda: sheet(out), "gsk": lambda: gsk(out), "families": lambda: families(out),
         "births": lambda: births(out), "planets": lambda: planets(out, at),
         "clip": lambda: clip(out)}[mode]()
