/* Offline Home Control — Local App-Shell Service Worker (100% Offline) */

const CACHE_NAME = "offline-home-shell-v1.8.10";
const APP_SHELL = [
  "./",
  "./static/styles.css",
  "./static/app.js",
  "./static/favicon.svg",
  "./static/icons/icon-192.png",
  "./static/icons/icon-512.png",
  "./manifest.webmanifest",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE_NAME)
      .then((cache) =>
        Promise.all(
          APP_SHELL.map((url) =>
            fetch(new Request(url, { cache: "reload" }))
              .then((resp) => {
                if (resp && resp.ok) {
                  return cache.put(url, resp);
                }
                return undefined;
              })
              .catch(() => undefined)
          )
        )
      )
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key.startsWith("offline-home-shell-") && key !== CACHE_NAME)
            .map((key) => caches.delete(key))
        )
      )
      .then(() => self.clients.claim())
  );
});

function isBypassPath(pathname) {
  return (
    pathname.includes("/api/") ||
    pathname.endsWith("/api") ||
    pathname.endsWith("/ws") ||
    pathname.includes("/ws/")
  );
}

self.addEventListener("fetch", (event) => {
  const { request } = event;

  // Never intercept non-GET requests (POST/PUT/DELETE)
  if (request.method !== "GET") {
    return;
  }

  const url = new URL(request.url);

  // Only handle same-origin requests; always forward /api/* and /ws directly to local network
  if (url.origin !== self.location.origin || isBypassPath(url.pathname)) {
    return;
  }

  // Navigation requests (e.g. ./ or ./?family=1): Network-first so updates apply immediately, fallback to cache offline
  if (request.mode === "navigate") {
    event.respondWith(
      caches.open(CACHE_NAME).then(async (cache) => {
        try {
          const live = await fetch(request, { cache: "no-cache" });
          if (live && live.ok) {
            cache.put("./", live.clone());
            return live;
          }
        } catch (_err) {
          // Offline fallback below
        }
        const cached = await cache.match("./");
        return cached || new Response("Offline Home nicht erreichbar", { status: 503 });
      })
    );
    return;
  }

  // Static App-Shell assets: Network-first for CSS/JS (avoid version mismatch), Cache-first for icons
  const isCodeAsset =
    url.pathname.endsWith(".css") ||
    url.pathname.endsWith(".js") ||
    url.pathname.endsWith(".webmanifest");

  if (isCodeAsset) {
    event.respondWith(
      caches.open(CACHE_NAME).then(async (cache) => {
        try {
          const live = await fetch(request, { cache: "no-cache" });
          if (live && live.ok) {
            cache.put(request, live.clone());
            return live;
          }
        } catch (_err) {
          // Offline fallback below
        }
        const cached =
          (await cache.match(request)) ||
          (await cache.match(url.pathname));
        return cached || new Response("", { status: 504 });
      })
    );
    return;
  }

  // Icons & static media: Cache-first with background refresh
  event.respondWith(
    caches.open(CACHE_NAME).then(async (cache) => {
      const cached = await cache.match(request);
      const networkPromise = fetch(request)
        .then((response) => {
          if (response && response.ok) {
            cache.put(request, response.clone());
          }
          return response;
        })
        .catch(() => null);

      if (cached) {
        event.waitUntil(networkPromise);
        return cached;
      }
      const live = await networkPromise;
      return live || new Response("", { status: 504 });
    })
  );
});
