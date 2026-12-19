//! Option B Moonlit Caustic Field listening koi with voice-reactive refracted water veins,
//! end-of-listening caustic swirl around the fish into the downward transcribing dive,
//! and L3 banked pond current for active tool work.
use super::common::*;
use super::idle::{depth_cell, freeze, front_depth};
use std::sync::OnceLock;

pub const L1_BODY_COUNT: usize = 1280;
const CAUSTIC_COUNT: usize = COUNT - L1_BODY_COUNT;
const L3_BODY_COUNT: usize = 1120;
const CURRENT_N: usize = 600;
const CURRENT_ROLL: f64 = -0.145;
const CURRENT_EXIT_PINCH: f64 = 0.58;
const CURRENT_EXIT_END: f64 = 0.66;
const CURRENT_EXIT_TICKS: u32 = 40;
const TRANSCRIBE_RATE: f64 = 1.45;
const TRANSCRIBE_HOLD_DT: f64 = 1.15;
const TRANSCRIBE_CAP_DT: f64 = 1.38;
const DIVE_RATE: f64 = 2.65;
const DIVE_END_DT: f64 = 2.48;
const DIVE_MAX_DT: f64 = 3.85;

fn rand1(i: usize) -> f64 {
    noise_hash(i as u32 + 11041)
}

fn jitter(i: usize) -> f64 {
    rand1(i) - 0.5
}

fn eye_angle(p: V) -> f64 {
    (p.y + 3.6).atan2(p.x + 40.0)
}

