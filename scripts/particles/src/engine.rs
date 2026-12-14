//! v2 handles belong to one host thread. All buffers are disjoint and borrowed for one call.
//! Origins are physical pixels. Layout and hit tests use logical pixels relative to that origin.
use crate::{
    diagram::Diagram, gpu::Engine, json::Json, pack::Pack, presence::form_name, raster::*,
};
use std::{
    collections::HashMap,
    panic::{AssertUnwindSafe, catch_unwind},
    ptr, slice,
    time::Duration,
};
use wgpu::*;

pub(crate) struct EngineHandle {
    pub gpu: Engine,
    fraction: f64,
    offset: f32,
    // JSON commands use logical pixels. Native tick arguments use physical pixels.
    pub(crate) origin: Option<[f32; 2]>,
    wide: Option<bool>,
    turns: HashMap<String, usize>,
    mapped: Option<(String, usize)>,
    output: Option<(TextureView, Buffer)>,
}

pub(crate) unsafe fn input<'a>(data: *const u8, len: usize) -> Option<&'a [u8]> {
    if len == 0 {
        return Some(&[]);
    }
    if data.is_null() || len > 1024 * 1024 {
        return None;
    }
    Some(unsafe { slice::from_raw_parts(data, len) })
}

impl EngineHandle {
    pub(crate) fn new(
        instance: &Instance,
        surface: Option<&Surface>,
        manifest: &[u8],
    ) -> Option<Self> {
        let custom = if manifest.is_empty() {
            Json::Null
        } else {
            Json::parse(manifest)?
        };
        let pack = Pack::new(custom)?;
        let mut gpu = Engine::create(instance, surface.map(|s| (s, 1, 1)), false, false, false);
        gpu.pack(pack);
        Some(Self {
            gpu,
            fraction: 0.,
            offset: 0.,
            origin: None,
            wide: None,
            turns: HashMap::new(),
            mapped: None,
            output: None,
        })
    }

