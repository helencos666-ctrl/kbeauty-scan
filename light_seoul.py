"""「点亮首尔」· 亮点（独立模块，独立路由与接口命名空间 /light-seoul、/api/light-seoul/*）

- 设计成以后可以拆成独立的微信小程序：本文件只依赖 community 的登录会话、限流和数据库工具，
  以及 shop_points 的按店账本（tp_shop_ledger）。账号与亮点都和旅韩助手共用。
- 每天点一次「点亮首尔」：在首尔地图上点亮下一个地标，获得亮点。
  好友加速：只算直接邀请的好友（单层），好友本人最近 7 天内也点亮过才计入，最多 10 位。
- 亮点按店铺分开记账：点亮后记入所选合作店铺，到店后只能在这家店抵扣。
- 首期由旅韩助手补贴发放，合作店铺无需承担费用、无需结算。
- 抵扣：在店铺小页面用该店亮点换抵扣码，到店由店员在员工页核销；过期未用自动退回。
- 亮点不可购买、转让、兑现或提现。
- 开关：环境变量 LIGHT_SEOUL_PROTO=true 才开放页面和接口（默认关闭，线上不受影响）。
"""
from __future__ import annotations

import calendar as _cal
import datetime
import json
import os
import re
import secrets

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

router = APIRouter()   # 先建 router：community 末尾会导入本模块，避免循环导入时找不到 router

from community import KST, _json, _page, csrf, current_user, db, ip_of, limit, need_user, q  # noqa: E402
import shop_points as SP  # noqa: E402

UNIT = "亮点"
BASE_POINTS = 10
PER_FRIEND = 2
FRIEND_CAP = 10
FRIEND_ACTIVE_DAYS = 7
STREAK_EVERY = 7
STREAK_BONUS = 30
REDEEM_CODE_DAYS = 7
CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"

DISCLAIMER = ("首期由旅韩助手补贴发放，合作店铺无需承担费用。"
              "亮点只能在发放它的那家合作店抵扣，不可购买、转让、兑现或提现。")

# 首尔地标（x/y 为地图上的相对位置，0–100）
LANDMARKS = [
    {"key": "namsan", "name": "南山塔", "x": 50, "y": 60},
    {"key": "myeongdong", "name": "明洞", "x": 55, "y": 52},
    {"key": "gyeongbok", "name": "景福宫", "x": 45, "y": 34},
    {"key": "bukchon", "name": "北村韩屋村", "x": 53, "y": 32},
    {"key": "insadong", "name": "仁寺洞", "x": 51, "y": 41},
    {"key": "dongdaemun", "name": "东大门", "x": 66, "y": 42},
    {"key": "cheonggye", "name": "清溪川", "x": 59, "y": 45},
    {"key": "namdaemun", "name": "南大门市场", "x": 47, "y": 50},
    {"key": "hongdae", "name": "弘大", "x": 24, "y": 44},
    {"key": "itaewon", "name": "梨泰院", "x": 47, "y": 65},
    {"key": "hangang", "name": "汉江公园", "x": 40, "y": 78},
    {"key": "lotte", "name": "乐天世界", "x": 80, "y": 70},
]

MIGRATE_LIGHT_SEOUL = """
CREATE TABLE IF NOT EXISTS ls_taps (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT NOT NULL REFERENCES c_users(id) ON DELETE CASCADE,
  day DATE NOT NULL,
  seq INT NOT NULL,
  landmark TEXT NOT NULL,
  merchant_id BIGINT NOT NULL REFERENCES tp_merchants(id),
  base_points INT NOT NULL,
  friends INT NOT NULL DEFAULT 0,
  bonus_points INT NOT NULL DEFAULT 0,
  streak INT NOT NULL DEFAULT 1,
  streak_bonus INT NOT NULL DEFAULT 0,
  points INT NOT NULL,
  ledger_id BIGINT,
  dev_hash TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (user_id, day)
);
CREATE INDEX IF NOT EXISTS ls_taps_day_idx ON ls_taps(day);
CREATE TABLE IF NOT EXISTS ls_offers (
  id BIGSERIAL PRIMARY KEY,
  merchant_id BIGINT NOT NULL REFERENCES tp_merchants(id),
  title TEXT NOT NULL,
  terms TEXT NOT NULL DEFAULT '',
  cost INT NOT NULL CHECK (cost > 0 AND cost <= 1000000),
  active BOOLEAN NOT NULL DEFAULT TRUE,
  funded_by TEXT NOT NULL DEFAULT 'platform',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE ls_offers ADD COLUMN IF NOT EXISTS funded_by TEXT NOT NULL DEFAULT 'platform';
CREATE TABLE IF NOT EXISTS ls_redemptions (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT NOT NULL REFERENCES c_users(id) ON DELETE CASCADE,
  merchant_id BIGINT NOT NULL REFERENCES tp_merchants(id),
  offer_id BIGINT NOT NULL REFERENCES ls_offers(id),
  cost INT NOT NULL,
  code TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL DEFAULT 'issued',
  idempotency_key TEXT,
  expires_at TIMESTAMPTZ NOT NULL,
  redeemed_at TIMESTAMPTZ,
  redeemed_by TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS ls_redemptions_idem_uidx
  ON ls_redemptions(user_id, idempotency_key) WHERE idempotency_key IS NOT NULL AND idempotency_key <> '';
"""


