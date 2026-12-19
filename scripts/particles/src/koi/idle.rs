//! The resting koi follows a 37-second cycle with a twirl, a glint and a fin flare.
use super::common::*;
use std::sync::OnceLock;

#[derive(Clone, Copy, Debug)]
pub struct IdleMotion {
    pub twirl: i32,
    pub phase: f64,
    pub wave: f64,
    pub turn: f64,
    pub bank: f64,
    pub pitch: f64,
    pub stroke: f64,
    pub kick: f64,
    pub coil: f64,
    pub flare: f64,
    pub sway: f64,
    pub glint: f64,
    pub travel: f64,
    pub glow: f64,
    pub shine: f64,
    pub center: V,
    pub track: V,
}

impl Default for IdleMotion {
    fn default() -> Self {
        Self {
            twirl: -1,
            phase: 0.0,
            wave: 0.0,
            turn: 0.0,
            bank: 0.0,
            pitch: 0.0,
            stroke: 0.0,
            kick: 0.0,
            coil: 0.0,
            flare: -1.0,
            sway: 0.0,
            glint: -1.0,
            travel: 0.0,
            glow: 0.0,
            shine: 0.0,
            center: V::default(),
            track: V::default(),
        }
    }
}

pub fn base_idle_motion(seconds: f64) -> IdleMotion {
    let phase = TAU * fract(seconds / 4.0);
    IdleMotion {
        phase,
        wave: phase * 2.0,
        center: V::new(0.0, 1.28 * phase.sin(), 0.0),
        ..IdleMotion::default()
    }
}

const R: f64 = 34.0;
const LEAD: f64 = 20.0;
const LENGTH: f64 = TAU * R + LEAD;
const TILT: f64 = -0.66;

fn integral(t: f64, span: f64) -> f64 {
    let u = sat(t / span);
    span * u * u * u * (1.0 - 0.5 * u) + (t - span).max(0.0)
}

fn entry(s: f64) -> V {
    let mut p = V::default();
    for j in 0..=32 {
        let a = integral(s * j as f64 / 32.0, LEAD) / R;
        let weight = match j {
            0 | 32 => 1.0,
            j if j % 2 == 1 => 4.0,
            _ => 2.0,
        };
        p = p.add(V::new(-a.cos(), 0.0, -a.sin()).scale(weight * s / 96.0));
    }
    p
}

fn loop_center() -> V {
    static CENTER: OnceLock<V> = OnceLock::new();
    *CENTER.get_or_init(|| {
        let a = 0.5 * LEAD / R;
        entry(LEAD).add(V::new(R * a.sin(), 0.0, -R * a.cos()))
    })
}

fn follow(mut p: V, s: f64, eye: &mut f64, twist: f64) -> V {
    let center = loop_center();
    let exit = s > LENGTH * 0.5;
    let d = if exit { LENGTH - s } else { s };
    let mut a = integral(d, LEAD) / R;
    let mut q = if d <= 0.0 {
        V::new(-d, 0.0, 0.0)
    } else if d < LEAD {
        entry(d)
    } else {
        center.add(V::new(-R * a.sin(), 0.0, R * a.cos()))
    };
    if exit {
        q.x = 2.0 * center.x - q.x;
        a = -a;
    }
    let mut bank = -0.68 * ease(d / LEAD);
    let view = |r: f64| TILT.cos() * r.cos() * a.cos() + TILT.sin() * r.sin();
    let flat = view(TILT - bank);
    bank += twist * flat * sq((1.0 - sq(flat / 0.6)).max(0.0));
    *eye = view(TILT - bank);
    p.x = 0.0;
    rotate(&mut p.y, &mut p.z, bank - TILT);
    rotate(&mut p.x, &mut p.z, a);
    p = p.add(q);
    rotate(&mut p.y, &mut p.z, TILT);
    p
}

