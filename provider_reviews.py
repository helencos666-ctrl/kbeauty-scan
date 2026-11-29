"""入驻商家（c_providers）的真实顾客评价 + 案例分享。

- 只有「已核实到店」的用户能写：AI 咨询预约状态为已到店（ai_bookings.status='arrived'），或在本店扫过旅韩积分到店码（tp_scans）。
- 评价：1–5 星 + 文字 + 最多 6 张照片；存进现有 c_shop_reviews（shop_kind='provider'），走后台现有「评价审核」。
- 医疗机构（clinic）：只收服务体验评价（沟通、翻译、环境、等待），不收照片、不填项目，不开放案例分享（用户 11/30 确认）。
- 案例分享：顾客自愿公开（必须勾选同意），关联店铺和项目；后台审核后显示，可按项目筛选。
  不提供「术前术后对比」模板，也不接受对比拼图；平台从不代写评价或案例。
- 评分只统计审核通过的评价，0 条时不显示。
"""
from __future__ import annotations

import os

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from community import MAX_IMG_BYTES, _ts, clean_text, csrf, current_user, db, ip_of, is_admin, limit, need_user, process_image, q
from contact_guard import guard_medical
from feature_flags import is_hidden_cat

router = APIRouter()

PHOTO_MAX = 6
KIND = "provider"
CASE_STATUS = ("pending", "approved", "rejected")
CLINIC_NOTE = ("医疗机构只展示服务体验评价（沟通、翻译、环境、等待时间），不展示治疗效果、照片或案例。"
               "评价来自已核实到店的顾客本人，经平台审核后展示；是否适合做项目须由医生面诊决定。")
UGC_NOTE = "评价与案例来自已核实到店的顾客本人，经平台审核后展示，个人体验因人而异。"

MIGRATE_PROVIDER_REVIEWS = """
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname='c_shop_reviews_kind_chk'
             AND pg_get_constraintdef(oid) NOT LIKE '%provider%') THEN
    ALTER TABLE c_shop_reviews DROP CONSTRAINT c_shop_reviews_kind_chk;
    ALTER TABLE c_shop_reviews ADD CONSTRAINT c_shop_reviews_kind_chk CHECK (shop_kind IN ('rec', 'chicken', 'provider'));
  END IF;
END $$;
ALTER TABLE c_shop_reviews ADD COLUMN IF NOT EXISTS item TEXT NOT NULL DEFAULT '';
ALTER TABLE c_shop_reviews ADD COLUMN IF NOT EXISTS verified_by TEXT NOT NULL DEFAULT '';
CREATE TABLE IF NOT EXISTS c_review_photos (
  id BIGSERIAL PRIMARY KEY,
  review_id BIGINT NOT NULL REFERENCES c_shop_reviews(id) ON DELETE CASCADE,
  pos INT NOT NULL DEFAULT 0, data BYTEA NOT NULL, thumb BYTEA NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS c_review_photos_rid_idx ON c_review_photos(review_id, pos, id);
CREATE TABLE IF NOT EXISTS c_provider_cases (
  id BIGSERIAL PRIMARY KEY,
  provider_id BIGINT NOT NULL REFERENCES c_providers(id) ON DELETE CASCADE,
  user_id BIGINT NOT NULL REFERENCES c_users(id) ON DELETE CASCADE,
  item TEXT NOT NULL, body TEXT NOT NULL,
  consent BOOLEAN NOT NULL DEFAULT FALSE,
  verified_by TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending', hidden BOOLEAN NOT NULL DEFAULT FALSE,
  reject_reason TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(), reviewed_at TIMESTAMPTZ,
  CONSTRAINT c_provider_cases_consent_chk CHECK (consent)
);
CREATE INDEX IF NOT EXISTS c_provider_cases_pid_idx ON c_provider_cases(provider_id, status, id DESC);
CREATE TABLE IF NOT EXISTS c_case_photos (
  id BIGSERIAL PRIMARY KEY,
  case_id BIGINT NOT NULL REFERENCES c_provider_cases(id) ON DELETE CASCADE,
  pos INT NOT NULL DEFAULT 0, data BYTEA NOT NULL, thumb BYTEA NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS c_case_photos_cid_idx ON c_case_photos(case_id, pos, id);
"""


