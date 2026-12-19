#!/usr/bin/env python3
"""Rook's macOS presence window, talk keys and desktop services."""
import argparse
import ctypes as C
import json
import math
import os
import plistlib
import queue
import re
import shutil
import site
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

_TIER2_PYTHON_HOME = os.environ.pop("PYTHONHOME", None)
if _tier2_site := os.environ.get("ROOK_SITE_PACKAGES"):
    site.addsitedir(_tier2_site)

if __package__:
    from . import mac_host_metal as metal
else:
    import mac_host_metal as metal


def load_frameworks():
    global A, NS, Q, objc, AppHelper
    import AppKit as A
    import Foundation as NS
    import Quartz as Q
    import objc
    from PyObjCTools import AppHelper


def number(n):
    return type(n) in (int, float) and math.isfinite(n)


def messages():
    # A daemon can exit with stdin still open. Avoid a buffered reader lock during Python shutdown.
    with os.fdopen(os.dup(0), "rb") as stream:
        for line in stream:
            try:
                body = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(body, dict):
                yield body


stdout_lock = threading.Lock()


def write_json(payload):
    with stdout_lock:
        print(json.dumps(payload, separators=(",", ":"), allow_nan=False), flush=True)


def write_output(output):
    try:
        for payload in iter(output.get, None):
            write_json(payload)
    except BrokenPipeError:
        AppHelper.callAfter(stop_app)


SETTLE = 0.15
MODIFIERS = {"Shift": 1 << 17, "Control": 1 << 18, "Option": 1 << 19, "Command": 1 << 20}
MOD_MASK = sum(MODIFIERS.values())
FUNCTION_KEYS = (122, 120, 99, 118, 96, 97, 98, 100, 101, 109, 103, 111, 105, 107, 113, 106, 64, 79, 80, 90)
TALK_KEYS = {
    "RightAlt": (61, 58, MODIFIERS["Option"]), "RightMeta": (54, 55, MODIFIERS["Command"]),
    "RightCtrl": (62, 59, MODIFIERS["Control"]), "RightShift": (60, 56, MODIFIERS["Shift"]),
    **{f"F{i}": (code, -1, 0) for i, code in enumerate(FUNCTION_KEYS, 1) if i >= 13},
}


class TalkKeyMachine:
    def __init__(self, name="RightAlt"):
        self.name = name
        self.code, self.left_code, self.flag = TALK_KEYS[name]
        self.held = self.left_held = self.pending = self.chorded = False
        self.down_at = 0.0

    def event(self, action, ts, **fields):
        return {"type": "talk_key", "action": action, "key": self.name, "ts": ts, **fields}

    def chord(self, ts):
        if not self.held or self.chorded:
            return []
        self.chorded = True
        if self.pending:
            self.pending = False
            return []
        return [self.event("chord_cancel", ts)]

    def resync(self, down, ts):
        self.left_held = self.left_code >= 0 and down(self.left_code)
        if not self.held or down(self.code):
            return []
        out = self.chord(ts)
        self.held = self.chorded = self.pending = False
        return out

    def handle(self, kind, code, flags, repeat, ts):
        if kind == "flags":
            if code == self.left_code:
                self.left_held = not self.left_held
            if not flags & self.flag:
                self.left_held = False
        if code != self.code:
            return self.chord(ts) if kind in ("flags", "keyDown") else []
        if self.flag:
            if kind != "flags":
                return []
            # The left twin can keep the shared modifier flag set during a release.
            kind = "keyUp" if self.held else "keyDown" if flags & self.flag else ""
        if kind == "keyDown" and not repeat and not self.held:
            if flags & MOD_MASK & ~self.flag or self.left_held:
                return []
            self.held, self.pending, self.chorded, self.down_at = True, bool(self.flag), False, ts
            return [] if self.pending else [self.event("down", ts)]
        if kind == "keyUp" and self.held:
            out = [self.event("down", self.down_at)] if self.pending else []
            if not self.chorded:
                out.append(self.event("up", ts, held=max(0.0, ts - self.down_at)))
            self.held = self.pending = self.chorded = False
            return out
        return []

    def tick(self, ts):
        if self.held and self.pending and ts - self.down_at >= SETTLE - 0.01:
            self.pending = False
            return [self.event("down", self.down_at)]
        return []


def real_down(code):
    return Q.CGEventSourceKeyState(Q.kCGEventSourceStateCombinedSessionState, code)


def uptime():
    return NS.NSProcessInfo.processInfo().systemUptime()


class EventTapHost:
    def __init__(self, emit, keys=None):
        self.emit = emit
        self.machines = {"RightAlt": TalkKeyMachine()}
        self.tap = self.source = None
        if keys is not None:
            self.arm([k.strip() for k in keys.split(",") if k.strip()], 0)

    def arm(self, keys, ts, down=None):
        why = None
        if not isinstance(keys, list) or not keys:
            why = "No talk keys were given."
        else:
            for name in keys:
                if not isinstance(name, str) or name not in TALK_KEYS:
                    why = f"{'<null>' if name is None else name} is not a talk key on a Mac."
                    break
        if why:
            self.emit({"type": "talk_keys_refused", "keys": list(self.machines),
                       "reason": f"{why} The talk keys stay {', '.join(self.machines)}."})
            return
        armed = {}
        for name in dict.fromkeys(keys):
            machine = self.machines.get(name)
            if not machine:
                machine = TalkKeyMachine(name)
                if down or self.tap:
                    machine.resync(down or real_down, ts)
            armed[name] = machine
        for name, machine in self.machines.items():
            if name not in armed:
                for item in machine.chord(ts):
                    self.emit(item)
        self.machines = armed
        self.emit({"type": "talk_keys_armed", "keys": list(armed)})

    def dispatch(self, method, *args):
        for machine in self.machines.values():
            for item in method(machine, *args):
                self.emit(item)

    def simulate(self, line):
        kind = line.get("event")
        try:
            ts = float(line.get("ts", 0))
        except (ValueError, TypeError):
            ts = 0.0
        keys = line.get("keysDown")
        down = (keys if isinstance(keys, list) else []).__contains__
        if kind == "talk_keys":
            self.arm(line.get("keys"), ts, down)
        elif kind == "reenabled":
            self.dispatch(TalkKeyMachine.resync, down, ts)
        elif kind == "tick":
            self.dispatch(TalkKeyMachine.tick, ts)
        elif kind in ("flags", "keyDown", "keyUp"):
            try:
                code = int(line.get("keyCode", 0))
            except (ValueError, TypeError):
                code = 0
            names = line.get("down")
            flags = sum(flag for name, flag in MODIFIERS.items() if isinstance(names, list) and name in names)
            repeat = line.get("autorepeat")
            if isinstance(repeat, str):
                repeat = repeat.strip().lower().startswith(("y", "t", "1"))
            self.dispatch(TalkKeyMachine.handle, kind, code, flags, kind == "keyDown" and bool(repeat), ts)

    def callback(self, proxy, kind, event, context):
        if kind in (Q.kCGEventTapDisabledByTimeout, Q.kCGEventTapDisabledByUserInput):
            Q.CGEventTapEnable(self.tap, True)
            self.dispatch(TalkKeyMachine.resync, real_down, uptime())
        elif kind in self.kinds:
            code = Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode)
            repeat = kind == Q.kCGEventKeyDown and Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventAutorepeat)
            self.dispatch(TalkKeyMachine.handle, self.kinds[kind], code, Q.CGEventGetFlags(event), repeat, uptime())
            if kind == Q.kCGEventFlagsChanged and any(m.pending and m.code == code for m in self.machines.values()):
                AppHelper.callLater(SETTLE, lambda: self.dispatch(TalkKeyMachine.tick, uptime()))
        return event

    def start(self):
        if not Q.CGPreflightListenEventAccess():
            self.emit({"type": "keys_unavailable", "reason": f"Input Monitoring permission is not granted for {tcc_name()}."})
            return
        self.kinds = {Q.kCGEventFlagsChanged: "flags", Q.kCGEventKeyDown: "keyDown", Q.kCGEventKeyUp: "keyUp"}
        self.tap = Q.CGEventTapCreate(Q.kCGSessionEventTap, Q.kCGHeadInsertEventTap, Q.kCGEventTapOptionListenOnly,
                                      sum(1 << k for k in self.kinds), self.callback, None)
        if not self.tap:
            self.emit({"type": "keys_unavailable", "reason": "Could not create listen-only event tap."})
            return
        import CoreFoundation as CF
        self.source = CF.CFMachPortCreateRunLoopSource(None, self.tap, 0)
        CF.CFRunLoopAddSource(CF.CFRunLoopGetMain(), self.source, CF.kCFRunLoopCommonModes)
        Q.CGEventTapEnable(self.tap, True)
        self.dispatch(TalkKeyMachine.resync, real_down, uptime())
        self.emit({"type": "keys_ready", "keys": list(self.machines)})

    def stop(self):
        if self.tap:
            import CoreFoundation as CF
            Q.CGEventTapEnable(self.tap, False)
            CF.CFRunLoopRemoveSource(CF.CFRunLoopGetMain(), self.source, CF.kCFRunLoopCommonModes)
            CF.CFMachPortInvalidate(self.tap)
            self.tap = self.source = None


QUICK_MODS = {"Ctrl": 4096, "Alt": 2048, "Shift": 512, "Meta": 256}
QUICK_KEYS = {"Space": 49, "Return": 36, "Tab": 48, "BackSpace": 51, "Escape": 53,
              **{f"F{i}": key for i, key in enumerate(FUNCTION_KEYS, 1)}}
ANSI = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-=[];',./`",
                (0, 11, 8, 2, 14, 3, 5, 4, 34, 38, 40, 37, 46, 45, 31, 35, 12, 15, 1, 17, 32, 9, 13,
                 7, 16, 6, 29, 18, 19, 20, 21, 23, 22, 26, 28, 25, 27, 24, 33, 30, 41, 39, 43, 47, 44, 50)))


def quick_chord(chord, translate=None):
    *parts, key = chord.split("+")
    mods = 0
    for part in parts:
        flag = QUICK_MODS.get(part)
        if not flag or mods & flag:
            return None
        mods |= flag
    if not mods or mods == QUICK_MODS["Shift"] or len(parts) > 3:
        return None
    if key in QUICK_KEYS:
        return QUICK_KEYS[key], mods
    if key in ANSI:
        return (translate(key) if translate else ANSI[key]), mods
    return None


# ctypes requires the ms layout for the two-byte packing in Carbon headers.
class EventHotKeyID(C.Structure):
    _layout_ = "ms"
    _pack_ = 2
    _fields_ = [("signature", C.c_uint32), ("id", C.c_uint32)]


class EventTypeSpec(C.Structure):
    _layout_ = "ms"
    _pack_ = 2
    _fields_ = [("eventClass", C.c_uint32), ("eventKind", C.c_uint32)]


