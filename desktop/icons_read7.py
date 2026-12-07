"""Reading icons, round seven (Read). Each one is a lit solid in gold dust, as the chest, the coin and the figure are,
with parts nested in depth, as the built prism is. Its reading starts as the dust lands, and its beat is about three
seconds, so a short read shows it.

- read7_a, Tome: a thick open book with page blocks, stacked fore-edges and boards. A soft light reads the left
  page's lines and then the right page's. Then the top right sheet lifts, curls over the spine and settles on the
  left, and the reading starts again on the fresh pages.
- read7_b, Spectacles: solid reading glasses, thick lit rims, a bridge and arms that reach back in depth, turning a
  little. Through each lens the lines of a page drift past, swelling at the lens's middle as a lens magnifies, and
  step up a line every 1.7 s. The rims hide the text outside the glass.
- read7_c, Gather: a thick tablet, turning slowly. Its words float before it as loose dust. The reading light gathers
  the dust into crisp words on the face, line by line, and the words brighten as they land. Read, they loosen back
  into dust from the top line down.

No dog-eared page, no text smudge, no bead or roving point, nothing under the form, and no overshoot past the shared
landing. Import this module only through devs_pack, which registers it in one line.
"""

from __future__ import annotations

import math
import random

import devs_pack as dp
import icons_wow2 as w2
import icons_writing as iw
from icons_read import _travel
from icons_wow2 import PERSP, TAU, _box_pieces, _lock, _mesh, _mv, _Sketch, _view

sin, cos = math.sin, math.cos
_smooth = dp._smooth
UNREAD, READ, BAND = 0.38, 1.0, 0.45  # A text grain's glow unread and read, and the reading band's extra light.


def _words(seed, x0, x1):
    """Crisp words from x0 to x1: (start, end) pairs with clear gaps."""
    r, out, x = random.Random(seed), [], x0
    while x < x1 - 4.0:
        length = min(r.uniform(5.0, 12.0), x1 - x)
        out.append((x, x + length))
        x += length + r.uniform(3.4, 4.4)
    return out


def _rows(n, rows, rng, jit=0.45):
    """n grains spread evenly along the words of rows ((key, words), ...): each is (x, key, word, share along the
    row), with a little scatter across the line only, so a word is a crisp stroke, not a smudge."""
    spans = [(key, a, b) for key, words in rows for a, b in words]
    total, out = sum(b - a for _, a, b in spans), []
    for i in range(n):
        d = total * (i + 0.5) / n
        for key, a, b in spans:
            if d <= b - a or (key, a) == spans[-1][:2]:
                out.append((a + d + rng.uniform(-0.25, 0.25), key, rng.uniform(-jit, jit)))
                break
            d -= b - a
    return out


def _front(d, soft):
    """A soft front's light where it has passed by d: 0 ahead of it, 1 well behind."""
    return _smooth((d + soft / 2) / soft)


def _band(d, width, lag):
    return math.exp(-((d - lag) / width) ** 2)


# ---------------------------------------------------------------------------
# A: Tome. A thick open book; a light reads both pages, and the top right sheet turns.
# ---------------------------------------------------------------------------

TM_W, TM_H, TM_T = 42.0, 31.0, 7.0  # A page's width; half its height; the page block's thickness at the fore-edge.
TM_BOARD = 2.5  # How far the boards reach past the pages.
TM_ROWS = (-21.0, -12.5, -4.0, 4.5, 13.0, 21.5)  # Each line's y.
TM_X0, TM_X1 = 5.0, 37.0  # A line's start and end, from the spine.
TM_RET = 10.0  # Reading distance from a line's end to the next line's start.
TM_READ, TM_FLIP, TM_REST = 1.2, 2.5, 0.3  # One page's read; one point of the sheet's turn; the pause after it lands.
TM_LAG = 0.3  # The free edge lifts and lands this long after the root: the sheet curls.
TM_TURN = TM_FLIP + TM_LAG  # The whole turn, root lifting to free edge landing.
TM_SOFT, TM_BAND = 70.0, 0.25  # The reading front's soft span, in reading distance; the band's light.
TM_VIEW = (0.42, 0.62)  # A small turn, and looking down on the book as on a lectern.


