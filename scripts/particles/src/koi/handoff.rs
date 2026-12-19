//! A skipping stone borrows the hero grains or uses a separate cloud while Rook speaks.
use super::common::*;

const FORMED: f64 = 0.65;
const FIRE: f64 = 1.15;
const LAND: f64 = 2.55;
const STOPS: [f64; 5] = [FIRE, 1.67, 2.04, 2.31, LAND];
const LOFT: [f64; 4] = [12.0, 6.5, 3.5, 1.5];
const CORE: usize = 1280;
const RING: usize = 152;
const TRANSIENT: usize = 320 + 3 * 80;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum HandoffKind {
    Launch,
    Send,
    Report,
}

#[derive(Clone, Copy, Debug)]
pub struct HandoffEvent {
    pub impacted: bool,
    pub finished: bool,
    pub impact_pos: V,
    pub impact_dir: V,
}

pub struct HandoffFlight {
    kind: HandoffKind,
    id: Option<String>,
    origin: V,
    target: V,
    recipient: V,
    direction: f64,
    kisses: [V; 3],
    tick: u16,
    previous: Vec<V>,
}

impl HandoffFlight {
    pub fn new(kind: HandoffKind, target_id: Option<String>, target_pos: V, hero_y: f64) -> Self {
        let (origin, target) = if kind == HandoffKind::Report {
            // Inbound update comet flies from the active agent koi back to Rook's hero anchor.
            (V::new(target_pos.x, target_pos.y, 0.0), V::new(0.0, hero_y, 0.0))
        } else {
            (V::new(0.0, hero_y, 0.0), V::new(target_pos.x, target_pos.y, 0.0))
        };
        Self {
            kind,
            id: target_id,
            origin,
            target,
            recipient: target,
            direction: (target.y - origin.y).atan2(target.x - origin.x),
            kisses: [origin; 3],
            tick: 0,
            previous: Vec::new(),
        }
    }

    pub fn target_id(&self) -> Option<&str> {
        self.id.as_deref()
    }

    pub fn kind(&self) -> HandoffKind {
        self.kind
    }

    pub fn target_pos(&self) -> V {
        self.target
    }

    /// Bind a newly returned thread ID and pond target to an already-in-flight generic launch stone
    /// without snapping the stone back to tick 0. Returns true if impact already occurred.
    pub fn bind_target(&mut self, id: String, target_pos: V) -> bool {
        let target_pos = V::new(target_pos.x, target_pos.y, 0.0);
        self.id = Some(id);
        self.target = target_pos;
        self.recipient = target_pos;
        self.direction = (target_pos.y - self.origin.y).atan2(target_pos.x - self.origin.x);
        self.tick > 153
    }

    pub fn is_active(&self) -> bool {
        self.tick <= 255
    }

    fn at(&self, t: f64) -> V {
        let k = (t > STOPS[1]) as usize + (t > STOPS[2]) as usize + (t > STOPS[3]) as usize;
        let u = sat((t - STOPS[k]) / (STOPS[k + 1] - STOPS[k]));
        let lift = LOFT[k] * 4.0 * u * (1.0 - u);
        let v = sat((t - FIRE) / (LAND - FIRE));
        let progress =
            (1.19 * v - 0.19 * v * v) * (1.0 - (1.0 - v).powi(16)) + 0.81 * (1.0 - v) * v.powi(14);
        let mut p = between(self.origin, self.target, progress);
        p.y -= lift;
        p.z = lift;
        p
    }

    pub fn impact_dir(&self) -> V {
        let a = self.at(LAND - 0.08);
        let b = self.at(LAND);
        let d = V::new(b.x - a.x, b.y - a.y, 0.0);
        if d.len2() > 1e-4 {
            d.unit2()
        } else {
            let fallback = V::new(self.target.x - self.origin.x, self.target.y - self.origin.y, 0.0);
            if fallback.len2() > 1e-4 {
                fallback.unit2()
            } else {
                V::new(-1.0, 0.0, 0.0)
            }
        }
    }

