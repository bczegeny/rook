//! Anchored minimal 3D Water Sphere with living internal currents, eddies, and whirlpool-mist exit.
//! Verbatim port of Designer's approved Speaking Orb study (orb.cpp):
//! - 460-grain minimal outer liquid shell: ZERO whole-orb scale-pumping, ZERO outer globe spin.
//! - 1,080 grains in 4 living internal golden water currents + 180 grains in 4 core eddies + 72 sparkles.
//! - Speech amplitude accelerates internal flow, wave crests, and subtle local shell ripples.
//! - Fixed-tilt 3D differential liquid whirlpool into caustic micro-mist ring vanish on exit.
use super::common::*;
use super::idle::freeze;

pub const ORB_SHELL: usize = 460;
const ORB_STREAMS: usize = ORB_SHELL + 1080;
const ORB_EDDIES: usize = ORB_STREAMS + 180;
const ORB_RADIUS: f64 = 38.0;
const ORB_RATE: f64 = TAU / 6.0;
const GA: f64 = 2.399_963_229_728_653;
const FLOW_NORM: f64 = 1.17;
const SPEAKING_EXIT_TICKS: u32 = 45;
const HISTORY_LEN: usize = 128;

#[inline]
fn jitter(i: usize, k: usize) -> f64 {
    noise_hash((7907 * k + i) as u32) - 0.5
}

#[inline]
fn normal3(i: usize, k: usize) -> f64 {
    jitter(i, k) + jitter(i, k + 1) + jitter(i, k + 2)
}

#[inline]
fn remainder_half_tau(val: f64) -> f64 {
    let period = TAU * 0.5;
    let q = (val / period).round();
    val - q * period
}

/// Transverse curl wave field (orb.cpp:31-34).
#[inline]
fn orb_curl(p: V, f: f64, grain: f64) -> V {
    let x = 5.0 * p.x + f;
    let y = 6.0 * p.y - 2.0 * f;
    let z = 7.0 * p.z + grain;
    V::new(
        y.sin() + 0.48 * z.cos(),
        z.sin() + 0.48 * x.cos(),
        x.sin() + 0.48 * y.cos(),
    )
}

#[derive(Clone, Copy, Default)]
struct ExitGrain {
    x: f64,
    y: f64,
    z: f64,
    d: f64,
    prev_x: f64,
    prev_y: f64,
    is_shell: bool,
    src_idx: usize,
    rad_scale: f32,
    shade: f32,
    salt_override: f32,
}

pub struct SpeakingState {
    tick: u64,
    f: f64,
    flow: f64,
    drag: f64,
    last_level: f64,
    last_level_at: Option<u64>,
    history: [f64; HISTORY_LEN],
    prev_xy: Box<[(f64, f64); COUNT]>,
    prev_valid: bool,
    wave_buf: Box<[f64; COUNT]>,
    exit_grains: Vec<ExitGrain>,
    exit_outer: f64,
    exit_tick: u32,
    exit_active: bool,
}

impl SpeakingState {
    pub fn new() -> Self {
        Self {
            tick: 0,
            f: 0.0,
            flow: 0.0,
            drag: 0.0,
            last_level: 0.0,
            last_level_at: None,
            history: [0.0; HISTORY_LEN],
            prev_xy: vec![(0.0, 0.0); COUNT]
                .into_boxed_slice()
                .try_into()
                .unwrap(),
            prev_valid: false,
            wave_buf: vec![0.0; COUNT]
                .into_boxed_slice()
                .try_into()
                .unwrap(),
            exit_grains: Vec::new(),
            exit_outer: ORB_RADIUS,
            exit_tick: 0,
            exit_active: false,
        }
    }

    pub fn reset(&mut self) {
        self.tick = 0;
        self.f = 0.0;
        self.flow = 0.0;
        self.drag = 0.0;
        self.last_level = 0.0;
        self.last_level_at = None;
        self.history.fill(0.0);
        self.prev_valid = false;
        self.exit_active = false;
        self.exit_tick = 0;
    }

    #[inline]
    fn level_at(&self, lag_secs: f64) -> f64 {
        let lag = (lag_secs * 60.0).clamp(0.0, (HISTORY_LEN - 2) as f64);
        let base = lag.floor() as usize;
        let cur = (self.tick as usize) % HISTORY_LEN;
        let i0 = (cur + HISTORY_LEN - base) % HISTORY_LEN;
        let i1 = (i0 + HISTORY_LEN - 1) % HISTORY_LEN;
        mix(self.history[i0], self.history[i1], fract(lag))
    }

