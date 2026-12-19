use crate::{
    Timeline,
    orbit::{Orbit, PLANETS, PlanetId},
    raster::{OUTPUT, Pass, bindings, pipeline, texture},
};
use wgpu::*;

const WIDTH: u32 = 1024;
const HEIGHT: u32 = 512;

struct Bitmap {
    id: String,
    rgba: Vec<u8>,
    size: [u32; 2],
    scale: f32,
    at: [u32; 2],
}

pub(crate) struct Atlas {
    image: Texture,
    entries: Vec<Bitmap>,
    quads: Buffer,
    pass: Pass,
}

impl Atlas {
    pub fn new(device: &Device, module: &ShaderModule, viewport: &Buffer) -> Self {
        let image = texture(
            device,
            WIDTH,
            HEIGHT,
            TextureFormat::Rgba8Unorm,
            TextureUsages::TEXTURE_BINDING | TextureUsages::COPY_DST,
        );
        let quads = device.create_buffer(&BufferDescriptor {
            label: Some("Planet label quads"),
            size: (PLANETS * size_of::<[f32; 12]>()) as u64,
            usage: BufferUsages::STORAGE | BufferUsages::COPY_DST,
            mapped_at_creation: false,
        });
        let sampler = device.create_sampler(&SamplerDescriptor {
            min_filter: FilterMode::Linear,
            mag_filter: FilterMode::Linear,
            ..Default::default()
        });
        let pipe = pipeline(
            device,
            module,
            "planet_label",
            "label_ink",
            OUTPUT,
            Some(BlendState::PREMULTIPLIED_ALPHA_BLENDING),
        );
        let group = bindings(
            device,
            pipe.get_bind_group_layout(0),
            &[
                (0, viewport.as_entire_binding()),
                (
                    5,
                    BindingResource::TextureView(&image.create_view(&Default::default())),
                ),
                (6, BindingResource::Sampler(&sampler)),
                (16, quads.as_entire_binding()),
            ],
        );
        Self {
            image,
            entries: Vec::new(),
            quads,
            pass: Pass(pipe, group),
        }
    }

    pub fn retain(&mut self, orbit: &Orbit) {
        self.entries.retain(|b| orbit.thread_index(&b.id).is_some());
    }

    pub fn clear(&mut self, id: &str) {
        self.entries.retain(|b| b.id != id);
    }

    pub fn set(
        &mut self,
        queue: &Queue,
        id: &str,
        rgba: &[u8],
        size: [u32; 2],
        scale: f32,
    ) -> bool {
        let [width, height] = size;
        if !(1..=512).contains(&width)
            || !(1..=128).contains(&height)
            || rgba.len() != (width * height * 4) as usize
            || !scale.is_finite()
            || scale <= 0.
        {
            return false;
        }
        // Plan the new shelves first. A full atlas must preserve the previous label.
        let mut order = self
            .entries
            .iter()
            .enumerate()
            .filter(|(_, b)| b.id != id)
            .map(|(i, b)| (i, b.size))
            .collect::<Vec<_>>();
        let index = self
            .entries
            .iter()
            .position(|b| b.id == id)
            .unwrap_or(self.entries.len());
        order.push((index, size));
        order.sort_by_key(|&(_, [w, h])| std::cmp::Reverse((h, w)));
        let mut shelves: Vec<[u32; 3]> = Vec::new();
        let mut placements = Vec::new();
        let mut bottom = 0;
        for (i, [w, h]) in order {
            let at = if let Some([x, y, _]) =
                shelves.iter_mut().find(|s| s[0] + w <= WIDTH && s[2] >= h)
            {
                let at = [*x, *y];
                *x += w;
                at
            } else {
                if bottom + h > HEIGHT {
                    return false;
                }
                shelves.push([w, bottom, h]);
                bottom += h;
                [0, bottom - h]
            };
            placements.push((i, at));
        }
        let bitmap = Bitmap {
            id: id.to_owned(),
            rgba: rgba.to_vec(),
            size,
            scale,
            at: [0, 0],
        };
        if index == self.entries.len() {
            self.entries.push(bitmap);
        } else {
            self.entries[index] = bitmap;
        }
        for (i, at) in placements {
            let b = &mut self.entries[i];
            if i != index && b.at == at {
                continue;
            }
            b.at = at;
            let [width, height] = b.size;
            let mut dst = self.image.as_image_copy();
            dst.origin = Origin3d {
                x: at[0],
                y: at[1],
                z: 0,
            };
            queue.write_texture(
                dst,
                &b.rgba,
                TexelCopyBufferLayout {
                    bytes_per_row: Some(width * 4),
                    ..Default::default()
                },
                Extent3d {
                    width,
                    height,
                    depth_or_array_layers: 1,
                },
            );
        }
        true
    }