    fn advance(&mut self, live: Option<(V, V)>, count: usize) -> (Frame, HandoffEvent) {
        let t = self.tick as f64 / 60.0;
        if let Some((pos, velocity)) = live {
            if self.kind == HandoffKind::Report {
                if t <= FIRE {
                    self.origin = V::new(pos.x, pos.y, 0.0);
                }
            } else {
                self.recipient = V::new(pos.x, pos.y, 0.0);
                if velocity.len2() > 0.001 {
                    self.direction = velocity.y.atan2(velocity.x);
                }
                if t <= LAND {
                    self.target = pos.add(velocity.scale(LAND - t));
                    self.target.z = 0.0;
                }
            }
        }
        // Once a kiss touches water, its center stays there even if the fish turns.
        for k in 0..3 {
            if t < STOPS[k + 1] + DT {
                self.kisses[k] = self.at(STOPS[k + 1]);
            }
        }
        let frame = Frame::new(self, t);
        self.previous.resize(count, V::default());
        let impacted = self.tick == 153;
        self.tick = (self.tick + 1).min(256);
        (
            frame,
            HandoffEvent {
                impacted,
                finished: !self.is_active(),
                impact_pos: self.target,
                impact_dir: self.impact_dir(),
            },
        )
    }

    pub fn step_hero(
        &mut self,
        peel_base: &[KoiState; COUNT],
        return_base: &[KoiState; COUNT],
        target_live: Option<(V, V)>,
        out: &mut [KoiState; COUNT],
    ) -> HandoffEvent {
        let (frame, event) = self.advance(target_live, COUNT);
        if event.finished {
            *out = *return_base;
            return event;
        }
        let fish = &base_sculpture().fish;
        for (i, row) in out.iter_mut().enumerate() {
            let j = i * 811 % COUNT;
            *row = frame.morph(
                self,
                i,
                j,
                Some((&peel_base[i], &return_base[i], fish[i])),
            );
            self.velocity(i, row);
        }
        event
    }

    pub fn step_transient(
        &mut self,
        target_live: Option<(V, V)>,
        hero_world: Option<&[KoiState; COUNT]>,
        out: &mut Vec<KoiState>,
    ) -> HandoffEvent {
        let (frame, event) = self.advance(target_live, TRANSIENT);
        if !event.finished {
            out.reserve(TRANSIENT);
            for i in 0..TRANSIENT {
                // Keep opposite pairs together and sample all three rings around their full circumference.
                let j = if i < 320 {
                    (i / 2) * 8 + i % 2
                } else {
                    CORE + (i - 320) * RING / 80
                };
                let mut row = frame.morph(self, i, j, None);
                if self.kind != HandoffKind::Report {
                    if let Some(hw) = hero_world {
                        // Peel transient grains gently out of the live hero pose during windup.
                        let peel = ramp(frame.t, 0.0, FORMED);
                        if peel < 1.0 {
                            let src = hw[(i * 811) % COUNT];
                            row.x = mix(src.x, row.x, peel);
                            row.y = mix(src.y, row.y, peel);
                            row.z = mix(src.z, row.z, peel);
                        }
                    }
                }
                self.velocity(i, &mut row);
                out.push(row);
            }
        }
        event
    }

    fn velocity(&mut self, i: usize, row: &mut KoiState) {
        let prev = &mut self.previous[i];
        if self.tick > 1 && row.stone_or_crest >= 0.0 {
            row.vx = (row.x - prev.x) / DT;
            row.vy = (row.y - prev.y) / DT;
        }
        *prev = V::new(row.x, row.y, 0.0);
    }
}

struct Frame {
    t: f64,
    center: V,
    spin: f64,
    recoil: f64,
    stone: f64,
    stream: f64,
    halo: f64,
}

impl Frame {
    fn new(f: &HandoffFlight, t: f64) -> Self {
        let wind = FIRE - FORMED;
        let elapsed = (t - FORMED).max(0.0);
        let charge = sat(elapsed / wind);
        let spin = TAU * 3.85 * (elapsed - wind * charge * (1.0 - 0.5 * charge));
        let draw = 3.2 * ramp(t, FIRE - 0.22, FIRE - 0.08) * ramp(t, FIRE, FIRE - 0.08);
        let mut center = f.at(t);
        center.x += if f.target.x > 0.0 { -draw } else { draw };
        Self {
            t,
            center,
            spin,
            recoil: STOPS[1..].iter().map(|stop| bell(t - stop, 0.054)).sum(),
            stone: ramp(t, FORMED - 0.24, FORMED) * ramp(t, LAND + 0.2, LAND),
            stream: ramp(t, FIRE - 0.06, FIRE + 0.32),
            halo: ramp(t, FORMED - 0.17, FORMED + 0.28),
        }
    }

