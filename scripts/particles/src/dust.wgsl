// Soft grains, ported from _build_soft_shaders and WORLD_GLSL in desktop/overlay.py at 306e50bc.
// The colours and sizes come from the look section of themes/devs/manifest.json.
// The host supplies `particles` and `frame`. Both themes draw a 4-vertex triangle strip.
// frame.mode.w is the error amount, 0 to 1. It turns the grains toward ember in both themes.
// Dark, dust and grain: count + 640 instances. Instances from count upward draw the spark pass.
// The dark output is linear HDR for additive blending.
// Light, paper and ink: 2 * count instances, in order. Instances 0 to count - 1 draw the shadows.
// Instances count to 2 * count - 1 draw the cores. The light output is display colour, premultiplied, for over.

const DUST_TIME_WRAP = 125.66370614359172;  // 40 pi: twinkle at 1.55 and glint at 0.90 both loop here.
const DUST_SPARK_CUT = 12u;  // sparkle_fraction 0.12 as a percentage.
const DUST_GAUSSIAN_K = 3.95;
const DUST_SPARK_K = 3.4;
const DUST_ENERGY_GAIN = 1.22;

// Rook's gold tones 0 to 2, then the blue accent as tone 3.
const DUST_GOLD = array<vec3f, 4>(
    vec3f(1.0, 0.50, 0.05), vec3f(1.0, 0.66, 0.13), vec3f(1.0, 0.80, 0.28), vec3f(0.80, 0.96, 1.0));
const DUST_SPARK = vec3f(1.0, 0.92, 0.62);
const DUST_EMBER = vec3f(0.84, 0.20, 0.05);

// The light theme's amber, far to near, its sparkle core and accent, and its chestnut drop shadow.
const DUST_AMBER_FAR = vec3f(0.46, 0.27, 0.04);
const DUST_AMBER_MID = vec3f(0.68, 0.43, 0.07);
const DUST_AMBER_NEAR = vec3f(0.84, 0.60, 0.14);
const DUST_SPARKLE_CORE = vec3f(0.96, 0.78, 0.26);
const DUST_LIGHT_ACCENT = vec3f(0.20, 0.54, 0.76);
const DUST_LIGHT_EMBER = vec3f(0.70, 0.18, 0.10);
const DUST_SHADOW = vec3f(0.34, 0.20, 0.06);
const DUST_SHADOW_OFFSET = vec2f(0.70, 0.90);
const DUST_SHADOW_ALPHA = 0.16;
const DUST_SHADOW_GROW = 1.4256;  // size_gain 1.32 times shadow_scale 1.08.
const DUST_CORE_GROW = 1.3464;  // size_gain 1.32 times 1.02.

// The agent families in manifest order: codex, antigravity, claude. Each has three tones.
const DUST_HUE_TONES = array<vec3f, 9>(
    vec3f(0.014, 0.38, 0.105), vec3f(0.16, 0.95, 0.17), vec3f(1.02, 1.06, 1.10),
    vec3f(0.016, 0.105, 0.90), vec3f(0.02, 0.50, 1.36), vec3f(0.34, 1.12, 1.46),
    vec3f(0.94, 0.075, 0.012), vec3f(1.35, 0.245, 0.038), vec3f(1.44, 0.66, 0.18));
const DUST_HUE_SPARK = array<vec3f, 3>(
    vec3f(1.10, 1.16, 1.23), vec3f(0.60, 1.08, 1.42), vec3f(1.45, 0.76, 0.34));
const DUST_HUE_BRIDGE = array<vec3f, 3>(
    vec3f(0.00, 0.36, 0.05), vec3f(0.05, 0.10, 0.46), vec3f(0.15, 0.10, 0.00));
// The same families in the light theme, as display colours.
const DUST_HUE_LIGHT = array<vec3f, 9>(
    vec3f(0.02, 0.28, 0.14), vec3f(0.13, 0.55, 0.21), vec3f(0.91, 0.96, 1.00),
    vec3f(0.04, 0.16, 0.54), vec3f(0.04, 0.43, 0.85), vec3f(0.38, 0.86, 1.00),
    vec3f(0.55, 0.12, 0.03), vec3f(0.87, 0.29, 0.08), vec3f(1.00, 0.61, 0.18));
const DUST_HUE_LIGHT_SPARK = array<vec3f, 3>(
    vec3f(0.82, 0.91, 0.99), vec3f(0.45, 0.83, 1.00), vec3f(0.99, 0.73, 0.30));
