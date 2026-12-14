// The planet birth and dust return follow desktop/familiars.py.
// Each system stores its event flag, birth age, return age and return entry angle.
const BANG_SEED: f32 = 0.45;
const BANG_OUT: f32 = 0.45;
const BANG_SPREAD: f32 = 0.4;
const BANG_IN: f32 = 0.85;
const BANG_DURATION: f32 = BANG_SEED + 0.4 * BANG_OUT + BANG_SPREAD + BANG_IN;
const UNWIND_SPREAD: f32 = 0.8;
const UNWIND_TRAVEL: f32 = 1.2;

fn bang_smoother(x: f32) -> f32 {
    let k = clamp(x, 0.0, 1.0);
    return k*k*k*(k*(6.0*k-15.0)+10.0);
}

fn bang_formed(age: f32) -> f32 {
    return smoothstep(0.48, 1.0, age / BANG_DURATION);
}

fn planet_birth(s: Seed, b: Body, particle: Particle, age: f32) -> Particle {
    var p = particle;
    if age >= BANG_DURATION { return p; }
    if age <= 0.0 || p.a2.z < 0.0 {
        p.a0.z *= bang_formed(age);
        return p;
    }

    let swell = smoothstep(0.0, BANG_SEED, age);
    let out_left = 1.0 - clamp((age - BANG_SEED) / BANG_OUT, 0.0, 1.0);
    let spread = 1.0 - out_left*out_left*out_left;
    let j = s.id.z;
    let f = fract(j * 0.414213562);
    let phase = s.axis.x;
    let a = 2.39996*j + phase + 0.55*spread*(0.5+f) + 0.11*sin(phase+1.7*j);
    let r0 = b.place.z * 0.16 * (0.35 + 0.65*f) * (0.25 + 0.75*swell);
    let r = mix(r0, b.place.z * (0.5 + 1.9*f), spread);
    let blast = r * vec2f(cos(a), sin(a));
    let home = bang_smoother((age - BANG_SEED - 0.4*BANG_OUT - BANG_SPREAD*(0.75*s.id.w + 0.25*f)) / BANG_IN);
    let rail = rotate(p.a0.xy - b.place.xy, 0.85*(1.0-home));
    let light = 0.95 * (0.1 + 0.22*swell*swell + spread*exp(-(age-BANG_SEED)/0.35)) * (0.75 + 0.25*f);
    let rank = select(1.0, 0.28, p.a2.z == 2.0);
    let glow = mix(light * rank * s.axis.w, p.a0.z, home) * smoothstep(0.0, 0.1, age);
    p.a0 = vec4f(b.place.xy + mix(blast, rail, home), glow, p.a0.w*home);
    return p;
}

fn planet_return(s: Seed, particle: Particle, age: f32, entry: f32) -> Particle {
    var p = particle;
    if p.a2.z < 0.0 {
        p.a0.z *= 1.0 - smoothstep(0.0, UNWIND_SPREAD, age);
        return p;
    }
    let f = fract(s.id.z * 0.618034);
    let h = fract(s.id.z * 0.754878 + 0.31);
    let delay = UNWIND_SPREAD * (0.75*(1.0-s.id.w) + 0.25*f);
    let travel = bang_smoother((age-delay) / UNWIND_TRAVEL);
    let a = entry + (h - 0.5) * 0.9;
    let loop_xy = loop_point(a);
    let direction = loop_xy - p.a0.xy;
    let bow = 0.22 * (0.8 + 0.4*f) * lane.sign;
    let xy = mix(p.a0.xy, loop_xy, travel) + 2.0*(1.0-travel)*travel*bow*vec2f(-direction.y, direction.x);
    let glow = p.a0.z * (1.0 + 0.35*sin(0.5*TAU*travel)) * (1.0-smoothstep(0.7, 1.0, travel));
    p.a0 = vec4f(xy, glow, p.a0.w*(1.0-travel));
    return p;
}

