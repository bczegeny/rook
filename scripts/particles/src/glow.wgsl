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

fn sample_at(uv: vec2f) -> vec3f {
    return textureSampleLevel(source,linear_filter,uv,0).rgb;
}
const LUMA = vec3f(0.2126,0.7152,0.0722);

@fragment fn down(q: Quad) -> @location(0) vec4f {
    let d = 1.0 / vec2f(textureDimensions(source));
    let e = vec2f(d.x,-d.y);
    let uv = q.uv;
    var c = (4.0*sample_at(uv) + sample_at(uv-d) + sample_at(uv+d) + sample_at(uv-e) + sample_at(uv+e))*0.125;
    if textureDimensions(source).x == u32(frame.view.x) {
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
    let uv = q.uv;
    let c = sample_at(uv-x)+sample_at(uv+x)+sample_at(uv-y)+sample_at(uv+y)
        + 2.0*(sample_at(uv-d)+sample_at(uv+d)+sample_at(uv-e)+sample_at(uv+e));
    return vec4f(mix(c/12.0,textureSample(tap,linear_filter,uv).rgb,0.28),1);
}

fn cool(c: vec3f) -> f32 {
    return smoothstep(0.45,0.85,c.b/max(c.r,0.0001));
}

@fragment fn resolve(q: Quad) -> @location(0) vec4f {
    let pixel = floor(q.uv * vec2f(textureDimensions(source)));
    let bloom = textureSample(tap,linear_filter,q.uv).rgb;
    let hdr = textureLoad(source,vec2i(pixel),0);
    let layer = select(0.0, hdr.a, frame.mode.y < -1.0);
    let rgb = hdr.rgb + look.bloom.x*bloom*mix(look.tint.rgb,vec3f(0.86),cool(bloom));
    let y = dot(rgb,LUMA);
    if y <= 0.00001 && layer <= 0.0 { return vec4f(0); }
    let mapped = 1.0-exp(-look.bloom.w*y);
    let t = y/(y+look.tone.x);
    let hot = min(look.tone.y,t*t*0.88);
    let highlight = mix(look.highlight.rgb,vec3f(0.93,0.95,1),cool(rgb));
    let lin = saturate(mix(rgb/max(y,0.00001),highlight,hot)*mapped);
    let sr = select(1.055*pow(lin,vec3f(1.0/2.4))-0.055,12.92*lin,lin<=vec3f(0.0031308));
    let tri = 2.0*fract(52.9829189*fract(dot(pixel,vec2f(0.06711056,0.00583715))))-1.0;
    let c = saturate(sr + sign(tri)*(1.0-sqrt(1.0-abs(tri)))*(look.effects.z*0.5/255.0));
    let alpha = max(c.r,max(c.g,c.b));
    let shadow = min(0.72,layer)*(1.0-alpha);
    return vec4f(c+vec3f(0.14,0.24,0.32)*shadow,alpha+shadow);
}

@group(0) @binding(8) var<storage, read> ink_at: array<vec4f>;

@vertex fn lettering(@builtin(vertex_index) i: u32, @builtin(instance_index) id: u32) -> Quad {
    let b = bodies[id];
    let uv = vec2f(f32(i&1u),f32(i>>1u));
    let fold = select(1.0,1.0-peel(1.0-frame.clock.y,0.0),frame.clock.z>0.0);
    let fold_y = select(frame.rest_y,frame.form_y,frame.mode.y > 0.0);
    let at = round(frame.origin.xy + (mix(vec2f(0,fold_y),b.label.xy,fold)-ink_at[id+u32(frame.mode.x)*10u].xy)*frame.view.z);
    let xy = (at + uv*vec2f(128,80)*frame.view.z)/frame.view.xy;
    let high = frame.view.z > 1.0;
    let section = (uv.y+f32(id)+10.0*frame.scene.w)/20.0;
    let coord = select(vec2f(uv.x*0.5,section/3.0),vec2f(uv.x,(1.0+2.0*section)/3.0),high);
    var alpha = b.label.z*smoothstep(0.7,1.0,frame.clock.y);
    let event = bodies[SYSTEMS+id].motion;
    if event.x>=0.0 { alpha *= bang_formed(event.y)*(1.0-smoothstep(0.0,0.8,event.z)); }
    return Quad(vec4f(xy*vec2f(2,-2)+vec2f(-1,1),0,1),vec2f((coord.x+frame.mode.x)*0.5,coord.y),alpha);
}

@fragment fn label(q: Quad) -> @location(0) vec4f {
    return textureSample(source,linear_filter,q.uv)*q.alpha;
}
