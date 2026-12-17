// Look.paper.w selects the choreography independently of the loop preference.
fn neural() -> bool { return look.paper.w == 1.0; }

fn bud_base(i: u32) -> u32 { return 16u + i*6u; }

fn unmasked(xy: vec2f) -> bool {
    for (var k=0u; k<lane.planet_count; k++) {
        let label = bodies[bud_base(k)+2u].motion;
        if label.w>0.0 && xy.x>label.x-4.0 && xy.x<label.y+4.0 && xy.y>label.z-4.0 && xy.y<label.z+26.0 {return false;}
    }
    return true;
}

// The CPU fits the projected centers to the available screen. Recover their world positions
// so the shell, children, path and packets share a camera at z = 320.
fn perspective(z: f32) -> f32 { return 320.0 / max(1.0, 320.0-z); }
fn project(p: vec3f) -> vec2f { return icon.anchor + p.xy*perspective(p.z); }
fn center3(i: u32) -> vec3f {
    let p = bodies[bud_base(i)].motion;
    return vec3f((p.xy-icon.anchor)/perspective(p.z), p.z);
}

fn mote(p: vec3f, light: f32, radius: f32, hue: f32, tag: f32) -> Particle {
    let depth = clamp(p.z/64.0,-1.0,1.0);
    let xy = project(p);
    if !unmasked(xy) { return Particle(); }
    return Particle(vec4f(xy,light*(0.84+0.24*depth),depth),
        vec4f(0,0,radius*perspective(p.z),0.58), vec4f(1,1.0+hue,1,tag));
}

fn sphere_sample(j: u32, count: u32, phase: f32) -> vec3f {
    let z = 1.0-2.0*(f32(j)+0.5)/f32(count);
    let a = 2.399963*f32(j)+phase;
    return vec3f(vec2f(cos(a),sin(a))*sqrt(max(0.0,1.0-z*z)),z);
}

// Analytic curl of a smooth trigonometric vector potential, sampled at two scales.
fn eddy(p: vec3f) -> vec3f {
    return cos(p)*cos(p.zxy) + sin(p)*sin(p.yzx);
}
fn turbulence(p: vec3f, time: f32) -> vec3f {
    let drift = time*vec3f(0.37,-0.51,0.29);
    return eddy(2.1*p + drift) + 0.38*eddy(4.7*p - drift.yzx);
}

fn axon(i: u32, t: f32) -> vec3f {
    let base = bud_base(i);
    let end = center3(i);
    let k = bodies[base].motion.w;
    let seed = bodies[base+1u].motion.z;
    let normal = vec3f(-end.y,end.x,0.0)/max(1.0,length(end.xy));
    let start = vec3f(0,0,6.0*k);
    let drag = bodies[base+3u].motion.xyz;
    let bow = k*(normal*(20.0+12.0*sin(TAU*seed))*lane.sign + vec3f(0,0,18.0*cos(TAU*seed)));
    let a = start + 0.29*(end-start) + bow - 0.22*drag;
    let b = 0.73*end + 0.76*bow - drag;
    let v = 1.0-t;
    return v*v*v*start + 3.0*v*t*(v*a+t*b) + t*t*t*end;
}

fn heartbeat(q: vec4f, seed: f32, u: f32) -> f32 {
    if q.x<0.0 || q.y>=0.15 { return 0.0; }
    let elapsed = q.x-0.15*seed;
    let answered = elapsed-max(0.0,q.y);
    let t = elapsed-2.4*floor(answered/2.4);
    let d = select(u*0.32,0.0,viewport.reduced_motion!=0u);
    let width = select(0.10,0.42,viewport.reduced_motion!=0u);
    let a = (t-d)/width;
    let b = (t-d-0.24)/width;
    let beat = sin(0.5*TAU*saturate(a))+0.6*sin(0.5*TAU*saturate(b));
    return max(0.0,beat)*(1.0-smoothstep(0.0,0.15,q.y));
}
fn impact(t: f32) -> f32 {
    return smoothstep(0.0,0.09,t)*exp(-max(t,0.0)/0.46);
}

