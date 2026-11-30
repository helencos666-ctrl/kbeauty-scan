"""达人探店浏览器端到端（手机 390px）：发帖关联店铺 → 商家上架达人券 → 游客从帖子领券 → 扫码入口核销 → 达人等级页 → 店铺页/主页/足迹 → 后台。

python test/tandian_browser_e2e.py            # 本机：独立 Postgres 测试库 + 本机服务，账号/店铺都标「测试」，只在测试库里
python test/tandian_browser_e2e.py --live URL # 线上：只读检查（不登录、不发帖、不领券），页面能打开、空状态正常、接口权限正确
"""
import io, json, os, random, socket, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHOTS = Path(os.environ.get("TD_SHOTS", "/workspace/lvhan-tandian-logs/shots"))
ok = fail = 0


def check(name, cond, info=""):
    global ok, fail
    if cond:
        ok += 1; print("PASS", name)
    else:
        fail += 1; print("FAIL", name, str(info)[:300])


def jpg(path, color):
    from PIL import Image
    Image.new("RGB", (800, 600), color).save(path, "JPEG")
    return str(path)


def mobile(browser):
    c = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True,
                               locale="zh-CN", service_workers="block",
                               user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")
    c.add_init_script("""try { localStorage.setItem('lvhan-pwa-hint-v1','1');
      localStorage.setItem('lh_opening_popup_day', new Date(Date.now()+9*3600e3).toISOString().slice(0,10));
      sessionStorage.setItem('lh_splash_seen','1'); } catch (e) {}""")
    return c


def watch(page, errs):
    page.on("pageerror", lambda e: errs.append(str(e)))
    page.on("console", lambda m: errs.append("console: " + m.text) if m.type == "error" and "Content Security Policy" in m.text else None)


def live(base):
    import httpx
    from playwright.sync_api import sync_playwright
    SHOTS.mkdir(parents=True, exist_ok=True)
    h = httpx.get(base + "/healthz/deep", timeout=60).json()
    check("/healthz/deep ok", h.get("ok") is True, h)
    check("/healthz/deep 达人探店数据表可读", (h.get("checks") or {}).get("tandian", {}).get("ok") is True, h.get("checks"))
    print("commit", h.get("commit"))
    for p in ("/creator", "/td/coupons", "/shops/p/1/verify", "/admin/creator", "/community/new"):
        r = httpx.get(base + p, timeout=60)
        check("线上 %s 200" % p, r.status_code == 200 and "旅行币" not in r.text, r.status_code)
    m = httpx.get(base + "/api/td/meta", timeout=60).json()
    check("线上等级规则 Lv0~Lv3 + 6 项权益", [x["lv"] for x in m["levels"]] == [0, 1, 2, 3] and len(m["rights"]) == 6, m)
    s = httpx.get(base + "/api/td/shops/search?kw=", timeout=60).json()["items"]
    check("线上店铺搜索可用", isinstance(s, list) and len(s) > 0, len(s))
    sid = s[0]["id"] if s else 1
    d = httpx.get(base + "/api/td/shops/%d" % sid, timeout=60)
    check("线上店铺谁来探过接口", d.status_code == 200 and "visitors" in d.json(), d.text[:200])
    check("线上未登录不能领券", httpx.post(base + "/api/td/claim", json={"offer_id": 1}, headers={"X-LH": "1"}, timeout=60).status_code == 401)
    check("线上未登录不能进核销后台", httpx.get(base + "/api/td/merchant/%d" % sid, timeout=60).status_code == 401)
    check("线上未登录不能核销", httpx.post(base + "/api/td/merchant/%d/redeem" % sid, json={"code": "ABCD2345", "spend_krw": 1}, headers={"X-LH": "1"}, timeout=60).status_code == 401)
    check("线上非管理员不能看佣金", httpx.get(base + "/api/admin/td", timeout=60).status_code == 401)
    check("线上无效券码入口回到我的券", httpx.get(base + "/td/v/ZZZZ2222", timeout=60, follow_redirects=False).headers.get("location") == "/td/coupons")
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        ctx = mobile(b); pg = ctx.new_page(); errs = []; watch(pg, errs)
        pg.goto(base + "/shops/p/%d" % sid, wait_until="networkidle", timeout=90000)
        pg.wait_for_selector("#secTandian", timeout=30000)
        t = pg.inner_text("#secTandian")
        check("线上店铺页显示「谁来探过」", "谁来探过" in t, t[:200])
        pg.locator("#secTandian").scroll_into_view_if_needed(); pg.screenshot(path=str(SHOTS / "live-shop-tandian.png"))
        pg.goto(base + "/creator", wait_until="networkidle", timeout=90000); pg.wait_for_timeout(1200)
        body = pg.inner_text("body")
        check("线上达人中心（未登录）显示登录引导 + 等级权益 + 规则 + 攻略", all(w in body for w in ("登录", "等级权益", "等级规则", "升级攻略", "免费体验", "佣金加成", "优质商单")), body[:300])
        pg.screenshot(path=str(SHOTS / "live-creator-anon.png"), full_page=True)
        pg.goto(base + "/community/new", wait_until="networkidle", timeout=90000); pg.wait_for_timeout(800)
        check("线上发帖页有关联探店店铺", pg.locator("#tdPick").count() == 1)
        pg.goto(base + "/td/coupons", wait_until="networkidle", timeout=90000); pg.wait_for_timeout(800)
        check("线上我的探店券（未登录）提示登录", "登录" in pg.inner_text("#box"))
        check("线上页面无脚本报错", not errs, errs[:3])
        b.close()


