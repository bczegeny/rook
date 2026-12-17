//! Targets use logical pixels and normalized depth. The GPU owns the resting pose.
use crate::voice::Voice;
use std::f32::consts::{PI, TAU};

type Point = [f32; 4];

fn ease(t: f32) -> f32 {
    let t = t.clamp(0., 1.);
    t * t * t * (10. + t * (6. * t - 15.))
}

fn band(distance: f32) -> f32 {
    (1. - distance.abs()).max(0.).powi(2)
}

fn polar(a: f32, r: f32, z: f32, light: f32) -> Point {
    let (s, c) = a.sin_cos();
    [r * c, r * s, light, z]
}

pub fn receptor(i: usize, voice: &Voice) -> Point {
    let side = if i < 256 { -1. } else { 1. };
    let rib = i / 64 % 4;
    let u = (i % 64) as f32 / 63.;
    let tip: f32 = [-22., -9., 9., 22.][rib];
    let level = voice.sample((8. * u).round() as usize);
    let bow = (PI * u).sin();
    let outer = rib == 0 || rib == 3;
    let twist = if outer { 14_f32.to_radians() * bow } else { 0. };
    [
        side * (60. - 55. * u - 4. * bow),
        tip * (1. - 0.78 * u) * twist.cos() - 6. * level - 4. * bow,
        0.38 + 0.75 * level + 0.15 * bow,
        tip.abs() * twist.sin() / 13. - 0.3 * u,
    ]
}

