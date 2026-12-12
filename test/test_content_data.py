"""静态内容数据校验（food / attractions / itineraries）：python test/test_content_data.py
- id 唯一、必填字段齐全、分类/商圈合法、路线引用的景点存在
- 公开内容不出现站长个人直播间/自家产品与功效类字眼
- 2026-12-09 测试分支新增条目都带官方来源链接
- 2026-12-12 测试分支新增条目：官方来源、本地照片文件、CC 许可署名
"""
import json, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
S = os.path.join(ROOT, "static")
fails = 0
def check(name, ok, info=""):
    global fails
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else " " + str(info)[:300]))
    fails += 0 if ok else 1

food = json.load(open(os.path.join(S, "food.json"), encoding="utf-8"))
attr = json.load(open(os.path.join(S, "attractions.json"), encoding="utf-8"))
its = json.load(open(os.path.join(S, "itineraries.json"), encoding="utf-8"))

for label, d in (("food", food), ("attractions", attr)):
    ids = [i["id"] for i in d["items"]]
    dup = sorted({x for x in ids if ids.count(x) > 1})
    check(f"{label} id 唯一", not dup, dup)
    cats = {c["id"] for c in d["categories"]}
    bad = [i["id"] for i in d["items"] if i.get("category") not in cats]
    check(f"{label} 分类合法", not bad, bad)
    miss = [i["id"] for i in d["items"] if not all(i.get(k) for k in ("name_zh", "name_ko", "city", "city_zh", "desc", "transport"))]
    check(f"{label} 必填字段齐全", not miss, miss)
    badm = [i["id"] for i in d["items"] if i.get("months") and not all(isinstance(m, int) and 1 <= m <= 12 for m in i["months"])]
    check(f"{label} months 为 1–12", not badm, badm)

areas = {a["id"] for a in food["areas"]} | {"other"}
bad = [i["id"] for i in food["items"] if i.get("area_id") and i["area_id"] not in areas]
check("food area_id 都在 areas 里", not bad, bad)

aids = {i["id"] for i in attr["items"]}
rids = [r["id"] for r in its]
check("路线 id 唯一", len(rids) == len(set(rids)), rids)
for r in its:
    check(f"路线 {r['id']} days 与 days_detail 一致", r["days"] == len(r["days_detail"]))
    for d in r["days_detail"]:
        check(f"路线 {r['id']} 第{d['day']}天 stops 非空", bool(d.get("stops")) and bool(d.get("note")))
        missing = [x for x in d.get("dest_ids", []) if x not in aids]
        # 旧路线沿用小程序目的地 id；新路线必须引用本站 attractions.json
        if r["id"].startswith("winter-"):
            check(f"路线 {r['id']} 引用的景点都存在", not missing, missing)

blob = json.dumps([food["items"], attr["items"], its], ensure_ascii=False)
for w in ("韩国大叔", "魅奈丽", "McNally", "MCNALLY", "眼霜", "眼袋", "皱纹", "消肿", "直播间", "找搭子"):
    check(f"公开内容不含「{w}」", w not in blob)

NEW_FOOD = ["jinjujip-yeouido", "seongminchon-yeouido", "goryeojeong-yeouido", "somunnan-seongsu-gamjatang",
            "sadelles-kith-seongsu", "hyeongje-galbi-sinchon", "wanchai-sinchon", "daepo-jjimdak-sinchon",
            "mabongnim-sindang", "dongdaemun-grilled-fish-alley", "saebyeokjip-cheongdam", "paldo-milbang-gangnam"]
NEW_ATTR = ["gyeonghuigung", "unhyeongung", "seodaemun-prison", "mmca-seoul", "national-folk-museum",
            "seoul-botanic-park", "naksan-park", "gwanghwamun-market-2026", "seoul-plaza-skating-2026",
            "seoul-light-ddp-2026", "hangang-xmas-market-2026", "bosingak-bell-2026"]
