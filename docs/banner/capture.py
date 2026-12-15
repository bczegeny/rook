"""The README banner (docs/banner/banner.webp and banner-dark.webp), rendered offscreen by live Rook's own path.

Rook rests on the infinity loop, listens on the helix, thinks as the chess rook, and launches six threads, one per
coding agent: a Big Bang spawns six named planets that orbit it, they fold home, and the loop rests again. The
overlay's Scene takes the daemon's own messages and drives the Rust library through _NativeDust, as on the desktop,
so the loop, planets, moons, trails and names are live Rook's. The Orrery is Peek's full ring (Peek with room on
every side), drawn at scale 1, as on a 1x monitor. No window opens: GL runs in a surfaceless EGL context.

Build the library first (cargo build --release --lib in scripts/particles), then, from the repo root:
  ROOK_PARTICLES_LIB=LIB /usr/bin/python docs/banner/capture.py OUT_DIR           every frame, then OUT_DIR/banner.webp,
                                                        banner-dark.webp, preview-dark.mp4 and preview-light.mp4
  ROOK_PARTICLES_LIB=LIB /usr/bin/python docs/banner/capture.py OUT_DIR 6.0 9.5   only the frames at those seconds
LIB is the built librook_particles.so's absolute path. Use scratch XDG folders. Then copy both WebP files here.
"""
import os
import subprocess
import sys

import gi
import gi.repository

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "desktop"))
# No window opens here. Without Gtk4LayerShell installed, skip its version check so the overlay module imports.
require = gi.require_version
try:
    require("Gtk4LayerShell", "1.0")
except ValueError:
    gi.repository.Gtk4LayerShell = None
    gi.require_version = lambda name, v: None if name == "Gtk4LayerShell" else require(name, v)
import cairo  # noqa: E402
import overlay as ov  # noqa: E402
import peek  # noqa: E402

gi.require_version = require

W, H, FPS = 1280, 500, 30  # The banner in pixels (scale 1: one pixel per logical pixel) and frames per second.
CY = 182  # The presence's centre y: the whole Orrery fits above the lettering.
WORD_Y, LINE_Y = 378, 440  # The tops of the wordmark's and the tagline's sprites.
TAGLINE = "Drive your coding agents by voice, and hear them report back when they need you."
AGENTS = ("T3 Code", "Herdr", "Claude Code", "Codex", "Antigravity", "Pi")
LISTEN, THINK, LAUNCH, READY, LENGTH = 1.4, 3.8, 6.0, 12.6, 16.0  # Banner seconds.
BLEND = 18  # The last frames fade into the first BLEND frames (all rest), so the WebP loops with no seam.
PREROLL = 3.0  # Seconds of rest before the first frame, so the loop has settled.


def script():
    """The daemon's messages for one turn, at banner seconds: a launch of six threads, as rook.py sends it."""
    rows = [{"id": f"s{i}", "name": n, "outcome": "pending", "launch": True} for i, n in enumerate(AGENTS)]
    flights = [{"id": f"t{i}", "name": n, "agent": "claude", "state": "working", "since": 0, "children": []}
               for i, n in enumerate(AGENTS)]
    landed = [{"id": r["id"], "outcome": "landed", "flight": f["id"]} for r, f in zip(rows, flights)]
    return [(-PREROLL, {"state": "ready"}), (LISTEN, {"state": "listening"}), (THINK, {"state": "thinking"}),
            (LAUNCH, {"state": "thinking", "activity": "t3_thread_launch"}), (LAUNCH + 0.2, {"send": rows}),
            (LAUNCH + 0.6, {"send": landed, "flights": flights}), (READY, {"state": "ready", "send": []})]


def lettering():
    """The wordmark and tagline in the previous banner's look, as one still layer."""
    layer = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    cr = cairo.Context(layer)
    word, _, _ = ov._word_sprite(cr, "ROOK", 1, ov._font("Noto Serif", 44, ov.Pango.Weight.BOLD), (1.0, 0.965, 0.878),
                                 0.42 * 44, (), ov.INK, (2.2, 0.9), rim=(1.0, 1.0, (0.91, 0.69, 0.29)))
    line, _, _ = ov._word_sprite(cr, TAGLINE, 1, ov._font("Noto Serif", 21), (0.75, 0.68, 0.565), 0.0, ())
    # Pango spaces after the last capital too, so the wordmark shifts right by half a space to sit centred.
    cr.set_source_surface(word, (W - word.get_width() + 0.42 * 44) / 2, WORD_Y)
    cr.paint()
    cr.set_source_surface(line, (W - line.get_width()) / 2, LINE_Y)
    cr.paint()
    return layer


