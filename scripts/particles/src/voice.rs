use crate::pack::Form;
use std::f64::consts::{FRAC_PI_2, PI};
use std::sync::OnceLock;

const GRAINS: usize = 640;
const DT: f64 = 1.0 / 60.0;
const STRAND_SAMPLES: usize = 64;
const WAVE_SECONDS: f64 = 1.1;
const WAVE_WIDTH: f64 = 0.7;
const WAVE_MAX: usize = 6;

struct Seeds {
    helix: Vec<[f64; 7]>,
    ear: Vec<[f64; 4]>,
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
            sphere: read_form(&mut values),
        }
    }
}

fn read_form<const WIDTH: usize>(values: &mut impl Iterator<Item = f64>) -> Vec<[f64; WIDTH]> {
    (0..GRAINS)
        .map(|_| std::array::from_fn(|_| values.next().expect("missing voice seed")))
        .collect()
}

struct Syllable {
    start: f64,
    loud: f64,
}

pub struct Voice {
    seeds: &'static Seeds,
    heard: [f64; 32],
    level_at: f64,
    said: f64,
    envelope: f64,
    petals: [f32; 9],
    trough: f64,
    armed: bool,
    voice: f64,
    waves: Vec<Syllable>,
    tide: f64,
}

impl Voice {
    pub fn new() -> Self {
        static SEEDS: OnceLock<Seeds> = OnceLock::new();
        Self {
            seeds: SEEDS.get_or_init(Seeds::load),
            heard: [0.0; 32],
            level_at: f64::NEG_INFINITY,
            said: 0.0,
            envelope: 0.0,
            petals: [0.; 9],
            trough: 0.0,
            armed: true,
            voice: 0.0,
            waves: Vec::with_capacity(WAVE_MAX),
            tide: 0.0,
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
    // The mouth receives the latest sample. The throat receives it 31 ticks later.
    pub fn inward(&self, u: f32) -> f32 {
        let lag = (1. - u.clamp(0., 1.)) * (self.heard.len() - 1) as f32;
        let i = (lag as usize).min(self.heard.len() - 2);
        let a = self.heard[i] as f32;
        a + (self.heard[i + 1] as f32 - a) * (lag - i as f32)
    }

    pub fn expansion(&self, now: f32, delay: f32) -> f32 {
        let mut lift = 0.;
        for wave in &self.waves {
            let age = now - wave.start as f32 - delay;
            // A short trough follows each crest before the petal settles.
            if (0.0..0.32).contains(&age) {
                let phase = age * std::f32::consts::TAU / 0.32;
                lift += wave.loud as f32 * phase.sin() * (1. - age / 0.32).powi(2);
            }
        }
        lift
    }

    pub fn petals(&self, layer: usize) -> f32 {
        let ticks = layer as f32 * 3.6;
        let i = ticks as usize;
        self.petals[i] + (self.petals[i + 1] - self.petals[i]) * ticks.fract()
    }
    /// A clock in cycles that sound speeds up: 0.1 a second in silence and up to 0.6 at full voice. Koi Pond's
    /// rings and its porpoising koi run on it, so the water moves faster while there is sound.
    pub fn tide(&self) -> f32 {
        self.tide as f32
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
        self.tide = (self.tide + DT * (0.1 + 0.5 * mic)) % 1024.0;

        let fresh = now - self.level_at < 0.3;
        let said = if speaking && fresh { self.said } else { 0.0 };
        let last = self.envelope;
        let tau = if said > last { 0.04 } else { 0.12 };
        self.envelope += (said - last) * glide(DT, tau);
        self.petals.rotate_right(1);
        self.petals[0] = self.envelope as f32;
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
    /// The light theme scales sphere brightness by 0.7.
    pub fn targets(&self, form: Form, name: &str, now: f32, out: &mut [[f32; 4]]) {
        let now = f64::from(now);
        match name {
            "helix" => self.helix(form, now, out),
            "ear" | "orb" => self.ear(form, now, out),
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
