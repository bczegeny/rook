//! Each thinking turn starts with Dual Koi Current and interleaves it between Pagoda Lantern and Paper Orb.
use super::common::*;
use std::sync::OnceLock;

pub const KOI: usize = 792;
const TICKS: usize = 360;
const R: f64 = 33.5;
const TILT: f64 = 0.65;
const DUAL_EXIT_PINCH: f64 = 0.62;
const DUAL_EXIT_END: f64 = 0.70;
const DUAL_EXIT_TICKS: u32 = 42;

fn rand1(i: usize) -> f64 {
    noise_hash(i as u32 + 11041)
}
fn jitter(i: usize) -> f64 {
    rand1(i) - 0.5
}
fn q(i: usize) -> f64 {
    fract(0.61803398875 * i as f64 + 0.19)
}
fn az(i: usize) -> f64 {
    TAU * fract(i as f64 * 0.75487766625 + 0.47)
}

fn eye_angle(g: &Grain) -> f64 {
    (g.p.y + 3.6).atan2(g.p.x + 40.0)
}

fn orbit_radius(x: f64) -> f64 {
    R + 3.3 * (0.045 * x).sin()
}

fn model() -> &'static [(Grain, f64); KOI] {
    static MODEL: OnceLock<[(Grain, f64); KOI]> = OnceLock::new();
    MODEL.get_or_init(|| {
        use Part::*;
        let fish = &base_sculpture().fish;
        let mut result = [Grain::default(); KOI];
        let mut n = 0;
        for (part, count) in [
            (Body, 348),
            (Arch, 56),
            (Eye, 26),
            (Lip, 12),
            (Barbel, 20),
            (Tail, 164),
            (Dorsal, 52),
            (Fan, 90),
            (Pelvic, 24),
        ] {
            let source: Vec<_> = fish.iter().copied().filter(|g| g.part == part).collect();
            if part == Eye {
                for side in [1.0, -1.0] {
                    let mut rim = Vec::new();
                    for &g in source.iter().filter(|g| g.v == side) {
                        if g.u == 1.0 {
                            result[n] = g;
                            n += 1;
                        } else {
                            rim.push(g);
                        }
                    }
                    rim.sort_by(|a, b| eye_angle(a).total_cmp(&eye_angle(b)));
                    for j in 0..12 {
                        result[n] = rim[j * rim.len() / 12];
                        n += 1;
                    }
                }
            } else {
                for j in 0..count {
                    result[n] = source[(2 * j + 1) * source.len() / (2 * count)];
                    n += 1;
                }
            }
        }
        result.map(|g| (g, orbit_radius(g.p.x)))
    })
}

/// The lead koi keeps its original sculpture slots during the split.
pub fn twins_lead_slots() -> &'static [usize; COUNT] {
    static SLOTS: OnceLock<[usize; COUNT]> = OnceLock::new();
    SLOTS.get_or_init(|| {
        let fish = &base_sculpture().fish;
        let mut used = [false; COUNT];
        let mut slots = [0; COUNT];
        for (i, (g, _)) in model().iter().enumerate() {
            let mut best = 0;
            let mut distance = f64::INFINITY;
            for (j, candidate) in fish.iter().enumerate() {
                if used[j] || candidate.part != g.part {
                    continue;
                }
                let v = g.p.sub(candidate.p);
                let d = sq(v.x) + sq(v.y) + sq(v.z);
                if d < distance {
                    best = j;
                    distance = d;
                    if d == 0.0 {
                        break;
                    }
                }
            }
            assert!(distance < 1e-8);
            used[best] = true;
            slots[i] = best;
        }
        for (slot, j) in slots[KOI..]
            .iter_mut()
            .zip((0..COUNT).filter(|&j| !used[j]))
        {
            *slot = j;
        }
        slots
    })
}

#[derive(Default, Clone, Copy)]
struct Sample {
    p: V,
    d: f64,
    tone: u8,
}

#[derive(Default, Clone, Copy)]
struct DualExitGrain {
    e_r: f64,
    e_ang: f64,
    start_z: f64,
    start_d: f64,
    aft: f64,
    seed: f64,
    lane: f64,
    prev_x: f64,
    prev_y: f64,
    tone: u8,
    rad_scale: f32,
    shade: f32,
    salt_override: f32,
}

pub struct ThinkingState {
    ticks: [Option<usize>; 3],
    frames: [Vec<Sample>; 3],
    lanterns: [Vec<KoiState>; 2],
    dual_exit_grains: Vec<DualExitGrain>,
    dual_exit_tick: u32,
    dual_exit_active: bool,
}

impl ThinkingState {
    pub fn new() -> Self {
        Self {
            ticks: [None; 3],
            frames: std::array::from_fn(|_| vec![Sample::default(); COUNT]),
            lanterns: Default::default(),
            dual_exit_grains: Vec::new(),
            dual_exit_tick: 0,
            dual_exit_active: false,
        }
    }
    #[allow(dead_code)]
    pub fn reset(&mut self) {
        self.ticks = [None; 3];
        self.dual_exit_active = false;
        self.dual_exit_tick = 0;
    }

