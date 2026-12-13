use crate::pack::Form;
use std::cell::Cell;
use std::f64::consts::{FRAC_PI_2, PI, TAU};
use std::sync::OnceLock;

const GRAINS: usize = 640;
const DT: f64 = 1.0 / 60.0;
const RIPPLE_SLOTS: usize = 6;
const STRAND_SAMPLES: usize = 64;
const WAVE_SECONDS: f64 = 1.1;
const WAVE_WIDTH: f64 = 0.7;
const WAVE_MAX: usize = 6;

struct Seeds {
    helix: Vec<[f64; 7]>,
    ear: Vec<[f64; 4]>,
    halo: Vec<[f64; 7]>,
    ridges: Vec<[f64; 8]>,
    burst: Vec<[f64; 8]>,
    sphere: Vec<[f64; 3]>,
}

impl Seeds {
    fn load() -> Self {
        let bytes = miniz_oxide::inflate::decompress_to_vec_zlib(include_bytes!("../voice.z"))
            .expect("invalid voice seeds");
        let mut values = bytes
            .chunks_exact(4)
            .map(|bytes| f64::from(f32::from_le_bytes(bytes.try_into().unwrap())));
        Self {
            helix: read_form(&mut values),
            ear: read_form(&mut values),
            halo: read_form(&mut values),
            ridges: read_form(&mut values),
            burst: read_form(&mut values),
            sphere: read_form(&mut values),
        }
    }
}

fn read_form<const WIDTH: usize>(values: &mut impl Iterator<Item = f64>) -> Vec<[f64; WIDTH]> {
    (0..GRAINS)
        .map(|_| std::array::from_fn(|_| values.next().expect("missing voice seed")))
        .collect()
}

#[derive(Clone, Copy)]
struct Ripple {
    start: f64,
    loud: f64,
    life: f64,
    turn: f64,
}

#[derive(Clone, Copy)]
struct Halo {
    at: Option<f64>,
    env: f64,
    due: f64,
    spin: f64,
    ring_turn: f64,
    ripples: [Ripple; RIPPLE_SLOTS],
}

impl Halo {
    fn new() -> Self {
        Self {
            at: Some(0.),
            env: 0.0,
            due: 1.0,
            spin: 1.0,
            ring_turn: 0.0,
            ripples: [Ripple {
                start: f64::NEG_INFINITY,
                loud: 0.0,
                life: 1.0,
                turn: 1.0,
            }; RIPPLE_SLOTS],
        }
    }

    fn advance(&mut self, now: f64, level: f64) {
        let dt = (now - self.at.unwrap_or(now)).max(0.0);
        self.at = Some(now);
        self.env = if level > self.env {
            self.env + (level - self.env) * glide(dt, 0.03)
        } else {
            level.max(self.env - 1.6 * dt)
        };
        if self.env < 0.05 {
            self.due = 1.0;
        } else if dt > 0.0 {
            self.due += dt * (0.6 + 3.4 * self.env * self.env);
            if self.due >= 1.0 {
                let slot = self
                    .ripples
                    .iter_mut()
                    .filter(|ripple| now - ripple.start > ripple.life + 0.4)
                    .min_by(|a, b| a.start.total_cmp(&b.start));
                if let Some(slot) = slot {
                    self.due = 0.0;
                    self.spin = -self.spin;
                    *slot = Ripple {
                        start: now,
                        loud: self.env,
                        life: 1.2 - 0.4 * self.env,
                        turn: self.spin,
                    };
                }
            }
        }
        self.ring_turn += dt.min(0.1) * 0.25 * (1.0 + 0.35 * self.env);
    }
}

struct Syllable {
    start: f64,
    loud: f64,
}

pub struct Voice {
    seeds: &'static Seeds,
    heard: [f64; 32],
    halo: Cell<Halo>,
    level_at: f64,
    said: f64,
    envelope: f64,
    trough: f64,
    armed: bool,
    voice: f64,
    waves: Vec<Syllable>,
}

impl Voice {
    pub fn new() -> Self {
        static SEEDS: OnceLock<Seeds> = OnceLock::new();
        Self {
            seeds: SEEDS.get_or_init(Seeds::load),
            heard: [0.0; 32],
            halo: Cell::new(Halo::new()),
            level_at: f64::NEG_INFINITY,
            said: 0.0,
            envelope: 0.0,
            trough: 0.0,
            armed: true,
            voice: 0.0,
            waves: Vec::with_capacity(WAVE_MAX),
        }
    }

