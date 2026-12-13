use std::f64::consts::{FRAC_PI_2, SQRT_2, TAU};
use std::sync::OnceLock;

const GRAINS: usize = 640;
const OPEN: f64 = 0.24;
const SHUT_DELAY: f64 = 0.45 * 0.18;
const SHUT: f64 = 0.22;
const GATHER: f64 = 0.22;
const GATHER_LAG: f64 = 0.12;
const DISSOLVE: f64 = 0.20;
const DISSOLVE_LAG: f64 = 0.10;

fn seeds() -> &'static [[f32; 6]; GRAINS] {
    static SEEDS: OnceLock<[[f32; 6]; GRAINS]> = OnceLock::new();
    SEEDS.get_or_init(|| {
        let data = miniz_oxide::inflate::decompress_to_vec_zlib(include_bytes!("../card.z"))
            .expect("viewer dust seed data");
        assert_eq!(data.len(), GRAINS * 24);
        std::array::from_fn(|i| {
            std::array::from_fn(|j| {
                let offset = i * 24 + j * 4;
                f32::from_le_bytes(data[offset..offset + 4].try_into().unwrap())
            })
        })
    })
}

fn ease_out(progress: f64) -> f64 {
    1.0 - (1.0 - progress.clamp(0.0, 1.0)).powi(3)
}

fn arc_radius(radius: f64, band: f64) -> f64 {
    if radius > band { radius - band } else { radius }
}

/// Write up to 640 rows of `[x, y, brightness, z]` in centered logical pixels with y down.
/// Width and height describe the fully open outer box. Times use seconds on the same clock.
/// `age` measures time since opening began. `close_age` measures time since closing began.
/// Use -1 for `close_age` until closing begins. Inactive rows are zero.
/// Turns 1, 2, and 3 mean listening, speaking, and thinking or transcribing.
/// Listening uses the same level for every band. Speaking uses the supplied voice level.
/// Brightness is the viewer's glow before the renderer applies grain weights.
pub fn targets(
    now: f32,
    age: f32,
    close_age: f32,
    width: f32,
    height: f32,
    turn: u32,
    level: f32,
    out: &mut [[f32; 4]],
) {
    let len = out.len().min(GRAINS);
    let out = &mut out[..len];
    out.fill([0.0; 4]);
    let (now, age, close_age) = (f64::from(now), f64::from(age), f64::from(close_age));
    let (width, height) = (f64::from(width), f64::from(height));
    if !width.is_finite()
        || !height.is_finite()
        || width <= 0.0
        || height <= 0.0
        || close_age >= DISSOLVE + DISSOLVE_LAG
    {
        return;
    }

    // Recover the standard matte from the outer short side and two equal margins.
    let short_side = width.min(height);
    let margin = (0.03 * short_side / 1.06).clamp(16.0, 26.0);
    let band = (0.35 * margin).min(6.0);
    let safe_radius = (SQRT_2 * margin - 8.0) / (SQRT_2 - 1.0);
    let full_radius = (1.8 * margin)
        .min(44.0)
        .min(safe_radius)
        .min(short_side / 2.0);
    let full_perimeter =
        2.0 * (width + height - 4.0 * full_radius) + TAU * arc_radius(full_radius, band);

    let opened = (age / OPEN).min(1.0 - ((close_age - SHUT_DELAY) / SHUT).clamp(0.0, 1.0));
    let scale = 0.94 + 0.06 * ease_out(opened);
    let (half_w, half_h) = (scale * width / 2.0, scale * height / 2.0);
    let radius = scale * full_radius;
    let (corner_x, corner_y) = (half_w - radius, half_h - radius);
    let inner_radius = arc_radius(radius, band);
    let arc = FRAC_PI_2 * inner_radius;
    let edge_w = 2.0 * corner_x;
    let edge_h = 2.0 * corner_y;
    let mut end = 0.0;
    let ends = [edge_w, arc, edge_h, arc, edge_w, arc, edge_h, arc].map(|length| {
        end += length;
        end
    });
    let perimeter = ends[7];
    let active = ((0.42 * perimeter).round_ties_even() as usize).clamp(260, GRAINS);
    let drift = (now * 10.0 / full_perimeter).rem_euclid(1.0);
    let wave = (now / 18.0).rem_euclid(1.0);
    let head = (now * 0.42).rem_euclid(1.0);
    let level = f64::from(level.clamp(0.0, 1.0));
    let (voice_offset, voice_glow) = match turn {
        1 => {
            let heard = level.powf(1.2);
            (10.0 * heard, 1.0 + 0.6 * heard)
        }
        2 => (4.0 * level, 1.0 + 0.4 * level),
        _ => (0.0, 1.0),
    };

    for (row, seed) in out.iter_mut().take(active).zip(seeds()) {
        let [u, pull, offset, lag, freq, phase] = seed.map(f64::from);
        let mut gather = ease_out((age - lag * GATHER_LAG) / GATHER);
        if close_age >= 0.0 {
            let p = ((close_age - (1.0 - lag) * DISSOLVE_LAG) / DISSOLVE).clamp(0.0, 1.0);
            gather = gather.min(1.0 - p * p * (3.0 - 2.0 * p));
        }
        if gather <= 0.0 {
            continue;
        }

        let q = (u + drift).rem_euclid(1.0);
        let offset = offset * 0.72 - band + (1.0 - gather) * pull + voice_offset;
        let mut glow = (1.75 + 0.18 * (TAU * (q - wave)).cos()) * gather * voice_glow;
        if turn == 3 {
            glow *= 0.65 + (-10.0 * (head - q).rem_euclid(1.0)).exp();
        }

        let distance = q * perimeter;
        let segment = ends.partition_point(|&end| end <= distance).min(7);
        let along = distance - if segment == 0 { 0.0 } else { ends[segment - 1] };
        let (x, y) = match segment {
            0 => (-corner_x + along, -half_h - offset),
            2 => (half_w + offset, -corner_y + along),
            4 => (corner_x - along, half_h + offset),
            6 => (-half_w - offset, corner_y - along),
            _ => {
                let angle = (segment / 2) as f64 * FRAC_PI_2 - FRAC_PI_2 + along / inner_radius;
                let (sin, cos) = angle.sin_cos();
                let x = if segment <= 3 { corner_x } else { -corner_x };
                let y = if segment == 1 || segment == 7 {
                    -corner_y
                } else {
                    corner_y
                };
                let r = radius + offset;
                (x + r * cos, y + r * sin)
            }
        };
        let phase = now * freq + phase;
        *row = [
            (x + 0.5 * phase.sin()) as f32,
            (y + 0.5 * (1.3 * phase).cos()) as f32,
            glow as f32,
            0.0,
        ];
    }
}
