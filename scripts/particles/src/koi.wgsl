// Koi Pond's orbit. Each thread is a gold koi swimming its seat on the pond, and its subagents swim alongside as
// minnows. Its tail leaves soft arcs that widen where it swam. A send skips a stone across the water to the koi.
// A launch drops into the pond and its rings carry the new koi up through the surface.
// Two very large, faint rings drift out from Rook's loop across the whole pond, so the water never stops.
// Slots match nerve(): 256 body, 160 water, 32 per minnow.

// The pond tilts away from the viewer, as in the presence forms.
const KOI_UP = vec3f(0.0,-0.78,0.62);
const KOI_LEN = 2.9;
const KOI_PI = 3.14159265;

// A way on screen laid into the tilted pond.
fn koi_laid(way: vec2f, drag: vec3f) -> vec3f {
    var dir = drag + vec3f(way.x,way.y,way.y*0.78/0.62)*2.5;
    dir -= KOI_UP*dot(dir,KOI_UP);
    return dir/max(length(dir),0.0001);
}

fn koi_heading(i: u32) -> vec3f {
    // Face along the orbit on screen, laid into the tilted pond, so the koi points down the curve its ripples trace.
    return koi_laid(koi_back(i,0.0).zw,bodies[bud_base(i)+3u].motion.xyz);
}

// The swimming wave as a sideways offset, in body lengths.
fn koi_sway(u: f32, now: f32, phase: f32, flex: f32) -> f32 {
    return flex*0.07*(0.2+1.4*u*u)*sin(TAU*0.8*u-4.4*now+phase);
}
fn koi_girth(u: f32) -> f32 {
    let nose = saturate(u/0.2);
    return 0.15*sqrt(1.0-(1.0-nose)*(1.0-nose))*(1.0-0.74*smoothstep(0.32,1.0,u));
}

struct KoiGrain { p: vec3f, n: vec3f, power: f32, eye: bool }

