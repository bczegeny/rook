// Look.paper.w is the checked selector. The loop preference stays independent.
fn neural() -> bool { return look.paper.w == 1.0; }

fn tissue(i: u32, pose: f32, age: f32) -> vec4f {
    let still = viewport.reduced_motion != 0u;
    let now = select(viewport.elapsed, 0.0, still);
    let n = f32(i);
    let r = fract(n*0.754877666);
    let a = n*2.399963;
    let side = select(-1.0,1.0,i>=160u);
    let lag = select(0.0,0.18,side>0.0);
    let breath = 1.0+0.03*sin((now-lag)*TAU/5.25);
    let cycle = fract(now/10.5);
    let knot = i>=320u && i<416u;
    var p: vec2f;
    var z: f32;
    var light: f32;
    if i<320u {
        let t = (f32(i%160u)+0.5)/160.0;
        let u = 0.06+0.88*t;
        let theta = TAU*0.5*u;
        let latitude = (fract(n*0.618034)-0.5)*2.35;
        z = sin(latitude);
        let x = 27.0*cos(theta)*cos(latitude);
        let y = 2.5+15.5*sin(theta)*cos(latitude);
        p = rotate(vec2f(x,y)*side,-0.27)*breath;
        light = (0.29+0.08*z-0.055*side);
        light += icon.spring.w*0.42*(1.0-smoothstep(0.0,0.12,abs(t-cycle)));
    } else if knot {
        let u = (n-320.0)/96.0;
        p = vec2f(1.5,-0.6)+rotate(vec2f(6.0*sqrt(u),0),a);
        z = 0.45*cos(a);
        light = 0.29+0.16*(1.0-u);
        if !still { p += icon.carry_velocity; }
    } else {
        let root = (i-416u)/56u;
        let t = f32((i-416u)%56u)/55.0;
        let sx = select(-1.0,1.0,root>=2u);
        let sy = select(-1.0,1.0,root%2u==1u);
        let u = bang_smoother(t);
        p = vec2f(sx*(20.0+38.0*t),sy*(7.0+17.0*u)+sx*5.0*sin(TAU*t));
        p.y += (1.0-t)*sin(a)+22.0*(breath-1.0);
        z = 0.5*sy*cos(t*3.14);
        light = mix(0.37,0.08,t);
        if root==u32(floor(now/10.5))%4u {
            let glint = cycle*10.5;
            light += (1.0-icon.spring.w)*0.4*(1.0-smoothstep(0.0,0.07,abs(t-0.35-0.31*glint)))*(1.0-smoothstep(0.75,1.0,glint));
        }
        if pose==3.0 {
            let sink = select(bang_smoother(age/0.25),1.0,still);
            p *= 1.0-0.68*sink;
            light *= 1.0-sink;
        }
    }
    if pose==3.0 && i<416u {
        let sink = select(bang_smoother(age/0.35),1.0,still);
        p.y += select(3.0*side,12.0,knot)*sink;
        light *= 1.0-select(0.25,0.76,knot)*sink;
    }
    if pose==1.0 || pose==2.0 {
        let boom = pose==1.0;
        let t = select((age-0.6)*0.58/1.83,age,boom);
        let release = select(age-2.43,t-0.58,boom);
        let back = bang_smoother((release-select(0.12+0.35*r,0.24+0.10*r,boom))/select(0.8,0.55,boom));
        let gather = bang_smoother((t-0.12-0.35*lag)/0.30)*(1.0-back);
        let charge = bang_smoother((t-0.422)/0.158);
        var aim = vec2f(1,0);
        if icon.soma.w>0.0 {
            let dst = u32(bodies[16].label.x);
            let v = bodies[dst].place.xy-icon.anchor;
            aim = v/max(length(v),0.01);
        }
        let uv = vec2f(cos(a),sin(a));
        let seam = dot(uv,vec2f(-aim.y,aim.x));
        let radius = mix(13.0,8.84,charge);
        var ball = uv*sqrt(r)*radius+aim*pow(max(dot(uv,aim),0.0),18.0)*4.0;
        let split = bang_smoother(release/0.06);
        ball += vec2f(-aim.y,aim.x)*sign(seam)*charge*(2.15+split*3.0);
        if i>=416u { light *= 1.0-(1.0-back)*bang_smoother(t/0.12+f32((i-416u)%56u)/55.0-1.0); }
        let peak = max(0.0,dot(uv,aim))*(1.0-smoothstep(0.0,0.18,abs(seam)))*split*(1.0-smoothstep(0.06,0.14,release));
        var energy = 0.18+0.12*dot(uv,aim)*charge+1.6*peak;
        if boom {
            let spread = 1.0-pow(1.0-saturate(release*1.62/0.45),2.5);
            ball = mix(ball,uv*(18.0+38.0*r)*vec2f(1.18,0.82),spread);
            energy += 0.4*spread;
        } else { energy += 0.55*exp(-abs(release)/0.16); }
        if !still { p = mix(p,ball,gather); }
        light = mix(light,energy,gather);
    }
    return vec4f(p*icon.loop_scale,light,z);
}

