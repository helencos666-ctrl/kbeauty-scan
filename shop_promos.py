"""商家店铺页升级：本月活动 · 价目表/菜单 · 本月折扣 · 基本信息（中文服务/支付方式）· 券与积分。

- 数据只来自商家本人（c_providers.user_id）或管理员代录入；平台不编造任何价格或活动。
- 活动有起止日期，过期自动不再展示（按韩国时间判断），列表页可筛「有本月活动」。
- 餐饮类默认展示菜单（菜名 + 韩元价 + 可选人民币参考 + 可选照片）；皮肤科/美容类展示「本月折扣」
  （项目、原价、活动价、适用月份），月份结束自动下架，并固定显示「价格仅供参考，以到店确认为准」。
- 医疗类文字禁止效果承诺（contact_guard.guard_medical），所有文字禁止站外联系方式（guard_text）。
- 商家下架条目用 hidden 标记，不物理删除。数据库只做加法。
"""
from __future__ import annotations

import datetime
import json
import re

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse, Response

from community import MAX_IMG_BYTES, _page, _ts, clean_text, csrf, current_user, db, is_admin, limit, q
from contact_guard import guard_medical, guard_text
from feature_flags import is_hidden_cat, skin_section_enabled

router = APIRouter()

KST = datetime.timezone(datetime.timedelta(hours=9))
ACT_MAX_ACTIVE = 5          # 同时有效的活动最多 5 个
ACT_MAX_DAYS = 92           # 单个活动最长约 3 个月
MENU_MAX = 40
DISCOUNT_MAX = 30
PRICE_MAX_KRW = 50_000_000
PRICE_MODES = ("menu", "discount")
CN_SERVICE = {"": "未填写", "yes": "有中文服务", "partial": "部分时段有中文服务", "no": "暂无中文服务（可用站内翻译/沟通卡）"}
PAY_METHODS = {"cash": "现金", "card": "银行卡/信用卡", "wechat": "微信支付", "alipay": "支付宝", "unionpay": "银联",
               "naverpay": "Naver Pay", "kakaopay": "Kakao Pay", "tmoney": "T-money"}
MEDICAL_CATS = {"clinic"}
DISCOUNT_CATS = {"clinic", "beauty", "skincare"}
MENU_CATS = {"food", "booking", "restaurant", "cafe"}
CLINIC_DISCLAIMER = ("价格仅供参考，以到店确认为准。具体项目是否适合须由医生面诊后决定，"
                     "本页不构成医疗效果承诺；平台不提供医疗中介或陪诊服务。")
PRICE_DISCLAIMER = "价格由商家提供，仅供参考，以到店确认为准。"

MIGRATE_SHOP_PROMOS = """
ALTER TABLE c_providers ADD COLUMN IF NOT EXISTS pay_methods TEXT NOT NULL DEFAULT '';
ALTER TABLE c_providers ADD COLUMN IF NOT EXISTS cn_service TEXT NOT NULL DEFAULT '';
ALTER TABLE c_providers ADD COLUMN IF NOT EXISTS price_mode TEXT NOT NULL DEFAULT '';
ALTER TABLE c_providers ADD COLUMN IF NOT EXISTS info_updated_at TIMESTAMPTZ;
CREATE TABLE IF NOT EXISTS c_provider_activities (
  id BIGSERIAL PRIMARY KEY,
  provider_id BIGINT NOT NULL REFERENCES c_providers(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  conditions TEXT NOT NULL DEFAULT '',
  starts_on DATE NOT NULL,
  ends_on DATE NOT NULL,
  hidden BOOLEAN NOT NULL DEFAULT FALSE,
  created_by BIGINT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT c_provider_activities_dates_chk CHECK (ends_on >= starts_on)
);
CREATE INDEX IF NOT EXISTS c_provider_activities_pid_idx ON c_provider_activities(provider_id, ends_on DESC);
CREATE TABLE IF NOT EXISTS c_provider_prices (
  id BIGSERIAL PRIMARY KEY,
  provider_id BIGINT NOT NULL REFERENCES c_providers(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,
  item TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  price_krw INT,
  orig_krw INT,
  promo_krw INT,
  valid_month TEXT,
  valid_to DATE,
  photo BYTEA,
  pos INT NOT NULL DEFAULT 0,
  hidden BOOLEAN NOT NULL DEFAULT FALSE,
  created_by BIGINT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT c_provider_prices_kind_chk CHECK (kind IN ('menu','discount'))
);
CREATE INDEX IF NOT EXISTS c_provider_prices_pid_idx ON c_provider_prices(provider_id, kind, pos, id);
ALTER TABLE c_providers ADD COLUMN IF NOT EXISTS managed_by TEXT NOT NULL DEFAULT '';
ALTER TABLE c_providers ADD COLUMN IF NOT EXISTS managed_note TEXT NOT NULL DEFAULT '';
ALTER TABLE c_providers ADD COLUMN IF NOT EXISTS managed_since TIMESTAMPTZ;
ALTER TABLE c_providers ADD COLUMN IF NOT EXISTS ai_chat_slug TEXT NOT NULL DEFAULT '';
ALTER TABLE c_providers ADD COLUMN IF NOT EXISTS transit TEXT NOT NULL DEFAULT '';
ALTER TABLE c_providers ADD COLUMN IF NOT EXISTS highlights TEXT NOT NULL DEFAULT '';
ALTER TABLE c_providers ADD COLUMN IF NOT EXISTS theme TEXT NOT NULL DEFAULT '';
ALTER TABLE c_providers ADD COLUMN IF NOT EXISTS extra JSONB NOT NULL DEFAULT '{}'::jsonb;
CREATE TABLE IF NOT EXISTS c_provider_doctors (
  id BIGSERIAL PRIMARY KEY,
  provider_id BIGINT NOT NULL REFERENCES c_providers(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  specialties TEXT NOT NULL DEFAULT '',
  bio TEXT NOT NULL DEFAULT '',
  photo BYTEA,
  consent_note TEXT NOT NULL DEFAULT '',
  pos INT NOT NULL DEFAULT 0,
  hidden BOOLEAN NOT NULL DEFAULT FALSE,
  created_by BIGINT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS c_provider_doctors_pid_idx ON c_provider_doctors(provider_id, pos, id);
CREATE TABLE IF NOT EXISTS c_provider_audit (
  id BIGSERIAL PRIMARY KEY,
  provider_id BIGINT NOT NULL REFERENCES c_providers(id) ON DELETE CASCADE,
  actor_kind TEXT NOT NULL,
  actor_user_id BIGINT,
  action TEXT NOT NULL,
  target TEXT NOT NULL DEFAULT '',
  detail JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS c_provider_audit_pid_idx ON c_provider_audit(provider_id, id DESC);
"""

