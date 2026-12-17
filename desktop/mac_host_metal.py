"""The presence page's Metal bridge. The ABI and library selection also work without PyObjC."""
import ctypes as C
import json
import math
import os
import sys
import time
from pathlib import Path

P, N, U, F = C.c_void_p, C.c_size_t, C.c_uint32, C.c_float
ABI_SIGNATURES = {
    "rook_metal_engine_new": ([P, P, N], P),
    "rook_metal_engine_free": ([P], None),
    "rook_metal_engine_command": ([P, P, N], C.c_bool),
    "rook_metal_engine_set_label": ([P, P, N, P, N, U, U, F], C.c_bool),
    "rook_metal_engine_clear_label": ([P, P, N], C.c_bool),
    "rook_metal_engine_layout": ([P, P, N, C.POINTER(N)], C.c_bool),
    "rook_metal_engine_tick": ([P, F, U, U, F, F, P, N, C.POINTER(N)], C.c_bool),
    "rook_metal_engine_hit_test": ([P, F, F], C.c_int32),
    "rook_metal_engine_hit_test_thread": ([P, F, F, P, N], N),
}
OPTIONAL = {
    "rook_metal_engine_hit_test_thread",
    "rook_metal_engine_set_label",
    "rook_metal_engine_clear_label",
    "rook_metal_engine_layout",
}


def library_path():
    native = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "rook/native"
    if os.environ.get("ROOK_PARTICLES") == "gl" or (native / "use-gl").exists():
        return None
    path = Path(os.environ.get("ROOK_PARTICLES_LIB", ""))
    return path if path.is_absolute() and path.is_file() else native / "librook_particles_v2.dylib"


def bind_metal_library(dylib_path):
    path = Path(dylib_path).resolve(strict=True)
    lib = C.CDLL(str(path))
    for name, (args, result) in ABI_SIGNATURES.items():
        if name in OPTIONAL and not hasattr(lib, name):
            continue
        fn = getattr(lib, name)
        fn.argtypes, fn.restype = args, result
    return lib


def numbers(values, count):
    return (isinstance(values, list) and len(values) == count
            and all(type(n) in (int, float) and math.isfinite(n) for n in values))


def rounded(n):
    return math.copysign(math.floor(abs(n) + 0.5), n)


def motion_transform(stage, surface, center, anchor):
    """Map the existing drawable's anchor to the same point as the CSS transform."""
    sx, sy, zoom = stage or (0, 0, 1)
    zoom = min(4, max(0.1, zoom))
    if surface:
        sx += (surface[0] + surface[4] - center) * zoom
        sy += (surface[1] + surface[5] - 110) * zoom
    return center + sx - anchor[0] * zoom, 110 + sy - anchor[1] * zoom, zoom


def layer_transform(target_x, target_y, zoom, position, size, anchor, anchor_point, bounds_height):
    """Solve CGAffineTransform(zoom, 0, 0, zoom, tx, ty) for any CALayer anchorPoint (AppKit defaults to (0, 0))."""
    lx, ly = anchor[0], size[1] - anchor[1]
    tx = target_x - position[0] - (lx - anchor_point[0] * size[0]) * zoom
    ty = (bounds_height - target_y) - position[1] - (ly - anchor_point[1] * size[1]) * zoom
    return zoom, tx, ty


def discrete_layout(layout):
    """Only the hovered tooltip needs live coordinates when Metal draws the labels."""
    state = {k: layout[k] for k in ("form", "wide", "compact", "active", "closing", "hover", "offset_y",
                                    "orbit_flip", "capabilities", "diagram", "labels") if k in layout}
    opened = layout.get("open", 0)
    state["open"] = 0.5 if 0 < opened < 1 else opened
    hover = layout.get("hover", -1)
    members = []
    for planet in layout.get("planets", []):
        if not isinstance(planet, dict) or "id" not in planet:
            continue
        member = {"id": planet["id"]}
        if planet.get("compact_index"):
            member["compact_index"] = planet["compact_index"]
            member["index"] = planet["index"]
        fields = ("label_left", "label_right", "label_top", "label_alpha")
        if (isinstance(hover, int) and hover >= 0 and planet.get("index") == hover
                and numbers([planet.get(k) for k in fields], 4)):
            member["index"] = hover
            for key, factor in zip(fields, (2, 2, 2, 50)):
                member[key] = rounded(planet[key] * factor) / factor
            state["hover_planet"] = member
        members.append(member)
    state["ids"] = {p["id"]: p.get("compact_index") for p in members}
    layout["planets"] = members
    return state


