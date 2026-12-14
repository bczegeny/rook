// Rook PWA Service Worker — Web Push notifications and tap-to-open autoplay.

self.addEventListener("install", () => {
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

async function fetchLatestUpdate() {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 1500);
  try {
    const res = await fetch("/push/latest", { credentials: "same-origin", signal: ctrl.signal });
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

self.addEventListener("push", (event) => {
  event.waitUntil((async () => {
    let title = "Rook";
    let body = "New update from Rook — tap to listen.";
    let turn = null;
    if (event.data) {
      try {
        const parsed = event.data.json();
        if (parsed.title) title = String(parsed.title);
        if (parsed.body) body = String(parsed.body);
        if (parsed.turn) turn = String(parsed.turn);
      } catch {
        const txt = event.data.text();
        if (txt) body = txt;
      }
    }
    if (!turn) {
      const latest = await fetchLatestUpdate();
      if (latest && latest.ok) {
        if (latest.turn) turn = String(latest.turn);
        if (latest.preview) body = String(latest.preview);
      }
    }
    const url = turn ? `/?turn=${encodeURIComponent(turn)}&autoplay=1` : "/?autoplay=1";
    await self.registration.showNotification(title, {
      body,
      icon: "/icon.svg",
      badge: "/icon.svg",
      tag: turn ? `rook-${turn}` : "rook-update",
      renotify: true,
      data: { url, turn },
    });
  })());
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const data = event.notification.data || {};
  const turn = data.turn ? String(data.turn) : null;
  const target = data.url || (turn ? `/?turn=${encodeURIComponent(turn)}&autoplay=1` : "/?autoplay=1");
  event.waitUntil((async () => {
    const all = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const client of all) {
      if ("focus" in client) {
        await client.focus();
        try {
          client.postMessage({ type: "rook-notification-tap", turn, url: target });
          return;
        } catch {
          if ("navigate" in client) {
            try { await client.navigate(target); } catch {}
          }
          return;
        }
      }
    }
    if (self.clients.openWindow) {
      await self.clients.openWindow(target);
    }
  })());
});
