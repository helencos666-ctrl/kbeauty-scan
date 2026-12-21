"""首尔生活圈 × 场景 双维度筛选（只读）。

把网站已有的公开资料（美食 food.json、景点 attractions.json、购物 shopping-stores.json）
按首尔商圈（明洞、弘大、圣水、江南、东大门、新村、梨泰院·龙山……）和场景（美食、探店、购物、景点）组合筛选。
- 不新增数据、不改原数据文件；景点没有 area_id，按地址/区域文字归到商圈。
- 诊所、皮肤科、医院等医疗类内容一律不收录（与 HIDE_MEDICAL_AESTHETIC 一致）。
- 输出不含电话等联系方式。
"""
from __future__ import annotations

import json
import os
import re
from functools import lru_cache

from fastapi import APIRouter, HTTPException

router = APIRouter()
BASE = os.path.dirname(os.path.abspath(__file__))

# 首尔生活圈（商圈）。words 用来把没有 area_id 的条目按文字归类；顺序即匹配优先级。
AREAS = [
    ("myeongdong", "明洞", ["明洞", "명동", "小公洞", "南山洞"]),
    ("hongdae", "弘大", ["弘大", "홍대", "延南", "西桥洞", "合井", "望远", "上水", "상수"]),
    ("seongsu", "圣水", ["圣水", "성수", "首尔林", "서울숲"]),
    ("gangnam", "江南", ["江南", "강남", "狎鸥亭", "清潭", "新沙", "三成", "COEX", "奉恩寺", "瑞草", "良才", "盘浦"]),
    ("dongdaemun", "东大门", ["东大门", "동대문", "广藏市场", "DDP", "奖忠"]),
    ("sinchon", "新村", ["新村", "신촌", "梨大", "延世"]),
    ("itaewon", "梨泰院·龙山", ["梨泰院", "이태원", "汉南", "龙山", "용산", "三角地", "解放村"]),
    ("bukchon", "钟路·北村", ["北村", "钟路", "景福宫", "三清", "西村", "仁寺洞", "光化门", "昌德宫", "益善洞"]),
    ("seoul_station", "首尔站·南大门", ["首尔站", "南大门", "会贤"]),
    ("cityhall", "市厅·德寿宫", ["市厅", "德寿宫", "贞洞", "乙支路"]),
    ("jamsil", "蚕室", ["蚕室", "잠실", "石村湖", "乐天世界"]),
    ("yeouido", "汝矣岛", ["汝矣岛", "여의도"]),
]
AREA_D = {k: n for k, n, _ in AREAS}
AREA_WORDS = {k: w for k, _, w in AREAS}
# 搭子帖按文字归商圈时用（含用户常用写法）
AREA_KEYS = [k for k, _, _ in AREAS]

SCENES = [("food", "美食", "🍚"), ("tandian", "探店", "☕"), ("shop", "购物", "🛍️"), ("play", "景点", "🎡")]
SCENE_D = {k: n for k, n, _ in SCENES}

MEDICAL_RE = re.compile(
    r"医美|皮肤科|诊所|医院|医生|整形|注射|激光|玻尿酸|肉毒|피부과|병원|의원|성형|clinic|hospital", re.I)


def _load(name):
    try:
        with open(os.path.join(BASE, "static", name), encoding="utf-8") as f:
            d = json.load(f)
        return d.get("items") if isinstance(d, dict) else d
    except Exception:  # noqa: BLE001
        return []


def area_from_text(text: str) -> str:
    t = text or ""
    for k, _, words in AREAS:
        if any(w in t for w in words):
            return k
    return ""


@lru_cache(maxsize=1)
def _catalog():
    out = []
    for it in _load("food.json") or []:
        if it.get("city") != "seoul":
            continue
        cat = it.get("category") or ""
        scenes = ["food"] + (["tandian"] if cat in ("cafe", "street") else [])
        aid = it.get("area_id") if it.get("area_id") in AREA_D else area_from_text(
            " ".join(str(it.get(k) or "") for k in ("area", "name_zh", "address", "station")))
        out.append(_item("food", it, aid, scenes, it.get("cuisine") or ""))
    for it in _load("shopping-stores.json") or []:
        if it.get("city") != "seoul":
            continue
        scenes = ["shop"] + (["tandian"] if it.get("category") == "beauty" else [])
        aid = it.get("area_id") if it.get("area_id") in AREA_D else area_from_text(
            " ".join(str(it.get(k) or "") for k in ("area", "name_zh", "address", "station")))
        out.append(_item("shopping", it, aid, scenes, ""))
    for it in _load("attractions.json") or []:
        if it.get("city") != "seoul":
            continue
        cat = it.get("category") or ""
        scenes = ["play"]
        if cat == "market":
            scenes = ["shop", "food"]
        elif cat == "hidden":
            scenes = ["play", "tandian"]
        aid = area_from_text(" ".join(str(it.get(k) or "") for k in ("area", "name_zh", "station", "address")))
        out.append(_item("attractions", it, aid, scenes, ""))
    return [x for x in out if not MEDICAL_RE.search(x["_blob"])]


def _item(src, it, aid, scenes, sub):
    name = it.get("name_zh") or ""
    blob = " ".join(str(it.get(k) or "") for k in ("name_zh", "name_ko", "desc", "category"))
    return {
        "id": "%s:%s" % (src, it.get("id")),
        "src": src,
        "name": name,
        "ko": it.get("name_ko") or "",
        "area": aid or "other",
        "area_name": AREA_D.get(aid, "首尔其他"),
        "scenes": scenes,
        "scene_names": [SCENE_D[s] for s in scenes],
        "sub": sub,
        "station": it.get("station") or "",
        "desc": (it.get("desc") or "")[:90],
        "cover": ("/static/" + it["cover"].lstrip("/")) if it.get("cover") and not str(it["cover"]).startswith(("http", "/")) else (it.get("cover") or ""),
        "url": "/%s#%s" % (src, it.get("id")),
        "_blob": blob,
    }


@router.get("/api/seoul/explore/options")
def api_options():
    cat = _catalog()
    areas = []
    for k, n, _ in AREAS:
        areas.append({"key": k, "name": n, "count": sum(1 for x in cat if x["area"] == k)})
    areas.append({"key": "other", "name": "首尔其他", "count": sum(1 for x in cat if x["area"] == "other")})
    return {"areas": areas, "scenes": [{"key": k, "name": n, "icon": i} for k, n, i in SCENES]}


@router.get("/api/seoul/explore")
def api_explore(area: str = "", scene: str = "", kw: str = "", offset: int = 0, limit_n: int = 30):
    area = (area or "").strip()
    scene = (scene or "").strip()
    if area and area not in AREA_D and area != "other":
        raise HTTPException(400, "商圈不存在")
    if scene and scene not in SCENE_D:
        raise HTTPException(400, "场景不存在")
    kw = (kw or "").strip().lower()[:30]
    offset = max(0, min(offset, 2000))
    limit_n = max(1, min(limit_n, 60))
    rows = [x for x in _catalog()
            if (not area or x["area"] == area)
            and (not scene or scene in x["scenes"])
            and (not kw or kw in (x["name"] + " " + x["ko"] + " " + x["desc"] + " " + x["station"]).lower())]
    page = rows[offset: offset + limit_n]
    return {"area": area, "scene": scene, "total": len(rows),
            "items": [{k: v for k, v in x.items() if k != "_blob"} for x in page],
            "more": offset + limit_n < len(rows), "next_offset": offset + len(page)}


@router.get("/seoul-explore")
def p_explore():
    from seo import html_file_response
    return html_file_response("seoul-explore.html", "/seoul-explore")
