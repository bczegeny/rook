// Rook's drawing viewer: a view-only Excalidraw canvas driven by server-sent
// commands (reset, slide, show, light, close). Supports designed cards
// (subtitle, badge, built-in/custom hand-drawn icons, fill styles, hero emphasis),
// background zone containers, collision-aware spacing, bidirectional arrow curves,
// and voice-synced node lighting. See README.md and skills/draw/SKILL.md.
"use strict";

const { React, createRoot, Excalidraw, convertToExcalidrawElements } = window.ExcalidrawLib;

const FONT = 5; // Excalifont, Excalidraw's hand-drawn face
const GAP = 380; // space between slides
const FLOW_GAP = 160; // default space between auto-placed elements
const INK = {
  stroke: "#cfc8bc",
  fill: "#171614",
  text: "#efe9dd",
  muted: "#a8a298",
  badgeFill: "#24221e",
  badgeText: "#dfd9cd",
  zoneStroke: "#5c574f",
  zoneFill: "#131210",
  zoneText: "#b7b0a4",
};
const ARROW = "#8d877c";
const ARROW_TEXT = "#d8d2c6";
const ACCENT = "#e6c88d"; // champagne gold: titles, hero focal points, highlights
const PALETTE = {
  gold:   { stroke: "#e6c88d", fill: "#261f12", text: "#f6ecd6", muted: "#cbb78f", badgeFill: "#3a2e18", badgeText: "#f4dca7", zoneStroke: "#9e8453", zoneFill: "#18140d", zoneText: "#e6c88d" },
  blue:   { stroke: "#8db6e6", fill: "#141e2a", text: "#e6effa", muted: "#95aecb", badgeFill: "#1d2e42", badgeText: "#b8d5f7", zoneStroke: "#527196", zoneFill: "#10161e", zoneText: "#8db6e6" },
  green:  { stroke: "#8ed1a0", fill: "#13231b", text: "#e5f5ea", muted: "#8eb89b", badgeFill: "#1b3528", badgeText: "#b3e5c1", zoneStroke: "#4d825d", zoneFill: "#0f1914", zoneText: "#8ed1a0" },
  red:    { stroke: "#eb918a", fill: "#291716", text: "#fae8e6", muted: "#c99692", badgeFill: "#3e211f", badgeText: "#f7b7b2", zoneStroke: "#94524d", zoneFill: "#1b1110", zoneText: "#eb918a" },
  purple: { stroke: "#bba6ec", fill: "#1e192d", text: "#efe9fb", muted: "#a89ac8", badgeFill: "#2e2645", badgeText: "#d5c7f7", zoneStroke: "#716099", zoneFill: "#15121e", zoneText: "#bba6ec" },
  teal:   { stroke: "#7dc9c4", fill: "#122323", text: "#e3f5f4", muted: "#89b5b2", badgeFill: "#1a3535", badgeText: "#a9e2de", zoneStroke: "#487f7c", zoneFill: "#0e1919", zoneText: "#7dc9c4" },
  grey:   { stroke: "#9a958c", fill: "#181716", text: "#dcd6cc", muted: "#918c84", badgeFill: "#252321", badgeText: "#b8b2a8", zoneStroke: "#615d57", zoneFill: "#121110", zoneText: "#a59f96" },
};
const FILL_STYLES = new Set(["solid", "hachure", "cross-hatch"]);
const DIM = 28; // opacity of unlit cards: recedes cleanly while keeping labels legible
const MAX_ZOOM = 1.28; // camera zoom ceiling: thicker lines than this look heavy
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");

// Built-in hand-drawn sketch icons on viewBox -12 -12 24 24 (centred on 0,0, y down).
// Rendered as RoughJS Excalidraw strokes so built-in and custom iconPath icons share one hand-drawn craft.
const ICONS = {
  rook: "M-9 0C-9-5-4-6 0 0C4 6 9 5 9 0C9-5 4-6 0 0C-4 6-9 5-9 0Z",
  brain: "M0-9C-5-9-9-6-9-2C-9 0-8 2-7 3C-8 5-7 8-4 9C-2 9 0 8 0 7M0-9C5-9 9-6 9-2C9 0 8 2 7 3C8 5 7 8 4 9C2 9 0 8 0 7M0-8V7M-5-4C-3-4-2-2-4-1M5-4C3-4 2-2 4-1M-5 3C-3 2-2 4-3 5M5 3C3 2 2 4 3 5",
  server: "M-9-8H9V-3H-9ZM-9-1H9V4H-9ZM-9 6H9V10H-9ZM-6-5.5H-4M-6 1.5H-4M-6 8H-4M5-5.5H6M5 1.5H6",
  laptop: "M-8-7H8V3H-8ZM-10 3H10L11 7H-11ZM-3 5H3",
  phone: "M-5-10H5V10H-5ZM-2-7.5H2M-1 7.5H1",
  database: "M-8-6C-8-9 8-9 8-6C8-3-8-3-8-6ZM-8-6V6C-8 9 8 9 8 6V-6M-8 0C-8 3 8 3 8 0",
  cloud: "M-7 6H7C9.5 6 10.5 4 10.5 2C10.5-0.5 8.5-2 6-2C5.5-6 2-8.5-2-8C-5.5-7.5-7.5-4.5-7.5-1.5C-9.5-1-10.5 1-10.5 3C-10.5 5-9 6-7 6Z",
  mic: "M-3-9C-3-11 3-11 3-9V-1C3 1-3 1-3-1ZM-6-2C-6 3 6 3 6-2M0 3V9M-4 9H4",
  speaker: "M-9-3H-5L1-8V8L-5 3H-9ZM4-4C6.5-2 6.5 2 4 4M7-7C10.5-3.5 10.5 3.5 7 7",
  code: "M-4-6L-10 0L-4 6M4-6L10 0L4 6M2-8L-2 8",
  terminal: "M-10-8H10V8H-10ZM-6-3L-2 0L-6 3M0 3H6",
  gear: "M-4 0C-4-2.2-2.2-4 0-4C2.2-4 4-2.2 4 0C4 2.2 2.2 4 0 4C-2.2 4-4 2.2-4 0ZM-2-10H2L3-7L6-6L9-7L10-3L7-1L7 1L10 3L9 7L6 6L3 7L2 10H-2L-3 7L-6 6L-9 7L-10 3L-7 1L-7-1L-10-3L-9-7L-6-6L-3-7Z",
  mail: "M-10-7H10V7H-10ZM-10-7L0 1L10-7M-10 7L-3 1M10 7L3 1",
  shield: "M0-10L9-6V1C9 6 4.5 9 0 10.5C-4.5 9-9 6-9 1V-6ZM-3.5 0L-1 3L4.5-3",
  lock: "M-7-2H7V9H-7ZM-4-2V-6C-4-9 4-9 4-6V-2M0 2V5",
  key: "M-5-1C-5-4.5-2-7 1.5-7C5-7 7.5-4.5 7.5-1C7.5 2.5 5 5 1.5 5C0 5-1.2 4.4-2.2 3.5L-8 9.5H-10V7L-4.2 1.2C-4.7 0.5-5-0.2-5-1ZM2.5-3C1.5-3 1.5-1.5 2.5-1.5C3.5-1.5 3.5-3 2.5-3Z",
  globe: "M-9 0C-9-5-5-9 0-9C5-9 9-5 9 0C9 5 5 9 0 9C-5 9-9 5-9 0ZM-9 0H9M0-9C-4-5-4 5 0 9M0-9C4-5 4 5 0 9",
  bolt: "M1-10L-7 1H-1L-2 10L7-1H1Z",
  eye: "M-10 0C-6-6 6-6 10 0C6 6-6 6-10 0ZM-3 0C-3-1.7-1.7-3 0-3C1.7-3 3-1.7 3 0C3 1.7 1.7 3 0 3C-1.7 3-3 1.7-3 0Z",
  clock: "M-9 0C-9-5-5-9 0-9C5-9 9-5 9 0C9 5 5 9 0 9C-5 9-9 5-9 0ZM0-6V0L4 3",
  file: "M-7-10H2L7-5V10H-7ZM2-10V-5H7M-4 0H4M-4 4H4M-4-4H0",
  folder: "M-10-7H-3L-1-4H10V8H-10Z",
  layers: "M0-9L10-4L0 1L-10-4ZM-10 1L0 6L10 1M-10 5.5L0 10.5L10 5.5",
  branch: "M-5-8C-5-9.5-3-9.5-3-8C-3-6.5-5-6.5-5-8ZM-4-6.5V6.5M-5 8C-5 6.5-3 6.5-3 8C-3 9.5-5 9.5-5 8ZM5-4C5-5.5 7-5.5 7-4C7-2.5 5-2.5 5-4ZM6-2.5C6 2 0 1-4 4",
  sparkles: "M-1-10L1-3L8-1L1 1L-1 8L-3 1L-10-1L-3-3ZM7 4L8 7L11 8L8 9L7 12L6 9L3 8L6 7Z",
  inbox: "M-9-7H9L10 8H-10ZM-10 2H-4L-2 5H2L4 2H10M0-9V-1M-3-4L0-1L3-4",
  rocket: "M0-10C4-6 4 2 3 6H-3C-4 2-4-6 0-10ZM-4 1L-8 7H-3M4 1L8 7H3M-1.5-2C-1.5-3.2 1.5-3.2 1.5-2C1.5-0.8-1.5-0.8-1.5-2ZM-2 8L0 11L2 8",
  user: "M-4-5C-4-7.5-2-9.5 0-9.5C2-9.5 4-7.5 4-5C4-2.5 2-0.5 0-0.5C-2-0.5-4-2.5-4-5ZM-8 9C-8 4-4 2 0 2C4 2 8 4 8 9",
  agent: "M-8-4H8V6H-8ZM0-4V-9M-1.5-9.5C-1.5-10.5 1.5-10.5 1.5-9.5C1.5-8.5-1.5-8.5-1.5-9.5ZM-4 0H-2M2 0H4M-3 3.5H3",
  planet: "M-5 0C-5-2.8-2.8-5 0-5C2.8-5 5-2.8 5 0C5 2.8 2.8 5 0 5C-2.8 5-5 2.8-5 0ZM-10 3C-8-2 8-6 10-3C8 2-8 6-10 3Z",
  wifi: "M-9-3C-4-8 4-8 9-3M-6 1C-3-2 3-2 6 1M-3 5C-1.5 3.5 1.5 3.5 3 5M-1 8.5H1",
  search: "M-8-2C-8-6-5-9-1-9C3-9 6-6 6-2C6 2 3 5-1 5C-5 5-8 2-8-2ZM4 3L10 9",
};
const ICON_ALIASES = {
  db: "database",
  ai: "brain",
  voice: "mic",
  audio: "speaker",
  thread: "branch",
  git: "branch",
  security: "shield",
  guard: "shield",
  worker: "agent",
  bot: "agent",
  desktop: "laptop",
  machine: "server",
  message: "mail",
  mailbox: "inbox",
  browser: "globe",
  web: "globe",
  watcher: "eye",
  monitor: "eye",
  timer: "clock",
  skill: "sparkles",
  orrery: "planet",
  spark: "bolt",
  fast: "bolt",
  magnifier: "search",
  doc: "file",
  docs: "file",
};

