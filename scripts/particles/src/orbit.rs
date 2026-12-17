use std::f64::consts::{PI, TAU};

use crate::json::{Json, quote};

mod neural;

pub const PLANETS: usize = 16;
pub const MOONS: usize = 6;
// Body storage holds the planets, moon slots, orbit dimensions and grain ranges.
pub const SYSTEMS: usize = PLANETS * (1 + MOONS) + 2;
pub const THROWS: usize = SYSTEMS + PLANETS;
pub type Seed = [f32; 16];

fn scale(count: f64) -> f64 {
    1. - 0.3 * ((count - 3.) / 9.).clamp(0., 1.)
}
pub fn peel(progress: f64, lag: f64) -> f64 {
    let start = 0.10 + 0.34 * lag;
    smooth((progress - start) / (1. - start))
}
pub fn swirl(progress: f64, lag: f64) -> (f64, f64) {
    let q = progress - 0.2 * lag * 4. * progress * (1. - progress);
    (q, 7. * q * (0.4 + 0.6 * q))
}
const EDGE: f64 = 346.;
const MIN_SCALE: f64 = 0.8;
const REACH: f64 = 1.95;
const SYSTEM_HEIGHT: f64 = 1.92;
const NAME_GAP: f64 = 8.0;
const NAME_ROW: f64 = 14.0 + 8.0;
const NAME_SPACE: f64 = 24.0;
const MOON_ORBIT: f64 = 2.35;
const MOON_ASPECT: f64 = 0.68;
fn signed(angle: f64) -> f64 {
    (angle + PI).rem_euclid(TAU) - PI
}

#[derive(Clone, Copy, Default)]
struct Place {
    x: f64,
    y: f64,
    depth: f64,
    radius: f64,
}

#[derive(Clone, Copy, Default, PartialEq)]
pub(crate) struct Fit {
    pub x: f64,
    pub y: f64,
    pub scale: f64,
    pub sign: f64,
    pub peek: f64,
    pub arc: f64,
    pub span: f64,
    pub left: f64,
    pub right: f64,
    pub cy: f64,
    rx: f64,
    ry: f64,
}

impl Fit {
    fn round(scale: f64, fy: f64, span: f64) -> Self {
        let side = (86. + 66. * scale) / (250. * scale);
        Self {
            x: 0.,
            y: 0.,
            scale,
            sign: 1.,
            peek: 0.,
            arc: 0.,
            span,
            left: -EDGE * scale,
            right: EDGE * scale,
            cy: 0.,
            rx: 250. * scale,
            ry: (48. + 66. * scale + fy.abs()) / (1. - side * side).sqrt(),
        }
    }

    pub fn rotation(self) -> f64 {
        smooth((self.span - PI) / PI)
    }

    fn parse(cmd: &Json, crescent: bool) -> Option<Self> {
        let number = |key: &str, default| match cmd[key] {
            Json::Null => Some(default),
            Json::Num(n) if (n as f32).is_finite() => Some(n),
            _ => None,
        };
        if cmd["ox"] == Json::Null && cmd["oy"] == Json::Null && cmd["crescent_oy"] == Json::Null {
            let scale = number("scale", 1.)?;
            let span = number("span", TAU)?;
            let mut fit = Self::round(scale, number("fy", 0.)?, span);
            fit.peek = 1.;
            fit.arc = signed(number("arc", 0.)?);
            fit.left = number("left", fit.left)?;
            fit.right = number("right", fit.right)?;
            return ((MIN_SCALE..=1.).contains(&scale)
                && span > 0.
                && span <= TAU
                && fit.left <= 0.
                && fit.right >= 0.)
                .then_some(fit);
        }
        // Older orbit_fit_v2 hosts still supply two explicit offsets.
        let (x, y, scale) = if crescent {
            ("crescent_ox", "crescent_oy", "crescent_scale")
        } else {
            ("ox", "oy", "scale")
        };
        let scale = number(scale, 1.)?;
        (MIN_SCALE..=1.).contains(&scale).then_some(())?;
        let flip = crescent && cmd["crescent_flip"] != Json::Null && cmd["crescent_flip"].flag()?;
        let sign = if flip { -1. } else { 1. };
        let y = number(y, if crescent { 40. * sign } else { 0. })?;
        Some(Self {
            x: number(x, 0.)?,
            y,
            cy: if crescent { 20. * sign * scale } else { 0. },
            scale,
            arc: 0.,
            span: if crescent { PI } else { TAU },
            rx: if crescent { 272. } else { 250. } * scale,
            left: number(x, 0.)? - EDGE * scale,
            right: number(x, 0.)? + EDGE * scale,
            sign,
            peek: 1.,
            ry: if !crescent && y == 0. {
                130.
            } else {
                62. * scale
            },
        })
    }

    pub fn seat(self, sine: f64, depth: f64) -> (f64, f64) {
        (
            self.x + self.rx * sine,
            self.y + self.cy + self.ry * self.sign * depth,
        )
    }

