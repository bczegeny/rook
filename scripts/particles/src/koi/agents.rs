//! Live miniature koi and the bubbles that follow their tails.
use super::common::*;
use crate::presence::MAX_GRAINS;
use std::sync::OnceLock;

const MAX_AGENTS: usize = 16;
const CHILDREN: usize = 6;
const ANATOMY: usize = 320;
const SLOTS: usize = 384;
const BUBBLE: usize = 48;
const HISTORY: usize = 160;
const SCALE: f64 = 0.48;
const RETURN_DURATION: f64 = 3.2;
const MENISCUS_COUNT: usize = 160;
// The hero and up to three transient stones share the GPU pool.
const AGENT_BUDGET: usize = MAX_GRAINS - COUNT - super::MAX_TRANSIENT_FLIGHTS * 560;

#[derive(Clone, Debug)]
pub struct AgentSpec {
    pub id: String,
    pub family: u32,
    pub seed: u32,
    pub children: usize,
    pub name_half: f64,
    pub landed: bool,
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct PondBounds {
    pub left: f64,
    pub right: f64,
    pub top: f64,
    pub bottom: f64,
    pub center_x: f64,
    pub center_y: f64,
    pub rx: f64,
    pub ry: f64,
    pub scale: f64,
    pub peek: bool,
    pub sign: f64,
    pub arc: f64,
    pub span: f64,
    pub hero_y: f64,
}

#[derive(Clone, Debug)]
pub struct AgentPlacement {
    pub id: String,
    pub index: usize,
    pub x: f64,
    pub y: f64,
    pub depth: f64,
    pub radius: f64,
    pub label_left: f64,
    pub label_right: f64,
    pub label_top: f64,
    pub label_alpha: f64,
    pub moons: usize,
    pub behind: bool,
}

#[derive(Clone, Copy, Default)]
struct Source {
    salt: f64,
    spark: bool,
    tone: u8,
    radius: f32,
}

struct Template {
    fish: [Grain; ANATOMY],
    tips: [usize; 2],
    palette: [Source; SLOTS + CHILDREN * BUBBLE],
}

fn template() -> &'static Template {
    static KOI: OnceLock<Template> = OnceLock::new();
    KOI.get_or_init(|| {
        let fish = &base_sculpture().fish;
        let mut pools: [Vec<u32>; 4] = std::array::from_fn(|_| Vec::new());
        for (i, g) in fish.iter().enumerate() {
            let i = i as u32;
            if sparkle(i) {
                pools[3].push(i);
            } else if salt(i) > 0.35 {
                pools[g.tone as usize].push(i);
            }
        }
        let mut result = Template {
            fish: [Grain::default(); ANATOMY],
            tips: [0; 2],
            palette: [Source::default(); SLOTS + CHILDREN * BUBBLE],
        };
        let mut take = |j: usize, tone: u8, spark: bool, radius: f32| {
            let pool = if spark { 3 } else { tone as usize };
            let source = pools[pool]
                .pop()
                .expect("the locked sculpture supplies the palette");
            result.palette[j] = Source {
                salt: salt(source),
                spark,
                tone,
                radius,
            };
        };
        let mut n = 0;
        let mut sample = |part: Part, count: usize, side: f64| {
            let mut candidates = Vec::new();
            for g in fish.iter().filter(|g| g.part == part) {
                let flank = match part {
                    Part::Tail => -g.p.y,
                    Part::Lip => g.v,
                    _ => g.p.z,
                };
                if side == 0.0 || side * flank > 0.0 {
                    candidates.push((*g, 1e5_f64));
                }
            }
            for k in 0..count {
                let mut score = 0.0;
                let mut selected = Grain::default();
                for &(g, gap) in &candidates {
                    if gap <= 0.0 {
                        continue;
                    }
                    let w = if k == 0
                        && matches!(part, Part::Tail | Part::Fan | Part::Dorsal | Part::Eye)
                    {
                        1.0 + g.u
                    } else {
                        gap * (0.8 + g.power.min(1.0) * 0.5)
                    };
                    if w > score {
                        score = w;
                        selected = g;
                    }
                }
                if part == Part::Tail && k == 0 {
                    result.tips[(side > 0.0) as usize] = n;
                }
                result.fish[n] = selected;
                let spark =
                    (part == Part::Body && k % 13 == 2) || (part == Part::Eye && selected.u == 1.0);
                let radius = match part {
                    Part::Eye => 0.65,
                    Part::Tail | Part::Fan => 1.19,
                    _ => 1.06,
                };
                take(n, selected.tone, spark, radius);
                n += 1;
                for (g, gap) in &mut candidates {
                    let d = g.p.sub(selected.p);
                    *gap = gap.min(sq(d.x) + sq(d.y) + 0.26 * sq(d.z));
                }
            }
        };
        sample(Part::Body, 111, 0.0);
        sample(Part::Arch, 34, 0.0);
        sample(Part::Dorsal, 23, 0.0);
        for side in [1.0, -1.0] {
            sample(Part::Eye, 10, side);
            sample(Part::Lip, 3, side);
            sample(Part::Barbel, 5, side);
            sample(Part::Fan, 20, side);
            sample(Part::Pelvic, 5, side);
            sample(Part::Tail, 33, side);
        }
        // Break the regular spacing once in the swimmer's own coordinates.
        for (j, g) in result.fish.iter_mut().enumerate() {
            if matches!(g.part, Part::Eye | Part::Barbel | Part::Lip) {
                continue;
            }
            let (sin, cos) = (TAU * fract(0.61803398875 * j as f64)).sin_cos();
            let jitter = 2.25 * noise_hash(j as u32 + 481).sqrt();
            let offset = V::new(cos, 0.72 * sin, noise_hash(j as u32 + 82) - 0.5);
            g.p = g.p.add(offset.scale(jitter));
            g.power *= 0.51 + 0.97 * noise_hash(j as u32 + 437);
        }
        for j in ANATOMY..SLOTS {
            let u = (j - ANATOMY) as f64 + 0.5;
            take(
                j,
                if j % 5 == 0 { 2 } else { 1 },
                false,
                (0.91 + 0.82 * u / 64.0) as f32,
            );
        }
        for k in 0..CHILDREN {
            for j in 0..BUBBLE {
                take(
                    SLOTS + k * BUBBLE + j,
                    if j % 5 == 0 { 1 } else { 2 },
                    j < 2,
                    1.0,
                );
            }
        }
        result
    })
}

#[derive(Clone, Copy, Default)]
struct Heading {
    yaw: f64,
    pitch: f64,
    bank: f64,
}

impl Heading {
    fn orient(self, mut p: V) -> V {
        rotate(&mut p.y, &mut p.z, self.bank);
        rotate(&mut p.x, &mut p.y, -self.pitch);
        rotate(&mut p.x, &mut p.z, -self.yaw);
        p
    }
}

#[derive(Clone, Copy, Default)]
struct Sample {
    center: V,
    heading: Heading,
    notch: V,
}

#[derive(Clone, Copy, Default)]
struct Bubble {
    pos: V,
    velocity: V,
    ready: bool,
    previous: V,
    settled: bool,
}

impl Bubble {
    fn follow(&mut self, goal: V, dt: f64) {
        if !self.ready {
            self.pos = goal;
            self.ready = true;
        }
        self.previous = self.pos;
        let w = 14.0;
        let decay = (-w * dt).exp();
        let d = self.pos.sub(goal);
        let step = self.velocity.add(d.scale(w)).scale(dt);
        self.pos = goal.add(d.add(step).scale(decay));
        self.velocity = self.velocity.sub(step.scale(w)).scale(decay);
    }
}

#[derive(Clone, Copy)]
struct Lane {
    left: f64,
    right: f64,
    y: f64,
    rise: f64,
}

fn bounded(x: f64, lo: f64, hi: f64) -> f64 {
    if lo <= hi {
        x.clamp(lo, hi)
    } else {
        (lo + hi) * 0.5
    }
}

