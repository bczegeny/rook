struct Frame {
    view: vec4f, style: vec4f, scene: vec4f, origin: vec4f,
    // Elapsed seconds, open fraction, spiral flag and voice envelope.
    clock: vec4f,
}
struct Particle { a0: vec4f, a1: vec4f, a2: vec4f }
struct Seed { id: vec4f, geometry: vec4f, color: vec4f, axis: vec4f }
struct Body { place: vec4f, motion: vec4f, label: vec4f }
@group(0) @binding(0) var<uniform> frame: Frame;
@group(0) @binding(1) var<storage, read> seeds: array<Seed>;
@group(0) @binding(2) var<storage, read> bodies: array<Body>;
@group(0) @binding(3) var<storage, read_write> rows: array<Particle>;
@group(0) @binding(4) var<storage, read> particles: array<Particle>;

const TAU = 6.28318530718;
const SPREAD = 1.0 + 0.16 * 7.0 / 9.0;
const RX = 250.0 * SPREAD;
const RY = 66.0 * (0.6 + 0.4 * SPREAD * SPREAD);

fn rotate(p: vec2f, a: f32) -> vec2f {
    return mat2x2f(cos(a), sin(a), -sin(a), cos(a)) * p;
}

fn spring(i: u32, s: Seed) -> Particle {
    var p = rows[i];
    var xy = p.a0.xy;
    var velocity = p.a1.xy;
    var glow = p.a0.z;
    let w = s.id.z * 1.08;
    let hash = i * 2654435761u;
    let period = 2.0 + 2.0 * f32((hash >> 8u) & 255u) / 255.0;
    for (var n = i32(frame.scene.y) - 1; n >= 0; n--) {
        let now = frame.clock.x + 6.0 - f32(n) / 60.0;
        let a = s.id.x + now * TAU / 10.5;
        let goal = vec2f(60.0 * sin(a), 52.0 * sin(a) * cos(a) + s.id.y);
        let phase = now * s.id.w + s.geometry.x;
        let jitter = 30.0 * vec2f(sin(phase), cos(2.0 * phase));
        velocity += (w*w*(goal-xy) - 1.18*w*velocity + jitter) / 60.0;
        xy += velocity / 60.0;
        let fleck = 0.8 + 0.35 * sin(TAU * now / period + f32((hash >> 16u) & 1023u));
        let dim = select(0.3, fleck, hash % 100u < 14u);
        let light = (0.775 + 0.225 * cos(a)) * (dim + frame.clock.w);
        glow = clamp(light, glow - 1.0/6.0, glow + 1.0/6.0);
    }
    return Particle(vec4f(xy,glow,0),vec4f(velocity,0,s.geometry.z),vec4f(s.geometry.w,s.color.xy,0));
}

fn peel(progress: f32, lag: f32) -> f32 {
    return progress * smoothstep(0.0, 0.44, progress - 0.10 - 0.34 * lag);
}

fn orbit(a: f32) -> vec3f {
    let th = a - 0.22 * sin(2.0 * a);
    return vec3f(RX * sin(th), 24.0 + RY * cos(th), cos(th));
}

fn trace(s: Seed) -> Particle {
    let angle = s.geometry.x + frame.scene.z;
    let pt = orbit(angle);
    let progress = 1.0 - frame.clock.y;
    var xy = pt.xy;
    if frame.clock.z == 0.0 { xy *= 1.0 - 0.75 * progress * progress * progress; }
    var v = 0.30 * (0.55 + 0.45 * (0.5 + 0.5 * pt.z));
    for (var i = 0; i < 10; i++) {
        let b = bodies[i];
        let r = b.place.z * 1.95 * 1.25;
        v *= smoothstep(r, 1.6*r, distance(xy,b.place.xy));
        if abs(xy.y - b.label.y - 7.0) < 12.0 {
            v *= smoothstep(4.0,10.0,abs(xy.x - b.place.x) - b.label.w);
        }
    }
    v = pow(v, 2.2);
    if frame.clock.z > 0.0 {
        let gather = smoothstep(0.06,0.56,progress);
        let lag = f32((150u - (5u * u32(s.id.z)) % 150u) % 150u) / 150.0;
        let u = peel(progress,lag);
        let t = u - 1.65*u*u*(1.0-u)*lag;
        let turn = max(0.0,t-0.14);
        xy = orbit(angle + TAU*lag*gather/5.0 + 5.8*turn*turn).xy * (1.0-t);
        v = (v + 0.42*gather) * smoothstep(0.0,0.59,1.0-t);
    }
    return Particle(vec4f(xy,v,0.45*pt.z),vec4f(0,0,1.064,0.5),vec4f(1,1,1,0));
}