fn transition(s: Seed, b: Body, particle: Particle) -> Particle {
    var p = particle;
    let parent_index = select((u32(s.id.y)-16u)/6u, u32(s.id.y), s.id.y < 16.0);
    let parent = bodies[parent_index].place.xy;
    let event = bodies[SYSTEMS+parent_index].motion;
    if event.x >= 0.0 && (event.y < BANG_DURATION || event.z >= 0.0) {
        if u32(s.id.y) == parent_index {
            p = planet_birth(s, b, p, event.y);
            if event.z >= 0.0 { p = planet_return(s, p, event.z, event.w); }
        } else {
            p.a0.z *= bang_formed(event.y) * (1.0 - smoothstep(0.0, 0.5, event.z));
        }
        if lane.closing == 0.0 {
            p.a0.z *= lane.open;
            return p;
        }
    }
    if lane.closing == 0.0 && lane.open < 1.0 {
        if lane.crescent >= 1.5 {
            p.a0.z *= lane.open;
            return p;
        }
        let u = bodies[SYSTEMS+parent_index].place.z;
        let t = select(
            smoothstep(0.0,0.2,lane.open-0.6-0.2*(parent.x-lane.fit_origin.x)/(250.0*lane.scale)),
            smoothstep(0.0,0.45,lane.open-1.1*abs(u-0.5)),
            lane.crescent > 0.0
        );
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

// Emit one of the 480 grains in the expanding Big Bang shockwave from Rook out to the planet spawn radius.
// The shockwave fades out completely right as it reaches the orbit (age == 0.40, birth == 0.0) so no ring remains.
fn genesis_wave(i: u32, j: u32, age: f32) -> Particle {
    let a = f32(j)/480.0;
    let p = orbit(a);
    let u = clamp(age/0.40, 0.0, 1.0);
    let spread = 1.0 - 0.94 * pow(1.0-u, 1.6);
    let band = f32(j%2u);
    let origin = vec2f(0.0, icon.form_y);
    let radial = p.xy - origin;
    let velocity = (6.0+10.0*(1.0-u))*(radial/max(length(radial), 1e-4));
    var light = 1.85*(1.0-0.35*u)*smoothstep(0.0, 0.05, age)*(1.0-smoothstep(0.28, 0.42, age));
    light *= (0.55+0.225*(1.0+p.z))*(1.0-0.4*band)*window_fade(a);
    if ((i-640u)*2654435761u)%100u < 12u { light *= 0.5; }
    let xy = mix(origin,p.xy,spread*(1.0-0.02*band));
    return Particle(vec4f(xy,light,0.45*p.z),
                    vec4f(velocity,1.064,0.6),vec4f(1,2,1,0));
}

// One workgroup measures the tangent extent of a planet and all its moons.
// The bit order of finite nonnegative floats matches their unsigned integer order.
var<workgroup> reach_bits: atomic<u32>;
@compute @workgroup_size(64)
fn fold(@builtin(workgroup_id) group: vec3u, @builtin(local_invocation_index) local: u32) {
    let seat = bodies[group.x].place.xy;
    let range = vec2u(bodies[SYSTEMS+group.x].place.xy);
    let delta = seat - orbit_center();
    let t = orbit_tangent(delta);
    let tangent = t/max(length(t),1e-20);
    var extent = 0.0;
    for (var i=range.x+local; i<range.y; i+=64u) {
        extent=max(extent,abs(dot(rows[i].a0.xy-seat,tangent)));
    }
    atomicMax(&reach_bits,bitcast<u32>(extent));
    workgroupBarrier();
    let reach = bitcast<f32>(atomicLoad(&reach_bits));
    let progress = 1.0-lane.open;
    let release = smoothstep(0.15,0.65,progress);
    let k = peel(progress,0.0);
    let width = (1.0-k)*(1.0-0.60*release);
    let light = smoothstep(0.0,0.59,1.0-k);
    for (var i=range.x+local; i<range.y; i+=64u) {
        var p = rows[i];
        let offset = p.a0.xy-seat;
        let along = dot(offset,tangent);
        // Fixed-point multiplication preserves the fractional part for late moon grains.
        let order = f32((i-range.x)*2654435771u) / 4294967296.0;
        var tail = order;
        if reach>1e-6 { tail = 0.75*(0.5-0.5*along/reach)+0.25*order; }
        let turn = swirl(progress,tail);
        let r = 1.0-peel(turn.x,0.0);
        let fold_y = select(icon.rest_y,icon.form_y,icon.mode.y > 0.0);
        let center = orbit_center() - vec2f(0,fold_y) + delta*cos(turn.y * rotation()) + t*sin(turn.y * rotation());
        p.a0 = vec4f(vec2f(0,fold_y)+r*center+width*offset,p.a0.z*light*(1.0-0.35*release*tail),p.a0.w);
        if p.a2.z<0.0 {p.a1.z*=width; p.a0.z*=1.0-smoothstep(0.0,0.32,k);}
        rows[i]=p;
    }
}
