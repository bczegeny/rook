//! Complete Koi Pond particle theme orchestrator (all 8 locked C++ design studies).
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

use agents::{AgentPlacement, AgentPond, AgentSpec, PondBounds};
use common::*;
use handoff::{HandoffFlight, HandoffKind};
use idle::IdleState;
use listen::ListenState;
use raindrops::RaindropsState;
use speaking::SpeakingState;
use thinking::ThinkingState;
use waiting_error::WaitingErrorState;

use crate::presence::MAX_GRAINS;

const MAX_TRANSIENT_FLIGHTS: usize = 3;
const TRANSITION_TICKS: u32 = 38;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum HeroMode {
    Idle,
    Listening,
    Transcribing,
    ListenDive,
    Speaking,
    Result,
    Thinking(usize),
    Waiting,
    Error,
    Handoff,
    Passthrough,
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
        // Always lead any tool activity or thinking state with Twin Koi Current (0).
        _ => HeroMode::Thinking(0),
    }
}

pub struct KoiPond {
    mode: HeroMode,
    idle: IdleState,
    listen: ListenState,
    speaking: SpeakingState,
    raindrops: RaindropsState,
    thinking: ThinkingState,
    waiting_error: WaitingErrorState,
    pub agents: AgentPond,
    hero_flight: Option<HandoffFlight>,
    transient_flights: Vec<HandoffFlight>,
    pending_births: Vec<String>,
    handoff_form_triggered: bool,
    hero: Box<[KoiState; COUNT]>,
    from_pose: Box<[KoiState; COUNT]>,
    target_pose: Box<[KoiState; COUNT]>,
    idle_base: Box<[KoiState; COUNT]>,
    listen_pose: Box<[KoiState; COUNT]>,
    speaking_pose: Box<[KoiState; COUNT]>,
    handoff_peel_base: Box<[KoiState; COUNT]>,
    hero_was_world: bool,
    agent_scratch: Vec<KoiState>,
    transient_scratch: Vec<KoiState>,
    gpu_rows: Vec<[f32; 12]>,
    trans_ticks: u32,
    anchor_y: f32,
    anchor_inited: bool,
    err_strength: f32,
    carry_offset: [f32; 2],
    last_bounds: Option<PondBounds>,
    last_placements: Vec<AgentPlacement>,
}