let api;
const ready = new Promise((resolve) => {
  const bg = getComputedStyle(document.documentElement).getPropertyValue("--draw-bg").trim();
  createRoot(document.getElementById("app")).render(
    React.createElement(Excalidraw, {
      excalidrawAPI: (a) => { api = a; resolve(); },
      viewModeEnabled: true,
      zenModeEnabled: true,
      theme: "light", // colours below are exact; the dark theme would invert them
      detectScroll: false,
      handleKeyboardGlobally: false,
      initialData: { appState: { viewBackgroundColor: bg, currentItemFontFamily: FONT } },
      UIOptions: { canvasActions: { changeViewBackgroundColor: false, clearCanvas: false, export: false, loadScene: false, saveToActiveFile: false, toggleTheme: false, saveAsImage: false }, tools: { image: false } },
    }),
  );
}).then(async () => {
  // Excalidraw adds its font faces a moment after mount. Labels are measured
  // in Excalifont, so wait for it (at most about 3 s, then go on regardless).
  for (let i = 0; i < 100 && !(await document.fonts.load("20px Excalifont", "Aa")).length; i++) {
    await new Promise((r) => setTimeout(r, 30));
  }
});

// n -> { base, out, dx, width, lit, partOwner, zoneMembers }
const slides = new Map();
let shown = 0;

const measure = (() => {
  const ctx = document.createElement("canvas").getContext("2d");
  return (text, size) => {
    ctx.font = `${size}px Excalifont`;
    const lines = String(text).split("\n");
    return { w: Math.max(0, ...lines.map((l) => ctx.measureText(l).width)), h: Math.max(1, lines.length) * size * 1.26 };
  };
})();

const isLinear = (t) => t === "arrow" || t === "line";

function themeFor(color) {
  return PALETTE[color] || INK;
}

function resolveIconPath(icon, iconPath) {
  if (typeof iconPath === "string" && iconPath.trim()) return iconPath.trim();
  if (typeof icon !== "string" || !icon.trim()) return null;
  const key = icon.trim().toLowerCase().replace(/[\s_]+/g, "-");
  return ICONS[key] || ICONS[ICON_ALIASES[key]] || null;
}

