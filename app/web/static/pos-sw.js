const CACHE='kaanix-pos-shell-v3';
const SHELL=['/offline-pos-shell','/static/dashboard.css','/static/offline-pos.js','/static/offline-shell.js','/static/manifest.json'];
self.addEventListener('install',event=>event.waitUntil(caches.open(CACHE).then(cache=>cache.addAll(SHELL)).then(()=>self.skipWaiting())));
self.addEventListener('activate',event=>event.waitUntil(caches.keys().then(keys=>Promise.all(keys.filter(key=>key!==CACHE).map(key=>caches.delete(key)))).then(()=>self.clients.claim())));
self.addEventListener('fetch',event=>{const url=new URL(event.request.url);if(event.request.mode==='navigate'&&url.pathname==='/pos')event.respondWith(fetch(event.request).catch(()=>caches.match('/offline-pos-shell')));else if(event.request.method==='GET'&&SHELL.includes(url.pathname))event.respondWith(fetch(event.request).then(response=>{const copy=response.clone();caches.open(CACHE).then(cache=>cache.put(url.pathname,copy));return response}).catch(()=>caches.match(url.pathname)));});
self.addEventListener('message',event=>{if(event.data&&event.data.type==='REFRESH_SHELL')event.waitUntil(caches.delete(CACHE).then(()=>caches.open(CACHE)).then(cache=>cache.addAll(SHELL)));});