fn bud_base(i:u32) -> u32 { return 16u+i*6u; }
fn perp(v:vec2f) -> vec2f { return vec2f(-v.y,v.x); }
fn unit2(v:vec2f) -> vec2f { return v/max(0.001,length(v)); }

fn cubic(i:u32, t:f32) -> vec2f {
    let base = bud_base(i);
    let path = bodies[base].motion;
    let chord = path.zw-path.xy;
    let normal = perp(unit2(chord));
    let b = bodies[base+1u].motion.x;
    let v = 1.0-t;
    var bow = b*3.0*v*t*(v+0.45*t);
    let birth = bodies[SYSTEMS+i].motion.y/1.6;
    if birth>0.055 && birth<0.36 && viewport.reduced_motion==0u {
        let q = (birth-0.055)/0.305;
        bow += 2.0*sin(TAU*0.5*t)*(1.0-q)*(1.0-smoothstep(0.0,0.18,abs(t+q-1.0)));
    }
    return path.xy+chord*t*(0.90*v*v+2.28*v*t+t*t)+normal*bow;
}

fn axon(i:u32,t:f32) -> vec2f {
    let base = bud_base(i);
    let route = bodies[base+3u].motion;
    if route.x<0.0 {return cubic(i,t);}
    let near = u32(route.x);
    let fork = min(0.72,0.66*bodies[bud_base(near)+3u].motion.z/route.z);
    if t<=fork {return cubic(near,0.66*t/fork);}
    let v = (t-fork)/(1.0-fork);
    let bend = perp(unit2(bodies[near].place.xy-icon.anchor))*bodies[near].place.z;
    return mix(cubic(near,0.66),cubic(i,t),bang_smoother(v*3.0))+bend*1.6*sin(v*TAU*0.5);
}

fn unmasked(xy:vec2f) -> bool {
    for (var k=0u;k<lane.planet_count;k++) {
        let label = bodies[bud_base(k)+2u].motion;
        if label.w>0.0 && xy.x>label.x-4.0 && xy.x<label.y+4.0 && xy.y>label.z-4.0 && xy.y<label.z+26.0 {return false;}
    }
    return true;
}

