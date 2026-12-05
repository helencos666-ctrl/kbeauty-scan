/* 旅韩助手：全站底部导航 + 注册 Service Worker + 可关闭的安装提示 */
(function(){

  /* 手里有邀请码（存储、cookie 或链接里带 inv）的访客：任何页面都加载 ref.js，登录后自动补绑，不用非得回活动页 */
  try {
    if (!window.LHRef && !document.querySelector('script[src*="/static/ref.js"]') &&
        (localStorage.getItem('lh_inv') || /(?:^|;\s*)lh_invc=/.test(document.cookie) || /[?&]inv=[2-9A-Za-z]{6}(&|$)/.test(location.search))) {
      var rs = document.createElement('script');
      rs.src = '/static/ref.js?v=105';
      rs.async = true;
      document.head.appendChild(rs);
    }
  } catch (e) {}

  /* 开业活动脚本：红标「我的」+ 首页每日弹层（hide_opening_promo 时不加载） */
  if (!(window.LH_FLAGS && LH_FLAGS.hide_opening_promo) && !document.querySelector('script[data-lh-opening]')) {
    var s = document.createElement('script');
    s.src = '/static/opening-promos.js?v=111';
    s.async = true;
    s.setAttribute('data-lh-opening', '1');
    document.head.appendChild(s);
  }

  /* ===================== 底部七格导航（必须在安装提示的 return 之前执行） ===================== */
  var TABS = [
    {k:'home',     href:'/',                    icon:'🏠', label:'首页'},
    {k:'follow',   href:'/community?tab=follow', icon:'❤️', label:'关注'},
    {k:'post',     href:'/community/new',        icon:'＋', label:'发布', pub:true},
    {k:'festival', href:'/festival',             icon:'🎁', label:'购物节', fest:true},
    {k:'services', href:'/shops',                icon:'💼', label:'商业服务', cls:'svc'},
    {k:'trips',    href:'/trips',                icon:'🗓️', label:'行程安排', cls:'loc'},
    {k:'me',       href:'/me',                   icon:'👤', label:'我的', cls:'me'}
  ];

  function visibleTabs(){
    var flags = window.LH_FLAGS || {};
    return TABS.filter(function(t){
      if (t.k === 'services' && flags.hide_business_services) return false;
      return true;
    });
  }

  function currentKey(){
    var p = location.pathname, q = new URLSearchParams(location.search || '');
    if (p === '/me' || p === '/static/me.html') return 'me';
    if (p === '/festival' || p === '/static/festival.html') return 'festival';
    if (p === '/trips' || p === '/static/trips.html' || p === '/local' || p === '/static/local.html') return 'trips';
    if (p === '/community/new') return 'post';
    if (p === '/services' || p === '/static/services.html') return 'services';
    if (p === '/shops' || p === '/static/shops.html') return 'services';
    if (p === '/community' || p === '/static/community.html') {
      return q.get('tab') === 'follow' ? 'follow' : '';
    }
    if (p === '/' || p === '/index.html' || p === '/static/index.html') {
      var tab = q.get('tab');
      return (!tab || tab === 'home') ? 'home' : '';
    }
    return '';
  }

  function tabbarHTML(){
    return visibleTabs().map(function(t){
      if (t.pub) {
        return '<a href="' + t.href + '" data-nav="' + t.k + '" class="pub"><span class="plus">＋</span>' + t.label + '</a>';
      }
      if (t.fest) {
        return '<a href="' + t.href + '" data-nav="' + t.k + '" class="fest"><span class="fest-ico">🎁<em>冬季</em></span>' + t.label + '</a>';
      }
      return '<a href="' + t.href + '" data-nav="' + t.k + '"' + (t.cls ? ' class="' + t.cls + '"' : '') +
        '><i>' + t.icon + '</i>' + t.label + '</a>';
    }).join('');
  }

  function buildTabbar(){
    var nav = document.createElement('nav');
    nav.className = 'tabbar';
    nav.setAttribute('aria-label', '底部导航');
    nav.innerHTML = tabbarHTML();
    return nav;
  }

  function looksLikeOldNav(el){
    if (!el || el.tagName !== 'NAV') return false;
    var txt = el.textContent || '', html = el.innerHTML || '', n = el.querySelectorAll('a,button').length;
    return n >= 4 && n <= 8 && (
      /地铁|全部|我的|韩友圈|首页|翻译/.test(txt) ||
      /tab=sub|tab=home|tab=card|tab=more|data-tab/.test(html)
    );
  }

  function onHomeDoc(){
    var p = location.pathname;
    return p === '/' || p === '/index.html' || p === '/static/index.html';
  }

  window.lhGoBack = function(fallback){
    fallback = fallback || '/';
    var same = false;
    try {
      same = !!(document.referrer && (new URL(document.referrer)).origin === location.origin);
    } catch (e) {}
    try { sessionStorage.setItem('lh_back', '1'); } catch (e) {}
    if (same && history.length > 1) history.back();
    else location.href = fallback;
  };

  /* ===== 页面切换流畅度（v99） ===== */

  // 1) 页面左上角「‹ 返回」：站内来的就真正后退（列表从缓存/原位置恢复），不再整页打开新列表、跳回顶部。
  //    添加到主屏幕（standalone）没有浏览器返回键，主要靠这个按钮返回。
  document.addEventListener('click', function(e){
    var a = e.target && e.target.closest && e.target.closest('a.pback, .chhd a.back, a[data-back]');
    if (!a || e.defaultPrevented || e.metaKey || e.ctrlKey) return;
    var same = false;
    try { same = !!(document.referrer && (new URL(document.referrer)).origin === location.origin); } catch (x) {}
    if (same && history.length > 1) {
      e.preventDefault();
      try { sessionStorage.setItem('lh_back', '1'); } catch (x) {}
      history.back();
    }
  }, true);

  // 2) 手指一按下站内链接就提前请求页面（交给 Service Worker 缓存），松手跳转时通常已经到了。
  var warmed = {}, nWarm = 0;
  function warm(a){
    if (!a || !a.href || nWarm > 12) return;
    var u;
    try { u = new URL(a.href, location.href); } catch (x) { return; }
    if (u.origin !== location.origin || u.pathname === location.pathname && u.search === location.search) return;
    if (/^\/(api|admin|login|logout|pay|go)\b/.test(u.pathname) || a.target === '_blank' || a.hasAttribute('download')) return;
    if (navigator.connection && navigator.connection.saveData) return;
    var key = u.pathname + u.search;
    if (warmed[key]) return;
    warmed[key] = 1; nWarm++;
    try { fetch(key, {credentials: 'same-origin', headers: {'Accept': 'text/html', 'X-LH-Prefetch': '1'}}).catch(function(){}); } catch (x) {}
  }
  function onPress(e){
    var a = e.target && e.target.closest && e.target.closest('a[href]');
    if (!a) return;
    a.classList.add('lh-press');
    setTimeout(function(){ a.classList.remove('lh-press'); }, 600);
    warm(a);
  }
  document.addEventListener('touchstart', onPress, {passive: true, capture: true});
  document.addEventListener('mouseover', function(e){
    var a = e.target && e.target.closest && e.target.closest('a[href]');
    if (a) warm(a);
  }, {passive: true});

  // 3) 主屏幕 App 常驻后台好几天：切回前台时检查一次新版本，避免一直停在旧版。
  var lastUpd = 0;
  document.addEventListener('visibilitychange', function(){
    if (document.hidden || !navigator.serviceWorker || Date.now() - lastUpd < 30 * 60 * 1000) return;
    lastUpd = Date.now();
    navigator.serviceWorker.getRegistration().then(function(r){ if (r) r.update(); }).catch(function(){});
  });


  var COMPOSE_DB = 'lh-compose-pending', COMPOSE_STORE = 'files', COMPOSE_KEY = 'images';
  function openComposeDB(){
    return new Promise(function(resolve, reject){
      var req = indexedDB.open(COMPOSE_DB, 1);
      req.onupgradeneeded = function(){ req.result.createObjectStore(COMPOSE_STORE); };
      req.onsuccess = function(){ resolve(req.result); };
      req.onerror = function(){ reject(req.error); };
    });
  }
  async function fileToRecord(f){
    if (!f) return null;
    if (f.buf && f.buf.byteLength){
      return {name: f.name || 'img.jpg', type: f.type || 'image/jpeg', buf: f.buf};
    }
    if (f.type && !/^image\//.test(f.type) && !/heic|heif|avif/i.test(f.type + ' ' + (f.name || ''))) return null;
    var buf = null;
    try { buf = await f.arrayBuffer(); } catch(e){ buf = null; }
    if (!buf || buf.byteLength === 0) throw new Error('有图片读取失败，可能是 iCloud 原图未下载，请重试');
    return {name: f.name || 'img.jpg', type: f.type || 'image/jpeg', buf: buf};
  }
  async function recordsToFiles(val){
    var out = [], arr = Array.isArray(val) ? val : [];
    for (var i = 0; i < arr.length; i++){
      var rec = arr[i], buf = rec && rec.buf, name = (rec && rec.name) || 'img.jpg', type = (rec && rec.type) || 'image/jpeg';
      if (rec && typeof Blob !== 'undefined' && rec instanceof Blob && !buf){
        try { buf = await rec.arrayBuffer(); name = rec.name || name; type = rec.type || type; } catch(e){ buf = null; }
      } else if (buf && buf.byteLength != null && !(buf instanceof ArrayBuffer) && buf.buffer){
        buf = buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength);
      }
      if (!buf || buf.byteLength === 0) continue;
      out.push(new File([buf], name, {type: type || 'image/jpeg'}));
    }
    return out;
  }
  function stashComposeImages(fileList){
    return Promise.resolve().then(async function(){
      var recs = [], arr = Array.prototype.slice.call(fileList || []).slice(0, 6);
      for (var i = 0; i < arr.length; i++){
        var rec = await fileToRecord(arr[i]);
        if (rec) recs.push(rec);
      }
      if (!recs.length && arr.length) throw new Error('有图片读取失败，可能是 iCloud 原图未下载，请重试');
      var db = await openComposeDB();
      return new Promise(function(resolve, reject){
        var tx = db.transaction(COMPOSE_STORE, 'readwrite');
        tx.objectStore(COMPOSE_STORE).put(recs, COMPOSE_KEY);
        tx.oncomplete = function(){ try { db.close(); } catch(e){} resolve(recs); };
        tx.onerror = function(){ try { db.close(); } catch(e){} reject(tx.error); };
      });
    });
  }
  function takeComposeImages(){
    return openComposeDB().then(function(db){
      return new Promise(function(resolve){
        var tx = db.transaction(COMPOSE_STORE, 'readwrite');
        var st = tx.objectStore(COMPOSE_STORE);
        var g = st.get(COMPOSE_KEY);
        g.onsuccess = function(){
          try { st.delete(COMPOSE_KEY); } catch(e){}
          var val = g.result || [];
          resolve(Array.isArray(val) ? val : []);
        };
        g.onerror = function(){ resolve([]); };
        tx.oncomplete = function(){ try { db.close(); } catch(e){} };
      });
    }).catch(function(){ return []; }).then(recordsToFiles);
  }
  window.lhStashComposeImages = stashComposeImages;
  window.lhTakeComposeImages = takeComposeImages;
  window.lhComposeRecordsToFiles = recordsToFiles;

  function onComposePage(){
    var p = location.pathname;
    return p === '/community/new' || p === '/static/community-new.html';
  }
  function onListingPage(){
    if (!onComposePage()) return false;
    var q = new URLSearchParams(location.search || '');
    var v = (q.get('listing') || q.get('merchant') || '').toLowerCase();
    return v === '1' || v === 'yes' || v === 'true';
  }
  function goCompose(files){
    var go = function(){ location.href = '/community/new'; };
    recordsToFiles(Array.prototype.slice.call(files || []).slice(0, 6)).then(function(list){
      if (onComposePage() && !onListingPage()){
        window.dispatchEvent(new CustomEvent('lh-compose-files', {detail: list}));
        return;
      }
      if (!list.length){ go(); return; }
      stashComposeImages(list).then(go).catch(function(e){
        alert((e && e.message) || '有图片读取失败，可能是 iCloud 原图未下载，请重试');
      });
    }).catch(function(e){
      alert((e && e.message) || '有图片读取失败，可能是 iCloud 原图未下载，请重试');
    });
  }

  function ensurePubSheet(){
    if (document.getElementById('lhPubMask')) return;
    var mask = document.createElement('div');
    mask.id = 'lhPubMask';
    mask.className = 'lh-pub-mask';
    mask.hidden = true;
    mask.innerHTML =
      '<div class="lh-pub-sheet" role="dialog" aria-modal="true" aria-label="发布">' +
        '<div class="lh-pub-group">' +
          '<button type="button" data-act="album">从相册选择</button>' +
          '<button type="button" data-act="camera">拍摄</button>' +
          '<button type="button" data-act="text">写文字</button>' +
        '</div>' +
        '<div class="lh-pub-group lh-pub-cancel-wrap">' +
          '<button type="button" data-act="cancel">取消</button>' +
        '</div>' +
      '</div>';
    document.body.appendChild(mask);
    var album = document.createElement('input');
    album.type = 'file'; album.id = 'lhPubAlbum'; album.accept = 'image/*'; album.multiple = true;
    album.className = 'lh-pub-file'; album.setAttribute('tabindex', '-1');
    var camera = document.createElement('input');
    camera.type = 'file'; camera.id = 'lhPubCamera'; camera.accept = 'image/*';
    camera.setAttribute('capture', 'environment');
    camera.className = 'lh-pub-file'; camera.setAttribute('tabindex', '-1');
    document.body.appendChild(album);
    document.body.appendChild(camera);
    function onPicked(input){
      var raw = Array.prototype.slice.call(input.files || []);
      (async function(){
        var recs = [];
        try {
          for (var i = 0; i < raw.length && recs.length < 6; i++){
            var rec = await fileToRecord(raw[i]);
            if (rec) recs.push(rec);
          }
        } catch(e){
          input.value = '';
          alert((e && e.message) || '有图片读取失败，可能是 iCloud 原图未下载，请重试');
          return;
        }
        input.value = '';
        if (!recs.length){
          if (raw.length) alert('有图片读取失败，可能是 iCloud 原图未下载，请重试');
          return;
        }
        goCompose(recs);
      })();
    }
    album.addEventListener('change', function(){ onPicked(album); });
    camera.addEventListener('change', function(){ onPicked(camera); });
    mask.addEventListener('click', function(e){
      var btn = e.target.closest ? e.target.closest('button[data-act]') : null;
      if (!btn){
        if (e.target === mask) closePubSheet();
        return;
      }
      var act = btn.getAttribute('data-act');
      if (act === 'cancel'){ closePubSheet(); return; }
      if (act === 'text'){ closePubSheet(); goCompose([]); return; }
      if (act === 'album'){ closePubSheet(); album.click(); return; }
      if (act === 'camera'){ closePubSheet(); camera.click(); return; }
    });
    document.addEventListener('keydown', function(e){
      if (e.key === 'Escape') closePubSheet();
    });
  }
  function openPubSheet(){
    ensurePubSheet();
    var mask = document.getElementById('lhPubMask');
    mask.hidden = false;
    document.body.classList.add('lh-pub-open');
  }
  function closePubSheet(){
    var mask = document.getElementById('lhPubMask');
    if (mask) mask.hidden = true;
    document.body.classList.remove('lh-pub-open');
  }
  function bindPubSheet(nav){
    if (!nav || nav.dataset.pubBound === '1') return;
    nav.dataset.pubBound = '1';
    nav.addEventListener('click', function(e){
      var a = e.target.closest ? e.target.closest('a[data-nav="post"]') : null;
      if (!a) return;
      e.preventDefault();
      openPubSheet();
    });
  }

  function bindHomeLink(nav){
    if (nav.dataset.homeBound === '1') return; // 页面已自行绑定（index.html 内联脚本）时不重复绑定
    nav.dataset.homeBound = '1';
    nav.addEventListener('click', function(e){
      var a = e.target.closest ? e.target.closest('a[data-nav]') : null;
      if (!a) return;
      // 立即点亮，跳转仍走 a.href，不 intercept 非首页文档
      var links = nav.querySelectorAll('a[data-nav]');
      for (var i = 0; i < links.length; i++) links[i].classList.toggle('on', links[i] === a);
      var key = a.getAttribute('data-nav');
      if (key === 'home' && onHomeDoc() && typeof window.showTab === 'function') {
        e.preventDefault();
        document.body.classList.remove('lh-overlay-open');
        window.showTab('home', true);
      }
    });
  }

  function isBottomNav(el){
    if (!el || el.tagName !== 'NAV') return false;
    if (el.closest && el.closest('header,aside,.sheet,.bar,.topbar')) return false;
    var n = el.querySelectorAll('a,button').length;
    return n >= 3 && n <= 8;
  }

  function normalizeTabbar(){
    if (!document.body) return;
    var nav = document.querySelector('nav.tabbar');
    if (!nav) {
      var old = document.querySelector('nav');
      var fresh = buildTabbar();
      if (old && (looksLikeOldNav(old) || isBottomNav(old))) {
        // 旧版底部 nav（地铁 / 翻译 / 韩友圈 / 全部，或上一版五格）统一换成七格
        old.parentNode.replaceChild(fresh, old);
      } else {
        // 页面本来没有底部导航：补一个
        document.body.appendChild(fresh);
      }
      nav = fresh;
    }
    var expect = visibleTabs().map(function(t){ return t.k; }).join(',');
    var have = Array.prototype.map.call(nav.querySelectorAll('a[data-nav]'), function(a){ return a.getAttribute('data-nav'); }).join(',');
    if (have !== expect) nav.innerHTML = tabbarHTML();
    var key = currentKey();
    var links = nav.querySelectorAll('a[data-nav]');
    for (var i = 0; i < links.length; i++) {
      var on = !!key && links[i].getAttribute('data-nav') === key;
      links[i].classList.toggle('on', on);
      if (on) links[i].setAttribute('aria-current', 'page');
      else links[i].removeAttribute('aria-current');
    }
    document.body.classList.add('has-tabbar');
    bindHomeLink(nav);
    bindPubSheet(nav);
  }

  function refreshNav(){
    var sh = document.getElementById('openPromoSheet');
    // 页面自己的弹层（如搭子发帖面板）开着时不要摘掉，否则底部导航会盖住「发布」按钮
    if ((!sh || sh.hidden) && !document.querySelector('[role="dialog"].open, [role="dialog"][aria-hidden="false"]')) document.body.classList.remove('lh-overlay-open');
    normalizeTabbar();
    if (!(window.LH_FLAGS && LH_FLAGS.hide_opening_promo) && window.LHOpening && LHOpening.paintMeTab) {
      LHOpening.load().then(function(cfg){ if (cfg) LHOpening.paintMeTab(cfg); });
    }
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', refreshNav);
  } else {
    refreshNav();
  }
  window.addEventListener('pageshow', refreshNav);

  function paintMeBadge(n){
    n = +n || 0;
    var a = document.querySelector('nav.tabbar a[data-nav="me"]');
    if (!a) return;
    var d = a.querySelector('.tab-dot');
    if (!n){
      if (d) d.hidden = true;
      return;
    }
    if (!d){
      d = document.createElement('span');
      d.className = 'tab-dot';
      a.appendChild(d);
    }
    d.hidden = false;
    d.textContent = n > 99 ? '99+' : String(n);
  }
  var badgeAt = 0;
  function loadMeBadge(e){
    // 首次加载和 pageshow 会各触发一次：3 秒内只请求一次（bfcache 恢复时仍会刷新）
    if (!(e && e.persisted) && Date.now() - badgeAt < 3000) return;
    badgeAt = Date.now();
    try {
      fetch('/api/me/summary', {credentials: 'same-origin', headers: {'X-LH': '1'}}).then(function(r){
        return r.json();
      }).then(function(j){
        var u = j && j.user;
        if (!u){ paintMeBadge(0); return; }
        paintMeBadge((u.notif_unread || 0) + (u.consult_unread || 0) + (u.msg_unread || 0));
      }).catch(function(){});
    } catch (e) {}
  }
  window.addEventListener('pageshow', loadMeBadge);
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', loadMeBadge);
  } else {
    loadMeBadge();
  }
  /* =================== 底部六格导航结束 =================== */

  if('serviceWorker' in navigator){
    window.addEventListener('load', function(){
      navigator.serviceWorker.register('/sw.js', {scope: '/'}).catch(function(){});
    });
  }

  var KEY = 'lvhan-pwa-hint-v1';
  function standalone(){
    return (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) ||
      window.navigator.standalone === true;
  }
  function isIosSafari(){
    var ua = navigator.userAgent || '';
    var iOS = /iPhone|iPad|iPod/.test(ua) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
    var isSafari = /WebKit/.test(ua) && !/CriOS|FxiOS|EdgiOS|OPiOS|Android/.test(ua);
    return iOS && isSafari;
  }
  if(standalone() || localStorage.getItem(KEY) === '1') return;

  var deferred = null;
  var bar = null;

  function hide(){
    if(bar){ bar.remove(); bar = null; }
    document.body.classList.remove('pwa-hasbar');
    try{ localStorage.setItem(KEY, '1'); }catch(e){}
  }

  function show(html, onInstall){
    if(bar || document.getElementById('pwaBar')) return;
    bar = document.createElement('div');
    bar.id = 'pwaBar';
    bar.setAttribute('role', 'dialog');
    bar.innerHTML = html;
    document.body.appendChild(bar);
    document.body.classList.add('pwa-hasbar');
    var x = bar.querySelector('.pwa-x');
    if(x) x.addEventListener('click', hide);
    var ins = bar.querySelector('.pwa-install');
    if(ins && onInstall) ins.addEventListener('click', onInstall);
  }

  window.addEventListener('beforeinstallprompt', function(e){
    e.preventDefault();
    deferred = e;
    show(
      '<div class="pwa-txt">把「旅韩助手」添加到主屏幕，离线也能看景点和常用句。</div>' +
      '<button type="button" class="pwa-install">添加到主屏幕</button>' +
      '<button type="button" class="pwa-x" aria-label="关闭">×</button>',
      function(){
        if(!deferred) return;
        deferred.prompt();
        deferred.userChoice.finally(function(){ deferred = null; hide(); });
      }
    );
  });

  window.addEventListener('appinstalled', hide);

  if(isIosSafari()){
    show(
      '<div class="pwa-txt">在 Safari 点底部分享按钮，再选「添加到主屏幕」，即可离线查看景点和常用句。</div>' +
      '<button type="button" class="pwa-x" aria-label="关闭">×</button>'
    );
  }
})();