def enabled() -> bool:
    return (os.environ.get("LIGHT_SEOUL_PROTO") or "").strip().lower() in ("1", "true", "yes", "on")


def games_enabled() -> bool:
    """小游戏（问答、集章）另有开关，默认关闭；代码保留，等想好了再开。"""
    return enabled() and (os.environ.get("LIGHT_SEOUL_GAMES") or "").strip().lower() in ("1", "true", "yes", "on")


def _need_enabled():
    if not enabled():
        raise HTTPException(404, "页面不存在")


def kst_today():
    return datetime.datetime.now(KST).date()


def _dev_hash(req):
    try:
        from me import _dev_h
        return _dev_h(req)
    except Exception:  # noqa: BLE001
        return None


def _landmark(seq_index: int):
    return LANDMARKS[seq_index % len(LANDMARKS)]


def _active_friends(conn, uid, today):
    """直接邀请的好友（单层），排除 excluded/invalid/frozen；好友最近 7 天内自己点亮过才算活跃。"""
    since = today - datetime.timedelta(days=FRIEND_ACTIVE_DAYS - 1)
    rows = q(conn, """SELECT i.invitee_id, i.status, u.nickname,
                        EXISTS (SELECT 1 FROM ls_taps t WHERE t.user_id=i.invitee_id AND t.day >= %s) AS active
                      FROM c_ref_invites i JOIN c_users u ON u.id=i.invitee_id
                      WHERE i.inviter_id=%s AND i.status IN ('pending','valid')
                      ORDER BY i.id DESC""", (since, uid))
    out = [{"name": _mask(r["nickname"]), "active": bool(r["active"])} for r in rows]
    # 同一设备登录过邀请人和好友：疑似自己刷自己，不计入加速
    out = [f for i, f in enumerate(out) if not _same_device(conn, uid, rows[i]["invitee_id"])]
    return out


def _same_device(conn, a, b):
    try:
        return bool(q(conn, """SELECT 1 AS x FROM c_ref_devices d1 JOIN c_ref_devices d2 ON d1.dev_hash=d2.dev_hash
                              WHERE d1.user_id=%s AND d2.user_id=%s LIMIT 1""", (a, b), one=True))
    except Exception:  # noqa: BLE001
        return False


def _mask(nick):
    s = (nick or "").strip()
    if len(s) <= 1:
        return s + "*"
    return s[0] + "*" * min(3, len(s) - 1)


def _streak_before(conn, uid, today):
    """截至昨天的连续点亮天数。"""
    rows = q(conn, "SELECT day FROM ls_taps WHERE user_id=%s AND day < %s ORDER BY day DESC LIMIT 400", (uid, today))
    streak = 0
    expect = today - datetime.timedelta(days=1)
    for r in rows:
        if r["day"] == expect:
            streak += 1
            expect -= datetime.timedelta(days=1)
        else:
            break
    return streak


def _ledger_insert(conn, uid, mid, pts, kind, note, expires_at=None, idem=None):
    row = q(conn, """INSERT INTO tp_shop_ledger(user_id,merchant_id,points,kind,note,expires_at,actor,idempotency_key)
                     VALUES (%s,%s,%s,%s,%s,%s,'light-seoul',%s) RETURNING id""",
            (uid, mid, pts, kind, note[:200], expires_at, idem), one=True)
    return row["id"]


def _expiry_for(conn, mid):
    m = q(conn, "SELECT * FROM tp_merchants WHERE id=%s", (mid,), one=True)
    months = SP.expiry_months(m)
    return datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=months * 30)



_STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
_CATALOG_PREFIX = {"food": "/food", "attractions": "/attractions", "shopping": "/shopping"}
_CATALOG_FILE = {"food": "food.json", "attractions": "attractions.json", "shopping": "shopping-stores.json"}
_CATALOG_CACHE = {}


def _catalog_items(kind):
    fn = _CATALOG_FILE.get(kind)
    if not fn:
        return []
    if fn not in _CATALOG_CACHE:
        path = os.path.join(_STATIC, fn)
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        _CATALOG_CACHE[fn] = list(data.get("items") or [])
    return _CATALOG_CACHE[fn]


def catalog_item(kind, item_id):
    """从站内已有的美食 / 景点 / 购物资料里取店名、地址和照片，不另编资料。"""
    if not item_id:
        return None
    for it in _catalog_items(kind):
        if it.get("id") == item_id:
            photos = [p for p in (it.get("photos") or []) if p]
            cover = it.get("cover") or (photos[0] if photos else "")
            if cover and cover not in photos:
                photos = [cover] + photos
            return {
                "kind": kind, "id": it["id"],
                "name": it.get("name_zh") or it.get("name") or "",
                "name_ko": it.get("name_ko") or "",
                "area": it.get("area") or "",
                "address": it.get("address") or "",
                "cover": cover, "photos": photos,
                "href": "%s#%s" % (_CATALOG_PREFIX[kind], it["id"]),
            }
    return None


