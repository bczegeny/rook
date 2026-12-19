// Soft grains, ported from _build_soft_shaders and WORLD_GLSL in desktop/overlay.py at 306e50bc.
// The colours and sizes come from the look section of themes/devs/manifest.json.
// Both themes draw a 4-vertex triangle strip.
// icon.mode.w is the error amount, 0 to 1. It turns the grains toward ember in both themes.
// Dark, dust and grain: count + 640 instances. Instances from count upward draw the spark pass.
// The dark output is linear HDR for additive blending.
// Light, paper and ink: 2 * count instances, in order. Instances 0 to count - 1 draw the shadows.
// Instances count to 2 * count - 1 draw the cores. The light output is display colour, premultiplied, for over.

const DUST_TIME_WRAP = 125.66370614359172;  // 40 pi: twinkle at 1.55 and glint at 0.90 both loop here.
struct Look {
    gold: array<vec4f,4>, ember: vec4f, spark: vec4f,
    far: vec4f, mid: vec4f, near: vec4f, core: vec4f, accent: vec4f, shadow: vec4f,
    hues: array<vec4f,9>, paper_hues: array<vec4f,9>,
    sparks: array<vec4f,3>, paper_sparks: array<vec4f,3>,
    bridge: array<vec4f,3>, paper_bridge: array<vec4f,3>,
    // The spare channels hold the two shadow offsets.
    tint: vec4f, highlight: vec4f, sprite: vec4f, falloff: vec4f,
    energy: vec4f, bloom: vec4f, tone: vec4f, effects: vec4f, paper: vec4f,
}
@group(0) @binding(12) var<uniform> look: Look;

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
    let clip = (centre + offs) / viewport.rect.zw * 2.0 - 1.0;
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
    var lo = select(look.hues[i].rgb, look.paper_hues[i].rgb, light);
    var mid = select(look.hues[i + 1].rgb, look.paper_hues[i + 1].rgb, light);
    var hi = select(look.hues[i + 2].rgb, look.paper_hues[i + 2].rgb, light);
    if (world.x > 3.5) {
        lo = select(look.gold[0].rgb * vec3f(0.64,0.5,0.5), look.far.rgb, light);
        mid = select(look.gold[1].rgb, look.mid.rgb, light);
        hi = select(look.spark.rgb, look.core.rgb, light);
    }
    let color = mix(mix(lo, mid, clamp(tone, 0.0, 1.0)), hi, crest);
    let density = (0.055 + 0.945 * cover) * (0.22 + 0.92 * mote) + 0.29 * crest;
    let power = power_in * smoothstep(0.12, 0.48, z);
    if (light) {
        let alpha = min(0.96, power * density * 1.4);
        return vec4f(saturate(color * (0.64 + 0.46 * day)) * alpha, alpha);
    }
    return vec4f(color * density * (0.15 + 0.85 * day) * power, 0.0);
}

