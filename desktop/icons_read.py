"""The Devs search prisms."""

from __future__ import annotations

import math
import random

import devs_pack as dp
import icons_wow2 as w2
from icons_wow2 import O3, PERSP, TAU, LIGHT, _lock, _mesh, _mm, _mv, _rx, _ry, _Sketch, _tri, _unit, _view

sin, cos = math.sin, math.cos
_smooth = dp._smooth


def _at(pose, g, dz=0.0, glow=1.0):
    """Grain g moved by a rigid pose, dz toward the viewer in its own frame first."""
    m, t, _ = pose
    p = _mv(m, (g[0], g[1], g[2] + dz))
    return (p[0] + t[0], p[1] + t[1], p[2] + t[2], *_mv(m, g[3:6]), glow)


def _mix(a, b, f):
    return tuple(p + (q - p) * f for p, q in zip(a, b))


# ---------------------------------------------------------------------------
# prism2: the search prism as a solid cut crystal.
# ---------------------------------------------------------------------------

PR_H, PR_R = 52.0, 38.0  # From the centre to an apex, and to a corner of the girdle.
PR_SPIN, PR_TILT = 0.3, -0.22  # The turn in rad/s (a quarter turn repeats it), and the view's pitch.
PR_GAP, PR_TAPER = 6.0, 9.0  # An edge stops this far short of a corner, and dims over this much more.
PR_INSET = 0.92  # A face's grains keep within this share of the way from its middle to its corners.
PR_GLINT = 0.6  # How much a facet brightens when it meets the light; an edge, a quarter of that.
_HALF = _unit((LIGHT[0], LIGHT[1], LIGHT[2] + 1.0))  # Halfway between the key light and the viewer.


def _edge(a, b, nrm, n, rng):
    """n grains evenly along an edge from a to b, stopping PR_GAP short of each corner and dimming toward it."""
    ln, out = math.dist(a, b), []
    for k in range(n):
        d = PR_GAP + (ln - 2 * PR_GAP) * (k + 0.5 + rng.uniform(-0.15, 0.15)) / n
        w = 1.15 * (0.55 + 0.45 * _smooth(min(d, ln - d) / (PR_GAP + PR_TAPER)))
        out.append((*_mix(a, b, d / ln), *nrm, w, d / ln))
    return out


def _crystal(n_face, n_edge, rng):
    top, bot = (0.0, -PR_H, 0.0), (0.0, PR_H, 0.0)
    eq = [(PR_R * cos(a), 0.0, PR_R * sin(a)) for a in (TAU * (k + 0.5) / 4 for k in range(4))]
    faces, normals = [], {}
    for k in range(4):
        a, b = eq[k], eq[(k + 1) % 4]
        for apex in (top, bot):
            u, v = [p - q for p, q in zip(a, apex)], [p - q for p, q in zip(b, apex)]
            nrm = _unit((u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]))
            if sum(p * q for p, q in zip(nrm, apex)) + sum(p * q for p, q in zip(nrm, a)) < 0:
                nrm = tuple(-x for x in nrm)  # Outward.
            # The face's grains keep a little in from its edges and corners, so the edges stay crisp lines and no
            # corner gathers a knot; this also fixes the crystal's size whatever the grains' random places.
            mid = tuple((p + q + r) / 3 for p, q, r in zip(apex, a, b))
            faces.append(_tri(*(_mix(mid, v, PR_INSET) for v in (apex, a, b)), nrm, 0.7))
            for e in ((apex, a), (apex, b), (a, b)):
                normals.setdefault(tuple(sorted(e)), []).append(nrm)
    face = _mesh(n_face, faces, [], rng)
    edges = list(normals.items())
    per = w2._split(n_edge, [math.dist(*e) for e, _ in edges])
    edge = []
    for (e, ns), c in zip(edges, per):
        edge += _edge(*e, _unit(tuple(sum(x) for x in zip(*ns))), c, rng)
    return face, edge


