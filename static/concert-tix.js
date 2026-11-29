/* 演唱会购票：绑定官方渠道在微信内的打开/复制，并按 #id 展开对应场次。 */
(function (w) {
  var TOAST_ID = 'lhTixToast';

  function isWx() {
    return /MicroMessenger/i.test((w.navigator && w.navigator.userAgent) || '');
  }

  function toast(msg) {
    var el = document.getElementById(TOAST_ID);
    if (!el) {
      el = document.createElement('div');
      el.id = TOAST_ID;
      el.setAttribute('role', 'status');
      el.style.cssText = 'position:fixed;left:12px;right:12px;bottom:calc(76px + env(safe-area-inset-bottom));z-index:120;background:#1A2330;color:#fff;padding:10px 12px;border-radius:12px;font-size:13px;line-height:1.55;box-shadow:0 8px 24px rgba(0,0,0,.18)';
      document.body.appendChild(el);
    }
    el.textContent = msg;
    el.hidden = false;
    clearTimeout(el._t);
    el._t = setTimeout(function () { el.hidden = true; }, 4500);
  }

  function legacyCopy(url) {
    var ta = document.createElement('textarea');
    ta.value = url;
    ta.setAttribute('readonly', '');
    ta.style.cssText = 'position:fixed;left:0;top:0;opacity:0;width:1px;height:1px';
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    var ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    if (ta.parentNode) ta.parentNode.removeChild(ta);
    return ok;
  }

  function copyUrl(url, cb) {
    url = String(url || '');
    function done(ok) { if (cb) cb(!!ok); }
    if (!url) { done(false); return; }
    if (navigator.clipboard && navigator.clipboard.writeText && w.isSecureContext) {
      navigator.clipboard.writeText(url).then(function () { done(true); }).catch(function () { done(legacyCopy(url)); });
      return;
    }
    done(legacyCopy(url));
  }

  function showCopyFallback(url) {
    var box = document.getElementById('lhTixCopyBox');
    if (!box) {
      box = document.createElement('div');
      box.id = 'lhTixCopyBox';
      box.setAttribute('role', 'dialog');
      box.style.cssText = 'position:fixed;left:12px;right:12px;bottom:calc(76px + env(safe-area-inset-bottom));z-index:121;background:#fff;color:#123;padding:12px;border-radius:14px;box-shadow:0 8px 24px rgba(0,0,0,.2);font-size:13px;line-height:1.55';
      document.body.appendChild(box);
    }
    box.innerHTML = '<p style="margin:0 0 8px">请长按复制官方购票链接，再到浏览器中打开：</p>' +
      '<p style="margin:0;word-break:break-all;color:#146E68;-webkit-user-select:all;user-select:all">' +
      String(url).replace(/[&<>]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]; }) +
      '</p><button type="button" style="margin-top:10px;border:0;background:#146E68;color:#fff;border-radius:10px;padding:8px 12px">关闭</button>';
    box.hidden = false;
    box.querySelector('button').onclick = function () { box.hidden = true; };
  }

  function openOfficial(url) {
    copyUrl(url, function (ok) {
      if (ok) toast('链接已复制。正在尝试打开购票页；如果没打开，请点右上角「…」选在浏览器中打开。');
      else {
        toast('微信里可能打不开购票页，请长按复制链接，再在浏览器中打开。');
        showCopyFallback(url);
      }
      var win = null;
      try { win = w.open(url, '_blank'); } catch (e) { win = null; }
      if (!win) {
        setTimeout(function () {
          try { if (document.visibilityState === 'visible') w.location.href = url; } catch (e) {}
        }, 400);
      }
    });
  }

  function channelsHTML(channels, esc) {
    esc = esc || function (t) {
      return String(t == null ? '' : t).replace(/[&<>"']/g, function (c) {
        return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
      });
    };
    return (channels || []).map(function (c) {
      var name = esc(c.name), url = esc(c.url);
      return '<span class="tix-ch"><a class="tix-ext" href="' + url + '" target="_blank" rel="noopener noreferrer">' + name + '</a>' +
        '<button type="button" class="tix-copy" data-url="' + url + '">复制链接</button></span>';
    }).join('');
  }

  function bind(root) {
    if (!root || root.getAttribute('data-tix-bound') === '1') return;
    root.setAttribute('data-tix-bound', '1');
    root.addEventListener('click', function (e) {
      var copyBtn = e.target.closest && e.target.closest('.tix-copy');
      if (copyBtn) {
        e.preventDefault();
        e.stopPropagation();
        var url = copyBtn.getAttribute('data-url') || '';
        copyUrl(url, function (ok) {
          if (ok) toast('已复制官方购票链接。微信里打不开时，请点右上角「…」在浏览器中打开。');
          else showCopyFallback(url);
        });
        return;
      }
      var a = e.target.closest && e.target.closest('a.tix-ext');
      if (a && a.href && isWx()) {
        e.preventDefault();
        e.stopPropagation();
        openOfficial(a.href);
      }
    });
  }

  function revealHash() {
    var id = (location.hash || '').replace(/^#/, '');
    if (!id) return;
    try { id = decodeURIComponent(id); } catch (e) {}
    if (!/^[A-Za-z][\w.-]*$/.test(id)) return;
    var el = document.getElementById(id);
    if (!el) return;
    var tix = el.querySelector('details.tix, details.brief-tix');
    if (tix) tix.open = true;
    if (el.scrollIntoView) {
      try { el.scrollIntoView({ block: 'start', behavior: 'smooth' }); }
      catch (e) { el.scrollIntoView(true); }
    }
  }

  w.LHConcerts = {
    isWx: isWx, toast: toast, copyUrl: copyUrl, openOfficial: openOfficial,
    channelsHTML: channelsHTML, bind: bind, revealHash: revealHash
  };
})(window);