@vertex
fn dust(@builtin(vertex_index) vertex: u32, @builtin(instance_index) instance: u32) -> DustOut {
    let count = viewport.count;
    let slot = instance % count;
    let gid = select(slot, slot - icon.active_count, slot >= icon.active_count);
    let spark = instance >= count;
    let g = particles[slot];
    let a0 = g.a0;  // x, y, depth_bright, z_norm
    let a1 = g.a1;  // vx, vy, rad_override, base
    let a2 = g.a2.xyz;  // size, tone, blue rank
    if (loop_style() == 8u) {
        return koi_dust(vertex, slot, spark, g);
    }
    if (loop_style() == 6u && slot < min(640u, icon.active_count) && a1.z > 0.0 && a2.z >= 0.0) {
        return lit_dust(vertex, gid, spark, g);
    }
    let scale = viewport.scale;
    let now = viewport.dust_time % DUST_TIME_WRAP;
    let intensity = icon.style.x;
    let share = icon.style.y;
    let grow = icon.style.z;
    let size_k = icon.style.w;
    let err = icon.mode.w;

    var out: DustOut;
    out.world = vec4f(0.0);
    let b = a1.w;
    let d_val = a0.z;
    let hue = min(i32(a2.y) >> 2u, 3);  // 0 for Rook's own gold, else an agent family's tint,
    let hk = select(0.0, fract(a2.y), hue > 0);  // blended in by this weight.
    let hi = max(hue, 1) - 1;
    let is_spark = ((gid * 2654435761u) % 100u) < u32(round(100.0*look.falloff.z));
    if (d_val <= 0.002 || (spark && (!is_spark || a2.z < 0.0))) {
        out.position = vec4f(-2.0, -2.0, 0.0, 1.0);
        out.uv = vec2f(0.0);
        out.color = vec3f(0.0);
        out.falloff = 0.0;
        return out;
    }
    let zi = clamp(a0.w, -1.0, 1.0);
    let tw = select(1.0, 0.68 + 0.56 * (0.5 + 0.5 * sin(now * look.energy.x + f32(gid) * 1.6180339887)), is_spark);
    var rad: f32;
    var col: vec3f;
    var falloff = look.falloff.x;
    let sp_col = mix(dust_tint(look.spark.rgb, look.sparks[hi].rgb, hk, look.bridge[hi].rgb), look.ember.rgb, err);
    var stretch = 0.0;
    var vdir = vec2f(1.0, 0.0);
    if (a2.z < 0.0) {
        out.world = vec4f(-a2.z, a1.y, a1.x, a0.w);
        rad = a1.z * scale;
        col = vec3f(d_val * intensity);
    } else if (spark) {
        rad = look.energy.w * scale * min(1.0, size_k);
        col = sp_col * (0.28 * tw * d_val * intensity);
        falloff = look.falloff.y;
    } else {
        let d_nom = (look.sprite.x + look.sprite.y * b) * grow * size_k * select(1.0, 1.08, is_spark);
        let d_floor = select(look.sprite.z, look.sprite.w, zi < -0.15) * min(1.0, size_k);
        rad = select(0.5 * max(d_floor, d_nom * (1.0 + look.energy.z * zi)) * scale, a1.z * scale, a1.z > 0.0);
        let norm_b = clamp((b - 0.18) / 0.82, 0.0, 1.0);
        let blue_cut = min(share, look.tone.z);
        let t = select(i32(a2.y) & 3, 3, a2.z < blue_cut);
        if (is_spark) {
            col = sp_col * ((0.72 + 0.28 * norm_b) * look.falloff.w * tw * d_val * intensity * look.energy.y);
        } else {
            col = mix(look.gold[t].rgb, look.ember.rgb, err);
            if (t < 3 && zi != 0.0) {  // The gold's warmth by depth. A tint keeps its own.
                col.g = clamp(col.g * (1.0 + 0.12 * zi), 0.34, 0.95);
                col.b = clamp(col.b * (1.0 + 0.28 * zi), 0.03, 0.60);
            }
            if (t < 3 && hk > 0.0) {
                col = dust_tint(col, mix(look.hues[3 * hi + t].rgb, look.ember.rgb, err), hk, look.bridge[hi].rgb);
            }
            col *= (0.38 + 0.50 * norm_b) * d_val * intensity * look.energy.y;
        }
        if (is_spark || t < 3) {
            let h1 = f32((gid * 1597334677u) & 65535u) / 32768.0 - 1.0;
            let h2 = f32((gid * 3812015801u) & 65535u) / 32768.0 - 1.0;
            let nrm = normalize(vec3f(a0.x / 52.0 + 0.55 * h1, a0.y / 52.0 + 0.55 * h2,
                                      max(0.05, 0.65 + 0.55 * zi) + 0.25 * sin(now * 0.9 + f32(gid) * 0.73)));
            let ndh = dot(nrm, vec3f(-0.30, -0.42, 0.856));
            if (ndh > 0.55) {
                let glint_col = mix(dust_tint(vec3f(1.0, 0.84, 0.44), look.sparks[hi].rgb, hk, look.bridge[hi].rgb),
                                    look.ember.rgb, err);
                col += glint_col * (pow(ndh, 20.0) * 1.45 * look.effects.x * d_val * intensity * look.energy.y);
            }
        }
        let spd = length(a1.xy);
        // A carried grain moves mostly by the window's motion, not its own on screen, so it stays a crisp dot.
        if (spd > 18.0 && a1.z <= 8.0 && all(icon.carry == vec4f(0.0))) {
            stretch = look.effects.y * min(1.35, (spd - 18.0) / 145.0);
            vdir = a1.xy / spd;
        }
    }
    let q = dust_corner(vertex, (viewport.origin * viewport.scale) + a0.xy * scale, rad, stretch, vdir);
    out.position = q.position;
    out.uv = q.uv;
    out.color = icon_color(slot, a0.xy, col);
    out.falloff = falloff;
    return out;
}

