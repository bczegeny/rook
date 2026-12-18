use crate::{DT, Timeline};
use crate::{card, diagram::Diagram, genesis, sketch, thinking, voice::Voice};
use std::collections::HashMap;

pub const MAX_GRAINS: usize = 16384;
type Point = [f32; 4];
pub fn voiced(n: &str) -> bool {
    matches!(n, "sphere" | "helix" | "ear")
}

pub struct Presence {
    pub(crate) pack: crate::pack::Pack,
    pub(crate) extra: f32,
    pub(crate) form_y: f32,
    pub(crate) held_y: f32,
    pub name: &'static str,
    since: u64,
    old: (&'static str, u64),
    thinking: Option<u64>,
    upgrades: Option<u64>,
    turns: HashMap<&'static str, usize>,
    start: Option<Vec<Point>>,
    voice: Voice,
    flow: crate::neural::Flow,
    pub diagram: Diagram,
    pub light: bool,
    pub gates: [f32; 640],
    pub goals: Vec<Point>,
    pub held: Vec<Point>,
    pub strands: Vec<[f32; 6]>,
    pub style: Point,
    pub mode: Point,
    pub motion: Point,
    pub spring: Point,
    pub kick: Point,
    pub close: Option<u64>,
    pub card: [f32; 2],
    pub count: usize,
    loose: f32,
    kick_index: usize,
    dim: f32,
    quiet: bool,
    glare: f32,
    cohesion: f32,
    pace: f32,
    fast: bool,
}

impl Presence {
    pub fn new(style: Point) -> Self {
        // Decode the shared seeds before the first frame deadline.
        let mut warm = [[0.; 4]; 640];
        thinking::targets(Default::default(), "rook", 0., 0., &mut warm);
        sketch::targets(
            None,
            "read7_a",
            0.,
            0.,
            None,
            &mut [0.; 640],
            &mut warm,
        );
        genesis::targets(0., 0., &mut warm);
        card::targets(0., 0., -1., 384., 192., 0, 0., &mut warm);
        Self {
            pack: crate::pack::Pack::new(crate::json::Json::Null).unwrap(),
            extra: 0.,
            form_y: 0.,
            held_y: 0.,
            name: "loop",
            since: 0,
            old: ("loop", 0),
            thinking: None,
            upgrades: None,
            turns: HashMap::new(),
            start: None,
            voice: Voice::new(),
            flow: Default::default(),
            diagram: Diagram::new(),
            light: false,
            gates: [0.; 640],
            goals: vec![[0.; 4]; MAX_GRAINS],
            held: vec![[0.; 4]; MAX_GRAINS],
            strands: Vec::new(),
            style,
            mode: [0.; 4],
            motion: [0.; 4],
            spring: [0.; 4],
            kick: [-1.; 4],
            close: None,
            card: [384., 192.],
            count: 640,
            loose: 0.,
            kick_index: 0,
            dim: 1.,
            quiet: false,
            glare: 0.,
            cohesion: 1.,
            pace: 1.,
            fast: false,
        }
    }
    pub fn age(&self, tick: u64) -> f32 {
        tick.saturating_sub(self.since) as f32 * DT
    }
    // A launch can precede its thread ID. Emit one wave per gather, even for a batch.
    pub fn wave(&self, tick: u64) -> Option<f32> {
        if self.pack.neural() {
            let fire = self.age(tick) - genesis::BOOM_FIRE;
            return (self.name == "send_genesis" && (0.0..0.96).contains(&fire)).then_some(fire);
        }
        let age = (self.age(tick) - 0.64) * 1.16;
        (self.name == "send_genesis" && (0.0..0.40).contains(&age)).then_some(age)
    }
    pub fn wide(&self) -> bool {
        matches!(self.name, "frame" | "render")
            || matches!(self.old.0, "frame" | "render") && self.motion[0] < 1.2
    }
    pub fn active(&self) -> bool {
        self.name != "loop" || self.since > 0 && self.motion[0] < 1.2
    }
    fn delay(&self) -> f32 {
        if self.fast { 0.35 } else { 1. }
    }
    fn change(&mut self, name: &'static str, tick: u64) {
        if self.name == name {
            if matches!(
                name,
                "send_turbine" | "send_array" | "breath" | "render"
            ) {
                self.since = tick;
                self.close = None;
            }
            return;
        }
        if self.name == "breath"
            && name == "send_genesis"
            && self.age(tick) < genesis::SEND_FIRE
        {
            let elapsed = genesis::gather_time(self.age(tick));
            self.since = tick - (elapsed / DT).round() as u64;
            self.name = name;
            return;
        }
        if self.since == 0 || self.age(tick) >= 0.31 * self.delay() {
            self.old = (self.name, self.since);
            self.held_y = self.form_y;
        }
        self.start = (!self.pack.neural()
            && sketch::NAMES.contains(&name)
            && !voiced(self.old.0)
            && !matches!(
                self.old.0,
                "loop" | "cloud" | "frame" | "render" | "send_genesis" | "breath"
            ))
        .then(|| self.goals[..640].to_vec());
        self.fast = self.name == "frame" || name == "frame";
        self.pace = if name == "frame" {
            2.4
        } else if self.fast {
            2.
        } else {
            1.
        };
        self.close = None;
        self.name = name;
        self.since = tick;
    }