// Parse an SVG path string (M/L/H/V/C/S/Q/T/A/Z) into sampled polylines in icon space,
// then scale and place them as RoughJS Excalidraw line elements centred at (cx, cy).
function svgPathToLines(d, cx, cy, boxSize, strokeColor, groupId, idPrefix, strokeWidth = 1.75) {
  const tokens = d.match(/[a-zA-Z]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?/g);
  if (!tokens) return [];
  const subpaths = [];
  let cur = null;
  let x = 0, y = 0, sx = 0, sy = 0;
  let lastCmd = "", lastCtrl = null;
  let i = 0;

  const num = () => (i < tokens.length && !/^[a-zA-Z]$/.test(tokens[i]) ? parseFloat(tokens[i++]) : NaN);
  const start = (px, py) => {
    if (cur && cur.pts.length > 1) subpaths.push(cur);
    if (subpaths.length >= 16) { cur = null; return; }
    cur = { pts: [[px, py]], closed: false };
    x = sx = px; y = sy = py;
  };
  const push = (px, py) => {
    if (!cur || !Number.isFinite(px) || !Number.isFinite(py)) return;
    if (cur.pts.length >= 64) return;
    const prev = cur.pts[cur.pts.length - 1];
    if (Math.hypot(px - prev[0], py - prev[1]) > 0.05) cur.pts.push([px, py]);
    x = px; y = py;
  };

  while (i < tokens.length && subpaths.length < 16) {
    const before = i;
    let cmd = tokens[i];
    if (/^[a-zA-Z]$/.test(cmd)) {
      i++;
    } else if (lastCmd && lastCmd !== "Z" && lastCmd !== "z") {
      cmd = lastCmd === "M" ? "L" : lastCmd === "m" ? "l" : lastCmd;
    } else {
      break;
    }
    const rel = cmd === cmd.toLowerCase();
    const u = cmd.toUpperCase();
    if (u === "M") {
      const a = num(), b = num();
      if (Number.isNaN(a) || Number.isNaN(b)) break;
      start(rel ? x + a : a, rel ? y + b : b);
      lastCtrl = null;
    } else if (u === "L") {
      const a = num(), b = num();
      if (Number.isNaN(a) || Number.isNaN(b)) break;
      if (!cur) start(x, y);
      push(rel ? x + a : a, rel ? y + b : b);
      lastCtrl = null;
    } else if (u === "H") {
      const a = num();
      if (Number.isNaN(a)) break;
      if (!cur) start(x, y);
      push(rel ? x + a : a, y);
      lastCtrl = null;
    } else if (u === "V") {
      const a = num();
      if (Number.isNaN(a)) break;
      if (!cur) start(x, y);
      push(x, rel ? y + a : a);
      lastCtrl = null;
    } else if (u === "C" || u === "S") {
      if (!cur) start(x, y);
      let x1, y1, x2, y2, ex, ey;
      if (u === "C") {
        x1 = num(); y1 = num(); x2 = num(); y2 = num(); ex = num(); ey = num();
        if ([x1, y1, x2, y2, ex, ey].some(Number.isNaN)) break;
        if (rel) { x1 += x; y1 += y; x2 += x; y2 += y; ex += x; ey += y; }
      } else {
        x2 = num(); y2 = num(); ex = num(); ey = num();
        if ([x2, y2, ex, ey].some(Number.isNaN)) break;
        if (rel) { x2 += x; y2 += y; ex += x; ey += y; }
        if (lastCtrl && (lastCmd === "C" || lastCmd === "c" || lastCmd === "S" || lastCmd === "s")) {
          x1 = 2 * x - lastCtrl[0]; y1 = 2 * y - lastCtrl[1];
        } else {
          x1 = x; y1 = y;
        }
      }
      const x0 = x, y0 = y;
      for (let s = 1; s <= 7; s++) {
        const t = s / 7, mt = 1 - t;
        push(
          mt * mt * mt * x0 + 3 * mt * mt * t * x1 + 3 * mt * t * t * x2 + t * t * t * ex,
          mt * mt * mt * y0 + 3 * mt * mt * t * y1 + 3 * mt * t * t * y2 + t * t * t * ey,
        );
      }
      lastCtrl = [x2, y2];
    } else if (u === "Q" || u === "T") {
      if (!cur) start(x, y);
      let qx, qy, ex, ey;
      if (u === "Q") {
        qx = num(); qy = num(); ex = num(); ey = num();
        if ([qx, qy, ex, ey].some(Number.isNaN)) break;
        if (rel) { qx += x; qy += y; ex += x; ey += y; }
      } else {
        ex = num(); ey = num();
        if ([ex, ey].some(Number.isNaN)) break;
        if (rel) { ex += x; ey += y; }
        if (lastCtrl && (lastCmd === "Q" || lastCmd === "q" || lastCmd === "T" || lastCmd === "t")) {
          qx = 2 * x - lastCtrl[0]; qy = 2 * y - lastCtrl[1];
        } else {
          qx = x; qy = y;
        }
      }
      const x0 = x, y0 = y;
      for (let s = 1; s <= 6; s++) {
        const t = s / 6, mt = 1 - t;
        push(mt * mt * x0 + 2 * mt * t * qx + t * t * ex, mt * mt * y0 + 2 * mt * t * qy + t * t * ey);
      }
      lastCtrl = [qx, qy];
    } else if (u === "A") {
      if (!cur) start(x, y);
      let rx = Math.abs(num()), ry = Math.abs(num());
      const rot = (num() * Math.PI) / 180, large = num(), sweep = num();
      let ex = num(), ey = num();
      if ([rx, ry, rot, large, sweep, ex, ey].some(Number.isNaN)) break;
      if (rel) { ex += x; ey += y; }
      if (rx < 1e-4 || ry < 1e-4) {
        push(ex, ey);
      } else {
        const cos = Math.cos(rot), sin = Math.sin(rot);
        const dx2 = (x - ex) / 2, dy2 = (y - ey) / 2;
        const x1p = cos * dx2 + sin * dy2, y1p = -sin * dx2 + cos * dy2;
        const lam = (x1p * x1p) / (rx * rx) + (y1p * y1p) / (ry * ry);
        if (lam > 1) { const s = Math.sqrt(lam); rx *= s; ry *= s; }
        const numr = Math.max(0, rx * rx * ry * ry - rx * rx * y1p * y1p - ry * ry * x1p * x1p);
        const den = rx * rx * y1p * y1p + ry * ry * x1p * x1p || 1;
        const coef = (large === sweep ? -1 : 1) * Math.sqrt(numr / den);
        const cxp = (coef * rx * y1p) / ry, cyp = (-coef * ry * x1p) / rx;
        const acx = cos * cxp - sin * cyp + (x + ex) / 2, acy = sin * cxp + cos * cyp + (y + ey) / 2;
        const ang = (ux, uy, vx, vy) => Math.atan2(ux * vy - uy * vx, ux * vx + uy * vy);
        const t1 = ang(1, 0, (x1p - cxp) / rx, (y1p - cyp) / ry);
        let dt = ang((x1p - cxp) / rx, (y1p - cyp) / ry, (-x1p - cxp) / rx, (-y1p - cyp) / ry);
        if (!sweep && dt > 0) dt -= Math.PI * 2;
        if (sweep && dt < 0) dt += Math.PI * 2;
        for (let s = 1; s <= 8; s++) {
          const a = t1 + (dt * s) / 8;
          const px = rx * Math.cos(a), py = ry * Math.sin(a);
          push(cos * px - sin * py + acx, sin * px + cos * py + acy);
        }
      }
      lastCtrl = null;
    } else if (u === "Z") {
      if (cur) {
        if (cur.pts.length > 1) {
          const first = cur.pts[0], last = cur.pts[cur.pts.length - 1];
          if (Math.hypot(last[0] - first[0], last[1] - first[1]) > 0.05) cur.pts.push([first[0], first[1]]);
          cur.closed = true;
        }
        x = sx; y = sy;
      }
      lastCtrl = null;
      lastCmd = "";
      continue;
    } else {
      break;
    }
    if (i === before) break;
    lastCmd = cmd;
  }
  if (cur && cur.pts.length > 1) subpaths.push(cur);
  if (!subpaths.length) return [];

  // Normalize coordinate space: standard -12..12 centred at 0,0, or auto-fit 0..24 / arbitrary viewBox.
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const sp of subpaths) {
    for (const [px, py] of sp.pts) {
      if (px < minX) minX = px;
      if (px > maxX) maxX = px;
      if (py < minY) minY = py;
      if (py > maxY) maxY = py;
    }
  }
  const inStandard = minX >= -13.5 && maxX <= 13.5 && minY >= -13.5 && maxY <= 13.5 && (minX < -0.5 || minY < -0.5 || maxX <= 12.5);
  const srcCx = inStandard ? 0 : (minX + maxX) / 2;
  const srcCy = inStandard ? 0 : (minY + maxY) / 2;
  const span = Math.max(maxX - minX, maxY - minY, 1);
  const scale = inStandard ? boxSize / 24 : (boxSize * 0.9) / span;

  return subpaths.map((sp, idx) => {
    const mapped = sp.pts.map(([px, py]) => [cx + (px - srcCx) * scale, cy + (py - srcCy) * scale]);
    const [x0, y0] = mapped[0];
    return {
      type: "line",
      id: `${idPrefix}:i${idx}`,
      x: x0,
      y: y0,
      points: mapped.map(([px, py]) => [px - x0, py - y0]),
      strokeColor,
      backgroundColor: "transparent",
      strokeWidth,
      roughness: 0.85,
      roundness: sp.pts.length > 4 ? { type: 2 } : null,
      groupIds: groupId ? [groupId] : [],
    };
  });
}

