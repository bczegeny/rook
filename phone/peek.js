// Logical work-area pixels. Keep in sync with desktop/peek.py and its golden vectors.
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.RookPeek = factory();
})(typeof window === "object" ? window : globalThis, function () {
  "use strict";
  const { min, max, abs, floor, ceil, hypot } = Math;
  const MARGIN = 12, EDGE = 346, MIN_SCALE = 0.8, WAVE = 66, LABEL = 48;
  const DOCK = 128, ARM = 64, RELEASE = 88, REVEAL = 320, TETHER_K = 48;
  const EDGE_ENTER = 32, EDGE_EXIT = 48, SEAM_TOL = 2, DWELL = 0.35, SEAM_DELAY = 0.07, DETACH = 72;
  const clamp = (v, lo, hi) => min(max(v, lo), hi);
  const smoothstep = (lo, hi, v) => {
    if (hi <= lo) return v >= hi ? 1 : 0;
    const t = clamp((v - lo) / (hi - lo), 0, 1);
    return t * t * (3 - 2 * t);
  };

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

  function tether_pos(origin_anchor, pointer, press, k = TETHER_K) {
    const dx = pointer.x - press.x, dy = pointer.y - press.y;
    const d = max(abs(dx), abs(dy));
    const gain = 1 / (1 + d / k);
    return { x: origin_anchor.x + dx * gain, y: origin_anchor.y + dy * gain, d, broken: d > RELEASE };
  }

  function detached(dx, dy) {
    return hypot(dx, dy) >= DETACH;
  }

  function dock_rect(home, area) {
    const x0 = max(area.x, home.x - DOCK / 2);
    const y0 = max(area.y, home.y - DOCK / 2);
    const x1 = min(area.x + area.w, home.x + DOCK / 2);
    const y1 = min(area.y + area.h, home.y + DOCK / 2);
    return { x: x0, y: y0, w: max(0, x1 - x0), h: max(0, y1 - y0) };
  }

  function seams(frames, i, y) {
    const cur = frames[i];
    let left = false, right = false;
    for (let j = 0; j < frames.length; j++) {
      if (j === i) continue;
      const f = frames[j];
      if (f.y <= y && y < f.y + f.h) {
        if (abs((f.x + f.w) - cur.x) <= SEAM_TOL) left = true;
        if (abs(f.x - (cur.x + cur.w)) <= SEAM_TOL) right = true;
      }
    }
    return { left, right };
  }

  function snap(pointer, anchor, screen, prev = null, dwell = 0, strict = false, suppress_edge = null) {
    const home = screen.home != null ? screen.home : null;
    let dock_armed = false, dock_glow = 0, mag_x = anchor.x, mag_y = anchor.y;
    if (home) {
      const dock_d = max(abs(anchor.x - home.x), abs(anchor.y - home.y));
      dock_armed = prev === "dock" ? dock_d <= RELEASE : dock_d <= ARM;
      dock_glow = 1 - smoothstep(ARM, REVEAL, dock_d);
      const mag_w = 1 - smoothstep(0, RELEASE, dock_d);
      mag_x = anchor.x + (home.x - anchor.x) * (0.35 * mag_w);
      mag_y = anchor.y + (home.y - anchor.y) * (0.35 * mag_w);
    }

    const area = screen.area;
    const d_left = pointer.x - area.x;
    const d_right = (area.x + area.w) - pointer.x;
    const suppress_cleared = suppress_edge == null
      || (suppress_edge === "left" && d_left > EDGE_EXIT)
      || (suppress_edge === "right" && d_right > EDGE_EXIT);

    let edge_candidate = null, retained = false;
    if ((prev === "left" || prev === "right") && (suppress_cleared || prev !== suppress_edge)) {
      if (prev === "left" ? d_left <= EDGE_EXIT : d_right <= EDGE_EXIT) {
        edge_candidate = prev;
        retained = true;
      }
    }
    if (!edge_candidate) {
      const left_ok = d_left <= EDGE_ENTER && !(suppress_edge === "left" && !suppress_cleared);
      const right_ok = d_right <= EDGE_ENTER && !(suppress_edge === "right" && !suppress_cleared);
      if (left_ok && right_ok) edge_candidate = d_left <= d_right ? "left" : "right";
      else if (left_ok) edge_candidate = "left";
      else if (right_ok) edge_candidate = "right";
    }

    const is_seam = Boolean(edge_candidate && screen.seams && screen.seams[edge_candidate]);
    const needs_dwell = Boolean(strict || is_seam);
    let edge_armed = false, edge_glow = 0;
    if (edge_candidate) {
      if (retained || !needs_dwell) {
        edge_armed = true;
        edge_glow = 1;
      } else {
        edge_armed = dwell >= DWELL;
        edge_glow = dwell < SEAM_DELAY ? 0 : clamp((dwell - SEAM_DELAY) / (DWELL - SEAM_DELAY), 0, 1);
      }
    }

    let zone = null, shown;
    if (dock_armed) {
      zone = "dock";
      edge_candidate = null;
      edge_glow = 0;
      shown = { x: mag_x, y: mag_y };
    } else if (edge_armed) {
      zone = edge_candidate;
      dock_glow = 0;
      shown = { x: anchor.x, y: anchor.y };
    } else if (edge_glow > 0) {
      dock_glow = 0;
      shown = { x: anchor.x, y: anchor.y };
    } else {
      shown = dock_glow > 0 ? { x: mag_x, y: mag_y } : { x: anchor.x, y: anchor.y };
    }

    return { zone, candidate: edge_candidate, seam: is_seam, dock_glow, edge_glow, shown, suppress_cleared };
  }

  return { MARGIN, EDGE, MIN_SCALE, WAVE, LABEL, DOCK, ARM, RELEASE, REVEAL, TETHER_K, EDGE_ENTER, EDGE_EXIT,
    SEAM_TOL, DWELL, SEAM_DELAY, DETACH, rooms, park_clamp, form_dy, stack_side, stop_side, orbit_fit, seat,
    place_box, surface_box, to_spot, from_spot, layout, tether_pos, detached, dock_rect, seams, snap };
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
  let snapCount = 0;
  if (process.argv[4]) {
    const snapVectors = JSON.parse(require("node:fs").readFileSync(process.argv[4], "utf8"));
    snapCount = snapVectors.length;
    for (const [i, sv] of snapVectors.entries()) {
      let got;
      if (sv.kind === "tether") got = peek.tether_pos(sv.origin, sv.pointer, sv.press, sv.k);
      else if (sv.kind === "detached") got = peek.detached(sv.dx, sv.dy);
      else if (sv.kind === "dock_rect") got = peek.dock_rect(sv.home, sv.area);
      else if (sv.kind === "seams") got = peek.seams(sv.frames, sv.i, sv.y);
      else if (sv.kind === "snap") got = peek.snap(sv.pointer, sv.anchor, sv.screen, sv.prev ?? null, sv.dwell ?? 0, sv.strict ?? false, sv.suppress_edge ?? null);
      else throw new Error("Unknown snap vector kind: " + sv.kind);
      compare(got, sv.expected, "snap[" + i + "]:" + (sv.label || sv.kind));
    }
  }
  console.log("Peek: " + vectors.length + " layout vectors and " + snapCount + " snap vectors agree within 1e-6.");
}
