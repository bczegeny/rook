mod bench;
mod card;
mod diagram;
#[cfg(target_os = "linux")]
mod feedback;
mod film;
mod genesis;
mod gpu;
#[cfg(feature = "naga")]
mod metal;
mod presence;
mod raster;
mod sketch;
mod thinking;
mod voice;

use gpu::Engine;
use rook_particles::HZ;
use std::{
    io::BufRead,
    sync::Arc,
    time::{Duration, Instant},
};
use wgpu::CurrentSurfaceTexture::*;
use winit::{
    application::ApplicationHandler,
    dpi::LogicalSize,
    event::{ElementState, WindowEvent},
    event_loop::{ActiveEventLoop, ControlFlow, EventLoop},
    keyboard::{Key, NamedKey},
    window::Window,
};

struct Player {
    window: Arc<Window>,
    surface: wgpu::Surface<'static>,
    engine: Engine,
    start: Instant,
    next: Instant,
    paused: Option<Instant>,
    pointer: Option<(f32, f32)>,
    #[cfg(target_os = "linux")]
    feedback: Option<feedback::Feedback>,
    submitted: u64,
    skipped: u64,
    finished: Option<Instant>,
}

#[derive(Default)]
struct App {
    player: Option<Player>,
    events: std::collections::VecDeque<(u64, String)>,
    busy: bool,
    family: bool,
    frames: u64,
}

impl Player {
    fn event(&mut self, command: &str) {
        self.engine.event(command);
    }

    fn pause(&mut self, hidden: bool) {
        if hidden {
            self.paused.get_or_insert_with(Instant::now);
        } else if let Some(at) = self.paused.take() {
            self.start += at.elapsed();
            self.next = Instant::now();
        }
    }
}