def main():
    out, at = sys.argv[1], [float(a) for a in sys.argv[2:]]
    os.makedirs(out, exist_ok=True)
    ov._use_theme("dark")
    ov.FORM_FOR_STATE["listening"] = ov.LISTEN_STYLES["helix"]  # Live Rook runs with --listen helix.
    ctx, why = ov._surfaceless_gl()
    assert ctx, why
    gl = ov._NativeDust.create(None, ctx)
    assert isinstance(gl, ov._NativeDust) and gl.engine, "Set ROOK_PARTICLES_LIB to the library's absolute path"
    engine, sc = gl.engine, ov.Scene(0.0)
    # The synchronous path: every frame is the one just drawn. The async ring hands back whichever frame the GPU
    # has finished, which depends on the wall clock. Both paths draw the same pixels.
    engine.async_rgba = None
    sc.spring_gl = True
    # Every form, the resting loop too, sits at one centre, as in a stage: lift 0, and the rest pad half the form box.
    sc.lift, sc.rest_pad, sc.monitor_width = 0, ov.ORB / 2, W
    # Peek, as the owner runs it, with Rook in the middle of a 1920x1080 screen: the full track-free ring.
    sc.orbit_fit = peek.layout(960, 540, {"x": 0, "y": 0, "w": 1920, "h": 1080})["orbit"]
    cues, still = script(), lettering()
    frames = round(LENGTH * FPS) + (0 if at else BLEND)
    wanted = {round(a * FPS) for a in at} if at else set(range(frames))
    heads = []
    # Sixty scene steps a second, as the overlay ticks; every second step draws a frame.
    for step in range(round(PREROLL * 2 * FPS) + 2 * frames):
        t = step / (2 * FPS) - PREROLL
        clock = t + PREROLL  # The scene's clock starts with the preroll.
        while cues and cues[0][0] <= t:
            sc.handle(cues.pop(0)[1], clock)
        if sc.state == "listening":
            sc.handle({"level": 0.6 * ov._speech(clock)}, clock)  # A gentle voice.
        sc.step(clock, engine=engine)
        texture = gl.draw_main(sc, W, H, (W / 2, CY), 1, None)
        frame, half = divmod(step - round(PREROLL * 2 * FPS), 2)
        if t < 0 or not half or frame not in wanted:
            continue
        image = cairo.ImageSurface(cairo.FORMAT_RGB24, W, H)
        cr = cairo.Context(image)
        if texture is not None:
            w, h, stride = texture.get_width(), texture.get_height(), engine.last_stride
            dust = cairo.ImageSurface.create_for_data(bytearray(engine.pixels.raw[:stride * h * 4]),
                                                      cairo.FORMAT_ARGB32, w, h, stride * 4)
            cr.set_source_surface(dust, *engine.origin)
            cr.paint()  # Over black: the frame is premultiplied.
        cr.set_source_surface(still, 0, 0)
        cr.paint()
        if at:
            image.write_to_png(os.path.join(out, f"t{frame / FPS:05.2f}.png"))
        elif frame < BLEND:
            heads.append(image)  # Written last, faded over the closing frames.
        else:
            if frame >= frames - BLEND:
                k = frame - (frames - BLEND)
                cr.set_source_surface(heads[k], 0, 0)
                cr.paint_with_alpha((k + 1) / BLEND)
            image.write_to_png(os.path.join(out, f"f{frame - BLEND:04d}.png"))
    if not at:
        encode(out)


def encode(out):
    """GitHub pads the README, so the banner cannot reach the card's edges. In dark mode its ground is transparent: a
    pixel's alpha is its brightest channel, with the faintest noise dropped, so the dust and lettering glow on GitHub's
    own dark page with no box. In light mode it is a black card with rounded corners."""
    r, peak = 16, "max(max(r(X,Y),g(X,Y)),b(X,Y))"  # The light card's corner radius in pixels.
    corner = f"max(max({r}-{{0}},{{0}}-({{1}}-{r}-1)),0)"
    card = f"clip(({r}.5-hypot({corner.format('X', 'W')},{corner.format('Y', 'H')}))*255,0,255)"
    glow = ":".join(f"{c}='255*{c}(X,Y)/max(1,{peak})'" for c in "rgb") + f":a='if(lt({peak},8),0,{peak})'"
    looks = {"dark": f"geq={glow}", "light": f"geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='{card}'"}
    frames = ["-framerate", str(FPS), "-i", os.path.join(out, "f%04d.png")]
    for name, look, quality in (("banner-dark.webp", "dark", "70"), ("banner.webp", "light", "75")):
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *frames, "-filter_complex",
                        f"[0]format=rgba,{looks[look]},format=yuva420p", "-c:v", "libwebp_anim", "-lossless", "0",
                        "-quality", quality, "-compression_level", "6", "-loop", "0", os.path.join(out, name)],
                       check=True)
    # The same animation as H.264, for easy viewing: on GitHub's dark page, and as the card on its light page.
    for look, ground in (("dark", "0x0d1117"), ("light", "white")):
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *frames, "-filter_complex",
                        f"color={ground}:s={W + 64}x{H + 64}:r={FPS}[g];[0]format=rgba,{looks[look]}[b];"
                        "[g][b]overlay=32:32:shortest=1,format=yuv420p", "-c:v", "libx264", "-crf", "16",
                        "-preset", "slow", "-movflags", "+faststart", os.path.join(out, f"preview-{look}.mp4")],
                       check=True)


if __name__ == "__main__":
    main()
