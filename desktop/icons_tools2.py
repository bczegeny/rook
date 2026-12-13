"""Devs icons for the console, messages and memory.

Each concept moves by its own idea, in Devs dust: grains that flow, gather, part, stream and settle. No form has a
glowing bead or a roving point. The overlay's own spring morph carries the grains in from the resting loop and back.

devs_pack registers BUILDERS and EVAL in one line at its end, so overlay treats a candidate like any other Devs form.
Import this module only through devs_pack. A record starts (x, y, z, kind): the grain's place at arrival, which the
sort by angle uses, and its part. The numbers after those are the part's own. Every form has 640 grains and stays in
the Devs form box, about 120 px wide and 100 px high. Every loop closes with no seam.
"""

from __future__ import annotations

import math

import devs_pack as dp

TAU = 2.0 * math.pi
sin, cos = math.sin, math.cos
_smooth = dp._smooth


# Each form's scale, so it stands about 105 px high or 120 px wide on screen, as the rook and Today's icons do.
FIT = {"prompt2_c": 1.1, "message2_c": 1.05, "book2_a": 1.0, "book2_b": 1.05}


def _age(scene, now):
    return max(0.0, now - scene.form_at)


class _Pose:
    """Projects a form's grains for one frame: the view's yaw and pitch, perspective, and depth shade. A gated grain
    lights only near its place, so a grain that flies back dark to the start of its stream never shows on the way.
    The gate waits until the morph from the loop has landed. FIT scales each form to the rook's size."""

    def __init__(self, name, scene, now, yaw, pitch, span=44.0, persp=320.0):
        self.v = (cos(yaw), sin(yaw), cos(pitch), sin(pitch))
        self.persp, self.k = persp, FIT.get(name, 1.0)
        self.span = span * self.k
        formed = now - getattr(scene, "form_at", 0.0) > 1.4
        self.xs, self.ys = (getattr(scene, "x", None), getattr(scene, "y", None)) if formed else (None, None)
        self.tx, self.ty, self.tb, self.tz = [], [], [], []

    def put(self, x, y, z, b, gate=False, back=1.0):
        """back: the share of brightness a grain keeps on the far side of the form."""
        # dp._rot_yx and dp._depth_shade inline, in their own order of operations, so every target is the same.
        k = self.k
        cy, sy, cp, sp = self.v
        x, y, z = x * k, y * k, z * k
        x1 = x * cy + z * sy
        z1 = z * cy - x * sy
        y2 = y * cp - z1 * sp
        z2 = y * sp + z1 * cp
        p = 1.0 / (1.0 - z2 / self.persp)
        zn = z2 / self.span
        zn = -1.0 if zn < -1.0 else zn if zn < 1.0 else 1.0
        bd = 0.30 + 1.08 * ((0.5 + 0.5 * zn) ** 1.25)
        gx, gy = x1 * p, y2 * p
        if back < 1.0:
            b *= back + (1.0 - back) * _smooth(0.5 + z2 / (12.0 * k))
        if gate and self.xs is not None and self.ys is not None:
            i = len(self.tx)
            if i < len(self.xs):
                b *= max(0.0, 1.0 - max(0.0, abs(self.xs[i] - gx) + abs(self.ys[i] - gy) - 6.0) / 6.0)
        self.tx.append(gx)
        self.ty.append(gy)
        self.tb.append(bd * max(0.0, b))
        self.tz.append(zn)

    def out(self):
        return self.tx, self.ty, self.tb, self.tz


def _turn(x, y, z, yaw=0.0, pitch=0.0):
    """A point turned by its own yaw, then pitch: a part that turns apart from the view."""
    cy, sy = cos(yaw), sin(yaw)
    x, z = x * cy + z * sy, z * cy - x * sy
    cp, sp = cos(pitch), sin(pitch)
    return x, y * cp - z * sp, y * sp + z * cp


# ---------------------------------------------------------------------------
# Shapes
# ---------------------------------------------------------------------------

def _lengths(path):
    return [math.dist(p, q) for p, q in zip(path, path[1:])]


