//! The host supplies the live scene, including its own roster, timing and interrupted transitions.
//! The preview player, GTK and Metal use the same particle, ribbon, bloom and tone pipelines.
use crate::{live_filament::Filament, raster::*};
use std::{cell::RefCell, panic::AssertUnwindSafe, slice, time::Duration};
use wgpu::*;

struct Live {
    device: Device,
    queue: Queue,
    raster: Raster,
    filament: Filament,
    compute: ComputePipeline,
    inputs: BindGroup,
    uniforms: Buffer,
    params: Buffer,
    springs: Buffer,
    rows: Buffer,
    goals: Buffer,
    kicks: Buffer,
    braid: Buffer,
    output: Option<Texture>,
    read: Buffer,
    extra: Vec<[f32; 12]>,
}

fn buffer(device: &Device, size: u64, usage: BufferUsages) -> Buffer {
    device.create_buffer(&BufferDescriptor {
        label: None,
        size,
        usage: usage | BufferUsages::COPY_DST,
        mapped_at_creation: false,
    })
}

impl Live {
    fn new() -> Self {
        Self::with_adapter(
            &pollster::block_on(instance().request_adapter(&RequestAdapterOptions {
                power_preference: PowerPreference::LowPower,
                ..Default::default()
            }))
            .expect("no native GPU"),
        )
    }

    fn with_adapter(adapter: &Adapter) -> Self {
        let info = adapter.get_info();
        assert_ne!(info.device_type, DeviceType::Cpu, "software adapter");
        let (device, queue) =
            pollster::block_on(adapter.request_device(&DeviceDescriptor::default())).unwrap();
        let module = device.create_shader_module(ShaderModuleDescriptor {
            label: Some("Rook"),
            source: ShaderSource::Wgsl(SHADER.into()),
        });
        let spring = device.create_shader_module(ShaderModuleDescriptor {
            label: Some("Live springs"),
            source: ShaderSource::Wgsl(include_str!("live_spring.wgsl").into()),
        });
        let compute = device.create_compute_pipeline(&ComputePipelineDescriptor {
            label: Some("Live springs"),
            layout: None,
            module: &spring,
            entry_point: Some("step"),
            compilation_options: Default::default(),
            cache: None,
        });
        let uniforms = buffer(&device, FRAME_BYTES as u64, BufferUsages::UNIFORM);
        let params = buffer(&device, 80, BufferUsages::UNIFORM);
        let storage = BufferUsages::STORAGE;
        let springs = buffer(&device, 16384 * 48, storage);
        let rows = buffer(&device, 32768 * 48, storage | BufferUsages::COPY_SRC);
        let goals = buffer(&device, 16384 * 32, storage);
        let kicks = buffer(&device, 16384 * 16, storage);
        let braid = buffer(&device, 769 * 4, storage);
        let inputs = bindings(
            &device,
            compute.get_bind_group_layout(0),
            &[
                (0, params.as_entire_binding()),
                (1, springs.as_entire_binding()),
                (2, rows.as_entire_binding()),
                (3, goals.as_entire_binding()),
                (4, kicks.as_entire_binding()),
            ],
        );
        let raster = Raster::new(&device, &module, &uniforms, &rows, &braid);
        let filament = Filament::new(&device);
        let read = buffer(&device, 4, BufferUsages::MAP_READ);
        eprintln!("Rook Rust particles: {:?} {}", info.backend, info.name);
        Self {
            device,
            queue,
            raster,
            filament,
            compute,
            inputs,
            uniforms,
            params,
            springs,
            rows,
            goals,
            kicks,
            braid,
            output: None,
            read,
            extra: Vec::new(),
        }
    }

    fn render(
        &mut self,
        cmd: &mut CommandEncoder,
        width: u32,
        height: u32,
        main: u32,
        count: u32,
        light: bool,
        strands: bool,
        diagram: bool,
    ) {
        if self
            .output
            .as_ref()
            .is_none_or(|t| (t.width(), t.height()) != (width, height))
        {
            self.output = Some(texture(
                &self.device,
                width,
                height,
                OUTPUT,
                TextureUsages::COPY_SRC | TextureUsages::RENDER_ATTACHMENT,
            ));
            self.raster.resize(width, height);
        }
        let out = self
            .output
            .as_ref()
            .unwrap()
            .create_view(&Default::default());
        self.encode(cmd, &out, main, count, light, strands, diagram);
    }

