"""Flights: planets. The overlay's FlightsState draws it live, through the entry points at the end.

Every live thread is a small planet of dust, generated from its thread id, so the same thread always
looks the same and two neighbours read as different worlds: its rings (none, one, two or a halo), its axial tilt, its
bands and storm, its spin, its density and its tone all come from a stable hash of the id. Each running subagent is a
moonlet, a smaller world on its own orbit. Nothing joins a planet to its moonlets or to the loop.

Two streams of gold or white dust enclose moving eddies of blue, green or molten orange grains.
The rings stay in their own plane. The gold setting keeps the original latitude bands and storm. States are motion
and light only. Working: it spins slowly and its moonlets go round. Reporting: one short straight packet of light
leaves its limb for the loop's nearest point, and the loop shimmers from there (see Familiars.beam and shimmer).
Asking: the same pulse, then it stops its spin, its moonlets hold still, and its light breathes. Landing: one pulse,
then it lets go of its rails and thins into dust at its seat. A new thread condenses out of sparse dust at its seat.

Every grain is drawn by the overlay's own dust shader as an extra 11-float row, the way DispatchState draws its
strands. Rows live in a fixed pool of slots, so a grain keeps its instance number (the shader picks sparkles by it)
for its whole life. A settled planet costs one rotation of its own small point set per frame; nothing runs a spring.
"""

from __future__ import annotations

import bisect
import math
import random
import re
import types
import zlib

import peek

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
    ("star", ("codex", "gpt", "sol", "o1", "o3", "o4")),
    ("pod", ("herdr", "pi")),
)
# An agent family's tint. The dust shader reads a grain's tone index plus HUE_STEP times its family's hue as that
# family's own tones: hue k is the Devs look's hues[k - 1] (themes/devs/manifest.json, in this order: Codex green,
# Antigravity blue, Claude orange). The Pod (Herdr, Pi or unknown) keeps Rook's gold, as does every grain while the
# planet_colors setting is off. The overlay sets PLANET_HUES live; it covers the planets, moons, pulses and names.
HUE_STEP = 4.0
HUES = {"star": 1, "whorl": 2, "bell": 3}
WHITE_DUST = HUE_STEP * HUES["star"] + 2.999  # The third Codex tone, at full strength.
PLANET_HUES = False


def _phase(key):
    """One angle per id, shared with flights.js regardless of the grain budget or the platform's random generator."""
    h = 2166136261
    for b in key.encode("utf-8"):
        h = ((h ^ b) * 16777619) & 0xffffffff
    h = ((h ^ (h >> 16)) * 0x85ebca6b) & 0xffffffff  # Spread ids that differ only in their last byte.
    return TAU * (h ^ (h >> 13)) / 2**32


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
# Planets. The gold rails supply the limb, the rings and the birth order. Coloured worlds replace the bands
# with their own turning dust. Body units: the planet's radius is 1, y down, z toward the viewer. A grain record is (x, y, z, glow, part,
# tone, base, order): part 0 rides the turning surface, 1 the rings, 2 the limb, and 3 a band, where x is its latitude
# and y its place along the band's near side; order is when it condenses (0 first).
# ---------------------------------------------------------------------------------------------------------------------

PLANET = "planet"
RING_KINDS = ("none", "one", "two", "halo")
HALO = (1.6, 1.9)  # A halo's band, inner and outer radius against the planet's.
BAND_GLOW, RING_GLOW = 0.9, 1.0  # A band's and a ring's light at full facing, as a share of LIT_PEAK. Two rings: both
# at 1.0.
RING_ODDS = (35, 35, 15, 15)
TILTS = (-35.0, -15.0, 15.0, 35.0)  # Axial tilt classes in degrees: any two differ in sign or by 20 degrees or more,
# and none is under 15 either way, so a ringless world always shows its tilt.
BAND_LAT = 0.7  # The most a band's latitude reaches, in radians: nearer the pole, a band and the limb close a loop.
BAND_COUNTS = (2, 3, 4)
LIMB_SHARE = 0.25  # The limb's share of a planet's lit grains.
KEY_ANGLE = math.atan2(KEY[1], KEY[0])  # The key light's direction on screen: the upper left.
MOON_ORBIT = (2.35,) * 4  # The moons' one orbit in parent radii: the largest moon's edge clears the smallest planet's
# limb (24 px, its seed 8% under) by 3 px where the orbit passes nearest (MOON_ASPECT of it).
MOON_LAP = (18.0,) * 4  # Seconds a lap takes.
MOON_PHASES = (0.0, 0.2, 0.4, 0.6)  # Each moon's place on the orbit, in laps: no two face each other across the
# disc, so a pair passes level on either side (it could read as ears or eyes) for 0.4 s at most.
MOON_CREEP = 0.3  # Held still (asking or landing) with a pair level, its moons drift on at this share until clear.
MOON_GRAINS = 28  # Slots a moon takes: its limb closed at MOON_STEP and a few grains on its lit face.
MOON_STEP = 1.4  # A moon's limb grains sit this many px apart, so it reads as a round body.
MOON_CRESCENT = 0.74  # Its lit crescent's grains sit this far from its middle, in its radii: within 0.3 of its limb.
DEBRIS = 4  # From the fifth moonlet on, each is a small moon (DEBRIS_SIZE) in the free arc of the orbit.
RING_GAP = 2.0  # Two rings keep at least this many px between their grains' edges all the way round.
GRAIN_INK = 1.0  # A grain's visible core across, in px (its sprite's half-light width).
SYSTEM = 2.67  # A planet's whole system (rings and moons) about its centre, in its radii: the moons' orbit and the
# largest moon (2.35 + 0.32), a little past 2.6, as the moon's clearance of the limb comes first.
SYSTEM_TALL = 1.92  # How far above and below its centre its system reaches, in its radii (the moons' orbit).
BARE = (1.95, 1.45)  # A planet's system with no moon, half width and half height in its radii: its rings at most.
MOON_ASPECT = 0.68  # The moonlets' orbit seen from the viewer: open enough that the inner one clears the disc by 0.2 R.


def planet_spec(key):
    """The generator's choices for the planet of id key, by a stable hash (the same in every process).

    The ring kind takes its odds. The band count, and with the ring kind the axial tilt class, come from one draw, so
    two worlds with the same ring differ in both their bands and their tilt unless they drew the same class: at 1:1 the
    silhouette, not the bands alone, tells two worlds apart."""
    r = random.Random(zlib.crc32(key.encode("utf-8")))
    sp = types.SimpleNamespace()
    kind = r.choices(range(4), RING_ODDS)[0]
    sp.rings = RING_KINDS[kind]
    cls = r.randrange(3)
    sp.band_n = BAND_COUNTS[cls] - (kind > 0)  # A ringed world: one band fewer, as its ring takes their grains.
    sp.pitch = r.uniform(0.36, 0.5)  # The axis tips toward the viewer: the bands curve, seen from a little above.
    roll, aspect = r.uniform(-25.0, 25.0), r.uniform(0.18, 0.35)  # The ring's roll and aspect.
    if sp.rings == "two":  # Two rings open to 0.40 to 0.45 and roll 15 to 25 degrees either way: never a level eye.
        roll, aspect = math.copysign(15.0 + 0.4 * abs(roll), roll), 0.40 + 0.05 * (aspect - 0.18) / 0.17
    sp.ring_roll, sp.ring_pitch = math.radians(roll), math.asin(aspect)
    outer = r.uniform(1.6, 1.9)
    sp.ring_r = {"none": (), "one": (outer,), "two": (1.5, 1.9), "halo": (HALO[1],)}[sp.rings]
    sp.storm = r.random() < (0.8 if sp.rings == "none" else 0.23)  # A ringless world has a storm 80% of the time.
    lats = [r.uniform(-0.6, -0.35)]  # One band on the lit upper side, off the centre line; a storm rides it.
    low = 0.75 - sp.pitch  # Seen from above, a lower band's nearest point sits at sin(lat + pitch): kept well inside.
    for _ in range(200):  # Bounded: three bands can leave no room for a fourth 0.25 from them all.
        if len(lats) == sp.band_n:
            break
        lat = r.uniform(-BAND_LAT, low)
        if all(abs(lat - o) > 0.25 for o in lats):
            lats.append(lat)
    sp.band_n = len(lats)
    sp.tilt = math.radians(TILTS[(sp.band_n + kind) % 4])  # Two worlds with one band count differ in tilt.
    sp.bands = lats  # The storm's band first.
    sp.storm_at, sp.storm_span = r.uniform(0.0, TAU), math.radians(r.uniform(20.0, 40.0))
    sp.lap = r.uniform(18.0, 40.0)  # Seconds one spin takes. Every planet spins the same way.
    sp.density = r.uniform(0.85, 1.15)
    sp.tone = r.choice((-1, 0, 1))  # One DUST_TONES step warmer (-1) or paler (1), or neither.
    sp.size = r.uniform(0.92, 1.08)
    sp.phase = _phase(key)
    sp.moon_at = r.uniform(0.0, TAU)
    return sp


def moon_spec(key, parent=0.0):
    """A moon: a tiny sphere, its radius 0.26 to 0.32 of its parent's (8 to 10 px across beside a 33 px planet), its
    lit peak 0.85 to 0.95 of its parent's."""
    r = random.Random(zlib.crc32(key.encode("utf-8")))
    return types.SimpleNamespace(size=r.uniform(0.26, 0.32), peak=r.uniform(0.85, 0.95),
                                 tone=r.choice((0, 1, 1, 2)), phase=parent + _phase(key), parent=parent)


def rails(sp, tall):
    """The rails a planet draws at tall px across: its limb, its bands, its storm and its rings, at most 5 rails at
    24 px and 7 at 33 px. Past that, bands go first (never under 2), then the storm."""
    cap = 5 + int(max(0.0, min(2.0, 2.0 * (tall - 24.0) / 9.0)))
    rings = {"none": 0, "one": 1, "two": 2, "halo": 1}[sp.rings]
    bands, storm = min(sp.band_n, 3 if tall < 28.5 else 4), sp.storm  # At most 3 bands at 24 px, 4 at 33.
    while 1 + bands + rings + storm > cap and bands > 2:
        bands -= 1
    if 1 + bands + rings + storm > cap:
        storm = False
    return bands, storm


BAND_INSET = 0.85  # A band's arc stays this far from the centre on screen at most: 0.15 R inside the limb, so its
# grains never bunch against the limb into a haze.


def _band_r(lat, psi, mt):
    """A band point's distance from the centre on screen, in radii."""
    x, y, z = cos(lat) * cos(psi), sin(lat), cos(lat) * sin(psi)
    return math.hypot(mt[0] * x + mt[1] * y + mt[2] * z, mt[3] * x + mt[4] * y + mt[5] * z)


def _band_span(lat, mt):
    """How far round a band at lat runs under the tilt mt, in radians, centred on its nearest point: in view, and
    BAND_INSET from the centre at most. Its grains ride that arc only. At least 0.2 rad (see the latitudes' bounds)."""
    k = -mt[7] * sin(lat) / (mt[8] * cos(lat))  # In view where sin(psi) > k.
    lo, hi = 0.0, (math.pi - 2.0 * math.asin(max(-1.0, min(1.0, k)))) / 2.0
    if _band_r(lat, math.pi / 2.0 + hi, mt) > BAND_INSET:
        for _ in range(24):  # The half-run whose end sits at BAND_INSET.
            mid = (lo + hi) / 2.0
            lo, hi = (mid, hi) if _band_r(lat, math.pi / 2.0 + mid, mt) <= BAND_INSET else (lo, mid)
    return max(0.2, 2.0 * lo if lo else 2.0 * hi)


def _band(lat, u, span):
    """A band's point at u (0 to 1) along its near side, in body units before its turn (see _planet_shape)."""
    psi = math.pi / 2.0 + span * (u - 0.5)
    return cos(lat) * cos(psi), sin(lat), cos(lat) * sin(psi)


def _planet_paths(sp, tall):
    """(rail, glow, part, order from, order to, latitude) for each rail. Order: the limb condenses first, then the
    bands, then the rings."""
    bands, storm = rails(sp, tall)
    out = []

    def limb(u, rad=1.0):
        psi = TAU * u
        return rad * cos(psi), rad * sin(psi), 0.0
    out.append((limb, None, 2, 0.0, 0.35, None))
    for lat in sp.bands[:bands]:
        span = _band_span(lat, _rx(-sp.pitch))
        out.append((lambda u, lat=lat, span=span: _band(lat, u, span), BAND_GLOW, 3, 0.25, 0.65, lat))
    if storm:  # A short arc on the upper band, 20 to 40 degrees long, a little brighter; it turns with the spin.
        lat = sp.bands[0]

        def arc(u, lat=lat):
            psi = sp.storm_at + sp.storm_span * (u - 0.5)
            return cos(lat) * cos(psi) * 1.01, sin(lat) * 1.01, cos(lat) * sin(psi) * 1.01
        out.append((arc, min(1.0, BAND_GLOW * 1.2), 0, 0.4, 0.7, None))
    two = sp.rings == "two" and (sp.ring_r[1] - sp.ring_r[0]) * tall / 2.0 * sin(sp.ring_pitch) - GRAIN_INK >= RING_GAP
    for rr in sp.ring_r if two or sp.rings != "two" else sp.ring_r[:1]:  # Where the gap at the front would close,
        gap = sp.rings == "halo"  # the inner ring draws alone.

        def ring(u, rr=rr):
            psi = TAU * u
            return rr * cos(psi), 0.0, rr * sin(psi)
        out.append((ring, 0.75 if gap else 1.0 if sp.rings == "two" and rr == sp.ring_r[0] else RING_GLOW, 1, 0.55, 1.0,
                    None))
    return out


def _mul_pt(m, p):
    """Point p turned by the 3 x 3 matrix m."""
    x, y, z = p
    return m[0] * x + m[1] * y + m[2] * z, m[3] * x + m[4] * y + m[5] * z, m[6] * x + m[7] * y + m[8] * z


def _hidden_ring(p, m1):
    """Whether a ring point p (body units) sits behind the planet, inside its disc, under the ring turn m1."""
    x, y, z = p
    xv, yv, zv = m1[0] * x + m1[1] * y + m1[2] * z, m1[3] * x + m1[4] * y + m1[5] * z, m1[6] * x + m1[7] * y + m1[8] * z
    return zv < 0.0 and math.hypot(xv, yv) < 1.02


_ARCLEN = {}
_PLANETS = {}


def _tone(drawn, shift, g):
    """A grain's DUST_TONES index: its draw (0, 1, 1 or 2) moved by its world's tone and kept in range. On a warmer
    world (-1) a grain that drew the middle tone keeps it, but for one in ten (g, its index on its rail): about 30% of
    its grains are on the deepest tone, so it stays the warmest kind of world and none reads orange against the loop."""
    if shift < 0 and drawn == 1 and g % 10:
        return 1
    return min(2, max(0, drawn + shift))


def build_planet(key, n, tall):
    """n grain records for the planet of id key at tall px across: LIMB_SHARE of its lit grains on its limb, the rest
    spread by length along its other rails, its density's share of the slots lit and the rest unlit, so every planet
    takes the same slots and the pool's budget holds."""
    tall_k = tall  # The exact size: its rails change at 28.5 and 33 px, so two sizes that round alike may differ.
    if (key, n, tall_k) not in _PLANETS:
        if len(_PLANETS) > 512:
            _PLANETS.clear()
        sp = planet_spec(key)
        paths = _planet_paths(sp, tall)
        lit = min(n, max(16, round(n * sp.density / 1.15)))
        lengths = []
        for fn, *_ in paths:
            pts = [fn(i / 40.0) for i in range(41)]
            lengths.append(sum(math.dist(a, b) for a, b in zip(pts, pts[1:])))
        rest = sum(lengths[1:]) or 1.0
        counts = [round(lit * LIMB_SHARE)] + [max(3, round(lit * (1.0 - LIMB_SHARE) * L / rest)) for L in lengths[1:]]
        rng = random.Random(zlib.crc32(key.encode("utf-8")) + n)
        grains = []
        m1 = _mul(_rz(sp.ring_roll), _rx(-sp.ring_pitch))
        for (fn, glow, part, o0, o1, lat), m in zip(paths, counts):
            seen = None
            if part == 1:  # A ring holds still: its slots go to the part the disc does not hide, evenly spaced on
                # screen, so its grains never bunch at the ring's ends (the engine's bloom would stack there).
                seen, run = [k / 400.0 for k in range(400) if not _hidden_ring(fn(k / 400.0), m1)] or [0.0], [0.0]
                pts = [_mul_pt(m1, fn(u)) for u in seen]
                for a, b in zip(pts, pts[1:]):
                    run.append(run[-1] + min(math.dist(a[:2], b[:2]), 0.2))  # A jump across the hidden part: none.
                seen = [seen[min(len(seen) - 1, bisect.bisect_left(run, run[-1] * (g + 0.5) / m))] for g in range(m)]
            for g in range(m):
                u = (g + 0.5) / m
                if seen is not None:
                    u = seen[g]
                x, y, z = (cos(lat), u, sin(lat)) if part == 3 else fn(u)  # A band keeps its latitude's cos and sin.
                if part == 1 and sp.rings == "halo":  # A halo: a band of dust between HALO's radii, filled evenly:
                    rr = HALO[0] + (HALO[1] - HALO[0]) * ((g * 0.618034 + 0.31) % 1.0)  # the golden ratio leaves no
                    k = rr / HALO[1]  # clumps or holes, and both edges read.
                    x, y, z = x * k, rng.uniform(-0.015, 0.015), z * k
                    grains.append((x, y, z, rng.uniform(0.95, 1.0) * glow, part,
                                   _tone(rng.choice((0, 1, 1, 2)), sp.tone, g), rng.uniform(0.35, 0.95),
                                   o0 + (o1 - o0) * rng.random()))
                    continue
                tone = _tone(rng.choice((0, 1, 1, 2)), sp.tone, g)
                if glow is None:  # The limb: lit by the key light like every surface grain (see _lit).
                    glow = _lit(x, y, 0.0)
                    grains.append((x, y, z, glow, part, tone, rng.uniform(0.35, 0.95), o0 + (o1 - o0) * rng.random()))
                    glow = None
                    continue
                grains.append((x, y, z, glow, part, tone, rng.uniform(0.35, 0.95), o0 + (o1 - o0) * rng.random()))
        grains = grains[:n]
        grains += [(0.0, 0.0, 0.0, 0.0, 2, 1, 0.5, 1.0)] * (n - len(grains))
        grains = _Grains(grains)
        grains.caps, grains.dense = _caps(grains, sp, tall)
        grains.orders = [g[7] for g in grains]
        grains.phase = sp.phase
        _PLANETS[(key, n, tall_k)] = grains
    return _PLANETS[(key, n, tall_k)]


_KX, _KY = cos(KEY_ANGLE), sin(KEY_ANGLE)
_LIGHT = tuple(v / math.sqrt(0.5 ** 2 + 0.6 ** 2 + 0.62 ** 2) for v in (-0.5, -0.6, 0.62))  # Upper left, toward us.


SCREEN_GAMMA = 2.2  # The overlay writes sRGB: a planet grain meant to show at v of a loop rest grain takes v ** 2.2.
LIT_PEAK = 1.5  # On screen, a planet grain's light where its surface faces the key light, against a loop rest grain:
# above the loop's own, so a lit limb reaches the loop's pale gold and its bloom (the owner, 2026-12-06: "their bloom
# and stuff is proper").
NIGHT_FLOOR = 0.6  # Its light on the night side, as a share of LIT_PEAK: a dim gold grain reads deep orange, so the
# night side stays bright enough to keep the loop's colour.
RING_FLOOR = 0.65  # A ring's night-side floor: higher than the body's, as the ring is the cue at 24 px.
TONE_LIFT = 1  # Planet grains draw one DUST_TONES step paler: the loop's grains sit nearer the pale end once they bloom.
TONE_SHARE = 0.4  # Only this share of grains take the lift: the rest keep their warmer tone, so a planet holds a faint
# orange beside the loop's gold (the owner, 2026-12-06: "just a tiny bit" of the orange back).
LIGHT_EDGES = (-0.2, 0.9)  # The light's curve: a smoothstep of the facing (n . L) between these, so the terminator
# wraps past the middle of the disc.


def _light(face, floor):
    """The light for a facing (n . L) with a night-side floor: LIT_PEAK at full, floor of it on the night side."""
    return LIT_PEAK * (floor + (1.0 - floor) * smooth((face - LIGHT_EDGES[0]) / (LIGHT_EDGES[1] - LIGHT_EDGES[0])))


def _lit(x, y, z):
    """A planet grain's light by its surface normal (x, y, z) (y down, z toward the viewer)."""
    return _light(x * _LIGHT[0] + y * _LIGHT[1] + z * _LIGHT[2], NIGHT_FLOOR)


BLOOM_KNEE = 0.46  # The dust engine's bloom threshold (the Devs pack's bloom_threshold): the linear light, at half
# resolution, past which a cluster of grains spreads into haze.
BLOOM_PEAK, BLOOM_SIGMA = 0.077, 1.3  # One grain's share of the bloom input d px away, per unit of its light:
# BLOOM_PEAK r^2 exp(-d^2 / 2 sigma^2), r its sprite's radius (from the engine's soft sprite and its downsample).
TONE_LUM = (0.574, 0.694, 0.805)  # The Devs pack's three grain tones (tones_lin) as luminance.
SPARK_LUM = 0.912  # Its sparkle colour (spark_lin) as luminance; a sparkle's core takes 2.25 times (sparkle_boost).
SPARK_HALO = 0.8  # A sparkle's halo's share of the bloom input against its core's, per unit of its light.
CAP_STEPS = 32  # A band's light caps: one for each 1/32 of its run.
BLOOM_AIM = 2.0  # The caps aim this far against the knee (past it, so a lit arc blooms as the loop does): a band mixes grain tones and sizes, so its brightest few sit
# above its mean.


class _Grains(list):
    """A planet's grain records with their light caps and which are dense (see _caps), so the caps live exactly as
    long as the grains."""
    __slots__ = ("caps", "dense", "orders", "phase")


def _spark(gid):
    """Whether the engine draws instance gid as a sparkle (12% of them, by its hash: sparkle_fraction)."""
    return (gid * 2654435761 & 0xFFFFFFFF) % 100 < 12


def _unboost(tone, base):
    """The factor on a sparkle slot's light that takes its boost off: at its twinkle's peak (1.24) its core and its
    halo then put no more into the bloom than a plain grain does. The halo (3.5 px, 0.28 of its light) counts SPARK_HALO
    times a core's light there."""
    nb = min(1.0, max(0.0, (base - 0.18) / 0.82))
    return TONE_LUM[tone] * (0.38 + 0.5 * nb) / (SPARK_LUM * 1.24 * ((0.72 + 0.28 * nb) * 2.25 + SPARK_HALO))


def _spark_rows(gids, grains):
    """Moving grains cross one another and the rim. Only the rings keep fixed neighbours."""
    return [(11 * i + 2, SPARK_KEEP if g[4] == 1 else 0.40)
            for i, (g, gid) in enumerate(zip(grains, gids)) if _spark(gid) and (g[4] != 1 or grains.dense[i])]


