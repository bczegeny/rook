//! Three drops share the same pond currents and light each other's wave fronts.
use super::common::*;
use super::idle::stretch_gain;

const PERIOD: i32 = 270;
const POOL: u32 = 352;
const PITCH: f64 = 0.306;
const CS: f64 = 0.95203;

struct Impact {
    tick: i32,
    beads: u32,
    waves: u32,
    x: f64,
    y: f64,
    size: f64,
    radius: f64,
    life: f64,
}

const SITES: [Impact; 3] = [
    Impact {
        tick: 21,
        beads: 160,
        waves: 360,
        x: -6.0,
        y: 4.0,
        size: 1.0,
        radius: 46.0,
        life: 2.72,
    },
    Impact {
        tick: 69,
        beads: 144,
        waves: 328,
        x: 18.0,
        y: -5.0,
        size: 0.83,
        radius: 38.0,
        life: 2.36,
    },
    Impact {
        tick: 135,
        beads: 128,
        waves: 320,
        x: -17.0,
        y: 11.0,
        size: 0.69,
        radius: 32.0,
        life: 2.10,
    },
];

impl Impact {
    fn depth(&self) -> f64 {
        self.y / (PITCH + CS * self.y / 320.0)
    }
    fn center(&self) -> f64 {
        self.x * (1.0 - CS * self.depth() / 320.0)
    }
    fn front(&self, t: f64, inner: bool) -> f64 {
        let age = sat((t - if inner { 0.12 } else { 0.0 }) / self.life);
        2.0 + self.radius * (if inner { 0.76 } else { 1.0 }) * (1.0 - (1.0 - age).powf(3.05))
    }
}

fn sheen(x: f64, z: f64, phi: f64) -> f64 {
    let u = 0.11 * x + 0.075 * z + phi + 1.2 * (0.11 * z - phi).sin();
    let v = 0.21 * z - 0.046 * x - phi + 0.95 * (0.14 * x + phi).cos();
    0.65 * sq(0.5 + 0.5 * (v + 0.9 * u.sin()).cos()) + 0.35 * sq(0.5 + 0.5 * (u + v).sin())
}

fn glow(x: f64, z: f64) -> f64 {
    1.0 - 0.96 * ease((x.hypot((z - 5.0) / 0.76) - 4.0) / 54.0)
}

fn project(i: u32, x: f64, z: f64, height: f64, light: f64) -> KoiState {
    let depth = z * CS + height * PITCH;
    let k = 320.0 / (320.0 - depth);
    let gain = (if sparkle(i) { 0.34 } else { 1.22 }) / (1.0 + 1.2 * salt(i));
    KoiState::simple(
        k * x,
        k * (PITCH * z - height * CS),
        0.0,
        0.0,
        light * gain,
        depth / 48.0,
        0,
    )
}

fn drift(x: &mut f64, z: &mut f64, phi: f64, amount: f64) {
    let u = (0.086 * *x + 0.135 * *z + phi).sin();
    let v = (0.148 * *x - 0.061 * *z - phi).cos();
    *x += amount * (2.25 * u - 0.73 * v);
    *z -= amount * (1.43 * u + 1.77 * v);
}

fn surface(i: u32, phi: f64) -> KoiState {
    let ribbon = i / 4;
    let a = ribbon as f64 * 2.3999632 + 0.32 * noise_hash(ribbon + 521);
    let r = 52.0 * ((ribbon as f64 + 0.5) / 88.0).sqrt();
    let along =
        ((i % 4) as f64 - 1.5 + noise_hash(i + 423) - 0.5) * (0.8 + 1.4 * noise_hash(ribbon + 782));
    let mut x = r * a.cos() + along;
    let mut z = 0.76 * r * a.sin() + 5.0 + 1.5 * (noise_hash(i + 21) - 0.5);
    drift(&mut x, &mut z, phi, 1.0);
    let power = (0.016 + 0.155 * sheen(x, z, phi)) * glow(x, z) * (0.28 + noise_hash(i + 18));
    project(i, x, z, 0.32 * (phi + 0.14 * x + 0.1 * z).sin(), power)
}

