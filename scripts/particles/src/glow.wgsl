@group(0) @binding(5) var source: texture_2d<f32>;
@group(0) @binding(6) var linear_filter: sampler;
@group(0) @binding(7) var tap: texture_2d<f32>;

struct Quad {
    @builtin(position) position: vec4f,
    @location(0) uv: vec2f,
    @location(1) alpha: f32,
}

@vertex fn screen(@builtin(vertex_index) i: u32) -> Quad {
    let uv = vec2f(f32(i&1u),f32(i>>1u));
    return Quad(vec4f(uv*vec2f(2,-2)+vec2f(-1,1),0,1),uv,1);
}

// Each smaller pass rounds odd crops up to a whole texel.
fn active_uv(size: vec2u) -> vec2f {
    let pixels = round(viewport.uv_bounds.xy * viewport.backing);
    return ceil(pixels / (viewport.backing / vec2f(size))) / vec2f(size);
}
fn bounded(uv: vec2f, size: vec2u) -> vec2f {
    let half_pixel = 0.5 / vec2f(size);
    return clamp(uv, half_pixel, active_uv(size) - half_pixel);
}
fn sample_at(uv: vec2f) -> vec3f {
    return textureSampleLevel(source,linear_filter,bounded(uv,textureDimensions(source)),0).rgb;
}
fn sample_tap(uv: vec2f) -> vec3f {
    let size = textureDimensions(tap);
    return textureSampleLevel(tap,linear_filter,bounded(uv * active_uv(size),size),0).rgb;
}
const LUMA = vec3f(0.2126,0.7152,0.0722);

@fragment fn down(q: Quad) -> @location(0) vec4f {
    let d = 1.0 / vec2f(textureDimensions(source));
    let e = vec2f(d.x,-d.y);
    let uv = q.uv * active_uv(textureDimensions(source));
    var c = (4.0*sample_at(uv) + sample_at(uv-d) + sample_at(uv+d) + sample_at(uv-e) + sample_at(uv+e))*0.125;
    if textureDimensions(source).x == u32(viewport.backing.x) {
        let excess = max(0.0,dot(c,LUMA)-look.bloom.y);
        c *= excess/(excess+max(look.bloom.z,0.00001));
    }
    return vec4f(c,1);
}

@fragment fn up(q: Quad) -> @location(0) vec4f {
    let d = 1.0/vec2f(textureDimensions(tap));
    let e = vec2f(d.x,-d.y);
    let x = vec2f(d.x*2.0,0);
    let y = vec2f(0,d.y*2.0);
    let uv = q.uv * active_uv(textureDimensions(source));
    let c = sample_at(uv-x)+sample_at(uv+x)+sample_at(uv-y)+sample_at(uv+y)
        + 2.0*(sample_at(uv-d)+sample_at(uv+d)+sample_at(uv-e)+sample_at(uv+e));
    return vec4f(mix(c/12.0,sample_tap(q.uv),0.28),1);
}

fn cool(c: vec3f) -> f32 {
    return smoothstep(0.45,0.85,c.b/max(c.r,0.0001));
}

@fragment fn resolve(q: Quad) -> @location(0) vec4f {
    let pixel = floor(q.uv * viewport.rect.zw);
    let bloom = sample_tap(q.uv);
    let hdr = textureLoad(source,vec2i(pixel),0);
    let rgb = hdr.rgb + look.bloom.x*bloom*mix(look.tint.rgb,vec3f(0.86),cool(bloom));
    let y = dot(rgb,LUMA);
    if y <= 0.00001 { return vec4f(0); }
    let mapped = 1.0-exp(-look.bloom.w*y);
    let t = y/(y+look.tone.x);
    let hot = min(look.tone.y,t*t*0.88);
    let highlight = mix(look.highlight.rgb,vec3f(0.93,0.95,1),cool(rgb));
    let lin = saturate(mix(rgb/max(y,0.00001),highlight,hot)*mapped);
    let sr = select(1.055*pow(lin,vec3f(1.0/2.4))-0.055,12.92*lin,lin<=vec3f(0.0031308));
    let tri = 2.0*fract(52.9829189*fract(dot(pixel,vec2f(0.06711056,0.00583715))))-1.0;
    let c = saturate(sr + sign(tri)*(1.0-sqrt(1.0-abs(tri)))*(look.effects.z*0.5/255.0));
    let alpha = max(c.r,max(c.g,c.b));
    return vec4f(c,alpha);
}

@group(0) @binding(8) var<storage, read> ink_at: array<vec4f>;

@vertex fn lettering(@builtin(vertex_index) i: u32, @builtin(instance_index) id: u32) -> Quad {
    let b = bodies[id];
    let uv = vec2f(f32(i&1u),f32(i>>1u));
    let fold = select(1.0,1.0-peel(1.0-lane.open,0.0),lane.closing>0.0);
    let fold_y = select(icon.rest_y,icon.form_y,icon.mode.y > 0.0);
    let at = round((viewport.origin * viewport.scale) + (mix(vec2f(0,fold_y),b.label.xy,fold)-ink_at[id+u32(viewport.theme)*10u].xy)*viewport.scale);
    let xy = (at + uv*vec2f(128,80)*viewport.scale)/viewport.rect.zw;
    let high = viewport.scale > 1.0;
    let section = (uv.y+f32(id)+10.0*lane.family)/20.0;
    let coord = select(vec2f(uv.x*0.5,section/3.0),vec2f(uv.x,(1.0+2.0*section)/3.0),high);
    var alpha = b.label.z*smoothstep(0.7,1.0,lane.open);
    let event = bodies[SYSTEMS+id].motion;
    if event.x>=0.0 { alpha *= bang_formed(event.y)*(1.0-smoothstep(0.0,0.8,event.z)); }
    return Quad(vec4f(xy*vec2f(2,-2)+vec2f(-1,1),0,1),vec2f((coord.x+viewport.theme)*0.5,coord.y),alpha);
}

@fragment fn label(q: Quad) -> @location(0) vec4f {
    return textureSample(source,linear_filter,q.uv)*q.alpha;
}
