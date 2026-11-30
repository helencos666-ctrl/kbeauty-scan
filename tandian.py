"""达人探店（参考抖音本地生活「探店 + 团购券 + 视频带货力」）

1) 探店足迹：会员发帖时可关联一家已入驻（审核通过）的店铺；店铺页显示「谁来探过」，个人主页显示「探店足迹 N家好店」。
2) 达人专属券：商家在「达人券·核销」页设置达人券；每位达人有自己的达人码，游客从达人的探店帖或达人专属链接领券，
   到店出示券码/二维码，店员用商家账号扫码或输入券码核销，并填写实际消费金额。核销记录归因到达人，记下金额、时间、
   当时的等级与佣金比例，供月底人工结算（本模块只记账，不动钱）。
3) 达人等级：按自然月（韩国时间）的探店店铺数与核销店铺数计算 Lv0~Lv3；本月达标即时升级，上月达到的等级本月保留。
   每级佣金比例与门槛由管理员在 /admin/creator 设置。

规则：不造假数据（页面为空时显示空状态）；数据库只做加法；核销可在 30 分钟内撤销（只改状态并写日志，不删记录）。
"""
from __future__ import annotations

import datetime
import io
import json
import re
import secrets

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse, Response

from community import _json, _page, _ts, clean_text, csrf, current_user, db, is_admin, limit, need_admin, need_user, q
from feature_flags import is_hidden_cat

router = APIRouter()

KST = datetime.timezone(datetime.timedelta(hours=9))
CODE_ALPHA = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"   # 去掉 0/O/1/I，方便店员手输
UNDO_MINUTES = 30
OFFER_MAX_ACTIVE = 5
SPEND_MAX_KRW = 50_000_000

MIGRATE_TANDIAN = """
CREATE TABLE IF NOT EXISTS c_td_links (
  post_id BIGINT PRIMARY KEY REFERENCES c_posts(id) ON DELETE CASCADE,
  provider_id BIGINT NOT NULL REFERENCES c_providers(id) ON DELETE CASCADE,
  user_id BIGINT NOT NULL REFERENCES c_users(id) ON DELETE CASCADE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS c_td_links_provider_idx ON c_td_links(provider_id, created_at DESC);
CREATE INDEX IF NOT EXISTS c_td_links_user_idx ON c_td_links(user_id, created_at DESC);
CREATE TABLE IF NOT EXISTS c_td_creators (
  user_id BIGINT PRIMARY KEY REFERENCES c_users(id) ON DELETE CASCADE,
  code TEXT NOT NULL UNIQUE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS c_td_offers (
  id BIGSERIAL PRIMARY KEY,
  provider_id BIGINT NOT NULL REFERENCES c_providers(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  terms TEXT NOT NULL DEFAULT '',
  valid_days INT NOT NULL DEFAULT 30,
  stock INT,
  claimed INT NOT NULL DEFAULT 0,
  active BOOLEAN NOT NULL DEFAULT TRUE,
  created_by BIGINT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS c_td_offers_provider_idx ON c_td_offers(provider_id, active, id);
CREATE TABLE IF NOT EXISTS c_td_claims (
  id BIGSERIAL PRIMARY KEY,
  offer_id BIGINT NOT NULL REFERENCES c_td_offers(id) ON DELETE CASCADE,
  provider_id BIGINT NOT NULL REFERENCES c_providers(id) ON DELETE CASCADE,
  user_id BIGINT NOT NULL REFERENCES c_users(id) ON DELETE CASCADE,
  creator_id BIGINT NOT NULL REFERENCES c_users(id) ON DELETE CASCADE,
  post_id BIGINT REFERENCES c_posts(id) ON DELETE SET NULL,
  source TEXT NOT NULL DEFAULT 'post',
  code TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL DEFAULT 'claimed',
  claimed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  expires_at TIMESTAMPTZ NOT NULL,
  redeemed_at TIMESTAMPTZ,
  redeemed_by BIGINT,
  spend_krw INT,
  level_at SMALLINT,
  commission_bps INT,
  commission_krw INT,
  settle_status TEXT NOT NULL DEFAULT 'pending',
  settled_at TIMESTAMPTZ,
  settle_note TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS c_td_claims_one_uidx ON c_td_claims(offer_id, user_id) WHERE status <> 'void';
CREATE INDEX IF NOT EXISTS c_td_claims_user_idx ON c_td_claims(user_id, id DESC);
CREATE INDEX IF NOT EXISTS c_td_claims_creator_idx ON c_td_claims(creator_id, redeemed_at);
CREATE INDEX IF NOT EXISTS c_td_claims_provider_idx ON c_td_claims(provider_id, redeemed_at);
CREATE TABLE IF NOT EXISTS c_td_log (
  id BIGSERIAL PRIMARY KEY,
  claim_id BIGINT,
  provider_id BIGINT,
  actor_kind TEXT NOT NULL,
  actor_user_id BIGINT,
  action TEXT NOT NULL,
  detail JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS c_td_log_claim_idx ON c_td_log(claim_id, id);
"""

# 等级门槛与佣金（佣金 = 实际消费金额 × 比例；万分比存储）。管理员可在后台修改，存在 c_settings['td_levels']。
DEFAULT_LEVELS = [
    {"lv": 0, "shops": 0, "redeem_shops": 0, "bps": 500},
    {"lv": 1, "shops": 1, "redeem_shops": 1, "bps": 600},
    {"lv": 2, "shops": 3, "redeem_shops": 3, "bps": 800},
    {"lv": 3, "shops": 6, "redeem_shops": 6, "bps": 1000},
]
# 权益：解锁等级、说明。只描述平台真实能做的事，名额类权益由商家提供、平台人工邀请。
RIGHTS = [
    {"key": "guide", "icon": "📘", "name": "培训教程", "lv": 0, "desc": "探店拍摄、关联店铺、领券核销的上手教程", "href": "/creator#guide"},
    {"key": "coupon", "icon": "🎫", "name": "达人专属券", "lv": 0, "desc": "专属达人码，粉丝从你的帖子领券，核销算你的"},
    {"key": "trial", "icon": "🍽️", "name": "免费体验", "lv": 1, "desc": "商家开放免费探店名额时优先邀请你（名额由商家提供）"},
    {"key": "bonus", "icon": "💰", "name": "佣金加成", "lv": 1, "desc": "等级越高，核销佣金比例越高"},
    {"key": "deal", "icon": "💼", "name": "优质商单", "lv": 2, "desc": "优先推荐给有合作需求的商家"},
    {"key": "event", "icon": "🎉", "name": "专属活动", "lv": 3, "desc": "受邀参加平台线下探店活动"},
]