    /// Snapshot the exact live Dual Koi hero slots so the inward-whip exit begins with
    /// zero frame-1 jump and accelerates monotonically in the exact same spin direction.
    pub fn start_dual_exit(&mut self, hero: &[KoiState; COUNT], to_perm: &[usize; COUNT]) {
        let fish = model();
        let tilt_sin = TILT.sin();
        if self.dual_exit_grains.len() != COUNT {
            self.dual_exit_grains
                .resize(COUNT, DualExitGrain::default());
        }
        for i in 0..COUNT {
            let s = hero[i];
            let src_idx = to_perm[i];
            let aft = if src_idx < 2 * KOI {
                let (g, _) = fish[(src_idx + KOI - src_idx / KOI) % KOI];
                sat((g.p.x + 52.0) / 114.0)
            } else {
                0.72 + 0.28 * q(src_idx - 2 * KOI)
            };
            let ex = s.x;
            let ey = s.y / tilt_sin;
            let e_r = ex.hypot(ey);
            let e_ang = ey.atan2(ex);
            let seed = fract(src_idx as f64 * 0.754_877_666_25 + 0.426);
            let lane = (src_idx as f64 * 2.399_963).sin() + 0.52 * (src_idx as f64 * 0.718).cos();
            let salt_val = if s.salt_override >= 0.0 {
                s.salt_override
            } else {
                salt(src_idx as u32) as f32
            };
            self.dual_exit_grains[i] = DualExitGrain {
                e_r,
                e_ang,
                start_z: s.z,
                start_d: s.d,
                aft,
                seed,
                lane,
                prev_x: s.x,
                prev_y: s.y,
                tone: s.tone,
                rad_scale: s.rad_scale,
                shade: s.shade,
                salt_override: salt_val,
            };
        }
        self.dual_exit_tick = 0;
        self.dual_exit_active = true;
    }

    pub fn cancel_dual_exit(&mut self) {
        self.dual_exit_active = false;
        self.dual_exit_tick = 0;
    }