fn quirk_twirl(t: f64) -> IdleMotion {
    let mut m = base_idle_motion(t - ramp(t, 0.25, 4.45));
    m.twirl = (t * 60.0).round() as i32;
    let distance = |t: f64| {
        integral(t - 0.22, 0.66) - 0.22 * integral(t - 2.18, 1.16) - 0.78 * integral(t - 3.0, 1.78)
    };
    let s = -8.0 + (LENGTH + 130.0) * distance(t) / distance(5.0);
    m.travel = s;
    m.coil = ramp(t, 0.0, 0.45) * ramp(t, 1.09, 0.45);
    m.kick = ramp(t, 0.26, 0.82) * ramp(t, 4.72, 3.18) * (1.0 - 0.58 * ramp(t, 1.6, 3.15));
    m.stroke = TAU * (1.31 * t - 0.65 * integral(t - 1.55, 1.54));
    let enter = (integral(s + 8.0, 20.0) - integral(s - 79.0, 20.0)) / 87.0;
    let leave = integral(s - LENGTH - 4.0, 60.0) / 88.0;
    let center = loop_center();
    m.track = V::new(
        mix(-60.0, -center.x, enter) + (70.0 - center.x) * leave,
        0.0,
        -center.z * (ease((s - 25.0) / 85.0) - leave),
    );
    rotate(&mut m.track.y, &mut m.track.z, TILT);
    m
}

fn quirk_glint(t: f64) -> IdleMotion {
    let mut m = base_idle_motion(t);
    m.glint = t;
    let tuck = ramp(t, 0.0, 0.45) * ramp(t, 0.96, 0.45);
    let lift = ramp(t, 0.38, 1.95) * ramp(t, 3.28, 1.85);
    let dip = ramp(t, 2.54, 3.22) * ramp(t, 3.85, 3.22);
    m.center.y += 0.55 * tuck - (7.8 + m.center.y) * lift + (1.2 - m.center.y) * dip;
    m.pitch = 0.155 * ramp(t, 0.32, 1.08) * ramp(t, 1.95, 1.08)
        - 0.12 * ramp(t, 1.85, 2.58) * ramp(t, 3.65, 2.58);
    m.sway = -1.8 * tuck;
    m.glow = ramp(t, 1.2, 1.64) * ramp(t, 2.85, 2.23);
    m.shine = mix(-39.0, 12.0, ramp(t, 1.16, 2.8));
    m
}

fn lean(t: f64) -> f64 {
    ramp(t, 0.45, 1.95) * ramp(t, 3.88, 1.95) - 0.107 * ramp(t, 0.0, 0.45) * ramp(t, 1.32, 0.45)
}

fn quirk_flare(t: f64) -> IdleMotion {
    let mut m = base_idle_motion(t);
    m.flare = t;
    let k = lean(t);
    m.bank = -0.42 * k;
    m.turn = -0.16 * k;
    m.glow = 0.86 * ramp(t, 0.52, 1.15) * ramp(t, 3.54, 2.86);
    m.shine = mix(-62.0, 68.0, ramp(t, 0.5, 3.52));
    m.sway = 7.6 * m.phase.sin() * ramp(t, 0.0, 1.19) * ramp(t, 3.87, 2.64);
    m.center.x = m.sway;
    m.center.y -= 2.6 * k;
    m
}

#[derive(Clone, Copy, Default)]
pub struct IdleGoal {
    pub x: f64,
    pub y: f64,
    pub d: f64,
    pub z: f64,
    pub cell: usize,
    pub gather: f64,
}

pub(super) fn depth_cell(x: f64, y: f64) -> usize {
    let axis = |p: f64| ((p * 0.5 + 32.0) as usize).clamp(1, 62);
    axis(x) + 64 * axis(y)
}

fn birth(h: usize) -> i32 {
    68 + (115.0 * fract(h as f64 * 0.618033989)) as i32
}