class QuickKey:
    signature = int.from_bytes(b"Rook", "big")

    def __init__(self, host):
        self.host = host
        self.hot_key = self.chord = self.current = None
        self.held = False
        self.serial = 0
        self.handler = C.c_void_p()
        lib = self.lib = C.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
        p, i, u, s = C.c_void_p, C.c_int32, C.c_uint32, C.c_uint16
        callback = C.CFUNCTYPE(i, p, p, p)
        for name, result, args in (
            ("GetApplicationEventTarget", p, []),
            ("InstallEventHandler", i, [p, callback, u, C.POINTER(EventTypeSpec), p, C.POINTER(p)]),
            ("RemoveEventHandler", i, [p]), ("GetEventKind", u, [p]),
            ("GetEventParameter", i, [p, u, u, p, u, p, C.POINTER(EventHotKeyID)]),
            ("RegisterEventHotKey", i, [u, u, EventHotKeyID, p, u, C.POINTER(p)]),
            ("UnregisterEventHotKey", i, [p]), ("CopySymbolicHotKeys", i, [C.POINTER(p)]),
            ("TISCopyCurrentKeyboardLayoutInputSource", p, []), ("TISGetInputSourceProperty", p, [p, p]),
            ("CFRelease", None, [p]), ("CFDataGetBytePtr", p, [p]), ("LMGetKbdType", C.c_uint8, []),
            ("UCKeyTranslate", i, [p, s, s, u, u, u, C.POINTER(u), u, C.POINTER(u), C.POINTER(s)]),
        ):
            fn = getattr(lib, name)
            fn.restype, fn.argtypes = result, args
        self.callback = callback(self.key_event)
        keyboard = int.from_bytes(b"keyb", "big")
        events = (EventTypeSpec * 2)((keyboard, 5), (keyboard, 6))
        self.target = lib.GetApplicationEventTarget()
        lib.InstallEventHandler(self.target, self.callback, 2, events, None, C.byref(self.handler))

    def key_event(self, next_handler, event, context):
        key = EventHotKeyID()
        status = self.lib.GetEventParameter(event, int.from_bytes(b"----", "big"), int.from_bytes(b"hkid", "big"),
                                            None, C.sizeof(key), None, C.byref(key))
        if status or key.signature != self.signature or key.id != self.serial or not self.hot_key:
            return -9874  # eventNotHandledErr
        if self.lib.GetEventKind(event) == 6:
            self.held = False
        elif not self.held:
            self.held = True
            self.host.page("toggleQuickType", "toggle")
            if self.host.tap:
                self.host.tap.dispatch(TalkKeyMachine.chord, uptime())
            self.host.emit({"event": "quick_key"})
        return 0

    def translate(self, key):
        lib = self.lib
        source = lib.TISCopyCurrentKeyboardLayoutInputSource()
        if source:
            try:
                data = lib.TISGetInputSourceProperty(source, C.c_void_p.in_dll(lib, "kTISPropertyUnicodeKeyLayoutData"))
                if data:
                    layout = lib.CFDataGetBytePtr(data)
                    keyboard = lib.LMGetKbdType()
                    for code in range(51):
                        dead, count, char = C.c_uint32(), C.c_uint32(), C.c_uint16()
                        status = lib.UCKeyTranslate(layout, code, 3, 0, keyboard, 1, C.byref(dead), 1,
                                                    C.byref(count), C.byref(char))
                        if not status and count.value == 1 and chr(char.value).upper() == key:
                            return code
            finally:
                lib.CFRelease(source)
        return ANSI[key]

    def symbolic_owner(self, code, mods):
        keys = C.c_void_p()
        if self.lib.CopySymbolicHotKeys(C.byref(keys)) or not keys:
            return None
        try:
            for entry in objc.objc_object(c_void_p=keys.value):
                if (entry.get("kHISymbolicHotKeyEnabled") and entry.get("kHISymbolicHotKeyCode") == code
                        and entry.get("kHISymbolicHotKeyModifiers") == mods):
                    return "Spotlight" if (code, mods) == (49, 256) else "macOS"
        finally:
            self.lib.CFRelease(keys)
        return None

    def unregister(self):
        if self.hot_key:
            self.lib.UnregisterEventHotKey(self.hot_key)
        self.hot_key = self.current = None
        self.held = False

    def arm(self, chord, request=None):
        reason = owner = None
        if chord in (None, "off"):
            self.unregister()
            chord = None
        elif not (parsed := quick_chord(chord, self.translate)):
            reason = "Rook cannot use this shortcut. Choose a different key combination."
        elif parsed != self.current:
            owner = self.symbolic_owner(*parsed)
            key, replacement = EventHotKeyID(self.signature, self.serial + 1), C.c_void_p()
            status = (self.lib.RegisterEventHotKey(*parsed, key, self.target, 1, C.byref(replacement))
                      if self.handler else -9874)
            if not status:
                self.unregister()
                self.hot_key, self.serial, self.current = replacement, key.id, parsed
            elif owner == "Spotlight":
                reason = "Spotlight uses Command+Space. Disable its shortcut in System Settings or choose another shortcut."
            elif owner:
                reason = "macOS uses this shortcut. Change it in System Settings or choose another shortcut."
            elif status == -9878:
                owner = "another app"
                reason = "Another app uses this shortcut. Choose another shortcut or change the other app's shortcut."
            else:
                reason = "macOS could not register this shortcut. Choose a different key combination."
        if not reason:
            self.chord = chord
        if request is not None:
            response = {"event": "quick_key_armed", "request_id": request, "key": chord}
            if reason:
                response.update(event="quick_key_refused", reason=reason, owner=owner or "macOS")
            self.host.emit(response)

    def stop(self):
        self.unregister()
        if self.handler:
            self.lib.RemoveEventHandler(self.handler)


def accessibility(prompt=False):
    lib = C.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    if not prompt:
        lib.AXIsProcessTrusted.argtypes = []
        lib.AXIsProcessTrusted.restype = C.c_bool
        return lib.AXIsProcessTrusted()
    lib.AXIsProcessTrustedWithOptions.argtypes = [C.c_void_p]
    lib.AXIsProcessTrustedWithOptions.restype = C.c_bool
    key = objc.objc_object(c_void_p=C.c_void_p.in_dll(lib, "kAXTrustedCheckOptionPrompt").value)
    options = NS.NSDictionary.dictionaryWithObject_forKey_(True, key)
    return lib.AXIsProcessTrustedWithOptions(objc.pyobjc_id(options))


def check_access():
    import AVFoundation as AV
    status = AV.AVCaptureDevice.authorizationStatusForMediaType_(AV.AVMediaTypeAudio)
    return {"type": "access", "microphone": {1: "restricted", 2: "denied", 3: "allowed"}.get(status, "not asked"),
            "input": bool(Q.CGPreflightListenEventAccess()), "screen": bool(Q.CGPreflightScreenCaptureAccess()),
            "accessibility": accessibility()}


GRANTS = ("microphone", "input", "screen", "accessibility")


def request_access(grant, done):
    if grant == "microphone":
        import AVFoundation as AV
        timer = NS.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(120, False, lambda _: done(check_access()))

        def answered():
            if timer.isValid():
                timer.invalidate()
                done(check_access())

        AV.AVCaptureDevice.requestAccessForMediaType_completionHandler_(
            AV.AVMediaTypeAudio, lambda granted: AppHelper.callAfter(answered))
        return
    if grant == "input":
        Q.CGRequestListenEventAccess()
    elif grant == "screen":
        Q.CGRequestScreenCaptureAccess()
    elif grant == "accessibility":
        accessibility(True)
    else:
        raise ValueError("Usage: RookHelper --request-access microphone|input|screen|accessibility")
    AppHelper.callLater(0.5, lambda: done(check_access()))


def tcc_name():
    exe = Path(sys.executable)
    if os.environ.get("ROOK_MAC_TIER") == "2" or exe.parent.name == "MacOS":
        return "Rook"
    try:
        return exe.resolve().name or "python3.12"
    except OSError:
        return exe.name or "python3.12"


MEDIA_KEYS = {"play": 16, "play-pause": 16, "next": 17, "previous": 18}
MEDIA_USAGE = "Usage: RookHelper --media-key play"
CAPTURE_USAGE = "Usage: RookHelper --capture-focused --max-width PIXELS"


def media_key(action):
    if action not in MEDIA_KEYS:
        return {"error": MEDIA_USAGE}
    if not accessibility():
        return {"error": f"Accessibility is not allowed for {tcc_name()}."}
    make = A.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_
    events = [make(A.NSEventTypeSystemDefined, (0, 0), state << 8, 0, 0, None, 8,
                   (MEDIA_KEYS[action] << 16) | (state << 8), -1) for state in (10, 11)]
    pair = [event and event.CGEvent() for event in events]
    if not all(pair):
        return {"error": "The play/pause key event could not be made."}
    for event in pair:
        Q.CGEventPost(Q.kCGHIDEventTap, event)
    return {"ok": True}


def app_windows(pid):
    flags = Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements
    for info in Q.CGWindowListCopyWindowInfo(flags, Q.kCGNullWindowID) or ():
        if (info.get(Q.kCGWindowOwnerPID) != pid or info.get(Q.kCGWindowLayer) != 0
                or info.get(Q.kCGWindowAlpha, 0) <= 0):
            continue
        bounds = info.get(Q.kCGWindowBounds)
        if bounds and bounds.get("Width", 0) > 1 and bounds.get("Height", 0) > 1:
            yield info


def worker(function, done):
    def run():
        with objc.autorelease_pool():
            try:
                function()
            except Exception as error:
                done({"error": str(error)})
    threading.Thread(target=run, daemon=True).start()


def capture_focused(max_width, done):
    if not number(max_width) or max_width <= 0:
        done({"error": CAPTURE_USAGE})
        return
    front = A.NSWorkspace.sharedWorkspace().frontmostApplication()
    bundle = NS.NSBundle.mainBundle().bundleIdentifier()
    pid = front.processIdentifier() if front else None
    own = not front or pid == os.getpid() or (bundle and front.bundleIdentifier() == bundle)
    excluded = {window.windowNumber() for window in A.NSApplication.sharedApplication().windows()}
    app = str(front.localizedName() or "") if front else ""

    def begin():
        if not Q.CGPreflightScreenCaptureAccess():
            done({"error": f"Screen Recording is not allowed for {tcc_name()}."})
            return
        if own:
            done({"error": "No other app is in front."})
            return
        ids = [info[Q.kCGWindowNumber] for info in app_windows(pid)
               if info.get(Q.kCGWindowNumber) is not None and info[Q.kCGWindowNumber] not in excluded]
        if not ids:
            done({"error": "The front app has no window on screen."})
            return
        import ScreenCaptureKit as SC

        def content_ready(content, error):
            try:
                windows = {w.windowID(): w for w in content.windows() if w.owningApplication()
                           and w.owningApplication().processID() == pid} if content else {}
                window = next((windows[i] for i in ids if i in windows), None)
                if not window:
                    done({"error": error.localizedDescription() if error else
                          "ScreenCaptureKit does not list the front window."})
                    return
                capture(window)
            except Exception as exc:
                done({"error": str(exc)})

        def capture(window):
            filt = SC.SCContentFilter.alloc().initWithDesktopIndependentWindow_(window)
            scale = filt.pointPixelScale() if filt.pointPixelScale() > 0 else 1.0
            size = filt.contentRect().size
            w, h = size.width * scale, size.height * scale
            if not (w >= 1 and h >= 1):
                done({"error": "The front window has no size."})
                return
            shrink = min(1.0, max_width / w)
            config = SC.SCStreamConfiguration.new()
            config.setWidth_(max(1, math.floor(w * shrink + 0.5)))
            config.setHeight_(max(1, math.floor(h * shrink + 0.5)))
            config.setScalesToFit_(True)
            config.setShowsCursor_(False)
            config.setIgnoreShadowsSingleWindow_(True)
            title = str(window.title() or "")

            def captured(image, error):
                if not image:
                    done({"error": error.localizedDescription() if error else "The capture returned no image."})
                    return

                def encode():
                    rep = A.NSBitmapImageRep.alloc().initWithCGImage_(image)
                    jpeg = rep.representationUsingType_properties_(A.NSBitmapImageFileTypeJPEG,
                                                                   {A.NSImageCompressionFactor: 0.8})
                    if not jpeg:
                        done({"error": "The window could not be encoded as JPEG."})
                        return
                    done({"app": app, "title": title, "width": Q.CGImageGetWidth(image),
                          "height": Q.CGImageGetHeight(image), "jpeg": str(jpeg.base64EncodedStringWithOptions_(0))})

                # The PyObjC proxy retains the image through encoding, even for a main-queue completion.
                worker(encode, done)

            SC.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_(filt, config, captured)

        SC.SCShareableContent.getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(
            True, True, content_ready)

    worker(begin, done)


def service(method, params, done):
    try:
        if method == "capture_focused":
            capture_focused(params.get("max_width", 2000), done)
        elif method == "check_access":
            done(check_access())
        elif method == "request_access":
            request_access(params.get("grant"), done)
        elif method == "media_key":
            done(media_key(params.get("action", params.get("key"))))
        else:
            done({"error": "Unknown Mac host method."})
    except Exception as error:
        done({"error": str(error)})


def rpc(message, emit):
    def respond(result):
        error = result.get("error")
        emit({"type": "rpc_result", "id": message.get("id"), "ok": error is None,
              "result": result if error is None else None, "error": error})

    service(message.get("method"), message.get("params") or {}, respond)


def one_shot(method, params):
    load_frameworks()
    app = A.NSApplication.sharedApplication()
    app.setActivationPolicy_(A.NSApplicationActivationPolicyAccessory)
    if method == "request_access":
        app.finishLaunching()
    result = queue.SimpleQueue()
    service(method, params, result.put)
    deadline = time.monotonic() + (121 if method == "request_access" else 30)
    while result.empty() and time.monotonic() < deadline:
        NS.NSRunLoop.mainRunLoop().runUntilDate_(NS.NSDate.dateWithTimeIntervalSinceNow_(0.05))
    payload = result.get() if not result.empty() else {"error": "The capture ended with no answer."}
    write_json(payload)
    return int("error" in payload)


