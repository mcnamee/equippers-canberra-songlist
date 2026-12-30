/* Offline support for Sunday mornings with no signal.
   App files and charts: served from cache, refreshed in the background.
   The song index, the passphrase check and any request the app marks no-cache:
   network first (so new sets and a changed passphrase show up), cache if offline. */
const CACHE = "bass-charts-v7";
const SHELL = ["./", "index.html", "app.css", "app.js", "chords.js", "manifest.webmanifest", "icon.svg", "data/crypto.json"];

self.addEventListener("install", e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});

function timeout(ms) { return new Promise((_, rej) => setTimeout(() => rej(new Error("timeout")), ms)); }

self.addEventListener("fetch", e => {
  const req = e.request, url = new URL(req.url);
  if (req.method !== "GET" || url.origin !== location.origin) return;
  const key = url.pathname.endsWith("/") ? url.pathname + "index.html" : url.pathname;

  if (key.endsWith("/data/index.json") || key.endsWith("/data/crypto.json") || req.cache === "no-cache") {
    e.respondWith((async () => {
      const cache = await caches.open(CACHE);
      try {
        const res = await Promise.race([fetch(req, { cache: "no-cache" }), timeout(4000)]);
        if (res.ok) cache.put(key, res.clone());
        return res;
      } catch {
        return (await cache.match(key)) || Response.error();
      }
    })());
    return;
  }

  e.respondWith((async () => {
    const cache = await caches.open(CACHE);
    const hit = await cache.match(key);
    const net = fetch(req).then(res => { if (res.ok) cache.put(key, res.clone()); return res; }).catch(() => null);
    if (hit) { e.waitUntil(net); return hit; }
    return (await net) || Response.error();
  })());
});