def local():
    import httpx, psycopg
    from playwright.sync_api import sync_playwright
    SHOTS.mkdir(parents=True, exist_ok=True)
    dbname = "lvhan_tandian_ui"
    a = psycopg.connect("postgresql://postgres@127.0.0.1:54329/postgres", connect_timeout=3); a.autocommit = True
    a.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid<>pg_backend_pid()", (dbname,))
    a.execute("DROP DATABASE IF EXISTS " + dbname); a.execute("CREATE DATABASE " + dbname); a.close()
    dsn = "postgresql://postgres@127.0.0.1:54329/" + dbname
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    env = dict(os.environ, DATABASE_URL=dsn, COOKIE_INSECURE="1", ADMIN_PASSWORD="test-admin-pw-1234", PUBLIC_BASE_URL="http://127.0.0.1:%d" % port)
    env.pop("DEEPSEEK_API_KEY", None)
    srv = subprocess.Popen([sys.executable, "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
                           cwd=str(ROOT), env=env, stdout=open("/tmp/td_ui_srv.log", "w"), stderr=subprocess.STDOUT)
    base = "http://127.0.0.1:%d" % port
    try:
        for _ in range(150):
            try:
                if httpx.get(base + "/healthz", timeout=2).status_code == 200: break
            except Exception: pass
            time.sleep(0.2)
        H = {"X-LH": "1"}
        rnd = random.randint(100000, 999999)
        acc = {}
        for k, nick in (("owner", "测试店主"), ("creator", "测试达人"), ("tour", "测试游客")):
            acc[k] = f"{k}{rnd}@example.com"
            r = httpx.post(base + "/api/community/register", json={"account": acc[k], "password": "Passw0rd!xyz", "nickname": nick, "agree": True}, headers=H, timeout=30)
            check("注册 " + nick, r.status_code == 200, r.text)
        with psycopg.connect(dsn) as pc:
            ids = dict(pc.execute("SELECT nickname, id FROM c_users").fetchall())
            pc.execute("UPDATE c_users SET tier=1 WHERE nickname LIKE '测试%%'")
            shop = pc.execute("""INSERT INTO c_providers(category,name,area,address,services,price,hours,contact_enc,status,user_id,reviewed_at)
                                 VALUES ('food','测试烤肉店（测试库）','明洞','서울 중구 명동길 1','测试烤肉','测试','11:00-22:00',%s,'approved',%s,now()) RETURNING id""",
                              (b"x", ids["测试店主"])).fetchone()[0]
        imgs = [jpg(Path("/tmp/td_a.jpg"), (190, 90, 60)), jpg(Path("/tmp/td_b.jpg"), (60, 120, 160))]
        with sync_playwright() as p:
            b = p.chromium.launch(headless=True)
            errs = []

            def ctx_for(k):
                c = mobile(b)
                r = c.request.post(base + "/api/community/login", data=json.dumps({"account": acc[k], "password": "Passw0rd!xyz"}), headers={"X-LH": "1", "Content-Type": "application/json"})
                check("登录 " + k, r.ok, r.text()[:200])
                pg = c.new_page(); watch(pg, errs)
                return c, pg

            # 1) 达人：发 2 图探店帖，关联店铺
            cc, cp = ctx_for("creator")
            cp.goto(base + "/community/new", wait_until="networkidle")
            cp.wait_for_selector("#form", state="visible", timeout=15000)
            cp.set_input_files("#pick", imgs); cp.wait_for_timeout(1500)
            cp.fill("#title", "测试探店：明洞烤肉")
            cp.fill("#body", "测试：环境不错，菜单有中文。")
            cp.click("#tdKw"); cp.fill("#tdKw", "烤肉"); cp.wait_for_selector("#tdList button[data-id]", timeout=10000)
            cp.click("#tdList button[data-id]")
            check("发帖页选中关联店铺", cp.locator("#tdSel").is_visible() and "测试烤肉店" in cp.inner_text("#tdSel"))
            cp.locator("#tdPick").scroll_into_view_if_needed(); cp.screenshot(path=str(SHOTS / "compose-link-shop.png"))
            cp.check("#agree"); cp.click("#send")
            cp.wait_for_url("**/community/post/*", timeout=20000)
            post_id = int(cp.url.rstrip("/").split("/")[-1])
            with psycopg.connect(dsn) as pc:
                n_img = pc.execute("SELECT count(*) FROM c_images WHERE post_id=%s", (post_id,)).fetchone()[0]
                link = pc.execute("SELECT provider_id FROM c_td_links WHERE post_id=%s", (post_id,)).fetchone()
            check("探店帖 2 张图入库", n_img == 2, n_img)
            check("探店帖已关联店铺", link and link[0] == shop, link)
            cp.wait_for_selector("#tdPost", timeout=15000)
            check("帖子页显示探店店铺卡", "测试烤肉店" in cp.inner_text("#tdPost"))

            # 2) 商家：上架达人券
            oc, op = ctx_for("owner")
            op.goto(base + "/shops/p/%d/verify" % shop, wait_until="networkidle"); op.wait_for_selector("#oTitle", timeout=15000)
            op.fill("#oTitle", "测试达人券：双人套餐立减₩5,000"); op.fill("#oTerms", "测试条件：堂食可用"); op.fill("#oStock", "50")
            op.click("#oSave"); op.wait_for_timeout(1500)
            check("商家上架达人券", "上架中" in op.inner_text("#offerCard"), op.inner_text("#offerCard")[:200])
            op.screenshot(path=str(SHOTS / "merchant-verify-offer.png"), full_page=True)

            # 3) 游客：从帖子领券
            tc, tp = ctx_for("tour")
            tp.goto(base + "/community/post/%d" % post_id, wait_until="networkidle"); tp.wait_for_selector("#tdPost [data-td-claim]", timeout=15000)
            tp.locator("#tdPost").scroll_into_view_if_needed(); tp.screenshot(path=str(SHOTS / "post-claim.png"))
            tp.click("#tdPost [data-td-claim]"); tp.wait_for_url("**/td/coupons*", timeout=15000)
            tp.wait_for_selector(".td-code", timeout=10000)
            code = tp.inner_text(".td-code").strip()
            try:
                tp.wait_for_function("() => { const i = document.querySelector('img.td-qr'); return !!(i && i.complete && i.naturalWidth > 100); }", timeout=15000)
                qr_ok = True
            except Exception:
                qr_ok = False
            check("我的探店券显示券码和二维码", len(code) == 9 and qr_ok, code)
            tp.screenshot(path=str(SHOTS / "my-coupon.png"), full_page=True)

            # 4) 商家：扫码入口 → 核销（填消费金额）
            op.goto(base + "/td/v/" + code.replace("-", ""), wait_until="networkidle")
            check("扫码进入本店核销页并带上券码", "/shops/p/%d/verify?code=" % shop in op.url, op.url)
            op.wait_for_selector("#spend", timeout=15000)
            op.fill("#spend", "58000"); op.screenshot(path=str(SHOTS / "merchant-redeem-confirm.png"))
            op.click("#doRedeem"); op.wait_for_timeout(2500)
            op.wait_for_selector(".td-rec", timeout=15000)
            txt = op.inner_text("body")
            check("核销记录出现（含达人、金额、佣金）", "测试达人" in txt and "₩58,000" in txt and "₩2,900" in txt, txt[:400])
            op.screenshot(path=str(SHOTS / "merchant-redeemed.png"), full_page=True)
            tp.reload(wait_until="networkidle"); tp.wait_for_timeout(800)
            check("游客券变为已核销", "已核销" in tp.inner_text("#box"))

            # 5) 达人：等级页
            cp.goto(base + "/creator", wait_until="networkidle"); cp.wait_for_selector(".lv-hero", timeout=15000)
            body = cp.inner_text("body")
            check("等级页 Lv1（1家探店+1家核销）", "Lv1" in cp.inner_text(".lv-hero") and "6%" in cp.inner_text(".lv-hero"), cp.inner_text(".lv-hero"))
            check("距下一级指标进度两条进度条", cp.locator(".lv-bar").count() == 2 and "距 Lv2 指标进度" in body)
            check("权益格子 6 个，Lv2/Lv3 锁定", cp.locator(".lv-rights .r").count() == 6 and cp.locator(".lv-rights .r.locked").count() == 2)
            check("等级页有规则、攻略、核销记录、达人码", all(w in body for w in ("等级规则", "升级攻略", "核销记录", "我的达人码", "测试烤肉店")), body[:300])
            cp.screenshot(path=str(SHOTS / "creator-level.png"), full_page=True)

            # 6) 公开页：店铺页谁来探过、主页探店足迹、足迹页
            ac = mobile(b); ap = ac.new_page(); watch(ap, errs)
            ap.goto(base + "/shops/p/%d" % shop, wait_until="networkidle"); ap.wait_for_selector("#secTandian", timeout=15000)
            t = ap.inner_text("#secTandian")
            check("店铺页「谁来探过」显示达人和达人券", "测试达人" in t and "1 位达人探过店" in t and "达人专属券" in t, t[:300])
            ap.locator("#secTandian").scroll_into_view_if_needed(); ap.screenshot(path=str(SHOTS / "shop-visitors.png"))
            ap.goto(base + "/community/u/%d" % ids["测试达人"], wait_until="networkidle"); ap.wait_for_selector(".td-foot-entry", timeout=15000)
            check("主页显示「探店足迹 1家好店」", "探店足迹" in ap.inner_text(".td-foot-entry") and "1家好店" in ap.inner_text(".td-foot-entry"))
            ap.screenshot(path=str(SHOTS / "user-footprint-entry.png"))
            ap.click(".td-foot-entry"); ap.wait_for_url("**/footprint", timeout=10000); ap.wait_for_selector(".td-rec", timeout=10000)
            check("足迹页列出店铺和探店笔记", "测试烤肉店" in ap.inner_text("#box") and "测试探店" in ap.inner_text("#box"))
            ap.screenshot(path=str(SHOTS / "footprint.png"), full_page=True)

            # 7) 后台
            ad = mobile(b)
            ad.request.post(base + "/api/admin/login", data=json.dumps({"password": "test-admin-pw-1234"}), headers={"X-LH": "1", "Content-Type": "application/json"})
            dp = ad.new_page(); watch(dp, errs)
            dp.goto(base + "/admin/creator", wait_until="networkidle"); dp.wait_for_selector("#lvSave", timeout=15000)
            check("后台看到核销明细和待结算佣金", "₩2,900" in dp.inner_text("#box") and "测试达人" in dp.inner_text("#box"))
            dp.screenshot(path=str(SHOTS / "admin-creator.png"), full_page=True)
            check("所有页面无脚本/CSP 报错", not errs, errs[:5])
            b.close()
    finally:
        srv.terminate()
        try: srv.wait(10)
        except Exception: srv.kill()


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--live":
        live(sys.argv[2].rstrip("/"))
    else:
        local()
    print("%d passed, %d failed" % (ok, fail))
    sys.exit(1 if fail else 0)