def _tm_rise(s):
    """A page's height over its block's base, s from 0 at the spine to 1 at the fore-edge: it dips into the gutter."""
    return TM_T * (1.0 - (1.0 - s) ** 2.4)


def _tm_slope(s):
    return TM_T * 2.4 * (1.0 - s) ** 1.4 / TM_W


def _tm_surface(x, y, lift=0.0):
    """The page surface over x (negative on the left page) and its normal."""
    s, side = min(1.0, abs(x) / TM_W), 1.0 if x >= 0 else -1.0
    nx, nz = -side * _tm_slope(s), 1.0
    n = math.hypot(nx, nz)
    return (x, y, _tm_rise(s) + lift), (nx / n, 0.0, nz / n)


def _tm_reading():
    """Each page's rows, the reading distance of each row's start, and the page's whole reading distance."""
    words = [_words(300 + k, TM_X0, TM_X1 - (9.0 if k == len(TM_ROWS) - 1 else 0.0)) for k in range(len(TM_ROWS))]
    starts, s = [], 0.0
    for k in range(len(TM_ROWS)):
        starts.append(s - TM_X0)
        s += TM_X1 - TM_X0 + TM_RET
    return words, starts, s - TM_RET + TM_SOFT


def _tome():
    arrive = (0.0, 0.0, 0.0, 0.08, 0.12)  # Boards, page faces, fore-edges, text, the turning sheet.
    lock = _lock(arrive)
    start = lock - 0.35  # The light starts as the dust settles.
    turn0 = 2 * TM_READ
    period = turn0 + TM_TURN + TM_REST
    words, starts, total = _tm_reading()

    def parts(rng):
        # Boards: their outline and rim, under each page block.
        boards = []
        bw, bh = TM_W + TM_BOARD, TM_H + TM_BOARD
        for side in (-1.0, 1.0):
            for a, b, nrm in (((0.0, -bh), (side * bw, -bh), (0.0, -1.0, 0.8)),
                              ((side * bw, -bh), (side * bw, bh), (side, 0.0, 0.8)),
                              ((side * bw, bh), (0.0, bh), (0.0, 1.0, 0.8))):
                boards.append(w2._seg((a[0], a[1], -1.2), (b[0], b[1], -1.2), w2._unit(nrm), 1.0, 0.22))
        boards = _mesh(70, [], boards, rng, 1.0)
        # Page faces: dim dust over both pages, lit by the curve's own normal.
        faces = []
        for side in (-1.0, 1.0):
            def face(c, rng, side=side):
                out = []
                for s, t in w2._even(c, rng):
                    p, n = _tm_surface(side * TM_W * s, -TM_H + 2 * TM_H * t)
                    out.append((*p, *n, 0.5, rng.random()))
                return out
            faces.append((TM_W * TM_H, face))
        faces = _mesh(90, faces, [], rng, 0.0)
        # The block's edges: the fore-edge's stacked pages, and the curved top and foot of each page block.
        edges = []
        for side in (-1.0, 1.0):
            for k in range(4):
                z = TM_T * (k + 0.5) / 4.0 - 0.3
                edges.append(w2._seg((side * TM_W, -TM_H, z), (side * TM_W, TM_H, z),
                                     w2._unit((side, 0.0, 0.35)), 0.75 + 0.12 * k, 0.18))
            for y in (-TM_H, TM_H):
                def curve(c, rng, side=side, y=y):
                    out = []
                    for k in range(c):
                        s = (k + 0.5 + rng.uniform(-0.2, 0.2)) / c
                        p, n = _tm_surface(side * TM_W * s, y)
                        out.append((*p, n[0], (1.0 if y > 0 else -1.0) * 0.5, n[2], 1.15, s))
                    return out
                edges.append((TM_W * 1.05, curve))
        edges = _mesh(140, [], edges, rng, 1.0)
        # Text: crisp lines on both pages, on the page's curve.
        rows = [((side, r), words[r]) for side in (0, 1) for r in range(len(TM_ROWS))]
        text = []
        for x, (side, r), jit in _rows(230, rows, rng):
            p, n = _tm_surface(x if side else x - TM_X0 - TM_X1, TM_ROWS[r] + jit, 0.5)  # Left: mirrored span.
            text.append((*p, *n, iw.INK, rng.random(), side, r, x))
        # The sheet: its free edge and foot and head bright, its face soft. It carries no normal: it is lit the
        # same from either side, so it never goes dark edge on.
        sheet = []
        for s, t in w2._even(50, rng):
            sheet.append((s, -TM_H + 2 * TM_H * t, 0.0, 0.0, 0.0, 0.0, 0.5, 0.0))
        for k in range(30):
            s = (k + 0.5) / 30
            sheet.append((1.0, -TM_H + 2 * TM_H * s + rng.gauss(0, 0.2), 0.0, 0.0, 0.0, 0.0, 1.1, 1.0))
        for k in range(30):
            s = (k % 15 + 0.5) / 15
            sheet.append((s, -TM_H if k < 15 else TM_H, 0.0, 0.0, 0.0, 0.0, 1.0, 1.0))
        return [boards, faces, edges, text, sheet]

    def sheet_angle(c, s):
        """How far over the sheet is at share s from the spine, 0 lying on the right to 1 on the left."""
        return _travel((c - turn0 - TM_LAG * s) / TM_FLIP, 0.3)

    def frame(T):
        c = w2._cycle(T, start, period)
        c = max(0.0, c)
        sway = 0.04 * sin(TAU * T / 7.0)
        V = _view(TM_VIEW[0] + sway, TM_VIEW[1])
        I = (w2.I3, w2.O3, 1.0)
        lift = _smooth((c - turn0 + 0.05) / 0.3)  # The right page's text goes unread as its sheet lifts off it...
        land = _smooth((c - turn0 - TM_TURN + 0.5) / 0.4)  # ...and the left page's, as the sheet lands.

        def text(rec):
            g = rec[3]
            side, r, x = g[8], g[9], g[10]
            d = (c - side * TM_READ) / TM_READ * total - TM_SOFT / 2 - (starts[r] + x)
            lit = _front(d, TM_SOFT) * (1.0 - (lift if side else land))
            glow = 0.3 + 0.85 * lit + TM_BAND * _band(d, 24.0, 14.0) * (1.0 - lift)
            return (*g[:6], glow)

        def sheet(rec):
            g = rec[3]
            s, y = g[0], g[1]
            f = sheet_angle(c, s)
            x0, z0 = TM_W * max(0.03, s), _tm_rise(s) + 0.8
            th0 = math.atan2(z0, x0)
            th = th0 + (math.pi - 2 * th0) * f
            rho = math.hypot(x0, z0)
            # On the right it is the top page, dim as the page; as it turns it brightens; on the left it fades out,
            # and it goes back to the right dark, while no one can see it.
            gone = _smooth((c - turn0 - TM_TURN + 0.05) / 0.3) if c > turn0 else 1.0 - _smooth(c / 0.5)
            up = sin(math.pi * min(1.0, f * 1.0))
            glow = (0.55 + 0.75 * up) * (1.0 - gone)
            if gone > 0.999:
                return (TM_W * s, y, _tm_rise(s), 0.0, 0.0, 0.0, 0.0)
            return (rho * cos(th), y, rho * sin(th), 0.0, 0.0, 0.0, glow)
        return V, (I, I, I, text, sheet), None
    return _Sketch("Tome", arrive, parts, frame)


