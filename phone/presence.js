// Rook's presence: the desktop's gold dust on a canvas, in the desktop's own forms (phone/forms.json, made by
// phone/forms.py from desktop/overlay.py and desktop/devs_pack.py). The motion follows the overlay's Scene: each grain
// on its own spring with its own delay, a slight curl in flight, a shimmer, and a few grains slipping loose once a form
// has settled. It draws as the desktop's Devs look does, in WebGL 2 (see DustGL below), and as plain squares on a 2D
// canvas where WebGL 2 is missing. On the phone, the resting loop slows down and then holds still.
"use strict";

const RookPresence = (() => {
  const REST_FPS = 20;
  const REST_FLOW_SECONDS = 45;  // After this long at rest with nothing new, the loop holds still until something happens.
  const REST_Y = -6;  // The resting loop's height in the canvas, a little above the working forms' centre.
  // The overlay's form switch (desktop/overlay.py, Scene._move): each grain's target eases from the old form to the new
  // over SWITCH_FLY s after its delay, straying up to SWITCH_SCATTER px on its own way, and grains slip loose only
  // LOOSE_SETTLE s after the last flight has ended. The springs are 1.08 times stiffer with 1.18 w damping.
  const SWITCH_FLY = 0.35;
  const SWITCH_SCATTER = 9.0;
  const LOOSE_SETTLE = 0.45;
  const STIFF = 1.08;
  const DAMP = 1.18;
  // The checks' quiet presence: the 2D canvas at one pixel to a form unit and ten frames a second, so a headless check
  // tests the page's logic without rendering the dust in software. Only a browser driven over DevTools can turn it
  // on, by defining window.rookCheckPresence before the page's scripts run (phone/check.py does). The app never sets
  // it, the server serves the same files, and the content-security policy runs no script but the app's own.
  const QUIET = window.rookCheckPresence === "quiet";
  const QUIET_FPS = 10;
  const KIND_FORMS = { sending: "breath", launching: "send_genesis", game: "sword3_a", speaking: "sphere" };
  // The tool each other kind of activity stands for. Its form is the desktop's own for that tool (forms.json
  // activities, from overlay.py ACTIVITY_FORMS). Rook's exact activity, when the page has it, is its own key there.
  const activities = { reading: "Read", searching: "WebSearch", running: "Bash", editing: "Edit",
                       waiting: "background", showing: "media", drawing: "screenshot", timing: "timer", tool: "Skill" };
  const turns = {};  // Each rotation's appearances, as the desktop's FORM_ROTATIONS counts them.

  let data = null;
  let N = 0;
  let canvas = null;
  let ctx = null;
  let dust = null;  // The WebGL renderer, or null on the 2D canvas.
  let metal = null, metalForm = "loop", compact = false, lastConfig = null, onLayout = null;
  let peek = null, spatialMotion = false;
  let observer;
  let width = 0;
  let height = 0;
  let scale = 1;
  let zoom = 1;  // The presence-only view scales the canvas up; the canvas draws this much sharper to match.
  let animateAtRest = false;
  let surfaceTop = 0;
  let anchorTop = null;  // Where the form's centre sits, in CSS px from the canvas top; null for the middle.
  let layer = null;  // Extra grains drawn with the form's own (see setLayer), and how far the presence drops.
  const forms = {};
  let g = null;  // Each grain's constants.
  let x, y, vx, vy, depth, loose, tx, ty, tb, ox, oy, ob, zn, tz, oz;  // z: each grain's depth, -1 far to 1 near.
  let restIdx = [];
  let allIdx = [];

  const view = {
    form: "loop", prev: "loop", formAt: -Infinity, mood: "resting", kind: null, thinkingSince: null,
    loosen: 0, pace: 1, intensity: 0.85, share: 0.035, extra: 0, level: 0, heard: new Array(32).fill(0),
    voice: 0, dim: 0, err: 0, changedAt: 0, clock: 0, last: null, timer: null, frame: null, reduce: false,
    // Rook's voice while it speaks: the newest level and when it came, the envelope, and a wave for each syllable.
    said: 0, saidAt: -Infinity, env: 0, envWas: 0, trough: 0, armed: false, waves: [],
  };
  // The desktop's speaking globe (overlay.py): each syllable sends a ring over the globe from EAR_POLE to the far side.
  const EAR_POLE = [0.26, -0.22, 0.94];
  const SPEAK_RIPPLE = 0.3;
  const WAVE_RISE = 0.1;
  const WAVE_GAP = 0.15;
  const WAVE_SECONDS = 1.1;
  const WAVE_WIDTH = 0.7;
  const WAVE_MAX = 6;
  const stats = { frames: 0, running: false, gl: false, metal: false, metalV2: false, orbitFit: false,
                  sceneV3: false, shimmer: false, gpuLabels: false };

  function decode(b64, k) {
    const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
    const ints = new Int16Array(bytes.buffer);
    const out = new Float32Array(ints.length);
    for (let i = 0; i < ints.length; i++) out[i] = ints[i] / k;
    return out;
  }

  function useCanvas() {
    dust = QUIET ? null : DustGL(canvas, data.look);
    stats.gl = Boolean(dust);
    if (!dust) {  // A canvas that once gave a WebGL context gives no 2D one: draw on a fresh one.
      const fresh = canvas.cloneNode();
      canvas.replaceWith(fresh);
      canvas = fresh;
      ctx = canvas.getContext("2d");
    }
    canvas.addEventListener("webglcontextlost", (e) => e.preventDefault());  // A phone may take the chip back for a while.
    canvas.addEventListener("webglcontextrestored", () => {
      dust = DustGL(canvas, data.look);
      draw();
    });
  }

  async function load(target, options = {}) {
    canvas = target;
    animateAtRest = options.animateAtRest ?? false;
    anchorTop = options.anchorTop ?? null;
    const res = await fetch("/forms.json", { cache: "force-cache" });
    data = await res.json();
    view.reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
    observer = new ResizeObserver(() => fit());
    document.addEventListener("visibilitychange", () => (document.hidden ? halt() : wake()));
    metal = !QUIET && animateAtRest && window.webkit?.messageHandlers?.rookMetalEngine;
    if (!metal) return startCanvas();
    stats.metal = stats.metalV2 = true;
    stats.running = !document.hidden;
    compact = !peek && anchorTop === 110;
    observer.observe(canvas);
    lightMode.addEventListener("change", sendTheme);
    fit();
    if (options.manifest) setManifest(options.manifest);
    sendTheme();
    sendState();
  }

  function startCanvas() {
    useCanvas();
    N = data.grains;
    const gr = data.grain;
    g = {
      omega: decode(gr.omega, 1000), delay: decode(gr.delay, 1000), curl: decode(gr.curl, 1000),
      freq: decode(gr.freq, 1000), phase: decode(gr.phase, 1000), base: decode(gr.base, 1000),
      size: decode(gr.size, 1000), tone: decode(gr.tone, 1), blue: decode(gr.blue, 1000),
    };
    for (const [name, f] of Object.entries(data.forms)) {
      if (f.type === "loop2") forms[name] = { type: f.type, along: decode(f.along, 1000), off: decode(f.off, 1000) };
      else if (f.type === "halo2") forms[name] = { type: f.type, a: decode(f.a, 1000), echo: decode(f.echo, 1), off: decode(f.off, 1000) };
      else if (f.type === "loop3") forms[name] = { type: f.type, along: decode(f.along, 1000), spread: decode(f.spread, 1000), thick: decode(f.thick, 1000) };
      else if (f.type === "halo3") forms[name] = { type: f.type, kind: decode(f.kind, 1), a: decode(f.a, 1000), pa: decode(f.pa, 1000), pb: decode(f.pb, 1000) };
      else if (f.type === "helix3") forms[name] = { type: f.type, u: decode(f.u, 10000), turn: decode(f.turn, 1), rung: decode(f.rung, 1), v: decode(f.v, 1000), oy: decode(f.oy, 1000), oz: decode(f.oz, 1000) };
      else if (f.type === "spin") forms[name] = { type: "spin", spin: f.spin, fit: f.fit, x: decode(f.x, 10), y: decode(f.y, 10), z: decode(f.z, 10) };
      else forms[name] = { type: "still", x: decode(f.x, 10), y: decode(f.y, 10), b: decode(f.b, 1000) };
    }
    [x, y, vx, vy, depth, loose, tx, ty, tb, ox, oy, ob, zn, tz, oz] = Array.from({ length: 15 }, () => new Float32Array(N));
    allIdx = Array.from({ length: N }, (_, i) => i);
    restIdx = allIdx.filter((i) => i % data.restEvery === 0);
    fit();
    targets("loop", 0, tx, ty, tb, tz);
    x.set(tx);
    y.set(ty);
    depth.set(tb);
    zn.set(tz);
    view.formAt = -10;
    observer.observe(canvas);
    wake();
  }

  function fit() {
    if (metal && spatialMotion && lastConfig && stats.running) return;
    const box = canvas.getBoundingClientRect();
    // WebGL draws at most four pixels to a form unit: enough for the soft grains, and a bound on the cost.
    const backingScale = (metal && metalScale) || window.devicePixelRatio || 1;
    const dpr = QUIET ? 1 : Math.min(dust || metal ? 4 : 3 * zoom, backingScale * zoom);
    // The stage transform scales the whole canvas after layout.
    const companion = document.body.classList.contains("companion");
    const staged = companion || document.body.classList.contains("docked");
    surfaceTop = companion ? canvas.offsetTop : 0;
    width = staged ? canvas.offsetWidth : box.width;
    height = staged ? canvas.offsetHeight : box.height;
    if (metal) {
      const config = { cmd: "configure", width: compact ? 256 : width, height: compact ? 200 : height,
                       scale: dpr, top: compact ? 100 : peek?.surface.origin_y ?? (anchorTop ?? height / 2) - surfaceTop,
                       compact, visible: stats.running };
      if (companion && !compact) config.y = surfaceTop;
      if (peek) Object.assign(config, { x: box.left, y: box.top });
      const key = JSON.stringify(config);
      if (key === lastConfig) return;
      lastConfig = key;
      sendCommand(config);
      return;
    }
    if (canvas.width !== Math.round(width * dpr)) canvas.width = Math.round(width * dpr);
    if (canvas.height !== Math.round(height * dpr)) canvas.height = Math.round(height * dpr);
    scale = dpr;
    if (data) draw();
  }

  // Where each grain belongs in a form at time t, as the overlay's _form_targets has it.
  function targets(name, t, ox_, oy_, ob_, oz_) {
    // The WebGL flight layer draws the launch wave. Both sends gather into the same rotating ball.
    const sending = name === "breath" || name === "send_genesis";
    const f = sending ? forms.sphere : forms[name] ?? forms.loop;
    const { sin, cos } = Math;
    oz_.fill(0);
    if (f.type === "loop2") {
      const flow = (t * 2 * Math.PI) / data.loopPeriod;
      for (let i = 0; i < N; i++) {
        const a = f.along[i] + flow;
        const sa = sin(a);
        const ca = cos(a);
        ox_[i] = 60 * sa;
        oy_[i] = REST_Y + 52 * sa * ca + f.off[i];
        ob_[i] = 0.55 + 0.225 * (ca + 1);
      }
    } else if (f.type === "halo2") {
      const heard = view.heard;
      const held = heard.reduce((s, v) => s + v, 0) / heard.length;
      const breath = sin((t * 2 * Math.PI) / 5.5);
      const spin = t * 0.12;
      const radius = 40 + 1.5 * breath + 7 * held;
      const p1 = t * 3.0;
      const p2 = t * 4.7;
      for (let i = 0; i < N; i++) {
        const th = f.a[i] + spin;
        const echo = f.echo[i] !== 0;
        const m = Math.abs((((th - Math.PI / 2) % (2 * Math.PI)) + 2 * Math.PI) % (2 * Math.PI) - Math.PI);
        const lv = echo ? heard[6] : heard[0];
        const wave = 0.65 * sin(12 * m + p1) + 0.35 * sin(20 * m - p2);
        const d = 16 * (lv + 0.04) * (0.4 + 0.6 * sin(th) * sin(th)) * wave;
        const r = (echo ? 31 + 4 * held : radius) + f.off[i] + d;
        ox_[i] = r * cos(th);
        oy_[i] = r * sin(th);
        ob_[i] = (echo ? 0.65 : 1.0) + 0.02 * Math.abs(d);
      }
    } else if (f.type === "loop3" || f.type === "halo3" || f.type === "helix3") {
      devsTargets(f, t, ox_, oy_, ob_, oz_);
    } else if (f.type === "spin") {
      const a = t * f.spin;
      const ca = cos(a);
      const sa = sin(a);
      const ct = cos(data.tilt);
      const st = sin(data.tilt);
      const [fit, dx, dy] = f.fit;
      const k = sending ? fit * (0.3 + 0.04 * sin(5 * t)) : fit;
      // Each wave is a ring: its angle from the pole and its strength. It fades in over its first 0.12 s and fades
      // out as it nears the far side.
      const rings = name !== "sphere" ? [] : view.waves.map(([start, loud]) => {
        const p = Math.max(0, (t - start) / WAVE_SECONDS);
        return [Math.PI * p, 0.5 * loud * smooth(p / 0.12) * cos((Math.PI / 2) * p)];
      });
      const [ex, ey, ez] = EAR_POLE;
      for (let i = 0; i < N; i++) {
        const px = f.x[i];
        const py = f.y[i];
        const pz = f.z[i];
        let x1 = px * ca + pz * sa;
        const z1 = pz * ca - px * sa;
        let y2 = py * ct - z1 * st;
        let z2 = py * st + z1 * ct;
        if (rings.length) {  // A raised cosine across each ring, so the swell has no hard edge.
          const away = Math.acos(Math.max(-1, Math.min(1, (x1 * ex + y2 * ey + z2 * ez) / 46)));
          let wave = 0;
          for (const [at, strength] of rings) {
            const u = away - at;
            if (u > -WAVE_WIDTH && u < WAVE_WIDTH) wave += strength * (1 + cos((u * Math.PI) / WAVE_WIDTH));
          }
          if (wave) {
            const swell = 1 + SPEAK_RIPPLE * wave;
            x1 *= swell;
            y2 *= swell;
            z2 = z2 * swell + 30 * wave;
          }
        }
        ox_[i] = x1 * k + dx;
        oy_[i] = y2 * k + dy;
        ob_[i] = shade(z2, 46, oz_, i);
      }
    } else {
      ox_.set(f.x);
      oy_.set(f.y);
      ob_.set(f.b);
    }
  }

  // The desktop's depth shading (devs_pack._depth_shade): far grains at 0.30, near ones up to 1.38. Writes z.
  function shade(z2, span, oz_, i) {
    const z = Math.max(-1, Math.min(1, z2 / span));
    oz_[i] = z;
    return 0.30 + 1.08 * (0.5 + 0.5 * z) ** 1.25;
  }

  // The forms the desktop rebuilt in 3D, as devs_pack.eval_targets has them: the loop, the halo with its rays, the
  // helix. Each turns in space with perspective.
  function devsTargets(f, t, ox_, oy_, ob_, oz_) {
    const { sin, cos, abs, PI } = Math;
    const heard = view.heard;
    const held = heard.reduce((s, v) => s + v, 0) / heard.length;
    const meta = data.meta[f.type === "loop3" ? "loop" : f.type === "halo3" ? "halo" : "helix"];
    let yaw;
    let pitch;
    if (f.type === "loop3") {
      yaw = meta.yaw_amp * sin(t * 0.35);
      pitch = 0.08 + meta.pitch_amp * cos(t * 0.35);
    } else if (f.type === "halo3") {
      const prec = t * meta.prec_rate;
      yaw = meta.yaw_amp * cos(prec);
      pitch = meta.pitch_amp * sin(prec);
    } else {
      yaw = meta.yaw_base + 0.10 * sin(t * 0.28);
      pitch = meta.pitch;
    }
    const cy = cos(yaw);
    const sy = sin(yaw);
    const cp = cos(pitch);
    const sp = sin(pitch);
    const persp = meta.persp;
    const put = (i, px, py, pz, lift, span, boost) => {
      const x1 = px * cy + pz * sy;
      const z1 = pz * cy - px * sy;
      const y2 = py * cp - z1 * sp;
      const z2 = py * sp + z1 * cp;
      const p = 1 / (1 - z2 / persp);
      ox_[i] = x1 * p;
      oy_[i] = lift + y2 * p;
      ob_[i] = shade(z2, span, oz_, i) * boost;
    };
    if (f.type === "loop3") {
      const flow = (t * 2 * PI) / meta.period;
      for (let i = 0; i < N; i++) {
        const a = f.along[i] + flow;
        const sa = sin(a);
        const ca = cos(a);
        put(i, 60 * sa, 54 * sa * ca + f.spread[i], 24 * ca + f.thick[i], REST_Y, 34, 1);
      }
    } else if (f.type === "halo3") {
      const breath = sin((t * 2 * PI) / 5.5);
      const spin = t * 0.24;
      const p1 = t * 3.2;
      const p2 = t * 5.0;
      for (let i = 0; i < N; i++) {
        const a = f.a[i];
        const th = a + spin;
        const c = cos(th);
        const s = sin(th);
        const pa = f.pa[i];
        const pb = f.pb[i];
        if (f.kind[i] === 0) {  // The inner rim, which never dissolves.
          const r = 33 + 1.4 * breath + 4.5 * held + pa;
          put(i, r * c, r * s, 0, 0, 42, 1.12);
        } else if (f.kind[i] === 1) {  // Two tilted bands crossing in depth.
          const r = 41 + 1.5 * breath + 5.5 * held + pb;
          const tilt = 0.36 * pa;
          put(i, r * c, r * s * cos(tilt), r * s * sin(tilt) + 3 * heard[2] * sin(4 * th + p1), 0, 42, 1.02);
        } else {  // The rays, which reach out with the voice.
          const lv = heard[Math.round(pb) % 6];
          const wave = 0.58 + 0.42 * abs(sin(6 * a + p1) * 0.65 + cos(10 * a - p2) * 0.35);
          const r = 41.5 + 5 * held + pa * (10 + 26 * lv) * wave;
          put(i, r * c, r * s, 5 * pa * sin(3 * a + p1) * (0.4 + lv), 0, 42, (0.78 + 0.45 * lv) * (1 - 0.32 * pa));
        }
      }
    } else {
      const spin = t * meta.spin;
      const twist = 0.048 * (1 + 0.12 * held);
      for (let i = 0; i < N; i++) {
        const u = f.u[i];
        const px = 68 * u;
        const lv = heard[Math.floor(abs(u) * 8)];
        const r = 22.5 * (1 - 0.28 * u ** 4) * (1 + 0.36 * lv * (0.45 + 0.55 * (1 - u * u)));
        const ph = twist * px + spin + (f.turn[i] ? PI : 0);
        const s = sin(ph);
        const c = cos(ph);
        if (f.rung[i]) put(i, px, f.v[i] * r * s, f.v[i] * r * c, 0, 28, 0.68 + 0.34 * lv);
        else put(i, px, r * s + f.oy[i], r * c + f.oz[i], 0, 28, 1.04 + 0.28 * lv);
      }
    }
  }

  // The helix's two glowing strands, as devs_pack.eval_helix_strands has them: per strand, (x, y, z, brightness,
  // level, fade) at 64 points. They fade while the grains fly to another form.
  function helixStrands(t) {
    const fade = Math.max(0, Math.min(1, 1 - view.loosen));
    if (view.form !== "helix" || fade <= 0.01) return [];
    const { sin, cos, abs, PI } = Math;
    const meta = data.meta.helix;
    const heard = view.heard;
    const held = heard.reduce((s, v) => s + v, 0) / heard.length;
    const spin = t * meta.spin;
    const yaw = meta.yaw_base + 0.10 * sin(t * 0.28);
    const cy = cos(yaw);
    const sy = sin(yaw);
    const cp = cos(meta.pitch);
    const sp = sin(meta.pitch);
    const twist = 0.048 * (1 + 0.12 * held);
    return [0, PI].map((turn) => Array.from({ length: 64 }, (_, k) => {
      const u = -1 + (2 * k) / 63;
      const px = 68 * u;
      const lv = heard[Math.min(heard.length - 1, Math.floor(abs(u) * 8))];
      const r = 22.5 * (1 - 0.28 * u ** 4) * (1 + 0.36 * lv * (0.45 + 0.55 * (1 - u * u)));
      const ph = twist * px + spin + turn;
      const py = r * sin(ph);
      const pz = r * cos(ph);
      const x1 = px * cy + pz * sy;
      const z1 = pz * cy - px * sy;
      const y2 = py * cp - z1 * sp;
      const z2 = py * sp + z1 * cp;
      const p = 1 / (1 - z2 / meta.persp);
      const z = Math.max(-1, Math.min(1, z2 / 28));
      return [x1 * p, y2 * p, z, 0.30 + 1.08 * (0.5 + 0.5 * z) ** 1.25, lv, fade * Math.min(1, (1 - abs(u)) / 0.10)];
    }));
  }

  // Which form a mood takes, as the overlay's Scene.step chooses it.
  function chooseForm(t) {
    const m = view.mood;
    if (m === "resting" || m === "quiet" || m === "dark" || m === "away") return "loop";
    if (m === "listening") return "helix";  // On the phone, listening is always the helix.
    if (m === "transcribing") return "rows";
    if (m === "speaking") return "sphere";
    if (m === "waiting") return "question";
    if (m === "error") return "sink";
    if (m === "thinking" && view.kind && view.kind !== "thinking") {
      const rotation = rotationOf(view.kind);
      if (!rotation) return KIND_FORMS[view.kind] ?? "cog2_a";
      if (rotation.includes(view.form)) return view.form;
      return rotation[((turns[rotation.join(" ")] ?? -1) + 1) % rotation.length];  // enterForm counts it.
    }
    // Plain thinking alternates the rook with each of the theme's thinking forms, as the desktop does.
    if (view.thinkingSince === null) view.thinkingSince = t;
    const turn = Math.floor((t - view.thinkingSince) / data.thinkTurn);
    const [anchor, ...others] = data.thinkForms;
    return turn % 2 === 0 ? anchor : others[Math.floor(turn / 2) % others.length];
  }

  function glide(dt, tau) {
    return 1 - Math.exp(-dt / tau);
  }

  function smooth(v) {
    const x = Math.max(0, Math.min(1, v));
    return x * x * (3 - 2 * x);
  }

  // A stand-in for Rook's voice when no level reaches the phone, as while the desk speaks: about four syllables a
  // second, each with its own loudness, and a short breath now and then.
  function syllables(t) {
    const s = t * 4.2 + 0.8 * Math.sin(t * 1.3);
    const ph = s % 1;
    const loud = 0.45 + 0.55 * Math.sin(Math.floor(s) * 12.9898) ** 2;
    return Math.sin(t * 0.7) < -0.85 || ph > 0.62 ? 0 : 0.6 * loud * Math.sin((Math.PI * ph) / 0.62);
  }

  // The desktop's voice envelope and syllable waves (overlay.Scene.step): the envelope rises in 0.04 s and falls in
  // 0.12 s, and a syllable starts when it rises WAVE_RISE from its last dip.
  function speech(t, dt) {
    const on = view.mood === "speaking";
    const raw = !on ? 0 : t - view.saidAt < 0.3 ? view.said : syllables(t);
    const said = Math.min(1, raw) ** 0.55;
    view.env += (said - view.env) * glide(dt, said > view.env ? 0.04 : 0.12);
    if (view.env < view.envWas && !view.armed) {
      view.armed = true;
      view.trough = view.env;
    }
    view.trough = Math.min(view.trough, view.env);
    if (view.armed && view.env - view.trough > WAVE_RISE && t - (view.waves.at(-1)?.[0] ?? -Infinity) >= WAVE_GAP) {
      view.waves = [...view.waves, [t, view.env]].slice(-WAVE_MAX);
      view.armed = false;
    }
    view.envWas = view.env;
    view.waves = view.waves.filter((w) => t - w[0] < WAVE_SECONDS);
    for (const w of view.waves) if (t - w[0] < 0.2) w[1] = Math.max(w[1], view.env);
    return said;
  }

  function step(t, dt) {
    const home = view.form === "loop";
    const m = view.mood;
    const level = view.level;
    view.heard.unshift(level);
    view.heard.pop();
    view.voice += (speech(t, dt) - view.voice) * glide(dt, 0.1);
    const goal = home ? 0.85 : m === "listening" ? 0.8 + 0.4 * level : m === "speaking" ? 0.9 + 0.3 * view.voice
      : m === "error" ? 0.45 : 0.9;
    view.intensity += (goal - view.intensity) * glide(dt, 0.25);
    const share = m === "thinking" && view.kind ? 0.09 : m === "thinking" ? 0.06 : 0.035;
    view.share += (share - view.share) * glide(dt, 0.8);
    view.dim += ((m === "away" || m === "dark" ? 1 : 0) - view.dim) * glide(dt, 0.4);
    view.err += ((m === "error" ? 1 : 0) - view.err) * glide(dt, 0.8);
    const form = chooseForm(t);
    if (!data.thinkForms.includes(form)) view.thinkingSince = null;
    if (form !== view.form) {
      enterForm(form);
      view.formAt = t;
      view.pace = 1;
      view.loosen = 1;
      loose.fill(-Infinity);
    }
    view.loosen *= Math.exp(-dt / 0.35);
    if ((form === "halo" || form === "helix" || form === "sphere") && t - view.formAt > 0.9) {
      // Once formed, the listening forms' and the speaking globe's grains answer the voice within a frame or two.
      view.pace += ((form === "sphere" ? 1.5 : 2.2) - view.pace) * glide(dt, 0.2);
    }
    const resting = view.form === "loop";
    view.extra += ((resting ? 0 : 1) - view.extra) * glide(dt, resting ? 0.35 : 0.15);
    const idx = resting && view.extra < 0.01 ? restIdx : allIdx;
    // Listening and speaking switch at once, so the voice never waits; so does the loop at a turn's end.
    const fly = m === "listening" || m === "speaking" || view.form === "loop" ? 0 : SWITCH_FLY;
    // The longest delay is 0.3 s. No grain slips loose while grains still fly, where a weak spring would leave it behind.
    if (!resting && view.loosen <= 0.05 && t >= view.formAt + 0.3 + fly + LOOSE_SETTLE) carryLoose(t, dt);

    targets(view.form, t, tx, ty, tb, tz);
    const moving = t - view.formAt < 0.3 + Math.max(fly, 0.3);
    if (moving) targets(view.prev, t, ox, oy, ob, oz);
    const pace = view.pace;
    // A long step splits into steps of at most 0.034 s, shorter for stiffer springs, so the springs stay stable.
    const limit = Math.min(0.034, 0.075 / (pace * STIFF));
    const steps = dt <= limit ? 1 : Math.ceil(dt / limit);
    const h = dt / steps;
    const jitter = (35 + 900 * view.loosen) * pace * pace;
    const scatter = SWITCH_SCATTER / 0.49;  // curl is at most 0.7.
    const { sin, cos } = Math;
    for (const i of idx) {
      const since = t - view.formAt - g.delay[i];
      let gx = tx[i];
      let gy = ty[i];
      if (moving && since < fly) {
        // Eased from the old form's place to the new one's, each grain straying a little on its own way and settling
        // as it arrives. With no flight (fly 0) a grain holds the old form until its delay has passed.
        const u = since <= 0 ? 0 : 1 - (1 - since / fly) ** 3;
        const s = scatter * g.curl[i] * g.curl[i] * sin(Math.PI * u);
        gx = ox[i] + (gx - ox[i]) * u + s * cos(i * 2.39996);
        gy = oy[i] + (gy - oy[i]) * u + s * sin(i * 2.39996);
        depth[i] = ob[i] + (tb[i] - ob[i]) * u;
        zn[i] = oz[i] + (tz[i] - oz[i]) * u;
      } else {
        depth[i] = tb[i];
        zn[i] = tz[i];
      }
      const w = g.omega[i] * STIFF * (view.err ? 1 - 0.6 * view.err : 1) * pace;
      const k = w * w * (loose[i] > t ? 0.03 : 1);
      const bend = since > 0 && since < 0.5 / pace ? g.curl[i] * k * 0.5 * (1 - since * 2 * pace) : 0;
      const p = t * g.freq[i] + g.phase[i];
      const jx = jitter * sin(p);
      const jy = jitter * cos(p * 2);
      for (let s = 0; s < steps; s++) {
        const dx = gx - x[i];
        const dy = gy - y[i];
        let ax = k * dx - DAMP * w * vx[i] + jx;
        let ay = k * dy - DAMP * w * vy[i] + jy;
        if (bend) {
          ax -= bend * dy;
          ay += bend * dx;
        }
        vx[i] += ax * h;
        vy[i] += ay * h;
        x[i] += vx[i] * h;
        y[i] += vy[i] * h;
      }
    }
    return idx;
  }

  function carryLoose(t, dt) {
    view.carry = (view.carry ?? 0) + N * 0.025 * dt;
    while (view.carry >= 1) {
      view.carry -= 1;
      const i = Math.floor(Math.random() * N);
      loose[i] = t + 0.8 + Math.random() * 0.8;
      vx[i] += (Math.random() * 2 - 1) * 14;
      vy[i] += (Math.random() * 2 - 1) * 14;
    }
  }

  // Cache each planet tone for the Canvas fallback.
  // Light mode is disabled across the board; Rook renders in dark mode only.
  const lightMode = { matches: false, addEventListener() {}, removeEventListener() {} };
  const planetDust = [[], []];
  function planetColor(index, light) {
    const hue = data.look.hues[Math.floor(index / 3)];
    const rgb = light && hue.light ? hue.light[index % 3] : hue.tones_lin[index % 3];
    const top = Math.max(1, ...rgb);
    const color = rgb.map((v) => Math.round(255 * (light && hue.light ? v : (v / top) ** (1 / 2.2)))).join(",");
    return `rgb(${color})`;
  }

  function metalFailed() {
    if (!metal) return;
    const bridge = metal;
    metal = null;
    stats.metal = stats.metalV2 = false;
    stats.sceneV3 = stats.shimmer = stats.orbitFit = stats.gpuLabels = stats.neuralSynapse = false;
    uploaded.clear();
    pending.length = 0;
    try { bridge.postMessage({ cmd: "stop" }).catch(() => {}); } catch {}
    observer.disconnect();
    lightMode.removeEventListener("change", sendTheme);
    document.getElementById("presence-form")?.prepend(canvas);
    startCanvas();
  }

  // Keep the current scene while the first layout negotiates capabilities. One JS turn publishes one revision.
  const scene = { mode: "overlay", voice: { state: "rest" }, threads: [], orrery: { want_open: false,
    crescent: false, persistent_labels: false, hovered_thread_id: null }, theme: "dark", colors: "gold", rest_y: 0, form_y: 0,
    orbit_y: 0, loop_scale: 1, offset_y: 0, viewport: "auto", origin: null, orbit_fit: {} };
  let revision = 0, eventId = 0, scheduled = null;
  const pending = [];

  let names = [], labelScale = 1, metalScale = 0, labelsQueued = false;
  const uploaded = new Map();
  const inks = {
    dark: [[255, 233, 180], [186, 242, 204], [163, 194, 255], [252, 194, 153]],
    light: [[23, 32, 51], [18, 82, 46], [26, 64, 158], [117, 56, 31]],
  };

  function setLabels(next = names) {
    names = next;
    if (!stats.gpuLabels) return;
    for (const thread_id of [...uploaded.keys()]) {
      if (names.some(l => l.thread_id === thread_id)) continue;
      uploaded.delete(thread_id);
      sendCommand({ cmd: "clear_label", thread_id });
    }
    // Publish a new roster before its bitmaps. Rust discards entries outside the current roster.
    if (scheduled) {
      if (!labelsQueued) {
        labelsQueued = true;
        queueMicrotask(() => { labelsQueued = false; setLabels(); });
      }
      return;
    }
    const theme = scene.theme;
    for (const { thread_id, text, font, hue } of names) {
      const command = { cmd: "set_label", thread_id, text, font, size: 15,
                        color: inks[theme][hue], theme, scale: labelScale };
      const key = JSON.stringify(command);
      if (uploaded.get(thread_id) === key) continue;
      uploaded.set(thread_id, key);
      sendCommand(command).then(ok => {
        if (!ok && uploaded.get(thread_id) === key) uploaded.delete(thread_id);
      });
    }
  }

  function publish() {
    if (!scheduled) {
      // A direct command can flush this batch before its microtask runs. Both share the same reply.
      let sent;
      const flush = () => sent ??= sendSnapshot();
      scheduled = { flush, promise: Promise.resolve().then(flush) };
    }
    return scheduled.promise;
  }

  function sendSnapshot() {
    scheduled = null;
    const snapshot = { cmd: "snapshot", revision: ++revision, ...scene, reduced_motion: view.reduce,
                       voice: { ...scene.voice }, orrery: { ...scene.orrery } };
    delete scene.voice.level;
    delete scene.voice.rms;
    if (scene.voice.diagram) scene.voice = { keep: true };
    // Rust's atlas.retain() discards labels for threads absent from snapshot.threads; mirror that here
    // so returning threads (e.g. after Panel closes) always re-upload their bitmaps instead of disappearing.
    const live = new Set(snapshot.threads.map(t => t.id));
    for (const id of [...uploaded.keys()]) if (!live.has(id)) uploaded.delete(id);
    const sent = postCommand(snapshot);
    for (const event of pending.splice(0)) postCommand(event);
    return sent;
  }

  let shimmerStart = -Infinity;
  function sendCommand(command) {
    if (!metal && command.cmd === "shimmer" && data) {
      shimmerStart = performance.now();
      if (view.reduce) {
        const pulse = () => {
          if (document.hidden) return;
          draw();
          if (performance.now() - shimmerStart < 400) view.frame = requestAnimationFrame(pulse);
          else view.frame = null;
        };
        cancelAnimationFrame(view.frame);
        view.frame = requestAnimationFrame(pulse);
      } else wake();
      return true;
    }
    if (!metal) return;
    const { cmd, ...args } = command;
    switch (cmd) {
      case "configure":
        scene.bounds = { width: args.width, height: args.height };
        if (labelScale !== args.scale) {
          labelScale = args.scale;
          setLabels();
        }
        if (stats.sceneV3) publish();
        return postCommand(command);
      case "mode": scene.mode = args.value; return stats.sceneV3 && publish();
      case "state": case "form": case "activity": scene.voice = args; break;
      case "frame": scene.voice = { frame: args }; break;
      case "diagram": scene.voice = { diagram: args }; break;
      case "clear": case "step": case "manifest":
        scheduled?.flush();
        if (cmd === "clear") scene.voice = { state: "rest" };
        return postCommand(command);
      case "mic_rms": scene.voice.rms = args.value; break;
      case "speech_level": scene.voice.level = args.value; break;
      case "theme": scene.theme = "dark"; setLabels(); break;
      case "colors": case "rest_y": case "orbit_y": case "form_y":
      case "loop_scale": case "offset_y": case "viewport": scene[cmd] = args.value; break;
      case "orbit_fit2": scene.orbit_fit = args; break;
      case "origin":
        scene.origin = args.x == null ? null : args;
        if (args.x == null && stats.sceneV3) {
          scheduled?.flush();
          return postCommand(command);
        }
        break;
      case "roster":
        scene.threads = args.planets.map(({ seat, ...planet }) => planet);
        break;
      case "orrery":
        Object.assign(scene.orrery, { want_open: args.open, crescent: args.crescent,
                                     persistent_labels: args.persistent_labels ?? false });
        break;
      case "hover":
        scene.orrery.hovered_thread_id = stats.sceneV3 ? args.thread_id : scene.threads[args.index]?.id ?? null;
        break;
      case "shimmer":
        if (!stats.shimmer) return false;
        if (!stats.sceneV3) return postCommand(command);
        return sendCommand({ cmd: "effect", effect: "shimmer", kind: "containment_break" });
      case "effect":
        if (!stats.sceneV3) return false;
        pending.push({ ...command, event_id: ++eventId });
        return publish();
      default: return postCommand(command);
    }
    return stats.sceneV3 ? publish() : postCommand(command);
  }

  async function postCommand(command) {
    if (!metal) return;
    try {
      const result = await metal.postMessage(command);
      if (result === true || command.cmd === "hit_test" && (Number.isInteger(result) || typeof result === "string")) return result;
      console.warn("Rook Metal rejected command", command.cmd);
    } catch (error) {
      console.warn("Rook Metal command failed", command.cmd, error);
    }
    if (command.cmd === "configure") metalFailed();
    return false;
  }

  function sendTheme() {
    sendCommand({ cmd: "theme", value: "dark" });
  }

  function sendState() {
    let state = view.mood;
    if (state === "resting") state = "rest";
    else if (state === "dark" || state === "away") state = "quiet";
    else if (state === "thinking" && view.kind && view.kind !== "thinking") {
      if (view.kind === "sending" || view.kind === "launching") return sendCommand({ cmd: "form", form: KIND_FORMS[view.kind] });
      else if (view.kind === "speaking") state = "speaking";
      else if (view.kind === "game") return sendCommand({ cmd: "form", form: "sword3_a" });
      else return sendCommand({ cmd: "activity", activity: activities[view.kind] ?? view.kind });
    }
    sendCommand({ cmd: "state", state });
  }

  function sendPeekGeometry() {
    if (!stats.orbitFit) return;
    const surface = peek?.surface;
    sendCommand({ cmd: "orbit_y", value: -(peek?.fy ?? 0) });
    if (!spatialMotion) {
      sendCommand(surface ? { cmd: "origin", x: surface.origin_x, y: surface.origin_y } : { cmd: "origin" });
    }
    sendCommand({ cmd: "orbit_fit2", ...peek?.orbit });
  }

  function setSpatialMotion(active) {
    spatialMotion = active;
    if (!active && metal) {
      lastConfig = null;
      fit();
      sendPeekGeometry();
    }
  }

  function setPeek(layout) {
    const previous = peek;
    peek = layout;
    if (!data) return;
    if (peek && !window.rookSpatialFrames) compact = false;
    if (metal && spatialMotion && previous && peek && previous.fy === peek.fy) return;
    fit();
    if (!metal) return;
    // offset_y follows the working form. Cancel it for the parked loop and both orbit lanes.
    const dy = peek?.fy ?? 0;
    sendCommand({ cmd: "offset_y", value: dy });
    sendCommand({ cmd: "rest_y", value: -dy });
    sendPeekGeometry();
  }

  // Each sculpted choreography and the engine capability that draws it. stats.neuralSynapse means any of them.
  const SCULPTED = { neural_synapse: "neural_synapse_v1", koi_pond: "koi_pond_v1" };
  let sculptedSupport, selectedManifest, manifestKey = "null", reportedFallback = false;
  function setManifest(manifest) {
    if (manifest?.kind !== "points") manifest = null;
    selectedManifest = manifest;
    const need = SCULPTED[manifest?.choreography];
    if (need && metal && sculptedSupport === undefined) return;
    if (need && (!metal || !sculptedSupport.includes(need))) {
      if (!reportedFallback) console.warn(`The particle engine lacks ${manifest.title || "this theme's"} support. Using Devs.`);
      reportedFallback = true;
      manifest = null;
    }
    stats.neuralSynapse = Boolean(SCULPTED[manifest?.choreography]);
    const key = JSON.stringify(manifest);
    if (key === manifestKey) return;
    manifestKey = key;
    sendCommand({ cmd: "manifest", manifest });
  }

  function onMetalLayout(layout) {
    if (!metal) return;
    const support = Object.values(SCULPTED).filter((cap) => layout.capabilities?.includes(cap));
    if (sculptedSupport?.join() !== support.join()) {
      sculptedSupport = support;
      if (selectedManifest) setManifest(selectedManifest);
    }
    metalForm = layout.form;
    const hadLabels = stats.gpuLabels;
    stats.gpuLabels = layout.capabilities?.includes("gpu_labels_v3") ?? false;
    if (hadLabels && !stats.gpuLabels) uploaded.clear();
    stats.shimmer = layout.capabilities?.includes("shimmer") ?? false;
    if (!stats.sceneV3 && layout.capabilities?.includes("scene_snapshot_v3")) {
      stats.sceneV3 = true;
      publish();
    }
    const supported = layout.capabilities?.includes("orbit_fit2") ?? false;
    if (supported !== stats.orbitFit) {
      stats.orbitFit = supported;
      if (peek) sendPeekGeometry();
    }
    const small = anchorTop === 110 && layout.compact && !layout.active &&
      (!peek ? !layout.offset_y : window.rookSpatialFrames === true && layout.form === "loop");
    if (compact !== small) {
      compact = small;
      fit();
    }
    onLayout?.(layout);
    if (!hadLabels && stats.gpuLabels) setLabels();
  }

  // The overlay's grain model for the dark theme: additive squares, bucketed by tone and by one of seven levels.
  const buckets = Array.from({ length: 32 }, () => []);
  const drawn = { N: 0, extra: null, extraN: 0, top: 0 };  // One frame's arguments to DustGL, kept so a frame makes none.
  // The layer's grains this frame: x, y, light, z, vx, vy each, and each one's tint in hues (see setLayer).
  let extra = { rows: null, hues: null, count: 0, offsetY: 0 };
  function draw(idx = view.form === "loop" && view.extra < 0.01 ? restIdx : allIdx) {
    // The form's centre on the canvas, in CSS px from its top, dropped by the layer's offset.
    const left = peek?.surface.origin_x ?? width / 2;
    const top = peek ? peek.surface.origin_y : (anchorTop ?? height / 2) - surfaceTop + extra.offsetY;
    const formY = peek ? (view.form === "loop" ? -REST_Y : peek.fy) : 0;
    // ContainmentBreak affects emitted colour only. The springs and the flight layer keep their own light.
    const p = (performance.now() - shimmerStart) / 400;
    const envelope = p < 1 ? smooth(p / 0.12) * (1 - smooth((p - 0.82) / 0.18)) : 0;
    const front = envelope ? -112 + 224 * p : 0;
    if (dust) {
      if (data) {
        Object.assign(drawn, { N, x, y, vx, vy, depth, zn, g, idx, width, height, scale, t: view.clock, left, top, formY,
                               intensity: view.intensity * (1 - 0.55 * view.dim), share: view.share, err: view.err,
                               strands: helixStrands(view.clock), extra: extra.rows, extraHues: extra.hues,
                               extraN: extra.count, light: lightMode.matches, front, envelope, reduce: view.reduce });
        dust.draw(drawn);
      }
      stats.frames += 1;
      return;
    }
    if (!ctx) return;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.setTransform(scale, 0, 0, scale, left * scale, (top + formY) * scale);
    ctx.globalCompositeOperation = "lighter";
    for (const b of buckets) b.length = 0;
    const sparks = [];
    const intensity = view.intensity * 7 * (1 - 0.55 * view.dim);
    for (const i of idx) {
      const level = Math.floor(g.base[i] * depth[i] * intensity * (i % data.restEvery === 0 ? 1 : view.extra));
      if (level <= 0) continue;
      const colour = g.blue[i] < view.share ? 3 : g.tone[i];
      buckets[colour * 8 + Math.min(7, level)].push(i);
      if (g.base[i] > 0.85) sparks.push(i);
    }
    const tones = [...data.tones, data.blueTone];
    const grey = view.dim * 0.6;
    function grain(i, size, r, green, b, alpha) {
      if (envelope && i < 640) {
        const d = (x[i] - front) / 15;
        const shine = envelope * (view.reduce ? 1 : Math.exp(-d * d));
        const peak = Math.max(r, green, b);
        const rgb = [r, green, b].map((v, k) => lightMode.matches
          ? v + (data.look.highlight_target[k] - v) * 0.4 * shine
          : (v + ([1, 0.89, 0.64][k] * peak - v) * 0.12 * shine) * (1 + 1.15 * shine));
        ctx.fillStyle = `rgba(${rgb.map(v => Math.round(255 * v)).join(",")},${alpha})`;
        ctx.fillRect(x[i] - size / 2, y[i] - size / 2, size, size);
      } else ctx.rect(x[i] - size / 2, y[i] - size / 2, size, size);
    }
    for (let c = 0; c < 4; c++) {
      let [r, gg, b] = tones[c].map((v, k) => v + (data.ember[k] - v) * view.err);
      const mean = (r + gg + b) / 3;
      [r, gg, b] = [r, gg, b].map((v) => v + (mean - v) * grey);
      for (let level = 1; level < 8; level++) {
        const bucket = buckets[c * 8 + level];
        if (!bucket.length) continue;
        ctx.beginPath();
        for (const i of bucket) grain(i, g.size[i], r, gg, b, level / 7);
        ctx.fillStyle = `rgba(${Math.round(r * 255)},${Math.round(gg * 255)},${Math.round(b * 255)},${level / 7})`;
        ctx.fill();
      }
    }
    const [sr, sg, sb] = data.spark;
    const sparkAlpha = data.sparkAlpha * view.intensity * (1 - view.dim);
    ctx.beginPath();
    for (const i of sparks) grain(i, 3.6, sr, sg, sb, sparkAlpha);
    ctx.fillStyle = `rgba(${Math.round(sr * 255)},${Math.round(sg * 255)},${Math.round(sb * 255)},${sparkAlpha})`;
    ctx.fill();
    // The layer's grains as soft squares in gold blended into their tint by its weight, bowed through its bridge as
    // DustGL's tint() is, their light as alpha.
    const tints = [data.tones[1], ...(data.look?.hues || []).map((h) => {
      const top = Math.max(...h.tones_lin[1]);
      return h.tones_lin[1].map((v) => (v / top) ** (1 / 2.2));
    })];
    const bows = [[0, 0, 0], ...(data.look?.hues || []).map((h) => {
      const top = Math.max(...h.tones_lin[1]);
      return (h.bridge_lin || [0, 0, 0]).map((v) => v / top);
    })];
    const light = lightMode.matches, colors = planetDust[Number(light)];
    if (formY) ctx.translate(0, -formY);
    for (let j = 0; j < extra.count; j++) {
      const k = j * 6;
      const a = Math.min(1, extra.rows[k + 2] * view.intensity * 0.8);
      if (a <= 0.01) continue;
      const s = 1.6 + 0.5 * extra.rows[k + 3];
      const h = extra.hues?.[j] ?? 0;
      if (h < -16) continue;  // The 2D fallback draws only the dust.
      if (h <= -1 && Math.floor(-h) <= 3 * (tints.length - 1)) {
        const index = Math.floor(-h) - 1;
        const px = extra.rows[k], py = extra.rows[k + 1];
        ctx.globalAlpha = a;
        if (light && index === 2) {
          ctx.fillStyle = "rgba(36,61,82,0.72)";
          ctx.fillRect(px - s / 2, py - s / 2, s + 0.7, s + 0.7);
        }
        ctx.fillStyle = colors[index] ??= planetColor(index, light);
        ctx.fillRect(px - s / 2, py - s / 2, s, s);
        ctx.globalAlpha = 1;
        continue;
      }
      const hk = h > 0 ? h % 1 : 0, [r0, g0, b0] = tints[0];
      const [r1, g1, b1] = tints[Math.floor(h)] || tints[0], [qr, qg, qb] = bows[Math.floor(h)] || bows[0];
      const bow = hk * (1 - hk);
      const lr = r0 + (r1 - r0) * hk + bow * qr, lg = g0 + (g1 - g0) * hk + bow * qg, lb = b0 + (b1 - b0) * hk + bow * qb;
      ctx.fillStyle = `rgba(${Math.round(lr * 255)},${Math.round(lg * 255)},${Math.round(lb * 255)},${a})`;
      ctx.fillRect(extra.rows[k] - s / 2, extra.rows[k + 1] - s / 2, s, s);
    }
    ctx.globalCompositeOperation = "source-over";
    stats.frames += 1;
  }

  // The phone slows down once the loop settles. Both hosts stop drawing frames while hidden.
  function settled(t) {
    return view.form === "loop" && t - view.formAt > 3 && view.extra < 0.01;
  }

  function tick(stamp) {
    view.frame = null;
    view.timer = null;
    const now = stamp / 1000;
    const dt = view.last === null ? 1 / 60 : Math.min(0.1, Math.max(0, now - view.last));
    view.last = now;
    view.clock += dt;
    const t = view.clock;
    const idx = step(t, dt);
    if (layer) extra = layer(t, dt);
    draw(idx);
    if (document.hidden) return halt();
    const rest = !animateAtRest && settled(t);
    if (rest && t - view.changedAt > REST_FLOW_SECONDS) return halt();
    const fps = QUIET ? QUIET_FPS : rest ? REST_FPS : 0;
    if (fps) view.timer = setTimeout(() => { view.frame = requestAnimationFrame(tick); }, 1000 / fps);
    else view.frame = requestAnimationFrame(tick);
  }

  function halt() {
    if (view.frame !== null) cancelAnimationFrame(view.frame);
    clearTimeout(view.timer);
    view.frame = null;
    view.timer = null;
    view.last = null;
    stats.running = false;
    if (metal) fit();
  }

  function wake() {
    if (!data || document.hidden) return;
    if (metal) {
      stats.running = true;
      fit();
      return;
    }
    view.changedAt = view.clock;
    if (view.reduce) {
      // No flight: the grains take their places at once, drawn once.
      const form = chooseForm(view.clock);
      if (form !== view.form) enterForm(form);
      view.extra = view.form === "loop" ? 0 : 1;
      view.intensity = 0.85;
      targets(view.form, 0, tx, ty, tb, tz);
      x.set(tx);
      y.set(ty);
      depth.set(tb);
      zn.set(tz);
      draw();
      return;
    }
    if (view.frame === null && view.timer === null) {
      stats.running = true;
      view.frame = requestAnimationFrame(tick);
    }
  }

  function rotationOf(kind) {
    return view.mood === "thinking" && kind && kind !== "thinking" ? data.activities[activities[kind] ?? kind] : null;
  }

  // The swarm takes a new form. A rotation's next appearance takes its next form.
  function enterForm(form) {
    const rotation = rotationOf(view.kind);
    if (rotation?.includes(form) && !rotation.includes(view.form)) {
      const key = rotation.join(" ");
      turns[key] = (turns[key] ?? -1) + 1;
    }
    view.prev = view.form;
    view.form = form;
  }

  // mood: resting, quiet, listening, transcribing, thinking, speaking, waiting, error, dark or away. kind: the newest
  // activity's kind while thinking.
  function set(mood, kind = null) {
    if (mood === view.mood && kind === view.kind) return;
    view.mood = mood;
    view.kind = kind;
    if (metal) sendState();
    wake();
  }

  function setLevel(value) {
    view.level = Math.max(0, Math.min(1, value));
    if (metal && view.mood === "listening") {
      const send = stats.sceneV3 && !scheduled ? postCommand : sendCommand;
      send({ cmd: "mic_rms", value: view.level });
    }
  }

  // Rook's own speech level as it plays on this phone, 0 to 1, about every 50 ms.
  function setSpeech(value) {
    view.said = Math.max(0, Math.min(1, value));
    view.saidAt = view.clock;
    if (metal && view.mood === "speaking") {
      const send = stats.sceneV3 && !scheduled ? postCommand : sendCommand;
      send({ cmd: "speech_level", value: view.said });
    }
  }

  // A layer draws grains of its own with the form's, as the desktop's flights do (phone/flights.js): fn(t, dt) returns
  // { rows, hues, count, offsetY }, rows a Float32Array of count grains (x, y, light, z, vx, vy) about the resting loop's
  // centre (form units: the loop's centre is at (0, REST_Y)), hues each grain's tint (0 gold, k the look's
  // hues[k - 1], negative for a planet tone or a globe) or null, and offsetY how far down the whole presence draws.
  function setLayer(fn, layout = null) {
    layer = fn;
    onLayout = layout;
    if (!fn) extra = { rows: null, hues: null, count: 0, offsetY: 0 };
    wake();
  }

  function setZoom(value) {
    zoom = value;
    if (canvas) fit();
  }

  function form() {
    if (metal) return metalForm;
    return view.reduce || !data ? view.form : chooseForm(view.clock);
  }

  // The desktop's label for Rook's exact activity (overlay.py ACTIVITY_LABELS), and whether it has a form of its own
  // here: a send's form shows only with its fan, so a send tool has none.
  function linux(name) {
    return { label: data?.activityLabels[name], form: Boolean(data?.activities[name]) };
  }

  return { load, set, setLevel, linux, setSpeech, setZoom, setLayer, setPeek, setSpatialMotion, form, stats, wake, halt,
           sendCommand, setManifest, setLabels, labelScale: () => labelScale, _onMetalLayout: onMetalLayout, _metalFailed: metalFailed,
           _onMetalScale: value => { if (metal) { metalScale = value; fit(); } },
           waves: () => view.waves.length, forms: () => Object.keys(data?.forms ?? forms), restY: REST_Y };
})();
window.RookPresence = RookPresence;

