use std::f32::consts::{PI, TAU};

type Point = [f32; 4];

fn ease(t: f32) -> f32 {
    let t = t.clamp(0., 1.);
    t * t * t * (10. + t * (6. * t - 15.))
}

fn band(distance: f32) -> f32 {
    (1. - distance.abs()).max(0.).powi(2)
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
            "cloud" => (down, 0.65),
            _ => return,
        };
        let lag = t - 0.7 * phase.clamp(0., 1.);
        let flash = weight * band(lag / 0.16) * if lag < 0. { ease(1. + lag / 0.025) } else { 1. };
        p[2] *= 1. + 0.42 * flash;
    }
}
