struct Particle { a0: vec4f, a1: vec4f, a2: vec4f }
struct Seed { id: vec4f, geometry: vec4f, color: vec4f, axis: vec4f }
struct Body { place: vec4f, motion: vec4f, label: vec4f }
@group(0) @binding(1) var<storage, read> seeds: array<Seed>;
@group(0) @binding(2) var<storage, read> bodies: array<Body>;
@group(0) @binding(3) var<storage, read_write> rows: array<Particle>;
@group(0) @binding(4) var<storage, read> particles: array<Particle>;

const TAU = 6.28318530718;
// Body slots match orbit.rs. Each planet owns six consecutive moon slots.
const ORBIT = 112u;
const SYSTEMS = 114u;
const THROWS = 130u;
fn rotate(p: vec2f, a: f32) -> vec2f {
    return mat2x2f(cos(a), sin(a), -sin(a), cos(a)) * p;
}

@group(0) @binding(9) var<storage,read> goals: array<vec4f>;

fn loop_point(a: f32) -> vec2f {
    return vec2f(60.0*icon.loop_scale*sin(a), icon.rest_y+52.0*icon.loop_scale*sin(a)*cos(a));
}

// Resting-loop styles, picked by look.effects.w: 0 is classic, 6 is classic lit, the default.
// Style 6 lights its grains like the planets: the same sun as lit() and dust_globe.
struct Styled { goal: vec4f, size: f32 }
const SUN = vec3f(-0.50, -0.60, 0.62);

fn loop_style() -> u32 { return u32(look.effects.w + 0.5); }

// Style e, classic lit: classic's path, grains, lap and twinkle, lit by the planets' sun as a thin tube of dust.
// Each lobe has a sunlit side and a shadowed side with a soft terminator. The back strand runs a little dimmer,
// and it fades where the front strand crosses over it. The size carries the sun, 1 to 2, to lit_dust.
fn lit_loop(i: u32, s: Seed, now: f32) -> Styled {
    let L = icon.loop_scale;
    let a = s.id.x + now*TAU/10.5;
    let z = cos(a);
    let p = loop_point(a);
    // The grain's offset across the band puts it on the outer or the inner side of the tube.
    let out = normalize(p - vec2f(select(-31.0, 31.0, p.x > 0.0)*L, icon.rest_y));
    let edge = clamp(s.id.y*out.y/1.6, -1.0, 1.0);
    let N = normalize(vec3f(out*(0.72 + 0.15*edge), 0.55 + 0.25*z));
    let sun = smoothstep(-0.45, 0.95, dot(N, normalize(SUN)));
    // Classic's twinkle: most grains rest dim, and one in seven twinkles bright.
    let hash = i*2654435761u;
    let period = 2.0 + 2.0*f32((hash >> 8u) & 255u)/255.0;
    let fleck = 0.8 + 0.35*sin(TAU*now/period + f32((hash >> 16u) & 1023u));
    // The sun lifts the twinkling grains most, so the sparkle gathers on the lit side.
    let bright = hash % 100u < 14u;
    let dim = mix(1.0, select(0.3, fleck, bright), smoothstep(0.0, 1.0, icon.spring.z));
    let lit = select(mix(0.88, 1.2, sun), mix(0.75, 1.15, sun), bright);
    let back = (1.0 - smoothstep(-0.7, -0.2, z))*(1.0 - smoothstep(3.0*L, 9.0*L, abs(p.x)));
    let glow = dim*lit*(0.9 + 0.1*z)*(1.0 - 0.45*back);
    // Depth runs -0.7 to 0.7. The back strand at the crossing alone goes to -1, so the shaders can find it.
    return Styled(vec4f(p + vec2f(0.0, s.id.y), glow, mix(0.7*z, -1.0, back)), 1.0 + sun);
}

