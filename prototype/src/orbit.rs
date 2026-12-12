use std::f64::consts::TAU;

const PLANETS: usize = 10;
const SHRINK: f64 = 1.0 - 0.3 * (7.0 / 9.0);
const SPREAD: f64 = 1.0 + 0.16 * (7.0 / 9.0);
const EDGE: f64 = 370.0 - 24.0;
const REACH: f64 = 1.95;
const SYSTEM_WIDTH: f64 = 2.67;
const SYSTEM_HEIGHT: f64 = 1.92;
const NAME_GAP: f64 = 8.0;
const NAME_ROW: f64 = 14.0 + 8.0;
const NAME_SPACE: f64 = 24.0;
const MOON_ORBIT: f64 = 2.35;
const MOON_ASPECT: f64 = 0.68;

#[derive(Clone, Copy, Default)]
struct Place {
    x: f64,
    y: f64,
    depth: f64,
    radius: f64,
}

impl Place {
    fn name_top(self) -> f64 {
        self.y + SYSTEM_HEIGHT * self.radius + NAME_GAP
    }
}

struct Planet {
    seat: f64,
    phase: f64,
    rhythm: f64,
    size: f64,
    lap: f64,
    moon_at: f64,
    moon_roll: f64,
    moon_sizes: [f64; 2],
    name_half: f64,
    behind: f64,
    low: f64,
    lift: f64,
    place: Place,
}

impl Planet {
    fn new(seed: [f32; 12]) -> Self {
        let [
            seat,
            phase,
            rhythm,
            size,
            lap,
            moon_at,
            moon_roll,
            moon0,
            moon1,
            name_half,
            behind,
            low,
        ] = seed.map(f64::from);
        Self {
            seat,
            phase,
            rhythm,
            size,
            lap,
            moon_at,
            moon_roll,
            moon_sizes: [moon0, moon1],
            name_half,
            behind,
            low,
            lift: 0.0,
            place: Place::default(),
        }
    }

    fn place(&mut self, trace_phase: f64) {
        let seat = self.seat + trace_phase;
        let (sin, depth) = (seat - 0.22 * (2.0 * seat).sin()).sin_cos();
        let radius = 15.0 * SHRINK * (1.0 + 0.16 * depth) * self.size * (1.0 + 0.16 * self.lift);
        let side = (EDGE - SYSTEM_WIDTH * radius).max(0.0);
        let foot = 303.0 - 24.0 - self.low - NAME_GAP - 14.0;
        self.place = Place {
            x: soft_limit(250.0 * SPREAD * sin, -side, side),
            y: soft_limit(
                24.0 + 66.0 * (0.6 + 0.4 * SPREAD * SPREAD) * depth,
                -120.0 + 24.0 + REACH * radius,
                foot,
            ),
            depth,
            radius,
        };
        self.low = SYSTEM_HEIGHT * radius;
    }
}

pub struct Orbit {
    planets: [Planet; PLANETS],
    name_spans: [[f64; 2]; PLANETS],
    trace_phase: f64,
    hover: Option<usize>,
    hover_k: f64,
    hover_a: f64,
}

impl Orbit {
    pub fn new(seeds: Vec<[f32; 12]>) -> Self {
        let seeds: [[f32; 12]; PLANETS] = seeds.try_into().expect("expected ten planet seeds");
        let mut planets = seeds.map(Planet::new);
        for planet in &mut planets {
            planet.place(0.0);
        }
        Self {
            name_spans: place_names(&planets),
            planets,
            trace_phase: 0.0,
            hover: None,
            hover_k: 0.0,
            hover_a: 0.0,
        }
    }