// One grain of a koi of length 1 in its own frame: x forward, y to the side, z up. Small fish skip the fins.
fn koi_grain(j: u32, count: u32, now: f32, phase: f32, flex: f32, fins: bool) -> KoiGrain {
    // Jitter the lattice so the body reads as scales, not a grid of dots.
    let f = (f32(j)+0.5+0.8*(fract(f32(j)*0.754877)-0.5))/f32(count);
    let v = fract(f32(j)*0.618034+phase+0.09*fract(f32(j)*0.311));
    let body_end = select(0.72,0.5,fins);
    if f < body_end {
        let u = f/body_end;
        // The grains gather on four lines along the body. From above they read as its outline and its spine.
        let around = TAU*fract(v+0.17*now);
        let a = around-0.225*sin(4.0*around);
        let r = koi_girth(u)*select(0.7,1.0,fins);
        let s = sin(a);
        let along = 0.5-u;
        let side = koi_sway(u,now,phase,flex) + r*cos(a);
        let p = vec3f(along,side,r*s*select(0.62,0.92,s>0.0));
        let head = 1.0-smoothstep(0.07,0.24,u);
        // Three deep patches: a saddle behind the head, one down a flank and a band before the tail.
        let saddle = smoothstep(0.27,0.32,u)*(1.0-smoothstep(0.38,0.43,u))*smoothstep(-0.1,0.4,s);
        let flank = smoothstep(0.5,0.55,u)*(1.0-smoothstep(0.62,0.67,u))*smoothstep(-0.15,0.35,-cos(a)*sign(sin(3.0*phase)));
        let mark = min(1.0,saddle+flank+smoothstep(0.76,0.81,u)*(1.0-smoothstep(0.87,0.92,u)));
        let scale = pow(0.5+0.5*cos(u*58.0-2.2*now+4.0*cos(a)),10.0);
        let power = (0.78+0.22*s)*(0.85+0.85*head-0.62*mark+0.5*scale);
        return KoiGrain(p,vec3f(0.0,cos(a),s),power,false);
    }
    if fins && f < 0.66 {
        // Two long pectoral fins that flap slowly out of step.
        let k = select(-1.0,1.0,f<0.58);
        let a = fract((f-body_end)*12.5);
        let b = v;
        let r = koi_girth(0.2);
        // Short fins that scull back and forward, out of step with each other.
        let ang = 0.5+0.75*b+0.24*sin(2.2*now+phase+1.3*k);
        let reach = 0.24*a*(0.78+0.22*sin(KOI_PI*b));
        let flap = sin(2.2*now+phase+1.3*k-2.2*a+b);
        let root = vec3f(0.3-0.05*b,koi_sway(0.2,now,phase,flex)+k*r*0.7,-0.3*r);
        let p = root + vec3f(-sin(ang),k*cos(ang),0.0)*reach + vec3f(0,0,reach*(0.42*a*flap-0.12));
        return KoiGrain(p,vec3f(0,0,1),0.4*(0.55+0.6*pow(cos(b*8.0*KOI_PI),2.0))*(1.0-0.4*a),false);
    }
    if fins && f < 0.72 {
        let a = fract((f-0.66)/0.06);
        let u = 0.24+0.42*a;
        let h = 0.14*pow(sin(KOI_PI*a),0.6)*(1.0-0.3*a);
        let lean = sin(TAU*a-2.6*now+phase);
        let p = vec3f(0.5-u,koi_sway(u,now,phase,flex)+v*v*h*0.4*lean,koi_girth(u)*0.85+v*h);
        return KoiGrain(p,vec3f(0,1,0),0.58*(0.65+0.5*pow(cos(a*11.0*KOI_PI),2.0)),false);
    }
    let tail_end = select(1.0,0.95,fins);
    if f < tail_end {
        // The forked butterfly tail fans out sideways and billows.
        let g = (f-0.72)/(tail_end-0.72);
        let k = select(-1.0,1.0,g<0.5);
        let a = fract(g*2.0);
        let b = v;
        let ang = k*(0.06+0.42*b);
        let reach = select(0.26,0.42,fins)*a*(0.5+0.5*pow(b,0.6));
        let swing = flex*sin(TAU*0.8-4.4*now+phase-2.0*a);
        let billow = sin(2.1*now+2.6*b+3.0*a+phase);
        let root = vec3f(-0.47,koi_sway(0.97,now,phase,flex),0.0);
        let p = root + vec3f(-cos(ang),sin(ang),0.0)*reach + vec3f(0,swing*0.13*a,0.07*a*a*billow);
        return KoiGrain(p,vec3f(0,0,1),0.64*(0.55+0.6*pow(cos(b*10.0*KOI_PI),2.0))*(1.0-0.45*a*a),false);
    }
    let k = select(-1.0,1.0,f<0.975);
    let r = koi_girth(0.07);
    let eye = vec3f(0.43,koi_sway(0.07,now,phase,flex)+k*r*0.78,r*0.42);
    let jitter = vec3f(fract(v*7.0),fract(v*13.0),fract(v*29.0))-0.5;
    return KoiGrain(eye+jitter*0.02,vec3f(0,k,0.4),1.9,true);
}

fn koi_light(n: vec3f, power: f32, rand: f32) -> f32 {
    let face = n*select(1.0,-1.0,n.z<0.0);
    let rim = pow(max(0.0,1.0-abs(n.z)),3.0);
    let sun = max(0.0,dot(face,vec3f(-0.66,-0.64,0.39)));
    let spec = pow(max(0.0,dot(face,vec3f(-0.44,-0.41,0.798))),18.0);
    return (0.29+1.47*sun+1.64*rim+1.92*spec)*(0.42+0.76*rand)*power;
}

// A ring on the pond around c. Grain m of count sits on it, with a slight crest. The grains sit unevenly and slide
// along the ring as it widens, so two rings never line up into spokes.
fn koi_ring(c: vec3f, side: vec3f, fwd: vec3f, r: f32, m: u32, count: u32, now: f32) -> vec3f {
    let a = TAU*(f32(m)+0.5+0.42*sin(f32(m)*2.399+0.19*r+1.7*now))/f32(count) + 0.4*now;
    return c + (fwd*cos(a)+side*sin(a))*r*(1.0+0.035*sin(5.0*a+3.0*now)) + KOI_UP*0.6*sin(7.0*a-2.0*now);
}

// Where a koi was on its orbit `dth` radians ago, as a screen offset from where it is now, and the way it swam there.
fn koi_back(i: u32, dth: f32) -> vec4f {
    let th = bodies[SYSTEMS+i].place.w;
    let ahead = select(-1.0,1.0,bodies[SYSTEMS+i].label.x>=0.0);
    let pt = orbit_at(th-dth).xy;
    let along = orbit_at(th-dth+0.01*ahead).xy-pt;
    return vec4f(pt-orbit_at(th).xy, along/max(length(along),0.0001));
}

