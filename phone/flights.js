// The threads in flight round Rook on the Mac presence page, after the Linux overlay's FlightsState
// (desktop/overlay.py) and its Familiars model (desktop/familiars.py). Each thread is a dust planet on an orbit
// about the resting loop, each running subagent a small moon. A hover on the resting loop unfurls the CRESCENT below
// it. During a send the presence drops and the full ORRERY opens round it: a new thread's planet is born on the
// ellipse in a big bang, and a send to a planet already in flight is thrown into it as a comet. The grains go to
// RookPresence's own WebGL dust (see RookPresence.setLayer), so they glow and bloom as the loop does. Names are HTML
// lines the host page draws from labels.
//
// A finished planet thins in place. The "always" view keeps the crescent open.
"use strict";

const RookFlights = (() => {
  const TAU = 2 * Math.PI;
  const { sin, cos, abs, min, max, exp, hypot, atan2, sqrt, PI } = Math;
  const clamp01 = (p) => (p <= 0 ? 0 : p >= 1 ? 1 : p);
  const smooth = (p) => { const x = clamp01(p); return x * x * (3 - 2 * x); };
  const smoother = (p) => { const x = clamp01(p); return x * x * x * (x * (6 * x - 15) + 10); };
  const easeOut = (p) => 1 - (1 - clamp01(p)) ** 3;

  // desktop/familiars.py, by the same names.
  const ORRERY_SPIN = 0.09, SPIN_EASE = 0.7, INFOLD = 2.0, SWIRL = 7.0, TRAIL = 0.2;
  const ORBIT = 0.052, GLIDE = 1.8, CONDENSE = 1.6, THIN = 1.0, NAME_OUT = 0.25, NAME_GAP = 8;
  const SYSTEM = 2.67, SYSTEM_TALL = 1.92, BARE = 1.95, BARE_TALL = 1.45;
  const HOVER_LIFT = 0.16, HOVER_DIM = 0.45, NAME_LIGHT = 0.9, NAME_MID = 0.85;
  const TRACE = 150, TRAIL_SECONDS = 2.5, TRAIL_MAX = 0.35, SCREEN_GAMMA = 2.2;
  const RIPPLE_TIME = 2.2, RIPPLE_SIGMA = 0.45, RIPPLE_LIFT = 0.6;
  const WAVE_FROM = 0.06, WAVE_TRAVEL = 0.40, WAVE_GRAINS = 480, WAVE_LAG = 0.1, WAVE_LIGHT = 1.85, WAVE_GLOW = 0.9;
  const SHOCK_BODY = 0.45, SHOCK_LINK = 14.0;
  const BANG_SEED = 0.45, BANG_OUT = 0.45, BANG_SPREAD = 0.4, BANG_IN = 0.85;
  const BANG = BANG_SEED + 0.4 * BANG_OUT + BANG_SPREAD + BANG_IN;
  const METAL_BANG_DELAY = 2.43 + 0.4;  // Rust starts the birth after the Genesis charge and wave travel.
  const BANG_REACH = [0.5, 2.4], BANG_LIGHT = 0.95, NEWBORN_NAME = 1.2;
  const RECEIVE_LIFT = 1.2, RECEIVE_TIME = 0.7;
  const THROW_TIME = 0.75, THROW_HELD = THROW_TIME + 5 * RECEIVE_TIME, THROW_HEAD = 2.4, THROW_ORB = 24;
  const THROW_TRAIL = 48, THROW_TAIL = 0.2, THROW_PORT = 9, THROW_SWING = 70;
  const BEAM_TIME = 0.55, BEAM_GAP = 0.4, BEAM_HEAD = 1.6, BEAM_GRAINS = 22, BEAM_LAG = 0.011, BEAM_KNOT = 5;
  const BEAM_BOW = 0.12, BEAM_STREAK = 50;
  const QUIET = 0.8, ASK_BREATH = 2.0, ASK_LOW = 0.55, ASK_HIGH = 1.35;
  const MOON_ORBIT = 2.35, MOON_LAP = 18, MOON_PHASES = [0, 0.2, 0.4, 0.6], MOON_ASPECT = 0.68;
  const MOON_CONDENSE = 0.8, MOON_THIN = 0.8;
  const LIT_PEAK = 1.5, NIGHT_FLOOR = 0.6, RING_FLOOR = 0.65;
  const KEY = (() => { const k = hypot(-0.42, -0.62, 0.66); return [-0.42 / k, -0.62 / k, 0.66 / k]; })();
  // desktop/overlay.py, by the same names.
  const DISPATCH_FORM = 0.30, DISPATCH_STAGGER = 0.09, DISPATCH_TRAVEL = 0.56, DISPATCH_LAND = 0.22;
  const DISPATCH_HOLD = 2.2, DISPATCH_MIN_SHOW = 1.75, DISPATCH_MAX_WAIT = 8.0, DISPATCH_OUT = 0.7;
  const REST_IN = 2.0, REST_OUT = 0.6, VIEW_HOVER_GRACE = 0.8;
  const ORRERY = { name: "orrery", rx: 250, ry: RookPeek.ring_ry(1, 0), size: 15, span: TAU };
  const CRESCENT = { ...ORRERY, name: "crescent", span: PI };
  // The Mac's own numbers. The presence drops this far for a send's orrery, so its far side clears the window's top.
  // Planet grains draw at PLANET_GAIN of the desktop's light, as the Mac's dust renders a row's light a little hotter.
  // A row's streak vector is STREAK times the desktop's, in the Mac shader's px a second.
  const DROP = 96, PLANET_GAIN = 0.55, STREAK = 4;
  const POOL = 4096;  // Grains this layer draws at most (RookPresence's DustGL keeps room for as many).

  const signed = a => atan2(sin(a), cos(a));
  const windowFade = u => smooth(min(u, 1 - u) / 0.075);
  const countScale = n => 1 - 0.3 * clamp01((n - 3) / 9);

  function at(th, out, fit) {
    out[2] = cos(th);
    out[0] = ORRERY.rx * (fit?.scale ?? 1) * sin(th);
    out[1] = (fit ? RookPeek.ring_ry(fit.scale, fit.fy) : ORRERY.ry) * out[2];
    return out;
  }

  function hashId(text) {
    let h = 2166136261;
    for (const byte of new TextEncoder().encode(text)) h = Math.imul(h ^ byte, 16777619);
    h = Math.imul(h ^ (h >>> 16), 0x85ebca6b);
    return (h ^ (h >>> 13)) >>> 0;
  }

  function seeded(h) {
    return () => {
      h = Math.imul(h ^ (h >>> 15), 2246822507);
      h = Math.imul(h ^ (h >>> 13), 3266489909);
      h ^= h >>> 16;
      return (h >>> 0) / 4294967296;
    };
  }

  // The outer shell forms first, then the inner rim and surface dust, then the rings.
  const RIM = 48, SHELL = RIM + 16, INTERIOR = 60, MOON_RIM = 8, MOON_GRAINS = 12;
  function look(id, hue) {
    const seed = hashId(id), phase = seed / 4294967296 * TAU, rnd = seeded(seed);
    const pick = rnd() * 100;
    const ring = pick < 35 && hue !== 2 ? 0 : pick < 70 ? 1 : pick < 85 ? 2 : 3;
    const tilt = (rnd() < 0.5 ? -1 : 1) * (0.24 + 0.44 * rnd());
    const order = [], rings = [];
    for (let j = 0; j < SHELL; j++) order.push(0.25 * j / SHELL);
    for (let j = 0; j < INTERIOR; j++) order.push(0.25 + 0.47 * rnd());
    const rails = ring === 1 ? [[1.7, 36]] : ring === 2 ? [[1.5, 28], [1.94, 32]] : ring === 3 ? [[1.72, 30]] : [];
    for (const [r, n] of rails) for (let k = 0; k < n; k++) {
      const width = ring === 1 ? 0.19 : 0.06;
      rings.push({ r: r + width * (rnd() - 0.5), angle: TAU * k / n });
      order.push(0.75 + 0.25 * k / n);
    }
    return {
      n: order.length, order, rings, halo: ring === 3, family: hue || 1 + Math.floor(3 * phase / TAU),
      phase, tilt, open: 0.22 + 0.26 * rnd(),
      size: 0.92 + 0.16 * rnd(), rhythm: 0.35 + 0.3 * rnd(),
    };
  }

  function moon(parent, id, born) {
    const phase = parent.look.phase + hashId(id) / 4294967296 * TAU;
    // Keep siblings on their orbits while a moon thins away.
    const taken = new Set(parent.moons.map((m) => m.place));
    let place = 0;
    while (taken.has(place)) place++;
    return { id, phase, born, gone: null, place };
  }

  const lit = (face, floor) => LIT_PEAK * (floor + (1 - floor) * smooth((face + 0.2) / 1.1));

  // familiars.family_of and HUES: an agent family's tint, by its model first (Antigravity can run a Claude model),
  // then its agent. 3 is Claude orange, 2 Neon blue, 1 Codex green (the Devs look's hues[k - 1]), and 0
  // Rook's own gold, for Herdr, Pi or anything unknown.
  const HUE_WORDS = [[3, ["claude", "opus", "sonnet", "haiku", "fable"]], [2, ["gemini", "antigravity", "neon"]],
                     [1, ["codex", "gpt", "sol", "o1", "o3", "o4"]]];
  function hueOf(model, agent) {
    for (const name of [model, agent]) {
      const words = new Set(String(name || "").replace(/([a-z0-9])([A-Z])/g, "$1 $2").toLowerCase().split(/[^a-z0-9]+/));
      for (const [hue, list] of HUE_WORDS) if (list.some((w) => words.has(w))) return hue;
      if (words.has("herdr") || words.has("pi")) return 0;
    }
    return 0;
  }
  function create() {
    let fit = null, loopY = -6;
    const rows = new Float32Array(POOL * 6);
    const hues = new Float32Array(POOL);  // Each grain's tint (see hueOf), drawn by RookPresence's DustGL.
    const frame = { rows, hues, count: 0, offsetY: 0 };
    const p3 = [0, 0, 0];
    const bodies = new Map();  // id: body, in arrival order.
    const labels = [];  // This frame's names and the pointed planet's detail line (see names).
    const fl = {
      view: "hover", stage: CRESCENT, known: new Map(), last: null,
      planetColors: false,  // Gold until the owner enables agent colours.
      hoverOn: false, hoverUntil: -Infinity, hovered: null, hoverK: 0, hoverA: 0,
      outP: 0, giveP: 0, out: 0, give: 0, fanK: 0, drop: 0, dropVel: 0,
      closing: false, spin: 0, spinV: 0,  // The view closes; the orrery's pace and its rate (see stepBodies).
      sway: 0, quiet: 0,
      ripples: [], shocks: [], throws: [], beams: [], fan: null, drawable: false, visible: false,
      heldIds: [],  // The sends held for their planet (see send): ids are per call, so the last 64 cover a turn.
      heldLaunches: [],  // Subset of heldIds that launched a new thread (only launches get the Big Bang).
      woken: [],  // Flights a send went to: threads that exist, whose planets never bang.
      turnFire: null,  // When this thinking turn's one genesis wave fires (see send), or null.
    };

    const visible = () => fl.give * fl.out > 0.001;
    const native = () => typeof RookPresence !== "undefined" && RookPresence.stats.metalV2;
    const v3 = () => RookPresence.stats.sceneV3;
    const metalBoxes = [];
    let roster = [], metalOpen = false, metalCrescent = false, metalShowNames = false, metalHover = null, metalColors = null;
    let metalContext = null, snapshot = null, layoutFresh = false, rosterDirty = true;
    let persistentLabels = false;
    const compactLabels = new Map();
    let wakeTimer;
    const returning = new Set();

    function planetEvent(effect, id) {
      if (v3()) return RookPresence.sendCommand({ cmd: "effect", effect, thread_id: id });
      const index = roster.findIndex((p) => p.id === id);
      const cmd = { launch: "bang", complete: "return", send: "throw" }[effect];
      if (index >= 0) RookPresence.sendCommand({ cmd, index });
    }

    function maxLabelWidth() {
      const scale = Math.max(1, (typeof RookPresence !== "undefined" && RookPresence.labelScale?.()) || window.devicePixelRatio || 1);
      return Math.max(60, Math.floor(512 / scale));
    }

    function syncMetalLabels(font = metalContext?.face()) {
      if (!metalShowNames || !font) {
        RookPresence.setLabels([]);
        return;
      }
      RookPresence.setLabels(roster.filter(p => bodies.has(p.id) && bodies.get(p.id).name).map(({ id }) => {
        const b = bodies.get(id);
        return { thread_id: id, text: compactLabels.get(id) ?? b.name, font, hue: fl.planetColors ? b.hue : 0 };
      }));
    }

    // Keep a returning planet in Rust's roster until its last grains reach the loop.
    function metalRoster(now) {
      rosterDirty = false;
      const planets = [];
      const font = metalContext.face();
      const cap = maxLabelWidth();
      for (const b of bodies.values()) {
        if (metalContext.mode === "panel" || planets.length === 16) break;
        const children = b.moons.filter((m) => m.gone === null).slice(0, 6);
        // Include the 6 px CoreText halo padding (3 px each side) plus a small metric cushion so uncrowded
        // titles never trigger Rust's neighbor-clip fade on the right edge.
        const measured = b.name ? Math.ceil(metalContext.measure(b.name, font) * 1.06) + 8 : 0;
        planets.push({ id: b.id, seed: hashId(b.id), size: b.look.size, rhythm: b.look.rhythm,
                       family: b.hue, moons: children.map(() => 0.21), child_ids: children.map(m => m.id),
                       name_half: b.name ? min(measured, cap) / 2 : 0, status: fl.known.get(b.id)?.state ?? "working",
                       ...(!v3() && { seat: b.seat }) });
      }
      const fresh = planets.filter((p) => !roster.some((old) => old.id === p.id) || returning.has(p.id));
      for (const planet of roster) {
        if (bodies.has(planet.id)) continue;
        if (returning.has(planet.id) && planets.length < 16) {
          planets.push(v3() ? { ...planet, status: "landed" } : planet);
        }
      }
      // Rust preserves events by ID. Remove an old return before the same thread wakes.
      if (!v3() && fresh.some((p) => returning.has(p.id))) {
        roster = roster.filter((p) => !returning.has(p.id) || !bodies.has(p.id));
        RookPresence.sendCommand({ cmd: "roster", planets: roster });
      }
      for (const id of returning) if (bodies.has(id) || !planets.some((p) => p.id === id)) returning.delete(id);
      if (JSON.stringify(roster) !== JSON.stringify(planets)) {
        roster = planets;
        RookPresence.sendCommand({ cmd: "roster", planets });
      }
      syncMetalLabels(font);
      if (v3() || !fanAtLoop(now)) return;
      for (const p of fresh) {
        const row = fl.fan.rows.find((r) => r.flight === p.id);
        if (row ? !row.launch : !fl.fan.born || fl.woken.includes(p.id)) continue;
        if (row) row.familiar = true;
        bodies.get(p.id).bangAt = now + METAL_BANG_DELAY;
        planetEvent("launch", p.id);
      }
    }

    function syncMetal(now, ctx = metalContext) {
      if (!native() || !ctx) return;
      if (metalContext?.mode !== ctx.mode) {
        RookPresence.sendCommand({ cmd: "mode", value: ctx.mode });
        rosterDirty = true;
      }
      if (metalContext?.font !== ctx.font) rosterDirty = true;
      metalContext = ctx;
      fl.drawable = ctx.mode !== "panel" && ctx.drawable && fl.view !== "off" && (!ctx.peek || ctx.peek.open && RookPresence.stats.orbitFit);
      if (fl.fan && !ctx.thinking && fl.fan.leftAt === null) fl.fan.leftAt = now;
      if (!ctx.thinking) fl.turnFire = null;
      if (ctx.mode === "panel") {
        resetPanel(now);
        metalBoxes.length = 0;
        snapshot = null;
        returning.clear();
      }
      if (rosterDirty) metalRoster(now);
      const fan = fanAtLoop(now);
      // The GPU sends no coordinates to wake us when a hover expires or the next send is due.
      let next = !fl.hoverOn && fl.hoverUntil > now ? fl.hoverUntil : Infinity;
      if (fan) next = min(next, fl.fan.until);
      const hover = fl.hoverOn || now < fl.hoverUntil;
      const peekAlways = fl.view === "peek" && Boolean(ctx.peek?.open);
      // An orbit that is always out stays out through every state and send, in every theme (FlightsState.step).
      const always = fl.view === "always" || peekAlways;
      const open = fl.drawable && (returning.size > 0 || bodies.size > 0 &&
        (fan || ctx.mode === "companion" || always || ctx.resting && hover));
      // Match Linux familiars.ALWAYS: in "always" view, planets stay visible while names stay hidden until hovered.
      // In "peek" view, Peek Mode keeps both planets and names visible as if hovered.
      const showNames = open && (ctx.mode === "companion" || hover || fan || peekAlways);
      // A new ring shape folds every planet in first, so an always-out orbit keeps its shape through a send.
      const crescent = ctx.mode !== "companion" && ctx.mode !== "panel" && !(fan && !always);
      const persistent = open && peekAlways;
      if (metalOpen !== open || metalCrescent !== crescent || persistentLabels !== persistent) {
        metalOpen = open;
        metalCrescent = crescent;
        persistentLabels = persistent;
        layoutFresh = false;  // Wait for a fresh post-transition layout before firing throws.
        RookPresence.sendCommand({ cmd: "orrery", open, crescent, persistent_labels: persistent });
      }
      if (metalShowNames !== showNames) {
        metalShowNames = showNames;
        syncMetalLabels();
      }
      const drop = ctx.peek || ctx.mode === "panel" || ctx.mode === "companion" ? 0 : open ? (fan ? DROP : 0) : (snapshot?.open ? fl.drop : 0);
      if (fl.drop !== drop) {
        fl.drop = drop;
        if (!ctx.peek) RookPresence.sendCommand({ cmd: "offset_y", value: drop });
        // A bang or pulse selects Genesis/breath even if the host already reported the end of the turn.
        if (!drop && ctx.resting && (snapshot?.form === "send_genesis" || snapshot?.form === "breath")) {
          RookPresence.sendCommand({ cmd: "state", state: "rest" });
        }
      }
      if (metalColors !== fl.planetColors) {
        metalColors = fl.planetColors;
        RookPresence.sendCommand({ cmd: "colors", value: metalColors ? "family" : "gold" });
      }
      const hovered = open && !fan && roster.some((p) => p.id === fl.hovered) ? fl.hovered : null;
      const hit = v3() || !hovered ? hovered : roster.findIndex((p) => p.id === hovered);
      if (metalHover !== hit) {
        metalHover = hit;
        RookPresence.sendCommand(v3() ? { cmd: "hover", thread_id: hit } : { cmd: "hover", index: hit });
      }
      if (fan && open && (v3() || layoutFresh && snapshot?.open === 1 && !snapshot.closing)) {
        for (const row of fl.fan.rows) {
          if (row.thrown || !row.flight || !bodies.has(row.flight) || !roster.some((p) => p.id === row.flight)) continue;
          if (row.launch) {
            const body = bodies.get(row.flight);
            if (!v3() || body.bangAt !== null || row.outcome === "not-landed") continue;
            body.bangAt = now + METAL_BANG_DELAY;
            planetEvent("launch", row.flight);
          } else {
            if (now < fl.fan.t0 + row.begin) {
              next = min(next, fl.fan.t0 + row.begin);
              continue;
            }
            planetEvent("send", row.flight);
          }
          row.familiar = row.thrown = true;
          if (!v3()) break;  // Older engines accept one throw per tick.
        }
      }
      clearTimeout(wakeTimer);
      if (RookPresence.stats.gpuLabels && Number.isFinite(next)) {
        wakeTimer = setTimeout(() => syncMetal(performance.now() / 1000), Math.ceil((next - now) * 1000));
      }
    }

    function metalLayout(layout, now) {
      snapshot = layout;
      layoutFresh = true;
      let changed = false;
      for (const p of layout.planets) {
        const focused = layout.hover >= 0 && layout.hover === p.index;
        const number = p.compact_index && !focused ? String(p.compact_index) : undefined;
        if (compactLabels.get(p.id) === number) continue;
        if (number) compactLabels.set(p.id, number);
        else compactLabels.delete(p.id);
        changed = true;
      }
      for (const id of compactLabels.keys()) {
        if (!layout.planets.some(p => p.id === id)) {
          compactLabels.delete(id);
          changed = true;
        }
      }
      if (returning.size) {
        for (const id of returning) if (!layout.planets.some((p) => p.id === id)) {
          returning.delete(id);
          rosterDirty = true;
        }
      }
      syncMetal(now);
      if (changed && metalShowNames) syncMetalLabels();
      labels.length = metalBoxes.length = 0;
      if (metalContext?.mode === "panel" || metalContext?.peek && !fl.drawable) return;
      const gpuLabels = RookPresence.stats.gpuLabels;
      for (const p of layout.planets) {
        const b = bodies.get(p.id);
        if (!b) continue;
        if (p.label_left !== undefined && p.label_right !== undefined && p.label_top !== undefined) {
          const x = (p.label_left + p.label_right) / 2, y = p.label_top, a = p.label_alpha ?? 0;
          if (!gpuLabels && metalShowNames && b.name && a > 0 && p.label_right > p.label_left) {
            labels.push({ id: b.id, kind: "name", text: compactLabels.get(b.id) ?? b.name, x, y, a, width: p.label_right - p.label_left,
                          hue: fl.planetColors ? b.hue : 0 });
          }
          if (layout.hover === p.index && a > 0) {
            const text = [b.model, flightAge(now - b.since), b.doing].filter(Boolean).join(" · ");
            if (text) labels.push({ id: b.id, kind: "detail", text, x, y: y + (layout.orbit_flip ? -18 : 18), a });
          }
        }
        if (!gpuLabels && layout.open === 1 && !layout.closing && !fl.fan) {
          const r = BARE * p.radius;
          metalBoxes.push([b.id, p.x - r, p.y - r, 2 * r, 2 * r]);
        }
      }
    }

    // A send's fan (DispatchState): its rows and when it ends. Its rows draw nothing on the Mac; they time the
    // send's throws and births and hold the orrery open.
    function fanActive(now) {
      const f = fl.fan;
      if (!f) return false;
      const n = f.rows.length;
      const land = f.t0 + f.lead + DISPATCH_STAGGER * (n - 1) + DISPATCH_TRAVEL + DISPATCH_LAND;
      let end = f.rows.every((r) => r.outcome !== "pending") ? max(land, f.settledAt) + DISPATCH_HOLD
        : f.t0 + DISPATCH_MAX_WAIT;
      if (f.leftAt !== null) end = min(end, max(f.leftAt, land + DISPATCH_MIN_SHOW));
      f.until = end + DISPATCH_OUT;
      if (now < f.until) return true;
      // A planet's big bang still plays on the shown orrery: the fan keeps it open until the planet has formed.
      const banging = (b) => b.bangAt !== null && b.finishAt === null && now < b.bangAt + BANG;
      if (native() ? metalOpen : visible()) {
        for (const b of bodies.values()) if (banging(b)) f.until = max(f.until, b.bangAt + BANG);
        if (now < f.until) return true;
      }
      fl.fan = null;
      return false;
    }
    const fanAtLoop = (now) => fl.drawable && fanActive(now);

    function hold(now) {
      return fanAtLoop(now) ? (fl.fan.born ? "launching" : "sending") : null;
    }

    function normOutcome(val) {
      if (typeof val !== "string") return "pending";
      const s = val.trim().toLowerCase();
      if (s === "failed" || s === "not-landed" || s === "not_landed" || s === "error") return "not-landed";
      if (s === "landed" || s === "unknown" || s === "pending") return s;
      return "pending";
    }

    // lead: seconds until the first strand would leave, as the send form needs to assemble (at least DISPATCH_FORM).
    function send(items, now, lead = DISPATCH_FORM) {
      if (fl.view === "off" || !Array.isArray(items)) return;
      const named = items.some((e) => e && typeof e === "object" && (e.name || e.thread));
      if (!named && fl.fan && fanActive(now)) {
        for (const e of items) {
          const row = e && fl.fan.rows.find((r) => r.id === e.id);
          if (!row) continue;
          if (typeof e.flight === "string" && e.flight) row.flight = e.flight;
          if (typeof e.outcome === "string") {
            const outcome = normOutcome(e.outcome);
            if (outcome !== row.outcome) {
              row.outcome = outcome;
              fl.fan.settledAt = now;
              // A held send that failed, or a launch that settled unknown, has no planet: it is no longer held for one.
              if (row.held && (outcome === "not-landed" || (outcome === "unknown" && !row.flight))) {
                row.familiar = row.held = false;
              }
            }
          }
        }
        return;
      }
      if (!named) return;
      const list = items.filter((e) => e && typeof e === "object" && typeof e.id === "string").slice(0, 32);
      lead = max(DISPATCH_FORM, Number.isFinite(lead) ? lead : 0);
      const wakesIdle = (r) => Boolean(r.flight) && (!bodies.has(r.flight) || bodies.get(r.flight).finishAt !== null)
        && r.outcome !== "not-landed" && r.outcome !== "unknown";
      fl.fan = {
        t0: now, lead, settledAt: now, leftAt: null, born: false,
        rows: list.map((e, k) => {
          const flight = typeof e.flight === "string" && e.flight ? e.flight : null;
          const outcome = normOutcome(e.outcome);
          const row = {
            id: e.id, name: String(e.name || "A thread"), outcome,
            flight, launch: e.launch === true || fl.heldLaunches.includes(e.id),  // Launch or idle-thread wake.
            begin: lead + k * DISPATCH_STAGGER, familiar: false, held: false, thrown: false,
          };
          if (!row.launch && wakesIdle(row)) row.launch = true;
          return row;
        }),
      };
      fl.woken = [...new Set([...fl.woken, ...fl.fan.rows.filter((r) => r.flight && !r.launch).map((r) => r.flight)])]
        .slice(-64);
      // Whether a row starts a planet on screen (a launch, or a send that wakes an idle thread).
      const starts = (r) => !r.flight || !bodies.has(r.flight) || bodies.get(r.flight).finishAt !== null;
      // One wave a turn: new launches and idle-thread wakes get the Big Bang; sends to live planets get pulse + beam.
      fl.fan.born = !(fl.turnFire !== null && now >= fl.turnFire) && fl.fan.rows.some((r) => r.launch);
      if (fl.fan.born) fl.turnFire = fl.fan.t0 + fl.fan.lead;
      if (fl.drawable) {  // A launch or wake shows on its planet alone: held so a repeated list never draws a strand.
        for (const r of fl.fan.rows) {
          if ((starts(r) || fl.heldIds.includes(r.id)) && r.outcome !== "not-landed" && r.outcome !== "unknown") {
            r.familiar = r.held = true;
            if (!fl.heldIds.includes(r.id)) fl.heldIds = [...fl.heldIds, r.id].slice(-64);
            if (r.launch && !fl.heldLaunches.includes(r.id)) fl.heldLaunches = [...fl.heldLaunches, r.id].slice(-64);
          }
        }
      }
    }

    // The genesis wave: due as the send fires while it starts a thread with the view about it.
    function wave(now) {
      const f = fl.fan;
      const fire = f && f.born && fanAtLoop(now) ? f.t0 + f.lead + WAVE_LAG : null;
      if (fl.shocks.some((s) => s > now && s !== fire)) fl.shocks = fl.shocks.filter((s) => s <= now || s === fire);
      if (fire !== null && !fl.shocks.includes(fire)) fl.shocks = [...fl.shocks.filter((s) => fire < s + SHOCK_LINK), fire];
    }

    // A send to a planet in flight: as its strand would leave, the loop throws a comet into that planet.
    function throwSends(now) {
      const f = fanAtLoop(now) && visible() ? fl.fan : null;
      for (const r of f ? f.rows : []) {
        if (r.thrown || r.launch || !r.flight) continue;
        const b = bodies.get(r.flight);
        if (!b || !b.last || b.finishAt !== null || (b.bangAt !== null && now < b.bangAt + BANG)) continue;
        r.familiar = r.thrown = true;
        const t = max(now, f.t0 + r.begin);
        if (!fl.throws.some((th) => th[0] === b.id && th[1] === t)) fl.throws.push([b.id, t]);
      }
      const due = f ? f.rows.filter((r) => r.thrown).map((r) => `${r.flight} ${f.t0 + r.begin}`) : [];
      fl.throws = fl.throws.filter((th) => th[1] <= now || due.includes(`${th[0]} ${th[1]}`));
    }

    function orbitAngle(x, y) {
      return atan2(y / fl.stage.ry, x / fl.stage.rx);
    }

    // A new body takes the middle of the widest gap between the seats in use, or the front of the orbit. When that
    // leaves two seats too close, every seat glides to an even share, keeping its order.
    function add(f, now) {
      const live = [...bodies.values()].filter((b) => b.finishAt === null);
      let seat = 0;
      if (live.length) {
        const seats = live.map((b) => ((b.seat % TAU) + TAU) % TAU).sort((a, b) => a - b);
        let best = -1;
        seats.forEach((s, k) => {
          const gap = (k + 1 < seats.length ? seats[k + 1] : seats[0] + TAU) - s;
          if (gap > best) [best, seat] = [gap, s + gap / 2];
        });
        if (best / 2 < 0.45) {
          const wrap = (a) => ((a % TAU) + TAU) % TAU;
          live.sort((a, b) => wrap(a.seat - seat) - wrap(b.seat - seat)).forEach((b, k) => {
            const goal = seat + TAU * (k + 1) / (live.length + 1);
            b.seatFrom = b.theta;
            b.seat = b.theta + wrap(goal - b.theta + PI) - PI;  // The short way round.
            b.seatAt = now;
          });
        }
      }
      const family = hueOf(f.model, f.agent);
      const b = {
        id: f.id, name: f.name, model: f.model || f.agent || "", doing: f.doing !== f.name ? f.doing : null,
        since: f.since ?? now, hue: family,
        look: look(f.id, family), seat, seatFrom: seat, seatAt: -Infinity, theta: seat, born: now, origin: false,
        bangAt: null, finishAt: null, askingAt: null, answeredAt: null, phase: 0, moonT: 0, rate: 1, ask: 0, liftK: 0,
        // On the line as drawn now, at the others' size.
        shrink: live.length ? live[0].shrink : 1, nameA: 0, behind: 0, last: null, low: 0, moons: [],
      };
      for (const c of f.children) {
        b.moons.push(moon(b, c.id, now - MOON_CONDENSE));
      }
      if (f.state === "asking") b.askingAt = now;
      bodies.set(f.id, b);
      return b;
    }

    // Its new planet is born at its seat in a big bang: a point of light swells, bursts on the orbit's line and falls
    // back onto its rails. With a genesis wave it bursts as the wave meets the orbit. Its name waits until it formed.
    function bang(b, when) {
      b.seatFrom = b.theta = b.seat;
      b.seatAt = -Infinity;
      if (fl.shocks.length) when = max(when, max(...fl.shocks) + WAVE_TRAVEL);
      b.origin = true;
      b.bangAt = when;
      b.born = when + BANG - CONDENSE;
      b.nameA = 0;
      at(b.angle ?? b.seat, p3, fit);
      fl.ripples.push([orbitAngle(p3[0], p3[1]), when + BANG_SEED]);
    }

    function born(f, now) {
      if (!visible() && !fanAtLoop(now)) return add(f, now);  // Unseen, it simply takes its seat.
      wave(now);  // Its send's wave is due before its bang is timed to it.
      const when = now + (1 - fl.outP) * DISPATCH_TRAVEL;  // Not before the view has opened and its line is whole.
      const row = fanAtLoop(now) ? fl.fan.rows.find((r) => r.flight === f.id) : null;
      const b = add(f, now);
      b.origin = true;  // Born on screen: it condenses at its own seat.
      if (row) {
        row.familiar = true;
        if (row.launch) bang(b, when);
      } else if (!fl.woken.includes(f.id) && fl.shocks.some((s) => now - s < SHOCK_LINK)) {  // A launch burst for it.
        bang(b, when);
      }
      return b;
    }

    function finish(b, now) {
      if (fl.hovered === b.id) fl.hovered = null;
      if (native() && (metalOpen || v3() && snapshot?.open > 0)) {
        if (roster.some((p) => p.id === b.id)) {
          planetEvent("complete", b.id);
          returning.add(b.id);
        }
      }
      if (!visible()) {
        bodies.delete(b.id);
        return;
      }
      const live = b.moons.filter((m) => m.gone === null);
      live.forEach((m, k) => { m.gone = now + 0.1 * k; });
      b.finishAt = now + (live.length ? 0.5 : 0);
      if (b.last) fl.ripples.push([orbitAngle(b.last[0], b.last[1]), b.finishAt + 0.3]);
    }

    function cleanFlights(items, now) {
      const out = [], seen = new Set();
      const wall = Date.now() / 1000;  // Rook sends Unix seconds. The page clock starts when the page loads.
      const text = (v, n = 200) => (typeof v === "string" ? v.replace(/\s+/g, " ").trim().slice(0, n) : "");
      for (const f of Array.isArray(items) ? items : []) {
        if (!f || typeof f !== "object" || !["working", "asking", "landed"].includes(f.state)) continue;
        const id = text(f.id);
        if (!id || seen.has(id)) continue;
        seen.add(id);
        const kids = [], kidIds = new Set();
        for (const c of Array.isArray(f.children) ? f.children : []) {
          const cid = c && typeof c === "object" ? text(c.id || c.name) : "";
          if (cid && !kidIds.has(cid)) {
            kidIds.add(cid);
            kids.push({ id: cid, agent: text(c.agent, 60), model: text(c.model, 60) });
          }
        }
        const agent = text(f.agent, 60);
        const rawName = text(f.name);
        const name = (id.startsWith("herdr:") || agent === "herdr")
          ? (rawName || "An agent")
          : (/^(new thread|untitled( thread)?|a thread)$/i.test(rawName) ? "" : rawName);
        out.push({ id, name, agent, model: text(f.model, 60),
                   since: Number.isFinite(f.since) && f.since > 0 ? now - max(0, wall - f.since) : null,
                   state: f.state, doing: text(f.doing), children: kids });
      }
      return out;
    }

    // A new list from Rook: its differences from the last one become events.
    function apply(items, now) {
      const flights = cleanFlights(items, now);
      if (!native() && !visible() && fanAtLoop(now) && fl.stage !== ORRERY) rebuild(ORRERY, now);
      const shown = visible();
      for (const f of flights) {
        const b = bodies.get(f.id);
        if (f.state === "landed") {
          if (b && b.finishAt === null) finish(b, now);
          continue;
        }
        if (b && b.finishAt !== null) continue;  // Still thinning: born again once it has gone.
        if (!b) {
          if (native()) add(f, now);
          else born(f, now);
          continue;
        }
        b.name = f.name;
        b.model = f.model || f.agent || "";
        const family = hueOf(f.model, f.agent);
        if (b.model && family !== b.hue) {
          b.hue = family;
          b.look = look(f.id, family);
        }
        b.doing = f.doing !== f.name ? f.doing : null;
        b.since = f.since ?? b.since;
        if (f.state === "asking" && (b.askingAt === null || b.answeredAt !== null)) [b.askingAt, b.answeredAt] = [now, null];
        else if (f.state === "working" && b.askingAt !== null && b.answeredAt === null) b.answeredAt = shown ? now : -Infinity;
        const kids = new Set(f.children.map((c) => c.id));
        const live = new Set(b.moons.filter((m) => m.gone === null).map((m) => m.id));
        for (const cid of kids) {
          if (!live.has(cid)) {
            b.moons.push(moon(b, cid, shown ? now : now - MOON_CONDENSE));
          }
        }
        for (const m of b.moons) if (m.gone === null && !kids.has(m.id)) m.gone = shown ? now : -Infinity;
        if (native() || !shown) b.moons = b.moons.filter((m) => m.gone === null);
      }
      const ids = new Set(flights.map((f) => f.id));
      for (const b of [...bodies.values()]) if (!ids.has(b.id) && b.finishAt === null) finish(b, now);
      fl.known = new Map(flights.map((f) => [f.id, f]));
      rosterDirty = true;
    }

    function resetPanel(now) {
      fl.hoverOn = false;
      fl.hoverUntil = -Infinity;
      fl.hovered = fl.fan = fl.turnFire = null;
      fl.hoverK = fl.hoverA = fl.fanK = 0;
      fl.shocks.length = labels.length = 0;
      if (fl.visible || metalOpen || fl.throws.length || fl.beams.length || fl.ripples.length) {
        rebuild(CRESCENT, now);
      }
    }

    // The stage changed while hidden: the same flights, seated afresh, with no births.
    function rebuild(stage, now = fl.last ?? 0) {
      fl.stage = stage;
      fl.spin = fl.spinV = 0;  // A new orrery starts at rest.
      let gone = false;
      for (const b of [...bodies.values()]) {
        if (b.finishAt !== null) {
          bodies.delete(b.id);
          gone = true;
        } else {
          b.moons = b.moons.filter((m) => m.gone === null);
          Object.assign(b, { origin: false, bangAt: null, nameA: 1, seatAt: -Infinity, theta: b.seat, angle: null, liftK: 0 });
        }
      }
      if (gone) {  // A flight that woke while thinning takes its seat on the new stage.
        for (const f of fl.known.values()) if (f.state !== "landed" && !bodies.has(f.id)) add(f, now);
      }
      fl.throws = [];
      fl.beams = [];
      fl.ripples = [];
    }

    function pulse(id, way, now) {
      const b = bodies.get(String(id || ""));
      if (way !== "in" || !b || b.finishAt !== null || !b.last) return;
      const last = fl.beams.filter((bm) => bm[0] === b.id).reduce((m, bm) => max(m, bm[1]), -Infinity);
      const x = b.last[0], y = b.last[1];
      let best = 0, bd = Infinity;
      for (let k = 0; k < 64; k++) {  // The loop's point nearest the planet.
        const a = TAU * k / 64, d = (60 * sin(a) - x) ** 2 + (52 * sin(a) * cos(a) - y) ** 2;
        if (d < bd) [bd, best] = [d, a];
      }
      fl.beams.push([b.id, max(now, last + BEAM_GAP), best, BEAM_TIME]);
    }

    function pointer(onLoop, hit, now) {
      const on = onLoop || Boolean(hit);
      if (fl.hoverOn && !on) fl.hoverUntil = now + VIEW_HOVER_GRACE;
      fl.hoverOn = on;
      fl.hovered = hit && bodies.has(hit) ? hit : null;
      syncMetal(now);
    }

    // ---- rows ----
    let n = 0;
    // Comets keep hue + weight. Negative values select a dust pigment or a globe.
    let hue = 0;
    const tint = (h) => { hue = h; };
    function put(x, y, v, z, vx, vy, w = 0, tone = -1) {
      if (n >= POOL) return;
      hues[n] = hue && tone >= 0 ? -(1 + 3 * (hue - 1) + tone) : hue && w > 0.004 ? hue + min(w, 0.999) : 0;
      const k = n * 6;
      rows[k] = x;
      rows[k + 1] = y + loopY;
      rows[k + 2] = v > 0 ? v : 0;
      rows[k + 3] = z;
      rows[k + 4] = vx * STREAK;
      rows[k + 5] = vy * STREAK;
      n += 1;
    }

    function rippleLift(x, y, now, gain) {
      let lift = 0;
      if (!fl.ripples.length) return 0;
      const th = orbitAngle(x, y);
      for (const [a0, when] of fl.ripples) {
        const age = (now - when) / RIPPLE_TIME;
        if (age < 0 || age >= 1) continue;
        const d = abs(((th - a0 + PI) % TAU + TAU) % TAU - PI);
        const front = PI * smooth(age);
        lift += gain * RIPPLE_LIFT * smooth(age / 0.12) * (1 - age) ** 1.2 * exp(-0.5 * ((d - front) / RIPPLE_SIGMA) ** 2);
      }
      return lift;
    }

    function shockLift(now) {
      let lift = 0;
      for (const s of fl.shocks) {
        const h = now - s - WAVE_TRAVEL;
        if (h > -0.08 && h < 5 * WAVE_GLOW) lift += smooth((h + 0.08) / 0.08) * exp(-max(0, h) / WAVE_GLOW);
      }
      return lift;
    }

    // _condense, _thin and _bang on the rows from `from` to n, about (cx, cy) at r px a radius, in place.
    function condense(from, orders, cx, cy, r, t, length) {
      if (t >= length) return;
      for (let j = 0; from + j < n; j++) {
        const k = (from + j) * 6;
        if (hues[from + j] < -16) {
          rows[k + 2] *= smooth((t / length - 0.48) / 0.52);
          continue;
        }
        const q = (t - 0.4 * length * orders(j)) / (0.6 * length);
        if (q >= 1) continue;
        if (q <= 0) { rows[k + 2] = 0; continue; }
        const e = easeOut(q), ang = 2.39996 * j, f = (j * 0.618034) % 1;
        const tx = rows[k] - cx, ty = rows[k + 1] - loopY - cy, rt = hypot(tx, ty);
        const a0 = rt > 1e-6 ? atan2(ty, tx) : ang;
        const rs = min(3 * r, max(rt + 0.25 * r, r * (1.35 + 1.65 * f)));
        const sa = a0 - 0.5 + 0.25 * (f - 0.5);
        const a = sa + (a0 - sa) * e, rr = rs + (rt - rs) * e;
        rows[k] = cx + rr * cos(a);
        rows[k + 1] = cy + rr * sin(a) + loopY;
        rows[k + 2] *= (0.12 + 0.88 * e) * smooth(q / 0.25);
        rows[k + 3] *= e;
      }
    }

    function thin(from, orders, cx, cy, r, t, length) {
      if (t <= 0) return;
      for (let j = 0; from + j < n; j++) {
        const k = (from + j) * 6;
        if (hues[from + j] < -16) {
          rows[k + 2] *= 1 - smooth(t / (0.5 * length));
          continue;
        }
        const q = (t - 0.4 * length * (1 - orders(j))) / (0.6 * length);
        if (q <= 0) continue;
        const e = smooth(q), f = (j * 0.618034) % 1;
        const tx = rows[k] - cx, ty = rows[k + 1] - loopY - cy, rt = hypot(tx, ty);
        const a = atan2(ty, tx) + 0.3 * e, rr = min(max(rt, 3 * r), rt + r * (0.2 + 0.5 * f) * e);
        rows[k] = cx + rr * cos(a);
        rows[k + 1] = cy + rr * sin(a) + loopY;
        rows[k + 2] *= 1 - e;
        rows[k + 3] *= 1 - e;
      }
    }

    function bangRows(from, orders, cx, cy, r, t, lk) {
      if (t >= BANG) return;
      const seed = smooth(t / BANG_SEED), phase = lk.phase;
      let e = t - BANG_SEED;
      e = e <= 0 ? 0 : 1 - (1 - min(1, e / BANG_OUT)) ** 3;
      for (let j = 0; from + j < n; j++) {
        const k = (from + j) * 6;
        if (hues[from + j] < -16) {
          rows[k + 2] *= smooth((t / BANG - 0.48) / 0.52);
          continue;
        }
        const ang = 2.39996 * j, f = (j * 0.414213562) % 1;
        const tx = rows[k] - cx, ty = rows[k + 1] - loopY - cy;
        const a = ang + phase + 0.55 * e * (0.5 + f) + 0.11 * sin(phase + j * 1.7);
        const r0 = r * 0.16 * (0.35 + 0.65 * f) * (0.25 + 0.75 * seed);
        const rr = r0 + (r * (BANG_REACH[0] + (BANG_REACH[1] - BANG_REACH[0]) * f) - r0) * e;
        let x = cx + rr * cos(a), y = cy + rr * sin(a);
        let v = BANG_LIGHT * (0.1 + 0.22 * seed * seed + e * exp(-(t - BANG_SEED) / 0.35)) * (0.75 + 0.25 * f);
        const g = smoother((t - BANG_SEED - 0.4 * BANG_OUT - BANG_SPREAD * (0.75 * orders(j) + 0.25 * f)) / BANG_IN);
        // The shell leads the burst in either palette. The surface dust brightens on its return.
        if (j < lk.n ? j > SHELL && j < SHELL + INTERIOR : (j - lk.n) % MOON_GRAINS > MOON_RIM) v *= 0.28;
        const end = rows[k + 2];
        if (g > 0) {
          const turn = 0.85 * (1 - g), px = cx + tx * cos(turn) - ty * sin(turn), py = cy + tx * sin(turn) + ty * cos(turn);
          x += (px - x) * g;
          y += (py - y) * g;
          v = end <= 0 ? v * (1 - g) : v + (end - v) * g;
        }
        rows[k] = x;
        rows[k + 1] = y + loopY;
        rows[k + 2] = v * (t < 0.1 ? smooth(t / 0.1) : 1);
        rows[k + 3] *= g;
      }
    }

    // The first slot draws the surface. Its gold variant keeps the same family, seed and spin.
    function dust(x, y, depth, size, light, phase, spin, lk, small) {
      if (n >= POOL) return;
      const k = n * 6;
      hues[n++] = -(16 + lk.family + (hue ? 0 : 3) + size / 64);
      rows[k] = x;
      rows[k + 1] = y + loopY;
      rows[k + 2] = light;
      rows[k + 3] = lk.tilt;
      rows[k + 4] = 0.8 * spin;
      rows[k + 5] = phase;
      const rim = small ? MOON_RIM : RIM, shell = small ? MOON_RIM : SHELL;
      const inside = small ? MOON_GRAINS - MOON_RIM : INTERIOR;
      const white = hue === 1 ? 2 : -1;
      for (let j = 0; j < shell; j++) {
        const outer = j < rim;
        const a = phase + (outer ? TAU * j / rim + spin : TAU * (j - rim) / (shell - rim) - 0.7 * spin);
        const wave = sin(3 * a - 1.6 * spin + phase);
        const angle = a + 0.055 * wave + 0.025 * sin(j * 2.4 + spin);
        const r = (outer ? 0.99 : 0.87) + 0.025 * wave + 0.025 * sin(5 * a + spin + 2.4 * j);
        const gx = cos(angle), gy = sin(angle);
        const v = lit(gx * KEY[0] + gy * KEY[1], NIGHT_FLOOR) * (outer ? 0.92 : 0.64) * (1 + 0.13 * wave);
        put(x + size * r * gx, y + size * r * gy, PLANET_GAIN * v ** SCREEN_GAMMA * light, depth, 0, 0, 0, white);
      }
      // The high dust in familiars._planet_shape crosses the near hemisphere a little faster than the surface.
      const ct = cos(lk.tilt), st = sin(lk.tilt), t = 0.45 * spin;
      for (let j = 1; j < inside; j++) {
        const u = phase + 2.399963 * j, drift = sin(7 * t + 1.7 * u), cloud = j % 4 === 0;
        const a = u + (1.8 + 0.5 * ((j * 0.618034) % 1)) * t;
        const lat = cloud ? 0.37 * sin(2 * a + phase) - 0.24 + 0.07 * drift
          : 1.64 * ((j * 0.414214) % 1 - 0.5) + 0.11 * drift;
        const r = cos(lat), px = r * sin(a), y0 = sin(lat), z0 = r * cos(a);
        const py = 0.917 * y0 + 0.399 * z0, z = 0.917 * z0 - 0.399 * y0;  // The surface shader's pitch.
        const v = (0.76 + 0.2 * drift) * smooth(z / 0.35);
        put(x + 0.92 * size * (px * ct - py * st), y + 0.92 * size * (px * st + py * ct),
            PLANET_GAIN * v ** SCREEN_GAMMA * light, depth + 0.3 * z, 0, 0, 0, cloud ? white : j % 7 ? 1 : 0);
      }
    }

    function planet(b, now, x, y, z, size, light) {
      const lk = b.look, ph = b.phase + lk.phase, ct = cos(lk.tilt), st = sin(lk.tilt);
      const co = cos(lk.open), so = sin(lk.open), depth = 0.45 * z;
      tint(fl.planetColors ? b.hue : 0);
      dust(x, y, depth, size, light, lk.phase, b.phase, lk, false);
      for (const ring of lk.rings) {
        const ang = ring.angle + (lk.halo ? 0.2 : 0.5) * ph;
        const r = ring.r + 0.025 * sin(4 * ang + ph);
        const rx = r * cos(ang), rz = r * sin(ang), ry = rz * so;
        const gx = lk.halo ? rx : rx * ct - ry * st, gy = lk.halo ? rz : rx * st + ry * ct;
        const gz = lk.halo ? 0 : rz * co;
        const v = gz < 0 && gx * gx + gy * gy < 1.05 ? 0
          : lit((gx * KEY[0] + gy * KEY[1]) / r, RING_FLOOR) * (lk.halo ? 0.5 : 1);
        put(x + gx * size, y + gy * size, PLANET_GAIN * v ** SCREEN_GAMMA * light, depth + 0.3 * gz,
            0, 0, 0, hue === 1 ? 2 : -1);
      }
      // Its moons, each on the one orbit, open to MOON_ASPECT, hidden only while behind the disc.
      for (const m of b.moons) {
        const from = n, k = m.place, radius = k < 4 ? 0.29 + 0.03 * sin(m.phase) : 0.18;
        const grow = smooth((now - m.born) / MOON_CONDENSE) * (m.gone === null ? 1 : 1 - smooth((now - m.gone) / MOON_THIN));
        const start = k < 4 ? MOON_PHASES[k] : 0.7 + 0.05 * (k - 4);
        const ang = lk.phase + TAU * (start + b.moonT / MOON_LAP);
        const px = MOON_ORBIT * cos(ang), py = MOON_ORBIT * MOON_ASPECT * sin(ang);
        const mx = px * ct - py * st, my = px * st + py * ct, mz = sqrt(1 - MOON_ASPECT ** 2) * sin(ang);
        const hidden = mz < 0 && mx * mx + my * my < (1 + radius) ** 2;
        dust(x + mx * size, y + my * size, depth + 0.3 * mz, radius * size, hidden ? 0 : light * grow,
             m.phase, b.phase * (1.2 + 0.3 * cos(m.phase)), lk, true);
        if (grow < 1) condense(from, (j) => j / (MOON_GRAINS - 1), x + mx * size, y + my * size,
                               radius * size, grow * MOON_CONDENSE, MOON_CONDENSE);
      }
    }

    // The orbit spins at full radius before the leading grains and their names leave the rim. The radius eases in and
    // out, so it never drops in a burst while the swirl is still slow.
    const peel = (progress, lag = 0) => smooth((progress - 0.10 - 0.34 * lag) / (0.90 - 0.34 * lag));
    // [progress, turn] for a grain lag behind the lead, as familiars._swirl: the turn leads from the first frame and
    // the radius follows, and the lag opens and closes again, so a planet stretches into its trail and arrives whole.
    const swirl = (progress, lag = 0) => {
      const q = progress - TRAIL * lag * 4 * progress * (1 - progress);
      return [q, SWIRL * q * (0.4 + 0.6 * q)];
    };
    const infoldScale = () => (fl.stage === ORRERY && fl.closing ? 1 - peel(1 - fl.out) : 1);

    function trace(now) {
      const span = fit?.span ?? fl.stage.span;
      const m = Math.floor(TRACE / bodies.size);
      let i = 0;
      for (const b of bodies.values()) {
        if (!b.last) continue;  // A thread can wake after this frame's placement pass.
        const reach = max(-TRAIL_MAX, min(TRAIL_MAX, b.spinRate * TRAIL_SECONDS));
        let light = 0.55 * smooth(abs(reach) / 0.08) * fl.out * (fl.closing ? fl.out : 1);
        if (fl.hovered !== b.id) light *= 1 - HOVER_DIM * fl.hoverK;
        if (b.bangAt !== null) light *= smooth(((now - b.bangAt) / BANG - 0.48) / 0.52);
        if (b.finishAt !== null) light *= 1 - smooth((now - b.finishAt) / 0.5);
        const [x, y, , radius] = b.last;
        at(b.angle + 0.01, p3, fit);
        const speed = max(1, hypot(p3[0] - x, p3[1] - y) / 0.01);
        tint(fl.planetColors ? b.hue : 0);
        for (let j = 0; j < m; j++) {
          const f = (j + 0.5) / m;
          const back = b.angle - Math.sign(reach) * 2.2 * radius / speed - reach * f;
          at(back, p3, fit);
          const [px, py, z] = p3;
          at(back + 0.01, p3, fit);
          const dx = p3[0] - px, dy = p3[1] - py;
          const hash = ((j * bodies.size + i) * 0.618034 + 0.17) % 1;
          const d = (hash - 0.5) * (2 + 5 * f) / hypot(dx, dy);
          const fade = span < TAU ? windowFade(0.5 + signed(back - (fit?.arc ?? 0)) / span) : 1;
          put(px - dy * d, py + dx * d, (light * (1 - f) ** 1.6 * fade) ** SCREEN_GAMMA, 0.45 * z, 0, 0, 0, 1);
        }
        i++;
      }
      tint(0);
    }

    // Only a launch sends a shockwave out to the planet radius; it disappears as it hits the planets so no ring stays.
    function waves(now) {
      const st = fl.stage;
      for (const s0 of fl.shocks) {
        const age = now - s0;
        if (age < 0 || age >= WAVE_TRAVEL + 0.02) continue;
        const progress = min(1, age / WAVE_TRAVEL), s = WAVE_FROM + (1 - WAVE_FROM) * (1 - (1 - progress) ** 1.6);
        const light = WAVE_LIGHT * (1 - 0.35 * progress) * smooth(age / 0.05) * (1 - smooth((age - WAVE_TRAVEL * 0.7) / (WAVE_TRAVEL * 0.35)));
        for (let i = 0; i < WAVE_GRAINS; i++) {
          const u = i / WAVE_GRAINS, span = fit?.span ?? st.span;
          const a = (fit?.arc ?? 0) + span * (u - 0.5);
          const th = span < TAU ? a : a - 0.22 * sin(2 * a);
          at(th, p3, fit);
          const ox = p3[0], oy = p3[1], z = p3[2];
          const q = (6 + 10 * (1 - progress)) / (hypot(ox, oy) || 1), b = i % 2;
          const k = s * (1 - 0.02 * b);
          put(k * ox, k * oy, light * (span < TAU ? windowFade(u) : 1) * (0.55 + 0.225 * (1 + z)) * (1 - 0.4 * b), 0.45 * z, ox * q, oy * q);
        }
      }
    }

    // A send thrown into a planet in flight: an orb and its tail from the loop's lobe, slowing into the planet.
    function throwRows(x0, y0, mx, my, x1, y1, t) {
      const atU = (u, o) => {
        const p = clamp01(u / THROW_TIME), h = 1 - (1 - p) ** 2, m = 1 - h;
        o[0] = m * m * x0 + 2 * m * h * mx + h * h * x1;
        o[1] = m * m * y0 + 2 * m * h * my + h * h * y1;
        o[2] = 2 * m * (mx - x0) + 2 * h * (x1 - mx);
        o[3] = 2 * m * (my - y0) + 2 * h * (y1 - my);
        o[4] = p;
        return o;
      };
      const o = [0, 0, 0, 0, 0];
      const gone = 1 - smooth((t / THROW_TIME - 0.82) / 0.18), swell = smooth(t / 0.1);
      atU(t, o);
      for (let j = 0; j < THROW_ORB; j++) {
        const k = j / THROW_ORB, r = 5.5 * swell * ((j * 0.618034) % 1) ** 1.6 * (1 - 0.5 * o[4]);
        const a = TAU * ((j * 0.381966) % 1) + 9 * t, q = 14 / (hypot(o[2], o[3]) || 1);
        const v = t >= 0 && t < THROW_TIME ? THROW_HEAD * swell * gone * (1 - 0.45 * k) : 0;
        put(o[0] + r * cos(a), o[1] + 0.8 * r * sin(a), v, 0.3, o[2] * q, o[3] * q, 0, 2);
      }
      for (let j = 0; j < THROW_TRAIL; j++) {
        const u = t - THROW_TAIL * (j + 1) / THROW_TRAIL;
        if (u <= 0 || u >= THROW_TIME) continue;
        atU(u, o);
        const f = 1 - (j + 1) / THROW_TRAIL, sway = (((j * 0.754878 + 0.31) % 1) - 0.5) * 2.2 * (1 - f);
        const d = hypot(o[2], o[3]) || 1, q = 9 / d;
        const v = 0.8 * THROW_HEAD * f ** 1.4 * smooth(u / 0.08) * gone * (1 - smooth((o[4] - 0.85) / 0.15));
        put(o[0] - o[3] / d * sway, o[1] + o[2] / d * sway, v, 0.3, o[2] * q, o[3] * q, 0, 1);
      }
    }

    // A thread's news on its way to Rook: a comet from the planet's limb into the loop.
    function comet(x0, y0, mx, my, x1, y1, t, flight) {
      const d = hypot(x1 - x0, y1 - y0) || 1, ux = (x1 - x0) / d, uy = (y1 - y0) / d;
      for (let j = 0; j < BEAM_GRAINS; j++) {
        const lag = BEAM_LAG * (j < BEAM_KNOT ? 0.25 * j : 0.25 * BEAM_KNOT + 0.65 * (j - BEAM_KNOT));
        const p = (t - lag) / flight;
        if (p <= 0 || p >= 1) continue;
        const h = p * p * (2.2 - 1.2 * p), m = 1 - h, tail = max(0, j - BEAM_KNOT);
        let gx = m * m * x0 + 2 * m * h * mx + h * h * x1, gy = m * m * y0 + 2 * m * h * my + h * h * y1;
        const sway = (((j * 0.754878 + 0.31) % 1) - 0.5) * (tail ? 0.35 * tail : 1.4);
        gx -= uy * sway;
        gy += ux * sway;
        let v = tail ? 0.7 * BEAM_HEAD * (1 - tail / (BEAM_GRAINS - BEAM_KNOT)) ** 1.6 : BEAM_HEAD * (1 - 0.08 * j);
        v *= smooth((t - lag) / 0.12) * (1 - smooth((p - 0.75) / 0.25));
        const tx = 2 * m * (mx - x0) + 2 * h * (x1 - mx), ty = 2 * m * (my - y0) + 2 * h * (y1 - my);
        const q = BEAM_STREAK * (1 - tail / BEAM_GRAINS) / (hypot(tx, ty) || 1);
        // Its head wears its planet's colour; its tail and its landing give it back to gold (familiars._comet).
        put(gx, gy, v, 0.3, tx * q, ty * q, 0.9 * (1 - smooth(tail / (BEAM_GRAINS - BEAM_KNOT))) * (1 - smooth((p - 0.45) / 0.5)));
      }
    }

    // fold: the view opening (k rises to 1) and closing: each planet condenses at its seat. On the crescent each forms
    // once the unfurling line has reached it, over nearly half the open; on the orrery after the wave, left to right.
    // A planet in its big bang forms by the bang: the opening only lights it.
    function fold(b, from, x, y, size, now) {
      let k = fl.out;
      if (k >= 1) return;
      if (fl.stage === ORRERY && fl.closing) {
        // Turn the seat in the orbit's own proportions. Its moons and rings narrow into the same stream.
        const p = peel(1 - k);
        k = 1 - p;
        const release = smooth((1 - fl.out - 0.15) / 0.5), light = smooth(k / 0.59);
        const aspect = fit ? ORRERY.rx * fit.scale / RookPeek.ring_ry(fit.scale, fit.fy) : ORRERY.rx / ORRERY.ry;
        const cx = 0, cy = 0;
        const dx = x - cx, dy = y - cy, width = k * (1 - 0.60 * release);
        // The way the seat turns: grains at the back trail and the front leads, so the planet stretches into its trail.
        const norm = hypot(dy * aspect, dx / aspect) || 1, tx = dy * aspect / norm, ty = -dx / aspect / norm;
        const along = [];
        for (let j = from; j < n; j++) along.push((rows[j * 6] - x) * tx + (rows[j * 6 + 1] - loopY - y) * ty);
        const reach = along.reduce((m, v) => max(m, abs(v)), 0);
        for (let j = from; j < n; j++) {
          const i = j * 6, mix = ((j - from) * 0.618033989) % 1;  // A planet with no extent trails in grain order.
          const tail = reach > 1e-6 ? 0.75 * (0.5 - 0.5 * along[j - from] / reach) + 0.25 * mix : mix;
          const [q, angle] = swirl(1 - fl.out, tail), r = 1 - peel(q);
          const turn = fit && fit.span < TAU ? 0 : angle;
          const c = cos(turn), s = sin(turn);
          rows[i] = r * (cx + dx * c + dy * aspect * s) + width * (rows[i] - x);
          rows[i + 1] = loopY + r * (cy + dy * c - dx / aspect * s) + width * (rows[i + 1] - loopY - y);
          rows[i + 2] *= light * (1 - 0.35 * release * tail);
          if (hues[j] < -16) {
            hues[j] = Math.trunc(hues[j]) + (hues[j] % 1) * width;
            rows[i + 2] *= 1 - smooth(p / 0.32);
          }
        }
        return;
      }
      if (fl.closing || b.bangAt !== null && now - b.bangAt < BANG) {
        for (let j = from; j < n; j++) rows[j * 6 + 2] *= k;
        return;
      }
      const kb = fl.stage === CRESCENT ? smooth((k - 1.1 * abs(signed(b.angle - (fit?.arc ?? 0))) / (fit?.span ?? PI)) / 0.45)
        : smooth((k - 0.4 - 0.4 * (0.5 + 0.5 * x / fl.stage.rx)) / 0.2);
      const t = kb * CONDENSE;
      if (t <= 0) for (let j = from; j < n; j++) rows[j * 6 + 2] = 0;
      else condense(from, (j) => (j < b.look.n ? b.look.order[j] : 1), x, y, size, t, CONDENSE);
    }

    // The flock's step and rows while the view shows.
    function stepBodies(now, dt) {
      const lifts = fl.hovered !== null && bodies.has(fl.hovered);
      fl.hoverK += ((lifts ? 1 : 0) - fl.hoverK) * (1 - exp(-dt / 0.3));
      fl.hoverA += max(-dt / 0.25, min(dt / 0.25, (lifts ? 1 : 0) - fl.hoverA));
      const pace = 1 - fl.hoverK;  // The orbit eases to a stop under the pointer, and on again after.
      let orbit = ORBIT * pace;
      if (fl.stage === ORRERY) {  // Still while a wave runs out; on as it meets the line; faster as it draws in.
        const want = fl.shocks.some((s) => now < s + WAVE_TRAVEL) ? 0 : 1, w = 1 / SPIN_EASE;
        for (let s = 0; s < 2; s++) {
          fl.spinV += (w * w * (want - fl.spin) - 2 * w * fl.spinV) * dt / 2;
          fl.spin += fl.spinV * dt / 2;
        }
        const closing = fl.closing ? 1 - fl.out : 0;
        orbit = ORRERY_SPIN * fl.spin * pace * (1 + 9 * smooth(closing / 0.14));
      }
      const span = fit?.span ?? fl.stage.span, arc = fit?.arc ?? 0;
      if (span < TAU) orbit = 0;
      fl.sway += dt * pace;
      const sway = 0.25 * sin(TAU * fl.sway / 16);
      let slot = 0;
      const live = [...bodies.values()].filter((b) => b.finishAt === null);
      const asking = live.some((b) => b.askingAt !== null && b.answeredAt === null);
      fl.quiet += max(-dt / 0.6, min(dt / 0.6, (asking ? 1 : 0) - fl.quiet));
      const shrink = countScale(live.length);
      const e = 1 - exp(-dt / 0.5);
      for (const b of bodies.values()) {
        b.shrink += (shrink - b.shrink) * e;
        const ask = b.askingAt === null ? 0 : b.answeredAt === null ? smooth((now - b.askingAt) / 0.6)
          : 1 - smooth((now - b.answeredAt) / 0.6);
        const fin = b.finishAt === null ? 0 : smooth((now - b.finishAt) / 1.2);
        b.rate = (1 - ask) * (1 - fin) * (b.bangAt === null ? 1 : smooth((now - b.bangAt - BANG + 0.5) / 0.9));
        b.ask = ask;
        b.phase += dt * b.look.rhythm * b.rate;
        b.moonT += dt * b.rate;  // Its moons hold while it asks, as its spin does.
        b.liftK += ((fl.hovered === b.id ? 1 : 0) - b.liftK) * (1 - exp(-dt / 0.22));
        b.seat += orbit * dt;
        b.seatFrom += orbit * dt;
        const gliding = now < b.seatAt + GLIDE;
        b.theta = b.seatFrom + (b.seat - b.seatFrom) * smoother((now - b.seatAt) / GLIDE);
        const goal = span < TAU ? arc + span * ((slot++ + 0.5 + sway) / bodies.size - 0.5)
          : b.theta - 0.22 * sin(2 * b.theta);
        const old = b.angle ?? goal;
        const delta = signed(goal - old);
        b.angle = old + delta * (span === TAU && abs(delta) < 0.03 ? 1 : 1 - exp(-4 * dt));
        b.spinRate = dt ? signed(b.angle - old) / dt : 0;
        at(b.angle, p3, fit);
        let size = fl.stage.size * b.shrink * (1 + 0.16 * p3[2]) * b.look.size * (1 + HOVER_LIFT * b.liftK);
        if (fit) size *= fit.scale;
        b.low = (b.moons.some((m) => m.gone === null) ? SYSTEM_TALL : BARE_TALL) * size;
        b.last = [p3[0], p3[1], p3[2], size];
        // Its name waits while it condenses, and while it glides to a new seat.
        const hold = b.origin && now < b.born + CONDENSE;
        b.nameA += max(-dt / NAME_OUT, min(dt / NAME_OUT, (hold || gliding ? 0 : 1) - b.nameA));
        const behind = fl.stage === ORRERY && p3[2] < 0 && abs(p3[0]) < 90 && abs(p3[1]) < 50;
        b.behind += max(-dt / 0.5, min(dt / 0.5, (behind ? 1 : 0) - b.behind));
      }
      let gone = false;
      for (const b of [...bodies.values()]) {
        if (b.finishAt !== null && now > b.finishAt + THIN + 0.1) {
          bodies.delete(b.id);
          gone = true;
        }
        b.moons = b.moons.filter((m) => m.gone === null || now < m.gone + MOON_THIN + 0.1);
      }
      if (gone) {  // A flight that woke while thinning is born again once the old planet has gone.
        for (const f of fl.known.values()) if (f.state !== "landed" && !bodies.has(f.id)) born(f, now);
      }
      fl.throws = fl.throws.filter((th) => now < th[1] + THROW_HELD);
      fl.beams = fl.beams.filter((bm) => now < bm[1] + 1.5 * bm[3] + 0.1);
      fl.ripples = fl.ripples.filter((r) => now < r[1] + RIPPLE_TIME);
      fl.shocks = fl.shocks.filter((s) => now < s + SHOCK_LINK);
    }

    function draw(now) {
      n = 0;
      trace(now);
      const shock = fl.shocks.length ? shockLift(now) : 0;
      for (const b of bodies.values()) {
        if (!b.last) continue;
        const [x, y, z, size] = b.last;
        let light = (fl.hovered && fl.hovered !== b.id ? 1 - HOVER_DIM * fl.hoverK : 1);
        light *= b.ask > 0 ? 1 + b.ask * (ASK_LOW + (ASK_HIGH - ASK_LOW) * (0.5 + 0.5 * sin(TAU * (now - b.askingAt) / ASK_BREATH)) - 1)
          : 1 - (1 - QUIET) * fl.quiet;
        light *= (1 + rippleLift(x, y, now, 1) + SHOCK_BODY * shock) * (1 - 0.6 * b.behind);
        for (const [id, t0] of fl.throws) {  // A send's light lands on it, and fades.
          const t = now - t0 - THROW_TIME;
          if (id === b.id && t > -0.1) light *= 1 + RECEIVE_LIFT * smooth((t + 0.1) / 0.1) * exp(-max(0, t) / RECEIVE_TIME);
        }
        const from = n;
        planet(b, now, x, y, z, size, light);
        const orders = (j) => (j < b.look.n ? b.look.order[j] : 1);
        if (b.bangAt !== null) {
          const t = now - b.bangAt;
          if (t < 0) for (let j = from; j < n; j++) rows[j * 6 + 2] = 0;
          else bangRows(from, orders, x, y, size, t, b.look);
        } else if (b.origin) {
          condense(from, orders, x, y, size, now - b.born, CONDENSE);
        }
        if (b.finishAt !== null) thin(from, orders, x, y, size, now - b.finishAt, THIN);
        fold(b, from, x, y, size, now);
        tint(0);
      }
      for (const [id, t0] of fl.throws) {  // Thrown from the loop's lobe on the planet's side, swinging round into it.
        const b = bodies.get(id), t = now - t0;
        if (!b || !b.last || t < 0 || t > THROW_TIME + THROW_TAIL + 0.1) continue;
        const [x, y, , size] = b.last, side = x >= 0 ? 1 : -1, sx = side * THROW_PORT, sy = 0;
        const dx = x - sx, dy = y - sy, d = hypot(dx, dy) || 1;
        const mx = sx + side * max(THROW_SWING, 0.5 * d) + 0.25 * dx, my = sy + 0.25 * dy;
        const md = hypot(x - mx, y - my) || 1;
        tint(fl.planetColors ? b.hue : 0);
        throwRows(sx, sy, mx, my, x - (x - mx) / md * size, y - (y - my) / md * size, t);
        tint(0);
      }
      for (const [id, t0, a, flight] of fl.beams) {
        const b = bodies.get(id), t = now - t0;
        if (!b || !b.last || t < 0 || t > flight + BEAM_GRAINS * BEAM_LAG + 0.1) continue;
        const [x, y, , size] = b.last, lx = 60 * sin(a), ly = 52 * sin(a) * cos(a);
        const d = hypot(lx - x, ly - y) || 1, ux = (lx - x) / d, uy = (ly - y) / d;
        const bow = BEAM_BOW * (d - size) * (x * uy - y * ux > 0 ? 1 : -1);
        const x0 = x + ux * size, y0 = y + uy * size;
        tint(fl.planetColors ? b.hue : 0);  // A thread's news comes in its planet's colour.
        comet(x0, y0, (x0 + lx) / 2 - uy * bow, (y0 + ly) / 2 + ux * bow, lx, ly, t, flight);
        tint(0);
      }
      waves(now);
      if (fl.give < 1) for (let j = 0; j < n; j++) rows[j * 6 + 2] *= fl.give;
    }

    function flightAge(seconds) {
      const minutes = Math.floor(seconds / 60);
      if (minutes < 1) return "<1m";
      if (minutes < 60) return `${minutes}m`;
      const hours = Math.floor(minutes / 60), rest = minutes % 60;
      return rest ? `${hours}h ${String(rest).padStart(2, "0")}m` : `${hours}h`;
    }

    // This frame's names under their planets, and the pointed planet's detail line, faded in as the view opens. A
    // send's fan hushes the names, but a newborn shows its own for NEWBORN_NAME s once it has formed.
    function names(now) {
      labels.length = 0;
      const seen = fl.give * smooth((fl.out - 0.7) / 0.3);
      if (seen <= 0.004) return;
      const s = infoldScale();  // A newborn's name draws in with the orrery as it fades.
      for (const b of bodies.values()) {
        if (!b.last) continue;
        const [x0, y, z] = b.last, x = x0 * s;
        let a = (NAME_MID - 0.15 + 0.3 * (0.5 + 0.5 * z)) * b.nameA;
        a *= NAME_LIGHT + (1 - NAME_LIGHT) * (fl.hovered === b.id ? fl.hoverA : 0);
        a *= (fl.hovered !== b.id ? 1 - HOVER_DIM * fl.hoverK : 1);
        const fresh = b.bangAt === null ? 0 : 1 - smooth((now - b.bangAt - BANG - NEWBORN_NAME) / 0.5);
        a *= max(1 - fl.fanK, fresh);
        if (fl.stage === ORRERY && fl.hovered !== b.id) a *= max(smooth((z + 0.25) / 0.4), fresh * (1 - b.behind));
        if (b.finishAt !== null) a *= 1 - smooth((now - b.finishAt) / 0.6);
        const top = (y + b.low + NAME_GAP) * s;
        if (fl.showNames && b.name && a * seen > 0.004) {  // hue tints the name (see presence.css) while planet_colors is on.
          labels.push({ id: b.id, kind: "name", text: b.name, x, y: top + loopY, a: a * seen,
                        hue: fl.planetColors ? b.hue : 0 });
        }
        if (fl.hovered === b.id && fl.hoverA > 0.004) {
          const detail = [b.model, flightAge(now - b.since), b.doing].filter(Boolean).join(" · ");
          labels.push({ id: b.id, kind: "detail", text: detail, x, y: top + 18 + loopY,
                        a: fl.hoverA * seen * (1 - fl.fanK) });
        }
      }
    }

    // The frame: the view's open and give-way, the presence's drop round a send, then the flock and its rows.
    // ctx: { resting, thinking, drawable } from the host page.
    function step(now, ctx) {
      fit = ctx.peek && typeof RookPeek !== "undefined" ? ctx.peek : null;
      loopY = fit ? 0 : -6;
      const dt = fl.last === null ? 0 : max(0, min(0.1, now - fl.last));
      fl.last = now;
      if (ctx.mode === "panel") {
        resetPanel(now);
        fl.outP = fl.out = fl.giveP = fl.give = fl.dropVel = fl.drop = n = 0;
        fl.visible = fl.drawable = fl.closing = false;
        frame.count = frame.offsetY = 0;
        return frame;
      }
      fl.drawable = Boolean(ctx.drawable) && fl.view !== "off" && (!fit || fit.open);
      if (fl.fan && !ctx.thinking && fl.fan.leftAt === null) fl.fan.leftAt = now;
      if (!ctx.thinking) fl.turnFire = null;  // A new turn gets its own wave.
      const hovered = fl.hoverOn || now < fl.hoverUntil;
      const fan = fanAtLoop(now) || ctx.orrery;
      // After its send the orrery spirals into the presence (see draw): the presence stays down, and the orrery
      // shows, until it has gone (Scene._infold).
      const infold = !fan && fl.stage === ORRERY && fl.visible;
      const companion = ctx.mode === "companion";
      const peekAlways = fl.view === "peek" && Boolean(fit?.open);
      const always = fl.view === "always" || peekAlways;
      const want = fan && !always || companion ? ORRERY : CRESCENT;
      let out = (companion || hovered || fan || fl.view === "always" || peekAlways) && want === fl.stage;
      fl.showNames = out && (companion || hovered || fan || peekAlways);
      let give = fl.drawable && (companion || always || (ctx.resting && !fanActive(now)) || fan || infold);
      if (!bodies.size) out = give = false;  // Nothing in flight: nothing opens.
      if (!give || fan) {  // A send's orbit takes no pointer.
        fl.hoverOn = false;
        fl.hoverUntil = -Infinity;
        fl.hovered = null;
      }
      fl.outP = out ? min(1, fl.outP + dt / DISPATCH_TRAVEL)
        : max(0, fl.outP - dt / (fl.stage === ORRERY ? INFOLD : DISPATCH_OUT));
      fl.giveP = give ? min(1, fl.giveP + dt / REST_IN) : max(0, fl.giveP - dt / REST_OUT);
      fl.out = smooth(fl.outP);
      fl.give = smooth(fl.giveP);
      // Closing, until it has closed or opened again: an orrery that opens again as it spirals in comes back out.
      fl.closing = fl.out > 0 && (!out || (fl.closing && fl.out < 1));
      fl.fanK += ((fan || (fl.stage === ORRERY && fl.closing) ? 1 : 0) - fl.fanK) * (1 - exp(-dt / 0.25));
      // The presence drops for a send's orrery on the grains' own mean spring (FlightsState._ride), and rises after.
      const w = 8.75 * 1.08;
      for (let s = 0; s < 4; s++) {
        const h = dt / 4;
        fl.dropVel += (w * w * ((fan || infold ? DROP : 0) - fl.drop) - 1.18 * w * fl.dropVel) * h;
        fl.drop += fl.dropVel * h;
      }
      if (ctx.peek || companion || abs(fl.drop) < 0.01 && abs(fl.dropVel) < 0.01 && !fan && !infold) fl.drop = fl.dropVel = 0;
      wave(now);
      throwSends(now);
      if (want !== fl.stage && !visible()) rebuild(want, now);
      fl.visible = visible();
      frame.offsetY = fl.drop;
      if (!fl.visible) {
        let gone = false;
        for (const b of [...bodies.values()]) {
          if (b.finishAt !== null) { bodies.delete(b.id); gone = true; }  // Arrives at once.
        }
        if (gone) {  // A flight that woke while thinning stays seated when the view opens again.
          for (const f of fl.known.values()) if (f.state !== "landed" && !bodies.has(f.id)) add(f, now);
        }
        labels.length = 0;
        frame.count = 0;
        return frame;
      }
      stepBodies(now, dt);
      draw(now);
      names(now);
      frame.count = n;
      return frame;
    }

    // Each planet's box the pointer may rest on, about the loop's centre, while its names show: [id, x, y, w, h].
    function boxes() {
      if (native()) return metalBoxes;
      if (!fl.visible || fl.out < 0.5 || fl.fanK > 0.5) return [];
      const out = [];
      for (const b of bodies.values()) {
        if (!b.last || b.finishAt !== null) continue;
        const [x, y, , size] = b.last, r = BARE * size;
        out.push([b.id, x - r, y - r + loopY, 2 * r, 2 * r]);
      }
      return out;
    }

    // The room the page needs below its top and across, past the resting window: the orrery under a dropped presence.
    function room() {
      const orrery = fl.fan !== null && fl.drawable || fl.visible || fl.drop > 1 ||
        native() && (metalOpen || snapshot?.open);
      return {
        minWidth: fl.view === "off" ? 0 : 2 * (CRESCENT.rx + 30 + 68),
        below: orrery ? DROP + ORRERY.ry + 90 : 0,
      };
    }

    return {
      apply, send, hold, pulse, pointer, step, boxes, room, labels, syncMetal, metalLayout,
      canHit: id => metalOpen && !fl.fan && snapshot?.open === 1 && !snapshot.closing && (!id || bodies.has(id)),
      hitId(hit) {
        const id = typeof hit === "string" ? hit : roster[hit]?.id;
        return bodies.has(id) ? id : null;
      },
      resetMetal() {
        if (!native()) return;
        clearTimeout(wakeTimer);
        RookPresence.setLabels([]);
        RookPresence.sendCommand({ cmd: "orrery", open: false, crescent: false });
        RookPresence.sendCommand({ cmd: "roster", planets: [] });
        RookPresence.sendCommand({ cmd: "offset_y", value: 0 });
        metalOpen = metalCrescent = metalShowNames = layoutFresh = persistentLabels = false;
        compactLabels.clear();
        metalColors = snapshot = metalContext = null;
        roster = [];
        rosterDirty = true;
        returning.clear();
        fl.drop = 0;
      },
      setView(v) {
        if (["hover", "peek", "always", "off"].includes(v)) fl.view = v;
        if (v === "off") { bodies.clear(); fl.fan = fl.turnFire = null; fl.drawable = false; rosterDirty = true; }
      },
      // The planet_colors setting, true or false: every frame's rows and names read it.
      setColors(on) {
        if (typeof on === "boolean" && fl.planetColors !== on) {
          fl.planetColors = on;
          rosterDirty = true;
        }
      },
      // Whether a hover on the resting loop may open the crescent: flights in flight, and room to draw them.
      hoverable: () => fl.view !== "off" && fl.drawable && [...bodies.values()].some((b) => b.finishAt === null),
      info: () => ({
        stage: native() ? (metalCrescent ? "crescent" : "orrery") : fl.stage.name,
        bodies: bodies.size, out: native() ? snapshot?.open ?? 0 : fl.out,
        give: fl.give, drop: fl.drop, fan: fl.fan !== null,
        shocks: fl.shocks.length, throws: fl.throws.length, grains: n, view: fl.view,
        light: rows.subarray(0, n * 6).reduce((sum, v, k) => (k % 6 === 2 ? sum + v : sum), 0),
        held: fl.fan ? fl.fan.rows.filter((r) => r.held).length : 0,
        planets: native() ? snapshot?.planets ?? [] :
          [...bodies.values()].map((b) => ({ id: b.id, bangAt: b.bangAt, last: b.last, nameA: b.nameA })),
      }),
    };
  }

  return { create, hueOf, BANG, NEWBORN_NAME, THROW_TIME, DROP };
})();