def ugc_hidden() -> bool:
    """应急开关：HIDE_PROVIDER_UGC=true 时不展示评价与案例（数据保留）。"""
    return (os.environ.get("HIDE_PROVIDER_UGC") or "").strip().lower() in ("1", "true", "yes", "on")


def is_clinic(p) -> bool:
    return (p.get("category") or "") == "clinic"


def _provider(conn, pid):
    p = q(conn, "SELECT id, name, category, status, ai_chat_slug FROM c_providers WHERE id=%s", (pid,), one=True)
    if not p or p["status"] != "approved" or is_hidden_cat(p["category"]):
        raise HTTPException(404, "商家不存在")
    return p


def verified_visit(conn, uid, p) -> str:
    """返回核实方式（'booking' / 'scan'），没有到店记录返回 ''。"""
    slug = (p.get("ai_chat_slug") or "").strip()
    if slug:
        try:
            r = q(conn, "SELECT to_regclass('public.ai_bookings') AS b", one=True)
            if r and r["b"]:
                ok = q(conn, """SELECT 1 AS x FROM ai_bookings b JOIN ai_sessions s ON s.id=b.session_id
                                WHERE b.shop=%s AND s.user_id=%s AND b.status='arrived' LIMIT 1""", (slug, uid), one=True)
                if ok:
                    return "booking"
        except Exception:  # noqa: BLE001
            pass
    try:
        ok = q(conn, """SELECT 1 AS x FROM tp_scans s JOIN tp_merchants m ON m.id=s.merchant_id
                        WHERE s.user_id=%s AND m.link IN (%s, %s) LIMIT 1""", (uid, "/shops/p/%d" % p["id"], "/shops/p/%d/" % p["id"]), one=True)
        if ok:
            return "scan"
    except Exception:  # noqa: BLE001
        pass
    return ""


def rating_map(conn, pids):
    if not pids or ugc_hidden():
        return {}
    rows = q(conn, """SELECT shop_id, count(*)::int AS n, ROUND(AVG(stars)::numeric, 1) AS avg FROM c_shop_reviews
                      WHERE shop_kind='provider' AND status='approved' AND NOT hidden AND shop_id = ANY(%s) GROUP BY shop_id""", (list(pids),))
    return {r["shop_id"]: {"count": r["n"], "avg": float(r["avg"])} for r in rows}


def _photo_ids(conn, table, col, ids):
    if not ids:
        return {}
    out = {}
    for r in q(conn, f"SELECT id, {col} AS k FROM {table} WHERE {col} = ANY(%s) ORDER BY pos, id", (list(ids),)):
        out.setdefault(r["k"], []).append(r["id"])
    return out


def _mask(n):
    n = n or "用户"
    return n[0] + "**" if len(n) > 1 else n


def public_reviews(conn, pid, limit_n=20):
    rows = q(conn, """SELECT r.id, r.stars, r.body, r.item, r.verified_by, r.created_at, r.updated_at, u.nickname
                      FROM c_shop_reviews r JOIN c_users u ON u.id=r.user_id
                      WHERE r.shop_kind='provider' AND r.shop_id=%s AND r.status='approved' AND NOT r.hidden AND NOT u.is_banned
                      ORDER BY r.id DESC LIMIT %s""", (pid, limit_n))
    ph = _photo_ids(conn, "c_review_photos", "review_id", [r["id"] for r in rows])
    return [{"id": r["id"], "stars": r["stars"], "body": r["body"], "item": r["item"], "author": _mask(r["nickname"]),
             "verified": "已核实到店", "time": _ts(r["updated_at"] or r["created_at"])[:10],
             "photos": ["/api/review-photos/%d" % i for i in ph.get(r["id"], [])]} for r in rows]


