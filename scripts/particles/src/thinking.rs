use crate::pack::Form;
use std::{f32::consts::TAU, sync::OnceLock};

/// Alternate the rook with each of the forms that follow it.
pub const THINK: &[&str] = &["rook", "lattice", "astrolabe", "tesseract"];

const GRAINS: usize = 640;
type Seed = [f32; 8];

// Keep this order in sync with the bake in thinking_seeds.py.
pub const FORMS: &[&str] = &[
    "rook",
    "lattice",
    "astrolabe",
    "tesseract",
    "prism",
    "globe",
    "rows",
    "hourglass",
    "aperture",
    "quill",
    "scan",
    "spinner",
    "cloud",
    "question",
    "sink",
    "power",
    "figure",
    "exclaim",
    "chest",
    "sword",
    "pickaxe",
    "coins",
    "magnifier",
    "page",
    "prompt",
    "cog",
    "book",
    "message",
    "overlook",
    "eye",
    "film",
    "branch",
    "tiles",
];

fn seeds() -> &'static [Seed] {
    static SEEDS: OnceLock<Box<[Seed]>> = OnceLock::new();
    SEEDS.get_or_init(|| {
        let data = miniz_oxide::inflate::decompress_to_vec_zlib(include_bytes!("../thinking.z"))
            .expect("thinking grain seeds");
        assert_eq!(data.len(), FORMS.len() * (GRAINS + 1) * 32);
        // The bake stores equal byte positions together for better compression.
        let count = data.len() / 32;
        (0..count)
            .map(|row| {
                std::array::from_fn(|i| {
                    f32::from_le_bytes(std::array::from_fn(|j| data[(4 * i + j) * count + row]))
                })
            })
            .collect()
    })
}

/// Write 640 [x, y, brightness, z] targets in centered logical pixels.
/// Age starts at form entry, or at the start of transcription for rows.
pub fn targets(form: Form, name: &str, now: f32, age: f32, out: &mut [[f32; 4]]) -> bool {
    let Some(index) = FORMS.iter().position(|&form| form == name) else {
        return false;
    };
    let Some(out) = out.get_mut(..GRAINS) else {
        return false;
    };
    let start = index * (GRAINS + 1);
    let seeds = seeds();
    let [scale, dx, dy, ..] = seeds[start];
    let points = &seeds[start + 1..start + 1 + GRAINS];
    let age = age.max(0.);
    match name {
        "rook" => rook(form, points, out, now),
        "lattice" => lattice(form, points, out, now, age),
        "astrolabe" => astrolabe(form, points, out, now),
        "prism" | "tesseract" => {
            let (spin, tilt) = if name == "prism" {
                (0.46, 0.30)
            } else {
                (0.38, 0.34)
            };
            let view = View::new(now * form.spin.unwrap_or(spin), form.tilt.unwrap_or(tilt));
            evaluate(points, out, |[x, y, z, ..]| {
                view.target([x, y, z], form.persp.unwrap_or(310.), 46., 1.02)
            });
        }
        "globe" => {
            let view = View::new(now * form.spin.unwrap_or(0.35), form.tilt.unwrap_or(0.38));
            evaluate(points, out, |[x, y, z, ..]| {
                let [x, y, z] = view.turn([x, y, z]);
                let (light, depth) = shade(z, 46.);
                {
                    let q = 1. / (1. - z / form.persp.unwrap_or(f32::INFINITY));
                    [x * q, y * q, light, depth]
                }
            });
        }
        "rows" => rows(form, points, out, now, age),
        "hourglass" => hourglass(form, points, out, age),
        "aperture" => aperture(form, points, out, now),
        "quill" => quill(form, points, out, now, age),
        "scan" => scan(form, points, out, now, age),
        "spinner" => {
            let head = age * 1.25;
            evaluate(points, out, |[phase, side, ..]| {
                let (s, c) = (head - phase * TAU * (5. / 6.)).sin_cos();
                let radius = 42. + side * (0.6 + 2.4 * phase);
                [radius * c, radius * s, 1.3 - 0.8 * phase, 0.]
            });
        }
        "cloud" => {
            let breath = 1. + 0.05 * (now * TAU / 5.5).sin();
            evaluate(points, out, |[x, y, freq, phase, ..]| {
                [
                    x * breath + 3. * (now * freq + phase).sin(),
                    y * breath + 3. * (now * freq * 1.3 + phase).cos(),
                    1.,
                    0.,
                ]
            });
        }
        _ => evaluate(points, out, |[x, y, ..]| [x, y, 1., 0.]),
    }
    if [scale, dx, dy] != [1., 0., 0.] {
        for [x, y, ..] in out {
            *x = *x * scale + dx;
            *y = *y * scale + dy;
        }
    }
    true
}