    pub fn step(&mut self, dt: f32, hover: Option<usize>, closing: f32) {
        let dt = f64::from(dt).clamp(0.0, 0.1);
        self.hover = hover.filter(|&index| index < PLANETS);
        let hovered = f64::from(u8::from(self.hover.is_some()));
        self.hover_k += (hovered - self.hover_k) * (1.0 - (-dt / 0.3).exp());
        self.hover_a = ramp(self.hover_a, hovered, dt / 0.25);
        self.trace_phase +=
            0.09 * (1.0 - self.hover_k) * dt * (1.0 + 9.0 * smooth(f64::from(closing) / 0.14));

        // Python fits names against the last drawn positions before advancing the planets.
        self.name_spans = place_names(&self.planets);
        let lift_ease = 1.0 - (-dt / 0.22).exp();
        for (index, planet) in self.planets.iter_mut().enumerate() {
            let lift = f64::from(u8::from(self.hover == Some(index)));
            planet.lift += (lift - planet.lift) * lift_ease;
            planet.phase += dt * planet.rhythm;
            planet.place(self.trace_phase);

            let Place {
                x,
                y,
                depth,
                radius,
            } = planet.place;
            let r = REACH * radius;
            let behind = depth < 0.0 && x.abs() < 70.0 + r && y.abs() < 32.0 + r;
            planet.behind = ramp(planet.behind, f64::from(u8::from(behind)), dt / 0.5);
        }
    }

    pub fn hit(&self, x: f32, y: f32) -> Option<usize> {
        let mut nearest = None;
        let mut best = f64::INFINITY;
        for (index, planet) in self.planets.iter().enumerate() {
            let place = planet.place;
            let (dx, dy) = (f64::from(x) - place.x, f64::from(y) - place.y);
            let reach = REACH * place.radius;
            let distance = dx * dx + dy * dy;
            if dx.abs() <= reach && dy.abs() <= reach && distance < best {
                nearest = Some(index);
                best = distance;
            }
        }
        nearest
    }

    pub fn bodies(&self) -> Vec<[f32; 12]> {
        let mut bodies = vec![[0.0; 12]; 3 * PLANETS];
        let moon_open = (1.0 - MOON_ASPECT * MOON_ASPECT).sqrt();
        for (index, planet) in self.planets.iter().enumerate() {
            let Place {
                x,
                y,
                depth,
                radius,
            } = planet.place;
            let pointed = self.hover == Some(index);
            let dim = if pointed {
                1.0
            } else {
                1.0 - 0.45 * self.hover_k
            };
            let light = (1.0 - 0.85 * smooth(planet.behind)) * dim;
            let spin = TAU * planet.phase / planet.lap;
            let grain_rad = 1.12 * (1.15 + 0.12 * depth);
            let [left, right] = self.name_spans[index];
            let fit = right - left;
            let name_light = if pointed {
                0.90 + 0.10 * self.hover_a
            } else {
                0.90 * dim * smooth((depth + 0.25) / 0.4)
            };
            let mut alpha = (0.70 + 0.3 * (0.5 + 0.5 * depth)) * name_light;
            if alpha <= 0.01 || (!pointed && fit < 32.0 && fit < 2.0 * planet.name_half - 0.5) {
                alpha = 0.0;
            }
            bodies[index] = [
                x,
                y,
                radius,
                light,
                spin,
                grain_rad,
                depth,
                planet.lift,
                left + planet.name_half,
                planet.place.name_top(),
                alpha,
                planet.name_half,
            ]
            .map(|value| value as f32);

            let (roll_sin, roll_cos) = planet.moon_roll.sin_cos();
            for (moon, moon_size) in planet.moon_sizes.into_iter().enumerate() {
                let angle = planet.moon_at + TAU * (0.2 * moon as f64) - TAU * planet.phase / 18.0;
                let (sin, cos) = angle.sin_cos();
                let (px, py) = (MOON_ORBIT * cos, MOON_ORBIT * MOON_ASPECT * sin);
                let mx = roll_cos * px - roll_sin * py;
                let my = roll_sin * px + roll_cos * py;
                let mz = MOON_ORBIT * moon_open * sin;
                let cover = if mz < 0.0 {
                    smooth((mx.hypot(my) - (1.0 - moon_size)) / (2.0 * moon_size))
                } else {
                    1.0
                };
                let moon_light = light * cover * (0.86 + 0.14 * mz / MOON_ORBIT);
                bodies[PLANETS + 2 * index + moon] = [
                    x + mx * radius,
                    y + my * radius,
                    moon_size * radius,
                    moon_light,
                    spin,
                    grain_rad * 0.9,
                    mz,
                    planet.lift,
                    0.0,
                    0.0,
                    0.0,
                    0.0,
                ]
                .map(|value| value as f32);
            }
        }
        bodies
    }

