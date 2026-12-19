// Standalone transparent presence host page for desktop web views (macOS RookHelper.app).
// Points packs share the native flight layer. Only flipbooks use the forge player.
"use strict";

(() => {
  const params = new URLSearchParams(location.search);
  let pack = (params.get("pack") || "").replace(/[^a-z0-9_-]/gi, "");
  let packManifest;
  const ANSWER_HISTORY = 10;
  const state = {
    rook: "ready",
    dark: false,
    card: null,
    activity: null,
    linuxActivity: "",  // Rook's exact activity, from the overlay line Linux gets.
    fanned: false,  // A send fan showed during this activity: after it, the label thinks on (fanned_at on Linux).
    quiet: false,
    font: "",
    lightDust: "",
    step: 0,
    lastId: 0,
    connected: false,
    ready: false,
  };
  let presence = null;
  // The last-answer panel, as the Linux overlay keeps it (desktop/overlay.py: _set_answer, _open_answer, _md_blocks,
  // _terminal_paragraphs). answers holds the last ANSWER_HISTORY written answers, oldest first; answer is the one the
  // panel shows, at answerAt. RookHelper takes the pointer only over the boxes in hits, so the rest stays click-through.
  let answers = [];
  let answer = "";
  let answerAt = 0;
  let panelOpen = false;
  let quickOpen = false;
  const panel = document.getElementById("answer-panel");
  const dock = document.getElementById("panel-dock");
  const history = document.getElementById("panel-history");
  const feed = document.getElementById("panel-feed");
  const compose = document.getElementById("answer-compose");
  let docked = false;
  let dockRevision = -1;
  let demo = "live";
  let feedTimer, feedRequest, demoTimer;
  let shownText = null;
  let details = "";  // This turn's written answer: while it is set, a click on the captions opens the panel.
  let detailsReplayed = false;
  let overlayState = "";
  let debugReplay = false;
  let guide = null;
  let guideTimer;
  let pauseLevelTimer = 0;
  const banner = document.getElementById("guide");
  const guideCode = document.getElementById("guide-code");
  const guideText = document.getElementById("guide-text");
  const guideDismiss = document.getElementById("guide-dismiss");
  const permission = document.getElementById("permission");
  const pauseBtn = document.getElementById("pause");
  const stop = document.getElementById("stop");
  const PAUSE_SVG = '<svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true"><rect x="6" y="4" width="4.5" height="16" rx="1.6" fill="currentColor"/><rect x="13.5" y="4" width="4.5" height="16" rx="1.6" fill="currentColor"/></svg>';
  const PLAY_SVG = '<svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true"><path d="M8.2 4.8c0-1.1 1.2-1.8 2.2-1.2l10.2 6.2c.9.5.9 1.9 0 2.4l-10.2 6.2c-1 .6-2.2-.1-2.2-1.2V4.8Z" fill="currentColor"/></svg>';
  const STOP_SVG = '<svg width="24" height="24" viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="5" width="14" height="14" rx="2.6" fill="currentColor"/></svg>';
  let shiftHeld = false;
  const form = document.getElementById("presence-form");
  const viewer = document.getElementById("viewer");
  const content = document.getElementById("viewer-content");
  const labels = document.getElementById("diagram-labels");
  let media = null;
  let companion = false;
  let peek = null, peekLayout = null;
  let diagram = null;
  let staged = null;
  let renders = Promise.resolve();
  let hoverLoop = false;
  let hoverCaption = false;
  let closing = 0;
  let lastHits = "";
  // The threads in flight round the loop (phone/flights.js). The form's centre sits
  // ANCHOR_TOP CSS px under the page's top. The page tells RookHelper the room the orbits need, and each planet's box.
  const ANCHOR_TOP = 110;
  const spatialFrames = window.rookSpatialFrames === true;
  const SEND_SETTLE = 1.2;  // Seconds after the send form starts that a send's throws leave: its grains have arrived.
  let liveFlights = (typeof RookPresence !== "undefined" && typeof RookFlights !== "undefined")
    ? RookFlights.create() : null;
  let flights = liveFlights;
  let flightHits = "";
  let planetBoxes = [];
  let flightRoom = { minWidth: 0, below: 0 };
  let hoverPlanet = null;
  let hitRequest = 0;
  let sendFormAt = null;
  let labelDrop = 0;

  function placeBox(el, box) {
    const { area } = peekLayout;
    const above = !box.centered && box.side === "above";
    const y = box.y - area.y + (above ? box.height : 0);
    el.style.setProperty("--box-x", `${box.x - area.x}px`);
    el.style.setProperty("--box-y", `${y}px`);
    el.style.setProperty("--box-width", `${box.width}px`);
    el.style.setProperty("--box-height", `${box.height}px`);
    el.style.setProperty("--box-shift", above ? "-100%" : "0%");
    el.style.setProperty("--box-room", `${(above ? y : area.h - y) - RookPeek.MARGIN}px`);
  }

  function placePanel() {
    if (!peekLayout) return;
    const { quick, quick_rest, answer } = peekLayout;
    placeBox(panel, quickOpen ? (atRest() ? quick_rest : quick) : answer);
  }

  function peekCaptionOrbit(layout) {
    const { caption: cap, surface: surf, area, stack_side } = layout;
    const topMin = area.y + RookPeek.MARGIN, botMax = area.y + area.h - RookPeek.MARGIN;
    const h = Math.min(Math.max(cap.height, 144), Math.max(cap.height, botMax - topMin));
    const belowY = surf.y + surf.height + 10, aboveY = surf.y - 10 - h;
    const belowRoom = botMax - belowY, aboveRoom = (surf.y - 10) - topMin;
    const side = stack_side === "below"
      ? (belowRoom >= h || belowRoom >= aboveRoom ? "below" : "above")
      : (aboveRoom >= h || aboveRoom >= belowRoom ? "above" : "below");
    const rawY = side === "below" ? belowY : aboveY;
    const y = Math.min(Math.max(rawY, topMin), Math.max(topMin, botMax - h));
    return { x: cap.x, y, width: cap.width, height: h, side, centered: false };
  }

  function syncCaptionPlacement() {
    let orbitClear = sendFormAt !== null;
    if (!orbitClear && peekLayout) {
      if (planetBoxes.length > 0) {
        const cap = peekLayout.caption;
        const capTop = cap.y - peekLayout.area.y, capBot = capTop + Math.max(cap.height, 144);
        orbitClear = planetBoxes.some(([, , py, , ph]) => py + ph + 48 >= capTop && py - 12 <= capBot);
      } else if (flightRoom.below > 0) {
        orbitClear = true;
      }
    } else if (!orbitClear) {
      orbitClear = flightRoom.below > 0;
    }
    if (peekLayout) {
      const box = orbitClear ? peekLayout.captionOrbit : peekLayout.caption;
      placeBox(document.getElementById("caption"), box);
      placeBox(document.getElementById("read-more"), box);
      document.body.style.removeProperty("--caption-orbit-drop");
    } else if (!docked && !companion) {
      const drop = flightRoom.below ? Math.max(0, Math.ceil(ANCHOR_TOP + flightRoom.below - 216)) : 0;
      document.body.style.setProperty("--caption-orbit-drop", `${drop}px`);
    } else {
      document.body.style.removeProperty("--caption-orbit-drop");
    }
  }

  function park() {
    const active = peek?.on && !docked && !companion;
    if (!active && !peekLayout) return;
    peekLayout = active ? RookPeek.layout(peek.cx, peek.cy, peek.area, peekLayout?.orbit) : null;
    const body = document.body;
    body.classList.toggle("peek", !!peekLayout);
    if (peekLayout) {
      peekLayout.captionOrbit = peekCaptionOrbit(peekLayout);
      const { cx, cy, area, fy, stack_side, stop_side, surface, guide, permission: card } = peekLayout;
      body.style.setProperty("--rook-x", `${cx - area.x}px`);
      body.style.setProperty("--rook-y", `${cy - area.y}px`);
      body.style.setProperty("--form-dy", `${fy}px`);
      body.dataset.stack = stack_side;
      body.dataset.stop = stop_side;
      placeBox(document.getElementById("dust"), surface);
      syncCaptionPlacement();
      placeBox(banner, guide);
      placeBox(permission, card);
      placePanel();
    } else {
      syncCaptionPlacement();
    }
    presence?.setPeek?.(peekLayout);
    flightHits = "";
    if (flights && !presence?.stats?.metalV2) syncFlightHits(0);
  }

  function setPeek({ on, revision, cx, cy, area, monitor, monitorName }) {
    if (revision < peek?.revision) return;
    if (settling?.restored) resetStage();
    if (host.spatial) rrev = Math.max(rrev, revision);
    peek = { on, revision, cx, cy, area, monitor, monitorName };
    lastHits = "";
    park();
    render();
  }

  function postNative(payload) {
    try {
      const handler = window.webkit?.messageHandlers?.rookPanel ?? window.chrome?.webview;
      if (handler) {
        handler.postMessage(payload);
        return true;
      }
    } catch {}
    return false;
  }

  // Tell RookHelper whether the panel is open (it sizes the window for it) and where the page takes the pointer: the
  // swarm, the open panel, and the captions while they can open one, as Linux's _input_rects.
  // The box grows with its text, as on Linux (overlay.py _answer_split): it keeps what it needs up to half the panel's
  // room, or all the room a short answer leaves, and only then scrolls. The answer scrolls in the rest.
  function fitCompose() {
    if (quickOpen) return;
    const body = document.getElementById("answer-body");
    const compose = document.getElementById("answer-compose");
    const room = parseFloat(getComputedStyle(panel).maxBlockSize)
      - (panel.offsetHeight - body.offsetHeight - compose.offsetHeight);
    compose.style.maxBlockSize = `${Math.max(room - body.scrollHeight, room / 2)}px`;
  }

  function reportHits() {
    const shown = !docked && !panel.hidden;
    if (shown) fitCompose();  // Before the panel's box is measured.
    const box = (el, grow = [0, 0, 0, 0]) => {
      const r = el.getBoundingClientRect();
      return [r.left - grow[0], r.top - grow[1], r.width + grow[0] + grow[2], r.height + grow[1] + grow[3]].map(Math.round);
    };
    const hits = [];
    // A click on the resting loop opens the panel, with no answer yet too, so the owner can type to Rook. A hover opens
    // the threads in flight.
    hits.push(box(document.getElementById("swarm-hit")));
    if (pauseBtn && !pauseBtn.hidden) hits.push(box(pauseBtn));
    if (!stop.hidden) hits.push(box(stop));
    if (docked) hits.push(box(dock));
    else if (companion) {
      for (const hit of document.querySelectorAll(".planet-hit:not([hidden])")) hits.push(box(hit));
    } else {
      for (const [, x, y, w, h] of planetBoxes) hits.push([x, y, w, h]);
    }
    // The panel keeps the pointer while it fades out; it gives up the keyboard (keys) at once on close.
    if (shown) hits.push(box(panel));
    else if (!docked && captionOpens()) hits.push(box(document.getElementById("caption"), [12, 8, 12, 32]));
    let minWidth = flightRoom.minWidth;
    let minHeight = flightRoom.below ? Math.ceil(ANCHOR_TOP + flightRoom.below) : 0;
    let keys = panelOpen || quickOpen || (docked && document.activeElement === compose);
    if (quickOpen) {
      minWidth = Math.max(minWidth, 552);
      minHeight = Math.max(minHeight, panel.offsetTop + Math.min(262, compose.parentElement.scrollHeight) + 18);
    }
    if (!permission.hidden && !shown) {
      hits.push(box(permission));
      keys ||= Boolean(permission.querySelector("input"));
      minWidth = Math.max(minWidth, 472);
      const body = document.getElementById("permission-body");
      const full = permission.offsetHeight + body.scrollHeight - body.clientHeight;
      minHeight = Math.max(minHeight, permission.offsetTop + Math.min(440, full) + 16);
    }
    if (!banner.hidden) {
      banner.classList.toggle("home", atRest() && !flightRoom.below && !captions.length);
      banner.classList.toggle("dropped", Boolean(flightRoom.below));
      if (guideDismiss && !guideDismiss.hidden) hits.push(box(guideDismiss, [6, 6, 6, 6]));
      minHeight = Math.max(minHeight, banner.offsetTop + banner.offsetHeight + 16);
    }
    if (diagram) {
      minWidth = Math.max(minWidth, 740);
      minHeight = Math.max(minHeight, 260);
    }
    let stage = null;
    if (peekLayout) minWidth = minHeight = 0;
    if (docked || companion || form.style.transform) {
      const transform = new DOMMatrix(getComputedStyle(form).transform);
      stage = [transform.e, transform.f, transform.a];
      if (docked || companion) minWidth = minHeight = docked ? 0 : 10000;
    }
    if (media) {
      hits.splice(0, hits.length, box(viewer));
      minWidth = Math.max(minWidth, 1280);
      minHeight = Math.max(minHeight, 860);
      keys = true;
    }
    const s = peekLayout?.surface;
    const surface = s ? [s.x - peekLayout.area.x, s.y - peekLayout.area.y,
                         s.width, s.height, s.origin_x, s.origin_y] : null;
    if (spatial?.origin?.mode === "panel") keys = false;
    stageGeometry = { stage, surface };
    if (spatialFrames && (spatial || settling)) {
      // The native sample reply or the settle frame carries the matching hit boxes.
      stageGeometry = { stage, surface, hits, minWidth, minHeight, keys, open: shown && !quickOpen,
        quick: quickOpen, docked, hero: docked ? Number(dock.style.opacity || 1) : 0 };
      return;
    }
    const key = JSON.stringify([shown, quickOpen, docked, keys, hits, minWidth, minHeight, stage, surface, !!media]);
    if (key === lastHits) return;
    lastHits = key;
    postNative({ action: "panel_state", open: shown && !quickOpen, quick: quickOpen, docked, keys,
                 hits, minWidth, minHeight, stage, surface, viewport: [innerWidth, innerHeight],
                 dragToken: (spatial || settling)?.dragToken ?? null, viewer: !!media });
  }

  function flightContext(now) {
    const form = presence.form() || "";
    const sending = /^(?:send_|breath$)/.test(form);
    const wasSending = sendFormAt !== null;
    if (sending && sendFormAt === null) sendFormAt = now;
    else if (!sending) sendFormAt = null;
    if ((sendFormAt !== null) !== wasSending) syncCaptionPlacement();
    const mood = moodAndKind(now)[0];
    return { resting: mood === "resting" || mood === "quiet", thinking: demo === "live" && state.rook === "thinking",
             orrery: demo === "orrery", peek: peekLayout?.orbit,
             mode: docked ? "panel" : companion ? "companion" : peekLayout ? "peek" : "overlay",
             drawable: !docked && (demo !== "live" || !state.dark) && !panelOpen && !quickOpen && !diagram && !media,
             form, font: state.font, face: flightFace, measure: measureName };
  }

  let nameContext;
  function flightFace() {
    return getComputedStyle(document.getElementById("flights")).getPropertyValue("--face");
  }

  function measureName(name, face = flightFace()) {
    nameContext ??= document.createElement("canvas").getContext("2d");
    nameContext.font = `600 15px ${face}`;  // As #flights > .name draws it, with its 0.15px tracking.
    return Math.ceil(nameContext.measureText(name).width + 0.15 * [...name].length);
  }

  function syncMetalFlights() {
    if (!flights || !presence?.stats?.metalV2) return;
    const now = performance.now() / 1000;
    flights.syncMetal(now, flightContext(now));
    if (docked) drawFlightLabels(0, 0);
    syncForm();
    syncFlightHits(0);
  }

  function metalLayout(layout) {
    const names = diagram ? [...(layout.labels || [])] : [];
    if (diagram?.plan.title && names.length) {
      names.push({ text: diagram.plan.title, x: 0, y: 96 + layout.offset_y, title: true });
    }
    while (labels.children.length > names.length) labels.lastChild.remove();
    names.forEach(({ text, x, y, lit, title }, i) => {
      const el = labels.children[i] || labels.appendChild(node("span"));
      if (el.textContent !== text) el.textContent = text;
      el.className = title ? "diagram-title" : lit ? "lit" : "";
      el.style.transform = `translate(${x}px, ${y}px)`;
    });
    flights.metalLayout(layout, performance.now() / 1000);
    if (holdFrame) syncForm();
    // Rust already included the drop in every planet and label coordinate.
    drawFlightLabels(0, layout.offset_y);
    syncFlightHits(0);
  }

  function flightsFrame() {
    const now = performance.now() / 1000;
    const frame = flights.step(now, flightContext(now));
    if (!holdFrame && state.rook === "thinking" && flights.hold(now)) syncForm();
    drawFlightLabels(frame.offsetY, peekLayout?.fy ?? frame.offsetY);
    syncFlightHits(frame.offsetY);
    return frame;
  }

  function drawFlightLabels(drop, toolDrop = drop) {
    const layer = document.getElementById("flights");
    const list = flights.labels;
    layer.hidden = Boolean(presence.stats?.gpuLabels) && !list.length;
    if (layer.hidden && layer.childElementCount) layer.replaceChildren();
    while (layer.children.length < list.length) layer.append(node("div"));
    for (let i = 0; i < layer.children.length; i++) {
      const el = layer.children[i];
      const l = list[i];
      if (!l) {
        if (el.style.opacity !== "0") el.style.opacity = "0";
        if (el.textContent) el.textContent = "";
        continue;
      }
      if (el.className !== l.kind) el.className = l.kind;
      const hue = String(l.hue || 0);  // A planet name's agent colour (see presence.css), 0 for the label's own.
      if (el.dataset.hue !== hue) el.dataset.hue = hue;
      if (el.textContent !== l.text) el.textContent = l.text;
      el.style.maxInlineSize = l.width ? `${l.width}px` : "";
      el.style.opacity = l.a.toFixed(3);
      // Keep the full line inside the panel even when the planet reaches the edge.
      const x = `clamp(8px - var(--flight-x), ${l.x.toFixed(1)}px - 50%, 100vw - var(--flight-x) - 8px - 100%)`;
      el.style.transform = `translate(${x}, ${(drop + l.y).toFixed(1)}px)`;
    }
    const rounded = Math.round(toolDrop);  // The tool label stays under the form as it drops.
    if (rounded !== labelDrop) {
      labelDrop = rounded;
      document.getElementById("label").style.translate = `0 ${rounded}px`;
      if (host.spatial) {
        form.style.setProperty("--flight-drop", rounded + "px");
        reportHits();
      }
    }
  }

  async function hitPlanet(event) {
    if (!presence?.stats?.gpuLabels || !flights.canHit()) return;
    const request = ++hitRequest;
    const bounds = form.getBoundingClientRect();
    if (!(form.offsetWidth > 0)) return;
    const zoom = bounds.width / form.offsetWidth;
    const cx = peekLayout ? peekLayout.cx - peekLayout.area.x : innerWidth / 2;
    const cy = peekLayout ? peekLayout.cy - peekLayout.area.y : ANCHOR_TOP;
    const hit = await presence.sendCommand({ cmd: "hit_test", x: (event.clientX - bounds.left) / zoom - cx,
                                             y: (event.clientY - bounds.top) / zoom - cy });
    if (request !== hitRequest || !presence.stats.gpuLabels || !flights.canHit()) return;
    const id = flights.hitId(hit);
    if (id === hoverPlanet) return;
    hoverPlanet = id;
    flights.pointer(hoverLoop, id, performance.now() / 1000);
  }

  // The fallback reports its planet boxes on a 4 px grid.
  function syncFlightHits(drop) {
    const q = (v) => Math.round(v / 4) * 4;
    const cx = peekLayout ? peekLayout.cx - peekLayout.area.x : innerWidth / 2;
    const cy = peekLayout ? peekLayout.cy - peekLayout.area.y : ANCHOR_TOP;
    const targets = flights.boxes();
    const boxes = targets.map(([id, x, y, w, h]) => [id, q(cx + x - 4), q(cy + drop + y - 4), q(w + 8), q(h + 8)]);
    const room = flights.room();
    const key = JSON.stringify([boxes, room.minWidth, Math.ceil(room.below), flights.hoverable()]);
    const native = presence?.stats?.metalV2;
    if (!native && key === flightHits) return;
    const layer = document.getElementById("planet-hits");
    while (layer.children.length < boxes.length) {
      const hit = layer.appendChild(node("div", "planet-hit"));
      hit.addEventListener("pointerenter", () => {
        hoverPlanet = hit.dataset.id || null;
        flights.pointer(hoverLoop, hoverPlanet, performance.now() / 1000);
      });
      hit.addEventListener("pointerleave", () => {
        if (hoverPlanet === hit.dataset.id) hoverPlanet = null;
        flights.pointer(hoverLoop, hoverPlanet, performance.now() / 1000);
      });
    }
    [...layer.children].forEach((hit, k) => {
      const b = native ? targets[k] : boxes[k];
      hit.hidden = !b;
      if (!b) return;
      hit.dataset.id = b[0];
      Object.assign(hit.style, { left: `${b[1] + (native ? cx : 0)}px`, top: `${b[2] + (native ? cy : 0)}px`,
                                 width: `${b[3]}px`, height: `${b[4]}px` });
    });
    const stillOver = presence?.stats?.gpuLabels ? flights.canHit(hoverPlanet) : boxes.some(b => b[0] === hoverPlanet);
    if (hoverPlanet && !stillOver) {
      hoverPlanet = null;
      flights.pointer(hoverLoop, null, performance.now() / 1000);
    }
    if (key === flightHits) return;
    flightHits = key;
    planetBoxes = boxes;
    flightRoom = room;
    syncCaptionPlacement();
    if (companion || docked) sizeStage();
    reportHits();
  }

  function captionOpens() {
    return Boolean(details.trim() && answer && !panelOpen && captions.length);
  }

  // raw as a clean http or https address, trimmed and without <...>, or null, as _web_url: nothing else is a link.
  function safeUrl(raw) {
    let url = raw.trim();
    if (url.startsWith("<") && url.endsWith(">")) url = url.slice(1, -1).trim();
    if (!/^https?:\/\/[^\s<>"'`\\\0]+$/.test(url)) return null;
    try {
      return new URL(url).hostname ? url : null;
    } catch {
      return null;
    }
  }

  // A bare address split from what follows it, as _trim_url: trailing punctuation, and a ) with no ( to match, are text.
  function trimUrl(found) {
    let url = found;
    const count = (c) => url.split(c).length - 1;
    while (url && (".,;:!?".includes(url.at(-1)) || (url.at(-1) === ")" && count(")") > count("(")))) {
      url = url.slice(0, -1);
    }
    return [url, found.slice(url.length)];
  }

  function node(tag, cls, text) {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text !== undefined) el.textContent = text;
    return el;
  }

  // Inline markdown as nodes, as _md_inline sets it: escapes, code and links are set aside first, so emphasis never
  // reaches inside them. A bare address shows without its scheme and "www.". Only an http or https address is a link.
  function inline(parent, raw) {
    const kept = [];
    const unlinked = new Map();
    const keep = (made) => `\0${kept.push(made) - 1}\0`;
    const link = (url, kids) => {
      const href = safeUrl(url);
      if (!href) return kids;
      const a = node("span", "link");
      a.dataset.url = href;
      a.append(...kids);
      return [a];
    };
    const expand = (s) => s.split(/\0(\d+)\0/).flatMap((part, k) => (k % 2 ? kept[Number(part)].flatMap(
      (x) => (typeof x === "string" ? expand(x) : [x])) : part ? [part] : []));
    let text = raw.replace(/\\([\\`*_{}[\]()#+\-.!|>])/g, (_, c) => keep([c]));
    // Code that holds only an address is a link too. Inside a link's label it stays plain code (see unlinked).
    text = text.replace(/`([^`\n]+)`/g, (_, c) => {
      const plain = keep([node("span", "inline-code", c)]);
      if (!safeUrl(c)) return plain;
      const linked = keep(link(c, [node("span", "inline-code", c)]));
      unlinked.set(linked, plain);
      return linked;
    });
    text = text.replace(/\[([^\]\n]+)\]\(\s*<?((?:[^()\s<>]|\([^()\s<>]*\))*)>?(?:\s+"[^"]*")?\s*\)/g,
                        (_, label, url) => keep(link(url, emphasis(label.replace(/\0\d+\0/g,
                                                                                 (p) => unlinked.get(p) ?? p)))));
    text = text.replace(/<(https?:\/\/[^\s<>\0]+)>|https?:\/\/[^\s<>"'`\0]+/g, (found, angled) => {
      const [url, rest] = angled ? [angled, ""] : trimUrl(found);
      return safeUrl(url) ? keep(link(url, [url.replace(/^https?:\/\/(?:www\.)?/, "")])) + rest : found;
    });
    function emphasis(s) {
      const BOLD = /\*\*(?=\S)([\s\S]+?)(?<=\S)\*\*|(?<!\w)__(?=\S)([\s\S]+?)(?<=\S)__(?!\w)/;
      const ITALIC = /(?<![\w*])\*(?=[^\s*])([\s\S]+?)(?<=[^\s*])\*(?![\w*])|(?<!\w)_(?=[^\s_])([\s\S]+?)(?<=[^\s_])_(?!\w)/;
      const split = (str, re, tag, inner) => {
        const out = [];
        let m;
        while ((m = re.exec(str))) {
          out.push(...inner(str.slice(0, m.index)));
          const el = document.createElement(tag);
          el.append(...inner(m[1] ?? m[2]));
          out.push(el);
          str = str.slice(m.index + m[0].length);
        }
        return [...out, ...inner(str)];
      };
      return split(s, BOLD, "strong", (b) => split(b, ITALIC, "i", expand));
    }
    parent.append(...emphasis(text));
  }

  // A code block's text for the clipboard, as _code_copy_text: no "$ " prompts and no trailing blank lines.
  const codeCopyText = (raw) => raw.split("\n").map((l) => (l.startsWith("$ ") ? l.slice(2) : l)).join("\n")
    .replace(/^\n+|\n+$/g, "");

  // The written answer as terminal paragraphs, block for block as _md_blocks and _terminal_paragraphs make them.
  function renderAnswer(container, text) {
    const BULLET = /^( *)[-*+] +(.*)$/, NUMBER = /^( *)(\d{1,3})[.)] +(.*)$/, HEADING = /^(#{1,6}) +(.*?)[ #]*$/;
    const RULE = /^ {0,3}([-*_])( *\1){2,} *$/, ROW = /^ *\|.*\| *$/;
    const lines = text.replace(/\0/g, "").replace(/\t/g, "    ").split(/\r\n|\r|\n/);
    const out = [];
    let para = [];
    const flush = () => {
      if (!para.length) return;
      const p = node("p", "para");
      inline(p, para.join("\n"));
      out.push(p);
      para = [];
    };
    for (let i = 0; i < lines.length;) {
      const line = lines[i].trimEnd();
      const stripped = line.trim();
      i++;
      let m;
      if (!stripped) {
        flush();
      } else if (stripped.startsWith("```")) {
        flush();
        const lang = stripped.slice(3).trim();
        const code = [];
        while (i < lines.length && !lines[i].trim().startsWith("```")) code.push(lines[i++].trimEnd());
        i++;
        if (!code.length) continue;
        const block = node("div", "code");
        const head = block.appendChild(node("div", "code-head", lang || "code"));
        const copy = node("button", "term", "copy");
        copy.type = "button";
        copy.dataset.copy = codeCopyText(code.join("\n"));
        head.prepend(copy);
        block.append(code.join("\n") || " ");
        out.push(block);
      } else if (RULE.test(line)) {
        flush();
        out.push(node("div", "rule"));
      } else if ((m = HEADING.exec(stripped))) {
        flush();
        const h = node("div", "heading");
        h.append(node("span", "hashes", `${"#".repeat(Math.min(3, m[1].length))} `));
        inline(h, m[2]);
        out.push(h);
      } else if (ROW.test(line) && i < lines.length && lines[i].includes("-") && lines[i].includes("|")
                 && /^[|:\- ]+$/.test(lines[i].trim())) {
        flush();
        const rows = [line];
        i++;
        while (i < lines.length && ROW.test(lines[i])) rows.push(lines[i++]);
        out.push(table(rows.map((r) => r.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim()))));
      } else if ((m = BULLET.exec(line) || NUMBER.exec(line))) {
        flush();
        const body = [m[m.length - 1]];
        while (i < lines.length && lines[i].startsWith("  ") && lines[i].trim()
               && !(BULLET.test(lines[i]) || NUMBER.test(lines[i]))) body.push(lines[i++].trim());
        const depth = m[1].length >= 2 ? 1 : 0;
        const marker = m.length === 3 ? (depth ? "◦" : "•") : `${m[2]}.`;
        const item = node("div", "item");
        item.style.setProperty("--depth", depth);
        item.style.setProperty("--hang", `${marker.length + 1}ch`);
        item.append(node("span", "marker", marker), " ");
        inline(item, body.join(" "));
        out.push(item);
      } else {
        para.push(stripped.startsWith(">") ? stripped.replace(/^[> ]+/, "") : stripped);
      }
    }
    flush();
    if (out[0]?.className === "para") {
      out[0].className = "lead";  // The first paragraph is the spoken one.
      out.splice(1, 0, node("div", "rule"));
    }
    container.replaceChildren(...out);
  }

  // A table as a grid of auto columns, a rule under the header, as _table_lines: each column keeps its natural width
  // while the table fits, and a wider table shares the width and wraps its cells, so it grows taller, never sideways.
  function table(rows) {
    const columns = Math.max(...rows.map((row) => row.length));
    const el = node("div", "table");
    el.style.setProperty("--columns", columns);
    rows.forEach((row, r) => {
      for (let c = 0; c < columns; c++) {
        const cell = node("span", r ? (r > 1 ? "td row-start" : "td") : "th");
        inline(cell, row[c] ?? "");
        el.append(cell);
      }
      if (!r) for (let c = 0; c < columns; c++) el.append(node("span", "table-rule", "─".repeat(240)));
    });
    return el;
  }

  // The header's position, as "3 / 10" counted from the oldest, and the arrows, each dimmed at its end.
  function showHistory() {
    const count = answers.length;
    document.getElementById("answer-count").textContent = `${count ? answerAt + 1 : 0} / ${count}`;
    document.getElementById("answer-prev").disabled = answerAt <= 0;
    document.getElementById("answer-next").disabled = answerAt >= count - 1;
  }

  function showAnswer(keepScroll = false) {
    const body = document.getElementById("answer-body");
    const top = keepScroll ? body.scrollTop : 0;
    renderAnswer(body, answer);
    shownText = answer;
    body.scrollTop = top;
    reportHits();
  }

  // A new written answer becomes the newest. A closed panel moves to it. An open panel keeps the answer the owner
  // reads, and its count grows; more of the answer it shows (the same first paragraph) updates in place.
  function setAnswer(text) {
    const newest = answers.at(-1) || "";
    if (text === newest) return;
    const head = (s) => s.trim().split("\n\n")[0];
    let same = Boolean(newest) && head(newest) === head(text);
    const kept = same ? answers.slice(0, -1) : answers.slice(1 - ANSWER_HISTORY);
    const at = answerAt - (same ? 0 : answers.length - kept.length);
    answers = [...kept, text];
    same = same && at === kept.length;
    if ((panelOpen || docked && history.open) && !same && at >= 0 && at < kept.length) {
      answerAt = at;
      showHistory();
      return;
    }
    answer = text;
    answerAt = answers.length - 1;
    showHistory();
    if (panelOpen || docked) showAnswer(same);
    reportHits();
  }

  function seedAnswers(list) {
    const seeded = list.filter((x) => typeof x === "string" && x.trim()).slice(-ANSWER_HISTORY);
    if (!seeded.length) return;
    answers = seeded;
    answer = seeded.at(-1);
    answerAt = seeded.length - 1;
    showHistory();
    if (docked) showAnswer();
    reportHits();
  }

  function toggleQuickType(action = "toggle") {
    if (action === "close" || (action === "toggle" && quickOpen)) {
      if (quickOpen) closeAnswer();
      return;
    }
    if (media || !permission.hidden) return;
    if (!docked && !panelOpen && !quickOpen) {
      clearTimeout(closing);
      quickOpen = true;
      panel.classList.add("quick-mode");
      panel.setAttribute("aria-label", "Type to Rook");
      compose.style.maxBlockSize = "";
      placePanel();
      panel.hidden = false;
      syncMetalFlights();
      requestAnimationFrame(() => { if (quickOpen) panel.classList.add("shown"); });
    }
    compose.focus({ preventScroll: true });
    reportHits();
  }

  // The panel opens on the newest answer and fades out before RookHelper shrinks the window.
  function openAnswer() {
    if (panelOpen) return;
    if (quickOpen) closeAnswer();
    if (answers.length && answerAt !== answers.length - 1) {
      answer = answers.at(-1);
      answerAt = answers.length - 1;
      showHistory();
    }
    clearTimeout(closing);
    panelOpen = true;
    syncMetalFlights();
    placePanel();
    panel.hidden = false;
    if (shownText !== answer) showAnswer();
    else document.getElementById("answer-body").scrollTop = 0;
    requestAnimationFrame(() => { if (panelOpen) panel.classList.add("shown"); });
    document.getElementById("answer-compose").focus({ preventScroll: true });
    setCaptionHover(false);
    drawLabel();
    reportHits();
  }

  function closeAnswer() {
    if (quickOpen) {
      quickOpen = false;
      panel.hidden = true;
      panel.classList.remove("quick-mode", "shown");
      panel.setAttribute("aria-label", "Last answer");
      compose.blur();
      syncMetalFlights();
      reportHits();
      return;
    }
    if (!panelOpen) return;
    postNative({ action: "answer_closed", answer, newest: answerAt >= answers.length - 1 });
    panelOpen = false;
    syncMetalFlights();
    document.getElementById("answer-compose").blur();
    reportHits();  // RookHelper stops taking keys now; the pointer and the frame wait for the fade.
    panel.classList.remove("shown");
    closing = setTimeout(() => {
      panel.hidden = true;
      reportHits();
    }, 200);
    drawLabel();
  }

  // The box at the panel's foot: its text and pasted images go to Rook through RookHelper as the owner's typed
  // request, the box clears and the panel closes, so the keyboard goes back to the app the owner was in. Whitespace
  // alone sends nothing and closes nothing; images alone go. The draft and its images leave the box at once, so a
  // second Enter while the images are read sends nothing twice, and never waits for this one. Without RookHelper, or
  // when an image's read hangs past PASTE_STUCK_MS, the draft and its read images come back to the box.
  const PASTE_STUCK_MS = 30000;  // As the desktop overlay's PASTE_STUCK_SECONDS, whose comment gives the reasoning.

  async function sendTyped() {
    const compose = document.getElementById("answer-compose");
    const draft = compose.value;
    const text = draft.trim();
    const sending = pasted.slice();
    if (!text && !sending.length) return;
    compose.value = "";
    for (const item of sending) unpaste(item);
    let wait;
    try {
      const read = await Promise.race([Promise.all(sending.map((item) => item.data)),
                                       new Promise((done) => { wait = setTimeout(done, PASTE_STUCK_MS, null); })]);
      if (read && postNative({ action: "typed", text, images: read.filter(Boolean) })) {
        closeAnswer();
        return;
      }
      const back = sending.filter((item) => item.read);  // A hung image is let go.
      compose.value = draft + (compose.value ? "\n" + compose.value : "");  // Before what was typed meanwhile.
      pasted = [...back, ...pasted];
      const row = document.getElementById("answer-pasted");
      row.prepend(...back.map((item) => item.chip));
      row.hidden = !pasted.length;
    } finally {
      clearTimeout(wait);
      reportHits();
    }
  }

  // Images pasted in the box, in order: each a chip with a preview, and its bytes as base64 once read. They live in
  // the page's memory only, and Escape keeps them with the text.
  let pasted = [];
  const PASTE_TYPES = ["image/png", "image/jpeg", "image/webp"];  // The types the agent reads (harness.image_type).

  function base64(buffer) {
    const bytes = new Uint8Array(buffer);
    let out = "";
    for (let at = 0; at < bytes.length; at += 0x8000) out += String.fromCharCode(...bytes.subarray(at, at + 0x8000));
    return btoa(out);
  }

  function attach(file) {
    const chip = node("span", "chip");
    const remove = node("button", "term", "✕");
    remove.type = "button";
    remove.setAttribute("aria-label", "Remove the pasted image");
    const item = { chip, data: file.arrayBuffer().then(base64, () => null) };
    item.data.then(() => { item.read = true; });
    remove.addEventListener("click", () => {
      unpaste(item);
      reportHits();
    });
    // A canvas preview: the page loads images from Rook only.
    createImageBitmap(file).then((bitmap) => {
      const canvas = node("canvas");
      canvas.width = 80;
      canvas.height = 52;
      const scale = Math.max(80 / bitmap.width, 52 / bitmap.height);
      canvas.getContext("2d").drawImage(bitmap, (80 - bitmap.width * scale) / 2, (52 - bitmap.height * scale) / 2,
                                        bitmap.width * scale, bitmap.height * scale);
      bitmap.close();
      chip.prepend(canvas);
      reportHits();
    }, () => {});
    chip.append(remove);
    pasted.push(item);
    const row = document.getElementById("answer-pasted");
    row.append(chip);
    row.hidden = false;
    reportHits();
  }

  function unpaste(item) {
    pasted = pasted.filter((kept) => kept !== item);
    item.chip.remove();
    document.getElementById("answer-pasted").hidden = !pasted.length;
  }

  function toggleAnswer() {
    if (docked) {
      history.open = !history.open;
      if (history.open) history.scrollIntoView({ block: "nearest" });
    } else if (panelOpen) closeAnswer();
    else openAnswer();
  }

  function stepHistory(step) {
    if (answerAt + step >= 0 && answerAt + step < answers.length) {
      answerAt += step;
      answer = answers[answerAt];
      showHistory();
      showAnswer();
    }
  }

  // The written answer rides on the overlay line, as the Linux overlay gets it: one being spoken joins the history
  // when the speech ends, any other joins at once. A replayed answer is already there. A permission card's details
  // describe the card, not an answer.
  function overlayDetails(o) {
    const previous = overlayState;
    overlayState = o.state;
    const brings = overlayState !== "permission" && typeof o.details === "string" && o.details.trim();
    if (previous === "speaking" && overlayState !== "speaking" && details.trim() && !detailsReplayed && !brings) {
      setAnswer(details);
    }
    if (overlayState !== previous && overlayState === "listening") details = "";
    if (typeof o.details === "string" && overlayState !== "permission") {
      details = o.details;
      detailsReplayed = o.replay === true;
      if (details.trim() && overlayState !== "speaking" && !detailsReplayed) setAnswer(details);
    }
    reportHits();
  }

  function setCaptionHover(on) {
    hoverCaption = on && captionOpens();
    document.body.classList.toggle("caption-hover", hoverCaption);
  }

  function clearHover() {
    hitRequest++;
    if (!hoverLoop && !hoverCaption && hoverPlanet === null) return;
    hoverLoop = false;
    hoverPlanet = null;
    setCaptionHover(false);
    flights?.pointer(false, null, performance.now() / 1000);
    render();
  }

  function copyText(text, button, label) {
    if (!text) return;
    if (!postNative({ action: "copy_text", text })) navigator.clipboard?.writeText(text).catch(() => {});
    if (!button) return;
    button.textContent = "copied";
    button.classList.add("done");
    setTimeout(() => {
      button.textContent = label;
      button.classList.remove("done");
    }, 1200);
  }

  const DEMOS = { rest: "resting", listen: "listening", think: "thinking", speak: "speaking", orrery: "resting" };
  function moodAndKind(now = performance.now() / 1000) {
    if (demo !== "live") return [DEMOS[demo], null, null];
    if (state.card || state.rook === "permission") return ["waiting", null, null];
    if (state.rook === "thinking") {
      const held = !diagram && !media && !panelOpen && !state.dark && flights?.hold(now);
      if (state.quiet && !held) return ["quiet", null, null];  // Rests on the loop with its glare, as on Linux.
      // Rook's exact activity picks the desktop's own form, as on Linux. A send shows its form only with its fan.
      const linux = presence?.linux?.(state.linuxActivity);
      const exact = linux?.form && state.linuxActivity;
      const send = (linux?.label && !linux.form) || ["sending", "launching"].includes(state.activity?.kind);
      const kind = send ? null : state.activity?.kind;
      return ["thinking", held || exact || kind || null, state.activity?.n, held];
    }
    if (state.activity && state.rook !== "speaking") return ["thinking", state.activity.kind || null, state.activity.n];
    if (["listening", "transcribing", "speaking", "error"].includes(state.rook)) return [state.rook, null, null];
    return [state.dark ? "dark" : "resting", null, null];
  }

  // The label under the form, as the Linux overlay's label_text picks it: the running tool's label while thinking,
  // else the state's own word. A quiet turn, a card, speaking and rest show none.
  const STATE_LABELS = { listening: "Listening", transcribing: "Transcribing", thinking: "Thinking" };
  const LABEL_OUT = 180;  // ms: Linux fades the old label out in 0.18 s before the new one comes in.
  let labelShown = "\n";
  let labelTimer = 0;

  function atRest() {
    return !state.card && (["ready", "resting", "hidden", "result", "error"].includes(state.rook) || state.quiet);
  }

  function clearLabelNow() {
    clearTimeout(labelTimer);
    labelShown = "\n";
    const el = document.getElementById("label");
    el.classList.remove("on");
    el.firstElementChild.textContent = "";
    el.lastElementChild.textContent = "";
  }

  function drawLabel() {
    if (spatial || settling) return clearLabelNow();
    let [text, detail] = ["", ""];
    if (demo !== "live") {
      text = STATE_LABELS[DEMOS[demo]] || "";
    } else if (hoverLoop && atRest() && answer && !panelOpen && !drag) {
      text = "LAST ANSWER";
    } else if (state.quiet || state.card) {
      // Nothing to show.
    } else if (state.rook === "thinking" && moodAndKind()[3]) {
      // A send's fan shows its own names, as on Linux.
    } else if (state.rook === "thinking" && (state.activity || state.linuxActivity)) {  // Only while thinking, as on Linux.
      // Linux names the running tool. After a send's fan, it thinks on.
      const linux = presence?.linux?.(state.linuxActivity);
      const send = (linux?.label && !linux.form) || ["sending", "launching"].includes(state.activity?.kind);
      // Before its fan shows, a send names itself ("SENDING TO AGENT"), as on Linux.
      text = linux?.form || (linux?.label && !state.fanned) ? linux.label
        : send ? STATE_LABELS.thinking : state.activity?.label || STATE_LABELS.thinking;
      text = text.replace(/\.$/, "");
      detail = send ? "" : state.activity?.detail || "";
    } else if (state.rook === "speaking" && state.paused) {
      text = "PAUSED";
    } else {
      text = STATE_LABELS[state.rook] || "";
    }
    if (`${text}\n${detail}` === labelShown) return;
    labelShown = `${text}\n${detail}`;
    const el = document.getElementById("label");
    el.classList.remove("on");
    clearTimeout(labelTimer);
    labelTimer = setTimeout(() => {
      el.firstElementChild.textContent = text;
      el.lastElementChild.textContent = detail;
      el.classList.toggle("on", Boolean(text));
    }, LABEL_OUT);
  }

  // Captions, timed as the Linux overlay times them (desktop/overlay.py: Caption and _caption_pages). Times are seconds.
  const WORD_IN = 0.26, WORD_RISE = 6, SENTENCE_LEAD = 0.25, SENTENCE_OUT = 0.4, NEARLY_GONE = 0.63, BLINK = 0.12;
  const HOLD = 0.5, CAPTION_OUT = 0.6, QUICK_OUT = 0.15, FINISH_SPEED = 5, CATCH_UP = 1.5, SECONDS_PER_CHAR = 0.053;
  const easeAway = (p) => 0.5 + 0.5 * Math.cos(Math.PI * Math.min(1, Math.max(0, p)));
  const easeOut = (p) => 1 - (1 - Math.min(1, Math.max(0, p))) ** 3;
  const weight = (w) => w.length + 1 + (/[.!?]$/.test(w) ? 8 : /[,;:]$/.test(w) ? 4 : 0);
  let captions = [];
  let frameAt = null;

  function wordSpan(w) {
    // One word, kept whole: a line breaks only between words, never at a hyphen or a slash.
    const span = document.createElement("span");
    span.className = "word";
    span.textContent = w;
    return span;
  }

  function pagesOf(words, box) {
    // Pages of at most two lines, each page a list of its lines. A page ends at the last clause break in the second
    // half of what fits, and a short last page moves the break back, so no page holds a word or two alone. The box
    // keeps the plate's room at both sides, so a line with its plate fits the caption's width.
    const lines = parseFloat(getComputedStyle(box).lineHeight);
    const fill = (part) => box.replaceChildren(...part.flatMap((w, k) => [...(k ? [" "] : []), wordSpan(w)]));
    const fits = (part) => {
      if (part) fill(part);
      return box.offsetHeight <= 2 * lines + 1;
    };
    const clause = (w) => /[,;:]$|^[-–—]$/.test(w);
    const len = (part) => part.join(" ").length;
    const readLines = () => {
      const out = [];
      let top = -Infinity;
      for (const span of box.children) {
        if (span.offsetTop > top + lines / 2) {  // A glyph from a fallback font may shift a word a little.
          top = span.offsetTop;
          out.push([]);
        }
        out.at(-1).push(span.textContent);
      }
      return out;
    };
    const pages = [];
    while (words.length) {
      if (fits(words)) { pages.push(readLines()); break; }
      box.replaceChildren(wordSpan(words[0]));
      let n = 1;
      while (n + 1 < words.length) {
        box.append(" ", wordSpan(words[n]));
        if (!fits()) break;
        n++;
      }
      let cut = n;
      for (let k = n; k > Math.floor(n / 2); k--) if (clause(words[k - 1])) { cut = k; break; }
      if (fits(words.slice(cut)) && 2 * len(words.slice(cut)) < len(words.slice(0, cut))) {
        let early = null;
        for (let k = cut - 1; k > 0; k--) if (clause(words[k - 1]) && fits(words.slice(k))) { early = k; break; }
        if (early === null) {
          early = cut;
          while (early > 1 && len(words.slice(early)) < len(words.slice(0, early)) && fits(words.slice(early - 1))) early--;
        }
        cut = early;
      }
      fill(words.slice(0, cut));
      pages.push(readLines());
      words = words.slice(cut);
    }
    box.textContent = "";
    return pages;
  }

  function newCaption(text, seconds) {
    if (!Number.isFinite(seconds) || seconds <= 0) seconds = text.length * SECONDS_PER_CHAR;
    const root = document.getElementById("caption");
    const box = root.appendChild(document.createElement("div"));
    box.dataset.font = state.font;  // Each caption keeps the font it was measured in, so a font change never moves it.
    box.style.visibility = "hidden";
    // Measure 16 px narrower than the lines are drawn, as the Linux overlay does (_caption_pages in
    // desktop/overlay.py), so rounding never wraps a drawn line.
    box.style.paddingInline = "calc(11px + 8px)";
    const words = text.split(/\s+/).filter(Boolean);
    const sentences = [[]];
    for (const w of words) {
      sentences.at(-1).push(w);
      if (/[.!?]$/.test(w)) sentences.push([]);
    }
    const total = words.reduce((sum, w) => sum + weight(w), 0);
    let at = 0;
    const pages = sentences.filter((s) => s.length).flatMap((s) => pagesOf(s, box)).map((page) => {
      // A page starts unseen. Each line is a block of its own with its own plate, so plates never overlap and a
      // word never changes line as its plate grows.
      const el = root.appendChild(document.createElement("div"));
      el.dataset.font = state.font;
      el.style.opacity = 0;
      const timed = page.flatMap((line) => {
        const row = el.appendChild(document.createElement("div"));
        const said = row.appendChild(document.createElement("span"));
        const unsaid = row.appendChild(document.createElement("span"));
        said.className = "plate";
        return line.map((w, k) => {
          const span = wordSpan(w);
          unsaid.append(...(k ? [" "] : []), span);
          const word = { span, said, at: (seconds * at) / total, done: false };
          at += weight(w);
          return word;
        });
      });
      return { el, words: timed, first: timed[0].at, fadeAt: Infinity, fadeFor: SENTENCE_OUT, opacity: 0 };
    });
    box.remove();
    for (let i = 1; i < pages.length; i++) {
      const [old, next] = [pages[i - 1], pages[i]];
      old.fadeAt = Math.max(next.first - SENTENCE_LEAD, old.words.at(-1).at + 0.6 * WORD_IN);
      old.fadeFor = Math.min(SENTENCE_OUT, Math.max(QUICK_OUT, (next.first + BLINK - old.fadeAt) / NEARLY_GONE));
      const hold = Math.min(BLINK, Math.max(0, old.fadeAt + NEARLY_GONE * old.fadeFor - next.first));
      for (const word of next.words) word.at += hold;
      next.first = next.words[0].at;
    }
    return {
      pages, seconds, reveal: pages.length ? pages.at(-1).words.at(-1).at + WORD_IN : 0,
      clock: 0, speed: 1, voice: null, ended: false, fadeAt: Infinity, fadeFor: CAPTION_OUT,
    };
  }

  function fadeCaption(c, now, seconds) {
    if (now + seconds < c.fadeAt + c.fadeFor) [c.fadeAt, c.fadeFor] = [now, seconds];
  }

  function drawCaptions(ms) {
    const now = ms / 1000;
    const dt = frameAt === null ? 0 : Math.min(0.1, now - frameAt);
    frameAt = now;
    const frozen = state.rook === "speaking" && Boolean(state.paused);
    if (!frozen) {
      for (const c of captions) {
        let speed = c.speed;
        if (c.voice !== null) {
          c.voice += dt * speed;
          speed = Math.max(0, speed + (c.voice - c.clock) / CATCH_UP);
        }
        c.clock += dt * (c.ended ? FINISH_SPEED : speed);
        if (c.ended && c.clock >= c.reveal && c.fadeAt === Infinity) c.fadeAt = now + HOLD;
        const alpha = now < c.fadeAt ? 1 : easeAway((now - c.fadeAt) / c.fadeFor);
        for (const page of c.pages) {
          const out = c.clock < page.first ? 0 : easeAway((c.clock - page.fadeAt) / page.fadeFor);
          if (out * alpha !== page.opacity) page.el.style.opacity = page.opacity = out * alpha;
          if (!page.opacity) continue;  // Unseen: not started yet, or faded out. Its words wait.
          for (const word of page.words) {
            if (word.done) continue;
            const e = easeOut((c.clock - word.at) / WORD_IN);
            if (e <= 0) break;
            if (word.span.parentNode !== word.said) word.said.append(...(word.said.firstChild ? [" "] : []), word.span);
            word.span.style.opacity = e;
            word.span.style.top = `${WORD_RISE * (1 - e)}px`;
            word.done = e >= 1;
          }
        }
      }
      for (const c of captions) if (now >= c.fadeAt + c.fadeFor) for (const page of c.pages) page.el.remove();
      captions = captions.filter((c) => now < c.fadeAt + c.fadeFor);
    }
    frameAt = captions.length ? frameAt : null;
    if (captions.length) requestAnimationFrame(drawCaptions);
    else {
      document.getElementById("panel-caption").textContent = "";
      setCaptionHover(false);
      reportHits();
    }
  }

  function applyCaption(data) {
    const now = performance.now() / 1000;
    const start = !captions.length;
    if (typeof data.caption === "string" && data.caption.trim()) {
      document.getElementById("panel-caption").textContent = data.caption;
      const showing = captions.filter((c) => now < c.fadeAt + c.fadeFor);
      for (const c of showing) fadeCaption(c, now, BLINK / NEARLY_GONE);
      captions.push(newCaption(data.caption, data.seconds));
      if (showing.length) captions.at(-1).clock = -BLINK;  // The new first word waits until the old caption has nearly gone.
    } else if (typeof data.caption === "string") {
      for (const c of captions) c.ended = true;
    } else if (Number.isFinite(data.seconds_left) && Number.isFinite(data.seconds) && captions.length
               && !captions.at(-1).ended) {
      const c = captions.at(-1);  // The voice's real length: the words follow the voice from here.
      c.speed = c.seconds / Math.max(data.seconds, 0.1);
      c.voice = c.seconds * (1 - data.seconds_left / Math.max(data.seconds, 0.1));
    }
    if (start && captions.length) requestAnimationFrame(drawCaptions);
    reportHits();
  }

  function captionState(rook) {
    const now = performance.now() / 1000;
    if (rook === "listening") for (const c of captions) fadeCaption(c, now, QUICK_OUT);
    else if (["result", "error", "hidden"].includes(rook)) for (const c of captions) c.ended = true;
  }

  function showGuide(value) {
    clearTimeout(guideTimer);
    const line = (s, limit) => typeof s === "string"
      ? [...s.trim().replace(/\s+/g, " ")].slice(0, limit).join("").trim() : "";
    const timed = Number.isFinite(value?.seconds);
    const text = line(value?.text, 75), code = line(value?.code, 12);
    guide = (text || code) && (!timed || value.seconds > 0) ? { until: value.until } : null;
    guideCode.textContent = guide ? code : "";
    guideText.textContent = guide ? text : "";
    if (guideDismiss) guideDismiss.hidden = !guide || guide.until === "listening";
    if (guide && timed) {
      const end = performance.now() + value.seconds * 1000;
      const expire = () => {
        const left = end - performance.now();
        if (left > 0) guideTimer = setTimeout(expire, Math.min(left, 2147483647));
        else showGuide(null);
      };
      expire();
    }
    banner.hidden = !guide || state.dark || state.rook === "hidden";
    reportHits();
  }

  function dismissGuide() {
    showGuide(null);
  }

  function cardCount(count) {
    const badge = document.getElementById("permission-count");
    badge.hidden = !Number.isInteger(count) || count <= 1;
    badge.textContent = badge.hidden ? "" : `Card 1 of ${count}`;
  }

  function showPermission(o) {
    const card = o.card;
    permission.hidden = typeof card !== "string" || !card;
    if (permission.hidden) return;
    if (quickOpen) closeAnswer();
    permission.dataset.card = card;
    document.getElementById("permission-title").textContent = `${o.who || "Rook"} · ${o.tool || "Tool"}`;
    cardCount(o.count);
    const body = document.getElementById("permission-body");
    body.replaceChildren();
    body.scrollTop = 0;
    const details = typeof o.details === "string" ? o.details : "";
    let questions = o.questions;
    if (!questions && (!o.tool || o.tool === "AskUserQuestion")) {
      try { questions = JSON.parse(details)?.questions; } catch {}
    }
    const fields = [];
    for (const q of Array.isArray(questions) ? questions : []) {
      if (typeof q?.question !== "string" || !q.question.trim()) continue;
      const group = body.appendChild(node("div", "question"));
      const input = node("input");
      input.placeholder = "Your answer";
      input.setAttribute("aria-label", q.question);
      group.append(node("strong", "", q.question));
      for (const option of Array.isArray(q.options) ? q.options : []) {
        if (typeof option?.label !== "string" || !option.label.trim()) continue;
        const pick = group.appendChild(node("button", "", option.label));
        pick.value = option.label;
        if (q.multiSelect) pick.setAttribute("aria-pressed", "false");
        if (option.description) pick.append(node("small", "", option.description));
        pick.addEventListener("click", () => {
          if (q.multiSelect) {
            pick.setAttribute("aria-pressed", pick.getAttribute("aria-pressed") !== "true");
            input.value = [...group.querySelectorAll('[aria-pressed="true"]')].map((b) => b.value).join(", ");
          } else input.value = option.label;
          input.dispatchEvent(new Event("input"));
        });
      }
      group.append(input);
      fields.push([q.question, input]);
    }
    if (!fields.length) body.textContent = details;
    // Each button belongs to this card. A press that spans a replacement cannot answer the next request.
    const deny = node("button", "", "Deny"), allow = node("button", "allow", fields.length ? "Send answers" : "Allow");
    permission.lastElementChild.replaceChildren(deny, allow);
    const validate = () => { allow.disabled = deny.disabled || fields.some(([, input]) => !input.value.trim()); };
    for (const [, input] of fields) input.addEventListener("input", validate);
    validate();
    for (const button of [deny, allow]) button.addEventListener("click", () => {
      if (permission.hidden || !permission.contains(button)) return;
      const answers = button === allow ? Object.fromEntries(fields.map(([q, input]) => [q, input.value.trim()])) : {};
      if (postNative({ action: "permission", allow: button === allow, card, answers })) {
        for (const el of permission.querySelectorAll("button, input")) el.disabled = true;
      }
    });
  }

  function closeMedia(why, error) {
    if (!media) return;
    const { ref, element, shown } = media;
    media = null;
    element.removeAttribute("src");
    content.replaceChildren();
    viewer.hidden = true;
    if (error || !shown) postNative({ action: "show_error", ...ref, error: error || "Closed before the file loaded." });
    else postNative({ action: "closed", ...ref, why });
    reportHits();
    syncMetalFlights();
  }

  function showMedia(show) {
    if (show === "close") return closeMedia("rook");
    if (!show || typeof show !== "object") return;
    const url = typeof show.url === "string" ? show.url : "";
    const local = url.startsWith(location.origin + "/") ? url.slice(location.origin.length) : url;
    const id = show.media_id ?? /^\/presence-media\/([A-Za-z0-9_-]{24})$/.exec(local)?.[1];
    const ref = show.media_id || !show.path ? { media_id: id } : { path: show.path };
    if (typeof id !== "string" || !/^[A-Za-z0-9_-]{24}$/.test(id)) {
      postNative({ action: "show_error", ...ref, error: "The file has no local media address." });
      return;
    }
    if (show.kind === "video") {
      postNative({ action: "open_media", ...ref });
      return;
    }
    closeMedia("replaced");
    if (quickOpen) closeAnswer();
    const kind = ["animation", "gif"].includes(show.kind) ? "animation" : "image";
    const element = node("img");
    media = { ref, element, shown: false };
    viewer.hidden = false;
    const title = show.title || show.path?.split(/[\\/]/).pop() || "Image";
    document.getElementById("viewer-title").textContent = title;
    content.replaceChildren(element);
    element.alt = title;
    element.onclick = () => closeMedia("click");
    element.addEventListener("load", () => {
      if (media?.element !== element) return;
      const width = element.naturalWidth;
      const height = element.naturalHeight;
      if (!width || !height) return closeMedia("error", "Rook could not read the picture size.");
      media.shown = true;
      postNative({ action: "shown", ...ref, kind, width, height });
      queueRender({ clear: true });
    }, { once: true });
    element.onerror = () => {
      if (media?.element === element) closeMedia("error", "Rook could not load this file.");
    };
    element.src = "/presence-media/" + id;
    reportHits();
  }

  function dockScale(w) {
    return diagram ? Math.min(1, w / 680) : Math.min(0.82, w / 350);
  }

  function dockTarget(area, width, side) {
    return [(area.w - width) / 2 * (side === "left" ? -1 : 1), 112 - ANCHOR_TOP, dockScale(width)];
  }

  function dockStage() {
    const r = dock.getBoundingClientRect();
    const w = r.width || parseFloat(dock.style.getPropertyValue("--dock-width")) || 360;
    const scale = dockScale(w);
    const x = w / 2, y = 112;
    form.style.setProperty("--dock-x", (r.left + x) + "px");
    form.style.setProperty("--dock-y", y + "px");
    form.style.setProperty("--dock-scale", scale);
    return [r.left + x - innerWidth / 2, y - ANCHOR_TOP, scale];
  }

  function sizeStage() {
    if (docked) {
      if (host.spatial) return dockStage();
      const wide = diagram;
      form.style.setProperty("--dock-scale", String(wide ? Math.min(1, innerWidth / 680) : 1));
      return;
    }
    const width = diagram || flightRoom.below ? 740 : 300;
    form.style.setProperty("--stage-scale", String(Math.min(1.65, innerWidth * 0.47 / width, innerHeight / 480)));
  }

  function stageMotion() {
    reportHits();
    if (form.getAnimations().some(a => a.playState === "running")) requestAnimationFrame(stageMotion);
  }

  async function renderCommand(spec) {
    const engine = window.webkit?.messageHandlers?.rookMetalEngine;
    const send = async command => {
      if (!engine || await presence.sendCommand(command) !== true) throw Error("The particle engine could not draw this diagram.");
    };
    if (spec.clear) {
      staged = null;
      if (!diagram) return "Cleared.";
      await send({ cmd: "clear" });
      diagram = null;
      labels.replaceChildren();
      document.body.classList.remove("diagram");
      sizeStage();
      render();
      return "Cleared.";
    }
    if (!engine || !presence?.stats?.metalV2) throw Error("The native particle engine is unavailable.");
    let next;
    if ("reveal" in spec || spec.drop) {
      if (!staged || (spec.reveal ?? spec.drop) !== staged.id) return;
      next = staged;
      staged = null;
      if (spec.drop) return "Dropped.";
    } else if (spec.diagram) {
      staged = null;
      const res = await fetch("/presence-diagram", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(spec.diagram),
      });
      const plan = await res.json();
      if (!res.ok) throw Error(plan.error || "The graph is invalid.");
      next = { id: spec.id, plan, steps: [] };
      if (spec.stage) {
        staged = next;
        return "The diagram is ready.";
      }
    } else if ("step" in spec) {
      const target = staged || diagram;
      const steps = Array.isArray(spec.step) ? spec.step : [spec.step];
      if (!target || !steps.length || steps.some(i => !Number.isInteger(i) || i < 0 || i > target.plan.labels.length)) {
        throw Error("Choose a step in the current diagram.");
      }
      for (const index of steps) {
        if (staged) staged.steps.push(index);
        else await send({ cmd: "step", index });
      }
      return "Updated the diagram.";
    } else throw Error("Supply a diagram, a step or clear.");
    await send({ cmd: "diagram", plan: next.plan });
    diagram = next;
    document.body.classList.add("diagram");
    sizeStage();
    render();
    for (const index of next.steps) await send({ cmd: "step", index });
    return "Showing the diagram.";
  }

  function queueRender(spec) {
    renders = renders.then(async () => {
      try {
        const said = await renderCommand(spec);
        if (spec.id != null) postNative({ action: "rendered", id: String(spec.id), ok: true, said });
      } catch (error) {
        if (spec.id != null) postNative({ action: "rendered", id: String(spec.id), ok: false, error: error.message });
      }
    });
  }

  function updateState(data) {
    if (typeof data.dark === "boolean") state.dark = data.dark;
    if (typeof data.paused === "boolean") state.paused = data.paused;
    if (typeof data.state !== "string" || data.state === state.rook) {
      if (state.rook !== "speaking") state.paused = false;
      return;
    }
    captionState(data.state);
    if (guide?.heard) showGuide(null);
    else if (guide?.until === "listening" && data.state === "listening") {
      guide.heard = true;
      guideCode.textContent = "";
      guideText.textContent = "Let go, or tap again, when you're done";
    }
    state.rook = data.state;
    if (state.rook !== "speaking") state.paused = false;
    if (state.rook !== "thinking") state.quiet = false;
    if (state.rook !== "permission") permission.hidden = true;
    if (state.rook !== "thinking") {
      state.activity = null;
      state.linuxActivity = "";  // Linux drops the activity with the thinking state.
    }
  }

  // Metal can skip unchanged layouts. Check the fan until it releases the latest live activity.
  let holdFrame = 0;
  function syncForm() {
    if (!presence || diagram) return;
    const [mood, kind, n, held] = moodAndKind();
    if (held) state.fanned = true;
    presence.set(mood, kind, n, state.lightDust);
    if (held && !holdFrame) {
      holdFrame = requestAnimationFrame(() => {
        holdFrame = 0;
        syncForm();
        if (!holdFrame) {
          syncMetalFlights();
          drawLabel();  // The fan let go: the label comes back.
        }
      });
    }
  }

  function render() {
    document.body.classList.toggle("metal-host", Boolean(presence?.stats?.metalV2));
    document.body.classList.toggle("at-rest", docked && host.spatial
      ? ["resting", "quiet"].includes(moodAndKind()[0]) : atRest());
    if (docked && host.spatial) sizeStage();
    if (quickOpen) placePanel();
    drawLabel();
    banner.hidden = !guide || state.dark || state.rook === "hidden";
    const paused = state.rook === "speaking" && Boolean(state.paused);
    const stopMode = demo === "live" && hoverLoop && shiftHeld && !state.quiet && ["thinking", "speaking"].includes(state.rook);
    if (pauseBtn) {
      const showPause = stopMode || (demo === "live" && !state.quiet && state.rook === "speaking" && (paused || hoverLoop));
      pauseBtn.hidden = !showPause;
      pauseBtn.classList.toggle("is-stop", stopMode);
      pauseBtn.classList.toggle("is-paused", paused && !stopMode);
      const wantSvg = stopMode ? STOP_SVG : (paused ? PLAY_SVG : PAUSE_SVG);
      if (pauseBtn.innerHTML !== wantSvg) pauseBtn.innerHTML = wantSvg;
      const tip = stopMode ? "Stop turn" : (paused ? "Resume speech" : "Pause speech");
      pauseBtn.setAttribute("aria-label", tip);
      pauseBtn.title = tip;
    }
    stop.hidden = true;
    if (docked) {
      const mood = moodAndKind()[0];
      const status = paused ? "Paused" : mood === "resting" || mood === "quiet" ? "Ready" : mood[0].toUpperCase() + mood.slice(1);
      document.getElementById("panel-status").textContent = demo === "live" ? status : `Demo · ${demo}`;
    }
    reportHits();
    if (paused && !pauseLevelTimer) {
      pauseLevelTimer = setInterval(() => {
        if (state.rook === "speaking" && state.paused) level(0);
        else { clearInterval(pauseLevelTimer); pauseLevelTimer = 0; }
      }, 150);
    } else if (!paused && pauseLevelTimer) {
      clearInterval(pauseLevelTimer);
      pauseLevelTimer = 0;
    }
    if (!presence) return;
    if (paused) level(0);
    if (flights && presence.stats?.metalV2) syncMetalFlights();
    else syncForm();
  }

  function level(value) {
    const v = state.rook === "speaking" && state.paused ? 0 : value;
    if (presence?.stats?.metalV2 && moodAndKind()[0] === "speaking") presence.setSpeech(v);
    else presence?.setLevel(v);
  }

  async function selectPack(name, manifest) {
    pack = name;
    packManifest = name === "devs" ? null : manifest;
    const fetchPack = packManifest === undefined && /^[a-z0-9_-]+$/i.test(name);
    if (fetchPack) {
      const response = await fetch(`/themes/${name}/manifest.json`).catch(() => null);
      const loaded = response?.ok ? await response.json().catch(() => null) : null;
      if (name !== pack || packManifest !== undefined) return;
      packManifest = loaded;
    }
    if (state.ready) {
      presence.setManifest?.(packManifest);
      if (fetchPack) syncMetalFlights();
    }
  }

  function apply(kind, data) {
    if (!data || typeof data !== "object") return;
    if (kind === "mode_result") return modeResult(data);
    if (kind === "panel_result") {
      if (data.request_id === panelRequest) {
        panelRequest = null;
        rrev = Math.max(rrev, data.revision);
      }
      return;
    }
    if (kind === "drag_cancel") return spatialCancel();
    const command = data.overlay ?? data;
    if (typeof command === "object" && command) {
      if (typeof command.pack === "string" || "pack_manifest" in command) {
        selectPack(command.pack ?? command.pack_manifest?.name ?? pack, command.pack_manifest);
      }
      if ("companion_screen" in command) {
        companion = Boolean(command.companion_screen && command.companion_screen !== "off");
        if (companion) spatialCancel();
        if (companion && docked) setPanelDock({ revision: dockRevision, open: false, width: 360, monitor: "", demo: "live" });
        sizeStage();
        document.body.classList.toggle("companion", companion);
        park();
      }
      if ("show" in command) showMedia(command.show);
      if (command.render) queueRender(command.render);
      if (command.state === "listening" || command.state === "hidden" || command.dark) {
        queueRender({ clear: true });
        if (command.dark || command.state === "hidden") closeMedia("rook");
      }
    }
    if (kind === "caption") {
      applyCaption(data);
      return;
    }
    if (kind === "state") {
      updateState(data);
    } else if (kind === "activity") {
      state.activity = { kind: data.kind || null, label: data.label, detail: data.detail, n: ++state.step };
    } else if (kind === "card") {
      state.card = data.state === "resolved" ? null : data;
      if (data.id === permission.dataset.card) {
        if (data.state === "resolved") permission.hidden = true;
        else cardCount(data.count);
      }
    } else if (kind === "request") {
      if (data.answer || ["done", "failed", "empty", "cancelled"].includes(data.state)) state.activity = null;
    } else if (kind === "level" && typeof data.level === "number" && presence) {
      if (demo === "live") level(data.level);
      return;
    } else if (kind === "mood" && data.mood) {
      updateState({ state: data.mood === "resting" ? "ready" : data.mood });
      state.activity = data.kind ? { kind: data.kind, n: ++state.step } : null;
    } else if (kind === "overlay" && data.overlay && typeof data.overlay === "object") {
      // What the Linux overlay gets, from Rook through RookHelper. The page reads the font, whether a turn is
      // quiet, the written answer, and the answer history Rook seeds when the page loads.
      const o = data.overlay;
      if (typeof o.font === "string") {
        document.getElementById("label").dataset.font = state.font = o.font;
        document.getElementById("read-more").dataset.font = o.font;
        document.getElementById("flights").dataset.font = o.font;
        banner.dataset.font = permission.dataset.font = o.font;
      }
      if (typeof o.light_dust === "string") {
        document.getElementById("dust").dataset.lightDust = state.lightDust = o.light_dust;
      }
      if (typeof o.debug_replay === "boolean") debugReplay = o.debug_replay;
      if (o.replay_armed === true) {
        const hit = document.getElementById("swarm-hit");
        hit.classList.remove("replay");
        void hit.offsetWidth;
        hit.classList.add("replay");
      }
      if (o.toggle_answer === true) toggleAnswer();
      if ("guide" in o) showGuide(o.guide);
      updateState(o);
      // After the state, as on Linux; "" clears it. Only thinking shows it.
      if (typeof o.activity === "string" && o.activity !== state.linuxActivity) {
        state.linuxActivity = o.activity;
        state.fanned = false;
      }
      if (o.activity === "") state.activity = null;  // Plain thinking, as on Linux: no tool runs now.
      if (o.state === "permission") showPermission(o);
      else if ("count" in o && !permission.hidden) cardCount(o.count);
      if (typeof o.state === "string") state.quiet = o.state === "thinking" && o.quiet === true;
      if (typeof o.state === "string") overlayDetails(o);
      if (Array.isArray(o.answers)) seedAnswers(o.answers);
      if (typeof o.draft === "string") {  // A typed message Rook did not send comes back before what the box holds.
        const compose = document.getElementById("answer-compose");
        compose.value = o.draft + (compose.value ? "\n" + compose.value : "");
        reportHits();
      }
      if (liveFlights) {  // Update the live roster even while the preview owns the stage.
        const now = performance.now() / 1000;
        const flights = liveFlights;
        if (typeof o.flights_view === "string") flights.setView(o.flights_view);
        if (typeof o.flight_titles === "string") flights.setTitles(o.flight_titles);
        flights.setColors(o.planet_colors);
        // Linux starts a send's fan only while Rook thinks aloud. Outcomes still reach a fan that shows.
        const fan = state.rook === "thinking" && !state.quiet && !state.dark;
        if (Array.isArray(o.send) && (fan || !o.send.some((e) => e?.name || e?.thread))) {
          flights.send(o.send, now, sendFormAt === null ? 0 : sendFormAt + SEND_SETTLE - now);
        }
        if (Array.isArray(o.flights)) flights.apply(o.flights, now);
        if (o.flight_pulse && typeof o.flight_pulse === "object") flights.pulse(o.flight_pulse.id, o.flight_pulse.way, now);
      }
    }
    render();
    if (demo === "live" && (kind === "state" || kind === "mood") && typeof data.level === "number") level(data.level);
  }

  async function syncAndStream() {
    try {
      const res = await fetch("/snapshot", { credentials: "same-origin" });
      if (res.ok) {
        const snap = await res.json();
        state.lastId = snap.cursor || 0;
        state.rook = snap.state || "ready";
        state.dark = Boolean(snap.dark);
        state.card = snap.card || null;
        const lastAct = Array.isArray(snap.activity) ? snap.activity.at(-1) : null;
        state.activity = lastAct ? { kind: lastAct.kind || null, label: lastAct.label, detail: lastAct.detail,
                                     n: ++state.step } : null;
        render();
      }
    } catch {}
    const es = new EventSource(`/events?after=${state.lastId}`, { withCredentials: true });
    es.onopen = () => { state.connected = true; };
    es.onerror = () => { state.connected = false; };
    for (const kind of ["state", "activity", "card", "request"]) {
      es.addEventListener(kind, (e) => {
        let data;
        try { data = JSON.parse(e.data); } catch { return; }
        if (!data.live && e.lastEventId) {
          const seq = Number(e.lastEventId);
          if (seq <= state.lastId) return;
          state.lastId = seq;
        }
        apply(kind, data);
      });
    }
  }

  function panelRow(section, item) {
    const row = node("div", "panel-row");
    const pr = section === "prs";
    const url = safeUrl(item.url || item.link || "");
    const title = section === "flights"
      ? (item.name || item.model || item.agent || "New thread")
      : (item.title || item.name);
    const label = node(url || item.media_id ? "button" : "span", "panel-title", title);
    if (url) label.onclick = () => postNative({ action: "open_url", url });
    else if (item.media_id) label.onclick = () => (
      item.kind === "video" ? postNative({ action: "open_media", media_id: item.media_id }) : showMedia(item)
    );
    if (section === "assets" && item.kind === "image" && /^[A-Za-z0-9_-]{24}$/.test(item.media_id)) {
      const thumb = node("img");
      thumb.alt = "";
      thumb.loading = "lazy";
      thumb.onerror = () => thumb.remove();
      thumb.src = "/presence-media/" + item.media_id;
      label.prepend(thumb);
    }
    if (item.detail) {
      const detail = node("details");
      detail.append(node("summary", "", title), node("div", "panel-detail", item.detail));
      row.append(detail);
      if (url) {
        label.textContent = "Open link";
        row.append(label);
      }
    } else row.append(label);
    let source = item.source;
    if (item.until) source += " · " + new Date(item.until * 1000).toLocaleString();
    if (section === "flights") {
      const waiting = item.state === "asking" || item.state === "waiting";
      row.classList.toggle("waiting", waiting);
      const doing = waiting ? "Waiting for you" : (
        item.doing && item.doing !== title && item.doing !== item.name ? item.doing : item.model);
      source = [item.machine, doing || item.agent || "Working"].filter(Boolean).join(" · ");
    }
    if (pr) {
      row.dataset.state = item.state;
      source = `${item.short_repo} #${item.number} · ${item.state}`;
      const badge = node("span", "panel-check", item.stale ? "Unverified" : item.checks);
      badge.dataset.checks = item.stale ? "unknown" : item.checks;
      badge.title = item.checks_note || "";
      row.append(badge);
    }
    if (source) row.append(node("small", "", source));
    return row;
  }

  function showFeed(data) {
    const top = feed.scrollTop;
    const pending = document.getElementById("panel-pending");
    dock.classList.toggle("has-pending", Boolean(data.pending));
    pending.hidden = !data.pending;
    pending.textContent = `${data.pending} waiting`;
    for (const section of ["mailbox", "later", "flights", "assets", "prs", "recent"]) {
      const list = document.getElementById("panel-" + section);
      const items = data[section];
      const summary = list.previousElementSibling;
      summary.dataset.count = items.length;
      // Keep unchanged rows mounted, including expanded questions and the user's text selection.
      const old = new Map([...list.children].map(row => [row.key, row]));
      let at = list.firstElementChild;
      for (const item of items) {
        if (section === "flights") {
          const [machine, thread, extra] = item.id.split("/");
          const env = data.environments[machine];
          if (env && machine === item.machine && item.id.length < 200 && thread && extra === undefined &&
              thread !== "." && thread !== "..") {
            item.link = `https://app.t3.codes/threads/${env}/${encodeURIComponent(thread)}`;
          }
        }
        const key = item.key || item.id || item.media_id || item.link || item.title;
        const previous = old.get(key);
        const value = JSON.stringify(item);
        let row = previous;
        if (!row || row.value !== value) {
          row = panelRow(section, item);
          row.key = key;
          row.value = value;
          if (item.detail && previous?.querySelector("details[open]")) row.querySelector("details").open = true;
          if (previous === at) {
            previous.replaceWith(row);
            at = row;
          }
        }
        if (row !== at) list.insertBefore(row, at);
        at = row.nextElementSibling;
        old.delete(key);
      }
      while (at) {
        const next = at.nextElementSibling;
        at.remove();
        at = next;
      }
    }
    feed.scrollTop = top;
  }

  async function refreshFeed() {
    if (!docked || feedRequest) return;
    const request = feedRequest = new AbortController();
    const error = document.getElementById("panel-error");
    try {
      const response = await fetch("/presence-panel", { signal: request.signal, cache: "no-store" });
      if (!response.ok) throw Error();
      const data = await response.json();
      if (request.signal.aborted) return;
      showFeed(data);
      error.textContent = "";
    } catch {
      if (!request.signal.aborted) error.textContent = "The feed is unavailable. Rook will retry in three seconds.";
    } finally {
      if (feedRequest === request) feedRequest = null;
    }
  }

  function setDemo(mode) {
    if (mode === demo) return;
    clearInterval(demoTimer);
    demo = mode;
    if (liveFlights) {
      flights.resetMetal();
      flights = demo === "live" ? liveFlights : RookFlights.create();
      if (demo === "orrery") {
        flights.setView("always");
        flights.apply(["Dark theme", "Phone app", "Release checks", "Docs"].map((name, i) => ({
          id: "rail-demo/" + i, name, agent: "codex", state: i === 2 ? "asking" : "working",
        })), performance.now() / 1000);
      }
    }
    if (demo === "listen" || demo === "speak") {
      demoTimer = setInterval(() => {
        const t = performance.now() / 1000;
        level(Math.abs(Math.sin(t * 6.3) * Math.sin(t * 1.7)) * (demo === "listen" ? 0.12 : 0.8));
      }, 50);
    }
  }

  function setPanelDock({ revision, open, width, monitor, side = "right", demo: mode }) {
    if (host.spatial) rrev = Math.max(rrev, revision);
    if (revision < dockRevision) return;
    if (settling?.restored) resetStage();
    dockRevision = revision;
    if (companion) open = false;
    dock.style.setProperty("--dock-width", width + "px");
    dock.dataset.monitor = monitor;
    dock.dataset.side = side;
    if (docked !== open) {
      const editor = compose.parentElement;
      closeAnswer();
      clearTimeout(closing);
      docked = open;
      document.body.classList.toggle("docked", open);
      dock.hidden = !open;
      panel.hidden = !open;
      compose.style.maxBlockSize = "";
      if (open) {
        history.append(panel);
        dock.querySelector(".panel-compose").prepend(editor);
        if (shownText !== answer) showAnswer();
        refreshFeed();
        feedTimer = setInterval(refreshFeed, 3000);
      } else {
        clearInterval(feedTimer);
        feedRequest?.abort();
        feedRequest = null;
        panel.append(editor);
        viewer.before(panel);
      }
      clearHover();
      park();
    }
    setDemo(open && Object.hasOwn(DEMOS, mode) ? mode : "live");
    sizeStage();
    render();
    requestAnimationFrame(() => {
      if (docked) {
        sizeStage();
        reportHits();
      }
    });
  }

  // The helper serializes the samples. Only its validated terminal callback may write to core.
  const snapDock = document.getElementById("snap-dock"), snapEdge = document.getElementById("snap-edge");
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  let spatial = null, settling = null, request = 0, rgen = 0, rrev = 0, session = null;
  let pendingMode = null, panelRequest = null, stageGeometry = null;
  let drag = null, dragged = false;

  function indicators(screen, snap = {}) {
    snapDock.hidden = !snap.dock_glow;
    snapEdge.hidden = !snap.edge_glow;
    if (!snapDock.hidden) {
      const { area, home } = screen;
      const rect = RookPeek.dock_rect(home, area);
      Object.assign(snapDock.style, { insetInlineStart: (rect.x - area.x) + "px",
        insetBlockStart: (rect.y - area.y) + "px", inlineSize: rect.w + "px", blockSize: rect.h + "px",
        opacity: snap.dock_glow });
      snapDock.classList.toggle("armed", snap.zone === "dock");
    }
    if (!snapEdge.hidden) {
      snapEdge.dataset.side = snap.candidate;
      snapEdge.style.inlineSize = screen.width + "px";
      snapEdge.style.opacity = snap.edge_glow;
    }
  }

  function resetStage(moving = false) {
    settling = null;
    document.body.classList.toggle("spatial-drag", moving);
    if (moving) {
      hoverLoop = false;
      hoverPlanet = null;
      setCaptionHover(false);
      flights?.pointer(false, null, performance.now() / 1000);
      clearLabelNow();
    }
    if (!moving || !spatialFrames) form.style.removeProperty("transform");
    dock.style.removeProperty("opacity");
    indicators();
    lastHits = "";
    if (spatialFrames) presence?.setSpatialMotion?.(moving);
  }

  function spatialCancel(cancel) {
    const d = spatial || settling;
    if (cancel?.request && cancel.request !== d?.request) return;
    const token = typeof cancel === "string" ? cancel : cancel?.dragToken;
    if (!d || token && d.dragToken && token !== d.dragToken) return;
    const rollback = d === spatial || !d.commit;
    drag = spatial = null;
    resetStage();
    if (d.dock) setPanelDock(d.dock);
    if (d.origin && rollback) {
      peek = d.base;
      const { mode, width, displayId, side, demo } = d.origin;
      if (mode === "companion") {
        companion = true;
        document.body.classList.add("companion");
      }
      setPanelDock({ revision: rrev, open: mode === "panel", width, monitor: displayId, side, demo });
      park();
    }
    render();
  }

  function cancelGesture() {
    if (!spatial && !settling) return false;
    postNative({ action: "spatial_cancel", request: (spatial || settling).request ?? null });
    spatialCancel();
    return true;
  }

  function translateStage(shift, scale = 1) {
    form.style.transform = `translate(${shift.x}px, ${shift.y}px) scale(${scale})`;
    reportHits();
  }

  function spatialRestored({ dragToken, width, height }) {
    const d = settling;
    if (!d || dragToken !== d.dragToken) return;
    if (Math.abs(innerWidth - width) > 1 || Math.abs(innerHeight - height) > 1) {
      d.restored = { dragToken, width, height };
      return;
    }
    resetStage();
    render();
  }

  function settle(d, to, glide, from = stageGeometry?.stage || [0, 0, 1]) {
    const start = performance.now(), duration = d.duration ?? (glide ? 220 : 150);
    const [x, y, scale] = from;
    settling = d;
    d.phase = glide ? "glide" : "settling";
    const frame = () => {
      if (settling !== d) return;
      const t = reduced.matches || !duration ? 1 : Math.min(1, (performance.now() - start) / duration);
      const u = d.dock ? t * t * (3 - 2 * t) : easeOut(t);
      if (glide) {
        const fade = d.dock ? (d.dock.open ? u : 1 - u) : Math.max(0, (t * 220 - 80) / 140);
        dock.style.opacity = fade;
        snapEdge.style.opacity = 1 - fade;
      }
      if (t === 1 && d.dock && !d.dock.open) {
        setPanelDock(d.dock);
        if (peekLayout) to = [0, 0, 1];
      }
      translateStage({ x: x + (to[0] - x) * u, y: y + (to[1] - y) * u }, scale + (to[2] - scale) * u);
      if (spatialFrames) {
        if (t === 1) d.landed = [innerWidth, innerHeight];
        postNative({ action: t < 1 ? "spatial_frame" : "spatial_settled", dragToken: d.dragToken, ...stageGeometry });
      } else if (t === 1) {
        resetStage();
        postNative({ action: "spatial_settled", dragToken: d.dragToken });
        reportHits();
      }
      if (t < 1) requestAnimationFrame(frame);
    };
    if (d.dock || !duration) frame();
    else requestAnimationFrame(frame);
  }

  function peekStage({ cx, cy, area, fy }, scale = 1) {
    return [cx - area.x - area.w / 2, cy - area.y + (atRest() ? 0 : fy) - ANCHOR_TOP, scale];
  }

  function spatialDock(d) {
    resetStage(true);
    settling = d;
    if (d.dock.open) {
      if (peekLayout) d.from = peekStage(peekLayout);
      setPanelDock(d.dock);
      d.to[2] = dockScale(d.dock.width);
    } else {
      rrev = Math.max(rrev, d.dock.revision);
      if (peek?.on) d.to = peekStage(RookPeek.layout(peek.cx, peek.cy, peek.area));
    }
    settle(d, d.to, true, d.from);
  }

  function spatialTick(sample) {
    const d = spatial;
    if (!d || d.request !== sample.request || d.terminal || sample.sampleSeq <= d.seq) return null;
    const { pointer, press, screen, time, dragToken, sampleSeq, origin } = sample;
    if (!d.dragToken) {
      if (sample.gen <= rgen || sample.revision !== d.revision) return null;
      if (companion && origin.mode !== "companion") return null;
      session = sample.session;
      rgen = sample.gen;
      rrev = Math.max(rrev, sample.revision);
      pendingMode = null;
      Object.assign(d, { dragToken, origin, press, base: peek, phase: origin.mode === "peek" ? "free" : "tether",
        anchor: { x: press.x - d.grabOffset.x, y: press.y - d.grabOffset.y } });
    }
    if (d.dragToken !== dragToken || sample.gen !== rgen || sample.session !== session) return null;
    d.seq = sampleSeq;
    const { area } = screen;
    const free = { x: pointer.x - d.grabOffset.x, y: pointer.y - d.grabOffset.y };
    const panelOrigin = origin.mode === "panel";
    const companionOrigin = origin.mode === "companion";
    if (d.phase === "tether") {
      const dx = pointer.x - d.press.x, dy = pointer.y - d.press.y;
      const gain = 1 / (1 + Math.hypot(dx, dy) / 64);
      const elastic = (panelOrigin || companionOrigin)
        ? { x: d.anchor.x + dx * gain, y: d.anchor.y + dy * gain, broken: RookPeek.detached(dx, dy) }
        : RookPeek.tether_pos(d.anchor, pointer, d.press);
      if (!elastic.broken) {
        indicators(screen, (panelOrigin || companionOrigin) ? {} : { zone: "dock", dock_glow: 1 });
        const base = panelOrigin
          ? dockTarget(area, origin.width, origin.side)
          : companionOrigin
            ? [d.anchor.x - area.x - area.w / 2, d.anchor.y - area.y - ANCHOR_TOP - labelDrop, 1]
            : [screen.home.x - area.x - area.w / 2, screen.home.y - area.y - ANCHOR_TOP, 1];
        d.home = base;
        translateStage({ x: elastic.x - area.x - area.w / 2,
          y: elastic.y - area.y - ANCHOR_TOP - (panelOrigin ? 0 : labelDrop) }, d.stage?.[2] ?? base[2]);
      } else {
        d.phase = "free";
        form.style.removeProperty("transform");
        if (panelOrigin) {
          d.suppress = origin.side;
          peek = null;
          setPanelDock({ revision: rrev, open: false, width: origin.width, monitor: origin.displayId, demo: "live" });
        } else if (companionOrigin) {
          companion = false;
          document.body.classList.remove("companion");
        }
        if (!reduced.matches) d.residual = { x: elastic.x - free.x, y: elastic.y - free.y,
          scale: d.stage?.[2] ?? (panelOrigin ? dockScale(origin.width) : 1), time };
        if (!diagram) presence?.sendCommand?.({ cmd: "shimmer" });
      }
    }
    if (d.phase === "free") {
      if (screen.monitor !== origin.displayId) d.suppress = null;
      if (screen.isCompanionHome) {
        Object.assign(d, { monitor: screen.monitor, candidate: null, seam: null, zone: "companion" });
        indicators(screen, {});
        const fy = atRest() ? 0 : RookPeek.form_dy(RookPeek.rooms(free.x, free.y, area));
        d.spot = RookPeek.to_spot(...RookPeek.park_clamp(free.x, free.y - fy, area), area);
        peek = { on: true, revision: rrev, area, monitor: d.monitor, cx: free.x, cy: free.y - fy };
        park();
        render();
        return { dragToken, sampleSeq, ...stageGeometry };
      }
      const seams = RookPeek.seams(sample.frames, sample.index, pointer.y);
      const target = { ...screen, seams };
      let prev = screen.monitor === d.monitor ? d.zone : null;
      if (prev && prev !== "dock" && seams[prev] !== d.seam) prev = null;
      const probe = RookPeek.snap(pointer, free, target, prev, 0, false, d.suppress);
      if (screen.monitor !== d.monitor || !probe.candidate || probe.candidate !== d.candidate || probe.seam !== d.seam) {
        d.entered = time;
      }
      const snap = RookPeek.snap(pointer, free, target, prev, time - d.entered, false, d.suppress);
      if (snap.suppress_cleared) d.suppress = null;
      Object.assign(d, { monitor: screen.monitor, candidate: snap.candidate, seam: snap.seam, zone: snap.zone });
      indicators(screen, snap);
      const { x, y } = snap.shown;
      const lag = d.residual ? 1 - easeOut((time - d.residual.time) / 0.095) : 0;
      // The grab follows the visible form. Only the parked loop uses the inward form offset.
      const loop = atRest();
      const parkedY = y - (loop ? 0 : RookPeek.form_dy(RookPeek.rooms(x, y, area)));
      d.spot = RookPeek.to_spot(...RookPeek.park_clamp(x, parkedY, area), area);
      const cx = x + (d.residual?.x || 0) * lag, cy = y + (d.residual?.y || 0) * lag;
      peek = { on: true, revision: rrev, area, monitor: d.monitor, cx,
        cy: cy - (loop ? 0 : RookPeek.form_dy(RookPeek.rooms(cx, cy, area))) };
      park();
      if (spatialFrames) {
        const k = (1 - (d.residual?.scale ?? 1)) * lag;
        const [px, py] = peekStage(peekLayout);
        form.style.transform = k ? `translate(${px * k}px, ${py * k}px) scale(${1 - k})` : "";
      }
      render();
    }
    return { dragToken, sampleSeq, ...stageGeometry };
  }

  function spatialDrop(sample) {
    const result = spatialTick(sample);
    if (!result) return null;
    const d = spatial;
    d.terminal = true;
    if (d.phase === "free") {
      const { monitor, monitor_name } = sample.screen;
      const mode = d.zone === "companion" ? "companion" : d.zone === "dock" ? "overlay" : d.zone ? "panel" : "peek";
      const origin = d.origin.mode;
      if (!(origin === "companion" && mode === "companion")) {
        const event = origin === "peek" && mode === "peek" ? "peek_parked" : "mode_commit";
        result.commit = { event, origin, mode, session, gen: rgen, revision: sample.revision, monitor, monitor_name,
          rx: d.spot[0], ry: d.spot[1], side: mode === "panel" ? d.zone : d.origin.side };
        d.commit = result.commit;
        d.screen = sample.screen;
      }
    }
    snapDock.hidden = true;
    if (d.commit?.mode !== "panel") snapEdge.hidden = true;
    return result;
  }

  // Called only after the helper validates the terminal token against the current gesture.
  function spatialFinish(token) {
    const d = spatial;
    if (!d?.terminal || token !== d.dragToken) return;
    spatial = drag = null;
    if (spatialFrames) settling = d;
    if (!d.commit) {
      if (d.origin?.mode === "companion" && d.phase === "free") {
        settling = null;
        companion = true;
        document.body.classList.add("companion");
        peek = d.base;
        resetStage();
        park();
        render();
        postNative({ action: "spatial_settled", dragToken: d.dragToken });
        return;
      }
      return settle(d, d.home, false);
    }
    const { mode, monitor, side, rx, ry, event } = d.commit;
    const { area, width, home } = d.screen;
    pendingMode = event === "mode_commit" ? d : null;
    const from = peekStage(peekLayout, stageGeometry?.stage?.[2]);
    if (mode === "companion") {
      companion = true;
      document.body.classList.add("companion");
      peek = { ...d.base, on: false, revision: rrev };
      resetStage();
      park();
      render();
      return;
    }
    peek = mode === "panel" ? d.base : { on: mode === "peek", revision: rrev, area, monitor,
      cx: area.x + rx * area.w, cy: area.y + ry * area.h };
    park();
    if (mode === "panel") {
      setPanelDock({ revision: rrev, open: true, width, monitor, side, demo: d.origin.demo });
      dock.style.opacity = 0;
      translateStage({ x: from[0], y: from[1] }, from[2]);
      settle(d, dockTarget(area, width, side), true);
    } else if (mode === "overlay" && home) {
      translateStage({ x: from[0], y: from[1] }, from[2]);
      settle(d, [home.x - area.x - area.w / 2, home.y - area.y - ANCHOR_TOP, 1], false);
    } else if (spatialFrames) {
      const [x, y] = peekStage(peekLayout);
      const shift = [from[0] - x * from[2], from[1] - y * from[2], from[2]];
      d.duration = Math.hypot(from[0] - x, from[1] - y) > 0.5 || from[2] !== 1 ? 95 : 0;
      translateStage({ x: shift[0], y: shift[1] }, shift[2]);
      settle(d, [0, 0, 1], false, shift);
    } else render();
  }

  function modeResult(result) {
    if (result.session !== session) return;
    const stale = result.revision < rrev;
    rrev = Math.max(rrev, result.revision);
    if (!pendingMode || result.gen !== rgen) return;
    const d = pendingMode;
    pendingMode = null;
    if (result.accepted || stale) return;
    resetStage();
    const s = result.snapshot;
    companion = !!s.companion_connected;
    document.body.classList.toggle("companion", companion);
    const area = d.base?.monitor === s.peek.monitor ? d.base.area : d.screen.area;
    peek = { ...s.peek, revision: rrev, area, cx: area.x + s.peek.rx * area.w, cy: area.y + s.peek.ry * area.h };
    setPanelDock({ ...s, revision: rrev, open: s.panel });
    park();
    render();
  }

  function bindAnswerPanel() {
    const hit = document.getElementById("swarm-hit");
    const caption = document.getElementById("caption");
    const body = document.getElementById("answer-body");
    const copyAll = document.getElementById("answer-copy");
    document.getElementById("panel-close").onclick = () => {
      if (!host.spatial) return postNative({ action: "panel_close", mode: "overlay" });
      panelRequest = String(++request);
      postNative({ event: "panel_request", request_id: panelRequest, action: "close", mode: "overlay" });
    };
    document.getElementById("panel-send").onclick = sendTyped;
    document.getElementById("panel-pending").onclick = () => {
      const mailbox = document.getElementById("panel-mailbox").parentElement;
      mailbox.open = true;
      mailbox.scrollIntoView({ block: "start" });
    };
    document.getElementById("viewer-close").onclick = () => closeMedia("close mark");
    document.getElementById("viewer-open").onclick = () => {
      if (media?.shown) postNative({ action: "open_media", ...media.ref });
    };
    form.addEventListener("transitionrun", e => { if (e.target === form) stageMotion(); });
    form.addEventListener("transitionend", e => { if (e.target === form) reportHits(); });
    window.addEventListener("contextmenu", e => {
      if (!host.spatial || !cancelGesture()) return;
      e.preventDefault();
      e.stopImmediatePropagation();
    }, true);
    hit.addEventListener("pointerdown", (e) => {
      if (docked && !host.spatial || e.button !== 0 || spatial || companion && !host.spatial) return;
      // Clear any stale pointer state from a resize-interrupted press; SpatialDrag.start takes over cleanly from settling.
      drag = null;
      if (host.spatial) {
        e.preventDefault();  // Preserve the editor's focus until the press becomes a drag.
        const rect = hit.getBoundingClientRect();
        drag = { pointerId: e.pointerId, screenX: e.screenX, screenY: e.screenY, stage: stageGeometry?.stage,
          grabOffset: { x: e.clientX - rect.left - rect.width / 2, y: e.clientY - rect.top - rect.height / 2 } };
      } else drag = e;
      try { hit.setPointerCapture(e.pointerId); } catch {}
      dragged = false;
      if (labelShown === "LAST ANSWER\n") clearLabelNow();
    });
    hit.addEventListener("pointermove", (e) => {
      if (docked && !host.spatial || drag?.pointerId !== e.pointerId) return;
      const dx = e.screenX - drag.screenX, dy = e.screenY - drag.screenY;
      if (!dragged && Math.hypot(dx, dy) < 6) return;
      dragged = true;
      if (host.spatial) {
        if (spatial) return;
        if (settling?.dock && !settling.dock.open) setPanelDock(settling.dock);
        resetStage(true);
        spatial = { ...drag, request: ++request, revision: rrev, seq: 0 };
        if (!postNative({ action: "spatial_start", request, revision: rrev, stage: drag.stage })) spatialCancel();
        else if (docked) compose.blur();
        return;
      }
      if (peekLayout) {
        clearLabelNow();
        const offsetX = drag.clientX - (peekLayout.cx - peekLayout.area.x);
        const offsetY = drag.clientY - (peekLayout.cy - peekLayout.area.y);
        drag = null;
        postNative({ action: "peek_drag_start", offsetX, offsetY });
        return;
      }
      drag = e;
      postNative({ action: "drag", dx, dy });
    });
    function endDrag(e) {
      if (drag?.pointerId !== e.pointerId) return;
      drag = null;
      if (host.spatial) {
        if (e.type === "pointercancel") cancelGesture();
      } else if (!peekLayout) postNative({ action: "drag_end" });
    }
    hit.addEventListener("pointerup", endDrag);
    hit.addEventListener("pointercancel", endDrag);
    hit.addEventListener("lostpointercapture", endDrag);
    window.addEventListener("pointerup", endDrag);
    const setShiftHeld = (on) => {
      const next = Boolean(on);
      if (next === shiftHeld) return;
      shiftHeld = next;
      render();
    };
    const overPause = (e) => {
      if (!pauseBtn || pauseBtn.hidden) return false;
      const r = pauseBtn.getBoundingClientRect();
      return e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom;
    };
    window.addEventListener("keydown", (e) => { if (e.key === "Shift") setShiftHeld(true); });
    window.addEventListener("keyup", (e) => { if (e.key === "Shift") setShiftHeld(false); });
    window.addEventListener("blur", () => { drag = null; setShiftHeld(false); });
    hit.addEventListener("pointermove", (e) => {
      setShiftHeld(e.shiftKey);
      if (pauseBtn) pauseBtn.classList.toggle("is-hovered", overPause(e));
    });
    hit.addEventListener("pointerleave", () => {
      if (pauseBtn) pauseBtn.classList.remove("is-hovered");
    });
    hit.addEventListener("click", (e) => {
      if (dragged && (!docked || host.spatial)) {
        dragged = false;
        e.preventDefault();
        return;
      }
      if (overPause(e)) {
        const stopNow = (shiftHeld || e.shiftKey) && hoverLoop && !state.quiet && ["thinking", "speaking"].includes(state.rook);
        if (stopNow) {
          for (const c of captions) fadeCaption(c, performance.now() / 1000, QUICK_OUT);
          postNative({ action: "interrupt" });
        } else {
          postNative({ action: state.paused ? "resume" : "pause" });
        }
        return;
      }
      if (debugReplay && atRest()) postNative({ action: "loop_click", shift: e.shiftKey });
      else toggleAnswer();
    });
    hit.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      if (e.shiftKey && atRest()) postNative({ action: "debug_replay", shift: true });
    });
    stop.addEventListener("click", () => {
      if (stop.hidden) return;
      for (const c of captions) fadeCaption(c, performance.now() / 1000, QUICK_OUT);
      postNative({ action: "interrupt" });
    });
    const loopHover = (on) => {
      if (on && (spatial || settling)) return;
      hoverLoop = on;
      flights?.pointer(on, hoverPlanet, performance.now() / 1000);
      render();
    };
    const swarm = document.getElementById("swarm");
    swarm.addEventListener("pointerenter", () => loopHover(true));
    swarm.addEventListener("pointerleave", () => loopHover(false));
    document.addEventListener("pointermove", hitPlanet, true);
    document.addEventListener("click", hitPlanet, true);
    document.documentElement.addEventListener("mouseleave", clearHover);
    // The captions sit under the pointer-less body; RookHelper passes the pointer to the page only over their box.
    caption.style.pointerEvents = "auto";
    caption.addEventListener("click", () => { if (captionOpens()) toggleAnswer(); });
    caption.addEventListener("pointerenter", () => setCaptionHover(true));
    caption.addEventListener("pointerleave", () => setCaptionHover(false));
    document.getElementById("answer-prev").addEventListener("click", () => stepHistory(-1));
    document.getElementById("answer-next").addEventListener("click", () => stepHistory(1));
    document.getElementById("answer-close").addEventListener("click", closeAnswer);
    // RookHelper resizes the window as the panel opens and closes, which moves the boxes: measure them again.
    window.addEventListener("resize", () => {
      if (settling?.restored) return spatialRestored(settling.restored);
      if (settling?.landed && (innerWidth < settling.landed[0] || innerHeight < settling.landed[1])) {
        form.style.removeProperty("transform");
      }
      if (companion || docked) sizeStage();
      else if (peekLayout && !spatial) {
        peek.area = { ...peek.area, w: innerWidth, h: innerHeight };
        park();
        syncMetalFlights();
      }
      lastHits = "";
      reportHits();
    });
    reportHits();  // At once, so the resting loop takes the pointer before any answer or flight comes.
    copyAll.addEventListener("click", () => copyText(answer, copyAll, "copy all"));
    compose.addEventListener("focus", reportHits);
    compose.addEventListener("blur", reportHits);
    compose.addEventListener("input", reportHits);  // The box grows with its text, and the panel's box with it.
    new ResizeObserver(() => { if (quickOpen) reportHits(); }).observe(panel);
    const fitQuick = new ResizeObserver(() => {
      if (!quickOpen) return;
      const pasted = document.getElementById("answer-pasted");
      panel.style.setProperty("--quick-height", `${compose.offsetHeight + pasted.offsetHeight}px`);
      reportHits();
    });
    fitQuick.observe(compose);
    fitQuick.observe(document.getElementById("answer-pasted"));
    // A paste with text pastes the text, as a chat box does; one with images and no text attaches them.
    compose.addEventListener("paste", (e) => {
      const items = [...(e.clipboardData?.items || [])];
      if (items.some((item) => item.kind === "string" && item.type === "text/plain")) return;
      const files = items.filter((item) => item.kind === "file" && PASTE_TYPES.includes(item.type))
        .map((item) => item.getAsFile()).filter(Boolean);
      if (!files.length) return;
      e.preventDefault();
      files.forEach(attach);
    });
    // A click on a link opens it in the default browser, unless the press selected text; a code block's copy control
    // copies that block.
    body.addEventListener("click", (e) => {
      const copy = e.target.closest("button[data-copy]");
      if (copy) {
        copyText(copy.dataset.copy, copy, "copy");
        return;
      }
      const url = e.target.closest(".link[data-url]")?.dataset.url;
      if (url && window.getSelection().isCollapsed && !postNative({ action: "open_url", url })) {
        window.open(url, "_blank", "noopener,noreferrer");
      }
    });
    // With keyboard focus (after a click in the panel): Cmd+C copies the selection, Cmd+A selects the answer, Escape
    // closes the panel, and the arrows, Page Up, Page Down, Home, End and Space scroll the page.
    // In the typing box: Enter sends, Shift+Enter adds a line, and Enter that ends an input method's word only ends it.
    // Cmd+C and Cmd+A work on the box here; RookHelper sends Cmd+X, Cmd+V and undo to it (an accessory app has no
    // Edit menu). The arrows, word moves and the rest are the text field's own.
    window.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && cancelGesture()) {
        e.preventDefault();
        return;
      }
      if (media) {
        if (e.key === "Escape") closeMedia("escape");
        else return;
        e.preventDefault();
        return;
      }
      if (e.key === "Escape" && !panelOpen && !quickOpen && !(docked && e.target === compose) && guide && guide.until !== "listening" && !banner.hidden) {
        dismissGuide();
        e.preventDefault();
        return;
      }
      if (!panelOpen && !quickOpen && !(docked && e.target === compose)) return;
      const key = e.key.toLowerCase();
      if (e.target === compose) {
        if (e.key === "Enter" && !e.shiftKey && !e.isComposing) sendTyped();
        else if (e.key === "Escape") docked ? compose.blur() : closeAnswer();
        else if (e.metaKey && key === "c") copyText(compose.value.slice(compose.selectionStart, compose.selectionEnd));
        else if (e.metaKey && key === "a") compose.select();
        else return;
        e.preventDefault();
        return;
      }
      if (e.key === "Escape") {
        closeAnswer();
      } else if (e.metaKey && key === "c" || e.ctrlKey && e.shiftKey && key === "c") {
        copyText(window.getSelection().toString());
      } else if (e.metaKey && key === "a") {
        window.getSelection().selectAllChildren(body);
      } else {
        if (document.activeElement !== body && !e.target.closest?.("button")) body.focus({ preventScroll: true });
        return;
      }
      e.preventDefault();
    });
  }

  async function boot() {
    if (pack && packManifest === undefined) await selectPack(pack);
    const flipbook = packManifest?.kind === "flipbook" && typeof ThemePresence !== "undefined";
    document.body.classList.toggle("pack-mode", flipbook);
    if (guideDismiss) guideDismiss.addEventListener("click", dismissGuide);
    document.body.classList.toggle("spatial", host.spatial);
    bindAnswerPanel();
    const canvas = document.getElementById("dust");
    if (flipbook) {
      flights = liveFlights = null;
      presence = ThemePresence.phone({ base: `/themes/${pack}/` });
    } else if (typeof RookPresence !== "undefined") {
      presence = RookPresence;
    }
    if (presence) {
      await presence.load(canvas, { animateAtRest: true, anchorTop: ANCHOR_TOP });
      if (packManifest) presence.setManifest?.(packManifest);
      if (peekLayout) presence.setPeek?.(peekLayout);
      // The native surface follows the reported stage transform. Measure its canvas before that transform.
      if (presence.stats?.metalV2) document.body.prepend(canvas);
      if (presence === RookPresence && flights) {
        presence.setLayer(flightsFrame, metalLayout);
      }
      state.ready = true;
      render();
    }
    syncAndStream();
  }

  const host = window.rookPresenceHost = {
    spatial: window.rookSpatial === true,
    spatialTick, spatialDrop, spatialFinish, spatialCancel, spatialRestored, spatialDock, modeResult,
    refreshHits() {
      lastHits = "";
      requestAnimationFrame(reportHits);
    },
    companionChanged: name => apply("overlay", { companion_screen: name }),
    apply,
    clearHover,
    toggleAnswer,
    closeAnswer,
    toggleQuickType,
    setPeek,
    setPanelDock,
    stepHistory,
    sendTyped,
    info() {
      return {
        ready: state.ready,
        revision: rrev, phase: spatial?.phase || settling?.phase || "idle", zone: spatial?.zone || null,
        connected: state.connected,
        pack: pack || "devs",
        gl: Boolean(presence?.stats?.gl),
        metal: Boolean(presence?.stats?.metal),
        metalV2: Boolean(presence?.stats?.metalV2),
        form: presence?.form ? presence.form() : null,
        forms: presence?.forms ? presence.forms().length : 0,
        answers: answers.length,
        panelOpen,
        quickOpen,
        peek: peekLayout,
        docked,
        demo,
        frames: presence?.stats?.frames ?? 0,
        running: Boolean(presence?.stats?.running),
        flights: flights ? flights.info() : null,
      };
    },
  };

  window.addEventListener("DOMContentLoaded", () => { boot().catch(() => {}); });
})();
