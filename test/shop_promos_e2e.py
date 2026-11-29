"""店铺页升级（本月活动 / 菜单价目表 / 本月折扣）浏览器端到端（手机视口 390x844）。

run_local(check, shot_dir)：用本机 Postgres 建临时测试库，另起一个本地服务；
    店主在「管理我的店铺」页发布活动、添加菜单 → 店铺页展示 → 列表页角标与「有本月活动」筛选 →
    过期活动（直接写入过去日期）不展示。截图里的店铺名、菜品都标「示例」，只存在于临时测试库。
run_live(base, check, shot_dir)：只读访问线上已入驻商家页（不登录、不写库），核对新区块与空状态。
"""
from __future__ import annotations

import datetime
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
      "Mobile/15E148 MicroMessenger/8.0.50(0x18003237) NetType/WIFI Language/zh_CN")
PG_ADMIN = "postgresql://postgres@127.0.0.1:54329/postgres"
DBNAME = "lvhan_shop_promos_e2e"
DSN = "postgresql://postgres@127.0.0.1:54329/" + DBNAME
H = {"X-LH": "1"}


def _ctx(p):
    browser = p.chromium.launch(headless=True, channel="chrome", args=["--disable-gpu"])
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, user_agent=UA,
                              is_mobile=True, has_touch=True, service_workers="block")
    ctx.add_init_script("try{localStorage.setItem('lvhan-pwa-hint-v1','1')}catch(e){}")
    return browser, ctx


def _full_shot(page, path):
    """整页截图时让底部导航不悬浮在页面中间。"""
    page.add_style_tag(content=".tabbar{position:static!important}#pwaBar{display:none!important}")
    page.wait_for_timeout(200)
    page.screenshot(path=path, full_page=True)


def _fresh_db():
    import psycopg
    a = psycopg.connect(PG_ADMIN, connect_timeout=3)
    a.autocommit = True
    a.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid<>pg_backend_pid()", (DBNAME,))
    a.execute("DROP DATABASE IF EXISTS " + DBNAME)
    a.execute("CREATE DATABASE " + DBNAME)
    a.close()


def _start(env_extra):
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    env = os.environ.copy()
    env.update({"DATABASE_URL": DSN, "COOKIE_INSECURE": "1", "ADMIN_PASSWORD": "e2e-admin-pw-5678", "PYTHONPATH": str(ROOT)})
    env.update(env_extra)
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
                            cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    import httpx
    base = "http://127.0.0.1:%d" % port
    for _ in range(150):
        try:
            if httpx.get(base + "/healthz", timeout=2).status_code == 200:
                return proc, base
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.2)
    proc.kill()
    raise RuntimeError("local db server did not start")


def _seed(owner_nick):
    """示例店铺：名字、菜品、项目都带「示例」字样；照片用站内已有的示范照片（shop-examples）。"""
    import psycopg
    with psycopg.connect(DSN) as pc:
        uid = pc.execute("SELECT id FROM c_users WHERE nickname=%s", (owner_nick,)).fetchone()[0]
        food = pc.execute("""INSERT INTO c_providers(category,name,area,address,services,price,hours,contact_enc,status,user_id,reviewed_at)
            VALUES ('food','【示例】明洞烤肉店（非真实商家）','明洞','서울 중구 명동8길 (示例地址)',
                    '本页为功能演示用的示例店铺，店名、价格与活动都不是真实商家信息。','', '每天 11:00–22:00（示例）',%s,'approved',%s,now())
            RETURNING id""", (b"x", uid)).fetchone()[0]
        clinic = pc.execute("""INSERT INTO c_providers(category,name,area,address,services,price,hours,contact_enc,status,user_id,reviewed_at)
            VALUES ('clinic','【示例】江南皮肤科（非真实机构）','江南','서울 강남구 (示例地址)',
                    '本页为功能演示用的示例页面，项目与价格不是真实机构信息。','', '周一至周六 10:00–19:00（示例）',%s,'approved',%s,now())
            RETURNING id""", (b"x", uid)).fetchone()[0]
        for pid, prefix in ((food, "food"), (clinic, "clinic")):
            for i in range(1, 7):
                data = (ROOT / "static" / "shop-examples" / ("%s-%d.jpg" % (prefix, i))).read_bytes()
                pc.execute("INSERT INTO c_provider_photos(provider_id,pos,data) VALUES (%s,%s,%s)", (pid, i, data))
    return uid, food, clinic