pub fn targets(name: &str, now: f32, age: f32, voice: &Voice, out: &mut [Point]) -> bool {
    if !matches!(
        name,
        "helix"
            | "ear"
            | "sphere"
            | "question"
            | "rook"
            | "rows"
            | "lattice"
            | "astrolabe"
            | "spinner2_a"
    ) {
        return false;
    }
    for (i, p) in out.iter_mut().enumerate() {
        let a = i as f32 * 2.399963;
        let (s, c) = a.sin_cos();
        let fiber = i / 80;
        let u = (i % 80) as f32 / 79.;
        let arch = (PI * u).sin();
        let scatter = 1.1 * s;
        *p = match name {
            "helix" | "ear" if i < 512 => receptor(i, voice),
            "helix" | "ear" => {
                let t = (i - 512) as f32 / 127. * PI;
                [
                    9. * t.cos() + scatter,
                    9. * t.sin() - 4. + c,
                    0.36 + voice.sample(8),
                    c * 0.5,
                ]
            }
            "rows" => {
                let shuttle = i >= 576;
                let progress = (age / 0.65).min(4.);
                let row = if shuttle {
                    (progress as usize).min(3)
                } else {
                    i / 144
                };
                let along = if shuttle {
                    progress - row as f32
                } else {
                    (i % 144) as f32 / 143.
                };
                let x = 100. * along - 50.;
                let z = 3. * (PI * along).sin() + c;
                let y = (row as f32 * 16. - 24.) * 0.20_f32.cos() + z * 0.20_f32.sin();
                let light = if shuttle {
                    0.16 + 0.38 * (1. - ease((age - 2.5) / 0.1))
                } else {
                    0.44 + 0.4 * band((progress - row as f32 - along) * 10.)
                        + 0.17 * along.powi(8) * (1. + (now * 4. + y).sin())
                };
                [
                    x * 0.18_f32.cos() - z * 0.18_f32.sin() + scatter,
                    y + if shuttle { s * 4. } else { s },
                    light,
                    z / 5.,
                ]
            }
            "sphere" if i < 480 => {
                let phi = TAU * fiber as f32 / 6. + 1.05 * u;
                let wave = voice.expansion(now, u + 0.015 * fiber as f32);
                let r = (36. + 8. * wave) * arch;
                let z = (PI * u).cos();
                let mut rib = polar(phi, r, z, 0.52 + 0.29 * z + wave);
                rib[0] += 0.26 * 24. * z + scatter;
                rib[1] += -0.22 * 24. * z + c;
                rib
            }
            "sphere" => polar(
                a,
                (5. + 2. * voice.intensity()) * ((i - 480) as f32 / 160.).sqrt(),
                c,
                0.20 + 0.2 * voice.intensity(),
            ),
            "question" => {
                let t = age % 2.4;
                let gap = 7. - 3. * ease(t / 0.3) * (1. - ease((t - 0.3) / 0.6));
                if i < 416 {
                    let f = i as f32 / 415.;
                    let b = PI + PI * 1.45 * f.min(0.76) / 0.76;
                    let k = ease((f - 0.76) / 0.24);
                    [
                        24. * b.cos() * (1. - k) + scatter,
                        (-12. + 20. * b.sin()) * (1. - k) + (15. - gap / 2.) * k + c,
                        0.4 + 0.14 * c,
                        s * 0.6,
                    ]
                } else if i < 576 {
                    let t = TAU * (i - 416) as f32 / 160.;
                    [
                        7. * t.sin() * (0.7 - 0.3 * t.cos()) + scatter,
                        15. + gap / 2. + 8. * (1. - t.cos()) + c,
                        0.4,
                        c,
                    ]
                } else {
                    [
                        1.5 * c,
                        15. + if i < 608 {
                            -gap / 2. - s.abs()
                        } else {
                            gap / 2. + s.abs()
                        },
                        0.75,
                        s,
                    ]
                }
            }
            "spinner2_a" => {
                let arm = i * 6 / 640;
                let u = (i * 6 % 640) as f32 / 640.;
                let turn = (arm as f32 + u) / 6.;
                polar(
                    arm as f32 * TAU / 6. + u * u * 0.93,
                    10. + 29. * u + scatter,
                    0.6 * c,
                    0.32 + band((turn - age / 1.6 + 0.5).rem_euclid(1.) * 10. - 5.),
                )
            }
            "astrolabe" if i >= 400 => {
                let b = 1.76 * PI * u + now * 0.58 + fiber as f32;
                let (sy, cy) = (fiber as f32 * PI / 3. + 0.24 * now).sin_cos();
                let (x, y) = (39. * b.cos() + scatter, 15. * b.sin() + c);
                [
                    x * cy - y * sy,
                    x * sy + y * cy,
                    0.52 + 0.25 * b.sin(),
                    b.sin(),
                ]
            }
            "astrolabe" => polar(a, 6. * (i as f32 / 400.).sqrt(), c, 0.10),
            "lattice" => {
                let dir = if fiber % 2 == 0 { 1. } else { -1. };
                let x = (u - 0.5) * 80.;
                [
                    x,
                    dir * x * 0.46 + ((fiber / 2) as f32 - 1.5) * 9. + scatter,
                    0.53 + 0.2 * dir,
                    dir * 0.6,
                ]
            }
            _ => {
                let t = (age % 1.6) / 1.6;
                let (x, y, z) = if fiber < 5 {
                    // The outer bundles flare at the base and fold into four battlements.
                    let column = fiber as f32 - 2.;
                    let x = column * (12. + 3. * (TAU * u).cos()) + 2.5 * (TAU * 2. * u).sin();
                    let y = 29. - u * 47. + 2. * (TAU * u).sin();
                    (x, y, 0.6 * (TAU * u).sin())
                } else if fiber == 7 {
                    let step = (u * 13.).min(12.999);
                    let part = step as usize;
                    let across = (part / 2) as f32;
                    let x =
                        -32. + 64. / 7. * (across + if part % 2 == 0 { step.fract() } else { 1. });
                    let height = if part % 2 == 0 { 1. } else { 1. - step.fract() };
                    let y = -19. - 12. * if part % 4 < 2 { height } else { 1. - height };
                    (x, y, arch * 0.8)
                } else {
                    let row = (fiber - 5) as f32;
                    (
                        (u - 0.5) * (68. - 4. * row),
                        30. - row * 44. - 5. * arch,
                        arch - 0.35,
                    )
                };
                let meet = band((x.abs() - 32. * (1. - ease(t / 0.7))) / 6.)
                    * band((y + 19.) / 10.)
                    * (1. - ease((t - 0.7) / 0.3));
                [x + scatter, y + c, 0.4 + 0.12 * z + 1.5 * meet, z]
            }
        }
    }
    true
}

