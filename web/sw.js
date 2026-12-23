// The installed app's service worker. It only shows a short page when the server can't be reached: nothing else is
// cached, so the app is always the one the server has now.
const CACHE = "jak-offline-1";
const OFFLINE = ["/offline.html", "/icon.svg"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(OFFLINE)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (e) => {
  const page = e.request.mode === "navigate";
  if (!page && new URL(e.request.url).pathname !== "/icon.svg") return;  // everything else goes to the server as usual
  e.respondWith(fetch(e.request).catch(() => caches.match(page ? "/offline.html" : "/icon.svg")));
});
