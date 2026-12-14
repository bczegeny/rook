// Rook's drawing viewer: a view-only Excalidraw canvas driven by server-sent
// commands (reset, slide, show, light, close). See README.md for the format.
"use strict";

const { React, createRoot, Excalidraw, convertToExcalidrawElements } = window.ExcalidrawLib;

const FONT = 5; // Excalifont, Excalidraw's hand-drawn face
const GAP = 360; // space between slides
const FLOW_GAP = 150; // space between auto-placed elements
const INK = { stroke: "#d6d0c4", fill: "#161513", text: "#ece6da" };
const ARROW = "#8d877c";
const ACCENT = "#e3c48a"; // champagne: titles and highlights
const PALETTE = {
  gold: ["#e3c48a", "#2a2316"],
  blue: ["#8db6e6", "#16202c"],
  green: ["#91cfa2", "#15251d"],
  red: ["#eb918a", "#2c1918"],
  purple: ["#bba6ec", "#211c30"],
  grey: ["#a29d94", "#1a1918"],
};
const DIM = 30; // opacity of the unlit part of a slide: it recedes, and its labels stay readable
const MAX_ZOOM = 1.3; // camera zoom ceiling: thicker lines than this look heavy
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");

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

// n -> { base: elements in slide space, out: elements on the canvas, dx, width, lit }
const slides = new Map();
let shown = 0;

const measure = (() => {
  const ctx = document.createElement("canvas").getContext("2d");
  return (text, size) => {
    ctx.font = `${size}px Excalifont`;
    const lines = String(text).split("\n");
    return { w: Math.max(...lines.map((l) => ctx.measureText(l).width)), h: lines.length * size * 1.25 };
  };
})();

const isLinear = (t) => t === "arrow" || t === "line";