@fragment
fn grain(v: DustOut) -> @location(0) vec4f {
    var u2 = dot(v.uv, v.uv);
    if (u2 >= 1.0) {
        discard;
    }
    if (v.world.x < 0.0) { return lit_grain(v); }
    if (v.world.x > 0.0) {
        return dust_globe(v.uv, v.world, v.color.x, false);
    }
    let glow = exp(-v.falloff * u2);
    let core = select(glow, 0.56 * glow + 1.85 * glow * glow * glow * glow * glow, v.world.y > 0.5);
    return vec4f(v.color * (core * (1.0 - u2)), 0.0);
}

// Dedicated Koi Pond dark-mode grain shader matching the eight locked C++ studies.
// Devs never enters this path (loop_style() == 8u is exclusive to choreography "koi_pond").
fn koi_dust(vertex: u32, slot: u32, spark: bool, g: Particle) -> DustOut {
    var out: DustOut;
    out.world = vec4f(0.0);
    let a0 = g.a0;  // x, y, d, z
    let a1 = g.a1;  // vx, vy, rad_scale, salt_b
    let a2 = g.a2;  // stone_or_crest, tone_or_family, mode_flags, shade
    let mode_raw = i32(round(a2.z));
    let base_mode = mode_raw & 7;
    let is_agent = slot >= icon.active_count;
    let gid = select(slot, slot - icon.active_count, is_agent);
    let is_spark = select(
        ((slot * 2654435761u) % 100u) < u32(round(100.0 * look.falloff.z)),
        (mode_raw & 8) != 0,
        is_agent
    );
    let d_val = a0.z;
    if (d_val <= 0.002 || (spark && !is_spark)) {
        out.position = vec4f(-2.0, -2.0, 0.0, 1.0);
        out.uv = vec2f(0.0);
        out.color = vec3f(0.0);
        out.falloff = 0.0;
        return out;
    }
    let scale = viewport.scale;
    let now = select(viewport.dust_time % DUST_TIME_WRAP, 0.0, viewport.reduced_motion != 0u);
    let zi = clamp(a0.w, -1.0, 1.0);
    let b = a1.w;
    let nb = clamp((b - 0.18) / 0.82, 0.0, 1.0);
    let tw = select(1.0, 0.68 + 0.56 * (0.5 + 0.5 * sin(now * look.energy.x + f32(gid) * 1.6180339887)), is_spark);
    let err = select(icon.mode.w, 0.0, is_agent);
    let dark = clamp(a2.w, 0.0, 1.0);
    let hue = min(i32(a2.y) >> 2u, 3);
    let hk = select(0.0, fract(a2.y), hue > 0);
    let hi = max(hue, 1) - 1;
    var sp_col = mix(dust_tint(look.spark.rgb, look.sparks[hi].rgb, hk, look.bridge[hi].rgb), look.ember.rgb, err);
    sp_col = vec3f(sp_col.r, sp_col.g * (1.0 - 0.82 * dark), sp_col.b * (1.0 - 0.70 * dark));
    if (base_mode == 2) {
        sp_col = vec3f(1.0, 0.42, 0.14);
    }
    var rad: f32;
    var col: vec3f;
    var falloff = look.falloff.x;
    var stretch = 0.0;
    var vdir = vec2f(1.0, 0.0);
    if (spark) {
        rad = look.energy.w * scale;
        col = sp_col * (0.28 * tw * d_val);
        falloff = look.falloff.y;
    } else {
        let d_nom = (look.sprite.x + look.sprite.y * b) * select(1.0, 1.08, is_spark);
        let d_floor = select(look.sprite.z, look.sprite.w, zi < -0.15);
        rad = 0.5 * max(d_floor, d_nom * (1.0 + look.energy.z * zi)) * scale * max(a1.z, 0.01);
        let t = i32(a2.y) & 3;
        if (is_spark) {
            col = sp_col * ((0.72 + 0.28 * nb) * look.falloff.w * tw * d_val * look.energy.y);
        } else {
            col = mix(look.gold[t].rgb, look.ember.rgb, err);
            col = vec3f(col.r, col.g * (1.0 - 0.82 * dark), col.b * (1.0 - 0.70 * dark));
            if (t < 3) {
                let gmin = select(0.34, 0.016, err > 0.01 || dark > 0.01);
                let bmin = select(0.03, 0.006, err > 0.01 || dark > 0.01);
                col.g = clamp(col.g * (1.0 + 0.12 * zi), gmin, 0.95);
                col.b = clamp(col.b * (1.0 + 0.28 * zi), bmin, 0.60);
            }
            if (t < 3 && hk > 0.0) {
                col = dust_tint(col, look.hues[3 * hi + t].rgb, hk, look.bridge[hi].rgb);
            }
            col *= (0.38 + 0.50 * nb) * d_val * look.energy.y;
        }
        let h1 = f32((gid * 1597334677u) & 65535u) / 32768.0 - 1.0;
        let h2 = f32((gid * 3812015801u) & 65535u) / 32768.0 - 1.0;
        let nrm = normalize(vec3f(a0.x / 52.0 + 0.55 * h1, a0.y / 52.0 + 0.55 * h2,
                                  max(0.05, 0.65 + 0.55 * zi) + 0.25 * sin(now * 0.9 + f32(gid) * 0.73)));
        let ndh = dot(nrm, vec3f(-0.30, -0.42, 0.856));
        if (ndh > 0.55) {
            var gc = mix(dust_tint(vec3f(1.0, 0.87, 0.55), look.sparks[hi].rgb, hk, look.bridge[hi].rgb),
                         look.ember.rgb, err);
            gc = vec3f(gc.r, gc.g * (1.0 - 0.82 * dark), gc.b * (1.0 - 0.70 * dark));
            col += gc * (pow(ndh, 20.0) * 1.45 * look.effects.x * d_val * look.energy.y);
        }
        if (a2.x < -0.001) {
            let cw = -a2.x;
            let dl = max(length(a1.xy), 0.0001);
            vdir = a1.xy / dl;
            stretch = 2.32 * cw;
            col *= 1.0 / (1.0 + 1.12 * cw);
        } else {
            let spd = length(a1.xy);
            if (spd > 18.0 && all(icon.carry == vec4f(0.0))) {
                stretch = look.effects.y * min(1.35, (spd - 18.0) / 145.0);
                vdir = a1.xy / spd;
            }
            if (base_mode == 3 && stretch > 0.0) {
                rad *= 1.0 - 0.16 * stretch;
                stretch *= 0.83;
            }
            if (base_mode == 4) {
                stretch *= 0.64;
            }
            if (a2.x > 0.001) {
                let st = a2.x;
                rad *= 1.0 - 0.24 * st;
                stretch *= 1.0 - 0.59 * st;
                col *= 1.0 + 0.42 * st;
                col.g *= 1.0 + 0.045 * st;
                col.b *= 1.0 + 0.48 * st;
            }
        }
        if (base_mode == 1) {
            out.world.y = 1.0;
        }
    }
    let q = dust_corner(vertex, (viewport.origin * viewport.scale) + a0.xy * scale, rad, stretch, vdir);
    out.position = q.position;
    out.uv = q.uv;
    out.color = icon_color(slot, a0.xy, col);
    out.falloff = falloff;
    return out;
}

