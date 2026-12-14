"""Peek geometry in logical pixels. Areas use {x, y, w, h}. Offsets start at the parked loop.

Keep phone/peek.js and peek_vectors.json in sync. Renderers apply seat() before drawing
or hit testing. Labels stay upright inside the scaled lane and use 48 unscaled pixels
for the gap, name and hover detail. A flipped crescent puts both rows above the seat.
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
EDGE_ENTER = 32
EDGE_EXIT = 48
SEAM_TOL = 2
DWELL = 0.35
SEAM_DELAY = 0.07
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


def orbit_fit(cx, cy, fy, area):
    # The loop anchors both orbits. Only the working form and stack follow fy.
    r = rooms(cx, cy, area)
    near, up, down = min(r["L"], r["R"]), r["U"], r["D"]
    t = _clamp(min((near - 88) / 168, (up - 32) / 140, (down - 32) / 164), 0, 1)
    target = MIN_SCALE + (1 - MIN_SCALE) * t * t * (3 - 2 * t)
    limit = min(target, (area["w"] - 2 * MARGIN) / (2 * EDGE))
    # A round lane leaves 16 px for the bend between the loop and the nearest turn.
    # 346s - near <= 250s - 66s - 78 - 16. The bend reaches +/- (40 + 66s).
    round_scale = min(limit, (near - 94) / 162, (up - 40) / 132, (down - 40 - LABEL) / 108)
    # Raw round seats span -51..100. Include the wave above and the system and rows below.
    hung_scale = min(limit, (max(up, down) - 40 - LABEL) / (117 + 142))
    if max(round_scale, hung_scale) < MIN_SCALE - 1e-9:
        return dict(open=False, regime="closed", ox=0, oy=0, scale=MIN_SCALE,
                    crescent_ox=0, crescent_oy=0, crescent_flip=False, crescent_scale=MIN_SCALE)

    def tuck(s):
        return max(0, EDGE * s - r["L"]) - max(0, EDGE * s - r["R"])

    s = max(MIN_SCALE, round_scale, hung_scale)
    if round_scale >= hung_scale:
        ox, oy = tuck(s), 0
        regime = "shift" if ox else "center"
    else:
        ox = tuck(s)
        if down + 1e-9 >= 40 + 259 * s + LABEL or down >= up:
            regime, oy = "below", 40 + 117 * s
        else:
            regime, oy = "above", -(40 + 142 * s + LABEL)

    # Crescent seats span 20..91. The lowest seat clears the loop even at either tip.
    cs = s if not oy else max(MIN_SCALE, limit)
    drop = 40 + (WAVE - 20) * cs if oy else 0
    reach = drop + 133 * cs + LABEL if oy else 40 + 108 * cs + LABEL
    flip = bool(oy) and down + 1e-9 < reach and down < up
    return dict(open=True, regime=regime, ox=ox, oy=oy, scale=s,
                crescent_ox=tuck(cs), crescent_oy=-drop if flip else drop, crescent_flip=flip, crescent_scale=cs)


def seat(x, y, depth, radius, fit, crescent=False):
    """Transform a nominal orbit.rs seat into loop-relative coordinates, before scaling its radius.

    The original rear lane crosses the loop. Bend both lanes past the entire exclusion
    rectangle, then ease back to the engine path over the last 16 px before the turn.
    """
    prefix = "crescent_" if crescent else ""
    s = fit[prefix + "scale"]
    edge = EDGE - 3 * radius
    x = fit[prefix + "ox"] + s * _clamp(x, -edge, edge)
    y = fit[prefix + "oy"] + s * y * (-1 if crescent and fit["crescent_flip"] else 1)
    if not fit[prefix + "oy"]:
        sign = (-1 if fit["crescent_flip"] else 1) if crescent else (1 if depth >= 0 else -1)
        t = _clamp((94 + WAVE * s - abs(x)) / 16, 0, 1)
        y += sign * max(0, 40 + WAVE * s - sign * y) * t * t * (3 - 2 * t)
    return x, y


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
        s, cs = fit["scale"], fit["crescent_scale"]
        ox, oy, dx, dy = (fit[k] for k in ("ox", "oy", "crescent_ox", "crescent_oy"))
        left = min(left, ox - EDGE * s, dx - EDGE * cs)
        right = max(right, ox + EDGE * s, dx + EDGE * cs)
        top = min(top, oy - 117 * s if oy else -40 - 132 * s)
        bottom = max(bottom, (oy + 142 * s if oy else 40 + 108 * s) + LABEL)
        reach = abs(dy) + 133 * cs + LABEL if dy else 40 + 108 * cs + LABEL
        if fit["crescent_flip"]:
            top = min(top, -reach)
        else:
            bottom = max(bottom, reach)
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


def layout(cx, cy, area):
    cx, cy = park_clamp(cx, cy, area)
    r = rooms(cx, cy, area)
    fy = form_dy(r)
    side = stack_side(cx, cy, fy, area)
    args = cx, cy, fy, area
    result = dict(area=area, cx=cx, cy=cy, rooms=r, fy=fy, stack_side=side, stop_side=stop_side(r),
                  spot=to_spot(cx, cy, area), orbit=orbit_fit(*args),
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

    def verify(p):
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
            r = p["rooms"]
            assert (a["w"] - 24 < 692 * MIN_SCALE or
                    (max(r["U"], r["D"]) < 88 + 259 * MIN_SCALE and
                     (min(r["L"], r["R"]) < 94 + 162 * MIN_SCALE or
                      r["U"] < 40 + 132 * MIN_SCALE or r["D"] < 88 + 108 * MIN_SCALE))), p
            return
        # Interval bounds cover every angle, including the tips between sampled seats.
        # Outside +/- (78 + 66s) no wave can touch the loop. Inside, seat() bends
        # both lanes to +/- (40 + 66s), or the entire hung envelope clears it.
        for crescent in (False, True):
            prefix = "crescent_" if crescent else ""
            s, ox, oy = (f[prefix + k] for k in ("scale", "ox", "oy"))
            assert MIN_SCALE <= s <= 1, p
            if oy:
                if crescent:
                    lo, hi = abs(oy) - 46 * s, abs(oy) + 133 * s + 48
                    if f["crescent_flip"]:
                        lo, hi = -hi, -lo
                else:
                    lo, hi = oy - 117 * s, oy + 142 * s + 48
                assert lo >= 40 - eps or hi <= -40 + eps
            else:
                assert 250 * s - abs(ox) >= 94 + 66 * s - eps
                lo, hi = -40 - 132 * s, 40 + 108 * s + 48
            for box in (bounds, b):
                inside(box, cx + ox - 346 * s, cy + lo, cx + ox + 346 * s, cy + hi)

    for v in vectors:
        p = layout(*v["point"], v["area"])
        assert json.loads(json.dumps(p)) == v["expected"], v["point"]
        verify(p)
        f = p["orbit"]
        if not f["open"]:
            continue
        for sample in v["seats"]:
            assert list(seat(*sample["args"], f, sample["crescent"])) == sample["xy"]
        # Sweep both complete arcs with the worst possible radius at each seat.
        for crescent in (False, True):
            s = f["crescent_scale" if crescent else "scale"]
            r = 21.8 * s
            for i in range(-360, 361):
                angle = i * (1.5 if crescent else math.pi) / 360
                for spread in (1, 1.16):
                    rx, ry, y0 = (272, 62, 20) if crescent else (250, 66, 24)
                    depth = math.cos(angle)
                    x, y = seat(rx * spread * math.sin(angle), y0 + ry * (0.6 + 0.4 * spread ** 2) * depth,
                                depth, 21.8, f, crescent)
                    assert abs(x) >= 78 + 3 * r - eps or abs(y) >= 40 + 3 * r - eps, (p, x, y)
                    x, y = x + p["cx"], y + p["cy"]
                    rows = 1.92 * r + 8 + 22 + 18
                    lo, hi = (-rows, 3 * r) if crescent and f["crescent_flip"] else (-3 * r, rows)
                    inside(p["surface"], x - 3 * r, y + lo, x + 3 * r, y + hi)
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
    assert seen == {"center", "shift", "below", "above", "closed"}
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
