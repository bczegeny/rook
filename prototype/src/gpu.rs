use bytemuck::cast_slice;
use rook_particles::Timeline;
use wgpu::{util::DeviceExt, *};

use crate::{
    diagram,
    presence::{MAX_GRAINS, Presence, voiced},
};
pub const SHADER: &str = concat!(
    include_str!("motion.wgsl"),
    include_str!("bang.wgsl"),
    include_str!("strand.wgsl"),
    include_str!("dust.wgsl"),
    include_str!("glow.wgsl")
);
const HDR: TextureFormat = TextureFormat::Rgba16Float;
pub const OUTPUT: TextureFormat = TextureFormat::Bgra8Unorm;
const LOOP: u32 = 640;
// A send lasts 45 ticks. A new click can arrive on every tick.
const SENDS: usize = 45;
const WAVE: u32 = 480;

pub struct Engine {
    pub device: Device,
    pub queue: Queue,
    pub config: Option<SurfaceConfiguration>,
    pub time: Timeline,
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
    ribbons: [Pass; 2],
    paper: Pass,
    layer: diagram::Layer,
    compute: ComputePipeline,
    input: BindGroup,
    dust: Pass,
    labels: Pass,
    glow: [RenderPipeline; 4],
    sampler: Sampler,
    crop: Option<Crop>,
}

struct Pass(RenderPipeline, BindGroup);
struct Crop {
    width: u32,
    height: u32,
    views: [TextureView; 4],
    bindings: [BindGroup; 4],
}

fn bindings(
    device: &Device,
    layout: BindGroupLayout,
    resources: &[(u32, BindingResource)],
) -> BindGroup {
    let entries = resources
        .iter()
        .map(|(binding, r)| BindGroupEntry {
            binding: *binding,
            resource: r.clone(),
        })
        .collect::<Vec<_>>();
    device.create_bind_group(&BindGroupDescriptor {
        label: None,
        layout: &layout,
        entries: &entries,
    })
}

pub fn texture(
    device: &Device,
    w: u32,
    h: u32,
    format: TextureFormat,
    usage: TextureUsages,
) -> Texture {
    device.create_texture(&TextureDescriptor {
        label: None,
        size: Extent3d {
            width: w,
            height: h,
            depth_or_array_layers: 1,
        },
        mip_level_count: 1,
        sample_count: 1,
        dimension: TextureDimension::D2,
        texture_binding_view_dimension: None,
        format,
        usage,
        view_formats: &[],
    })
}

pub fn instance() -> Instance {
    let mut desc = InstanceDescriptor::new_without_display_handle();
    desc.backends = if cfg!(target_os = "macos") {
        Backends::METAL
    } else {
        Backends::VULKAN
    };
    Instance::new(desc)
}

