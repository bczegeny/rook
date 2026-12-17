//! Devs activity targets in logical pixels, before the particle springs.

use miniz_oxide::inflate::decompress_to_vec_zlib;
use std::f32::consts::{PI, TAU};
use std::sync::OnceLock;

pub const NAMES: &[&str] = &[
    "book2_a",
    "chest2_a",
    "cog2_a",
    "coins2_a",
    "coins2_c",
    "exclaim2_a",
    "eye2_c",
    "figure2_a",
    "film2_b",
    "film3_c",
    "git4_d",
    "globe3_a",
    "globe3_c",
    "message2_c",
    "message3_a",
    "overlook3_b",
    "overlook3_d",
    "pickaxe3_e",
    "power2_a",
    "prism3",
    "prompt2_c",
    "read7_a",
    "read7_b",
    "spinner2_a",
    "spinner2_b",
    "spinner2_c",
    "sword3_a",
    "tiles2_a",
    "tiles2_c",
    "writing2_a",
    "writing2_b",
];

const GRAINS: usize = 640;
const MORPH: f32 = 0.6;
const FLY: f32 = 0.55;
const FLOW: f32 = TAU / 10.5;
type V3 = [f32; 3];
type Mat = [V3; 3];
type Row = [f32; 14];
type Target = [f32; 4];
const ZERO: V3 = [0.; 3];
const FRONT: V3 = [0., 0., 1.];
const ID: Mat = [[1., 0., 0.], [0., 1., 0.], FRONT];

struct Seeds {
    rows: Vec<Row>,
    delays: Vec<f32>,
    order: Vec<usize>,
    rank: Vec<usize>,
    extra: Vec<f32>,
    persp: f32,
    fit: V3,
    form_fit: V3,
}

static SEEDS: OnceLock<Vec<Seeds>> = OnceLock::new();

fn seeds() -> Vec<Seeds> {
    let bytes =
        decompress_to_vec_zlib(include_bytes!("../sketch.z")).expect("embedded sketch seeds");
    let mut floats = bytes
        .chunks_exact(4)
        .map(|word| f32::from_le_bytes(word.try_into().unwrap()));
    NAMES
        .iter()
        .map(|_| {
            let mut read = || floats.next().expect("sketch seed field");
            let width = read() as usize;
            let parts = read() as usize;
            let extra_len = read() as usize;
            let persp = read();
            let fit = [read(), read(), read()];
            let form_fit = [read(), read(), read()];
            let delays = (0..parts).map(|_| read()).collect();
            let (mut order, mut rank) = (Vec::new(), Vec::new());
            if parts != 0 {
                rank.resize(GRAINS, 0);
                for k in 0..GRAINS {
                    let i = read() as usize;
                    order.push(i);
                    rank[i] = k;
                }
            }
            let mut rows = vec![[0.; 14]; GRAINS];
            for column in 0..width {
                for row in &mut rows {
                    row[column] = read();
                }
            }
            let extra = (0..extra_len).map(|_| read()).collect();
            Seeds {
                rows,
                delays,
                order,
                rank,
                extra,
                persp,
                fit,
                form_fit,
            }
        })
        .collect()
}

/// Fill the first 640 slots with [x, y, brightness, z].
/// For shared sketches, start supplies the previous form's fitted x, y and brightness.
/// z starts at zero during the flight, as in the reference.
pub fn targets(
    persp: Option<f32>,
    name: &str,
    now: f32,
    age: f32,
    start: Option<&[[f32; 4]]>,
    gates: &mut [f32],
    out: &mut [[f32; 4]],
    neural: bool,
) -> bool {
    let (Ok(index), Some(out)) = (NAMES.binary_search(&name), out.get_mut(..GRAINS)) else {
        return false;
    };
    if !now.is_finite() || !age.is_finite() {
        return false;
    }
    let seed = &SEEDS.get_or_init(seeds)[index];
    if !seed.delays.is_empty() {
        // Neural forms use the common spring flight instead of departing from the loop again.
        let advance = if neural { seed.lock() } else { 0. };
        let start = start.and_then(|rows| rows.get(..GRAINS));
        sketch(
            persp.unwrap_or(seed.persp),
            name,
            seed,
            now + advance,
            age + advance,
            start,
            out,
        );
    } else {
        let age = age.max(0.);
        match name {
            "cog2_a" | "eye2_c" | "film2_b" | "film3_c" | "power2_a" | "spinner2_a"
            | "spinner2_b" | "spinner2_c" | "tiles2_a" | "tiles2_c" => {
                system(persp.unwrap_or(seed.persp), name, seed, now, age, out)
            }
            _ => tools(persp.unwrap_or(320.), name, seed, age, out, gates),
        }
    }
    let [scale, dx, dy] = seed.form_fit;
    for target in out {
        target[0] = target[0] * scale + dx;
        target[1] = target[1] * scale + dy;
    }
    true
}

// Follow the pen or edit cursor in its moving coordinate system.
pub(crate) fn pen_phase(name: &str, now: f32, age: f32) -> impl Fn(usize) -> (f32, f32) {
    let seed = &SEEDS.get_or_init(seeds)[NAMES.binary_search(&name).unwrap()];
    let shift = seed.phase(now, age);
    let nib = name == "writing2_a";
    move |i| {
        let row = seed.phased(i, shift);
        if nib && row[1] == 2. {
            (1. + row[4] / 48., 1.)
        } else if !nib && row[1] == 3. {
            (0.5 + row[4] / 12., 1.)
        } else {
            (0., 0.)
        }
    }
}

fn xyz(a: &[f32]) -> V3 {
    [a[0], a[1], a[2]]
}

fn add(a: V3, b: V3) -> V3 {
    std::array::from_fn(|i| a[i] + b[i])
}
fn sub(a: V3, b: V3) -> V3 {
    std::array::from_fn(|i| a[i] - b[i])
}
fn scale(a: V3, k: f32) -> V3 {
    a.map(|v| v * k)
}
fn dot(a: V3, b: V3) -> f32 {
    a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
}
fn norm(a: V3) -> f32 {
    dot(a, a).sqrt()
}
fn unit(a: V3) -> V3 {
    scale(a, norm(a).max(f32::MIN_POSITIVE).recip())
}
fn mv(m: Mat, a: V3) -> V3 {
    m.map(|row| dot(row, a))
}
fn mm(a: Mat, b: Mat) -> Mat {
    a.map(|row| std::array::from_fn(|i| dot(row, [b[0][i], b[1][i], b[2][i]])))
}

fn rx(a: f32) -> Mat {
    let (s, c) = a.sin_cos();
    [[1., 0., 0.], [0., c, -s], [0., s, c]]
}
fn ry(a: f32) -> Mat {
    let (s, c) = a.sin_cos();
    [[c, 0., s], [0., 1., 0.], [-s, 0., c]]
}
fn rz(a: f32) -> Mat {
    let (s, c) = a.sin_cos();
    [[c, -s, 0.], [s, c, 0.], FRONT]
}
fn view(yaw: f32, pitch: f32) -> Mat {
    mm(rx(pitch), ry(yaw))
}

fn smooth(x: f32) -> f32 {
    let x = x.clamp(0., 1.);
    x * x * (3. - 2. * x)
}
fn ease(x: f32) -> f32 {
    1. - (1. - x.clamp(0., 1.)).powi(3)
}
fn align(t: f32, arrive: f32) -> f32 {
    ease((t - MORPH - arrive - FLY) / 0.5)
}
fn cycle(t: f32, start: f32, period: f32) -> f32 {
    if t < start {
        -1.
    } else {
        (t - start).rem_euclid(period)
    }
}
fn travel(u: f32, ramp: f32) -> f32 {
    let u = u.clamp(0., 1.);
    let v = 1. / (1. - ramp);
    let accel = |x: f32| v * ramp * (x.powi(3) - 0.5 * x.powi(4));
    if u < ramp {
        accel(u / ramp)
    } else if u > 1. - ramp {
        1. - accel((1. - u) / ramp)
    } else {
        v * (u - ramp / 2.)
    }
}
fn mix(a: f32, b: f32, k: f32) -> f32 {
    a + (b - a) * k
}

