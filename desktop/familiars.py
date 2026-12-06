"""Flights, direction B: Familiars. A concept prototype, not wired into the overlay.

Every live thread is a small living body that Rook breathes out of its own gold dust, and each running subagent is a
smaller one of the same kind that keeps close to it on a hair of dust. There are no faces. A body's character is its
build, its posture and its rhythm:

- Opus, the Bell: a ribbed bell with a doubled rim and four trailing arms. It swims in place: a slow contraction runs
  from its crown to its rim, and its arms sway behind the beat.
- Neon, the Whorl: a chambered shell, a coil of ribs that grows outward to an open mouth. It rocks slowly, and a soft
  light runs from its innermost chamber out to the mouth.
- Sol, the Star: an open ring with five swept, tapering arms. It turns slowly in its own plane, tilts like a head
  that listens, and its arms lift and settle in turn, a slow wave round the star.
- Herdr and Pi, the Pod: a ribbed seed pod with trailing filaments. It rolls about its long axis, swims nose first
  round its orbit, and its filaments wave behind it.

States are motion and brightness only. Working: the body's own motion. Asking: it turns to face the loop, goes
still, gathers its young into a level ring and breathes light down a faint filament to the loop. Finishing: it
unwinds, grain by grain along its own paths, into the loop, and the loop takes one lap of light.

Every grain is drawn by the overlay's own dust shader as an extra 11-float row, the way DispatchState draws its
strands. Rows live in a fixed pool of slots, so a grain keeps its instance number (the shader picks sparkles by it)
for its whole life. A settled body costs one rotation of its own small point set per frame; nothing runs a spring.
"""

from __future__ import annotations

import math
import random

TAU = 2.0 * math.pi
sin, cos, exp, sqrt = math.sin, math.cos, math.exp, math.sqrt
POOL = 1800  # Every flights grain on screen, all threads and subagents together, stays inside these slots.
KEY = (-0.42, -0.62, 0.66)  # The key light of the reading and git icons: upper left, in front. y is down, z to us.
_k = math.hypot(*KEY)
KEY = tuple(c / _k for c in KEY)
PERSP = 0.2  # A body's own perspective, per unit of its radius toward the viewer.
ZERO = (0.0,) * 11
LOOP_PERIOD = 10.5  # overlay.LOOP_PERIOD: the resting loop's grains go round the eight once in this time.

FAMILY_PLAN = {"opus": "bell", "neon": "whorl", "sol": "star", "herdr": "pod", "pi": "pod"}


def smooth(p):
    p = 0.0 if p <= 0.0 else 1.0 if p >= 1.0 else p
    return p * p * (3.0 - 2.0 * p)


def smoother(p):
    """Quintic ease in and out: zero speed and zero acceleration at both ends, so nothing kicks or overshoots."""
    p = 0.0 if p <= 0.0 else 1.0 if p >= 1.0 else p
    return p * p * p * (p * (6.0 * p - 15.0) + 10.0)


def ease_out(p):
    p = 0.0 if p <= 0.0 else 1.0 if p >= 1.0 else p
    return 1.0 - (1.0 - p) ** 3


def _norm(x, y, z):
    d = math.sqrt(x * x + y * y + z * z) or 1.0
    return x / d, y / d, z / d


def _mul(a, b):
    return (a[0] * b[0] + a[1] * b[3] + a[2] * b[6], a[0] * b[1] + a[1] * b[4] + a[2] * b[7],
            a[0] * b[2] + a[1] * b[5] + a[2] * b[8], a[3] * b[0] + a[4] * b[3] + a[5] * b[6],
            a[3] * b[1] + a[4] * b[4] + a[5] * b[7], a[3] * b[2] + a[4] * b[5] + a[5] * b[8],
            a[6] * b[0] + a[7] * b[3] + a[8] * b[6], a[6] * b[1] + a[7] * b[4] + a[8] * b[7],
            a[6] * b[2] + a[7] * b[5] + a[8] * b[8])


def _rx(a):
    c, s = cos(a), sin(a)
    return (1.0, 0.0, 0.0, 0.0, c, -s, 0.0, s, c)


def _ry(a):
    c, s = cos(a), sin(a)
    return (c, 0.0, s, 0.0, 1.0, 0.0, -s, 0.0, c)


def _rz(a):
    c, s = cos(a), sin(a)
    return (c, -s, 0.0, s, c, 0.0, 0.0, 0.0, 1.0)


# ---------------------------------------------------------------------------------------------------------------------
# Body plans. A plan is a set of paths in the body's own space (radius about 1, y down, z toward the viewer). Grains
# are spread evenly by length along the paths, so every grain rides a line and nothing smudges. Each grain keeps
# (x, y, z, nx, ny, nz, glow, j, part, tone, base, order): j picks its row in the body's per-frame motion table (kind
# times LEVELS plus its level along the body), part picks which of the body's two rotations moves it, and order is
# when it leaves as the body unwinds.
# ---------------------------------------------------------------------------------------------------------------------

LEVELS = 12
RIGID, PULSE, SWAY = 0, 1, 2
KINDS = {"bell": (0, 1, 2), "whorl": (0,), "pod": (0, 1, 2), "star": (0, 1, 2, 3, 4, 5, 6, 7)}


class Path:
    __slots__ = ("fn", "glow", "kind", "part", "core", "weight", "closed")

    def __init__(self, fn, glow=lambda u: 1.0, kind=RIGID, part=0, core=True, weight=1.0, closed=False):
        self.fn, self.glow, self.kind, self.part, self.core, self.weight, self.closed = fn, glow, kind, part, core, \
            weight, closed


def _bell_paths():
    rim_a = 1.2
    def r(a):
        return 0.92 * sin(a) / sin(rim_a)
    def y(a):
        return -0.78 + 0.86 * (1.0 - cos(a)) / (1.0 - cos(rim_a))
    paths = []
    for k in range(8):
        psi = TAU * k / 8 + 0.2
        def rib(u, psi=psi):
            a = 0.36 + u * (rim_a - 0.36)
            n = _norm(sin(a) * cos(psi), -cos(a), sin(a) * sin(psi))
            return (r(a) * cos(psi), y(a), r(a) * sin(psi)) + n + (u,)
        paths.append(Path(rib, lambda u: 0.5 + 0.5 * smooth(u / 0.3), PULSE, core=k % 2 == 0))
    def rim(u, inner=1.0, dy=0.0):
        psi = TAU * u
        n = _norm(0.8 * cos(psi), 0.35, 0.8 * sin(psi))
        return (inner * r(rim_a) * cos(psi), y(rim_a) + dy, inner * r(rim_a) * sin(psi)) + n + (1.0,)
    paths.append(Path(rim, lambda u: 1.0, PULSE, weight=1.3, closed=True))
    paths.append(Path(lambda u: rim(u, 0.78, 0.1), lambda u: 0.55, PULSE, core=False, weight=0.8, closed=True))
    for k in range(4):
        psi = TAU * (k + 0.5) / 4 + 0.2
        def arm(u, psi=psi):
            rr = 0.66 * r(rim_a) * (1.0 - 0.55 * u) + 0.1 * sin(math.pi * u)
            a = psi + 0.9 * u  # A slow twist down the arm, so the arms read in depth.
            return (rr * cos(a), y(rim_a) + 0.08 + 1.25 * u, rr * sin(a), 0.0, 0.0, 0.0, u)
        paths.append(Path(arm, lambda u: 0.66 * (1.0 - 0.82 * u), SWAY, core=k % 2 == 0, weight=0.7))
    return paths


