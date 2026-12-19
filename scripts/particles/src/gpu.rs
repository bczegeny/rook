use crate::{
    Timeline,
    orbit::{self, Seed},
    pack::Pack,
};
use bytemuck::{Pod, Zeroable, bytes_of, cast_slice};
use wgpu::{util::DeviceExt, *};

pub use crate::raster::*;
use crate::{
    diagram,
    presence::{MAX_GRAINS, Presence, voiced},
};
// A send lasts 45 ticks. A new click can arrive on every tick.
const SENDS: usize = 45;
const WAVE: u32 = 480;

// Version 3. Each row starts on a WGSL 16-byte boundary.
#[repr(C, align(16))]
#[derive(Clone, Copy, Pod, Zeroable)]
pub(crate) struct ViewportUniform {
    backing: [f32; 2],
    scale: f32,
    elapsed: f32,
    rect: [f32; 4],
    uv_bounds: [f32; 4],
    origin: [f32; 2],
    theme: f32,
    reduced_motion: u32,
    dust_time: f32,
    count: u32,
    step: u32,
    version: u32,
}

#[repr(C, align(16))]
#[derive(Clone, Copy, Pod, Zeroable)]
pub(crate) struct PresenceUniform {
    style: [f32; 4],
    mode: [f32; 4],
    motion: [f32; 4],
    spring: [f32; 4],
    kick: [f32; 4],
    carry: [f32; 4],
    anchor: [f32; 2],
    tether: [f32; 2],
    rest_y: f32,
    form_y: f32,
    loop_scale: f32,
    envelope: f32,
    shift_y: f32,
    held_y: f32,
    voice_mode: f32,
    active_count: u32,
    carry_velocity: [f32; 2],
    scene_mode: u32,
    version: u32,
}

#[repr(C, align(16))]
#[derive(Clone, Copy, Pod, Zeroable)]
pub(crate) struct OrbitUniform {
    center: [f32; 2],
    radii: [f32; 2],
    arc_start: f32,
    arc_span: f32,
    open: f32,
    closing: f32,
    fit_origin: [f32; 2],
    sign: f32,
    scale: f32,
    peek: f32,
    crescent: f32,
    trace_phase: f32,
    wave_age: f32,
    hover_slot: i32,
    family: f32,
    planet_count: u32,
    version: u32,
}

#[repr(C, align(16))]
#[derive(Clone, Copy, Pod, Zeroable)]
pub(crate) struct EffectSlot {
    pub kind: u32,
    pub progress: f32,
    origin_xy: [f32; 2],
    params: [f32; 4],
}

#[repr(C, align(16))]
#[derive(Clone, Copy, Pod, Zeroable)]
pub(crate) struct EffectsUniform {
    pub slots: [EffectSlot; 4],
}

const _: () = {
    assert!(size_of::<ViewportUniform>() == 80 && align_of::<ViewportUniform>() == 16);
    assert!(size_of::<PresenceUniform>() == 160 && align_of::<PresenceUniform>() == 16);
    assert!(size_of::<OrbitUniform>() == 80 && align_of::<OrbitUniform>() == 16);
    assert!(size_of::<EffectSlot>() == 32 && align_of::<EffectSlot>() == 16);
    assert!(size_of::<EffectsUniform>() == 128 && align_of::<EffectsUniform>() == 16);
};

#[derive(Clone, Copy)]
pub(crate) enum Effect {
    ContainmentBreak = 1,
}

pub struct Engine {
    pub device: Device,
    pub queue: Queue,
    pub config: Option<SurfaceConfiguration>,
    pub time: Timeline,
    pub(crate) rest_y: f32,
    pub(crate) loop_scale: f32,
    pub(crate) form_y: f32,
    last_rest_y: f32,
    // The host window's motion that the grains have not felt yet, in logical px (see the carry command).
    pub(crate) carry: [f32; 2],
    // Smoothed and peak carry speed, and ticks since the window last moved.
    drift: f32,
    peak: f32,
    still: u32,
    pub(crate) throws: Vec<(orbit::PlanetId, u64, bool)>,
    viewport: Buffer,
    icon: Buffer,
    orbit_uniform: Buffer,
    effects: Buffer,
    active_effects: [Option<(Effect, u64)>; 4],
    next_effect: usize,
    pub(crate) reduced_motion: bool,
    pub(crate) scene_mode: u32,
    pub(crate) tether: [f32; 2],
    bodies: Buffer,
    pub rows: Buffer,
    count: u32,
    pub presence: Presence,
    pub filming: bool,
    goals: Buffer,
    braid: Buffer,
    arrival: (ComputePipeline, BindGroup),
    pub(crate) raster: Raster,
    pub(crate) atlas: crate::labels::Atlas,
    layer: diagram::Layer,
    compute: ComputePipeline,
    input: BindGroup,
    fold: (ComputePipeline, BindGroup),
    seeds: Buffer,
    templates: Vec<Seed>,
    planets: Vec<[f32; 12]>,
    pub(crate) koi: crate::koi::KoiPond,
    devs_loop_style: f32,
    #[cfg(feature = "player")]
    labels: Option<Pass>,
}

