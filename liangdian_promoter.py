"""「亮点推广员」样板：预算旅行的学生申请推广，审核通过后获得个人推广码。

只在两种情况下发放亮点：
  (a) 本人原创的打卡攻略 / 点评通过审核；
  (b) 顾客使用其推广码到合作店铺，并经店员核销或确认到店。
一层、不因发展其他推广员获奖、不可兑现转让。防刷：自己的码、同一设备不计。
开关跟随 LIGHT_SEOUL_PROTO。
"""
from __future__ import annotations

import datetime
import secrets

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from community import KST, _json, csrf, current_user, db, is_admin, limit, need_user, q  # noqa: E402
import shop_points as SP  # noqa: E402
import light_seoul as LS  # noqa: E402

router = APIRouter()

CONTENT_POINTS = 30
CONTENT_DAY_CAP = 3
CONTENT_MONTH_CAP = 20
VISIT_POINTS = 20
VISIT_DAY_CAP = 5
VISIT_MONTH_CAP = 30
CODE_ABC = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

MIGRATE_LD_PROMOTER = """
CREATE TABLE IF NOT EXISTS ld_promoters (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT NOT NULL UNIQUE REFERENCES c_users(id) ON DELETE CASCADE,
  code TEXT UNIQUE,
  status TEXT NOT NULL DEFAULT 'pending',
  is_student BOOLEAN NOT NULL DEFAULT TRUE,
  school TEXT NOT NULL DEFAULT '',
  apply_note TEXT NOT NULL DEFAULT '',
  review_note TEXT NOT NULL DEFAULT '',
  reviewed_at TIMESTAMPTZ,
  reviewed_by TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS ld_promoter_content (
  id BIGSERIAL PRIMARY KEY,
  promoter_id BIGINT NOT NULL REFERENCES ld_promoters(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  body TEXT NOT NULL DEFAULT '',
  merchant_id BIGINT REFERENCES tp_merchants(id),
  status TEXT NOT NULL DEFAULT 'pending',
  review_note TEXT NOT NULL DEFAULT '',
  reviewed_at TIMESTAMPTZ,
  reward_points INT NOT NULL DEFAULT 0,
  ledger_id BIGINT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS ld_promo_visits (
  id BIGSERIAL PRIMARY KEY,
  promoter_id BIGINT NOT NULL REFERENCES ld_promoters(id) ON DELETE CASCADE,
  user_id BIGINT NOT NULL REFERENCES c_users(id) ON DELETE CASCADE,
  merchant_id BIGINT NOT NULL REFERENCES tp_merchants(id),
  status TEXT NOT NULL DEFAULT 'pending',
  exclude_reason TEXT,
  dev_hash TEXT,
  confirmed_at TIMESTAMPTZ,
  confirmed_by TEXT,
  reward_points INT NOT NULL DEFAULT 0,
  ledger_id BIGINT,
  day DATE NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS ld_promo_visits_day_uidx
  ON ld_promo_visits(promoter_id, user_id, merchant_id, day)
  WHERE status IN ('pending', 'confirmed');
CREATE TABLE IF NOT EXISTS ld_promoter_rewards (
  id BIGSERIAL PRIMARY KEY,
  promoter_id BIGINT NOT NULL REFERENCES ld_promoters(id) ON DELETE CASCADE,
  user_id BIGINT NOT NULL REFERENCES c_users(id) ON DELETE CASCADE,
  merchant_id BIGINT NOT NULL REFERENCES tp_merchants(id),
  kind TEXT NOT NULL,
  ref TEXT NOT NULL,
  points INT NOT NULL,
  ledger_id BIGINT,
  day DATE NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (promoter_id, kind, ref)
);
"""


def _need():
    LS._need_enabled()


def _new_code(conn):
    for _ in range(40):
        code = "".join(secrets.choice(CODE_ABC) for _ in range(6))
        if not q(conn, "SELECT 1 AS x FROM ld_promoters WHERE code=%s", (code,), one=True):
            return code
    raise HTTPException(500, "生成推广码失败，请重试")


def _promoter(conn, uid, for_update=False):
    sql = "SELECT * FROM ld_promoters WHERE user_id=%s" + (" FOR UPDATE" if for_update else "")
    return q(conn, sql, (uid,), one=True)