THEMES = {"pearl": "珍珠白 · 香槟金（浅色高级）", "navy-gold": "藏青 · 香槟金", "crab-red": "酱蟹红 · 暖金", "jade": "翡翠绿 · 米白", "rose": "玫瑰 · 奶白", "charcoal": "炭黑 · 铜"}
DOCTOR_MAX = 20
EXTRA_FIELDS = {"aftercare": ("术后/到店须知", 600), "gifts": ("到店礼遇", 200),
                "sets": ("套餐说明", 300), "booking": ("订位/预约说明", 200)}


def default_theme(cat):
    return "pearl" if (cat or "") in DISCOUNT_CATS else ("crab-red" if (cat or "") in MENU_CATS else "jade")


MANAGED_MODES = {"": "商家自己维护", "platform": "旅韩助手代管"}
AI_SLUG_RE = re.compile(r"[a-z0-9][a-z0-9\-]{1,30}")
ACTION_CN = {"activity_create": "发布活动", "activity_update": "修改活动", "activity_hide": "下架活动", "activity_show": "恢复活动",
             "price_create": "添加价目", "price_update": "修改价目", "price_hide": "下架价目", "price_show": "恢复价目",
             "price_photo": "上传菜品照片", "price_photo_remove": "删除菜品照片", "info_update": "修改店铺信息",
             "managed_on": "开启代管", "managed_off": "关闭代管", "ai_slug": "设置 AI 咨询入口",
             "doctor_create": "添加医生", "doctor_update": "修改医生资料", "doctor_hide": "隐藏医生", "doctor_show": "恢复医生",
             "doctor_photo": "上传医生照片", "doctor_photo_remove": "删除医生照片", "doctor_order": "调整医生顺序"}


def audit(conn, pid, adm, uid, action, target="", detail=None):
    """所有编辑都留痕：谁（商家/平台管理员）、做了什么、改了哪条。"""
    q(conn, "INSERT INTO c_provider_audit(provider_id,actor_kind,actor_user_id,action,target,detail) VALUES (%s,%s,%s,%s,%s,%s::jsonb)",
      (pid, "admin" if adm else "merchant", uid, action, str(target)[:60], json.dumps(detail or {}, ensure_ascii=False, default=str)[:4000]))


# ---------------- 工具 ----------------
def today_kst() -> datetime.date:
    return datetime.datetime.now(KST).date()


def month_str(d: datetime.date) -> str:
    return "%04d-%02d" % (d.year, d.month)


