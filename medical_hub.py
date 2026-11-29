"""韩国皮肤科专区落地页 /medical：医院卡片、项目分类（跨诊所筛选）、本店礼券、本月活动横幅、1v1 中文顾问（AI 咨询）。

只展示站内已审核入驻的诊所和它们自己发布的价格/活动/礼券；皮肤科开关（HIDE_MEDICAL_AESTHETIC）开启时整页不开放。
"""
from __future__ import annotations

import os
import re

from fastapi import APIRouter, HTTPException, Request

from community import _page, current_user, db, q
from feature_flags import UNAVAILABLE_MSG, hide_medical_aesthetic, skin_section_enabled

router = APIRouter()

MED_CATS = [
    ("skincare", "基础护肤", r"护肤|清洁|面部护理|皮肤管理|스킨케어"),
    ("booster", "皮肤水光", r"水光|丽珠兰|Rejuran|补水|스킨부스터|리쥬란"),
    ("scalp", "头皮护理", r"头皮|脱发|두피"),
    ("contour", "瘦脸瘦身", r"瘦脸|瘦身|溶脂|轮廓|윤곽|바디"),
    ("stemcell", "干细胞", r"干细胞|줄기세포"),
    ("botox", "肉毒", r"肉毒|Botox|保妥适|보톡스"),
    ("filler", "填充", r"填充|玻尿酸|필러"),
    ("lifting", "提升", r"提升|埋线|线雕|Shrink|超声|热玛吉|Thermage|Ulthera|리프팅|실리프팅"),
    ("laser", "激光", r"激光|皮秒|LDM|祛斑|레이저|피코"),
    ("other", "其他", r""),
]
DISCLAIMER = ("韩国皮肤科专区只展示在旅韩助手审核入驻的合法医疗机构及其自行发布的信息。价格仅供参考，以到店确认为准；"
              "是否适合做项目须由医生面诊决定，本页不构成医疗效果承诺。旅韩助手不提供医疗中介或陪诊服务。")
# 诊所卡片上的「已约 N」只在达到该门槛时显示；N 是旅韩助手已确认/已到店的真实预约数，不接受手填或虚构。
BOOKED_DISPLAY_MIN = 10


def cat_of(name: str) -> str:
    for key, _label, rx in MED_CATS:
        if rx and re.search(rx, name or "", re.I):
            return key
    return "other"


def _consult(clinics):
    slug = (os.environ.get("MEDICAL_AI_SLUG") or "").strip()
    if slug:
        return {"href": "/ai/" + slug, "kind": "ai"}
    with_ai = [c for c in clinics if c["cta"]["kind"] == "ai"]
    if len(with_ai) == 1:
        return {"href": with_ai[0]["cta"]["href"], "kind": "ai", "clinic": with_ai[0]["name"]}
    return {"href": "#hospitals", "kind": "pick"}


BOOK_TABS = {"pending": ("待服务", ("requested", "confirmed", "reschedule_proposed")),
             "done": ("已完成", ("arrived",)),
             "cancelled": ("已取消", ("cancelled", "declined", "no_show"))}
BOOK_STATUS_CN = {"requested": "等待诊所确认", "confirmed": "已确认", "reschedule_proposed": "诊所建议改时间", "arrived": "已到店",
                  "cancelled": "已取消", "declined": "诊所无法接待", "no_show": "未到店"}


def bookings_ready(conn) -> bool:
    """预约数据来自 AI 咨询（ai_bookings，随 AI 咨询上线）。表不存在就当作没有预约数据。"""
    try:
        r = q(conn, "SELECT to_regclass('public.ai_bookings') AS b, to_regclass('public.ai_sessions') AS s", one=True)
        return bool(r and r["b"] and r["s"])
    except Exception:  # noqa: BLE001
        return False


