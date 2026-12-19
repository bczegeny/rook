//! v2 handles belong to one host thread. All buffers are disjoint and borrowed for one call.
//! Origins are physical pixels. Layout and hit tests use logical pixels relative to that origin.
use crate::{
    Orbit,
    diagram::Diagram,
    gpu::{Effect, Engine},
    json::Json,
    orbit::{Fit, ThreadSpec},
    pack::Pack,
    presence::form_name,
    raster::*,
};
use std::{
    collections::{HashMap, VecDeque},
    panic::{AssertUnwindSafe, catch_unwind},
    ptr, slice,
    sync::{
        Arc,
        atomic::{AtomicBool, Ordering},
    },
    time::Duration,
};
use wgpu::*;

#[derive(Clone, PartialEq)]
enum Selection {
    Named(&'static str, String),
    Frame([f32; 2]),
    Diagram(Json),
}

fn frame_size(v: &Json) -> Option<[f32; 2]> {
    let (w, h) = (v["width"].number()?, v["height"].number()?);
    ((48.0..=736.).contains(&w) && (48.0..=240.).contains(&h)).then_some([w, h])
}

fn point(v: &Json) -> Option<[f32; 2]> {
    Some([v["x"].number()?, v["y"].number()?])
}

fn valid_view(scale: f32, cx: f32, cy: f32) -> bool {
    scale > 0. && scale <= 32. && cx.is_finite() && cy.is_finite()
}

fn viewport(value: &str) -> Option<Option<bool>> {
    match value {
        "compact" => Some(Some(false)),
        "wide" => Some(Some(true)),
        "auto" => Some(None),
        _ => None,
    }
}

#[derive(Clone, Copy)]
pub(crate) enum SceneMode {
    Overlay,
    Peek,
    Panel,
    Companion,
}

struct Bounds {
    tether: [f32; 2],
    carry: [f32; 2],
}

struct SceneSnapshot<'a> {
    revision: u64,
    mode: SceneMode,
    bounds: Bounds,
    orbit_fit: [Fit; 2],
    rest_y: f32,
    form_y: f32,
    orbit_y: f32,
    loop_scale: f32,
    offset_y: f32,
    viewport: Option<bool>,
    origin: Option<[f32; 2]>,
    voice: Option<Selection>,
    level: Option<f32>,
    rms: Option<f32>,
    threads: Vec<ThreadSpec>,
    want_open: bool,
    crescent: bool,
    hovered_thread_id: Option<&'a str>,
    light: bool,
    family: bool,
    reduced_motion: bool,
}