# ---------------- 工具 ----------------
def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def month_bounds(ym: str | None = None):
    """返回 (月初, 下月初) 的 KST 时区感知时间，以及 'YYYY-MM'。"""
    if ym and re.fullmatch(r"\d{4}-\d{2}", ym):
        y, m = int(ym[:4]), int(ym[5:])
        if not (2024 <= y <= 2100 and 1 <= m <= 12):
            raise HTTPException(400, "月份格式不正确")
    else:
        t = datetime.datetime.now(KST)
        y, m = t.year, t.month
    start = datetime.datetime(y, m, 1, tzinfo=KST)
    end = datetime.datetime(y + (m == 12), (m % 12) + 1, 1, tzinfo=KST)
    return start, end, "%04d-%02d" % (y, m)


def prev_month(ym: str) -> str:
    y, m = int(ym[:4]), int(ym[5:])
    return "%04d-%02d" % (y - (m == 1), 12 if m == 1 else m - 1)


def levels(conn):
    r = q(conn, "SELECT value FROM c_settings WHERE key='td_levels'", one=True)
    if r and r.get("value"):
        try:
            v = json.loads(r["value"])
            if isinstance(v, list) and len(v) >= 2:
                return _valid_levels(v)
        except (ValueError, HTTPException):
            pass
    return [dict(x) for x in DEFAULT_LEVELS]


def _valid_levels(v):
    out = []
    for i, x in enumerate(v[:6]):
        try:
            shops, rs, bps = int(x.get("shops", 0)), int(x.get("redeem_shops", 0)), int(x.get("bps", 0))
        except (TypeError, ValueError, AttributeError):
            raise HTTPException(400, "等级设置格式不正确")
        if not (0 <= shops <= 999 and 0 <= rs <= 999 and 0 <= bps <= 5000):
            raise HTTPException(400, "门槛 0~999，佣金比例 0%~50%")
        out.append({"lv": i, "shops": shops, "redeem_shops": rs, "bps": bps})
    if out[0]["shops"] or out[0]["redeem_shops"]:
        raise HTTPException(400, "Lv0 门槛必须是 0")
    for a, b in zip(out, out[1:]):
        if b["shops"] < a["shops"] or b["redeem_shops"] < a["redeem_shops"]:
            raise HTTPException(400, "高等级的门槛不能低于低等级")
    return out


def month_stats(conn, uid, ym=None):
    start, end, ym = month_bounds(ym)
    r = q(conn, """SELECT
        (SELECT count(DISTINCT l.provider_id) FROM c_td_links l JOIN c_posts p ON p.id=l.post_id
           JOIN c_providers pr ON pr.id=l.provider_id
          WHERE l.user_id=%s AND NOT p.deleted AND p.status='published' AND pr.status='approved'
            AND p.created_at >= %s AND p.created_at < %s) AS shops,
        (SELECT count(*) FROM c_td_links l JOIN c_posts p ON p.id=l.post_id
          WHERE l.user_id=%s AND NOT p.deleted AND p.status='published' AND p.created_at >= %s AND p.created_at < %s) AS posts,
        (SELECT count(DISTINCT provider_id) FROM c_td_claims
          WHERE creator_id=%s AND status='redeemed' AND redeemed_at >= %s AND redeemed_at < %s) AS redeem_shops,
        (SELECT count(*) FROM c_td_claims
          WHERE creator_id=%s AND status='redeemed' AND redeemed_at >= %s AND redeemed_at < %s) AS redeems,
        (SELECT COALESCE(sum(spend_krw),0) FROM c_td_claims
          WHERE creator_id=%s AND status='redeemed' AND redeemed_at >= %s AND redeemed_at < %s) AS gmv,
        (SELECT COALESCE(sum(commission_krw),0) FROM c_td_claims
          WHERE creator_id=%s AND status='redeemed' AND redeemed_at >= %s AND redeemed_at < %s) AS commission
        """, (uid, start, end, uid, start, end, uid, start, end, uid, start, end, uid, start, end, uid, start, end), one=True)
    return {"month": ym, **{k: int(r[k] or 0) for k in ("shops", "posts", "redeem_shops", "redeems", "gmv", "commission")}}


def level_of(stats, lvls):
    lv = 0
    for x in lvls:
        if stats["shops"] >= x["shops"] and stats["redeem_shops"] >= x["redeem_shops"]:
            lv = x["lv"]
    return lv


def creator_level(conn, uid, lvls=None):
    lvls = lvls or levels(conn)
    cur = month_stats(conn, uid)
    prev = month_stats(conn, uid, prev_month(cur["month"]))
    lv_cur, lv_prev = level_of(cur, lvls), level_of(prev, lvls)
    return max(lv_cur, lv_prev), cur, prev, lv_cur, lv_prev


def _new_code(conn, table, col, n, prefix=""):
    for _ in range(30):
        c = prefix + "".join(secrets.choice(CODE_ALPHA) for _ in range(n))
        if not q(conn, f"SELECT 1 AS x FROM {table} WHERE {col}=%s", (c,), one=True):
            return c
    raise HTTPException(500, "生成编码失败，请稍后再试")


def creator_code(conn, uid):
    r = q(conn, "SELECT code FROM c_td_creators WHERE user_id=%s", (uid,), one=True)
    if r:
        return r["code"]
    code = _new_code(conn, "c_td_creators", "code", 6, "D")
    q(conn, "INSERT INTO c_td_creators(user_id, code) VALUES (%s,%s) ON CONFLICT (user_id) DO NOTHING", (uid, code))
    return q(conn, "SELECT code FROM c_td_creators WHERE user_id=%s", (uid,), one=True)["code"]


def norm_redeem_code(v):
    s = re.sub(r"[^0-9A-Za-z]", "", str(v or "")).upper()
    if not re.fullmatch(r"[0-9A-Z]{8}", s):
        raise HTTPException(400, "券码是 8 位字母数字，请核对后再输入")
    return s


def fmt_code(c):
    return c[:4] + "-" + c[4:] if c and len(c) == 8 else c


def _shop_pub(r):
    return {"id": r["id"], "name": r["name"], "area": r.get("area") or "", "category": r.get("category") or "",
            "photo": ("/api/providers/%d/photos/%d" % (r["id"], r["photo_id"])) if r.get("photo_id") else
                     ("/api/providers/%d/photo" % r["id"] if r.get("has_photo") else ""),
            "url": "/shops/p/%d" % r["id"]}


