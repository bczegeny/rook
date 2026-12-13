"""The Devs power ring and clapperboard.

They keep icons_system2's contract: a grain record is (x0, y0, kind, a, b, c), build(n, rng) gives the (kind, a, b, c)
tuples, and pose(T, now) gives (place, yaw, pitch), where place(rec) gives (x, y, z, glow, normal). Every loop is
periodic in T (PERIOD), so nothing jumps or comes back from nowhere when a cycle ends. register() adds the forms to
icons_system2's registry, whose projection and eval_targets hook then serve them, and their builders to devs_pack.
"""

from __future__ import annotations

import math
import random

import devs_pack as dp  # Before icons_system2, so running this file alone loads them in devs_pack's order.
import icons_system2 as s2
from icons_system2 import (FACE_Z, PI, POWER_GAP, POWER_R, POWER_TUBE, TAU, _clamp,
                           _ease_out, _even, _rect_edge, _smooth, _split, cos, exp, sin)


# ---------------------------------------------------------------------------------------------------------------------
# Power, Seal run the other way: a closed ring first. The top of the ring gathers and rises out of it as the bar,
# opening the gap, and the power mark holds. Then, slowly, the bar sinks back and its dust parts both ways into the
# gap, and the ring is whole again. The bar is exactly as long as the gap, so its dust fills the gap evenly.
# ---------------------------------------------------------------------------------------------------------------------

P3_LINE = -POWER_R * cos(POWER_GAP)  # Where the gap's ends sit: the bar's middle.
P3_HALF = POWER_R * POWER_GAP  # Half the bar: half the gap's arc.
P3_PERIOD = 5.6


def build_power3_a(n, rng):
    """Ring: the open ring's arc, and the gap's arc, which becomes the bar (angle and phi)."""
    ring, bar = _split(n, (TAU - 2.0 * POWER_GAP, 2.0 * POWER_GAP))  # Equal dust per pixel on both.
    recs = [(0, POWER_GAP + (TAU - 2.0 * POWER_GAP) * s, rng.uniform(0, TAU), rng.gauss(0, 0.3))
            for s in _even(ring, rng)]
    recs += [(1, POWER_GAP * (2.0 * s - 1.0), rng.uniform(0, TAU), 0.0) for s in _even(bar, rng)]
    return recs


def pose_power3_a(T, now):
    ph = (T - 0.8) % P3_PERIOD if T >= 0.8 else -1.0
    rise = _smooth((ph - 0.3) / 1.0) * (1.0 - _smooth((ph - 3.3) / 1.5)) if ph >= 0.0 else 0.0
    spin = TAU * T / P3_PERIOD  # The tube rolls once a period.

    def place(rec):
        kind, a, b, c = rec[2], rec[3], rec[4], rec[5]
        if kind == 0:
            x, y, z, nrm = s2._ring_pt(a, b + spin, POWER_TUBE + c)
            return x, y, z, 1.0, nrm
        d = abs(a) / POWER_GAP  # In order, so no two grains cross: the gap's left half turns up into the bar's top
        e = _smooth(rise * 1.5 - 0.5 * d)
        x0, y0, z0, n0 = s2._ring_pt(a, b + spin)
        cp, sp = cos(b + spin), sin(b + spin)
        x1, y1, z1 = POWER_TUBE * cp, P3_LINE + P3_HALF * a / POWER_GAP, POWER_TUBE * sp  # and its right half down.
        nrm = n0 if e < 0.5 else (cp, 0.0, sp)
        return x0 + (x1 - x0) * e, y0 + (y1 - y0) * e, z0 + (z1 - z0) * e, 1.0 + 0.05 * e, nrm
    return place, 0.3 * sin(TAU * now / 10.0), -0.14


# ---------------------------------------------------------------------------------------------------------------------
# Film, the clapperboard made cleaner: a slate with a field rule, a fixed striped bar on top, and a striped stick on a
# hinge at the left, with a knuckle round its pivot. The stick lifts, holds, draws back a hair, and snaps shut: the
# seam flashes and the whole board jolts with the blow, then the stick settles with a tiny rebound.
# ---------------------------------------------------------------------------------------------------------------------

F3_X, F3_TOP, F3_BOT, F3_BAR = 40.0, -5.0, 33.0, 10.0  # Half width; the slate's top and bottom; a bar's height.
F3_HINGE = (-F3_X, F3_TOP - F3_BAR)  # The stick pivots on its lower left corner.
F3_OPEN, F3_PERIOD = 0.36, 3.4