fn evaluate(points: &[Seed], out: &mut [[f32; 4]], target: impl Fn(Seed) -> [f32; 4]) {
    for (point, row) in points.iter().zip(out) {
        *row = target(*point);
    }
}

#[derive(Clone, Copy)]
struct View {
    sy: f32,
    cy: f32,
    sp: f32,
    cp: f32,
}

impl View {
    fn new(yaw: f32, pitch: f32) -> Self {
        let (sy, cy) = yaw.sin_cos();
        let (sp, cp) = pitch.sin_cos();
        Self { sy, cy, sp, cp }
    }

    fn turn(self, [x, y, z]: [f32; 3]) -> [f32; 3] {
        let z1 = z * self.cy - x * self.sy;
        [
            x * self.cy + z * self.sy,
            y * self.cp - z1 * self.sp,
            y * self.sp + z1 * self.cp,
        ]
    }

    fn target(self, p: [f32; 3], perspective: f32, span: f32, boost: f32) -> [f32; 4] {
        let [x, y, z] = self.turn(p);
        let projection = 1. / (1. - z / perspective);
        let (light, depth) = shade(z, span);
        [x * projection, y * projection, light * boost, depth]
    }
}

fn shade(z: f32, span: f32) -> (f32, f32) {
    let depth = (z / span).clamp(-1., 1.);
    (0.30 + 1.08 * (0.5 + 0.5 * depth).powf(1.25), depth)
}

fn smooth(x: f32) -> f32 {
    let x = x.clamp(0., 1.);
    x * x * (3. - 2. * x)
}

fn rook(form: Form, points: &[Seed], out: &mut [[f32; 4]], now: f32) {
    let view = View::new(now * form.spin.unwrap_or(0.45), form.tilt.unwrap_or(0.38));
    evaluate(points, out, |[x, y, z, ..]| {
        // The crown uses the depth before pitch so its far battlements stay visible.
        let depth = ((z * view.cy - x * view.sy) / 40.).clamp(-1., 1.);
        let light = 0.58 + 0.70 * (0.5 + 0.5 * depth).powf(1.15);
        let [x, y, z] = view.turn([x, y, z]);
        {
            let q = 1. / (1. - z / form.persp.unwrap_or(f32::INFINITY));
            [x * q, y * q, light, depth]
        }
    });
}

fn lattice(form: Form, points: &[Seed], out: &mut [[f32; 4]], now: f32, age: f32) {
    let view = View::new(now * form.spin.unwrap_or(0.40), form.tilt.unwrap_or(-0.52));
    let breath = 0.5 - 0.5 * (TAU * age / 5.).cos();
    let part = 2. * breath * breath;
    let light: [f32; 18] = std::array::from_fn(|facet| {
        let (normal, edge) = if facet < 6 {
            let mut normal = [0.; 3];
            normal[facet / 2] = [-1., 1.][facet % 2];
            (normal, 1.)
        } else {
            let edge = facet - 6;
            let axis = edge / 4;
            let mut normal = [0.; 3];
            normal[(axis + 1) % 3] = [-0.7071, 0.7071][edge / 2 % 2];
            normal[(axis + 2) % 3] = [-0.7071, 0.7071][edge % 2];
            let mut direction = [0.; 3];
            direction[axis] = 1.;
            let [x, y, _] = view.turn(direction);
            (normal, 0.3 + 0.7 * x.hypot(y))
        };
        let [x, y, z] = view.turn(normal);
        let key = (-0.42 * x - 0.62 * y + 0.66 * z) / 0.9964_f32.sqrt();
        (0.55 + 0.75 * key.max(0.)) * smooth(z / 0.25) * edge
    });
    evaluate(points, out, |[x, y, z, weight, sx, sy, sz, facet]| {
        let [x, y, z] = view.turn([x + sx * part, y + sy * part, z + sz * part]);
        let p = 1. / (1. - z / form.persp.unwrap_or(320.));
        let depth = (z / 46.).clamp(-1., 1.);
        let glow = 0.855 + 0.378 * (0.5 + 0.5 * depth).powf(1.25);
        [x * p, y * p, weight * glow * light[facet as usize], depth]
    });
}