    fn ellipsoid(&self, j: usize) -> (V, f64) {
        let pair = (j / 2) as f64;
        let h = 2.0 * fract((pair + 0.5) * 0.754877666) - 1.0;
        let az = TAU * fract(pair * 0.618034);
        let r = (1.0 - h * h).sqrt();
        let local = az + if j % 2 == 1 { 0.0 } else { TAU * 0.5 } - self.spin;
        let size = if j % 2 == 1 { 22.0 } else { -22.0 } * (1.0 + 0.035 * (2.0 * local).cos());
        let mut stone = V::new(
            size * r * az.cos(),
            size * 0.224 * h,
            size * 0.84 * r * az.sin(),
        );
        let wobble = self.spin.sin();
        rotate(
            &mut stone.y,
            &mut stone.z,
            0.318 + 0.015 * wobble - 0.042 * self.recoil,
        );
        rotate(&mut stone.x, &mut stone.y, -0.052 + 0.024 * wobble);
        let rim = bell(h - 0.08, 0.19);
        let flash = (15.0 * (local.cos() - 1.0)).exp();
        let vein = (6.0 * ((local + 1.0).cos() - 1.0)).exp();
        let light = 0.008
            + 0.023 * sat(0.5 - h)
            + 0.018 * sat(stone.z / 15.0)
            + rim * (0.056 + 0.054 * vein + 0.84 * flash)
            + 0.22 * flash * bell(h + 0.36, 0.24)
            + 0.15 * bell(stone.x + 7.0, 10.0) * bell(stone.y + 4.5, 1.3)
            + 0.43 * self.recoil * bell(stone.y - 5.0, 1.9) * bell(stone.x, 8.0);
        (self.center.add(stone), light)
    }