def _along(path, s, seg=None):
    """The point a share s of the way along a polyline, and the unit direction there."""
    seg = seg or _lengths(path)
    left = min(1.0, max(0.0, s)) * sum(seg)
    for i, length in enumerate(seg):
        if left <= length or i == len(seg) - 1:
            f = left / length if length else 0.0
            p, q = path[i], path[i + 1]
            return tuple(a + (b - a) * f for a, b in zip(p, q)), tuple((b - a) / (length or 1.0) for a, b in zip(p, q))
        left -= length


def _inside(poly, x, y):
    hit = False
    for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            hit = not hit
    return hit


def _fill(test, box, n, rng):
    """n points spread evenly over a 2D region: a jittered grid inside test(x, y), thinned at random to n."""
    x0, y0, x1, y1 = box
    step = math.sqrt((x1 - x0) * (y1 - y0) / (n * 1.6))
    while True:
        out = []
        y = y0 + step / 2
        while y < y1:
            x = x0 + step / 2
            while x < x1:
                px, py = x + rng.uniform(-0.35, 0.35) * step, y + rng.uniform(-0.35, 0.35) * step
                if test(px, py):
                    out.append((px, py))
                x += step
            y += step
        if len(out) >= n:
            rng.shuffle(out)
            return out[:n]
        step *= 0.85


def _rrect(cx, cy, w, h, r, steps=6):
    """A rounded rectangle's outline, clockwise from the top edge's right end (no repeated first point)."""
    out = []
    for qx, qy, a0 in ((w / 2 - r, -h / 2 + r, -math.pi / 2), (w / 2 - r, h / 2 - r, 0.0),
                       (-w / 2 + r, h / 2 - r, math.pi / 2), (-w / 2 + r, -h / 2 + r, math.pi)):
        for k in range(steps + 1):
            a = a0 + (math.pi / 2) * k / steps
            out.append((cx + qx + r * cos(a), cy + qy + r * sin(a)))
    return out


def _bubble(cx, cy, w, h, r, tail):
    """A speech bubble's outline: a rounded rectangle with a tail on its bottom edge. tail is the tail base's right
    and left x, and its tip."""
    rect = _rrect(cx, cy, w, h, r)
    cut = 2 * 7  # After the bottom-right corner: the bottom edge runs right to left from here.
    xr, xl, tip = tail
    return rect[:cut] + [(cx + xr, cy + h / 2), tip, (cx + xl, cy + h / 2)] + rect[cut:]


def _slab(pts, outline, depth, n, rng, kind, face=0.55, extra=()):
    """A solid flat shape with thickness: grains over its front face, round its side wall, and a few on its back.
    outline is a closed 2D polygon; the face is at z = depth / 2."""
    xs, ys = [p[0] for p in outline], [p[1] for p in outline]
    n_face = round(n * face)
    n_wall = round(n * (1.0 - face) * 0.8)
    for x, y in _fill(lambda x, y: _inside(outline, x, y), (min(xs), min(ys), max(xs), max(ys)), n_face, rng) \
            if n_face else ():
        pts.append((x, y, depth / 2, kind, 1.0, *extra))
    loop = outline + outline[:1]
    seg = _lengths(loop)
    for k in range(n_wall):
        (x, y), _ = _along(loop, (k + rng.random()) / n_wall, seg)
        pts.append((x, y, rng.uniform(-depth / 2, depth / 2), kind, 0.8, *extra))
    for k in range(n - n_face - n_wall):
        (x, y), _ = _along(loop, (k + rng.random()) / (n - n_face - n_wall), seg)
        pts.append((x, y, -depth / 2, kind, 0.6, *extra))


def _cube(pts, half, n, rng, kind):
    """A solid cube of side 2 * half at the origin: its twelve edges dense, its six faces lightly dusted."""
    corners = [(sx, sy, sz) for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)]
    edges = [(a, b) for a in range(8) for b in range(a + 1, 8) if sum(u != v for u, v in zip(corners[a], corners[b])) == 1]
    n_edge = round(n * 0.66)
    for k in range(n_edge):
        e, f = divmod((k + rng.random()) / n_edge * 12.0, 1.0)
        a, b = corners[edges[int(e)][0]], corners[edges[int(e)][1]]
        pts.append((*(half * (p + (q - p) * f) + rng.gauss(0, 0.3) for p, q in zip(a, b)), kind, 1.05))
    for k in range(n - n_edge):
        axis, side = k % 3, (1 if k % 6 < 3 else -1)
        u, v = rng.uniform(-0.85, 0.85), rng.uniform(-0.85, 0.85)
        p = [u, v]
        p.insert(axis, side)
        pts.append((*(half * c for c in p), kind, 0.42))


