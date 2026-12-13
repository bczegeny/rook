// The live Scene spring step, matching _SPRING_COMP in desktop/overlay.py.
struct Parameters {
    time: vec4f,       // now_t, dt, steps, pace
    force: vec4f,      // cohesion, jitter, extra, kicks
    transition: vec4f, // start_t, dscale, has_old, unloose
    drift: vec4f,      // push x, push y, glow_tau, fly
    counts: vec4f,     // count, rest_every, scatter, unused
}

struct Spring {
    pos: vec4f,
    spring: vec4f,
    more: vec4f,
}

// The first eleven floats have the live instance row layout. The last float pads the row.
struct Particle {
    a0: vec4f,
    a1: vec4f,
    a2: vec4f,
}

@group(0) @binding(0) var<uniform> params: Parameters;
@group(0) @binding(1) var<storage, read_write> grain: array<Spring>;
@group(0) @binding(2) var<storage, read_write> rows: array<Particle>;
@group(0) @binding(3) var<storage, read> goals: array<vec4f>;
@group(0) @binding(4) var<storage, read> kick: array<vec4f>;

fn finite(value: f32) -> bool {
    return (bitcast<u32>(value) & 0x7f800000u) != 0x7f800000u;
}

@compute @workgroup_size(64)
fn step(@builtin(global_invocation_id) invocation: vec3u) {
    let i = invocation.x;
    let count = u32(params.counts.x);
    if i >= count {
        return;
    }
    let now_t = params.time.x;
    let dt = params.time.y;
    let steps = u32(params.time.z);
    let pace = params.time.w;
    let cohesion = params.force.x;
    let jitter = params.force.y;
    let extra = params.force.z;
    let kicks = u32(params.force.w);
    let start_t = params.transition.x;
    let dscale = params.transition.y;
    let glow_tau = params.drift.z;
    let fly = params.drift.w;
    let rest_every = u32(params.counts.y);
    let scatter = params.counts.z;

    var g = grain[i];
    if params.transition.w == 1.0 {
        g.more.z = -1e9;
    }
    for (var j = 0u; j < kicks; j++) {
        if kick[j].x >= 0.0 && u32(kick[j].x) == i {
            g.pos = vec4f(g.pos.xy, g.pos.zw + kick[j].yz);
            g.more.z = kick[j].w;
        }
    }
    let since = now_t - start_t - g.more.x * dscale;
    var goal = goals[i];
    if params.transition.z == 1.0 && since < fly {
        let t = 1.0 - since / fly;
        let u = select(1.0 - t * t * t, 0.0, since <= 0.0);
        let s = select(0.0, scatter * g.more.y * g.more.y * sin(3.14159265 * u), goal.w < 1.5);
        var was = goals[count + i];
        if !all((bitcast<vec4u>(was) & vec4u(0x7f800000u)) != vec4u(0x7f800000u)) {
            was = goal;
        }
        var z = select(goal.w, was.w, u < 1.0);
        if was.w < 1.5 && goal.w < 1.5 {
            z = mix(was.w, goal.w, u);
        }
        let xy = mix(was.xy, goal.xy, u)
            + s * vec2f(cos(g.more.w * 2.39996), sin(g.more.w * 2.39996));
        goal = vec4f(xy, mix(was.z, goal.z, u), z);
    }
    let w = g.spring.x * 1.08 * cohesion * pace;
    let k = w * w * select(1.0, 0.03, g.more.z > now_t);
    var bend = 0.0;
    if since > 0.0 && since < 0.5 / pace && goal.w < 1.5 {
        bend = g.more.y * k * 0.5 * (1.0 - since * 2.0 * pace);
    }
    let jit = jitter * vec2f(sin(now_t * g.spring.y + g.spring.z),
                            cos(2.0 * now_t * g.spring.y + g.spring.w));
    for (var n = 0u; n < steps; n++) {
        let d = goal.xy - g.pos.xy;
        let a = k * d - 1.18 * w * g.pos.zw + bend * vec2f(-d.y, d.x) + jit + params.drift.xy;
        let velocity = g.pos.zw + a * dt;
        g.pos = vec4f(g.pos.xy + velocity * dt, velocity);
    }
    grain[i] = g;

    var row = rows[i];
    let index = u32(g.more.w);
    let glow = goal.z * select(extra, 1.0, index % rest_every == 0u);
    let gs = dt * f32(steps) / max(glow_tau, 1e-6);
    var brightness = glow;
    if glow_tau > 0.0 && finite(row.a0.z) {
        brightness = clamp(glow, row.a0.z - gs, row.a0.z + gs);
    }
    let target_z = select(0.0, goal.w, goal.w < 1.5);
    let zg = 1.0 - exp(-dt * f32(steps) / 0.14);
    var z = target_z;
    if finite(row.a0.w) {
        z = mix(row.a0.w, target_z, zg);
    }
    row.a0 = vec4f(g.pos.xy, brightness, z);
    row.a1 = vec4f(g.pos.zw, row.a1.zw);
    rows[i] = row;
}