// The window moved, so the grain keeps some of its place on screen. A few heavy grains keep most of it and trail
// furthest. The shift eases off as a grain nears 70 px from its goal, and stops at the edge of the drawn area.
fn carried(hash: u32, xy: vec2f, goal: vec2f) -> vec2f {
    let lo = -viewport.origin + 10.0;
    let hi = viewport.rect.zw / viewport.scale - viewport.origin - 10.0;
    let u = f32(hash >> 24u) / 255.0;
    var s = icon.carry.xy * (0.1 + 0.5 * u * u);
    let off = xy - goal;
    if dot(s, off) > 0.0 { s *= saturate((70.0 - length(off)) / 35.0); }
    return xy + clamp(s, min(vec2f(0.0), lo - xy), max(vec2f(0.0), hi - xy));
}

fn spring(i: u32, s: Seed) -> Particle {
    let prev = rows[i];
    if neural() && i < 1280u {
        let goal = goals[i];
        let scale = select(1.0,icon.loop_scale,icon.mode.y==0.0);
        let salt = f32((i*1597334677u)>>24u)/255.0;
        var dest = icon.anchor + scale*goal.xy + icon.carry_velocity;
        var p = prev.a0.xy;
        var v = prev.a1.xy;
        var light = prev.a0.zw;
        // Koi Pond marks a grain of a water line with negative light. It draws larger and softer, and it never
        // twinkles, so the line reads as one even crest.
        let line = koi() && goal.z<0.0;
        let lit = select(goal.z,-0.6*goal.z,line);
        if viewport.reduced_motion!=0u || viewport.elapsed<0.017 {
            p = dest;
            v = vec2f(0);
            light = vec2f(lit,goal.w);
        } else {
            let hash = i*2654435761u;
            if any(icon.carry.xy != vec2f(0)) { p = carried(hash,p,dest); }
            let gather = icon.carry.w;
            let phase = TAU*salt + viewport.elapsed*(1.35 + 0.85*salt);
            // Each grain circles its goal. Koi Pond draws finer line work, so its grains circle closer.
            let wander = select(1.0,0.28+0.3*pow(salt,5.0),koi());
            dest += wander*scale*(1.0-gather)*(1.0+0.65*salt)*vec2f(cos(phase),sin(phase));
            // The exact damped step carries velocity through a change of guide.
            // Koi Pond: most grains hold the line and a few heavy ones drag behind, so a tail beat rolls through late.
            let w = mix(select(20.0+14.0*salt,34.0-15.0*pow(salt,3.0),koi()),42.0,gather);
            let decay = exp(-0.8*w/60.0);
            let c = cos(0.6*w/60.0);
            let k = sin(0.6*w/60.0)/(0.6*w);
            let d = p-dest;
            let curl = icon.carry.z*0.18*vec2f(-d.y,d.x);
            p = dest + decay*(c*d + k*(v + 0.8*w*d + w*curl));
            v = decay*(c*v - k*w*(0.8*v + w*(d+curl)));
            let period = 2.0 + 2.0*f32((hash>>8u)&255u)/255.0;
            let fleck = 0.9 + 0.52*sin(TAU*viewport.elapsed/period + phase*0.25);
            let gain = select(select(0.95,fleck,hash%100u<14u),1.0,line);
            light += (vec2f(lit*gain,goal.w)-light)*0.28;
        }
        // Koi Pond keeps its grains closer in size, so a line of water stays even.
        let size = select(select(0.96+0.94*salt,1.1+0.5*salt,koi()),2.3,line)*perspective(48.0*light.y);
        return Particle(vec4f(p,light),vec4f(v,size,salt),vec4f(1,1,1,0));
    }
    var xy = prev.a0.xy;
    var velocity = prev.a1.xy;
    var glow = prev.a0.z;
    var z = prev.a0.w;
    var loose = prev.a2.w;
    let hash = i * 2654435761u;
    let period = 2.0 + 2.0 * f32((hash >> 8u) & 255u) / 255.0;
    let now = select(viewport.elapsed + 6.0, 6.0, neural() && viewport.reduced_motion != 0u);
    let age = icon.motion.x;
    let boom = icon.mode.y == 2.0;
    let blend = select(0.0,smoothstep(0.0,0.12,age)*(1.0-smoothstep(1.15,1.47,age)),boom);
    let pace = icon.motion.w + 0.80*blend;
    let since = age - s.color.z*icon.motion.y;
    let a = s.id.x + now * TAU / 10.5;
    var loop_goal = vec4f(loop_point(a)+vec2f(0,s.id.y),0.775+0.225*cos(a),0);
    // A lit grain carries its sun, 1 to 2, in a1.z at rest. lit_loop does its own twinkle.
    var size = 0.0;
    if i < 640u && loop_style() == 6u {
        let styled = lit_loop(i, s, now);
        loop_goal = styled.goal;
        size = styled.size*select(0.0, 1.0, icon.mode.y == 0.0 || boom);
    }
    var goal = loop_goal;
    if icon.mode.y > 0.0 { goal = goals[i]; goal.y += icon.form_y; }
    if boom {
        // Keep the lit loop moving at the dispatch anchor throughout the burst.
        goal = mix(loop_goal+vec4f(0,icon.form_y-icon.rest_y,0,0),goal,blend);
    }
    if i<640u && icon.mode.y>0.0 {
        let gate = goals[32768u+i/4u][i%4u];
        if gate>0.0 {
            let dist = abs(xy-goal.xy);
            goal.z *= saturate(1.0-(dist.x+dist.y-gate)/6.0);
        }
    }
    if i >= 640u && age == 0.0 {
        xy = vec2f(0); velocity = vec2f(0); glow = 0.0; z = 0.0;
    }
    if i < 640u && icon.mode.z > 0.0 && since < icon.motion.z {
        var old = loop_goal;
        if icon.mode.z == 2.0 { old = goals[16384u+i]; old.y += icon.held_y; }
        let u = max(0.0,since)/max(icon.motion.z,0.00001);
        let e = 1.0-pow(1.0-u,3.0);
        let scatter = select(0.0,9.0/0.49*s.color.w*s.color.w*sin(0.5*TAU*e),goal.w<1.5 && !boom);
        goal = mix(old,goal,e)+vec4f(rotate(vec2f(scatter,0),f32(i)*2.39996),0,0);
    }
    if icon.carry.x != 0.0 || icon.carry.y != 0.0 { xy = carried(hash, xy, goal.xy); }
    let fleck = 0.8 + 0.35 * sin(TAU * now / period + f32((hash >> 16u) & 1023u));
    let dim = select(select(0.3,fleck,hash%100u<14u),1.0,size > 0.0);
    var gain = mix(1.0,dim,smoothstep(0.0,1.0,icon.spring.z));
    if icon.spring.w>0.0 {
        let d = (fract((a-now*TAU/4.0)/TAU+0.5)-0.5)*TAU/0.4;
        gain = mix(gain,1.0+1.4*exp(-d*d),smoothstep(0.0,1.0,icon.spring.w));
    }
    let delta = select(1.0/6.0,100.0,icon.voice_mode>0.0 && icon.voice_mode!=3.0 && age>0.6);
    if i % max(1u,u32(look.tone.w)) != 0u { gain *= bodies[ORBIT].motion.x; }
    glow = clamp(goal.z*gain,glow-delta,glow+delta);
    z += (goal.w-z)*(1.0-exp(-1.0/8.4));
    if age==0.0 { loose=0.0; }
    if f32(i)==icon.kick.x {
        velocity+=icon.kick.yz;
        loose=now+icon.kick.w;
    }
    let w = s.id.z*1.08*icon.spring.x*pace;
    // Gather stiffens the spring and damps it fully, so the form settles fast and without overshoot.
    let gather = icon.carry.w;
    let k = w*w*select(1.0,0.03,loose>now)*(1.0+3.0*gather);
    let d = goal.xy-xy;
    let phase = now*s.id.w+s.geometry.x;
    let jitter = icon.spring.y*vec2f(sin(phase),cos(2.0*phase));
    let bend = select(0.0,s.color.w*k*0.5*(1.0-since*2.0*pace),!boom && since>0.0 && since<0.5/pace);
    // Swirl turns each grain about its goal, some one way and some the other.
    let curl = 0.7*icon.carry.z*s.color.w*k*vec2f(-d.y,d.x);
    velocity += (k*d-mix(1.18*w,2.0*sqrt(k),gather)*velocity+bend*vec2f(-d.y,d.x)+jitter+curl)/60.0;
    xy += velocity/60.0;
    return Particle(vec4f(xy,glow,z),vec4f(velocity,size,s.geometry.z),vec4f(s.geometry.w,s.color.xy,loose));
}
fn peel(progress: f32, lag: f32) -> f32 {
    let start = 0.10 + 0.34 * lag;
    return smoothstep(0.0, 1.0, (progress-start)/(1.0-start));
}