def month_end(ym: str) -> datetime.date:
    y, m = int(ym[:4]), int(ym[5:7])
    nxt = datetime.date(y + (m // 12), (m % 12) + 1, 1)
    return nxt - datetime.timedelta(days=1)


def _date(v, field, required=True):
    s = str(v or "").strip()[:10]
    if not s:
        if required:
            raise HTTPException(400, "请填写%s" % field)
        return None
    try:
        return datetime.date.fromisoformat(s)
    except ValueError:
        raise HTTPException(400, "%s格式应为 YYYY-MM-DD" % field)


def _krw(v, field, required=False):
    if v is None or str(v).strip() == "":
        if required:
            raise HTTPException(400, "请填写%s" % field)
        return None
    s = re.sub(r"[,\s，원₩韩元币]", "", str(v))
    if not s.isdigit():
        raise HTTPException(400, "%s请填整数韩元" % field)
    n = int(s)
    if n <= 0 or n > PRICE_MAX_KRW:
        raise HTTPException(400, "%s超出范围" % field)
    return n


def default_mode(cat: str) -> str:
    c = (cat or "").strip()
    if c in DISCOUNT_CATS:
        return "discount"
    return "menu"


def mode_of(p) -> str:
    m = (p.get("price_mode") or "").strip()
    return m if m in PRICE_MODES else default_mode(p.get("category"))


def is_medical(p) -> bool:
    return (p.get("category") or "") in MEDICAL_CATS


def _guard(conn, uid, place, p, *texts):
    guard_text(conn, uid, place, *texts)
    if is_medical(p) or mode_of(p) == "discount":
        for t in texts:
            if t:
                guard_medical(t)


def _provider(conn, pid, lock=False):
    return q(conn, "SELECT id, category, name, name_ko, area, address, hours, status, user_id, pay_methods, cn_service, price_mode, info_updated_at, "
                   "managed_by, managed_note, managed_since, ai_chat_slug, transit, highlights, theme, extra "
                   "FROM c_providers WHERE id=%s" + (" FOR UPDATE" if lock else ""), (pid,), one=True)


def _can_edit(conn, req, p):
    """返回 (可编辑, 操作人 uid, 是否管理员)。"""
    if is_admin(conn, req):
        u = current_user(conn, req)
        return True, (u["id"] if u else None), True
    u = current_user(conn, req)
    if not u:
        return False, None, False
    return (p.get("user_id") == u["id"] and p.get("status") == "approved"), u["id"], False


def _need_editor(conn, req, pid, lock=False):
    p = _provider(conn, pid, lock=lock)
    if not p:
        raise HTTPException(404, "商家不存在")
    ok, uid, adm = _can_edit(conn, req, p)
    if not ok:
        if uid is None and not adm:
            raise HTTPException(401, "请先登录商家账号")
        raise HTTPException(403, "只有该店铺的商家本人（审核通过后）可以编辑")
    return p, uid, adm


def act_state(r, today=None):
    t = today or today_kst()
    if r.get("hidden"):
        return "hidden"
    if r["ends_on"] < t:
        return "expired"
    if r["starts_on"] > t:
        return "upcoming"
    return "active"


def _act_out(r, today=None, owner=False):
    t = today or today_kst()
    st = act_state(r, t)
    o = {"id": r["id"], "title": r["title"], "detail": r["detail"], "conditions": r["conditions"],
         "starts_on": r["starts_on"].isoformat(), "ends_on": r["ends_on"].isoformat(), "state": st,
         "days_left": (r["ends_on"] - t).days if st == "active" else None}
    if owner:
        o["state_name"] = {"active": "进行中", "upcoming": "未开始", "expired": "已过期（已自动下架）", "hidden": "已下架"}[st]
    return o


def price_state(r, today=None):
    t = today or today_kst()
    if r.get("hidden"):
        return "hidden"
    if r["kind"] == "discount":
        vm = r.get("valid_month") or ""
        if not vm:
            return "expired"
        cur = month_str(t)
        if vm < cur:
            return "expired"
        if vm > cur:
            return "upcoming"
        return "active"
    if r.get("valid_to") and r["valid_to"] < t:
        return "expired"
    return "active"


def _price_out(r, rate=None, today=None, owner=False):
    st = price_state(r, today)
    o = {"id": r["id"], "kind": r["kind"], "item": r["item"], "note": r["note"], "state": st,
         "photo": ("/api/provider-price-photo/%d?t=%d" % (r["id"], int(r["updated_at"].timestamp()))) if r.get("has_photo") else ""}
    if r["kind"] == "menu":
        o["price_krw"] = r["price_krw"]
        o["valid_to"] = r["valid_to"].isoformat() if r.get("valid_to") else ""
        if rate and r.get("price_krw"):
            o["price_cny"] = round(r["price_krw"] / float(rate), 1)
    else:
        o["orig_krw"] = r["orig_krw"]
        o["promo_krw"] = r["promo_krw"]
        o["valid_month"] = r.get("valid_month") or ""
        if r.get("orig_krw") and r.get("promo_krw") and r["orig_krw"] > r["promo_krw"]:
            o["off_pct"] = int(round((1 - r["promo_krw"] / r["orig_krw"]) * 100))
        if rate and r.get("promo_krw"):
            o["promo_cny"] = round(r["promo_krw"] / float(rate), 1)
    if owner:
        o["state_name"] = {"active": "展示中", "upcoming": "未到月份", "expired": "已过期（已自动下架）", "hidden": "已下架"}[st]
        o["pos"] = r["pos"]
    return o


def active_activity_map(conn, pids, today=None):
    """{provider_id: 第一条进行中的活动标题}，供列表页角标与「有本月活动」筛选。"""
    if not pids:
        return {}
    t = today or today_kst()
    try:
        rows = q(conn, """SELECT provider_id, title, ends_on FROM c_provider_activities
                          WHERE provider_id = ANY(%s) AND NOT hidden AND starts_on <= %s AND ends_on >= %s
                          ORDER BY ends_on, id""", (list(pids), t, t))
    except Exception:  # noqa: BLE001 — 表未建好时不影响列表
        return {}
    out = {}
    for r in rows:
        out.setdefault(r["provider_id"], {"title": r["title"], "ends_on": r["ends_on"].isoformat()})
    return out


def _rate(conn):
    try:
        from chicken import _rate_info
        return _rate_info(conn)
    except Exception:  # noqa: BLE001
        return None, None


def _map_links(address):
    try:
        from shop_extras import map_links
        return map_links(address)
    except Exception:  # noqa: BLE001
        return None


def _tp_merchant(conn, pid):
    try:
        return q(conn, """SELECT id, name, points_cat, points_expiry_months FROM tp_merchants
                          WHERE active AND link IN (%s, %s) ORDER BY id LIMIT 1""",
                 ("/shops/p/%d" % pid, "/shops/p/%d/" % pid), one=True)
    except Exception:  # noqa: BLE001
        return None


def _coupons_points(conn, pid, uid=None):
    m = _tp_merchant(conn, pid)
    if not m:
        return {"linked": False, "coupons": [], "points": None}
    coupons = []
    try:
        for r in q(conn, """SELECT id, title, terms, cost, value_krw, stock, valid_days FROM tp_offers
                            WHERE merchant_id=%s AND active ORDER BY cost, id LIMIT 20""", (m["id"],)):
            coupons.append({"id": r["id"], "title": r["title"], "terms": r["terms"], "cost": r["cost"], "value_krw": r.get("value_krw"),
                            "stock_left": None if r["stock"] is None else max(0, int(r["stock"])),
                            "valid_days": r["valid_days"]})
    except Exception:  # noqa: BLE001
        pass
    pts = {"merchant": m["name"], "balance": None}
    try:
        from shop_points import expiry_months, balance
        pts["expiry_months"] = expiry_months(m)
        if uid:
            pts["balance"] = int(balance(conn, uid, m["id"]))
    except Exception:  # noqa: BLE001
        pass
    return {"linked": True, "coupons": coupons, "points": pts}


def _info_out(p):
    pays = [x for x in (p.get("pay_methods") or "").split(",") if x in PAY_METHODS]
    return {"address": p.get("address") or "", "map_links": _map_links(p.get("address") or ""),
            "hours": p.get("hours") or "", "cn_service": p.get("cn_service") or "",
            "cn_service_name": CN_SERVICE.get(p.get("cn_service") or "", ""),
            "pay_methods": pays, "pay_names": [PAY_METHODS[x] for x in pays],
            "updated": _ts(p.get("info_updated_at")),
            "transit": p.get("transit") or "",
            "highlights": [x for x in (p.get("highlights") or "").split("\n") if x.strip()][:4],
            "theme": (p.get("theme") if p.get("theme") in THEMES else default_theme(p.get("category"))),
            "extra": {k: str((p.get("extra") or {}).get(k) or "") for k in EXTRA_FIELDS}}


def _load_lists(conn, pid, owner=False):
    acts = q(conn, """SELECT * FROM c_provider_activities WHERE provider_id=%s
                      ORDER BY (hidden)::int, ends_on DESC, id DESC LIMIT 100""", (pid,))
    prices = q(conn, """SELECT id, provider_id, kind, item, note, price_krw, orig_krw, promo_krw, valid_month, valid_to, pos, hidden,
                               updated_at, (photo IS NOT NULL) AS has_photo
                        FROM c_provider_prices WHERE provider_id=%s ORDER BY kind, pos, id LIMIT 200""", (pid,))
    return acts, prices


def extras_payload(conn, pid, req=None):
    p = _provider(conn, pid)
    if not p or p["status"] != "approved":
        raise HTTPException(404, "商家不存在或未通过审核")
    if is_hidden_cat(p.get("category")):
        return {"unavailable": True}
    t = today_kst()
    rate, rate_time = _rate(conn)
    acts, prices = _load_lists(conn, pid)
    can_edit = False
    uid = None
    if req is not None:
        can_edit, uid, _adm = _can_edit(conn, req, p)
        if uid is None:
            u = current_user(conn, req)
            uid = u["id"] if u else None
    mode = mode_of(p)
    medical = is_medical(p) or mode == "discount"
    out_acts = [_act_out(r, t) for r in acts if act_state(r, t) == "active"]
    out_acts.sort(key=lambda a: a["ends_on"])
    menu = [_price_out(r, rate, t) for r in prices if r["kind"] == "menu" and price_state(r, t) == "active"]
    disc = [_price_out(r, rate, t) for r in prices if r["kind"] == "discount" and price_state(r, t) == "active"]
    from medical_hub import MED_CATS, cat_of
    _lab = {k: lb for k, lb, _rx in MED_CATS}
    for it in disc:
        it["cat"] = cat_of(it["item"])
        it["cat_label"] = _lab[it["cat"]]
    return {
        "id": pid, "category": p["category"], "today": t.isoformat(), "month": month_str(t),
        "info": _info_out(p),
        "activities": out_acts,
        "price_mode": mode,
        "menu": menu, "discounts": disc,
        "rate": rate, "rate_time": rate_time,
        "disclaimer": CLINIC_DISCLAIMER if medical else PRICE_DISCLAIMER,
        "medical": medical,
        **_coupons_points(conn, pid, uid),
        "can_edit": bool(can_edit),
        "manage_url": ("/shops/p/%d/manage" % pid) if can_edit else "",
        "managed_by": p.get("managed_by") or "",
        "managed_label": "店铺信息由旅韩助手代为维护" if p.get("managed_by") == "platform" else "",
        "updated": _last_update(conn, pid),
        "cta": _cta(p),
        "directions": _directions(p),
        "skin_section": skin_section_enabled(),
        "doctors": [_doc_out(r) for r in _load_doctors(conn, pid)] if skin_section_enabled() else [],
        "doctors_url": ("/shops/p/%d/doctors" % pid) if skin_section_enabled() else "",
        "ugc": _ugc(conn, pid, uid, p),
    }


def _ugc(conn, pid, uid, p):
    from provider_reviews import ugc_payload
    return ugc_payload(conn, pid, uid, p)


def _last_update(conn, pid):
    try:
        r = q(conn, "SELECT max(created_at) AS t FROM c_provider_audit WHERE provider_id=%s", (pid,), one=True)
        return _ts(r["t"]) if r and r["t"] else None
    except Exception:  # noqa: BLE001
        return None


def _cta(p):
    """主按钮「咨询/预约」：已接 AI 咨询的店铺进 /ai/{slug}，其余进站内咨询。"""
    slug = (p.get("ai_chat_slug") or "").strip()
    if slug:
        return {"label": "咨询/预约", "href": "/ai/" + slug, "kind": "ai", "hint": "中文即时回复，店里确认的事会第一时间跟进"}
    return {"label": "咨询/预约", "href": "/consult/new?kind=provider&id=%d" % p["id"], "kind": "consult", "hint": "站内咨询，商家回复后会通知你"}


def _directions(p):
    from urllib.parse import quote
    addr = (p.get("address") or "").strip()
    target = addr or (p.get("name_ko") or "").strip()
    if not target:
        return None
    qv = quote(target, safe="")
    return {"target": target, "transit": p.get("transit") or "", "route": "/?tab=sub&to=" + qv,
            "naver": "https://map.naver.com/p/search/" + qv, "kakao": "https://map.kakao.com/link/search/" + qv,
            "amap": "https://uri.amap.com/search?keyword=" + qv + "&callnative=1"}


# ---------------- 公开接口 ----------------
@router.get("/api/providers/{pid:int}/extras")
def api_extras(req: Request, pid: int):
    with db() as conn:
        return extras_payload(conn, pid, req)


@router.get("/api/provider-price-photo/{iid:int}")
def api_price_photo(iid: int, t: int = 0):
    with db() as conn:
        r = q(conn, """SELECT pp.photo, pp.hidden, p.status, p.category FROM c_provider_prices pp
                       JOIN c_providers p ON p.id=pp.provider_id WHERE pp.id=%s""", (iid,), one=True)
    if not r or not r["photo"] or r["hidden"] or r["status"] != "approved" or is_hidden_cat(r["category"]):
        raise HTTPException(404, "图片不存在")
    return Response(bytes(r["photo"]), media_type="image/jpeg",
                    headers={"Cache-Control": "public, max-age=86400", "X-Content-Type-Options": "nosniff"})


# ---------------- 商家自助编辑 ----------------
@router.get("/shops/p/{pid:int}/manage")
def p_manage(pid: int):
    return _page("provider-manage.html", "/shops/p/%d/manage" % pid,
                 extra={"index": False, "title": "管理我的店铺 · 旅韩助手", "description": "商家自助编辑本月活动、价目表与折扣"})


@router.get("/api/providers/{pid:int}/manage")
def api_manage(req: Request, pid: int):
    with db() as conn:
        p, _uid, adm = _need_editor(conn, req, pid)
        rate, _rt = _rate(conn)
        acts, prices = _load_lists(conn, pid, owner=True)
        t = today_kst()
        return {"id": pid, "name": p["name"], "category": p["category"], "today": t.isoformat(), "month": month_str(t),
                "price_mode": mode_of(p), "default_mode": default_mode(p["category"]), "medical": is_medical(p),
                "info": _info_out(p), "cn_options": CN_SERVICE, "theme_options": THEMES,
                "extra_fields": {k: v[0] for k, v in EXTRA_FIELDS.items()}, "pay_options": PAY_METHODS,
                "activities": [_act_out(r, t, owner=True) for r in acts],
                "menu": [_price_out(r, rate, t, owner=True) for r in prices if r["kind"] == "menu"],
                "discounts": [_price_out(r, rate, t, owner=True) for r in prices if r["kind"] == "discount"],
                "limits": {"activities_active": ACT_MAX_ACTIVE, "activity_days": ACT_MAX_DAYS, "menu": MENU_MAX, "discount": DISCOUNT_MAX},
                "managed_by": p.get("managed_by") or "", "managed_name": MANAGED_MODES.get(p.get("managed_by") or "", ""),
                "managed_note": p.get("managed_note") or "" if adm else "", "managed_since": _ts(p.get("managed_since")),
                "ai_chat_slug": p.get("ai_chat_slug") or "",
                "audit": _audit_out(q(conn, "SELECT * FROM c_provider_audit WHERE provider_id=%s ORDER BY id DESC LIMIT 30", (pid,))),
                "doctors": [_doc_out(r, owner=True) for r in _load_doctors(conn, pid, owner=True)], "doctor_max": DOCTOR_MAX,
                "skin_section": skin_section_enabled(),
                "admin": adm, "disclaimer": CLINIC_DISCLAIMER if (is_medical(p) or mode_of(p) == "discount") else PRICE_DISCLAIMER}


@router.post("/api/providers/{pid:int}/info")
async def api_info(req: Request, pid: int):
    csrf(req)
    d = await req.json()
    with db() as conn:
        p, uid, _adm = _need_editor(conn, req, pid, lock=True)
        cn = str(d.get("cn_service") or "").strip()
        if cn not in CN_SERVICE:
            raise HTTPException(400, "中文服务选项不正确")
        pays = d.get("pay_methods") or []
        if isinstance(pays, str):
            pays = [x.strip() for x in pays.split(",")]
        pays = [x for x in pays if x in PAY_METHODS][:len(PAY_METHODS)]
        transit = clean_text(d.get("transit") or "", 120, "交通说明", 0)
        hl = d.get("highlights") or []
        if isinstance(hl, str):
            hl = hl.split("\n")
        hl = [clean_text(x, 30, "特色标签", 0) for x in hl if str(x or "").strip()][:4]
        theme = str(d.get("theme") or "").strip()
        if theme and theme not in THEMES:
            raise HTTPException(400, "主题色不正确")
        extra = dict(p.get("extra") or {})
        for k, (label, mx) in EXTRA_FIELDS.items():
            if k in d:
                extra[k] = clean_text(d.get(k) or "", mx, label, 0)
        _guard(conn, uid, "shop_info", p, transit, *hl, *[extra.get(k, "") for k in EXTRA_FIELDS])
        mode = str(d.get("price_mode") or "").strip()
        if mode and mode not in PRICE_MODES:
            raise HTTPException(400, "价目展示方式不正确")
        q(conn, "UPDATE c_providers SET cn_service=%s, pay_methods=%s, price_mode=%s, transit=%s, highlights=%s, theme=%s, extra=%s::jsonb, info_updated_at=now() WHERE id=%s",
          (cn, ",".join(dict.fromkeys(pays)), mode, transit, "\n".join(hl), theme, json.dumps(extra, ensure_ascii=False), pid))
        audit(conn, pid, _adm, uid, "info_update", "", {"cn_service": cn, "pay_methods": pays, "price_mode": mode, "transit": transit, "highlights": hl, "theme": theme, "extra": extra})
        p = _provider(conn, pid)
        return {"ok": True, "info": _info_out(p), "price_mode": mode_of(p)}


def _clean_activity(conn, uid, p, d, existing=None):
    title = clean_text(d.get("title"), 40, "活动标题", 2)
    detail = clean_text(d.get("detail") or "", 300, "活动内容", 0)
    cond = clean_text(d.get("conditions") or "", 200, "参与条件", 0)
    s = _date(d.get("starts_on"), "开始日期")
    e = _date(d.get("ends_on"), "结束日期")
    if e < s:
        raise HTTPException(400, "结束日期不能早于开始日期")
    if (e - s).days + 1 > ACT_MAX_DAYS:
        raise HTTPException(400, "单个活动最长 %d 天，请分开发布" % ACT_MAX_DAYS)
    t = today_kst()
    if e < t:
        raise HTTPException(400, "结束日期已过，活动不会展示")
    if s > t + datetime.timedelta(days=62):
        raise HTTPException(400, "最多提前两个月发布活动")
    _guard(conn, uid, "shop_activity", p, title, detail, cond)
    return title, detail, cond, s, e


@router.post("/api/providers/{pid:int}/activities")
async def api_act_create(req: Request, pid: int):
    csrf(req)
    d = await req.json()
    with db() as conn:
        p, uid, adm = _need_editor(conn, req, pid, lock=True)
        if not adm:
            limit("shop_act:%s" % pid, 30, 86400, "今天提交次数太多，请明天再试")
        title, detail, cond, s, e = _clean_activity(conn, uid, p, d)
        t = today_kst()
        n = q(conn, "SELECT count(*) AS n FROM c_provider_activities WHERE provider_id=%s AND NOT hidden AND ends_on >= %s",
              (pid, t), one=True)["n"]
        if n >= ACT_MAX_ACTIVE:
            raise HTTPException(400, "同时最多 %d 个未结束的活动，请先下架旧活动" % ACT_MAX_ACTIVE)
        r = q(conn, """INSERT INTO c_provider_activities(provider_id,title,detail,conditions,starts_on,ends_on,created_by)
                       VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *""", (pid, title, detail, cond, s, e, uid), one=True)
        audit(conn, pid, adm, uid, "activity_create", "活动#%d" % r["id"], {"title": title, "starts_on": s, "ends_on": e})
    print("shop activity create pid=%s id=%s" % (pid, r["id"]), flush=True)
    return {"ok": True, "item": _act_out(r, owner=True)}


@router.post("/api/providers/{pid:int}/activities/{aid:int}")
async def api_act_update(req: Request, pid: int, aid: int):
    csrf(req)
    d = await req.json()
    with db() as conn:
        p, uid, _adm = _need_editor(conn, req, pid, lock=True)
        r = q(conn, "SELECT * FROM c_provider_activities WHERE id=%s AND provider_id=%s", (aid, pid), one=True)
        if not r:
            raise HTTPException(404, "活动不存在")
        action = str(d.get("action") or "update")
        if action not in ("hide", "show"):
            action = "update"
        audit(conn, pid, _adm, uid, "activity_" + action, "活动#%d" % aid, {"before": {"title": r["title"], "ends_on": r["ends_on"]}, "input": {k: d.get(k) for k in ("title", "starts_on", "ends_on")} if action == "update" else {}})
        if action == "hide":
            r = q(conn, "UPDATE c_provider_activities SET hidden=TRUE, updated_at=now() WHERE id=%s RETURNING *", (aid,), one=True)
        elif action == "show":
            if r["ends_on"] < today_kst():
                raise HTTPException(400, "活动已过期，请新建活动")
            r = q(conn, "UPDATE c_provider_activities SET hidden=FALSE, updated_at=now() WHERE id=%s RETURNING *", (aid,), one=True)
        else:
            title, detail, cond, s, e = _clean_activity(conn, uid, p, d, existing=r)
            r = q(conn, """UPDATE c_provider_activities SET title=%s, detail=%s, conditions=%s, starts_on=%s, ends_on=%s, updated_at=now()
                           WHERE id=%s RETURNING *""", (title, detail, cond, s, e, aid), one=True)
    return {"ok": True, "item": _act_out(r, owner=True)}


def _clean_price(conn, uid, p, d, kind):
    item = clean_text(d.get("item"), 40, "项目/菜名", 1)
    note = clean_text(d.get("note") or "", 80, "备注", 0)
    vals = {"item": item, "note": note, "price_krw": None, "orig_krw": None, "promo_krw": None, "valid_month": None, "valid_to": None}
    if kind == "menu":
        vals["price_krw"] = _krw(d.get("price_krw"), "价格", required=True)
        vt = _date(d.get("valid_to"), "价格有效期", required=False)
        if vt and vt < today_kst():
            raise HTTPException(400, "价格有效期已过")
        vals["valid_to"] = vt
    else:
        vals["orig_krw"] = _krw(d.get("orig_krw"), "原价", required=True)
        vals["promo_krw"] = _krw(d.get("promo_krw"), "活动价", required=True)
        if vals["promo_krw"] >= vals["orig_krw"]:
            raise HTTPException(400, "活动价应低于原价")
        vm = str(d.get("valid_month") or "").strip()[:7]
        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", vm):
            raise HTTPException(400, "适用月份格式应为 YYYY-MM")
        cur = month_str(today_kst())
        nxt = month_str(month_end(cur) + datetime.timedelta(days=1))
        if vm < cur:
            raise HTTPException(400, "适用月份已过")
        if vm > nxt:
            raise HTTPException(400, "只能填写本月或下个月的折扣")
        vals["valid_month"] = vm
    _guard(conn, uid, "shop_price", p, item, note)
    return vals


@router.post("/api/providers/{pid:int}/prices")
async def api_price_create(req: Request, pid: int):
    csrf(req)
    d = await req.json()
    kind = str(d.get("kind") or "").strip()
    if kind not in PRICE_MODES:
        raise HTTPException(400, "类型不正确")
    with db() as conn:
        p, uid, adm = _need_editor(conn, req, pid, lock=True)
        if not adm:
            limit("shop_price:%s" % pid, 120, 86400, "今天提交次数太多，请明天再试")
        v = _clean_price(conn, uid, p, d, kind)
        n = q(conn, "SELECT count(*) AS n, COALESCE(max(pos),0) AS mx FROM c_provider_prices WHERE provider_id=%s AND kind=%s AND NOT hidden",
              (pid, kind), one=True)
        cap = MENU_MAX if kind == "menu" else DISCOUNT_MAX
        if n["n"] >= cap:
            raise HTTPException(400, "最多 %d 条，请先下架不用的条目" % cap)
        r = q(conn, """INSERT INTO c_provider_prices(provider_id,kind,item,note,price_krw,orig_krw,promo_krw,valid_month,valid_to,pos,created_by)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       RETURNING id, provider_id, kind, item, note, price_krw, orig_krw, promo_krw, valid_month, valid_to, pos, hidden,
                                 updated_at, FALSE AS has_photo""",
              (pid, kind, v["item"], v["note"], v["price_krw"], v["orig_krw"], v["promo_krw"], v["valid_month"], v["valid_to"],
               int(n["mx"]) + 1, uid), one=True)
        audit(conn, pid, adm, uid, "price_create", ("菜单#%d" if kind == "menu" else "折扣#%d") % r["id"],
              {k: v[k] for k in ("item", "price_krw", "orig_krw", "promo_krw", "valid_month", "valid_to")})
        rate, _rt = _rate(conn)
    return {"ok": True, "item": _price_out(r, rate, owner=True)}


@router.post("/api/providers/{pid:int}/prices/{iid:int}")
async def api_price_update(req: Request, pid: int, iid: int):
    csrf(req)
    d = await req.json()
    with db() as conn:
        p, uid, _adm = _need_editor(conn, req, pid, lock=True)
        r = q(conn, "SELECT id, kind FROM c_provider_prices WHERE id=%s AND provider_id=%s", (iid, pid), one=True)
        if not r:
            raise HTTPException(404, "条目不存在")
        action = str(d.get("action") or "update")
        if action not in ("hide", "show", "remove_photo"):
            action = "update"
        audit(conn, pid, _adm, uid, {"remove_photo": "price_photo_remove"}.get(action, "price_" + action), "价目#%d" % iid,
              {"input": {k: d.get(k) for k in ("item", "price_krw", "orig_krw", "promo_krw", "valid_month", "valid_to")}} if action == "update" else {})
        if action in ("hide", "show"):
            q(conn, "UPDATE c_provider_prices SET hidden=%s, updated_at=now() WHERE id=%s", (action == "hide", iid))
        elif action == "remove_photo":
            q(conn, "UPDATE c_provider_prices SET photo=NULL, updated_at=now() WHERE id=%s", (iid,))
        else:
            v = _clean_price(conn, uid, p, d, r["kind"])
            q(conn, """UPDATE c_provider_prices SET item=%s, note=%s, price_krw=%s, orig_krw=%s, promo_krw=%s, valid_month=%s, valid_to=%s,
                       updated_at=now() WHERE id=%s""",
              (v["item"], v["note"], v["price_krw"], v["orig_krw"], v["promo_krw"], v["valid_month"], v["valid_to"], iid))
        r = q(conn, """SELECT id, provider_id, kind, item, note, price_krw, orig_krw, promo_krw, valid_month, valid_to, pos, hidden,
                              updated_at, (photo IS NOT NULL) AS has_photo FROM c_provider_prices WHERE id=%s""", (iid,), one=True)
        rate, _rt = _rate(conn)
    return {"ok": True, "item": _price_out(r, rate, owner=True)}


@router.post("/api/providers/{pid:int}/prices/{iid:int}/photo")
async def api_price_photo_upload(req: Request, pid: int, iid: int, photo: UploadFile = File(...)):
    csrf(req)
    raw = await photo.read(MAX_IMG_BYTES + 1)
    from providers import _photo
    blob = _photo(raw)
    with db() as conn:
        p, uid, _adm = _need_editor(conn, req, pid)
        r = q(conn, "UPDATE c_provider_prices SET photo=%s, updated_at=now() WHERE id=%s AND provider_id=%s RETURNING id",
              (blob, iid, pid), one=True)
        if not r:
            raise HTTPException(404, "条目不存在")
        audit(conn, pid, _adm, uid, "price_photo", "价目#%d" % iid)
    return {"ok": True}


def _audit_out(rows):
    return [{"id": r["id"], "who": "旅韩助手管理员（代管）" if r["actor_kind"] == "admin" else "商家本人",
             "actor_kind": r["actor_kind"], "action": r["action"], "action_name": ACTION_CN.get(r["action"], r["action"]),
             "target": r["target"], "detail": r["detail"], "time": _ts(r["created_at"])} for r in rows]


@router.get("/api/providers/{pid:int}/audit")
def api_audit(req: Request, pid: int):
    """商家本人和管理员都能看到完整修改记录（代管透明）。"""
    with db() as conn:
        _need_editor(conn, req, pid)
        rows = q(conn, "SELECT * FROM c_provider_audit WHERE provider_id=%s ORDER BY id DESC LIMIT 200", (pid,))
    return {"items": _audit_out(rows)}


@router.post("/api/admin/providers/{pid:int}/managed")
async def api_admin_managed(req: Request, pid: int):
    """管理员：开/关代管（managed_by=platform）、备注（例如商家授权方式）、AI 咨询入口 slug。"""
    csrf(req)
    d = await req.json()
    with db() as conn:
        if not is_admin(conn, req):
            raise HTTPException(401, "请先登录管理员后台")
        p = _provider(conn, pid, lock=True)
        if not p:
            raise HTTPException(404, "商家不存在")
        u = current_user(conn, req)
        uid = u["id"] if u else None
        if "managed" in d:
            on = bool(d.get("managed"))
            note = clean_text(d.get("note") or "", 120, "代管备注", 0)
            if on and not note:
                raise HTTPException(400, "开启代管请写明商家授权方式（例如：店长 11/30 站内咨询同意）")
            q(conn, "UPDATE c_providers SET managed_by=%s, managed_note=%s, managed_since=%s WHERE id=%s",
              ("platform" if on else "", note, datetime.datetime.now(KST) if on else None, pid))
            audit(conn, pid, True, uid, "managed_on" if on else "managed_off", "", {"note": note})
        if "ai_chat_slug" in d:
            slug = str(d.get("ai_chat_slug") or "").strip().lower()
            if slug and not AI_SLUG_RE.fullmatch(slug):
                raise HTTPException(400, "AI 咨询入口格式不正确")
            q(conn, "UPDATE c_providers SET ai_chat_slug=%s WHERE id=%s", (slug, pid))
            audit(conn, pid, True, uid, "ai_slug", "", {"slug": slug})
        p = _provider(conn, pid)
    return {"ok": True, "managed_by": p["managed_by"], "managed_note": p["managed_note"], "ai_chat_slug": p["ai_chat_slug"]}


# ---------------- 医生团队（专家团） ----------------
# 只展示诊所同意公开的医生：每位都要写「授权说明」（谁、何时同意展示照片和介绍），留在修改记录里。
_DOC_COLS = "id, provider_id, name, title, specialties, bio, consent_note, pos, hidden, updated_at, (photo IS NOT NULL) AS has_photo"


def _load_doctors(conn, pid, owner=False):
    return q(conn, "SELECT " + _DOC_COLS + " FROM c_provider_doctors WHERE provider_id=%s" + ("" if owner else " AND NOT hidden") +
             " ORDER BY pos, id", (pid,))


def _doc_out(r, owner=False):
    o = {"id": r["id"], "name": r["name"], "title": r["title"], "specialties": [x for x in re.split(r"[、,，\n]", r["specialties"] or "") if x.strip()][:6],
         "bio": r["bio"], "photo": ("/api/provider-doctor-photo/%d?t=%d" % (r["id"], int(r["updated_at"].timestamp()))) if r["has_photo"] else ""}
    if owner:
        o.update({"hidden": r["hidden"], "consent_note": r["consent_note"], "pos": r["pos"]})
    return o


def _clean_doc(conn, uid, p, d):
    name = clean_text(d.get("name") or "", 20, "医生姓名", 1)
    title = clean_text(d.get("title") or "", 40, "职称", 0)
    spec = clean_text(d.get("specialties") or "", 80, "擅长项目", 0)
    bio = clean_text(d.get("bio") or "", 600, "医生介绍", 0)
    consent = clean_text(d.get("consent_note") or "", 120, "授权说明", 0)
    if not consent:
        raise HTTPException(400, "请填写授权说明：诊所/医生本人何时同意展示照片和介绍")
    _guard(conn, uid, "shop_doctor", p, name, title, spec, bio)
    if re.search(r"(最好|第一|顶级|权威|保证|根治|无副作用|100%|零风险|唯一)", " ".join((title, spec, bio))):
        raise HTTPException(400, "医生介绍不能使用最高级或效果保证类说法（韩国医疗广告法）")
    return {"name": name, "title": title, "specialties": spec, "bio": bio, "consent_note": consent}


def _need_skin():
    """医生团队页属于韩国皮肤科专区，开关关闭时按不存在处理。"""
    if not skin_section_enabled():
        raise HTTPException(404, "页面不存在")


@router.get("/shops/p/{pid:int}/doctors")
def p_doctors(pid: int):
    _need_skin()
    return _page("provider-doctors.html", "/shops/p/%d/doctors" % pid,
                 extra={"title": "医生团队 · 旅韩助手", "description": "诊所公开的医生资料与介绍"})


@router.get("/shops/p/{pid:int}/doctors/{did:int}")
def p_doctor(pid: int, did: int):
    _need_skin()
    return _page("provider-doctors.html", "/shops/p/%d/doctors/%d" % (pid, did),
                 extra={"title": "医生介绍 · 旅韩助手", "description": "诊所公开的医生资料与介绍"})


@router.get("/api/providers/{pid:int}/doctors")
def api_doctors(pid: int):
    _need_skin()
    with db() as conn:
        p = _provider(conn, pid)
        if not p or p["status"] != "approved" or is_hidden_cat(p["category"]):
            raise HTTPException(404, "商家不存在")
        return {"id": pid, "name": p["name"], "theme": _info_out(p)["theme"], "cta": _cta(p),
                "items": [_doc_out(r) for r in _load_doctors(conn, pid)],
                "note": "医生资料由诊所提供并同意公开。具体是否适合做项目须由医生面诊决定，本页不构成医疗效果承诺。"}


@router.get("/api/provider-doctor-photo/{did:int}")
def api_doctor_photo(did: int, t: int = 0):
    _need_skin()
    with db() as conn:
        r = q(conn, """SELECT d.photo, d.hidden, p.status, p.category FROM c_provider_doctors d JOIN c_providers p ON p.id=d.provider_id
                       WHERE d.id=%s""", (did,), one=True)
    if not r or not r["photo"] or r["hidden"] or r["status"] != "approved" or is_hidden_cat(r["category"]):
        raise HTTPException(404, "图片不存在")
    return Response(bytes(r["photo"]), media_type="image/jpeg",
                    headers={"Cache-Control": "public, max-age=86400", "X-Content-Type-Options": "nosniff"})


@router.post("/api/providers/{pid:int}/doctors")
async def api_doctor_create(req: Request, pid: int):
    csrf(req)
    d = await req.json()
    with db() as conn:
        p, uid, adm = _need_editor(conn, req, pid, lock=True)
        v = _clean_doc(conn, uid, p, d)
        n = q(conn, "SELECT count(*) AS n, COALESCE(max(pos),0) AS mx FROM c_provider_doctors WHERE provider_id=%s", (pid,), one=True)
        if n["n"] >= DOCTOR_MAX:
            raise HTTPException(400, "最多 %d 位医生" % DOCTOR_MAX)
        r = q(conn, "INSERT INTO c_provider_doctors(provider_id,name,title,specialties,bio,consent_note,pos,created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) "
                    "RETURNING " + _DOC_COLS, (pid, v["name"], v["title"], v["specialties"], v["bio"], v["consent_note"], int(n["mx"]) + 1, uid), one=True)
        audit(conn, pid, adm, uid, "doctor_create", "医生#%d" % r["id"], v)
    return {"ok": True, "item": _doc_out(r, owner=True)}


@router.post("/api/providers/{pid:int}/doctors/{did:int}")
async def api_doctor_update(req: Request, pid: int, did: int):
    csrf(req)
    d = await req.json()
    with db() as conn:
        p, uid, adm = _need_editor(conn, req, pid, lock=True)
        r = q(conn, "SELECT id, pos FROM c_provider_doctors WHERE id=%s AND provider_id=%s", (did, pid), one=True)
        if not r:
            raise HTTPException(404, "医生不存在")
        action = str(d.get("action") or "update")
        if action in ("hide", "show"):
            q(conn, "UPDATE c_provider_doctors SET hidden=%s, updated_at=now() WHERE id=%s", (action == "hide", did))
            audit(conn, pid, adm, uid, "doctor_" + action, "医生#%d" % did)
        elif action == "remove_photo":
            q(conn, "UPDATE c_provider_doctors SET photo=NULL, updated_at=now() WHERE id=%s", (did,))
            audit(conn, pid, adm, uid, "doctor_photo_remove", "医生#%d" % did)
        elif action in ("up", "down"):
            nb = q(conn, "SELECT id, pos FROM c_provider_doctors WHERE provider_id=%s AND " + ("pos<%s ORDER BY pos DESC" if action == "up" else "pos>%s ORDER BY pos") + " LIMIT 1",
                   (pid, r["pos"]), one=True)
            if nb:
                q(conn, "UPDATE c_provider_doctors SET pos=%s WHERE id=%s", (nb["pos"], did))
                q(conn, "UPDATE c_provider_doctors SET pos=%s WHERE id=%s", (r["pos"], nb["id"]))
            audit(conn, pid, adm, uid, "doctor_order", "医生#%d" % did)
        else:
            v = _clean_doc(conn, uid, p, d)
            q(conn, "UPDATE c_provider_doctors SET name=%s,title=%s,specialties=%s,bio=%s,consent_note=%s,updated_at=now() WHERE id=%s",
              (v["name"], v["title"], v["specialties"], v["bio"], v["consent_note"], did))
            audit(conn, pid, adm, uid, "doctor_update", "医生#%d" % did, v)
        r = q(conn, "SELECT " + _DOC_COLS + " FROM c_provider_doctors WHERE id=%s", (did,), one=True)
    return {"ok": True, "item": _doc_out(r, owner=True)}


@router.post("/api/providers/{pid:int}/doctors/{did:int}/photo")
async def api_doctor_photo_upload(req: Request, pid: int, did: int, photo: UploadFile = File(...)):
    csrf(req)
    raw = await photo.read(MAX_IMG_BYTES + 1)
    from providers import _photo
    blob = _photo(raw)
    with db() as conn:
        p, uid, adm = _need_editor(conn, req, pid)
        r = q(conn, "UPDATE c_provider_doctors SET photo=%s, updated_at=now() WHERE id=%s AND provider_id=%s RETURNING id", (blob, did, pid), one=True)
        if not r:
            raise HTTPException(404, "医生不存在")
        audit(conn, pid, adm, uid, "doctor_photo", "医生#%d" % did)
    return {"ok": True}