    fn morph(
        &self,
        f: &HandoffFlight,
        i: usize,
        j: usize,
        hero: Option<(&KoiState, &KoiState, Grain)>,
    ) -> KoiState {
        let t = self.t;
        let age = t - LAND;
        let send = self.kind_is_steer(f.kind);
        let report = f.kind == HandoffKind::Report;
        let seed = noise_hash(i as u32 + 473);
        let salt2 = noise_hash(i as u32 + 1127);
        let a = TAU * fract(j as f64 * 0.618033989);
        let lane = (j % 3) as f64 - 1.0;
        let (mut p, light) = self.ellipsoid(j);
        let mut d = light * (0.23 + 0.6 * seed);
        let mut source = f.target;
        let mut back = age;
        let mut crest = 0.0;
        let mut angle = 0.0;
        if j >= CORE {
            let k = (j - CORE) / RING + 1;
            let index = (j - CORE) % RING;
            let stop = STOPS[k];
            let q = TAU * (index as f64 + 0.25 * salt2) / RING as f64;
            let (sin, cos) = q.sin_cos();
            let delay = 0.34
                * seed
                * self.stream
                * if k == 4 {
                    ramp(t, stop, stop - 0.84)
                } else {
                    1.0
                };
            let behind = if t < FIRE {
                self.center
            } else {
                f.at(stop.min(t - delay))
            };
            let spread = 3.0 + 51.0 * delay * salt2.sqrt();
            let w = V::new(
                spread * (a + 0.9 * t).sin(),
                0.51 * spread * (a + 0.9 * t).cos(),
                4.0 * a.cos(),
            );
            let radius = if k % 2 == 1 { 28.0 } else { 37.0 }
                + 1.1 * (2.0 * q - self.spin * 0.42).cos()
                + 1.3 * (salt2 - 0.5);
            let whirl = V::new(radius * cos, 6.0 + radius * 0.263 * sin, 6.0 * sin);
            let gleam = (0.017
                + 0.155 * (4.0 * ((q - self.spin + 0.55 * k as f64).cos() - 1.0)).exp())
                * ramp((whirl.x / 22.0).hypot(whirl.y / 8.0), 0.88, 1.12);
            p = between(
                between(p, self.center.add(whirl), self.halo),
                behind.add(w),
                self.stream,
            );
            d = mix(
                mix(d, gleam * (0.3 + seed), self.halo),
                (0.027 + 0.125 * salt2)
                    * (0.08 + 0.92 * ramp(seed, 0.0, 0.45))
                    * sq(1.0 - 0.78 * seed),
                self.stream,
            );
            if k < 4 {
                source = f.kisses[k - 1];
                let water = t - stop;
                let u = sat(water / 1.26);
                let rad = (56.0 - 3.0 * k as f64) * (1.0 - sq(1.0 - u));
                let radius = rad
                    * (1.0
                        + 0.036 * (3.0 * q + water * 2.0).sin()
                        + 0.024 * (5.0 * q - 3.0 * water).sin()
                        + 0.026 * (salt2 - 0.5))
                    * if index % 4 == 1 { 0.76 } else { 1.0 };
                let ring = V::new(
                    radius * cos,
                    radius * 0.355 * sin + 1.1 * (2.0 * q + water * 3.0).sin(),
                    5.0 * sin,
                );
                let glow = (0.29 + 0.91 * sq((q + 0.84).sin()))
                    * (0.49 + 0.51 * sq((4.0 * q + water * 4.0).sin()));
                let bloom = ramp(water - delay * 0.57, -0.11, 0.22);
                p = between(p, source.add(ring), bloom);
                let flash = bell(water, 0.072) * bell(seed, 0.34);
                d = mix(d, 1.45 * glow * sq(1.0 - u), bloom) * ramp(water, 0.0, 0.18)
                    + 0.92 * flash
                    + d * (1.0 - bloom) * ramp(water, 0.0, -0.11);
                angle = (0.355 * cos).atan2(-sin);
                crest = bloom * ramp(water, 0.03, 0.32) * (0.42 + 0.58 * sq(sin));
                back += 0.14;
            }
        }
        if age >= 0.0 && !(CORE..CORE + 3 * RING).contains(&j) {
            let (sin, cos) = a.sin_cos();
            let u = sat(age / 1.45);
            let radius = if send { 36.0 } else if report { 44.0 } else { 66.0 } * (1.0 - sq(1.0 - u));
            let (band, gain) = match j {
                0..400 => (1.0, if send { 0.34 } else { 0.66 }),
                400..680 => (0.77, if send { 0.20 } else { 0.37 }),
                _ => (0.18 + 0.79 * seed, 0.21),
            };
            let rr = radius
                * band
                * (1.0 + 0.033 * (3.0 * a + 3.0 * age).sin() + 0.022 * (7.0 * a - 2.0 * age).sin())
                + 0.82 * (salt2 - 0.5);
            let mist = j >= 680;
            let mut swell = V::new(rr * cos, rr * 0.405 * sin, 8.0 * sin);
            let open = ramp(age, 0.0, 0.29);
            let shimmer = (0.26 + 0.74 * sq((a + 0.92).sin()))
                * (0.44 + 0.56 * sq((5.0 * a - 4.0 * age).sin()));
            let mut energy = gain * shimmer * (1.0 - 0.79 * u) * if send { 0.59 } else { 1.0 };
            if mist {
                swell.y -= 32.0 * salt2 * (TAU * 0.5 * sat(age / 0.93)).sin();
                if send {
                    let flow = ease((age + 0.16 - 0.54 * seed) / 0.87);
                    let curl = 4.0 * flow * (1.0 - flow);
                    let local = V::new(
                        -30.0 + 62.0 * flow,
                        4.0 * sin + curl * (12.0 + 4.0 * lane + 2.0 * (3.0 * a).sin()),
                        6.0 * cos,
                    );
                    let stream = f.recipient.add(turn_xy(local, f.direction));
                    swell = between(
                        swell,
                        stream.sub(source),
                        ramp(age, 0.0, 0.41) * ramp(age, 1.42, 0.76),
                    );
                    energy =
                        (0.017 + 0.071 * salt2) * (0.56 + 0.44 * sq((4.0 * a + flow * 5.0).sin()));
                }
            } else {
                angle = (0.405 * cos).atan2(-sin);
                crest = open * 0.72 * (0.3 + 0.7 * sq(sin));
            }
            p = between(p, source.add(swell), open);
            d = mix(d, energy, open) + 0.036 * bell(age - 0.07, 0.055);
        }
        let mut tone = 2;
        if let Some((peel_b, ret_b, g)) = hero {
            tone = if back > 0.0 { ret_b.tone } else { peel_b.tone };
            let peel_pos = V::new(peel_b.x, peel_b.y, peel_b.z * 48.0);
            let ret_pos = V::new(ret_b.x, ret_b.y, ret_b.z * 48.0);
            let aft = sat((g.p.x + 52.0) / 114.0);
            let peel = if g.part as u8 >= Part::Tail as u8 {
                g.u
            } else {
                0.0
            };
            let lag = 0.265 * seed + 0.07 * (1.0 - aft) * (1.0 - 0.85 * peel);
            let close = ease((t / FORMED - lag) / (0.665 + 0.04 * peel));
            if close < 1.0 {
                let curl = 4.0 * close * (1.0 - close);
                let side = if g.p.x >= 0.0 { 1.0 } else { -1.0 };
                let flutter = (3.0 * a + close * 5.0).sin() + 0.54 * (7.0 * a - 6.0 * close).sin();
                let lane = 9.0 * lane + 3.0 * a.sin() + 1.5 * flutter;
                let spine = bez(
                    peel_pos,
                    f.origin
                        .add(V::new(side * 50.0, side * (-46.0 + lane), 8.0)),
                    f.origin
                        .add(V::new(-side * 38.0, side * (-34.0 + lane), 14.0)),
                    self.center,
                    close,
                );
                let band = V::new(
                    side * 3.0 * a.sin() + flutter,
                    side * (8.0 + lane * 0.28),
                    5.0 * a.sin(),
                );
                p = between(between(peel_pos, p, close), spine, 0.94 * curl).add(band.scale(curl));
                let drift =
                    (0.012 + 0.065 * salt2) * (0.56 + 0.44 * sq((4.0 * a + close * 5.0).sin()));
                d = mix(
                    mix(peel_b.d, drift, ramp(close, 0.0, 0.28)),
                    d,
                    ramp(close, 0.71, 1.0),
                );
            }
            if back > 0.0 {
                // Fit the study's longest return (0.96 s delay plus 1.46 s travel) into 1.70 s.
                let delay = 0.30 + 0.54 * seed + 0.12 * aft;
                let home = ease((back * (2.42 / 1.70) - delay) / 1.46);
                let curl = home * (1.0 - home) * 4.0;
                let dest = f
                    .origin
                    .add(turn_xy(ret_pos.sub(f.origin), -1.46 * (1.0 - home)));
                let axis = source.sub(f.origin);
                let normal = turn_xy(axis, TAU * 0.25);
                let band = normal.scale(0.23 + 0.044 * (3.0 * a).sin() + 0.03 * salt2);
                let spine = between(source, f.origin, home).add(normal.scale(0.045 * lane * curl));
                p = between(between(p, dest, home), spine, 0.88 * sq(curl)).add(band.scale(curl));
                let drift =
                    (0.018 + 0.081 * salt2) * (0.56 + 0.44 * sq((4.0 * a + home * 5.0).sin()));
                d = mix(
                    mix(d, drift, ramp(home, 0.0, 0.26)),
                    ret_b.d,
                    ramp(home, 0.64, 1.0),
                );
            }
        } else {
            d *= ramp(t, 0.0, FORMED) * ramp(age, 1.7, 0.75);
        }
        if send {
            let local = turn_xy(p.sub(f.recipient), -f.direction - TAU * 0.5);
            d *= 1.0
                - 0.92
                    * ramp(((local.x - 1.0) / 41.0).hypot(local.y / 20.0), 1.4, 0.8)
                    * ramp(age, -0.5, -0.2)
                    * ramp(age, 1.75, 1.25);
        }
        let mut row = KoiState::simple(p.x, p.y, 0.0, 0.0, d, p.z / 48.0, tone);
        row.mode = MODE_HANDOFF_HERO;
        crest *= ramp(back, 0.74, 0.29);
        if crest > 0.0 {
            row.stone_or_crest = -crest as f32;
            (row.vy, row.vx) = angle.sin_cos();
        } else if j < CORE {
            row.stone_or_crest = self.stone as f32;
        }
        row
    }

    #[inline]
    fn kind_is_steer(&self, kind: HandoffKind) -> bool {
        kind == HandoffKind::Send
    }
}