def _approved(conn, uid=None, code=None):
    if code:
        return q(conn, "SELECT * FROM ld_promoters WHERE code=%s AND status='approved'", (code.strip().upper(),), one=True)
    if uid:
        return q(conn, "SELECT * FROM ld_promoters WHERE user_id=%s AND status='approved'", (uid,), one=True)
    return None


def _month_start(today):
    return today.replace(day=1)


def _counts(conn, promoter_id, kind, today):
    day_n = int(q(conn, """SELECT COALESCE(sum(points),0) AS n FROM ld_promoter_rewards
                           WHERE promoter_id=%s AND kind=%s AND day=%s""",
                  (promoter_id, kind, today), one=True)["n"])
    mon_n = int(q(conn, """SELECT COALESCE(sum(points),0) AS n FROM ld_promoter_rewards
                           WHERE promoter_id=%s AND kind=%s AND day>=%s""",
                  (promoter_id, kind, _month_start(today)), one=True)["n"])
    day_c = int(q(conn, """SELECT count(*) AS n FROM ld_promoter_rewards
                           WHERE promoter_id=%s AND kind=%s AND day=%s""",
                  (promoter_id, kind, today), one=True)["n"])
    mon_c = int(q(conn, """SELECT count(*) AS n FROM ld_promoter_rewards
                           WHERE promoter_id=%s AND kind=%s AND day>=%s""",
                  (promoter_id, kind, _month_start(today)), one=True)["n"])
    return {"day_points": day_n, "month_points": mon_n, "day_count": day_c, "month_count": mon_c}


def _cap_ok(kind, counts, want=1):
    if kind == "content":
        if counts["day_count"] + want > CONTENT_DAY_CAP:
            raise HTTPException(400, "今天的原创内容奖励已达上限（每天最多 %d 次）" % CONTENT_DAY_CAP)
        if counts["month_count"] + want > CONTENT_MONTH_CAP:
            raise HTTPException(400, "本月的原创内容奖励已达上限（每月最多 %d 次）" % CONTENT_MONTH_CAP)
    else:
        if counts["day_count"] + want > VISIT_DAY_CAP:
            raise HTTPException(400, "今天的到店核销奖励已达上限（每天最多 %d 次）" % VISIT_DAY_CAP)
        if counts["month_count"] + want > VISIT_MONTH_CAP:
            raise HTTPException(400, "本月的到店核销奖励已达上限（每月最多 %d 次）" % VISIT_MONTH_CAP)