impl KoiPond {
    pub fn new() -> Self {
        let mut hero = Box::new([KoiState::default(); COUNT]);
        let mut idle = IdleState::new();
        idle.step(false, false, &mut hero);
        let idle_base = hero.clone();
        Self {
            mode: HeroMode::Idle,
            idle,
            listen: ListenState::new(),
            speaking: SpeakingState::new(),
            raindrops: RaindropsState::new(),
            thinking: ThinkingState::new(),
            waiting_error: WaitingErrorState::new(),
            agents: AgentPond::new(),
            hero_flight: None,
            transient_flights: Vec::new(),
            pending_births: Vec::new(),
            handoff_form_triggered: false,
            from_pose: hero.clone(),
            target_pose: hero.clone(),
            idle_base: idle_base.clone(),
            listen_pose: Box::new([KoiState::default(); COUNT]),
            speaking_pose: Box::new([KoiState::default(); COUNT]),
            handoff_peel_base: idle_base,
            hero_was_world: false,
            hero,
            agent_scratch: Vec::with_capacity(2048),
            transient_scratch: Vec::with_capacity(1024),
            gpu_rows: Vec::with_capacity(4096),
            trans_ticks: TRANSITION_TICKS,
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
        // Clean up pending births for threads no longer in the roster.
        self.pending_births
            .retain(|id| specs.iter().any(|s| &s.id == id));
    }

    fn evict_oldest_transient(&mut self) {
        if self.transient_flights.is_empty() {
            return;
        }
        let dropped = self.transient_flights.remove(0);
        if dropped.kind() == HandoffKind::Launch {
            if let Some(tid) = dropped.target_id() {
                self.pending_births.retain(|b| b != tid);
                let pos = self
                    .agents
                    .target_state(tid)
                    .map(|(p, _)| p)
                    .or_else(|| {
                        self.last_bounds
                            .map(|b| self.agents.preview_birth_pos(tid, &b))
                    })
                    .unwrap_or_default();
                self.agents.trigger_birth(tid, pos);
            }
        }
    }

    fn bind_unbound_launch(&mut self, id: &str, pos: V) -> bool {
        if let Some(flight) = &mut self.hero_flight {
            if flight.kind() == HandoffKind::Launch && flight.target_id().is_none() {
                let impacted = flight.bind_target(id.to_owned(), pos);
                if impacted {
                    self.pending_births.retain(|b| b != id);
                    self.agents.trigger_birth(id, flight.target_pos());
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
                    self.agents.trigger_birth(id, flight.target_pos());
                } else if !self.pending_births.iter().any(|b| b == id) {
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
            if self.transient_flights.len() >= MAX_TRANSIENT_FLIGHTS {
                self.evict_oldest_transient();
            }
            self.transient_flights.push(flight);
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
            if self.transient_flights.len() >= MAX_TRANSIENT_FLIGHTS {
                self.evict_oldest_transient();
            }
            self.transient_flights.push(flight);
        } else {
            self.hero_flight = Some(flight);
        }
    }

    pub fn trigger_complete(&mut self, id: &str) {
        self.agents.trigger_return(id);
    }

    pub fn error_strength(&self) -> f32 {
        self.err_strength
    }

    pub fn has_flight(&self) -> bool {
        self.hero_flight.is_some() || !self.transient_flights.is_empty()
    }

    pub fn last_count(&self) -> u32 {
        (self.gpu_rows.len().max(COUNT)) as u32
    }

    pub fn hit(&self, x: f32, y: f32) -> Option<usize> {
        self.agents.hit(f64::from(x), f64::from(y))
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

        // If a hero handoff flight is running and Rook has moved to an active non-idle state
        // (such as Speaking Lotus), hand the in-flight skipping stone off to a transient cloud
        // so it finishes skimming and birthing/impacting while Rook's hero smoothly morphs.
        if self.hero_flight.is_some()
            && !matches!(requested, HeroMode::Idle | HeroMode::Handoff)
        {
            if let Some(flight) = self.hero_flight.take() {
                if self.transient_flights.len() >= MAX_TRANSIENT_FLIGHTS {
                    self.evict_oldest_transient();
                }
                self.transient_flights.push(flight);
            }
        }

        // Start a generic hero launch flight only once on explicit send_genesis (never on
        // pre-send breath or again after a flight finishes while form stays send_genesis).
        if form_name == "send_genesis"
            && self.hero_flight.is_none()
            && self.transient_flights.is_empty()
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

        // Seamless Listening -> Transcribing -> Inward Dive finale:
        // When leaving Listening or Transcribing toward a calm/next state, let the live koi
        // spiral smoothly inward and plunge before blooming into the next form.
        let dive_friendly_target = matches!(
            requested,
            HeroMode::Thinking(_) | HeroMode::Speaking | HeroMode::Idle | HeroMode::Result
        );
        let effective = if self.hero_flight.is_some() {
            self.listen.cancel_dive();
            HeroMode::Handoff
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
        } else if matches!(self.mode, HeroMode::Listening | HeroMode::Transcribing)
            && dive_friendly_target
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

        // Detect state switches and prepare smooth living-particle morphs.
        if effective != self.mode {
            let seamless_pair = matches!(
                (self.mode, effective),
                (HeroMode::Listening, HeroMode::Transcribing)
                    | (HeroMode::Transcribing, HeroMode::Listening)
                    | (HeroMode::Listening, HeroMode::ListenDive)
                    | (HeroMode::Transcribing, HeroMode::ListenDive)
                    | (HeroMode::ListenDive, HeroMode::Listening)
                    | (HeroMode::ListenDive, HeroMode::Transcribing)
            );
            if effective == HeroMode::Handoff {
                self.handoff_peel_base.copy_from_slice(self.hero.as_slice());
                if !self.hero_was_world {
                    let ay = f64::from(prev_anchor_y);
                    for r in self.handoff_peel_base.iter_mut() {
                        r.y += ay;
                    }
                }
            } else if !seamless_pair {
                self.from_pose.copy_from_slice(self.hero.as_slice());
                if self.hero_was_world {
                    let ay = f64::from(self.anchor_y);
                    for r in self.from_pose.iter_mut() {
                        r.y -= ay;
                    }
                }
                self.trans_ticks = 0;
                self.reset_state_for(effective);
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

        // Advance hero study state. Every non-handoff state steps its own pure pose and
        // flows smoothly through blend_hero so state switches never snap or teleport.
        let mut target_err = 0.0_f32;
        let mut hero_in_world = false;
        match effective {
            HeroMode::Idle => {
                self.idle.step(quiet, reduced_motion, &mut self.idle_base);
                self.target_pose.copy_from_slice(self.idle_base.as_slice());
                self.blend_hero(reduced_motion);
            }
            HeroMode::Listening => {
                self.listen
                    .step(false, f64::from(mic_level), reduced_motion, &mut self.listen_pose);
                self.target_pose.copy_from_slice(self.listen_pose.as_slice());
                self.blend_hero(reduced_motion);
            }
            HeroMode::Transcribing => {
                self.listen
                    .step(true, f64::from(mic_level), reduced_motion, &mut self.listen_pose);
                self.target_pose.copy_from_slice(self.listen_pose.as_slice());
                self.blend_hero(reduced_motion);
            }
            HeroMode::ListenDive => {
                let done = self.listen.step_dive(reduced_motion, &mut self.listen_pose);
                self.target_pose.copy_from_slice(self.listen_pose.as_slice());
                self.blend_hero(reduced_motion);
                if done {
                    self.from_pose.copy_from_slice(self.hero.as_slice());
                    self.trans_ticks = 0;
                    self.reset_state_for(requested);
                    self.mode = requested;
                }
            }
            HeroMode::Speaking => {
                self.speaking.step(
                    raw_level.map(f64::from),
                    reduced_motion,
                    &mut self.speaking_pose,
                );
                self.target_pose
                    .copy_from_slice(self.speaking_pose.as_slice());
                self.blend_hero(reduced_motion);
            }
            HeroMode::Result => {
                self.raindrops.step(reduced_motion, &mut self.target_pose);
                self.blend_hero(reduced_motion);
            }
            HeroMode::Thinking(icon) => {
                self.thinking
                    .step(icon, reduced_motion, &mut self.target_pose);
                self.blend_hero(reduced_motion);
            }
            HeroMode::Waiting => {
                self.waiting_error
                    .step_waiting(reduced_motion, &mut self.target_pose);
                self.blend_hero(reduced_motion);
            }
            HeroMode::Error => {
                target_err = self
                    .waiting_error
                    .step_error(reduced_motion, &mut self.target_pose);
                self.blend_hero(reduced_motion);
            }
            HeroMode::Handoff => {
                // Keep calm base idle ticking in world coordinates for the stone's return.
                self.idle.step(true, reduced_motion, &mut self.idle_base);
                let mut world_base = *self.idle_base;
                let ay = f64::from(self.anchor_y);
                for r in world_base.iter_mut() {
                    r.y += ay;
                }
                if let Some(flight) = &mut self.hero_flight {
                    let live = flight
                        .target_id()
                        .and_then(|id| self.agents.target_state(id));
                    let ev =
                        flight.step_hero(&self.handoff_peel_base, &world_base, live, &mut self.hero);
                    hero_in_world = true;
                    if ev.impacted {
                        if let Some(tid) = flight.target_id().map(str::to_owned) {
                            match flight.kind() {
                                HandoffKind::Launch => {
                                    self.pending_births.retain(|b| b != &tid);
                                    self.agents.trigger_birth(&tid, ev.impact_pos);
                                }
                                HandoffKind::Send => {
                                    self.agents.trigger_receive(&tid);
                                }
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
                        self.mode = HeroMode::Idle;
                        self.trans_ticks = TRANSITION_TICKS;
                        // Convert hero back to local coordinates on the same tick so anchor_y stays aligned.
                        for r in self.hero.iter_mut() {
                            r.y -= ay;
                        }
                        hero_in_world = false;
                    }
                } else {
                    self.hero.copy_from_slice(self.idle_base.as_slice());
                }
            }
            HeroMode::Passthrough => {
                for (i, dst) in self.target_pose.iter_mut().enumerate() {
                    if let Some(&[gx, gy, gd, gz]) = passthrough_goals.get(i) {
                        *dst = KoiState::simple(
                            f64::from(gx),
                            f64::from(gy),
                            0.0,
                            0.0,
                            f64::from(gd),
                            f64::from(gz),
                            (i % 3) as u8,
                        );
                    } else {
                        *dst = KoiState::simple(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1);
                    }
                }
                self.blend_hero(reduced_motion);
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
        let mut world_hero = [KoiState::default(); COUNT];
        for (i, r) in self.hero.iter().enumerate() {
            self.gpu_rows.push(r.to_gpu_row(i as u32, off_x, off_y));
            let mut wr = *r;
            wr.x += f64::from(off_x);
            wr.y += f64::from(off_y);
            world_hero[i] = wr;
        }

        // Step active agent pond (upright miniature koi + trailing micro-bubbles).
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
                &world_hero,
                &mut self.agent_scratch,
            );
            // Hide any newly launched agent until its Skipping Stone impacts.
            if !self.pending_births.is_empty() {
                let placements = self.agents.placements(&bounds, f64::from(open), 0.0, hover_id);
                let mut cursor = 0usize;
                for p in &placements {
                    let count = 384 + p.moons * 48;
                    if self.pending_births.contains(&p.id) {
                        let end = (cursor + count).min(self.agent_scratch.len());
                        for row in &mut self.agent_scratch[cursor..end] {
                            row.d = 0.0;
                        }
                    }
                    cursor += count;
                }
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

        // Step transient skipping stones (when hero is busy speaking/thinking during sends).
        if !self.transient_flights.is_empty() {
            let mut impacts = Vec::new();
            let mut idx = 0;
            while idx < self.transient_flights.len() {
                self.transient_scratch.clear();
                let live = self.transient_flights[idx]
                    .target_id()
                    .and_then(|id| self.agents.target_state(id));
                let ev = self.transient_flights[idx].step_transient(live, &mut self.transient_scratch);
                if ev.impacted {
                    if let Some(tid) = self.transient_flights[idx].target_id().map(str::to_owned) {
                        impacts.push((self.transient_flights[idx].kind(), tid, ev.impact_pos));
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
            for (kind, tid, pos) in impacts {
                match kind {
                    HandoffKind::Launch => {
                        self.pending_births.retain(|b| b != &tid);
                        self.agents.trigger_birth(&tid, pos);
                    }
                    HandoffKind::Send => {
                        self.agents.trigger_receive(&tid);
                    }
                }
            }
        }

        &self.gpu_rows
    }

    fn reset_state_for(&mut self, mode: HeroMode) {
        match mode {
            HeroMode::Idle => {
                self.idle.reset();
                self.idle_base.fill(KoiState::default());
            }
            HeroMode::Listening | HeroMode::Transcribing => {
                self.listen.reset();
                self.listen_pose.fill(KoiState::default());
            }
            HeroMode::ListenDive => {}
            HeroMode::Speaking => {
                self.speaking.reset();
                self.speaking_pose.fill(KoiState::default());
            }
            HeroMode::Result => self.raindrops.reset(),
            HeroMode::Thinking(_) => self.thinking.reset(),
            HeroMode::Waiting | HeroMode::Error => self.waiting_error.reset(),
            HeroMode::Handoff | HeroMode::Passthrough => {}
        }
    }

    fn blend_hero(&mut self, reduced_motion: bool) {
        if reduced_motion || self.trans_ticks >= TRANSITION_TICKS {
            self.hero.copy_from_slice(self.target_pose.as_slice());
            self.trans_ticks = TRANSITION_TICKS;
            return;
        }
        self.trans_ticks += 1;
        let clock = self.trans_ticks as f64 / TRANSITION_TICKS as f64;
        for i in 0..COUNT {
            let lag = 0.24 * noise_hash(i as u32 + 777);
            let u = sat((clock - lag) / (1.0 - lag));
            // Quintic smootherstep: zero velocity and zero acceleration at both ends.
            let e = u * u * u * (10.0 + u * (-15.0 + u * 6.0));
            let prev = self.hero[i];
            let from = self.from_pose[i];
            let to = self.target_pose[i];
            let dx = to.x - from.x;
            let dy = to.y - from.y;
            let arc = (TAU * 0.5 * e).sin();
            let curl_bias = 0.18 * (noise_hash(i as u32 + 509) - 0.5);
            let swirl_angle = i as f64 * 2.399_963_23 + clock * 1.4;
            let swirl_mag = 6.5 * (0.4 + 0.6 * noise_hash(i as u32 + 313));
            let nx = mix(from.x, to.x, e) + arc * (-dy * curl_bias + swirl_mag * swirl_angle.cos());
            let ny = mix(from.y, to.y, e) + arc * (dx * curl_bias + swirl_mag * swirl_angle.sin());
            let mut mvx = (nx - prev.x) / DT;
            let mut mvy = (ny - prev.y) / DT;
            let mspd = mvx.hypot(mvy);
            if mspd > 130.0 {
                let s = 130.0 / mspd;
                mvx *= s;
                mvy *= s;
            }
            let from_vx = if from.stone_or_crest < 0.0 { 0.0 } else { from.vx };
            let from_vy = if from.stone_or_crest < 0.0 { 0.0 } else { from.vy };
            let to_vx = if to.stone_or_crest < 0.0 { 0.0 } else { to.vx };
            let to_vy = if to.stone_or_crest < 0.0 { 0.0 } else { to.vy };
            let flow_w = arc;
            let end_vx = mix(from_vx, to_vx, e);
            let end_vy = mix(from_vy, to_vy, e);
            let mut out = to;
            out.x = nx;
            out.y = ny;
            out.vx = mix(end_vx, mvx, flow_w);
            out.vy = mix(end_vy, mvy, flow_w);
            out.d = mix(from.d, to.d, e);
            out.z = mix(from.z, to.z, e);
            out.rad_scale = mix(f64::from(from.rad_scale), f64::from(to.rad_scale), e) as f32;
            out.shade = mix(f64::from(from.shade), f64::from(to.shade), e) as f32;
            if (from.mode - to.mode).abs() > 0.5 {
                out.mode = if e < 0.2 {
                    from.mode
                } else if e > 0.8 {
                    to.mode
                } else {
                    MODE_DEFAULT
                };
            }
            if from.stone_or_crest.abs() > 0.001 || to.stone_or_crest.abs() > 0.001 {
                if e < 0.35 {
                    out.stone_or_crest = from.stone_or_crest * (1.0 - e / 0.35) as f32;
                    if from.stone_or_crest < -0.001 {
                        out.vx = from.vx;
                        out.vy = from.vy;
                    }
                } else if e > 0.65 {
                    out.stone_or_crest = to.stone_or_crest * ((e - 0.65) / 0.35) as f32;
                    if to.stone_or_crest < -0.001 {
                        out.vx = to.vx;
                        out.vy = to.vy;
                    }
                } else {
                    out.stone_or_crest = 0.0;
                }
            }
            if e < 0.5 {
                out.tone = from.tone;
                out.family_tone = from.family_tone;
                out.salt_override = from.salt_override;
            }
            self.hero[i] = out;
        }
    }
}