// Positive tags color the local pulse. A negative tag selects the white contact.
fn mote(xy:vec2f,light:f32,depth:f32,radius:f32,hue:f32,tag:f32) -> Particle {
    return Particle(vec4f(xy,light,depth),vec4f(0,0,radius,0.58),vec4f(1,1.0+hue,1,tag));
}
fn heartbeat(q:vec4f,seed:f32,u:f32) -> f32 {
    if q.x<0.0 || q.y>=0.15 {return 0.0;}
    let elapsed = q.x-0.15*seed;
    let answered = elapsed-max(0.0,q.y);
    let t = elapsed-2.4*floor(answered/2.4);
    let d = select((1.0-u)*0.32,0.0,viewport.reduced_motion!=0u);
    let width = select(0.10,0.42,viewport.reduced_motion!=0u);
    let a = (t-d)/width;
    let b = (t-d-0.24)/width;
    let beat = sin(0.5*TAU*saturate(a))+0.6*sin(0.5*TAU*saturate(b));
    return beat*(1.0-smoothstep(0.0,0.15,q.y));
}
fn impact(t:f32) -> f32 {
    return smoothstep(0.0,0.12,t)*exp(-max(t,0.0)/0.7);
}
fn nerve(s:Seed) -> Particle {
    let i = u32(s.id.y);
    let j = u32(s.id.z);
    let base = bud_base(i);
    let node = bodies[i].place;
    let rec = bodies[SYSTEMS+i];
    let event = rec.motion;
    let birth = event.y;
    let end = event.z;
    if birth<0.0 || end>=2.0 {return Particle();}
    let route = bodies[base+1u].motion;
    let seed = route.z;
    let q = bodies[base+4u].motion;
    let asking = q.x>=0.0 && q.y<0.0;
    let still = viewport.reduced_motion!=0u;
    let dir = unit2(node.xy-icon.anchor);
    let normal = perp(dir)*route.w;
    let radius = node.z;
    let flex = select(0.03*sin(TAU*viewport.elapsed/(2.8+1.4*seed)+seed*TAU),0.0,asking||still);
    let arrival = rec.label.z;
    let pinch = 1.0-smoothstep(0.0,0.15,rec.label.w);
    let snap = select(0.0,1.0-smoothstep(0.12,0.24,arrival),arrival<0.25);
    let beat = heartbeat(q,seed,1.0);
    var gap = 0.11*select(1.0,2.0,asking);
    if !still {gap *= max(0.0,1.0-0.8*pinch-snap+0.56*impact(arrival)-0.56*beat);}
    if birth<1.1 && !still {gap *= 1.0-0.94*(1.0-smoothstep(0.0,0.14,abs(birth-0.94)));}
    let k = select(1.0,1.0-peel(1.0-lane.open,0.0),lane.closing>0.0 && !still);
    let energy = lane.open*node.w;
    let tint = select(0.0,4.0*rec.label.y+0.35,lane.family>0.0 && rec.label.y>0.0 && end<0.0);
    if j>=64u && j<160u {
        let span = bodies[base+3u].motion.z;
        let count = clamp(ceil(span/2.5),2.0,96.0);
        if f32(j-64u)>=count {return Particle();}
        let t = f32(j-64u)/(count-1.0);
        let u = t*k*select(1.0-smoothstep(0.12,0.8,end),1.0,still);
        let pos = axon(i,u);
        if !unmasked(pos) {return Particle();}
        let pulse = heartbeat(q,seed,u);
        let glint = fract(viewport.elapsed/(2.8+1.4*seed)+seed);
        var glow = select(0.26,0.16,lane.planet_count>8u);
        if !asking && !still {glow += 0.37*(1.0-smoothstep(0.0,0.025,abs(t-0.85-0.15*glint)));}
        let trunk = bodies[base+3u].motion.x;
        if trunk>=0.0 {
            let fork = min(0.72,0.66*bodies[bud_base(u32(trunk))+3u].motion.z/span);
            if u<=fork {glow=0.0;}
        }
        let formed = smoothstep(0.0,0.075,birth+0.06*t);
        let fade = 1.0-smoothstep(0.0,0.8,end);
        var p = mote(pos,energy*formed*fade*(glow+1.35*pulse),0.0,1.17,0.0,pulse);
        if span>240.0 {
            let velocity = unit2(axon(i,min(1.0,u+0.005))-axon(i,max(0.0,u-0.005)))*(18.0+0.7*(span-240.0));
            p.a1 = vec4f(velocity,p.a1.zw);
        }
        return p;
    }
    if j>=160u {
        let slot = (j-160u)/16u;
        let bud = bodies[base+slot].place;
        if bud.x<0.0 || bud.y>=0.18 {return Particle();}
        let m = (j-160u)%16u;
        let attach = f32(slot)/5.0;
        let reach = select(select(1.75,1.45,lane.planet_count>4u),1.20,lane.planet_count>8u);
        let stalk = select(bang_smoother((bud.x-0.10)/0.20)*(1.0-bang_smoother(bud.y/0.18)),1.0,still);
        let split = select(bang_smoother((bud.x-0.30)/0.15),1.0,still);
        let t = min(f32(m)/9.0,1.0)*stalk;
        let root = dir*(1.25*attach-0.68)-normal*(gap+0.48*sin(0.5*TAU*(0.1+0.78*attach)));
        let tip = rotate(-normal,route.w*(attach-0.5)*1.86)*reach;
        var delta = mix(root,tip,t)+dir*0.12*sin(0.5*TAU*t);
        if m>=10u {
            delta += dir*select(-1.0,1.0,m>=13u)*split*0.15*stalk+rotate(dir,f32(m)*TAU/3.0)*0.05;
        }
        let period = 2.6+1.4*bud.z;
        let time = (viewport.elapsed+bud.z*period)%period;
        let along = min(time/0.18,(0.42-time)/0.24);
        let glint = select(0.42*(1.0-smoothstep(0.0,0.18,abs(t-along))),0.0,still);
        let hit = impact(arrival-0.133-0.035*bud.w);
        let birth_light = bang_formed(birth)*smoothstep(0.0,0.10,bud.x)*(1.0-smoothstep(0.0,0.18,bud.y));
        let light = (0.4+glint+hit)*birth_light*(1.0-smoothstep(0.0,0.5,end));
        let pos = axon(i,k)+(node.xy-axon(i,1.0)+radius*delta)*k;
        return mote(pos,energy*light,0.24,1.16,select(0.0,tint,m>=10u),0.0);
    }
    let near = j<28u;
    let tip = j==0u || j==28u;
    let contact = j==63u;
    let t = select((f32(j)-28.0)/23.0,f32(j)/27.0,near);
    let lip = select(gap+0.32*sin(0.5*TAU*t),-gap-0.48*(1.0+flex)*sin(0.5*TAU*t),near);
    var delta = dir*(-0.85+1.60*t)+normal*lip;
    if j>=52u {
        let f = f32(j-52u)/10.0;
        delta = dir*(-0.85+0.36*f)+normal*gap*(1.0-f);
    }
    if contact {delta = -0.85*dir;}
    let rand = fract(f32(j)*0.618034+seed);
    let seed_at = axon(i,1.0);
    var pos = node.xy+radius*delta;
    var light = select(0.68,0.95,near)+1.1*impact(arrival-select(t*0.13,0.0,still));
    if birth<1.10 {
        let form = bang_smoother((birth-0.10*rand)/0.97);
        if !still && !contact {
            let curl = rotate(delta,select(-1.0,1.0,near)*3.2*(1.0-form));
            pos = mix(seed_at,pos,form)+curl*radius*(1.0-form)*1.4;
        }
        if !contact {light*=smoothstep(0.04,0.34,birth);}
    }
    if contact {light=1.7+impact(arrival); if birth<1.10 && !still {pos=mix(seed_at,pos,bang_smoother(birth/1.10));}}
    var tag = select(0.0,-1.0,contact);
    if !contact && end<0.0 {
        tag = max(beat,select(0.0,0.55,asking && tip));
        light += tag+select(0.0,0.7,asking && tip);
    }
    if end>=0.0 {
        let travel = bang_smoother((end-0.8*rand)/1.2);
        if !still {
            pos = axon(i,1.0-travel)+(pos-seed_at)*(1.0-smoothstep(0.0,0.25,travel))
                +normal*(12.0*rand-6.0)*sin(0.5*TAU*travel);
        }
        light *= select(1.0-smoothstep(0.7,1.0,travel),1.0-smoothstep(0.0,0.12,end),contact);
    }
    pos = axon(i,k)+(pos-seed_at)*k;
    return mote(pos,energy*light,select(-0.25,0.25,near),select(1.42,1.95,contact),select(0.0,tint,near && tag==0.0),tag);
}