    /// Conservation-of-angular-momentum 16x inward whip from Spinning Dual Koi into a tight
    /// center vanish. Returns `true` on the final vanished frame so the caller can spawn the
    /// next icon cleanly out of particles.
    pub fn step_dual_exit(&mut self, reduced_motion: bool, out: &mut [KoiState; COUNT]) -> bool {
        if reduced_motion || !self.dual_exit_active || self.dual_exit_grains.len() != COUNT {
            self.dual_exit_active = false;
            return true;
        }
        self.dual_exit_tick = (self.dual_exit_tick + 1).min(DUAL_EXIT_TICKS);
        let elapsed = f64::from(self.dual_exit_tick) * DT;
        let speed = TAU / 6.0;
        let boost = 15.0;
        let w_in = DUAL_EXIT_PINCH - 0.04;
        let a_in = sat((elapsed - 0.04) / w_in);
        let spin_in = speed
            * (elapsed.min(DUAL_EXIT_PINCH)
                + boost * w_in * (a_in.powi(4) - 0.6 * a_in.powi(5)));
        let spin_post = if elapsed > DUAL_EXIT_PINCH {
            let dt_post = elapsed - DUAL_EXIT_PINCH;
            let span_post = (DUAL_EXIT_END - DUAL_EXIT_PINCH).max(DT);
            let p = sat(dt_post / span_post);
            speed * (1.0 + boost) * dt_post * (1.0 - 0.45 * p)
        } else {
            0.0
        };
        let spin = spin_in + spin_post;
        let breath = ramp(elapsed, 0.0, 0.10);
        let wind = ramp(elapsed, 0.10, DUAL_EXIT_PINCH);
        let light_morph = ramp(elapsed, 0.12, 0.42);
        let vanish = ramp(elapsed, DUAL_EXIT_PINCH - 0.01, DUAL_EXIT_END);
        let post_pull = if elapsed > DUAL_EXIT_PINCH {
            ramp(elapsed, DUAL_EXIT_PINCH, DUAL_EXIT_END)
        } else {
            0.0
        };
        let flash_env = (-sq((elapsed - DUAL_EXIT_PINCH) / 0.032)).exp();
        let tilt_sin = TILT.sin();
        let u_base = sat((elapsed - 0.10) / (DUAL_EXIT_PINCH - 0.10));

        for (i, dst) in out.iter_mut().enumerate() {
            let g = &mut self.dual_exit_grains[i];
            let u = sat(u_base + 0.34 * u_base * (1.0 - u_base) * (0.48 - g.aft));
            let contraction = u * u * (3.0 - 2.0 * u);
            let r0 = g.e_r + 1.6 * breath;
            let gem = 0.45 + 2.2 * g.aft + 0.25 * g.lane.abs();
            let mut radius = mix(r0, gem, contraction);
            if post_pull > 0.0 {
                radius = mix(radius, 0.35 + 0.75 * g.aft, post_pull);
            }
            // Strictly forward spin: nose leads ahead of tail into a tight twin spiral
            // while angular speed accelerates smoothly from 1x to 16x (zero backward turn).
            let ang = g.e_ang + spin + 1.6 * (1.0 - g.aft) * wind;
            let y_scale = mix(tilt_sin, 1.0, contraction);
            let nx = radius * ang.cos();
            let ny = radius * ang.sin() * y_scale;
            let nz = mix(g.start_z, -0.30 + 0.14 * g.lane, wind);

            let vx = ((nx - g.prev_x) * 60.0 * mix(0.52, 0.36, wind)).clamp(-130.0, 130.0);
            let vy = ((ny - g.prev_y) * 60.0 * mix(0.52, 0.36, wind)).clamp(-130.0, 130.0);
            g.prev_x = nx;
            g.prev_y = ny;

            // Conserve luminance smoothly through the tight center pinch, then vanish cleanly.
            let mut glow = (0.084
                + 0.84 * g.seed.powi(7)
                + 0.24 * f64::from(g.lane.abs() > 0.97))
                * (1.0 - 0.5 * ramp(g.aft, 0.81, 1.18));
            if sparkle(i as u32) {
                glow *= 0.24;
            }
            let sheen = 1.0 + 0.29 * (2.0 * ang + 14.0 * elapsed).sin();
            let pack = contraction;
            let density = 1.6 * pack + 44.0 * pack.powi(6);
            let mut light = mix(g.start_d, glow * sheen, light_morph) / (1.0 + density);
            light *= 1.0 + pack.powi(3) * (3.2 * f64::from(g.seed > 0.9) - 0.55);
            if g.aft < 0.05 && g.seed > 0.78 {
                light += flash_env * 0.30;
            }
            light *= 1.0 - vanish;

            let mut row = KoiState::simple(nx, ny, vx, vy, light, nz, g.tone);
            row.rad_scale = g.rad_scale;
            row.shade = g.shade;
            row.salt_override = g.salt_override;
            *dst = row;
        }

        let done = self.dual_exit_tick >= DUAL_EXIT_TICKS;
        if done {
            self.dual_exit_active = false;
        }
        done
    }
    pub fn step(&mut self, icon: usize, reduced_motion: bool, out: &mut [KoiState; COUNT]) {
        let icon = icon % 3;
        let previous = self.ticks[icon];
        let tick = previous.map_or(0, |t| (t + 1) % TICKS);
        if icon != 0 {
            let lantern = [Lantern::Pagoda, Lantern::Orb][icon - 1];
            if reduced_motion {
                out.copy_from_slice(lantern.settled());
                for r in out {
                    r.vx = 0.0;
                    r.vy = 0.0;
                }
                return;
            }
            let frame = &mut self.lanterns[icon - 1];
            if previous.is_none() {
                frame.clone_from(lantern.settled());
            } else {
                lantern.step(tick, frame);
            }
            self.ticks[icon] = Some(tick);
            out.copy_from_slice(frame);
            return;
        }
        if previous.is_none() {
            let [prev, now, next] = &mut self.frames;
            scene(TICKS - 1, prev);
            scene(0, now);
            scene(1, next);
            self.ticks[0] = Some(0);
        } else if !reduced_motion {
            self.frames.rotate_left(1);
            self.ticks[0] = Some(tick);
            scene((tick + 1) % TICKS, &mut self.frames[2]);
        }
        let [prev, now, next] = &self.frames;
        for (i, dst) in out.iter_mut().enumerate() {
            let Sample { p, mut d, tone } = now[i];
            let mut vx = (next[i].p.x - prev[i].p.x) * 30.0;
            let mut vy = (next[i].p.y - prev[i].p.y) * 30.0;
            if i < 2 * KOI {
                d = (prev[i].d + 2.0 * d + next[i].d) * 0.25;
            }
            vx *= 0.52;
            vy *= 0.52;
            if reduced_motion {
                vx = 0.0;
                vy = 0.0;
            }
            *dst = KoiState::simple(p.x, p.y, vx, vy, d, p.z, tone);
        }
    }
}

fn scene(tick: usize, frame: &mut [Sample]) {
    let t = tick as f64 / 60.0;
    let f = TAU * t / 6.0;
    twins(f, frame);
    let drift = 0.14;
    // Salt has only 256 distinct values across all 1792 grains.
    let offsets: [_; 256] = std::array::from_fn(|i| {
        let (s, c) = (TAU * (i as f64 / 255.0) + f).sin_cos();
        (drift * c, drift * s)
    });
    for (i, g) in frame.iter_mut().enumerate() {
        let index = (i as u32).wrapping_mul(1_597_334_677) >> 24;
        let (dx, dy) = offsets[index as usize];
        g.p.x += dx;
        g.p.y += dy;
        let h = (i as u32).wrapping_mul(2654435761);
        g.d *= if h % 100 < 14 {
            let b = salt(i as u32);
            0.9 + 0.52 * ((if h & 256 != 0 { 2.0 } else { 1.0 }) * f + TAU * b * 0.25).sin()
        } else {
            0.95
        };
    }
}