impl Engine {
    #[cfg(feature = "player")]
    pub fn new(
        instance: &Instance,
        surface: Option<(&Surface, u32, u32)>,
        opened: bool,
        family: bool,
    ) -> Self {
        Self::create(instance, surface, opened, family, true)
    }
    pub(crate) fn create(
        instance: &Instance,
        surface: Option<(&Surface, u32, u32)>,
        opened: bool,
        family: bool,
        demo: bool,
    ) -> Self {
        let adapter = pollster::block_on(instance.request_adapter(&RequestAdapterOptions {
            compatible_surface: surface.map(|v| v.0),
            power_preference: PowerPreference::LowPower,
            ..Default::default()
        }))
        .expect("No compatible GPU");
        let info = adapter.get_info();
        eprintln!("{:?} {}", info.backend, info.name);
        let features = if cfg!(any(test, feature = "player")) {
            adapter.features() & Features::TIMESTAMP_QUERY
        } else {
            Features::empty()
        };
        let desc = DeviceDescriptor {
            required_features: features,
            ..Default::default()
        };
        let default_device = || pollster::block_on(adapter.request_device(&desc)).unwrap();
        #[cfg(target_os = "linux")]
        let (device, queue) = if !demo && surface.is_none() {
            crate::dmabuf::open(&adapter, &desc).unwrap_or_else(default_device)
        } else {
            default_device()
        };
        #[cfg(not(target_os = "linux"))]
        let (device, queue) = default_device();
        let config = surface.map(|(s, w, h)| {
            let mut cfg = s.get_default_config(&adapter, w, h).unwrap();
            let caps = s.get_capabilities(&adapter);
            assert!(caps.formats.contains(&OUTPUT));
            cfg.format = OUTPUT;
            cfg.present_mode = PresentMode::Fifo;
            if caps
                .alpha_modes
                .contains(&CompositeAlphaMode::PreMultiplied)
            {
                cfg.alpha_mode = CompositeAlphaMode::PreMultiplied;
            }
            s.configure(&device, &cfg);
            cfg
        });

        let data =
            miniz_oxide::inflate::decompress_to_vec_zlib(include_bytes!("../grains.z")).unwrap();
        let style = cast_slice::<_, f32>(&data[..16]).try_into().unwrap();
        let planets = cast_slice::<_, [f32; 12]>(&data[16..496]).to_vec();
        let templates = cast_slice::<_, Seed>(&data[512..]).to_vec();
        let mut time = Timeline::new(
            if demo { planets.clone() } else { Vec::new() },
            opened,
            family,
        );
        let grains = time.orbit.grains(&templates);
        let count = grains.len() as u32;
        let storage = |bytes: &[u8], usage| {
            device.create_buffer_init(&util::BufferInitDescriptor {
                label: None,
                contents: bytes,
                usage,
            })
        };
        let seeds = storage(
            &vec![0; MAX_GRAINS * 64],
            BufferUsages::STORAGE | BufferUsages::COPY_DST,
        );
        queue.write_buffer(&seeds, 0, cast_slice(&grains));
        let mut initial =
            vec![[0f32; 12]; MAX_GRAINS.max(count as usize + 72 * SENDS + WAVE as usize)];
        for (row, s) in initial.iter_mut().zip(&templates).take(640) {
            *row = [
                s[12], s[13], s[5], 0., s[14], s[15], 0., s[6], s[7], s[8], s[9], 0.,
            ];
        }
        let rows = storage(
            cast_slice(&initial),
            BufferUsages::STORAGE | BufferUsages::COPY_SRC | BufferUsages::COPY_DST,
        );
        let uniform = |bytes: &[u8]| storage(bytes, BufferUsages::UNIFORM | BufferUsages::COPY_DST);
        let viewport = uniform(bytes_of(&ViewportUniform::zeroed()));
        let icon = uniform(bytes_of(&PresenceUniform::zeroed()));
        let orbit_uniform = uniform(bytes_of(&OrbitUniform::zeroed()));
        let effects = uniform(bytes_of(&EffectsUniform::zeroed()));
        let bodies = storage(
            &[0; (orbit::THROWS + SENDS) * 48],
            BufferUsages::STORAGE | BufferUsages::COPY_DST,
        );
        let mut presence = Presence::new(style);
        let layer = diagram::Layer::new(&device, &mut presence.diagram);
        let goals = storage(
            &vec![0; MAX_GRAINS * 32 + 640 * 4],
            BufferUsages::STORAGE | BufferUsages::COPY_DST,
        );
        let braid = storage(
            &[0; 128 * 6 * 4 + 4],
            BufferUsages::STORAGE | BufferUsages::COPY_DST,
        );
        let module = device.create_shader_module(ShaderModuleDescriptor {
            label: Some("Rook"),
            source: ShaderSource::Wgsl(SHADER.into()),
        });
        let raster = Raster::new(&device, &module, &viewport, &icon, &effects, &rows, &braid);
        let atlas = crate::labels::Atlas::new(&device, &module, &viewport);
        let fold = device.create_compute_pipeline(&ComputePipelineDescriptor {
            label: Some("Orrery return"),
            layout: None,
            module: &module,
            entry_point: Some("fold"),
            compilation_options: Default::default(),
            cache: None,
        });
        let fold_group = bindings(
            &device,
            fold.get_bind_group_layout(0),
            &[
                (13, icon.as_entire_binding()),
                (14, orbit_uniform.as_entire_binding()),
                (2, bodies.as_entire_binding()),
                (3, rows.as_entire_binding()),
            ],
        );
        let compute = device.create_compute_pipeline(&ComputePipelineDescriptor {
            label: None,
            layout: None,
            module: &module,
            entry_point: Some("advance"),
            compilation_options: Default::default(),
            cache: None,
        });
        let input = bindings(
            &device,
            compute.get_bind_group_layout(0),
            &[
                (0, viewport.as_entire_binding()),
                (13, icon.as_entire_binding()),
                (14, orbit_uniform.as_entire_binding()),
                (1, seeds.as_entire_binding()),
                (2, bodies.as_entire_binding()),
                (3, rows.as_entire_binding()),
                (9, goals.as_entire_binding()),
                (12, raster.look.as_entire_binding()),
            ],
        );
        let arrive = device.create_compute_pipeline(&ComputePipelineDescriptor {
            label: Some("helix arrival"),
            layout: None,
            module: &module,
            entry_point: Some("arrive"),
            compilation_options: Default::default(),
            cache: None,
        });
        let arrival_group = bindings(
            &device,
            arrive.get_bind_group_layout(0),
            &[
                (13, icon.as_entire_binding()),
                (4, rows.as_entire_binding()),
                (9, goals.as_entire_binding()),
                (11, braid.as_entire_binding()),
            ],
        );
        #[cfg(feature = "player")]
        let labels = demo.then(|| {
            let end = data.len();
            let data =
                miniz_oxide::inflate::decompress_to_vec_zlib(include_bytes!("../world.z")).unwrap();
            let ink = storage(&data[end..end + 320], BufferUsages::STORAGE);
            let atlas = texture(
                &device,
                512,
                4800,
                OUTPUT,
                TextureUsages::TEXTURE_BINDING | TextureUsages::COPY_DST,
            );
            queue.write_texture(
                atlas.as_image_copy(),
                &data[end + 320..],
                TexelCopyBufferLayout {
                    bytes_per_row: Some(2048),
                    ..Default::default()
                },
                atlas.size(),
            );
            let sampler = device.create_sampler(&SamplerDescriptor {
                min_filter: FilterMode::Linear,
                mag_filter: FilterMode::Linear,
                ..Default::default()
            });
            let pipeline = |v, f, fmt, blend| pipeline(&device, &module, v, f, fmt, blend);
            let labels = pipeline(
                "lettering",
                "label",
                OUTPUT,
                Some(BlendState::PREMULTIPLIED_ALPHA_BLENDING),
            );
            let label_group = bindings(
                &device,
                labels.get_bind_group_layout(0),
                &[
                    (0, viewport.as_entire_binding()),
                    (13, icon.as_entire_binding()),
                    (14, orbit_uniform.as_entire_binding()),
                    (2, bodies.as_entire_binding()),
                    (
                        5,
                        BindingResource::TextureView(&atlas.create_view(&Default::default())),
                    ),
                    (6, BindingResource::Sampler(&sampler)),
                    (8, ink.as_entire_binding()),
                ],
            );
            Pass(labels, label_group)
        });
        let devs_loop_style = presence.pack.look[49][3];
        Self {
            device,
            queue,
            config,
            time,
            rest_y: 0.,
            loop_scale: 1.,
            form_y: 0.,
            last_rest_y: 0.,
            carry: [0.; 2],
            drift: 0.,
            peak: 0.,
            still: u32::MAX,
            throws: Vec::new(),
            viewport,
            icon,
            orbit_uniform,
            effects,
            active_effects: [None; 4],
            next_effect: 0,
            reduced_motion: false,
            scene_mode: 0,
            tether: [0.; 2],
            bodies,
            rows,
            count,
            presence,
            layer,
            goals,
            braid,
            raster,
            atlas,
            arrival: (arrive, arrival_group),
            filming: false,
            compute,
            input,
            fold: (fold, fold_group),
            seeds,
            templates,
            planets,
            devs_loop_style,
            koi: crate::koi::KoiPond::new(),
            #[cfg(feature = "player")]
            labels,
        }
    }

