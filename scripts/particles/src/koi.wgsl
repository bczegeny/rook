// Koi Pond's orbit. Each thread is a gold koi swimming its seat on the pond, and its subagents swim alongside as
// fry. Its tail leaves soft arcs that widen where it swam. A send skips a stone across the water to the koi.
// A launch drops into the pond and its rings carry the new koi up through the surface.
// Soft rings keep blooming across the whole pond like light rain, so the water never stops.
// Slots match nerve(): 256 body, 160 water, 32 per fry.

// The pond tilts away from the viewer, as in the presence forms.
const KOI_UP = vec3f(0.0,-0.78,0.62);
// A koi shows more of its back than the water does, so it keeps its shape on the far side of the pond.
const KOI_BACK = vec3f(0.0,-0.34,0.94);
const KOI_LEN = 3.7;
const KOI_PI = 3.14159265;
const CREAM_LIGHT = 1.15;
const GOLD_LIGHT = 1.5;
const FRY_LIGHT = 1.2;
const POND_LIGHT = 0.7;

// A way on screen laid into a plane that faces `up`.
fn koi_laid(way: vec2f, drag: vec3f, up: vec3f) -> vec3f {
    var dir = drag + vec3f(way.x,way.y,-way.y*up.y/up.z)*2.5;
    dir -= up*dot(dir,up);
    return dir/max(length(dir),0.0001);
}

fn koi_heading(i: u32) -> vec3f {
    // Face along the orbit on screen, laid into the tilted pond, so the koi points down the curve its ripples trace.
    return koi_laid(koi_back(i,0.0).zw,bodies[bud_base(i)+3u].motion.xyz,KOI_BACK);
}

// The swimming wave as a sideways offset, in body lengths. `s` runs from the nose to the tip of the tail.
fn koi_sway(s: f32, now: f32, phase: f32, flex: f32) -> f32 {
    return flex*0.075*(0.12+1.25*s*s)*sin(TAU*0.85*s-4.4*now+phase);
}
// Half the width of a koi seen from above, by the way along its body.
fn koi_girth(u: f32) -> f32 {
    let nose = saturate(u/0.18);
    return 0.105*sqrt(1.0-(1.0-nose)*(1.0-nose))*(1.0-0.78*smoothstep(0.28,1.0,u));
}

struct KoiGrain { p: vec3f, power: f32, cream: bool }

// One grain of a koi of length 1 in its own frame: x forward, y to the side, z up. The koi is drawn as it looks from
// above: a filled pale body with deep gold patches, two pectoral fins and a long forked tail that trails the wave.
fn koi_grain(j: u32, now: f32, phase: f32, flex: f32) -> KoiGrain {
    let h = fract(f32(j)*0.618034+0.37*phase);
    if j < 159u {
        // The grains fill the body evenly and lean to its edge, so the outline stays crisp at a small size.
        let x = (f32(j)+0.5)/159.0;
        let u = x*(0.5+0.5*x);
        let v = 2.0*h-1.0;
        let across = sign(v)*pow(abs(v),0.7);
        let r = koi_girth(u);
        let s = 0.64*u;
        let p = vec3f(0.5-s,koi_sway(s,now,phase,flex)+across*r,0.5*r*sqrt(1.0-across*across));
        // Each koi wears its own patches: saddles across the back, and on some a cap on the head.
        let q = 8.0*u+phase;
        let cap = u<0.17 && abs(across)<0.7 && sin(5.0*phase)>0.0;
        let mark = cap || sin(q)+0.7*sin(1.9*q+2.4*across+2.0*phase)>0.3;
        let power = (0.8+0.35*(1.0-across*across))*(1.3-0.3*smoothstep(0.05,0.3,u));
        return KoiGrain(p,power,!mark);
    }
    if j < 195u {
        // The pectoral fins scull back and forward, out of step with each other.
        let i = j-159u;
        let k = select(-1.0,1.0,(i&1u)==0u);
        let a = sqrt((f32(i/2u)+0.5)/18.0);
        let ang = 1.75+0.8*h+0.22*sin(2.2*now+phase+1.3*k);
        let reach = 0.19*a*(0.75+0.25*sin(KOI_PI*h));
        let root = vec3f(0.34,koi_sway(0.16,now,phase,flex)+k*koi_girth(0.25)*0.85,0.0);
        return KoiGrain(root+vec3f(cos(ang),k*sin(ang),0.0)*reach,0.55*(1.0-0.5*a),false);
    }
    // The tail fans out and carries the body's wave on, so each beat rolls out through it.
    let a = sqrt((f32(j)-194.5)/61.0);
    let b = 2.0*h-1.0;
    let ang = 0.55*b;
    let reach = 0.37*a*(0.7+0.3*pow(abs(b),1.5));
    let s = 0.64+reach*cos(ang);
    let p = vec3f(0.5-s,koi_sway(s,now,phase,flex)+sin(ang)*reach,0.0);
    return KoiGrain(p,0.75*(1.0-0.6*a)*(0.6+0.4*pow(cos(9.0*b),2.0)),false);
}