WHORL_END = 0.35  # The mouth's angle on the coil.


def _whorl_paths():
    span = 7.4
    def centre(t):
        th = WHORL_END - span * (1.0 - t)
        rc = 0.30 * exp(1.21 * t)
        return th, rc, 0.36 * rc
    paths = []
    def keel(t):
        th, rc, tr = centre(t)
        n = _norm(0.75 * cos(th), 0.75 * sin(th), 0.66)
        return ((rc + tr) * cos(th), (rc + tr) * sin(th), 0.0) + n + (t,)
    paths.append(Path(keel, lambda t: 0.4 + 0.6 * smooth(t / 0.35), weight=1.15))
    for side in (-1.0, 1.0):
        def flank(t, side=side):
            th, rc, tr = centre(t)
            n = _norm(0.3 * cos(th), 0.3 * sin(th), side)
            return (rc * cos(th), rc * sin(th), side * 0.92 * tr) + n + (t,)
        paths.append(Path(flank, lambda t: 0.3 + 0.5 * smooth(t / 0.4), core=False, weight=0.8))
    ribs = [0.97 - 0.073 * k for k in range(10)]
    for k, t0 in enumerate(ribs):
        def rib(u, t0=t0):
            th, rc, tr = centre(t0)
            ph = -math.pi / 2 + math.pi * u
            n = _norm(cos(ph) * cos(th), cos(ph) * sin(th), sin(ph))
            return ((rc + tr * cos(ph)) * cos(th), (rc + tr * cos(ph)) * sin(th), tr * sin(ph)) + n + (t0,)
        paths.append(Path(rib, lambda u, t0=t0: 0.35 + 0.5 * smooth((t0 - 0.2) / 0.5), core=k % 3 == 0, weight=0.9))
    def mouth(u):
        th, rc, tr = centre(1.0)
        ph = TAU * u
        n = _norm(cos(ph) * cos(th), cos(ph) * sin(th), sin(ph))
        return ((rc + 1.08 * tr * cos(ph)) * cos(th), (rc + 1.08 * tr * cos(ph)) * sin(th), 1.08 * tr * sin(ph)) + n \
            + (1.0,)
    paths.append(Path(mouth, lambda u: 1.0, weight=1.3, closed=True))
    return paths


ARM = 3  # Kinds ARM .. ARM + 4: one per arm of the star, so a wave can run round its arms.


def _star_paths():
    """A domed centre disc and five arms. Each arm is a tapered tube of three rails, a ridge along its back and a
    rail down each flank, so it stays a solid as the star tips and turns and its arms foreshorten."""
    paths = []
    def disc(u, r=0.3, lift=0.0, up=0.55):
        psi = TAU * u
        return (r * cos(psi), lift, r * sin(psi)) + _norm((1.0 - up) * cos(psi), -up, (1.0 - up) * sin(psi)) + (0.0,)
    paths.append(Path(disc, lambda u: 0.95, weight=1.15, closed=True))
    paths.append(Path(lambda u: disc(u, 0.14, -0.09, 0.85), lambda u: 0.8, core=False, weight=0.8, closed=True))
    for k in range(5):
        psi = TAU * k / 5 + 0.3
        for side, up in ((0.0, 1.0), (-1.0, 0.0), (1.0, 0.0)):
            def rail(u, psi=psi, side=side, up=up):
                r = 0.27 + 0.8 * u
                a = psi + 0.18 * u * u  # Each arm sweeps a little, all the same way, as a star turns.
                w = 0.155 * (1.0 - u) ** 0.9 + 0.015  # The tube's half width and half height taper to the tip.
                h = 0.15 * (1.0 - u) ** 0.9 + 0.012
                ca, sa = cos(a), sin(a)
                x, z = r * ca - side * w * sa, r * sa + side * w * ca
                n = _norm(-side * sa * 0.85, -0.5 - 0.5 * up, side * ca * 0.85)
                return (x, 0.1 * u * u - h * up, z) + n + (u,)  # The arms droop a little: a domed back.
            ridge = side == 0.0
            lead = ridge and k == 0  # The leading arm's ridge: the body's brightest line.
            paths.append(Path(rail, (lambda u, g=(1.25 if lead else 1.0): g * (0.72 + 0.28 * (1.0 - u))) if ridge
                              else (lambda u: 0.5 + 0.25 * (1.0 - u)), ARM + k, core=ridge,
                              weight=1.0 if ridge else 0.85))
    return paths


def _pod_paths():
    """A closed seed pod: five meridian rails from nose to tail, twisting a little, a hoop at its waist, and three
    short fronds that curl from its tail."""
    half, R = 0.86, 0.54
    def rho(x):
        v = 1.0 - (x / half) ** 2
        return R * (v if v > 0.0 else 0.0) ** 0.62
    paths = []
    for k in range(5):
        psi = TAU * k / 5
        def meridian(u, psi=psi):
            x = half - 2.0 * half * u
            a = psi + 0.9 * u  # A slow twist, so its roll reads as a screw.
            y, z = rho(x) * cos(a), rho(x) * sin(a)
            return (x, y, z) + _norm(x / half ** 2, y / R ** 2, z / R ** 2) + (u,)
        seam = k == 0  # Its seam: the body's brightest line.
        paths.append(Path(meridian, lambda u, g=(1.25 if seam else 1.0): g * (0.45 + 0.55 * smooth(min(u, 1.0 - u) / 0.22)),
                          core=k % 2 == 0, weight=1.05 if seam else 1.0))
    def hoop(u):
        psi = TAU * u
        y, z = rho(0.12) * cos(psi), rho(0.12) * sin(psi)
        return (0.12, y, z) + _norm(0.1, cos(psi), sin(psi)) + (0.5,)
    paths.append(Path(hoop, lambda u: 0.78, weight=0.9, closed=True))
    for k in range(3):
        psi = TAU * k / 3 + 0.5
        def frond(u, psi=psi):
            # Integrate a heading that turns faster and faster: a short frond that curls back on itself.
            s, X, Y, steps = 0.6 * u, 0.0, 0.0, 16
            for i in range(steps):
                v = (i + 0.5) / steps * s / 0.6
                h = 0.35 + 3.3 * v ** 1.6
                X, Y = X + cos(h) * s / steps, Y + sin(h) * s / steps
            return (-half - 0.02 - X, Y * cos(psi), Y * sin(psi), 0.0, 0.0, 0.0, u)
        paths.append(Path(frond, lambda u: 0.66 * (1.0 - 0.6 * u), SWAY, core=k == 0, weight=0.8))
    return paths


PLANS = {"bell": _bell_paths, "whorl": _whorl_paths, "star": _star_paths, "pod": _pod_paths}
_PLAN_CACHE = {}
_ARCS = {}  # Per plan and young: its paths and their arc lengths, which do not depend on the grain count.


def _arc(path, samples=40):
    pts = [path.fn(i / samples)[:3] for i in range(samples + 1)]
    cum = [0.0]
    for a, b in zip(pts, pts[1:]):
        cum.append(cum[-1] + math.dist(a, b))
    return cum