    pub(crate) fn prepare_roster(&self, values: &[orbit::ThreadSpec]) -> orbit::Orbit {
        self.time
            .orbit
            .roster(values, &self.planets, self.time.open() > 0.)
    }

    pub(crate) fn roster(&mut self, mut next: orbit::Orbit) {
        let old = &self.time.orbit;
        let remap = |i: usize| next.index(old.id(i));
        self.throws.retain(|(id, _, _)| next.index(id).is_some());
        self.time.hover = self.time.hover.and_then(remap);
        let grains = next.grains(&self.templates);
        self.count = grains.len() as u32;
        self.queue.write_buffer(&self.seeds, 0, cast_slice(&grains));
        self.atlas.retain(&next);
        self.time.orbit = next;
        let specs = self.time.orbit.koi_specs();
        let bounds = self.time.orbit.pond_bounds(f64::from(self.rest_y));
        self.koi.sync_roster(&specs, bounds);
    }

    pub(crate) fn pack(&mut self, mut pack: Pack) {
        let is_koi = pack.is_koi();
        pack.look[49][3] = if is_koi {
            8.
        } else {
            self.devs_loop_style
        };
        self.queue
            .write_buffer(&self.raster.look, 0, cast_slice(&pack.look));
        self.presence.pack = pack;
        self.time.koi_continuous = is_koi;
        if is_koi {
            if self.time.orbit.crescent != self.time.want_crescent {
                self.time.orbit.set_crescent(self.time.want_crescent);
            }
            let specs = self.time.orbit.koi_specs();
            let bounds = self.time.orbit.pond_bounds(f64::from(self.rest_y));
            self.koi.sync_roster(&specs, bounds);
        }
    }

