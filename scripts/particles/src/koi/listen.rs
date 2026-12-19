//! The listening koi leaves acoustic rings behind. The active koi banks around the pond.
use super::common::*;
use super::idle::{depth_cell, freeze, front_depth};
use std::sync::OnceLock;

pub const L1_BODY_COUNT: usize = 1240;
const L3_BODY_COUNT: usize = 1120;
const DIVE_TICKS: u8 = 36;

fn eye_angle(p: V) -> f64 {
    (p.y + 3.6).atan2(p.x + 40.0)
}

// Carry the original indices through both the sampling and the donor swaps.
fn sample<const N: usize>(k: usize) -> [usize; N] {
    use Part::*;
    let fish = &base_sculpture().fish;
    let mut slots = [0; N];
    let mut n = 0;
    for (part, count) in [
        (Body, 526 - 30 * k),
        (Arch, 96 - 4 * k),
        (Eye, 38),
        (Lip, 18),
        (Barbel, 30),
        (Tail, 262 - 14 * k),
        (Dorsal, 84 - 4 * k),
        (Fan, 148 - 6 * k),
        (Pelvic, 38 - 2 * k),
    ] {
        let src: Vec<_> = (0..COUNT).filter(|&i| fish[i].part == part).collect();
        if part == Eye {
            for side in [1.0, -1.0] {
                let mut rim = Vec::new();
                for &i in &src {
                    if fish[i].v == side {
                        if fish[i].u == 1.0 {
                            slots[n] = i;
                            n += 1;
                        } else {
                            rim.push(i);
                        }
                    }
                }
                rim.sort_by(|&a, &b| eye_angle(fish[a].p).total_cmp(&eye_angle(fish[b].p)));
                for j in 0..18 {
                    slots[n] = rim[j * rim.len() / 18];
                    n += 1;
                }
            }
        } else {
            for j in 0..count {
                slots[n] = src[(2 * j + 1) * src.len() / (2 * count)];
                n += 1;
            }
        }
    }
    debug_assert_eq!(n, N);
    let mut donor = 1;
    for j in 0..N {
        let g = fish[slots[j]];
        if matches!(g.part, Eye | Barbel)
            || (matches!(g.part, Tail | Fan) && g.u > 0.92)
            || (k == 2
                && matches!(g.part, Fan | Pelvic)
                && sparkle(j as u32)
                && salt(j as u32) > 0.78)
        {
            while sparkle(donor) || salt(donor) > 0.39 {
                donor += 1;
            }
            slots.swap(j, donor as usize);
            donor += 1;
        }
    }
    slots
}

struct L1Model {
    slot: [usize; COUNT],
    keep: [bool; COUNT],
}

fn ring_angle(j: usize) -> f64 {
    TAU * noise_hash(j as u32 + 645)
}

fn l1_model() -> &'static L1Model {
    static MODEL: OnceLock<L1Model> = OnceLock::new();
    MODEL.get_or_init(|| {
        let fish = &base_sculpture().fish;
        let mut slot = [0; COUNT];
        let mut keep = [false; COUNT];
        slot[..L1_BODY_COUNT].copy_from_slice(&sample::<L1_BODY_COUNT>(0));
        for &i in &slot[..L1_BODY_COUNT] {
            debug_assert!(!keep[i]);
            keep[i] = true;
        }
        let mut scales: Vec<_> = (0..COUNT).filter(|&i| !keep[i]).collect();
        let mut rings: Vec<_> = (L1_BODY_COUNT..COUNT).collect();
        debug_assert_eq!(scales.len(), rings.len());
        scales.sort_by(|&a, &b| fish[a].p.x.total_cmp(&fish[b].p.x));
        rings.sort_by(|&a, &b| ring_angle(a).cos().total_cmp(&ring_angle(b).cos()));
        for (j, i) in rings.into_iter().zip(scales) {
            slot[j] = i;
        }
        L1Model { slot, keep }
    })
}

pub fn is_l1_body_slot(i: usize) -> bool {
    i < COUNT && l1_model().keep[i]
}

