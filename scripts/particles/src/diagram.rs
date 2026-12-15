use crate::json::{Json, quote};
use std::{fmt::Write, sync::Arc};
use wgpu::*;

const LOOP: usize = 640;
const MAX_GRAINS: usize = 16_384;
const MAX_NODES: usize = 8;
const MAX_LINKS: usize = 12;
const MAX_ELEMENTS: usize = MAX_NODES + MAX_LINKS;
const MAX_SPRITES: usize = 2 + MAX_NODES + 1;
const MAX_ATLAS: [u32; 2] = [1600, 4096];
const MAX_SEED_BYTES: usize = (MAX_ATLAS[0] * MAX_ATLAS[1] * 4) as usize + MAX_GRAINS * 16 + 1024;
const FRAME_ROWS: usize = 2 + 2 * MAX_ELEMENTS + 3 * MAX_SPRITES;

const QUIET: f32 = 0.42;
const LEAD: f32 = 0.55;
const KNOWN: f32 = 0.58;
const LIT: f32 = 1.4;
const STAGGER: f32 = 0.07;
const LAND: f32 = 0.55;
const RAMP: f32 = 0.35;
const RUN: f32 = 0.6;
const HANDBACK: f32 = 0.25;
const FADE: f32 = 0.4;

type Vec4 = [f32; 4];
type Rect = [Vec4; 2];

struct Seed<'a>(&'a [u8]);

impl Seed<'_> {
    fn word(&mut self) -> Option<u32> {
        let (bytes, rest) = self.0.split_at_checked(4)?;
        self.0 = rest;
        Some(u32::from_le_bytes(bytes.try_into().ok()?))
    }

    fn row(&mut self) -> Option<Vec4> {
        let mut row = [0.; 4];
        for v in &mut row {
            *v = f32::from_bits(self.word()?);
            if !v.is_finite() {
                return None;
            }
        }
        Some(row)
    }
}

struct Art {
    size: Extent3d,
    rects: Vec<Rect>,
}

struct Node {
    lead: bool,
    known: bool,
    from: f32,
    to: f32,
    since: f32,
}

impl Node {
    fn level(&self, age: f32) -> f32 {
        mix(self.from, self.to, smooth((age - self.since) / RAMP))
    }

    fn glow(&self, age: f32) -> f32 {
        let level = self.level(age);
        for ((lo, a), (hi, b)) in [
            ((QUIET, 0.0), (LEAD, 0.18)),
            ((LEAD, 0.18), (KNOWN, 0.5)),
            ((KNOWN, 0.5), (LIT, 1.0)),
        ] {
            if level <= hi {
                return mix(a, b, ((level - lo) / (hi - lo)).max(0.));
            }
        }
        1.
    }
}

struct Link {
    from: usize,
    to: usize,
    arrow: bool,
}

pub struct Diagram {
    nodes: Vec<Node>,
    links: Vec<Link>,
    grains: Vec<Vec4>,
    labels: usize,
    names: Vec<(String, f32, f32)>,
    art: Arc<Art>,
    pixels: Vec<u8>,
    lit: Option<usize>,
    lit_at: f32,
    ending: Option<f32>,
}

fn smooth(t: f32) -> f32 {
    let t = t.clamp(0., 1.);
    t * t * (3. - 2. * t)
}

fn mix(a: f32, b: f32, t: f32) -> f32 {
    a + (b - a) * t
}

fn color(a: Vec4, b: Vec4, t: f32, alpha: f32) -> Vec4 {
    [
        mix(a[0], b[0], t),
        mix(a[1], b[1], t),
        mix(a[2], b[2], t),
        alpha,
    ]
}

impl Diagram {
    pub fn new() -> Self {
        let mut diagram =
            Self::decode(include_bytes!("../diagram.z")).expect("Invalid embedded diagram");
        // DGM1 carries raster labels only. These are the source names in diagram.py's DEFAULT.
        for ((text, _, _), name) in diagram
            .names
            .iter_mut()
            .zip(["browser", "DNS", "server", "page", "database"])
        {
            *text = name.into();
        }
        diagram
    }

    /// Load the zlib packet from diagram.py. A damaged packet opens the built-in diagram.
    pub fn load(bytes: &[u8]) -> Self {
        Self::decode(bytes).unwrap_or_else(Self::new)
    }