impl PondBounds {
    fn lane(&self, i: usize, count: usize) -> Lane {
        let s = self.scale.clamp(0.35, 1.0);
        let left = self.left + 36.0 * s;
        let right = self.right - 36.0 * s;
        let top = self.top + 25.0 * s;
        let bottom = self.bottom - 25.0 * s;
        if !self.peek {
            // Two rows cross above and below Rook. Short side lanes flank the hero.
            let row = i % 6;
            let side = row >= 4;
            let rightward = matches!(row, 0 | 1 | 5);
            let mut y = match row {
                0 | 2 => mix(top, self.hero_y, 0.24),
                1 | 3 => mix(bottom, self.hero_y, 0.24),
                _ => self.hero_y,
            };
            if count > 6 {
                let level = [
                    0.14, 0.86, 0.14, 0.86, 0.43, 0.43, 0.29, 0.71, 0.29, 0.71, 0.57, 0.57, 0.0,
                    1.0, 0.0, 1.0,
                ][i];
                y = mix(top, bottom, level);
            }
            y = bounded(y, top, bottom);
            let gap = if side || (y - self.hero_y).abs() < 72.0 * s {
                106.0 * s
            } else {
                28.0 * s
            };
            let (lo, hi) = if rightward {
                (left.max(gap), right)
            } else {
                (left, right.min(-gap))
            };
            return Lane {
                left: bounded(lo, left, right),
                right: bounded(hi, left, right),
                y,
                rise: (if count > 6 {
                    3.0
                } else if side {
                    6.0
                } else {
                    9.0
                } * s)
                    .min((y - top).min(bottom - y).max(0.0)),
            };
        }
        // Peek uses the same angle convention as Fit::seat. Intersect the annulus
        // and the visible sector with a horizontal strip for the full swim cycle.
        let span = self.span.clamp(0.0, TAU);
        let angle = self.arc + span * ((i as f64 + 0.5) / count.max(1) as f64 - 0.5);
        let radius = if count > 6 {
            [0.91, 0.68, 0.82, 0.55][i % 4]
        } else {
            0.86
        };
        let sx = self.rx.abs().max(1.0);
        let sy = self.ry.abs().max(1.0);
        let sign = if self.sign < 0.0 { -1.0 } else { 1.0 };
        let min_radius =
            1.0 / ((sx * angle.sin() / (112.0 * s)).hypot(sy * angle.cos() / (77.0 * s))).max(1.0);
        let radius = f64::max(radius, min_radius);
        let x = bounded(self.center_x + radius * sx * angle.sin(), left, right);
        let y = bounded(
            self.center_y + radius * sy * sign * angle.cos(),
            top,
            bottom,
        );
        let inside = |x: f64, y: f64| {
            let dx = (x - self.center_x) / sx;
            let dy = (y - self.center_y) / sy * sign;
            let diff = (dx.atan2(dy) - self.arc + TAU * 0.5).rem_euclid(TAU) - TAU * 0.5;
            diff.abs() <= span * 0.5
                && sq(dx) + sq(dy) <= 1.0
                && (sq(x / (106.0 * s)) + sq((y - self.hero_y) / (68.0 * s))) >= 1.0
        };
        let dense = count as f64 * TAU > 24.0 * span;
        let (x, y) = if dense {
            // A narrow sector needs more than one row. Spread the centers over
            // the available area before measuring the room for each turn.
            let mut seats = [V::default(); MAX_AGENTS];
            for rank in 0..=i {
                let mut best = -1.0;
                let mut seat = V::new(x, y, 0.0);
                for slice in 0..=24 {
                    let angle = self.arc + span * (slice as f64 / 24.0 - 0.5);
                    let (sin, cos) = angle.sin_cos();
                    for step in 5..=16 {
                        let r = step as f64 / 16.0;
                        let px = self.center_x + sx * sin * r;
                        let py = self.center_y + sy * cos * r * sign;
                        if px < left || px > right || py < top || py > bottom || !inside(px, py) {
                            continue;
                        }
                        let score = seats[..rank]
                            .iter()
                            .map(|q| sq(q.x - px) + sq(q.y - py))
                            .fold(f64::INFINITY, f64::min);
                        if score > best {
                            best = score;
                            seat = V::new(px, py, 0.0);
                        }
                    }
                }
                seats[rank] = seat;
            }
            (seats[i].x, seats[i].y)
        } else {
            (x, y)
        };
        let mut rise = (if dense { 2.0 } else { 7.0 } * s).min((y - top).min(bottom - y).max(0.0));
        while rise > 0.0 && !(inside(x, y - rise) && inside(x, y + rise)) {
            rise = (rise - 1.0).max(0.0);
        }
        let edge = |direction: f64| {
            let mut end = x;
            for _ in 0..if dense { 10 } else { 48 } {
                let next = end + direction * 2.0;
                if next < left || next > right || !inside(next, y - rise) || !inside(next, y + rise)
                {
                    break;
                }
                end = next;
            }
            end
        };
        Lane {
            left: edge(-1.0),
            right: edge(1.0),
            y,
            rise,
        }
    }

    /// Adapt an existing swimmer's lane only when pond bounds actually change (window drag,
    /// resize, or screen-edge detection), preserving its current vertical swimming height
    /// instead of re-indexing by roster count.
    fn adapt_lane(&self, current: Lane, slot: usize) -> Lane {
        let s = self.scale.clamp(0.35, 1.0);
        let left = self.left + 36.0 * s;
        let right = self.right - 36.0 * s;
        let top = self.top + 25.0 * s;
        let bottom = self.bottom - 25.0 * s;
        if !self.peek {
            let y = bounded(current.y, top, bottom);
            let side = (slot % 6) >= 4;
            let rightward = matches!(slot % 6, 0 | 1 | 5);
            let gap = if side || (y - self.hero_y).abs() < 72.0 * s {
                106.0 * s
            } else {
                28.0 * s
            };
            let (lo, hi) = if rightward {
                (left.max(gap), right)
            } else {
                (left, right.min(-gap))
            };
            return Lane {
                left: bounded(lo, left, right),
                right: bounded(hi, left, right),
                y,
                rise: current.rise.min((y - top).min(bottom - y).max(0.0)),
            };
        }
        let span = self.span.clamp(0.0, TAU);
        let sx = self.rx.abs().max(1.0);
        let sy = self.ry.abs().max(1.0);
        let sign = if self.sign < 0.0 { -1.0 } else { 1.0 };
        let inside = |x: f64, y: f64| {
            let dx = (x - self.center_x) / sx;
            let dy = (y - self.center_y) / sy * sign;
            let diff = (dx.atan2(dy) - self.arc + TAU * 0.5).rem_euclid(TAU) - TAU * 0.5;
            diff.abs() <= span * 0.5
                && sq(dx) + sq(dy) <= 1.0
                && (sq(x / (106.0 * s)) + sq((y - self.hero_y) / (68.0 * s))) >= 1.0
        };
        let mut x = bounded((current.left + current.right) * 0.5, left, right);
        let mut y = bounded(current.y, top, bottom);
        if !inside(x, y) {
            // Find the nearest valid pond point to the swimmer's current position when edge
            // detection pushes the pond sector around the hero.
            let mut best_d = f64::INFINITY;
            let mut best_pt = None;
            for slice in 0..=24 {
                let angle = self.arc + span * (slice as f64 / 24.0 - 0.5);
                let (sin, cos) = angle.sin_cos();
                for step in 6..=16 {
                    let r = step as f64 / 16.0;
                    let px = self.center_x + sx * sin * r;
                    let py = self.center_y + sy * cos * r * sign;
                    if px < left || px > right || py < top || py > bottom || !inside(px, py) {
                        continue;
                    }
                    let d = sq(px - x) + sq(py - y);
                    if d < best_d {
                        best_d = d;
                        best_pt = Some((px, py));
                    }
                }
            }
            if let Some((bx, by)) = best_pt {
                x = bx;
                y = by;
            }
        }
        let mut rise = (7.0 * s).min((y - top).min(bottom - y).max(0.0));
        while rise > 0.0 && !(inside(x, y - rise) && inside(x, y + rise)) {
            rise = (rise - 1.0).max(0.0);
        }
        let edge = |direction: f64| {
            let mut end = x;
            for _ in 0..48 {
                let next = end + direction * 2.0;
                if next < left || next > right || !inside(next, y - rise) || !inside(next, y + rise)
                {
                    break;
                }
                end = next;
            }
            end
        };
        Lane {
            left: edge(-1.0),
            right: edge(1.0),
            y,
            rise,
        }
    }
}

