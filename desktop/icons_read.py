"""Reading and prism icons: three Devs concepts for reading a file (Read), read3_a to read3_c, and a refined prism
for searching files (Grep, Glob and find), prism2. Today's forms are devs_pack's scan and prism, and ACTIVITY_FORMS
still maps the tools to them, so none of these shows live.

- read3_a, Lean in: a page lies tipped back, as on a desk. It lifts toward the viewer, as a reader brings a page
  close, and its lines light word by word in reading order. Then it is put down, and the read lines fade.
- read3_b, Scroll: a rolled scroll. The bottom roller drops and unrolls the sheet, and its lines light word by word.
  Then the roller winds the sheet back up, the lines going round it, and the scroll rests rolled.
- read3_c, Glasses: a pair of folded reading glasses. The arms swing open, and in the lenses the lines of a page light
  word by word. Then the arms fold shut again.
- prism2: the prism's bipyramid as a solid cut crystal. Its faces are lit by the key light and dim as they turn away.
  Its edges stop short of the corners, so no corner gathers a knot. As it turns, each facet flashes when it meets
  the light, as a cut stone does.

They are icons_wow2 sketches: gold dust on lit 3D solids, the send morph in from the resting loop, and motion that
comes from the object itself. No sketch has a glowing bead, a roving point or anything under it. Import this module
only through devs_pack, which registers it in one line.
"""

from __future__ import annotations

import math
import random

import devs_pack as dp
import icons_wow2 as w2
import icons_writing as iw
from icons_wow2 import (I3, O3, PERSP, TAU, LIGHT, _box, _cycle, _lathe, _lock, _mesh, _mm, _mv, _pose, _rx, _ry,
                        _rz, _Sketch, _tri, _unit, _view, _xf)

sin, cos, exp = math.sin, math.cos, math.exp
_smooth, _ease_back = dp._smooth, dp._ease_back
UNREAD, READ, PEAK = 0.22, 1.0, 1.55  # A text grain's glow before it is read, after, and as it is read.
WORD_IN, WORD_GLOW = 0.12, 0.32  # A word lights over this many seconds, and its glow settles over this many.


# ---------------------------------------------------------------------------
# Shared parts: reading order, and a grain moved by a rigid pose.
# ---------------------------------------------------------------------------

def _reading(rows, x0, speed, ret):
    """When each word starts to light, reading rows ((y, words), ...) from x0 at speed, with ret seconds from one
    line's end to the next line: ({(row, word): start}, the end of the last word)."""
    when, t = {}, 0.0
    for r, (_, words) in enumerate(rows):
        for k, (a, _) in enumerate(words):
            when[r, k] = t + (a - x0) / speed
        t += (words[-1][1] - x0) / speed + ret
    return when, t - ret


def _glow(g, when, c, fade=1.0):
    """A text grain's glow and its lift toward the viewer, c seconds into the reading. The word lights left to right
    over WORD_IN, flares, and settles to READ. fade, from 1 to 0, takes read words back to UNREAD."""
    a, b = g[10], g[11]
    u = c - when[g[8], g[9]] - WORD_IN * (g[0] - a) / max(1.0, b - a)
    if u < 0.0:
        return UNREAD, 0.0
    flare = exp(-u / WORD_GLOW) * _smooth(u / 0.06)
    lit = READ + (PEAK - READ) * flare
    return UNREAD + (lit - UNREAD) * fade * _smooth(u / 0.06), 1.4 * flare


def _text(n, rows, rng, thick=1.9):
    """icons_writing's text, each grain also carrying its word's ends."""
    return [(*g, *rows[g[8]][1][g[9]]) for g in iw._text(n, rows, rng, thick)]


def _at(pose, g, dz=0.0, glow=1.0):
    """Grain g moved by a rigid pose, dz toward the viewer in its own frame first."""
    m, t, _ = pose
    p = _mv(m, (g[0], g[1], g[2] + dz))
    return (p[0] + t[0], p[1] + t[1], p[2] + t[2], *_mv(m, g[3:6]), glow)


