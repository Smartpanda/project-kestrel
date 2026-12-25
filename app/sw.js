const CACHE = 'kestrel-shell-__UI_VERSION__';
const SHELL = [
  '/',
  '/token-lab-ui.css',
  '/token-lab-ui.js',
  '/manifest.webmanifest',
  '/icons/icon-192.png',
  '/icons/icon-512.png',
];
const NEVER = (p) =>
  p === '/stream' ||
  p.startsWith('/api/') ||
  ['/event', '/pin', '/chats', '/health', '/pair'].includes(p) ||
  p.startsWith('/toys');

self.addEventListener('install', (e) =>
  e.waitUntil(
    caches
      .open(CACHE)
      .then((c) => c.addAll(SHELL))
      .then(() => self.skipWaiting())
  )
);

self.addEventListener('activate', (e) =>
  e.waitUntil(
    caches
      .keys()
      .then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  )
);

self.addEventListener('fetch', (e) => {
  const u = new URL(e.request.url);
  if (u.origin !== location.origin || NEVER(u.pathname)) return;
  if (e.request.method !== 'GET' || e.request.headers.has('range')) return;
  e.respondWith(
    fetch(e.request)
      .then((r) => {
        if (r && r.status === 200) {
          const c = r.clone();
          caches.open(CACHE).then((x) => x.put(e.request, c));
        }
        return r;
      })
      .catch(() => caches.match(e.request, { ignoreSearch: true }))
  );
});