SHOP_COLS = ("pr.id, pr.name, pr.area, pr.category, pr.user_id, pr.status, (pr.photo IS NOT NULL) AS has_photo, "
             "(SELECT ph.id FROM c_provider_photos ph WHERE ph.provider_id=pr.id ORDER BY ph.pos, ph.id LIMIT 1) AS photo_id")


def _shop(conn, pid):
    r = q(conn, f"SELECT {SHOP_COLS} FROM c_providers pr WHERE pr.id=%s", (pid,), one=True)
    if not r or r["status"] != "approved" or is_hidden_cat(r.get("category")):
        return None
    return r


def _offer_out(r, owner=False):
    left = None if r.get("stock") is None else max(0, int(r["stock"]) - int(r.get("claimed") or 0))
    o = {"id": r["id"], "title": r["title"], "terms": r.get("terms") or "", "valid_days": r["valid_days"],
         "stock_left": left, "sold_out": left == 0}
    if owner:
        o.update(active=bool(r["active"]), stock=r.get("stock"), claimed=int(r.get("claimed") or 0), created=_ts(r.get("created_at")))
    return o


def active_offers(conn, pid):
    return q(conn, "SELECT * FROM c_td_offers WHERE provider_id=%s AND active ORDER BY id LIMIT %s", (pid, OFFER_MAX_ACTIVE))


def log(conn, claim_id, pid, kind, uid, action, detail=None):
    q(conn, "INSERT INTO c_td_log(claim_id, provider_id, actor_kind, actor_user_id, action, detail) VALUES (%s,%s,%s,%s,%s,%s::jsonb)",
      (claim_id, pid, kind, uid, action, json.dumps(detail or {}, ensure_ascii=False)))


# ---------------- 发帖时关联店铺（community.api_new_post 调用，与发帖同一事务） ----------------
def link_post(conn, post_id, uid, shop_raw):
    s = str(shop_raw or "").strip()
    if not s:
        return None
    if not s.isdigit():
        raise HTTPException(400, "关联的探店店铺不正确，请重新选择")
    shop = _shop(conn, int(s))
    if not shop:
        raise HTTPException(400, "关联的店铺不存在或暂未开放，请重新选择")
    if shop.get("user_id") == uid:
        raise HTTPException(400, "不能把自己的店铺关联为探店，请在「管理我的店铺」里发布活动")
    q(conn, "INSERT INTO c_td_links(post_id, provider_id, user_id) VALUES (%s,%s,%s) ON CONFLICT (post_id) DO NOTHING",
      (post_id, shop["id"], uid))
    return shop["id"]


# ---------------- 页面 ----------------
@router.get("/creator")
def p_creator():
    return _page("creator.html", "/creator", extra={"index": False, "title": "达人中心 · 探店带货力 · 旅韩助手",
                                                     "description": "探店足迹、达人专属券、达人等级与权益"})


@router.get("/creator/{uid:int}/footprint")
def p_footprint(uid: int):
    return _page("creator-footprint.html", "/creator/%d/footprint" % uid,
                 extra={"index": False, "title": "探店足迹 · 旅韩助手", "description": "达人去过的好店与探店笔记"})


@router.get("/td/coupons")
def p_my_coupons():
    return _page("td-coupons.html", "/td/coupons", extra={"index": False, "title": "我的探店券 · 旅韩助手",
                                                           "description": "从达人探店帖领取的专属券"})


@router.get("/td/v/{code}")
def p_qr_entry(code: str):
    """券二维码内容。店员用手机相机/微信扫码进入：自动跳到该店的核销页并带上券码。"""
    try:
        c = norm_redeem_code(code)
    except HTTPException:
        return RedirectResponse("/td/coupons", status_code=302)
    with db() as conn:
        r = q(conn, "SELECT provider_id FROM c_td_claims WHERE code=%s", (c,), one=True)
    if not r:
        return RedirectResponse("/td/coupons", status_code=302)
    return RedirectResponse("/shops/p/%d/verify?code=%s" % (r["provider_id"], c), status_code=302)


@router.get("/shops/p/{pid:int}/verify")
def p_verify(pid: int):
    return _page("shop-verify.html", "/shops/p/%d/verify" % pid,
                 extra={"index": False, "title": "达人券 · 核销 · 旅韩助手", "description": "商家设置达人券、扫码核销"})


@router.get("/admin/creator")
def p_admin_creator():
    return _page("admin-creator.html", "/admin/creator", extra={"index": False, "title": "达人探店管理 · 旅韩助手"})


# ---------------- 公开接口 ----------------
@router.get("/api/td/meta")
def api_meta():
    with db() as conn:
        lv = levels(conn)
    return {"levels": [{"lv": x["lv"], "shops": x["shops"], "redeem_shops": x["redeem_shops"], "pct": x["bps"] / 100} for x in lv],
            "rights": RIGHTS, "undo_minutes": UNDO_MINUTES}


@router.get("/api/td/shops/search")
def api_shop_search(req: Request, kw: str = ""):
    kw = (kw or "").strip()[:30]
    with db() as conn:
        args, where = [], "pr.status='approved'"
        if kw:
            where += " AND (pr.name ILIKE %s OR COALESCE(pr.name_ko,'') ILIKE %s OR pr.area ILIKE %s)"
            like = "%" + kw.replace("%", "").replace("_", "") + "%"
            args += [like, like, like]
        rows = q(conn, f"""SELECT {SHOP_COLS},
                              (SELECT count(*) FROM c_td_offers o WHERE o.provider_id=pr.id AND o.active) AS offers
                           FROM c_providers pr WHERE {where} ORDER BY pr.id DESC LIMIT 30""", tuple(args))
    out = []
    for r in rows:
        if is_hidden_cat(r.get("category")):
            continue
        o = _shop_pub(r)
        o["has_offer"] = int(r["offers"] or 0) > 0
        out.append(o)
    return {"items": out[:20]}


def _visitors(conn, pid, limit_n=30):
    return q(conn, """SELECT u.id, u.nickname, COALESCE(u.is_official,FALSE) AS is_official,
                             (u.avatar IS NOT NULL OR COALESCE(u.is_bot,FALSE)) AS has_avatar,
                             count(*) AS posts, max(p.created_at) AS last_at,
                             (array_agg(p.id ORDER BY p.id DESC))[1] AS last_post,
                             (array_agg(p.title ORDER BY p.id DESC))[1] AS last_title
                      FROM c_td_links l JOIN c_posts p ON p.id=l.post_id JOIN c_users u ON u.id=l.user_id
                      WHERE l.provider_id=%s AND NOT p.deleted AND p.status='published' AND NOT u.is_banned
                      GROUP BY u.id ORDER BY max(p.created_at) DESC LIMIT %s""", (pid, limit_n))