def run_local(check, shot_dir):
    from playwright.sync_api import sync_playwright
    shot_dir = Path(shot_dir); shot_dir.mkdir(parents=True, exist_ok=True)
    try:
        _fresh_db()
    except Exception as e:  # noqa: BLE001
        check("店铺页升级 e2e（无本机 Postgres，跳过）", True, str(e)[:80])
        return
    proc, base = _start({"HIDE_MEDICAL_AESTHETIC": "false", "SKIN_SECTION_ENABLED": "true"})  # 本地验证皮肤科专区功能本身（线上默认关闭）
    try:
        today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).date()
        with sync_playwright() as p:
            browser, ctx = _ctx(p)
            page = ctx.new_page()
            errs = []
            page.on("pageerror", lambda e: errs.append(str(e)))
            page.goto(base + "/shops", wait_until="domcontentloaded")
            r = page.request.post(base + "/api/community/register", headers=H,
                                  data={"account": "e2e-shop-owner@example.com", "password": "Passw0rd!xyz", "nickname": "示例店主", "agree": True})
            check("e2e 店主注册", r.ok, r.text()[:200])
            uid, food, clinic = _seed("示例店主")

            # 1) 空状态
            page.goto(base + "/shops/p/%d" % food, wait_until="networkidle")
            txt = page.inner_text("#box")
            # 默认方案 D（品牌小程序式）
            check("e2e 默认方案 D", page.locator(".s-head").count() == 1 and page.locator(".d-fab").count() == 1)
            check("e2e 空状态：活动引导（D）", "本月还没有活动" in txt and "去发布本月活动" in txt, txt[:300])
            check("e2e 空状态：价目表待商家提供（D）", "价目表" in txt and "待商家提供" in txt, txt[:300])
            check("e2e 轮播 6 张（D）", page.locator("#dhero .sl").count() == 6)
            check("e2e 店铺页无「问 AI」", "问 AI" not in txt and "问问怎么走" in txt)
            # 方案 A 仍可用 ?style=a 打开
            page.goto(base + "/shops/p/%d?style=a" % food, wait_until="networkidle")
            txta = page.inner_text("#box")
            check("e2e 方案 A 空状态：活动引导", "商家暂未发布本月活动" in txta and "去发布本月活动" in txta, txta[:300])
            check("e2e 方案 A 轮播 6 张", page.locator("#hero .slide").count() == 6)
            page.goto(base + "/shops/p/%d" % food, wait_until="networkidle")
            check("e2e 店主条", page.locator(".owner-bar a").count() == 1)

            # 2) 店主在管理页发布活动 + 菜单
            page.goto(base + "/shops/p/%d/manage" % food, wait_until="networkidle")
            page.fill("#aTitle", "示例活动：晚餐到店满 5 万韩元送饮料")
            page.fill("#aDetail", "示例：活动期间到店用餐满 50,000 韩元，送一瓶饮料（以店内实际为准）。")
            page.fill("#aCond", "示例：出示本店铺页，每桌限一次")
            page.click("#aGo")
            page.wait_for_selector("#actCard .li", timeout=10000)
            check("e2e 管理页显示新活动（进行中）", "进行中" in page.inner_text("#actCard"), page.inner_text("#actCard")[:200])
            for item, price, note in (("示例·五花肉（200g）", "17000", "示例价格"), ("示例·调味排骨（250g）", "22000", "示例价格"),
                                      ("示例·大酱汤", "8000", ""), ("示例·冷面", "9000", "")):
                page.fill("#mItem", item); page.fill("#mPrice", price); page.fill("#mNote", note)
                page.click("#mGo")
                page.wait_for_function("(n) => document.querySelector('#menuCard').innerText.indexOf(n) >= 0", arg=item, timeout=10000)
            check("e2e 管理页菜单 4 条", page.locator("#menuCard .li").count() == 4)
            # 菜品照片
            page.locator("input[data-photo]").first.set_input_files(str(ROOT / "static" / "shop-examples" / "food-3.jpg"))
            page.wait_for_function("() => document.querySelector('#menuCard').innerText.indexOf('有照片') >= 0", timeout=15000)
            page.check("input[name=pay][value=card]"); page.check("input[name=pay][value=wechat]"); page.check("input[name=pay][value=alipay]")
            page.select_option("#cn", "yes")
            page.click("#saveInfo")
            page.wait_for_timeout(800)
            _full_shot(page, str(shot_dir / "manage-restaurant-390.png"))

            # 3) 过期活动：直接写入过去日期（API 不允许发布已过期活动）
            import psycopg
            with psycopg.connect(DSN) as pc:
                pc.execute("""INSERT INTO c_provider_activities(provider_id,title,starts_on,ends_on) VALUES (%s,'示例过期活动',%s,%s)""",
                           (food, today - datetime.timedelta(days=10), today - datetime.timedelta(days=1)))

            # 4) 店铺页展示
            # 方案 D（默认）：活动与菜单
            page.goto(base + "/shops/p/%d" % food, wait_until="networkidle")
            page.wait_for_selector(".s-head")
            txtd = page.inner_text("#box")
            check("e2e 方案D 显示本月活动与菜单", "晚餐到店满 5 万韩元送饮料" in txtd and "示例过期活动" not in txtd and "示例·五花肉" in txtd, txtd[:400])
            _full_shot(page, str(shot_dir / "shop-restaurant-d-390.png"))
            # 以下按方案 A 的结构核对（?style=a 仍可用）
            page.goto(base + "/shops/p/%d?style=a" % food, wait_until="networkidle")
            page.wait_for_selector("#secActs .act")
            txt = page.inner_text("#box")
            check("e2e 店铺页显示本月活动", "晚餐到店满 5 万韩元送饮料" in txt and "参与条件" in txt, txt[:300])
            check("e2e 过期活动不显示", "示例过期活动" not in txt)
            check("e2e 店铺页显示菜单与人民币参考", "示例·五花肉" in txt and "₩17,000" in txt and "约 ¥" in txt, txt[:500])
            check("e2e 菜品照片显示", page.locator(".menu-list .ph img").count() == 1)
            check("e2e 支付方式与中文服务", "微信支付" in txt and "有中文服务" in txt)
            check("e2e 本月活动角标", page.locator(".shop-head .badge-act").count() == 1)
            check("e2e 怎么走：地图链接", page.locator("#dsheet a.opt").count() == 4 and page.locator(".maplinks [data-go]").count() == 1)
            _full_shot(page, str(shot_dir / "shop-restaurant-390.png"))
            page.screenshot(path=str(shot_dir / "shop-restaurant-390-top.png"), full_page=False)

            # 5) 列表页：角标 + 「有本月活动」筛选
            page.goto(base + "/shops?cat=food", wait_until="networkidle")
            page.wait_for_selector("#actOnly")
            check("e2e 列表卡片本月活动角标", page.locator("#svcList article.mpost .badge-act").count() == 1)
            page.click("#actOnly")
            page.wait_for_function("() => location.search.indexOf('act=1') >= 0")
            page.wait_for_selector("#actOnly.on")
            n = page.locator("#svcList article.mpost:not(.example-card)").count()
            check("e2e 筛选「有本月活动」只剩有活动的店", n == 1, n)
            page.screenshot(path=str(shot_dir / "shops-list-act-filter-390.png"), full_page=False)

            # 6) 皮肤科：本月折扣（管理员/店主代录入示例）
            month = "%04d-%02d" % (today.year, today.month)
            for item, o, pr in (("示例项目 A（皮肤基础护理）", 120000, 90000), ("示例项目 B（皮肤检测咨询）", 50000, 30000),
                                ("示例项目 C（保湿护理）", 150000, 120000)):
                r = page.request.post(base + "/api/providers/%d/prices" % clinic, headers=H,
                                      data={"kind": "discount", "item": item, "orig_krw": o, "promo_krw": pr, "valid_month": month, "note": "示例价格"})
                check("e2e 添加本月折扣 %s" % item[:6], r.ok, r.text()[:200])
            r = page.request.post(base + "/api/providers/%d/prices" % clinic, headers=H,
                                  data={"kind": "discount", "item": "示例违规", "orig_krw": 10000, "promo_krw": 5000, "valid_month": month, "note": "保证效果无副作用"})
            check("e2e 医疗效果承诺被拒", r.status == 400)
            last = (datetime.date(today.year, today.month, 1) + datetime.timedelta(days=32)).replace(day=1) - datetime.timedelta(days=1)
            r = page.request.post(base + "/api/providers/%d/activities" % clinic, headers=H,
                                  data={"title": "示例：本月站内预约到店", "starts_on": today.isoformat(), "ends_on": last.isoformat(),
                                        "detail": "示例：本月可先通过站内咨询预约到店时间，是否适合做项目由医生面诊决定。", "conditions": "示例：需提前站内预约"})
            check("e2e 皮肤科活动", r.ok, r.text()[:200])
            page.goto(base + "/shops/p/%d?style=a" % clinic, wait_until="networkidle")
            page.wait_for_selector("#secPrices table.disc-t")
            txt = page.inner_text("#box")
            check("e2e 本月折扣表", page.locator("#secPrices tbody tr").count() == 3 and "₩90,000" in txt and "-25%" in txt, txt[:400])
            check("e2e 医疗免责声明", "价格仅供参考，以到店确认为准" in txt and "医生面诊" in txt)
            _full_shot(page, str(shot_dir / "shop-clinic-390.png"))
            page.screenshot(path=str(shot_dir / "shop-clinic-390-top.png"), full_page=False)
            page.goto(base + "/shops/p/%d?style=d" % clinic, wait_until="networkidle")
            page.wait_for_selector(".s-head")
            check("e2e 方案D：店头咨询预约", page.locator(".s-head .s-cta").count() == 1)
            check("e2e 方案D：分类显示皮肤科", "皮肤科" in page.locator(".s-meta").inner_text() and "医美" not in page.locator(".s-head").inner_text(), page.locator(".s-head").inner_text())
            check("e2e 方案D：价目每行咨询预约", page.locator(".s-price li .ask").count() == 3)
            check("e2e 方案D：在线咨询浮钮 + 位置", page.locator(".d-fab").count() == 1 and page.locator("#secLoc").count() == 1)
            check("e2e 方案D：已删去的模块不出现", page.locator(".d-grid, .d-rank, .d-inv, .dqr").count() == 0)
            check("e2e 方案D：没有礼券就不显示", page.locator(".m-tix").count() == 0)
            check("e2e 方案D：评价区（0 条不显示评分）", page.locator("#secRev").count() == 1 and page.locator(".s-star").count() == 0)
            check("e2e 方案D：没有案例就不显示案例区", page.locator("#secCase").count() == 0)
            page.goto(base + "/shops/p/%d/doctors" % clinic, wait_until="networkidle")
            check("e2e 医生团队页占位", "待商家提供" in page.inner_text("#box"))
            page.goto(base + "/medical", wait_until="networkidle")
            page.wait_for_selector(".m-grid")
            check("e2e 皮肤科专区标题", "韩国皮肤科" in page.inner_text(".m-head2") and "医美" not in page.inner_text("body"))
            check("e2e 医美专区：搜索 + 两列卡片 + AI 浮钮", page.locator("#mq").count() == 1 and page.locator(".m-grid .m-c").count() == 1 and page.locator(".m-c .pr").count() == 1)
            check("e2e 皮肤科专区：综合/预约最多/价格最低", page.locator(".m-sort button").count() == 3 and page.locator(".m-sort [data-s=default].on").count() == 1 and "预约最多" in page.inner_text(".m-sort") and "价格最低" in page.inner_text(".m-sort"))
            # 已约满 10 次才展示；再加一家更低价、预约更少的店，核对排序（真实 ai_bookings，不手填）
            adm = ctx.browser.new_context()
            adm.request.post(base + "/api/admin/login", headers=H, data={"password": "e2e-admin-pw-5678"})
            adm.request.post(base + "/api/admin/providers/%d/managed" % clinic, headers=H, data={"managed": True, "note": "示例", "ai_chat_slug": "eclinic"})
            with psycopg.connect(DSN) as pc:
                pc.execute("""CREATE TABLE IF NOT EXISTS ai_sessions(id TEXT PRIMARY KEY, shop TEXT NOT NULL, user_id BIGINT, state JSONB NOT NULL DEFAULT '{}'::jsonb,
                              created_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
                pc.execute("""CREATE TABLE IF NOT EXISTS ai_bookings(id BIGSERIAL PRIMARY KEY, no TEXT UNIQUE NOT NULL, session_id TEXT NOT NULL REFERENCES ai_sessions(id),
                              shop TEXT NOT NULL, slot_at TIMESTAMPTZ NOT NULL, party INT NOT NULL DEFAULT 1, item TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'requested')""")
                pc.execute("INSERT INTO ai_sessions(id,shop,user_id) VALUES ('e1','eclinic',%s)", (uid,))
                for i in range(2):
                    pc.execute("INSERT INTO ai_bookings(no,session_id,shop,slot_at,item,status) VALUES (%s,'e1','eclinic',now(),'示例','confirmed')", ("E%02d" % i,))
            page.goto(base + "/medical", wait_until="networkidle")
            page.wait_for_selector(".m-grid .m-c")
            check("e2e 已约不满 10 次不显示", page.locator(".m-c .bk").count() == 0, page.inner_text(".m-grid"))
            with psycopg.connect(DSN) as pc:
                for i in range(2, 10):
                    pc.execute("INSERT INTO ai_bookings(no,session_id,shop,slot_at,item,status) VALUES (%s,'e1','eclinic',now(),'示例','confirmed')", ("E%02d" % i,))
                clinic_b = pc.execute("""INSERT INTO c_providers(category,name,area,address,services,price,hours,contact_enc,status,user_id,reviewed_at,ai_chat_slug)
                    VALUES ('clinic','【示例】明洞皮肤科（非真实机构）','明洞','서울 중구 (示例地址)','示例','','10:00-19:00',%s,'approved',%s,now(),'eclinic2') RETURNING id""",
                    (b"x", uid)).fetchone()[0]
            r = page.request.post(base + "/api/providers/%d/prices" % clinic_b, headers=H,
                                  data={"kind": "discount", "item": "示例项目 D（基础护理）", "orig_krw": 40000, "promo_krw": 20000, "valid_month": month, "note": "示例价格"})
            check("e2e 添加第二家诊所折扣", r.ok, r.text()[:200])
            with psycopg.connect(DSN) as pc:
                pc.execute("INSERT INTO ai_sessions(id,shop,user_id) VALUES ('e2','eclinic2',%s)", (uid,))
                for i in range(3):
                    pc.execute("INSERT INTO ai_bookings(no,session_id,shop,slot_at,item,status) VALUES (%s,'e2','eclinic2',now(),'示例','confirmed')", ("F%02d" % i,))
            page.goto(base + "/medical", wait_until="networkidle")
            page.wait_for_selector(".m-grid .m-c")
            check("e2e 已约满 10 次显示", page.locator(".m-c .bk").count() == 1 and "已约10" in page.inner_text(".m-grid"), page.inner_text(".m-grid"))
            names = page.locator(".m-c b").all_inner_texts()
            check("e2e 综合默认按入驻顺序", names[0].startswith("【示例】江南") and names[1].startswith("【示例】明洞"), names)
            page.click(".m-sort [data-s=booked]"); page.wait_for_timeout(100)
            names = page.locator(".m-c b").all_inner_texts()
            check("e2e 预约最多按真实预约数", names[0].startswith("【示例】江南") and page.locator(".m-sort [data-s=booked].on").count() == 1, names)
            page.click(".m-sort [data-s=price]"); page.wait_for_timeout(100)
            names = page.locator(".m-c b").all_inner_texts()
            check("e2e 价格最低按起步价", names[0].startswith("【示例】明洞") and "₩20,000" in page.locator(".m-c").first.inner_text(), names)
            adm.close()
            page.fill("#mq", "不存在的诊所"); page.wait_for_timeout(150)
            check("e2e 医美专区：搜索无结果提示", page.locator(".m-empty").count() == 1)
            page.goto(base + "/me/bookings", wait_until="networkidle")
            check("e2e 我的预约：三个分栏", page.locator(".b-tabs button").count() == 3)
            check("e2e 店铺页无脚本报错", not errs, errs[:3])
            ctx.close(); browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            proc.kill()


def run_live(base, check, shot_dir=None):
    """只读：打开线上已入驻商家页，确认新区块加载且无脚本报错（不登录、不写库）。"""
    import httpx
    from playwright.sync_api import sync_playwright
    items = httpx.get(base + "/api/providers", timeout=30).json().get("items") or []
    check("线上：商家列表含 has_activity 字段", all("has_activity" in it for it in items), items[:1])
    if not items:
        return
    pid = items[0]["id"]
    r = httpx.get(base + "/api/providers/%d/extras" % pid, timeout=30)
    check("线上：店铺 extras 接口 200", r.status_code == 200, r.status_code)
    with sync_playwright() as p:
        browser, ctx = _ctx(p)
        page = ctx.new_page()
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.goto(base + "/shops/p/%d" % pid, wait_until="networkidle", timeout=60000)
        page.wait_for_selector(".s-head", timeout=20000)
        txt = page.inner_text("#box")
        check("线上：店铺页默认方案 D（店头 + 右下角在线咨询）", page.locator(".s-head").count() == 1 and page.locator(".d-fab").count() == 1)
        check("线上：店铺页有价目区块", page.locator("#secPrices").count() == 1)
        check("线上：店铺页有位置与交通区块", page.locator("#secLoc").count() == 1 and "位置与交通" in txt)
        check("线上：店铺页无「问 AI」/「医美」字样", "问 AI" not in txt and "医美" not in txt)
        check("线上：店铺页无医生团队区块（皮肤科专区未开）", "医生团队" not in txt)
        check("线上：店铺页无脚本报错", not errs, errs[:3])
        if shot_dir:
            Path(shot_dir).mkdir(parents=True, exist_ok=True)
            _full_shot(page, str(Path(shot_dir) / ("live-shop-%d-390.png" % pid)))
        page.goto(base + "/shops?cat=food", wait_until="networkidle", timeout=60000)
        page.wait_for_selector("#actOnly", timeout=20000)
        check("线上：列表页有「有本月活动」筛选", page.locator("#actOnly").count() == 1)
        ctx.close(); browser.close()


if __name__ == "__main__":
    ok = [0, 0]
    def _c(name, cond, info=""):
        ok[0 if cond else 1] += 1
        print(("PASS " if cond else "FAIL ") + name + ("" if cond else " " + str(info)[:300]))
    run_local(_c, "/workspace/lvhan-shop-v2")
    live = os.environ.get("LH_LIVE_BASE", "").strip().rstrip("/")
    if live:
        run_live(live, _c, "/workspace/lvhan-shop-v2")
    print("%d passed, %d failed" % tuple(ok))
    sys.exit(1 if ok[1] else 0)