fn dust(mut p: V, d: f64, tone: u8, i: usize) -> Sample {
    let gain = if sparkle(i as u32) { 0.32 } else { 1.42 } / (1.0 + 1.45 * salt(i as u32));
    p.z /= 65.0;
    Sample {
        p,
        d: d * gain * (0.8 + 0.4 * rand1(i + 521)),
        tone,
    }
}

fn twins(f: f64, frame: &mut [Sample]) {
    let orbit = f + 0.083 * (2.0 * f).sin() + 1.57;
    let fish = model();
    let anatomy = |i: usize| fish[(i + KOI - i / KOI) % KOI];
    let mut eyes = [[V::default(); 2]; 2];
    let mut visibility = [[0.0; 2]; 2];
    let mut eye_grain = [false; COUNT];
    for h in 0..2 {
        let a = orbit + TAU * 0.5 * h as f64;
        let w = 4.0 * f + h as f64 * 2.8 + 0.21 * (2.0 * f).sin();
        let bank = 0.055 + 0.018 * w.sin();
        let sway = 0.73 * (w + 0.6).sin();
        let rise = 1.3 * (2.0 * f + h as f64).sin();
        let world = |mut p: V, (s, c): (f64, f64)| {
            rotate(&mut p.y, &mut p.z, bank);
            let mut v = V::new(p.z * c, p.y, p.z * s);
            rotate(&mut v.y, &mut v.z, -TILT);
            v
        };
        let swim = |mut p: V, (s, c): (f64, f64), beat: f64, radius: f64| {
            let x = p.x;
            let r = sq(sat((x + 24.0) / 84.0));
            let wave = beat.sin();
            p.z += r * 8.6 * wave + sway * sat((-x - 14.0) / 38.0);
            p.y += r * 5.5 * (beat + 0.73).sin() + 0.32 * wave;
            let mut center = V::new(radius * c, rise, radius * s);
            rotate(&mut center.y, &mut center.z, -TILT);
            let v = center.add(world(p.scale(0.73), (s, c)));
            let k = 550.0 / (550.0 - v.z);
            V::new(v.x * k, v.y * k, v.z)
        };
        let eye_axis = (a + 0.744 * 40.0 / R).sin_cos();
        let facing = world(V::new(0.0, 0.0, 1.0), eye_axis).z;
        for (j, side) in [-1.0, 1.0].into_iter().enumerate() {
            eyes[h][j] = swim(
                V::new(-40.0, -4.4, side * 6.8),
                eye_axis,
                w + 0.077 * 40.0,
                orbit_radius(-40.0),
            );
            visibility[h][j] = ease((side * facing + 0.24) / 0.48);
        }
        let tuck = 0.6 + 0.4 * ease((0.88 - (a + 0.744 * 25.0 / R).sin().abs()) / 0.5);
        let mut depth = [-100.0_f64; 4096];
        let mut cells = [0; KOI];
        let body = &mut frame[h * KOI..(h + 1) * KOI];
        for (j, dst) in body.iter_mut().enumerate() {
            let i = h * KOI + j;
            let (g, radius) = anatomy(i);
            let Grain {
                mut p,
                part,
                power,
                u,
                v,
                tone,
            } = g;
            let beat = w - 0.077 * p.x;
            let axis = (a - 0.744 * p.x / R).sin_cos();
            match part {
                Part::Tail => {
                    p.y += (p.y - 1.0) * u * 0.105 * (beat - 0.7).sin();
                    p.z += u * u * 3.0 * (beat - 0.9).sin();
                    rotate(
                        &mut p.y,
                        &mut p.z,
                        0.55 * u * axis.0 + 0.26 * u * axis.1 + 0.11 * u * beat.sin(),
                    );
                }
                Part::Fan | Part::Pelvic => {
                    let side = if p.z > 0.0 { 1.0 } else { -1.0 };
                    let e = w - 0.85 * u + side * 0.45;
                    p.y += u * 2.6 * e.sin();
                    p.x += u * 3.1 * e.cos();
                    p.z += side * u * 4.0 * e.cos();
                    let wall = if part == Part::Fan { 8.5 } else { 4.5 };
                    p.z = side * (wall + (side * p.z - wall).max(0.0) * (1.0 - 0.8 * tuck));
                    p.y = 5.0 + (p.y - 5.0) * (1.0 - 0.45 * tuck);
                    p.x += 7.0 * u * tuck;
                    let root = if part == Part::Fan { -28.0 } else { 0.0 };
                    p.x -= root;
                    p.y -= 5.0;
                    rotate(&mut p.x, &mut p.y, -0.70 * (0.46 + 0.18 * tuck));
                    p.x += root;
                    p.y += 5.0;
                }
                Part::Dorsal => {
                    p.y += (p.y + 11.0) * 0.12 * beat.sin();
                    p.z += 2.2 * u * (beat - 0.6).sin();
                }
                Part::Barbel => {
                    p.y += u * (1.32 * (w - 2.0 * u + v).sin() + 0.66 * (f - u).cos());
                    p.x += u * 0.9 * (w - 2.0 * u + v).cos();
                }
                _ => {}
            }
            // Fins move along the spine, but their lighting follows the original normal.
            let mut pos = if matches!(part, Part::Fan | Part::Pelvic | Part::Barbel) {
                swim(
                    p,
                    (a - 0.744 * p.x / R).sin_cos(),
                    w - 0.077 * p.x,
                    orbit_radius(p.x),
                )
            } else {
                swim(p, axis, beat, radius)
            };
            let front = world(p, axis).z;
            let mut d = power
                * (0.29 + 0.93 * ease((front + 7.0) / 14.0))
                * if h == 1 { 0.69 } else { 0.75 };
            if part == Part::Fan {
                d *= 1.13;
            }
            if part == Part::Tail {
                d = power * (0.59 + 0.28 * u);
            }
            let mut pigment = if h == 1 {
                2
            } else {
                u8::from(tone == 2 && !matches!(part, Part::Body | Part::Arch))
            };
            if part == Part::Eye {
                eye_grain[i] = true;
                let side = usize::from(v > 0.0);
                let center = eyes[h][side];
                if u == 1.0 {
                    pos = center.add(V::new(-0.65, -0.82, 1.0));
                    pos.z += 2.0;
                    pigment = 2;
                } else {
                    let angle = eye_angle(&g);
                    pos = center.add(V::new(4.65 * angle.cos(), 4.5 * angle.sin(), 0.0));
                }
                d = if u == 1.0 { 5.2 } else { 0.23 } * visibility[h][side];
            }
            if h == 0 && sparkle(i as u32) {
                d *= 0.26;
            }
            if h == 1 && part != Part::Eye {
                d *= if sparkle(i as u32) {
                    0.57
                } else {
                    1.14 - 0.46 * salt(i as u32)
                };
            }
            pos.z /= 94.0;
            *dst = Sample {
                p: pos,
                d,
                tone: pigment,
            };
            let cell = (32.0 + pos.x * 0.5).clamp(1.0, 62.0) as usize
                + 64 * (32.0 + pos.y * 0.5).clamp(1.0, 62.0) as usize;
            cells[j] = cell;
            depth[cell] = depth[cell].max(pos.z * 94.0);
        }
        for (j, g) in body.iter_mut().enumerate() {
            let k = cells[j];
            let front = depth[k]
                .max(depth[k - 1])
                .max(depth[k + 1])
                .max(depth[k - 64])
                .max(depth[k + 64]);
            if !eye_grain[h * KOI + j] {
                g.d *= 1.0 - 0.82 * ease((front - g.p.z * 94.0 - 3.0) / 11.0);
            }
            g.p.z = g.p.z * 0.46 - 0.20;
        }
    }
    for (j, dst) in frame[2 * KOI..].iter_mut().enumerate() {
        let h = j % 2;
        let u = q(j);
        let a = orbit + TAU * 0.5 * h as f64 - 1.02 - 1.34 * u;
        let curl = az(j) + 2.0 * f - 5.0 * u;
        let r = R
            + if j % 4 < 2 { -1.0 } else { 1.0 } * (4.0 + 3.0 * (3.0 * u + f).sin())
            + 3.0 * curl.cos()
            + jitter(j) * 5.0;
        let mut p = V::new(
            r * a.cos(),
            3.0 * curl.sin() + 1.5 * (3.0 * a + 2.0 * f).sin(),
            r * a.sin(),
        );
        rotate(&mut p.y, &mut p.z, -TILT);
        *dst = dust(
            p,
            (0.04 + 0.10 * rand1(j + 72)) * (1.0 - 0.63 * u),
            if h == 1 { 2 } else { 1 },
            2 * KOI + j,
        );
    }
    // Clear each socket through both cheeks and the current behind them.
    for (i, g) in frame.iter_mut().enumerate() {
        g.p.z = g.p.z.min(0.08);
        if eye_grain[i] {
            continue;
        }
        for h in 0..2 {
            for j in 0..2 {
                let delta = eyes[h][j].sub(g.p);
                if sq(delta.x) + sq(delta.y) < sq(5.6) {
                    g.d *= 1.0 - visibility[h][j] * ease((5.6 - delta.len2()) / 1.3);
                }
            }
        }
    }
}