const DUST_HUE_LIGHT_BRIDGE = array<vec3f, 3>(
    vec3f(0.00, 0.16, 0.03), vec3f(0.02, 0.06, 0.36), vec3f(0.12, 0.08, 0.00));

struct DustOut {
    @builtin(position) position: vec4f,
    @location(0) uv: vec2f,
    @location(1) @interpolate(flat) color: vec3f,
    @location(2) @interpolate(flat) falloff: f32,
    @location(3) @interpolate(flat) world: vec4f,
}

struct PaperOut {
    @builtin(position) position: vec4f,
    @location(0) uv: vec2f,
    @location(1) @interpolate(flat) color: vec3f,
    @location(2) @interpolate(flat) alpha: f32,
    @location(3) @interpolate(flat) world: vec4f,
    @location(4) @interpolate(flat) shadow: f32,
}

struct DustCorner {
    position: vec4f,
    uv: vec2f,
}

// The mix runs in square-root light, so the change spreads evenly across the weight.
// The bridge bows the middle, so gold into a far hue stays clear instead of passing through grey.
fn dust_tint(g: vec3f, h: vec3f, w: f32, br: vec3f) -> vec3f {
    let m = mix(sqrt(max(g, vec3f(0.0))), sqrt(max(h, vec3f(0.0))), w);
    return m * m + w * (1.0 - w) * br;
}

// The light theme's colours are already display values, so this mix is plain.
fn dust_tint_light(g: vec3f, h: vec3f, w: f32, br: vec3f) -> vec3f {
    return mix(g, h, w) + w * (1.0 - w) * br;
}

// One corner of a grain's quad, stretched along its velocity.
fn dust_corner(vertex: u32, centre: vec2f, rad: f32, stretch: f32, vdir: vec2f) -> DustCorner {
    let corner = vec2f(f32(vertex & 1u), f32(vertex >> 1u)) * 2.0 - 1.0;
    let r_maj = rad * (1.0 + stretch);
    let r_min = rad / sqrt(1.0 + 0.50 * stretch);
    let vperp = vec2f(-vdir.y, vdir.x);
    let offs = vdir * (corner.x * (r_maj + 0.5)) + vperp * (corner.y * (r_min + 0.5));
    let clip = (centre + offs) / frame.view.xy * 2.0 - 1.0;
    return DustCorner(vec4f(clip.x, -clip.y, 0.0, 1.0),  // Pixels run y down. Clip space runs y up.
                      vec2f(corner.x * ((r_maj + 0.5) / r_maj), corner.y * ((r_min + 0.5) / r_min)));
}