    fn name_top(self, place: Place) -> f64 {
        let gap = SYSTEM_HEIGHT * place.radius + NAME_GAP;
        place.y + self.sign * (gap + NAME_ROW / 2.) - NAME_ROW / 2.
    }

    // Exact critically damped step. Changing the target preserves the current position and velocity.
    fn advance(&mut self, velocity: &mut Self, target: Self, dt: f64) {
        const OMEGA: f64 = 12.;
        let decay = (-OMEGA * dt).exp();
        let spring = |x: &mut f64, v: &mut f64, goal: f64| {
            let d = *x - goal;
            let t = (*v + OMEGA * d) * dt;
            *x = goal + (d + t) * decay;
            *v = (*v - OMEGA * t) * decay;
            if (*x - goal).abs() < 1e-7 && v.abs() < 1e-6 {
                *x = goal;
                *v = 0.;
            }
        };
        spring(&mut self.x, &mut velocity.x, target.x);
        spring(&mut self.y, &mut velocity.y, target.y);
        spring(&mut self.scale, &mut velocity.scale, target.scale);
        spring(&mut self.sign, &mut velocity.sign, target.sign);
        spring(&mut self.cy, &mut velocity.cy, target.cy);
        spring(&mut self.rx, &mut velocity.rx, target.rx);
        spring(&mut self.span, &mut velocity.span, target.span);
        let arc = self.arc + signed(target.arc - self.arc);
        spring(&mut self.arc, &mut velocity.arc, arc);
        spring(&mut self.left, &mut velocity.left, target.left);
        spring(&mut self.right, &mut velocity.right, target.right);
        spring(&mut self.ry, &mut velocity.ry, target.ry);
        spring(&mut self.peek, &mut velocity.peek, target.peek);
    }
}

#[derive(Clone, Copy, Default)]
struct Spring {
    value: f64,
    velocity: f64,
    target: f64,
}

impl Spring {
    fn settled(value: f64) -> Self {
        Self {
            value,
            velocity: 0.,
            target: value,
        }
    }

    fn step(&mut self, dt: f64) {
        const OMEGA: f64 = 4.;
        let d = self.value - self.target;
        let t = (self.velocity + OMEGA * d) * dt;
        let decay = (-OMEGA * dt).exp();
        self.value = self.target + (d + t) * decay;
        self.velocity = (self.velocity - OMEGA * t) * decay;
    }
}

#[derive(Clone, Debug, PartialEq)]
pub(crate) enum PlanetId {
    Thread(String),
    Legacy(u32),
}

impl std::fmt::Display for PlanetId {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Thread(id) => f.write_str(&quote(id)),
            Self::Legacy(n) => n.fmt(f),
        }
    }
}

#[derive(PartialEq)]
pub(crate) struct ThreadSpec {
    id: PlanetId,
    size: f64,
    family: u32,
    rhythm: f64,
    lap: Option<f64>,
    seed: u32,
    moons: Vec<f64>,
    child_ids: Vec<String>,
    name_half: f64,
    status: Option<String>,
    kind: u32,
    seat: Option<f64>,
}

impl ThreadSpec {
    pub(crate) fn parse(values: &[Json], legacy: bool) -> Option<Vec<Self>> {
        if values.len() > PLANETS {
            return None;
        }
        let mut threads = Vec::with_capacity(values.len());
        for v in values {
            let id = match &v["id"] {
                Json::Str(s) if s.len() <= 800 && (legacy || !s.is_empty()) => {
                    PlanetId::Thread(s.clone())
                }
                n if legacy => PlanetId::Legacy(n.uint()?),
                _ => return None,
            };
            if threads.iter().any(|p: &Self| p.id == id) {
                return None;
            }
            let number = |k: &str, default: f64| match &v[k] {
                Json::Null => Some(default),
                Json::Num(x) if x.abs() < 1e8 => Some(*x),
                _ => None,
            };
            let seed = match &v["seed"] {
                Json::Null => id
                    .to_string()
                    .bytes()
                    .fold(0u32, |a, b| a.wrapping_mul(31).wrapping_add(b as u32)),
                n => n.uint()?,
            };
            let family = if v["family"] == Json::Null {
                0
            } else {
                v["family"].uint()?
            };
            let size = number("size", 1.)?;
            let lap = number("lap", 1.)?;
            let name_half = number("name_half", 0.)?;
            if family > 3 || size <= 0. || size > 10. || lap < 0.01 || name_half < 0. {
                return None;
            }
            let mut moons = Vec::new();
            if v["moons"] != Json::Null {
                let sizes = v["moons"].list()?;
                if sizes.len() > MOONS {
                    return None;
                }
                for m in sizes {
                    let size = m.number()?;
                    if size <= 0. || size > 2. {
                        return None;
                    }
                    moons.push(f64::from(size));
                }
            }
            let mut child_ids = Vec::new();
            if v["child_ids"] != Json::Null {
                let ids = v["child_ids"].list()?;
                if ids.len() > MOONS {
                    return None;
                }
                for child in ids {
                    child_ids.push(child.text().filter(|id| id.len() <= 800)?.to_owned());
                }
            }
            threads.push(Self {
                child_ids,
                id,
                size,
                family,
                seed,
                name_half,
                moons,
                rhythm: number("rhythm", 1.)?,
                lap: (v["lap"] != Json::Null).then_some(lap),
                kind: if v["kind"] == Json::Null {
                    seed
                } else {
                    v["kind"].uint()?
                },
                status: match &v["status"] {
                    Json::Null => None,
                    status => Some(status.text()?.to_owned()),
                },
                seat: match &v["seat"] {
                    Json::Null => None,
                    _ if legacy => Some(number("seat", 0.)?.rem_euclid(TAU)),
                    _ => return None,
                },
            });
        }
        Some(threads)
    }
}