def booking_counts(conn, slugs):
    """每家诊所真实的已确认/已到店预约数（旅韩助手预约）；没有预约数据时返回 {}。卡片展示见 BOOKED_DISPLAY_MIN。"""
    slugs = [x for x in slugs if x]
    if not slugs or not bookings_ready(conn):
        return {}
    rows = q(conn, "SELECT shop, count(*)::int AS n FROM ai_bookings WHERE shop = ANY(%s) AND status IN ('confirmed','arrived') GROUP BY shop", (slugs,))
    return {r["shop"]: r["n"] for r in rows}


def hub_payload(conn, uid=None):
    from providers import _load_photo_map, _pub
    from shop_promos import (_act_out, _coupons_points, _cta, _info_out, _load_doctors, _load_lists, _price_out, _rate,
                             act_state, price_state, today_kst, month_str)
    rows = q(conn, """SELECT id, category, name, name_ko, area, address, services, price, hours, (photo IS NOT NULL) AS has_photo,
                             highlights, theme, ai_chat_slug, cn_service, pay_methods, transit, extra, managed_by
                      FROM c_providers WHERE status='approved' AND category='clinic' ORDER BY id""")
    pmap = _load_photo_map(conn, [r["id"] for r in rows])
    rate, _rt = _rate(conn)
    t = today_kst()
    clinics, items, acts, coupons = [], [], [], []
    bcount = booking_counts(conn, [(r.get("ai_chat_slug") or "").strip() for r in rows])
    from provider_reviews import rating_map
    rmap = rating_map(conn, [r["id"] for r in rows])
    for r in rows:
        o = _pub(r, pmap.get(r["id"]) or [])
        hl = [x for x in (r.get("highlights") or "").split("\n") if x.strip()]
        tagline = (r.get("services") or "").strip().split("\n")[0].split("。")[0][:40]
        a_rows, p_rows = _load_lists(conn, r["id"])
        my_acts = [_act_out(a, t) for a in a_rows if act_state(a, t) == "active"]
        my_items = [_price_out(p, rate, t) for p in p_rows if p["kind"] == "discount" and price_state(p, t) == "active"]
        cp = _coupons_points(conn, r["id"], uid)
        c = {"id": r["id"], "name": r["name"], "name_ko": r.get("name_ko") or "", "area": r["area"], "photo": o["photo"],
             "tagline": tagline, "highlights": hl[:3], "href": "/shops/p/%d" % r["id"], "cta": _cta(r),
             "has_activity": bool(my_acts), "items": len(my_items), "doctors": len(_load_doctors(conn, r["id"])),
             "cn_service": _info_out(r)["cn_service_name"]}
        slug = (r.get("ai_chat_slug") or "").strip()
        n = bcount.get(slug, 0) if slug else 0
        c["booked_n"] = n
        c["booked"] = n if n >= BOOKED_DISPLAY_MIN else None
        prices = [it["promo_krw"] for it in my_items if it.get("promo_krw")]
        c["from_krw"] = min(prices) if prices else None
        c["from_sample"] = bool(prices) and "示例" in min(my_items, key=lambda it: it.get("promo_krw") or 10**12)["item"]
        tag = ""
        if my_acts:
            tag = "本月活动"
        elif r.get("cn_service") == "yes":
            tag = "中文服务"
        elif hl:
            tag = re.sub(r"[（(].*?[）)]", "", hl[0]).strip()[:8]
        c["tag"] = tag
        c["rating"] = rmap.get(r["id"])
        c["search"] = " ".join([r["name"], r.get("name_ko") or "", r["area"] or "", r.get("services") or ""] + [it["item"] for it in my_items])
        clinics.append(c)
        for a in my_acts:
            acts.append(dict(a, clinic=r["name"], clinic_id=r["id"], href=c["href"] + "#secActs"))
        for it in my_items:
            items.append(dict(it, clinic=r["name"], clinic_id=r["id"], cat=cat_of(it["item"]), href=c["href"], consult=c["cta"]["href"]))
        for k in cp.get("coupons") or []:
            coupons.append(dict(k, clinic=r["name"], clinic_id=r["id"]))
    acts.sort(key=lambda a: a["ends_on"])
    counts = {}
    for it in items:
        counts[it["cat"]] = counts.get(it["cat"], 0) + 1
    areas = []
    for c in clinics:
        if c["area"] and c["area"] not in areas:
            areas.append(c["area"])
    return {"areas": areas, "bookings_ready": bookings_ready(conn), "booked_display_min": BOOKED_DISPLAY_MIN,
            "month": month_str(t), "today": t.isoformat(), "clinics": clinics, "items": items, "activities": acts, "coupons": coupons,
            "cats": [{"key": k, "label": lb, "count": counts.get(k, 0)} for k, lb, _rx in MED_CATS],
            "consult": _consult(clinics), "disclaimer": DISCLAIMER}