fn swirl(progress: f32, lag: f32) -> vec2f {
    let q = progress - 0.2 * lag * 4.0 * progress * (1.0-progress);
    return vec2f(q, 7.0*q*(0.4+0.6*q));
}

fn orbit_center() -> vec2f {
    return lane.center;
}

fn orbit_tangent(delta: vec2f) -> vec2f {
    let radii = lane.radii;
    let aspect = radii.x / radii.y;
    return vec2f(delta.y * aspect, -delta.x / aspect);
}

fn orbit_at(th: f32) -> vec3f {
    let depth = cos(th);
    let xy = orbit_center() + lane.radii * vec2f(sin(th), lane.sign * depth);
    return vec3f(xy, depth);
}

fn rotation() -> f32 {
    return smoothstep(0.5 * TAU, TAU, lane.arc_span);
}

fn orbit(u: f32) -> vec3f {
    let th = lane.arc_start + lane.arc_span * u;
    return orbit_at(th - rotation() * 0.22 * sin(2.0 * th));
}

fn window_fade(u: f32) -> f32 {
    return mix(smoothstep(0.0, 0.075, min(u, 1.0 - u)), 1.0, rotation());
}

const TRAIL_SECONDS = 2.5;
const TRAIL_MAX = 0.35;
fn trail(s: Seed) -> Particle {
    let n = lane.planet_count;
    let k = u32(s.id.z);
    if n == 0u || k / n >= 150u / n { return Particle(); }
    let i = k % n;
    let m = 150u / n;
    let b = bodies[i];
    let rec = bodies[SYSTEMS + i];
    let th = rec.place.w;
    let spin = rec.label.x;
    let f = (f32(k / n) + 0.5) / f32(m);
    let reach = clamp(spin * TRAIL_SECONDS, -TRAIL_MAX, TRAIL_MAX);
    // Start the tail at the edge of the planet's moons.
    let speed = max(length(orbit_at(th + 0.01).xy - orbit_at(th).xy) / 0.01, 1.0);
    let back = th - sign(reach) * 2.2 * b.place.z / speed - reach * f;
    let pt = orbit_at(back);
    let along = normalize(orbit_at(back + 0.01).xy - pt.xy);
    let hash = fract(f32(k) * 0.618034 + 0.17);
    let xy = pt.xy + vec2f(-along.y, along.x) * (hash - 0.5) * (2.0 + 5.0 * f);
    var v = 0.55 * pow(1.0 - f, 1.6) * smoothstep(0.0, 0.08, abs(reach)) * min(b.place.w, 1.0);
    let center = lane.arc_start + 0.5 * lane.arc_span;
    let delta = atan2(sin(back - center), cos(back - center));
    v *= window_fade(0.5 + delta / lane.arc_span);
    let event = rec.motion;
    if event.x >= 0.0 {
        v *= bang_formed(event.y) * (1.0 - smoothstep(0.0, 0.5, event.z));
    }
    v *= lane.open * select(1.0, lane.open, lane.closing > 0.0);
    let hue = select(0.0, rec.label.y, lane.family > 0.5);
    let tone = select(1.0, 4.0 * hue + 1.999, hue > 0.0);
    return Particle(vec4f(xy, pow(v, 2.2), 0.45 * pt.z), vec4f(0, 0, 1.064, 0.5), vec4f(1, tone, 1, 0));
}

