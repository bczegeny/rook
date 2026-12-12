// Dark HDR soft grains, ported from _build_soft_shaders in desktop/overlay.py at 306e50bc.
// The colours and sizes come from the look section of themes/devs/manifest.json.
// The host supplies `particles` and `frame`. Draw a 4-vertex triangle strip with count + 640 instances.
// Instances from count upward draw the spark pass. The output is linear HDR for additive blending.

const DUST_TIME_WRAP = 125.66370614359172;  // 40 pi: twinkle at 1.55 and glint at 0.90 both loop here.
const DUST_SPARK_CUT = 12u;  // sparkle_fraction 0.12 as a percentage.
const DUST_GAUSSIAN_K = 3.95;
const DUST_SPARK_K = 3.4;
const DUST_ENERGY_GAIN = 1.22;

// Rook's gold tones 0 to 2, then the blue accent as tone 3.
const DUST_GOLD = array<vec3f, 4>(
    vec3f(1.0, 0.50, 0.05), vec3f(1.0, 0.66, 0.13), vec3f(1.0, 0.80, 0.28), vec3f(0.80, 0.96, 1.0));
const DUST_SPARK = vec3f(1.0, 0.92, 0.62);

// The agent families in manifest order: codex, antigravity, claude. Each has three tones.
const DUST_HUE_TONES = array<vec3f, 9>(
    vec3f(0.014, 0.38, 0.105), vec3f(0.16, 0.95, 0.17), vec3f(1.02, 1.06, 1.10),
    vec3f(0.016, 0.105, 0.90), vec3f(0.02, 0.50, 1.36), vec3f(0.34, 1.12, 1.46),
    vec3f(0.94, 0.075, 0.012), vec3f(1.35, 0.245, 0.038), vec3f(1.44, 0.66, 0.18));
const DUST_HUE_SPARK = array<vec3f, 3>(
    vec3f(1.10, 1.16, 1.23), vec3f(0.60, 1.08, 1.42), vec3f(1.45, 0.76, 0.34));
const DUST_HUE_BRIDGE = array<vec3f, 3>(
    vec3f(0.00, 0.36, 0.05), vec3f(0.05, 0.10, 0.46), vec3f(0.15, 0.10, 0.00));

struct DustOut {
    @builtin(position) position: vec4f,
    @location(0) uv: vec2f,
    @location(1) @interpolate(flat) color: vec3f,
    @location(2) @interpolate(flat) falloff: f32,
    @location(3) @interpolate(flat) world: vec4f,
}

// The mix runs in square-root light, so the change spreads evenly across the weight.
// The bridge bows the middle, so gold into a far hue stays clear instead of passing through grey.
fn dust_tint(g: vec3f, h: vec3f, w: f32, br: vec3f) -> vec3f {
    let m = mix(sqrt(max(g, vec3f(0.0))), sqrt(max(h, vec3f(0.0))), w);
    return m * m + w * (1.0 - w) * br;
}

// The planet and moon surface, the dark branch of WORLD_GLSL. Only one small quad per planet or moon.
fn dust_globe(uv: vec2f, world: vec4f, power_in: f32) -> vec4f {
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
    var lo = DUST_HUE_TONES[i];
    var mid = DUST_HUE_TONES[i + 1];
    var hi = DUST_HUE_TONES[i + 2];
    if (world.x > 3.5) {
        lo = vec3f(0.64, 0.25, 0.025);
        mid = vec3f(1.0, 0.66, 0.13);
        hi = vec3f(1.0, 0.92, 0.62);
    }
    let color = mix(mix(lo, mid, clamp(tone, 0.0, 1.0)), hi, crest);
    let density = (0.055 + 0.945 * cover) * (0.22 + 0.92 * mote) + 0.29 * crest;
    let power = power_in * smoothstep(0.12, 0.48, z);
    return vec4f(color * density * (0.15 + 0.85 * day) * power, 0.0);
}

@vertex
fn dust(@builtin(vertex_index) vertex: u32, @builtin(instance_index) instance: u32) -> DustOut {
    let count = u32(frame.scene.x);
    let slot = instance % count;
    let gid = select(slot, slot - 640u, slot >= 640u);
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

    var out: DustOut;
    out.world = vec4f(0.0);
    let b = a1.w;
    let d_val = a0.z;
    let hue = min(i32(a2.y) >> 2u, 3);  // 0 for Rook's own gold, else an agent family's tint,
    let hk = select(0.0, fract(a2.y), hue > 0);  // blended in by this weight.
    let hi = max(hue, 1) - 1;
    let is_spark = ((gid * 2654435761u) % 100u) < DUST_SPARK_CUT;
    if (d_val <= 0.002 || (spark && (!is_spark || a2.z < 0.0))) {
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
    let sp_col = dust_tint(DUST_SPARK, DUST_HUE_SPARK[hi], hk, DUST_HUE_BRIDGE[hi]);
    var stretch = 0.0;
    var vdir = vec2f(1.0, 0.0);
    if (a2.z < 0.0) {
        out.world = vec4f(-a2.z, a1.y, a1.x, a0.w);
        rad = a1.z * scale;
        col = vec3f(d_val * intensity);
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
            col = DUST_GOLD[t];
            if (t < 3 && zi != 0.0) {  // The gold's warmth by depth. A tint keeps its own.
                col.g = clamp(col.g * (1.0 + 0.12 * zi), 0.34, 0.95);
                col.b = clamp(col.b * (1.0 + 0.28 * zi), 0.03, 0.60);
            }
            if (t < 3 && hk > 0.0) {
                col = dust_tint(col, DUST_HUE_TONES[3 * hi + t], hk, DUST_HUE_BRIDGE[hi]);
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
                let glint_col = dust_tint(vec3f(1.0, 0.84, 0.44), DUST_HUE_SPARK[hi], hk, DUST_HUE_BRIDGE[hi]);
                col += glint_col * (pow(ndh, 20.0) * 1.45 * d_val * intensity * DUST_ENERGY_GAIN);
            }
        }
        let spd = length(a1.xy);
        if (spd > 18.0 && a1.z <= 8.0) {  // The streak, at the manifest's streak_strength of 1.0.
            stretch = min(1.35, (spd - 18.0) / 145.0);
            vdir = a1.xy / spd;
        }
    }
    let corner = vec2f(f32(vertex & 1u), f32(vertex >> 1u)) * 2.0 - 1.0;
    let centre = frame.origin.xy + a0.xy * scale;
    let r_maj = rad * (1.0 + stretch);
    let r_min = rad / sqrt(1.0 + 0.50 * stretch);
    let vperp = vec2f(-vdir.y, vdir.x);
    let offs = vdir * (corner.x * (r_maj + 0.5)) + vperp * (corner.y * (r_min + 0.5));
    let clip = (centre + offs) / frame.view.xy * 2.0 - 1.0;
    out.position = vec4f(clip.x, -clip.y, 0.0, 1.0);  // Pixels run y down. Clip space runs y up.
    out.uv = vec2f(corner.x * ((r_maj + 0.5) / r_maj), corner.y * ((r_min + 0.5) / r_min));
    out.color = col;
    out.falloff = falloff;
    return out;
}

@fragment
fn grain(v: DustOut) -> @location(0) vec4f {
    let u2 = dot(v.uv, v.uv);
    if (u2 >= 1.0) {
        discard;
    }
    if (v.world.x > 0.0) {
        return dust_globe(v.uv, v.world, v.color.x);
    }
    let w = exp(-v.falloff * u2) * (1.0 - u2);
    return vec4f(v.color * w, 0.0);
}
