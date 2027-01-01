/* 【维护约定 · 改这个文件前先看】
   1) 从网络取回 HTML 后，绝不能 new Response(txt,{headers:res.headers}) 原样带出响应头：
      GitHub Pages 会带 content-encoding: gzip，明文配 gzip 头会被浏览器判成解码失败 → 白屏。
      一律用下方的 htmlRes() 重建响应头。
   2) event.waitUntil 必须在 fetch 事件同步阶段调用，不能等 await 之后再调，否则会抛异常导致导航失败。
   3) 导航采用「缓存秒开 + 后台静默查新 + 通知切版」：本机有完整页面时立刻返回，
      不让慢网络/境外线路抖动挡住打开；后台拉到新版本后通知页面自动切版（每版一次）。
      首次打开或强制刷新（__fresh / ?v= / __reset）走流式网络优先，只等响应头（12~18 秒），
      首字节即渲染，绝不整份等完；超时或断网立刻回退缓存。所有联网都要超时。
   4) 改完版本号：VERSION 与 index.html 的 <meta name="app-ver"> 必须改成同一个时间。
   5) 子页面（listen / dhyj / dr-page）与首页共用这只离线壳：动任何一个页面，
      都必须同时升 VERSION 与各页 app-ver；版本号变了旧缓存才会整体换新。
   6) 现状（2026-12-29 起）：index.html 就是完整正文（不再是几 KB 启动壳，没有 APP_SHA /
      afei-kernel，也不再经 jsDelivr 二次拉取）。app.html 与 plain.html 是同期同步的完整副本。
      发版只需上传改动文件，并把版本号统一成同一个时间：index.html / app.html / plain.html 的
      <meta name="app-ver"> 与 BUILD_UPD、各子页 app-ver、封面印章 data-ver-date / data-ver-time、
      以及本文件的 VERSION。每版务必全部同步，否则离线壳会误判新旧、来回切版。
   7) 【永久保留 · 个播开播统计】无论以后怎样改版，都不得删除或停用：
      tools/dy_monitor.py、tools/release.py、live_auto.csv、
      .github/workflows/live-monitor.yml、.github/workflows/protect.yml，
      以及三主页面里的 live-chron-css 样式块与 liveEnabled / LIVE_AUTO_FEED /
      liveSyncFeed / liveSoloCardHTML / liveApplyGates 等台账模块。
      开播监测为 GitHub Actions（免费主跑）+ 本地任务（热备自动接管）双活，
      北京时间 2027-01-01 起每场起止精确到秒、≤10 分钟短播不计入、下播复核后写入。
      主台账 live_auto.csv 在 monitor-state 分支另有镜像与当日快照，永不丢失。
      任何改版必须执行 `python3.11 tools/release.py check`；每次发版统一执行
      `python3.11 tools/release.py bump "YYYY-MM-DD HH:MM"` 升版本。
      该台账仅限管理密码登录后在「个播」栏可见，粉丝页面不得有任何显示或提示。
*/
/* 音趣小馆 · 离线壳缓存 v3
   设计目标：任何一次更新都只会在「后台」发生，用户打开永远是稳的：
   - 打开即取最新版：导航网络优先、超时 3.5 秒回退缓存，不再靠后台刷新「下次才生效」；
   - 页面响应一律自己重建（剥掉 content-encoding / content-length 等原始响应头），
     绝不把 GitHub Pages 的 gzip 头带进已解码文本，避免 ERR_CONTENT_DECODING_FAILED 白屏；
   - 所有网络请求都有超时，网络慢/断都立刻回退到可用缓存或离线页，绝不让浏览器空白等待；
   - waitUntil 都在事件同步阶段登记，不会出现 InvalidStateError 导致响应失败；
   - 新版本激活时先把旧缓存里的可用页面迁移过来，清掉旧缓存，再后台补拉最新首页；
   - 旧版留下的坏缓存（头是 gzip 实际是明文、半截 HTML）读取时自动识别并丢弃重取。
   只缓存页面与图标，不碰歌曲、云端数据和联机请求。 */