# ---------------------------------------------------------------------------
# B: Spectacles. Solid reading glasses; through each lens, lines of a page drift past, swelling at the lens's middle.
# ---------------------------------------------------------------------------

SP_R, SP_TUBE, SP_DX = 17.0, 2.3, 21.0  # A lens rim's radius and tube; each lens's middle, out from the bridge.
SP_ARM = 34.0  # How far back the arms reach.
SP_ROW, SP_NROWS = 7.2, 5  # The page's line spacing; lines in the wrap behind a lens, a little more than it shows.
SP_WRAP = 2 * SP_R + 1.0  # A line's length behind a lens: it wraps where the rim hides it.
SP_V = 11.0  # The page's drift along its lines, px/s: the eye moving along a line.
SP_BEAT, SP_STEP = 1.7, 0.7  # Every beat the page steps up a line, eased over SP_STEP.
SP_MAG = 0.38  # The lens's magnification at its middle, over 1.
SP_VIEW = (0.3, 0.16)


def _torus(n, c, R, r, rng, w):
    """A solid ring round the z axis: its tube's surface, lit by its own normals."""
    out = []
    for s, t in w2._even(n, rng):
        a, b = TAU * s, TAU * t
        k = R + r * cos(b)
        nrm = (cos(b) * cos(a), cos(b) * sin(a), sin(b))
        out.append((c[0] + k * cos(a), c[1] + k * sin(a), c[2] + r * sin(b), *nrm, w, s))
    return out