fn lit(p: vec3f) -> f32 {
    return 1.5 * (0.6 + 0.4 * smoothstep(-0.2,0.9,dot(p,normalize(vec3f(-0.5,-0.6,0.62)))));
}

fn world(s: Seed, b: Body) -> Particle {
    let kind = i32(s.id.x);
    let g = s.geometry;
    let family = frame.scene.w > 0.0;
    let spin = b.motion.x;
    if kind == 2 {
        let hue = select(0.0,g.y,family);
        let terrain = select(g.x + 3.0,hue,hue > 0.0);
        return Particle(vec4f(b.place.xy,b.place.w,g.w),vec4f(1.8*spin,g.z,b.place.z,0.5),
                        vec4f(1,4.0*hue,-terrain,0));
    }
    let base = s.color.y;
    let seed = s.axis.x;
    var radius = s.color.x * b.motion.y;
    var p = g.xyz;
    var light = g.w;
    var rank = 1.0;
    if kind == 3 {
        let u = g.x*g.y*8.0 + seed + 3.0*spin;
        let r = 0.99 + 0.024*sin(u) + 0.035*(base-0.65);
        p = vec3f(rotate(g.xy,1.65*spin)*r,0);
        light = lit(p) * (0.96 + 0.15*sin(2.0*u + 8.0*base));
        radius *= 1.16;
    } else if kind == 4 {
        light *= 0.88 + 0.18*sin(seed + 6.0*spin + s.axis.z);
    } else if kind == 5 {
        let u = g.x*2.399963 + seed;
        let drift = sin(7.0*spin + u*1.7);
        let a = u + (1.8 + 0.5*base)*spin;
        var lat = 1.64*(fract(g.x*0.414214)-0.5) + 0.11*drift;
        if u32(g.x) % 4u == 0u { lat = 0.37*sin(2.0*a + seed)-0.24+0.07*drift; }
        else { rank = 2.0; }
        let yz = rotate(vec2f(sin(lat),cos(lat)*cos(a)), -s.axis.z);
        p = vec3f(rotate(vec2f(cos(lat)*sin(a),yz.x),s.axis.y),yz.y);
        light = (0.71+0.16*drift)*lit(p)*smoothstep(0.0,0.35,p.z);
        p *= vec3f(0.92,0.92,1.0);
    } else {
        let turn = spin*(2.2+0.6*sin(seed));
        light = g.z;
        if s.id.z >= g.w {
            p = vec3f(0.8*rotate(g.xy,turn),0);
            light *= 1.05 + 0.16*sin(turn+s.id.z);
        } else {
            p = vec3f(g.xy,0);
            light *= 0.85 + 0.15*sin(s.id.z*TAU/g.w*2.0-turn+seed);
        }
    }
    let xy = b.place.xy + p.xy * b.place.z / (1.0 - 0.1*p.z);
    return Particle(vec4f(xy,pow(light,2.2)*b.place.w*s.axis.w,clamp(0.45*p.z,-1.0,1.0)),
                    vec4f(0,0,radius,base),vec4f(1,select(s.color.z,s.color.w,family),rank,0));
}

fn transition(s: Seed, b: Body, particle: Particle) -> Particle {
    var p = particle;
    let parent = bodies[select((u32(s.id.y)-10u)/2u, u32(s.id.y), s.id.y < 10.0)].place.xy;
    if frame.clock.z > 0.0 {
        let k = peel(1.0-frame.clock.y,0.0);
        let release = smoothstep(0.0,0.6,k);
        let width = (1.0-k)*(1.0-0.78*release);
        let tail = fract(s.id.z*0.618033989);
        let t = k - 1.65*k*k*(1.0-k)*tail*tail;
        let turn = max(0.0,t-0.14);
        let dims = vec2f(RX,RY);
        let center = vec2f(0,24);
        let xy = center*(1.0-k) + dims*(1.0-t)*rotate((parent-center)/dims,-5.8*turn*turn);
        p.a0 = vec4f(xy+width*(p.a0.xy-parent),p.a0.zw);
        p.a0.z *= smoothstep(0.0,0.59,1.0-k)*(1.0-0.55*release*tail*tail);
        if p.a2.z < 0.0 { p.a1.z *= width; p.a0.z *= 1.0-smoothstep(0.0,0.32,k); }
    } else {
        let t = smoothstep(0.0,0.2,frame.clock.y-0.6-0.2*parent.x/250.0);
        if p.a2.z < 0.0 { p.a0.z *= smoothstep(0.48,1.0,t); return p; }
        let k = clamp((t-0.4*s.id.w)/0.6,0.0,1.0);
        let e = 1.0-(1.0-k)*(1.0-k)*(1.0-k);
        let f = fract(s.id.z*0.618034);
        let d = p.a0.xy-b.place.xy;
        let r = max(2.0,b.place.z);
        let start = min(3.0*r,max(length(d)+0.25*r,r*(1.35+1.65*f)));
        let a = atan2(d.y,d.x) + (-0.5+0.25*(f-0.5))*(1.0-e);
        let xy = b.place.xy + mix(start,length(d),e)*vec2f(cos(a),sin(a));
        p.a0 = vec4f(xy,p.a0.z*(0.12+0.88*e)*smoothstep(0.0,0.25,k),p.a0.w*e);
    }
    return p;
}