// A fry: a small pale fish drawn as one filled shape with a tail. A subagent swims beside its koi as one of these.
fn koi_fry(m: u32, now: f32, phase: f32) -> KoiGrain {
    let h = fract(f32(m)*0.618034+phase);
    if m < 20u {
        let x = (f32(m)+0.5)/20.0;
        let u = x*(0.5+0.5*x);
        let s = 0.6*u;
        return KoiGrain(vec3f(0.5-s,koi_sway(s,now,phase,1.3)+(2.0*h-1.0)*1.5*koi_girth(u),0.0),1.0,true);
    }
    let a = sqrt((f32(m)-19.5)/12.0);
    let s = 0.6+0.4*a;
    return KoiGrain(vec3f(0.5-s,koi_sway(s,now,phase,1.3)+0.16*a*(2.0*h-1.0),0.0),0.8*(1.0-0.5*a),false);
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
    return koi_dash(xy,z,light,radius,tag,along,72.0);
}
// The same grain with a dash of its own length. A close-set ring takes a long dash and joins up into one line.
fn koi_dash(xy: vec2f, z: f32, light: f32, radius: f32, tag: f32, along: vec2f, long: f32) -> Particle {
    if !unmasked(xy) { return Particle(); }
    let depth = clamp(z/64.0,-1.0,1.0);
    let dash = along/max(length(along),0.0001)*long;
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
    let side = normalize(cross(KOI_BACK,fwd));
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
        let was = koi_laid(back.zw,vec3f(0.0),KOI_UP);
        let across = normalize(cross(KOI_UP,was));
        let u = (f32(m%32u)+0.5)/32.0;
        let a = 2.6*(u-0.5)+0.07*sin(7.0*u+2.0*now+f32(ring));
        let r = len*(0.12+0.5*sqrt(age));
        let p = center-fwd*len*0.5+lift*0.2+(across*sin(a)-was*cos(a))*r+KOI_UP*0.5*sin(9.0*u-2.0*now);
        let moving = 0.35+0.65*smoothstep(0.0,0.03,abs(rec.label.x));
        let light = 0.42*pow(1.0-age,1.5)*smoothstep(0.0,0.1,age)*(1.0-pow(abs(2.0*u-1.0),4.0))*moving*fade;
        let dash = project(p+across*cos(a)+was*sin(a))-project(p);
        return koi_dash(project(p)+back.xy*k,p.z,energy*light*(0.7+0.4*rand),0.9,-2.0,dash,215.0);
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
        if light<=0.0 { return Particle(); }
        if still && !asking { return Particle(); }
        // The ring lies on the water, which tilts more than the koi does.
        let wf = koi_laid(koi_back(i,0.0).zw,vec3f(0.0),KOI_UP);
        let ws = normalize(cross(KOI_UP,wf));
        let p = koi_ring(center,ws,wf,r,m,32u,now);
        let next = koi_ring(center,ws,wf,r,m,32u,now+0.05);
        let tag = select(-2.0,max(beat,0.3),asking);
        return koi_mote(project(p),p.z,energy*light*(0.6+0.7*rand),1.15,tag,project(next)-project(p));
    }
    if j>=416u {
        // Fry: each subagent swims alongside its koi, tucking in and out of formation.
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
        let ms = normalize(cross(KOI_BACK,mf));
        let g = koi_fry(m,now*1.6+bud.z,TAU*bud.z);
        let size = len*0.4;
        let at = center + spot*grow + lift*0.5;
        let p = at + (mf*g.p.x+ms*g.p.y)*size*grow;
        return mote(p,energy*g.power*FRY_LIGHT*grow*fade,1.15,select(tint,0.0,g.cream),select(0.0,-1.0,g.cream));
    }

    // The koi.
    // Each koi keeps its own tempo, and it kicks and glides. It banks toward the middle of the pond as it rounds it.
    let pace = now*(0.85+0.3*seed);
    let surge = 0.8+0.28*sin(1.28*pace+2.3*phase);
    let g = koi_grain(j,pace,phase,(1.0+0.6*leap)*surge);
    let bank = 0.32*dot(normalize(-center),side);
    let wing = side*cos(bank)+up*sin(bank);
    let top = up*cos(bank)-side*sin(bank);
    var p = center + (fwd*g.p.x+wing*g.p.y+top*g.p.z)*len + lift;
    var light = g.power*(0.88+0.24*rand)*select(GOLD_LIGHT,CREAM_LIGHT,g.cream);
    // Grains under the waterline read dimmer while the koi rises or dives.
    light *= mix(1.0,0.25+0.75*smoothstep(-0.2,0.15,dot(p-center,up)/len+0.4),1.0-fade);
    light *= fade;
    let flare = select(exp(-pow(abs(hit-0.06)/0.15,2.0)),0.0,still);
    light *= 1.0+1.4*flare+0.8*beat;
    p += turbulence(p/16.0,now)*0.3;
    // A koi that waits on the owner turns its patches and fins amber, and its whole body flushes on each beat.
    var tag = select(0.0,-1.0,g.cream);
    if asking && (beat>0.05 || !g.cream) { tag = max(beat,0.24); }
    return mote(p,energy*light,1.15+0.25*rand,select(tint,0.0,g.cream),tag);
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

