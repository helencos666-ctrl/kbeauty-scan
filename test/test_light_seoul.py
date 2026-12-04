"""「点亮首尔」样板端到端测试。
使用本机无密码测试 Postgres（127.0.0.1:54329），每次重建独立测试库；不连生产库，不打印连接串或密钥。
python test/test_light_seoul.py
"""
import os
import re
import random
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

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
    dbname = "lvhan_light_seoul_proto"
    dsn = "postgresql://postgres@127.0.0.1:54329/" + dbname
    try:
        import psycopg
        admin = psycopg.connect("postgresql://postgres@127.0.0.1:54329/postgres", connect_timeout=3)
        admin.autocommit = True
        with admin.cursor() as cur:
            cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid<>pg_backend_pid()", (dbname,))
            cur.execute("DROP DATABASE IF EXISTS " + dbname)
            cur.execute("CREATE DATABASE " + dbname)
        admin.close()
    except Exception as e:
        print("SKIP: no local postgres (%s)" % str(e)[:80])
        return 0

    os.environ["DATABASE_URL"] = dsn
    os.environ["COOKIE_INSECURE"] = "1"
    os.environ["ADMIN_PASSWORD"] = "test-admin-pw-1234"
    os.environ.pop("LIGHT_SEOUL_PROTO", None)
    os.environ.pop("TP_SIGNING_KEY", None)

    import app as APP
    import community as C
    import light_seoul as LS
    import light_seoul_games as G
    import light_seoul_pool as POOL
    from fastapi.testclient import TestClient

    rnd = random.randint(100000, 999999)
    ipn = [20]

    def client(ip=None, dev=None):
        ipn[0] += 1
        c = TestClient(APP.app)
        c.headers.update({"X-LH": "1", "CF-Connecting-IP": ip or ("198.51.100.%d" % (ipn[0] % 250))})
        if dev:
            c.headers.update({"X-LH-Dev": dev})
        return c

    def register(c, tag, inv=None):
        body = {"account": "ls%s%d@example.com" % (tag, rnd), "password": "Passw0rd!xyz", "nickname": "旅人" + tag, "agree": True}
        if inv:
            body["inv"] = inv
        r = c.post("/api/community/register", json=body)
        assert r.status_code == 200, r.text
        return c.get("/api/community/me").json()["user"]["id"]

    # ---------- 开关默认关闭 ----------
    anon = client()
    check("开关关闭时页面 404", anon.get("/light-seoul").status_code == 404)
    check("开关关闭时接口 404", anon.get("/api/light-seoul/status").status_code == 404)

    os.environ["LIGHT_SEOUL_PROTO"] = "true"
    for p in ["/light-seoul", "/light-seoul/shops"]:
        r = anon.get(p)
        check("公开页面可打开且可收录 " + p, r.status_code == 200 and 'content="index,follow"' in r.text
              and r.headers.get("x-robots-tag") == "index,follow", (r.status_code, r.headers.get("x-robots-tag")))
    for p in ["/light-seoul/wallet", "/light-seoul/calendar", "/light-seoul/invite",
              "/light-seoul/login", "/light-seoul/promoter"]:
        r = anon.get(p)
        check("个人页面可打开且 noindex " + p, r.status_code == 200 and 'content="noindex,nofollow"' in r.text, r.status_code)
    check("公开页面不显示总量", not re.search(r"总量|1,?000\s*亿|1000\s*亿", anon.get("/light-seoul").text))
    st0 = anon.get("/api/light-seoul/status").json()
    check("对外口径是平台补贴、店铺无需承担", "旅韩助手补贴" in (st0.get("disclaimer") or "") and "无需承担" in (st0.get("disclaimer") or "")
          and "合作店铺出资发放" not in (st0.get("disclaimer") or ""), st0.get("disclaimer"))
    home = anon.get("/light-seoul").text
    check("首页不再写由合作店铺出资", "由哪家合作店铺出资" not in home and "记入哪家合作店铺" in home)
    for p in ["/light-seoul/quiz", "/light-seoul/stamps"]:
        check("小游戏关闭时页面 404 " + p, anon.get(p).status_code == 404)
    check("小游戏关闭时问答接口 404", anon.get("/api/light-seoul/quiz").status_code == 404)
    check("小游戏关闭时集章接口 404", anon.get("/api/light-seoul/stamps").status_code == 404)
    home = anon.get("/light-seoul").text
    markup = home.split("<script")[0]
    check("关闭时首页不含问答入口", "/light-seoul/quiz" not in markup, "found quiz link")
    check("关闭时导航不含问答或集章", "问答" not in markup and "集章" not in markup, markup[markup.find("更多"):markup.find("更多")+200] if "更多" in markup else "no")
    check("关闭时状态 games=false", anon.get("/api/light-seoul/status").json().get("games") is False)
    r = anon.get("/api/light-seoul/status")
    check("未登录状态接口", r.status_code == 200 and r.json()["user"] is None, r.text[:200])
    check("未登录点亮被拒", anon.post("/api/light-seoul/tap", json={"merchant_id": 1}).status_code == 401)
    nocsrf = TestClient(APP.app)
    check("点亮需 CSRF 头", nocsrf.post("/api/light-seoul/tap", json={}).status_code == 403)

    # ---------- 测试店铺、抵扣项目、集章路线 ----------
    adm = client()
    check("管理员登录", adm.post("/api/admin/login", json={"password": "test-admin-pw-1234"}).status_code == 200)
    r = adm.post("/api/admin/tp/merchant", json={"slug": "demo-myeongdong", "name": "明洞示例咖啡（样板）", "area": "明洞",
                                                 "pin": "246810", "active": True, "reason": "本地样板测试店铺"})
    check("建测试店 A", r.status_code == 200, r.text)
    mid = r.json()["id"]
    r = adm.post("/api/admin/tp/merchant", json={"slug": "demo-hongdae", "name": "弘大示例小吃（样板）", "area": "弘大",
                                                 "pin": "135790", "active": True, "reason": "本地样板测试店铺"})
    mid2 = r.json()["id"]
    with C.db() as conn:
        C.q(conn, "INSERT INTO ls_offers(merchant_id,title,terms,cost) VALUES (%s,'美式咖啡一杯','到店出示抵扣码',20)", (mid,))
        C.q(conn, "INSERT INTO ls_offers(merchant_id,title,terms,cost) VALUES (%s,'小吃一份','到店出示抵扣码',15)", (mid2,))
        spots = {}
        for code, name, kind in [("MD-DEMO", "明洞街", "spot"), ("ND-DEMO", "南大门市场", "spot"), ("CF-DEMO", "明洞示例咖啡（样板）", "shop"),
                                 ("GB-DEMO", "景福宫", "spot"), ("BC-DEMO", "北村韩屋村", "spot")]:
            spots[code] = C.q(conn, "INSERT INTO ls_stamp_spots(code,name,kind) VALUES (%s,%s,%s) RETURNING id",
                              (code, name, kind), one=True)["id"]
        r1 = C.q(conn, "INSERT INTO ls_stamp_routes(slug,name,reward_points) VALUES ('md','明洞路线',30) RETURNING id", one=True)["id"]
        r2 = C.q(conn, "INSERT INTO ls_stamp_routes(slug,name,reward_points) VALUES ('palace','古宫路线',40) RETURNING id", one=True)["id"]
        for i, c in enumerate(["MD-DEMO", "ND-DEMO", "CF-DEMO"]):
            C.q(conn, "INSERT INTO ls_stamp_route_spots(route_id,spot_id,pos) VALUES (%s,%s,%s)", (r1, spots[c], i))
        for i, c in enumerate(["GB-DEMO", "BC-DEMO"]):
            C.q(conn, "INSERT INTO ls_stamp_route_spots(route_id,spot_id,pos) VALUES (%s,%s,%s)", (r2, spots[c], i))

    # ---------- 用户 A 点亮 ----------
    a = client()
    uid_a = register(a, "a")
    r = a.post("/api/light-seoul/tap", json={"merchant_id": mid})
    j = r.json()
    check("A 首次点亮 +10", r.status_code == 200 and j["awarded"] == 10 and j["landmark"]["name"] == "南山塔", r.text[:300])
    r = a.post("/api/light-seoul/tap", json={"merchant_id": mid})
    check("同一天重复点亮不加分", r.status_code == 200 and r.json()["already"] and r.json()["awarded"] == 0, r.text[:200])
    s = a.get("/api/light-seoul/status").json()
    check("状态：今天已点亮、已点亮地标 1 个", s["tapped_today"] and s["lit"] == ["namsan"], s.get("lit"))
    check("钱包合计 10", s["total"] == 10, s.get("total"))
    check("日历记录今天", len(s["calendar"]["days"]) == 1, s["calendar"])
    code_a = s.get("invite_code")
    check("有邀请码", bool(code_a), s.get("invite_code"))
    pub = str(s)
    check("用户接口不暴露内部总量", "100000000000" not in pub and "internal_total" not in pub)

    # ---------- 好友 B 通过 A 的邀请码注册 ----------
    b = client()
    uid_b = register(b, "b", inv=code_a)
    with C.db() as conn:
        inv = C.q(conn, "SELECT status FROM c_ref_invites WHERE invitee_id=%s", (uid_b,), one=True)
    check("B 绑定为 A 的直接邀请", inv is not None, inv)
    r = b.post("/api/light-seoul/tap", json={"merchant_id": mid})
    j = r.json()
    ir = j.get("invite_reward") or {}
    check("B 首次点亮：B +10，另有受邀奖励 +20", j["awarded"] == 10 and ir.get("invitee_points") == 20, r.text[:300])
    check("邀请人 A 得邀请奖励 +50", ir.get("inviter_points") == 50, ir)
    sa = a.get("/api/light-seoul/status").json()
    check("A 余额 60", sa["total"] == 60, sa.get("total"))
    check("A 的活跃好友 1 位（B 今天点亮过）", sa["counted_friends"] == 1, sa.get("counted_friends"))

    # A 第二天点亮：模拟把 A 今天的记录改到昨天
    with C.db() as conn:
        C.q(conn, "UPDATE ls_taps SET day=day-1 WHERE user_id=%s", (uid_a,))
        C.q(conn, "UPDATE tp_shop_ledger SET idempotency_key=NULL WHERE user_id=%s AND kind='ls_tap'", (uid_a,))
    r = a.post("/api/light-seoul/tap", json={"merchant_id": mid})
    j = r.json()
    check("A 次日点亮：基础 10 + 好友加速 2 = 12，下一个地标明洞", j["awarded"] == 12 and j["landmark"]["name"] == "明洞", r.text[:300])

    # ---------- 同设备好友不计入 ----------
    dev = "a" * 32
    c1 = client(dev=dev)
    register(c1, "c")
    ccode = c1.get("/api/light-seoul/status").json()["invite_code"]
    c2 = client(dev=dev)
    register(c2, "d", inv=ccode)
    c2.post("/api/light-seoul/tap", json={"merchant_id": mid})
    sc = c1.get("/api/light-seoul/status").json()
    check("同一设备的被邀请好友不计入加速", sc["counted_friends"] == 0, sc.get("friends"))

    # ---------- 问答 / 集章（需打开 LIGHT_SEOUL_GAMES）----------
    os.environ["LIGHT_SEOUL_GAMES"] = "true"
    check("打开小游戏后问答页可打开", a.get("/light-seoul/quiz").status_code == 200)
    check("打开小游戏后状态 games=true", a.get("/api/light-seoul/status").json().get("games") is True)
    qz = a.get("/api/light-seoul/quiz").json()
    check("每日 3 题", len(qz["questions"]) == 3, qz)
    ids = G._daily_questions(LS.kst_today())
    ans = [G.QUIZ[i]["a"] for i in ids]
    ans[2] = (ans[2] + 1) % 4
    r = a.post("/api/light-seoul/quiz/submit", json={"answers": ans, "merchant_id": mid})
    check("问答答对 2 题 +10", r.status_code == 200 and r.json()["correct"] == 2 and r.json()["points"] == 10, r.text[:300])
    r = a.post("/api/light-seoul/quiz/submit", json={"answers": ans, "merchant_id": mid})
    check("问答每天只能提交一次", r.status_code == 400, r.text[:200])

    # ---------- 集章 ----------
    r = a.post("/api/light-seoul/stamps/claim", json={"route_id": r1, "merchant_id": mid})
    check("未集齐不能领路线奖励", r.status_code == 400, r.text[:200])
    for c in ["MD-DEMO", "ND-DEMO", "CF-DEMO"]:
        r = a.post("/api/light-seoul/stamps/collect", json={"code": c})
        check("盖章 " + c, r.status_code == 200 and not r.json()["already"], r.text[:200])
    r = a.post("/api/light-seoul/stamps/collect", json={"code": "MD-DEMO"})
    check("同一地点重复盖章不重复计", r.status_code == 200 and r.json()["already"])
    r = a.post("/api/light-seoul/stamps/collect", json={"code": "WRONG"})
    check("错误印章码被拒", r.status_code == 404)
    r = a.post("/api/light-seoul/stamps/claim", json={"route_id": r1, "merchant_id": mid})
    check("集齐明洞路线 +30", r.status_code == 200 and r.json()["points"] == 30, r.text[:200])
    r = a.post("/api/light-seoul/stamps/claim", json={"route_id": r1, "merchant_id": mid})
    check("路线奖励只能领一次", r.status_code == 400)

    # ---------- 按店抵扣 ----------
    sa = a.get("/api/light-seoul/status").json()
    bal_a = {x["merchant_id"]: x["balance"] for x in sa["shops"]}
    check("A 的亮点都在店 A", bal_a.get(mid) == sa["total"] and mid2 not in bal_a, bal_a)
    shop = a.get("/api/light-seoul/shop/demo-hongdae").json()
    r = a.post("/api/light-seoul/redeem", json={"offer_id": shop["offers"][0]["id"]})
    check("不能用店 A 的亮点在弘大店抵扣", r.status_code == 400 and "别家店" in r.text, r.text[:200])
    shop = a.get("/api/light-seoul/shop/demo-myeongdong").json()
    before = shop["balance"]
    r = a.post("/api/light-seoul/redeem", json={"offer_id": shop["offers"][0]["id"], "idempotency_key": "t-redeem-1"})
    check("本店抵扣生成抵扣码", r.status_code == 200 and len(r.json()["code"]) == 8 and r.json()["balance"] == before - 20, r.text[:300])
    code = r.json()["code"]
    r = a.post("/api/light-seoul/redeem", json={"offer_id": shop["offers"][0]["id"], "idempotency_key": "t-redeem-1"})
    check("重复请求返回同一抵扣码", r.status_code == 200 and r.json()["code"] == code, r.text[:200])

    mc = client()
    check("未登录店员核销被拒", mc.post("/api/light-seoul/merchant/confirm", json={"code": code}).status_code == 401)
    r = mc.post("/api/tp/merchant/login", json={"m": "demo-hongdae", "pin": "135790", "staff": "小李"})
    r = mc.post("/api/light-seoul/merchant/confirm", json={"code": code})
    check("别家店店员不能核销", r.status_code == 404, r.text[:200])
    mc = client()
    r = mc.post("/api/tp/merchant/login", json={"m": "demo-myeongdong", "pin": "246810", "staff": "小王"})
    check("本店店员登录", r.status_code == 200, r.text[:200])
    r = mc.post("/api/light-seoul/merchant/confirm", json={"code": code})
    check("本店店员核销成功", r.status_code == 200, r.text[:200])
    r = mc.post("/api/light-seoul/merchant/confirm", json={"code": code})
    check("同一抵扣码二次核销被拒", r.status_code == 400)

    # 过期退回
    r = a.post("/api/light-seoul/redeem", json={"offer_id": shop["offers"][0]["id"], "idempotency_key": "t-redeem-2"})
    code2 = r.json()["code"]
    bal_before = a.get("/api/light-seoul/shop/demo-myeongdong").json()["balance"]
    with C.db() as conn:
        C.q(conn, "UPDATE ls_redemptions SET expires_at=now() - interval '1 day' WHERE code=%s", (code2,))
    after = a.get("/api/light-seoul/shop/demo-myeongdong").json()
    st = [c["status"] for c in after["codes"] if c["code"] == code2]
    check("抵扣码过期自动退回亮点", after["balance"] == bal_before + 20 and st == ["expired"], (bal_before, after["balance"], st))

    # ---------- 发放池（内部） ----------
    check("非管理员看不到发放池", a.get("/api/light-seoul/admin/pool").status_code in (401, 403))
    pool = adm.get("/api/light-seoul/admin/pool").json()
    check("内部总量 1000 亿、第 1 年上限 10 亿", pool["internal_total_supply"] == 100_000_000_000 and pool["year1_cap"] == 1_000_000_000, pool)
    check("对外说法", pool["public_wording"] == "首期 10 亿亮点，全部开放给大家领")
    with C.db() as conn:
        rel = POOL.released(conn)
        tap_sum = C.q(conn, "SELECT COALESCE(SUM(points),0) AS s FROM ls_taps", one=True)["s"]
        inv_sum = C.q(conn, "SELECT COALESCE(SUM(inviter_points+invitee_points),0) AS s FROM ls_invite_rewards", one=True)["s"]
    check("发放池记录 = 点亮 + 邀请奖励", rel == int(tap_sum) + int(inv_sum), (rel, tap_sum, inv_sum))
    check("减半等级：0.25% 前为 0", POOL.halving_level(0) == 0)
    check("减半等级：达 0.25% 为 1", POOL.halving_level(250_000_000) == 1)
    check("减半等级：达 0.75% 为 3", POOL.halving_level(750_000_000) == 3)
    check("减半后基础 10→5→2→1", [POOL.scaled(10, i) for i in range(4)] == [10, 5, 2, 1])
    # 模拟达到第一个里程碑
    with C.db() as conn:
        C.q(conn, "INSERT INTO ls_pool_releases(kind,amount) VALUES ('test',%s)", (250_000_000,))
        C.q(conn, "UPDATE ls_taps SET day=day-1 WHERE user_id=%s", (uid_b,))
    r = b.post("/api/light-seoul/tap", json={"merchant_id": mid})
    check("达到里程碑后点亮减半为 5", r.status_code == 200 and r.json()["awarded"] == 5, r.text[:300])
    # 模拟达到第 1 年上限
    with C.db() as conn:
        C.q(conn, "INSERT INTO ls_pool_releases(kind,amount) VALUES ('test',%s)", (750_000_000,))
        C.q(conn, "UPDATE ls_taps SET day=day-1 WHERE user_id=%s", (uid_b,))
    r = b.post("/api/light-seoul/tap", json={"merchant_id": mid})
    check("达到首期上限后点亮不再发放", r.status_code == 200 and r.json()["awarded"] == 0, r.text[:300])

    # ---------- 明细 ----------
    h = a.get("/api/light-seoul/history").json()
    kinds = {x["kind"] for x in h["history"]}
    check("明细包含点亮、邀请、问答、集章、抵扣", {"ls_tap", "ls_invite_inviter", "ls_quiz", "ls_route", "ls_redeem"} <= kinds, kinds)


    # 前面用 kind=test 的发放记录把首期池打满，这里清掉，避免后面点亮为 0
    with C.db() as conn:
        C.q(conn, "DELETE FROM ls_pool_releases WHERE kind='test'")

    # ---------- 从站内资料开通合作店（平台补贴，店铺无需出资）----------
    r = anon.post("/api/admin/light-seoul/partner", json={})
    check("未登录开通接口先要求管理员", r.status_code == 401, r.status_code)
    r = anon.post("/api/admin/light-seoul/offer", json={})
    check("未登录配置抵扣项目先要求管理员", r.status_code == 401, r.status_code)
    r = anon.post("/api/admin/light-seoul/partner", json={"catalog": "food", "item_id": "hamcho-myeongdong",
                                                          "active": True, "reason": "测试开通咸草酱蟹"})
    check("开通合作店需管理员", r.status_code == 401, r.status_code)
    r = adm.post("/api/admin/light-seoul/partner", json={"catalog": "food", "item_id": "hamcho-myeongdong",
                                                         "active": True, "pin": "864209",
                                                         "reason": "测试开通咸草酱蟹为首家合作店"})
    check("用美食页资料开通咸草酱蟹", r.status_code == 200 and r.json().get("slug") == "hamcho-myeongdong"
          and r.json().get("funded_by") == "platform" and r.json().get("amount_redeem") is False
          and r.json().get("promo_fee_bp") == 0, r.text[:300])
    ham_id = r.json()["id"]
    ham = anon.get("/api/light-seoul/shop/hamcho-myeongdong")
    hj = ham.json()
    check("咸草酱蟹小页面复用店名地址照片", ham.status_code == 200 and "咸草酱蟹" in hj["shop"]["name"]
          and hj["shop"].get("address") and hj["shop"].get("photos")
          and hj["shop"].get("href") == "/food#hamcho-myeongdong", str(hj.get("shop"))[:300])
    check("默认平台补贴抵扣项目为一次点亮的亮点数", hj["offers"] and hj["offers"][0]["cost"] == LS.BASE_POINTS
          and hj["offers"][0].get("funded_by") == "platform" and "无需出资" in (hj["offers"][0].get("terms") or ""), hj)
    shops = anon.get("/api/light-seoul/shops").json()["shops"]
    check("合作店列表出现咸草酱蟹和封面", any(s["slug"] == "hamcho-myeongdong" and s.get("cover") for s in shops), shops)
    ov = adm.get("/api/admin/tp/overview").json()
    ham_row = next(m for m in ov["merchants"] if m["slug"] == "hamcho-myeongdong")
    check("未向店铺收取推广费或开通按金额结算", not ham_row.get("amount_redeem") and int(ham_row.get("promo_fee_bp") or 0) == 0, ham_row)
    r = adm.post("/api/admin/light-seoul/offer", json={"merchant_id": ham_id, "title": "本店抵扣",
                                                       "terms": "到店出示抵扣码给店员核销。本档由旅韩助手补贴，店铺无需出资。",
                                                       "cost": LS.BASE_POINTS, "reason": "确认默认档"})
    check("管理员可更新平台补贴抵扣项目", r.status_code == 200 and r.json().get("funded_by") == "platform", r.text[:200])

    # 新号点亮一次后即可换抵扣码（成本 = 基础点亮 10）
    huser = client()
    register(huser, "ham")
    r = huser.post("/api/light-seoul/tap", json={"merchant_id": ham_id})
    check("在咸草酱蟹点亮记入该店", r.status_code == 200 and r.json()["awarded"] == 10, r.text[:200])
    oid = huser.get("/api/light-seoul/shop/hamcho-myeongdong").json()["offers"][0]["id"]
    r = huser.post("/api/light-seoul/redeem", json={"offer_id": oid, "idempotency_key": "ham-r1"})
    check("点亮后可生成 8 位抵扣码", r.status_code == 200 and re.fullmatch(r"[23456789ABCDEFGHJKMNPQRSTUVWXYZ]{8}", r.json().get("code") or ""), r.text[:200])
    ham_code = r.json()["code"]
    staff = client()
    r = staff.post("/api/tp/merchant/login", json={"m": "hamcho-myeongdong", "pin": "864209", "staff": "小蟹"})
    check("咸草酱蟹店员可登录", r.status_code == 200, r.text[:200])
    r = staff.post("/api/light-seoul/merchant/confirm", json={"code": ham_code})
    check("店员核销成功且提示店铺无需出资", r.status_code == 200 and "无需出资" in r.json().get("message", ""), r.text[:200])


    print("\nRESULT: %d passed, %d failed" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
