//! Poised listening koi with centered voice-reactive pond ripples, transcribing orbit,
//! swim-to-center dive finale, and L3 banked pond current for active tool work.
use super::common::*;
use super::idle::{depth_cell, freeze, front_depth};
use std::sync::OnceLock;

pub const L1_BODY_COUNT: usize = 1240;
const L3_BODY_COUNT: usize = 1120;
const DIVE_TICKS: u8 = 44;
const SPIRAL_N: usize = 256;
const RING_COUNTS: [usize; 4] = [72, 116, 160, 204]; // sum = 552 = COUNT - L1_BODY_COUNT
const RING_RADII: [f64; 4] = [21.0, 33.0, 46.0, 59.0];
const POND_TILT: f64 = 0.36;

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

#[derive(Clone, Copy)]
struct RingGrain {
    ring: usize,
    angle: f64,
    jitter: f64,
    seed: f64,
}

struct L1Model {
    slot: [usize; COUNT],
    keep: [bool; COUNT],
    rings: [RingGrain; COUNT - L1_BODY_COUNT],
}

fn build_ring_grains() -> [RingGrain; COUNT - L1_BODY_COUNT] {
    let mut out = [RingGrain {
        ring: 0,
        angle: 0.0,
        jitter: 0.0,
        seed: 0.0,
    }; COUNT - L1_BODY_COUNT];
    let mut k = 0;
    for (ring, &count) in RING_COUNTS.iter().enumerate() {
        for j in 0..count {
            let angle = TAU * fract(j as f64 * 0.618_033_988_75 + ring as f64 * 0.13);
            let v = noise_hash((k + L1_BODY_COUNT) as u32 + 17) * 2.0 - 1.0;
            let seed = noise_hash((k + L1_BODY_COUNT) as u32 + 972);
            out[k] = RingGrain {
                ring,
                angle,
                jitter: v * v * v * 2.8,
                seed,
            };
            k += 1;
        }
    }
    debug_assert_eq!(k, COUNT - L1_BODY_COUNT);
    out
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
        let rings = build_ring_grains();
        // Match shed outer scales to ring angles by horizontal side so Rest <-> Listen stays compact.
        let mut scales: Vec<_> = (0..COUNT).filter(|&i| !keep[i]).collect();
        let mut ring_idx: Vec<_> = (0..COUNT - L1_BODY_COUNT).collect();
        debug_assert_eq!(scales.len(), ring_idx.len());
        scales.sort_by(|&a, &b| fish[a].p.x.total_cmp(&fish[b].p.x));
        ring_idx.sort_by(|&a, &b| rings[a].angle.cos().total_cmp(&rings[b].angle.cos()));
        for (k, i) in ring_idx.into_iter().zip(scales) {
            slot[L1_BODY_COUNT + k] = i;
        }
        L1Model { slot, keep, rings }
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

/// Inward spiral curve for the signature Transcribing -> Swim-to-Center Dive finale.
/// Coordinates are in the horizontal pond plane (x_h, z_h):
/// at a = 0 -> (0, +r) moving left (-1, 0), spiraling into (0, 0) and plunging downward (-z_depth).
#[derive(Clone)]
struct Spiral {
    lengths: [f64; SPIRAL_N + 1],
    radius: f64,
}

impl Spiral {
    fn new(radius: f64) -> Self {
        let mut lengths = [0.0; SPIRAL_N + 1];
        let mut prev = Self::point_raw(radius, 0.0);
        for j in 1..=SPIRAL_N {
            let next = Self::point_raw(radius, j as f64 / SPIRAL_N as f64);
            lengths[j] = lengths[j - 1] + (next.x - prev.x).hypot(next.z - prev.z);
            prev = next;
        }
        Self { lengths, radius }
    }

    #[inline]
    fn point_raw(radius: f64, q: f64) -> V {
        let r = radius * (1.0 - q * q.sqrt());
        let a = 2.24 * q;
        V::new(-r * a.sin(), 0.0, r * a.cos())
    }

    fn total_len(&self) -> f64 {
        self.lengths[SPIRAL_N]
    }

    /// Returns `(pos_pond_3d, forward_dir_xz_unit, plunge_depth)`.
    fn at(&self, s: f64) -> (V, (f64, f64), f64) {
        if s <= 0.0 {
            let a = s / self.radius;
            let (sa, ca) = a.sin_cos();
            return (V::new(-self.radius * sa, 0.0, self.radius * ca), (-ca, -sa), 0.0);
        }
        let total = self.lengths[SPIRAL_N];
        if s >= total {
            let d = s - total;
            let plunge = (d * 1.38).min(115.0);
            let r = -6.0 * (d / 10.0).tanh();
            let (sa, ca) = 2.24_f64.sin_cos();
            // Dive head-first straight down into the pond center (+y down in screen space, -z deep).
            return (V::new(-r * sa, plunge * 0.52, r * ca - plunge * 0.25), (-ca, -sa), plunge);
        }
        let j = self.lengths.partition_point(|&l| l < s).clamp(1, SPIRAL_N);
        let span = (self.lengths[j] - self.lengths[j - 1]).max(1e-12);
        let q = ((j - 1) as f64 + (s - self.lengths[j - 1]) / span) / SPIRAL_N as f64;
        let p = Self::point_raw(self.radius, q);
        let q2 = (q + 0.002).min(1.0);
        let p2 = Self::point_raw(self.radius, q2);
        let dx = p2.x - p.x;
        let dz = p2.z - p.z;
        let l = dx.hypot(dz).max(1e-6);
        (p, (dx / l, dz / l), 0.0)
    }
}

struct DiveContext {
    tick: u8,
    base_angle: f64,
    radius: f64,
    speed: f64,
    hold_start: f64,
    base_phase: f64,
    spiral: Spiral,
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
    /// Calm, poised, attentive listening posture with minimal vertical bobbing.
    fn poised(f: f64) -> Self {
        Self {
            f,
            w: 3.0 * f + 0.16 * (2.0 * f).sin(),
            bank: -0.10 + 0.04 * (f - 0.6).sin(),
            yaw: -0.17 + 0.045 * (f + 0.55).sin(),
            pitch: 0.03 + 0.035 * (f + 0.65).cos(),
            center: V::new(-0.8 + 1.2 * f.sin(), 1.6 * (f + 0.32).sin(), 2.2 * f.cos()),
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
        p.z += r * 8.4 * beat.sin() + 0.65 * (self.w + 0.6).sin() * sat((-x - 14.0) / 38.0);
        p.y += r * 4.2 * (beat + 0.73).sin() + 0.24 * beat.sin();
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
            p.z += (0.052 * x - self.w).sin() * ease((x + 39.0) / 70.0) * 3.8;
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
                        * (0.105 * (beat - 0.7).sin() + 0.06 * (2.0 * self.f - u).sin());
                    p.z += u * u * 4.4 * (beat - 1.2 * u).sin();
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
            state[if current { j } else { source }] =
                KoiState::simple(pos.x, pos.y, 0.0, 0.0, d, pos.z, tone);
        }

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

/// Project one anatomical koi grain onto the circling Transcribing orbit or inward Spiral Dive.
/// Keeps dorsal_up.y < -0.72 throughout every frame of circling and diving.
#[allow(clippy::too_many_arguments)]
fn orbit_or_dive_pos(
    g: Grain,
    f: f64,
    w: f64,
    orbit_angle: f64,
    orbit_radius: f64,
    dive_sec: f64,
    travel: f64,
    spiral: Option<&Spiral>,
) -> (V, f64, f64) {
    let mut p = g.p;
    let x = p.x;
    let beat = w - 0.085 * x;
    let dive_calm = 1.0 - 0.45 * ramp(dive_sec, 0.06, 0.34);
    match g.part {
        Part::Tail => {
            p.y += (p.y - 1.0) * g.u * 0.10 * (beat - 0.7).sin();
            p.z += g.u * g.u * 3.6 * (beat - 1.1 * g.u).sin() * dive_calm;
        }
        Part::Fan | Part::Pelvic => {
            let side = if p.z > 0.0 { 1.0 } else { -1.0 };
            let e = w - 0.85 * g.u + side * 0.45;
            p.y += g.u * 2.0 * e.sin() * dive_calm;
            p.x += g.u * 2.2 * e.cos() * dive_calm;
            p.z += side * g.u * 2.8 * e.cos() * dive_calm;
        }
        Part::Dorsal => {
            p.y += (p.y + 11.0) * 0.10 * beat.sin();
            p.z += 1.8 * g.u * (beat - 0.6).sin() * dive_calm;
        }
        Part::Barbel => {
            let a = w - 2.0 * g.u + g.v;
            p.y += g.u * 1.0 * a.sin();
            p.x += g.u * 0.7 * a.cos();
        }
        _ => {}
    }
    let scale = 0.74;
    let s_body = (p.x + 52.0) * scale;
    let (mut center, (fx, fz), plunge) = if let Some(sp) = spiral {
        let (mut c, (tx, tz), pl) = sp.at(travel - s_body);
        // Rotate spiral frame by the koi's starting orbit angle.
        let (sa, ca) = orbit_angle.sin_cos();
        let rx = c.x * ca - c.z * sa;
        let rz = c.x * sa + c.z * ca;
        c.x = rx;
        c.z = rz;
        let rfx = tx * ca - tz * sa;
        let rfz = tx * sa + tz * ca;
        (c, (rfx, rfz), pl)
    } else {
        let a = orbit_angle - s_body / orbit_radius;
        let (sa, ca) = a.sin_cos();
        (
            V::new(-orbit_radius * sa, 0.0, orbit_radius * ca),
            (-ca, -sa),
            0.0,
        )
    };

    // Lateral swim sway along local flank normal (fz, 0, -fx).
    let rear = sq(sat((x + 24.0) / 84.0));
    let sway = (0.4 + 5.8 * rear) * beat.sin() * dive_calm;
    let narrow = (1.0 - 0.52 * ease(plunge / 44.0)) * (1.0 - 0.25 * ramp(dive_sec, 0.10, 0.45));
    let local_y = p.y * scale * narrow;
    let local_z = (p.z * scale + sway) * narrow;

    // Right/flank vector in pond horizontal plane: at F = (-1, 0, 0), flank +z points to (0, 0, +1).
    let (rx, rz) = (fz, -fx);
    center.x += local_z * rx;
    center.y += local_y + 1.2 * (2.0 * f - 0.05 * x).sin() * (1.0 - ease(plunge / 24.0));
    center.z += local_z * rz;

    // Gentle pond-plane tilt toward viewer so the circle reads in 3D while staying strictly upright.
    rotate(&mut center.y, &mut center.z, POND_TILT);
    let lens = 460.0 / (460.0 - center.z);
    let screen = V::new(center.x * lens, center.y * lens, center.z);
    let depth_fade = (-plunge * 0.058).exp();
    // Facing factor for eye visibility along camera +z.
    let eye_face = rz;
    (screen, depth_fade, eye_face)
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
    orbit_turns: f64,
    hold_ticks: u8,
    levels: [f64; 64],
    tick: usize,
    frames: Option<Frames>,
    dive: Option<DiveContext>,
}

impl ListenState {
    pub fn new() -> Self {
        Self {
            turns: 0.0,
            orbit_turns: 0.0,
            hold_ticks: 0,
            levels: [0.0; 64],
            tick: 0,
            frames: None,
            dive: None,
        }
    }

    pub fn reset(&mut self) {
        *self = Self::new();
    }

    /// Launch the signature swim-to-center spiral dive directly from the koi's live pose.
    pub fn start_dive(&mut self) {
        if self.dive.is_some() || self.frames.is_none() {
            return;
        }
        let hold = ease(self.hold_ticks as f64 / 30.0);
        let radius = mix(24.0, 26.5, hold);
        let base_angle = if hold > 0.05 {
            TAU * self.orbit_turns
        } else {
            0.0
        };
        let speed = mix(radius * TAU / 3.4, radius * TAU / 2.0, hold);
        self.dive = Some(DiveContext {
            tick: 0,
            base_angle,
            radius,
            speed,
            hold_start: hold,
            base_phase: TAU * self.turns,
            spiral: Spiral::new(radius),
        });
    }

    pub fn cancel_dive(&mut self) {
        self.dive = None;
    }

    pub fn step_dive(&mut self, reduced_motion: bool, state: &mut [KoiState; COUNT]) -> bool {
        if reduced_motion {
            self.still(state);
            return true;
        }
        if self.dive.is_none() {
            return true;
        }
        self.advance(0.0, state);
        let done = if let Some(ctx) = &mut self.dive {
            ctx.tick += 1;
            ctx.tick >= DIVE_TICKS
        } else {
            true
        };
        if done {
            self.dive = None;
            self.hold_ticks = 0;
            self.orbit_turns = 0.0;
        }
        done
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
        self.dive = None;
        if self.frames.is_none() {
            self.render(state);
            self.frames = Some(Frames::new(state));
        }
        let prev_hold = self.hold_ticks;
        self.hold_ticks = if transcribing {
            (self.hold_ticks + 1).min(30)
        } else {
            self.hold_ticks.saturating_sub(1)
        };
        if prev_hold == 0 && self.hold_ticks > 0 {
            // Start circling from angle 0 (front of pond facing left) so entry matches poised koi.
            self.orbit_turns = 0.0;
        }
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
        // Fast attack and snappy release keep every spoken syllable distinct on the centered rings.
        let time = if level > prev { 0.022 } else { 0.065 };
        self.tick = (self.tick + 1) % 1920;
        self.levels[self.tick % 64] = mix(prev, level, 1.0 - (-DT / time).exp());
        let hold = ease(self.hold_ticks as f64 / 30.0);
        self.turns = fract(self.turns + DT / 6.0);
        if hold > 0.0 && self.dive.is_none() {
            self.orbit_turns = fract(self.orbit_turns + DT * mix(1.0 / 3.8, 1.0 / 2.1, hold));
        }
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

    fn render(&mut self, state: &mut [KoiState; COUNT]) {
        let model = l1_model();
        let body = &model.slot[..L1_BODY_COUNT];
        let fish = &base_sculpture().fish;
        let f = TAU * self.turns;
        let hold = ease(self.hold_ticks as f64 / 30.0);

        // Compute poised listening koi pose first (100% calm upright posture).
        let scene = Scene::poised(f);
        scene.koi(body, |x| self.swell_at(0.005 * (x + 55.0).max(0.0)), state);
        // Center the acoustic ripples directly on the live koi's actual center of mass.
        let (mut bx, mut by, mut bn) = (0.0, 0.0, 0.0);
        for &source in body {
            let r = state[source];
            if r.d > 0.02 {
                bx += r.x;
                by += r.y;
                bn += 1.0;
            }
        }
        let poised_center = if bn > 0.0 {
            V::new(bx / bn, by / bn, 0.0)
        } else {
            scene.swim(V::new(-4.0, -1.0, 0.0))
        };

        // Blend smoothly into circling Transcribing orbit (hold > 0) or inward Spiral Dive (dive.is_some()).
        let dive_sec = self.dive.as_ref().map_or(-1.0, |ctx| ctx.tick as f64 / 60.0);
        let orbit_blend = if let Some(ctx) = &self.dive {
            ctx.hold_start.max(ease(dive_sec / 0.16))
        } else {
            hold
        };
        let mut tail_screen = V::default();
        if orbit_blend > 0.001 {
            let (angle, radius, travel, w, spiral) = if let Some(ctx) = &self.dive {
                let fast = (ctx.spiral.total_len() - ctx.speed * 0.085) / 0.36;
                let anticipation = 1.6 * ramp(dive_sec, 0.0, 0.075) * ramp(dive_sec, 0.17, 0.075);
                let tr = ctx.speed * dive_sec
                    + (fast - ctx.speed) * integral(dive_sec, 0.17)
                    - anticipation
                    + (205.0 - fast) * integral(dive_sec - 0.42, 0.14);
                let w = ctx.base_phase * 3.0 + 6.0 * integral(dive_sec, 0.18);
                (ctx.base_angle, ctx.radius, tr, w, Some(&ctx.spiral))
            } else {
                let r = mix(32.0, 25.5, hold);
                let a = TAU * self.orbit_turns;
                let w = 3.0 * f + TAU * self.orbit_turns * 3.0;
                (a, r, 0.0, w, None)
            };

            let (t_pos, _, _) = orbit_or_dive_pos(
                Grain {
                    p: V::new(45.0, 0.0, 0.0),
                    part: Part::Tail,
                    ..Grain::default()
                },
                f,
                w,
                angle,
                radius,
                dive_sec.max(0.0),
                travel,
                spiral,
            );
            tail_screen = t_pos;

            for &source in body {
                let g = fish[source];
                let (opos, depth_fade, eye_face) = orbit_or_dive_pos(
                    g,
                    f,
                    w,
                    angle,
                    radius,
                    dive_sec.max(0.0),
                    travel,
                    spiral,
                );
                let dst = &mut state[source];
                dst.x = mix(dst.x, opos.x, orbit_blend);
                dst.y = mix(dst.y, opos.y, orbit_blend);
                dst.z = mix(dst.z, (opos.z / 120.0).clamp(-1.0, 0.18), orbit_blend);
                if g.part == Part::Eye {
                    let vis = ease((g.v * eye_face + 0.30) / 0.55);
                    dst.d = mix(dst.d, dst.d * (0.25 + 0.75 * vis), orbit_blend);
                }
                if dive_sec >= 0.0 {
                    dst.d *= depth_fade * (1.0 - 0.20 * ramp(dive_sec, 0.08, 0.35));
                }
            }
        }

        // Centered, voice-reactive golden acoustic pond ripples around the koi.
        let gap = FinGap::new(body, state);
        let ring_center = between(poised_center, V::default(), orbit_blend);
        let dive_age = dive_sec - 0.38;
        let dive_calm = if dive_sec >= 0.0 {
            ramp(dive_age, 0.02, 0.42)
        } else {
            0.0
        };

        for (k, rg) in model.rings.iter().enumerate() {
            let i = model.slot[L1_BODY_COUNT + k];
            let ring = rg.ring;
            let base = RING_RADII[ring];
            let a = rg.angle
                + 0.12 * (f + 0.45 * rg.seed).sin()
                + 0.04 * (4.0 * rg.angle - 2.0 * f + ring as f64).sin();
            let dr = rg.jitter
                + 0.55 * (3.0 * a + 2.0 * f - ring as f64).sin()
                + 0.45 * (5.0 * a - f + ring as f64).sin();
            let dist = base + dr;

            // Live voice wave travels outward from the koi across all 4 centered rings!
            let pulse = self.swell_at(dist / 84.0);
            let lift = self.swell_at(dist / 84.0 + 0.075);
            let reach = (20.0 / (dist + 10.0)).sqrt();
            let idle_ripple =
                0.75 * (2.0 * f - 0.12 * base).sin() + 0.40 * (3.0 * f + ring as f64).cos();
            let mut r = dist
                + idle_ripple
                + reach * (4.2 * pulse + 7.2 * lift)
                + 3.4 * pulse
                - hold * (ring as f64 * 1.4 + 1.8);
            let crest = 0.52
                + 0.31 * (3.0 * a + ring as f64 - 2.0 * f).cos()
                + 0.17 * (7.0 * a - 3.0 * f + ring as f64).sin();

            // Quiet calm baseline during silence; unmistakable bright golden wave when Matt speaks.
            let mut light = (0.085 + 0.11 * crest) * (0.65 + 0.35 * rg.seed);
            light += pulse * (1.35 + 0.85 * crest) * reach.sqrt() * (-0.06 * sq(dr)).exp();
            light += 0.35 * lift * reach.sqrt();

            let mut z = -14.0 + 0.42 * r * a.sin() + 5.5 * pulse;

            // Transcribing wake glow along the water behind the circling koi's tail.
            if hold > 0.01 && dive_sec < 0.0 {
                let rx = ring_center.x + r * a.cos();
                let ry = ring_center.y + 0.64 * r * a.sin();
                let d_tail = (rx - tail_screen.x).hypot(ry - tail_screen.y);
                let wake = (-d_tail / 16.0).exp() * hold;
                light += 0.55 * wake;
                z += 4.0 * wake;
            }

            // Signature Dive splash flash at center (ring 0) + expanding splash ripple (rings 1..3).
            if dive_sec >= 0.0 {
                light *= 1.0 - 0.72 * dive_calm;
                if ring == 0 {
                    let draw = ramp(dive_sec, 0.14, 0.36);
                    let spread = 1.0 - (-dive_age.max(0.0) * 4.5).exp();
                    let flash = ramp(dive_age, -0.03, 0.07)
                        * (-(dive_age - 0.075).max(0.0) * 3.1).exp();
                    r = mix(
                        r,
                        3.2 + 16.5 * spread + dr * (0.34 + 0.32 * spread),
                        draw,
                    );
                    z += flash * 14.0;
                    light = light * (1.0 - draw)
                        + (0.05 + 0.34 * (1.0 - spread) + flash * (2.2 + crest)) * draw;
                } else {
                    let wave = ramp(dive_age, 0.01, 0.18) * bell(dive_age - 0.011 * base, 0.13);
                    r += wave * 4.2;
                    light += wave * 0.52;
                    if ring == 1 {
                        light *= 1.0 - 0.65 * ramp(dive_age, 0.0, 0.28);
                    }
                }
            }

            let pos = V::new(
                ring_center.x + r * a.cos(),
                ring_center.y + 0.64 * r * a.sin() + 1.0 * pulse * (3.0 * a - 2.0 * f).sin(),
                z,
            );
            if sparkle(i as u32) {
                light *= 0.45;
            }
            if light > 0.0 {
                let clear = 0.22 + 0.78 * gap.clearance(pos, state);
                // Let the center dive splash shine cleanly right where the koi submerged.
                let splash_bypass = if ring == 0 && dive_sec >= 0.0 {
                    ramp(dive_age, 0.0, 0.18)
                } else {
                    0.0
                };
                light *= mix(clear, 1.0, splash_bypass);
            }
            let tone = if ring == 0 || k % 4 == 0 { 2 } else { 1 };
            state[i] = KoiState::simple(pos.x, pos.y, 0.0, 0.0, light, pos.z / 48.0, tone);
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
