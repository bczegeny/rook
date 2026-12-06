"""Stills, clips and tick times of the live flights (FlightsState in overlay.py), captured offscreen as
docs/banner/capture.py does: the overlay's real Scene, CompanionStage and dust engine in a surfaceless EGL context, so
no window opens. A scripted list goes in as JSON lines through Scene.handle, the path the overlay's stdin takes, and the
pointer through FlightsState.pointer, the call the overlay's loop hover makes.

Run from the repo root, under scripts/capped with scratch XDG folders and no display (see AGENTS.md):
  /usr/bin/python desktop/flights_capture.py main OUT [T ...]   six threads, the hover view opening and closing
  /usr/bin/python desktop/flights_capture.py stage OUT [T ...]  six threads on the companion stage
  /usr/bin/python desktop/flights_capture.py perf               Python tick times at 0, 3, 6 and 10 threads
With T, only stills at those seconds; without, every frame at 60 fps as fNNNN.png.
"""
import json
import math
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cairo  # noqa: E402
import familiars_capture as fc  # noqa: E402  (the windowless GL context and engine set-up)
import overlay as ov  # noqa: E402

FPS = 60
REST_PAD, LIFT = 72, 172  # The resting loop and the working canvas on a 1440 px tall monitor, as _placement gives.
FAMILIES = [("claudeAgent", "claude-opus-5-5"), ("antigravity", "gemini-3-pro"), ("codex", "gpt-6.2-sol"),
            ("herdr", None), ("claudeAgent", "claude-fable-5-2"), ("pi", None), ("codex", "gpt-6.1-terra"),
            ("antigravity", "claude-opus-5-5"), ("claudeAgent", "claude-haiku-5-5"), ("herdr", None)]
NAMES = ["Tech", "Neon Review", "Feed", "Herdr Pane", "Landing Page", "Pi Agent", "Parity Gate", "Docs Pass",
         "Voice Takes", "Night Build"]


def flight(k, state="working", young=0):
    agent, model = FAMILIES[k % len(FAMILIES)]
    now = round(time.time())
    return {"id": f"oak/t{k}", "name": NAMES[k % len(NAMES)], "agent": agent, "model": model, "machine": "oak",
            "state": state, "since": now - 600 * (k + 1), "finished": now - 60 * k if state == "landed" else None,
            "doing": f"{NAMES[k % len(NAMES)]} work", "children": [
                {"id": f"oak/t{k}c{c}", "name": f"Helper {c}", "model": model, "state": "working", "since": now,
                 "doing": "A subagent"} for c in range(young)]}


def roster(n, asking=(), young=None, landed=()):
    young = young or {}
    return [flight(k, "asking" if k in asking else "working", young.get(k, 0)) for k in range(n)] + [
        flight(k, "landed") for k in landed]


class Camera:
    """One windowless frame: w x h logical px at scale; draw() puts the engine's dust and the labels in an image."""
    def __init__(self, w, h, scale):
        self.w, self.h, self.scale = w, h, scale
        self.ctx = fc.egl_context()
        self.ctx.make_current()
        self.gl = ov._DustGL(None, self.ctx)
        W, H = round(w * scale), round(h * scale)
        self.pixels = bytearray(W * H * 4)
        import ctypes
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

    def draw(self, sc, centre, k=1.0):
        """The frame as an RGB image. centre is the working centre in units of k logical px (the stage's zoom)."""
        cx, cy = centre
        self.gl.draw_main(sc, self.w / k, self.h / k, centre, self.scale * k, sc.main_scrim(self.scale * k, cx, cy))
        dust = cairo.ImageSurface.create_for_data(self.pixels, cairo.FORMAT_ARGB32, self.W, self.H, self.W * 4)
        image = cairo.ImageSurface(cairo.FORMAT_RGB24, self.W, self.H)
        cr = cairo.Context(image)
        cr.set_source_surface(dust, 0, 0)
        cr.paint()
        cr.scale(self.scale * k, self.scale * k)
        sc._label(cr, cx, cy)
        sc.draw_dispatch_overlay(cr, cx, cy, sc.last)
        self.names(cr, sc, cx, cy + sc.rest_y_offset(), self.scale * k)
        return image

    def names(self, cr, sc, cx, cy, scale):
        """The flights' names as the overlay's _append_flight_names lays them, in Cairo."""
        fl = sc.flights
        for text, x, top, alpha, t_r, anchor, grow in fl.spots if fl is not None else ():
            key = (text, scale, grow)
            if key not in self.sprites:
                self.sprites[key] = ov._lettering_sprite(self.probe, text, scale, "name", None, grow)[0]
            sprite, geo = self.sprites[key], fl.geometry(text, grow)
            sx, sy = fl.corner(geo, x, top, anchor)
            px, py = round((cx + sx) * scale) / scale, round((cy + sy) * scale) / scale
            cr.set_source_surface(sprite, px, py)  # The sprite carries its own device scale.
            if 0.0 <= t_r < ov.REVEAL_SECONDS:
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
    return sc


def stage_scene():
    st = ov.CompanionStage()
    sc = ov.Scene(0.0)
    sc.lift, sc.rest_pad, sc.monitor_width = round(st.horizon()) - ov.ORB // 2, round(st.horizon()), st.w
    sc.flights_staged = True
    return st, sc


