// Look.paper.w selects the choreography independently of the loop preference.
// Neural() is true for both sculpted choreographies. Koi() picks the pond's orbit rows.
fn neural() -> bool { return look.paper.w >= 1.0; }
fn koi() -> bool { return look.paper.w == 2.0; }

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

// All five bundles and the impulse use this moving spine.
fn axon(i: u32, u: f32) -> vec3f {
    let base = bud_base(i);
    let end = center3(i);
    let drag = bodies[base+3u].motion.xyz;
    let q = TAU*bodies[base+1u].motion.z;
    let t = select(viewport.elapsed,0.0,viewport.reduced_motion!=0u);
    let bow = vec3f(6.0*sin(t+q),9.0*cos(1.4*t+q)+8.0*sin(TAU*u+q+t),
                    16.0*sin(q+t)+7.0*cos(TAU*u+t));
    return end*u + (bow*bodies[base].motion.w - 0.86*drag)*sin(0.5*TAU*u);
}

fn bundle(i: u32, strand: u32, u: f32, now: f32) -> vec3f {
    let delta = axon(i,u+0.003)-axon(i,u-0.003);
    let tangent = delta/max(length(delta),0.0001);
    let axis = vec3f(-tangent.y,tangent.x,0.0)/max(length(tangent.xy),0.0001);
    let phase = TAU*f32(strand)/5.0 + now*1.72 + 10.0*u;
    let dir = axis*cos(phase) + cross(axis,tangent)*sin(phase);
    let width = 3.8 + 7.0*pow(abs(2.0*u-1.0),5.0) + 1.56*sin(u*13.0+now*2.0);
    return axon(i,u) + dir*width*bodies[bud_base(i)].motion.w;
}

fn heartbeat(q: vec4f, distance_home: f32) -> f32 {
    if q.x<0.0 || q.y>=0.0 { return 0.0; }
    let t = q.x%2.4;
    let still = viewport.reduced_motion!=0u;
    let d = select((1.0-distance_home)*0.48,0.0,still);
    let width = select(0.16,0.42,still);
    let a = (t-d)/width;
    let b = (t-d-0.24)/width;
    return max(0.0,sin(0.5*TAU*saturate(a))+0.6*sin(0.5*TAU*saturate(b)));
}

fn turn_node(p: vec3f, phase: f32, now: f32) -> vec3f {
    let yz = rotate(p.yz,phase+now*0.58);
    let xz = rotate(vec2f(p.x,yz.y),-now*0.89);
    return vec3f(rotate(vec2f(xz.x,yz.x),phase+now*0.42),xz.y);
}