def public_cases(conn, pid, limit_n=30):
    rows = q(conn, """SELECT c.id, c.item, c.body, c.created_at, u.nickname FROM c_provider_cases c JOIN c_users u ON u.id=c.user_id
                      WHERE c.provider_id=%s AND c.status='approved' AND NOT c.hidden AND c.consent AND NOT u.is_banned
                      ORDER BY c.id DESC LIMIT %s""", (pid, limit_n))
    ph = _photo_ids(conn, "c_case_photos", "case_id", [r["id"] for r in rows])
    return [{"id": r["id"], "item": r["item"], "body": r["body"], "author": _mask(r["nickname"]), "time": _ts(r["created_at"])[:10],
             "photos": ["/api/case-photos/%d" % i for i in ph.get(r["id"], [])]} for r in rows]


def ugc_payload(conn, pid, uid=None, p=None):
    """店铺页用：评分、评价、案例、当前用户能否写。"""
    if ugc_hidden():
        return {"enabled": False}
    st = rating_map(conn, [pid]).get(pid)
    can = ""
    if uid and p is not None:
        can = verified_visit(conn, uid, p)
    clinic = bool(p is not None and is_clinic(p))
    revs = public_reviews(conn, pid)
    if clinic:
        for r in revs:
            r["photos"], r["item"] = [], ""
    return {"enabled": True, "rating": st, "reviews": revs, "cases": [] if clinic else public_cases(conn, pid),
            "service_only": clinic, "cases_enabled": not clinic, "photos_enabled": not clinic,
            "can_write": bool(can), "logged_in": bool(uid), "note": CLINIC_NOTE if clinic else UGC_NOTE,
            "write_url": "/shops/p/%d/review" % pid}


async def _read_form(req):
    ctype = (req.headers.get("content-type") or "").lower()
    if not (ctype.startswith("multipart/form-data") or ctype.startswith("application/x-www-form-urlencoded")):
        raise HTTPException(400, "请求格式不正确")
    form = await req.form()
    files = [f for f in form.getlist("photos") if getattr(f, "filename", None)]
    if len(files) > PHOTO_MAX:
        raise HTTPException(400, "最多 %d 张照片" % PHOTO_MAX)
    return form, files


async def _process(files, uid):
    out = []
    if files:
        limit("pugcimg:" + str(uid), 40, 3600, "上传照片太频繁，请稍后再试")
    for f in files:
        big, th, _w, _h = process_image(await f.read(MAX_IMG_BYTES + 1))
        out.append((big, th))
    return out


@router.get("/shops/p/{pid:int}/review")
def p_write(pid: int):
    from community import _page
    return _page("provider-review.html", "/shops/p/%d/review" % pid, extra={"index": False, "title": "写评价 / 分享案例 · 旅韩助手", "description": "旅韩助手到店评价：只有核实到店的顾客可以写，审核后公开。"})


@router.get("/api/providers/{pid:int}/ugc")
def api_ugc(req: Request, pid: int):
    with db() as conn:
        p = _provider(conn, pid)
        u = current_user(conn, req)
        out = ugc_payload(conn, pid, u["id"] if u else None, p)
        out["name"] = p["name"]
        out["medical"] = p["category"] == "clinic"
        return out