fn astrolabe(form: Form, points: &[Seed], out: &mut [[f32; 4]], now: f32) {
    let spin = now * form.spin.unwrap_or(0.50);
    let views = [
        View::new(spin * 0.7, form.tilt.unwrap_or(0.34)),
        View::new(-spin * 1.05, 0.75 + 0.25 * spin.sin()),
        View::new(spin * 1.45, 0.45),
        View::new(-spin, form.tilt.unwrap_or(0.34)),
    ];
    let pulse = 1. + 0.10 * (now * 2.4).sin();
    evaluate(points, out, |[x, y, z, ring, ..]| {
        let ring = ring as usize;
        let scale = if ring == 3 { pulse } else { 1. };
        views[ring].target(
            [x * scale, y * scale, z * scale],
            form.persp.unwrap_or(310.),
            48.,
            [1., 0.96, 0.98, 1.30][ring],
        )
    });
}

fn rows(form: Form, points: &[Seed], out: &mut [[f32; 4]], now: f32, age: f32) {
    const ROWS: [f32; 4] = [-24., -8., 8., 24.];
    let progress = age / 0.65;
    let row = (progress as usize).min(3);
    let pen = -50. + 100. * (progress - row as f32).clamp(0., 1.);
    let view = View::new(-0.18 + 0.08 * (now * 0.40).sin(), form.tilt.unwrap_or(0.20));
    evaluate(points, out, |[x, y, z, written, line, ..]| {
        let (p, boost) = if written < 0. {
            ([x, y, z], if z >= 0. { 1.02 } else { 0.56 })
        } else if written <= age {
            ([x, y, z], 1.18)
        } else {
            let u = (written * 37.).fract();
            let x = (pen + 2. + 20. * u).min(52.);
            let y = ROWS[row] + (y - ROWS[line as usize]) * (0.5 + 1.1 * u);
            ([x, y, 4.], 1.20 - 0.55 * u)
        };
        let [x, y, light, depth] = view.target(p, form.persp.unwrap_or(320.), 42., boost);
        [x - 2., y + 1.5, light, depth]
    });
}

fn hourglass(form: Form, points: &[Seed], out: &mut [[f32; 4]], age: f32) {
    let view = View::new(
        age * form.spin.unwrap_or(0.36) + 0.45,
        form.tilt.unwrap_or(0.32),
    );
    let front = View::new(0., form.tilt.unwrap_or(0.32));
    let arrive = (1. - age).max(0.);
    evaluate(points, out, |[x, y, z, phase, side, ..]| {
        if phase < 0. {
            let [x, y, light, depth] = view.target([x, y, z], form.persp.unwrap_or(320.), 44., 1.);
            return [x, y - 3., light, depth];
        }
        let cycle = (phase + age / 1.3).fract();
        if cycle < 0.25 {
            let [x, y, z] = view.turn([side, -3. - 3. * (phase * 37.).fract(), 0.]);
            return [x, y - 3., arrive, (z / 44.).clamp(-1., 1.)];
        }
        let u = (cycle - 0.25) / 0.75;
        let x = side * (0.35 + 0.75 * u);
        let y = -3. + 30. * u * u;
        let z = 0.7 * (phase * 19. + u * 4.).sin();
        let [x, y, z] = front.turn([x, y, z]);
        let p = 1. / (1. - z / form.persp.unwrap_or(320.));
        let look = smooth(u / 0.15) * (1. - smooth((u - 0.80) / 0.20));
        [
            x * p,
            y * p - 3.,
            arrive + (1. - arrive) * look * 1.35,
            (z / 44.).clamp(-1., 1.),
        ]
    });
}

fn aperture(form: Form, points: &[Seed], out: &mut [[f32; 4]], now: f32) {
    let time = (now * form.spin.unwrap_or(1.35) / 1.35).rem_euclid(3.) / 3.;
    let spin = time * TAU;
    let (s, c) = spin.sin_cos();
    let view = View::new(0.22 * c, form.tilt.unwrap_or(0.38) + 0.06 * s);
    let breath = 1. + 0.09 * s;
    evaluate(points, out, |[angle, a, b, kind, ..]| {
        let (p, boost) = match kind as u8 {
            0 => {
                let (s, c) = (angle + spin).sin_cos();
                let r = 18.5 * breath + a;
                ([r * c, r * s, b], 1.35)
            }
            1 => {
                let u = (a + time).fract();
                let r = 19.5 * breath + 36. * u.powf(1.15);
                let a = angle + spin - 2.35 * u;
                let (s, c) = a.sin_cos();
                let side = b * (0.6 + 1.4 * u);
                let z = 9. * (a * 2. - spin).sin() * u * (1. - u);
                let fade = (u / 0.12).min(1.) * ((1. - u) / 0.22).min(1.);
                (
                    [r * c - side * s, r * s + side * c, z],
                    0.45 + 0.85 * fade * (1. - 0.35 * u),
                )
            }
            _ => {
                let (s, c) = (angle + spin * 0.5).sin_cos();
                let r = a * breath;
                ([r * c, r * s, b], 0.58)
            }
        };
        view.target(p, form.persp.unwrap_or(300.), 44., boost)
    });
}