def viewer_event(body):
    action = body.get("action")
    event = {"event": action}
    if action == "rendered":
        if not isinstance(body.get("id"), str) or not body["id"] or type(body.get("ok")) is not bool:
            return None
        event.update(id=body["id"], ok=body["ok"])
        for key in ("said", "error"):
            if key in body:
                if not isinstance(body[key], str):
                    return None
                event[key] = body[key]
        if "errors" in body:
            if not isinstance(body["errors"], list) or not all(isinstance(e, str) for e in body["errors"]):
                return None
            event["errors"] = body["errors"]
    elif action in ("shown", "closed", "show_error", "open_media"):
        key = "media_id" if "media_id" in body else "path"
        value = body.get(key)
        if not isinstance(value, str) or not value:
            return None
        if key == "media_id" and not re.fullmatch(r"[A-Za-z0-9_-]{24}", value):
            return None
        event[key] = value
        if action == "shown":
            if body.get("kind") not in ("image", "animation", "video"):
                return None
            event["kind"] = body["kind"]
            for key in ("width", "height"):
                n = body.get(key)
                if not number(n) or not 1 <= n <= 0xffffffff or int(n) != n:
                    return None
                event[key] = n
        elif action != "open_media":
            key = "why" if action == "closed" else "error"
            if not isinstance(body.get(key), str):
                return None
            event[key] = body[key]
    else:
        return None
    return event if len(body) == len(event) else None


def panel_event(body):
    action = body.get("action")
    mode = {"mode": "overlay"} if body.get("mode") == "overlay" else {}
    if action == "close" and body.get("event") == "panel_request" and isinstance(body.get("request_id"), str):
        return {"event": "panel_request", "action": "close", "request_id": body["request_id"], **mode}
    if action == "panel_close":
        return {"event": action, **mode}
    if action == "typed":
        text = body["text"] if isinstance(body.get("text"), str) else ""
        images = body["images"] if isinstance(body.get("images"), list) else []
        if text or images:
            return {"type": "typed", "text": text, "images": images}
    if action == "permission":
        card, allow, answers = body.get("card"), body.get("allow"), body.get("answers")
        if (isinstance(card, str) and card and type(allow) is bool and isinstance(answers, dict)
                and all(isinstance(k, str) and isinstance(v, str) for k, v in answers.items())):
            return {"event": action, "allow": allow, "card": card, "answers": answers}
    if action in ("interrupt", "pause", "resume"):
        return {"event": action}
    if action == "debug_replay" and body.get("shift", True) is True:
        return {"event": action, "shift": True}
    if action == "loop_click" and type(body.get("shift")) is bool:
        return {"event": action, "shift": body["shift"]}
    if action == "answer_closed" and isinstance(body.get("answer"), str) and type(body.get("newest")) is bool:
        return {"event": action, "answer": body["answer"], "newest": body["newest"]}
    return viewer_event(body)


def monitor_id(screen):
    return str(screen.deviceDescription().get("NSScreenNumber") or screen.localizedName() or "") if screen else ""


def screen_named(name):
    if not name:
        return None
    screens = A.NSScreen.screens()
    return (next((s for s in screens if monitor_id(s) == name), None)
            or next((s for s in screens if s.localizedName() == name), None))


def screen_point(event):
    point = event.locationInWindow()
    return event.window().convertPointToScreen_(point) if event.window() else point


def logical_rect(frame, top):
    return {"x": frame.origin.x, "y": top - A.NSMaxY(frame), "w": frame.size.width, "h": frame.size.height}


def dock_width(command, width):
    value = command.get("width")
    return max(1, min(max(280, min(480, int(value) if number(value) else 360)), int(width * 0.30)))


def park_point(rx, ry, w, h):
    px, py = min(100, w / 2), min(44, h / 2)
    return max(px, min(rx * w, w - px)), max(py, min(ry * h, h - py))


def active_screen():
    front = A.NSWorkspace.sharedWorkspace().frontmostApplication()
    screens = A.NSScreen.screens()
    if not screens or not front or front.processIdentifier() == os.getpid():
        return None
    info = next(app_windows(front.processIdentifier()), None)
    if not info:
        return None
    b = info[Q.kCGWindowBounds]
    window = A.NSMakeRect(b["X"], A.NSMaxY(screens[0].frame()) - b["Y"] - b["Height"], b["Width"], b["Height"])
    best, most = None, 0
    for screen in screens:
        size = A.NSIntersectionRect(window, screen.frame()).size
        if size.width * size.height > most:
            best, most = screen, size.width * size.height
    return best


def timer(seconds, callback, repeat=True):
    clock = NS.NSTimer.timerWithTimeInterval_repeats_block_(seconds, repeat, callback)
    NS.NSRunLoop.mainRunLoop().addTimer_forMode_(clock, NS.NSRunLoopCommonModes)
    return clock


def dictionary(value):
    # Keep CFBoolean distinct from integer zero and convert nested NSNull and NSArray proxies.
    if isinstance(value, NS.NSDictionary):
        data, error = NS.NSJSONSerialization.dataWithJSONObject_options_error_(value, 0, None)
        if data and not error:
            return json.loads(bytes(data))
    return None


class SpatialDrag:
    def __init__(self, host):
        self.host = host
        self.generation = self.seq = 0
        self.token = self.request = self.origin = self.pending = self.pending_gen = self.target_monitor = None
        self.in_flight = self.finishing = self.settling = False
        self.timer = self.settle_timer = self.local = self.global_monitor = None
        self.hero = 0

    def expand(self, area, stage):
        h = self.host
        old = h.panel.frame()
        sx, sy, zoom = stage
        start = [sx + A.NSMidX(old) - A.NSMidX(area), sy + A.NSMaxY(area) - A.NSMaxY(old), zoom]
        with h.placement():
            if h.dust:
                h.dust.set_idle(False)
                h.dust.set_dragging(True)
                if not h.dust.surface:
                    h.dust.apply_stage(start, None)
            h.frame(area)
        return start

    def start(self, body):
        h = self.host
        request = body.get("request")
        if not number(request):
            return
        if body.get("revision") != h.revision or (self.token and not self.settling):
            h.page("spatialCancel", {"request": request})
            return
        self.stop_input()
        h.cancel_motion()
        screen = (h.companion or (screen_named(h.dock.get("monitor")) if h.docked else h.panel.screen())
                  or A.NSScreen.mainScreen())
        if not screen:
            h.page("spatialCancel", None)
            return
        press = h.panel.down_point
        self.origin = {"mode": "companion" if h.companion else "panel" if h.docked else "peek" if h.peek_visible else "overlay",
                       "revision": h.revision, "displayId": monitor_id(screen), "side": h.dock.get("side", "right"),
                       "width": dock_width(h.dock, screen.visibleFrame().size.width), "demo": h.dock.get("demo", "live"),
                       "spot": [h.rx, h.ry], "hold": h.hold or {},
                       "press": {"x": press.x, "y": A.NSMaxY(A.NSScreen.screens()[0].frame()) - press.y}}
        self.target_monitor = None
        h.hold = self.pending_gen = None
        self.request = request
        token = self.token = str(uuid.uuid4()).upper()
        h.update_mouse_timer(True)
        self.generation += 1
        self.seq = 0
        self.finishing = self.settling = False
        self.hero = 1 if h.docked else 0
        self.start_surface = h.dust.surface if h.dust else None
        stage = body.get("stage")
        self.expand(screen.visibleFrame(), stage if metal.numbers(stage, 3) else [0, 0, 1])

        def observe(event):
            if token != self.token:
                return event
            if event.type() == A.NSEventTypeLeftMouseUp:
                self.track(event)
            elif (event.type() == A.NSEventTypeRightMouseDown
                  or (event.type() == A.NSEventTypeKeyDown and event.keyCode() == 53)):
                self.cancel()
                return None
            return event

        def global_event(event):
            observe(event)

        mask = A.NSEventMaskLeftMouseUp | A.NSEventMaskRightMouseDown | A.NSEventMaskKeyDown
        self.local = A.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(mask, observe)
        self.global_monitor = A.NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(mask, global_event)
        if hasattr(h.web, "displayLinkWithTarget_selector_"):
            self.timer = h.web.displayLinkWithTarget_selector_(h.delegate, "dragFrame:")
        if self.timer:
            hz = screen.maximumFramesPerSecond() or 60
            self.timer.setPreferredFrameRateRange_((min(60, hz), hz, hz))
            self.timer.addToRunLoop_forMode_(NS.NSRunLoop.mainRunLoop(), NS.NSRunLoopCommonModes)
        else:
            self.timer = timer(1 / 60, lambda clock: self.track())
        self.track()

    def stop_input(self):
        if self.timer:
            self.timer.invalidate()
        if self.settle_timer:
            self.settle_timer.invalidate()
        for monitor in (self.local, self.global_monitor):
            if monitor:
                A.NSEvent.removeMonitor_(monitor)
        self.timer = self.settle_timer = self.local = self.global_monitor = self.pending = None

    def clear(self):
        self.stop_input()
        self.finishing = self.settling = False
        self.token = self.origin = None
        h = self.host
        h.hover_pos = None
        if h.dust:
            h.dust.set_peek(h.peek_visible)
            h.dust.set_dragging(False)
            h.dust.set_idle(h.at_rest)
            h.sync_hero()
        if not h.panel.takes_keys and h.panel.isKeyWindow():
            h.hand_back()

    def cancel(self):
        if not self.token:
            return
        h = self.host
        h.page("spatialCancel", {"dragToken": self.token, "request": self.request})
        if self.origin:
            h.hold = self.origin.get("hold") or None
            if h.dust:
                h.dust.apply_stage(None, self.start_surface)
        self.settled()

    def settled(self):
        h, token = self.host, self.token
        monitor = self.target_monitor or (self.origin or {}).get("displayId") or h.dock.get("monitor")
        self.target_monitor = None
        old = h.panel.frame()
        with h.placement():
            h.restore(monitor)
            frame = h.panel.frame()
            dx, dy = old.origin.x - frame.origin.x, A.NSMaxY(frame) - A.NSMaxY(old)
            h.hits = [A.NSOffsetRect(hit, dx, dy) for hit in h.hits]
            h.hits_version += 1
            zoom = h.dust.stage[2] if h.dust and h.dust.stage else None
            self.clear()
            if h.dust and h.docked:
                h.dust.apply_stage([0, 2, zoom or min(0.82, frame.size.width / 350)], None)
        h.update_mouse()
        h.page("spatialRestored", {"dragToken": token, "width": frame.size.width, "height": frame.size.height})

    def watchdog(self, seconds):
        token = self.token

        def expired(clock):
            if self.settling and self.token == token:
                self.cancel()

        self.settle_timer = timer(seconds, expired, False)

    def track(self, release=None):
        if not self.token:
            return
        buttons = A.NSEvent.pressedMouseButtons()
        if real_down(53) or buttons & 2:
            self.cancel()
            return
        if self.finishing:
            return
        h = self.host
        self.finishing = release is not None or not buttons & 1
        mouse, ts = (screen_point(release), release.timestamp()) if release else (A.NSEvent.mouseLocation(), uptime())
        if self.finishing and not release and h.panel.up_time > 0:
            mouse, ts = h.panel.up_point, h.panel.up_time
        screens = list(A.NSScreen.screens())
        screen = next((s for s in screens if A.NSPointInRect(mouse, s.frame())), None)
        if not screen and screens:
            screen = h.panel.screen() if h.panel.screen() in screens else screens[0]
        if not screen or A.NSIsEmptyRect(screen.visibleFrame()):
            self.cancel()
            return
        top = A.NSMaxY(screens[0].frame())
        home = h.panel_frame(screen)
        area = screen.visibleFrame()
        mon_id, mon_name = monitor_id(screen), screen.localizedName() or ""
        home_match = bool(h.companion_home and (
            mon_id.casefold() == h.companion_home.casefold()
            or h.companion_home.casefold() in mon_name.casefold()))
        destination = {"monitor": mon_id, "monitor_name": mon_name,
                       "isCompanionHome": home_match or (self.origin["mode"] == "companion" and mon_id == self.origin["displayId"]),
                       "area": logical_rect(area, top), "width": dock_width(h.dock, area.size.width),
                       "home": {"x": A.NSMidX(home), "y": top - A.NSMaxY(home) + 110}}
        self.seq += 1
        self.pending = {"dragToken": self.token, "sampleSeq": self.seq, "gen": self.generation,
                        "request": self.request, "origin": self.origin, "revision": self.origin["revision"],
                        "session": h.session, "press": self.origin["press"], "time": ts,
                        "pointer": {"x": mouse.x, "y": top - mouse.y}, "screen": destination,
                        "frames": [logical_rect(s.frame(), top) for s in screens], "index": screens.index(screen)}
        self.send()

    def send(self):
        if self.in_flight or not self.pending:
            return
        import WebKit as W
        sample, terminal = self.pending, self.finishing
        self.pending, self.in_flight = None, True
        method = "spatialDrop" if terminal else "spatialTick"

        def completed(value, error):
            # A cancelled call owns the slot until WebKit releases it.
            self.in_flight = False
            if self.token == sample["dragToken"] and terminal == self.finishing:
                result = dictionary(value)
                screen = screen_named(sample["screen"]["monitor"])
                if (error or not result or result.get("dragToken") != self.token or not screen
                        or result.get("sampleSeq") != sample["sampleSeq"] or real_down(53)):
                    self.cancel()
                else:
                    with self.host.placement():
                        self.hero = result.get("hero", 0)
                        self.host.frame(screen.visibleFrame())
                        self.host.panel_state(result)
                    if terminal:
                        self.finish(result, sample)
            self.send()

        self.host.web.callAsyncJavaScript_arguments_inFrame_inContentWorld_completionHandler_(
            f"return window.rookPresenceHost.{method}(sample)", {"sample": sample}, None,
            W.WKContentWorld.pageWorld(), completed)

    def valid(self, commit, monitor):
        if not isinstance(commit, dict) or not self.origin:
            return False
        origin_mode = self.origin["mode"]
        if self.host.companion and origin_mode != "companion":
            return False
        mode = commit.get("mode")
        if origin_mode == "companion" and mode == "companion":
            return False
        parked = mode == origin_mode == "peek"
        return (commit.get("session") == self.host.session and commit.get("gen") == self.generation
                and commit.get("revision") == self.origin["revision"] and commit.get("monitor") == monitor
                and commit.get("origin") == origin_mode and mode in ("overlay", "panel", "peek", "companion")
                and commit.get("event") == ("peek_parked" if parked else "mode_commit")
                and (mode != "panel" or commit.get("side") in ("left", "right"))
                and (mode != "peek" or (number(commit.get("rx")) and number(commit.get("ry")))))

    def finish(self, result, sample):
        h = self.host
        self.settling = True
        self.stop_input()
        commit = result.get("commit")
        if "commit" in result:
            screen = sample["screen"]
            monitor = screen["monitor"]
            if not self.valid(commit, monitor):
                self.cancel()
                return
            self.pending_gen = None if commit["event"] == "peek_parked" else self.generation
            left_companion = self.origin["mode"] == "companion"
            if commit["mode"] == "companion":
                h.docked = h.peek = False
                h.companion_name = h.companion_home or screen["monitor_name"] or monitor
                h.companion = screen_named(monitor)
            else:
                if left_companion:
                    h.companion_name = ""
                    h.companion = None
                h.docked = commit["mode"] == "panel"
                h.dock = {"open": h.docked, "revision": h.revision, "monitor": monitor, "width": screen["width"],
                          "side": commit["side"], "demo": self.origin["demo"] if h.docked else "live"}
                if not h.docked:
                    h.peek = commit["mode"] == "peek"
                    if h.peek:
                        h.desired = h.current = monitor
                        h.rx, h.ry = commit["rx"], commit["ry"]
                    else:
                        h.hold = {"monitor": monitor, "focus": monitor_id(active_screen())}
            self.target_monitor = monitor
            self.origin = None
            h.emit(commit)
            if h.companion:
                h.page("spatialFinish", self.token)
                self.clear()
                h.page("companionChanged", h.companion_name)
                h.frame(h.companion.visibleFrame())
                return
            if left_companion:
                h.page("companionChanged", None)
        self.watchdog(0.45)
        h.page("spatialFinish", self.token)