@router.get("/api/td/shops/{pid:int}")
def api_shop_td(req: Request, pid: int, td: str = ""):
    """店铺页：谁来探过 + 达人券（带 ?td=达人码 时显示该达人推荐）。"""
    with db() as conn:
        shop = _shop(conn, pid)
        if not shop:
            raise HTTPException(404, "店铺不存在或暂未开放")
        vs = _visitors(conn, pid)
        total = q(conn, """SELECT count(DISTINCT l.user_id) AS n FROM c_td_links l JOIN c_posts p ON p.id=l.post_id
                           JOIN c_users u ON u.id=l.user_id
                           WHERE l.provider_id=%s AND NOT p.deleted AND p.status='published' AND NOT u.is_banned""", (pid,), one=True)["n"]
        offers = [_offer_out(r) for r in active_offers(conn, pid)]
        ref = None
        code = re.sub(r"[^0-9A-Z]", "", (td or "").upper())[:10]
        if code:
            c = q(conn, """SELECT u.id, u.nickname, (u.avatar IS NOT NULL OR COALESCE(u.is_bot,FALSE)) AS has_avatar
                           FROM c_td_creators c JOIN c_users u ON u.id=c.user_id WHERE c.code=%s AND NOT u.is_banned""", (code,), one=True)
            if c and c["id"] != shop.get("user_id"):
                ref = {"code": code, "id": c["id"], "nickname": c["nickname"], "has_avatar": bool(c["has_avatar"])}
        me = current_user(conn, req)
        mine = {}
        if me and offers:
            for r in q(conn, "SELECT offer_id, id, status FROM c_td_claims WHERE user_id=%s AND provider_id=%s AND status<>'void'", (me["id"], pid)):
                mine[r["offer_id"]] = {"claim_id": r["id"], "status": r["status"]}
        is_owner = bool(me and me["id"] == shop.get("user_id"))
    for o in offers:
        o["mine"] = mine.get(o["id"])
    return {"shop": _shop_pub(shop), "visitors_total": int(total or 0),
            "visitors": [{"id": v["id"], "nickname": v["nickname"], "official": bool(v["is_official"]), "has_avatar": bool(v["has_avatar"]),
                          "posts": int(v["posts"]), "last": _ts(v["last_at"]), "last_post": v["last_post"], "last_title": v["last_title"] or ""}
                         for v in vs],
            "offers": offers, "ref": ref, "is_owner": is_owner,
            "verify_url": ("/shops/p/%d/verify" % pid) if is_owner else ""}


@router.get("/api/td/posts/{post_id:int}")
def api_post_td(req: Request, post_id: int):
    with db() as conn:
        r = q(conn, """SELECT l.provider_id, l.user_id, p.status, p.deleted, u.nickname FROM c_td_links l
                       JOIN c_posts p ON p.id=l.post_id JOIN c_users u ON u.id=l.user_id WHERE l.post_id=%s""", (post_id,), one=True)
        if not r or r["deleted"] or r["status"] != "published":
            return {"linked": False}
        shop = _shop(conn, r["provider_id"])
        if not shop:
            return {"linked": False}
        offers = [_offer_out(o) for o in active_offers(conn, shop["id"])]
        me = current_user(conn, req)
        mine = {}
        if me and offers:
            for c in q(conn, "SELECT offer_id, id, status FROM c_td_claims WHERE user_id=%s AND provider_id=%s AND status<>'void'", (me["id"], shop["id"])):
                mine[c["offer_id"]] = {"claim_id": c["id"], "status": c["status"]}
        n = q(conn, """SELECT count(DISTINCT l.user_id) AS n FROM c_td_links l JOIN c_posts p ON p.id=l.post_id
                       WHERE l.provider_id=%s AND NOT p.deleted AND p.status='published'""", (shop["id"],), one=True)["n"]
    for o in offers:
        o["mine"] = mine.get(o["id"])
    return {"linked": True, "shop": _shop_pub(shop), "visitors_total": int(n or 0),
            "creator": {"id": r["user_id"], "nickname": r["nickname"]}, "offers": offers,
            "self": bool(me and me["id"] == r["user_id"])}


@router.get("/api/td/users/{uid:int}/footprint")
def api_footprint(uid: int, full: int = 0):
    with db() as conn:
        u = q(conn, "SELECT id, nickname, (avatar IS NOT NULL OR COALESCE(is_bot,FALSE)) AS has_avatar FROM c_users WHERE id=%s AND NOT is_banned",
              (uid,), one=True)
        if not u:
            raise HTTPException(404, "用户不存在")
        rows = q(conn, f"""SELECT {SHOP_COLS}, count(*) AS posts, max(p.created_at) AS last_at,
                               (array_agg(p.id ORDER BY p.id DESC))[1] AS last_post,
                               (array_agg(p.title ORDER BY p.id DESC))[1] AS last_title,
                               (SELECT i.id FROM c_images i WHERE i.post_id=(array_agg(p.id ORDER BY p.id DESC))[1] ORDER BY i.pos LIMIT 1) AS cover
                            FROM c_td_links l JOIN c_posts p ON p.id=l.post_id JOIN c_providers pr ON pr.id=l.provider_id
                            WHERE l.user_id=%s AND NOT p.deleted AND p.status='published' AND pr.status='approved'
                            GROUP BY pr.id ORDER BY max(p.created_at) DESC LIMIT 100""", (uid,))
    items = []
    for r in rows:
        if is_hidden_cat(r.get("category")):
            continue
        o = _shop_pub(r)
        o.update(posts=int(r["posts"]), last=_ts(r["last_at"]), last_post=r["last_post"], last_title=r["last_title"] or "",
                 cover=("/api/community/img/%d?t=1" % r["cover"]) if r["cover"] else "")
        items.append(o)
    return {"user": {"id": u["id"], "nickname": u["nickname"], "has_avatar": bool(u["has_avatar"])},
            "shops": len(items), "items": items if full or len(items) <= 100 else items[:100]}