fn wave(i: u32, j: u32, p: &Impact, t: f64, phi: f64) -> KoiState {
    let main = p.waves * 3 / 5;
    let inner = j >= main;
    let (k, count) = if inner {
        (j - main, p.waves - main)
    } else {
        (j, main)
    };
    let mut a = TAU
        * ((k as f64 + 0.83 * noise_hash(i + 1600)) / count as f64
            + if inner { 0.079 } else { 0.0 });
    a += 0.12 * (2.0 * a).sin();
    let u = t - if inner { 0.12 } else { 0.0 };
    let r = p.front(t, inner);
    let home =
        2.0 + (if inner { 0.64 } else { 0.87 }) * p.radius * fract(k as f64 * 0.618033989 + 0.37);
    let gather = ease((r - home + 6.0) / 6.0) * ease((u + 0.06) / 0.12);
    let release = ease((t - p.life * 0.745) / (p.life * 0.255));
    let lock = gather * (1.0 - release);
    let scatter = noise_hash(i + 67) - 0.5;
    let angle = a
        + 0.045 * (1.0 - lock) * (phi + 2.0 * a).cos()
        + 0.041 * (9.0 * a + phi + 0.09 * r).sin() * lock;
    let bend = (3.0 * a + 0.12 * r - phi).sin() + 0.52 * (7.0 * a - 0.09 * r + phi).sin();
    let flow = 0.5 + 0.5 * (5.0 * a + 1.4 * bend + phi + 0.14 * r).cos();
    let width = 1.1 + 3.1 * (1.0 - flow) + 1.25 * sat(u / p.life);
    let ridge = 0.73 * bend + width * scatter - 2.3 * sq(noise_hash(i + 112)) * (1.0 - flow);
    let radius = mix(
        home + 0.98 * (a * 5.0 + phi).sin(),
        r + ridge * ease(r / 12.0),
        lock,
    );
    let quiet = 1.0 - ease((t + 0.35) / 0.35) + release;
    let mut x = p.center() + radius * angle.cos();
    let mut z = p.depth() + radius * angle.sin();
    let yaw = a + 0.92 * (noise_hash(i + 592) - 0.5);
    let pad = 53.0 * noise_hash(i + 912).sqrt();
    x = mix(x, pad * yaw.cos(), quiet);
    z = mix(z, 6.0 + 0.8 * pad * yaw.sin(), quiet);
    drift(&mut x, &mut z, phi, 1.0 - 0.73 * lock);
    let decay = (1.0 - sat(t / p.life)).powf(1.42) * ramp(t / p.life, 0.76, 0.59);
    let crest = gather * decay * ease(u / 0.09);
    let h = crest * (0.34 + 0.93 * flow + 0.44 * bend + 0.65 * scatter);
    let glint = sheen(x, z, phi);
    let spec = (0.22 + 0.72 * sq((angle + 0.61).sin()) + 0.68 * glint) * (0.15 + 1.28 * flow);
    let mut light = (0.002 + 0.025 * glint) * (0.12 + 0.88 * sq(quiet)) * glow(x, z);
    let mut interference = 0.0;
    for other in &SITES {
        if p.tick == other.tick {
            continue;
        }
        let age = t + (p.tick - other.tick) as f64 / 60.0;
        if age > 0.0 && age < other.life {
            let dist = (x - other.center()).hypot(z - other.depth());
            let d = dist - other.front(age, false);
            let echo = dist - other.front(age, true);
            interference += (bell(d, 2.8) + 0.52 * bell(echo, 2.1) * ease((age - 0.12) / 0.1))
                * ease(age / 0.09)
                * (1.0 - age / other.life).powf(1.42);
        }
    }
    light += crest
        * spec
        * (if inner { 0.19 } else { 0.45 })
        * p.size
        * (0.36 + 1.15 * noise_hash(i + 602))
        * (1.0 + 1.45 * interference);
    let mut v = project(i, x, z, h, light);
    v.d = v.d.max(0.0021);
    v
}