#[derive(Clone, Copy)]
struct Birth {
    age: f64,
    landing_pitch: f64,
}

#[derive(Default)]
struct ReturnState {
    age: f64,
    departing: bool,
    breach_anchor: Option<V>,
}

fn window(t: f64, a: f64, b: f64, c: f64, d: f64) -> f64 {
    ease((t - a) / (b - a)) * ease((d - t) / (d - c))
}

struct Swimmer {
    spec: AgentSpec,
    lane_slot: usize,
    lane: Lane,
    y_base: f64,
    history: Box<[Sample]>,
    head: usize,
    initialized: bool,
    velocity: V,
    time: f64,
    phase: f64,
    wave_offset: f64,
    yaw: f64,
    turn: Option<f64>,
    pace: f64,
    spawn_age: f64,
    spawn_delay: f64,
    birth: Option<Birth>,
    hit: Option<f64>,
    returning: Option<ReturnState>,
    bubbles: [Bubble; CHILDREN],
    start: usize,
}

impl Swimmer {
    fn new(spec: AgentSpec, lane_slot: usize, lane: Lane, spawn_delay: f64) -> Self {
        let phase = TAU * noise_hash(spec.seed.wrapping_add(47));
        let yaw = if lane_slot % 4 < 2 { 0.0 } else { TAU * 0.5 };
        let center = V::new(
            mix(lane.left, lane.right, 0.5 + 0.18 * phase.cos()),
            lane.y + lane.rise * phase.sin(),
            -14.0,
        );
        let heading = Heading {
            yaw,
            ..Heading::default()
        };
        let notch = center.add(heading.orient(V::new(27.0, 0.0, 0.0)));
        let sample = Sample {
            center,
            heading,
            notch,
        };
        Self {
            spec,
            lane_slot,
            y_base: lane.y,
            lane,
            history: vec![sample; HISTORY].into_boxed_slice(),
            head: 0,
            initialized: false,
            velocity: V::default(),
            time: 0.0,
            phase,
            wave_offset: 0.0,
            yaw,
            turn: None,
            pace: 1.0,
            spawn_age: 0.0,
            spawn_delay,
            birth: None,
            hit: None,
            returning: None,
            bubbles: [Bubble::default(); CHILDREN],
            start: 0,
        }
    }

    fn past(&self, delay: f64) -> Sample {
        let lag = delay.clamp(0.0, (HISTORY - 1) as f64);
        let index = (self.head + HISTORY - lag as usize) % HISTORY;
        let a = self.history[index];
        let b = self.history[(index + HISTORY - 1) % HISTORY];
        let u = fract(lag);
        Sample {
            center: between(a.center, b.center, u),
            heading: Heading {
                yaw: mix(a.heading.yaw, b.heading.yaw, u),
                pitch: mix(a.heading.pitch, b.heading.pitch, u),
                bank: mix(a.heading.bank, b.heading.bank, u),
            },
            notch: between(a.notch, b.notch, u),
        }
    }

    fn speed(&self) -> f64 {
        if let Some(ret) = &self.returning {
            return 16.0 + 19.0 * window(ret.age + 1.2, 1.27, 1.84, 2.68, 3.66);
        }
        let cruise =
            14.6 + 2.8 * noise_hash(self.spec.seed) + 0.55 * (0.87 * self.time + self.phase).sin();
        self.birth.map_or(cruise, |Birth { age, .. }| {
            mix(
                14.6 + 65.0 * (-2.1 * age).exp(),
                cruise,
                ramp(age, 2.07, 3.78),
            )
        })
    }

    fn swim(&mut self, bounds: &PondBounds, hover: bool, reduced: bool) {
        if self.birth.is_some_and(|b| b.age == 0.0) {
            return;
        }
        self.pace = mix(
            self.pace,
            if hover { 0.12 } else { 1.0 },
            1.0 - (-6.0 * DT).exp(),
        );
        let dt = if reduced { 0.0 } else { DT * self.pace };
        self.time += dt;
        let old = self.history[self.head].center;
        let speed = self.speed();
        let lane = self.lane;
        let duration = 3.4 + 0.4 * noise_hash(self.spec.seed.wrapping_add(93));
        let heading_left = self.yaw.cos() > 0.0;
        let room = if heading_left {
            old.x - lane.left
        } else {
            lane.right - old.x
        };
        if self.turn.is_none()
            && self.birth.is_none_or(|b| b.age >= 0.35)
            && room <= speed * duration * 0.39 + 1.0
        {
            self.turn = Some(0.0);
        }
        let u = self
            .turn
            .map_or(0.0, |elapsed| sat((elapsed + dt) / duration));
        let yaw = self.yaw + TAU * 0.5 * ease(u);
        if u >= 1.0 {
            self.yaw += TAU * 0.5;
            self.turn = None;
        } else if let Some(elapsed) = &mut self.turn {
            *elapsed += dt;
        }
        let freq = 0.46 + 0.25 * noise_hash(self.spec.seed.wrapping_add(8));
        let wave = self.time * freq + self.phase;
        let pitch = (lane.rise * freq * wave.cos() / speed)
            .clamp(-1.0, 1.0)
            .asin()
            .clamp(-0.45, 0.45);
        let kick = self.hit.map_or(0.0, |hit| bell(hit - 0.62, 0.38));
        let bank = -0.31 * sq((TAU * 0.5 * u).sin()) + 0.12 * kick;
        let sway = 0.14 * (0.76 * self.time + self.phase).sin();
        let mut heading = Heading {
            yaw: yaw + sway,
            pitch,
            bank,
        };
        let mut lane_weight = 1.0;
        if let Some(Birth { age, landing_pitch }) = self.birth {
            let bend = ramp(age, 0.35, 2.68);
            let settle = ramp(age, 2.07, 3.78);
            heading.yaw = yaw + mix(0.13 * (2.3 * age).sin() * bend, sway, settle);
            heading.pitch = mix(landing_pitch, mix(-0.089, pitch, settle), bend);
            heading.bank = mix(-0.285 * (TAU * 0.5 * bend).sin(), bank, settle);
            lane_weight = bend;
        }
        if let Some(ret) = &self.returning {
            let rt = ret.age + 1.2;
            heading.pitch = mix(heading.pitch, -0.407, window(rt, 1.32, 1.95, 2.36, 2.98))
                + 0.12 * window(rt, 2.65, 3.32, 3.4, 4.08);
            heading.bank -= 0.19 * window(rt, 1.35, 1.92, 2.25, 2.84);
        }
        debug_assert!(heading.orient(V::new(0.0, -1.0, 0.0)).y < -0.72);
        let mut step = heading.orient(V::new(-speed * dt, 0.0, 0.0));
        let room = if step.x < 0.0 {
            old.x - lane.left
        } else {
            lane.right - old.x
        };
        // Preserve cruise speed through depth as the head approaches an edge.
        step.x *= mix(1.0, ease(room / 12.0), lane_weight);
        if self.returning.is_some() || self.birth.is_some() {
            let margin = 14.0 * bounds.scale;
            let room = if step.y < 0.0 {
                old.y - bounds.top
            } else {
                bounds.bottom - old.y
            };
            step.y *= ease((room - margin) / 12.0);
        }
        step.z = step.z.signum() * (sq(speed * dt) - sq(step.x) - sq(step.y)).max(0.0).sqrt();
        let mut center = old.add(step);
        let clamped_x = bounded(center.x, lane.left, lane.right);
        center.x = mix(center.x, clamped_x, 0.18 * lane_weight);
        if reduced {
            self.y_base = lane.y;
            self.spawn_age = 2.0;
        } else {
            self.y_base += (lane.y - self.y_base) * (1.0 - (-2.5 * DT).exp());
            self.spawn_age = (self.spawn_age + DT).min(2.0);
        }
        if self.returning.is_none() {
            let lane_y = self.y_base + lane.rise * wave.sin();
            let follow = self.birth.map_or(1.0, |b| {
                mix(1.0 - (-4.0 * DT).exp(), 1.0, ramp(b.age, 2.07, 3.78)) * lane_weight
            });
            center.y = mix(center.y, lane_y, follow);
        }
        let shift = center.sub(old).sub(step);
        if shift.len2() > 4.0 {
            // A large resize moves the trail smoothly with its swimmer.
            for sample in &mut self.history {
                sample.center = sample.center.add(shift);
                sample.notch = sample.notch.add(shift);
            }
            for bubble in &mut self.bubbles {
                bubble.pos = bubble.pos.add(shift);
            }
        }
        self.velocity = center.sub(self.history[self.head].center).scale(1.0 / DT);
        if !reduced {
            self.head = (self.head + 1) % HISTORY;
        }
        self.history[self.head] = Sample {
            center,
            heading,
            notch: center,
        };
    }