fn current_model() -> &'static [usize; L3_BODY_COUNT] {
    static MODEL: OnceLock<[usize; L3_BODY_COUNT]> = OnceLock::new();
    MODEL.get_or_init(|| sample(2))
}

fn view(mut p: V) -> V {
    rotate(&mut p.y, &mut p.z, -0.57);
    rotate(&mut p.x, &mut p.y, -0.145);
    p
}

struct Scene {
    f: f64,
    w: f64,
    bank: f64,
    yaw: f64,
    pitch: f64,
    center: V,
    orbit: Option<f64>,
}

impl Scene {
    fn glide(f: f64, hold: f64, dive: f64) -> Self {
        Self {
            f,
            w: 4.0 * f + 0.28 * (2.0 * f).sin(),
            bank: (-0.25 + 0.15 * (2.0 * f - 0.6).sin()) * 0.65 - 0.14 * dive,
            yaw: -0.195 + 0.055 * (f + 0.55).sin() + 0.36 * dive,
            pitch: mix(0.06 + 0.215 * (2.0 * f + 0.65).cos(), -0.32, dive),
            center: V::new(
                -1.2 + 0.78 * f.sin(),
                9.5 * (2.0 * f + 0.32).sin() * (1.0 - 0.28 * hold),
                5.0 * f.cos(),
            ),
            orbit: None,
        }
    }

    fn angle(&self, orbit: f64, x: f64) -> f64 {
        orbit - 0.0205 * x + 0.055 * (0.055 * x + self.f).sin()
    }

    fn axis(&self, mut p: V, x: f64) -> V {
        rotate(&mut p.y, &mut p.z, self.bank);
        if let Some(orbit) = self.orbit {
            let a = self.angle(orbit, x);
            let b = (32.0 * a.cos()).atan2(38.0 * a.sin());
            rotate(&mut p.x, &mut p.z, -b);
            view(p)
        } else {
            rotate(&mut p.x, &mut p.y, self.pitch);
            rotate(&mut p.x, &mut p.z, self.yaw);
            p
        }
    }

    fn swim(&self, mut p: V) -> V {
        let x = p.x;
        let r = sq(sat((x + 24.0) / 84.0));
        let beat = self.w - 0.077 * x;
        p.z += r * 9.3 * beat.sin() + 0.73 * (self.w + 0.6).sin() * sat((-x - 14.0) / 38.0);
        p.y += r * 5.5 * (beat + 0.73).sin() + 0.32 * beat.sin();
        if let Some(orbit) = self.orbit {
            let path = |x| {
                let a = self.angle(orbit, x);
                view(V::new(
                    38.0 * a.cos(),
                    3.6 * (2.0 * a + 0.54).sin() + 2.0 * self.f.sin(),
                    32.0 * a.sin(),
                ))
            };
            p.x = 0.0;
            let mut pos = path(x).add(self.axis(p.scale(0.8), x));
            if x > 18.0 {
                let bend = ramp(orbit, 0.1, 1.09) * ramp(orbit, 2.35, 1.54);
                let mut trail = V::new(x - 18.0, p.y, p.z);
                rotate(&mut trail.x, &mut trail.y, 0.44 + 0.045 * beat.sin());
                rotate(&mut trail.x, &mut trail.z, -0.97);
                pos = between(pos, path(18.0).add(trail.scale(0.8)), bend);
            }
            p = pos;
        } else {
            p.z += (0.052 * x - self.w).sin() * ease((x + 39.0) / 70.0) * 7.0;
            p = self.axis(p.scale(0.978), x).add(self.center);
        }
        let lens = 520.0 / (520.0 - p.z);
        V::new(p.x * lens, p.y * lens, p.z)
    }