pub fn project_idle_grain(
    i: usize,
    m: &IdleMotion,
    wake_birth: &[(f64, f64, f64, f64, f64); AURA],
) -> IdleGoal {
    let Some(&Grain {
        mut p,
        part,
        power,
        u,
        v,
        ..
    }) = base_sculpture().fish.get(i)
    else {
        return IdleGoal::default();
    };
    let (x, a, w) = (p.x, m.phase, m.wave);
    let rear = sat((x + 24.0) / 84.0);
    let beat = w - 0.077 * x;
    let f = if m.flare >= 0.0 {
        let lag = u * match part {
            Part::Tail => 0.29,
            Part::Pelvic => 0.23,
            Part::Dorsal => 0.19,
            _ => 0.14,
        };
        lean(m.flare - lag * ramp(m.flare, 3.76, 2.3))
    } else {
        0.0
    };
    match part {
        Part::Tail => {
            p.y += (p.y - 1.0) * u * (0.18 * f + 0.105 * (beat - 0.7).sin());
            p.x += u * u * f * 5.0;
            p.z += u * u * (3.0 * (beat - 0.9).sin());
        }
        Part::Fan | Part::Pelvic => {
            let side = if p.z > 0.0 { 1.0 } else { -1.0 };
            let angle = w - 0.85 * u + side * 0.45;
            p.y += u * (2.6 * angle.sin() + f * 1.6 * u);
            p.x += u * (3.1 * angle.cos() + f * 6.5);
            p.z += side * u * (4.0 * angle.cos() + f * 4.5);
        }
        Part::Dorsal => {
            p.y += (p.y + 11.0) * (0.12 * beat.sin() + f * 0.58);
            p.z += 2.2 * u * (beat - 0.6).sin();
        }
        Part::Barbel => {
            p.y += u * (1.32 * (w - 2.0 * u + v).sin() + 0.66 * (a - u).cos());
            p.x += u * 0.9 * (w - 2.0 * u + v).cos();
        }
        _ => {}
    }
    p.z += (1.0 - 0.62 * m.kick) * sq(rear) * (8.6 * beat.sin())
        + 0.73 * (w + 0.6).sin() * sat((-x - 14.0) / 38.0);
    p.y += (1.0 - 0.52 * m.kick) * sq(rear) * (5.5 * (beat + 0.73).sin())
        + 0.32 * beat.sin()
        + m.sway * rear * 0.3;
    if m.glint >= 0.0 && part == Part::Tail {
        p.z +=
            1.7 * u * u * ramp(m.glint, 0.0, 0.45) * ramp(m.glint, 1.0, 0.45) * (beat - 0.9).sin();
    }
    let mut eye = (m.turn - 0.164).cos();
    if m.twirl >= 0 {
        let (lag, kick, coil) = (m.stroke - 0.089 * (x + 52.0), m.kick, m.coil);
        p.z += coil * (10.0 * sq(rear) - 2.4) + kick * (0.7 + 8.2 * sq(rear)) * lag.sin();
        p.y += coil * (2.0 * sat(-x / 52.0) - 4.0 * sq(rear))
            + 3.4 * kick * sq(rear) * (lag + 0.8).sin();
        match part {
            Part::Tail => {
                p.z += u * u * kick * 4.0 * (lag - 1.2 * u).sin();
                p.y += u * u * kick * 3.0 * (lag - 0.8 * u).sin();
            }
            Part::Fan | Part::Pelvic => {
                p.z += (if p.z > 0.0 { 1.0 } else { -1.0 })
                    * u
                    * (3.4 * coil + 2.8 * kick * (lag - u).cos());
                p.y += u * (2.0 * coil + 2.0 * kick * (lag - u).sin());
            }
            Part::Dorsal => p.z += 3.0 * u * kick * (lag - 1.2 * u).sin(),
            _ => {}
        }
    }
    rotate(&mut p.y, &mut p.z, 0.105 + m.bank + 0.034 * a.cos());
    if m.twirl > 0 {
        p = follow(
            p,
            m.travel - (p.x + 52.0),
            &mut eye,
            if part == Part::Tail { 3.5 * u } else { 0.0 },
        )
        .add(m.track);
    }
    rotate(
        &mut p.x,
        &mut p.y,
        m.pitch + 0.045 + 0.014 * (a + 0.4).sin(),
    );
    rotate(&mut p.x, &mut p.z, m.turn - 0.164 + 0.014 * w.sin());
    p = p.add(m.center);
    let mut light = (1.0 + p.z * 0.02).clamp(0.32, 1.9);
    if m.twirl >= 0 {
        let depth = ramp(m.travel, 0.0, 75.0) * ramp(m.travel, LENGTH + 113.0, LENGTH);
        light = mix(light, 1.0 + 0.001 * p.z - 0.20 * (1.0 - eye * eye), depth);
    }
    let mut d = power * light;
    if m.glint >= 0.0 {
        let ridge = match part {
            Part::Dorsal => 1.0,
            Part::Body | Part::Arch => 0.62 * ramp(v, -0.32, -0.92),
            _ => 0.0,
        };
        d *= 1.0 + 1.3 * ridge * m.glow * bell(x - m.shine, 9.0);
    } else {
        d *= 1.0 + m.glow * bell(x - m.shine, 11.0);
    }
    match part {
        Part::Tail => d *= 0.48 + 0.52 * ramp(u, 0.0, 0.38),
        Part::Fan => d *= 1.12 + 0.24 * u,
        Part::Eye => d *= 0.015 + 0.985 * ease(0.5 + 0.7 * v * eye),
        _ => {}
    }
    let persp = 320.0 / (320.0 - p.z);
    let (mut x, mut y) = (p.x * persp, p.y * persp);
    let mut gather = match part {
        Part::Eye => 0.948,
        Part::Aura => 0.1,
        _ => 0.75,
    };
    if part == Part::Aura {
        let h = i - (COUNT - AURA);
        if m.twirl >= 0 {
            let age = (m.twirl - birth(h)) as f64;
            let flight = ramp(age, -43.0, -4.0) * ramp(age, 96.0, 54.0);
            if flight > 0.0 {
                let (sx, sy, vx, vy, z) = wake_birth[h];
                let t = age.max(0.0) / 60.0;
                let drag = (1.0 - (-3.0 * t).exp()) * 0.077;
                let angle = v + 2.3 * t;
                let spread = 1.5 + 7.0 * t;
                x = mix(x, sx + vx * drag + spread * angle.cos(), flight);
                y = mix(y, sy + vy * drag + spread * angle.sin() - 4.0 * t, flight);
                p.z = mix(p.z, 48.0 * z - 8.0 * t, flight);
            }
            let wake = ramp(age, 0.0, 7.0) * sq(1.0 - sat(age / 48.0));
            d = d * (ramp(age, -43.0, -64.0) + ramp(age, 96.0, 107.0))
                + wake
                    * (0.38 + 0.48 * noise_hash(h as u32 + 137))
                    * (1.0 + 0.24 * (TAU * age / 30.0 + v).sin());
        } else if h < 72 && m.glint >= 0.0 {
            let t = m.glint;
            let flight = ramp(t, 0.35, 0.98) * ramp(t, 3.58, 2.98);
            let inner = h >= 48;
            let start = if inner { 1.5 } else { 1.25 };
            let age = sat((t - start) / (2.85 - start));
            let (q, r) = if inner {
                (
                    TAU * (h as f64 - 47.5) / 24.0,
                    3.0 + 13.0 * age * (2.0 - age),
                )
            } else {
                (TAU * h as f64 / 48.0, 4.0 + 22.0 * age * (2.0 - age))
            };
            x = mix(x, -55.5 + r * q.cos(), flight);
            y = mix(y, -19.5 + 0.16 * r * q.sin(), flight);
            p.z = mix(p.z, r * q.sin(), flight);
            gather += 0.88 * flight;
            let ring =
                ramp(t, start, start + 0.36) * sq(1.0 - age) * if inner { 0.55 } else { 1.0 };
            d = d * (ramp(t, 0.30, 0.04) + ramp(t, 3.74, 3.96))
                + ring * (0.065 + 0.24 * sq((q + 0.67).sin()) + 0.09 * noise_hash(h as u32 + 83));
        }
    }
    IdleGoal {
        x,
        y,
        d,
        z: p.z,
        cell: depth_cell(x, y),
        gather,
    }
}
pub(super) fn front_depth(depth: &[f64; 4096], j: usize) -> f64 {
    depth[j]
        .max(depth[j - 1])
        .max(depth[j + 1])
        .max(depth[j - 64])
        .max(depth[j + 64])
}