// The light theme: light_mode 2, the shadows, then light_mode 1, the cores, of _draw_soft_light.
// It has no spark pass and no glint. Planets and moons draw in the core pass only.
@vertex
fn paper(@builtin(vertex_index) vertex: u32, @builtin(instance_index) instance: u32) -> PaperOut {
    let count = viewport.count;
    let slot = instance % count;
    let gid = select(slot, slot - icon.active_count, slot >= icon.active_count);
    let shadow = instance < count;
    let g = particles[slot];
    let a0 = g.a0;  // x, y, depth_bright, z_norm
    let a1 = g.a1;  // vx, vy, rad_override, base
    let a2 = g.a2.xyz;  // size, tone, blue rank
    if (loop_style() == 6u && slot < min(640u, icon.active_count) && a1.z > 0.0 && a2.z >= 0.0) {
        return lit_paper(vertex, gid, shadow, g);
    }
    let scale = viewport.scale;
    let intensity = icon.style.x;
    let grow = icon.style.z;
    let size_k = icon.style.w;
    let err = icon.mode.w;

    var out: PaperOut;
    out.world = vec4f(0.0);
    out.shadow = select(0.0, 1.0, shadow);
    let b = a1.w;
    let d_val = a0.z;
    let hue = min(i32(a2.y) >> 2u, 3);
    let hk = select(0.0, fract(a2.y), hue > 0);
    let hi = max(hue, 1) - 1;
    let is_spark = ((gid * 2654435761u) % 100u) < u32(round(100.0*look.falloff.z));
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
        let d_nom = (look.sprite.x + look.sprite.y * b) * grow * size_k * select(1.0, 1.08, is_spark);
        let d_floor = select(look.sprite.z, look.sprite.w, zi < -0.15) * min(1.0, size_k);
        rad = select(0.5 * max(d_floor, d_nom * (1.0 + look.energy.z * zi)) * scale, a1.z * scale, a1.z > 0.0);
        let norm_b = clamp((b - 0.18) / 0.82, 0.0, 1.0);
        let t = i32(a2.y) & 3;  // The light theme draws no blue share.
        let d_cl = clamp(d_val, 0.25, 1.35) * intensity;
        if (shadow) {  // The warm chestnut drop shadow.
            rad *= look.paper.x * look.paper.y;
            alpha = min(0.28, look.paper.z * (0.55 + 0.45 * norm_b) * min(1.15, d_cl));
            col = mix(look.shadow.rgb, 0.75 * look.paper_hues[3 * hi].rgb, hk);
            l_off = vec2f(look.tint.w,look.highlight.w) * scale;
        } else {
            rad *= look.paper.x * 1.02;
            alpha = clamp((0.58 + 0.38 * norm_b + select(0.0, 0.18, is_spark)) * min(1.25, 0.55 + 0.55 * d_cl),
                          0.0, 0.98);
            if (t == 3) {
                col = look.accent.rgb;
            } else if (is_spark) {
                col = dust_tint_light(look.core.rgb, look.paper_sparks[hi].rgb, hk, look.paper_bridge[hi].rgb);
            } else {
                var u_z = clamp(0.5 + 0.45 * zi + 0.12 * (f32(t) - 1.0), 0.0, 1.0);
                var c_far = look.far.rgb;
                var c_mid = look.mid.rgb;
                var c_near = look.near.rgb;
                if (hk > 0.0) {
                    u_z = mix(u_z, f32(t) * 0.5, hk);
                    c_far = dust_tint_light(c_far, look.paper_hues[3 * hi].rgb, hk, look.paper_bridge[hi].rgb);
                    c_mid = dust_tint_light(c_mid, look.paper_hues[3 * hi + 1].rgb, hk, look.paper_bridge[hi].rgb);
                    c_near = dust_tint_light(c_near, look.paper_hues[3 * hi + 2].rgb, hk, look.paper_bridge[hi].rgb);
                }
                col = select(mix(c_mid, c_near, (u_z - 0.5) * 2.0), mix(c_far, c_mid, u_z * 2.0), u_z < 0.5);
            }
            // Silver shadows between the white grains keep the shell legible on paper.
            if (hue == 1 && t == 2 && hk > 0.99) {
                col = mix(vec3f(0.19, 0.32, 0.39), col, smoothstep(0.42, 0.83, b));
            }
            col = mix(col, vec3f(0.70,0.18,0.10), err);
        }
        let spd = length(a1.xy);
        // A carried grain moves mostly by the window's motion, not its own on screen, so it stays a crisp dot.
        if (spd > 18.0 && a1.z <= 8.0 && all(icon.carry == vec4f(0.0))) {
            stretch = look.effects.y * min(1.35, (spd - 18.0) / 145.0);
            vdir = a1.xy / spd;
        }
    }
    let q = dust_corner(vertex, (viewport.origin * viewport.scale) + a0.xy * scale + l_off, rad, stretch, vdir);
    out.position = q.position;
    out.uv = q.uv;
    out.color = col;
    if !shadow { out.color = icon_color(slot, a0.xy, col); }
    out.alpha = alpha;
    return out;
}

