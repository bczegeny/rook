//! Shared math, locked koi_idle_v2 sculpture, and output types for the Koi Pond theme.
//! Faithfully mirrors the locked C++ design studies using f64 internal math where precision matters.

pub const COUNT: usize = 1792;
pub const AURA: usize = 112;
pub const TAU: f64 = 6.283_185_307_179_586;
pub const DT: f64 = 1.0 / 60.0;

#[inline]
pub fn sat(t: f64) -> f64 {
    t.clamp(0.0, 1.0)
}

#[inline]
pub fn ease(t: f64) -> f64 {
    let t = sat(t);
    t * t * (3.0 - 2.0 * t)
}

#[inline]
pub fn ramp(t: f64, a: f64, b: f64) -> f64 {
    let t = sat((t - a) / (b - a));
    t * t * t * (10.0 + t * (-15.0 + t * 6.0))
}

#[inline]
pub fn mix(a: f64, b: f64, t: f64) -> f64 {
    a + (b - a) * t
}

#[inline]
pub fn sq(v: f64) -> f64 {
    v * v
}

#[inline]
pub fn fract(x: f64) -> f64 {
    x - x.floor()
}

#[inline]
pub fn noise_hash(mut i: u32) -> f64 {
    i = (i ^ (i >> 16)).wrapping_mul(0x7feb_352d);
    i = (i ^ (i >> 15)).wrapping_mul(0x846c_a68b);
    (i ^ (i >> 16)) as f64 * 2.328_306_436_538_696_3e-10
}

#[inline]
pub fn salt(i: u32) -> f64 {
    ((i.wrapping_mul(1_597_334_677)) >> 24) as f64 / 255.0
}

#[inline]
pub fn sparkle(i: u32) -> bool {
    (i.wrapping_mul(2_654_435_761)) % 100 < 12
}

#[inline]
pub fn small_grain(i: u32) -> bool {
    (i.wrapping_mul(2_654_435_761)) % 100 >= 14 && ((i.wrapping_mul(1_597_334_677)) >> 24) < 95
}

#[inline]
pub fn bell(x: f64, w: f64) -> f64 {
    (-sq(x / w)).exp()
}

#[derive(Clone, Copy, Default, Debug)]
pub struct V {
    pub x: f64,
    pub y: f64,
    pub z: f64,
}

impl V {
    #[inline]
    pub const fn new(x: f64, y: f64, z: f64) -> Self {
        Self { x, y, z }
    }
    #[inline]
    pub fn add(self, b: Self) -> Self {
        Self::new(self.x + b.x, self.y + b.y, self.z + b.z)
    }
    #[inline]
    pub fn sub(self, b: Self) -> Self {
        Self::new(self.x - b.x, self.y - b.y, self.z - b.z)
    }
    #[inline]
    pub fn scale(self, t: f64) -> Self {
        Self::new(self.x * t, self.y * t, self.z * t)
    }
    #[inline]
    pub fn len3(self) -> f64 {
        (self.x * self.x + self.y * self.y + self.z * self.z).sqrt()
    }
    #[inline]
    pub fn len2(self) -> f64 {
        self.x.hypot(self.y)
    }
    #[allow(dead_code)]
    #[inline]
    pub fn unit3(self) -> Self {
        self.scale(1.0 / self.len3().max(1e-10))
    }
    #[inline]
    pub fn unit2(self) -> Self {
        let l = self.len2().max(1e-3);
        Self::new(self.x / l, self.y / l, 0.0)
    }
    #[allow(dead_code)]
    #[inline]
    pub fn cross(self, b: Self) -> Self {
        Self::new(
            self.y * b.z - self.z * b.y,
            self.z * b.x - self.x * b.z,
            self.x * b.y - self.y * b.x,
        )
    }
}

#[inline]
pub fn between(a: V, b: V, u: f64) -> V {
    a.scale(1.0 - u).add(b.scale(u))
}

#[inline]
pub fn bez(a: V, b: V, c: V, d: V, t: f64) -> V {
    let u = 1.0 - t;
    a.scale(u * u * u)
        .add(b.scale(3.0 * u * u * t))
        .add(c.scale(3.0 * u * t * t))
        .add(d.scale(t * t * t))
}

