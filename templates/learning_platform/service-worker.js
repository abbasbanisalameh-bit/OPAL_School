const CACHE_PREFIX = 'opal-learning-';
const CACHE_NAME = 'opal-learning-r162-single-stylesheet-local-assets';
const PUBLIC_SHELL = [
  '/learning/',
  '/static/css/opal_theme_system.css?v=opal-131.7-r162-single-stylesheet-local-assets',
  '/static/fonts/bootstrap-icons.woff2',
  '/static/learning_platform/js/platform.js',
  '/static/learning_platform/icons/opal-learning-icon.svg',
  '/static/learning_platform/icons/icon-192.png',
  '/static/learning_platform/icons/icon-512.png'
];

self.addEventListener('install', event => {
  event.waitUntil(
    caches.open(CACHE_NAME).then(cache => cache.addAll(PUBLIC_SHELL)).catch(() => undefined)
  );
  self.skipWaiting();
});

self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys().then(keys => Promise.all(
      keys.filter(key => key.startsWith(CACHE_PREFIX) && key !== CACHE_NAME).map(key => caches.delete(key))
    ))
  );
  self.clients.claim();
});

self.addEventListener('fetch', event => {
  if (event.request.method !== 'GET') return;
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin) return;

  const isLearningStatic = url.pathname.startsWith('/static/learning_platform/')
    || url.pathname.startsWith('/static/fonts/')
    || url.pathname.startsWith('/static/vendor/')
    || url.pathname === '/static/css/opal_theme_system.css';
  if (isLearningStatic) {
    event.respondWith(
      caches.match(event.request).then(cached => cached || fetch(event.request).then(response => {
        if (response.ok) {
          const copy = response.clone();
          caches.open(CACHE_NAME).then(cache => cache.put(event.request, copy));
        }
        return response;
      }))
    );
    return;
  }

  if (event.request.mode === 'navigate') {
    event.respondWith(
      fetch(event.request, {cache: 'no-store'}).catch(() => caches.match('/learning/'))
    );
  }
});
