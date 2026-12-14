struct StrandVertex {
    @builtin(position) position: vec4f,
    @location(0) color: vec3f,
    @location(1) across: f32,
}
@group(0) @binding(10) var<storage, read> braid: array<f32>;

fn strand_point(i: u32) -> vec2f {
    let y = select(icon.form_y,icon.held_y,icon.voice_mode>=3.0);
    return vec2f(braid[i*6u],braid[i*6u+1u]+y);
}

@vertex fn strand(@builtin(vertex_index) v: u32, @builtin(instance_index) side: u32) -> StrandVertex {
    let start = side*64u;
    let i = start+v/2u;
    let d = strand_point(min(start+63u,i+1u))-strand_point(max(start+1u,i)-1u);
    let normal = vec2f(-d.y,d.x)/max(0.00001,length(d));
    let z = braid[6u*i+2u];
    let brightness = braid[6u*i+3u];
    let level = braid[6u*i+4u];
    let fade = braid[6u*i+5u]*icon.style.x*braid[768u];
    let light = viewport.theme>0.0;
    let width = select(2.15+0.65*z+0.55*level,1.9+0.5*z+0.4*level,light);
    let across = f32(v%2u)*2.0-1.0;
    let xy = (viewport.origin * viewport.scale)+(strand_point(i)+normal*across*width*min(1.0,icon.style.w))*viewport.scale;
    let gold = mix(look.gold[1].rgb+vec3f(0,0.14*z,0.01+0.12*max(0.0,z)),look.ember.rgb,icon.mode.w);
    let amber = mix(look.mid.rgb,vec3f(0.70,0.18,0.10),icon.mode.w);
    let color = select(gold*0.56*brightness*(0.85+0.35*level)*fade*look.energy.y,amber,light);
    let lit = icon_color(i, strand_point(i), color)*select(1.0,min(1.0,fade),light);
    return StrandVertex(vec4f(xy/viewport.rect.zw*vec2f(2,-2)+vec2f(-1,1),0,1),lit,across);
}

@fragment fn ribbon(v: StrandVertex) -> @location(0) vec4f {
    let u = v.across*v.across;
    let w = exp(-4.0*u)*max(0.0,1.0-u);
    return select(vec4f(v.color*w,0),vec4f(v.color,1)*(0.45*w),viewport.theme>0.0);
}

// Measure the same 80 grains as Scene._helix_arrival without a CPU readback.
@group(0) @binding(11) var<storage,read_write> arrival: array<f32>;
@compute @workgroup_size(1) fn arrive() {
    let leaving = icon.voice_mode>=3.0;
    let offset = select(0u,16384u,leaving);
    let shift = vec2f(0,select(icon.form_y,icon.held_y,leaving)-icon.shift_y);
    var d = 0.0;
    for(var i=0u;i<640u;i+=8u){d+=distance(particles[i].a0.xy,goals[offset+i].xy+shift);}
    let fade = saturate((12.0-d/80.0)/9.0);
    if leaving {arrival[768u]=min(arrival[768u],fade);}
    else {arrival[768u]=max(select(arrival[768u],0.0,icon.motion.x==0.0),fade);}
}
