"""Git icons, round four (git and gh). The owner found today's Fork (branch3_a) thin and weak, so each concept here is
a lit solid in gold dust, as the chest, the coin and the built prism are: thick round tubes and fat commit rings with
real volume, lit by the key light, never a thin line of dust. Fewer, bolder parts than round three.

- git4_a, Branch: the branch mark as a sculpted solid. A thick trunk joins two commit rings. As the dust lands, the
  branch grows out of the trunk, curving forward in depth, and its commit ring closes at its tip. The mark then sways
  gently, so the branch swings in front of the trunk and its depth shows.
- git4_b, Pull: the pull request mark as a solid. A base lane joins two commit rings. Beside it, a head lane rises
  from its own ring, turns over and ends in a solid arrowhead aimed at the base's top ring. Each beat a soft light
  runs up the head lane into the arrow, and the base's top ring brightens as the request lands. Then the lane dims.
- git4_c, Fork: a solid Y. A stem rises from a commit ring and splits into two branches, each ending in its own ring,
  one swinging forward in depth and one back. Each beat the branches draw together and merge into one line, their
  rings meeting as one, and then part again.

The tubes are drawn as their half that faces the viewer: each grain keeps its place along the tube and across it as
seen, so a tube always reads as a round solid bar and no grain is spent on a back that no one sees. No bead or
roving point, nothing under the form, and no overshoot past the shared landing. Import this module only through
devs_pack, which registers it in one line.
"""

from __future__ import annotations

import math
import random

import devs_pack as dp
import icons_wow2 as w2
from icons_read import _travel
from icons_wow2 import LIGHT, PERSP, TAU, _lock, _mv, _Sketch, _unit, _view

sin, cos, sqrt = math.sin, math.cos, math.sqrt
_smooth = dp._smooth
_HALF = _unit((LIGHT[0], LIGHT[1], LIGHT[2] + 1.0))  # Halfway between the key light and the viewer: the gloss.
RING, BAR = 12.0, 4.6  # A commit ring's radius to its tube's middle line, and every tube's radius.


# ---------------------------------------------------------------------------
# Tubes. A line is a path: path(s) gives its middle line for s from 0 to 1. A grain's geometry is
# (0, 0, 0, 0, 0, 0, weight, s, line, v): v from -1 to 1 is its place across the tube as seen, so the evaluation's
# light falls on the half that faces the viewer.
# ---------------------------------------------------------------------------

def _straight(a, b):
    return lambda s: tuple(p + (q - p) * s for p, q in zip(a, b))


def _ring(c, r=RING):
    """A commit ring in the xy plane round c, s = 0 at its foot (y grows downward)."""
    return lambda s: (c[0] + r * cos(math.pi / 2 + TAU * s), c[1] + r * sin(math.pi / 2 + TAU * s), c[2])


def _cubic(p0, p1, p2, p3):
    def f(s):
        a, b, c, d = (1 - s) ** 3, 3 * s * (1 - s) ** 2, 3 * s * s * (1 - s), s ** 3
        return tuple(a * w + b * x + c * y + d * z for w, x, y, z in zip(p0, p1, p2, p3))
    return f


def _length(path, steps=64):
    pts = [path(k / steps) for k in range(steps + 1)]
    return sum(math.dist(p, q) for p, q in zip(pts, pts[1:]))


def _grains(n, lines, rng, w=0.78, rim=0.3):
    """n grains over lines (index, path, radius), shared by each tube's seen area. A share rim sits on the tube's two
    silhouette edges, so the bar keeps a crisp outline; the rest fill its face evenly as seen."""
    areas = [_length(path) * 2 * r for _, path, r in lines]
    out = []
    for (line, _, _), c in zip(lines, w2._split(n, areas)):
        for k, (s, t) in enumerate(w2._even(c, rng)):
            if t < rim:
                v = (1.0 if k % 2 else -1.0) * (0.92 + 0.05 * rng.random())
            else:
                v = 0.86 * (2.0 * (t - rim) / (1.0 - rim) - 1.0)
            out.append((0.0, 0.0, 0.0, 0.0, 0.0, 0.0, w, s, line, v))
    return out