def _words(rng, length, n):
    """n material places over [0, length): words of dust with gaps, as Rook's lines of text read."""
    return dp._read_words(rng, 0.0, length, n)


# ---------------------------------------------------------------------------
# prompt: running a command (Bash)
# ---------------------------------------------------------------------------

# C: Console. A solid screen, leaning back, with the prompt on its bottom line. Its output streams steadily up the
# face, and each line that reaches the top lifts off the screen as loose dust.
CONSOLE_W, CONSOLE_H, CONSOLE_R, CONSOLE_DEEP, CONSOLE_LEAN = 104.0, 82.0, 9.0, 10.0, 0.3
CONSOLE_ROWS, CONSOLE_GAP, CONSOLE_SPEED = 5, 12.5, 5.0
CONSOLE_FROM, CONSOLE_TOP = 14.0, -28.0  # Where output fades in above the prompt line, and where it lifts off.
CONSOLE_PROMPT = ((-44.0, 22.0), (-36.0, 28.0), (-44.0, 34.0))


def build_prompt2_c(grains, rng):
    pts = []
    _slab(pts, _rrect(0.0, 0.0, CONSOLE_W, CONSOLE_H, CONSOLE_R), CONSOLE_DEEP, 200, rng, "screen", face=0.18)
    seg = _lengths(CONSOLE_PROMPT)
    for k in range(34):
        (x, y), _ = _along(CONSOLE_PROMPT, (k + rng.random()) / 34, seg)
        pts.append((x, y + rng.gauss(0, 0.6), CONSOLE_DEEP / 2 + 0.5, "prompt", 1.3))
    for x in _words(rng, 34.0, 46):
        pts.append((-30.0 + x, 28.0 + rng.gauss(0, 0.6), CONSOLE_DEEP / 2 + 0.5, "prompt", 1.2))
    left = grains - len(pts)
    for j in range(CONSOLE_ROWS):
        n = left // CONSOLE_ROWS + (1 if j < left % CONSOLE_ROWS else 0)
        length = (82.0, 60.0, 74.0, 50.0, 86.0)[j]
        for x in _words(rng, length, n):
            pts.append((-44.0 + x, CONSOLE_FROM - CONSOLE_GAP * j, CONSOLE_DEEP / 2 + 0.5, "row", j, x,
                        rng.gauss(0, 3.0), rng.gauss(0, 0.6), rng.random()))
    return dp._by_angle(pts)


def eval_prompt2_c(name, points, scene, now):
    d = _age(scene, now)
    pose = _Pose(name, scene, now, -0.36 + 0.14 * sin(TAU * d / 8.0), -0.16, span=40.0)
    run = CONSOLE_GAP * CONSOLE_ROWS
    ct, st = cos(CONSOLE_LEAN), sin(CONSOLE_LEAN)
    rows = []
    for j in range(CONSOLE_ROWS):
        y = CONSOLE_FROM - (CONSOLE_GAP * j + CONSOLE_SPEED * d) % run
        lift = _smooth((CONSOLE_TOP - y) / 16.0)
        b = 1.15 * _smooth((CONSOLE_FROM - y - 4.0) / 6.0) * (1.0 - lift) ** 2
        rows.append((y, lift, b))
    for rec in points:
        kind = rec[3]
        if kind != "row":
            look = rec[4] * (0.35 if kind == "screen" and rec[4] > 0.9 else 1.0)
            pose.put(*dp._rot_yx(rec[0], rec[1], rec[2], 1.0, 0.0, ct, st), look)
            continue
        j, x, spread, h, lag = rec[4:]
        y, lift, b = rows[j]
        gx, gy = -44.0 + x + spread * lift, y + h - 4.0 * lift * (1.0 + lag)
        pose.put(*dp._rot_yx(gx, gy, CONSOLE_DEEP / 2 + 0.5 + 14.0 * lift, 1.0, 0.0, ct, st), b, gate=True)
    return pose.out()