    pub(crate) fn decode(bytes: &[u8]) -> Option<Self> {
        let data =
            miniz_oxide::inflate::decompress_to_vec_zlib_with_limit(bytes, MAX_SEED_BYTES).ok()?;
        let mut seed = Seed(data.strip_prefix(b"DGM1")?);
        let (width, height) = (seed.word()?, seed.word()?);
        let budget = seed.word()? as usize;
        let n = seed.word()? as usize;
        let links = seed.word()? as usize;
        let labels = seed.word()? as usize;
        if !(1..=MAX_ATLAS[0]).contains(&width)
            || !(1..=MAX_ATLAS[1]).contains(&height)
            || !(LOOP..=MAX_GRAINS).contains(&budget)
            || !(2..=MAX_NODES).contains(&n)
            || links > MAX_LINKS
            || !(n..=n + 1).contains(&labels)
        {
            return None;
        }
        let nodes = (0..n)
            .map(|_| {
                let lead = seed.word()? != 0;
                let level = if lead { LEAD } else { QUIET };
                Some(Node {
                    lead,
                    known: false,
                    from: level,
                    to: level,
                    since: f32::NEG_INFINITY,
                })
            })
            .collect::<Option<Vec<_>>>()?;
        let links = (0..links)
            .map(|_| {
                let from = seed.word()? as usize;
                let to = seed.word()? as usize;
                let arrow = seed.word()? != 0;
                (from < n && to < n).then_some(Link { from, to, arrow })
            })
            .collect::<Option<Vec<_>>>()?;
        let grains = (0..budget)
            .map(|_| {
                let row = seed.row()?;
                let id = row[3];
                (id == -1. || (id >= 0. && id < n as f32 && id.fract() == 0.)).then_some(row)
            })
            .collect::<Option<Vec<_>>>()?;
        let rects = (0..2 + 2 * labels)
            .map(|_| {
                let rect = seed.row()?;
                let [x, y, w, h] = seed.row()?;
                (x >= 0.
                    && y >= 0.
                    && w > 0.
                    && h > 0.
                    && x + w <= width as f32
                    && y + h <= height as f32
                    && rect[2] > 0.
                    && rect[3] > 0.)
                    .then_some([rect, [x, y, w, h]])
            })
            .collect::<Option<Vec<_>>>()?;
        if seed.0.len() != 4 * (width * height) as usize {
            return None;
        }
        let art = Arc::new(Art {
            size: Extent3d {
                width,
                height,
                depth_or_array_layers: 1,
            },
            rects,
        });
        let names = art.rects[2..2 + n]
            .iter()
            .map(|rect| {
                let [x, y, w, h] = rect[0];
                (String::new(), x + w / 2., y + h / 2.)
            })
            .collect();
        Some(Self {
            nodes,
            links,
            grains,
            labels,
            names,
            art,
            pixels: seed.0.to_vec(),
            lit: None,
            lit_at: 0.,
            ending: None,
        })
    }