fn project([x, y, z]: V3, persp: f32, span: f32) -> (f32, f32, f32, f32) {
    let q = 1. / (1. - z / persp);
    let z = (z / span).clamp(-1., 1.);
    let depth = 0.30 + 1.08 * (0.5 + 0.5 * z).powf(1.25);
    (x * q, y * q, depth, z)
}

impl Seeds {
    fn phase(&self, now: f32, age: f32) -> usize {
        let form_at = f64::from(now) - f64::from(age);
        ((form_at / 10.5).rem_euclid(1.) * GRAINS as f64).round_ties_even() as usize % GRAINS
    }

    fn phased(&self, i: usize, shift: usize) -> &Row {
        &self.rows[self.order[(self.rank[i] + shift) % GRAINS]]
    }

    fn lock(&self) -> f32 {
        MORPH + self.delays.iter().copied().fold(0., f32::max) + FLY + 0.5
    }
}

fn loop_at(along: f32, age: f32) -> Target {
    let (s, c) = (along + age * FLOW).sin_cos();
    [60. * s, 52. * s * c, 0.55 + 0.225 * (c + 1.), 0.]
}

fn fly(
    row: &Row,
    age: f32,
    delay: f32,
    start: impl FnOnce() -> Target,
    land: impl FnOnce() -> Target,
) -> Target {
    let k = ease((age - MORPH - delay - 0.2 * row[2]) / FLY);
    if k == 0. {
        return start();
    }
    let target = land();
    if k == 1. {
        return target;
    }
    let start = start();
    let mut point = std::array::from_fn(|i| mix(start[i], target[i], k));
    point[1] += (PI * k).sin() * 7. * (row[2] - 0.5);
    point
}

#[derive(Clone, Copy)]
struct Pose {
    mat: Mat,
    offset: V3,
    glow: f32,
}

const STILL: Pose = Pose {
    mat: ID,
    offset: ZERO,
    glow: 1.,
};

impl Pose {
    fn place(self, g: &[f32]) -> (V3, V3, f32) {
        (
            add(mv(self.mat, xyz(g)), self.offset),
            mv(self.mat, xyz(&g[3..])),
            self.glow,
        )
    }

    fn pivot(mat: Mat, pivot: V3, to: V3) -> Self {
        Self {
            mat,
            offset: sub(to, mv(mat, pivot)),
            glow: 1.,
        }
    }
}

fn sketch(
    persp: f32,
    name: &str,
    seed: &Seeds,
    now: f32,
    t: f32,
    start: Option<&[Target]>,
    out: &mut [Target],
) {
    let shift = seed.phase(now, t);
    let [fit, cx, cy] = seed.fit;
    let [shape_scale, dx, dy] = seed.form_fit;
    let light = unit([-0.42, -0.62, 0.66]);
    let prism = name == "prism3";
    sketch_frame(name, seed, t, |view, place, occlusion| {
        for (i, target) in out.iter_mut().enumerate() {
            let row = seed.phased(i, shift);
            let part = row[1] as usize;
            let home = || match start {
                Some(rows) => [
                    (rows[i][0] - dx) / shape_scale,
                    (rows[i][1] - dy) / shape_scale,
                    rows[i][2],
                    0.,
                ],
                None => loop_at(row[0], t),
            };
            *target = fly(row, t, seed.delays[part], home, || {
                let (p, normal, glow) = place(row);
                let p = mv(view, p);
                let (x, y, depth, z) = project(p, persp, 46.);
                let shade = if prism { depth } else { 0.62 + 0.5 * depth };
                let mut b = glow * row[9] * shade;
                if normal != ZERO {
                    let n = mv(view, normal);
                    b *= (0.34 + 0.96 * dot(n, light).max(0.))
                        * (0.05 + 0.95 * smooth((n[2] + 0.18) / 0.36));
                }
                [(x - cx) * fit, (y - cy) * fit, b * occlusion(part, p), z]
            });
        }
    });
}

type Place = (V3, V3, f32);
type Placement<'a> = &'a dyn Fn(&Row) -> Place;
type Occlusion<'a> = &'a dyn Fn(usize, V3) -> f32;

fn same(g: &[f32], glow: f32) -> Place {
    (xyz(g), xyz(&g[3..]), glow)
}

fn coin(pose: Pose, camera: Mat, axis: V3, half_thickness: f32, g: &[f32]) -> Place {
    let [p, n] = [xyz(g), xyz(&g[3..])];
    let d = dot(p, axis);
    if d > 0.5 * half_thickness && dot(camera[2], mv(pose.mat, axis)) < 0. {
        return (
            add(mv(pose.mat, sub(p, scale(axis, 2. * d))), pose.offset),
            mv(pose.mat, sub(n, scale(axis, 2. * dot(n, axis)))),
            pose.glow,
        );
    }
    pose.place(g)
}

fn sketch_frame(
    name: &str,
    seed: &Seeds,
    t: f32,
    render: impl FnOnce(Mat, Placement<'_>, Occlusion<'_>),
) {
    let arrive = &seed.delays;
    let lock = seed.lock();
    let hold = (t - lock).max(0.);
    let landing = |part: usize| 1. - align(t, arrive[part]);
    let clear = |_, _| 1.;
    match name {
        "exclaim2_a" | "sword3_a" => {
            let sword = name == "sword3_a";
            let turn = hold - 0.8 * (1. - (-hold / 0.8).exp());
            let mat = if sword {
                mm(rz(0.06), ry(0.45 + 1.15 * turn))
            } else {
                ry(0.5 + 1.35 * turn)
            };
            let bob = if sword {
                1.6 * (1.5 * hold).sin()
            } else {
                2.8 * (2.4 * hold).sin()
            } * smooth(hold);
            let camera = view(0., if sword { -0.28 } else { -0.16 });
            let mut poses = [STILL; 10];
            for (i, &a) in arrive.iter().enumerate() {
                let lift = if sword {
                    7.
                } else if i == 0 {
                    12.
                } else {
                    -30.
                };
                let glow = if sword {
                    1. + 0.2 * (1. - smooth((t - MORPH - a - FLY) / 0.6))
                } else {
                    1.
                };
                poses[i] = Pose {
                    mat,
                    offset: [0., bob + lift * landing(i), 0.],
                    glow,
                };
            }
            render(camera, &|r| poses[r[1] as usize].place(&r[3..]), &clear);
        }
        "coins2_a" => {
            let mat = mm(
                rz(0.1),
                ry(0.35 + 1.9 * (hold - 0.7 * (1. - (-hold / 0.7).exp()))),
            );
            let camera = view(0., -0.12);
            let stamp = mv(mat, [0., 0., 16. * landing(1)]);
            render(
                camera,
                &|r| {
                    let offset = if r[1] == 0. { ZERO } else { stamp };
                    coin(
                        Pose {
                            mat,
                            offset,
                            glow: 1.,
                        },
                        camera,
                        FRONT,
                        3.4,
                        &r[3..],
                    )
                },
                &clear,
            );
        }
        "coins2_c" => {
            let c = cycle(t, lock + 0.3, 2.6);
            let flip = (0. ..0.95).contains(&c);
            let (y, mat) = if flip {
                let f = c / 0.95;
                (7.8 - 144. * f * (1. - f), rx(TAU * smooth(f)))
            } else if (0.95..2.).contains(&c) {
                let a = c - 0.95;
                let theta = 0.36 * (-a / 0.3).exp();
                let psi = 10. * a;
                (
                    7.8 - 22.5 * theta.sin(),
                    mm(mm(ry(psi), rx(theta)), ry(-psi)),
                )
            } else {
                (7.8, ID)
            };
            let camera = view(0., -0.45);
            let top = Pose {
                mat,
                offset: [0., y - 14. * landing(2), 0.],
                glow: 1.,
            };
            render(
                camera,
                &|r| {
                    let g = &r[3..];
                    let part = r[1] as usize;
                    if part == 2 {
                        return coin(top, camera, [0., -1., 0.], 2.2, g);
                    }
                    let offset = [0., 27.8 - 10. * r[1] + 8. * landing(part), 0.];
                    if (part == 0 || !flip) && (g[4] < -0.9 || (g[4] < -0.3 && g[2] < 0.)) {
                        (add(xyz(g), offset), ZERO, 0.)
                    } else {
                        Pose { offset, ..STILL }.place(g)
                    }
                },
                &clear,
            );
        }
        "chest2_a" => {
            let c = cycle(t, lock + 0.15, 4.4);
            let opened = if c < 0. {
                0.
            } else if c < 0.75 {
                ease(c / 0.75)
            } else if c < 2.9 {
                1.
            } else if c < 3.22 {
                1. - ((c - 2.9) / 0.32).powi(2)
            } else {
                0.07 * (PI * ((c - 3.22) / 0.3).min(1.)).sin()
            };
            let hinge = [0., -4., -17.];
            let lid = Pose::pivot(
                rx(1.95 * opened),
                hinge,
                add(hinge, [0., -14. * landing(1), 0.]),
            );
            let h = 13. * opened.max(0.).powf(0.8);
            let glow = smooth(opened * 2.5) * 1.15;
            render(
                view(0.52, -0.34),
                &|r| {
                    let g = &r[3..];
                    match r[1] as usize {
                        0 => STILL.place(g),
                        1 => lid.place(g),
                        _ => {
                            let area = (g[7] + 0.13 * t).rem_euclid(1.);
                            let (s, c) = (TAU * r[2]).sin_cos();
                            let (x, z) = (27. * area.sqrt() * c, 14. * area.sqrt() * s);
                            let n = unit([2. * h * x / 729., -1., 2. * h * z / 196.]);
                            let b = glow * smooth(area / 0.12) * smooth((1. - area) / 0.1);
                            (add([x, -4. - h * (1. - area), z], xyz(g)), n, b)
                        }
                    }
                },
                &clear,
            );
        }
        "figure2_a" => figure(t, lock, landing(1), landing(2), render),
        "git4_d" => {
            let yaw = 0.42 + 0.32 * smooth(t - 1.) * (TAU * (t - 2.) / 6.5).sin();
            let graph = Pose {
                mat: ry(yaw),
                ..STILL
            };
            render(view(0., -0.3), &|r| graph.place(&r[3..]), &clear);
        }
        "pickaxe3_e" => pickaxe(t, lock, landing(2), render),
        "prism3" => polished(t, render),
        "read7_a" => tome(t, lock, render),
        "read7_b" => spectacles(t, lock, render),
        "writing2_a" => nib(t, lock, landing(2), &seed.extra, render),
        "writing2_b" => strike(t, lock, landing(3), &seed.extra, render),
        _ => unreachable!("unmapped sketch {name}"),
    }
}

