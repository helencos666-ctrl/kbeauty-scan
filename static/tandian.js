/* 达人探店：店铺页「谁来探过」与达人券、帖子页「探店店铺」、个人主页「探店足迹」入口 */
var TD = (function(){
  var esc = LH.esc;
  function loginGo(){ location.href = '/login?next=' + encodeURIComponent(location.pathname + location.search); }
  function offerHtml(o, canClaim, hint){
    var left = o.stock_left == null ? '' : (o.sold_out ? ' · 已领完' : ' · 剩 ' + o.stock_left + ' 张');
    var btn;
    if (o.mine) btn = '<a class="btn sm ghost" href="/td/coupons#c' + o.mine.claim_id + '">' + (o.mine.status === 'redeemed' ? '已使用' : '查看券码') + '</a>';
    else if (o.sold_out) btn = '<span class="btn sm gray" aria-disabled="true">已领完</span>';
    else if (canClaim) btn = '<button type="button" class="btn sm primary" data-td-claim="' + o.id + '">领取</button>';
    else btn = '';
    return '<div class="td-offer"><div class="l"><b>🎫 ' + esc(o.title) + '</b><small>' + esc(o.terms || '到店出示券码，由店员核销') +
      '<br>领取后 ' + o.valid_days + ' 天内有效' + left + (hint ? '<br>' + hint : '') + '</small></div>' + btn + '</div>';
  }
  function bindClaim(root, ctx){
    root.querySelectorAll('[data-td-claim]').forEach(function(b){
      b.onclick = async function(){
        b.disabled = true;
        try {
          var body = {offer_id: +b.getAttribute('data-td-claim')};
          if (ctx.post_id) body.post_id = ctx.post_id; else if (ctx.td) body.td = ctx.td;
          var r = await LH.api('POST', '/api/td/claim', body);
          LH.toast(r.already ? '你已经领过这张券了' : '领取成功，到店出示券码即可', 'ok', 2200);
          setTimeout(function(){ location.href = r.url || '/td/coupons'; }, 700);
        } catch(e){
          if (e.status === 401) return loginGo();
          LH.toast(e.message || '领取失败'); b.disabled = false;
        }
      };
    });
  }
  function visitorsHtml(d){
    if (!d.visitors.length) return '<div class="td-empty">还没有达人来探过这家店。去过的话，发帖时选「关联探店店铺」，你就是第一位来探店的达人。</div>';
    return '<div class="td-vis">' + d.visitors.map(function(v){
      return '<a href="/community/post/' + v.last_post + '" title="' + esc(v.last_title || v.nickname) + '">' + LH.avatar(v.id, v.nickname, v.has_avatar, 'lg') +
        '<span class="nm">' + esc(v.nickname) + '</span><span class="ct">' + (v.posts > 1 ? v.posts + ' 篇探店' : '探店笔记') + '</span></a>';
    }).join('') + '</div>';
  }
  async function shopCard(pid, mount){
    var td = (LH.qs('td') || '').toUpperCase().replace(/[^0-9A-Z]/g, '');
    try { if (td) sessionStorage.setItem('td_ref_' + pid, td); else td = sessionStorage.getItem('td_ref_' + pid) || ''; } catch(e){}
    var d;
    try { d = await LH.api('GET', '/api/td/shops/' + pid + (td ? '?td=' + encodeURIComponent(td) : '')); } catch(e){ return; }
    var el = document.createElement('div');
    el.className = 'card td-card'; el.id = 'secTandian';
    var ref = d.ref;
    var h = '<h2>🧭 谁来探过<small>' + (d.visitors_total ? d.visitors_total + ' 位达人探过店' : '') + '</small></h2>' + visitorsHtml(d);
    if (d.offers.length){
      h += '<h2 style="margin-top:14px">🎫 达人专属券<small>到店核销</small></h2>';
      if (ref) h += '<div class="td-ref">' + LH.avatar(ref.id, ref.nickname, ref.has_avatar, 'sm') + '<span>达人 <b>' + esc(ref.nickname) + '</b> 推荐给你的专属券</span></div>';
      h += d.offers.map(function(o){ return offerHtml(o, !!ref && !d.is_owner, ref ? '' : (d.visitors.length ? '从上面达人的探店笔记里领取' : '从达人的探店笔记或专属链接领取')); }).join('');
    }
    if (d.is_owner) h += '<a class="btn ghost block" style="margin-top:12px" href="' + esc(d.verify_url) + '">🛠️ 达人券设置 · 扫码核销</a>';
    else h += '<a class="btn ghost block" style="margin-top:12px" href="/community/new?td_shop=' + pid + '">📝 我来过，发探店笔记</a>';
    el.innerHTML = h;
    var anchor = mount || document.getElementById('secLoc') || document.getElementById('secInfo');
    if (anchor && anchor.parentNode) anchor.parentNode.insertBefore(el, anchor);
    else (document.getElementById('box') || document.body).appendChild(el);
    bindClaim(el, {td: ref ? ref.code : ''});
  }
  async function postCard(postId, mount){
    var d;
    try { d = await LH.api('GET', '/api/td/posts/' + postId); } catch(e){ return; }
    if (!d || !d.linked || !mount) return;
    var s = d.shop;
    var h = '<div class="card td-card" id="tdPost"><h2>📍 探店店铺<small>' + (d.visitors_total ? d.visitors_total + ' 位达人探过' : '') + '</small></h2>' +
      '<a class="td-shopln" href="' + esc(s.url) + '"><span class="ph"' + (s.photo ? ' style="background-image:url(\'' + esc(s.photo) + '\')"' : '') + '>' + (s.photo ? '' : '🏪') + '</span>' +
      '<span class="t"><b>' + esc(s.name) + '</b><small>' + esc(s.area || '') + ' · 查看店铺、菜单和怎么走</small></span><span>›</span></a>';
    if (d.offers.length){
      h += d.offers.map(function(o){ return offerHtml(o, !d.self, d.self ? '这是你推广的券，分享帖子给朋友领取，核销后计入你的业绩' : '达人 ' + esc(d.creator.nickname) + ' 的专属券'); }).join('');
    }
    h += '</div>';
    mount.innerHTML = h;
    bindClaim(mount, {post_id: postId});
  }
  async function footEntry(uid, mount){
    if (!mount) return;
    var d;
    try { d = await LH.api('GET', '/api/td/users/' + uid + '/footprint'); } catch(e){ return; }
    if (!d.shops) return;
    mount.innerHTML = '<a class="td-foot-entry" href="/creator/' + uid + '/footprint"><span class="ic">🧭</span>探店足迹 <b>' + d.shops + '家好店</b><span class="ar">›</span></a>';
  }
  return {shopCard: shopCard, postCard: postCard, footEntry: footEntry, offerHtml: offerHtml};
})();