// The study uses these IDs to offset the water phase.
#[derive(Clone, Copy, PartialEq)]
enum Lantern {
    Orb = 0,
    Pagoda = 2,
}

impl Lantern {
    fn settled(self) -> &'static Vec<KoiState> {
        static PAGODA: OnceLock<Vec<KoiState>> = OnceLock::new();
        static ORB: OnceLock<Vec<KoiState>> = OnceLock::new();
        let cache = match self {
            Self::Pagoda => &PAGODA,
            Self::Orb => &ORB,
        };
        cache.get_or_init(|| {
            let mut frame = vec![KoiState::default(); COUNT];
            // Run the preceding cycle and retain frame zero with its spring velocities.
            for tick in 0..=TICKS {
                self.step(tick % TICKS, &mut frame);
            }
            frame
        })
    }

    fn step(self, tick: usize, frame: &mut [KoiState]) {
        let t = TAU * tick as f64 / TICKS as f64;
        let yaw = if self == Self::Pagoda { 0.20 } else { 0.16 };
        let mut scene = Scene {
            icon: self,
            n: 0,
            t,
            yaw: yaw * t.sin() + 0.024 * (2.0 * t + 0.3).sin(),
            pitch: 0.223 + 0.027 * (t + 0.7).sin(),
            roll: 0.034 * (t - 0.25).sin() + 0.004 * (2.0 * t + 0.4).sin(),
            bob: 2.65 * (2.0 * t + 0.2).sin() + 0.4 * t.sin(),
            sway: 1.56 * (t - 0.6).sin(),
            flicker: 1.0
                + 0.077 * (5.0 * t).sin()
                + 0.046 * (9.0 * t + 0.8).cos()
                + 0.032 * (14.0 * t).sin(),
            frame,
        };
        match self {
            Self::Pagoda => scene.pagoda(),
            Self::Orb => scene.orb(),
        }
        scene.water();
        assert_eq!(scene.n, COUNT);
    }
}