// The Devs look in WebGL 2, after the desktop's _DustGL (desktop/overlay.py): each grain a soft round sprite added into
// a half-float buffer, brighter and larger near, smaller and dimmer far; about a tenth of the grains hot sparkles that
// twinkle, each with a wider faint halo; a glint where a grain faces the light; a streak on fast grains. A small glow
// (a two-level Kawase blur of the brightest parts only) goes on top, and a warm tone curve brings it to the screen,
// bold and gold, never clipped to white. Returns null where WebGL 2 or a half-float buffer is missing.
function DustGL(canvas, look) {
  const gl = canvas.getContext("webgl2", { alpha: true, premultipliedAlpha: true, antialias: false, depth: false,
                                           stencil: false, powerPreference: "low-power" });
  if (!gl || !gl.getExtension("EXT_color_buffer_float")) return null;
  const f = (v) => Number(v).toFixed(4);
  const v3 = (v) => `vec3(${f(v[0])}, ${f(v[1])}, ${f(v[2])})`;
  const dk = look.dark;
  const [t0, t1, t2] = dk.tones_lin;
  const sparkCut = Math.round(look.sparkle_fraction * 100);
  // The agent families' tints (phone/flights.js hueOf): a layer grain of hue k draws the look's hues[k - 1].
  const hues = look.hues || [];
  // A cached form pack may predate the surface shader. Keep its WebGL dust.
  const world = look.world?.includes("vec4 globe(") ? look.world : "";
  const table = (name, list, empty = 1) => {
    const rows = list.length ? list : Array.from({ length: empty }, () => [0, 0, 0]);
    return `const vec3 ${name}[${rows.length}] = vec3[](${rows.map(v3).join(", ")});`;
  };
  // tint() melts gold into a hue evenly (in square-root light) and bows its middle through the hue's bridge, so a far
  // hue stays clear and luminous there instead of passing through grey (desktop/overlay.py _build_soft_shaders).
  const HUE_GLSL = `${table("HUE_TONES", hues.flatMap((h) => h.tones_lin), 3)}
${table("HUE_LIGHT", hues.flatMap((h) => h.light ? h.light.map((rgb) => rgb.map((v) => v ** 2.2)) : h.tones_lin), 3)}
${table("HUE_SPARK", hues.map((h) => h.spark_lin))}
${table("HUE_BRIDGE", hues.map((h) => h.bridge_lin || [0, 0, 0]))}
vec3 tint(vec3 g, vec3 h, float w, vec3 br) {
  vec3 m = mix(sqrt(max(g, 0.0)), sqrt(max(h, 0.0)), w);
  return m * m + w * (1.0 - w) * br;
}`;

  const GRAIN_VERT = `#version 300 es
layout(location = 0) in vec4 a0;  // x, y, depth brightness, z
layout(location = 1) in vec2 a1;  // vx, vy
layout(location = 2) in vec3 a2;  // base, tone, blue rank
layout(location = 3) in float a3;  // tint: 0 Rook's gold, k + w the look's hues[k - 1] blended in by w
uniform int spark;
uniform bool light_mode;
uniform float intensity, share, scale, err, u_time;
uniform vec4 shimmer;
uniform vec2 origin, size_px;
out vec2 v_uv;
flat out vec3 v_col;
flat out float v_shadow;
flat out vec4 v_world;
${HUE_GLSL}
void main() {
  float b = a2.x;
  int hue = clamp(int(a3), 0, ${hues.length});
  float hk = hue > 0 ? fract(a3) : 0.0;
  int planetTone = int(-a3) - 1;
  bool planet = planetTone >= 0 && planetTone < ${3 * hues.length};
  int family = int(-a3) - 16;
  bool body = family > 0 && family <= 6;
  int hi = max(hue, 1) - 1;
  float d_val = a0.z;
  uint gid = uint(gl_InstanceID);
  bool is_spark = ((gid * 2654435761u) % 100u) < ${sparkCut}u;
  v_shadow = 0.0;
  v_world = vec4(0.0);
  if (d_val <= 0.002 || (spark == 1 && (body || planet || !is_spark))) {
    gl_Position = vec4(-2.0, -2.0, 0.0, 1.0);
    v_uv = vec2(0.0);
    v_col = vec3(0.0);
    return;
  }
  float zi = clamp(a0.w, -1.0, 1.0);
  float tw = is_spark ? (0.68 + 0.56 * (0.5 + 0.5 * sin(u_time * ${f(look.twinkle_rate)} + float(gid) * 1.6180339887))) : 1.0;
  float rad;
  vec3 col;
  vec3 ember = ${v3(dk.ember_lin)};
  vec3 sp_col = mix(tint(${v3(dk.spark_lin)}, HUE_SPARK[hi], hk, HUE_BRIDGE[hi]), ember, err);
  float stretch = 0.0;
  vec2 vdir = vec2(1.0, 0.0);
  if (body) {
    v_world = vec4(float(family), a1.y, a1.x, a0.w);
    rad = fract(-a3) * 64.0 * scale;
    col = vec3(d_val * intensity);
  } else if (planet) {
    rad = (1.30 + 0.45 * b) * scale;
    vec3 pigment = light_mode ? HUE_LIGHT[planetTone] : HUE_TONES[planetTone];
    col = mix(pigment, ember, err) * d_val * intensity * 1.15;
  } else if (spark == 1) {
    rad = ${f(look.spark_radius_px)} * scale;
    col = sp_col * (0.28 * tw * d_val * intensity);
  } else {
    float d_nom = (${f(look.sprite_base_px)} + ${f(look.sprite_span_px)} * b) * (is_spark ? 1.08 : 1.0);
    float d_floor = zi < -0.15 ? ${f(look.sprite_far_floor_px)} : ${f(look.sprite_floor_px)};
    rad = 0.5 * max(d_floor, d_nom * (1.0 + ${f(look.depth_size_gain)} * zi)) * scale;
    float norm_b = clamp((b - 0.18) / 0.82, 0.0, 1.0);
    int t = 0;
    if (is_spark) {
      col = sp_col * ((0.72 + 0.28 * norm_b) * ${f(look.sparkle_boost)} * tw * d_val * intensity * ${f(look.energy_gain)});
    } else {
      t = a2.z < min(share, ${f(look.blue_max_share)}) ? 3 : int(a2.y);
      col = t == 3 ? ${v3(dk.accent_lin)} : t == 0 ? ${v3(t0)} : t == 1 ? ${v3(t1)} : ${v3(t2)};
      col = mix(col, ember, err);
      if (t < 3 && zi != 0.0) {  // The gold's warmth by depth; a tint keeps its own.
        col.g = clamp(col.g * (1.0 + 0.12 * zi), 0.34, 0.95);
        col.b = clamp(col.b * (1.0 + 0.28 * zi), 0.03, 0.60);
      }
      if (t < 3 && hk > 0.0) col = tint(col, mix(HUE_TONES[3 * hi + t], ember, err), hk, HUE_BRIDGE[hi]);
      col *= (0.38 + 0.50 * norm_b) * d_val * intensity * ${f(look.energy_gain)};
    }
    if (is_spark || t < 3) {
      float h1 = float((gid * 1597334677u) & 65535u) / 32768.0 - 1.0;
      float h2 = float((gid * 3812015801u) & 65535u) / 32768.0 - 1.0;
      vec3 nrm = normalize(vec3(a0.x / 52.0 + 0.55 * h1, a0.y / 52.0 + 0.55 * h2,
                                max(0.05, 0.65 + 0.55 * zi) + 0.25 * sin(u_time * 0.9 + float(gid) * 0.73)));
      float ndh = dot(nrm, vec3(-0.30, -0.42, 0.856));
      if (ndh > 0.55) col += mix(tint(vec3(1.0, 0.84, 0.44), HUE_SPARK[hi], hk, HUE_BRIDGE[hi]), ember, err)
        * (pow(ndh, 20.0) * 1.45 * ${f(look.glint_strength)} * d_val * intensity * ${f(look.energy_gain)});
    }
    float spd = length(a1);
    if (spd > 18.0) {
      stretch = min(1.35, ((spd - 18.0) / 145.0) * ${f(look.streak_strength)});
      vdir = a1 / spd;
    }
  }
  // Layer grains have a rank above the form's 0..1 range. Give them contrast on paper.
  if (light_mode && !body && a2.z > 1.0 && spark == 0) {
    rad *= 1.25;
    v_shadow = min(0.72, (planetTone == 2 ? 0.9 : 0.6) * d_val * intensity);
  }
  vec2 corner = vec2(gl_VertexID & 1, gl_VertexID >> 1) * 2.0 - 1.0;
  vec2 centre = origin + a0.xy * scale;
  float r_maj = rad * (1.0 + stretch);
  float r_min = rad / sqrt(1.0 + 0.50 * stretch);
  vec2 offs = vdir * (corner.x * (r_maj + 0.5)) + vec2(-vdir.y, vdir.x) * (corner.y * (r_min + 0.5));
  vec2 p = (centre + offs) / size_px * 2.0 - 1.0;
  gl_Position = vec4(p.x, -p.y, 0.0, 1.0);
  v_uv = vec2(corner.x * ((r_maj + 0.5) / r_maj), corner.y * ((r_min + 0.5) / r_min));
  if (shimmer.y > 0.0 && float(gid) < shimmer.w) {
    float d = (a0.x - shimmer.x) / 15.0;
    float shine = shimmer.y * (shimmer.z > 0.0 ? 1.0 : exp(-d*d));
    vec3 gold = vec3(1.0, 0.89, 0.64) * max(col.r, max(col.g, col.b));
    col = light_mode ? mix(col, ${v3(look.highlight_target)}, 0.40 * shine)
                     : mix(col, gold, 0.12 * shine) * (1.0 + 1.15 * shine);
  }
  v_col = col;
}`;
  const GRAIN_FRAG = `#version 300 es
precision highp float;
precision highp int;
in vec2 v_uv;
flat in vec3 v_col;
flat in float v_shadow;
flat in vec4 v_world;
uniform int spark;
uniform bool light_mode;
${HUE_GLSL}
${world ? table("GOLD_LIGHT", [look.light.amber_far, look.light.amber_mid, look.light.sparkle_core]
  .map((rgb) => rgb.map((v) => v ** 2.2))) : ""}
${world}
out vec4 result;
void main() {
  float u2 = dot(v_uv, v_uv);
  if (u2 >= 1.0) discard;
  if (v_world.x > 0.0) {
    ${world ? "result = globe(v_uv, v_world, v_col.x, light_mode);" : "discard;"}
    return;
  }
  // Keep the soft edge of each layer grain in the buffer's alpha channel.
  float shadow = 0.0;
  if (v_shadow > 0.0) {
    vec2 offset = v_uv - vec2(0.16, 0.20);
    shadow = v_shadow * (1.0 - smoothstep(0.04, 0.80, dot(offset, offset)));
    u2 = min(1.0, u2 * 1.25 * 1.25);
  }
  float w = exp((spark == 1 ? -${f(look.spark_k)} : -${f(look.gaussian_k)}) * u2) * (1.0 - u2);
  result = vec4(v_col * w, shadow);
}`;
  const STRAND_VERT = `#version 300 es
layout(location = 0) in vec3 a_pos;  // x, y in pixels, across from -1 to 1
layout(location = 1) in vec3 a_col;
uniform vec2 size_px;
out float v_across;
out vec3 v_col;
void main() {
  vec2 p = a_pos.xy / size_px * 2.0 - 1.0;
  gl_Position = vec4(p.x, -p.y, 0.0, 1.0);
  v_across = a_pos.z;
  v_col = a_col;
}`;
  const STRAND_FRAG = `#version 300 es
precision highp float;
precision highp int;
in float v_across;
in vec3 v_col;
out vec4 result;
void main() {
  float u2 = v_across * v_across;
  if (u2 >= 1.0) discard;
  result = vec4(v_col * exp(-4.0 * u2) * (1.0 - u2), 0.0);
}`;
  const FULL_VERT = `#version 300 es
void main() { gl_Position = vec4(vec2(gl_VertexID & 1, gl_VertexID >> 1) * 4.0 - 1.0, 0.0, 1.0); }`;
  const DOWN_FRAG = `#version 300 es
precision highp float;
precision highp int;
uniform sampler2D src_tex;
uniform vec2 half_px;
uniform int soft_knee;
out vec4 result;
void main() {
  vec2 uv = gl_FragCoord.xy / vec2(textureSize(src_tex, 0)) * 2.0;
  vec3 c = texture(src_tex, uv).rgb * 4.0 + texture(src_tex, uv - half_px).rgb + texture(src_tex, uv + half_px).rgb
         + texture(src_tex, uv + vec2(half_px.x, -half_px.y)).rgb + texture(src_tex, uv + vec2(-half_px.x, half_px.y)).rgb;
  c *= 0.125;
  if (soft_knee == 1) {
    float ex = max(0.0, dot(c, vec3(0.2126, 0.7152, 0.0722)) - ${f(look.bloom_threshold)});
    c *= ex > 0.0 ? ex / (ex + ${f(look.bloom_knee)}) : 0.0;
  }
  result = vec4(c, 1.0);
}`;
  const UP_FRAG = `#version 300 es
precision highp float;
precision highp int;
uniform sampler2D src_tex, tap_tex;
uniform vec2 half_px;
out vec4 result;
void main() {
  vec2 uv = gl_FragCoord.xy * half_px;
  vec3 c = texture(src_tex, uv + vec2(-half_px.x * 2.0, 0.0)).rgb + texture(src_tex, uv + vec2(half_px.x * 2.0, 0.0)).rgb
         + texture(src_tex, uv + vec2(0.0, -half_px.y * 2.0)).rgb + texture(src_tex, uv + vec2(0.0, half_px.y * 2.0)).rgb
         + (texture(src_tex, uv - half_px).rgb + texture(src_tex, uv + half_px).rgb
          + texture(src_tex, uv + vec2(half_px.x, -half_px.y)).rgb + texture(src_tex, uv + vec2(-half_px.x, half_px.y)).rgb) * 2.0;
  result = vec4(mix(c / 12.0, texture(tap_tex, uv).rgb, 0.28), 1.0);
}`;
  const TONE_FRAG = `#version 300 es
precision highp float;
precision highp int;
uniform sampler2D hdr_tex, bloom_tex;
out vec4 result;
float srgb(float c) {
  c = clamp(c, 0.0, 1.0);
  return c <= 0.0031308 ? 12.92 * c : 1.055 * pow(c, 1.0 / 2.4) - 0.055;
}
void main() {
  vec2 uv = gl_FragCoord.xy / vec2(textureSize(hdr_tex, 0));
  // The glow and the highlight lean gold, but a cool pixel (a Codex or Antigravity tint) keeps its own hue: gold's
  // blue stays under 0.3 of its red, so the gold's glow is unchanged.
  vec3 bl = texture(bloom_tex, uv).rgb;
  vec4 hdr = texelFetch(hdr_tex, ivec2(gl_FragCoord.xy), 0);
  vec3 rgb = hdr.rgb
           + ${f(look.bloom_strength)} * mix(${v3(look.bloom_tint)}, vec3(0.86), smoothstep(0.45, 0.85, bl.b / max(bl.r, 1e-4))) * bl;
  float y = dot(rgb, vec3(0.2126, 0.7152, 0.0722));
  if (y <= 1e-5 && hdr.a <= 0.0) { result = vec4(0.0); return; }
  float y_tm = 1.0 - exp(-${f(look.tonemap_exposure)} * y);
  float t_hot = y / (y + ${f(look.highlight_knee)});
  float hot = min(${f(look.highlight_cap)}, t_hot * t_hot * 0.88);
  vec3 htarg = mix(${v3(look.highlight_target)}, vec3(0.93, 0.95, 1.0), smoothstep(0.45, 0.85, rgb.b / max(rgb.r, 1e-4)));
  vec3 lin = rgb * (y_tm / max(y, 1e-5)) * (1.0 - hot) + htarg * (y_tm * hot);
  vec3 sr = vec3(srgb(lin.r), srgb(lin.g), srgb(lin.b));
  float tri = fract(52.9829189 * fract(dot(floor(gl_FragCoord.xy), vec2(0.06711056, 0.00583715)))) * 2.0 - 1.0;
  sr = clamp(sr + vec3(sign(tri) * (1.0 - sqrt(1.0 - abs(tri))) * (0.5 / 255.0) * ${f(look.dither_strength)}), 0.0, 1.0);
  float alpha = max(sr.r, max(sr.g, sr.b));
  float shadow = min(0.72, hdr.a) * (1.0 - alpha);
  result = vec4(sr + vec3(0.14, 0.24, 0.32) * shadow, alpha + shadow);
}`;

  function program(vs, fs) {
    const p = gl.createProgram();
    for (const [type, src] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]]) {
      const s = gl.createShader(type);
      gl.shaderSource(s, src);
      gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
      gl.attachShader(p, s);
    }
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
    const u = {};
    for (let k = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); k--;) {
      const name = gl.getActiveUniform(p, k).name;
      u[name] = gl.getUniformLocation(p, name);
    }
    return { p, u };
  }

  let progs;
  try {
    progs = { grain: program(GRAIN_VERT, GRAIN_FRAG), strand: program(STRAND_VERT, STRAND_FRAG),
              down: program(FULL_VERT, DOWN_FRAG), up: program(FULL_VERT, UP_FRAG), tone: program(FULL_VERT, TONE_FRAG) };
  } catch {
    return null;
  }
  const fbo = gl.createFramebuffer();
  const empty = gl.createVertexArray();
  const grains = gl.createVertexArray();
  const live = gl.createBuffer();
  const still = gl.createBuffer();
  const tint = gl.createBuffer();  // Each grain's tint (a3): 0 for the form's own, a layer's from its hues.
  const strandVao = gl.createVertexArray();
  const strandBuf = gl.createBuffer();
  gl.bindVertexArray(grains);
  gl.bindBuffer(gl.ARRAY_BUFFER, live);
  gl.enableVertexAttribArray(0);
  gl.vertexAttribPointer(0, 4, gl.FLOAT, false, 24, 0);
  gl.vertexAttribDivisor(0, 1);
  gl.enableVertexAttribArray(1);
  gl.vertexAttribPointer(1, 2, gl.FLOAT, false, 24, 16);
  gl.vertexAttribDivisor(1, 1);
  gl.bindBuffer(gl.ARRAY_BUFFER, still);
  gl.enableVertexAttribArray(2);
  gl.vertexAttribPointer(2, 3, gl.FLOAT, false, 0, 0);
  gl.vertexAttribDivisor(2, 1);
  gl.bindBuffer(gl.ARRAY_BUFFER, tint);
  gl.enableVertexAttribArray(3);
  gl.vertexAttribPointer(3, 1, gl.FLOAT, false, 0, 0);
  gl.vertexAttribDivisor(3, 1);
  gl.bindVertexArray(strandVao);
  gl.bindBuffer(gl.ARRAY_BUFFER, strandBuf);
  gl.enableVertexAttribArray(0);
  gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 24, 0);
  gl.enableVertexAttribArray(1);
  gl.vertexAttribPointer(1, 3, gl.FLOAT, false, 24, 12);
  gl.bindVertexArray(null);

  const EXTRA = 4096;  // The most grains a layer adds (see setLayer): the flights' pool, with room to spare.
  let rows = null;
  let tints = null;
  let stillFor = null;
  let size = [0, 0];
  let tex = [];  // The full buffer, then each blur level down by half, then the way back up.
  let dims = [];

  function texture(w, h) {
    const t = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, t);
    gl.texStorage2D(gl.TEXTURE_2D, 1, gl.RGBA16F, w, h);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    return t;
  }

  function target(t, w, h) {
    gl.bindFramebuffer(gl.FRAMEBUFFER, fbo);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, t, 0);
    gl.viewport(0, 0, w, h);
  }

  function draw(s) {
    const W = canvas.width;
    const H = canvas.height;
    if (!W || !H || gl.isContextLost()) return;
    // The desktop blurs two levels down at about two pixels to a form unit. A phone draws finer, so it goes one level
    // further, for a glow of the same reach on the form.
    const levels = s.scale >= 3 ? 3 : 2;
    if (size[0] !== W || size[1] !== H || dims.length !== levels + 1) {
      for (const t of tex) gl.deleteTexture(t);
      dims = [[W, H]];
      for (let k = 0; k < levels; k++) dims.push(dims[k].map((v) => Math.ceil(v / 2)));
      tex = dims.map(([w, h]) => texture(w, h));
      tex.push(texture(...dims[levels - 1]));  // The way back up, at the level above the smallest.
      size = [W, H];
    }
    if (stillFor !== s.g) {  // Each grain's constants: its brightness, tone and blue rank.
      const data = new Float32Array((s.N + EXTRA) * 3);
      for (let i = 0; i < s.N; i++) data.set([s.g.base[i], s.g.tone[i], s.g.blue[i]], i * 3);
      for (let j = 0; j < EXTRA; j++) {  // A layer's grains: varied brightness and the three gold tones, never blue.
        const k = (s.N + j) * 3;
        data[k] = 0.55 + 0.4 * ((j * 0.618034) % 1);
        data[k + 1] = j % 5 < 2 ? 2 : j % 3;  // Two in five one tone paler, as the desktop's planet grains.
        data[k + 2] = 2;
      }
      gl.bindBuffer(gl.ARRAY_BUFFER, still);
      gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
      stillFor = s.g;
      rows = new Float32Array((s.N + EXTRA) * 6);
      tints = new Float32Array(s.N + EXTRA);
    }
    rows.fill(0, 0, s.N * 6);
    const extraN = s.extra ? Math.min(EXTRA, s.extraN) : 0;
    for (let k = 0, o = s.N * 6; k < extraN * 6; k++) rows[o + k] = s.extra[k];  // No view made per frame.
    for (const i of s.idx) {
      const k = i * 6;
      rows[k] = s.x[i];
      rows[k + 1] = s.y[i] + s.formY;
      rows[k + 2] = s.depth[i];
      rows[k + 3] = s.zn[i];
      rows[k + 4] = s.vx[i];
      rows[k + 5] = s.vy[i];
    }
    gl.bindBuffer(gl.ARRAY_BUFFER, live);
    gl.bufferData(gl.ARRAY_BUFFER, rows, gl.STREAM_DRAW, 0, (s.N + extraN) * 6);
    for (let j = 0; j < extraN; j++) tints[s.N + j] = s.extraHues ? s.extraHues[j] : 0;
    gl.bindBuffer(gl.ARRAY_BUFFER, tint);
    gl.bufferData(gl.ARRAY_BUFFER, tints, gl.STREAM_DRAW, 0, s.N + extraN);

    // The grains, added in light.
    const origin = [s.left * s.scale, s.top * s.scale];
    target(tex[0], W, H);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE);
    if (s.strands.length) drawStrands(s, origin, W, H);
    const { p, u } = progs.grain;
    gl.useProgram(p);
    gl.uniform1i(u.light_mode, s.light ? 1 : 0);
    gl.uniform1f(u.intensity, s.intensity);
    gl.uniform1f(u.share, s.share);
    gl.uniform1f(u.scale, s.scale);
    gl.uniform1f(u.err, s.err);
    gl.uniform1f(u.u_time, s.t % 3600);
    gl.uniform4f(u.shimmer, s.front, s.envelope, Number(s.reduce), Math.min(640, s.N));
    gl.uniform2f(u.origin, origin[0], origin[1]);
    gl.uniform2f(u.size_px, W, H);
    gl.bindVertexArray(grains);
    for (const spark of [0, 1]) {
      gl.uniform1i(u.spark, spark);
      gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, s.N + extraN);
    }
    gl.disable(gl.BLEND);

    // The glow: the brightest parts only, blurred down to a quarter and back up to a half.
    gl.bindVertexArray(empty);
    gl.activeTexture(gl.TEXTURE0);
    const down = progs.down;
    gl.useProgram(down.p);
    gl.uniform1i(down.u.src_tex, 0);
    for (let k = 1; k <= levels; k++) {  // The first step down keeps only the brightest parts.
      target(tex[k], ...dims[k]);
      gl.bindTexture(gl.TEXTURE_2D, tex[k - 1]);
      gl.uniform2f(down.u.half_px, 1 / dims[k - 1][0], 1 / dims[k - 1][1]);
      gl.uniform1i(down.u.soft_knee, k === 1 ? 1 : 0);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    }
    const up = progs.up;
    const [uw, uh] = dims[levels - 1];
    gl.useProgram(up.p);
    target(tex[levels + 1], uw, uh);
    gl.bindTexture(gl.TEXTURE_2D, tex[levels]);
    gl.activeTexture(gl.TEXTURE1);
    gl.bindTexture(gl.TEXTURE_2D, tex[levels - 1]);
    gl.uniform1i(up.u.src_tex, 0);
    gl.uniform1i(up.u.tap_tex, 1);
    gl.uniform2f(up.u.half_px, 1 / uw, 1 / uh);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);

    // The tone curve, onto the page.
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    gl.viewport(0, 0, W, H);
    const tone = progs.tone;
    gl.useProgram(tone.p);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, tex[0]);
    gl.activeTexture(gl.TEXTURE1);
    gl.bindTexture(gl.TEXTURE_2D, tex[levels + 1]);
    gl.uniform1i(tone.u.hdr_tex, 0);
    gl.uniform1i(tone.u.bloom_tex, 1);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    gl.activeTexture(gl.TEXTURE0);
  }

  // The helix's two strands, as mitred ribbons of light, under its grains.
  function drawStrands(s, origin, W, H) {
    const e1 = 1 - s.err;
    const [er, eg, eb] = dk.ember_lin;
    const { p, u } = progs.strand;
    gl.useProgram(p);
    gl.uniform2f(u.size_px, W, H);
    gl.bindVertexArray(strandVao);
    gl.bindBuffer(gl.ARRAY_BUFFER, strandBuf);
    for (const strand of s.strands) {
      const n = strand.length;
      const verts = new Float32Array(n * 12);
      strand.forEach(([sx, sy, zn, bd, lv, fade], k) => {
        const a = strand[Math.max(0, k - 1)];
        const b = strand[Math.min(n - 1, k + 1)];
        const tx = (b[0] - a[0]) * s.scale;
        const ty = (b[1] - a[1]) * s.scale;
        const tl = Math.hypot(tx, ty) || 1;
        const nx = -ty / tl;
        const ny = tx / tl;
        const hw = (2.15 + 0.65 * zn + 0.55 * lv) * s.scale;
        const en = 0.56 * bd * (0.85 + 0.35 * lv) * s.intensity * fade * look.energy_gain;
        const col = [(e1 + er * s.err) * en, ((0.66 + 0.14 * zn) * e1 + eg * s.err) * en,
                     ((0.14 + 0.12 * Math.max(0, zn)) * e1 + eb * s.err) * en];
        const px = origin[0] + sx * s.scale;
        const py = origin[1] + (sy + s.formY) * s.scale;
        verts.set([px - nx * hw, py - ny * hw, -1, ...col, px + nx * hw, py + ny * hw, 1, ...col], k * 12);
      });
      gl.bufferData(gl.ARRAY_BUFFER, verts, gl.STREAM_DRAW);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, n * 2);
    }
  }

  return { draw };
}