fn lobe(u: f32, v: f32, angle: f32, now: f32, beat: f32) -> vec3f {
    let theta = angle+1.87*u+0.29*sin(now*2.0+angle);
    let r = sin(u*0.5*TAU);
    let stretch = 13.0+3.0*sin(now*2.0+angle)+3.0*beat;
    return vec3f(rotate(vec2f(5.0+u*stretch,5.0*cos(v)*r),theta),
                 6.0*sin(v)*r+6.0*sin(3.0*angle+4.0*u+now));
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
    let hit = min(birth,rec.label.z);
    let phase = TAU*seed;
    let rand = fract(f32(j)*0.754877666+seed);
    let beat = select(0.0,heartbeat(q,1.0),asking);
    if j>=256u && j<416u {
        let t = (f32(j-256u)+0.5)/160.0;
        let cut = 1.0-smoothstep(0.0,0.8,end);
        let u = t*select(cut,1.0,still);
        let strand = (j-256u)%5u;
        let pos = bundle(i,strand,u,now);
        let pulse = select(0.0,heartbeat(q,u),asking);
        let glow = (0.51+0.21*cos(23.0*u-4.0*now))*select(1.0,0.62,lane.planet_count>8u);
        let fade = smoothstep(0.0,0.16,birth)*cut*smoothstep(0.0,0.13,u);
        var grain = mote(pos,energy*fade*(glow+2.6*pulse),1.26+0.3*pulse,0.0,pulse);
        let tangent = project(bundle(i,strand,u+0.006,now))-project(pos);
        grain.a1 = vec4f(tangent*87.0,grain.a1.zw);
        grain.a2.x = 0.0;
        return grain;
    }

    if j>=416u {
        let slot = (j-416u)/32u;
        let bud = bodies[base+slot].place;
        if bud.x<0.0 || bud.y>=0.18 { return Particle(); }
        let m = (j-416u)%32u;
        let age = min(bud.x,birth-0.67)-0.16*bud.w;
        let grow = select(smoothstep(0.0,0.41,age),1.0,still)*(1.0-smoothstep(0.0,0.18,bud.y));
        let a = TAU*bud.z + now*(1.65+0.35*bud.z);
        let tilt = 0.64+0.52*bud.z;
        let orbit = vec3f(rotate(vec2f(cos(a),sin(a)*cos(tilt)),phase),sin(a)*sin(tilt));
        let tip = orbit*1.82*grow;
        let lag = (rec.label.z-0.14-0.058*bud.w)/0.08;
        let ripple = select(exp(-lag*lag),0.0,still);
        var delta = tip;
        var light = 1.05+4.0*ripple;
        if m<12u {
            let u = f32(m)/12.0;
            let bow = vec3f(rotate(vec2f(0.28,0),u*6.0+now),0.21*sin(5.0*u));
            delta = tip*u + bow*sin(0.5*TAU*u)*grow;
            light = 0.56+ripple;
        } else {
            delta += sphere_sample(m-12u,20u,a)*(0.24+0.07*ripple)*pow(rand,0.3333);
        }
        delta = turn_node(delta,phase,now);
        let cover = select(0.22+0.78*smoothstep(0.55,1.1,length(delta.xy)),1.0,delta.z>=0.0);
        light *= grow*cover*(1.0-smoothstep(0.0,0.5,end));
        return mote(center+delta*radius,energy*light,1.27,select(0.0,tint,m>=12u),-ripple);
    }

    let nucleus = j<32u;
    var normal: vec3f;
    var local: vec3f;
    if nucleus {
        normal = sphere_sample(j,32u,phase);
        local = normal*select(7.5,3.8,j<16u);
    } else {
        let lobes = 6u+min(3u,u32(seed*4.0));
        let angle = TAU*f32((j-32u)%lobes)/f32(lobes);
        let u = (f32(j-32u)+0.5)/224.0;
        let v = TAU*fract(f32(j)*0.618034);
        local = lobe(u,v,angle,now,beat);
        let du = lobe(u+0.002,v,angle,now,beat)-local;
        let dv = lobe(u,v+0.002,angle,now,beat)-local;
        let n = cross(du,dv);
        normal = n/max(0.00000001,length(n));
    }
    normal = turn_node(normal,phase,now);
    local = turn_node(local,phase,now);
    local += turbulence(local/16.0,now)*0.52;
    let rim = pow(max(0.0,1.0-abs(normal.z)),3.0);
    let face = normal*select(1.0,-1.0,normal.z<0.0);
    let sun = max(0.0,dot(face,vec3f(-0.66,-0.64,0.39)));
    let spec = pow(max(0.0,dot(face,vec3f(-0.44,-0.41,0.798))),18.0);
    var light = (0.29+1.47*sun+1.64*rim+1.92*spec)*(0.42+0.76*rand);
    light *= 0.28+0.72*smoothstep(-10.0,4.0,local.z);
    if nucleus { light = select(0.66,1.5,j<16u); }
    let born = select(smoothstep(0.0,0.688,birth),1.0,still);
    let flare = select(exp(-pow(abs(hit-0.06)/0.15,2.0)),0.0,still);
    let wave = (length(local)-hit*61.0)/3.0;
    light *= 1.0+select(3.0*exp(-wave*wave),0.0,still)+select(0.5,2.0,nucleus)*flare;
    light *= 1.0+beat;
    let spin = rotate(local.xz,2.0*(1.0-born));
    let delta = vec3f(spin.x,local.y,spin.y)*(0.16+0.84*born+0.17*flare)/16.0;
    var pos = center+delta*radius;
    var tag = select(0.0,-1.0,nucleus);
    if beat>0.0 || (asking && rim>0.35 && !nucleus) {
        tag = max(beat,select(0.0,0.24,asking && !nucleus));
    }
    // Reuse a sparse shell layer for the expanding front.
    if !still && j>=208u && hit<0.65 {
        let f = smoothstep(0.0,0.10,hit);
        let shock = sphere_sample(j-208u,48u,phase)*(5.0+hit*(65.0+18.0*rand));
        if hit<0.54 {
            pos = mix(pos,center+shock*k,f);
            light = mix(light,2.5*(1.0-smoothstep(0.14,0.54,hit)),f);
            if f>0.5 {tag = -2.0;}
        } else {
            light *= smoothstep(0.54,0.65,hit);
        }
    }
    if end>=0.0 {
        let travel = bang_smoother((end-0.8*rand)/1.2);
        if !still { pos = axon(i,1.0-travel)+radius*delta*(1.0-travel); }
        light *= 1.0-smoothstep(0.65,1.0,travel);
    }
    return mote(pos,energy*light,1.18+0.54*rand,select(0.0,tint,!nucleus),tag);
}

