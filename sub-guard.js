/* 子页面守护（纯净听歌版 / 蝶语花境 / 飞蝶对决 共用）
   - 独立打开时自动注册 Service Worker，和首页共用同一只离线壳；
   - 发现版本比当前页新时，在底部浮出「发现新版本」小条，点了才刷新（不打断听歌/游戏）；
   - 页面完全空白（半截响应 / 脚本没跑起来）时自动带 ?__fresh 重载一次，防止一片煞白；
   - 在首页 iframe 里由首页负责，本脚本直接跳过，避免重复。
   规则：改这里或任一页面，都要同步升级 sw.js 的 VERSION 与各页 <meta name="app-ver">。 */
(function () {
  try {
    if (window.top !== window.self) return;
  } catch (e) { return; }

  var meta = document.querySelector('meta[name="app-ver"]');
  var curVer = meta ? String(meta.content || '') : '';
  function num(v) { return Number(String(v || '').replace(/\D/g, '')) || 0; }
  var LOGKEY = 'afei_sub_skip_';

  function bar(msg, ver) {
    try {
      if (document.getElementById('afeiSubUpd')) return;
      if (ver && sessionStorage.getItem(LOGKEY + ver)) return;
      /* 听歌页底部有固定播放条，更新条往上让一让，别挡住播放键 */
      var lift = 18;
      try { if (document.querySelector('.player')) lift = 152; } catch (e) {}
      var d = document.createElement('div');
      d.id = 'afeiSubUpd';
      d.setAttribute('role', 'status');
      d.style.cssText = 'position:fixed;left:50%;bottom:calc(' + lift + 'px + env(safe-area-inset-bottom,0px));transform:translateX(-50%);' +
        'z-index:2147483000;display:flex;align-items:center;gap:10px;max-width:calc(100vw - 28px);' +
        'padding:9px 10px 9px 16px;border-radius:999px;background:rgba(46,36,24,.94);color:#FFF6E4;' +
        'font:13px/1.3 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",system-ui,sans-serif;' +
        'box-shadow:0 8px 26px rgba(0,0,0,.28);-webkit-backdrop-filter:blur(10px);backdrop-filter:blur(10px);' +
        'white-space:nowrap;';
      var t = document.createElement('span');
      t.textContent = msg || '发现新版本';
      var b = document.createElement('button');
      b.type = 'button';
      b.textContent = '刷新';
      b.style.cssText = 'border:0;border-radius:999px;padding:6px 14px;background:#E3B87B;color:#2E2418;' +
        'font:700 12.5px/1.2 inherit;font-family:inherit;cursor:pointer;';
      b.onclick = function () {
        try { location.replace(location.pathname + '?__fresh=' + Date.now()); }
        catch (e) { location.reload(); }
      };
      var x = document.createElement('button');
      x.type = 'button';
      x.setAttribute('aria-label', '忽略');
      x.textContent = '×';
      x.style.cssText = 'border:0;background:transparent;color:rgba(255,246,228,.66);font:16px/1 inherit;padding:4px 4px 6px;cursor:pointer;';
      x.onclick = function () {
        try { if (ver) sessionStorage.setItem(LOGKEY + ver, '1'); } catch (e) {}
        d.remove();
      };
      d.appendChild(t); d.appendChild(b); d.appendChild(x);
      if (document.body) document.body.appendChild(d);
      else window.addEventListener('DOMContentLoaded', function () { if (document.body) document.body.appendChild(d); });
    } catch (e) {}
  }

  function checkVer(v) {
    if (!v) return;
    if (!curVer) { curVer = v; return; }
    if (num(v) > num(curVer)) bar('发现新版本', v);
  }

  /* 1) 空白自救：load 之后 6 秒仍没有任何内容，带 ?__fresh 重载一次（防循环） */
  function rescue() {
    try {
      var b = document.body;
      var has = document.querySelector('canvas, .wrap, .phone, main, iframe');
      var txt = b ? (b.innerText || '').replace(/\s+/g, '') : '';
      if (has || txt.length > 8) return;
      var K = 'afei_sub_reload', last = 0;
      try { last = Number(sessionStorage.getItem(K) || 0); } catch (e) {}
      if (Date.now() - last < 60000) return;
      try { sessionStorage.setItem(K, String(Date.now())); } catch (e) {}
      location.replace(location.pathname + '?__fresh=' + Date.now());
    } catch (e) {}
  }
  window.addEventListener('load', function () {
    setTimeout(rescue, 6000);
    initSW();
  });

  /* 2) 注册 SW + 问版本 + 听更新 */
  function initSW() {
    try {
      if (!('serviceWorker' in navigator) || !/^https?:$/.test(location.protocol)) return;
      navigator.serviceWorker.addEventListener('message', function (ev) {
        var d = ev.data || {};
        if (d.type === 'SW_READY' || d.type === 'SW_SUB_UPDATE') checkVer(d.v);
      });
      navigator.serviceWorker.addEventListener('controllerchange', function () {
        try { if (navigator.serviceWorker.controller) navigator.serviceWorker.controller.postMessage({ type: 'HELLO' }); } catch (e) {}
      });
      navigator.serviceWorker.register('./sw.js', { scope: './', updateViaCache: 'none' }).then(function (r) {
        function autoActivate(w) {
          if (!w) return;
          try { w.postMessage({ type: 'SKIP_WAITING' }); } catch (e) {}
        }
        function watch(w) {
          if (!w) return;
          w.addEventListener('statechange', function () {
            if (w.state === 'installed' && navigator.serviceWorker.controller) autoActivate(w);
          });
          if (w.state === 'installed' && navigator.serviceWorker.controller) autoActivate(w);
        }
        if (r.waiting && navigator.serviceWorker.controller) autoActivate(r.waiting);
        if (r.installing) watch(r.installing);
        r.addEventListener('updatefound', function () { watch(r.installing); });
        try { var up = r.update(); if (up && up.catch) up.catch(function () {}); } catch (e) {}
        setTimeout(function () {
          try { if (navigator.serviceWorker.controller) navigator.serviceWorker.controller.postMessage({ type: 'HELLO' }); } catch (e) {}
        }, 400);
      }).catch(function () {});
    } catch (e) {}
  }
  if (document.readyState === 'complete') {
    setTimeout(rescue, 6000);
    initSW();
  }
})();
