/* 「点亮首尔」样板 · 公共脚本 */
(function(){
  function dev(){
    try{
      var d = localStorage.getItem('lh_dev');
      if (!d || !/^[a-f0-9]{32}$/.test(d)){
        var a = new Uint8Array(16); (window.crypto || window.msCrypto).getRandomValues(a);
        d = Array.prototype.map.call(a, function(x){ return ('0' + x.toString(16)).slice(-2); }).join('');
        localStorage.setItem('lh_dev', d);
      }
      return d;
    }catch(e){ return ''; }
  }
  function api(path, opts){
    opts = opts || {};
    var h = {'x-lh': '1', 'x-lh-dev': dev()};
    if (opts.body) h['Content-Type'] = 'application/json';
    return fetch(path, {method: opts.method || 'GET', headers: h, credentials: 'same-origin',
      body: opts.body ? JSON.stringify(opts.body) : undefined}).then(function(r){
        return r.json().catch(function(){ return {}; }).then(function(j){
          if (!r.ok){ var e = new Error(typeof j.detail === 'string' ? j.detail : '请求失败'); e.status = r.status; throw e; }
          return j;
        });
      });
  }
  function esc(s){ return String(s == null ? '' : s).replace(/[&<>"']/g, function(c){ return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]; }); }
  function msg(id, text, kind){ var el = document.getElementById(id); if (!el) return; el.className = 'msg ' + (kind || 'err'); el.textContent = text || ''; if (!text) el.style.display = 'none'; }
  var ICO = {
    home: '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 3h6l-1 4h-4z"/><path d="M10 7l-2 14h8l-2-14"/><path d="M8.6 14h6.8"/></svg>',
    wallet: '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="6" width="18" height="13" rx="2"/><path d="M3 10h18"/><circle cx="16.5" cy="14.5" r="1.2"/></svg>',
    games: '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.7.4-1 .9-1 1.7"/><circle cx="12" cy="17" r=".6"/></svg>',
    stamps: '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="4" width="16" height="16" rx="3"/><path d="M8.5 12.5l2.5 2.5 4.5-5"/></svg>',
    shops: '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 9l1.5-5h13L20 9"/><path d="M4 9h16v2a3 3 0 0 1-6 0 3 3 0 0 1-4 0 3 3 0 0 1-6 0z"/><path d="M5 13v7h14v-7"/></svg>'
  };
  function tabs(active, games){
    var items = [['home','/light-seoul',ICO.home,'点亮'],['wallet','/light-seoul/wallet',ICO.wallet,'钱包']];
    if (games){
      items.push(['games','/light-seoul/quiz',ICO.games,'问答'],['stamps','/light-seoul/stamps',ICO.stamps,'集章']);
    }
    items.push(['shops','/light-seoul/shops',ICO.shops,'店铺']);
    return '<nav class="tabs">' + items.map(function(it){ return '<a href="' + it[1] + '"' + (it[0] === active ? ' class="on"' : '') + '><span class="ic">' + it[2] + '</span>' + it[3] + '</a>'; }).join('') + '</nav>';
  }
  function mountTabs(active, games){
    var html = tabs(active, !!games);
    var old = document.querySelector('nav.tabs');
    if (old){ old.outerHTML = html; return; }
    var d = document.createElement('div'); d.innerHTML = html; document.body.appendChild(d.firstChild);
  }
  function merchantSelect(sel, merchants, key){
    var saved = null; try { saved = localStorage.getItem(key || 'ls_mid'); } catch(e){}
    sel.innerHTML = (merchants || []).map(function(m){ return '<option value="' + m.id + '">' + esc(m.name) + '</option>'; }).join('');
    if (saved && sel.querySelector('option[value="' + saved + '"]')) sel.value = saved;
    sel.addEventListener('change', function(){ try { localStorage.setItem(key || 'ls_mid', sel.value); } catch(e){} });
  }
  function fmt(n){ return (Number(n) || 0).toLocaleString('zh-CN'); }
  function ptsIcon(){ return '<img class="pts-ic" src="/static/light-seoul/brand/points-72.png" width="28" height="28" alt="">'; }
  function ptsBal(n){ return ptsIcon() + fmt(n) + '<small>亮点</small>'; }
  window.LS = {api: api, esc: esc, msg: msg, mountTabs: mountTabs, merchantSelect: merchantSelect, fmt: fmt, dev: dev, ptsIcon: ptsIcon, ptsBal: ptsBal};
})();