_CORETEXT = None


def _coretext():
    global _CORETEXT
    if _CORETEXT is None:
        ct = C.CDLL("/System/Library/Frameworks/CoreText.framework/CoreText")
        double = C.c_double
        for name, result, args in (
            ("CTLineCreateWithAttributedString", P, [P]),
            ("CTLineCreateTruncatedLine", P, [P, double, U, P]),
            ("CTLineGetTypographicBounds", double, [P] + [C.POINTER(double)] * 3),
            ("CTLineDraw", None, [P, P]), ("CFRelease", None, [P]),
        ):
            fn = getattr(ct, name)
            fn.restype, fn.argtypes = result, args
        _CORETEXT = ct
    return _CORETEXT


def label_bitmap(command):
    import AppKit as A
    import Quartz as Q
    import objc

    text, faces, color = (command.get(k) for k in ("text", "font", "color"))
    scale, size = command.get("scale"), command.get("size")
    if (not isinstance(text, str) or not 0 < len(text.encode("utf-16-le")) <= 400
            or not isinstance(faces, str) or not numbers(color, 3) or not all(0 <= n <= 255 for n in color)
            or not numbers([scale, size], 2) or not (1 <= scale <= 4 and 0 < size <= 32)):
        return None
    font = None
    for face in faces.split(","):
        family = face.strip(" \"'")
        if family == "system-ui":
            break
        font = A.NSFontManager.sharedFontManager().fontWithFamily_traits_weight_size_(family, 0, 8, size)
        if font:
            break
    ink = A.NSColor.colorWithSRGBRed_green_blue_alpha_(*(n / 255 for n in color), 1)
    attrs = {A.NSFontAttributeName: font or A.NSFont.systemFontOfSize_weight_(size, A.NSFontWeightSemibold),
             A.NSForegroundColorAttributeName: ink, A.NSKernAttributeName: 0.15}

    # The Quartz wheel exposes CGContext. Bind the four CoreText functions directly.
    ct = _coretext()
    double = C.c_double

    def line_for(value):
        string = A.NSAttributedString.alloc().initWithString_attributes_(value, attrs)
        return ct.CTLineCreateWithAttributedString(objc.pyobjc_id(string))

    ascent, descent = double(), double()
    line = line_for(text)
    if not line:
        return None
    try:
        width = ct.CTLineGetTypographicBounds(line, C.byref(ascent), C.byref(descent), None)
        limit = math.floor(512 / scale) - 6
        if width > limit:
            token = line_for("…")
            short = ct.CTLineCreateTruncatedLine(line, limit, 1, token)
            if token:
                ct.CFRelease(token)
            if not short:
                return None
            ct.CFRelease(line)
            line = short
            width = ct.CTLineGetTypographicBounds(line, C.byref(ascent), C.byref(descent), None)
        w = min(512, max(1, math.ceil((width + 6) * scale)))
        h = min(128, max(1, math.ceil((ascent.value + descent.value + 6) * scale)))
        rgba = bytearray(4 * w * h)
        space = Q.CGColorSpaceCreateWithName(Q.kCGColorSpaceSRGB)
        ctx = Q.CGBitmapContextCreate(rgba, w, h, 8, 4 * w, space,
                                      Q.kCGImageAlphaPremultipliedLast | Q.kCGBitmapByteOrder32Big)
        if not ctx:
            return None
        Q.CGContextScaleCTM(ctx, scale, scale)
        Q.CGContextSetShouldAntialias(ctx, True)
        Q.CGContextSetShouldSmoothFonts(ctx, True)
        Q.CGContextSetTextPosition(ctx, 3, rounded((descent.value + 3) * scale) / scale)
        halo = A.NSColor.colorWithWhite_alpha_(0.04, 0.94)
        Q.CGContextSetShadowWithColor(ctx, (0, 0), 1.4 * scale, halo.CGColor())
        ct.CTLineDraw(line, objc.pyobjc_id(ctx))
        return bytes(rgba), w, h, scale
    finally:
        ct.CFRelease(line)