def _need_skin():
    """皮肤科专区开关（SKIN_SECTION_ENABLED）关闭时，专区页面和接口按不存在处理，和上线前一样返回 404。"""
    if not skin_section_enabled():
        raise HTTPException(404, "页面不存在")


@router.get("/medical")
def p_medical():
    _need_skin()
    return _page("medical.html", "/medical", extra={"title": "韩国皮肤科 · 旅韩助手", "description": "旅韩助手韩国皮肤科专区：入驻诊所、本月项目价、礼券和中文咨询。"})


@router.get("/api/medical/hub")
def api_medical_hub(req: Request):
    if not skin_section_enabled() or hide_medical_aesthetic():
        return {"unavailable": True, "message": UNAVAILABLE_MSG}
    with db() as conn:
        u = current_user(conn, req)
        return hub_payload(conn, u["id"] if u else None)


# ---------------- 我的预约 ----------------
@router.get("/me/bookings")
def p_my_bookings():
    _need_skin()
    return _page("my-bookings.html", "/me/bookings", extra={"index": False, "title": "我的预约 · 旅韩助手", "description": "在 AI 咨询里预约的到店记录"})


@router.get("/api/me/bookings")
def api_my_bookings(req: Request):
    _need_skin()
    with db() as conn:
        u = current_user(conn, req)
        if not bookings_ready(conn):
            return {"ready": False, "user": bool(u), "tabs": [{"key": k, "label": v[0], "items": []} for k, v in BOOK_TABS.items()],
                    "note": "预约功能会随 AI 咨询一起开放。现在可以先点「在线咨询」，在对话里约到店时间。"}
        if not u:
            return {"ready": True, "user": False, "tabs": [{"key": k, "label": v[0], "items": []} for k, v in BOOK_TABS.items()]}
        rows = q(conn, """SELECT b.no, b.shop, b.slot_at, b.party, b.item, b.status, p.id AS pid, p.name AS shop_name
                          FROM ai_bookings b JOIN ai_sessions s ON s.id=b.session_id
                          LEFT JOIN c_providers p ON p.ai_chat_slug=b.shop AND p.status='approved'
                          WHERE s.user_id=%s ORDER BY b.slot_at DESC LIMIT 100""", (u["id"],))
    tabs = []
    for k, (label, sts) in BOOK_TABS.items():
        tabs.append({"key": k, "label": label, "items": [
            {"no": r["no"], "shop": r["shop_name"] or r["shop"], "href": ("/shops/p/%d" % r["pid"]) if r["pid"] else "",
             "chat": "/ai/" + r["shop"], "slot": r["slot_at"].astimezone(__import__("datetime").timezone(__import__("datetime").timedelta(hours=9))).strftime("%Y-%m-%d %H:%M"),
             "party": r["party"], "item": r["item"], "status": r["status"], "status_cn": BOOK_STATUS_CN.get(r["status"], r["status"])}
            for r in rows if r["status"] in sts]})
    return {"ready": True, "user": True, "tabs": tabs}
