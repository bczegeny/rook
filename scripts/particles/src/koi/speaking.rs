//! Syllables send waves from the heart of the lotus through its petals and into the water.
use super::common::*;
use super::idle::{IdleGoal, freeze, spring_grain};
use std::sync::OnceLock;

const HEART: V = V::new(0.0, 21.0, 0.0);

fn curl(p: V, t: f64) -> V {
    let flow = |k: V, axis: V, phase: f64| {
        k.unit3()
            .cross(axis)
            .scale((k.x * p.x + k.y * p.y + k.z * p.z + phase).cos())
    };
    flow(V::new(0.19, 0.07, -0.13), V::new(0.0, 1.0, 0.0), 1.43 * t)
        .add(flow(
            V::new(-0.08, 0.21, 0.12),
            V::new(0.0, 0.0, 1.0),
            -1.71 * t,
        ))
        .add(flow(V::new(0.31, -0.17, 0.29), V::new(1.0, 0.0, 0.0), 2.24 * t).scale(0.47))
}

#[derive(Clone, Copy, Default)]
struct Syllable {
    start: f64,
    loud: f64,
    strength: f64,
}

#[derive(Default)]
struct Response {
    light: f64,
    push: f64,
    echo: f64,
}

struct LotusVoice {
    waves: [Syllable; 6],
    size: usize,
    armed: bool,
    envelope: f64,
    trough: f64,
    last: f64,
    t: f64,
}

impl LotusVoice {
    fn new() -> Self {
        Self {
            waves: [Syllable::default(); 6],
            size: 0,
            armed: true,
            envelope: 0.0,
            trough: 0.0,
            last: -10.0,
            t: 0.0,
        }
    }

    fn advance(&mut self, now: f64, level: f64) {
        self.t = now;
        let prev = self.envelope;
        let said = level.powf(0.55);
        let time = if said > prev { 0.04_f64 } else { 0.12 };
        self.envelope += (said - prev) * (1.0 - (-1.0 / (60.0 * time)).exp());
        if self.envelope < prev && !self.armed {
            self.armed = true;
            self.trough = self.envelope;
        }
        self.trough = self.trough.min(self.envelope);
        if self.armed && self.envelope - self.trough > 0.1 && now - self.last >= 0.15 {
            self.waves.rotate_right(1);
            self.waves[0] = Syllable {
                start: now,
                loud: self.envelope,
                strength: 0.0,
            };
            self.size = (self.size + 1).min(6);
            self.last = now;
            self.armed = false;
        }
        while self.size > 0 && now - self.waves[self.size - 1].start >= 1.1 {
            self.size -= 1;
        }
        for w in &mut self.waves[..self.size] {
            let age = now - w.start;
            if age < 0.2 {
                w.loud = w.loud.max(self.envelope);
            }
            let p = age / 1.1;
            w.strength = w.loud * ease(p / 0.12) * (0.25 * TAU * p).cos();
        }
    }

    fn at(&self, distance: f64, drag: f64) -> Response {
        let mut r = Response::default();
        let away = distance * TAU / 210.0;
        for w in &self.waves[..self.size] {
            let age = self.t - w.start;
            let u = away - 0.5 * TAU * (age / 1.1);
            if u.abs() < 0.7 {
                r.light += 0.5 * w.strength * (1.0 + (u * TAU / 1.4).cos());
            }
            let dt = age - distance * 1.1 / 105.0;
            let swell = |x: f64| {
                if x < 0.0 {
                    ease(1.0 + x / 0.125)
                } else {
                    bell(x, 0.194) - 0.21 * bell(x - 0.363, 0.103)
                }
            };
            r.push += w.strength * swell(dt);
            r.echo += w.strength * swell(dt - drag);
        }
        r
    }
}

fn stream(s: f64) -> (f64, f64) {
    let s = fract(s);
    if s > 0.93 {
        return (1.0 - ease((s - 0.93) / 0.07), 0.0);
    }
    let q = s / 0.93;
    (
        q + 0.145 * (q * TAU * 0.5).sin(),
        ease(q / 0.12) * ease((1.0 - q) / 0.031),
    )
}

struct Scene<'a> {
    goals: &'a mut [(IdleGoal, u8)],
    depth: &'a mut [f64],
    n: usize,
    sound: &'a LotusVoice,
    phase: f64,
    tilt: f64,
    yaw: f64,
    hover: f64,
}