def _prism2():
    """The prism: a solid bipyramid crystal turning calmly. Faces take the key light and dim as they turn away, and
    each flashes as it meets the light."""
    arrive = (0.0, 0.08)  # The faces, the edges.

    def parts(rng):
        return list(_crystal(440, 200, rng))

    def frame(T):
        m = _mm(_rx(0.06 * sin(TAU * T / 13.0)), _ry(PR_SPIN * T))
        V = _view(0.0, PR_TILT)
        VM = _mm(V, m)
        pose = (m, O3, 1.0)

        def facet(rec):
            g = rec[3]
            n = _mv(VM, g[3:6])
            h = max(0.0, n[0] * _HALF[0] + n[1] * _HALF[1] + n[2] * _HALF[2])
            if rec[1]:
                return _at(pose, g, 0.0, 1.0 + 0.25 * PR_GLINT * h ** 10)
            # A face seen edge on packs its grains into a line, so it dims as it turns, and no corner gathers a knot.
            return _at(pose, g, 0.0, (1.0 + PR_GLINT * h ** 10) * (0.3 + 0.7 * max(0.0, n[2])))
        return V, (facet, facet), None
    return _Sketch("Crystal", arrive, parts, frame)


def _travel(u, a=0.25):
    """Eased travel from 0 to 1: speed rises smoothly over the first share a, holds, and falls over the last a, so
    both speed and acceleration are continuous."""
    u = min(1.0, max(0.0, u))
    v = 1.0 / (1.0 - a)
    if u < a:
        x = u / a
        return v * a * (x ** 3 - x ** 4 / 2)
    if u > 1.0 - a:
        x = (1.0 - u) / a
        return 1.0 - v * a * (x ** 3 - x ** 4 / 2)
    return v * (a / 2 + u - a)


# prism3: today's nested prism, built in a sequence (the owner approved it on 2026-12-01; this is its polish). Its
# lines are today's: the same corners, the same grains on each edge, the same depth shading and brightness, the same
# turn. Only the order differs. The inner crystal forms first, out of the resting loop. The cage's grains leave the
# loop as it dissolves and wait dark on their edges. The cage then draws itself in mirrored pairs that spiral down
# round the crystal with its turn, quicker as it goes, and brightens softly as its last edge closes. Last, the
# connectors beam in from the cage's corners to the inner crystal's, and the core brightens to today's light.
P3_OUT, P3_IN = (52.0, 42.0), (26.0, 20.5)  # Each crystal's half height and girdle radius, as today's prism.
P3_SPIN, P3_TILT, P3_SPIN_UP = 0.46, 0.30, 1.5  # Today's turn (rad/s) and pitch; how long the turn eases in.
P3_EDGE = ((34, 26, 0.32), (14, 12, 0.28))  # Grains on a sloped edge and a girdle edge, and their scatter: cage, core.
P3_SPINE, P3_BEAM_N = 24, 80  # Today's spine through the core; the connectors' grains.
P3_DRAW0 = 1.25  # The cage starts drawing as the dust lands, seconds into the form.
P3_SLOTS = (0.0, 0.22, 0.42, 0.6, 0.76, 0.9)  # When each mirrored pair starts, after P3_DRAW0: a quickening cascade.
P3_DRAW, P3_HEAD = 1.0, 0.8  # One edge's draw, and the share of it its soft head spans.
P3_BEAM, P3_BEAM_GAP, P3_BEAM_HEAD = 0.9, 0.1, 0.9  # One connector's beam; between beams; its soft head's share.
P3_SETTLE, P3_CORE0 = 0.15, 0.8  # The cage's soft brightening as it closes; the core's light before the beams.


def _p3_verts(h, r, turn):
    eq = [(r * cos(turn + k * math.pi / 2), 0.0, r * sin(turn + k * math.pi / 2)) for k in range(4)]
    return (0.0, -h, 0.0), (0.0, h, 0.0), eq