def build(plan, n, young=False, seed=0):
    """n grain records for a plan, spread evenly by length along its paths (only its core paths for a young one)."""
    key = (plan, n, young)
    if key in _PLAN_CACHE:
        return _PLAN_CACHE[key]
    rng = random.Random(seed or sum(map(ord, plan)) + n)
    if (plan, young) not in _ARCS:
        paths = [p for p in PLANS[plan]() if p.core or not young]
        _ARCS[(plan, young)] = (paths, [_arc(p) for p in paths])
    paths, arcs = _ARCS[(plan, young)]
    lengths = [a[-1] * p.weight for a, p in zip(arcs, paths)]
    total = sum(lengths)
    counts = [max(3, int(n * L / total)) for L in lengths]
    while sum(counts) > n:
        counts[counts.index(max(counts))] -= 1
    k = 0
    while sum(counts) < n:
        counts[k % len(counts)] += 1
        k += 1
    grains = []
    for pi, (path, cum, m) in enumerate(zip(paths, arcs, counts)):
        L = cum[-1]
        for g in range(m):
            d = L * ((g + 0.5) / m if path.closed or path.kind == SWAY else g / max(1, m - 1) * 0.98 + 0.01)
            i = 0
            while i < len(cum) - 2 and cum[i + 1] < d:
                i += 1
            u = (i + (d - cum[i]) / ((cum[i + 1] - cum[i]) or 1.0)) / (len(cum) - 1)
            x, y, z, nx, ny, nz, lvl = path.fn(u)
            j = path.kind * LEVELS + min(LEVELS - 1, int(lvl * LEVELS))
            # Unwind order: a spiral from the far tip of each path back toward the body, path by path.
            order = (0.62 * ((math.atan2(z, x) / TAU + 0.5 + 0.35 * lvl) % 1.0) + 0.38 * (1.0 - lvl))
            grains.append((x, y, z, nx, ny, nz, path.glow(u), j, path.part, rng.choice((0, 1, 1, 2)),
                           rng.uniform(0.35, 0.95), order))
    # Centre the plan on its box, so every family turns about its own middle.
    xs, ys = [g[0] for g in grains], [g[1] for g in grains]
    ox, oy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    grains = [(g[0] - ox, g[1] - oy) + g[2:] for g in grains]
    lo, hi = min(g[11] for g in grains), max(g[11] for g in grains)
    grains = [g[:11] + ((g[11] - lo) / ((hi - lo) or 1.0),) for g in grains]
    _PLAN_CACHE[key] = grains
    return grains


# ---------------------------------------------------------------------------------------------------------------------
# The slot pool.
# ---------------------------------------------------------------------------------------------------------------------

class Pool:
    def __init__(self, size=POOL):
        self.size, self.used = size, []  # (start, n) ranges, kept sorted.

    def alloc(self, n):
        at = 0
        for s, m in self.used:
            if s - at >= n:
                break
            at = s + m
        if at + n > self.size:
            raise RuntimeError(f"flights pool full: {n} more grains do not fit in {self.size}")
        self.used.append((at, n))
        self.used.sort()
        return at

    def free(self, start):
        self.used = [(s, m) for s, m in self.used if s != start]

    def room(self):
        """The largest free run of slots."""
        at, best = 0, 0
        for s, m in self.used:
            best = max(best, s - at)
            at = s + m
        return max(best, self.size - at)

    def total(self):
        return sum(m for _, m in self.used)


# ---------------------------------------------------------------------------------------------------------------------
# Stages and budget.
# ---------------------------------------------------------------------------------------------------------------------

class Stage:
    """Where the orbit sits, in the presence's logical pixels about its centre, how big a body is, how big its name
    is against the fan's names, and whether a whisper-thin trace of the orbit shows (the companion display)."""
    def __init__(self, rx, ry, cy, size, name_scale, grain_rad=1.0, trace=0):
        self.rx, self.ry, self.cy, self.size, self.name_scale, self.grain_rad = rx, ry, cy, size, name_scale, grain_rad
        self.trace = trace

    def at(self, th, spread=1.0):
        """Orbit place for angle th: x, y, and depth z (1 in front, below the loop; -1 behind, above it). spread
        widens the orbit as the count rises."""
        return self.rx * spread * sin(th), self.cy + self.ry * (0.6 + 0.4 * spread * spread) * cos(th), cos(th)


OVERLAY = Stage(rx=184.0, ry=64.0, cy=6.0, size=20.0, name_scale=1.0, grain_rad=1.12)
COMPANION = Stage(rx=262.0, ry=104.0, cy=8.0, size=17.0, name_scale=0.8, grain_rad=1.22, trace=120)


def count_scale(n):
    """(body size, orbit width) for n threads: bodies shrink and the orbit widens a little as the count rises, so
    many threads still read. No cap: past twelve they stop changing and simply share the ring."""
    k = max(0.0, min(1.0, (n - 3) / 9.0))
    return 1.0 - 0.3 * k, 1.0 + 0.16 * k


def budget(bodies, young):
    """Grains per body, per young and per hair, for this many on screen: all of them together stay inside POOL with
    room for the asking filaments and a crossfade. Fewer grains each as the count rises; never a cap on the count."""
    room = POOL - 160
    b = int(min(176, max(64, room / (bodies + 0.32 * young + 0.12 * young + 0.6))))
    y = int(min(46, max(20, 0.28 * b)))
    return b, y, 10


# ---------------------------------------------------------------------------------------------------------------------
# Bodies.
# ---------------------------------------------------------------------------------------------------------------------

class Young:
    __slots__ = ("cid", "born", "gone", "angle", "speed", "radius", "slot", "grains", "hair", "seed", "tilt")

    def __init__(self, cid, born, k, seed):
        self.cid, self.born, self.gone, self.seed = cid, born, None, seed
        r = random.Random(seed)
        self.angle = r.uniform(0, TAU)
        self.speed = (0.5 + 0.18 * r.random()) * (1 if k % 2 == 0 else -1)
        self.radius = 2.35 + 0.3 * (k % 3) / 2
        self.tilt = 0.86 + 0.14 * r.random()
        self.slot = self.hair = None
        self.grains = None


