//! Stable surface samples in logical pixels. Positive depth faces the camera.
use crate::voice::Voice;
use std::f32::consts::{PI, TAU};
use std::ops::{Add, Mul, Sub};
mod koi;

pub const COUNT: usize = 1280;
type Point = [f32; 4];

#[derive(Clone, Copy, Default)]
struct V(f32, f32, f32);
const O: V = V(0., 0., 0.);
impl Add for V {
    type Output = Self;
    fn add(self, b: Self) -> Self {
        Self(self.0 + b.0, self.1 + b.1, self.2 + b.2)
    }
}
impl Sub for V {
    type Output = Self;
    fn sub(self, b: Self) -> Self {
        self + b * (-1.)
    }
}
impl Mul<f32> for V {
    type Output = Self;
    fn mul(self, k: f32) -> Self {
        Self(self.0 * k, self.1 * k, self.2 * k)
    }
}
impl V {
    fn x(self, a: f32) -> Self {
        let (s, c) = a.sin_cos();
        Self(self.0, self.1 * c - self.2 * s, self.1 * s + self.2 * c)
    }
    fn y(self, a: f32) -> Self {
        let (s, c) = a.sin_cos();
        Self(self.0 * c + self.2 * s, self.1, self.2 * c - self.0 * s)
    }
    fn z(self, a: f32) -> Self {
        let (s, c) = a.sin_cos();
        Self(self.0 * c - self.1 * s, self.0 * s + self.1 * c, self.2)
    }
    fn dot(self, b: Self) -> f32 {
        self.0 * b.0 + self.1 * b.1 + self.2 * b.2
    }
    fn cross(self, b: Self) -> Self {
        Self(
            self.1 * b.2 - self.2 * b.1,
            self.2 * b.0 - self.0 * b.2,
            self.0 * b.1 - self.1 * b.0,
        )
    }
    fn unit(self) -> Self {
        self * (1. / self.dot(self).sqrt().max(1e-8))
    }
    fn curl(self, t: f32) -> Self {
        let V(x, y, z) = self;
        V(
            (y * 0.24 + t).sin() + (z * 0.21 - t).cos(),
            (z * 0.29 + t).sin() + (x * 0.22 + t).cos(),
            (x * 0.27 - t).sin() + (y * 0.25 + t).cos(),
        )
    }
}
fn polar(r: f32, a: f32, z: f32) -> V {
    let (s, c) = a.sin_cos();
    V(r * c, r * s, z)
}
fn ease(x: f32) -> f32 {
    let u = x.clamp(0., 1.);
    u * u * (3. - 2. * u)
}
fn hash(i: usize) -> f32 {
    let mut i = i as u32;
    i = (i ^ (i >> 16)).wrapping_mul(0x7feb352d);
    i = (i ^ (i >> 15)).wrapping_mul(0x846ca68b);
    (i ^ (i >> 16)) as f32 * 2.3283064e-10
}

#[derive(Clone, Copy)]
struct Dot {
    p: V,
    n: V,
    power: f32,
}
enum Current {
    Patch,
    Flute,
    Circuit,
    Tube,
    Pearl,
    Petal,
}

impl Current {
    fn sample(&self, u: f32, v: f32, t: f32, phase: f32) -> (f32, f32) {
        // Open coordinates slow to a stop at the boundary. Only closed coordinates wrap.
        let drift = |x: f32, a: f32| x + 0.11 * (PI * x).sin() * a.sin();
        let swirl = (v + 0.17 * t + 0.045 * (phase + t).sin()).fract();
        match self {
            Self::Patch => (drift(u, phase + t), drift(v, phase + t + PI / 2.)),
            Self::Flute => (drift(u, phase + 1.35 * t), swirl),
            Self::Circuit => ((u + 0.084 * t + 0.009 * (phase + t).sin()).fract(), swirl),
            Self::Tube => (drift(u, phase + 1.1 * t), swirl),
            Self::Pearl => (drift(u, phase + 2.3 * t), (swirl + 0.12 * t).fract()),
            Self::Petal => {
                // The outward current follows the ridge. It returns along either lip.
                let a = TAU * u + 1.8 * t + 0.18 * (t + phase).sin();
                let (s, c) = (a + 0.17 * (2. * a).sin()).sin_cos();
                let side = if v < 0.5 { -1. } else { 1. };
                (
                    0.5 - 0.49 * c + 0.13 * s * s,
                    0.25 + side * (0.14 - 0.105 * s + 0.07 * phase.cos()),
                )
            }
        }
    }
}