def _mix(a, b, f):
    return tuple(p + (q - p) * f for p, q in zip(a, b))


# ---------------------------------------------------------------------------
# A: Lean in. A page lifts toward the viewer and is read.
# ---------------------------------------------------------------------------

LEAN_W, LEAN_H, LEAN_EAR = 64.0, 76.0, 14.0  # The page.
LEAN_X0, LEAN_ROWS = -24.0, ((-20.0, 24.0), (-5.0, 24.0), (10.0, 24.0), (25.0, 4.0))  # Lines' left end; y and end.
LEAN_DOWN, LEAN_HELD, LEAN_YAW = 1.05, -0.12, -0.22  # The page's tilt, top away, lying and held; the view's yaw.
LEAN_UP, LEAN_PUT, LEAN_REST, LEAN_V, LEAN_RET = 0.9, 0.9, 0.5, 85.0, 0.2  # Lift; put down; rest; read speed; return.


def _read3_a():
    """Lean in: the page lies tipped back. It lifts and comes toward the viewer with a little overshoot, as a hand
    brings a page close. Its lines light word by word, and it tips back a little as the eye goes down it. Then it
    is put down, and the read lines fade as it goes."""
    arrive = (0.0, 0.1)  # The page, its words.
    lock = _lock(arrive)
    start = lock + 0.35
    rows = [(y, iw._words(41 + r, LEAN_X0, end)) for r, (y, end) in enumerate(LEAN_ROWS)]
    when, done = _reading(rows, LEAN_X0, LEAN_V, LEAN_RET)
    read0 = LEAN_UP + 0.25
    down = read0 + done + 0.45
    period = down + LEAN_PUT + LEAN_REST
    foot = (0.0, LEAN_H / 2, 0.0)  # The page's bottom edge: it lifts about it, as off a desk.

    def page_pose(c):
        if c < 0.0:
            f = 0.0
        elif c < down:
            f = _ease_back(c / LEAN_UP, 1.2)
        else:
            f = 1.0 - _smooth((c - down) / LEAN_PUT)
        r = max(0.0, min(1.0, (c - read0) / done)) if c >= 0.0 else 0.0
        tilt = LEAN_DOWN + (LEAN_HELD + 0.14 * r - LEAN_DOWN) * f
        to = _mix((0.0, 30.0, -30.0), (0.0, 38.0, 18.0), f)
        hand = 0.045 * sin(TAU * c / 4.3) * f  # A held page drifts a little, as in a hand.
        m = _mm(_ry(hand), _rx(tilt))
        z = to[2] + _mv(m, (0.0, -foot[1], 0.0))[2]  # The page's middle, its depth.
        return _pose(m, foot, (-math.tan(LEAN_YAW) * z, to[1], to[2]))  # Kept in the middle of the view.

    def parts(rng):
        return [iw._page(200, LEAN_W, LEAN_H, LEAN_EAR, rng), _text(440, rows, rng)]

    def frame(T):
        c = _cycle(T, start, period)
        pose = page_pose(c)
        fade = 1.0 - _smooth((c - down) / (0.8 * LEAN_PUT)) if c >= 0.0 else 1.0

        def word(rec):
            if c < 0.0:
                return _at(pose, rec[3], 0.0, UNREAD)
            glow, lift = _glow(rec[3], when, c - read0, fade)
            return _at(pose, rec[3], lift, glow)
        return _view(LEAN_YAW + iw._sway(T, 0.04), -0.12), (pose, word), None
    return _Sketch("Lean in", arrive, parts, frame)


# ---------------------------------------------------------------------------
# B: Scroll. A scroll unrolls, is read, and rolls back up.
# ---------------------------------------------------------------------------