    fn pose(&mut self, model: &Template, scale: f64, rows: &mut [KoiState]) {
        let Sample {
            center, heading: h, ..
        } = self.history[self.head];
        let speed = self.speed();
        let depth = center.z.clamp(-55.0, 55.0);
        let mut phase = TAU * self.time * 0.38 + self.phase + self.wave_offset;
        if let Some(hit) = self.hit {
            phase += 1.55 * ramp(hit, 0.0, 1.05);
        }
        if let Some(Birth { age, .. }) = self.birth {
            phase += 1.55 * ramp(age, 0.86, 1.63);
        }
        let mut eye = V::default();
        let mut facing = 0.0;
        for (
            j,
            &Grain {
                mut p,
                part,
                mut power,
                u,
                v,
                tone,
            },
        ) in model.fish.iter().enumerate()
        {
            let rear = sat((p.x + 24.0) / 84.0);
            let beat = phase - 0.077 * p.x;
            match part {
                Part::Tail => {
                    p.y += (p.y - 1.0) * u * 0.105 * (beat - 0.7).sin();
                    p.z += 3.0 * u * u * (beat - 0.9).sin();
                    power *= 0.48 + 0.52 * ramp(u, 0.0, 0.38);
                }
                Part::Fan | Part::Pelvic => {
                    let side = p.z.signum();
                    let (sin, cos) = (phase - 0.85 * u + side * 0.45).sin_cos();
                    p.y += u * 2.6 * sin;
                    p.x += u * 3.1 * cos;
                    p.z += side * u * 4.0 * cos;
                    let tuck = sat(-h.bank / 0.31);
                    let wall = if part == Part::Fan { 8.5 } else { 4.5 };
                    p.z = side * (wall + (side * p.z - wall).max(0.0) * (1.0 - 0.8 * tuck));
                    p.y = 5.0 + (p.y - 5.0) * (1.0 - 0.45 * tuck);
                    p.x += 7.0 * u * tuck;
                    power *= 1.12 + 0.24 * u;
                }
                Part::Dorsal => {
                    p.y += (p.y + 11.0) * 0.12 * beat.sin();
                    p.z += 2.2 * u * (beat - 0.6).sin();
                }
                Part::Barbel => {
                    let (sin, cos) = (phase - 2.0 * u + v).sin_cos();
                    p.y += u * 1.32 * sin;
                    p.x += u * 0.9 * cos;
                }
                _ => {}
            }
            p.z += sq(rear) * 8.6 * beat.sin()
                + 0.73 * (phase + 0.6).sin() * sat((-p.x - 14.0) / 38.0);
            p.y += sq(rear) * 5.5 * (beat + 0.73).sin() + 0.32 * beat.sin();
            let x = p.x * scale;
            let delay = x / (speed * DT);
            let section = |lag: f64| {
                let past = self.past(lag).heading;
                Heading {
                    yaw: h.yaw + 0.56 * ((past.yaw - h.yaw) * 0.86).tanh(),
                    pitch: mix(h.pitch, past.pitch, 0.48),
                    bank: h.bank,
                }
            };
            let local = section(delay);
            let along = V::new(x, 0.0, 0.0);
            let axis = between(
                section(delay * 0.25).orient(along),
                section(delay * 0.75).orient(along),
                0.5,
            );
            let q = axis.add(local.orient(V::new(0.0, p.y * scale, p.z * scale)));
            let (sin, cos) = local.yaw.sin_cos();
            let mut light = (1.0 + q.z * 0.048).clamp(0.43, 1.28);
            match part {
                Part::Eye => {
                    light = if u == 1.0 { 0.64 } else { 1.23 } * ease(0.5 + 0.88 * v * cos)
                }
                Part::Body | Part::Arch => light *= 0.54 + 0.41 * ease(0.5 + p.z * cos / 12.0),
                Part::Fan | Part::Pelvic => light *= 0.49 + 0.52 * ease(0.5 + p.z * cos / 15.0),
                Part::Tail => light = mix(light, 1.0, 0.48),
                Part::Dorsal => light *= 1.25,
                _ => {}
            }
            if part != Part::Tail {
                light *= 1.0 - 0.59 * sin.abs() * ease((52.0 * scale * sin.abs() - q.z) / 6.0);
            }
            let shimmer = 0.98 + 0.11 * (phase * 0.5 + TAU * model.palette[j].salt).sin();
            let perspective = 650.0 / (650.0 - depth - q.z);
            rows[j] = KoiState::simple(
                center.x + q.x * perspective,
                center.y + q.y * perspective,
                0.0,
                0.0,
                1.28 * power * light * shimmer * (0.61 + 0.39 * sq(cos)),
                0.12 + q.z / 75.0 + depth / 200.0,
                tone,
            );
            if part == Part::Eye && u == 1.0 && v * cos > 0.0 {
                eye = point(&rows[j]);
                facing = cos.abs();
            }
        }
        let clear = ease((facing - 0.2) / 0.46);
        for (row, g) in rows.iter_mut().zip(&model.fish) {
            if g.part != Part::Eye {
                let r = (row.x - eye.x).hypot(row.y - eye.y);
                row.d *= 1.0 - clear * ease((4.1 - r) / 1.5);
            }
        }
        let [l, r] = model.tips.map(|tip| rows[tip]);
        let notch = between(point(&l), point(&r), 0.5);
        self.history[self.head].notch = notch;
        if !self.initialized {
            let sample = self.history[self.head];
            self.history.fill(sample);
            self.initialized = true;
        }
        let tail_light = (l.d + r.d) * 0.5;
        let t = self.time;
        for (j, row) in rows[ANATOMY..SLOTS].iter_mut().enumerate() {
            let rank = noise_hash(j as u32 + 911);
            let age = 0.05 + 0.95 * (j as f64 + 0.5) / 64.0;
            // Subtle tail wake trimmed to roughly half the original trail length and visual weight.
            let mut p = self.past(age * 28.0 * 0.91).notch;
            let sway = ((0.6 + 0.5 * rank) * t + TAU * noise_hash(j as u32 + 77)).sin();
            p.y +=
                if j % 2 == 1 { 1.0 } else { -1.0 } * (0.15 + rank) * (0.8 + 3.6 * age.powf(0.8))
                    + sway * (0.15 + 0.9 * age);
            p.x += (rank - 0.5) * 1.8 + 0.9 * age * (1.15 * t + 31.0 * j as f64).sin();
            let caustic = 0.5 + 0.5 * (11.0 * age - 1.7 * t + 5.0 * rank).sin();
            let light = 0.14
                * tail_light
                * ease(age / 0.2)
                * (1.0 - age).powf(1.8)
                * (0.48 + 0.52 * caustic.powi(3));
            *row = KoiState::simple(p.x, p.y, 0.0, 0.0, light, p.z, 2);
        }
    }