impl<'a> SceneSnapshot<'a> {
    fn parse(cmd: &'a Json, revision: u64) -> Option<Self> {
        let bounds = &cmd["bounds"];
        let voice = &cmd["voice"];
        let orrery = &cmd["orrery"];
        if [bounds, voice, orrery, &cmd["orbit_fit"]]
            .iter()
            .any(|v| !matches!(v, Json::Object(_) | Json::Null))
        {
            return None;
        }
        let number = |v: &Json, default| {
            if *v == Json::Null {
                Some(default)
            } else {
                v.number()
            }
        };
        let flag = |v: &Json| {
            if *v == Json::Null {
                Some(false)
            } else {
                v.flag()
            }
        };
        let pair = |v: &Json| {
            if *v == Json::Null {
                Some(None)
            } else {
                point(v).map(Some)
            }
        };
        let sample = |v: &Json| {
            if *v == Json::Null {
                Some(None)
            } else {
                v.number().map(Some)
            }
        };
        let drag = &bounds["drag"];
        let tether = match &drag["state"] {
            Json::Null if *drag == Json::Null => [0.; 2],
            Json::Str(state) => match state.as_str() {
                "idle" | "free" | "settling" => [0.; 2],
                "tether" => [drag["dx"].number()?, drag["dy"].number()?],
                _ => return None,
            },
            _ => return None,
        };
        number(&bounds["x"], 0.)?;
        number(&bounds["y"], 0.)?;
        pair(&bounds["anchor"])?;
        if number(&bounds["width"], 0.)? < 0. || number(&bounds["height"], 0.)? < 0. {
            return None;
        }
        let threads = match &cmd["threads"] {
            Json::Null => &[][..],
            v => v.list()?,
        };
        let selection = if voice["diagram"] != Json::Null {
            let diagram = &voice["diagram"];
            if !matches!(diagram, Json::Object(_)) {
                return None;
            }
            Some(Selection::Diagram(diagram.clone()))
        } else if voice["frame"] != Json::Null {
            Some(Selection::Frame(frame_size(&voice["frame"])?))
        } else {
            let key = ["form", "activity", "state"]
                .into_iter()
                .find(|k| voice[*k] != Json::Null);
            match key {
                Some(k) => Some(Selection::Named(k, voice[k].text()?.to_owned())),
                None if flag(&voice["keep"])? => None,
                None => Some(Selection::Named("state", "rest".into())),
            }
        };
        let loop_scale = number(&cmd["loop_scale"], 1.)?;
        if !(0.1..=2.).contains(&loop_scale) {
            return None;
        }
        Some(Self {
            revision,
            mode: match &cmd["mode"] {
                Json::Null => SceneMode::Overlay,
                v => match v.text()? {
                    "overlay" => SceneMode::Overlay,
                    "peek" => SceneMode::Peek,
                    "panel" => SceneMode::Panel,
                    "companion" => SceneMode::Companion,
                    _ => return None,
                },
            },
            bounds: Bounds {
                tether,
                carry: pair(&bounds["carry"])?.unwrap_or_default(),
            },
            orbit_fit: Orbit::parse_fit(&cmd["orbit_fit"])?,
            rest_y: number(&cmd["rest_y"], 0.)?,
            form_y: number(&cmd["form_y"], 0.)?,
            orbit_y: number(&cmd["orbit_y"], 0.)?,
            loop_scale,
            offset_y: number(&cmd["offset_y"], 0.)?,
            viewport: if cmd["viewport"] == Json::Null {
                None
            } else {
                viewport(cmd["viewport"].text()?)?
            },
            origin: pair(&cmd["origin"])?,
            voice: selection,
            level: sample(&voice["level"])?,
            rms: sample(&voice["rms"])?,
            threads: ThreadSpec::parse(threads, false)?,
            want_open: flag(&orrery["want_open"])?,
            crescent: flag(&orrery["crescent"])?,
            hovered_thread_id: match &orrery["hovered_thread_id"] {
                Json::Null => None,
                v => Some(v.text()?),
            },
            light: match &cmd["theme"] {
                Json::Null => false,
                v => match v.text()? {
                    "light" => true,
                    "dark" => false,
                    _ => return None,
                },
            },
            family: match &cmd["colors"] {
                Json::Null => false,
                v => match v.text()? {
                    "family" => true,
                    "gold" => false,
                    _ => return None,
                },
            },
            reduced_motion: flag(&cmd["reduced_motion"])?,
        })
    }
}

const EVENT_HISTORY: usize = 256;
const PENDING_TICKS: u64 = 240;

struct PendingEffect {
    event: EffectEvent,
    queued_tick: u64,
}

enum EffectEvent {
    Launch { event_id: u64, thread_id: String },
    Send { event_id: u64, thread_id: String },
    Report { event_id: u64, thread_id: String },
    Complete { event_id: u64, thread_id: String },
    Shimmer { event_id: u64, kind: Effect },
}

impl EffectEvent {
    fn parse(cmd: &Json) -> Option<Option<Self>> {
        let event_id = cmd["event_id"].uint64()?;
        let thread = || {
            cmd["thread_id"]
                .text()
                .filter(|s| !s.is_empty() && s.len() <= 800)
                .map(str::to_owned)
        };
        let effect = cmd["effect"].text().or(cmd["kind"].text())?;
        Some(Some(match effect {
            "launch" => Self::Launch {
                event_id,
                thread_id: thread()?,
            },
            "send" => Self::Send {
                event_id,
                thread_id: thread()?,
            },
            "report" => Self::Report {
                event_id,
                thread_id: thread()?,
            },
            "complete" => Self::Complete {
                event_id,
                thread_id: thread()?,
            },
            "shimmer" if cmd["kind"].text() == Some("containment_break") => Self::Shimmer {
                event_id,
                kind: Effect::ContainmentBreak,
            },
            _ => {
                eprintln!(
                    "Rook ignored unsupported effect {effect:?} ({:?})",
                    cmd["kind"].text()
                );
                return Some(None);
            }
        }))
    }

    fn id(&self) -> u64 {
        match self {
            Self::Launch { event_id, .. }
            | Self::Send { event_id, .. }
            | Self::Report { event_id, .. }
            | Self::Complete { event_id, .. }
            | Self::Shimmer { event_id, .. } => *event_id,
        }
    }

    fn thread(&self) -> Option<&str> {
        match self {
            Self::Launch { thread_id, .. }
            | Self::Send { thread_id, .. }
            | Self::Report { thread_id, .. }
            | Self::Complete { thread_id, .. } => Some(thread_id),
            Self::Shimmer { .. } => None,
        }
    }
}