# ---------------------------------------------------------------------------
# globe: searching and fetching the web
# ---------------------------------------------------------------------------

def _sphere(lon, lat, r):
    return r * cos(lat) * cos(lon), -r * sin(lat), r * cos(lat) * sin(lon)


def _fib(n):
    """n even places on a sphere, as (lon, lat)."""
    out = []
    for k in range(n):
        y = 1.0 - 2.0 * (k + 0.5) / n
        out.append(((2.39996 * k) % TAU, math.asin(y)))
    return out


# ---------------------------------------------------------------------------
# message: reading or sending a coding thread's messages
# ---------------------------------------------------------------------------

# C: Thread. A conversation: small solid bubbles one above another, from either side in turn. The thread drifts
# slowly up: the newest gathers out of dust at the foot, and the oldest lifts away as loose dust at the top.
THREAD_SLOTS, THREAD_P, THREAD_GAP = 4, 2.6, 28.0  # Bubbles; seconds for one to rise one place; the place's height.
THREAD_FOOT, THREAD_FORM = 42.0, 0.6  # The foot's height, and the share of a place spent gathering or lifting away.


def build_message2_c(grains, rng):
    pts = []
    per = grains // THREAD_SLOTS
    for slot in range(THREAD_SLOTS):
        side = 1 if slot % 2 else -1  # Right or left: the tail on the outer side.
        outline = [(-side * x, y) for x, y in _bubble(0.0, 0.0, 60.0, 22.0, 10.0, (-8.0, -18.0, (-27.0, 19.0)))]
        part = []
        n_text = 48 if slot < THREAD_SLOTS - 1 else grains - len(pts) - (per - 48)
        _slab(part, outline, 6.0, per - 48, rng, "bubble", face=0.15)
        for x in _words(rng, 38.0, n_text):
            part.append((-20.0 + x, rng.gauss(0, 0.6), 3.6, "text", 1.2))
        cx, cy = 12.0 * side, THREAD_FOOT - THREAD_GAP * min(3.0, slot + 0.5)
        pts += [(x + cx, y + cy, z, kind, look, slot, x, y, z, rng.gauss(0, 3.5), rng.gauss(0, 3.0), rng.random())
                for x, y, z, kind, look in part]
    return dp._by_angle(pts)


def eval_message2_c(name, points, scene, now):
    d = _age(scene, now)
    pose = _Pose(name, scene, now, -0.3 + 0.14 * sin(TAU * d / 8.0), -0.1, span=36.0)
    top = THREAD_SLOTS - 1
    for rec in points:
        look, slot, x, y, z, sx, sy, lag = rec[4:]
        cx = 12.0 * (1 if slot % 2 else -1)
        look *= 0.3 if rec[3] == "bubble" and look > 0.9 else 1.0  # The face: faint, so the text reads on it.
        A = (d / THREAD_P + slot + 0.5) % THREAD_SLOTS  # Its place: 0 at the foot, 3 at the top, then dark.
        if A >= top:  # Gone: back to the foot unseen.
            pose.put(cx + x + sx, THREAD_FOOT + y + sy, z, 0.0, gate=True)
            continue
        loose = 1.0 - _smooth((A - 0.15 * lag) / THREAD_FORM) + _smooth((A - top + THREAD_FORM + 0.15 * lag) / THREAD_FORM)
        b = (1.15 - 0.4 * A / top) * (1.0 - min(1.0, loose))
        pose.put(cx + x + sx * loose, THREAD_FOOT - THREAD_GAP * A + y + sy * loose - 4.0 * max(0.0, A - 2.0) * loose,
                 z - 6.0 * A, look * b)
    return pose.out()


# ---------------------------------------------------------------------------
# book: memory (recall, note, forget)
# ---------------------------------------------------------------------------

BOOK_W, BOOK_H, BOOK_LIFT = 48.0, 31.0, 7.0  # A page's width out from the spine, half its height, its curl.