fn potential(slot: u32) -> Particle {
    let send = bodies[THROWS+slot/72u].place;
    let i = u32(send.x);
    let j = slot%72u;
    let tail = j>=24u;
    let still = viewport.reduced_motion!=0u;
    let f = max(0.0,(f32(j)-23.0)/48.0);
    let age = send.y-0.20*f;
    if age<0.0 || (still && tail) { return Particle(); }
    let t = select(1.0-pow(1.0-saturate(age/0.75),2.0),1.0,still);
    let pulse = smoothstep(0.0,0.08,send.y)*(1.0-smoothstep(0.68,0.75,send.y));
    let rand = fract(f32(j)*0.754877666);
    var pos = mix(bundle(i,j%5u,t,select(viewport.elapsed,0.0,still)),center3(i),smoothstep(0.88,1.0,t));
    var light = select(1.05*pulse,0.18*pulse,still);
    if tail {
        pos += sphere_sample(j-24u,48u,age*8.0)*(0.45+1.2*f);
        light *= 1.0-0.95*f;
    } else {
        let r = select(4.8-2.5*smoothstep(0.0,0.15,age),3.5,still);
        pos += sphere_sample(j,24u,t*TAU)*pow(rand,0.3333)*r;
    }
    var grain = mote(pos,light*lane.open,1.42,0.0,select(-2.0,-1.5,tail));
    if tail {
        let velocity = project(axon(i,min(1.0,t+0.01)))-project(axon(i,max(0.0,t-0.01)));
        grain.a1 = vec4f(velocity*25.0*pulse,grain.a1.zw);
    }
    return grain;
}

fn lightning(slot: u32) -> Particle {
    let age = lane.wave_age;
    let count = u32(icon.soma.w);
    if viewport.reduced_motion!=0u { return Particle(); }
    let fade = 1.0-smoothstep(0.35,0.60,age);
    let f = fract(f32(slot)*0.618034);
    if slot>=384u {
        let radius = 10.0+(30.0+80.0*f)*(1.0-pow(1.0-saturate(age/(0.51+0.45*f)),2.0));
        let p = sphere_sample(slot%96u,96u,age*2.0+f32(slot/96u))*radius;
        return mote(p,1.8*pow(1.0-saturate(age/0.96),2.0),1.38,0.0,0.0);
    }
    if count==0u || fade<=0.0 { return Particle(); }
    let i = u32(bodies[bud_base(slot%count)].label.x);
    let seed = bodies[bud_base(i)+1u].motion.z;
    let head = saturate((age-0.045)/0.305);
    let samples = (288u+count-1u-slot%count)/count;
    var u = f32(slot/count)/f32(samples-1u);
    var light = select(0.51,1.65,u>=head-0.018);
    var offset = vec3f(0);
    let end = center3(i);
    let normal = vec3f(-end.y,end.x,0.0)/max(length(end.xy),1.0);
    let binormal = cross(end/max(1.0,length(end)),normal);
    if slot>=288u {
        let second = slot>=336u;
        let t = age-select(0.145,0.245,second);
        if t<0.0 || t>0.16 { return Particle(); }
        let k = f32((slot%48u)/count)/ceil(48.0/f32(count));
        let reach = k*bang_smoother(t/0.06);
        u = select(0.34,0.72,second)+reach*0.15;
        offset = select(-1.0,1.0,second)*reach*(normal*(12.0+4.0*f)+binormal*11.0);
        light = 0.83*(1.0-smoothstep(0.05,0.16,t));
    } else if u>head { return Particle(); }
    let v = u*12.0;
    let bend = floor(v);
    let noise = mix(fract(sin(bend*17.0+seed)*113.17),fract(sin((bend+1.0)*17.0+seed)*113.17),fract(v));
    let tension = 1.0-bang_smoother((age-0.27-0.028*(1.0-u))/0.04);
    let a = TAU*(u*3.0+seed+age*1.6);
    let jitter = normal*((noise-0.5)*14.0+2.6*cos(a)) + binormal*(5.0*sin(a));
    let p = axon(i,u)+offset+jitter*tension*sin(0.5*TAU*u);
    return mote(p,light*fade*lane.open,1.28,0.0,select(-1.5,-2.0,u>=head-0.018));
}