class Host:
    def __init__(self, args, emit):
        self.args, self.emit = args, emit
        self.session = str(uuid.uuid4()).upper()
        self.revision = self.rx = self.ry = self.min_width = self.min_height = 0
        self.desired = self.current = self.companion_name = self.companion_home = ""
        self.companion = self.hold = self.follow = self.outside = self._outside_down = None
        self.dust = self.hero_bg = self.tap = self.quick = self.panel = self.web = None
        self.mouse_cache = self.hover_pos = None
        self.hits_version = 0
        self.loaded = self.peek = self.docked = self.panel_open = self.quick_open = False
        self.at_rest = True
        self.dock, self.hits, self.monitors = {}, [], []
        self.follow_timer = self.mouse_timer = None
        self.mouse_interval = 0.05
        self.drag = SpatialDrag(self)
        self.smoke = args.smoke_seconds is not None

    @property
    def peek_visible(self):
        return self.peek and not self.docked and not self.companion

    def js(self, script, callback=None):
        self.web.evaluateJavaScript_completionHandler_(script, callback)

    def page(self, method, value):
        self.js(f"window.rookPresenceHost?.{method}({json.dumps(value, allow_nan=False)})")

    @contextmanager
    def placement(self):
        Q.CATransaction.begin()
        Q.CATransaction.setDisableActions_(True)
        try:
            yield
            dust = self.dust
            if dust and dust.engine and dust.dirty:
                previous = (dust.width, dust.height, dust.anchor) if dust.tier != (0, 0) else None
                if not dust.commit_surface():
                    dust.fail()
                elif dust.clock and previous != (dust.width, dust.height, dust.anchor):
                    dust.display(dust.last_tick)
        finally:
            Q.CATransaction.commit()

    def frame(self, frame):
        if self.panel.frame() != frame:
            self.panel.setFrame_display_(frame, True)
            self.mouse_cache = self.hover_pos = None
            if self.dust:
                self.dust.bounds_changed()
            if self.loaded and not self.drag.token:
                self.page("refreshHits", None)
        self.sync_hero()

    def sync_hero(self):
        if not self.hero_bg:
            return
        alpha = self.drag.hero if self.drag.token else int(self.docked)
        if not alpha:
            self.hero_bg.setHidden_(True)
            return
        bounds = self.panel.contentView().bounds()
        width = self.dock.get("width", bounds.size.width)
        x = 0 if self.dock.get("side") == "left" else bounds.size.width - width
        frame = A.NSMakeRect(x, bounds.size.height - 216, width, 216)
        if self.hero_bg.frame() != frame or self.hero_bg.isHidden():
            self.hero_bg.setFrame_(frame)
            self.hero_bg.setNeedsDisplay_(True)
        self.hero_bg.setAlphaValue_(alpha)
        self.hero_bg.setHidden_(False)

    def panel_frame(self, screen):
        visible = screen.visibleFrame() if screen else A.NSMakeRect(0, 0, 1280, 800)
        full = screen.frame() if screen else visible
        width, height = visible.size
        w, h = self.args.width, self.args.height
        if self.panel_open:
            w = max(w, min(932, width))
            cap = min(0.7 * height, height - 32)
            h = max(h, min(228 + cap + 16, height - 24))
        w = min(width, max(w, min(self.min_width, width)))
        h = min(height, max(h, min(self.min_height, height - 24)))
        x = max(visible.origin.x, min(metal.rounded(A.NSMidX(full) - w / 2), A.NSMaxX(visible) - w))
        y = max(visible.origin.y, metal.rounded(A.NSMaxY(visible) - h - 24))
        return A.NSMakeRect(x, y, w, h)

    def cancel_motion(self):
        if self.follow:
            self.follow.invalidate()
        self.follow = None

    def move(self, screen, target, seconds):
        start = self.panel.frame()
        if (seconds <= 0 or not self.loaded or start == target
                or A.NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceMotion()):
            if self.peek:
                self.apply_peek(False)
            self.frame(target)
            self.page("setPanelDock", self.dock)
            return
        # Keep WebKit at one size for the whole glide, as for a drag into the rail.
        area = screen.visibleFrame()
        drag = self.drag
        drag.token = str(uuid.uuid4()).upper()
        drag.request = None
        drag.target_monitor = monitor_id(screen)
        drag.settling = True
        drag.hero = 0 if self.docked else 1
        stage = self.dust.stage if self.dust else None
        initial = drag.expand(area, stage or ([0, 0, 1] if self.docked else [0, 2, min(0.82, start.size.width / 350)]))
        if self.peek_visible:
            self.apply_peek(False)
        end = [A.NSMidX(target) - A.NSMidX(area), A.NSMaxY(area) - A.NSMaxY(target) + (2 if self.docked else 0), 1]
        drag.watchdog(seconds + 0.45)
        self.page("spatialDock", {"dragToken": drag.token, "dock": self.dock, "from": initial, "to": end,
                                  "duration": seconds * 1000})

    def follow_active(self, note=None):
        if self.peek or self.companion or self.docked or self.drag.token:
            return
        target = active_screen() if len(A.NSScreen.screens()) > 1 else None
        if not target:
            return
        if self.hold:
            if not self.hold["focus"]:
                self.hold["focus"] = monitor_id(target)
                return
            if self.hold["focus"] == monitor_id(target):
                return
            self.hold = None
        if self.panel.screen() and target.frame() == self.panel.screen().frame():
            self.cancel_motion()
            return
        if self.follow and self.follow_target.frame() == target.frame():
            return
        self.cancel_motion()
        self.follow_target = target

        def settled(clock):
            self.follow = None
            current = active_screen()
            if current and current.frame() == target.frame():
                self.frame(self.panel_frame(current))

        self.follow = timer(2.5 if self.at_rest else 0.6, settled, False)

    def restore(self, monitor):
        if self.companion:
            self.frame(self.companion.visibleFrame())
            return
        screen = screen_named(monitor) or A.NSScreen.mainScreen()
        if self.docked and screen:
            self.frame(self.dock_frame(screen))
        elif self.peek_visible and screen:
            self.frame(screen.visibleFrame())
        elif screen:
            self.frame(self.panel_frame(screen))

    def apply_peek(self, notify):
        screen = screen_named(self.desired) or screen_named(self.current) or A.NSScreen.mainScreen()
        if not screen or A.NSIsEmptyRect(screen.visibleFrame()):
            return
        area = screen.visibleFrame()
        w, h = area.size
        x, y = park_point(self.rx, self.ry, w, h)
        if self.dust:
            self.dust.set_peek(self.peek_visible)
        if self.peek_visible:
            self.cancel_motion()
            self.frame(area)
            self.current = monitor_id(screen)
            self.page("setPeek", {"on": True, "revision": self.revision, "cx": x, "cy": y,
                                  "area": {"x": 0, "y": 0, "w": w, "h": h}, "monitor": self.current,
                                  "monitorName": screen.localizedName() or self.current})
        else:
            self.page("setPeek", {"on": False, "revision": self.revision})
            if not self.docked and not self.companion:
                home = screen_named((self.hold or {}).get("monitor")) or self.panel.screen() or A.NSScreen.mainScreen()
                self.frame(self.panel_frame(home))
        if notify:
            self.emit({"event": "peek_applied", "companion_connected": bool(self.companion),
                       "revision": self.revision, "on": self.peek_visible, "monitor": monitor_id(screen),
                       "rx": x / w, "ry": y / h})

    def dock_frame(self, screen):
        area = screen.visibleFrame()
        width = self.dock["width"]
        x = area.origin.x if self.dock["side"] == "left" else A.NSMaxX(area) - width
        return A.NSMakeRect(x, area.origin.y, width, area.size.height)

    def apply_dock(self, command, screen, seconds, notify):
        self.cancel_motion()
        screen = screen_named(command.get("monitor")) or screen or A.NSScreen.mainScreen()
        self.docked = bool(command.get("open") and screen and not self.companion)
        if self.docked:
            self.hold = None
        self.watch_outside((self.panel_open or self.quick_open) and not self.docked)
        active = self.companion or screen
        area = active.visibleFrame() if active else A.NSZeroRect
        width = dock_width(command, area.size.width)
        left = command.get("side") == "left"
        self.dock = {"event": "panel_applied", "revision": self.revision, "open": self.docked, "width": width,
                     "side": "left" if left else "right", "monitor": monitor_id(active),
                     "monitor_name": active.localizedName() or "" if active else "",
                     "demo": command.get("demo", "live") if self.docked else "live",
                     "companion_connected": bool(self.companion)}
        if self.peek_visible:
            active = screen_named(self.desired) or screen_named(self.current) or A.NSScreen.mainScreen()
        if self.companion or self.peek_visible:
            if not active:
                return
            target = active.visibleFrame()
        else:
            target = self.dock_frame(active) if self.docked else self.panel_frame(active)
        self.move(active, target, 0 if self.companion else seconds)
        if notify:
            self.emit(self.dock)

    def refresh_companion(self, notify):
        screen = screen_named(self.companion_name)
        if not screen and self.companion_name:
            screen = next((s for s in A.NSScreen.screens()
                           if self.companion_name.casefold() in (s.localizedName() or "").casefold()), None)
        changed = bool(screen) != bool(self.companion)
        if changed:
            self.drag.cancel()
        self.companion = screen
        if screen:
            self.hold = None
            if self.docked:
                self.apply_dock({**self.dock, "open": False, "demo": "live"}, screen, 0, True)
        if changed:
            self.emit({"event": "companion_changed", "session": self.session, "connected": bool(screen),
                       "companion_connected": bool(screen), "monitor": monitor_id(screen),
                       "monitor_name": screen.localizedName() or "" if screen else "",
                       "side": self.dock.get("side", "right")})
            if notify:
                self.page("companionChanged", self.companion_name if screen else None)
        if self.drag.token or self.docked:
            return
        if screen:
            self.cancel_motion()
            self.frame(screen.visibleFrame())
        if self.peek:
            self.apply_peek(True)
        elif changed and not screen:
            self.frame(self.panel_frame(self.panel.screen() or A.NSScreen.mainScreen()))

    def screens_changed(self):
        pinned = self.dock.get("monitor")
        self.drag.cancel()
        self.hold = None
        self.refresh_companion(True)
        if self.docked:
            screen = screen_named(pinned)
            self.apply_dock(self.dock if screen else {**self.dock, "open": False, "demo": "live"}, screen, 0, True)
        elif not self.peek and not self.companion:
            self.cancel_motion()
            screen = self.panel.screen()
            self.frame(self.panel_frame(screen if screen in A.NSScreen.screens() else A.NSScreen.mainScreen()))

    def stage(self, body):
        if self.dust:
            self.dust.apply_stage(body.get("stage"), body.get("surface"))

    def watch_outside(self, watch):
        if not watch and self.outside:
            A.NSEvent.removeMonitor_(self.outside)
            self.outside = None
            self._outside_down = None
        elif watch and not self.outside:
            self._outside_down = None
            def clicked(event):
                if self.drag.token:
                    self._outside_down = None
                    return
                ev_type = event.type()
                loc = A.NSEvent.mouseLocation()
                if ev_type == A.NSEventTypeLeftMouseDown:
                    self._outside_down = (float(loc.x), float(loc.y))
                elif ev_type == A.NSEventTypeLeftMouseUp:
                    down = self._outside_down
                    self._outside_down = None
                    if down is not None and math.hypot(float(loc.x) - down[0], float(loc.y) - down[1]) < 8.0:
                        self.js("window.rookPresenceHost?.closeAnswer()")
            mask = A.NSEventMaskLeftMouseDown | A.NSEventMaskLeftMouseUp
            self.outside = A.NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(mask, clicked)

    def mouse_targets(self):
        seen, targets = set(), []
        for ta in self.web.trackingAreas() or ():
            owner = ta.owner()
            if (owner is not None and owner != self.web and (ta.options() & A.NSTrackingMouseMoved)
                    and id(owner) not in seen):
                seen.add(id(owner))
                targets.append(owner)
        return targets or [self.web]

    def mouse_move(self, point, flags, ts, kind="move"):
        wid = self.panel.windowNumber()
        targets = self.mouse_targets()
        if kind in ("enter", "exit"):
            ev_type = A.NSEventTypeMouseEntered if kind == "enter" else A.NSEventTypeMouseExited
            make_ee = A.NSEvent.enterExitEventWithType_location_modifierFlags_timestamp_windowNumber_context_eventNumber_trackingNumber_userData_
            ee = make_ee(ev_type, point, flags, ts, wid, None, 0, 0, None)
            sel = "mouseEntered:" if kind == "enter" else "mouseExited:"
            method = "mouseEntered_" if kind == "enter" else "mouseExited_"
            if ee:
                for target in targets:
                    if target.respondsToSelector_(sel):
                        getattr(target, method)(ee)
            if kind == "exit":
                return
        make = A.NSEvent.mouseEventWithType_location_modifierFlags_timestamp_windowNumber_context_eventNumber_clickCount_pressure_
        event = make(A.NSEventTypeMouseMoved, point, flags, ts, wid, None, 0, 0, 0)
        if event:
            for target in targets:
                if target.respondsToSelector_("mouseMoved:"):
                    target.mouseMoved_(event)

    def planet_hit(self, point):
        return A.NSPointInRect(point, self.panel.contentView().bounds()) and self.dust.planet_at(point)

    def update_planet(self, event, from_global=False):
        if not self.dust or (not self.dust.interactive and not self.dust.planet_hit):
            if not self.drag.token:
                self.update_mouse(event=event, from_global=from_global)
            return
        point = self.panel.convertPointFromScreen_(screen_point(event))
        hit = self.planet_hit(point)
        if hit == self.dust.planet_hit:
            if not self.drag.token:
                self.update_mouse(event=event, from_global=from_global)
            return
        self.dust.planet_hit = hit
        self.mouse_cache = self.hover_pos = None
        self.update_mouse(event=event, from_global=from_global)

    def update_mouse_timer(self, interactive):
        idle = (not interactive and not self.drag.token and not (self.dust and self.dust.planet_hit)
                and len(self.monitors) == 2 and all(self.monitors))
        interval = 0.25 if idle else 0.05
        if self.mouse_timer and interval != self.mouse_interval:
            self.mouse_timer.invalidate()
            self.mouse_interval = interval
            self.mouse_timer = timer(interval, self.update_mouse)

    def update_mouse(self, clock=None, event=None, from_global=False):
        take = False
        interactive = not self.panel.ignoresMouseEvents()
        at = pos = None
        if not self.smoke:
            at, frame = A.NSEvent.mouseLocation(), self.panel.frame()
            pressed = A.NSEvent.pressedMouseButtons()
            pos = (round(at.x, 1), round(at.y, 1))
            key = (*pos, pressed, frame, self.hits_version, interactive)
            if not self.drag.token and key == self.mouse_cache and not (from_global and interactive and pos != self.hover_pos):
                self.update_mouse_timer(interactive)
                return
            self.mouse_cache = key
            page = (at.x - frame.origin.x, A.NSMaxY(frame) - at.y)
            if self.dust:
                take = self.dust.planet_hit = self.dust.interactive and self.planet_hit(self.panel.convertPointFromScreen_(at))
            take = take or any(A.NSPointInRect(page, rect) for rect in self.hits)
            if interactive and pressed:
                take = True
        if take != interactive:
            if not take:
                self.hover_pos = None
                self.mouse_move((-1, -1), 0, uptime(), "exit")
            self.panel.setIgnoresMouseEvents_(not take)
            if take and at is not None and not self.drag.token:
                self.hover_pos = pos
                point = self.panel.convertPointFromScreen_(at)
                flags = event.modifierFlags() if event else A.NSEvent.modifierFlags()
                ts = event.timestamp() if event else uptime()
                self.mouse_move(point, flags, ts, "enter")
            elif not take:
                self.js("window.rookPresenceHost?.clearHover()")
        elif (take and from_global and at is not None and pos != self.hover_pos and not self.drag.token
              and event and event.type() == A.NSEventTypeMouseMoved):
            self.hover_pos = pos
            point = self.panel.convertPointFromScreen_(at)
            self.mouse_move(point, event.modifierFlags(), event.timestamp(), "move")
        self.update_mouse_timer(take)

    def hand_back(self):
        self.panel.orderOut_(None)
        self.panel.orderFrontRegardless()

    def panel_state(self, body):
        if isinstance(body.get("dragToken"), str) and body["dragToken"] != self.drag.token:
            return
        hits = body.get("hits")
        self.hits = [A.NSMakeRect(*hit) for hit in hits if metal.numbers(hit, 4)] if isinstance(hits, list) else []
        self.hits_version += 1

        def size(value):
            return metal.rounded(min(value, 10000)) if number(value) and value > 0 else 0

        width, height = size(body.get("minWidth")), size(body.get("minHeight"))
        opened = bool(body.get("open"))
        resize = (width, height, opened) != (self.min_width, self.min_height, self.panel_open)
        self.min_width, self.min_height, self.panel_open = width, height, opened
        keys = bool(body.get("keys", opened))
        become = False
        if keys != self.panel.takes_keys:
            self.panel.takes_keys = keys
            if keys and not self.smoke:
                become = True
            elif not keys and self.panel.isKeyWindow():
                if self.drag.token:
                    self.panel.makeFirstResponder_(None)
                else:
                    self.hand_back()
        self.quick_open = body.get("quick") is True
        self.watch_outside((opened or self.quick_open) and not self.docked and not body.get("docked"))
        if resize and not (self.drag.token or self.docked or self.peek or self.companion):
            self.frame(self.panel_frame(self.panel.screen() or A.NSScreen.mainScreen()))
        if become:
            self.panel.makeKeyAndOrderFront_(None)
            if self.panel.firstResponder() != self.web:
                self.panel.makeFirstResponder_(self.web)
        self.stage(body)
        self.update_mouse()

    def panel_message(self, body):
        action = body.get("action")
        if action == "panel_state":
            viewport = body.get("viewport")
            if self.drag.token or (metal.numbers(viewport, 2) and
                                   any(abs(a - b) > 1 for a, b in zip(viewport, self.panel.frame().size))):
                return
            self.panel_state(body)
        elif action == "spatial_start":
            self.drag.start(body)
        elif action == "spatial_cancel" and body.get("request") == self.drag.request:
            self.drag.cancel()
        elif (action in ("spatial_frame", "spatial_settled") and self.drag.settling
              and body.get("dragToken") == self.drag.token):
            self.drag.hero = body.get("hero", 0)
            self.panel_state(body)
            if action == "spatial_settled":
                self.drag.settled()
            else:
                with self.placement():
                    self.sync_hero()
        elif action == "open_url" and isinstance(body.get("url"), str):
            url = NS.NSURL.URLWithString_(body["url"])
            if url and (url.scheme() or "").lower() in ("http", "https"):
                A.NSWorkspace.sharedWorkspace().openURL_(url)
        elif action == "copy_text" and isinstance(body.get("text"), str) and body["text"]:
            pasteboard = A.NSPasteboard.generalPasteboard()
            pasteboard.clearContents()
            pasteboard.setString_forType_(body["text"], A.NSPasteboardTypeString)
        elif event := panel_event(body):
            self.emit(event)

    def mode_result(self, message):
        revision = message.get("revision")
        if (message.get("session") != self.session or not number(revision)
                or type(message.get("accepted")) is not bool):
            return
        stale = revision < self.revision
        self.revision = max(revision, self.revision)
        self.page("modeResult", message)
        if self.drag.pending_gen is None or self.drag.pending_gen != message.get("gen"):
            return
        self.drag.pending_gen = None
        if stale or message["accepted"]:
            return
        snapshot = message.get("snapshot")
        if not isinstance(snapshot, dict) or not isinstance(snapshot.get("peek"), dict):
            return
        base = snapshot["peek"]
        self.drag.clear()
        if "companion_screen" in snapshot:
            comp = snapshot["companion_screen"]
            self.companion_name = comp if isinstance(comp, str) and comp != "off" else ""
            self.refresh_companion(True)
        self.peek = bool(base.get("on"))
        self.desired = base.get("monitor")
        self.rx, self.ry = base.get("rx", 0), base.get("ry", 0)
        monitor = snapshot.get("monitor")
        screen = screen_named(monitor) or active_screen() or A.NSScreen.mainScreen()
        self.hold = ({"monitor": monitor_id(screen), "focus": monitor_id(active_screen())}
                     if not self.peek and monitor and not self.companion else None)
        self.apply_dock({**snapshot, "open": snapshot.get("panel")}, screen, 0, False)
        if not self.peek:
            self.apply_peek(False)

    def apply_mode(self, kind, message):
        revision = message.get("revision")
        monitor = message.get("monitor")
        if (not number(revision) or revision < self.revision or revision != int(revision)
                or not isinstance(monitor, str)):
            return
        if kind == "peek":
            if (type(message.get("on")) is not bool or not number(message.get("rx"))
                    or not number(message.get("ry"))):
                return
        elif (type(message.get("open")) is not bool or not isinstance(message.get("demo"), str)
              or message.get("side") not in ("left", "right")):
            return
        self.drag.cancel()
        self.drag.pending_gen = None
        self.revision = revision
        if kind == "peek":
            self.hold = None
            self.cancel_motion()
            self.peek, self.desired = message["on"], monitor
            self.rx, self.ry = message["rx"], message["ry"]
            self.apply_peek(True)
        else:
            screen = screen_named(monitor) or active_screen() or A.NSScreen.mainScreen()
            self.apply_dock(message, screen, 0.8 if message["open"] else 0.7 if self.docked else 0, True)

    def receive(self, message):
        kind = message["event"] if isinstance(message.get("event"), str) else "state"
        if kind == "rpc":
            rpc(message, self.emit)
        elif kind == "drag_cancel":
            self.drag.cancel()
        elif kind == "mode_result":
            self.mode_result(message)
        elif kind in ("peek", "panel"):
            self.apply_mode(kind, message)
        elif kind == "talk_keys":
            if self.tap:
                self.tap.arm(message.get("keys"), uptime())
        elif kind == "quick_key":
            request, key = message.get("request_id"), message.get("key")
            if ((isinstance(request, str) or number(request)) and "key" in message
                    and (key is None or isinstance(key, str))):
                self.quick.arm(key, request)
        elif kind == "quick_type":
            if message.get("action") in ("toggle", "open", "close"):
                self.page("toggleQuickType", message["action"])
        else:
            if kind == "panel_result" and number(message.get("revision")):
                self.revision = max(self.revision, message["revision"])
            if kind == "overlay" and isinstance(message.get("overlay"), dict):
                overlay = message["overlay"]
                if "companion_screen" in overlay:
                    name = overlay["companion_screen"]
                    self.companion_name = name if isinstance(name, str) and name != "off" else ""
                    self.refresh_companion(False)
                    if not self.companion:
                        overlay["companion_screen"] = None
                if "companion_home" in overlay:
                    home = overlay["companion_home"]
                    self.companion_home = home if isinstance(home, str) and home != "off" else ""
                state = overlay.get("state")
                if isinstance(state, str):
                    self.at_rest = (state in ("ready", "hidden", "result", "error")
                                    or (state == "thinking" and overlay.get("quiet") is True))
                    if self.dust:
                        self.dust.set_idle(self.at_rest and not self.drag.token)
            self.js(f"window.rookPresenceHost?.apply({json.dumps(kind)}, {json.dumps(message, allow_nan=False)})")

    def read_input(self):
        for message in messages():
            if message.get("quit"):
                AppHelper.callAfter(stop_app)
                return
            AppHelper.callAfter(self.receive, message)
        if not self.smoke:
            AppHelper.callAfter(stop_app)

    def allowed(self, url):
        return bool(url and url.path() == "/presence" and (url.scheme() or "").lower() == self.scheme
                    and (url.host() or "").lower() == self.hostname and url.port() == self.port)

    def read_message(self, message, name):
        frame = message.frameInfo()
        if (frame.isMainFrame() and message.name() == name and self.allowed(frame.request().URL())
                and self.allowed(self.web.URL())):
            return dictionary(message.body())
        return None

    def panel_info(self):
        return {"active": bool(A.NSApplication.sharedApplication().isActive()),
                "ignoresMouseEvents": bool(self.panel.ignoresMouseEvents()), "isOpaque": bool(self.panel.isOpaque())}

    def ready(self):
        url = self.web.URL()
        if not self.allowed(url):
            self.emit({"type": "blocked_navigation", "url": url.absoluteString() if url else ""})
            return
        self.loaded = True
        screen = self.panel.screen()
        self.emit({"type": "ready", "session": self.session, "companion_connected": bool(self.companion),
                   "monitor": monitor_id(screen), "monitor_name": screen.localizedName() or "" if screen else "",
                   "side": self.dock.get("side", "right"), "url": url.absoluteString(), **self.panel_info()})

    def smoke_exit(self):
        info = self.panel_info()

        def finish(result, error):
            host = dictionary(result) or {}
            if self.dust:
                if host.get("metal"):
                    host["frames"] = self.dust.frames
                if self.dust.callbacks:
                    self.emit({"type": "metal_callbacks", "seconds": self.dust.callbacks.copy()})
                if self.dust.samples:
                    self.emit({"type": "metal_presented", "seconds": self.dust.samples.copy()})
            self.emit({"type": "smoke", "loaded": self.loaded, **info, "host": host})
            stop_app()

        self.js("window.rookPresenceHost ? window.rookPresenceHost.info() : {}", finish)

    def start(self):
        import WebKit as W
        url = NS.NSURL.URLWithString_(self.args.url)
        self.scheme = (url.scheme() or "").lower() if url else ""
        self.hostname = (url.host() or "").lower() if url else ""
        self.port = url.port() if url else None
        if (self.scheme not in ("http", "https") or self.hostname not in ("127.0.0.1", "localhost")
                or not self.allowed(url)):
            self.emit({"type": "error", "error": f"Refusing non-loopback URL: {self.args.url}"})
            return False
        self.quick = QuickKey(self)
        self.activity = NS.NSProcessInfo.processInfo().beginActivityWithOptions_reason_(
            NS.NSActivityUserInitiatedAllowingIdleSystemSleep | NS.NSActivityLatencyCritical,
            "Keep Rook presence rendering at display refresh rate")
        PresencePanel, PresenceWebView, FirstMouseView, PanelHeroView, Delegate = app_classes(self)
        self.delegate = Delegate.new()
        frame = self.panel_frame(A.NSScreen.mainScreen())
        style = A.NSWindowStyleMaskBorderless | A.NSWindowStyleMaskNonactivatingPanel
        panel = self.panel = PresencePanel.alloc().initWithContentRect_styleMask_backing_defer_(
            frame, style, A.NSBackingStoreBuffered, False)
        panel.setLevel_(A.NSFloatingWindowLevel)
        panel.setOpaque_(False)
        panel.setBackgroundColor_(A.NSColor.clearColor())
        panel.setHasShadow_(False)
        panel.setAnimationBehavior_(A.NSWindowAnimationBehaviorNone)
        panel.setIgnoresMouseEvents_(True)
        panel.setAcceptsMouseMovedEvents_(True)
        panel.setHidesOnDeactivate_(False)
        panel.setCollectionBehavior_(A.NSWindowCollectionBehaviorCanJoinAllSpaces
                                     | A.NSWindowCollectionBehaviorFullScreenAuxiliary
                                     | A.NSWindowCollectionBehaviorStationary | A.NSWindowCollectionBehaviorIgnoresCycle)
        config = W.WKWebViewConfiguration.new()
        config.setWebsiteDataStore_(W.WKWebsiteDataStore.nonPersistentDataStore())
        controller = self.controller = config.userContentController()
        controller.addUserScript_(W.WKUserScript.alloc().initWithSource_injectionTime_forMainFrameOnly_(
            "window.rookSpatial = window.rookSpatialFrames = true;", W.WKUserScriptInjectionTimeAtDocumentStart, True))
        controller.addScriptMessageHandler_name_(self.delegate, "rookPanel")
        self.dust = metal.make_metal(controller, self.read_message, self.smoke)
        web = self.web = PresenceWebView.alloc().initWithFrame_configuration_(((0, 0), frame.size), config)
        tracking = (A.NSTrackingActiveAlways | A.NSTrackingMouseMoved | A.NSTrackingMouseEnteredAndExited
                    | A.NSTrackingInVisibleRect)
        web.addTrackingArea_(A.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(A.NSZeroRect, tracking,
                                                                                           web, None))
        web.setAutoresizingMask_(A.NSViewWidthSizable | A.NSViewHeightSizable)
        web.setNavigationDelegate_(self.delegate)
        web.setValue_forKey_(False, "drawsBackground")
        if web.respondsToSelector_("setUnderPageBackgroundColor:"):
            web.setUnderPageBackgroundColor_(A.NSColor.clearColor())
        web.setWantsLayer_(True)
        if web.layer():
            web.layer().setOpaque_(False)
            web.layer().setBackgroundColor_(None)
        if self.dust:
            self.dust.web = web
            self.dust.set_idle(self.at_rest)
            stack = FirstMouseView.alloc().initWithFrame_(web.frame())
            stack.setWantsLayer_(True)
            if stack.layer():
                stack.layer().setOpaque_(False)
                stack.layer().setBackgroundColor_(None)
            self.hero_bg = PanelHeroView.alloc().initWithFrame_(A.NSZeroRect)
            self.hero_bg.setHidden_(True)
            stack.addSubview_(self.hero_bg)
            stack.addSubview_(self.dust.view)
            stack.addSubview_(web)
            panel.setContentView_(stack)
            NS.NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(
                self.delegate, "windowDidResize:", A.NSWindowDidResizeNotification, panel)
        else:
            panel.setContentView_(web)
        panel.orderFrontRegardless()
        NS.NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(
            self.delegate, "screensChanged:", A.NSApplicationDidChangeScreenParametersNotification, None)
        NS.NSDistributedNotificationCenter.defaultCenter().addObserver_selector_name_object_(
            self.delegate, "keyboardLayoutChanged:", "com.apple.Carbon.TISNotifySelectedKeyboardInputSourceChanged", None)
        self.workspace = A.NSWorkspace.sharedWorkspace().notificationCenter()
        self.activation = self.workspace.addObserverForName_object_queue_usingBlock_(
            A.NSWorkspaceDidActivateApplicationNotification, None, NS.NSOperationQueue.mainQueue(), self.follow_active)
        request = NS.NSMutableURLRequest.requestWithURL_(url)
        if token := os.environ.get("ROOK_PRESENCE_TOKEN"):
            request.setValue_forHTTPHeaderField_(token, "X-Rook-Presence-Token")
        web.loadRequest_(request)
        self.follow_timer = timer(1, self.follow_active)
        self.mouse_timer = timer(self.mouse_interval, self.update_mouse)

        def global_mouse(event):
            self.update_planet(event, from_global=True)

        def local_mouse(event):
            self.update_planet(event, from_global=False)
            return event

        mask = A.NSEventMaskMouseMoved | A.NSEventMaskLeftMouseDown
        self.monitors = [A.NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(mask, global_mouse),
                         A.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(mask, local_mouse)]
        if self.args.enable_keys:
            self.tap = EventTapHost(self.emit, self.args.talk_keys)
            self.tap.start()
        threading.Thread(target=self.read_input, daemon=True).start()
        if self.smoke:
            AppHelper.callLater(self.args.smoke_seconds, self.smoke_exit)
        return True

    def stop(self):
        import WebKit as W
        for clock in (self.follow_timer, self.mouse_timer):
            if clock:
                clock.invalidate()
        self.follow_timer = self.mouse_timer = None
        for monitor in self.monitors:
            if monitor:
                A.NSEvent.removeMonitor_(monitor)
        self.watch_outside(False)
        self.drag.clear()
        self.cancel_motion()
        if self.tap:
            self.tap.stop()
        self.quick.stop()
        NS.NSNotificationCenter.defaultCenter().removeObserver_(self.delegate)
        NS.NSDistributedNotificationCenter.defaultCenter().removeObserver_(self.delegate)
        self.workspace.removeObserver_(self.activation)
        self.web.setNavigationDelegate_(None)
        self.controller.removeScriptMessageHandlerForName_("rookPanel")
        if self.dust:
            self.dust.stop()
            self.controller.removeScriptMessageHandlerForName_contentWorld_("rookMetalEngine", W.WKContentWorld.pageWorld())
        self.panel.orderOut_(None)
        NS.NSProcessInfo.processInfo().endActivity_(self.activity)


