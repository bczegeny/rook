use crate::{
    Timeline,
    orbit::{self, Seed},
    pack::Pack,
};
use bytemuck::cast_slice;
use wgpu::{util::DeviceExt, *};

pub use crate::raster::*;
use crate::{
    diagram,
    presence::{MAX_GRAINS, Presence, voiced},
};
// A send lasts 45 ticks. A new click can arrive on every tick.
const SENDS: usize = 45;
const WAVE: u32 = 480;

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
    throws: Vec<(usize, u64)>,
    uniforms: Buffer,
    bodies: Buffer,
    pub rows: Buffer,
    count: u32,
    pub presence: Presence,
    pub filming: bool,
    goals: Buffer,
    braid: Buffer,
    arrival: (ComputePipeline, BindGroup),
    raster: Raster,
    layer: diagram::Layer,
    compute: ComputePipeline,
    input: BindGroup,
    fold: (ComputePipeline, BindGroup),
    seeds: Buffer,
    templates: Vec<Seed>,
    planets: Vec<[f32; 12]>,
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
        let (device, queue) = pollster::block_on(adapter.request_device(&DeviceDescriptor {
            required_features: features,
            ..Default::default()
        }))
        .unwrap();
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
            BufferUsages::STORAGE | BufferUsages::COPY_SRC,
        );
        let uniforms = storage(
            &[0; FRAME_BYTES],
            BufferUsages::UNIFORM | BufferUsages::COPY_DST,
        );
        let bodies = storage(
            &[0; (orbit::THROWS + SENDS) * 48],
            BufferUsages::STORAGE | BufferUsages::COPY_DST,
        );
        let presence = Presence::new(style);
        let layer = diagram::Layer::new(&device, &presence.diagram);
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
        let raster = Raster::new(&device, &module, &uniforms, &rows, &braid);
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
                (0, uniforms.as_entire_binding()),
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
                (0, uniforms.as_entire_binding()),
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
                (0, uniforms.as_entire_binding()),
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
                    (0, uniforms.as_entire_binding()),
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
            uniforms,
            bodies,
            rows,
            count,
            presence,
            layer,
            goals,
            braid,
            raster,
            arrival: (arrive, arrival_group),
            filming: false,
            compute,
            input,
            fold: (fold, fold_group),
            seeds,
            templates,
            planets,
            #[cfg(feature = "player")]
            labels,
        }
    }

    pub(crate) fn roster(&mut self, values: &[crate::json::Json]) -> Option<()> {
        let old = &self.time.orbit;
        let mut next = old.roster(values, &self.planets)?;
        let remap = |i: usize| next.index(old.id(i));
        self.throws.retain_mut(|(i, _)| {
            if let Some(n) = remap(*i) {
                *i = n;
                true
            } else {
                false
            }
        });
        self.time.hover = self.time.hover.and_then(remap);
        let grains = next.grains(&self.templates);
        self.count = grains.len() as u32;
        self.queue.write_buffer(&self.seeds, 0, cast_slice(&grains));
        self.time.orbit = next;
        Some(())
    }

    pub(crate) fn pack(&mut self, pack: Pack) {
        self.queue
            .write_buffer(&self.raster.look, 0, cast_slice(&pack.look));
        self.presence.pack = pack;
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
        let p = &mut self.presence;
        match key {
            "bang" => {
                self.time.opened = true;
                p.select("genesis", tick);
                let remaining = (crate::genesis::SEND_FIRE - p.age(tick)).max(0.);
                self.time.orbit.event(
                    planet,
                    -remaining - 0.4 - crate::DT,
                    -1.,
                    0.,
                );
            }
            "return" => {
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
            _ => self.send(planet),
        }
    }
    pub(crate) fn diagram(&mut self, diagram: diagram::Diagram) {
        self.layer = diagram::Layer::new(&self.device, &diagram);
        self.presence.diagram = diagram;
        self.presence.select("diagram", self.time.tick + 1);
    }

    pub fn send(&mut self, target: usize) {
        if self.time.open() == 1. && target < self.time.orbit.len() {
            if self
                .throws
                .last()
                .is_none_or(|&(_, tick)| tick != self.time.tick)
            {
                self.throws.push((target, self.time.tick));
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

    pub(crate) fn render(
        &mut self,
        out: Option<&TextureView>,
        scale: f32,
        steps: u32,
        timing: Option<(&QuerySet, u32)>,
        origin: Option<[f32; 2]>,
        readback: Option<&Buffer>,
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
        self.time.orbit.streams(self.time.closing);
        let show_diagram = self.presence.name == "render";
        let busy = self.time.open() > 0. && !show_diagram;
        let wide = busy || self.presence.wide() || self.still != u32::MAX;
        let active = self.presence.active();
        let align = |n: f32| ((n * scale).ceil() as u32).next_multiple_of(4);
        let (width, height, cy) = if wide {
            (align(768.), align(320.), 128.)
        } else if active {
            (align(256.), align(192.), 96.)
        } else {
            (align(192.), align(112.), 56.)
        };
        let (width, height) = match (origin, out) {
            (Some(_), Some(view)) => (view.texture().width(), view.texture().height()),
            _ => (width, height),
        };
        let center = origin.unwrap_or([(width / 2) as f32, (cy * scale).round()]);
        let elapsed = self.time.tick as f64 / 60.;
        self.throws
            .retain(|&(_, tick)| self.time.tick - tick < 255 && busy);
        let p = &self.presence;
        let mut count = p.count as u32;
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
        let wave_age = self.time.orbit.wave();
        let wave = wave_age.is_some();
        if busy {
            let mut bodies = self.time.orbit.bodies();
            count = self.count;
            bodies[orbit::SYSTEMS - 2][4..7].copy_from_slice(&[
                p.extra,
                self.count as f32,
                (wave || !self.time.orbit.crescent && !self.time.closing && self.time.open() < 1.)
                    as u8 as f32,
            ]);
            for &(target, tick) in &self.throws {
                let age = (self.time.tick - tick) as f32 / 60.;
                if age < 0.75 {
                    let mut send = [0.; 12];
                    send[0] = target as f32;
                    send[1] = age;
                    bodies.push(send);
                    count += 72;
                    continue;
                }
                let t = age - 0.75;
                let x = (t / 0.12).min(1.);
                let lift = (1. + 1.2 * x * x * (3. - 2. * x) * (-t / 0.7).exp()).powf(2.2);
                let first = orbit::PLANETS + orbit::MOONS * target;
                for i in std::iter::once(target).chain(first..first + orbit::MOONS) {
                    bodies[i][3] *= lift;
                }
            }
            self.queue
                .write_buffer(&self.bodies, 0, cast_slice(&bodies));
            if wave || !self.time.orbit.crescent && !self.time.closing && self.time.open() < 1. {
                count += WAVE;
            }
        } else {
            self.queue.write_buffer(
                &self.bodies,
                ((orbit::SYSTEMS - 2) * 48 + 16) as u64,
                cast_slice(&[p.extra]),
            );
        }
        let fit = self.time.orbit.fit();
        let frame = [
            [
                width as f32,
                height as f32,
                scale,
                ((elapsed + 6.) % (40. * std::f64::consts::PI)) as f32,
            ],
            p.style,
            [
                count as f32,
                steps.min(1) as f32,
                self.time.orbit.trace_phase(),
                self.time.family as u8 as f32,
            ],
            [
                center[0],
                center[1],
                if p.strands.is_empty() {
                    voiced(p.name) as u8 as f32
                } else if p.name == "helix" {
                    2.
                } else {
                    3. + voiced(p.name) as u8 as f32
                },
                p.count as f32,
            ],
            [
                elapsed as f32,
                self.time.open(),
                self.time.closing as u8 as f32,
                self.time.envelope,
            ],
            p.mode,
            p.motion,
            p.spring,
            p.kick,
            [
                wave_age.unwrap_or(-1.),
                self.rest_y - self.last_rest_y,
                p.held_y,
                if !self.time.orbit.crescent {
                    0.
                } else if self.time.opened && self.time.orbit.crescent == self.time.want_crescent {
                    1.
                } else {
                    2.
                },
            ],
            [
                self.rest_y,
                self.loop_scale,
                p.form_y,
                self.time.orbit.y + fit.y as f32,
            ],
            [fit.x as f32, fit.sign as f32, fit.scale as f32, fit.peek as f32],
            carry,
        ];
        self.last_rest_y = self.rest_y;
        self.queue
            .write_buffer(&self.uniforms, 0, cast_slice(&frame));
        let mut encoder = self.device.create_command_encoder(&Default::default());
        {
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
        self.raster.resize(width, height);
        let c = self.raster.crop.as_ref().unwrap();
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
        if let Some(buffer) = readback {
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
                out.texture().size(),
            );
        }
        self.queue.submit([encoder.finish()]);
    }
}
