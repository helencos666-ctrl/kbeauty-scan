"""「亮点推广员」样板端到端测试。
本机无密码测试 Postgres（127.0.0.1:54329），独立测试库；不连生产库，不打印连接串或密钥。
python test/test_liangdian_promoter.py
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
    dbname = "lvhan_liangdian_promoter_proto"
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
    os.environ.pop("LIGHT_SEOUL_GAMES", None)

    import app as APP
    import community as C
    from fastapi.testclient import TestClient

    rnd = random.randint(100000, 999999)
    ipn = [40]

    def client(dev=None):
        ipn[0] += 1
        c = TestClient(APP.app)
        c.headers.update({"X-LH": "1", "CF-Connecting-IP": "198.51.100.%d" % (ipn[0] % 250)})
        if dev:
            c.headers.update({"X-LH-Dev": dev})
        return c

    def register(c, tag):
        r = c.post("/api/community/register", json={"account": "pr%s%d@example.com" % (tag, rnd),
                                                    "password": "Passw0rd!xyz", "nickname": "学生" + tag, "agree": True})
        assert r.status_code == 200, r.text
        return c.get("/api/community/me").json()["user"]["id"]

    anon = client()
    check("开关关闭时推广员页 404", anon.get("/light-seoul/promoter").status_code == 404)
    check("开关关闭时推广员接口 404", anon.get("/api/liangdian/promoter/me").status_code == 404)
    os.environ["LIGHT_SEOUL_PROTO"] = "true"

    r = anon.get("/light-seoul/promoter")
    check("推广员页可打开且 noindex", r.status_code == 200 and "noindex" in r.text, r.status_code)
    check("未登录查自己 401", anon.get("/api/liangdian/promoter/me").status_code == 401)

    adm = client()
    adm.post("/api/admin/login", json={"password": "test-admin-pw-1234"})
    mid = adm.post("/api/admin/tp/merchant", json={"slug": "demo-myeongdong", "name": "明洞示例咖啡（样板）", "area": "明洞",
                                                   "pin": "246810", "active": True, "reason": "本地样板"}).json()["id"]
    mid2 = adm.post("/api/admin/tp/merchant", json={"slug": "demo-hongdae", "name": "弘大示例小吃（样板）", "area": "弘大",
                                                    "pin": "135790", "active": True, "reason": "本地样板"}).json()["id"]

    a = client(dev="aa" * 16)
    uid = register(a, "A")
    r = a.post("/api/liangdian/promoter/apply", json={"is_student": False, "school": "某某大学"})
    check("未声明学生不能申请", r.status_code == 400, r.text[:200])
    r = a.post("/api/liangdian/promoter/apply", json={"is_student": True, "school": "某某大学", "note": "想介绍喜欢的店"})
    check("声明学生后可申请", r.status_code == 200 and r.json()["status"] == "pending", r.text[:200])
    r = a.post("/api/liangdian/promoter/apply", json={"is_student": True, "school": "某某大学"})
    check("重复申请被拒", r.status_code == 400, r.text[:200])
    me = a.get("/api/liangdian/promoter/me").json()
    check("待审时没有推广码", me["status"] == "pending" and not (me.get("promoter") or {}).get("code"), me)

    plist = adm.get("/api/liangdian/admin/promoters").json()["promoters"]
    pid = [x for x in plist if x["user_id"] == uid][0]["id"]
    r = a.post("/api/liangdian/admin/promoters/%d/review" % pid, json={"approve": True})
    check("非管理员不能审核", r.status_code == 403, r.text[:200])
    r = adm.post("/api/liangdian/admin/promoters/%d/review" % pid, json={"approve": True, "note": "通过"})
    check("管理员审核通过", r.status_code == 200 and r.json()["status"] == "approved" and r.json().get("code"), r.text[:200])
    code = r.json()["code"]
    me = a.get("/api/liangdian/promoter/me").json()
    check("通过后能看到推广码", me["status"] == "approved" and me["promoter"]["code"] == code, me)
    check("规则包含一层和诱导分享说明",
          any("一层" in n for n in me["rules"]["notes"]) and any("诱导分享" in n for n in me["rules"]["notes"])
          and any("다단계" in n or "多层次" in n for n in me["rules"]["notes"]), me["rules"]["notes"])

    # 未审核点评不能领；审核通过可领
    r = a.post("/api/liangdian/promoter/claim-content", json={"source": "review", "ref": "1", "merchant_id": mid})
    check("没有点评不能领", r.status_code == 404, r.text[:200])
    with C.db() as conn:
        rv_ok = C.q(conn, "INSERT INTO c_shop_reviews(shop_kind,shop_id,user_id,stars,body,status) VALUES ('rec',11,%s,5,'好店值得去','approved') RETURNING id", (uid,), one=True)["id"]
        rv_pd = C.q(conn, "INSERT INTO c_shop_reviews(shop_kind,shop_id,user_id,stars,body,status) VALUES ('rec',12,%s,4,'一般','pending') RETURNING id", (uid,), one=True)["id"]
    r = a.post("/api/liangdian/promoter/claim-content", json={"source": "review", "ref": str(rv_pd), "merchant_id": mid})
    check("未审核点评不能领推广奖励", r.status_code == 400, r.text[:200])
    r = a.post("/api/liangdian/promoter/claim-content", json={"source": "review", "ref": str(rv_ok), "merchant_id": mid})
    check("审核通过的原创点评 +30", r.status_code == 200 and r.json()["points"] == 30 and not r.json().get("already"), r.text[:200])
    r = a.post("/api/liangdian/promoter/claim-content", json={"source": "review", "ref": str(rv_ok), "merchant_id": mid})
    check("同一篇点评不重复发", r.status_code == 200 and r.json()["already"] is True, r.text[:200])

    # 打卡攻略：提交后管理员通过
    r = a.post("/api/liangdian/promoter/content", json={"title": "明洞打卡", "body": "今天去了明洞，这家店的蛋糕值得排队，我自己写的打卡记录。", "merchant_id": mid})
    check("提交打卡攻略", r.status_code == 200 and r.json()["status"] == "pending", r.text[:200])
    cid = r.json()["content_id"]
    r = adm.post("/api/liangdian/admin/promoters/content/%d/review" % cid, json={"approve": True, "merchant_id": mid})
    check("攻略审核通过 +30", r.status_code == 200 and r.json().get("points") == 30, r.text[:200])

    # 自己的码
    r = a.post("/api/liangdian/promoter/visit", json={"code": code, "merchant_id": mid})
    check("不能使用自己的推广码", r.status_code == 200 and r.json().get("status") == "excluded", r.text[:200])

    # 同一设备
    same = "bb" * 16
    c_same_p = client(dev=same)
    register(c_same_p, "P2")
    # make P2 a promoter quickly? not needed — A is promoter, customer on same device as A
    c_same = client(dev="aa" * 16)  # same as A
    register(c_same, "S")
    r = c_same.post("/api/liangdian/promoter/visit", json={"code": code, "merchant_id": mid})
    check("同一设备不计推广奖励", (r.status_code == 200 and r.json().get("status") == "excluded") or r.status_code == 400, r.text[:200])

    # 正常顾客到店
    b = client(dev="cc" * 16)
    register(b, "B")
    r = b.post("/api/liangdian/promoter/visit", json={"code": code, "merchant_id": mid})
    check("顾客登记待确认到店", r.status_code == 200 and r.json()["status"] == "pending", r.text[:200])
    vid = r.json()["visit_id"]
    r = b.post("/api/liangdian/promoter/visit", json={"code": code, "merchant_id": mid})
    check("同一天同一店重复登记不新建", r.status_code == 200 and r.json().get("already") and r.json()["visit_id"] == vid, r.text[:200])

    # 别家店不能确认
    mc2 = client()
    mc2.post("/api/tp/merchant/login", json={"m": "demo-hongdae", "pin": "135790", "staff": "小李"})
    r = mc2.post("/api/liangdian/merchant/promo-visits/%d/confirm" % vid)
    check("别家店不能确认到店", r.status_code == 404, r.text[:200])
    mc = client()
    mc.post("/api/tp/merchant/login", json={"m": "demo-myeongdong", "pin": "246810", "staff": "小王"})
    r = mc.post("/api/liangdian/merchant/promo-visits/%d/confirm" % vid)
    check("本店店员确认到店，推广员 +20", r.status_code == 200 and r.json()["points"] == 20, r.text[:200])
    r = mc.post("/api/liangdian/merchant/promo-visits/%d/confirm" % vid)
    check("重复确认不重复发", r.status_code == 200 and r.json().get("already") is True, r.text[:200])

    # 发展其他推广员没有奖励
    before = a.get("/api/liangdian/promoter/me").json()["promoter"]["stats"]
    b.post("/api/liangdian/promoter/apply", json={"is_student": True, "school": "另一所大学"})
    after = a.get("/api/liangdian/promoter/me").json()["promoter"]["stats"]
    check("发展其他推广员没有奖励", before == after, (before, after))

    # 账本：内容 30+30 + 到店 20 = 70，全部在店 A
    bal = a.get("/api/liangdian/balance").json()
    check("推广奖励记入共用账本（80）", bal["total"] == 80, bal)
    kinds = {x["kind"] for x in a.get("/api/liangdian/history").json()["history"]}
    check("明细含推广员内容与到店核销", {"ld_promo_content", "ld_promo_shop_visit"} <= kinds, kinds)

    # 每日内容上限
    with C.db() as conn:
        ids = []
        for i in range(5):
            ids.append(C.q(conn, "INSERT INTO c_shop_reviews(shop_kind,shop_id,user_id,stars,body,status) VALUES ('rec',%s,%s,5,'点评正文够长','approved') RETURNING id",
                           (20 + i, uid), one=True)["id"])
    # already claimed 2 content today (review + guide), cap 3 → one more ok, then fail
    r = a.post("/api/liangdian/promoter/claim-content", json={"source": "review", "ref": str(ids[0]), "merchant_id": mid})
    check("第三篇内容奖励仍可领", r.status_code == 200 and r.json()["points"] == 30, r.text[:200])
    r = a.post("/api/liangdian/promoter/claim-content", json={"source": "review", "ref": str(ids[1]), "merchant_id": mid})
    check("超过每天 3 次内容上限被拒", r.status_code == 400, r.text[:200])

    print("RESULT: %d passed, %d failed" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
