//! The waiting koi rises to the surface. The error vortex sinks below it.
use super::common::*;
use std::sync::OnceLock;

const TICKS: usize = 360;
const SURFACE: f64 = -43.0;
const SCALE: f64 = 0.842;

struct Waiting {
    water: [Option<usize>; COUNT],
    contact: usize,
    snout: f64,
    warm: Vec<KoiState>,
    last: Vec<KoiState>,
}

fn waiting() -> &'static Waiting {
    static WAITING: OnceLock<Waiting> = OnceLock::new();
    WAITING.get_or_init(|| {
        let fish = &base_sculpture().fish;
        let mut pool: Vec<_> = fish
            .iter()
            .enumerate()
            .filter_map(|(i, g)| {
                (g.part == Part::Body
                    || (matches!(g.part, Part::Tail | Part::Fan | Part::Dorsal)
                        && g.v > 0.04
                        && g.v < 0.95
                        && g.u < 0.91))
                    .then_some(i)
            })
            .collect();
        pool.sort_by(|&a, &b| noise_hash(a as u32 + 532).total_cmp(&noise_hash(b as u32 + 532)));
        let mut water = [None; COUNT];
        for (j, i) in (COUNT - AURA..COUNT).chain(pool).take(432).enumerate() {
            water[i] = Some(j);
        }
        let mut warm = vec![KoiState::default(); COUNT];
        for n in 0..TICKS {
            step_springs(&mut warm, &water, TAU * n as f64 / TICKS as f64);
        }
        // Frame zero takes its velocity from the visible cycle's final tick.
        // Its phase differs from the warm cycle by one turn, including rounding.
        let mut last = warm.clone();
        let mut contact = None;
        for n in 0..TICKS {
            let motion = Motion::new(phase(n));
            for (i, g) in fish.iter().enumerate() {
                if water[i].is_some() {
                    continue;
                }
                let r = &mut last[i];
                spring_position(r, i, g.part, motion.project(g), motion.t);
                if contact.is_none() && g.part == Part::Lip && SCALE * r.y - SURFACE < 13.0 {
                    contact = Some((n, SCALE * r.x));
                }
            }
        }
        let (contact, snout) = contact.expect("The locked koi reaches the water within one cycle");
        Waiting {
            water,
            contact,
            snout,
            warm,
            last,
        }
    })
}

fn phase(n: usize) -> f64 {
    TAU * (n + TICKS) as f64 / TICKS as f64
}

struct Motion {
    t: f64,
    wave: f64,
    pitch: f64,
    bank: f64,
    turn: f64,
    center: V,
}

impl Motion {
    fn new(t: f64) -> Self {
        let lift = 0.5 - 0.5 * (t + 0.12 * (1.0 - t.cos())).cos();
        let pitch = (10.0 + 18.0 * lift) * TAU / 360.0 - 0.045 - 0.014 * (t + 0.4).sin();
        Self {
            t,
            wave: 2.0 * t + 0.48 * t.sin(),
            pitch: pitch + 0.045 + 0.014 * (t + 0.4).sin(),
            bank: 0.105 + 0.045 * (t - 0.8).sin() + 0.034 * t.cos(),
            turn: 0.048 * (t + 0.3).sin() - 0.164,
            center: V::new(1.0 + 1.5 * t.cos(), 13.0 - 28.5 * lift, 0.0),
        }
    }

    #[inline(always)]
    fn project(&self, g: &Grain) -> V {
        let Grain {
            mut p, part, u, v, ..
        } = *g;
        let x = p.x;
        let rear = sat((x + 24.0) / 84.0);
        let w = self.wave;
        let beat = w - 0.077 * x;
        match part {
            Part::Tail => {
                p.y += (p.y - 1.0) * u * (0.105 * (beat - 0.7).sin());
                p.z += u * u * (3.0 * (beat - 0.9).sin());
            }
            Part::Fan | Part::Pelvic => {
                let side = if p.z > 0.0 { 1.0 } else { -1.0 };
                let a = w - 0.85 * u + side * 0.45;
                p.y += u * (2.6 * a.sin());
                p.x += u * (3.1 * a.cos());
                p.z += side * u * (4.0 * a.cos());
            }
            Part::Dorsal => {
                p.y += (p.y + 11.0) * (0.12 * beat.sin());
                p.z += 2.2 * u * (beat - 0.6).sin();
            }
            Part::Barbel => {
                p.y += u * (1.32 * (w - 2.0 * u + v).sin() + 0.66 * (self.t - u).cos());
                p.x += u * 0.9 * (w - 2.0 * u + v).cos();
            }
            _ => {}
        }
        p.z += sq(rear) * (8.6 * beat.sin()) + 0.73 * (w + 0.6).sin() * sat((-x - 14.0) / 38.0);
        p.y += sq(rear) * (5.5 * (beat + 0.73).sin()) + 0.32 * beat.sin();
        rotate(&mut p.y, &mut p.z, self.bank);
        rotate(&mut p.x, &mut p.y, self.pitch);
        rotate(&mut p.x, &mut p.z, self.turn + 0.014 * w.sin());
        p = p.add(self.center);
        let persp = 320.0 / (320.0 - p.z);
        V::new(p.x * persp, p.y * persp, p.z)
    }
}

