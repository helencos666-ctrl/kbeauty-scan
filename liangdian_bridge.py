"""亮点打通：旅韩助手 × 点亮首尔（网站 + 两个小程序共用一套账号与亮点）。

跟随 LIGHT_SEOUL_PROTO 开关（关闭时全部 404）。
- GET  /api/liangdian/summary            两边入口卡片用的轻量汇总（未登录也返回 200，logged_in=false）
- POST /api/liangdian/checkin            拍照打卡：韩国任意店铺 / 景点，拍照上传即领亮点（multipart：image + 字段）
- GET  /api/liangdian/checkins           我的打卡记录
- GET  /api/liangdian/checkins/{id}/photo 打卡照片（仅本人或管理员）
- GET  /api/admin/liangdian/checkins     管理员查看打卡（防刷复核）
- POST /api/admin/liangdian/checkins/{id}/revoke  管理员作废一条打卡并扣回亮点
- GET  /admin/liangdian-checkins         管理员复核页

规则（建议值，待定）：每次 +5 亮点；每天最多 3 次；同一地点每天一次。亮点记入用户选择的合作店铺
（首期由旅韩助手补贴发放，合作店铺无需承担费用）。照片去掉 EXIF（含定位）后存库，不公开展示。
小程序端不调用定位接口：地点由用户手动选地标或填写店名。
"""
from __future__ import annotations

import re

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile

router = APIRouter()

from community import KST, csrf, current_user, db, is_admin, limit, need_admin, need_user, process_image, q  # noqa: E402
import light_seoul as LS  # noqa: E402
import shop_points as SP  # noqa: E402

CHECKIN_POINTS = 5
CHECKIN_PER_DAY = 3
APPS = ("lvhan", "light_seoul", "web")
APP_LABELS = {"lvhan": "旅韩助手", "light_seoul": "点亮首尔", "web": "网站"}
AREAS = ("首尔", "釜山", "济州", "仁川", "京畿道", "大邱", "大田", "光州", "江原道", "庆州", "全州", "其他韩国城市")

MIGRATE_LD_BRIDGE = """
CREATE TABLE IF NOT EXISTS ld_checkins (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT NOT NULL REFERENCES c_users(id) ON DELETE CASCADE,
  merchant_id BIGINT NOT NULL REFERENCES tp_merchants(id),
  place_kind TEXT NOT NULL,
  place_key TEXT,
  place_name TEXT NOT NULL,
  place_norm TEXT NOT NULL,
  area TEXT,
  note TEXT,
  app TEXT NOT NULL DEFAULT 'web',
  day DATE NOT NULL,
  points INT NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'granted',
  ledger_id BIGINT,
  photo BYTEA,
  thumb BYTEA,
  revoke_reason TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (user_id, day, place_norm)
);
CREATE INDEX IF NOT EXISTS ld_checkins_user_idx ON ld_checkins(user_id, day);
CREATE INDEX IF NOT EXISTS ld_checkins_day_idx ON ld_checkins(day, id);
"""

_LM = {l["key"]: l for l in LS.LANDMARKS}


def _need():
    LS._need_enabled()


def _app(v):
    v = str(v or "web").strip()
    return v if v in APPS else "web"


def _norm(s):
    return re.sub(r"[\s·・,，.。\-_/()（）]+", "", str(s or "")).lower()[:60]


@router.get("/api/liangdian/summary")
def api_ld_summary(req: Request):
    """旅韩助手首页 /「我的」与点亮首尔共用的亮点入口卡片。"""
    _need()
    with db() as conn:
        u = current_user(conn, req)
        import light_seoul_pool as POOL
        phase_total = int(POOL.year1_cap())
        phase_released = min(phase_total, int(POOL.released(conn)))
        out = {"unit": LS.UNIT, "logged_in": bool(u), "issue_note": "首期 10 亿亮点，全部开放给大家领",
               "phase": {"total": phase_total, "released": phase_released,
                         "percent": round(phase_released * 100.0 / phase_total, 4) if phase_total else 0},
               "checkin_points": CHECKIN_POINTS, "checkin_per_day": CHECKIN_PER_DAY}
        if not u:
            return out
        uid = u["id"]
        LS._expire_codes(conn, uid)
        shops = SP.shop_balances(conn, uid)
        today = LS.kst_today()
        tap = q(conn, "SELECT points FROM ls_taps WHERE user_id=%s AND day=%s", (uid, today), one=True)
        calc = LS._tap_calc(conn, uid, today)
        if tap:
            streak = int(q(conn, "SELECT streak FROM ls_taps WHERE user_id=%s AND day=%s", (uid, today), one=True)["streak"])
        else:
            streak = max(0, calc["streak"] - 1)
        used = int(q(conn, "SELECT count(*) AS n FROM ld_checkins WHERE user_id=%s AND day=%s AND status='granted'",
                     (uid, today), one=True)["n"])
        out.update({"nickname": u["nickname"], "total": sum(int(s["balance"]) for s in shops),
                    "tapped_today": bool(tap), "today_points": int(tap["points"]) if tap else calc["today_points"],
                    "streak": streak, "checkins_today": used,
                    "checkins_left": max(0, CHECKIN_PER_DAY - used)})
        return out