fn figure(
    t: f32,
    lock: f32,
    body: f32,
    head: f32,
    render: impl FnOnce(Mat, Placement<'_>, Occlusion<'_>),
) {
    let blend = smooth((t - MORPH - 0.2) / 1.7);
    let camera = view(0., -0.34 * blend);
    let tip = 11. * blend * smooth((t - lock + 0.4) / 1.2);
    let radius = 60. - 6. * blend;
    let ys: [f32; 8] = [-19.5, -17., -13., -8., -2., 5., 13., 25.];
    let widths = ys.map(|y| 36. * (1. - ((y - 25.) / 46.).powi(2)).max(0.).sqrt());
    let hide = |part, [x, y, z]: V3| {
        let at = y / camera[1][1];
        if part != 0 || z >= at * camera[2][1] {
            return 1.;
        }
        let mut width = (169. - (at + 37.).powi(2)).max(0.).sqrt();
        for i in 0..ys.len() - 1 {
            if (ys[i]..=ys[i + 1]).contains(&at) {
                width = width.max(mix(
                    widths[i],
                    widths[i + 1],
                    (at - ys[i]) / (ys[i + 1] - ys[i]),
                ));
                break;
            }
        }
        if width > 0. {
            1. - 0.9 * smooth((width + 1.5 - (x - at * camera[0][1]).abs()) / 3.)
        } else {
            1.
        }
    };
    render(
        camera,
        &|r| {
            let g = &r[3..];
            match r[1] as usize {
                1 => Pose {
                    offset: [0., 8. * body, 0.],
                    ..STILL
                }
                .place(g),
                2 => Pose {
                    offset: [0., -10. * head, 0.],
                    ..STILL
                }
                .place(g),
                _ => {
                    let a = TAU * g[7] + t * FLOW;
                    let (s, c) = a.sin_cos();
                    let (s2, c2) = (2. * a).sin_cos();
                    let (sw, cw) = (a - 1.3 * t).sin_cos();
                    let y = 26. * s2 * (1. - blend) + 4. * blend + tip * sw;
                    let tangent = [
                        radius * c,
                        52. * c2 * (1. - blend) + tip * cw,
                        -radius * s * blend,
                    ];
                    let [tx, ty, _] = mv(camera, tangent);
                    let glow = if blend > 0. {
                        0.3 + 0.7 * tx.hypot(ty) / norm(tangent).max(f32::MIN_POSITIVE)
                    } else {
                        1.
                    };
                    (add([radius * s, y, radius * c * blend], xyz(g)), ZERO, glow)
                }
            }
        },
        &hide,
    );
}

fn pickaxe(t: f32, lock: f32, lift: f32, render: impl FnOnce(Mat, Placement<'_>, Occlusion<'_>)) {
    let c = if t >= lock + 0.1 { t - lock - 0.1 } else { -1. };
    let bites = [0.18, 0.9, 1.62, 2.34];
    let hit = bites.iter().rposition(|&b| b <= c);
    let (size, jolt) = hit.map_or((1., 0.), |i| {
        let age = c - bites[i];
        (
            1. - 0.12 * (i as f32 + ease(age / 0.15)),
            1.6 * (-age / 0.09).exp() * (40. * age).sin(),
        )
    });
    let swing = |a| {
        let mat = mm(
            mm(ry(0.3), rz(a)),
            [[0.8, 0., 0.], [0., 0.8, 0.], [0., 0., 0.8]],
        );
        Pose::pivot(mat, [0., 36., 0.], mv(ry(0.3), [30., 32., 0.]))
    };
    let impact = swing(-1.13);
    let strike_at = add(mv(impact.mat, [-35., -31., 0.]), impact.offset);
    let face = unit([0.62, -0.62, 0.48]);
    let mid = sub(strike_at, scale(face, 17.1 * size + jolt));
    let chunk = mm(ry(0.1 * t), rx(0.3));
    let beat = c.rem_euclid(0.72);
    let angle = if !(0. ..2.88).contains(&c) {
        -0.5
    } else if beat < 0.18 {
        -0.5 - 0.63 * (beat / 0.18).powi(2)
    } else if beat < 0.3 {
        -1.13
    } else {
        -1.13 + 0.63 * smooth((beat - 0.3) / 0.42)
    };
    let mut pick = swing(angle);
    pick.offset[1] -= 12. * lift;
    render(
        view(0., -0.22),
        &|r| {
            let g = &r[3..];
            match r[1] as usize {
                0 => (
                    add(mid, scale(mv(chunk, xyz(g)), size)),
                    mv(chunk, xyz(&g[3..])),
                    size * size,
                ),
                1 => {
                    let (sin, cos) = (TAU * r[2]).sin_cos();
                    let b = (g[7] * 7.31).fract();
                    let dir = unit(add(
                        face,
                        scale([b.sqrt() * cos, b.sqrt() * sin, b - 0.5], 0.9),
                    ));
                    let origin = add(strike_at, scale(sub(dir, face), 7.));
                    let group = (g[7] * 2.) as usize % 2;
                    let since = (group..4)
                        .step_by(2)
                        .filter_map(|i| {
                            let age = c - bites[i];
                            (age >= 0.).then_some(age)
                        })
                        .last()
                        .unwrap_or(-1.);
                    if !(0. ..=1.1).contains(&since) {
                        return (origin, ZERO, 0.);
                    }
                    let reach = (12. + 12. * (g[7] * 3.7).fract()) * (1. - (-since / 0.16).exp())
                        + 7. * since;
                    let p = add(
                        add(origin, scale(dir, reach)),
                        add(xyz(g), [0., -4. * since, 0.]),
                    );
                    let glow = 1.2 * smooth(since / 0.1) * (1. - smooth((since - 0.2) / 0.85));
                    (p, ZERO, glow)
                }
                _ => pick.place(g),
            }
        },
        &|_, _| 1.,
    );
}