// Each planet owns its seat spring. A roster change transfers it by ID, including its velocity.
struct Planet {
    seat: Spring,
    angle: Spring,
    slot: f64,
    spin: f64,
    phase: f64,
    rhythm: f64,
    size: f64,
    lap: f64,
    moon_at: f64,
    moon_roll: f64,
    moon_sizes: Vec<f64>,
    id: PlanetId,
    landed: bool,
    node: neural::Node,
    family: Option<u32>,
    hue: u32,
    kind: usize,
    range: [usize; 2],
    event: [f32; 4],
    name_half: f64,
    behind: f64,
    lift: f64,
    place: Place,
}

impl Planet {
    fn new(seed: [f32; 12]) -> Self {
        let [
            seat,
            phase,
            rhythm,
            size,
            lap,
            moon_at,
            moon_roll,
            moon0,
            moon1,
            name_half,
            behind,
            _,
        ] = seed.map(f64::from);
        Self {
            seat: Spring::settled(seat),
            angle: Spring::default(),
            slot: 0.,
            spin: 0.,
            phase,
            rhythm,
            size,
            lap,
            moon_at,
            moon_roll,
            moon_sizes: vec![moon0, moon1],
            id: PlanetId::Legacy(0),
            landed: false,
            node: Default::default(),
            family: None,
            hue: 0,
            kind: 0,
            range: [0; 2],
            event: [-1., 2., -1., 0.],
            name_half,
            behind,
            lift: 0.0,
            place: Place::default(),
        }
    }

    fn place(&mut self, shrink: f64, fit: Fit) {
        let (sin, depth) = self.angle.value.sin_cos();
        let radius = 15.0 * shrink * (1.0 + 0.16 * depth) * self.size * (1.0 + 0.16 * self.lift);
        let (x, y) = fit.seat(sin, depth);
        self.place = Place {
            x,
            y,
            depth,
            radius: radius * fit.scale,
        };
    }
}

pub(crate) struct LabelPlacement {
    pub left: f64,
    pub right: f64,
    pub top: f64,
    pub alpha: f64,
    pub reveal: f64,
}

pub struct Orbit {
    pub(crate) y: f32,
    pub(crate) tick: u64,
    pub(crate) neural: bool,
    pub(crate) reduced: bool,
    pub(crate) persistent_labels: bool,
    pub(crate) label_bounds: [f64; 2],
    fits: [Fit; 2],
    targets: [Fit; 2],
    velocities: [Fit; 2],
    pub(crate) crescent: bool,
    planets: Vec<Planet>,
    population: Spring,
    sway: f64,
    name_spans: Vec<[f64; 2]>,
    trace_phase: f64,
    hover: Option<usize>,
    hover_k: f64,
    hover_a: f64,
}

impl Orbit {
    pub fn new(seeds: Vec<[f32; 12]>) -> Self {
        let planets = seeds
            .into_iter()
            .take(PLANETS)
            .enumerate()
            .map(|(i, seed)| {
                let mut p = Planet::new(seed);
                p.id = PlanetId::Legacy(i as u32);
                p.kind = i % 10;
                p
            })
            .collect();
        Self::from_planets(
            planets,
            0.,
            false,
            [Fit::round(1., 0., TAU), Fit::round(1., 0., PI)],
        )
    }

    fn from_planets(planets: Vec<Planet>, phase: f64, crescent: bool, fits: [Fit; 2]) -> Self {
        let mut orbit = Self {
            y: 0.,
            tick: 0,
            neural: false,
            reduced: false,
            persistent_labels: false,
            label_bounds: [-224., 224.],
            fits,
            targets: fits,
            velocities: [Fit::default(); 2],
            crescent,
            sway: 0.,
            name_spans: Vec::new(),
            population: Spring::settled(planets.len() as f64),
            planets,
            trace_phase: phase,
            hover: None,
            hover_k: 0.0,
            hover_a: 0.0,
        };
        orbit.place();
        orbit
    }

    pub(crate) fn fit(&self) -> Fit {
        self.fits[self.crescent as usize]
    }