def catalog_from_link(link):
    if not link or not str(link).startswith("/"):
        return None
    path, _, frag = str(link).partition("#")
    kind = {v: k for k, v in _CATALOG_PREFIX.items()}.get(path)
    if not kind or not frag:
        return None
    return catalog_item(kind, frag)


def _enrich_shop(m):
    d = {"id": m["id"], "slug": m["slug"], "name": m["name"], "area": m["area"]}
    link = (m.get("link") or "").strip()
    cat = catalog_from_link(link)
    if cat:
        d["address"] = cat["address"]
        d["cover"] = cat["cover"]
        d["photos"] = cat["photos"]
        d["name_ko"] = cat["name_ko"]
        d["href"] = cat["href"]
    elif link:
        d["href"] = link
    return d


def _merchants(conn):
    return q(conn, "SELECT id, slug, name, area, points_cat, link FROM tp_merchants WHERE active ORDER BY id")


def _expire_codes(conn, uid=None):
    """过期未核销的抵扣码：退回该店亮点。"""
    sql = "SELECT * FROM ls_redemptions WHERE status='issued' AND expires_at < now()"
    args = ()
    if uid:
        sql += " AND user_id=%s"
        args = (uid,)
    for r in q(conn, sql + " FOR UPDATE", args):
        q(conn, "UPDATE ls_redemptions SET status='expired' WHERE id=%s", (r["id"],))
        exp = _expiry_for(conn, r["merchant_id"])
        _ledger_insert(conn, r["user_id"], r["merchant_id"], int(r["cost"]), "ls_redeem_refund",
                       "抵扣码过期，亮点退回", exp, idem="ls_refund:%d" % r["id"])


def _month_days(conn, uid, year, month):
    start = datetime.date(year, month, 1)
    end = datetime.date(year + (month == 12), month % 12 + 1, 1)
    rows = q(conn, "SELECT day, landmark, points FROM ls_taps WHERE user_id=%s AND day >= %s AND day < %s ORDER BY day",
             (uid, start, end))
    return [{"day": r["day"].isoformat(), "landmark": r["landmark"], "points": int(r["points"])} for r in rows]


def _tap_calc(conn, uid, today):
    friends = _active_friends(conn, uid, today)
    active = sum(1 for f in friends if f["active"])
    counted = min(active, FRIEND_CAP)
    bonus = counted * PER_FRIEND
    prev = _streak_before(conn, uid, today)
    streak = prev + 1
    streak_bonus = STREAK_BONUS if streak % STREAK_EVERY == 0 else 0
    import light_seoul_pool as POOL
    lvl = POOL.halving_level(POOL.released(conn))
    base = POOL.scaled(BASE_POINTS, lvl)
    bonus = POOL.scaled(bonus, lvl) if bonus else 0
    streak_bonus = POOL.scaled(streak_bonus, lvl) if streak_bonus else 0
    return {"friends": friends, "active_friends": active, "counted_friends": counted,
            "bonus": bonus, "streak": streak, "streak_bonus": streak_bonus,
            "today_points": base + bonus + streak_bonus, "base_now": base}


def status_payload(conn, req, year=None, month=None):
    u = current_user(conn, req)
    today = kst_today()
    year = year or today.year
    month = month or today.month
    merchants = [{"id": m["id"], "slug": m["slug"], "name": m["name"], "area": m["area"]} for m in _merchants(conn)]
    out = {"unit": UNIT, "disclaimer": DISCLAIMER, "today": today.isoformat(),
           "games": games_enabled(),
           "rules": {"base": BASE_POINTS, "per_friend": PER_FRIEND, "friend_cap": FRIEND_CAP,
                     "friend_active_days": FRIEND_ACTIVE_DAYS, "streak_every": STREAK_EVERY,
                     "streak_bonus": STREAK_BONUS},
           "landmarks": LANDMARKS, "merchants": merchants, "user": None}
    if not u:
        out["lit"] = []
        out["next_landmark"] = LANDMARKS[0]
        return out
    uid = u["id"]
    try:
        from me import _touch_device
        _touch_device(conn, uid, req)
    except Exception:  # noqa: BLE001
        pass
    _expire_codes(conn, uid)
    taps = q(conn, "SELECT day, seq, landmark, points, merchant_id FROM ls_taps WHERE user_id=%s ORDER BY seq", (uid,))
    lit_keys = []
    for t in taps:
        if t["landmark"] not in lit_keys:
            lit_keys.append(t["landmark"])
    tapped_today = any(t["day"] == today for t in taps)
    calc = _tap_calc(conn, uid, today)
    shops = SP.shop_balances(conn, uid)
    mdays = _month_days(conn, uid, year, month)
    all_days = [r["day"] for r in q(conn, "SELECT day FROM ls_taps WHERE user_id=%s ORDER BY day DESC LIMIT 400", (uid,))]
    streak_now = calc["streak"] - 1 if not tapped_today else calc["streak"]
    if tapped_today:
        row = q(conn, "SELECT streak FROM ls_taps WHERE user_id=%s AND day=%s", (uid, today), one=True)
        streak_now = int(row["streak"])
    out["user"] = {"id": uid, "nickname": u["nickname"]}
    out.update({
        "tapped_today": tapped_today,
        "total_taps": len(taps),
        "lit": lit_keys,
        "next_landmark": _landmark(len(taps)),
        "streak": streak_now,
        "friends": calc["friends"],
        "active_friends": calc["active_friends"],
        "counted_friends": calc["counted_friends"],
        "bonus": calc["bonus"],
        "base_now": calc["base_now"],
        "today_points": (int([t for t in taps if t["day"] == today][0]["points"]) if tapped_today else calc["today_points"]),
        "shops": shops,
        "total": sum(s["balance"] for s in shops),
        "calendar": {"year": year, "month": month, "days": mdays,
                     "days_in_month": _cal.monthrange(year, month)[1],
                     "first_weekday": datetime.date(year, month, 1).weekday()},
        "recent_days": [d.isoformat() for d in all_days[:60]],
    })
    try:
        from me import _code
        out["invite_code"] = _code(conn, uid)
    except Exception:  # noqa: BLE001
        out["invite_code"] = None
    return out