def _page_z(x):
    return BOOK_LIFT * sin(min(1.0, abs(x) / 18.0) * math.pi / 2)


def _open_book(pts, rng, rows, per_row, n_edge, n_cover):
    """An open book lying on its back: the two pages' lines of words, the page block's edges, and the cover."""
    for side in (-1, 1):
        for row, y in enumerate(rows):
            end = BOOK_W - 4.0 if (row + (side > 0)) % 4 else BOOK_W - 20.0
            for x in _words(rng, end - 7.0, per_row):
                gx = side * (7.0 + x)
                pts.append((gx, y + rng.gauss(0, 0.45), _page_z(gx) + 0.3, "text", 1.15, side, row, x / (end - 7.0)))
    for k in range(n_edge):  # The page block's fore-edges and foot: walls down to the cover.
        if k % 3 < 2:
            side = 1 if k % 3 else -1
            pts.append((side * BOOK_W, rng.uniform(-BOOK_H, BOOK_H), rng.uniform(-4.0, BOOK_LIFT), "edge", 0.8,
                        side, 0, 0.0))
        else:
            x = rng.uniform(-BOOK_W, BOOK_W)
            pts.append((x, BOOK_H, rng.uniform(-4.0, _page_z(x)), "edge", 0.8, 0, 0, 0.0))
    rim = _rrect(0.0, 0.0, 2 * BOOK_W + 9.0, 2 * BOOK_H + 8.0, 3.0)
    rim += rim[:1]
    seg = _lengths(rim)
    for k in range(n_cover):
        (x, y), _ = _along(rim, (k + rng.random()) / n_cover, seg)
        pts.append((x, y, -5.0, "cover", 0.85, 0, 0, 0.0))


# A: Riffle. An open book; its pages riffle over from right to left, three sheets of written dust one after another,
# each curling as it turns and settling flat on the left page. Then the book rests a beat and riffles again.
RIFFLE_P, RIFFLE_SHEETS, RIFFLE_GAP, RIFFLE_TURN = 3.6, 3, 0.42, 1.1
RIFFLE_ROWS = (-24.0, -14.5, -5.0, 4.5, 14.0, 23.5)


