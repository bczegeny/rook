// Version 3. These fields match the four aligned buffers in gpu.rs.
struct ViewportUniform {
    backing: vec2f, scale: f32, elapsed: f32,
    rect: vec4f,
    uv_bounds: vec4f,
    origin: vec2f, theme: f32, reduced_motion: u32,
    dust_time: f32, count: u32, step: u32, version: u32,
}
struct PresenceUniform {
    style: vec4f, mode: vec4f, motion: vec4f, spring: vec4f, kick: vec4f,
    carry: vec4f,
    anchor: vec2f, tether: vec2f,
    rest_y: f32, form_y: f32, loop_scale: f32, envelope: f32,
    shift_y: f32, held_y: f32, voice_mode: f32, active_count: u32,
    carry_velocity: vec2f, scene_mode: u32, version: u32,
    soma: vec4f,
}
struct OrbitUniform {
    center: vec2f, radii: vec2f,
    arc_start: f32, arc_span: f32, open: f32, closing: f32,
    fit_origin: vec2f, sign: f32, scale: f32,
    peek: f32, crescent: f32, trace_phase: f32, wave_age: f32,
    hover_slot: i32, family: f32, planet_count: u32, version: u32,
}
struct EffectSlot {
    kind: u32, progress: f32, origin_xy: vec2f, params: vec4f,
}
struct EffectsUniform {
    slots: array<EffectSlot, 4>,
}
@group(0) @binding(0) var<uniform> viewport: ViewportUniform;
@group(0) @binding(13) var<uniform> icon: PresenceUniform;
@group(0) @binding(14) var<uniform> lane: OrbitUniform;
@group(0) @binding(15) var<uniform> effects: EffectsUniform;