fn polished(t: f32, render: impl FnOnce(Mat, Placement<'_>, Occlusion<'_>)) {
    let x = (t / 1.5).min(1.);
    let turn = 0.46 * (1.5 * (x.powi(3) - 0.5 * x.powi(4)) + (t - 1.5).max(0.));
    let camera = view(turn, 0.30);
    let close = 3.15;
    let beam = close - 0.3;
    let slots = [0., 0.22, 0.42, 0.6, 0.76, 0.9];
    let front =
        |start: f32, length: f32, head: f32| (1. + head) * travel((t - start) / length, 0.15);
    let core = 0.8
        + 0.2 / 6.
            * (0..6)
                .map(|k| smooth((t - beam - k as f32 * 0.1 - 0.72) / 0.5))
                .sum::<f32>();
    let settle = 1. + 0.15 * (smooth((t - close + 0.15) / 0.3) - smooth((t - close - 0.15) / 0.8));
    let cage: [f32; 6] = slots.map(|slot| front(1.25 + slot, 1., 0.8));
    let beams: [f32; 6] = std::array::from_fn(|k| front(beam + k as f32 * 0.1, 0.9, 0.9));
    render(
        camera,
        &|r| {
            let g = &r[3..];
            let slot = g[9] as usize;
            let b = match g[8] as usize {
                0 => core,
                1 => smooth((cage[slot] - g[7]) / 0.8) * settle,
                _ => smooth((beams[slot] - g[7]) / 0.9),
            };
            same(g, b * 1.02)
        },
        &|_, _| 1.,
    );
}

fn tome(t: f32, lock: f32, render: impl FnOnce(Mat, Placement<'_>, Occlusion<'_>)) {
    let c = cycle(t, lock - 0.35, 5.5).max(0.);
    let camera = view(0.42 + 0.04 * (TAU * t / 7.).sin(), 0.62);
    let lift = smooth((c - 2.4 + 0.05) / 0.3);
    let land = smooth((c - 5.2 + 0.5) / 0.4);
    render(
        camera,
        &|r| {
            let g = &r[3..];
            match r[1] as usize {
                3 => {
                    let d = (c - g[8] * 1.2) / 1.2 * 312. - 35. - (g[9] * 42. - 5. + g[10]);
                    let lit = smooth((d + 35.) / 70.) * (1. - if g[8] == 0. { land } else { lift });
                    let glow =
                        0.3 + 0.85 * lit + 0.25 * (-((d - 14.) / 24.).powi(2)).exp() * (1. - lift);
                    same(g, glow)
                }
                4 => {
                    let s = g[0];
                    let f = travel((c - 2.4 - 0.3 * s) / 2.5, 0.3);
                    let rise = 7. * (1. - (1. - s).powf(2.4));
                    let x = 42. * s.max(0.03);
                    let z = rise + 0.8;
                    let th = z.atan2(x);
                    let (sine, cosine) = mix(th, PI - th, f).sin_cos();
                    let rho = x.hypot(z);
                    let gone = if c > 2.4 {
                        smooth((c - 5.2 + 0.05) / 0.3)
                    } else {
                        1. - smooth(c / 0.5)
                    };
                    if gone > 0.999 {
                        ([42. * s, g[1], rise], ZERO, 0.)
                    } else {
                        (
                            [rho * cosine, g[1], rho * sine],
                            ZERO,
                            (0.55 + 0.75 * (PI * f).sin()) * (1. - gone),
                        )
                    }
                }
                _ => same(g, 1.),
            }
        },
        &|_, _| 1.,
    );
}

fn spectacles(t: f32, lock: f32, render: impl FnOnce(Mat, Placement<'_>, Occlusion<'_>)) {
    let elapsed = (t - lock + 0.4).max(0.);
    let steps = (elapsed / 1.7).floor();
    let up = 7.2 * (steps + travel(elapsed.rem_euclid(1.7) / 0.7, 0.3));
    let mat = ry(0.2 * (TAU * t / 7.).sin() - 0.04);
    let glasses = Pose { mat, ..STILL };
    render(
        view(0.3, 0.16),
        &|r| {
            let g = &r[3..];
            if r[1] == 0. {
                return glasses.place(g);
            }
            let x = (g[0] - 11. * elapsed + 17.5).rem_euclid(35.) - 17.5;
            let y = (g[9] * 7.2 - up + 18.).rem_euclid(36.) - 18. + g[10];
            let q = (1. - (x * x + y * y) / 289.).max(0.);
            let mag = 1. + 0.38 * q;
            let (x, y) = (x * mag, y * mag);
            let glow = smooth((14.1 - x.hypot(y)) / 5.) * (0.85 + 0.8 * q);
            (mv(mat, [(2. * g[8] - 1.) * 21. + x, y, -1.4]), ZERO, glow)
        },
        &|_, _| 1.,
    );
}

fn settle(g: &[f32], k: f32) -> Place {
    (
        [g[0], g[1] - 0.8 * (1. - k), g[2] + 1.6 * (1. - k)],
        xyz(&g[3..]),
        k * (1. + 0.12 * (1. - k)),
    )
}

fn nib(
    t: f32,
    lock: f32,
    lift: f32,
    words: &[f32],
    render: impl FnOnce(Mat, Placement<'_>, Occlusion<'_>),
) {
    let rows = [(-19., 24.), (-2., 24.), (15., 4.)];
    let times = [0., 1.95, 3.9];
    let done = 4.65;
    let gone = done + 0.3;
    let c = cycle(t, lock + 0.15, gone + 1.3);
    let nib_at = || {
        if c < 0. {
            return [-26., -19., 5.];
        }
        let mut word_offset = 3;
        for (i, (y, end)) in rows.into_iter().enumerate() {
            let count = 2 * words[i] as usize;
            let t1 = times[i] + (end + 26.) / 40.;
            if c < t1 {
                let x = -26. + 40. * (c - times[i]);
                let over_word = words[word_offset..word_offset + count]
                    .chunks_exact(2)
                    .any(|p| (p[0] - 1. ..=p[1] + 1.).contains(&x));
                let gap = if over_word { 0. } else { 1. };
                return [x, y - 0.8 * gap, 2. * gap];
            }
            if i < 2 && c < t1 + 0.7 {
                let f = smooth((c - t1) / 0.7);
                let arc = (PI * f).sin();
                return [
                    mix(end, -26., f),
                    mix(y, rows[i + 1].0, f) - 3. * arc,
                    6. * arc,
                ];
            }
            word_offset += count;
        }
        let f = smooth(c - gone);
        let arc = (PI * f).sin();
        let raised = 2. * smooth((c - done) / 0.3);
        [
            mix(4., -26., f),
            mix(15., -19., f) - 4. * arc,
            mix(raised, 5., f) + 6. * arc,
        ]
    };
    let tip = add(nib_at(), [0., -10. * lift, 0.]);
    let hand = unit([0.5, 0.64, 0.4]);
    let mat = mm(rz(hand[0].atan2(-hand[1])), rx(-hand[2].asin()));
    let pen = Pose {
        mat,
        offset: tip,
        glow: 1.,
    };
    let camera = view(-0.18 + 0.05 * (TAU * t / 10.).sin(), -0.12);
    let from = mv(camera, tip);
    let to = mv(camera, add(tip, mv(mat, [0., -48., 0.])));
    let plane = |[x, y, z]: V3| [x / (1. - z / 320.), y / (1. - z / 320.), 0.];
    let origin = plane(from);
    let axis = sub(plane(to), origin);
    let len_sq = dot(axis, axis).max(f32::MIN_POSITIVE);
    let hide = |part, p: V3| {
        if part > 1 {
            return 1.;
        }
        let p2 = sub(plane(p), origin);
        let k = (dot(p2, axis) / len_sq).clamp(0., 1.);
        if p[2] > mix(from[2], to[2], k) - 1.5 {
            return 1.;
        }
        1. - 0.92 * smooth((4.8 - norm(sub(p2, scale(axis, k)))) / 2.)
    };
    render(
        camera,
        &|r| {
            let g = &r[3..];
            match r[1] as usize {
                0 => same(g, 1.),
                1 => {
                    let w = times[g[8] as usize] + (g[0] + 26.) / 40.;
                    let off = gone + 0.2 * g[8] + 0.3 * r[2];
                    let seen = c - 0.12;
                    if seen < w || c >= off + 0.8 {
                        return same(g, 0.);
                    }
                    if c < off {
                        return settle(g, smooth((seen - w) / 0.12));
                    }
                    let u = smooth((c - off) / 0.8);
                    let p = add(xyz(g), scale([3. * (g[7] - 0.5), -9. - 5. * r[2], 7.], u));
                    (p, ZERO, (1. - u).powi(2))
                }
                _ => pen.place(g),
            }
        },
        &hide,
    );
}