const VERSION = '2027-01-01 21:38';
const CACHE = 'afei-shell-' + VERSION.replace(/[ :]/g, '-');
const SCOPE = self.registration.scope;
const INDEX_URL = new URL('./index.html', SCOPE).href;
const ROOT_URL = SCOPE;
const INDEX_PATH = new URL(INDEX_URL).pathname;
const ROOT_PATH = new URL(ROOT_URL).pathname;
const SUB_RE = /\/(dhyj|dr-page|listen)\.html$/i;
const SUB_REFRESH_GAP = 10 * 60 * 1000; /* 子页后台查新最短间隔：10 分钟，避免每次打开都重下 2MB */
const HTML_HEADERS = {
  'Content-Type': 'text/html; charset=utf-8',
  'Cache-Control': 'no-cache, no-store, must-revalidate'
};
/* 首次安装只预热很小的一组资源；大图标与页面图片在用到时再缓存，避免首开抢带宽 */
const CORE = ['./manifest.json', './icons/icon-192.png'];

function htmlRes(text, status) {
  return new Response(text, { status: status || 200, headers: HTML_HEADERS });
}

/* 首页有效判定：完整、够长、带版本号与主容器，挡掉半截响应 / 错误页 / 空响应 */
function isGoodHtml(txt) {
  if (!txt || txt.length < 50000) return false;
  if (!/<\/html>/i.test(txt)) return false;
  if (!/<meta name="app-ver" content="[^"]+"/.test(txt)) return false;
  if (!/id="view"/.test(txt)) return false;
  return true;
}
/* 兼容旧版「轻壳」入口（几 KB 的 index.html，带 name="afei-kernel"）。
   现在 index.html 已是完整正文，保留这段判断只为避免旧缓存里的轻壳被误判成坏缓存。 */
function isGoodShell(txt) {
  if (!txt || txt.length < 600 || txt.length > 120000) return false;
  if (!/<\/html>/i.test(txt)) return false;
  if (!/name="afei-kernel"/.test(txt)) return false;
  if (!/<meta name="app-ver" content="[^"]+"/.test(txt)) return false;
  return true;
}
function isGoodPage(txt) { return isGoodHtml(txt) || isGoodShell(txt); }
function isGoodSubHtml(txt) {
  if (!txt || txt.length < 3000) return false;
  if (!/<\/html>/i.test(txt)) return false;
  if (!/<body[\s>]/i.test(txt)) return false;
  return true;
}
function verOf(txt) {
  const m = /<meta name="app-ver" content="([^"]+)"/.exec(txt || '');
  return m ? m[1].trim() : '';
}
/* 子页缓存响应：干净响应头 + 记录写入时间与页面版本，供节流与更新提示使用 */
function subRes(txt) {
  return new Response(txt, {
    status: 200,
    headers: {
      'Content-Type': 'text/html; charset=utf-8',
      'Cache-Control': 'no-cache, no-store, must-revalidate',
      'X-Afei-At': String(Date.now()),
      'X-Afei-Ver': verOf(txt) || ''
    }
  });
}
async function notifySubUpdate(pathname, v) {
  try {
    const cs = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    for (const c of cs) {
      try {
        if (c.url && new URL(c.url).pathname === pathname) c.postMessage({ type: 'SW_SUB_UPDATE', v: v || '', url: pathname });
      } catch (e) {}
    }
  } catch (e) {}
}
function verNewer(a, b) {
  if (!b) return true;
  if (!a) return false;
  return String(a) >= String(b);
}

