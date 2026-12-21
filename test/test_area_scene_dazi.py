"""首尔商圈 × 场景筛选 + 在韩约饭/拼单/探店搭子（报名、我的、举报、拉黑、小程序只读接口）。
本机无密码测试 Postgres（127.0.0.1:54329），独立测试库；不连生产库。
python test/test_area_scene_dazi.py
"""
import datetime
import os
import random
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
ok = fail = 0


def check(name, cond, info=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS", name)
    else:
        fail += 1
        print("FAIL", name, str(info)[:500])


def static_checks():
    import seoul_explore as S
    o = S.api_options()
    names = [a["name"] for a in o["areas"]]
    for n in ["明洞", "弘大", "圣水", "江南", "东大门", "新村", "梨泰院·龙山"]:
        check("商圈包含 " + n, n in names, names)
    check("场景为 美食/探店/购物/景点", [s["key"] for s in o["scenes"]] == ["food", "tandian", "shop", "play"])
    r = S.api_explore(area="myeongdong", scene="food")
    check("明洞×美食 有结果且全部匹配", r["total"] > 0 and all(x["area"] == "myeongdong" and "food" in x["scenes"] for x in r["items"]), r["total"])
    r2 = S.api_explore(area="seongsu", scene="tandian")
    check("圣水×探店 有结果", r2["total"] > 0, r2["total"])
    allr = S.api_explore(limit_n=60)
    blob = " ".join(x["name"] + x["desc"] for x in allr["items"])
    check("不含医疗/皮肤科内容", not S.MEDICAL_RE.search(blob))
    check("输出不含电话字段", all("phone" not in x for x in allr["items"]))
    try:
        S.api_explore(area="nope"); check("未知商圈 400", False)
    except Exception as e:
        check("未知商圈 400", getattr(e, "status_code", None) == 400)
    import dazi as D
    ks = [k for k, _ in D.KINDS]
    check("搭子类型新增 拼单/探店", "deal" in ks and "tandian" in ks and "food" in ks)
    check("场景映射 约饭=food 拼单=deal 探店=tandian", D.SCENE_KINDS == {"meal": ["food"], "deal": ["deal"], "tandian": ["tandian"]})
    page = open(os.path.join(ROOT, "static/dazi.html"), encoding="utf-8").read()
    for needle in ['id="fArea"', 'id="fScene"', 'data-tab="mine"', '/join', 'id="cpArea"']:
        check("dazi.html 含 " + needle, needle in page)
    check("dazi.html 无奋韩", "奋韩" not in page)
    ex = open(os.path.join(ROOT, "static/seoul-explore.html"), encoding="utf-8").read()
    check("seoul-explore.html 无奋韩/外链脚本", "奋韩" not in ex and "<script src=\"http" not in ex)
    import feature_flags as F
    check("网页版找搭子入口默认重新展示", F.HIDE_DAZI_DEFAULT is False)
    import security as SEC
    mp = {"x-lh": "1", "referer": "https://servicewechat.com/wx8945b6772e6cbe0c/7/page-frame.html"}
    check("小程序可写 搭子报名", SEC.mp_client_allowed("/api/mp/buddy/posts/12/join", mp))
    check("小程序可写 发起人处理报名", SEC.mp_client_allowed("/api/dazi/posts/12/joins/5", mp))
    check("小程序不可写 任意路径", not SEC.mp_client_allowed("/api/admin/users", mp))


def db_checks():
    dbname = "lvhan_area_scene_dazi_test"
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
        print("SKIP db: no local postgres (%s)" % str(e)[:80])
        return
    os.environ["DATABASE_URL"] = dsn
    os.environ["COOKIE_INSECURE"] = "1"
    from fastapi.testclient import TestClient
    import app as A
    rnd = random.randint(1000, 9999)
    H = {"X-LH": "1"}
    today = datetime.date.today()
    d1 = (today + datetime.timedelta(days=3)).isoformat()

    def register(c, tag):
        r = c.post("/api/community/register", json={"account": "asd%s%d@example.com" % (tag, rnd), "password": "Passw0rd!xyz",
                                                    "nickname": "测试" + tag, "agree": True}, headers=H)
        assert r.status_code == 200, r.text
        me = c.get("/api/community/me").json()
        u = me.get("user") or me
        return u.get("id")

    def post(c, **kw):
        data = {"title": "周末一起吃饭", "body": "想找人一起吃饭逛街，费用AA，公共场所见面", "city": "seoul", "kind": "food",
                "date_from": d1, "post_type": "personal"}
        data.update(kw)
        return c.post("/api/dazi/posts", data=data, headers=H)

    with TestClient(A.app) as owner, TestClient(A.app) as b, TestClient(A.app) as c, TestClient(A.app) as anon:
        check("页面 /seoul-explore 打开", anon.get("/seoul-explore").status_code == 200)
        check("页面 /dazi 打开", anon.get("/dazi").status_code == 200)
        home = anon.get("/").text
        check("首页重新出现找搭子入口", 'href="/dazi"' in home)
        check("首页有首尔商圈×场景入口", 'href="/seoul-explore"' in home)
        r = anon.get("/api/seoul/explore", params={"area": "hongdae", "scene": "shop"})
        check("接口 弘大×购物", r.status_code == 200 and all(x["area"] == "hongdae" and "shop" in x["scenes"] for x in r.json()["items"]), r.text[:200])
        op = anon.get("/api/dazi/options").json()
        check("搭子选项含商圈与场景", len(op.get("areas") or []) >= 8 and [s["key"] for s in op.get("scenes") or []] == ["meal", "deal", "tandian"])

        oid = register(owner, "O")
        bid = register(b, "B")
        cid = register(c, "C")
        r = post(owner, title="明洞晚上约饭吃烤肉", area="myeongdong", people="3")
        check("发起 明洞约饭", r.status_code == 200, r.text[:300])
        p1 = r.json().get("id")
        r = post(owner, title="弘大OliveYoung拼单化妆品", body="想找人一起拼单买东西，满减一起凑，费用AA", kind="deal", area="hongdae")
        check("发起 弘大拼单", r.status_code == 200, r.text[:300])
        p2 = r.json().get("id")
        r = post(owner, title="圣水咖啡街探店拍照", body="想找探店搭子一起逛圣水咖啡店拍照，公共场所见面", kind="tandian", area="seongsu")
        check("发起 圣水探店", r.status_code == 200, r.text[:300])
        p3 = r.json().get("id")
        r = post(owner, title="江南加微信聊", body="加我微信 abc12345 一起吃饭吧朋友们", area="gangnam")
        check("发帖拦截站外联系方式", r.status_code == 400, r.text[:200])
        r = post(owner, title="釜山写了首尔商圈", city="busan", area="myeongdong")
        check("非首尔不能选首尔商圈", r.status_code == 400)

        def ids(**params):
            rr = anon.get("/api/dazi/posts", params=params)
            assert rr.status_code == 200, rr.text
            return rr.json()["posts"]

        got = ids(area="myeongdong")
        check("商圈筛选 明洞", p1 in [x["id"] for x in got] and p2 not in [x["id"] for x in got], [x["title"] for x in got])
        m1 = [x for x in got if x["id"] == p1][0]
        check("卡片显示商圈名与场景", m1["dazi"].get("area_name") == "明洞" and m1["dazi"].get("scene_name") == "约饭", m1.get("dazi"))
        check("卡片显示人数状态", m1.get("join", {}).get("joined") == 1 and m1["join"].get("capacity") == 3, m1.get("join"))
        got = ids(area="hongdae", scene="deal")
        check("商圈×场景 弘大×拼单", [x["id"] for x in got] == [p2], [x["title"] for x in got])
        got = ids(scene="tandian")
        check("场景 探店", p3 in [x["id"] for x in got] and p1 not in [x["id"] for x in got])
        got = ids(scene="meal")
        check("场景 约饭 含饭搭子", p1 in [x["id"] for x in got] and p2 not in [x["id"] for x in got])
        check("未知商圈参数 400", anon.get("/api/dazi/posts", params={"area": "xx"}).status_code == 400)

        # 老帖：没有 meta 商圈，正文写了地名
        import psycopg
        with psycopg.connect(dsn) as conn:
            conn.execute("UPDATE c_dazi_meta SET area=NULL WHERE post_id=%s", (p3,))
            conn.commit()
        got = ids(area="seongsu")
        check("老帖按文字归商圈 圣水", p3 in [x["id"] for x in got], [x["title"] for x in got])

        check("未登录报名 401", anon.post("/api/dazi/posts/%d/join" % p1, json={}, headers=H).status_code == 401)
        check("发起人不能报名自己", owner.post("/api/dazi/posts/%d/join" % p1, json={}, headers=H).status_code == 400)
        r = b.post("/api/dazi/posts/%d/join" % p1, json={"note": "我在明洞附近，可以一起"}, headers=H)
        check("B 申请加入", r.status_code == 200 and r.json().get("status") == "pending", r.text[:200])
        r = b.post("/api/dazi/posts/%d/join" % p1, json={}, headers=H)
        check("重复报名幂等", r.status_code == 200)
        r = c.post("/api/dazi/posts/%d/join" % p2, json={"note": "电话 010-1234-5678"}, headers=H)
        check("报名留言拦截联系方式", r.status_code == 400, r.text[:200])
        check("非发起人看不到报名列表", b.get("/api/dazi/posts/%d/joins" % p1).status_code == 403)
        js = owner.get("/api/dazi/posts/%d/joins" % p1).json()["joins"]
        check("发起人看到 B 的报名", len(js) == 1 and js[0]["user_id"] == bid and js[0]["status"] == "pending", js)
        mine = owner.get("/api/dazi/mine").json()
        check("我发起的 含待确认数", any(x["id"] == p1 and x["pending"] == 1 for x in mine["created"]), mine)
        mineb = b.get("/api/dazi/mine").json()
        check("我报名的 状态待确认", any(x["id"] == p1 and x["my_status"] == "pending" for x in mineb["joined"]), mineb)
        r = owner.post("/api/dazi/posts/%d/joins/%d" % (p1, bid), json={"action": "accept"}, headers=H)
        check("发起人接受报名", r.status_code == 200 and r.json()["status"] == "accepted", r.text[:200])
        m1 = [x for x in ids(area="myeongdong") if x["id"] == p1][0]
        check("接受后 已有2人", m1["join"]["joined"] == 2, m1["join"])
        r = c.post("/api/dazi/posts/%d/join" % p1, json={}, headers=H)
        check("C 申请加入", r.status_code == 200, r.text[:200])
        r = owner.post("/api/dazi/posts/%d/joins/%d" % (p1, cid), json={"action": "accept"}, headers=H)
        check("C 接受后满 3 人", r.status_code == 200, r.text[:200])
        m1 = [x for x in ids(area="myeongdong") if x["id"] == p1][0]
        check("满员状态", m1["join"]["full"] is True and m1["join"]["joined"] == 3, m1["join"])

        # 取消
        r = b.post("/api/dazi/posts/%d/join/cancel" % p1, headers=H)
        check("B 取消报名", r.status_code == 200)
        m1 = [x for x in ids(area="myeongdong") if x["id"] == p1][0]
        check("取消后人数减少", m1["join"]["joined"] == 2 and m1["join"]["full"] is False, m1["join"])

        # 举报
        r = b.post("/api/dazi/report", json={"post_id": p2, "reason": "中介伪装搭子/广告引流", "note": "疑似引流"}, headers=H)
        check("举报搭子帖", r.status_code == 200, r.text[:200])
        check("不能举报自己", owner.post("/api/dazi/report", json={"post_id": p2, "reason": "其他"}, headers=H).status_code == 400)

        # 拉黑后看不到对方帖子、不能报名
        r = c.post("/api/friends/block/%d" % oid, headers=H)
        check("C 拉黑发起人", r.status_code == 200, r.text[:200])
        got = c.get("/api/dazi/posts").json()["posts"]
        check("拉黑后列表不显示对方帖子", p2 not in [x["id"] for x in got])
        r = c.post("/api/dazi/posts/%d/join" % p2, json={}, headers=H)
        check("拉黑后不能报名", r.status_code == 403, r.text[:200])

        # 小程序接口
        feed = anon.get("/api/mp/buddy/feed", params={"area": "hongdae", "scene": "deal"}).json()
        check("小程序 feed 商圈×场景", [x["id"] for x in feed["items"]] == [p2] and feed["items"][0]["area_name"] == "弘大", feed)
        mo = anon.get("/api/mp/buddy/options").json()
        check("小程序 options", len(mo["areas"]) >= 8 and len(mo["scenes"]) == 3)
        MP = {"X-LH": "1", "Referer": "https://servicewechat.com/wx8945b6772e6cbe0c/7/page-frame.html"}
        r = b.post("/api/mp/buddy/posts/%d/join" % p2, json={"note": "想一起拼单"}, headers=MP)
        check("小程序来源报名", r.status_code == 200, r.text[:200])
        r = b.get("/api/mp/buddy/mine")
        check("小程序 我的搭子", r.status_code == 200 and any(x["id"] == p2 for x in r.json()["joined"]), r.text[:200])
        r = owner.get("/api/mp/buddy/posts/%d/joins" % p2)
        check("小程序 发起人看报名", r.status_code == 200 and len(r.json()["joins"]) == 1, r.text[:200])
        r = owner.post("/api/mp/buddy/posts/%d/joins/%d" % (p2, bid), json={"action": "accept"}, headers=MP)
        check("小程序 接受报名", r.status_code == 200, r.text[:200])
        r = b.post("/api/mp/buddy/posts/%d/cancel" % p2, headers=MP)
        check("小程序 取消报名", r.status_code == 200, r.text[:200])
        r = c.post("/api/mp/buddy/posts", json={"title": "东大门夜市约饭", "body": "想找人一起逛东大门夜市吃小吃，费用AA",
                                                   "city": "seoul", "kind": "food", "area": "dongdaemun", "date_from": d1, "people": "4"}, headers=MP)
        check("小程序 JSON 发起搭子", r.status_code == 200 and r.json().get("id"), r.text[:300])
        feed = anon.get("/api/mp/buddy/feed", params={"area": "dongdaemun"}).json()
        check("小程序发起的帖子按商圈可见", any(x["title"] == "东大门夜市约饭" for x in feed["items"]), feed)
        r = b.post("/api/mp/buddy/report", json={"post_id": p3, "reason": "虚假信息"}, headers=MP)
        check("小程序 举报", r.status_code == 200, r.text[:200])
        r = b.post("/api/mp/buddy/block/%d" % cid, headers=MP)
        check("小程序 拉黑", r.status_code == 200, r.text[:200])
        r = b.post("/api/mp/buddy/posts/%d/join" % p3, json={}, headers={"X-LH": "1", "Referer": "https://evil.example/"})
        check("非小程序外站来源写请求被拒", r.status_code in (401, 403), r.status_code)


if __name__ == "__main__":
    static_checks()
    db_checks()
    print("\n%d passed, %d failed" % (ok, fail))
    sys.exit(1 if fail else 0)
