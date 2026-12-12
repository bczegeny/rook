use bytemuck::cast_slice;
use rook_particles::Timeline;
use wgpu::{util::DeviceExt, *};

const SHADER: &str = concat!(
    include_str!("motion.wgsl"),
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
    style: [f32; 4],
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
        let mut initial = vec![[0f32; 12]; count as usize + 72 * SENDS + WAVE as usize];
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
        let uniforms = storage(&[0; 80], BufferUsages::UNIFORM | BufferUsages::COPY_DST);
        let bodies = storage(
            &[0; (30 + SENDS) * 48],
            BufferUsages::STORAGE | BufferUsages::COPY_DST,
        );
        let ink = storage(&data[end..end + 160], BufferUsages::STORAGE);
        let atlas = texture(
            &device,
            256,
            4800,
            OUTPUT,
            TextureUsages::TEXTURE_BINDING | TextureUsages::COPY_DST,
        );
        queue.write_texture(
            atlas.as_image_copy(),
            &data[end + 160..],
            TexelCopyBufferLayout {
                bytes_per_row: Some(1024),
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
            pipeline("screen", "resolve", OUTPUT, None),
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
            style,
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
        let busy = self.time.open() > 0.;
        let align = |n: f32| ((n * scale).ceil() as u32).next_multiple_of(4);
        let (width, height, cy) = if busy {
            (align(768.), align(320.), 128.)
        } else {
            (align(192.), align(112.), 56.)
        };
        self.resize(width, height);
        let c = self.crop.as_ref().unwrap();
        let elapsed = self.time.tick as f64 / 60.;
        self.throws
            .retain(|&(_, tick)| self.time.tick - tick < 255 && busy);
        let mut count = LOOP;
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
            if !self.time.closing && self.time.open() < 0.6 {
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
            self.style,
            [
                count as f32,
                steps as f32,
                self.time.orbit.trace_phase(),
                self.time.family as u8 as f32,
            ],
            [(width / 2) as f32, (cy * scale).round(), 0., 0.],
            [
                elapsed as f32,
                self.time.open(),
                self.time.closing as u8 as f32,
                self.time.envelope,
            ],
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
            pass.set_pipeline(&self.compute);
            pass.set_bind_group(0, &self.input, &[]);
            pass.dispatch_workgroups(count.div_ceil(64), 1, 1);
        }
        for i in 0..5 {
            let view = if i == 4 { out } else { &c.views[i] };
            let mut pass = encoder.begin_render_pass(&RenderPassDescriptor {
                label: None,
                color_attachments: &[Some(RenderPassColorAttachment {
                    view,
                    depth_slice: None,
                    resolve_target: None,
                    ops: Operations {
                        load: LoadOp::Clear(Color::TRANSPARENT),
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
            if i == 0 {
                pass.set_pipeline(&self.dust.0);
                pass.set_bind_group(0, &self.dust.1, &[]);
                pass.draw(0..4, 0..count + LOOP);
            } else {
                if i == 4 {
                    let sz = out.texture().size();
                    let x = sz.width.saturating_sub(width) / 2;
                    // Keep the loop at the same physical pixel as the orbit opens and closes.
                    let y = if !busy && self.config.is_some() {
                        (128. * scale).round() as u32 - (cy * scale).round() as u32
                    } else {
                        0
                    };
                    pass.set_viewport(x as f32, y as f32, width as f32, height as f32, 0., 1.);
                }
                pass.set_pipeline(&self.glow[i - 1]);
                pass.set_bind_group(0, &c.bindings[i - 1], &[]);
                pass.draw(0..4, 0..1);
                if i == 4 && busy {
                    pass.set_pipeline(&self.labels.0);
                    pass.set_bind_group(0, &self.labels.1, &[]);
                    pass.draw(0..4, 0..10);
                }
            }
        }
        self.queue.submit([encoder.finish()]);
    }
}