/* 带超时的联网读取：超时返回 null，绝不挂死 */
function fetchText(url, timeoutMs) {
  return new Promise(resolve => {
    let done = false, ctrl = null, timer = 0;
    const finish = v => { if (done) return; done = true; clearTimeout(timer); resolve(v); };
    try {
      if (typeof AbortController === 'function') ctrl = new AbortController();
      timer = setTimeout(() => { try { if (ctrl) ctrl.abort(); } catch (e) {} finish(null); }, timeoutMs || 8000);
      const opt = { cache: 'no-store', credentials: 'same-origin' };
      if (ctrl) opt.signal = ctrl.signal;
      fetch(new Request(url, opt)).then(res => {
        if (!res || !res.ok || res.type !== 'basic') { finish(null); return; }
        return res.text().then(txt => finish(txt));
      }).catch(() => finish(null));
    } catch (e) { finish(null); }
  });
}

/* 流式联网读取：只等「响应头」到达，拿到就立刻把解码后的 body 交给浏览器边下边渲染，
   不再等整份 1.2MB HTML 下载完才决定成败；超时只作用于建连/首字节阶段。
   响应头一律由 htmlRes() 重建，绝不把 GitHub Pages 的 gzip 头带出去。 */
function fetchStream(url, timeoutMs) {
  return new Promise(resolve => {
    let done = false, ctrl = null, timer = 0;
    const finish = v => { if (done) return; done = true; clearTimeout(timer); resolve(v); };
    try {
      if (typeof AbortController === 'function') ctrl = new AbortController();
      timer = setTimeout(() => { try { if (ctrl) ctrl.abort(); } catch (e) {} finish(null); }, timeoutMs || 12000);
      const opt = { cache: 'no-store', credentials: 'same-origin' };
      if (ctrl) opt.signal = ctrl.signal;
      fetch(new Request(url, opt)).then(res => {
        if (!res || !res.ok || res.type !== 'basic') { finish(null); return; }
        finish(res);
      }).catch(() => finish(null));
    } catch (e) { finish(null); }
  });
}

async function notifyNew(v) {
  try {
    const cs = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    for (const c of cs) { try { c.postMessage({ type: 'SW_READY', v: v }); } catch (e) {} }
  } catch (e) {}
}

/* 读缓存首页：识别并清掉坏缓存，返回纯文本避免把旧头带出去 */
async function readDoc(cache) {
  const keys = [INDEX_URL, ROOT_URL];
  for (const k of keys) {
    try {
      const r = await cache.match(k);
      if (!r) continue;
      let txt = '';
      try { txt = await r.text(); } catch (e) { txt = ''; }
      if (isGoodPage(txt)) return txt;
      try { await cache.delete(k); } catch (e) {}
    } catch (e) {}
  }
  return null;
}
/* 写缓存首页：统一存到规范地址，响应头干净（无 gzip/content-length） */
async function writeDoc(cache, txt) {
  try { await cache.delete(INDEX_URL); } catch (e) {}
  try { await cache.delete(ROOT_URL); } catch (e) {}
  await cache.put(INDEX_URL, htmlRes(txt));
}
/* 从任意旧壳缓存里捞一份可用首页（新 SW 激活时先迁移，避免更新瞬间断网打不开） */
async function readDocFromAnyCache() {
  try {
    const keys = await caches.keys();
    for (const k of keys) {
      if (k === CACHE) continue;
      if (k.indexOf('afei') !== 0) continue;
      try {
        const c = await caches.open(k);
        const t = await readDoc(c);
        if (t) return t;
      } catch (e) {}
    }
  } catch (e) {}
  return null;
}

self.addEventListener('install', event => {
  event.waitUntil((async () => {
    try { await self.skipWaiting(); } catch (e) {}
    try {
      const cache = await caches.open(CACHE);
      await Promise.all(CORE.map(async url => {
        /* 安装预热必须带超时，绝不能让一个慢请求把 SW 安装/激活挂死 */
        const r = await fetchWithTimeout(new Request(url, { cache: 'no-cache' }), 5000);
        if (r && r.ok && r.type === 'basic') await cache.put(url, r.clone());
      }));
    } catch (e) {}
  })());
});