// Screen pixels the orbit covers per radian at a koi.
fn koi_pace(i: u32) -> f32 {
    let th = bodies[SYSTEMS+i].place.w;
    return max(length(orbit_at(th+0.01).xy-orbit_at(th).xy)/0.01,1.0);
}

// A water grain. `along` is the way its ripple runs on screen: the grain draws as a short dash that way, so a ring
// reads as a line of water and not as a row of dots.
fn koi_mote(xy: vec2f, z: f32, light: f32, radius: f32, tag: f32, along: vec2f) -> Particle {
    if !unmasked(xy) { return Particle(); }
    let depth = clamp(z/64.0,-1.0,1.0);
    let dash = along/max(length(along),0.0001)*72.0;
    return Particle(vec4f(xy,light*(0.84+0.24*depth),depth), vec4f(dash,radius*perspective(z),0.58), vec4f(1,1,1,tag));
}

fn koi_thread(s: Seed) -> Particle {
    let i = u32(s.id.y);
    let j = u32(s.id.z);
    let base = bud_base(i);
    let node = bodies[i].place;
    let rec = bodies[SYSTEMS+i];
    let birth = rec.motion.y;
    let end = rec.motion.z;
    if birth<0.0 || end>=2.0 { return Particle(); }
    let seed = bodies[base+1u].motion.z;
    let q = bodies[base+4u].motion;
    let asking = q.x>=0.0 && q.y<0.0 && end<0.0;
    let still = viewport.reduced_motion!=0u;
    let now = select(viewport.elapsed,0.0,still);
    let k = bodies[base].motion.w;
    let energy = lane.open*node.w;
    let tint = select(0.0,4.0*rec.label.y+0.35,lane.family>0.0 && rec.label.y>0.0);
    let center = center3(i);
    let len = KOI_LEN*k*node.z/perspective(center.z);
    let hit = rec.label.z;
    let phase = TAU*seed;
    let rand = fract(f32(j)*0.754877666+seed);
    let beat = select(0.0,heartbeat(q,1.0),asking);
    let fwd = koi_heading(i);
    let side = normalize(cross(KOI_UP,fwd));
    let up = cross(fwd,side);
    // The koi comes up through the surface when it is born and leaps a little when a send lands.
    let rise = select(smoothstep(0.0,0.9,birth),1.0,still);
    let leap = select(sin(KOI_PI*saturate(hit/0.7))*(1.0-saturate(hit/0.7)*0.3),0.0,still || hit>=0.7);
    let dive = select(smoothstep(0.0,1.1,end),0.0,end<0.0);
    let lift = up*len*(0.32*leap-0.55*(1.0-rise)-0.6*dive);
    let fade = rise*(1.0-dive);

    if j>=256u && j<352u {
        // The wake: the tail leaves a ripple in the water. It stays where it was born, widens and fades, so the koi
        // trails three soft arcs along the curve it swam, each older one larger and fainter.
        let m = j-256u;
        let ring = m/32u;
        let age = fract(now/3.0+f32(ring)/3.0+seed);
        let unit = len*perspective(center.z);
        let speed = abs(rec.label.x)*koi_pace(i)*k;
        let ago = 3.0*age*min(1.0,2.2*unit/max(speed*3.0,0.001));
        let back = koi_back(i,rec.label.x*ago);
        // The arc opens the way the koi swam when it left it.
        let was = koi_laid(back.zw,vec3f(0.0));
        let across = normalize(cross(KOI_UP,was));
        let u = (f32(m%32u)+0.5)/32.0;
        let a = 2.6*(u-0.5)+0.07*sin(7.0*u+2.0*now+f32(ring));
        let r = len*(0.12+0.5*sqrt(age));
        let p = center-fwd*len*0.5+lift*0.2+(across*sin(a)-was*cos(a))*r+KOI_UP*0.5*sin(9.0*u-2.0*now);
        let moving = 0.35+0.65*smoothstep(0.0,0.03,abs(rec.label.x));
        let light = 0.42*pow(1.0-age,1.5)*smoothstep(0.0,0.1,age)*(1.0-pow(abs(2.0*u-1.0),4.0))*moving*fade;
        let dash = project(p+across*cos(a)+was*sin(a))-project(p);
        return koi_mote(project(p)+back.xy*k,p.z,energy*light*(0.7+0.4*rand),0.9,-2.0,dash);
    }
    if j>=352u && j<416u {
        // Surface rings: at birth, when a send lands, while the thread waits on the owner, and as the koi dives.
        let m = (j-352u)%32u;
        let inner = j>=384u;
        var r = 0.0;
        var light = 0.0;
        if birth<1.5 {
            let b = birth-select(0.0,0.14,inner);
            if b>0.0 { r = len*(0.25+1.35*sqrt(b)); light = 1.7*pow(1.0-saturate(b/1.5),2.0); }
        }
        if hit<1.3 {
            let h = hit-select(0.0,0.12,inner);
            let lh = 1.9*pow(1.0-saturate(h/1.3),2.0);
            if h>0.0 && lh>light { r = len*(0.3+1.5*pow(h,0.6)); light = lh; }
        }
        if asking {
            let lb = 0.35+1.6*heartbeat(q,select(1.0,0.7,inner));
            if lb>light { r = len*(select(0.95,0.62,inner)+0.12*beat); light = lb; }
        }
        if end>=0.0 && end<1.4 {
            let le = 1.4*pow(1.0-end/1.4,2.0);
            if le>light { r = len*(0.3+1.4*sqrt(end)); light = le; }
        }
        if light<=0.0 {
            // The pond itself: while a koi has no ring of its own, its water grains ride two very large, faint rings
            // that drift out from Rook's loop across the whole pond. They stay well under the koi in brightness.
            if still { return Particle(); }
            let cycle = fract(now/18.0+select(0.0,0.5,inner));
            let wide = 62.0+130.0*cycle;
            let a = TAU*(f32(m)+0.5+0.4*sin(f32(m)*2.399+40.0*seed))/32.0+TAU*seed+0.03*now;
            let east = vec3f(1.0,0.0,0.0);
            let north = normalize(cross(east,KOI_UP));
            let p = (east*cos(a)+north*sin(a))*wide*(1.0+0.02*sin(3.0*a+0.5*now))+KOI_UP*0.8*sin(5.0*a-0.9*now);
            let glow = 0.17*pow(sin(KOI_PI*cycle),0.8)*fade*(0.6+0.7*rand);
            return koi_mote(project(p),p.z,energy*glow,1.1,-2.0,project(p+north*cos(a)-east*sin(a))-project(p));
        }
        if still && !asking { return Particle(); }
        let p = koi_ring(center,side,fwd,r,m,32u,now);
        let next = koi_ring(center,side,fwd,r,m,32u,now+0.05);
        let tag = select(-2.0,max(beat,0.3),asking);
        return koi_mote(project(p),p.z,energy*light*(0.6+0.7*rand),1.15,tag,project(next)-project(p));
    }
    if j>=416u {
        // Minnows: each subagent swims alongside its koi, tucking in and out of formation.
        let slot = (j-416u)/32u;
        let bud = bodies[base+slot].place;
        if bud.x<0.0 || bud.y>=0.18 { return Particle(); }
        let m = (j-416u)%32u;
        let age = min(bud.x,birth-0.67)-0.16*bud.w;
        let grow = select(smoothstep(0.0,0.41,age),1.0,still)*(1.0-smoothstep(0.0,0.18,bud.y));
        let rank = bud.w;
        let wing = select(-1.0,1.0,(u32(rank)%2u)==0u);
        let row = floor(rank*0.5);
        let wander = vec2f(sin(1.3*now+TAU*bud.z),cos(0.9*now+5.0*bud.z));
        let spot = fwd*len*(0.05-0.34*row+0.06*wander.x) + side*wing*len*(0.62+0.08*row+0.07*wander.y);
        let mf = normalize(fwd+side*0.12*wander.y);
        let ms = normalize(cross(KOI_UP,mf));
        let g = koi_grain(m,32u,now*1.4+bud.z,TAU*bud.z,1.1,false);
        let size = len*0.34;
        let at = center + spot*grow + lift*0.5;
        let p = at + (mf*g.p.x+ms*g.p.y+KOI_UP*g.p.z)*size*grow;
        let n = normalize(mf*g.n.x+ms*g.n.y+KOI_UP*g.n.z);
        let light = koi_light(n,g.power,rand)*0.9*grow*fade;
        return mote(p,energy*light,1.1,tint,0.0);
    }

    // The koi.
    // Each koi keeps its own tempo, and it kicks and glides. It banks toward the middle of the pond as it rounds it.
    let pace = now*(0.85+0.3*seed);
    let surge = 0.8+0.28*sin(1.28*pace+2.3*phase);
    let g = koi_grain(j,256u,pace,phase,(1.0+0.6*leap)*surge,true);
    let bank = 0.32*dot(normalize(-center),side);
    let wing = side*cos(bank)+up*sin(bank);
    let top = up*cos(bank)-side*sin(bank);
    var p = center + (fwd*g.p.x+wing*g.p.y+top*g.p.z)*len + lift;
    let n = normalize(fwd*g.n.x+wing*g.n.y+top*g.n.z);
    var light = koi_light(n,g.power,rand);
    // Grains under the waterline read dimmer while the koi rises or dives.
    light *= mix(1.0,0.25+0.75*smoothstep(-0.2,0.15,dot(p-center,up)/len+0.4),1.0-fade);
    light *= fade;
    let flare = select(exp(-pow(abs(hit-0.06)/0.15,2.0)),0.0,still);
    light *= 1.0+1.4*flare+0.8*beat;
    if g.eye { light = 1.6*fade; }
    p += turbulence(p/16.0,now)*0.3;
    let rim = pow(max(0.0,1.0-abs(n.z)),3.0);
    var tag = select(0.0,-1.0,g.eye);
    if beat>0.0 || (asking && rim>0.35 && !g.eye) {
        tag = max(beat,select(0.0,0.24,asking));
    }
    return mote(p,energy*light,1.12+0.5*rand,select(tint,0.0,g.eye),tag);
}

