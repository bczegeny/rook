//! The koi circles four rings that carry the microphone signal across the pond.
use super::common::*;
use super::idle::{IdleGoal, depth_cell, freeze, front_depth, spring_grain};
use std::sync::OnceLock;

const KOI: usize = 832;
// The listening study uses the aura part for water.
use Part::Aura as Water;

fn radius(u: f64) -> f64 {
    let q = sq(1.0 - u);
    7.5 * (1.0 - q * q * q).max(0.0).sqrt() * (1.0 - 0.81 * ease((u - 0.24) / 0.74))
}

fn sculpture() -> &'static [Grain; COUNT] {
    static FISH: OnceLock<[Grain; COUNT]> = OnceLock::new();
    FISH.get_or_init(|| {
        let mut fish = [Grain::default(); COUNT];
        let mut slots = fish.iter_mut();
        let mut add = |p: V, part: Part, power: f64, u: f64, v: f64, tone: u8| {
            let gain = match part {
                Part::Body => 0.76,
                Part::Arch => 0.71,
                Part::Eye if u == 1.0 => 1.0,
                Part::Eye => 0.84,
                Part::Barbel => 0.8,
                Part::Tail => 0.77,
                Part::Dorsal => 0.66,
                Part::Fan => 0.73,
                Part::Pelvic => 0.75,
                _ => unreachable!(),
            };
            *slots.next().unwrap() = Grain {
                p,
                part,
                power: power * gain,
                u,
                v,
                tone,
            };
        };
        let mut j = 0u32;
        for _ in 0..380 {
            loop {
                let seed = j;
                j += 1;
                let u = fract(0.315 + seed as f64 * 0.75487766625);
                let a = TAU * fract(0.658 + seed as f64 * 0.569840291);
                let (x, r, h) = (41.0 * u, radius(u), a.sin());
                let y = h * r;
                if noise_hash(seed + 994) > 0.19 + 0.81 * r / 7.5
                    || sq(x - 6.0) + sq(y.abs() - 4.4) < 6.9
                {
                    continue;
                }
                let patch = (24.0 * u + 2.0 * h).sin() + 0.5 * (h * 6.0 - u * 12.0).sin();
                let light = (0.73 + 0.27 * patch) * (0.55 + 0.86 * noise_hash(seed + 243));
                let crown = a.cos().max(0.0);
                let tone: u8 = if patch > 0.24 {
                    2
                } else if patch < -0.31 {
                    0
                } else {
                    1
                };
                add(
                    V::new(x, y, a.cos() * r * 0.78),
                    Part::Body,
                    light * (0.5 + 0.5 * crown),
                    u,
                    h,
                    if crown < 0.3 {
                        tone.saturating_sub(1)
                    } else {
                        tone
                    },
                );
                break;
            }
        }
        for s in [-1.0, 1.0] {
            for j in 0..24 {
                let u = sq((j as f64 + 0.24) / 24.0) * 0.85;
                add(
                    V::new(41.0 * u, s * radius(u), 0.5),
                    Part::Arch,
                    0.7,
                    u,
                    s,
                    2,
                );
            }
            for j in 0..13 {
                let a = TAU * j as f64 / 13.0;
                add(
                    V::new(6.0 + 2.28 * a.cos(), s * (4.4 + 2.21 * a.sin()), 4.0),
                    Part::Eye,
                    0.46 + 0.22 * a.sin(),
                    0.0,
                    s,
                    2,
                );
            }
            add(V::new(5.03, s * 3.84, 5.0), Part::Eye, 2.35, 1.0, s, 2);
            for j in 0..10 {
                let u = j as f64 / 9.0;
                let p = bez(
                    V::new(0.9, 2.0 * s, 0.0),
                    V::new(-3.0, 4.0 * s, 0.0),
                    V::new(-0.5, 8.0 * s, 0.0),
                    V::new(3.0, 9.0 * s, -1.0),
                    u,
                );
                add(p, Part::Barbel, 0.62 - 0.32 * u, u, s, 2);
            }
        }
        for j in 0..56 {
            let (u, v) = ((j as f64 + 0.5) / 56.0, fract(j as f64 * 0.618034));
            let x = 8.0 + 25.0 * u;
            add(
                V::new(
                    x,
                    1.5 * (v - 0.5) + 0.86 * (6.0 * u).sin(),
                    0.81 * radius(x / 41.0) + 2.1 * (3.14 * u).sin() * v,
                ),
                Part::Dorsal,
                0.86 + 0.45 * v,
                u,
                v,
                2,
            );
        }
        let mut veil = |count: u32, part: Part, side: f64, [root, a, b, c, d, e, f]: [V; 7]| {
            for j in 0..count {
                let u = ((j as f64 + 0.5) / count as f64).powf(0.78);
                let mut v = fract(0.24 + j as f64 * 0.618033989);
                if j % 5 == 0 {
                    v = 0.01;
                }
                if j % 7 == 1 {
                    v = 0.96;
                }
                let mut p = between(bez(root, a, b, c, u), bez(root, d, e, f, u), v);
                let fold = (TAU * 3.0 * v + u).sin();
                p.y *= side;
                p.z += 1.3 * fold * (3.14 * u).sin();
                let light = (if v < 0.04 || v > 0.93 {
                    0.98
                } else {
                    0.42 + 0.16 * fold
                }) * (0.67 + 0.66 * noise_hash(j + 76));
                add(
                    p,
                    part,
                    light,
                    u,
                    side,
                    if v < 0.08 || u > 0.7 { 2 } else { 1 },
                );
            }
        };
        for s in [-1.0, 1.0] {
            veil(
                52,
                Part::Fan,
                s,
                [
                    V::new(12.0, 5.0, 0.0),
                    V::new(12.0, 11.0, -1.0),
                    V::new(16.0, 15.0, -2.0),
                    V::new(24.0, 14.0, -1.0),
                    V::new(16.0, 6.0, 1.0),
                    V::new(22.0, 7.0, -1.0),
                    V::new(25.0, 10.0, -2.0),
                ],
            );
            veil(
                12,
                Part::Pelvic,
                s,
                [
                    V::new(26.0, 3.0, 0.0),
                    V::new(28.0, 7.0, 0.0),
                    V::new(30.0, 8.0, 0.0),
                    V::new(34.0, 8.0, -1.0),
                    V::new(30.0, 3.0, 0.0),
                    V::new(32.0, 4.0, 0.0),
                    V::new(34.0, 6.0, -2.0),
                ],
            );
            veil(
                86,
                Part::Tail,
                s,
                [
                    V::new(37.0, 0.4, 0.0),
                    V::new(46.0, 1.0, 0.0),
                    V::new(50.0, 13.0, -1.0),
                    V::new(if s > 0.0 { 62.0 } else { 60.0 }, 10.0, 1.0),
                    V::new(44.0, 0.0, 0.0),
                    V::new(49.0, 1.0, 2.0),
                    V::new(55.0, 3.0, -1.0),
                ],
            );
        }
        debug_assert_eq!(slots.len(), COUNT - KOI);
        let mut donor = 0;
        for i in 380..KOI {
            let g = fish[i];
            if (matches!(g.part, Part::Eye | Part::Barbel) || g.u > 0.91) && !small_grain(i as u32)
            {
                while !small_grain(donor) {
                    donor += 1;
                }
                fish.swap(i, donor as usize);
                donor += 1;
            }
        }
        let mut n = KOI;
        for (ring, count) in [80, 172, 292, 416].into_iter().enumerate() {
            for j in 0..count {
                let a = TAU * fract(j as f64 * 0.618033989 + ring as f64 * 0.11);
                let v = noise_hash(n as u32 + 17) * 2.0 - 1.0;
                let h = noise_hash(n as u32 + 972);
                let power = (0.58 + 0.62 * h) * (if sparkle(n as u32) { 0.62 } else { 1.0 }) * 0.67;
                fish[n] = Grain {
                    p: V::new(a, v * v * v * 3.65, 2.0 * h - 1.0),
                    part: Water,
                    power,
                    u: ring as f64,
                    v,
                    tone: if h > 0.84 {
                        2
                    } else if h < 0.3 {
                        0
                    } else {
                        1
                    },
                };
                n += 1;
            }
        }
        debug_assert_eq!(n, COUNT);
        fish
    })
}

