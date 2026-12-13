use wgpu::*;

const FRAME_FLOATS: usize = 12 + 20 * 12;

pub(super) struct Filament {
    pipelines: [RenderPipeline; 4],
    layout: BindGroupLayout,
    uniforms: Buffer,
    atlas: Texture,
    group: BindGroup,
    ready: bool,
}

fn texture(device: &Device, width: u32, height: u32) -> Texture {
    device.create_texture(&TextureDescriptor {
        label: Some("Live diagram artwork"),
        size: Extent3d {
            width,
            height,
            depth_or_array_layers: 1,
        },
        mip_level_count: 1,
        sample_count: 1,
        dimension: TextureDimension::D2,
        texture_binding_view_dimension: None,
        format: TextureFormat::Rgba8Unorm,
        usage: TextureUsages::TEXTURE_BINDING | TextureUsages::COPY_DST,
        view_formats: &[],
    })
}

fn bindings(
    device: &Device,
    layout: &BindGroupLayout,
    uniforms: &Buffer,
    atlas: &Texture,
) -> BindGroup {
    device.create_bind_group(&BindGroupDescriptor {
        label: Some("Live diagram bindings"),
        layout,
        entries: &[
            BindGroupEntry {
                binding: 0,
                resource: uniforms.as_entire_binding(),
            },
            BindGroupEntry {
                binding: 1,
                resource: BindingResource::TextureView(&atlas.create_view(&Default::default())),
            },
        ],
    })
}

impl Filament {
    pub(super) fn new(device: &Device) -> Self {
        let uniforms = device.create_buffer(&BufferDescriptor {
            label: Some("Live diagram state"),
            size: (FRAME_FLOATS * 4) as u64,
            usage: BufferUsages::UNIFORM | BufferUsages::COPY_DST,
            mapped_at_creation: false,
        });
        let layout = device.create_bind_group_layout(&BindGroupLayoutDescriptor {
            label: Some("Live diagram layout"),
            entries: &[
                BindGroupLayoutEntry {
                    binding: 0,
                    visibility: ShaderStages::VERTEX_FRAGMENT,
                    ty: BindingType::Buffer {
                        ty: BufferBindingType::Uniform,
                        has_dynamic_offset: false,
                        min_binding_size: BufferSize::new((FRAME_FLOATS * 4) as u64),
                    },
                    count: None,
                },
                BindGroupLayoutEntry {
                    binding: 1,
                    visibility: ShaderStages::FRAGMENT,
                    ty: BindingType::Texture {
                        sample_type: TextureSampleType::Float { filterable: false },
                        view_dimension: TextureViewDimension::D2,
                        multisampled: false,
                    },
                    count: None,
                },
            ],
        });
        let pipeline_layout = device.create_pipeline_layout(&PipelineLayoutDescriptor {
            label: Some("Live diagram pipeline layout"),
            bind_group_layouts: &[Some(&layout)],
            immediate_size: 0,
        });
        let module = device.create_shader_module(ShaderModuleDescriptor {
            label: Some("Live diagram filament"),
            source: ShaderSource::Wgsl(include_str!("live_filament.wgsl").into()),
        });
        let blend = |src_factor, dst_factor, operation| BlendState {
            color: BlendComponent {
                src_factor,
                dst_factor,
                operation,
            },
            alpha: BlendComponent {
                src_factor,
                dst_factor,
                operation,
            },
        };
        let pipelines = [
            (
                "glow",
                TextureFormat::Rgba16Float,
                blend(BlendFactor::One, BlendFactor::One, BlendOperation::Add),
            ),
            (
                "subtract",
                TextureFormat::Rgba16Float,
                blend(
                    BlendFactor::One,
                    BlendFactor::One,
                    BlendOperation::ReverseSubtract,
                ),
            ),
            (
                "ink",
                TextureFormat::Bgra8Unorm,
                blend(
                    BlendFactor::OneMinusDstAlpha,
                    BlendFactor::One,
                    BlendOperation::Add,
                ),
            ),
            (
                "core",
                TextureFormat::Bgra8Unorm,
                BlendState::PREMULTIPLIED_ALPHA_BLENDING,
            ),
        ]
        .map(|(entry, format, blend)| {
            device.create_render_pipeline(&RenderPipelineDescriptor {
                label: Some(entry),
                layout: Some(&pipeline_layout),
                vertex: VertexState {
                    module: &module,
                    entry_point: Some("quad"),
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
                    entry_point: Some(entry),
                    targets: &[Some(ColorTargetState {
                        format,
                        blend: Some(blend),
                        write_mask: ColorWrites::ALL,
                    })],
                    compilation_options: Default::default(),
                }),
                multiview_mask: None,
                cache: None,
            })
        });
        let atlas = texture(device, 1, 1);
        let group = bindings(device, &layout, &uniforms, &atlas);
        Self {
            pipelines,
            layout,
            uniforms,
            atlas,
            group,
            ready: false,
        }
    }

    pub(super) fn update(
        &mut self,
        device: &Device,
        queue: &Queue,
        art: Option<(&[u8], u32, u32)>,
        params: &[f32],
    ) {
        assert!(params.len() >= 12 && params.len() <= FRAME_FLOATS && params.len() % 12 == 0);
        if let Some((bytes, width, height)) = art {
            assert!(width > 0 && height > 0);
            assert_eq!(bytes.len() as u64, u64::from(width) * u64::from(height) * 4);
            if self.atlas.width() != width || self.atlas.height() != height {
                self.atlas = texture(device, width, height);
                self.group = bindings(device, &self.layout, &self.uniforms, &self.atlas);
            }
            queue.write_texture(
                self.atlas.as_image_copy(),
                bytes,
                TexelCopyBufferLayout {
                    bytes_per_row: Some(width * 4),
                    ..Default::default()
                },
                self.atlas.size(),
            );
            self.ready = true;
        }
        let mut frame = [0.; FRAME_FLOATS];
        frame[..params.len()].copy_from_slice(params);
        queue.write_buffer(&self.uniforms, 0, bytemuck::cast_slice(&frame));
    }

    pub(super) fn draw(&self, pass: &mut RenderPass<'_>, mode: usize) {
        if self.ready {
            pass.set_pipeline(&self.pipelines[mode]);
            pass.set_bind_group(0, &self.group, &[]);
            pass.draw(0..4, 0..1);
        }
    }
}
