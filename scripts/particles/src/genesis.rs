//! The Genesis send from desktop/devs_pack.py.

use std::{
    array,
    f64::consts::{PI, TAU},
    sync::OnceLock,
};

const GRAINS: usize = 640;
const LOOP_PERIOD: f64 = 10.5;
const MORPH: f64 = 0.6;
const CHARGE: f64 = 0.5;
const BACK: f64 = 0.45;
const FALL: f64 = 0.8;
const PULSE: f64 = 0.12;
pub const SEND_FIRE: f32 = 2.43;
// Sonic Boom keeps the original paths. Only the gather, burst and birth clocks run faster.
pub const BOOM_FIRE: f32 = 0.58;
pub const BIRTH: f32 = 0.93;
pub const SEND_END: f32 = 1.47;
const RETURN_RATE: f32 = 1.62;

pub fn gather_time(breath_age: f32) -> f32 {
    (breath_age - MORPH as f32).max(0.) * BOOM_FIRE / (SEND_FIRE - MORPH as f32)
}

struct Grain {
    along: f64,
    lag: f64,
    sphere: [f64; 3],
}

struct Seeds {
    grains: [Grain; GRAINS],
    phase_order: [usize; GRAINS],
}

fn seeds() -> &'static Seeds {
    static SEEDS: OnceLock<Seeds> = OnceLock::new();
    SEEDS.get_or_init(|| {
        let data = miniz_oxide::inflate::decompress_to_vec_zlib(include_bytes!("../genesis.z"))
            .expect("embedded Genesis grains");
        let mut values = data
            .chunks_exact(8)
            .map(|bytes| f64::from_le_bytes(bytes.try_into().unwrap()));
        let grains = array::from_fn(|_| Grain {
            along: values.next().unwrap(),
            lag: values.next().unwrap(),
            sphere: array::from_fn(|_| values.next().unwrap()),
        });
        let mut phase_order = array::from_fn(|i| i);
        phase_order.sort_by(|&a, &b| {
            grains[a]
                .along
                .rem_euclid(TAU)
                .total_cmp(&grains[b].along.rem_euclid(TAU))
        });
        Seeds {
            grains,
            phase_order,
        }
    })
}

fn smoother(x: f64) -> f64 {
    let x = x.clamp(0.0, 1.0);
    x * x * x * (x * (6.0 * x - 15.0) + 10.0)
}

fn bearings(grains: &[Grain; GRAINS]) -> [f64; GRAINS] {
    let landing = f64::from(BOOM_FIRE) + (BACK + 0.5 * FALL) / f64::from(RETURN_RATE);
    let flow = landing * TAU / LOOP_PERIOD;
    let mut order: [(usize, f64); GRAINS] = array::from_fn(|i| {
        let (sin, cos) = (grains[i].along + flow).sin_cos();
        (i, (1.8 * 52.0 * sin * cos).atan2(60.0 * sin))
    });
    order.sort_by(|a, b| a.1.total_cmp(&b.1));
    let mut bearings = [0.0; GRAINS];
    for (rank, (i, _)) in order.into_iter().enumerate() {
        bearings[i] = -PI + TAU * (rank as f64 + 0.5) / GRAINS as f64;
    }
    bearings
}

/// Keep the seed assignments and loop in real time while the ball gathers and bursts.
pub fn targets(now: f32, age: f32, out: &mut [[f32; 4]]) {
    let path = if age < BOOM_FIRE {
        MORPH as f32 + (SEND_FIRE - MORPH as f32) * age / BOOM_FIRE
    } else {
        SEND_FIRE + (age - BOOM_FIRE) * RETURN_RATE
    };
    evaluate(now, age, path, out, true);
}

/// A send to a planet already in orbit keeps the original pulse and comet timing.
pub fn breath_targets(now: f32, age: f32, out: &mut [[f32; 4]]) {
    evaluate(now, age, age, out, false);
}

