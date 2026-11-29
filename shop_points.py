"""旅韩积分 · 按店分账（各店自行发放，只能在发放该积分的店铺抵扣）。

对外名称是「旅韩积分」。平台不发行统一积分，不把过期积分记为平台收入，
不替店家垫付。店家自助发放/核销后台列入后续阶段；本轮提供数据结构与管理员代录入。
"""
from __future__ import annotations

import datetime

from fastapi import APIRouter, HTTPException, Request

from community import _json, _ts, csrf, current_user, db, need_admin, need_user, parse_account, q
from feature_flags import POINTS_PUBLIC_NAME, UNIFIED_POINTS_OFF_MSG

router = APIRouter()

# 类目有效期（月），范围 3–12。
EXPIRY_BY_CAT = {
    "restaurant": 6, "food": 6, "cafe": 6,
    "skincare": 12, "beauty": 12, "cosmetics": 12,
}
DEFAULT_EXPIRY_MONTHS = 12
MIN_EXPIRY, MAX_EXPIRY = 3, 12
ISSUE_MAX = 1_000_000
KST = datetime.timezone(datetime.timedelta(hours=9))

MIGRATE_SHOP_POINTS = """
ALTER TABLE tp_merchants ADD COLUMN IF NOT EXISTS points_cat TEXT NOT NULL DEFAULT '';
ALTER TABLE tp_merchants ADD COLUMN IF NOT EXISTS points_expiry_months INT;
CREATE TABLE IF NOT EXISTS tp_shop_ledger (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT NOT NULL REFERENCES c_users(id) ON DELETE CASCADE,
  merchant_id BIGINT NOT NULL REFERENCES tp_merchants(id),
  points INT NOT NULL,
  kind TEXT NOT NULL,
  note TEXT,
  expires_at TIMESTAMPTZ,
  actor TEXT,
  idempotency_key TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS tp_shop_ledger_user_idx ON tp_shop_ledger(user_id, merchant_id, id DESC);
CREATE UNIQUE INDEX IF NOT EXISTS tp_shop_ledger_idem_uidx
  ON tp_shop_ledger(user_id, idempotency_key) WHERE idempotency_key IS NOT NULL AND idempotency_key <> '';
"""

LABELS = {
    "issue": "店铺发放",
    "redeem": "本店抵扣",
    "redeem_refund": "抵扣退回",
    "expire": "积分过期",
    "admin_adjust": "管理员调整",
}


def clamp_months(n, default=DEFAULT_EXPIRY_MONTHS):
    try:
        v = int(n)
    except (TypeError, ValueError):
        return default
    return v if MIN_EXPIRY <= v <= MAX_EXPIRY else default


def expiry_months(merchant):
    if not merchant:
        return DEFAULT_EXPIRY_MONTHS
    raw = merchant.get("points_expiry_months")
    if raw is not None:
        return clamp_months(raw)
    cat = (merchant.get("points_cat") or "").strip().lower()
    return clamp_months(EXPIRY_BY_CAT.get(cat, DEFAULT_EXPIRY_MONTHS))


def _merchant(conn, mid, lock=False):
    sql = "SELECT * FROM tp_merchants WHERE id=%s"
    if lock:
        sql += " FOR UPDATE"
    return q(conn, sql, (mid,), one=True)


def balance(conn, uid, merchant_id):
    r = q(conn, """SELECT COALESCE(SUM(points),0) AS n FROM tp_shop_ledger
                   WHERE user_id=%s AND merchant_id=%s""", (uid, merchant_id), one=True)
    return int(r["n"] if r else 0)


def _lots(conn, uid, merchant_id):
    """[(id, created_at, points, remaining, expires_at)] FIFO after applying negatives."""
    pos = q(conn, """SELECT id, created_at, points, expires_at FROM tp_shop_ledger
                     WHERE user_id=%s AND merchant_id=%s AND points>0 ORDER BY created_at, id""",
            (uid, merchant_id))
    used = -int(q(conn, """SELECT COALESCE(SUM(points),0) AS s FROM tp_shop_ledger
                           WHERE user_id=%s AND merchant_id=%s AND points<0""",
                  (uid, merchant_id), one=True)["s"])
    out = []
    for r in pos:
        take = min(used, int(r["points"]))
        used -= take
        out.append((r["id"], r["created_at"], int(r["points"]), int(r["points"]) - take, r["expires_at"]))
    return out


