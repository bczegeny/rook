use super::*;

#[derive(Clone, Default)]
struct Bud {
    id: Option<String>,
    born: Option<u64>,
    tucked: Option<u64>,
    phase: f32,
}

#[derive(Default)]
pub(super) struct Node {
    seed: u32,
    asking_at: Option<u64>,
    answered: Option<(u64, u64)>,
    buds: [Option<Bud>; MOONS],
    pub(super) number: usize,
    pub(super) top: f64,
    pub(super) fold_shift: [f64; 2],
    pub(super) compact: bool,
}

impl Node {
    pub(super) fn inherit(orbit: &Orbit, spec: &ThreadSpec) -> Self {
        let old = orbit
            .planets
            .iter()
            .find(|p| p.id == spec.id)
            .map(|p| &p.node);
        let tick = orbit.tick;
        let mut node = Self {
            seed: spec.seed,
            number: old.map_or(0, |p| p.number),
            ..Default::default()
        };
        let onset = old.and_then(|p| p.asking_at);
        if spec.status.as_deref() == Some("asking") {
            node.asking_at = Some(onset.unwrap_or(tick));
        } else {
            node.answered = onset.map(|at| (at, tick)).or_else(|| {
                old.and_then(|p| p.answered)
                    .filter(|&(_, end)| tick - end < 9)
            });
        }
        let mut pending = [false; MOONS];
        let id = |i: usize| spec.child_ids.get(i).filter(|s| !s.is_empty());
        // Reserve every surviving socket before assigning any new children.
        for i in 0..spec.moons.len() {
            let same = old.and_then(|p| {
                p.buds.iter().enumerate().find(|(slot, b)| {
                    node.buds[*slot].is_none()
                        && b.as_ref().is_some_and(|b| {
                            b.tucked.is_none()
                                && id(i).map_or(b.id.is_none() && *slot == i, |key| {
                                    b.id.as_ref() == Some(key)
                                })
                        })
                })
            });
            if let Some((slot, b)) = same {
                node.buds[slot] = b.clone();
            } else {
                pending[i] = true;
            }
        }
        for (i, add) in pending.into_iter().enumerate() {
            if !add {
                continue;
            }
            let slot = (0..MOONS)
                .filter(|&j| node.buds[j].is_none())
                .min_by_key(|&j| (old.is_some_and(|p| p.buds[j].is_some()), j != i))
                .unwrap();
            let seed = id(i).map_or(spec.seed.wrapping_add(i as u32), |s| {
                s.bytes()
                    .fold(spec.seed, |a, b| a.wrapping_mul(31).wrapping_add(b as u32))
            });
            node.buds[slot] = Some(Bud {
                id: id(i).cloned(),
                born: old.map(|_| tick),
                tucked: None,
                phase: seed.wrapping_mul(2654435761) as f32 / u32::MAX as f32,
            });
        }
        if let Some(old) = old {
            for (i, b) in old.buds.iter().enumerate() {
                if node.buds[i].is_none()
                    && let Some(mut b) = b.clone()
                {
                    let at = *b.tucked.get_or_insert(tick);
                    if tick - at < 11 {
                        node.buds[i] = Some(b);
                    }
                }
            }
        }
        node
    }

    pub(super) fn slots(&self) -> usize {
        self.buds
            .iter()
            .rposition(Option::is_some)
            .map_or(0, |i| i + 1)
    }
}

impl Orbit {
    pub(super) fn assign_numbers(&mut self) {
        for i in 0..self.len() {
            if self.planets[i].node.number == 0 {
                self.planets[i].node.number = (1..=PLANETS)
                    .find(|&n| !self.planets.iter().any(|p| p.node.number == n))
                    .unwrap();
            }
        }
    }
    pub(super) fn name_top(&self, p: &Planet) -> f64 {
        if self.neural && self.persistent_labels {
            p.node.top
        } else {
            self.fit().name_top(p.place)
        }
    }

    pub(crate) fn set_persistent_labels(&mut self, persistent: bool) {
        if self.persistent_labels != persistent {
            self.persistent_labels = persistent;
            if self.neural {
                self.place_labels();
            }
        }
    }

