"""Reading and prism icons: reading a file (Read) and searching files (Grep, Glob and find). The owner picked prism3,
and ACTIVITY_FORMS maps file search to it; a WoW waypoint keeps devs_pack's prism. Read still shows devs_pack's
scan, so the reading forms here wait for the owner's pick.

Round three, at a calmer craft bar (no overshoot, bounce or flash; every place and glow eased and continuous; no
target faster than the overlay's springs carry the dust as one, which the self-check measures):
- read4_a, Light: a page held still but for a faint breath. A soft band of light reads along its lines in order;
  read, the page holds, dims back from the top line down, and the reading begins again.
- read4_b, Stream: a long file on one page. Its lines step up one at a time, and each is read where it comes to
  rest on the reading line. Read lines fade out at the top as fresh ones fade in at the foot.
- read4_c, Gather: the text starts as loose dust about its lines. The reading light gathers it into crisp words;
  read, the words loosen back into dust from the top line down.
- prism3, Built: today's nested prism, line for line, built in order. The inner crystal forms out of the resting
  loop, the cage draws itself round it in mirrored pairs that spiral down with its turn, and the connectors beam in
  from the cage's corners to the core.

Round two:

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
# Round three, after the owner found round two's motion cheesy: no overshoot, bounce or per-word flash. Every place
# and every glow is a smooth function of time, and nothing moves faster than the overlay's springs can carry the dust
# as one (the self-check measures it). The reading light is a soft gradient that travels along the lines in reading
# order, as a band of the text's own grains brightening.
# ---------------------------------------------------------------------------

R4_W, R4_H, R4_EAR = 64.0, 78.0, 14.0  # The page.
R4_ROWS = ((-21.0, -15.0, 24.0), (-6.0, -24.0, 24.0), (9.0, -24.0, 21.0), (24.0, -24.0, 2.0))  # y, start, end.
R4_RETURN = 18.0  # Reading distance from one line's end to the next line's start: the eye's return.
R4_V, R4_SOFT = 34.0, 18.0  # The light's mean speed, and its soft front, both in reading distance.
R4_UNREAD, R4_READ, R4_BAND = 0.26, 0.95, 0.34  # A text grain's glow unread, read, and extra in the band.
R4_BAND_W, R4_BAND_LAG = 11.0, 7.0  # The band's width (a Gaussian's) and how far it trails the front.
R4_WAIT, R4_HOLD, R4_DIM, R4_REST = 0.9, 1.2, 2.0, 0.8  # Before the read; read; the page dims; before the next.
R4_GATHER = 60.0  # Gather: the reading distance over which a word's dust gathers.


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


def _bump(x):
    return exp(-x * x)


class _Reading:
    """One page's reading: the rows, each text grain's reading distance s from the first word, and the reading light's
    front R(c), c seconds into the cycle. It starts R4_SOFT before the first word and ends R4_SOFT past the last."""

    def __init__(self, seed):
        self.rows, self.starts, s = [], [], 0.0
        for r, (y, x0, x1) in enumerate(R4_ROWS):
            self.rows.append((y, iw._words(seed + r, x0, x1)))
            self.starts.append(s - x0)
            s += x1 - x0 + R4_RETURN
        self.total = s - R4_RETURN + 2 * R4_SOFT
        self.read = self.total / R4_V
        self.dim = R4_WAIT + self.read + R4_HOLD  # When the page starts to dim.
        self.period = self.dim + R4_DIM + R4_REST

    def s(self, g):
        return self.starts[g[8]] + g[0]

    def front(self, c):
        return -R4_SOFT + self.total * _travel((c - R4_WAIT) / self.read)

    def light(self, g, c):
        """(how far it is read, 0 to 1; the band's extra glow; how far past it the front is; how much of the reading
        it keeps), the first two eased out again as the page dims, top line first."""
        d = self.front(c) - self.s(g)
        lit = _smooth((d + R4_SOFT / 2) / R4_SOFT)
        band = R4_BAND * _bump((d - R4_BAND_LAG) / R4_BAND_W) * _smooth((d + R4_SOFT) / R4_SOFT)
        keep = 1.0 - _smooth((c - self.dim - 0.35 * g[8]) / (R4_DIM - 1.05))
        return lit * keep, band * keep, d, keep


def _breath(T):
    """The held page's only motion: a slow, faint tilt, as a page in a hand is never quite still."""
    return _pose(_mm(_rx(0.016 * sin(TAU * T / 9.0)), _ry(0.022 * sin(TAU * T / 13.0))))


