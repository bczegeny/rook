//! Render directly into the helper's transparent CAMetalLayer. The layer owns its drawables.
//! The page keeps the flight clock, input regions and caption positions in one coordinate system.
use super::*;
use std::ffi::c_void;
use std::sync::{
    Arc,
    atomic::{AtomicBool, Ordering},
};

struct Metal {
    live: Live,
    surface: Surface<'static>,
    config: SurfaceConfiguration,
    failed: Arc<AtomicBool>,
}

impl Metal {
    unsafe fn new(layer: *mut c_void) -> Self {
        let gpu = instance();
        // RookHelper retains the layer until it frees this renderer on the main thread.
        let surface =
            unsafe { gpu.create_surface_unsafe(SurfaceTargetUnsafe::CoreAnimationLayer(layer)) }
                .unwrap();
        let adapter = pollster::block_on(gpu.request_adapter(&RequestAdapterOptions {
            compatible_surface: Some(&surface),
            power_preference: PowerPreference::LowPower,
            ..Default::default()
        }))
        .unwrap();
        let live = Live::with_adapter(&adapter);
        let failed = Arc::new(AtomicBool::new(false));
        let lost = failed.clone();
        live.device
            .set_device_lost_callback(move |_, _| lost.store(true, Ordering::Release));
        let error = failed.clone();
        live.device.on_uncaptured_error(Arc::new(move |e| {
            eprintln!("Rook Metal: {e}");
            error.store(true, Ordering::Release);
        }));
        let mut config = surface.get_default_config(&adapter, 1, 1).unwrap();
        config.format = OUTPUT;
        config.alpha_mode = CompositeAlphaMode::PreMultiplied;
        config.present_mode = PresentMode::Fifo;
        config.desired_maximum_frame_latency = 2;
        Self {
            live,
            surface,
            config,
            failed,
        }
    }

    fn draw(&mut self, data: &[f32]) -> bool {
        // The fixed header is followed by the GPU's padded instance rows, then optional helix points.
        let Some((header, data)) = data.split_at_checked(12) else {
            return false;
        };
        let [
            width,
            height,
            scale,
            t,
            intensity,
            share,
            error,
            top,
            n,
            light,
            strands,
            _,
        ] = *header.as_array::<12>().unwrap();
        let (w, h, count) = (width as u32, height as u32, n as u32);
        if self.failed.load(Ordering::Acquire)
            || !(2..=2960).contains(&w)
            || !(2..=1920).contains(&h)
            || !(1..=4736).contains(&count)
            || data.len() != count as usize * 12 + if strands > 0. { 769 } else { 0 }
        {
            return false;
        }
        let l = &mut self.live;
        if self.config.width != w || self.config.height != h {
            self.config.width = w;
            self.config.height = h;
            self.surface.configure(&l.device, &self.config);
            l.raster.resize(w, h);
        }
        let texture = match self.surface.get_current_texture() {
            CurrentSurfaceTexture::Success(t) | CurrentSurfaceTexture::Suboptimal(t) => t,
            _ => return false,
        };
        let mut frame = [0.0f32; 40];
        frame[..9].copy_from_slice(&[width, height, scale, t, intensity, share, 1., 1., n]);
        frame[12] = width * 0.5;
        frame[13] = top;
        frame[21] = if light > 0. { -2. } else { -1. }; // Both page themes use HDR and bloom.
        frame[23] = error;
        let (rows, braid) = data.split_at(count as usize * 12);
        l.queue
            .write_buffer(&l.uniforms, 0, bytemuck::cast_slice(&frame));
        l.queue.write_buffer(&l.rows, 0, bytemuck::cast_slice(rows));
        if !braid.is_empty() {
            l.queue
                .write_buffer(&l.braid, 0, bytemuck::cast_slice(braid));
        }
        let mut cmd = l.device.create_command_encoder(&Default::default());
        let view = texture.texture.create_view(&Default::default());
        l.encode(&mut cmd, &view, count, count, false, strands > 0., false);
        l.queue.submit([cmd.finish()]);
        l.queue.present(texture);
        !self.failed.load(Ordering::Acquire)
    }
}

// The helper calls these on the main thread with a retained layer and borrowed NSData.
#[unsafe(no_mangle)]
unsafe extern "C" fn rook_metal_new(layer: *mut c_void) -> *mut Metal {
    std::panic::catch_unwind(|| Box::into_raw(Box::new(unsafe { Metal::new(layer) })))
        .unwrap_or_default()
}

#[unsafe(no_mangle)]
unsafe extern "C" fn rook_metal_frame(state: *mut Metal, bytes: *const u8, len: usize) -> bool {
    std::panic::catch_unwind(AssertUnwindSafe(|| {
        let Ok(data) = bytemuck::try_cast_slice(unsafe { slice::from_raw_parts(bytes, len) })
        else {
            return false;
        };
        unsafe { &mut *state }.draw(data)
    }))
    .unwrap_or(false)
}

#[unsafe(no_mangle)]
unsafe extern "C" fn rook_metal_free(state: *mut Metal) {
    let _ = std::panic::catch_unwind(AssertUnwindSafe(|| drop(unsafe { Box::from_raw(state) })));
}
