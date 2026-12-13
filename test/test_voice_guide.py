"""AI 语音导游：路线只引用真实景点，页面可打开，首页入口不改底部七格。
python test/test_voice_guide.py
"""
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
os.environ.setdefault("COOKIE_INSECURE", "1")
os.environ.pop("DATABASE_URL", None)

ok = fail = 0


def check(name, cond, info=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS", name)
    else:
        fail += 1
        print("FAIL", name, str(info)[:400])


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


attr = json.load(open(os.path.join(ROOT, "static", "attractions.json"), encoding="utf-8"))
food = json.load(open(os.path.join(ROOT, "static", "food.json"), encoding="utf-8"))
routes = json.load(open(os.path.join(ROOT, "static", "voice-routes.json"), encoding="utf-8"))
html = read("static", "voice-guide.html")
js = read("static", "voice-guide.js")
css = read("static", "voice-guide.css")
index = read("static", "index.html")
phrases = read("static", "phrases.js")
aids = {i["id"]: i for i in attr["items"]}
fareas = {a["id"] for a in food["areas"]}
food_n = {}
for it in food["items"]:
    food_n[it.get("area_id") or ""] = food_n.get(it.get("area_id") or "", 0) + 1

cities = {c["id"] for c in routes["cities"]}
check("五个城市", cities == {"seoul", "busan", "jeju", "gyeongju", "incheon"})
wanted = {"明洞", "景福宫", "南山", "弘大", "圣水洞", "江南"}
have = {a["zh"] for a in routes["areas"] if a["city"] == "seoul"}
check("首尔商圈筛选", wanted <= have, have)

for area in routes["areas"]:
    check("区域 %s 有景点" % area["id"], bool(area["ids"]))
    missing = [i for i in area["ids"] if i not in aids]
    check("区域 %s 的 id 都在景点资料里" % area["id"], not missing, missing)
    bad_city = [i for i in area["ids"] if aids.get(i, {}).get("city") != area["city"]]
    check("区域 %s 城市一致" % area["id"], not bad_city, bad_city)
    for key in ("food_area", "nearby_food"):
        v = area.get(key) or ""
        if v:
            check("区域 %s 美食分区 %s 存在且有店" % (area["id"], v), v in fareas and food_n.get(v, 0) > 0, v)

for route in routes["routes"]:
    missing = [i for i in route["ids"] if i not in aids]
    check("路线 %s 引用真实景点" % route["id"], not missing and len(route["ids"]) >= 2, missing)
    area = next(a for a in routes["areas"] if a["id"] == route["area"])
    check("路线 %s 落在对应区域" % route["id"], set(route["ids"]) <= set(area["ids"]) and route["city"] == area["city"])

blob = html + js + css + json.dumps(routes, ensure_ascii=False)
for w in ("韩国大叔", "魅奈丽", "McNally", "眼霜", "眼袋", "直播间", "智能眼镜", "AR眼镜", "HUD"):
    check("语音导游不含「%s」" % w, w not in blob)
check("没有眼镜模式开关", "眼镜" not in html and "眼镜" not in js)

for label in ("导览", "提问", "韩语", "贴士", "连播", "上一站", "下一站", "播放", "暂停", "停止"):
    check("文案 " + label, label in html or label in js)
check("语速档", all(s in js for s in ("0.85", "1.1", "1.25")))
check("出租车韩语句式", "가 주세요" in js)
check("只用 Web Speech，不请求付费朗读接口", "/api/tts" not in js and "speechSynthesis" in js and "SpeechRecognition" in js)
check("载入景点与美食资料", "/static/attractions.json" in js and "/static/food.json" in js)

kos = re.findall(r"ko: '([^']+)'", js)
check("韩语卡片 15 到 20 句", 15 <= len(kos) <= 20, len(kos))
missing_ko = [k for k in kos if k not in phrases]
check("韩语句都来自站内常用句", not missing_ko, missing_ko)
for title in ("T-money", "Climate Card", "WOWPASS", "退税", "Kakao T", "1330"):
    check("贴士 " + title, title in js)

home = index.split('id="p-home"')[1].split('id="p-cos"')[0]
check("首页有语音导游入口", 'class="vg-entry"' in home and 'href="/voice-guide"' in home)
check("首页入口不在三件套格子里", home.split('<div class="core">', 1)[1].split("<!-- B.", 1)[0].count("<a href=") == 3)
check("吃喝玩乐宫格仍在", all(h in home for h in ('href="/food"', 'href="/shopping"', 'href="/attractions"', 'href="/places?category=hotel"')))
nav = re.search(r'<nav class="tabbar"[^>]*>.*?</nav>', index, re.S).group(0)
check("底部导航未被改成八格", nav.count("<a ") == 7 and "语音导游" not in nav)
check("全部功能里也能找到", 'href="/voice-guide"' in index.split('id="p-more"')[1])

from fastapi.testclient import TestClient
from app import app

c = TestClient(app)
page = c.get("/voice-guide")
check("GET /voice-guide 200", page.status_code == 200 and "AI 语音导游" in page.text and "voice-guide.js" in page.text, page.status_code)
check("页面带 CSP", "content-security-policy" in {k.lower() for k in page.headers.keys()})
home_r = c.get("/")
check("首页仍可打开且有入口", home_r.status_code == 200 and 'href="/voice-guide"' in home_r.text and "旅韩三件套" in home_r.text)
check("首页底栏文案还在", all(w in home_r.text for w in ("首页", "关注", "发布", "购物节", "行程安排", "我的")))
sm = c.get("/sitemap.xml")
check("sitemap 含语音导游", sm.status_code == 200 and "/voice-guide" in sm.text)
attr_page = c.get("/attractions")
food_page = c.get("/food")
check("景点页和美食页仍可打开", attr_page.status_code == 200 and "景点" in attr_page.text and food_page.status_code == 200 and "美食" in food_page.text)
js_r = c.get("/static/voice-guide.js")
css_r = c.get("/static/voice-guide.css")
data_r = c.get("/static/voice-routes.json")
check("静态资源可访问", js_r.status_code == 200 and css_r.status_code == 200 and data_r.status_code == 200 and "gyeongbokgung" in data_r.text)

print("%s passed, %s failed" % (ok, fail))
if fail:
    raise SystemExit(1)