#[derive(Default)]
struct Model {
    dots: Vec<Dot>,
    weight: usize,
    total: usize,
    t: f32,
    /// Koi Pond calms the surface currents so a fish keeps its silhouette.
    crisp: f32,
}
impl Model {
    // The first walk counts surface weights. Cumulative rounding allocates exactly COUNT samples.
    fn skin(
        &mut self,
        weight: usize,
        scatter: f32,
        current: Current,
        f: impl Fn(f32, f32) -> (V, f32),
    ) {
        self.weight += weight;
        if self.total == 0 {
            return;
        }
        let base = self.dots.len();
        let count = (self.weight * COUNT + self.total / 2) / self.total - base;
        let offset = hash(base + 88);
        for i in 0..count {
            let h = base + i;
            let u = (i as f32 + 0.5) / count as f32;
            let v = (i as f32 * 0.618034 + offset).fract();
            let phase = TAU * hash(h + 522);
            let (u, v) = current.sample(u, v, self.t, phase);
            // Drift can land a hair past an open end. A root or power of that turns into NaN.
            let (u, v) = (u.clamp(0., 1.), v.clamp(0., 1.));
            let (p, power) = f(u, v);
            let n = (f(u + 0.00035, v).0 - p)
                .cross(f(u, v + 0.00035).0 - p)
                .unit();
            let a = hash(h + 1837);
            let loose = if a > 0.93 {
                4.5
            } else if a > 0.77 {
                1.9
            } else {
                1.
            };
            let noise = V(hash(h + 676), hash(h + 1729), hash(h + 4096)) * 2. - V(1., 1., 1.);
            let curl = p.curl(self.t * 1.35 + 0.4 * phase);
            let p = p + noise * (scatter * loose) + (curl - n * (0.76 * n.dot(curl))) * (0.86 * (1. - self.crisp));
            let crest = (0.5 + 0.5 * (TAU * (2. * v + 3. * u) - self.t * 4.6).cos()).powi(6);
            let power = power * (0.88 + 0.66 * crest) * if a > 0.93 { 0.56 } else { 1. };
            self.dots.push(Dot { p, n, power });
        }
    }
    fn surface(&mut self, w: usize, f: impl Fn(f32, f32) -> V) {
        self.skin(w, 0.52, Current::Flute, |u, v| (f(u, v), 1.))
    }
    fn patch(&mut self, w: usize, f: impl Fn(f32, f32) -> V) {
        self.skin(w, 0.52, Current::Patch, |u, v| (f(u, v), 1.))
    }
    fn ball(&mut self, p: V, r: V, w: usize, power: f32) {
        self.skin(w, 0.35, Current::Pearl, |u, v| {
            let z = 2. * u - 1.;
            let d = polar((1. - z * z).max(0.).sqrt(), v * TAU, z);
            (p + V(r.0 * d.0, r.1 * d.1, r.2 * d.2), power)
        })
    }
    fn seed(&mut self, p: V, r: f32) {
        self.ball(p, V(r, r, r), 210, 2.5)
    }
    fn tube(&mut self, w: usize, r: f32, twist: f32, power: f32, path: impl Fn(f32) -> V) {
        self.pipe(w, r, twist, power, Current::Tube, V(0.01, 0.12, 1.), path)
    }
    fn pipe(
        &mut self,
        w: usize,
        r: f32,
        twist: f32,
        power: f32,
        current: Current,
        axis: V,
        path: impl Fn(f32) -> V,
    ) {
        let t = self.t;
        self.skin(w, 0.32, current, |u, v| {
            let p = path(u);
            let dir = (path(u + 0.001) - p).unit();
            let x = dir.cross(axis).unit();
            let y = x.cross(dir);
            let b = TAU * v;
            let p =
                p + (x * b.cos() + y * b.sin()) * (r * (1. + 0.14 * (5. * b + twist * u).sin()));
            let pulse = (0.5 + 0.5 * (TAU * 3. * u - t * 3.).cos()).powi(5);
            (p, power * (0.9 + 0.65 * pulse))
        })
    }
    fn ring(&mut self, p: V, r: f32, width: f32, pitch: f32, w: usize) {
        self.pipe(
            w,
            width,
            2. * TAU,
            1.,
            Current::Circuit,
            V(0., 0., 1.).x(pitch),
            |u| p + polar(r, u * TAU, 0.).x(pitch),
        )
    }
    fn lathe(&mut self, y1: f32, y2: f32, r1: f32, r2: f32, w: usize, groove: f32) {
        let t = self.t;
        self.surface(w, |u, v| {
            let a = v * TAU;
            let r = r1 + (r2 - r1) * u + groove * (14. * a + u * 3. + t).cos();
            V(r * a.cos(), y1 + (y2 - y1) * u, r * a.sin())
        })
    }
    fn turn(&mut self, start: usize, pitch: f32, yaw: f32, roll: f32, pos: V) {
        for d in &mut self.dots[start..] {
            d.p = d.p.x(pitch).y(yaw).z(roll) + pos;
            d.n = d.n.x(pitch).y(yaw).z(roll)
        }
    }
    fn block(&mut self, p: V, r: V, w: usize, angles: V) {
        for k in 0..3 {
            for s in [-1., 1.] {
                self.patch(w / 6, |u, v| {
                    let (u, v) = (2. * u - 1., 2. * v - 1.);
                    let q = match k {
                        0 => V(s, u, v),
                        1 => V(u, s, v),
                        _ => V(u, v, s),
                    };
                    p + V(q.0 * r.0, q.1 * r.1, q.2 * r.2)
                        .x(angles.0)
                        .y(angles.1)
                        .z(angles.2)
                })
            }
        }
    }
}