def _tube(n, path, r, rng, w):
    """A thin round bar along path(s), s from 0 to 1: grains on its surface, lit by their normals."""
    out = []
    for s, t in w2._even(n, rng):
        p, q = path(max(0.0, s - 0.01)), path(min(1.0, s + 0.01))
        d = w2._unit(tuple(b - a for a, b in zip(p, q)))
        e1 = w2._unit((d[1], -d[0], 0.0) if abs(d[2]) < 0.9 else (1.0, 0.0, 0.0))
        e2 = (d[1] * e1[2] - d[2] * e1[1], d[2] * e1[0] - d[0] * e1[2], d[0] * e1[1] - d[1] * e1[0])
        b = TAU * t
        nrm = tuple(cos(b) * u + sin(b) * v for u, v in zip(e1, e2))
        c = path(s)
        out.append((*(c[i] + r * nrm[i] for i in range(3)), *nrm, w, s))
    return out


def _spectacles():
    arrive = (0.0, 0.1)  # The glasses, the text.
    lock = _lock(arrive)
    start = lock - 0.4
    height = SP_ROW * SP_NROWS

    def parts(rng):
        glasses = []
        for side in (-1.0, 1.0):
            glasses += _torus(128, (side * SP_DX, 0.0, 0.0), SP_R, SP_TUBE, rng, 1.0)

            def arm(s, side=side):
                x0 = side * (SP_DX + SP_R + 0.8)
                if s < 0.84:
                    f = s / 0.84
                    return (x0 + side * 2.0 * f, -5.0 + 2.0 * f * f, -SP_ARM * f)
                f = (s - 0.84) / 0.16
                return (x0 + side * 2.0, -3.0 + 9.0 * f, -SP_ARM - 4.0 * f)
            glasses += _tube(34, arm, 1.2, rng, 0.95)

        def bridge(s):
            x = -SP_DX + SP_R - 0.5 + (2 * SP_DX - 2 * SP_R + 1.0) * s
            return (x, -6.0 - 4.0 * sin(math.pi * s), 1.0)
        glasses += _tube(24, bridge, 1.2, rng, 1.0)
        rows = [((side, r), _words(1100 + 10 * side + r, -SP_WRAP / 2, SP_WRAP / 2 - 4.0))
                for side in (0, 1) for r in range(SP_NROWS)]
        text = [(x, 0.0, 0.0, 0.0, 0.0, 0.0, iw.INK, rng.random(), side, r, jit)
                for x, (side, r), jit in _rows(640 - len(glasses), rows, rng, 0.4)]
        return [glasses, text]

    def frame(T):
        t = max(0.0, T - start)
        k, f = divmod(t, SP_BEAT)
        up = SP_ROW * (k + _travel(f / SP_STEP, 0.3))  # The page's lines step up, one a beat.
        drift = SP_V * t
        V = _view(SP_VIEW[0], SP_VIEW[1])
        M = w2._ry(0.2 * sin(TAU * T / 7.0) - 0.04)  # The glasses turn a little, so the arms show their depth.
        held = (M, w2.O3, 1.0)

        def text(rec):
            g = rec[3]
            side, r = g[8], g[9]
            x = (g[0] - drift + SP_WRAP / 2) % SP_WRAP - SP_WRAP / 2
            y = (r * SP_ROW - up + height / 2) % height - height / 2 + g[10]
            q = (x * x + y * y) / (SP_R * SP_R)
            m = 1.0 + SP_MAG * max(0.0, 1.0 - q)  # The lens: the middle swells, the edge stays.
            x, y = x * m, y * m
            rim = math.hypot(x, y)
            seen = _smooth((SP_R - SP_TUBE - 0.6 - rim) / 5.0)  # Only what the glass shows; the rim hides the rest.
            glow = seen * (0.85 + 0.8 * max(0.0, 1.0 - q))
            p = _mv(M, ((2 * side - 1) * SP_DX + x, y, -1.4))
            return (*p, 0.0, 0.0, 0.0, glow)
        return V, (held, text), None
    return _Sketch("Spectacles", arrive, parts, frame)