#[inline]
fn spring_position(r: &mut KoiState, i: usize, part: Part, p: V, t: f64) {
    let gather = if part == Part::Eye { 0.948 } else { 0.75 };
    let b = salt(i as u32);
    let (s, c) = (t + TAU * b).sin_cos();
    let drift = (1.0 - gather) * (1.0 + 0.65 * b);
    let w = mix(20.0 + 14.0 * b, 42.0, gather);
    spring_step_1d(&mut r.x, &mut r.vx, p.x + drift * c, w);
    spring_step_1d(&mut r.y, &mut r.vy, p.y + drift * s, w);
}

fn step_springs(s: &mut [KoiState], water: &[Option<usize>; COUNT], t: f64) {
    let fish = &base_sculpture().fish;
    let motion = Motion::new(t);
    let mut depth = [-100.0_f64; 4096];
    let mut goals = [(V::default(), 0); COUNT - AURA];
    // Body grains reassigned to the surface still occlude the fish.
    for (goal, g) in goals.iter_mut().zip(fish) {
        let p = motion.project(g);
        let j = (p.x * 0.5 + 32.0).clamp(1.0, 62.0) as usize
            + 64 * (p.y * 0.5 + 32.0).clamp(1.0, 62.0) as usize;
        depth[j] = depth[j].max(p.z);
        *goal = (p, j);
    }
    for (i, (p, j)) in goals.into_iter().enumerate() {
        if water[i].is_some() {
            continue;
        }
        let g = fish[i];
        let mut d = g.power * (1.0 + p.z * 0.02).clamp(0.32, 1.9);
        d *= match g.part {
            Part::Tail => 0.48 + 0.52 * ramp(g.u, 0.0, 0.38),
            Part::Fan => 1.12 + 0.24 * g.u,
            Part::Eye => 0.015 + 0.985 * ease(0.5 + 0.7 * g.v * motion.turn.cos()),
            _ => 1.0,
        };
        let front = depth[j]
            .max(depth[j - 1])
            .max(depth[j + 1])
            .max(depth[j - 64])
            .max(depth[j + 64]);
        d *= 1.0 - 0.87 * ease((front - p.z - 2.0) / 13.0);
        let r = &mut s[i];
        spring_position(r, i, g.part, p, t);
        let h = (i as u32).wrapping_mul(2654435761);
        let gain = if h % 100 < 14 {
            0.9 + 0.52
                * ((if h & 256 != 0 { 2.0 } else { 1.0 }) * t + TAU * salt(i as u32) * 0.25).sin()
        } else {
            0.95
        };
        r.d += 0.28 * (d * gain - r.d);
        r.z += 0.28 * (p.z / 48.0 - r.z);
    }
}