    /// Crossfade the returning wave into the next launch at the deep end of each stream (orb.cpp:25-29).
    #[inline]
    fn crest(&self, u: f64, k: usize) -> f64 {
        let turn = fract(u / TAU + 0.10);
        let lag = 0.027 * (k as f64) + 0.52 * turn;
        mix(
            self.level_at(lag + 0.52),
            self.level_at(lag),
            ease(turn / 0.20),
        )
    }

    fn render_orb(&mut self, state: &mut [KoiState; COUNT], reduced_motion: bool) {
        let f = self.f;
        let flow = self.flow;
        let drag = self.drag;
        let r_orb = ORB_RADIUS;

        // 1. Internal currents (460..1540), core eddies (1540..1720), and drifting sparkles (1720..1792).
        for i in ORB_SHELL..COUNT {
            let seed = noise_hash((i + 2212) as u32);
            let a = (i as f64) * GA;
            let (p, mut d, tone) = if i < ORB_STREAMS {
                let j = i - ORB_SHELL;
                let k = j % 4;
                let u = TAU * (((j / 4) as f64 + 0.5 + 0.94 * jitter(i, 1)) / 270.0) + 2.0 * flow;
                let w = self.crest(u, k);
                self.wave_buf[i] = w;
                let cross = normal3(i, 4);
                let depth = normal3(i, 8);
                let bend = 0.13 * (2.0 * u - 2.0 * f + 0.83 * k as f64).sin()
                    + 0.07 * (3.0 * u + f + 0.35 * cross).sin()
                    + 0.20 * w * (3.0 * u - 2.0 * flow + k as f64).sin();
                let width = 0.117 + 0.039 * (u + 0.83 * k as f64 - f).cos();
                let r = 0.65 - 0.204 * u.cos() + width * cross + 0.035 * (2.0 * u + f + k as f64).sin();
                let theta = u + 0.23 * u.sin() + bend + 0.11 * cross;
                let lat = 0.25 * (2.0 * u + 0.47 * k as f64 + 0.5 * f.sin()).sin() + 0.104 * depth;
                let mut p = V::new(
                    r * theta.cos() * lat.cos(),
                    r * theta.sin() * lat.cos(),
                    r * lat.sin(),
                );
                rotate(&mut p.y, &mut p.z, 0.69 + 0.14 * (f + 2.0 * k as f64).sin() + 0.11 * cross);
                rotate(&mut p.x, &mut p.z, 0.23 * (k as f64 * 1.7 + f).sin());
                rotate(
                    &mut p.x,
                    &mut p.y,
                    ((k / 2) as f64) * TAU * 0.5
                        + 0.54 * ((k % 2) as f64)
                        + 0.36 * (f + k as f64).sin()
                        + 0.32,
                );
                let c = orb_curl(p, 2.0 * flow, 0.48 * cross + 0.25 * depth)
                    .scale((0.30 + 0.95 * w) / r_orb);
                p = p.add(c);
                let len = p.len3().max(1e-6);
                p = p.scale(len.clamp(0.26, 0.90) / len);
                let front = ease((p.z + 0.33) / 0.78);
                let fold = (-sq(cross / 0.55)).exp();
                let flicker = 0.5 + 0.5 * (4.0 * u - 3.0 * flow + 13.0 * seed).cos();
                let mut d = (0.037 + 0.265 * front) * (0.26 + 0.74 * fold) * (0.47 + seed);
                d *= 0.84 + 0.24 * flicker + 0.14 * drag + w * (0.9 + 1.1 * flicker.powi(5));
                let tone = if w > 0.36 || (front > 0.84 && fold > 0.72) {
                    2
                } else if front > 0.34 {
                    1
                } else {
                    0
                };
                (p, d, tone)
            } else if i < ORB_EDDIES {
                let j = i - ORB_STREAMS;
                let k = j % 4;
                let u = TAU * (((j / 4) as f64 + 0.5 + jitter(i, 1)) / 45.0) + 3.0 * flow;
                let h = 0.5 - 0.5 * u.cos();
                let w = self.level_at(0.16 * h + 0.012 * k as f64);
                let r = (0.096 + 0.224 * h + 0.028 * normal3(i, 4)).clamp(0.08, 0.336);
                let theta = u + 0.85 * h + (k as f64) * TAU * 0.25
                    + 0.28 * (f + k as f64).sin()
                    + 0.14 * normal3(i, 8);
                let mut p = V::new(r * theta.cos(), r * theta.sin(), 0.044 * (2.0 * u + k as f64).sin());
                rotate(&mut p.y, &mut p.z, 0.81 + 0.43 * (f + k as f64).sin());
                rotate(&mut p.x, &mut p.y, 0.54 * (2.0 * f + k as f64).sin());
                let d = (0.026 + 0.073 * ease(0.5 + 2.6 * p.z))
                    * (0.48 + 0.91 * seed)
                    * (1.0 + 2.5 * w)
                    * (0.52 + 0.48 * h);
                let tone = if w > 0.49 {
                    2
                } else if p.z > 0.0 {
                    1
                } else {
                    0
                };
                (p, d, tone)
            } else {
                let u = a + flow;
                let lat = 0.72 * (2.0 * u + i as f64).sin();
                let r = 0.74 + 0.226 * (u + 0.5 * i as f64).sin();
                let p = V::new(
                    r * u.cos() * lat.cos(),
                    r * u.sin() * lat.cos(),
                    r * lat.sin(),
                );
                let flash = 0.5 + 0.5 * (4.0 * f + 7.0 * a).sin();
                let d = (0.021 + 0.14 * seed.powi(3))
                    * (0.24 + 0.76 * flash)
                    * (1.0 + 0.68 * self.crest(u, i % 4));
                let tone = if seed > 0.76 { 2 } else { 1 };
                (p, d, tone)
            };
            d *= (if sparkle(i as u32) { 0.31 } else { 1.21 }) / (1.0 + 0.96 * salt(i as u32));
            let nx = r_orb * p.x;
            let ny = r_orb * p.y;
            let nz = 0.53 * p.z - 0.23;
            let (vx, vy) = if !reduced_motion && self.prev_valid {
                let (px, py) = self.prev_xy[i];
                let exposure = 32.0 + 22.0 * drag;
                (
                    ((nx - px) * exposure).clamp(-130.0, 130.0),
                    ((ny - py) * exposure).clamp(-130.0, 130.0),
                )
            } else {
                (0.0, 0.0)
            };
            self.prev_xy[i] = (nx, ny);
            state[i] = KoiState::simple(nx, ny, vx, vy, d, nz, tone);
        }

        // 2. Anchored 460-grain minimal outer liquid shell (ZERO scale-pumping, ZERO outer spin).
        for i in 0..ORB_SHELL {
            let a = (i as f64) * GA + 0.056 * jitter(i, 3);
            let z = 2.0 * ((i as f64 + 0.5) / (ORB_SHELL as f64)) - 1.0;
            let r = (1.0 - z * z).max(0.0).sqrt();
            let x = r * a.cos();
            let y = r * a.sin();
            let mut local = 0.0_f64;
            let mut j = ORB_SHELL;
            while j < ORB_STREAMS {
                let b = state[j];
                let dist = sq(x - b.x / r_orb)
                    + sq(y - b.y / r_orb)
                    + sq(z - (b.z + 0.23) / 0.53);
                local = local.max(self.wave_buf[j] * sq(sat(1.0 - dist / 0.38)));
                j += 17;
            }
            let ripple = (7.0 * a + 11.0 * z - 5.0 * flow + (i as f64) * 0.73).sin();
            let radius = r_orb + (0.08 + 0.82 * local) * ripple;
            let edge = (1.0 - z.abs()).max(0.0).powf(3.6);
            let glint = (-0.42 * x - 0.48 * y + 0.77 * z).max(0.0).powi(14);
            let mut d = (0.009 + 0.019 * ease(3.0 * z) + edge * 0.48 + 0.38 * glint)
                * (0.54 + 0.88 * noise_hash((i + 2212) as u32));
            d *= 1.0 + local * (0.76 + 0.57 * ripple);
            d *= (if sparkle(i as u32) { 0.31 } else { 1.21 }) / (1.0 + 0.96 * salt(i as u32));
            let tone = if glint > 0.14 || edge > 0.48 || local > 0.44 {
                2
            } else if edge > 0.14 || z > 0.0 {
                1
            } else {
                0
            };
            let nx = radius * x;
            let ny = radius * y;
            let nz = 0.53 * radius * z / r_orb - 0.23;
            let (vx, vy) = if !reduced_motion && self.prev_valid {
                let (px, py) = self.prev_xy[i];
                (
                    ((nx - px) * 24.0).clamp(-130.0, 130.0),
                    ((ny - py) * 24.0).clamp(-130.0, 130.0),
                )
            } else {
                (0.0, 0.0)
            };
            self.prev_xy[i] = (nx, ny);
            state[i] = KoiState::simple(nx, ny, vx, vy, d, nz, tone);
        }
        self.prev_valid = true;
    }