# ---------------------------------------------------------------------------
# C: Gather. A thick tablet; its words float before it as dust, and the reading light gathers them onto its face.
# ---------------------------------------------------------------------------

GT_HALF = (33.0, 39.0, 4.0)  # The tablet's half width, half height and half thickness.
GT_ROWS = (-24.0, -12.0, 0.0, 12.0, 24.0)
GT_X0, GT_X1, GT_RET = -25.0, 25.0, 10.0
GT_READ, GT_HOLD, GT_LOOSE, GT_REST = 1.9, 0.5, 1.3, 0.2  # Gather and read; hold; loosen, row by row; rest.
GT_SOFT, GT_REACH, GT_BAND = 40.0, 110.0, 0.12  # The soft front; the distance a word's dust gathers over; the band.


def _gather():
    arrive = (0.0, 0.0, 0.1)  # Faces, edges, text.
    lock = _lock(arrive)
    start = lock - 0.3
    period = GT_READ + GT_HOLD + GT_LOOSE + GT_REST
    words = [_words(700 + k, GT_X0, GT_X1 - (16.0 if k == len(GT_ROWS) - 1 else 0.0)) for k in range(len(GT_ROWS))]
    starts, s = [], 0.0
    for k in range(len(GT_ROWS)):
        starts.append(s - GT_X0)
        s += GT_X1 - GT_X0 + GT_RET
    total = s - GT_RET + GT_SOFT
    zf = GT_HALF[2]

    def parts(rng):
        faces, edges = _box_pieces((0.0, 0.0, 0.0), GT_HALF, wf=0.42, we=1.15)
        faces = _mesh(170, faces, [], rng, 0.0)
        edges = _mesh(130, [], edges, rng, 1.0)
        text = []
        for x, r, jit in _rows(340, [(r, words[r]) for r in range(len(GT_ROWS))], rng):
            # Its place in the dust before the face, and its own slow drift.
            dx, dy = max(-12.0, min(12.0, rng.gauss(0, 5.5))), max(-7.0, min(7.0, rng.gauss(0, 3.2)))
            dz = 6.0 + 18.0 * rng.random() ** 1.5
            text.append((x, GT_ROWS[r] + jit, zf + 0.5, 0.0, 0.0, 1.0, iw.INK, rng.random(), r, dx, dy, dz,
                         rng.uniform(0, TAU)))
        return [faces, edges, text]

    def frame(T):
        c = max(0.0, w2._cycle(T, start, period))
        yaw = 0.34 * sin(TAU * (T - start) / 9.0) - 0.12
        V = _view(yaw, 0.12)
        I = (w2.I3, w2.O3, 1.0)
        loosen0 = GT_READ + GT_HOLD

        def text(rec):
            g = rec[3]
            r = g[8]
            d = c / GT_READ * total - GT_SOFT / 2 - (starts[r] + g[0])
            keep = 1.0 - _smooth((c - loosen0 - 0.1 * r) / (GT_LOOSE - 0.5))
            got = _travel((d + GT_SOFT / 2) / GT_REACH, 0.35) * keep
            loose = 1.0 - got
            ph = g[12]
            dx = g[9] + 1.4 * sin(0.9 * T + ph)
            dy = g[10] + 1.1 * sin(0.7 * T + 2.0 * ph)
            dz = g[11] + 2.0 * sin(0.8 * T + ph)
            lit = _front(d, GT_SOFT) * keep
            glow = UNREAD + (READ - UNREAD) * lit + GT_BAND * _band(d, 16.0, 10.0) * keep + 0.22 * loose
            return (g[0] + loose * dx, g[1] + loose * dy, g[2] + loose * dz, 0.0, 0.0, 1.0, glow)
        return V, (I, I, text), None
    return _Sketch("Gather", arrive, parts, frame)


# ---------------------------------------------------------------------------
# The registry, in devs_pack's contract, through icons_wow2's machinery, as icons_read.
# ---------------------------------------------------------------------------

SKETCHES = {"read7_a": _tome, "read7_b": _spectacles, "read7_c": _gather}
SPANS = {"read7_a": 5.5, "read7_b": 10.2, "read7_c": 3.9}  # A whole cycle of each.