pub(super) fn stretch_gain(vx: f64, vy: f64) -> f64 {
    let stretch = ((vx.hypot(vy) - 18.0) / 145.0).clamp(0.0, 1.35);
    (1.0 + 0.5 * stretch).sqrt() / (1.0 + stretch)
}

// Each study supplies its own occlusion and gathering strength.
pub(super) fn spring_grain(
    r: &mut KoiState,
    i: usize,
    g: IdleGoal,
    phase: f64,
    tone: u8,
    stretch: bool,
) {
    let b = salt(i as u32);
    let a = phase + TAU * b;
    let drift = (1.0 - g.gather) * (1.0 + 0.65 * b);
    let w = mix(20.0 + 14.0 * b, 42.0, g.gather);
    spring_step_1d(&mut r.x, &mut r.vx, g.x + drift * a.cos(), w);
    spring_step_1d(&mut r.y, &mut r.vy, g.y + drift * a.sin(), w);
    let h = (i as u32).wrapping_mul(2654435761);
    let mut gain = if h % 100 < 14 {
        let frequency = if h & 256 != 0 { 2.0 } else { 1.0 };
        0.9 + 0.52 * (frequency * phase + TAU * b * 0.25).sin()
    } else {
        0.95
    };
    if stretch {
        gain *= stretch_gain(r.vx, r.vy);
    }
    *r = KoiState::simple(
        r.x,
        r.y,
        r.vx,
        r.vy,
        r.d + 0.28 * (g.d * gain - r.d),
        r.z + 0.28 * (g.z / 48.0 - r.z),
        tone,
    );
}