/* 清理：同路径只留最新一份；错把 HTML 当图片存的坏缓存丢弃；不删当前缓存里的首页 */
async function cleanCache() {
  try {
    const cache = await caches.open(CACHE);
    const keys = await cache.keys();
    const keep = new Set();
    for (let i = keys.length - 1; i >= 0; i--) {
      const req = keys[i];
      let u; try { u = new URL(req.url); } catch (e) { continue; }
      if (u.origin !== self.location.origin) { try { await cache.delete(req); } catch (e) {} continue; }
      const path = u.pathname;
      if (path === new URL(INDEX_URL).pathname) continue;
      if (keep.has(path)) { try { await cache.delete(req); } catch (e) {} continue; }
      let bad = false;
      try {
        const res = await cache.match(req);
        if (!res || !res.ok) bad = true;
        else if (/\.(png|jpe?g|webp|gif|svg|ico)$/i.test(path)) {
          const ct = String(res.headers.get('content-type') || '').toLowerCase();
          if (ct.indexOf('image/') !== 0) bad = true;
        }
      } catch (e) { bad = true; }
      if (bad) { try { await cache.delete(req); } catch (e) {} continue; }
      keep.add(path);
    }
  } catch (e) {}
}

/* 把旧壳缓存里可用的子页搬到新缓存：升级瞬间即便断网，听歌页 / 游戏页也还能打开 */
async function migrateSubs(target) {
  try {
    const keys = await caches.keys();
    for (const k of keys) {
      if (k === CACHE || k.indexOf('afei') !== 0) continue;
      let old; try { old = await caches.open(k); } catch (e) { continue; }
      let reqs; try { reqs = await old.keys(); } catch (e) { continue; }
      for (const req of reqs) {
        let u; try { u = new URL(req.url); } catch (e) { continue; }
        if (u.origin !== self.location.origin || !SUB_RE.test(u.pathname)) continue;
        const key = u.origin + u.pathname;
        try {
          if (await target.match(key)) continue;
          const r = await old.match(req);
          if (!r) continue;
          let txt = '';
          try { txt = await r.text(); } catch (e) { txt = ''; }
          if (isGoodSubHtml(txt)) await target.put(key, subRes(txt));
        } catch (e) {}
      }
    }
  } catch (e) {}
}

self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    try { await self.clients.claim(); } catch (e) {}
    let migrated = null;
    try { migrated = await readDocFromAnyCache(); } catch (e) {}
    /* 先迁移：把旧壳里可用的首页/子页搬进新缓存，升级瞬间断网也能打开 */
    try {
      if (migrated) {
        const cache = await caches.open(CACHE);
        const have = await readDoc(cache);
        if (!have) await writeDoc(cache, migrated);
      }
    } catch (e) {}
    try { const c = await caches.open(CACHE); await migrateSubs(c); } catch (e) {}
    /* 迁移完成后再清旧壳缓存 */
    try {
      const keys = await caches.keys();
      for (const k of keys) {
        if (k !== CACHE) {
          try { await caches.delete(k); } catch (e) {}
        }
      }
    } catch (e) {}
    await cleanCache();
    /* 最后再后台补拉最新首页（不阻塞激活；拿到更新版本才覆盖，并通知页面切版） */
    try {
      const cache = await caches.open(CACHE);
      const cur = await readDoc(cache);
      const freshTxt = await fetchText(INDEX_URL + '?__fresh=' + Date.now(), 12000);
      /* 线上 CDN 偶发旧缓存时，不让更旧的覆盖本地更新的 */
      if (isGoodPage(freshTxt) && (!cur || verNewer(verOf(freshTxt), verOf(cur)))) {
        await writeDoc(cache, freshTxt);
      }
    } catch (e) {}
    /* 通知页面时带上「实际页面版本」，避免 SW 版本号与页面不一致来回切版 */
    let finalTxt = null;
    try { const c = await caches.open(CACHE); finalTxt = await readDoc(c); } catch (e) {}
    const fv = verOf(finalTxt || ''), mv = verOf(migrated || '');
    let notifyVer = (fv && mv) ? (verNewer(fv, mv) ? fv : mv) : (fv || mv || VERSION);
    await notifyNew(notifyVer);
  })());
});