// The location on the silhouette sets the phase, so a reassignment of seeds cannot move a contact.
pub fn contact(name: &str, now: f32, age: f32, out: &mut [Point]) {
    let t = if name == "power" || name == "power2_a" {
        age
    } else {
        age % 1.6
    };
    let pen = matches!(name, "writing2_a" | "writing2_b")
        .then(|| crate::sketch::pen_phase(name, now, age));
    for (i, p) in out.iter_mut().enumerate() {
        let [x, y, _, z] = *p;
        let r = x.hypot(y);
        let turn = y.atan2(x).rem_euclid(TAU) / TAU;
        let across = 0.5 + x / 92.;
        let down = 0.5 + y / 76.;
        let (phase, weight) = match name {
            "hourglass" => (down, band(x / (6. + 0.4 * y.abs()))),
            "aperture" => ((r - 13.) / 38., 1.),
            "prism" | "prism3" => (
                across,
                0.1 + 0.9 * band((y.abs() - 18. * (PI * across).sin()) / 12.),
            ),
            "globe" => (down, band(x / 9.) * (0.8 + 0.2 * z)),
            "globe3_a" | "globe3_c" => (across, band(y / 10.)),
            "tesseract" => crate::thinking::corner_phase(i),
            "prompt2_c" => (
                if x < 0. { 0.26 + y / 70. } else { across },
                if x < 0. { 1. } else { band((y - 11.) / 14.) },
            ),
            "message2_c" | "message3_a" => ((turn + 0.65).fract(), 1.),
            "book2_a" => (across, 0.45 + 0.55 * band(x / 10.)),
            "overlook3_b" | "overlook3_d" => (0.65 * down + 0.35 * x.abs() / 45., 1.),
            "writing2_a" | "writing2_b" => pen.as_ref().unwrap()(i),
            "read7_a" | "read7_b" => (across, band((y - 3.) / 9.)),
            "git4_d" => (down + 0.12 * x.abs() / 32., 0.55 + 0.45 * band(x / 12.)),
            "eye2_c" => (1. - r / 36., 1.),
            "cog2_a" => (
                0.5 + (x - y) / 26.,
                band((x + y) / 14.) * band((x - y) / 22.),
            ),
            "tiles2_a" | "tiles2_c" => (0.5 * (down + across), band(x.abs().min(y.abs()) / 13.)),
            "film2_b" | "film3_c" => (0.5 + x / 14., band((y.abs() - 22.) / 12.) * band(x / 16.)),
            "spinner" | "spinner2_b" | "spinner2_c" => (turn, 1.),
            "power" | "power2_a" => (0.5 + x / 28., band((y + 23.) / 17.)),
            "cloud" => {
                p[1] -= 10. * (1. - ease(age / 0.7));
                (down, 0.65)
            }
            _ => return,
        };
        let lag = t - 0.7 * phase.clamp(0., 1.);
        let flash = weight * band(lag / 0.16) * if lag < 0. { ease(1. + lag / 0.025) } else { 1. };
        p[2] *= 1. + 2.3 * flash;
        match name {
            "hourglass" => p[0] *= 1. - 0.36 * flash,
            "aperture" => {
                p[0] += flash * (x - y) * 0.11;
                p[1] += flash * (x + y) * 0.11;
            }
            "eye2_c" => {
                p[0] *= 1. - 0.14 * flash;
                p[1] *= 1. - 0.14 * flash;
            }
            "power" | "power2_a" => p[0] *= 1. - flash * 0.7,
            _ => (),
        }
    }
}