fn strike(
    t: f32,
    lock: f32,
    lift: f32,
    spans: &[f32],
    render: impl FnOnce(Mat, Placement<'_>, Occlusion<'_>),
) {
    let start = lock + 0.1;
    let first = [spans[0], spans[1], 0.9];
    let span = |k: usize| &spans[2 + k % 4 * 5..][..5];
    let clock = |now: f32| {
        (now >= start).then(|| {
            (
                ((now - start) / 3.6).floor() as usize,
                (now - start).rem_euclid(3.6),
            )
        })
    };
    let across = |c: f32, from: f32, length: f32| ((c - from) / length).clamp(0., 1.);
    let (cursor, blink) = if let Some((k, c)) = clock(t) {
        let s = span(k);
        let (lo, hi) = (s[2] - 1.8, s[3] + 1.8);
        let cursor = if c < 0.5 {
            let (x, y) = if k == 0 {
                (first[0], first[1])
            } else {
                let prev = span(k - 1);
                (prev[3] + 1.8, prev[4])
            };
            let f = smooth(c / 0.5);
            [mix(x, lo, f), mix(y, s[4], f), 1.2]
        } else {
            let x = if c < 1.35 {
                mix(lo, hi, across(c, 0.5, 0.5))
            } else if c < 2.4 {
                mix(hi, lo, across(c, 1.35, 0.45))
            } else {
                mix(lo, hi, across(c, 2.4, 0.5))
            };
            [x, s[4], 1.2]
        };
        (
            cursor,
            (1. ..1.35).contains(&c) || (1.8..2.4).contains(&c) || c >= 2.9,
        )
    } else {
        ([first[0], first[1], 1.2], true)
    };
    let cursor = Pose {
        offset: add(cursor, [0., -8. * lift, 0.]),
        glow: if blink {
            0.3 + 0.7 * smooth(0.5 + (TAU * t / 1.05).cos())
        } else {
            1.
        },
        ..STILL
    };
    let seen = clock(t - 0.12);
    let camera = view(-0.16 + 0.05 * (TAU * t / 10.).sin(), -0.1);
    render(
        camera,
        &|r| {
            let g = &r[3..];
            let part = r[1] as usize;
            if part == 0 {
                return same(g, 1.);
            }
            if part == 3 {
                return cursor.place(g);
            }
            let Some((k, c)) = seen else {
                return if part == 1 {
                    same(g, 1.)
                } else {
                    (first, FRONT, 0.)
                };
            };
            let s = span(k);
            let (a, b, y) = (s[2], s[3], s[4]);
            if part == 1 && (g[8] != s[0] || g[9] != s[1]) {
                return same(g, 1.);
            }
            let here = if part == 1 {
                xyz(g)
            } else {
                [
                    mix(a - 0.8, b + 0.8, g[7]),
                    y + if g[9] == 0. { -0.55 } else { 0.55 },
                    0.9,
                ]
            };
            let n = if part == 1 { xyz(&g[3..]) } else { FRONT };
            let f = (here[0] - a + 1.8) / (b - a + 3.6);
            let back = 1.35 + 0.45 * (1. - f);
            let typed = 2.4 + 0.5 * f;
            if c < 0.5 + 0.5 * f {
                return (here, n, if part == 1 { 1. } else { 0. });
            }
            if c < back {
                return (here, n, if part == 1 { 0.42 } else { 1. });
            }
            if part == 1 && c >= typed {
                return settle(g, smooth((c - typed) / 0.1));
            }
            let u = smooth((c - back) / 0.4);
            if u < 1. {
                let p = add(here, scale([2.5 * (g[7] - 0.5), -4. - 4. * r[2], 4.], u));
                return (p, ZERO, 0.75 * (1. - u).powi(2));
            }
            if part == 1 {
                return same(g, 0.);
            }
            let next = span(k + 1);
            (
                [mix(next[2] - 0.8, next[3] + 0.8, g[7]), next[4], 0.9],
                FRONT,
                0.,
            )
        },
        &|_, _| 1.,
    );
}

#[derive(Clone, Copy)]
struct Camera {
    view: Mat,
    scale: f32,
    persp: f32,
    span: f32,
}

impl Camera {
    fn put(self, p: V3, glow: f32, back: f32) -> Target {
        let p = mv(self.view, scale(p, self.scale));
        let (x, y, depth, z) = project(p, self.persp, self.span);
        let glow = glow * (back + (1. - back) * smooth(0.5 + p[2] / (12. * self.scale)));
        [x, y, depth * glow.max(0.), z]
    }

    fn lit(self, p: V3, glow: f32, normal: V3, two_sided: bool) -> Target {
        let p = mv(self.view, scale(p, self.scale));
        let (x, y, depth, z) = project(p, self.persp, self.span);
        let glow = if normal != ZERO && glow > 0. {
            let nz = dot(self.view[2], normal);
            (0.35 + 0.65 * smooth(0.5 + if two_sided { nz.abs() } else { nz })) * glow
        } else {
            glow
        };
        [x, y, depth * glow, z]
    }
}