    pub(crate) fn parse_fit(cmd: &Json) -> Option<[Fit; 2]> {
        Some(
            if cmd
                .entries()
                .iter()
                .all(|(k, _)| k == "cmd" || k == "optional")
            {
                [Fit::round(1., 0., TAU), Fit::round(1., 0., PI)]
            } else {
                [Fit::parse(cmd, false)?, Fit::parse(cmd, true)?]
            },
        )
    }

    pub(crate) fn set_fit(&mut self, cmd: &Json, open: bool) -> Option<()> {
        self.apply_fit(Self::parse_fit(cmd)?, open);
        Some(())
    }

    pub(crate) fn apply_fit(&mut self, fits: [Fit; 2], open: bool) {
        let previous = self.targets[self.crescent as usize];
        self.targets = fits;
        if open && previous.span == TAU && fits[self.crescent as usize].span < TAU {
            self.slots(None);
        } else if open && previous.span < TAU && fits[self.crescent as usize].span == TAU {
            for p in &mut self.planets {
                let raw = p.seat.value + self.trace_phase;
                p.angle.target = if self.neural {
                    raw
                } else {
                    raw - 0.22 * (2. * raw).sin()
                };
            }
        }
        if !open {
            self.snap_fit();
        }
    }

    pub(crate) fn snap_fit(&mut self) {
        self.velocities = [Fit::default(); 2];
        if self.fits != self.targets {
            self.fits = self.targets;
            self.place();
        }
    }

    pub(crate) fn settle_seats(&mut self) {
        self.population = Spring::settled(self.len() as f64);
        for p in &mut self.planets {
            p.seat = Spring::settled(p.seat.target.rem_euclid(TAU));
        }
        self.place();
    }

    pub(crate) fn set_crescent(&mut self, crescent: bool) {
        if self.crescent == crescent {
            return;
        }
        self.crescent = crescent;
        self.place();
    }

    // Only new planets use the circular seat. A drag can move the seam past a seated planet.
    fn slots(&mut self, previous: Option<&Self>) {
        let arc = self.targets[self.crescent as usize].arc;
        let mut order: Vec<_> = self.planets.iter_mut().collect();
        for p in &mut order {
            p.slot = previous
                .and_then(|o| o.planets.iter().find(|old| old.id == p.id))
                .map_or_else(
                    || signed(p.seat.value + self.trace_phase - arc) / TAU,
                    |old| old.slot,
                );
        }
        order.sort_by(|a, b| a.slot.total_cmp(&b.slot));
        let count = order.len() as f64;
        for (rank, p) in order.into_iter().enumerate() {
            p.slot = (rank as f64 + 0.5) / count - 0.5;
        }
    }

    fn place(&mut self) {
        self.slots(None);
        self.advance_planets(0.);
    }

    fn advance_planets(&mut self, dt: f64) {
        let fit = self.fit();
        let partial = self.targets[self.crescent as usize].span < TAU;
        let sway = 0.25 * (TAU * self.sway / 16.).sin() / self.len().max(1) as f64;
        let size = scale(self.population.value);
        for p in &mut self.planets {
            let raw = p.seat.value + self.trace_phase;
            let target = if partial {
                fit.arc + fit.span * (p.slot + sway)
            } else if self.neural {
                raw
            } else {
                raw - 0.22 * (2. * raw).sin()
            };
            let old = p.angle.value;
            if dt == 0. {
                p.angle = Spring::settled(target);
            } else {
                // Full-ring motion follows the seat exactly while any residual window offset decays.
                if !partial {
                    p.angle.value += signed(target - p.angle.target);
                }
                p.angle.target = p.angle.value + signed(target - p.angle.value);
                p.angle.step(dt);
            }
            p.spin = if dt > 0. {
                signed(p.angle.value - old) / dt
            } else {
                0.
            };
            let previous = p.place;
            p.place(size, fit);
            if self.neural && !self.reduced {
                p.node.weave(&mut p.place, previous, self.tick, dt, fit);
            }
        }
        self.place_labels();
    }