def _on_tube(path, r, s, v, d):
    """A point on the half of a tube that faces d (toward the viewer), and its normal."""
    c = path(s)
    a, b = path(s - 2e-3), path(s + 2e-3)  # A ring wraps; a bar's path runs on a little past its ends.
    t = _unit(tuple(q - p for p, q in zip(a, b)))
    k = d[0] * t[0] + d[1] * t[1] + d[2] * t[2]
    e = _unit((d[0] - k * t[0], d[1] - k * t[1], d[2] - k * t[2]))
    q = (t[1] * e[2] - t[2] * e[1], t[2] * e[0] - t[0] * e[2], t[0] * e[1] - t[1] * e[0])
    w = sqrt(max(0.0, 1.0 - v * v))
    n = (w * e[0] + v * q[0], w * e[1] + v * q[1], w * e[2] + v * q[2])
    return (c[0] + r * n[0], c[1] + r * n[1], c[2] + r * n[2]), n


def _gloss(V, n, amount=0.55):
    """A soft highlight where the surface turns its normal halfway between the light and the viewer."""
    h = max(0.0, (V[0] * n[0] + V[1] * n[1] + V[2] * n[2]) * _HALF[0] + (V[3] * n[0] + V[4] * n[1] + V[5] * n[2])
            * _HALF[1] + (V[6] * n[0] + V[7] * n[1] + V[8] * n[2]) * _HALF[2])
    return 1.0 + amount * h ** 6


def _drawn(front, at, head):
    """A line drawn up to front (in px along it): 1 once front is head past a point, 0 until it reaches it. The soft
    head keeps every grain's rise over a fifth of a second or more, a sweep and never a pop."""
    return _smooth((front - at) / head)


def _eased_in(T, t0, span):
    """0 before t0, rising smoothly to 1 over span."""
    x = min(1.0, max(0.0, (T - t0) / span))
    return x * x * (3.0 - 2.0 * x)


# ---------------------------------------------------------------------------
# A: Branch. A solid trunk between two commit rings; the branch grows out of it, forward in depth, to a third ring.
# ---------------------------------------------------------------------------

FK_X, FK_Y = -24.0, 40.0  # The trunk's x, and its rings' distance up and down from the middle.
FK_TIP = (25.0, -22.0, 10.0)  # The branch's ring: right, up, and forward of the trunk.
FK_FROM = 20.0  # Where the branch leaves the trunk, below the middle.
FK_DRAW0, FK_DRAW, FK_OPEN = 1.1, 1.0, 0.75  # The branch starts growing (form seconds), grows, and its ring closes.
FK_YAW, FK_SWAY, FK_PITCH = 0.42, 3.2, -0.16  # The sway's reach (rad) and period (s), and the view's pitch.
FK_HEAD, FK_RHEAD = 50.0, 30.0  # The soft heads of the branch's growth and of its ring's closing, in px.


def _branch():
    tx, ty, tz = FK_TIP
    lines = [_straight((FK_X, -FK_Y + RING, 0.0), (FK_X, FK_Y - RING, 0.0)), _ring((FK_X, -FK_Y, 0.0)),
             _ring((FK_X, FK_Y, 0.0)),
             _cubic((FK_X, FK_FROM, 0.0), (FK_X, FK_FROM - 16.0, 0.0), (tx, ty + RING + 16.0, tz), (tx, ty + RING, tz)),
             _ring(FK_TIP)]
    arm_len, tip_len = _length(lines[3]), TAU * RING
    arrive = (0.0, 0.0)  # The trunk and its rings; the branch, which waits dark on its line until it grows.

    def parts(rng):
        return [_grains(370, [(k, lines[k], BAR) for k in (0, 1, 2)], rng),
                _grains(270, [(k, lines[k], BAR) for k in (3, 4)], rng)]

    def frame(T):
        V = _view(FK_YAW * _eased_in(T, FK_DRAW0, 1.0) * sin(TAU * (T - FK_DRAW0) / FK_SWAY), FK_PITCH)
        d = (V[6], V[7], V[8])
        grow = (arm_len + FK_HEAD) * _travel((T - FK_DRAW0) / FK_DRAW, 0.3)
        close = (tip_len / 2 + FK_RHEAD) * _travel((T - FK_DRAW0 - FK_DRAW + 0.3) / FK_OPEN, 0.3)

        def grain(rec):
            g = rec[3]
            line, s, v = g[8], g[7], g[9]
            p, n = _on_tube(lines[line], BAR, s, v, d)
            glow = _gloss(V, n)
            if line == 3:
                glow *= _drawn(grow, s * arm_len, FK_HEAD)
            elif line == 4:  # The ring closes from its foot, where the branch meets it, round both sides.
                glow *= _drawn(close, min(s, 1.0 - s) * tip_len, FK_RHEAD)
            return (*p, *n, glow)
        return V, (grain, grain), None
    return _Sketch("Branch", arrive, parts, frame)