    fn koi(&self, sources: &[usize], light: impl Fn(f64) -> f64, state: &mut [KoiState]) {
        use Part::*;
        let fish = &base_sculpture().fish;
        let current = self.orbit.is_some();
        let facing = self.axis(V::new(0.0, 0.0, 1.0), -40.0).z;
        let eyes = [-1.0, 1.0].map(|side| self.swim(V::new(-40.0, -4.3, side * 7.3)));
        let mut depth = [-100.0_f64; 4096];
        for (j, &source) in sources.iter().enumerate() {
            let Grain {
                mut p,
                part,
                power,
                u,
                v,
                tone,
            } = fish[source];
            let x = p.x;
            let beat = self.w - 0.077 * x;
            match part {
                Tail => {
                    p.y += (p.y - 1.0)
                        * u
                        * (0.105 * (beat - 0.7).sin() + 0.08 * (2.0 * self.f - u).sin());
                    p.z += u * u * 4.8 * (beat - 1.2 * u).sin();
                    if let Some(orbit) = self.orbit {
                        let a = self.angle(orbit, x);
                        rotate(
                            &mut p.y,
                            &mut p.z,
                            u * (0.55 * a.sin() + 0.26 * a.cos() + 0.11 * beat.sin()),
                        );
                    }
                }
                Fan | Pelvic => {
                    let side = if p.z > 0.0 { 1.0 } else { -1.0 };
                    let e = self.w - 0.85 * u + side * 0.45;
                    p.y += u * 2.6 * e.sin();
                    p.x += u * 3.1 * e.cos();
                    p.z += side * u * 4.0 * e.cos();
                    let face = self.axis(V::new(0.0, 0.0, 1.0), x).z.abs();
                    let tuck = 0.14 + 0.81 * ease((0.91 - face) / 0.60);
                    let (wall, root) = if part == Fan {
                        (8.5, -28.0)
                    } else {
                        (4.5, 0.0)
                    };
                    p.z = side * (wall + (side * p.z - wall).max(0.0) * (1.0 - 0.8 * tuck));
                    p.y = (p.y - 5.0) * (1.0 - 0.45 * tuck);
                    p.x += 7.0 * u * tuck - root;
                    rotate(&mut p.x, &mut p.y, -0.47 * tuck);
                    p.x += root;
                    p.y += 5.0;
                }
                Dorsal => {
                    p.y += (p.y + 11.0) * 0.12 * beat.sin();
                    p.z += 2.2 * u * (beat - 0.6).sin();
                }
                Barbel => {
                    let a = self.w - 2.0 * u + v;
                    p.y += u * (1.32 * a.sin() + 0.66 * (self.f - u).cos());
                    p.x += u * 0.9 * a.cos();
                }
                _ => {}
            }
            let mut pos = self.swim(p);
            if current && matches!(part, Fan | Pelvic) {
                let t = sat((p.x + 52.0) / 76.0);
                let belly = self
                    .swim(V::new(p.x, koi_spine(t) + 0.88 * koi_radius(t), 0.0))
                    .y;
                if pos.y > belly - 7.0 {
                    pos.y = belly - 7.0 + 9.7 * ((pos.y - belly + 7.0) / 12.0).tanh();
                }
            }
            let front = self.axis(V::new(0.0, p.y, p.z), x).z;
            let mut d = power * (0.37 + 0.83 * ease((front + 7.0) / 14.0));
            if part == Fan {
                d *= if current { 0.85 - 0.42 * u } else { 1.16 };
            } else if part == Tail {
                d = power * (0.61 + 0.46 * u);
            }
            if matches!(part, Dorsal | Arch) || (part == Body && v < -0.25) {
                d *= 1.0 + light(x) * 0.64;
            }
            d *= if sparkle(j as u32) {
                0.55
            } else {
                1.1 - 0.27 * salt(j as u32)
            };
            if part == Eye {
                let c = eyes[usize::from(v > 0.0)];
                pos = if u == 1.0 {
                    c.add(V::new(-0.68, -0.84, 2.0))
                } else {
                    let a = eye_angle(p);
                    c.add(V::new(4.72 * a.cos(), 4.57 * a.sin(), 0.0))
                };
                d = (if u == 1.0 { 5.4 } else { 0.235 }) * ease((v * facing + 0.24) / 0.48);
            }
            let cell = depth_cell(pos.x, pos.y);
            depth[cell] = depth[cell].max(pos.z);
            state[if current { j } else { source }] =
                KoiState::simple(pos.x, pos.y, 0.0, 0.0, d, pos.z, tone);
        }

        // The current shares the depth pass. The acoustic rings use their own fin clearance.
        let count = if current { COUNT } else { sources.len() };
        for j in 0..count {
            let p = &mut state[if current { j } else { sources[j] }];
            if j >= sources.len() || fish[sources[j]].part != Eye {
                let front = front_depth(&depth, depth_cell(p.x, p.y));
                p.d *= 1.0 - 0.85 * ease((front - p.z - 3.0) / 11.0);
                for (side, eye) in [-1.0, 1.0].into_iter().zip(eyes) {
                    let dist = (eye.x - p.x).hypot(eye.y - p.y);
                    p.d *= 1.0 - ease((side * facing + 0.24) / 0.48) * ease((5.8 - dist) / 1.45);
                }
            }
            p.z = (p.z / 146.0 - 0.17).min(0.08);
            let b = TAU * salt(j as u32);
            p.x += 0.14 * (b + self.f).cos();
            p.y += 0.14 * (b + self.f).sin();
            let h = (j as u32).wrapping_mul(2_654_435_761);
            p.d *= if h % 100 < 14 {
                let frequency = if h & 256 != 0 { 2.0 } else { 1.0 };
                0.9 + 0.52 * (frequency * self.f + b * 0.25).sin()
            } else {
                0.95
            };
        }
    }
}

