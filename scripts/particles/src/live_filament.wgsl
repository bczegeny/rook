// The live diagram's filament atlas and Constellation.lines values.
struct Element {
    color: vec4f,
    reveal: vec4f,
    tip: vec4f,
}

struct Frame {
    viewport: vec4f,
    rect: vec4f,
    hot: vec4f,
    elements: array<Element, 20>,
}

@group(0) @binding(0) var<uniform> frame: Frame;
@group(0) @binding(1) var art: texture_2d<f32>;

struct Quad {
    @builtin(position) position: vec4f,
}

@vertex fn quad(@builtin(vertex_index) i: u32) -> Quad {
    let corner = vec2f(f32(i & 1u), f32(i >> 1u));
    let pixel = frame.rect.xy + corner * frame.rect.zw;
    return Quad(vec4f(pixel / frame.viewport.xy * vec2f(2., -2.) + vec2f(-1., 1.), 0., 1.));
}

struct Lighting {
    color: vec3f,
    alpha: f32,
    glow: f32,
    core: f32,
    band: f32,
}

fn lighting(pixel: vec2f) -> Lighting {
    let texel = textureLoad(art, vec2i(pixel - frame.rect.xy), 0);
    let id = u32(texel.a * 255. + 0.5);
    if id == 0u || id > 20u { discard; }
    let element = frame.elements[id - 1u];
    let share = texel.b;
    if element.reveal.x <= 0.001 || share > element.reveal.x + 0.003 { discard; }
    let hot = element.reveal.y > 0. && select(share, 1. - share, element.reveal.z > 0.5) <= element.reveal.y + 0.003;
    var color = select(element.color.rgb, frame.hot.rgb, hot);
    var alpha = select(element.color.a, element.tip.z, hot);
    var glow = select(element.reveal.w, element.tip.w, hot);
    if element.tip.y > 0.5 && share >= element.reveal.x - 0.05 {
        color = frame.hot.rgb;
        alpha = max(alpha, element.tip.z);
        glow = max(glow, element.tip.w);
    }
    return Lighting(color, alpha, glow, texel.r, texel.g);
}

fn glow_color(pixel: vec2f, amount: f32) -> vec4f {
    let line = lighting(pixel);
    return vec4f(vec3f(0.81, 0.43, 0.07) * (1.8 * line.glow * line.band * amount), 0.);
}

@fragment fn glow(q: Quad) -> @location(0) vec4f {
    return glow_color(q.position.xy, 1.);
}

@fragment fn subtract(q: Quad) -> @location(0) vec4f {
    return glow_color(q.position.xy, 0.9);
}

@fragment fn ink(q: Quad) -> @location(0) vec4f {
    let line = lighting(q.position.xy);
    let alpha = line.band * min(0.55, 0.6 * line.alpha);
    return vec4f(vec3f(0.043, 0.043, 0.071) * alpha, alpha);
}

@fragment fn core(q: Quad) -> @location(0) vec4f {
    let line = lighting(q.position.xy);
    let alpha = line.core * min(1., line.alpha);
    return vec4f(line.color * alpha, alpha);
}
