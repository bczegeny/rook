use std::f64::consts::{PI, TAU};

use crate::json::{Json, quote};

pub const PLANETS: usize = 16;
pub const MOONS: usize = 6;
// Body storage holds the planets, moon slots, orbit dimensions, trace seats and grain ranges.
pub const SYSTEMS: usize = PLANETS * (1 + MOONS) + 2;
pub const THROWS: usize = SYSTEMS + PLANETS;
pub type Seed = [f32; 16];

fn scale(count: usize) -> (f64, f64) {
    let k = ((count as f64 - 3.) / 9.).clamp(0., 1.);
    (1. - 0.3 * k, 1. + 0.16 * k)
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
const SYSTEM_WIDTH: f64 = 2.67;
const SYSTEM_HEIGHT: f64 = 1.92;
const NAME_GAP: f64 = 8.0;
const NAME_ROW: f64 = 14.0 + 8.0;
const NAME_SPACE: f64 = 24.0;
const MOON_ORBIT: f64 = 2.35;
const MOON_ASPECT: f64 = 0.68;
const CRESCENT_ARC: f64 = 1.5;
const EDGE_U: f64 = 0.035;

fn arc_u(theta: f64) -> f64 {
    (theta + PI).rem_euclid(TAU) / TAU
}

fn whole(crescent: bool, theta: f64) -> f64 {
    if !crescent {
        return 1.0;
    }
    let u = arc_u(theta);
    smooth(u / EDGE_U) * smooth((1.0 - u) / EDGE_U)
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
    ry: f64,
}

impl Fit {
    const IDENTITY: Self = Self {
        x: 0.,
        y: 0.,
        scale: 1.,
        sign: 1.,
        peek: 0.,
        ry: 0.,
    };

    fn parse(cmd: &Json, crescent: bool) -> Option<Self> {
        let number = |key: &str, default| match cmd[key] {
            Json::Null => Some(default),
            Json::Num(n) if (n as f32).is_finite() => Some(n),
            _ => None,
        };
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
            scale,
            sign,
            peek: 1.,
            ry: if !crescent && y == 0. {
                130.
            } else {
                62. * scale
            },
        })
    }

    // The GPU receives these same radii and center offset. Peek reserves a fixed width for every roster.
    fn curve(self, spread: f64, crescent: bool) -> [f64; 3] {
        let (rx, ry, cy) = if crescent {
            (272., 62., 20.)
        } else {
            (250., 66., 24.)
        };
        let legacy = 1. - self.peek;
        [
            rx * (self.scale + legacy * (spread - 1.)),
            self.ry + legacy * ry * (0.6 + 0.4 * spread * spread),
            if crescent {
                cy * self.scale * self.sign
            } else {
                cy * legacy
            },
        ]
    }

    pub fn seat(self, sine: f64, depth: f64, spread: f64, crescent: bool) -> (f64, f64) {
        let [rx, ry, cy] = self.curve(spread, crescent);
        (self.x + rx * sine, self.y + cy + ry * self.sign * depth)
    }

    fn name_top(self, place: Place) -> f64 {
        let gap = SYSTEM_HEIGHT * place.radius + NAME_GAP;
        place.y + self.sign * (gap + NAME_ROW / 2.) - NAME_ROW / 2.
    }

    // Exact critically damped step. Changing the target preserves the current position and velocity.
    fn advance(&mut self, velocity: &mut Self, target: Self, dt: f64) {
        const OMEGA: f64 = 6.;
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
        spring(&mut self.ry, &mut velocity.ry, target.ry);
        spring(&mut self.peek, &mut velocity.peek, target.peek);
    }
}