fi = {i["id"]: i for i in food["items"]}; ai = {i["id"]: i for i in attr["items"]}
# 2026-12-09 批 12 家首尔饭店：2026-12-12 用户决定「没有照片的等以后有了照片再补就行，先上架」，
# 所以必须存在且有官方来源；没有照片只提示 WARN，不算失败。
for x in NEW_FOOD:
    i = fi.get(x) or {}
    check(f"12-09 饭店 {x} 存在且有官方来源", bool(i) and i.get("source_url", "").startswith("https://") and "查阅 2026-12-09" in i.get("source_note", ""))
    if i and not i.get("cover"):
        print(f"WARN 12-09 饭店 {x} 暂无照片，待以后补")
for x in NEW_ATTR:
    i = ai.get(x) or {}
    check(f"新增景点 {x} 存在且有官方来源", bool(i) and i.get("source_url", "").startswith("https://") and "查阅 2026-12-09" in i.get("source_note", ""))
    check(f"12-09 景点 {x} 有照片且文件存在", bool(i) and bool(i.get("cover")) and all(os.path.isfile(os.path.join(ROOT, p.lstrip("/"))) for p in (i.get("photos") or [i.get("cover","/none")])) and bool(i.get("photo_credit")))
ev = [ai[x] for x in NEW_ATTR if x.endswith("-2026")]
check("冬季活动都标了 winter 与月份", all(e.get("season") == "winter" and 12 in e.get("months", []) for e in ev))

# 2026-12-12 测试分支：首尔以外饭店/景点，每条都要有官方来源 + 本地照片 + CC 许可署名
NEW12_FOOD = ["sokcho-tourist-fishery-market", "gangneung-jungang-market", "jumunjin-fish-market", "sorae-port-fish-market"]
NEW12_ATTR = ["camellia-hill", "hallim-park", "yongmeori-coast", "songjeong-beach", "busan-museum",
              "gwangbok-tree-festival-2026", "ojukheon", "cheongchoho-lake", "incheon-jayu-park", "jajangmyeon-museum"]
def photo_ok(i):
    ps = i.get("photos") or []
    if not i.get("cover") or i["cover"] not in ps:
        return False
    files_ok = all(os.path.isfile(os.path.join(ROOT, x.split("?")[0].lstrip("/"))) for x in ps)
    return files_ok and "Wikimedia Commons" in i.get("photo_credit", "") and ("CC" in i.get("photo_credit", ""))
for x in NEW12_FOOD:
    i = fi.get(x) or {}
    check(f"12-12 新增饭店 {x} 有官方来源", bool(i) and i.get("source_url", "").startswith("https://") and "查阅 2026-12-12" in i.get("source_note", ""))
    check(f"12-12 新增饭店 {x} 照片存在且有许可", bool(i) and photo_ok(i))
    check(f"12-12 新增饭店 {x} 不在首尔", i.get("city") != "seoul")
for x in NEW12_ATTR:
    i = ai.get(x) or {}
    if x in ("hallim-park", "busan-museum"):
        # 这两处已由 12-10／12-11 日更先上线，合并时保留线上条目（来源日期不同），只要求存在且有官方来源
        check(f"12-12 景点 {x} 存在且有官方来源（已在线上，去重保留）", bool(i) and i.get("source_url", "").startswith("https://"))
    else:
        check(f"12-12 新增景点 {x} 有官方来源", bool(i) and i.get("source_url", "").startswith("https://") and "查阅 2026-12-12" in i.get("source_note", ""))
    check(f"12-12 新增景点 {x} 照片存在且有许可", bool(i) and photo_ok(i))
    check(f"12-12 新增景点 {x} 不在首尔", i.get("city") != "seoul")
check("12-12 冬季路线存在", {"winter-busan-day", "winter-jeju-west"} <= set(rids))
# 本次上线新增的全部地点都必须有照片
added_ids = set(NEW_ATTR) | set(NEW12_FOOD) | set(NEW12_ATTR)
nophoto = [x for x in added_ids if not ((fi.get(x) or ai.get(x) or {}).get("cover"))]
check("本次新增地点全部有 cover 照片", not nophoto, nophoto)
# 所有带 cover 的条目，本地图片文件都要存在
miss = [i["id"] for d in (food, attr) for i in d["items"] if i.get("cover", "").startswith("/static/")
        and not os.path.isfile(os.path.join(ROOT, i["cover"].split("?")[0].lstrip("/")))]
check("所有 cover 图片文件存在", not miss, miss)

print("---- %d failed ----" % fails)
sys.exit(1 if fails else 0)
