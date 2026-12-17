//! Render directly into the helper's transparent CAMetalLayer. The layer owns its drawables.
use crate::engine::input;
use std::{
    ffi::c_void,
    panic::{AssertUnwindSafe, catch_unwind},
};
use wgpu::SurfaceTargetUnsafe;

use super::surface_engine::SurfaceEngine as MetalEngine;

#[unsafe(no_mangle)]
unsafe extern "C" fn rook_metal_engine_new(
    layer: *mut c_void,
    data: *const u8,
    len: usize,
) -> *mut MetalEngine {
    catch_unwind(|| {
        if layer.is_null() {
            return None;
        }
        let target = SurfaceTargetUnsafe::CoreAnimationLayer(layer);
        let engine = unsafe { MetalEngine::new(target, input(data, len)?) }?;
        Some(Box::into_raw(Box::new(engine)))
    })
    .ok()
    .flatten()
    .unwrap_or_default()
}

#[unsafe(no_mangle)]
unsafe extern "C" fn rook_metal_engine_command(
    state: *mut MetalEngine,
    data: *const u8,
    len: usize,
) -> bool {
    catch_unwind(AssertUnwindSafe(|| unsafe {
        state.as_mut()?.handle.command(input(data, len)?)
    }))
    .ok()
    .flatten()
    .is_some()
}

#[unsafe(no_mangle)]
unsafe extern "C" fn rook_metal_engine_set_label(
    state: *mut MetalEngine,
    thread_id: *const u8,
    thread_id_len: usize,
    rgba: *const u8,
    rgba_len: usize,
    width: u32,
    height: u32,
    logical_scale: f32,
) -> bool {
    unsafe {
        state.as_mut().is_some_and(|s| {
            crate::engine::rook_engine_set_label(
                &mut s.handle,
                thread_id,
                thread_id_len,
                rgba,
                rgba_len,
                width,
                height,
                logical_scale,
            )
        })
    }
}

#[unsafe(no_mangle)]
unsafe extern "C" fn rook_metal_engine_clear_label(
    state: *mut MetalEngine,
    thread_id: *const u8,
    thread_id_len: usize,
) -> bool {
    unsafe {
        state.as_mut().is_some_and(|s| {
            crate::engine::rook_engine_clear_label(&mut s.handle, thread_id, thread_id_len)
        })
    }
}

#[unsafe(no_mangle)]
unsafe extern "C" fn rook_metal_engine_layout(
    state: *mut MetalEngine,
    layout: *mut u8,
    cap: usize,
    len: *mut usize,
) -> bool {
    unsafe {
        state.as_mut().is_some_and(|s| {
            crate::engine::rook_engine_layout(&mut s.handle, layout, cap, len)
        })
    }
}

#[unsafe(no_mangle)]
unsafe extern "C" fn rook_metal_engine_tick(
    state: *mut MetalEngine,
    dt: f32,
    width: u32,
    height: u32,
    scale: f32,
    top: f32,
    layout: *mut u8,
    cap: usize,
    len: *mut usize,
) -> bool {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(s) = (unsafe { state.as_mut() }) else {
            return false;
        };
        s.tick(dt, width, height, scale, top) && unsafe { s.handle.write_layout(layout, cap, len) }
    }))
    .unwrap_or(false)
}

#[unsafe(no_mangle)]
unsafe extern "C" fn rook_metal_engine_hit_test(state: *mut MetalEngine, x: f32, y: f32) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        unsafe { state.as_ref() }.map_or(-1, |s| s.handle.hit(x, y))
    }))
    .unwrap_or(-1)
}

#[unsafe(no_mangle)]
unsafe extern "C" fn rook_metal_engine_hit_test_thread(
    state: *mut MetalEngine,
    x: f32,
    y: f32,
    out: *mut u8,
    cap: usize,
) -> usize {
    catch_unwind(AssertUnwindSafe(|| unsafe {
        state
            .as_ref()
            .map_or(0, |s| s.handle.hit_thread(x, y, out, cap))
    }))
    .unwrap_or(0)
}

#[unsafe(no_mangle)]
unsafe extern "C" fn rook_metal_engine_free(state: *mut MetalEngine) {
    if !state.is_null() {
        let _ = catch_unwind(AssertUnwindSafe(|| drop(unsafe { Box::from_raw(state) })));
    }
}