// The pond at rest: four raindrops fall in turn, each at its own pace and each in a new place. Every one blooms into
// two soft rings that widen and fade, so the whole surface keeps rippling, with one koi out or with many.
fn koi_pond(slot: u32) -> Particle {
    if viewport.reduced_motion!=0u { return Particle(); }
    let k = f32(slot/120u);
    let m = slot%120u;
    let inner = m>=72u;
    let lap = viewport.elapsed/(5.0+0.8*k)+0.37*k;
    let age = fract(lap)-select(0.0,0.16,inner);
    if age<0.0 { return Particle(); }
    let n = floor(lap);
    let h = fract(sin(vec2f(n*12.9898+k*78.233,n*39.346+k*11.135))*43758.5453);
    let c = vec3f((2.0*h-1.0)*vec2f(330.0,190.0),0.0);
    let east = vec3f(1.0,0.0,0.0);
    let north = normalize(cross(east,KOI_UP));
    let count = select(72.0,48.0,inner);
    let a = TAU*(f32(select(m,m-72u,inner))+0.5)/count;
    let r = (3.0+30.0*(1.0-pow(1.0-age,2.0)))*select(1.0,0.6,inner);
    let p = c+(east*cos(a)+north*sin(a))*r;
    let light = POND_LIGHT*pow(1.0-age,1.6)*smoothstep(0.0,0.04,age)*(0.75+0.25*sin(2.0*a+20.0*h.x+0.6*viewport.elapsed));
    return koi_dash(project(p),p.z,light*lane.open,1.05,-2.0,project(p+north*cos(a)-east*sin(a))-project(p),215.0);
}