// The planet and moon surface, WORLD_GLSL. Only one small quad per planet or moon.
fn dust_globe(uv: vec2f, world: vec4f, power_in: f32, light: bool) -> vec4f {
    let z = sqrt(max(0.0, 1.0 - dot(uv, uv)));
    var p = vec3f(uv, z);
    var day = smoothstep(-0.38, 0.94, dot(p, vec3f(-0.50, -0.60, 0.62)));
    // Unroll the axial tilt and pitch before longitude. All the dust stays attached through a full turn.
    let seed = world.y;
    let a = world.z;
    let tilt = world.w;
    let xy = mat2x2f(cos(tilt), -sin(tilt), sin(tilt), cos(tilt)) * p.xy;
    p = vec3f(xy, p.z);
    let yz = mat2x2f(0.917, 0.399, -0.399, 0.917) * p.yz;
    p = vec3f(p.x, yz);
    let xz = mat2x2f(cos(a), sin(a), -sin(a), cos(a)) * p.xz;
    p = vec3f(xz.x, p.y, xz.y);
    var q = p + 0.16 * sin(4.0 * p.yzx + seed + 0.7 * sin(6.0 * p.zxy - seed));
    q += 0.048 * sin(13.0 * q.zxy + seed);
    let field = sin(4.7 * q.x + seed) + cos(4.4 * q.z - seed) + sin(5.6 * q.y + q.x);
    let ridge = sin(14.0 * q.y + 4.0 * q.z + seed + 1.7 * sin(5.0 * q.x));

    // Stagger the grains along each parallel. Fewer grains fit as the parallels narrow at the poles.
    let lat = asin(clamp(p.y, -1.0, 1.0)) * 7.5 + 0.37 * sin(8.0 * q.x + seed + 0.58 * ridge);
    let row = floor(lat + 0.5);
    let count = max(1.0, floor(47.0 * cos(row / 7.5) + 0.5));
    let u = atan2(p.z, p.x) * count / 6.2831853 + 0.618 * row + seed + 0.33 * sin(9.0 * q.z - seed);
    let fu = floor(u);
    let cell = vec2f(fu - count * floor(fu / count), row);  // GLSL mod, which floors. WGSL % truncates.
    var h = fract(cell.xyx * vec3f(0.1031, 0.1030, 0.0973));
    h += dot(h, h.yzx + 33.33);
    let jitter = fract((h.xxy + h.yzz) * h.zyx);
    let d = vec2f(fract(u) - 0.5, lat - row) + 0.41 * (jitter.xy - 0.5);
    var mote = (1.0 - smoothstep(0.0, 0.21, dot(d, d))) * (0.31 + 1.16 * jitter.z);
    // Keep distant grains legible when several land on one pixel.
    mote = mix(0.32, mote, smoothstep(0.0, 0.78, z));

    let family = (i32(world.x) - 1) % 3;
    var cover: f32;
    var tone: f32;
    var crest: f32;
    if (family == 0) {
        let land = field + 0.23 * ridge;
        let cloud = sin(15.0 * p.y + 2.1 * sin(3.0 * p.x + seed) + 2.2 * p.z + 0.6 * ridge);
        crest = smoothstep(0.76, 1.0, cloud) * smoothstep(-0.72, 0.58, sin(5.0 * q.x + seed) + q.z + 0.62 * ridge);
        cover = max(smoothstep(-0.53, 0.07, land), crest);
        tone = 0.22 + 0.74 * smoothstep(-0.32, 1.35, land);
    } else if (family == 1) {
        let wave = sin(12.0 * p.y + 1.45 * field + seed + 0.32 * ridge);
        cover = smoothstep(-0.62, 0.27, wave);
        crest = smoothstep(0.84, 1.18, wave + 0.24 * ridge);
        tone = 0.31 + 0.54 * wave;
    } else {
        let fault = abs(field + 0.43 * ridge);
        let lake = smoothstep(0.38, 1.32, field + 0.26 * ridge);
        crest = 1.0 - smoothstep(0.0, 0.42, fault);
        cover = max(lake, crest);
        tone = 0.32 + 0.61 * lake;
        day = 0.36 + 0.64 * day;
    }
    let i = 3 * family;
    var lo = select(DUST_HUE_TONES[i], DUST_HUE_LIGHT[i], light);
    var mid = select(DUST_HUE_TONES[i + 1], DUST_HUE_LIGHT[i + 1], light);
    var hi = select(DUST_HUE_TONES[i + 2], DUST_HUE_LIGHT[i + 2], light);
    if (world.x > 3.5) {
        lo = select(vec3f(0.64, 0.25, 0.025), DUST_AMBER_FAR, light);
        mid = select(vec3f(1.0, 0.66, 0.13), DUST_AMBER_MID, light);
        hi = select(vec3f(1.0, 0.92, 0.62), DUST_SPARKLE_CORE, light);
    }
    if (light && frame.mode.y < 0.0) {
        // The page mixes its light palette in linear HDR before the final tone pass.
        lo = pow(lo, vec3f(2.2));
        mid = pow(mid, vec3f(2.2));
        hi = pow(hi, vec3f(2.2));
    }
    let color = mix(mix(lo, mid, clamp(tone, 0.0, 1.0)), hi, crest);
    let density = (0.055 + 0.945 * cover) * (0.22 + 0.92 * mote) + 0.29 * crest;
    let power = power_in * smoothstep(0.12, 0.48, z);
    if (light) {
        let alpha = min(0.96, power * density * 1.4);
        return vec4f(color * (0.64 + 0.46 * day) * alpha, alpha);
    }
    return vec4f(color * density * (0.15 + 0.85 * day) * power, 0.0);
}