#[inline]
pub fn rotate(x: &mut f64, y: &mut f64, a: f64) {
    let (s, c) = a.sin_cos();
    let nx = *x * c - *y * s;
    *y = *x * s + *y * c;
    *x = nx;
}

#[inline]
pub fn turn_xy(mut p: V, a: f64) -> V {
    rotate(&mut p.x, &mut p.y, a);
    p
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
#[repr(u8)]
pub enum Part {
    Body = 0,
    Arch = 1,
    Eye = 2,
    Lip = 3,
    Barbel = 4,
    Tail = 5,
    Dorsal = 6,
    Fan = 7,
    Pelvic = 8,
    Aura = 9,
}

#[derive(Clone, Copy, Debug)]
pub struct Grain {
    pub p: V,
    pub part: Part,
    pub power: f64,
    pub u: f64,
    pub v: f64,
    pub tone: u8,
}

impl Default for Grain {
    fn default() -> Self {
        Self {
            p: V::default(),
            part: Part::Body,
            power: 0.0,
            u: 0.0,
            v: 0.0,
            tone: 1,
        }
    }
}

/// Per-particle shader mode stored in Particle.a2.z when koi_pond is active.
/// Values >= 8.0 indicate forced sparkle for agent koi / bubble slots (slot >= COUNT).
pub const MODE_DEFAULT: f32 = 0.0;
pub const MODE_RAINDROP: f32 = 1.0;
pub const MODE_EMBER_DROP: f32 = 2.0;
pub const MODE_HANDOFF_HERO: f32 = 3.0;
pub const MODE_AGENT_KOI: f32 = 4.0;
pub const FLAG_AGENT_SPARK: f32 = 8.0;

/// Full per-particle state produced by each Koi Pond study module.
#[derive(Clone, Copy, Default, Debug)]
pub struct KoiState {
    pub x: f64,
    pub y: f64,
    pub vx: f64,
    pub vy: f64,
    pub d: f64,
    pub z: f64,
    pub tone: u8,
    /// Radius multiplier (1.0 = default study grain size).
    pub rad_scale: f32,
    /// Positive: stone sheen (0..1). Negative: -crest_weight (vx/vy hold crest tangent).
    pub stone_or_crest: f32,
    /// Shader mode (MODE_* + optional FLAG_AGENT_SPARK).
    pub mode: f32,
    /// Error whirlpool shadow darkening (0..1).
    pub shade: f32,
    /// Optional family hue (0 = gold, 1 = codex, 2 = antigravity, 3 = claude) + weight (0..0.999).
    pub family_tone: f32,
    /// Override salt value if >= 0.0 (used by agent koi to preserve source grain sizes).
    pub salt_override: f32,
}

impl KoiState {
    #[inline]
    pub fn simple(x: f64, y: f64, vx: f64, vy: f64, d: f64, z: f64, tone: u8) -> Self {
        Self {
            x,
            y,
            vx,
            vy,
            d,
            z,
            tone,
            rad_scale: 1.0,
            stone_or_crest: 0.0,
            mode: MODE_DEFAULT,
            shade: 0.0,
            family_tone: -1.0,
            salt_override: -1.0,
        }
    }

    /// Pack into GPU Particle layout: [a0 (xy, d, z), a1 (vx, vy, rad_scale, salt_b), a2 (stone/crest, tone, mode, shade)].
    #[inline]
    pub fn to_gpu_row(&self, slot: u32, offset_x: f32, offset_y: f32) -> [f32; 12] {
        let b = if self.salt_override >= 0.0 {
            self.salt_override
        } else {
            salt(slot) as f32
        };
        let tone_val = if self.family_tone >= 0.0 {
            self.family_tone
        } else {
            self.tone as f32
        };
        let rad = if self.rad_scale > 0.0 {
            self.rad_scale
        } else {
            1.0
        };
        [
            self.x as f32 + offset_x,
            self.y as f32 + offset_y,
            self.d.max(0.0) as f32,
            self.z.clamp(-1.5, 1.5) as f32,
            self.vx as f32,
            self.vy as f32,
            rad,
            b,
            self.stone_or_crest,
            tone_val,
            self.mode,
            self.shade,
        ]
    }
}

/// Exact analytical damped spring step matching koi_idle_v2.cpp, koi_listen.cpp, koi_speaking.cpp.
#[inline]
pub fn spring_step_1d(p: &mut f64, v: &mut f64, dest: f64, w: f64) {
    let decay = (-0.8 * w / 60.0).exp();
    let (s, c) = (0.6 * w / 60.0).sin_cos();
    let k = s / (0.6 * w);
    let off = *p - dest;
    *p = dest + decay * (c * off + k * (*v + 0.8 * w * off));
    *v = decay * (c * *v - k * w * (0.8 * *v + w * off));
}

pub struct BaseSculpture {
    pub fish: [Grain; COUNT],
    pub wake_source: [usize; AURA],
}

#[inline]
pub fn koi_radius(t: f64) -> f64 {
    12.9 * (1.0 - (1.0 - t).powf(5.0)).max(0.0).sqrt() * (1.0 - 0.82 * ease((t - 0.27) / 0.76))
}

#[inline]
pub fn koi_spine(t: f64) -> f64 {
    0.2 - 2.3 * (TAU * t * 0.61).sin() + 0.93 * (t * 7.0).sin()
}

pub fn base_sculpture() -> &'static BaseSculpture {
    use std::sync::OnceLock;
    static SCULPT: OnceLock<BaseSculpture> = OnceLock::new();
    SCULPT.get_or_init(build_base_sculpture)
}