fn evaluate(now: f32, loop_age: f32, age: f32, out: &mut [[f32; 4]], burst: bool) {
    let Seeds {
        grains,
        phase_order,
    } = seeds();
    let age = f64::from(age);
    let fire = f64::from(SEND_FIRE);
    let fire_age = age - fire;
    let loop_age = f64::from(loop_age);
    let flow = loop_age * TAU / LOOP_PERIOD;
    // Move seed assignments by the loop's phase when the form began.
    let shift = ((f64::from(now) - loop_age).rem_euclid(LOOP_PERIOD) * GRAINS as f64 / LOOP_PERIOD)
        .round_ties_even() as usize
        % GRAINS;
    let charge = smoother((age.min(fire) - (fire - CHARGE)) / CHARGE);
    let close_len = (fire - CHARGE - MORPH - 0.35).max(0.4);
    let spin = 2.6 * (age.min(fire) - MORPH).max(0.0) + 1.2 * charge;
    let (spin_sin, spin_cos) = spin.sin_cos();
    let (tilt_sin, tilt_cos) = 0.45_f64.sin_cos();
    let radius = 13.0 * (1.0 - 0.32 * charge);
    let bearings = (burst && (0.0..BACK + FALL).contains(&fire_age)).then(|| bearings(grains));
    let pulse = !burst && fire_age >= 0.0;
    let done = if burst {
        BACK + FALL
    } else {
        PULSE + 0.35 + FALL
    };

    let out = &mut out[..GRAINS];
    for (rank, &slot) in phase_order.iter().enumerate() {
        let i = phase_order[(rank + shift) % GRAINS];
        let Grain {
            along,
            lag,
            sphere: [sx, sy, sz],
        } = grains[i];
        let (sin, cos) = (along + flow).sin_cos();
        let (lx, ly, light) = (60.0 * sin, 52.0 * sin * cos, 0.775 + 0.225 * cos);
        let (mut x, mut y, mut brightness, mut z) = (lx, ly, light, 0.0);
        if fire_age < done {
            let bx = spin_cos * sx + spin_sin * sz;
            let bz = -spin_sin * sx + spin_cos * sz;
            let by = tilt_cos * sy - tilt_sin * bz;
            let depth = tilt_sin * sy + tilt_cos * bz;
            let mut ball_light = (0.24 + 0.3 * (0.5 + 0.5 * depth)) * (1.0 + 0.55 * charge);
            let mut close = smoother((age - MORPH - 0.35 * lag) / close_len);
            if pulse {
                close = close.min(1.0 - smoother((fire_age - PULSE - 0.35 * lag) / FALL));
                ball_light += 0.6 * (-fire_age / 0.16).exp();
            }
            if close < 1.0 {
                let (turn_sin, turn_cos) = (1.5 * close).sin_cos();
                x = (turn_cos * lx - turn_sin * ly) * (1.0 - close) + bx * radius * close;
                y = (turn_sin * lx + turn_cos * ly) * (1.0 - close) + by * radius * close;
                brightness += (ball_light - brightness) * close;
                z = depth * close;
            } else {
                x = bx * radius;
                y = by * radius;
                brightness = ball_light;
                z = depth;
            }

            if let Some(bearings) = &bearings {
                let (sin, cos) = bearings[i].sin_cos();
                let reach = 18.0 + 38.0 * lag;
                let spread = 1.0 - (1.0 - (fire_age / 0.45).min(1.0)).powf(2.5);
                x += (1.18 * reach * cos - x) * spread;
                y += (0.82 * reach * sin - y) * spread;
                brightness = 0.42 + 0.78 * (-fire_age / 0.16).exp();

                let home = smoother((fire_age - 0.2 - (BACK - 0.2) * lag) / FALL);
                let turn = 0.5 * home * (1.0 - home) * (lag - 0.5);
                (x, y) = (
                    x + (lx - x) * home - turn * y,
                    y + (ly - y) * home + turn * x,
                );
                brightness += (light - brightness) * home;
                z *= 1.0 - home;
            }
        }
        // Genesis has no FORM_FIT entry, so its centered targets use the identity fit.
        out[slot] = [x as f32, y as f32, brightness as f32, z as f32];
    }
}