@vertex
fn dust(@builtin(vertex_index) vertex: u32, @builtin(instance_index) instance: u32) -> DustOut {
    let count = u32(frame.scene.x);
    let slot = instance % count;
    let gid = select(slot, slot - u32(frame.origin.w), slot >= u32(frame.origin.w));
    let spark = instance >= count;
    let g = particles[slot];
    let a0 = g.a0;  // x, y, depth_bright, z_norm
    let a1 = g.a1;  // vx, vy, rad_override, base
    let a2 = g.a2.xyz;  // size, tone, blue rank
    let scale = frame.view.z;
    let now = frame.view.w % DUST_TIME_WRAP;
    let intensity = frame.style.x;
    let share = frame.style.y;
    let grow = frame.style.z;
    let size_k = frame.style.w;
    let err = frame.mode.w;

    var out: DustOut;
    out.world = vec4f(0.0);
    let b = a1.w;
    let d_val = a0.z;
    let hue = min(i32(a2.y) >> 2u, 3);  // 0 for Rook's own gold, else an agent family's tint,
    let hk = select(0.0, fract(a2.y), hue > 0);  // blended in by this weight.
    let hi = max(hue, 1) - 1;
    let is_spark = ((gid * 2654435761u) % 100u) < DUST_SPARK_CUT;
    // The Mac page supplies exact palette slots for its coloured planet grains.
    let pigment = select(-1, i32(g.a2.w) - 1, frame.mode.y < 0.0);
    let planet = pigment >= 0 && pigment < 9;
    if (d_val <= 0.002 || (spark && (!is_spark || a2.z < 0.0 || planet))) {
        out.position = vec4f(-2.0, -2.0, 0.0, 1.0);
        out.uv = vec2f(0.0);
        out.color = vec3f(0.0);
        out.falloff = 0.0;
        return out;
    }
    let zi = clamp(a0.w, -1.0, 1.0);
    let tw = select(1.0, 0.68 + 0.56 * (0.5 + 0.5 * sin(now * 1.55 + f32(gid) * 1.6180339887)), is_spark);
    var rad: f32;
    var col: vec3f;
    var falloff = DUST_GAUSSIAN_K;
    let sp_col = mix(dust_tint(DUST_SPARK, DUST_HUE_SPARK[hi], hk, DUST_HUE_BRIDGE[hi]), DUST_EMBER, err);
    var stretch = 0.0;
    var vdir = vec2f(1.0, 0.0);
    if (a2.z < 0.0) {
        out.world = vec4f(-a2.z, a1.y, a1.x, a0.w);
        rad = a1.z * scale;
        col = vec3f(d_val * intensity);
    } else if (planet) {
        rad = (1.30 + 0.45 * b) * scale;
        let color = select(DUST_HUE_TONES[pigment], pow(DUST_HUE_LIGHT[pigment], vec3f(2.2)), frame.mode.y < -1.0);
        col = mix(color, DUST_EMBER, err) * d_val * intensity * 1.15;
    } else if (spark) {
        rad = 3.5 * scale * min(1.0, size_k);
        col = sp_col * (0.28 * tw * d_val * intensity);
        falloff = DUST_SPARK_K;
    } else {
        let d_nom = (2.70 + 1.55 * b) * grow * size_k * select(1.0, 1.08, is_spark);
        let d_floor = select(2.75, 2.15, zi < -0.15) * min(1.0, size_k);
        rad = select(0.5 * max(d_floor, d_nom * (1.0 + 0.28 * zi)) * scale, a1.z * scale, a1.z > 0.0);
        let norm_b = clamp((b - 0.18) / 0.82, 0.0, 1.0);
        let blue_cut = min(share, 0.02);
        let t = select(i32(a2.y) & 3, 3, a2.z < blue_cut);
        if (is_spark) {
            col = sp_col * ((0.72 + 0.28 * norm_b) * 2.25 * tw * d_val * intensity * DUST_ENERGY_GAIN);
        } else {
            col = mix(DUST_GOLD[t], DUST_EMBER, err);
            if (t < 3 && zi != 0.0) {  // The gold's warmth by depth. A tint keeps its own.
                col.g = clamp(col.g * (1.0 + 0.12 * zi), 0.34, 0.95);
                col.b = clamp(col.b * (1.0 + 0.28 * zi), 0.03, 0.60);
            }
            if (t < 3 && hk > 0.0) {
                col = dust_tint(col, mix(DUST_HUE_TONES[3 * hi + t], DUST_EMBER, err), hk, DUST_HUE_BRIDGE[hi]);
            }
            col *= (0.38 + 0.50 * norm_b) * d_val * intensity * DUST_ENERGY_GAIN;
        }
        if (is_spark || t < 3) {  // The glint, at the manifest's glint_strength of 1.0.
            let h1 = f32((gid * 1597334677u) & 65535u) / 32768.0 - 1.0;
            let h2 = f32((gid * 3812015801u) & 65535u) / 32768.0 - 1.0;
            let nrm = normalize(vec3f(a0.x / 52.0 + 0.55 * h1, a0.y / 52.0 + 0.55 * h2,
                                      max(0.05, 0.65 + 0.55 * zi) + 0.25 * sin(now * 0.9 + f32(gid) * 0.73)));
            let ndh = dot(nrm, vec3f(-0.30, -0.42, 0.856));
            if (ndh > 0.55) {
                let glint_col = mix(dust_tint(vec3f(1.0, 0.84, 0.44), DUST_HUE_SPARK[hi], hk, DUST_HUE_BRIDGE[hi]),
                                    DUST_EMBER, err);
                col += glint_col * (pow(ndh, 20.0) * 1.45 * d_val * intensity * DUST_ENERGY_GAIN);
            }
        }
        let spd = length(a1.xy);
        if (spd > 18.0 && a1.z <= 8.0) {  // The streak, at the manifest's streak_strength of 1.0.
            stretch = min(1.35, (spd - 18.0) / 145.0);
            vdir = a1.xy / spd;
        }
    }
    if (frame.mode.y < -1.0 && a2.z > 1.0 && !spark) {
        rad *= 1.25;
        out.world.w = min(0.72, select(0.6, 0.9, pigment == 2) * d_val * intensity);
    }
    let q = dust_corner(vertex, frame.origin.xy + a0.xy * scale, rad, stretch, vdir);
    out.position = q.position;
    out.uv = q.uv;
    out.color = col;
    out.falloff = falloff;
    return out;
}