def _grant(conn, promoter, mid, kind, ref, pts, note):
    today = LS.kst_today()
    prev = q(conn, "SELECT points, ledger_id FROM ld_promoter_rewards WHERE promoter_id=%s AND kind=%s AND ref=%s",
             (promoter["id"], kind, ref), one=True)
    if prev:
        return {"ok": True, "already": True, "points": int(prev["points"]), "ledger_id": prev["ledger_id"]}
    _cap_ok(kind, _counts(conn, promoter["id"], kind, today))
    uid = promoter["user_id"]
    lid = LS._ledger_insert(conn, uid, mid, pts, "ld_promo_" + kind, note,
                            LS._expiry_for(conn, mid), idem="ldpromo:%s:%s:%s" % (promoter["id"], kind, ref))
    q(conn, """INSERT INTO ld_promoter_rewards(promoter_id,user_id,merchant_id,kind,ref,points,ledger_id,day)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
      (promoter["id"], uid, mid, kind, ref, pts, lid, today))
    return {"ok": True, "already": False, "points": pts, "ledger_id": lid}


def _rules():
    return {
        "content_points": CONTENT_POINTS, "content_day_cap": CONTENT_DAY_CAP, "content_month_cap": CONTENT_MONTH_CAP,
        "visit_points": VISIT_POINTS, "visit_day_cap": VISIT_DAY_CAP, "visit_month_cap": VISIT_MONTH_CAP,
        "notes": [
            "只奖励本人通过审核的原创打卡攻略或点评，以及顾客使用你的推广码到店并由店员核销或确认的到店。",
            "只算一层：发展其他推广员、或其他推广员带来的顾客，都没有奖励。",
            "自己用自己的码、同一设备上的账号，都不计。",
            "亮点只能在发放它的合作店铺抵扣，不可购买、转让、兑现或提现，不发现金。",
            "请不要诱导分享（例如「分享到群才能领」），邀请请朋友自愿使用。",
            "不做多层团队奖励，避免韩国《访问销售法》上的多层次销售（다단계）风险。",
        ],
    }


def _payload(conn, u):
    p = _promoter(conn, u["id"]) if u else None
    out = {"unit": LS.UNIT, "rules": _rules(), "status": "none", "promoter": None}
    if not p:
        return out
    today = LS.kst_today()
    cc = _counts(conn, p["id"], "content", today)
    vc = _counts(conn, p["id"], "shop_visit", today)
    rows = q(conn, """SELECT r.kind, r.ref, r.points, r.day, r.created_at, m.name AS merchant
                      FROM ld_promoter_rewards r JOIN tp_merchants m ON m.id=r.merchant_id
                      WHERE r.promoter_id=%s ORDER BY r.id DESC LIMIT 50""", (p["id"],))
    labels = {"content": "原创内容", "shop_visit": "到店核销"}
    out["status"] = p["status"]
    out["promoter"] = {
        "id": p["id"], "code": p["code"] if p["status"] == "approved" else None,
        "is_student": bool(p["is_student"]), "school": p["school"],
        "apply_note": p["apply_note"], "review_note": p["review_note"],
        "link": ("/light-seoul/shops?promo=" + p["code"]) if p["status"] == "approved" and p["code"] else None,
        "stats": {
            "content_today": cc["day_count"], "content_month": cc["month_count"],
            "visit_today": vc["day_count"], "visit_month": vc["month_count"],
            "content_points": cc["month_points"], "visit_points": vc["month_points"],
        },
        "history": [{"kind": r["kind"], "label": labels.get(r["kind"], r["kind"]), "ref": r["ref"],
                     "points": int(r["points"]), "merchant": r["merchant"],
                     "day": r["day"].isoformat(),
                     "time": r["created_at"].astimezone(KST).strftime("%Y-%m-%d %H:%M")} for r in rows],
    }
    return out


@router.get("/api/liangdian/promoter/me")
def api_pr_me(req: Request):
    _need()
    with db() as conn:
        u = need_user(conn, req)
        return _payload(conn, u)


@router.post("/api/liangdian/promoter/apply")
async def api_pr_apply(req: Request):
    _need()
    csrf(req)
    d = await _json(req)
    if not d.get("is_student"):
        raise HTTPException(400, "目前只接受在校学生或留学生申请。请确认你是学生后再提交（学生身份先由本人声明，平台再审核）。")
    with db() as conn:
        u = need_user(conn, req)
        limit("ldprapp:" + str(u["id"]), 5, 600, "提交太频繁，请稍后再试")
        q(conn, "SELECT id FROM c_users WHERE id=%s FOR UPDATE", (u["id"],), one=True)
        prev = _promoter(conn, u["id"], for_update=True)
        school = str(d.get("school") or "").strip()[:80]
        note = str(d.get("note") or "").strip()[:300]
        if prev and prev["status"] in ("pending", "approved"):
            raise HTTPException(400, "你已经提交过申请" if prev["status"] == "pending" else "你已经是亮点推广员")
        if prev and prev["status"] in ("rejected", "suspended"):
            q(conn, """UPDATE ld_promoters SET status='pending', is_student=TRUE, school=%s, apply_note=%s,
                       review_note='', reviewed_at=NULL, reviewed_by=NULL WHERE id=%s""",
              (school, note, prev["id"]))
        else:
            q(conn, """INSERT INTO ld_promoters(user_id,status,is_student,school,apply_note)
                       VALUES (%s,'pending',TRUE,%s,%s)""", (u["id"], school, note))
        return _payload(conn, u)


@router.get("/api/liangdian/promoter/lookup")
def api_pr_lookup(req: Request, code: str = ""):
    _need()
    code = (code or "").strip().upper()
    if not code:
        raise HTTPException(400, "请填写推广码")
    with db() as conn:
        p = _approved(conn, code=code)
        if not p:
            raise HTTPException(404, "没有这个推广码，或尚未通过审核")
        u = q(conn, "SELECT nickname FROM c_users WHERE id=%s", (p["user_id"],), one=True)
        return {"code": p["code"], "nickname": LS._mask((u or {}).get("nickname") or "推广员")}


@router.post("/api/liangdian/promoter/content")
async def api_pr_content_submit(req: Request):
    """提交一篇原创打卡攻略，待管理员审核通过后发放亮点。"""
    _need()
    csrf(req)
    d = await _json(req)
    title = str(d.get("title") or "").strip()[:80]
    body = str(d.get("body") or "").strip()[:4000]
    if not title or len(body) < 20:
        raise HTTPException(400, "请填写标题，正文至少 20 字（须是你自己的打卡攻略）")
    with db() as conn:
        u = need_user(conn, req)
        p = _approved(conn, uid=u["id"])
        if not p:
            raise HTTPException(403, "还不是已通过审核的推广员")
        mid = int(d.get("merchant_id") or 0)
        if mid and not q(conn, "SELECT 1 AS x FROM tp_merchants WHERE id=%s AND active", (mid,), one=True):
            raise HTTPException(404, "请选择一家合作店铺")
        cid = q(conn, """INSERT INTO ld_promoter_content(promoter_id,title,body,merchant_id)
                         VALUES (%s,%s,%s,%s) RETURNING id""",
                (p["id"], title, body, mid or None), one=True)["id"]
        return {"ok": True, "content_id": cid, "status": "pending"}


@router.post("/api/liangdian/promoter/claim-content")
async def api_pr_claim_content(req: Request):
    """已通过审核的本人点评，领取一次原创内容奖励。"""
    _need()
    csrf(req)
    d = await _json(req)
    with db() as conn:
        u = need_user(conn, req)
        p = _approved(conn, uid=u["id"])
        if not p:
            raise HTTPException(403, "还不是已通过审核的推广员")
        mid = int(d.get("merchant_id") or 0)
        m = q(conn, "SELECT id, name FROM tp_merchants WHERE id=%s AND active", (mid,), one=True)
        if not m:
            raise HTTPException(404, "请选择一家合作店铺为这篇内容出资")
        source = str(d.get("source") or "review")
        ref = str(d.get("ref") or "").strip()
        if source != "review" or not ref.isdigit():
            raise HTTPException(400, "目前可领取的是已通过审核的点评")
        r = q(conn, "SELECT id, status FROM c_shop_reviews WHERE id=%s AND user_id=%s", (int(ref), u["id"]), one=True)
        if not r:
            r = q(conn, "SELECT id, status FROM tp_reviews WHERE id=%s AND user_id=%s", (int(ref), u["id"]), one=True)
        if not r:
            raise HTTPException(404, "找不到你的这篇点评")
        if r["status"] != "approved":
            raise HTTPException(400, "点评通过审核后才能领取推广奖励")
        q(conn, "SELECT id FROM c_users WHERE id=%s FOR UPDATE", (u["id"],), one=True)
        out = _grant(conn, p, m["id"], "content", "review:%s" % ref, CONTENT_POINTS,
                     "推广员原创点评通过审核")
        out["merchant"] = m["name"]
        return out


def _visit_conflict(conn, promoter, uid, req):
    if uid == promoter["user_id"]:
        return "不能使用自己的推广码"
    if LS._same_device(conn, promoter["user_id"], uid):
        return "与推广员同一设备，不计推广奖励"
    return None


@router.post("/api/liangdian/promoter/visit")
async def api_pr_visit(req: Request):
    """顾客使用推广码，在合作店铺登记一笔待店员确认的到店。"""
    _need()
    csrf(req)
    d = await _json(req)
    with db() as conn:
        u = need_user(conn, req)
        try:
            from me import _touch_device
            _touch_device(conn, u["id"], req)
        except Exception:  # noqa: BLE001
            pass
        p = _approved(conn, code=str(d.get("code") or ""))
        if not p:
            raise HTTPException(404, "没有这个推广码，或尚未通过审核")
        m = q(conn, "SELECT id, name FROM tp_merchants WHERE id=%s AND active", (int(d.get("merchant_id") or 0),), one=True)
        if not m:
            raise HTTPException(404, "请选择要到店的合作店铺")
        reason = _visit_conflict(conn, p, u["id"], req)
        today = LS.kst_today()
        q(conn, "SELECT id FROM c_users WHERE id=%s FOR UPDATE", (u["id"],), one=True)
        prev = q(conn, """SELECT * FROM ld_promo_visits
                          WHERE promoter_id=%s AND user_id=%s AND merchant_id=%s AND day=%s
                            AND status IN ('pending','confirmed','excluded')""",
                 (p["id"], u["id"], m["id"], today), one=True)
        if prev:
            return {"ok": True, "already": True, "status": prev["status"], "visit_id": prev["id"],
                    "exclude_reason": prev["exclude_reason"], "merchant": m["name"]}
        status = "excluded" if reason else "pending"
        dev = LS._dev_hash(req)
        vid = q(conn, """INSERT INTO ld_promo_visits(promoter_id,user_id,merchant_id,status,exclude_reason,dev_hash,day)
                         VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (p["id"], u["id"], m["id"], status, reason, dev, today), one=True)["id"]
        if reason:
            return {"ok": False, "status": "excluded", "visit_id": vid, "exclude_reason": reason, "merchant": m["name"]}
        return {"ok": True, "already": False, "status": "pending", "visit_id": vid, "merchant": m["name"]}