fn lit(p: vec3f) -> f32 {
    return 1.5 * (0.6 + 0.4 * smoothstep(-0.2,0.9,dot(p,normalize(vec3f(-0.5,-0.6,0.62)))));
}

fn world(s: Seed, b: Body) -> Particle {
    let kind = i32(s.id.x);
    let g = s.geometry;
    let family = lane.family > 0.0;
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

// Each in-flight send has its own record. Its 24-grain head and 48-grain tail follow the moving limb.
fn comet(i: u32, slot: u32) -> Particle {
    let j = slot % 72u;
    let send = bodies[THROWS + slot/72u].place;
    let dest = u32(send.x);
    let b = bodies[dest].place;
    let side = select(-1.0,1.0,b.x >= 0.0);
    let start = vec2f(side*9.0*icon.loop_scale,select(icon.rest_y,icon.form_y,icon.mode.y > 0.0));
    let d = b.xy-start;
    var mid = start + vec2f(side*max(70.0*lane.scale,0.5*length(d)),0) + 0.25*d;
    let reach = 346.0 * lane.scale - 8.0;
    mid.x = clamp(mid.x, lane.fit_origin.x-reach, lane.fit_origin.x+reach);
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
    let hue = select(0.0, bodies[SYSTEMS + dest].label.y, lane.family > 0.5);
    let tone = select(2.0, 4.0 * hue + select(2.999, 1.999, tail), hue > 0.0);
    return Particle(vec4f(xy,light,0.3),vec4f(dir*select(14.0,9.0,tail),rad,0.6),vec4f(1,tone,1,0));
}

@compute @workgroup_size(64)
fn advance(@builtin(global_invocation_id) id: vec3u) {
    let i = id.x;
    if i >= viewport.count { return; }
    if i < icon.active_count {
        // Rebase once even when the host redraws without advancing the clock.
        if i<select(640u,1280u,neural()) && icon.shift_y!=0.0 { rows[i].a0.y += icon.shift_y; }
        if viewport.step>0u { rows[i] = spring(i,seeds[i%select(640u,1280u,neural())]); }
        return;
    }
    if i >= u32(bodies[ORBIT].motion.y) {
        let slot = i-u32(bodies[ORBIT].motion.y);
        let wave_grains = u32(bodies[ORBIT].motion.z);
        if koi() {
            // Outside a launch, the same grains are the rain on the pond.
            if slot < wave_grains && lane.wave_age < 0.0 {rows[i] = koi_pond(slot);}
            else if slot < wave_grains {rows[i] = koi_drop(slot);}
            else {rows[i] = koi_stone(slot-wave_grains);}
            return;
        }
        if neural() {
            if slot < wave_grains {rows[i] = lightning(slot);}
            else {rows[i] = potential(slot-wave_grains);}
            return;
        }
        if slot < wave_grains {
            rows[i] = genesis_wave(i,slot,lane.wave_age);
        } else {
            rows[i] = comet(i,slot-wave_grains);
        }
        return;
    }
    let s = seeds[i];

    if koi() {rows[i] = koi_thread(s); return;}
    if neural() {rows[i] = nerve(s); return;}
    if s.id.x == 0.0 { rows[i] = Particle(); return; }
    if s.id.x == 1.0 { rows[i] = trail(s); return; }
    let b = bodies[u32(s.id.y)];
    var p = world(s,b);
    rows[i] = transition(s,b,p);
}