def _read4(kind):
    """read4_a, Light: a page held still, its lines lit in reading order by a soft travelling band. Read, it holds,
    dims back from the top line down, and the reading begins again.
    read4_c, Gather: the page's text starts as loose dust about its lines. The reading light gathers it into crisp
    words, which brighten as they settle; read, the words loosen back into dust from the top line down."""
    arrive = (0.0, 0.1)  # The page, its text.
    lock = _lock(arrive)
    start = lock + 0.1
    page = _Reading(41)
    gather = kind == "c"

    def parts(rng):
        text = _text(440, page.rows, rng)
        if gather:  # Each grain's place in the dust about its word, and its own slow drift.
            text = [(*g, max(-8.0, min(8.0, rng.gauss(0, 4.0))), max(-5.0, min(5.0, rng.gauss(0, 2.6))),
                     rng.uniform(0, TAU)) for g in text]
        return [iw._page(200, R4_W, R4_H, R4_EAR, rng), text]

    def frame(T):
        c = _cycle(T, start, period=page.period)
        c = c if c >= 0.0 else 0.0
        pose = _breath(T)

        def word(rec):
            g = rec[3]
            lit, band, d, keep = page.light(g, c)
            glow = R4_UNREAD + (R4_READ - R4_UNREAD) * lit + band
            if not gather:
                return _at(pose, g, 0.0, glow)
            # The dust starts to gather as the light's soft front reaches it, and settles into its word slowly, so
            # nothing moves faster than the springs carry the dust as one.
            loose = 1.0 - _smooth((d + R4_SOFT) / R4_GATHER) * keep
            dx = g[12] + 1.3 * sin(0.8 * T + g[14])
            dy = g[13] + 1.0 * sin(0.6 * T + 2.0 * g[14])
            p = (g[0] + loose * dx, g[1] + loose * dy, g[2] + 1.5 * loose * sin(0.7 * T + g[14]), *g[3:])
            return _at(pose, p, 0.0, glow * (1.0 - 0.2 * loose))
        return _view(-0.16, -0.1), (pose, word), None
    return _Sketch({"a": "Light", "c": "Gather"}[kind], arrive, parts, frame)


# read4_b, Stream: a long file read on one page. The lines step up the page one at a time, eased, and each is read
# where it comes to rest on the reading line, by the same soft band as Light. A read line goes on up and fades out
# at the page's top; a fresh one fades in at its foot. Five lines turn round the page, so the loop closes.
ST_ROWS = ((-24.0, 24.0), (-24.0, 19.0), (-24.0, 24.0), (-24.0, 13.0), (-24.0, 22.0))  # Each line's start and end.
ST_STEP, ST_LINE = 15.0, -3.0  # From line to line; the reading line's y.
ST_MOVE, ST_READ, ST_PAUSE = 1.4, 1.9, 0.2  # A step up; one line's read; the pause after it.
ST_EDGE = 36.0  # The lines fade out by this far above and below the page's middle.


def _read4_stream():
    arrive = (0.0, 0.1)  # The page, its text.
    lock = _lock(arrive)
    start = lock + 0.1
    rows = [(0.0, iw._words(71 + r, x0, x1)) for r, (x0, x1) in enumerate(ST_ROWS)]
    step = ST_MOVE + ST_READ + ST_PAUSE
    n = len(rows)
    period = n * step
    lo, hi = 0.0, 1.0
    for _ in range(40):  # How far into a step a line, two above the reading line, passes the page's top edge.
        mid = (lo + hi) / 2
        top = ST_LINE - 2 * ST_STEP - ST_STEP * _travel(mid, 0.3)
        lo, hi = (mid, hi) if top > -ST_EDGE - 2.25 else (lo, mid)
    gone = 3 * step - ST_MOVE + lo * ST_MOVE  # Its read light goes out then, unseen, ready for its next turn.

    def offset(c):
        k, f = divmod(c, step)
        return ST_STEP * (k + _travel(f / ST_MOVE, 0.3))

    def parts(rng):
        return [iw._page(200, R4_W, R4_H, R4_EAR, rng), _text(440, rows, rng)]

    def frame(T):
        # The cycle starts as the first line comes to rest, so the page lands still and reads before it moves.
        c = (max(0.0, _cycle(T, start, period)) + ST_MOVE) % period
        o, pose = offset(c), _breath(T)
        span = 2 * ST_EDGE + 3.0  # Lines wrap round where both fades are dark.

        def word(rec):
            g = rec[3]
            r = g[8]
            y = (r * ST_STEP + ST_LINE + ST_STEP - o + span / 2) % (n * ST_STEP) - span / 2
            window = _smooth((y + ST_EDGE) / 10.0) * _smooth((ST_EDGE - y) / 10.0)
            phase = (c - r * step - ST_MOVE) % period  # Seconds since this line's read began.
            lit = band = 0.0
            if phase < gone:
                x0, x1 = ST_ROWS[r]
                d = -R4_SOFT + (x1 - x0 + 2 * R4_SOFT) * _travel(phase / ST_READ) - (g[0] - x0)
                lit = _smooth((d + R4_SOFT / 2) / R4_SOFT)
                band = R4_BAND * _bump((d - R4_BAND_LAG) / R4_BAND_W) * _smooth((d + R4_SOFT) / R4_SOFT)
            glow = (R4_UNREAD + (R4_READ - R4_UNREAD) * lit + band) * window
            return _at(pose, (g[0], y + g[1], *g[2:]), 0.0, glow)
        return _view(-0.16, -0.1), (pose, word), None
    return _Sketch("Stream", arrive, parts, frame)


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

SKETCHES = {"read3_a": _read3_a, "read3_b": _read3_b, "read3_c": _read3_c, "prism2": _prism2,
            "read4_a": lambda: _read4("a"), "read4_b": _read4_stream, "read4_c": lambda: _read4("c"),
            "prism3": _prism3}
SPANS = {"read3_a": 6.5, "read3_b": 7.0, "read3_c": 5.5, "prism2": 13.0,  # A full cycle of each (the prism's sway).
         "read4_a": 12.0, "read4_b": 17.5, "read4_c": 12.0, "prism3": 14.0}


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
MOTION = ("read4_a", "read4_b", "read4_c", "prism3")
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