fn nerve(s: Seed) -> Particle {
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
    let radius = k*node.z/perspective(center.z);
    let arrival = rec.label.z;
    let phase = TAU*seed+now*0.53;
    let rand = fract(f32(j)*0.754877666+seed);

    if j>=192u && j<272u {
        let t = f32(j-192u)/79.0;
        let unclip = select(bang_smoother(end/2.0),0.0,still);
        let u = t*(1.0-unclip);
        let pos = axon(i,u);
        let pulse = select(heartbeat(q,seed,u),0.0,end>=0.0);
        let glint = fract(now/(3.2+seed)+seed);
        var glow = select(0.34,0.22,lane.planet_count>8u);
        if !asking && !still {
            glow += 0.68*(1.0-smoothstep(0.0,0.05,abs(t-glint)));
        }
        let fade = smoothstep(0.0,0.06,birth+0.04*t)*(1.0-smoothstep(0.0,1.7,end));
        let light = energy*fade*(glow+1.6*pulse)*smoothstep(0.0,0.12,u);
        var grain = mote(pos,light,1.18+0.24*pulse,0.0,pulse);
        let tangent = project(axon(i,min(1.0,u+0.006)))-project(axon(i,max(0.0,u-0.006)));
        grain.a1 = vec4f(tangent*54.0,grain.a1.zw);
        grain.a2.x = 0.0;
        return grain;
    }

    if j>=272u {
        let slot = (j-272u)/24u;
        let bud = bodies[base+slot].place;
        if bud.x<0.0 || bud.y>=0.18 { return Particle(); }
        let m = (j-272u)%24u;
        let a = TAU*bud.z + now*(0.78+0.35*bud.z);
        let roll = TAU*fract(2.37*bud.z+seed);
        let tilt = 0.64+0.52*bud.z;
        let orbit = vec3f(rotate(vec2f(cos(a),sin(a)*cos(tilt)),roll),sin(a)*sin(tilt));
        let grow = select(bang_smoother(bud.x/0.34)*(1.0-bang_smoother(bud.y/0.18)),1.0,still);
        let tip = orbit*(1.65+0.3*bud.z)*grow;
        let hit = impact(arrival-select(0.13+0.035*bud.w,0.0,still));
        var delta = tip;
        var light = 0.78+1.1*hit;
        if m<8u {
            let u = f32(m)/8.0;
            delta = mix(orbit*0.78,tip,u) + 0.11*sin(0.5*TAU*u)*orbit.yzx;
            light *= 0.35;
        } else {
            delta += sphere_sample(m-8u,16u,a)*(0.15+select(0.09*hit,0.0,still))*pow(rand,0.3333);
        }
        let fade = bang_formed(birth)*smoothstep(0.0,0.1,bud.x)*(1.0-smoothstep(0.0,0.18,bud.y));
        let cover = select(0.22+0.78*smoothstep(0.55,1.1,length(delta.xy)),1.0,delta.z>=0.0);
        light *= fade*cover*(1.0-smoothstep(0.0,0.5,end));
        return mote(center+delta*radius,energy*light,1.13,select(0.0,tint,m>=8u),0.0);
    }

    let nucleus = j<32u;
    let beat = select(heartbeat(q,seed,1.0),0.0,end>=0.0);
    var normal: vec3f;
    var shell: f32;
    if nucleus {
        normal = sphere_sample(j,32u,phase);
        shell = 0.32*pow(rand,0.3333)*(1.0+0.08*sin(phase*2.0));
    } else if j<128u {
        // Six interleaved meridians twist as the shell turns.
        let u = (f32((j-32u)%16u)+0.5)/16.0;
        let a = 0.5*TAU*u;
        let turn = TAU*f32((j-32u)/16u)/6.0 + phase + 1.1*sin(2.0*a+phase);
        normal = vec3f(sin(a)*cos(turn),cos(a),sin(a)*sin(turn));
        shell = 0.89+0.11*rand;
    } else {
        normal = sphere_sample(j-128u,64u,-phase);
        shell = 0.36+0.75*pow(rand,0.6);
    }
    normal = vec3f(rotate(normal.xy,0.54+0.18*sin(phase)),normal.z);
    let flow = turbulence(normal*shell,now);
    let delta = normal*shell + select(0.11,0.045,j<128u)*flow;
    let sun = normalize(SUN);
    let day = smoothstep(-0.45,0.95,dot(normal,sun));
    let rim = pow(1.0-abs(normal.z),2.0);
    let spec = pow(max(0.0,dot(normal,normalize(sun+vec3f(0,0,1)))),22.0);
    let face = 0.76+0.24*normal.z;
    var light = (0.33+0.72*day+0.52*rim*day+1.4*spec)*face;
    if nucleus { light = (0.68+0.4*day)*(1.0+0.10*sin(phase*2.0)); }
    let across = 0.5+0.5*dot(normal,center/max(1.0,length(center)));
    let hit = impact(arrival-select(0.13*across,0.0,still));
    let recoil = 1.0-smoothstep(0.0,0.12,min(rec.label.w,arrival));
    let wave = select(0.12*hit+0.08*beat-0.065*recoil,0.0,still);
    let form = select(bang_smoother((birth-0.12*rand)/0.93),1.0,still);
    let curl = rotate(delta.xz,3.8*(1.0-form));
    var pos = center + vec3f(curl.x,delta.y,curl.y)*radius*(1.0+wave)*(1.0+0.7*(1.0-form));
    light *= smoothstep(0.0,0.25,birth+select(0.0,0.09,nucleus));
    light += select(1.25,0.32,still)*hit + beat*(0.75+0.65*rim);
    var tag = select(0.0,-1.0,nucleus);
    if beat>0.0 || (asking && rim>0.5) {
        tag = max(beat,select(0.0,0.24,asking && rim>0.5));
    }
    if end>=0.0 {
        let travel = bang_smoother((end-0.8*rand)/1.2);
        if !still {
            let spin = rotate(delta.xz,travel*TAU*1.6);
            pos = axon(i,1.0-travel) + radius*vec3f(spin.x,delta.y,spin.y)*(1.0-travel);
        }
        light *= 1.0-smoothstep(0.7,1.0,travel);
    }
    let size = select(1.66*face,1.24,nucleus)*(0.91+0.18*rand);
    return mote(pos,energy*light,size,select(0.0,tint,!nucleus && rim>0.12),tag);
}