pub fn step_idle_pose(
    m: &IdleMotion,
    state: &mut [KoiState; COUNT],
    wake_birth: &[(f64, f64, f64, f64, f64); AURA],
) {
    let fish = &base_sculpture().fish;
    let mut depth = [-100.0_f64; 4096];
    let goals: [IdleGoal; COUNT] = std::array::from_fn(|i| {
        let g = project_idle_grain(i, m, wake_birth);
        if fish[i].part != Part::Aura {
            depth[g.cell] = depth[g.cell].max(g.z);
        }
        g
    });
    for (i, (r, mut g)) in state.iter_mut().zip(goals).enumerate() {
        let aura = fish[i].part == Part::Aura;
        let ring = m.glint > 1.0 && m.glint < 3.0 && aura && i < COUNT - AURA + 72;
        let front = front_depth(&depth, g.cell);
        let (opacity, z) = if ring { (1.0, -14.0) } else { (0.87, g.z) };
        g.d *= 1.0 - opacity * ease((front - z - 2.0) / 13.0);
        spring_grain(r, i, g, m.phase, fish[i].tone, m.twirl >= 0 && !aura);
        if aura {
            r.d = r.d.min(1.5 * g.d);
        }
    }
}

type Wake = [(f64, f64, f64, f64, f64); AURA];
const EMPTY_WAKE: Wake = [(0.0, 0.0, 0.0, 0.0, 0.0); AURA];

// Keep only the end of the warm cycle for the twelve-tick returns to rest.
fn settled() -> &'static [Box<[KoiState]>] {
    static FRAMES: OnceLock<Vec<Box<[KoiState]>>> = OnceLock::new();
    FRAMES.get_or_init(|| {
        let mut state = [KoiState::default(); COUNT];
        let mut frames = Vec::with_capacity(12);
        for tick in 0..=240 {
            step_idle_pose(
                &base_idle_motion(tick as f64 / 60.0),
                &mut state,
                &EMPTY_WAKE,
            );
            if tick > 228 {
                frames.push(Box::from(state.as_slice()));
            }
        }
        frames
    })
}

