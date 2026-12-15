const CACHE_NAME = "cma-ankit-hub-v3";
const SHARE_CACHE = "cma-ankit-shared-pdf";
const CORE_ASSETS = [
  "/",
  "/index.html",
  "/pdf-viewer.html",
  "/pdf-studio.html",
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

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);

  // 1. Intercept Android "Share -> CMA Ankit" POST request for PDFs
  if (event.request.method === "POST" && url.pathname.endsWith("/pdf-viewer.html")) {
    event.respondWith(
      (async () => {
        try {
          const formData = await event.request.formData();
          const pdfFile = formData.get("pdf_file");
          if (pdfFile) {
            const shareCache = await caches.open(SHARE_CACHE);
            await shareCache.put(
              "/shared-incoming.pdf",
              new Response(pdfFile, {
                headers: {
                  "Content-Type": "application/pdf",
                  "X-File-Name": encodeURIComponent(pdfFile.name || "Shared-Document.pdf")
                }
              })
            );
          }
        } catch (err) {}
        return Response.redirect("/pdf-viewer.html?shared=1", 303);
      })()
    );
    return;
  }

  // 2. Standard GET requests: Network-first, fallback to cache
  if (event.request.method !== "GET") return;
  event.respondWith(
    fetch(event.request)
      .then((response) => {
        const clone = response.clone();
        caches.open(CACHE_NAME).then((cache) => cache.put(event.request, clone));
        return response;
      })
      .catch(() => caches.match(event.request))
  );
});