self.addEventListener('message', event => {
  const d = event.data || {};
  if (d.type === 'SKIP_WAITING') {
    try { self.skipWaiting(); } catch (e) {}
    return;
  }
  if (d.type !== 'HELLO') return;
  /* 页面主动问版本：优先回它自己那份缓存里登记的版本（子页后台换新后旧页面也能收到提示），
     缓存里没有版本时回 SW 版本号 */
  const job = (async () => {
    let v = VERSION;
    try {
      const su = event.source && event.source.url;
      if (su) {
        const u = new URL(su);
        if (SUB_RE.test(u.pathname)) {
          const c = await caches.open(CACHE);
          const hit = await c.match(u.origin + u.pathname);
          const cv = hit && hit.headers.get('X-Afei-Ver');
          if (cv) v = cv;
        }
      }
    } catch (e) {}
    try { if (event.source && event.source.postMessage) event.source.postMessage({ type: 'SW_READY', v: v }); } catch (e) {}
  })();
  try { event.waitUntil(job.catch(() => {})); } catch (e) {}
});

function offlinePage(hint) {
  const tip = hint || '网络有点慢或暂时连不上，连上后会自动带您进去；也可以点下面按钮重试。';
  return new Response(
    '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">' +
    '<meta name="viewport" content="width=device-width,initial-scale=1">' +
    '<title>音趣小馆 · 正在连接</title>' +
    '<style>html,body{background:#F5EAD5}body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;' +
    'color:#3B352A;font:15px/1.8 system-ui,"PingFang SC","Microsoft YaHei",sans-serif;text-align:center;padding:24px}' +
    '.box{max-width:330px}h1{font-size:17px;margin:0 0 8px}p{margin:0 0 18px;opacity:.78;font-size:13px}' +
    '.btns{display:flex;gap:10px;justify-content:center;flex-wrap:wrap}' +
    'button{height:40px;padding:0 20px;border:0;border-radius:12px;background:#D0A170;color:#2E2418;font-weight:700;font-size:13px;font-family:inherit}' +
    'button.sec{background:rgba(59,53,42,.10);color:#5A5041;font-weight:600}' +
    '</style></head><body><div class="box"><h1>正在连接音趣小馆</h1>' +
    '<p>' + tip + '</p>' +
    '<div class="btns"><button onclick="location.replace(nav(location.pathname+\'?__fresh=\'+Date.now()))">重新加载</button>' +
    '<button class="sec" id="btnFix">清理旧缓存</button></div></div>' +
    '<script>(function(){var K="afei_offline_retry_t:"+location.pathname;' +
    'function nav(u){try{var m=/[?&]sharecode=[^&]+/.exec(String(location.search||""));var sc=m?m[0].replace(/^[?&]/,""):"";if(sc)sessionStorage.setItem("afei_sc_v1",sc);else sc=sessionStorage.getItem("afei_sc_v1")||"";u=String(u||"");if(sc&&u.indexOf("sharecode=")<0){var h=u.indexOf("#"),b=h<0?u:u.slice(0,h),hash=h<0?"":u.slice(h);u=b+(b.indexOf("?")<0?"?":"&")+sc+hash;}}catch(e){}return u;}' +
    'function go(){try{sessionStorage.setItem(K,String(Date.now()))}catch(e){}location.replace(nav(location.pathname+"?__fresh="+Date.now()))}' +
    'window.addEventListener("online",go);' +
    'var last=0;try{last=Number(sessionStorage.getItem(K)||0)}catch(e){}' +
    'if(!last||Date.now()-last>30000)setTimeout(go,15000);' +
    'var f=document.getElementById("btnFix");if(f)f.onclick=function(){' +
    'try{if("caches" in window)caches.keys().then(function(ks){ks.forEach(function(k){try{caches.delete(k)}catch(e){}})})}catch(e){}' +
    'try{if("serviceWorker" in navigator)navigator.serviceWorker.getRegistrations().then(function(rs){rs.forEach(function(r){try{r.unregister()}catch(e){}})})}catch(e){}' +
    'setTimeout(go,500);};})();</script>' +
    '</body></html>',
    { status: 200, headers: HTML_HEADERS }
  );
}

