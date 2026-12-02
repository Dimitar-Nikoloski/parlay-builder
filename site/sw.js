/* SWISH list service worker.
   - App shell (page, icons, manifest): served from cache instantly, refreshed in the background.
   - data.json (odds + stats): network first so prices are fresh; falls back to the last copy when offline.
   - Headshots, logos, fonts: cached after first view so scrolling doesn't re-download them. */
// Bump SHELL's version whenever index.html or sim.js change: installed apps then drop the old copy and reload once.
const SHELL = 'swish-shell-v6', DATA = 'swish-data-v1', MEDIA = 'swish-media-v1';
const SHELL_FILES = ['./', './index.html', './sim.js', './manifest.webmanifest', './icons/icon-192.png', './icons/icon-512.png', './icons/apple-touch-icon.png'];

self.addEventListener('install', e => {
  // cache: 'reload' skips the browser's HTTP cache, so the new shell is really the new version
  e.waitUntil(caches.open(SHELL).then(c => c.addAll(SHELL_FILES.map(u => new Request(u, { cache: 'reload' })))).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  const keep = [SHELL, DATA, MEDIA];
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => !keep.includes(k)).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});

function staleWhileRevalidate(req, cacheName, key) {
  return caches.open(cacheName).then(cache => cache.match(key || req, { ignoreSearch: !!key }).then(hit => {
    const net = fetch(req).then(res => { if (res && (res.ok || res.type === 'opaque')) cache.put(key || req, res.clone()); return res; }).catch(() => hit);
    return hit || net;
  }));
}
function networkFirst(req, cacheName, key, timeoutMs) {
  return caches.open(cacheName).then(cache => new Promise(resolve => {
    let done = false;
    const fallback = () => cache.match(key, { ignoreSearch: true }).then(hit => { if (!done && hit) { done = true; resolve(hit); } });
    const timer = setTimeout(fallback, timeoutMs);
    fetch(req, { cache: 'no-store' }).then(res => {
      clearTimeout(timer);
      if (res.ok) cache.put(key, res.clone());
      if (!done) { done = true; resolve(res); }
    }).catch(() => { clearTimeout(timer); cache.match(key, { ignoreSearch: true }).then(hit => { if (!done) { done = true; resolve(hit || Response.error()); } }); });
  }));
}
function cacheFirst(req, cacheName, max) {
  return caches.open(cacheName).then(cache => cache.match(req).then(hit => hit || fetch(req).then(res => {
    if (res && (res.ok || res.type === 'opaque')) {
      cache.put(req, res.clone());
      cache.keys().then(ks => { if (ks.length > max) cache.delete(ks[0]); });
    }
    return res;
  })));
}

self.addEventListener('fetch', e => {
  const req = e.request, url = new URL(req.url);
  if (req.method !== 'GET') return;
  if (url.origin === location.origin) {
    if (url.pathname.endsWith('/data.json')) { e.respondWith(networkFirst(req, DATA, new Request(new URL('data.json', self.registration.scope)), 5000)); return; }
    if (url.pathname.endsWith('/backtest.json')) { e.respondWith(networkFirst(req, DATA, new Request(new URL('backtest.json', self.registration.scope)), 5000)); return; }
    if (req.mode === 'navigate') { e.respondWith(staleWhileRevalidate(req, SHELL, new Request(new URL('./', self.registration.scope)))); return; }
    e.respondWith(staleWhileRevalidate(req, SHELL));
    return;
  }
  if (url.hostname.endsWith('espncdn.com')) { e.respondWith(cacheFirst(req, MEDIA, 600)); return; }
  if (url.hostname === 'fonts.googleapis.com' || url.hostname === 'fonts.gstatic.com') { e.respondWith(staleWhileRevalidate(req, MEDIA)); return; }
});