// Compute the geometry of a single node (simple shape, designed card, or bare text).
function measureNode(raw, nsId, index) {
  const theme = themeFor(raw.color);
  const labelText = typeof raw.label === "string"
    ? raw.label
    : (raw.label && typeof raw.label === "object" ? String(raw.label.text ?? "") : "");
  const subtitle = typeof raw.subtitle === "string" ? raw.subtitle.trim() : "";
  const badge = typeof raw.badge === "string" ? raw.badge.trim().slice(0, 20).toUpperCase() : "";
  const iconD = resolveIconPath(raw.icon, raw.iconPath);
  const isHero = raw.emphasis === "hero" || raw.hero === true;
  const fillStyle = FILL_STYLES.has(raw.fillStyle) ? raw.fillStyle : "solid";
  const rich = raw.type !== "text" && Boolean(subtitle || badge || iconD || isHero);
  const effectiveTheme = isHero && !raw.color ? PALETTE.gold : theme;

  if (raw.type === "text") {
    const text = String(raw.text ?? labelText);
    const fontSize = raw.fontSize ?? 19;
    const m = measure(text, fontSize);
    return {
      kind: "text", type: "text", raw, id: nsId, rawId: raw.id ?? `#${index}`, theme: effectiveTheme,
      x: raw.x, y: raw.y, width: Math.max(24, m.w + 8), height: Math.max(24, m.h + 4),
      text, fontSize, strokeColor: raw.strokeColor ?? (raw.color ? effectiveTheme.stroke : INK.text),
    };
  }

  if (!rich) {
    const fontSize = (raw.label && typeof raw.label === "object" ? raw.label.fontSize : null) ?? 20;
    const t = labelText ? measure(labelText, fontSize) : { w: 60, h: 20 };
    const isDia = raw.type === "diamond", isEll = raw.type === "ellipse";
    const width = raw.width ?? (isDia
      ? Math.max(172, Math.ceil((t.w + 28) * 2.05))
      : isEll ? Math.max(156, Math.ceil((t.w + 54) * 1.38)) : Math.max(156, Math.ceil(t.w + 54)));
    const height = raw.height ?? (isDia
      ? Math.max(96, Math.ceil((t.h + 24) * 2.05))
      : isEll ? Math.max(76, Math.ceil((t.h + 40) * 1.38)) : Math.max(70, Math.ceil(t.h + 40)));
    return {
      kind: "shape", type: raw.type, raw, id: nsId, rawId: raw.id ?? `#${index}`, theme: effectiveTheme,
      rich: false, labelText, fontSize, fillStyle, isHero: false,
      x: raw.x, y: raw.y, width, height,
    };
  }

  // Designed card layout: measure icon, title, subtitle, and badge pill accurately so nothing clips.
  const titleSize = (raw.label && typeof raw.label === "object" ? raw.label.fontSize : null) ?? (isHero ? 22 : 19);
  const subSize = 14;
  const badgeSize = 11;
  const titleM = labelText ? measure(labelText, titleSize) : { w: 60, h: titleSize * 1.26 };
  const subM = subtitle ? measure(subtitle, subSize) : { w: 0, h: 0 };
  const badgeM = badge ? measure(badge, badgeSize) : { w: 0, h: 0 };
  const badgeW = badge ? Math.max(46, Math.ceil(badgeM.w + 18)) : 0;
  const badgeH = badge ? 22 : 0;
  const iconSize = iconD ? 28 : 0;

  if (raw.type === "diamond" || raw.type === "ellipse") {
    const stackW = Math.max(titleM.w, subM.w, badgeW, iconSize);
    const stackH = (iconSize ? iconSize + 8 : 0) + titleM.h + (subtitle ? 6 + subM.h : 0) + (badge ? 8 + badgeH : 0);
    const isDia = raw.type === "diamond";
    // Diamonds satisfy |dx|/(W/2) + |dy|/(H/2) <= 1, so inscribed box (stackW, stackH) needs >= 2x clearance.
    const width = raw.width ?? (isDia
      ? Math.max(204, Math.ceil(stackW * 2.15 + 44))
      : Math.max(188, Math.ceil((stackW + 56) * 1.42)));
    const height = raw.height ?? (isDia
      ? Math.max(116, Math.ceil(stackH * 2.15 + 36))
      : Math.max(96, Math.ceil((stackH + 42) * 1.42)));
    return {
      kind: "shape", type: raw.type, raw, id: nsId, rawId: raw.id ?? `#${index}`, theme: effectiveTheme,
      rich: true, centered: true, labelText, subtitle, badge, badgeW, badgeH, iconD, iconSize,
      titleSize, subSize, badgeSize, titleM, subM, badgeM, fillStyle, isHero,
      x: raw.x, y: raw.y, width, height,
    };
  }

  // Rectangle designed card: icon left, title + badge top row, subtitle below title.
  const padX = 20, padY = 16;
  const iconCol = iconSize ? iconSize + 14 : 0;
  const topRowW = titleM.w + (badge ? 16 + badgeW : 0);
  const contentW = Math.max(topRowW, subM.w);
  const topH = Math.max(titleM.h, badgeH);
  const contentH = subtitle ? topH + 7 + subM.h : Math.max(topH, iconSize);
  const width = raw.width ?? Math.max(188, Math.ceil(padX * 2 + iconCol + contentW));
  const height = raw.height ?? Math.max(isHero ? 80 : 68, Math.ceil(padY * 2 + contentH));
  return {
    kind: "shape", type: raw.type, raw, id: nsId, rawId: raw.id ?? `#${index}`, theme: effectiveTheme,
    rich: true, centered: false, labelText, subtitle, badge, badgeW, badgeH, iconD, iconSize,
    titleSize, subSize, badgeSize, titleM, subM, badgeM, padX, padY, iconCol, topH, fillStyle, isHero,
    x: raw.x, y: raw.y, width, height,
  };
}

// Gentle deterministic relaxation: prevent node-node overlap and ensure labeled arrows
// always have clear horizontal/vertical breathing room (fixes wide diamonds crowding labels).
function resolveCollisions(nodes, arrows) {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const shapes = nodes.filter((n) => n.kind === "shape");
  const PAD_X = 44, PAD_Y = 38;

  for (let iter = 0; iter < 16; iter++) {
    let moved = false;

    // 1. Separate any overlapping shape cards.
    for (let i = 0; i < shapes.length; i++) {
      for (let j = i + 1; j < shapes.length; j++) {
        const a = shapes[i], b = shapes[j];
        const acx = a.x + a.width / 2, acy = a.y + a.height / 2;
        const bcx = b.x + b.width / 2, bcy = b.y + b.height / 2;
        const ox = (a.width + b.width) / 2 + PAD_X - Math.abs(bcx - acx);
        const oy = (a.height + b.height) / 2 + PAD_Y - Math.abs(bcy - acy);
        if (ox > 0.5 && oy > 0.5) {
          if (ox <= oy) {
            const shift = ox * 0.6;
            if (bcx >= acx) b.x += shift;
            else a.x += shift;
          } else {
            const shift = oy * 0.6;
            if (bcy >= acy) b.y += shift;
            else a.y += shift;
          }
          moved = true;
        }
      }
    }

    // 2. Ensure every labeled arrow has enough edge-to-edge span for its label.
    for (const ar of arrows) {
      if (!ar.labelText) continue;
      const a = byId.get(ar.startId), b = byId.get(ar.endId);
      if (!a || !b || a === b) continue;
      const ca = [a.x + a.width / 2, a.y + a.height / 2];
      const cb = [b.x + b.width / 2, b.y + b.height / 2];
      const d = [cb[0] - ca[0], cb[1] - ca[1]];
      const len = Math.hypot(d[0], d[1]) || 1;
      const span = len * Math.max(0, 1 - edge(a, d) - edge(b, d));
      const horiz = Math.abs(d[0]) >= Math.abs(d[1]);
      const lm = measure(ar.labelText, ar.labelSize);
      const need = horiz ? Math.max(92, lm.w + 54) : Math.max(76, lm.h + 46);
      if (span < need - 1) {
        const push = (need - span) * 0.65;
        if (horiz) {
          if (cb[0] >= ca[0]) b.x += push;
          else a.x += push;
        } else {
          if (cb[1] >= ca[1]) b.y += push;
          else a.y += push;
        }
        moved = true;
      }
    }

    if (!moved) break;
  }
}