# ---------------------------------------------------------------------------
# B: Pull. A base lane between two rings; a head lane rises from its own ring, turns over and ends in an arrowhead
# aimed at the base's top ring. Each beat a soft light runs up the head lane into the arrow, and the top ring takes it.
# ---------------------------------------------------------------------------

PL_X, PL_Y = 33.0, 38.0  # The lanes' x out from the middle, and their rings' distance up and down.
PL_TURN = 13.0  # The head lane's turn radius at the top.
PL_TIP, PL_LEN, PL_WIDE, PL_THICK = 7.0, 15.0, 11.0, 2.4  # The arrow: its tip's gap before the top ring, its
# length, its half width at its base, and its half thickness.
PL_GHOST = 0.3  # The head lane's light between beats, so the mark keeps its shape.
PL_DRAW, PL_HOLD, PL_DIM, PL_REST = 1.1, 1.1, 0.6, 0.4  # One beat: the light runs up, holds, dims, rests.
PL_START = 1.2  # The first beat starts as the dust lands (form seconds).
PL_HEAD = 40.0  # The light's soft head, in px.
PL_YAW, PL_PITCH = 0.22, -0.14  # The sway's reach, two beats long, and the view's pitch.


def _pull_lines():
    x, y, r = PL_X, PL_Y, PL_TURN
    tip = -x + RING + BAR + PL_TIP
    up, turn, flat = 2 * y - RING - r, math.pi / 2 * r, x - r - tip - PL_LEN + 1.0
    total = up + turn + flat

    def head(s):  # Up from the ring, round the turn, and along the top into the arrow's base.
        d = s * total
        if d <= up:
            return (x, y - RING - d, 0.0)
        if d <= up + turn:
            a = (d - up) / r
            return (x - r + r * cos(a), -y + r - r * sin(a), 0.0)
        return (x - r - (d - up - turn), -y, 0.0)
    base = _straight((-x, -y + RING, 0.0), (-x, y - RING, 0.0))
    return [base, _ring((-x, -y, 0.0)), _ring((-x, y, 0.0)), _ring((x, y, 0.0)), head], total, tip


def _arrow(n, tip, y, rng):
    """A solid arrowhead pointing left: a thick triangle plate, its face even and its edges bright (its back is never
    seen). Each grain keeps its share of the way back from the tip, as line 5's s, so the light reaches it in order."""
    a, b, c = (tip, -y), (tip + PL_LEN, -y - PL_WIDE), (tip + PL_LEN, -y + PL_WIDE)
    face = [w2._tri((*a, PL_THICK), (*b, PL_THICK), (*c, PL_THICK), (0.0, 0.0, 1.0), 0.62)]
    edges = [w2._seg((*p, 0.0), (*q, 0.0), _unit((q[1] - p[1], p[0] - q[0], 0.6)), 0.9, 0.4)
             for p, q in ((a, b), (c, a), (b, c))]  # Each edge's normal points out of the plate, and a little forward.
    out = w2._mesh(n, face, edges, rng, 0.45)
    return [(*g[:7], (g[0] - tip) / PL_LEN, 5, 0.0) for g in out]


def _pull():
    lines, head_len, tip = _pull_lines()
    period = PL_DRAW + PL_HOLD + PL_DIM + PL_REST
    run = head_len + PL_LEN
    arrive = (0.0, 0.0)  # The base lane and both lower rings; the head lane and its arrow.

    def parts(rng):
        return [_grains(360, [(k, lines[k], BAR) for k in (0, 1, 2, 3)], rng),
                _grains(190, [(4, lines[4], BAR)], rng) + _arrow(90, tip, PL_Y, rng)]

    def frame(T):
        V = _view(PL_YAW * sin(math.pi * T / period), PL_PITCH)
        d = (V[6], V[7], V[8])
        c = w2._cycle(T, PL_START, period)
        front = (run + PL_HEAD) * _travel(c / PL_DRAW, 0.3) if c >= 0.0 else 0.0
        dim = _smooth((c - PL_DRAW - PL_HOLD) / PL_DIM) if c >= 0.0 else 0.0
        landed = _smooth((c - PL_DRAW + 0.25) / 0.35) * (1.0 - _smooth((c - PL_DRAW - 0.3) / 0.9)) if c >= 0 else 0.0

        def grain(rec):
            g = rec[3]
            line, s, v = g[8], g[7], g[9]
            if line == 5:  # The arrowhead, lit from its base, where the lane runs in, to its tip.
                p, n = g[:3], g[3:6]
            else:
                p, n = _on_tube(lines[line], BAR, s, v, d)
            glow = _gloss(V, n)
            if line >= 4:
                lit = _drawn(front, s * head_len if line == 4 else head_len + (1.0 - s) * PL_LEN, PL_HEAD)
                glow *= PL_GHOST + (1.0 - PL_GHOST) * lit * (1.0 - dim)
            elif line == 1:
                glow *= 1.0 + 0.12 * landed
            return (*p, *n, glow)
        return V, (grain, grain), None
    return _Sketch("Pull", arrive, parts, frame)