def app_classes(host):
    import WebKit as W

    class FirstMouseView(A.NSView):
        def acceptsFirstMouse_(self, event):
            return True

    def color(r, g, b):
        return A.NSColor.colorWithSRGBRed_green_blue_alpha_(r / 255, g / 255, b / 255, 1).CGColor()

    outer = color(0x0f, 0x10, 0x12)
    gradient = Q.CGGradientCreateWithColors(Q.CGColorSpaceCreateWithName(Q.kCGColorSpaceSRGB),
                                            [color(0x21, 0x1c, 0x16), color(0x14, 0x13, 0x14), outer, outer],
                                            [0, 0.47, 0.78, 1])
    edge = color(0x35, 0x31, 0x2b)

    class PanelHeroView(A.NSView):
        def drawRect_(self, rect):
            w, h = self.bounds().size
            gctx = A.NSGraphicsContext.currentContext()
            if w <= 0 or h <= 0 or not gctx:
                return
            ctx = gctx.CGContext()
            Q.CGContextSetFillColorWithColor(ctx, outer)
            Q.CGContextFillRect(ctx, self.bounds())
            Q.CGContextSaveGState(ctx)
            # CSS uses the farthest corner. AppKit measures y from the bottom.
            Q.CGContextTranslateCTM(ctx, w / 2, h * 0.45)
            Q.CGContextScaleCTM(ctx, w / 2, h * 0.55)
            Q.CGContextDrawRadialGradient(ctx, gradient, (0, 0), 0, (0, 0), math.sqrt(2),
                                          Q.kCGGradientDrawsAfterEndLocation)
            Q.CGContextRestoreGState(ctx)
            x = w - 1 if host.dock.get("side", "right") == "left" else 0
            Q.CGContextSetFillColorWithColor(ctx, edge)
            Q.CGContextFillRect(ctx, A.NSMakeRect(x, 0, 1, h))

    class PresenceWebView(W.WKWebView):
        def acceptsFirstMouse_(self, event):
            return True

        def mouseDownCanMoveWindow(self):
            return False

    class PresencePanel(A.NSPanel):
        takes_keys = False
        up_time = 0
        down_point = A.NSZeroPoint

        def canBecomeKeyWindow(self):
            return self.takes_keys

        def canBecomeMainWindow(self):
            return False

        def sendEvent_(self, event):
            kind = event.type()
            if kind == A.NSEventTypeLeftMouseDown:
                self.down_point, self.up_time = screen_point(event), 0
            elif kind == A.NSEventTypeLeftMouseUp:
                self.up_point, self.up_time = screen_point(event), event.timestamp()
            if (self.takes_keys and not self.isKeyWindow()
                    and kind in (A.NSEventTypeLeftMouseDown, A.NSEventTypeRightMouseDown)):
                self.makeKeyWindow()
                if self.firstResponder() != host.web:
                    self.makeFirstResponder_(host.web)
            objc.super(PresencePanel, self).sendEvent_(event)

        def performKeyEquivalent_(self, event):
            mods = event.modifierFlags() & MOD_MASK
            key = (event.charactersIgnoringModifiers() or "").lower()
            action = None
            if mods == A.NSEventModifierFlagCommand:
                action = {"x": "cut:", "v": "paste:", "z": "undo:"}.get(key)
            elif mods == (A.NSEventModifierFlagCommand | A.NSEventModifierFlagShift) and key == "z":
                action = "redo:"
            if self.takes_keys and action and A.NSApplication.sharedApplication().sendAction_to_from_(action, None, self):
                return True
            return objc.super(PresencePanel, self).performKeyEquivalent_(event)

    # PyObjC 13 needs the inherited WebKit block metadata for the navigation decision.
    class RookHostDelegate(NS.NSObject):
        def dragFrame_(self, link):
            if link == host.drag.timer:
                host.drag.track()

        def keyboardLayoutChanged_(self, note):
            if host.quick.chord:
                host.quick.arm(host.quick.chord)

        def screensChanged_(self, note):
            host.screens_changed()

        def windowDidResize_(self, note):
            if host.dust:
                host.dust.bounds_changed()
            host.sync_hero()

        def userContentController_didReceiveScriptMessage_(self, controller, message):
            body = host.read_message(message, "rookPanel")
            if body:
                host.panel_message(body)

        def webView_decidePolicyForNavigationAction_decisionHandler_(self, web, action, decision):
            target = action.request().URL()
            allowed = host.allowed(target)
            if not allowed:
                host.emit({"type": "blocked_navigation", "url": target.absoluteString() if target else ""})
            decision(W.WKNavigationActionPolicyAllow if allowed else W.WKNavigationActionPolicyCancel)

        def webView_didCommitNavigation_(self, web, navigation):
            host.loaded = False
            host.drag.cancel()
            if host.dust:
                host.dust.stop()

        def webView_didFinishNavigation_(self, web, navigation):
            host.ready()

        def webView_didFailNavigation_withError_(self, web, navigation, error):
            host.emit({"type": "error", "error": error.localizedDescription() or "Navigation failed"})

        def webView_didFailProvisionalNavigation_withError_(self, web, navigation, error):
            host.emit({"type": "error", "error": error.localizedDescription() or "Provisional navigation failed"})

        def webViewWebContentProcessDidTerminate_(self, web):
            if host.dust:
                host.dust.stop()
            stop_app()

    return PresencePanel, PresenceWebView, FirstMouseView, PanelHeroView, RookHostDelegate


