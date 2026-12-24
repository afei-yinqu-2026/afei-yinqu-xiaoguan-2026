/* 音趣小馆 · 离线壳缓存（只缓存页面与图标，不碰歌曲、云端数据和联机请求） */
const VERSION = '2026-12-24-1814';
const CACHE = 'afei-shell-' + VERSION;
const INDEX = './index.html';
/* 首次安装只预热很小的一组资源；大图标与页面图片在用到时再缓存，避免首开抢带宽 */
const CORE = [
  './manifest.json',
  './icons/icon-192.png'
];

/* 新版即刻接管，绝不等网络下载：避免旧版卡住时新版本装不上 */
self.addEventListener('install', event => {
  event.waitUntil((async () => {
    try { await self.skipWaiting(); } catch (e) {}
    const cache = await caches.open(CACHE);
    await Promise.all(CORE.map(async url => {
      try {
        const res = await fetch(new Request(url, { cache: 'no-cache' }));
        if (res && res.ok) await cache.put(url, res);
      } catch (e) {}
    }));
  })());
});

function verOf(txt){
  const m = /<meta name="app-ver" content="([^"]+)"/.exec(txt || '');
  return m ? m[1] : '';
}
function validHtml(txt){
  return txt && txt.length > 50000 && /<\/html>/i.test(txt);
}
async function notifyNew(v){
  try {
    const cs = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    for (const c of cs) { try { c.postMessage({ type: 'SW_READY', v: v }); } catch (e) {} }
  } catch (e) {}
}

self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    try { await self.clients.claim(); } catch (e) {}
    const keys = await caches.keys();
    let seed = null;
    /* 升级时把上一版已验证过的页面迁过来，保证切版后仍然秒开，不用重新下载 */
    for (const k of keys) {
      if (k.indexOf('afei-shell-') === 0 && k !== CACHE) {
        try {
          const oc = await caches.open(k);
          if (!seed) seed = (await oc.match(INDEX)) || (await oc.match('./'));
        } catch (e) {}
        try { await caches.delete(k); } catch (e) {}
      }
    }
    if (seed) {
      try { const nc = await caches.open(CACHE); await nc.put(INDEX, seed.clone()); } catch (e) {}
    }
    await notifyNew(VERSION);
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

/* 后台静默拉取最新页面并自愈缓存；版本变化才通知页面切版，避免反复刷新 */
function refreshIndex(req, cache, cached){
  return (async () => {
    try {
      const fresh = await fetch(req);
      if (!fresh || !fresh.ok || fresh.type !== 'basic') return;
      const txt = await fresh.text();
      if (!validHtml(txt)) return;
      const oldTxt = cached ? await cached.clone().text() : '';
      const nv = verOf(txt), ov = verOf(oldTxt);
      await cache.put(INDEX, new Response(txt, { headers: fresh.headers }));
      if (nv && nv !== ov) await notifyNew(nv);
    } catch (e) {}
  })();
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

  /* 打开页面：已验证过的本地页面立刻交给浏览器渲染（系统启动页秒退），
     联网更新完全放到后台，检测到新版再自动通知页面切过去。 */
  if (req.mode === 'navigate') {
    event.respondWith((async () => {
      const cache = await caches.open(CACHE);
      let cached = (await cache.match(INDEX)) || (await cache.match('./'));
      if (cached) {
        try {
          const txt = await cached.clone().text();
          if (!validHtml(txt)) cached = null;
        } catch (e) { cached = null; }
      }
      if (cached) {
        event.waitUntil(refreshIndex(req, cache, cached));
        return cached;
      }
      /* 首次打开还没有缓存：联网取，取到就先渲染、再后台写缓存 */
      try {
        const fresh = await fetch(req);
        if (fresh && fresh.ok && fresh.type === 'basic') {
          const cp = fresh.clone();
          event.waitUntil((async () => {
            try {
              const txt = await cp.text();
              if (validHtml(txt)) await cache.put(INDEX, new Response(txt, { headers: fresh.headers }));
            } catch (e) {}
          })());
        }
        return fresh;
      } catch (e) {
        return offlinePage();
      }
    })());
    return;
  }

  /* 清单与桌面图标：网络优先，保证换图标后能尽快刷新，断网才回退缓存 */
  if (/(^|\/)manifest\.json$|\/icons\//i.test(url.pathname)) {
    event.respondWith((async () => {
      const cache = await caches.open(CACHE);
      try {
        const res = await fetch(req);
        if (res && res.ok && res.type === 'basic') {
          event.waitUntil(cache.put(req, res.clone()).catch(() => {}));
        }
        return res;
      } catch (e) {
        return (await cache.match(req, { ignoreSearch: true })) || new Response('', { status: 504 });
      }
    })());
    return;
  }

  /* 其余静态资源：先用缓存，同时后台更新 */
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