    pub(crate) fn len(&self) -> usize {
        self.planets.len()
    }
    pub(crate) fn id(&self, i: usize) -> &PlanetId {
        &self.planets[i].id
    }
    pub(crate) fn index(&self, id: &PlanetId) -> Option<usize> {
        self.planets.iter().position(|p| &p.id == id)
    }
    pub(crate) fn thread_index(&self, id: &str) -> Option<usize> {
        self.planets
            .iter()
            .position(|p| matches!(&p.id, PlanetId::Thread(t) if t == id))
    }
    pub(crate) fn roster(
        &self,
        values: &[ThreadSpec],
        templates: &[[f32; 12]],
        open: bool,
    ) -> Self {
        let mut planets = Vec::with_capacity(values.len());
        for (i, spec) in values.iter().enumerate() {
            let kind = spec.kind as usize % templates.len();
            let mut p = Planet::new(templates[kind]);
            p.id = spec.id.clone();
            p.landed = spec.status.as_deref() == Some("landed");
            p.kind = kind;
            p.seat = Spring::settled(spec.seat.unwrap_or(TAU * i as f64 / values.len() as f64));
            p.size = spec.size;
            p.rhythm = spec.rhythm;
            p.lap = spec.lap.unwrap_or(p.lap);
            p.name_half = spec.name_half;
            p.family = Some(spec.family);
            p.hue = spec.family;
            p.moon_sizes.clone_from(&spec.moons);
            p.phase = spec.seed as f64 % 100.;
            p.behind = 0.;
            if let Some(old) = self.planets.iter().find(|q| q.id == p.id) {
                if open {
                    p.seat = old.seat;
                }
                p.phase = old.phase;
                if !old.landed || p.landed || old.event[2] < 0. {
                    p.event = old.event;
                }
                p.lift = old.lift;
                p.behind = old.behind;
            }
            p.node = neural::Node::inherit(self, spec);
            planets.push(p);
        }
        let mut next = Self::from_planets(planets, self.trace_phase, self.crescent, self.fits);
        next.tick = self.tick;
        next.neural = self.neural;
        next.reduced = self.reduced;
        next.persistent_labels = self.persistent_labels;
        next.label_bounds = self.label_bounds;
        next.assign_numbers();
        if open {
            next.population = self.population;
            next.population.target = next.len() as f64;
            next.rebalance(self, values);
            next.sway = self.sway;
            next.hover_k = self.hover_k;
            next.hover_a = self.hover_a;
            next.targets = self.targets;
            let partial = self.targets[self.crescent as usize].span < TAU;
            next.slots(partial.then_some(self));
            next.advance_planets(0.);
            for p in &mut next.planets {
                if let Some(old) = self.planets.iter().find(|q| q.id == p.id) {
                    p.angle = old.angle;
                    p.spin = old.spin;
                    p.place(
                        scale(next.population.value),
                        next.fits[next.crescent as usize],
                    );
                    if next.neural && !next.reduced {
                        p.node.weave(
                            &mut p.place,
                            old.place,
                            next.tick,
                            0.,
                            next.fits[next.crescent as usize],
                        );
                    }
                }
            }
            next.place_labels();
        }
        next.y = self.y;
        if next.neural && !open {
            next.place_labels();
        }
        next.targets = self.targets;
        next.velocities = self.velocities;
        next
    }

    fn rebalance(&mut self, previous: &Self, values: &[ThreadSpec]) {
        let mut occupied = Vec::new();
        let mut added = Vec::new();
        for (i, p) in self.planets.iter().enumerate() {
            if previous.index(&p.id).is_some() {
                occupied.push((p.seat.value.rem_euclid(TAU), i));
            } else {
                added.push(i);
            }
        }
        if occupied.is_empty() {
            return;
        }
        occupied.sort_by(|a, b| a.0.total_cmp(&b.0));
        for i in added {
            // Visit gaps clockwise from zero. Equal gaps keep the first midpoint.
            let (mut widest, mut midpoint) = (0., 0.);
            for (j, &(start, _)) in occupied.iter().enumerate() {
                let end = occupied.get(j + 1).map_or(occupied[0].0 + TAU, |v| v.0);
                if end - start > widest + 1e-12 {
                    widest = end - start;
                    midpoint = (start + widest / 2.).rem_euclid(TAU);
                }
            }
            self.planets[i].seat = Spring::settled(midpoint);
            let at = occupied.partition_point(|v| v.0 < midpoint);
            occupied.insert(at, (midpoint, i));
        }
        // Preserve circular order. The mean offset minimizes total squared angular travel.
        let spacing = TAU / occupied.len() as f64;
        let phase = occupied
            .iter()
            .enumerate()
            .map(|(j, (a, _))| a - spacing * j as f64)
            .sum::<f64>()
            / occupied.len() as f64;
        for (j, (_, i)) in occupied.into_iter().enumerate() {
            let seat = &mut self.planets[i].seat;
            let goal = values[i].seat.unwrap_or(phase + spacing * j as f64);
            seat.target = seat.value + (goal - seat.value + PI).rem_euclid(TAU) - PI;
        }
    }

    pub(crate) fn curve(&self) -> [f64; 2] {
        let fit = self.fit();
        [fit.rx, fit.ry]
    }

    #[cfg(test)]
    pub(crate) fn angle(&self, i: usize) -> f64 {
        self.planets[i].seat.value.rem_euclid(TAU)
    }