fn tools(persp: f32, name: &str, seed: &Seeds, t: f32, out: &mut [Target], gates: &mut [f32]) {
    let wave = |period: f32| (TAU * t / period).sin();
    let (yaw, pitch, k, span) = match name {
        "book2_a" => (-0.3 + 0.12 * wave(8.), 0.85, 1., 40.),
        "globe3_a" => (0., 0., 1.1, 40.),
        "globe3_c" => (-0.12 + 0.08 * wave(9.), -0.1, 1.1, 36.),
        "message2_c" => (-0.3 + 0.14 * wave(8.), -0.1, 1.05, 36.),
        "message3_a" => (-0.3 + 0.1 * wave(8.5), -0.1, 1.1, 36.),
        "overlook3_b" => (-0.15 + 0.06 * wave(10.), -0.55, 1., 44.),
        "overlook3_d" => (0., -0.62, 0.95, 46.),
        "prompt2_c" => (-0.36 + 0.14 * wave(8.), -0.16, 1.1, 40.),
        _ => unreachable!("unmapped tool {name}"),
    };
    let camera = Camera {
        view: view(yaw, pitch),
        scale: k,
        persp,
        span: span * k,
    };
    let mut render = |place: &dyn Fn(&Row) -> (V3, f32, f32)| {
        for ((target, row), gate) in out.iter_mut().zip(&seed.rows).zip(gates.iter_mut()) {
            let (p, glow, back) = place(row);
            if t > 1.4
                && match name {
                    "overlook3_d" => row[3] != 0.,
                    "prompt2_c" => row[3] == 2.,
                    "globe3_a" => row[3] < 2. && glow != row[4],
                    _ => false,
                }
            {
                *gate = 6.;
            }
            *target = camera.put(p, glow, back);
        }
    };
    match name {
        "book2_a" => {
            let ph = (t - 0.7).rem_euclid(3.6);
            let turns: [f32; 3] =
                std::array::from_fn(|i| PI * smooth((ph - i as f32 * 0.42) / 1.1));
            let page_z = |x: f32| 7. * ((x.abs() / 18.).min(1.) * PI / 2.).sin();
            render(&|r| {
                if r[3] != 3. {
                    return (xyz(r), r[4], 1.);
                }
                let (th, radius, y) = (turns[r[4] as usize], r[5], r[6]);
                if th <= 0. || th >= PI {
                    return (
                        [
                            if th <= 0. { radius } else { -radius },
                            y,
                            page_z(radius) + 0.6,
                        ],
                        0.,
                        1.,
                    );
                }
                let a = th - 0.55 * th.sin() * (radius / 48.).powf(1.5);
                let (s, c) = a.sin_cos();
                let b = 1.15 * smooth(th / 0.35) * smooth((PI - th) / 0.35);
                (
                    [radius * c, y, page_z(radius) * c.abs() + 0.6 + radius * s],
                    b,
                    1.,
                )
            });
        }
        "globe3_a" => {
            let a = TAU * t / 6.;
            let (lx, ly) = (17. * a.sin(), -4. + 11. * (2. * a).sin());
            let lens = [lx, ly, (1600. - lx * lx - ly * ly).max(0.).sqrt() + 7.];
            let globe = view(0.22 * t, -0.35);
            render(&|r| {
                let kind = r[3] as usize;
                if kind >= 2 {
                    let (a, across) = (r[4], r[5]);
                    let (s, c) = across.sin_cos();
                    if kind == 2 {
                        let radius = 15. + 1.6 * c;
                        return (
                            add(lens, [radius * a.cos(), radius * a.sin(), 1.6 * s]),
                            0.8,
                            1.,
                        );
                    }
                    let width = 1.9 + 1.2 * a;
                    let along = 16. + 22. * a;
                    let diagonal = std::f32::consts::FRAC_1_SQRT_2;
                    return (
                        add(
                            lens,
                            [
                                diagonal * (along - width * c),
                                diagonal * (along + width * c),
                                6.6 * a + width * s,
                            ],
                        ),
                        0.9,
                        1.,
                    );
                }
                let mut p = mv(globe, xyz(&r[5..]));
                let mut b = r[4];
                let (dx, dy) = (p[0] - lx, p[1] - ly);
                if p[2] > 0. && dx.hypot(dy) < 15. {
                    p[0] = lx + 1.6 * dx;
                    p[1] = ly + 1.6 * dy;
                    b = if (1.6 * dx).hypot(1.6 * dy) < 14. {
                        1.3 * b
                    } else {
                        0.
                    };
                }
                (p, b, 0.3)
            });
        }
        "globe3_c" => {
            let globe = view(0.3 * t, -0.35);
            let center = [-34., 0., 0.];
            let results = [22., 0., -22.];
            let sources = [0.45_f32, -0.1, 0.25, -0.4].map(|lat| {
                let (s, c) = lat.sin_cos();
                [
                    -34. + 26. * c * 0.8_f32.sin(),
                    -26. * s,
                    26. * c * 0.8_f32.cos(),
                ]
            });
            render(&|r| {
                if r[3] != 2. {
                    return (add(center, mv(globe, sub(xyz(r), center))), r[4], 0.3);
                }
                let slot = r[4] as usize;
                let (m, f, jy, loose, lag) = (r[5], r[6], r[7], r[8], r[9]);
                let beat = (t / 1.7 + slot as f32 + 0.6).rem_euclid(4.);
                let (band, a) = (beat as usize, beat.fract());
                let step = smooth(a / 0.4);
                let source = sources[slot];
                let (x, y) = (2. + m, jy);
                match band {
                    0 => {
                        let s = smooth((a - 0.25 - 0.35 * (1. - f)) / 0.4);
                        if s == 0. {
                            return (source, 0., 1.);
                        }
                        let end = [x, y + results[0], 0.];
                        let mid = [(source[0] + x) / 2., source[1].min(end[1]) - 12., 16.];
                        let p = add(
                            add(
                                scale(source, (1. - s).powi(2)),
                                scale(mid, 2. * s * (1. - s)),
                            ),
                            scale(end, s * s),
                        );
                        (p, 0.35 + 0.8 * s, 1.)
                    }
                    1 | 2 => (
                        [x, y + mix(results[band - 1], results[band], step), 0.],
                        1.15,
                        1.,
                    ),
                    _ if a < 0.5 => (
                        [
                            x + loose * step,
                            y + results[2] - (12. + 6. * lag) * step,
                            10. * step,
                        ],
                        1.15 * (1. - step).powi(2),
                        1.,
                    ),
                    _ => (source, 0., 1.),
                }
            });
        }
        "message2_c" => {
            render(&|r| {
                let (look, slot, x, y, z, sx, sy, lag) =
                    (r[4], r[5], r[6], r[7], r[8], r[9], r[10], r[11]);
                let cx = if slot as usize % 2 == 0 { -12. } else { 12. };
                let look = if r[3] == 0. && look > 0.9 {
                    0.3 * look
                } else {
                    look
                };
                let a = (t / 2.6 + slot + 0.5).rem_euclid(4.);
                if a >= 3. {
                    return ([cx + x + sx, 42. + y + sy, z], 0., 1.);
                }
                let loose =
                    1. - smooth((a - 0.15 * lag) / 0.6) + smooth((a - 2.4 + 0.15 * lag) / 0.6);
                let b = (1.15 - 0.4 * a / 3.) * (1. - loose.min(1.));
                (
                    [
                        cx + x + sx * loose,
                        42. - 28. * a + y + sy * loose - 4. * (a - 2.).max(0.) * loose,
                        z - 6. * a,
                    ],
                    look * b,
                    1.,
                )
            });
        }
        "message3_a" => {
            let lines = [8., -8., -24.];
            render(&|r| {
                if r[3] == 0. {
                    return (xyz(r), r[4] * if r[4] < 0.9 { 0.95 } else { 0.3 }, 1.);
                }
                let (slot, m, y, loose, lag) = (r[4], r[5], r[6], r[7], r[8]);
                let beat = (t / 1.5 + slot + 0.7).rem_euclid(4.);
                let (band, a) = (beat as usize, beat.fract());
                let (x, z) = (-38. + m, 5.6);
                match band {
                    0 => {
                        let pen = (a - 0.32) * 123. - m;
                        let k = smooth(pen / 6.);
                        if k <= 0. {
                            return ([x, y + lines[0], z], 0., 1.);
                        }
                        (
                            [x, y + lines[0] + 2.5 * (1. - k), z - 2. * (1. - k)],
                            k * (1.15 + 0.1 * (-pen / 8.).exp()),
                            1.,
                        )
                    }
                    1 | 2 => (
                        [x, y + mix(lines[band - 1], lines[band], smooth(a / 0.3)), z],
                        1.15,
                        1.,
                    ),
                    _ if a < 0.45 => {
                        let u = smooth(a / 0.4);
                        (
                            [
                                x + loose * u,
                                y + lines[2] - (10. + 6. * lag) * u,
                                z + 10. * u,
                            ],
                            1.15 * (1. - u).powi(2),
                            1.,
                        )
                    }
                    _ => ([x, y + lines[0], z], 0., 1.),
                }
            });
        }
        "overlook3_b" => {
            let cube = ry(0.35 * t);
            let bob = 1.5 * wave(4.);
            let n = ((t + 0.6) / 2.6).floor() as usize % 3;
            let ph = (t + 0.6).rem_euclid(2.6);
            let e = smooth((ph - 1.3) / 1.3);
            let places = [-34., 0., 34.];
            let cards: [(f32, f32, f32, f32, f32); 3] = std::array::from_fn(|row| {
                let p = (row + n) % 3;
                if p < 2 {
                    (mix(places[p], places[p + 1], e), 0., 0., 1., 1.)
                } else {
                    let (s, c) = (-TAU * e).sin_cos();
                    (
                        mix(34., -34., e),
                        30. * (PI * e).sin(),
                        s,
                        c,
                        (0.2 + 0.8 * (0.5 + 0.5 * c)).powi(2),
                    )
                }
            });
            render(&|r| {
                if r[4] < 0. {
                    return (
                        add(mv(cube, [r[0], r[1] + 40., r[2]]), [0., -40. + bob, 0.]),
                        r[5],
                        1.,
                    );
                }
                let (z, lift, s, c, glow) = cards[r[4] as usize];
                (
                    [
                        r[6],
                        24. - lift + r[8] * s - r[7] * c,
                        z + r[8] * c + r[7] * s,
                    ],
                    r[5] * glow,
                    1.,
                )
            });
        }
        "overlook3_d" => {
            let cube = ry(0.45 * t);
            let bob = -2. * wave(3.6);
            let depths: [(f32, f32); 3] = std::array::from_fn(|row| {
                let z = (30. * (row as f32 + 0.5) + 9. * t).rem_euclid(90.) - 45.;
                (z, smooth((z + 45.) / 18.) * smooth((45. - z) / 18.))
            });
            render(&|r| {
                let kind = r[3] as usize;
                if kind == 0 {
                    return (
                        add(mv(cube, [r[0], r[1] + 36., r[2]]), [0., -36. + bob, 0.]),
                        r[4],
                        1.,
                    );
                }
                let (z, fade) = depths[r[4] as usize];
                if kind == 1 {
                    ([-44. + r[5], 30., z + r[6]], 1.05 * fade, 1.)
                } else {
                    ([r[0], 30., z + r[7]], 1.15 * fade, 1.)
                }
            });
        }
        "prompt2_c" => {
            let lean = rx(0.3);
            let rows: [(f32, f32, f32); 5] = std::array::from_fn(|j| {
                let y = 14. - (12.5 * j as f32 + 5. * t).rem_euclid(62.5);
                let lift = smooth((-28. - y) / 16.);
                (y, lift, 1.15 * smooth((10. - y) / 6.) * (1. - lift).powi(2))
            });
            render(&|r| {
                if r[3] != 2. {
                    let look = r[4] * if r[3] == 0. && r[4] > 0.9 { 0.35 } else { 1. };
                    return (mv(lean, xyz(r)), look, 1.);
                }
                let (y, lift, b) = rows[r[4] as usize];
                let p = [
                    -44. + r[5] + r[6] * lift,
                    y + r[7] - 4. * lift * (1. + r[8]),
                    5.5 + 14. * lift,
                ];
                (mv(lean, p), b, 1.)
            });
        }
        _ => unreachable!(),
    }
}