fn bead(i: u32, j: u32, p: &Impact, tick: i32, phi: f64) -> KoiState {
    let age = (tick - p.tick + PERIOD + 21) % PERIOD - 21;
    let t = age as f64 / 60.0;
    let s = p.size;
    let a = TAU * fract(j as f64 * 0.618033989);
    let (mut x, mut z) = (p.center(), p.depth());
    let (mut h, mut d);
    let q = (j as f64 + 0.5) / p.beads as f64;
    let seed = noise_hash(i + 54);
    if age <= 0 {
        let u = sat((age + 21) as f64 / 21.0);
        let travel = s * (39.0 - 14.0 * u - 25.0 * u * u);
        let v = q / 0.80;
        let tail = sat((q - 0.80) / 0.20);
        let mut radius = 4.35
            * sat(1.0 - sq(2.0 * v - 1.0)).sqrt()
            * sat(1.0 - v).powf(0.66)
            * (0.73 + 0.27 * seed);
        radius += tail * (0.6 + 2.15 * seed);
        let y = if v <= 1.0 {
            9.0 * v
        } else {
            9.0 + 13.0 * tail.powf(1.45)
        };
        x += s * (radius * a.cos() + 0.5 * tail * (phi + y * 0.45).sin()) - 0.032 * travel;
        z += s * radius * a.sin();
        h = travel + s * y;
        let spec = if a.sin() > 0.0 {
            (-sq((v - 0.45) / 0.14) - sq((a.cos() + 0.62) / 0.31)).exp()
        } else {
            0.0
        };
        let rim = (0.14 + 0.86 * sq((a + 0.39).cos())) * bell(v - 0.31, 0.34);
        let focus = (-sq((v - 0.14) / 0.12) - sq((a.cos() - 0.48) / 0.42)).exp();
        d = ease(u / 0.52)
            * s
            * if v < 1.0 {
                0.041 + 0.86 * spec + 0.21 * rim + 0.28 * focus
            } else {
                (0.024 + 0.085 * sq(seed)) * (1.0 - 0.91 * tail)
            };
    } else {
        let u = sat(t / 0.52);
        let lift = 4.0 * u * (1.0 - u);
        let w = sat(t / 0.30);
        let crown = 4.0 * w * (1.0 - w);
        let (mut r, energy);
        if q < 0.45 {
            r = 2.1 + 7.6 * (1.0 - sq(1.0 - w)) + 0.37 * seed;
            h = crown
                * (1.25 + 4.3 * sq(0.5 + 0.5 * (6.0 * a + 0.55).cos()))
                * (0.75 + 0.25 * seed);
            energy = 0.18 * (1.0 - ease((t - 0.115) / 0.22));
        } else if q < 0.76 {
            let v = (q - 0.45) / 0.31;
            r = (0.66 + 1.8 * sq(1.0 - v)) * (1.0 - 0.65 * lift);
            h = lift * (0.7 + 8.0 * v) * (1.0 - ease((t - 0.126) / 0.22));
            energy = 0.11 * (1.0 - ease((t - 0.14) / 0.21));
        } else {
            let v = 2.0 * (q - 0.76) / 0.24 - 1.0;
            let rise = sat(t / 0.205);
            let fall = sat((t - 0.205) / 0.365);
            let arc = (1.0 - sq(1.0 - rise)) * (1.0 - ramp(fall, 0.0, 1.0));
            let merge = ease((t - 0.515) / 0.135);
            r = 1.52 * (1.0 - v * v).sqrt() * (1.0 + 0.16 * fall) + merge * (2.3 + 1.4 * seed);
            h = 15.45 * arc + (1.53 * v + 1.54) * (1.0 - merge);
            x += s * 0.82 * arc * phi.sin();
            let spec = if a.sin() > 0.0 {
                (-sq((v - 0.4) / 0.46) - sq((a.cos() + 0.64) / 0.38)).exp()
            } else {
                0.0
            };
            energy = (0.06 + 0.18 * sq((a + 0.27).cos()) + 0.48 * spec + 0.12 * sq(v))
                * (1.0 - ease((t - 0.48) / (0.16 + 0.05 * seed)));
        }
        let settle = ease((t - 0.67) / 0.63);
        r = mix(r, 8.0 + 32.0 * seed.sqrt(), settle);
        x += s * r * a.cos();
        z += s * r * a.sin();
        drift(&mut x, &mut z, phi, settle);
        h *= s * (1.0 - settle);
        d = mix(
            energy * s * s * (0.43 + 0.57 * ease(t / 0.11)),
            (0.003 + 0.014 * sheen(x, z, phi)) * glow(x, z),
            settle,
        );
        if age < 7 {
            let tip = bead(i, j, p, p.tick, phi);
            let splash = project(i, x, z, h, d);
            let l = ease(age as f64 / 7.0);
            return KoiState::simple(
                mix(tip.x, splash.x, l),
                mix(tip.y, splash.y, l),
                0.0,
                0.0,
                mix(tip.d, splash.d, l),
                mix(tip.z, splash.z, l),
                0,
            );
        }
        if age >= PERIOD - 27 {
            d *= ease((PERIOD - 22 - age) as f64 / 4.0);
        }
    }
    let mut v = project(i, x, z, h, d);
    v.d = if age == -21 || age == PERIOD - 22 {
        0.0
    } else {
        v.d.max(0.0021)
    };
    v
}