def _ink(b, tone, base):
    """A grain's peak share of the bloom input at light b (before SCREEN_GAMMA), drawn as the engine draws a planet
    grain on the main overlay: its soft sprite's colour, energy gain (1.22) and size."""
    r = OVERLAY.grain_rad * 1.27 * (0.92 + 0.16 * base)  # A body at the front draws its grains largest.
    nb = min(1.0, max(0.0, (base - 0.18) / 0.82))
    return BLOOM_PEAK * r * r * TONE_LUM[tone] * (0.38 + 0.5 * nb) * 1.22 * LOOP_REST * b ** SCREEN_GAMMA


def _caps(grains, sp, tall):
    """Per grain, the factor on its light that keeps the summed light of the grains about it under BLOOM_KNEE: knee /
    max(knee, sum) on screen, the sum taken over every planet grain's soft share, so a dense stretch eases down
    smoothly instead of clipping flat. A band grain's is a table along its run (CAP_STEPS), as its grains flow; the
    storm's is its own arc's, seen face on. As factors on light before SCREEN_GAMMA."""
    R, sig2 = tall / 2.0, 2.0 * BLOOM_SIGMA * BLOOM_SIGMA  # tall: as drawn, its seed's size in it (see _tall).
    m1 = _mul(_rz(sp.ring_roll), _rx(-sp.ring_pitch))
    mt = _mul(_rz(sp.tilt), _rx(-sp.pitch))
    held = _held(grains, m1, mt)
    grid, still, lines = {}, {}, {}

    def put(x, y, w, tag):
        grid.setdefault((int(x // 4.0), int(y // 4.0)), []).append((x, y, w, tag))

    def field(x, y, skip=False):  # skip: a band's own line (still grains are tagged None).
        cx, cy, tot = int(x // 4.0), int(y // 4.0), 0.0
        for k in ((cx + i, cy + j) for i in (-1, 0, 1) for j in (-1, 0, 1)):
            for px, py, w, tag in grid.get(k, ()):
                d2 = (px - x) ** 2 + (py - y) ** 2
                if tag != skip and d2 < 16.0:
                    tot += w * math.exp(-d2 / sig2)
        return tot

    for i, ((gx, gy, gz, glow, part, tone, base, _), h) in enumerate(zip(grains, held)):
        if h.__class__ is tuple and h[3] > 0.0:
            q = R / (1.0 - h[2] * PERSP * 0.5)
            still[i] = (h[0] * q, h[1] * q)
            put(h[0] * q, h[1] * q, _ink(h[3], tone, base), None)
        elif part == 3 and glow:
            lines.setdefault((gx, gz), []).append(i)
    for key, idx in lines.items():
        g, span, m = grains[idx[0]], held[idx[0]], len(idx)
        ink = sum(_ink(1.0, grains[i][5], grains[i][6]) for i in idx) / m  # Its grains' mix of tones and sizes.

        def at(f, key=key, g=g, span=span, ink=ink):
            psi = 1.5707963 + span * (f - 0.5)
            x, y, z = _mul_pt(mt, (key[0] * cos(psi), key[1], key[0] * sin(psi)))
            q = R / (1.0 - z * PERSP * 0.5)
            b = g[3] * _lit(x, y, z) * (1.0 if z >= 0.1 else smooth(z / 0.1)) * smooth(f / 0.1) * smooth((1.0 - f) / 0.1)
            return x * q, y * q, ink * b ** SCREEN_GAMMA
        lines[key] = (idx, m, at, span)
        for k in range(2 * m):  # Its line, as the other rails see it: its grains' light spread along their run.
            x, y, w = at((k + 0.5) / (2 * m))
            put(x, y, 0.5 * w, key)
    caps, dense = [1.0] * len(grains), [g[4] in (0, 3) for g in grains]  # A band or storm grain is never alone.
    storm = [i for i, g in enumerate(grains) if g[4] == 0 and g[3]]
    psis = [(math.atan2(grains[i][2], grains[i][0]) - math.atan2(grains[storm[0]][2], grains[storm[0]][0]) + math.pi)
            % TAU - math.pi for i in storm]  # Along its arc from its first grain, across the angle's wrap.
    offs = [p - sum(psis) / len(psis) for p in psis] if storm else []
    sglow = grains[storm[0]][3] if storm else 0.0
    for i, (x, y) in still.items():
        caps[i] = (BLOOM_AIM * BLOOM_KNEE / max(BLOOM_AIM * BLOOM_KNEE, field(x, y))) ** (1.0 / SCREEN_GAMMA)
        cx, cy = int(x // 4.0), int(y // 4.0)
        dense[i] = any(0.0 < (px - x) ** 2 + (py - y) ** 2 < 2.25 for k in (
            (cx + a, cy + c) for a in (-1, 0, 1) for c in (-1, 0, 1)) for px, py, _, _ in grid.get(k, ()))
    for key, (idx, m, at, span) in lines.items():
        table = []
        rides = storm and abs(math.atan2(key[1], key[0]) - sp.bands[0]) < 1e-9  # The storm rides this band.
        for k in range(CAP_STEPS):
            f = (k + 0.5) / CAP_STEPS
            x, y, _ = at(f)
            tot = field(x, y, key)
            for off in offs if rides else ():  # The storm, centred here: its light and the band's share one cap.
                psi = 1.5707963 + span * (f - 0.5) + off
                px, py, pz = _mul_pt(mt, (key[0] * cos(psi) * 1.01, key[1] * 1.01, key[0] * sin(psi) * 1.01))
                q = R / (1.0 - pz * PERSP * 0.5)
                if pz > 0.0:
                    tot += _ink(sglow * _lit(px, py, pz) * (1.0 if pz >= 0.1 else smooth(pz / 0.1)), 1, 0.65) * math.exp(
                        -((px * q - x) ** 2 + (py * q - y) ** 2) / sig2)
            for j in range(-16, 17):  # Its own grains: the one here and its neighbours along the run, out of reach,
                px, py, w = at((f + j / m) % 1.0)  # past its ends too, where a band near the pole closes its loop.
                tot += w * math.exp(-((px - x) ** 2 + (py - y) ** 2) / sig2)
            table.append((BLOOM_AIM * BLOOM_KNEE / max(BLOOM_AIM * BLOOM_KNEE, tot)) ** (1.0 / SCREEN_GAMMA))
        for i in idx:
            caps[i] = tuple(table)
        if rides:
            for i in storm:
                caps[i] = [span, tuple(table)]
    return caps, dense


_STILL = {}


def _still(grains, mats):
    """Cache each grain's tone, size factor, and fixed shape data. A limb or ring holds its position and brightness.
    A band or storm holds its run and light caps. See _caps for how caps keep stacked grains under the bloom."""
    m1, mt = mats[1], mats[2]
    key = (id(grains), m1)
    if key not in _STILL:
        if len(_STILL) > 256:
            _STILL.clear()
        caps = getattr(grains, "caps", None) or [1.0] * len(grains)
        out = []
        for i, (g, h, c) in enumerate(zip(grains, _held(grains, m1, mt), caps)):
            held = ([h, c] if h.__class__ is float else (h[0], h[1], h[2], h[3] * c) if h.__class__ is tuple
                    else c if c.__class__ is list else h)  # A list: the storm's.
            tone, base = g[5:7]
            if (i * 0.618034) % 1.0 < TONE_SHARE:
                tone = min(2, tone + TONE_LIFT)
            out.append((held, float(tone), 0.92 + 0.16 * base))
        _STILL[key] = (grains, out)  # The grains held too, so their id is never reused while this lives.
    return _STILL[key][1]


def _held(grains, m1, mt):
    """_still's records before the light caps: a band grain's is its run alone."""
    out = []
    for gx, gy, gz, glow, part, *_ in grains:
        if part == 3:
            out.append(_band_span(math.atan2(gz, gx), mt))
        elif not glow or part not in (1, 2):
            out.append(None)
        elif part == 2:
            out.append((gx, gy, 0.0, glow))
        else:
            xv, yv, zv = m1[0] * gx + m1[1] * gy + m1[2] * gz, m1[3] * gx + m1[4] * gy + m1[5] * gz, \
                m1[6] * gx + m1[7] * gy + m1[8] * gz
            rr = math.hypot(xv, yv) or 1.0
            b = glow * _light((xv * _LIGHT[0] + yv * _LIGHT[1]) / rr, RING_FLOOR)  # Lit on the key light's side.
            if zv < 0.0:  # Behind the planet: dimmer, and gone where the disc covers it.
                b *= 0.55 * smooth((math.hypot(xv, yv) - 0.97) / 0.1)
            elif rr < 1.0 and glow >= 0.7:  # Its front arc across the disc never fades.
                b = max(b, 0.6 * LIT_PEAK)
            out.append((xv, yv, zv, b))
    return out


def _planet_shape(grains, mats, bx, by, s, light, breath, rad, flare=None, tint=None):
    """Project the dust shell, its currents and the tilted rings into the existing slots."""
    _, _, mt, flow = mats
    out = []
    ext = out.extend
    seed, spin = grains.phase, -flow
    shell = WHITE_DUST if tint == 1 else None
    # The shell turns under a fixed light at the upper left.
    turn = 1.65 * spin
    ct, st = cos(turn), sin(turn)
    j = 0
    for (gx, gy, gz, _, part, _, base, _), (held, tone, size) in zip(grains, _still(grains, mats)):
        rank = 1.0
        if held.__class__ is tuple:
            xv, yv, zv, b = held
            tone = shell or tone
            if part == 2:
                u = gx * gy * 8.0 + seed + 3.0 * spin
                r = 0.99 + 0.024 * sin(u) + 0.035 * (base - 0.65)
                xv, yv = r * (gx * ct - gy * st), r * (gx * st + gy * ct)
                b = _lit(xv, yv, 0.0) * (0.96 + 0.15 * sin(2 * u + 8 * base))
                size *= 1.16
            else:
                b *= 0.88 + 0.18 * sin(seed + 6 * spin + 4 * gx + 3 * gz)
            b *= breath
            if part == 2 and flare is not None:
                b *= (1.0 + 0.3 * flare[1] * smooth((cos(math.atan2(yv, xv) - flare[0]) - 0.5) / 0.5)) ** (
                    1.0 / SCREEN_GAMMA)
        else:
            # High dust crosses the near hemisphere on tilted paths above the finer surface grains.
            j += 1
            u = j * 2.399963 + seed
            drift = sin(7 * spin + u * 1.7)
            a = u + (1.8 + 0.5 * base) * spin
            lat = 1.64 * ((j * 0.414214) % 1.0 - 0.5) + 0.11 * drift
            if j % 4:
                rank = 2.0  # Interior dust trails the shell during a burst, even in gold.
                if tint:
                    tone = HUE_STEP * tint + (1 if j % 7 else 0) + 0.999
            else:
                lat = 0.37 * sin(2.0 * a + seed) - 0.24 + 0.07 * drift
                tone = shell or tone
            r = cos(lat)
            x, y, z = r * sin(a), sin(lat), r * cos(a)
            xv = mt[0] * x + mt[1] * y + mt[2] * z
            yv = mt[3] * x + mt[4] * y + mt[5] * z
            zv = mt[7] * y + mt[8] * z
            b = (0.71 + 0.16 * drift) * _lit(xv, yv, zv) * smooth(zv / 0.35) * breath
            xv *= 0.92
            yv *= 0.92
        q = s / (1.0 - zv * PERSP * 0.5)
        zn = 0.45 * zv
        ext((bx + xv * q, by + yv * q, b ** SCREEN_GAMMA * light, zn if -1.0 < zn < 1.0 else (1.0 if zn > 0 else -1.0), 0.0, 0.0,
             rad * size, base, 1.0, tone, rank))
    return out




_MOONS = {}


def _moon_grains(ms, s, n, limb):
    """A moon's grains at s px its radius, in n slots: (x, y, light before SCREEN_GAMMA) about its centre (radius 1).
    Its limb is closed by limb grains (MOON_STEP apart at the size it first showed); the rest of up to five slots make
    a crescent just inside its lit limb, at MOON_CRESCENT of its radius, so its middle stays empty (no mark there
    reads as a face). The key light shades it like a planet (its own night side), at ms.peak of a planet's light,
    capped like a planet's grains (see _caps)."""
    key = (id(ms), round(s, 1), n, limb)
    if key not in _MOONS:
        if len(_MOONS) > 512:
            _MOONS.clear()
        pts = [(cos(TAU * (k + 0.5) / limb), sin(TAU * (k + 0.5) / limb), 0.0) for k in range(limb)]
        r = MOON_CRESCENT - 0.14 * sin(ms.phase) ** 2
        angle = KEY_ANGLE + 0.55 * sin(ms.parent) + 0.8 * cos(ms.phase)
        for a in (0.0, -0.45, 0.45, -0.9, 0.9)[:n - limb]:  # Its lit crescent, about the key light.
            pts.append((r * cos(angle + a), r * sin(angle + a), math.sqrt(1.0 - r * r)))
        light = [ms.peak * _lit(x, y, z) for x, y, z in pts]
        ink = [_ink(b, ms.tone, 0.5) for b in light]
        sig2 = 2.0 * BLOOM_SIGMA * BLOOM_SIGMA
        out = []
        for (x, y, _), b in zip(pts, light):
            tot = sum(w * math.exp(-s * s * ((x - px) ** 2 + (y - py) ** 2) / sig2) for (px, py, _), w in zip(pts, ink))
            out.append((x, y, b * (BLOOM_AIM * BLOOM_KNEE / max(BLOOM_AIM * BLOOM_KNEE, tot)) ** (1.0 / SCREEN_GAMMA)))
        _MOONS[key] = (ms, out)
    return _MOONS[key][1]


def _moon_shape(ms, cx, cy, s, light, rad, n, limb, tint=None, spin=0.0):
    """A moon inherits its planet's palette. Its own seed places the crescent and the bright edge."""
    out = []
    pts = _moon_grains(ms, s, n, limb)
    turn = spin * (2.2 + 0.6 * sin(ms.phase))
    ct, st = cos(turn), sin(turn)
    for i in range(n):
        if i >= len(pts):
            out.extend((cx, cy, 0.0, 0.0, 0.0, 0.0, rad, 0.5, 1.0, 1.0, 1.0))
            continue
        px, py, b = pts[i]
        tone = min(2, ms.tone + TONE_LIFT)
        if i >= limb:
            if tint:
                tone = HUE_STEP * tint + 1.999
            px, py = 0.8 * (px * ct - py * st), 0.8 * (px * st + py * ct)
            b *= 1.05 + 0.16 * sin(turn + i)
        else:
            if tint == 1:
                tone = WHITE_DUST
            b *= 0.85 + 0.15 * sin(i * TAU / limb * 2 - turn + ms.phase)
        out.extend((cx + px * s, cy + py * s, b ** SCREEN_GAMMA * light, 0.0, 0.0, 0.0, rad * 0.9, 0.5, 1.0, tone, 1.0))
    return out


CONDENSE = 1.6  # Seconds a new planet takes to draw in out of ambient dust and find its rails.
THIN = 1.0  # Seconds a landed planet takes to let go of its rails and thin into ambient dust.


def _cloud(i):
    """Grain i's place in the sparse cloud a planet condenses from and thins into: (angle, share), the same each time."""
    return 2.39996 * i, (i * 0.618034) % 1.0


def _condense(pts, orders, cx, cy, r, t, length=CONDENSE, start=0):
    """pts (rows about (cx, cy), r px the planet's radius) as they are t s into condensing: each grain starts as sparse
    ambient dust within 3 r and eases out onto its rail in its order (the limb first, then the bands, then the rings).
    No grain gathers at the centre: each falls in from its own side. start: grain 0's index, so a set keeps its cloud."""
    if t >= length:
        return pts
    out = list(pts)
    for n in range(0, len(pts), 11):
        if pts[n + 10] < 0.0:  # The finer dust arrives with the last grains.
            out[n + 2] *= smooth((t / length - 0.48) / 0.52)
            continue
        o = orders[n // 11]
        k = (t - 0.4 * length * o) / (0.6 * length)
        if k >= 1.0:
            continue
        if k <= 0.0:
            out[n + 2] = 0.0
            continue
        e = ease_out(k)
        ang, f = _cloud(start + n // 11)
        tx, ty = pts[n] - cx, pts[n + 1] - cy
        rt = math.hypot(tx, ty)
        at = math.atan2(ty, tx) if rt > 1e-6 else ang
        rs = min(3.0 * r, max(rt + 0.25 * r, r * (1.35 + 1.65 * f)))  # Sparse, within 3 r, outside its own rail.
        sa = at - 0.5 + 0.25 * (f - 0.5)
        a, rr = sa + (at - sa) * e, rs + (rt - rs) * e
        out[n], out[n + 1] = cx + rr * cos(a), cy + rr * sin(a)
        out[n + 2] = pts[n + 2] * (0.12 + 0.88 * e) * smooth(k / 0.25)
        out[n + 3] = pts[n + 3] * e
    return out


def _thin(pts, orders, cx, cy, r, t, length=THIN, start=0):
    """pts as they are t s into thinning: the reverse of condensing, the rings first and the limb last. Each grain lets
    go of its rail, drifts a little outward and round, and fades into ambient dust where it was."""
    if t <= 0.0:
        return pts
    out = list(pts)
    for n in range(0, len(pts), 11):
        o = 1.0 - orders[n // 11]
        k = (t - 0.4 * length * o) / (0.6 * length)
        if k <= 0.0:
            continue
        e = smooth(min(1.0, k))
        ang, f = _cloud(start + n // 11)
        tx, ty = pts[n] - cx, pts[n + 1] - cy
        rt = math.hypot(tx, ty)
        a, rr = math.atan2(ty, tx) + 0.3 * e, min(max(rt, 3.0 * r), rt + r * (0.2 + 0.5 * f) * e)  # Within 3 r.
        out[n], out[n + 1] = cx + rr * cos(a), cy + rr * sin(a)
        out[n + 2] = pts[n + 2] * (1.0 - e)
        out[n + 3] = pts[n + 3] * (1.0 - e)
    return out


def _bez(path, u):
    """A send strand (sx, sy, c1x, c1y, c2x, c2y, ex, ey), as DispatchState draws it, at u: (x, y, unit tangent)."""
    sx, sy, c1x, c1y, c2x, c2y, ex, ey = path
    m = 1.0 - u
    x = m * m * m * sx + 3.0 * m * m * u * c1x + 3.0 * m * u * u * c2x + u * u * u * ex
    y = m * m * m * sy + 3.0 * m * m * u * c1y + 3.0 * m * u * u * c2y + u * u * u * ey
    tx = 3.0 * m * m * (c1x - sx) + 6.0 * m * u * (c2x - c1x) + 3.0 * u * u * (ex - c2x)
    ty = 3.0 * m * m * (c1y - sy) + 6.0 * m * u * (c2y - c1y) + 3.0 * u * u * (ey - c2y)
    d = math.hypot(tx, ty) or 1.0
    return x, y, tx / d, ty / d


def _pour(pts, orders, strand, cx, cy, r, t):
    """pts (a planet's rows about (cx, cy), r px its radius) as they are t s into its birth from a send: each grain
    leaves the send form's port in its order (the limb first), rides the strand as one stream a few px wide, carries
    on along the strand's own heading to the planet and winds in round its centre onto its rail. Each grain moves on
    one smootherstep along that whole way, measured by length, so its speed never jumps where the strand ends; and no
    grain is made or lost on the way: the stream is the planet's own dust."""
    if t >= POUR:
        return pts
    out = list(pts)
    ex, ey, etx, ety = _bez(strand, 1.0)
    l1 = _strand_length(strand)
    l2 = math.hypot(cx - ex, cy - ey) + r  # By the planet's centre, not each rail: a band grain's rail wraps round.
    for n in range(0, len(pts), 11):
        j = n // 11
        f, h = (j * 0.618034) % 1.0, (j * 0.754878 + 0.31) % 1.0
        k = (t - POUR_SPREAD * (0.7 * orders[j] + 0.3 * f)) / POUR_TRAVEL
        if k >= 1.0:
            continue
        if k <= 0.0:
            out[n + 2] = 0.0
            continue
        gx, gy = pts[n] - cx, pts[n + 1] - cy
        go = smoother(k) * (l1 + l2)
        if go < l1:  # On the strand: the stream's width opens out of the port and closes at the strand's end.
            q = go / l1
            px, py, tx, ty = _bez(strand, q)
            lat = (h - 0.5) * 2.0 * POUR_WIDTH * math.sin(math.pi * q)
            x, y, w = px - ty * lat, py + tx * lat, 0.0
        else:  # Off the strand's end along its heading, bending onto its rail as it winds round the centre.
            e = (go - l1) / l2
            rot, grow = POUR_SWIRL * (1.0 - e), 1.0 + 0.8 * (1.0 - e) * (1.0 - e)
            ax = cx + (gx * cos(rot) - gy * sin(rot)) * grow
            ay = cy + (gx * sin(rot) + gy * cos(rot)) * grow
            hx, hy = ex + etx * 0.45 * l2, ey + ety * 0.45 * l2
            m = 1.0 - e
            x, y = m * m * ex + 2.0 * m * e * hx + e * e * ax, m * m * ey + 2.0 * m * e * hy + e * e * ay
            w = smooth((e - 0.25) / 0.75)
        out[n], out[n + 1] = x, y
        end = pts[n + 2]
        v = POUR_LIGHT * (0.75 + 0.25 * f)
        if end <= 0.0:  # A grain on the far side: it gives its light back before it reaches the planet.
            v *= 1.0 - smooth(w / 0.6)
        out[n + 2] = (v + (end - v) * w) * smooth(k / 0.06)
        out[n + 3] = pts[n + 3] * w
    return out


def _bang(pts, orders, cx, cy, r, t, phase=0.0):
    """pts (a planet's rows about (cx, cy), r px its radius) as they are t s into a big-bang birth. Every grain starts
    on one point of light at the centre, which swells for BANG_SEED s. The shell leads the burst. Grains spread on
    stable bearings, then curl onto their moving paths, the limb first and the rings last."""
    if t >= BANG:
        return pts
    out = list(pts)
    seed = smooth(t / BANG_SEED)
    e = t - BANG_SEED
    e = 0.0 if e <= 0.0 else 1.0 - (1.0 - min(1.0, e / BANG_OUT)) ** 3
    for n in range(0, len(pts), 11):
        j = n // 11
        # Independent steps for angle and radius spread the blast across the whole disc.
        ang, f = 2.39996 * j, (j * 0.414213562) % 1.0
        tx, ty = pts[n] - cx, pts[n + 1] - cy
        a = ang + phase + 0.55 * e * (0.5 + f) + 0.11 * sin(phase + j * 1.7)
        r0 = r * 0.16 * (0.35 + 0.65 * f) * (0.25 + 0.75 * seed)  # The point: a small ball of the grains.
        rr = r0 + (r * (BANG_REACH[0] + (BANG_REACH[1] - BANG_REACH[0]) * f) - r0) * e
        x, y = cx + rr * cos(a), cy + rr * sin(a)
        v = BANG_LIGHT * (0.1 + 0.22 * seed * seed + 1.0 * e * exp(-(t - BANG_SEED) / 0.35)) * (0.75 + 0.25 * f)
        g = smoother((t - BANG_SEED - 0.4 * BANG_OUT - BANG_SPREAD * (0.75 * orders[j] + 0.25 * f)) / BANG_IN)
        if pts[n + 10] == 2.0:
            v *= 0.28
        end = pts[n + 2]
        if g > 0.0:
            turn = 0.85 * (1.0 - g)
            px, py = cx + tx * cos(turn) - ty * sin(turn), cy + tx * sin(turn) + ty * cos(turn)
            x, y = x + (px - x) * g, y + (py - y) * g
            if end <= 0.0:  # A grain on the far side gives its light back as it arrives.
                v *= 1.0 - g
            else:
                v += (end - v) * g
        out[n], out[n + 1] = x, y
        out[n + 2] = v * (smooth(t / 0.1) if t < 0.1 else 1.0)
        out[n + 3] = pts[n + 3] * g
    return out


_LENGTHS = {}


def _strand_length(strand):
    """A strand's length in px, by 24 chords (kept per strand)."""
    if strand not in _LENGTHS:
        if len(_LENGTHS) > 64:
            _LENGTHS.clear()
        pts = [_bez(strand, i / 24)[:2] for i in range(25)]
        _LENGTHS[strand] = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:])) or 1.0
    return _LENGTHS[strand]


def _unwind(pts, orders, cx, cy, r, t, a, loop_y, scale=1.0):
    """pts as they are t s into a finished planet's way home: in the reverse order of its birth (its rings first, its
    limb last) each grain lets go of its rail and flows along one gentle curve into the loop near its point a (the
    loop parameter), spread along a stretch of the loop, and gives its light to the loop as it arrives. One
    smootherstep per grain, a shared bend, and no grain gathers at a point."""
    if t <= 0.0:
        return pts
    out = list(pts)
    for n in range(0, len(pts), 11):
        j = n // 11
        f, h = (j * 0.618034) % 1.0, (j * 0.754878 + 0.31) % 1.0
        k = (t - UNWIND_SPREAD * (0.75 * (1.0 - orders[j]) + 0.25 * f)) / UNWIND_TRAVEL
        if k <= 0.0:
            continue
        if k >= 1.0:
            out[n + 2] = 0.0
            continue
        s = smoother(k)
        sx, sy = pts[n], pts[n + 1]
        la = a + (h - 0.5) * UNWIND_BAND
        lx, ly = 60.0 * scale * sin(la), loop_y + 52.0 * scale * sin(la) * cos(la)
        dx, dy = lx - sx, ly - sy
        bow = UNWIND_BOW * (0.8 + 0.4 * f)
        mx, my = sx + 0.5 * dx - dy * bow, sy + 0.5 * dy + dx * bow  # Every grain bends the same way: one swirl.
        m = 1.0 - s
        out[n] = m * m * sx + 2.0 * m * s * mx + s * s * lx
        out[n + 1] = m * m * sy + 2.0 * m * s * my + s * s * ly
        out[n + 2] = pts[n + 2] * (1.0 + 0.35 * math.sin(math.pi * s)) * (1.0 - smooth((s - 0.7) / 0.3))
        out[n + 3] = pts[n + 3] * m
    return out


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

def panel_loop_scale(half):
    """The Panel's loop and the points where its planets send and receive dust share this scale."""
    return min(44.0, half * 0.2 + 8.0) / 60.0


class Stage:
    """Where the orbit sits, in the presence's logical pixels about its centre, how big a body is, how big its name
    is against the fan's names, and whether a whisper-thin trace of the orbit shows (the companion display). tilt
    turns the orbit in the screen's plane; warp below 0 speeds a body through the orbit's ends, so bodies on a flat
    orbit spread evenly along it rather than stack at its ends; box (half width, top, bottom) is the stage's edge, which
    every body and name stays 24 px inside except on the fitted Panel; grains is the most grains a body takes."""
    def __init__(self, rx, ry, cy, size, name_scale, grain_rad=1.0, trace=0, tilt=0.0, warp=0.0, box=None,
                 grains=176, dim=1.0, names=True, stands=False, rings=None, hint=None, name_room=150.0, rooms=None,
                 arc=0.0, base=None, panel=False):
        self.base = base or self  # A fitted copy keeps its parent stage's identity for CRESCENT/ORRERY checks.
        self.panel = panel
        self.loop_scale = panel_loop_scale(box[0]) if panel else 1.0
        self._fitted = {}
        self.arc = arc  # A crescent: the orbit shows only this half angle about its front; see at() and whole().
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

    def fitted(self, half_w):
        """A cached copy of this stage narrowed to stay inside half_w logical px of Rook's centre (such as the rail).
        The orbit keeps inside it at its widest, as it spreads for many threads (see count_scale)."""
        key = max(100, int(round(half_w)))
        if (found := self._fitted.get(key)) is not None:
            return found
        limit = max(72.0, float(key) - 28.0)
        box = (min(self.box[0], float(key)), self.box[1], self.box[2]) if self.box else None
        rings = tuple((min(r, limit), seats) for r, seats in self.rings) if self.rings else None
        rooms = tuple((most, min(room, limit)) for most, room in self.rooms) if self.rooms else None
        found = Stage(
            rx=min(self.rx, limit / count_scale(math.inf)[1]), ry=self.ry, cy=self.cy, size=self.size,
            name_scale=self.name_scale, grain_rad=self.grain_rad, trace=self.trace, tilt=self.tilt, warp=self.warp,
            box=box, grains=self.grains,
            dim=self.dim, names=self.names, stands=self.stands, rings=rings, hint=self.hint,
            name_room=min(self.name_room, limit), rooms=rooms, arc=self.arc, base=self.base, panel=self.panel)
        self._fitted[key] = found
        return found

    def room_for(self, n):
        """API: the name room for n threads on a ring stage with rooms (see use)."""
        return next(r for most, r in self.rooms if most is None or n <= most)

    def inside(self, k):
        """Whether seat k lies inside the window, not in the rows under it."""
        self.seat(k)
        return self._bottoms[k] <= self.box[2] - EDGE_CLEAR + 0.5

    def use(self, room):
        """API: seat with this name room (a width from rooms), each room with its own seats, solved once and kept. A
        flock keeps its own room (see Familiars._respace); a stage may serve more than one flock."""
        if not self.rooms:
            return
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

    def at(self, th, spread=1.0, fit=None):
        """Orbit place for angle th: x, y, and depth z (1 in front, below the loop; -1 behind, above it). spread
        widens the orbit as the count rises."""
        if self.arc:  # A crescent: the whole round maps onto the front arc, so a body crosses it left to right, at an
            th = math.asin((2.0 * arc_u(th) - 1.0) * sin(self.arc))  # even pace across, so none crowd at its ends.
        th = th + self.warp * sin(2.0 * th)
        z = cos(th)
        if fit:
            x, y = peek.seat(sin(th), z, fit, self.base is CRESCENT)
            return x, y, z
        x, y = self.rx * spread * sin(th), self.ry * (0.6 + 0.4 * spread * spread) * z
        if self.tilt:
            c, s = cos(self.tilt), sin(self.tilt)
            x, y = x * c - y * s, x * s + y * c
        return x, self.cy + y, z


TRACE = 150  # Grains in the orbit's line (see TRACE_LIGHT); a finished planet's ripple lifts these same grains.
HINT_BOX = (52.0, 41.0, 49.0)  # The main overlay's "LAST ANSWER" hint under the loop: half width, ink top and bottom.


# The main overlay. Its window (740 x 370) starts at the screen's top edge and the loop rests about 67 px below it, so
# nothing sits above the loop. Few sit close and the rings widen with the count: four seats 110 px out (right, left,
# below right, below left), then six at 190 px, then the rest at 270 px, each ring opening only when the one inside
# is full, flattened downward to fit the window. A body stands at STANDS' share of the loop's height and a little
# under the loop's brightness, so the loop stays the hero.
RINGS = ((110.0, 4), (190.0, 6), (270.0, None))  # (radius, seats); the last ring holds the rest.
NAME_ROOMS = ((3, 240.0), (6, 200.0), (None, 150.0))  # The main overlay's name room by thread count: few, wider.
OVERLAY = Stage(rx=290.0, ry=70.0, cy=70.0, size=11.0, name_scale=1.0, grain_rad=1.12, tilt=0.21, warp=-0.3,
                grains=160, trace=TRACE, box=(370.0, -67.0, 303.0), stands=True, rings=RINGS, dim=1.0, hint=HINT_BOX,
                rooms=NAME_ROOMS)
# The companion stage (logical px; it draws at 2x): bodies STAGE_WORLD of 24 px a radius, on a wide, flat orbit
# tilted 12 degrees, out to about 80 px from its edges. Seated evenly from 30 degrees off its top, none sits straight
# above or below the loop, where the title block and the send fan live.
STAGE_WORLD = 0.85  # The stage's world size: body, rings and moons together; names keep theirs (the owner, 2026-12-06).
COMPANION = Stage(rx=300.0, ry=105.0, cy=-12.0, size=24.0 * STAGE_WORLD, name_scale=0.8, grain_rad=1.22,
                  tilt=0.21, trace=TRACE, box=(385.0, -172.0, 188.0), name_room=300.0)
# The always-on main overlay: the main overlay's place and sizes at 0.6 of its brightness (0.9), with no names.
ALWAYS = Stage(rx=290.0, ry=70.0, cy=70.0, size=11.0, name_scale=1.0, grain_rad=1.12, tilt=0.21, warp=-0.3,
               grains=120, dim=0.54, names=False, box=(370.0, -67.0, 303.0), stands=True, rings=RINGS,
               hint=HINT_BOX, rooms=NAME_ROOMS)
# The main overlay's two orbits. Docked at the top of the monitor, a hover opens the crescent: the front arc only,
# below the loop, each planet crossing it left to right, dissolving into dust at its right end and forming again at
# its left, so none passes behind the loop or above the monitor's edge. Its view unfurls (see _trace_rows and fold).
# Down round a send's presence there is room for the orrery: a whole flat round, its far side passing behind, opening
# on a ripple (see fold and wave_rows). The orrery turns about the send's presence, far below the window's top (183 px
# on a 768 px monitor): its box's top sits clear of its far side, so no planet is pulled off the orbit's line.
CRESCENT = Stage(rx=272.0, ry=62.0, cy=20.0, size=15.0, name_scale=1.0, grain_rad=1.12, trace=TRACE, grains=160,
                 box=(370.0, -67.0, 303.0), hint=HINT_BOX, arc=1.5)
ORRERY = Stage(rx=250.0, ry=66.0, cy=24.0, size=15.0, name_scale=1.0, grain_rad=1.12, trace=TRACE, grains=160,
               warp=-0.22, box=(370.0, -120.0, 303.0), hint=HINT_BOX)
MAIN_ORBITS = (CRESCENT, ORRERY)
# The Panel shares the Orrery's motion. At the front, a hovered world needs 30 px for its moons and 21 for its name.
PANEL = Stage(rx=250.0, ry=65.0, cy=0.0, size=10.5, name_scale=0.9, grain_rad=1.12, trace=TRACE, grains=160,
              warp=-0.12, tilt=-0.045, box=(370.0, -112.0, 112.0), base=ORRERY, panel=True)
EDGE_U = 0.035  # A crescent's ends: a planet fades out over this share of the round as it leaves, and in as it comes.
HOVER_LIFT = 0.16  # On a main overlay orbit a hovered planet rises toward you by this share of its size,
HOVER_DIM = 0.45  # the others dim by this share, and the orbit eases to a stop while the pointer rests on it.


def arc_u(theta):
    """Where theta falls along a crescent, 0 at its left end to 1 at its right: theta 0 is its middle, and pi the seam
    at its ends, so the first planet seated (at 0) starts whole."""
    return ((theta + math.pi) % TAU) / TAU


def whole(stage, theta):
    """How whole a planet at theta is on a crescent: 0 at the arc's ends, 1 between them; 1 on any other stage."""
    if not stage.arc:
        return 1.0
    u = arc_u(theta)
    return smooth(u / EDGE_U) * smooth((1.0 - u) / EDGE_U)


def _dim(data, dim):
    """One planet's rows lit by dim: every grain in place, all scaled by one factor."""
    out = list(data)
    out[2::11] = [v * dim for v in out[2::11]]
    return out


LOOP_BOX = (70.0, 32.0)  # The loop's half extent, grains and all, about its centre.
HINT_CLEAR, LOOP_CLEAR, EDGE_CLEAR = 16.0, 20.0, 20.0  # The least gap from a seat's boxes to the hint, loop, edges.
NAME_FLOOR = 120.0  # The least room a name has, in px, wherever it sits.
NAME_FADE = 32.0  # A lone word wider than its room is cut there and fades out over its last this many px.
NAME_SIZE = 0.85  # API: names letter at this share of the stage's name_scale, so the bodies lead (labels as before).
NAME_LIGHT = 0.90  # Names show at this share of their brightness, except the hovered body's.
SMALL_WORDS = {"of", "the", "a", "an", "and", "for", "to", "on", "in", "from", "with", "its", "their", "this", "that",
               "at", "by", "or", "is", "as", "into", "through"}  # Never the last word shown.
NAME_SPACE = 24.0  # The least gap between two names on one row, in px at name scale 1: more than a word space.
DRIFT = 2.0  # A seated body's slow drift about its seat, in px.
ORBIT = 0.052  # Radians a second round the loop. Every body keeps the same pace, so seats never close up.
# The orrery turns as one, from rest. It holds still while a genesis wave runs out to it, and starts to turn as the
# wave meets its line: its pace eases up over about SPIN_EASE s to ORRERY_SPIN, with no jump. The seats pick up
# speed as the send ends. Their dust keeps turning as it falls into the presence (see fold).
ORRERY_SPIN = 0.09  # Radians a second.
SPIN_EASE = 0.7  # Seconds: the time constant of the critically damped ease.
INFOLD = 2.0  # Seconds the orrery takes to spiral in.
LOOP_TOP = -26.0  # The loop's top, about its centre: nothing on a ring stage rises above it.
LOOP_OUTLINE = [(60.0 * sin(TAU * i / 64), 52.0 * sin(TAU * i / 64) * cos(TAU * i / 64)) for i in range(64)]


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
    """The boxes about a planet's centre that its whole system (rings and moonlets) takes at tall px across, with DRIFT
    all round: ((x0, y0, x1, y1), row box). An asking planet's moonlets hold still in their orbits: its row is empty."""
    r = tall / 2.0 * 1.08  # The seed may make a planet 8% larger.
    box = (-SYSTEM * r - DRIFT, -SYSTEM_TALL * r - DRIFT, SYSTEM * r + DRIFT, SYSTEM_TALL * r + DRIFT)
    return box, (-DRIFT, -DRIFT, DRIFT, DRIFT)


NAME_GAP = 8.0  # A name's top below its parent body's bottom, in px.
NAME_MID = 0.85  # A name's brightness at mid depth: 0.7 behind, 1.0 in front.
LOOP_H = 60.0  # The resting loop's height on the main overlay, in px.
# A parent body's height (dome and arms, without its young) against the loop's, by the most threads it shares with.
STANDS = ((3, 0.55), (6, 0.48), (None, 0.40))


def stands_px(n):
    """How tall a parent body stands on the main overlay with n threads: never under 24 px."""
    return max(24.0, next(f for most, f in STANDS if most is None or n <= most) * LOOP_H)


def extent(plan):
    """A planet at rest, per unit of its radius: (half width, top, bottom, centre y, disc radius, height). It stands
    its disc's height; its system (rings and moonlets) sets its width, top and bottom."""
    return SYSTEM, -SYSTEM_TALL, SYSTEM_TALL, 0.0, 1.0, 2.0


def count_scale(n):
    """(body size, orbit width) for n threads: bodies shrink and the orbit widens a little as the count rises, so
    many threads still read. No cap: past twelve they stop changing and simply share the ring."""
    k = max(0.0, min(1.0, (n - 3) / 9.0))
    return 1.0 - 0.3 * k, 1.0 + 0.16 * k


def budget(bodies, young, cap=176, fixed=0):
    """Grains per planet, per moonlet and per hair for this many on screen (no hair: always 0). fixed is what else the
    stage draws. Everything together stays inside POOL, with room for one planet arriving and one crossfading. Fewer
    grains each as the count rises, never a cap on the count."""
    room = POOL - fixed - MOON_GRAINS * young
    b = int(max(24, min(cap, room / (bodies + 2.0))))  # Two planets' room spare: one arriving, one crossfading.
    return b, MOON_GRAINS, 0


# ---------------------------------------------------------------------------------------------------------------------
# Bodies.
# ---------------------------------------------------------------------------------------------------------------------

class Young:
    """A small world on its own orbit about its parent (see Familiars._young_rows)."""
    __slots__ = ("cid", "born", "gone", "place", "slot", "grains", "hair", "nh", "box", "spec", "k", "at", "sparks",
                 "limb")

    def __init__(self, cid, born, k, parent):
        self.cid, self.born, self.gone = cid, born, None
        self.place = None  # Its place among its parent's moonlets, 0 innermost; step() eases it to its share.
        self.slot = self.hair = None  # API: hair is always None and nh 0. Nothing joins a moonlet to its parent.
        self.nh = 0
        self.grains = None
        self.spec = moon_spec(cid, parent)
        self.k = k
        self.at = None  # (x, y, z, radius px) on the last frame drawn.
        self.limb = None  # Its limb's grain count, set on its first frame and kept, so no grain jumps as it scales.
        self.box = None  # The box it took on the last frame drawn, so a detail line keeps off it.
        self.sparks = None  # Its sparkle slots' rows while its slot holds (see Familiars._young_rows).


class Body:
    def __init__(self, tid, name, family, born, origin, seat, stage, seed):
        self.tid, self.name, self.family, self.plan = tid, name, family, PLANET
        self.spec = planet_spec(tid)
        # API: origin is only whether it was born on screen (it then condenses at its seat); its value is not used.
        self.born, self.origin, self.stage = born, origin, stage
        r = random.Random(seed)
        self.rhythm = 1.0  # Its spin and its moonlets' laps keep the generator's periods.
        self.phase = r.uniform(0, 40.0)
        self.joined = born  # When it joined: a newborn waits SEAT_WAIT s at most for a clear place (see step).
        self.moon_lead = 0.0  # Its moons' lead on its clock: how far they drifted on while it held still.
        self.rate = 1.0
        self.theta = seat  # Orbit angle now; it eases toward its seat as the set changes.
        self.xy = self.xy_from = self.seat_k = None  # Its ring seat, where it left from, and the seat's number.
        self.sparks = None  # Its sparkle slots' rows while its slot and grains hold (see Familiars._sparks).
        self.seat = seat
        self.seat_from, self.seat_at = seat, born
        self.asking_at = self.answered_at = None
        self.finish_at = None
        self.merged = False  # A finished planet's first dust has reached the loop: its shimmer and ripple have left.
        self.feed = None  # (strand, at): born from a send, its grains pour along that strand from the send form.
        self.bang_at = None  # Born in a big bang at its seat at this time (see Familiars.bang).
        self.entry = None  # Finishing: the loop parameter where its dust pours in (see Familiars.finish).
        self.attend = []  # Times it was spoken to (a send): nothing new draws for these.
        self.flare = None  # (angle, at): the limb on that side rises as a pulse leaves (see Familiars.beam).
        self.beam_next = -math.inf  # The soonest its next pulse may leave: pulses are 0.4 s apart, extras queue.
        self.young = []
        self.slot = self.grains = None
        self.rails = None  # The rails its grains were built for (see rails()): a change crossfades to the new set.
        self.last = None
        self.orbit_fit = None
        self.seed = seed
        self.shrink, self.spread = 1.0, 1.0  # Its size and its orbit's width for the number of threads on screen.
        self.old = None  # (slot, grains, since): the grain set it crossfades out of after a new budget.
        self.low = reach(self.plan) * (stage.size if stage else 1.0)  # How far below its centre its body ends.
        self.name_a = 1.0  # Its name's alpha: it fades over 0.3 s while the name would sit on the loop.
        self.name_at = None  # When its name first showed: a body born from a strand holds it back until it is clear.
        self.name_half = 0.0  # Half the width of its shown text (see Familiars._cut).
        self.full = 0.0  # Half its whole name's width.
        self.half = 0.0  # Half the width its name draws: its shown text, or its room when one word is wider.
        self.shown, self.cut, self.shown_key = name, None, None  # Its shown text, the width a lone word is cut at.
        self.room_w = 150.0  # Its name room's width (see Familiars._rooms).
        self.was, self.was_at = None, 0.0  # Its last shown text (text, half, cut), cross-fading out since was_at.
        self.span = (-1e9, 1e9)  # The stretch its name draws in (see Familiars._cut).
        self.fit = None  # On an orbit, the px of its name that show where its stretch cannot hold it (see _placed).
        self.swap = 0.0  # How far a hovered cut name has given way to its detail (see details).
        self.told = False  # Whether details() placed its detail on the last call: only then does a cut name give way.
        self.model, self.doing, self.since = None, None, born  # For the detail line on hover.
        self.ask_p = 0.0  # The asking ramp (how far its spin has stopped), moved by step().
        self.behind = 0.0  # How far it is dimmed for passing behind the loop.

    # Where it is, how big, and how it is turned. -------------------------------------------------------------------
    def asking(self, now):
        """How far it has turned to the loop and gone still, 0 to 1 (eased over 1.3 s in, 1 s out)."""
        return smoother(self.ask_p)

    def _ramp(self, now, dt):
        """Move the asking ramp toward the state now. It moves at a set pace from wherever it is, so a planet can ask,
        be answered and ask again any number of times without a jump."""
        on = self.asking_at is not None and now >= self.asking_at and (self.answered_at is None or
                                                                         now < self.answered_at)
        want = 1.0 if on else 0.0
        self.ask_p = min(want, self.ask_p + dt / 1.3) if want > self.ask_p else max(want, self.ask_p - dt / 1.0)

    def breath(self, now):
        """Its limb's and bands' light while it asks: a first swell from 1 to 1.35 in 0.6 s, then from 1.35 to 0.55
        and back every 2.0 s. Answered, it eases back to 1 over 0.5 s."""
        if self.asking_at is None or now < self.asking_at:
            return 1.0

        def wave(t):
            c = t % ASK_BREATH
            if c < ASK_RISE:
                lo = 1.0 if t < ASK_BREATH else ASK_LOW
                return lo + (ASK_HIGH - lo) * smooth(c / ASK_RISE)
            return ASK_LOW + (ASK_HIGH - ASK_LOW) * (1.0 - smooth((c - ASK_RISE) / (ASK_BREATH - ASK_RISE)))
        if self.answered_at is None or now < self.answered_at:
            return wave(now - self.asking_at)
        v = wave(max(0.0, self.answered_at - self.asking_at))
        return v + (1.0 - v) * smooth((now - self.answered_at) / 0.5)

    def mats(self):
        """(surface, rings, bands, flow) for _planet_shape: the surface turns about its tilted axis on its own clock,
        the rings hold still, and the bands' grains flow the same way as the surface turns."""
        sp = self.spec
        spin = TAU * self.phase / sp.lap
        tilt = _mul(_rz(sp.tilt), _rx(-sp.pitch))
        return _mul(tilt, _ry(spin)), _mul(_rz(sp.ring_roll), _rx(-sp.ring_pitch)), tilt, -spin

    def moon_plane(self):
        """The plane its moonlets orbit in: rolled a little with its rings or its axis, and open to MOON_ASPECT, so a
        moonlet never touches the disc and the disc hides it only while it passes behind."""
        sp = self.spec
        return _mul(_rz(0.25 * (sp.tilt if sp.rings == "none" else sp.ring_roll)), _rx(-math.asin(MOON_ASPECT)))

    def home(self, now, ahead=0.0):
        """Its seat's place (x, y, z) at now, or ahead seconds later if nothing changes meanwhile."""
        st = self.stage
        if st.rings:  # Its ring seat, eased from the last one, with a slow drift of its own.
            k = smoother((now + ahead - self.seat_at) / GLIDE)
            (fx, fy), (sx, sy) = self.xy_from or self.xy, self.xy
            ph = self.phase
            return (fx + (sx - fx) * k + DRIFT * sin(0.13 * ph), fy + (sy - fy) * k + DRIFT * sin(0.17 * ph + 1.0),
                    1.0)
        theta = self.theta
        if ahead:  # The orbit's pace and the seat's own ease, as step() moves them.
            k = smoother((now + ahead - self.seat_at) / GLIDE)
            theta = self.seat_from + ORBIT * ahead + (self.seat - self.seat_from) * k
        return st.at(theta, self.spread, self.orbit_fit)

    def place(self, now):
        """Screen centre (x, y) about the presence, depth z, and size in px per unit of its radius. It condenses at
        its seat: nothing travels."""
        st = self.stage
        x, y, z = self.home(now)
        size = self.size(z) * (1.0 + HOVER_LIFT * getattr(self, "lift_k", 0.0))
        if self.orbit_fit:
            crescent = st.base is CRESCENT
            return x, y, z, size * self.orbit_fit["crescent_scale" if crescent else "scale"]
        if st.panel:
            # Keep the centre on the trace. A new world can join a wide orbit before its size catches up.
            hw, _, bottom = st.box
            side = (hw - abs(x) - 2.0) / SYSTEM
            foot = (bottom - y - NAME_GAP - 14.0 * st.name_scale - 1.0) / SYSTEM_TALL
            return x, y, z, min(size, side, foot)
        if st.box is not None:
            # The orbit gives way at the stage's edge: the planet and its moonlets stay 24 px inside. Its name never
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

    def system(self):
        """Its system's half width and half height in its radii, from what it has: with a moon, the moons' orbit
        (SYSTEM, SYSTEM_TALL); without, its disc and rings (BARE)."""
        return (SYSTEM, SYSTEM_TALL) if any(y.gone is None for y in self.young) else BARE

    def name_span(self, x, half=None):
        """Where its name draws (left, right) under its body at x: centred, or slid to stay inside its room's stretch
        (24 px inside the stage's edge, and clear of the loop and its neighbours on an orbit). half: another text's
        half width (a changed text's outgoing one), else its own."""
        half = self.half if half is None else half
        lo, hi = self.span
        if hi - lo < 2.0 * half:  # Its stretch is narrower than its name for now: centred on a ring, else cut there.
            if not self.stage.rings:
                return lo, hi
            x0 = x - half
        else:
            x0 = max(lo, min(hi - 2.0 * half, x - half))
        if self.stage.box is not None and not self.orbit_fit:
            edge = self.stage.box[0] - 24.0
            x0 = max(-edge, min(edge - 2.0 * half, x0))
        return x0, x0 + 2.0 * half

    def size(self, z, unfurl=1.0):
        """Its radius in px at depth z: the seat count sets it, and its seed may change it by 8% either way."""
        if self.stage.stands:  # Its disc's height is the loop's share for the count.
            return stands_px(1) / extent(self.plan)[5] * self.shrink * unfurl * self.spec.size
        return self.stage.size * self.shrink * (1.0 + 0.16 * z) * unfurl * self.spec.size

    def room(self, x, y, size, pad=0.0):
        """The boxes it takes at (x, y) at size, each pad wider all round: its disc and rings, its moonlets' orbits and
        its name."""
        r = reach(self.plan) * size + pad
        boxes = [(x - r, y - r, x + r, y + r)]
        n = sum(1 for yg in self.young if yg.gone is None)
        if n:
            out, up = trail_reach(self.plan, n, size)
            boxes.append((x - out - pad, y + up - pad, x + out + pad, y - up + pad))
        top = y + extent(self.plan)[2] * size + NAME_GAP
        x0, x1 = self.name_span(x)
        boxes.append((x0 - pad, top - pad, x1 + pad, top + 14.0 * self.stage.name_scale + pad))
        return boxes

def trail_reach(plan, n, s):
    """How far a planet's moonlets reach out from its centre, and how high (px, negative up), at s px its radius."""
    return SYSTEM * s, -SYSTEM_TALL * s


def reach(plan, young=False):
    """A planet's disc and rings about its centre, in its radii (its moonlets: see trail_reach)."""
    return 1.95


# ---------------------------------------------------------------------------------------------------------------------
# The flock: every body, its young, their hairs and the asking filaments, written into the pool as dust rows.
# ---------------------------------------------------------------------------------------------------------------------

class Familiars:
    def __init__(self, stage=OVERLAY, loop_y=0.0, measure=None, gid0=0, measure_label=None):
        """measure(name) is a name's width in px in the stage's lettering, and measure_label(text) a label's (the
        landed and detail lines); gid0 is the instance number the dust shader gives the pool's first slot (0 when
        flights rows come first among the extra rows)."""
        self.stage, self.loop_y = stage, loop_y
        self.orbit_fit = None
        self.measure = measure or (lambda name: 10.0 * len(name) * stage.name_scale * NAME_SIZE)
        self.measure_label = measure_label or (lambda text: 0.82 * self.measure(text))
        # The shader makes about one grain in eight a sparkle by its instance number; planets keep them, as the loop
        # does. Only a pulse evens its sparkle slots out (see pulse_rows).
        self.gid0 = gid0
        self.pool = Pool()
        self.bodies = {}
        self.native = False  # Rust assigns the seats and builds the grains for this roster.
        self.order = []
        self.due = None  # (at, ids): bodies added since the last pass, budgeted and seated together (see _flush).
        self.room = None  # Its name room on a ring stage with rooms: kept until a seat must fall under the window.
        self.lap_at = []  # API: kept for the overlay; the model asks for no lap of light now (see hits).
        self.beams = []  # (tid, at, a, flight): pulses of light from a planet to the loop (see beam).
        self.hits = []  # API: (u, at, strength) where and when a pulse reaches the loop (see shimmer).
        self._pulses = set()  # The overlay's pulses already taken in (see pulse_rows).
        self.quiet = 0.0  # How far the other planets have settled while one asks.
        self.landed = {}  # {flight id: Landed}: finished work, shown as quiet lines on the companion stage.
        self.open_k = 1.0  # API: how far the view has opened, 0 to 1: the orbit's line opens out of the loop with it.
        self.hush = 0.0  # API: how far a send's fan hushes the names, 0 to 1. A newborn's name still shows (see names).
        self.closing = False  # API: the view closes (open_k falls): the orrery then spirals in (see fold).
        self.return_seats = None
        self.spin = self.spin_v = 0.0  # The orrery's pace, a share of ORRERY_SPIN, and its rate of change.
        self.ripples = []  # (orbit angle, at): a finished planet's ripple, running both ways round the orbit's line.
        self.shocks = []  # When genesis bursts: its wave runs out from the loop across the orbit (see shock).
        self.throws = []  # (tid, at): Rook's sends thrown as orbs from the loop into planets in flight (see throw).
        self._ring = None  # (spread, the orbit's line sampled for the genesis wave): see wave_rows.
        self.trace_slot = None  # The orbit's line, in slots of its own (taken on first use).
        self.trace_spread = 1.0  # The orbit line's width, eased as the planets' is.
        self.ring_w = [0.0] * len(stage.rings or ())  # Each ring line's light, eased (see _orbit_at).
        self.landed_t, self.fold = None, None  # When the landed layout last ran (its glide); the fold line.
        self.hovered, self.hover_a = None, 0.0  # The body under the pointer, and its detail line's alpha.
        self.hover_k = 0.0  # How far the orbit has stopped and the others dimmed for a hovered planet (main orbits).
        self._wraps = (None, {})  # The hovered body's wraps, kept while its texts and the lettering hold (see details).
        self.gid0 = gid0
        self.light = False  # Set for the light theme: ink-gold rows.
        self.nb, self.ny, self.nh = budget(1, 0, stage.grains, stage.trace)
        self.last_t = None
        self.name_cuts = []  # Per name from the last names(): the width it is cut at, or None (see names).
        self.name_families = []  # Per name from the last names(): its body's family, for its colour.
        self._rooms_key = None  # The thread list the name rooms were last solved for (see _cut).

    # Events. --------------------------------------------------------------------------------------------------------
    def add(self, tid, name, family, at, origin=None, seat=None, later=False):
        """A new body. Its budget and seat wait for one pass with every body that arrives before the next frame (see
        _flush); later leaves them to placed()."""
        seed = sum(map(ord, tid)) * 7919 % 100003
        if seat is None:
            seat = self._nearest_seat(origin) if origin is not None else random.Random(seed).uniform(0, TAU)
        b = Body(tid, name, family, at, origin, seat, self.stage, seed)
        b.orbit_fit = self.orbit_fit
        b.spread = self.trace_spread  # It joins on the orbit's line as drawn now, and eases with it from there.
        b.shrink = next((o.shrink for o in self.bodies.values() if o.finish_at is None), 1.0)  # At the others' size.
        b.name_half = self.measure(name) / 2.0
        if later:
            self._flush()  # The bodies due before it come first, as they arrived.
        self.bodies[tid] = b
        self.order.append(tid)
        if not later and not self.native:
            self.due = (at, (self.due[1] if self.due else ()) + (tid,))
        return b

    def _flush(self):
        """The bodies added since the last pass take their budget and seats in one pass, before anything reads or
        changes the budget: the frame (step) and every budget change (_rebudget) come here first."""
        if self.due is None:
            return
        at, ids = self.due
        self.due = None
        every = self.bodies  # Make room first: the others shrink to the new count's share.
        self.bodies = {tid: b for tid, b in every.items() if tid not in ids}
        self._rebudget(at, coming=sum(1 for tid in ids if tid in every and every[tid].finish_at is None))
        self.bodies = every
        self._rebudget(at)
        order = self.order
        for k in range(1, len(ids) + 1):  # Seated one at a time, in arrival order, as each would be alone.
            self.order = [tid for tid in order if tid not in ids[k:]]
            self._respace(at)
        self.order = order

    def needed_height(self):
        """API: the window height in px the stage needs for the bodies here now: its own (370 on the main overlay), or
        more once a seat lies in the rows under it, so the overlay can grow its window downward. None with no box."""
        st = self.stage
        if st.box is None:
            return None
        hw, top, bottom = st.box
        feet = []
        if st.rings and st.rooms and self.room is not None:
            st.use(self.room)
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
        """A moonlet for subagent cid, seeded by its parent tid and its own id."""
        b = self.bodies[tid]
        taken = {y.k for y in b.young if y.gone is None}
        y = Young(cid, at, next(k for k in range(len(taken) + 1) if k not in taken), b.spec.phase)
        b.young.append(y)
        self._rebudget(at)

    def retire(self, tid, cid, at):
        b = self.bodies[tid]
        for y in b.young:
            if y.cid == cid and y.gone is None:
                y.gone = at  # It thins into dust on its orbit.

    def ask(self, tid, at):
        b = self.bodies[tid]
        b.asking_at, b.answered_at = at, None  # A planet can ask again after an answer.
        self.beam(tid, "in", at)  # The question goes to the loop as a pulse; then stillness and the breath.

    def answered(self, tid, at):
        self.bodies[tid].answered_at = at

    def attend(self, tid, at):
        """A send to the thread: Rook's own send fan shows it, so the planet draws nothing new."""
        b = self.bodies[tid]
        b.attend = [t for t in b.attend if at - t < 2.6]  # Spent ones go here too: step prunes only while it shows.
        b.attend.append(at)

    def beam(self, tid, way, at):
        """API: the thread reported (way "in": an update, a completion, a new question): one short straight packet of
        light leaves its limb for the loop's nearest point, and where it lands the loop shimmers (see shimmer). A
        send (way "out") draws nothing new. Pulses from one planet leave at least BEAM_GAP apart; extras queue."""
        b = self.bodies.get(tid)
        if self.native or way != "in" or b is None:
            return
        self._flush()  # A due body has no place yet.
        # Spent pulses and hits go here too, before the queue's clamp: step prunes them only while the view shows.
        self.beams = [bm for bm in self.beams if at < bm[1] + 1.5 * bm[3] + 0.1]
        self.hits = [h for h in self.hits if at < h[1] + SHIMMER_TIME]
        at = max(at, b.beam_next)
        b.beam_next = at + BEAM_GAP
        x, y = (b.last[0], b.last[1]) if b.last else b.place(at)[:2]
        a = self._hit(x, y)
        self.beams.append((tid, at, a, BEAM_TIME))
        self.hits.append((a / TAU, at + BEAM_TIME, SHIMMER_PEAK))  # The hit flashes as the head arrives.

    def shimmer(self, u, now):
        """API: how much brighter the loop's grain at u (0 to 1 along the loop, see hits) is now, as a share of its
        own light: a Gaussian bump of sigma SHIMMER_SIGMA (a share of the path) runs both ways from each hit, from
        +55% at the hit down to nothing once it is half the path away, over SHIMMER_TIME s, eased out. Bumps add and
        then soft-clip, so the total never passes +70%. Only brightness changes: the loop's grains never move."""
        total = 0.0
        for hu, at, strength in self.hits:
            age = now - at
            if not 0.0 <= age < SHIMMER_TIME:
                continue
            f = 0.5 * ease_out(age / SHIMMER_TIME)  # How far each front has run, as a share of the path.
            d = abs((u - hu + 0.5) % 1.0 - 0.5)  # The way round from the hit, either way.
            total += strength * smooth(age / 0.08) * (1.0 - f / 0.5) * exp(-0.5 * ((d - f) / SHIMMER_SIGMA) ** 2)
        if total <= SHIMMER_PEAK:
            return total
        return SHIMMER_PEAK + (SHIMMER_MOST - SHIMMER_PEAK) * math.tanh((total - SHIMMER_PEAK) /
                                                                         (SHIMMER_MOST - SHIMMER_PEAK))

    def shimmer_at(self, x, y, now, longer):
        """API: the shimmer on a presence form that is not the resting loop (a send, listening, thinking, speaking):
        how much brighter its grain at (x, y) is now, as a share of its own light. From each hit point a Gaussian
        bump of sigma SHIMMER_FORM_SIGMA times longer (the form's longer side, px) runs out through the form by
        straight-line distance, across longer in SHIMMER_FORM_RUN s, from +55% down to nothing over SHIMMER_TIME s.
        Bumps add and soft-clip as on the loop. Only brightness changes; nothing is drawn where the form has no
        grain."""
        total, sigma = 0.0, max(1.0, SHIMMER_FORM_SIGMA * longer)
        for hu, at, strength in self.hits:
            age = now - at
            if not 0.0 <= age < SHIMMER_TIME:
                continue
            a = TAU * hu
            lx, ly = self.loop_at(a)
            reach = 0.5 * longer / (math.hypot(lx, ly) or 1.0)
            if reach < 1.0:  # A form smaller than the loop, such as genesis's ball: the bump starts at its edge.
                lx, ly = lx * reach, ly * reach
            d = math.hypot(x - lx, y - ly)
            f = longer * ease_out(min(1.0, age / SHIMMER_FORM_RUN))
            total += strength * (1.0 - age / SHIMMER_TIME) * exp(-0.5 * ((d - f) / sigma) ** 2)
        if total <= SHIMMER_PEAK:
            return total
        return SHIMMER_PEAK + (SHIMMER_MOST - SHIMMER_PEAK) * math.tanh((total - SHIMMER_PEAK) /
                                                                         (SHIMMER_MOST - SHIMMER_PEAK))

    def shock(self, at):
        """API: the loop burst at at for a send that starts a thread (devs_pack's genesis form): its wave runs out
        in the orbit's own shape and meets all of it at once, WAVE_TRAVEL s later: the line flashes where it is, on the planets' own orbit (see
        _shock_lift and wave_rows). A
        planet born on screen soon after is born in a big bang (see bang)."""
        if at not in self.shocks:
            self.shocks = [s for s in self.shocks if at < s + SHOCK_LINK] + [at]

    def shocked(self, now):
        """API: whether a genesis wave left in the last SHOCK_LINK s (or is due): a birth now is that send's planet."""
        return any(now - s < SHOCK_LINK for s in self.shocks)

    def bang(self, tid, at):
        """API: tid's new planet is born at its seat in a small big bang (see _bang): a point of light swells there,
        bursts outward and falls back in onto the planet's rails, and a ripple leaves its seat both ways round the
        orbit as it bursts. It takes its seat at once, with no glide. Its name waits until it has formed."""
        self._flush()
        b = self.bodies.get(tid)
        if b is None or b.finish_at is not None:
            return
        if self.native:
            b.bang_at = at
            return
        b.seat_from, b.theta, b.xy_from = b.seat, b.seat, b.xy
        x, y = b.place(at)[:2]
        if self.shocks:  # Its seat gathers light as the wave nears, and bursts as the wave meets the orbit.
            at = max(at, max(self.shocks) + WAVE_TRAVEL - BANG_SEED)
        if b.origin is None:
            b.origin = (x, y)
        b.bang_at, b.feed = at, None
        b.born = at + BANG - CONDENSE  # Its name shows as the last of its grains find their rails.
        b.joined = at - SEAT_WAIT  # Its seat is chosen: it never waits for room.
        b.name_at, b.name_a = None, 0.0
        self.ripples.append((self._orbit_angle(x, y), at + BANG_SEED))

    def throw(self, tid, at):
        """API: Rook's send to tid's planet in flight leaves the loop at at: an orb of energy flies from the loop's lobe
        into the planet's limb (see _throw_rows), and the planet glows as it lands (see _body_rows)."""
        self._flush()
        b = self.bodies.get(tid)
        if b is None or b.finish_at is not None:
            return
        if (tid, at) not in self.throws:  # Spent ones go here too: step prunes only while the view shows.
            self.throws = [th for th in self.throws if at < th[1] + THROW_HELD + SEND_LEAD] + [(tid, at)]

    def _shock_lift(self, now):
        """How brightly the genesis wave lights the orbit now, 0 to about 1: a flash as it meets the orbit,
        WAVE_TRAVEL s after the burst, that fades over WAVE_GLOW s."""
        lift = 0.0
        for at in self.shocks:
            h = now - at - WAVE_TRAVEL
            if -0.08 < h < 5.0 * WAVE_GLOW:
                lift += smooth((h + 0.08) / 0.08) * exp(-max(0.0, h) / WAVE_GLOW)
        return lift

    def finish(self, tid, at):
        self._flush()  # A due body has no place yet, and once finishing it would never be seated.
        b = self.bodies[tid]
        if self.hovered == tid:  # A finishing body is no longer pointed at: its detail goes.
            self.hovered = None
        # It comes home: its moonlets thin first, then its grains unwind off their rails and pour into the loop's
        # nearest point (see _unwind); the loop shimmers from there and a ripple runs round the orbit (see step). No
        # pulse: the planet itself is the news.
        live = [y for y in b.young if y.gone is None]
        for k, y in enumerate(live):
            y.gone = at + 0.1 * k
        b.finish_at = at + (0.5 if live else 0.0)
        if not self.native:
            x, y = b.last[:2] if b.last else b.place(at)[:2]  # Seated above, so a body not yet drawn has its place.
            b.entry = self._hit(x, y)
        if b.asking_at is not None and b.answered_at is None:
            b.answered_at = at
        self.land(tid, b.name, b.finish_at + UNWIND + FLIGHT)  # Its line arrives once it has thinned.

    # Layout. --------------------------------------------------------------------------------------------------------
    def _nearest_seat(self, origin):
        st = self.stage
        best = min(range(72), key=lambda k: (st.at(TAU * k / 72)[0] - origin[0]) ** 2 +
                   (st.at(TAU * k / 72)[1] - origin[1]) ** 2)
        return TAU * best / 72

    def _respace(self, now, without=None):
        """Seats are stable. A body keeps its seat; a new one takes a free seat and nobody else moves; an ending
        leaves its seat empty. The others move only when they must: on a ring stage, when a seat would fall under the
        window in the flock's name room, it takes the next narrower room and everyone glides to its new seat (names
        out first, see step); on an orbit, when the widest gap would seat a newcomer nearer than SEAT_CLEAR to a
        neighbour, or an ending leaves two nearer than that for the bodies' larger size."""
        live = [self.bodies[t] for t in self.order if self.bodies[t].finish_at is None and self.bodies[t] is not without]
        st = self.stage
        if st.rings:
            if st.rooms:
                if self.room is None or not live:
                    self.room = st.room_for(max(1, len(live)))
                st.use(self.room)
            taken = {b.seat_k for b in live if b.seat_k is not None}
            for b in live:
                if b.seat_k is None:
                    b.seat_k = next(i for i in range(len(taken) + 1) if i not in taken)
                    taken.add(b.seat_k)
            rooms = [r for _, r in st.rooms or ()]
            if rooms and not all(st.inside(b.seat_k) for b in live) and rooms.index(self.room) < len(rooms) - 1:
                for room in rooms[rooms.index(self.room) + 1:]:  # The next narrower room that holds them all.
                    st.use(room)
                    if all(st.inside(k) for k in range(len(live))) or room == rooms[-1]:
                        break
                self.room = room
                for k, b in enumerate(live):  # Everyone takes a new seat, in arrival order.
                    b.seat_k = k
                    if b.last is None:  # A newcomer shows its name once the others have glided (see step).
                        b.name_a = 0.0
            for b in live:
                seat = st.seat(b.seat_k)
                if b.xy != seat:
                    glide = b.xy is not None and b.last is not None  # Seated and drawn: it glides, names out first.
                    b.xy_from = b.last[:2] if b.last else seat
                    b.xy, b.seat_at = seat, now + (NAME_OUT if glide else 0.0)
            return
        new = [b for b in live if b.seat_k is None]  # On an orbit, seat_k only marks a body as placed.
        old = [b for b in live if b.seat_k is not None]
        for b in new:
            b.seat_k = 0
        if len(live) <= 1:
            return
        shrink, spread = count_scale(len(live))
        need = SEAT_CLEAR * shrink / spread  # The least seat angle at which two bodies keep apart all round.
        if not new:  # An ending: the others keep their seats, unless two now sit too close for the bodies' size.
            ths = sorted(o.theta % TAU for o in live)
            if min((ths[(i + 1) % len(ths)] - t) % TAU or TAU for i, t in enumerate(ths)) >= need:
                return
        for b in new or live[:1]:  # The middle of the widest gap, if it is wide enough; else everyone spreads out evenly.
            if old and new:
                ths = sorted(o.theta % TAU for o in old)
                gaps = [((ths[(i + 1) % len(ths)] - t) % TAU or TAU, t) for i, t in enumerate(ths)]
                gap, t = max(gaps)
                if st.base in MAIN_ORBITS:  # A newborn takes the widest gap in front, where its birth shows, if wide enough.
                    front = [g for g in sorted(gaps, reverse=True) if g[0] / 2.0 >= max(0.5 * TAU / len(live), need)
                             and st.at(g[1] + g[0] / 2.0)[2] > 0.3]
                    gap, t = front[0] if front else (gap, t)
                if gap / 2.0 >= max(0.5 * TAU / len(live), need):
                    b.theta = b.seat = b.seat_from = t + gap / 2.0
                    b.seat_at = now
                    old.append(b)
                    continue
            base = (old or live)[0].theta
            ring = sorted(live, key=lambda o: (o.theta - base) % TAU)  # In their order round it: none passes another.
            for k, o in enumerate(ring):
                want = base + TAU * k / len(ring)
                o.seat_from = o.theta
                o.seat = o.theta + ((want - o.theta + math.pi) % TAU - math.pi)
                o.seat_at = now
            return

    def _rebudget(self, now, coming=0):
        """Set the grain counts for what is on screen now (and coming more bodies), and give a new body its slots.
        _settle then brings the others to the new count, one at a time."""
        if self.native:
            return
        self._flush()
        self._free_old(now)
        live = [b for b in self.bodies.values() if b.finish_at is None]
        self.n_live = len(live) + coming
        self.nb, self.ny, self.nh = budget(self.n_live, sum(1 for b in live for y in b.young if y.gone is None),
                                           self.stage.grains, self.stage.trace)
        for b in self.bodies.values():
            if b.slot is None:
                b.grains, b.rails = self._grains(b, self.nb)
                b.slot = self._take(self.nb)
        self._settle(now)

    def _settle(self, now):
        """One body at a time crossfades to the budget's count (any body over it; one under it only past a margin, so
        counts do not churn): the old set fades out in its own slots as the new set fades in, so no grain pops and no
        slot changes hands while lit. The budget leaves room for that. Then any young still waiting takes its slots."""
        self._free_old(now)
        nb, ny = self.nb, self.ny
        for b in self.bodies.values():  # A body not yet drawn has not been seen: it takes the count at once.
            if (b.last is None and b.slot is not None and len(b.grains) != nb
                    and self.pool.room() + len(b.grains) >= nb):
                self.pool.free(b.slot)
                b.grains, b.rails = self._grains(b, nb)
                b.slot = self._take(nb)
        if not any(b.old is not None for b in self.bodies.values()):
            for b in self.bodies.values():
                if b.finish_at is None and b.slot is not None and (len(b.grains) > nb or len(b.grains) < 0.8 * nb
                                                                   or b.rails != rails(b.spec, self._tall(b))):
                    if self.pool.room() + len(b.grains) < nb:
                        continue  # No room to change it yet: it keeps its slots.
                    if self.pool.room() >= nb:
                        b.old = (b.slot, b.grains, now)
                    else:  # No room even for one crossfade (past the budget's floor): it swaps at once.
                        self.pool.free(b.slot)
                    b.grains, b.rails = self._grains(b, nb)
                    b.slot = self._take(nb)
                    break
        for b in self.bodies.values():  # A body with no slots yet takes them: the pool grows rather than hide it.
            if b.slot is None and b.finish_at is None:
                b.grains, b.rails = self._grains(b, nb)
                b.slot = self._take(nb)
        for b in self.bodies.values():
            for y in b.young:
                if y.slot is None and y.gone is None:
                    y.grains = ny
                    y.slot = self._take(ny)
                    y.born = max(y.born, now)  # A moonlet that waited for room condenses now, not all at once.

    def _tall(self, b):
        """b's disc's height in px for the count now (its rails depend on it)."""
        n = max(1, getattr(self, "n_live", 1))
        if self.stage.stands:
            return stands_px(n) * b.spec.size
        return 2.0 * self.stage.size * count_scale(n)[0] * b.spec.size

    def _grains(self, b, n):
        """(grain records, rails) for b at n grains and the count now."""
        tall = self._tall(b)
        return build_planet(b.tid, n, tall), rails(b.spec, tall)

    def _take(self, n):
        """n slots: the pool grows when even the smallest budget overflows it."""
        return self.pool.alloc(n)

    def _free_old(self, now, force=False):
        for b in self.bodies.values():
            if b.old is not None and (force or now - b.old[2] >= XFADE):
                self.pool.free(b.old[0])
                b.old = None

    # The frame. -----------------------------------------------------------------------------------------------------
    def expire_events(self, now):
        for b in self.bodies.values():  # Each event has its own window: past it, the event is dropped.
            b.attend = [at for at in b.attend if now - at < 2.6]
        self.beams = [bm for bm in self.beams if now < bm[1] + 1.5 * bm[3] + 0.1]  # Its tail is absorbed after.
        if self.throws:
            self.throws = [th for th in self.throws if now < th[1] + THROW_HELD]
        self.hits = [h for h in self.hits if now < h[1] + SHIMMER_TIME]
        self.ripples = [r for r in self.ripples if now < r[1] + RIPPLE_TIME]
        self.shocks = [at for at in self.shocks if now < at + SHOCK_LINK]

    def step(self, now):
        """Advance each body's own clock: its motion slows to near still while it asks."""
        self._flush()
        dt = 0.0 if self.last_t is None else max(0.0, min(0.1, now - self.last_t))
        self.last_t = now
        self.expire_events(now)
        lifts = self.stage.base in MAIN_ORBITS
        self.hover_k += ((1.0 if lifts and self.hovered in self.bodies else 0.0) - self.hover_k) * (
            1.0 - math.exp(-dt / 0.3))
        pace = 1.0 - self.hover_k  # The orbit eases to a stop under the pointer, and on again after.
        orbit = ORBIT * pace
        if self.stage.base is ORRERY:  # Still while a wave runs out; on as it meets the line; faster as it draws in.
            want = 0.0 if any(now < s + WAVE_TRAVEL for s in self.shocks) else 1.0
            w = 1.0 / SPIN_EASE
            for _ in range(2):
                self.spin_v += (w * w * (want - self.spin) - 2.0 * w * self.spin_v) * dt / 2
                self.spin += self.spin_v * dt / 2
            closing = 1.0 - self.open_k if self.closing else 0.0
            orbit = ORRERY_SPIN * self.spin * pace * (1.0 + 9.0 * smooth(closing / 0.14))
        self.trace_phase = getattr(self, "trace_phase", 0.0) + orbit * dt
        if not self.closing:
            self.return_seats = None
        live = any(b.finish_at is None for b in self.bodies.values())
        self.trace_a = min(1.0, max(0.0, getattr(self, "trace_a", 0.0) + (dt if live else -dt) / 0.8))
        if self.stage.rings:  # Each ring's line eases in or out as it starts or stops holding a seat.
            used = len(self._rings_in_use())
            self.ring_w = [w + max(-dt / 0.8, min(dt / 0.8, (1.0 if k < used else 0.0) - w))
                           for k, w in enumerate(self.ring_w)]
        asking = any(b.asking_at is not None and b.answered_at is None and b.finish_at is None
                     for b in self.bodies.values())
        self.quiet += max(-dt / 0.6, min(dt / 0.6, (1.0 if asking else 0.0) - self.quiet))
        n = sum(1 for b in self.bodies.values() if b.finish_at is None)
        gliding = any(b.xy_from is not None and b.xy_from != b.xy and now < b.seat_at + GLIDE
                      for b in self.bodies.values())
        shrink, spread = count_scale(n)
        if self.stage.stands:
            shrink = stands_px(n) / stands_px(1)
        e = 1.0 - math.exp(-dt / 0.5)
        self._cut()
        self.trace_spread += (spread - self.trace_spread) * e
        for b in self.bodies.values():
            # Eased toward the count's size and width: about a second and a half to settle, never a jump.
            b.shrink += (shrink - b.shrink) * e
            b.spread += (spread - b.spread) * e
            b._ramp(now, dt)
            ask = b.asking(now)
            fin = 0.0 if b.finish_at is None else smooth((now - b.finish_at) / 1.2)
            b.rate = (1.0 - ask) * (1.0 - fin)  # Asking, it stops its spin and its moonlets hold: stillness.
            if b.feed is not None:  # Pouring in, it holds its spin so no rail runs round under its arriving grains,
                b.rate *= smooth((now - b.feed[1] - POUR + 0.3) / 0.9)  # then spins up as the last ones settle.
            if b.bang_at is not None:  # Born in a big bang, likewise.
                b.rate *= smooth((now - b.bang_at - BANG + 0.5) / 0.9)
            b.phase += dt * b.rhythm * b.rate
            if b.rate < MOON_CREEP and self._level(b, now):
                b.moon_lead += dt * b.rhythm * (MOON_CREEP - b.rate)
            b.lift_k = getattr(b, "lift_k", 0.0) + ((1.0 if lifts and self.hovered == b.tid else 0.0) - getattr(
                b, "lift_k", 0.0)) * (1.0 - math.exp(-dt / 0.22))
            k = smoother((now - b.seat_at) / GLIDE)
            b.seat += orbit * dt
            b.seat_from += orbit * dt
            b.theta = b.seat_from + (b.seat - b.seat_from) * k
            live = [y for y in b.young if y.gone is None]
            for k, y in enumerate(live):
                y.place = k if y.place is None else y.place + (k - y.place) * (1.0 - math.exp(-dt / 0.8))
            b.loop_y = self.loop_y
            at = b.place(now)  # Once per body and frame.
            if b.finish_at is not None and not b.merged and now >= b.finish_at + UNWIND_ARRIVE:
                b.merged = True  # Its first dust is home: the loop shimmers from there, and the orbit ripples.
                a = b.entry if b.entry is not None else self._hit(at[0], at[1])
                self.hits.append((a / TAU, now, SHIMMER_PEAK))
                self.ripples.append((self._orbit_angle(at[0], at[1]), now))
            # Its seat may still be opening as the others move round: it condenses once they have made room, or once
            # it has waited SEAT_WAIT s.
            if b.origin is not None and 0.0 <= now - b.born < 0.05 and now - b.joined < SEAT_WAIT:
                w, h = b.system()
                if any(_gap((at[0] - w * at[3], at[1] - h * at[3], at[0] + w * at[3], at[1] + h * at[3]), (
                        o.last[0] - o.system()[0] * o.last[3], o.last[1] - o.system()[1] * o.last[3],
                        o.last[0] + o.system()[0] * o.last[3], o.last[1] + o.system()[1] * o.last[3])) <= 0.0
                       for o in self.bodies.values() if o is not b and o.last is not None):
                    b.born = now
            # A seated planet always shows its name. One condensing on screen holds its name at nothing until it has
            # found its rails, then fades it in.
            hold = b.origin is not None and (b.slot is None or now < b.born + CONDENSE)
            want = 0.0 if hold else 1.0
            if b.name_at is None:
                if b.origin is None or want:
                    b.name_at = b.born if b.origin is None else now
                else:
                    b.name_a = 0.0
            if hold:
                b.name_a = 0.0
            if b.xy_from is not None and b.xy_from != b.xy and now < b.seat_at + GLIDE or gliding and b.name_a < 1.0:
                want = 0.0  # Gliding to a new seat: its name fades out first and back once it rests.
            b.name_a += max(-dt / NAME_OUT, min(dt / NAME_OUT, want - b.name_a))
            # Hovered, a cut name gives way to its detail, which starts with the whole name; while the detail finds no
            # clear place, the cut name stays.
            want = 1.0 if self.hovered == b.tid and (b.shown != b.name or b.cut is not None or b.fit is not None) and \
                b.told else 0.0
            b.swap += max(-dt / 0.15, min(dt / 0.15, want - b.swap))
            want = 1.0 if self._behind(b, now, at) else 0.0  # Dimmed while it passes behind the loop.
            b.behind += max(-dt / 0.5, min(dt / 0.5, want - b.behind))
        self._settle(now)
        self.step_roster(now, dt)

    def step_roster(self, now, dt):
        """Advance the tooltip fade and retire finished flights and moons, including when Rust owns the orbit."""
        want = 1.0 if self.hovered in self.bodies else 0.0
        self.hover_a += max(-dt / 0.25, min(dt / 0.25, want - self.hover_a))
        # A body that has unwound frees its slots.
        for tid in list(self.order):
            b = self.bodies[tid]
            if b.finish_at is not None and now > b.finish_at + UNWIND + FLIGHT + SETTLE + 0.1:
                self._drop(b)
            for y in list(b.young):
                if y.gone is not None and now > y.gone + MOON_THIN + 0.1:
                    self.pool.free(y.slot)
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
               st.name_room)
        if key != self._rooms_key:
            self._rooms_key = key
            self._rooms(full)
        for b in self.bodies.values():
            key = (b.name, round(b.room_w), round(full[b], 1))
            if key != b.shown_key:  # Measured again only when the name, its room or its lettering changes.
                was = (b.shown, b.half, b.cut) if b.shown_key is not None and b.full else None
                b.shown_key, b.full = key, full[b] / 2.0
                b.shown, b.cut = self._shown(b.name, full[b], b.room_w)
                b.name_half = self.measure(b.shown) / 2.0 if b.shown != b.name else full[b] / 2.0
                if was and was[0] != b.shown:
                    b.was, b.was_at = was, self.last_t
            b.half = b.name_half if b.cut is None else b.cut / 2.0
        at = {b: (b.last[0], b.last[1], b.last[3]) for b in self.bodies.values() if b.last}
        spans = self._stretches(at, seated=True) if st.rings else self._placed(at)
        for b in self.bodies.values():
            b.span = spans.get(b, (-edge, edge))
            b.fit = b.span[1] - b.span[0] if not st.rings and b.span[1] - b.span[0] < 2.0 * b.half - 0.5 else None

    def _rooms(self, full):
        """Each live body's room's width (b.room_w): the narrowest stretch its name has (see _stretches) where the
        bodies will sit: at their seats on the main overlay, and at every point of a full orbit on the stage, at the
        count's size and width. Never over name_room, never under
        NAME_FLOOR."""
        st = self.stage
        live = [b for b in self.bodies.values() if b.finish_at is None]
        for b in live:
            b.full = full[b] / 2.0
        if st.rings:
            places = [{b: st.seat(b.seat_k) + (b.size(1.0),) for b in live if b.seat_k is not None}]
        else:
            shrink, spread = count_scale(len(live))
            places = []
            for i in range(48):
                at = {}
                for b in live:
                    x, y, z = st.at(b.seat + TAU * i / 48.0, spread, self.orbit_fit)
                    at[b] = (x, y, st.size * shrink * (1.0 + 0.16 * z))
                places.append(at)
        narrowest = {}
        for at in places:
            for b, (lo, hi) in self._stretches(at).items():
                narrowest[b] = min(narrowest.get(b, 1e9), hi - lo)
        for b in live:
            b.room_w = min(st.name_room, max(NAME_FLOOR, narrowest.get(b, st.name_room)))

    def _lane(self):
        prefix = "crescent_" if self.stage.base is CRESCENT else ""
        mid = self.orbit_fit[prefix + "ox"]
        half = peek.EDGE * self.orbit_fit[prefix + "scale"]
        return mid - half, mid + half

    def _stretches(self, at, seated=False, names=True):
        """Where each body's name may draw, (left, right), with the bodies at at ({body: (x, y, size)}): 24 px inside
        the stage's edge. A neighbour whose name shares the row splits the gap, keeping NAME_SPACE between their inks:
        each keeps half, or all a shorter name does not need. On the main overlay, whose seats are solved to hold
        name_room, a name stays centred under its body. On an orbit the stretch also ends 8 px short of the loop when
        the name's row crosses it, and of a neighbour's body that crosses the row, and the name slides within it.
        names: False leaves the neighbours' names out (see _placed)."""
        st = self.stage
        ns = st.name_scale
        space = NAME_SPACE * ns + (2.0 * DRIFT if st.rings else 0.0)  # Seated bodies drift about their seats.
        edge = st.box[0] - 24.0 if st.box is not None else 1e9
        room = lambda o: min(o.full, st.name_room / 2.0)
        lx, ly = LOOP_BOX
        out = {}
        for b, (x, y, size) in at.items():
            lo, hi = self._lane() if self.orbit_fit else (-edge, edge)
            top = y + extent(b.plan)[2] * size + NAME_GAP
            if not st.rings and top - 8.0 < self.loop_y + ly and self.loop_y - ly < top + 14.0 * ns + 8.0:
                lo, hi = (max(lo, lx + 8.0), hi) if x >= 0.0 else (lo, min(hi, -lx - 8.0))  # Its row crosses the loop.
            for o, (ox, oy, osize) in at.items():
                if o is b:
                    continue
                dx, right = abs(ox - x), ox >= x
                if names and (not seated or o.finish_at is None and o.name_a > 0.01) and abs(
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

    def _placed(self, at):
        """On an orbit, where each name draws now, {body: (left, right)}, with the bodies at at ({body: (x, y, size)}):
        as near the middle under its body as it can be, inside its stretch without the neighbours' names (24 px inside
        the stage, 8 px short of the loop and of any other body that crosses its row), and NAME_SPACE from each shown
        name on its row. Names on a row are placed together: a neighbour slides aside where it has room. A name its
        stretch cannot hold, or its neighbours leave no room for, is cut (b.fit, drawn with the name fade): a name
        never crosses another body, and two never meet."""
        st = self.stage
        ns = st.name_scale
        hard = self._stretches(at, names=False)
        out = {}
        for b, (lo, hi) in hard.items():
            w = max(0.0, min(2.0 * b.half, hi - lo))
            out[b] = [max(lo, min(hi - w, at[b][0] - b.half)), w]
        row = {b: y + extent(b.plan)[2] * size + NAME_GAP for b, (x, y, size) in at.items()}
        shown = sorted((b for b in at if b.finish_at is None and b.name_a > 0.01), key=lambda b: at[b][0])
        pairs = [(p, q) for i, p in enumerate(shown) for q in shown[i + 1:] if abs(row[p] - row[q]) < 14.0 * ns + 8.0]
        space = NAME_SPACE * ns
        for _ in range(8):  # Each pair that overlaps splits it, as far as each has room: a fixed end.
            for p, q in pairs:
                over = out[p][0] + out[p][1] + space - out[q][0]
                if over > 0.0:
                    left, right = out[p][0] - hard[p][0], hard[q][1] - out[q][0] - out[q][1]
                    dp = min(left, max(over / 2.0, over - right))
                    out[p][0] -= dp
                    out[q][0] += min(right, over - dp)
        for p, q in pairs:  # Still meeting: the left one is cut short of the right one.
            out[p][1] = max(0.0, min(out[p][1], out[q][0] - space - out[p][0]))
        edge = st.box[0] - 24.0 if st.box is not None else 1e9  # A stretch closed past the edge: kept inside it.
        left, right = self._lane() if self.orbit_fit else (-edge, edge)
        return {b: (max(left, min(right - w, x0)), max(left, min(right - w, x0)) + w) for b, (x0, w) in out.items()}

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

    def _behind(self, b, now, at=None):
        """Whether its body is behind the loop and meets it on screen."""
        x, y, z, size = at or b.place(now)
        r = reach(b.plan) * size
        return z < 0.0 and abs(x) < 70.0 + r and abs(y - self.loop_y) < 32.0 + r

    def _drop(self, b):
        self._flush()
        if self.hovered == b.tid:
            self.hovered = None
        if not self.native:
            self._respace(self.last_t or 0.0, without=b)
        self.pool.free(b.slot)
        for y in b.young:
            self.pool.free(y.slot)
        if b.old is not None:
            self.pool.free(b.old[0])
        del self.bodies[b.tid]
        self.order.remove(b.tid)
        self._rebudget(self.last_t or 0.0)  # Its room goes to the others, and to any body still waiting for slots.

    def rows(self, now):
        """Every flights grain as the dust engine's 11-float rows, relative to the presence centre, slot by slot."""
        chunks = []
        if self.stage.trace:
            if self.trace_slot is None:
                self.trace_slot = self.pool.alloc(self.stage.trace)
            chunks.append((self.trace_slot, self._trace_rows(now)))
        for b in self.bodies.values():
            got = self._body_rows(b, now)
            dim = 1.0 - HOVER_DIM * self.hover_k if self.hovered != b.tid else 1.0
            dim *= whole(self.stage, b.theta) ** 2.2  # Round either end of a crescent it fades whole, never in dust.
            if dim < 1.0:
                got = [(slot, _dim(data, dim)) for slot, data in got]
            chunks += got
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
        if out:
            if self.light:
                # The light theme paints each grain as gold ink; its shader reads brightness as opacity, which leaves
                # a dim grain too faint. Ink weight carries the key light instead: every grain gets a firm floor, and
                # a lit grain takes the nearer, deeper ink of the loop's own front.
                for i in range(2, len(out), 11):
                    d = out[i]
                    if d > 0.002 and out[i + 8] >= 0.0:
                        out[i] = 0.5 + 0.75 * d
                        z = out[i + 1] + 0.9 * (d - 0.45)
                        out[i + 1] = -1.0 if z < -1.0 else 1.0 if z > 1.0 else z
        return out

    # One planet. ----------------------------------------------------------------------------------------------------
    @staticmethod
    def hue(family):
        """The tone offset a pulse of this family takes: its tint while planet_colors is on."""
        return HUE_STEP * HUES.get(family, 0) if PLANET_HUES else 0.0

    @staticmethod
    def tint(family):
        """The palette for a world and its moons, or None for the gold version of the same terrain."""
        return HUES.get(family) if PLANET_HUES else None

    def _surface(self, pts, b, x, y, size, light, seed):
        # The first slot carries the surface. Its negative rank keeps the terrain independent of the palette.
        hue = self.tint(b.family) or 0
        terrain = hue or 3 + HUES.get(b.family, 1 + int(3 * b.spec.phase / TAU))
        pts[:11] = (x, y, light, b.spec.tilt, 1.8 * TAU * b.phase / b.spec.lap, seed,
                    size, 0.5, 1.0, HUE_STEP * hue, -terrain)

    def _body_rows(self, b, now):
        if b.slot is None:
            return []
        x, y, z, size = b.place(now)
        mats = b.mats()
        breath = b.breath(now)
        light = LOOP_REST * self.stage.dim * (1.0 - (0.85 if self.stage.base is ORRERY else 0.45) * smooth(b.behind))
        if b.finish_at is None:  # The ripple lifts the planets still in orbit, not the one going home.
            light *= (1.0 + self._ripple_lift(x, y, now)) ** SCREEN_GAMMA
            if self.shocks:  # So does the genesis wave as it meets the orbit.
                light *= (1.0 + SHOCK_BODY * self._shock_lift(now)) ** SCREEN_GAMMA
            for tid, at in self.throws:  # A send's orb lands: the planet glows, and settles.
                k = now - at - THROW_TIME
                if tid == b.tid and k >= 0.0:
                    light *= (1.0 + RECEIVE_LIFT * smooth(k / 0.12) * exp(-k / RECEIVE_TIME)) ** SCREEN_GAMMA
        if breath == 1.0 and self.quiet:  # Another planet asks: this one settles.
            light *= (1.0 - (1.0 - QUIET) * self.quiet) ** SCREEN_GAMMA
        flare = None
        for tid, at, a, _ in self.beams:  # A pulse leaving: the limb on its side rises for 200 ms.
            if tid == b.tid and 0.0 <= now - at < FLARE:
                k = smooth((now - at) / 0.05) * (1.0 - smooth((now - at - FLARE + 0.05) / 0.05))
                lx, ly = self.loop_at(a)
                flare = (math.atan2(ly - y, lx - x), k)
        rad = self.stage.grain_rad * (1.15 + 0.12 * z)
        chunks = []
        fade = 1.0
        if b.old is not None:
            k = smooth((now - b.old[2]) / XFADE)
            if k < 1.0:
                old = _planet_shape(b.old[1], mats, x, y, size, light * (1.0 - k), breath, rad, flare,
                                    self.tint(b.family))
                for o, f in _spark_rows(self._gids(b.old[0], len(b.old[1])), b.old[1]):
                    old[o] *= f
                chunks.append((b.old[0], old))
                fade = k
        pts = _planet_shape(b.grains, mats, x, y, size, light * fade, breath, rad, flare,
                            self.tint(b.family))
        orders = b.grains.orders
        formed = 1.0
        if b.bang_at is not None and now - b.bang_at < BANG:
            pts = _bang(pts, orders, x, y, size, now - b.bang_at, b.spec.phase)
            formed = smooth(((now - b.bang_at) / BANG - 0.48) / 0.52)
        elif b.feed is not None and now - b.feed[1] < POUR:
            pts = _pour(pts, orders, b.feed[0], x, y, size, now - b.feed[1])
            formed = smooth(((now - b.feed[1]) / POUR - 0.48) / 0.52)
        elif b.origin is not None and b.feed is None and b.bang_at is None and now - b.born < CONDENSE:
            pts = _condense(pts, orders, x, y, size, now - b.born)
            formed = smooth(((now - b.born) / CONDENSE - 0.48) / 0.52)
        if b.finish_at is not None and now > b.finish_at:
            a = b.entry if b.entry is not None else 0.0
            pts = _unwind(pts, orders, x, y, size, now - b.finish_at, a, self.loop_y, self.stage.loop_scale)
            formed *= 1.0 - smooth((now - b.finish_at) / UNWIND_SPREAD)
        for o, k in self._sparks(b):
            pts[o] *= k
        self._surface(pts, b, x, y, size, light * breath ** SCREEN_GAMMA * formed, b.spec.phase)
        b.last = (x, y, z, size, pts)
        chunks.append((b.slot, pts))
        b.low = extent(b.plan)[2] * size  # Its name starts under its system: its moonlets never cross it.
        if self.orbit_fit:
            b.low = SYSTEM_TALL * size
            if self.stage.base is CRESCENT and self.orbit_fit["crescent_flip"]:
                b.low = -b.low - 2 * NAME_GAP - 22
        for yg in b.young:
            if yg.slot is not None:
                chunks.append((yg.slot, self._young_rows(b, yg, now, x, y, size, light * breath ** SCREEN_GAMMA,
                                                         rad)))
        return chunks

    def _orbit_angle(self, x, y):
        """The angle round the orbit of (x, y) about the loop: in the orbit's own proportions, or round a ring."""
        st, ly = self.stage, self.loop_y
        if st.rings:
            return math.atan2(y - ly, x)
        return math.atan2((y - ly) / st.ry, x / st.rx)

    def _ripple_lift(self, x, y, now, gain=1.0):
        """How much brighter a thing at (x, y) glows as a ripple passes it now. A ripple starts where a finished planet
        sat and runs both ways round the orbit to the far side in RIPPLE_TIME s, eased out: a soft bump of light,
        RIPPLE_SIGMA radians wide, that swells in, travels and fades. Nothing moves; only light changes."""
        if not self.ripples:
            return 0.0
        th, lift = self._orbit_angle(x, y), 0.0
        for a0, at in self.ripples:
            age = (now - at) / RIPPLE_TIME
            if not 0.0 <= age < 1.0:
                continue
            d = abs((th - a0 + math.pi) % TAU - math.pi)  # The way round from where it starts, either way.
            front = math.pi * smooth(age)  # It sets off gently, so it never sweeps a planet in a frame.
            lift += gain * RIPPLE_LIFT * smooth(age / 0.12) * (1.0 - age) ** 1.2 * exp(
                -0.5 * ((d - front) / RIPPLE_SIGMA) ** 2)
        return lift

    def _rings_in_use(self):
        """On a ring stage, the radii of the rings that hold a seat now, inside out."""
        n, out, cum = sum(1 for b in self.bodies.values() if b.finish_at is None), [], 0
        for radius, seats in self.stage.rings:
            out.append(radius)
            if seats is None or n <= cum + seats:
                break
            cum += seats
        return out

    def _orbit_at(self, i, n, spread):
        """Grain i of n on the orbit's line, about the loop: (x, y, z, light share). On a ring stage, a half ring
        below the loop for each ring (each holds its share of the grains always, so none jumps when a ring comes or
        goes), its grains flowing slowly round and fading at its ends; a ring not in use is dark (see ring_w)."""
        st, ly, ph = self.stage, self.loop_y, getattr(self, "trace_phase", 0.0)
        if not st.rings:
            th = TAU * i / n + ph
            x, y, z = st.at(th, spread, self.orbit_fit)
            return x, y - ly, z, whole(st, th)
        k = len(st.rings)
        per = n // k
        ring = min(i // per, k - 1)
        r = st.rings[ring][0]
        f = (i % per / per + ph / math.pi) % 1.0
        phi = math.radians(-12.0 + 204.0 * f)
        z = sin(phi)
        return r * cos(phi), r * z, z, smooth(f / 0.12) * smooth((1.0 - f) / 0.12) * self.ring_w[ring]

    def _trace_rows(self, now):
        """The orbit's line as dust rows (TRACE of them). It opens out of the loop with the view, parts round every
        planet and its name, glows as a ripple passes, and fades once nothing orbits."""
        st, ly, n = self.stage, self.loop_y, TRACE
        unfurl = st.base is CRESCENT
        grow = 1.0 if self.orbit_fit or unfurl or st.base is ORRERY and self.closing else 0.25 + 0.75 * ease_out(self.open_k)
        fade = 1.0 if unfurl or self.closing else smooth((self.open_k - 0.3) / 0.7)  # In as the opening wave settles.
        drawn = 0.56 * ease_out(self.open_k)  # Unfurling: the line draws out both ways from under the loop.
        ph = getattr(self, "trace_phase", 0.0)
        alpha = getattr(self, "trace_a", 0.0)
        rad = st.grain_rad * 0.95
        gaps = []
        ignite = []  # (x, y, strength) of each seat a big bang is about to light, and lights, then lets go.
        for b in self.bodies.values():
            if b.last is None:
                continue
            bx, by, _, size, _ = b.last
            if b.finish_at is None:
                r = size * reach(b.plan) * 1.25
                if b.bang_at is not None:  # The gap opens as the planet forms.
                    r *= 1.0 - 0.8 * smooth(0.6 - (now - b.bang_at))
                gaps.append((bx, by, r, 0.6 * r, 2.0 * r, by + b.low + NAME_GAP + 7.0, b.half, b.half + 10.0))
            if b.bang_at is not None and -0.1 < now - b.bang_at < BANG_SEED + 1.0:
                k = now - b.bang_at
                ignite.append((bx, by, smooth(k / BANG_SEED) * (1.0 - smooth((k - BANG_SEED) / 1.0))))
        out = []
        hit = self._shock_lift(now) if self.shocks else 0.0
        for i in range(n):
            x, y, z, share = self._orbit_at(i, n, self.trace_spread)
            x, y = x * grow, ly + y * grow
            v = TRACE_LIGHT * (TRACE_BACK + (1.0 - TRACE_BACK) * (0.5 + 0.5 * z)) * alpha * share * fade
            if unfurl and self.open_k < 1.0:
                u = abs(arc_u(TAU * i / n + ph) - 0.5)
                v *= smooth((drawn - u) / 0.05) * (1.0 + 2.5 * exp(-0.5 * ((drawn - u) / 0.025) ** 2))
            for bx, by, r, falloff, edge, ny, half, name_edge in gaps:
                dx = abs(x - bx)
                if dx <= edge and abs(y - by) <= edge:  # Farther out, the gap's smoothstep is already 1.
                    v *= smooth((math.hypot(x - bx, y - by) - r) / falloff)
                if abs(y - ny) < 12.0 and dx < name_edge:
                    v *= smooth((dx - half - 4.0) / 6.0)
            v *= 1.0 + self._ripple_lift(x, y, now, TRACE_RIPPLE)
            # The genesis wave meets the line: all of it flashes. Nothing moves, so it stays on the planets' orbit.
            v *= 1.0 + SHOCK_LIFT * hit
            for bx, by, sb in ignite:  # Where a planet is about to be born, the line gathers light.
                v *= 1.0 + IGNITE_LIFT * sb * exp(-0.5 * (math.hypot(x - bx, y - by) / IGNITE_SIGMA) ** 2)
            out.extend((x, y, v ** SCREEN_GAMMA if v > 0.0 else 0.0, 0.45 * z, 0.0, 0.0, rad, 0.5, 1.0, 1.0, 1.0))
        return out

    def pour(self, tid, ports, at):
        """API: tid's new planet is born from a send (the companion stage): its grains pour out of the send form's
        port nearest its seat (ports: {side: (x, y)} about the loop, side 1 right and -1 left), leave it heading
        outward as a strand does and arc straight to the seat (see _pour). It takes its seat at once, with no glide,
        so the stream ends where the planet forms. Its name waits until it has formed."""
        self._flush()
        b = self.bodies.get(tid)
        if b is None or b.finish_at is not None:
            return
        b.seat_from, b.theta, b.xy_from = b.seat, b.seat, b.xy
        sx, sy = b.place(at)[:2]
        side = min(ports, key=lambda k: (ports[k][0] - sx) ** 2 + (ports[k][1] - sy) ** 2)
        px, py = ports[side]
        out_x = px + side * max(40.0, 0.35 * abs(sx - px))
        b.feed = ((px, py, out_x, py, sx + 0.3 * (out_x - sx), sy + 0.3 * (py - sy), sx, sy), at)
        b.born = at + POUR - CONDENSE  # Its name shows as the last of its grains find their rails.
        b.joined = at - SEAT_WAIT  # Its seat is chosen: it never waits for room.
        b.name_at, b.name_a = None, 0.0

    def _sparks(self, b):
        """Cache the sparkle correction until the planet changes slots or grains."""
        key = (b.slot, id(b.grains))
        if b.sparks is None or b.sparks[0] != key:
            b.sparks = (key, _spark_rows(self._gids(b.slot, len(b.grains)), b.grains))
        return b.sparks[1]

    def _gids(self, slot, n):
        """The instance numbers the engine gives a grain set of n in slot."""
        return [self.gid0 + i for i in slot_range(slot, n)]

    def loop_at(self, a):
        k = self.stage.loop_scale
        return 60.0 * k * sin(a), self.loop_y + 52.0 * k * sin(a) * cos(a)

    def _loop_angle(self, x, y):
        """The angle of the nearest point on this stage's loop."""
        best, ba = 1e18, 0.0
        for k in range(96):
            a = TAU * k / 96
            lx, ly = self.loop_at(a)
            d = (lx - x) ** 2 + (ly - y) ** 2
            if d < best:
                best, ba = d, a
        return ba

    def _hit(self, x, y):
        """Where a pulse from (x, y) lands: the loop parameter of the loop's nearest point whose straight way from
        (x, y) keeps HINT_CLEAR from the "LAST ANSWER" hint; from a seat under the hint none may, and then the point
        whose way passes it widest."""
        if not self.stage.hint:
            return self._loop_angle(x, y)
        near = sorted((TAU * k / 96 for k in range(96)), key=lambda a: (60 * sin(a) - x) ** 2 + (
            self.loop_y + 52 * sin(a) * cos(a) - y) ** 2)
        hx, hy0, hy1 = self.stage.hint
        zone = (-hx, self.loop_y + hy0, hx, self.loop_y + hy1)
        best = (-1e9, near[0])
        for a in near:
            lx, ly = 60 * sin(a), self.loop_y + 52 * sin(a) * cos(a)
            g = min(_gap((px, py, px, py), zone) for px, py in
                    ((x + (lx - x) * i / 24.0, y + (ly - y) * i / 24.0) for i in range(25)))
            if g >= HINT_CLEAR:
                return a
            best = max(best, (g, a))
        return best[1]

    def moon_at(self, b, yg, now):
        """Where moonlet yg is about its parent b: (x, y, z) in b's radii, on its own orbit in b's ring plane (or its
        equator's), in the spin's direction, on b's clock, so it holds still while b asks. The first DEBRIS take the
        orbit at MOON_PHASES; each one past them is a small moon (DEBRIS_SIZE) on the same orbit, in the free arc past
        the fourth, 0.05 of a lap apart."""
        k = yg.k
        if k < DEBRIS:
            ro, lap, w = MOON_ORBIT[k], MOON_LAP[k], b.spec.moon_at + TAU * MOON_PHASES[k]
        else:  # ponytail: past nine children the arc reaches the first moon; spread it if that many ever happen.
            ro, lap, w = MOON_ORBIT[3], MOON_LAP[3], b.spec.moon_at + TAU * (0.7 + 0.05 * (k - DEBRIS))
        w -= TAU * (b.phase + b.moon_lead) / lap
        m = b.moon_plane()
        px, pz = ro * cos(w), ro * sin(w)
        return m[0] * px + m[2] * pz, m[3] * px + m[5] * pz, m[6] * px + m[8] * pz

    def _level(self, b, now):
        """Whether two of b's moons sit level (within 15 degrees) on either side of its disc, both in view."""
        at = [self.moon_at(b, yg, now) for yg in b.young if yg.k < DEBRIS and yg.gone is None]
        flat = [(x, z) for x, y, z in at if abs(y) < 0.268 * abs(x) and z > -0.2]  # tan 15 degrees
        return any(x < 0.0 for x, _ in flat) and any(x > 0.0 for x, _ in flat)

    def _young_rows(self, b, yg, now, bx, by, bsize, light, rad):
        """A moonlet's clump (or a stretch of debris) on its orbit. The disc hides it while it passes behind. It
        condenses after its parent has, and thins first when its parent lands."""
        xv, yv, zv = self.moon_at(b, yg, now)
        debris = yg.k >= DEBRIS
        mr = (DEBRIS_SIZE if debris else yg.spec.size)  # Its radius against its parent's.
        if zv < 0.0:  # Behind the disc: hidden where the disc covers it.
            light *= smooth((math.hypot(xv, yv) - (1.0 - mr)) / (2.0 * mr))
        light *= 0.86 + 0.14 * zv / MOON_ORBIT[-1]
        cx, cy, s = bx + xv * bsize, by + yv * bsize, mr * bsize
        n = yg.grains
        if yg.limb is None:
            yg.limb = max(8, min(n - 3, round(TAU * s / MOON_STEP)))
        pts = _moon_shape(yg.spec, cx, cy, s, light, rad, n, yg.limb, self.tint(b.family),
                          TAU * b.phase / b.spec.lap)
        key = (yg.slot, n)  # Its grains are close: a sparkle slot among them loses its boost (see _sparks).
        if yg.sparks is None or yg.sparks[0] != key:
            yg.sparks = (key, [(11 * i + 2, SPARK_KEEP) for i, gid in enumerate(self._gids(yg.slot, n)) if _spark(gid)])
        for o, k in yg.sparks[1]:
            pts[o] *= k
        born = yg.born if b.origin is None else max(yg.born, b.born + 0.8 * CONDENSE)
        orders = [i / max(1, n - 1) for i in range(n)]
        formed = smooth(((now - born) / MOON_CONDENSE - 0.48) / 0.52)
        if now - born < MOON_CONDENSE:
            pts = _condense(pts, orders, cx, cy, max(s, 2.0), now - born, MOON_CONDENSE, start=yg.k * 17)
        if yg.gone is not None:
            pts = _thin(pts, orders, cx, cy, max(s, 2.0), now - yg.gone, MOON_THIN, start=yg.k * 17)
            formed *= 1.0 - smooth((now - yg.gone) / MOON_THIN)
        self._surface(pts, b, cx, cy, s, light * formed, yg.spec.phase)
        yg.at = (xv, yv, zv, s)
        yg.box = (cx - s - 2.0, cy - s - 2.0, cx + s + 2.0, cy + s + 2.0)
        return pts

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
        width, fading out over the last NAME_FADE px. On an orbit a name is cut so too, at any text, where the bodies
        and names beside it leave it no room (see _placed). name_families[i] is its body's family."""
        self.name_cuts, self.name_families = [], []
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
            a *= whole(self.stage, b.theta) * (1.0 - HOVER_DIM * self.hover_k if self.hovered != b.tid else 1.0)
            # A planet just born in a big bang shows its new name for NEWBORN_NAME s once it has formed, through a
            # send's hush and on the orrery's far side, unless it meets the loop there.
            new = 0.0 if b.bang_at is None else 1.0 - smooth((now - b.bang_at - BANG - NEWBORN_NAME) / 0.5)
            a *= max(1.0 - self.hush, new)
            if self.stage.base is ORRERY and self.hovered != b.tid:  # Behind the loop a planet shows no name, unless pointed.
                a *= max(smooth((z + 0.25) / 0.4), new * (1.0 - b.behind))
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
                    self.name_families.append(b.family)
            else:
                b.was = None
            # No room for more than its fade: no name, unless pointed at while its detail finds no place.
            if a * k > 0.01 and (b.fit is None or b.fit >= NAME_FADE or self.hovered == b.tid):
                x0, _ = b.name_span(x)
                out.append((b.shown, x0 + b.name_half, y + b.low + NAME_GAP, a * k, reveal if k >= 1.0 else -1.0, "c"))
                self.name_cuts.append(b.cut if b.fit is None else b.fit)
                self.name_families.append(b.family)
        return out


    # The companion stage's landed lines, and the hover detail line. --------------------------------------------------
    def land(self, fid, name, at):
        """API: flight fid has landed at time at: its line shows until unland(fid), or is counted in the fold (see
        _fold). Landing again renames it in place; a folded line landing again shows as the newest."""
        line = self.landed.get(fid)
        if line is not None and line.folded is not None:
            del self.landed[fid]
            line = None
        if line is None:
            line = self.landed[fid] = Landed(name, at)
            self._fold(at)
            if line.folded is None:
                line.stack = self._stack()
        else:
            line.name, line.at, line.gone, line.w = name, at, None, None

    def unland(self, fid):
        """API: flight fid has left the feed: its line fades out, and its stack closes up."""
        line = self.landed.get(fid)
        if line is not None and line.gone is None:
            line.gone = self.last_t if self.last_t is not None else line.at

    def _stack(self):
        """The stack a new landed line keeps for life, as an index in LANDED_STACKS: the first in their order with
        room at LANDED_PITCH, else the first with room at LANDED_TIGHT. A line still fading holds its place, so for
        under half a second a stack may pass its room by one line (LANDED_GAP keeps 8 px of it)."""
        counts = [0] * len(LANDED_STACKS)
        for line in self.landed.values():
            if line.stack is not None and line.folded is None:
                counts[line.stack] += 1
        counts[0] += self.fold is not None
        ink = LANDED_INK * self.stage.name_scale
        for pitch in (LANDED_PITCH, LANDED_TIGHT):
            for k, (side, end, room) in enumerate(LANDED_STACKS):
                if counts[k] < _holds(room, pitch, ink):
                    return k
        return min(range(len(counts)), key=lambda k: counts[k] - _holds(LANDED_STACKS[k][2], LANDED_TIGHT, ink))

    def _fold(self, now):
        """Folds the oldest lines, whichever stack holds them, while more than LANDED_SHOWN entries would show (the
        fold counts as one), or while the foot stack could not also hold the fold. A folded line stays folded while it
        lives, so nothing flickers at the boundary. The fold ("6 earlier") comes with the first folded line, counts
        every folded line that lives, and fades once none is left."""
        live = sorted((o for o in self.landed.values() if o.gone is None and o.folded is None), key=lambda o: o.at)
        folded = sum(1 for o in self.landed.values() if o.gone is None and o.folded is not None)
        foot = _holds(LANDED_STACKS[0][2], LANDED_TIGHT, LANDED_INK * self.stage.name_scale)
        while live:
            if len(live) + (folded > 0) > LANDED_SHOWN:
                k = 0
            elif folded and sum(1 for o in live if o.stack == 0) + 1 > foot:
                k = next(i for i, o in enumerate(live) if o.stack == 0)
            else:
                break
            live.pop(k).folded = now
            folded += 1
        if folded:
            if self.fold is None or self.fold.gone is not None:
                self.fold = Landed("", now)
                self.fold.stack = 0
            self.fold.name = f"{folded} earlier"
        elif self.fold is not None and self.fold.gone is None:
            if any(o.folded is not None for o in self.landed.values()):
                self.fold.gone = now  # It fades with its last lines.
            else:  # Its lines were dropped outright (the overlay deletes them while the stage is hidden).
                self.fold = None

    def _landed_layout(self, now):
        """[(line, x, side, alpha, reveal seconds)] for each landed line and the fold as they draw now, each line's y
        eased toward its place: in short stacks in the stage's free corners (LANDED_STACKS), flush on the side
        margin, each newest at the bottom, the fold at the top of the foot stack. A stack's lines are LANDED_PITCH
        apart, closing to LANDED_TIGHT only when it would pass its room. A new line waits LANDED_SETTLE (about as its
        planet thins) while its stack glides, then fades in; a line that leaves or folds fades, and then its stack
        closes up with one glide."""
        st = self.stage
        dt = 0.0 if self.landed_t is None else max(0.0, min(0.1, now - self.landed_t))
        self.landed_t = now
        for fid, line in list(self.landed.items()):
            if line.gone is not None and now > line.gone + 0.5:
                del self.landed[fid]
        if self.fold is not None and self.fold.gone is not None and now > self.fold.gone + 0.5:
            self.fold = None
        if st.box is None or not st.names or st.rings or st.base in MAIN_ORBITS:  # The main overlay draws no landed lines.
            return []
        self._fold(now)
        hw, top, bottom = st.box
        ink = LANDED_INK * st.name_scale
        e = 1.0 - math.exp(-dt / LANDED_GLIDE)
        out = []
        for k, (side, end, room) in enumerate(LANDED_STACKS):
            lines = sorted((o for o in self.landed.values() if o.stack == k and (o.folded is None or
                                                                               now < o.folded + 0.5)),
                           key=lambda o: o.at)  # Oldest first; a line that folds fades in its place.
            if k == 0 and self.fold is not None:
                lines.insert(0, self.fold)
            pitch = LANDED_PITCH if len(lines) <= _holds(room, LANDED_PITCH, ink) else LANDED_TIGHT
            x = -hw + LANDED_INSET if side == "l" else hw - LANDED_INSET
            for j, line in enumerate(lines):
                if end == "foot":  # Newest at the bottom, on the foot's margin.
                    y = bottom - LANDED_END - ink / 2.0 - pitch * (len(lines) - 1 - j)
                else:  # Hung from the top's margin, oldest first, so the newest is at the bottom here too.
                    y = top + LANDED_END + ink / 2.0 + pitch * j
                if line.y is None:  # New: it waits at its place while its stack glides, then fades in.
                    line.y, line.shown = y, now + LANDED_SETTLE
                line.y += (y - line.y) * e
                if now < line.at:
                    continue
                # 0.7 of a name's brightness at mid depth, so a landed line never competes with a live body's name.
                a = 0.7 * NAME_MID * smooth((now - max(line.at, line.shown)) / 0.5)
                for t in (line.gone, line.folded):
                    if t is not None:
                        a *= 1.0 - smooth((now - t) / 0.5)
                if a > 0.01:
                    out.append((line, x, side, a, now - max(line.at, line.shown)))
        return out

    def landed_parts(self, now):
        """API: (text, x, centre y, alpha, reveal seconds, anchor, cut) per part of the companion stage's landed lines
        (see _landed_layout), in the stage's small caps at LANDED_SCALE, quiet. Each line gives two parts: its name,
        its ink starting at x ("l"), and then its age ("\u00b7 4m"), its ink starting at x ("l", in a left stack)
        or ending at x ("r", in a right one), LANDED_SEP after the name. cut: the px of a name's ink that show, the
        last NAME_FADE of them fading out as a cut name's do, or None. An age has its own alpha and is never cut. The
        fold is one part, flush with its stack, never cut."""
        out = []
        for line, x, side, a, reveal in self._landed_layout(now):
            if line is self.fold:
                out.append((line.name, x, line.y, a, reveal, side, None))
                continue
            if line.w is None:
                self._fit(line)
            age = _landed_age(now - line.at)
            name_w = line.nw if line.cut is None else line.cut
            if side == "l":
                out += [(line.name, x, line.y, a, reveal, "l", line.cut),
                        (age, x + name_w + LANDED_SEP, line.y, a, reveal, "l", None)]
            else:
                start = x - LANDED_SCALE * self.measure_label(age) - LANDED_SEP - name_w
                out += [(line.name, start, line.y, a, reveal, "l", line.cut), (age, x, line.y, a, reveal, "r", None)]
        return out

    def landed_lines(self, now):
        """API, deprecated: kept until the overlay draws landed_parts. (text, x, centre y, alpha, reveal seconds,
        anchor) per landed line, whole (a long name passes LANDED_WIDE: landed_parts cuts it), and the fold."""
        out = []
        for line, x, side, a, reveal in self._landed_layout(now):
            if line is not self.fold and line.w is None:
                self._fit(line)
            text = line.name if line is self.fold else f"{line.name} {_landed_age(now - line.at)}"
            out.append((text, x, line.y, a, reveal, side))
        return out

    def _fit(self, line):
        """A landed line's measures: its name's width (nw) and its cut, so the name and the widest age a line lives
        to ("30m") fit LANDED_WIDE (the age stays whole); and its whole line's width (w), which a new lettering
        clears."""
        age = LANDED_SCALE * max(self.measure_label(_landed_age(60.0 * m)) for m in (0, 20, 28, 30))
        line.nw = LANDED_SCALE * self.measure_label(line.name)
        room = LANDED_WIDE - age - LANDED_SEP
        line.cut = room if line.nw > room else None
        line.w = line.nw + LANDED_SEP + age

    def landed_boxes(self):
        """Each stack's room, (x0, y0, x1, y1), held from the start whether or not a line shows, so no seat, name or
        detail line ever depends on how many have landed. Empty on a stage that shows none."""
        st = self.stage
        if st.box is None or not st.names or st.rings or st.base in MAIN_ORBITS:
            return ()
        hw, top, bottom = st.box
        boxes = []
        for side, end, room in LANDED_STACKS:
            x0 = -hw + LANDED_INSET if side == "l" else hw - LANDED_INSET - LANDED_WIDE
            y0 = bottom - LANDED_END - room if end == "foot" else top + LANDED_END
            boxes.append((x0, y0, x0 + LANDED_WIDE, y0 + room))
        return tuple(boxes)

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
        keeps 16 px off the loop's box, the "LAST ANSWER" hint and the landed stacks, and slides toward the loop only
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
        cut = b.shown != b.name or b.cut is not None or b.fit is not None
        top = y + b.low + NAME_GAP + (0.0 if cut else 16.0 * ns)  # A cut name's detail takes its place, whole.
        young = sum(1 for yg in b.young if yg.gone is None)
        meta = [w for w in (model_label(b.model), _duration(now - b.since),  # The model line.
                            f"{young} subagent{'' if young == 1 else 's'}" if young else None) if w]
        if self.orbit_fit:
            left, right = self._lane()
            text = " · ".join(meta + ([b.doing] if b.doing else []))
            text, _ = self._shown(text, self.measure_label(text), min(DETAIL_WIDE, right - left))
            half = self.measure_label(text) / 2
            if not text or half * 2 > right - left:
                return []
            x = max(left + half, min(right - half, x))
            top = y + b.low + NAME_GAP + (-18 if st.base is CRESCENT and self.orbit_fit["crescent_flip"] else 22)
            return [(text, x, top, self.hover_a, 9.0, "c")]
        lx, ly = LOOP_BOX
        others = [(-lx - 16.0, self.loop_y - ly - 16.0, lx + 16.0, self.loop_y + ly + 16.0)]  # The loop, and 16 px.
        if st.hint:
            hx, hy0, hy1 = st.hint
            others.append((-hx - 16.0, self.loop_y + hy0 - 16.0, hx + 16.0, self.loop_y + hy1 + 16.0))
        others += [(c[0] - LANDED_GAP, c[1] - LANDED_GAP, c[2] + LANDED_GAP, c[3] + LANDED_GAP)
                   for c in self.landed_boxes() if c]  # The landed stacks, and 16 px.
        g = 8.0 * ns  # Every body, young, hair and name: 8 px at name scale 1.

        def fading(o):
            """The box of o's outgoing text while its name cross-fades to a new fit (see names), else nothing."""
            if o.was is None:
                return []
            text, half, wcut = o.was
            w0, _ = o.name_span(o.last[0], half)
            ot = o.last[1] + o.low + NAME_GAP
            return [(w0 - g, ot - g, w0 + (2.0 * half if wcut is None else wcut) + g, ot + 14.0 * ns + g)]
        for o in self.bodies.values():
            if o.last is None:
                continue
            others += [(y0[0] - g, y0[1] - g, y0[2] + g, y0[3] + g) for y0 in (yg.box for yg in o.young
                                                                                if yg.slot is not None) if y0]
            if o is not b:
                ox, oy = o.last[0], o.last[1]
                r = reach(o.plan) * o.last[3] + DETAIL_BODY
                others.append((ox - r, oy - r, ox + r, oy + r))  # Its body: its reach all round, and DETAIL_BODY.
                if o.name_a > 0.01:
                    ot = oy + o.low + NAME_GAP
                    ox0, ox1 = o.name_span(ox)
                    others.append((ox0 - g, ot - g, ox1 + g, ot + 14.0 * ns + g))
                others += fading(o)
        edge = st.box[0] - 24.0 if st.box else 1e9  # 24 px inside the stage's edge.
        # Its places, in order: growing away from the loop (ending under its name's right end left of the loop,
        # starting under its left end right of it, centred under the loop), then the other ways.
        own = "c" if abs(x) < lx else "r" if x < 0.0 else "l"
        anchors = [own] + [a for a in ("l", "r", "c") if a != own]
        n0, n1 = b.name_span(x)
        nt = y + b.low + NAME_GAP  # Its own name, while it shows (a cut name gives way to its detail).
        mine = [] if cut or b.name_a <= 0.01 else [(n0 - g, nt - g, n1 + g, nt + 14.0 * ns + g)] + fading(b)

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

        def fit(anchor, at, lines, top, slide=False):
            """The lines placed at anchor and at from top down, or None if one would leave the stage or meet any of
            others. Every line shares one alignment, slid inward together as far as the widest needs. slide: first
            slid from at (an "l" start right, an "r" end left) past whatever it meets, at most DETAIL_WIDE / 2, and
            clear of its own name where that shows."""
            obs = others + mine if slide else others  # Beside: its own name too, while it shows.
            sizes = [measure(line) for line in lines]
            most = max(sizes, default=0.0)
            if most > 2.0 * edge:
                return None
            if top - 2.0 < y_top or top + (len(lines) - 1) * 14.0 * ns + 13.0 * ns > y_bot:
                return None  # Above the window's top, or below its foot (as grown for the rows under it).
            if slide:
                foot = top + (len(lines) - 1) * 14.0 * ns + 13.0 * ns
                hits = [(o[0] - 4.0, o[2] + 4.0) for o in obs if top - 2.0 < o[3] and o[1] < foot]
                start = at
                for _ in range(len(hits) + 1):  # Each pass clears at least one: a fixed end.
                    x0 = at if anchor == "l" else at - most
                    hit = next(((h0, h1) for h0, h1 in hits if h0 < x0 + most and x0 < h1), None)
                    if hit is None:
                        break
                    at = hit[1] if anchor == "l" else hit[0]
                if abs(at - start) > DETAIL_WIDE / 2.0 or (at + most > edge if anchor == "l" else at - most < -edge):
                    return None
            at = max(at, -edge + most) if anchor == "r" else min(at, edge - most) if anchor == "l" else max(
                -edge + most / 2.0, min(edge - most / 2.0, at))
            placed = []
            for k, (line, w) in enumerate(zip(lines, sizes)):
                left = at - w if anchor == "r" else at if anchor == "l" else at - w / 2.0
                t = top + k * 14.0 * ns
                box = (left - 4.0, t - 2.0, left + w + 4.0, t + 13.0 * ns)
                if any(box[0] < o[2] and o[0] < box[2] and box[1] < o[3] and o[1] < box[3] for o in obs):
                    return None
                placed.append((line, at, t + (4.0 * ns if anchor != "c" else 0.0)))
            return placed

        alpha = 0.8 * self.hover_a * (b.name_a if b.origin is not None and now < b.born + 2.7 else 1.0)
        if cut:  # A cut name's detail comes in once its name has gone: one at a time on the same line.
            alpha *= max(0.0, 2.0 * b.swap - 1.0)
        y_top, y_bot = -1e9, 1e9
        if st.box is not None:  # Inside the window, EDGE_CLEAR from its top and its foot (DETAIL_FOOT on the stage).
            y_top = st.box[1] + EDGE_CLEAR
            y_bot = st.box[1] + self.needed_height() - EDGE_CLEAR if st.rings else st.box[2] - DETAIL_FOOT
        clear = lx + 16.0 + 4.0  # A block slid off the loop's side: the loop's 16 px, and a line's own 4.
        above = y - reach(b.plan) * b.last[3] - g - 2.0 - 13.0 * ns  # The last line's top, above its own body.
        # What it shows, most first: the whole name, the model line and what it does; without what it does; the whole
        # name alone. Where, in order: below (its name's place), below slid off the loop's side, above its body, and
        # beside it, toward the loop, slid past whatever it meets. At
        # each, each anchor (growing away from the loop first) and each width once. Only when no whole name fits
        # anywhere, the same again with its first words (no fewer than it shows). Every loop here has a fixed end.
        step = 14.0 * ns
        caps = {"below": 0 if top - 2.0 < y_top else int((y_bot - 13.0 * ns - top) // step) + 1,
                "above": 0 if above + 13.0 * ns > y_bot else int((above - 2.0 - y_top) // step) + 1}
        caps["slid"] = caps["below"]  # How many lines fit inside the window's top and foot, per place.
        caps["beside"] = int((y_bot - 13.0 * ns - y_top - 2.0) // step) + 1
        side = reach(b.plan) * b.last[3] + DETAIL_BODY + 4.0  # Beside: clear of its own body as of another's.
        for partial, show_meta, show_doing in [(p, m, d) for p in ((False, True) if cut else (False,))
                                               for m, d in ((True, True), (True, False), (False, False))
                                               if b.doing or not d]:
            for place in ("below", "slid", "above", "beside"):
                for anchor in anchors:
                    at = spot(anchor)
                    if place == "beside":  # Level with its body, growing toward the loop.
                        if anchor == "c" or (anchor == "l") != (x < 0.0):
                            continue
                        at = x + side if anchor == "l" else x - side
                    elif place == "slid":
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
                        t0 = top if place in ("below", "slid") else above - (len(block) - 1) * step
                        if place == "beside":  # Centred on its body, inside the window.
                            t0 = max(y_top + 2.0, min(y_bot - 13.0 * ns - (len(block) - 1) * step,
                                                      y - ((len(block) - 1) * step + 13.0 * ns) / 2.0))
                        placed = fit(anchor, at, block, t0, place == "beside")
                        if placed:
                            b.told = True
                            return [(line, ax, ty, alpha, 9.0, anchor) for line, ax, ty in placed]
        return []  # No honest room: a cut name stays lit, and shows no detail.


DETAIL_WIDE = 360.0  # The detail line's widest before it wraps, in px.
DETAIL_BODY = 6.0  # A detail line's least gap to another body's reach, at any scale.
DETAIL_FOOT = 12.0  # A detail line's least gap to the stage's foot: under the lowest name a cut word's two lines fit.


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


def _landed_age(seconds):
    return "\u00b7 " + _duration(seconds)


def _duration(seconds):
    """Elapsed time to the last complete minute."""
    if seconds < 60:
        return "<1m"
    hours, minutes = divmod(int(seconds // 60), 60)
    if not hours:
        return f"{minutes}m"
    return f"{hours}h {minutes:02d}m" if minutes else f"{hours}h"


def _holds(room, pitch, ink):
    """How many landed lines a stack room px high holds at pitch, each ink px high."""
    return 1 + int((room - ink) // pitch)


class Landed:
    """A landed flight's line: its name, when it landed, its stack (an index in LANDED_STACKS), its middle's y as it
    eases, when it first showed, when it began to leave, when it folded, and its measures (see _fit)."""
    __slots__ = ("name", "at", "stack", "y", "shown", "gone", "folded", "w", "nw", "cut")

    def __init__(self, name, at):
        self.name, self.at = name, at
        self.stack = self.y = self.shown = self.gone = self.folded = self.w = self.nw = self.cut = None


LANDED_GAP = 16.0  # The least gap from a landed stack's room to any body, young, name or detail line.
# API: landed lines are lettered at LANDED_SCALE of a label's size on the stage, in short stacks in the stage's free
# corners. The tilted orbit leaves two free: the lower left and the upper right (names reach the lower right, and
# bodies the upper left). Each stack's room is held from the start: LANDED_WIDE wide, LANDED_INSET in from the side
# and LANDED_END from the foot or the top, and as high as the ink beside it allows with LANDED_GAP to spare, measured
# over 1 to 15 threads with 0, 2 or 4 moons a world and long names. Each holds 4 lines at LANDED_PITCH and 5 at
# LANDED_TIGHT: so 8 lines show at full pitch, 9 and 10 at the closed one. Past LANDED_SHOWN the oldest fold into one
# line ("6 earlier") at the top of the foot stack. (A line lives 30 minutes in the feed; a busy half hour gives 15.)
LANDED_SCALE, LANDED_PITCH, LANDED_TIGHT, LANDED_INK = 0.75, 12.0, 8.0, 8.25  # LANDED_INK: its height at name scale 1.
LANDED_WIDE, LANDED_INSET, LANDED_END = 115.0, 24.0, 12.0
LANDED_STACKS = (("l", "foot", 44.0), ("r", "top", 46.0))  # (side, end, room px high); the foot stacks fill first.
LANDED_SHOWN, LANDED_SEP = 10, 6.0  # The most entries that show, the fold one of them; the px from a name to its age.
LANDED_GLIDE = 0.35  # The glide's time constant in s as a stack moves.
LANDED_SETTLE = 1.0  # Seconds a new line waits while its stack glides, before it fades in.


# A finished thread comes home (the owner, 2026-12-06): its planet falls along an inward spiral into the loop's
# crossing, the loop flares from there both ways, and a ripple leaves the loop along the orbit's own shape, lighting
# the orbit's line and every planet it passes. An update is still a pulse; only the end comes home.
# A finished thread comes home (the owner's pick, 2026-12-06): its grains unwind off their rails and flow into the
# loop's nearest point; the loop shimmers from there and a ripple runs both ways round the orbit's line.
UNWIND_SPREAD = 0.8  # Seconds between its first grain leaving (a ring) and its last (the limb).
UNWIND_TRAVEL = 1.2  # Seconds each grain takes from its rail to the loop.
UNWIND_BAND = 0.9  # The stretch of the loop its grains spread along, in loop parameter (radians of 2 pi).
UNWIND_BOW = 0.22  # How far each grain's curve bends, as a share of its way: all bend the same way, one swirl.
UNWIND_ARRIVE = 0.25 * UNWIND_SPREAD + 0.8 * UNWIND_TRAVEL  # When its dust reaches the loop: the shimmer and ripple.
RETURN = UNWIND_SPREAD + UNWIND_TRAVEL
RIPPLE_TIME = 2.2  # Seconds the ripple takes from the finished planet's seat to the far side of the orbit.
RIPPLE_SIGMA = 0.45  # Its bump's width, in radians of the orbit.
RIPPLE_LIFT = 0.6  # How much brighter a planet glows as the bump passes it.
TRACE_RIPPLE = 2.2  # The orbit's line glows this many times RIPPLE_LIFT: it is faint, so the ripple reads on it.
UNWIND, FLIGHT, SETTLE = 0.0, RETURN, RIPPLE_TIME  # API: a landed planet's way home, then its ripple, from finish_at.
# The orbit's line (the owner, 2026-12-06: "a little bit of faint orbit lines when you open Rook"): one whisper of dust
# along the orbit the planets ride. It opens out of the loop with the view, drifts at the planets' pace, and parts
# round each planet and name, so it never crosses one.
TRACE_LIGHT = 0.30  # Its light in front of the loop, before SCREEN_GAMMA (behind it, TRACE_BACK of that).
TRACE_BACK = 0.55
# A send that starts a thread (the owner's pick, 2026-12-06: the satellite delivers the planet): the new planet's own
# grains leave the satellite's port, ride the send strand as one stream and wind onto their rails at the seat.
POUR_SPREAD = 0.7  # Seconds between its first grain leaving the port (the limb) and its last (the rings).
POUR_TRAVEL = 1.8  # Seconds each grain takes from the port to its rail.
POUR = POUR_SPREAD + POUR_TRAVEL
POUR_WIDTH = 3.0  # The stream's half width at its widest, in px.
POUR_SWIRL = 1.1  # Radians each grain winds round the planet's centre as it settles onto its rail.
POUR_LIGHT = 0.62  # A grain's light in the stream, in dust rows (the loop's rest grain is LOOP_REST).
# Genesis (the owner, 2026-12-07): a send that starts a thread bursts the loop (devs_pack's genesis form). The burst's
# wave runs out across the stage and lights the orbit's line as it crosses it, and the new planet is born at its seat
# in a small big bang: a point of light swells there, bursts outward, and falls back in onto the planet's rails.
WAVE_FROM = 0.06  # The genesis wave's size as it leaves the burst, as a share of the orbit's.
WAVE_TRAVEL = 0.75  # Seconds the wave takes from the burst to the orbit's line. It slows a little as it goes.
WAVE_GRAINS = 480  # Grains in the wave's line: the front and a thin band just behind it, each one unbroken.
WAVE_LAG = 0.1  # Seconds the wave leaves after the fire: the drawn burst trails its targets by about this much.
WAVE_LIGHT = 1.4  # The wave's light at the burst, against the loop's rest grain; it dims a little as it widens.
WAVE_GLOW = 0.9  # The time constant, s, of the orbit's flash fading once the wave has met it.
SHOCK_LIFT = 5.0  # How much brighter the orbit's line glows as the wave meets it, times its own light.
SHOCK_BODY = 0.45  # And each planet in orbit.
SHOCK_LINK = 14.0  # A planet born on screen within this many seconds of a wave is that send's: born in a big bang.
BANG_SEED = 0.45  # Seconds the point of light swells at the seat before it bursts.
BANG_OUT = 0.45  # Seconds the burst takes to throw the grains out.
BANG_SPREAD = 0.4  # Seconds between the limb's grains turning back and the rings'.
BANG_IN = 0.85  # Seconds each grain takes to fall back in onto its rail.
BANG = BANG_SEED + 0.4 * BANG_OUT + BANG_SPREAD + BANG_IN
BANG_REACH = (0.5, 2.4)  # How far the burst throws a grain, in planet radii: a full burst of light, not a ring.
BANG_LIGHT = 0.95  # A grain's light in the burst, against the loop's rest grain.
NEWBORN_NAME = 1.2  # Seconds a newborn's name shows on it once it has formed, before a send's hush takes it again.
IGNITE_LIFT, IGNITE_SIGMA = 3.0, 26.0  # How the orbit's line gathers light at a seat about to be lit, and how widely.
RECEIVE_LIFT, RECEIVE_TIME = 1.2, 0.7  # A planet's glow as a send's light lands on it, and its fade's time constant.
THROW_TIME = 0.75  # Seconds a send's comet takes from the loop to the planet: thrown, it slows into the planet.
THROW_HELD = THROW_TIME + 5.0 * RECEIVE_TIME  # Seconds a throw is kept: its flight, then its planet's glow.
SEND_LEAD = 3.0  # A throw is set at most this many seconds before it leaves (the send form's fire).
THROW_HEAD = 2.4  # The thrown orb's light, against the loop's rest grain.
THROW_ORB = 24  # Grains in the orb of energy at its head, ...
THROW_TRAIL = 48  # ... and in its unbroken tail.
THROW_TAIL = 0.2  # Seconds of its own way the tail holds behind the orb.
THROW_PORT = 9.0  # Where it leaves: the genesis ball's edge on the planet's side, px from the loop's centre.
THROW_SWING = 70.0  # The least it swings out from the lobe before it curves in, px, so a near planet still gets an arc.
LOOP_REST = 1.0  # The loop's rest grain's brightness in dust rows: a limb's lit arc matches it.
QUIET = 0.8  # The other planets' light while one asks.
ASK_BREATH, ASK_RISE, ASK_LOW, ASK_HIGH = 2.0, 0.6, 0.55, 1.35  # An asking planet's breath: period, first rise, range.
SEAT_WAIT = 1.5  # Seconds a newborn waits for a clear place at most: then it condenses at its seat regardless, as a
# thread must always show.
SEAT_CLEAR = 0.7  # A seat angle per unit of body size over orbit width (count_scale): two bodies this far apart on
# the stage's orbit keep 2 px between their discs and rings all the way round. Measured over the widest worlds: 0.552
# rad at 6 threads, 0.472 at 9, 0.399 at 12 to 15 (0.65 to 0.66 of size over width). An even share always holds it.
GLIDE = 1.8  # Seconds a body takes to glide to a new seat, on an ease in and out with no overshoot.
NAME_OUT = 0.25  # Seconds a name takes to fade out before its body glides, and back in once it rests.
FLARE = 0.2  # Seconds the limb rises to 1.3 times on a pulse's side as it leaves.
BEAM_GAP = 0.4  # The least time between two pulses from one planet; extras queue.
BEAM_TIME = 0.55  # Seconds a pulse's head takes from the limb to the loop: it eases out of the limb and still
# carries most of its speed into the loop, which takes it in.
BEAM_HEAD = 1.6  # A pulse's head's light, against the loop's rest grain.
BEAM_GRAINS = 22  # Grains in a pulse: its head and its tail.
BEAM_LAG = 0.011  # Seconds each tail grain runs behind the one before it, on the head's own path: the tail is the
# head's recent past, so it bends with the curve and never kinks.
BEAM_KNOT = 5  # The grains that ride together as a pulse's bright head (the owner, 2026-12-07: a comet, not dots).
BEAM_STREAK = 50.0  # How far the shader draws a pulse's head along its way, as the send strands' heads are.
BEAM_BOW = 0.12  # How far the pulse's curve bows from the straight way, as a share of its length.
SHIMMER_TIME, SHIMMER_SIGMA = 1.2, 0.06  # The loop's shimmer: how long it runs, and its bump's sigma (path share).
SHIMMER_PEAK, SHIMMER_MOST = 0.55, 0.7  # One hit's bump, and the most that overlapping hits add up to.
SHIMMER_FORM_SIGMA, SHIMMER_FORM_RUN = 0.12, 1.0  # On another form: the bump's sigma (a share of its longer side), and
# the seconds its front takes to cross the form.
MOON_CONDENSE, MOON_THIN = 0.8, 0.8  # Seconds a moonlet takes to condense, and to thin.
DEBRIS_SIZE = 0.18  # A small moon's radius against its parent's, past the fourth.
SPARK_KEEP = 0.6  # A sparkle slot among close neighbours keeps this share of its light: it twinkles as the loop's do,
# without stacking into haze.
SPARK_EVEN = 0.5  # A sparkle slot's brightness against its neighbours': 2.25 times this, so it still twinkles.
XFADE = 0.7  # Seconds a planet takes to crossfade to a new grain count.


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
    """Take a planet and its moonlets off at once, with no thinning: for a flight that ends unseen."""
    b = flock.bodies.get(tid)
    if b is not None:
        flock._drop(b)


def answered_now(flock, tid, at):
    """An answer that comes unseen: the asking stillness ends at once, not on the next view."""
    flock.answered(tid, at)
    flock.bodies[tid].ask_p = 0.0


def young_home_now(flock, tid, cid, going=False):
    """Take a moonlet off at once, with no thinning: for a subagent that ends unseen. going takes only one already
    thinning, so a live moonlet that took the same id again stays."""
    b = flock.bodies.get(tid)
    for y in list(b.young) if b is not None else ():
        if y.cid == cid and (not going or y.gone is not None):
            flock.pool.free(y.slot)
            b.young.remove(y)


def loop_point(flock, x, y):
    """The loop's point nearest (x, y)."""
    a = flock._loop_angle(x, y)
    return flock.loop_at(a)


def _rows_at(rows, slot, n):
    """The row indices (times 11) of a grain set of n in slot, as far as rows reach."""
    return [i * 11 for i in slot_range(slot, n) if i * 11 + 11 <= len(rows)]


def _peel(progress, lag=0.0):
    """Spin at full radius first. Each following grain leaves the rim a little later. The radius eases in and out,
    so it never drops in a burst while the swirl is still slow."""
    start = 0.10 + 0.34 * lag
    return smooth((progress - start) / (1.0 - start))


SWIRL = 7.0  # Radians the closing orrery turns past its own spin.
TRAIL = 0.2  # How far a planet's last grain runs behind its lead, in closing progress.


def _swirl(progress, lag=0.0):
    """(progress, turn) for a grain lag behind the lead. The turn leads from the first frame and the radius follows,
    so the orrery never draws in before it spins. The lag opens and closes again, so a planet stretches into its
    trail and arrives whole."""
    progress -= TRAIL * lag * 4.0 * progress * (1.0 - progress)
    return progress, SWIRL * progress * (0.4 + 0.6 * progress)


def infold_scale(flock):
    """The radius of the leading grains and their names, as a fraction of the open orbit."""
    return 1.0 - _peel(1.0 - flock.open_k) if flock.stage.base is ORRERY and flock.closing else 1.0


def fold(flock, rows, now, k):
    """The view opening (k rises to 1) and closing (k falls to 0): each planet condenses at its seat as it does when
    it is born (its limb first, then its bands, then its rings; its moonlets beside it), and the closing runs the
    same way back. Nothing travels from the loop. The orrery closes otherwise: the whole system, its line and its
    planets with their moons, draws in toward the loop as it turns, and fades as it nears it (see Familiars.step).
    rows is flock.rows' output, changed in place."""
    if k >= 1.0 or not rows:
        return rows
    st = flock.stage
    if st.base is ORRERY and flock.closing:
        progress, ly = 1.0 - k, flock.loop_y
        gather = smooth((progress - 0.06) / 0.50)
        phase = getattr(flock, "trace_phase", 0.0)
        # Keep each arc tied to its planet in the spinning ring, even if the roster changes mid-return.
        if flock.return_seats is None:
            seats = sorted({(b.theta - phase + TAU) % TAU for b in flock.bodies.values()
                            if b.finish_at is None and b.last is not None and b.slot is not None})
            if len(seats) > 5:
                seats = [seats[i * len(seats) // 5] for i in range(5)]
            flock.return_seats = seats
        seats = flock.return_seats
        arc = 0
        rim = 1.0 - smooth((progress - 0.15) / 0.40)
        glow = 0.55 * gather * getattr(flock, "trace_a", 0.0)
        rx = st.rx * flock.trace_spread
        ry = st.ry * (0.6 + 0.4 * flock.trace_spread ** 2)
        cx, cy = 0., st.cy
        if fit := flock.orbit_fit:
            cx, cy = fit["ox"], fit["oy"]
            rx, ry = st.rx * fit["scale"], peek.ARC_Y * fit["scale"] if cy else peek.RING_Y
        for j, i in enumerate(_rows_at(rows, flock.trace_slot, st.trace)):
            if not seats:
                rows[i + 2] *= k
                continue
            a = TAU * j / st.trace
            while arc < len(seats) and seats[arc] < a:
                arc += 1
            end = seats[arc] if arc < len(seats) else seats[0] + TAU
            start = seats[arc - 1] if arc else seats[-1] - TAU
            # Only the dust just behind the planet peels away. Spread the rest across the vacated rim.
            span = end - start
            sweep = min(TAU / 5, 0.65 * span)
            lag = min(1.0, (end - a) / sweep)
            u = _peel(progress, lag)
            t = u - 1.65 * u * u * (1.0 - u) * lag
            th = phase + a + min(end - a, (a - start) * sweep / (span - sweep)) * gather
            # Turn after the orbit's warp, just as the planet does.
            th += st.warp * sin(2.0 * th) + _swirl(progress, lag)[1]
            rows[i] = (cx + rx * sin(th)) * (1.0 - t)
            rows[i + 1] = ly + (cy - ly + ry * cos(th)) * (1.0 - t)
            trail = glow * smooth((1.0 - lag) / 0.35)
            rows[i + 2] = ((rows[i + 2] + 0.12 * glow) * rim + trail) * smooth((1.0 - t) / 0.59)
        p = _peel(progress)
        k = 1.0 - p
        release = smooth((progress - 0.15) / 0.5)  # The planet gives its shape to its trail as it turns.
        width = k * (1.0 - 0.60 * release)
        light = smooth(k / 0.59)
        for b in flock.bodies.values():
            if b.last is None or b.slot is None:
                continue
            x, y = b.last[:2]
            # Turn the seat in the orbit's own proportions. Keep local offsets in screen pixels.
            aspect = rx / ry if fit else st.rx * b.spread / (st.ry * (0.6 + 0.4 * b.spread ** 2))
            dx, dy = x - cx, y - cy
            # The way the seat turns: grains at the back trail and the front leads, so the planet stretches into
            # its trail instead of scattering.
            tx, ty = dy * aspect, -dx / aspect
            norm = math.hypot(tx, ty) or 1.0
            tx, ty = tx / norm, ty / norm
            slots = [(b.slot, len(b.grains))]
            if b.old is not None:
                slots.append((b.old[0], len(b.old[1])))
            slots.extend((yg.slot, yg.grains) for yg in b.young if yg.slot is not None)
            # One trail scale for the whole system, its moons too, as phone/flights.js has it.
            at = [i for slot, count in slots for i in _rows_at(rows, slot, count)]
            along = [(rows[i] - x) * tx + (rows[i + 1] - y) * ty for i in at]
            reach = max(map(abs, along), default=0.0)
            for j, i in enumerate(at):
                mix = (j * 0.618033989) % 1.0  # A planet with no extent trails in grain order.
                tail = 0.75 * (0.5 - 0.5 * along[j] / reach) + 0.25 * mix if reach > 1e-6 else mix
                q, angle = _swirl(progress, tail)
                r = 1.0 - _peel(q)
                c, s = cos(angle), sin(angle)
                rows[i] = r * (cx + dx * c + dy * aspect * s) + width * (rows[i] - x)
                rows[i + 1] = ly + (cy - ly) * r + r * (dy * c - dx / aspect * s) + width * (rows[i + 1] - y)
                rows[i + 2] *= light * (1.0 - 0.35 * release * tail)
                if rows[i + 10] < 0.0:
                    rows[i + 6] *= width
                    rows[i + 2] *= 1.0 - smooth(p / 0.32)
        return rows
    for b in flock.bodies.values():
        if b.last is None:
            continue
        if b.bang_at is not None and now - b.bang_at < BANG:  # Its bang is its forming: the opening only lights it.
            slots = [(b.slot, len(b.grains))] + ([(b.old[0], len(b.old[1]))] if b.old is not None else [])
            slots += [(yg.slot, yg.grains) for yg in b.young if yg.slot is not None]
            for slot, n in slots:
                for i in _rows_at(rows, slot, n) if slot is not None else ():
                    rows[i + 2] *= k
            continue
        x, y, _, size, _ = b.last
        kb = k
        if st.base is CRESCENT:  # Each planet forms once the unfurling line has reached it (see _trace_rows), over nearly
            # half the open, so it condenses and thins over many frames, never in two. Whole at the ends too by k 1.
            kb = smooth((k - 1.1 * abs(arc_u(b.theta) - 0.5)) / 0.45)
        elif st.base is ORRERY:  # The wave runs out first (see wave_rows); then the planets form, left to right.
            kb = smooth((k - 0.4 - 0.4 * (0.5 + 0.5 * x / st.rx)) / 0.2)
        t = kb * CONDENSE
        sets = [(b.slot, b.grains, x, y, size, [g[7] for g in b.grains], CONDENSE, t)]
        if b.old is not None:
            sets.append((b.old[0], b.old[1], x, y, size, [g[7] for g in b.old[1]], CONDENSE, t))
        for yg in b.young:
            if yg.slot is not None and yg.at is not None:
                xv, yv, _, s = yg.at
                n = yg.grains
                # Its moons form on the planet's own clock: whole when it is (kb 1), and thinning with it.
                sets.append((yg.slot, range(n), x + xv * size, y + yv * size, max(s, 2.0),
                             [i / max(1, n - 1) for i in range(n)], MOON_CONDENSE, t * MOON_CONDENSE / CONDENSE))
        for slot, grains, cx, cy, r, orders, length, tt in sets:
            if slot is None:  # It waits for room: nothing of it is drawn.
                continue
            at = _rows_at(rows, slot, len(grains))
            seg = [v for n in at for v in rows[n:n + 11]]
            seg = _condense(seg, orders[:len(at)], cx, cy, r, max(0.0, tt), length) if tt > 0.0 else seg
            for j, n in enumerate(at):
                rows[n:n + 11] = seg[j * 11:j * 11 + 11]
                if tt <= 0.0:
                    rows[n + 2] = 0.0
    return rows


def _comet(out, x0, y0, mx, my, x1, y1, t, flight, rad, head, hue=0.0):
    """A pulse's BEAM_GRAINS rows into out, t s after it left a planet's limb (x0, y0) for the loop (x1, y1) on the
    curve through the control point (mx, my): its head at head (against the loop's rest grain) and its tail the head's
    recent past, fading and shedding a little sideways. It eases out of the limb and reaches the loop at most of its
    speed, and fades as the loop takes it in: nothing passes the end, nothing is left. hue is its planet's tone offset
    (see HUES): its head wears the colour, and its tail and its landing give it back to Rook's gold (see GLOWS)."""
    d = math.hypot(x1 - x0, y1 - y0) or 1.0
    ux, uy = (x1 - x0) / d, (y1 - y0) / d
    for j in range(BEAM_GRAINS):  # Always BEAM_GRAINS rows, so the rows after keep their instance numbers.
        tone = 2.0
        # The first BEAM_KNOT grains ride close together as the comet's bright head; the rest trail it.
        lag = BEAM_LAG * (0.25 * j if j < BEAM_KNOT else 0.25 * BEAM_KNOT + 0.65 * (j - BEAM_KNOT))
        p = (t - lag) / flight
        if p <= 0.0 or p >= 1.0:
            out.extend((x1, y1, 0.0, 0.3, 0.0, 0.0, rad, 0.6, 1.0, tone, 1.0))
            continue
        h = p * p * (2.2 - 1.2 * p)  # Out of the limb from rest; into the loop at most of its speed.
        m = 1.0 - h
        gx, gy = m * m * x0 + 2.0 * m * h * mx + h * h * x1, m * m * y0 + 2.0 * m * h * my + h * h * y1
        tail = max(0, j - BEAM_KNOT)
        if hue:
            tone += hue + 0.9 * (1.0 - smooth(tail / (BEAM_GRAINS - BEAM_KNOT))) * (1.0 - smooth((p - 0.45) / 0.5))
        sway = ((j * 0.754878 + 0.31) % 1.0 - 0.5) * (0.35 * tail if tail else 1.4)  # The tail sheds sideways.
        gx, gy = gx - uy * sway, gy + ux * sway
        if tail:
            v = 0.7 * head * LOOP_REST * (1.0 - tail / (BEAM_GRAINS - BEAM_KNOT)) ** 1.6
        else:
            v = head * LOOP_REST * (1.0 - 0.08 * j)
        v *= smooth((t - lag) / 0.12) * (1.0 - smooth((p - 0.75) / 0.25))  # Out of its start; into its end.
        tx, ty = 2.0 * m * (mx - x0) + 2.0 * h * (x1 - mx), 2.0 * m * (my - y0) + 2.0 * h * (y1 - my)
        q = (BEAM_STREAK * (1.0 - tail / BEAM_GRAINS)) / (math.hypot(tx, ty) or 1.0)  # Streaked along its way.
        out.extend((gx, gy, v, 0.3, tx * q, ty * q, rad * (1.1 if j == 0 else 1.0), 0.6, 1.0, tone, 1.0))


def _throw_rows(out, x0, y0, mx, my, x1, y1, t, rad):
    """A send thrown into a planet in flight, t s after it left the loop at (x0, y0), as THROW_ORB + THROW_TRAIL rows
    into out: a small turning orb of energy that flies the curve through (mx, my) to the planet's limb (x1, y1),
    leaving fast and slowing into the planet, and an unbroken tail of light, each grain streaked along the way. It
    swells out of the lobe and the planet takes it in: nothing passes the limb and nothing is left behind."""

    def at(u):  # Where the orb is u s after it left: ease out along the curve, and its heading.
        p = min(1.0, max(0.0, u / THROW_TIME))
        h = 1.0 - (1.0 - p) ** 2
        m = 1.0 - h
        return (m * m * x0 + 2.0 * m * h * mx + h * h * x1, m * m * y0 + 2.0 * m * h * my + h * h * y1,
                2.0 * m * (mx - x0) + 2.0 * h * (x1 - mx), 2.0 * m * (my - y0) + 2.0 * h * (y1 - my), p)

    gone = 1.0 - smooth((t / THROW_TIME - 0.82) / 0.18)  # The planet takes the orb in.
    swell = smooth(t / 0.1)
    for j in range(THROW_ORB):  # The orb: grains on a small turning sphere about its centre, brightest at the core.
        gx, gy, tx, ty, p = at(t)
        k = j / THROW_ORB
        r = 5.5 * swell * ((j * 0.618034) % 1.0) ** 1.6 * (1.0 - 0.5 * p)  # Dense at its core.
        a = TAU * ((j * 0.381966) % 1.0) + 9.0 * t
        q = 14.0 / (math.hypot(tx, ty) or 1.0)
        v = THROW_HEAD * LOOP_REST * swell * gone * (1.0 - 0.45 * k) if 0.0 <= t < THROW_TIME else 0.0
        out.extend((gx + r * cos(a), gy + 0.8 * r * sin(a), v, 0.3, tx * q, ty * q, rad * (1.2 - 0.3 * k), 0.6, 1.0,
                    2.0, 1.0))
    for j in range(THROW_TRAIL):  # The tail: the orb's own recent way, fading behind it.
        lag = THROW_TAIL * (j + 1) / THROW_TRAIL
        u = t - lag
        if u <= 0.0 or u >= THROW_TIME:
            out.extend((x1, y1, 0.0, 0.3, 0.0, 0.0, rad, 0.6, 1.0, 2.0, 1.0))
            continue
        gx, gy, tx, ty, p = at(u)
        f = 1.0 - (j + 1) / THROW_TRAIL
        sway = ((j * 0.754878 + 0.31) % 1.0 - 0.5) * 2.2 * (1.0 - f)  # It sheds a little sideways as it fades.
        n = math.hypot(tx, ty) or 1.0
        q = 9.0 / n
        v = 0.8 * THROW_HEAD * LOOP_REST * f ** 1.4 * smooth(u / 0.08) * gone * (1.0 - smooth((p - 0.85) / 0.15))
        out.extend((gx - ty / n * sway, gy + tx / n * sway, v, 0.3, tx * q, ty * q, rad, 0.6, 1.0, 2.0, 1.0))


def wave_rows(flock, now, out):
    """The genesis waves in flight as dust rows into out: each a thin line of light in the orbit's own shape that
    leaves the burst at WAVE_FROM of the orbit's size, widens out to it in WAVE_TRAVEL s, slowing a little, and is
    taken in as it meets it (the line then flashes: see Familiars._shock_lift). A ring stage draws none."""
    st = flock.stage
    live = [at for at in flock.shocks if 0.0 <= now - at < WAVE_TRAVEL + 0.12]
    opening = st.base is ORRERY and 0.0 < flock.open_k < 1.0 and not flock.closing  # It spirals in with no ripple.
    if st.rings or not (live or opening):
        return
    ly, spread, rad = flock.loop_y, getattr(flock, "trace_spread", 1.0), st.grain_rad
    key = (spread, flock.orbit_fit, ly)
    if flock._ring is None or flock._ring[0] != key:
        ring = []
        for i in range(WAVE_GRAINS):
            th = TAU * i / WAVE_GRAINS
            ox, oy, z = st.at(th, spread, flock.orbit_fit)
            nx, ny, _ = st.at(th + 0.02, spread, flock.orbit_fit)
            ring.append((ox, oy - ly, z, nx - ox, ny - oy))
        flock._ring = (key, ring)
    if opening:  # The view opens (or closes) on a ripple: the orbit's line runs out of the loop to its place.
        k = flock.open_k
        s = 1.0 if flock.orbit_fit else 0.25 + 0.75 * ease_out(min(1.0, k / 0.55))
        # It fades in as it leaves the loop and rests on the orbit as the line fades in, gone as the view opens.
        light = WAVE_LIGHT * LOOP_REST * 0.8 * smooth(k / 0.2) * (1.0 - smooth((k - 0.5) / 0.5))
        for i, (ox, oy, z, dx, dy) in enumerate(flock._ring[1]):
            q = (5.0 + 10.0 * s) / (math.hypot(dx, dy) or 1.0)
            v = light * (0.55 + 0.225 * (1.0 + z)) * (1.0 - 0.4 * (i % 2))
            out.extend((s * ox, ly + s * oy, v, 0.45 * z, dx * q, dy * q, rad, 0.6, 1.0, 2.0, 1.0))
    for at in live:
        age = now - at
        u = min(1.0, age / WAVE_TRAVEL)
        s = WAVE_FROM + (1.0 - WAVE_FROM) * (1.0 - (1.0 - u) ** 1.6)
        light = WAVE_LIGHT * LOOP_REST * (1.0 - 0.4 * u) * smooth(age / 0.06) * (
            1.0 - smooth((age - WAVE_TRAVEL + 0.04) / 0.16))
        for i, (ox, oy, z, dx, dy) in enumerate(flock._ring[1]):
            band = i % 2  # The front, then a fainter band just behind it: a wave with a little depth.
            k = 1.0 if flock.orbit_fit else s * (1.0 - 0.02 * band)
            q = (5.0 + 10.0 * s) / (math.hypot(dx, dy) or 1.0)  # Each grain streaks along the line, so it reads whole.
            v = light * (0.55 + 0.225 * (1.0 + z)) * (1.0 - 0.4 * band)
            out.extend((k * ox, ly + k * oy, v, 0.45 * z, dx * q, dy * q, rad, 0.6, 1.0, 2.0, 1.0))


def pulse_rows(flock, pulses, now, seconds=None, start=POOL):
    """The pulses in flight as dust rows: each one a comet of BEAM_GRAINS grains from a planet's limb to the loop's
    nearest point on a gentle curve, its head at BEAM_HEAD and its tail the head's recent past, fading and shedding a
    little sideways. It eases out of the limb and the loop takes it in where it lands: nothing passes the hit point
    and nothing is left behind. pulses: the overlay's (tid, way, at) list; one not yet seen is taken in as Familiars.beam (a
    send, way "out", draws nothing new). seconds is not used. The rows go after flock.rows' rows, which end at slot
    start; the sparkle slots among them are evened out too."""
    for p in pulses:
        if p not in flock._pulses:
            flock._pulses.add(p)
            flock.beam(p[0], p[1], p[2])
    if len(flock._pulses) > 256:
        flock._pulses = set(pulses)
    out = []
    rad = flock.stage.grain_rad
    for tid, at, a, flight in flock.beams:
        b = flock.bodies.get(tid)
        t = now - at
        if b is None or b.last is None or t < 0.0 or t > flight + BEAM_GRAINS * BEAM_LAG + 0.1:
            continue
        x, y, _, size, _ = b.last
        lx, ly = flock.loop_at(a)
        d = math.hypot(lx - x, ly - y) or 1.0
        ux, uy = (lx - x) / d, (ly - y) / d
        bow = BEAM_BOW * (d - size) * (1.0 if x * uy - y * ux > 0.0 else -1.0)  # It bows with the orbit's turn.
        x0, y0 = x + ux * size, y + uy * size  # It leaves the limb.
        _comet(out, x0, y0, (x0 + lx) / 2.0 - uy * bow, (y0 + ly) / 2.0 + ux * bow, lx, ly, t, flight, rad,
               BEAM_HEAD, flock.hue(b.family))
    for tid, at in flock.throws:  # Rook's sends to planets in flight: thrown from the loop into the planet.
        b = flock.bodies.get(tid)
        t = now - at
        if b is None or b.last is None or t < 0.0 or t > THROW_TIME + THROW_TAIL + 0.1:
            continue
        x, y, _, size, _ = b.last
        side = 1.0 if x >= 0.0 else -1.0
        sx, sy = side * THROW_PORT * flock.stage.loop_scale, flock.loop_y  # It leaves the ball's edge on the planet's side, heading outward,
        dx, dy = x - sx, y - sy
        d = math.hypot(dx, dy) or 1.0
        mx, my = sx + side * max(THROW_SWING, 0.5 * d) + 0.25 * dx, sy + 0.25 * dy  # and swings round into the planet.
        ex, ey = x - (x - mx) / (math.hypot(x - mx, y - my) or 1.0) * size, y - (y - my) / (
            math.hypot(x - mx, y - my) or 1.0) * size  # Its limb, where the curve comes in.
        _throw_rows(out, sx, sy, mx, my, ex, ey, t, rad)
    wave_rows(flock, now, out)
    for i in range(2, len(out), 11):
        gid = flock.gid0 + start + i // 11
        if ((gid * 2654435761) & 0xFFFFFFFF) % 100 < 12:
            out[i] *= SPARK_EVEN
    return out