    fn slipstream(&self, k: usize, id: usize, bounds: &PondBounds) -> V {
        let kf = k as f64;
        let age = (9.0 + 8.0 * kf) / self.speed() / DT;
        let Sample {
            center,
            notch: tail,
            ..
        } = self.history[self.head];
        let offset = tail.sub(center);
        let reach = 9.0 + 7.6 * kf;
        let phase = 1.39 * id as f64 + self.time * (0.97 + 0.05 * id as f64);
        let stagger = if k % 2 == 1 { 1.0 } else { -1.0 } * (3.9 + 0.36 * phase.sin());
        let path = self.past(age).notch.sub(tail);
        let tangent = self.past(age + 8.0).notch.sub(self.past(age - 8.0).notch);
        let sign = offset.x.signum();
        let dir = V::new(sign * path.x.abs().max(reach * 0.85), path.y, 0.0).unit2();
        let normal = V::new(-tangent.y, sign * tangent.x.abs().max(3.0), 0.0).unit2();
        let target = dir.scale(reach).add(normal.scale(stagger));
        let turn = ease((23.0 - offset.x.abs()) / 12.0);
        let side = if self.lane.y - bounds.top < 45.0 {
            1.0
        } else {
            -1.0
        };
        let angle = (side * 10.0_f64).atan2(offset.x);
        let drag = 0.26 * kf * angle.sin() * self.past(0.8 / DT).heading.yaw.cos();
        let bend = 16.0 + 3.9 * kf + (side + 1.0) * 2.0 * ease((12.0 - offset.x.abs()) / 8.0);
        let arc = V::new((angle - drag).cos(), (angle - drag).sin(), 0.0)
            .scale(bend)
            .add(V::new(-angle.sin(), angle.cos(), 0.0).scale(stagger));
        let mut p = tail.add(between(target, arc, turn));
        p.y -= 1.5 * kf * (1.0 - turn) + 0.65 * (phase + 0.6).sin();
        p
    }
}

fn emerge(row: &mut KoiState, j: usize, aft: f64, age: f64) {
    let (delay, duration) = if j < ANATOMY {
        (0.44 * aft, 0.42)
    } else {
        (1.14 + 0.22 * noise_hash(j as u32), 0.76)
    };
    let reveal = ramp(age, delay, delay + duration);
    row.d *= reveal;
    if j < ANATOMY {
        row.d *= 1.0 + 0.23 * bell(age - delay - 0.4, 0.18);
    }
    row.z -= 0.48 * (1.0 - reveal);
}

impl ReturnState {
    fn shimmer(&self, row: &mut KoiState, j: usize, aft: f64, center_y: f64) {
        if self.age >= RETURN_DURATION {
            row.d = 0.0;
            return;
        }
        let rt = self.age + 1.2;
        let air = j >= SLOTS;
        let seed = noise_hash(j as u32 + 15);
        let noise = noise_hash(j as u32 + 728);
        let birth = if air {
            if j >= SLOTS + BUBBLE { 3.10 } else { 2.86 }
        } else {
            2.47 + 0.64 * aft + 0.28 * (seed - 0.5)
        };
        let age = rt - birth;
        let ridge = if air {
            1.0
        } else {
            ease((center_y - row.y + 5.0) / 10.0)
        };
        row.d *= 1.0 + bell(age, 0.155) * (0.48 + 1.54 * ridge);
        if age <= 0.0 {
            return;
        }
        let q = TAU * noise;
        let (sin, cos) = q.sin_cos();
        let spread = age * (1.0 - (-4.0 * age).exp());
        let r = if air {
            16.0 * (1.0 - (-3.0 * spread).exp()) * (0.34 + 0.66 * seed)
        } else {
            spread * (5.0 + 15.0 * seed)
        };
        row.x += r * cos - spread * if air { 1.0 } else { 4.0 + 12.0 * seed };
        row.y += r * sin * if air { 0.81 } else { 0.68 } - spread * if air { 12.0 } else { 4.0 }
            + 2.0 * (6.0 * age + q).sin() * ease(age / 0.42);
        row.z += 0.38 * sin * ease(age / 0.8);
        let caustic =
            0.18 + 0.82 * sq(0.5 + 0.5 * (8.0 * age + q + 2.0 * (0.19 * row.x).sin()).sin());
        let end = birth + if air { 0.91 } else { 1.13 } + 0.62 * noise;
        row.d = mix(row.d, (0.12 + 0.66 * sq(seed)) * caustic, ease(age / 0.53))
            * (1.0 + 0.56 * bell(rt - 3.8, 0.39))
            * (1.0 - ramp(rt, birth + 0.22, end.min(RETURN_DURATION + 1.2 - DT)));
    }

    fn meniscus(&self, open: f64, out: &mut Vec<KoiState>) {
        let Some(anchor) = self.breach_anchor else {
            return;
        };
        let elapsed = self.age - 0.90;
        if elapsed >= 1.89 + 0.17 {
            return;
        }
        for j in 0..MENISCUS_COUNT.min(AGENT_BUDGET.saturating_sub(out.len())) {
            let j = j as u32;
            let scatter = noise_hash(j + 571) + noise_hash(j + 2481) - 1.0;
            let q = TAU * noise_hash(j + 1818);
            let (sin, cos) = q.sin_cos();
            let age = (elapsed - 0.17 * noise_hash(j + 3991)).max(0.0);
            let u = sat(age / 1.98);
            let r = (3.0 + 56.0 * (1.0 - (1.0 - u).powi(3)))
                * (1.0 + 0.066 * (3.0 * q + 3.0 * u).sin() + 0.045 * (7.0 * q - 4.0 * u).sin())
                + scatter * (6.0 + 20.0 * u);
            let depth = 0.42 + 0.58 * (0.5 + 0.5 * sin);
            let caustic =
                0.09 + 0.91 * sq(0.5 + 0.5 * (5.0 * q + 4.0 * u + (2.0 * q - 3.0 * u).sin()).cos());
            let light = 1.35
                * caustic
                * depth
                * (1.0 - 0.77 * sq(scatter))
                * ease(age / 0.26)
                * (1.0 - ramp(age, 0.21, 1.89));
            let drift = (noise_hash(j + 4071) - 0.5) * (3.4 + 7.0 * u);
            let mut row = KoiState::simple(
                anchor.x + r * cos - age * 8.0,
                anchor.y + 0.26 * r * sin + drift,
                0.0,
                0.0,
                light * open,
                0.32 * sin,
                if j % 5 == 0 { 2 } else { 1 },
            );
            row.mode = MODE_AGENT_KOI;
            row.rad_scale = 0.95;
            out.push(row);
        }
    }
}

fn point(row: &KoiState) -> V {
    V::new(row.x, row.y, row.z)
}

fn bubble(rows: &mut [KoiState], p: V, t: f64, k: usize, id: usize) {
    let a = (0.79 + 0.04 * id as f64) * t + 1.23 * id as f64;
    let depth = 0.5 + 0.5 * (0.84 * t + id as f64 * 1.78).sin();
    let radius =
        2.47 * (0.95 + 0.025 * (id % 3) as f64) * (1.0 + 0.055 * k as f64) + 0.08 * a.sin();
    let spec_angle = 3.96 + 0.12 * (a + 0.3).sin();
    for (j, row) in rows.iter_mut().enumerate() {
        let seed = (id * BUBBLE + j) as u32;
        let inner = j >= BUBBLE - 10;
        let theta = 3.88
            + TAU * (j as f64 + 0.3 * (noise_hash(seed + 711) - 0.5))
                / if inner { 10.0 } else { 38.0 };
        let h = noise_hash(seed + 123);
        let r = if inner {
            radius * 0.72 * h.sqrt()
        } else {
            radius + 0.7 * (h - 0.5)
        };
        let spec = (theta - spec_angle).cos().max(0.0).powi(3);
        let light = if inner {
            0.045 + 0.02 * spec
        } else {
            0.085 + 0.36 * spec + 0.12 * (theta - 0.84).cos().max(0.0).powi(5)
        };
        let z = 0.32 * depth - 0.05 + 0.24 * sat(1.0 - sq(r / radius)).sqrt();
        *row = KoiState::simple(
            p.x + r * theta.cos(),
            p.y + r * theta.sin(),
            0.0,
            0.0,
            light * (0.64 + 0.36 * depth),
            z,
            2,
        );
    }
}

fn push_clear(p: &mut V, q: V, gap: f64) {
    let delta = p.sub(q);
    let r2 = sq(delta.x) + sq(delta.y);
    if r2 < gap * gap {
        let r = r2.sqrt();
        if r < 0.001 {
            p.y -= gap;
        } else {
            *p = p.add(delta.scale((gap - r) / r));
        }
    }
}