# ---------------- 接口 ----------------
@router.get("/api/light-seoul/status")
def api_ls_status(req: Request, year: int = 0, month: int = 0):
    _need_enabled()
    if not (1 <= month <= 12 and 2020 <= year <= 2100):
        year = month = 0
    with db() as conn:
        return status_payload(conn, req, year or None, month or None)


@router.post("/api/light-seoul/tap")
async def api_ls_tap(req: Request):
    _need_enabled()
    csrf(req)
    d = await _json(req)
    with db() as conn:
        u = need_user(conn, req)
        uid = u["id"]
        limit("lstap:" + str(uid), 10, 60, "操作太频繁，请稍后再试")
        limit("lstapip:" + ip_of(req), 60, 60, "操作太频繁，请稍后再试")
        mid = int(d.get("merchant_id") or 0)
        m = q(conn, "SELECT id, name FROM tp_merchants WHERE id=%s AND active", (mid,), one=True)
        if not m:
            raise HTTPException(400, "请选择一家合作店铺")
        q(conn, "SELECT id FROM c_users WHERE id=%s FOR UPDATE", (uid,), one=True)
        try:
            from me import _touch_device
            _touch_device(conn, uid, req)
        except Exception:  # noqa: BLE001
            pass
        today = kst_today()
        prev = q(conn, "SELECT * FROM ls_taps WHERE user_id=%s AND day=%s", (uid, today), one=True)
        if prev:
            out = status_payload(conn, req)
            out.update({"ok": True, "already": True, "awarded": 0, "reason": "今天已经点亮过了，明天再来"})
            return out
        calc = _tap_calc(conn, uid, today)
        seq = int(q(conn, "SELECT count(*) AS n FROM ls_taps WHERE user_id=%s", (uid,), one=True)["n"]) + 1
        lm = _landmark(seq - 1)
        pts = calc["today_points"]
        exp = _expiry_for(conn, mid)
        note = "点亮首尔 · %s" % lm["name"]
        if calc["bonus"]:
            note += "（含好友加速 +%d）" % calc["bonus"]
        if calc["streak_bonus"]:
            note += "（连续 %d 天 +%d）" % (calc["streak"], calc["streak_bonus"])
        import light_seoul_pool as POOL
        POOL.lock_pool(conn)
        pts = POOL.allowance(conn, pts)
        lid = None
        if pts > 0:
            lid = _ledger_insert(conn, uid, mid, pts, "ls_tap", note, exp, idem="ls_tap:%d" % seq)
        POOL.record(conn, uid, "ls_tap", pts, POOL.halving_level(POOL.released(conn)))
        q(conn, """INSERT INTO ls_taps(user_id,day,seq,landmark,merchant_id,base_points,friends,bonus_points,streak,streak_bonus,points,ledger_id,dev_hash)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
          (uid, today, seq, lm["key"], mid, BASE_POINTS, calc["counted_friends"], calc["bonus"], calc["streak"],
           calc["streak_bonus"], pts, lid, _dev_hash(req)))
        inv_reward = None
        if seq == 1:
            inv_reward = POOL.invite_reward_on_first_tap(conn, uid, mid, _ledger_insert, _expiry_for)
        out = status_payload(conn, req)
        if inv_reward:
            out["invite_reward"] = inv_reward
        out.update({"ok": True, "already": False, "awarded": pts, "landmark": lm, "merchant": m["name"],
                    "reason": "点亮了%s，获得 %d %s（%s）" % (lm["name"], pts, UNIT, m["name"])})
        return out


@router.get("/api/light-seoul/history")
def api_ls_history(req: Request):
    _need_enabled()
    with db() as conn:
        return history_core(conn, req)


def history_core(conn, req):
    """亮点明细：两边前端共用。"""
    if True:
        u = need_user(conn, req)
        _expire_codes(conn, u["id"])
        rows = q(conn, """SELECT l.id, l.merchant_id, l.points, l.kind, l.note, l.expires_at, l.created_at, m.name AS merchant
                          FROM tp_shop_ledger l JOIN tp_merchants m ON m.id=l.merchant_id
                          WHERE l.user_id=%s ORDER BY l.id DESC LIMIT 100""", (u["id"],))
        labels = dict(SP.LABELS)
        labels.update({"ls_tap": "点亮首尔", "ls_redeem": "本店抵扣", "ls_redeem_refund": "抵扣码过期退回",
                     "ls_invite_inviter": "邀请奖励", "ls_invite_invitee": "受邀奖励",
                     "ls_quiz": "每日问答", "ls_route": "集章路线奖励",
                     "ld_guide_read": "阅读攻略", "ld_review": "写点评", "ld_shop_visit": "到店扫码",
                     "ld_booking": "完成预约",
                     "ld_promo_content": "推广员·原创内容", "ld_promo_shop_visit": "推广员·到店核销",
                     "ld_photo_checkin": "拍照打卡", "ld_photo_checkin_revoke": "拍照打卡作废"})
        return {"unit": UNIT, "history": [{
            "id": r["id"], "merchant_id": r["merchant_id"], "merchant": r["merchant"], "kind": r["kind"],
            "label": labels.get(r["kind"], r["kind"]), "points": int(r["points"]), "note": r["note"],
            "expires_at": r["expires_at"].astimezone(KST).date().isoformat() if r["expires_at"] else None,
            "time": r["created_at"].astimezone(KST).strftime("%Y-%m-%d %H:%M"),
        } for r in rows]}


def _offers(conn, mid):
    return q(conn, "SELECT id, title, terms, cost, funded_by FROM ls_offers WHERE merchant_id=%s AND active ORDER BY cost, id", (mid,))


@router.get("/api/light-seoul/shops")
def api_ls_shops(req: Request):
    _need_enabled()
    with db() as conn:
        u = current_user(conn, req)
        bal = {}
        if u:
            bal = {s["merchant_id"]: s for s in SP.shop_balances(conn, u["id"])}
        out = []
        for m in _merchants(conn):
            offers = _offers(conn, m["id"])
            b = bal.get(m["id"])
            row = _enrich_shop(m)
            row.update({"balance": int(b["balance"]) if b else 0, "next_expiry": b["next_expiry"] if b else None,
                        "offers": len(offers), "min_cost": min([int(o["cost"]) for o in offers], default=None)})
            out.append(row)
        return {"unit": UNIT, "logged_in": bool(u), "shops": out, "disclaimer": DISCLAIMER}


@router.get("/api/light-seoul/shop/{slug}")
def api_ls_shop(req: Request, slug: str):
    _need_enabled()
    with db() as conn:
        m = q(conn, "SELECT id, slug, name, area, points_cat, link FROM tp_merchants WHERE slug=%s AND active", (slug,), one=True)
        if not m:
            raise HTTPException(404, "店铺不存在")
        u = current_user(conn, req)
        _expire_codes(conn, u["id"] if u else None)
        balance = SP.balance(conn, u["id"], m["id"]) if u else 0
        codes = []
        if u:
            codes = q(conn, """SELECT r.id, r.code, r.cost, r.status, r.expires_at, o.title FROM ls_redemptions r
                               JOIN ls_offers o ON o.id=r.offer_id
                               WHERE r.user_id=%s AND r.merchant_id=%s ORDER BY r.id DESC LIMIT 20""", (u["id"], m["id"]))
        shop = _enrich_shop(m)
        shop["expiry_months"] = SP.expiry_months(m)
        return {"unit": UNIT, "logged_in": bool(u), "disclaimer": DISCLAIMER,
                "shop": shop,
                "balance": int(balance),
                "offers": [{"id": o["id"], "title": o["title"], "terms": o["terms"], "cost": int(o["cost"]),
                            "funded_by": o.get("funded_by") or "platform"}
                           for o in _offers(conn, m["id"])],
                "codes": [{"id": c["id"], "code": c["code"], "cost": int(c["cost"]), "status": c["status"],
                           "title": c["title"],
                           "expires": c["expires_at"].astimezone(KST).strftime("%Y-%m-%d")} for c in codes]}


def _new_code(conn):
    for _ in range(30):
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
        if not q(conn, "SELECT 1 AS x FROM ls_redemptions WHERE code=%s", (code,), one=True):
            return code
    raise HTTPException(500, "生成抵扣码失败，请重试")


@router.post("/api/light-seoul/redeem")
async def api_ls_redeem(req: Request):
    _need_enabled()
    csrf(req)
    d = await _json(req)
    with db() as conn:
        return redeem_core(conn, req, d)


def redeem_core(conn, req, d):
    """本店抵扣核心逻辑：/api/light-seoul/redeem 与共用账本 /api/liangdian/redeem 都调用这里。"""
    idem = str(d.get("idempotency_key") or "").strip()[:80] or None
    if True:
        u = need_user(conn, req)
        uid = u["id"]
        limit("lsred:" + str(uid), 10, 60, "操作太频繁，请稍后再试")
        offer = q(conn, """SELECT o.*, m.name AS merchant, m.active AS m_active FROM ls_offers o
                           JOIN tp_merchants m ON m.id=o.merchant_id WHERE o.id=%s""",
                  (int(d.get("offer_id") or 0),), one=True)
        if not offer or not offer["active"] or not offer["m_active"]:
            raise HTTPException(404, "这个抵扣项目不存在或已下架")
        mid = offer["merchant_id"]
        q(conn, "SELECT id FROM c_users WHERE id=%s FOR UPDATE", (uid,), one=True)
        _expire_codes(conn, uid)
        if idem:
            prev = q(conn, "SELECT code FROM ls_redemptions WHERE user_id=%s AND idempotency_key=%s", (uid, idem), one=True)
            if prev:
                return {"ok": True, "already": True, "code": prev["code"]}
        SP.enforce(conn, uid, mid)
        bal = SP.balance(conn, uid, mid)
        cost = int(offer["cost"])
        if bal < cost:
            raise HTTPException(400, "这家店的%s不够（需要 %d，现有 %d）。别家店的%s不能在这里用。" % (UNIT, cost, bal, UNIT))
        code = _new_code(conn)
        exp = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=REDEEM_CODE_DAYS)
        lid = _ledger_insert(conn, uid, mid, -cost, "ls_redeem", "抵扣：%s" % offer["title"])
        q(conn, """INSERT INTO ls_redemptions(user_id,merchant_id,offer_id,cost,code,expires_at,idempotency_key)
                   VALUES (%s,%s,%s,%s,%s,%s,%s)""", (uid, mid, offer["id"], cost, code, exp, idem))
        return {"ok": True, "already": False, "code": code, "cost": cost, "title": offer["title"],
                "merchant": offer["merchant"], "balance": SP.balance(conn, uid, mid),
                "expires": exp.astimezone(KST).strftime("%Y-%m-%d"), "ledger_id": lid}


@router.post("/api/light-seoul/merchant/confirm")
async def api_ls_merchant_confirm(req: Request):
    """店员核销：沿用现有店铺员工登录（店铺码 + PIN）。只能核销本店的抵扣码。"""
    _need_enabled()
    csrf(req)
    d = await _json(req)
    from travel_points import need_merchant
    code = re.sub(r"[\s-]", "", str(d.get("code") or "")).upper()[:16]
    with db() as conn:
        m = need_merchant(conn, req)
        limit("lsmc:" + str(m["id"]), 60, 600, "操作太频繁，请稍后再试")
        if not re.fullmatch("[%s]{8}" % CODE_ALPHABET, code):
            raise HTTPException(400, "抵扣码格式不对（8 位）")
        r = q(conn, "SELECT * FROM ls_redemptions WHERE code=%s AND merchant_id=%s FOR UPDATE", (code, m["id"]), one=True)
        if not r:
            raise HTTPException(404, "没有找到本店的这个抵扣码")
        _expire_codes(conn, r["user_id"])
        r = q(conn, "SELECT r.*, o.title FROM ls_redemptions r JOIN ls_offers o ON o.id=r.offer_id WHERE r.id=%s",
              (r["id"],), one=True)
        if r["status"] != "issued":
            raise HTTPException(400, {"redeemed": "这个抵扣码已经核销过了", "expired": "这个抵扣码已过期，亮点已退回用户"}.get(
                r["status"], "这个抵扣码不可用"))
        staff = m.get("_staff") or "staff"
        q(conn, "UPDATE ls_redemptions SET status='redeemed', redeemed_at=now(), redeemed_by=%s WHERE id=%s",
          (staff, r["id"]))
        promo = None
        try:
            from liangdian_promoter import on_redemption_confirmed
            promo = on_redemption_confirmed(conn, r["user_id"], m["id"], staff)
        except Exception:  # noqa: BLE001
            promo = None
        out = {"ok": True, "title": r["title"], "cost": int(r["cost"]),
               "message": "核销成功：" + r["title"] + "（首期由旅韩助手补贴，本店无需出资）"}
        if promo:
            out["promoter"] = promo
        return out




# ---------------- 管理员：把站内已有店铺开通为亮点合作店、配置平台补贴抵扣项目 ----------------
_DEFAULT_OFFER_TITLE = "本店抵扣"
_DEFAULT_OFFER_TERMS = "到店出示抵扣码给店员核销。本档由旅韩助手补贴，店铺无需出资。"
_POINTS_CATS = {"restaurant", "food", "cafe", "skincare", "beauty", "cosmetics"}


def _admin_reason(d, minlen=4):
    from travel_points import _reason
    return _reason(d, minlen)


@router.post("/api/admin/light-seoul/partner")
async def api_admin_ls_partner(req: Request):
    """用旅韩助手已有的美食/景点/购物资料开通亮点合作店。不加收店铺费用，抵扣默认由平台补贴。"""
    csrf(req)
    from community import need_admin, clean_text, hash_pw
    d = await _json(req)
    with db() as conn:
        need_admin(conn, req)
    kind = str(d.get("catalog") or d.get("kind") or "food").strip().lower()
    item_id = str(d.get("item_id") or "").strip()
    item = catalog_item(kind, item_id)
    if not item:
        raise HTTPException(404, "找不到这个店铺或景点资料")
    slug = str(d.get("slug") or item_id).strip().lower()
    if not re.fullmatch(r"[a-z0-9-]{2,40}", slug):
        raise HTTPException(400, "店铺码只能用小写字母、数字和横线（2–40 位）")
    pin = str(d.get("pin") or "")
    if pin and not re.fullmatch(r"\d{6,12}", pin):
        raise HTTPException(400, "PIN 需为 6–12 位数字")
    points_cat = str(d.get("points_cat") or ("restaurant" if kind == "food" else "")).strip().lower()
    if points_cat and points_cat not in _POINTS_CATS:
        raise HTTPException(400, "类目不对")
    reason = _admin_reason(d)
    # 区域尽量用资料里的短名（如「中区 明洞」取明洞）
    area = str(d.get("area") or item["area"] or "").strip()
    if " " in area:
        area = area.split()[-1]
    name = clean_text(d.get("name") or item["name"], 40, "店名")
    area = clean_text(area, 20, "区域", 0)
    link = item["href"]
    make_offer = d.get("create_offer", True)
    with db() as conn:
        need_admin(conn, req)
        row = q(conn, """INSERT INTO tp_merchants(slug,name,area,link,active,points_cat)
                         VALUES (%s,%s,%s,%s,%s,%s)
                         ON CONFLICT (slug) DO UPDATE SET name=EXCLUDED.name, area=EXCLUDED.area,
                         link=EXCLUDED.link, active=EXCLUDED.active, points_cat=EXCLUDED.points_cat
                         RETURNING id""",
                (slug, name, area, link, bool(d.get("active", True)), points_cat), one=True)
        mid = row["id"]
        # 明确保持店铺无需出资：不开按金额抵扣、推广费保持默认 0，不改结算字段。
        if pin:
            q(conn, "UPDATE tp_merchants SET pin_hash=%s, pin_fail=0, locked_until=NULL, qr_version=qr_version+1 WHERE id=%s",
              (hash_pw(pin), mid))
        offer_id = None
        if make_offer:
            title = clean_text(d.get("offer_title") or _DEFAULT_OFFER_TITLE, 40, "抵扣项目")
            terms = clean_text(d.get("offer_terms") or _DEFAULT_OFFER_TERMS, 200, "说明", 0)
            try:
                cost = int(d.get("offer_cost") or BASE_POINTS)
            except Exception:
                raise HTTPException(400, "亮点数量不对")
            if not (0 < cost <= 1000000):
                raise HTTPException(400, "亮点数量不对")
            existing = q(conn, "SELECT id FROM ls_offers WHERE merchant_id=%s AND title=%s ORDER BY id LIMIT 1",
                         (mid, title), one=True)
            if existing:
                q(conn, "UPDATE ls_offers SET terms=%s, cost=%s, active=TRUE, funded_by='platform' WHERE id=%s",
                  (terms, cost, existing["id"]))
                offer_id = existing["id"]
            else:
                offer_id = q(conn, """INSERT INTO ls_offers(merchant_id,title,terms,cost,active,funded_by)
                                      VALUES (%s,%s,%s,%s,TRUE,'platform') RETURNING id""",
                             (mid, title, terms, cost), one=True)["id"]
        q(conn, "INSERT INTO tp_admin_log(action,target,reason) VALUES ('ls_partner',%s,%s)",
          ("merchant:%s catalog=%s:%s offer=%s" % (slug, kind, item_id, offer_id or "-"), reason))
    return {"ok": True, "id": mid, "slug": slug, "name": name, "link": link, "offer_id": offer_id,
            "funded_by": "platform", "amount_redeem": False, "promo_fee_bp": 0}


@router.post("/api/admin/light-seoul/offer")
async def api_admin_ls_offer(req: Request):
    csrf(req)
    from community import need_admin, clean_text
    d = await _json(req)
    with db() as conn:
        need_admin(conn, req)
    mid = int(d.get("merchant_id") or 0)
    if not mid:
        raise HTTPException(400, "请选择店铺")
    title = clean_text(d.get("title") or _DEFAULT_OFFER_TITLE, 40, "抵扣项目")
    terms = clean_text(d.get("terms") or _DEFAULT_OFFER_TERMS, 200, "说明", 0)
    try:
        cost = int(d.get("cost") or 0)
    except Exception:
        raise HTTPException(400, "亮点数量不对")
    if not (0 < cost <= 1000000):
        raise HTTPException(400, "亮点数量不对")
    funded = str(d.get("funded_by") or "platform").strip().lower()
    if funded not in ("platform", "merchant"):
        raise HTTPException(400, "出资方只能是 platform 或 merchant")
    # 首期只开平台补贴；若明确传入 merchant，仍允许记下，但不在开通接口里默认使用。
    reason = _admin_reason(d)
    active = bool(d.get("active", True))
    with db() as conn:
        need_admin(conn, req)
        if not q(conn, "SELECT id FROM tp_merchants WHERE id=%s", (mid,), one=True):
            raise HTTPException(404, "店铺不存在")
        oid = int(d.get("id") or 0)
        if oid:
            row = q(conn, """UPDATE ls_offers SET title=%s, terms=%s, cost=%s, active=%s, funded_by=%s
                             WHERE id=%s AND merchant_id=%s RETURNING id""",
                    (title, terms, cost, active, funded, oid, mid), one=True)
            if not row:
                raise HTTPException(404, "抵扣项目不存在")
        else:
            row = q(conn, """INSERT INTO ls_offers(merchant_id,title,terms,cost,active,funded_by)
                             VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
                    (mid, title, terms, cost, active, funded), one=True)
        q(conn, "INSERT INTO tp_admin_log(action,target,amount,reason) VALUES ('ls_offer',%s,%s,%s)",
          ("merchant:%s offer:%s" % (mid, row["id"]), cost, reason))
    return {"ok": True, "id": row["id"], "funded_by": funded}