#[derive(Default)]
struct Output {
    view: Option<TextureView>,
    size: [u32; 2],
    sync: Option<Buffer>,
    staging: [Slot; 2],
    serial: u64,
    delivered: u64,
    allocations: usize,
    #[cfg(test)]
    waits: usize,
}

#[derive(Default)]
struct Slot {
    buffer: Option<Buffer>,
    ready: Arc<AtomicBool>,
    failed: Arc<AtomicBool>,
    pending: Option<PendingFrame>,
}

struct PendingFrame {
    serial: u64,
    width: u32,
    height: u32,
    layout: String,
}

impl Output {
    fn poll(&mut self, device: &Device, mode: PollType) -> bool {
        #[cfg(test)]
        if matches!(mode, PollType::Wait { .. }) {
            self.waits += 1;
        }
        device.poll(mode).is_ok()
    }

    fn view(&mut self, device: &Device, width: u32, height: u32) -> TextureView {
        if width > self.size[0] || height > self.size[1] {
            self.size = grow(self.size.map(|n| n.max(1024)), width, height);
            self.view = Some(
                texture(
                    device,
                    self.size[0],
                    self.size[1],
                    OUTPUT,
                    TextureUsages::RENDER_ATTACHMENT | TextureUsages::COPY_SRC,
                )
                .create_view(&Default::default()),
            );
            self.allocations += 1;
        }
        self.view.as_ref().unwrap().clone()
    }

    fn buffer(&mut self, device: &Device, slot: Option<usize>) -> Buffer {
        let buffer = match slot {
            None => &mut self.sync,
            Some(i) => &mut self.staging[i].buffer,
        };
        let size = u64::from(self.size[0]) * u64::from(self.size[1]) * 4;
        if buffer.as_ref().is_none_or(|b| b.size() < size) {
            *buffer = Some(device.create_buffer(&BufferDescriptor {
                label: Some("Rook readback"),
                size,
                usage: BufferUsages::COPY_DST | BufferUsages::MAP_READ,
                mapped_at_creation: false,
            }));
            self.allocations += 1;
        }
        buffer.as_ref().unwrap().clone()
    }
}

fn mapped_pixels(read: &Buffer, width: u32, height: u32, out: &mut [u8]) -> bool {
    let row = width as usize * 4;
    let stride = row.next_multiple_of(COPY_BYTES_PER_ROW_ALIGNMENT as usize);
    let Ok(data) = read.get_mapped_range(..stride as u64 * height as u64) else {
        return false;
    };
    if row == stride {
        out.copy_from_slice(&data);
    } else {
        for (dst, src) in out.chunks_exact_mut(row).zip(data.chunks_exact(stride)) {
            dst.copy_from_slice(&src[..row]);
        }
    }
    true
}