    pub(crate) fn command(&mut self, bytes: &[u8]) -> Option<()> {
        let cmd = Json::parse(bytes)?;
        let key = cmd["cmd"].text()?;
        let value = &cmd["value"];
        let name = || cmd[key].text().or(value.text());
        let index = || cmd["index"].uint().or(value.uint()).map(|i| i as usize);
        let g = &mut self.gpu;
        let tick = g.time.tick + 1;
        match key {
            "state" | "activity" | "form" => {
                let key_name = name()?;
                if key == "activity" && !g.presence.pack.maps_activity(key_name) {
                    self.mapped = None;
                    g.presence.select(&format!("activity {key_name}"), tick);
                    return Some(());
                }
                let turn = self.turns.get(key_name).copied().unwrap_or(0);
                let target = if key == "form" {
                    key_name
                } else {
                    g.presence.pack.state(key_name, turn)
                };
                form_name(target)?;
                let target = target.to_owned();
                self.mapped = (key != "form").then(|| (key_name.to_owned(), turn));
                if target != key_name {
                    self.turns.insert(key_name.to_owned(), turn + 1);
                }
                g.presence.select(&target, tick);
            }
            "manifest" => {
                let custom = take(cmd, "manifest")?;
                let pack = Pack::new(match custom {
                    Json::Str(s) => Json::parse(s.as_bytes())?,
                    v => v,
                })?;
                if let Some((key, turn)) = &self.mapped {
                    let target = pack.state(key, *turn);
                    if target != g.presence.pack.state(key, *turn) {
                        form_name(target)?;
                        g.presence.select(target, tick);
                    }
                }
                g.pack(pack);
                self.turns.clear();
            }
            "mic_rms" => g.time.mic(value.number().or(cmd[key].number())?.max(0.)),
            "speech_level" => g.time.level(value.number().or(cmd[key].number())?),
            "light" => g.presence.light = value.flag()?,
            "theme" => {
                g.presence.light = match name()? {
                    "light" => true,
                    "dark" => false,
                    _ => return None,
                }
            }
            "roster" => g.roster(cmd["planets"].list().or(value.list())?)?,
            "orrery" => {
                let open = cmd["open"].flag().or(value.flag())?;
                if cmd["crescent"] != Json::Null {
                    g.time.want_crescent = cmd["crescent"].flag()?;
                }
                g.time.opened = open;
            }
            "open" => g.time.opened = true,
            "close" => g.time.opened = false,
            "family" => g.time.family = value.flag()?,
            "colors" => {
                g.time.family = match name()? {
                    "family" => true,
                    "gold" => false,
                    _ => return None,
                }
            }
            "hover" => {
                let i = if cmd["index"] != Json::Null {
                    &cmd["index"]
                } else {
                    value
                };
                g.time.hover = if *i == Json::Null || i.number() == Some(-1.) {
                    None
                } else {
                    Some(index().filter(|i| *i < g.time.orbit.len())?)
                };
            }
            "throw" | "comet" | "bang" | "return" => {
                let i = index().filter(|i| *i < g.time.orbit.len())?;
                if matches!(key, "throw" | "comet") && g.time.open() != 1. {
                    return None;
                }
                if key == "bang" {
                    self.mapped = None;
                }
                g.planet_event(key, i);
            }
            "rest_y" => g.rest_y = value.number().or(cmd[key].number())?,
            "loop_scale" => g.loop_scale = value.number().or(cmd[key].number())?.clamp(0.1, 2.),
            "form_y" => g.form_y = value.number().or(cmd[key].number())?,
            "orbit_y" => g.time.orbit.y = value.number().or(cmd[key].number())?,
            "orbit_fit" => g.time.orbit.set_fit(&cmd, g.time.open() > 0.)?,
            "origin" => {
                self.origin = match (&cmd["x"], &cmd["y"]) {
                    (Json::Null, Json::Null) => None,
                    (x, y) => {
                        let origin = [x.number()?, y.number()?];
                        origin.iter().all(|v| v.is_finite()).then_some(())?;
                        Some(origin)
                    }
                };
            }
            "carry" => {
                let (x, y) = (cmd["x"].number()?, cmd["y"].number()?);
                if !x.is_finite() || !y.is_finite() {
                    return None;
                }
                g.carry(x, y)
            }
            "offset_y" => self.offset = value.number().or(cmd[key].number())?,
            "viewport" => {
                self.wide = match name()? {
                    "compact" => Some(false),
                    "wide" => Some(true),
                    "auto" => None,
                    _ => return None,
                }
            }
            "frame" => {
                let w = cmd["width"].number()?;
                let h = cmd["height"].number()?;
                if !(48.0..=736.).contains(&w) || !(48.0..=240.).contains(&h) {
                    return None;
                }
                self.mapped = None;
                g.presence.card = [w, h];
                g.presence.select("frame", tick)
            }
            "diagram" => {
                let diagram = if cmd["plan"] != Json::Null {
                    Diagram::from_plan(&cmd["plan"])?
                } else if let Some(path) = cmd["path"].text() {
                    let file = std::fs::File::open(path).ok()?;
                    let meta = file.metadata().ok()?;
                    if !meta.is_file() || meta.len() > 32 * 1024 * 1024 {
                        return None;
                    }
                    use std::io::Read;
                    let mut data = Vec::new();
                    file.take(32 * 1024 * 1024).read_to_end(&mut data).ok()?;
                    Diagram::decode(&data)?
                } else {
                    Diagram::new()
                };
                self.mapped = None;
                g.diagram(diagram);
            }
            "step" => g.presence.diagram.step(index()?, g.presence.age(tick)),
            "clear" => {
                self.mapped = None;
                g.presence.diagram.end(g.presence.age(tick));
                g.presence.close = Some(tick);
            }
            _ if cmd["optional"] == Json::Bool(true) => {
                eprintln!("Rook ignored unsupported optional command {key:?}");
            }
            _ => return None,
        }
        Some(())
    }

