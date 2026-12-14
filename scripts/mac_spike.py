#!/usr/bin/env python3
"""Phase 1 isolated macOS spike for helper-free pure-Python Rook (Gates G1 and G9).

- --self-check: runs on Linux and macOS; validates ctypes ABI definitions and Tier 2 shim generation.
- --make-tier2-shim: builds a zero-compile .app folder around a private uv Python copy (no clang, no codesign).
- --gate g1: checks Microphone TCC identity, Info.plist binding, AVFoundation auth status, and optional sounddevice capture.
- --gate g9: loads librook_particles_v2.dylib via ctypes.CDLL, attaches Quartz.CAMetalLayer inside a PyObjC NSPanel,
             drives 60 Hz Metal ticks, and reports real MTLDrawable presentation timing, layout JSON, and hit-tests.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
import plistlib
import shutil
import sys
import time
from pathlib import Path

ABI_SIGNATURES = {
    "rook_metal_engine_new": (
        [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t],
        ctypes.c_void_p,
    ),
    "rook_metal_engine_free": ([ctypes.c_void_p], None),
    "rook_metal_engine_command": (
        [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t],
        ctypes.c_bool,
    ),
    "rook_metal_engine_hit_test": (
        [ctypes.c_void_p, ctypes.c_float, ctypes.c_float],
        ctypes.c_int32,
    ),
    "rook_metal_engine_tick": (
        [
            ctypes.c_void_p,
            ctypes.c_float,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_float,
            ctypes.c_float,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_size_t),
        ],
        ctypes.c_bool,
    ),
}


def bind_metal_library(dylib_path: Path) -> ctypes.CDLL:
    """Load librook_particles_v2.dylib by absolute path with explicit 64-bit-safe ctypes signatures."""
    resolved = dylib_path.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Particle dylib not found: {resolved}")
    lib = ctypes.CDLL(str(resolved))
    for name, (argtypes, restype) in ABI_SIGNATURES.items():
        fn = getattr(lib, name)
        fn.argtypes = argtypes
        fn.restype = restype
    return lib


def make_tier2_shim(
    private_python: Path,
    site_packages: Path,
    out_app: Path,
    bundle_id: str = "com.rook.spike",
    bundle_name: str = "RookSpike",
) -> Path:
    """Build a zero-compile .app folder around a private uv Python binary (no clang, no codesign)."""
    src_py = private_python.resolve()
    if not src_py.is_file():
        raise FileNotFoundError(f"Private Python binary not found: {src_py}")
    sp = site_packages.resolve()
    if not sp.is_dir():
        raise FileNotFoundError(f"site-packages directory not found: {sp}")

    contents = out_app / "Contents"
    macos_dir = contents / "MacOS"
    py_ver = f"python{sys.version_info.major}.{sys.version_info.minor}"
    lib_dir = contents / "lib" / py_ver
    if out_app.exists():
        shutil.rmtree(out_app)
    macos_dir.mkdir(parents=True, exist_ok=True)
    lib_dir.mkdir(parents=True, exist_ok=True)

    exe_name = bundle_name
    dst_exe = macos_dir / exe_name
    shutil.copy2(src_py, dst_exe)
    os.chmod(dst_exe, 0o755)

    plist = {
        "CFBundleDevelopmentRegion": "en",
        "CFBundleExecutable": exe_name,
        "CFBundleIdentifier": bundle_id,
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": bundle_name,
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": "0.1.0",
        "CFBundleVersion": "1",
        "LSMinimumSystemVersion": "14.0",
        "LSUIElement": True,
        "NSMicrophoneUsageDescription": "Rook listens to your voice when you hold or tap your talk key.",
        "NSAppleEventsUsageDescription": "Rook pauses or resumes Apple Music and Spotify when you speak.",
    }
    (contents / "Info.plist").write_bytes(plistlib.dumps(plist))
    (contents / "pyvenv.cfg").write_text(
        f"home = {src_py.parent}\ninclude-system-site-packages = false\n",
        encoding="utf-8",
    )
    os.symlink(sp, lib_dir / "site-packages")
    return dst_exe


def _write_report(report_path: str | None, payload: dict) -> None:
    text = json.dumps(payload, indent=2) + "\n"
    if report_path:
        dest = Path(report_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
    sys.stdout.write(text)
    sys.stdout.flush()


def run_gate_g1(request_mic: bool, audio_seconds: float, report_path: str | None) -> int:
    """Gate G1: probe bundle identity, Info.plist binding, AVFoundation mic status, and optional sounddevice audio."""
    import AVFoundation
    import Foundation

    bundle = Foundation.NSBundle.mainBundle()
    info = bundle.infoDictionary() or {}
    status_names = {0: "not_determined", 1: "restricted", 2: "denied", 3: "authorized"}
    auth_before = int(AVFoundation.AVCaptureDevice.authorizationStatusForMediaType_(AVFoundation.AVMediaTypeAudio))
    report: dict = {
        "gate": "G1",
        "pid": os.getpid(),
        "ppid": os.getppid(),
        "sys_executable": sys.executable,
        "sys_base_executable": getattr(sys, "_base_executable", None),
        "sys_prefix": sys.prefix,
        "sys_base_prefix": sys.base_prefix,
        "bundle_id": str(bundle.bundleIdentifier()) if bundle.bundleIdentifier() else None,
        "bundle_path": str(bundle.bundlePath()) if bundle.bundlePath() else None,
        "mic_usage_description": str(info.get("NSMicrophoneUsageDescription"))
        if info.get("NSMicrophoneUsageDescription")
        else None,
        "auth_before": status_names.get(auth_before, str(auth_before)),
    }

    if request_mic:
        import AppKit

        app = AppKit.NSApplication.sharedApplication()
        app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
        granted_box: list[bool | None] = [None]
        done_flag = [False]

        def handler(granted):
            granted_box[0] = bool(granted)
            done_flag[0] = True

        AVFoundation.AVCaptureDevice.requestAccessForMediaType_completionHandler_(
            AVFoundation.AVMediaTypeAudio, handler
        )
        deadline = time.monotonic() + 5.0
        while not done_flag[0] and time.monotonic() < deadline:
            Foundation.NSRunLoop.mainRunLoop().runUntilDate_(Foundation.NSDate.dateWithTimeIntervalSinceNow_(0.1))
        auth_after = int(AVFoundation.AVCaptureDevice.authorizationStatusForMediaType_(AVFoundation.AVMediaTypeAudio))
        report["request_completed"] = done_flag[0]
        report["request_granted"] = granted_box[0]
        report["auth_after"] = status_names.get(auth_after, str(auth_after))

    if audio_seconds > 0:
        try:
            import numpy as np
            import sounddevice as sd

            frames: list = []

            def callback(indata, _frames, _time_info, _status):
                frames.append(indata.copy())

            with sd.InputStream(channels=1, samplerate=16000, dtype="float32", callback=callback):
                time.sleep(audio_seconds)
            if frames:
                samples = np.concatenate(frames, axis=0)
                rms = float(np.sqrt(np.mean(samples * samples)))
                peak = float(np.max(np.abs(samples)))
                report["audio"] = {
                    "ok": True,
                    "samples": int(samples.shape[0]),
                    "rms": rms,
                    "peak": peak,
                    "non_zero": peak > 0.0,
                }
            else:
                report["audio"] = {"ok": False, "error": "no audio frames captured"}
        except Exception as exc:  # noqa: BLE001
            report["audio"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    _write_report(report_path, report)
    return 0


def run_gate_g9(dylib_path: Path, frames_target: int, report_path: str | None) -> int:
    """Gate G9: drive librook_particles_v2.dylib through PyObjC CAMetalLayer + NSPanel and measure presentation."""
    import AppKit
    import Foundation
    import Metal  # noqa: F401 - registers MTLDrawable block metadata for addPresentedHandler_
    import objc
    import Quartz

    lib = bind_metal_library(dylib_path)
    presented_times: list[float] = []
    callback_times: list[float] = []

    class SpikeDustLayer(Quartz.CAMetalLayer):
        def nextDrawable(self):
            drawable = objc.super(SpikeDustLayer, self).nextDrawable()
            if drawable is not None:
                def on_presented(frame):
                    callback_times.append(Quartz.CACurrentMediaTime())
                    pt = float(frame.presentedTime())
                    if pt > 0.0:
                        presented_times.append(pt)

                drawable.addPresentedHandler_(on_presented)
            return drawable

    class SpikeMetalView(AppKit.NSView):
        def makeBackingLayer(self):
            return SpikeDustLayer.layer()

    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
    # Guard against App Nap timer throttling (matches RookHelper main.m).
    activity = Foundation.NSProcessInfo.processInfo().beginActivityWithOptions_reason_(
        Foundation.NSActivityUserInitiatedAllowingIdleSystemSleep | Foundation.NSActivityLatencyCritical,
        "Rook Metal G9 spike",
    )

    width_pt, height_pt = 420.0, 260.0
    screen = AppKit.NSScreen.mainScreen()
    scale = float(screen.backingScaleFactor()) if screen else 2.0
    area = screen.visibleFrame() if screen else Foundation.NSMakeRect(0, 0, 1440, 900)
    rect = Foundation.NSMakeRect(
        area.origin.x + (area.size.width - width_pt) / 2.0,
        area.origin.y + area.size.height - height_pt - 24.0,
        width_pt,
        height_pt,
    )
    style = AppKit.NSWindowStyleMaskBorderless | AppKit.NSWindowStyleMaskNonactivatingPanel
    panel = AppKit.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        rect, style, AppKit.NSBackingStoreBuffered, False
    )
    panel.setOpaque_(False)
    panel.setBackgroundColor_(AppKit.NSColor.clearColor())
    panel.setHasShadow_(False)
    panel.setIgnoresMouseEvents_(True)
    panel.setLevel_(AppKit.NSFloatingWindowLevel)
    panel.setCollectionBehavior_(
        AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
        | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary
        | AppKit.NSWindowCollectionBehaviorStationary
    )

    view = SpikeMetalView.alloc().initWithFrame_(Foundation.NSMakeRect(0, 0, width_pt, height_pt))
    view.setWantsLayer_(True)
    layer = view.layer()
    phys_w = int(round(width_pt * scale))
    phys_h = int(round(height_pt * scale))
    layer.setContentsScale_(scale)
    layer.setDrawableSize_(Foundation.NSMakeSize(phys_w, phys_h))
    panel.setContentView_(view)
    panel.orderFrontRegardless()

    engine = lib.rook_metal_engine_new(ctypes.c_void_p(objc.pyobjc_id(layer)), None, 0)
    if not engine:
        _write_report(report_path, {"gate": "G9", "ok": False, "error": "rook_metal_engine_new returned NULL"})
        return 1

    def send_cmd(payload: dict) -> bool:
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        buf = ctypes.create_string_buffer(raw, len(raw))
        return bool(lib.rook_metal_engine_command(engine, ctypes.byref(buf), len(raw)))

    cmds_ok = {
        "theme": send_cmd({"cmd": "theme", "value": "dark"}),
        "state": send_cmd({"cmd": "state", "state": "thinking"}),
        "roster": send_cmd(
            {
                "cmd": "roster",
                "planets": [
                    {"id": "thread-a", "size": 1.0, "rhythm": 1.0, "lap": 9.0, "family": 1, "seed": 11, "moons": [], "name_half": 28},
                    {"id": "thread-b", "size": 0.9, "rhythm": 1.0, "lap": 11.0, "family": 2, "seed": 29, "moons": [], "name_half": 24},
                ],
            }
        ),
        "orrery": send_cmd({"cmd": "orrery", "open": True, "crescent": False}),
    }

    layout_buf = ctypes.create_string_buffer(16384)
    layout_len = ctypes.c_size_t(0)
    top_px = ctypes.c_float(110.0 * scale)
    state = {"ticks": 0, "ok_ticks": 0, "last_t": Quartz.CACurrentMediaTime(), "last_layout": None, "hit_results": []}

    class Driver(Foundation.NSObject):
        def onTick_(self, timer):
            now = Quartz.CACurrentMediaTime()
            dt = min(0.1, max(0.0, now - state["last_t"]))
            state["last_t"] = now
            state["ticks"] += 1
            ok = lib.rook_metal_engine_tick(
                engine,
                ctypes.c_float(dt),
                ctypes.c_uint32(phys_w),
                ctypes.c_uint32(phys_h),
                ctypes.c_float(scale),
                top_px,
                ctypes.byref(layout_buf),
                len(layout_buf),
                ctypes.byref(layout_len),
            )
            if ok:
                state["ok_ticks"] += 1
                if layout_len.value > 0:
                    try:
                        state["last_layout"] = json.loads(layout_buf.raw[: layout_len.value].decode("utf-8"))
                    except ValueError:
                        pass
            if state["ticks"] == frames_target - 5 and isinstance(state["last_layout"], dict):
                planets = state["last_layout"].get("planets") or []
                hit0 = -99
                if planets:
                    px, py = float(planets[0]["x"]), float(planets[0]["y"])
                    hit0 = int(lib.rook_metal_engine_hit_test(engine, ctypes.c_float(px), ctypes.c_float(py)))
                hit_miss = int(lib.rook_metal_engine_hit_test(engine, ctypes.c_float(9999.0), ctypes.c_float(9999.0)))
                state["hit_results"] = [hit0, hit_miss]
            if state["ticks"] >= frames_target:
                timer.invalidate()
                app.stop_(None)
                # NSApplication.run() only exits stop_() after receiving an event; post a dummy wakeup event.
                wake = AppKit.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
                    AppKit.NSEventTypeApplicationDefined,
                    Foundation.NSMakePoint(0, 0),
                    0,
                    0,
                    0,
                    None,
                    0,
                    0,
                    0,
                )
                app.postEvent_atStart_(wake, True)

    driver = Driver.alloc().init()
    timer = Foundation.NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
        1.0 / 60.0, driver, "onTick:", None, True
    )
    Foundation.NSRunLoop.mainRunLoop().addTimer_forMode_(timer, Foundation.NSRunLoopCommonModes)
    app.run()

    # Give the final Metal drawable ~150 ms to fire its presented handler before teardown.
    Foundation.NSRunLoop.mainRunLoop().runUntilDate_(Foundation.NSDate.dateWithTimeIntervalSinceNow_(0.15))
    lib.rook_metal_engine_free(engine)
    panel.orderOut_(None)
    Foundation.NSProcessInfo.processInfo().endActivity_(activity)

    deltas_ms = [
        (presented_times[i] - presented_times[i - 1]) * 1000.0
        for i in range(1, len(presented_times))
        if presented_times[i] > presented_times[i - 1]
    ]
    cb_deltas_ms = [
        (callback_times[i] - callback_times[i - 1]) * 1000.0
        for i in range(1, len(callback_times))
        if callback_times[i] > callback_times[i - 1]
    ]
    summary_deltas = deltas_ms or cb_deltas_ms
    sorted_deltas = sorted(summary_deltas)
    mean_ms = sum(sorted_deltas) / len(sorted_deltas) if sorted_deltas else None
    p95_ms = sorted_deltas[int(math.floor(0.95 * (len(sorted_deltas) - 1)))] if sorted_deltas else None
    last_layout = state["last_layout"] or {}
    ok = (
        all(cmds_ok.values())
        and state["ok_ticks"] == frames_target
        and len(callback_times) > 0
        and isinstance(last_layout.get("planets"), list)
        and len(last_layout["planets"]) == 2
        and state["hit_results"] == [0, -1]
    )
    _write_report(
        report_path,
        {
            "gate": "G9",
            "ok": ok,
            "dylib": str(dylib_path.resolve()),
            "scale": scale,
            "phys_size": [phys_w, phys_h],
            "cmds_ok": cmds_ok,
            "ticks": state["ticks"],
            "ok_ticks": state["ok_ticks"],
            "presented_count": len(presented_times),
            "callback_count": len(callback_times),
            "mean_interval_ms": round(mean_ms, 3) if mean_ms is not None else None,
            "p95_interval_ms": round(p95_ms, 3) if p95_ms is not None else None,
            "hit_results": state["hit_results"],
            "layout_keys": sorted(last_layout.keys()),
            "layout_form": last_layout.get("form"),
            "layout_open": last_layout.get("open"),
            "layout_planets": len(last_layout.get("planets") or []),
            "capabilities": last_layout.get("capabilities"),
        },
    )
    return 0 if ok else 1


def self_check() -> int:
    """Platform-independent check of ABI declarations and Tier 2 compile-free .app shim generation."""
    import tempfile

    header = Path(__file__).resolve().parent / "particles/rook_particles.h"
    text = header.read_text(encoding="utf-8")
    for fn_name in ABI_SIGNATURES:
        assert fn_name in text, f"{fn_name} missing from {header}"
    assert ABI_SIGNATURES["rook_metal_engine_new"][1] is ctypes.c_void_p
    assert ABI_SIGNATURES["rook_metal_engine_hit_test"][1] is ctypes.c_int32

    with tempfile.TemporaryDirectory(prefix="rook-mac-spike-check-") as td:
        base = Path(td)
        fake_py = base / "py/bin/python3.12"
        fake_py.parent.mkdir(parents=True)
        fake_py.write_bytes(b"fake-python-binary")
        fake_sp = base / "venv/lib/python3.12/site-packages"
        fake_sp.mkdir(parents=True)
        app = base / "RookSpike.app"
        exe = make_tier2_shim(fake_py, fake_sp, app)
        assert exe.is_file() and exe.read_bytes() == b"fake-python-binary"
        plist = plistlib.loads((app / "Contents/Info.plist").read_bytes())
        assert plist["CFBundleIdentifier"] == "com.rook.spike"
        assert plist["LSUIElement"] is True
        assert plist["NSMicrophoneUsageDescription"]
        cfg = (app / "Contents/pyvenv.cfg").read_text(encoding="utf-8")
        assert f"home = {fake_py.parent.resolve()}" in cfg
        assert "include-system-site-packages = false" in cfg
        py_ver = f"python{sys.version_info.major}.{sys.version_info.minor}"
        link = app / "Contents/lib" / py_ver / "site-packages"
        assert link.is_symlink() and link.resolve() == fake_sp.resolve()
    print("mac_spike self-check: passed.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Isolated macOS Phase 1 spike (Gates G1 & G9).")
    parser.add_argument("--self-check", action="store_true")
    parser.add_argument("--make-tier2-shim", action="store_true")
    parser.add_argument("--python", type=Path)
    parser.add_argument("--site-packages", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--bundle-id", default="com.rook.spike")
    parser.add_argument("--bundle-name", default="RookSpike")
    parser.add_argument("--gate", choices=("g1", "g9"))
    parser.add_argument("--dylib", type=Path)
    parser.add_argument("--frames", type=int, default=90)
    parser.add_argument("--request-mic", action="store_true")
    parser.add_argument("--audio-seconds", type=float, default=0.0)
    parser.add_argument("--report")
    args = parser.parse_args()

    if args.self_check:
        return self_check()
    if args.make_tier2_shim:
        if not (args.python and args.site_packages and args.out):
            parser.error("--make-tier2-shim requires --python, --site-packages, and --out")
        exe = make_tier2_shim(args.python, args.site_packages, args.out, args.bundle_id, args.bundle_name)
        print(exe)
        return 0
    if args.gate == "g1":
        return run_gate_g1(args.request_mic, args.audio_seconds, args.report)
    if args.gate == "g9":
        if not args.dylib:
            parser.error("--gate g9 requires --dylib")
        return run_gate_g9(args.dylib, args.frames, args.report)
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