impl ApplicationHandler<(u64, String)> for App {
    fn resumed(&mut self, el: &ActiveEventLoop) {
        if let Some(p) = &mut self.player {
            p.pause(false);
            return;
        }
        if el.available_monitors().next().is_none() {
            eprintln!("No active display. Use --bench for offscreen measurements.");
            el.exit();
            return;
        }
        let window = Arc::new(
            el.create_window(
                Window::default_attributes()
                    .with_title("Rook particle prototype")
                    .with_inner_size(LogicalSize::new(768., 320.))
                    .with_transparent(true)
                    .with_resizable(false),
            )
            .unwrap(),
        );
        let instance = gpu::instance();
        let surface = instance.create_surface(window.clone()).unwrap();
        let size = window.inner_size();
        let mut engine = Engine::new(
            &instance,
            Some((&surface, size.width, size.height)),
            self.busy,
            self.family,
        );
        // Finish first-use pipeline compilation before starting the animation clock.
        let warm = gpu::texture(
            &engine.device,
            size.width,
            size.height,
            gpu::OUTPUT,
            wgpu::TextureUsages::RENDER_ATTACHMENT,
        );
        engine.draw(
            &warm.create_view(&Default::default()),
            window.scale_factor() as f32,
            0,
            None,
        );
        engine
            .device
            .poll(wgpu::PollType::wait_indefinitely())
            .unwrap();
        #[cfg(target_os = "linux")]
        let feedback = if self.frames > 0 {
            feedback::Feedback::new(window.clone())
        } else {
            None
        };
        let start = Instant::now();
        self.player = Some(Player {
            window,
            surface,
            engine,
            start,
            next: start,
            paused: None,
            pointer: None,
            #[cfg(target_os = "linux")]
            feedback,
            submitted: 0,
            skipped: 0,
            finished: None,
        });
    }
    fn suspended(&mut self, _: &ActiveEventLoop) {
        if let Some(p) = &mut self.player {
            p.pause(true);
        }
    }
    fn user_event(&mut self, _: &ActiveEventLoop, ev: (u64, String)) {
        let at = self.events.partition_point(|e| e.0 <= ev.0);
        self.events.insert(at, ev);
    }
    fn window_event(
        &mut self,
        el: &ActiveEventLoop,
        _: winit::window::WindowId,
        event: WindowEvent,
    ) {
        let Some(p) = &mut self.player else { return };
        match event {
            WindowEvent::CloseRequested => el.exit(),
            WindowEvent::Occluded(hidden) => p.pause(hidden),
            WindowEvent::Resized(size) => {
                let zero = size.width == 0 || size.height == 0;
                p.pause(zero);
                if !zero {
                    let cfg = p.engine.config.as_mut().unwrap();
                    if (cfg.width, cfg.height) == (size.width, size.height) {
                        return;
                    }
                    cfg.width = size.width;
                    cfg.height = size.height;
                    p.surface.configure(&p.engine.device, cfg);
                }
            }
            WindowEvent::CursorMoved { position, .. } => {
                let pos = position.to_logical::<f32>(p.window.scale_factor());
                p.pointer = Some((pos.x - 384., pos.y - 128.));
            }
            WindowEvent::CursorLeft { .. } => {
                p.pointer = None;
                p.engine.time.hover = None;
            }
            WindowEvent::MouseInput {
                state: ElementState::Pressed,
                ..
            } => p.event("send"),
            WindowEvent::KeyboardInput { event, .. }
                if event.state.is_pressed() && !event.repeat =>
            {
                match event.logical_key {
                    Key::Named(NamedKey::Escape) => el.exit(),
                    Key::Named(NamedKey::Space) => p.engine.time.opened = !p.engine.time.opened,
                    Key::Character(k) if k == "c" => p.engine.time.family = !p.engine.time.family,
                    Key::Character(k) if k == "l" => {
                        p.engine.presence.light = !p.engine.presence.light
                    }
                    Key::Character(k) if k == "t" => p.event("send"),
                    _ => {}
                }
            }
            _ => {}
        }
    }
    fn about_to_wait(&mut self, el: &ActiveEventLoop) {
        let Some(p) = &mut self.player else { return };
        if let Some(end) = p.finished {
            if Instant::now() < end {
                el.set_control_flow(ControlFlow::WaitUntil(end));
                return;
            }
            println!(
                "{} submissions, {} skipped simulation deadlines",
                p.submitted, p.skipped
            );
            #[cfg(target_os = "linux")]
            if let Some(f) = &mut p.feedback {
                f.report();
            }
            el.exit();
            return;
        }
        if p.paused.is_some() {
            el.set_control_flow(ControlFlow::Wait);
            return;
        }
        if Instant::now() < p.next {
            el.set_control_flow(ControlFlow::WaitUntil(p.next));
            return;
        }
        let output = match p.surface.get_current_texture() {
            Success(t) | Suboptimal(t) => t,
            Outdated | Lost => {
                p.surface
                    .configure(&p.engine.device, p.engine.config.as_ref().unwrap());
                el.set_control_flow(ControlFlow::Poll);
                return;
            }
            Occluded => {
                p.pause(true);
                return;
            }
            Timeout => {
                el.set_control_flow(ControlFlow::WaitUntil(
                    Instant::now() + Duration::from_millis(16),
                ));
                return;
            }
            Validation => panic!("Surface validation failed"),
        };
        if p.submitted == 0 {
            p.start = Instant::now();
        }
        let tick = 1 + (p.start.elapsed().as_nanos() * HZ as u128 / 1_000_000_000) as u64;
        let steps = tick.saturating_sub(p.engine.time.tick);
        p.skipped += steps.saturating_sub(1);
        // A suspended desktop can resume without a window event. Drop the hidden interval.
        if steps > 6 {
            p.start += Duration::from_secs_f64((steps - 6) as f64 / HZ as f64);
        }
        let steps = steps.min(6);
        let tick = p.engine.time.tick + steps;
        for step in 0..steps {
            while self
                .events
                .front()
                .is_some_and(|e| e.0 <= p.engine.time.tick)
            {
                p.event(&self.events.pop_front().unwrap().1);
            }
            let t = &mut p.engine.time;
            if let Some((x, y)) = p.pointer {
                t.hover = t.orbit.hit(x, y);
            }
            t.step();
            if step + 1 < steps {
                p.engine.draw(
                    &output.texture.create_view(&Default::default()),
                    p.window.scale_factor() as f32,
                    2,
                    None,
                );
            }
        }
        p.engine.draw(
            &output.texture.create_view(&Default::default()),
            p.window.scale_factor() as f32,
            steps.min(1) as u32,
            None,
        );
        #[cfg(target_os = "linux")]
        if let Some(f) = &mut p.feedback {
            f.request();
        }
        p.window.pre_present_notify();
        p.engine.queue.present(output);
        p.submitted += 1;
        p.next = p.start + Duration::from_secs_f64(tick as f64 / HZ as f64);
        if p.submitted == self.frames {
            p.finished = Some(Instant::now() + Duration::from_millis(100));
        }
        el.set_control_flow(ControlFlow::WaitUntil(p.next));
    }
}

fn main() {
    let args = std::env::args().collect::<Vec<_>>();
    let has = |key: &str| args.iter().any(|s| s == key);
    let value = |key: &str| args.windows(2).find(|a| a[0] == key).map(|a| a[1].as_str());
    #[cfg(feature = "naga")]
    if has("--msl") {
        metal::translate();
        return;
    }
    if let Some(frames) = value("--film") {
        film::render(frames.parse().unwrap());
        return;
    }
    if has("--targets") {
        bench::targets();
        return;
    }
    let capture = value("--capture").map(std::path::Path::new);
    if has("--bench") || capture.is_some() {
        bench::run(if has("--2x") { 2 } else { 1 }, capture);
        return;
    }
    let event_loop = EventLoop::with_user_event().build().unwrap();
    let proxy = event_loop.create_proxy();
    std::thread::spawn(move || {
        for line in std::io::stdin().lock().lines().map_while(Result::ok) {
            if let Some((tick, cmd)) = line.split_once(' ') {
                if let Ok(tick) = tick.parse() {
                    if proxy.send_event((tick, cmd.to_owned())).is_err() {
                        break;
                    }
                }
            }
        }
    });
    let mut app = App {
        busy: has("--orrery"),
        family: has("--family"),
        frames: value("--frames").map_or(0, |v| v.parse().unwrap()),
        ..Default::default()
    };
    event_loop.run_app(&mut app).unwrap();
}
