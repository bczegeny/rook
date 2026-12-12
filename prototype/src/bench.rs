use crate::gpu::*;
use bytemuck::cast_slice;
use std::{fs, path::Path, time::Instant};
use wgpu::*;

fn read(engine: &Engine, source: &Buffer) -> Vec<u8> {
    let device = &engine.device;
    let staging = device.create_buffer(&BufferDescriptor {
        label: None,
        size: source.size(),
        usage: BufferUsages::COPY_DST | BufferUsages::MAP_READ,
        mapped_at_creation: false,
    });
    let mut cmd = device.create_command_encoder(&Default::default());
    cmd.copy_buffer_to_buffer(source, 0, &staging, 0, source.size());
    engine.queue.submit([cmd.finish()]);
    staging.map_async(MapMode::Read, .., |r| r.unwrap());
    device.poll(PollType::wait_indefinitely()).unwrap();
    staging.get_mapped_range(..).unwrap().to_vec()
}

pub fn p95(times: &mut [f64]) -> f64 {
    times.sort_by(f64::total_cmp);
    times[(times.len() * 95).div_ceil(100) - 1]
}

pub fn run(scale: u32, capture: Option<&Path>) {
    let instance = instance();
    for (name, busy, family) in [
        ("rest", false, false),
        ("gold", true, false),
        ("family", true, true),
    ] {
        let mut engine = Engine::new(&instance, None, busy, family);
        let (width, height) = if busy {
            (768 * scale, 320 * scale)
        } else {
            (192 * scale, 112 * scale)
        };
        let tex = texture(
            &engine.device,
            width,
            height,
            OUTPUT,
            TextureUsages::RENDER_ATTACHMENT | TextureUsages::COPY_SRC,
        );
        let out = tex.create_view(&Default::default());
        const N: u32 = 180;
        let queries = (capture.is_none()
            && engine.device.features().contains(Features::TIMESTAMP_QUERY))
        .then(|| {
            engine.device.create_query_set(&QuerySetDescriptor {
                label: None,
                ty: QueryType::Timestamp,
                count: 2 * N,
            })
        });
        let mut cpu = Vec::new();
        for frame in 1..=N + 30 {
            let start = Instant::now();
            if busy {
                if frame % 60 == 1 {
                    engine.send(2);
                }
                if frame == 45 {
                    let b = engine.time.orbit.bodies()[2];
                    engine.time.hover = engine.time.orbit.hit(b[0], b[1]);
                    assert_eq!(engine.time.hover, Some(2));
                }
                if frame == 105 {
                    engine.time.hover = None;
                }
            }
            engine.time.step();
            let timing = queries
                .as_ref()
                .filter(|_| frame > 30)
                .map(|q| (q, 2 * (frame - 31)));
            engine.draw(&out, scale as f32, 1, timing);
            if frame > 30 {
                cpu.push(start.elapsed().as_secs_f64() * 1e3);
            }
            if let Some(dir) = capture {
                if [20, 60, 120].contains(&frame) {
                    let buf = engine.device.create_buffer(&BufferDescriptor {
                        label: None,
                        size: (width * height * 4) as u64,
                        usage: BufferUsages::COPY_DST | BufferUsages::COPY_SRC,
                        mapped_at_creation: false,
                    });
                    let mut cmd = engine.device.create_command_encoder(&Default::default());
                    cmd.copy_texture_to_buffer(
                        tex.as_image_copy(),
                        TexelCopyBufferInfo {
                            buffer: &buf,
                            layout: TexelCopyBufferLayout {
                                bytes_per_row: Some(width * 4),
                                ..Default::default()
                            },
                        },
                        tex.size(),
                    );
                    engine.queue.submit([cmd.finish()]);
                    fs::write(
                        dir.join(format!("{name}-{frame}.bgra")),
                        read(&engine, &buf),
                    )
                    .unwrap();
                    fs::write(
                        dir.join(format!("{name}-{frame}.rows")),
                        read(&engine, &engine.rows),
                    )
                    .unwrap();
                }
                if frame == 120 {
                    break;
                }
            }
        }
        if capture.is_some() {
            continue;
        }
        // Metal can leave the final timestamp pending until its command buffer finishes.
        engine.device.poll(PollType::wait_indefinitely()).unwrap();
        let gpu = queries.and_then(|q| {
            let buf = engine.device.create_buffer(&BufferDescriptor {
                label: None,
                size: 16 * N as u64,
                usage: BufferUsages::QUERY_RESOLVE | BufferUsages::COPY_SRC,
                mapped_at_creation: false,
            });
            let mut cmd = engine.device.create_command_encoder(&Default::default());
            cmd.resolve_query_set(&q, 0..2 * N, &buf, 0);
            engine.queue.submit([cmd.finish()]);
            let stamps = read(&engine, &buf);
            let samples = cast_slice::<_, u64>(&stamps);
            let mut times = samples
                .chunks_exact(2)
                .filter(|t| t[0] > 0 && t[1] > t[0] && t[1] != u64::MAX)
                .map(|t| (t[1] - t[0]) as f64 * engine.queue.get_timestamp_period() as f64 / 1e6)
                .collect::<Vec<_>>();
            if times.len() != N as usize {
                eprintln!("{} of {N} GPU timestamp pairs valid", times.len());
                return None;
            }
            Some(p95(&mut times))
        });
        println!(
            "{name} {width}x{height} {N} offscreen frames, CPU submit p95 {:.4} ms, GPU p95 {}",
            p95(&mut cpu),
            gpu.map_or("unavailable".into(), |ms| format!("{ms:.4} ms"))
        );
    }
}
