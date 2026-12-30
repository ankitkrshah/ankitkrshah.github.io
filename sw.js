const CACHE_NAME = "cma-ankit-hub-v25";
const SHARE_CACHE = "cma-ankit-shared-pdf";
const SHARE_FILES = "cma-ankit-shared-files";
const CORE_ASSETS = [
  "/",
  "/index.html",
  "/pdf-studio.html",
  "/image-studio.html",
  "/share.html",
  "/office-viewer.html",
  "/app-save.js?v=3",
  "/manifest.json",
  "/icon-192.png",
  "/icon-512.png"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(CORE_ASSETS))
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((k) => k !== CACHE_NAME && k !== SHARE_CACHE)
          .map((k) => caches.delete(k))
      )
    )
  );
  self.clients.claim();
});


const absolute = (path) => new URL(path, self.location.origin).href;

function looksLikeImage(file) {
  const t = (file && file.type) || "";
  if (t.indexOf("image/") === 0) return true;
  return /\.(jpe?g|png|webp|gif|bmp|avif|heic|heif)$/i.test((file && file.name) || "");
}
function looksLikePdf(file) {
  const t = (file && file.type) || "";
  if (t === "application/pdf") return true;
  return /\.pdf$/i.test((file && file.name) || "");
}

async function handleSharedFile(request) {
  let file = null;
  try {
    const formData = await request.formData();
    for (const entry of formData.entries()) {
      const v = entry[1];
      if (v && typeof v === "object" && typeof v.name === "string" && typeof v.size === "number") {
        file = v;
        break;
      }
    }
  } catch (err) {}

  if (!file) return Response.redirect(absolute("/share.html?empty=1"), 303);

  const isPdf = looksLikePdf(file);
  const isImage = looksLikeImage(file);
  const type = file.type || (isPdf ? "application/pdf" : "application/octet-stream");
  const headers = {
    "Content-Type": type,
    "X-File-Name": encodeURIComponent(file.name || (isPdf ? "Shared-Document.pdf" : "shared-image"))
  };

  try {
    const files = await caches.open(SHARE_FILES);
    await files.put("/shared-incoming", new Response(file, { headers: headers }));
    if (isPdf) {
      const pdfCache = await caches.open(SHARE_CACHE);
      await pdfCache.put("/shared-incoming.pdf", new Response(file, {
        headers: { "Content-Type": "application/pdf", "X-File-Name": headers["X-File-Name"] }
      }));
    }
  } catch (err) {
    return Response.redirect(absolute("/share.html?empty=1"), 303);
  }

  if (isPdf) return Response.redirect(absolute("/pdf-studio.html?shared=1"), 303);
  if (isImage) return Response.redirect(absolute("/image-studio.html?shared=1"), 303);
  return Response.redirect(absolute("/share.html?unsupported=1"), 303);
}

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);

  // 1. Android "Share -> CMA Ankit" POST: store the file, then route by type.
  //    share.html is the share_target action; the two studios stay as entry
  //    points for older installed manifests that still post straight to them.
  const isSharePost = event.request.method === "POST" &&
    (url.pathname.endsWith("/share.html") ||
     url.pathname.endsWith("/pdf-studio.html") ||
     url.pathname.endsWith("/image-studio.html"));

  if (isSharePost) {
    event.respondWith(handleSharedFile(event.request));
    return;
  }

  // 2. Standard GET requests: Network-first, fallback to cache
  if (event.request.method !== "GET") return;

  // Page loads skip the browser's HTTP cache (GitHub Pages sends max-age=600), so a
  // deployed change reaches the page - and the Android app - on the very next load
  // instead of up to ten minutes later. Assets keep their normal caching.
  const isPage = event.request.mode === "navigate" || event.request.destination === "document";

  event.respondWith(
    fetch(event.request, isPage ? { cache: "no-store" } : undefined)
      .then((response) => {
        const clone = response.clone();
        caches.open(CACHE_NAME).then((cache) => cache.put(event.request, clone));
        return response;
      })
      .catch(() => caches.match(event.request))
  );
});


/* ---------- IPO Pulse last-day alerts ----------
   The page keeps tracked IPOs in IndexedDB; Chrome's Periodic Background Sync
   lets this worker check them with no tab open. It is best effort: Chrome
   decides when, and whether, the check runs, so the page also offers a
   calendar file for the reminder that has to fire on its own. */
const ALERT_DB = "ipoPulseAlerts";

function alertDb() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(ALERT_DB, 1);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains("tracked")) db.createObjectStore("tracked", { keyPath: "name" });
      if (!db.objectStoreNames.contains("prefs")) db.createObjectStore("prefs", { keyPath: "k" });
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

function readStore(db, store) {
  return new Promise((resolve, reject) => {
    const rq = db.transaction(store, "readonly").objectStore(store).getAll();
    rq.onsuccess = () => resolve(rq.result || []);
    rq.onerror = () => reject(rq.error);
  });
}

function putTracked(db, item) {
  return new Promise((resolve, reject) => {
    const tx = db.transaction("tracked", "readwrite");
    tx.objectStore("tracked").put(item);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

const istToday = () => new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
const istHM = () => new Date().toLocaleTimeString("en-GB", { timeZone: "Asia/Kolkata", hour12: false, hour: "2-digit", minute: "2-digit" });

async function checkIpoAlerts() {
  let db;
  try { db = await alertDb(); } catch (e) { return; }
  const tracked = await readStore(db, "tracked").catch(() => []);
  if (!tracked.length) return;
  const prefsRows = await readStore(db, "prefs").catch(() => []);
  const prefs = prefsRows.find(p => p.k === "prefs") || { on: true, time: "09:30" };
  if (prefs.on === false) return;
  const today = istToday();
  if (istHM() < (prefs.time || "09:30")) return;

  // The feed owns the close date: an issue can be extended or pulled.
  let feed = null;
  try {
    const res = await fetch("/data/ipos.json", { cache: "no-store" });
    if (res.ok) feed = await res.json();
  } catch (e) {}
  const byName = new Map(((feed && feed.ipos) || []).map(x => [x.name, x]));

  const due = tracked.filter(t => {
    const live = byName.get(t.name);
    const close = (live && live.close_date) || t.close_date || "";
    return close === today && t.notified_on !== today;
  });
  if (!due.length) return;

  const names = due.map(t => t.name);
  const title = names.length === 1 ? "Last day to apply: " + names[0] : "Last day to apply: " + names.length + " IPOs";
  const body = names.join(", ") + (names.length === 1 ? " closes today." : " close today.") + " Apply before the UPI cut-off.";
  try {
    await self.registration.showNotification(title, {
      body: body,
      icon: "/icon-mark.png",
      badge: "/icon-mark.png",
      tag: "ipo-last-day",
      data: { url: "/ipo.html#alerts" }
    });
  } catch (e) { return; }

  for (const t of due) {
    try { await putTracked(db, Object.assign({}, t, { notified_on: today })); } catch (e) {}
  }
}

self.addEventListener("periodicsync", (event) => {
  if (event.tag === "ipo-last-day-check") event.waitUntil(checkIpoAlerts());
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || "/ipo.html";
  event.waitUntil((async () => {
    const tabs = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const tab of tabs) {
      if (tab.url.indexOf("/ipo.html") !== -1) {
        try { await tab.focus(); return; } catch (e) {}
      }
    }
    await self.clients.openWindow(url);
  })());
});