class Body:
    def __init__(self, tid, name, family, born, origin, seat, stage, seed):
        self.tid, self.name, self.family, self.plan = tid, name, family, FAMILY_PLAN.get(family, "pod")
        self.born, self.origin, self.stage = born, origin, stage
        r = random.Random(seed)
        self.rhythm = 0.88 + 0.24 * r.random()  # Its own pace, so a group never moves in step.
        self.phase = r.uniform(0, 40.0)
        self.rate = 1.0
        self.theta = seat  # Orbit angle now; it eases toward its seat as the set changes.
        self.seat = seat
        self.seat_from, self.seat_at = seat, born
        self.asking_at = self.answered_at = None
        self.finish_at = None
        self.attend = []  # Times it was spoken to or reported.
        self.lean = []  # (time, x) of a neighbour that finished.
        self.bands = []  # Times a travelling light crosses it (a young came home).
        self.young = []
        self.slot = self.grains = None
        self.last = None
        self.seed = seed
        self.home_a = None  # Where on the loop it lands when it unwinds.
        self.shrink, self.spread = 1.0, 1.0  # Its size and its orbit's width for the number of threads on screen.
        self.name_side, self.name_at = (1.0 if self.stage.at(seat)[1] >= 0 else -1.0), -1e9
        self.name_prev = self.name_side
        self.old = None  # (slot, grains, since): the grain set it crossfades out of after a new budget.
        self.fil = None

    # Where it is, how big, and how it is turned. -------------------------------------------------------------------
    def asking(self, now):
        if self.asking_at is None or now < self.asking_at:
            return 0.0
        k = smoother((now - self.asking_at) / 1.3)
        if self.answered_at is not None and now >= self.answered_at:
            k *= 1.0 - smoother((now - self.answered_at) / 1.0)
        return k

    def gather(self, now):
        """How far its young have gathered into their asking ring: slower than the body's own turn, so they drift in."""
        if self.asking_at is None or now < self.asking_at:
            return 0.0
        k = smoother((now - self.asking_at - 0.2) / 2.2)
        if self.answered_at is not None and now >= self.answered_at:
            k *= 1.0 - smoother((now - self.answered_at) / 1.2)
        return k

    def place(self, now):
        """Screen centre (x, y) about the presence, depth z, and size in px per unit of its radius."""
        st = self.stage
        ox, oy, oz = st.at(self.theta, self.spread)
        t = now - self.born
        if self.origin is not None:
            glide = smoother((t - 0.95) / 1.75)
            unfurl = 0.62 + 0.38 * smoother(t / 1.2)
            x = self.origin[0] + (ox - self.origin[0]) * glide
            y = self.origin[1] + (oy - self.origin[1]) * glide
            z = oz * glide
        else:
            x, y, z, unfurl = ox, oy, oz, 1.0
        size = st.size * self.shrink * (1.0 + 0.16 * z) * unfurl
        return x, y, z, size

    def attention(self, now):
        a = 0.0
        for at in self.attend:
            d = now - at
            if 0.0 <= d < 2.6:
                a = max(a, smoother(d / 0.7) * (1.0 - smoother((d - 1.5) / 1.1)))
        return a

    def pose(self, now, x, y, z):
        """(matrix for part 0, matrix for part 1) of the body's own motion, blended toward facing the loop."""
        ph = self.phase
        ask = self.asking(now)
        face = max(ask, 0.55 * self.attention(now))
        to_loop = math.atan2(-y, -x)  # Screen direction from the body to the presence's centre.
        side = -1.0 if x > 0 else 1.0
        lean = 0.0
        for at, lx in self.lean:
            d = now - at
            if 0.0 <= d < 2.4:
                lean += (1.0 if lx > x else -1.0) * 0.2 * smoother(d / 0.8) * (1.0 - smoother((d - 1.2) / 1.2))
        p = self.plan
        if p == "bell":
            roll = (1 - face) * 0.13 * sin(0.42 * ph) + face * side * 0.42
            pitch = 0.34 + 0.06 * sin(0.31 * ph) * (1 - face)
            m0 = _mul(_rz(roll + lean), _mul(_rx(pitch), _ry(0.32 * ph)))
            return m0, m0
        if p == "whorl":
            # The mouth turns to the loop: roll the coil so the mouth's direction points at the presence.
            work = 0.42 * sin(0.21 * ph)
            target = to_loop - WHORL_END
            target = work + ((target - work + math.pi) % TAU - math.pi)
            roll = work + (target - work) * face
            yaw = (0.55 + 0.25 * sin(0.37 * ph)) * (1 - face) + 0.32 * face
            m0 = _mul(_rz(roll + lean), _mul(_rx(0.18), _ry(yaw)))
            return m0, m0
        if p == "star":
            # Its back tips toward us, so the disc reads as an ellipse and the far arms foreshorten. It turns slowly
            # about its own axis and tilts like a listening head; asking, it tips its face to the loop.
            roll = (1 - face) * 0.22 * sin(TAU * ph / 7.4) + face * side * 0.45
            pitch = -0.78 - 0.08 * sin(0.27 * ph) * (1 - face) + 0.18 * face
            m0 = _mul(_rz(roll + lean), _mul(_rx(pitch), _ry(0.22 * ph)))
            return m0, m0
        # The pod swims nose first along its orbit, and turns its nose to the loop when it asks.
        th = self.theta
        heading = math.atan2(0.6 * sin(th), cos(th)) + face * to_loop_yaw(th, x)
        m0 = _mul(_rz(0.1 * sin(0.33 * ph) * (1 - face) + lean), _mul(_rx(0.22), _mul(_ry(heading), _rx(0.75 * ph))))
        return m0, m0

    def table(self, now):
        """The body's motion table for this frame: per kind and level, (radial scale, dx, dy, dz, glow)."""
        ph, p = self.phase, self.plan
        out = []
        band = self.band_at(now)
        for kind in KINDS[p]:
            for lv in range(LEVELS):
                u = (lv + 0.5) / LEVELS
                g = 1.0
                if p == "whorl":
                    head = (ph / 5.2) % 1.6 - 0.3
                    g += 0.38 * exp(-((u - head) / 0.13) ** 2)
                elif p == "star":
                    head = (ph / 6.0) % 1.5 - 0.25
                    g += 0.3 * exp(-((u - head) / 0.16) ** 2)
                elif p == "pod" and kind != SWAY:
                    head = 1.3 - (ph / 4.4) % 1.6
                    g += 0.3 * exp(-((u - head) / 0.14) ** 2)
                if band is not None:
                    g += 0.45 * exp(-((u - band) / 0.18) ** 2)
                if kind == PULSE:
                    beat = 0.5 + 0.5 * sin(TAU * ph / 2.9 - 2.3 * u)
                    out.append((1.0 - 0.085 * beat * (0.25 + 0.75 * u), 0.0, -0.05 * beat * u, 0.0, g))
                elif kind == SWAY:
                    w = TAU * ph / 3.6 - 3.2 * u
                    a = u ** 1.4
                    if p == "bell":
                        beat = 0.5 + 0.5 * sin(TAU * ph / 2.9 - 2.3 - 1.2)
                        out.append((1.0, 0.13 * a * sin(w), -0.12 * a * beat, 0.1 * a * cos(w), g))
                    else:
                        out.append((1.0, 0.0, 0.16 * a * sin(w), 0.12 * a * cos(0.8 * w), g))
                elif kind >= ARM:
                    # The arms lift and settle in turn, a slow wave round the star.
                    w = sin(TAU * ph / 4.2 - TAU * (kind - ARM) / 5)
                    out.append((1.0, 0.0, -0.2 * u * u * (0.5 + 0.5 * w), 0.0, g))
                else:
                    out.append((1.0, 0.0, 0.0, 0.0, g))
        return out

    def band_at(self, now):
        for at in self.bands:
            d = now - at
            if 0.0 <= d < 1.1:
                return -0.2 + 1.4 * smoother(d / 1.1)
        return None


def to_loop_yaw(theta, x):
    """How far the pod turns its heading (theta) to point its nose at the loop: a quarter turn inward."""
    return math.pi / 2 if math.sin(theta) >= 0 else -math.pi / 2


# ---------------------------------------------------------------------------------------------------------------------
# The flock: every body, its young, their hairs and the asking filaments, written into the pool as dust rows.
# ---------------------------------------------------------------------------------------------------------------------