// Keep the two preceding samples so the shutter can use a centered difference.
struct Frames {
    previous: Box<[(f64, f64, f64)]>,
    middle: Box<[KoiState]>,
}

impl Frames {
    fn new(frame: &[KoiState]) -> Self {
        Self {
            previous: frame.iter().map(|p| (p.x, p.y, p.d)).collect(),
            middle: Box::from(frame),
        }
    }

    fn present(&mut self, next: &mut [KoiState], smooth_light: bool) {
        for ((prev, mid), out) in self
            .previous
            .iter_mut()
            .zip(self.middle.iter_mut())
            .zip(next)
        {
            let vx = 30.0 * (out.x - prev.0);
            let vy = 30.0 * (out.y - prev.1);
            let shutter = 0.52_f64.min(36.0 / vx.hypot(vy).max(1.0));
            let light = prev.2 + 2.0 * mid.d + out.d;
            *prev = (mid.x, mid.y, mid.d);
            std::mem::swap(out, mid);
            out.vx = vx * shutter;
            out.vy = vy * shutter;
            if smooth_light {
                out.d = 0.25 * light;
            }
        }
    }
}

// Six-unit cells bound the search for a lit grain behind each ripple.
struct FinGap {
    first: [usize; 24 * 24],
    next: [usize; COUNT],
}

impl FinGap {
    fn cell(x: f64, y: f64) -> usize {
        let axis = |x: f64| ((12.0 + x / 6.0) as usize).clamp(1, 22);
        axis(x) + 24 * axis(y)
    }

    fn new(body: &[usize], state: &[KoiState]) -> Self {
        let mut grid = Self {
            first: [COUNT; 24 * 24],
            next: [COUNT; COUNT],
        };
        for &i in body {
            let p = state[i];
            if p.d > 0.04 {
                let cell = Self::cell(p.x, p.y);
                grid.next[i] = grid.first[cell];
                grid.first[cell] = i;
            }
        }
        grid
    }

    fn clearance(&self, p: V, state: &[KoiState]) -> f64 {
        let cell = Self::cell(p.x, p.y);
        let mut gap = 36.0_f64;
        for row in [cell - 24, cell, cell + 24] {
            for &first in &self.first[row - 1..=row + 1] {
                let mut i = first;
                while i != COUNT {
                    let g = state[i];
                    gap = gap.min(sq(g.x - p.x) + sq(g.y - p.y));
                    if gap <= 6.0 {
                        return 0.0;
                    }
                    i = self.next[i];
                }
            }
        }
        ramp(gap, 6.0, 36.0)
    }
}

