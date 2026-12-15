"""Peek geometry in logical pixels. Areas use {x, y, w, h}. Offsets start at the parked loop.

Keep phone/peek.js and peek_vectors.json in sync. Renderers apply seat() before drawing
or hit testing. Labels stay upright inside the lane and use 48 unscaled pixels
for the gap, name and hover detail.
"""
import math

MARGIN = 12
EDGE = 346
MIN_SCALE = 0.8
# At r <= 21.80 the system reaches 2.67r sideways and 1.92r vertically.
# The opening wave reaches 3r, beyond the 2.4r birth burst.
WAVE = 66
LABEL = 48


# Spatial drag-to-switch constants (keep EDGE = 346 untouched for orbit geometry).
DOCK = 128
ARM = 64
RELEASE = 88
REVEAL = 320
TETHER_K = 48
EDGE_ENTER = 96
EDGE_EXIT = 128
SEAM_TOL = 2
DWELL = 0.18
SEAM_DELAY = 0.02
DETACH = 72


def _clamp(value, low, high):
    return min(max(value, low), high)


def _smoothstep(lo, hi, value):
    if hi <= lo:
        return 1.0 if value >= hi else 0.0
    t = _clamp((value - lo) / (hi - lo), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def rooms(cx, cy, area):
    x, y = cx - area["x"], cy - area["y"]
    return dict(L=x - MARGIN, R=area["w"] - x - MARGIN, U=y - MARGIN, D=area["h"] - y - MARGIN)


def park_clamp(cx, cy, area):
    def axis(c, start, length, radius):
        pad = min(length / 2, MARGIN + radius)
        return start + _clamp(c - start, pad, length - pad)
    return axis(cx, area["x"], area["w"], 88), axis(cy, area["y"], area["h"], 32)


def form_dy(rooms):
    return max(0, 88 - rooms["U"]) - max(0, 110 - rooms["D"])


def stack_side(cx, cy, fy, area):
    r = rooms(cx, cy + fy, area)
    return "below" if r["D"] >= 240 or (r["U"] < 218 and r["D"] >= r["U"]) else "above"


def stop_side(rooms):
    return "left" if rooms["R"] < 161 else "right"


# The window opens toward the clear sides: the whole ring, half of it, or a quadrant.
# A blocked side must clear by HOLD more before it opens again, so a drag along the
# threshold does not flicker. Window ends sit on a grid of STEP radians.
SIDES = dict(L=-math.pi / 2, R=math.pi / 2, U=math.pi, D=0.0)
SPANS = (math.pi, math.pi / 2, math.pi / 4, math.pi / 2, math.pi / 2)
STEP = math.tau / 128
NEAR, HOLD = 16, 40


def reach(th, s, fy):
    """Loop-relative box of a planet seated at angle th, with its system, wave and name rows."""
    r = 21.8 * s
    x, y = seat(math.sin(th), math.cos(th), dict(scale=s, fy=fy))
    return x - 3 * r, y - 3 * r, x + 3 * r, y + 1.92 * r + LABEL


_BOXES = {}  # Keyed by scale and form offset. Parks use few of each.


def ring(s, fy):
    """The seat boxes round the whole ring, and how far they reach on each side."""
    if (s, fy) not in _BOXES:
        if len(_BOXES) > 1024:
            _BOXES.clear()
        boxes = [reach(k * STEP, s, fy) for k in range(128)]
        _BOXES[s, fy] = boxes, dict(L=-min(b[0] for b in boxes), U=-min(b[1] for b in boxes),
                                R=max(b[2] for b in boxes), D=max(b[3] for b in boxes))
    return _BOXES[s, fy]


def orbit_fit(cx, cy, fy, area, prev=None):
    # Rook is the sun: the ring is one round ellipse centred on the loop, tall enough to clear the loop and the form.
    r = rooms(cx, cy, area)
    held = set(prev["blocked"]) if prev and prev.get("open") else set()
    for s in (1, 0.95, 0.9, 0.85, MIN_SCALE):
        boxes, need = ring(s, fy)
        ok = [-b[0] <= r["L"] and -b[1] <= r["U"] and b[2] <= r["R"] and b[3] <= r["D"] for b in boxes]
        blocked = [k for k in "LRUD" if r[k] - need[k] < (HOLD if k in held else NEAR)]
        clear = [k for k in "LRUD" if k not in blocked]
        x = round(sum(math.sin(SIDES[k]) for k in clear))
        y = round(sum(math.cos(SIDES[k]) for k in clear))
        if not x and not y:  # Only the left and right are clear: open toward the wider one. Else face down or up.
            x, y = ((1 if r["R"] >= r["L"] else -1), 0) if clear == ["L", "R"] else (0, 1 if r["D"] >= r["U"] else -1)
        half = SPANS[len(blocked)] if len(blocked) != 2 or x * y else math.pi / 2
        k0, n = round(math.atan2(x, y) / STEP) if blocked else 0, round(half / STEP)
        # Keep the longest run of seats that fit. A short side such as the bottom edge trims one end.
        lo = best = None
        for k in range(k0 - n, k0 + n + 1):
            lo = (k if lo is None else lo) if ok[k % 128] else None
            if lo is not None and (best is None or k - lo > best[1] - best[0]):
                best = lo, k
        if best and best[1] - best[0] >= 8:
            regime = "full" if n == 64 else "half" if half == math.pi / 2 else "quadrant"
            return dict(open=True, regime=regime, scale=s, fy=fy, arc=(best[0] + best[1]) / 2 * STEP,
                        span=(best[1] - best[0]) * STEP, left=-min(EDGE * s, max(0, r["L"])),
                        right=min(EDGE * s, max(0, r["R"])), blocked=blocked)
    return dict(open=False, regime="closed", scale=MIN_SCALE, fy=fy, arc=0.0, span=math.tau,
                left=-EDGE * MIN_SCALE, right=EDGE * MIN_SCALE, blocked=[])


def ring_ry(s, fy):
    """Half height of the Peek ring in px. Where a planet's reach leaves the loop's 78 px side, 8 px
    to spare, the ellipse stands clear of the loop's 40 px top and of the form at fy by 8 px too."""
    side = (78 + WAVE * s + 8) / (250 * s)
    return (40 + WAVE * s + abs(fy) + 8) / math.sqrt(1 - side * side)


def seat(sine, depth, fit):
    """The planet, waves and trails share these radii at every roster size."""
    return 250 * fit["scale"] * sine, ring_ry(fit["scale"], fit["fy"]) * depth


def place_box(cx, cy, fy, area, width, height, gap=None, side=None):
    side = side or stack_side(cx, cy, fy, area)
    below = side == "below"
    if gap is None:
        gap = 118 if below else 96
    mid = cy + fy
    cap = rooms(cx, mid, area)["D" if below else "U"] - gap
    centered = cap < min(height, 240)
    w = min(width, max(0, area["w"] - 2 * MARGIN))
    h = min(height, max(0, area["h"] - 2 * MARGIN if centered else cap))
    left = area["x"] + min(MARGIN, area["w"] / 2)
    x = _clamp(cx - w / 2, left, left + max(0, area["w"] - 2 * MARGIN - w))
    if centered:
        x, y = area["x"] + (area["w"] - w) / 2, area["y"] + (area["h"] - h) / 2
    else:
        y = mid + gap if below else mid - gap - h
    return dict(x=x, y=y, width=w, height=h, side=side, centered=centered)


def surface_box(layout):
    cx, cy, fy, fit = (layout[k] for k in ("cx", "cy", "fy", "orbit"))
    # The form encloses Genesis (+/-66 by +/-46). Include the resting loop separately.
    left, right = -88, 88
    top, bottom = min(-32, fy - 88), max(32, fy + 110)
    if fit["open"]:
        # Keep the whole ring's envelope, clipped below, so planets gliding between windows stay drawn.
        need = ring(fit["scale"], fy)[1]
        left, right = -EDGE * fit["scale"], EDGE * fit["scale"]
        top, bottom = min(top, -need["U"]), max(bottom, need["D"])
    a = layout["area"]
    mx, my = min(MARGIN, a["w"] / 2), min(MARGIN, a["h"] / 2)
    x, y = max(a["x"] + mx, math.floor(cx + left)), max(a["y"] + my, math.floor(cy + top))
    w = min(a["x"] + a["w"] - mx, math.ceil(cx + right)) - x
    h = min(a["y"] + a["h"] - my, math.ceil(cy + bottom)) - y
    return dict(x=x, y=y, width=w, height=h, origin_x=cx - x, origin_y=cy - y)


def to_spot(cx, cy, area):
    return (_clamp((cx - area["x"]) / area["w"], 0, 1), _clamp((cy - area["y"]) / area["h"], 0, 1))


def from_spot(rx, ry, area):
    return park_clamp(area["x"] + rx * area["w"], area["y"] + ry * area["h"], area)


def layout(cx, cy, area, prev=None):
    cx, cy = park_clamp(cx, cy, area)
    r = rooms(cx, cy, area)
    fy = form_dy(r)
    side = stack_side(cx, cy, fy, area)
    args = cx, cy, fy, area
    result = dict(area=area, cx=cx, cy=cy, rooms=r, fy=fy, stack_side=side, stop_side=stop_side(r),
                  spot=to_spot(cx, cy, area), orbit=orbit_fit(*args, prev),
                  caption=place_box(*args, 600, 112), guide=place_box(*args, 528, 80),
                  quick=place_box(*args, 520, 48), quick_rest=place_box(cx, cy, 0, area, 520, 48, 48, side),
                  answer=place_box(*args, min(900, max(0, area["w"] - 32)), area["h"] * 0.7, 134),
                  permission=place_box(*args, 440, 440, 134))
    result["surface"] = surface_box(result)
    return result


def tether_pos(origin_anchor, pointer, press, k=TETHER_K):
    """Elastic bubblegum tether from origin_anchor using pointer travel from original press."""
    dx, dy = pointer["x"] - press["x"], pointer["y"] - press["y"]
    d = max(abs(dx), abs(dy))
    gain = 1.0 / (1.0 + d / k)
    return dict(x=origin_anchor["x"] + dx * gain, y=origin_anchor["y"] + dy * gain, d=d, broken=d > RELEASE)


def detached(dx, dy):
    """True once Panel header drag travel reaches Euclidean DETACH radius."""
    return math.hypot(dx, dy) >= DETACH


def dock_rect(home, area):
    """Intersection of the home-centered DOCK x DOCK square with work area."""
    x0 = max(area["x"], home["x"] - DOCK / 2)
    y0 = max(area["y"], home["y"] - DOCK / 2)
    x1 = min(area["x"] + area["w"], home["x"] + DOCK / 2)
    y1 = min(area["y"] + area["h"], home["y"] + DOCK / 2)
    return dict(x=x0, y=y0, w=max(0.0, x1 - x0), h=max(0.0, y1 - y0))


def seams(frames, i, y):
    """Whether monitor i has an adjacent monitor touching its left or right full-frame edge at logical y."""
    cur = frames[i]
    left = any(j != i and abs((f["x"] + f["w"]) - cur["x"]) <= SEAM_TOL and f["y"] <= y < f["y"] + f["h"]
               for j, f in enumerate(frames))
    right = any(j != i and abs(f["x"] - (cur["x"] + cur["w"])) <= SEAM_TOL and f["y"] <= y < f["y"] + f["h"]
                for j, f in enumerate(frames))
    return dict(left=left, right=right)


def snap(pointer, anchor, screen, prev=None, dwell=0.0, strict=False, suppress_edge=None):
    """Evaluate spatial snap target with priority dock > armed edge > free Peek."""
    home = screen.get("home")
    if home is not None:
        dock_d = max(abs(anchor["x"] - home["x"]), abs(anchor["y"] - home["y"]))
        dock_armed = (dock_d <= RELEASE) if prev == "dock" else (dock_d <= ARM)
        dock_glow = 1.0 - _smoothstep(ARM, REVEAL, dock_d)
        mag_w = 1.0 - _smoothstep(0.0, RELEASE, dock_d)
        mag_x = anchor["x"] + (home["x"] - anchor["x"]) * (0.35 * mag_w)
        mag_y = anchor["y"] + (home["y"] - anchor["y"]) * (0.35 * mag_w)
    else:
        dock_armed, dock_glow = False, 0.0
        mag_x, mag_y = anchor["x"], anchor["y"]

    area = screen["area"]
    d_left = pointer["x"] - area["x"]
    d_right = (area["x"] + area["w"]) - pointer["x"]
    suppress_cleared = (suppress_edge is None
                        or (suppress_edge == "left" and d_left > EDGE_EXIT)
                        or (suppress_edge == "right" and d_right > EDGE_EXIT))

    edge_candidate, retained = None, False
    if prev in ("left", "right") and (suppress_cleared or prev != suppress_edge):
        if (d_left <= EDGE_EXIT) if prev == "left" else (d_right <= EDGE_EXIT):
            edge_candidate, retained = prev, True
    if edge_candidate is None:
        left_ok = d_left <= EDGE_ENTER and not (suppress_edge == "left" and not suppress_cleared)
        right_ok = d_right <= EDGE_ENTER and not (suppress_edge == "right" and not suppress_cleared)
        if left_ok and right_ok:
            edge_candidate = "left" if d_left <= d_right else "right"
        elif left_ok:
            edge_candidate = "left"
        elif right_ok:
            edge_candidate = "right"

    is_seam = bool((screen.get("seams") or {}).get(edge_candidate)) if edge_candidate else False
    needs_dwell = strict or is_seam
    if edge_candidate is None:
        edge_armed, edge_glow = False, 0.0
    elif retained or not needs_dwell:
        edge_armed, edge_glow = True, 1.0
    else:
        edge_armed = dwell >= DWELL
        edge_glow = 0.0 if dwell < SEAM_DELAY else _clamp((dwell - SEAM_DELAY) / (DWELL - SEAM_DELAY), 0.0, 1.0)

    if dock_armed:
        zone, edge_candidate, edge_glow = "dock", None, 0.0
        shown = dict(x=mag_x, y=mag_y)
    elif edge_armed:
        zone, dock_glow = edge_candidate, 0.0
        shown = dict(x=anchor["x"], y=anchor["y"])
    else:
        zone = None
        if edge_glow > 0.0:
            dock_glow = 0.0
            shown = dict(x=anchor["x"], y=anchor["y"])
        else:
            shown = dict(x=mag_x, y=mag_y) if dock_glow > 0.0 else dict(x=anchor["x"], y=anchor["y"])

    return dict(zone=zone, candidate=edge_candidate, seam=is_seam, dock_glow=dock_glow, edge_glow=edge_glow,
                shown=shown, suppress_cleared=suppress_cleared)


def _check():
    import desk
    desk.refuse_real_state()
    import json
    from pathlib import Path

    vectors = json.loads(Path(__file__).with_name("peek_vectors.json").read_text())
    eps = 1e-6
    seen = set()

    def inside(box, left, top, right, bottom):
        assert box["x"] <= left + eps and right <= box["x"] + box["width"] + eps, (box, left, right)
        assert box["y"] <= top + eps and bottom <= box["y"] + box["height"] + eps, (box, top, bottom)

    def verify(p, steps=4):
        a, f, b = p["area"], p["orbit"], p["surface"]
        cx, cy, fy = p["cx"], p["cy"], p["fy"]
        seen.add(f["regime"])
        bounds = dict(x=a["x"] + MARGIN, y=a["y"] + MARGIN, width=a["w"] - 24, height=a["h"] - 24)
        assert b["width"] <= 1248 and b["height"] <= 648
        assert (b["x"] + b["origin_x"], b["y"] + b["origin_y"]) == (cx, cy)
        for name in ("caption", "guide", "quick", "quick_rest", "answer", "permission", "surface"):
            box = p[name]
            inside(bounds, box["x"], box["y"], box["x"] + box["width"], box["y"] + box["height"])
        for box in (bounds, b):
            inside(box, cx - 70, cy - 32, cx + 70, cy + 32)
            inside(box, cx - 88, cy + fy - 88, cx + 88, cy + fy + 110)
        assert all(abs(x - y) < eps for x, y in zip((cx, cy), from_spot(*p["spot"], a)))
        if not f["open"]:
            assert min(a["w"], a["h"]) < 330, p
            return
        s, half = f["scale"], f["span"] / 2
        assert MIN_SCALE <= s <= 1 and STEP * 4 <= half <= math.pi + eps, p
        assert (f["regime"] == "full") == (not f["blocked"]) == (half == math.pi), p
        inside(bounds, cx + f["left"], cy, cx + f["right"], cy)
        # Sweep the window, ends included, with the worst radius at each seat. Nothing crosses
        # the monitor edge or the loop, and the ring stays centred on the loop.
        r = 21.8 * s
        for i in range(-steps, steps + 1):
            th = f["arc"] + half * i / steps
            depth = math.cos(th)
            x, y = seat(math.sin(th), depth, f)
            assert abs(x) >= 78 + 3 * r - eps or min(abs(y), abs(y - fy)) >= 40 + 3 * r - eps, (p, x, y)
            for box in (bounds, b):
                inside(box, cx + x - 3 * r, cy + y - 3 * r, cx + x + 3 * r, cy + y + 1.92 * r + LABEL)
        # Each coordinate is monotone between quarter turns. Check all extrema, including the two ends.
        lo, hi = f["arc"] - half, f["arc"] + half
        for k in range(math.ceil(lo / STEP), math.floor(hi / STEP) + 1, 1):
            if k % 32 == 0:
                x0, y0, x1, y1 = reach(k * STEP, s, fy)
                inside(b, cx + x0, cy + y0, cx + x1, cy + y1)

    for v in vectors:
        p = layout(*v["point"], v["area"])
        assert json.loads(json.dumps(p)) == v["expected"], v["point"]
        verify(p, 360)
        f = p["orbit"]
        for sample in v["seats"] if f["open"] else ():
            assert list(seat(*sample["args"], f)) == sample["xy"]
    count = 0
    for w, h in sorted({(v["area"]["w"], v["area"]["h"]) for v in vectors}):
        a = dict(x=0, y=0, w=w, h=h)
        for x in range(int(w) + 1):
            for y in (0, h / 2, h):
                verify(layout(x, y, a))
                count += 1
        for y in range(int(h) + 1):
            for x in (0, w / 2, w):
                verify(layout(x, y, a))
                count += 1
    assert seen == {"full", "half", "quadrant", "closed"}
    # The Peek ring is one round ellipse: each step along it turns the same way, and no stretch runs flat.
    n = 720
    for s, fy in ((1, 0), (MIN_SCALE, 0), (MIN_SCALE, 56), (1, -78)):
        pts = [seat(math.sin(t), math.cos(t), dict(scale=s, fy=fy))
               for t in (math.tau * k / n for k in range(n))]
        turns = []
        for k in range(n):
            (ax, ay), (bx, by), (qx, qy) = pts[k - 2], pts[k - 1], pts[k]
            u, v, w, z = bx - ax, by - ay, qx - bx, qy - by
            turns.append(math.atan2(u * z - v * w, u * w + v * z))
        assert min(turns) > 0.2 * math.tau / n or max(turns) < -0.2 * math.tau / n, (s, fy, min(turns), max(turns))
    # A drag re-fits live. Across a threshold the window holds until the side clears by HOLD, so it cannot flicker.
    area, prev, flips = dict(x=0, y=0, w=1920, h=1080), None, []
    for x in [*range(960, 1909), *range(1908, 959, -1)]:
        f = layout(x, 540, area, prev)["orbit"]
        if prev and f["regime"] != prev["regime"]:
            flips.append(x)
        prev = f
    assert len(flips) == 2 and flips[0] - flips[1] >= 20, flips
    # Compact boxes stay docked beside Rook whenever their own height fits on the chosen side.
    docked = layout(640, 440, dict(x=0, y=0, w=1280, h=800))
    assert all(not docked[k]["centered"] for k in ("caption", "guide", "quick", "quick_rest")), docked
    snap_path = Path(__file__).with_name("snap_vectors.json")
    snap_vectors = json.loads(snap_path.read_text())
    assert len(snap_vectors) >= 40, len(snap_vectors)

    def compare(actual, expected, where):
        if isinstance(expected, (int, float)) and not isinstance(expected, bool):
            assert isinstance(actual, (int, float)) and not isinstance(actual, bool) and abs(actual - expected) <= eps, (
                where, actual, expected)
        elif isinstance(expected, dict):
            assert set(actual) == set(expected), (where, actual, expected)
            for k in expected:
                compare(actual[k], expected[k], f"{where}.{k}")
        else:
            assert actual == expected, (where, actual, expected)

    for idx, sv in enumerate(snap_vectors):
        kind = sv["kind"]
        if kind == "tether":
            got = tether_pos(sv["origin"], sv["pointer"], sv["press"], sv.get("k", TETHER_K))
        elif kind == "detached":
            got = detached(sv["dx"], sv["dy"])
        elif kind == "dock_rect":
            got = dock_rect(sv["home"], sv["area"])
        elif kind == "seams":
            got = seams(sv["frames"], sv["i"], sv["y"])
        elif kind == "snap":
            got = snap(sv["pointer"], sv["anchor"], sv["screen"], sv.get("prev"), sv.get("dwell", 0.0),
                       sv.get("strict", False), sv.get("suppress_edge"))
        else:
            raise AssertionError(f"Unknown snap vector kind: {kind}")
        compare(got, sv["expected"], f"snap[{idx}]:{sv.get('label', kind)}")

    import shutil
    import subprocess
    node = shutil.which("node")
    assert node, "node is required for peek.py / phone/peek.js parity check (no silent skip)"
    done = subprocess.run([node, str(Path(__file__).resolve().parent.parent / "phone/peek.js"),
                           "--check", str(Path(__file__).with_name("peek_vectors.json")), str(snap_path)],
                          capture_output=True, text=True, timeout=15)
    assert done.returncode == 0, done.stderr or done.stdout
    print(f"Peek: {len(vectors)} layout vectors, {len(snap_vectors)} snap vectors, {count} boundary positions, Node parity ok.")


if __name__ == "__main__":
    import sys
    if sys.argv[1:] == ["--check"]:
        _check()