@fragment
fn grain(v: DustOut) -> @location(0) vec4f {
    var u2 = dot(v.uv, v.uv);
    if (u2 >= 1.0) {
        discard;
    }
    if (v.world.x > 0.0) {
        return dust_globe(v.uv, v.world, v.color.x, frame.mode.y < -1.0);
    }
    var shadow = 0.0;
    if (v.world.w > 0.0) {
        let offset = v.uv - vec2f(0.16, 0.20);
        shadow = v.world.w * (1.0 - smoothstep(0.04, 0.80, dot(offset, offset)));
        u2 = min(1.0, u2 * 1.5625);
    }
    let w = exp(-v.falloff * u2) * (1.0 - u2);
    return vec4f(v.color * w, shadow);
}

// The light theme: light_mode 2, the shadows, then light_mode 1, the cores, of _draw_soft_light.
// It has no spark pass and no glint. Planets and moons draw in the core pass only.
@vertex
fn paper(@builtin(vertex_index) vertex: u32, @builtin(instance_index) instance: u32) -> PaperOut {
    let count = u32(frame.scene.x);
    let slot = instance % count;
    let gid = select(slot, slot - u32(frame.origin.w), slot >= u32(frame.origin.w));
    let shadow = instance < count;
    let g = particles[slot];
    let a0 = g.a0;  // x, y, depth_bright, z_norm
    let a1 = g.a1;  // vx, vy, rad_override, base
    let a2 = g.a2.xyz;  // size, tone, blue rank
    let scale = frame.view.z;
    let intensity = frame.style.x;
    let grow = frame.style.z;
    let size_k = frame.style.w;
    let err = frame.mode.w;

    var out: PaperOut;
    out.world = vec4f(0.0);
    out.shadow = select(0.0, 1.0, shadow);
    let b = a1.w;
    let d_val = a0.z;
    let hue = min(i32(a2.y) >> 2u, 3);
    let hk = select(0.0, fract(a2.y), hue > 0);
    let hi = max(hue, 1) - 1;
    let is_spark = ((gid * 2654435761u) % 100u) < DUST_SPARK_CUT;
    if (d_val <= 0.002 || (a2.z < 0.0 && shadow)) {
        out.position = vec4f(-2.0, -2.0, 0.0, 1.0);
        out.uv = vec2f(0.0);
        out.color = vec3f(0.0);
        out.alpha = 0.0;
        return out;
    }
    let zi = clamp(a0.w, -1.0, 1.0);
    var rad: f32;
    var col: vec3f;
    var alpha = 1.0;
    var l_off = vec2f(0.0);
    var stretch = 0.0;
    var vdir = vec2f(1.0, 0.0);
    if (a2.z < 0.0) {
        out.world = vec4f(-a2.z, a1.y, a1.x, a0.w);
        rad = a1.z * scale;
        col = vec3f(d_val * intensity);
    } else {
        let d_nom = (2.70 + 1.55 * b) * grow * size_k * select(1.0, 1.08, is_spark);
        let d_floor = select(2.75, 2.15, zi < -0.15) * min(1.0, size_k);
        rad = select(0.5 * max(d_floor, d_nom * (1.0 + 0.28 * zi)) * scale, a1.z * scale, a1.z > 0.0);
        let norm_b = clamp((b - 0.18) / 0.82, 0.0, 1.0);
        let t = i32(a2.y) & 3;  // The light theme draws no blue share.
        let d_cl = clamp(d_val, 0.25, 1.35) * intensity;
        if (shadow) {  // The warm chestnut drop shadow.
            rad *= DUST_SHADOW_GROW;
            alpha = min(0.28, DUST_SHADOW_ALPHA * (0.55 + 0.45 * norm_b) * min(1.15, d_cl));
            col = mix(DUST_SHADOW, 0.75 * DUST_HUE_LIGHT[3 * hi], hk);
            l_off = DUST_SHADOW_OFFSET * scale;
        } else {
            rad *= DUST_CORE_GROW;
            alpha = clamp((0.58 + 0.38 * norm_b + select(0.0, 0.18, is_spark)) * min(1.25, 0.55 + 0.55 * d_cl),
                          0.0, 0.98);
            if (t == 3) {
                col = DUST_LIGHT_ACCENT;
            } else if (is_spark) {
                col = dust_tint_light(DUST_SPARKLE_CORE, DUST_HUE_LIGHT_SPARK[hi], hk, DUST_HUE_LIGHT_BRIDGE[hi]);
            } else {
                var u_z = clamp(0.5 + 0.45 * zi + 0.12 * (f32(t) - 1.0), 0.0, 1.0);
                var c_far = DUST_AMBER_FAR;
                var c_mid = DUST_AMBER_MID;
                var c_near = DUST_AMBER_NEAR;
                if (hk > 0.0) {
                    u_z = mix(u_z, f32(t) * 0.5, hk);
                    c_far = dust_tint_light(c_far, DUST_HUE_LIGHT[3 * hi], hk, DUST_HUE_LIGHT_BRIDGE[hi]);
                    c_mid = dust_tint_light(c_mid, DUST_HUE_LIGHT[3 * hi + 1], hk, DUST_HUE_LIGHT_BRIDGE[hi]);
                    c_near = dust_tint_light(c_near, DUST_HUE_LIGHT[3 * hi + 2], hk, DUST_HUE_LIGHT_BRIDGE[hi]);
                }
                col = select(mix(c_mid, c_near, (u_z - 0.5) * 2.0), mix(c_far, c_mid, u_z * 2.0), u_z < 0.5);
            }
            // Silver shadows between the white grains keep the shell legible on paper.
            if (hue == 1 && t == 2 && hk > 0.99) {
                col = mix(vec3f(0.19, 0.32, 0.39), col, smoothstep(0.42, 0.83, b));
            }
            col = mix(col, DUST_LIGHT_EMBER, err);
        }
        let spd = length(a1.xy);
        if (spd > 18.0 && a1.z <= 8.0) {
            stretch = min(1.35, (spd - 18.0) / 145.0);
            vdir = a1.xy / spd;
        }
    }
    let q = dust_corner(vertex, frame.origin.xy + a0.xy * scale + l_off, rad, stretch, vdir);
    out.position = q.position;
    out.uv = q.uv;
    out.color = col;
    out.alpha = alpha;
    return out;
}

@fragment
fn ink(v: PaperOut) -> @location(0) vec4f {
    let u2 = dot(v.uv, v.uv);
    if (u2 >= 1.0) {
        discard;
    }
    if (v.world.x > 0.0) {
        return dust_globe(v.uv, v.world, v.color.x, true);
    }
    let w = select(exp(-DUST_GAUSSIAN_K * u2) * (1.0 - u2), (1.0 - u2) * (1.0 - u2), v.shadow > 0.5);
    let a = clamp(v.alpha * w, 0.0, 1.0);
    return vec4f(v.color * a, a);
}
