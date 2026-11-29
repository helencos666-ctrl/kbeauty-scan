/* 商家页中/韩对照：只替换标签文字，不改版面。顾客页不要引入本文件。 */
(function (global) {
  var KEY = "lvhan-merchant-lang";
  var lang = "zh";
  try { lang = localStorage.getItem(KEY) || "zh"; } catch (e) {}
  if (lang !== "ko") lang = "zh";

  var I18N = {
    lang: { zh: "中文", ko: "한국어" },
    backMe: { zh: "← 我的", ko: "← 마이페이지" },
    backShops: { zh: "← 商家服务", ko: "← 상점" },
    signupTitle: { zh: "商家/服务商入驻", ko: "입점 신청" },
    signupSub: { zh: "提交资料 → 平台审核 → 通过后在对应分类展示，访客通过站内咨询联系", ko: "제출 → 심사 → 분류에 게시, 방문객은 사이트 내 상담" },
    seeGuide: { zh: "先看入驻教程（3 步）", ko: "입점 안내 먼저 보기" },
    seeExamples: { zh: "看示范案例", ko: "예시 보기" },
    catsTitle: { zh: "可入驻的服务", ko: "가능한 업종" },
    notAccept: { zh: "不接受：", ko: "받지 않음:" },
    applyTitle: { zh: "入驻申请", ko: "입점 신청서" },
    cat: { zh: "服务类别", ko: "업종" },
    nameZh: { zh: "店名/服务名称（中文）", ko: "상호명(중국어)" },
    nameKo: { zh: "韩文店名（选填）", ko: "한국어 상호(선택)" },
    area: { zh: "区域", ko: "지역" },
    addr: { zh: "地址", ko: "주소" },
    services: { zh: "서비스 내용", ko: "서비스" },
    price: { zh: "价格", ko: "가격" },
    hours: { zh: "营业时间（选填）", ko: "영업시간(선택)" },
    contact: { zh: "联系方式（加密保存，仅管理员审核时可见）", ko: "연락처(암호화, 관리자만 열람)" },
    contactName: { zh: "联系人", ko: "담당자" },
    phone: { zh: "电话", ko: "전화" },
    email: { zh: "邮箱", ko: "이메일" },
    photos: { zh: "店铺展示照片（最多 6 张，选填）", ko: "사진(최대 6장, 선택)" },
    termsTitle: { zh: "入驻须知", ko: "입점 안내" },
    submit: { zh: "提交申请", ko: "신청하기" },
    submitting: { zh: "提交中…", ko: "제출 중…" },
    agreeFirst: { zh: "请先勾选同意入驻须知", ko: "입점 안내에 동의해 주세요" },
    contactNeed: { zh: "电话、邮箱、KakaoTalk ID 至少填一项", ko: "전화·이메일·카카오톡 중 하나 이상" },
    photoMax: { zh: "最多上传 6 张照片，已自动保留前 6 张", ko: "사진은 최대 6장입니다" },
    guideTitle: { zh: "商家入驻教程", ko: "입점 안내" },
    guideSub: { zh: "按下面 4 步做就行，不会填可以先看示范案例。", ko: "아래 4단계만 따라 하시면 됩니다. 작성법이 어려우면 예시를 먼저 보세요." },
    guide1: { zh: "准备这些资料", ko: "자료 준비" },
    guide2: { zh: "先看示范案例", ko: "예시 보기" },
    guide3: { zh: "填写并提交申请", ko: "신청서 작성" },
    guide4: { zh: "提交后发布服务，等待审核", ko: "등록 후 심사 대기" },
    goApply: { zh: "填写入驻申请", ko: "입점 신청하기" },
    goExamples: { zh: "去商家页看各分类示范", ko: "카테고리 예시 보기" },
    startTitle: { zh: "我是商家 · 入驻并发布服务", ko: "사장님 · 입점하고 등록하기" },
    startSub: { zh: "正在为你打开对应入口…", ko: "해당 페이지로 이동 중…" },
    loading: { zh: "加载中…", ko: "불러오는 중…" },
    manageTitle: { zh: "管理我的店铺", ko: "가게 관리" },
    manageSub: { zh: "本月活动 · 价目表 · 본월折扣（到期自动下架）", ko: "이달 이벤트 · 가격표 · 할인(종료 시 자동 내림)" },
    viewShop: { zh: "👀 查看店铺页（访客看到的样子）", ko: "👀 손님 화면 보기" },
    adsLink: { zh: "广告/요금", ko: "광고/요금" },
    bookingsLink: { zh: "待确认预约", ko: "예약 확인" },
    coupons: { zh: "优惠券", ko: "쿠폰" },
    info: { zh: "店铺信息", ko: "가게 정보" },
    cnService: { zh: "中文服务", ko: "중국어 서비스" },
    pay: { zh: "支付方式（可多选）", ko: "결제 수단(복수 가능)" },
    priceMode: { zh: "价目展示方式", ko: "가격 표시" },
    transit: { zh: "怎么走（交通说明，选填）", ko: "오시는 길(선택)" },
    highlights: { zh: "特色标签（每行一个，最多 4 个，只写可核实的事实）", ko: "특징 태그(한 줄에 하나, 최대 4개)" },
    theme: { zh: "店铺主题色", ko: "테마 색" },
    saveInfo: { zh: "保存店铺信息", ko: "가게 정보 저장" },
    saved: { zh: "已保存", ko: "저장됨" },
    mode: { zh: "维护方式", ko: "관리 방식" },
    audit: { zh: "修改记录", ko: "수정 기록" },
    doctors: { zh: "医生团队", ko: "의사 소개" },
    acts: { zh: "本月活动", ko: "이달 이벤트" },
    newAct: { zh: "发布新活动", ko: "새 이벤트" },
    actTitle: { zh: "活动标题（必填，40 字内）", ko: "이벤트 제목(필수, 40자)" },
    startDate: { zh: "开始日期", ko: "시작일" },
    endDate: { zh: "结束日期", ko: "종료일" },
    actDetail: { zh: "活动内容", ko: "이벤트 내용" },
    actCond: { zh: "参与条件", ko: "참여 조건" },
    publishAct: { zh: "发布活动", ko: "이벤트 등록" },
    menu: { zh: "菜单 / 价目表", ko: "메뉴/가격표" },
    addItem: { zh: "添加菜品 / 项目", ko: "메뉴/항목 추가" },
    itemName: { zh: "菜名 / 项目", ko: "메뉴/항목" },
    priceKrw: { zh: "价格（韩元）", ko: "가격(원)" },
    note: { zh: "备注（选填）", ko: "메모(선택)" },
    validTo: { zh: "价格有效至（选填）", ko: "유효 기간(선택)" },
    add: { zh: "添加", ko: "추가" },
    discount: { zh: "本月折扣", ko: "이달 할인" },
    addDisc: { zh: "添加折扣项目", ko: "할인 항목 추가" },
    projName: { zh: "项目名称", ko: "항목명" },
    orig: { zh: "原价（韩元）", ko: "정가(원)" },
    promo: { zh: "活动价（韩元）", ko: "할인가(원)" },
    month: { zh: "适用月份", ko: "적용 월" },
    addDiscBtn: { zh: "添加折扣", ko: "할인 추가" },
    hide: { zh: "下架", ko: "내리기" },
    show: { zh: "恢复", ko: "다시 보이기" },
    showAct: { zh: "恢复展示", ko: "다시 보이기" },
    photoOn: { zh: "有照片", ko: "사진 있음" },
    photoOff: { zh: "未传照片", ko: "사진 없음" },
    chgPhoto: { zh: "换照片", ko: "사진 변경" },
    upPhoto: { zh: "传照片", ko: "사진 올리기" },
    hidden: { zh: "已隐藏", ko: "숨김" },
    edit: { zh: "编辑", ko: "수정" },
    up: { zh: "上移", ko: "위로" },
    addDoc: { zh: "添加医生", ko: "의사 추가" },
    docName: { zh: "姓名（必填）", ko: "이름(필수)" },
    docTitle: { zh: "职称", ko: "직함" },
    docSpec: { zh: "擅长项目（用顿号分隔）", ko: "진료 분야(쉼표로 구분)" },
    docBio: { zh: "介绍（履历、学会、执业年限等可核实的信息）", ko: "소개(확인 가능한 경력만)" },
    docConsent: { zh: "授权说明（必填）", ko: "공개 동의(필수)" },
    saveDoc: { zh: "保存医生", ko: "의사 저장" },
    loginMerch: { zh: "登录商家账号", ko: "사장님 로그인" },
    zhLabel: { zh: "中文（顾客页）", ko: "중국어(고객 페이지)" },
    zhHint: { zh: "可改后再保存", ko: "저장 전 수정 가능" },
    zhNeed: { zh: "请填写中文，顾客页会显示这段", ko: "고객 페이지용 중국어를 적어 주세요" },
    adsTitle: { zh: "广告与收费", ko: "광고/요금" },
    adsFree: { zh: "现在入驻免费", ko: "지금 입점 무료" },
    adsMonthly: { zh: "月费", ko: "월 이용료" },
    adsBanner: { zh: "滚屏广告", ko: "롤링 배너 광고" },
    adsPending: { zh: "추후 안내 예정", ko: "추후 안내 예정" },
    adsNote: { zh: "价格确定后会在这里更新，不会自动扣费。", ko: "요금이 정해지면 여기에 안내하며, 자동 결제하지 않습니다." },
    bookTitle: { zh: "预约确认", ko: "예약 확인" },
    bookEmpty: { zh: "暂时没有待确认的预约。", ko: "확인할 예약이 없습니다." },
    bookConfirm: { zh: "确认", ko: "확인" },
    bookDecline: { zh: "无法接待", ko: "거절" },
    bookNotReady: { zh: "预约功能会随咨询一起开放。", ko: "예약은 상담 기능과 함께 열립니다." },
    onGoing: { zh: "进行中", ko: "진행 중" },
    expired: { zh: "已结束", ko: "종료" },
    cond: { zh: "条件", ko: "조건" },
    origPrice: { zh: "原价", ko: "정가" },
    promoPrice: { zh: "活动价", ko: "할인가" },
    until: { zh: "有效至", ko: "유효 기간" }
  };

  /* typo fix: manageSub used mixed chars; set properly below via assignment after object if needed */

  function t(key) {
    var row = I18N[key];
    if (!row) return key;
    return (lang === "ko" ? row.ko : row.zh) || row.zh || key;
  }

  function apply(root) {
    root = root || document;
    document.documentElement.lang = lang === "ko" ? "ko" : "zh-CN";
    root.querySelectorAll("[data-i18n]").forEach(function (el) {
      var k = el.getAttribute("data-i18n");
      var attr = el.getAttribute("data-i18n-attr");
      if (attr) el.setAttribute(attr, t(k));
      else el.textContent = t(k);
    });
    root.querySelectorAll("[data-zh][data-ko]").forEach(function (el) {
      el.textContent = lang === "ko" ? el.getAttribute("data-ko") : el.getAttribute("data-zh");
    });
    root.querySelectorAll("[data-ph-zh][data-ph-ko]").forEach(function (el) {
      el.setAttribute("placeholder", lang === "ko" ? el.getAttribute("data-ph-ko") : el.getAttribute("data-ph-zh"));
    });
    root.querySelectorAll(".ko-hint").forEach(function (el) {
      el.style.display = lang === "ko" ? "none" : "";
    });
    document.querySelectorAll(".lang-switch [data-lang]").forEach(function (b) {
      b.classList.toggle("on", b.getAttribute("data-lang") === lang);
    });
  }

  function setLang(l) {
    lang = l === "ko" ? "ko" : "zh";
    try { localStorage.setItem(KEY, lang); } catch (e) {}
    apply();
    document.dispatchEvent(new CustomEvent("merchant-lang", { detail: lang }));
  }

  function switchHtml() {
    return '<div class="lang-switch" role="group" aria-label="语言">' +
      '<button type="button" data-lang="zh">中文</button>' +
      '<button type="button" data-lang="ko">한국어</button></div>';
  }

  function mountSwitch(header) {
    header = header || document.querySelector("header");
    if (!header || header.querySelector(".lang-switch")) return;
    header.classList.add("has-lang-switch");
    header.insertAdjacentHTML("afterbegin", switchHtml());
    header.querySelectorAll(".lang-switch [data-lang]").forEach(function (b) {
      b.onclick = function () { setLang(b.getAttribute("data-lang")); };
    });
    apply();
  }

  var HANGUL = /[\uac00-\ud7a3]/;
  function zhOr(id) {
    var p = document.querySelector('input[data-zh-for="' + id + '"]');
    if (p && p.value.trim()) return p.value.trim();
    var el = document.getElementById(id);
    return el ? el.value : "";
  }

  function bindTranslate(input) {
    if (!input || !input.id || input.getAttribute("data-no-zh") === "1") return;
    var timer = null;
    function run() {
      var v = (input.value || "").trim();
      var box = input.parentNode && input.parentNode.querySelector('.zh-preview[data-for="' + input.id + '"]');
      if (!HANGUL.test(v)) {
        if (box) box.style.display = "none";
        return;
      }
      if (!box) {
        box = document.createElement("div");
        box.className = "zh-preview";
        box.setAttribute("data-for", input.id);
        box.innerHTML = "<span>" + t("zhLabel") + "</span>" +
          '<input type="text" data-zh-for="' + input.id + '" maxlength="' + (input.getAttribute("maxlength") || "600") + '">' +
          "<em>" + t("zhHint") + "</em>";
        input.insertAdjacentElement("afterend", box);
      }
      box.style.display = "flex";
      var dest = box.querySelector("input");
      dest.placeholder = t("zhNeed");
      var api = (global.LH && LH.api) ? LH.api : null;
      if (!api) return;
      api("POST", "/api/merchant/translate", { text: v, field: input.id }).then(function (r) {
        if (!dest.value || dest.getAttribute("data-auto") === "1") {
          dest.value = r.zh || "";
          dest.setAttribute("data-auto", "1");
        }
      }).catch(function () {});
    }
    input.addEventListener("blur", run);
    input.addEventListener("input", function () {
      clearTimeout(timer);
      timer = setTimeout(run, 700);
    });
    var destHold = function () {
      var box = input.parentNode && input.parentNode.querySelector('.zh-preview[data-for="' + input.id + '"]');
      var dest = box && box.querySelector("input");
      if (dest) dest.setAttribute("data-auto", "0");
    };
    input.addEventListener("focus", function () {});
    document.addEventListener("input", function (e) {
      if (e.target && e.target.getAttribute("data-zh-for") === input.id) e.target.setAttribute("data-auto", "0");
    });
  }

  function bindAll(root) {
    (root || document).querySelectorAll("input[type=text], textarea").forEach(bindTranslate);
  }

  I18N.manageSub = { zh: "本月活动 · 价目表 · 本月折扣（到期自动下架）", ko: "이달 이벤트 · 가격표 · 할인(종료 시 자동 내림)" };
  I18N.services = { zh: "服务内容", ko: "서비스" };

  global.MH = {
    t: t,
    lang: function () { return lang; },
    setLang: setLang,
    apply: apply,
    mountSwitch: mountSwitch,
    bindTranslate: bindTranslate,
    bindAll: bindAll,
    zhOr: zhOr,
    hasHangul: function (s) { return HANGUL.test(s || ""); },
    I18N: I18N
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () { mountSwitch(); });
  } else {
    mountSwitch();
  }
})(window);