def _confirm_visit(conn, visit, staff_label):
    """店员确认到店后，给推广员发放到店核销奖励。已确认或已排除的不再发。"""
    if visit["status"] == "confirmed":
        return {"ok": True, "already": True, "points": int(visit["reward_points"] or 0)}
    if visit["status"] == "excluded":
        raise HTTPException(400, visit["exclude_reason"] or "这次到店不计推广奖励")
    if visit["status"] != "pending":
        raise HTTPException(400, "这笔到店记录不可确认")
    p = q(conn, "SELECT * FROM ld_promoters WHERE id=%s AND status='approved'", (visit["promoter_id"],), one=True)
    if not p:
        raise HTTPException(400, "推广员状态已变化，无法发放")
    # 再次检查同一设备（确认时可能已有新设备记录）
    reason = _visit_conflict(conn, p, visit["user_id"], None)
    if reason:
        q(conn, "UPDATE ld_promo_visits SET status='excluded', exclude_reason=%s WHERE id=%s", (reason, visit["id"]))
        raise HTTPException(400, reason)
    q(conn, "SELECT id FROM c_users WHERE id=%s FOR UPDATE", (p["user_id"],), one=True)
    out = _grant(conn, p, visit["merchant_id"], "shop_visit", "visit:%d" % visit["id"], VISIT_POINTS,
                 "推广员到店核销奖励")
    q(conn, """UPDATE ld_promo_visits SET status='confirmed', confirmed_at=now(), confirmed_by=%s,
               reward_points=%s, ledger_id=%s WHERE id=%s""",
      (staff_label, out["points"] if not out.get("already") else visit["reward_points"],
       out.get("ledger_id"), visit["id"]))
    return out