def _p3_lines():
    """Every line as (kind, slot, from, to, grains, scatter): kind 0 the inner crystal and its spine, 1 the cage (slot
    is its draw slot), 2 a connector (its beam slot). A cage edge and a connector run the way they draw. The view's
    turn carries a corner toward lower angles, so the girdle draws from each corner to the one before it, with the
    turn, and each next pair is a quarter turn on the same way."""
    top, bot, eq = _p3_verts(*P3_OUT, 0.0)
    itop, ibot, ieq = _p3_verts(*P3_IN, math.pi / 4)
    (cs, cg, cj), (is_, ig, ij) = P3_EDGE
    lines = [(0, 0, a, b, is_, ij) for a, b in [(itop, v) for v in ieq] + [(ibot, v) for v in ieq]]
    lines += [(0, 0, ieq[k], ieq[(k + 1) % 4], ig, ij) for k in range(4)] + [(0, 0, itop, ibot, P3_SPINE, ij)]
    cage = [((top, eq[0]), (top, eq[2])), ((top, eq[3]), (top, eq[1])),
            ((eq[0], eq[3]), (eq[2], eq[1])), ((eq[3], eq[2]), (eq[1], eq[0])),
            ((eq[0], bot), (eq[2], bot)), ((eq[3], bot), (eq[1], bot))]
    for slot, pair in enumerate(cage):
        lines += [(1, slot, a, b, cg if a[1] == b[1] else cs, cj) for a, b in pair]
    beams = [(top, itop), (eq[0], ieq[0]), (eq[3], ieq[3]), (eq[2], ieq[2]), (eq[1], ieq[1]), (bot, ibot)]
    counts = w2._split(P3_BEAM_N, [math.dist(a, b) for a, b in beams])
    lines += [(2, k, a, b, n, ij) for k, ((a, b), n) in enumerate(zip(beams, counts))]
    return lines


def _prism3():
    arrive = (0.0, 0.0, 0.0)  # The inner crystal, the cage, the connectors: all leave the loop together.
    close = P3_DRAW0 + P3_SLOTS[-1] + P3_DRAW  # The cage's last edge closes.
    beam0 = close - 0.3
    done = beam0 + 5 * P3_BEAM_GAP + P3_BEAM

    def parts(rng):
        out = {0: [], 1: [], 2: []}
        for kind, slot, a, b, n, jit in _p3_lines():
            for k in range(n):  # As devs_pack._edge_line, keeping each grain's share along its line.
                u = (k + 0.5 + rng.uniform(-0.22, 0.22)) / n
                p = tuple(pa + (pb - pa) * u + rng.gauss(0, jit) for pa, pb in zip(a, b))
                out[kind].append((*p, 0.0, 0.0, 0.0, 1.0, u, kind, slot))
        return [out[0], out[1], out[2]]

    def front(t, t0, length, head):
        """How far a line has drawn: its soft head runs from its start past its end, eased."""
        return (1.0 + head) * _travel((t - t0) / length, 0.15)

    def frame(T):
        x = min(1.0, T / P3_SPIN_UP)  # The turn eases in from still, with no jerk.
        turn = P3_SPIN * (P3_SPIN_UP * (x ** 3 - x ** 4 / 2) + max(0.0, T - P3_SPIN_UP))
        V = _view(turn, P3_TILT)
        arrived = sum(_smooth((T - beam0 - k * P3_BEAM_GAP - P3_BEAM * 0.8) / 0.5) for k in range(6)) / 6
        core = P3_CORE0 + (1.0 - P3_CORE0) * arrived
        settle = 1.0 + P3_SETTLE * (_smooth((T - close + 0.15) / 0.3) - _smooth((T - close - 0.15) / 0.8))

        def grain(rec):
            g = rec[3]
            kind, slot, u = g[8], g[9], g[7]
            if kind == 0:
                glow = core
            elif kind == 1:
                glow = _smooth((front(T, P3_DRAW0 + P3_SLOTS[slot], P3_DRAW, P3_HEAD) - u) / P3_HEAD) * settle
            else:
                glow = _smooth((front(T, beam0 + slot * P3_BEAM_GAP, P3_BEAM, P3_BEAM_HEAD) - u) / P3_BEAM_HEAD)
            # Today's light: devs_pack._depth_shade(z, 46) * 1.02, which the evaluation's own shading becomes.
            zn = max(-1.0, min(1.0, (V[6] * g[0] + V[7] * g[1] + V[8] * g[2]) / 46.0))
            depth = 0.30 + 1.08 * (0.5 + 0.5 * zn) ** 1.25
            return (*g[:6], glow * 1.02 * depth / (0.62 + 0.5 * depth))
        return V, (grain, grain, grain), None
    return _Sketch("Polished", arrive, parts, frame)


