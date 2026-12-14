use super::surface_engine::SurfaceEngine;
use std::{
    ffi::c_void,
    panic::{AssertUnwindSafe, catch_unwind},
};
use wgpu::SurfaceTargetUnsafe;

pub struct VisualEngine(SurfaceEngine);

impl VisualEngine {
    /// # Safety
    /// The caller must supply a live IDCompositionVisual on its owning thread.
    pub unsafe fn new(visual: *mut c_void, manifest: &[u8]) -> Option<Self> {
        if visual.is_null() {
            return None;
        }
        catch_unwind(|| unsafe {
            SurfaceEngine::new(SurfaceTargetUnsafe::CompositionVisual(visual), manifest).map(Self)
        })
        .ok()
        .flatten()
    }

    pub fn command(&mut self, bytes: &[u8]) -> bool {
        catch_unwind(AssertUnwindSafe(|| self.0.handle.command(bytes).is_some())).unwrap_or(false)
    }

    pub fn tick(
        &mut self,
        dt: f32,
        width: u32,
        height: u32,
        scale: f32,
        top: f32,
        out: &mut Vec<u8>,
    ) -> bool {
        catch_unwind(AssertUnwindSafe(|| {
            if !self.0.tick(dt, width, height, scale, top) {
                return false;
            }
            *out = self.0.handle.layout().into_bytes();
            true
        }))
        .unwrap_or(false)
    }

    pub fn hit_test(&self, x: f32, y: f32) -> i32 {
        catch_unwind(AssertUnwindSafe(|| self.0.handle.hit(x, y))).unwrap_or(-1)
    }
}