def enforce(conn, uid, merchant_id):
    """过期未用完的批次记负数流水。不记平台收入。"""
    now = datetime.datetime.now(datetime.timezone.utc)
    expired = sum(rem for _, _, _, rem, exp in _lots(conn, uid, merchant_id)
                  if rem > 0 and exp is not None and exp <= now)
    if expired > 0:
        q(conn, """INSERT INTO tp_shop_ledger(user_id,merchant_id,points,kind,note)
                   VALUES (%s,%s,%s,'expire',%s)""",
          (uid, merchant_id, -expired, "旅韩积分过期（发放店未使用）"))
    return expired


def enforce_user(conn, uid):
    mids = q(conn, "SELECT DISTINCT merchant_id FROM tp_shop_ledger WHERE user_id=%s", (uid,))
    n = 0
    for r in mids:
        n += enforce(conn, uid, r["merchant_id"])
    return n


def shop_balances(conn, uid):
    enforce_user(conn, uid)
    rows = q(conn, """SELECT l.merchant_id, m.name, m.slug, m.area, m.points_cat,
                             COALESCE(SUM(l.points),0)::int AS balance
                      FROM tp_shop_ledger l
                      JOIN tp_merchants m ON m.id=l.merchant_id
                      WHERE l.user_id=%s
                      GROUP BY l.merchant_id, m.name, m.slug, m.area, m.points_cat
                      HAVING SUM(l.points) <> 0
                      ORDER BY m.name, l.merchant_id""", (uid,))
    out = []
    for r in rows:
        nxt = None
        for _id, _ts0, _pts, rem, exp in _lots(conn, uid, r["merchant_id"]):
            if rem > 0 and exp is not None:
                d = exp.astimezone(KST).date().isoformat()
                if nxt is None or d < nxt:
                    nxt = d
        out.append({
            "merchant_id": r["merchant_id"], "merchant": r["name"], "slug": r["slug"],
            "area": r["area"], "category": r["points_cat"] or "",
            "balance": int(r["balance"]), "next_expiry": nxt,
        })
    return out


def total(conn, uid):
    return sum(x["balance"] for x in shop_balances(conn, uid))


def history(conn, uid, limit=50):
    rows = q(conn, """SELECT l.id,l.merchant_id,l.points,l.kind,l.note,l.expires_at,l.created_at,m.name AS merchant
                      FROM tp_shop_ledger l JOIN tp_merchants m ON m.id=l.merchant_id
                      WHERE l.user_id=%s ORDER BY l.id DESC LIMIT %s""", (uid, limit))
    return [{
        "id": r["id"], "merchant_id": r["merchant_id"], "merchant": r["merchant"],
        "kind": r["kind"], "label": LABELS.get(r["kind"], r["kind"]),
        "points": r["points"], "note": r["note"],
        "expires_at": _ts(r["expires_at"]) if r["expires_at"] else None,
        "time": _ts(r["created_at"]),
    } for r in rows]