    // Keep each system contiguous so the GPU can reduce all its grains to one trail scale.
    pub(crate) fn grains(&mut self, templates: &[Seed]) -> Vec<Seed> {
        let mut rows = templates[..640].to_vec();
        if self.neural {
            rows.extend_from_slice(&templates[..crate::neural::COUNT - 640]);
            for (i, planet) in self.planets.iter_mut().enumerate() {
                let start = rows.len();
                for j in 0..neural::NODE + neural::AXON + neural::BUD * planet.node.slots() {
                    let mut seed = [0.; 16];
                    seed[1] = i as f32;
                    seed[2] = j as f32;
                    rows.push(seed);
                }
                planet.range = [start, rows.len()];
            }
            return rows;
        }
        rows.extend(templates[640..].iter().filter(|s| s[0] == 1.).copied());
        for (i, p) in self.planets.iter_mut().enumerate() {
            let start = rows.len();
            for body in 0..=p.moon_sizes.len() {
                let (source, slot) = if body == 0 {
                    (p.kind, i)
                } else {
                    (
                        10 + (2 * p.kind + body - 1) % 20,
                        PLANETS + MOONS * i + body - 1,
                    )
                };
                for mut s in templates[640..]
                    .iter()
                    .copied()
                    .filter(|s| s[0] >= 2. && s[1] == source as f32)
                {
                    s[1] = slot as f32;
                    if let Some(f) = p.family {
                        if s[0] == 2. {
                            s[5] = f as f32;
                        } else {
                            s[11] = if f == 0 {
                                s[10]
                            } else {
                                4. * f as f32 + s[10].min(2.).floor() + 0.999
                            };
                        }
                    }
                    if body == 0 && s[0] == 2. {
                        p.hue = s[5] as u32;
                    }
                    rows.push(s);
                }
            }
            p.range = [start, rows.len()];
        }
        rows
    }

    pub(crate) fn event(&mut self, i: usize, birth: f32, return_age: f32, entry: f32) {
        self.planets[i].event = [1., birth, return_age, entry];
    }

    pub fn step(&mut self, dt: f32, hover: Option<usize>, closing: f32) {
        let dt = f64::from(dt).clamp(0.0, 0.1);
        for i in 0..2 {
            self.fits[i].advance(&mut self.velocities[i], self.targets[i], dt);
        }
        self.hover = hover.filter(|&index| index < self.len());
        let hovered = f64::from(u8::from(self.hover.is_some()));
        self.hover_k += (hovered - self.hover_k) * (1.0 - (-dt / 0.3).exp());
        self.hover_a = ramp(self.hover_a, hovered, dt / 0.25);
        let pace = if self.neural && self.reduced {
            0.
        } else {
            dt * (1. - self.hover_k)
        };
        self.sway += pace;
        if self.targets[self.crescent as usize].span == TAU {
            self.trace_phase += if self.neural {
                0.48 * pace
            } else {
                0.09 * pace * (1. + 9. * smooth(f64::from(closing) / 0.14))
            };
        }
        let lift_ease = 1.0 - (-dt / 0.22).exp();
        self.population.step(dt);
        for (index, planet) in self.planets.iter_mut().enumerate() {
            let lift = f64::from(u8::from(self.hover == Some(index)));
            planet.lift += (lift - planet.lift) * lift_ease;
            if planet.event[0] >= 0. {
                // Count down in seconds, then speed up the planet, moons, trail and label together.
                let birth = &mut planet.event[1];
                *birth += dt as f32;
                if !self.neural {
                    *birth += 0.6 * birth.clamp(0., dt as f32);
                }
                if planet.event[2] >= 0. {
                    planet.event[2] += dt as f32;
                }
            }
            planet.seat.step(dt);
            planet.phase += dt * planet.rhythm;
        }
        self.advance_planets(dt);
    }

    pub fn hit(&self, x: f32, y: f32) -> Option<usize> {
        let mut nearest = None;
        let mut best = f64::INFINITY;
        for (index, planet) in self.planets.iter().enumerate() {
            if planet.event[2] >= 0. || planet.event[1] < 0. {
                continue;
            }
            let place = planet.place;
            let (dx, dy) = (f64::from(x) - place.x, f64::from(y - self.y) - place.y);
            if self.neural && self.persistent_labels {
                let [left, right] = self.name_spans[index];
                let top = planet.node.top;
                if (left..right).contains(&f64::from(x))
                    && (top..top + NAME_ROW).contains(&f64::from(y - self.y))
                {
                    return Some(index);
                }
            }
            let reach = REACH * place.radius;
            let distance = dx * dx + dy * dy;
            if dx.abs() <= reach && dy.abs() <= reach && distance < best {
                nearest = Some(index);
                best = distance;
            }
        }
        nearest
    }

