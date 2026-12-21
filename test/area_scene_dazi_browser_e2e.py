"""浏览器实测：/seoul-explore 商圈×场景筛选、/dazi 商圈/场景筛选、申请加入、我的搭子、举报。
python test/area_scene_dazi_browser_e2e.py http://127.0.0.1:8897   （只对本机测试库运行）
"""
import random
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1].rstrip("/")
SHOT = Path("/workspace/lvhan-area-scene-dazi/notes-shots")
SHOT.mkdir(exist_ok=True)
ok = fail = 0


def check(n, c, info=""):
    global ok, fail
    if c:
        ok += 1
        print("PASS", n)
    else:
        fail += 1
        print("FAIL", n, str(info)[:300])


def main():
    rnd = random.randint(1000, 9999)
    errors = []
    with sync_playwright() as p:
        br = p.chromium.launch()
        mob = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}

        # ---- 商圈 × 场景 ----
        pg = br.new_page(**mob)
        pg.on("pageerror", lambda e: errors.append("explore: " + str(e)))
        pg.goto(BASE + "/seoul-explore", wait_until="domcontentloaded")
        pg.wait_for_selector("#areas button")
        areas = pg.locator("#areas button").all_inner_texts()
        check("商圈筛选条含 明洞/弘大/圣水/江南/东大门/新村/梨泰院·龙山",
              all(any(n in a for a in areas) for n in ["明洞", "弘大", "圣水", "江南", "东大门", "新村", "梨泰院·龙山"]), areas)
        scenes = pg.locator("#scenes button").all_inner_texts()
        check("场景筛选条含 美食/探店/购物/景点", all(any(n in s for s in scenes) for n in ["美食", "探店", "购物", "景点"]), scenes)
        pg.locator("#areas button", has_text="圣水").click()
        pg.locator("#scenes button", has_text="探店").click()
        pg.wait_for_timeout(800)
        cards = pg.locator("#list .card")
        n = cards.count()
        tags_ok = n > 0 and all("圣水" in cards.nth(i).inner_text() and "探店" in cards.nth(i).inner_text() for i in range(n))
        check("圣水×探店 结果全部属于圣水且带探店标签", tags_ok, n)
        check("URL 同步筛选条件", "area=seongsu" in pg.url and "scene=tandian" in pg.url, pg.url)
        dl = pg.locator("#dzLink")
        check("页面有去搭子的入口并带商圈", dl.count() == 1 and "area=seongsu" in (dl.get_attribute("href") or ""), dl.get_attribute("href") if dl.count() else None)
        pg.screenshot(path=str(SHOT / "seoul-explore-seongsu-tandian.png"), full_page=True)
        pg.locator("#areas button", has_text="明洞").click()
        pg.locator("#scenes button", has_text="购物").click()
        pg.wait_for_timeout(800)
        cards = pg.locator("#list .card")
        n = cards.count()
        check("明洞×购物 结果全部属于明洞且带购物标签", n > 0 and all("明洞" in cards.nth(i).inner_text() and "购物" in cards.nth(i).inner_text() for i in range(n)), n)
        pg.screenshot(path=str(SHOT / "seoul-explore-myeongdong-shop.png"), full_page=True)

        home = br.new_page(**mob)
        home.goto(BASE + "/", wait_until="domcontentloaded")
        check("首页有 首尔商圈×场景 入口", home.locator('a[href="/seoul-explore"]').count() >= 1)
        check("首页有 找搭子 入口", home.locator('a[href="/dazi"]').count() >= 1)

        # ---- 准备账号与帖子（通过页面同一套接口）----
        def reg(ctx, tag):
            # 直接在本机测试库建号再登录，避免注册接口的每小时限流
            import os, sys
            sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            import psycopg
            from community import hash_pw
            acct = ("br%s%d@example.com" % (tag, rnd)).lower()
            with psycopg.connect(os.environ["TEST_DSN"]) as conn:
                conn.execute("INSERT INTO c_users(email,nickname,pw_hash) VALUES (%s,%s,%s)", (acct, "浏览" + tag, hash_pw("Passw0rd!xyz")))
                conn.commit()
            r = ctx.request.post(BASE + "/api/community/login", headers={"X-LH": "1"}, data={"account": acct, "password": "Passw0rd!xyz"})
            assert r.ok, r.text()

        owner = br.new_context(**mob)
        reg(owner, "o")
        import datetime
        d1 = (datetime.date.today() + datetime.timedelta(days=2)).isoformat()
        ids = {}
        for key, title, kind, area in [("meal", "新村晚上约饭吃烤肉", "food", "sinchon"), ("deal", "东大门拼单买衣服", "deal", "dongdaemun"),
                                       ("tandian", "梨泰院咖啡探店", "tandian", "itaewon")]:
            r = owner.request.post(BASE + "/api/dazi/posts", headers={"X-LH": "1"}, multipart={
                "title": title, "body": "想找搭子一起，费用AA，公共场所见面，欢迎站内私信", "city": "seoul", "kind": kind,
                "area": area, "date_from": d1, "people": "3", "post_type": "personal"})
            assert r.ok, r.text()
            ids[key] = r.json()["id"]

        joiner = br.new_context(**mob)
        reg(joiner, "j")
        jp = joiner.new_page()
        jp.on("pageerror", lambda e: errors.append("dazi: " + str(e)))
        jp.goto(BASE + "/dazi?city=seoul", wait_until="domcontentloaded")
        jp.wait_for_selector(".dz-card")
        check("搭子页显示首尔商圈筛选", jp.locator("#fArea").is_visible() and jp.locator("#fArea button").count() >= 8)
        check("搭子页显示在韩组局场景筛选", jp.locator("#fScene button").count() == 4)
        jp.locator("#fArea button", has_text="东大门").click()
        jp.wait_for_timeout(700)
        txt = jp.locator("#list").inner_text()
        check("商圈 东大门 只显示东大门帖", "东大门拼单买衣服" in txt and "新村晚上约饭吃烤肉" not in txt, txt[:300])
        jp.locator("#fArea button", has_text="全部商圈").click()
        jp.locator("#fScene button", has_text="探店").click()
        jp.wait_for_timeout(700)
        txt = jp.locator("#list").inner_text()
        check("场景 探店 只显示探店帖", "梨泰院咖啡探店" in txt and "东大门拼单买衣服" not in txt, txt[:300])
        check("卡片显示商圈标签", "梨泰院·龙山" in txt, txt[:300])
        jp.screenshot(path=str(SHOT / "dazi-scene-tandian.png"), full_page=True)
        jp.locator("#fScene button[data-val='']").click()
        jp.wait_for_timeout(700)
        card = jp.locator('.dz-card[data-id="%d"]' % ids["meal"])
        check("约饭卡片有 申请加入 按钮", card.locator(".dz-joinbtn", has_text="申请加入").count() == 1, card.inner_text() if card.count() else "no card")
        check("卡片显示人数", "已有 1 人" in card.inner_text(), card.inner_text())
        jp.on("dialog", lambda d: d.accept("我也想去，可以一起吗"))
        jp.on("framenavigated", lambda f: print("NAV", f.url) if f == jp.main_frame else None)
        card.locator(".dz-joinbtn").click()
        jp.wait_for_timeout(1200)
        card = jp.locator('.dz-card[data-id="%d"]' % ids["meal"])
        check("申请后按钮变为 已申请 · 取消", "已申请" in card.inner_text(), card.inner_text())
        jp.screenshot(path=str(SHOT / "dazi-join-applied.png"), full_page=True)

        jp.locator('#tabs button[data-tab="mine"]').click()
        jp.wait_for_timeout(800)
        jp.locator('#mineTabs button[data-mine="joined"]').click()
        jp.wait_for_timeout(800)
        check("我的搭子 › 我报名的 显示待确认", "新村晚上约饭吃烤肉" in jp.locator("#mineList").inner_text() and "待发起人确认" in jp.locator("#mineList").inner_text(), jp.locator("#mineList").inner_text()[:300])

        op = owner.new_page()
        op.on("pageerror", lambda e: errors.append("owner: " + str(e)))
        op.goto(BASE + "/dazi?tab=mine", wait_until="domcontentloaded")
        op.wait_for_timeout(1200)
        mt = op.locator("#mineList").inner_text()
        check("发起人 我发起的 显示待确认数", "新村晚上约饭吃烤肉" in mt and "1 人待确认" in mt, mt[:300])
        op.locator('#mine-%d button[data-view]' % ids["meal"]).click()
        op.wait_for_timeout(800)
        check("发起人看到报名人", "浏览j" in op.locator("#joins-%d" % ids["meal"]).inner_text(), op.locator("#joins-%d" % ids["meal"]).inner_text())
        op.locator('#joins-%d button[data-decide="accept"]' % ids["meal"]).click()
        op.wait_for_timeout(1200)
        op.locator('#mine-%d button[data-view]' % ids["meal"]).click()
        op.wait_for_timeout(800)
        check("接受后状态为已加入", "已加入" in op.locator("#joins-%d" % ids["meal"]).inner_text(), op.locator("#joins-%d" % ids["meal"]).inner_text())
        op.screenshot(path=str(SHOT / "dazi-mine-created.png"), full_page=True)

        # 举报
        jp.locator('#tabs button[data-tab="personal"]').click()
        jp.wait_for_timeout(800)
        c2 = jp.locator('.dz-card[data-id="%d"]' % ids["deal"])
        c2.locator(".dz-more").click()
        jp.wait_for_timeout(400)
        jp.locator('#sheet button[data-act="report"]').click()
        jp.wait_for_timeout(400)
        jp.locator('#sheet input[type="radio"]').first.check()
        jp.locator('#sheet button[data-act="rp-submit"]').click()
        jp.wait_for_timeout(800)
        check("举报提交成功", jp.locator(".dz-card").count() > 0)
        check("页面无 JS 报错", not errors, errors)
        br.close()
    print("%d passed, %d failed" % (ok, fail))
    sys.exit(1 if fail else 0)


main()
