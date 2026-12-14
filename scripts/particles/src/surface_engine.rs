use super::*;
use crate::engine::EngineHandle;
use std::sync::{
    Arc,
    atomic::{AtomicBool, Ordering},
};

pub(super) struct SurfaceEngine {
    pub(super) handle: EngineHandle,
    surface: Surface<'static>,
    failed: Arc<AtomicBool>,
}

impl SurfaceEngine {
    pub(super) unsafe fn new(target: SurfaceTargetUnsafe, manifest: &[u8]) -> Option<Self> {
        let gpu = instance();
        let surface = unsafe { gpu.create_surface_unsafe(target) }.ok()?;
        let handle = EngineHandle::new(&gpu, Some(&surface), manifest)?;
        let cfg = handle.gpu.config.as_ref()?;
        if cfg.format != OUTPUT || cfg.alpha_mode != CompositeAlphaMode::PreMultiplied {
            return None;
        }
        let failed = Arc::new(AtomicBool::new(false));
        let lost = failed.clone();
        handle
            .gpu
            .device
            .set_device_lost_callback(move |_, _| lost.store(true, Ordering::Release));
        let error = failed.clone();
        handle
            .gpu
            .device
            .on_uncaptured_error(Arc::new(move |_| error.store(true, Ordering::Release)));
        Some(Self {
            handle,
            surface,
            failed,
        })
    }

    pub(super) fn tick(&mut self, dt: f32, width: u32, height: u32, scale: f32, top: f32) -> bool {
        if self.failed.load(Ordering::Acquire)
            || !(1..=8192).contains(&width)
            || !(1..=8192).contains(&height)
        {
            return false;
        }
        let g = &mut self.handle.gpu;
        let Some(cfg) = g.config.as_mut() else {
            return false;
        };
        if (cfg.width, cfg.height) != (width, height) {
            cfg.width = width;
            cfg.height = height;
            self.surface.configure(&g.device, cfg);
        }
        let texture = match self.surface.get_current_texture() {
            CurrentSurfaceTexture::Success(t) | CurrentSurfaceTexture::Suboptimal(t) => Some(t),
            CurrentSurfaceTexture::Timeout | CurrentSurfaceTexture::Occluded => None,
            CurrentSurfaceTexture::Outdated => {
                self.surface.configure(&g.device, cfg);
                None
            }
            _ => return false,
        };
        let [cx, cy] = self
            .handle
            .origin
            .map(|[x, y]| [x * scale, y * scale])
            .unwrap_or([width as f32 * 0.5, top]);
        if let Some(texture) = texture {
            let view = texture.texture.create_view(&Default::default());
            if !self.handle.tick(dt, Some(&view), scale, cx, cy) {
                return false;
            }
            self.handle.gpu.queue.present(texture);
        } else if !self.handle.tick(dt, None, scale, cx, cy) {
            return false;
        }
        !self.failed.load(Ordering::Acquire)
    }
}