impl Scene<'_> {
    fn camera(&self, p: V) -> V {
        let (s, c) = self.tilt.sin_cos();
        V::new(p.x, p.z * s - p.y * c, p.z * c + p.y * s)
    }

    fn add(&mut self, mut p: V, d: f64, tone: u8, water: bool, gather: f64) {
        if !water {
            p.y += self.hover;
        }
        p = self.camera(p);
        let f = 340.0 / (340.0 - p.z);
        let (x, y) = (p.x * f, p.y * f + 7.0);
        let cell = (y + 64.0).floor().clamp(0.0, 126.0) as usize * 128
            + (x + 64.0).floor().clamp(0.0, 126.0) as usize;
        self.goals[self.n] = (
            IdleGoal {
                x,
                y,
                d,
                z: p.z,
                cell,
                gather,
            },
            tone,
        );
        self.n += 1;
        if water || d < 0.001 {
            return;
        }
        let opacity = ease(d / 0.055);
        let footprint = |v: f64| {
            let center = v.trunc() + 64.0;
            (center - 3.0).clamp(0.0, 127.0) as usize..=(center + 3.0).clamp(0.0, 127.0) as usize
        };
        for j in footprint(y) {
            let dy = sq(j as f64 - 64.0 - y);
            for i in footprint(x) {
                let z = &mut self.depth[j * 128 + i];
                let r2 = sq(i as f64 - 64.0 - x) + dy;
                *z = z.max(p.z - 1.05 * r2 - 115.0 * (1.0 - opacity * ease((9.0 - r2) / 5.0)));
            }
        }
    }

    fn stamens(&mut self) {
        let t = self.sound.t;
        for i in 0..300 {
            let pollen = i >= 254;
            let seed = noise_hash(i + 741);
            let q = TAU * seed;
            let (u, opacity) = stream(i as f64 * 0.754877666 + 0.16 * t);
            let a = 2.39996323 * i as f64 + self.yaw + t * (0.33 + 0.14 * seed) + u * 1.8;
            let r = (if pollen {
                4.0 + 8.0 * seed
            } else {
                10.0 * fract(i as f64 * 0.56984029 + 0.73).sqrt()
            }) * (0.77 + 0.32 * (3.0 * u).sin());
            let mut p = HEART.add(V::new(
                r * a.cos(),
                -5.0 + u * 10.0 - 3.0 * sq(r / 10.0),
                r * a.sin(),
            ));
            if pollen {
                p.y += u * (11.0 + 4.0 * seed);
            }
            let w = self.sound.at(p.sub(HEART).len3(), 0.11);
            let lift = if pollen {
                12.0 * w.echo * u
            } else {
                2.8 * w.push
            };
            p = p
                .add(p.sub(HEART).unit3().scale(2.6 * w.push))
                .add(curl(p, t).scale(0.74 + 1.32 * w.push));
            p.y += lift;
            let mut d = (0.24 + 0.34 * seed)
                * (1.0 + 0.84 * w.light + 0.9 * self.sound.envelope + 0.5 * w.push);
            d *= if pollen {
                0.49 + 1.68 * w.echo
            } else {
                0.65 + 0.35 * (q + u * 2.6).sin()
            };
            let tone = if pollen { 2 } else { u8::from(i % 4 == 0) };
            self.add(
                p,
                opacity * d * if sparkle(self.n as u32) { 0.53 } else { 1.0 },
                tone,
                false,
                0.8,
            );
        }
    }

    fn petals(&mut self, tier: u32, count: u32, petals: u32) {
        let t = self.sound.t;
        let (span, offset, radius, height, dip) = match tier {
            1 => (10.4, 0.02, 23.0, 38.0, 9.0),
            2 => (13.2, 0.59, 40.0, 20.0, 4.0),
            _ => (14.2, 0.09, 52.5, 1.0, 0.0),
        };
        let layer = tier as f64;
        for j in 0..petals {
            let id = 50 * tier + j;
            let variation = noise_hash(id + 101) - 0.5;
            let a = TAU * (j as f64 + offset) / petals as f64 + self.yaw + 0.055 * variation;
            let radial = V::new(a.cos(), 0.0, a.sin());
            let side = V::new(-a.sin(), 0.0, a.cos());
            let tip_r = radius + variation * 4.0;
            let tip_h = height + 3.0 * variation + 1.3 * (3.0 * a + 0.72 * t).sin()
                - dip * (a - self.yaw + 0.29).sin();
            let base = 1.0 + 3.0 * layer;
            let surface = |u: f64, v: f64| {
                let arc = (0.5 * TAU * u).sin();
                let width = span * arc.max(0.0).powf(0.78) * (0.7 + 0.49 * u);
                let roll = v * v * width * (0.62 + 0.085 * (a * 3.0).sin());
                let r = mix(base, tip_r, u) + (if tier == 3 { 4.0 } else { 7.0 }) * arc
                    - roll * (1.23 - 0.32 * layer);
                let mut h = mix(-1.0 - 4.0 * layer, tip_h, u) - arc * (4.0 + layer * 0.4)
                    + roll * (0.28 + 0.29 * layer);
                let flank = width * v
                    + arc * (variation * 3.0 + 2.6 * u)
                    + 2.3 * u * u * (a * 2.0 + 0.37 * t).sin();
                h += v * arc * (1.6 * (2.0 * a + u * 3.0).sin() + 0.82 * (t + a).cos());
                radial
                    .scale(r)
                    .add(side.scale(flank))
                    .add(V::new(0.0, h, 0.0))
            };
            let samples = count / petals + u32::from(j < count % petals);
            for k in 0..samples {
                let seed = noise_hash(self.n as u32 + 113);
                let q = TAU * seed;
                let (u, opacity) = stream(
                    (k as f64 + 0.5) / samples as f64
                        + 0.067 * t
                        + id as f64 * 0.376
                        + 0.005 * (q + t).sin(),
                );
                let mut v = 2.0 * fract(k as f64 * 0.618033989 + id as f64 * 0.413) - 1.0;
                v += 0.13 * (t * 1.07 + q + u * 3.0).sin() * (1.0 - v * v);
                let mut p = surface(u, v);
                let du = surface(u + 0.001, v).sub(surface(u - 0.001, v));
                let dv = surface(u, v + 0.001).sub(surface(u, v - 0.001));
                let normal = du.cross(dv).unit3();
                p = p.add(normal.scale(
                    (noise_hash(self.n as u32 + 661) - 0.5) * 1.86 + 0.38 * (q + t * 1.58).sin(),
                ));
                let distance = p.sub(HEART).len3();
                let w = self.sound.at(distance, 0.032 + 0.114 * u * u * layer / 3.0);
                let push = mix(w.push, w.echo, 0.63 * u);
                let swell = push * (0.63 + 0.37 * u);
                let swirl = curl(p, t + seed * 0.26);
                p = p
                    .add(radial.scale(7.7 * swell))
                    .add(normal.scale(3.85 * push))
                    .add(side.scale(1.6 * push * (4.0 * u + q * 0.28 + a).sin()));
                p = p
                    .add(swirl.scale(0.41 + 0.73 * push))
                    .add(V::new(0.0, 5.3 * push, 1.7 * push));
                let rim = sq(1.0 - self.camera(normal).z.abs());
                let sun = (-0.36 * normal.x + 0.76 * normal.y + 0.54 * normal.z).abs();
                let light = 0.145 + 0.27 * sun + 1.05 * rim + 0.83 * sq(v);
                let warmth = bell(distance, 21.0);
                let mut d = (0.42 + 0.62 * seed)
                    * light
                    * (0.95 - 0.072 * layer)
                    * (0.017 + 0.983 * ease((u - 0.13) / 0.57));
                d *= 1.0
                    + 0.32 * warmth
                    + (1.42 + 0.8 * warmth) * w.light
                    + 0.19 * self.sound.envelope * warmth;
                d *= 0.81 + 0.19 * (6.5 * v - 0.4 * u + 0.13 * t.sin()).cos();
                d *= 1.0 - 0.09 * ease((v.abs() - 0.8) / 0.2);
                let tone = if tier == 3 || (tier == 1 && seed > 0.42) {
                    2
                } else {
                    1
                };
                self.add(
                    p,
                    d * opacity * if sparkle(self.n as u32) { 0.52 } else { 1.0 },
                    tone,
                    false,
                    0.87 - 0.14 * layer * u,
                );
            }
        }
    }

    fn water(&mut self) {
        let t = self.sound.t;
        for i in 0..212 {
            let seed = noise_hash(i + 209);
            let a = 2.39996323 * i as f64 + 0.093 * t + 0.09 * (1.6 * t + seed * 6.0).sin();
            let r = 18.0
                + 33.0 * fract(0.37 + i as f64 * 0.754877666).sqrt()
                + 2.0 * (3.0 * a + t).sin()
                + 1.3 * (7.0 * a - 0.7 * t).cos();
            let mut p = V::new(
                r * a.cos(),
                -44.0 + 1.1 * (0.54 * r - 3.0 * t + 2.0 * a).sin(),
                0.29 * r * a.sin(),
            );
            let w = self.sound.at(p.sub(HEART).len3(), 0.08);
            let pulse = w.echo * ease((w.light - 0.16) / 0.29);
            p = p
                .add(curl(p, t).scale(1.48))
                .add(V::new(a.cos() * 6.0, 1.9, a.sin() * 4.0).scale(pulse));
            let caustic =
                0.15 + 0.85 * sq(0.5 + 0.5 * (0.39 * r - 2.0 * t + 2.0 * (a * 3.0).sin()).cos());
            let d = (0.12 + 0.24 * seed) * caustic * (1.0 + 1.1 * w.light + 5.4 * pulse);
            self.add(
                p,
                d * if sparkle(self.n as u32) { 0.35 } else { 1.0 },
                2,
                true,
                0.27,
            );
        }
    }

    fn integrate(&mut self, state: &mut [KoiState; COUNT]) {
        self.stamens();
        self.petals(1, 380, 6);
        self.petals(2, 480, 9);
        self.petals(3, 420, 9);
        self.water();
        debug_assert_eq!(self.n, COUNT);
        for (i, (r, &(mut g, tone))) in state.iter_mut().zip(self.goals.iter()).enumerate() {
            let j = g.cell;
            let (u, v) = (fract(g.x), fract(g.y));
            let opacity = |k: usize| ease((self.depth[k] - g.z - 1.8) / 13.0);
            let cover = mix(
                mix(opacity(j), opacity(j + 1), u),
                mix(opacity(j + 128), opacity(j + 129), u),
                v,
            );
            g.d *= 1.0 - (if i < 300 { 0.36 } else { 0.987 }) * cover;
            spring_grain(r, i, g, self.phase, tone, i < COUNT - 212);
        }
    }
}