    pub(crate) fn place_labels(&mut self) {
        let fit = self.fit();
        if !self.neural || !self.persistent_labels {
            self.name_spans = place_names(&self.planets, fit);
            return;
        }
        self.name_spans.resize(self.len(), [0.; 2]);
        let mut order: [usize; PLANETS] = std::array::from_fn(|i| i);
        let order = &mut order[..self.len()];
        order.sort_unstable_by_key(|&i| {
            (
                Some(i) != self.hover,
                self.planets[i].node.asking_at.is_none(),
                self.planets[i].node.number,
            )
        });
        // Reserve space for a short tag at each seat before expanding the priority names.
        for reserve in [true, false] {
            for (rank, &i) in order.iter().enumerate() {
                let p = &self.planets[i];
                let width = if reserve {
                    (2. * p.name_half).min(20.)
                } else {
                    2. * p.name_half
                };
                let x = p.place.x;
                let first = fit.name_top(p.place);
                let [floor, ceiling] = self.label_bounds;
                let mut best = [fit.left, fit.left, first];
                let mut score = f64::NEG_INFINITY;
                let first = first.max(floor).min(ceiling - NAME_ROW);
                for top in [first, first + fit.sign * NAME_ROW] {
                    if top < floor || top + NAME_ROW > ceiling {
                        continue;
                    }
                    let mut blocks = [(0., 0.); 2 * PLANETS + 1];
                    let mut n = 0;
                    if top < 40. && top + NAME_ROW > -32. {
                        blocks[n] = (-78., 78.);
                        n += 1;
                    }
                    for (j, q) in self.planets.iter().enumerate() {
                        let r = 1.75 * q.place.radius;
                        if i != j
                            && top < q.place.y + r + NAME_GAP
                            && top + NAME_ROW > q.place.y - r - NAME_GAP
                        {
                            blocks[n] = (q.place.x - r - NAME_GAP, q.place.x + r + NAME_GAP);
                            n += 1;
                        }
                    }
                    for &j in &order[..if reserve { rank } else { order.len() }] {
                        if j != i
                            && (self.planets[j].node.top - top).abs() < NAME_ROW - 1e-6
                            && self.planets[j].name_half > 0.
                        {
                            let [a, b] = self.name_spans[j];
                            blocks[n] = (a - NAME_GAP, b + NAME_GAP);
                            n += 1;
                        }
                    }
                    blocks[n] = (fit.right, fit.right);
                    blocks[..=n].sort_unstable_by(|a, b| a.0.total_cmp(&b.0));
                    let mut lo = fit.left;
                    for &(a, b) in &blocks[..=n] {
                        let hi = a.min(fit.right);
                        if hi > lo {
                            let w = width.min(hi - lo);
                            let start = (x - w / 2.).min(hi - w).max(lo);
                            let shift = (start + w / 2. - x).abs();
                            let priority = Some(i) == self.hover || p.node.asking_at.is_some();
                            let overlap = reserve
                                && order[..rank].iter().any(|&j| {
                                    let q = &self.planets[j];
                                    (top - q.node.top).abs() < NAME_ROW - 1e-6
                                        && (q.place.x - x).abs()
                                            < p.name_half + q.name_half + NAME_GAP
                                });
                            let value = w
                                - if priority { 0.65 } else { 1.8 } * shift
                                - if overlap {
                                    5.
                                } else if top == first {
                                    0.
                                } else {
                                    3.
                                }
                                + if w >= width.min(32.) {
                                    100.
                                } else if w >= 18. {
                                    50.
                                } else {
                                    0.
                                };
                            if value > score && (shift <= w / 2. + 44. || reserve || priority) {
                                best = [start, start + w, top];
                                score = value;
                            }
                        }
                        lo = lo.max(b);
                    }
                }
                let [mut left, mut right, mut top] = best;
                let compact =
                    right - left < 32. && right - left < width - 0.5 && self.hover != Some(i);
                if right - left < width.min(18.) {
                    let w = (fit.right - fit.left).min(if compact { 18. } else { width });
                    left = (x - w / 2.).max(fit.left).min(fit.right - w);
                    right = left + w;
                    top = first.max(floor).min(ceiling - NAME_ROW);
                }
                self.name_spans[i] = [left, right];
                self.planets[i].node.top = top;
                self.planets[i].node.compact = compact;
            }
        }
    }

    // Each of the six former moon records stores a bud in place and routing data in motion.
    pub(super) fn node_bodies(&self, i: usize, rows: &mut [[f32; 12]]) {
        let p = &self.planets[i];
        let node = &p.node;
        let age = |at: u64| (self.tick - at) as f32 / 60.;
        let base = PLANETS + MOONS * i;
        let mut rank = 0;
        for (j, bud) in node.buds.iter().enumerate() {
            if let Some(b) = bud {
                rows[base + j][..4].copy_from_slice(&[
                    b.born.map_or(2., age),
                    b.tucked.map_or(-1., age),
                    b.phase,
                    rank as f32,
                ]);
                if b.tucked.is_none() {
                    rank += 1;
                }
            } else {
                rows[base + j][0] = -1.;
            }
        }
        rows[base + 1][6] = node.seed.wrapping_mul(2654435761) as f32 / u32::MAX as f32;
        let [l, r] = self.name_spans[i];
        let alpha = rows[i][10];
        rows[base + 2][4..8].copy_from_slice(&[
            l as f32,
            r as f32,
            self.name_top(p) as f32 + self.y,
            alpha,
        ]);
        let (start, release) = if let Some(at) = node.asking_at {
            (age(at), -1.)
        } else if let Some((at, end)) = node.answered {
            (age(at), age(end))
        } else {
            (-1., -1.)
        };
        rows[base + 4][4..8].copy_from_slice(&[start, release, self.fit().sign as f32, 0.]);
        rows[SYSTEMS + i][10..].copy_from_slice(&[100., 100.]);
    }
}