    pub fn bodies(&self) -> Vec<[f32; 12]> {
        let mut bodies = vec![[0.0; 12]; THROWS];
        let lane = self.fit();
        let [rx, ry] = self.curve();
        bodies[SYSTEMS - 2][..3].copy_from_slice(&[self.len() as f32, rx as f32, ry as f32]);
        let moon_open = (1.0 - MOON_ASPECT * MOON_ASPECT).sqrt();
        for (index, planet) in self.planets.iter().enumerate() {
            let Place {
                x,
                y,
                depth,
                radius,
            } = planet.place;
            let y = y + f64::from(self.y);
            let u = 0.5 + signed(planet.angle.value - lane.arc) / lane.span;
            bodies[SYSTEMS + index][..4].copy_from_slice(&[
                planet.range[0] as f32,
                planet.range[1] as f32,
                u as f32,
                signed(planet.angle.value) as f32,
            ]);
            bodies[SYSTEMS + index][4..8].copy_from_slice(&planet.event);
            bodies[SYSTEMS + index][8] = planet.spin as f32;
            bodies[SYSTEMS + index][9] = planet.hue as f32;
            let pointed = self.hover == Some(index);
            let dim = if pointed {
                1.0
            } else {
                1.0 - 0.45 * self.hover_k
            };
            let light = (1.0 - 0.85 * smooth(planet.behind)) * dim;
            let spin = TAU * planet.phase / planet.lap;
            let grain_rad = 1.12 * (1.15 + 0.12 * depth);
            let [left, right] = self.name_spans[index];
            let fit = right - left;
            let name_light = if planet.name_half == 0. {
                0.
            } else if pointed {
                0.90 + 0.10 * self.hover_a
            } else {
                0.90 * dim * smooth((depth + 0.25) / 0.4)
            };
            let mut alpha = (0.70 + 0.3 * (0.5 + 0.5 * depth)) * name_light;
            if alpha <= 0.01 || (!pointed && fit < 32.0 && fit < 2.0 * planet.name_half - 0.5) {
                alpha = 0.0;
            }
            if self.neural && self.persistent_labels && planet.name_half > 0. {
                alpha = if pointed { 1. } else { 0.9 };
            }
            bodies[index] = [
                x,
                y,
                radius,
                light,
                spin,
                grain_rad,
                depth,
                planet.lift,
                left + planet.name_half,
                self.name_top(planet) + f64::from(self.y),
                alpha,
                planet.name_half,
            ]
            .map(|value| value as f32);

            if self.neural {
                self.node_bodies(index, &mut bodies);
                continue;
            }
            let (roll_sin, roll_cos) = planet.moon_roll.sin_cos();
            for (moon, moon_size) in planet.moon_sizes.iter().copied().enumerate() {
                let angle = planet.moon_at
                    + TAU * (moon as f64 / planet.moon_sizes.len().max(5) as f64)
                    - TAU * planet.phase / 18.0;
                let (sin, cos) = angle.sin_cos();
                let (px, py) = (MOON_ORBIT * cos, MOON_ORBIT * MOON_ASPECT * sin);
                let mx = roll_cos * px - roll_sin * py;
                let my = roll_sin * px + roll_cos * py;
                let mz = MOON_ORBIT * moon_open * sin;
                let cover = if mz < 0.0 {
                    smooth((mx.hypot(my) - (1.0 - moon_size)) / (2.0 * moon_size))
                } else {
                    1.0
                };
                let moon_light = light * cover * (0.86 + 0.14 * mz / MOON_ORBIT);
                bodies[PLANETS + MOONS * index + moon] = [
                    x + mx * radius,
                    y + lane.sign * my * radius,
                    moon_size * radius,
                    moon_light,
                    spin,
                    grain_rad * 0.9,
                    mz,
                    planet.lift,
                    0.0,
                    0.0,
                    0.0,
                    0.0,
                ]
                .map(|value| value as f32);
            }
        }
        bodies
    }

    pub(crate) fn fold_transform(
        &self,
        open: f32,
        closing: bool,
        offset: f32,
        fold_y: f32,
    ) -> (f64, f64, f64) {
        let progress = if closing { 1. - open as f64 } else { 0. };
        let k = if self.neural && self.reduced {
            1.
        } else {
            1. - peel(progress, 0.)
        };
        let anchor = f64::from(offset + fold_y) + k * f64::from(self.y - fold_y);
        (progress, k, anchor)
    }

    pub(crate) fn label(
        &self,
        i: usize,
        light: f32,
        open: f32,
        k: f64,
        anchor: f64,
    ) -> Option<LabelPlacement> {
        let p = &self.planets[i];
        let mut reveal = smooth((open as f64 - 0.7) / 0.3);
        let bang = p.event;
        if bang[0] >= 0. {
            if bang[2] >= 2. - 1e-5 {
                return None;
            }
            reveal *=
                smooth((bang[1] as f64 / 1.10 - 0.48) / 0.52) * (1. - smooth(bang[2] as f64 / 0.8));
        }
        let [left, right] = self.name_spans[i];
        let [sx, sy] = if self.neural {
            p.node.fold_shift
        } else {
            [0.; 2]
        };
        Some(LabelPlacement {
            left: left * k + sx,
            right: right * k + sx,
            top: self.name_top(p) * k + anchor + sy,
            alpha: light as f64 * reveal,
            reveal,
        })
    }