fn polar(r: f64, h: f64, a: f64) -> V {
    V::new(r * a.sin(), h, r * a.cos())
}

fn lantern_jitter(i: u32) -> f64 {
    2.0 * noise_hash(i) - 1.0
}

fn gauss(i: u32) -> f64 {
    (-2.0 * (1.0 - noise_hash(i + 2903)).ln()).sqrt() * (TAU * noise_hash(i + 5897)).cos()
}

struct Scene<'a> {
    icon: Lantern,
    n: usize,
    t: f64,
    yaw: f64,
    pitch: f64,
    roll: f64,
    bob: f64,
    sway: f64,
    flicker: f64,
    frame: &'a mut [KoiState],
}

impl Scene<'_> {
    fn add(&mut self, mut p: V, power: f64, tone: u8, part: u8) {
        if part < 3 {
            rotate(&mut p.x, &mut p.z, -self.yaw);
            p.y -= 27.0;
            rotate(&mut p.x, &mut p.y, self.roll);
            p.y += 27.0 + self.bob;
            p.x += self.sway;
        }
        let angle = if part >= 3 { 0.239 } else { self.pitch };
        rotate(&mut p.y, &mut p.z, angle);
        let f = 320.0 / (320.0 - p.z);
        let n = self.n as u32;
        let b = salt(n);
        let a = self.t + TAU * b;
        let drift = if part == 4 { 0.055 } else { 0.13 };
        let x = p.x * f + drift * a.cos();
        let y = 23.0 - p.y * f + drift * a.sin();
        let mut light = power
            * if sparkle(n) { 0.32 } else { 1.22 - 0.46 * b }
            * (0.87 + 0.24 * noise_hash(n + 120));
        if n.wrapping_mul(2_654_435_761) % 100 < 14 {
            light *= 0.96 + 0.31 * (2.0 * self.t + TAU * b).sin();
        }
        let r = &mut self.frame[self.n];
        self.n += 1;
        spring_step_1d(&mut r.x, &mut r.vx, x, 40.0);
        spring_step_1d(&mut r.y, &mut r.vy, y, 40.0);
        r.d += 0.28 * (light - r.d);
        r.z += 0.28 * (p.z / 48.0 - r.z);
        // The study fixes each grain's pigment at phase zero.
        if self.t == 0.0 {
            *r = KoiState::simple(r.x, r.y, r.vx, r.vy, r.d, r.z, tone);
        }
    }

    fn ring_light(&self, a: f64) -> f64 {
        0.35 + 0.65 * sat((a + self.yaw).cos() + 0.3)
    }

    fn ring(&mut self, count: usize, r: f64, h: f64, strength: f64, tone: u8) {
        for _ in 0..count {
            let n = self.n as u32;
            let a = TAU * noise_hash(n);
            let height = h + if self.icon == Lantern::Pagoda && h < 10.0 {
                0.8 * gauss(n + 107)
            } else {
                0.24 * noise_hash(n + 107)
            };
            self.add(
                polar(r + 0.6 * gauss(n), height, a),
                strength * self.ring_light(a),
                tone,
                2,
            );
        }
    }

    fn flame(&mut self, count: usize, h: f64, height: f64, radius: f64, intensity: f64) {
        let t = self.t;
        for i in 0..count {
            let j = i as f64;
            let mut u = (j + 0.5) / count as f64;
            let v = fract(0.45 + j * 0.56984029);
            let a = 2.39996323 * j + 0.08 * t.sin();
            u += 0.032 * (j * 1.71 + t * 3.0).sin() * u * (1.0 - u);
            let w = (TAU * 0.5 * u.powf(0.62)).sin().max(0.0).powf(0.82) * (1.0 - 0.48 * u);
            let r = radius * w * if i % 5 == 0 { 1.0 } else { v.powf(0.68) };
            let mut p = polar(r, h + height * u * (1.0 + (self.flicker - 1.0) * 0.39), a);
            p.x += radius * (0.31 * (5.0 * u + 1.0).sin() + 0.25) * u
                + sq(u) * (3.5 * (3.0 * t - 4.0 * u).sin() + 1.1 * (7.0 * t - 3.0 * u).sin());
            p.z += 2.0 * u * (4.0 * t - u).sin();
            let core = (-sq((u - 0.31) / 0.36) - sq(r / (radius * 0.60))).exp();
            let d = (0.24 + 1.53 * core) * (0.38 + 0.62 * w) * self.flicker;
            let tone = u8::from(core > 0.4) + u8::from(core > 0.17);
            self.add(p, intensity * d, tone, 0);
        }
    }

    fn orb(&mut self) {
        self.flame(208, 19.0, 25.0, 10.2, 1.35);
        // The hoops cast thin shadows across one continuous silk surface.
        for i in 0..960 {
            let n = self.n as u32;
            let mut h = 59.4 * ((i as f64 + 0.5) / 960.0 - 0.5) + 0.55 * lantern_jitter(n + 91);
            h -= 0.46 * (TAU * h / 6.6).sin();
            let a = 3.52 * (fract(i as f64 * 0.618033989) - 0.5) + 0.039 * lantern_jitter(n + 67);
            let r = 29.0 * (1.0 - sq(h / 32.8)).sqrt() + 0.38 * (TAU * h / 6.6).cos();
            let p = polar(r, 35.0 + h, a);
            let front = (a + self.yaw).cos();
            let rim = (-sq(front / 0.14)).exp();
            let warm = (-sq((h + 5.0) / 18.0) - sq((p.x + self.yaw * p.z) / 18.0)).exp();
            let mut d = (0.071 + 0.13 * sat(front) + 1.05 * warm * self.flicker)
                * (0.76 + 0.25 * lantern_jitter(n + 22))
                + 0.23 * rim;
            d *= 1.0 - 0.5 * (-sq((fract(h / 6.6) - 0.5) / 0.08)).exp();
            self.add(p, d * ease((front + 0.28) / 0.28), u8::from(warm > 0.50), 1);
        }
        self.ring(60, 13.0, 65.0, 0.53, 1);
        self.ring(40, 10.8, 68.0, 0.31, 0);
        for i in 0..28 {
            let a = TAU * 0.5 * i as f64 / 27.0;
            let p = V::new(7.2 * a.cos(), 68.0 + 7.4 * a.sin(), 1.9 * a.cos());
            self.add(p, 0.26 + 0.17 * (a * 3.0).sin(), 1, 2);
        }
        self.ring(58, 18.5, 4.3, 0.42, 1);
        self.ring(34, 16.0, 0.8, 0.31, 0);
        for i in 0..4 {
            let a = self.t + i as f64 * 2.4;
            let side = if i % 2 == 0 { -1.0 } else { 1.0 };
            let p = V::new(
                side * (16.0 + i as f64 * 5.0) + 3.0 * a.sin(),
                70.0 - sq(i as f64) * 1.8 + 5.0 * a.cos(),
                6.0 * a.sin(),
            );
            self.add(p, 0.66 + 0.49 * (a * 2.0).sin(), 2, 2);
        }
    }

    fn pagoda(&mut self) {
        self.flame(204, 13.0, 28.0, 7.3, 1.46);
        for j in -1..=1 {
            let a = j as f64 * TAU / 6.0;
            for i in 0..200 {
                let n = self.n as u32;
                let u = (i as f64 + 0.5 + 0.98 * (noise_hash(n) - 0.5)) / 200.0;
                let mut v = fract(i as f64 * 0.618033989 + 0.67 + 0.235 * noise_hash(n + 72));
                if i % 5 < 2 {
                    v = (if i % 5 == 0 { 0.93 } else { 0.07 }) + 0.054 * (noise_hash(n + 29) - 0.5);
                }
                let r = 18.0 + 11.0 * u - 1.6 * (0.5 * TAU * u).sin();
                let s = 0.095 + 0.81 * v;
                let h = 10.0 + 36.0 * u;
                let mut p = between(polar(r, h, a - TAU / 12.0), polar(r, h, a + TAU / 12.0), s);
                p.y += 1.6 * sq(2.0 * s - 1.0);
                let core = (-sq((p.x + self.yaw * p.z) / 13.0) - sq((p.y - 22.0) / 18.0)).exp();
                let line = (-sq((v - 0.5) / 0.23)).exp();
                let d = (0.088
                    + 0.105 * line
                    + 0.45 * core * self.flicker
                    + 0.38 * (2.0 * v - 1.0).abs().powi(4))
                    * (0.28 + 0.72 * (0.5 * TAU * u).sin());
                self.add(
                    p,
                    d * ease((p.z - self.yaw * p.x) / 9.0),
                    u8::from(core > 0.46),
                    1,
                );
            }
        }
        // Each roof panel dips between the swept corners.
        for j in -1..=1 {
            let a = j as f64 * TAU / 6.0;
            for i in 0..112 {
                let k = i as f64;
                let (u, v, strength) = match i {
                    0..50 => (1.0, (k + 0.5) / 50.0, 0.055),
                    50..82 => {
                        let edge = match j {
                            -1 => 0.0,
                            0 => (i % 2) as f64,
                            _ => 1.0,
                        };
                        ((k - 49.5) / 32.0, edge, if j == 0 { 0.55 } else { 0.28 })
                    }
                    _ => (fract(k * 0.416712), fract(k * 0.61803), 0.21),
                };
                let r = 3.0 + 37.0 * u;
                let h = 66.0 - 17.0 * (1.0 - sq(1.0 - u)) + 5.0 * u.powi(4) * sq(2.0 * v - 1.0);
                let p = between(polar(r, h, a - TAU / 12.0), polar(r, h, a + TAU / 12.0), v);
                let mut d = strength * (0.47 + 0.6 * u);
                if i >= 50 {
                    d *= 1.0 - 0.93 * ease((u - 0.42) / 0.33);
                }
                self.add(
                    p,
                    d * (0.53 + 0.47 * ease((p.z - self.yaw * p.x + 4.0) / 9.0)),
                    u8::from(i < 50),
                    2,
                );
            }
        }
        self.ring(32, 5.0, 67.0, 0.6, 1);
        for i in 0..28 {
            let u = (i as f64 + 0.5) / 28.0;
            self.add(
                polar(
                    2.5 * (0.5 * TAU * u.powf(0.67)).sin(),
                    68.0 + 8.0 * u,
                    i as f64 * 2.4,
                ),
                0.67,
                1,
                2,
            );
        }
        self.ring(76, 25.0, 6.0, 0.54, 1);
        self.ring(72, 24.0, 2.0, 0.42, 0);
        self.ring(44, 18.0, 8.0, 0.35, 0);
    }

    fn water(&mut self) {
        let t = self.t;
        let icon = self.icon as u8 as f64;
        for j in 0..2 {
            let u = fract(t / TAU + j as f64 * 0.5 + 0.20 + 0.054 * icon);
            let age = (u / 0.9).min(1.0);
            let radius = 32.0 + 25.0 * (age - ease((u - 0.9) / 0.1));
            for _ in 0..104 {
                let n = self.n as u32;
                let a = TAU * noise_hash(n) + 0.05 * (t + 0.5 * j as f64).sin();
                let r = radius
                    + 0.6 * gauss(n)
                    + 0.56 * (4.0 * a - 2.0 * t).sin()
                    + 0.41 * (7.0 * a + t).sin();
                let p = polar(r, 0.12 * (5.0 * a - 2.0 * t).sin(), a);
                let glint = sq(0.5 + 0.5 * (5.0 * a - 2.0 * t + (2.0 * a).sin()).cos());
                let light = (0.032 + 0.185 * glint)
                    * self.ring_light(a)
                    * (0.3 + 0.7 * a.sin().abs())
                    * ease(u / 0.16)
                    * ease((0.9 - u) / 0.24);
                self.add(
                    p,
                    light * ease((p.x.abs() - 15.0) / 20.0 + 0.6 * a.cos()),
                    1,
                    3,
                );
            }
        }
        for j in 0..8 {
            let q = j as f64 * 0.83 - 2.0 * t + icon * 1.26;
            let u = j as f64 / 7.0;
            let count = 38 - 4 * j;
            let mut w = (18.0 - 11.0 * u) * (1.0 + 0.26 * (q * 2.0).cos());
            w *= 0.4 + 0.6 * noise_hash(j + 481);
            for i in 0..count {
                let v = 2.0 * (i as f64 + 0.5) / count as f64 - 1.0;
                let x = v * w + self.sway + 3.0 * q.sin() + 1.2 * (2.0 * q + v).sin();
                let z = 30.0
                    + 9.2 * j as f64
                    + 2.0 * (q + v).sin()
                    + 0.8 * (v * 5.0 + q).cos()
                    + 3.5 * lantern_jitter(i + 40 * j);
                let d = (0.13 + 0.62 * sq((q + v * 2.0).cos()))
                    * sq(1.0 - u).powf(1.5)
                    * (1.0 - 0.95 * v * v);
                self.add(
                    V::new(x, 0.19 * (6.0 * v + q).sin(), z),
                    d,
                    u8::from(v.abs() < 0.35),
                    4,
                );
            }
        }
    }
}
