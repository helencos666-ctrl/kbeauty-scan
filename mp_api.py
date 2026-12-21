"""小程序专用只读接口（为下一个小程序版本准备；当前送审的 1.0.0 仍用本地演示数据，不受影响）。

- GET /api/mp/buddy/list?city=首尔&date=2026-12-01  → 真实「找搭子」帖子（网站 /dazi 同源数据，访客可见范围）
- GET /api/mp/merchants?board=hotel|car             → 真实商家专区帖子（隐藏医美）
字段与小程序 utils/api.js 注释里的约定一致。只输出网站上本来就公开显示的内容（昵称、标题、日期），不输出联系方式。
"""
from __future__ import annotations

import datetime

from fastapi import APIRouter, Request

router = APIRouter()
CITY_ZH2CODE = {"首尔": "seoul", "釜山": "busan", "济州": "jeju", "济州岛": "jeju"}
TIER_NAME = {0: "注册用户", 1: "会员", 2: "高级会员", 3: "商家"}


def _days(a, b):
    try:
        return max(1, (datetime.date.fromisoformat(b) - datetime.date.fromisoformat(a)).days + 1)
    except Exception:  # noqa: BLE001
        return None


@router.get("/api/mp/buddy/list")
def mp_buddy_list(req: Request, city: str = "", date: str = "", people: int = 0):
    from dazi import api_list
    code = CITY_ZH2CODE.get((city or "").strip(), "")
    d = (date or "").strip()[:10]
    try:
        datetime.date.fromisoformat(d)
    except ValueError:
        d = ""
    res = api_list(req, tab="personal", city=code, kind="", date=d, gender="", kw="", offset=0, limit_n=30)
    items = []
    for p in res.get("posts") or []:
        m = p.get("dazi") or {}
        if p.get("expired") or m.get("expired"):
            continue
        total = int(m.get("people") or 0)
        items.append({"id": p["id"], "date": m.get("date_from") or (p.get("time") or "")[:10],
                      "days": _days(m.get("date_from"), m.get("date_to")) if m.get("date_to") else None,
                      "city": m.get("city_name") or p.get("area") or "", "people": 1,
                      "need": max(1, total - 1) if total else None, "theme": p.get("title") or p.get("excerpt") or "",
                      "style": [x for x in (m.get("kind_name"), m.get("gender_name") if m.get("gender") not in (None, "any") else None) if x],
                      "nick": p.get("author") or "", "tier": TIER_NAME.get(p.get("author_tier"), ""),
                      "url": "https://lvhanzhushou.com/community/post/%s" % p["id"]})
    return {"items": items}


@router.get("/api/mp/merchants")
def mp_merchants(req: Request, board: str = ""):
    from community import api_merchant_feed
    want = (board or "").strip()
    if want == "clinic":
        return {"items": [], "unavailable": True, "message": "该分类暂未开放"}
    res = api_merchant_feed(req, cat="", before=0, limit_n=30)
    items = []
    for p in res.get("posts") or []:
        b = p.get("board") or ""
        if want and b != want:
            continue
        if b == "clinic" or p.get("merchant_cat") == "clinic":
            continue
        items.append({"id": p["id"], "board": b, "cat": p.get("merchant_cat_name") or p.get("board_name") or "",
                      "name": p.get("title") or "", "area": p.get("area") or p.get("place") or "",
                      "price": p.get("offer") or "", "station": "", "lat": None, "lng": None,
                      "coupon": p.get("offer") or "", "valid_until": p.get("valid_until"),
                      "verified": bool(p.get("author_verified")), "nick": p.get("author") or "",
                      "url": "https://lvhanzhushou.com/community/post/%s" % p["id"]})
    return {"items": items}


# ---------------- 小程序：在韩约饭 / 拼单 / 探店搭子（JSON；登录用 Bearer 会话） ----------------
def _mp_item(p):
    m = p.get("dazi") or {}
    j = p.get("join") or {}
    total = int(m.get("people") or 0)
    return {"id": p["id"], "title": p.get("title") or "", "excerpt": p.get("excerpt") or "",
            "date": m.get("date_from") or (p.get("time") or "")[:10], "date_to": m.get("date_to"),
            "city": m.get("city") or "", "city_name": m.get("city_name") or p.get("area") or "",
            "area": m.get("area"), "area_name": m.get("area_name"),
            "kind": m.get("kind"), "kind_name": m.get("kind_name"),
            "scene": m.get("scene"), "scene_name": m.get("scene_name"),
            "people": total or None, "joined": j.get("joined", 1), "full": bool(j.get("full")),
            "need": max(0, total - int(j.get("joined", 1))) if total else None,
            "gender": m.get("gender") or "any", "gender_name": m.get("gender_name") or "不限",
            "my_status": j.get("my_status"), "is_owner": bool(j.get("is_owner")),
            "nick": p.get("author") or "", "author_id": p.get("author_id"),
            "cover": p.get("cover")}