// Emit Excalidraw skeleton elements for one designed card (or simple shape/text).
function emitNode(node, partOwner) {
  const { raw, id, theme } = node;
  if (node.kind === "text") {
    return [{
      type: "text",
      id,
      x: node.x,
      y: node.y,
      text: node.text,
      fontSize: node.fontSize,
      fontFamily: FONT,
      strokeColor: node.strokeColor,
      roughness: 1,
    }];
  }

  const baseShape = {
    type: raw.type,
    id,
    x: node.x,
    y: node.y,
    width: node.width,
    height: node.height,
    fontFamily: FONT,
    roughness: raw.roughness ?? 1,
    strokeWidth: raw.strokeWidth ?? (node.isHero ? 2.5 : 1.6),
    strokeStyle: raw.strokeStyle ?? "solid",
    fillStyle: node.fillStyle,
    strokeColor: raw.strokeColor ?? theme.stroke,
    backgroundColor: raw.backgroundColor ?? theme.fill,
    roundness: raw.roundness !== undefined ? raw.roundness : (raw.type === "rectangle" ? { type: 3 } : null),
  };

  if (!node.rich) {
    if (node.labelText) {
      const lbl = raw.label && typeof raw.label === "object" ? raw.label : {};
      baseShape.label = { fontFamily: FONT, fontSize: node.fontSize, strokeColor: theme.text, ...lbl, text: node.labelText };
    }
    return [baseShape];
  }

  const groupId = `${id}:grp`;
  const out = [];
  baseShape.groupIds = [groupId];

  // Subtle champagne/accent outer halo behind hero focal cards.
  if (node.isHero) {
    const haloId = `${id}:halo`;
    partOwner.set(haloId, id);
    out.push({
      type: raw.type,
      id: haloId,
      x: node.x - 7,
      y: node.y - 7,
      width: node.width + 14,
      height: node.height + 14,
      strokeColor: baseShape.strokeColor,
      backgroundColor: "transparent",
      strokeWidth: 1,
      strokeStyle: "dashed",
      roughness: 1.1,
      opacity: 42,
      roundness: baseShape.roundness,
      groupIds: [groupId],
    });
  }

  out.push(baseShape);

  if (node.centered) {
    // Centred composition for diamonds and ellipses with icon / subtitle / badge.
    const cx = node.x + node.width / 2;
    const totalH = (node.iconSize ? node.iconSize + 8 : 0) + node.titleM.h + (node.subtitle ? 6 + node.subM.h : 0) + (node.badge ? 8 + node.badgeH : 0);
    let cy = node.y + (node.height - totalH) / 2;
    if (node.iconD) {
      const strokes = svgPathToLines(node.iconD, cx, cy + node.iconSize / 2, node.iconSize, baseShape.strokeColor, groupId, id);
      for (const st of strokes) { partOwner.set(st.id, id); out.push(st); }
      cy += node.iconSize + 8;
    }
    if (node.labelText) {
      const tid = `${id}:lbl`;
      const tw = Math.ceil(node.titleM.w + 16);
      partOwner.set(tid, id);
      out.push({
        type: "text", id: tid, x: cx - tw / 2, y: cy, width: tw,
        text: node.labelText, fontSize: node.titleSize, fontFamily: FONT,
        strokeColor: theme.text, textAlign: "center", groupIds: [groupId],
      });
      cy += node.titleM.h;
    }
    if (node.subtitle) {
      cy += 6;
      const sid = `${id}:sub`;
      const sw = Math.ceil(node.subM.w + 16);
      partOwner.set(sid, id);
      out.push({
        type: "text", id: sid, x: cx - sw / 2, y: cy, width: sw,
        text: node.subtitle, fontSize: node.subSize, fontFamily: FONT,
        strokeColor: theme.muted, textAlign: "center", groupIds: [groupId],
      });
      cy += node.subM.h;
    }
    if (node.badge) {
      cy += 8;
      const bx = cx - node.badgeW / 2;
      const bid = `${id}:bdg`, btid = `${id}:bdgt`;
      partOwner.set(bid, id);
      partOwner.set(btid, id);
      out.push({
        type: "rectangle", id: bid, x: bx, y: cy, width: node.badgeW, height: node.badgeH,
        strokeColor: baseShape.strokeColor, backgroundColor: theme.badgeFill,
        fillStyle: "solid", strokeWidth: 1, roughness: 0.55, roundness: { type: 3 }, groupIds: [groupId],
      });
      out.push({
        type: "text", id: btid, x: bx + (node.badgeW - node.badgeM.w) / 2, y: cy + (node.badgeH - node.badgeM.h) / 2,
        text: node.badge, fontSize: node.badgeSize, fontFamily: FONT,
        strokeColor: theme.badgeText, groupIds: [groupId],
      });
    }
    return out;
  }

  // Left-structured designed rectangle card: icon column left, title + badge top, subtitle beneath.
  const tx = node.x + node.padX + node.iconCol;
  const ty = node.subtitle
    ? node.y + node.padY
    : node.y + (node.height - node.topH) / 2;

  if (node.iconD) {
    const icx = node.x + node.padX + node.iconSize / 2;
    const icy = node.subtitle ? node.y + node.padY + Math.max(node.titleM.h / 2, node.iconSize / 2) : node.y + node.height / 2;
    const strokes = svgPathToLines(node.iconD, icx, icy, node.iconSize, baseShape.strokeColor, groupId, id);
    for (const st of strokes) { partOwner.set(st.id, id); out.push(st); }
  }
  if (node.labelText) {
    const tid = `${id}:lbl`;
    partOwner.set(tid, id);
    out.push({
      type: "text", id: tid, x: tx, y: ty,
      text: node.labelText, fontSize: node.titleSize, fontFamily: FONT,
      strokeColor: theme.text, groupIds: [groupId],
    });
  }
  if (node.badge) {
    const bx = node.x + node.width - node.padX - node.badgeW;
    const by = ty + Math.max(0, (node.titleM.h - node.badgeH) / 2);
    const bid = `${id}:bdg`, btid = `${id}:bdgt`;
    partOwner.set(bid, id);
    partOwner.set(btid, id);
    out.push({
      type: "rectangle", id: bid, x: bx, y: by, width: node.badgeW, height: node.badgeH,
      strokeColor: baseShape.strokeColor, backgroundColor: theme.badgeFill,
      fillStyle: "solid", strokeWidth: 1, roughness: 0.55, roundness: { type: 3 }, groupIds: [groupId],
    });
    out.push({
      type: "text", id: btid, x: bx + (node.badgeW - node.badgeM.w) / 2, y: by + (node.badgeH - node.badgeM.h) / 2,
      text: node.badge, fontSize: node.badgeSize, fontFamily: FONT,
      strokeColor: theme.badgeText, groupIds: [groupId],
    });
  }
  if (node.subtitle) {
    const sid = `${id}:sub`;
    partOwner.set(sid, id);
    out.push({
      type: "text", id: sid, x: tx, y: ty + node.topH + 7,
      text: node.subtitle, fontSize: node.subSize, fontFamily: FONT,
      strokeColor: theme.muted, groupIds: [groupId],
    });
  }
  return out;
}

// Emit a soft dashed background container frame (wrapping member nodes or explicit bounds).
function emitZone(raw, nsId, byId, partOwner, zoneMembers) {
  const theme = themeFor(raw.color);
  const members = Array.isArray(raw.members)
    ? raw.members.map((m) => byId.get(nsId.slice(0, nsId.indexOf("-") + 1) + m)).filter(Boolean)
    : [];
  const labelText = typeof raw.label === "string"
    ? raw.label.trim()
    : (raw.label && typeof raw.label === "object" ? String(raw.label.text ?? "").trim() : "");
  const badge = typeof raw.badge === "string" ? raw.badge.trim().slice(0, 20).toUpperCase() : "";
  const labelM = labelText ? measure(labelText, 14) : { w: 0, h: 0 };
  const badgeM = badge ? measure(badge, 10) : { w: 0, h: 0 };
  const badgeW = badge ? Math.max(40, Math.ceil(badgeM.w + 14)) : 0;
  const badgeH = badge ? 19 : 0;
  const headerH = (labelText || badge) ? 46 : 24;

  let x = raw.x, y = raw.y, width = raw.width, height = raw.height;
  if (members.length) {
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const m of members) {
      x0 = Math.min(x0, m.x);
      y0 = Math.min(y0, m.y);
      x1 = Math.max(x1, m.x + m.width);
      y1 = Math.max(y1, m.y + m.height);
    }
    const padX = 34, padBottom = 30;
    x = x0 - padX;
    y = y0 - headerH;
    width = Math.max(x1 - x0 + padX * 2, labelM.w + (badge ? badgeW + 18 : 0) + 40);
    height = y1 - y0 + headerH + padBottom;
  }
  if (x == null || y == null || width == null || height == null) return [];

  const memberIds = new Set(members.map((m) => m.id));
  zoneMembers.set(nsId, { memberIds, rect: { x, y, w: width, h: height } });

  const out = [{
    type: "rectangle",
    id: nsId,
    x,
    y,
    width,
    height,
    strokeColor: raw.strokeColor ?? theme.zoneStroke,
    backgroundColor: raw.backgroundColor ?? theme.zoneFill,
    fillStyle: FILL_STYLES.has(raw.fillStyle) ? raw.fillStyle : "solid",
    strokeStyle: raw.strokeStyle ?? "dashed",
    strokeWidth: raw.strokeWidth ?? 1.25,
    roughness: 0.75,
    opacity: 85,
    roundness: { type: 3 },
  }];
  if (labelText) {
    const lid = `${nsId}:zlbl`;
    partOwner.set(lid, nsId);
    out.push({
      type: "text", id: lid, x: x + 16, y: y + 13,
      text: labelText, fontSize: 14, fontFamily: FONT,
      strokeColor: theme.zoneText,
    });
  }
  if (badge) {
    const bx = x + (labelText ? 16 + labelM.w + 12 : 16);
    const by = y + 12;
    const bid = `${nsId}:zbdg`, btid = `${nsId}:zbdgt`;
    partOwner.set(bid, nsId);
    partOwner.set(btid, nsId);
    out.push({
      type: "rectangle", id: bid, x: bx, y: by, width: badgeW, height: badgeH,
      strokeColor: theme.zoneStroke, backgroundColor: theme.badgeFill,
      fillStyle: "solid", strokeWidth: 1, roughness: 0.5, roundness: { type: 3 },
    });
    out.push({
      type: "text", id: btid, x: bx + (badgeW - badgeM.w) / 2, y: by + (badgeH - badgeM.h) / 2,
      text: badge, fontSize: 10, fontFamily: FONT, strokeColor: theme.badgeText,
    });
  }
  return out;
}