SCR_W, SCR_R, SCR_TOP = 62.0, 3.6, -36.0  # The sheet's width, a roller's radius, the top roller's axis.
SCR_OPEN, SCR_SHUT, SCR_TAIL = 70.0, 10.0, 16.0  # The rollers' gap open and shut; sheet left on the roll.
SCR_X0, SCR_ROWS = -24.0, ((13.0, 24.0), (27.0, 24.0), (41.0, 24.0), (55.0, 6.0))  # Lines' left end; s and end.
SCR_DROP, SCR_WIND, SCR_REST, SCR_V, SCR_RET = 0.8, 1.7, 0.5, 85.0, 0.2  # Unroll; roll up; rest; read speed; return.
SCR_ROD = ((1.5, -46.0), (5.6, -45.0), (5.6, -40.5), (2.2, -39.5), (2.2, -36.5), (SCR_R, -35.5), (SCR_R, 35.5),
           (2.2, 36.5), (2.2, 39.5), (5.6, 40.5), (5.6, 45.0), (1.5, 46.0))  # A roller along x, a knob at each end.


def _roller(n, rng):
    """A roller round the x axis at the origin."""
    # Grains on its front and sides only: its back never shows, and a full turn of grains reads as loose dust.
    return _xf(_lathe(n, SCR_ROD, rng, w=1.1, arc=(-0.6, math.pi + 0.6)), _rz(-math.pi / 2))


def _read3_b():
    """Scroll: the bottom roller drops and the sheet unrolls behind it, with a small bounce at the end of the fall.
    Its lines light word by word. Then the roller winds the sheet back up, turning, and the lines go round it, until
    the scroll rests rolled. The sheet hangs from the top roller's front and wraps round the bottom one."""
    arrive = (0.0, 0.0, 0.1, 0.15)  # The rollers, the sheet, its words.
    lock = _lock(arrive)
    start = lock + 0.25
    rows = [(s, iw._words(51 + r, SCR_X0, end)) for r, (s, end) in enumerate(SCR_ROWS)]
    when, done = _reading(rows, SCR_X0, SCR_V, SCR_RET)
    read0 = SCR_DROP + 0.2
    wind = read0 + done + 0.45
    period = wind + SCR_WIND + SCR_REST
    length = SCR_OPEN + SCR_TAIL

    def gap(c):
        """The rollers' gap c seconds into the cycle: it falls as a weight does and bounces once, and winds up."""
        if c < 0.0:
            return SCR_SHUT
        if c < wind:
            u = c / SCR_DROP
            # It falls as a weight does; the sheet pulls taut, and the roller jolts up a little and settles.
            f = u * u if u < 1.0 else 1.0 - 0.05 * sin(math.pi * min(1.0, (u - 1.0) / 0.35))
            return SCR_SHUT + (SCR_OPEN - SCR_SHUT) * f
        return SCR_OPEN + (SCR_SHUT - SCR_OPEN) * _smooth((c - wind) / SCR_WIND)

    def on_sheet(x, s, L, dz=0.0):
        """A point s down the sheet, at x across it: on the flat sheet, or wound round the bottom roller."""
        z0 = SCR_R + 0.4 + dz
        if s <= L:  # The sheet bows a little toward the viewer between the rollers.
            return (x, SCR_TOP + s, z0 + 2.5 * sin(math.pi * s / L), 0.0, 0.0, 1.0), 1.0
        # The sheet last wound on is the roll's outside; each turn in toward its end sits 0.5 deeper. The sheet
        # shows only as it curls under the roller, and the rest waits unseen behind it, so no grain races round.
        turn = TAU * (SCR_R + 0.6)
        a, r = min(math.pi, (s - L) / (SCR_R + 0.6)), SCR_R + 0.4 + 0.5 * (length - s) / turn + dz
        show = 0.5 * _smooth((0.5 * turn - (s - L)) / 3.0)
        return (x, SCR_TOP + L + r * sin(a), r * cos(a), 0.0, sin(a), cos(a)), show

    def parts(rng):
        sheet = [(-SCR_W / 2 + SCR_W * u, length * v, 0.0, 0.0, 0.0, 1.0, 0.3, rng.random())
                 for u, v in w2._even(90, rng)]
        edges = [(side * SCR_W / 2, length * (k + 0.5 + rng.uniform(-0.2, 0.2)) / 14, 0.0, 0.0, 0.0, 1.0, 0.45, 0.0)
                 for side in (-1, 1) for k in range(14)]
        return [_roller(150, rng), _roller(150, rng), sheet + edges, _text(222, rows, rng, 1.8)]

    def frame(T):
        c = _cycle(T, start, period)
        L = gap(c)
        top = _pose(I3, O3, (0.0, SCR_TOP, 0.0))
        bottom = _pose(I3, O3, (0.0, SCR_TOP + L, 0.0))  # Its turn would not show on an even rod.
        fade = 1.0 - _smooth((c - wind - 0.4 * SCR_WIND) / (0.6 * SCR_WIND)) if c >= 0.0 else 1.0

        def sheet(rec):
            g = rec[3]
            p, w = on_sheet(g[0], g[1], L)
            return (*p, w)

        def word(rec):
            g = rec[3]
            glow, lift = (UNREAD, 0.0) if c < 0.0 else _glow(g, when, c - read0, fade)
            p, w = on_sheet(g[0], g[1], L, 0.3 + 0.5 * lift)
            return (*p, glow * (w if w == 1.0 else 0.3 * w))  # A wound line is dim: the roll's light is its own.
        return _view(-0.3 + iw._sway(T, 0.05), -0.16), (top, bottom, sheet, word), None
    return _Sketch("Scroll", arrive, parts, frame)


