//! Render every tick, regardless of encoder speed. Send opaque BGRA frames to ffmpeg.
use crate::gpu::{self, Engine};
use std::io::{self, BufRead, Write};
use wgpu::*;

pub fn render(frames: u64) {
    let mut cues = io::stdin()
        .lock()
        .lines()
        .map(|line| {
            let line = line.unwrap();
            let (tick, event) = line.split_once(' ').expect("tick and event");
            (tick.parse::<u64>().unwrap(), event.to_owned())
        })
        .collect::<Vec<_>>();
    cues.sort_by_key(|event| event.0);
    let mut cues = cues.into_iter().peekable();
    let mut engine = Engine::new(&gpu::instance(), None, false, false);
    engine.filming = true;
    let output = gpu::texture(
        &engine.device,
        1920,
        1080,
        gpu::OUTPUT,
        TextureUsages::COPY_SRC | TextureUsages::RENDER_ATTACHMENT,
    );
    let view = output.create_view(&Default::default());
    let staging: [Buffer; 3] = std::array::from_fn(|_| {
        engine.device.create_buffer(&BufferDescriptor {
            label: None,
            size: 1920 * 1080 * 4,
            usage: BufferUsages::MAP_READ | BufferUsages::COPY_DST,
            mapped_at_creation: false,
        })
    });
    let mut stream = io::stdout().lock();
    let mut scale = 5.;
    for tick in 0..frames + 3 {
        let buf = &staging[tick as usize % 3];
        if tick >= 3 {
            engine.device.poll(PollType::wait_indefinitely()).unwrap();
            stream
                .write_all(&buf.get_mapped_range(..).unwrap())
                .unwrap();
            buf.unmap();
        }
        if tick >= frames {
            continue;
        }
        while let Some((_, event)) = cues.next_if(|(at, _)| *at <= tick) {
            if let Some(value) = event.strip_prefix("scale ") {
                scale = value.parse::<f32>().unwrap().clamp(1., 5.);
            } else {
                engine.event(&event)
            }
        }
        engine.time.step();
        engine.draw(&view, scale, 1, None);
        let mut cmd = engine.device.create_command_encoder(&Default::default());
        cmd.copy_texture_to_buffer(
            output.as_image_copy(),
            TexelCopyBufferInfo {
                buffer: buf,
                layout: TexelCopyBufferLayout {
                    bytes_per_row: Some(1920 * 4),
                    ..Default::default()
                },
            },
            output.size(),
        );
        engine.queue.submit([cmd.finish()]);
        buf.map_async(MapMode::Read, .., |r| r.unwrap());
    }
}
