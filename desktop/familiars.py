"""Flights, direction B: Familiars. The overlay's FlightsState draws it live, through the entry points at the end.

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
import re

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

# Real threads by family: the words of a model or agent name that pick its body. Anything else is the Pod.
FAMILIES = (
    ("bell", ("claude", "opus", "sonnet", "haiku", "fable")),
    ("whorl", ("gemini", "antigravity", "neon")),
    ("star", ("codex", "gpt", "sol")),
    ("pod", ("herdr", "pi")),
)


def _words(text):
    """A name's lower-case words, split at camel case too: "claudeAgent" is "claude" and "agent"."""
    return set(re.split(r"[^a-z0-9]+", re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text or "").lower()))


def plan_for(model):
    """The body plan for a thread's model or agent name, as FAMILIES maps it: "claude-opus-5-5" is the Bell, a
    Gemini or Antigravity model the Whorl, a Codex or GPT model the Star, and Herdr, Pi or anything unknown the Pod."""
    words = _words(model)
    for plan, names in FAMILIES:
        if words.intersection(names):
            return plan
    return "pod"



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


FRONT_RIB = 2  # The bell's rib that faces the key light while it sways: its brightest line.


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
        front = k == FRONT_RIB
        paths.append(Path(rib, (lambda u: 0.55 + 0.45 * smooth(u / 0.3)) if front else
                          (lambda u: 0.45 + 0.4 * smooth(u / 0.3)), PULSE, core=k % 2 == 0, weight=1.5 if front else 1.0))
    def rim(u, inner=1.0, dy=0.0):
        psi = TAU * u
        n = _norm(0.8 * cos(psi), 0.35, 0.8 * sin(psi))
        return (inner * r(rim_a) * cos(psi), y(rim_a) + dy, inner * r(rim_a) * sin(psi)) + n + (1.0,)
    paths.append(Path(rim, lambda u: 1.0, PULSE, weight=1.3, closed=True))
    paths.append(Path(lambda u: rim(u, 0.78, 0.1), lambda u: 0.5, PULSE, core=False, weight=0.8, closed=True))
    for k in range(4):
        psi = TAU * (k + 0.5) / 4 + 0.2
        def arm(u, psi=psi):
            rr = 0.66 * r(rim_a) * (1.0 - 0.55 * u) + 0.1 * sin(math.pi * u)
            a = psi + 0.9 * u  # A slow twist down the arm, so the arms read in depth.
            # Its normal points out from the bell's axis, so the near arms catch the light and the far ones fall dim.
            return (rr * cos(a), y(rim_a) + 0.08 + 1.25 * u, rr * sin(a), cos(a), 0.0, sin(a), u)
        paths.append(Path(arm, lambda u: 0.8 * (1.0 - 0.55 * u), SWAY, core=k % 2 == 0, weight=0.7))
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
    # The outer lip of the first turn is the brightest line; the inner turns step down to half.
    paths.append(Path(keel, lambda t: 0.5 + 0.5 * smooth((t - 0.45) / 0.5), weight=1.3))
    for side in (-1.0, 1.0):
        def flank(t, side=side):
            th, rc, tr = centre(t)
            n = _norm(0.3 * cos(th), 0.3 * sin(th), side)
            return (rc * cos(th), rc * sin(th), side * 0.92 * tr) + n + (t,)
        paths.append(Path(flank, lambda t: 0.35 + 0.35 * smooth(t / 0.6), core=False, weight=0.8))
    ribs = [0.97 - 0.073 * k for k in range(10)]
    for k, t0 in enumerate(ribs):
        def rib(u, t0=t0):
            th, rc, tr = centre(t0)
            ph = -math.pi / 2 + math.pi * u
            n = _norm(cos(ph) * cos(th), cos(ph) * sin(th), sin(ph))
            return ((rc + tr * cos(ph)) * cos(th), (rc + tr * cos(ph)) * sin(th), tr * sin(ph)) + n + (t0,)
        paths.append(Path(rib, lambda u, t0=t0: 0.42 + 0.38 * smooth((t0 - 0.3) / 0.6), core=k % 3 == 0, weight=0.9))
    def mouth(u):
        th, rc, tr = centre(1.0)
        ph = TAU * u
        n = _norm(cos(ph) * cos(th), cos(ph) * sin(th), sin(ph))
        return ((rc + 1.08 * tr * cos(ph)) * cos(th), (rc + 1.08 * tr * cos(ph)) * sin(th), 1.08 * tr * sin(ph)) + n \
            + (1.0,)
    paths.append(Path(mouth, lambda u: 0.85, weight=1.2, closed=True))
    return paths


ARM = 3  # Kinds ARM .. ARM + 4: one per arm of the star, so a wave can run round its arms.


def _star_paths():
    """A domed centre disc and five arms. Each arm is a tapered tube of three rails, a ridge along its back and a
    rail down each flank, so it stays a solid as the star tips and turns and its arms foreshorten. The light picks
    its brightest line: the outer rail of whichever arm faces the upper left."""
    paths = []
    def disc(u, r=0.3, lift=0.0, up=0.55):
        psi = TAU * u
        return (r * cos(psi), lift, r * sin(psi)) + _norm((1.0 - up) * cos(psi), -up, (1.0 - up) * sin(psi)) + (0.0,)
    paths.append(Path(disc, lambda u: 0.85, weight=1.15, closed=True))
    paths.append(Path(lambda u: disc(u, 0.14, -0.09, 0.85), lambda u: 0.6, core=False, weight=0.8, closed=True))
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
                n = _norm(-side * sa * 0.9, -0.45 - 0.55 * up, side * ca * 0.9)
                return (x, 0.1 * u * u - h * up, z) + n + (u,)  # The arms droop a little: a domed back.
            ridge = side == 0.0
            paths.append(Path(rail, (lambda u: 0.8 + 0.2 * (1.0 - u)) if ridge else (lambda u: 0.75 + 0.25 * (1.0 - u)),
                              ARM + k, core=ridge, weight=0.9 if ridge else 1.0))
    return paths


POD_SEAM = math.pi  # Its seam's angle about the long axis: on top, where the key light falls.


def _pod_paths():
    """A closed seed pod with pointed tips: five meridian rails from tip to tip, the seam on top doubled, a hoop at its
    waist, and three short fronds that curl from its tail."""
    half, R = 0.86, 0.6
    def rho(x):
        v = 1.0 - (x / half) ** 2
        return R * (v if v > 0.0 else 0.0) ** 0.92
    paths = []
    rails = [(POD_SEAM - 0.07, True), (POD_SEAM + 0.07, True)] + [(POD_SEAM + TAU * k / 5, False) for k in (1, 2, 3, 4)]
    for k, (psi, seam) in enumerate(rails):
        def meridian(u, psi=psi):
            x = half - 2.0 * half * u
            a = psi + 0.5 * (u - 0.5)  # A slight twist, so its roll reads as a screw.
            y, z = rho(x) * cos(a), rho(x) * sin(a)
            return (x, y, z) + _norm(x / half ** 2, y / R ** 2, z / R ** 2) + (u,)
        paths.append(Path(meridian, (lambda u: 0.55 + 0.45 * smooth(min(u, 1.0 - u) / 0.22)) if seam else
                          (lambda u: 0.45 + 0.35 * smooth(min(u, 1.0 - u) / 0.22)), core=seam or k in (3, 5)))
    def hoop(u):
        psi = TAU * u
        y, z = rho(0.12) * cos(psi), rho(0.12) * sin(psi)
        return (0.12, y, z) + _norm(0.1, cos(psi), sin(psi)) + (0.5,)
    paths.append(Path(hoop, lambda u: 0.6, core=False, weight=0.8, closed=True))
    for k in range(3):
        psi = POD_SEAM + TAU * k / 3 + 0.6
        def frond(u, psi=psi):
            # Integrate a heading that turns faster and faster: a short frond that curls back on itself.
            s, X, Y, steps = 0.62 * u, 0.0, 0.0, 16
            for i in range(steps):
                v = (i + 0.5) / steps * s / 0.62
                h = 0.3 + 3.6 * v ** 1.5
                X, Y = X + cos(h) * s / steps, Y + sin(h) * s / steps
            return (-half - 0.02 - X, Y * cos(psi), Y * sin(psi), 0.0, 0.0, 0.0, u)
        paths.append(Path(frond, lambda u: 0.85 * (1.0 - 0.4 * u), SWAY, core=k == 0, weight=1.0))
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


_REACH = {}


def reach(plan, young=False):
    """A plan's radius in body units: its farthest grain from its centre, so a body never passes it however it turns."""
    if (plan, young) not in _REACH:
        _REACH[(plan, young)] = max(sqrt(g[0] ** 2 + g[1] ** 2 + g[2] ** 2) for g in build(plan, 120, young))
    return _REACH[(plan, young)]


_BIRTH = {}


def _birth_order(plan, grains):
    """When each grain arrives as a body is born, 0 to 1: the bell's rim first, then its ribs close toward the crown;
    the others from the centre out; every family's arms, fronds and trailing limbs last. A spiral within each."""
    key = id(grains)
    if key not in _BIRTH:
        out = []
        for g in grains:
            kind, lvl = g[7] // LEVELS, (g[7] % LEVELS + 0.5) / LEVELS
            ang = math.atan2(g[2], g[0]) / TAU + 0.5
            if kind == SWAY:
                o = 0.72 + 0.22 * lvl + 0.06 * ang
            elif plan == "bell":
                o = 0.6 * (1.0 - lvl) + 0.1 * ang
            else:
                o = 0.6 * lvl + 0.1 * ang
            out.append(o)
        lo, hi = min(out), max(out)
        _BIRTH[key] = [(o - lo) / ((hi - lo) or 1.0) for o in out]
    return _BIRTH[key]


def _soft_limit(v, lo, hi, w=16.0):
    """v kept inside lo to hi. It eases in over the last w, so a body pushed inward never kinks its path. With no
    room between them, the middle."""
    if lo >= hi:
        return (lo + hi) / 2.0
    if v > hi - w:
        v = hi - w * exp(-(v - hi + w) / w)
    if v < lo + w:
        v = lo + w * exp((v - lo - w) / w)
    return v


# ---------------------------------------------------------------------------------------------------------------------
# The slot pool.
# ---------------------------------------------------------------------------------------------------------------------

class Pool:
    """Slots for every flights grain. A grain keeps its slot while it lives, so the shader's sparkle choice (by instance
    number) never jumps. A grain set takes one run of slots when one fits, else several runs: a tuple of (start,
    count). So the pool never refuses room it has, whatever order bodies and young arrive and leave in."""
    def __init__(self, size=POOL):
        self.size, self.used = size, []  # (start, n) runs in use, kept sorted.

    def _gaps(self):
        at = 0
        for s, m in self.used:
            if s > at:
                yield at, s - at
            at = s + m
        if self.size > at:
            yield at, self.size - at

    def alloc(self, n):
        if self.room() < n:  # Past the budget's floors (many bodies and young): the pool grows, so no one is hidden.
            self.size += n - self.room()
        for start, length in self._gaps():
            if length >= n:
                self.used.append((start, n))
                self.used.sort()
                return start
        runs, need = [], n
        for start, length in list(self._gaps()):
            take = min(length, need)
            runs.append((start, take))
            need -= take
            if not need:
                break
        self.used = sorted(self.used + runs)
        return tuple(runs)

    def free(self, slot):
        if slot is None:
            return
        starts = {slot} if isinstance(slot, int) else {s for s, _ in slot}
        self.used = [(s, m) for s, m in self.used if s not in starts]

    def room(self):
        """The free slots, in all runs."""
        return self.size - self.total()

    def total(self):
        return sum(m for _, m in self.used)


def slot_range(slot, n):
    """The slot numbers a grain set of n holds, in its order."""
    if isinstance(slot, int):
        return range(slot, slot + n)
    return [s + i for s, c in slot for i in range(c)]


# ---------------------------------------------------------------------------------------------------------------------
# Stages and budget.
# ---------------------------------------------------------------------------------------------------------------------

