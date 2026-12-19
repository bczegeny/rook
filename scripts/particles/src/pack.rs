use crate::json::Json;
use std::sync::OnceLock;

fn devs() -> &'static Json {
    static DEVS: OnceLock<Json> = OnceLock::new();
    DEVS.get_or_init(|| Json::parse(include_bytes!("../../../themes/devs/manifest.json")).unwrap())
}

// Matches Look in dust.wgsl. Each RGB triplet occupies one uniform row.
pub type Look = [[f32; 4]; 51];
pub struct Pack {
    pub look: Look,
    custom: Json,
    koi: bool,
}

#[derive(Default, Clone, Copy)]
pub struct Form {
    pub spin: Option<f32>,
    pub tilt: Option<f32>,
    pub persp: Option<f32>,
}

fn color(row: &mut [f32; 4], value: &Json) {
    if let Some([r, g, b]) = value.list() {
        if let (Some(r), Some(g), Some(b)) = (r.number(), g.number(), b.number()) {
            row[..3].copy_from_slice(&[r, g, b]);
        }
    }
}
fn tones(rows: &mut [[f32; 4]], value: &Json) {
    for (row, v) in rows
        .iter_mut()
        .take(3)
        .zip(value.list().unwrap_or_default())
    {
        color(row, v);
    }
}

fn apply(rows: &mut Look, look: &Json) {
    let dark = &look["dark"];
    let light = &look["light"];
    tones(rows, &dark["tones_lin"]);
    for (i, key) in ["accent_lin", "ember_lin", "spark_lin"].iter().enumerate() {
        color(&mut rows[3 + i], &dark[key]);
    }
    for (i, key) in [
        "amber_far",
        "amber_mid",
        "amber_near",
        "sparkle_core",
        "accent_rgb",
        "shadow_rgb",
    ]
    .iter()
    .enumerate()
    {
        color(&mut rows[6 + i], &light[key]);
    }
    for hue in look["hues"].list().unwrap_or_default() {
        let Some(i) = ["codex", "antigravity", "claude"]
            .iter()
            .position(|k| Some(*k) == hue["agent"].text())
        else {
            continue;
        };
        tones(&mut rows[12 + 3 * i..], &hue["tones_lin"]);
        tones(&mut rows[21 + 3 * i..], &hue["light"]);
        for (j, key) in ["spark_lin", "light_spark", "bridge_lin", "light_bridge"]
            .iter()
            .enumerate()
        {
            color(&mut rows[30 + j * 3 + i], &hue[key]);
        }
    }
    color(&mut rows[42], &look["bloom_tint"]);
    color(&mut rows[43], &look["highlight_target"]);
    for (i, keys) in [
        [
            "sprite_base_px",
            "sprite_span_px",
            "sprite_floor_px",
            "sprite_far_floor_px",
        ],
        ["gaussian_k", "spark_k", "sparkle_fraction", "sparkle_boost"],
        [
            "twinkle_rate",
            "energy_gain",
            "depth_size_gain",
            "spark_radius_px",
        ],
        [
            "bloom_strength",
            "bloom_threshold",
            "bloom_knee",
            "tonemap_exposure",
        ],
        [
            "highlight_knee",
            "highlight_cap",
            "blue_max_share",
            "rest_every",
        ],
        ["glint_strength", "streak_strength", "dither_strength", ""],
    ]
    .iter()
    .enumerate()
    {
        for (j, key) in keys.iter().enumerate() {
            if let Some(v) = look[key].number() {
                rows[44 + i][j] = v.max(0.);
            }
        }
    }
    for (i, k) in ["size_gain", "shadow_scale", "shadow_alpha"]
        .iter()
        .enumerate()
    {
        if let Some(v) = light[k].number() {
            rows[50][i] = v.max(0.);
        }
    }
    if let Some([x, y]) = light["shadow_offset_px"].list() {
        if let (Some(x), Some(y)) = (x.number(), y.number()) {
            rows[42][3] = x;
            rows[43][3] = y;
        }
    }
}

impl Pack {
    pub fn new(custom: Json) -> Option<Self> {
        if custom != Json::Null && custom["kind"].text() != Some("points") {
            return None;
        }
        let koi = custom["choreography"].text() == Some("koi_pond");
        let mut look = [[0.; 4]; 51];
        apply(&mut look, &devs()["look"]);
        apply(&mut look, &custom["look"]);
        look[49][3] = if koi {
            8.
        } else {
            std::env::var("ROOK_LOOP_STYLE")
                .ok()
                .and_then(|v| loop_style(&v))
                .unwrap_or(6.)
        };
        Some(Self { look, custom, koi })
    }
    pub fn is_koi(&self) -> bool {
        self.koi
    }
    pub fn form(&self, name: &str) -> Form {
        let f = self.entry("forms", name);
        Form {
            spin: f["spin"].number(),
            tilt: f["tilt"].number().or(f["pitch"].number()),
            persp: f["persp"].number().filter(|v| *v > 0.),
        }
    }
    fn entry(&self, group: &str, key: &str) -> &Json {
        let v = &self.custom[group][key];
        if *v == Json::Null {
            &devs()[group][key]
        } else {
            v
        }
    }
    pub fn maps_activity(&self, key: &str) -> bool {
        self.custom["states"][key] != Json::Null || self.custom["icons"][key] != Json::Null
    }
    pub fn state<'a>(&'a self, key: &'a str, turn: usize) -> &'a str {
        let state = self.entry("states", key);
        let icon = choice(state, turn).unwrap_or(key);
        choice(self.entry("icons", icon), turn).unwrap_or(icon)
    }
    pub fn thinking(&self, ticks: u64) -> &str {
        let state = self.entry("states", "thinking");
        let period = (state["turn"].number().unwrap_or(if self.koi { 6. } else { 4. }) * 60.)
            .round()
            .max(1.) as u64;
        let turn = (ticks / period) as usize;
        if self.koi {
            // Every thinking turn starts with Dual Koi Current ("rook") and interleaves it
            // between N3 Pagoda Lantern ("lattice") and N1 Paper Orb ("astrolabe") so two
            // lanterns never transition directly into each other.
            const KOI_THINK: [&str; 4] = ["rook", "lattice", "rook", "astrolabe"];
            return KOI_THINK[turn % KOI_THINK.len()];
        }
        let cycle = crate::thinking::THINK;
        let key = if turn % 2 == 0 {
            state["rook"].text().unwrap_or(cycle[0])
        } else {
            cycle[1 + (turn / 2) % (cycle.len() - 1)]
        };
        choice(self.entry("icons", key), turn).unwrap_or(key)
    }
}
/// Resting-loop styles. Look row 49, w. Style 6, classic lit, is the default.
/// Style 0, classic, is the loop that shipped before it.
pub fn loop_style(name: &str) -> Option<f32> {
    Some(match name {
        "classic" | "0" | "today" => 0.,
        "" | "e" | "lit" => 6.,
        _ => return None,
    })
}
fn choice(v: &Json, turn: usize) -> Option<&str> {
    v.text()
        .or(v["form"].text())
        .or(v["icon"].text())
        .or_else(|| {
            let items = v["cycle"].list()?;
            items.get(turn % items.len().max(1))?.text()
        })
}