struct Planet {
    seat: f64,
    phase: f64,
    rhythm: f64,
    size: f64,
    lap: f64,
    moon_at: f64,
    moon_roll: f64,
    moon_sizes: Vec<f64>,
    id: String,
    family: Option<u32>,
    kind: usize,
    range: [usize; 2],
    event: [f32; 4],
    name_half: f64,
    behind: f64,
    low: f64,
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
            low,
        ] = seed.map(f64::from);
        Self {
            seat,
            phase,
            rhythm,
            size,
            lap,
            moon_at,
            moon_roll,
            moon_sizes: vec![moon0, moon1],
            id: String::new(),
            family: None,
            kind: 0,
            range: [0; 2],
            event: [-1., 2., -1., 0.],
            name_half,
            behind,
            low,
            lift: 0.0,
            place: Place::default(),
        }
    }

    fn place(&mut self, trace_phase: f64, (shrink, spread): (f64, f64), crescent: bool, fit: Fit) {
        let raw = self.seat + trace_phase;
        let th = if crescent {
            ((2.0 * arc_u(raw) - 1.0) * CRESCENT_ARC.sin()).asin()
        } else {
            raw - 0.22 * (2.0 * raw).sin()
        };
        let (sin, depth) = th.sin_cos();
        let radius = 15.0 * shrink * (1.0 + 0.16 * depth) * self.size * (1.0 + 0.16 * self.lift);
        let (mut x, mut y) = fit.seat(sin, depth, spread, crescent);
        if fit.peek < 1. {
            let side = (EDGE - SYSTEM_WIDTH * radius).max(0.0);
            let top = if crescent { -67. } else { -120. };
            let foot = 303.0 - 24.0 - self.low - NAME_GAP - 14.0;
            x += (1. - fit.peek) * (soft_limit(x, -side, side) - x);
            y += (1. - fit.peek) * (soft_limit(y, top + 24.0 + REACH * radius, foot) - y);
        }
        self.place = Place {
            x,
            y,
            depth,
            radius: radius * fit.scale,
        };
        self.low = SYSTEM_HEIGHT * radius;
    }
}

