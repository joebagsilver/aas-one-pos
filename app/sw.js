/*
 * AAS ONE POS service worker — offline app shell for tablets.
 * Caches only this app's own files. Google Apps Script (/exec) traffic is
 * cross-origin and is never intercepted, so syncing behaves exactly as before.
 * Bump CACHE when you publish a new index.html.
 */
'use strict';

const CACHE = 'aas-one-pos-shell-v44-persistent-owner-session';
const SHELL = [
  './',
  './index.html',
  './aas-shell.js?v=31',
  './aas-install.js?v=1',
  './aas-reports.js?v=4',
  './aas-drawer.js?v=2',
  './aas-customers.js?v=2',
  './aas-fnb.js?v=2',
  './aas-testsales.js?v=2',
  './aas-bookings.js?v=1',
  './aas-signin.css',
  './aas-mobile.css?v=5',
  './img/signin-bg.jpg',
  './img/logo.png',
  './manifest.json',
  './icons/icon-192.png',
  './icons/icon-512.png',
  './icons/apple-touch-icon.png'
];

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL.map((u) => new Request(u, { cache: 'reload' })))).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k.startsWith('aas-one-pos-shell-') && k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

async function networkFirst(request) {
  const cache = await caches.open(CACHE);
  try {
    const fresh = await fetch(request, { cache: 'no-store' });
    if (fresh.ok) await cache.put('./index.html', fresh.clone());
    return fresh;
  } catch {
    return (await cache.match('./index.html')) || Response.error();
  }
}

async function staleWhileRevalidate(request) {
  const cache = await caches.open(CACHE);
  const cached = await cache.match(request);
  const update = fetch(request, { cache: 'no-cache' }).then((res) => {
    if (res.ok) void cache.put(request, res.clone());
    return res;
  }).catch(() => null);
  return cached || (await update) || Response.error();
}

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin || !url.pathname.startsWith(new URL("./",self.registration.scope).pathname)) return; // Apps Script, Drive: untouched
  if (req.mode === 'navigate') { event.respondWith(networkFirst(req)); return; }
  if (req.destination === 'script' || req.destination === 'style') {
    event.respondWith((async()=>{
      const cache = await caches.open(CACHE);
      try {const res = await fetch(req,{cache:'no-store'});if(res.ok)await cache.put(req,res.clone());return res;}
      catch {return (await cache.match(req))||Response.error();}
    })());return;
  }
  event.respondWith(staleWhileRevalidate(req));
});