fn frame(tick: i32, out: &mut [KoiState; COUNT]) {
    let phi = TAU * tick as f64 / PERIOD as f64;
    let mut slots = out.iter_mut();
    let mut add = |mut r: KoiState, tone: u8| {
        r.tone = tone;
        r.mode = MODE_RAINDROP;
        *slots.next().unwrap() = r;
    };
    for i in 0..POOL {
        add(surface(i, phi), u8::from(i % 5 == 0));
    }
    let mut i = POOL;
    for p in &SITES {
        for j in 0..p.beads {
            add(bead(i, j, p, tick, phi), if j % 4 == 0 { 1 } else { 3 });
            i += 1;
        }
        for j in 0..p.waves {
            add(
                wave(i, j, p, (tick - p.tick) as f64 / 60.0, phi),
                if j % 3 == 0 { 2 } else { 1 },
            );
            i += 1;
        }
    }
    debug_assert_eq!(i as usize, COUNT);
}

pub struct RaindropsState {
    tick: i32,
    previous: Box<[(f64, f64, f64)]>,
}

impl RaindropsState {
    pub fn new() -> Self {
        Self {
            tick: 0,
            previous: vec![(0.0, 0.0, 0.0); COUNT].into_boxed_slice(),
        }
    }
    pub fn reset(&mut self) {
        self.tick = 0;
    }

    pub fn step(&mut self, reduced_motion: bool, out: &mut [KoiState; COUNT]) {
        if reduced_motion {
            self.reset();
            frame(0, out);
            return;
        }
        if self.tick == 0 {
            frame(PERIOD - 1, out);
            for (prev, r) in self.previous.iter_mut().zip(out.iter()) {
                *prev = (r.x, r.y, r.d);
            }
        }
        frame(self.tick, out);
        for (r, prev) in out.iter_mut().zip(self.previous.iter_mut()) {
            let (x, y, d) = *prev;
            *prev = (r.x, r.y, r.d);
            if r.d > 0.0 && d > 0.0 {
                r.vx = 60.0 * (r.x - x);
                r.vy = 60.0 * (r.y - y);
                r.d *= stretch_gain(r.vx, r.vy);
            }
            if r.d > 0.0 {
                r.d = r.d.max(0.0021);
            }
        }
        self.tick = (self.tick + 1) % PERIOD;
    }
}