    fn visible(&self) -> bool {
        self.gpu.time.open() > 0. && self.gpu.presence.name != "render"
    }
    pub(crate) fn hit(&self, x: f32, y: f32) -> i32 {
        let g = &self.gpu;
        if !self.visible() || g.time.open() != 1. {
            return -1;
        }
        g.time
            .orbit
            .hit(x, y - self.offset)
            .map_or(-1, |i| i as i32)
    }
    pub(crate) fn layout(&self) -> String {
        let g = &self.gpu;
        let t = &g.time;
        let p = &g.presence;
        let wide = self.wide.unwrap_or(self.visible() || p.wide());
        let hover = t.hover.map_or(-1, |n| n as i32);
        let fit = t.orbit.fit();
        let mut out = format!(
            r#"{{"capabilities":["orbit_fit","orbit_fit_v2","origin","carry"],"form":"{}","wide":{wide},"compact":{},"active":{},"open":{:.6},"closing":{},"hover":{hover},"offset_y":{},"orbit_x":{},"orbit_y":{},"orbit_scale":{},"orbit_flip":{},"planets":["#,
            p.name,
            !wide,
            p.active() || self.visible(),
            t.open(),
            t.closing,
            self.offset,
            fit.x,
            f64::from(t.orbit.y) + fit.y,
            fit.scale,
            fit.sign < 0.
        );
        if self.visible() {
            let fold_y = if p.name == "loop" { g.rest_y } else { p.form_y };
            t.orbit
                .layout(&mut out, t.open(), t.closing, self.offset, fold_y);
        }
        out.push(']');
        if p.name == "render" {
            p.diagram.layout(&mut out, self.offset);
        }
        out.push('}');
        out
    }

    pub(crate) unsafe fn write_layout(&self, out: *mut u8, cap: usize, len: *mut usize) -> bool {
        if out.is_null() && len.is_null() {
            return cap == 0;
        }
        let data = self.layout();
        if !len.is_null() {
            unsafe { len.write_unaligned(data.len()) }
        }
        if out.is_null() {
            return cap == 0;
        }
        if cap < data.len() {
            return false;
        }
        unsafe { ptr::copy_nonoverlapping(data.as_ptr(), out, data.len()) }
        true
    }

    pub(crate) fn tick(
        &mut self,
        dt: f32,
        out: Option<&TextureView>,
        scale: f32,
        cx: f32,
        cy: f32,
    ) -> bool {
        if !(0.0..=60.).contains(&dt)
            || (out.is_some()
                && (!scale.is_finite()
                    || scale <= 0.
                    || scale > 32.
                    || !cx.is_finite()
                    || !cy.is_finite()))
        {
            return false;
        }
        self.fraction += f64::from(dt) * 60.;
        let n = (self.fraction + 1e-6).floor() as u32;
        self.fraction -= n as f64;
        let origin = Some([cx, cy + self.offset * scale]);
        let readback = self.output.as_ref().map(|(_, buffer)| buffer);
        for remaining in (1..=n).rev() {
            self.gpu.time.step();
            self.gpu.render(
                if remaining == 1 { out } else { None },
                scale,
                1,
                None,
                origin,
                readback,
            );
        }
        if n == 0 && out.is_some() {
            self.gpu.render(out, scale, 0, None, origin, readback)
        }
        true
    }

    fn pixels(
        &mut self,
        dt: f32,
        width: u32,
        height: u32,
        scale: f32,
        cx: f32,
        cy: f32,
        out: &mut [u8],
    ) -> bool {
        let stride = (width * 4).next_multiple_of(COPY_BYTES_PER_ROW_ALIGNMENT);
        let size = u64::from(stride) * u64::from(height);
        if self
            .output
            .as_ref()
            .is_none_or(|(v, _)| (v.texture().width(), v.texture().height()) != (width, height))
        {
            let device = &self.gpu.device;
            self.output = Some((
                texture(
                    device,
                    width,
                    height,
                    OUTPUT,
                    TextureUsages::RENDER_ATTACHMENT | TextureUsages::COPY_SRC,
                )
                .create_view(&Default::default()),
                device.create_buffer(&BufferDescriptor {
                    label: None,
                    size,
                    usage: BufferUsages::COPY_DST | BufferUsages::MAP_READ,
                    mapped_at_creation: false,
                }),
            ));
        }
        let view = self.output.as_ref().unwrap().0.clone();
        if !self.tick(dt, Some(&view), scale, cx, cy) {
            return false;
        }
        let (_, read) = self.output.as_ref().unwrap();
        read.map_async(MapMode::Read, .., |_| {});
        let ok = self
            .gpu
            .device
            .poll(PollType::Wait {
                submission_index: None,
                timeout: Some(Duration::from_secs(2)),
            })
            .is_ok();
        let copied = ok
            && if let Ok(data) = read.get_mapped_range(..) {
                if stride == width * 4 {
                    out.copy_from_slice(&data[..out.len()]);
                } else {
                    for (dst, src) in out
                        .chunks_exact_mut(width as usize * 4)
                        .zip(data.chunks_exact(stride as usize))
                    {
                        dst.copy_from_slice(&src[..dst.len()]);
                    }
                }
                true
            } else {
                false
            };
        read.unmap();
        copied
    }
}

