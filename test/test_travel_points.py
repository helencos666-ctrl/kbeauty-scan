"""旅行币积分（第 1 阶段）端到端接口测试：python test/test_travel_points.py
使用本机无密码测试 Postgres（127.0.0.1:54329），每次重建独立测试库；不连生产库，不打印连接串或密钥。
覆盖：签到、每日上限、到店扫码（动态码）、兑换、商家核销、邀请、点评、冻结、人工调整、对账，以及各种刷分/越权尝试。"""
import os, sys, random, secrets, datetime
from pathlib import Path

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
    dbname = "lvhan_tp_v1"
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

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import community as C
    import travel_points as TP

    saved = {k: os.environ.get(k) for k in ("DATABASE_URL", "COOKIE_INSECURE", "ADMIN_PASSWORD", "TP_SIGNING_KEY", "UNIFIED_POINTS_ENABLED")}
    os.environ["DATABASE_URL"] = dsn
    os.environ["COOKIE_INSECURE"] = "1"
    os.environ["ADMIN_PASSWORD"] = "test-admin-pw-1234"
    os.environ["UNIFIED_POINTS_ENABLED"] = "true"
    os.environ.pop("TP_SIGNING_KEY", None)
    C._schema_ready = False
    C._psycopg = None
    TP._key_cache = None
    app = FastAPI()
    app.include_router(C.router)
    rnd = random.randint(100000, 999999)
    ipn = [10]

    def client(dev=None, ip=None):
        ipn[0] += 1
        c = TestClient(app)
        h = {"X-LH": "1", "CF-Connecting-IP": ip or ("203.0.113.%d" % ipn[0])}
        if dev:
            h["X-LH-Dev"] = dev
        c.headers.update(h)
        return c

    def register(c, tag, backdate=True):
        r = c.post("/api/community/register", json={"account": "tp%s%d@example.com" % (tag, rnd), "password": "Passw0rd!xyz",
                                                       "nickname": "积分" + tag, "agree": True})
        assert r.status_code == 200, r.text
        uid = c.get("/api/community/me").json()["user"]["id"]
        if backdate:   # 老用户（>7 天），奖励不减半
            with C.db() as conn:
                C.q(conn, "UPDATE c_users SET created_at=now() - interval '30 days' WHERE id=%s", (uid,))
        return uid

    def dev():
        return secrets.token_hex(16)

    def token(slug, window_offset=0):
        import time
        with C.db() as conn:
            m = C.q(conn, "SELECT * FROM tp_merchants WHERE slug=%s", (slug,), one=True)
            return TP.qr_token(conn, m, int(time.time() // TP.QR_STEP) + window_offset)

    try:
        # ---------- 未登录 / CSRF ----------
        anon = TestClient(app)
        check("tp/me 需登录", anon.get("/api/tp/me").status_code == 401)
        check("scan 需 CSRF 头", anon.post("/api/tp/scan", json={"m": "x", "t": "1"}).status_code == 403)
        check("redeem 需 CSRF 头", anon.post("/api/tp/redeem", json={}).status_code == 403)
        check("merchant/redeem 需 CSRF", anon.post("/api/tp/merchant/redeem", json={"code": "AAAA"}).status_code == 403)

        # ---------- 管理员建店和优惠 ----------
        adm = client()
        check("管理员登录", adm.post("/api/admin/login", json={"password": "test-admin-pw-1234"}).status_code == 200)
        r = adm.post("/api/admin/tp/merchant", json={"slug": "beansbins-myeongdong", "name": "BEANSBINS 明洞店", "area": "明洞",
                                                     "link": "/food#beansbins-myeongdong", "pin": "246810", "active": True})
        check("建店缺理由被拒", r.status_code == 400 and "理由" in r.text, r.text)
        r = adm.post("/api/admin/tp/merchant", json={"slug": "beansbins-myeongdong", "name": "BEANSBINS 明洞店", "area": "明洞",
                                                     "link": "/food#beansbins-myeongdong", "pin": "246810", "active": True,
                                                     "reason": "本地测试：商家同意前仅测试库"})
        check("建店成功", r.status_code == 200, r.text)
        mid = r.json()["id"]
        r = adm.post("/api/admin/tp/merchant", json={"slug": "test-shop-2", "name": "测试店 2", "pin": "135790", "active": True,
                                                     "reason": "本地测试第二家店"})
        mid2 = r.json()["id"]
        r = adm.post("/api/admin/tp/merchant", json={"slug": "bad", "name": "x", "link": "https://evil.com", "reason": "测试外链"})
        check("商家链接只允许站内", r.status_code == 400, r.text)
        r = adm.post("/api/admin/tp/offer", json={"merchant_id": mid, "title": "VIP 美式 1+1", "terms": "到店出示兑换码，店员核销；不与其他优惠同享",
                                                  "cost": 100, "stock": 2, "per_user_limit": 1, "valid_days": 14, "active": True,
                                                  "reason": "本地测试优惠"})
        check("建优惠成功", r.status_code == 200, r.text)
        oid = r.json()["id"]
        r = adm.post("/api/admin/tp/offer", json={"merchant_id": mid2, "title": "测试小样", "cost": 40, "active": True, "reason": "本地测试优惠2"})
        oid2 = r.json()["id"]
        ov = adm.get("/api/admin/tp/overview").json()
        check("后台不返回 PIN 哈希", all("pin_hash" not in m for m in ov["merchants"]) and all(m["has_pin"] for m in ov["merchants"][:2]), ov["merchants"])
        check("规则已配置", {x["kind"] for x in ov["rules"]} == {"scan", "review", "invite"}, ov["rules"])
        uA = client(dev=dev())
        uidA = register(uA, "a")
        check("普通用户不能进后台", uA.get("/api/admin/tp/overview").status_code == 401)
        check("普通用户不能调整积分", uA.post("/api/admin/tp/adjust", json={"user_id": uidA, "amount": 999, "reason": "我自己加", "idempotency_key": "selfadd0001"}).status_code == 401)

        # ---------- 签到 ----------
        p = uA.get("/api/tp/me").json()
        check("初始余额 0、名称旅韩积分", p["balance"] == 0 and p["name"] == "旅韩积分" and "不可" in p["disclaimer"] and "提现" in p["disclaimer"], p)
        check("可兑换列表有 BEANSBINS", any(o["merchant"] == "BEANSBINS 明洞店" and o["cost"] == 100 for o in p["offers"]), p["offers"])
        r = uA.post("/api/points/checkin", json={})
        check("签到 +10", r.status_code == 200 and r.json()["awarded"] == 10, r.text)
        check("同日重复签到不加", uA.post("/api/points/checkin", json={}).json()["awarded"] == 0)

        # 同设备第二个账号签到被拦截
        dshared = uA.headers["X-LH-Dev"]
        uB = client(dev=dshared)
        uidB = register(uB, "b")
        r = uB.post("/api/points/checkin", json={})
        check("同设备第二账号签到被拦", r.status_code == 200 and r.json()["awarded"] == 0 and "一台设备" in (r.json().get("reason") or ""), r.text)

        # ---------- 到店扫码 ----------
        r = uA.post("/api/tp/scan", json={"m": "beansbins-myeongdong", "t": "000000"})
        check("错误动态码被拒", r.status_code == 400, r.text)
        r = uA.post("/api/tp/scan", json={"m": "beansbins-myeongdong", "t": token("beansbins-myeongdong", -3)})
        check("过期动态码（90 秒前）被拒", r.status_code == 400, r.text)
        r = uA.post("/api/tp/scan", json={"m": "beansbins-myeongdong", "t": token("beansbins-myeongdong")})
        check("到店扫码 +50", r.status_code == 200 and r.json()["awarded"] == 50 and r.json()["balance"] == 60, r.text)
        r = uA.post("/api/tp/scan", json={"m": "beansbins-myeongdong", "t": token("beansbins-myeongdong")})
        check("同店同日第二次不加", r.status_code == 200 and r.json()["awarded"] == 0 and "已经" in r.json()["reason"], r.text)
        r = uA.post("/api/tp/scan", json={"m": "test-shop-2", "t": token("test-shop-2", -1)})
        check("上一窗口动态码（≤60 秒）仍可用", r.status_code == 200 and r.json()["awarded"] == 50, r.text)
        r = uB.post("/api/tp/scan", json={"m": "beansbins-myeongdong", "t": token("beansbins-myeongdong")})
        check("同设备换账号同店扫码被拦", r.status_code == 200 and r.json()["awarded"] == 0 and "一台设备" in r.json()["reason"], r.text)
        nodev = client()
        register(nodev, "nodev")
        r = nodev.post("/api/tp/scan", json={"m": "beansbins-myeongdong", "t": token("beansbins-myeongdong")})
        check("无设备标识不能扫码", r.status_code == 400, r.text)
        r = uA.post("/api/tp/scan", json={"m": "../etc", "t": "123456"})
        check("非法店铺码被拒", r.status_code == 400, r.text)

        # 新用户减半
        uN = client(dev=dev())
        register(uN, "new", backdate=False)
        r = uN.post("/api/tp/scan", json={"m": "beansbins-myeongdong", "t": token("beansbins-myeongdong")})
        check("新账号 7 天内到店奖励减半 =25", r.status_code == 200 and r.json()["awarded"] == 25, r.text)

        # ---------- 每日总上限 200 ----------
        uC = client(dev=dev())
        uidC = register(uC, "c")
        for i in range(3):
            adm.post("/api/admin/tp/merchant", json={"slug": "cap-shop-%d" % i, "name": "上限测试店%d" % i, "active": True, "reason": "上限测试"})
        uC.post("/api/points/checkin", json={})
        got = []
        for slug in ("beansbins-myeongdong", "test-shop-2", "cap-shop-0", "cap-shop-1"):
            got.append(uC.post("/api/tp/scan", json={"m": slug, "t": token(slug)}).json().get("awarded"))
        check("每天到店最多 3 家（第 4 家不加）", got == [50, 50, 50, 0], got)
        with C.db() as conn:   # 管理员调整不计入上限；模拟其他途径已得 180
            TP.post_entry(conn, uidC, "featured", 30, counter="sys:issue:featured", item_key="t:feat", note="测试加精")
        pc = uC.get("/api/tp/me").json()
        check("今日已得统计", pc["earned_today"] == 190, pc["earned_today"])
        r = uC.post("/api/points/event", json={"kind": "subway", "target_id": "a-b", "idempotency_key": "cap-sub-1"})
        r2 = uC.post("/api/points/event", json={"kind": "subway", "target_id": "a-c", "idempotency_key": "cap-sub-2"})
        r3 = uC.post("/api/points/event", json={"kind": "card", "target_id": "c1", "idempotency_key": "cap-card-1"})
        r4 = uC.post("/api/points/event", json={"kind": "card", "target_id": "c2", "idempotency_key": "cap-card-2"})
        r5 = uC.post("/api/points/event", json={"kind": "card", "target_id": "c3", "idempotency_key": "cap-card-3"})
        r6 = uC.post("/api/points/event", json={"kind": "subway", "target_id": "a-d", "idempotency_key": "cap-sub-3"})
        aw = [x.json()["awarded"] for x in (r, r2, r3, r4, r5, r6)]
        check("触顶 200 后不再发放", aw == [2, 2, 2, 2, 2, 0] and uC.get("/api/tp/me").json()["earned_today"] == 200, aw)
        check("触顶提示", "上限" in (r6.json().get("reason") or ""), r6.text)

        # ---------- 兑换 ----------
        uD = client(dev=dev())
        uidD = register(uD, "d")
        r = uD.post("/api/tp/redeem", json={"offer_id": oid, "idempotency_key": "red-d-0001"})
        check("积分不够不能兑换", r.status_code == 400 and "积分不够" in r.text, r.text)
        r = uA.post("/api/tp/redeem", json={"offer_id": oid})
        check("缺少防重复编号被拒", r.status_code == 400, r.text)
        balA = uA.get("/api/tp/me").json()["balance"]
        r = uA.post("/api/tp/redeem", json={"offer_id": oid, "idempotency_key": "red-a-0001"})
        check("兑换成功扣 100", r.status_code == 200 and r.json()["balance"] == balA - 100 and len(r.json()["code"]) == 8, r.text)
        codeA, ridA = r.json()["code"], r.json()["redemption_id"]
        r = uA.post("/api/tp/redeem", json={"offer_id": oid, "idempotency_key": "red-a-0001"})
        check("重复提交不重复扣", r.status_code == 200 and r.json().get("already") and r.json()["balance"] == balA - 100, r.text)
        r = uA.post("/api/tp/redeem", json={"offer_id": oid, "idempotency_key": "red-a-0002"})
        check("每人限兑 1 次", r.status_code == 400 and "限兑" in r.text, r.text)
        r = uA.get("/api/tp/redemptions/%d/qr.svg" % ridA)
        check("兑换码二维码 SVG", r.status_code == 200 and r.headers["content-type"].startswith("image/svg") and "viewBox" in r.text, r.status_code)
        check("别人看不到我的二维码", uB.get("/api/tp/redemptions/%d/qr.svg" % ridA).status_code == 404)
        r = uB.post("/api/tp/redemptions/%d/cancel" % ridA)
        check("别人不能取消我的券", r.status_code == 404, r.text)
        check("积分不能转让（无转让接口）", uA.post("/api/tp/transfer", json={"to": uidB, "amount": 10}).status_code in (404, 405))
        check("积分不能购买（无充值接口）", uA.post("/api/tp/buy", json={"amount": 10}).status_code in (404, 405))
        check("积分不能提现（无提现接口）", uA.post("/api/tp/cashout", json={"amount": 10}).status_code in (404, 405))
        r = uA.post("/api/tp/redeem", json={"offer_id": oid, "idempotency_key": "x" * 8, "cost": 1})
        check("客户端改价无效（服务端定价）", r.status_code == 400, r.text)

        # 库存
        with C.db() as conn:
            TP.post_entry(conn, uidD, "admin_adjust", 300, counter="sys:adjust", idem="adj:test-d", note="测试")
        r = uD.post("/api/tp/redeem", json={"offer_id": oid, "idempotency_key": "red-d-0002"})
        check("第二人兑换（库存 2→0）", r.status_code == 200, r.text)
        codeD, ridD = r.json()["code"], r.json()["redemption_id"]
        uE = client(dev=dev())
        uidE = register(uE, "e")
        with C.db() as conn:
            TP.post_entry(conn, uidE, "admin_adjust", 300, counter="sys:adjust", idem="adj:test-e", note="测试")
        r = uE.post("/api/tp/redeem", json={"offer_id": oid, "idempotency_key": "red-e-0001"})
        check("库存兑完", r.status_code == 400 and "兑完" in r.text, r.text)
        # 取消 → 退回 + 库存恢复
        bD = uD.get("/api/tp/me").json()["balance"]
        r = uD.post("/api/tp/redemptions/%d/cancel" % ridD)
        check("取消兑换退回积分", r.status_code == 200 and r.json()["balance"] == bD + 100, r.text)
        check("取消后不能再取消", uD.post("/api/tp/redemptions/%d/cancel" % ridD).status_code == 400)
        r = uE.post("/api/tp/redeem", json={"offer_id": oid, "idempotency_key": "red-e-0002"})
        check("库存恢复后可兑", r.status_code == 200, r.text)
        codeE, ridE = r.json()["code"], r.json()["redemption_id"]

        # ---------- 商家核销 ----------
        mc = client()
        check("未登录核销被拒", mc.post("/api/tp/merchant/redeem", json={"code": codeA}).status_code == 401)
        r = mc.post("/api/tp/merchant/login", json={"m": "beansbins-myeongdong", "pin": "000000"})
        check("错误 PIN 被拒", r.status_code == 400, r.text)
        r = mc.post("/api/tp/merchant/login", json={"m": "beansbins-myeongdong", "pin": "246810"})
        check("商家 PIN 登录", r.status_code == 200, r.text)
        q = mc.get("/api/tp/merchant/qr").json()
        check("员工页动态码", len(q["token"]) == 6 and q["qr"].startswith("data:image/svg+xml;base64,") and "/tp/scan?m=beansbins-myeongdong" in q["url"], q.get("url"))
        r = mc.post("/api/tp/merchant/redeem", json={"code": codeA})
        check("核销成功", r.status_code == 200 and "核销成功" in r.json()["message"], r.text)
        r = mc.post("/api/tp/merchant/redeem", json={"code": codeA})
        check("同码二次核销被拒", r.status_code == 400 and "核销过" in r.text, r.text)
        check("用户端显示已核销", any(x["id"] == ridA and x["status"] == "redeemed" for x in uA.get("/api/tp/me").json()["redemptions"]))
        check("已核销不能取消退分", uA.post("/api/tp/redemptions/%d/cancel" % ridA).status_code == 400)
        mc2 = client()
        mc2.post("/api/tp/merchant/login", json={"m": "test-shop-2", "pin": "135790"})
        r = mc2.post("/api/tp/merchant/redeem", json={"code": codeE})
        check("别家店不能核销本店券", r.status_code == 404, r.text)
        r = mc.post("/api/tp/merchant/redeem", json={"code": "' OR 1=1"})
        check("注入式兑换码被拒", r.status_code == 400, r.text)
        forged = client()
        forged.cookies.set(TP.MCOOKIE, "%d.1.9999999999.%s" % (mid, "0" * 32))
        check("伪造商家会话被拒", forged.post("/api/tp/merchant/redeem", json={"code": codeE}).status_code == 401)
        # PIN 暴力尝试锁定
        bf = client()
        codes = [bf.post("/api/tp/merchant/login", json={"m": "test-shop-2", "pin": "11111%d" % i}).status_code for i in range(6)]
        check("PIN 连错 5 次锁定", codes[-1] == 429, codes)
        # 过期：把券改成已过期，核销失败且积分退回
        bE = uE.get("/api/tp/me").json()["balance"]
        with C.db() as conn:
            C.q(conn, "UPDATE tp_redemptions SET expires_at=now() - interval '1 minute' WHERE id=%s", (ridE,))
        r = mc.post("/api/tp/merchant/redeem", json={"code": codeE})
        check("过期券不能核销", r.status_code == 400 and "过期" in r.text, r.text)
        pe = uE.get("/api/tp/me").json()
        check("过期自动退回积分", pe["balance"] == bE + 100 and any(x["id"] == ridE and x["status"] == "expired" for x in pe["redemptions"]), pe["balance"])
        # 换码后旧会话失效
        adm.post("/api/admin/tp/merchant/%d/rotate" % mid, json={"reason": "测试换码"})
        check("换码后员工需重新登录", mc.get("/api/tp/merchant/qr").status_code == 401)

        # ---------- 邀请 ----------
        uI = client(dev=dev())
        uidI = register(uI, "inviter")
        code = uI.get("/api/ref/me").json().get("code") or uI.get("/api/ref/me").json().get("invite_code")
        uJ = client(dev=dev())
        uidJ = register(uJ, "invitee")
        with C.db() as conn:
            C.q(conn, "INSERT INTO c_ref_invites(inviter_id,invitee_id,status) VALUES (%s,%s,'valid')", (uidI, uidJ))
        bI = uI.get("/api/tp/me").json()["balance"]
        r = uJ.post("/api/tp/scan", json={"m": "test-shop-2", "t": token("test-shop-2")})
        check("被邀请人到店扫码", r.status_code == 200 and r.json()["awarded"] == 50, r.text)
        check("邀请人得 100", uI.get("/api/tp/me").json()["balance"] == bI + 100)
        uJ.post("/api/tp/scan", json={"m": "cap-shop-2", "t": token("cap-shop-2")})
        check("邀请奖励只发一次", uI.get("/api/tp/me").json()["balance"] == bI + 100)
        uK = client(dev=dev())
        uidK = register(uK, "pendinginv")
        with C.db() as conn:
            C.q(conn, "INSERT INTO c_ref_invites(inviter_id,invitee_id,status,reason) VALUES (%s,%s,'rejected','同设备')", (uidI, uidK))
        uK.post("/api/tp/scan", json={"m": "test-shop-2", "t": token("test-shop-2")})
        check("无效邀请（同设备等）不发奖励", uI.get("/api/tp/me").json()["balance"] == bI + 100)

        # ---------- 点评 ----------
        r = uD.post("/api/tp/reviews", json={"m": "beansbins-myeongdong", "body": "咖啡很好喝，店员也很热情，推荐"})
        check("没到过店不能点评", r.status_code == 403, r.text)
        r = uA.post("/api/tp/reviews", json={"m": "beansbins-myeongdong", "body": "加微信 abc123456 领优惠，很好喝"})
        check("点评含联系方式被拒", r.status_code == 400, r.text)
        r = uA.post("/api/tp/reviews", json={"m": "beansbins-myeongdong", "body": "美式很香，1+1 很划算，座位也够"})
        check("到过店可提交点评（待审）", r.status_code == 200, r.text)
        rvid = r.json()["id"]
        check("30 天内同店只能一条", uA.post("/api/tp/reviews", json={"m": "beansbins-myeongdong", "body": "再写一条看看能不能加分"}).status_code == 400)
        bA = uA.get("/api/tp/me").json()["balance"]
        r = adm.post("/api/admin/tp/reviews/%d" % rvid, json={"action": "approve"})
        check("审核通过 +20", r.status_code == 200 and r.json()["awarded"] == 20 and uA.get("/api/tp/me").json()["balance"] == bA + 20, r.text)
        check("重复审核被拒", adm.post("/api/admin/tp/reviews/%d" % rvid, json={"action": "approve"}).status_code == 400)

        # ---------- 冻结 / 调整 ----------
        r = adm.post("/api/admin/tp/freeze", json={"user_id": uidD, "frozen": True})
        check("冻结缺理由被拒", r.status_code == 400)
        r = adm.post("/api/admin/tp/freeze", json={"user_id": uidD, "frozen": True, "reason": "测试冻结：可疑批量"})
        check("冻结成功", r.status_code == 200)
        check("冻结后不能兑换", uD.post("/api/tp/redeem", json={"offer_id": oid2, "idempotency_key": "red-d-0003"}).status_code == 403)
        r = uD.post("/api/points/checkin", json={})
        check("冻结后签到不发放", r.status_code == 200 and r.json()["awarded"] == 0 and "复核" in r.json()["reason"], r.text)
        check("冻结后扫码被拒", uD.post("/api/tp/scan", json={"m": "test-shop-2", "t": token("test-shop-2")}).status_code == 403)
        check("用户端显示冻结", uD.get("/api/tp/me").json()["frozen"] is True)
        adm.post("/api/admin/tp/freeze", json={"user_id": uidD, "frozen": False, "reason": "测试解冻：复核通过"})
        check("解冻后可兑换", uD.post("/api/tp/redeem", json={"offer_id": oid2, "idempotency_key": "red-d-0004"}).status_code == 200)
        r = adm.post("/api/admin/tp/adjust", json={"user_id": uidB, "amount": 30, "idempotency_key": "adj-b-0001"})
        check("调整缺理由被拒", r.status_code == 400)
        r = adm.post("/api/admin/tp/adjust", json={"user_id": uidB, "amount": 5000, "reason": "测试超额", "idempotency_key": "adj-b-0002"})
        check("调整超过上限被拒", r.status_code == 400)
        r = adm.post("/api/admin/tp/adjust", json={"user_id": uidB, "amount": -10, "reason": "测试扣成负数", "idempotency_key": "adj-b-0003"})
        check("扣成负数被拒", r.status_code == 400, r.text)
        r = adm.post("/api/admin/tp/adjust", json={"user_id": uidB, "amount": 30, "reason": "补发：签到故障补偿", "idempotency_key": "adj-b-0004"})
        check("人工调整 +30", r.status_code == 200 and r.json()["balance"] == 30, r.text)
        r = adm.post("/api/admin/tp/adjust", json={"user_id": uidB, "amount": 30, "reason": "补发：签到故障补偿", "idempotency_key": "adj-b-0004"})
        check("调整幂等", r.status_code == 200 and r.json().get("already"), r.text)
        ov = adm.get("/api/admin/tp/overview").json()
        acts = [x["action"] for x in ov["log"]]
        check("后台日志记录冻结/调整/审核", {"freeze", "unfreeze", "adjust", "review_approve", "merchant_upsert"} <= set(acts), acts)
        check("风控标记已记录（同设备）", any(f["kind"] == "same_device" for f in ov["flags"]), ov["flags"][:3])

        # ---------- 自动冻结 ----------
        with C.db() as conn:
            for i in range(3):
                TP.flag(conn, uidE, "test_flag", "测试异常 %d" % i)
        check("24 小时 3 次异常自动冻结", uE.get("/api/tp/me").json()["frozen"] is True)

        # ---------- 账本：只追加、对账 ----------
        import psycopg
        conn = psycopg.connect(dsn)
        try:
            with conn.cursor() as cur:
                try:
                    cur.execute("UPDATE c_points_ledger SET points=99999 WHERE user_id=%s", (uidA,))
                    conn.commit()
                    check("账本禁止 UPDATE", False, "update allowed")
                except Exception as e:
                    conn.rollback()
                    check("账本禁止 UPDATE", "append-only" in str(e), e)
                try:
                    cur.execute("DELETE FROM c_points_ledger WHERE user_id=%s", (uidA,))
                    conn.commit()
                    check("账本禁止 DELETE", False, "delete allowed")
                except Exception as e:
                    conn.rollback()
                    check("账本禁止 DELETE", "append-only" in str(e), e)
                try:
                    cur.execute("UPDATE tp_admin_log SET reason='x'")
                    conn.commit()
                    check("后台日志禁止改写", False)
                except Exception:
                    conn.rollback()
                    check("后台日志禁止改写", True)
                cur.execute("SELECT count(*) FROM c_points_ledger WHERE counter_account IS NULL")
                check("每笔流水都有对方账户", cur.fetchone()[0] == 0)
        finally:
            conn.close()
        rec = adm.get("/api/admin/tp/overview").json()["reconcile"]
        check("对账平衡（用户合计 + 系统账户 = 0）", rec["balanced"] and rec["negative_users"] == 0, rec)
        check("系统账户含 sys:redeem / sys:adjust", {"sys:adjust"} <= {a["account"] for a in rec["accounts"]} and any(a["account"].startswith("sys:redeem") for a in rec["accounts"]), rec["accounts"])
        # 注销账号仍可删除（显式放行）
        r = uB.post("/api/community/account/delete", json={"password": "Passw0rd!xyz", "confirm": "注销"})
        check("注销账号可级联删除积分流水", r.status_code == 200, r.text)
        with C.db() as conn:
            n = C.q(conn, "SELECT count(*) AS n FROM c_points_ledger WHERE user_id=%s", (uidB,), one=True)["n"]
        check("注销后流水已删除", n == 0, n)

        # ---------- 页面 ----------
        for path, word in (("/points", "旅韩积分"), ("/points/rules", "只能在发放该积分的店铺"), ("/tp/scan", "到店打卡"), ("/tp/merchant", "店员")):
            h = anon.get(path)
            check(path + " 200", h.status_code == 200 and word in h.text and "noindex" in h.text, h.status_code)
        rt = Path(ROOT, "static/tp-rules.html").read_text(encoding="utf-8")
        check("规则页用旅韩积分图标", "lvhan-points-512.webp" in rt and "Travel Coin" not in rt and "旅行币" not in rt and Path(ROOT, "static/travel-points/lvhan-points-512.webp").is_file())
        for rel in ("travel_points.py", "static/points.html", "static/tp-rules.html", "static/tp-scan.html", "static/tp-merchant.html"):
            txt = Path(ROOT, rel).read_text(encoding="utf-8")
            check("无密钥字样 " + rel, "DATABASE_URL" not in txt and "sk-" not in txt and ".secrets" not in txt)
        with C.db() as conn:
            key = C.q(conn, "SELECT v FROM tp_kv WHERE k='sign_key'", one=True)["v"]
        mc3 = client()
        mc3.post("/api/tp/merchant/login", json={"m": "beansbins-myeongdong", "pin": "246810"})
        blobs = uA.get("/api/tp/me").text + anon.get("/api/tp/offers").text + mc3.get("/api/tp/merchant/qr").text + adm.get("/api/admin/tp/overview").text
        check("签名密钥不出现在任何接口返回", len(key) == 64 and key not in blobs and key[:16] not in blobs)
        for rel in ("static/points.html", "static/tp-rules.html", "static/tp-scan.html", "static/me.html"):
            txt = Path(ROOT, rel).read_text(encoding="utf-8")
            import re as _re
            visible = _re.sub(r"<script.*?</script>|<[^>]+>", " ", txt, flags=_re.S)
            check("页面文案不用「币/coin」称呼积分 " + rel,
                  not _re.search(r"(?<!旅行)币|coin", visible.replace("旅韩积分", "").replace("人民币", "").replace("货币", "").replace("代币", ""), _re.I), rel)
    finally:
        C._schema_ready = False
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    print("%d passed, %d failed" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