@router.post("/api/providers/{pid:int}/reviews")
async def api_review_submit(req: Request, pid: int):
    csrf(req)
    form, files = await _read_form(req)
    try:
        stars = int(form.get("stars") or 0)
    except ValueError:
        stars = 0
    if not 1 <= stars <= 5:
        raise HTTPException(400, "请选择 1–5 星")
    body = clean_text(form.get("body") or "", 500, "评价", 10)
    item = clean_text(form.get("item") or "", 40, "项目", 0)
    from shop_extras import guard_review_text
    guard_review_text(body)
    with db() as conn:
        u = need_user(conn, req)
        p = _provider(conn, pid)
        how = verified_visit(conn, u["id"], p)
        if not how:
            raise HTTPException(403, "只有在本店完成预约到店（或扫过本店到店码）的顾客才能评价")
        if is_clinic(p):
            if files:
                raise HTTPException(400, "医疗机构评价只写服务体验，不能上传照片")
            item = ""
            guard_medical(body)
        limit("pugc:" + str(u["id"]), 10, 3600, "提交太频繁，请稍后再试")
        limit("pugcip:" + ip_of(req), 30, 3600, "提交太频繁，请稍后再试")
        imgs = await _process(files, u["id"])
        first = imgs[0] if imgs else (None, None)
        old = q(conn, "SELECT id FROM c_shop_reviews WHERE shop_kind='provider' AND shop_id=%s AND user_id=%s", (pid, u["id"]), one=True)
        if old:
            rid = old["id"]
            q(conn, """UPDATE c_shop_reviews SET stars=%s, body=%s, item=%s, verified_by=%s, status='pending', hidden=FALSE, reviewed_at=NULL,
                       updated_at=now(), photo=%s, photo_thumb=%s WHERE id=%s""", (stars, body, item, how, first[0], first[1], rid))
            q(conn, "DELETE FROM c_review_photos WHERE review_id=%s", (rid,))
        else:
            rid = q(conn, """INSERT INTO c_shop_reviews(shop_kind,shop_id,user_id,stars,body,item,verified_by,status,photo,photo_thumb)
                             VALUES ('provider',%s,%s,%s,%s,%s,%s,'pending',%s,%s) RETURNING id""",
                    (pid, u["id"], stars, body, item, how, first[0], first[1]), one=True)["id"]
        for i, (big, th) in enumerate(imgs):
            q(conn, "INSERT INTO c_review_photos(review_id,pos,data,thumb) VALUES (%s,%s,%s,%s)", (rid, i, big, th))
    return {"ok": True, "id": rid, "message": "评价已提交，审核通过后显示"}


@router.post("/api/providers/{pid:int}/cases")
async def api_case_submit(req: Request, pid: int):
    csrf(req)
    form, files = await _read_form(req)
    if str(form.get("consent") or "") not in ("1", "true", "on", "yes"):
        raise HTTPException(400, "请确认同意公开分享")
    if str(form.get("layout") or "") == "compare":
        raise HTTPException(400, "不接受术前术后对比拼图")
    item = clean_text(form.get("item") or "", 40, "项目", 1)
    body = clean_text(form.get("body") or "", 1000, "分享内容", 20)
    from shop_extras import guard_review_text
    guard_review_text(body)
    with db() as conn:
        u = need_user(conn, req)
        p = _provider(conn, pid)
        if is_clinic(p):
            raise HTTPException(403, "医疗机构不开放案例分享，可以写服务体验评价")
        how = verified_visit(conn, u["id"], p)
        if not how:
            raise HTTPException(403, "只有在本店完成预约到店（或扫过本店到店码）的顾客才能分享案例")
        limit("pcase:" + str(u["id"]), 5, 3600, "提交太频繁，请稍后再试")
        imgs = await _process(files, u["id"])
        cid = q(conn, """INSERT INTO c_provider_cases(provider_id,user_id,item,body,consent,verified_by) VALUES (%s,%s,%s,%s,TRUE,%s) RETURNING id""",
                (pid, u["id"], item, body, how), one=True)["id"]
        for i, (big, th) in enumerate(imgs):
            q(conn, "INSERT INTO c_case_photos(case_id,pos,data,thumb) VALUES (%s,%s,%s,%s)", (cid, i, big, th))
    return {"ok": True, "id": cid, "message": "案例已提交，审核通过后显示"}


def _img(data):
    return Response(bytes(data), media_type="image/jpeg", headers={"Cache-Control": "public, max-age=3600", "X-Content-Type-Options": "nosniff"})