    /// Advances one 60 Hz tick with a normalized mic or speech sample in [0, 1].
    pub fn step(&mut self, now: f32, level: f32, speaking: bool) {
        self.advance(
            f64::from(now),
            Some(f64::from(level.clamp(0.0, 1.0))),
            speaking,
        );
    }

    pub fn level(&self) -> f32 {
        self.heard[0] as f32
    }
    pub fn intensity(&self) -> f32 {
        self.voice as f32
    }
    /// Advances a tick between samples. The speaking globe falls back after 0.3 seconds.
    pub fn step_without_level(&mut self, now: f32, speaking: bool) {
        self.advance(f64::from(now), None, speaking);
    }

    fn advance(&mut self, now: f64, level: Option<f64>, speaking: bool) {
        if level.is_some() {
            self.level_at = now;
        }
        let mut sample = level.unwrap_or(0.0);
        if speaking {
            sample = sample.powf(0.55);
            if level.is_some() {
                self.said = sample;
            }
        } else {
            self.said = 0.0;
        }
        let mic = sample.max(self.heard[0] * (-DT / 0.1).exp());
        self.heard.rotate_right(1);
        self.heard[0] = mic;

        let fresh = now - self.level_at < 0.3;
        let said = if speaking && fresh { self.said } else { 0.0 };
        let last = self.envelope;
        let tau = if said > last { 0.04 } else { 0.12 };
        self.envelope += (said - last) * glide(DT, tau);
        let envelope = self.envelope;
        if envelope < last && !self.armed {
            self.armed = true;
            self.trough = envelope;
        }
        self.trough = self.trough.min(envelope);
        let last_wave = self
            .waves
            .last()
            .map_or(f64::NEG_INFINITY, |wave| wave.start);
        if self.armed && envelope - self.trough > 0.1 && now - last_wave >= 0.15 {
            if self.waves.len() == WAVE_MAX {
                self.waves.remove(0);
            }
            self.waves.push(Syllable {
                start: now,
                loud: envelope,
            });
            self.armed = false;
        }
        self.waves.retain_mut(|wave| {
            let age = now - wave.start;
            if age < 0.2 {
                wave.loud = wave.loud.max(envelope);
            }
            age < WAVE_SECONDS
        });
        let voice = if !speaking {
            0.0
        } else if fresh {
            mic
        } else {
            0.5 + 0.28 * (now * 5.3).sin() + 0.22 * (now * 2.1 + 1.3).sin()
        };
        self.voice += (voice - self.voice) * glide(DT, 0.1);
    }

    /// Writes 640 centered [x, y, brightness, depth] targets. Depth is normalized.
    /// The GPU gates halo brightness by distance. The light theme scales sphere brightness by 0.7.
    pub fn targets(
        &self,
        form: Form,
        name: &str,
        now: f32,
        gates: &mut [f32],
        out: &mut [[f32; 4]],
    ) {
        // All six forms use the identity FORM_FIT and the scene clock.
        let now = f64::from(now);
        match name {
            "helix" => self.helix(form, now, out),
            "ear" | "orb" => self.ear(form, now, out),
            "halo" => self.halo(form, now, gates, out),
            "ridges" => self.ridges(now, out),
            "burst" => self.burst(now, out),
            "sphere" => self.sphere(form, now, out),
            _ => (),
        }
    }

    /// Returns two consecutive 64-point polylines with [x, y, depth, brightness, level, fade] per point.
    pub fn strands(&self, form: Form, now: f32, fade: f32) -> Vec<[f32; 6]> {
        if fade <= 0.01 {
            return Vec::new();
        }
        let helix = Helix::new(form, f64::from(now), self.held());
        let mut strands = Vec::with_capacity(2 * STRAND_SAMPLES);
        for turn in [0.0, PI] {
            for k in 0..STRAND_SAMPLES {
                let u = -1.0 + 2.0 * k as f64 / (STRAND_SAMPLES - 1) as f64;
                let level = self.heard[(u.abs() * 8.0) as usize];
                let [x, y, brightness, depth] =
                    helix.point(68.0 * u, u, turn, level, 1.0, [0.0; 2]);
                let tip_fade = ((1.0 - u.abs()) / 0.10).min(1.0);
                strands.push(
                    [x, y, depth, brightness, level, f64::from(fade) * tip_fade].map(|v| v as f32),
                );
            }
        }
        strands
    }