/* 后台静默刷新首页：成功后按版本变化通知页面切版；失败保持现状 */
async function refreshIndex(cache, oldTxt) {
  try {
    const txt = await fetchText(INDEX_URL + '?__fresh=' + Date.now(), 20000);
    if (!isGoodPage(txt)) return;
    if (oldTxt && txt === oldTxt) return;
    const nv = verOf(txt), ov = verOf(oldTxt);
    /* 线上 CDN 偶发旧缓存时，不拿更旧的覆盖本地更新的 */
    if (ov && nv && !verNewer(nv, ov)) return;
    await writeDoc(cache, txt);
    if (nv && nv !== ov) await notifyNew(nv);
  } catch (e) {}
}

/* 旧 GitHub Pages 入口：不下载 1.2MB 页面，直接瞬时跳到国内固定入口，链接里的路由一并保留 */
const CN_HOME='https://aa89a1e971f058168.app.workbuddy.host/?sharecode=6EP5QF5EOM';
function redirectCN(hash){
  const u=CN_HOME+((hash&&hash!=='#')?hash:'');
  return new Response(
    '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">' +
    '<meta http-equiv="refresh" content="0;url='+u+'"><title>前往音趣小馆</title></head>' +
    '<body style="background:#F7F2EE;color:#3C3038;font:15px/1.8 system-ui,sans-serif;margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;text-align:center">' +
    '<div>正在前往音趣小馆国内入口…<br><a href="'+u+'" style="color:#8D6B77">点这里进入</a></div>' +
    '<script>location.replace('+JSON.stringify(u)+')</script></body></html>',
    { status: 200, headers: HTML_HEADERS }
  );
}

/* 打开首页（含 PWA 启动）：
   - 本机已有完整页面：立刻秒开，绝不让慢网络/境外线路抖动挡住打开；后台静默拉新版，
     发现新版本就写缓存并通知页面按版本自动切版（每版只切一次）。
   - 首次打开或显式刷新（__fresh / ?v= / __reset）：流式网络优先，只等响应头（12~18 秒），
     首字节到达便交给浏览器边下边渲染，不再「整份下完或超时才算成功」；失败仍回退本机缓存。
   - 只有本机确实无可用页面且联网失败时，才显示带重试和清壳按钮的连接页。 */
function handleNavigate(event, url) {
  if(url.hostname==='afei-yinqu-2026.github.io' && !url.searchParams.has('nojump')){
    event.respondWith(Promise.resolve(redirectCN()));
    return;
  }
  const forced = url.searchParams.has('__fresh') || url.searchParams.has('v') || url.searchParams.has('__reset');
  const work = (async () => {
    let cache;
    try { cache = await caches.open(CACHE); } catch (e) { return { res: offlinePage(), bg: null }; }
    let cachedTxt = await readDoc(cache);
    /* 版本切换瞬间新缓存可能还没写完：立刻从任意旧壳捞一份秒开并写回当前缓存，
       绝不让桌面图标 PWA 冷启动落到 12~18 秒纯网络等待（系统启动画面会一直不退） */
    if (!cachedTxt) {
      cachedTxt = await readDocFromAnyCache();
      if (cachedTxt) { try { await writeDoc(cache, cachedTxt); } catch (e) {} }
    }
    if (cachedTxt && !forced) {
      return { res: htmlRes(cachedTxt), bg: refreshIndex(cache, cachedTxt) };
    }
    const res = await fetchStream(INDEX_URL + '?__fresh=' + Date.now(), forced ? 18000 : 12000);
    if (res) {
      const bg = (async () => {
        try {
          const txt = await res.clone().text();
          if (isGoodPage(txt) && (!cachedTxt || verNewer(verOf(txt), verOf(cachedTxt)))) {
            await writeDoc(cache, txt);
          }
        } catch (e) {}
      })();
      return { res: new Response(res.body, { status: 200, headers: HTML_HEADERS }), bg: bg };
    }
    if (cachedTxt) return { res: htmlRes(cachedTxt), bg: null };
    return { res: offlinePage(), bg: null };
  })().catch(() => ({ res: offlinePage(), bg: null }));

  event.respondWith(work.then(x => x.res));
  event.waitUntil(work.then(x => x.bg).catch(() => {}));
}