    pub(crate) fn loop_style(&mut self, name: &str) -> Option<()> {
        let style = crate::pack::loop_style(name)?;
        self.devs_loop_style = style;
        if !self.presence.pack.is_koi() {
            self.presence.pack.look[49][3] = style;
            let look = self.presence.pack.look;
            self.queue.write_buffer(&self.raster.look, 0, cast_slice(&look));
        }
        Some(())
    }

    #[cfg(feature = "player")]
    pub fn event(&mut self, command: &str) {
        let tick = self.time.tick + 1;
        let (key, value) = command.split_once(' ').unwrap_or((command, ""));
        let index = value.parse::<usize>().ok();
        let planet = index
            .filter(|&i| i < self.time.orbit.len())
            .or(self.time.hover)
            .unwrap_or(2);
        let p = &mut self.presence;
        match key {
            "light" | "dark" => p.light = key == "light",
            "loop_style" => _ = self.loop_style(value),
            "gold" | "family" => self.time.family = key == "family",
            "orrery" => self.time.opened = true,
            "rest" => {
                self.time.opened = false;
                p.select("rest", tick);
            }
            "hover" => self.time.hover = index.filter(|&i| i < self.time.orbit.len()),
            "mic" => {
                if let Ok(v) = value.parse::<f32>() {
                    if v.is_finite() && v >= 0. {
                        self.time.mic(v)
                    }
                }
            }
            "level" => {
                if let Ok(v) = value.parse::<f32>() {
                    if v.is_finite() {
                        self.time.level(v)
                    }
                }
            }
            "send" => self.send(planet),
            "carry" => {
                if let Some((x, y)) = value.split_once(' ') {
                    if let (Ok(x), Ok(y)) = (x.parse::<f32>(), y.parse::<f32>()) {
                        if x.is_finite() && y.is_finite() {
                            self.carry(x, y)
                        }
                    }
                }
            }
            "bang" | "return" => self.planet_event(key, planet),
            "diagram" => {
                let diagram = if value.is_empty() {
                    diagram::Diagram::new()
                } else {
                    let Ok(bytes) = std::fs::read(value) else {
                        eprintln!("Cannot read diagram");
                        return;
                    };
                    diagram::Diagram::load(&bytes)
                };
                self.diagram(diagram);
            }
            "step" => {
                if let Some(i) = index {
                    p.diagram.step(i, p.age(tick))
                }
            }
            "clear" => {
                p.diagram.end(p.age(tick));
                p.close = Some(tick);
            }
            "frame" => {
                if let Some((w, h)) = value.split_once('x') {
                    if let (Ok(w), Ok(h)) = (w.parse::<f32>(), h.parse::<f32>()) {
                        if (48.0..=736.).contains(&w) && (48.0..=240.).contains(&h) {
                            p.card = [w, h];
                        }
                    }
                }
                p.select("frame", tick)
            }
            _ => p.select(command, tick),
        }
    }

    pub(crate) fn planet_event(&mut self, key: &str, planet: usize) {
        if planet >= self.time.orbit.len() {
            return;
        }
        let tick = self.time.tick + 1;
        let is_koi = self.presence.pack.is_koi();
        let target_id = match self.time.orbit.id(planet) {
            orbit::PlanetId::Thread(s) => s.clone(),
            orbit::PlanetId::Legacy(n) => n.to_string(),
        };
        let bounds = self.time.orbit.pond_bounds(f64::from(self.rest_y));
        let p = &mut self.presence;
        match key {
            "bang" => {
                self.time.opened = true;
                if is_koi {
                    self.koi.trigger_launch(target_id, bounds);
                    return;
                }
                p.select("genesis", tick);
                let remaining = (crate::genesis::BIRTH - p.age(tick)).max(0.);
                self.time.orbit.event(
                    planet,
                    -remaining - crate::DT,
                    -1.,
                    0.,
                );
            }
            "return" => {
                if is_koi {
                    self.koi.trigger_complete(&target_id);
                }
                let b = self.time.orbit.bodies()[planet];
                let angle = |j| std::f32::consts::TAU * j as f32 / 96.;
                let nearest = (0..96)
                    .min_by_key(|&j| {
                        let (s, c) = angle(j).sin_cos();
                        let x = 60. * self.loop_scale * s - b[0];
                        let y = 52. * self.loop_scale * s * c - (b[1] - self.rest_y);
                        (x * x + y * y).to_bits()
                    })
                    .unwrap();
                self.time.orbit.event(planet, 2., 0., angle(nearest));
            }
            "report" => self.report(planet),
            _ => self.send(planet),
        }
    }
    pub(crate) fn diagram(&mut self, mut diagram: diagram::Diagram) {
        self.layer = diagram::Layer::new(&self.device, &mut diagram);
        self.presence.diagram = diagram;
        self.presence.select("diagram", self.time.tick + 1);
    }