    pub fn step(
        &mut self,
        raw_level: Option<f64>,
        reduced_motion: bool,
        state: &mut [KoiState; COUNT],
    ) {
        if reduced_motion {
            self.reset();
            self.render_orb(state, true);
            freeze(state);
            return;
        }
        // A paused speaker sends explicit zeroes. Only missing telemetry falls back to ambient cadence.
        if let Some(level) = raw_level {
            self.last_level = sat(level);
            self.last_level_at = Some(self.tick);
        }
        let t = (self.tick as f64) * DT;
        let level = if self.last_level_at.is_some_and(|tick| self.tick.saturating_sub(tick) < 18) {
            self.last_level
        } else {
            sat(0.38 + 0.22 * (t * 4.7).sin() + 0.16 * (t * 2.3 + 1.1).sin())
        };
        self.drag += (level - self.drag) * if level > self.drag { 0.32 } else { 0.096 };
        self.tick += 1;
        self.history[(self.tick as usize) % HISTORY_LEN] = level;
        self.f = (self.f + TAU / 360.0) % TAU;
        self.flow = (self.flow + (TAU / 360.0) * (0.66 + 1.46 * self.drag) / FLOW_NORM) % TAU;
        self.render_orb(state, false);
    }

    /// Snapshot live Speaking Water Sphere slots for the fixed-tilt 3D differential liquid
    /// whirlpool -> caustic micro-mist ring vanish exit (orb.cpp:207-260).
    pub fn start_exit(&mut self, hero: &[KoiState; COUNT], to_perm: &[usize; COUNT]) {
        if self.exit_grains.len() != COUNT {
            self.exit_grains.resize(COUNT, ExitGrain::default());
        }
        let mut outer = 1.0_f64;
        for i in 0..COUNT {
            let s = hero[i];
            let src_idx = to_perm[i];
            outer = outer.max(s.x.hypot(s.y));
            let salt_val = if s.salt_override >= 0.0 {
                s.salt_override
            } else {
                salt(src_idx as u32) as f32
            };
            self.exit_grains[i] = ExitGrain {
                x: s.x,
                y: s.y,
                z: s.z,
                d: s.d,
                prev_x: s.x,
                prev_y: s.y,
                is_shell: src_idx < ORB_SHELL,
                src_idx,
                rad_scale: s.rad_scale,
                shade: s.shade,
                salt_override: salt_val,
            };
        }
        self.exit_outer = outer;
        self.exit_tick = 0;
        self.exit_active = true;
    }

