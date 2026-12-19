//! Complete Koi Pond particle theme orchestrator (locked visual redesign + continuous transitions).
//! Runs strictly within MAX_GRAINS (16,384) and keeps Devs 100% untouched.

pub mod agents;
pub mod common;
pub mod handoff;
pub mod idle;
pub mod listen;
pub mod raindrops;
pub mod speaking;
pub mod thinking;
pub mod waiting_error;

use std::collections::VecDeque;

use agents::{AgentPlacement, AgentPond, AgentSpec, PondBounds};
use common::*;
use handoff::{HandoffFlight, HandoffKind};
use idle::IdleState;
use listen::{CurrentState, ListenState, is_l1_body_slot};
use raindrops::RaindropsState;
use speaking::SpeakingState;
use thinking::{KOI as TWINS_KOI, ThinkingState, twins_lead_slots};
use waiting_error::WaitingErrorState;

use crate::presence::MAX_GRAINS;

const MAX_TRANSIENT_FLIGHTS: usize = 3;
const BASE_TRANSITION_TICKS: u32 = 38;
const BASE_DISPERSE_TICKS: u32 = 48;
const MAX_TRANSITION_TICKS: u32 = 66;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum HeroMode {
    Idle,
    Listening,
    Transcribing,
    ListenDive,
    ActiveCurrent,
    CurrentSpinExit,
    Speaking,
    Result,
    Thinking(usize),
    DualSpinExit,
    Waiting,
    Error,
    Handoff,
    Passthrough,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum MorphKind {
    RestToListen,
    ListenToRest,
    Split,
    Bloom,
    Unfurl,
    Disperse,
}

#[derive(Clone, Copy, Default, Debug)]
struct Residual {
    dx: f64,
    dy: f64,
    dvx: f64,
    dvy: f64,
}

fn mode_for_form(name: &str) -> HeroMode {
    match name {
        "loop" => HeroMode::Idle,
        "helix" | "ear" => HeroMode::Listening,
        "rows" => HeroMode::Transcribing,
        "sphere" => HeroMode::Speaking,
        "cloud" => HeroMode::Result,
        "question" => HeroMode::Waiting,
        "sink" => HeroMode::Error,
        "send_genesis" | "breath" | "send_turbine" | "send_array" => HeroMode::Handoff,
        "frame" | "render" => HeroMode::Passthrough,
        "rook" => HeroMode::Thinking(0),
        "lattice" => HeroMode::Thinking(1),
        "astrolabe" => HeroMode::Thinking(2),
        // Active work, search, find, open, write, timer, and tool activities swim in L3 Banked Pond Current.
        _ => HeroMode::ActiveCurrent,
    }
}

fn boxed_states() -> Box<[KoiState; COUNT]> {
    vec![KoiState::default(); COUNT]
        .into_boxed_slice()
        .try_into()
        .unwrap()
}

fn boxed_residuals() -> Box<[Residual; COUNT]> {
    vec![Residual::default(); COUNT]
        .into_boxed_slice()
        .try_into()
        .unwrap()
}

fn identity_perm() -> Box<[usize; COUNT]> {
    let v: Vec<usize> = (0..COUNT).collect();
    v.into_boxed_slice().try_into().unwrap()
}

/// Match outgoing rendered slots to incoming pose indices by polar bearing and (radius + 3*z)
/// within sectors of 40 grains, matching transitions.cpp:match() so adjacent scales stay together.
fn match_sector(
    outgoing: &[KoiState; COUNT],
    from_perm: &[usize; COUNT],
    incoming: &[KoiState; COUNT],
) -> [usize; COUNT] {
    let mut src: [usize; COUNT] = std::array::from_fn(|i| i);
    let mut dst: [usize; COUNT] = std::array::from_fn(|i| i);

    let order_src = |idx: &mut [usize]| {
        idx.sort_by(|&a, &b| {
            let sa = outgoing[from_perm[a]];
            let sb = outgoing[from_perm[b]];
            sa.y.atan2(sa.x).total_cmp(&sb.y.atan2(sb.x))
        });
        for chunk in idx.chunks_mut(40) {
            chunk.sort_by(|&a, &b| {
                let sa = outgoing[from_perm[a]];
                let sb = outgoing[from_perm[b]];
                (sa.x.hypot(sa.y) + 3.0 * sa.z).total_cmp(&(sb.x.hypot(sb.y) + 3.0 * sb.z))
            });
        }
    };
    let order_dst = |idx: &mut [usize]| {
        idx.sort_by(|&a, &b| {
            let sa = incoming[a];
            let sb = incoming[b];
            sa.y.atan2(sa.x).total_cmp(&sb.y.atan2(sb.x))
        });
        for chunk in idx.chunks_mut(40) {
            chunk.sort_by(|&a, &b| {
                let sa = incoming[a];
                let sb = incoming[b];
                (sa.x.hypot(sa.y) + 3.0 * sa.z).total_cmp(&(sb.x.hypot(sb.y) + 3.0 * sb.z))
            });
        }
    };

    order_src(&mut src);
    order_dst(&mut dst);

    let mut out = [0usize; COUNT];
    for k in 0..COUNT {
        out[src[k]] = dst[k];
    }
    out
}

/// Split correspondence from Idle/Listening into Dual Koi Current:
/// keep the 792 lead-koi grains anatomically attached and sector-match the remaining 1,000 wake/partner grains.
fn match_split(
    outgoing: &[KoiState; COUNT],
    from_perm: &[usize; COUNT],
    incoming: &[KoiState; COUNT],
) -> [usize; COUNT] {
    let lead = twins_lead_slots();
    // Map base_sculpture index -> twins lead index (0..TWINS_KOI) if part of lead koi.
    let mut base_to_lead = [usize::MAX; COUNT];
    for (twins_idx, &base_idx) in lead[..TWINS_KOI].iter().enumerate() {
        base_to_lead[base_idx] = twins_idx;
    }

    let mut out = [0usize; COUNT];
    let mut rem_src = Vec::with_capacity(COUNT - TWINS_KOI);
    for slot in 0..COUNT {
        let base_idx = from_perm[slot];
        let mapped = base_to_lead[base_idx];
        if mapped < TWINS_KOI {
            out[slot] = mapped;
        } else {
            rem_src.push(slot);
        }
    }
    let mut rem_dst: Vec<usize> = (TWINS_KOI..COUNT).collect();

    rem_src.sort_by(|&a, &b| {
        let sa = outgoing[from_perm[a]];
        let sb = outgoing[from_perm[b]];
        sa.y.atan2(sa.x).total_cmp(&sb.y.atan2(sb.x))
    });
    for chunk in rem_src.chunks_mut(40) {
        chunk.sort_by(|&a, &b| {
            let sa = outgoing[from_perm[a]];
            let sb = outgoing[from_perm[b]];
            (sa.x.hypot(sa.y) + 3.0 * sa.z).total_cmp(&(sb.x.hypot(sb.y) + 3.0 * sb.z))
        });
    }
    rem_dst.sort_by(|&a, &b| {
        let sa = incoming[a];
        let sb = incoming[b];
        sa.y.atan2(sa.x).total_cmp(&sb.y.atan2(sb.x))
    });
    for chunk in rem_dst.chunks_mut(40) {
        chunk.sort_by(|&a, &b| {
            let sa = incoming[a];
            let sb = incoming[b];
            (sa.x.hypot(sa.y) + 3.0 * sa.z).total_cmp(&(sb.x.hypot(sb.y) + 3.0 * sb.z))
        });
    }
    for (slot, dst) in rem_src.into_iter().zip(rem_dst) {
        out[slot] = dst;
    }
    out
}

pub struct KoiPond {
    mode: HeroMode,
    outgoing_mode: Option<HeroMode>,
    morph_kind: MorphKind,
    idle: IdleState,
    listen: ListenState,
    current: CurrentState,
    speaking: SpeakingState,
    raindrops: RaindropsState,
    thinking: ThinkingState,
    waiting: WaitingErrorState,
    error: WaitingErrorState,
    pub agents: AgentPond,
    hero_flight: Option<HandoffFlight>,
    transient_flights: Vec<HandoffFlight>,
    queued_flights: VecDeque<HandoffFlight>,
    pending_births: Vec<String>,
    handoff_form_triggered: bool,
    hero: Box<[KoiState; COUNT]>,
    from_pose: Box<[KoiState; COUNT]>,
    target_pose: Box<[KoiState; COUNT]>,
    idle_base: Box<[KoiState; COUNT]>,
    listen_pose: Box<[KoiState; COUNT]>,
    current_pose: Box<[KoiState; COUNT]>,
    speaking_pose: Box<[KoiState; COUNT]>,
    handoff_peel_base: Box<[KoiState; COUNT]>,
    world_hero: Box<[KoiState; COUNT]>,
    scratch_pose: Box<[KoiState; COUNT]>,
    from_perm: Box<[usize; COUNT]>,
    to_perm: Box<[usize; COUNT]>,
    residual: Box<[Residual; COUNT]>,
    residual_active: bool,
    residual_age: f64,
    hero_was_world: bool,
    agent_scratch: Vec<KoiState>,
    transient_scratch: Vec<KoiState>,
    gpu_rows: Vec<[f32; 12]>,
    trans_ticks: u32,
    trans_len: u32,
    anchor_y: f32,
    anchor_inited: bool,
    err_strength: f32,
    carry_offset: [f32; 2],
    last_bounds: Option<PondBounds>,
    last_placements: Vec<AgentPlacement>,
}

impl KoiPond {
    pub fn new() -> Self {
        let mut hero = boxed_states();
        let mut idle = IdleState::new();
        idle.step(false, false, &mut hero);
        let mut idle_base = boxed_states();
        idle_base.copy_from_slice(hero.as_slice());
        let mut from_pose = boxed_states();
        from_pose.copy_from_slice(hero.as_slice());
        let mut target_pose = boxed_states();
        target_pose.copy_from_slice(hero.as_slice());
        let mut handoff_peel_base = boxed_states();
        handoff_peel_base.copy_from_slice(hero.as_slice());
        Self {
            mode: HeroMode::Idle,
            outgoing_mode: None,
            morph_kind: MorphKind::Disperse,
            idle,
            listen: ListenState::new(),
            current: CurrentState::new(),
            speaking: SpeakingState::new(),
            raindrops: RaindropsState::new(),
            thinking: ThinkingState::new(),
            waiting: WaitingErrorState::new(),
            error: WaitingErrorState::new(),
            agents: AgentPond::new(),
            hero_flight: None,
            transient_flights: Vec::new(),
            queued_flights: VecDeque::new(),
            pending_births: Vec::new(),
            handoff_form_triggered: false,
            from_pose,
            target_pose,
            idle_base,
            listen_pose: boxed_states(),
            current_pose: boxed_states(),
            speaking_pose: boxed_states(),
            handoff_peel_base,
            world_hero: boxed_states(),
            scratch_pose: boxed_states(),
            from_perm: identity_perm(),
            to_perm: identity_perm(),
            residual: boxed_residuals(),
            residual_active: false,
            residual_age: 0.0,
            hero_was_world: false,
            hero,
            agent_scratch: Vec::with_capacity(2048),
            transient_scratch: Vec::with_capacity(1024),
            gpu_rows: Vec::with_capacity(4096),
            trans_ticks: BASE_TRANSITION_TICKS,
            trans_len: BASE_TRANSITION_TICKS,
            anchor_y: 0.0,
            anchor_inited: false,
            err_strength: 0.0,
            carry_offset: [0.0; 2],
            last_bounds: None,
            last_placements: Vec::new(),
        }
    }

    pub fn sync_roster(&mut self, specs: &[AgentSpec], bounds: PondBounds) {
        self.agents.sync_roster(specs, &bounds);
        self.last_bounds = Some(bounds);
        self.pending_births
            .retain(|id| specs.iter().any(|s| &s.id == id));
    }

    fn push_transient(&mut self, flight: HandoffFlight) {
        if self.transient_flights.len() < MAX_TRANSIENT_FLIGHTS {
            self.transient_flights.push(flight);
        } else if self.queued_flights.len() < 12 {
            // Queue excess flights instead of evicting an active launch's wave prematurely.
            self.queued_flights.push_back(flight);
        }
    }

    fn bind_unbound_launch(&mut self, id: &str, pos: V) -> bool {
        if let Some(flight) = &mut self.hero_flight {
            if flight.kind() == HandoffKind::Launch && flight.target_id().is_none() {
                let impacted = flight.bind_target(id.to_owned(), pos);
                if impacted {
                    self.pending_births.retain(|b| b != id);
                    self.agents
                        .trigger_birth(id, flight.target_pos(), flight.impact_dir());
                } else if !self.pending_births.iter().any(|b| b == id) {
                    self.pending_births.push(id.to_owned());
                }
                return true;
            }
        }
        for flight in &mut self.transient_flights {
            if flight.kind() == HandoffKind::Launch && flight.target_id().is_none() {
                let impacted = flight.bind_target(id.to_owned(), pos);
                if impacted {
                    self.pending_births.retain(|b| b != id);
                    self.agents
                        .trigger_birth(id, flight.target_pos(), flight.impact_dir());
                } else if !self.pending_births.iter().any(|b| b == id) {
                    self.pending_births.push(id.to_owned());
                }
                return true;
            }
        }
        for flight in &mut self.queued_flights {
            if flight.kind() == HandoffKind::Launch && flight.target_id().is_none() {
                flight.bind_target(id.to_owned(), pos);
                if !self.pending_births.iter().any(|b| b == id) {
                    self.pending_births.push(id.to_owned());
                }
                return true;
            }
        }
        false
    }

    pub fn trigger_launch(&mut self, id: String, bounds: PondBounds) {
        self.handoff_form_triggered = true;
        // Never hide or re-birth an agent koi that is already visibly swimming in the pond.
        if self.agents.is_established(&id) {
            self.trigger_send(id, bounds);
            return;
        }
        let pos = self.agents.preview_birth_pos(&id, &bounds);
        // If a generic launch flight started moments before its thread ID arrived, bind it in place
        // without resetting its spin or trajectory.
        if self.bind_unbound_launch(&id, pos) {
            return;
        }
        let hero_y = if self.anchor_inited {
            f64::from(self.anchor_y)
        } else {
            bounds.hero_y
        };
        let hero_busy = !matches!(self.mode, HeroMode::Idle | HeroMode::Handoff)
            || self.hero_flight.is_some();
        let flight = HandoffFlight::new(HandoffKind::Launch, Some(id.clone()), pos, hero_y);
        if hero_busy {
            self.push_transient(flight);
        } else {
            self.hero_flight = Some(flight);
        }
        if !self.pending_births.contains(&id) {
            self.pending_births.push(id);
        }
    }

    pub fn trigger_send(&mut self, id: String, bounds: PondBounds) {
        self.handoff_form_triggered = true;
        let pos = self
            .agents
            .target_state(&id)
            .map(|(p, _)| p)
            .unwrap_or_else(|| self.agents.preview_birth_pos(&id, &bounds));
        let hero_y = if self.anchor_inited {
            f64::from(self.anchor_y)
        } else {
            bounds.hero_y
        };
        let hero_busy = !matches!(self.mode, HeroMode::Idle | HeroMode::Handoff)
            || self.hero_flight.is_some();
        let flight = HandoffFlight::new(HandoffKind::Send, Some(id), pos, hero_y);
        if hero_busy {
            self.push_transient(flight);
        } else {
            self.hero_flight = Some(flight);
        }
    }

    /// Fire an inbound golden update stone/pulse from an active agent koi back to Rook without
    /// disturbing or removing the agent koi from its lane.
    pub fn trigger_report(&mut self, id: String, bounds: PondBounds) {
        let Some((pos, _)) = self.agents.target_state(&id) else {
            return;
        };
        let hero_y = if self.anchor_inited {
            f64::from(self.anchor_y)
        } else {
            bounds.hero_y
        };
        // Avoid stacking duplicate inbound reports for the same thread on consecutive ticks.
        let dup = self
            .transient_flights
            .iter()
            .any(|f| f.kind() == HandoffKind::Report && f.target_id() == Some(id.as_str()));
        if dup {
            return;
        }
        self.agents.trigger_receive(&id);
        let flight = HandoffFlight::new(HandoffKind::Report, Some(id), pos, hero_y);
        self.push_transient(flight);
    }

    pub fn trigger_complete(&mut self, id: &str) {
        self.agents.trigger_return(id);
    }

    pub fn error_strength(&self) -> f32 {
        self.err_strength
    }

    pub fn has_flight(&self) -> bool {
        self.hero_flight.is_some()
            || !self.transient_flights.is_empty()
            || !self.queued_flights.is_empty()
    }

    pub fn last_count(&self) -> u32 {
        (self.gpu_rows.len().max(COUNT)) as u32
    }

    pub fn hit(&self, x: f32, y: f32) -> Option<usize> {
        self.agents
            .hit(f64::from(x), f64::from(y), &self.pending_births)
    }

    pub fn placements(&self) -> &[AgentPlacement] {
        &self.last_placements
    }

    pub fn layout(
        &self,
        out: &mut String,
        open: f32,
        offset: f32,
        hover_id: Option<&str>,
    ) {
        use std::fmt::Write;
        let Some(bounds) = self.last_bounds else {
            return;
        };
        let placements = self
            .agents
            .placements(&bounds, f64::from(open), f64::from(offset), hover_id);
        let mut comma = "";
        for p in &placements {
            if self.pending_births.contains(&p.id) {
                continue;
            }
            write!(
                out,
                r#"{comma}{{"id":{},"index":{},"x":{:.4},"y":{:.4},"depth":{:.4},"radius":{:.4},"label_left":{:.4},"label_right":{:.4},"label_top":{:.4},"label_alpha":{:.4},"behind":{},"moons":{}}}"#,
                crate::json::quote(&p.id),
                p.index,
                p.x,
                p.y,
                p.depth,
                p.radius,
                p.label_left,
                p.label_right,
                p.label_top,
                p.label_alpha,
                p.behind,
                p.moons,
            )
            .unwrap();
            comma = ",";
        }
    }

    /// Step a single non-handoff HeroMode simulation into `dst` without disturbing other modes.
    /// Returns `(target_err, dive_done)`.
    #[allow(clippy::too_many_arguments)]
    fn step_mode(
        &mut self,
        mode: HeroMode,
        quiet: bool,
        reduced_motion: bool,
        raw_level: Option<f32>,
        mic_level: f32,
        passthrough_goals: &[[f32; 4]],
        dst: &mut [KoiState; COUNT],
    ) -> (f32, bool) {
        match mode {
            HeroMode::Idle => {
                self.idle.step(quiet, reduced_motion, &mut self.idle_base);
                dst.copy_from_slice(self.idle_base.as_slice());
                (0.0, false)
            }
            HeroMode::Listening => {
                self.listen.step(
                    false,
                    f64::from(mic_level),
                    reduced_motion,
                    &mut self.listen_pose,
                );
                dst.copy_from_slice(self.listen_pose.as_slice());
                (0.0, false)
            }
            HeroMode::Transcribing => {
                self.listen.step(
                    true,
                    f64::from(mic_level),
                    reduced_motion,
                    &mut self.listen_pose,
                );
                dst.copy_from_slice(self.listen_pose.as_slice());
                (0.0, false)
            }
            HeroMode::ListenDive => {
                let done = self.listen.step_dive(reduced_motion, &mut self.listen_pose);
                dst.copy_from_slice(self.listen_pose.as_slice());
                (0.0, done)
            }
            HeroMode::ActiveCurrent => {
                self.current.step(reduced_motion, &mut self.current_pose);
                dst.copy_from_slice(self.current_pose.as_slice());
                (0.0, false)
            }
            HeroMode::CurrentSpinExit => {
                let done = self.current.step_exit(reduced_motion, dst);
                (0.0, done)
            }
            HeroMode::Speaking => {
                self.speaking
                    .step(raw_level.map(f64::from), reduced_motion, &mut self.speaking_pose);
                dst.copy_from_slice(self.speaking_pose.as_slice());
                (0.0, false)
            }
            HeroMode::Result => {
                self.raindrops.step(reduced_motion, dst);
                (0.0, false)
            }
            HeroMode::Thinking(icon) => {
                self.thinking.step(icon, reduced_motion, dst);
                (0.0, false)
            }
            HeroMode::DualSpinExit => {
                let done = self.thinking.step_dual_exit(reduced_motion, dst);
                (0.0, done)
            }
            HeroMode::Waiting => {
                self.waiting.step_waiting(reduced_motion, dst);
                (0.0, false)
            }
            HeroMode::Error => {
                let err = self.error.step_error(reduced_motion, dst);
                (err, false)
            }
            HeroMode::Passthrough => {
                for (i, out) in dst.iter_mut().enumerate() {
                    if let Some(&[gx, gy, gd, gz]) = passthrough_goals.get(i) {
                        *out = KoiState::simple(
                            f64::from(gx),
                            f64::from(gy),
                            0.0,
                            0.0,
                            f64::from(gd),
                            f64::from(gz),
                            (i % 3) as u8,
                        );
                    } else {
                        *out = KoiState::simple(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1);
                    }
                }
                (0.0, false)
            }
            HeroMode::Handoff => (0.0, false),
        }
    }

    fn classify_morph(from: HeroMode, to: HeroMode) -> MorphKind {
        match (from, to) {
            // Finished custom exit animations always spawn the incoming icon out of particles
            // (matching the ListenDive -> vanish -> particle-spawned Dual Koi grammar).
            (HeroMode::DualSpinExit | HeroMode::CurrentSpinExit, _) => MorphKind::Disperse,
            (HeroMode::ListenDive, HeroMode::Idle) => MorphKind::ListenToRest,
            (HeroMode::ListenDive, _) => MorphKind::Disperse,
            // Explicit paired custom choreographies:
            (HeroMode::Idle, HeroMode::Listening | HeroMode::Transcribing) => MorphKind::RestToListen,
            (HeroMode::Listening | HeroMode::Transcribing, HeroMode::Idle) => MorphKind::ListenToRest,
            (HeroMode::Idle, HeroMode::Thinking(0)) => MorphKind::Split,
            (_, HeroMode::Speaking) => MorphKind::Bloom,
            (HeroMode::Speaking, HeroMode::Idle) => MorphKind::Unfurl,
            // Universal Devs-style particle dispersion and reformation default for every transition
            // without a custom choreography (including Speaking -> Listening interruption,
            // Lanterns -> Dual Koi, and post-exit particle spawns).
            _ => MorphKind::Disperse,
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn begin_transition(
        &mut self,
        from_mode: HeroMode,
        to_mode: HeroMode,
        quiet: bool,
        reduced_motion: bool,
        raw_level: Option<f32>,
        mic_level: f32,
        passthrough_goals: &[[f32; 4]],
    ) {
        if reduced_motion {
            self.outgoing_mode = None;
            self.trans_ticks = self.trans_len;
            self.residual_active = false;
            self.to_perm = identity_perm();
            self.from_perm = identity_perm();
            return;
        }

        // Convert world-space hero back to local coordinates if coming out of Handoff.
        if self.hero_was_world {
            let ay = f64::from(self.anchor_y);
            for r in self.hero.iter_mut() {
                r.y -= ay;
            }
            self.hero_was_world = false;
        }

        // Keep outgoing pose live (unless it was Handoff or a finished vanish exit like DualSpinExit
        // or CurrentSpinExit, which stays anchored at the vanished hero snapshot while the incoming
        // icon births from particles).
        let live_outgoing = if matches!(
            from_mode,
            HeroMode::Handoff | HeroMode::DualSpinExit | HeroMode::CurrentSpinExit
        ) {
            self.from_pose.copy_from_slice(self.hero.as_slice());
            self.from_perm = identity_perm();
            None
        } else {
            self.from_perm.copy_from_slice(self.to_perm.as_slice());
            let mut from_snap = std::mem::replace(&mut self.scratch_pose, boxed_states());
            self.step_mode(
                from_mode,
                quiet,
                false,
                raw_level,
                mic_level,
                passthrough_goals,
                &mut from_snap,
            );
            self.from_pose.copy_from_slice(from_snap.as_slice());
            self.scratch_pose = from_snap;
            Some(from_mode)
        };

        // Measure interruption residual between the currently displayed hero and the live outgoing pose
        // so mid-transition interruptions never pop (PARITY_AUDIT.md:154-156).
        let mut max_res = 0.0_f64;
        for i in 0..COUNT {
            let cur = self.hero[i];
            let src = self.from_pose[self.from_perm[i]];
            let dx = cur.x - src.x;
            let dy = cur.y - src.y;
            let cur_vx = if cur.stone_or_crest < 0.0 { 0.0 } else { cur.vx };
            let cur_vy = if cur.stone_or_crest < 0.0 { 0.0 } else { cur.vy };
            let src_vx = if src.stone_or_crest < 0.0 { 0.0 } else { src.vx };
            let src_vy = if src.stone_or_crest < 0.0 { 0.0 } else { src.vy };
            self.residual[i] = Residual {
                dx,
                dy,
                dvx: (cur_vx - src_vx).clamp(-240.0, 240.0),
                dvy: (cur_vy - src_vy).clamp(-240.0, 240.0),
            };
            max_res = max_res.max(dx.hypot(dy));
        }
        self.residual_active = max_res > 0.15;
        self.residual_age = 0.0;

        // Sample the live incoming pose once (continuing its own clock!) to build the one-time
        // correspondence permutation and size the transition duration.
        let mut to_snap = std::mem::replace(&mut self.scratch_pose, boxed_states());
        self.step_mode(
            to_mode,
            quiet,
            false,
            raw_level,
            mic_level,
            passthrough_goals,
            &mut to_snap,
        );
        self.target_pose.copy_from_slice(to_snap.as_slice());
        self.scratch_pose = to_snap;

        let kind = Self::classify_morph(from_mode, to_mode);
        let next_perm = match kind {
            MorphKind::RestToListen | MorphKind::ListenToRest => *self.from_perm,
            MorphKind::Split => match_split(&self.from_pose, &self.from_perm, &self.target_pose),
            MorphKind::Bloom | MorphKind::Unfurl | MorphKind::Disperse => {
                match_sector(&self.from_pose, &self.from_perm, &self.target_pose)
            }
        };
        self.to_perm.copy_from_slice(&next_perm);

        // Compute dynamic duration D based on matched travel distance so dispersion-reformation
        // and long moves always breathe smoothly.
        let mut max_dist = 0.0_f64;
        for i in 0..COUNT {
            let a = self.from_pose[self.from_perm[i]];
            let b = self.target_pose[self.to_perm[i]];
            if a.d > 0.02 || b.d > 0.02 {
                max_dist = max_dist.max((b.x - a.x).hypot(b.y - a.y));
            }
        }
        let base_ticks = if kind == MorphKind::Disperse {
            BASE_DISPERSE_TICKS
        } else {
            BASE_TRANSITION_TICKS
        };
        let extra = ((max_dist - 48.0).max(0.0) * 0.25).round() as u32;
        self.trans_len = (base_ticks + extra).min(MAX_TRANSITION_TICKS);
        self.trans_ticks = 0;
        self.morph_kind = kind;
        self.outgoing_mode = live_outgoing;
    }

    #[allow(clippy::too_many_arguments)]
    pub fn step(
        &mut self,
        form_name: &str,
        quiet: bool,
        reduced_motion: bool,
        raw_level: Option<f32>,
        mic_level: f32,
        rest_y: f32,
        form_y: f32,
        carry: [f32; 4],
        tether: [f32; 2],
        passthrough_goals: &[[f32; 4]],
        bounds: PondBounds,
        show_agents: bool,
        open: f32,
        closing: bool,
        hover_id: Option<&str>,
        family_colors: bool,
    ) -> &[[f32; 12]] {
        self.last_bounds = Some(bounds);
        let requested = mode_for_form(form_name);
        if requested != HeroMode::Handoff {
            self.handoff_form_triggered = false;
        }

        // Promote queued transient flights whenever a slot clears.
        while self.transient_flights.len() < MAX_TRANSIENT_FLIGHTS {
            let Some(next) = self.queued_flights.pop_front() else {
                break;
            };
            self.transient_flights.push(next);
        }

        // If a hero handoff flight is running and Rook has moved to an active non-idle state
        // (such as Speaking Lotus or Thinking), transfer the in-flight skipping stone to a transient
        // flight so it finishes skimming and birthing/impacting while Rook's hero smoothly morphs.
        if self.hero_flight.is_some()
            && !matches!(requested, HeroMode::Idle | HeroMode::Handoff)
        {
            if let Some(flight) = self.hero_flight.take() {
                self.push_transient(flight);
            }
        }

        // Start a generic hero launch flight only once on explicit send_genesis.
        if form_name == "send_genesis"
            && self.hero_flight.is_none()
            && self.transient_flights.is_empty()
            && self.queued_flights.is_empty()
            && !self.handoff_form_triggered
        {
            let default_target = V::new(
                (bounds.left + bounds.center_x) * 0.55,
                bounds.hero_y + 18.0,
                0.0,
            );
            let origin_y = if self.anchor_inited {
                f64::from(self.anchor_y)
            } else {
                f64::from(rest_y)
            };
            self.hero_flight = Some(HandoffFlight::new(
                HandoffKind::Launch,
                None,
                default_target,
                origin_y,
            ));
            self.handoff_form_triggered = true;
        }

        // Seamless Listening -> Transcribing -> Swim-to-Center Dive finale:
        // Leaving Transcribing into any target (including Idle) or leaving Listening into an active
        // reply/thinking state triggers the signature swim-to-center spiral dive and surface splash.
        let dive_from_transcribing = self.mode == HeroMode::Transcribing
            && matches!(
                requested,
                HeroMode::Thinking(_)
                    | HeroMode::Speaking
                    | HeroMode::ActiveCurrent
                    | HeroMode::Result
                    | HeroMode::Idle
            );
        let dive_friendly_target = matches!(
            requested,
            HeroMode::Thinking(_)
                | HeroMode::Speaking
                | HeroMode::ActiveCurrent
                | HeroMode::Result
        ) || (self.mode == HeroMode::ListenDive && requested == HeroMode::Idle);
        let effective = if self.hero_flight.is_some() {
            self.listen.cancel_dive();
            self.thinking.cancel_dual_exit();
            self.current.cancel_exit();
            HeroMode::Handoff
        } else if self.mode == HeroMode::DualSpinExit {
            if matches!(requested, HeroMode::Handoff) || reduced_motion {
                self.thinking.cancel_dual_exit();
                requested
            } else {
                HeroMode::DualSpinExit
            }
        } else if self.mode == HeroMode::CurrentSpinExit {
            if matches!(requested, HeroMode::Handoff) || reduced_motion {
                self.current.cancel_exit();
                requested
            } else {
                HeroMode::CurrentSpinExit
            }
        } else if self.mode == HeroMode::Thinking(0)
            && !matches!(requested, HeroMode::Thinking(0) | HeroMode::Handoff)
            && !reduced_motion
        {
            HeroMode::DualSpinExit
        } else if self.mode == HeroMode::ActiveCurrent
            && !matches!(requested, HeroMode::ActiveCurrent | HeroMode::Handoff)
            && !reduced_motion
        {
            HeroMode::CurrentSpinExit
        } else if self.mode == HeroMode::ListenDive {
            if matches!(requested, HeroMode::Listening | HeroMode::Transcribing) {
                self.listen.cancel_dive();
                requested
            } else if dive_friendly_target && !reduced_motion {
                HeroMode::ListenDive
            } else {
                self.listen.cancel_dive();
                requested
            }
        } else if (dive_from_transcribing
            || (self.mode == HeroMode::Listening && dive_friendly_target))
            && !reduced_motion
        {
            self.listen.start_dive();
            HeroMode::ListenDive
        } else {
            requested
        };

        let target_anchor = if matches!(effective, HeroMode::Idle | HeroMode::Handoff) {
            rest_y
        } else {
            form_y
        };
        let prev_anchor_y = if self.anchor_inited {
            self.anchor_y
        } else {
            target_anchor
        };
        if !self.anchor_inited {
            self.anchor_y = target_anchor;
            self.anchor_inited = true;
        } else {
            self.anchor_y += (target_anchor - self.anchor_y) * 0.14;
        }

        // Detect state switches and prepare continuous two-live-pose morphs.
        if effective != self.mode {
            let seamless_pair = matches!(
                (self.mode, effective),
                (HeroMode::Listening, HeroMode::Transcribing)
                    | (HeroMode::Transcribing, HeroMode::Listening)
                    | (HeroMode::Listening, HeroMode::ListenDive)
                    | (HeroMode::Transcribing, HeroMode::ListenDive)
                    | (HeroMode::ListenDive, HeroMode::Listening)
                    | (HeroMode::ListenDive, HeroMode::Transcribing)
                    | (HeroMode::Thinking(0), HeroMode::DualSpinExit)
                    | (HeroMode::ActiveCurrent, HeroMode::CurrentSpinExit)
            );
            let prev_mode = self.mode;
            if effective == HeroMode::DualSpinExit {
                // Capture the exact currently displayed hero slots so the accelerating 16x inward
                // whip continues seamlessly from live Dual Koi with zero snap or backward turn.
                self.thinking.start_dual_exit(&self.hero, &self.to_perm);
                self.outgoing_mode = None;
                self.residual_active = false;
                self.trans_ticks = self.trans_len;
                self.from_perm = identity_perm();
                self.to_perm = identity_perm();
            } else if effective == HeroMode::CurrentSpinExit {
                // Capture the exact currently displayed Banked Pond Current slots so the inward
                // swirl-into-itself exit continues seamlessly with zero snap or backward turn.
                self.current.start_exit(&self.hero, &self.to_perm);
                self.outgoing_mode = None;
                self.residual_active = false;
                self.trans_ticks = self.trans_len;
                self.from_perm = identity_perm();
                self.to_perm = identity_perm();
            } else if effective == HeroMode::Handoff {
                self.outgoing_mode = None;
                self.residual_active = false;
                self.handoff_peel_base.copy_from_slice(self.hero.as_slice());
                if !self.hero_was_world {
                    let ay = f64::from(prev_anchor_y);
                    for r in self.handoff_peel_base.iter_mut() {
                        r.y += ay;
                    }
                }
            } else if !seamless_pair {
                if effective == HeroMode::Listening {
                    self.listen.enter_listening();
                }
                self.begin_transition(
                    prev_mode,
                    effective,
                    quiet,
                    reduced_motion,
                    raw_level,
                    mic_level,
                    passthrough_goals,
                );
            }
            self.mode = effective;
        }

        // Smooth carry lag (window drag feel) + tether offset.
        if carry[0] != 0.0 || carry[1] != 0.0 {
            self.carry_offset[0] = (self.carry_offset[0] + carry[0] * 0.35).clamp(-64.0, 64.0);
            self.carry_offset[1] = (self.carry_offset[1] + carry[1] * 0.35).clamp(-64.0, 64.0);
        } else {
            self.carry_offset[0] *= 0.84;
            self.carry_offset[1] *= 0.84;
            if self.carry_offset[0].abs() < 0.05 {
                self.carry_offset[0] = 0.0;
            }
            if self.carry_offset[1].abs() < 0.05 {
                self.carry_offset[1] = 0.0;
            }
        }

        // Advance hero simulations. During transitions, BOTH outgoing and incoming run live at 60 Hz!
        let mut target_err = 0.0_f32;
        let mut hero_in_world = false;
        if effective == HeroMode::Handoff {
            // Keep calm base idle ticking in world coordinates for the stone's return.
            self.idle.step(true, reduced_motion, &mut self.idle_base);
            self.scratch_pose.copy_from_slice(self.idle_base.as_slice());
            let ay = f64::from(self.anchor_y);
            for r in self.scratch_pose.iter_mut() {
                r.y += ay;
            }
            if let Some(flight) = &mut self.hero_flight {
                let live = flight
                    .target_id()
                    .and_then(|id| self.agents.target_state(id));
                let ev = flight.step_hero(
                    &self.handoff_peel_base,
                    &self.scratch_pose,
                    live,
                    &mut self.hero,
                );
                hero_in_world = true;
                if ev.impacted {
                    if let Some(tid) = flight.target_id().map(str::to_owned) {
                        match flight.kind() {
                            HandoffKind::Launch => {
                                self.pending_births.retain(|b| b != &tid);
                                self.agents
                                    .trigger_birth(&tid, ev.impact_pos, ev.impact_dir);
                            }
                            HandoffKind::Send => {
                                self.agents.trigger_receive(&tid);
                            }
                            HandoffKind::Report => {}
                        }
                    }
                }
                if ev.finished {
                    if flight.kind() == HandoffKind::Launch {
                        if let Some(tid) = flight.target_id() {
                            self.pending_births.retain(|b| b != tid);
                        }
                    }
                    self.hero_flight = None;
                    for r in self.hero.iter_mut() {
                        r.y -= ay;
                    }
                    hero_in_world = false;
                    self.to_perm = identity_perm();
                    self.from_perm = identity_perm();
                    if matches!(requested, HeroMode::Idle | HeroMode::Handoff) {
                        self.mode = HeroMode::Idle;
                        self.outgoing_mode = None;
                        self.trans_ticks = self.trans_len;
                    } else {
                        // Never force Idle when Rook already moved into an active state.
                        self.begin_transition(
                            HeroMode::Idle,
                            requested,
                            quiet,
                            reduced_motion,
                            raw_level,
                            mic_level,
                            passthrough_goals,
                        );
                        self.mode = requested;
                    }
                }
            } else {
                self.hero.copy_from_slice(self.idle_base.as_slice());
                self.to_perm = identity_perm();
            }
        } else {
            // Step outgoing simulation live if a transition is active (and outgoing != incoming).
            if let Some(out_mode) = self.outgoing_mode {
                if !reduced_motion && self.trans_ticks < self.trans_len && out_mode != effective {
                    let mut out_buf = std::mem::replace(&mut self.scratch_pose, boxed_states());
                    let (out_err, _) = self.step_mode(
                        out_mode,
                        quiet,
                        false,
                        // Only the active voice channel accepts fresh audio samples; outgoing decays gently.
                        if out_mode == HeroMode::Speaking {
                            Some(0.0)
                        } else {
                            raw_level
                        },
                        if matches!(out_mode, HeroMode::Listening | HeroMode::Transcribing) {
                            0.0
                        } else {
                            mic_level
                        },
                        passthrough_goals,
                        &mut out_buf,
                    );
                    self.from_pose.copy_from_slice(out_buf.as_slice());
                    self.scratch_pose = out_buf;
                    if out_mode == HeroMode::Error {
                        let frac = 1.0 - (self.trans_ticks as f32 / self.trans_len.max(1) as f32);
                        target_err = target_err.max(out_err * frac);
                    }
                }
            }

            let mut target_buf = std::mem::replace(&mut self.scratch_pose, boxed_states());
            let (in_err, dive_done) = self.step_mode(
                effective,
                quiet,
                reduced_motion,
                raw_level,
                mic_level,
                passthrough_goals,
                &mut target_buf,
            );
            self.target_pose.copy_from_slice(target_buf.as_slice());
            self.scratch_pose = target_buf;
            target_err = target_err.max(in_err);
            self.blend_hero(reduced_motion);

            if effective == HeroMode::ListenDive && dive_done {
                if requested == HeroMode::Listening {
                    self.listen.enter_listening();
                }
                self.begin_transition(
                    HeroMode::ListenDive,
                    requested,
                    quiet,
                    reduced_motion,
                    raw_level,
                    mic_level,
                    passthrough_goals,
                );
                self.mode = requested;
            } else if effective == HeroMode::DualSpinExit && dive_done {
                if requested == HeroMode::Listening {
                    self.listen.enter_listening();
                }
                self.begin_transition(
                    HeroMode::DualSpinExit,
                    requested,
                    quiet,
                    reduced_motion,
                    raw_level,
                    mic_level,
                    passthrough_goals,
                );
                self.mode = requested;
            } else if effective == HeroMode::CurrentSpinExit && dive_done {
                if requested == HeroMode::Listening {
                    self.listen.enter_listening();
                }
                self.begin_transition(
                    HeroMode::CurrentSpinExit,
                    requested,
                    quiet,
                    reduced_motion,
                    raw_level,
                    mic_level,
                    passthrough_goals,
                );
                self.mode = requested;
            }
        }
        self.hero_was_world = hero_in_world;

        // Smooth error ember tint envelope.
        let err_tau: f32 = if target_err > self.err_strength {
            0.18
        } else {
            0.35
        };
        self.err_strength +=
            (target_err - self.err_strength) * (1.0 - (-1.0_f32 / (60.0 * err_tau)).exp());
        if self.err_strength < 0.002 && target_err == 0.0 {
            self.err_strength = 0.0;
        }

        // Pack hero particles into GPU row buffer (slots 0..COUNT).
        self.gpu_rows.clear();
        let off_x = self.carry_offset[0] + tether[0];
        let off_y = if hero_in_world {
            self.carry_offset[1] + tether[1]
        } else {
            self.anchor_y + self.carry_offset[1] + tether[1]
        };
        for (i, r) in self.hero.iter().enumerate() {
            self.gpu_rows.push(r.to_gpu_row(i as u32, off_x, off_y));
            let mut wr = *r;
            wr.x += f64::from(off_x);
            wr.y += f64::from(off_y);
            self.world_hero[i] = wr;
        }

        // Step active agent pond (upright miniature koi + trailing micro-bubbles + R3 breach rings).
        self.agent_scratch.clear();
        self.last_placements.clear();
        if show_agents && open > 0.0 && self.agents.len() > 0 {
            self.agents.step(
                &bounds,
                f64::from(open),
                closing,
                hover_id,
                family_colors,
                reduced_motion,
                &self.world_hero,
                &mut self.agent_scratch,
            );
            // Hide any newly launched agent until its Skipping Stone impacts (preserving meniscus rings!).
            if !self.pending_births.is_empty() {
                self.agents
                    .mask_pending(&self.pending_births, &mut self.agent_scratch);
            }
            for row in &self.agent_scratch {
                if self.gpu_rows.len() >= MAX_GRAINS {
                    break;
                }
                let slot = self.gpu_rows.len() as u32;
                self.gpu_rows.push(row.to_gpu_row(slot, 0.0, 0.0));
            }
            self.last_placements = self.agents.placements(&bounds, f64::from(open), 0.0, hover_id);
            if !self.pending_births.is_empty() {
                self.last_placements
                    .retain(|p| !self.pending_births.contains(&p.id));
            }
        }

        // Step transient skipping stones (busy-hero sends + inbound update report stones).
        if !self.transient_flights.is_empty() {
            let mut impacts = Vec::new();
            let mut idx = 0;
            while idx < self.transient_flights.len() {
                self.transient_scratch.clear();
                let live = self.transient_flights[idx]
                    .target_id()
                    .and_then(|id| self.agents.target_state(id));
                let ev = self.transient_flights[idx].step_transient(
                    live,
                    Some(&self.world_hero),
                    &mut self.transient_scratch,
                );
                if ev.impacted {
                    if let Some(tid) = self.transient_flights[idx].target_id().map(str::to_owned) {
                        impacts.push((
                            self.transient_flights[idx].kind(),
                            tid,
                            ev.impact_pos,
                            ev.impact_dir,
                        ));
                    }
                }
                for row in &self.transient_scratch {
                    if self.gpu_rows.len() >= MAX_GRAINS {
                        break;
                    }
                    let slot = self.gpu_rows.len() as u32;
                    self.gpu_rows.push(row.to_gpu_row(
                        slot,
                        self.carry_offset[0] + tether[0],
                        self.carry_offset[1] + tether[1],
                    ));
                }
                if ev.finished {
                    let finished = self.transient_flights.remove(idx);
                    if finished.kind() == HandoffKind::Launch {
                        if let Some(tid) = finished.target_id() {
                            self.pending_births.retain(|b| b != tid);
                        }
                    }
                } else {
                    idx += 1;
                }
            }
            for (kind, tid, pos, dir) in impacts {
                match kind {
                    HandoffKind::Launch => {
                        self.pending_births.retain(|b| b != &tid);
                        self.agents.trigger_birth(&tid, pos, dir);
                    }
                    HandoffKind::Send => {
                        self.agents.trigger_receive(&tid);
                    }
                    HandoffKind::Report => {}
                }
            }
        }

        &self.gpu_rows
    }

    fn blend_hero(&mut self, reduced_motion: bool) {
        if reduced_motion || self.trans_ticks >= self.trans_len {
            for i in 0..COUNT {
                self.hero[i] = self.target_pose[self.to_perm[i]];
            }
            self.trans_ticks = self.trans_len;
            self.outgoing_mode = None;
            self.residual_active = false;
            return;
        }

        self.trans_ticks += 1;
        let d_sec = (self.trans_len as f64) * DT;
        let t_sec = (self.trans_ticks as f64) * DT;
        if self.residual_active {
            self.residual_age += DT;
            if self.residual_age > 0.65 {
                self.residual_active = false;
            }
        }
        let fish = &base_sculpture().fish;
        let kind = self.morph_kind;
        let h_res = self.residual_age;
        let exp_res = if self.residual_active {
            (-12.0 * h_res).exp()
        } else {
            0.0
        };

        for i in 0..COUNT {
            let from_idx = self.from_perm[i];
            let to_idx = self.to_perm[i];
            let mut from = self.from_pose[from_idx];
            let to = self.target_pose[to_idx];

            // Apply exponentially decaying interruption residual to the live source pose (PARITY_AUDIT.md:155).
            if self.residual_active {
                let res = self.residual[i];
                let rx = (res.dx + (res.dvx + 12.0 * res.dx) * h_res) * exp_res;
                let ry = (res.dy + (res.dvy + 12.0 * res.dy) * h_res) * exp_res;
                let rvx = (res.dvx - 12.0 * (res.dvx + 12.0 * res.dx) * h_res) * exp_res;
                let rvy = (res.dvy - 12.0 * (res.dvy + 12.0 * res.dy) * h_res) * exp_res;
                from.x += rx;
                from.y += ry;
                if from.stone_or_crest >= 0.0 {
                    from.vx += rvx;
                    from.vy += rvy;
                }
            }

            // Compute structured anatomical or radial delay (zero per-grain random pop delays!).
            let aft = sat((fish[from_idx.min(COUNT - 1)].p.x + 52.0) / 114.0);
            let delay = match kind {
                MorphKind::RestToListen => {
                    if is_l1_body_slot(to_idx) {
                        0.12 * d_sec * aft
                    } else {
                        0.18 * d_sec * aft + 0.04 * d_sec * noise_hash(to_idx as u32 + 64)
                    }
                }
                MorphKind::ListenToRest => {
                    if is_l1_body_slot(to_idx) {
                        0.14 * d_sec * aft
                    } else {
                        0.18 * d_sec * aft + 0.04 * d_sec * noise_hash(to_idx as u32 + 64)
                    }
                }
                MorphKind::Bloom => (0.003 * to.x.hypot(to.y)).min(0.24 * d_sec),
                MorphKind::Unfurl => {
                    let dst_aft = sat((fish[to_idx.min(COUNT - 1)].p.x + 52.0) / 114.0);
                    (0.24 * dst_aft).min(0.28 * d_sec)
                }
                MorphKind::Split => 0.14 * d_sec * aft,
                MorphKind::Disperse => 0.22 * d_sec * noise_hash(i as u32 + 173),
            };

            let span = (d_sec - delay).max(DT);
            let u = sat((t_sec - delay) / span);
            let e = u * u * u * (10.0 + u * (-15.0 + u * 6.0));
            let ep = 30.0 * u * u * (1.0 - u) * (1.0 - u) / span;
            let w = 4.0 * e * (1.0 - e);

            // Compute smooth trajectory P and analytical velocity V (PARITY_AUDIT.md:140-148).
            let dx = to.x - from.x;
            let dy = to.y - from.y;
            let dist = dx.hypot(dy);

            let (nx, ny, nz);
            let mut d_blend = mix(from.d, to.d, e);

            match kind {
                MorphKind::RestToListen | MorphKind::ListenToRest => {
                    // Volume-preserving glide: 1,180 body scales glide in place (zero squash!),
                    // while 612 outer scales gently dim and re-emerge as the Moonlit Caustic Field.
                    nx = mix(from.x, to.x, e);
                    ny = mix(from.y, to.y, e);
                    nz = mix(from.z, to.z, e);
                    if !is_l1_body_slot(to_idx) {
                        if kind == MorphKind::RestToListen {
                            d_blend = from.d * ramp(e, 0.11, 0.0) + to.d * ramp(e, 0.68, 1.0);
                        } else {
                            d_blend = from.d * ramp(e, 0.32, 0.0) + to.d * ramp(e, 0.89, 1.0);
                        }
                    }
                }
                MorphKind::Bloom => {
                    // Open-aperture Lotus Bloom from transitions.cpp:178-190.
                    let mut px = mix(from.x, to.x, e);
                    let mut py = mix(from.y, to.y, e);
                    let mut pz = mix(from.z, to.z, e) * 48.0;
                    rotate(&mut px, &mut py, 0.68 * w);
                    px *= 1.0 - 0.08 * w;
                    py *= 1.0 - 0.08 * w;
                    let r = px.hypot(py);
                    let opening = 12.0 * w * bell(r, 24.0) / (25.0 + r * r).sqrt();
                    px *= 1.0 + opening;
                    py *= 1.0 + opening;
                    pz += 12.0 * w;
                    nx = px;
                    ny = py;
                    nz = pz / 48.0;
                    d_blend *= 1.0 - 0.36 * w;
                }
                MorphKind::Unfurl => {
                    // Calm head-first unfurl back into Idle with shared dorsal lift bow.
                    nx = mix(from.x, to.x, e);
                    ny = mix(from.y, to.y, e) - 7.0 * w;
                    nz = mix(from.z, to.z, e) + (8.0 / 48.0) * w;
                }
                MorphKind::Split => {
                    // Lead koi keeps body coherence with slight graceful bow; partner rises from wake.
                    if to_idx < TWINS_KOI {
                        nx = mix(from.x, to.x, e) - 4.0 * w;
                        ny = mix(from.y, to.y, e) + 3.5 * w;
                        nz = mix(from.z, to.z, e) + (5.0 / 48.0) * w;
                    } else {
                        let bow = (0.08 * dist).min(10.0);
                        let (bx, by) = if dist > 1e-3 {
                            (-dy / dist * bow, dx / dist * bow)
                        } else {
                            (0.0, 0.0)
                        };
                        nx = mix(from.x, to.x, e) + w * bx;
                        ny = mix(from.y, to.y, e) + w * by;
                        nz = mix(from.z, to.z, e) + (4.0 / 48.0) * w;
                    }
                }
                MorphKind::Disperse => {
                    // Devs-style particle dispersion and reformation: grains peel off on a staggered
                    // clock, scatter along golden-angle vectors with signed tangential swirl into a
                    // luminous dust cloud, and gather smoothly into the incoming silhouette.
                    let env = (std::f64::consts::PI * e).sin();
                    let s_var = noise_hash(i as u32 + 311);
                    let spin = if (i & 1) == 0 { 1.0 } else { -1.0 };
                    let g_ang = (i as f64) * 2.399_963_229_728_653 + 0.65 * spin * e;
                    let scatter_r = (11.0 + 25.0 * s_var * s_var) * env;
                    let curl_amp = (0.24 * dist).clamp(6.0, 22.0) * (0.45 + 0.55 * s_var) * spin * env;
                    let (bx, by) = if dist > 1e-3 {
                        (-dy / dist * curl_amp, dx / dist * curl_amp)
                    } else {
                        (0.0, 0.0)
                    };
                    nx = mix(from.x, to.x, e) + scatter_r * g_ang.cos() + bx;
                    ny = mix(from.y, to.y, e) + scatter_r * g_ang.sin() + by;
                    nz = mix(from.z, to.z, e) + 0.14 * (s_var - 0.5) * env;
                    let dust_lift = 0.36 * to.d * env * (0.45 + 0.55 * s_var);
                    d_blend = mix(from.d, to.d, e) * (1.0 - 0.24 * env * (1.0 - s_var))
                        + dust_lift * (1.0 - sat(from.d * 3.0) * 0.72);
                }
            }

            let from_vx = if from.stone_or_crest < 0.0 { 0.0 } else { from.vx };
            let from_vy = if from.stone_or_crest < 0.0 { 0.0 } else { from.vy };
            let to_vx = if to.stone_or_crest < 0.0 { 0.0 } else { to.vx };
            let to_vy = if to.stone_or_crest < 0.0 { 0.0 } else { to.vy };
            let mut vx = mix(from_vx, to_vx, e) + ep * dx;
            let mut vy = mix(from_vy, to_vy, e) + ep * dy;
            let spd = vx.hypot(vy);
            if spd > 130.0 {
                let s = 130.0 / spd;
                vx *= s;
                vy *= s;
            }

            let mut out = if e < 0.5 { from } else { to };
            out.x = nx;
            out.y = ny;
            out.z = nz;
            out.d = d_blend;
            out.vx = vx;
            out.vy = vy;
            out.rad_scale = mix(f64::from(from.rad_scale), f64::from(to.rad_scale), e) as f32;
            out.shade = mix(f64::from(from.shade), f64::from(to.shade), e) as f32;

            // Keep slot salt continuous across permutation changes.
            let from_salt = if from.salt_override >= 0.0 {
                f64::from(from.salt_override)
            } else {
                salt(from_idx as u32)
            };
            let to_salt = if to.salt_override >= 0.0 {
                f64::from(to.salt_override)
            } else {
                salt(to_idx as u32)
            };
            out.salt_override = mix(from_salt, to_salt, e) as f32;

            if from.stone_or_crest.abs() > 0.001 || to.stone_or_crest.abs() > 0.001 {
                if e < 0.45 {
                    out.stone_or_crest = from.stone_or_crest * (1.0 - e / 0.45) as f32;
                    if from.stone_or_crest < -0.001 {
                        out.vx = from.vx;
                        out.vy = from.vy;
                    }
                } else if e > 0.55 {
                    out.stone_or_crest = to.stone_or_crest * ((e - 0.55) / 0.45) as f32;
                    if to.stone_or_crest < -0.001 {
                        out.vx = to.vx;
                        out.vy = to.vy;
                    }
                } else {
                    out.stone_or_crest = 0.0;
                }
            }

            self.hero[i] = out;
        }
    }
}