def on_redemption_confirmed(conn, user_id, merchant_id, staff_label):
    """抵扣码被本店店员核销时：若该顾客今天有待确认的推广到店，一并确认并发奖。"""
    today = LS.kst_today()
    visit = q(conn, """SELECT * FROM ld_promo_visits
                       WHERE user_id=%s AND merchant_id=%s AND day=%s AND status='pending'
                       ORDER BY id DESC LIMIT 1 FOR UPDATE""",
              (user_id, merchant_id, today), one=True)
    if not visit:
        return None
    try:
        return _confirm_visit(conn, visit, staff_label)
    except HTTPException:
        return None


@router.post("/api/liangdian/merchant/promo-visits/{vid}/confirm")
def api_pr_merchant_confirm(req: Request, vid: int):
    _need()
    csrf(req)
    from travel_points import need_merchant
    with db() as conn:
        staff = need_merchant(conn, req)
        mid = staff["id"] if isinstance(staff, dict) else staff
        label = (staff.get("_staff") if isinstance(staff, dict) else None) or "staff"
        v = q(conn, "SELECT * FROM ld_promo_visits WHERE id=%s FOR UPDATE", (vid,), one=True)
        if not v or v["merchant_id"] != mid:
            raise HTTPException(404, "找不到本店的这笔到店记录")
        out = _confirm_visit(conn, v, label)
        out["visit_id"] = vid
        return out


