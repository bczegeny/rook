// The planet birth and dust return follow desktop/familiars.py.
// frame.bang holds the planet index, birth age, return age and return entry angle.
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
    let loop_xy = vec2f(60.0*sin(a), 52.0*sin(a)*cos(a));
    let direction = loop_xy - p.a0.xy;
    let bow = 0.22 * (0.8 + 0.4*f);
    let xy = mix(p.a0.xy, loop_xy, travel) + 2.0*(1.0-travel)*travel*bow*vec2f(-direction.y, direction.x);
    let glow = p.a0.z * (1.0 + 0.35*sin(0.5*TAU*travel)) * (1.0-smoothstep(0.7, 1.0, travel));
    p.a0 = vec4f(xy, glow, p.a0.w*(1.0-travel));
    return p;
}

fn transition(s: Seed, b: Body, particle: Particle) -> Particle {
    var p = particle;
    let parent_index = select((u32(s.id.y)-10u)/2u, u32(s.id.y), s.id.y < 10.0);
    let parent = bodies[parent_index].place.xy;
    if f32(parent_index) == frame.bang.x && (frame.bang.y < BANG_DURATION || frame.bang.z >= 0.0) {
        if s.id.y == frame.bang.x {
            p = planet_birth(s, b, p, frame.bang.y);
            if frame.bang.z >= 0.0 { p = planet_return(s, p, frame.bang.z, frame.bang.w); }
        } else {
            p.a0.z *= bang_formed(frame.bang.y) * (1.0 - smoothstep(0.0, 0.5, frame.bang.z));
        }
        if frame.clock.z == 0.0 {
            p.a0.z *= frame.clock.y;
            return p;
        }
    }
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
    } else if frame.clock.y < 1.0 {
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

// Emit one of the 480 grains in the wave from the loop to the orbit.
fn genesis_wave(i: u32, j: u32, age: f32) -> Particle {
    let a = TAU*f32(j)/480.0;
    let p = orbit(a);
    let u = clamp(age/0.75, 0.0, 1.0);
    let spread = 1.0 - 0.94 * pow(1.0-u, 1.6);
    let band = f32(j%2u);
    let velocity = (5.0+10.0*spread)*normalize(orbit(a+0.02).xy-p.xy);
    var light = 1.4*(1.0-0.4*u)*smoothstep(0.0, 0.06, age)*(1.0-smoothstep(0.71, 0.87, age));
    light *= (0.55+0.225*(1.0+p.z))*(1.0-0.4*band);
    if ((i-640u)*2654435761u)%100u < 12u { light *= 0.5; }
    return Particle(vec4f(p.xy*spread*(1.0-0.02*band),light,0.45*p.z),
                    vec4f(velocity,1.064,0.6),vec4f(1,2,1,0));
}