// Turn Rook's short element list into Excalidraw elements, in slide space.
function build(n, title, list) {
  const ns = (id) => `s${n}-${id}`;
  const skeleton = [];
  let flowX = 0;
  for (const raw of list) {
    if (!raw || typeof raw !== "object" || typeof raw.type !== "string") continue;
    const el = { ...raw };
    const [stroke, fill] = PALETTE[el.color] || [];
    delete el.color;
    el.id = ns(el.id ?? `#${skeleton.length}`);
    if (typeof el.label === "string") el.label = { text: el.label };
    if (el.label && typeof el.label === "object") {
      el.label = { fontFamily: FONT, fontSize: 20, strokeColor: INK.text, ...el.label };
    }
    if (isLinear(el.type)) {
      if (el.from != null && !el.start) el.start = { id: el.from };
      if (el.to != null && !el.end) el.end = { id: el.to };
      delete el.from;
      delete el.to;
      for (const k of ["start", "end"]) {
        if (el[k]?.id != null) el[k] = { ...el[k], id: ns(el[k].id) };
      }
      Object.assign(el, { strokeColor: el.strokeColor ?? stroke ?? ARROW, x: el.x ?? 0, y: el.y ?? 0 });
      if (el.label) el.label.fontSize = raw.label?.fontSize ?? 16;
    } else if (el.type === "text") {
      el.text = String(el.text ?? el.label?.text ?? ""); // Rook's prompt gives every shape a label
      delete el.label;
      el.fontSize ??= 20;
      el.strokeColor ??= stroke ?? INK.text;
    } else {
      const t = el.label ? measure(el.label.text, el.label.fontSize) : { w: 60, h: 20 };
      const grow = el.type === "diamond" ? 1.7 : el.type === "ellipse" ? 1.35 : 1;
      el.width ??= Math.max(150, (t.w + 52) * grow);
      el.height ??= Math.max(70, (t.h + 40) * grow);
      el.strokeColor ??= stroke ?? INK.stroke;
      el.backgroundColor ??= fill ?? INK.fill;
    }
    if (!isLinear(el.type) && (el.x == null || el.y == null)) {
      const t = measure(el.text ?? "", el.fontSize ?? 20);
      const w = el.width ?? t.w;
      el.x ??= flowX;
      el.y ??= -(el.height ?? t.h) / 2; // centres share one line
      flowX = el.x + w + FLOW_GAP;
    } else if (!isLinear(el.type)) {
      flowX = Math.max(flowX, el.x + (el.width ?? 0) + FLOW_GAP);
    }
    skeleton.push({ fontFamily: FONT, roughness: 1, strokeWidth: 1.5, fillStyle: "solid", roundness: el.type === "rectangle" ? { type: 3 } : null, ...el });
  }
  // Route each bound arrow from edge to edge unless Rook gave its own geometry.
  const byId = new Map(skeleton.map((s) => [s.id, s]));
  for (const el of skeleton) {
    const a = byId.get(el.start?.id), b = byId.get(el.end?.id);
    if (!isLinear(el.type) || !a || !b || el.points || "x" in el.start || "x" in el.end) continue;
    const ca = [a.x + a.width / 2, a.y + a.height / 2], cb = [b.x + b.width / 2, b.y + b.height / 2];
    const d = [cb[0] - ca[0], cb[1] - ca[1]], len = Math.hypot(...d) || 1;
    const ta = edge(a, d) + 10 / len, tb = edge(b, d) + 10 / len;
    el.x = ca[0] + d[0] * ta;
    el.y = ca[1] + d[1] * ta;
    el.points = [[0, 0], [d[0] * (1 - ta - tb), d[1] * (1 - ta - tb)]];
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
  const titleEl = convertToExcalidrawElements([{ type: "text", id: `s${n}:title`, x: box.x, y: box.y - 92, text: String(title ?? ""), fontSize: 34, fontFamily: FONT, strokeColor: ACCENT, roughness: 1 }], { regenerateIds: false });
  els = title ? [...titleEl, ...els] : els;
  const all = bounds(els);
  // Normalise to slide space: top-left of the slide at 0,0.
  return { base: els.map((e) => ({ ...e, x: e.x - all.x, y: e.y - all.y })), width: all.w };
}

// Fraction of the centre-to-centre vector d that lies inside shape s.
function edge(s, d) {
  const x = Math.abs(d[0]) / (s.width / 2 || 1), y = Math.abs(d[1]) / (s.height / 2 || 1);
  const k = s.type === "ellipse" ? Math.hypot(x, y) : s.type === "diamond" ? x + y : Math.max(x, y);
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

// Draw one slide's elements at its place with its highlight state.
function paint(s) {
  const lit = s.lit;
  const on = new Set();
  if (lit) {
    for (const e of s.base) if (lit.has(e.id) || e.id.endsWith(":title")) on.add(e.id);
    for (const e of s.base) {
      const ends = [e.startBinding?.elementId, e.endBinding?.elementId];
      if (isLinear(e.type) && ends.some((id) => on.has(id))) on.add(e.id);
    }
    for (const e of s.base) if (e.containerId && on.has(e.containerId)) on.add(e.id);
  }
  s.out = s.base.map((e) => {
    const o = { ...e, x: e.x + s.dx, version: e.version + 1, versionNonce: (Math.random() * 2 ** 31) | 0 };
    if (!lit) return o;
    if (!on.has(e.id)) return { ...o, opacity: DIM };
    if (lit.has(e.id) && e.type !== "text") o.strokeWidth = e.strokeWidth + 1;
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

function show(n, animate) {
  const s = slides.get(n);
  if (!s) return;
  shown = n;
  // Fit with a margin, but never past MAX_ZOOM, so a small slide keeps fine lines.
  const b = bounds(s.out);
  const fit = Math.min(innerWidth / (b.w || 1), innerHeight / (b.h || 1)) * 0.8;
  const factor = Math.max(0.1, 0.8 * Math.min(1, MAX_ZOOM / fit));
  api.scrollToContent(s.out, { fitToViewport: true, viewportZoomFactor: factor, animate: animate && !reducedMotion.matches, duration: 600 });
}

async function handle(cmd) {
  await ready;
  if (!cmd || typeof cmd !== "object") return;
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
    if (!shown || !slides.has(shown)) show(n, false);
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

const demo = new URLSearchParams(location.search).has("demo");
if (demo) {
  playDemo();
} else {
  const connect = () => {
    const es = new EventSource("events" + location.search);
    es.onmessage = (e) => { try { run(JSON.parse(e.data)); } catch {} };
    es.onerror = () => { if (es.readyState === EventSource.CLOSED) setTimeout(connect, 2000); };
  };
  connect();
}

// A scripted three-slide explanation through the same handler, as Rook would send it.
function playDemo() {
  const steps = [
    [300, { op: "reset" }],
    [0, { op: "slide", n: 1, title: "How a request flows", elements: [
      { id: "app", type: "rectangle", x: 0, y: 0, label: "App" },
      { id: "api", type: "diamond", x: 300, y: -28, label: "API", color: "gold" },
      { id: "db", type: "ellipse", x: 620, y: -6, label: "Database" },
      { type: "arrow", from: "app", to: "api", label: "request" },
      { type: "arrow", from: "api", to: "db", label: "query" },
      { type: "text", x: 0, y: 150, text: "Each call is signed and checked" },
    ] }],
    [1600, { op: "light", n: 1, ids: ["app"] }],
    [1700, { op: "light", n: 1, ids: ["api"] }],
    [900, { op: "slide", n: 2, title: "Signing a call", elements: [
      { id: "key", type: "rectangle", label: "Secret key", color: "purple" },
      { id: "sig", type: "rectangle", label: "Signature" },
      { id: "check", type: "diamond", label: "Valid?", color: "gold" },
      { type: "arrow", from: "key", to: "sig", label: "HMAC" },
      { type: "arrow", from: "sig", to: "check" },
    ] }],
    [900, { op: "light", n: 1, ids: ["db"] }],
    [1200, { op: "slide", n: 3, title: "Why it stays fast", elements: [
      { id: "req", type: "rectangle", x: 0, y: 60, label: "Request" },
      { id: "cache", type: "rectangle", x: 300, y: 0, label: "Cache", color: "green" },
      { id: "db", type: "ellipse", x: 300, y: 150, label: "Database", color: "grey" },
      { type: "arrow", from: "req", to: "cache", label: "hit" },
      { type: "arrow", from: "req", to: "db", label: "miss", strokeStyle: "dashed" },
    ] }],
    [900, { op: "light", n: 1 }],
    [1400, { op: "show", n: 2 }],
    [1200, { op: "light", n: 2, ids: ["key"] }],
    [1500, { op: "light", n: 2, ids: ["sig"] }],
    [1500, { op: "light", n: 2, ids: ["check"] }],
    [1600, { op: "show", n: 3 }],
    [1200, { op: "light", n: 3, ids: ["cache"] }],
    [1600, { op: "light", n: 3, ids: ["db"] }],
    [1600, { op: "light", n: 3 }],
  ];
  let t = 0;
  for (const [wait, cmd] of steps) setTimeout(() => run(cmd), (t += wait));
}
