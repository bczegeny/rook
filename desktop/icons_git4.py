"""The Devs commit graph for git and gh."""

from __future__ import annotations

import math
import random

import devs_pack as dp
import icons_wow2 as w2
from icons_wow2 import PERSP, TAU, _lock, _mv, _Sketch, _unit, _view

sin = math.sin


def _eased_in(T, t0, span):
    """0 before t0, rising smoothly to 1 over span."""
    x = min(1.0, max(0.0, (T - t0) / span))
    return x * x * (3.0 - 2.0 * x)


def _bar(n, a, b, h, rng, wf=0.85, we=1.1):
    """A square bar from a to b, h its half width: four filled faces and four bright edges, no end caps (each end
    meets a commit)."""
    t = _unit(tuple(q - p for p, q in zip(a, b)))
    u = _unit((t[1], -t[0], 0.0)) if abs(t[2]) < 0.9 else (1.0, 0.0, 0.0)  # Across the bar, in the graph's plane.
    w = (t[1] * u[2] - t[2] * u[1], t[2] * u[0] - t[0] * u[2], t[0] * u[1] - t[1] * u[0])
    run = tuple(q - p for p, q in zip(a, b))
    faces, edges = [], []
    for nrm, side in ((u, w), (w, u)):
        for k in (-1.0, 1.0):
            o = tuple(a[i] + k * h * nrm[i] - h * side[i] for i in range(3))
            faces.append(w2._quad(o, run, tuple(2 * h * c for c in side), tuple(k * c for c in nrm), wf))
    for ku in (-1.0, 1.0):
        for kw in (-1.0, 1.0):
            off = tuple(h * (ku * u[i] + kw * w[i]) for i in range(3))
            edges.append(w2._seg(tuple(p + o for p, o in zip(a, off)), tuple(p + o for p, o in zip(b, off)),
                                 _unit(tuple(ku * u[i] + kw * w[i] for i in range(3))), we, 0.15))
    return w2._mesh(n, faces, edges, rng, 0.4)


def _swing(T, mid, reach, period, start):
    """A slow swing about a three-quarter view: still until start - 1, then eased in, then a sine."""
    return mid + reach * _eased_in(T, start - 1.0, 1.0) * sin(TAU * (T - start) / period)


# ---------------------------------------------------------------------------
# D: Graph. The commit graph as a solid in space: each commit a chunky coin facing the viewer, its face filled and
# its rim bright, on a thick square trunk; a branch leaves the middle commit out and forward to its own commit. It
# swings slowly about a three-quarter view, so the coins show their edges and the branch parts from the trunk.
# ---------------------------------------------------------------------------

GR_R, GR_H, GR_BAR = 11.5, 4.0, 3.3  # A commit's radius and half thickness, and a bar's half width.
GR_MAIN = (40.0, 2.0, -38.0)  # The trunk's commits' y, foot to head.
GR_TIP = (34.0, -24.0, 18.0)  # The branch's commit: right, up, and forward.
GR_MID, GR_REACH, GR_SWAY, GR_PITCH = 0.42, 0.32, 6.5, -0.3  # The swing's middle and reach (rad), period, pitch.
GR_START = 2.0  # The swing starts as the dust lands (form seconds).


def _coin_commit(n, c, rng):
    faces = [w2._annulus(GR_H, 0.0, GR_R, 1.0, 0.72), w2._band(GR_R, -GR_H, GR_H, 0.85)]
    edges = [w2._circle(GR_H, GR_R, 1.0, 1.2)]
    return w2._xf(w2._mesh(n, faces, edges, rng, 0.4), w2.I3, c)


def _graph():
    arrive = (0.0, 0.15, 0.3)  # The trunk and its commits; the branch's bar; the branch's commit.
    foot, mid, head = ((0.0, y, 0.0) for y in GR_MAIN)
    d = _unit(tuple(e - m for e, m in zip(GR_TIP, mid)))
    leave = tuple(m + (GR_R + 1.0) * c for m, c in zip(mid, d))
    reach = tuple(e - (GR_R + 1.0) * c for e, c in zip(GR_TIP, d))

    def parts(rng):
        trunk = (_coin_commit(118, foot, rng) + _coin_commit(118, mid, rng) + _coin_commit(118, head, rng)
                 + _bar(46, (0.0, GR_MAIN[0] - GR_R, 0.0), (0.0, GR_MAIN[1] + GR_R, 0.0), GR_BAR, rng)
                 + _bar(50, (0.0, GR_MAIN[1] - GR_R, 0.0), (0.0, GR_MAIN[2] + GR_R, 0.0), GR_BAR, rng))
        return [trunk, _bar(72, leave, reach, GR_BAR, rng), _coin_commit(118, GR_TIP, rng)]

    def frame(T):
        pose = (w2._ry(_swing(T, GR_MID, GR_REACH, GR_SWAY, GR_START)), w2.O3, 1.0)
        return _view(0.0, GR_PITCH), (pose, pose, pose), None
    return _Sketch("Graph", arrive, parts, frame)