# ---------------------------------------------------------------------------
# C: Fork. A solid Y: a stem rises from a commit ring and splits into two branches, each ending in a ring, one forward
# in depth and one back. Each beat the branches draw together and merge into one line, then part again.
# ---------------------------------------------------------------------------

FY_Y, FY_SPLIT = 40.0, 8.0  # The rings' distance up and down from the middle, and where the stem splits.
FY_SX, FY_SZ = 27.0, 12.0  # How far out each branch's ring sits, parted, and how far forward or back in depth.
FY_JOIN, FY_MERGED, FY_PART, FY_HOLD = 1.0, 0.35, 1.0, 1.3  # One beat: drawing together, merged, parting, parted.
FY_START = 2.1  # The first join (form seconds): the Y holds a little after the dust lands.
FY_YAW, FY_PITCH = 0.26, -0.14  # The view's sway, two beats long, and its pitch.
FY_MERGE_GLOW = 0.6  # Merged, the two branches lie on one line, so each takes this share of its light.


def _fork():
    period = FY_JOIN + FY_MERGED + FY_PART + FY_HOLD
    stem, foot = _straight((0.0, FY_Y - RING, 0.0), (0.0, FY_SPLIT, 0.0)), _ring((0.0, FY_Y, 0.0))
    arrive = (0.0, 0.0)  # The stem and its ring; the two branches and theirs.

    def branches(a):
        """Lines 2 to 5, the branches and their rings, a share a of the way apart."""
        out = []
        for side in (-1.0, 1.0):
            x, z = side * FY_SX * a, side * FY_SZ * a
            out += [_cubic((0.0, FY_SPLIT, 0.0), (0.0, FY_SPLIT - 15.0, 0.0), (x, -FY_Y + RING + 15.0, z),
                           (x, -FY_Y + RING, z)), _ring((x, -FY_Y, z))]
        return out

    def parts(rng):
        return [_grains(190, [(0, stem, BAR), (1, foot, BAR)], rng),
                _grains(450, [(k + 2, line, BAR) for k, line in enumerate(branches(1.0))], rng)]

    def apart(T):
        c = w2._cycle(T, FY_START, period)
        if c < 0.0 or c >= FY_JOIN + FY_MERGED + FY_PART:
            return 1.0
        if c < FY_JOIN:
            return 1.0 - _travel(c / FY_JOIN, 0.3)
        return _travel((c - FY_JOIN - FY_MERGED) / FY_PART, 0.3)

    def frame(T):
        V = _view(FY_YAW * _eased_in(T, FY_START - 1.0, 1.0) * sin(math.pi * (T - FY_START) / period), FY_PITCH)
        d = (V[6], V[7], V[8])
        a = apart(T)
        lines = [stem, foot] + branches(a)
        shared = FY_MERGE_GLOW + (1.0 - FY_MERGE_GLOW) * _smooth(a / 0.6)

        def grain(rec):
            g = rec[3]
            line, s, v = g[8], g[7], g[9]
            p, n = _on_tube(lines[line], BAR, s, v, d)
            return (*p, *n, _gloss(V, n) * (shared if line >= 2 else 1.0))
        return V, (grain, grain), None
    return _Sketch("Fork", arrive, parts, frame)


# ---------------------------------------------------------------------------
# The registry, in devs_pack's contract, through icons_wow2's machinery, as icons_read7.
# ---------------------------------------------------------------------------

SKETCHES = {"git4_a": _branch, "git4_b": _pull, "git4_c": _fork}
SPANS = {"git4_a": FK_SWAY, "git4_b": 2 * (PL_DRAW + PL_HOLD + PL_DIM + PL_REST),  # One whole cycle, sway included.
         "git4_c": 2 * (FY_JOIN + FY_MERGED + FY_PART + FY_HOLD)}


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
                   w2._evaluate(n, points, now, scene.form_at, float(dp.FORMS_META.get(n, {}).get("persp", PERSP))))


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