fn sample_l1() -> [usize; L1_BODY_COUNT] {
    use Part::*;
    let fish = &base_sculpture().fish;
    let mut slots = [0; L1_BODY_COUNT];
    let mut n = 0;
    for (part, count) in [
        (Body, 560),
        (Arch, 100),
        (Eye, 38),
        (Lip, 18),
        (Barbel, 30),
        (Tail, 268),
        (Dorsal, 88),
        (Fan, 142),
        (Pelvic, 36),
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
    debug_assert_eq!(n, L1_BODY_COUNT);
    let mut donor = 1;
    for j in 0..L1_BODY_COUNT {
        let g = fish[slots[j]];
        if matches!(g.part, Eye | Barbel) || (matches!(g.part, Tail | Fan) && g.u > 0.92) {
            while sparkle(donor) || salt(donor) > 0.39 {
                donor += 1;
            }
            slots.swap(j, donor as usize);
            donor += 1;
        }
    }
    slots
}

// Carry the original sculpture indices through both the sampling and the donor swaps.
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

/// Best-candidate disk scatter from Designer's Option B (Moonlit Caustic Field) study.
/// Avoids both regular lattices and tight clumps across the 612 caustic water grains.
fn build_caustic_disk() -> [V; CAUSTIC_COUNT] {
    let mut disk = [V::default(); CAUSTIC_COUNT];
    for j in 0..CAUSTIC_COUNT {
        let mut best = -1.0_f64;
        for m in 0..24 {
            let seed = 30000 + 24 * j + m;
            let a = TAU * rand1(seed);
            let r = 62.0 * rand1(seed + 20000).sqrt();
            let p = V::new(r * a.cos(), 0.0, r * a.sin());
            let mut d = 1e6_f64;
            for b in 0..j {
                d = d.min(sq(p.x - disk[b].x) + sq(p.z - disk[b].z));
            }
            if d > best {
                best = d;
                disk[j] = p;
            }
        }
    }
    disk
}

#[derive(Clone, Copy)]
struct Station {
    p: V,
    yaw: f64,
    pitch: f64,
}

/// Arc-length parameterized inward spiral and downward dive path (`Current(1)` in Option B).
struct CausticPath {
    lens: [f64; CURRENT_N + 1],
    start: f64,
    sweep: f64,
    radius: f64,
}

impl CausticPath {
    fn new() -> Self {
        let start = -1.16;
        let sweep = 4.88;
        let radius = 42.0;
        let mut path = Self {
            lens: [0.0; CURRENT_N + 1],
            start,
            sweep,
            radius,
        };
        for j in 1..=CURRENT_N {
            let a = path.at(j as f64 / CURRENT_N as f64).p;
            let b = path.at((j - 1) as f64 / CURRENT_N as f64).p;
            path.lens[j] = path.lens[j - 1] + (a.x - b.x).hypot(a.z - b.z);
        }
        path
    }

    #[inline]
    fn at(&self, u: f64) -> Station {
        let a = self.start + self.sweep * u;
        let r = self.radius * (1.0 - u * u);
        Station {
            p: V::new(-r * a.cos(), 0.0, -r * a.sin()),
            yaw: a + TAU * 0.25 + (2.0 * u).atan2(self.sweep * (1.0 - u * u)),
            pitch: 0.0,
        }
    }

    #[inline]
    fn total_len(&self) -> f64 {
        self.lens[CURRENT_N]
    }

    fn station(&self, s: f64) -> Station {
        if s <= 0.0 {
            let b = self.at(0.0);
            let h = b.yaw;
            let p = b.p.add(V::new(-h.cos(), 0.0, -h.sin()).scale(s));
            return Station { p, yaw: h, pitch: 0.0 };
        }
        let total = self.lens[CURRENT_N];
        if s >= total {
            let b = self.at(1.0);
            let d = s - total;
            let a = (d / 23.0).min(1.1);
            let trail = (d - 23.0 * 1.1).max(0.0);
            let run = 23.0 * a.sin() + 7.0 * (trail * a.cos() / 7.0).tanh();
            let depth = 23.0 * (1.0 - a.cos()) + trail * a.sin();
            return Station {
                p: V::new(-run * b.yaw.cos(), depth, -run * b.yaw.sin()),
                yaw: b.yaw,
                pitch: a,
            };
        }
        let j = self.lens.partition_point(|&l| l < s).clamp(1, CURRENT_N);
        let span = (self.lens[j] - self.lens[j - 1]).max(1e-12);
        let u = ((j - 1) as f64 + (s - self.lens[j - 1]) / span) / CURRENT_N as f64;
        self.at(u)
    }
}

struct L1Model {
    slot: [usize; COUNT],
    keep: [bool; COUNT],
    disk: [V; CAUSTIC_COUNT],
    path: CausticPath,
}

fn l1_model() -> &'static L1Model {
    static MODEL: OnceLock<L1Model> = OnceLock::new();
    MODEL.get_or_init(|| {
        let fish = &base_sculpture().fish;
        let mut slot = [0; COUNT];
        let mut keep = [false; COUNT];
        slot[..L1_BODY_COUNT].copy_from_slice(&sample_l1());
        for &i in &slot[..L1_BODY_COUNT] {
            debug_assert!(!keep[i]);
            keep[i] = true;
        }
        let disk = build_caustic_disk();
        // Match shed outer scales to caustic disk positions by horizontal side so Rest <-> Listen glides cleanly.
        let mut scales: Vec<_> = (0..COUNT).filter(|&i| !keep[i]).collect();
        let mut disk_idx: Vec<_> = (0..CAUSTIC_COUNT).collect();
        debug_assert_eq!(scales.len(), disk_idx.len());
        scales.sort_by(|&a, &b| fish[a].p.x.total_cmp(&fish[b].p.x));
        disk_idx.sort_by(|&a, &b| disk[a].x.total_cmp(&disk[b].x));
        for (k, i) in disk_idx.into_iter().zip(scales) {
            slot[L1_BODY_COUNT + k] = i;
        }
        L1Model {
            slot,
            keep,
            disk,
            path: CausticPath::new(),
        }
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

fn integral(t: f64, duration: f64) -> f64 {
    let u = sat(t / duration);
    duration * u * u * u * (1.0 - 0.5 * u) + (t - duration).max(0.0)
}

/// Option B (Moonlit Caustic Field) koi pose and swim-to-dive kinematics.
struct CausticScene<'a> {
    path: &'a CausticPath,
    t: f64,
    exit_dt: f64,
    f: f64,
    w: f64,
    scale: f64,
    tilt: f64,
    turn: f64,
    travel: f64,
    bank: f64,
    camera: V,
    origin: V,
    shade: [V; 22],
}

impl<'a> CausticScene<'a> {
    fn new(path: &'a CausticPath, t: f64, exit_dt: f64) -> Self {
        let f = t * 1.35;
        let turn = ease(exit_dt / 0.62);
        // Keep full idle Rookfish size and lush side-3/4 silhouette while listening,
        // smoothly gliding into the Option B dive scale and bank only as the swirl/dive begins.
        let scale = mix(1.0, 0.82, turn);
        let tilt = mix(0.16, 0.52, turn);
        let cruise = path.total_len() / 1.29;
        let travel = cruise * integral(exit_dt, 0.62)
            + (111.0 - cruise) * integral(exit_dt - 1.60, 0.38);
        let w = 2.6 * t + 0.32 * f.sin() + 0.061 * travel;
        let bank = 0.05 + 0.062 * f.sin() + 0.075 * turn * (0.047 * travel).sin();
        let mid = path.station(travel - 54.0 * scale).p;
        let camera = mid.scale(1.0 - ramp(travel, 3.0, 86.0));
        let mut scene = Self {
            path,
            t,
            exit_dt,
            f,
            w,
            scale,
            tilt,
            turn,
            travel,
            bank,
            camera,
            origin: V::default(),
            shade: [V::default(); 22],
        };
        for i in 0..22 {
            scene.shade[i] = scene.swim(V::new(-51.0 + i as f64 * 5.0, 0.0, 0.0));
        }
        scene.origin = scene.swim(V::new(-2.0, 0.0, 0.0));
        scene
    }

    #[inline]
    fn station(&self, x: f64) -> Station {
        self.path.station(self.travel - (x + 52.0) * self.scale)
    }

    #[inline]
    fn axis(&self, mut p: V, x: f64) -> V {
        let b = self.station(x);
        rotate(&mut p.y, &mut p.z, self.bank);
        rotate(&mut p.x, &mut p.y, -b.pitch);
        rotate(&mut p.x, &mut p.z, b.yaw);
        rotate(&mut p.y, &mut p.z, -self.tilt);
        p
    }

    #[inline]
    fn swim(&self, mut p: V) -> V {
        let x = p.x;
        let r = sq(sat((x + 24.0) / 84.0));
        let beat = self.w - 0.072 * x;
        let b = self.station(x);
        p.z += r * (7.0 + 3.0 * self.turn) * beat.sin()
            + 0.62 * (self.w + 0.6).sin() * sat((-x - 14.0) / 38.0);
        p.y += r * (2.4 + 1.6 * self.turn) * (beat + 0.73).sin() + 0.18 * beat.sin();
        p.x = 0.0;
        let mut center = b.p.add(self.camera.scale(-1.0));
        rotate(&mut center.y, &mut center.z, -self.tilt);
        let pos = center.add(self.axis(p.scale(self.scale), x));
        let lens = 660.0 / (660.0 - pos.z);
        V::new(pos.x * lens, pos.y * lens, pos.z)
    }

    fn render(
        &self,
        model: &L1Model,
        level_at: impl Fn(f64) -> f64,
        state: &mut [KoiState; COUNT],
    ) {
        use Part::*;
        let fish = &base_sculpture().fish;
        let body = &model.slot[..L1_BODY_COUNT];

        // 1. Koi body (1,360 grains, full idle Rookfish silhouette with subtle alert ripple,
        // smooth fin tuck and submersion fade into the exact Option B swirl-to-dive).
        let alert = 1.0 - self.turn;
        let facing = self.axis(V::new(0.0, 0.0, 1.0), -40.0).z;
        let head = self.station(-40.0);
        let pitch = head.pitch;
        let mut eyes = [V::default(); 2];
        let mut eye_scale = [1.0_f64; 2];
        let mut eye_light = [0.0_f64; 2];
        for side in [-1.0_f64, 1.0_f64] {
            let j = usize::from(side > 0.0);
            eyes[j] = self.swim(V::new(-40.0, -4.3, side * (7.3 - 2.5 * ease(pitch))));
            eye_scale[j] = self.scale * 660.0 / (660.0 - eyes[j].z) * pitch.cos().max(0.0).sqrt();
            eye_light[j] = ease((side * facing + 0.22 - 0.45 * pitch) / 0.56);
        }

        let mut depth_grid = [-100.0_f64; 4096];
        for &source in body {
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
                    rotate(&mut p.y, &mut p.z, u * (0.19 * beat.sin() + 0.22 * self.turn));
                }
                Fan | Pelvic => {
                    let side = if p.z > 0.0 { 1.0 } else { -1.0 };
                    let e = self.w - 0.85 * u + side * 0.45;
                    p.y += u * 2.6 * e.sin();
                    p.x += u * 3.1 * e.cos();
                    p.z += side * u * 4.0 * e.cos();
                    let tuck = 0.72 * self.turn;
                    let (wall, root) = if part == Fan {
                        (8.5, -28.0)
                    } else {
                        (4.5, 0.0)
                    };
                    p.z = side * (wall + (side * p.z - wall).max(0.0) * (1.0 - 0.8 * tuck));
                    p.y = 5.0 + (p.y - 5.0) * (1.0 - 0.45 * tuck);
                    p.x += 7.0 * u * tuck - root;
                    p.y -= 5.0;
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
            let voice_body = level_at(0.0028 * (x + 55.0).max(0.0));
            if alert > 0.0 && !matches!(part, Eye | Lip) {
                let ripple_phase = 0.14 * x - 7.2 * self.t;
                let ripple_amp = alert * (0.26 + 0.90 * voice_body);
                p.z += 0.75 * ripple_amp * ripple_phase.sin();
                p.y += 0.35 * ripple_amp * (ripple_phase + 0.8).sin();
            }
            let mut pos = self.swim(p);
            let front = self.axis(V::new(0.0, p.y, p.z), x).z;
            let mut d = power * (0.41 + 0.85 * ease((front + 7.0) / 14.0));
            if part == Fan {
                d *= 1.08 - 0.32 * u * self.turn;
            } else if part == Tail {
                d = power * (0.59 + 0.5 * u);
            }
            if alert > 0.0 && !matches!(part, Eye) {
                let sheen = sq(0.5 + 0.5 * (0.12 * x - 6.6 * self.t).cos());
                d *= 1.0 + alert * (0.14 + 0.38 * voice_body) * sheen;
            }
            if matches!(part, Dorsal | Arch) {
                d *= 1.0 + 0.34 * voice_body;
            }
            d *= if sparkle(source as u32) {
                0.59
            } else {
                1.13 - 0.25 * salt(source as u32)
            };
            if part == Eye {
                let side_idx = usize::from(v > 0.0);
                let c = eyes[side_idx];
                let a = eye_angle(p);
                let slant = 0.55 + 0.45 * facing.abs();
                pos = if u == 1.0 {
                    c.add(V::new(-0.73, -0.87, 2.0).scale(eye_scale[side_idx]))
                } else {
                    c.add(
                        V::new(4.45 * slant * a.cos(), 4.14 * a.sin(), 0.0)
                            .scale(eye_scale[side_idx]),
                    )
                };
                d = (if u == 1.0 { 5.4 } else { 0.29 }) * eye_light[side_idx];
            }
            let sub_depth = match part {
                Eye => head.p.y,
                Barbel => self.station(-48.0).p.y,
                _ => self.station(x).p.y,
            };
            d *= (-sub_depth * 0.067).exp()
                * ramp(sub_depth, 37.0, 20.0)
                * ramp(self.exit_dt, 2.77, 2.48);
            let sy = 52.0 * (pos.y / 52.0).tanh();
            let cell = depth_cell(pos.x, sy);
            depth_grid[cell] = depth_grid[cell].max(pos.z);
            state[source] = KoiState::simple(pos.x, sy, 0.0, 0.0, d, pos.z, tone);
        }

        // 2. Moonlit Caustic Field + end-of-listening swirl around the fish + dive entry crest (612 grains).
        let follow = ramp(self.exit_dt, 0.74, -0.08);
        let whisper_env = ramp(self.exit_dt, 0.40, -0.10);
        let eddy = ramp(self.exit_dt, 0.0, 0.45) * ramp(self.exit_dt, 0.94, 0.45);
        let curl = ramp(self.exit_dt, 0.0, 2.04);
        let gather = ramp(self.exit_dt, 1.71, 2.44);
        let age = self.exit_dt - 2.59;
        let spread = 1.0 - (-(age.max(0.0)) * 1.96).exp();

        for j in 0..CAUSTIC_COUNT {
            let slot_idx = model.slot[L1_BODY_COUNT + j];
            let p = model.disk[j];
            let a_rand = TAU * rand1(j + 1700);
            let seed = rand1(j + 2700);
            let h = jitter(j + 700) + jitter(j + 3700);
            let lace = (3.0 * a_rand + self.f).sin()
                + 0.6 * (6.0 * a_rand - 1.3 * self.f).sin()
                + 0.28 * (13.0 * a_rand + 0.8 * self.f).sin();
            let whisper = 0.008 * sq((4.0 * a_rand + self.f).sin()) * seed * whisper_env;

            let mut x = p.x;
            let mut z = p.z;
            let a1 = 0.16 * x + 0.8 * (0.13 * z + self.f).sin() + self.f * 0.54;
            let a2 = 0.14 * z + (0.13 * x - self.f * 0.72).sin() - self.f * 0.6;
            let vein = a1.sin() + a2.cos() + 0.44 * (a1 + a2 + 0.7).sin();
            let focus = (-sq(vein / 0.40)).exp();
            let refraction = 2.7 * (vein * 1.7).tanh();
            x -= refraction * (a1.cos() + 0.44 * (a1 + a2 + 0.7).cos());
            z -= refraction * (-a2.sin() + 0.44 * (a1 + a2 + 0.7).cos());
            let mut a = z.atan2(x);
            let mut r = x.hypot(z);

            let lag = (0.0029 * (r - 14.0) - 0.028 * vein).max(0.0);
            let wave = level_at(lag);
            // Organic caustic swell + exact Option B end-of-listening swirl around the fish.
            a += curl * (2.25 - 0.03 * r);
            r = (r + 1.25 * (a1 - a2).sin() + 3.2 * wave * (0.35 + 0.65 * focus))
                * (1.0 - 0.62 * curl);
            let thread = (0.5 + 0.5 * (3.0 * a + 0.19 * r - 6.0 * self.t).cos()).powi(3);
            let y = -wave * (1.4 + 3.4 * focus) + 1.4 * a2.sin();
            // Quiet moonlit whisper at rest; bright refracted caustic network on live voice;
            // luminous 3-arm spiral swirl around the koi as Listening ends into the dive.
            let mut d = 1.15
                * (whisper * 0.33
                    + (0.024 + 1.27 * focus)
                        * (0.055 * (1.0 - curl) + wave)
                        * (0.32 + 0.68 * seed)
                    + eddy * (0.032 + 0.34 * thread));

            let cx = self.origin.x * follow * (1.0 - curl);
            let cy = self.origin.y * follow * (1.0 - curl);
            let mut sx = cx + r * a.cos();
            let mut sy = cy + 0.62 * r * a.sin() + y + 1.8 * h;

            // Single delicate surface entry crest ring where the tail submerges.
            let a_disk = p.z.atan2(p.x);
            let rim = 5.0 + 49.0 * spread + (0.64 + 1.5 * spread) * h + lace * (0.35 + spread);
            sx = mix(sx, rim * a_disk.cos(), gather);
            sy = mix(sy, rim * 0.36 * a_disk.sin() + h * 0.59, gather);

            // Keep a crisp dark silhouette around the koi body.
            let mut clearance = 100.0_f64;
            for b in 0..22 {
                let width = if b < 15 {
                    3.0 + self.scale * koi_radius((1.0 + 5.0 * b as f64) / 76.0)
                } else {
                    4.0
                };
                clearance = clearance.min((sx - self.shade[b].x).hypot(sy - self.shade[b].y) - width);
            }
            d *= ease((clearance - 3.0) / 7.0) * (1.0 - gather);
            d += ramp(age, 0.04, 0.24)
                * ramp(age, 1.16, 0.37)
                * (0.022 + 0.115 * sq((2.0 * a_disk + 0.7 * lace + self.f).sin()))
                * (0.4 + 0.6 * seed)
                * (0.72 + 0.28 * a_disk.sin());
            d *= (if sparkle(slot_idx as u32) { 0.35 } else { 1.52 })
                / (1.0 + 1.22 * salt(slot_idx as u32));

            let tone = if (L1_BODY_COUNT + j) % 4 == 1 { 1 } else { 2 };
            state[slot_idx] = KoiState::simple(sx, sy, 0.0, 0.0, d, -26.0, tone);
        }

        // 3. Shared depth occlusion, eye clearance, depth mapping, and micro-shimmer (`pond.cpp:440-463`).
        for (idx, &slot_idx) in model.slot.iter().enumerate() {
            let p = &mut state[slot_idx];
            let is_body = idx < L1_BODY_COUNT;
            let is_eye = is_body && fish[slot_idx].part == Eye;
            if !is_eye {
                let front = front_depth(&depth_grid, depth_cell(p.x, p.y));
                p.d *= 1.0 - 0.85 * ease((front - p.z - 3.0) / 11.0);
                for side_idx in 0..2 {
                    let e = eyes[side_idx];
                    let ey = 52.0 * (e.y / 52.0).tanh();
                    let dist = (e.x - p.x).hypot(ey - p.y) / eye_scale[side_idx].max(1e-3);
                    p.d *= 1.0 - eye_light[side_idx] * ease((5.45 - dist) / 1.4);
                }
            }
            p.z = (p.z / 146.0 - 0.37).min(0.12);
            if is_body {
                let sub = self.station(fish[slot_idx].p.x).p.y;
                p.z -= 0.86 * ease(sub / 22.0);
            }
            let a = TAU * salt(slot_idx as u32) + self.f;
            p.x += 0.14 * a.cos();
            p.y += 0.14 * a.sin();
            let h = (slot_idx as u32).wrapping_mul(2_654_435_761);
            p.d *= if h % 100 < 14 {
                let freq = if h & 256 != 0 { 2.0 } else { 1.0 };
                0.9 + 0.52 * (freq * self.f + TAU * salt(slot_idx as u32) * 0.25).sin()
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
            let shutter = 0.42_f64.min(39.0 / vx.hypot(vy).max(1.0));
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

pub struct ListenState {
    t_sec: f64,
    exit_dt: f64,
    diving: bool,
    levels: [f64; 64],
    tick: usize,
    frames: Option<Frames>,
}

impl ListenState {
    pub fn new() -> Self {
        Self {
            t_sec: 0.0,
            exit_dt: 0.0,
            diving: false,
            levels: [0.0; 64],
            tick: 0,
            frames: None,
        }
    }

    pub fn reset(&mut self) {
        *self = Self::new();
    }

    /// Prepare a fresh poised Listening session when entering from a non-listening mode.
    pub fn enter_listening(&mut self) {
        self.exit_dt = 0.0;
        self.diving = false;
        self.levels = [0.0; 64];
        self.frames = None;
    }

    /// Begin or continue the Option B swirl-to-dive sequence from the live pose.
    pub fn start_dive(&mut self) {
        if self.frames.is_none() {
            return;
        }
        self.diving = true;
    }

    pub fn cancel_dive(&mut self) {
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
        self.exit_dt = (self.exit_dt + DT * DIVE_RATE).min(DIVE_MAX_DT);
        self.advance(0.0, state);
        self.exit_dt >= DIVE_END_DT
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
        self.diving = false;
        if self.frames.is_none() {
            self.render(state);
            self.frames = Some(Frames::new(state));
        }
        if transcribing {
            // Start the swirl around the fish immediately when Listening ends, and gently hold
            // just before the downward plunge if transcription takes longer than 1.15 s.
            if self.exit_dt < TRANSCRIBE_HOLD_DT {
                self.exit_dt = (self.exit_dt + DT * TRANSCRIBE_RATE).min(TRANSCRIBE_HOLD_DT);
            } else {
                self.exit_dt += (TRANSCRIBE_CAP_DT - self.exit_dt) * (1.0 - (-DT * 1.4).exp());
            }
        } else if self.exit_dt > 0.0 {
            self.exit_dt = (self.exit_dt - DT * 2.2).max(0.0);
        }
        self.advance(if transcribing { 0.0 } else { mic_level }, state);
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
        // Fast attack and snappy release keep every spoken syllable crisp on the caustic web.
        let tau = if level > prev { 0.022 } else { 0.065 };
        self.tick = (self.tick + 1) % 1920;
        self.levels[self.tick % 64] = mix(prev, level, 1.0 - (-DT / tau).exp());
        self.t_sec += DT;
        if self.t_sec > 3600.0 {
            self.t_sec -= 3600.0;
        }
        self.render(state);
        if let Some(frames) = &mut self.frames {
            frames.present(state, true);
        }
    }

    fn swell_at(&self, lag_secs: f64) -> f64 {
        let lag = (lag_secs * 60.0).clamp(0.0, 63.0);
        let i = (self.tick + 64 - lag as usize) % 64;
        mix(self.levels[i], self.levels[(i + 63) % 64], fract(lag))
    }

    fn render(&self, state: &mut [KoiState; COUNT]) {
        let model = l1_model();
        let scene = CausticScene::new(&model.path, self.t_sec, self.exit_dt);
        scene.render(model, |lag| self.swell_at(lag), state);
    }
}

// ---- L3 Banked Pond Current (active search/find/open/write/timer/tool work) ----

struct CurrentScene {
    f: f64,
    w: f64,
    bank: f64,
    orbit: f64,
}

impl CurrentScene {
    fn angle(&self, x: f64) -> f64 {
        self.orbit - 0.0205 * x + 0.055 * (0.055 * x + self.f).sin()
    }

    fn axis(&self, mut p: V, x: f64) -> V {
        rotate(&mut p.y, &mut p.z, self.bank);
        let a = self.angle(x);
        let b = (32.0 * a.cos()).atan2(38.0 * a.sin());
        rotate(&mut p.x, &mut p.z, -b);
        view(p)
    }

    fn swim(&self, mut p: V) -> V {
        let x = p.x;
        let r = sq(sat((x + 24.0) / 84.0));
        let beat = self.w - 0.077 * x;
        p.z += r * 8.4 * beat.sin() + 0.65 * (self.w + 0.6).sin() * sat((-x - 14.0) / 38.0);
        p.y += r * 4.2 * (beat + 0.73).sin() + 0.24 * beat.sin();
        let path = |x| {
            let a = self.angle(x);
            view(V::new(
                38.0 * a.cos(),
                3.6 * (2.0 * a + 0.54).sin() + 2.0 * self.f.sin(),
                32.0 * a.sin(),
            ))
        };
        p.x = 0.0;
        let mut pos = path(x).add(self.axis(p.scale(0.8), x));
        if x > 18.0 {
            let bend = ramp(self.orbit, 0.1, 1.09) * ramp(self.orbit, 2.35, 1.54);
            let mut trail = V::new(x - 18.0, p.y, p.z);
            rotate(&mut trail.x, &mut trail.y, 0.44 + 0.045 * beat.sin());
            rotate(&mut trail.x, &mut trail.z, -0.97);
            pos = between(pos, path(18.0).add(trail.scale(0.8)), bend);
        }
        let lens = 520.0 / (520.0 - pos.z);
        V::new(pos.x * lens, pos.y * lens, pos.z)
    }

    fn koi(&self, sources: &[usize], light: impl Fn(f64) -> f64, state: &mut [KoiState]) {
        use Part::*;
        let fish = &base_sculpture().fish;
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
                        * (0.105 * (beat - 0.7).sin() + 0.06 * (2.0 * self.f - u).sin());
                    p.z += u * u * 4.4 * (beat - 1.2 * u).sin();
                    let a = self.angle(x);
                    rotate(
                        &mut p.y,
                        &mut p.z,
                        u * (0.55 * a.sin() + 0.26 * a.cos() + 0.11 * beat.sin()),
                    );
                }
                Fan | Pelvic => {
                    let side = if p.z > 0.0 { 1.0 } else { -1.0 };
                    let e = self.w - 0.85 * u + side * 0.45;
                    p.y += u * 2.4 * e.sin();
                    p.x += u * 2.8 * e.cos();
                    p.z += side * u * 3.6 * e.cos();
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
                    p.y += (p.y + 11.0) * 0.11 * beat.sin();
                    p.z += 2.0 * u * (beat - 0.6).sin();
                }
                Barbel => {
                    let a = self.w - 2.0 * u + v;
                    p.y += u * (1.25 * a.sin() + 0.55 * (self.f - u).cos());
                    p.x += u * 0.85 * a.cos();
                }
                _ => {}
            }
            let mut pos = self.swim(p);
            if matches!(part, Fan | Pelvic) {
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
                d *= 0.85 - 0.42 * u;
            } else if part == Tail {
                d = power * (0.61 + 0.46 * u);
            }
            if matches!(part, Dorsal | Arch) || (part == Body && v < -0.25) {
                d *= 1.0 + light(x) * 0.82;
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
            state[j] = KoiState::simple(pos.x, pos.y, 0.0, 0.0, d, pos.z, tone);
        }

        for j in 0..COUNT {
            let p = &mut state[j];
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

fn current_pulse(f: f64) -> f64 {
    0.28 + 0.16 * (2.0 * f).sin() + 0.10 * (3.0 * f + 0.7).cos()
}

fn current_frame(tick: usize, state: &mut [KoiState]) {
    let f = TAU * tick as f64 / 360.0;
    let orbit = f - 2.14 + 0.105 * (2.0 * f - 0.6).sin() + 0.06 * f.sin();
    let scene = CurrentScene {
        f,
        w: 4.0 * f + 0.28 * (2.0 * f).sin(),
        bank: 0.06 + 0.105 * (2.0 * f - 0.7).sin(),
        orbit,
    };
    let pulse = current_pulse(f);
    for (j, out) in state[L3_BODY_COUNT..].iter_mut().enumerate() {
        let i = j + L3_BODY_COUNT;
        let b = TAU * fract(j as f64 * 0.754_877_666_25 + 0.47);
        let u = fract(j as f64 * 0.618_033_988_75 + 0.19);
        let h = rand1(j + 72) - 0.5;
        let depth = 2.0 * rand1(j + 500);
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
            + 1.25 * (rand1(j + 394) - 0.5);
        let p = view(V::new(r * a.cos(), y, 0.85 * r * a.sin()));
        let lace = sq((2.0 * a + 2.0 * f + depth * 1.1).sin());
        let mut d = 0.60
            * (0.038 + 0.42 * bloom + 0.25 * wave)
            * (0.08 + 1.06 * lace)
            * (0.05 + 0.95 * (0.5 * TAU * sat(age)).sin());
        d *= (if sparkle(i as u32) { 0.32 } else { 1.42 }) / (1.0 + 1.45 * salt(i as u32))
            * (0.5 + rand1(j + 901));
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

#[derive(Default, Clone, Copy)]
struct CurrentExitGrain {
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

pub struct CurrentState {
    tick: usize,
    frames: Option<Frames>,
    exit_grains: Vec<CurrentExitGrain>,
    exit_tick: u32,
    exit_active: bool,
}

impl CurrentState {
    pub fn new() -> Self {
        Self {
            tick: 0,
            frames: None,
            exit_grains: Vec::new(),
            exit_tick: 0,
            exit_active: false,
        }
    }

    pub fn reset(&mut self) {
        *self = Self::new();
    }

    /// Snapshot the exact live Banked Pond Current hero slots so the inward swirl-into-itself
    /// exit continues seamlessly with zero frame-1 pop and strictly forward accelerating spin.
    pub fn start_exit(&mut self, hero: &[KoiState; COUNT], to_perm: &[usize; COUNT]) {
        let fish = &base_sculpture().fish;
        let model = current_model();
        let y_ratio = (32.0 / 38.0) * 0.57_f64.sin();
        if self.exit_grains.len() != COUNT {
            self.exit_grains
                .resize(COUNT, CurrentExitGrain::default());
        }
        for i in 0..COUNT {
            let s = hero[i];
            let src_idx = to_perm[i];
            let aft = if src_idx < L3_BODY_COUNT {
                sat((fish[model[src_idx]].p.x + 52.0) / 114.0)
            } else {
                let j = src_idx - L3_BODY_COUNT;
                0.55 + 0.45 * fract(j as f64 * 0.618_033_988_75 + 0.19)
            };
            let mut ex = s.x;
            let mut ey = s.y;
            rotate(&mut ex, &mut ey, -CURRENT_ROLL);
            ey /= y_ratio;
            let e_r = ex.hypot(ey);
            let e_ang = ey.atan2(ex);
            let seed = fract(src_idx as f64 * 0.754_877_666_25 + 0.426);
            let lane = (src_idx as f64 * 2.399_963).sin() + 0.52 * (src_idx as f64 * 0.718).cos();
            let salt_val = if s.salt_override >= 0.0 {
                s.salt_override
            } else {
                salt(src_idx as u32) as f32
            };
            self.exit_grains[i] = CurrentExitGrain {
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
        self.exit_tick = 0;
        self.exit_active = true;
    }

    pub fn cancel_exit(&mut self) {
        self.exit_active = false;
        self.exit_tick = 0;
    }

    /// Accelerating inward swirl-into-itself collapse for active command/tool work
    /// (L3 Banked Pond Current). Returns `true` once vanished at the center so the next
    /// icon can spawn cleanly out of particles.
    pub fn step_exit(&mut self, reduced_motion: bool, out: &mut [KoiState; COUNT]) -> bool {
        if reduced_motion || !self.exit_active || self.exit_grains.len() != COUNT {
            self.exit_active = false;
            return true;
        }
        self.exit_tick = (self.exit_tick + 1).min(CURRENT_EXIT_TICKS);
        let elapsed = f64::from(self.exit_tick) * DT;
        let speed = TAU / 6.0;
        let boost = 13.0;
        let w_in = CURRENT_EXIT_PINCH - 0.04;
        let a_in = sat((elapsed - 0.04) / w_in);
        let spin_in = speed
            * (elapsed.min(CURRENT_EXIT_PINCH)
                + boost * w_in * (a_in.powi(4) - 0.6 * a_in.powi(5)));
        let spin_post = if elapsed > CURRENT_EXIT_PINCH {
            let dt_post = elapsed - CURRENT_EXIT_PINCH;
            let span_post = (CURRENT_EXIT_END - CURRENT_EXIT_PINCH).max(DT);
            let p = sat(dt_post / span_post);
            speed * (1.0 + boost) * dt_post * (1.0 - 0.45 * p)
        } else {
            0.0
        };
        let spin = spin_in + spin_post;
        let breath = ramp(elapsed, 0.0, 0.09);
        let wind = ramp(elapsed, 0.09, CURRENT_EXIT_PINCH);
        let light_morph = ramp(elapsed, 0.11, 0.40);
        let vanish = ramp(elapsed, CURRENT_EXIT_PINCH - 0.01, CURRENT_EXIT_END);
        let post_pull = if elapsed > CURRENT_EXIT_PINCH {
            ramp(elapsed, CURRENT_EXIT_PINCH, CURRENT_EXIT_END)
        } else {
            0.0
        };
        let flash_env = (-sq((elapsed - CURRENT_EXIT_PINCH) / 0.030)).exp();
        let y_ratio = (32.0 / 38.0) * 0.57_f64.sin();
        let u_base = sat((elapsed - 0.09) / (CURRENT_EXIT_PINCH - 0.09));

        for (i, dst) in out.iter_mut().enumerate() {
            let g = &mut self.exit_grains[i];
            let u = sat(u_base + 0.34 * u_base * (1.0 - u_base) * (0.48 - g.aft));
            let contraction = u * u * (3.0 - 2.0 * u);
            let r0 = g.e_r + 1.4 * breath;
            let gem = 0.45 + 2.1 * g.aft + 0.25 * g.lane.abs();
            let mut radius = mix(r0, gem, contraction);
            if post_pull > 0.0 {
                radius = mix(radius, 0.35 + 0.70 * g.aft, post_pull);
            }
            let ang = g.e_ang + spin + 1.55 * (1.0 - g.aft) * wind;
            let y_scale = mix(y_ratio, 1.0, contraction);
            let roll = mix(CURRENT_ROLL, 0.0, contraction);
            let mut nx = radius * ang.cos();
            let mut ny = radius * ang.sin() * y_scale;
            rotate(&mut nx, &mut ny, roll);
            let nz = mix(g.start_z, -0.28 + 0.14 * g.lane, wind);

            let vx = ((nx - g.prev_x) * 60.0 * mix(0.52, 0.36, wind)).clamp(-130.0, 130.0);
            let vy = ((ny - g.prev_y) * 60.0 * mix(0.52, 0.36, wind)).clamp(-130.0, 130.0);
            g.prev_x = nx;
            g.prev_y = ny;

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
                light += flash_env * 0.28;
            }
            light *= 1.0 - vanish;

            let mut row = KoiState::simple(nx, ny, vx, vy, light, nz, g.tone);
            row.rad_scale = g.rad_scale;
            row.shade = g.shade;
            row.salt_override = g.salt_override;
            *dst = row;
        }

        let done = self.exit_tick >= CURRENT_EXIT_TICKS;
        if done {
            self.exit_active = false;
        }
        done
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
