/* AI 语音导游：只朗读本站 attractions.json / food.json 的原文字段。
   语音只用浏览器 Web Speech API，不请求付费接口。 */
(function () {
  'use strict';

  var RATES = [0.85, 1, 1.1, 1.25];
  var PHRASES = [
    { cat: '点餐', zh: '请给我这个。', ko: '이거 주세요.', roman: 'igeo juseyo.' },
    { cat: '点餐', zh: '请做得不辣。', ko: '안 맵게 해 주세요.', roman: 'an maepge hae juseyo.' },
    { cat: '点餐', zh: '有中文菜单吗？', ko: '중국어 메뉴 있어요?', roman: 'junggugeo menyu isseoyo?' },
    { cat: '点餐', zh: '请结账。', ko: '계산해 주세요.', roman: 'gyesanhae juseyo.' },
    { cat: '点餐', zh: '可以打包吗？', ko: '포장돼요?', roman: 'pojang dwaeyo?' },
    { cat: '点餐', zh: '请给我水。', ko: '물 좀 주세요.', roman: 'mul jom juseyo.' },
    { cat: '问路', zh: '这里是哪里？', ko: '여기가 어디예요?', roman: 'yeogiga eodiyeyo?' },
    { cat: '问路', zh: '请在地图上指给我看。', ko: '지도로 보여 주세요.', roman: 'jidoro boyeo juseyo.' },
    { cat: '问路', zh: '厕所在哪里？', ko: '화장실 어디예요?', roman: 'hwajangsil eodiyeyo?' },
    { cat: '问路', zh: '最近的地铁站在哪里？', ko: '가까운 지하철역이 어디예요?', roman: 'gakkaun jihacheollyeogi eodiyeyo?' },
    { cat: '打车', zh: '请去这里。（配合地址给司机看）', ko: '여기로 가 주세요.', roman: 'yeogiro ga juseyo.' },
    { cat: '打车', zh: '请在这里停车。', ko: '여기서 세워 주세요.', roman: 'yeogiseo sewo juseyo.' },
    { cat: '打车', zh: '请给我收据。', ko: '영수증 주세요.', roman: 'yeongsujeung juseyo.' },
    { cat: '退税', zh: '可以退税吗？', ko: '택스 리펀드 되나요?', roman: 'taekseu ripeondeu doenayo?' },
    { cat: '退税', zh: '可以当场退税吗？', ko: '즉시 환급 되나요?', roman: 'jeuksi hwangeup doenayo?' },
    { cat: '退税', zh: '这是我的护照。', ko: '여권 여기 있어요.', roman: 'yeogwon yeogi isseoyo.' },
    { cat: '药店购物', zh: '药店在哪里？', ko: '약국 어디 있어요?', roman: 'yakguk eodi isseoyo?' },
    { cat: '药店购物', zh: '这个多少钱？', ko: '이거 얼마예요?', roman: 'igeo eolmayeyo?' },
    { cat: '药店购物', zh: '可以刷卡吗？', ko: '카드 결제 되나요?', roman: 'kadeu gyeolje doenayo?' },
    { cat: '求助', zh: '有会说中文的人吗？', ko: '중국어 하는 분 있어요?', roman: 'junggugeo haneun bun isseoyo?' }
  ];
  var TIPS = [
    {
      title: 'T-money',
      body: 'T-money 是常规交通卡，地铁、公交普遍可用，部分便利店也能小额消费。便利店、地铁站和机场可以购买、充值。地铁闸机一般不能直接刷支付宝、微信或银联。',
      href: '/pay',
      link: '支付与交通卡'
    },
    {
      title: 'Climate Card',
      body: '气候同行卡（Climate Card）短期券：据首尔市说明，一次充值后可在所选天数内无限乘坐首尔市内地铁，以及首尔市执照的市内和社区公交。不含新盆唐线、GTX、首尔以外地铁、广域巴士和机场巴士。可以在仁川机场 T1/T2 下车，但不能在这两站上车。若在首尔市内上车、在京畿道等范围外下车，不能用这张卡出站。短期券官方标价（韩元，以首尔市页面为准）：1日 5,000；2日 8,000；3日 10,000；5日 15,000；7日 20,000。',
      href: '/pay',
      link: '支付与交通卡'
    },
    {
      title: 'WOWPASS',
      body: 'WOWPASS 是面向游客的预付卡，可用于交通和部分消费。过地铁闸机需要卡里有交通余额，不是购物余额自动通用。办理、手续费和汇率以发卡机构说明为准。',
      href: '/pay',
      link: '支付与交通卡'
    },
    {
      title: '退税',
      body: '贴有退税标识的商店，单笔消费达到 15,000 韩元及以上才可能退税。结账时出示护照并说明要退税。即时退税和机场退税的上限不同，详见退税页，以官方和现场为准。',
      href: '/tax-refund',
      link: '退税须知'
    },
    {
      title: 'Kakao T / Uber',
      body: '韩国常用叫车应用是 Kakao T（카카오 T）。Uber 在部分城市可以叫到车，有没有车以 App 当天显示为准。给司机看韩文地址，走官方上客点，并确认打表。夜间加价以计价器为准。',
      href: '/tips',
      link: '旅行攻略'
    },
    {
      title: '1330 旅游热线',
      body: '韩国旅游咨询热线 1330，VisitKorea 写明提供中文服务。在韩国拨 1330，境外可试 +82-2-1330。报警 112，急救和火警 119。',
      href: '/tips',
      link: '旅行攻略'
    }
  ];

  var attractions = [];
  var foods = [];
  var catalog = { cities: [], areas: [], routes: [] };
  var priceLegend = {};
  var byId = {};
  var token = 0;
  var rec = null;
  var recOn = false;
  var S = {
    city: 'seoul',
    area: 'gyeongbok',
    route: 'gyeongbok-bukchon',
    index: 0,
    sent: 0,
    mode: 'stopped',
    rate: 1,
    auto: true,
    playlist: [],
    tab: 'guide',
    lastSpeech: ''
  };

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function $(id) { return document.getElementById(id); }
  function clip(text, max) {
    var clean = String(text || '').replace(/\s+/g, ' ').trim();
    if (!clean || clean.length <= max) return clean;
    var cut = clean.slice(0, max);
    var p = Math.max(cut.lastIndexOf('。'), cut.lastIndexOf('！'), cut.lastIndexOf('？'));
    return p >= 24 ? cut.slice(0, p + 1) : cut;
  }
  function scriptOf(spot) {
    if (!spot) return '';
    var parts = ['这里是' + spot.name_zh + '，韩文是' + spot.name_ko + '。'];
    var desc = clip(spot.desc, 160);
    if (desc) parts.push(desc);
    if (spot.hours) parts.push('开放时间：' + clip(spot.hours, 120));
    if (spot.fee) parts.push('费用：' + clip(spot.fee, 80));
    if (spot.transport) parts.push('交通：' + clip(spot.transport, 120));
    if (spot.tips && spot.tips.length) parts.push('提示：' + clip(spot.tips[0], 100));
    return parts.join('');
  }
  function chunks(text) {
    var src = String(text || '');
    var parts = [];
    var buf = '';
    var i, ch;
    for (i = 0; i < src.length; i++) {
      ch = src.charAt(i);
      buf += ch;
      if (ch === '。' || ch === '！' || ch === '？') {
        if (buf.trim()) parts.push(buf.trim());
        buf = '';
      }
    }
    if (buf.trim()) parts.push(buf.trim());
    var out = [];
    parts.forEach(function (p) {
      if (p.length <= 80) out.push(p);
      else for (var n = 0; n < p.length; n += 80) out.push(p.slice(n, n + 80));
    });
    return out.length ? out : (src.trim() ? [src.trim()] : []);
  }
  function taxiOf(spot) {
    if (!spot || !spot.name_ko) return '';
    return String(spot.name_ko).trim() + ' 가 주세요';
  }
  function spotsByIds(ids) {
    return (ids || []).map(function (id) { return byId[id]; }).filter(Boolean);
  }
  function ttsSupported() {
    return typeof window.speechSynthesis !== 'undefined' && typeof window.SpeechSynthesisUtterance === 'function';
  }
  function micSupported() {
    return !!(window.SpeechRecognition || window.webkitSpeechRecognition);
  }
  function showBanner(id, text) {
    var el = $(id);
    if (!el) return;
    el.textContent = text;
    el.classList.add('show');
  }
  function rateValue() {
    return RATES.indexOf(S.rate) >= 0 ? S.rate : 1;
  }
  function pickVoice(lang) {
    var voices = [];
    try { voices = speechSynthesis.getVoices() || []; } catch (e) { voices = []; }
    var want = String(lang || '').toLowerCase();
    var i;
    for (i = 0; i < voices.length; i++) {
      if (String(voices[i].lang || '').toLowerCase() === want) return voices[i];
    }
    var pref = want.slice(0, 2);
    for (i = 0; i < voices.length; i++) {
      if (String(voices[i].lang || '').toLowerCase().indexOf(pref) === 0) return voices[i];
    }
    return null;
  }
  function halt() {
    token += 1;
    try { if (window.speechSynthesis) speechSynthesis.cancel(); } catch (e) {}
  }
  function speakParts(parts, hooks) {
    hooks = hooks || {};
    if (!ttsSupported()) { if (hooks.onfail) hooks.onfail('unsupported'); return; }
    try { speechSynthesis.cancel(); } catch (e) {}
    var my = ++token;
    var i = hooks.startIndex || 0;
    var retries = 0;
    function run() {
      if (my !== token) return;
      if (i >= parts.length) { if (hooks.onend) hooks.onend(); return; }
      if (hooks.onindex) hooks.onindex(i);
      var u = new SpeechSynthesisUtterance(parts[i]);
      u.lang = hooks.lang || 'zh-CN';
      u.rate = rateValue();
      var v = pickVoice(u.lang);
      if (v) u.voice = v;
      var settled = false;
      function finish() { settled = true; }
      u.onstart = finish;
      u.onend = function () {
        finish();
        if (my !== token) return;
        i += 1;
        run();
      };
      u.onerror = function (ev) {
        finish();
        if (my !== token) return;
        var code = (ev && ev.error) || '';
        if (code === 'interrupted' || code === 'canceled' || code === 'cancelled') return;
        if (!retries) { retries += 1; setTimeout(run, 80); return; }
        if (hooks.onfail) hooks.onfail(code || 'error');
      };
      try { speechSynthesis.speak(u); }
      catch (err) { if (hooks.onfail) hooks.onfail('throw'); return; }
      setTimeout(function () {
        if (my !== token || settled || retries) return;
        retries += 1;
        try { speechSynthesis.cancel(); } catch (e2) {}
        setTimeout(run, 40);
      }, 900);
    }
    run();
  }
  function speakSide(text, lang) {
    if (!text) return;
    if (!ttsSupported()) { showBanner('ttsNote', '当前浏览器不支持语音朗读。文字导览、韩语卡片和提问仍然可用。'); return; }
    if (S.mode === 'playing') S.mode = 'paused';
    renderPlayer();
    speakParts(chunks(text), {
      lang: lang,
      onfail: function () {
        showBanner('ttsNote', lang.indexOf('ko') === 0
          ? '韩语朗读没有开始。韩文原文仍在屏幕上。'
          : '朗读没有开始。可以看屏幕上的文字。');
      }
    });
  }

  function scoreName(q, name) {
    if (!name) return 0;
    if (q.indexOf(name) >= 0) return name.length + 10;
    var best = 0;
    var i, n, sub;
    for (i = 0; i < name.length; i++) {
      for (n = Math.min(12, name.length - i); n >= 2; n--) {
        sub = name.slice(i, i + n);
        if (q.indexOf(sub) >= 0 && n > best) best = n;
      }
    }
    return best;
  }
  function bestMatches(q, items) {
    var best = 0;
    var hits = [];
    items.forEach(function (it) {
      var s = Math.max(scoreName(q, it.name_zh), scoreName(q, it.name_ko));
      if (s > best) { best = s; hits = [it]; }
      else if (s === best && s > 0) hits.push(it);
    });
    return { score: best, hits: best >= 3 ? hits : [] };
  }
  function findArea(q) {
    var best = null;
    var bestLen = 0;
    (catalog.areas || []).forEach(function (a) {
      var names = [a.zh].concat(a.aliases || []);
      names.forEach(function (n) {
        if (n && q.indexOf(n) >= 0 && n.length > bestLen) {
          best = a;
          bestLen = n.length;
        }
      });
    });
    return best;
  }
  function findCity(q) {
    var best = null;
    var bestLen = 0;
    (catalog.cities || []).forEach(function (c) {
      var names = [c.zh].concat(c.aliases || []);
      names.forEach(function (n) {
        if (n && q.indexOf(n) >= 0 && n.length > bestLen) {
          best = c;
          bestLen = n.length;
        }
      });
    });
    return best;
  }
  function foodsForArea(area) {
    var id = area.food_area || area.nearby_food || '';
    if (!id) return [];
    return foods.filter(function (f) { return f.area_id === id; }).slice().sort(function (a, b) {
      return (b.pinned || 0) - (a.pinned || 0);
    });
  }
  function foodLines(f) {
    var lines = [f.name_zh + '，韩文 ' + f.name_ko + '。'];
    if (f.cuisine) lines.push(f.cuisine + '。');
    if (f.hours) lines.push('营业时间：' + f.hours);
    if (f.price && priceLegend[f.price]) lines.push('人均标注：' + priceLegend[f.price] + '。');
    else lines.push('资料里没有人均档，请以店内菜单为准。');
    if (f.address) lines.push('地址：' + f.address);
    if (f.transport) lines.push('交通：' + f.transport);
    if (f.tips && f.tips[0]) lines.push('提示：' + f.tips[0]);
    return lines;
  }
  function htmlLines(lines, extra) {
    return '<div class="ans"><p>' + lines.map(esc).join('<br>') + '</p>' + (extra || '') + '</div>';
  }
  function fieldOf(spot, kind) {
    if (kind === 'hours') {
      return spot.hours ? ('开放或营业时间：' + spot.hours) : '这条资料没有写开放时间，请以现场公示或韩国旅游咨询热线 1330 为准。';
    }
    if (kind === 'go') return spot.transport ? ('交通：' + spot.transport) : '这条资料没有写交通。';
    if (kind === 'tips') {
      return (spot.tips && spot.tips.length) ? ('提示：' + spot.tips.join('')) : '这条资料没有单独的提示。';
    }
    if (spot.fee) return '费用：' + spot.fee;
    if (spot.price && priceLegend[spot.price]) return '人均标注：' + priceLegend[spot.price] + '。请以店内菜单为准。';
    return '这条资料没有写门票或人均，请以现场公示为准。';
  }
  function intentKind(q) {
    if (/吃|餐|饭|美食|小吃|餐厅|咖啡/.test(q)) return 'food';
    if (/几点|开门|闭馆|打烊|营业|开放/.test(q)) return 'hours';
    if (/怎么去|怎么走|地铁|交通|公交|在哪|地址/.test(q)) return 'go';
    if (/提示|注意|建议/.test(q)) return 'tips';
    if (/门票|多少钱|费用|免费|人均|价格/.test(q)) return 'fee';
    if (/有哪些|哪些景点|逛什么|玩什么/.test(q)) return 'list';
    return '';
  }
  function answer(raw, ctx) {
    var q = String(raw || '').replace(/\s+/g, '');
    ctx = ctx || {};
    if (!q) {
      var empty = '请说或输入想问的，例如「景福宫开放时间」或「明洞附近吃什么」。';
      return { speech: empty, html: htmlLines([empty]) };
    }
    var kind = intentKind(q);
    var foodHit = bestMatches(q, foods);
    var attrHit = bestMatches(q, attractions);
    var area = findArea(q);
    var city = findCity(q);
    var ctxSpot = ctx.spotId ? byId[ctx.spotId] : null;
    var ctxArea = (catalog.areas || []).filter(function (a) { return a.id === ctx.areaId; })[0] || null;

    if (kind === 'food') {
      if (foodHit.hits.length === 1) {
        var one = foodHit.hits[0];
        var lines = foodLines(one);
        lines.push('营业和价格以店内当日公示为准。');
        return {
          speech: lines.join(''),
          html: htmlLines(lines, '<p><a href="/food#' + esc(one.id) + '">在美食页查看这家</a></p>')
        };
      }
      var useArea = area || (!findArea(q) && !foodHit.hits.length ? ctxArea : null);
      if (!area && /这家|这里|附近/.test(q)) useArea = ctxArea;
      if (area) useArea = area;
      if (useArea) {
        var list = foodsForArea(useArea);
        if (!list.length) {
          var none = useArea.zh + '的美食资料里还没有收录餐厅。可以换一个资料里有的商圈再问，例如明洞、弘大或江南。';
          return { speech: none, html: htmlLines([none]) };
        }
        var shown = list.slice(0, 4);
        var head = (useArea.nearby_note ? useArea.nearby_note : (useArea.zh + '的美食资料里有这些店。'));
        var speech = head + shown.map(function (f) {
          return f.name_zh + '，' + (f.cuisine || '菜式见资料') + (f.hours ? '。营业时间：' + f.hours : '');
        }).join('。') + '。营业和价格以店内当日公示为准。';
        if (list.length > shown.length) speech += '资料里还有 ' + (list.length - shown.length) + ' 家，可到美食页查看。';
        var html = '<div class="ans"><h3>' + esc(useArea.zh) + '</h3><p>' + esc(head) + '</p><ol>' +
          shown.map(function (f) {
            return '<li><b>' + esc(f.name_zh) + '</b> ' + esc(f.name_ko) +
              (f.cuisine ? ' · ' + esc(f.cuisine) : '') +
              (f.hours ? '<br>营业时间：' + esc(f.hours) : '') +
              (f.price && priceLegend[f.price] ? '<br>' + esc(priceLegend[f.price]) : '') +
              '<br><a href="/food#' + esc(f.id) + '">美食页</a></li>';
          }).join('') + '</ol><p>营业和价格以店内当日公示为准。</p></div>';
        return { speech: speech, html: html };
      }
      if (city) {
        var cf = foods.filter(function (f) { return f.city === city.id || f.city_zh === city.zh; });
        if (!cf.length) {
          var nf = city.zh + '的美食资料里还没有收录餐厅。';
          return { speech: nf, html: htmlLines([nf]) };
        }
        var top = cf.slice(0, 4);
        var cs = city.zh + '美食资料先说这 ' + top.length + ' 家：' + top.map(function (f) { return f.name_zh; }).join('、') + '。营业和价格以店内当日公示为准。';
        return { speech: cs, html: htmlLines([cs], '<p><a href="/food">打开美食页</a></p>') };
      }
      var askFood = '可以说商圈或店名，例如「明洞附近吃什么」。';
      return { speech: askFood, html: htmlLines([askFood]) };
    }

    function aboutSpot(spot, k) {
      var line = spot.name_zh + '。' + fieldOf(spot, k);
      var link = spot.area_id
        ? '<p><a href="/food#' + esc(spot.id) + '">在美食页查看</a></p>'
        : '<p><a href="/attractions">打开景点介绍</a></p>';
      if (spot.station && k === 'go') {
        link += '<p><a href="/?tab=sub&to=' + encodeURIComponent(spot.station) + '">用地铁查到这里</a></p>';
      }
      return { speech: line, html: htmlLines([line], link) };
    }

    if (kind === 'hours' || kind === 'go' || kind === 'tips' || kind === 'fee') {
      if (foodHit.hits.length === 1 && foodHit.score >= attrHit.score) return aboutSpot(foodHit.hits[0], kind);
      if (attrHit.hits.length === 1) return aboutSpot(attrHit.hits[0], kind);
      var many = attrHit.hits.length > 1 ? attrHit.hits : (area ? spotsByIds(area.ids) : []);
      if (!many.length && ctxSpot && /这家|这里|这个|开放时间|怎么去|提示|门票/.test(q)) many = [ctxSpot];
      if (many.length) {
        var take = many.slice(0, 4);
        var speech = take.map(function (s) { return s.name_zh + '：' + fieldOf(s, kind); }).join('');
        return { speech: speech, html: htmlLines(take.map(function (s) { return s.name_zh + '：' + fieldOf(s, kind); })) };
      }
      var need = '可以说景点名，例如「景福宫开放时间」或「南山首尔塔怎么去」。';
      return { speech: need, html: htmlLines([need]) };
    }

    if (kind === 'list') {
      var pool = area ? spotsByIds(area.ids) : [];
      var label = area ? area.zh : '';
      if (!pool.length && city) {
        pool = attractions.filter(function (a) { return a.city === city.id; });
        label = city.zh;
      }
      if (!pool.length && ctx.cityId) {
        pool = attractions.filter(function (a) { return a.city === ctx.cityId; });
        label = ((catalog.cities || []).filter(function (c) { return c.id === ctx.cityId; })[0] || {}).zh || '';
      }
      if (pool.length) {
        var names = pool.slice(0, 8).map(function (s) { return s.name_zh; });
        var ls = label + '资料里有这些景点：' + names.join('、') + (pool.length > names.length ? '等，共 ' + pool.length + ' 处。' : '。');
        return { speech: ls, html: htmlLines([ls]) };
      }
    }

    if (attrHit.hits.length === 1) {
      var sp = scriptOf(attrHit.hits[0]);
      return { speech: sp, html: htmlLines([sp]) };
    }
    if (foodHit.hits.length === 1) {
      var fl = foodLines(foodHit.hits[0]);
      return { speech: fl.join(''), html: htmlLines(fl) };
    }
    var fallback = '资料里没有对上这句话。可以问景福宫开放时间、明洞附近吃什么，或点下面的快捷问题。';
    return { speech: fallback, html: htmlLines([fallback]) };
  }

  function currentSpot() { return S.playlist[S.index] || null; }
  function currentCtx() {
    var spot = currentSpot();
    return { spotId: spot && spot.id, areaId: S.area, cityId: S.city };
  }
  function routesForCity() {
    return (catalog.routes || []).filter(function (r) { return r.city === S.city; });
  }
  function areasForCity() {
    return (catalog.areas || []).filter(function (a) { return a.city === S.city; });
  }
  function rebuild() {
    var route = (catalog.routes || []).filter(function (r) { return r.id === S.route; })[0];
    if (route && route.city === S.city) {
      S.playlist = spotsByIds(route.ids);
      return;
    }
    var area = (catalog.areas || []).filter(function (a) { return a.id === S.area && a.city === S.city; })[0];
    if (area) {
      S.playlist = spotsByIds(area.ids);
      return;
    }
    S.playlist = attractions.filter(function (a) { return a.city === S.city; });
  }
  function syncUrl() {
    try {
      var u = new URL(location.href);
      u.searchParams.set('city', S.city);
      if (S.route) { u.searchParams.set('route', S.route); u.searchParams.delete('area'); }
      else {
        u.searchParams.delete('route');
        if (S.area && S.area !== 'all') u.searchParams.set('area', S.area);
        else u.searchParams.delete('area');
      }
      var spot = currentSpot();
      if (spot) u.searchParams.set('spot', spot.id);
      else u.searchParams.delete('spot');
      history.replaceState(null, '', u);
    } catch (e) {}
  }
  function setStatus(text) {
    var el = $('vgStatus');
    if (el) el.textContent = text || '';
  }
  function chipTexts() {
    var spot = currentSpot();
    var area = (catalog.areas || []).filter(function (a) { return a.id === S.area; })[0];
    var name = spot ? spot.name_zh : '景福宫';
    var zone = area ? area.zh : '明洞';
    return [name + '开放时间', name + '怎么去', name + '有什么提示', name + '门票', zone + '附近吃什么'];
  }

  function renderRates() {
    var box = $('vgRates');
    if (!box) return;
    box.innerHTML = '<span>语速</span>' + RATES.map(function (r) {
      var label = (r === 1 ? '1x' : String(r) + 'x');
      return '<button type="button" data-rate="' + r + '" class="' + (S.rate === r ? 'on' : '') + '" aria-pressed="' + (S.rate === r ? 'true' : 'false') + '">' + label + '</button>';
    }).join('');
  }
  function renderFilters() {
    $('vgCities').innerHTML = (catalog.cities || []).map(function (c) {
      return '<button type="button" data-city="' + esc(c.id) + '" class="' + (S.city === c.id ? 'on' : '') + '">' + esc(c.zh) + '</button>';
    }).join('');
    var areas = [{ id: 'all', zh: '全部' }].concat(areasForCity());
    $('vgAreas').innerHTML = areas.map(function (a) {
      var on = (!S.route && (S.area === a.id || (a.id === 'all' && S.area === 'all')));
      return '<button type="button" data-area="' + esc(a.id) + '" class="' + (on ? 'on' : '') + '">' + esc(a.zh) + '</button>';
    }).join('');
    var routes = routesForCity();
    $('vgRoutes').innerHTML = routes.map(function (r) {
      return '<button type="button" data-route="' + esc(r.id) + '" class="' + (S.route === r.id ? 'on' : '') + '"><b>' + esc(r.zh) + '</b>' + esc(r.note || '') + '</button>';
    }).join('') || '<p class="note">这个城市下面用「全部」听资料里的景点。</p>';
  }
  function renderPlayer() {
    var spot = currentSpot();
    var box = $('vgNow');
    if (!box) return;
    if (!spot) {
      box.innerHTML = '<p class="empty">这个范围在景点资料里没有条目。</p>';
      return;
    }
    var route = (catalog.routes || []).filter(function (r) { return r.id === S.route; })[0];
    var parts = chunks(scriptOf(spot));
    var sent = Math.min(S.sent, Math.max(0, parts.length - 1));
    var kicker = route ? route.zh : ((catalog.cities || []).filter(function (c) { return c.id === S.city; })[0] || {}).zh || '';
    var taxi = taxiOf(spot);
    var status = S.mode === 'playing' ? '正在朗读' : (S.mode === 'paused' ? '已暂停' : '未播放');
    box.innerHTML =
      '<div class="kicker">' + esc(kicker) + '</div>' +
      '<h1 id="vgName">' + esc(spot.name_zh) + '</h1>' +
      '<p class="ko" lang="ko">' + esc(spot.name_ko) + '</p>' +
      '<p class="pos" id="vgPos">第 ' + (S.index + 1) + ' / ' + S.playlist.length + ' 站 · 第 ' + (sent + 1) + ' / ' + parts.length + ' 句</p>' +
      '<p class="status" id="vgStatus" aria-live="polite">' + status + '</p>' +
      '<div class="ctrls">' +
        '<button type="button" id="btnPrev"' + (S.index <= 0 ? ' disabled' : '') + '>上一站</button>' +
        '<button type="button" class="primary" id="btnPlay" aria-pressed="' + (S.mode === 'playing' ? 'true' : 'false') + '">播放</button>' +
        '<button type="button" id="btnPause" aria-pressed="' + (S.mode === 'paused' ? 'true' : 'false') + '"' + (S.mode !== 'playing' ? ' disabled' : '') + '>暂停</button>' +
        '<button type="button" id="btnStop"' + (S.mode === 'stopped' ? ' disabled' : '') + '>停止</button>' +
        '<button type="button" id="btnNext"' + (S.index >= S.playlist.length - 1 ? ' disabled' : '') + '>下一站</button>' +
      '</div>' +
      '<label class="auto"><input type="checkbox" id="vgAuto"' + (S.auto ? ' checked' : '') + '>连播</label>' +
      '<button type="button" class="taxi" id="btnTaxi"><b>韩语叫车，点一下朗读</b><strong lang="ko">' + esc(taxi) + '</strong></button>' +
      '<p class="script" id="vgScript">' + esc(scriptOf(spot)) + '</p>' +
      '<details class="full" id="vgFull"><summary>查看资料原文</summary>' + fullHtml(spot) + '</details>';
    box.dataset.mode = S.mode;
    box.dataset.spot = spot.id;
  }
  function fullHtml(spot) {
    var html = '';
    if (spot.desc) html += '<p>' + esc(spot.desc) + '</p>';
    if (spot.hours) html += '<h3>开放时间</h3><p>' + esc(spot.hours) + '</p>';
    if (spot.fee) html += '<h3>费用</h3><p>' + esc(spot.fee) + '</p>';
    if (spot.transport) html += '<h3>交通</h3><p>' + esc(spot.transport) + '</p>';
    if (spot.tips && spot.tips.length) {
      html += '<h3>提示</h3><ul>' + spot.tips.map(function (t) { return '<li>' + esc(t) + '</li>'; }).join('') + '</ul>';
    }
    if (spot.station) {
      html += '<p><a href="/?tab=sub&to=' + encodeURIComponent(spot.station) + '">用地铁查到这里</a></p>';
    }
    html += '<p><a href="/attractions">打开景点介绍</a></p>';
    return html;
  }
  function renderList() {
    var box = $('vgList');
    if (!box) return;
    if (!S.playlist.length) { box.innerHTML = ''; return; }
    box.innerHTML = S.playlist.map(function (s, i) {
      return '<button type="button" data-spot="' + i + '" class="' + (i === S.index ? 'on' : '') + '"><span class="n">' + (i + 1) + '</span><span><b>' + esc(s.name_zh) + '</b><small>' + esc(s.name_ko) + '</small></span></button>';
    }).join('');
  }
  function renderChips() {
    var box = $('vgChips');
    if (!box) return;
    box.innerHTML = chipTexts().map(function (t) {
      return '<button type="button" data-chip="' + esc(t) + '">' + esc(t) + '</button>';
    }).join('');
  }
  function renderPhrases() {
    var box = $('vgPhrases');
    var html = '';
    var last = '';
    PHRASES.forEach(function (p, i) {
      if (p.cat !== last) { html += '<h2 class="ph-cat">' + esc(p.cat) + '</h2>'; last = p.cat; }
      html += '<button type="button" class="phrase" data-ko="' + esc(p.ko) + '" data-pi="' + i + '">' +
        '<span class="tx"><span class="ko" lang="ko">' + esc(p.ko) + '</span><span class="zh">' + esc(p.zh) + '</span><span class="roman">' + esc(p.roman) + '</span></span>' +
        '<span class="go">朗读</span></button>';
    });
    box.innerHTML = html;
  }
  function renderTips() {
    $('vgTips').innerHTML = TIPS.map(function (t, i) {
      return '<article class="tipcard"><h2>' + esc(t.title) + '</h2><p>' + esc(t.body) + '</p><div class="row">' +
        '<button type="button" data-tip="' + i + '">朗读</button>' +
        '<a class="more" href="' + esc(t.href) + '">' + esc(t.link) + '</a></div></article>';
    }).join('') + '<p class="disc">交通卡、退税和 1330 摘自本站支付页、退税页和旅行攻略里已核对的说明。叫车应用是否有车，以当天 App 显示为准。</p>';
  }
  function renderGuide() {
    renderFilters();
    renderPlayer();
    renderList();
    renderChips();
    var disc = $('vgDisc');
    if (disc && window.VG && window.VG.disclaimer) disc.textContent = window.VG.disclaimer;
  }

  function selectRoute(id, spotId) {
    var route = (catalog.routes || []).filter(function (r) { return r.id === id; })[0];
    if (!route) return;
    halt();
    S.mode = 'stopped';
    S.city = route.city;
    S.area = route.area;
    S.route = route.id;
    S.sent = 0;
    rebuild();
    S.index = 0;
    if (spotId) {
      var at = S.playlist.findIndex(function (s) { return s.id === spotId; });
      if (at >= 0) S.index = at;
    }
    syncUrl();
    renderGuide();
  }
  function selectCity(id) {
    S.city = id;
    var routes = routesForCity();
    if (routes.length) selectRoute(routes[0].id);
    else {
      halt();
      S.mode = 'stopped';
      S.route = '';
      S.area = 'all';
      S.index = 0;
      S.sent = 0;
      rebuild();
      syncUrl();
      renderGuide();
    }
  }
  function selectArea(id) {
    halt();
    S.mode = 'stopped';
    S.route = '';
    S.area = id;
    S.index = 0;
    S.sent = 0;
    rebuild();
    syncUrl();
    renderGuide();
  }
  function playFrom(i) {
    var spot = currentSpot();
    if (!spot) return;
    if (!ttsSupported()) {
      showBanner('ttsNote', '当前浏览器不支持语音朗读。文字导览、韩语卡片和提问仍然可用。');
      return;
    }
    var parts = chunks(scriptOf(spot));
    if (!parts.length) return;
    S.sent = Math.max(0, Math.min(i, parts.length - 1));
    S.mode = 'playing';
    renderPlayer();
    speakParts(parts, {
      lang: 'zh-CN',
      startIndex: S.sent,
      onindex: function (n) { S.sent = n; var pos = $('vgPos'); if (pos) pos.textContent = '第 ' + (S.index + 1) + ' / ' + S.playlist.length + ' 站 · 第 ' + (n + 1) + ' / ' + parts.length + ' 句'; },
      onend: function () {
        if (S.mode !== 'playing') return;
        if (S.auto && S.index < S.playlist.length - 1) {
          S.index += 1;
          S.sent = 0;
          syncUrl();
          renderList();
          renderChips();
          playFrom(0);
        } else {
          S.mode = 'stopped';
          S.sent = 0;
          renderPlayer();
          if (S.auto) setStatus('这条已经听完。');
        }
      },
      onfail: function () {
        S.mode = 'stopped';
        showBanner('ttsNote', '朗读没有开始。可以看屏幕上的文字讲解。');
        renderPlayer();
      }
    });
  }
  function stepSpot(d) {
    var n = S.index + d;
    if (n < 0 || n >= S.playlist.length) return;
    var was = S.mode === 'playing';
    halt();
    S.index = n;
    S.sent = 0;
    S.mode = 'stopped';
    syncUrl();
    renderPlayer();
    renderList();
    renderChips();
    if (was) playFrom(0);
  }
  function jumpSpot(i) {
    if (i < 0 || i >= S.playlist.length) return;
    var was = S.mode === 'playing';
    halt();
    S.index = i;
    S.sent = 0;
    S.mode = 'stopped';
    syncUrl();
    renderPlayer();
    renderList();
    renderChips();
    if (was) playFrom(0);
  }
  function submitAsk(text, fromVoice) {
    var q = String(text || '').trim();
    var input = $('vgAsk');
    if (input && text) input.value = q;
    var res = answer(q, currentCtx());
    S.lastSpeech = res.speech;
    $('vgAnswer').innerHTML = res.html;
    $('btnSpeakAnswer').hidden = false;
    if (fromVoice) speakSide(res.speech, 'zh-CN');
  }
  function showTab(name) {
    S.tab = name;
    ['guide', 'ask', 'ko', 'tips'].forEach(function (t) {
      var panel = $('panel' + t.charAt(0).toUpperCase() + t.slice(1));
      var btn = $('tab' + t.charAt(0).toUpperCase() + t.slice(1));
      if (panel) panel.hidden = t !== name;
      if (btn) {
        btn.classList.toggle('on', t === name);
        btn.setAttribute('aria-selected', t === name ? 'true' : 'false');
      }
    });
  }
  function updateMic() {
    var b = $('btnMic');
    if (!b) return;
    b.classList.toggle('on', recOn);
    b.setAttribute('aria-pressed', recOn ? 'true' : 'false');
    b.textContent = recOn ? '停' : '语音';
  }
  function toggleMic() {
    var SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) {
      showBanner('micNote', '这部浏览器不能语音提问，请打字或点下面的快捷问题。');
      return;
    }
    if (recOn && rec) { try { rec.stop(); } catch (e) {} return; }
    try { rec = new SR(); }
    catch (e) {
      showBanner('micNote', '麦克风暂时不可用，请打字或点下面的快捷问题。');
      return;
    }
    rec.lang = 'zh-CN';
    rec.interimResults = true;
    rec.continuous = false;
    rec.onresult = function (ev) {
      var text = '';
      var fin = false;
      var res = ev.results || [];
      var start = ev.resultIndex || 0;
      for (var i = start; i < res.length; i++) {
        text += (res[i][0] && res[i][0].transcript) || '';
        if (res[i].isFinal) fin = true;
      }
      var input = $('vgAsk');
      if (input) input.value = text;
      if (fin && text.trim()) submitAsk(text, true);
    };
    rec.onerror = function (ev) {
      recOn = false;
      updateMic();
      var code = ev && ev.error;
      if (code === 'not-allowed' || code === 'service-not-allowed') {
        showBanner('micNote', '麦克风权限未打开，请打字或点下面的快捷问题。');
      } else if (code && code !== 'no-speech' && code !== 'aborted') {
        showBanner('micNote', '没有听清，请再说一次，或改用文字和快捷问题。');
      }
    };
    rec.onend = function () { recOn = false; updateMic(); };
    try {
      rec.start();
      recOn = true;
      updateMic();
    } catch (e2) {
      showBanner('micNote', '麦克风暂时不可用，请打字或点下面的快捷问题。');
    }
  }

  function bootQuery() {
    var q = new URLSearchParams(location.search);
    var city = q.get('city');
    var route = q.get('route');
    var area = q.get('area');
    var spot = q.get('spot');
    if (city && (catalog.cities || []).some(function (c) { return c.id === city; })) S.city = city;
    if (route && (catalog.routes || []).some(function (r) { return r.id === route; })) {
      selectRoute(route, spot);
      return;
    }
    if (area === 'all' || (catalog.areas || []).some(function (a) { return a.id === area && a.city === S.city; })) {
      S.route = '';
      S.area = area;
      rebuild();
      if (spot) {
        var at = S.playlist.findIndex(function (s) { return s.id === spot; });
        if (at >= 0) S.index = at;
      }
      renderGuide();
      syncUrl();
      return;
    }
    var first = routesForCity()[0];
    if (first) selectRoute(first.id, spot);
    else {
      S.area = 'all';
      rebuild();
      renderGuide();
    }
  }

  function onClick(ev) {
    var t = ev.target.closest('button');
    if (!t || !t.closest('#vgApp')) return;
    if (t.dataset.city) { selectCity(t.dataset.city); return; }
    if (t.dataset.area) { selectArea(t.dataset.area); return; }
    if (t.dataset.route) { selectRoute(t.dataset.route); return; }
    if (t.dataset.rate) {
      var r = Number(t.dataset.rate);
      if (RATES.indexOf(r) < 0) return;
      S.rate = r;
      try { sessionStorage.setItem('lh_vg_rate', String(r)); } catch (e) {}
      renderRates();
      if (S.mode === 'playing') playFrom(S.sent);
      return;
    }
    if (t.dataset.spot != null && t.dataset.spot !== '') { jumpSpot(Number(t.dataset.spot)); return; }
    if (t.dataset.chip) { submitAsk(t.dataset.chip, false); showTab('ask'); return; }
    if (t.dataset.ko) {
      document.querySelectorAll('.phrase.on').forEach(function (el) { el.classList.remove('on'); });
      t.classList.add('on');
      speakSide(t.dataset.ko, 'ko-KR');
      return;
    }
    if (t.dataset.tip != null && t.dataset.tip !== '') {
      var tip = TIPS[Number(t.dataset.tip)];
      if (tip) speakSide(tip.title + '。' + tip.body, 'zh-CN');
      return;
    }
    if (t.id === 'btnPlay') {
      if (S.mode === 'paused') playFrom(S.sent);
      else if (S.mode === 'playing') playFrom(S.sent);
      else playFrom(0);
      return;
    }
    if (t.id === 'btnPause') {
      if (S.mode !== 'playing') return;
      S.mode = 'paused';
      halt();
      renderPlayer();
      return;
    }
    if (t.id === 'btnStop') {
      S.mode = 'stopped';
      S.sent = 0;
      halt();
      renderPlayer();
      return;
    }
    if (t.id === 'btnPrev') { stepSpot(-1); return; }
    if (t.id === 'btnNext') { stepSpot(1); return; }
    if (t.id === 'btnTaxi') { var spot = currentSpot(); if (spot) speakSide(taxiOf(spot), 'ko-KR'); return; }
    if (t.id === 'btnAsk') { submitAsk(($('vgAsk') || {}).value || '', false); return; }
    if (t.id === 'btnMic') { toggleMic(); return; }
    if (t.id === 'btnSpeakAnswer') { if (S.lastSpeech) speakSide(S.lastSpeech, 'zh-CN'); return; }
    if (t.id === 'tabGuide' || t.id === 'tabAsk' || t.id === 'tabKo' || t.id === 'tabTips') {
      showTab({ tabGuide: 'guide', tabAsk: 'ask', tabKo: 'ko', tabTips: 'tips' }[t.id]);
    }
  }

  window.VG = {
    ready: false,
    answer: answer,
    scriptOf: scriptOf,
    taxiOf: taxiOf,
    chunks: chunks,
    phrases: PHRASES,
    tips: TIPS,
    state: function () {
      return {
        city: S.city,
        area: S.area,
        route: S.route,
        index: S.index,
        sent: S.sent,
        mode: S.mode,
        rate: S.rate,
        auto: S.auto,
        playlist: S.playlist.map(function (s) { return s.id; })
      };
    }
  };

  function start(attrDoc, foodDoc, routes) {
    attractions = attrDoc.items || [];
    foods = foodDoc.items || [];
    catalog = routes;
    byId = {};
    attractions.forEach(function (a) { byId[a.id] = a; });
    (foodDoc.price_legend || []).forEach(function (p) { priceLegend[p.id] = p.zh; });
    window.VG.disclaimer = attrDoc.disclaimer || '';
    try {
      var saved = sessionStorage.getItem('lh_vg_rate');
      if (saved && RATES.indexOf(Number(saved)) >= 0) S.rate = Number(saved);
      var auto = sessionStorage.getItem('lh_vg_auto');
      if (auto === '0') S.auto = false;
      if (auto === '1') S.auto = true;
    } catch (e) {}
    if (!ttsSupported()) showBanner('ttsNote', '当前浏览器不支持语音朗读。文字导览、韩语卡片和提问仍然可用。');
    else {
      try { speechSynthesis.getVoices(); } catch (e2) {}
      try {
        speechSynthesis.addEventListener('voiceschanged', function () {
          try { speechSynthesis.getVoices(); } catch (e3) {}
        });
      } catch (e4) {}
    }
    var micBtn = $('btnMic');
    if (!micSupported()) {
      if (micBtn) micBtn.hidden = true;
      showBanner('micNote', '这部浏览器不能语音提问，请打字或点下面的快捷问题。');
    }
    renderRates();
    renderPhrases();
    renderTips();
    bootQuery();
    window.VG.ready = true;
    document.body.dataset.vgReady = '1';
  }

  document.getElementById('vgApp').addEventListener('click', onClick);
  document.getElementById('vgApp').addEventListener('change', function (ev) {
    if (ev.target && ev.target.id === 'vgAuto') {
      S.auto = !!ev.target.checked;
      try { sessionStorage.setItem('lh_vg_auto', S.auto ? '1' : '0'); } catch (e) {}
    }
  });
  var ask = $('vgAsk');
  if (ask) {
    ask.addEventListener('keydown', function (ev) {
      if (ev.key === 'Enter') { ev.preventDefault(); submitAsk(ask.value, false); }
    });
  }

  Promise.all([
    fetch('/static/attractions.json').then(function (r) { if (!r.ok) throw new Error('attr'); return r.json(); }),
    fetch('/static/food.json').then(function (r) { if (!r.ok) throw new Error('food'); return r.json(); }),
    fetch('/static/voice-routes.json').then(function (r) { if (!r.ok) throw new Error('routes'); return r.json(); })
  ]).then(function (all) {
    start(all[0], all[1], all[2]);
  }).catch(function () {
    var boot = $('vgBoot');
    if (boot) boot.textContent = '景点资料没有载入，请检查网络后刷新。';
  });
})();