    fn held(&self) -> f64 {
        self.heard.iter().sum::<f64>() / self.heard.len() as f64
    }

    fn helix(&self, form: Form, now: f64, out: &mut [[f32; 4]]) {
        let helix = Helix::new(form, now, self.held());
        for (&[x, u, turn, rung, oy, oz, lag], target) in self.seeds.helix.iter().zip(out) {
            let level = self.heard[lag as usize];
            let (reach, boost) = if rung == 2.0 {
                (1.0, 1.04 + 0.28 * level)
            } else {
                (rung, 0.68 + 0.34 * level)
            };
            let [x, y, brightness, depth] = helix.point(x, u, turn, level, reach, [oy, oz]);
            *target = target_row(x, y, brightness * boost, depth);
        }
    }

    fn ear(&self, form: Form, now: f64, out: &mut [[f32; 4]]) {
        let (sin, cos) = (now * form.spin.unwrap_or(0.36) as f64).sin_cos();
        let rotation = Rotation::new(
            0.45 * sin + 0.22,
            form.tilt.unwrap_or(0.24) as f64 + 0.10 * cos,
        );
        for (&[x, y, z, lag], target) in self.seeds.ear.iter().zip(out) {
            let level = self.heard[lag as usize * 3];
            let (swell, lift, boost) = if lag == 0.0 {
                (1.0 + 0.35 * level, 3.0 * level, 1.32 + 0.25 * level)
            } else {
                (1.0 + 0.18 * level, 4.5 * level, 0.96 + 0.32 * level)
            };
            let [x, y, z] = rotation.apply(x * swell, y * swell, z + lift);
            let perspective = 1.0 / (1.0 - z / form.persp.unwrap_or(310.) as f64);
            let (brightness, depth) = depth_shade(z, 46.0);
            *target = target_row(x * perspective, y * perspective, brightness * boost, depth);
        }
    }

    fn halo(&self, form: Form, now: f64, gates: &mut [f32], out: &mut [[f32; 4]]) {
        let mut halo = self.halo.get();
        halo.advance(now, self.heard[0]);
        self.halo.set(halo);

        let env = halo.env;
        let live = smooth((env - 0.03) / 0.3);
        let waves = halo.ripples.map(|ripple| {
            let age = now - ripple.start;
            if age >= ripple.life {
                return None;
            }
            let s = age / ripple.life;
            let radius = 36.0 - 31.0 * s * s;
            let glow = (0.8 + 0.6 * ripple.loud)
                * live
                * smooth(age / 0.18)
                * smooth((radius - 5.0) / 12.0);
            let (sin, cos) = (ripple.turn * form.spin.unwrap_or(0.8) as f64 * age).sin_cos();
            let speed = 62.0 * s / ripple.life + 0.8 * radius;
            Some((radius, sin, cos, glow, 3.0 + 0.16 * speed))
        });
        let core_radius = 6.4 * (0.8 + 0.2 * live + 0.35 * env);
        let core_glow = 0.45 + (0.55 + 0.6 * env) * live;
        let (glint_sin, glint_cos) = (7.5 * halo.ring_turn).sin_cos();
        let rim_glow = 1.0 + 0.12 * env;

        for (i, (&[x, y, slot, a, b, offset, light], target)) in
            self.seeds.halo.iter().zip(out).enumerate()
        {
            if slot == -2.0 {
                let radius = 40.0 + b;
                let (sin, cos) = (a + halo.ring_turn).sin_cos();
                let w = 0.5
                    + 0.5
                        * ((4.0 * cos * cos - 3.0) * cos * glint_cos
                            + (3.0 - 4.0 * sin * sin) * sin * glint_sin);
                *target = target_row(
                    radius * cos,
                    radius * sin,
                    rim_glow * (0.8 + 0.8 * w.powi(6)),
                    0.0,
                );
                continue;
            }

            let wave = if slot < 0.0 {
                Some((core_radius * offset, 0.0, 1.0, core_glow, 3.0))
            } else {
                waves[slot as usize]
                    .map(|(r, sin, cos, glow, tolerance)| (r + offset, sin, cos, glow, tolerance))
            };
            *target = if let Some((r, sin, cos, glow, tolerance)) = wave {
                let x = r * (a * cos - b * sin);
                let y = r * (b * cos + a * sin);
                gates[i] = tolerance as f32;
                target_row(x, y, glow * light, 0.0)
            } else {
                target_row(x, y, 0.0, 0.0)
            };
        }
    }