    pub fn send(&mut self, target: usize) {
        if self.time.open() == 1. && target < self.time.orbit.len() {
            if self.presence.pack.is_koi() {
                let target_id = match self.time.orbit.id(target) {
                    orbit::PlanetId::Thread(s) => s.clone(),
                    orbit::PlanetId::Legacy(n) => n.to_string(),
                };
                let bounds = self.time.orbit.pond_bounds(f64::from(self.rest_y));
                self.koi.trigger_send(target_id, bounds);
                return;
            }
            if self
                .throws
                .last()
                .is_none_or(|&(_, tick, inbound)| tick != self.time.tick || inbound)
            {
                self.throws
                    .push((self.time.orbit.id(target).clone(), self.time.tick, false));
            }
        }
    }

    pub fn report(&mut self, target: usize) {
        if self.time.open() > 0.05 && target < self.time.orbit.len() {
            if self.presence.pack.is_koi() {
                let target_id = match self.time.orbit.id(target) {
                    orbit::PlanetId::Thread(s) => s.clone(),
                    orbit::PlanetId::Legacy(n) => n.to_string(),
                };
                let bounds = self.time.orbit.pond_bounds(f64::from(self.rest_y));
                self.koi.trigger_report(target_id, bounds);
                return;
            }
            let target_id = self.time.orbit.id(target);
            let dup = self
                .throws
                .iter()
                .rev()
                .take(4)
                .any(|(id, tick, inbound)| *inbound && id == target_id && self.time.tick - tick < 12);
            if !dup {
                self.throws.push((target_id.clone(), self.time.tick, true));
            }
        }
    }

    #[cfg(feature = "player")]
    pub fn draw(
        &mut self,
        out: &TextureView,
        scale: f32,
        steps: u32,
        timing: Option<(&QuerySet, u32)>,
    ) {
        self.render(Some(out), scale, steps, timing, None, None)
    }
    /// The host window moved by (x, y) logical px. The grains keep their place on screen and catch up.
    pub(crate) fn carry(&mut self, x: f32, y: f32) {
        self.carry[0] += x;
        self.carry[1] += y;
        self.still = 0;
    }

    /// The carry uniform for this tick: the shift the grains feel as the window moves, then their swirl and their
    /// gather. Gather rises as the window slows, holds 0.4 s once it stops so the form settles, then fades out.
    fn carry_step(&mut self, steps: u32, drawn: bool) -> [f32; 4] {
        if self.still == u32::MAX {
            return [0.; 4];
        }
        if steps == 0 {
            return [0., 0., 0., 1.]; // A redraw with no step moves nothing, and the grains stay round dots.
        }
        // The shift needs this frame's drawn area, so a missed tick leaves it for the drawn one.
        let shift = if drawn {
            std::mem::take(&mut self.carry)
        } else {
            [0.; 2]
        };
        let speed = shift[0].hypot(shift[1]) / crate::DT;
        self.drift += (speed - self.drift) * 0.3;
        self.peak = self.peak.max(self.drift);
        self.still = if speed > 0. { 0 } else { self.still + 1 };
        let gather = if self.still < 24 {
            1. - self.drift / self.peak.max(1.)
        } else {
            1. - (self.still - 24) as f32 / 18.
        };
        if self.still >= 24 && gather <= 0. {
            (self.drift, self.peak, self.still) = (0., 0., u32::MAX);
            return [0.; 4];
        }
        let swirl = (self.drift / 900.).min(1.) * (1. - gather);
        [-shift[0], -shift[1], swirl, gather.max(0.)]
    }

    pub(crate) fn start_effect(&mut self, kind: Effect) {
        self.active_effects[self.next_effect] = Some((kind, self.time.tick));
        self.next_effect = (self.next_effect + 1) % self.active_effects.len();
    }

    pub(crate) fn effects_uniform(&self) -> EffectsUniform {
        if self.presence.name == "render" {
            return EffectsUniform::zeroed();
        }
        let slots = self.active_effects.map(|active| match active {
            Some((kind, start)) if self.time.tick - start < 24 => EffectSlot {
                kind: kind as u32,
                progress: (self.time.tick - start) as f32 / 24.,
                origin_xy: [
                    0.,
                    if self.presence.name == "loop" {
                        self.rest_y
                    } else {
                        self.form_y
                    },
                ],
                params: [112., 15., 1.15, 0.40],
            },
            _ => EffectSlot::zeroed(),
        });
        EffectsUniform { slots }
    }

