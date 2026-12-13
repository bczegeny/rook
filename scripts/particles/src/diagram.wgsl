struct Line {
    color: vec4f,
    reveal: vec4f,
}

struct Sprite {
    rect: vec4f,
    pixels: vec4f,
    info: vec4f,
}

struct Frame {
    viewport: vec4f,
    hot: vec4f,
    lines: array<Line, 20>,
    sprites: array<Sprite, 11>,
}

@group(0) @binding(0) var<uniform> frame: Frame;
@group(0) @binding(1) var atlas: texture_2d<f32>;
@group(0) @binding(2) var linear_filter: sampler;

struct Quad {
    @builtin(position) position: vec4f,
    @location(0) local: vec2f,
    @location(1) pixel: vec2f,
    @location(2) @interpolate(flat) id: u32,
}

@vertex fn quad(@builtin(vertex_index) vertex: u32, @builtin(instance_index) id: u32) -> Quad {
    let corner = vec2f(f32(vertex & 1u), f32(vertex >> 1u));
    let sprite = frame.sprites[id];
    let scale = frame.viewport.z;
    let origin = vec2f(frame.viewport.w,frame.sprites[0].info.w);
    let offset = corner * sprite.rect.zw;
    let pixel = round(origin + sprite.rect.xy * scale) + offset * scale;
    let clip = pixel / frame.viewport.xy * vec2f(2., -2.) + vec2f(-1., 1.);
    return Quad(vec4f(clip, 0., 1.), sprite.rect.xy + offset, sprite.pixels.xy + corner * sprite.pixels.zw, id);
}

struct Lighting {
    color: vec3f,
    opacity: f32,
    glow: f32,
}

fn lighting(texel: vec4f) -> Lighting {
    let index = u32(round(texel.a * 255.));
    if index == 0u || index > 20u {
        return Lighting(vec3f(0.), 0., 0.);
    }
    let line = frame.lines[index - 1u];
    let shown = line.reveal.x;
    let share = texel.b;
    if shown <= 0.001 || share > shown + 0.003 {
        return Lighting(vec3f(0.), 0., 0.);
    }
    let run = line.reveal.y;
    let progress = select(share, 1. - share, line.reveal.z > 0.5);
    let hot = run > 0. && progress <= run + 0.003;
    let nodes = frame.sprites[0].info.y;
    let pen = f32(index) <= nodes && shown < 1. && share >= shown - 0.05;
    let fade = frame.sprites[0].info.x;
    if hot {
        return Lighting(frame.hot.rgb, 0.95 * fade, 0.55 * fade);
    }
    if pen {
        return Lighting(frame.hot.rgb, max(line.color.a, 0.90 * fade), max(line.reveal.w, 0.60 * fade));
    }
    return Lighting(line.color.rgb, line.color.a, line.reveal.w);
}

fn filtered(pixel: vec2f) -> vec4f {
    return textureSampleLevel(atlas, linear_filter, pixel / vec2f(textureDimensions(atlas)), 0.);
}

fn over(top: vec4f, bottom: vec4f) -> vec4f {
    return top + bottom * (1. - top.a);
}

@fragment fn ink(q: Quad) -> @location(0) vec4f {
    if q.id >= 2u {
        let opacity = frame.sprites[q.id].info.x;
        return filtered(q.pixel) * select(0., opacity, opacity > 0.004);
    }
    let line = lighting(textureLoad(atlas, vec2i(q.pixel), 0));
    let coverage = filtered(q.pixel).rg;
    let core_alpha = coverage.r * min(1., line.opacity);
    let core = vec4f(line.color * core_alpha, core_alpha);
    if frame.hot.a > 0.5 {
        return core;
    }
    let edge_alpha = coverage.g * min(0.55, 0.6 * line.opacity);
    let edge = vec4f(vec3f(0.043, 0.043, 0.071) * edge_alpha, edge_alpha);
    let mask = frame.sprites[1];
    let uv = (q.local - mask.rect.xy) / mask.rect.zw;
    var halo = vec4f(0.);
    if all(uv >= vec2f(0.)) && all(uv < vec2f(1.)) {
        let pixel = mask.pixels.xy + uv * mask.pixels.zw;
        let glow = lighting(textureLoad(atlas, vec2i(pixel), 0)).glow;
        let alpha = 0.70 * glow * filtered(pixel).r;
        halo = vec4f(vec3f(0.91, 0.69, 0.29) * alpha, alpha);
    }
    return over(core, over(edge, halo));
}