pub struct SpeakingState {
    voice: LotusVoice,
    tick: u64,
    last_level: f64,
    last_level_at: Option<u64>,
    goals: Box<[(IdleGoal, u8)]>,
    depth: Box<[f64]>,
}

impl SpeakingState {
    pub fn new() -> Self {
        Self {
            voice: LotusVoice::new(),
            tick: 0,
            last_level: 0.0,
            last_level_at: None,
            goals: vec![(IdleGoal::default(), 0); COUNT].into_boxed_slice(),
            depth: vec![-120.0; 128 * 128].into_boxed_slice(),
        }
    }

    pub fn reset(&mut self) {
        self.voice = LotusVoice::new();
        self.tick = 0;
        self.last_level = 0.0;
        self.last_level_at = None;
    }

    fn render(&mut self, state: &mut [KoiState; COUNT]) {
        let t = self.voice.t;
        let phase = TAU * t / 4.0;
        self.depth.fill(-120.0);
        Scene {
            goals: &mut self.goals,
            depth: &mut self.depth,
            n: 0,
            sound: &self.voice,
            phase,
            tilt: 0.595 + 0.023 * (0.87 * t).sin(),
            yaw: -0.32 + 0.16 * t + 0.027 * (1.21 * t).sin(),
            hover: 1.16 * phase.sin() + 0.42 * (0.9 * t).sin(),
        }
        .integrate(state);
    }