def stop_app():
    app = A.NSApplication.sharedApplication()
    app.stop_(None)
    make = A.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_
    app.postEvent_atStart_(make(A.NSEventTypeApplicationDefined, (0, 0), 0, 0, 0, None, 0, 0, 0), True)


def daemon(args):
    load_frameworks()
    app = A.NSApplication.sharedApplication()
    app.setActivationPolicy_(A.NSApplicationActivationPolicyAccessory)
    output = queue.SimpleQueue()
    writer = threading.Thread(target=write_output, args=(output,), daemon=True)
    writer.start()
    host = Host(args, output.put)
    try:
        if host.start():
            try:
                app.run()
            finally:
                host.stop()
    finally:
        output.put(None)
        writer.join()
    return 0


def make_tier2_shim(private_python, site_packages, out_app, bundle_id="com.rook.python", bundle_name="Rook"):
    source, packages = private_python.resolve(), site_packages.resolve()
    if not source.is_file() or not packages.is_dir():
        raise FileNotFoundError("The private Python binary and site-packages directory must exist.")
    if not bundle_name or Path(bundle_name).name != bundle_name or bundle_name in (".", ".."):
        raise ValueError("The bundle name must be a single file name.")
    contents = out_app / "Contents"
    executable = contents / "MacOS" / bundle_name
    resources = contents / "Resources"
    # Keep only standard bundle directories inside Contents so macOS codesign seals the app strictly.
    contents.mkdir(parents=True)
    executable.parent.mkdir()
    resources.mkdir()
    shutil.copy2(source, executable)
    executable.chmod(0o755)
    info = {"CFBundleDevelopmentRegion": "en", "CFBundleExecutable": bundle_name, "CFBundleIdentifier": bundle_id,
            "CFBundleInfoDictionaryVersion": "6.0", "CFBundleName": bundle_name, "CFBundleDisplayName": bundle_name,
            "CFBundlePackageType": "APPL", "CFBundleShortVersionString": "0.3.0", "CFBundleVersion": "3",
            "LSMinimumSystemVersion": "14.0", "LSUIElement": True,
            "NSMicrophoneUsageDescription": "Rook listens for your voice when you press the talk key.",
            "NSAppleEventsUsageDescription": "Rook controls apps like Music when you ask it to."}
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    (resources / "rook-venv.json").write_text(
        json.dumps({"python_home": str(source.parent.parent), "site_packages": str(packages)}, indent=2) + "\n",
        encoding="utf-8")
    if sys.platform == "darwin" and shutil.which("codesign"):
        subprocess.run(["codesign", "--force", "--sign", "-", "--identifier", bundle_id, str(out_app)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return executable


def self_check():
    from unittest.mock import Mock, patch

    header = Path(__file__).resolve().parents[1] / "scripts/particles/rook_particles.h"
    types = {"MetalEngine*": C.c_void_p, "void*": C.c_void_p, "constuint8_t*": C.c_void_p, "uint8_t*": C.c_void_p,
             "size_t": C.c_size_t, "size_t*": C.POINTER(C.c_size_t), "bool": C.c_bool, "void": None,
             "int32_t": C.c_int32, "uint32_t": C.c_uint32, "float": C.c_float}
    signatures = {}
    for result, name, parameters in re.findall(r"^(\w+\s*\*?)\s*(rook_metal_engine_\w+)\(([^)]*)\);",
                                                header.read_text(), re.MULTILINE):
        args = [types["".join(re.sub(r"\w+$", "", arg).split())] for arg in parameters.split(",")]
        signatures[name] = (args, types[result.replace(" ", "")])
    assert signatures == metal.ABI_SIGNATURES, signatures
    assert C.sizeof(EventHotKeyID) == 8 and C.alignment(EventHotKeyID) == 2
    out = []
    tap = EventTapHost(out.append)
    for event, code, down, ts in (
        ("flags", 61, ["Option"], 0), ("keyDown", 14, ["Option"], 0.05), ("flags", 61, [], 0.1),
        ("flags", 58, ["Option"], 1), ("flags", 61, ["Option"], 1.1), ("flags", 61, ["Option"], 1.2),
        ("flags", 58, [], 1.3), ("flags", 61, ["Option"], 2), ("tick", 0, [], 2.1),
    ):
        tap.simulate({"event": event, "keyCode": code, "down": down, "ts": ts})
    assert not out
    tap.simulate({"event": "tick", "ts": 2.15})
    tap.simulate({"event": "reenabled", "keysDown": [61], "ts": 2.2})
    tap.simulate({"event": "reenabled", "keysDown": [], "ts": 2.5})
    tap.simulate({"event": "flags", "keyCode": 61, "down": ["Option"], "ts": 3})
    tap.simulate({"event": "flags", "keyCode": 61, "ts": 3.125})
    assert out == [{"type": "talk_key", "action": "down", "key": "RightAlt", "ts": 2},
                   {"type": "talk_key", "action": "chord_cancel", "key": "RightAlt", "ts": 2.5},
                   {"type": "talk_key", "action": "down", "key": "RightAlt", "ts": 3},
                   {"type": "talk_key", "action": "up", "key": "RightAlt", "ts": 3.125, "held": 0.125}]
    out.clear()
    tap.arm(["F13", "F13"], 4)
    tap.simulate({"event": "keyDown", "keyCode": 105, "ts": 4, "autorepeat": True})
    tap.simulate({"event": "keyDown", "keyCode": 105, "ts": 5})
    tap.arm(["RightCtrl"], 6)
    assert out == [{"type": "talk_keys_armed", "keys": ["F13"]},
                   {"type": "talk_key", "action": "down", "key": "F13", "ts": 5},
                   {"type": "talk_key", "action": "chord_cancel", "key": "F13", "ts": 6},
                   {"type": "talk_keys_armed", "keys": ["RightCtrl"]}]
    out.clear()
    tap.arm(["RightShift"], 7)
    for event, code, down, ts in (
        ("flags", 60, ["Shift"], 7.1), ("keyDown", 0, ["Shift"], 7.15), ("flags", 60, [], 7.2),
        ("flags", 56, ["Shift"], 7.5), ("flags", 60, ["Shift"], 7.6), ("flags", 60, ["Shift"], 7.7),
        ("flags", 56, [], 7.8), ("flags", 60, ["Shift"], 8.0), ("tick", 0, [], 8.15), ("flags", 60, [], 8.5),
        ("flags", 60, ["Shift"], 9.0), ("flags", 60, [], 9.125),
    ):
        tap.simulate({"event": event, "keyCode": code, "down": down, "ts": ts})
    assert out == [{"type": "talk_keys_armed", "keys": ["RightShift"]},
                   {"type": "talk_key", "action": "down", "key": "RightShift", "ts": 8.0},
                   {"type": "talk_key", "action": "up", "key": "RightShift", "ts": 8.5, "held": 0.5},
                   {"type": "talk_key", "action": "down", "key": "RightShift", "ts": 9.0},
                   {"type": "talk_key", "action": "up", "key": "RightShift", "ts": 9.125, "held": 0.125}]
    assert quick_chord("Alt+Shift+Space") == (49, 2560) and quick_chord("Ctrl+A") == (0, 4096)
    assert not any(quick_chord(s) for s in ("Shift+A", "Ctrl+Ctrl+A", "Ctrl+F21", "Meta+Alt+Ctrl+Shift+A"))
    shown = {"action": "shown", "media_id": "x" * 24, "width": 100, "height": 50, "kind": "image"}
    assert viewer_event(shown)["event"] == "shown"
    assert not viewer_event(dict(shown, width=True)) and not viewer_event(dict(shown, path="extra"))
    assert not panel_event({"action": "permission", "allow": 1, "card": "a", "answers": {}})
    close = {"event": "panel_request", "request_id": "rail", "action": "close", "mode": "overlay"}
    assert panel_event(close) == close
    assert panel_event({"action": "panel_close", "mode": "overlay"}) == {"event": "panel_close", "mode": "overlay"}
    assert panel_event({"action": "panel_close", "mode": "peek"}) == {"event": "panel_close"}
    assert panel_event({"action": "pause"}) == {"event": "pause"}
    assert panel_event({"action": "resume"}) == {"event": "resume"}
    dust = metal.MetalDust(None)
    dust.set_peek(True)
    assert dust.surface_tier(256, 200) == (256, 200)
    assert dust.surface_tier(741, 200) == (1480, 960)
    dust.set_peek(False)
    assert dust.surface_tier(257, 200) == (740, 600)
    dust.compact = True
    dust.place(152, 10, 256, 200, 2, 100)
    dust.set_dragging(True)
    surface = [505, 137, 693, 443, 346.5, 210]
    dust.apply_stage(None, surface)
    assert dust.rect == (152, 10, 256, 200) and dust.surface_tier(*dust.rect[2:]) == (256, 200)
    assert metal.motion_transform(None, surface, 840, (0, 0)) == (851.5, 347, 1)
    assert metal.motion_transform([660, 2, 0.82], None, 840, (0, 0)) == (1500, 112, 0.82)
    assert metal.motion_transform([0, 24, 1], None, 840, (0, -70)) == (840, 204, 1)
    # AppKit layer-backed NSViews default to anchorPoint=(0, 0); scaled Panel and Companion frames must stay centered.
    for ap in ((0.0, 0.0), (0.5, 0.5)):
        pos = (52 + ap[0] * 256, 753 + ap[1] * 200)
        z, tx, ty = metal.layer_transform(180, 112, 0.82, pos, (256, 200), (128, 100), ap, 963)
        mx = pos[0] + (128 - ap[0] * 256) * z + tx
        my = 963 - (pos[1] + (100 - ap[1] * 200) * z + ty)
        assert abs(mx - 180) < 1e-6 and abs(my - 112) < 1e-6, (ap, mx, my)
        pos_wide = (-190 + ap[0] * 740, 423 + ap[1] * 600)
        z, tx, ty = metal.layer_transform(180, 112, 0.82, pos_wide, (740, 600), (370, 170), ap, 963)
        mx = pos_wide[0] + (370 - ap[0] * 740) * z + tx
        my = 963 - (pos_wide[1] + (430 - ap[1] * 600) * z + ty)
        assert abs(mx - 180) < 1e-6 and abs(my - 112) < 1e-6, (ap, mx, my)
    dust.set_peek(True)
    dust.set_dragging(False)
    assert dust.rect == (723.5, 247, 256, 200)
    dust.set_peek(False)
    assert dust.surface_tier(256, 200) == (256, 200)
    dust.clock, dust.hz = Mock(), 120
    with patch.object(time, "monotonic", return_value=1) as now:
        dust.set_idle(True)
        dust.update_rate()
        assert not dust.throttled
        now.return_value = 2.5
        dust.update_rate()
        dust.clock.setPreferredFrameRateRange_.assert_called_once_with((15, 20, 20))
        dust.apply_stage(None, None)
        dust.clock.setPreferredFrameRateRange_.assert_called_with((60, 120, 120))
        now.return_value = 5
        dust.interactive = True
        dust.update_rate()
        assert not dust.throttled
    with patch.dict(sys.modules, AppKit=Mock(), Quartz=Mock(), WebKit=Mock()), patch.object(time, "monotonic") as now:
        for tier in ((740, 600), (1480, 960)):
            dust = metal.MetalDust(Mock())
            dust.view, dust.layer = Mock(), Mock()
            dust.view.superview().bounds().size.height = 1080
            dust.set_peek(True)
            now.return_value = 1
            dust.apply_stage(None, [0, 0, *tier, 370, 110])
            assert dust.commit_surface() and dust.tier == tier
            dust.compact = True
            dust.apply_stage(None, surface)
            now.return_value = 2.99
            assert dust.commit_surface() and dust.tier == tier
            now.return_value = 3
            dust.spatialDragging = True
            dust.update_rate()
            assert not dust.dirty
            dust.set_dragging(False)
            dust.compact = False
            dust.apply_stage(None, [0, 0, 256, 200, 128, 100])
            assert dust.commit_surface() and dust.tier == tier
            dust.update_rate()
            assert not dust.dirty
            dust.compact = True
            dust.update_rate()
            assert dust.dirty and dust.commit_surface() and dust.tier == (256, 200) and dust.anchor == (128, 100)

        def render(*args):
            buf, cap, length = args[-3:]
            assert buf is dust.layout and cap == len(buf)
            buf.value = b'{}'
            length._obj.value = 2
            return True

        dust.web, dust.layout, dust.last_tick = Mock(), C.create_string_buffer(64), 0
        tick = dust.lib.rook_metal_engine_tick
        dust.pending = True
        assert dust.tick(1) and tick.call_args.args[-3:] == (None, 0, None)
        tick.return_value = False
        assert not dust.tick(2) and dust.frames == 1
        dust.pending = False
        tick.side_effect = render
        assert dust.tick(3) and dust.pending and dust.frames == 2
        dust.web.callAsyncJavaScript_arguments_inFrame_inContentWorld_completionHandler_.call_args.args[-1](True, None)
        tick.side_effect, tick.return_value = None, True
        assert dust.tick(3.01) and tick.call_args.args[-3:] == (None, 0, None)
        tick.side_effect = render
        assert dust.tick(3.04) and dust.frames == 4 and not dust.pending
    assert park_point(-1, 2, 800, 600) == (100, 556) and dock_width({"width": 520}, 1000) == 300
    host = Host(argparse.Namespace(smoke_seconds=None), out.append)
    host.drag.origin = {"mode": "peek", "revision": 3}
    commit = {"session": host.session, "gen": 0, "revision": 3, "mode": "peek", "origin": "peek",
              "side": "left", "event": "peek_parked", "monitor": "4", "rx": 0.2, "ry": 0.8}
    assert host.drag.valid(commit, "4") and not host.drag.valid(dict(commit, gen=1), "4")
    host.companion = True
    assert not host.drag.valid(commit, "4")
    # Verify non-key hover forwarding targets WebKit's NSTrackingMouseMoved observer and deduplicates owners.
    fake_a = Mock()
    fake_a.NSTrackingMouseMoved = 2
    fake_a.NSEventTypeMouseMoved = 5
    fake_a.NSMaxY = lambda rect: rect.origin.y + rect.size.height
    fake_a.NSPointInRect = lambda pt, rect: (rect[0] <= pt[0] <= rect[0] + rect[2]
                                             and rect[1] <= pt[1] <= rect[1] + rect[3])
    fake_a.NSEvent.pressedMouseButtons.return_value = 0
    fake_a.NSEvent.modifierFlags.return_value = 0
    obs = Mock()
    host.web = Mock()
    host.web.trackingAreas.return_value = [
        Mock(owner=lambda: host.web, options=lambda: 2),
        Mock(owner=lambda: obs, options=lambda: 2),
        Mock(owner=lambda: obs, options=lambda: 2),
    ]
    pt_cls = lambda x, y: argparse.Namespace(x=x, y=y)
    rect_obj = argparse.Namespace(origin=pt_cls(100, 100), size=argparse.Namespace(width=560, height=340))
    ignored = [True]
    host.panel = Mock()
    host.panel.ignoresMouseEvents.side_effect = lambda: ignored[0]
    host.panel.setIgnoresMouseEvents_.side_effect = lambda v: ignored.__setitem__(0, v)
    host.panel.frame.return_value = rect_obj
    host.panel.convertPointFromScreen_.side_effect = lambda p: (p.x - 100, p.y - 100)
    host.hits = [(190, 20, 180, 180)]
    sent_moves = []
    with patch.dict(globals(), A=fake_a), patch.object(sys.modules[__name__], "uptime", return_value=1.0), \
            patch.object(host, "mouse_move", side_effect=lambda *a: sent_moves.append(a)), patch.object(host, "js") as js_mock:
        assert host.mouse_targets() == [obs]
        fake_a.NSEvent.mouseLocation.return_value = pt_cls(380, 330)
        host.update_mouse()
        assert not ignored[0] and sent_moves[-1][3] == "enter"
        # Global move at a new point inside the hit rect forwards "move" even if the timer cached first.
        fake_a.NSEvent.mouseLocation.return_value = pt_cls(390, 330)
        host.update_mouse()
        ev = Mock(type=lambda: 5, modifierFlags=lambda: 0, timestamp=lambda: 2.0)
        host.update_mouse(event=ev, from_global=True)
        assert sent_moves[-1][3] == "move" and sent_moves[-1][0] == (290, 230)
        # Moving outside sends "exit", re-enables click-through, and clears hover.
        fake_a.NSEvent.mouseLocation.return_value = pt_cls(10, 10)
        host.update_mouse()
        assert ignored[0] and sent_moves[-1][3] == "exit"
        js_mock.assert_called_with("window.rookPresenceHost?.clearHover()")
    with patch.dict(globals(), A=fake_a, NS=Mock(), timer=lambda seconds, _: Mock(interval=seconds)), \
            patch.dict(sys.modules, WebKit=Mock()):
        host.monitors = [Mock(), Mock()]
        host.follow_timer, host.mouse_timer = Mock(), Mock()
        follow, first = host.follow_timer, host.mouse_timer
        host.update_mouse()
        first.invalidate.assert_called_once()
        assert host.mouse_timer.interval == 0.25
        for interactive, dragging, planet, monitors in (
                (True, False, False, [1, 1]), (False, True, False, [1, 1]), (False, False, True, [1, 1]),
                (False, False, False, [None, 1]), (False, False, False, [1, None])):
            slow = host.mouse_timer
            host.drag.token, host.dust, host.monitors = dragging, Mock(planet_hit=planet), monitors
            host.update_mouse_timer(interactive)
            assert host.mouse_timer.interval == 0.05
            slow.invalidate.assert_called_once()
            host.drag.token, host.dust, host.monitors = None, None, [1, 1]
            host.update_mouse_timer(False)
            assert host.mouse_timer.interval == 0.25
        last = host.mouse_timer
        host.quick = host.workspace = host.controller = Mock()
        host.delegate = host.activation = host.activity = Mock()
        host.stop()
        last.invalidate.assert_called_once()
        follow.invalidate.assert_called_once()
    host.drag.origin = {"mode": "companion", "revision": 3}
    leave_comp = {"session": host.session, "gen": 0, "revision": 3, "mode": "peek", "origin": "companion",
                  "side": "left", "event": "mode_commit", "monitor": "5", "rx": 0.2, "ry": 0.8}
    assert host.drag.valid(leave_comp, "5")
    stay_comp = {**leave_comp, "mode": "companion"}
    assert not host.drag.valid(stay_comp, "5")
    host.companion = None
    host.drag.origin = {"mode": "peek", "revision": 3}
    enter_comp = {"session": host.session, "gen": 0, "revision": 3, "mode": "companion", "origin": "peek",
                  "side": "left", "event": "mode_commit", "monitor": "4"}
    assert host.drag.valid(enter_comp, "4")
    with tempfile.TemporaryDirectory(prefix="rook-mac-host-") as directory:
        base = Path(directory)
        python, packages, app = base / "python", base / "packages", base / "Rook.app"
        python.write_bytes(b"interpreter")
        packages.mkdir()
        with patch.object(subprocess, "run") as sign:
            exe = make_tier2_shim(python, packages, app)
            if sys.platform != "darwin":
                sign.assert_not_called()
            signed = base / "Signed.app"
            with patch.object(sys, "platform", "darwin"), patch.object(shutil, "which", return_value="/usr/bin/codesign"):
                make_tier2_shim(python, packages, signed, "com.rook.check")
            sign.assert_called_with(["codesign", "--force", "--sign", "-", "--identifier", "com.rook.check", str(signed)],
                                    check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        contents = app / "Contents"
        info = plistlib.loads((contents / "Info.plist").read_bytes())
        assert exe == contents / "MacOS/Rook" and exe.read_bytes() == python.read_bytes() and exe.stat().st_mode & 0o111
        assert info["CFBundleExecutable"] == exe.name and info["LSUIElement"] and info["NSMicrophoneUsageDescription"]
        venv_meta = json.loads((contents / "Resources/rook-venv.json").read_text())
        assert venv_meta["python_home"] == str(python.resolve().parent.parent)
        assert venv_meta["site_packages"] == str(packages.resolve())
        assert not (contents / "pyvenv.cfg").exists() and not (contents / "lib").exists()
    print("mac_host self-check: passed.")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-check", action="store_true")
    parser.add_argument("--make-tier2-shim", action="store_true")
    parser.add_argument("--python", type=Path)
    parser.add_argument("--site-packages", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--bundle-id", default="com.rook.python")
    parser.add_argument("--bundle-name", default="Rook")
    parser.add_argument("--test-keys", action="store_true")
    parser.add_argument("--check-access", action="store_true")
    parser.add_argument("--request-access", nargs="?", const="")
    parser.add_argument("--capture-focused", action="store_true")
    parser.add_argument("--max-width", nargs="?", const="", default="2000")
    parser.add_argument("--media-key", nargs="?", const="")
    parser.add_argument("--url", default="http://127.0.0.1:47326/presence")
    parser.add_argument("--width", type=float, default=220)
    parser.add_argument("--height", type=float, default=220)
    parser.add_argument("--enable-keys", action="store_true")
    parser.add_argument("--talk-keys")
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--smoke-seconds", type=float)
    parser.add_argument("--smoke-ms", type=float)
    args = parser.parse_args()
    if args.self_check:
        return self_check()
    if args.make_tier2_shim:
        if not (args.python and args.site_packages and args.out):
            parser.error("--make-tier2-shim requires --python, --site-packages, and --out")
        print(make_tier2_shim(args.python, args.site_packages, args.out, args.bundle_id, args.bundle_name))
        return 0
    if args.test_keys:
        tap = EventTapHost(write_json, args.talk_keys)
        for line in messages():
            tap.simulate(line)
        return 0
    if args.check_access:
        return one_shot("check_access", {})
    if args.request_access is not None:
        if args.request_access not in GRANTS:
            print("Usage: RookHelper --request-access microphone|input|screen|accessibility", file=sys.stderr)
            return 2
        return one_shot("request_access", {"grant": args.request_access})
    if args.capture_focused:
        try:
            width = float(args.max_width)
        except ValueError:
            width = 0
        if not number(width) or width <= 0:
            write_json({"error": CAPTURE_USAGE})
            return 2
        return one_shot("capture_focused", {"max_width": width})
    if args.media_key is not None:
        if args.media_key not in MEDIA_KEYS:
            write_json({"error": MEDIA_USAGE})
            return 2
        return one_shot("media_key", {"action": args.media_key})
    if args.smoke_ms is not None:
        args.smoke_seconds = args.smoke_ms / 1000
    elif args.smoke and args.smoke_seconds is None:
        args.smoke_seconds = 2.0
    return daemon(args)


if __name__ == "__main__":
    raise SystemExit(main())