pub struct ListenState {
    turns: f64,
    hold_ticks: u8,
    dive_ticks: u8,
    diving: bool,
    levels: [f64; 64],
    path_hist: [V; 128],
    tick: usize,
    frames: Option<Frames>,
}

impl ListenState {
    pub fn new() -> Self {
        Self {
            turns: 0.0,
            hold_ticks: 0,
            dive_ticks: 0,
            diving: false,
            levels: [0.0; 64],
            path_hist: [V::default(); 128],
            tick: 0,
            frames: None,
        }
    }

    pub fn reset(&mut self) {
        *self = Self::new();
    }

    pub fn start_dive(&mut self) {
        self.diving = self.frames.is_some() && self.dive_ticks < DIVE_TICKS;
    }

    pub fn cancel_dive(&mut self) {
        // An interrupted dive retraces its gather on the same swim clock.
        self.diving = false;
    }

    pub fn step_dive(&mut self, reduced_motion: bool, state: &mut [KoiState; COUNT]) -> bool {
        if reduced_motion {
            self.still(state);
            return true;
        }
        if !self.diving {
            return true;
        }
        self.dive_ticks += 1;
        self.advance(0.0, state);
        self.diving = self.dive_ticks < DIVE_TICKS;
        !self.diving
    }

    pub fn step(
        &mut self,
        transcribing: bool,
        mic_level: f64,
        reduced_motion: bool,
        state: &mut [KoiState; COUNT],
    ) {
        if reduced_motion {
            self.still(state);
            return;
        }
        if self.frames.is_none() {
            self.render(state);
            self.frames = Some(Frames::new(state));
        }
        self.cancel_dive();
        self.dive_ticks = self.dive_ticks.saturating_sub(1);
        self.hold_ticks = if transcribing {
            (self.hold_ticks + 1).min(30)
        } else {
            self.hold_ticks.saturating_sub(1)
        };
        self.advance(mic_level, state);
    }

    fn still(&mut self, state: &mut [KoiState; COUNT]) {
        self.reset();
        self.render(state);
        freeze(state);
    }

    fn advance(&mut self, mic_level: f64, state: &mut [KoiState; COUNT]) {
        let prev = self.levels[self.tick % 64];
        let level = if mic_level.is_finite() {
            sat(mic_level)
        } else {
            0.0
        };
        let time = if level > prev { 0.025 } else { 0.060 };
        // 1920 ticks span whole cycles of both histories and the 120-tick rings.
        self.tick = (self.tick + 1) % 1920;
        self.levels[self.tick % 64] = mix(prev, level, 1.0 - (-DT / time).exp());
        let hold = ease(self.hold_ticks as f64 / 30.0);
        self.turns = fract(self.turns + DT * mix(1.0 / 6.0, 1.0 / 3.6, hold));
        self.render(state);
        if let Some(frames) = &mut self.frames {
            frames.present(state, false);
        }
    }

    fn swell_at(&self, lag_secs: f64) -> f64 {
        let lag = (lag_secs * 60.0).clamp(0.0, 63.0);
        let i = (self.tick + 64 - lag as usize) % 64;
        mix(self.levels[i], self.levels[(i + 63) % 64], fract(lag))
    }

    fn response(&self, lag: f64) -> f64 {
        0.34 * self.swell_at(lag)
            + 0.28 * self.swell_at(lag + 0.045)
            + 0.22 * self.swell_at(lag + 0.092)
            + 0.16 * self.swell_at(lag + 0.15)
    }