# ---------------- 页面 ----------------
@router.get("/light-seoul/quiz", response_class=HTMLResponse)
def p_ls_quiz():
    if not games_enabled():
        raise HTTPException(404, "页面不存在")
    return _html("light-seoul-quiz.html")


@router.get("/light-seoul/stamps", response_class=HTMLResponse)
def p_ls_stamps():
    if not games_enabled():
        raise HTTPException(404, "页面不存在")
    return _html("light-seoul-stamps.html")


_FAV = """<link rel="icon" href="/static/light-seoul/brand/favicon.ico" sizes="any">
<link rel="icon" type="image/png" sizes="32x32" href="/static/light-seoul/brand/badge-32.png">
<link rel="apple-touch-icon" href="/static/light-seoul/brand/apple-touch-icon.png">
"""


# 公开上线后可被收录的页面（首页、合作店铺、地标）；登录、钱包、日历、邀请、推广员等个人页保持 noindex。
_INDEXABLE = {"light-seoul.html", "light-seoul-shops.html", "light-seoul-shop.html", "light-seoul-landmark.html"}


def _html(name, index=None):
    _need_enabled()
    if index is None:
        index = name in _INDEXABLE
    resp = _page(name, None, extra={"index": bool(index)})
    resp.headers["X-Robots-Tag"] = "index,follow" if index else "noindex,nofollow"
    body = resp.body
    if isinstance(body, (bytes, bytearray)):
        html = body.decode("utf-8")
        html = html.replace("/static/light-seoul/ls.css?v=1", "/static/light-seoul/ls.css?v=3")
        html = html.replace("/static/light-seoul/ls.js?v=1", "/static/light-seoul/ls.js?v=3")
        html = html.replace("/static/light-seoul/ls.js?v=2", "/static/light-seoul/ls.js?v=3")
        html = html.replace("/static/light-seoul/ls.css?v=2", "/static/light-seoul/ls.css?v=3")
        if 'rel="icon"' not in html and "</head>" in html:
            html = html.replace("</head>", _FAV + "</head>", 1)
        return HTMLResponse(html, headers={k: v for k, v in resp.headers.items() if k.lower() not in ("content-length", "content-type")}, status_code=resp.status_code)
    return resp