/* 子页面（游戏 / 排挡 / 听歌页）：同样「缓存秒开 + 后台查新」，坏缓存自动重取；
   带 __fresh 时流式网络优先；拿不到任何可用内容才回退带自动重试的离线页，绝不白屏 */
function handleSubPage(event, url) {
  if(url.hostname==='afei-yinqu-2026.github.io' && !url.searchParams.has('nojump')){
    event.respondWith(Promise.resolve(redirectCN()));
    return;
  }
  const key = url.origin + url.pathname;
  const forced = url.searchParams.has('__fresh') || url.searchParams.has('v');
  const work = (async () => {
    const cache = await caches.open(CACHE);
    async function readCached() {
      const hit = await cache.match(key).catch(() => null);
      if (!hit) return null;
      let txt = '';
      /* 注意：读文本必须用 clone，原响应要原样返回给页面；body 被读完再返回会导致导航 ERR_FAILED */
      try { txt = await hit.clone().text(); } catch (e) { txt = ''; }
      if (!isGoodSubHtml(txt)) { try { await cache.delete(key); } catch (e) {} return null; }
      return { txt: txt, res: hit };
    }
    async function pullFresh(timeout) {
      const txt = await fetchText(key + '?__fresh=' + Date.now(), timeout || 18000);
      if (!isGoodSubHtml(txt)) return null;
      try { await cache.put(key, subRes(txt)); } catch (e) {}
      return txt;
    }
    const old = await readCached();
    if (old && !forced) {
      return { res: old.res, bg: pullFresh(18000) };
    }
    const res = await fetchStream(key + '?__fresh=' + Date.now(), forced ? 18000 : 12000);
    if (res) {
      const bg = (async () => {
        try {
          const txt = await res.clone().text();
          if (isGoodSubHtml(txt)) await cache.put(key, subRes(txt));
        } catch (e) {}
      })();
      return { res: new Response(res.body, { status: 200, headers: HTML_HEADERS }), bg: bg };
    }
    if (old) return { res: old.res, bg: null };
    return { res: offlinePage('这个页面还没存到本机，网络恢复后会自动打开。'), bg: null };
  })().catch(() => ({ res: offlinePage(), bg: null }));
  event.respondWith(work.then(x => x.res));
  event.waitUntil(work.then(x => x.bg).catch(() => {}));
}

/* 清单 / 图标：网络优先（换图标能尽快生效），失败回退缓存 */
function fetchWithTimeout(url, timeoutMs) {
  return new Promise(resolve => {
    let done = false, ctrl = null, timer = 0;
    const finish = v => { if (done) return; done = true; clearTimeout(timer); resolve(v); };
    try {
      if (typeof AbortController === 'function') ctrl = new AbortController();
      timer = setTimeout(() => { try { if (ctrl) ctrl.abort(); } catch (e) {} finish(null); }, timeoutMs || 6000);
      const opt = { cache: 'no-cache' };
      if (ctrl) opt.signal = ctrl.signal;
      fetch(new Request(url, opt)).then(res => finish(res)).catch(() => finish(null));
    } catch (e) { finish(null); }
  });
}
function handleIcon(event, req, url) {
  const work = (async () => {
    const cache = await caches.open(CACHE);
    try {
      const res = await fetchWithTimeout(req.url, 4000);
      if (res && res.ok && res.type === 'basic') {
        try { await cache.put(url.origin + url.pathname, res.clone()); } catch (e) {}
        return { res: res, bg: null };
      }
      throw 0;
    } catch (e) {
      const hit = (await cache.match(req)) || (await cache.match(url.origin + url.pathname)) || (await cache.match(req, { ignoreSearch: true }));
      return { res: hit || new Response('', { status: 404 }), bg: null };
    }
  })().catch(() => ({ res: new Response('', { status: 404 }), bg: null }));
  event.respondWith(work.then(x => x.res));
}