pub struct Orbit {
    pub(crate) y: f32,
    fits: [Fit; 2],
    targets: [Fit; 2],
    velocities: [Fit; 2],
    pub(crate) crescent: bool,
    planets: Vec<Planet>,
    seats: Option<Vec<f64>>,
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
                p.id = i.to_string();
                p.kind = i % 10;
                p
            })
            .collect();
        Self::from_planets(planets, 0., false, [Fit::IDENTITY; 2])
    }

    fn from_planets(planets: Vec<Planet>, phase: f64, crescent: bool, fits: [Fit; 2]) -> Self {
        let mut orbit = Self {
            y: 0.,
            fits,
            targets: fits,
            velocities: [Fit::default(); 2],
            crescent,
            seats: None,
            name_spans: Vec::new(),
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

    pub(crate) fn set_fit(&mut self, cmd: &Json, open: bool) -> Option<()> {
        let fits = if cmd
            .entries()
            .iter()
            .all(|(k, _)| k == "cmd" || k == "optional")
        {
            [Fit::IDENTITY; 2]
        } else {
            [Fit::parse(cmd, false)?, Fit::parse(cmd, true)?]
        };
        self.targets = fits;
        if !open {
            self.snap_fit();
        }
        Some(())
    }

    pub(crate) fn snap_fit(&mut self) {
        self.velocities = [Fit::default(); 2];
        if self.fits != self.targets {
            self.fits = self.targets;
            self.place();
        }
    }

    pub(crate) fn set_crescent(&mut self, crescent: bool) {
        if self.crescent == crescent {
            return;
        }
        self.crescent = crescent;
        self.place();
    }

    fn place(&mut self) {
        let size = scale(self.len());
        let fit = self.fit();
        for p in &mut self.planets {
            p.place(self.trace_phase, size, self.crescent, fit);
            if fit.peek > 0. {
                p.behind = 0.;
            }
        }
        self.name_spans = place_names(&self.planets, fit);
    }

    pub(crate) fn len(&self) -> usize {
        self.planets.len()
    }
    pub(crate) fn id(&self, i: usize) -> &str {
        &self.planets[i].id
    }
    pub(crate) fn index(&self, id: &str) -> Option<usize> {
        self.planets.iter().position(|p| p.id == id)
    }
    pub(crate) fn roster(&self, values: &[Json], templates: &[[f32; 12]]) -> Option<Self> {
        if values.len() > PLANETS {
            return None;
        }
        let mut planets = Vec::new();
        for (i, v) in values.iter().enumerate() {
            let id = match &v["id"] {
                Json::Str(s) if s.len() <= 256 => quote(s),
                n => n.uint()?.to_string(),
            };
            if planets.iter().any(|p: &Planet| p.id == id) {
                return None;
            }
            let seed = v["seed"].uint().unwrap_or_else(|| {
                id.bytes()
                    .fold(0u32, |a, b| a.wrapping_mul(31).wrapping_add(b as u32))
            });
            let kind = v["kind"].uint().unwrap_or(seed) as usize % templates.len();
            let mut p = Planet::new(templates[kind]);
            p.id = id;
            p.kind = kind;
            let number = |k: &str, default: f64| match &v[k] {
                Json::Null => Some(default),
                Json::Num(x) if x.abs() < 1e8 => Some(*x),
                _ => None,
            };
            p.seat = number("seat", TAU * i as f64 / values.len() as f64)?.rem_euclid(TAU);
            p.size = number("size", 1.)?;
            p.rhythm = number("rhythm", 1.)?;
            p.lap = number("lap", p.lap)?;
            p.name_half = number("name_half", 0.)?;
            let family = if v["family"] == Json::Null {
                0
            } else {
                v["family"].uint()?
            };
            if family > 3 || p.size <= 0. || p.size > 10. || p.lap < 0.01 || p.name_half < 0. {
                return None;
            }
            p.family = Some(family);
            p.moon_sizes.clear();
            if v["moons"] != Json::Null {
                let moons = v["moons"].list()?;
                if moons.len() > MOONS {
                    return None;
                }
                for m in moons {
                    let size = m.number()?;
                    if size <= 0. || size > 2. {
                        return None;
                    }
                    p.moon_sizes.push(size as f64);
                }
            }
            p.phase = seed as f64 % 100.;
            p.behind = 0.;
            if let Some(old) = self.planets.iter().find(|q| q.id == p.id) {
                p.phase = old.phase;
                p.event = old.event;
                p.lift = old.lift;
                p.behind = old.behind;
            }
            planets.push(p);
        }
        let mut next = Self::from_planets(planets, self.trace_phase, self.crescent, self.fits);
        next.y = self.y;
        next.targets = self.targets;
        next.velocities = self.velocities;
        next.seats = self.seats.clone();
        next.hover_k = self.hover_k;
        next.hover_a = self.hover_a;
        Some(next)
    }

    // Keep each system contiguous so the GPU can reduce all its grains to one trail scale.
    pub(crate) fn grains(&mut self, templates: &[Seed]) -> Vec<Seed> {
        let mut rows = templates[..640].to_vec();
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

    pub(crate) fn wave(&self) -> Option<f32> {
        self.planets
            .iter()
            .map(|p| p.event[1])
            .find(|age| (-0.30..0.57).contains(age))
    }

    pub(crate) fn streams(&mut self, closing: bool) {
        if !closing {
            self.seats = None;
            return;
        }
        self.seats.get_or_insert_with(|| {
            let mut a = self
                .planets
                .iter()
                .filter(|p| p.event[2] < 0.)
                .map(|p| p.seat.rem_euclid(TAU))
                .collect::<Vec<_>>();
            a.sort_by(f64::total_cmp);
            a.dedup();
            if a.len() > 5 {
                (0..5).map(|i| a[i * a.len() / 5]).collect()
            } else {
                a
            }
        });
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
        self.trace_phase +=
            0.09 * (1.0 - self.hover_k) * dt * (1.0 + 9.0 * smooth(f64::from(closing) / 0.14));

        // Python fits names against the last drawn positions before advancing the planets.
        let fit = self.fit();
        if fit.peek == 0. {
            self.name_spans = place_names(&self.planets, fit);
        }
        let lift_ease = 1.0 - (-dt / 0.22).exp();
        let size = scale(self.len());
        for (index, planet) in self.planets.iter_mut().enumerate() {
            let lift = f64::from(u8::from(self.hover == Some(index)));
            planet.lift += (lift - planet.lift) * lift_ease;
            if planet.event[0] >= 0. {
                planet.event[1] += dt as f32;
                if planet.event[2] >= 0. {
                    planet.event[2] += dt as f32;
                }
            }
            planet.phase += dt * planet.rhythm;
            planet.place(self.trace_phase, size, self.crescent, fit);

            let Place {
                x,
                y,
                depth,
                radius,
            } = planet.place;
            let r = REACH * radius;
            let behind = !self.crescent && depth < 0.0 && x.abs() < 70.0 + r && y.abs() < 32.0 + r;
            planet.behind = ramp(planet.behind, f64::from(u8::from(behind)), dt / 0.5);
        }
        if fit.peek > 0. {
            self.name_spans = place_names(&self.planets, fit);
        }
    }

    pub fn hit(&self, x: f32, y: f32) -> Option<usize> {
        let mut nearest = None;
        let mut best = f64::INFINITY;
        for (index, planet) in self.planets.iter().enumerate() {
            if planet.event[2] >= 0.
                || planet.event[1] < 0.
                || whole(self.crescent, planet.seat + self.trace_phase) < 0.05
            {
                continue;
            }
            let place = planet.place;
            let (dx, dy) = (f64::from(x) - place.x, f64::from(y - self.y) - place.y);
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
        let (_, spread) = scale(self.len());
        let seats = self.seats.as_deref().unwrap_or_default();
        let lane = self.fit();
        let [rx, ry, cy] = lane.curve(spread, self.crescent);
        bodies[SYSTEMS - 2][..4].copy_from_slice(&[
            self.len() as f32,
            rx as f32,
            ry as f32,
            seats.len() as f32,
        ]);
        for (j, &seat) in seats.iter().enumerate() {
            bodies[SYSTEMS - 1][j] = seat as f32;
        }
        bodies[SYSTEMS - 2][7] = cy as f32;
        let moon_open = (1.0 - MOON_ASPECT * MOON_ASPECT).sqrt();
        for (index, planet) in self.planets.iter().enumerate() {
            let Place {
                x,
                y,
                depth,
                radius,
            } = planet.place;
            let y = y + f64::from(self.y);
            let raw = planet.seat + self.trace_phase;
            let edge = whole(self.crescent, raw);
            bodies[SYSTEMS + index][..3].copy_from_slice(&[
                planet.range[0] as f32,
                planet.range[1] as f32,
                arc_u(raw) as f32,
            ]);
            bodies[SYSTEMS + index][4..8].copy_from_slice(&planet.event);
            let pointed = self.hover == Some(index);
            let dim = if pointed {
                1.0
            } else {
                1.0 - 0.45 * self.hover_k
            };
            let light = (1.0 - 0.85 * smooth(planet.behind)) * dim * edge;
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
            let mut alpha = (0.70 + 0.3 * (0.5 + 0.5 * depth)) * name_light * edge;
            if alpha <= 0.01 || (!pointed && fit < 32.0 && fit < 2.0 * planet.name_half - 0.5) {
                alpha = 0.0;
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
                lane.name_top(planet.place) + f64::from(self.y),
                alpha,
                planet.name_half,
            ]
            .map(|value| value as f32);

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
        let progress = if closing { 1. - open as f64 } else { 0. };
        let k = 1. - peel(progress, 0.);
        let anchor = f64::from(offset + fold_y) + k * f64::from(self.y - fold_y);
        let (sin, cos) = swirl(progress, 0.).1.sin_cos();
        let aspect = rows[SYSTEMS - 2][1] as f64 / rows[SYSTEMS - 2][2] as f64;
        let fit = self.fit();
        let cy = fit.y + f64::from(rows[SYSTEMS - 2][7]);
        let mut comma = "";
        for (i, p) in self.planets.iter().enumerate() {
            let mut alpha = rows[i][10] as f64 * smooth((open as f64 - 0.7) / 0.3);
            let bang = p.event;
            if bang[0] >= 0. {
                if bang[2] >= 2. - 1e-5 {
                    continue;
                }
                alpha *= smooth((bang[1] as f64 / 1.88 - 0.48) / 0.52)
                    * (1. - smooth(bang[2] as f64 / 0.8));
            }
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
            let [left, right] = self.name_spans[i];
            write!(out,r#"{comma}{{"id":{},"index":{i},"x":{px:.4},"y":{py:.4},"depth":{depth:.4},"radius":{:.4},"label_left":{:.4},"label_right":{:.4},"label_top":{:.4},"label_alpha":{alpha:.4},"behind":{},"moons":{}}}"#,
                p.id,radius*k,left*k,right*k,fit.name_top(p.place)*k+anchor,p.behind>0.5,p.moon_sizes.len()).unwrap();
            comma = ",";
        }
    }

    pub fn trace_phase(&self) -> f32 {
        self.trace_phase as f32
    }
}

fn place_names(planets: &[Planet], fit: Fit) -> Vec<[f64; 2]> {
    let (left, right) = (fit.x - EDGE * fit.scale, fit.x + EDGE * fit.scale);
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

fn soft_limit(mut value: f64, lo: f64, hi: f64) -> f64 {
    const WIDTH: f64 = 16.0;
    if lo >= hi {
        return (lo + hi) / 2.0;
    }
    if value > hi - WIDTH {
        value = hi - WIDTH * (-(value - hi + WIDTH) / WIDTH).exp();
    }
    if value < lo + WIDTH {
        value = lo + WIDTH * ((value - lo - WIDTH) / WIDTH).exp();
    }
    value
}