#[derive(Default)]
pub struct AgentPond {
    school: Vec<Swimmer>,
    roster_len: usize,
    smooth_scale: f64,
    bounds: Option<PondBounds>,
    open: f64,
}

impl AgentPond {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn len(&self) -> usize {
        self.school.len()
    }

    pub fn sync_roster(&mut self, specs: &[AgentSpec], bounds: &PondBounds) {
        let count = specs.len().min(MAX_AGENTS);
        let mut old = std::mem::take(&mut self.school);
        let mut used = [false; MAX_AGENTS];
        // Preserve stable lane_slot for every existing swimmer first so roster churn never teleports koi.
        for spec in specs.iter().take(count) {
            if let Some(prev) = old[..self.roster_len].iter().find(|a| a.spec.id == spec.id) {
                used[prev.lane_slot] = true;
            }
        }
        self.roster_len = count;
        self.school.reserve(count);
        let mut free = used
            .iter()
            .enumerate()
            .filter_map(|(i, &taken)| (!taken).then_some(i));
        let mut new_batch = 0usize;
        for spec in specs.iter().take(count) {
            let mut spec = spec.clone();
            spec.children = spec.children.min(CHILDREN);
            let swimmer = if let Some(index) = old.iter().position(|a| a.spec.id == spec.id) {
                let mut swimmer = old.swap_remove(index);
                if let Some(ret) = &mut swimmer.returning
                    && ret.departing
                {
                    swimmer.lane_slot = free.next().unwrap();
                    ret.departing = false;
                }
                if !spec.landed && (swimmer.spec.landed || swimmer.returning.is_some()) {
                    swimmer.returning = None;
                    swimmer.spawn_age = 0.0;
                    swimmer.spawn_delay = 0.0;
                }
                swimmer.bubbles[spec.children..].fill(Bubble::default());
                swimmer.spec = spec;
                // Keep swimming continuously from the current lane whenever other fish join or leave;
                // only adapt the lane when the pond bounds themselves actually changed (edge detection).
                if self.bounds != Some(*bounds) {
                    swimmer.lane = bounds.adapt_lane(swimmer.lane, swimmer.lane_slot);
                }
                swimmer
            } else {
                let slot = free.next().unwrap();
                let lane = bounds.lane(slot, count.max(slot + 1));
                // Stagger organic entrance slightly when multiple agents arrive in one snapshot.
                let delay = 0.08 * new_batch as f64;
                new_batch += 1;
                Swimmer::new(spec, slot, lane, delay)
            };
            self.school.push(swimmer);
        }
        // Keep orbit indices stable. Removed swimmers finish behind the active roster.
        for mut swimmer in old {
            if let Some(ret) = &mut swimmer.returning
                && ret.age < RETURN_DURATION
            {
                ret.departing = true;
                self.school.push(swimmer);
            }
        }
        self.bounds = Some(*bounds);
    }

    pub fn is_established(&self, id: &str) -> bool {
        self.school.iter().any(|a| {
            a.spec.id == id
                && !a.spec.landed
                && a.returning.is_none()
                && a.birth.is_none_or(|b| b.age >= 3.4)
                && a.spawn_age > 0.35
        })
    }

    fn target_scale(&self, bounds: &PondBounds) -> f64 {
        let mut density = self.roster_len.max(1) as f64;
        if bounds.peek {
            density *= TAU / bounds.span.clamp(0.1, TAU);
        }
        SCALE * bounds.scale.clamp(0.35, 1.0) * (8.0 / density).sqrt().clamp(0.53, 1.0)
    }

    pub fn trigger_birth(&mut self, id: &str, plunge_pos: V, impact_dir: V) {
        if self.smooth_scale == 0.0
            && let Some(bounds) = self.bounds
        {
            self.smooth_scale = self.target_scale(&bounds);
        }
        if let Some(a) = self.school[..self.roster_len]
            .iter_mut()
            .find(|a| a.spec.id == id)
        {
            let forward = if impact_dir.len2() < 0.001 {
                V::new(if a.lane_slot % 4 < 2 { -1.0 } else { 1.0 }, 0.0, 0.0)
            } else {
                impact_dir.unit2()
            };
            a.yaw = if forward.x <= 0.0 { 0.0 } else { TAU * 0.5 };
            let landing_pitch = forward
                .y
                .atan2(forward.x.abs().max(0.25))
                .clamp(-0.44, 0.44);
            let heading = Heading {
                yaw: a.yaw,
                pitch: landing_pitch,
                bank: 0.0,
            };
            let direction = heading.orient(V::new(-1.0, 0.0, 0.0));
            let start = plunge_pos.sub(direction.scale(52.0 * self.smooth_scale));
            a.birth = Some(Birth {
                age: 0.0,
                landing_pitch,
            });
            a.spawn_age = 2.0;
            a.spawn_delay = 0.0;
            a.returning = None;
            a.hit = None;
            a.turn = None;
            a.pace = 1.0;
            a.velocity = direction.scale(a.speed());
            a.bubbles.fill(Bubble::default());
            a.initialized = true;
            for lag in 0..HISTORY {
                let center = start.sub(a.velocity.scale(lag as f64 * DT));
                a.history[(a.head + HISTORY - lag) % HISTORY] = Sample {
                    center,
                    heading,
                    notch: center.sub(direction.scale(56.0 * self.smooth_scale)),
                };
            }
        }
    }

    pub fn trigger_receive(&mut self, id: &str) {
        if let Some(a) = self
            .school
            .iter_mut()
            .find(|a| a.spec.id == id && a.returning.is_none())
        {
            a.hit = Some(0.0);
        }
    }

    pub fn trigger_return(&mut self, id: &str) {
        if let Some(a) = self.school.iter_mut().find(|a| a.spec.id == id) {
            a.returning.get_or_insert_with(ReturnState::default);
        }
    }

    pub fn target_state(&self, id: &str) -> Option<(V, V)> {
        let a = self
            .school
            .iter()
            .find(|a| a.spec.id == id && a.returning.is_none())?;
        let p = a.history[a.head].center;
        Some((p, a.velocity))
    }

    pub fn preview_birth_pos(&self, id: &str, bounds: &PondBounds) -> V {
        if let Some((p, _)) = self.target_state(id) {
            return p;
        }
        let i = self.roster_len.min(MAX_AGENTS - 1);
        let lane = bounds.lane(i, i + 1);
        V::new((lane.left + lane.right) * 0.5, lane.y, 0.0)
    }

    fn settle(
        &mut self,
        model: &Template,
        bounds: &PondBounds,
        hero: &[KoiState; COUNT],
        rows: &[KoiState],
    ) {
        for i in 0..self.roster_len {
            let a = &self.school[i];
            let tail = a.history[a.head].notch;
            let body = &rows[a.start..a.start + ANATOMY];
            let count = a.spec.children;
            for k in 0..count {
                let mut p = self.school[i].bubbles[k].pos;
                let delta = p.sub(tail);
                let radius = delta.len2();
                let mut limit = match k {
                    0 => 21.0,
                    1 => 24.0,
                    2 => 28.0,
                    _ => 33.6,
                };
                let mut fin = tail;
                let mut best = f64::INFINITY;
                for tip in model.tips {
                    for row in &body[tip..tip + 33] {
                        let r = sq(row.x - p.x) + sq(row.y - p.y);
                        if r < best {
                            best = r;
                            fin = point(row);
                        }
                    }
                }
                let mut nearest = sq(limit / 0.437);
                let mut measure = |row: &KoiState| {
                    nearest = nearest.min(sq(row.x - p.x) + sq(row.y - p.y));
                };
                for (j, other) in self.school[..self.roster_len].iter().enumerate() {
                    let center = other.history[other.head].center;
                    if j != i
                        && (p.x - center.x).abs() < radius / 0.437 + 35.0
                        && (p.y - center.y).abs() < radius / 0.437 + 23.0
                    {
                        rows[other.start..other.start + ANATOMY]
                            .iter()
                            .for_each(&mut measure);
                    }
                }
                let near_hero = p.x.abs() < radius / 0.437 + 68.0
                    && (p.y - bounds.hero_y).abs() < radius / 0.437 + 32.0;
                if near_hero {
                    hero[..COUNT - AURA]
                        .iter()
                        .filter(|r| r.d > 0.002)
                        .for_each(measure);
                }
                limit = 0.437 * nearest.sqrt();
                if radius > limit {
                    p = tail.add(delta.scale(limit / radius));
                }
                if k == 0 {
                    limit = limit.min(if count == 1 { 8.6 } else { 11.4 });
                }
                if p.sub(fin).len2() > limit {
                    p = fin.add(p.sub(fin).unit2().scale(limit));
                }
                for other in &self.school[..self.roster_len] {
                    let c = other.history[other.head].center;
                    if (p.x - c.x).abs() < 45.0 && (p.y - c.y).abs() < 35.0 {
                        for row in &rows[other.start..other.start + ANATOMY] {
                            push_clear(&mut p, point(row), 7.2);
                        }
                    }
                }
                if near_hero {
                    for row in &hero[..COUNT - AURA] {
                        if row.d > 0.002 {
                            push_clear(&mut p, point(row), 7.2);
                        }
                    }
                }
                for other in &self.school[..i] {
                    for b in &other.bubbles[..other.spec.children] {
                        push_clear(&mut p, b.pos, 10.25);
                    }
                }
                let bubbles = &mut self.school[i].bubbles;
                for b in &mut bubbles[..k] {
                    let before = p;
                    push_clear(&mut p, b.pos, 10.25);
                    let push = p.sub(before).scale(0.5);
                    p = p.sub(push);
                    b.pos = b.pos.sub(push);
                }
                p.x = bounded(p.x, bounds.left + 4.0, bounds.right - 4.0);
                p.y = bounded(p.y, bounds.top + 4.0, bounds.bottom - 4.0);
                bubbles[k].pos = p;
            }
        }
    }

