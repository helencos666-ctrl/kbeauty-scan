"""共用「亮点」账本接口（旅韩助手 + 点亮首尔）样板端到端测试。
本机无密码测试 Postgres（127.0.0.1:54329），独立测试库；不连生产库，不打印连接串或密钥。
python test/test_liangdian_shared.py
"""
import os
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
    dbname = "lvhan_liangdian_shared_proto"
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

    import app as APP
    import community as C
    from fastapi.testclient import TestClient

    rnd = random.randint(100000, 999999)
    ipn = [30]

    def client():
        ipn[0] += 1
        c = TestClient(APP.app)
        c.headers.update({"X-LH": "1", "CF-Connecting-IP": "198.51.100.%d" % (ipn[0] % 250)})
        return c

    def register(c, tag):
        r = c.post("/api/community/register", json={"account": "ld%s%d@example.com" % (tag, rnd), "password": "Passw0rd!xyz",
                                                    "nickname": "旅人" + tag, "agree": True})
        assert r.status_code == 200, r.text
        return c.get("/api/community/me").json()["user"]["id"]

    anon = client()
    check("开关关闭时共用接口 404", anon.get("/api/liangdian/landmarks").status_code == 404)
    check("开关关闭时地标页 404", anon.get("/light-seoul/landmark/myeongdong").status_code == 404)
    os.environ["LIGHT_SEOUL_PROTO"] = "true"

    adm = client()
    adm.post("/api/admin/login", json={"password": "test-admin-pw-1234"})
    mid = adm.post("/api/admin/tp/merchant", json={"slug": "demo-myeongdong", "name": "明洞示例咖啡（样板）", "area": "明洞",
                                                   "pin": "246810", "active": True, "reason": "本地样板"}).json()["id"]
    mid2 = adm.post("/api/admin/tp/merchant", json={"slug": "demo-hongdae", "name": "弘大示例小吃（样板）", "area": "弘大",
                                                    "pin": "135790", "active": True, "reason": "本地样板"}).json()["id"]
    with C.db() as conn:
        C.q(conn, "INSERT INTO ls_offers(merchant_id,title,terms,cost) VALUES (%s,'美式咖啡一杯','到店出示抵扣码',20)", (mid,))
        offer = C.q(conn, "SELECT id FROM ls_offers WHERE merchant_id=%s", (mid,), one=True)["id"]

    r = anon.get("/light-seoul/landmark/myeongdong")
    check("地标页可打开且可收录", r.status_code == 200 and 'content="index,follow"' in r.text, r.status_code)
    r = anon.get("/lvhan/liangdian")
    check("旅韩助手演示页默认不开放 404", r.status_code == 404, r.status_code)
    check("不存在的地标 404", anon.get("/api/liangdian/landmarks/nowhere").status_code == 404)

    # 地标关联旅韩助手攻略和店铺
    lm = anon.get("/api/liangdian/landmarks/myeongdong").json()
    check("地标页关联旅韩助手攻略", lm["guide"] and lm["guide"]["id"] == "myeongdong", lm)
    check("地标页关联附近合作店铺", any(s["slug"] == "demo-myeongdong" for s in lm["shops"]), lm["shops"])
    lms = anon.get("/api/liangdian/landmarks").json()["landmarks"]
    check("12 个地标都有", len(lms) == 12, len(lms))

    a = client()
    uid = register(a, "A")
    check("未登录共用余额 401", anon.get("/api/liangdian/balance").status_code == 401)

    # 点亮首尔前端：点亮
    r = a.post("/api/light-seoul/tap", json={"merchant_id": mid})
    check("点亮首尔点亮 +10", r.status_code == 200, r.text[:200])
    b1 = a.get("/api/liangdian/balance").json()
    check("共用账本看到点亮的 10", b1["total"] == 10, b1)

    # 旅韩助手前端：阅读攻略
    r = a.post("/api/liangdian/earn", json={"source": "guide_read", "ref": "myeongdong", "merchant_id": mid, "app": "lvhan"})
    check("旅韩助手阅读攻略 +2", r.status_code == 200 and r.json()["points"] == 2, r.text[:200])
    r = a.post("/api/liangdian/earn", json={"source": "guide_read", "ref": "myeongdong", "merchant_id": mid, "app": "lvhan"})
    check("同一篇攻略重复领取不重复发", r.status_code == 200 and r.json()["already"] is True, r.text[:200])
    r = a.post("/api/liangdian/earn", json={"source": "guide_read", "ref": "no-such", "merchant_id": mid})
    check("不存在的攻略被拒", r.status_code == 404, r.text[:200])
    for ref in ["bukchon", "hongdae"]:
        a.post("/api/liangdian/earn", json={"source": "guide_read", "ref": ref, "merchant_id": mid})
    r = a.post("/api/liangdian/earn", json={"source": "guide_read", "ref": "insadong", "merchant_id": mid})
    check("阅读攻略每天最多 3 篇", r.status_code == 400, r.text[:200])

    # 点评：须审核通过
    with C.db() as conn:
        rv_ok = C.q(conn, "INSERT INTO c_shop_reviews(shop_kind,shop_id,user_id,stars,body,status) VALUES ('rec',1,%s,5,'好','approved') RETURNING id", (uid,), one=True)["id"]
        rv_pd = C.q(conn, "INSERT INTO c_shop_reviews(shop_kind,shop_id,user_id,stars,body,status) VALUES ('rec',2,%s,4,'一般','pending') RETURNING id", (uid,), one=True)["id"]
    r = a.post("/api/liangdian/earn", json={"source": "review", "ref": str(rv_pd), "merchant_id": mid})
    check("未审核点评不能领", r.status_code == 400, r.text[:200])
    r = a.post("/api/liangdian/earn", json={"source": "review", "ref": str(rv_ok), "merchant_id": mid, "app": "lvhan"})
    check("审核通过的点评 +20", r.status_code == 200 and r.json()["points"] == 20, r.text[:200])

    # 到店扫码：须当天扫过该店
    r = a.post("/api/liangdian/earn", json={"source": "shop_visit", "merchant_id": mid})
    check("没扫码不能领到店亮点", r.status_code == 400, r.text[:200])
    with C.db() as conn:
        import light_seoul as LS
        C.q(conn, "INSERT INTO tp_scans(user_id,merchant_id,day) VALUES (%s,%s,%s)", (uid, mid, LS.kst_today()))
    r = a.post("/api/liangdian/earn", json={"source": "shop_visit", "merchant_id": mid, "app": "lvhan"})
    check("到店扫码 +10", r.status_code == 200 and r.json()["points"] == 10, r.text[:200])
    r = a.post("/api/liangdian/earn", json={"source": "shop_visit", "merchant_id": mid})
    check("同店同天到店只发一次", r.status_code == 200 and r.json()["already"] is True, r.text[:200])

    # 预约：用户提交，店铺确认后发放
    r = a.post("/api/liangdian/earn", json={"source": "booking", "ref": "1", "merchant_id": mid})
    check("用户不能自己领预约亮点", r.status_code == 400, r.text[:200])
    bid = a.post("/api/liangdian/bookings", json={"merchant_id": mid, "note": "周六下午"}).json()["booking_id"]
    mc2 = client()
    mc2.post("/api/tp/merchant/login", json={"m": "demo-hongdae", "pin": "135790", "staff": "小李"})
    r = mc2.post("/api/liangdian/merchant/bookings/%d/confirm" % bid)
    check("别家店不能确认预约", r.status_code == 404, r.text[:200])
    mc = client()
    mc.post("/api/tp/merchant/login", json={"m": "demo-myeongdong", "pin": "246810", "staff": "小王"})
    r = mc.post("/api/liangdian/merchant/bookings/%d/confirm" % bid)
    check("本店确认预约 +30", r.status_code == 200 and r.json()["points"] == 30, r.text[:200])
    r = mc.post("/api/liangdian/merchant/bookings/%d/confirm" % bid)
    check("重复确认不重复发", r.status_code == 200 and r.json()["already"] is True, r.text[:200])

    # 合计：10 + 2*3 + 20 + 10 + 30 = 76
    bal = a.get("/api/liangdian/balance").json()
    check("共用账本合计 76，全部在店 A", bal["total"] == 76 and len(bal["shops"]) == 1 and bal["shops"][0]["balance"] == 76, bal)
    h = a.get("/api/liangdian/history").json()["history"]
    kinds = {x["kind"] for x in h}
    check("明细含点亮与旅韩助手来源", {"ls_tap", "ld_guide_read", "ld_review", "ld_shop_visit", "ld_booking"} <= kinds, kinds)
    check("明细标签是中文", all(not x["label"].startswith(("ls_", "ld_")) for x in h), [x["label"] for x in h])

    # 抵扣：旅韩助手前端用共用接口抵扣
    r = a.post("/api/liangdian/redeem", json={"offer_id": offer, "idempotency_key": "k1", "app": "lvhan"})
    check("共用接口本店抵扣生成抵扣码", r.status_code == 200 and r.json().get("code"), r.text[:200])
    code = r.json().get("code")
    r = a.post("/api/light-seoul/redeem", json={"offer_id": offer, "idempotency_key": "k1"})
    check("点亮首尔接口同一幂等键返回同一码", r.status_code == 200 and r.json().get("code") == code, r.text[:200])
    bal = a.get("/api/liangdian/balance").json()
    check("抵扣后 56", bal["total"] == 56, bal)

    # UnionID 绑定（样板）
    r = a.post("/api/liangdian/account/bind-unionid", json={"unionid": "oUnion_demo_001"})
    check("绑定 UnionID", r.status_code == 200, r.text[:200])
    b = client()
    register(b, "B")
    r = b.post("/api/liangdian/account/bind-unionid", json={"unionid": "oUnion_demo_001"})
    check("同一 UnionID 不能绑两个账号", r.status_code == 409, r.text[:200])
    r = a.get("/api/liangdian/account")
    check("账号显示已绑定", r.json()["wechat_unionid_linked"] is True, r.text[:200])
    with C.db() as conn:
        rows = C.q(conn, "SELECT unionid_hash FROM ld_union_links")
    check("只保存 UnionID 哈希", all("oUnion" not in x["unionid_hash"] for x in rows), rows)

    # 商家推广（管理员记录，不收款）
    r = adm.post("/api/liangdian/admin/promos", json={"merchant_id": mid, "landmark_key": "myeongdong", "title": "明洞咖啡推广位", "active": True})
    check("管理员建推广", r.status_code == 200, r.text[:200])
    r = a.post("/api/liangdian/admin/promos", json={"merchant_id": mid, "title": "x"})
    check("非管理员不能建推广", r.status_code == 403, r.text[:200])
    lm = anon.get("/api/liangdian/landmarks/myeongdong").json()
    check("地标页显示店铺推广", len(lm["promos"]) == 1, lm["promos"])

    # 内部发放池：旅韩助手来源暂不扣池
    with C.db() as conn:
        n = C.q(conn, "SELECT count(*) AS n FROM ls_pool_releases", one=True)["n"]
        pc = C.q(conn, "SELECT count(*) AS n FROM ld_earn_events WHERE pool_counted", one=True)["n"]
    check("旅韩助手来源暂不扣发放池（待定）", n == 1 and pc == 0, (n, pc))

    print("RESULT: %d passed, %d failed" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