// The bake assigns each part the closest free grains on the loop at departure.
pub fn device(turbine: bool, now: f32, age: f32, persp: f32, out: &mut [[f32; 4]]) {
    static DEVICES: OnceLock<Vec<[f32; 12]>> = OnceLock::new();
    let all = DEVICES.get_or_init(|| {
        let bytes =
            miniz_oxide::inflate::decompress_to_vec_zlib(include_bytes!("../devices.z")).unwrap();
        bytemuck::cast_slice(&bytes).to_vec()
    });
    let rows = if turbine {
        &all[..GRAINS]
    } else {
        &all[GRAINS..]
    };
    let shift =
        (((now - age).rem_euclid(10.5) * GRAINS as f32 / 10.5).round_ties_even() as usize) % GRAINS;
    let hold = (age - 2.35).max(0.);
    let fire = if age < SEND_FIRE {
        0.
    } else {
        (-3. * (age - SEND_FIRE)).exp()
    };
    let ease = |t: f32| 1. - (1. - t.clamp(0., 1.)).powi(3);
    let spin = 0.3 * age + 2.4 * hold - 2. * (1. - (-1.2 * hold).exp());
    let roll = if turbine {
        0.
    } else {
        0.42 * (0.9 * hold).sin() * (1.5 * hold).min(1.)
    };
    let (sr, cr) = roll.sin_cos();
    let (yaw, pitch): (f32, f32) = if turbine {
        (0.62, -0.22)
    } else {
        (0.34, -0.26)
    };
    let (sy, cy) = yaw.sin_cos();
    let (sp, cp) = pitch.sin_cos();
    let hinge = std::f32::consts::FRAC_PI_2 * (1. - ease((age - 1.45) / 0.4));
    let (s1, c1) = hinge.sin_cos();
    let (s2, c2) = (hinge - std::f32::consts::PI * (1. - ease((age - 1.8) / 0.5))).sin_cos();
    let panel = 0.85 + 0.7 * (-((roll - 0.18) / 0.10).powi(2)).exp() * (2. * hold).min(1.);
    let (mut ox, mut oy) = (0., 0.);
    let order = &seeds().phase_order;
    for (j, &slot) in order.iter().enumerate() {
        let [_, arrival, _, kind, a, b, c, d, e, f, g, h] = rows[order[(j + shift) % GRAINS]];
        let align = ease((age - 1.15 - arrival) / 0.5);
        let (x, y, z, glow) = if turbine {
            if kind == 1. {
                (a + b * align, c, d, 1. + 0.9 * fire)
            } else {
                let (s, cos) = (c + d * align + e * spin).sin_cos();
                let r = a + b * align;
                (r * cos, r * s, f + g * align, h)
            }
        } else {
            let (x, y, z, glow) = match kind as u8 {
                0 => (a, b, c, d),
                1 if b == 1. => (a * (14. + c * c1), d, -c * s1, panel),
                1 => (a * (14. + 19. * c1 + c * c2), d, -19. * s1 - c * s2, panel),
                _ => (
                    a * (18. + 19. * (c1 + c2)),
                    3.4 * align * b,
                    -19. * (s1 + s2) + 3.4 * align * c,
                    1.1 + 0.9 * fire,
                ),
            };
            (1.2 * x, 1.2 * y, 1.2 * z, glow)
        };
        let (y, z) = (cr * y - sr * z, sr * y + cr * z);
        let (x, z) = (cy * x + sy * z, cy * z - sy * x);
        let (y, z) = (cp * y - sp * z, sp * y + cp * z);
        let q = 1. / (1. - z / persp);
        let depth = (z / 46.).clamp(-1., 1.);
        ox += x * q;
        oy += y * q;
        out[slot] = [
            x * q,
            y * q,
            (0.30 + 1.08 * (0.5 + 0.5 * depth).powf(1.25)) * glow,
            depth,
        ];
    }
    ox /= GRAINS as f32;
    oy /= GRAINS as f32;
    for (j, &slot) in order.iter().enumerate() {
        let [along, arrival, lag, ..] = rows[order[(j + shift) % GRAINS]];
        let k = ease((age - 0.6 - arrival - 0.2 * lag) / 0.55);
        let (s, c) = (along + age * std::f32::consts::TAU / 10.5).sin_cos();
        let [x, y, b, z] = out[slot];
        out[slot] = [
            (1. - k) * 60. * s + k * (x - ox),
            (1. - k) * 52. * s * c
                + k * (y - oy)
                + (std::f32::consts::PI * k).sin() * 7. * (lag - 0.5),
            (1. - k) * (0.775 + 0.225 * c) + k * b,
            k * z,
        ];
    }
}