# ---------------- 领券（游客） ----------------
@router.post("/api/td/claim")
async def api_claim(req: Request):
    csrf(req)
    d = await _json(req)
    try:
        offer_id = int(d.get("offer_id") or 0)
        post_id = int(d.get("post_id") or 0) or None
    except (TypeError, ValueError):
        raise HTTPException(400, "参数不正确")
    td = re.sub(r"[^0-9A-Z]", "", str(d.get("td") or "").upper())[:10]
    with db() as conn:
        u = need_user(conn, req)
        limit("tdclaim:%d" % u["id"], 10, 600, "领券太频繁，请稍后再试")
        o = q(conn, "SELECT * FROM c_td_offers WHERE id=%s FOR UPDATE", (offer_id,), one=True)
        if not o or not o["active"]:
            raise HTTPException(404, "这张券已下架")
        shop = _shop(conn, o["provider_id"])
        if not shop:
            raise HTTPException(404, "店铺不存在或暂未开放")
        creator_id, source = None, ""
        if post_id:
            l = q(conn, """SELECT l.user_id FROM c_td_links l JOIN c_posts p ON p.id=l.post_id
                           WHERE l.post_id=%s AND l.provider_id=%s AND NOT p.deleted AND p.status='published'""",
                  (post_id, shop["id"]), one=True)
            if not l:
                raise HTTPException(400, "这篇帖子没有关联这家店，不能从这里领券")
            creator_id, source = l["user_id"], "post"
        elif td:
            c = q(conn, "SELECT c.user_id FROM c_td_creators c JOIN c_users u ON u.id=c.user_id WHERE c.code=%s AND NOT u.is_banned",
                  (td,), one=True)
            if not c:
                raise HTTPException(400, "达人码无效")
            creator_id, source = c["user_id"], "link"
        else:
            raise HTTPException(400, "达人专属券需要从达人的探店帖或专属链接领取")
        if creator_id == shop.get("user_id"):
            raise HTTPException(400, "商家本人不能作为达人推广自己的店铺")
        if u["id"] == creator_id:
            raise HTTPException(400, "不能领取自己推广的达人券，分享给朋友吧")
        if u["id"] == shop.get("user_id"):
            raise HTTPException(400, "商家本人不能领取本店的达人券")
        ex = q(conn, "SELECT id, status FROM c_td_claims WHERE offer_id=%s AND user_id=%s AND status<>'void'", (offer_id, u["id"]), one=True)
        if ex:
            return {"ok": True, "claim_id": ex["id"], "already": True, "url": "/td/coupons#c%d" % ex["id"]}
        if o["stock"] is not None and int(o["claimed"]) >= int(o["stock"]):
            raise HTTPException(409, "这张券已经被领完了")
        code = _new_code(conn, "c_td_claims", "code", 8)
        exp = _now() + datetime.timedelta(days=int(o["valid_days"] or 30))
        r = q(conn, """INSERT INTO c_td_claims(offer_id, provider_id, user_id, creator_id, post_id, source, code, expires_at)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
              (offer_id, shop["id"], u["id"], creator_id, post_id, source, code, exp), one=True)
        q(conn, "UPDATE c_td_offers SET claimed=claimed+1 WHERE id=%s", (offer_id,))
        log(conn, r["id"], shop["id"], "user", u["id"], "claim", {"creator_id": creator_id, "source": source, "post_id": post_id})
    return {"ok": True, "claim_id": r["id"], "url": "/td/coupons#c%d" % r["id"]}


def _claim_state(r):
    if r["status"] == "redeemed":
        return "redeemed", "已核销"
    if r["status"] == "void":
        return "void", "已作废"
    if r["expires_at"] and r["expires_at"] < _now():
        return "expired", "已过期"
    return "claimed", "待使用"


def _claim_out(r, *, show_code=False):
    st, stn = _claim_state(r)
    o = {"id": r["id"], "offer_id": r["offer_id"], "title": r["title"], "terms": r.get("terms") or "",
         "shop": {"id": r["provider_id"], "name": r["shop_name"], "area": r.get("shop_area") or "", "url": "/shops/p/%d" % r["provider_id"]},
         "creator": {"id": r["creator_id"], "nickname": r.get("creator_name") or ""},
         "state": st, "state_name": stn, "claimed": _ts(r["claimed_at"]), "expires": _ts(r["expires_at"]),
         "redeemed": _ts(r.get("redeemed_at"))}
    if show_code and st == "claimed":
        o["code"] = fmt_code(r["code"])
        o["qr"] = "/api/td/claims/%d/qr.png" % r["id"]
    return o


CLAIM_SQL = """SELECT c.*, o.title, o.terms, pr.name AS shop_name, pr.area AS shop_area, cu.nickname AS creator_name
               FROM c_td_claims c JOIN c_td_offers o ON o.id=c.offer_id JOIN c_providers pr ON pr.id=c.provider_id
               JOIN c_users cu ON cu.id=c.creator_id"""


@router.get("/api/td/my/claims")
def api_my_claims(req: Request):
    with db() as conn:
        u = need_user(conn, req)
        rows = q(conn, CLAIM_SQL + " WHERE c.user_id=%s ORDER BY c.id DESC LIMIT 100", (u["id"],))
    return {"items": [_claim_out(r, show_code=True) for r in rows]}


@router.get("/api/td/claims/{cid:int}/qr.png")
def api_claim_qr(req: Request, cid: int):
    with db() as conn:
        u = need_user(conn, req)
        r = q(conn, "SELECT * FROM c_td_claims WHERE id=%s AND user_id=%s", (cid, u["id"]), one=True)
    if not r or _claim_state(r)[0] != "claimed":
        raise HTTPException(404, "券不存在或已使用")
    from promo import _qr_matrix
    from seo import site_origin
    im = _qr_matrix(site_origin() + "/td/v/" + r["code"]).convert("RGB")
    im = im.resize((480, 480))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return Response(buf.getvalue(), media_type="image/png", headers={"Cache-Control": "private, no-store"})


# ---------------- 达人中心 ----------------
@router.get("/api/td/me")
def api_creator_me(req: Request):
    with db() as conn:
        u = need_user(conn, req)
        lvls = levels(conn)
        lv, cur, prev, lv_cur, lv_prev = creator_level(conn, u["id"], lvls)
        code = creator_code(conn, u["id"])
        foot = q(conn, f"""SELECT {SHOP_COLS}, max(p.created_at) AS last_at, count(*) AS posts,
                               (SELECT count(*) FROM c_td_offers o WHERE o.provider_id=pr.id AND o.active) AS offers
                            FROM c_td_links l JOIN c_posts p ON p.id=l.post_id JOIN c_providers pr ON pr.id=l.provider_id
                            WHERE l.user_id=%s AND NOT p.deleted AND p.status='published' AND pr.status='approved'
                            GROUP BY pr.id ORDER BY max(p.created_at) DESC LIMIT 100""", (u["id"],))
        pending = q(conn, """SELECT count(*) AS n FROM c_td_links l JOIN c_posts p ON p.id=l.post_id
                             WHERE l.user_id=%s AND NOT p.deleted AND p.status='pending'""", (u["id"],), one=True)["n"]
        recs = q(conn, """SELECT c.id, c.redeemed_at, c.spend_krw, c.commission_krw, c.commission_bps, c.level_at, c.settle_status,
                                 o.title, pr.name AS shop_name FROM c_td_claims c JOIN c_td_offers o ON o.id=c.offer_id
                          JOIN c_providers pr ON pr.id=c.provider_id
                          WHERE c.creator_id=%s AND c.status='redeemed' ORDER BY c.redeemed_at DESC LIMIT 50""", (u["id"],))
        claims_total = q(conn, "SELECT count(*) AS n FROM c_td_claims WHERE creator_id=%s AND status<>'void'", (u["id"],), one=True)["n"]
    from seo import site_origin
    origin = site_origin()
    nxt = next((x for x in lvls if x["lv"] == lv + 1), None)
    shops = []
    for r in foot:
        if is_hidden_cat(r.get("category")):
            continue
        o = _shop_pub(r)
        o.update(posts=int(r["posts"]), last=_ts(r["last_at"]), has_offer=int(r["offers"] or 0) > 0,
                 link=origin + "/shops/p/%d?td=%s" % (r["id"], code))
        shops.append(o)
    return {"user": {"id": u["id"], "nickname": u["nickname"]}, "code": code,
            "level": lv, "level_this_month": lv_cur, "level_last_month": lv_prev,
            "pct": next(x["bps"] for x in lvls if x["lv"] == lv) / 100,
            "this_month": cur, "last_month": prev,
            "next": ({"lv": nxt["lv"], "shops": nxt["shops"], "redeem_shops": nxt["redeem_shops"], "pct": nxt["bps"] / 100} if nxt else None),
            "levels": [{"lv": x["lv"], "shops": x["shops"], "redeem_shops": x["redeem_shops"], "pct": x["bps"] / 100} for x in lvls],
            "rights": [dict(r, unlocked=lv >= r["lv"]) for r in RIGHTS],
            "footprint": shops, "pending_posts": int(pending or 0), "claims_total": int(claims_total or 0),
            "records": [{"id": r["id"], "time": _ts(r["redeemed_at"]), "shop": r["shop_name"], "title": r["title"],
                         "spend_krw": r["spend_krw"], "commission_krw": r["commission_krw"], "pct": (r["commission_bps"] or 0) / 100,
                         "level": r["level_at"], "settle": {"pending": "待结算", "paid": "已结算", "void": "不结算"}.get(r["settle_status"], r["settle_status"])}
                        for r in recs]}


# ---------------- 商家：达人券设置与核销 ----------------
def _need_shop_editor(conn, req, pid):
    from shop_promos import _need_editor
    p, uid, adm = _need_editor(conn, req, pid)
    if is_hidden_cat(p.get("category")):
        raise HTTPException(404, "该分类暂未开放")
    return p, uid, adm


def _clean_offer(d):
    title = clean_text(d.get("title"), 40, "券名称", 2)
    terms = clean_text(d.get("terms"), 200, "使用条件", 0)
    try:
        vd = int(d.get("valid_days") or 30)
        stock = d.get("stock")
        stock = None if stock in (None, "", 0, "0") else int(stock)
    except (TypeError, ValueError):
        raise HTTPException(400, "有效天数和数量请填数字")
    if not (1 <= vd <= 180):
        raise HTTPException(400, "领取后有效天数为 1~180 天")
    if stock is not None and not (1 <= stock <= 100000):
        raise HTTPException(400, "发放数量为 1~100000，不限量请留空")
    return title, terms, vd, stock


@router.get("/api/td/merchant/{pid:int}")
def api_merchant(req: Request, pid: int, month: str = ""):
    with db() as conn:
        p, _uid, adm = _need_shop_editor(conn, req, pid)
        start, end, ym = month_bounds(month or None)
        offers = q(conn, "SELECT * FROM c_td_offers WHERE provider_id=%s ORDER BY active DESC, id DESC LIMIT 50", (pid,))
        recs = q(conn, """SELECT c.id, c.code, c.redeemed_at, c.spend_krw, c.commission_krw, c.commission_bps, c.level_at, c.settle_status,
                                 c.status, o.title, cu.nickname AS creator_name, c.creator_id
                          FROM c_td_claims c JOIN c_td_offers o ON o.id=c.offer_id JOIN c_users cu ON cu.id=c.creator_id
                          WHERE c.provider_id=%s AND c.status='redeemed' AND c.redeemed_at >= %s AND c.redeemed_at < %s
                          ORDER BY c.redeemed_at DESC LIMIT 300""", (pid, start, end))
        claimed = q(conn, "SELECT count(*) AS n FROM c_td_claims WHERE provider_id=%s AND status<>'void' AND claimed_at >= %s AND claimed_at < %s",
                    (pid, start, end), one=True)["n"]
        visitors = q(conn, """SELECT count(DISTINCT l.user_id) AS n FROM c_td_links l JOIN c_posts p ON p.id=l.post_id
                              WHERE l.provider_id=%s AND NOT p.deleted AND p.status='published'""", (pid,), one=True)["n"]
    now = _now()
    return {"id": pid, "name": p["name"], "month": ym, "admin": adm,
            "offers": [_offer_out(r, owner=True) for r in offers], "offer_max": OFFER_MAX_ACTIVE,
            "summary": {"claimed": int(claimed or 0), "redeemed": len(recs), "spend_krw": sum(r["spend_krw"] or 0 for r in recs),
                        "commission_krw": sum(r["commission_krw"] or 0 for r in recs), "visitors": int(visitors or 0)},
            "records": [{"id": r["id"], "code": fmt_code(r["code"]), "time": _ts(r["redeemed_at"]), "title": r["title"],
                         "creator": r["creator_name"], "spend_krw": r["spend_krw"], "commission_krw": r["commission_krw"],
                         "pct": (r["commission_bps"] or 0) / 100, "level": r["level_at"],
                         "can_undo": bool(r["redeemed_at"] and (now - r["redeemed_at"]).total_seconds() < UNDO_MINUTES * 60)}
                        for r in recs], "undo_minutes": UNDO_MINUTES}


@router.post("/api/td/merchant/{pid:int}/offers")
async def api_offer_new(req: Request, pid: int):
    csrf(req)
    d = await _json(req)
    with db() as conn:
        p, uid, adm = _need_shop_editor(conn, req, pid)
        title, terms, vd, stock = _clean_offer(d)
        from contact_guard import guard_text
        guard_text(conn, uid, "达人券", title, terms)
        n = q(conn, "SELECT count(*) AS n FROM c_td_offers WHERE provider_id=%s AND active", (pid,), one=True)["n"]
        if n >= OFFER_MAX_ACTIVE:
            raise HTTPException(400, "同时上架的达人券最多 %d 张，请先下架旧券" % OFFER_MAX_ACTIVE)
        r = q(conn, """INSERT INTO c_td_offers(provider_id, title, terms, valid_days, stock, created_by)
                       VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""", (pid, title, terms, vd, stock, uid), one=True)
        log(conn, None, pid, "admin" if adm else "merchant", uid, "offer_new", {"offer_id": r["id"], "title": title})
    return {"ok": True, "id": r["id"]}


@router.post("/api/td/merchant/{pid:int}/offers/{oid:int}")
async def api_offer_edit(req: Request, pid: int, oid: int):
    csrf(req)
    d = await _json(req)
    with db() as conn:
        p, uid, adm = _need_shop_editor(conn, req, pid)
        o = q(conn, "SELECT * FROM c_td_offers WHERE id=%s AND provider_id=%s FOR UPDATE", (oid, pid), one=True)
        if not o:
            raise HTTPException(404, "券不存在")
        act = str(d.get("action") or "")
        if act in ("off", "on"):
            if act == "on":
                n = q(conn, "SELECT count(*) AS n FROM c_td_offers WHERE provider_id=%s AND active AND id<>%s", (pid, oid), one=True)["n"]
                if n >= OFFER_MAX_ACTIVE:
                    raise HTTPException(400, "同时上架的达人券最多 %d 张" % OFFER_MAX_ACTIVE)
            q(conn, "UPDATE c_td_offers SET active=%s, updated_at=now() WHERE id=%s", (act == "on", oid))
        else:
            title, terms, vd, stock = _clean_offer(d)
            from contact_guard import guard_text
            guard_text(conn, uid, "达人券", title, terms)
            q(conn, "UPDATE c_td_offers SET title=%s, terms=%s, valid_days=%s, stock=%s, updated_at=now() WHERE id=%s",
              (title, terms, vd, stock, oid))
        log(conn, None, pid, "admin" if adm else "merchant", uid, "offer_" + (act or "edit"), {"offer_id": oid})
    return {"ok": True}


def _lookup(conn, pid, code):
    r = q(conn, CLAIM_SQL + " WHERE c.code=%s", (code,), one=True)
    if not r:
        raise HTTPException(404, "没有找到这张券，请核对券码")
    if r["provider_id"] != pid:
        raise HTTPException(400, "这张券不是本店的券（属于：%s）" % r["shop_name"])
    return r


@router.get("/api/td/merchant/{pid:int}/lookup")
def api_lookup(req: Request, pid: int, code: str = ""):
    with db() as conn:
        _p, uid, _adm = _need_shop_editor(conn, req, pid)
        limit("tdlookup:%s" % uid, 30, 600, "查询太频繁，请稍后再试")
        r = _lookup(conn, pid, norm_redeem_code(code))
        o = _claim_out(r)
        o["code"] = fmt_code(r["code"])
        o["spend_krw"] = r.get("spend_krw")
    return o


@router.post("/api/td/merchant/{pid:int}/redeem")
async def api_redeem(req: Request, pid: int):
    csrf(req)
    d = await _json(req)
    try:
        spend = int(str(d.get("spend_krw") or "0").replace(",", "").strip() or 0)
    except ValueError:
        raise HTTPException(400, "消费金额请填数字（韩元）")
    if not (1 <= spend <= SPEND_MAX_KRW):
        raise HTTPException(400, "请填写顾客本次实际消费金额（韩元）")
    with db() as conn:
        _p, uid, adm = _need_shop_editor(conn, req, pid)
        limit("tdredeem:%s" % uid, 30, 600, "操作太频繁，请稍后再试")
        code = norm_redeem_code(d.get("code"))
        r = _lookup(conn, pid, code)
        r = q(conn, "SELECT * FROM c_td_claims WHERE id=%s FOR UPDATE", (r["id"],), one=True)
        st, stn = _claim_state(r)
        if st != "claimed":
            raise HTTPException(409, "这张券%s，不能再核销" % stn)
        lvls = levels(conn)
        lv = creator_level(conn, r["creator_id"], lvls)[0]
        bps = next(x["bps"] for x in lvls if x["lv"] == lv)
        comm = spend * bps // 10000
        q(conn, """UPDATE c_td_claims SET status='redeemed', redeemed_at=now(), redeemed_by=%s, spend_krw=%s,
                   level_at=%s, commission_bps=%s, commission_krw=%s WHERE id=%s""", (uid, spend, lv, bps, comm, r["id"]))
        log(conn, r["id"], pid, "admin" if adm else "merchant", uid, "redeem",
            {"spend_krw": spend, "level": lv, "bps": bps, "commission_krw": comm, "creator_id": r["creator_id"]})
    return {"ok": True, "claim_id": r["id"], "spend_krw": spend, "level": lv, "pct": bps / 100, "commission_krw": comm}


@router.post("/api/td/merchant/{pid:int}/undo/{cid:int}")
def api_undo(req: Request, pid: int, cid: int):
    csrf(req)
    with db() as conn:
        _p, uid, adm = _need_shop_editor(conn, req, pid)
        r = q(conn, "SELECT * FROM c_td_claims WHERE id=%s AND provider_id=%s FOR UPDATE", (cid, pid), one=True)
        if not r or r["status"] != "redeemed":
            raise HTTPException(404, "没有这条核销记录")
        if (_now() - r["redeemed_at"]).total_seconds() >= UNDO_MINUTES * 60:
            raise HTTPException(400, "核销超过 %d 分钟不能撤销，如有问题请联系平台" % UNDO_MINUTES)
        log(conn, cid, pid, "admin" if adm else "merchant", uid, "undo",
            {"spend_krw": r["spend_krw"], "commission_krw": r["commission_krw"], "redeemed_at": _ts(r["redeemed_at"])})
        q(conn, """UPDATE c_td_claims SET status='claimed', redeemed_at=NULL, redeemed_by=NULL, spend_krw=NULL,
                   level_at=NULL, commission_bps=NULL, commission_krw=NULL WHERE id=%s""", (cid,))
    return {"ok": True}


@router.post("/api/td/merchant/{pid:int}/scan")
async def api_scan(req: Request, pid: int, image: UploadFile = File(...)):
    """拍照识别券二维码（iPhone 等不支持网页实时扫码时用）。只返回券码，不保存图片。"""
    csrf(req)
    raw = await image.read(8 * 1024 * 1024 + 1)
    if len(raw) > 8 * 1024 * 1024:
        raise HTTPException(400, "图片太大")
    with db() as conn:
        _need_shop_editor(conn, req, pid)
    try:
        import zxingcpp
        from PIL import Image, ImageOps
        im = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
        im.thumbnail((1600, 1600))
        res = zxingcpp.read_barcodes(im)
    except Exception:  # noqa: BLE001
        raise HTTPException(400, "图片无法识别，请对准二维码重拍，或直接输入券码")
    for b in res or []:
        m = re.search(r"/td/v/([0-9A-Za-z\-]{8,9})", b.text or "") or re.fullmatch(r"([0-9A-Za-z\-]{8,9})", (b.text or "").strip())
        if m:
            try:
                return {"code": fmt_code(norm_redeem_code(m.group(1)))}
            except HTTPException:
                continue
    raise HTTPException(400, "没有识别到达人券二维码，请对准二维码重拍，或直接输入券码")


# ---------------- 管理员 ----------------
@router.get("/api/admin/td")
def api_admin_td(req: Request, month: str = "", status: str = ""):
    with db() as conn:
        need_admin(conn, req)
        start, end, ym = month_bounds(month or None)
        args = [start, end]
        cond = ""
        if status in ("pending", "paid", "void"):
            cond = " AND c.settle_status=%s"
            args.append(status)
        rows = q(conn, """SELECT c.id, c.code, c.redeemed_at, c.spend_krw, c.commission_krw, c.commission_bps, c.level_at, c.settle_status,
                                 c.settled_at, c.settle_note, c.creator_id, cu.nickname AS creator_name, cu.member_no AS creator_no,
                                 pr.id AS provider_id, pr.name AS shop_name, o.title, c.source
                          FROM c_td_claims c JOIN c_users cu ON cu.id=c.creator_id JOIN c_providers pr ON pr.id=c.provider_id
                          JOIN c_td_offers o ON o.id=c.offer_id
                          WHERE c.status='redeemed' AND c.redeemed_at >= %s AND c.redeemed_at < %s""" + cond +
                 " ORDER BY c.redeemed_at DESC LIMIT 1000", tuple(args))
        lv = levels(conn)
    by = {}
    for r in rows:
        b = by.setdefault(r["creator_id"], {"creator_id": r["creator_id"], "nickname": r["creator_name"], "member_no": r["creator_no"],
                                            "redeems": 0, "spend_krw": 0, "commission_krw": 0, "pending_krw": 0})
        b["redeems"] += 1
        b["spend_krw"] += r["spend_krw"] or 0
        b["commission_krw"] += r["commission_krw"] or 0
        if r["settle_status"] == "pending":
            b["pending_krw"] += r["commission_krw"] or 0
    return {"month": ym, "levels": [{"lv": x["lv"], "shops": x["shops"], "redeem_shops": x["redeem_shops"], "pct": x["bps"] / 100} for x in lv],
            "by_creator": sorted(by.values(), key=lambda x: -x["commission_krw"]),
            "records": [{"id": r["id"], "code": fmt_code(r["code"]), "time": _ts(r["redeemed_at"]), "shop": r["shop_name"],
                         "provider_id": r["provider_id"], "title": r["title"], "creator": r["creator_name"], "creator_id": r["creator_id"],
                         "spend_krw": r["spend_krw"], "commission_krw": r["commission_krw"], "pct": (r["commission_bps"] or 0) / 100,
                         "level": r["level_at"], "source": r["source"], "settle_status": r["settle_status"],
                         "settled": _ts(r["settled_at"]), "settle_note": r["settle_note"] or ""} for r in rows]}


@router.post("/api/admin/td/levels")
async def api_admin_levels(req: Request):
    csrf(req)
    d = await _json(req)
    raw = d.get("levels")
    if not isinstance(raw, list) or not (2 <= len(raw) <= 6):
        raise HTTPException(400, "等级设置格式不正确")
    conv = []
    for x in raw:
        if not isinstance(x, dict):
            raise HTTPException(400, "等级设置格式不正确")
        try:
            pct = float(x.get("pct", 0))
        except (TypeError, ValueError):
            raise HTTPException(400, "佣金比例请填数字")
        conv.append({"shops": x.get("shops", 0), "redeem_shops": x.get("redeem_shops", 0), "bps": int(round(pct * 100))})
    lv = _valid_levels(conv)
    with db() as conn:
        need_admin(conn, req)
        q(conn, """INSERT INTO c_settings(key, value, updated_at) VALUES ('td_levels', %s, now())
                   ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()""", (json.dumps(lv),))
        log(conn, None, None, "admin", None, "levels", {"levels": lv})
    return {"ok": True, "levels": [{"lv": x["lv"], "shops": x["shops"], "redeem_shops": x["redeem_shops"], "pct": x["bps"] / 100} for x in lv]}


@router.post("/api/admin/td/claims/{cid:int}/settle")
async def api_admin_settle(req: Request, cid: int):
    csrf(req)
    d = await _json(req)
    st = str(d.get("status") or "")
    if st not in ("pending", "paid", "void"):
        raise HTTPException(400, "状态不正确")
    note = clean_text(d.get("note"), 100, "备注", 0)
    with db() as conn:
        need_admin(conn, req)
        r = q(conn, "SELECT id, provider_id, status FROM c_td_claims WHERE id=%s FOR UPDATE", (cid,), one=True)
        if not r or r["status"] != "redeemed":
            raise HTTPException(404, "没有这条核销记录")
        q(conn, "UPDATE c_td_claims SET settle_status=%s, settled_at=CASE WHEN %s='paid' THEN now() ELSE NULL END, settle_note=%s WHERE id=%s",
          (st, st, note, cid))
        log(conn, cid, r["provider_id"], "admin", None, "settle", {"status": st, "note": note})
    return {"ok": True}