/* 静态资源（图片/字体/样式）：有缓存直接用；没有才联网；带 __r 的重试强制绕缓存 */
function handleStatic(event, req, url) {
  const canon = url.origin + url.pathname;
  const work = (async () => {
    const cache = await caches.open(CACHE);
    if (url.searchParams.has('__r')) {
      try {
        /* 保留 sharecode 等访问凭据，只去掉强制刷新参数 __r */
        const u = new URL(url.href); u.searchParams.delete('__r');
        const res = await fetch(new Request(u.href, { cache: 'no-cache' }));
        if (res && res.ok && res.type === 'basic') {
          try { await cache.put(canon, res.clone()); } catch (e) {}
          return { res: res, bg: null };
        }
        const hit = await cache.match(canon);
        return { res: hit || res, bg: null };
      } catch (e) {
        const hit = await cache.match(canon);
        return { res: hit || new Response('', { status: 504 }), bg: null };
      }
    }
    let cached = await cache.match(canon).catch(() => null);
    if (!cached) cached = await cache.match(req, { ignoreSearch: true }).catch(() => null);
    if (cached) {
      /* 图片缓存形似文本 HTML 的坏条目丢弃重取 */
      let bad = false;
      if (/\.(png|jpe?g|webp|gif|svg|ico)$/i.test(url.pathname)) {
        const ct = String(cached.headers.get('content-type') || '').toLowerCase();
        if (ct && ct.indexOf('image/') !== 0) bad = true;
      }
      if (!bad) return { res: cached, bg: null };
      try { await cache.delete(canon); } catch (e) {}
    }
    try {
      const res = await fetch(new Request(canon, { cache: 'no-cache' }));
      if (res && res.ok && res.type === 'basic') {
        try { await cache.put(canon, res.clone()); } catch (e) {}
      }
      return { res: res, bg: null };
    } catch (e) {
      const hit = await cache.match(req, { ignoreSearch: true }).catch(() => null);
      return { res: hit || new Response('', { status: 504 }), bg: null };
    }
  })().catch(() => ({ res: new Response('', { status: 504 }), bg: null }));
  event.respondWith(work.then(x => x.res));
}

self.addEventListener('fetch', event => {
  const req = event.request;
  if (req.method !== 'GET') return;

  let url;
  try { url = new URL(req.url); } catch (e) { return; }
  /* 只处理本站自己的请求：云端接口、音频、外部资源一律不拦 */
  if (url.origin !== self.location.origin) return;
  if (/\/sw\.js$/i.test(url.pathname)) return;
  if (req.headers.has('range') || req.destination === 'audio' || req.destination === 'video') return;
  if (/\.(mp3|m4a|aac|ogg|wav|flac|mp4|webm)$/i.test(url.pathname)) return;

  /* 独立页面：游戏 / 排挡 / 听歌 */
  if (SUB_RE.test(url.pathname)) {
    handleSubPage(event, url);
    return;
  }

  if (req.mode === 'navigate') {
    /* 只接管首页（/ 与 index.html）；其他路径属于站内真实 404，交还网络，别一律显示成首页 */
    if (url.pathname === INDEX_PATH || url.pathname === ROOT_PATH) handleNavigate(event, url);
    return;
  }

  if (/(^|\/)manifest\.json$|\/icons\//i.test(url.pathname)) {
    handleIcon(event, req, url);
    return;
  }

  if (/\.(png|jpe?g|webp|gif|svg|ico|json|css|js|woff2?)$/i.test(url.pathname)) {
    handleStatic(event, req, url);
  }
});