@fragment
fn ink(v: PaperOut) -> @location(0) vec4f {
    let u2 = dot(v.uv, v.uv);
    if (u2 >= 1.0) {
        discard;
    }
    if (v.world.x < 0.0) { return lit_ink(v); }
    if (v.world.x > 0.0) {
        return dust_globe(v.uv, v.world, v.color.x, true);
    }
    let w = select(exp(-look.falloff.x * u2) * (1.0 - u2), (1.0 - u2) * (1.0 - u2), v.shadow > 0.5);
    let a = clamp(v.alpha * w, 0.0, 1.0);
    return vec4f(saturate(v.color) * a, a);
}

// Style e, classic lit. Classic's grains, sizes, twinkle and sparks, shaded by the sun that lit_loop puts in a1.z.
// A grain is bronze in shadow, its own gold in sun and champagne at the peak. Each core is a small bead lit from
// the sun's side, tighter than classic's, so it reads crisp at 1x. The back strand is a touch smaller and cooler.
// world.x = -1 marks a lit grain. world.zw is the sun's direction in the grain's own uv frame.
fn lit_dust(vertex: u32, gid: u32, spark: bool, g: Particle) -> DustOut {
    var out: DustOut;
    let scale = viewport.scale;
    let now = viewport.dust_time % DUST_TIME_WRAP;
    let size_k = icon.style.w;
    let err = icon.mode.w;
    let e = g.a0.z*icon.style.x;
    let zi = clamp(g.a0.w, -1.0, 1.0);
    let sun = clamp(g.a1.z - 1.0, 0.0, 1.0);
    let norm_b = clamp((g.a1.w - 0.18)/0.82, 0.0, 1.0);
    let hue = min(i32(g.a2.y) >> 2u, 3);
    let hk = select(0.0, fract(g.a2.y), hue > 0);
    let hi = max(hue, 1) - 1;
    let is_spark = ((gid*2654435761u) % 100u) < u32(round(100.0*look.falloff.z));
    if (g.a0.z <= 0.002 || (spark && !is_spark)) {
        out.position = vec4f(-2.0, -2.0, 0.0, 1.0);
        return out;
    }
    let tw = select(1.0, 0.68 + 0.56*(0.5 + 0.5*sin(now*look.energy.x + f32(gid)*1.6180339887)), is_spark);
    let sp_col = mix(dust_tint(look.spark.rgb, look.sparks[hi].rgb, hk, look.bridge[hi].rgb), look.ember.rgb, err);
    let d_nom = (look.sprite.x + look.sprite.y*g.a1.w)*icon.style.z*size_k*select(1.0, 1.08, is_spark);
    let d_floor = select(look.sprite.z, look.sprite.w, zi < -0.15)*min(1.0, size_k);
    var rad = 0.5*max(d_floor, d_nom)*(1.0 + 0.08*zi)*scale;
    var col: vec3f;
    var falloff = look.falloff.x;
    if (spark) {
        // Classic's spark halo, a little tighter. It follows the grain's light.
        rad = 0.8*look.energy.w*scale*min(1.0, size_k);
        col = sp_col*(0.3*tw*e);
        falloff = look.falloff.y;
    } else {
        let t = min(i32(g.a2.y) & 3, 2);
        var gold = mix(look.gold[0].rgb*vec3f(0.95, 0.78, 0.7), look.gold[t].rgb, mix(0.35, 1.0, smoothstep(0.0, 0.55, sun)));
        gold = mix(gold, look.gold[2].rgb, 0.5*smoothstep(0.6, 1.0, sun));
        if (hk > 0.0) { gold = dust_tint(gold, look.hues[3*hi + t].rgb, hk, look.bridge[hi].rgb); }
        let cool = 0.12*(1.0 - smoothstep(-0.8, 0.0, zi));
        gold = mix(gold, vec3f(dot(gold, vec3f(0.3, 0.55, 0.15)))*vec3f(0.95, 0.97, 1.0), cool);
        col = mix(gold, look.ember.rgb, err);
        if (is_spark) {
            col = mix(col, sp_col, 0.75 + 0.25*sun)*((0.72 + 0.28*norm_b)*look.falloff.w*tw*e*look.energy.y);
        } else {
            col *= 1.45*(0.38 + 0.50*norm_b)*e*look.energy.y;
        }
        // The core is a lit bead, tighter than classic's soft sprite. Near a pixel wide it spreads to a pixel's
        // footprint and gives up some light, so it does not strobe at 1x.
        let r = sqrt(0.5*rad*rad + 0.9);
        col *= 0.57*rad/r;
        rad = r;
        // Classic's glint, only where the sun reaches.
        let h1 = f32((gid*1597334677u) & 65535u)/32768.0 - 1.0;
        let h2 = f32((gid*3812015801u) & 65535u)/32768.0 - 1.0;
        let nrm = normalize(vec3f(g.a0.x/52.0 + 0.55*h1, g.a0.y/52.0 + 0.55*h2,
                                  0.65 + 0.25*sin(now*0.9 + f32(gid)*0.73)));
        let ndh = dot(nrm, vec3f(-0.30, -0.42, 0.856));
        if (ndh > 0.55) {
            let glint_col = mix(dust_tint(vec3f(1.0, 0.84, 0.44), look.sparks[hi].rgb, hk, look.bridge[hi].rgb),
                                look.ember.rgb, err);
            col += glint_col*(pow(ndh, 20.0)*1.45*look.effects.x*e*look.energy.y*sun);
        }
    }
    var stretch = 0.0;
    var vdir = vec2f(1.0, 0.0);
    let spd = length(g.a1.xy);
    if (spd > 18.0 && all(icon.carry == vec4f(0.0))) {
        stretch = look.effects.y*min(1.35, (spd - 18.0)/145.0);
        vdir = g.a1.xy/spd;
    }
    if (!spark) {
        let s2 = normalize(SUN.xy);
        out.world = vec4f(-1.0, 0.0, dot(s2, vdir), dot(s2, vec2f(-vdir.y, vdir.x)));
    }
    let q = dust_corner(vertex, (viewport.origin*scale) + g.a0.xy*scale, rad, stretch, vdir);
    out.position = q.position;
    out.uv = q.uv;
    out.color = icon_color(gid, g.a0.xy, col);
    out.falloff = falloff;
    return out;
}