    fn render(&mut self, state: &mut [KoiState; COUNT]) {
        let model = l1_model();
        let body = &model.slot[..L1_BODY_COUNT];
        let hold = ease(self.hold_ticks as f64 / 30.0);
        // The shutter displays the middle sample, one tick behind the projection.
        let dive = ramp(self.dive_ticks as f64, 0.0, f64::from(DIVE_TICKS - 1));
        let scene = Scene::glide(TAU * self.turns, hold, dive);
        scene.koi(body, |x| self.swell_at(0.006 * (x + 55.0)), state);
        let gap = FinGap::new(body, state);
        let trunk = scene.swim(V::new(15.0, 6.0, 0.0));
        if self.frames.is_none() {
            self.path_hist.fill(trunk);
        }
        self.path_hist[self.tick % 128] = trunk;
        for j in L1_BODY_COUNT..COUNT {
            let i = model.slot[j];
            let tick = (self.tick + 40 * (j % 3)) % 120;
            let age = sat(tick as f64 / 96.0);
            let rewind = ramp(tick as f64, 96.0, 120.0);
            let center = between(
                self.path_hist[(self.tick + 128 - tick) % 128],
                trunk,
                rewind,
            );
            let q = ring_angle(j);
            let front = 0.5 + 0.5 * q.sin();
            let scatter = noise_hash(j as u32 + 92) + noise_hash(j as u32 + 812) - 1.0;
            let mut radius = 6.0 + 33.0 * (1.0 - sq(1.0 - age)) * (1.0 - rewind);
            radius *= 1.0
                + 0.031 * (3.0 * q + center.y * 0.14).sin()
                + 0.019 * (7.0 * q - age * 3.0).cos()
                + (0.045 + 0.11 * age) * scatter;
            radius *= 1.0 - 0.12 * hold;
            let ring = center.add(V::new(
                radius * q.cos(),
                0.68 * radius * q.sin(),
                0.65 * radius * q.sin() - 21.0,
            ));
            let voice = self.response(0.24 * age);
            let mut glow = (0.31 + 0.68 * voice)
                * (0.33 + 0.67 * front)
                * (0.34 + 0.66 * noise_hash(j as u32 + 43));
            glow *= ramp(age, 0.0, 0.23) * ramp(age, 1.0, 0.56) * ramp(ring.x, -23.0, -12.0);
            if sparkle(i as u32) {
                glow *= 0.39;
            }
            if glow > 0.0 {
                glow *= gap.clearance(ring, state);
            }
            let tone = if j % 4 == 0 { 2 } else { 1 };
            state[i] = KoiState::simple(ring.x, ring.y, 0.0, 0.0, glow, ring.z / 48.0, tone);
        }

        // Track the far tail tip without shortening the resting sculpture.
        let (mut left, mut right) = (1.0, 1.0);
        for p in state.iter() {
            left += (4.0 * (-p.x - 60.4)).exp();
            right += (4.0 * (p.x - 60.4)).exp();
        }
        let pan = (right / left).ln() / 4.0 - 1.65;
        let scale = 1.0 - 0.76 * dive;
        for (p, &body) in state.iter_mut().zip(&model.keep) {
            p.x = (p.x - pan) * scale;
            p.y = p.y * scale + 3.0 * dive;
            if body {
                p.d *= (1.0 + 0.48 * dive * (1.0 - dive)) * (1.0 - 0.68 * dive);
                p.z -= 0.32 * dive;
            } else {
                p.d *= ramp(dive, 0.82, 0.0);
            }
        }
    }
}

fn current_pulse(f: f64) -> f64 {
    0.28 + 0.16 * (2.0 * f).sin() + 0.10 * (3.0 * f + 0.7).cos()
}