pub(super) fn freeze(state: &mut [KoiState; COUNT]) {
    for r in state {
        r.vx = 0.0;
        r.vy = 0.0;
    }
}

const IDLE_DIVE_TICKS: u32 = 45;

#[derive(Clone, Copy, Default)]
struct IdleDiveGrain {
    x: f64,
    y: f64,
    z: f64,
    vx: f64,
    vy: f64,
    d: f64,
    aft: f64,
    tone: u8,
    rad_scale: f32,
    shade: f32,
    salt_override: f32,
    is_wake: bool,
    src_idx: usize,
}

pub struct IdleState {
    tick: usize,
    wake_birth: Wake,
    dive_grains: Vec<IdleDiveGrain>,
    dive_tick: u32,
    dive_active: bool,
}

impl IdleState {
    pub fn new() -> Self {
        Self {
            tick: 0,
            wake_birth: EMPTY_WAKE,
            dive_grains: Vec::new(),
            dive_tick: 0,
            dive_active: false,
        }
    }

    #[allow(dead_code)]
    pub fn reset(&mut self) {
        *self = Self::new();
    }

    /// Snapshot live Idle koi slots for the smooth head-first dive-exit into dark water
    /// (drop.cpp:69-96) before Disperse spawns the Listening water drop.
    pub fn start_dive_exit(&mut self, hero: &[KoiState; COUNT], to_perm: &[usize; COUNT]) {
        let fish = &base_sculpture().fish;
        if self.dive_grains.len() != COUNT {
            self.dive_grains.resize(COUNT, IdleDiveGrain::default());
        }
        for i in 0..COUNT {
            let s = hero[i];
            let src_idx = to_perm[i];
            let aft = sat((fish[src_idx.min(COUNT - 1)].p.x + 54.0) / 116.0);
            let salt_val = if s.salt_override >= 0.0 {
                s.salt_override
            } else {
                salt(src_idx as u32) as f32
            };
            self.dive_grains[i] = IdleDiveGrain {
                x: s.x,
                y: s.y,
                z: s.z,
                vx: s.vx,
                vy: s.vy,
                d: s.d,
                aft,
                tone: s.tone,
                rad_scale: s.rad_scale,
                shade: s.shade,
                salt_override: salt_val,
                is_wake: (src_idx % 8 == 3) || src_idx >= COUNT - AURA,
                src_idx,
            };
        }
        self.dive_tick = 0;
        self.dive_active = true;
    }

    pub fn cancel_dive_exit(&mut self) {
        self.dive_active = false;
        self.dive_tick = 0;
    }