class Stage:
    """Where the orbit sits, in the presence's logical pixels about its centre, how big a body is, how big its name
    is against the fan's names, and whether a whisper-thin trace of the orbit shows (the companion display). tilt
    turns the orbit in the screen's plane; warp below 0 speeds a body through the orbit's ends, so bodies on a flat
    orbit spread evenly along it rather than stack at its ends; box (half width, top, bottom) is the stage's edge, which
    every body and name stays 24 px inside; grains is the most grains a body takes."""
    def __init__(self, rx, ry, cy, size, name_scale, grain_rad=1.0, trace=0, tilt=0.0, warp=0.0, box=None,
                 grains=176, dim=1.0, names=True, stands=False, rings=None, hint=None, name_room=150.0, rooms=None):
        self.rx, self.ry, self.cy, self.size, self.name_scale, self.grain_rad = rx, ry, cy, size, name_scale, grain_rad
        self.trace, self.tilt, self.warp, self.box, self.grains = trace, tilt, warp, box, grains
        self.dim, self.names, self.stands = dim, names, stands  # stands: bodies take STANDS' heights, not size.
        self.rings, self._seats = rings, []  # rings: seats about the loop instead of an orbit (see seat()).
        self.hint = hint  # The "LAST ANSWER" hint's box under the loop, on the main overlay: (half width, top, bottom).
        self.name_room = name_room  # The widest a name draws, in px: a wider one is cut there (see Familiars._cut).
        self.rooms, self._solved = rooms, {}  # ((most threads, name room), ...) on a ring stage, and each room's seats.
        self._boxes, self._rows = [], []  # The seats' boxes so far: bodies and names, and asking rows.
        self._bottoms, self._under = [], None  # Each seat's lowest point (its name's foot), and the rows' top.
        self._next_rank = 0  # The first row under the window that may still have room.

    def use(self, n):
        """Seat n threads: on a ring stage with rooms, the name room for the count, each room with its own seats,
        solved once and kept."""
        if not self.rooms:
            return
        room = next(r for most, r in self.rooms if most is None or n <= most)
        if room != self.name_room:
            self._solved[self.name_room] = (self._seats, self._boxes, self._rows, self._bottoms, self._under,
                                            self._next_rank)
            self.name_room = room
            self._seats, self._boxes, self._rows, self._bottoms, self._under, self._next_rank = self._solved.get(
                room, ([], [], [], [], None, 0))

    def seat(self, k):
        """The k-th seat (x, y) about the loop's centre on a ring stage. Rings fill inside out: (radius, seats) each,
        the last holding the rest, and each opens only when the one inside is full. Seats alternate right and left; each
        takes the place nearest its ring's radius, highest first, where its body, young, asking row and name clear the
        loop by LOOP_CLEAR, the hint by HINT_CLEAR, the window's edges and every earlier seat, so the near seats sit
        beside the loop and the later ones further round below it. Seats never depend on how many are filled, so a
        body keeps its seat as others come and go."""
        while len(self._seats) <= k:
            x, y = self._solve(len(self._seats))
            self._seats += [(x, y), (-x, y)]  # Seats come in mirrored pairs: right, then left.
        return self._seats[k]

    def _solve(self, k):
        hw, top, bottom = self.box
        j = k
        for r, (radius, seats) in enumerate(self.rings):
            if seats is None or j < seats:
                break
            j -= seats
        # Its own angle below the horizontal: the ring's seats pair up right and left, spread from beside the loop
        # down; the first ring starts level with the loop, the outer rings half a step lower, between its seats.
        pairs = (seats or 8) // 2
        want = 90.0 * (j // 2 + (0.0 if r == 0 else 0.5)) / pairs
        side = 1.0
        tall = stands_px(k + 1)  # The body's height when this seat opens.
        group, row = _group_box(tall, side)
        low = group[3] + NAME_GAP + 10.0
        def fits(x, y, below=False):
            """The seat's boxes at (x, y) and its mirror's, if they clear everything: (core and name boxes, rows)."""
            mine = [(x + group[0], y + group[1], x + group[2], y + group[3]),
                    (x - self.name_room / 2.0, y + group[3], x + self.name_room / 2.0, y + low)]
            mine += [(-x1, y0, -x0, y1) for x0, y0, x1, y1 in mine]  # And its mirror on the left.
            # Its asking row runs out on the side away from the loop. Two rows may share room (two bodies seldom ask
            # at once), but a row clears the loop, the hint, the edges and every body and name.
            rbox = (x + row[0], y + row[1], x + row[2], y + row[3])
            rows = [rbox, (-rbox[2], rbox[1], -rbox[0], rbox[3])]
            if _apart(mine) and self._clear(mine, self._boxes + self._rows, below) and self._clear(
                    rows, self._boxes, below):
                return mine, rows
            return None

        best = None
        # Out from the ring's radius, 4 px at a time, near its own angle; then at any angle. Once rows have started
        # under the window, the rings are full: no ring search.
        for turns in ((0, 3, -3, 6, -6, 9, -9, 12, -12, 15, -15, 18, -18, 21, -21),
                      [t * s for t in range(0, 93, 3) for s in (1, -1)]) if self._under is None else ():
            for step in range(100):
                r = radius + 4.0 * step
                for turn in turns:
                    if not 0.0 <= want + turn <= 90.0:
                        continue
                    phi = math.radians(want + turn)
                    x = side * r * cos(phi)
                    y = max(LOOP_TOP - group[1], min(r * sin(phi), bottom - EDGE_CLEAR - low))
                    got = fits(x, y)
                    if got:
                        best = (x, y) + got
                        break
                if best:
                    break
            if best:
                break
        if best is None:
            # Past what the window holds, rows under everything, each offset by half a column from the one above,
            # filled from the middle out: the overlay grows its window down to hold them (see needed_height).
            x0, x1 = min(group[0], -self.name_room / 2.0), max(group[2], row[2], self.name_room / 2.0)
            col, pitch = x1 - x0 + 8.0, low - group[1] + 8.0
            if self._under is None:  # The rows start under the lowest seat the window holds.
                self._under = max(b[3] for b in self._boxes) + 8.0
            first = self._under - group[1]
            rank = self._next_rank  # Rows before it are full. A row's first column always fits the window's width.
            while best is None:
                j = 0
                while best is None and (x := 4.0 - x0 + (j + 0.5 * (rank % 2)) * col) + x1 <= hw - EDGE_CLEAR:
                    got = fits(x, first + rank * pitch, below=True)
                    if got:
                        best = (x, first + rank * pitch) + got
                    j += 1
                if best is None:
                    rank += 1
            self._next_rank = rank
        self._boxes = self._boxes + best[2]
        self._rows += best[3]
        self._bottoms += [best[1] + low] * 2
        return best[0], best[1]

    def _clear(self, mine, others, below=False):
        """Whether boxes clear the window's edges (all but its bottom, below), the hint, the loop, and others."""
        hw, top, bottom = self.box
        hx, hy0, hy1 = HINT_BOX
        for x0, y0, x1, y1 in mine:
            if x0 < -hw + EDGE_CLEAR or x1 > hw - EDGE_CLEAR or y0 < top + EDGE_CLEAR or (
                    y1 > bottom - EDGE_CLEAR and not below):
                return False
            if _gap((x0, y0, x1, y1), (-hx, hy0, hx, hy1)) < HINT_CLEAR:
                return False
            if any(_gap((x0, y0, x1, y1), o) < 8.0 for o in others):
                return False
            if any(_gap((x0, y0, x1, y1), (lx, ly, lx, ly)) < LOOP_CLEAR for lx, ly in LOOP_OUTLINE):
                return False
        return True

    def at(self, th, spread=1.0, sides=(1.0, 1.0)):
        """Orbit place for angle th: x, y, and depth z (1 in front, below the loop; -1 behind, above it). spread
        widens the orbit as the count rises; sides narrows its left and right halves, where landed lines need room."""
        th = th + self.warp * sin(2.0 * th)
        x, y = self.rx * spread * sin(th), self.ry * (0.6 + 0.4 * spread * spread) * cos(th)
        x *= sides[0] if x < 0.0 else sides[1]
        if self.tilt:
            c, s = cos(self.tilt), sin(self.tilt)
            x, y = x * c - y * s, x * s + y * c
        return x, self.cy + y, cos(th)


HINT_BOX = (52.0, 41.0, 49.0)  # The main overlay's "LAST ANSWER" hint under the loop: half width, ink top and bottom.


# The main overlay. Its window (740 x 370) starts at the screen's top edge and the loop rests about 67 px below it, so
# nothing sits above the loop. Few sit close and the rings widen with the count: four seats 110 px out (right, left,
# below right, below left), then six at 190 px, then the rest at 270 px, each ring opening only when the one inside
# is full, flattened downward to fit the window. A body stands at STANDS' share of the loop's height and a little
# under the loop's brightness, so the loop stays the hero.
RINGS = ((110.0, 4), (190.0, 6), (270.0, None))  # (radius, seats); the last ring holds the rest.
NAME_ROOMS = ((3, 240.0), (6, 200.0), (None, 150.0))  # The main overlay's name room by thread count: few, wider.
OVERLAY = Stage(rx=290.0, ry=70.0, cy=70.0, size=11.0, name_scale=1.0, grain_rad=1.12, tilt=0.21, warp=-0.3,
                grains=160, box=(370.0, -67.0, 303.0), stands=True, rings=RINGS, dim=0.9, hint=HINT_BOX,
                rooms=NAME_ROOMS)
# The companion stage (logical px; it draws at 2x): bodies 1.6 times the overlay's, on a wide, flat orbit tilted
# 12 degrees, out to about 80 px from its edges. Seated evenly from 30 degrees off its top, none sits straight above
# or below the loop, where the title block and the send fan live.
COMPANION = Stage(rx=300.0, ry=105.0, cy=-12.0, size=17.6, name_scale=0.8, grain_rad=1.22, trace=120, tilt=0.21,
                  box=(385.0, -172.0, 188.0), name_room=300.0)
# The always-on main overlay: the main overlay's place and sizes at 0.6 of its brightness (0.9), with no names.
ALWAYS = Stage(rx=290.0, ry=70.0, cy=70.0, size=11.0, name_scale=1.0, grain_rad=1.12, tilt=0.21, warp=-0.3,
               grains=120, dim=0.54, names=False, box=(370.0, -67.0, 303.0), stands=True, rings=RINGS,
               hint=HINT_BOX, rooms=NAME_ROOMS)
LOOP_BOX = (70.0, 32.0)  # The loop's half extent, grains and all, about its centre.
HINT_CLEAR, LOOP_CLEAR, EDGE_CLEAR = 16.0, 20.0, 20.0  # The least gap from a seat's boxes to the hint, loop, edges.
NAME_FLOOR = 120.0  # The least room a name has, in px, wherever it sits.
NAME_FADE = 32.0  # A lone word wider than its room is cut there and fades out over its last this many px.
NAME_SIZE = 0.85  # API: names letter at this share of the stage's name_scale, so the bodies lead (labels as before).
NAME_LIGHT = 0.75  # Names show at this share of their brightness, except the hovered body's.
SMALL_WORDS = {"of", "the", "a", "an", "and", "for", "to", "on", "in", "from", "with", "its", "their", "this", "that",
               "at", "by", "or", "is", "as", "into", "through"}  # Never the last word shown.
NAME_SPACE = 24.0  # The least gap between two names on one row, in px at name scale 1: more than a word space.
DRIFT = 2.0  # A seated body's slow drift about its seat, in px.
ORBIT = 0.052  # Radians a second round the loop. Every body keeps the same pace, so seats never close up.
LOOP_TOP = -26.0  # The loop's top, about its centre: nothing on a ring stage rises above it.
LOOP_OUTLINE = [(60.0 * sin(TAU * i / 64), 52.0 * sin(TAU * i / 64) * cos(TAU * i / 64)) for i in range(64)]


def _around_loop(p, q, k, pad):
    """The point k (0 to 1) of the way from p to q about the loop's centre. Where the straight way would pass within
    pad of the loop's box, it goes round the box's lower side instead (nothing passes above the loop), on an ellipse
    that holds the box and pad, easing off it at both ends."""
    hx, hy = LOOP_BOX[0] + pad, LOOP_BOX[1] + pad
    if not any(abs(p[0] + (q[0] - p[0]) * i / 16.0) < hx and abs(p[1] + (q[1] - p[1]) * i / 16.0) < hy
               for i in range(17)):
        return p[0] + (q[0] - p[0]) * k, p[1] + (q[1] - p[1]) * k
    A, B = hx * math.sqrt(2.0), hy * math.sqrt(2.0)  # The smallest such ellipse that holds the box.
    tp, rp = math.atan2(p[1] / B, p[0] / A), math.hypot(p[0] / A, p[1] / B)
    tq, rq = math.atan2(q[1] / B, q[0] / A), math.hypot(q[0] / A, q[1] / B)
    d = (tq - tp) % TAU
    if sin(tp + (d - TAU) / 2.0) > sin(tp + d / 2.0):  # The way whose middle is lower: round under the loop.
        d -= TAU
    th = tp + d * k
    r = rp + (rq - rp) * k
    lift = smoother(min(1.0, k / 0.2)) * smoother(min(1.0, (1.0 - k) / 0.2))
    r += max(0.0, 1.0 - r) * lift
    return A * r * cos(th), B * r * sin(th)


def _gap(a, b):
    """The gap between two boxes (x0, y0, x1, y1): 0 or less when they meet."""
    dx = max(a[0] - b[2], b[0] - a[2])
    dy = max(a[1] - b[3], b[1] - a[3])
    return math.hypot(max(dx, 0.0), max(dy, 0.0)) if dx > 0.0 or dy > 0.0 else min(dx, dy)


def _apart(boxes):
    """Whether a seat's boxes and its mirror's (the second half of the list) keep 8 px apart."""
    half = len(boxes) // 2
    return all(_gap(a, b) >= 8.0 for a in boxes[:half] for b in boxes[half:])


def _group_box(tall, side):
    """The boxes about a parent's centre that it with a trail of three young (on side), and its asking row of three,
    can take for any family standing tall px, with DRIFT all round: ((x0, y0, x1, y1), row box)."""
    x0 = y0 = rx = 1e9
    x1 = y1 = ry = -1e9
    for plan in PLANS:
        hw, top, bottom, dcy, dr, height = extent(plan)
        s = tall / height
        out, up = trail_reach(plan, 3, s)
        row = hw + (3.0 + 3.0 * 3.0) / s + 6.0 * YOUNG * hw  # Three young in a row, 3 px apart.
        x0, x1 = min(x0, -max(hw, reach(plan)) * s), max(x1, out)
        rx, ry = min(rx, -row * s), max(ry, row * s)
        y0 = min(y0, -reach(plan) * s, up)
        y1 = max(y1, bottom * s)
    if side < 0:
        x0, x1 = -x1, -x0
    yr_ = YOUNG * max(extent(p)[0] for p in PLANS) * tall / min(extent(p)[5] for p in PLANS)
    row = (0.0, -yr_, ry, yr_) if side > 0 else (rx, -yr_, 0.0, yr_)
    return (x0 - DRIFT, y0 - DRIFT, x1 + DRIFT, y1 + DRIFT), tuple(v + d for v, d in zip(row, (-DRIFT, -DRIFT, DRIFT,
                                                                                               DRIFT)))
YOUNG = 0.45  # A young body's size against its parent's.
NAME_GAP = 8.0  # A name's top below its parent body's bottom, in px.
NAME_MID = 0.85  # A name's brightness at mid depth: 0.7 behind, 1.0 in front.
LOOP_H = 60.0  # The resting loop's height on the main overlay, in px.
# A parent body's height (dome and arms, without its young) against the loop's, by the most threads it shares with.
STANDS = ((3, 0.55), (6, 0.48), (None, 0.40))


def stands_px(n):
    """How tall a parent body stands on the main overlay with n threads: never under 24 px."""
    return max(24.0, next(f for most, f in STANDS if most is None or n <= most) * LOOP_H)


_EXTENT = {}


def extent(plan):
    """A plan's body at rest, per unit of its size: (half width, top, bottom, dome centre y, dome radius, height). The
    height is what it stands: its height, or three quarters of its width when it lies wider (the pod, the star). The
    dome is the bell's head without its arms, and the whole body for the others."""
    if plan not in _EXTENT:
        grains = build(plan, 400)
        b = Body("x", "x", plan, 0.0, None, 0.9, None, 7)
        box, dome = [1e9, -1e9, 1e9, -1e9], [1e9, -1e9, 1e9, -1e9]
        for k in range(40):
            b.phase = 0.7 * k
            m0, m1 = b.pose(0.0, 100.0, 50.0, 1.0)
            for g in grains:
                m = m1 if g[8] else m0
                x, y = m[0] * g[0] + m[1] * g[1] + m[2] * g[2], m[3] * g[0] + m[4] * g[1] + m[5] * g[2]
                for bb in (box, dome) if plan != "bell" or g[7] // LEVELS != SWAY else (box,):
                    bb[:] = min(bb[0], x), max(bb[1], x), min(bb[2], y), max(bb[3], y)
        hw = max(-box[0], box[1])
        _EXTENT[plan] = (hw, box[2], box[3], (dome[2] + dome[3]) / 2,
                         max(dome[1] - dome[0], dome[3] - dome[2]) / 2, max(box[3] - box[2], 1.5 * hw))
    return _EXTENT[plan]


def count_scale(n):
    """(body size, orbit width) for n threads: bodies shrink and the orbit widens a little as the count rises, so
    many threads still read. No cap: past twelve they stop changing and simply share the ring."""
    k = max(0.0, min(1.0, (n - 3) / 9.0))
    return 1.0 - 0.3 * k, 1.0 + 0.16 * k


def budget(bodies, young, cap=176, fixed=0):
    """Grains per body, per young and per hair for this many on screen. fixed is what else the stage draws (its orbit
    trace and the asking filaments). Everything together stays inside POOL, with room for one body arriving and one crossfading. Fewer
    grains each as the count rises, never a cap on the count."""
    hair = 10 if bodies + young <= 30 else 6
    room = POOL - fixed - hair * young
    b = min(cap, room / (bodies + 0.28 * young + 2.0))  # Two bodies' room spare: one arriving, one crossfading.
    y = int(min(46, max(12, 0.28 * b)))
    b = int(max(24, min(b, (room - young * y) / (bodies + 2.0))))
    return b, y, hair


FIL = 36  # Grains in an asking filament.


# ---------------------------------------------------------------------------------------------------------------------
# Bodies.
# ---------------------------------------------------------------------------------------------------------------------

class Young:
    __slots__ = ("cid", "born", "gone", "place", "speed", "slot", "grains", "hair", "nh", "seed", "box")

    def __init__(self, cid, born, k, seed):
        self.cid, self.born, self.gone, self.seed = cid, born, None, seed
        r = random.Random(seed)
        self.place = None  # Its place in its parent's trail, 0 nearest; step() eases it to its share.
        self.speed = (0.5 + 0.18 * r.random()) * (1 if k % 2 == 0 else -1)
        self.slot = self.hair = None
        self.nh = 0  # Its hair's grains: the budget's count when it took its slots.
        self.grains = None
        self.box = None  # The box its body and hair took on the last frame drawn, so a detail line keeps off it.


class Body:
    def __init__(self, tid, name, family, born, origin, seat, stage, seed):
        self.tid, self.name, self.family, self.plan = tid, name, family, (family if family in PLANS else
                                                                        FAMILY_PLAN.get(family) or plan_for(family))
        self.born, self.origin, self.stage = born, origin, stage
        r = random.Random(seed)
        self.rhythm = 0.88 + 0.24 * r.random()  # Its own pace, so a group never moves in step.
        self.phase = r.uniform(0, 40.0)
        self.rate = 1.0
        self.theta = seat  # Orbit angle now; it eases toward its seat as the set changes.
        self.xy = self.xy_from = self.seat_k = None  # Its ring seat, where it left from, and the seat's number.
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
        self.sides = (1.0, 1.0)  # How far its orbit's left and right halves give way to landed lines (the flock's).
        self.old = None  # (slot, grains, since): the grain set it crossfades out of after a new budget.
        self.fil = None
        self.low = reach(self.plan) * (stage.size if stage else 1.0)  # How far below its centre its body ends.
        self.name_a = 1.0  # Its name's alpha: it fades over 0.3 s while the name would sit on the loop.
        self.name_at = None  # When its name first showed: a body born from a strand holds it back until it is clear.
        # Its way in from its strand or the loop, chosen once at birth (see Familiars._route): "loop" round the loop,
        # a curve's control point (x, y) round seated bodies, or None to travel gathered, small and dim, until it is
        # within a body-width of its seat. "" until it is chosen.
        self.route = ""
        self.gathered = 0.0  # How far it is still held gathered (1 small and dim, 0 unfurled).
        self.name_half = 0.0  # Half the width of its shown text (see Familiars._cut).
        self.full = 0.0  # Half its whole name's width.
        self.half = 0.0  # Half the width its name draws: its shown text, or its room when one word is wider.
        self.shown, self.cut, self.shown_key = name, None, None  # Its shown text, the width a lone word is cut at.
        self.room_w = 150.0  # Its name room's width (see Familiars._rooms).
        self.was, self.was_at = None, 0.0  # Its last shown text (text, half, cut), cross-fading out since was_at.
        self.span = (-1e9, 1e9)  # The stretch its name draws in (see Familiars._cut).
        self.swap = 0.0  # How far a hovered cut name has given way to its detail (see details).
        self.told = False  # Whether details() placed its detail on the last call: only then does a cut name give way.
        self.model, self.doing, self.since = None, None, born  # For the detail line on hover.
        self.ask_p = self.gather_p = self.fil_p = 0.0  # The asking ramps, moved by step().
        self.behind = 0.0  # How far it is dimmed for passing behind the loop.

    # Where it is, how big, and how it is turned. -------------------------------------------------------------------
    def asking(self, now):
        """How far it has turned to the loop and gone still, 0 to 1 (eased over 1.3 s in, 1 s out)."""
        return smoother(self.ask_p)

    def gather(self, now):
        """How far its young have gathered into their row: slower than the body's own turn, so they drift in."""
        return smoother(self.gather_p)

    def _ramp(self, now, dt):
        """Move the asking ramps toward the state now. A ramp moves at a set pace from wherever it is, so a body can
        ask, be answered and ask again any number of times without a jump."""
        on = self.asking_at is not None and now >= self.asking_at and (self.answered_at is None or
                                                                         now < self.answered_at)
        def go(v, up, down, delay=0.0):
            want = 1.0 if on and now >= self.asking_at + delay else 0.0
            return min(want, v + dt / up) if want > v else max(want, v - dt / down)
        self.ask_p = go(self.ask_p, 1.3, 1.0)
        self.gather_p = go(self.gather_p, 2.2, 1.2, 0.2)
        self.fil_p = go(self.fil_p, 0.9, 1.2, 0.5)

    def home(self, now, ahead=0.0):
        """Its seat's place (x, y, z) at now, or ahead seconds later if nothing changes meanwhile."""
        st = self.stage
        if st.rings:  # Its ring seat, eased from the last one, with a slow drift of its own.
            k = smoother((now + ahead - self.seat_at) / 2.6)
            (fx, fy), (sx, sy) = self.xy_from or self.xy, self.xy
            ph = self.phase
            return (fx + (sx - fx) * k + DRIFT * sin(0.13 * ph), fy + (sy - fy) * k + DRIFT * sin(0.17 * ph + 1.0),
                    1.0)
        theta = self.theta
        if ahead:  # The orbit's pace and the seat's own ease, as step() moves them.
            k = smoother((now + ahead - self.seat_at) / 2.6)
            theta = self.seat_from + ORBIT * ahead + (self.seat - self.seat_from) * k
        return st.at(theta, self.spread, self.sides)

    def way(self, now, ahead=0.0):
        """Where it is (x, y, z), its size against its full size, and how far it is held gathered (1 small and dim, 0
        unfurled) at now or ahead seconds later: at its seat, or on its way in from where it was born."""
        ox, oy, oz = self.home(now, ahead)
        t = now + ahead - self.born
        if self.origin is None or t >= 2.7:
            return ox, oy, oz, 1.0, 0.0
        # Born where its strand landed (or at the loop), it glides to its seat, round the loop (never across it) when
        # its way would pass within LOOP_CLEAR of the loop's box, or on a curve round seated bodies.
        st = self.stage
        glide = smoother((t - 0.95) / 1.75)
        unfurl = 0.62 + 0.38 * smoother(t / 1.2)
        r = reach(self.plan) * (stands_px(1) / extent(self.plan)[5] if st.stands else st.size)
        if isinstance(self.route, tuple):  # A curve round seated bodies, through its control point's pull.
            (px, py), (cx, cy) = self.origin, self.route
            u, g = 1.0 - glide, glide
            x, y = u * u * px + 2.0 * u * g * cx + g * g * ox, u * u * py + 2.0 * u * g * cy + g * g * oy
        else:
            x, y = _around_loop(self.origin, (ox, oy), glide, LOOP_CLEAR + r)
        held = 0.0
        if self.route is None:
            # No clear way: it travels gathered, small and dim, and unfurls only within a body-width of its seat.
            held = 1.0 - smoother(1.0 - math.hypot(ox - x, oy - y) / (2.0 * r))
            unfurl *= 1.0 - 0.45 * held
        return x, y, oz * glide, unfurl, held

    def place(self, now):
        """Screen centre (x, y) about the presence, depth z, and size in px per unit of its radius."""
        st = self.stage
        x, y, z, unfurl, self.gathered = self.way(now)
        size = self.size(z, unfurl)
        if st.box is not None:
            # The orbit gives way at the stage's edge: the body and its trail of young stay 24 px inside. Its name never
            # pulls it: the name slides inward under it instead (see name_span).
            hw, top, bottom = st.box
            r = reach(self.plan) * size
            n = sum(1 for y in self.young if y.gone is None)
            side = max(0.0, hw - 24.0 - max(r, trail_reach(self.plan, n, size)[0] if n else 0.0))
            x = _soft_limit(x, -side, side)
            foot = bottom - 24.0 - self.low - NAME_GAP - 14.0 * st.name_scale
            if self.xy is not None and self.xy[1] + DRIFT > foot:  # A seat in the rows under the window, which grows.
                foot = self.xy[1] + DRIFT
            y = _soft_limit(y, top + 24.0 + r, foot)
        return x, y, z, size

    def name_span(self, x, half=None):
        """Where its name draws (left, right) under its body at x: centred, or slid to stay inside its room's stretch
        (24 px inside the stage's edge, and clear of the loop and its neighbours on an orbit). half: another text's
        half width (a changed text's outgoing one), else its own."""
        half = self.half if half is None else half
        lo, hi = self.span
        if hi - lo < 2.0 * half:  # Its stretch is narrower than its name for now: centred, inside the stage.
            x0 = (x if self.stage.rings else (lo + hi) / 2.0) - half
        else:
            x0 = max(lo, min(hi - 2.0 * half, x - half))
        if self.stage.box is not None:
            edge = self.stage.box[0] - 24.0
            x0 = max(-edge, min(edge - 2.0 * half, x0))
        return x0, x0 + 2.0 * half

    def size(self, z, unfurl=1.0):
        """Its size in px per unit of its radius at depth z."""
        if self.stage.stands:  # Its height is the loop's share for the count, whatever its family.
            return stands_px(1) / extent(self.plan)[5] * self.shrink * unfurl
        return self.stage.size * self.shrink * (1.0 + 0.16 * z) * unfurl

    def room(self, x, y, size, pad=0.0):
        """The boxes it takes at (x, y) at size, each pad wider all round: its body, its trail of young (on the side
        away from the loop) and its name."""
        r = reach(self.plan) * size + pad
        boxes = [(x - r, y - r, x + r, y + r)]
        n = sum(1 for yg in self.young if yg.gone is None)
        if n:
            out, up = trail_reach(self.plan, n, size)
            boxes.append((x - pad, y + up - pad, x + out + pad, y + pad) if x >= 0.0 else
                         (x - out - pad, y + up - pad, x + pad, y + pad))
        top = y + extent(self.plan)[2] * size + NAME_GAP
        x0, x1 = self.name_span(x)
        boxes.append((x0 - pad, top - pad, x1 + pad, top + 14.0 * self.stage.name_scale + pad))
        return boxes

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
            if 0.0 <= d < 2.8:  # About 4 degrees toward the gap over a second, then back.
                lean += (1.0 if lx > x else -1.0) * 0.07 * smoother(d / 1.0) * (1.0 - smoother((d - 1.4) / 1.3))
        p = self.plan
        if p == "bell":
            roll = (1 - face) * 0.13 * sin(0.42 * ph) + face * side * 0.42
            pitch = 0.34 + 0.06 * sin(0.31 * ph) * (1 - face)
            # It sways about its axis rather than spinning, so its front rib keeps facing the key light.
            m0 = _mul(_rz(roll + lean), _mul(_rx(pitch), _ry(0.5 * sin(0.19 * ph))))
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
        # The pod lies along its orbit with both tips always in view: it yaws a little but never end on, and rolls only
        # a little about its long axis, so its seam stays on top. Asking, it goes level and still.
        work = 1.0 - face
        yaw = 0.4 * sin(0.17 * ph + 1.0) * work
        roll = 0.45 * sin(0.29 * ph) * work
        tilt = 0.2 * sin(0.23 * ph) * work + lean
        m0 = _mul(_rz(tilt), _mul(_rx(-0.32), _mul(_ry(yaw), _rx(roll))))
        return m0, m0

    def table(self, now):
        """The body's motion table for this frame: per kind and level, (radial scale, dx, dy, dz, glow)."""
        ph, p = self.phase, self.plan
        out = []
        bands = self.band_at(now)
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
                for band in bands:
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
        """Where each travelling light is along the body now (0 crown to 1 tip): a young coming home, and each asking
        breath, which runs down the body's rails and then on down the filament. Two can cross; they add."""
        out = [-0.2 + 1.4 * smoother((now - at) / 1.1) for at in self.bands if 0.0 <= now - at < 1.1]
        if self.asking_at is not None and (self.answered_at is None or now < self.answered_at):
            c = now - self.asking_at - BREATH_LEAD
            if c >= 0.0 and c % BREATH < 1.0:
                out.append(-0.2 + 1.4 * smoother(c % BREATH / 1.0))
        return out


def young_trail(plan, place, s, side=1.0):
    """Where a working young sits about its parent's centre, (x, y) in px, at its place in the trail (0 nearest, eased
    between whole places) for a parent of size s: on the side away from the loop, each one further out and a little
    higher than the last, in a zigzag, from just over the parent's mid-height up. side runs from -1 (left) to 1; in
    between, the trail swings over the parent's top."""
    hw, top, bottom, dcy, dr, _ = extent(plan)
    yw = YOUNG * hw * s
    x = hw * s + 4.0 + yw + place * (2.0 * yw + 6.0)
    y = -hw * s * (0.1 + 0.12 * place + 0.22 * (0.5 - 0.5 * cos(math.pi * place)))
    if side != 1.0:
        dy0 = dcy * s
        phi, r = math.atan2(x, dy0 - y) * side, math.hypot(x, y - dy0)
        x, y = r * sin(phi), dy0 - r * cos(phi)
    return x, y


def trail_reach(plan, n, s):
    """How far a trail of n young reaches out from its parent's centre, and how high (px, negative up)."""
    hw, top, bottom = extent(plan)[:3]
    yr = YOUNG * max(hw, (bottom - top) / 2.0) * s
    spots = [young_trail(plan, k, s) for k in range(n)] or [(0.0, 0.0)]
    return max(x for x, _ in spots) + yr + 2.0, min(y for _, y in spots) - yr - 2.0  # 2 px of drift.


def to_loop_yaw(theta, x):
    """How far the pod turns its heading (theta) to point its nose at the loop: a quarter turn inward."""
    return math.pi / 2 if math.sin(theta) >= 0 else -math.pi / 2


# ---------------------------------------------------------------------------------------------------------------------
# The flock: every body, its young, their hairs and the asking filaments, written into the pool as dust rows.
# ---------------------------------------------------------------------------------------------------------------------

class Familiars:
    def __init__(self, stage=OVERLAY, loop_y=0.0, measure=None, gid0=0, measure_label=None):
        """measure(name) is a name's width in px in the stage's lettering, and measure_label(text) a label's (the
        landed and detail lines); gid0 is the instance number the dust shader gives the pool's first slot (0 when
        flights rows come first among the extra rows)."""
        self.stage, self.loop_y = stage, loop_y
        self.measure = measure or (lambda name: 10.0 * len(name) * stage.name_scale * NAME_SIZE)
        self.measure_label = measure_label or (lambda text: 0.82 * self.measure(text))
        # The shader makes about one grain in eight a sparkle by its instance number and draws it 2.25 times as bright.
        # On a small body that reads as a lit spot beside the rail, so the pool evens those slots out.
        self.gid0, self.spark_n = gid0, POOL
        self.sparks = [i * 11 + 2 for i in range(POOL) if (((i + gid0) * 2654435761) & 0xFFFFFFFF) % 100 < 12]
        self.pool = Pool()
        self.bodies = {}
        self.order = []
        self.lap_at = []  # When the loop should take a lap of light (the capture hands these to the scene).
        self.landed = {}  # {flight id: Landed}: finished work, shown as quiet lines on the companion stage.
        self.sides, self.landed_t = [1.0, 1.0], None  # The orbit's halves as they give way (see _give), eased.
        self._give_key = self._give_want = None
        self.hovered, self.hover_a = None, 0.0  # The body under the pointer, and its detail line's alpha.
        self._wraps = (None, {})  # The hovered body's wraps, kept while its texts and the lettering hold (see details).
        self.gid0 = gid0
        self.light = False  # Set for the light theme: ink-gold rows.
        self.nb, self.ny, self.nh = budget(1, 0, stage.grains, stage.trace + FIL)
        self.last_t = None
        # The stage's orbit trace holds its slots from the start (shown or not), so the budget always counts it.
        self.trace_slot = self.pool.alloc(stage.trace) if stage.trace else None
        self.trace_from, self.trace_live = (0.0, 0.0), False
        self.name_cuts = []  # Per name from the last names(): the width it is cut at, or None (see names).
        self._rooms_key = None  # The thread list the name rooms were last solved for (see _cut).

    # Events. --------------------------------------------------------------------------------------------------------
    def add(self, tid, name, family, at, origin=None, seat=None, later=False):
        """A new body. later leaves its budget and seating to placed(), so many arrivals at once cost one pass."""
        seed = sum(map(ord, tid)) * 7919 % 100003
        if seat is None:
            seat = self._nearest_seat(origin) if origin is not None else random.Random(seed).uniform(0, TAU)
        b = Body(tid, name, family, at, origin, seat, self.stage, seed)
        b.name_half = self.measure(name) / 2.0
        if not later:
            self._rebudget(at, coming=1)  # Make room first: the others shrink to the new count's share.
        self.bodies[tid] = b
        self.order.append(tid)
        if not later:
            self.placed(at)
        return b

    def needed_height(self):
        """API: the window height in px the stage needs for the bodies here now: its own (370 on the main overlay), or
        more once a seat lies in the rows under it, so the overlay can grow its window downward. None with no box."""
        st = self.stage
        if st.box is None:
            return None
        hw, top, bottom = st.box
        feet = []
        for b in self.bodies.values() if st.rings else ():
            if b.finish_at is None and b.seat_k is not None:
                feet.append(st._bottoms[b.seat_k] + EDGE_CLEAR)  # Seated for the count now (see _respace).
            elif b.xy is not None:  # Unwinding: its seat may be from an earlier room, so its own place holds the window.
                feet.append(b.xy[1] + b.low + NAME_GAP + 10.0 + EDGE_CLEAR)
        return max([bottom] + feet) - top

    def placed(self, now):
        """The budget and the seats for every body now here."""
        self._rebudget(now)
        self._respace(now)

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
        b = self.bodies[tid]
        b.asking_at, b.answered_at = at, None  # A body can ask again after an answer.
        if b.fil is None:
            self._rebudget(at)  # Its filament's grains are counted before it draws them.

    def answered(self, tid, at):
        self.bodies[tid].answered_at = at

    def attend(self, tid, at):
        self.bodies[tid].attend.append(at)

    def finish(self, tid, at):
        b = self.bodies[tid]
        if self.hovered == tid:  # A finishing body is no longer pointed at: its detail goes.
            self.hovered = None
        live = [y for y in b.young if y.gone is None]
        for k, y in enumerate(live):
            y.gone = at + 0.12 * k
        b.finish_at = at + (0.9 if live else 0.0)
        if b.asking_at is not None and b.answered_at is None:
            b.answered_at = at
        x = b.last[0] if b.last else self.stage.at(b.theta)[0]
        for o in self.bodies.values():
            if o is not b and o.finish_at is None:
                o.lean.append((b.finish_at + 0.4, x))
        self.lap_at.append(b.finish_at + 0.5 * UNWIND + 0.8 * FLIGHT)  # As about half its grains have landed.
        self.land(tid, b.name, b.finish_at + UNWIND + FLIGHT)  # Its line arrives once it has poured in.

    # Layout. --------------------------------------------------------------------------------------------------------
    def _nearest_seat(self, origin):
        st = self.stage
        best = min(range(72), key=lambda k: (st.at(TAU * k / 72)[0] - origin[0]) ** 2 +
                   (st.at(TAU * k / 72)[1] - origin[1]) ** 2)
        return TAU * best / 72

    def _respace(self, now, without=None):
        """Seats evenly round the orbit, in arrival order; a new arrival takes the widest gap."""
        live = [self.bodies[t] for t in self.order if self.bodies[t].finish_at is None and self.bodies[t] is not without]
        if self.stage.rings:
            self.stage.use(len(live))  # The name room for the count, and its seats.
            # A body keeps its seat. A new one takes the first free seat; when one frees, the outermost body glides
            # in to fill it, so the rings stay filled from the inside out.
            taken = {b.seat_k: b for b in live if b.seat_k is not None}
            for b in live:
                if b.seat_k is None:
                    b.seat_k = next(i for i in range(len(live) + 1) if i not in taken)
                    taken[b.seat_k] = b
            while taken:
                free = next(i for i in range(len(live) + 1) if i not in taken)
                last = max(taken)
                if free > last:
                    break
                b = taken.pop(last)
                b.seat_k = free
                taken[free] = b
            for b in live:
                seat = self.stage.seat(b.seat_k)
                if b.xy != seat:
                    b.xy_from = b.last[:2] if b.last else seat
                    b.xy, b.seat_at = seat, now
            return
        if len(live) <= 1:
            return
        base = live[0].theta
        for k, b in enumerate(live):
            want = base + TAU * k / len(live)
            b.seat_from = b.theta
            b.seat = b.theta + ((want - b.theta + math.pi) % TAU - math.pi)
            b.seat_at = now

    def _rebudget(self, now, coming=0):
        """Set the grain counts for what is on screen now (and coming more bodies), and give a new body its slots.
        _settle then brings the others to the new count, one at a time."""
        self._free_old(now)
        live = [b for b in self.bodies.values() if b.finish_at is None]
        asking = sum(1 for b in live if b.fil is not None or (b.asking_at is not None and b.answered_at is None))
        self.nb, self.ny, self.nh = budget(len(live) + coming, sum(1 for b in live for y in b.young if y.gone is None),
                                           self.stage.grains, self.stage.trace + FIL * (asking + 1))
        for b in self.bodies.values():
            if b.slot is None:
                b.grains = build(b.plan, self.nb)
                b.slot = self._take(self.nb)
        self._settle(now)

    def _settle(self, now):
        """One body at a time crossfades to the budget's count (any body over it; one under it only past a margin, so
        counts do not churn): the old set fades out in its own slots as the new set fades in, so no grain pops and no
        slot changes hands while lit. The budget leaves room for that. Then any young still waiting takes its slots."""
        self._free_old(now)
        nb, ny, nh = self.nb, self.ny, self.nh
        for b in self.bodies.values():  # A body not yet drawn has not been seen: it takes the count at once.
            if (b.last is None and b.slot is not None and len(b.grains) != nb
                    and self.pool.room() + len(b.grains) >= nb):
                self.pool.free(b.slot)
                b.grains = build(b.plan, nb)
                b.slot = self._take(nb)
        if not any(b.old is not None for b in self.bodies.values()):
            for b in self.bodies.values():
                if b.finish_at is None and b.slot is not None and (len(b.grains) > nb or len(b.grains) < 0.8 * nb):
                    if self.pool.room() + len(b.grains) < nb:
                        continue  # No room to change it yet: it keeps its slots.
                    if self.pool.room() >= nb:
                        b.old = (b.slot, b.grains, now)
                    else:  # No room even for one crossfade (past the budget's floor): it swaps at once.
                        self.pool.free(b.slot)
                    b.grains = build(b.plan, nb)
                    b.slot = self._take(nb)
                    break
        for b in self.bodies.values():  # A body with no slots yet takes them: the pool grows rather than hide it.
            if b.slot is None and b.finish_at is None:
                b.grains = build(b.plan, nb)
                b.slot = self._take(nb)
        for b in self.bodies.values():
            for y in b.young:
                if y.slot is None and y.gone is None:
                    y.grains = build(b.plan, ny, young=True)
                    y.slot, y.hair, y.nh = self._take(ny), self._take(nh), nh
                    y.born = max(y.born, now)  # A young that waited for room buds now, not all at once.

    def _take(self, n):
        """n slots: the pool grows when even the smallest budget overflows it."""
        return self.pool.alloc(n)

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
        for b in self.bodies.values():  # Each event's light has its own window: past it, the event is dropped.
            b.attend = [at for at in b.attend if now - at < 2.6]
            b.lean = [(at, x) for at, x in b.lean if now - at < 2.8]
            b.bands = [at for at in b.bands if now - at < 1.1]
        n = sum(1 for b in self.bodies.values() if b.finish_at is None)
        shrink, spread = count_scale(n)
        if self.stage.stands:
            shrink = stands_px(n) / stands_px(1)
        e = 1.0 - math.exp(-dt / 0.5)
        # The orbit's halves narrow for landed lines at 0.8 a second and widen again at 0.3, arriving exactly, so a
        # new line can wait until they have (see landed_lines).
        self.sides = [w if abs(w - s) <= dt * (0.8 if w < s else 0.3) else s + math.copysign(
            dt * (0.8 if w < s else 0.3), w - s) for s, w in zip(self.sides, self._give(shrink, spread))]
        self._cut()
        for b in self.bodies.values():
            # Eased toward the count's size and width: about a second and a half to settle, never a jump.
            b.sides = tuple(self.sides)
            b.shrink += (shrink - b.shrink) * e
            b.spread += (spread - b.spread) * e
            b._ramp(now, dt)
            if b.fil is not None and b.fil_p <= 0.0 and b.answered_at is not None:  # Answered: its filament has gone.
                self.pool.free(b.fil[0])
                b.fil = None
            ask = b.asking(now)
            fin = 0.0 if b.finish_at is None else smooth((now - b.finish_at) / 1.2)
            b.rate = (1.0 - ask) * (1.0 - 0.6 * fin)  # Asking, it goes still: stillness is the signal.
            b.phase += dt * b.rhythm * b.rate
            orbit = ORBIT
            k = smoother((now - b.seat_at) / 2.6)
            b.seat += orbit * dt
            b.seat_from += orbit * dt
            b.theta = b.seat_from + (b.seat - b.seat_from) * k
            live = [y for y in b.young if y.gone is None]
            for k, y in enumerate(live):
                y.place = k if y.place is None else y.place + (k - y.place) * (1.0 - math.exp(-dt / 0.8))
            if b.origin is not None and b.route == "":
                self._route(b, now)
            at = b.place(now)  # Once per body and frame.
            # Only on its way in does its name hold back: a seated body always shows its name. On its way in, it holds
            # at nothing until its body is drawn at its settled light and size (gathered off its strand, unfurled, not
            # travelling gathered) and clear, then fades in.
            coming = b.origin is not None and now < b.born + 2.7
            want = 0.0 if coming and (b.slot is None or now < b.born + 2.0 or b.gathered > 0.0 or self._on_loop(
                b, now, at)) else 1.0
            if b.name_at is None:
                if b.origin is None or want:  # A body born from a strand shows its name only once it is clear.
                    b.name_at = b.born if b.origin is None else now
                else:
                    b.name_a = 0.0
            if not want:
                b.name_a = 0.0  # On its way in, its name holds at nothing while it is not clear, then fades in.
            b.name_a += max(-dt / 0.3, min(dt / 0.3, want - b.name_a))
            # Hovered, a cut name gives way to its detail, which starts with the whole name; while the detail finds no
            # clear place, the cut name stays.
            want = 1.0 if self.hovered == b.tid and (b.shown != b.name or b.cut is not None) and b.told else 0.0
            b.swap += max(-dt / 0.15, min(dt / 0.15, want - b.swap))
            want = 1.0 if self._behind(b, now, at) else 0.0  # Dimmed while it passes behind the loop.
            b.behind += max(-dt / 0.5, min(dt / 0.5, want - b.behind))
        self._settle(now)
        want = 1.0 if self.hovered in self.bodies else 0.0
        self.hover_a += max(-dt / 0.25, min(dt / 0.25, want - self.hover_a))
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

    def _cut(self):
        """Each body's name room: the stretch (b.span) its name draws in now, its room's width (b.room_w), its shown
        text, and the half width it draws at (b.half). The room is solved only when the thread list changes (a thread
        arrives, leaves, lands or is renamed), never from motion, so a name's shown text stays still (see _rooms). A
        changed text cross-fades over 0.4 s (see names)."""
        st = self.stage
        edge = st.box[0] - 24.0 if st.box is not None else 1e9
        full = {b: self.measure(b.name) for b in self.bodies.values()}
        key = (tuple((b.tid, b.name, b.seat_k, round(full[b], 1)) for b in self.bodies.values() if b.finish_at is None),
               tuple(fid for fid, line in self.landed.items() if line.gone is None), st.name_room, self._give_want)
        if key != self._rooms_key:
            self._rooms_key = key
            self._rooms(full)
        spans = self._stretches({b: (b.last[0], b.last[1], b.last[3]) for b in self.bodies.values() if b.last},
                                seated=True)
        for b in self.bodies.values():
            b.span = spans.get(b, (-edge, edge))
            key = (b.name, round(b.room_w), round(full[b], 1))
            if key != b.shown_key:  # Measured again only when the name, its room or its lettering changes.
                was = (b.shown, b.half, b.cut) if b.shown_key is not None and b.full else None
                b.shown_key, b.full = key, full[b] / 2.0
                b.shown, b.cut = self._shown(b.name, full[b], b.room_w)
                b.name_half = self.measure(b.shown) / 2.0 if b.shown != b.name else full[b] / 2.0
                if was and was[0] != b.shown:
                    b.was, b.was_at = was, self.last_t
            b.half = b.name_half if b.cut is None else b.cut / 2.0

    def _rooms(self, full):
        """Each live body's room's width (b.room_w): the narrowest stretch its name has (see _stretches) where the
        bodies will sit: at their seats on the main overlay, and at every point of a full orbit on the stage, at the
        count's size and width and the orbit's give for the landed lines. Never over name_room, never under
        NAME_FLOOR."""
        st = self.stage
        live = [b for b in self.bodies.values() if b.finish_at is None]
        for b in live:
            b.full = full[b] / 2.0
        if st.rings:
            places = [{b: st.seat(b.seat_k) + (b.size(1.0),) for b in live if b.seat_k is not None}]
        else:
            shrink, spread = count_scale(len(live))
            sides = self._give_want or (1.0, 1.0)
            places = []
            for i in range(48):
                at = {}
                for b in live:
                    x, y, z = st.at(b.seat + TAU * i / 48.0, spread, sides)
                    at[b] = (x, y, st.size * shrink * (1.0 + 0.16 * z))
                places.append(at)
        narrowest = {}
        for at in places:
            for b, (lo, hi) in self._stretches(at).items():
                narrowest[b] = min(narrowest.get(b, 1e9), hi - lo)
        for b in live:
            b.room_w = min(st.name_room, max(NAME_FLOOR, narrowest.get(b, st.name_room)))

    def _stretches(self, at, seated=False):
        """Where each body's name may draw, (left, right), with the bodies at at ({body: (x, y, size)}): 24 px inside
        the stage's edge. A neighbour whose name shares the row splits the gap, keeping NAME_SPACE between their inks:
        each keeps half, or all a shorter name does not need. On the main overlay, whose seats are solved to hold
        name_room, a name stays centred under its body. On an orbit the stretch also ends 8 px short of the loop when
        the name's row crosses it, and of a neighbour's body that crosses the row, and the name slides within it."""
        st = self.stage
        ns = st.name_scale
        space = NAME_SPACE * ns
        edge = st.box[0] - 24.0 if st.box is not None else 1e9
        room = lambda o: min(o.full, st.name_room / 2.0)
        lx, ly = LOOP_BOX
        out = {}
        for b, (x, y, size) in at.items():
            lo, hi = -edge, edge
            top = y + extent(b.plan)[2] * size + NAME_GAP
            if not st.rings and top - 8.0 < self.loop_y + ly and self.loop_y - ly < top + 14.0 * ns + 8.0:
                lo, hi = (max(lo, lx + 8.0), hi) if x >= 0.0 else (lo, min(hi, -lx - 8.0))  # Its row crosses the loop.
            for o, (ox, oy, osize) in at.items():
                if o is b:
                    continue
                dx, right = abs(ox - x), ox >= x
                if (not seated or o.finish_at is None and o.name_a > 0.01) and abs(
                        oy + extent(o.plan)[2] * osize + NAME_GAP - top) < 14.0 * ns + 8.0:  # Its shown name shares the row.
                    cut = max(0.0, min(max(dx / 2.0, dx - space / 2.0 - room(o)), room(b) + space / 2.0) - space / 2.0)
                    lo, hi = (lo, min(hi, x + cut)) if right else (max(lo, x - cut), hi)
                if not st.rings:
                    r = reach(o.plan) * osize
                    if oy - r < top + 14.0 * ns + 8.0 and top - 8.0 < oy + r:  # Its body crosses the row.
                        lo, hi = (lo, min(hi, ox - r - 8.0)) if right else (max(lo, ox + r + 8.0), hi)
            if st.rings:  # Centred: the room is twice the nearer end.
                d = max(0.0, min(x - lo, hi - x))
                lo, hi = x - d, x + d
            out[b] = (lo, hi) if lo <= hi else ((lo + hi) / 2.0,) * 2
        return out

    def _shown(self, name, full, wide):
        """(shown text, cut width): the whole name if it fits wide; else the whole words that fit, less any small
        words they end on, with no fade and no ellipsis; else, when its first word alone is wider, that word, cut at
        wide (it fades over its last NAME_FADE px)."""
        if full <= wide:
            return name, None
        words = name.split()
        if not words:
            return name, None
        if self.measure(words[0]) > wide:
            return words[0], wide
        n = 1
        while n < len(words) and self.measure(" ".join(words[:n + 1])) <= wide:
            n += 1
        while n > 1 and words[n - 1].lower() in SMALL_WORDS:
            n -= 1
        return " ".join(words[:n]), None

    def _on_loop(self, b, now, at=None):
        """Whether its name or its body would meet the loop or the "LAST ANSWER" hint, or its body is behind the loop:
        then the name fades out. On its way in from its strand or the loop, its name keeps NAME_GAP from those, and
        from every other body, trail of young and name. at is its place now, when the caller has it."""
        x, y, z, size = at = at or b.place(now)
        lx, ly = LOOP_BOX
        top = y + extent(b.plan)[2] * size + NAME_GAP  # Where names() sets it at this size.
        r = reach(b.plan) * size
        x0, x1 = b.name_span(x)
        boxes = [(x0, top, x1, top + 14.0 * self.stage.name_scale), (x - r, y - r, x + r, y + r)]
        keep = [(-lx, self.loop_y - ly, lx, self.loop_y + ly)]
        if self.stage.hint:
            hx, hy0, hy1 = self.stage.hint
            keep.append((-hx, self.loop_y + hy0, hx, self.loop_y + hy1))
        if b.origin is not None and now < b.born + 2.7:  # The way in ends 2.7 s after birth (see Body.way).
            for o in self.bodies.values():
                if o is not b and o.last is not None:
                    keep += o.room(o.last[0], o.last[1], o.last[3])
            return any(_gap(boxes[0], k) < NAME_GAP for k in keep) or any(
                _gap(boxes[1], k) < 0.0 for k in keep) or self._behind(b, now, at)
        return any(_gap(a, k) < 0.0 for a in boxes for k in keep) or self._behind(b, now, at)

    def _route(self, b, now):
        """b's way in, chosen once at its birth: round the loop as before when that is clear, else the shortest curve
        that is, through a control point beside or under the seated bodies. Clear means its body keeps 8 px (the room
        between seats) from every other body, trail of young and name, as they will be on the way, stays inside the
        stage, and never heads in across the loop. With none, it travels gathered, small and dim, and unfurls by its
        seat."""
        st = self.stage
        lx, ly = LOOP_BOX
        pad = LOOP_CLEAR + reach(b.plan) * (stands_px(1) / extent(b.plan)[5] if st.stands else st.size)
        others = [o for o in self.bodies.values() if o is not b]
        b.route = None
        if len(others) > 30:  # ponytail: past 30 others, no search; it travels gathered (a search costs ~150 ms).
            return
        ahead = [b.born - now + a for a in [0.0, 0.5] + [0.95 + 0.1 * k for k in range(18)]]  # From its birth.
        seen = {a: [box for o in others for x, y, z, u, _ in [o.way(now, a)] for box in o.room(x, y, o.size(z, u))]
                for a in ahead}
        x, y, z, u, _ = b.way(now, ahead[-1])
        r = reach(b.plan) * b.size(z, u)
        if any(_gap((x - r, y - r, x + r, y + r), o) < 8.0 for o in seen[ahead[-1]]):
            return  # Its seat itself is not clear yet: no way in is, so it travels gathered.
        (px, py), (qx, qy) = b.origin, b.home(now, 2.7)[:2]
        mx, my = (px + qx) / 2.0, (py + qy) / 2.0
        curves = sorted(((mx + dx, my + dy) for dx in range(-240, 241, 40) for dy in range(-40, 241, 40)),
                        key=lambda c: math.dist((px, py), c) + math.dist(c, (qx, qy)))
        for route in ["loop"] + curves:
            b.route = route
            ok, out = True, 0.0
            for a in ahead:
                x, y, z, u, _ = b.way(now, a)
                r = reach(b.plan) * b.size(z, u)
                if route != "loop":  # A curve never heads in across the loop: inside its box and pad, only out.
                    f = max(abs(x) / (lx + pad), abs(y - self.loop_y) / (ly + pad))
                    if f < 1.0 and f < out - 1e-6:
                        ok = False
                        break
                    out = max(out, f)
                if st.box is not None:
                    hw, top, bottom = st.box
                    if abs(x) + r > hw - 24.0 or y - r < top + 24.0 or (not st.rings and y + r > bottom - 24.0):
                        ok = False
                        break
                # Its grains trail behind it when it moves fast: where it was a little before must be clear too.
                trail = [(x, y)] + [b.way(now, a - lag)[:2] for lag in (0.05, 0.1)]
                if any(_gap((tx - r, ty - r, tx + r, ty + r), o) < 8.0 for tx, ty in trail for o in seen[a]):
                    ok = False
                    break
            if ok:
                return
        b.route = None

    def _behind(self, b, now, at=None):
        """Whether its body is behind the loop and meets it on screen."""
        x, y, z, size = at or b.place(now)
        r = reach(b.plan) * size
        return z < 0.0 and abs(x) < 70.0 + r and abs(y - self.loop_y) < 32.0 + r

    def _drop(self, b):
        if self.hovered == b.tid:
            self.hovered = None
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
        self._rebudget(self.last_t or 0.0)  # Its room goes to the others, and to any body still waiting for slots.

    def _trace(self, now):
        """The orbit's whisper-thin trace: sparse static grains on the ellipse, brighter in front, flowing slowly the
        way the bodies go. It fades in with the first body and out after the last."""
        st, n = self.stage, self.stage.trace
        if not n:
            return None
        live = any(b.finish_at is None for b in self.bodies.values())
        if live != self.trace_live:
            self.trace_live = live
            self.trace_from = (now, self._trace_hide(now) if live else self._trace_show(now))
        show = self._trace_show(now) if live else self._trace_hide(now)
        if show <= 0.0:
            return None
        rows, flow = [], now * 0.052
        for i in range(n):
            th = TAU * (i + 0.5) / n + flow
            x, y, z = st.at(th, self.spread(), self.sides)
            a = show * st.dim * (0.07 + 0.1 * (0.5 + 0.5 * z)) * (0.6 + 0.4 * ((i * 0.618) % 1.0))
            rows.extend((x, y, a, 0.4 * z, 0.0, 0.0, 0.75 * st.grain_rad, 0.4, 1.0, float(i % 3), 1.0))
        return (self.trace_slot, rows)

    def _trace_hide(self, now):
        return self.trace_from[1] * (1.0 - smooth((now - self.trace_from[0]) / 1.5))

    def spread(self):
        return next(iter(self.bodies.values())).spread if self.bodies else 1.0

    def _trace_show(self, now):
        at, from_ = self.trace_from
        return from_ + (1.0 - from_) * smooth((now - at) / 1.5)

    def rows(self, now):
        """Every flights grain as the dust engine's 11-float rows, relative to the presence centre, slot by slot."""
        chunks = []
        trace = self._trace(now)
        if trace is not None:
            chunks.append(trace)
        for b in self.bodies.values():
            chunks += self._body_rows(b, now)
        pieces = []
        for slot, data in chunks:
            if isinstance(slot, int):
                pieces.append((slot, data))
            else:
                k = 0
                for start, count in slot:
                    pieces.append((start, data[k * 11:(k + count) * 11]))
                    k += count
        chunks = sorted(pieces, key=lambda c: c[0])
        out, at = [], 0
        for start, data in chunks:
            if start > at:
                out += ZERO * (start - at)
            out += data
            at = start + len(data) // 11
        if len(out) // 11 > self.spark_n:  # The pool grew past POOL: its new slots take sparkles by the same rule.
            self.sparks += [i * 11 + 2 for i in range(self.spark_n, len(out) // 11)
                            if (((i + self.gid0) * 2654435761) & 0xFFFFFFFF) % 100 < 12]
            self.spark_n = len(out) // 11
        if out:
            for i in self.sparks:  # The rows end at the last slot in use, not at the pool's end.
                if i >= len(out):
                    break
                out[i] *= SPARK_EVEN
            if self.light:
                # The light theme paints each grain as gold ink; its shader reads brightness as opacity, which leaves
                # a dim grain too faint. Ink weight carries the key light instead: every grain gets a firm floor, and
                # a lit grain takes the nearer, deeper ink of the loop's own front.
                for i in range(2, len(out), 11):
                    d = out[i]
                    if d > 0.002:
                        out[i] = 0.5 + 0.75 * d
                        z = out[i + 1] + 0.9 * (d - 0.45)
                        out[i + 1] = -1.0 if z < -1.0 else 1.0 if z > 1.0 else z
        return out

    # One body. ------------------------------------------------------------------------------------------------------
    def _body_rows(self, b, now):
        if b.slot is None:
            return []
        x, y, z, size = b.place(now)
        m0, m1 = b.pose(now, x, y, z)
        table = b.table(now)
        ask = b.asking(now)
        t = now - b.born
        light = LIGHT * self.stage.dim * (0.8 + 0.2 * (0.5 + 0.5 * z)) * (1.0 - 0.45 * smooth(b.behind))
        light *= 1.0 - 0.5 * b.gathered  # Gathered on a way with no clear room, it travels dim.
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
            pts = self._unwind(b, pts, now, x, y)
        b.last = (x, y, z, size, pts)
        chunks.append((b.slot, pts))
        b.low = extent(b.plan)[2] * size  # Its name starts under its own body: the young sit above, never below.
        live = [y for y in b.young if y.gone is None]
        order = {id(y): k for k, y in enumerate(live)}
        for yg in b.young:
            if yg.slot is not None:
                chunks += self._young_rows(b, yg, now, x, y, z, size, m0, table, light, ask, live,
                                           order.get(id(yg), len(live)))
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
            else:
                xv, yv, zv = a0 * px + a1 * py + a2 * pz, a3 * px + a4 * py + a5 * pz, a6 * px + a7 * py + a8 * pz
                L = l0
            q = s / (1.0 - zv * PERSP)
            if nx or ny or nz:
                # The key light from the upper left: each grain is its glow times half, plus half again as much as
                # its rail faces the light. The far side falls to about half; the lit rail is the brightest line.
                lit = nx * L[0] + ny * L[1] + nz * L[2]
                b = glow * (0.5 + 0.5 * lit) if lit > 0.0 else glow * 0.5
            else:
                b = glow * 0.75
            b *= gm * light * (0.86 + 0.14 * zv)
            zn = 0.45 * zv
            ext((bx + xv * q, by + yv * q, b, zn if -1.0 < zn < 1.0 else (1.0 if zn > 0 else -1.0),
                 0.0, 0.0, rad * (0.92 + 0.16 * base), base, 1.0, float(tone), 1.0))
        return out

    def _birth(self, b, pts, t):
        """The strand lands and the body gathers from it: the grains run up the strand behind its tip and spiral into
        place in the body's own order (the bell's rim first, then its ribs close, its arms drop last). Each grain
        fades up only as it travels, so nothing gathers into a ball at the tip."""
        ox, oy = b.origin
        back = b.back if hasattr(b, "back") else (-1.0, 0.0)
        order = _birth_order(b.plan, b.grains)
        out = list(pts)
        for i, o in enumerate(order):
            k = (t - 0.1 - 1.15 * o) / 0.8
            if k >= 1.0:
                continue
            n = i * 11
            if k <= 0.0:
                out[n + 2] = 0.0
                continue
            e = smoother(k)
            sx = ox + back[0] * (6.0 + 22.0 * o)  # It comes off the strand, each grain from its own place along it.
            sy = oy + back[1] * (6.0 + 22.0 * o)
            tx, ty = pts[n], pts[n + 1]
            cxp, cyp = (sx + tx) / 2 - (ty - sy) * 0.35, (sy + ty) / 2 + (tx - sx) * 0.35  # A curl: they spiral in.
            u = 1.0 - e
            out[n] = u * u * sx + 2 * u * e * cxp + e * e * tx
            out[n + 1] = u * u * sy + 2 * u * e * cyp + e * e * ty
            out[n + 2] = pts[n + 2] * smooth(k / 0.6)
        return out

    def _unwind(self, b, pts, now, x, y):
        """Grain by grain along its own paths, the body leaves for the loop: each grain flies a curved eased way to
        a place on the loop, rides the loop's own flow there and fades into it."""
        T = now - b.finish_at
        if T <= 0.0:
            return pts
        out = list(pts)
        if b.home_a is None:  # Where on the loop it lands: fixed once, at the loop's point nearest the body.
            b.home_a = self._loop_angle(x, y)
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

    def tether(self, b, x, y, size):
        """(p0, p1, p2): the hanging curve from a body at (x, y) to the loop, for its asking filament and its pulses.
        It ends on the loop's lobe on the body's own side, at the point nearest the body that is clear of the hint by
        HINT_CLEAR, and it hangs a little, as a hair does; where it would pass within HINT_CLEAR of the hint, it bows
        out round it, away from the loop's middle."""
        side = 1.0 if x >= 0.0 else -1.0
        hint = self.stage.hint
        hx, hy0, hy1 = hint or (0.0, 0.0, 0.0)
        zone = (-hx - HINT_CLEAR, self.loop_y + hy0 - HINT_CLEAR, hx + HINT_CLEAR, self.loop_y + hy1 + HINT_CLEAR)
        best, lx, ly = 1e18, side * 60.0, self.loop_y
        for k in range(48):
            a = math.pi * (k + 0.5) / 48  # One lobe: x = 60 sin a keeps the body's sign.
            px, py = side * 60.0 * sin(a), self.loop_y + 52.0 * sin(a) * cos(a)
            d = math.hypot(px - x, py - y) or 1.0
            ex, ey = px + (x - px) * 9.0 / d, py + (y - py) * 9.0 / d  # The tether's end, just off the loop.
            if hint and zone[0] < ex < zone[2] and zone[1] < ey < zone[3]:
                continue
            if d < best:
                best, lx, ly = d, px, py
        dx, dy = lx - x, ly - y
        d = math.hypot(dx, dy) or 1.0
        ux, uy = dx / d, dy / d
        p0 = (x + ux * size * 1.05, y + uy * size * 1.05)
        p2 = (lx - ux * 6.0, ly - uy * 6.0)
        p1 = [(p0[0] + p2[0]) / 2 + 0.06 * d * abs(uy) * side, (p0[1] + p2[1]) / 2 + 0.1 * d]
        for _ in range(24 if hint else 0):
            if not any(zone[0] < v * v * p0[0] + 2 * v * u * p1[0] + u * u * p2[0] < zone[2] and
                       zone[1] < v * v * p0[1] + 2 * v * u * p1[1] + u * u * p2[1] < zone[3]
                       for u, v in ((i / 16.0, 1.0 - i / 16.0) for i in range(17))):
                break
            p1[0] += side * 6.0
        return p0, tuple(p1), p2

    def _loop_angle(self, x, y):
        """The loop parameter a (x = 60 sin a, y = 52 sin a cos a) of the loop's point nearest (x, y)."""
        best, ba = 1e18, 0.0
        for k in range(96):
            a = TAU * k / 96
            d = (60 * sin(a) - x) ** 2 + (self.loop_y + 52 * sin(a) * cos(a) - y) ** 2
            if d < best:
                best, ba = d, a
        return ba

    def _young_rows(self, b, yg, now, bx, by, bz, bsize, m0, table, light, ask, live, k):
        """live is the parent's young still with it, and k this young's place among them (len(live) once it leaves)."""
        t = now - yg.born
        out = []
        bud = smoother(t / 1.35)
        home = 0.0 if yg.gone is None else smoother((now - yg.gone) / 0.85)
        hw, top, bottom, dcy, dr, _ = extent(b.plan)
        s_full = bsize * YOUNG
        dy0 = dcy * bsize  # The dome's centre below the body's.
        place = yg.place if yg.place is not None else k
        # Working, the young trail on the side away from the loop (see young_trail), drifting slowly. A body on the
        # orbit that passes the loop's middle swings its trail over its top to the other side.
        side = 1.0 if bx >= 0.0 else -1.0
        swing = side * smoother(min(1.0, abs(bx) / 40.0))
        drift = 0.08 * hw * bsize * (1.0 - ask)
        ph = TAU * b.phase / 11.0 + 1.7 * place
        ox, oy = young_trail(b.plan, place, bsize, swing)
        ox, oy, oz = ox + drift * sin(ph), oy + drift * sin(0.77 * ph + 1.3), 0.0
        # Asking, they go still in one level row on the same side, at the body's mid-height, 3 px apart.
        g = b.gather(now)
        yw = hw * s_full
        if g > 0.0:
            row_x = side * (hw * bsize + 3.0 + yw + place * (2.0 * yw + 3.0))
            ox, oy = ox + (row_x - ox) * g, oy * (1.0 - g)
        cx, cy = bx + ox, by + oy
        s = s_full * (0.55 + 0.45 * bud) * (1.0 - 0.45 * home)
        m = _mul(_rz(0.3 * sin(0.5 * b.phase + yg.seed)), _mul(_rx(0.4), _ry(0.6 * b.phase + yg.seed)))
        if b.plan == "pod":  # A young pod keeps its tips in view, as its parent does.
            m = _mul(_rz(0.25 * sin(0.5 * b.phase + yg.seed)), _mul(_rx(-0.32), _ry(0.35 * sin(0.4 * b.phase + yg.seed))))
        depth = 0.82 + 0.18 * oz
        pts = self._shape(yg.grains, m, m, table, cx, cy, s, light * depth, self.stage.grain_rad * 0.95)
        # A short curved hair of dust from the one before it in the trail (the parent's rim for the first). It buds
        # off the parent's rim, and goes home the same way.
        dx, dy = cx - bx, cy - (by + dy0)
        d = math.hypot(dx, dy) or 1.0
        ux, uy = dx / d, dy / d
        root = (bx + ux * dr * bsize * 0.9, by + dy0 + uy * dr * bsize * 0.9)
        if place > 0.5:
            px, py = young_trail(b.plan, place - 1.0, bsize, swing)
            if g > 0.0:
                px, py = px + (side * (hw * bsize + 3.0 + yw + (place - 1.0) * (2.0 * yw + 3.0)) - px) * g, py * (1.0 - g)
            qx, qy = cx - (bx + px), cy - (by + py)
            q = math.hypot(qx, qy) or 1.0
            p0 = (bx + px + qx / q * 0.9 * yw, by + py + qy / q * 0.9 * yw)
        else:
            p0 = root
            if g > 0.0:
                p0 = (p0[0] + (bx + side * hw * bsize * 0.9 - p0[0]) * g, p0[1] + (by - p0[1]) * g)
        grown = bud * (1.0 - home)
        p0 = (root[0] + (p0[0] - root[0]) * grown, root[1] + (p0[1] - root[1]) * grown)
        dx, dy = cx - p0[0], cy - p0[1]
        d = math.hypot(dx, dy) or 1.0
        ux, uy = dx / d, dy / d
        ry_ = 0.9 * yw
        p2 = (cx - ux * ry_, cy - uy * ry_)
        if bud < 1.0 or home > 0.0:
            # It buds off the parent's rim where the hair starts, and goes home the same way: never across the parent.
            pts = list(pts)
            for i in range(len(pts) // 11):
                n = i * 11
                o = yg.grains[i][11]
                kk = ease_out((t - 0.4 * o) / 0.8) if home == 0.0 else 1.0 - smoother((now - yg.gone - 0.35 - 0.3 * o) / 0.6)
                pts[n] = root[0] + (pts[n] - root[0]) * kk
                pts[n + 1] = root[1] + (pts[n + 1] - root[1]) * kk
                fade = smooth(t / 0.25) if home == 0.0 else 1.0 - smooth((now - yg.gone - 0.75) / 0.3)
                pts[n + 2] *= fade * (0.35 + 0.65 * kk)
        out.append((yg.slot, pts))
        nh = yg.nh
        hair = []
        up = -1.0 if ux > 0 else 1.0  # Its perpendicular that points up the screen.
        # Working, the hairs bow one way and the next, so the trail reads as a soft wave; asking, each bows up a
        # little. A short curve, never a straight leg.
        bow = 0.3 * (1.0 if yg.speed > 0 else -1.0) * (1.0 - g) + 0.5 * up * g
        p1 = ((p0[0] + p2[0]) / 2 - uy * d * bow * 0.5, (p0[1] + p2[1]) / 2 + ux * d * bow * 0.5)
        show = smooth((t - 0.2) / 0.6) * (1.0 - smooth((now - (1e9 if yg.gone is None else yg.gone)) / 0.6))
        span = math.dist(p0, p2)
        a_h = 0.5 * show * min(1.0, span / 8.0) * self.stage.dim
        for i in range(nh):
            u = ((i + 0.5) / nh + now * 0.32 * (1.0 - ask)) % 1.0
            v = 1.0 - u
            hx = v * v * p0[0] + 2 * v * u * p1[0] + u * u * p2[0]
            hy = v * v * p0[1] + 2 * v * u * p1[1] + u * u * p2[1]
            hair.extend((hx, hy, a_h * sin(math.pi * u) ** 1.5, 0.0, 0.0, 0.0, 0.8 * self.stage.grain_rad, 0.5,
                         1.0, float(i % 3), 1.0))
        out.append((yg.hair, hair))
        yr = max(hw, (bottom - top) / 2.0) * s  # Its body's reach, turned any way, and its hair's curve.
        yg.box = (min(cx - yr, p0[0], p1[0]), min(cy - yr, p0[1], p1[1]), max(cx + yr, p0[0], p1[0]),
                  max(cy + yr, p0[1], p1[1]))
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
        grow = smoother(b.fil_p)
        if grow <= 0.0 or b.asking_at is None:
            return None
        p0, p1, p2 = self.tether(b, x, y, size)
        n = FIL
        if b.fil is None:
            b.fil = (self._take(n), n)  # Counted in the budget since the ask.
        c = (now - b.asking_at - BREATH_LEAD) % BREATH
        head = -0.25 + 1.5 * smoother((c - 0.75) / 1.45)  # It takes over from the band down the body.
        rows = []
        for i in range(n):
            u = (i + 0.5) / n
            v = 1.0 - u
            fx = v * v * p0[0] + 2 * v * u * p1[0] + u * u * p2[0]
            fy = v * v * p0[1] + 2 * v * u * p1[1] + u * u * p2[1]
            reach_ = smooth((grow * 1.5 - u) / 0.5)
            ends = smooth(u / 0.08) * smooth((1.0 - u) / 0.12)
            a_f = (0.2 + 0.75 * grow * exp(-((u - head) / 0.11) ** 2)) * reach_ * ends
            rows.extend((fx, fy, a_f, 0.2, 0.0, 0.0, 0.85 * self.stage.grain_rad, 0.6, 1.0, float(i % 3), 1.0))
        return (b.fil[0], rows)

    # Names. ---------------------------------------------------------------------------------------------------------
    def names(self, now):
        """(name, x, top y, alpha, reveal seconds, anchor) per body: centred below its own body, NAME_GAP under it,
        or slid inward to stay 24 px inside the stage. A seated body always shows its name; one on its way in holds it
        while it is not clear, then fades it in over 0.3 s. It dissolves as its body unwinds. The always-on view shows
        no names.

        API: the name is the text it shows: the whole name, or the whole words that fit its room (see _shown), centred
        under its body, with no fade and no ellipsis. Body.name_half is half that text's width. Only when its first word
        alone is wider than the room is the text that word, cut: then name_cuts[i] is the cut width in px (else None),
        x is the word's middle, so its ink starts at x minus half its width; draw it only to that start plus the cut
        width, fading out over the last NAME_FADE px."""
        self.name_cuts = []
        out = []
        if not self.stage.names:
            return out
        for b in self.bodies.values():
            if b.last is None:
                continue
            x, y, z, size, _ = b.last
            # A body born from a send strand takes over its name: the name rides under the body from the first frame,
            # held back while it or the body meets the loop or the hint, and reveals once it is clear.
            if b.name_at is None:
                continue
            reveal = now - b.name_at
            a = (NAME_MID - 0.15 + 0.3 * (0.5 + 0.5 * z)) * b.name_a * max(0.0, 1.0 - 2.0 * b.swap)  # Out, then the detail in.
            a *= NAME_LIGHT + (1.0 - NAME_LIGHT) * (self.hover_a if self.hovered == b.tid else 0.0)  # Hovered: full.
            if b.finish_at is not None:
                a *= 1.0 - smooth((now - b.finish_at) / 0.6)
            k = 1.0 if b.was is None else smooth((now - b.was_at) / 0.4)  # A changed text cross-fades.
            if k < 1.0:
                text, half, cut = b.was
                x0, _ = b.name_span(x, half)
                if a * (1.0 - k) > 0.01:
                    out.append((text, x0 + (half if cut is None else self.measure(text) / 2.0), y + b.low + NAME_GAP,
                                a * (1.0 - k), -1.0, "c"))
                    self.name_cuts.append(cut)
            else:
                b.was = None
            if a * k > 0.01:
                x0, _ = b.name_span(x)
                out.append((b.shown, x0 + b.name_half, y + b.low + NAME_GAP, a * k, reveal if k >= 1.0 else -1.0, "c"))
                self.name_cuts.append(b.cut)
        return out


    # The companion stage's landed lines, and the hover detail line. --------------------------------------------------
    def land(self, fid, name, at):
        """API: flight fid has landed at time at: its line shows until unland(fid), whatever the count. Landing again
        renames it in place."""
        line = self.landed.get(fid)
        if line is None:
            cols = [sum(1 for o in self.landed.values() if o.col == c) for c in (0, 1)]
            # The left column first: the tilted orbit leaves the lower left free, and dips into the lower right.
            self.landed[fid] = Landed(name, at, 0 if cols[0] < cols[1] + 5 else 1)
        else:
            line.name, line.at, line.gone, line.w = name, at, None, None

    def unland(self, fid):
        """API: flight fid has left the feed: its line fades out, and the lines over it close up."""
        line = self.landed.get(fid)
        if line is not None and line.gone is None:
            line.gone = self.last_t if self.last_t is not None else line.at

    def landed_lines(self, now):
        """(text, x, centre y, alpha, reveal seconds, anchor) per landed flight on the companion stage: its name once
        and how long ago, in the stage's small caps at LANDED_SCALE, quiet. Every line shows, in two columns at the
        stage's left and right edges, each newest at the bottom; the right one takes a line once the left holds five
        more. The orbit's halves give way to the
        columns (see _give), so no body, young, name or detail line ever meets them, and a line shows only once the
        orbit has made its room."""
        st = self.stage
        dt = 0.0 if self.landed_t is None else max(0.0, min(0.1, now - self.landed_t))
        self.landed_t = now
        for fid, line in list(self.landed.items()):
            if line.gone is not None and now > line.gone + 0.5:
                del self.landed[fid]
        if st.box is None or not st.names:
            return []
        hw, top, bottom = st.box
        # The orbit has made room for the columns as they are now: solved for them, and arrived.
        ready = self._give_key is not None and self._give_key[0] == self.landed_boxes() and list(
            self.sides) == list(self._give_want)
        out = []
        for col, lines in enumerate(self._columns()):
            pitch = self._pitch(len(lines))
            for k, line in enumerate(reversed(lines)):  # Newest at the bottom.
                want = bottom - 32.0 - pitch * k
                line.y = want if line.y is None else line.y + (want - line.y) * (1.0 - math.exp(-dt / 0.15))
                if line.shown is None and ready:
                    line.shown = now
                if line.shown is None or now < line.at:
                    continue
                # 0.7 of a name's brightness at mid depth, so a landed line never competes with a live body's name.
                a = 0.7 * NAME_MID * smooth((now - max(line.at, line.shown)) / 0.5)
                if line.gone is not None:
                    a *= 1.0 - smooth((now - line.gone) / 0.5)
                if a > 0.01:
                    out.append((f"{line.name} \u00b7 {_ago(now - line.at)}", -hw + 24.0 if col == 0 else hw - 24.0,
                                line.y, a, now - max(line.at, line.shown), "l" if col == 0 else "r"))
        return out

    def _columns(self):
        """The landed lines in each column, oldest first."""
        cols = ([], [])
        for line in sorted(self.landed.values(), key=lambda o: o.at):
            cols[line.col].append(line)
        return cols

    def _pitch(self, n):
        """A column's line pitch: LANDED_PITCH, closer only when its n lines would pass the stage's top margin."""
        hw, top, bottom = self.stage.box
        return LANDED_PITCH if n < 2 else min(LANDED_PITCH, (bottom - 32.0 - top - 24.0 - 7.0) / (n - 1))

    def landed_boxes(self):
        """Each column's box (x0, y0, x1, y1) as it is now and is going, or None: its widest line (as wide as an hour's
        "88 min ago"), from its highest line to its lowest, 7 px over and under each line's middle."""
        st = self.stage
        if st.box is None or not st.names or st.rings:  # The main overlay draws no landed lines.
            return (None, None)
        hw, top, bottom = st.box
        boxes = []
        for col, lines in enumerate(self._columns()):
            if not lines:
                boxes.append(None)
                continue
            for line in lines:
                if line.w is None:
                    line.w = LANDED_SCALE * self.measure_label(f"{line.name} \u00b7 88 min ago")
            w = max(line.w for line in lines)
            y0 = min(bottom - 32.0 - self._pitch(len(lines)) * (len(lines) - 1),
                     min(line.y for line in lines if line.y is not None) if any(l.y is not None for l in lines) else 1e9)
            x0 = -hw + 24.0 if col == 0 else hw - 24.0 - w
            boxes.append((round(x0), round(y0 - 7.0), round(x0 + w), round(bottom - 32.0 + 7.0)))
        return tuple(boxes)

    def _give(self, shrink, spread):
        """How far the orbit's left and right halves narrow, 1 (not at all) down to GIVE_MOST, so no body, young or
        name on them comes within LANDED_GAP of a landed column. Solved only when the columns, the count
        or a body's reach changes."""
        boxes = self.landed_boxes()
        live = [b for b in self.bodies.values() if b.finish_at is None]
        key = (boxes, round(shrink, 3), round(spread, 3), tuple(
            (min(b.full, self.stage.name_room / 2.0), len(b.young), b.asking_at is not None and b.answered_at is None)
            for b in live))
        if key != self._give_key:
            self._give_key = key
            self._give_want = tuple(self._give_side(side, box, shrink, spread, live) for side, box in enumerate(boxes))
        return self._give_want

    def _give_side(self, side, box, shrink, spread, live):
        if box is None or not live:
            return 1.0
        st, ns = self.stage, self.stage.name_scale
        x0, y0, x1, y1 = box[0] - LANDED_GAP, box[1] - LANDED_GAP, box[2] + LANDED_GAP, box[3] + LANDED_GAP
        big = st.size * shrink * 1.16  # A body's size in front, its largest: each reach is taken at that size.
        reach_ = []
        for b in live:
            out, up = trail_reach(b.plan, len(b.young), big)  # Its trail reaches further out than its asking row.
            inner = max(min(b.full, st.name_room / 2.0), reach(b.plan) * big)
            reach_.append((inner, max(inner, out), max(reach(b.plan) * big, -up), b.low + NAME_GAP + 14.0 * ns))

        def clear(f):
            sides = (f, 1.0) if side == 0 else (1.0, f)
            for i in range(48):
                x, y, z = st.at(TAU * i / 48, spread, sides)
                if (x < 0.0) != (side == 0):
                    continue
                for inner, outer, up, low in reach_:
                    bx0, bx1 = (x - outer, x + inner) if x < 0.0 else (x - inner, x + outer)
                    if bx0 < x1 and x0 < bx1 and y - up < y1 and y0 < y + low:
                        return False
            return True

        if clear(1.0):
            return 1.0
        if not clear(GIVE_MOST):
            return GIVE_MOST
        lo, hi = GIVE_MOST, 1.0
        for _ in range(7):
            mid = (lo + hi) / 2.0
            lo, hi = (mid, hi) if clear(mid) else (lo, mid)
        return lo

    def hover(self, tid):
        """The body under the pointer (its tid), or None."""
        if tid != self.hovered and (old := self.bodies.get(self.hovered)) is not None:
            old.told = False  # Hovered again, it finds its place afresh.
        self.hovered = tid

    def clear_wraps(self):
        """The lettering changed: the hovered body's kept wraps are worked out again."""
        self._wraps = (None, {})

    def detail(self, tid, model=None, doing=None, since=None):
        """What the detail line says for a thread: its model, what it is doing now, and when it started."""
        b = self.bodies.get(tid)
        if b is not None:
            b.model, b.doing = model, doing
            if since is not None:
                b.since = since

    def details(self, now):
        """(text, x, y, alpha, reveal seconds, anchor) per line for the hovered body: a small line under its name (model,
        how long it has run, how many subagents, and what it is doing). It grows away from the loop: for a body left of
        the loop it ends under its name's right end, for one right of it it starts under its name's left end, and under
        the loop it is centred. It wraps between words at DETAIL_WIDE onto a second line, keeps 24 px inside the stage,
        keeps 16 px off the loop's box, the "LAST ANSWER" hint and the landed columns, and slides toward the loop only
        when the stage's edge leaves it no room. It drops words from its end rather than meet any of those or a
        neighbour's name or body, and shows nothing if even its first word would. x is a line's right end ("r"), left end ("l") or middle ("c"); y is
        a centred line's top, or a left or right anchored line's middle."""
        b = self.bodies.get(self.hovered)
        if b is None:
            return []
        b.told = False  # Until a place is found below.
        if b.last is None or b.finish_at is not None or self.hover_a <= 0.01 or not self.stage.names:
            return []
        st = self.stage
        ns = st.name_scale
        x, y = b.last[0], b.last[1]
        cut = b.shown != b.name or b.cut is not None
        top = y + b.low + NAME_GAP + (0.0 if cut else 16.0 * ns)  # A cut name's detail takes its place, whole.
        young = sum(1 for yg in b.young if yg.gone is None)
        meta = [w for w in (model_label(b.model), _ago(now - b.since, short=True),  # The model line.
                            f"{young} subagent{'' if young == 1 else 's'}" if young else None) if w]
        lx, ly = LOOP_BOX
        others = [(-lx - 16.0, self.loop_y - ly - 16.0, lx + 16.0, self.loop_y + ly + 16.0)]  # The loop, and 16 px.
        if st.hint:
            hx, hy0, hy1 = st.hint
            others.append((-hx - 16.0, self.loop_y + hy0 - 16.0, hx + 16.0, self.loop_y + hy1 + 16.0))
        others += [(c[0] - LANDED_GAP, c[1] - LANDED_GAP, c[2] + LANDED_GAP, c[3] + LANDED_GAP)
                   for c in self.landed_boxes() if c]  # The landed columns, and 16 px.
        g = 8.0 * ns  # Every body, young, hair and name: 8 px at name scale 1.
        for o in self.bodies.values():
            if o.last is None:
                continue
            others += [(y0[0] - g, y0[1] - g, y0[2] + g, y0[3] + g) for y0 in (yg.box for yg in o.young
                                                                                if yg.slot is not None) if y0]
            if o is not b:
                ox, oy = o.last[0], o.last[1]
                r = reach(o.plan) * o.last[3] + g
                others.append((ox - r, oy - r, ox + r, oy + r))  # Its body.
                if o.name_a > 0.01:
                    ot = oy + o.low + NAME_GAP
                    ox0, ox1 = o.name_span(ox)
                    others.append((ox0 - g, ot - g, ox1 + g, ot + 14.0 * ns + g))
        edge = st.box[0] - 24.0 if st.box else 1e9  # 24 px inside the stage's edge.
        # Its places, in order: growing away from the loop (ending under its name's right end left of the loop,
        # starting under its left end right of it, centred under the loop), then the other ways.
        own = "c" if abs(x) < lx else "r" if x < 0.0 else "l"
        anchors = [own] + [a for a in ("l", "r", "c") if a != own]
        n0, n1 = b.name_span(x)

        def spot(anchor):
            at = n1 if anchor == "r" else n0 if anchor == "l" else (n0 + n1) / 2.0
            return max(-edge, min(edge, at))

        def room(anchor, at):
            return min(DETAIL_WIDE, at + edge if anchor == "r" else edge - at if anchor == "l" else 2.0 * (edge - abs(at)))
        widths = {}

        def measure(text):  # Each text measured once a call.
            if text not in widths:
                widths[text] = self.measure_label(text)
            return widths[text]
        joined = lambda ws: measure(" \u00b7 ".join(ws))
        splits = list(dict.fromkeys([min(DETAIL_WIDE, max(joined(meta[:i]), joined(meta[i:])))
                                     for i in range(1, len(meta))]))  # Each break of the model line into two.
        metas = {}  # The model line's wrap per width, once a call.
        head = b.name.split() if cut else []  # A cut name shows whole, first.
        sig = (b.tid, b.name, b.shown, b.cut, b.doing, edge, ns, self.measure(b.name), self.measure_label(b.name),
               self.measure_label(b.doing) if b.doing else None)
        if self._wraps[0] != sig or self._wraps[1].get("intervals", 0) > 512:  # Its wraps hold while its texts, the
            self._wraps = (sig, {})  # stage and the lettering do (see clear_wraps); past 512 they are worked out again.
        kept = self._wraps[1]

        def wrapped(text, wide, most, first=False):
            """(lines, the widest piece that fit): _wrap of text at wide in at most `most` lines (first: _letters'
            first lines of one word), kept across frames. An answer holds for every width from the widest piece that
            fit up to the narrowest that did not, so a moving body wraps again only when its room crosses one."""
            for lo, hi, n, got in kept.setdefault((text, first), []):
                if lo <= wide < hi and (n == most or not first and (got is not None or most <= n)):
                    return (got if first or got is None or len(got) <= most else None), lo
            span = [0.0, math.inf]

            def seen(t):
                w = measure(t)
                if w <= wide:
                    span[0] = max(span[0], w)
                else:
                    span[1] = min(span[1], w)
                return w
            got = _letters(text, wide, seen, most, whole=False) if first else _wrap([text], wide, seen, most)
            kept[(text, first)].append((span[0], span[1], most, got))
            kept["intervals"] = kept.get("intervals", 0) + 1
            return got, span[0]

        def balanced(text, wide, most):
            """_balanced of text at wide, kept: one search per wrap, at the widest piece that fit."""
            got, lo = wrapped(text, wide, most)
            if not got or len(got) < 2:
                return got
            if (text, lo, len(got)) not in kept:
                kept[(text, lo, len(got))] = _balanced(text, lo, measure, len(got), got)
            return kept[(text, lo, len(got))]
        if head and "widths" not in kept:
            widest = min(DETAIL_WIDE, 2.0 * edge)
            kept["widths"] = [max([0.0] + [w for w in map(measure, head[:k]) if w <= widest])
                              for k in range(len(head) + 1)]  # Per first k words, the widest that is not too wide.
        if head and b.cut is not None and "letters" not in kept:  # The letters its cut name shows.
            kept["letters"] = len((_letters(head[0], b.cut, self.measure, 1, whole=False) or [""])[0])

        headings = {}

        def heading(wide, partial, most):
            """The whole name, balanced, in at most `most` lines no wider than wide. A word no detail line could hold
            breaks by letters; any other widens the lines to it (fit decides). partial: else its first words in at most
            two lines, never fewer than it shows; or, for a name cut inside its first word, that word's first two
            lines (never one), never fewer letters than it shows. [] when none of these fits."""
            if not head or most < 1:
                return []
            if (round(wide, 1), partial, most) not in headings:  # Once a call.
                headings[(round(wide, 1), partial, most)] = shaped(wide, partial, most)
            return headings[(round(wide, 1), partial, most)]

        def shaped(wide, partial, most):
            widen = lambda k: min(2.0 * edge, max(wide, kept["widths"][k]))
            if not partial:
                return balanced(" ".join(head), widen(len(head)), min(most, len(b.name))) or []
            most = min(2, most)
            for k in range(len(head) - 1, max(1, len(b.shown.split())) - 1, -1):  # The whole name was tried already.
                got = balanced(" ".join(head[:k]), widen(k), most)
                if got:
                    return got
            if b.cut is None or most < 2:  # One line of a cut word is only the name's own cut again.
                return []
            got = wrapped(head[0], widen(1), most, first=True)[0]
            return got if len("".join(got)) >= kept["letters"] else []

        def fit(anchor, at, lines, top):
            """The lines placed at anchor and at from top down, or None if one would leave the stage or meet any of
            others. Every line shares one alignment, slid inward together as far as the widest needs."""
            sizes = [measure(line) for line in lines]
            most = max(sizes, default=0.0)
            if most > 2.0 * edge:
                return None
            at = max(at, -edge + most) if anchor == "r" else min(at, edge - most) if anchor == "l" else max(
                -edge + most / 2.0, min(edge - most / 2.0, at))
            if top - 2.0 < y_top or top + (len(lines) - 1) * 14.0 * ns + 13.0 * ns > y_bot:
                return None  # Above the window's top, or below its foot (as grown for the rows under it).
            placed = []
            for k, (line, w) in enumerate(zip(lines, sizes)):
                left = at - w if anchor == "r" else at if anchor == "l" else at - w / 2.0
                t = top + k * 14.0 * ns
                box = (left - 4.0, t - 2.0, left + w + 4.0, t + 13.0 * ns)
                if any(box[0] < o[2] and o[0] < box[2] and box[1] < o[3] and o[1] < box[3] for o in others):
                    return None
                placed.append((line, at, t + (4.0 * ns if anchor != "c" else 0.0)))
            return placed

        alpha = 0.8 * self.hover_a * (b.name_a if b.origin is not None and now < b.born + 2.7 else 1.0)
        if cut:  # A cut name's detail comes in once its name has gone: one at a time on the same line.
            alpha *= max(0.0, 2.0 * b.swap - 1.0)
        y_top, y_bot = -1e9, 1e9
        if st.box is not None:  # Inside the window, EDGE_CLEAR from its top and its foot.
            y_top = st.box[1] + EDGE_CLEAR
            y_bot = (st.box[1] + self.needed_height() if st.rings else st.box[2]) - EDGE_CLEAR
        clear = lx + 16.0 + 4.0  # A block slid off the loop's side: the loop's 16 px, and a line's own 4.
        above = y - reach(b.plan) * b.last[3] - g - 2.0 - 13.0 * ns  # The last line's top, above its own body.
        # What it shows, most first: the whole name, the model line and what it does; without what it does; the whole
        # name alone. Where, in order: below (its name's place), below slid off the loop's side, above its body. At
        # each, each anchor (growing away from the loop first) and each width once. Only when no whole name fits
        # anywhere, the same again with its first words (no fewer than it shows). Every loop here has a fixed end.
        step = 14.0 * ns
        caps = {"below": 0 if top - 2.0 < y_top else int((y_bot - 13.0 * ns - top) // step) + 1,
                "above": 0 if above + 13.0 * ns > y_bot else int((above - 2.0 - y_top) // step) + 1}
        caps["slid"] = caps["below"]  # How many lines fit inside the window's top and foot, per place.
        for partial, show_meta, show_doing in [(p, m, d) for p in ((False, True) if cut else (False,))
                                               for m, d in ((True, True), (True, False), (False, False))
                                               if b.doing or not d]:
            for place in ("below", "slid", "above"):
                for anchor in anchors:
                    at = spot(anchor)
                    if place == "slid":
                        if anchor == "r" and x < 0.0 and at > -clear:
                            at = -clear
                        elif anchor == "l" and x > 0.0 and at < clear:
                            at = clear
                        else:
                            continue
                    wide0 = room(anchor, at)
                    for wide in dict.fromkeys([max(1.0, wide0)] + splits + [DETAIL_WIDE] + ([2.0 * b.half] if cut
                                                                                            else [])):
                        wide = min(wide, 2.0 * edge)
                        key = round(wide, 1)
                        if show_meta and meta and key not in metas:
                            metas[key] = _wrap(meta, wide, measure)
                        lines = (metas[key] if show_meta and meta else []) or []
                        if show_meta and meta and not lines:
                            continue
                        if show_doing:
                            more = balanced(b.doing, wide, 2)
                            if not more:
                                continue
                            lines = lines + more
                        named = heading(wide, partial, caps[place] - len(lines))
                        if cut and not named:
                            continue  # Never fewer words than its whole name while its name is hidden.
                        block = named + lines
                        if not block:
                            break
                        t0 = top if place != "above" else above - (len(block) - 1) * step
                        placed = fit(anchor, at, block, t0)
                        if placed:
                            b.told = True
                            return [(line, ax, ty, alpha, 9.0, anchor) for line, ax, ty in placed]
        return []  # No honest room: a cut name stays lit, and shows no detail.


DETAIL_WIDE = 360.0  # The detail line's widest before it wraps, in px.


def _balanced(text, room, measure, most=2, got=None):
    """text in at most `most` lines no wider than room (see _wrap), balanced: the narrowest width that keeps the same
    number of lines, so no word is left alone on the last; None if it needs more. got: its wrap at room, when known."""
    got = _wrap([text], room, measure, most) if got is None else got
    if got and len(got) > 1:
        lo, hi = min(room, max((measure(w) for w in text.split()), default=room)), room
        if hi - lo > 1.0:
            for _ in range(8):
                mid = (lo + hi) / 2.0
                lo, hi = (lo, mid) if len(_wrap([text], mid, measure, len(got)) or ()) == len(got) else (mid, hi)
            got = _wrap([text], hi, measure, len(got)) or got
    return got


def _letters(word, room, measure, most, whole=True):
    """One word in at most `most` lines no wider than room, broken between letters; [] if it needs more (whole=False:
    its first lines, what fits of it)."""
    lines, rest = [], word
    while rest and len(lines) < most:
        lo, hi = 0, len(rest)
        while lo < hi:  # The longest start of the rest that fits.
            mid = (lo + hi + 1) // 2
            lo, hi = (mid, hi) if measure(rest[:mid]) <= room else (lo, mid - 1)
        if not lo:
            return []
        lines.append(rest[:lo])
        rest = rest[lo:]
    return [] if rest and whole else lines


def _wrap(words, room, measure, most=2):
    """The detail line's words in at most `most` lines no wider than room, broken between its parts, or between the
    words of a part too wide alone; None as soon as another line would start. A word wider than room alone (a long path)
    breaks by letters across lines, with no ellipsis: nothing runs past the margin, and no letter is dropped."""
    if most < 1:
        return None
    lines, cur = [], ""
    for part in words:
        for i, w in enumerate([part] if measure(part) <= room else part.split()):
            if measure(w) > room:
                left = most - len(lines) - (1 if cur else 0)  # The lines that remain for it.
                pieces = _letters(w, room, measure, left) if left > 0 else []
                if not pieces:  # Too many lines, or narrower than one letter: no lines here, so a wider room is tried.
                    return None
                for piece in ([cur] if cur else []) + pieces[:-1]:
                    lines.append(piece)
                    if len(lines) >= most:
                        return None
                cur = pieces[-1]
                continue
            t = cur + (" " if i else " \u00b7 ") + w if cur else w
            if measure(t) <= room:
                cur = t
            else:
                lines.append(cur)
                if len(lines) >= most:
                    return None
                cur = w
    if cur:
        lines.append(cur)
    return lines


def model_label(model):
    """A model id as the detail line shows it: "claude-opus-5-5" as "Opus 5.5", "gpt-6.2-sol" as "GPT 6.2 Sol"."""
    if not model:
        return None
    out = []
    for w in re.split(r"[-_ /]+", model.strip()):
        if not w or w.lower() == "claude":
            continue
        if w.isdigit() and out and out[-1][-1:].isdigit():
            out[-1] += "." + w
        else:
            out.append(w.upper() if w.lower() in ("gpt", "glm") else w[:1].upper() + w[1:])
    return " ".join(out) or model


def _ago(seconds, short=False):
    """How long ago (or how long), in words: "just now", "4 min ago", "2 h ago"; short drops "ago"."""
    m = int(seconds // 60)
    if m < 1:
        return "under a min" if short else "just now"
    text = f"{m} min" if m < 90 else f"{int(round(m / 60))} h"
    return text if short else text + " ago"


class Landed:
    """A landed flight's line: its name, when it landed, its column (0 left, 1 right), its middle's y as it eases, when
    it first showed, when it began to leave, and its column's width for it."""
    __slots__ = ("name", "at", "col", "y", "shown", "gone", "w")

    def __init__(self, name, at, col):
        self.name, self.at, self.col, self.y, self.shown, self.gone, self.w = name, at, col, None, None, None, None


LANDED_GAP = 16.0  # The least gap from a landed column to any body, young, name or detail line.
# API: landed lines are lettered at LANDED_SCALE of a label's size on the stage, LANDED_PITCH px apart, so twenty and
# more fit beside six bodies.
LANDED_SCALE, LANDED_PITCH = 0.75, 12.0
GIVE_MOST = 0.37  # The narrowest an orbit's half gets for landed lines: its end still clears the loop by 20 px.


UNWIND, FLIGHT, SETTLE = 1.0, 0.85, 0.4
LIGHT = 0.9  # A lit grain's brightness at full key light: about 0.85 of the loop's brightest.
SPARK_EVEN = 0.5  # A sparkle slot's brightness against its neighbours': 2.25 times this, so it still twinkles.
XFADE = 0.7  # Seconds a body takes to crossfade to a new grain count.  # Seconds: grains leave over UNWIND, fly FLIGHT each, then ride the loop.
BREATH = 2.4  # One asking breath: a band of light runs down the body's rails, then down the filament to the loop.
BREATH_LEAD = 0.6  # Seconds from the ask to the first breath, once the body has turned and the filament reached.


# ---------------------------------------------------------------------------------------------------------------------
# Live wiring. The overlay's FlightsState adds, changes and removes flights through these few entry points.
# ---------------------------------------------------------------------------------------------------------------------

def family_of(agent, model):
    """The body plan for a flight's agent and model, by FAMILIES: any Claude model is the Bell, Gemini or Antigravity
    the Whorl, Codex or GPT the Star, and Herdr, Pi or anything unknown the Pod. The model counts first, as
    Antigravity can run a Claude model."""
    for text in (model, agent):
        plan = plan_for(text)
        if plan != "pod" or _words(text) & {"herdr", "pi"}:
            return plan
    return "pod"


def drop_now(flock, tid):
    """Take a body, its young and its filament off at once, with no unwinding: for a flight that ends unseen."""
    b = flock.bodies.get(tid)
    if b is not None:
        flock._drop(b)


def answered_now(flock, tid, at):
    """An answer that comes unseen: the asking pose and the filament end at once, not on the next view."""
    flock.answered(tid, at)
    b = flock.bodies[tid]
    b.ask_p = b.gather_p = b.fil_p = 0.0
    if b.fil is not None:
        flock.pool.free(b.fil[0])
        b.fil = None


def young_home_now(flock, tid, cid, going=False):
    """Take a young off at once, with no return: for a subagent that ends unseen. going takes only one already on its
    way home, so a live young that took the same id again stays."""
    b = flock.bodies.get(tid)
    for y in list(b.young) if b is not None else ():
        if y.cid == cid and (not going or y.gone is not None):
            flock.pool.free(y.slot)
            flock.pool.free(y.hair)
            b.young.remove(y)


def loop_point(flock, x, y):
    """The loop's point nearest (x, y)."""
    a = flock._loop_angle(x, y)
    return 60.0 * sin(a), flock.loop_y + 52.0 * sin(a) * cos(a)


def fold(flock, rows, now, k):
    """The view opening (k rises to 1) and closing (k falls to 0). Each body streams out of the loop's point nearest
    it, grain by grain in its birth order (the bell's rim first, its arms last), each on a short curl that spirals
    out, and fades up only as it travels; its young follow it, then their hairs and its filament. Closing runs the
    same way back. rows is flock.rows' output, changed in place."""
    if k >= 1.0 or not rows:
        return rows
    for b in flock.bodies.values():
        x, y = b.place(now)[:2]
        ax, ay = loop_point(flock, x, y)
        spans = [(b.slot, _birth_order(b.plan, b.grains))]
        if b.old is not None:
            spans.append((b.old[0], _birth_order(b.plan, b.old[1])))
        for yg in b.young:
            if yg.slot is not None:
                spans.append((yg.slot, [0.55 + 0.35 * o for o in _birth_order(b.plan, yg.grains)]))
                spans.append((yg.hair, [0.5 + 0.04 * i for i in range(yg.nh)]))
        if b.fil is not None:
            spans.append((b.fil[0], [0.4 + 0.5 * i / b.fil[1] for i in range(b.fil[1])]))
        for slot, orders in spans:
            if slot is None:  # It waits for room: nothing of it is drawn.
                continue
            for i, o in zip(slot_range(slot, len(orders)), orders):
                n = i * 11
                if n + 11 > len(rows):
                    break
                p = (k * 1.7 - 0.7 * o) / 1.0
                if p >= 1.0:
                    continue
                if p <= 0.0:
                    rows[n + 2] = 0.0
                    continue
                e = smoother(p)
                sx, sy = rows[n], rows[n + 1]
                cxp, cyp = (sx + ax) / 2 - (ay - sy) * 0.35, (sy + ay) / 2 + (ax - sx) * 0.35
                u = 1.0 - e
                rows[n] = u * u * ax + 2 * u * e * cxp + e * e * sx
                rows[n + 1] = u * u * ay + 2 * u * e * cyp + e * e * sy
                rows[n + 2] *= smooth(p / 0.6)
                rows[n + 3] *= e
    return rows


def pulse_rows(flock, pulses, now, seconds, start=POOL):
    """A strand of light between a body and the loop for each (tid, way, at) in pulses: "out" runs a band from the
    loop to the body, "in" from the body to the loop, over seconds, along the asking filament's own hanging curve. Its
    rows go after flock.rows' rows, which end at slot start; the sparkle slots among them are evened out too."""
    out = []
    for tid, way, at in pulses:
        b = flock.bodies.get(tid)
        t = (now - at) / seconds
        if b is None or b.last is None or not 0.0 <= t < 1.0:
            continue
        x, y, _, size, _ = b.last
        p0, p1, p2 = flock.tether(b, x, y, size)
        head = -0.2 + 1.4 * smoother(t)
        head = 1.0 - head if way == "out" else head  # u is 0 at the body and 1 at the loop.
        env = smooth(t / 0.15) * (1.0 - smooth((t - 0.8) / 0.2))
        for i in range(FIL):
            u = (i + 0.5) / FIL
            v = 1.0 - u
            ends = smooth(u / 0.08) * smooth((1.0 - u) / 0.12)
            a_f = env * (0.1 + 0.65 * exp(-((u - head) / 0.12) ** 2)) * ends * flock.stage.dim
            out.extend((v * v * p0[0] + 2 * v * u * p1[0] + u * u * p2[0],
                        v * v * p0[1] + 2 * v * u * p1[1] + u * u * p2[1], a_f, 0.2, 0.0, 0.0,
                        0.85 * flock.stage.grain_rad, 0.6, 1.0, float(i % 3), 1.0))
    for i in range(2, len(out), 11):
        gid = flock.gid0 + start + i // 11
        if ((gid * 2654435761) & 0xFFFFFFFF) % 100 < 12:
            out[i] *= SPARK_EVEN
    return out