fn quill(form: Form, points: &[Seed], out: &mut [[f32; 4]], now: f32, age: f32) {
    const LIFE: f32 = 3.2;
    const SHOWN: f32 = LIFE * 0.86;
    const TIP: [f32; 2] = [-6., 47.];
    const HEIGHTS: [f32; 8] = [17., 9., 21., 11., 15., 8., 19., 12.];
    let stroke = |time: f32| {
        let u = 5.2 * time;
        let u = u - 0.55 * u.sin();
        let (s, c) = u.sin_cos();
        let lift = -HEIGHTS[(u / TAU) as usize % HEIGHTS.len()] * (1. - c) * 0.5;
        [8. * s - 0.35 * lift, lift]
    };
    let [ox, oy] = stroke(age);
    let arrive = (1. - age).max(0.);
    let view = View::new(
        0.22 * (now * form.spin.unwrap_or(0.5)).sin(),
        form.tilt.unwrap_or(0.10),
    );
    let (roll_s, roll_c) = (0.25 * (now * form.spin.unwrap_or(0.5) * 0.8 + 1.).sin()).sin_cos();
    let (lean_s, lean_c) = 34_f32.to_radians().sin_cos();
    evaluate(points, out, |[a, b, c, kind, ..]| {
        let (p, boost) = if kind == 3. {
            let ink_age = (a + age / LIFE).fract() * LIFE;
            let written = age - ink_age;
            if ink_age >= SHOWN || written < 0. {
                ([TIP[0] + ox + 2. * b, TIP[1] + oy + b, 0.], 0.25 * arrive)
            } else {
                let [x, y] = stroke(written);
                let fade = ((SHOWN - ink_age) / 0.7).min(1.);
                (
                    [TIP[0] + x - 26. * ink_age + 0.3 * b, TIP[1] + y + b, 0.],
                    (1. + 0.55 * (-ink_age / 0.25).exp()) * fade,
                )
            }
        } else {
            let u = a * roll_c - c * roll_s;
            let z = a * roll_s + c * roll_c;
            (
                [
                    TIP[0] + ox + u * lean_c + b * lean_s,
                    TIP[1] + oy + u * lean_s - b * lean_c,
                    z,
                ],
                [1.1, 1.5, 0.95][kind as usize],
            )
        };
        view.target(p, form.persp.unwrap_or(320.), 30., boost)
    });
}

fn scan(form: Form, points: &[Seed], out: &mut [[f32; 4]], now: f32, age: f32) {
    const PERIOD: f32 = 3.;
    const SWEEP: f32 = 2.4;
    const TOP: f32 = -44.;
    const SPAN: f32 = 88.;
    const RADIUS: f32 = 40.;
    let phase = age % PERIOD;
    let view = View::new(
        -0.35 + 0.30 * (TAU * now / (2. * PERIOD)).sin(),
        form.tilt.unwrap_or(-0.30),
    );
    let (s, c) = 0.12_f32.sin_cos();
    let bead = if phase <= SWEEP + 0.25 {
        TOP + SPAN * (phase / SWEEP).min(1.)
    } else {
        TOP
    };
    let scan = bead - RADIUS * (s - c * view.sp / view.cp);
    let ring = smooth(phase / 0.3) * smooth((SWEEP + 0.25 - phase) / 0.25);
    let settle = smooth((phase - SWEEP) / 0.7);
    evaluate(points, out, |[kind, a, b, ..]| {
        let (p, boost) = match kind as u8 {
            1 => {
                let y = -36. + 12. * b;
                let elapsed = phase - SWEEP * (y - TOP) / SPAN;
                let lit = if elapsed < 0. {
                    0.5
                } else {
                    1.15 + 1.1 * (-elapsed / 0.22).exp()
                };
                ([a, y, 0.], lit + (0.5 - lit) * settle)
            }
            2 => ([a, scan + b * s, b * c], 0.95 * ring),
            _ => (
                [a, scan + RADIUS * s + b, RADIUS * c],
                (2.7 - 0.2 * (a * a + b * b)) * ring,
            ),
        };
        view.target(p, form.persp.unwrap_or(320.), 44., boost)
    });
}