struct Motion {
    phase: f64,
    wave: f64,
    hold: f64,
    angle: f64,
    radius: f64,
    shade: [V; 12],
}

impl Motion {
    fn new(phase: f64, wave: f64, hold: f64) -> Self {
        let mut m = Self {
            phase,
            wave,
            hold,
            angle: phase + 0.05 * (phase * 2.0).sin() * (1.0 - hold) - 0.48,
            radius: 36.0 - 4.5 * hold + 1.25 * (2.0 * phase).sin() * (1.0 - hold),
            shade: [V::default(); 12],
        };
        m.shade = std::array::from_fn(|k| m.spine(2.0 + k as f64 * 5.0).0);
        m
    }

    fn spine(&self, x: f64) -> (V, f64) {
        let r = self.radius;
        let (mut p, mut heading) = if x >= 0.0 {
            let a = -x / r;
            (V::new(r * a.cos(), r * a.sin(), 0.0), a)
        } else {
            // The barbels reach just beyond the nose onto the spiral tangent.
            let point = |q: f64| {
                let radius = r * (1.0 - q * q.sqrt());
                V::new(radius * (2.24 * q).cos(), radius * (2.24 * q).sin(), 0.0)
            };
            let mut prev = point(0.0);
            let mut length = 0.0;
            let mut q = 0.0;
            for j in 1..=256 {
                let next = point(j as f64 / 256.0);
                let end = length + next.sub(prev).len2();
                if end >= -x {
                    q = ((j - 1) as f64 + (-x - length) / (end - length)) / 256.0;
                    break;
                }
                length = end;
                prev = next;
            }
            (
                point(q),
                2.24 * q + (1.5 * q.sqrt()).atan2(2.24 * (1.0 - q * q.sqrt())),
            )
        };
        let amp = (0.35 + 5.25 * sq(sat(x / 61.0))) * (1.0 - 0.26 * self.hold);
        let sway =
            amp * (self.wave - 0.109 * x).sin() + 0.53 * (self.phase * 3.0 - 0.052 * x).sin();
        p = turn_xy(p, self.angle);
        heading += self.angle;
        p.x += sway * heading.cos();
        p.y += sway * heading.sin();
        p.z += 9.0 + 1.25 * (self.wave - 0.072 * x).cos();
        (p, heading)
    }