// A lit grain's core: a small bead lit by the planets' sun, with a terminator and a soft highlight.
fn lit_grain(v: DustOut) -> vec4f {
    let u2 = dot(v.uv, v.uv);
    let n = vec3f(v.uv, sqrt(1.0 - u2));
    let sun = vec3f(0.78*v.world.zw, 0.62);
    let day = smoothstep(-0.38, 0.94, dot(n, sun));
    let spec = pow(max(dot(n, normalize(sun + vec3f(0.0, 0.0, 1.0))), 0.0), 14.0);
    let w = pow(1.0 - u2, 1.5)*(0.3 + 0.7*day + 0.6*spec);
    return vec4f(v.color*w, 0.0);
}

// The light theme of style e: gold leaf. Dark amber in shadow, bright leaf in sun, the core colour on a twinkle.
// A small drop shadow falls away from the sun. The back strand fades where the front strand crosses it.
fn lit_paper(vertex: u32, gid: u32, shadow: bool, g: Particle) -> PaperOut {
    var out: PaperOut;
    let scale = viewport.scale;
    let err = icon.mode.w;
    let e = g.a0.z*icon.style.x;
    let zi = clamp(g.a0.w, -1.0, 1.0);
    let sun = clamp(g.a1.z - 1.0, 0.0, 1.0);
    let norm_b = clamp((g.a1.w - 0.18)/0.82, 0.0, 1.0);
    let hue = min(i32(g.a2.y) >> 2u, 3);
    let hk = select(0.0, fract(g.a2.y), hue > 0);
    let hi = max(hue, 1) - 1;
    let is_spark = ((gid*2654435761u) % 100u) < u32(round(100.0*look.falloff.z));
    if (g.a0.z <= 0.002) {
        out.position = vec4f(-2.0, -2.0, 0.0, 1.0);
        return out;
    }
    let d_nom = (look.sprite.x + look.sprite.y*g.a1.w)*icon.style.z*icon.style.w;
    let d_floor = select(look.sprite.z, look.sprite.w, zi < -0.15)*min(1.0, icon.style.w);
    var rad = 0.5*max(d_floor, d_nom)*(1.0 + 0.08*zi)*scale*1.12;
    let back = 1.0 - smoothstep(-0.95, -0.75, zi);
    var col: vec3f;
    var alpha: f32;
    var l_off = vec2f(0.0);
    out.shadow = select(0.0, 1.0, shadow);
    if (shadow) {
        alpha = 0.22*smoothstep(0.05, 0.3, e)*(0.6 + 0.4*sun)*(1.0 - 0.4*back);
        col = mix(look.shadow.rgb, 0.75*look.paper_hues[3*hi].rgb, hk);
        l_off = vec2f(look.tint.w, look.highlight.w)*scale;
    } else {
        var c_far = mix(look.far.rgb, look.mid.rgb, 0.2);
        var c_mid = look.mid.rgb;
        var c_near = look.near.rgb;
        if (hk > 0.0) {
            c_far = dust_tint_light(c_far, look.paper_hues[3*hi].rgb, hk, look.paper_bridge[hi].rgb);
            c_mid = dust_tint_light(c_mid, look.paper_hues[3*hi + 1].rgb, hk, look.paper_bridge[hi].rgb);
            c_near = dust_tint_light(c_near, look.paper_hues[3*hi + 2].rgb, hk, look.paper_bridge[hi].rgb);
        }
        let core = dust_tint_light(look.core.rgb, look.paper_sparks[hi].rgb, hk, look.paper_bridge[hi].rgb);
        col = mix(mix(c_far, c_mid, smoothstep(0.0, 0.4, sun)), c_near, smoothstep(0.35, 0.8, sun));
        let peak = select(0.0, 1.0, is_spark)*smoothstep(0.45, 1.0, e);
        col = mix(col, core, max(0.2*smoothstep(0.75, 1.0, sun), peak));
        col = mix(col, vec3f(0.70, 0.18, 0.10), err);
        alpha = clamp((0.6 + 0.25*norm_b + 0.25*peak)*(1.0 - 0.55*back), 0.0, 0.97);
    }
    out.world = vec4f(-1.0, 0.0, normalize(SUN.xy));
    let q = dust_corner(vertex, (viewport.origin*scale) + g.a0.xy*scale + l_off, rad, 0.0, vec2f(1.0, 0.0));
    out.position = q.position;
    out.uv = q.uv;
    out.color = col;
    if (!shadow) { out.color = icon_color(gid, g.a0.xy, col); }
    out.alpha = alpha;
    return out;
}

// A lit grain on paper: a crisp leaf bead, lighter on the sun's side. Its drop shadow stays soft.
fn lit_ink(v: PaperOut) -> vec4f {
    let u2 = dot(v.uv, v.uv);
    if (v.shadow > 0.5) {
        let a = clamp(v.alpha*(1.0 - u2)*(1.0 - u2), 0.0, 1.0);
        return vec4f(v.color*a, a);
    }
    let n = vec3f(v.uv, sqrt(1.0 - u2));
    let sun = vec3f(0.78*v.world.zw, 0.62);
    let day = smoothstep(-0.38, 0.94, dot(n, sun));
    let spec = pow(max(dot(n, normalize(sun + vec3f(0.0, 0.0, 1.0))), 0.0), 14.0);
    let a = clamp(v.alpha*exp(-2.4*u2)*(1.0 - u2)*1.3, 0.0, 1.0);
    return vec4f(saturate(v.color*(0.72 + 0.45*day) + look.core.rgb*0.25*spec)*a, a);
}
