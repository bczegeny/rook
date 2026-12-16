struct LabelQuad { rect: vec4f, atlas: vec4f, fade: vec4f }
@group(0) @binding(16) var<storage,read> label_quads: array<LabelQuad>;

struct LabelVertex {
    @builtin(position) position: vec4f,
    @location(0) uv: vec2f,
    @location(1) @interpolate(flat) atlas: vec4f,
    @location(2) @interpolate(flat) fade: vec3f,
}

@vertex fn planet_label(@builtin(vertex_index) i: u32, @builtin(instance_index) id: u32) -> LabelVertex {
    let b = label_quads[id];
    let uv = vec2f(f32(i&1u), f32(i>>1u));
    let at = b.rect.xy + (uv - vec2f(0.5,0)) * b.rect.zw;
    let xy = (viewport.origin + at) * viewport.scale / viewport.rect.zw;
    return LabelVertex(vec4f(xy*vec2f(2,-2)+vec2f(-1,1),0,1),uv,b.atlas,b.fade.xyz);
}

@fragment fn label_ink(q: LabelVertex) -> @location(0) vec4f {
    let size = q.atlas.zw;
    var pixel = q.uv * size;
    var alpha = q.fade.x;
    if q.fade.z > 0.0 {
        alpha *= 1.0 - smoothstep(1.0 - q.fade.z, 1.0, q.uv.x);
    }
    // Filament grains settle from the centre toward both ends of the name.
    if q.fade.y < 1.0 && viewport.reduced_motion == 0u {
        let grain = fract(52.9829189 * fract(dot(floor(pixel),vec2f(0.06711056,0.00583715))));
        let edge = 0.65*abs(q.uv.x*2.0-1.0) + 0.35*grain;
        let settled = smoothstep(edge-0.18,edge,q.fade.y);
        pixel.y += (grain-0.5)*min(size.y,12.0)*(1.0-settled);
        alpha *= mix(step(0.84,grain),1.0,settled);
    }
    let uv = (q.atlas.xy + clamp(pixel,vec2f(0.5),size-0.5)) / vec2f(textureDimensions(source));
    return textureSampleLevel(source,linear_filter,uv,0) * alpha;
}