def build_book2_a(grains, rng):
    pts = []
    _open_book(pts, rng, RIFFLE_ROWS, 22, 96, 78)
    left = grains - len(pts)
    per = left // RIFFLE_SHEETS
    for k in range(RIFFLE_SHEETS):
        n = per if k < RIFFLE_SHEETS - 1 else grains - len(pts)
        for i in range(n):
            if i < 14:  # The sheet's fore-edge, so it reads as a sheet as it turns.
                r, y = BOOK_W - 1.0, -BOOK_H + 2 * BOOK_H * (i + 0.5) / 14
            else:
                row = (i - 14) % 4
                r = 8.0 + 36.0 * ((i - 14) // 4 + rng.random()) / ((n - 14) / 4)
                y = (-21.0, -7.0, 7.0, 21.0)[row] + rng.gauss(0, 0.45)
            pts.append((r, y, _page_z(r) + 0.6, "sheet", k, r, y, 0.0))
    return dp._by_angle(pts)


def eval_book2_a(name, points, scene, now):
    d = _age(scene, now)
    ph = (d - 0.7) % RIFFLE_P
    pose = _Pose(name, scene, now, -0.3 + 0.12 * sin(TAU * d / 8.0), 0.85, span=40.0)
    turns = [_smooth((ph - k * RIFFLE_GAP) / RIFFLE_TURN) for k in range(RIFFLE_SHEETS)]
    for rec in points:
        kind = rec[3]
        if kind != "sheet":
            pose.put(rec[0], rec[1], rec[2], rec[4])
            continue
        k, r, y = rec[4], rec[5], rec[6]
        th = math.pi * turns[k]
        if th <= 0.0 or th >= math.pi:  # Resting on a page, dark: the page's own lines show there.
            pose.put(r * (1 if th <= 0.0 else -1), y, _page_z(r) + 0.6, 0.0, gate=True)
            continue
        a = th - 0.55 * sin(th) * (r / BOOK_W) ** 1.5  # The outer part lags: the sheet curls as it turns.
        lift = _page_z(r) * abs(cos(a))
        b = 1.15 * _smooth(th / 0.35) * _smooth((math.pi - th) / 0.35)
        pose.put(r * cos(a), y, lift + 0.6 + r * sin(a), b)
    return pose.out()


# B: Lifting. An open book whose lines of words lift off the page as dust, one after another, each peeling up from
# the spine outward and loosening, then settling back into its place: memory being read.
LIFT_P, LIFT_ROWS = 4.2, (-25.0, -16.5, -8.0, 0.5, 9.0, 17.5, 26.0)


def build_book2_b(grains, rng):
    pts = []
    _open_book(pts, rng, LIFT_ROWS, 33, 86, 92)
    pts = [p + (rng.gauss(0, 1.0), rng.gauss(0, 1.0), rng.random()) for p in pts]
    return dp._by_angle(pts[:grains])


def eval_book2_b(name, points, scene, now):
    d = _age(scene, now)
    pose = _Pose(name, scene, now, -0.3 + 0.14 * sin(TAU * d / 9.0), 0.85, span=40.0)
    rows = len(LIFT_ROWS)
    for rec in points:
        x, y, z, kind, look, side, row, f, jx, jy, jr = rec
        if kind != "text":
            pose.put(x, y, z, look)
            continue
        order = (row if side > 0 else rows + row) / (2 * rows)  # Right page top to bottom, then the left.
        t = (d - 0.6 - order * LIFT_P - 0.5 * f) % LIFT_P
        lift = _smooth(t / 0.55) * (1.0 - _smooth((t - 0.75) / 0.9))
        loose = 2.6 * lift
        a = 2.2 * d + jr * TAU
        pose.put(x + jx * loose + 1.2 * lift * cos(a), y + jy * loose - 1.5 * lift + 1.2 * lift * sin(a),
                 z + 16.0 * lift * (0.7 + 0.3 * jr), look * (1.0 + 0.12 * lift))
    return pose.out()


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

NAMES = {"prompt2_c": "Console", "message2_c": "Thread", "book2_a": "Riffle", "book2_b": "Lifting"}
BUILDERS = {name: globals()[f"build_{name}"] for name in NAMES}
EVAL = {name: globals()[f"eval_{name}"] for name in NAMES}


def extend(eval_targets):
    """devs_pack.eval_targets with these forms' own evaluators in front of it."""
    def with_tools(name, points, scene, now):
        own = EVAL.get(name)
        return own(name, points, scene, now) if own else eval_targets(name, points, scene, now)
    return with_tools


if __name__ == "__main__":
    # Each concept has the Devs grain count and a manifest entry, and stays inside the Devs form box over 12 s.
    # Run it as scripts/capped /usr/bin/python desktop/icons_tools2.py
    import random
    import types

    import icons_tools2 as tools  # The registered module, as devs_pack loaded it.

    trouble = []
    for name in tools.BUILDERS:
        pts = tools.BUILDERS[name](640, random.Random(sum(map(ord, name))))
        assert len(pts) == 640, (name, len(pts))
        assert name in dp.FORMS_META, f"{name} has no manifest entry"
        box = [0.0, 0.0, 0.0, 0.0]
        for k in range(360):
            tx, ty, tb, _ = dp.eval_targets(name, pts, types.SimpleNamespace(form_at=0.0), k / 30.0)
            assert len(tx) == 640, (name, len(tx))
            lit = [(x, y) for x, y, b in zip(tx, ty, tb) if b > 0.05]
            box = [min(box[0], *(x for x, _ in lit)), max(box[1], *(x for x, _ in lit)),
                   min(box[2], *(y for _, y in lit)), max(box[3], *(y for _, y in lit))]
        print(f"{name:12s} x {box[0]:6.1f} .. {box[1]:5.1f}   y {box[2]:6.1f} .. {box[3]:5.1f}")
        if not (-72 < box[0] and box[1] < 72 and -66 < box[2] and box[3] < 64):
            trouble.append(name)
    assert not trouble, f"outside the form box: {trouble}"
    print("ok")