    fn separate(&mut self, bounds: &PondBounds, hero: &[KoiState; COUNT], rows: &[KoiState]) {
        let mut centers = [V::default(); MAX_AGENTS * CHILDREN];
        let mut n = 0;
        for a in &self.school[..self.roster_len] {
            for b in &a.bubbles[..a.spec.children] {
                let delta = b.pos.sub(b.previous);
                centers[n] = if b.settled {
                    b.previous.add(delta.scale(1.0 / delta.len2().max(1.0)))
                } else {
                    b.pos
                };
                n += 1;
            }
        }
        let centers = &mut centers[..n];
        // Project contacts together. A bubble trapped against a moving fin can
        // displace its neighbors instead of skipping across the whole group.
        for _ in 0..48 {
            let mut moved = false;
            for i in 0..n {
                let mut p = centers[i];
                for other in &self.school[..self.roster_len] {
                    let c = other.history[other.head].center;
                    if (p.x - c.x).abs() < 45.0 && (p.y - c.y).abs() < 35.0 {
                        for row in &rows[other.start..other.start + ANATOMY] {
                            push_clear(&mut p, point(row), 7.85);
                        }
                    }
                }
                if p.x.abs() < 77.0 && (p.y - bounds.hero_y).abs() < 49.0 {
                    for row in &hero[..COUNT - AURA] {
                        if row.d > 0.002 {
                            push_clear(&mut p, point(row), 7.85);
                        }
                    }
                }
                for other in &mut centers[..i] {
                    let before = p;
                    push_clear(&mut p, *other, 10.85);
                    let correction = p.sub(before).scale(0.5);
                    p = p.sub(correction);
                    *other = other.sub(correction);
                }
                p.x = bounded(p.x, bounds.left + 4.0, bounds.right - 4.0);
                p.y = bounded(p.y, bounds.top + 4.0, bounds.bottom - 4.0);
                moved |= sq(p.x - centers[i].x) + sq(p.y - centers[i].y) > 0.0004;
                centers[i] = p;
            }
            if !moved {
                break;
            }
        }
        // A narrow gap can trap a center between two opposing fins. Resolve
        // only those residual contacts, starting with the closest free spot.
        for i in 0..n {
            let clear = |p: V| {
                let near = |q: V, gap: f64| sq(p.x - q.x) + sq(p.y - q.y) < sq(gap);
                if p.x < bounds.left + 3.8
                    || p.x > bounds.right - 3.8
                    || p.y < bounds.top + 3.8
                    || p.y > bounds.bottom - 3.8
                    || centers
                        .iter()
                        .enumerate()
                        .any(|(j, &q)| i != j && near(q, 10.33))
                {
                    return false;
                }
                for a in &self.school[..self.roster_len] {
                    let c = a.history[a.head].center;
                    if (p.x - c.x).abs() < 45.0
                        && (p.y - c.y).abs() < 35.0
                        && rows[a.start..a.start + ANATOMY]
                            .iter()
                            .any(|q| near(point(q), 7.28))
                    {
                        return false;
                    }
                }
                p.x.abs() >= 78.0
                    || (p.y - bounds.hero_y).abs() >= 50.0
                    || !hero[..COUNT - AURA]
                        .iter()
                        .any(|q| q.d > 0.002 && near(point(q), 7.2))
            };
            if clear(centers[i]) {
                continue;
            }
            'search: for r in (1..=80).step_by(2) {
                for j in 0..(r * 6) {
                    let (sin, cos) = (TAU * j as f64 / (6 * r) as f64).sin_cos();
                    let p = centers[i].add(V::new(cos * r as f64, sin * r as f64, 0.0));
                    if clear(p) {
                        centers[i] = p;
                        break 'search;
                    }
                }
            }
        }
        let mut cursor = 0;
        for a in &mut self.school[..self.roster_len] {
            for b in &mut a.bubbles[..a.spec.children] {
                b.pos = centers[cursor];
                b.settled = true;
                cursor += 1;
            }
        }
    }

    #[allow(clippy::too_many_arguments)]
    pub fn step(
        &mut self,
        bounds: &PondBounds,
        open: f64,
        closing: bool,
        hover_id: Option<&str>,
        family_colors: bool,
        reduced_motion: bool,
        hero_rows: &[KoiState; COUNT],
        out: &mut Vec<KoiState>,
    ) {
        self.open = sat(open);
        let count = self.roster_len;
        if self.school.is_empty() {
            return;
        }
        let model = template();
        let target = self.target_scale(bounds);
        self.smooth_scale = if reduced_motion || self.smooth_scale == 0.0 {
            target
        } else {
            mix(self.smooth_scale, target, 1.0 - (-4.0 * DT).exp())
        };
        let mut first = 0;
        let mut settle_bubbles = !reduced_motion || self.bounds != Some(*bounds);
        let mut labels = [[0.0; 3]; MAX_AGENTS];
        let mut label_count = 0;
        let mut rendered = 0;
        for (i, a) in self.school.iter_mut().enumerate() {
            if i < count && self.bounds != Some(*bounds) {
                a.lane = bounds.adapt_lane(a.lane, a.lane_slot);
            }
            if reduced_motion {
                a.birth = None;
                a.hit = None;
            }
            if let Some(ret) = &mut a.returning {
                ret.age = if reduced_motion || ret.age + DT >= RETURN_DURATION - 1e-9 {
                    RETURN_DURATION
                } else {
                    ret.age + DT
                };
            }
            let end = out.len() + SLOTS + a.spec.children * BUBBLE;
            if rendered != i || end > AGENT_BUDGET {
                continue;
            }
            rendered += 1;
            a.swim(
                bounds,
                a.returning.is_none() && !closing && hover_id == Some(a.spec.id.as_str()),
                reduced_motion,
            );
            a.start = out.len();
            out.resize(end, KoiState::default());
            a.pose(model, self.smooth_scale, &mut out[a.start..]);
            if let Some(ret) = &mut a.returning
                && ret.age >= 0.90
                && ret.breach_anchor.is_none()
                && !reduced_motion
            {
                ret.breach_anchor = model
                    .fish
                    .iter()
                    .zip(&out[a.start..end])
                    .filter(|(g, _)| g.p.x < -27.0)
                    .map(|(_, row)| point(row))
                    .min_by(|p, q| p.y.total_cmp(&q.y));
            }
            for k in 0..a.spec.children {
                settle_bubbles |= !a.bubbles[k].ready;
                let target = a.slipstream(k, first + k, bounds);
                a.bubbles[k].follow(target, if reduced_motion { 0.0 } else { DT });
            }
            first += a.spec.children;
            if i < count && a.returning.as_ref().is_none_or(|r| r.age < 0.45) {
                labels[label_count] = a.label(bounds);
                label_count += 1;
            }
        }
        self.bounds = Some(*bounds);
        if rendered >= count && first > 0 && settle_bubbles {
            self.settle(model, bounds, hero_rows, out);
            self.separate(bounds, hero_rows, out);
        }
        first = 0;
        for a in &mut self.school[..rendered] {
            let rows = &mut out[a.start..a.start + SLOTS + a.spec.children * BUBBLE];
            for (k, chunk) in rows[SLOTS..].chunks_exact_mut(BUBBLE).enumerate() {
                bubble(chunk, a.bubbles[k].pos, a.time, k, first + k);
            }
            first += a.spec.children;
            let family = family_colors && (1..=3).contains(&a.spec.family);
            let progress = a.visible(self.open);
            for (j, row) in rows.iter_mut().enumerate() {
                let source = model.palette[j];
                row.rad_scale = source.radius;
                row.salt_override = source.salt as f32;
                row.mode = MODE_AGENT_KOI + if source.spark { FLAG_AGENT_SPARK } else { 0.0 };
                row.tone = source.tone;
                if family {
                    row.family_tone = 4.0 * a.spec.family as f32 + row.tone as f32 + 0.72;
                }
                if (ANATOMY..SLOTS).contains(&j) {
                    for &[x, y, half] in &labels[..label_count] {
                        let dx = (row.x - x).abs() - half;
                        let dy = (row.y - y).abs() - 7.0;
                        row.d *= ease((dx.max(dy) - 1.0) / 6.0);
                    }
                }
                let aft = model
                    .fish
                    .get(j)
                    .map_or(1.0, |g| sat((g.p.x + 52.0) / 114.0));
                if let Some(birth) = a.birth {
                    emerge(row, j, aft, birth.age);
                } else if a.spawn_age < a.spawn_delay + 0.72 {
                    // Organic water-emergence rise for newly synced agents (zero abrupt pop-in).
                    let age = (a.spawn_age - a.spawn_delay).max(0.0);
                    if j >= SLOTS {
                        row.d *= ramp(age, 0.22, 0.68);
                    } else {
                        let rise = ease(age / 0.62);
                        let seed = noise_hash(j as u32 + 419);
                        let swirl = (1.0 - rise) * 4.5 * (0.4 + 0.6 * seed);
                        let ang = TAU * fract(j as f64 * 0.618034) + age * 2.4;
                        row.x += swirl * ang.cos();
                        row.y += swirl * ang.sin() + (1.0 - rise) * 3.0;
                        row.z -= (1.0 - rise) * 0.35;
                    }
                }
                if (ANATOMY..SLOTS).contains(&j) {
                    let edge = (row.x - bounds.left)
                        .min(bounds.right - row.x)
                        .min(row.y - bounds.top)
                        .min(bounds.bottom - row.y);
                    row.d *= ease(edge / 5.0);
                    row.x = bounded(row.x, bounds.left, bounds.right);
                    row.y = bounded(row.y, bounds.top, bounds.bottom);
                }
                if let Some(hit) = a.hit {
                    if j < SLOTS {
                        let surge = bell(hit - 0.48 * aft, 0.18);
                        row.d *= 1.0 + 1.8 * surge;
                        row.y -= surge;
                    } else {
                        let k = (j - SLOTS) / BUBBLE;
                        let surge = bell(hit - 0.48 - 0.12 * k as f64, 0.18);
                        row.d *= 1.0 + 2.6 * surge;
                        row.y -= 2.5 * surge;
                    }
                }
                if let Some(ret) = &a.returning {
                    ret.shimmer(row, j, aft, a.history[a.head].center.y);
                }
                row.d *= progress;
            }
            if let Some(hit) = &mut a.hit {
                *hit += DT;
                if *hit > 1.55 {
                    a.wave_offset += 1.55;
                    a.hit = None;
                }
            }
            if let Some(Birth { age, .. }) = &mut a.birth {
                *age += DT;
                if *age >= 3.78 {
                    a.wave_offset += 1.55;
                    a.birth = None;
                }
            }
        }
        // Keep the ring rows after every swimmer and its bubbles.
        for a in &self.school[..rendered] {
            if let Some(ret) = &a.returning {
                ret.meniscus(self.open, out);
            }
        }
        self.school.retain(|a| {
            !a.returning
                .as_ref()
                .is_some_and(|r| r.departing && r.age >= RETURN_DURATION)
        });
    }

    pub fn mask_pending(&self, pending: &[String], out: &mut [KoiState]) {
        for a in &self.school[..self.roster_len] {
            if pending.contains(&a.spec.id)
                && let Some(rows) = out.get_mut(a.start..a.start + SLOTS + a.spec.children * BUBBLE)
            {
                for row in rows {
                    row.d = 0.0;
                }
            }
        }
    }

    pub fn hit(&self, x: f64, y: f64, exclude_ids: &[String]) -> Option<usize> {
        let _bounds = self.bounds.as_ref()?;
        let mut best = f64::INFINITY;
        let mut result = None;
        for (i, a) in self.school.iter().enumerate() {
            if a.returning.is_some()
                || a.visible(self.open) < 0.5
                || a.birth.is_some_and(|b| b.age < 0.8)
                || exclude_ids.contains(&a.spec.id)
            {
                continue;
            }
            let center = a.history[a.head].center;
            let dx = x - center.x;
            let dy = y - center.y;
            let distance = sq(dx / 32.0) + sq(dy / 18.0);
            if distance <= 1.0 && distance < best {
                best = distance;
                result = Some(i);
            }
        }
        result
    }

    pub fn placements(
        &self,
        bounds: &PondBounds,
        open: f64,
        offset_y: f64,
        hover_id: Option<&str>,
    ) -> Vec<AgentPlacement> {
        self.school
            .iter()
            .enumerate()
            .filter(|(_, a)| {
                !a.returning
                    .as_ref()
                    .is_some_and(|r| r.departing && r.age > 0.45)
            })
            .map(|(index, a)| {
                let [x, y, half] = a.label(bounds);
                let p = a.history[a.head].center;
                let k = a.visible(open);
                let hover = hover_id == Some(a.spec.id.as_str());
                let alpha = ramp(k, 0.58, 1.0)
                    * a.birth.map_or(1.0, |b| ramp(b.age, 0.87, 1.42))
                    * a.returning
                        .as_ref()
                        .map_or(1.0, |r| 1.0 - ramp(r.age, 0.0, 0.45));
                AgentPlacement {
                    id: a.spec.id.clone(),
                    index,
                    x: p.x,
                    y: p.y + offset_y,
                    depth: (p.z / 75.0).clamp(-1.0, 1.0),
                    radius: 29.0 * bounds.scale * k.max(0.01),
                    label_left: x - half,
                    label_right: x + half,
                    label_top: y - 7.0 + offset_y,
                    label_alpha: alpha * if hover { 1.0 } else { 0.9 },
                    moons: a.spec.children,
                    behind: false,
                }
            })
            .collect()
    }
}

impl Swimmer {
    fn visible(&self, open: f64) -> f64 {
        let appear = if self.birth.is_some() {
            1.0
        } else {
            ease((self.spawn_age - self.spawn_delay) / 0.58)
        };
        sat(open) * appear
    }

    fn label(&self, bounds: &PondBounds) -> [f64; 3] {
        let p = self.history[self.head].center;
        let half = self
            .spec
            .name_half
            .max(0.0)
            .min(((bounds.right - bounds.left) * 0.5 - 2.0).max(0.0));
        let x = bounded(p.x, bounds.left + half + 2.0, bounds.right - half - 2.0);
        let sign = if self.lane.y < bounds.hero_y {
            -1.0
        } else {
            1.0
        };
        let y = bounded(
            p.y + sign * (14.0 * bounds.scale + 12.0),
            bounds.top + 7.0,
            bounds.bottom - 7.0,
        );
        [x, y, half]
    }
}