    pub fn trace_phase(&self) -> f32 {
        self.trace_phase as f32
    }
}

fn place_names(planets: &[Planet; PLANETS]) -> [[f64; 2]; PLANETS] {
    let tops = planets.each_ref().map(|planet| planet.place.name_top());
    let hard: [[f64; 2]; PLANETS] = std::array::from_fn(|index| {
        let x = planets[index].place.x;
        let top = tops[index];
        let (mut lo, mut hi) = (-EDGE, EDGE);
        if top - 8.0 < 32.0 && -32.0 < top + NAME_ROW {
            if x >= 0.0 {
                lo = 78.0;
            } else {
                hi = -78.0;
            }
        }
        for (other, planet) in planets.iter().enumerate() {
            let Place {
                x: ox,
                y: oy,
                radius,
                ..
            } = planet.place;
            let reach = REACH * radius;
            if other != index && oy - reach < top + NAME_ROW && top - 8.0 < oy + reach {
                if ox >= x {
                    hi = hi.min(ox - reach - 8.0);
                } else {
                    lo = lo.max(ox + reach + 8.0);
                }
            }
        }
        if lo <= hi {
            [lo, hi]
        } else {
            [(lo + hi) / 2.0; 2]
        }
    });
    let mut names: [[f64; 2]; PLANETS] = std::array::from_fn(|index| {
        let planet = &planets[index];
        let [lo, hi] = hard[index];
        let width = (2.0 * planet.name_half).min(hi - lo);
        [
            (planet.place.x - planet.name_half).min(hi - width).max(lo),
            width,
        ]
    });
    let mut order: [usize; PLANETS] = std::array::from_fn(|index| index);
    order.sort_by(|&p, &q| planets[p].place.x.total_cmp(&planets[q].place.x));
    let mut pairs = [(0, 0); PLANETS * (PLANETS - 1) / 2];
    let mut pair_count = 0;
    for (index, &p) in order.iter().enumerate() {
        for &q in &order[index + 1..] {
            if (tops[p] - tops[q]).abs() < NAME_ROW {
                pairs[pair_count] = (p, q);
                pair_count += 1;
            }
        }
    }
    let pairs = &pairs[..pair_count];

    for _ in 0..8 {
        for &(p, q) in pairs {
            let overlap = names[p][0] + names[p][1] + NAME_SPACE - names[q][0];
            if overlap > 0.0 {
                let left = names[p][0] - hard[p][0];
                let right = hard[q][1] - names[q][0] - names[q][1];
                let shift = left.min((overlap / 2.0).max(overlap - right));
                names[p][0] -= shift;
                names[q][0] += right.min(overlap - shift);
            }
        }
    }
    for &(p, q) in pairs {
        names[p][1] = names[p][1]
            .min(names[q][0] - NAME_SPACE - names[p][0])
            .max(0.0);
    }
    names.map(|[x, width]| {
        let left = x.min(EDGE - width).max(-EDGE);
        [left, left + width]
    })
}

fn ramp(value: f64, target: f64, delta: f64) -> f64 {
    value + (target - value).clamp(-delta, delta)
}

fn smooth(value: f64) -> f64 {
    let k = value.clamp(0.0, 1.0);
    k * k * (3.0 - 2.0 * k)
}

fn soft_limit(mut value: f64, lo: f64, hi: f64) -> f64 {
    const WIDTH: f64 = 16.0;
    if lo >= hi {
        return (lo + hi) / 2.0;
    }
    if value > hi - WIDTH {
        value = hi - WIDTH * (-(value - hi + WIDTH) / WIDTH).exp();
    }
    if value < lo + WIDTH {
        value = lo + WIDTH * ((value - lo - WIDTH) / WIDTH).exp();
    }
    value
}