    pub fn step(
        &mut self,
        raw_level: Option<f64>,
        reduced_motion: bool,
        state: &mut [KoiState; COUNT],
    ) {
        if reduced_motion || (self.tick == 0 && state.iter().all(|r| r.d == 0.0)) {
            static WARM: OnceLock<Box<[KoiState]>> = OnceLock::new();
            state.copy_from_slice(WARM.get_or_init(|| {
                let mut frame = [KoiState::default(); COUNT];
                let mut silent = Self::new();
                for n in -72..0 {
                    silent.voice.advance(n as f64 / 60.0, 0.0);
                    silent.render(&mut frame);
                }
                Box::from(frame.as_slice())
            }));
            if reduced_motion {
                freeze(state);
                self.reset();
                return;
            }
        }
        let t = self.tick as f64 / 60.0;
        // A paused speaker sends explicit zeroes. Only missing telemetry can expire.
        if let Some(level) = raw_level {
            self.last_level = sat(level);
            self.last_level_at = Some(self.tick);
        }
        let level = if self.last_level_at.is_some_and(|tick| self.tick - tick < 18) {
            self.last_level
        } else {
            sat(0.38 + 0.22 * (t * 4.7).sin() + 0.16 * (t * 2.3 + 1.1).sin())
        };
        self.voice.advance(t, level);
        self.render(state);
        self.tick += 1;
    }
}