def register_block(class_name, selector, signature):
    """WebKit's formal protocols describe block pointers but omit the argument types."""
    import objc
    result, *args = objc.splitSignature(signature)
    block = {"retval": {"type": result},
             "arguments": {i: {"type": t} for i, t in enumerate([b"^v", *args])}}
    objc.registerMetaDataForSelector(class_name, selector, {"arguments": {4: {"type": b"@?", "callable": block}}})


def make_metal(controller, read_message, smoke):
    path = library_path()
    if not path or not path.is_file():
        return None
    try:
        lib = bind_metal_library(path)
    except (OSError, AttributeError) as error:
        print(f"Rook Metal: {error}", file=sys.stderr)
        return None

    import AppKit as A
    import Metal  # noqa: F401 - registers the MTLDrawable callback signature
    import Quartz as Q
    import WebKit as W
    import objc

    dust = MetalDust(lib)
    register_block(b"RookMetalView", b"userContentController:didReceiveScriptMessage:replyHandler:", b"v@@")

    class DustLayer(Q.CAMetalLayer):
        def nextDrawable(self):
            drawable = objc.super(DustLayer, self).nextDrawable()
            if smoke and drawable is not None:
                def presented(frame):
                    dust.callbacks.append(Q.CACurrentMediaTime())
                    stamp = frame.presentedTime()
                    if stamp > 0:
                        dust.samples.append(stamp)
                drawable.addPresentedHandler_(presented)
            return drawable

    # Let PyObjC inherit the WKScriptMessageHandlerWithReply block metadata.
    class RookMetalView(A.NSView):
        def makeBackingLayer(self):
            return DustLayer.layer()

        def viewDidMoveToWindow(self):
            objc.super(RookMetalView, self).viewDidMoveToWindow()
            center = A.NSNotificationCenter.defaultCenter()
            center.removeObserver_name_object_(self, A.NSWindowDidChangeScreenNotification, None)
            if self.window():
                center.addObserver_selector_name_object_(self, "screenChanged:", A.NSWindowDidChangeScreenNotification,
                                                         self.window())
                dust.screen_changed()
            else:
                dust.invalidate_clock()

        def viewDidChangeBackingProperties(self):
            objc.super(RookMetalView, self).viewDidChangeBackingProperties()
            if self.window():
                dust.screen_changed()

        def screenChanged_(self, note):
            dust.screen_changed()

        def displayFrame_(self, link):
            dust.display(link.targetTimestamp())

        def userContentController_didReceiveScriptMessage_replyHandler_(self, controller, message, reply):
            result, body = False, None
            try:
                body = read_message(message, "rookMetalEngine")
                if body is not None:
                    result = dust.handle(body)
            except Exception as error:
                print(f"Rook Metal: {error}", file=sys.stderr)
            finally:
                try:
                    if result is False and body and body.get("cmd") == "configure":
                        dust.failed = True
                        dust.stop()
                finally:
                    reply(result, None)

    dust.view = RookMetalView.alloc().initWithFrame_(A.NSZeroRect)
    dust.view.setWantsLayer_(True)
    dust.layer = dust.view.layer()
    dust.layer.setOpaque_(False)
    dust.layer.setBackgroundColor_(None)
    dust.layer.setContentsGravity_(Q.kCAGravityCenter)
    dust.view.setHidden_(True)
    dust.view.setAutoresizingMask_(A.NSViewMinXMargin | A.NSViewMaxXMargin | A.NSViewMinYMargin)
    controller.addScriptMessageHandlerWithReply_contentWorld_name_(dust.view, W.WKContentWorld.pageWorld(),
                                                                  "rookMetalEngine")
    return dust


