mod card;
mod diagram;
#[cfg(target_os = "linux")]
mod dmabuf;
mod engine;
mod genesis;
pub mod gpu;
mod json;
pub(crate) mod koi;
mod labels;
#[cfg(test)]
mod metal;
#[cfg(target_os = "macos")]
mod metal_layer;
mod orbit;
mod pack;
pub mod presence;
mod raster;
mod sketch;
#[cfg(any(target_os = "macos", windows))]
mod surface_engine;
mod thinking;
#[cfg(windows)]
mod visual_layer;
mod voice;
pub use orbit::Orbit;
#[cfg(windows)]
pub use visual_layer::VisualEngine;

pub const HZ: u64 = 60;
pub const DT: f32 = 1.0 / HZ as f32;

pub struct Timeline {
    pub tick: u64,
    pub orbit: Orbit,
    pub opened: bool,
    pub want_crescent: bool,
    pub closing: bool,
    pub family: bool,
    pub koi_continuous: bool,
    pub hover: Option<usize>,
    pub envelope: f32,
    progress: f32,
    voice: f32,
    voice_end: u64,
    floor: f32,
    peak: f32,
    koi_rms: f32,
    koi_rms_end: u64,
    koi_floor: f32,
    koi_peak: f32,
}

impl Timeline {
    pub fn new(seeds: Vec<[f32; 12]>, opened: bool, family: bool) -> Self {
        Self {
            tick: 0,
            orbit: Orbit::new(seeds),
            opened,
            want_crescent: false,
            family,
            koi_continuous: false,
            closing: false,
            hover: None,
            envelope: 0.,
            progress: if opened { 1. } else { 0. },
            voice: 0.,
            voice_end: 0,
            floor: 1.,
            peak: 0.,
            koi_rms: 0.,
            koi_rms_end: 0,
            koi_floor: 0.004,
            koi_peak: 0.04,
        }
    }

    pub fn raw_level(&self) -> Option<f32> {
        (self.tick + 17 == self.voice_end).then_some(self.voice)
    }

    /// Continuous live microphone/voice level for Koi Pond across multi-step frames,
    /// quiet laptop mics, and first-frame speech (keeps Devs Timeline::mic untouched).
    pub fn live_mic_level(&self) -> f32 {
        let std_lvl = if self.tick < self.voice_end {
            self.voice
        } else {
            0.0
        };
        let rms_lvl = if self.tick < self.koi_rms_end {
            let rms = self.koi_rms;
            if rms < 0.005 {
                0.0
            } else {
                let norm = (rms - self.koi_floor).max(0.0)
                    / (self.koi_peak - self.koi_floor).max(0.012);
                norm.clamp(0.0, 1.0).powf(0.55)
            }
        } else {
            0.0
        };
        std_lvl.max(rms_lvl)
    }

    pub fn mic(&mut self, rms: f32) {
        // Track Koi-only sensitive auto-range so speech on frame 1 or quieter mics still reacts clearly.
        self.koi_rms = rms;
        self.koi_rms_end = self.tick + 18;
        if rms < 0.012 {
            self.koi_floor = self.koi_floor + (rms - self.koi_floor) * 0.08;
        }
        self.koi_peak = rms
            .max(self.koi_floor + 0.018)
            .max(self.koi_floor + (self.koi_peak - self.koi_floor) * 0.992);

        self.floor = self.floor.min(rms);
        self.peak = rms.max(self.floor + (self.peak - self.floor) * 0.994);
        let normalized = (rms - self.floor) / (self.peak - self.floor).max(0.003);
        self.level(if rms < 0.015 {
            0.
        } else {
            normalized.clamp(0., 1.).powf(0.55)
        });
    }

    pub fn level(&mut self, level: f32) {
        self.voice = level.clamp(0., 1.);
        self.voice_end = self.tick + 18;
    }

    pub fn open(&self) -> f32 {
        self.progress * self.progress * (3. - 2. * self.progress)
    }

    pub fn step(&mut self) {
        self.tick += 1;
        let target = if self.tick < self.voice_end {
            self.voice.powf(0.55)
        } else {
            0.
        };
        let tau = if target > self.envelope { 0.04 } else { 0.12 };
        self.envelope += (target - self.envelope) * (1. - (-DT / tau).exp());
        if self.koi_continuous {
            if self.orbit.crescent != self.want_crescent {
                self.orbit.set_crescent(self.want_crescent);
            }
        } else if self.progress == 0. && self.orbit.crescent != self.want_crescent {
            self.orbit.set_crescent(self.want_crescent);
        }
        let want_open = if self.koi_continuous {
            self.opened
        } else {
            self.opened && self.orbit.crescent == self.want_crescent
        };
        let close_secs = if self.orbit.crescent { 0.7 } else { 2. };
        let was_visible = self.progress > 0.;
        self.progress = if want_open {
            (self.progress + DT / 0.56).min(1.)
        } else {
            (self.progress - DT / close_secs).max(0.)
        };
        if self.progress < 0.00001 && !want_open {
            self.progress = 0.;
            self.orbit.snap_fit();
            if was_visible {
                self.orbit.settle_seats();
            }
            if self.orbit.crescent != self.want_crescent {
                self.orbit.set_crescent(self.want_crescent);
            }
        }
        // Only the full Orrery swirls in on close; the resting crescent fades out cleanly in place.
        self.closing = !self.koi_continuous
            && !self.orbit.crescent
            && self.progress > 0.
            && self.progress < 1.
            && (!want_open || self.closing);
        if self.progress > 0. {
            self.orbit.step(
                DT,
                self.hover.filter(|_| self.progress == 1.),
                if self.closing { 1. - self.open() } else { 0. },
            );
        }
    }
}