fn build_base_sculpture() -> BaseSculpture {
    let mut fish = [Grain::default(); COUNT];
    let mut n = 0usize;
    fn push(
        fish: &mut [Grain; COUNT],
        n: &mut usize,
        p: V,
        part: Part,
        power: f64,
        u: f64,
        v: f64,
        tone: u8,
    ) {
        const GAIN: [f64; 10] = [0.68, 0.52, 0.75, 0.72, 0.79, 0.72, 0.71, 0.65, 0.75, 0.54];
        assert!(*n < COUNT);
        let mult = if part == Part::Eye && (u - 1.0).abs() < 1e-12 {
            1.0
        } else {
            GAIN[part as usize]
        };
        fish[*n] = Grain {
            p,
            part,
            power: power * mult,
            u,
            v,
            tone,
        };
        *n += 1;
    }

    // Body: 748 grains.
    let mut j: u32 = 0;
    while n < 748 {
        let t = fract(0.313 + j as f64 * 0.754_877_666_25);
        let a = TAU * fract(0.658 + j as f64 * 0.569_840_291);
        let r = koi_radius(t);
        if noise_hash(j + 994) > 0.24 + 0.76 * r / 16.4 {
            j += 1;
            continue;
        }
        let x = -52.0 + 76.0 * t;
        let h = a.sin();
        let y = koi_spine(t) + h * r * if h > 0.0 { 0.88 } else { 1.0 };
        let z = a.cos() * r * 0.72;
        if sq(x + 40.0) + sq(y + 3.6) < sq(5.6)
            || (x < -44.0 && (y - (4.8 - 0.065 * sq(x + 49.0))).abs() < 1.2)
        {
            j += 1;
            continue;
        }
        let stripe = (t * 23.0 + 1.7 * h).sin() + 0.55 * (h * 6.0 - t * 12.0).sin();
        let light = (0.79 - 0.31 * h + 0.25 * stripe) * (0.57 + 0.95 * noise_hash(j + 243));
        let tone = if stripe > 0.15 || h < -0.7 {
            2
        } else if h > 0.18 {
            0
        } else {
            1
        };
        push(&mut fish, &mut n, V::new(x, y, z), Part::Body, light, t, h, tone);
        j += 1;
    }

    // Arch: 132 grains.
    for i in 0..132u32 {
        let t = ((i as f64 + 0.4) / 132.0).powf(1.27);
        let side = if i % 3 == 0 { 1.0 } else { -1.0 };
        let a = (noise_hash(i + 283) - 0.5) * 0.59;
        let r = koi_radius(t);
        push(
            &mut fish,
            &mut n,
            V::new(-52.0 + 76.0 * t, koi_spine(t) + side * r * a.cos(), r * 0.72 * a.sin()),
            Part::Arch,
            if side < 0.0 { 1.1 } else { 0.69 },
            t,
            side,
            if side < 0.0 { 2 } else { 1 },
        );
    }

    // Eyes, lips, barbels.
    for s in [1.0_f64, -1.0_f64] {
        for i in 0..22 {
            let a = TAU * i as f64 / 22.0;
            let x = -40.0 + 4.15 * a.cos();
            let y = -3.6 + 4.05 * a.sin();
            let t = (x + 52.0) / 76.0;
            let z = 0.72 * (sq(koi_radius(t)) - sq(y - koi_spine(t))).max(0.0).sqrt();
            push(
                &mut fish,
                &mut n,
                V::new(x, y, s * (z + 0.65)),
                Part::Eye,
                0.77 + 0.34 * a.sin(),
                0.0,
                s,
                2,
            );
        }
        push(
            &mut fish,
            &mut n,
            V::new(-41.15, -4.60, s * 11.6),
            Part::Eye,
            4.1,
            1.0,
            s,
            2,
        );
        for i in 0..12 {
            let u = i as f64 / 11.0;
            push(
                &mut fish,
                &mut n,
                bez(
                    V::new(-52.0, 3.0, 0.0),
                    V::new(-51.0, 5.0, 3.0 * s),
                    V::new(-48.0, 7.0, 7.0 * s),
                    V::new(-44.0, 3.2, 9.0 * s),
                    u,
                ),
                Part::Lip,
                0.88,
                u,
                s,
                1,
            );
        }
        for i in 0..18 {
            let u = i as f64 / 17.0;
            let p = if s > 0.0 {
                bez(
                    V::new(-51.0, 4.0, 3.0),
                    V::new(-60.0, 7.0, 6.0),
                    V::new(-58.0, 13.0, 9.0),
                    V::new(-50.0, 15.0, 10.0),
                    u,
                )
            } else {
                bez(
                    V::new(-51.0, 4.0, -3.0),
                    V::new(-56.0, 6.0, -5.0),
                    V::new(-55.0, 10.0, -7.0),
                    V::new(-52.0, 11.0, -8.0),
                    u,
                )
            };
            push(
                &mut fish,
                &mut n,
                p,
                Part::Barbel,
                (0.77 - 0.36 * u) * if s > 0.0 { 1.0 } else { 0.62 },
                u,
                s,
                2,
            );
        }
    }

    // Veil helper for Tail, Dorsal, Fan, Pelvic.
    #[allow(clippy::too_many_arguments)]
    fn veil(
        fish: &mut [Grain; COUNT],
        n: &mut usize,
        count: usize,
        part: Part,
        root: V,
        b: V,
        c: V,
        d: V,
        e: V,
        f: V,
        g: V,
        g_gain: f64,
        s: f64,
    ) {
        let exp_u = match part {
            Part::Tail => 0.72,
            Part::Fan => 1.08,
            _ => 0.87,
        };
        for j in 0..count {
            let u = ((j as f64 + 0.5) / count as f64).powf(exp_u);
            let mut v = fract(0.24 + j as f64 * 0.618_033_988_75);
            if j % 5 == 0 {
                v = 0.015;
            }
            if j % 7 == 1 {
                v = 0.975;
            }
            let web = part == Part::Tail && j % 5 == 3 && u > 0.5;
            if web {
                v = 1.0 + 0.44 * noise_hash(j as u32 + 517);
            }
            let mut p = between(bez(root, b, c, d, u), bez(root, e, f, g, u), v);
            let fold = (3.0 * TAU * v.min(1.0) + 0.8 * u).sin();
            p.z += (u * TAU * 0.46).sin() * (2.0 * fold + 1.8);
            if !web {
                p.x += u * u * (1.6 * fold - 2.0 * (TAU * v * 0.5).sin());
            }
            p.z *= s;
            if part == Part::Tail {
                let sgn = if d.y < 0.0 { 1.0 } else { -1.0 };
                p.y += u * u * sgn * 1.6 * (TAU * u * 0.8).sin();
                p.x += u * u * (1.4 - 1.8 * v.min(1.0));
            }
            let k = if web {
                0.36 + 0.2 * noise_hash(j as u32 + 31)
            } else {
                (if v < 0.04 || v > 0.95 {
                    1.35
                } else {
                    0.67 + 0.33 * fold
                }) * (0.7 + 0.65 * noise_hash(j as u32 + 76))
            };
            let tone = if web {
                1
            } else if v < 0.12 || u > 0.68 {
                2
            } else {
                1
            };
            push(fish, n, p, part, g_gain * k, u, v, tone);
        }
    }

    veil(
        &mut fish,
        &mut n,
        192,
        Part::Tail,
        V::new(18.0, 0.0, 0.0),
        V::new(30.0, -5.0, 0.0),
        V::new(42.0, -24.0, -5.0),
        V::new(61.0, -24.0, -6.0),
        V::new(31.0, 0.0, 0.0),
        V::new(43.0, -6.0, 3.0),
        V::new(55.0, -8.0, 2.0),
        1.05,
        1.0,
    );
    veil(
        &mut fish,
        &mut n,
        162,
        Part::Tail,
        V::new(19.0, 1.0, 0.0),
        V::new(31.0, 6.0, 1.0),
        V::new(42.0, 23.0, 5.0),
        V::new(59.0, 20.0, 6.0),
        V::new(32.0, 2.0, 0.0),
        V::new(43.0, 6.0, -2.0),
        V::new(54.0, 7.0, -1.0),
        0.92,
        1.0,
    );
    veil(
        &mut fish,
        &mut n,
        108,
        Part::Dorsal,
        V::new(-26.0, -12.0, 0.0),
        V::new(-14.0, -31.0, 1.0),
        V::new(-6.0, -20.0, 4.0),
        V::new(9.0, -17.0, 2.0),
        V::new(-19.0, -11.5, 1.0),
        V::new(2.0, -10.0, 0.0),
        V::new(17.0, -5.0, 0.0),
        0.89,
        1.0,
    );
    for s in [1.0_f64, -1.0_f64] {
        veil(
            &mut fish,
            &mut n,
            92,
            Part::Fan,
            V::new(-28.0, 5.0, 9.0),
            V::new(-29.0, 12.0, 15.0),
            V::new(-20.0, 20.0, 18.0),
            V::new(-8.0, 19.0, 17.0),
            V::new(-24.0, 5.0, 12.0),
            V::new(-10.0, 9.0, 14.0),
            V::new(-8.0, 13.0, 14.0),
            1.08,
            s,
        );
        veil(
            &mut fish,
            &mut n,
            24,
            Part::Pelvic,
            V::new(0.0, 5.0, 4.0),
            V::new(3.0, 10.0, 7.0),
            V::new(7.0, 14.0, 8.0),
            V::new(13.0, 14.0, 7.0),
            V::new(3.0, 7.0, 5.0),
            V::new(9.0, 8.0, 7.0),
            V::new(11.0, 9.0, 6.0),
            0.83,
            s,
        );
    }
    assert_eq!(n, COUNT - AURA);

    // Swap small steady grains into eye rims, barbels, and outer fin tips.
    let mut donor = 0usize;
    for i in 880..n {
        let g = fish[i];
        if (g.part == Part::Eye || g.part == Part::Barbel || g.u > 0.91) && !small_grain(i as u32) {
            while !small_grain(donor as u32) {
                donor += 1;
            }
            fish.swap(i, donor);
            donor += 1;
        }
    }

    // Aura (112 grains) + wakeSource slots.
    let mut wake_source = [0usize; AURA];
    for i in 0..AURA {
        let mut seed = i as u32 + 64;
        let fin = if i % 4 != 0 { Part::Tail } else { Part::Fan };
        let k = loop {
            let idx = (noise_hash(seed) * (COUNT - AURA) as f64) as usize;
            seed += AURA as u32;
            if idx < COUNT - AURA && fish[idx].part == fin && fish[idx].u >= 0.64 {
                break idx;
            }
        };
        wake_source[i] = k;
        let t = 0.025 + 0.67 * fract(i as f64 * 0.618_034);
        let a = TAU * fract(i as f64 * 0.414_213_56);
        let r = koi_radius(t) + 1.5 + 3.5 * noise_hash(498 + i as u32);
        push(
            &mut fish,
            &mut n,
            V::new(-52.0 + 76.0 * t, koi_spine(t) + a.sin() * r, a.cos() * r * 0.77),
            Part::Aura,
            0.21 + 0.29 * noise_hash(i as u32 + 94),
            t,
            a,
            2,
        );
    }
    assert_eq!(n, COUNT);

    BaseSculpture { fish, wake_source }
}