impl Engine {
    pub fn new(
        instance: &Instance,
        surface: Option<(&Surface, u32, u32)>,
        opened: bool,
        family: bool,
    ) -> Self {
        let adapter = pollster::block_on(instance.request_adapter(&RequestAdapterOptions {
            compatible_surface: surface.map(|v| v.0),
            ..Default::default()
        }))
        .expect("No compatible GPU");
        let info = adapter.get_info();
        eprintln!("{:?} {}", info.backend, info.name);
        let features = adapter.features() & Features::TIMESTAMP_QUERY;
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
            miniz_oxide::inflate::decompress_to_vec_zlib(include_bytes!("../world.z")).unwrap();
        let style = cast_slice::<_, f32>(&data[..16]).try_into().unwrap();
        let time = Timeline::new(cast_slice(&data[16..496]).to_vec(), opened, family);
        let count = LOOP + f32::from_le_bytes(data[496..500].try_into().unwrap()) as u32;
        let end = 512 + count as usize * 64;
        let storage = |bytes: &[u8], usage| {
            device.create_buffer_init(&util::BufferInitDescriptor {
                label: None,
                contents: bytes,
                usage,
            })
        };
        let seeds = storage(&data[512..end], BufferUsages::STORAGE);
        let mut initial =
            vec![[0f32; 12]; MAX_GRAINS.max(count as usize + 72 * SENDS + WAVE as usize)];
        for (row, s) in initial
            .iter_mut()
            .zip(cast_slice::<_, [f32; 16]>(&data[512..end]))
            .take(640)
        {
            *row = [
                s[12], s[13], s[5], 0., s[14], s[15], 0., s[6], s[7], s[8], s[9], 0.,
            ];
        }
        let rows = storage(
            cast_slice(&initial),
            BufferUsages::STORAGE | BufferUsages::COPY_SRC,
        );
        let uniforms = storage(&[0; 160], BufferUsages::UNIFORM | BufferUsages::COPY_DST);
        let bodies = storage(
            &[0; (30 + SENDS) * 48],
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
        let module = device.create_shader_module(ShaderModuleDescriptor {
            label: Some("Rook"),
            source: ShaderSource::Wgsl(SHADER.into()),
        });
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
        let pipeline = |vert, frag, format, blend| {
            device.create_render_pipeline(&RenderPipelineDescriptor {
                label: Some(frag),
                layout: None,
                vertex: VertexState {
                    module: &module,
                    entry_point: Some(vert),
                    buffers: &[],
                    compilation_options: Default::default(),
                },
                primitive: PrimitiveState {
                    topology: PrimitiveTopology::TriangleStrip,
                    ..Default::default()
                },
                depth_stencil: None,
                multisample: Default::default(),
                fragment: Some(FragmentState {
                    module: &module,
                    entry_point: Some(frag),
                    compilation_options: Default::default(),
                    targets: &[Some(ColorTargetState {
                        format,
                        blend,
                        write_mask: ColorWrites::ALL,
                    })],
                }),
                multiview_mask: None,
                cache: None,
            })
        };
        let add = BlendComponent {
            src_factor: BlendFactor::One,
            dst_factor: BlendFactor::One,
            operation: BlendOperation::Add,
        };
        let dust = pipeline(
            "dust",
            "grain",
            HDR,
            Some(BlendState {
                color: add,
                alpha: add,
            }),
        );
        let dust_group = bindings(
            &device,
            dust.get_bind_group_layout(0),
            &[
                (0, uniforms.as_entire_binding()),
                (4, rows.as_entire_binding()),
            ],
        );
        let over = Some(BlendState::PREMULTIPLIED_ALPHA_BLENDING);
        let ink_pipeline = pipeline("paper", "ink", OUTPUT, over);
        let ink_group = bindings(
            &device,
            ink_pipeline.get_bind_group_layout(0),
            &[
                (0, uniforms.as_entire_binding()),
                (4, rows.as_entire_binding()),
            ],
        );
        let ribbons = [
            (
                HDR,
                Some(BlendState {
                    color: add,
                    alpha: add,
                }),
            ),
            (OUTPUT, over),
        ]
        .map(|(format, blend)| {
            let line = pipeline("strand", "ribbon", format, blend);
            let group = bindings(
                &device,
                line.get_bind_group_layout(0),
                &[
                    (0, uniforms.as_entire_binding()),
                    (10, braid.as_entire_binding()),
                ],
            );
            Pass(line, group)
        });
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
        let down = pipeline("screen", "down", HDR, None);
        let glow = [
            down.clone(),
            down,
            pipeline("screen", "up", HDR, None),
            pipeline("screen", "resolve", OUTPUT, over),
        ];
        Self {
            device,
            queue,
            config,
            time,
            throws: Vec::new(),
            uniforms,
            bodies,
            rows,
            count,
            presence,
            layer,
            goals,
            braid,
            ribbons,
            arrival: (arrive, arrival_group),
            paper: Pass(ink_pipeline, ink_group),
            filming: false,
            compute,
            input,
            dust: Pass(dust, dust_group),
            labels: Pass(labels, label_group),
            glow,
            sampler,
            crop: None,
        }
    }

    fn resize(&mut self, width: u32, height: u32) {
        if self
            .crop
            .as_ref()
            .is_some_and(|c| (c.width, c.height) == (width, height))
        {
            return;
        }
        let views = [1, 2, 4, 2].map(|d| {
            texture(
                &self.device,
                width / d,
                height / d,
                HDR,
                TextureUsages::RENDER_ATTACHMENT | TextureUsages::TEXTURE_BINDING,
            )
            .create_view(&Default::default())
        });
        let bindings = std::array::from_fn(|i| {
            let mut resources = vec![
                (5, BindingResource::TextureView(&views[[0, 1, 2, 0][i]])),
                (6, BindingResource::Sampler(&self.sampler)),
            ];
            if i < 2 {
                resources.push((0, self.uniforms.as_entire_binding()));
            } else {
                resources.push((
                    7,
                    BindingResource::TextureView(&views[if i == 2 { 1 } else { 3 }]),
                ));
            }
            bindings(
                &self.device,
                self.glow[i].get_bind_group_layout(0),
                &resources,
            )
        });
        self.crop = Some(Crop {
            width,
            height,
            views,
            bindings,
        });
    }

    pub fn event(&mut self, command: &str) {
        let tick = self.time.tick + 1;
        let (key, value) = command.split_once(' ').unwrap_or((command, ""));
        let index = value.parse::<usize>().ok();
        let planet = index.filter(|&i| i < 10).or(self.time.hover).unwrap_or(2);
        let p = &mut self.presence;
        match key {
            "light" | "dark" => p.light = key == "light",
            "gold" | "family" => self.time.family = key == "family",
            "orrery" => self.time.opened = true,
            "rest" => {
                self.time.opened = false;
                p.select("rest", tick);
            }
            "hover" => self.time.hover = index.filter(|&i| i < 10),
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
            "bang" => {
                self.time.opened = true;
                p.select("genesis", tick);
                p.bang = [
                    planet as f32,
                    -crate::genesis::SEND_FIRE - 0.4 - rook_particles::DT,
                    -1.,
                    0.,
                ];
            }
            "return" => {
                let b = self.time.orbit.bodies()[planet];
                let angle = |j| std::f32::consts::TAU * j as f32 / 96.;
                let nearest = (0..96)
                    .min_by_key(|&j| {
                        let (s, c) = angle(j).sin_cos();
                        ((60. * s - b[0]).powi(2) + (52. * s * c - b[1]).powi(2)).to_bits()
                    })
                    .unwrap();
                p.bang = [planet as f32, 2., 0., angle(nearest)];
            }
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
                self.layer = diagram::Layer::new(&self.device, &diagram);
                p.diagram = diagram;
                p.select("diagram", tick);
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

    pub fn send(&mut self, target: usize) {
        if self.time.open() == 1. && target < 10 {
            if self
                .throws
                .last()
                .is_none_or(|&(_, tick)| tick != self.time.tick)
            {
                self.throws.push((target, self.time.tick));
            }
        }
    }

    pub fn draw(
        &mut self,
        out: &TextureView,
        scale: f32,
        steps: u32,
        timing: Option<(&QuerySet, u32)>,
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
        }
        let show_diagram = self.presence.name == "render";
        let busy = self.time.open() > 0. && !show_diagram;
        let wide = busy || self.presence.wide();
        let active = self.presence.active();
        let align = |n: f32| ((n * scale).ceil() as u32).next_multiple_of(4);
        let (width, height, cy) = if wide {
            (align(768.), align(320.), 128.)
        } else if active {
            (align(256.), align(192.), 96.)
        } else {
            (align(192.), align(112.), 56.)
        };
        self.resize(width, height);
        let c = self.crop.as_ref().unwrap();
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
        let wave = p.bang[0] >= 0. && (-0.30..0.57).contains(&p.bang[1]);
        if busy {
            let mut bodies = self.time.orbit.bodies();
            count = self.count;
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
                for i in [target, 10 + 2 * target, 11 + 2 * target] {
                    bodies[i][3] *= lift;
                }
            }
            self.queue
                .write_buffer(&self.bodies, 0, cast_slice(&bodies));
            if wave || !self.time.closing && self.time.open() < 0.6 {
                count += WAVE;
            }
        }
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
                if wave { 2. } else { steps.min(1) as f32 },
                self.time.orbit.trace_phase(),
                self.time.family as u8 as f32,
            ],
            [
                (width / 2) as f32,
                (cy * scale).round(),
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
            p.bang,
        ];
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
        }
        if steps > 1 {
            // Missed ticks still advance the springs. Only the newest tick needs pixels.
            self.queue.submit([encoder.finish()]);
            return;
        }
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
            if i == 4 {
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
                    pass.set_pipeline(&self.paper.0);
                    pass.set_bind_group(0, &self.paper.1, &[]);
                    pass.draw(0..4, 0..count);
                }
                if !p.strands.is_empty() {
                    let Pass(pipe, group) = &self.ribbons[p.light as usize];
                    pass.set_pipeline(pipe);
                    pass.set_bind_group(0, group, &[]);
                    pass.draw(0..128, 0..2);
                }
                let Pass(pipe, group) = if p.light { &self.paper } else { &self.dust };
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
                pass.set_pipeline(&self.glow[i - 1]);
                pass.set_bind_group(0, &c.bindings[i - 1], &[]);
                pass.draw(0..4, 0..1);
            }
            if i == 4 && busy {
                pass.set_pipeline(&self.labels.0);
                pass.set_bind_group(0, &self.labels.1, &[]);
                pass.draw(0..4, 0..10);
            }
            if i == 4 && show_diagram {
                self.layer.draw(
                    &mut pass,
                    &self.queue,
                    &p.diagram,
                    p.age(self.time.tick),
                    scale,
                    p.light,
                );
            }
        }
        self.queue.submit([encoder.finish()]);
    }
}