type SystemPlacement<'a> = &'a dyn Fn(&Row) -> (V3, f32, V3, bool);

fn system(persp: f32, name: &str, seed: &Seeds, now: f32, t: f32, out: &mut [Target]) {
    let wave = |period: f32| (TAU * now / period).sin();
    let mut render = |yaw, pitch, size, place: SystemPlacement<'_>| {
        let camera = Camera {
            view: view(yaw, pitch),
            scale: size,
            persp,
            span: 46.,
        };
        for (target, row) in out.iter_mut().zip(&seed.rows) {
            let (p, b, n, two_sided) = place(row);
            *target = camera.lit(p, b, n, two_sided);
        }
    };
    match name {
        "cog2_a" => {
            let angle = -0.70_f32;
            let w = 0.85 * (t - 0.7 * (1. - (-t / 0.7).exp()));
            let r1 = angle - 0.3 * TAU / 10. + w;
            let r2 = angle + PI - 0.8 * TAU / 7. - w * 10. / 7.;
            let center = [-13., 10., 0.];
            let centers = [
                center,
                add(center, [42.5 * angle.cos(), 42.5 * angle.sin(), 0.]),
            ];
            let rotations = [rz(r1), rz(r2)];
            render(0.24 + 0.1 * wave(12.), -0.2, 1.3, &|r| {
                let (kind, a, radius, depth) = system_grain(r);
                let (gear, part) = (kind / 10, kind % 10);
                let m = rotations[gear];
                let (s, c) = a.sin_cos();
                let radial = [c, s, 0.];
                let pos = if part == 4 {
                    [radius * c - depth * s, radius * s + depth * c, 3.5]
                } else {
                    [radius * c, radius * s, depth]
                };
                let n = if part == 1 { mv(m, radial) } else { FRONT };
                (
                    add(mv(m, pos), centers[gear]),
                    [1.1, 1., 0.55, 1.05, 0.8][part],
                    n,
                    false,
                )
            });
        }
        "eye2_c" => {
            let h = 25. * ease((t - 0.3) / 0.55);
            let gazes = [[0., 0.], [-0.5, 0.06], [0.46, -0.2], [0.12, 0.24]];
            let ph = (t - 1.).max(0.).rem_euclid(5.6);
            let k = (ph / 1.4) as usize;
            let f = if t >= 1. {
                ease((ph - 1.4 * k as f32) / 0.26)
            } else {
                1.
            };
            let p = gazes[(k + 3) % 4];
            let q = gazes[k];
            let gaze = mm(ry(mix(p[0], q[0], f)), rx(mix(p[1], q[1], f)));
            render(0.18 * wave(13.), -0.1, 1.15, &|r| {
                let (kind, a, b, c) = system_grain(r);
                if kind == 0 {
                    let taper = 1. - a * a;
                    let p = [
                        52. * a,
                        -b * h * taper + c * (0.35 + 0.65 * taper),
                        14. * taper,
                    ];
                    return (p, if b > 0. { 1.12 } else { 0.95 }, ZERO, false);
                }
                let (s, z) = a.sin_cos();
                let n = [s * b.cos(), s * b.sin(), z];
                let n = if kind == 3 { n } else { mv(gaze, n) };
                let p = add(scale(n, 30.), [0., 0., -18.]);
                let open = smooth((h * (1. - (p[0] / 52.).powi(2)) - p[1].abs() - 1.) / 2.5);
                let glow = [0., 0.8, if c == 0. { 1.05 } else { 0.85 }, 0.38][kind] * open;
                (p, glow, n, false)
            });
        }
        "film2_b" => {
            let length = seed.extra[0];
            let path = &seed.extra[1..];
            let count = path.len() / 3 - 1;
            render(0.12 * wave(12.), -0.18, 1., &|r| {
                let (role, at, across, _) = system_grain(r);
                let s = (at + 15. * t).rem_euclid(length) / length;
                let f = s * count as f32;
                let i = (f as usize).min(count - 1);
                let start = xyz(&path[i * 3..]);
                let delta = sub(xyz(&path[(i + 1) * 3..]), start);
                let p = add(start, scale(delta, f - i as f32));
                let [tx, ty, tz] = unit(delta);
                let [ax, ay, az] = unit([-ty * tx, 1. - ty * ty, -ty * tz]);
                let n = [ty * az - tz * ay, tz * ax - tx * az, tx * ay - ty * ax];
                let glow =
                    [1.05, 0.95, 0.9, 0.32][role] * smooth(s / 0.12) * smooth((1. - s) / 0.12);
                (add(p, scale([ax, ay, az], across)), glow, n, true)
            });
        }
        "film3_c" => {
            let ph = (t - 0.7).max(0.).rem_euclid(3.4);
            let since = ph - 1.86;
            let a = if ph < 0.25 {
                0.
            } else if ph < 1.55 {
                0.36 * ease((ph - 0.25) / 0.9)
            } else if ph < 1.75 {
                0.36 + 0.03 * smooth((ph - 1.55) / 0.2)
            } else if ph < 1.86 {
                0.39 * (1. - ((ph - 1.75) / 0.11).powi(2))
            } else {
                0.05 * (since * 26.).sin().abs() * (-since / 0.06).exp()
            };
            let flash = if since >= 0. {
                (-since / 0.16).exp()
            } else {
                0.
            };
            let kick = if (0. ..0.6).contains(&since) {
                let d = since / 0.04;
                d * (1. - d).exp()
            } else {
                0.
            };
            let jolt = 1.3 * kick;
            let (sin, cos) = a.sin_cos();
            render(0.32 + 0.1 * wave(11.), -0.14 - 0.03 * kick, 1.08, &|r| {
                let (kind, x, y, b) = system_grain(r);
                let b_flash = if b > 1.1 { b * (1. + 0.35 * flash) } else { b };
                let (p, glow, n) = match kind {
                    0 => ([x, y + jolt, 2.], b, FRONT),
                    1 => ([-40., x + jolt, 2. * y], 0.5, [-1., 0., 0.]),
                    2 => ([x, y + jolt, 2.], b_flash, FRONT),
                    3 => {
                        let (dx, dy) = (x + 40., y + 15.);
                        (
                            [
                                -40. + dx * cos + dy * sin,
                                -15. - dx * sin + dy * cos + jolt,
                                2.6,
                            ],
                            b_flash,
                            FRONT,
                        )
                    }
                    _ => (
                        [-40. + 5. * x.cos(), -15. + 5. * x.sin() + jolt, 2.4],
                        0.55,
                        ZERO,
                    ),
                };
                (p, glow, n, false)
            });
        }
        "power2_a" => {
            let ph = cycle(t, 0.9, 4.4);
            let shut = smooth((ph - 1.3) / 0.9) * (1. - ease((ph - 2.9) / 0.9));
            let line = -32. * 0.62_f32.cos();
            let ring = |a: f32, r: f32, s: f32, c: f32| {
                let (sa, ca) = a.sin_cos();
                (
                    [(32. + r * c) * sa, -(32. + r * c) * ca, r * s],
                    [c * sa, -c * ca, s],
                )
            };
            render(0.3 * wave(10.), -0.14, 1.25, &|r| {
                let (kind, a, b, c) = system_grain(r);
                let (sine, cosine) = (b + 0.9 * t).sin_cos();
                if kind == 0 {
                    let (p, n) = ring(a, 4.4 + c, sine, cosine);
                    return (p, 1., n, false);
                }
                let by = -48. + 40. * a;
                let bar = [4.4 * cosine, by, 4.4 * sine];
                let bn = [cosine, 0., sine];
                if shut <= 0. {
                    return (bar, 1.05, bn, false);
                }
                let reach = ((by - line).abs() / 21.).min(1.);
                let e = if shut < 1. {
                    smooth(shut * 1.6 - 0.6 * reach)
                } else {
                    1.
                };
                let (p, n) = ring(c * 0.97 * reach, 4.4, sine, cosine);
                (
                    add(bar, scale(sub(p, bar), e)),
                    1.05,
                    if e > 0.5 { n } else { bn },
                    false,
                )
            });
        }
        "spinner2_a" => {
            let roll = rz(0.3);
            render(0.15 * wave(13.), -0.38, 1.35, &|r| {
                let (kind, a, b, c) = system_grain(r);
                if kind == 0 {
                    let (s, y) = a.sin_cos();
                    let (st, ct) = (b - 0.35 * t).sin_cos();
                    let normal = mv(roll, [s * ct, y, s * st]);
                    (scale(normal, 12.), 0.85, normal, false)
                } else {
                    let (st, ct) = (a + 0.8 * t).sin_cos();
                    let lift = 0.9 * (1.3 * t + c).sin();
                    (mv(roll, [b * ct, lift, b * st]), 0.95, ZERO, false)
                }
            });
        }
        "spinner2_b" => {
            render(0.12 * wave(13.), -0.62, 1.35, &|r| {
                let (kind, th, b, _) = system_grain(r);
                let (phi, radius, glow) = if kind < 2 {
                    (10. * th - 1.7 * t + PI * kind as f32, 9. + b, 1.05)
                } else {
                    (b, 9., 0.42)
                };
                let (sp, cp) = phi.sin_cos();
                let (st, ct) = (th + 0.18 * t).sin_cos();
                let radius_inner = 30. + radius * cp;
                (
                    [radius_inner * ct, radius * sp, radius_inner * st],
                    glow,
                    [cp * ct, sp, cp * st],
                    false,
                )
            });
        }
        "spinner2_c" => {
            render(0.18 * wave(13.), -0.55, 1.3, &|r| {
                let (kind, th, s, _) = system_grain(r);
                let th = th + 0.42 * t;
                let (sh, ch) = (th / 2.).sin_cos();
                let (sa, ca) = (th + 0.2 * t).sin_cos();
                let radius = 30. + 11. * s * ch;
                (
                    [radius * ca, 11. * s * sh, radius * sa],
                    [1.1, 1., 0.45][kind],
                    [sh * ca, -ch, sh * sa],
                    true,
                )
            });
        }
        "tiles2_a" | "tiles2_c" => {
            let (poses, size) = tiles(name, t);
            render(0.32 + 0.1 * wave(12.), -0.22, size, &|r| {
                let (kind, x, y, edge) = system_grain(r);
                let (m, at) = poses[kind - 10];
                (
                    add(mv(m, [x, y, 0.]), at),
                    0.6 + 0.55 * edge,
                    mv(m, FRONT),
                    false,
                )
            });
        }
        _ => unreachable!("unmapped system form {name}"),
    }
}