// Turn Rook's element list into Excalidraw elements, in slide space.
function build(n, title, list) {
  const ns = (id) => `s${n}-${id}`;
  const partOwner = new Map();
  const zoneMembers = new Map();
  const rawZones = [];
  const nodes = [];
  const arrows = [];
  let seq = 0;

  for (const raw of list) {
    if (!raw || typeof raw !== "object" || typeof raw.type !== "string") continue;
    const id = ns(raw.id ?? `#${seq++}`);
    if (raw.type === "zone") {
      rawZones.push({ raw, id });
    } else if (isLinear(raw.type)) {
      const startId = raw.from != null ? ns(raw.from) : (raw.start?.id != null ? ns(raw.start.id) : null);
      const endId = raw.to != null ? ns(raw.to) : (raw.end?.id != null ? ns(raw.end.id) : null);
      const labelText = typeof raw.label === "string"
        ? raw.label.trim()
        : (raw.label && typeof raw.label === "object" ? String(raw.label.text ?? "").trim() : "");
      const labelSize = (raw.label && typeof raw.label === "object" ? raw.label.fontSize : null) ?? 15;
      arrows.push({ raw, id, startId, endId, labelText, labelSize });
    } else {
      nodes.push(measureNode(raw, id, seq++));
    }
  }

  // Auto-place any nodes that omitted x or y in a clean left-to-right row.
  let flowX = 0;
  for (let idx = 0; idx < nodes.length; idx++) {
    const node = nodes[idx];
    if (node.x == null || node.y == null) {
      node.x ??= flowX;
      node.y ??= -node.height / 2;
      // Leave extra room if an arrow leaves this node with a long label.
      const outArrow = arrows.find((a) => a.startId === node.id && a.labelText);
      const gap = outArrow ? Math.max(FLOW_GAP, measure(outArrow.labelText, outArrow.labelSize).w + 68) : FLOW_GAP;
      flowX = node.x + node.width + gap;
    } else {
      flowX = Math.max(flowX, node.x + node.width + FLOW_GAP);
    }
  }

  // Gentle collision separation + labeled-arrow spacing clearance.
  resolveCollisions(nodes, arrows);

  const byId = new Map(nodes.map((nd) => [nd.id, nd]));
  const skeleton = [];

  // 1. Background zones first so cards and arrows paint cleanly over them.
  for (const z of rawZones) {
    skeleton.push(...emitZone(z.raw, z.id, byId, partOwner, zoneMembers));
  }

  // 2. Cards, shapes, and callout text.
  for (const node of nodes) {
    skeleton.push(...emitNode(node, partOwner));
  }

  // 3. Arrows and lines: detect parallel/bidirectional pairs and bow them smoothly apart.
  const pairGroups = new Map();
  for (const ar of arrows) {
    if (!ar.startId || !ar.endId || ar.startId === ar.endId) continue;
    const key = ar.startId < ar.endId ? `${ar.startId}|${ar.endId}` : `${ar.endId}|${ar.startId}`;
    if (!pairGroups.has(key)) pairGroups.set(key, []);
    pairGroups.get(key).push(ar);
  }

  for (const ar of arrows) {
    const raw = ar.raw;
    const theme = raw.color ? themeFor(raw.color) : null;
    const el = {
      type: raw.type,
      id: ar.id,
      x: raw.x ?? 0,
      y: raw.y ?? 0,
      fontFamily: FONT,
      roughness: raw.roughness ?? 1,
      strokeWidth: raw.strokeWidth ?? 1.6,
      strokeStyle: raw.strokeStyle ?? "solid",
      strokeColor: raw.strokeColor ?? (theme ? theme.stroke : ARROW),
      roundness: raw.roundness !== undefined ? raw.roundness : { type: 2 },
    };
    if (ar.startId) el.start = { ...(raw.start || {}), id: ar.startId };
    if (ar.endId) el.end = { ...(raw.end || {}), id: ar.endId };
    if (raw.points) el.points = raw.points;
    if (raw.startArrowhead !== undefined) el.startArrowhead = raw.startArrowhead;
    if (raw.endArrowhead !== undefined) el.endArrowhead = raw.endArrowhead;
    if (ar.labelText) {
      const lbl = raw.label && typeof raw.label === "object" ? raw.label : {};
      el.label = { fontFamily: FONT, fontSize: ar.labelSize, strokeColor: theme ? theme.text : ARROW_TEXT, ...lbl, text: ar.labelText };
    }

    const a = byId.get(ar.startId), b = byId.get(ar.endId);
    if (a && b && a !== b && !el.points && !(raw.start && "x" in raw.start) && !(raw.end && "x" in raw.end)) {
      const ca = [a.x + a.width / 2, a.y + a.height / 2];
      const cb = [b.x + b.width / 2, b.y + b.height / 2];
      const d = [cb[0] - ca[0], cb[1] - ca[1]];
      const len = Math.hypot(d[0], d[1]) || 1;
      const ta = edge(a, d) + 8 / len;
      const tb = edge(b, d) + 8 / len;
      el.x = ca[0] + d[0] * ta;
      el.y = ca[1] + d[1] * ta;
      const ex = d[0] * Math.max(0.05, 1 - ta - tb);
      const ey = d[1] * Math.max(0.05, 1 - ta - tb);

      const pairKey = ar.startId < ar.endId ? `${ar.startId}|${ar.endId}` : `${ar.endId}|${ar.startId}`;
      const siblings = pairGroups.get(pairKey) || [ar];
      let bow = 0;
      if (typeof raw.curve === "number") {
        bow = raw.curve;
      } else if (raw.curved === true) {
        bow = 42;
      } else if (siblings.length > 1) {
        const idx = siblings.indexOf(ar);
        const slot = idx - (siblings.length - 1) / 2;
        const flip = ar.startId < ar.endId ? 1 : -1;
        bow = slot * 46 * flip;
      }

      if (Math.abs(bow) > 1) {
        const nx = -d[1] / len, ny = d[0] / len;
        el.points = [[0, 0], [ex / 2 + nx * bow, ey / 2 + ny * bow], [ex, ey]];
      } else {
        el.points = [[0, 0], [ex, ey]];
      }
    }
    skeleton.push(el);
  }

  let els;
  try {
    els = convertToExcalidrawElements(skeleton, { regenerateIds: false });
  } catch (err) {
    // One bad element should not lose the slide: keep the ones that convert alone.
    console.warn("draw: slide", n, err);
    els = skeleton.flatMap((s) => { try { return convertToExcalidrawElements([s], { regenerateIds: false }); } catch { return []; } });
  }
  const box = bounds(els);
  const titleEl = convertToExcalidrawElements([{
    type: "text", id: `s${n}:title`, x: box.x, y: box.y - 88,
    text: String(title ?? ""), fontSize: 34, fontFamily: FONT, strokeColor: ACCENT, roughness: 1,
  }], { regenerateIds: false });
  els = title ? [...titleEl, ...els] : els;
  const all = bounds(els);
  // Shift zone rects into normalized slide space so paint() and inspectSlide() share one coordinate frame.
  for (const z of zoneMembers.values()) {
    z.rect.x -= all.x;
    z.rect.y -= all.y;
  }
  const base = els.map((e) => ({ ...e, x: e.x - all.x, y: e.y - all.y }));
  const diag = inspectSlide(all, nodes, arrows, zoneMembers, byId);
  return {
    base,
    width: all.w,
    height: all.h,
    partOwner,
    zoneMembers,
    diag,
  };
}