@router.get("/light-seoul", response_class=HTMLResponse)
def p_light_seoul():
    return _html("light-seoul.html")


@router.get("/light-seoul/wallet", response_class=HTMLResponse)
def p_ls_wallet():
    return _html("light-seoul-wallet.html")


@router.get("/light-seoul/calendar", response_class=HTMLResponse)
def p_ls_calendar():
    return _html("light-seoul-calendar.html")


@router.get("/light-seoul/invite", response_class=HTMLResponse)
def p_ls_invite():
    return _html("light-seoul-invite.html")


@router.get("/light-seoul/shops", response_class=HTMLResponse)
def p_ls_shops():
    return _html("light-seoul-shops.html")


@router.get("/light-seoul/shop/{slug}", response_class=HTMLResponse)
def p_ls_shop(slug: str):
    return _html("light-seoul-shop.html")


@router.get("/light-seoul/login", response_class=HTMLResponse)
def p_ls_login():
    return _html("light-seoul-login.html")


from light_seoul_games import router as _games_router, MIGRATE_LS_GAMES   # noqa: E402,F401
router.include_router(_games_router)

from light_seoul_pool import router as _pool_router, MIGRATE_LS_POOL   # noqa: E402,F401
router.include_router(_pool_router)

from liangdian_shared import router as _shared_router, MIGRATE_LD_SHARED   # noqa: E402,F401
router.include_router(_shared_router)

from liangdian_promoter import router as _promoter_router, MIGRATE_LD_PROMOTER   # noqa: E402,F401
router.include_router(_promoter_router)

from liangdian_bridge import router as _bridge_router, MIGRATE_LD_BRIDGE   # noqa: E402,F401
router.include_router(_bridge_router)
