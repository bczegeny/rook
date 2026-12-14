// Logical work-area pixels. Keep in sync with desktop/peek.py and its golden vectors.
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.RookPeek = factory();
})(typeof window === "object" ? window : globalThis, function () {
  "use strict";
  const { min, max, abs, floor, ceil } = Math;
  const MARGIN = 12, EDGE = 346, MIN_SCALE = 0.8, WAVE = 66, LABEL = 48;
  const clamp = (v, lo, hi) => min(max(v, lo), hi);

  function rooms(cx, cy, area) {
    const x = cx - area.x, y = cy - area.y;
    return { L: x - MARGIN, R: area.w - x - MARGIN, U: y - MARGIN, D: area.h - y - MARGIN };
  }

  function park_clamp(cx, cy, area) {
    function axis(c, start, length, radius) {
      const pad = min(length / 2, MARGIN + radius);
      return start + clamp(c - start, pad, length - pad);
    }
    return [axis(cx, area.x, area.w, 88), axis(cy, area.y, area.h, 32)];
  }

  function form_dy(r) {
    return max(0, 88 - r.U) - max(0, 110 - r.D);
  }

  function stack_side(cx, cy, fy, area) {
    const r = rooms(cx, cy + fy, area);
    return r.D >= 240 || (r.U < 218 && r.D >= r.U) ? "below" : "above";
  }

  function stop_side(r) {
    return r.R < 161 ? "left" : "right";
  }

  function orbit_fit(cx, cy, fy, area) {
    const { L, R, U, D } = rooms(cx, cy, area), near = min(L, R);
    const t = clamp(min((near - 88) / 168, (U - 32) / 140, (D - 32) / 164), 0, 1);
    const target = MIN_SCALE + (1 - MIN_SCALE) * t * t * (3 - 2 * t);
    const limit = min(target, (area.w - 2 * MARGIN) / (2 * EDGE));
    const round = min(limit, (near - 94) / 162, (U - 40) / 132, (D - 40 - LABEL) / 108);
    const hung = min(limit, (max(U, D) - 40 - LABEL) / 259);
    if (max(round, hung) < MIN_SCALE - 1e-9) {
      return { open: false, regime: "closed", ox: 0, oy: 0, scale: MIN_SCALE,
        crescent_ox: 0, crescent_oy: 0, crescent_flip: false, crescent_scale: MIN_SCALE };
    }
    const tuck = s => max(0, EDGE * s - L) - max(0, EDGE * s - R);
    const scale = max(MIN_SCALE, round, hung), ox = tuck(scale);
    let regime, oy;
    if (round >= hung) {
      regime = ox ? "shift" : "center";
      oy = 0;
    } else if (D + 1e-9 >= 40 + 259 * scale + LABEL || D >= U) {
      regime = "below";
      oy = 40 + 117 * scale;
    } else {
      regime = "above";
      oy = -(40 + 142 * scale + LABEL);
    }
    const cs = oy ? max(MIN_SCALE, limit) : scale;
    const drop = oy ? 40 + (WAVE - 20) * cs : 0;
    const reach = (oy ? drop + 133 * cs : 40 + 108 * cs) + LABEL;
    const flip = Boolean(oy) && D + 1e-9 < reach && D < U;
    return { open: true, regime, ox, oy, scale, crescent_ox: tuck(cs),
      crescent_oy: flip ? -drop : drop, crescent_flip: flip, crescent_scale: cs };
  }

  // Transform a nominal orbit.rs seat before rendering or hit testing.
  function seat(x, y, depth, radius, fit, crescent = false) {
    const prefix = crescent ? "crescent_" : "";
    const s = fit[prefix + "scale"], edge = EDGE - 3 * radius;
    x = fit[prefix + "ox"] + s * clamp(x, -edge, edge);
    y = fit[prefix + "oy"] + s * y * (crescent && fit.crescent_flip ? -1 : 1);
    if (!fit[prefix + "oy"]) {
      const sign = crescent ? (fit.crescent_flip ? -1 : 1) : (depth >= 0 ? 1 : -1);
      const t = clamp((94 + WAVE * s - abs(x)) / 16, 0, 1);
      y += sign * max(0, 40 + WAVE * s - sign * y) * t * t * (3 - 2 * t);
    }
    return [x, y];
  }

  function place_box(cx, cy, fy, area, width, height, gap = null, side = null) {
    side = side || stack_side(cx, cy, fy, area);
    const below = side === "below", mid = cy + fy;
    if (gap == null) gap = below ? 118 : 96;
    const cap = rooms(cx, mid, area)[below ? "D" : "U"] - gap;
    const centered = cap < min(height, 240);
    const w = min(width, max(0, area.w - 2 * MARGIN));
    const h = min(height, max(0, centered ? area.h - 2 * MARGIN : cap));
    const left = area.x + min(MARGIN, area.w / 2);
    const x = centered ? area.x + (area.w - w) / 2 : clamp(cx - w / 2, left, left + max(0, area.w - 2 * MARGIN - w));
    const y = centered ? area.y + (area.h - h) / 2 : (below ? mid + gap : mid - gap - h);
    return { x, y, width: w, height: h, side, centered };
  }

  function surface_box({ cx, cy, fy, orbit: fit, area }) {
    let left = -88, right = 88, top = min(-32, fy - 88), bottom = max(32, fy + 110);
    if (fit.open) {
      const { scale: s, crescent_scale: cs, ox, oy, crescent_ox: dx, crescent_oy: dy } = fit;
      left = min(left, ox - EDGE * s, dx - EDGE * cs);
      right = max(right, ox + EDGE * s, dx + EDGE * cs);
      top = min(top, oy ? oy - 117 * s : -40 - 132 * s);
      bottom = max(bottom, (oy ? oy + 142 * s : 40 + 108 * s) + LABEL);
      const reach = (dy ? abs(dy) + 133 * cs : 40 + 108 * cs) + LABEL;
      if (fit.crescent_flip) top = min(top, -reach);
      else bottom = max(bottom, reach);
    }
    const mx = min(MARGIN, area.w / 2), my = min(MARGIN, area.h / 2);
    const x = max(area.x + mx, floor(cx + left)), y = max(area.y + my, floor(cy + top));
    return { x, y, width: min(area.x + area.w - mx, ceil(cx + right)) - x,
      height: min(area.y + area.h - my, ceil(cy + bottom)) - y, origin_x: cx - x, origin_y: cy - y };
  }

  function to_spot(cx, cy, area) {
    return [clamp((cx - area.x) / area.w, 0, 1), clamp((cy - area.y) / area.h, 0, 1)];
  }

  function from_spot(rx, ry, area) {
    return park_clamp(area.x + rx * area.w, area.y + ry * area.h, area);
  }

  function layout(cx, cy, area) {
    [cx, cy] = park_clamp(cx, cy, area);
    const r = rooms(cx, cy, area), fy = form_dy(r), side = stack_side(cx, cy, fy, area);
    const args = [cx, cy, fy, area];
    const result = { area, cx, cy, rooms: r, fy, stack_side: side, stop_side: stop_side(r),
      spot: to_spot(cx, cy, area), orbit: orbit_fit(...args),
      caption: place_box(...args, 600, 112), guide: place_box(...args, 528, 80),
      quick: place_box(...args, 520, 48), quick_rest: place_box(cx, cy, 0, area, 520, 48, 48, side),
      answer: place_box(...args, min(900, max(0, area.w - 32)), area.h * 0.7, 134),
      permission: place_box(...args, 440, 440, 134) };
    result.surface = surface_box(result);
    return result;
  }

  return { MARGIN, rooms, park_clamp, form_dy, stack_side, stop_side, orbit_fit, seat, place_box,
    surface_box, to_spot, from_spot, layout };
});

if (typeof module === "object" && module.exports && require.main === module) {
  const assert = require("node:assert/strict");
  const peek = module.exports;
  assert.equal(process.argv[2], "--check");
  const vectors = JSON.parse(require("node:fs").readFileSync(process.argv[3], "utf8"));
  function compare(actual, expected, path) {
    if (typeof expected === "number") {
      assert(typeof actual === "number" && Math.abs(actual - expected) <= 1e-6, path + " " + actual + " != " + expected);
    } else if (expected && typeof expected === "object") {
      assert.deepEqual(Object.keys(actual).sort(), Object.keys(expected).sort(), path);
      for (const key of Object.keys(expected)) compare(actual[key], expected[key], path + "." + key);
    } else assert.equal(actual, expected, path);
  }
  for (const [i, v] of vectors.entries()) {
    const p = peek.layout(...v.point, v.area);
    compare(p, v.expected, String(i));
    for (const sample of v.seats) {
      compare(peek.seat(...sample.args, p.orbit, sample.crescent), sample.xy, i + ".seat");
    }
    compare(peek.from_spot(...p.spot, v.area), [p.cx, p.cy], i + ".from_spot");
  }
  console.log("Peek: " + vectors.length + " vectors agree within 1e-6.");
}