fn sculpt(m: &mut Model, name: &str, age: f32, voice: &Voice) {
    let t = m.t;
    let a = t * 0.96;
    let b = (t * 1.52).sin();
    let (mut pitch, mut yaw, mut roll) = (-0.28, 0.36, 0.);
    let sides = [-1., 1.];

    match name {
        "loop" | "breath" => {
            m.pipe(
                5800,
                6.6 + 0.55 * b,
                7. * TAU,
                1.,
                Current::Circuit,
                V(0., 0., 1.),
                |u| {
                    let q = u * TAU;
                    let h = 3. * q;
                    polar(30. + 12. * h.cos(), 2. * q, 16. * h.sin())
                },
            );
            m.seed(O, 6. + 0.72 * (1.12 * t).sin());
            roll = 0.48;
            yaw = 0.22;
        }
        "helix" => {
            m.skin(6200, 0.52, Current::Flute, |u, v| {
                let q = TAU * v;
                let wave = voice.inward(u);
                let r = 6. + u * u * 32. + 3.6 * wave + 2. * (12. * q - 5. * u - a).cos();
                let p = polar(r, q, 51. * u - 27. + 6. * (3. * q - a).sin() * u)
                    + polar(14. * (1. - u), TAU * u, 0.);
                (p, 1. + 1.25 * wave)
            });
            m.seed(V(7., 0., 10.), 6. + 2. * voice.inward(0.));
            m.ring(V(0., 0., 25.), 38. + 3.6 * voice.level(), 2., 0.09, 950);
            yaw = 0.51;
        }
        "ear" => {
            for k in sides {
                let s = m.dots.len();
                m.skin(2400, 0.52, Current::Flute, |u, v| {
                    let wave = voice.inward(u);
                    (
                        polar(5. + 22. * u * u + 3.5 * wave, v * TAU, 33. * u),
                        1. + wave,
                    )
                });
                m.turn(s, 0., k * 1.02, 0., O)
            }
            m.seed(O, 6. + 2. * voice.inward(0.));
            roll = 0.34;
        }
        "rows" => {
            let bank = 33. * (age * 1.52).sin();
            for i in 0..7 {
                let x = i as f32 * 12. - 36.;
                let s = m.dots.len();
                let lift = (-((x - bank) / 9.).powi(2)).exp();
                for j in 0..12 {
                    let q = TAU * j as f32 / 12. + if i % 2 == 0 { a } else { -a };
                    let r = 22. + 5. * lift;
                    m.block(polar(r, q, 0.), V(3.3, 4.5, 3.4), 72, V(0., 0., q))
                }
                for d in &mut m.dots[s..] {
                    d.power *= 1. + lift * (0.95 + 0.45 * (d.p.1 * 0.2 - age * 6.).cos());
                }
                m.turn(s, 0., PI / 2., 0., V(x, 0., 0.))
            }
            m.tube(650, 6., 0., 1., |u| V(88. * u - 44., 0., 0.));
            roll = -0.25;
        }
        "rook" | "send_genesis" => {
            m.lathe(42., 38., 24., 31., 630, 0.);
            m.lathe(38., 33., 31., 30., 720, 0.);
            m.lathe(33., 27., 29., 20., 590, 0.);
            m.lathe(27., -14., 20., 13., 1720, 1.8);
            m.lathe(-14., -21., 14., 25., 460, 0.);
            m.lathe(-21., -31., 25., 25., 790, 0.7);
            for i in 0..6 {
                let q = TAU * i as f32 / 6.;
                m.block(
                    V(21. * q.cos(), -38., 21. * q.sin()),
                    V(5.6, 9., 6.),
                    280,
                    V(0., -q, 0.),
                )
            }
            for y in [27., 30., -18., -23.] {
                m.pipe(
                    340,
                    1.45,
                    TAU * 2.,
                    1.4,
                    Current::Circuit,
                    V(0., 1., 0.),
                    |u| {
                        V(0., y, 0.) + polar(if y > 0. { 23. } else { 21. }, TAU * u, 0.).x(PI / 2.)
                    },
                )
            }
            m.seed(V(0., -32., 0.), 5.);
            for d in &mut m.dots {
                let V(x, y, z) = d.p;
                let phase = if y < -31. {
                    z.atan2(x) - 2.4 * t
                } else {
                    0.11 * y + 3.4 * t
                };
                d.power *= 0.9 + 0.86 * (0.5 + 0.5 * phase.cos()).powi(5);
            }
            yaw = 0.24;
        }
        "sphere" => {
            yaw = 0.16;
            pitch = -0.19;
            let intensity = voice.intensity();
            for layer in 0..3 {
                let j = layer as f32;
                let open = voice.petals(2 - layer);
                for k in 0..9 {
                    let angle = TAU * k as f32 / 9. + 0.29 * j;
                    m.skin(310 - layer * 82, 0.42, Current::Petal, |u, v| {
                        let wave = voice.expansion(t, 0.06 * (2. - j) + 0.22 * u);
                        let u = u + 0.042 * intensity * (TAU * u).sin();
                        let w = (u * PI).sin();
                        let p = V(
                            8. + (34. - j * 8. + 6. * open + 0.85 * b) * u + 6. * wave,
                            8. * w * (TAU * v).cos(),
                            -9. + 11. * j
                                + 14. * w
                                + (open - 0.5) * 14. * u
                                + 3. * w * (TAU * v).sin()
                                + 5. * wave,
                        )
                        .z(angle + 0.51 * u);
                        (p, 0.66 + 0.46 * u + 1.65 * wave + 0.16 * open)
                    })
                }
            }
            m.seed(V(0., 0., 18.), 6. + 3. * voice.petals(0));
        }
        "question" => {
            for k in sides {
                let s = m.dots.len();
                m.lathe(0., 10., 23., 32., 980, 1.8);
                m.lathe(10., 17., 32., 18., 810, 0.);
                m.lathe(17., 25., 18., 4., 570, 0.);
                m.ring(O, 22., 2.6, PI / 2., 520);
                m.turn(
                    s,
                    if k < 0. { PI } else { 0. },
                    k * 0.24,
                    0.,
                    V(0., k * (14. + 3. * b), 0.),
                )
            }
            for d in &mut m.dots {
                d.power *= 1. + 0.7 * ease((24. - d.p.1.abs()) / 12.) * (0.5 + 0.5 * b);
            }
            m.seed(O, 5. + 0.65 * b);
            roll = 0.47;
            pitch = -0.23;
        }
        "sink" => {
            for j in 0..22 {
                let j = j as f32;
                let q = j * 2.39996;
                let z = 2. * (j + 0.5) / 22. - 1.;
                let dir = polar((1. - z * z).sqrt(), q, z);
                let s = m.dots.len();
                m.lathe(-21., 3., 0., 9., 180, 1.);
                m.lathe(3., 12., 9., 1., 128, 0.);
                m.turn(
                    s,
                    -z.asin(),
                    0.,
                    q + PI / 2.,
                    dir * (20. + 6. * (3. * t + j).sin()),
                )
            }
            m.seed(O, 6.);
            m.skin(480, 0.35, Current::Flute, |u, v| {
                let (s, c) = (TAU * u + 2.1 * t).sin_cos();
                let rise = 0.5 - 0.5 * c;
                let p = polar(3. + 9. * rise, TAU * v + 5. * rise, 0.).x(PI / 2.);
                (p + V(0., -38. * rise, 0.), 0.05 + 2. * s.max(0.).powi(2))
            });
        }

        "lattice" => {
            for j in 0..3 {
                let s = m.dots.len();
                m.skin(1870, 0.52, Current::Circuit, |u, v| {
                    let q = TAU * u;
                    (
                        polar(
                            27. + 6. * (TAU * v).cos() + 9. * (3. * q + a).cos(),
                            q,
                            6. * (TAU * v).sin() + 14. * (3. * q + a).sin(),
                        ),
                        1.,
                    )
                });
                m.turn(s, j as f32 * PI / 3., 0., 0., O)
            }
        }
        "astrolabe" => {
            for j in [0., 1., 2.] {
                let s = m.dots.len();
                m.skin(1570, 0.52, Current::Circuit, |u, v| {
                    let q = u * TAU;
                    (
                        polar(
                            39. - j * 10. + 3. * (12. * q).cos() + 3. * (v * TAU).cos(),
                            q,
                            4. * (v * TAU).sin(),
                        ),
                        1.,
                    )
                });
                m.turn(s, 0.6 + j * 0.94, a * (1. + j * 0.3), j * 1.7, O)
            }
            m.seed(O, 7.)
        }
        "spinner2_a" | "send_turbine" => {
            for j in [0., 1., 2.] {
                m.surface(1866, |u, v| {
                    V(
                        8. + 35. * u,
                        14. * (PI * u).sin() * (TAU * v).cos(),
                        14. * (5. * u).sin() + 5. * (TAU * v).sin(),
                    )
                    .z(j * TAU / 3. + 0.4 * (2. * a - 4. * u).sin() + 1.9 * u)
                })
            }
            m.seed(O, 7.)
        }
        "prism" => {
            for j in 0..6 {
                let s = m.dots.len();
                let q = j as f32 * TAU / 6.;
                m.lathe(-31., 0., 0., 13., 530, 1.);
                m.lathe(0., 17., 13., 0., 360, 0.);
                m.turn(s, 0.45, a, q, polar(17., q - PI / 2., 0.))
            }
        }
        "tesseract" | "send_array" => {
            for x in sides {
                for y in sides {
                    for z in sides {
                        m.block(
                            V(x, y, z) * (15. + 3. * b),
                            V(12., 12., 12.),
                            720,
                            V(0., a * 0.32, 0.),
                        )
                    }
                }
            }
            roll = 0.41
        }
        "hourglass" => {
            let spiral = |u: f32| polar(5. + 34. * u, 12. * u, 32. * u - 18.);
            m.tube(4900, 6., 28., 1., spiral);
            m.seed(spiral(0.5 - 0.5 * (t * 0.86).cos()), 7.);
        }
        "aperture" => {
            for i in 0..6 {
                let s = m.dots.len();
                m.surface(900, |u, v| {
                    let w = (PI * u).sin();
                    V(
                        14. * w * (TAU * v).cos(),
                        47. * u,
                        14. * w + 4. * (TAU * v).sin() * w,
                    )
                });
                m.turn(s, 0.47 + 0.36 * b, 0., TAU * i as f32 / 6., V(0., 0., -17.))
            }
            m.seed(O, 8.);
        }
        "prism3" => {
            let p = V(-8., -9., 0.);
            m.ring(p, 24., 6., 0., 2700);
            m.ball(p, V(20., 20., 8.), 1300, 0.52);
            m.tube(1280, 6., 0., 1., |u| V(9. + 28. * u, 8. + 28. * u, 0.));
            m.seed(V(-8. + 12. * b, -9., 8.), 4.)
        }
        "globe" => {
            m.surface(4300, |u, v| {
                polar(
                    40. * u.sqrt(),
                    v * TAU,
                    25. * u - 20. + 1.7 * (24. * v * TAU).sin(),
                )
            });
            m.tube(700, 4., 0., 1., |u| V(0., 0., 50. * u - 20.));
            m.seed(V(0., 0., 30.), 7.);
            yaw = 0.85
        }
        "prompt2_c" => {
            m.block(V(0., 17., 0.), V(32., 8., 27.), 2100, O);
            m.lathe(-14. + 6. * b, 10., 14., 14., 1200, 1.8);
            m.block(V(0., -21. + 6. * b, 0.), V(22., 9., 20.), 1850, O);
            pitch = -0.57
        }
        "message2_c" => {
            for k in sides {
                m.patch(2200, |u, v| {
                    V(
                        (3. + 31. * v) * u * k,
                        85. * u - 48. - 16. * v * u,
                        3. * (PI * u).sin() + v * 16. * u,
                    )
                    .y(k * 0.28 * b)
                })
            }
            m.tube(960, 3., 0., 1., |u| V(0., 84. * u - 48., -10. * u));
            roll = 0.87;
            pitch = -0.65
        }
        "message3_a" => {
            for k in sides {
                let s = m.dots.len();
                m.lathe(0., 20., 16., 16., 1120, 1.);
                m.ball(V(0., 20., 0.), V(16., 13., 16.), 1060, 1.);
                m.turn(
                    s,
                    if k > 0. { 0. } else { PI },
                    k * 0.24,
                    0.,
                    V(0., k * (8. + 4. * b), 0.),
                )
            }
            m.seed(O, 6.);
            roll = 0.77
        }
        "book2_a" => {
            for k in sides {
                m.surface(3050, |u, v| {
                    let q = TAU * v;
                    let h = 2. * u - 1.;
                    let r = (1. - h * h).max(0.).sqrt();
                    let f = 1. + 0.14 * (9. * q + 9. * h + (15. * h).sin() + a).sin();
                    V(
                        k * (18. + 2. * b) + 15. * r * q.cos() * f,
                        32. * h * f,
                        28. * r * q.sin() * f,
                    )
                })
            }
            pitch = -0.6
        }
        "globe3_a" => {
            for x in [-21., 0., 21.] {
                m.ring(
                    V(x, 0., 0.),
                    18.,
                    5.,
                    if x == 0. { 1.3 + 0.2 * b } else { 0.32 },
                    1720,
                )
            }
            roll = -0.62
        }
        "globe3_c" => {
            for j in 0..4 {
                let p = polar(
                    29.,
                    j as f32 * TAU / 4. + 0.22 * (a + j as f32).sin(),
                    if j % 2 == 1 { 15. } else { -15. },
                );
                m.ball(p, V(10., 10., 10.), 780, 1.);
                m.tube(580, 3., 0., 1., |u| {
                    p * u + polar(5. * (u * PI).sin(), a + u * 4., 0.)
                })
            }
            m.seed(O, 8.)
        }
        "overlook3_b" => {
            for j in [0., 1., 2.] {
                m.pipe(1720, 5.9, 28., 1., Current::Tube, V(0., 1., 0.), |u| {
                    let q = TAU * j / 3. + 0.6 * (a - 6. * u).sin() + 8. * u;
                    V(19. * q.cos(), 74. * u - 37., 18. * q.sin())
                })
            }
            roll = -0.46
        }
        "overlook3_d" => {
            m.lathe(-30., 30., 17., 17., 1740, 2.);
            for k in sides {
                m.ring(V(0., k * 30., 0.), 24., 5., PI / 2., 970)
            }
            m.pipe(1900, 2.4, 0., 1., Current::Tube, V(0., 1., 0.), |u| {
                V(
                    22. * (37. * u + a).cos(),
                    49. * u - 24.,
                    22. * (37. * u + a).sin(),
                )
            });
            roll = -0.52
        }
        "writing2_a" => {
            for k in sides {
                m.surface(1830, |u, v| {
                    let w = (PI * u).sin();
                    V(
                        k * (1. + w * (11. + 10. * (TAU * v).cos())),
                        63. * u - 24.,
                        7. * w * (TAU * v).sin() + 8. * u,
                    )
                })
            }
            m.lathe(-42., -24., 15., 19., 1200, 1.3);
            m.seed(V(0., 40., 8.), 3.);
            roll = 0.56
        }
        "writing2_b" => {
            m.lathe(-32., 20., 10., 10., 2320, 1.6);
            m.lathe(20., 42., 10., 0., 950, 0.);
            m.lathe(-44., -32., 11., 11., 670, 0.);
            m.ring(V(0., -30., 0.), 10., 2., PI / 2., 450);
            roll = 0.81
        }
        "read7_a" => {
            for j in -3..=3 {
                let q = j as f32 * 0.48 + if j == 0 { 1.26 * b } else { 0. };
                m.patch(595, |u, v| {
                    V(0., (v - 0.5) * 52., 43. * u).y(q) + V(0., 0., 6. * (PI * u).sin() - 15.)
                });
                m.tube(245, 1.1, 0., 1.3, |u| {
                    V(0., 52. * u - 26., 43.).y(q) + V(0., 0., -15.)
                })
            }
            m.tube(700, 4., 0., 1., |u| V(0., 54. * u - 27., -15.));
            pitch = -0.89;
            yaw = 0.18
        }
        "read7_b" => {
            m.patch(3100, |u, v| {
                V(58. * u - 29., 49. * v - 24., 6. * (u * 5. + a).sin())
            });
            for k in sides {
                m.tube(1100, 6., 0., 1., |u| V(71. * u - 35., 25. * k, 0.))
            }
        }
        "git4_d" => {
            for k in sides {
                m.tube(1670, 5., 0., 1., |u| {
                    V(
                        k * 21. * ease(2. * u),
                        33. - 63. * u,
                        11. * (5. * u).sin() * k,
                    )
                });
                m.ball(V(k * 21., -30., -10. * k), V(9., 9., 9.), 600, 1.)
            }
            m.ball(V(0., 33., 0.), V(10., 10., 10.), 700, 1.);
        }
        "eye2_c" => {
            for i in [0., 1., 2.] {
                m.ring(V(0., 0., 14. * i - 16.), 36. - i * 3., 4.2, 0., 1010)
            }
            for i in 0..8 {
                let q = TAU * i as f32 / 8. + a;
                m.block(
                    polar(18. + 3. * b, q, 11.),
                    V(6., 10., 2.),
                    270,
                    V(0., 0.36, q + 0.55),
                )
            }
            m.seed(V(0., 0., 4.), 5.)
        }
        "cog2_a" => {
            m.ring(O, 25., 8., 0., 2400);
            for i in 0..11 {
                let q = TAU * i as f32 / 11. + a;
                m.block(polar(34., q, 0.), V(7., 6., 7.), 310, V(0.1, 0.2, q))
            }
            m.seed(O, 7.)
        }
        "tiles2_a" => {
            for j in [-1., 0., 1.] {
                let q = j * (0.45 + 0.13 * b);
                m.block(
                    V(j * 17., 0., -j * 15.),
                    V(18., 27., 3.),
                    1670,
                    V(0., q, q * 0.45),
                )
            }
            pitch = -0.42
        }
        "tiles2_c" => {
            for k in sides {
                for l in sides {
                    m.block(
                        V(k * 20., l * 18., 7. * k * l * b),
                        V(16., 14., 4.),
                        1250,
                        V(0., k * 0.47 * b, 0.),
                    )
                }
            }
        }
        "film2_b" => {
            for k in sides {
                m.ring(V(0., 0., k * 14.), 35., 4., 0., 1200);
                for j in 0..5 {
                    let q = TAU * j as f32 / 5. + a * 1.6;
                    m.block(polar(19., q, k * 14.), V(13., 4., 2.), 225, V(0., 0., q))
                }
            }
            m.tube(1200, 12., 0., 1., |u| V(0., 0., 36. * u - 18.));
            yaw = 0.52
        }
        "film3_c" => {
            m.block(V(-7., 9., 0.), V(21., 14., 14.), 1800, O);
            for k in sides {
                let p = V(-7. + 14. * k, -19., 0.);
                m.ring(p, 11., 4., 0., 860);
                m.seed(p, 3.)
            }
            let s = m.dots.len();
            m.lathe(0., 23., 6., 16., 1150, 0.);
            m.turn(s, 0., 0., -PI / 2., V(14., 9., 0.))
        }
        "spinner2_b" => {
            for q in [0., PI] {
                m.pipe(2350, 5., 0., 1., Current::Circuit, V(0., 0., 1.), |u| {
                    polar(28., TAU * u + q, 15. * (TAU * u * 2.).sin())
                });
                m.seed(polar(28., 2. * a + q, 15. * (4. * a).sin()), 8.)
            }
            pitch = 0.9
        }
        "spinner2_c" => {
            m.pipe(4350, 6., 0., 1., Current::Tube, V(0., 1., 0.), |u| {
                V(
                    22. * (16. * u + 3. * a).cos(),
                    70. * u - 35.,
                    22. * (16. * u + 3. * a).sin(),
                )
            });
            m.lathe(-40., 40., 6., 6., 1020, 0.);
            roll = 0.46
        }
        "spinner" => {
            m.lathe(-35., 35., 6., 6., 1260, 1.);
            for j in [0., 1., 2.] {
                let q = TAU * j / 3. + 2. * a;
                let p = V(30. * q.cos(), 5. * b, 30. * q.sin());
                m.ball(p, V(9., 9., 9.), 650, 1.);
                for k in sides {
                    m.tube(390, 2., 0., 1., |u| p * (1. - u) + V(0., 30. * k * u, 0.))
                }
            }
            pitch = -0.54
        }
        "power" => {
            m.lathe(2. + 6. * b, 29., 25., 18., 2400, 1.5);
            for k in sides {
                m.block(V(k * 12., -11. + 6. * b, 0.), V(5., 17., 5.), 830, O)
            }
            m.tube(680, 6., 0., 1., |u| {
                V(4. * (u * 3.).sin(), 28. + 16. * u, 0.)
            });
            roll = 0.48
        }
        "power2_a" => {
            m.block(V(0., 22., 0.), V(28., 7., 22.), 1900, O);
            m.ball(V(0., 14., 0.), V(15., 13., 15.), 1000, 1.);
            let s = m.dots.len();
            m.lathe(-35., 0., 5., 5., 960, 0.);
            m.ball(V(0., -37., 0.), V(10., 10., 10.), 990, 1.);
            m.turn(s, 0., 0., 0.68 * b, V(0., 7., 0.))
        }
        "cloud" => {
            m.surface(3300, |u, v| {
                let q = TAU * v;
                polar(
                    (36. + 3. * (13. * q + a).cos()) * u.sqrt(),
                    q,
                    -6. + 3. * (TAU * u).cos(),
                )
            });
            m.ring(O, 30., 3., 0., 1120);
            m.tube(1300, 3.7, 0., 2., |u| {
                let corner = u - 0.35;
                V(
                    -18. + 37. * u,
                    15. - 2. * corner - 44. * corner.hypot(0.05),
                    5.,
                )
            })
        }
        "chest2_a" => {
            m.block(V(0., 13., 0.), V(31., 14., 20.), 2600, O);
            m.block(
                V(0., -18., -15.),
                V(31., 6., 20.),
                1700,
                V(1. + 0.45 * b, 0., 0.),
            );
            m.block(V(0., 4., 22.), V(6., 8., 3.), 540, O);
            m.seed(V(0., -6., 0.), 6.)
        }
        "figure2_a" => {
            m.ball(V(0., -17., 0.), V(17., 21., 19.), 2000, 1.);
            m.lathe(0., 10., 10., 10., 450, 0.);
            m.lathe(9., 24., 14., 34., 1250, 0.);
            m.lathe(24., 32., 34., 27., 910, 0.);
            m.ring(V(0., 31., 0.), 28., 3., PI / 2., 950)
        }
        "pickaxe3_e" => {
            m.tube(2340, 7., 0., 1., |u| {
                V(80. * u - 40., -28. + 48. * (u - 0.5).powi(2), 0.)
            });
            m.tube(1670, 5., 0., 1., |u| V(0., 79. * u - 36., 0.));
            m.ring(V(0., -19., 0.), 9., 3., PI / 2., 950);
            roll = 0.55
        }
        "coins2_a" => {
            for j in -2..=2 {
                let j = j as f32;
                let s = m.dots.len();
                m.lathe(-4., 4., 23., 23., 440, 1.);
                m.ring(O, 22., 3., PI / 2., 510);
                m.turn(s, 0., 0., 0., V(j * 4. * b, j * 13., 0.))
            }
            pitch = -0.5
        }
        "coins2_c" => {
            for k in sides {
                let s = m.dots.len();
                m.lathe(-4., 4., 20., 20., 840, 1.);
                m.ring(O, 18., 4., PI / 2., 1180);
                m.seed(O, 7.);
                m.turn(
                    s,
                    PI / 2.,
                    k * (0.42 + 0.32 * b),
                    0.,
                    V(k * 20., k * 11., k * 6.),
                )
            }
        }
        "exclaim2_a" => {
            m.lathe(-33., 11., 13., 4., 2080, 2.2);
            m.lathe(-42., -33., 2., 13., 730, 2.2);
            m.ball(V(0., 29., 0.), V(10., 10., 10.), 1100, 1.);
            m.ring(V(0., 30., 0.), 19., 2.8, PI / 2., 850);
        }
        "sword3_a" => {
            m.lathe(-46., -28., 0., 9., 670, 0.);
            m.lathe(-28., 16., 9., 6., 1900, 1.2);
            m.block(V(0., 16., 0.), V(24., 4., 5.), 1050, O);
            m.lathe(20., 39., 4., 4., 520, 1.);
            m.seed(V(0., 41., 0.), 5.);
            roll = 0.51
        }
        _ => unreachable!("Unknown sculpture {name}"),
    }
    m.turn(
        0,
        pitch + 0.025 * (0.81 * t).sin(),
        yaw + 0.03 * (0.66 * t).sin(),
        roll,
        O,
    );
}

