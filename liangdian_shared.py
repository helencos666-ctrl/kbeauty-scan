"""共用「亮点」账本接口（样板，默认关闭，跟随 LIGHT_SEOUL_PROTO）。

旅韩助手（网站 / 小程序）和「点亮首尔」（以后的独立小程序）两个前端，都调用同一组 /api/liangdian/* 接口。
- 账号：网站账号 c_users；微信小程序登录以后通过 UnionID 的哈希绑定到同一个网站账号（ld_union_links，样板不接微信）。
- 账本：沿用 tp_shop_ledger，按店铺分开记账；抵扣、明细复用 light_seoul 里的同一套逻辑。
- 旅韩助手里的获得方式：阅读攻略、写点评（审核通过）、到店扫码、完成预约（店员确认）。集章走已有的 /api/light-seoul/stamps/*。
- 这些获得方式是否从内部发放池扣：待定（样板暂不扣，只在 ld_earn_events.pool_counted 记录）。
- 地标页：每个「点亮首尔」地标关联旅韩助手的景点攻略和附近合作店铺。
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re

from fastapi import APIRouter, HTTPException, Request

router = APIRouter()

from community import KST, _json, csrf, current_user, db, is_admin, limit, need_user, q  # noqa: E402
import shop_points as SP  # noqa: E402
import light_seoul as LS  # noqa: E402

APPS = ("lvhan", "light_seoul", "web")
APP_LABELS = {"lvhan": "旅韩助手", "light_seoul": "点亮首尔", "web": "网站"}

MIGRATE_LD_SHARED = """
CREATE TABLE IF NOT EXISTS ld_union_links (
  unionid_hash TEXT PRIMARY KEY,
  user_id BIGINT NOT NULL UNIQUE REFERENCES c_users(id) ON DELETE CASCADE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS ld_earn_events (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT NOT NULL REFERENCES c_users(id) ON DELETE CASCADE,
  merchant_id BIGINT NOT NULL REFERENCES tp_merchants(id),
  source TEXT NOT NULL,
  ref TEXT NOT NULL,
  app TEXT NOT NULL DEFAULT 'web',
  day DATE NOT NULL,
  points INT NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'granted',
  pool_counted BOOLEAN NOT NULL DEFAULT FALSE,
  ledger_id BIGINT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (user_id, source, ref)
);
CREATE INDEX IF NOT EXISTS ld_earn_events_day_idx ON ld_earn_events(user_id, source, day);
CREATE TABLE IF NOT EXISTS ld_bookings (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT NOT NULL REFERENCES c_users(id) ON DELETE CASCADE,
  merchant_id BIGINT NOT NULL REFERENCES tp_merchants(id),
  note TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending',
  confirmed_at TIMESTAMPTZ,
  confirmed_by TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS ld_promo_campaigns (
  id BIGSERIAL PRIMARY KEY,
  merchant_id BIGINT NOT NULL REFERENCES tp_merchants(id),
  landmark_key TEXT,
  title TEXT NOT NULL,
  bonus_points INT NOT NULL DEFAULT 0,
  budget_points INT NOT NULL DEFAULT 0,
  spent_points INT NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'draft',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""

# 旅韩助手里的获得方式（建议值，待定）
EARN_SOURCES = {
    "guide_read": {"label": "阅读攻略", "base": 2, "per_day": 3, "need_ref": True,
                   "how": "在旅韩助手看完一篇景点攻略（停留一段时间才算）"},
    "review": {"label": "写点评并通过审核", "base": 20, "per_day": 2, "need_ref": True,
               "how": "点评通过审核后发放，每篇一次"},
    "shop_visit": {"label": "到店扫码", "base": 10, "per_day": 3, "need_ref": False,
                   "how": "到合作店铺扫店内二维码，每店每天一次"},
    "booking": {"label": "完成预约", "base": 30, "per_day": 2, "need_ref": True,
                "how": "预约到店并经店铺确认后发放，每个预约一次"},
}
POOL_COUNTED_SOURCES = set()   # 待定：是否从内部发放池扣

# 地标 → 旅韩助手景点攻略（static/attractions.json 的 id）与附近合作店铺（tp_merchants.slug）
LANDMARK_LINKS = {
    "namsan": {"attraction": "nseoul-tower", "shops": ["demo-myeongdong"]},
    "myeongdong": {"attraction": "myeongdong", "shops": ["demo-myeongdong"]},
    "gyeongbok": {"attraction": "gyeongbokgung", "shops": []},
    "bukchon": {"attraction": "bukchon", "shops": []},
    "insadong": {"attraction": "insadong", "shops": []},
    "dongdaemun": {"attraction": "dongdaemun-market", "shops": []},
    "cheonggye": {"attraction": "cheonggyecheon", "shops": []},
    "namdaemun": {"attraction": "namdaemun", "shops": ["demo-myeongdong"]},
    "hongdae": {"attraction": "hongdae", "shops": ["demo-hongdae"]},
    "itaewon": {"attraction": None, "shops": []},
    "hangang": {"attraction": "yeouido-hangang", "shops": []},
    "lotte": {"attraction": "seoul-sky", "shops": ["demo-seongsu"]},
}

_ATTR = None


def _attractions():
    global _ATTR
    if _ATTR is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "attractions.json")
        try:
            with open(path, encoding="utf-8") as f:
                _ATTR = {a["id"]: a for a in json.load(f).get("items", [])}
        except Exception:  # noqa: BLE001
            _ATTR = {}
    return _ATTR


def _need():
    LS._need_enabled()


def _app(d_or_req):
    if isinstance(d_or_req, dict):
        a = str(d_or_req.get("app") or "web")
    else:
        a = (d_or_req.headers.get("x-lh-app") or "web").strip()
    return a if a in APPS else "web"


def _union_hash(v):
    v = str(v or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_\-]{6,128}", v):
        raise HTTPException(400, "UnionID 格式不对")
    return hashlib.sha256(("ld-union:" + v).encode()).hexdigest()


def _merchant(conn, mid):
    m = q(conn, "SELECT id, slug, name, area FROM tp_merchants WHERE id=%s AND active", (int(mid or 0),), one=True)
    if not m:
        raise HTTPException(404, "请选择一家合作店铺")
    return m


def _balances(conn, uid):
    shops = SP.shop_balances(conn, uid)
    return [{"merchant_id": s["merchant_id"], "merchant": s.get("merchant") or s.get("name"),
             "balance": int(s["balance"]), "next_expiry": s.get("next_expiry")} for s in shops]


# ---------------- 共用账本 ----------------
@router.get("/api/liangdian/balance")
def api_ld_balance(req: Request):
    _need()
    with db() as conn:
        u = need_user(conn, req)
        LS._expire_codes(conn, u["id"])
        shops = _balances(conn, u["id"])
        return {"unit": LS.UNIT, "app": _app(req), "total": sum(s["balance"] for s in shops),
                "shops": shops, "disclaimer": LS.DISCLAIMER}


@router.get("/api/liangdian/history")
def api_ld_history(req: Request):
    _need()
    with db() as conn:
        return LS.history_core(conn, req)


@router.post("/api/liangdian/redeem")
async def api_ld_redeem(req: Request):
    _need()
    csrf(req)
    d = await _json(req)
    with db() as conn:
        out = LS.redeem_core(conn, req, d)
        out["app"] = _app(d)
        return out


# ---------------- 旅韩助手里获得亮点 ----------------
@router.get("/api/liangdian/earn-sources")
def api_ld_sources(req: Request):
    _need()
    with db() as conn:
        u = current_user(conn, req)
        today = LS.kst_today()
        out = []
        for k, s in EARN_SOURCES.items():
            used = 0
            if u:
                used = int(q(conn, """SELECT count(*) AS n FROM ld_earn_events
                                      WHERE user_id=%s AND source=%s AND day=%s AND status='granted'""",
                             (u["id"], k, today), one=True)["n"])
            out.append({"source": k, "label": s["label"], "base": s["base"], "per_day": s["per_day"],
                        "today_used": used, "how": s["how"]})
        return {"unit": LS.UNIT, "logged_in": bool(u), "sources": out}


def _grant(conn, uid, mid, source, ref, app):
    cfg = EARN_SOURCES[source]
    today = LS.kst_today()
    prev = q(conn, "SELECT points, status FROM ld_earn_events WHERE user_id=%s AND source=%s AND ref=%s",
             (uid, source, ref), one=True)
    if prev:
        return {"ok": True, "already": True, "points": int(prev["points"]), "status": prev["status"]}
    used = int(q(conn, """SELECT count(*) AS n FROM ld_earn_events
                          WHERE user_id=%s AND source=%s AND day=%s AND status='granted'""",
                 (uid, source, today), one=True)["n"])
    if used >= cfg["per_day"]:
        raise HTTPException(400, "今天「%s」的%s已经领满（每天最多 %d 次）" % (cfg["label"], LS.UNIT, cfg["per_day"]))
    pts = int(cfg["base"])
    lid = LS._ledger_insert(conn, uid, mid, pts, "ld_" + source, "%s（%s）" % (cfg["label"], APP_LABELS.get(app, app)),
                            LS._expiry_for(conn, mid), idem="ld:%s:%s" % (source, ref))
    q(conn, """INSERT INTO ld_earn_events(user_id,merchant_id,source,ref,app,day,points,status,pool_counted,ledger_id)
               VALUES (%s,%s,%s,%s,%s,%s,%s,'granted',%s,%s)""",
      (uid, mid, source, ref, app, today, pts, source in POOL_COUNTED_SOURCES, lid))
    return {"ok": True, "already": False, "points": pts, "status": "granted",
            "balance": SP.balance(conn, uid, mid)}


@router.post("/api/liangdian/earn")
async def api_ld_earn(req: Request):
    """用户端可触发的获得：阅读攻略、写点评（需审核通过）、到店扫码（需当天扫过该店）。
    完成预约由店铺确认时发放，见 merchant/bookings/{id}/confirm。"""
    _need()
    csrf(req)
    d = await _json(req)
    source = str(d.get("source") or "")
    if source not in EARN_SOURCES or source == "booking":
        raise HTTPException(400, "不支持的获得方式")
    app = _app(d)
    with db() as conn:
        u = need_user(conn, req)
        uid = u["id"]
        limit("ldearn:" + str(uid), 20, 60, "操作太频繁，请稍后再试")
        q(conn, "SELECT id FROM c_users WHERE id=%s FOR UPDATE", (uid,), one=True)
        m = _merchant(conn, d.get("merchant_id"))
        ref = str(d.get("ref") or "").strip()[:80]
        if source == "guide_read":
            if ref not in _attractions():
                raise HTTPException(404, "这篇攻略不存在")
        elif source == "review":
            if not ref.isdigit():
                raise HTTPException(400, "缺少点评编号")
            r = q(conn, "SELECT id, status FROM c_shop_reviews WHERE id=%s AND user_id=%s", (int(ref), uid), one=True)
            if not r:
                r2 = q(conn, "SELECT id, status FROM tp_reviews WHERE id=%s AND user_id=%s", (int(ref), uid), one=True)
                r = r2
            if not r:
                raise HTTPException(404, "找不到你的这篇点评")
            if r["status"] != "approved":
                raise HTTPException(400, "点评通过审核后才能领取%s" % LS.UNIT)
        elif source == "shop_visit":
            scan = q(conn, "SELECT id FROM tp_scans WHERE user_id=%s AND merchant_id=%s AND day=%s",
                     (uid, m["id"], LS.kst_today()), one=True)
            if not scan:
                raise HTTPException(400, "今天还没有在这家店扫码，到店扫码后才能领取")
            ref = "scan:%d" % scan["id"]
        out = _grant(conn, uid, m["id"], source, ref, app)
        out["source"] = source
        out["merchant"] = m["name"]
        return out


# ---------------- 预约（样板） ----------------
@router.post("/api/liangdian/bookings")
async def api_ld_booking_create(req: Request):
    _need()
    csrf(req)
    d = await _json(req)
    with db() as conn:
        u = need_user(conn, req)
        m = _merchant(conn, d.get("merchant_id"))
        bid = q(conn, "INSERT INTO ld_bookings(user_id,merchant_id,note) VALUES (%s,%s,%s) RETURNING id",
                (u["id"], m["id"], str(d.get("note") or "")[:200]), one=True)["id"]
        return {"ok": True, "booking_id": bid, "status": "pending", "merchant": m["name"]}


@router.post("/api/liangdian/merchant/bookings/{bid}/confirm")
def api_ld_booking_confirm(req: Request, bid: int):
    """店铺员工确认预约完成 → 给用户发「完成预约」亮点（记入本店）。"""
    _need()
    csrf(req)
    from travel_points import need_merchant
    with db() as conn:
        staff = need_merchant(conn, req)
        mid = staff["id"] if isinstance(staff, dict) else staff
        b = q(conn, "SELECT * FROM ld_bookings WHERE id=%s FOR UPDATE", (bid,), one=True)
        if not b or b["merchant_id"] != mid:
            raise HTTPException(404, "找不到本店的这个预约")
        if b["status"] != "confirmed":
            q(conn, "UPDATE ld_bookings SET status='confirmed', confirmed_at=now(), confirmed_by='merchant' WHERE id=%s", (bid,))
        q(conn, "SELECT id FROM c_users WHERE id=%s FOR UPDATE", (b["user_id"],), one=True)
        out = _grant(conn, b["user_id"], mid, "booking", "booking:%d" % bid, "lvhan")
        out["booking_id"] = bid
        return out


# ---------------- 账号：UnionID 绑定（样板，不接微信） ----------------
@router.get("/api/liangdian/account")
def api_ld_account(req: Request):
    _need()
    with db() as conn:
        u = need_user(conn, req)
        linked = q(conn, "SELECT created_at FROM ld_union_links WHERE user_id=%s", (u["id"],), one=True)
        return {"user_id": u["id"], "nickname": u.get("nickname"),
                "wechat_unionid_linked": bool(linked),
                "note": "两个小程序绑定同一个微信开放平台账号后，用 UnionID 对应到同一个网站账号（样板未接微信）"}


@router.post("/api/liangdian/account/bind-unionid")
async def api_ld_bind_unionid(req: Request):
    """样板：模拟小程序后端把微信 UnionID 绑定到当前登录的网站账号。只保存哈希。"""
    _need()
    csrf(req)
    d = await _json(req)
    h = _union_hash(d.get("unionid"))
    with db() as conn:
        u = need_user(conn, req)
        other = q(conn, "SELECT user_id FROM ld_union_links WHERE unionid_hash=%s", (h,), one=True)
        if other and other["user_id"] != u["id"]:
            raise HTTPException(409, "这个微信已经绑定了另一个账号")
        mine = q(conn, "SELECT unionid_hash FROM ld_union_links WHERE user_id=%s", (u["id"],), one=True)
        if mine and mine["unionid_hash"] != h:
            raise HTTPException(409, "这个账号已经绑定了另一个微信")
        if not other:
            q(conn, "INSERT INTO ld_union_links(unionid_hash,user_id) VALUES (%s,%s)", (h, u["id"]))
        return {"ok": True, "wechat_unionid_linked": True}


# ---------------- 地标页：关联旅韩助手攻略与店铺 ----------------
def _landmark_payload(conn, lm, uid=None):
    link = LANDMARK_LINKS.get(lm["key"], {})
    guide = None
    aid = link.get("attraction")
    if aid and aid in _attractions():
        a = _attractions()[aid]
        guide = {"id": aid, "title": a.get("name_zh"), "desc": (a.get("desc") or "")[:120],
                 "web_url": "/attractions", "mini_program": {"app": "lvhan", "path": "pages/attractions/attractions?id=%s" % aid}}
    shops = []
    for slug in link.get("shops", []):
        m = q(conn, "SELECT id, slug, name, area FROM tp_merchants WHERE slug=%s AND active", (slug,), one=True)
        if m:
            shops.append({"slug": m["slug"], "name": m["name"], "area": m["area"],
                          "url": "/light-seoul/shop/%s" % m["slug"],
                          "balance": int(SP.balance(conn, uid, m["id"])) if uid else 0})
    promos = q(conn, """SELECT c.id, c.title, c.bonus_points, m.name AS merchant, m.slug FROM ld_promo_campaigns c
                        JOIN tp_merchants m ON m.id=c.merchant_id
                        WHERE c.landmark_key=%s AND c.status='active' ORDER BY c.id DESC LIMIT 5""", (lm["key"],))
    return {"key": lm["key"], "name": lm["name"], "url": "/light-seoul/landmark/%s" % lm["key"],
            "guide": guide, "shops": shops,
            "promos": [{"id": p["id"], "title": p["title"], "bonus_points": int(p["bonus_points"]),
                        "merchant": p["merchant"], "shop_url": "/light-seoul/shop/%s" % p["slug"]} for p in promos]}


@router.get("/api/liangdian/landmarks")
def api_ld_landmarks(req: Request):
    _need()
    with db() as conn:
        u = current_user(conn, req)
        lit = set()
        if u:
            lit = {r["landmark"] for r in q(conn, "SELECT DISTINCT landmark FROM ls_taps WHERE user_id=%s", (u["id"],))}
        out = []
        for lm in LS.LANDMARKS:
            p = _landmark_payload(conn, lm, u["id"] if u else None)
            p["lit"] = lm["key"] in lit
            out.append(p)
        return {"landmarks": out}


@router.get("/api/liangdian/landmarks/{key}")
def api_ld_landmark(req: Request, key: str):
    _need()
    lm = next((x for x in LS.LANDMARKS if x["key"] == key), None)
    if not lm:
        raise HTTPException(404, "没有这个地标")
    with db() as conn:
        u = current_user(conn, req)
        p = _landmark_payload(conn, lm, u["id"] if u else None)
        p["lit"] = bool(u and q(conn, "SELECT 1 AS x FROM ls_taps WHERE user_id=%s AND landmark=%s", (u["id"], key), one=True))
        p["cross_nav"] = {
            "to_lvhan": "在「点亮首尔」小程序里，用户点击「看旅韩助手攻略」后才调用 wx.navigateToMiniProgram；微信会弹确认框。",
            "rules": ["必须由用户点击触发，不能自动跳转", "不能以跳转为条件发放亮点或奖励", "不做互推、集中导流"],
        }
        return p


# ---------------- 商家推广（样板：只记录，不收款） ----------------
@router.post("/api/liangdian/admin/promos")
async def api_ld_promo_create(req: Request):
    _need()
    csrf(req)
    d = await _json(req)
    with db() as conn:
        if not is_admin(conn, req):
            raise HTTPException(403, "仅管理员")
        m = _merchant(conn, d.get("merchant_id"))
        lk = str(d.get("landmark_key") or "") or None
        if lk and lk not in LANDMARK_LINKS:
            raise HTTPException(400, "没有这个地标")
        pid = q(conn, """INSERT INTO ld_promo_campaigns(merchant_id,landmark_key,title,bonus_points,budget_points,status)
                         VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
                (m["id"], lk, str(d.get("title") or "")[:80] or "店铺推广", int(d.get("bonus_points") or 0),
                 int(d.get("budget_points") or 0), "active" if d.get("active") else "draft"), one=True)["id"]
        return {"ok": True, "promo_id": pid}


# ---------------- 页面 ----------------
@router.get("/light-seoul/landmark/{key}", response_class=LS.HTMLResponse)
def p_ld_landmark(key: str):
    return LS._html("light-seoul-landmark.html")


@router.get("/lvhan/liangdian", response_class=LS.HTMLResponse)
def p_ld_lvhan():
    """模拟「旅韩助手」前端（演示用）。公开上线默认不开放；LIGHT_SEOUL_DEMO=true 时才可访问。"""
    import os
    if (os.environ.get("LIGHT_SEOUL_DEMO") or "").strip().lower() not in ("1", "true", "yes", "on"):
        raise HTTPException(404, "页面不存在")
    return LS._html("lvhan-liangdian.html")