# ---------------------------------------------------------------------------
# C: Glasses. Reading glasses unfold, and a page's lines light in their lenses.
# ---------------------------------------------------------------------------

GL_HW, GL_HH, GL_CR, GL_CX = 15.0, 11.5, 8.5, 19.0  # A lens's half width and height, its corner, its centre's x.
GL_RIM, GL_ARM = 2.6, 40.0  # The rim's width; an arm's length.
GL_X0, GL_ROWS = -GL_CX - GL_HW + 4.0, (-4.6, 4.6)  # The lines' left end, and each line's y, on through both lenses.
GL_OPEN, GL_SHUT, GL_REST, GL_V, GL_RET = 0.8, 0.8, 0.5, 70.0, 0.25  # Unfold; fold; rest; read speed; return.


def _round_rect(t, hw, hh, cr):
    """The point a share t round a rounded rectangle, and its outward normal in the plane."""
    sx, sy = hw - cr, hh - cr
    perim = 4 * sx + 4 * sy + TAU * cr
    d = t * perim
    for (ax, ay), (bx, by), (nx, ny), (cx, cy) in (
            ((-sx, -hh), (sx, -hh), (0.0, -1.0), (sx, -sy)), ((hw, -sy), (hw, sy), (1.0, 0.0), (sx, sy)),
            ((sx, hh), (-sx, hh), (0.0, 1.0), (-sx, sy)), ((-hw, sy), (-hw, -sy), (-1.0, 0.0), (-sx, -sy))):
        ln = math.hypot(bx - ax, by - ay)
        if d <= ln:
            f = d / ln
            return ax + (bx - ax) * f, ay + (by - ay) * f, nx, ny
        d -= ln
        arc = math.pi / 2 * cr
        if d <= arc:
            a = math.atan2(ny, nx) + d / cr
            return cx + cr * cos(a), cy + cr * sin(a), cos(a), sin(a)
        d -= arc
    return -sx, -hh, 0.0, -1.0


def _lens(n, cx, rng):
    """A lens's rim: a flat front band and its bright outer edge."""
    out, n_edge = [], n // 3
    for k in range(n - n_edge):
        t, v = (k + rng.random()) / (n - n_edge), rng.random()
        x, y, nx, ny = _round_rect(t, GL_HW, GL_HH, GL_CR)
        r = GL_RIM * (v - 0.5)
        out.append((cx + x + nx * r, y + ny * r, 0.0, 0.0, 0.0, 1.0, 0.85, t))
    for k in range(n_edge):
        t = (k + 0.5 + rng.uniform(-0.2, 0.2)) / n_edge
        x, y, nx, ny = _round_rect(t, GL_HW + GL_RIM / 2, GL_HH + GL_RIM / 2, GL_CR + GL_RIM / 2)
        out.append((cx + x, y, -0.6, *_unit((nx, ny, 0.6)), 1.15, t))
    return out