@router.get("/api/liangdian/checkin/options")
def api_ld_checkin_options(req: Request):
    _need()
    with db() as conn:
        ms = [{"id": m["id"], "slug": m["slug"], "name": m["name"], "area": m["area"]} for m in LS._merchants(conn)]
    return {"unit": LS.UNIT, "points": CHECKIN_POINTS, "per_day": CHECKIN_PER_DAY,
            "landmarks": [{"key": l["key"], "name": l["name"]} for l in LS.LANDMARKS],
            "areas": list(AREAS), "merchants": ms,
            "rules": ["韩国任意店铺、景点都可以拍照打卡", "每次 +%d %s，每天最多 %d 次，同一地点每天一次" % (CHECKIN_POINTS, LS.UNIT, CHECKIN_PER_DAY),
                      "请上传自己在现场拍的照片；照片只用于复核，不公开展示",
                      "%s记入你选择的合作店铺，只能在该店抵扣" % LS.UNIT]}


@router.post("/api/liangdian/checkin")
async def api_ld_checkin(req: Request, image: UploadFile = File(...), merchant_id: int = Form(0),
                         landmark: str = Form(""), place_name: str = Form(""), area: str = Form(""),
                         note: str = Form(""), app: str = Form("web")):
    _need()
    csrf(req)
    raw = await image.read()
    big, th, _w, _h = process_image(raw)
    app = _app(app)
    landmark = (landmark or "").strip()
    if landmark:
        if landmark not in _LM:
            raise HTTPException(400, "这个地标不在列表里")
        kind, key, name = "landmark", landmark, _LM[landmark]["name"]
        area = "首尔"
    else:
        name = re.sub(r"\s+", " ", (place_name or "").strip())
        if len(name) < 2 or len(name) > 40:
            raise HTTPException(400, "请填写店铺或景点名称（2–40 个字）")
        kind, key = "place", None
        area = (area or "").strip()
        if area not in AREAS:
            raise HTTPException(400, "请选择所在城市（韩国）")
    note = (note or "").strip()[:100]
    with db() as conn:
        u = need_user(conn, req)
        uid = u["id"]
        limit("ldcheckin:" + str(uid), 12, 60, "操作太频繁，请稍后再试")
        q(conn, "SELECT id FROM c_users WHERE id=%s FOR UPDATE", (uid,), one=True)
        m = q(conn, "SELECT id, name FROM tp_merchants WHERE id=%s AND active", (int(merchant_id or 0),), one=True)
        if not m:
            raise HTTPException(400, "请选择%s记到哪家合作店铺" % LS.UNIT)
        today = LS.kst_today()
        norm = (key or "") + ":" + _norm(name)
        if q(conn, "SELECT id FROM ld_checkins WHERE user_id=%s AND day=%s AND place_norm=%s", (uid, today, norm), one=True):
            raise HTTPException(400, "今天已经在这里打过卡了，换个地方或明天再来")
        used = int(q(conn, "SELECT count(*) AS n FROM ld_checkins WHERE user_id=%s AND day=%s AND status='granted'",
                     (uid, today), one=True)["n"])
        if used >= CHECKIN_PER_DAY:
            raise HTTPException(400, "今天的拍照打卡已经领满（每天最多 %d 次），明天再来" % CHECKIN_PER_DAY)
        row = q(conn, """INSERT INTO ld_checkins(user_id,merchant_id,place_kind,place_key,place_name,place_norm,area,note,app,day,points,photo,thumb)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (uid, m["id"], kind, key, name, norm, area, note, app, today, CHECKIN_POINTS, big, th), one=True)
        lid = LS._ledger_insert(conn, uid, m["id"], CHECKIN_POINTS, "ld_photo_checkin",
                                "拍照打卡 · %s（%s）" % (name, APP_LABELS[app]), LS._expiry_for(conn, m["id"]),
                                idem="ld_checkin:%d" % row["id"])
        q(conn, "UPDATE ld_checkins SET ledger_id=%s WHERE id=%s", (lid, row["id"]))
        return {"ok": True, "id": row["id"], "points": CHECKIN_POINTS, "place": name, "merchant": m["name"],
                "balance": SP.balance(conn, uid, m["id"]), "checkins_left": CHECKIN_PER_DAY - used - 1,
                "reason": "在%s打卡成功，获得 %d %s（记入%s）" % (name, CHECKIN_POINTS, LS.UNIT, m["name"])}


def _row(r):
    return {"id": r["id"], "place": r["place_name"], "kind": r["place_kind"], "landmark": r["place_key"],
            "area": r["area"], "merchant": r["merchant"], "points": int(r["points"]), "status": r["status"],
            "day": r["day"].isoformat(), "time": r["created_at"].astimezone(KST).strftime("%Y-%m-%d %H:%M"),
            "photo": "/api/liangdian/checkins/%d/photo" % r["id"]}


@router.get("/api/liangdian/checkins")
def api_ld_checkins(req: Request):
    _need()
    with db() as conn:
        u = need_user(conn, req)
        rows = q(conn, """SELECT c.*, m.name AS merchant FROM ld_checkins c JOIN tp_merchants m ON m.id=c.merchant_id
                          WHERE c.user_id=%s ORDER BY c.id DESC LIMIT 60""", (u["id"],))
        return {"unit": LS.UNIT, "checkins": [_row(r) for r in rows]}


@router.get("/api/liangdian/checkins/{cid}/photo")
def api_ld_checkin_photo(req: Request, cid: int, size: str = "thumb"):
    _need()
    with db() as conn:
        r = q(conn, "SELECT user_id, photo, thumb FROM ld_checkins WHERE id=%s", (cid,), one=True)
        if not r:
            raise HTTPException(404, "照片不存在")
        u = current_user(conn, req)
        if not ((u and u["id"] == r["user_id"]) or is_admin(conn, req)):
            raise HTTPException(404, "照片不存在")
        data = r["photo"] if size == "full" else (r["thumb"] or r["photo"])
        return Response(bytes(data), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=600"})


@router.get("/api/admin/liangdian/checkins")
def api_admin_ld_checkins(req: Request, status: str = ""):
    _need()
    with db() as conn:
        need_admin(conn, req)
        args, where = [], ""
        if status in ("granted", "revoked"):
            where, args = "WHERE c.status=%s", [status]
        rows = q(conn, """SELECT c.*, m.name AS merchant, u.nickname FROM ld_checkins c
                          JOIN tp_merchants m ON m.id=c.merchant_id JOIN c_users u ON u.id=c.user_id
                          """ + where + " ORDER BY c.id DESC LIMIT 200", tuple(args))
        out = []
        for r in rows:
            d = _row(r)
            d.update({"user_id": r["user_id"], "nickname": r["nickname"], "note": r["note"], "app": r["app"],
                      "revoke_reason": r["revoke_reason"]})
            out.append(d)
        today = LS.kst_today()
        n_today = int(q(conn, "SELECT count(*) AS n FROM ld_checkins WHERE day=%s", (today,), one=True)["n"])
        return {"checkins": out, "today": n_today}


@router.post("/api/admin/liangdian/checkins/{cid}/revoke")
async def api_admin_ld_checkin_revoke(req: Request, cid: int):
    _need()
    csrf(req)
    from community import _json
    d = await _json(req)
    reason = str(d.get("reason") or "").strip()
    if len(reason) < 2:
        raise HTTPException(400, "请写作废原因")
    with db() as conn:
        need_admin(conn, req)
        r = q(conn, "SELECT * FROM ld_checkins WHERE id=%s FOR UPDATE", (cid,), one=True)
        if not r:
            raise HTTPException(404, "打卡不存在")
        if r["status"] == "revoked":
            return {"ok": True, "already": True}
        bal = SP.balance(conn, r["user_id"], r["merchant_id"])
        back = min(int(r["points"]), max(0, int(bal)))
        if back > 0:
            LS._ledger_insert(conn, r["user_id"], r["merchant_id"], -back, "ld_photo_checkin_revoke",
                              "拍照打卡作废：%s" % reason[:40], None, idem="ld_checkin_revoke:%d" % cid)
        q(conn, "UPDATE ld_checkins SET status='revoked', revoke_reason=%s WHERE id=%s", (reason[:200], cid))
        return {"ok": True, "deducted": back}


@router.get("/admin/liangdian-checkins", response_class=LS.HTMLResponse)
def p_admin_ld_checkins():
    _need()
    return LS._html("admin-liangdian-checkins.html", index=False)


@router.get("/light-seoul/checkin", response_class=LS.HTMLResponse)
def p_ls_checkin():
    return LS._html("light-seoul-checkin.html")