    fn activity(&mut self, key: &str, tick: u64) {
        let Some((_, names)) = include_str!("../activities.txt")
            .lines()
            .filter_map(|line| line.split_once(' '))
            .find(|(a, _)| *a == key)
        else {
            self.thinking = Some(tick);
            return;
        };
        if names.split_whitespace().any(|n| n == self.name) {
            return;
        }
        let turn = self.turns.entry(names).or_default();
        let name = names
            .split_whitespace()
            .nth(*turn % names.split_whitespace().count())
            .unwrap();
        *turn += 1;
        self.change(name, tick);
    }

    pub fn select(&mut self, command: &str, tick: u64) {
        self.thinking = None;
        self.upgrades = None;
        self.quiet = command == "quiet";
        if let Some(key) = command.strip_prefix("activity ") {
            self.upgrades = (key == "find_upgrades").then_some(tick);
            self.activity(key, tick);
            return;
        }
        if let Some(name) = form_name(command) {
            if command == "thinking" {
                self.thinking = Some(tick);
            }
            self.change(name, tick);
        }
    }

    pub fn update(&mut self, t: &Timeline) {
        let tick = t.tick;
        let now = 6. + tick as f32 * DT;
        if let Some(at) = self.thinking {
            if let Some(name) = form_name(self.pack.thinking(tick.saturating_sub(at))) {
                self.change(name, tick)
            }
        }
        if let Some(at) = self.upgrades {
            self.activity(
                if tick.saturating_sub(at) / 132 % 2 == 0 {
                    "find_upgrades"
                } else {
                    "find_price"
                },
                tick,
            )
        }
        if self.name == "sink" && self.age(tick) >= 5.
            || self.pack.neural()
                && self.name == "send_genesis"
                && self.age(tick) >= genesis::SEND_END
        {
            self.change("loop", tick)
        }
        let age = self.age(tick);
        let name = self.name;
        let neural = self.pack.neural();
        let still = neural && t.orbit.reduced;

        let boom = name == "send_genesis";
        let home = name == "loop" || boom;
        let error = name == "sink";
        let glide = |x: &mut f32, goal: f32, tau: f32| *x += (goal - *x) * (1. - (-DT / tau).exp());
        let level = t.raw_level().unwrap_or(0.);
        if !still {
            if t.raw_level().is_some() {
                self.voice.step(now, level, name == "sphere")
            } else {
                self.voice.step_without_level(now, name == "sphere")
            }
        }
        let level = self.voice.level();
        let intensity = if home {
            0.85
        } else if error {
            0.45
        } else if name == "sphere" {
            0.9 + 0.3 * self.voice.intensity()
        } else if voiced(name) {
            0.8 + 0.4 * level
        } else {
            0.9
        };
        let share = if home || voiced(name) || matches!(name, "rows" | "question" | "sink") {
            0.035
        } else if thinking::THINK.contains(&name) {
            0.06
        } else {
            0.09
        };
        glide(
            &mut self.extra,
            if home { 0. } else { 1. },
            if home { 0.35 } else { 0.15 },
        );
        glide(&mut self.style[0], intensity, 0.25);
        glide(&mut self.style[1], share, 0.8);
        glide(&mut self.mode[3], error as u8 as f32, 0.8);
        glide(&mut self.cohesion, if error { 0.4 } else { 1. }, 0.3);
        self.dim = (self.dim
            + if home && (boom || self.old.0 == "send_genesis" || age > 1.2 || self.since == 0) {
                DT / 2.
            } else {
                -DT / 0.6
            })
        .clamp(0., 1.);
        self.glare = if home {
            (self.glare + if self.quiet { DT } else { -DT / 1.5 }).clamp(0., 1.)
        } else {
            0.
        };
        if voiced(name) && age > 0.9 {
            glide(
                &mut self.pace,
                if name == "sphere" { 1.5 } else { 2.2 },
                0.2,
            )
        }
        if neural {
            self.strands.clear();
            if still {
                self.style[0] = intensity;
                self.style[1] = share;
                self.mode[3] = error as u8 as f32;
            }
            self.mode[0] = self.light as u8 as f32;
            self.mode[1] = (name != "loop") as u8 as f32;
            self.mode[2] = 0.;
            self.motion = [age, 0., 0., 1.];
            self.count = crate::neural::COUNT;
            if matches!(name, "render" | "frame") {
                self.flow = Default::default();
                if name == "render" {
                    let n = self.diagram.targets(age, &mut self.goals);
                    self.goals[n..n.max(self.count)].fill([0.; 4]);
                    self.count = n.max(self.count);
                } else {
                    let close = self
                        .close
                        .map_or(-1., |at| tick.saturating_sub(at) as f32 * DT);
                    card::targets(
                        now,
                        age,
                        close,
                        self.card[0],
                        self.card[1],
                        0,
                        level,
                        &mut self.goals[..640],
                    );
                    self.goals[640..self.count].fill([0.; 4]);
                }
            } else {
                self.flow.koi = self.pack.koi();
                // Koi Pond's thinking koi swims away and comes back across turns, so it keeps the age of the think.
                let age = self
                    .thinking
                    .filter(|_| name == "rook" && self.flow.koi)
                    .map_or(age, |at| tick.saturating_sub(at) as f32 * DT);
                self.flow.update(
                    name,
                    if still { 6. } else { now },
                    if still { 3. } else { age },
                    &self.voice,
                    &mut self.goals[..self.count],
                    &mut self.held[..self.count],
                    still,
                );
            }
            return;
        }
        let delay = if boom { 0.30 } else { self.delay() };
        let fly = if boom && self.old.0 != "loop" {
            0.16
        } else if home || voiced(name) {
            0.
        } else {
            0.35 * self.delay()
        };
        let loosen = if self.since == 0 || boom {
            0.
        } else if self.fast {
            1.
        } else {
            0.08
        };
        self.mode[0] = self.light as u8 as f32;
        self.mode[1] = if boom { 2. } else { (!home) as u8 as f32 };
        self.mode[2] = if age >= 0.31 * delay + fly || self.since == 0 {
            0.
        } else if self.old.0 == "loop" {
            1.
        } else {
            2.
        };
        self.motion = [
            if self.since == 0 { 10. } else { age },
            delay,
            fly,
            self.pace,
        ];
        self.spring = [
            self.cohesion,
            (30. + 580. * loosen * (-(age + DT) / 0.26).exp()) * self.pace * self.pace,
            self.dim,
            self.glare,
        ];
        self.kick = [-1.; 4];
        if !home && age >= 0.3 * self.delay() + fly + 0.45 {
            self.loose += 16. * DT;
            if self.loose >= 1. {
                self.loose -= 1.;
                let kicks = include_bytes!("../kicks.bin");
                let k = self.kick_index * 16;
                self.kick = bytemuck::pod_read_unaligned(&kicks[k..k + 16]);
                self.kick_index = (self.kick_index + 1) % (kicks.len() / 16);
            }
        }
        let close = self
            .close
            .map_or(-1., |at| tick.saturating_sub(at) as f32 * DT);
        let evaluate = |n: &str, age: f32, gates: &mut [f32], out: &mut [Point]| {
            if n == "render" {
                return self.diagram.targets(age, out);
            }
            let out = &mut out[..640];
            let form = self.pack.form(n);
            match n {
                "loop" => (),
                "frame" => {
                    card::targets(now, age, close, self.card[0], self.card[1], 0, level, out)
                }
                "send_genesis" => genesis::targets(now, age, out),
                "send_turbine" | "send_array" => genesis::device(
                    n == "send_turbine",
                    now,
                    age,
                    form.persp.unwrap_or(320.),
                    out,
                ),
                "breath" => genesis::breath_targets(now, age, out),
                n if voiced(n) => {
                    self.voice.targets(form, n, now, out);
                    if self.light && n == "sphere" {
                        for p in out.iter_mut() {
                            p[2] *= 0.7
                        }
                    }
                }
                n => {
                    if !thinking::targets(form, n, now, age, out) {
                        let from = if n == name {
                            self.start.as_deref()
                        } else {
                            None
                        };
                        assert!(
                            sketch::targets(form.persp, n, now, age, from, gates, out),
                            "Missing evaluator for {n}"
                        );
                    }
                }
            }
            640
        };
        self.gates.fill(0.);
        self.count = evaluate(name, age, &mut self.gates, &mut self.goals);
        if self.mode[2] == 2. && age < 0.31 * self.motion[1] {
            evaluate(
                self.old.0,
                tick.saturating_sub(self.old.1) as f32 * DT,
                &mut [0.; 640],
                &mut self.held,
            );
        }
        self.strands.clear();
        if name == "helix" || self.old.0 == "helix" && age < 1.0 {
            if name != "helix" && self.mode[2] == 0. {
                self.voice.targets(
                    self.pack.form("helix"),
                    "helix",
                    now,
                    &mut self.held[..640],
                );
            }
            self.strands = self.voice.strands(self.pack.form("helix"), now, 1.);
        }
    }
}

pub(crate) fn form_name(command: &str) -> Option<&'static str> {
    Some(match command {
        "listening" | "helix" => "helix",
        "orb" | "ear" => "ear",
        "transcribing" | "rows" => "rows",
        "speaking" | "sphere" => "sphere",
        "permission" | "question" => "question",
        "error" | "sink" => "sink",
        "diagram" | "render" => "render",
        "frame" => "frame",
        "rest" | "loop" | "quiet" | "ready" | "result" => "loop",
        "genesis" | "send_genesis" => "send_genesis",
        "breath" => "breath",
        "thinking" => thinking::THINK[0],
        "send_turbine" => "send_turbine",
        "send_array" => "send_array",
        "waiting" => "question",
        "card" => "frame",
        other => *sketch::NAMES
            .iter()
            .chain(thinking::FORMS)
            .find(|&&n| n == other)?,
    })
}