fn beacon(j: usize, t: f64, since: f64, snout: f64) -> KoiState {
    let h = noise_hash(j as u32 + 480);
    let k = noise_hash(j as u32 + 30);
    let b = noise_hash(j as u32 + 860);
    let (x, y, z, d) = if j < 152 {
        let r = 56.0 * h.sqrt();
        let a = TAU * k + 0.055 * (t + TAU * b).sin();
        let x = r * a.cos();
        let z = r * a.sin();
        let y = 0.092 * z + 0.55 * (0.19 * x + 2.0 * t + 0.07 * z).sin() + 0.5 * (b - 0.5);
        let d = (0.036 + 0.19 * b)
            * (0.3 + 0.7 * sq((0.14 * x + 0.12 * z - t).cos()))
            * (1.0 - 0.68 * h);
        (x, y, z, d)
    } else if j < 312 {
        let wave = ((j - 152) / 80) as f64;
        let age = sat((since - 24.0 * wave) / 150.0);
        let r = 3.0 + 88.0 * age * (1.48 - 0.48 * age) * (1.0 - ease((since - 174.0) / 62.0));
        let a = (((j - 152) % 80) as f64 + h - 40.0) / 40.0 * (TAU / 4.0 + (15.0 / r).atan());
        let x = snout + r * a.cos() + 0.5 * (k - 0.5);
        let z = r * a.sin();
        let y = 0.108 * z + 0.46 * (b - 0.5) + 0.28 * (4.0 * a + t).sin();
        let d = (0.12 + 0.23 * k)
            * ramp(age, 0.0, 0.31)
            * ramp(age, 1.0, 0.49)
            * ramp(x.hypot(z), 60.0, 49.0)
            * (0.4 + 0.6 * sq((2.0 * a + 0.55 + t).sin()))
            * (1.0 - 0.3 * wave)
            * (0.62 + 0.38 * a.sin().abs());
        (x, y, z, d)
    } else if j < 356 {
        let pulse =
            bell(since - 24.0, 47.0) * ramp(since, -110.0, -70.0) * ramp(since, 170.0, 120.0);
        let a = TAU * k + 0.23 * (t + TAU * b).sin();
        let x = snout + 5.0 + 20.0 * h.sqrt() * a.cos();
        let z = 14.0 * h.sqrt() * a.sin();
        let y = 0.10 * z + 1.25 * (b - 0.5) + 0.45 * (2.0 * t + 0.32 * x).sin();
        let d = (0.26 + 0.19 * pulse) * (0.3 + 0.7 * b) * (1.0 - 0.68 * h);
        (x, y, z, d)
    } else {
        let ray = ((j - 356) / 19) as f64;
        let u = (((j - 356) % 19) as f64 + h) / 19.0;
        let swaying = (t + ray * 1.7).sin();
        let x = snout - 7.0
            + 7.0 * ray
            + u * (2.6 * ray + 2.0 + 2.0 * swaying)
            + (k - 0.5) * (0.85 + 2.0 * u);
        let z = 7.0 * (b - 0.5) - 5.0;
        let y = 1.0 + u * (23.0 + 4.0 * swaying) + 0.1 * z;
        let d = (0.075 + 0.045 * b) * sq(1.0 - u) * (0.8 + 0.2 * (2.0 * t + ray + u * 5.0).sin());
        (x, y, z, d)
    };
    KoiState::simple(
        x,
        SURFACE + y,
        0.0,
        0.0,
        d,
        z / 60.0,
        if j < 312 { 1 } else { 2 },
    )
}

fn waiting_frame(n: usize, s: &mut [KoiState], frame: &mut [KoiState]) {
    let w = waiting();
    let t = phase(n);
    if n == 0 {
        s.copy_from_slice(&w.warm);
    }
    step_springs(s, &w.water, t);
    waiting_pose(n, s, frame);
}

fn waiting_pose(n: usize, s: &[KoiState], frame: &mut [KoiState]) {
    let w = waiting();
    let t = phase(n);
    let since = ((n + TICKS - w.contact + 120) % TICKS) as f64 - 120.0;
    let fish = &base_sculpture().fish;
    for (i, dst) in frame.iter_mut().enumerate() {
        if let Some(j) = w.water[i] {
            *dst = beacon(j, t, since, w.snout);
            continue;
        }
        let g = fish[i];
        let mut r = s[i];
        let high = if g.part == Part::Dorsal {
            1.0
        } else {
            ramp(g.p.y, 2.0, -9.0)
        };
        let caustic = bell(
            g.p.x + 31.0 + 17.0 * (2.0 * t + 0.45).cos() + g.p.y * 0.55,
            10.0,
        );
        let wash = (1.0 + (0.06 + 0.21 * sq((t + 0.32).cos())) * high * (0.17 + caustic)).min(1.15);
        let front = if matches!(g.part, Part::Body | Part::Arch | Part::Fan) {
            ramp(g.p.x, 6.0, -26.0)
        } else {
            0.0
        };
        r.d *= (0.79 - 0.25 * front) * wash;
        if g.part == Part::Eye && g.u == 1.0 {
            r.y += 1.22;
        }
        *dst = KoiState::simple(SCALE * r.x, SCALE * r.y, 0.0, 0.0, r.d, r.z * SCALE, g.tone);
    }
}