// A send: a stone skips from Rook across the pond to its koi, leaving a ring at each touch.
fn koi_stone(slot: u32) -> Particle {
    let send = bodies[THROWS+slot/72u].place;
    let i = u32(send.x);
    let j = slot%72u;
    let age = send.y;
    let still = viewport.reduced_motion!=0u;
    if age<0.0 || (still && j>=12u) { return Particle(); }
    let end = center3(i);
    let span = length(end);
    let hops = 4.0;
    let rand = fract(f32(j)*0.754877666);
    let pulse = smoothstep(0.0,0.06,age)*(1.0-smoothstep(0.7,0.75,age));
    let t = select(1.0-pow(1.0-saturate(age/0.75),2.0),1.0,still);
    if j<12u {
        let p = stone_at(end,span,hops,t) + sphere_sample(j,12u,age*9.0)*vec3f(3.4,2.0,3.4)*pow(rand,0.33);
        return mote(p,select(2.1,0.4,still)*pulse*lane.open,1.6,0.0,-1.0);
    }
    if j<32u {
        let f = f32(j-12u)/20.0;
        let back = max(0.0,t-0.05*f);
        let p = stone_at(end,span,hops,back) + sphere_sample(j,20u,age*6.0)*(0.6+2.4*f);
        var grain = mote(p,pulse*lane.open*0.9*(1.0-f),1.2,0.0,-1.0);
        let ahead = project(stone_at(end,span,hops,min(1.0,t+0.01)))-project(stone_at(end,span,hops,max(0.0,t-0.01)));
        grain.a1 = vec4f(ahead*20.0,grain.a1.zw);
        return grain;
    }
    // Three touch rings, 13 grains each. The fourth touch is the koi's own ring.
    let ring = min(2u,(j-32u)/13u);
    let m = (j-32u)%13u;
    let touch = f32(ring+1u)/hops;
    let at = 0.75*(1.0-sqrt(1.0-touch));
    let rage = age-at;
    if rage<0.0 || j>=71u { return Particle(); }
    let c = end*touch;
    let fwd = end/max(span,0.001);
    let side = normalize(cross(KOI_UP,fwd));
    let r = 3.0+22.0*sqrt(rage);
    let p = koi_ring(c,side,fwd,r,m,13u,age+2.1*f32(ring));
    let next = koi_ring(c,side,fwd,r,m,13u,age+2.1*f32(ring)+0.05);
    let light = 1.9*pow(1.0-saturate(rage/0.9),2.0)*lane.open;
    return koi_mote(project(p),p.z,light,1.25,select(-2.0,-1.0,m%3u==0u),project(next)-project(p));
}