    pub fn prepare(
        &self,
        queue: &Queue,
        time: &Timeline,
        bodies: &[[f32; 12]],
        fold_y: f32,
    ) -> u32 {
        if self.entries.is_empty() {
            return 0;
        }
        let orbit = &time.orbit;
        // The viewport origin already includes the vertical offset.
        let (_, k, anchor) = orbit.fold_transform(time.open(), time.closing, 0., fold_y);
        let mut rows = [[0f32; 12]; PLANETS];
        let mut count = 0;
        for (i, body) in bodies.iter().enumerate().take(orbit.len()) {
            let PlanetId::Thread(id) = orbit.id(i) else {
                continue;
            };
            let Some(b) = self.entries.iter().find(|b| &b.id == id) else {
                continue;
            };
            let Some(label) = orbit.label(i, body[10], time.open(), k, anchor) else {
                continue;
            };
            if label.alpha <= 0. {
                continue;
            }
            let [w, h] = b.size.map(|n| n as f32);
            let [x, y] = b.at.map(|n| n as f32);
            let logical_w = w / b.scale;
            let fit = (label.right - label.left).max(0.) as f32;
            if fit <= 0.5 {
                continue;
            }
            let drawn_w = logical_w.min(fit);
            let src_w = (drawn_w * b.scale).min(w);
            let clip_fade = if drawn_w + 0.5 < logical_w {
                14.0_f32.min(drawn_w * 0.35) / drawn_w
            } else {
                0.
            };
            rows[count] = [
                ((label.left + label.right) * 0.5) as f32,
                label.top as f32,
                drawn_w,
                h / b.scale,
                x,
                y,
                src_w,
                h,
                label.alpha as f32,
                label.reveal as f32,
                clip_fade,
                0.,
            ];
            count += 1;
        }
        if count > 0 {
            queue.write_buffer(&self.quads, 0, bytemuck::cast_slice(&rows[..count]));
        }
        count as u32
    }

    pub fn prepare_koi(
        &self,
        queue: &Queue,
        placements: &[crate::koi::agents::AgentPlacement],
    ) -> u32 {
        if self.entries.is_empty() || placements.is_empty() {
            return 0;
        }
        let mut rows = [[0f32; 12]; PLANETS];
        let mut count = 0;
        for p in placements.iter().take(PLANETS) {
            let Some(b) = self.entries.iter().find(|b| b.id == p.id) else {
                continue;
            };
            if p.label_alpha <= 0.01 {
                continue;
            }
            let [w, h] = b.size.map(|n| n as f32);
            let [x, y] = b.at.map(|n| n as f32);
            let logical_w = w / b.scale;
            let fit = (p.label_right - p.label_left).max(0.) as f32;
            if fit <= 0.5 {
                continue;
            }
            let drawn_w = logical_w.min(fit);
            let src_w = (drawn_w * b.scale).min(w);
            let clip_fade = if drawn_w + 0.5 < logical_w {
                14.0_f32.min(drawn_w * 0.35) / drawn_w
            } else {
                0.
            };
            rows[count] = [
                ((p.label_left + p.label_right) * 0.5) as f32,
                p.label_top as f32,
                drawn_w,
                h / b.scale,
                x,
                y,
                src_w,
                h,
                p.label_alpha as f32,
                p.label_alpha as f32,
                clip_fade,
                0.,
            ];
            count += 1;
        }
        if count > 0 {
            queue.write_buffer(&self.quads, 0, bytemuck::cast_slice(&rows[..count]));
        }
        count as u32
    }

    pub fn draw(&self, pass: &mut RenderPass, count: u32) {
        pass.set_pipeline(&self.pass.0);
        pass.set_bind_group(0, &self.pass.1, &[]);
        pass.draw(0..4, 0..count);
    }
}