fn vortex(i: usize, t: f64, shade: &mut f64) -> KoiState {
    let deep = ease((0.5 - 0.5 * t.cos()) * 1.23);
    let pull = 0.5 - 0.5 * (t + 0.38).cos();
    let spin = t - 0.68 * t.sin();
    let h = noise_hash(i as u32 + 575);
    let b = noise_hash(i as u32 + 960);
    let c = noise_hash(i as u32 + 398);
    let w = b + c - 1.0;
    let (r, a, mut y, mut d) = if i < 292 {
        let band = (i % 2) as f64;
        let a = TAU * h + spin;
        let r = 51.4 - 4.8 * band
            + 2.5 * (2.0 * b - 1.0)
            + 1.2 * (a * 3.0 - t).sin()
            + 1.95 * t.sin() * (t + 0.4).sin();
        let y = 0.72 * w + 0.9 * (2.0 * a + t).sin();
        let d = (0.25 + 0.47 * h)
            * (0.13 + 0.87 * sq((2.0 * a - t + 0.52 * band).cos()))
            * (1.0 - 0.3 * deep);
        *shade = 0.0;
        (r, a, y, d)
    } else if i < 1260 {
        let j = i - 292;
        let arm = (j % 4) as f64;
        let u = ((j / 4) as f64 + 0.5) / 242.0;
        let q = u + 0.085 * pull * (TAU * 0.5 * u).sin() + 0.016 * (2.0 * t + 4.0 * u).sin();
        let sweep = 49.5 - 35.0 * q + 1.25 * (8.0 * q + t + arm).sin();
        let r = mix(
            43.2 - 9.25 * arm + 0.92 * (TAU * u * 2.0 + t + arm).sin(),
            sweep,
            deep,
        ) + 4.1 * w;
        let winding = (50.0 / sweep).ln();
        let a = arm * TAU / 4.0
            + spin
            + mix(TAU * u, 3.32 * winding, deep)
            + 0.177 * w
            + 0.035 * (5.0 * t + arm).sin();
        let y = (0.95 + 1.5 * deep) * w
            + (0.95 + deep) * (2.0 * a - 3.0 * q + t).sin()
            + (1.7 + 9.8 * deep) * q.powf(3.0);
        let crest = bell(w, 0.38);
        let d = (0.33 + 0.67 * h)
            * (0.32 + 0.75 * crest)
            * (0.66 + 0.34 * (10.0 * u + arm * 2.0 - t).sin());
        *shade = 0.32 + 0.45 * q;
        (r, a, y, d)
    } else {
        let drop = i >= 1688;
        let drag = if drop { 0.07 + 0.045 * h } else { 0.0 };
        let depth = ease(1.23 * (0.5 - 0.5 * (t - drag).cos()));
        if i >= 1772 {
            let u = fract(h + t / TAU);
            let y = 7.0 + depth * (71.0 + 28.0 * (u - ease((u - 0.82) / 0.18)));
            let d = depth * (0.55 + 1.1 * b) * ramp(u, 0.0, 0.14) * ramp(u, 0.82, 0.51);
            *shade = 0.05;
            (3.0 + 10.0 * b, TAU * c + t, y, d)
        } else {
            let j = i - 1260;
            let age = fract(
                (j as f64 + h) / if drop { 104.0 } else { 428.0 }
                    + spin / TAU
                    + 0.04 * (t - 0.78).sin(),
            );
            let u = sat(age / 0.82) - ease((age - 0.82) / 0.18);
            let twist = (0.43 + 1.47 * depth) * (1.0 + 5.0 * u).ln() + (1.3 + 4.6 * depth) * u;
            let mut r = (16.4 - 12.8 * u.powf(0.71)) * (0.95 + 0.18 * (6.0 * u - t).sin())
                + 1.8 * (2.0 * b - 1.0);
            let a = (j % 9) as f64 * TAU / 9.0
                + TAU * noise_hash(i as u32 + 177)
                + spin
                + 3.2
                + 0.60 * twist;
            let y = (1.2 + 8.2 * depth) + (6.0 + 60.0 * depth) * u + 1.8 * w;
            let fade = ramp(age, 0.0, 0.095) * ramp(age, 0.82, 0.68);
            let mut d = fade * (0.32 + 0.74 * h) * (0.18 + 1.1 * depth) * (0.97 - 0.24 * u);
            if drop {
                r += 1.8 + 4.2 * b;
                d *= 0.55 + 1.25 * c.powf(4.0);
            }
            *shade = if drop { 0.05 } else { 0.48 + 0.4 * u };
            (r, a, y, d)
        }
    };
    let mut x = r * a.cos();
    let mut z = r * a.sin();
    let column = y.min(67.0);
    x += deep * sq(column / 67.0) * (5.8 * (0.077 * column - t).sin() - 2.1);
    rotate(&mut y, &mut z, -35.0 * TAU / 360.0);
    let p = 365.0 / (365.0 - z);
    let near = sat(0.5 + z / 72.0);
    d *= (0.46 + 0.73 * near) * (0.82 + 0.18 * (a * 2.0 + t).sin());
    KoiState::simple(
        x * p,
        (-3.0 - 14.8 * deep) + y * p,
        0.0,
        0.0,
        d,
        z / 48.0,
        (i % 3) as u8,
    )
}