    /// Step the 45-tick Idle koi dive-exit into dark water with elliptical surface wake.
    /// Returns `true` on the final vanished frame `(0, 0, 0), d == 0`.
    pub fn step_dive_exit(&mut self, reduced_motion: bool, out: &mut [KoiState; COUNT]) -> bool {
        if reduced_motion || !self.dive_active || self.dive_grains.len() != COUNT {
            self.dive_active = false;
            return true;
        }
        self.dive_tick = (self.dive_tick + 1).min(IDLE_DIVE_TICKS);
        let t = f64::from(self.dive_tick) / f64::from(IDLE_DIVE_TICKS);
        let ga = 2.399_963_229_728_653_f64;
        let vanish = ramp(t, 0.96, 1.0);
        let d_fade = 1.0 - ramp(t, 0.84, 0.96);
        let wake_fade = 1.0 - ramp(t, 0.69, 1.0);
        let shrink_t = 0.04 * ease(t * 4.0);

        for (i, dst) in out.iter_mut().enumerate() {
            let g = self.dive_grains[i];
            let q = ramp(t, 0.32 * g.aft, 0.69 + 0.28 * g.aft);
            let a = ga * (g.src_idx as f64);
            let r = 7.0
                + 24.0 * t
                + 9.0 * noise_hash(g.src_idx as u32 + 2 * 2897 + 50239)
                + 1.5 * (3.0 * a).sin();
            let wake = ramp(t, 0.24 + 0.18 * g.aft, 0.51 + 0.35 * g.aft);
            let mut x = g.x;
            let mut y = g.y;
            rotate(&mut x, &mut y, -0.80 * q);
            let mut px = x * (1.0 - 0.78 * q - shrink_t) - 13.0 * (q * TAU * 0.5).sin() - 5.0 * q;
            let mut py = y * (1.0 - 0.71 * q) + 32.0 * q - 4.0 * (TAU * q * 0.5).sin();
            let mut pz = g.z - 0.46 * q;
            let mut pd = g.d * (1.0 - ramp(q, 0.34, 0.97));
            if g.is_wake {
                let r4 = noise_hash(g.src_idx as u32 + 4 * 2897 + 50239);
                let r8 = noise_hash(g.src_idx as u32 + 8 * 2897 + 50239);
                px = mix(px, -12.0 + a.cos() * r, wake);
                py = mix(py, 29.0 + a.sin() * r * 0.23 + r4 * 2.0, wake);
                pd += wake * (0.05 + 0.29 * r8) * (0.75 + 0.4 * a.sin()) * wake_fade;
            }
            px *= 1.0 - vanish;
            py *= 1.0 - vanish;
            pz *= 1.0 - vanish;
            pd *= d_fade;
            let vx = g.vx * (1.0 - q);
            let vy = g.vy * (1.0 - q);

            let mut row = KoiState::simple(px, py, vx, vy, pd, pz, g.tone);
            row.rad_scale = g.rad_scale;
            row.shade = g.shade;
            row.salt_override = g.salt_override;
            *dst = row;
        }

        let done = self.dive_tick >= IDLE_DIVE_TICKS;
        if done {
            self.dive_active = false;
        }
        done
    }

    pub fn step(&mut self, quiet: bool, reduced_motion: bool, state: &mut [KoiState; COUNT]) {
        if reduced_motion || (self.tick == 0 && state.iter().all(|r| r.d == 0.0)) {
            state.copy_from_slice(&settled()[11]);
            if reduced_motion {
                freeze(state);
                self.tick = 0;
            } else {
                self.tick = 1;
            }
            return;
        }
        if quiet {
            self.tick = match self.tick {
                780.. => (self.tick - 780) % 240,
                n => n % 240,
            };
        }
        let n = self.tick;
        let (m, end) = match n {
            780 | 1500 => (base_idle_motion(0.0), n),
            480..780 => (quirk_twirl((n - 480) as f64 / 60.0), 780),
            1260..1500 => (quirk_glint((n - 1260) as f64 / 60.0), 1500),
            1980..2220 => (quirk_flare((n - 1980) as f64 / 60.0), 2220),
            _ => {
                let base = if n >= 780 { n - 780 } else { n };
                (base_idle_motion((base % 240) as f64 / 60.0), 0)
            }
        };
        step_idle_pose(&m, state, &self.wake_birth);
        if m.twirl >= 0 {
            for (h, &source) in base_sculpture().wake_source.iter().enumerate() {
                // The next projection sees the last integrated fin pose through birth.
                if m.twirl <= birth(h) {
                    let r = state[source];
                    self.wake_birth[h] = (r.x, r.y, r.vx, r.vy, r.z);
                }
            }
        }
        if end > 0 && n + 12 > end {
            let remaining = end - n;
            let k = ramp(n as f64, (end - 12) as f64, end as f64);
            for (r, b) in state.iter_mut().zip(settled()[11 - remaining].iter()) {
                r.x = mix(r.x, b.x, k);
                r.y = mix(r.y, b.y, k);
                r.vx = mix(r.vx, b.vx, k);
                r.vy = mix(r.vy, b.vy, k);
                r.d = mix(r.d, b.d, k);
                r.z = mix(r.z, b.z, k);
            }
        }
        self.tick = (n + 1) % 2220;
    }
}