    // The desktop supplies the same filament strokes on hosts without Cairo. Rasterize the
    // shader's coverage, outline, progress and element channels once, at two pixels per point.
    pub(crate) fn from_plan(plan: &Json) -> Option<Self> {
        let labels = plan["labels"].list()?;
        let edges = plan["links"].list()?;
        let lines = plan["lines"].list()?;
        if !(2..=MAX_NODES).contains(&labels.len())
            || edges.len() > MAX_LINKS
            || lines.len() != labels.len() + edges.len()
        {
            return None;
        }
        let bounded = |v: &Json| v.number().filter(|n| n.abs() <= 400.);
        let mut nodes = Vec::new();
        let mut names = Vec::new();
        for label in labels {
            let lead = label["lead"].flag()?;
            let level = if lead { LEAD } else { QUIET };
            nodes.push(Node {
                lead,
                known: false,
                from: level,
                to: level,
                since: f32::NEG_INFINITY,
            });
            names.push((
                label["text"].text()?.to_owned(),
                bounded(&label["x"])?,
                bounded(&label["y"])?,
            ));
        }
        let mut links = Vec::new();
        for edge in edges {
            let [from, to, arrow] = edge.list()? else {
                return None;
            };
            let index = |i: &Json| i.uint().map(|n| n as usize).filter(|&n| n < nodes.len());
            links.push(Link {
                from: index(from)?,
                to: index(to)?,
                arrow: arrow.flag()?,
            });
        }
        const W: usize = 1480;
        const H: usize = 440;
        let mut pixels = vec![0; W * H * 4];
        let mut points = Vec::new();
        let mut budget = 100_000usize;
        for (i, strokes) in lines.iter().enumerate() {
            for stroke in strokes.list()? {
                let mut prev: Option<(f32, f32)> = None;
                for point in stroke.list()? {
                    let [x, y, t] = point.list()? else {
                        return None;
                    };
                    let (x, y, t) = (bounded(x)?, bounded(y)?, t.number()?);
                    if let Some((a, b)) = prev {
                        let steps = ((x - a).hypot(y - b) * 2.).ceil().max(1.) as usize;
                        budget = budget.checked_sub(steps)?;
                        for step in 1..=steps {
                            let f = step as f32 / steps as f32;
                            let (px, py) = (mix(a, x, f), mix(b, y, f));
                            if i < nodes.len() {
                                points.push([px, py, 1., i as f32]);
                            }
                            let (u, v) = (px * 2. + W as f32 / 2., py * 2. + H as f32 / 2.);
                            let radius = if i < nodes.len() { 1.8 } else { 1.2 };
                            for row in (v as usize).saturating_sub(4)..(v as usize + 5).min(H) {
                                for col in (u as usize).saturating_sub(4)..(u as usize + 5).min(W) {
                                    let dist = (u - col as f32).hypot(v - row as f32);
                                    let ink = ((radius + 0.5 - dist).clamp(0., 1.) * 255.) as u8;
                                    let outline =
                                        ((radius + 2.5 - dist).clamp(0., 1.) * 255.) as u8;
                                    let k = (row * W + col) * 4;
                                    if ink > pixels[k] || pixels[k] == 0 && outline > pixels[k + 1]
                                    {
                                        pixels[k..k + 4].copy_from_slice(&[
                                            ink,
                                            outline,
                                            (255. * t) as u8,
                                            i as u8 + 1,
                                        ]);
                                    }
                                }
                            }
                        }
                    }
                    prev = Some((x, y));
                }
            }
        }
        if points.is_empty() {
            return None;
        }
        // Interleave all glyphs among the loop grains, including when the graph is wide.
        let grains = (0..1600)
            .map(|i| points[(i * 997 % 1600) * points.len() / 1600])
            .collect();
        let rect = [[-370., -110., 740., 220.], [0., 0., W as f32, H as f32]];
        let art = Arc::new(Art {
            size: Extent3d {
                width: W as u32,
                height: H as u32,
                depth_or_array_layers: 1,
            },
            rects: vec![rect, rect],
        });
        Some(Self {
            nodes,
            links,
            grains,
            labels: 0,
            names,
            art,
            pixels,
            lit: None,
            lit_at: 0.,
            ending: None,
        })
    }