    fn encode(
        &self,
        cmd: &mut CommandEncoder,
        out: &TextureView,
        main: u32,
        count: u32,
        light: bool,
        strands: bool,
        diagram: bool,
    ) {
        let r = &self.raster;
        let crop = r.crop.as_ref().unwrap();
        for i in (if light { 4 } else { 0 })..5 {
            if diagram && !light && i == 4 {
                self.filament
                    .draw(&mut pass(cmd, &crop.views[0], LoadOp::Load), 1);
            }
            let view = if i == 4 { out } else { &crop.views[i] };
            let mut p = pass(cmd, view, LoadOp::Clear(Color::TRANSPARENT));
            if i == 0 || light {
                if light {
                    p.set_pipeline(&r.paper.0);
                    p.set_bind_group(0, &r.paper.1, &[]);
                    p.draw(0..4, 0..main);
                }
                if strands {
                    let Pass(line, group) = &r.ribbons[light as usize];
                    p.set_pipeline(line);
                    p.set_bind_group(0, group, &[]);
                    p.draw(0..128, 0..2);
                }
                let Pass(pipe, group) = if light { &r.paper } else { &r.dust };
                p.set_pipeline(pipe);
                p.set_bind_group(0, group, &[]);
                if light {
                    p.draw(0..4, count..2 * count);
                } else {
                    p.draw(0..4, 0..main);
                    p.draw(0..4, count..count + main);
                    if count > main {
                        p.draw(0..4, main..count);
                    }
                    if diagram {
                        self.filament.draw(&mut p, 0);
                    }
                }
            } else {
                p.set_pipeline(&r.glow[i - 1]);
                p.set_bind_group(0, &crop.bindings[i - 1], &[]);
                p.draw(0..4, 0..1);
            }
            if i == 4 && diagram {
                if !light {
                    self.filament.draw(&mut p, 2);
                }
                self.filament.draw(&mut p, 3);
            }
        }
    }