fn error_frame(n: usize, frame: &mut [KoiState]) {
    let t = TAU * n as f64 / TICKS as f64;
    for (i, p) in frame.iter_mut().enumerate() {
        let mut shade = 0.0;
        *p = vortex(i, t, &mut shade);
        p.shade = shade as f32;
        if i >= 1688 {
            p.mode = MODE_EMBER_DROP;
        }
    }
}

#[derive(Clone, Copy, PartialEq)]
enum Scene {
    Waiting,
    Error,
}

pub struct WaitingErrorState {
    scene: Option<Scene>,
    tick: usize,
    springs: Vec<KoiState>,
    frames: [Vec<KoiState>; 3],
}

impl WaitingErrorState {
    pub fn new() -> Self {
        Self {
            scene: None,
            tick: 0,
            springs: vec![KoiState::default(); COUNT],
            frames: std::array::from_fn(|_| vec![KoiState::default(); COUNT]),
        }
    }

    #[allow(dead_code)]
    pub fn reset(&mut self) {
        self.scene = None;
    }

    pub fn step_waiting(&mut self, reduced_motion: bool, out: &mut [KoiState; COUNT]) {
        self.step(Scene::Waiting, reduced_motion, out);
    }

    pub fn step_error(&mut self, reduced_motion: bool, out: &mut [KoiState; COUNT]) -> f32 {
        self.step(Scene::Error, reduced_motion, out);
        let t = TAU * self.tick as f64 / TICKS as f64;
        (0.55 + 0.45 * ease((0.5 - 0.5 * t.cos()) * 1.23)) as f32
    }

    fn step(&mut self, scene: Scene, reduced_motion: bool, out: &mut [KoiState; COUNT]) {
        let mut generate = |n, frame: &mut [KoiState]| match scene {
            Scene::Waiting => waiting_frame(n, &mut self.springs, frame),
            Scene::Error => error_frame(n, frame),
        };
        if self.scene != Some(scene) {
            self.scene = Some(scene);
            self.tick = 0;
            let [prev, now, next] = &mut self.frames;
            if scene == Scene::Waiting {
                waiting_pose(TICKS - 1, &waiting().last, prev);
            } else {
                error_frame(TICKS - 1, prev);
            }
            generate(0, now);
            generate(1, next);
        } else if !reduced_motion {
            self.tick = (self.tick + 1) % TICKS;
            self.frames.rotate_left(1);
            generate((self.tick + 1) % TICKS, &mut self.frames[2]);
        }
        let [prev, now, next] = &self.frames;
        out.copy_from_slice(now);
        if reduced_motion {
            return;
        }
        for (i, p) in out.iter_mut().enumerate() {
            p.vx = 30.0 * (next[i].x - prev[i].x);
            p.vy = 30.0 * (next[i].y - prev[i].y);
            if scene == Scene::Error {
                if i >= 1260 {
                    let limit = 1.0 / (p.vx.hypot(p.vy) / 36.0).max(1.0);
                    p.vx *= limit;
                    p.vy *= limit;
                }
                p.d /= 1.0 + 0.42 * sat((p.vx.hypot(p.vy) - 18.0) / 145.0);
            }
        }
    }
}