// A socket follows the live form anchor, even while the fitted seats move.
impl Orbit {
    pub(crate) fn route(&mut self, rows: &mut [[f32; 12]], anchor: f32, scale: f32, fold: f32) {
        let mut order = [(0usize, 0f32); PLANETS];
        let order = &mut order[..self.len()];
        for (i, item) in order.iter_mut().enumerate() {
            *item = (i, (rows[i][1] - anchor).atan2(rows[i][0]));
        }
        order.sort_unstable_by(|a, b| a.1.total_cmp(&b.1));
        for (rank, &(i, angle)) in order.iter().enumerate() {
            let [x, y, r, ..] = rows[i];
            let base = PLANETS + MOONS * i;
            let seed = rows[base + 1][6];
            let (sy, cx) = angle.sin_cos();
            let mut clearance = f32::INFINITY;
            let mut left = std::f32::consts::PI;
            let mut right = left;
            let mut trunk = None;
            let length = x.hypot(y - anchor);
            for &(j, a) in order.iter() {
                if j == i {
                    continue;
                }
                let q = rows[j];
                let delta = signed((a - angle) as f64) as f32;
                if delta < 0. {
                    left = left.min(-delta);
                } else {
                    right = right.min(delta);
                }
                let along = q[0] * cx + (q[1] - anchor) * sy;
                let cross = (q[0] * sy - (q[1] - anchor) * cx).abs();
                let free = cross.hypot(along - along.clamp(0., length)) - q[2];
                clearance = clearance.min(free.max(0.));
                if delta.abs() < 0.095
                    && along < length - r
                    && along > 48.
                    && trunk.is_none_or(|(_, dist)| along < dist)
                {
                    trunk = Some((j, along));
                }
            }
            let offset = 0.5 * ((0.14 - left).max(0.) - (0.14 - right).max(0.));
            let (s, c) = (angle + offset).sin_cos();
            let radius = scale / (c / 27.).hypot(s / 18.);
            let (ax, ay) = (c * radius, anchor + s * radius);
            let flip = if cx * self.fit().sign as f32 >= 0. {
                1.
            } else {
                -1.
            };
            let (bx, by) = (
                x - r * (0.85 * cx + 0.11 * sy * flip),
                y - r * (0.85 * sy - 0.11 * cx * flip),
            );
            let (dx, dy) = (bx - ax, by - ay);
            let len = dx.hypot(dy).max(1.);
            let (nx, ny) = (-dy / len, dx / len);
            let cap = match self.len() {
                1..=4 => 18.,
                5..=8 => 10.,
                _ => 5.,
            };
            let side = if seed < 0.5 { -1. } else { 1. };
            let sector = if side > 0. { right } else { left };
            let mut bow = side
                * (0.12 * len)
                    .min(cap)
                    .min(0.25 * clearance)
                    .min(0.14 * len * sector);
            for _ in 0..3 {
                let conflict = (1..16).any(|k| {
                    let t = k as f32 / 16.;
                    let v = 1. - t;
                    let along = t * (0.90 * v * v + 2.28 * v * t + t * t);
                    let across = 3. * t * v * (v + 0.45 * t) * bow;
                    let px = ax + along * dx + across * nx;
                    let py = ay + along * dy + across * ny;
                    order.iter().any(|&(j, _)| {
                        let q = rows[j];
                        let [l, h, top, alpha]: [f32; 4] =
                            rows[PLANETS + j * MOONS + 2][4..8].try_into().unwrap();
                        (i != j && (px - q[0]).hypot(py - q[1]) < q[2] + 4.)
                            || (alpha > 0.
                                && px > l - 4.
                                && px < h + 4.
                                && py > top - 4.
                                && py < top + 26.)
                    })
                });
                if !conflict {
                    break;
                }
                bow *= 0.5;
            }
            // The label and hit layout follow the same cubic as the closing lip.
            let v = 1. - fold;
            let along = fold * (0.90 * v * v + 2.28 * v * fold + fold * fold);
            let across = 3. * fold * v * (v + 0.45 * fold) * bow;
            self.planets[i].node.fold_shift = [
                (ax * v + (along - fold) * dx + across * nx) as f64,
                ((ay - anchor) * v + (along - fold) * dy + across * ny) as f64,
            ];
            rows[base][4..8].copy_from_slice(&[ax, ay, bx, by]);
            rows[base + 1][4..8].copy_from_slice(&[bow, (clearance * 0.25).min(6.), seed, flip]);
            rows[base + 3][4..8].copy_from_slice(&[
                trunk.map_or(-1., |(j, _)| j as f32),
                rank as f32,
                len,
                0.,
            ]);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn replace(o: &Orbit, roster: &str) -> Orbit {
        let list = Json::parse(roster.as_bytes()).unwrap();
        let specs = ThreadSpec::parse(list.list().unwrap(), false).unwrap();
        o.roster(&specs, &[[1.; 12]; 10], true)
    }

    #[test]
    fn child_sockets_and_question_onset_follow_the_parent() {
        let mut o = Orbit::new(vec![]);
        o.neural = true;
        o.tick = 12;
        let mut a = replace(
            &o,
            r#"[{"id":"a","status":"asking","moons":[0.2,0.3,0.2],"child_ids":["x","y"]},{"id":"b"}]"#,
        );
        let before = &a.planets[0].node;
        assert_eq!(before.asking_at, Some(12));
        assert_eq!(before.buds[2].as_ref().unwrap().id, None);
        assert!(before.buds.iter().flatten().all(|b| b.born.is_none()));
        a.tick += 80;
        let mut b = replace(
            &a,
            r#"[{"id":"b"},{"id":"a","status":"asking","moons":[0.3,0.3],"child_ids":["y","z"]}]"#,
        );
        let after = &b.planets[1].node;
        assert_eq!(after.asking_at, Some(12));
        assert_eq!(after.buds[1].as_ref().unwrap().id.as_deref(), Some("y"));
        assert_eq!(after.buds[0].as_ref().unwrap().tucked, Some(92));
        assert!(
            after
                .buds
                .iter()
                .flatten()
                .any(|b| b.id.as_deref() == Some("z") && b.born == Some(92))
        );
        b.tick += 12;
        let c = replace(&b, r#"[{"id":"a","status":"working","moons":[0.3,0.2]}]"#);
        assert_eq!(c.planets[0].node.asking_at, None);
        assert_eq!(c.planets[0].node.answered, Some((12, 104)));
        assert_eq!(
            c.planets[0]
                .node
                .buds
                .iter()
                .flatten()
                .filter(|b| b.tucked.is_none())
                .count(),
            2
        );
        let d = replace(&c, r#"[{"id":"a","status":"asking"}]"#);
        assert_eq!(d.planets[0].node.asking_at, Some(104));
    }

    #[test]
    fn persistent_names_stagger_before_numbering() {
        let mut o = Orbit::new(vec![]);
        o.neural = true;
        o.persistent_labels = true;
        let mut o = replace(
            &o,
            r#"[{"id":"a","name_half":60},{"id":"b","name_half":60,"status":"asking"}]"#,
        );
        for (i, p) in o.planets.iter_mut().enumerate() {
            p.place = Place {
                x: i as f64 * 40. - 20.,
                y: 80.,
                depth: -1.,
                radius: 10.,
            };
        }
        o.fits[0].left = -65.;
        o.fits[0].right = 65.;
        o.place_labels();
        assert!((o.planets[0].node.top - o.planets[1].node.top - NAME_ROW).abs() < 1e-5);
        assert!(o.planets.iter().all(|p| !p.node.compact));
        assert!(o.bodies()[0][10] > 0.);
        o.fits[0].left = -14.;
        o.fits[0].right = 14.;
        o.place_labels();
        let mut layout = String::new();
        o.layout(&mut layout, 1., false, 0., 0.);
        assert!(layout.contains(r#""compact_index":1"#));
        o.hover = Some(0);
        o.place_labels();
        assert!(!o.planets[0].node.compact);
        o.neural = false;
        o.hover = None;
        o.place_labels();
        assert_eq!(o.bodies()[0][10], 0.);
    }

    #[test]
    fn full_roster_and_all_transients_fit() {
        let mut o = Orbit::new(vec![]);
        o.neural = true;
        let roster = (0..16)
            .map(|i| format!(r#"{{"id":"{i}","moons":[1,1,1,1,1,1]}}"#))
            .collect::<Vec<_>>()
            .join(",");
        let mut o = replace(&o, &format!("[{roster}]"));
        let grains = o.grains(&[[0.; 16]; 640]);
        assert_eq!(grains.len(), 4736);
        assert_eq!(grains.len() + 480 + 45 * 72, 8456);
        assert!(8456 <= crate::presence::MAX_GRAINS);
    }
}