fn potential(slot:u32) -> Particle {
    let send = bodies[THROWS+slot/72u].place;
    let i = u32(send.x);
    let j = slot%72u;
    let tail = j>=24u;
    let f = select(f32(j)/24.0,(f32(j)-23.0)/48.0,tail);
    let age = send.y-select(0.0,0.2*f,tail);
    if age<0.0 {return Particle();}
    let ease = 1.0-(1.0-age/0.75)*(1.0-age/0.75);
    let u = ease*bang_smoother((age-0.075)/0.10);
    let still = viewport.reduced_motion!=0u;
    let t = select(u,select(0.0,1.0,send.y>0.38),still);
    var xy = axon(i,t);
    let dir = unit2(axon(i,min(1.0,t+0.01))-axon(i,max(0.0,t-0.01)));
    let snap = 1.0-smoothstep(0.60,0.75,send.y);
    var light = select(0.95,0.12,still);
    if tail {
        if still {return Particle();}
        light *= snap*(1.0-0.98*f);
    } else {
        let radius = select(4.2-2.6*bang_smoother(age/0.1),1.6,still);
        xy += rotate(dir,f*TAU*9.0)*radius*snap*fract(f*13.0);
        light *= 0.28+0.72*snap;
    }
    if !unmasked(xy) {return Particle();}
    return mote(xy,light*lane.open,0.4,1.28,0.0,select(-1.0,0.0,tail));
}