// Compute deterministic layout & geometry diagnostics for draft_slide verification.
function inspectSlide(all, nodes, arrows, zoneMembers, byId) {
  const shapes = nodes.filter((nd) => nd.kind === "shape");
  const cardOverlaps = [];
  for (let i = 0; i < shapes.length; i++) {
    for (let j = i + 1; j < shapes.length; j++) {
      const a = shapes[i], b = shapes[j];
      const ox = Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x);
      const oy = Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y);
      if (ox > 1 && oy > 1) cardOverlaps.push([a.rawId, b.rawId]);
    }
  }
  const zoneEntries = [...zoneMembers.entries()];
  const zoneOverlaps = [];
  for (let i = 0; i < zoneEntries.length; i++) {
    for (let j = i + 1; j < zoneEntries.length; j++) {
      const [idA, zA] = zoneEntries[i], [idB, zB] = zoneEntries[j];
      const a = zA.rect, b = zB.rect;
      const ox = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x);
      const oy = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
      if (ox > 1 && oy > 1) zoneOverlaps.push([idA.replace(/^s\d+-/, ""), idB.replace(/^s\d+-/, "")]);
    }
  }
  const tightArrows = [];
  for (const ar of arrows) {
    if (!ar.labelText) continue;
    const a = byId.get(ar.startId), b = byId.get(ar.endId);
    if (!a || !b || a === b) continue;
    const d = [(b.x + b.width / 2) - (a.x + a.width / 2), (b.y + b.height / 2) - (a.y + a.height / 2)];
    const len = Math.hypot(d[0], d[1]) || 1;
    const span = len * Math.max(0, 1 - edge(a, d) - edge(b, d));
    const lm = measure(ar.labelText, ar.labelSize);
    const need = Math.abs(d[0]) >= Math.abs(d[1]) ? lm.w + 24 : lm.h + 24;
    if (span < need) tightArrows.push(`${a.rawId}->${b.rawId} (${ar.labelText})`);
  }
  const diamondWarnings = shapes
    .filter((s) => s.type === "diamond" && (s.subtitle || s.badge))
    .map((s) => s.rawId);
  return {
    size: { w: Math.round(all.w), h: Math.round(all.h) },
    aspectRatio: Number((all.w / (all.h || 1)).toFixed(2)),
    nodeCount: shapes.length,
    zoneCount: zoneEntries.length,
    arrowCount: arrows.length,
    cardOverlaps,
    zoneOverlaps,
    tightArrows,
    diamondWarnings,
  };
}

// Fraction of the centre-to-centre vector d that lies inside shape s.
function edge(s, d) {
  const t = s.type || s.raw?.type;
  const x = Math.abs(d[0]) / (s.width / 2 || 1), y = Math.abs(d[1]) / (s.height / 2 || 1);
  const k = t === "ellipse" ? Math.hypot(x, y) : t === "diamond" ? x + y : Math.max(x, y);
  return k ? 1 / k : 0;
}

function bounds(els) {
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const e of els) {
    const xs = e.points ? e.points.map((p) => e.x + p[0]) : [e.x, e.x + e.width];
    const ys = e.points ? e.points.map((p) => e.y + p[1]) : [e.y, e.y + e.height];
    x0 = Math.min(x0, ...xs); x1 = Math.max(x1, ...xs);
    y0 = Math.min(y0, ...ys); y1 = Math.max(y1, ...ys);
  }
  return els.length ? { x: x0, y: y0, w: x1 - x0, h: y1 - y0 } : { x: 0, y: 0, w: 0, h: 0 };
}

// Draw one slide's elements at its place with its voice-synced highlight state.
function paint(s) {
  const lit = s.lit;
  const on = new Set();
  const warmZones = new Set();
  const partOwner = s.partOwner || new Map();
  const zoneMembers = s.zoneMembers || new Map();

  if (lit) {
    for (const e of s.base) {
      if (lit.has(e.id) || e.id.endsWith(":title")) on.add(e.id);
    }
    // Keep zones softly framed whenever any member (or contained card) is lit.
    for (const [zid, info] of zoneMembers) {
      for (const id of lit) {
        if (info.memberIds.has(id)) { warmZones.add(zid); break; }
      }
      if (!warmZones.has(zid)) {
        for (const e of s.base) {
          if (!lit.has(e.id)) continue;
          const cx = e.x + (e.width || 0) / 2, cy = e.y + (e.height || 0) / 2;
          const r = info.rect;
          if (cx >= r.x && cx <= r.x + r.w && cy >= r.y && cy <= r.y + r.h) {
            warmZones.add(zid);
            break;
          }
        }
      }
    }
    // Light all arrows touching a lit card.
    for (const e of s.base) {
      const ends = [e.startBinding?.elementId, e.endBinding?.elementId];
      if (isLinear(e.type) && ends.some((id) => on.has(id))) on.add(e.id);
    }
    // Light all inner parts of lit cards (icons, titles, subtitles, badges, hero halo) and bound text.
    for (const e of s.base) {
      const owner = partOwner.get(e.id);
      if ((owner && on.has(owner)) || (e.containerId && on.has(e.containerId))) on.add(e.id);
    }
  }

  s.out = s.base.map((e) => {
    const o = { ...e, x: e.x + s.dx, version: e.version + 1, versionNonce: (Math.random() * 2 ** 31) | 0 };
    if (!lit) return o;
    const owner = partOwner.get(e.id);
    if (zoneMembers.has(e.id) || (owner && zoneMembers.has(owner))) {
      const zid = zoneMembers.has(e.id) ? e.id : owner;
      const baseOp = e.opacity ?? 100;
      return { ...o, opacity: warmZones.has(zid) ? Math.min(baseOp, 75) : 20 };
    }
    if (!on.has(e.id)) {
      const baseOp = e.opacity ?? 100;
      return { ...o, opacity: Math.min(baseOp, e.id.endsWith(":halo") ? 10 : DIM) };
    }
    if (lit.has(e.id) && e.type !== "text") o.strokeWidth = e.strokeWidth + 1;
    if (e.id.endsWith(":halo")) o.opacity = 58;
    if (isLinear(e.type) && e.strokeColor === ARROW) o.strokeColor = ACCENT;
    if (!isLinear(e.type) && e.type !== "text" && e.strokeColor === INK.stroke) o.strokeColor = ACCENT;
    return o;
  });
}

function sync() {
  const order = [...slides.keys()].sort((a, b) => a - b);
  api.updateScene({ elements: order.flatMap((n) => slides.get(n).out), captureUpdate: "NEVER" });
}

// Resolves after the next frame, Excalidraw's canvas draw included.
const frame = () => new Promise((r) => requestAnimationFrame(() => setTimeout(r, 0)));

// Viewport dimensions of the Excalidraw canvas container (tracks Hyprland floating resize accurately).
function viewportSize() {
  const app = document.getElementById("app");
  const r = app && app.getBoundingClientRect ? app.getBoundingClientRect() : null;
  return {
    vw: (r && r.width > 10 ? r.width : innerWidth) || 1280,
    vh: (r && r.height > 10 ? r.height : innerHeight) || 732,
  };
}

// Compute exact Excalidraw camera state (scrollX, scrollY, zoom) that centres elements dead-center in viewport.
function centerCamera(els) {
  const b = bounds(els);
  const { vw, vh } = viewportSize();
  const zoom = Math.max(0.15, Math.min(MAX_ZOOM, Math.min((vw * 0.86) / (b.w || 1), (vh * 0.84) / (b.h || 1))));
  const scrollX = vw / (2 * zoom) - (b.x + b.w / 2);
  const scrollY = vh / (2 * zoom) - (b.y + b.h / 2);
  return { b, vw, vh, zoom, scrollX, scrollY };
}

