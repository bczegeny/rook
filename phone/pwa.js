// Rook PWA support: Service Worker, Web Push alerts, deep-link autoplay, and VPN-agnostic reconnect banner.
(() => {
  "use strict";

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

  // 2. Service Worker + Web Push subscription toggle (iOS PWA, Android PWA, Mac/desktop browsers).
  async function initPush() {
    if (!("serviceWorker" in navigator) || !window.isSecureContext) return;
    let reg;
    try {
      reg = await navigator.serviceWorker.register("/sw.js", { scope: "/" });
    } catch {
      return;
    }
    if (!("PushManager" in window) || !("Notification" in window)) return;

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "rook-pwa-alerts-btn";
    btn.hidden = true;

    async function refreshLabel() {
      try {
        const sub = await reg.pushManager.getSubscription();
        btn.hidden = false;
        btn.textContent = sub ? "Alerts On" : "Enable Alerts";
        btn.dataset.subscribed = sub ? "1" : "0";
      } catch {
        btn.hidden = true;
      }
    }

    btn.addEventListener("click", async () => {
      try {
        const existing = await reg.pushManager.getSubscription();
        if (existing) {
          await fetch("/push/unsubscribe", {
            method: "POST",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ endpoint: existing.endpoint }),
          }).catch(() => {});
          await existing.unsubscribe();
          await refreshLabel();
          return;
        }
        const perm = await Notification.requestPermission();
        if (perm !== "granted") return;
        const keyRes = await fetch("/push/key", { credentials: "same-origin" });
        if (!keyRes.ok) return;
        const { public_key } = await keyRes.json();
        if (!public_key) return;
        const sub = await reg.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: urlBase64ToUint8Array(public_key),
        });
        await fetch("/push/subscribe", {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(sub.toJSON()),
        });
        await refreshLabel();
      } catch {
        await refreshLabel();
      }
    });

    document.body.appendChild(btn);
    await refreshLabel();
  }

  // 3. Deep-link notification tap: /?turn=<id>&autoplay=1
  async function handleAutoplay() {
    const params = new URLSearchParams(window.location.search);
    if (params.get("autoplay") !== "1") return;
    let turn = params.get("turn");
    if (!turn) {
      try {
        const r = await fetch("/push/latest", { credentials: "same-origin" });
        if (r.ok) {
          const data = await r.json();
          if (data && data.turn) turn = data.turn;
        }
      } catch {
        showVpnBanner(true);
        return;
      }
    }
    if (!turn) return;
    const baseUrl = `/speech/turn/${encodeURIComponent(turn)}${preferM4a ? "?format=m4a" : ""}`;
    const probe = new Audio(baseUrl);
    try {
      await probe.play();
    } catch {
      // Discard the rejected autoplay element so iOS never gets wedged on an aborted media load.
      probe.pause();
      probe.removeAttribute("src");
      probe.load();
      const bar = document.createElement("div");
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
        const sep = baseUrl.includes("?") ? "&" : "?";
        const fresh = new Audio(`${baseUrl}${sep}t=${Date.now()}`);
        const done = () => { bar.remove(); };
        fresh.addEventListener("playing", done, { once: true });
        fresh.addEventListener("ended", done, { once: true });
        fresh.play().catch(() => {
          playBtn.disabled = false;
          playBtn.textContent = "Retry Audio";
        });
      });
      bar.append(label, playBtn);
      document.body.prepend(bar);
    }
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

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => { initPush(); handleAutoplay(); maybeShowIosInstallHint(); });
  } else {
    initPush();
    handleAutoplay();
    maybeShowIosInstallHint();
  }
})();