fn lightning(slot:u32) -> Particle {
    let age = lane.wave_age/1.16;
    let count = u32(icon.soma.w);
    let still = viewport.reduced_motion!=0u;
    let f = fract(f32(slot)*0.618034);
    let fade = 1.0-smoothstep(0.29,0.40/1.16,age);
    if count==0u || slot>=384u {
        let u = f32(slot%96u)/96.0;
        let radius = select(21.0+age*130.0,23.0,still);
        var pos = rotate(vec2f(radius+f*4.0,0),u*TAU);
        if count==0u {
            pos = rotate(vec2f(radius,0),f32(slot%8u)*TAU/8.0+0.24*f)*u;
        }
        return mote(icon.anchor+pos,0.36*fade*select(0.0,1.0,f>0.27),0.1,1.1,0.0,0.0);
    }
    let i = u32(bodies[bud_base(slot%count)].label.x);
    let route = bodies[bud_base(i)+1u].motion;
    let seed = route.z+fract(round((viewport.elapsed-age)*60.0)*0.00228333);
    let budget = select(288u,384u,count>4u);
    let fork = slot>=budget;
    let head = 0.35*bang_smoother(age/0.09)+0.37*bang_smoother((age-0.09)/0.10)+0.28*bang_smoother((age-0.19)/0.10);
    let sample_count = (budget+count-1u-slot%count)/count;
    var u = f32(slot/count)/f32(sample_count-1u);
    if still {u = 1.0; if slot>=count {return Particle();}}
    else if !fork && u>head {return Particle();}
    var light = select(0.55,2.2,u>=head-0.012);
    var offset = 0.0;
    if fork {
        if still {return Particle();}
        let second = slot>=336u;
        let t = age-select(0.09,0.19,second);
        if t<0.0 || t>0.10 {return Particle();}
        let k = f32((slot%48u)/count)/ceil(48.0/f32(count));
        let reach = k*bang_smoother(t/0.06);
        u = select(0.35,0.72,second)+reach*0.13;
        offset = select(-1.0,1.0,second)*reach*(13.0+4.0*f);
        light = 0.7*(1.0-smoothstep(0.05,0.10,t));
    }
    let v = u*9.0;
    let bend = floor(v);
    let noise = mix(fract(sin(bend*17.0+seed)*113.17),fract(sin((bend+1.0)*17.0+seed)*113.17),fract(v));
    let tension = bang_smoother((age-0.29-0.034*(1.0-u))/0.020);
    let jitter = (noise*2.0-1.0)*route.y*sin(0.5*TAU*u)*(1.0-tension);
    let normal = perp(unit2(axon(i,min(1.0,u+0.01))-axon(i,max(0.0,u-0.01))));
    let xy = axon(i,u)+normal*(offset+jitter+select((f-0.5)*1.1,0.0,still));
    if !unmasked(xy) {return Particle();}
    return mote(xy,light*fade*lane.open,0.4,1.22,0.0,select(0.0,-1.0,u>=head-0.012));
}
