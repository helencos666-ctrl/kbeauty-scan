"""公开页隐藏商业服务、韩国生活、开业活动入口（找搭子 2026-12-21 起网页版默认重新展示，HIDE_DAZI=true 可再隐藏）。默认开启，环境变量设为 false 可恢复。不删任何数据。"""
from __future__ import annotations

import os, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("COOKIE_INSECURE", "1")
os.environ.pop("DATABASE_URL", None)
for k in ("HIDE_DAZI", "HIDE_BUSINESS_SERVICES", "HIDE_KOREA_LIFE", "HIDE_OPENING_PROMO"):
    os.environ.pop(k, None)

from fastapi.testclient import TestClient
from app import app

ok = fail = 0


def check(name, cond, info=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS", name)
    else:
        fail += 1
        print("FAIL", name, str(info)[:400])


def main():
    c = TestClient(app)
    r = c.get("/api/site-flags")
    flags = r.json() if r.status_code == 200 else {}
    check("flags 默认隐藏商业服务/韩国生活/开业活动，找搭子默认展示",
          r.status_code == 200 and flags.get("hide_dazi") is False
          and flags.get("hide_business_services") is True
          and flags.get("hide_korea_life") is True
          and flags.get("hide_opening_promo") is True, r.text[:200])

    home = c.get("/").text
    cats = home.split('<div class="cats">', 1)[1].split("</div>", 1)[0] if '<div class="cats">' in home else ""
    check("首页宫格重新显示找搭子", 'href="/dazi"' in cats and "找搭子" in cats, cats)
    check("首页宫格仍有美食购物景点酒店", all(w in cats for w in ["/food", "/shopping", "/attractions", "/places?category=hotel"]))
    nav = home.split('<nav class="tabbar"', 1)[1].split("</nav>", 1)[0] if '<nav class="tabbar"' in home else ""
    check("首页底栏无商业服务", "商业服务" not in nav and 'data-nav="services"' not in nav, nav[:300])
    check("首页底栏仍有首页/关注/发布/购物节/行程安排/我的",
          all(w in nav for w in ["首页", "关注", "发布", "购物节", "行程安排", "我的"]))
    check("首页轮播无商业服务广告", 'alt="DAYONE：商业服务，点击查看"' not in home and 'href="/shops"><img src="/static/home-ads/ad-3.jpg' not in home)
    check("全部功能无找商家入口", 'i>🏪</i>找商家' not in home)
    check("全部功能仍保留我是商家", "我是商家 · 入驻并发布服务" in home)

    me = c.get("/me").text
    check("我的页重新显示找搭子入口", 'href="/dazi"' in me)

    comm = c.get("/community").text
    check("韩友圈重新显示找搭子", 'href="/dazi"' in comm)

    shops = c.get("/shops").text
    check("商家页无韩国生活区块", 'id="localTitle"' not in shops and "韩国生活" not in shops)
    check("商家页仍可打开", c.get("/shops").status_code == 200 and "商家" in shops)

    dazi = c.get("/dazi")
    check("直达 /dazi 仍可打开", dazi.status_code == 200 and "找搭子" in dazi.text)
    check("首页无开业活动条", 'id="openPromo"' not in home)
    me_vis = me.split("<nav", 1)[0]
    check("我的页无开业活动入口", 'id="openPromoRow"' not in me and 'href="/opening"' not in me_vis)
    fest = c.get("/festival").text
    check("购物节页无开业活动区块", 'id="lhOpeningSec"' not in fest and 'id="lhOpeningList"' not in fest and "旅韩助手开业活动" not in fest)
    points = c.get("/points").text
    check("积分页无开业活动卡片", 'id="openPromo"' not in points)
    op = c.get("/opening")
    check("直达 /opening 仍可打开", op.status_code == 200)


    # 恢复开关后入口重新出现（不改代码、不删数据）
    os.environ["HIDE_DAZI"] = "false"
    os.environ["HIDE_BUSINESS_SERVICES"] = "false"
    os.environ["HIDE_KOREA_LIFE"] = "false"
    os.environ["HIDE_OPENING_PROMO"] = "false"
    try:
        r = c.get("/api/site-flags")
        flags = r.json()
        check("关闭开关后 flags 为显示",
              flags.get("hide_dazi") is False and flags.get("hide_business_services") is False
              and flags.get("hide_korea_life") is False and flags.get("hide_opening_promo") is False, r.text[:200])
        home = c.get("/").text
        check("关闭开关后首页出现找搭子", 'href="/dazi"' in home and "找搭子" in home)
        check("关闭开关后底栏出现商业服务", "商业服务" in home and 'data-nav="services"' in home)
        shops = c.get("/shops").text
        check("关闭开关后商家页出现韩国生活", 'id="localTitle"' in shops and "韩国生活" in shops)
        home = c.get("/").text
        check("关闭开关后首页出现开业活动条", 'id="openPromo"' in home)
        me = c.get("/me").text
        check("关闭开关后我的页出现开业活动", 'id="openPromoRow"' in me and 'href="/opening"' in me)
    finally:
        for k in ("HIDE_DAZI", "HIDE_BUSINESS_SERVICES", "HIDE_KOREA_LIFE", "HIDE_OPENING_PROMO"):
            os.environ.pop(k, None)

    os.environ["HIDE_DAZI"] = "true"
    try:
        check("HIDE_DAZI=true 仍可隐藏找搭子入口", 'href="/dazi"' not in c.get("/").text)
    finally:
        os.environ.pop("HIDE_DAZI", None)

    print("%s passed, %s failed" % (ok, fail))
    if fail:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
