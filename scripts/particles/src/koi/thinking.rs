//! Twin koi, bamboo fountain and floating lantern from the six-second thinking cycle.
use super::common::*;
use std::sync::OnceLock;

const KOI: usize = 792;
const TICKS: usize = 360;
const R: f64 = 33.5;
const TILT: f64 = 0.65;
const POND: f64 = 48.0;
const REFLECTION_START: usize = 620 + 204 + 260 + 210 + 150;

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

#[derive(Default, Clone, Copy)]
struct Sample {
    p: V,
    d: f64,
    tone: u8,
}

pub struct ThinkingState {
    icon: Option<usize>,
    tick: usize,
    frames: [Vec<Sample>; 3],
}

impl ThinkingState {
    pub fn new() -> Self {
        Self {
            icon: None,
            tick: 0,
            frames: std::array::from_fn(|_| vec![Sample::default(); COUNT]),
        }
    }
    pub fn reset(&mut self) {
        self.icon = None;
    }
    pub fn step(&mut self, icon: usize, reduced_motion: bool, out: &mut [KoiState; COUNT]) {
        let icon = icon % 3;
        if self.icon != Some(icon) {
            self.icon = Some(icon);
            self.tick = 0;
            let [prev, now, next] = &mut self.frames;
            scene(icon, TICKS - 1, prev);
            scene(icon, 0, now);
            scene(icon, 1, next);
        } else if !reduced_motion {
            self.frames.rotate_left(1);
            self.tick = (self.tick + 1) % TICKS;
            scene(icon, (self.tick + 1) % TICKS, &mut self.frames[2]);
        }
        let [prev, now, next] = &self.frames;
        for (i, dst) in out.iter_mut().enumerate() {
            let Sample { p, mut d, tone } = now[i];
            let mut vx = (next[i].p.x - prev[i].p.x) * 30.0;
            let mut vy = (next[i].p.y - prev[i].p.y) * 30.0;
            if icon == 0 {
                if i < 2 * KOI {
                    d = (prev[i].d + 2.0 * d + next[i].d) * 0.25;
                }
                vx *= 0.52;
                vy *= 0.52;
            } else if icon == 2 && (REFLECTION_START..REFLECTION_START + 200).contains(&i) {
                vy += 54.0 + 20.0 * jitter(i);
            }
            if reduced_motion {
                vx = 0.0;
                vy = 0.0;
            }
            *dst = KoiState::simple(p.x, p.y, vx, vy, d, p.z, tone);
        }
    }
}

