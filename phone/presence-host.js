// Standalone transparent presence host page for desktop web views (macOS RookHelper.app).
// Loads phone/presence.js (WebGL gold dust) by default, or themes/forge/presence.js when ?pack=<name> is set,
// and drives it from the same /snapshot and /events SSE stream that the phone app uses.
"use strict";

(() => {
  const params = new URLSearchParams(location.search);
  const pack = (params.get("pack") || "").replace(/[^a-z0-9_-]/gi, "");
  const ANSWER_HISTORY = 10;
  const state = {
    rook: "ready",
    dark: false,
    card: null,
    activity: null,
    quiet: false,
    font: "",
    step: 0,
    lastId: 0,
    connected: false,
    ready: false,
    answers: [],
    answerIndex: -1,
    panelOpen: false,
  };
  let presence = null;
  let lastNotifiedPanel = "";

  function postNative(payload) {
    try {
      const handler = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.rookPanel;
      if (handler && typeof handler.postMessage === "function") {
        handler.postMessage(payload);
        return true;
      }
    } catch {}
    return false;
  }

  function notifyPanelState() {
    const key = `${state.panelOpen ? 1 : 0}:${state.answers.length > 0 ? 1 : 0}`;
    if (key === lastNotifiedPanel) return;
    lastNotifiedPanel = key;
    postNative({ action: "panel_state", open: state.panelOpen, hasAnswers: state.answers.length > 0 });
  }

  function safeUrl(raw) {
    try {
      const parsed = new URL(raw);
      return (parsed.protocol === "http:" || parsed.protocol === "https:") ? parsed.href : null;
    } catch {
      return null;
    }
  }

  function appendInline(parent, text) {
    const tokenRe = /(`[^`]+`|\*\*[^*]+\*\*|\*[^*\n]+\*|\[[^\]]+\]\((https?:\/\/[^\s)]+)\)|(https?:\/\/[^\s<>()]+))/g;
    let last = 0;
    let match;
    while ((match = tokenRe.exec(text)) !== null) {
      if (match.index > last) parent.append(text.slice(last, match.index));
      const tok = match[0];
      if (tok.startsWith("`")) {
        const code = document.createElement("code");
        code.textContent = tok.slice(1, -1);
        parent.append(code);
      } else if (tok.startsWith("**")) {
        const strong = document.createElement("strong");
        strong.textContent = tok.slice(2, -2);
        parent.append(strong);
      } else if (tok.startsWith("*")) {
        const em = document.createElement("em");
        em.textContent = tok.slice(1, -1);
        parent.append(em);
      } else if (tok.startsWith("[")) {
        const split = tok.indexOf("](");
        const label = tok.slice(1, split);
        const href = safeUrl(match[2]);
        if (href) {
          const a = document.createElement("a");
          a.href = href;
          a.textContent = label;
          a.dataset.externalUrl = href;
          parent.append(a);
        } else {
          parent.append(tok);
        }
      } else {
        const cleaned = tok.replace(/[.,;:!?)]+$/, "");
        const trailing = tok.slice(cleaned.length);
        const href = safeUrl(cleaned);
        if (href) {
          const a = document.createElement("a");
          a.href = href;
          a.textContent = cleaned;
          a.dataset.externalUrl = href;
          parent.append(a);
          if (trailing) parent.append(trailing);
        } else {
          parent.append(tok);
        }
      }
      last = match.index + tok.length;
    }
    if (last < text.length) parent.append(text.slice(last));
  }

  function renderMarkdown(container, markdown) {
    const frag = document.createDocumentFragment();
    const lines = String(markdown || "").replace(/\r\n?/g, "\n").split("\n");
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (!line.trim()) { i++; continue; }
      if (/^```/.test(line.trim())) {
        const codeLines = [];
        i++;
        while (i < lines.length && !/^```/.test(lines[i].trim())) {
          codeLines.push(lines[i]);
          i++;
        }
        if (i < lines.length) i++;
        const pre = document.createElement("pre");
        const code = document.createElement("code");
        code.textContent = codeLines.join("\n");
        pre.append(code);
        frag.append(pre);
        continue;
      }
      const h = /^(#{1,3})\s+(.+)$/.exec(line);
      if (h) {
        const el = document.createElement(`h${h[1].length}`);
        appendInline(el, h[2].trim());
        frag.append(el);
        i++;
        continue;
      }
      if (/^([-*_])\1{2,}\s*$/.test(line.trim())) {
        frag.append(document.createElement("hr"));
        i++;
        continue;
      }
      if (line.includes("|") && i + 1 < lines.length && /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1])) {
        const splitRow = (row) => row.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
        const table = document.createElement("table");
        const thead = document.createElement("thead");
        const hr = document.createElement("tr");
        for (const cell of splitRow(line)) {
          const th = document.createElement("th");
          appendInline(th, cell);
          hr.append(th);
        }
        thead.append(hr);
        table.append(thead);
        const tbody = document.createElement("tbody");
        i += 2;
        while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
          const tr = document.createElement("tr");
          for (const cell of splitRow(lines[i])) {
            const td = document.createElement("td");
            appendInline(td, cell);
            tr.append(td);
          }
          tbody.append(tr);
          i++;
        }
        table.append(tbody);
        frag.append(table);
        continue;
      }
      if (/^\s*[-*•]\s+/.test(line)) {
        const ul = document.createElement("ul");
        while (i < lines.length && /^\s*[-*•]\s+/.test(lines[i])) {
          const li = document.createElement("li");
          appendInline(li, lines[i].replace(/^\s*[-*•]\s+/, ""));
          ul.append(li);
          i++;
        }
        frag.append(ul);
        continue;
      }
      if (/^\s*\d+\.\s+/.test(line)) {
        const ol = document.createElement("ol");
        while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
          const li = document.createElement("li");
          appendInline(li, lines[i].replace(/^\s*\d+\.\s+/, ""));
          ol.append(li);
          i++;
        }
        frag.append(ol);
        continue;
      }
      const pLines = [];
      while (i < lines.length && lines[i].trim() && !/^(```|#{1,3}\s+|[-*•]\s+|\d+\.\s+|([-*_])\2{2,}\s*$)/.test(lines[i].trim())) {
        if (lines[i].includes("|") && i + 1 < lines.length && /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1])) break;
        pLines.push(lines[i]);
        i++;
      }
      const p = document.createElement("p");
      appendInline(p, pLines.join(" "));
      frag.append(p);
    }
    container.replaceChildren(frag);
  }

  function pushAnswer(text) {
    const clean = typeof text === "string" ? text.trim() : "";
    if (!clean) return;
    if (state.answers.at(-1) === clean) return;
    const wasLatest = !state.panelOpen || state.answerIndex === state.answers.length - 1 || state.answerIndex < 0;
    state.answers.push(clean);
    if (state.answers.length > ANSWER_HISTORY) {
      state.answers.splice(0, state.answers.length - ANSWER_HISTORY);
      if (state.answerIndex > 0) state.answerIndex--;
    }
    if (wasLatest) state.answerIndex = state.answers.length - 1;
    drawAnswerPanel();
  }

  function seedAnswers(list) {
    if (!Array.isArray(list)) return;
    const cleaned = list.filter((x) => typeof x === "string" && x.trim()).map((x) => x.trim()).slice(-ANSWER_HISTORY);
    if (!cleaned.length) return;
    state.answers = cleaned;
    state.answerIndex = cleaned.length - 1;
    drawAnswerPanel();
  }

  function drawAnswerPanel() {
    const hit = document.getElementById("swarm-hit");
    const panel = document.getElementById("answer-panel");
    const body = document.getElementById("answer-body");
    const count = document.getElementById("answer-count");
    const prev = document.getElementById("answer-prev");
    const next = document.getElementById("answer-next");
    if (!panel || !body) return;
    const total = state.answers.length;
    if (hit) hit.hidden = total === 0;
    if (total === 0) state.panelOpen = false;
    panel.hidden = !state.panelOpen;
    if (state.panelOpen && total > 0) {
      const idx = Math.max(0, Math.min(total - 1, state.answerIndex));
      state.answerIndex = idx;
      if (count) count.textContent = `${idx + 1} / ${total}`;
      if (prev) prev.disabled = idx <= 0;
      if (next) next.disabled = idx >= total - 1;
      renderMarkdown(body, state.answers[idx]);
      body.scrollTop = 0;
    }
    notifyPanelState();
  }

  function toggleAnswerPanel(force) {
    if (!state.answers.length) {
      state.panelOpen = false;
      drawAnswerPanel();
      return false;
    }
    const next = typeof force === "boolean" ? force : !state.panelOpen;
    state.panelOpen = next;
    if (next && (state.answerIndex < 0 || state.answerIndex >= state.answers.length)) {
      state.answerIndex = state.answers.length - 1;
    }
    drawAnswerPanel();
    return state.panelOpen;
  }

  function stepAnswer(delta) {
    if (!state.answers.length) return;
    const next = Math.max(0, Math.min(state.answers.length - 1, state.answerIndex + delta));
    if (next !== state.answerIndex) {
      state.answerIndex = next;
      drawAnswerPanel();
    }
  }

  function moodAndKind() {
    if (state.card) return ["waiting", null, null];
    if (state.activity && state.rook !== "speaking") return ["thinking", state.activity.kind || null, state.activity.n];
    if (["listening", "transcribing", "speaking", "thinking", "error"].includes(state.rook)) return [state.rook, null, null];
    return [state.dark ? "dark" : "resting", null, null];
  }

  // The label under the form, as the Linux overlay's label_text picks it: the running tool's label while thinking,
  // else the state's own word. A quiet turn, a card, speaking and rest show none.
  const STATE_LABELS = { listening: "Listening", transcribing: "Transcribing", thinking: "Thinking" };
  const LABEL_OUT = 180;  // ms: Linux fades the old label out in 0.18 s before the new one comes in.
  let labelShown = "\n";
  let labelTimer = 0;

  function drawLabel() {
    let [text, detail] = ["", ""];
    if (state.quiet || state.card) {
      // Nothing to show.
    } else if (state.rook === "thinking" && state.activity) {  // Only while thinking, as on Linux.
      text = (state.activity.label || STATE_LABELS.thinking).replace(/\.$/, "");
      detail = state.activity.detail || "";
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
    const fits = (part) => { fill(part); return box.offsetHeight <= 2 * lines + 1; };
    const clause = (w) => /[,;:]$|^[-–—]$/.test(w);
    const len = (part) => part.join(" ").length;
    const linesOf = (part) => {
      fill(part);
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
      if (fits(words)) { pages.push(linesOf(words)); break; }
      let n = 1;
      while (n + 1 < words.length && fits(words.slice(0, n + 1))) n++;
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
      pages.push(linesOf(words.slice(0, cut)));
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
    frameAt = captions.length ? frameAt : null;
    if (captions.length) requestAnimationFrame(drawCaptions);
  }

  function applyCaption(data) {
    const now = performance.now() / 1000;
    const start = !captions.length;
    if (typeof data.caption === "string" && data.caption.trim()) {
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
  }

  function captionState(rook) {
    const now = performance.now() / 1000;
    if (rook === "listening") for (const c of captions) fadeCaption(c, now, QUICK_OUT);
    else if (["result", "error", "hidden"].includes(rook)) for (const c of captions) c.ended = true;
  }

  function render() {
    drawLabel();
    if (!presence) return;
    const [mood, kind, n] = moodAndKind();
    presence.set(mood, kind, n);
  }

  function apply(kind, data) {
    if (!data || typeof data !== "object") return;
    if (kind === "caption") {
      applyCaption(data);
      return;
    }
    if (kind === "state") {
      if (data.state !== undefined && data.state !== state.rook) captionState(data.state);
      if (data.state !== undefined) state.rook = data.state;
      if (data.dark !== undefined) state.dark = Boolean(data.dark);
      if (data.state === "ready") state.activity = null;
      if (typeof data.level === "number" && presence) presence.setLevel(data.level);
    } else if (kind === "activity") {
      state.activity = { kind: data.kind || null, label: data.label, detail: data.detail, n: ++state.step };
    } else if (kind === "card") {
      state.card = data.state === "resolved" ? null : data;
    } else if (kind === "request") {
      if (typeof data.answer === "string" && data.answer.trim()) pushAnswer(data.answer);
      if (data.answer || ["done", "failed", "empty", "cancelled"].includes(data.state)) state.activity = null;
    } else if (kind === "level" && typeof data.level === "number" && presence) {
      presence.setLevel(data.level);
      return;
    } else if (kind === "mood" && data.mood) {
      state.rook = data.mood === "resting" ? "ready" : data.mood;
      state.activity = data.kind ? { kind: data.kind, n: ++state.step } : null;
      if (typeof data.level === "number" && presence) presence.setLevel(data.level);
    } else if (kind === "overlay" && data.overlay && typeof data.overlay === "object") {
      // What the Linux overlay gets, from Rook through RookHelper. The page reads the font, whether a turn is
      // quiet, and answer history / written details from it.
      const o = data.overlay;
      if (typeof o.font === "string") document.getElementById("label").dataset.font = state.font = o.font;
      if (typeof o.state === "string") state.quiet = o.state === "thinking" && o.quiet === true;
      if (Array.isArray(o.answers)) seedAnswers(o.answers);
      if (typeof o.details === "string" && o.details.trim() && (o.state === "result" || o.state === "speaking")) {
        pushAnswer(o.details);
      }
      if (o.toggle_answer === true) toggleAnswerPanel();
    }
    render();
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
        if (Array.isArray(snap.requests)) {
          const hist = snap.requests.filter((r) => r && typeof r.answer === "string" && r.answer.trim()).map((r) => r.answer.trim());
          if (hist.length && !state.answers.length) seedAnswers(hist);
        }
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

  function bindAnswerPanel() {
    const hit = document.getElementById("swarm-hit");
    const prev = document.getElementById("answer-prev");
    const next = document.getElementById("answer-next");
    const copy = document.getElementById("answer-copy");
    const close = document.getElementById("answer-close");
    const body = document.getElementById("answer-body");
    if (hit) hit.addEventListener("click", () => toggleAnswerPanel());
    if (prev) prev.addEventListener("click", () => stepAnswer(-1));
    if (next) next.addEventListener("click", () => stepAnswer(1));
    if (close) close.addEventListener("click", () => toggleAnswerPanel(false));
    if (copy) {
      copy.addEventListener("click", async () => {
        const text = state.answers[state.answerIndex] || "";
        if (!text) return;
        let ok = false;
        try {
          if (navigator.clipboard && navigator.clipboard.writeText) {
            await navigator.clipboard.writeText(text);
            ok = true;
          }
        } catch {}
        if (!ok) postNative({ action: "copy_text", text });
        const orig = copy.textContent;
        copy.textContent = "Copied";
        setTimeout(() => { copy.textContent = orig; }, 1200);
      });
    }
    if (body) {
      body.addEventListener("click", (e) => {
        const a = e.target && e.target.closest ? e.target.closest("a[data-external-url]") : null;
        if (!a) return;
        e.preventDefault();
        const url = safeUrl(a.dataset.externalUrl);
        if (!url) return;
        if (!postNative({ action: "open_url", url })) window.open(url, "_blank", "noopener,noreferrer");
      });
    }
    window.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && state.panelOpen) toggleAnswerPanel(false);
    });
  }

  async function boot() {
    bindAnswerPanel();
    const canvas = document.getElementById("dust");
    if (pack && typeof ThemePresence !== "undefined") {
      presence = ThemePresence.phone({ base: `/themes/${pack}/` });
    } else if (typeof RookPresence !== "undefined") {
      presence = RookPresence;
    }
    if (presence) {
      await presence.load(canvas);
      state.ready = true;
      render();
    }
    syncAndStream();
  }

  window.rookPresenceHost = {
    apply,
    toggleAnswerPanel,
    stepAnswer,
    info() {
      return {
        ready: state.ready,
        connected: state.connected,
        pack: pack || "devs",
        gl: Boolean(presence?.stats?.gl),
        form: presence?.form ? presence.form() : null,
        forms: presence?.forms ? presence.forms().length : 0,
        answers: state.answers.length,
        panelOpen: state.panelOpen,
      };
    },
  };

  window.addEventListener("DOMContentLoaded", () => { boot().catch(() => {}); });
})();