fn current_frame(tick: usize, state: &mut [KoiState]) {
    let f = TAU * tick as f64 / 360.0;
    let orbit = f - 2.14 + 0.105 * (2.0 * f - 0.6).sin() + 0.06 * f.sin();
    let scene = Scene {
        f,
        w: 4.0 * f + 0.28 * (2.0 * f).sin(),
        bank: 0.06 + 0.105 * (2.0 * f - 0.7).sin(),
        orbit: Some(orbit),
        yaw: 0.0,
        pitch: 0.0,
        center: V::default(),
    };
    let pulse = current_pulse(f);
    let rand = |j: usize| noise_hash(j as u32 + 11041);
    for (j, out) in state[L3_BODY_COUNT..].iter_mut().enumerate() {
        let i = j + L3_BODY_COUNT;
        let b = TAU * fract(j as f64 * 0.754_877_666_25 + 0.47);
        let u = fract(j as f64 * 0.618_033_988_75 + 0.19);
        let h = rand(j + 72) - 0.5;
        let depth = 2.0 * rand(j + 500);
        let age = u + 0.02 * (8.0 * u + 2.0 * f + b).sin();
        let a =
            orbit - 1.24 - (2.85 + 0.21 * depth) * age + 0.31 * (f + depth).sin() + 0.22 * depth;
        let wave = current_pulse(f - TAU * 0.54 * age / 6.0);
        let bloom = 0.56 * pulse + 0.44 * wave;
        let radial = 2.8 * (3.0 * a - f + 0.9 * depth).sin()
            + 2.1 * (2.0 * a + f).cos()
            + (if j % 7 == 0 { 7.0 } else { 2.8 }) * h;
        let r = 28.0
            + 9.1 * depth
            + radial
            + (5.0 + 1.4 * depth) * bloom
            + 4.3 * (4.0 * age + depth).sin();
        let y = 3.7 * (2.0 * a + 0.54).sin()
            + 1.6 * (4.0 * a + f + depth * 0.8).sin()
            + 1.25 * (rand(j + 394) - 0.5);
        let p = view(V::new(r * a.cos(), y, 0.85 * r * a.sin()));
        let lace = sq((2.0 * a + 2.0 * f + depth * 1.1).sin());
        let mut d = 0.60
            * (0.038 + 0.42 * bloom + 0.25 * wave)
            * (0.08 + 1.06 * lace)
            * (0.05 + 0.95 * (0.5 * TAU * sat(age)).sin());
        d *= (if sparkle(i as u32) { 0.32 } else { 1.42 }) / (1.0 + 1.45 * salt(i as u32))
            * (0.5 + rand(j + 901));
        let tone = if i % 4 == 1 { 1 } else { 2 };
        *out = KoiState::simple(p.x, p.y, 0.0, 0.0, d, p.z, tone);
    }
    scene.koi(
        current_model(),
        |x| pulse * (0.6 + 0.4 * (0.17 * x - 5.0 * f).cos()),
        state,
    );
}

fn cap_fins(state: &mut [KoiState]) {
    let fish = &base_sculpture().fish;
    let diameter = |i: usize, p: &KoiState| {
        let stretch = ((p.vx.hypot(p.vy) - 18.0) / 145.0).max(0.0);
        (2.7 + 1.55 * salt(i as u32))
            * (if sparkle(i as u32) { 1.08 } else { 1.0 })
            * (1.0 + stretch)
    };
    let mut body = [0.0; 466];
    let mut n = 0;
    for (i, &source) in current_model().iter().enumerate() {
        if fish[source].part == Part::Body {
            body[n] = diameter(i, &state[i]) * (1.0 + 0.28 * state[i].z);
            n += 1;
        }
    }
    debug_assert_eq!(n, body.len());
    body.sort_unstable_by(f64::total_cmp);
    let cap = 0.5 * (body[n / 2 - 1] + body[n / 2]);
    for (i, &source) in current_model().iter().enumerate() {
        if matches!(fish[source].part, Part::Fan | Part::Pelvic) {
            let p = &mut state[i];
            p.z = p.z.min((cap / diameter(i, p) - 1.0) / 0.28);
        }
    }
}

pub struct CurrentState {
    tick: usize,
    frames: Option<Frames>,
}

impl CurrentState {
    pub fn new() -> Self {
        Self {
            tick: 0,
            frames: None,
        }
    }

    pub fn reset(&mut self) {
        *self = Self::new();
    }

    pub fn step(&mut self, reduced_motion: bool, state: &mut [KoiState; COUNT]) {
        if reduced_motion {
            self.reset();
            current_frame(0, state);
            freeze(state);
        } else {
            let frames = self.frames.get_or_insert_with(|| {
                current_frame(359, state);
                let mut frames = Frames::new(state);
                current_frame(0, &mut frames.middle);
                frames
            });
            self.tick = (self.tick + 1) % 360;
            current_frame(self.tick, state);
            frames.present(state, true);
        }
        cap_fins(state);
    }
}