// The stone runs straight at the koi and bounces off the water, each hop lower than the last.
fn stone_at(end: vec3f, span: f32, hops: f32, t: f32) -> vec3f {
    let h = abs(sin(KOI_PI*hops*t))*pow(1.0-t,0.7)*min(18.0,0.14*span);
    return end*t + KOI_UP*h;
}

// A launch: a drop falls into the pond. Rings spread, a crown splashes up, and an arc of water reaches each new
// koi, which then rises through its own ring.
fn koi_drop(slot: u32) -> Particle {
    let age = lane.wave_age;
    let count = u32(icon.soma.w);
    if viewport.reduced_motion!=0u { return Particle(); }
    let f = fract(f32(slot)*0.618034);
    let side = vec3f(1.0,0.0,0.0);
    let fwd = normalize(cross(side,KOI_UP));
    if slot<192u {
        let ring = slot/48u;
        let rage = age-0.09*f32(ring);
        if rage<0.0 { return Particle(); }
        let grow = 1.0-pow(1.0-saturate(rage/0.9),2.0);
        let r = 8.0+(64.0+16.0*f32(ring))*grow;
        let turn = age*0.5+2.1*f32(ring);
        let p = koi_ring(vec3f(0.0),side,fwd,r,slot%48u,48u,turn);
        let next = koi_ring(vec3f(0.0),side,fwd,r,slot%48u,48u,turn+0.05);
        let light = 1.7*pow(1.0-saturate(rage/0.9),1.5);
        return koi_mote(project(p),p.z,light*lane.open,1.25,select(-2.0,-1.0,slot%2u==0u),project(next)-project(p));
    }
    if slot<288u {
        let k = slot-192u;
        let a = TAU*f32(k)/96.0+0.4*f;
        let speed = 30.0+26.0*f;
        let rise = 34.0+20.0*fract(f*7.0);
        let h = rise*age-70.0*age*age;
        if h<-1.0 { return Particle(); }
        let p = (side*cos(a)+fwd*sin(a))*(5.0+speed*age) + KOI_UP*h;
        return mote(p,1.6*(1.0-saturate(age/0.8))*lane.open,1.2,0.0,-1.0);
    }
    if slot<384u {
        // One crest of the splash runs out across the pond to each new koi, and the koi rises as it arrives.
        if count==0u { return Particle(); }
        let k = slot-288u;
        let i = u32(bodies[bud_base(k%count)].label.x);
        let end = center3(i);
        let samples = (96u+count-1u-k%count)/count;
        let u = f32(k/count)/f32(max(1u,samples-1u));
        let reach = saturate((age-0.04)/0.42);
        let run = 1.0-pow(1.0-reach,1.7);
        let out = end/max(length(end),0.001);
        let across = normalize(cross(KOI_UP,out));
        // The crest is widest as it leaves and closes onto the koi.
        let w = (u-0.5)*mix(1.5,0.5,run) + 0.05*sin(9.0*u+7.0*age);
        let rim = (out*cos(w)+across*sin(w))*length(end)*run;
        let p = rim + KOI_UP*(1.6*sin(KOI_PI*run)+0.6*sin(11.0*u-9.0*age));
        let fade = smoothstep(0.0,0.08,reach)*(1.0-smoothstep(0.42,0.62,age))*(1.0-pow(abs(2.0*u-1.0),3.0));
        let dash = project(rim+(across*cos(w)-out*sin(w)))-project(rim);
        return koi_mote(project(p),p.z,1.5*fade*lane.open,1.25,select(-1.0,-2.0,k%3u!=0u),dash);
    }
    let k = slot-384u;
    let a = TAU*f32(k)/96.0;
    let r = 10.0+(84.0+16.0*f)*(1.0-pow(1.0-saturate(age/(0.55+0.4*f)),2.0));
    let p = (side*cos(a)+fwd*sin(a))*r + KOI_UP*0.8*sin(9.0*a);
    return mote(p,1.1*pow(1.0-saturate(age/0.96),2.0)*lane.open,1.2,0.0,0.0);
}
