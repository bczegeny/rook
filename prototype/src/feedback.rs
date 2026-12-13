// Measure the compositor's presentation clock on Wayland, including discarded commits.
use wayland_client::{
    Connection, Dispatch, EventQueue, Proxy, QueueHandle,
    backend::{Backend, ObjectId},
    globals::{GlobalListContents, registry_queue_init},
    protocol::{wl_registry, wl_surface::WlSurface},
};
use wayland_protocols::wp::presentation_time::client::{
    wp_presentation::WpPresentation,
    wp_presentation_feedback::{Event, WpPresentationFeedback},
};
use winit::{
    raw_window_handle::{HasDisplayHandle, HasWindowHandle, RawDisplayHandle, RawWindowHandle},
    window::Window,
};

#[derive(Default)]
struct Samples {
    times: Vec<u64>,
    discarded: usize,
    pending: usize,
}

impl Dispatch<wl_registry::WlRegistry, GlobalListContents> for Samples {
    fn event(
        _: &mut Self,
        _: &wl_registry::WlRegistry,
        _: wl_registry::Event,
        _: &GlobalListContents,
        _: &Connection,
        _: &QueueHandle<Self>,
    ) {
    }
}
wayland_client::delegate_noop!(Samples: ignore WpPresentation);

impl Dispatch<WpPresentationFeedback, ()> for Samples {
    fn event(
        state: &mut Self,
        _: &WpPresentationFeedback,
        event: Event,
        _: &(),
        _: &Connection,
        _: &QueueHandle<Self>,
    ) {
        match event {
            Event::Presented {
                tv_sec_hi,
                tv_sec_lo,
                tv_nsec,
                ..
            } => {
                let secs = (u64::from(tv_sec_hi) << 32) | u64::from(tv_sec_lo);
                state.times.push(secs * 1_000_000_000 + u64::from(tv_nsec));
            }
            Event::Discarded => state.discarded += 1,
            _ => return,
        }
        state.pending -= 1;
    }
}

pub struct Feedback {
    presentation: WpPresentation,
    surface: WlSurface,
    queue: EventQueue<Samples>,
    samples: Samples,
    _window: std::sync::Arc<Window>,
}

impl Feedback {
    pub fn new(window: std::sync::Arc<Window>) -> Option<Self> {
        let RawDisplayHandle::Wayland(display) = window.display_handle().ok()?.as_raw() else {
            return None;
        };
        let RawWindowHandle::Wayland(handle) = window.window_handle().ok()?.as_raw() else {
            return None;
        };
        // Winit owns both objects. Keep the window alive until the guest queue drops.
        let (backend, id) = unsafe {
            (
                Backend::from_foreign_display(display.display.as_ptr().cast()),
                ObjectId::from_ptr(WlSurface::interface(), handle.surface.as_ptr().cast()).ok()?,
            )
        };
        let conn = Connection::from_backend(backend);
        let surface = WlSurface::from_id(&conn, id).ok()?;
        let (globals, queue) = registry_queue_init(&conn).ok()?;
        let presentation = globals.bind(&queue.handle(), 1..=1, ()).ok()?;
        Some(Self {
            presentation,
            surface,
            queue,
            samples: Samples::default(),
            _window: window,
        })
    }
    pub fn request(&mut self) {
        self.queue.dispatch_pending(&mut self.samples).unwrap();
        self.presentation
            .feedback(&self.surface, &self.queue.handle(), ());
        self.samples.pending += 1;
    }
    pub fn report(&mut self) {
        self.queue.dispatch_pending(&mut self.samples).unwrap();
        let s = &self.samples;
        let mut gaps = s
            .times
            .windows(2)
            .map(|p| (p[1] - p[0]) as f64 / 1e6)
            .collect::<Vec<_>>();
        if !gaps.is_empty() {
            let fps = gaps.len() as f64 * 1000. / gaps.iter().sum::<f64>();
            let late = gaps.iter().filter(|&&ms| ms > 25.).count();
            println!(
                "Wayland presented {} at {:.2} FPS, p95 {:.3} ms, gaps >25 ms {}, discarded {}, pending {}",
                s.times.len(),
                fps,
                crate::bench::p95(&mut gaps),
                late,
                s.discarded,
                s.pending
            );
        } else {
            println!("No presentation timestamps available");
        }
    }
}