    fn ridges(&self, now: f64, out: &mut [[f32; 4]]) {
        let calm: [(f64, f64); 7] = std::array::from_fn(|j| {
            let j = j as f64;
            (
                1.3 * (now * (0.55 + 0.07 * j) + 2.3 * j).sin(),
                0.8 * (now * (0.9 + 0.05 * j) + 1.1 * j).sin(),
            )
        });
        let mound = 3.0 + 0.8 * breath(now);
        let mut horizon = [[99.0_f64; 40]; 7];
        for (&[x, base, j, hump, peak, r1, r2, off], target) in
            self.seeds.ridges.iter().zip(out.iter_mut())
        {
            let row = j as usize;
            let level = self.heard[4 * row];
            let height = 44.0 * (1.0 - 0.075 * j);
            let rise = height * (level * 0.55 * hump + level * level * 0.6 * peak) + mound * hump;
            let (a, b) = calm[row];
            let y = base - rise - a * r1 - b * r2 + off;
            let column = ridge_column(x);
            horizon[row][column] = horizon[row][column].min(y);
            *target = target_row(x, y, (1.0 - 0.09 * j) * (1.0 + 0.04 * rise), 0.0);
        }
        for j in 1..horizon.len() {
            for col in 0..40 {
                horizon[j][col] = horizon[j][col].min(horizon[j - 1][col]);
            }
        }
        for (seed, target) in self.seeds.ridges.iter().zip(out) {
            let j = seed[2] as usize;
            if j > 0 && f64::from(target[1]) > horizon[j - 1][ridge_column(seed[0])] - 1.0 {
                target[2] *= 0.15;
            }
        }
    }

    fn burst(&self, now: f64, out: &mut [[f32; 4]]) {
        let spin = now * 0.09;
        let length = 20.0 + 2.0 * breath(now) + 5.0 * self.held();
        let core = 1.0 + 0.3 * self.heard[0];
        for (&[is_core, a, u, side, weight, lag, frequency, phase], target) in
            self.seeds.burst.iter().zip(out)
        {
            *target = if is_core != 0.0 {
                let (sin, cos) = (a + spin * 1.7).sin_cos();
                let r = u * core + 0.6 * (now * 1.3 + a * 3.0).sin();
                target_row(r * cos, r * sin, 1.25, 0.0)
            } else {
                let (sin, cos) = (a + spin).sin_cos();
                let span = length
                    + 48.0
                        * self.heard[lag as usize]
                        * weight
                        * (0.78 + 0.22 * (now * frequency + phase).sin());
                let r = u * span;
                let brightness = if side != 0.0 { 1.15 } else { 0.55 + 0.35 * u };
                target_row(
                    r * cos - side * sin,
                    r * sin + side * cos,
                    brightness * (1.0 + 0.012 * (span - 20.0)),
                    0.0,
                )
            };
        }
    }