fn scene(icon: usize, tick: usize, frame: &mut [Sample]) {
    let t = tick as f64 / 60.0;
    let f = TAU * t / 6.0;
    match icon {
        0 => twins(f, frame),
        1 => fountain(t, f, frame),
        _ => lantern(f, frame),
    }
    let drift = if icon == 0 { 0.14 } else { 0.23 };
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

fn angle(time: f64) -> f64 {
    let x = 6.0 * fract(time / 6.0);
    let mut degrees =
        -21.0 + 13.0 * ramp(x, 0.08, 2.4) + 12.0 * ramp(x, 2.1, 2.94) + 36.0 * ramp(x, 2.73, 3.85)
            - 61.0 * ramp(x, 4.39, 5.21);
    let u = (x - 5.10).max(0.0);
    degrees -= 5.0
        * ramp(x, 4.92, 5.10)
        * (-4.5 * u).exp()
        * ((15.0 * u).cos() + 0.3 * (15.0 * u).sin())
        * ramp(x, 6.0, 5.72);
    degrees * TAU / 360.0
}
fn tube(a: f64, l: f64, u: f64, w: f64) -> V {
    let r = l * a.cos() + u * a.sin();
    V::new(
        2.0 - 0.918 * r + 0.396 * w,
        2.0 + l * a.sin() - u * a.cos(),
        0.396 * r + 0.918 * w,
    )
}
fn view(mut p: V) -> V {
    rotate(&mut p.y, &mut p.z, -0.226);
    p
}
fn fountain(t: f64, f: f64, frame: &mut [Sample]) {
    let a = angle(t);
    let mut i = 0;
    let mut put = |p, d, tone| {
        frame[i] = dust(view(p), d, tone, i);
        i += 1;
    };
    // The diagonal cut exposes the inner wall above the water.
    for j in 0..660 {
        let (v, u) = (az(j) + 0.34 * jitter(j + 183)).sin_cos();
        let mut r = 8.6 + 1.1 * jitter(j);
        let lip = 39.0 - 6.8 * u;
        let mut l = mix(-45.0, lip, q(j));
        let sun = 0.16 + 0.8 * sq(sat(0.76 * u + 0.57 * v)) + 0.55 * u.abs().powf(5.0);
        let mut d =
            (0.22 + 0.53 * sun) * (0.58 + 0.8 * rand1(j + 43)) * if v < -0.26 { 0.34 } else { 1.0 };
        let mut tone = if u > 0.64 {
            2
        } else if v > 0.1 {
            1
        } else {
            0
        };
        if (430..540).contains(&j) {
            l = [-38.0, 1.0, 24.0][(j - 430) % 3] + 1.45 * jitter(j + 413);
            r += 1.0;
            d = 0.45 + 0.43 * sun;
            tone = 2;
        } else if j >= 540 {
            let rim = j < 617;
            l = lip
                - if rim {
                    0.85 * rand1(j)
                } else {
                    1.0 + rand1(j) * 6.0
                };
            r = if rim { 7.0 + 1.74 * q(j) } else { 6.85 };
            d = if rim {
                0.71 + 0.38 * sun
            } else {
                0.045 + 0.08 * sun
            };
            tone = if rim { 2 } else { 0 };
        }
        put(tube(a, l, r * u, r * v), d, tone);
    }
    for j in 0..176 {
        let b = az(j) + 0.56 * jitter(j + 11);
        let mut r = 4.65 + jitter(j);
        let mut l = q(j);
        if j >= 123 {
            l = if j < 147 { 0.19 } else { 1.0 };
            r += if j < 147 { 0.8 } else { -0.9 * q(j) };
        }
        let p = V::new(
            -53.0 + 19.0 * l + 1.6 * b.sin(),
            -48.0 + 4.0 * l + r * b.cos(),
            -8.0 + 11.0 * l + r * b.sin(),
        );
        put(
            p,
            (0.35 + 0.41 * sq(b.cos())) * if j >= 123 { 1.24 } else { 1.0 },
            if j >= 123 { 2 } else { 1 },
        );
    }
    // Two posts hold the rocker. A third supports the spout.
    for j in 0..322 {
        let (v, u) = (TAU * rand1(j + 2700)).sin_cos();
        let r = 3.7 * rand1(j + 3300).sqrt();
        let side = if j % 2 == 1 { 1.0 } else { -1.0 };
        let (p, d) = if j < 156 {
            let h = -6.0 + (POND + 6.0) * ((j / 2) as f64 + 0.5 + jitter(j + 4500)) / 78.0;
            let p = V::new(2.0 + 5.2 * side + r * u, h, 12.05 * side + r * v);
            let mut d = (0.11 + 0.17 * rand1(j + 922)) * if side < 0.0 { 0.65 } else { 1.0 };
            if (h - 32.0).abs() < 1.5 {
                d *= 2.0;
            }
            (p, d)
        } else if j < 274 {
            let h = -48.0 + (POND + 48.0) * ((j - 156) as f64 + 0.5 + jitter(j + 4500)) / 118.0;
            let p = V::new(-49.0 + 0.72 * r * u, h, -9.0 + 0.72 * r * v);
            let mut d = 0.13 + 0.14 * rand1(j + 922);
            if (h + 21.0).abs() < 1.6 || (h - 17.0).abs() < 1.6 {
                d *= 2.0;
            }
            (p, d)
        } else {
            let w = if j < 292 {
                mix(-17.0, 17.0, q(j))
            } else {
                18.0
            };
            (
                V::new(2.0 + 0.396 * w + 3.4 * u, 2.0 + 3.4 * v, 0.918 * w),
                0.24 + 0.33 * sq(u) + 0.14 * v + 0.36,
            )
        };
        put(p, d, if j >= 274 { 2 } else { 0 });
    }
    for j in 0..96 {
        let b = az(j);
        let u = q(j);
        let r = (1.0 - u.powf(4.0)).sqrt() * (1.0 + 0.09 * (5.0 * b + u).cos());
        let p = V::new(
            37.0 + 20.0 * b.cos() * r,
            POND - 21.0 * u.powf(0.30) + 2.0 * jitter(j + 340),
            -16.0 + 10.0 * b.sin() * r,
        );
        put(
            p,
            (0.045 + 0.14 * u * u) * (0.35 + rand1(j + 81)),
            u8::from(u > 0.81),
        );
    }
    let target = 2.0 + 33.0 * a.tan() - 2.0 / a.cos();
    for j in 0..84 {
        let age = fract(7.0 * t / 6.0 + rand1(j + 960));
        let k = (age / 0.55).min(1.0);
        let u = if age < 0.55 {
            0.21 * k + 0.79 * k * k
        } else {
            1.0 - ease((age - 0.55) / 0.45)
        };
        let p = V::new(
            -33.0 + 5.5 * u.sqrt() + (2.0 + 2.0 * u) * jitter(j + 563),
            mix(-42.0, target, u),
            3.0 + 9.0 * u + 3.0 * jitter(j + 45),
        );
        let d = if age < 0.55 {
            (0.08 + 0.53 * sq(rand1(j + 16))) * ramp(age, 0.55, 0.51)
        } else {
            0.0
        };
        put(p, d, 2);
    }
    // Each bead crosses the low lip, hits the pond and returns in darkness.
    for j in 0..226 {
        let emit = 3.27 + 1.10 * q(j);
        let age = t - emit;
        let w = 8.0 * jitter(j);
        let l = 25.0 + 20.0 * jitter(j + 79);
        let (p, d) = if age < 0.0 {
            let fill = ramp(t, 0.05, emit - 0.24);
            let u = -4.9 + 9.4 * fill + 1.5 * jitter(j + 18);
            let launch = ramp(age, -0.35, 0.0);
            let p = between(tube(a, l, u, w), tube(a, 43.0, -5.7, w * 0.65), launch);
            (
                p,
                (0.009 + 0.18 * fill) * (0.6 + 0.63 * rand1(j + 1)) + 0.18 * launch,
            )
        } else {
            let exit = tube(angle(emit), 43.0, -5.7, w * 0.65);
            let run = 15.0 + 4.0 * rand1(j + 22);
            let flight = ((25.0 + 950.0 * (POND - exit.y)).sqrt() - 5.0) / 475.0;
            let k = age.min(flight);
            let mut p = exit.add(V::new(
                -run * k / flight,
                5.0 * k + 237.5 * k * k,
                5.0 * k / flight,
            ));
            let splash = sat((age - flight) / 0.38);
            p = p.add(V::new(
                6.0 * az(j).cos() * splash,
                -(8.0 + 17.0 * rand1(j)) * splash * (1.0 - splash),
                9.0 * az(j).sin() * splash,
            ));
            let mut d = (0.28 + 0.48 * rand1(j)) * ramp(splash, 1.0, 0.02);
            p = between(
                p,
                tube(a, l, -4.9 + 1.5 * jitter(j + 18), w),
                ramp(t, 5.27, 6.0),
            );
            d += 0.009 * (0.6 + 0.63 * rand1(j + 1)) * ramp(t, 5.65, 6.0);
            (p, d)
        };
        put(p, d, 2);
    }
    for j in 0..228 {
        let b = az(j);
        let (p, energy) = if j < 88 {
            let r = 46.0 + 8.0 * jitter(j) + 1.3 * (3.0 * b + f).sin();
            (
                V::new(
                    r * b.cos(),
                    POND + 0.6 * (4.0 * b - f).cos(),
                    r * 0.77 * b.sin(),
                ),
                0.07 + 0.15 * sq((b * 3.0 + 2.0 * f).cos()),
            )
        } else {
            let k = j % 3;
            let age = 6.0 * fract((t - [3.60, 4.04, 5.10][k]) / 6.0);
            let u = sat(age / 1.56);
            let r = 2.0
                + if k == 2 { 19.0 } else { 15.0 } * (1.0 - sq(1.0 - u)) * ramp(age, 2.0, 1.55)
                + 1.8 * jitter(j);
            let p = V::new(
                if k == 2 { 36.0 } else { -41.0 } + r * b.cos(),
                POND + 0.4 * (3.0 * b + f).cos(),
                if k == 2 { -15.0 } else { 17.0 } + 1.26 * r * b.sin(),
            );
            (
                p,
                ramp(u, 0.0, 0.07) * sq(1.0 - u) * (0.53 + 1.19 * sq((b * 2.0 + f).cos())),
            )
        };
        put(p, energy, 1);
    }
}

fn square(side: usize, u: f64, y: f64, r: f64) -> V {
    let mut p = V::new(u * r, y, r);
    rotate(&mut p.x, &mut p.z, side as f64 * TAU / 4.0);
    p
}

fn lantern(f: f64, frame: &mut [Sample]) {
    let yaw = 0.56 + 0.17 * (f - 0.62).sin();
    let bob = 1.55 * (2.0 * f + 0.45).sin() + 0.43 * (3.0 * f).sin();
    let drift = 3.05 * f.sin();
    let breath = 0.5 + 0.5 * (2.0 * f - 0.8).sin();
    let flame = 0.83
        + 0.37 * breath
        + 0.073 * (11.0 * f).sin()
        + 0.046 * (17.0 * f).cos()
        + 0.034 * (25.0 * f).sin();
    let float_on_pond = |mut p: V| {
        rotate(&mut p.x, &mut p.z, yaw);
        p.y -= 18.0;
        rotate(
            &mut p.y,
            &mut p.z,
            0.031 * f.cos() + 0.018 * (3.0 * f).sin(),
        );
        rotate(
            &mut p.x,
            &mut p.y,
            0.036 * (2.0 * f).sin() + 0.015 * (3.0 * f).cos(),
        );
        view(p.add(V::new(drift, 18.0 + bob, 2.5 * f.cos())))
    };
    let mut i = 0;
    let mut put = |p, d, tone| {
        frame[i] = dust(p, d, tone, i);
        i += 1;
    };
    // Light passes through the paper on each side of the lantern.
    for j in 0..620 {
        let (side, cell, cols, rows, transmission) = match j {
            0..300 => (0, j, 15, 20.0, 1.0),
            300..552 => (3, j - 300, 14, 18.0, 0.90),
            _ => (1 + j % 2, (j - 552) / 2, 5, 7.0, 0.29),
        };
        let seed = 1000 * side + cell;
        let u = 1.94 * (((cell % cols) as f64 + rand1(seed)) / cols as f64 - 0.5);
        let y = -36.0 + 48.0 * ((cell / cols) as f64 + rand1(seed + 500)) / rows;
        let r = 18.6 + 0.58 * jitter(j) + 0.24 * (12.0 * u + side as f64).cos();
        let p = square(side, u, y, r);
        let d2 = sq(p.x - 2.0 * (5.0 * f).sin()) + sq(p.z) + sq((y + 8.0) * 0.88);
        let warmth = (-d2 / 1150.0).exp();
        let grain = 0.62 + 0.68 * rand1(j + 137);
        put(
            float_on_pond(p),
            (0.13 + 1.05 * warmth * flame) * grain * transmission,
            0,
        );
    }
    for j in 0..204 {
        let side = j % 4;
        let (y, u) = if j >= 132 {
            (
                if j % 8 < 4 { -35.0 } else { 10.0 } + 1.3 * jitter(j),
                q(j) * 2.0 - 1.0,
            )
        } else {
            (mix(-39.0, 13.0, q(j)), 0.995 + 0.066 * jitter(j))
        };
        let p = square(side, u, y, 19.55 + jitter(j + 88));
        put(
            float_on_pond(p),
            (0.32 + 0.47 * rand1(j)) * if side == 2 { 0.26 } else { 1.0 },
            1,
        );
    }
    for j in 0..260 {
        let u = 2.0 * q(j) - 1.0;
        let h = fract(j as f64 * 0.754877666);
        let r = if j < 168 {
            27.6 + 1.25 * jitter(j)
        } else {
            mix(19.0, 28.0, h)
        };
        let y = if j < 168 {
            mix(12.0, 19.0, h)
        } else {
            12.0 + jitter(j)
        };
        let light =
            (0.23 + 0.5 * sq((0.46 * (y - 12.0)).cos())) * if j % 4 == 2 { 0.25 } else { 1.0 };
        put(
            float_on_pond(square(j % 4, u, y, r)),
            light,
            if j >= 168 || y < 13.0 { 2 } else { 0 },
        );
    }
    for j in 0..210 {
        let u = 2.0 * q(j) - 1.0;
        let h = if j < 98 {
            1.0
        } else {
            fract(j as f64 * 0.754877666)
        };
        let r = 12.0 + 14.0 * h + 1.36 * jitter(j);
        let y = -45.0 + 7.0 * (1.0 - sq(1.0 - h)) - 4.8 * u.powf(4.0) * h + 1.5 * jitter(j + 76);
        put(
            float_on_pond(square(j % 4, u, y, r)),
            (0.28 + 0.48 * h) * if j % 4 == 2 { 0.38 } else { 1.0 },
            if j < 98 { 2 } else { 1 },
        );
    }
    for j in 0..150 {
        let u = q(j).powf(1.45);
        let b = az(j);
        let radial = rand1(j + 890).sqrt();
        let r = 9.6 * (1.0 - sq(2.0 * u - 1.0)).sqrt() * (1.0 - 0.78 * u) * radial;
        let tip = u * u * (3.0 * (f * 5.0).sin() + 2.0 * (9.0 * f).cos());
        let p = V::new(
            tip + r * b.cos(),
            6.0 - u * (29.0 + 3.0 * (7.0 * f).sin() + 1.5 * (11.0 * f).cos()),
            r * b.sin(),
        );
        put(
            float_on_pond(p),
            flame * (0.55 + 0.58 * rand1(j)) * (1.0 - 0.38 * u) * (1.0 + 0.8 * (1.0 - radial)),
            2,
        );
    }
    for j in 0..200 {
        let u = (j as f64 + rand1(j + 66)) / 200.0;
        let x = 42.0 * jitter(j + 350) * (1.0 - 0.50 * u);
        let wave =
            (4.0 * f - 24.0 * u + 0.07 * x).sin() + 0.52 * (3.0 * f + 38.0 * u - 0.1 * x).cos();
        let y = 25.0 + bob * 0.75 + 30.0 * u + 1.6 * wave + 2.5 * jitter(j + 711);
        let p = V::new(drift + x + wave * (2.0 + 3.0 * u), y, 5.0);
        let light = (0.07 + 0.48 * sq((13.0 * u - 2.0 * f + 0.04 * x).cos()))
            * flame
            * (1.0 - 0.88 * u)
            * (0.36 + rand1(j));
        put(p, light, 1);
    }
    for j in 200..320 {
        let b = az(j) + 0.04 * (f + az(j) * 5.0).sin();
        let r = if j % 2 == 1 { 39.0 } else { 51.0 }
            + 2.2 * (3.0 * b + 2.0 * f).sin()
            + 2.4 * jitter(j);
        let p = view(V::new(
            drift + r * b.cos(),
            20.0 + 0.72 * (f + 4.0 * b).sin(),
            r * b.sin(),
        ));
        let light =
            (0.034 + 0.16 * sq((4.0 * b + 2.0 * f).cos())) * if j % 2 == 1 { 1.0 } else { 0.6 };
        put(p, light, 0);
    }
    for j in 0..28 {
        let age = fract(f / TAU + q(j));
        let u = if age < 0.81 {
            age / 0.81
        } else {
            1.0 - ease((age - 0.81) / 0.19)
        };
        let p = V::new(
            drift + 69.0 * jitter(j + 31) + 5.0 * (f * 2.0 + az(j)).sin(),
            if j < 10 {
                -39.0 - 20.0 * u
            } else {
                8.0 - 64.0 * u
            },
            14.0 * az(j).cos(),
        );
        let light = if age < 0.81 {
            (if j < 10 { 0.42 } else { 0.55 }) * sq((TAU * 0.5 * u).sin()) * (0.28 + rand1(j + 501))
        } else {
            0.0
        };
        put(p, light, 2);
    }
}