fn cell([x, y, ..]: Point) -> usize {
    ((x * 0.5 + 32.) as usize).clamp(1, 62) + 64 * ((y * 0.5 + 32.) as usize).clamp(1, 62)
}
impl Model {
    fn project(&self, name: &str, age: f32, out: &mut [Point]) {
        let mut depth = [-100.; 64 * 64];
        let fire = crate::genesis::BOOM_FIRE;
        let charge = if name == "breath" {
            ease(age / 0.14) * (1. - ease((age - 0.14) / 0.32))
        } else {
            0.
        };
        for (i, d) in self.dots.iter().enumerate() {
            let mut p = d.p;
            let mut n = d.n;
            let mut power = d.power;
            if name == "send_genesis" {
                let foot = ease((p.1 - 20.) / 10.) * 0.25;
                let squeeze = ease((age + 0.055 - foot) / (fire - foot))
                    * (1. - ease((age + 0.055 - fire) / 0.47));
                p = (p * (1. - squeeze) + p.unit() * ((11. + 2. * hash(i)) * squeeze))
                    .y(1.9 * squeeze);
                n = n.y(1.9 * squeeze);
                power *= 1. + 1.7 * squeeze;
            }
            p = p * (1. - 0.12 * charge);
            if n.2 < 0. {
                n = n * (-1.)
            }
            let rim = (1. - n.2).powi(3);
            let sun = n.dot(V(-0.66, -0.64, 0.39)).max(0.);
            let shine = n.dot(V(-0.44, -0.41, 0.798)).max(0.).powi(18);
            let g = hash(i + 222);
            let glint = if hash(i + 7123) < 0.065 {
                (4. * self.t + 123. * g).sin().max(0.).powi(10)
            } else {
                0.
            };
            let light = if self.crisp > 0. && power < 0. {
                // Koi Pond's water lines carry flat light. It stays negative, which tells the grain it is on a line.
                power * (1. + p.2 * 0.02).clamp(0.32, 1.9)
            } else {
                (0.29 + 1.47 * sun + 1.64 * rim + 1.92 * shine)
                    * (1. + p.2 * 0.02).clamp(0.32, 1.9)
                    * (0.28 + 1.38 * g * g)
                    * power
                    * (1. + 4. * glint + charge)
            };
            let f = 320. / (320. - p.2);
            // Each half of the buffer samples every surface.
            let row = &mut out[(i % 2) * COUNT / 2 + i / 2];
            *row = [p.0 * f, p.1 * f, light, p.2];
            let k = cell(*row);
            depth[k] = p.2.max(depth[k]);
        }
        for p in out {
            let k = cell(*p);
            let front = depth[k]
                .max(depth[k - 1])
                .max(depth[k + 1])
                .max(depth[k - 64])
                .max(depth[k + 64]);
            p[2] *= 1. - 0.87 * ease((front - p[3] - 2.) / 13.);
            p[3] /= 48.;
        }
    }
}