    pub fn cancel_exit(&mut self) {
        self.exit_active = false;
        self.exit_tick = 0;
    }

    /// Step the 45-tick fixed-tilt 3D differential liquid whirlpool + caustic micro-mist exit.
    /// Returns `true` on the final vanished frame so Disperse can spawn the next icon.
    pub fn step_exit(&mut self, reduced_motion: bool, out: &mut [KoiState; COUNT]) -> bool {
        if reduced_motion || !self.exit_active || self.exit_grains.len() != COUNT {
            self.exit_active = false;
            return true;
        }
        self.exit_tick = (self.exit_tick + 1).min(SPEAKING_EXIT_TICKS);
        let t = (f64::from(self.exit_tick) * DT).min(0.74);
        let ignite = ramp(t, 0.0, 0.12);
        let u = sat(t / 0.58);
        let spin = ORB_RATE
            * (t + 15.0 * (0.58 * (u.powi(3) - 0.5 * u.powi(4)) + (t - 0.58).max(0.0)));
        let snap = sat((t - 0.58) / 0.14);
        let draw = u.powf(1.72);
        let pearl = (4.32 / self.exit_outer).min(1.0);
        let pinch = (1.0 - 0.98 * snap).max(0.0).powf(3.25);
        let tilt = mix(mix(1.0, 0.66, ramp(t, 0.0, 0.36)), 0.24, snap);
        let shutter = 60.0 * (0.52 - 0.24 * draw) * (1.0 - ramp(t, 0.54, 0.65));
        let d_scale = mix(1.0, pearl, draw).powf(1.15)
            * pinch.powf(1.28)
            * (1.0 - ramp(snap, 0.26, 0.92));

        for (i, dst) in out.iter_mut().enumerate() {
            let g = &mut self.exit_grains[i];
            let si = g.src_idx;
            let r = g.x.hypot(g.y);
            let q = r / self.exit_outer;
            let origin = g.y.atan2(g.x);
            let seed = noise_hash((si + 374) as u32);
            let lane = normal3(si, 5);
            let delay = (if g.is_shell { 0.55 } else { -0.18 }) + 0.23 * lane;
            let pack = draw - delay * draw * (1.0 - draw);
            let radius = r * mix(1.0, pearl, pack) * pinch;
            let spiral = 3.52 * (1.0 - q) + 0.19 * lane + 0.26 * g.z;
            let target = spiral - 0.35;
            let turn = remainder_half_tau(target - origin);
            let coil = 1.0 - (-(0.61 - 0.10 * delay).min(0.635) * spin).exp();
            let a = origin + spin * (1.0 + 0.85 * sq(1.0 - q)) + turn * coil;
            let mut z = mix(
                g.z,
                -0.25 + 0.41 * q * spiral.sin() * (target - origin - turn).cos(),
                coil,
            );
            let mut x = radius * a.cos();
            let mut y = radius * a.sin() * tilt;
            z = mix(z, -0.25, snap);

            let arc = (-sq((origin + 0.22 + 0.32 * g.z).sin() / 0.24)).exp();
            let jet = (-sq(turn / 0.42)).exp();
            let crest = 0.5 + 0.5 * (9.0 * q + 2.0 * spin - 1.2 * lane).cos();
            let mut brilliance = 0.042 + 0.36 * seed.powi(5) + 0.44 * jet + 0.13 * crest;
            if g.is_shell {
                brilliance *= 0.32 + 1.86 * arc * (1.0 - draw) + jet;
            }
            brilliance *= (if sparkle(si as u32) { 0.30 } else { 1.18 }) / (1.0 + 0.96 * salt(si as u32));
            let mut d = mix(g.d, brilliance, ignite) * d_scale;
            let mut tone: u8 = if jet > 0.54 || arc > 0.70 {
                2
            } else if z > -0.27 {
                1
            } else {
                0
            };

            if t > 0.58 && t < 0.72 && g.is_shell && si % 5 == 0 {
                let az = (si as f64) * GA;
                let burst = 1.0 - (1.0 - snap).max(0.0).powf(3.65);
                let mist = (22.0 + 4.0 * seed) * burst;
                x += mist * az.cos();
                y += mist * (0.21 * az.sin() + 0.056 * lane);
                z += 0.29 * burst * az.sin();
                d += (0.039 + 0.17 * seed.powi(3))
                    * ease(snap / 0.18)
                    * (1.0 - snap).max(0.0).powf(1.9)
                    * if sparkle(si as u32) { 0.27 } else { 1.0 };
                tone = 2;
            }

            let vx = ((x - g.prev_x) * shutter).clamp(-130.0, 130.0);
            let vy = ((y - g.prev_y) * shutter).clamp(-130.0, 130.0);
            g.prev_x = x;
            g.prev_y = y;

            let mut row = KoiState::simple(x, y, vx, vy, d, z, tone);
            row.rad_scale = g.rad_scale;
            row.shade = g.shade;
            row.salt_override = g.salt_override;
            *dst = row;
        }

        let done = self.exit_tick >= SPEAKING_EXIT_TICKS;
        if done {
            for dst in out.iter_mut() {
                dst.x = 0.0;
                dst.y = 0.0;
                dst.z = 0.0;
                dst.vx = 0.0;
                dst.vy = 0.0;
                dst.d = 0.0;
            }
            self.exit_active = false;
        }
        done
    }
}