let settleTimer = null;
function show(n, animate) {
  const s = slides.get(n);
  if (!s || !s.out?.length) return;
  shown = n;
  clearTimeout(settleTimer);
  const { b, vw, vh, zoom, scrollX, scrollY } = centerCamera(s.out);
  if (!animate || reducedMotion.matches) {
    api.updateScene({ appState: { scrollX, scrollY, zoom: { value: zoom } }, captureUpdate: "NEVER" });
    return;
  }
  const fit = Math.min(vw / (b.w || 1), vh / (b.h || 1)) * 0.84;
  const factor = Math.max(0.1, 0.84 * Math.min(1, MAX_ZOOM / fit));
  api.scrollToContent(s.out, { fitToViewport: true, viewportZoomFactor: factor, animate: true, duration: 550 });
  // Snap dead-center once the glide finishes so scrollToContent never leaves a slight horizontal bias.
  settleTimer = setTimeout(() => { if (shown === n) show(n, false); }, 610);
}

// Re-center the visible slide automatically when Hyprland finishes mapping/resizing the floating app window.
let resizeTimer = null;
const recenterOnResize = () => {
  if (!shown || previewMode) return;
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => { if (shown) show(shown, false); }, 50);
};
if (typeof addEventListener === "function") addEventListener("resize", recenterOnResize);
if (typeof ResizeObserver === "function") {
  ready.then(() => {
    const app = document.getElementById("app");
    if (app && !previewMode) new ResizeObserver(recenterOnResize).observe(app);
  });
}

// Capture the rendered Excalidraw canvases as a PNG data URL on the viewer's exact dark background.
function capturePng() {
  const bg = getComputedStyle(document.documentElement).getPropertyValue("--draw-bg").trim() || "#0c0b0a";
  const canvases = [...document.querySelectorAll(".excalidraw canvas")].filter((c) => c.width > 0 && c.height > 0);
  const { vw, vh } = viewportSize();
  const outW = Math.min(1280, Math.max(320, Math.round(vw)));
  const outH = Math.min(760, Math.max(240, Math.round(vh)));
  const out = document.createElement("canvas");
  out.width = outW;
  out.height = outH;
  const ctx = out.getContext("2d");
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, outW, outH);
  for (const c of canvases) {
    try { ctx.drawImage(c, 0, 0, outW, outH); } catch {}
  }
  return out.toDataURL("image/png").replace(/^data:image\/png;base64,/, "");
}

const params = new URLSearchParams(location.search);
const demo = params.has("demo");
const previewMode = params.get("preview") === "1";

async function handle(cmd) {
  await ready;
  if (!cmd || typeof cmd !== "object") return;
  if (cmd.op === "preview") {
    if (!previewMode || !cmd.req || !Array.isArray(cmd.elements)) return;
    const n = Number(cmd.n) || 1;
    const built = build(n, cmd.title, cmd.elements);
    const cam = centerCamera(built.base);
    api.updateScene({
      elements: built.base,
      appState: { scrollX: cam.scrollX, scrollY: cam.scrollY, zoom: { value: cam.zoom } },
      captureUpdate: "NEVER",
    });
    await frame();
    await frame();
    const png = capturePng();
    const diag = { ...built.diag, centered: true, viewport: { w: Math.round(cam.vw), h: Math.round(cam.vh) } };
    fetch("preview" + location.search, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ req: cmd.req, png, diag }),
    }).catch((err) => console.warn("draw preview post:", err));
    return;
  }
  if (previewMode) return;
  const n = Number(cmd.n);
  if (cmd.op === "reset") {
    slides.clear();
    shown = 0;
    api.updateScene({ elements: [], captureUpdate: "NEVER" });
  } else if (cmd.op === "slide" && n >= 1 && Array.isArray(cmd.elements)) {
    const old = slides.get(n);
    slides.set(n, { ...build(n, cmd.title, cmd.elements), lit: old?.lit ?? null, dx: 0 });
    // Lay slides out left to right; repaint any slide whose place moved.
    let x = 0;
    for (const k of [...slides.keys()].sort((a, b) => a - b)) {
      const s = slides.get(k);
      if (k === n || s.dx !== x) { s.dx = x; paint(s); }
      x += s.width + GAP;
    }
    sync();
    await frame();
    if (!shown || !slides.has(shown)) {
      show(n, false);
      setTimeout(() => { if (shown === n) show(n, false); }, 120);
    }
    await frame();
    if (!demo) fetch("ack" + location.search, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ n }) }).catch(() => {});
  } else if (cmd.op === "show") {
    show(n, true);
  } else if (cmd.op === "light") {
    const s = slides.get(n);
    if (!s) return;
    const ids = Array.isArray(cmd.ids) ? cmd.ids.map((id) => `s${n}-${id}`) : [];
    s.lit = ids.length ? new Set(ids) : null;
    paint(s);
    sync();
  } else if (cmd.op === "close") {
    window.close();
  }
}

// Commands run one at a time, in order.
let queue = Promise.resolve();
const run = (cmd) => (queue = queue.then(() => handle(cmd)).catch((err) => console.warn("draw:", err)));
window.rookDraw = run;

if (demo) {
  playDemo();
} else {
  const connect = () => {
    const es = new EventSource("events" + location.search);
    es.onmessage = (e) => { try { run(JSON.parse(e.data)); } catch {} };
    es.onerror = () => { if (es.readyState === EventSource.CLOSED) setTimeout(connect, 2000); };
  };
  // In preview mode, wait until Excalidraw and Excalifont are ready before opening SSE so Rook knows preview is warm.
  if (previewMode) ready.then(connect);
  else connect();
}

// A scripted three-slide explanation showcasing designed cards, icons, zones, custom iconPath, and voice lighting.
function playDemo() {
  const steps = [
    [300, { op: "reset" }],
    [0, { op: "slide", n: 1, title: "How Rook routes a request", elements: [
      { id: "z-local", type: "zone", label: "Voice Desktop", badge: "LOCAL", color: "gold", members: ["voice", "rook", "watcher", "mailbox"] },
      { id: "voice", type: "rectangle", x: 0, y: 0, label: "Voice Input", subtitle: "Parakeet STT", badge: "LIVE", icon: "mic", color: "green" },
      { id: "rook", type: "rectangle", x: 380, y: 0, label: "Rook Core", subtitle: "Routes intent & speech", badge: "HERO", icon: "rook", color: "gold", emphasis: "hero", fillStyle: "hachure" },
      { id: "watcher", type: "diamond", x: 380, y: 210, label: "Thread Watcher", subtitle: "Polls T3 state", icon: "eye", color: "teal" },
      { id: "mailbox", type: "rectangle", x: 780, y: 210, label: "Mailbox", subtitle: "SQLite decisions", badge: "SQLITE", icon: "inbox", color: "purple" },
      { type: "arrow", from: "voice", to: "rook", label: "transcript" },
      { type: "arrow", from: "rook", to: "watcher", label: "tracks" },
      { type: "arrow", from: "watcher", to: "mailbox", label: "decisions" },
    ] }],
    [1600, { op: "light", n: 1, ids: ["voice"] }],
    [1700, { op: "light", n: 1, ids: ["rook"] }],
    [900, { op: "slide", n: 2, title: "Custom sketch icons & bidirectional sync", elements: [
      { id: "anvil", type: "rectangle", x: 0, y: 0, label: "Forge", subtitle: "Custom iconPath", badge: "SKETCH", color: "gold", fillStyle: "hachure",
        iconPath: "M-9-4H9L6 2H-6ZM-5 2L-7 8H7L5 2M-2-8H2V-4H-2Z" },
      { id: "worker", type: "rectangle", x: 400, y: 0, label: "Worker", subtitle: "Runs isolated checks", badge: "REMOTE", icon: "server", color: "blue" },
      { type: "arrow", from: "anvil", to: "worker", label: "dispatch" },
      { type: "arrow", from: "worker", to: "anvil", label: "report", strokeStyle: "dashed", color: "green" },
    ] }],
    [1200, { op: "light", n: 1, ids: ["watcher", "mailbox"] }],
    [1400, { op: "light", n: 1 }],
    [1400, { op: "show", n: 2 }],
    [1200, { op: "light", n: 2, ids: ["anvil"] }],
    [1500, { op: "light", n: 2, ids: ["worker"] }],
    [1600, { op: "light", n: 2 }],
  ];
  let t = 0;
  for (const [wait, cmd] of steps) setTimeout(() => run(cmd), (t += wait));
}