pub(crate) struct EngineHandle {
    pub gpu: Engine,
    revision: Option<u64>,
    selection: Option<Selection>,
    threads: Option<Vec<ThreadSpec>>,
    pending: VecDeque<PendingEffect>,
    recent: VecDeque<u64>,
    fraction: f64,
    offset: f32,
    // JSON commands use logical pixels. Native tick arguments use physical pixels.
    pub(crate) origin: Option<[f32; 2]>,
    wide: Option<bool>,
    turns: HashMap<String, usize>,
    mapped: Option<(String, usize)>,
    output: Output,
    pending_layout: Option<String>,
    #[cfg(target_os = "linux")]
    dmabuf: Option<crate::dmabuf::Pool>,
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
            #[cfg(target_os = "linux")]
            dmabuf: crate::dmabuf::Pool::new(&gpu.device),
            gpu,
            revision: None,
            selection: None,
            threads: None,
            pending: VecDeque::new(),
            recent: VecDeque::new(),
            fraction: 0.,
            offset: 0.,
            origin: None,
            wide: None,
            turns: HashMap::new(),
            mapped: None,
            output: Output::default(),
            pending_layout: None,
        })
    }

    fn select(&mut self, selection: Selection, force: bool) -> Option<()> {
        if !force && self.selection.as_ref() == Some(&selection) {
            return Some(());
        }
        let g = &mut self.gpu;
        let tick = g.time.tick + 1;
        match &selection {
            Selection::Named(key, key_name) => {
                let (key, key_name) = (*key, key_name.as_str());
                if key == "activity" && !g.presence.pack.maps_activity(key_name) {
                    self.mapped = None;
                    g.presence.select(&format!("activity {key_name}"), tick);
                    self.selection = Some(selection);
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
            Selection::Frame(size) => {
                self.mapped = None;
                g.presence.card = *size;
                g.presence.select("frame", tick);
            }
            Selection::Diagram(diagram) => {
                let diagram = if diagram["plan"] != Json::Null {
                    Diagram::from_plan(&diagram["plan"])?
                } else if let Some(path) = diagram["path"].text() {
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
        }
        self.selection = Some(selection);
        Some(())
    }

    fn replace_roster(&mut self, threads: &[ThreadSpec]) {
        let next = self.gpu.prepare_roster(threads);
        let old = &self.gpu.time.orbit;
        self.pending.retain(|PendingEffect { event, .. }| {
            event
                .thread()
                .is_none_or(|id| old.thread_index(id).is_none() || next.thread_index(id).is_some())
        });
        self.gpu.roster(next);
    }

    fn snapshot(&mut self, mut scene: SceneSnapshot) -> Option<()> {
        let panel = matches!(scene.mode, SceneMode::Panel);
        if panel {
            scene.want_open = false;
            scene.crescent = false;
            scene.threads.clear();
        }
        // Prepare every fallible change before publishing any part of this revision.
        if let Some(voice) = scene.voice {
            let p = &self.gpu.presence;
            let closing =
                p.close.is_some() && matches!(&voice, Selection::Named("state", s) if s == "rest");
            if !closing {
                self.select(voice, !scene.want_open && p.name == "send_genesis")?;
            }
        }
        if panel {
            // The Panel owns the task list. Never fold a previous orbit across its header.
            self.gpu.time.progress = 0.;
            self.gpu.time.closing = false;
            self.pending.clear();
        }
        if self.threads.as_ref() != Some(&scene.threads) {
            self.replace_roster(&scene.threads);
            self.threads = Some(scene.threads);
        }
        let g = &mut self.gpu;
        let t = &mut g.time;
        t.orbit.apply_fit(scene.orbit_fit, t.open() > 0.);
        t.orbit.y = scene.orbit_y;
        t.opened = scene.want_open;
        t.want_crescent = scene.crescent;
        if t.koi_continuous && t.orbit.crescent != t.want_crescent {
            t.orbit.set_crescent(t.want_crescent);
        }
        t.hover = scene
            .hovered_thread_id
            .and_then(|id| t.orbit.thread_index(id));
        t.family = scene.family;
        if let Some(rms) = scene.rms {
            t.mic(rms.max(0.));
        }
        if let Some(level) = scene.level {
            t.level(level);
        }
        g.rest_y = scene.rest_y;
        g.form_y = scene.form_y;
        g.loop_scale = scene.loop_scale;
        g.presence.light = scene.light;
        g.reduced_motion = scene.reduced_motion;
        g.scene_mode = scene.mode as u32;
        g.tether = scene.bounds.tether;
        let [dx, dy] = scene.bounds.carry;
        if dx != 0. || dy != 0. {
            g.carry(dx, dy);
        }
        // The native surface owns the origin until the host supplies an explicit override.
        if let Some(origin) = scene.origin {
            self.origin = Some(origin);
        }
        self.offset = scene.offset_y;
        self.wide = scene.viewport;
        self.revision = Some(scene.revision);
        self.fire_pending();
        Some(())
    }

    fn effect(&mut self, event: EffectEvent) -> Option<()> {
        let id = event.id();
        if self.recent.contains(&id) || self.pending.iter().any(|e| e.event.id() == id) {
            return Some(());
        }
        if let EffectEvent::Shimmer { kind, .. } = event {
            self.gpu.start_effect(kind);
        } else {
            if self.pending.len() >= EVENT_HISTORY {
                return None;
            }
            self.pending.push_back(PendingEffect {
                event,
                queued_tick: self.gpu.time.tick,
            });
            self.fire_pending();
        }
        if self.recent.len() == EVENT_HISTORY {
            self.recent.pop_front();
        }
        self.recent.push_back(id);
        Some(())
    }

    fn fire_pending(&mut self) {
        let g = &mut self.gpu;
        let opened = g.time.opened;
        self.pending.retain(|pending| {
            let event = &pending.event;
            if g.scene_mode == SceneMode::Panel as u32
                || g.time.tick - pending.queued_tick >= PENDING_TICKS
                || !opened && matches!(event, EffectEvent::Send { .. } | EffectEvent::Report { .. })
            {
                return false;
            }
            let Some(index) = event.thread().and_then(|id| g.time.orbit.thread_index(id)) else {
                return true;
            };
            match event {
                EffectEvent::Launch { .. } => {
                    if g.time.orbit.crescent != g.time.want_crescent {
                        return true;
                    }
                    self.mapped = None;
                    g.planet_event("bang", index);
                }
                EffectEvent::Send { .. } => {
                    if g.time.open() != 1.
                        || g.time.orbit.crescent != g.time.want_crescent
                        || g.throws
                            .last()
                            .is_some_and(|&(_, tick, inbound)| !inbound && tick == g.time.tick)
                    {
                        return true;
                    }
                    g.send(index);
                }
                EffectEvent::Report { .. } => {
                    if g.time.open() <= 0.05 || g.time.orbit.crescent != g.time.want_crescent {
                        return true;
                    }
                    g.report(index);
                }
                EffectEvent::Complete { .. } => g.planet_event("return", index),
                EffectEvent::Shimmer { .. } => unreachable!(),
            }
            false
        });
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
            "snapshot" => {
                let revision = cmd["revision"].uint64()?;
                if self.revision.is_none_or(|old| revision > old) {
                    self.snapshot(SceneSnapshot::parse(&cmd, revision)?)?;
                }
            }
            "effect" => {
                if let Some(event) = EffectEvent::parse(&cmd)? {
                    self.effect(event)?;
                }
            }
            "shimmer" => g.start_effect(Effect::ContainmentBreak),
            "state" | "activity" | "form" => {
                let key = match key {
                    "state" => "state",
                    "activity" => "activity",
                    _ => "form",
                };
                self.select(Selection::Named(key, name()?.to_owned()), true)?;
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
            "loop_style" => g.loop_style(name()?)?,
            "theme" => {
                g.presence.light = match name()? {
                    "light" => true,
                    "dark" => false,
                    _ => return None,
                }
            }
            "roster" => {
                let planets = cmd["planets"].list().or(value.list())?;
                let threads = ThreadSpec::parse(planets, true)?;
                if g.scene_mode == SceneMode::Panel as u32 {
                    return Some(());
                }
                self.replace_roster(&threads);
                self.threads = None;
                self.fire_pending();
            }
            "orrery" | "close" => {
                let open = key != "close" && cmd["open"].flag().or(value.flag())?;
                if key == "orrery" && cmd["crescent"] != Json::Null {
                    g.time.want_crescent = cmd["crescent"].flag()?;
                    if g.time.koi_continuous && g.time.orbit.crescent != g.time.want_crescent {
                        g.time.orbit.set_crescent(g.time.want_crescent);
                    }
                }
                g.time.opened = open && g.scene_mode != SceneMode::Panel as u32;
                if !open {
                    self.pending
                        .retain(|e| !matches!(e.event, EffectEvent::Send { .. }));
                }
            }
            "open" => g.time.opened = g.scene_mode != SceneMode::Panel as u32,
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
            "throw" | "comet" | "report" | "bang" | "return" => {
                let i = index().filter(|i| *i < g.time.orbit.len())?;
                if matches!(key, "throw" | "comet") && g.time.open() != 1. {
                    return None;
                }
                if key == "report" && g.time.open() <= 0.05 {
                    return None;
                }
                if key == "bang" {
                    self.selection = None;
                    self.mapped = None;
                }
                g.planet_event(key, i);
            }
            "rest_y" => g.rest_y = value.number().or(cmd[key].number())?,
            "loop_scale" => g.loop_scale = value.number().or(cmd[key].number())?.clamp(0.1, 2.),
            "form_y" => g.form_y = value.number().or(cmd[key].number())?,
            "orbit_y" => g.time.orbit.y = value.number().or(cmd[key].number())?,
            "orbit_fit" | "orbit_fit2" => g.time.orbit.set_fit(&cmd, g.time.open() > 0.)?,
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
            "viewport" => self.wide = viewport(name()?)?,
            "frame" => self.select(Selection::Frame(frame_size(&cmd)?), true)?,
            "diagram" => self.select(Selection::Diagram(cmd), true)?,
            "step" => g.presence.diagram.step(index()?, g.presence.age(tick)),
            "clear" => {
                self.selection = None;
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
        if g.presence.pack.is_koi() {
            return g.koi.hit(x, y - self.offset).map_or(-1, |i| i as i32);
        }
        g.time
            .orbit
            .hit(x, y - self.offset)
            .map_or(-1, |i| i as i32)
    }
    pub(crate) unsafe fn hit_thread(&self, x: f32, y: f32, out: *mut u8, cap: usize) -> usize {
        let Ok(i) = usize::try_from(self.hit(x, y)) else {
            return 0;
        };
        let crate::orbit::PlanetId::Thread(id) = self.gpu.time.orbit.id(i) else {
            return 0;
        };
        if !out.is_null() && cap >= id.len() {
            unsafe { ptr::copy_nonoverlapping(id.as_ptr(), out, id.len()) };
        }
        id.len()
    }

    pub(crate) fn layout(&self) -> String {
        let g = &self.gpu;
        let t = &g.time;
        let p = &g.presence;
        let wide = self.wide.unwrap_or(
            self.visible() || p.wide() || (p.pack.is_koi() && g.koi.has_flight()),
        );
        let hover = t.hover.map_or(-1, |n| n as i32);
        let fit = t.orbit.fit();
        #[cfg(target_os = "linux")]
        let dma = if self.dmabuf.is_some() {
            r#","dmabuf_v3""#
        } else {
            ""
        };
        #[cfg(not(target_os = "linux"))]
        let dma = "";
        let mut out = format!(
            r#"{{"capabilities":["orbit_fit","orbit_fit_v2","orbit_fit2","origin","carry","scene_snapshot_v3","effects_v3","shimmer","pooled_targets_v3","gpu_labels_v3","async_ring_v3","koi_pond_v1"{dma}],"form":"{}","wide":{wide},"compact":{},"active":{},"open":{:.6},"closing":{},"hover":{hover},"offset_y":{},"orbit_x":{},"orbit_y":{},"orbit_scale":{},"orbit_flip":{},"planets":["#,
            p.name,
            !wide,
            p.active() || self.visible() || (p.pack.is_koi() && g.koi.has_flight()),
            t.open(),
            t.closing,
            self.offset,
            fit.x,
            f64::from(t.orbit.y) + fit.y,
            fit.scale,
            fit.sign < 0.
        );
        if self.visible() {
            if p.pack.is_koi() {
                let hover_id = t.hover.and_then(|i| match t.orbit.id(i) {
                    crate::orbit::PlanetId::Thread(s) => Some(s.as_str()),
                    crate::orbit::PlanetId::Legacy(_) => None,
                });
                g.koi.layout(&mut out, t.open(), self.offset, hover_id);
            } else {
                let fold_y = if p.name == "loop" { g.rest_y } else { p.form_y };
                t.orbit
                    .layout(&mut out, t.open(), t.closing, self.offset, fold_y);
            }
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
        unsafe { Self::copy_layout(&self.layout(), out, cap, len) }
    }

    unsafe fn copy_layout(data: &str, out: *mut u8, cap: usize, len: *mut usize) -> bool {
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
        self.tick_frame(dt, out, scale, cx, cy, None)
    }

    fn tick_frame(
        &mut self,
        dt: f32,
        out: Option<&TextureView>,
        scale: f32,
        cx: f32,
        cy: f32,
        offscreen: Option<([u32; 2], Option<&Buffer>)>,
    ) -> bool {
        self.pending_layout = None;
        if !(0.0..=60.).contains(&dt) || (out.is_some() && !valid_view(scale, cx, cy)) {
            return false;
        }
        self.fraction += f64::from(dt) * 60.;
        let n = (self.fraction + 1e-6).floor() as u32;
        self.fraction -= n as f64;
        let [cx, cy] = self.origin.map_or([cx, cy], |xy| xy.map(|v| v * scale));
        let origin = Some([cx, cy + self.offset * scale]);
        for remaining in (1..=n).rev() {
            self.gpu.time.step();
            self.fire_pending();
            let p = &mut self.gpu.presence;
            let tick = self.gpu.time.tick;
            if p.name == "send_genesis"
                && p.age(tick) >= crate::genesis::SEND_END
                && let Some(Selection::Named("state", state)) = &self.selection
                && matches!(state.as_str(), "rest" | "quiet")
            {
                p.select(state, tick);
            }
            self.gpu.render(
                if remaining == 1 { out } else { None },
                scale,
                1,
                None,
                origin,
                offscreen,
            );
        }
        if n == 0 && out.is_some() {
            self.gpu.render(out, scale, 0, None, origin, offscreen)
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
        let view = self.output.view(&self.gpu.device, width, height);
        let read = self.output.buffer(&self.gpu.device, None);
        if !self.tick_frame(
            dt,
            Some(&view),
            scale,
            cx,
            cy,
            Some(([width, height], Some(&read))),
        ) {
            return false;
        }
        read.map_async(MapMode::Read, .., |_| {});
        let ok = self.output.poll(
            &self.gpu.device,
            PollType::Wait {
                submission_index: None,
                timeout: Some(Duration::from_secs(2)),
            },
        ) && mapped_pixels(&read, width, height, out);
        read.unmap();
        ok
    }

    #[cfg(test)]
    fn output_allocations(&self) -> usize {
        self.output.allocations
    }

    unsafe fn async_pixels(
        &mut self,
        dt: f32,
        width: u32,
        height: u32,
        scale: f32,
        cx: f32,
        cy: f32,
        pixels: *mut u8,
        size: usize,
    ) -> Option<Option<PendingFrame>> {
        let output = &mut self.output;
        if !output.poll(&self.gpu.device, PollType::Poll) {
            return None;
        }
        let mut newest = None;
        // Consume the newest completion first, so at most one frame crosses the CPU boundary.
        let first = usize::from(
            output.staging[1].pending.as_ref().map(|f| f.serial)
                > output.staging[0].pending.as_ref().map(|f| f.serial),
        );
        for index in [first, 1 - first] {
            let slot = &mut output.staging[index];
            if !slot.ready.swap(false, Ordering::Acquire) {
                continue;
            }
            let frame = slot.pending.take()?;
            let read = slot.buffer.as_ref()?;
            if slot.failed.load(Ordering::Relaxed) {
                read.unmap();
                return None;
            }
            let bytes = frame.width as usize * frame.height as usize * 4;
            if frame.serial > output.delivered && bytes <= size {
                let copied = mapped_pixels(read, frame.width, frame.height, unsafe {
                    slice::from_raw_parts_mut(pixels, bytes)
                });
                read.unmap();
                if !copied {
                    return None;
                }
                output.delivered = frame.serial;
                newest = Some(frame);
            } else {
                read.unmap();
            }
        }
        let Some(index) = output
            .staging
            .iter()
            .position(|slot| slot.pending.is_none())
        else {
            return Some(newest);
        };
        let view = output.view(&self.gpu.device, width, height);
        let read = output.buffer(&self.gpu.device, Some(index));
        if output.staging[1 - index].buffer.is_none() {
            output.buffer(&self.gpu.device, Some(1 - index));
        }
        if !self.tick_frame(
            dt,
            Some(&view),
            scale,
            cx,
            cy,
            Some(([width, height], Some(&read))),
        ) {
            return None;
        }
        let layout = self.layout();
        self.output.serial += 1;
        let slot = &mut self.output.staging[index];
        slot.pending = Some(PendingFrame {
            serial: self.output.serial,
            width,
            height,
            layout,
        });
        let ready = slot.ready.clone();
        let failed = slot.failed.clone();
        read.map_async(MapMode::Read, .., move |result| {
            failed.store(result.is_err(), Ordering::Relaxed);
            ready.store(true, Ordering::Release);
        });
        Some(newest)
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
unsafe extern "C" fn rook_engine_hit_test_thread(
    h: *mut EngineHandle,
    x: f32,
    y: f32,
    out: *mut u8,
    cap: usize,
) -> usize {
    catch_unwind(AssertUnwindSafe(|| unsafe {
        h.as_ref().map_or(0, |h| h.hit_thread(x, y, out, cap))
    }))
    .unwrap_or(0)
}

#[unsafe(no_mangle)]
unsafe extern "C" fn rook_engine_layout(
    h: *mut EngineHandle,
    out: *mut u8,
    cap: usize,
    len: *mut usize,
) -> bool {
    catch_unwind(AssertUnwindSafe(|| unsafe {
        let Some(h) = h.as_mut() else {
            return false;
        };
        if let Some(ref saved) = h.pending_layout {
            let ok = EngineHandle::copy_layout(saved, out, cap, len);
            if ok && !out.is_null() {
                h.pending_layout = None;
            }
            return ok;
        }
        h.write_layout(out, cap, len)
    }))
    .unwrap_or(false)
}

unsafe fn label_id<'a>(id: *const u8, len: usize) -> Option<&'a str> {
    if !(1..=800).contains(&len) {
        return None;
    }
    std::str::from_utf8(unsafe { input(id, len)? }).ok()
}

#[unsafe(no_mangle)]
pub(crate) unsafe extern "C" fn rook_engine_set_label(
    handle: *mut EngineHandle,
    thread_id: *const u8,
    thread_id_len: usize,
    rgba: *const u8,
    rgba_len: usize,
    width: u32,
    height: u32,
    logical_scale: f32,
) -> bool {
    catch_unwind(AssertUnwindSafe(|| unsafe {
        let g = &mut handle.as_mut()?.gpu;
        let id = label_id(thread_id, thread_id_len)?;
        Some(g.atlas.set(
            &g.queue,
            id,
            input(rgba, rgba_len)?,
            [width, height],
            logical_scale,
        ))
    }))
    .ok()
    .flatten()
    .unwrap_or(false)
}

#[unsafe(no_mangle)]
pub(crate) unsafe extern "C" fn rook_engine_clear_label(
    handle: *mut EngineHandle,
    thread_id: *const u8,
    thread_id_len: usize,
) -> bool {
    catch_unwind(AssertUnwindSafe(|| unsafe {
        handle
            .as_mut()?
            .gpu
            .atlas
            .clear(label_id(thread_id, thread_id_len)?);
        Some(())
    }))
    .ok()
    .flatten()
    .is_some()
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

#[unsafe(no_mangle)]
unsafe extern "C" fn rook_engine_step_render_async_rgba(
    h: *mut EngineHandle,
    dt: f32,
    width: u32,
    height: u32,
    scale: f32,
    cx: f32,
    cy: f32,
    pixels: *mut u8,
    size: usize,
    out_width: *mut u32,
    out_height: *mut u32,
    out_ready: *mut bool,
    layout: *mut u8,
    cap: usize,
    len: *mut usize,
) -> bool {
    catch_unwind(AssertUnwindSafe(|| unsafe {
        let Some(h) = h.as_mut() else {
            return false;
        };
        let needed = (width as usize)
            .saturating_mul(height as usize)
            .saturating_mul(4);
        if out_width.is_null()
            || out_height.is_null()
            || out_ready.is_null()
            || pixels.is_null()
            || !(1..=8192).contains(&width)
            || !(1..=8192).contains(&height)
            || size < needed
            || !(0.0..=60.).contains(&dt)
            || !valid_view(scale, cx, cy)
        {
            return false;
        }
        h.pending_layout = None;
        out_ready.write(false);
        out_width.write_unaligned(0);
        out_height.write_unaligned(0);
        match h.async_pixels(dt, width, height, scale, cx, cy, pixels, size) {
            None => false,
            Some(None) => h.write_layout(layout, cap, len),
            Some(Some(frame)) => {
                out_width.write_unaligned(frame.width);
                out_height.write_unaligned(frame.height);
                out_ready.write(true);
                if !EngineHandle::copy_layout(&frame.layout, layout, cap, len) {
                    h.pending_layout = Some(frame.layout);
                    return false;
                }
                true
            }
        }
    }))
    .unwrap_or(false)
}

#[cfg(target_os = "linux")]
#[unsafe(no_mangle)]
unsafe extern "C" fn rook_engine_step_render_dmabuf(
    h: *mut EngineHandle,
    dt: f32,
    width: u32,
    height: u32,
    scale: f32,
    cx: f32,
    cy: f32,
    frame: *mut crate::dmabuf::RookDmabufFrame,
    layout: *mut u8,
    cap: usize,
    len: *mut usize,
) -> bool {
    catch_unwind(AssertUnwindSafe(|| unsafe {
        let h = h.as_mut()?;
        if frame.is_null()
            || !(1..=8192).contains(&width)
            || !(1..=8192).contains(&height)
            || !(0.0..=60.).contains(&dt)
            || !valid_view(scale, cx, cy)
        {
            return None;
        }
        let index = h.dmabuf.as_mut()?.available(width, height)?;
        let view = h.output.view(&h.gpu.device, width, height);
        if !h.tick_frame(
            dt,
            Some(&view),
            scale,
            cx,
            cy,
            Some(([width, height], None)),
        ) || !h.write_layout(layout, cap, len)
        {
            return None;
        }
        let image =
            h.dmabuf
                .as_mut()?
                .export(index, &h.gpu.queue, view.texture(), width, height)?;
        frame.write_unaligned(image);
        Some(())
    }))
    .ok()
    .flatten()
    .is_some()
}

#[cfg(target_os = "linux")]
#[unsafe(no_mangle)]
unsafe extern "C" fn rook_engine_dmabuf_release(h: *mut EngineHandle, slot: u32) {
    if let Some(pool) = unsafe { h.as_mut() }.and_then(|h| h.dmabuf.as_mut()) {
        pool.release(slot);
    }
}

#[cfg(test)]
#[path = "engine_tests.rs"]
mod tests;
