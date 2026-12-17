const CONTAINMENT_BREAK = 1u;

fn containment_break(effect: EffectSlot, position: vec2f, rgb: vec3f) -> vec3f {
    let p = effect.progress;
    let envelope = smoothstep(0.0, 0.12, p) * (1.0 - smoothstep(0.82, 1.0, p));
    var shine = envelope;
    if viewport.reduced_motion == 0u {
        let front = (2.0 * p - 1.0) * effect.params.x;
        let d = (position.x - effect.origin_xy.x - front) / effect.params.y;
        shine *= exp(-d*d);
    }
    if viewport.theme > 0.0 {
        return mix(rgb, look.highlight.rgb, effect.params.w * shine);
    }
    let pale_gold = vec3f(1.0, 0.89, 0.64) * max(rgb.r, max(rgb.g, rgb.b));
    return mix(rgb, pale_gold, 0.12 * shine) * (1.0 + effect.params.z * shine);
}

fn icon_color(slot: u32, position: vec2f, rgb: vec3f) -> vec3f {
    if slot >= min(select(640u,1280u,neural()), icon.active_count) { return rgb; }
    var color = rgb;
    for (var i = 0u; i < 4u; i++) {
        let effect = effects.slots[i];
        if effect.kind == CONTAINMENT_BREAK {
            color = containment_break(effect, position, color);
        }
    }
    return color;
}