def _fit(name):
    """icons_read's fit: the box every lit grain covers over a whole cycle, every 0.1 s, fitted to the form box."""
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


# The overlay's springs (Scene._move: omega 7.5 to 10 rad/s, damping 1.1 omega) part two grains of one shape by about
# 0.037 v + 0.0016 a px, for a target moving at v px/s with acceleration a px/s^2 (round six's measure). Under 4 px a
# shape holds. Gather's loose dust is free dust, so only its gathered words count. Glow is not smoothed, so no lit
# grain's glow may step by more than 0.2 in a 60th of a second: a soft reading front rises over a fifth of a second
# or more, which reads as a sweep, never a pop (round six allowed 0.3 for soft, wide fronts).
PART, MAX_DB = 4.0, 0.2


def _motion(name, pts, t0, t1, fps=60):
    """The most a lit grain's spring parts from its shape, in px, and its largest glow step, each with its time."""
    import types
    scene, prev, prev_v, part, step = types.SimpleNamespace(form_at=0.0), None, None, (0.0, 0.0), (0.0, 0.0)
    for f in range(int(t0 * fps), int(t1 * fps)):
        t = f / fps
        tx, ty, tb, _ = dp.eval_targets(name, pts, scene, t)
        if prev is not None:
            px, py, pb = prev
            vel = [((x - x0) * fps, (y - y0) * fps) for x, y, x0, y0 in zip(tx, ty, px, py)]
            for i, (b, b0) in enumerate(zip(tb, pb)):
                if b > 0.05 or b0 > 0.05:
                    step = max(step, (abs(b - b0), t))
                    if prev_v is not None and (name != "read7_c" or b > 0.7):
                        a = math.hypot(vel[i][0] - prev_v[i][0], vel[i][1] - prev_v[i][1]) * fps
                        part = max(part, (0.037 * math.hypot(*vel[i]) + 0.0016 * a, t))
            prev_v = vel
        prev = (tx, ty, tb)
    return part, step


if __name__ == "__main__":
    # Every sketch has the Devs grain count and a manifest entry, finite targets, no grain past the bright cap, stays
    # in the Devs form box, holds its shape on the springs and never pops its glow, over two whole cycles from the
    # moment it lands. Run it capped: scripts/capped /usr/bin/python desktop/icons_read7.py
    import types

    from desk import refuse_real_state
    refuse_real_state()
    trouble = []
    for name, build in BUILDERS.items():
        pts = build(640, random.Random(sum(map(ord, name))))
        assert len(pts) == 640 and None not in pts, name
        assert name in dp.FORMS_META, f"{name} has no manifest entry"
        scene, top, box = types.SimpleNamespace(form_at=0.0), 0.0, [0.0, 0.0, 0.0, 0.0]
        for frame in range(0, 2 * int(30 * SPANS[name]) + 90, 2):
            tx, ty, tb, tz = dp.eval_targets(name, pts, scene, frame / 30.0)
            assert all(map(math.isfinite, tx + ty + tb + tz)), (name, frame)
            top = max(top, max(tb))
            if frame / 30.0 > 2.2:
                lit = [(x, y) for x, y, b in zip(tx, ty, tb) if b > 0.05]
                box = [min(box[0], *(x for x, _ in lit)), max(box[1], *(x for x, _ in lit)),
                       min(box[2], *(y for _, y in lit)), max(box[3], *(y for _, y in lit))]
        t0 = _lock(w2.SKETCHES[name].arrive) + 0.05
        (part, tp), (db, tdb) = _motion(name, pts, t0, t0 + 2 * SPANS[name])
        print(f"{name} {w2.SKETCHES[name].label:10s} x {box[0]:6.1f} .. {box[1]:5.1f}  y {box[2]:6.1f} .. {box[3]:5.1f}"
              f"  brightest {top:4.2f}  parting {part:4.2f} px at {tp:5.2f} s  glow step {db:4.3f} at {tdb:5.2f} s")
        if not (-72 < box[0] and box[1] < 72 and -66 < box[2] and box[3] < 64) or top > 2.0 or part > PART \
                or db > MAX_DB:
            trouble.append(name)
    assert not trouble, f"outside the box, too bright, torn by the springs or popping: {trouble}"
    print("ok")
