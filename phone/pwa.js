// Rook PWA walk-away & Background updates support:
// - Authoritative SSE `route` filtering ("phone" | "desktop")
// - Once-per-turn audio deduplication with persisted played turn IDs
// - Service Worker, Web Push subscription toggle ("Background updates"), and notification tap handling
// - VPN-agnostic reconnect banner
(() => {
  "use strict";

  const PLAYED_TURNS_KEY = "rook.playedTurnIDs";
  const BACKGROUND_UPDATES_KEY = "rook.backgroundUpdates";
  const MAX_PLAYED_TURNS = 200;
  const HUMAN_SOURCES = new Set(["", "spoken", "typed"]);

  function isSilentPass(answer) {
    return String(answer || "").trim().toUpperCase() === "PASS";
  }

  function isDesktopHumanTurn(exchange) {
    if (!exchange || typeof exchange !== "object") return false;
    const client = String(exchange.client || "").trim().toLowerCase();
    const source = String(exchange.source || "").trim().toLowerCase();
    return client === "desktop" && HUMAN_SOURCES.has(source);
  }

  function shouldAutoDeliverRequest(exchange, route) {
    if (!exchange || typeof exchange !== "object") return false;
    if (isSilentPass(exchange.answer)) return false;
    const normalizedRoute = typeof route === "string" ? route.trim().toLowerCase() : "";
    if (normalizedRoute) return normalizedRoute === "phone";
    return !isDesktopHumanTurn(exchange);
  }

  function shouldAutoDeliverNotice(route) {
    const normalizedRoute = typeof route === "string" ? route.trim().toLowerCase() : "";
    if (normalizedRoute) return normalizedRoute !== "desktop";
    return true;
  }

  function spokenPreview(text) {
    const trimmed = String(text || "").trim();
    if (!trimmed || isSilentPass(trimmed)) return "";
    const firstParagraph = trimmed.split(/\n\s*\n/, 1)[0].trim() || trimmed;
    return firstParagraph.length > 240 ? `${firstParagraph.slice(0, 237)}…` : firstParagraph;
  }

  function createMemoryStorage() {
    const map = new Map();
    return {
      getItem(k) { return map.has(k) ? map.get(k) : null; },
      setItem(k, v) { map.set(k, String(v)); },
      removeItem(k) { map.delete(k); },
    };
  }

  function createWalkawayController(storageArg) {
    const storage = storageArg || createMemoryStorage();
    const playedTurnIDs = new Set();
    let playedOrder = [];
    const speechStreamTurns = new Set();
    const inFlightSpeechTurns = new Set();
    const notifiedTurns = new Set();

    try {
      const raw = storage.getItem(PLAYED_TURNS_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed)) {
          playedOrder = parsed.map((id) => String(id)).filter(Boolean).slice(-MAX_PLAYED_TURNS);
          for (const id of playedOrder) playedTurnIDs.add(id);
        }
      }
    } catch { /* Ignore corrupt storage. */ }

    let backgroundUpdatesEnabled = false;
    let hasExplicitPref = false;
    try {
      const saved = storage.getItem(BACKGROUND_UPDATES_KEY);
      if (saved === "1" || saved === "true") {
        backgroundUpdatesEnabled = true;
        hasExplicitPref = true;
      } else if (saved === "0" || saved === "false") {
        backgroundUpdatesEnabled = false;
        hasExplicitPref = true;
      }
    } catch { /* Ignore storage errors. */ }

    function setEnabled(on, { explicit = true } = {}) {
      backgroundUpdatesEnabled = Boolean(on);
      if (explicit) {
        hasExplicitPref = true;
        try { storage.setItem(BACKGROUND_UPDATES_KEY, backgroundUpdatesEnabled ? "1" : "0"); } catch {}
      }
      return backgroundUpdatesEnabled;
    }

    function isEnabled() {
      return backgroundUpdatesEnabled;
    }

    function hasExplicitPreference() {
      return hasExplicitPref;
    }

    function hasPlayedTurn(turnId) {
      return Boolean(turnId) && playedTurnIDs.has(String(turnId));
    }

    function markTurnPlayed(turnId) {
      const id = String(turnId || "").trim();
      if (!id) return false;
      if (playedTurnIDs.has(id)) return false;
      playedTurnIDs.add(id);
      playedOrder.push(id);
      if (playedOrder.length > MAX_PLAYED_TURNS) {
        playedOrder = playedOrder.slice(-MAX_PLAYED_TURNS);
        playedTurnIDs.clear();
        for (const kept of playedOrder) playedTurnIDs.add(kept);
      }
      try { storage.setItem(PLAYED_TURNS_KEY, JSON.stringify(playedOrder)); } catch {}
      return true;
    }

    function shouldAcceptSpeechChunk(turnId) {
      const id = String(turnId || "").trim();
      if (!id) return false;
      if (speechStreamTurns.has(id)) return true;
      if (playedTurnIDs.has(id) || inFlightSpeechTurns.has(id)) return false;
      return true;
    }

    function markSpeechStreamTurn(turnId) {
      const id = String(turnId || "").trim();
      if (!id) return;
      speechStreamTurns.add(id);
      markTurnPlayed(id);
    }

    function canStartTurnAudio(turnId) {
      const id = String(turnId || "").trim();
      if (!id) return false;
      return !speechStreamTurns.has(id) && !playedTurnIDs.has(id) && !inFlightSpeechTurns.has(id);
    }

    function beginTurnAudio(turnId) {
      const id = String(turnId || "").trim();
      if (!id || !canStartTurnAudio(id)) return false;
      inFlightSpeechTurns.add(id);
      return true;
    }

    function finishTurnAudio(turnId, { played = false } = {}) {
      const id = String(turnId || "").trim();
      if (!id) return;
      inFlightSpeechTurns.delete(id);
      if (played) markTurnPlayed(id);
    }

    function canPlayNotificationTap(turnId, { hidden = false, isPlaying = false } = {}) {
      const id = String(turnId || "").trim();
      if (!id || hidden || isPlaying) return false;
      return !playedTurnIDs.has(id) && !speechStreamTurns.has(id) && !inFlightSpeechTurns.has(id);
    }

    function hasNotifiedTurn(turnId) {
      return Boolean(turnId) && notifiedTurns.has(String(turnId));
    }

    function markTurnNotified(turnId) {
      const id = String(turnId || "").trim();
      if (!id) return;
      notifiedTurns.add(id);
      if (notifiedTurns.size > MAX_PLAYED_TURNS) {
        const first = notifiedTurns.values().next().value;
        if (first) notifiedTurns.delete(first);
      }
    }

    return {
      isEnabled,
      setEnabled,
      hasExplicitPreference,
      hasPlayedTurn,
      markTurnPlayed,
      shouldAcceptSpeechChunk,
      markSpeechStreamTurn,
      canStartTurnAudio,
      beginTurnAudio,
      finishTurnAudio,
      canPlayNotificationTap,
      hasNotifiedTurn,
      markTurnNotified,
      shouldAutoDeliverRequest,
      shouldAutoDeliverNotice,
      spokenPreview,
    };
  }

  if (typeof module === "object" && module.exports) {
    module.exports = {
      PLAYED_TURNS_KEY,
      BACKGROUND_UPDATES_KEY,
      MAX_PLAYED_TURNS,
      isSilentPass,
      isDesktopHumanTurn,
      shouldAutoDeliverRequest,
      shouldAutoDeliverNotice,
      spokenPreview,
      createWalkawayController,
    };
  }

  if (typeof window === "undefined" || typeof document === "undefined") {
    return;
  }

  const preferM4a = (() => {
    try { return new Audio().canPlayType('audio/ogg; codecs="opus"') === ""; } catch { return false; }
  })();

  function urlBase64ToUint8Array(base64String) {
    const pad = "=".repeat((4 - (base64String.length % 4)) % 4);
    const b64 = (base64String + pad).replace(/-/g, "+").replace(/_/g, "/");
    const raw = atob(b64);
    const out = new Uint8Array(raw.length);
    for (let i = 0; i < raw.length; i += 1) out[i] = raw.charCodeAt(i);
    return out;
  }

  const controller = createWalkawayController((() => {
    try { return window.localStorage; } catch { return null; }
  })());

  let swRegistration = null;
  let pushSubscribed = false;
  let toggleBtn = null;
  let appHooks = {
    unlockAudio: () => {},
    playTurn: null,
    isPlaying: () => false,
    refreshSnapshot: null,
  };

  function registerAppHooks(hooks) {
    appHooks = { ...appHooks, ...(hooks || {}) };
  }

  function syncToggleVisibility() {
    if (!toggleBtn) return;
    const pairView = document.getElementById("pair");
    const pairingVisible = Boolean(pairView && !pairView.hidden);
    toggleBtn.hidden = pairingVisible;
  }

  function refreshToggleButton() {
    if (!toggleBtn) return;
    const on = controller.isEnabled();
    toggleBtn.dataset.subscribed = on ? "1" : "0";
    toggleBtn.setAttribute("aria-pressed", String(on));
    const pushSupported = "serviceWorker" in navigator && window.isSecureContext && "PushManager" in window && "Notification" in window;
    let label = "Background updates";
    if (on) {
      label = pushSubscribed ? "Background updates: On" : "Background updates: On";
    }
    toggleBtn.textContent = label;
    toggleBtn.title = on
      ? (pushSubscribed
        ? "Walk-away updates active: plays away-routed replies aloud and delivers Web Push when your Mac is locked or idle."
        : (pushSupported
          ? "Walk-away audio active while open. Tap again to turn off, or grant Notifications for lock-screen Web Push."
          : "Walk-away audio active while open. Add to Home Screen over HTTPS for lock-screen Web Push."))
      : "Receive walk-away replies aloud and Web Push notifications when your Mac is locked or idle.";
    syncToggleVisibility();
  }

  async function postLocalUpdate(turnId, body, { silent = false } = {}) {
    const trimmed = String(body || "").trim();
    if (!trimmed) return false;
    if (document.visibilityState === "visible") return false;
    if (turnId && controller.hasNotifiedTurn(turnId)) return false;
    if (!("Notification" in window) || Notification.permission !== "granted") return false;
    if (!swRegistration || typeof swRegistration.showNotification !== "function") return false;
    const url = turnId ? `/?turn=${encodeURIComponent(turnId)}&autoplay=1` : "/?autoplay=1";
    try {
      await swRegistration.showNotification("Rook", {
        body: trimmed.length > 240 ? `${trimmed.slice(0, 237)}…` : trimmed,
        icon: "/icon.svg",
        badge: "/icon.svg",
        tag: turnId ? `rook-${turnId}` : "rook-update",
        renotify: !silent,
        silent: Boolean(silent),
        data: { url, turn: turnId || null },
      });
      if (turnId) controller.markTurnNotified(turnId);
      return true;
    } catch {
      return false;
    }
  }

  // 1. VPN-agnostic offline / unreachable reconnect banner.
  let vpnBanner = null;
  let consecutiveFailures = 0;
  let retryInterval = null;

  function ensureVpnBanner() {
    if (vpnBanner) return vpnBanner;
    const el = document.createElement("div");
    el.className = "rook-pwa-banner hidden";
    el.setAttribute("role", "status");
    const msg = document.createElement("span");
    msg.textContent = "Can't reach Rook on your home network — enable your VPN (such as Teleport or Tailscale) to reconnect.";
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "rook-pwa-btn";
    btn.textContent = "Retry";
    btn.addEventListener("click", () => checkReachability(true));
    el.append(msg, btn);
    document.body.prepend(el);
    vpnBanner = el;
    return el;
  }

  function showVpnBanner(show) {
    ensureVpnBanner().classList.toggle("hidden", !show);
    if (show && !retryInterval) {
      retryInterval = setInterval(() => {
        if (document.visibilityState === "visible") checkReachability(false);
      }, 8000);
    } else if (!show && retryInterval) {
      clearInterval(retryInterval);
      retryInterval = null;
    }
  }

  async function checkReachability(manual = false) {
    if (navigator.onLine === false) {
      consecutiveFailures = 2;
      showVpnBanner(true);
      return false;
    }
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 6000);
    try {
      const res = await fetch("/manifest.webmanifest", { cache: "no-store", signal: ctrl.signal });
      if (res.ok) {
        const wasShowing = vpnBanner && !vpnBanner.classList.contains("hidden");
        consecutiveFailures = 0;
        showVpnBanner(false);
        if (manual || wasShowing) window.location.reload();
        return true;
      }
      consecutiveFailures += 1;
      if (manual || consecutiveFailures >= 2) showVpnBanner(true);
      return false;
    } catch {
      consecutiveFailures += 1;
      if (manual || consecutiveFailures >= 2) showVpnBanner(true);
      return false;
    } finally {
      clearTimeout(timer);
    }
  }

  window.addEventListener("offline", () => showVpnBanner(true));
  window.addEventListener("online", () => checkReachability(false));
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) checkReachability(false);
  });

  // 2. Service Worker + "Background updates" toggle (Web Push + live walk-away audio).
  async function subscribeWebPush(reg) {
    if (!reg || !("PushManager" in window) || !("Notification" in window)) return false;
    const perm = await Notification.requestPermission();
    if (perm !== "granted") return false;
    const keyRes = await fetch("/push/key", { credentials: "same-origin" });
    if (!keyRes.ok) return false;
    const { public_key } = await keyRes.json();
    if (!public_key) return false;
    let sub = await reg.pushManager.getSubscription();
    if (!sub) {
      sub = await reg.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: urlBase64ToUint8Array(public_key),
      });
    }
    await fetch("/push/subscribe", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(sub.toJSON()),
    });
    return true;
  }

  async function unsubscribeWebPush(reg) {
    if (!reg || !("PushManager" in window)) return;
    try {
      const existing = await reg.pushManager.getSubscription();
      if (!existing) return;
      await fetch("/push/unsubscribe", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ endpoint: existing.endpoint }),
      }).catch(() => {});
      await existing.unsubscribe();
    } catch { /* Best-effort cleanup. */ }
  }

  async function initWalkawayToggle() {
    if ("serviceWorker" in navigator && window.isSecureContext) {
      try {
        swRegistration = await navigator.serviceWorker.register("/sw.js", { scope: "/" });
      } catch {
        swRegistration = null;
      }
    }

    if (swRegistration && "PushManager" in window) {
      try {
        const sub = await swRegistration.pushManager.getSubscription();
        pushSubscribed = Boolean(sub);
        if (pushSubscribed && !controller.hasExplicitPreference()) {
          controller.setEnabled(true, { explicit: false });
        }
      } catch {
        pushSubscribed = false;
      }
    }

    const btn = document.createElement("button");
    btn.type = "button";
    btn.id = "rook-background-updates";
    btn.className = "rook-pwa-alerts-btn";
    btn.hidden = true;
    toggleBtn = btn;

    btn.addEventListener("click", async () => {
      const next = !controller.isEnabled();
      controller.setEnabled(next, { explicit: true });
      if (next) {
        try { appHooks.unlockAudio(); } catch {}
        if (swRegistration && "PushManager" in window && "Notification" in window) {
          try {
            pushSubscribed = await subscribeWebPush(swRegistration);
          } catch {
            pushSubscribed = false;
          }
        }
      } else {
        await unsubscribeWebPush(swRegistration);
        pushSubscribed = false;
      }
      refreshToggleButton();
    });

    document.body.appendChild(btn);
    refreshToggleButton();
  }

  // 3. Fallback Play Audio banner & notification tap handling (never replays already-played turns).
  function showPlayAudioBanner(turn, baseUrl) {
    let bar = document.getElementById("rook-turn-autoplay-banner");
    if (bar) bar.remove();
    bar = document.createElement("div");
    bar.id = "rook-turn-autoplay-banner";
    bar.className = "rook-pwa-banner";
    const label = document.createElement("span");
    label.textContent = "Rook update ready";
    const playBtn = document.createElement("button");
    playBtn.type = "button";
    playBtn.className = "rook-pwa-btn";
    playBtn.textContent = "Play Audio";
    playBtn.addEventListener("click", () => {
      playBtn.disabled = true;
      playBtn.textContent = "Loading…";
      try { appHooks.unlockAudio(); } catch {}
      const sep = baseUrl.includes("?") ? "&" : "?";
      const fresh = new Audio(`${baseUrl}${sep}t=${Date.now()}`);
      const done = () => { bar.remove(); };
      fresh.addEventListener("playing", () => {
        controller.markTurnPlayed(turn);
        done();
      }, { once: true });
      fresh.addEventListener("ended", done, { once: true });
      fresh.play().catch(() => {
        playBtn.disabled = false;
        playBtn.textContent = "Retry Audio";
      });
    });
    bar.append(label, playBtn);
    document.body.prepend(bar);
  }

  async function handleNotificationTap(turnArg) {
    if (document.visibilityState === "hidden") return;
    if (typeof appHooks.refreshSnapshot === "function") {
      try { await appHooks.refreshSnapshot(); } catch {}
    }
    let turn = turnArg ? String(turnArg).trim() : "";
    if (!turn) {
      try {
        const r = await fetch("/push/latest", { credentials: "same-origin" });
        if (r.ok) {
          const data = await r.json();
          if (data && data.turn) turn = String(data.turn).trim();
        }
      } catch {
        showVpnBanner(true);
        return;
      }
    }
    if (!controller.canPlayNotificationTap(turn, {
      hidden: document.visibilityState === "hidden",
      isPlaying: Boolean(appHooks.isPlaying && appHooks.isPlaying()),
    })) {
      return;
    }

    if (typeof appHooks.playTurn === "function") {
      await appHooks.playTurn(turn);
      return;
    }

    if (!controller.beginTurnAudio(turn)) return;
    const baseUrl = `/speech/turn/${encodeURIComponent(turn)}${preferM4a ? "?format=m4a" : ""}`;
    const probe = new Audio(baseUrl);
    let played = false;
    try {
      await probe.play();
      played = true;
    } catch {
      probe.pause();
      probe.removeAttribute("src");
      probe.load();
      showPlayAudioBanner(turn, baseUrl);
    } finally {
      controller.finishTurnAudio(turn, { played });
    }
  }

  async function handleColdAutoplay() {
    const params = new URLSearchParams(window.location.search);
    if (params.get("autoplay") !== "1") return;
    const turn = params.get("turn") || "";
    // Remove autoplay params immediately so a subsequent reload or reconnect never replays the turn.
    try {
      params.delete("autoplay");
      params.delete("turn");
      const qs = params.toString();
      const cleanUrl = `${window.location.pathname}${qs ? `?${qs}` : ""}${window.location.hash}`;
      window.history.replaceState(null, "", cleanUrl);
    } catch {}
    await handleNotificationTap(turn);
  }

  function initServiceWorkerMessages() {
    if (!("serviceWorker" in navigator)) return;
    navigator.serviceWorker.addEventListener("message", (event) => {
      const msg = event.data;
      if (msg && msg.type === "rook-notification-tap") {
        handleNotificationTap(msg.turn || "");
      }
    });
  }

  // 4. iOS Safari hint before pairing: add to Home Screen first so iOS cookie isolation does not require pairing twice.
  function maybeShowIosInstallHint() {
    const ua = navigator.userAgent || "";
    const isIos = /iPhone|iPad|iPod/i.test(ua);
    const standalone = Boolean(window.navigator.standalone) ||
      (window.matchMedia && window.matchMedia("(display-mode: standalone)").matches);
    if (!isIos || standalone) return;
    const pairView = document.querySelector("#pair, [data-view='pair'], .pair");
    if (!pairView || pairView.hidden) return;
    const tip = document.createElement("div");
    tip.className = "rook-pwa-banner";
    const msg = document.createElement("span");
    msg.textContent = "iPhone/iPad tip: tap Share → Add to Home Screen first, then open Rook from your Home Screen so you only pair once.";
    const close = document.createElement("button");
    close.type = "button";
    close.className = "rook-pwa-btn";
    close.textContent = "Got it";
    close.addEventListener("click", () => tip.remove());
    tip.append(msg, close);
    document.body.prepend(tip);
  }

  window.RookWalkaway = {
    ...controller,
    registerAppHooks,
    syncVisibility: syncToggleVisibility,
    postLocalUpdate,
    showPlayAudioBanner,
    handleNotificationTap,
  };

  function bootPwa() {
    initServiceWorkerMessages();
    initWalkawayToggle();
    handleColdAutoplay();
    maybeShowIosInstallHint();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bootPwa);
  } else {
    bootPwa();
  }
})();