// Each in-flight send has its own record. Its 24-grain head and 48-grain tail follow the moving limb.
fn comet(i: u32, slot: u32) -> Particle {
    let j = slot % 72u;
    let send = bodies[30u + slot/72u].place;
    let b = bodies[u32(send.x)].place;
    let side = select(-1.0,1.0,b.x >= 0.0);
    let start = vec2f(side*58.0,0.0);
    let d = b.xy-start;
    let mid = start + vec2f(side*max(70.0,0.5*length(d)),0) + 0.25*d;
    let end = b.xy-normalize(b.xy-mid)*b.z;
    let t = send.y;
    let tail = j >= 24u;
    let k = select(f32(j)/24.0,(f32(j)-23.0)/48.0,tail);
    let age = t - select(0.0,k*0.2,tail);
    if age <= 0.0 || age >= 0.75 { return Particle(); }
    let p = age/0.75;
    let m = (1.0-p)*(1.0-p);
    let left = mix(mid,start,m);
    let right = mix(end,mid,m);
    var xy = mix(right,left,m);
    let dir = normalize(right-left);
    var light = 2.4 * (1.0-smoothstep(0.82,1.0,t/0.75));
    var rad = 1.12;
    if tail {
        let sway = (fract(f32(j-24u)*0.754878+0.31)-0.5)*2.2*k;
        xy += vec2f(-dir.y,dir.x)*sway;
        light *= 0.8*pow(1.0-k,1.4)*smoothstep(0.0,0.08,age)*(1.0-smoothstep(0.85,1.0,p));
    } else {
        let swell = smoothstep(0.0,0.1,t);
        let r = 5.5*swell*pow(fract(f32(j)*0.618034),1.6)*(1.0-0.5*p);
        let a = TAU*fract(f32(j)*0.381966)+9.0*t;
        xy += r*vec2f(cos(a),0.8*sin(a));
        light *= swell*(1.0-0.45*k);
        rad *= 1.2-0.3*k;
    }
    if ((i-640u)*2654435761u)%100u < 12u { light *= 0.5; }
    return Particle(vec4f(xy,light,0.3),vec4f(dir*select(14.0,9.0,tail),rad,0.6),vec4f(1,2,1,0));
}

fn wave(i: u32, j: u32) -> Particle {
    let a = TAU*f32(j)/480.0;
    let p = orbit(a);
    let k = frame.clock.y;
    let u = max(0.0,1.0-k/0.55);
    let spread = 1.0 - 0.75*u*u*u;
    let velocity = (5.0+10.0*spread)*normalize(orbit(a+0.02).xy-p.xy);
    var v = 1.4*0.8*smoothstep(0.0,0.05,k)*(1.0-smoothstep(0.45,0.6,k));
    v *= (0.55+0.225*(1.0+p.z))*(1.0-0.4*f32(j%2u));
    if ((i-640u)*2654435761u)%100u < 12u { v *= 0.5; }
    return Particle(vec4f(p.xy*spread,v,0.45*p.z),vec4f(velocity,1.12,0.6),vec4f(1,2,1,0));
}

@compute @workgroup_size(64)
fn advance(@builtin(global_invocation_id) id: vec3u) {
    let i = id.x;
    if i >= u32(frame.scene.x) { return; }
    if i >= arrayLength(&seeds) {
        let slot = i-arrayLength(&seeds);
        if frame.clock.z == 0.0 && frame.clock.y < 0.6 { rows[i] = wave(i,slot); }
        else { rows[i] = comet(i,slot); }
        return;
    }
    let s = seeds[i];
    if i < 640u { rows[i] = spring(i,s); return; }
    if s.id.x == 0.0 { rows[i] = Particle(); return; }
    if s.id.x == 1.0 { rows[i] = trace(s); return; }
    let b = bodies[u32(s.id.y)];
    var p = world(s,b);
    if frame.clock.y < 1.0 { p = transition(s,b,p); }
    rows[i] = p;
}