fn system_grain(r: &Row) -> (usize, f32, f32, f32) {
    (r[2] as usize, r[3], r[4], r[5])
}

fn tiles(name: &str, t: f32) -> ([(Mat, V3); 4], f32) {
    let slots = [
        [-22., -16.5, 0.],
        [22., -16.5, 0.],
        [22., 16.5, 0.],
        [-22., 16.5, 0.],
    ];
    if name == "tiles2_a" {
        let scatter = [
            ([-15., -11., 12.], 0.35, 0.5),
            ([15., -12., -10.], -0.3, -0.45),
            ([14., 12., 10.], 0.4, -0.5),
            ([-16., 11., -12.], -0.35, 0.45),
        ];
        let phase = cycle(t, 1.6, 4.4);
        let poses = std::array::from_fn(|k| {
            let th = k as f32;
            let f = if phase < 0. {
                1. - ease((t - 0.45 - 0.1 * th) / 0.45)
            } else {
                0.5 * smooth((phase - 1.5) / 1.1) * (1. - ease((phase - 2.6 - 0.09 * th) / 0.42))
            };
            let (p, pitch, yaw) = scatter[k];
            (view(yaw * f, pitch * f), add(slots[k], scale(p, f)))
        });
        return (poses, 1.05);
    }
    let elapsed = (t - 0.9).max(0.);
    let moves = (elapsed / 1.4) as usize;
    let q = ease(elapsed.rem_euclid(1.4) / 0.85);
    let mut slot = [1, 2, 3, 4];
    let mut gap = 0;
    for _ in 0..moves % 12 {
        let next = (gap + 1) % 4;
        let k = slot.iter().position(|&s| s == next).unwrap();
        slot[k] = gap;
        gap = next;
    }
    let poses = std::array::from_fn(|k| {
        if k == 3 {
            return (ID, ZERO);
        }
        let p = slots[slot[k]];
        if slot[k] != (gap + 1) % 4 {
            return (ID, p);
        }
        let d = sub(slots[gap], p);
        let bump = (PI * q).sin();
        let at = add(add(p, scale(d, q)), [0., 0., 6. * bump]);
        (
            view(0.12 * bump * d[0] / 44., -0.12 * bump * d[1] / 33.),
            at,
        )
    });
    (poses, 1.2)
}