    pub(crate) fn layout(
        &self,
        out: &mut String,
        open: f32,
        closing: bool,
        offset: f32,
        fold_y: f32,
    ) {
        use std::fmt::Write;
        let rows = self.bodies();
        let (progress, k, anchor) = self.fold_transform(open, closing, offset, fold_y);
        let rotation = if self.neural && self.reduced {
            0.
        } else {
            self.fit().rotation()
        };
        let (sin, cos) = (swirl(progress, 0.).1 * rotation).sin_cos();
        let aspect = rows[SYSTEMS - 2][1] as f64 / rows[SYSTEMS - 2][2] as f64;
        let fit = self.fit();
        let cy = fit.y + fit.cy;
        let mut comma = "";
        for (i, p) in self.planets.iter().enumerate() {
            let Some(LabelPlacement {
                left,
                right,
                top,
                alpha,
                ..
            }) = self.label(i, rows[i][10], open, k, anchor)
            else {
                continue;
            };
            let Place {
                x,
                y,
                depth,
                radius,
            } = p.place;
            let (dx, dy) = (x - fit.x, y - cy);
            let tx = dy * aspect;
            let px = k * (fit.x + dx * cos + tx * sin);
            let py = anchor + k * (cy + dy * cos - dx / aspect * sin);
            write!(out,r#"{comma}{{"id":{},"index":{i},"x":{px:.4},"y":{py:.4},"depth":{depth:.4},"radius":{:.4},"label_left":{:.4},"label_right":{:.4},"label_top":{:.4},"label_alpha":{alpha:.4},"behind":{},"moons":{}}}"#,
                p.id,radius*k,left,right,top,p.behind>0.5,p.moon_sizes.len()).unwrap();
            if self.neural && self.persistent_labels && p.node.compact {
                out.pop();
                write!(out, r#","compact_index":{}}}"#, p.node.number).unwrap();
            }
            comma = ",";
        }
    }

    pub fn trace_phase(&self) -> f32 {
        self.trace_phase as f32
    }
}

fn place_names(planets: &[Planet], fit: Fit) -> Vec<[f64; 2]> {
    let (left, right) = (fit.left, fit.right);
    let tops = planets
        .iter()
        .map(|planet| fit.name_top(planet.place))
        .collect::<Vec<_>>();
    let hard = (0..planets.len())
        .map(|index| {
            let x = planets[index].place.x;
            let top = tops[index];
            let (mut lo, mut hi) = (left, right);
            if top - 8.0 < 32.0 && -32.0 < top + NAME_ROW {
                if x >= 0.0 {
                    lo = 78.0;
                } else {
                    hi = -78.0;
                }
            }
            for (other, planet) in planets.iter().enumerate() {
                let Place {
                    x: ox,
                    y: oy,
                    radius,
                    ..
                } = planet.place;
                let reach = REACH * radius;
                if other != index && oy - reach < top + NAME_ROW && top - 8.0 < oy + reach {
                    if ox >= x {
                        hi = hi.min(ox - reach - 8.0);
                    } else {
                        lo = lo.max(ox + reach + 8.0);
                    }
                }
            }
            if lo <= hi {
                [lo, hi]
            } else {
                [(lo + hi) / 2.0; 2]
            }
        })
        .collect::<Vec<_>>();
    let mut names = (0..planets.len())
        .map(|index| {
            let planet = &planets[index];
            let [lo, hi] = hard[index];
            let width = (2.0 * planet.name_half).min(hi - lo);
            [
                (planet.place.x - planet.name_half).min(hi - width).max(lo),
                width,
            ]
        })
        .collect::<Vec<_>>();
    let mut order = (0..planets.len()).collect::<Vec<_>>();
    order.sort_by(|&p, &q| planets[p].place.x.total_cmp(&planets[q].place.x));
    let mut pairs = [(0, 0); PLANETS * (PLANETS - 1) / 2];
    let mut pair_count = 0;
    for (index, &p) in order.iter().enumerate() {
        for &q in &order[index + 1..] {
            if (tops[p] - tops[q]).abs() < NAME_ROW {
                pairs[pair_count] = (p, q);
                pair_count += 1;
            }
        }
    }
    let pairs = &pairs[..pair_count];

    for _ in 0..8 {
        for &(p, q) in pairs {
            let overlap = names[p][0] + names[p][1] + NAME_SPACE - names[q][0];
            if overlap > 0.0 {
                let left = names[p][0] - hard[p][0];
                let right = hard[q][1] - names[q][0] - names[q][1];
                let shift = left.min((overlap / 2.0).max(overlap - right));
                names[p][0] -= shift;
                names[q][0] += right.min(overlap - shift);
            }
        }
    }
    for &(p, q) in pairs {
        names[p][1] = names[p][1]
            .min(names[q][0] - NAME_SPACE - names[p][0])
            .max(0.0);
    }
    names
        .into_iter()
        .map(|[x, width]| {
            let start = x.min(right - width).max(left);
            [start, start + width]
        })
        .collect()
}

fn ramp(value: f64, target: f64, delta: f64) -> f64 {
    value + (target - value).clamp(-delta, delta)
}

fn smooth(value: f64) -> f64 {
    let k = value.clamp(0.0, 1.0);
    k * k * (3.0 - 2.0 * k)
}