def run(cam, sc, script, length, out, at, tag, stage=None, hover=()):
    """Step at 60 fps from 0 to length; feed each (t, message) as it comes; write the wanted frames."""
    script = sorted(script, key=lambda s: s[0])
    hover = sorted(hover)
    frames = round(length * FPS)
    wanted = {round(a * FPS) for a in at} if at else set(range(frames))
    sc.spring_back = lambda: cam.gl.read_springs(sc)
    began = time.perf_counter()
    for step in range(frames):
        now = step / FPS
        while script and script[0][0] <= now:
            feed(sc, script.pop(0)[1], now)
        while hover and hover[0][0] <= now:
            on = hover.pop(0)[1]
            sc.rest_hint = on  # As _loop_pointer sets it when there is a last answer.
            if sc.flights is not None:
                sc.flights.pointer(on, now)
        if stage is not None:
            stage.step(sc, now)
        sc.spring_gl = True
        if sc.springs_on_gpu:
            cam.gl.follow(sc)
        sc.step(now)
        if stage is not None:
            k = stage.zoom
            (bx, by, bw, bh), centre = stage.box(now, cam.scale, wide=True)
            if sc.flights is not None:
                sc.flights.stage_rect = (-centre[0], -centre[1], stage.w / k, stage.h / k)
        else:
            k, centre = 1.0, (cam.w / 2, sc.lift + ov.ORB / 2)
        if step not in wanted:
            sc.dispatch_gl_rows(now)  # The draw's Python side, so the model's state stays as a real frame leaves it.
            continue
        image = cam.draw(sc, centre, k)
        image.write_to_png(os.path.join(out, f"{tag}{now:05.2f}.png" if at else f"f{step:04d}.png"))
    print(f"{tag}: {frames} frames in {time.perf_counter() - began:.1f} s")


def main(out, at):
    fc.setup_engine()
    cam = Camera(ov.WIDTH, LIFT + ov.ORB_H, 1.0)
    sc = main_scene()
    script = [(0.0, {"state": "ready"}), (0.0, {"flights_view": "hover"}),
              (0.5, {"flights": roster(6, young={0: 3, 2: 2, 3: 1})}),
              (4.0, {"flights": roster(6, asking=(1,), young={0: 3, 2: 2, 3: 1})})]
    run(cam, sc, script, 9.5, out, at, "main", hover=[(1.5, True), (6.0, False)])
    cam.close()


def stage(out, at):
    fc.setup_engine()
    st, sc = stage_scene()
    cam = Camera(st.w, st.h, 1.0)
    live = roster(6, asking=(1,), young={0: 3, 2: 2, 3: 1}, landed=(7, 8))
    script = [(0.0, {"state": "ready"}), (0.0, {"flights": live}),
              (4.0, {"flights": live[:5] + [dict(live[5], state="landed", finished=round(time.time()))] + live[6:]})]
    run(cam, sc, script, 9.0, out, at, "stage", stage=st)
    cam.close()


def perf():
    """The Python side of a tick (the stage's step, the scene's step and the draw's rows) at 0, 3, 6 and 10
    threads, with three, two and one young on the first three, on the main overlay (hover open) and the stage."""
    fc.setup_engine()
    cam = Camera(ov.WIDTH, LIFT + ov.ORB_H, 1.0)  # The springs run on the GL context, as live.
    result = {}
    for surface in ("main", "stage"):
        for n in (0, 3, 6, 10):
            st, sc = stage_scene() if surface == "stage" else (None, main_scene())
            sc.spring_back = lambda sc=sc: cam.gl.read_springs(sc)
            feed(sc, {"state": "ready"}, 0.0)
            if n:
                feed(sc, {"flights": roster(n, asking=(1,), young={0: 3, 2: 2, 3: 1})}, 0.0)
            if sc.flights is not None and surface == "main":
                sc.flights.pointer(True, 0.0)
            ticks = []
            for step in range(round(14 * FPS)):
                now = step / FPS
                began = time.perf_counter()
                if st is not None:
                    st.step(sc, now)
                sc.spring_gl = True
                if sc.springs_on_gpu:
                    cam.gl.follow(sc)
                sc.step(now)
                if st is not None and sc.flights is not None:
                    k = st.zoom
                    centre = st.box(now, 1.0, wide=True)[1]
                    sc.flights.stage_rect = (-centre[0], -centre[1], st.w / k, st.h / k)
                rows = sc.dispatch_gl_rows(now)
                if step >= 4 * FPS:  # After the births and the open have settled.
                    ticks.append(1000 * (time.perf_counter() - began))
            ticks.sort()
            fl = sc.flights
            share = sorted(fl.flock.tick_ms[-len(ticks):]) if fl is not None and fl.flock.tick_ms else [0.0]
            result[f"{surface} {n}"] = {"tick_mean": round(sum(ticks) / len(ticks), 3),
                                        "tick_p95": round(ticks[int(0.95 * len(ticks))], 3),
                                        "model_rows_mean": round(sum(share) / len(share), 3),
                                        "grains": len(rows) // 11}
            print(surface, n, result[f"{surface} {n}"], flush=True)
    cam.close()
    return result


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "perf":
        print(json.dumps(perf(), indent=1))
    else:
        out = os.path.abspath(sys.argv[2])
        os.makedirs(out, exist_ok=True)
        {"main": main, "stage": stage}[mode](out, [float(a) for a in sys.argv[3:]])