# ---------------------------------------------------------------------------
# The registry, in devs_pack's contract, through icons_wow2's machinery (its build, evaluation and fit).
# ---------------------------------------------------------------------------

SKETCHES = {"prism2": _prism2, "prism3": _prism3}
SPANS = {"prism2": 13.0, "prism3": 14.0}


def _fit(name):
    """icons_wow2's fit (the box every lit grain covers, fitted to the Devs form box), over one whole cycle, every
    grain and every 0.1 s, so no moving part goes past the box."""
    sk = w2.SKETCHES[name]
    parts, lock, xs, ys = sk.parts(random.Random(0)), _lock(sk.arrive), [], []
    for k in range(int(SPANS[name] / 0.1) + 2):
        V, poses, _ = sk.frame(lock + 0.1 * k)
        for p, part in enumerate(parts):
            for g in part:
                x, y, z, *_, glow = w2._place(poses[p], (0.0, p, 0.5, g))
                if glow > 0.05:
                    xv, yv, zv = _mv(V, (x, y, z))
                    q = 1.0 / (1.0 - zv / PERSP)
                    xs.append(xv * q)
                    ys.append(yv * q)
    k = min(w2.BOX_W / (max(xs) - min(xs)), w2.BOX_H / (max(ys) - min(ys)))
    w2._FIT[name] = (k, (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0 - w2.FOOT / k)


def _build(name, grains, rng):
    if name not in w2._FIT:
        _fit(name)
    return w2._build(name, grains, rng)


# prism3 keeps today's prism's own size and place, unfitted, so its lines match today's grain for grain.
w2._FIT["prism3"] = (1.0, 0.0, 0.0)
BUILDERS, EVAL = {}, {}
for _name, _make in SKETCHES.items():
    w2.SKETCHES[_name] = _make()
    BUILDERS[_name] = lambda grains, rng, n=_name: _build(n, grains, rng)
    EVAL[_name] = (lambda points, scene, now, n=_name:
                   w2._evaluate(n, points, now, scene.form_at, float(dp.FORMS_META.get(n, {}).get("persp", PERSP)),
                                w2.start_for(scene, n)))


def register():
    """devs_pack's one line: add the forms, and answer eval_targets for them."""
    dp.BUILDERS.update(BUILDERS)
    before = dp.eval_targets

    def eval_targets(name, points, scene, now):
        return EVAL[name](points, scene, now) if name in EVAL else before(name, points, scene, now)
    dp.eval_targets = eval_targets


# The overlay's springs (Scene._move) pull each grain with omega from 7.5 to 10 rad/s and damping 1.1 omega, so a
# grain trails a target moving at v by 1.1 v / omega, and grains of the fastest and slowest springs part by
# 0.037 v. Kept under 1 px, the dust moves as one: v under 27 px/s. Under acceleration a they part by about
# a (1 / 7.5^2 - 1 / 10^2), under 1 px for a under 128 px/s^2. Glow is not smoothed at all, so no grain's glow may
# change by more than 0.1 in a 60th of a second: a full rise then takes at least a quarter second, a fade, not a pop.
MOTION = ("prism3",)
MAX_V, MAX_A, MAX_DB = 27.0, 128.0, 0.1


def _motion(name, pts, t0, t1, fps=60):
    """The most any lit grain's target moves, in px/s, accelerates, in px/s^2, and changes its glow in one frame,
    from t0 to t1 seconds into the form, each with its time: ((v, t), (a, t), (db, t))."""
    import types
    scene, prev, prev_v = types.SimpleNamespace(form_at=0.0), None, None
    best = [(0.0, 0.0), (0.0, 0.0), (0.0, 0.0)]
    for f in range(int(t0 * fps), int(t1 * fps)):
        t = f / fps
        tx, ty, tb, _ = dp.eval_targets(name, pts, scene, t)
        if prev is not None:
            px, py, pb = prev
            vel = [((x - x0) * fps, (y - y0) * fps) for x, y, x0, y0 in zip(tx, ty, px, py)]
            lit = [b > 0.02 or b0 > 0.02 for b, b0 in zip(tb, pb)]
            v = max((math.hypot(*w) for w, on in zip(vel, lit) if on), default=0.0)
            db = max(abs(b - b0) for b, b0 in zip(tb, pb))
            a = 0.0
            if prev_v is not None:
                a = max((math.hypot(w[0] - w0[0], w[1] - w0[1]) * fps for w, w0, on in zip(vel, prev_v, lit) if on),
                        default=0.0)
            for k, x in enumerate((v, a, db)):
                if x > best[k][0]:
                    best[k] = (x, t)
            prev_v = vel
        prev = (tx, ty, tb)
    return best


if __name__ == "__main__":
    # Every sketch has the Devs grain count and a manifest entry, finite targets, no grain past the bright cap (so no
    # knot of light can bloom into an orb), stays in the Devs form box over 12 s, and ends each cycle where the next
    # one starts, so the loop has no jump. Run it capped:
    #   scripts/capped /usr/bin/python desktop/icons_read.py
    import types

    from desk import refuse_real_state
    refuse_real_state()
    CAP = 2.0
    trouble = []
    for name, build in BUILDERS.items():
        pts = build(640, random.Random(sum(map(ord, name))))
        assert len(pts) == 640 and None not in pts, name
        assert name in dp.FORMS_META, f"{name} has no manifest entry"
        scene, top, box = types.SimpleNamespace(form_at=0.0), 0.0, [0.0, 0.0, 0.0, 0.0]
        for frame in range(0, 360, 2):
            tx, ty, tb, tz = dp.eval_targets(name, pts, scene, frame / 30.0)
            assert len(tx) == 640 and all(map(math.isfinite, tx + ty + tb + tz)), (name, frame)
            top = max(top, max(tb))
            if frame / 30.0 > 2.2:
                lit = [(x, y) for x, y, b in zip(tx, ty, tb) if b > 0.05]
                box = [min(box[0], *(x for x, _ in lit)), max(box[1], *(x for x, _ in lit)),
                       min(box[2], *(y for _, y in lit)), max(box[3], *(y for _, y in lit))]
        print(f"{name:8s} {w2.SKETCHES[name].label:8s} x {box[0]:6.1f} .. {box[1]:5.1f}   "
              f"y {box[2]:6.1f} .. {box[3]:5.1f}   brightest grain {top:4.2f}")
        if not (-72 < box[0] and box[1] < 72 and -66 < box[2] and box[3] < 64) or top > CAP:
            trouble.append(name)
    for name in MOTION:
        # From the moment every part has landed (the shared send morph before it is the same for every Devs form)
        # through two whole cycles, or the prism's build and six seconds of its turn.
        sk = w2.SKETCHES[name]
        pts = BUILDERS[name](640, random.Random(sum(map(ord, name))))
        t0 = _lock(sk.arrive) - w2.ALIGN + 0.2
        (v, tv), (a, ta), (db, tdb) = _motion(name, pts, t0, t0 + 2 * SPANS[name])
        print(f"{name:8s} fastest {v:5.1f} px/s at {tv:5.2f} s   hardest turn {a:6.1f} px/s^2 at {ta:5.2f} s   "
              f"glow step {db:4.3f} at {tdb:5.2f} s")
        if v > MAX_V or a > MAX_A or db > MAX_DB:
            trouble.append(name)
    assert not trouble, f"outside the form box, past the bright cap, or faster than the springs carry: {trouble}"
    print("ok")
