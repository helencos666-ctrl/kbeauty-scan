"""商家端韩文对照、韩→中译文与广告/요금（现免费，未定价不编造价格）。

仅用于商家页面。顾客端页面保持中文，不在此切换语言。
翻译：DEEPSEEK_API_KEY 有值时走 DeepSeek，否则用 stub（不编造译文）。
任何路径都不打印密钥、账号或完整请求体。
"""
from __future__ import annotations

import json
import logging
import os
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from community import _page, csrf, current_user, db, ip_of, is_admin, limit, need_admin, q

log = logging.getLogger("merchant_ko")

router = APIRouter()

HANGUL = re.compile(r"[\uac00-\ud7a3]")
PENDING = "추후 안내 예정"
PLAN_KEY = "merchant_ad_plan"
DEEPSEEK_API = "https://api.deepseek.com"
DEEPSEEK_MODEL = "deepseek-flash"
MAX_TEXT = 600

TRANSLATE_SYS = (
    "你是翻译。把韩文店铺资料译成简体中文，给中国游客看。"
    "只输出译文，不要解释，不要添加原文没有的价格或效果承诺。"
)


def has_hangul(text: str) -> bool:
    return bool(HANGUL.search(text or ""))


def _key() -> str:
    return (os.environ.get("DEEPSEEK_API_KEY") or "").strip()


def stub_translate(text: str) -> dict:
    """无密钥时不编造译文，由商家自己填写中文。"""
    return {"zh": "", "provider": "stub", "need_edit": True, "has_hangul": has_hangul(text)}