fn potential(slot: u32) -> Particle {
    let send = bodies[THROWS+slot/72u].place;
    let i = u32(send.x);
    let j = slot%72u;
    let tail = j>=24u;
    let still = viewport.reduced_motion!=0u;
    let f = max(0.0,(f32(j)-23.0)/48.0);
    let age = send.y-0.22*f;
    if age<0.0 || (still && tail) { return Particle(); }
    let t = select(bang_smoother(age/0.75),1.0,still);
    let pulse = sin(0.5*TAU*send.y/0.75);
    let rand = fract(f32(j)*0.754877666);
    var pos = axon(i,t);
    var light = select(1.05*pulse,0.18*pulse,still);
    if tail {
        pos += sphere_sample(j-24u,48u,age*8.0)*(0.45+1.2*f);
        light *= 1.0-0.95*f;
    } else {
        let r = select(4.8-2.5*smoothstep(0.0,0.15,age),3.5,still);
        pos += sphere_sample(j,24u,t*TAU)*pow(rand,0.3333)*r;
    }
    var grain = mote(pos,light*lane.open,1.42,0.0,select(-1.0,0.0,tail));
    if tail {
        let velocity = project(axon(i,min(1.0,t+0.01)))-project(axon(i,max(0.0,t-0.01)));
        grain.a1 = vec4f(velocity*25.0*pulse,grain.a1.zw);
    }
    return grain;
}

fn lightning(slot: u32) -> Particle {
    let age = lane.wave_age/1.16;
    let count = u32(icon.soma.w);
    if viewport.reduced_motion!=0u { return Particle(); }
    let fade = 1.0-smoothstep(0.29,0.40/1.16,age);
    let f = fract(f32(slot)*0.618034);
    if count==0u || slot>=384u {
        let radius = (9.0+age*106.0)*(0.7+0.3*f);
        let p = sphere_sample(slot%96u,96u,age*2.0+f32(slot/96u))*radius;
        return mote(p,0.46*fade,1.14,0.0,0.0);
    }
    let i = u32(bodies[bud_base(slot%count)].label.x);
    let seed = bodies[bud_base(i)+1u].motion.z;
    let head = 1.0-pow(1.0-saturate(age/0.29),1.65);
    let samples = (288u+count-1u-slot%count)/count;
    var u = f32(slot/count)/f32(samples-1u);
    var light = select(0.51,1.65,u>=head-0.018);
    var offset = vec3f(0);
    let end = center3(i);
    let normal = vec3f(-end.y,end.x,0.0)/max(length(end.xy),1.0);
    let binormal = cross(end/max(1.0,length(end)),normal);
    if slot>=288u {
        let second = slot>=336u;
        let t = age-select(0.07,0.16,second);
        if t<0.0 || t>0.12 { return Particle(); }
        let k = f32((slot%48u)/count)/ceil(48.0/f32(count));
        let reach = k*bang_smoother(t/0.06);
        u = select(0.34,0.72,second)+reach*0.15;
        offset = select(-1.0,1.0,second)*reach*(normal*(12.0+4.0*f)+binormal*11.0);
        light = 0.83*(1.0-smoothstep(0.05,0.12,t));
    } else if u>head { return Particle(); }
    let v = u*12.0;
    let bend = floor(v);
    let noise = mix(fract(sin(bend*17.0+seed)*113.17),fract(sin((bend+1.0)*17.0+seed)*113.17),fract(v));
    let tension = 1.0-bang_smoother((age-0.27-0.028*(1.0-u))/0.04);
    let a = TAU*(u*3.0+seed+age*1.6);
    let jitter = normal*((noise-0.5)*14.0+2.6*cos(a)) + binormal*(5.0*sin(a));
    let p = axon(i,u)+offset+jitter*tension*sin(0.5*TAU*u);
    return mote(p,light*fade*lane.open,1.28,0.0,select(0.0,-2.0,u>=head-0.018));
}
