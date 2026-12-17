use wgpu::*;
pub const SHADER: &str = concat!(
    include_str!("uniforms.wgsl"),
    include_str!("motion.wgsl"),
    include_str!("neural.wgsl"),
    include_str!("koi.wgsl"),
    include_str!("effects.wgsl"),
    include_str!("bang.wgsl"),
    include_str!("strand.wgsl"),
    include_str!("dust.wgsl"),
    include_str!("glow.wgsl"),
    include_str!("labels.wgsl")
);
pub const HDR: TextureFormat = TextureFormat::Rgba16Float;
pub const OUTPUT: TextureFormat = TextureFormat::Bgra8Unorm;
pub struct Pass(pub RenderPipeline, pub BindGroup);
pub struct Crop {
    pub width: u32,
    pub height: u32,
    pub views: [TextureView; 4],
    pub bindings: [BindGroup; 4],
}

pub fn bindings(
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
    } else if cfg!(windows) {
        Backends::DX12
    } else {
        Backends::VULKAN
    };
    Instance::new(desc)
}

pub fn pipeline(
    device: &Device,
    module: &ShaderModule,
    vert: &str,
    frag: &str,
    format: TextureFormat,
    blend: Option<BlendState>,
) -> RenderPipeline {
    device.create_render_pipeline(&RenderPipelineDescriptor {
        label: Some(frag),
        layout: None,
        vertex: VertexState {
            module,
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
            module,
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
}
pub struct Raster {
    pub look: Buffer,
    pub ribbons: [Pass; 2],
    pub paper: Pass,
    pub dust: Pass,
    pub glow: [RenderPipeline; 4],
    crops: Vec<Crop>,
    active: usize,
    allocations: usize,
    sampler: Sampler,
    device: Device,
    viewport: Buffer,
}
impl Raster {
    pub fn new(
        device: &Device,
        module: &ShaderModule,
        viewport: &Buffer,
        icon: &Buffer,
        effects: &Buffer,
        rows: &Buffer,
        braid: &Buffer,
    ) -> Self {
        use wgpu::util::DeviceExt;
        let look = device.create_buffer_init(&util::BufferInitDescriptor {
            label: Some("Points pack"),
            contents: bytemuck::cast_slice(
                &crate::pack::Pack::new(crate::json::Json::Null)
                    .unwrap()
                    .look,
            ),
            usage: BufferUsages::UNIFORM | BufferUsages::COPY_DST,
        });
        let sampler = device.create_sampler(&SamplerDescriptor {
            min_filter: FilterMode::Linear,
            mag_filter: FilterMode::Linear,
            ..Default::default()
        });
        let pipeline = |v, f, fmt, blend| pipeline(&device, &module, v, f, fmt, blend);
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
                (0, viewport.as_entire_binding()),
                (13, icon.as_entire_binding()),
                (15, effects.as_entire_binding()),
                (12, look.as_entire_binding()),
                (4, rows.as_entire_binding()),
            ],
        );
        let over = Some(BlendState::PREMULTIPLIED_ALPHA_BLENDING);
        let ink_pipeline = pipeline("paper", "ink", OUTPUT, over);
        let ink_group = bindings(
            &device,
            ink_pipeline.get_bind_group_layout(0),
            &[
                (0, viewport.as_entire_binding()),
                (13, icon.as_entire_binding()),
                (15, effects.as_entire_binding()),
                (12, look.as_entire_binding()),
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
                    (0, viewport.as_entire_binding()),
                    (13, icon.as_entire_binding()),
                    (15, effects.as_entire_binding()),
                    (12, look.as_entire_binding()),
                    (10, braid.as_entire_binding()),
                ],
            );
            Pass(line, group)
        });
        let down = pipeline("screen", "down", HDR, None);
        let glow = [
            down.clone(),
            down,
            pipeline("screen", "up", HDR, None),
            pipeline("screen", "resolve", OUTPUT, over),
        ];

        let mut raster = Self {
            look,
            ribbons,
            paper: Pass(ink_pipeline, ink_group),
            dust: Pass(dust, dust_group),
            glow,
            crops: Vec::with_capacity(3),
            active: 0,
            allocations: 0,
            sampler,
            device: device.clone(),
            viewport: viewport.clone(),
        };
        for size in [384, 1024] {
            let crop = raster.allocate(size, size);
            raster.crops.push(crop);
        }
        raster
    }

    pub fn allocations(&self) -> usize {
        self.allocations
    }

    pub fn active(&self) -> &Crop {
        &self.crops[self.active]
    }

    pub fn resize(&mut self, width: u32, height: u32) -> &Crop {
        if let Some(i) = self
            .crops
            .iter()
            .position(|c| width <= c.width && height <= c.height)
        {
            self.active = i;
            return self.active();
        }
        let previous = self.crops.get(2).map_or([0, 0], |c| [c.width, c.height]);
        let [w, h] = grow(previous, width, height);
        let crop = self.allocate(w, h);
        self.crops.truncate(2);
        self.crops.push(crop);
        self.active = 2;
        self.active()
    }

    fn allocate(&mut self, width: u32, height: u32) -> Crop {
        let views = [1, 2, 4, 2].map(|d| {
            texture(
                &self.device,
                width.div_ceil(d),
                height.div_ceil(d),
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
            resources.push((0, self.viewport.as_entire_binding()));
            if i != 2 {
                resources.push((12, self.look.as_entire_binding()));
            }
            if i >= 2 {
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
        self.allocations += views.len() + bindings.len();
        Crop {
            width,
            height,
            views,
            bindings,
        }
    }
}

pub(crate) fn grow([w, h]: [u32; 2], width: u32, height: u32) -> [u32; 2] {
    [
        w.max(width.next_multiple_of(512)),
        h.max(height.next_multiple_of(512)),
    ]
}