def _read3_c():
    """Glasses: folded reading glasses, their arms across the back of the lenses. The arms swing open on their
    hinges, and in the lenses the two lines of a page light word by word, across one lens and on into the other.
    Then the lines fade and the arms fold shut again."""
    arrive = (0.0, 0.1, 0.1, 0.2)  # The front, the left arm, the right arm, the words.
    lock = _lock(arrive)
    start = lock + 0.3
    rows = [(y, iw._words(61 + r, GL_X0, -GL_CX + GL_HW - 4.0)
             + iw._words(71 + r, GL_CX - GL_HW + 4.0, GL_CX + GL_HW - 4.0)) for r, y in enumerate(GL_ROWS)]
    when, done = _reading(rows, GL_X0, GL_V, GL_RET)
    read0 = GL_OPEN + 0.15
    shut = read0 + done + 0.5
    period = shut + GL_SHUT + GL_REST
    hinge = GL_CX + GL_HW + GL_RIM / 2  # Each hinge's distance from the middle.

    def bridge(n, rng):
        x0, out = GL_CX - GL_HW - GL_RIM / 2, []
        for k in range(n):
            u = (k + 0.5) / n
            x, y = -x0 + 2 * x0 * u, -5.0 - 2.5 * sin(math.pi * u)
            out.append((x, y + rng.gauss(0, 0.3), 0.0, 0.0, -0.5, 0.87, 0.8, u))
        return out

    def arm(n, rng):
        """An arm along -z from its hinge at the origin, ending in a short hook down behind the ear."""
        out = _box(n - 14, (0.0, 0.0, -GL_ARM / 2), (0.9, 1.5, GL_ARM / 2), rng, 0.5)
        for k in range(14):
            u = (k + 0.5) / 14
            out.append((0.0, 7.0 * u * u, -GL_ARM - 5.0 * u, 1.0, 0.0, 0.0, 1.1, u))
        return out

    def parts(rng):
        front = _lens(140, -GL_CX, rng) + _lens(140, GL_CX, rng) + bridge(10, rng)
        return [front, arm(59, rng), arm(59, rng), _text(232, rows, rng, 1.7)]

    def frame(T):
        c = _cycle(T, start, period)
        if c < 0.0:
            f = 0.0
        elif c < shut:
            f = _ease_back(c / GL_OPEN, 1.0)
        else:
            f = 1.0 - _smooth((c - shut) / GL_SHUT)
        fold = (1.0 - f) * (math.pi / 2 - 0.08)  # Folded, an arm lies across the back of its lens.
        left = _pose(_ry(-fold), O3, (-hinge, -GL_HH + 3.0, -1.0))
        right = _pose(_ry(fold), O3, (hinge, -GL_HH + 3.0, -3.5))  # Folded, the right arm lies behind the left.
        fade = 1.0 - _smooth((c - shut) / (0.7 * GL_SHUT)) if c >= 0.0 else 1.0

        def word(rec):
            g = rec[3]
            if c < 0.0:
                return (*g[:6], UNREAD * f)
            glow, lift = _glow(g, when, c - read0, fade)
            return (g[0], g[1], -1.5 + 0.4 * lift, *g[3:6], glow * (0.4 + 0.6 * f))
        return _view(-0.3 + iw._sway(T, 0.06), -0.42), ((I3, O3, 1.0), left, right, word), None
    return _Sketch("Glasses", arrive, parts, frame)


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


# ---------------------------------------------------------------------------
# The registry, in devs_pack's contract, through icons_wow2's machinery (its build, evaluation and fit).
# ---------------------------------------------------------------------------

SKETCHES = {"read3_a": _read3_a, "read3_b": _read3_b, "read3_c": _read3_c, "prism2": _prism2}
SPANS = {"read3_a": 6.5, "read3_b": 7.0, "read3_c": 5.5, "prism2": 13.0}  # A full cycle of each (the prism's sway).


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
    assert not trouble, f"outside the form box or past the bright cap: {trouble}"
    print("ok")