// Split both clouds at matching medians. Near the leaves, depth separates crossing strands.
fn pair(
    old: &[Point],
    new: &[Point],
    a: &mut [usize],
    b: &mut [usize],
    level: usize,
    order: &mut [usize],
) {
    if a.len() == 1 {
        order[a[0]] = b[0];
        return;
    }
    let axis = if level == 5 || level == 8 {
        3
    } else {
        level % 2
    };
    let mid = a.len() / 2;
    for (indices, points) in [(&mut *a, old), (&mut *b, new)] {
        indices.select_nth_unstable_by(mid, |&i, &j| points[i][axis].total_cmp(&points[j][axis]));
    }
    let (al, ar) = a.split_at_mut(mid);
    let (bl, br) = b.split_at_mut(mid);
    pair(old, new, al, bl, level + 1, order);
    pair(old, new, ar, br, level + 1, order);
}

#[derive(Default)]
pub struct Flow {
    pub koi: bool,
    drawn_koi: bool,
    model: Model,
    name: &'static str,
    flight: f32,
    order: Vec<usize>,
    target: Vec<Point>,
}
impl Flow {
    pub fn update(
        &mut self,
        name: &'static str,
        t: f32,
        age: f32,
        voice: &Voice,
        goals: &mut [Point],
        held: &mut [Point],
        still: bool,
    ) {
        // A theme switch keeps the form name, so it must also re-count the surfaces.
        let changed = self.name != name || self.drawn_koi != self.koi;
        self.drawn_koi = self.koi;
        let sculpt = if self.koi { koi::sculpt } else { sculpt };
        let m = &mut self.model;
        m.crisp = if self.koi { 0.8 } else { 0. };
        m.t = t;
        m.dots.clear();
        m.weight = 0;
        if changed {
            m.total = 0;
            sculpt(m, name, age, voice);
            m.total = m.weight;
            m.weight = 0;
            self.target.resize(COUNT, [0.; 4]);
        }
        sculpt(m, name, age, voice);
        m.project(name, age, &mut self.target);
        if changed {
            self.flight = 1.;
            if self.name.is_empty() {
                self.order = (0..COUNT).collect();
            } else if !matches!((self.name, name), ("loop", "breath") | ("breath", "loop")) {
                self.flight = 0.;
                held.copy_from_slice(goals);
                let mut a = self.order.clone();
                let mut b = a.clone();
                pair(held, &self.target, &mut a, &mut b, 0, &mut self.order);
            }
            self.name = name;
        }
        let elapsed = self.flight;
        self.flight += crate::DT;
        // Keep the moving guide on the CPU for the next pairing. The GPU owns position and velocity.
        for ((goal, &old), &j) in goals.iter_mut().zip(held.iter()).zip(&self.order) {
            let dest = self.target[j];
            *goal = dest;
            if still || elapsed >= 0.49 {
                continue;
            }
            let radius = (old[0] * old[0] + old[1] * old[1]).sqrt();
            let delay = (0.035 + 0.0013 * radius + 0.0006 * old[1]).clamp(0., 0.12);
            let u = ((elapsed - delay) / 0.37).clamp(0., 1.);
            let e = 1. - (1. - u).powi(3);
            let bend = 0.14 * 4. * e * (1. - e);
            for k in 0..4 {
                goal[k] = old[k] + (dest[k] - old[k]) * e
            }
            goal[0] -= bend * old[1];
            goal[1] += bend * old[0];
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::DT;

    fn distance(a: V, b: V) -> f32 {
        (a - b).dot(a - b).sqrt()
    }

    #[test]
    fn currents_change_internal_distances_without_jumps() {
        // Koi Pond must sculpt every name Neural Synapse does, or the engine would panic on it.
        for (koi, &name) in [false, true].into_iter().flat_map(|koi| {
            ["loop", "sphere", "ear", "helix", "sink", "send_genesis", "breath"]
                .iter()
                .chain(crate::thinking::FORMS)
                .chain(crate::sketch::NAMES)
                .map(move |name| (koi, name))
        }) {
            let mut flow = Flow { koi, ..Default::default() };
            let mut voice = Voice::new();
            let mut first = Vec::new();
            let mut prev = Vec::new();
            let mut max_step = 0_f32;
            let mut goals = [[0.; 4]; COUNT];
            let mut held = goals;
            for i in 0..=60 {
                let t = 8. + i as f32 * DT;
                voice.step(t, if i % 24 < 8 { 1. } else { 0. }, name == "sphere");
                flow.update(name, t, t, &voice, &mut goals, &mut held, false);
                let points: Vec<_> = flow.model.dots.iter().map(|d| d.p).collect();
                if i == 0 {
                    first = points.clone();
                }
                for (&a, &b) in points.iter().zip(&prev) {
                    max_step = max_step.max(distance(a, b));
                }
                prev = points;
            }
            // A rigid transform preserves every pair distance before projection.
            let changed = (0..COUNT)
                .filter(|&i| {
                    let j = (i + 397) % COUNT;
                    (distance(first[i], first[j]) - distance(prev[i], prev[j])).abs() > 1.
                })
                .count();
            assert!(changed > COUNT * 7 / 10, "{name} koi {koi} changed {changed} pairs");
            assert!(max_step < 6.5, "{name} koi {koi} stepped {max_step}");
        }
    }

    #[test]
    fn speech_and_mic_waves_travel_through_the_sculpture() {
        let mut voice = Voice::new();
        for i in 0..32 {
            voice.step(6. + i as f32 * DT, if i == 0 { 1. } else { 0. }, false);
            assert!((voice.inward(1. - i as f32 / 31.) - 1.).abs() < 0.00001);
        }
        let mut quiet = Voice::new();
        for i in 0..9 {
            let now = 7. + i as f32 * DT;
            voice.step(now, 1., true);
            quiet.step(now, 0., true);
        }
        assert!(voice.expansion(7.14, 0.08) > 0.4);
        assert_eq!(voice.expansion(7.14, 0.24), 0.);
        let sphere = |v| {
            let mut flow = Flow::default();
            let mut goals = [[0.; 4]; COUNT];
            let mut held = goals;
            flow.update("sphere", 7.14, 0., v, &mut goals, &mut held, false);
            flow.model.dots
        };
        let moved = sphere(&voice)
            .iter()
            .zip(sphere(&quiet))
            .filter(|(a, b)| distance(a.p, b.p) > 2.)
            .count();
        assert!(moved > COUNT / 3);
    }
}