    pub(crate) fn layout(&self, out: &mut String, offset: f32) {
        out.push_str(r#","labels":["#);
        for (i, (text, x, y)) in self.names.iter().enumerate() {
            if i > 0 {
                out.push(',');
            }
            write!(
                out,
                r#"{{"text":{},"x":{x},"y":{},"lit":{}}}"#,
                quote(text),
                y + offset,
                self.lit == Some(i)
            )
            .unwrap();
        }
        out.push(']');
    }

    /// Light a one-based node. Zero marks the whole diagram as known.
    pub fn step(&mut self, index: usize, age: f32) {
        if index > self.nodes.len() {
            return;
        }
        let lit = index.checked_sub(1);
        for (i, node) in self.nodes.iter_mut().enumerate() {
            let active = lit == Some(i);
            node.known |= lit.is_none() || (self.lit == Some(i) && !active);
            let target = if active {
                LIT
            } else if node.known {
                KNOWN
            } else if node.lead {
                LEAD
            } else {
                QUIET
            };
            if node.to != target {
                node.from = node.level(age);
                node.to = target;
                node.since = age;
            }
        }
        self.lit = lit;
        if lit.is_some() {
            self.lit_at = age;
        }
    }

    /// Start the fade and restore the grains for the transition home.
    pub fn end(&mut self, age: f32) {
        self.ending.get_or_insert(age);
    }

    /// Write centred pre-spring targets. The first 640 slots belong to the loop.
    pub fn targets(&self, age: f32, out: &mut [[f32; 4]]) -> usize {
        let dt = self.ending.map_or(0., |end| (age - end).max(0.));
        let back = smooth(dt / HANDBACK);
        let extra = ((age - 0.31) / FADE).clamp(0., 1.) * (1. - dt / FADE).max(0.);
        let mut levels = [0.; MAX_NODES];
        for (i, node) in self.nodes.iter().enumerate() {
            levels[i] = node.level(age) * 0.9;
        }
        let count = out.len().min(self.grains.len());
        for (i, (row, &[x, y, weight, owner])) in
            out[..count].iter_mut().zip(&self.grains).enumerate()
        {
            if owner < 0. {
                *row = [x, y, 0., 0.];
                continue;
            }
            let k = owner as usize;
            let stagger = STAGGER * k as f32;
            let landed = stagger + 0.12 + LAND;
            let (motion, gain) = if age < landed {
                let delay = 0.12 * (i as f64 * 0.618).fract() as f32;
                let p = ((age - stagger - delay) / LAND).clamp(0., 1.);
                (1. - (1. - p).powi(3), 0.25 + 0.75 * p)
            } else {
                (1., (1. - smooth((age - landed + 0.05) / 0.45)).max(back))
            };
            let brightness = levels[k] * weight * gain * if i < LOOP { 1. } else { extra };
            *row = [x * motion, y * motion, brightness, 0.];
        }
        count
    }

    fn frame(&self, age: f32, viewport: Vec4, origin: [f32; 2], light: bool) -> [Vec4; FRAME_ROWS] {
        let mut frame = [[0.; 4]; FRAME_ROWS];
        let (gold, champ, hot) = if light {
            (
                [0.62, 0.40, 0.10, 0.],
                [0.70, 0.46, 0.12, 0.],
                [0.86, 0.45, 0.02, 1.],
            )
        } else {
            (
                [0.91, 0.69, 0.29, 0.],
                [1., 0.91, 0.64, 0.],
                [1., 0.975, 0.90, 0.],
            )
        };
        frame[0] = [viewport[0], viewport[1], viewport[2], origin[0]];
        frame[1] = hot;
        let (lines, sprites) = frame[2..].split_at_mut(MAX_ELEMENTS * 2);
        let dt = self.ending.map_or(0., |end| (age - end).max(0.));
        let out = 1. - smooth(dt / (1.2 * HANDBACK));
        for (k, node) in self.nodes.iter().enumerate() {
            let shown = smooth((age - (STAGGER * k as f32 + 0.12 + LAND) + 0.22) / 0.55);
            let fed = self.lit == Some(k) && self.links.iter().any(|link| link.to == k);
            let glow = node.glow(age - if fed { 0.42 } else { 0. });
            let lead = if node.lead { 0.08 } else { 0. };
            let rgb = color(gold, champ, 0.2 + lead, 0.);
            lines[2 * k] = color(
                rgb,
                hot,
                smooth((glow - 0.45) / 0.55),
                (0.5 + lead + 0.5 * glow) * out,
            );
            lines[2 * k + 1] = [shown, -1., 0., (0.08 + 0.75 * glow.powf(1.5)) * out];
        }
        for (i, link) in self.links.iter().enumerate() {
            let k = self.nodes.len() + i;
            let warm = self.nodes[link.to].known || (!link.arrow && self.nodes[link.from].known);
            let reverse = !link.arrow && self.lit == Some(link.from);
            let active = reverse || self.lit == Some(link.to);
            let run = if active {
                ((age - self.lit_at) / RUN).min(1.)
            } else {
                -1.
            };
            let shown =
                smooth((age - (STAGGER * link.from as f32 + 0.12 + LAND * 0.8) - 0.18) / 0.5);
            lines[2 * k] = color(
                gold,
                champ,
                if warm { 0.3 } else { 0. },
                if warm { 0.5 * out } else { 0.3 * out },
            );
            lines[2 * k + 1] = [shown, run, if reverse { 1. } else { 0. }, 0.1 * out];
        }
        sprites[..2].copy_from_slice(&self.art.rects[0]);
        sprites[2] = [out, self.nodes.len() as f32, 0., origin[1]];
        sprites[3..5].copy_from_slice(&self.art.rects[1]);
        let offset = if light { self.labels } else { 0 };
        for (k, sprite) in sprites[6..]
            .chunks_exact_mut(3)
            .take(self.labels)
            .enumerate()
        {
            let (i, opacity) = if let Some(node) = self.nodes.get(k) {
                let level = ((node.level(age) - QUIET) / (LIT - QUIET)).clamp(0., 1.);
                (k, 0.72 + 0.28 * level.powf(0.6))
            } else {
                (self.nodes.len() - 1, 0.68)
            };
            let shown = smooth((age - STAGGER * i as f32 - LAND - 0.25) / 0.45);
            sprite[..2].copy_from_slice(&self.art.rects[2 + offset + k]);
            sprite[2][0] = opacity * shown * (1. - dt / FADE).max(0.);
        }
        frame
    }
}

pub struct Layer {
    pipeline: RenderPipeline,
    group: BindGroup,
    frame: Buffer,
    atlas: Texture,
    art: Arc<Art>,
    pending_pixels: Option<Vec<u8>>,
}

impl Layer {
    /// Take the atlas pixels for the first draw. Later frames only need the texture.
    pub fn new(device: &Device, diagram: &mut Diagram) -> Self {
        let art = Arc::clone(&diagram.art);
        let atlas = device.create_texture(&TextureDescriptor {
            label: Some("Diagram atlas"),
            size: art.size,
            mip_level_count: 1,
            sample_count: 1,
            dimension: TextureDimension::D2,
            texture_binding_view_dimension: None,
            format: TextureFormat::Rgba8Unorm,
            usage: TextureUsages::TEXTURE_BINDING | TextureUsages::COPY_DST,
            view_formats: &[],
        });
        let sampler = device.create_sampler(&SamplerDescriptor {
            min_filter: FilterMode::Linear,
            mag_filter: FilterMode::Linear,
            ..Default::default()
        });
        let frame = device.create_buffer(&BufferDescriptor {
            label: Some("Diagram frame"),
            size: (16 * FRAME_ROWS) as u64,
            usage: BufferUsages::UNIFORM | BufferUsages::COPY_DST,
            mapped_at_creation: false,
        });
        let module = device.create_shader_module(ShaderModuleDescriptor {
            label: Some("Diagram"),
            source: ShaderSource::Wgsl(include_str!("diagram.wgsl").into()),
        });
        let pipeline = device.create_render_pipeline(&RenderPipelineDescriptor {
            label: Some("Diagram"),
            layout: None,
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
                entry_point: Some("ink"),
                targets: &[Some(ColorTargetState {
                    format: TextureFormat::Bgra8Unorm,
                    blend: Some(BlendState::PREMULTIPLIED_ALPHA_BLENDING),
                    write_mask: ColorWrites::ALL,
                })],
                compilation_options: Default::default(),
            }),
            multiview_mask: None,
            cache: None,
        });
        let view = atlas.create_view(&Default::default());
        let group = device.create_bind_group(&BindGroupDescriptor {
            label: Some("Diagram"),
            layout: &pipeline.get_bind_group_layout(0),
            entries: &[
                BindGroupEntry {
                    binding: 0,
                    resource: frame.as_entire_binding(),
                },
                BindGroupEntry {
                    binding: 1,
                    resource: BindingResource::TextureView(&view),
                },
                BindGroupEntry {
                    binding: 2,
                    resource: BindingResource::Sampler(&sampler),
                },
            ],
        });
        Self {
            pipeline,
            group,
            frame,
            atlas,
            art,
            pending_pixels: Some(std::mem::take(&mut diagram.pixels)),
        }
    }

    pub fn draw(
        &mut self,
        pass: &mut RenderPass<'_>,
        queue: &Queue,
        diagram: &Diagram,
        age: f32,
        viewport: Vec4,
        origin: [f32; 2],
        light: bool,
    ) {
        if !Arc::ptr_eq(&self.art, &diagram.art) {
            return;
        }
        if let Some(pixels) = self.pending_pixels.take() {
            queue.write_texture(
                self.atlas.as_image_copy(),
                &pixels,
                TexelCopyBufferLayout {
                    bytes_per_row: Some(self.art.size.width * 4),
                    ..Default::default()
                },
                self.art.size,
            );
        }
        queue.write_buffer(
            &self.frame,
            0,
            bytemuck::cast_slice(&diagram.frame(age, viewport, origin, light)),
        );
        pass.set_pipeline(&self.pipeline);
        pass.set_bind_group(0, &self.group, &[]);
        pass.draw(0..4, 0..1);
        pass.draw(0..4, 2..2 + diagram.labels as u32);
    }
}
