/* 音趣小馆 · 离线壳缓存（只缓存页面与图标，不碰歌曲、云端数据和联机请求） */
const VERSION = '2026-12-23-2340';
const CACHE = 'afei-shell-' + VERSION;
const INDEX = './index.html';
const CORE = [
  './manifest.json',
  './icon.png',
  './apple-touch-icon.png',
  './apple-touch-icon-167.png',
  './apple-touch-icon-152.png',
  './apple-touch-icon-120.png',
  './icons/icon-192.png',
  './icons/icon-512.png',
  './icons/icon-maskable-512.png',
  './icons/apple-touch-icon-180.png'
];

self.addEventListener('install', event => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE);
    /* 小文件先缓存，任何一个失败都不影响安装 */
    await Promise.all(CORE.map(async url => {
      try {
        const res = await fetch(new Request(url, { cache: 'reload' }));
        if (res && res.ok) await cache.put(url, res);
      } catch (e) {}
    }));
    /* 页面本体较大，单独缓存；失败也不阻塞安装 */
    try {
      const res = await fetch(new Request(INDEX, { cache: 'reload' }));
      if (res && res.ok) await cache.put(INDEX, res);
    } catch (e) {}
  })());
});

self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.map(k => {
      if (k.indexOf('afei-shell-') === 0 && k !== CACHE) return caches.delete(k);
      return null;
    }));
    await self.clients.claim();
  })());
});

self.addEventListener('message', event => {
  if (event.data && event.data.type === 'SKIP_WAITING') {
    self.skipWaiting();
  }
});

function offlinePage() {
  return new Response(
    '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">' +
    '<meta name="viewport" content="width=device-width,initial-scale=1">' +
    '<title>音趣小馆 · 暂时离线</title>' +
    '<style>body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;' +
    'background:#F2EAD8;color:#3B352A;font:15px/1.8 system-ui,"PingFang SC","Microsoft YaHei",sans-serif;text-align:center;padding:24px}' +
    '.box{max-width:300px}h1{font-size:17px;margin:0 0 8px}p{margin:0 0 18px;opacity:.78;font-size:13px}' +
    'button{height:40px;padding:0 22px;border:0;border-radius:12px;background:#D0A170;color:#2E2418;font-weight:700;font-size:13px;font-family:inherit}' +
    '</style></head><body><div class="box"><h1>现在没有网络</h1>' +
    '<p>音趣小馆的界面可以先打开，但点歌、留言和云端数据需要联网后再看。</p>' +
    '<button onclick="location.reload()">重新加载</button></div></body></html>',
    { status: 503, headers: { 'Content-Type': 'text/html; charset=utf-8' } }
  );
}

self.addEventListener('fetch', event => {
  const req = event.request;
  if (req.method !== 'GET') return;

  let url;
  try { url = new URL(req.url); } catch (e) { return; }
  /* 只处理本站自己的请求：云端接口、音频、外部资源一律不拦 */
  if (url.origin !== self.location.origin) return;
  if (req.headers.has('range') || req.destination === 'audio' || req.destination === 'video') return;
  if (/\.(mp3|m4a|aac|ogg|wav|flac|mp4|webm)$/i.test(url.pathname)) return;

  /* 独立游戏页：首次联网后缓存，之后秒开 */
  if (/\/(dhyj|dr-page)\.html$/i.test(url.pathname)) {
    event.respondWith((async () => {
      const cache = await caches.open(CACHE);
      const cached = await cache.match(req, { ignoreSearch: true });
      if (cached) return cached;
      try {
        const res = await fetch(req);
        if (res && res.ok) { try { await cache.put(req, res.clone()); } catch (e) {} }
        return res;
      } catch (e) {
        return new Response('<!DOCTYPE html><meta charset="utf-8"><body style="margin:0;display:flex;align-items:center;justify-content:center;min-height:100vh;font:13px system-ui;color:#666">现在没有网络，打开后即可离线玩</body>', { status: 503, headers: { 'Content-Type': 'text/html; charset=utf-8' } });
      }
    })());
    return;
  }

  /* 打开页面：先用缓存秒开（新版由 sw.js 版本更新 + 提示按钮触达），没缓存时才联网 */
  if (req.mode === 'navigate') {
    event.respondWith((async () => {
      const cache = await caches.open(CACHE);
      const cached = (await cache.match(INDEX)) || (await cache.match('./'));
      if (cached) return cached;
      try {
        const fresh = await fetch(req);
        if (fresh && fresh.ok) {
          try { await cache.put(INDEX, fresh.clone()); } catch (e) {}
        }
        return fresh;
      } catch (e) {
        return offlinePage();
      }
    })());
    return;
  }

  /* 静态资源：先用缓存，同时后台更新 */
  if (/\.(png|jpe?g|webp|svg|ico|json|css|js|woff2?)$/i.test(url.pathname)) {
    event.respondWith((async () => {
      const cache = await caches.open(CACHE);
      const cached = await cache.match(req, { ignoreSearch: true });
      const net = fetch(req).then(async res => {
        if (res && res.ok && res.type === 'basic') {
          try { await cache.put(req, res.clone()); } catch (e) {}
        }
        return res;
      }).catch(() => null);
      return cached || (await net) || new Response('', { status: 504 });
    })());
  }
});