def _f3_stripes(count, rng, y_bottom, lean):
    """count grains filling five slanted stripes across a bar, solid blocks with the dark gaps between: (x, y)."""
    out = []
    for k in range(count):
        v = rng.random()
        x = -F3_X + 4.0 + 16.0 * (k % 5) + 8.0 * rng.random() + lean * 6.0 * (v - 0.5)
        out.append((_clamp(x, -F3_X + 1.5, F3_X - 1.5), y_bottom - 1.0 - (F3_BAR - 2.0) * v))
    return out


def build_film3_c(n, rng):
    """Records: 0 the slate (x, y, glow), 1 the slate's left wall (y, depth), 2 the fixed bar (x, y, glow), 3 the stick
    in its closed place (x, y, glow), 4 the hinge's knuckle (angle). Seam grains carry glow 1.11, so the clap lights
    them."""
    slate, rules, fill, wall, bar_edge, bar_stripes, stick_edge, stick_stripes, knuckle = _split(
        n, (124, 56, 40, 18, 80, 106, 92, 118, 6))
    h = F3_BOT - F3_TOP
    recs = [(0, x, y, 1.05) for x, y in _rect_edge(slate, rng, 2 * F3_X, h, 0.0, (F3_TOP + F3_BOT) / 2)]
    rule_y = F3_TOP + 15.0
    for k in range(rules):  # One rule across, and two dividers below it: the slate's fields.
        q = rng.random()
        if k % 5 < 3:
            recs.append((0, -F3_X + 2.0 + (2 * F3_X - 4.0) * q, rule_y + rng.gauss(0, 0.3), 0.62))
        else:
            recs.append((0, (-8.0 if k % 5 == 3 else 16.0) + rng.gauss(0, 0.3), rule_y + (F3_BOT - rule_y) * q, 0.62))
    recs += [(0, rng.uniform(-F3_X + 2, F3_X - 2), rng.uniform(F3_TOP + 2, F3_BOT - 2), 0.3) for _ in range(fill)]
    recs += [(1, F3_TOP + h * s, rng.uniform(-1.0, 1.0), 0.0) for s in _even(wall, rng)]
    bar_bottom = F3_TOP
    for x, y in _rect_edge(bar_edge * 9 // 5, rng, 2 * F3_X, F3_BAR, 0.0, bar_bottom - F3_BAR / 2):
        if y < bar_bottom - 0.8:  # Its bottom edge is the slate's top edge, drawn once.
            recs.append((2, x, y, 1.11 if y < bar_bottom - F3_BAR + 0.8 else 1.0))
    recs += [(2, x, y, 0.8) for x, y in _f3_stripes(bar_stripes, rng, bar_bottom, 1.0)]
    stick_bottom = bar_bottom - F3_BAR - 0.8
    for x, y in _rect_edge(stick_edge, rng, 2 * F3_X, F3_BAR, 0.0, stick_bottom - F3_BAR / 2):
        recs.append((3, x, y, 1.11 if y > stick_bottom - 0.8 else 1.0))
    recs += [(3, x, y, 0.8) for x, y in _f3_stripes(stick_stripes, rng, stick_bottom, -1.0)]
    recs += [(4, PI / 2 + PI * s, 0.0, 0.0) for s in _even(knuckle, rng)]
    while len(recs) < n:
        recs.append((0, rng.uniform(-F3_X + 2, F3_X - 2), rng.uniform(F3_TOP + 2, F3_BOT - 2), 0.3))
    return recs[:n]


def _f3_angle(ph):
    """The stick's angle at ph seconds into a clap, and the seconds since the clap landed (negative before)."""
    since = ph - 1.86
    if ph < 0.25:
        return 0.0, since
    if ph < 1.55:
        return F3_OPEN * _ease_out((ph - 0.25) / 0.9), since
    if ph < 1.75:
        return F3_OPEN + 0.03 * _smooth((ph - 1.55) / 0.2), since  # A hair further: the wind up.
    if ph < 1.86:
        x = (ph - 1.75) / 0.11
        return (F3_OPEN + 0.03) * (1.0 - x * x), since  # Falling faster and faster: the clap.
    return 0.05 * abs(sin(since * 26.0)) * exp(-since / 0.06), since  # A tiny rebound, dying fast.


def pose_film3_c(T, now):
    ph = (T - 0.7) % F3_PERIOD if T >= 0.7 else 0.0
    ang, since = _f3_angle(ph)
    flash = exp(-since / 0.16) if since >= 0.0 else 0.0
    kick = (since / 0.04) * exp(1.0 - since / 0.04) if 0.0 <= since < 0.6 else 0.0
    jolt = 1.3 * kick  # The board gives a little under the blow.
    ca, sa = cos(ang), sin(ang)
    hx, hy = F3_HINGE

    def place(rec):
        kind, a, b, c = rec[2], rec[3], rec[4], rec[5]
        if kind == 0:
            return a, b + jolt, 2.0, c, FACE_Z
        if kind == 1:
            return -F3_X, a + jolt, 2.0 * b, 0.5, (-1.0, 0.0, 0.0)
        if kind == 2:
            return a, b + jolt, 2.0, c * (1.0 + 0.35 * flash if c > 1.1 else 1.0), FACE_Z
        if kind == 3:
            dx, dy = a - hx, b - hy
            return (hx + dx * ca + dy * sa, hy - dx * sa + dy * ca + jolt, 2.6, c * (1.0 + 0.35 * flash if c > 1.1 else 1.0),
                    FACE_Z)
        return hx + 5.0 * cos(a), hy + 5.0 * sin(a) + jolt, 2.4, 0.55, None  # Wide and sparse: no hot spot.
    return place, 0.32 + 0.1 * sin(TAU * now / 11.0), -0.14 - 0.03 * kick


# ---------------------------------------------------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------------------------------------------------

FORMS = {
    "power3_a": (build_power3_a, pose_power3_a),
    "film3_c": (build_film3_c, pose_film3_c),
}
FIT = {"power3_a": 1.25, "film3_c": 1.08}
PERIOD = {"power3_a": P3_PERIOD, "film3_c": F3_PERIOD}


def register(pack):
    """Add these forms to icons_system2's registry (its eval_targets hook serves every name in it), and their builders
    to devs_pack, given its globals."""
    s2.FORMS.update(FORMS)
    s2.FIT.update(FIT)
    pack["BUILDERS"].update({name: s2._builder(name) for name in FORMS})


if __name__ == "__main__":
    # Every form is registered with the Devs grain count and a manifest entry, stays inside the 124 px form box, and
    # loops: one period on, every grain is where it was, and no lit grain jumps between frames across two periods.
    import types
    trouble = []
    for name in FORMS:
        pts = dp.BUILDERS[name](640, random.Random(sum(map(ord, name))))
        assert len(pts) == 640, (name, len(pts))
        assert name in dp.FORMS_META, f"{name} has no manifest entry"
        box, jump, prev = [0.0, 0.0, 0.0, 0.0], 0.0, None
        for step in range(round((1.0 + 2 * PERIOD[name]) * 60)):
            now = step / 60.0
            tx, ty, tb, _ = dp.eval_targets(name, pts, types.SimpleNamespace(form_at=0.0), now)
            lit = [(x, y) for x, y, b in zip(tx, ty, tb) if b > 0.05]
            box = [min(box[0], *(x for x, _ in lit)), max(box[1], *(x for x, _ in lit)),
                   min(box[2], *(y for _, y in lit)), max(box[3], *(y for _, y in lit))]
            if prev and now > 1.2:
                jump = max(jump, max(math.hypot(x - px, y - py) for x, y, b, px, py, pb in zip(tx, ty, tb, *prev)
                                     if b > 0.05 and pb > 0.05))
            prev = (tx, ty, tb)
        place, _, _ = FORMS[name][1](1.7, 0.0)
        again, _, _ = FORMS[name][1](1.7 + PERIOD[name], 0.0)
        recs = [(0.0, 0.0) + tuple(p[2:]) for p in pts]
        drift = max(math.dist(place(r)[:3], again(r)[:3]) for r in recs)
        print(f"{name:10s} x {box[0]:6.1f} .. {box[1]:5.1f}   y {box[2]:6.1f} .. {box[3]:5.1f}   "
              f"largest step {jump:4.1f} px   drift after a period {drift:.3f}")
        if not (-62 <= box[0] and box[1] <= 62 and -62 <= box[2] and box[3] <= 62) or jump > 14.0 or drift > 0.05:
            trouble.append(name)
    assert not trouble, f"out of the box, jumping or not looping: {trouble}"
    print("ok")