    fn sphere(&self, form: Form, now: f64, out: &mut [[f32; 4]]) {
        let rotation = Rotation::new(
            now * form.spin.unwrap_or(0.25) as f64,
            form.tilt.unwrap_or(0.38) as f64,
        );
        let fresh = now - self.level_at < 0.3;
        let mut rings = [(0.0, 0.0); WAVE_MAX];
        let active = if fresh { self.waves.len() } else { 0 };
        for (ring, syllable) in rings[..active].iter_mut().zip(&self.waves) {
            let p = (now - syllable.start) / WAVE_SECONDS;
            let fade = smooth(p / 0.12) * (FRAC_PI_2 * p).cos();
            *ring = (PI * p, 0.5 * syllable.loud * fade);
        }
        let v = if fresh { 0.0 } else { self.voice };
        for (&[mut x, mut y, mut z], target) in self.seeds.sphere.iter().zip(out) {
            let mut boost = 1.0;
            if v != 0.0 {
                let ripple = (0.11 * y - 6.8 * now).sin();
                let wave = ripple * (0.06 * x + 1.8 * now).cos();
                let swell = 1.0 + 0.10 * v + 0.025 * v * wave;
                x *= swell;
                y *= swell;
                z *= swell;
                boost = 0.90 + 0.52 * v * (0.5 + 0.5 * ripple);
            }
            let [mut x, mut y, mut z] = rotation.apply(x, y, z);
            if active > 0 {
                let away = ((0.26 * x - 0.22 * y + 0.94 * z) / 46.0)
                    .clamp(-1.0, 1.0)
                    .acos();
                let mut wave = 0.0;
                for &(angle, strength) in &rings[..active] {
                    let u = away - angle;
                    if u.abs() < WAVE_WIDTH {
                        wave += strength * (1.0 + (u * (PI / WAVE_WIDTH)).cos());
                    }
                }
                let swell = 1.0 + 0.3 * wave;
                x *= swell;
                y *= swell;
                z = z * swell + 30.0 * wave;
            }
            let (brightness, depth) = depth_shade(z, 46.0);
            *target = {
                let q = 1. / (1. - z / form.persp.unwrap_or(f32::INFINITY) as f64);
                target_row(x * q, y * q, brightness * boost, depth)
            };
        }
    }
}

struct Rotation {
    yaw: (f64, f64),
    pitch: (f64, f64),
}

impl Rotation {
    fn new(yaw: f64, pitch: f64) -> Self {
        Self {
            yaw: yaw.sin_cos(),
            pitch: pitch.sin_cos(),
        }
    }

    fn apply(&self, x: f64, y: f64, z: f64) -> [f64; 3] {
        let (sy, cy) = self.yaw;
        let (sp, cp) = self.pitch;
        let x1 = x * cy + z * sy;
        let z1 = z * cy - x * sy;
        [x1, y * cp - z1 * sp, y * sp + z1 * cp]
    }
}

struct Helix {
    rotation: Rotation,
    spin: f64,
    twist: f64,
    persp: f64,
}

impl Helix {
    fn new(form: Form, now: f64, held: f64) -> Self {
        Self {
            rotation: Rotation::new(0.10 * (now * 0.28).sin(), form.tilt.unwrap_or(0.14) as f64),
            spin: now * form.spin.unwrap_or(0.85) as f64,
            persp: form.persp.unwrap_or(320.) as f64,
            twist: 0.048 * (1.0 + 0.12 * held),
        }
    }

    fn point(
        &self,
        x: f64,
        u: f64,
        turn: f64,
        level: f64,
        reach: f64,
        [oy, oz]: [f64; 2],
    ) -> [f64; 4] {
        let taper = 1.0 - 0.28 * u.powi(4);
        let radius = 22.5 * taper * (1.0 + 0.36 * level * (0.45 + 0.55 * (1.0 - u * u)));
        let (sin, cos) = (self.twist * x + self.spin + turn).sin_cos();
        let [x, y, z] =
            self.rotation
                .apply(x, reach * radius * sin + oy, reach * radius * cos + oz);
        let perspective = 1.0 / (1.0 - z / self.persp);
        let (brightness, depth) = depth_shade(z, 28.0);
        [x * perspective, y * perspective, brightness, depth]
    }
}

fn target_row(x: f64, y: f64, brightness: f64, depth: f64) -> [f32; 4] {
    [x, y, brightness, depth].map(|value| value as f32)
}

fn depth_shade(z: f64, span: f64) -> (f64, f64) {
    let depth = (z / span).clamp(-1.0, 1.0);
    (0.30 + 1.08 * (0.5 + 0.5 * depth).powf(1.25), depth)
}

fn glide(dt: f64, tau: f64) -> f64 {
    1.0 - (-dt / tau).exp()
}

fn smooth(p: f64) -> f64 {
    let p = p.clamp(0.0, 1.0);
    p * p * (3.0 - 2.0 * p)
}

fn breath(now: f64) -> f64 {
    (now * TAU / 5.5).sin()
}

fn ridge_column(x: f64) -> usize {
    (((x + 80.0) / 4.0) as usize).min(39)
}