@router.get("/api/liangdian/admin/promoters")
def api_pr_admin_list(req: Request, status: str = ""):
    _need()
    with db() as conn:
        if not is_admin(conn, req):
            raise HTTPException(403, "仅管理员")
        rows = q(conn, """SELECT p.*, u.nickname FROM ld_promoters p JOIN c_users u ON u.id=p.user_id
                          WHERE (%s='' OR p.status=%s) ORDER BY p.id DESC LIMIT 200""",
                 (status, status))
        return {"promoters": [{"id": r["id"], "user_id": r["user_id"], "nickname": r["nickname"],
                               "status": r["status"], "school": r["school"], "code": r["code"],
                               "is_student": bool(r["is_student"])} for r in rows]}


@router.post("/api/liangdian/admin/promoters/{pid}/review")
async def api_pr_admin_review(req: Request, pid: int):
    _need()
    csrf(req)
    d = await _json(req)
    with db() as conn:
        if not is_admin(conn, req):
            raise HTTPException(403, "仅管理员")
        p = q(conn, "SELECT * FROM ld_promoters WHERE id=%s FOR UPDATE", (pid,), one=True)
        if not p:
            raise HTTPException(404, "找不到这份申请")
        approve = bool(d.get("approve"))
        note = str(d.get("note") or "").strip()[:300]
        if approve:
            code = p["code"] or _new_code(conn)
            q(conn, """UPDATE ld_promoters SET status='approved', code=%s, review_note=%s,
                       reviewed_at=now(), reviewed_by='admin' WHERE id=%s""", (code, note, pid))
            return {"ok": True, "status": "approved", "code": code}
        q(conn, """UPDATE ld_promoters SET status='rejected', review_note=%s,
                   reviewed_at=now(), reviewed_by='admin' WHERE id=%s""", (note, pid))
        return {"ok": True, "status": "rejected"}


@router.post("/api/liangdian/admin/promoters/content/{cid}/review")
async def api_pr_admin_content(req: Request, cid: int):
    _need()
    csrf(req)
    d = await _json(req)
    with db() as conn:
        if not is_admin(conn, req):
            raise HTTPException(403, "仅管理员")
        c = q(conn, "SELECT * FROM ld_promoter_content WHERE id=%s FOR UPDATE", (cid,), one=True)
        if not c:
            raise HTTPException(404, "找不到这篇打卡攻略")
        if not d.get("approve"):
            q(conn, """UPDATE ld_promoter_content SET status='rejected', review_note=%s, reviewed_at=now()
                       WHERE id=%s""", (str(d.get("note") or "")[:300], cid))
            return {"ok": True, "status": "rejected"}
        if c["status"] == "approved":
            return {"ok": True, "already": True, "status": "approved", "points": int(c["reward_points"] or 0)}
        p = q(conn, "SELECT * FROM ld_promoters WHERE id=%s AND status='approved'", (c["promoter_id"],), one=True)
        if not p:
            raise HTTPException(400, "推广员状态已变化")
        mid = int(d.get("merchant_id") or c["merchant_id"] or 0)
        m = q(conn, "SELECT id, name FROM tp_merchants WHERE id=%s AND active", (mid,), one=True)
        if not m:
            raise HTTPException(400, "请指定一家合作店铺为这篇内容出资")
        q(conn, "SELECT id FROM c_users WHERE id=%s FOR UPDATE", (p["user_id"],), one=True)
        out = _grant(conn, p, m["id"], "content", "guide:%d" % c["id"], CONTENT_POINTS,
                     "推广员原创打卡攻略通过审核")
        q(conn, """UPDATE ld_promoter_content SET status='approved', merchant_id=%s, reviewed_at=now(),
                   review_note=%s, reward_points=%s, ledger_id=%s WHERE id=%s""",
          (m["id"], str(d.get("note") or "")[:300], out["points"], out.get("ledger_id"), cid))
        out["status"] = "approved"
        out["merchant"] = m["name"]
        return out


@router.get("/light-seoul/promoter", response_class=HTMLResponse)
def p_promoter():
    return LS._html("light-seoul-promoter.html")