def issue(conn, uid, merchant_id, points, *, note="", actor="admin", months=None, idem=None):
    pts = int(points)
    if pts == 0:
        raise HTTPException(400, "积分数量不能为 0")
    if abs(pts) > ISSUE_MAX:
        raise HTTPException(400, "单次发放超出上限")
    m = _merchant(conn, merchant_id, lock=True)
    if not m:
        raise HTTPException(404, "店铺不存在")
    q(conn, "SELECT id FROM c_users WHERE id=%s FOR UPDATE", (uid,), one=True)
    if idem:
        prev = q(conn, """SELECT id,points FROM tp_shop_ledger
                          WHERE user_id=%s AND idempotency_key=%s""", (uid, idem), one=True)
        if prev:
            return {"ok": True, "already": True, "ledger_id": prev["id"],
                    "awarded": 0, "balance": balance(conn, uid, merchant_id)}
    exp = None
    if pts > 0:
        mo = clamp_months(months, expiry_months(m)) if months is not None else expiry_months(m)
        exp = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=mo * 30)
    if pts < 0:
        enforce(conn, uid, merchant_id)
        if balance(conn, uid, merchant_id) + pts < 0:
            raise HTTPException(400, "该店积分不足，无法扣减")
    row = q(conn, """INSERT INTO tp_shop_ledger(user_id,merchant_id,points,kind,note,expires_at,actor,idempotency_key)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (uid, merchant_id, pts, "admin_adjust" if pts < 0 else "issue",
             (note or ("管理员代录入旅韩积分" if pts > 0 else "管理员扣减旅韩积分"))[:200],
             exp, (actor or "admin")[:80], idem), one=True)
    return {"ok": True, "already": False, "ledger_id": row["id"], "awarded": pts,
            "balance": balance(conn, uid, merchant_id), "expires_at": _ts(exp) if exp else None,
            "merchant": m["name"], "merchant_id": m["id"]}


def payload_for(conn, uid):
    shops = shop_balances(conn, uid)
    return {
        "name": POINTS_PUBLIC_NAME,
        "disclaimer": UNIFIED_POINTS_OFF_MSG,
        "shop_points": shops,
        "shop_points_total": sum(x["balance"] for x in shops),
        "shop_history": history(conn, uid),
    }


def _find_user(conn, raw):
    s = str(raw or "").strip()
    if not s:
        raise HTTPException(400, "请填写用户账号或编号")
    if s.isdigit():
        u = q(conn, "SELECT id,nickname FROM c_users WHERE id=%s", (int(s),), one=True)
        if u:
            return u
    try:
        kind, ident = parse_account(s)
    except HTTPException:
        kind, ident = None, None
    if kind == "email":
        u = q(conn, "SELECT id,nickname FROM c_users WHERE email=%s", (ident,), one=True)
        if u:
            return u
    if kind == "phone":
        u = q(conn, "SELECT id,nickname FROM c_users WHERE phone=%s", (ident,), one=True)
        if u:
            return u
    raise HTTPException(404, "找不到这个用户")


@router.get("/api/tp/shop-points")
def api_tp_shop_points(req: Request):
    with db() as conn:
        u = need_user(conn, req)
        return payload_for(conn, u["id"])


@router.get("/api/admin/tp/shop-points")
def api_admin_shop_points(req: Request, account: str = "", merchant_id: int = 0):
    with db() as conn:
        need_admin(conn, req)
        if not account:
            merchants = q(conn, "SELECT id,slug,name,area,points_cat,points_expiry_months,active FROM tp_merchants ORDER BY id")
            return {"merchants": [dict(r) for r in merchants], "expiry_defaults": EXPIRY_BY_CAT,
                    "default_months": DEFAULT_EXPIRY_MONTHS}
        u = _find_user(conn, account)
        shops = shop_balances(conn, u["id"])
        if merchant_id:
            shops = [s for s in shops if s["merchant_id"] == merchant_id]
        return {"user_id": u["id"], "nickname": u["nickname"], "shop_points": shops,
                "total": sum(s["balance"] for s in shops), "history": history(conn, u["id"])}


@router.post("/api/admin/tp/shop-issue")
async def api_admin_shop_issue(req: Request):
    csrf(req)
    d = await _json(req)
    mid = int(d.get("merchant_id") or 0)
    pts = int(d.get("points") or 0)
    months = d.get("months")
    note = str(d.get("note") or "").strip()[:200]
    idem = str(d.get("idempotency_key") or "").strip()[:80] or None
    if not mid:
        raise HTTPException(400, "请选择店铺")
    if not note:
        raise HTTPException(400, "请填写理由")
    with db() as conn:
        need_admin(conn, req)
        u = _find_user(conn, d.get("account") or d.get("user") or d.get("user_id"))
        res = issue(conn, u["id"], mid, pts, note=note, actor="admin", months=months, idem=idem)
        q(conn, """INSERT INTO tp_admin_log(action,user_id,target,amount,reason)
                   VALUES ('shop_issue',%s,%s,%s,%s)""",
          (u["id"], "merchant:%s" % mid, pts, note))
        res["user_id"] = u["id"]
        return res