    fn project(&self, g: Grain, sound: &ListenState) -> IdleGoal {
        let Grain {
            mut p,
            part,
            power,
            u,
            v,
            ..
        } = g;
        let (f, w, hold) = (self.phase, self.wave, self.hold);
        let mut light;
        if part == Water {
            let a = p.x
                + 0.16 * (f + 0.42 * p.z).sin()
                + 0.039 * p.z * (2.0 * f + 3.0 * p.x).sin()
                + 0.045 * (4.0 * p.x - 2.0 * f + u).sin()
                + 0.11 * (3.0 * f + u).sin();
            let base = [8.0, 20.0, 35.0, 50.0][u as usize];
            let dr = p.y
                + 0.64 * (3.0 * a + 2.0 * f - u).sin()
                + 0.52 * (5.0 * a - f + u).sin()
                + 0.5 * p.z;
            let distance = base + dr;
            let pulse = sound.swell_at(distance / 96.0);
            let lift = sound.swell_at(distance / 96.0 + 0.085);
            let reach = (18.0 / (distance + 10.0)).sqrt();
            let ripple = 1.07 * (2.0 * f - 0.12 * base).sin() + 0.58 * (3.0 * f + u).cos();
            let r = distance + ripple + reach * (1.4 * pulse + 1.9 * lift) - hold * (u + 0.68);
            let crest =
                0.52 + 0.31 * (3.0 * a + u - 2.0 * f).cos() + 0.17 * (7.0 * a - 3.0 * f + u).sin();
            light = 0.78
                * (0.065 + 0.21 * crest + 0.036 * (a * 12.0 - f).cos())
                * (1.0 - 0.59 * (v * v * v).abs());
            let rest = 0.12 + 1.11 * bell(r, 30.0);
            light *= mix(rest, if u == 0.0 { 0.62 } else { 1.0 }, hold);
            light += pulse * (0.9 + 0.6 * crest) * reach.sqrt() * (-0.07 * sq(dr)).exp();
            p = V::new(
                r * a.cos(),
                r * a.sin(),
                -5.0 + 1.2 * p.z + 3.4 * pulse + 0.6 * (2.0 * a + u - f).cos(),
            );
            let mut dist = 1e6_f64;
            for q in self.shade {
                dist = dist.min(sq(p.x - q.x) + sq(p.y - q.y) + sq(q.z.min(0.0)));
            }
            light *= 0.042 + 0.958 * ease((dist.sqrt() - 8.0) / 8.0);
            let tail = self.shade[11];
            let behind = fract((tail.y.atan2(tail.x) - a) / TAU) * TAU;
            let trail = (-behind / 1.5).exp()
                * (1.0 - (-behind / 0.3).exp())
                * bell(r - tail.len2(), 5.5)
                * hold;
            light += 2.2 * trail;
            p.z += 5.0 * trail;
            light *= power;
        } else {
            let beat = w - 0.109 * p.x;
            match part {
                Part::Fan | Part::Pelvic => {
                    p.x += u * (1.5 * (beat + v * 0.32).cos() + 1.45 * hold);
                    p.y += u * v * (1.38 * beat.sin() - 1.3 * hold);
                    p.z += 1.5 * u * beat.cos();
                }
                Part::Tail => {
                    p.y *= 1.0 + 0.103 * (beat - 0.7).sin() - 0.12 * hold;
                    p.z += 2.4 * u * beat.sin();
                }
                Part::Dorsal => p.y += u * 0.92 * beat.sin(),
                Part::Barbel => p.y += 0.75 * u * (w - u * 2.0 + v).sin(),
                _ => {}
            }
            let (center, heading) = self.spine(p.x);
            let depth = (9.0 - center.z).max(0.0);
            let narrow = 1.0 - 0.5 * ease(depth / 36.0);
            let q = p.y * narrow;
            let x = p.x;
            p = center.add(V::new(q * heading.cos(), q * heading.sin(), p.z * narrow));
            let shine = bell(x - 16.0 - 11.0 * (2.0 * f).cos(), 8.0);
            light = power * (1.0 + p.z * 0.02).clamp(0.32, 1.9) * (-depth * 0.073).exp();
            if matches!(part, Part::Dorsal | Part::Arch) {
                light *= 0.82 + 0.67 * shine;
            }
            if part == Part::Body {
                light *= 0.51 + 0.26 * shine;
            }
            light *= 0.86;
        }
        let persp = 320.0 / (320.0 - p.z);
        let (x, y) = (p.x * persp, p.y * persp);
        let gather = match part {
            Part::Eye => 0.948,
            Water => 0.45,
            _ => 0.75,
        };
        IdleGoal {
            x,
            y,
            d: light,
            z: p.z,
            cell: depth_cell(x, y),
            gather,
        }
    }