fn take(value: Json, key: &str) -> Option<Json> {
    let Json::Object(items) = value else {
        return None;
    };
    Some(items.into_iter().rev().find(|(k, _)| k == key)?.1)
}

#[unsafe(no_mangle)]
unsafe extern "C" fn rook_engine_new(data: *const u8, len: usize) -> *mut EngineHandle {
    catch_unwind(|| {
        let h = EngineHandle::new(&instance(), None, unsafe { input(data, len) }?)?;
        Some(Box::into_raw(Box::new(h)))
    })
    .ok()
    .flatten()
    .unwrap_or_default()
}

#[unsafe(no_mangle)]
unsafe extern "C" fn rook_engine_free(h: *mut EngineHandle) {
    if !h.is_null() {
        let _ = catch_unwind(AssertUnwindSafe(|| drop(unsafe { Box::from_raw(h) })));
    }
}

#[unsafe(no_mangle)]
pub(crate) unsafe extern "C" fn rook_engine_command(
    h: *mut EngineHandle,
    data: *const u8,
    len: usize,
) -> bool {
    catch_unwind(AssertUnwindSafe(|| unsafe {
        h.as_mut()?.command(input(data, len)?)
    }))
    .ok()
    .flatten()
    .is_some()
}

#[unsafe(no_mangle)]
pub(crate) unsafe extern "C" fn rook_engine_hit_test(h: *mut EngineHandle, x: f32, y: f32) -> i32 {
    catch_unwind(AssertUnwindSafe(|| {
        unsafe { h.as_ref() }.map_or(-1, |h| h.hit(x, y))
    }))
    .unwrap_or(-1)
}

#[unsafe(no_mangle)]
unsafe extern "C" fn rook_engine_layout(
    h: *mut EngineHandle,
    out: *mut u8,
    cap: usize,
    len: *mut usize,
) -> bool {
    catch_unwind(AssertUnwindSafe(|| unsafe {
        h.as_ref().is_some_and(|h| h.write_layout(out, cap, len))
    }))
    .unwrap_or(false)
}

#[unsafe(no_mangle)]
unsafe extern "C" fn rook_engine_step_render_rgba(
    h: *mut EngineHandle,
    dt: f32,
    width: u32,
    height: u32,
    scale: f32,
    cx: f32,
    cy: f32,
    pixels: *mut u8,
    size: usize,
    layout: *mut u8,
    cap: usize,
    len: *mut usize,
) -> bool {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(h) = (unsafe { h.as_mut() }) else {
            return false;
        };
        let ok = if width == 0 {
            h.tick(dt, None, 1., 0., 0.)
        } else {
            if width > 8192 || height == 0 || height > 8192 || pixels.is_null() {
                return false;
            }
            let bytes = width as usize * height as usize * 4;
            if size < bytes {
                return false;
            }
            h.pixels(dt, width, height, scale, cx, cy, unsafe {
                slice::from_raw_parts_mut(pixels, bytes)
            })
        };
        ok && unsafe { h.write_layout(layout, cap, len) }
    }))
    .unwrap_or(false)
}

#[cfg(test)]
#[path = "engine_tests.rs"]
mod tests;