def _deepseek_ko_to_zh(text: str, key: str) -> str:
    import httpx
    body = {
        "model": DEEPSEEK_MODEL,
        "messages": [
            {"role": "system", "content": TRANSLATE_SYS},
            {"role": "user", "content": text},
        ],
        "max_tokens": 400,
        "temperature": 0.2,
        "thinking": {"type": "disabled"},
    }
    try:
        with httpx.Client(timeout=8.0) as c:
            r = c.post(DEEPSEEK_API + "/chat/completions", json=body,
                       headers={"Authorization": "Bearer " + key})
    except Exception:  # noqa: BLE001
        log.info("merchant translate network error")
        return ""
    if r.status_code != 200:
        log.info("merchant translate upstream error %s", r.status_code)
        return ""
    try:
        zh = ((r.json().get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    except Exception:  # noqa: BLE001
        log.info("merchant translate parse error")
        return ""
    zh = zh.strip().strip("\"「」『』")
    if zh.startswith("```"):
        zh = re.sub(r"^```[a-zA-Z]*\n?|```$", "", zh).strip()
    return zh[:MAX_TEXT]


def translate_ko_to_zh(text: str) -> dict:
    """可替换的翻译入口：有密钥走 DeepSeek，否则 stub。不打印密钥。"""
    text = (text or "").strip()
    if not text:
        return {"zh": "", "provider": "none", "need_edit": False, "has_hangul": False}
    key = _key()
    if not key:
        return stub_translate(text)
    zh = _deepseek_ko_to_zh(text, key)
    if not zh:
        out = stub_translate(text)
        out["provider"] = "deepseek"
        out["need_edit"] = True
        return out
    return {"zh": zh, "provider": "deepseek", "need_edit": True, "has_hangul": has_hangul(text)}


def _parse_plan(raw: str | None) -> dict:
    monthly = banner = ""
    if raw:
        try:
            d = json.loads(raw) if raw.lstrip().startswith("{") else {}
            if isinstance(d, dict):
                monthly = str(d.get("monthly_fee") or "").strip()[:40]
                banner = str(d.get("banner_fee") or "").strip()[:40]
        except Exception:  # noqa: BLE001
            monthly = banner = ""
    return {
        "free_now": True,
        "monthly_fee": monthly,
        "banner_fee": banner,
        "monthly_display": monthly or PENDING,
        "banner_display": banner or PENDING,
        "pending_label": PENDING,
    }


def load_plan(conn=None) -> dict:
    raw = None
    if conn is not None:
        row = q(conn, "SELECT value FROM c_settings WHERE key=%s", (PLAN_KEY,), one=True)
        raw = row["value"] if row else None
    return _parse_plan(raw)


def save_plan(conn, monthly: str, banner: str) -> dict:
    payload = json.dumps({"monthly_fee": monthly, "banner_fee": banner}, ensure_ascii=False)
    q(conn, """INSERT INTO c_settings(key,value) VALUES (%s,%s)
               ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=now()""",
      (PLAN_KEY, payload))
    return _parse_plan(payload)


# ---------------- pages ----------------
@router.get("/shops/ads")
def p_ads():
    return _page("merchant-pricing.html", "/shops/ads",
                 extra={"index": False, "title": "광고/요금 · 广告与收费 · 旅韩助手",
                        "description": "旅韩助手商家入驻现在免费。月费与滚屏广告如尚未定价，显示추후 안내 예정。"})


@router.get("/shops/pricing")
def p_pricing_alias():
    return RedirectResponse("/shops/ads", status_code=302)


@router.get("/shops/p/{pid:int}/bookings")
def p_bookings(pid: int):
    return _page("merchant-bookings.html", "/shops/p/%d/bookings" % pid,
                 extra={"index": False, "title": "预约确认 · 旅韩助手",
                        "description": "商家确认客人预约"})


# ---------------- APIs ----------------
@router.get("/api/merchant/plan")
def api_plan():
    with db() as conn:
        return load_plan(conn)


@router.get("/api/admin/merchant-plan")
def api_admin_plan_get(req: Request):
    with db() as conn:
        need_admin(conn, req)
        return load_plan(conn)


@router.post("/api/admin/merchant-plan")
async def api_admin_plan_save(req: Request):
    csrf(req)
    try:
        d = await req.json()
    except Exception:  # noqa: BLE001
        raise HTTPException(400, "请求格式不正确")
    if not isinstance(d, dict):
        raise HTTPException(400, "请求格式不正确")
    monthly = str(d.get("monthly_fee") or "").strip()[:40]
    banner = str(d.get("banner_fee") or "").strip()[:40]
    with db() as conn:
        need_admin(conn, req)
        return {"ok": True, **save_plan(conn, monthly, banner)}


@router.post("/api/merchant/translate")
async def api_translate(req: Request):
    csrf(req)
    limit("mtr:" + ip_of(req), 30, 60, "翻译太频繁，请稍后再试")
    try:
        d = await req.json()
    except Exception:  # noqa: BLE001
        raise HTTPException(400, "请求格式不正确")
    if not isinstance(d, dict):
        raise HTTPException(400, "请求格式不正确")
    text = str(d.get("text") or "").strip()[:MAX_TEXT]
    out = translate_ko_to_zh(text)
    # 绝不把密钥或 provider 内部凭证带回给前端
    return {"zh": out["zh"], "provider": out["provider"], "need_edit": out["need_edit"],
            "has_hangul": out["has_hangul"]}


def _shop_slug(p) -> str:
    return (p.get("ai_chat_slug") or "").strip()


def _bookings_ready(conn) -> bool:
    try:
        r = q(conn, "SELECT to_regclass('public.ai_bookings') AS b, to_regclass('public.ai_sessions') AS s", one=True)
        return bool(r and r["b"] and r["s"])
    except Exception:  # noqa: BLE001
        return False


STATUS_CN = {"requested": "待确认", "confirmed": "已确认", "reschedule_proposed": "建议改时间",
             "arrived": "已到店", "cancelled": "已取消", "declined": "未接"}
STATUS_KO = {"requested": "확인 대기", "confirmed": "확정", "reschedule_proposed": "시간 변경 제안",
             "arrived": "방문 완료", "cancelled": "취소", "declined": "거절"}


def _need_editor(conn, req, pid):
    from shop_promos import _need_editor as need
    return need(conn, req, pid)


@router.get("/api/providers/{pid:int}/bookings")
def api_bookings(req: Request, pid: int):
    with db() as conn:
        p, _uid, _adm = _need_editor(conn, req, pid)
        if not _bookings_ready(conn):
            return {"ready": False, "items": [], "pending": 0}
        slug = _shop_slug(p)
        if not slug:
            return {"ready": True, "items": [], "pending": 0, "note": "还没有接预约"}
        rows = q(conn, """SELECT b.id, b.no, b.shop, b.slot_at, b.party, b.item, b.status
                          FROM ai_bookings b WHERE b.shop=%s
                          AND b.status IN ('requested','confirmed','reschedule_proposed')
                          ORDER BY b.slot_at, b.id LIMIT 50""", (slug,))
        items = []
        for r in rows:
            st = r["status"]
            items.append({
                "id": r["id"], "no": r["no"], "item": r["item"] or "",
                "party": r["party"] or 1,
                "slot_at": r["slot_at"].isoformat() if r["slot_at"] else "",
                "status": st,
                "status_name": STATUS_CN.get(st, st),
                "status_name_ko": STATUS_KO.get(st, st),
                "can_confirm": st in ("requested", "reschedule_proposed"),
            })
        pending = sum(1 for x in items if x["can_confirm"])
        return {"ready": True, "items": items, "pending": pending}


@router.post("/api/providers/{pid:int}/bookings/{bid:int}")
async def api_booking_act(req: Request, pid: int, bid: int):
    csrf(req)
    try:
        d = await req.json()
    except Exception:  # noqa: BLE001
        d = {}
    if not isinstance(d, dict):
        d = {}
    action = str(d.get("action") or "").strip()
    if action not in ("confirm", "decline"):
        raise HTTPException(400, "请选择确认或无法接待")
    with db() as conn:
        p, _uid, _adm = _need_editor(conn, req, pid)
        if not _bookings_ready(conn):
            raise HTTPException(400, "预约功能尚未开放")
        slug = _shop_slug(p)
        if not slug:
            raise HTTPException(400, "还没有接预约")
        row = q(conn, "SELECT id, status, shop FROM ai_bookings WHERE id=%s AND shop=%s", (bid, slug), one=True)
        if not row:
            raise HTTPException(404, "预约不存在")
        if row["status"] not in ("requested", "reschedule_proposed"):
            raise HTTPException(400, "这条预约已经处理过了")
        new = "confirmed" if action == "confirm" else "cancelled"
        q(conn, "UPDATE ai_bookings SET status=%s WHERE id=%s", (new, bid))
        return {"ok": True, "id": bid, "status": new, "status_name": STATUS_CN[new]}