@router.get("/api/review-photos/{phid:int}")
def api_review_photo(req: Request, phid: int, t: int = 0):
    with db() as conn:
        r = q(conn, f"""SELECT ph.{'thumb' if t else 'data'} AS d, rv.status, rv.hidden, p.status AS ps, p.category
                        FROM c_review_photos ph JOIN c_shop_reviews rv ON rv.id=ph.review_id
                        JOIN c_providers p ON rv.shop_kind='provider' AND p.id=rv.shop_id WHERE ph.id=%s""", (phid,), one=True)
        ok = r and ((r["status"] == "approved" and not r["hidden"] and r["ps"] == "approved" and not is_hidden_cat(r["category"])
                     and r["category"] != "clinic" and not ugc_hidden()) or is_admin(conn, req))
    if not ok:
        raise HTTPException(404, "图片不存在")
    return _img(r["d"])


@router.get("/api/case-photos/{phid:int}")
def api_case_photo(req: Request, phid: int, t: int = 0):
    with db() as conn:
        r = q(conn, f"""SELECT ph.{'thumb' if t else 'data'} AS d, c.status, c.hidden, p.status AS ps, p.category
                        FROM c_case_photos ph JOIN c_provider_cases c ON c.id=ph.case_id JOIN c_providers p ON p.id=c.provider_id
                        WHERE ph.id=%s""", (phid,), one=True)
        ok = r and ((r["status"] == "approved" and not r["hidden"] and r["ps"] == "approved" and not is_hidden_cat(r["category"])
                     and r["category"] != "clinic" and not ugc_hidden()) or is_admin(conn, req))
    if not ok:
        raise HTTPException(404, "图片不存在")
    return _img(r["d"])


# ---------------- 后台：案例审核（评价走现有 /api/admin/shop-reviews） ----------------
@router.get("/api/admin/provider-cases")
def api_admin_cases(req: Request, status: str = "pending"):
    from community import need_admin
    if status and status not in CASE_STATUS:
        raise HTTPException(400, "状态不正确")
    with db() as conn:
        need_admin(conn, req)
        rows = q(conn, """SELECT c.*, u.nickname, u.member_no, p.name AS shop_name FROM c_provider_cases c
                          JOIN c_users u ON u.id=c.user_id JOIN c_providers p ON p.id=c.provider_id
                          WHERE (%s='' OR c.status=%s) ORDER BY c.id DESC LIMIT 200""", (status or "", status or ""))
        ph = _photo_ids(conn, "c_case_photos", "case_id", [r["id"] for r in rows])
        pend = q(conn, "SELECT count(*) AS n FROM c_provider_cases WHERE status='pending'", one=True)["n"]
    return {"pending": pend, "items": [{"id": r["id"], "shop_name": r["shop_name"], "provider_id": r["provider_id"], "item": r["item"], "body": r["body"],
                                        "author": r["nickname"], "member_no": r["member_no"], "status": r["status"], "hidden": r["hidden"],
                                        "verified_by": r["verified_by"], "time": _ts(r["created_at"]),
                                        "photos": ["/api/case-photos/%d" % i for i in ph.get(r["id"], [])]} for r in rows]}


@router.post("/api/admin/provider-cases/{cid:int}")
async def api_admin_case_action(req: Request, cid: int):
    from community import _json, need_admin
    csrf(req)
    d = await _json(req)
    act = d.get("action")
    sets = {"approve": "status='approved', hidden=FALSE, reviewed_at=now()", "reject": "status='rejected', reviewed_at=now()",
            "hide": "hidden=TRUE", "unhide": "hidden=FALSE"}
    with db() as conn:
        need_admin(conn, req)
        if act == "delete":
            r = q(conn, "DELETE FROM c_provider_cases WHERE id=%s RETURNING id", (cid,), one=True)
        elif act in sets:
            r = q(conn, f"UPDATE c_provider_cases SET {sets[act]} WHERE id=%s RETURNING id", (cid,), one=True)
        else:
            raise HTTPException(400, "未知操作")
        if not r:
            raise HTTPException(404, "找不到这条案例")
    return {"ok": True}