    // The packet is a sequence of native-endian floats. Only the optional artwork is raw RGBA.
    fn frame(&mut self, mut data: &[u8], out: &mut [u8]) {
        let frame = take(&mut data, 40);
        let (w, h, count, main) = (
            frame[0] as u32,
            frame[1] as u32,
            frame[8] as u32,
            frame[15] as u32,
        );
        let n = main as usize;
        assert!(
            main > 0
                && main <= count
                && u64::from(main) * 48 <= self.springs.size()
                && u64::from(count) * 48 <= self.rows.size()
        );
        let q = &self.queue;
        if frame[24] > 0. {
            q.write_buffer(
                &self.springs,
                0,
                bytemuck::cast_slice(take(&mut data, 12 * n)),
            );
            q.write_buffer(&self.rows, 0, bytemuck::cast_slice(take(&mut data, 12 * n)));
        }
        for _ in 0..frame[25] as usize {
            let params = take(&mut data, 20);
            q.write_buffer(&self.params, 0, bytemuck::cast_slice(params));
            let goals = take(&mut data, if params[10] > 0. { 8 * n } else { 4 * n });
            q.write_buffer(&self.goals, 0, bytemuck::cast_slice(goals));
            let kicks = take(&mut data, params[7] as usize * 4);
            if !kicks.is_empty() {
                q.write_buffer(&self.kicks, 0, bytemuck::cast_slice(kicks));
            }
            // Every queued step sees its own targets before the next write.
            let mut cmd = self.device.create_command_encoder(&Default::default());
            {
                let mut p = cmd.begin_compute_pass(&Default::default());
                p.set_pipeline(&self.compute);
                p.set_bind_group(0, &self.inputs, &[]);
                p.dispatch_workgroups(main.div_ceil(64), 1, 1);
            }
            q.submit([cmd.finish()]);
        }
        let stride = (w * 4).next_multiple_of(COPY_BYTES_PER_ROW_ALIGNMENT);
        let pixels = u64::from(stride) * u64::from(h);
        let size = pixels + u64::from(main) * 48;
        assert_eq!(size, out.len() as u64);
        if self.read.size() < size {
            self.read = buffer(&self.device, size, BufferUsages::MAP_READ);
        }
        let mut cmd = self.device.create_command_encoder(&Default::default());
        if w > 0 {
            q.write_buffer(&self.uniforms, 0, bytemuck::cast_slice(frame));
            if count > main {
                let rows = take(&mut data, (count - main) as usize * 11);
                self.extra.resize((count - main) as usize, [0.; 12]);
                for (row, src) in self.extra.iter_mut().zip(rows.chunks_exact(11)) {
                    row[..11].copy_from_slice(src);
                }
                q.write_buffer(
                    &self.rows,
                    main as u64 * 48,
                    bytemuck::cast_slice(&self.extra),
                );
            }
            if frame[26] > 0. {
                q.write_buffer(&self.braid, 0, bytemuck::cast_slice(take(&mut data, 769)));
            }
            if frame[27] > 0. {
                let params = take(&mut data, frame[27] as usize);
                let art = (!data.is_empty()).then_some((data, frame[28] as u32, frame[29] as u32));
                self.filament.update(&self.device, q, art, params);
            }
            self.render(
                &mut cmd,
                w,
                h,
                main,
                count,
                frame[20] > 0.,
                frame[26] > 0.,
                frame[27] > 0.,
            );
            let tex = self.output.as_ref().unwrap();
            cmd.copy_texture_to_buffer(
                tex.as_image_copy(),
                TexelCopyBufferInfo {
                    buffer: &self.read,
                    layout: TexelCopyBufferLayout {
                        bytes_per_row: Some(stride),
                        ..Default::default()
                    },
                },
                tex.size(),
            );
        }
        cmd.copy_buffer_to_buffer(&self.rows, 0, &self.read, pixels, n as u64 * 48);
        self.queue.submit([cmd.finish()]);
        self.read.map_async(MapMode::Read, 0..size, |_| {});
        self.device
            .poll(PollType::Wait {
                submission_index: None,
                timeout: Some(Duration::from_millis(500)),
            })
            .unwrap();
        out.copy_from_slice(&self.read.get_mapped_range(0..size).unwrap());
        self.read.unmap();
    }
}

fn pass<'a>(
    cmd: &'a mut CommandEncoder,
    view: &TextureView,
    load: LoadOp<Color>,
) -> RenderPass<'a> {
    cmd.begin_render_pass(&RenderPassDescriptor {
        color_attachments: &[Some(RenderPassColorAttachment {
            view,
            depth_slice: None,
            resolve_target: None,
            ops: Operations {
                load,
                store: StoreOp::Store,
            },
        })],
        ..Default::default()
    })
}

fn take<'a>(data: &mut &'a [u8], n: usize) -> &'a [f32] {
    let (front, rest) = data.split_at(n * 4);
    *data = rest;
    bytemuck::cast_slice(front)
}

thread_local! {static ENGINE: RefCell<Option<Live>> = const { RefCell::new(None) };}

// The GTK main thread owns this renderer. Buffers are borrowed only for the call.
// Safety: input and output must be valid disjoint slices, with input aligned for f32.
#[unsafe(no_mangle)]
unsafe extern "C" fn rook_frame_v1(
    input: *const u8,
    len: usize,
    output: *mut u8,
    size: usize,
) -> bool {
    std::panic::catch_unwind(AssertUnwindSafe(|| {
        if input.is_null()
            || output.is_null()
            || len > isize::MAX as usize
            || size > isize::MAX as usize
        {
            return false;
        }
        let data = unsafe { slice::from_raw_parts(input, len) };
        let out = unsafe { slice::from_raw_parts_mut(output, size) };
        ENGINE.with_borrow_mut(|slot| slot.get_or_insert_with(Live::new).frame(data, out));
        true
    }))
    .unwrap_or(false)
}

#[cfg(target_os = "macos")]
#[path = "metal_layer.rs"]
mod metal_layer;

#[cfg(any(target_os = "macos", windows))]
#[path = "surface_engine.rs"]
mod surface_engine;
#[cfg(windows)]
#[path = "visual_layer.rs"]
mod visual_layer;
#[cfg(windows)]
pub use visual_layer::VisualEngine;
