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
pub const SEND_FIRE: f32 = 2.43;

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

fn bearings(grains: &[Grain; GRAINS], fire: f64) -> [f64; GRAINS] {
    let flow = (fire + BACK + 0.5 * FALL) * TAU / LOOP_PERIOD;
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

/// Write 640 pre-spring targets for a new thread. `now` follows the resting loop's clock.
/// `age` measures seconds since the form began. Pass `-1` for `fire_age` until it fires.
pub fn targets(now: f32, age: f32, fire_age: f32, out: &mut [[f32; 4]]) {
    evaluate(now, age, fire_age, out, true);
}

/// Write the Genesis targets for a send to a thread already in flight.
pub fn breath_targets(now: f32, age: f32, fire_age: f32, out: &mut [[f32; 4]]) {
    evaluate(now, age, fire_age, out, false);
}

fn evaluate(now: f32, age: f32, fire_age: f32, out: &mut [[f32; 4]], burst: bool) {
    let Seeds {
        grains,
        phase_order,
    } = seeds();
    let age = f64::from(age);
    let fire_age = f64::from(fire_age);
    let fire = if fire_age < 0.0 {
        f64::from(SEND_FIRE)
    } else {
        (age - fire_age).max(MORPH + 0.8)
    };
    let flow = age * TAU / LOOP_PERIOD;
    // Move seed assignments by the loop's phase when the form began.
    let shift = ((f64::from(now) - age).rem_euclid(LOOP_PERIOD) * GRAINS as f64 / LOOP_PERIOD)
        .round_ties_even() as usize
        % GRAINS;
    let charge = smoother((age.min(fire) - (fire - CHARGE)) / CHARGE);
    let close_len = (fire - CHARGE - MORPH - 0.35).max(0.4);
    let spin = 2.6 * (age.min(fire) - MORPH).max(0.0) + 1.2 * charge;
    let (spin_sin, spin_cos) = spin.sin_cos();
    let (tilt_sin, tilt_cos) = 0.45_f64.sin_cos();
    let radius = 13.0 * (1.0 - 0.32 * charge);
    let bearings =
        (burst && (0.0..BACK + FALL).contains(&fire_age)).then(|| bearings(grains, fire));
    let draw = 1.0
        - 0.16
            * if fire_age < 0.0 {
                smoother((age - 1.0) / (fire - 1.0))
            } else {
                1.0 - smoother(fire_age / 0.8)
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
        if !burst {
            x *= draw;
            y *= draw;
            brightness *= 1.0 + 1.9 * (1.0 - draw);
        } else if fire_age < BACK + FALL {
            let bx = spin_cos * sx + spin_sin * sz;
            let bz = -spin_sin * sx + spin_cos * sz;
            let by = tilt_cos * sy - tilt_sin * bz;
            let depth = tilt_sin * sy + tilt_cos * bz;
            let ball_light = (0.24 + 0.3 * (0.5 + 0.5 * depth)) * (1.0 + 0.55 * charge);
            let close = smoother((age - MORPH - 0.35 * lag) / close_len);
            let (turn_sin, turn_cos) = (1.5 * close).sin_cos();
            x = (turn_cos * lx - turn_sin * ly) * (1.0 - close) + bx * radius * close;
            y = (turn_sin * lx + turn_cos * ly) * (1.0 - close) + by * radius * close;
            brightness += (ball_light - brightness) * close;
            z = depth * close;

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