@router.get("/api/mp/buddy/options")
def mp_buddy_options():
    from dazi import api_options
    from seoul_explore import api_options as ex_options
    o = api_options()
    return {"cities": o["cities"], "kinds": o["kinds"], "scenes": o["scenes"], "areas": ex_options()["areas"],
            "genders": o["genders"], "safety_tips": o["safety_tips"], "notice": o["notice"],
            "report_reasons": o["report_reasons"]}


@router.get("/api/mp/buddy/feed")
def mp_buddy_feed(req: Request, city: str = "", area: str = "", scene: str = "", kind: str = "",
                  date: str = "", offset: int = 0):
    """按 城市 / 首尔商圈 × 场景（约饭·拼单·探店）浏览搭子。"""
    from dazi import api_list, CITY_D
    code = CITY_ZH2CODE.get((city or "").strip(), (city or "").strip())
    if code and code not in CITY_D:
        code = ""
    if area and not code:
        code = "seoul"
    res = api_list(req, tab="personal", city=code, kind=(kind or "").strip(), date=(date or "").strip()[:10],
                   gender="", kw="", offset=offset, limit_n=30, area=(area or "").strip(), scene=(scene or "").strip())
    items = [_mp_item(p) for p in res.get("posts") or [] if not (p.get("expired") or (p.get("dazi") or {}).get("expired"))
             and not p.get("pinned")]
    return {"items": items, "more": res.get("more"), "next_offset": res.get("next_offset")}


@router.post("/api/mp/buddy/posts")
async def mp_buddy_create(req: Request):
    from dazi import api_new
    d = await _mp_json(req)
    g = lambda k, dflt="": str(d.get(k) if d.get(k) is not None else dflt)
    return await api_new(req, title=g("title"), body=g("body"), city=g("city", "seoul"), kind=g("kind"),
                         date_from=g("date_from"), date_to=g("date_to"), people=g("people"),
                         gender=g("gender", "any"), post_type="personal", area=g("area"), images=[])


async def _mp_json(req: Request):
    try:
        d = await req.json()
    except Exception:
        d = {}
    return d if isinstance(d, dict) else {}


def _mp_forward_json(req: Request, d: dict):
    """把整理后的 JSON 交给 dazi 接口读取（Request.json 会缓存第一次解析的结果）。"""
    req._json = d
    return req


@router.post("/api/mp/buddy/posts/{pid}/join")
async def mp_buddy_join(pid: int, req: Request):
    from dazi import api_join
    d = await _mp_json(req)
    return await api_join(pid, _mp_forward_json(req, {"note": str(d.get("note") or "")}))


@router.post("/api/mp/buddy/posts/{pid}/cancel")
def mp_buddy_cancel(pid: int, req: Request):
    from dazi import api_join_cancel
    return api_join_cancel(pid, req)


@router.get("/api/mp/buddy/posts/{pid}/joins")
def mp_buddy_joins(pid: int, req: Request):
    from dazi import api_joins
    return api_joins(pid, req)


@router.post("/api/mp/buddy/posts/{pid}/joins/{uid}")
async def mp_buddy_decide(pid: int, uid: int, req: Request):
    from dazi import api_join_decide
    d = await _mp_json(req)
    return await api_join_decide(pid, uid, _mp_forward_json(req, {"action": str(d.get("action") or "")}))


@router.get("/api/mp/buddy/mine")
def mp_buddy_mine(req: Request):
    from dazi import api_mine
    return api_mine(req)


@router.post("/api/mp/buddy/report")
async def mp_buddy_report(req: Request):
    from dazi import api_report
    d = await _mp_json(req)
    return await api_report(_mp_forward_json(req, {"post_id": d.get("post_id"), "reason": d.get("reason"),
                                                   "note": d.get("note")}))


@router.post("/api/mp/buddy/block/{uid}")
def mp_buddy_block(uid: int, req: Request):
    from friends import api_block
    return api_block(req, uid)