    pub(crate) fn render(
        &mut self,
        out: Option<&TextureView>,
        scale: f32,
        steps: u32,
        timing: Option<(&QuerySet, u32)>,
        origin: Option<[f32; 2]>,
        offscreen: Option<([u32; 2], Option<&Buffer>)>,
    ) {
        if steps > 0 {
            if self
                .presence
                .close
                .is_some_and(|at| self.time.tick >= at + 24)
            {
                self.presence.select("loop", self.time.tick);
            }
            self.presence.update(&self.time);
            self.presence.form_y = self.form_y;
        }
        let carry = self.carry_step(steps, out.is_some());
        let is_koi = self.presence.pack.is_koi();
        let show_diagram = self.presence.name == "render";
        let busy = self.time.open() > 0. && !show_diagram;
        let wide = busy
            || self.presence.wide()
            || self.still != u32::MAX
            || (is_koi && self.koi.has_flight());
        let active = self.presence.active() || is_koi;
        let align = |n: f32| ((n * scale).ceil() as u32).next_multiple_of(4);
        let (width, height, cy) = if wide {
            (align(768.), align(448.), 128.)
        } else if active {
            (align(256.), align(192.), 96.)
        } else {
            (align(192.), align(112.), 56.)
        };
        let (width, height) = match (offscreen, origin, out) {
            (Some(([w, h], _)), _, _) => (w, h),
            (_, Some(_), Some(view)) => (view.texture().width(), view.texture().height()),
            _ => (width, height),
        };
        let center = origin.unwrap_or([(width / 2) as f32, (cy * scale).round()]);
        let elapsed = self.time.tick as f64 / 60.;
        self.throws
            .retain(|&(_, tick, _)| self.time.tick - tick < 255 && busy);
        let mut label_count = 0;
        let mut count;
        let wave_age;
        if is_koi {
            wave_age = None;
            if steps > 0 {
                // Keep the agent pond anchored steadily to rest_y so hero form_y shifts never jolt swimmers.
                let bounds = self.time.orbit.pond_bounds(f64::from(self.rest_y));
                let hover_id = self.time.hover.and_then(|i| match self.time.orbit.id(i) {
                    orbit::PlanetId::Thread(s) => Some(s.as_str()),
                    orbit::PlanetId::Legacy(_) => None,
                });
                let show_agents =
                    busy && self.scene_mode != crate::engine::SceneMode::Panel as u32;
                let passthrough = if matches!(self.presence.name, "frame" | "render") {
                    &self.presence.goals[..self.presence.count]
                } else {
                    &[][..]
                };
                let rows = self.koi.step(
                    self.presence.name,
                    self.presence.is_quiet(),
                    self.reduced_motion,
                    self.time.raw_level(),
                    self.presence.voice_level().max(self.time.live_mic_level()),
                    self.rest_y,
                    self.presence.form_y,
                    carry,
                    self.tether,
                    passthrough,
                    bounds,
                    show_agents,
                    self.time.open(),
                    self.time.closing,
                    hover_id,
                    self.time.family,
                );
                count = rows.len() as u32;
                self.queue.write_buffer(&self.rows, 0, cast_slice(rows));
                self.presence.mode[3] = self.koi.error_strength();
            } else {
                count = self.koi.last_count();
            }
            if out.is_some()
                && busy
                && self.scene_mode != crate::engine::SceneMode::Panel as u32
            {
                label_count = self.atlas.prepare_koi(&self.queue, self.koi.placements());
            }
        } else {
            let p = &self.presence;
            count = p.count as u32;
            if p.mode[1] > 0. {
                self.queue
                    .write_buffer(&self.goals, (MAX_GRAINS * 32) as u64, cast_slice(&p.gates));
                self.queue
                    .write_buffer(&self.goals, 0, cast_slice(&p.goals[..p.count]));
            }
            if p.mode[2] == 2. || !p.strands.is_empty() && p.name != "helix" {
                self.queue.write_buffer(
                    &self.goals,
                    (MAX_GRAINS * 16) as u64,
                    cast_slice(&p.held[..640]),
                );
            }
            if !p.strands.is_empty() {
                self.queue
                    .write_buffer(&self.braid, 0, cast_slice(&p.strands));
            }
            wave_age = p.wave(self.time.tick);
            if busy {
                let mut bodies = self.time.orbit.bodies();
                if out.is_some() && self.scene_mode != crate::engine::SceneMode::Panel as u32 {
                    let fold_y = if p.name == "loop" {
                        self.rest_y
                    } else {
                        p.form_y
                    };
                    label_count = self.atlas.prepare(&self.queue, &self.time, &bodies, fold_y);
                }
                let wave_grains = if wave_age.is_some() { WAVE } else { 0 };
                count = self.count + wave_grains;
                bodies[orbit::SYSTEMS - 2][4..7].copy_from_slice(&[
                    p.extra,
                    self.count as f32,
                    wave_grains as f32,
                ]);
                for (id, tick, inbound) in &self.throws {
                    let Some(target) = self.time.orbit.index(id) else {
                        continue;
                    };
                    let age = (self.time.tick - tick) as f32 / 60.;
                    if age < 0.75 {
                        let mut send = [0.; 12];
                        send[0] = target as f32;
                        send[1] = age;
                        send[2] = if *inbound { 1.0 } else { 0.0 };
                        bodies.push(send);
                        count += 72;
                        if *inbound && age < 0.32 {
                            // Subtle departure glow on the reporting planet while the inbound comet launches.
                            let u = (age / 0.10).min(1.);
                            let pulse = 1. + 0.55 * u * u * (3. - 2. * u) * (-age / 0.22).exp();
                            bodies[target][3] *= pulse;
                        }
                        continue;
                    }
                    if *inbound {
                        continue;
                    }
                    let t = age - 0.75;
                    let x = (t / 0.12).min(1.);
                    let lift =
                        (1. + 1.2 * x * x * (3. - 2. * x) * (-t / 0.7).exp()).powf(2.2);
                    let first = orbit::PLANETS + orbit::MOONS * target;
                    for i in std::iter::once(target).chain(first..first + orbit::MOONS) {
                        bodies[i][3] *= lift;
                    }
                }
                self.queue
                    .write_buffer(&self.bodies, 0, cast_slice(&bodies));
            } else {
                self.queue.write_buffer(
                    &self.bodies,
                    ((orbit::SYSTEMS - 2) * 48 + 16) as u64,
                    cast_slice(&[p.extra]),
                );
            }
        }
        let p = &self.presence;
        let fit = self.time.orbit.fit();
        let crop = (out.is_some() && steps <= 1).then(|| self.raster.resize(width, height));
        let backing = crop.map_or([width as f32, height as f32], |c| {
            [c.width as f32, c.height as f32]
        });
        let viewport = ViewportUniform {
            backing,
            scale,
            elapsed: elapsed as f32,
            rect: [0., 0., width as f32, height as f32],
            uv_bounds: [
                width as f32 / backing[0],
                height as f32 / backing[1],
                0.,
                0.,
            ],
            origin: center.map(|v| v / scale),
            theme: p.light as u8 as f32,
            reduced_motion: self.reduced_motion as u32,
            dust_time: ((elapsed + 6.) % (40. * std::f64::consts::PI)) as f32,
            count,
            step: steps.min(1),
            version: 3,
        };
        let icon = PresenceUniform {
            style: p.style,
            mode: p.mode,
            motion: p.motion,
            spring: p.spring,
            kick: p.kick,
            carry,
            anchor: [
                0.,
                if p.name == "loop" {
                    self.rest_y
                } else {
                    p.form_y
                },
            ],
            tether: self.tether,
            rest_y: self.rest_y,
            form_y: p.form_y,
            loop_scale: self.loop_scale,
            envelope: self.time.envelope,
            shift_y: self.rest_y - self.last_rest_y,
            held_y: p.held_y,
            voice_mode: if p.strands.is_empty() {
                voiced(p.name) as u8 as f32
            } else if p.name == "helix" {
                2.
            } else {
                3. + voiced(p.name) as u8 as f32
            },
            active_count: p.count as u32,
            carry_velocity: [-carry[0] / crate::DT, -carry[1] / crate::DT],
            scene_mode: self.scene_mode,
            version: 3,
        };
        let o = &self.time.orbit;
        let [rx, ry] = o.curve();
        let orbit = OrbitUniform {
            center: [fit.x as f32, o.y + (fit.y + fit.cy) as f32],
            radii: [rx as f32, ry as f32],
            arc_start: (fit.arc - fit.span / 2.) as f32,
            arc_span: fit.span as f32,
            open: self.time.open(),
            closing: self.time.closing as u8 as f32,
            fit_origin: [fit.x as f32, o.y + fit.y as f32],
            sign: fit.sign as f32,
            scale: fit.scale as f32,
            peek: fit.peek as f32,
            crescent: if !o.crescent {
                0.
            } else if self.time.opened && self.time.want_crescent {
                1.
            } else {
                2.
            },
            trace_phase: o.trace_phase(),
            wave_age: wave_age.unwrap_or(-1.),
            hover_slot: self.time.hover.map_or(-1, |i| i as i32),
            family: self.time.family as u8 as f32,
            planet_count: o.len() as u32,
            version: 3,
        };
        self.last_rest_y = self.rest_y;
        self.queue
            .write_buffer(&self.viewport, 0, bytes_of(&viewport));
        self.queue.write_buffer(&self.icon, 0, bytes_of(&icon));
        self.queue
            .write_buffer(&self.orbit_uniform, 0, bytes_of(&orbit));
        if out.is_some() {
            self.queue
                .write_buffer(&self.effects, 0, bytes_of(&self.effects_uniform()));
        }
        let mut encoder = self.device.create_command_encoder(&Default::default());
        if !is_koi {
            let mut pass = encoder.begin_compute_pass(&ComputePassDescriptor {
                label: None,
                timestamp_writes: timing.map(|(query_set, index)| ComputePassTimestampWrites {
                    query_set,
                    beginning_of_pass_write_index: Some(index),
                    end_of_pass_write_index: None,
                }),
            });
            if !p.strands.is_empty() {
                pass.set_pipeline(&self.arrival.0);
                pass.set_bind_group(0, &self.arrival.1, &[]);
                pass.dispatch_workgroups(1, 1, 1);
            }
            pass.set_pipeline(&self.compute);
            pass.set_bind_group(0, &self.input, &[]);
            pass.dispatch_workgroups(count.div_ceil(64), 1, 1);
            if busy && self.time.closing && self.time.orbit.len() > 0 {
                pass.set_pipeline(&self.fold.0);
                pass.set_bind_group(0, &self.fold.1, &[]);
                pass.dispatch_workgroups(self.time.orbit.len() as u32, 1, 1);
            }
        }
        if steps > 1 || out.is_none() {
            // Missed ticks still advance the springs. Only the newest tick needs pixels.
            self.queue.submit([encoder.finish()]);
            return;
        }
        let out = out.unwrap();
        let c = self.raster.active();
        for i in (if p.light { 4 } else { 0 })..5 {
            let clear = if self.filming && i == 4 {
                let [r, g, b] = if p.light {
                    [249., 247., 241.]
                } else {
                    [11., 11., 18.]
                };
                Color {
                    r: r / 255.,
                    g: g / 255.,
                    b: b / 255.,
                    a: 1.,
                }
            } else {
                Color::TRANSPARENT
            };
            let view = if i == 4 { out } else { &c.views[i] };
            let mut pass = encoder.begin_render_pass(&RenderPassDescriptor {
                label: None,
                color_attachments: &[Some(RenderPassColorAttachment {
                    view,
                    depth_slice: None,
                    resolve_target: None,
                    ops: Operations {
                        load: LoadOp::Clear(clear),
                        store: StoreOp::Store,
                    },
                })],
                timestamp_writes: timing.filter(|_| i == 4).map(|(query_set, index)| {
                    RenderPassTimestampWrites {
                        query_set,
                        beginning_of_pass_write_index: None,
                        end_of_pass_write_index: Some(index + 1),
                    }
                }),
                ..Default::default()
            });
            if i == 4 && origin.is_none() {
                let sz = out.texture().size();
                let x = sz.width.saturating_sub(width) / 2;
                // Anchor the form at one physical pixel when its crop changes.
                let center = if self.filming {
                    510.
                } else if self.config.is_some() {
                    128. * scale
                } else {
                    cy * scale
                };
                let y = (center.round() - (cy * scale).round()).max(0.);
                pass.set_viewport(x as f32, y, width as f32, height as f32, 0., 1.);
            } else {
                let d = [1, 2, 4, 2, 1][i];
                let (w, h) = (width.div_ceil(d), height.div_ceil(d));
                pass.set_viewport(0., 0., w as f32, h as f32, 0., 1.);
                pass.set_scissor_rect(0, 0, w, h);
            }
            if i == 0 || p.light {
                if p.light {
                    pass.set_pipeline(&self.raster.paper.0);
                    pass.set_bind_group(0, &self.raster.paper.1, &[]);
                    pass.draw(0..4, 0..count);
                }
                if !p.strands.is_empty() {
                    let Pass(pipe, group) = &self.raster.ribbons[p.light as usize];
                    pass.set_pipeline(pipe);
                    pass.set_bind_group(0, group, &[]);
                    pass.draw(0..128, 0..2);
                }
                let Pass(pipe, group) = if p.light {
                    &self.raster.paper
                } else {
                    &self.raster.dust
                };
                pass.set_pipeline(pipe);
                pass.set_bind_group(0, group, &[]);
                pass.draw(
                    0..4,
                    if p.light {
                        count..2 * count
                    } else if is_koi {
                        0..2 * count
                    } else {
                        0..count + p.count as u32
                    },
                );
            } else {
                pass.set_pipeline(&self.raster.glow[i - 1]);
                pass.set_bind_group(0, &c.bindings[i - 1], &[]);
                pass.draw(0..4, 0..1);
            }
            #[cfg(feature = "player")]
            if i == 4
                && busy
                && let Some(labels) = &self.labels
            {
                pass.set_pipeline(&labels.0);
                pass.set_bind_group(0, &labels.1, &[]);
                pass.draw(0..4, 0..10);
            }
            if i == 4 && label_count > 0 {
                self.atlas.draw(&mut pass, label_count);
            }
            if i == 4 && show_diagram {
                self.layer.draw(
                    &mut pass,
                    &self.queue,
                    &p.diagram,
                    p.age(self.time.tick),
                    [width as f32, height as f32, scale, 0.],
                    center,
                    p.light,
                );
            }
        }
        if let Some((_, Some(buffer))) = offscreen {
            encoder.copy_texture_to_buffer(
                out.texture().as_image_copy(),
                TexelCopyBufferInfo {
                    buffer,
                    layout: TexelCopyBufferLayout {
                        bytes_per_row: Some(
                            (width * 4).next_multiple_of(COPY_BYTES_PER_ROW_ALIGNMENT),
                        ),
                        ..Default::default()
                    },
                },
                Extent3d {
                    width,
                    height,
                    depth_or_array_layers: 1,
                },
            );
        }
        self.queue.submit([encoder.finish()]);
    }
}