    fn integrate(&self, sound: &ListenState, state: &mut [KoiState; COUNT]) {
        let fish = sculpture();
        let mut depth = [-100.0_f64; 4096];
        let goals: [IdleGoal; COUNT] = std::array::from_fn(|i| {
            let g = self.project(fish[i], sound);
            depth[g.cell] = depth[g.cell].max(g.z);
            g
        });
        for (i, (r, mut g)) in state.iter_mut().zip(goals).enumerate() {
            g.d *= 1.0 - 0.87 * ease((front_depth(&depth, g.cell) - g.z - 2.0) / 13.0);
            spring_grain(r, i, g, self.phase, fish[i].tone, i < KOI);
        }
    }
}

pub struct ListenState {
    turns: f64,
    tail_turns: f64,
    hold_ticks: u8,
    levels: [f64; 64],
    head: usize,
    started: bool,
}

impl ListenState {
    pub fn new() -> Self {
        Self {
            turns: 0.0,
            tail_turns: 0.0,
            hold_ticks: 0,
            levels: [0.0; 64],
            head: 0,
            started: false,
        }
    }

    pub fn reset(&mut self) {
        *self = Self::new();
    }

    fn swell_at(&self, lag_secs: f64) -> f64 {
        let lag = (lag_secs * 60.0).clamp(0.0, 63.0);
        let i = (self.head + 64 - lag as usize) % 64;
        mix(self.levels[i], self.levels[(i + 63) % 64], fract(lag))
    }

    pub fn step(
        &mut self,
        transcribing: bool,
        mic_level: f64,
        reduced_motion: bool,
        state: &mut [KoiState; COUNT],
    ) {
        if reduced_motion || (!self.started && state.iter().all(|r| r.d == 0.0)) {
            static WARM: OnceLock<Box<[KoiState]>> = OnceLock::new();
            state.copy_from_slice(WARM.get_or_init(|| {
                let silent = Self::new();
                let mut frame = [KoiState::default(); COUNT];
                for n in -390..0 {
                    let phase = TAU * (n as f64 / 60.0 / 6.5);
                    Motion::new(phase, phase * 6.0, 0.0).integrate(&silent, &mut frame);
                }
                Box::from(frame.as_slice())
            }));
            if reduced_motion {
                freeze(state);
                self.reset();
                return;
            }
        }
        let prev = self.levels[self.head];
        let level = sat(mic_level);
        // A short attack and release keep successive crests distinct.
        let time = if level > prev { 0.025 } else { 0.060 };
        self.head = (self.head + 1) % 64;
        self.levels[self.head] = prev + (level - prev) * (1.0 - (-DT / time).exp());
        self.hold_ticks = if transcribing {
            (self.hold_ticks + 1).min(30)
        } else {
            self.hold_ticks.saturating_sub(1)
        };
        let hold = ease(self.hold_ticks as f64 / 30.0);
        let phase = TAU * self.turns;
        let wave = phase * 6.0 - 3.0 * TAU * self.tail_turns;
        Motion::new(phase, wave, hold).integrate(self, state);
        self.turns += DT * mix(1.0 / 6.5, 1.0 / 1.9, hold);
        self.tail_turns += DT * hold / 1.9;
        self.started = true;
    }
}