class MetalDust:
    def __init__(self, lib):
        self.lib = lib
        self.engine = self.clock = self.web = None
        self.callbacks, self.samples = [], []
        self.peek = self.spatialDragging = self.failed = False
        self.idle = self.throttled = False
        self.idle_after = self.shrink_after = 0
        self.hz = 60
        self.scale = self.backing = 1
        self.last_push = 0
        self.reset()

    def reset(self):
        self.layout = self.sent = self.discrete = self.origin = self.surface = self.stage = None
        self.gpu_labels = self.interactive = self.pending = self.has_origin = self.planet_hit = False
        self.compact = False
        self.tier = (0, 0)
        self.frames = 0

    def invalidate_clock(self):
        if self.clock:
            self.clock.invalidate()
            self.clock = None

    def start_clock(self):
        import Foundation as NS
        import Quartz as Q
        self.last_tick = Q.CACurrentMediaTime()
        self.throttled = False
        self.clock = self.view.displayLinkWithTarget_selector_(self.view, "displayFrame:")
        if self.clock:
            screen = self.view.window().screen()
            self.hz = (screen and screen.maximumFramesPerSecond()) or 60
            self.clock.setPreferredFrameRateRange_(self.frame_rate())
            self.clock.addToRunLoop_forMode_(NS.NSRunLoop.mainRunLoop(), NS.NSRunLoopCommonModes)
        else:
            self.start_timer()

    def start_timer(self):
        import Foundation as NS
        import Quartz as Q
        self.clock = NS.NSTimer.timerWithTimeInterval_repeats_block_(
            1 / (20 if self.throttled else 60), True, lambda timer: self.display(Q.CACurrentMediaTime()))
        NS.NSRunLoop.mainRunLoop().addTimer_forMode_(self.clock, NS.NSRunLoopCommonModes)

    def frame_rate(self):
        return (15, 20, 20) if self.throttled else (min(60, self.hz), self.hz, self.hz)

    def throttle(self, enabled):
        if enabled == self.throttled:
            return
        self.throttled = enabled
        if not self.clock:
            return
        if hasattr(self.clock, "setPreferredFrameRateRange_"):
            self.clock.setPreferredFrameRateRange_(self.frame_rate())
        else:
            self.invalidate_clock()
            self.start_timer()

    def wake(self):
        self.idle_after = time.monotonic() + 1.5
        self.throttle(False)

    def set_idle(self, idle):
        if self.idle != idle:
            self.idle = idle
            self.wake()

    def update_rate(self):
        if ((not self.peek or (self.compact and self.surface is not None)) and not self.spatialDragging
                and hasattr(self, "rect")
                and self.tier != self.surface_tier(*self.rect[2:]) and time.monotonic() >= self.shrink_after):
            self.dirty = True
        if self.idle:
            if self.spatialDragging or self.interactive or self.planet_hit:
                self.wake()
            elif time.monotonic() >= self.idle_after:
                self.throttle(True)

    def bounds_changed(self):
        self.dirty = True

    def screen_changed(self):
        window = self.view.window()
        if not window:
            return
        scale = window.backingScaleFactor()
        if not 0 < scale <= 4:
            scale = self.scale
        if self.engine and scale != self.backing:
            self.web.evaluateJavaScript_completionHandler_(f"window.RookPresence?._onMetalScale?.({scale})", None)
        self.backing = scale
        if not self.spatialDragging:
            self.scale = scale
        self.dirty = True
        if self.engine and not self.view.isHidden():
            self.invalidate_clock()
            self.start_clock()

    def pause(self):
        self.invalidate_clock()
        self.planet_hit = False
        self.view.setHidden_(True)

    def stop(self):
        self.pause()
        if self.engine:
            self.lib.rook_metal_engine_free(self.engine)
            self.engine = None
        self.reset()

    def fail(self):
        self.failed = True
        self.stop()
        self.web.evaluateJavaScript_completionHandler_("window.RookPresence?._metalFailed()", None)

    def display(self, now):
        if not self.engine or not self.clock:
            return
        try:
            if self.tick(now):
                self.update_rate()
                return
        except Exception as error:
            print(f"Rook Metal: {error}", file=sys.stderr)
        self.fail()

    def tick(self, now):
        import WebKit as W
        dt = min(0.1, max(0, now - self.last_tick))
        self.last_tick = now
        if self.dirty and not self.commit_surface():
            return False
        skip_layout = self.pending or (self.sent and not self.gpu_labels and now - self.last_push < 1 / 30)
        length = N()
        output = (None, 0, None) if skip_layout else (self.layout, len(self.layout), C.byref(length))
        if not self.lib.rook_metal_engine_tick(self.engine, dt, self.width, self.height, self.scale, self.top, *output):
            if skip_layout or not len(self.layout) < length.value <= 1024 * 1024:
                return False
            self.layout = C.create_string_buffer(length.value)
            return True
        self.frames += 1
        if skip_layout:
            return True
        if not 0 < length.value <= len(self.layout):
            return False
        sent = self.layout[:length.value]
        if self.sent == sent:
            return True
        self.sent = sent
        layout = json.loads(sent)
        caps = layout.get("capabilities", [])
        self.gpu_labels = "gpu_labels_v3" in caps
        if self.gpu_labels and not (hasattr(self.lib, "rook_metal_engine_set_label")
                                    and hasattr(self.lib, "rook_metal_engine_clear_label")):
            caps.remove("gpu_labels_v3")
            self.gpu_labels = False
        if self.gpu_labels:
            self.interactive = layout.get("open") == 1 and not layout.get("closing")
            state = discrete_layout(layout)
            if self.discrete == state:
                return True
            self.discrete = state
        else:
            self.discrete = None
        if not self.gpu_labels or not self.interactive:
            self.planet_hit = False
        self.pending, self.last_push = True, now

        def completed(result, error):
            if self.sent is sent:
                self.pending = False
                if error:
                    self.fail()

        self.web.callAsyncJavaScript_arguments_inFrame_inContentWorld_completionHandler_(
            "window.RookPresence?._onMetalLayout(JSON.parse(layout)); return true;",
            {"layout": json.dumps(layout, separators=(",", ":"))}, None, W.WKContentWorld.pageWorld(), completed)
        return True

    def set_peek(self, peek):
        self.wake()
        if self.peek != peek:
            self.peek = peek
            if not (peek and self.spatialDragging):
                self.surface = self.origin = None
            self.dirty = True

    def set_dragging(self, active):
        self.wake()
        self.spatialDragging = active
        self.dirty = True
        if not active:
            self.stage = None
            if self.peek and self.surface:
                self.apply_stage(None, self.surface)
            elif not self.peek:
                self.surface = self.origin = None
                if self.engine:
                    width, height, top = (256, 200, 100) if self.compact else (740, 480, 110)
                    self.place(0, 110 - top, width, height, self.backing, top)

    def place(self, x, y, w, h, scale, top):
        if not (numbers([x, y, w, h, scale, top], 6) and 0 < w <= 1480 and 0 < h <= 960 and 0 < scale <= 4
                and 0 <= top <= h and w * scale >= 0.5 and h * scale >= 0.5):
            return False
        self.rect = x, y, w, h
        self.scale, self.logical_top, self.dirty = scale, top, True
        return True

    def apply_stage(self, stage, surface):
        self.wake()
        if self.spatialDragging:
            self.stage = stage if numbers(stage, 3) else None
            self.surface = surface if numbers(surface, 6) else None
            self.dirty = True
        elif self.peek and numbers(surface, 6):
            if self.compact:
                x, y = surface[0] + surface[4], surface[1] + surface[5]
                rect = (x - 128, y - 100, 256, 200, 100)
            else:
                rect = (*surface[:4], surface[5])
            if self.place(*rect[:4], self.backing, rect[4]):
                self.surface, self.stage = surface, None
        elif not isinstance(stage, list) or len(stage) != 3 or numbers(stage, 3):
            self.surface = None
            self.stage = stage if numbers(stage, 3) else None
            self.dirty = True

    def surface_tier(self, w, h):
        return (1480, 960) if w > 740 or h > 600 else (740, 600) if w > 256 or h > 200 else (256, 200)

    def commit_surface(self):
        import AppKit as A
        import Quartz as Q
        bounds = self.view.superview().bounds()
        if self.spatialDragging and self.tier != (0, 0):
            # Move the presented texture. Changing its origin would require a new drawable in the same frame.
            pos, ap, lsize = self.layer.position(), self.layer.anchorPoint(), self.layer.bounds().size
            target_x, target_y, zoom = motion_transform(self.stage, self.surface, A.NSMidX(bounds), (0, 0))
            zoom, tx, ty = layer_transform(
                target_x, target_y, zoom, (pos.x, pos.y), (lsize.width, lsize.height),
                self.anchor, (ap.x, ap.y), bounds.size.height)
            self.layer.setAffineTransform_(Q.CGAffineTransformMake(zoom, 0, 0, zoom, tx, ty))
            self.dirty = False
            return True
        x, y, w, h = self.rect
        desired = self.surface_tier(w, h)
        now = time.monotonic()
        if self.tier == (0, 0) or desired[0] > self.tier[0] or desired[1] > self.tier[1]:
            self.tier = desired
            self.shrink_after = now + 2.0
        elif (desired != self.tier and (not self.peek or (self.compact and self.surface is not None))
              and not self.spatialDragging and now >= self.shrink_after):
            self.tier = desired
        tw, th = self.tier
        dx, dy = (tw - w) / 2, (th - h) / 2
        left = x - dx if self.surface or self.peek else A.NSMidX(bounds) - tw / 2
        frame = A.NSMakeRect(left, bounds.size.height - y - h - dy, tw, th)
        if self.surface:
            ax, ay = (128, 100) if self.compact else self.surface[4:]
        elif self.stage or self.spatialDragging:
            ax, ay = w / 2, self.logical_top
        else:
            ax, ay = self.origin or (w / 2, self.logical_top)
        self.anchor = (ax + dx, ay + dy)
        self.width, self.height = (math.floor(n * self.scale + 0.5) for n in self.tier)
        self.top = self.anchor[1] * self.scale
        Q.CATransaction.begin()
        Q.CATransaction.setDisableActions_(True)
        try:
            self.layer.setAffineTransform_(Q.CGAffineTransformIdentity)
            if self.view.frame() != frame:
                self.view.setFrame_(frame)
            self.layer.setContentsScale_(self.scale)
            if self.layer.drawableSize() != (self.width, self.height):
                self.layer.setDrawableSize_((self.width, self.height))
            if self.stage:
                pos, ap, lsize = self.layer.position(), self.layer.anchorPoint(), self.layer.bounds().size
                target_x, target_y, zoom = motion_transform(self.stage, self.surface, A.NSMidX(bounds), (0, 0))
                zoom, tx, ty = layer_transform(
                    target_x, target_y, zoom, (pos.x, pos.y), (lsize.width, lsize.height),
                    self.anchor, (ap.x, ap.y), bounds.size.height)
                self.layer.setAffineTransform_(Q.CGAffineTransformMake(zoom, 0, 0, zoom, tx, ty))
            if self.surface or (self.origin and not (self.stage or self.spatialDragging)):
                if not self.forward({"cmd": "origin", "x": self.anchor[0], "y": self.anchor[1]}):
                    return False
                self.has_origin = True
            elif self.has_origin:
                if not self.forward({"cmd": "origin"}):
                    return False
                self.has_origin = False
            self.dirty = False
            return True
        finally:
            Q.CATransaction.commit()

    def planet_at(self, point):
        if not self.gpu_labels or not self.interactive or self.view.isHidden() or self.spatialDragging:
            return False
        local = self.layer.convertPoint_fromLayer_(point, self.view.superview().layer())
        return self.lib.rook_metal_engine_hit_test(self.engine, local.x - self.anchor[0],
                                                   self.tier[1] - local.y - self.anchor[1]) >= 0

    def configure(self, body):
        import objc
        self.wake()
        scale = body.get("scale", 0)
        if not 0 < scale <= 4:
            return False
        if self.spatialDragging and self.engine:
            return True
        self.compact = bool(body.get("compact"))
        if self.peek and self.surface:
            self.apply_stage(None, self.surface)
        else:
            w, h = body.get("width", 0), body.get("height", 0)
            x = (self.view.superview().bounds().size.width - w) / 2
            y = 10 if body.get("compact") else 0
            if "x" not in body:
                y = body.get("y", y)
            elif (self.peek or self.spatialDragging) and "y" in body:
                x, y = body["x"], body["y"]
            if not self.place(x, y, w, h, self.view.window().backingScaleFactor() or scale, body.get("top", 0)):
                return False
        if not self.engine:
            manifest = json.dumps(body["manifest"]).encode() if body.get("manifest") is not None else None
            self.engine = self.lib.rook_metal_engine_new(objc.pyobjc_id(self.layer), manifest, len(manifest or b""))
            if not self.engine:
                return False
            self.layout = C.create_string_buffer(8192)
        if not body.get("visible"):
            self.pause()
        elif not self.clock:
            self.view.setHidden_(False)
            self.start_clock()
        return True

    def forward(self, command):
        raw = json.dumps(command, separators=(",", ":"), allow_nan=False).encode()
        return self.lib.rook_metal_engine_command(self.engine, raw, len(raw))

    def command(self, body):
        self.wake()
        if not self.engine or not isinstance(body, dict):
            return False
        cmd = body.get("cmd")
        if cmd in ("set_label", "clear_label"):
            identifier = body.get("thread_id")
            if not self.gpu_labels or not isinstance(identifier, str):
                return False
            thread = identifier.encode()
            if not 0 < len(thread) <= 800:
                return False
            if cmd == "clear_label":
                return self.lib.rook_metal_engine_clear_label(self.engine, thread, len(thread))
            label = label_bitmap(body)
            if not label:
                return False
            rgba, w, h, scale = label
            return self.lib.rook_metal_engine_set_label(self.engine, thread, len(thread), rgba, len(rgba), w, h, scale)
        if cmd == "origin" or (cmd == "snapshot" and isinstance(body.get("origin"), dict)):
            source = body if cmd == "origin" else body["origin"]
            origin = None
            if "x" in source or "y" in source:
                origin = [source.get("x"), source.get("y")]
                if not numbers(origin, 2):
                    return False
            if cmd == "snapshot" and not self.forward({k: v for k, v in body.items() if k != "origin"}):
                return False
            if not self.spatialDragging and self.origin != origin:
                self.origin, self.dirty = origin, True
            return True
        return self.forward(body)

    def handle(self, body):
        cmd = body.get("cmd")
        if cmd == "stop":
            self.stop()
            return True
        if self.failed:
            return False
        if cmd == "configure":
            return self.configure(body)
        if cmd == "hit_test" and self.engine:
            x, y = body.get("x", 0), body.get("y", 0)
            if self.gpu_labels and hasattr(self.lib, "rook_metal_engine_hit_test_thread"):
                thread = C.create_string_buffer(800)
                n = self.lib.rook_metal_engine_hit_test_thread(self.engine, x, y, thread, len(thread))
                return thread[:n].decode() if 0 < n <= len(thread) else -1
            return self.lib.rook_metal_engine_hit_test(self.engine, x, y)
        if cmd == "batch":
            commands = body.get("commands")
            if not isinstance(commands, list) or len(commands) > 64:
                return False
            accepted = True
            for command in commands:
                if not self.command(command):
                    accepted = False
            return accepted
        return self.command(body)