# ---------------------------------------------------------------------------
# The registry, in devs_pack's contract, through icons_wow2's machinery, as icons_read7.
# ---------------------------------------------------------------------------

SKETCHES = {"git4_d": _graph}
SPANS = {"git4_d": GR_SWAY}


def _fit(name):
    """icons_read7's fit: the box every lit grain covers over a whole cycle, every 0.1 s, fitted to the form box."""
    sk = w2.SKETCHES[name]
    parts, lock, xs, ys = sk.parts(random.Random(0)), _lock(sk.arrive), [], []
    for k in range(int(SPANS[name] / 0.1) + 12):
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


# icons_read7's limits: the overlay's springs part two grains of one shape by about 0.037 v + 0.0016 a px, so a lit
# grain may part by at most 4 px; no lit grain's glow may step by more than 0.2 in a 60th of a second; and no lit grain
# may jump more than 14 px between frames (icons_system3's step).
PART, MAX_DB, MAX_STEP = 4.0, 0.2, 14.0


def _motion(name, pts, t0, t1, fps=60):
    """The most a lit grain's spring parts from its shape (px), its largest glow step, and its largest step (px)."""
    import types
    scene, prev, prev_v, part, db, step = types.SimpleNamespace(form_at=0.0), None, None, 0.0, 0.0, 0.0
    for f in range(int(t0 * fps), int(t1 * fps)):
        tx, ty, tb, _ = dp.eval_targets(name, pts, scene, f / fps)
        if prev is not None:
            px, py, pb = prev
            vel = [((x - x0) * fps, (y - y0) * fps) for x, y, x0, y0 in zip(tx, ty, px, py)]
            for i, (b, b0) in enumerate(zip(tb, pb)):
                if b > 0.05 or b0 > 0.05:
                    db = max(db, abs(b - b0))
                    step = max(step, math.hypot(*vel[i]) / fps)
                    if prev_v is not None:
                        a = math.hypot(vel[i][0] - prev_v[i][0], vel[i][1] - prev_v[i][1]) * fps
                        part = max(part, 0.037 * math.hypot(*vel[i]) + 0.0016 * a)
            prev_v = vel
        prev = (tx, ty, tb)
    return part, db, step


if __name__ == "__main__":
    # Every sketch has the Devs grain count and a manifest entry, finite targets, no grain past the bright cap, stays
    # in the 124 px form box, loops (one cycle on, every grain is where it was), holds its shape on the springs and
    # never pops its glow or jumps, over two whole cycles from the moment it lands. Run it capped:
    #   scripts/capped /usr/bin/python desktop/icons_git4.py
    import types

    from desk import refuse_real_state
    refuse_real_state()
    trouble = []
    for name, build in BUILDERS.items():
        pts = build(640, random.Random(sum(map(ord, name))))
        assert len(pts) == 640 and None not in pts, name
        assert name in dp.FORMS_META, f"{name} has no manifest entry"
        scene, top, box = types.SimpleNamespace(form_at=0.0), 0.0, [0.0, 0.0, 0.0, 0.0]
        for frame in range(0, 2 * int(30 * SPANS[name]) + 120, 2):
            tx, ty, tb, tz = dp.eval_targets(name, pts, scene, frame / 30.0)
            assert all(map(math.isfinite, tx + ty + tb + tz)), (name, frame)
            top = max(top, max(tb))
            if frame / 30.0 > 2.2:
                lit = [(x, y) for x, y, b in zip(tx, ty, tb) if b > 0.05]
                box = [min(box[0], *(x for x, _ in lit)), max(box[1], *(x for x, _ in lit)),
                       min(box[2], *(y for _, y in lit)), max(box[3], *(y for _, y in lit))]
        t0 = _lock(w2.SKETCHES[name].arrive) + 1.5  # Past the build and every ease-in, into the steady loop.
        a = dp.eval_targets(name, pts, scene, t0)
        b = dp.eval_targets(name, pts, scene, t0 + SPANS[name])
        drift = max(max(math.hypot(x - x1, y - y1), abs(g - g1)) for x, y, g, x1, y1, g1 in zip(a[0], a[1], a[2],
                                                                                                   b[0], b[1], b[2]))
        part, db, step = _motion(name, pts, _lock(w2.SKETCHES[name].arrive) + 0.05,
                                 _lock(w2.SKETCHES[name].arrive) + 0.05 + 2 * SPANS[name])
        print(f"{name} {w2.SKETCHES[name].label:6s} x {box[0]:6.1f} .. {box[1]:5.1f}  y {box[2]:6.1f} .. {box[3]:5.1f}"
              f"  brightest {top:4.2f}  parting {part:4.2f} px  glow step {db:4.3f}  step {step:4.1f} px"
              f"  drift after a cycle {drift:.3f}")
        if not (-62 <= box[0] and box[1] <= 62 and -62 <= box[2] and box[3] <= 62) or top > 2.0 or part > PART \
                or db > MAX_DB or step > MAX_STEP or drift > 0.05:
            trouble.append(name)
    assert not trouble, f"outside the box, too bright, torn by the springs, popping or not looping: {trouble}"
    print("ok")