class Familiars:
    def __init__(self, stage=OVERLAY, loop_y=0.0):
        self.stage, self.loop_y = stage, loop_y
        self.pool = Pool()
        self.bodies = {}
        self.order = []
        self.lap_at = []  # When the loop should take a lap of light (the capture hands these to the scene).
        self.tick_ms = []
        self.last_t = None
        self.trace_slot, self.trace_from = None, (0.0, 0.0)

    # Events. --------------------------------------------------------------------------------------------------------
    def add(self, tid, name, family, at, origin=None, seat=None):
        seed = sum(map(ord, tid)) * 7919 % 100003
        if seat is None:
            seat = self._nearest_seat(origin) if origin is not None else random.Random(seed).uniform(0, TAU)
        b = Body(tid, name, family, at, origin, seat, self.stage, seed)
        self._rebudget(at, coming=1)  # Make room first: the others shrink to the new count's share.
        self.bodies[tid] = b
        self.order.append(tid)
        self._rebudget(at)
        self._respace(at)
        return b

    def spawn(self, tid, cid, at):
        b = self.bodies[tid]
        y = Young(cid, at, len(b.young), b.seed + 31 * len(b.young) + 5)
        b.young.append(y)
        self._rebudget(at)

    def retire(self, tid, cid, at):
        b = self.bodies[tid]
        for y in b.young:
            if y.cid == cid and y.gone is None:
                y.gone = at
                b.bands.append(at + 1.05)  # The parent brightens once, a travelling light, as the young comes home.

    def ask(self, tid, at):
        self.bodies[tid].asking_at = at

    def answered(self, tid, at):
        self.bodies[tid].answered_at = at

    def attend(self, tid, at):
        self.bodies[tid].attend.append(at)

    def finish(self, tid, at):
        b = self.bodies[tid]
        live = [y for y in b.young if y.gone is None]
        for k, y in enumerate(live):
            y.gone = at + 0.12 * k
        b.finish_at = at + (0.9 if live else 0.0)
        if b.asking_at is not None and b.answered_at is None:
            b.answered_at = at
        x = self.stage.at(b.theta)[0]
        for o in self.bodies.values():
            if o is not b and o.finish_at is None:
                o.lean.append((b.finish_at + 0.4, x))
        self.lap_at.append(b.finish_at + 0.5 * UNWIND + 0.8 * FLIGHT)  # As about half its grains have landed.

    # Layout. --------------------------------------------------------------------------------------------------------
    def _nearest_seat(self, origin):
        st = self.stage
        best = min(range(72), key=lambda k: (st.at(TAU * k / 72)[0] - origin[0]) ** 2 +
                   (st.at(TAU * k / 72)[1] - origin[1]) ** 2)
        return TAU * best / 72

    def _respace(self, now, without=None):
        """Seats evenly round the orbit, in arrival order; a new arrival takes the widest gap."""
        live = [self.bodies[t] for t in self.order if self.bodies[t].finish_at is None and self.bodies[t] is not without]
        if len(live) <= 1:
            return
        base = live[0].theta
        for k, b in enumerate(live):
            want = base + TAU * k / len(live)
            b.seat_from = b.theta
            b.seat = b.theta + ((want - b.theta + math.pi) % TAU - math.pi)
            b.seat_at = now

    def _rebudget(self, now, coming=0):
        self._free_old(now)
        live = [b for b in self.bodies.values() if b.finish_at is None]
        nb, ny, nh = budget(len(live) + coming, sum(1 for b in live for y in b.young if y.gone is None))
        # Shrink first (any body over its share), grow only past a margin, so counts do not churn. Then the young.
        for b in self.bodies.values():
            if b.slot is None:
                b.grains = build(b.plan, nb)
                b.slot = self.pool.alloc(nb)
            elif b.finish_at is None and b.old is None and (len(b.grains) > 1.12 * nb or len(b.grains) < 0.8 * nb):
                # A new grain count crossfades in over XFADE: the old set fades out in its own slots as the new set
                # fades in, so no grain pops and no slot changes hands while lit.
                if self.pool.room() >= nb + ny + nh:
                    b.old = (b.slot, b.grains, now)
                else:  # ponytail: a burst of arrivals with no room swaps at once; a staged shrink would fade it too.
                    self.pool.free(b.slot)
                b.grains = build(b.plan, nb)
                b.slot = self.pool.alloc(nb)
        for b in self.bodies.values():
            for y in b.young:
                if y.slot is None:
                    if self.pool.room() < ny + nh:
                        self._free_old(now, force=True)
                    y.grains = build(b.plan, ny, young=True)
                    y.slot = self.pool.alloc(ny)
                    y.hair = self.pool.alloc(nh)

    def _free_old(self, now, force=False):
        for b in self.bodies.values():
            if b.old is not None and (force or now - b.old[2] >= XFADE):
                self.pool.free(b.old[0])
                b.old = None

    # The frame. -----------------------------------------------------------------------------------------------------
    def step(self, now):
        """Advance each body's own clock: its motion slows to near still while it asks."""
        dt = 0.0 if self.last_t is None else max(0.0, min(0.1, now - self.last_t))
        self.last_t = now
        n = sum(1 for b in self.bodies.values() if b.finish_at is None)
        shrink, spread = count_scale(n)
        for b in self.bodies.values():
            # Eased toward the count's size and width: about a second and a half to settle, never a jump.
            e = 1.0 - math.exp(-dt / 0.5)
            b.shrink += (shrink - b.shrink) * e
            b.spread += (spread - b.spread) * e
            ask = b.asking(now)
            fin = 0.0 if b.finish_at is None else smooth((now - b.finish_at) / 1.2)
            b.rate = (1.0 - 0.93 * ask) * (1.0 - 0.6 * fin)
            b.phase += dt * b.rhythm * b.rate
            orbit = 0.052  # Radians a second round the loop. Every body keeps the same pace, so seats never close up.
            k = smoother((now - b.seat_at) / 2.6)
            b.seat += orbit * dt
            b.seat_from += orbit * dt
            b.theta = b.seat_from + (b.seat - b.seat_from) * k
            for y in b.young:
                y.angle += dt * y.speed * (1.0 - 0.75 * ask)
            self._name_side(b, now)
        self._free_old(now)
        # A body that has unwound frees its slots.
        for tid in list(self.order):
            b = self.bodies[tid]
            if b.finish_at is not None and now > b.finish_at + UNWIND + FLIGHT + SETTLE + 0.1:
                self._drop(b)
            for y in list(b.young):
                if y.gone is not None and now > y.gone + 1.4:
                    self.pool.free(y.slot)
                    self.pool.free(y.hair)
                    b.young.remove(y)

    def _name_side(self, b, now):
        """Below the body when it is in front of the loop, above it when it is behind, and beside it on the outer
        side (0) at the orbit's ends, where bodies stack. A side changes only past a margin either way, then the
        names crossfade in time, so a slowly drifting body never shows two names."""
        x, y = b.place(now)[:2]
        edge = abs(x) / (self.stage.rx * b.spread)
        young = any(y.gone is None for y in b.young)  # Its young circle at its sides, so its name stays over or under.
        if not young and (edge > 0.84 or (b.name_side == 0.0 and edge > 0.74)):
            want = 0.0
        else:
            want = -1.0 if y < self.loop_y - 34.0 else 1.0 if y > self.loop_y - 6.0 else (
                b.name_side or (1.0 if y > self.loop_y - 20.0 else -1.0))
        if want != b.name_side:
            b.name_prev, b.name_side, b.name_at = b.name_side, want, now

    def _drop(self, b):
        self._respace(self.last_t or 0.0, without=b)
        self.pool.free(b.slot)
        for y in b.young:
            self.pool.free(y.slot)
            self.pool.free(y.hair)
        if b.fil is not None:
            self.pool.free(b.fil[0])
        if b.old is not None:
            self.pool.free(b.old[0])
        del self.bodies[b.tid]
        self.order.remove(b.tid)

    def _trace(self, now):
        """The orbit's whisper-thin trace: sparse static grains on the ellipse, brighter in front, flowing slowly the
        way the bodies go. It fades in with the first body and out after the last."""
        st, n = self.stage, self.stage.trace
        live = any(b.finish_at is None for b in self.bodies.values())
        if not n or (self.trace_slot is None and not live):
            return None
        if self.trace_slot is None:
            self.trace_slot, self.trace_from = self.pool.alloc(n), (now, 0.0)
        if live != (self.trace_from[1] >= 0.5):
            self.trace_from = (now, self._trace_show(now))
        show = self._trace_show(now) if live else self.trace_from[1] * (1.0 - smooth((now - self.trace_from[0]) / 1.5))
        if not live and show <= 0.0:
            self.pool.free(self.trace_slot)
            self.trace_slot = None
            return None
        rows, flow = [], now * 0.052
        for i in range(n):
            th = TAU * (i + 0.5) / n + flow
            x, y, z = st.at(th, self.spread())
            a = show * (0.07 + 0.1 * (0.5 + 0.5 * z)) * (0.6 + 0.4 * ((i * 0.618) % 1.0))
            rows.extend((x, y, a, 0.4 * z, 0.0, 0.0, 0.75 * st.grain_rad, 0.4, 1.0, float(i % 3), 1.0))
        return (self.trace_slot, rows)

    def spread(self):
        return next(iter(self.bodies.values())).spread if self.bodies else 1.0

    def _trace_show(self, now):
        at, from_ = self.trace_from
        return from_ + (1.0 - from_) * smooth((now - at) / 1.5)

    def rows(self, now):
        """Every flights grain as the dust engine's 11-float rows, relative to the presence centre, slot by slot."""
        import time as _time
        began = _time.perf_counter()
        chunks = []
        trace = self._trace(now)
        if trace is not None:
            chunks.append(trace)
        for b in self.bodies.values():
            chunks += self._body_rows(b, now)
        chunks.sort(key=lambda c: c[0])
        out, at = [], 0
        for start, data in chunks:
            if start > at:
                out += ZERO * (start - at)
            out += data
            at = start + len(data) // 11
        if out:
            out += ZERO * (POOL - at)
        self.tick_ms.append(1000.0 * (_time.perf_counter() - began))
        return out

    # One body. ------------------------------------------------------------------------------------------------------
    def _body_rows(self, b, now):
        x, y, z, size = b.place(now)
        m0, m1 = b.pose(now, x, y, z)
        table = b.table(now)
        ask = b.asking(now)
        t = now - b.born
        light = 1.6 * (0.62 + 0.38 * (0.5 + 0.5 * z)) * (1.0 + 0.22 * self._breath(b, now) * ask)
        rad = self.stage.grain_rad * (1.15 + 0.12 * z)
        chunks = []
        fade = 1.0
        if b.old is not None:
            k = smooth((now - b.old[2]) / XFADE)
            if k < 1.0:
                chunks.append((b.old[0], self._shape(b.old[1], m0, m1, table, x, y, size, light * (1.0 - k), rad)))
                fade = k
        pts = self._shape(b.grains, m0, m1, table, x, y, size, light * fade, rad)
        if b.origin is not None and t < 2.0:
            pts = self._birth(b, pts, t)
        if b.finish_at is not None:
            pts = self._unwind(b, pts, now)
        b.last = (x, y, z, size, pts)
        chunks.append((b.slot, pts))
        for yg in b.young:
            chunks += self._young_rows(b, yg, now, x, y, z, size, m0, table, light, ask)
        fil = self._filament(b, now, x, y, size, ask)
        if fil is not None:
            chunks.append(fil)
        return chunks

    @staticmethod
    def _shape(grains, m0, m1, table, bx, by, s, light, rad):
        a0, a1, a2, a3, a4, a5, a6, a7, a8 = m0
        c0, c1, c2, c3, c4, c5, c6, c7, c8 = m1
        kx, ky, kz = KEY
        # The key light in each part's own space, so a grain's light is one dot product.
        l0 = (a0 * kx + a3 * ky + a6 * kz, a1 * kx + a4 * ky + a7 * kz, a2 * kx + a5 * ky + a8 * kz)
        l1 = (c0 * kx + c3 * ky + c6 * kz, c1 * kx + c4 * ky + c7 * kz, c2 * kx + c5 * ky + c8 * kz)
        out = []
        ext = out.extend
        for gx, gy, gz, nx, ny, nz, glow, j, part, tone, base, _ in grains:
            sxz, dx, dy, dz, gm = table[j]
            px, py, pz = gx * sxz + dx, gy + dy, gz * sxz + dz
            if part:
                xv, yv, zv = c0 * px + c1 * py + c2 * pz, c3 * px + c4 * py + c5 * pz, c6 * px + c7 * py + c8 * pz
                L = l1
                nzv = c6 * nx + c7 * ny + c8 * nz
            else:
                xv, yv, zv = a0 * px + a1 * py + a2 * pz, a3 * px + a4 * py + a5 * pz, a6 * px + a7 * py + a8 * pz
                L = l0
                nzv = a6 * nx + a7 * ny + a8 * nz
            q = s / (1.0 - zv * PERSP)
            if nx or ny or nz:
                lit = nx * L[0] + ny * L[1] + nz * L[2]
                vis = (nzv + 0.3) / 0.6
                vis = 0.0 if vis <= 0.0 else 1.0 if vis >= 1.0 else vis * vis * (3.0 - 2.0 * vis)
                # The key light: a soft fill, the lit side's wash and a narrow highlight where a rail faces the light
                # most, so every body has a brightest line on its upper left and a darker far side.
                lit = lit if lit > 0.0 else 0.0
                l3 = lit * lit * lit
                b = glow * (0.26 + 0.86 * lit + 0.5 * l3 * l3) * (0.18 + 0.82 * vis)
            else:
                b = glow * 0.66
            b *= gm * light * (0.72 + 0.34 * zv)
            zn = 0.45 * zv
            ext((bx + xv * q, by + yv * q, b, zn if -1.0 < zn < 1.0 else (1.0 if zn > 0 else -1.0),
                 0.0, 0.0, rad * (0.92 + 0.16 * base), base, 1.0, float(tone), 1.0))
        return out

    def _birth(self, b, pts, t):
        """The body condenses out of the send strand's tip: its grains stream in from the strand behind the tip,
        each flying a short eased way to its place, while the body unfurls."""
        ox, oy = b.origin
        back = b.back if hasattr(b, "back") else (-1.0, 0.0)
        out = list(pts)
        for i, g in enumerate(b.grains):
            o = g[11]
            k = ease_out((t - 0.55 * o) / 0.7)
            if k >= 1.0:
                continue
            n = i * 11
            sx = ox + back[0] * 26.0 * o + ((i * 0.618) % 1.0 - 0.5) * 3.0 * back[1]
            sy = oy + back[1] * 26.0 * o + ((i * 0.618) % 1.0 - 0.5) * 3.0
            out[n] = sx + (pts[n] - sx) * k
            out[n + 1] = sy + (pts[n + 1] - sy) * k
            out[n + 2] = pts[n + 2] * smooth((t - 0.55 * o) / 0.22) * (0.75 + 0.25 * k)
        return out

    def _unwind(self, b, pts, now):
        """Grain by grain along its own paths, the body leaves for the loop: each grain flies a curved eased way to
        a place on the loop, rides the loop's own flow there and fades into it."""
        T = now - b.finish_at
        if T <= 0.0:
            return pts
        out = list(pts)
        if b.home_a is None:  # Where on the loop it lands: fixed once, at the loop's point nearest the body.
            b.home_a = self._loop_angle(b.last[0], b.last[1])
        for i, g in enumerate(b.grains):
            o = g[11]
            k = (T - UNWIND * o) / FLIGHT
            if k <= 0.0:
                continue
            n = i * 11
            # Each grain lands at its share of a short band round that point, then rides the loop's own flow.
            a = b.home_a + 0.8 * (o - 0.5) + (T - UNWIND * o - FLIGHT) * TAU / LOOP_PERIOD
            lx, ly = 60.0 * sin(a), self.loop_y + 52.0 * sin(a) * cos(a)
            sx, sy = pts[n], pts[n + 1]
            if k < 1.0:
                e = smoother(k)
                mx, my = (sx + lx) / 2, (sy + ly) / 2
                cxp, cyp = mx - (ly - sy) * 0.28, my + (lx - sx) * 0.28  # A curl to one side: it spins in.
                u = 1.0 - e
                out[n] = u * u * sx + 2 * u * e * cxp + e * e * lx
                out[n + 1] = u * u * sy + 2 * u * e * cyp + e * e * ly
                out[n + 2] = pts[n + 2] * (1.0 + 0.25 * sin(math.pi * k))
            else:
                fade = 1.0 - smooth((k - 1.0) * FLIGHT / SETTLE)
                out[n], out[n + 1] = lx, ly
                out[n + 2] = pts[n + 2] * fade
            out[n + 3] = out[n + 3] * (1.0 - min(1.0, k))
        return out

    def _loop_angle(self, x, y):
        """The loop parameter a (x = 60 sin a, y = 52 sin a cos a) of the loop's point nearest (x, y)."""
        best, ba = 1e18, 0.0
        for k in range(96):
            a = TAU * k / 96
            d = (60 * sin(a) - x) ** 2 + (self.loop_y + 52 * sin(a) * cos(a) - y) ** 2
            if d < best:
                best, ba = d, a
        return ba

    def _young_rows(self, b, yg, now, bx, by, bz, bsize, m0, table, light, ask):
        t = now - yg.born
        out = []
        bud = smoother(t / 1.35)
        home = 0.0 if yg.gone is None else smoother((now - yg.gone) / 0.85)
        # Its orbit about the parent: a tilted ring, gathered into a close level ring while the parent asks.
        # Asking, the young gather into an even ring. Each keeps its place in it until it is gone, so a young that
        # leaves never makes the others jump.
        k = b.young.index(yg)
        gather = b.gather(now)
        even = b.young[0].angle + TAU * k / len(b.young)
        ang = yg.angle + ((even - yg.angle + math.pi) % TAU - math.pi) * gather
        radius = (yg.radius + (1.75 - yg.radius) * gather) * (0.35 + 0.65 * bud) * (1.0 - 0.7 * home)
        tilt = yg.tilt + (1.42 - yg.tilt) * gather
        ox, oz = radius * cos(ang), radius * sin(ang)
        oy = -oz * cos(tilt) * 0.55
        oz = oz * sin(tilt)
        q = bsize / (1.0 - oz * PERSP * 0.5)
        cx, cy = bx + ox * q, by + oy * q
        s = bsize * 0.5 * (0.55 + 0.45 * bud) * (1.0 - 0.45 * home)
        m = _mul(_rz(0.3 * sin(0.5 * b.phase + yg.seed)), _mul(_rx(0.4), _ry(0.6 * b.phase + yg.seed)))
        depth = 0.75 + 0.25 * max(-1.0, min(1.0, oz))
        pts = self._shape(yg.grains, m, m, table, cx, cy, s, light * depth, self.stage.grain_rad * 0.95)
        parent = b.last[4] if b.last else None
        if parent and (bud < 1.0 or home > 0.0):
            np_ = len(parent) // 11
            pts = list(pts)
            for i in range(len(pts) // 11):
                n, pn = i * 11, ((i * 7) % np_) * 11
                o = yg.grains[i][11]
                kk = ease_out((t - 0.4 * o) / 0.8) if home == 0.0 else 1.0 - smoother((now - yg.gone - 0.35 - 0.3 * o) / 0.6)
                pts[n] = parent[pn] + (pts[n] - parent[pn]) * kk
                pts[n + 1] = parent[pn + 1] + (pts[n + 1] - parent[pn + 1]) * kk
                fade = smooth(t / 0.25) if home == 0.0 else 1.0 - smooth((now - yg.gone - 0.75) / 0.3)
                pts[n + 2] *= fade
        out.append((yg.slot, pts))
        # The hair of dust from the parent's limb to the young, its grains flowing outward along it.
        nh = 10
        hair = []
        dx, dy = cx - bx, cy - by
        d = math.hypot(dx, dy) or 1.0
        ux, uy = dx / d, dy / d
        p0 = (bx + ux * bsize * 0.95, by + uy * bsize * 0.95)
        p2 = (cx - ux * s * 0.9, cy - uy * s * 0.9)
        sway = -0.22 * (1.0 if yg.speed > 0 else -1.0) * (1.0 - ask)
        p1 = ((p0[0] + p2[0]) / 2 - uy * d * sway, (p0[1] + p2[1]) / 2 + ux * d * sway)
        show = smooth((t - 0.2) / 0.6) * (1.0 - smooth((now - (yg.gone or 1e9)) / 0.6))
        span = math.dist(p0, p2)
        a_h = 0.5 * show * min(1.0, span / 8.0)
        for i in range(nh):
            u = ((i + 0.5) / nh + now * 0.32) % 1.0
            v = 1.0 - u
            hx = v * v * p0[0] + 2 * v * u * p1[0] + u * u * p2[0]
            hy = v * v * p0[1] + 2 * v * u * p1[1] + u * u * p2[1]
            hair.extend((hx, hy, a_h * sin(math.pi * u) ** 1.5, 0.0, 0.0, 0.0, 0.8 * self.stage.grain_rad, 0.5,
                         1.0, float(i % 3), 1.0))
        out.append((yg.hair, hair))
        return out

    @staticmethod
    def _breath(b, now):
        """The asking breath: the body fills with light (0 to 1) as each breath gathers, then lets it go."""
        if b.asking_at is None:
            return 0.0
        c = (now - b.asking_at - BREATH_LEAD) % BREATH
        return smooth(c / 1.0) * (1.0 - smooth((c - 1.1) / 0.9))

    def _filament(self, b, now, x, y, size, ask):
        """While asking: a faint filament from the body to the loop, and a slow breath of light down it."""
        if b.asking_at is None or now < b.asking_at + 0.5:
            return None
        grow = smoother((now - b.asking_at - 0.5) / 0.9)
        if b.answered_at is not None:
            grow *= 1.0 - smoother((now - b.answered_at) / 1.2)
        if grow <= 0.0:
            return None
        a = self._loop_angle(x, y)
        lx, ly = 60.0 * sin(a), self.loop_y + 52.0 * sin(a) * cos(a)
        dx, dy = lx - x, ly - y
        d = math.hypot(dx, dy) or 1.0
        ux, uy = dx / d, dy / d
        p0 = (x + ux * size * 1.05, y + uy * size * 1.05)
        p2 = (lx - ux * 6.0, ly - uy * 6.0)
        p1 = ((p0[0] + p2[0]) / 2 + 0.12 * d * abs(uy) * (1 if ux > 0 else -1) * 0.5,
              (p0[1] + p2[1]) / 2 + 0.1 * d)  # It hangs a little, as a hair does.
        n = 36
        if b.fil is None:
            b.fil = (self.pool.alloc(n), n)
        c = (now - b.asking_at - BREATH_LEAD) % BREATH
        head = -0.25 + 1.5 * smoother((c - 0.9) / 1.9)
        rows = []
        for i in range(n):
            u = (i + 0.5) / n
            v = 1.0 - u
            fx = v * v * p0[0] + 2 * v * u * p1[0] + u * u * p2[0]
            fy = v * v * p0[1] + 2 * v * u * p1[1] + u * u * p2[1]
            reach = smooth((grow * 1.5 - u) / 0.5)
            ends = smooth(u / 0.08) * smooth((1.0 - u) / 0.12)
            a_f = (0.22 + 0.95 * grow * exp(-((u - head) / 0.11) ** 2)) * reach * ends
            rows.extend((fx, fy, a_f, 0.2, 0.0, 0.0, 0.85 * self.stage.grain_rad, 0.6, 1.0, float(i % 3), 1.0))
        return (b.fil[0], rows)

    # Names. ---------------------------------------------------------------------------------------------------------
    def names(self, now):
        """(name, x, top y, alpha, reveal seconds) per body. A name sits on the side of its body away from the loop:
        under a body in front of the loop, over one behind it, so names never cross the loop or a filament to it. It
        is dimmer behind the loop and dissolves as its body unwinds."""
        out = []
        for b in self.bodies.values():
            if b.last is None:
                continue
            x, y, z, size, _ = b.last
            t = now - b.born
            reveal = t - (2.55 if b.origin is not None else 0.0)
            if reveal < 0.0:
                continue
            a = 0.62 + 0.38 * (0.5 + 0.5 * z)
            if b.finish_at is not None:
                a *= 1.0 - smooth((now - b.finish_at) / 0.6)
            d = now - b.name_at  # The old name fades out, then the new one fades in: never two at once.
            for side, w in ((b.name_side, smooth((d - 0.3) / 0.35)), (b.name_prev, 1.0 - smooth(d / 0.3))):
                if a * w <= 0.01:
                    continue
                if side == 0.0:
                    out.append((b.name, x + (1 if x > 0 else -1) * (size * 1.15 + 6.0), y, a * w, reveal,
                                "l" if x > 0 else "r"))
                else:
                    top = y + size * 1.3 + 2.0 if side > 0 else y - size * 1.25 - 15.0 * self.stage.name_scale
                    out.append((b.name, x, top, a * w, reveal, "c"))
        return out


UNWIND, FLIGHT, SETTLE = 1.0, 0.85, 0.4
XFADE = 0.7  # Seconds a body takes to crossfade to a new grain count.  # Seconds: grains leave over UNWIND, fly FLIGHT each, then ride the loop.
BREATH = 3.0  # One asking breath: the body fills, then the light runs down the filament.
BREATH_LEAD = 0.6  # Seconds from the ask to the first breath, once the body has turned and the filament reached.


# ---------------------------------------------------------------------------------------------------------------------
# Live wiring. The overlay's FlightsState adds, changes and removes flights through these few entry points, so the
# look above stays the designer's own. The open and close fold and the pulse strand are the wiring's first take, for
# the designer to retune.
# ---------------------------------------------------------------------------------------------------------------------

def family_of(agent, model):
    """The FAMILY_PLAN key for a flight's agent and model. Any Claude model is the Bell, Gemini or Antigravity the
    Whorl, Codex or GPT the Star, and Herdr, Pi or anything unknown the Pod. The model counts first, as Antigravity
    can run a Claude model."""
    for text in (model, agent):
        t = text.lower() if isinstance(text, str) else ""
        if "claude" in t:
            return "opus"
        if "gemini" in t or "antigravity" in t:
            return "neon"
        if "gpt" in t or "codex" in t:
            return "sol"
    return "pi"


def drop_now(flock, tid):
    """Take a body, its young and its filament off at once, with no unwinding: for a flight that ends unseen."""
    b = flock.bodies.get(tid)
    if b is not None:
        flock._drop(b)


def young_home_now(flock, tid, cid):
    """Take a young off at once, with no return: for a subagent that ends unseen."""
    b = flock.bodies.get(tid)
    for y in list(b.young) if b is not None else ():
        if y.cid == cid:
            flock.pool.free(y.slot)
            flock.pool.free(y.hair)
            b.young.remove(y)


def loop_point(flock, x, y):
    """The loop's point nearest (x, y)."""
    a = flock._loop_angle(x, y)
    return 60.0 * sin(a), flock.loop_y + 52.0 * sin(a) * cos(a)


def fold(flock, rows, now, k):
    """The view opening (k rises to 1) and closing (k falls to 0): each grain rides a short curl between the loop's
    point nearest its body and its place, one after another in its body's own order, so a body streams out of the
    loop and back into it. It brightens as it leaves the loop. rows is flock.rows' output, changed in place."""
    if k >= 1.0 or not rows:
        return rows
    for b in flock.bodies.values():
        x, y = b.place(now)[:2]
        ax, ay = loop_point(flock, x, y)
        spans = [(b.slot, [g[11] for g in b.grains])]
        if b.old is not None:
            spans.append((b.old[0], [g[11] for g in b.old[1]]))
        for yg in b.young:
            spans.append((yg.slot, [0.5 + 0.5 * g[11] for g in yg.grains]))
            spans.append((yg.hair, [0.5 + 0.05 * i for i in range(10)]))
        if b.fil is not None:
            spans.append((b.fil[0], [0.4 + 0.5 * i / b.fil[1] for i in range(b.fil[1])]))
        for start, orders in spans:
            for i, o in enumerate(orders):
                n = (start + i) * 11
                if n + 11 > len(rows):
                    break
                p = k * 1.6 - 0.6 * o
                if p >= 1.0:
                    continue
                if p <= 0.0:
                    rows[n + 2] = 0.0
                    continue
                e = smoother(p)
                sx, sy = rows[n], rows[n + 1]
                cxp, cyp = (sx + ax) / 2 - (ay - sy) * 0.28, (sy + ay) / 2 + (ax - sx) * 0.28
                u = 1.0 - e
                rows[n] = u * u * ax + 2 * u * e * cxp + e * e * sx
                rows[n + 1] = u * u * ay + 2 * u * e * cyp + e * e * sy
                rows[n + 2] *= smooth(p / 0.5)
                rows[n + 3] *= e
    return rows


def pulse_rows(flock, pulses, now, seconds):
    """A strand of light between a body and the loop for each (tid, way, at) in pulses: "out" runs a band from the
    loop to the body, "in" from the body to the loop, over seconds. Along the filament's own hanging curve."""
    out = []
    for tid, way, at in pulses:
        b = flock.bodies.get(tid)
        t = (now - at) / seconds
        if b is None or b.last is None or not 0.0 <= t < 1.0:
            continue
        x, y, _, size, _ = b.last
        lx, ly = loop_point(flock, x, y)
        dx, dy = lx - x, ly - y
        d = math.hypot(dx, dy) or 1.0
        ux, uy = dx / d, dy / d
        p0 = (x + ux * size * 1.05, y + uy * size * 1.05)
        p2 = (lx - ux * 6.0, ly - uy * 6.0)
        p1 = ((p0[0] + p2[0]) / 2 + 0.06 * d * abs(uy) * (1 if ux > 0 else -1), (p0[1] + p2[1]) / 2 + 0.1 * d)
        head = smoother(t)
        head = 1.0 - head if way == "out" else head  # u is 0 at the body and 1 at the loop.
        env = sin(math.pi * t)
        n = 36
        for i in range(n):
            u = (i + 0.5) / n
            v = 1.0 - u
            ends = smooth(u / 0.08) * smooth((1.0 - u) / 0.12)
            a_f = env * (0.1 + 0.9 * exp(-((u - head) / 0.11) ** 2)) * ends
            out.extend((v * v * p0[0] + 2 * v * u * p1[0] + u * u * p2[0],
                        v * v * p0[1] + 2 * v * u * p1[1] + u * u * p2[1], a_f, 0.2, 0.0, 0.0,
                        0.85 * flock.stage.grain_rad, 0.6, 1.0, float(i % 3), 1.0))
    return out
