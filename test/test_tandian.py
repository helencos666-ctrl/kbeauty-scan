"""达人探店：探店关联 → 谁来探过/探店足迹 → 达人券领取 → 商家核销 → 归因与佣金 → 等级。

python test/test_tandian.py
使用本机 Postgres 独立测试库（lvhan_tandian_v1，每次重建）；测试账号和店铺都写明「测试」，只存在于临时测试库，不写线上。
"""
import datetime, io, os, random, sys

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
        print("FAIL", name, str(info)[:300])


def main():
    dsn = os.environ.get("LVHAN_TEST_DATABASE_URL", "postgresql://postgres@127.0.0.1:54329/lvhan_tandian_v1")
    dbname = dsn.rsplit("/", 1)[-1].split("?")[0]
    try:
        import psycopg
        admin = psycopg.connect("postgresql://postgres@127.0.0.1:54329/postgres", connect_timeout=3)
        admin.autocommit = True
        with admin.cursor() as cur:
            cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid<>pg_backend_pid()", (dbname,))
            cur.execute("DROP DATABASE IF EXISTS " + dbname)
            cur.execute("CREATE DATABASE " + dbname)
        admin.close()
    except Exception as e:  # noqa: BLE001
        print("SKIP: no local postgres (%s)" % str(e)[:80])
        return 0
    os.environ["DATABASE_URL"] = dsn
    os.environ["COOKIE_INSECURE"] = "1"
    os.environ["ADMIN_PASSWORD"] = "test-admin-pw-1234"
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import community as C
    import tandian as T
    C._schema_ready = False
    C._psycopg = None
    app = FastAPI()
    app.include_router(C.router)
    app.include_router(T.router)
    H = {"X-LH": "1"}
    rnd = random.randint(100000, 999999)
    cl = {k: TestClient(app) for k in ("owner", "owner2", "creator", "creator2", "tour", "tour2", "anon", "adm")}
    for k, nick in (("owner", "测试店主"), ("owner2", "测试店主二"), ("creator", "测试达人"), ("creator2", "测试达人二"), ("tour", "测试游客"), ("tour2", "测试游客二")):
        C._rl.clear()   # 测试里多个账号同一 IP 注册，清掉进程内限流
        r = cl[k].post("/api/community/register", json={"account": f"{k}{rnd}@example.com", "password": "Passw0rd!xyz", "nickname": nick, "agree": True}, headers=H)
        check("注册 " + nick, r.status_code == 200, r.text)
    check("管理员登录", cl["adm"].post("/api/admin/login", json={"password": "test-admin-pw-1234"}, headers=H).status_code == 200)
    import psycopg
    with psycopg.connect(dsn) as pc:
        ids = dict(pc.execute("SELECT nickname, id FROM c_users").fetchall())
        pc.execute("UPDATE c_users SET tier=1")
        shop = pc.execute("""INSERT INTO c_providers(category,name,area,address,services,price,hours,contact_enc,status,user_id,reviewed_at)
                             VALUES ('food','测试烤肉店（测试库）','明洞','서울 중구 명동길 1','测试','测试','11:00-22:00',%s,'approved',%s,now()) RETURNING id""",
                          (b"x", ids["测试店主"])).fetchone()[0]
        shop2 = pc.execute("""INSERT INTO c_providers(category,name,area,services,price,hours,contact_enc,status,user_id,reviewed_at)
                              VALUES ('food','测试咖啡店（测试库）','弘大','测试','测试','10:00-20:00',%s,'approved',%s,now()) RETURNING id""",
                           (b"x", ids["测试店主二"])).fetchone()[0]
        pend = pc.execute("""INSERT INTO c_providers(category,name,area,services,price,hours,contact_enc,status,user_id)
                             VALUES ('food','测试待审核店','江南','测试','','',%s,'pending',%s) RETURNING id""", (b"x", ids["测试店主二"])).fetchone()[0]

    def post(c, title, shop_id, body="测试探店笔记正文"):
        files = [("images", ("a.jpg", _jpg(), "image/jpeg"))]
        return cl[c].post("/api/community/posts", data={"board": "daily", "title": title, "body": body, "td_shop": str(shop_id)}, files=files, headers=H)

    # ---------- 空状态 ----------
    d = cl["anon"].get("/api/td/shops/%d" % shop).json()
    check("空状态：谁来探过为空、无券", d["visitors"] == [] and d["visitors_total"] == 0 and d["offers"] == [], d)
    check("待审核店铺不可见", cl["anon"].get("/api/td/shops/%d" % pend).status_code == 404)
    s = cl["anon"].get("/api/td/shops/search?kw=测试").json()["items"]
    check("搜索只返回已通过店铺", {x["id"] for x in s} == {shop, shop2}, s)

    # ---------- 探店关联 ----------
    r = post("creator", "测试探店：明洞烤肉", shop)
    check("达人发探店帖成功", r.status_code == 200 and not r.json().get("pending"), r.text)
    pid1 = r.json().get("id")
    r = post("creator", "测试探店：待审核店", pend)
    check("关联待审核店铺被拒（整帖不发）", r.status_code == 400, r.text)
    r = post("owner", "测试：店主关联自己的店", shop)
    check("商家不能把自己的店关联为探店", r.status_code == 400 and "自己的店铺" in r.text, r.text)
    r = cl["creator"].post("/api/community/posts", data={"board": "daily", "title": "测试普通帖", "body": "没有关联"}, headers=H)
    check("普通帖不受影响", r.status_code == 200, r.text)
    with psycopg.connect(dsn) as pc:
        n_posts = pc.execute("SELECT count(*) FROM c_posts WHERE title LIKE '测试探店：待审核店%%'").fetchone()[0]
        n_links = pc.execute("SELECT count(*) FROM c_td_links").fetchone()[0]
    check("被拒的帖子没有写入", n_posts == 0, n_posts)
    check("只有 1 条探店关联", n_links == 1, n_links)
    d = cl["anon"].get("/api/td/shops/%d" % shop).json()
    check("谁来探过显示达人", d["visitors_total"] == 1 and d["visitors"][0]["nickname"] == "测试达人" and d["visitors"][0]["last_post"] == pid1, d)
    f = cl["anon"].get("/api/td/users/%d/footprint" % ids["测试达人"]).json()
    check("探店足迹 1家好店", f["shops"] == 1 and f["items"][0]["id"] == shop and f["items"][0]["cover"], f)
    p = cl["anon"].get("/api/td/posts/%d" % pid1).json()
    check("帖子页显示探店店铺", p["linked"] and p["shop"]["id"] == shop and p["creator"]["nickname"] == "测试达人", p)
    r = post("creator2", "测试探店：咨询加微信 vx 号", shop2, body="想要优惠价请私信我")
    check("含商业词的探店帖进入审核", r.status_code == 200 and r.json().get("pending"), r.text)
    d2 = cl["anon"].get("/api/td/shops/%d" % shop2).json()
    check("审核中的探店帖不计入谁来探过", d2["visitors_total"] == 0, d2)

    # ---------- 商家设置达人券 ----------
    base = "/api/td/merchant/%d" % shop
    check("非店主不能进核销后台", cl["tour"].get(base).status_code == 403)
    check("未登录 401", cl["anon"].get(base).status_code == 401)
    check("设置券需 CSRF", cl["owner"].post(base + "/offers", json={"title": "测试券"}).status_code == 403)
    check("券含联系方式被拒", cl["owner"].post(base + "/offers", json={"title": "测试券 加微信 abc12345", "terms": ""}, headers=H).status_code == 400)
    r = cl["owner"].post(base + "/offers", json={"title": "测试达人券：双人套餐立减₩5,000", "terms": "测试条件：每桌 1 张", "valid_days": 30, "stock": 3}, headers=H)
    check("店主上架达人券", r.status_code == 200, r.text)
    oid = r.json().get("id")
    r = cl["owner2"].post("/api/td/merchant/%d/offers" % shop2, json={"title": "测试咖啡券", "valid_days": 7}, headers=H)
    oid2 = r.json().get("id")
    p = cl["tour"].get("/api/td/posts/%d" % pid1).json()
    check("帖子页出现达人券", len(p["offers"]) == 1 and p["offers"][0]["id"] == oid and p["offers"][0]["stock_left"] == 3, p)

    # ---------- 领券 ----------
    check("未登录领券 401", cl["anon"].post("/api/td/claim", json={"offer_id": oid, "post_id": pid1}, headers=H).status_code == 401)
    r = cl["creator"].post("/api/td/claim", json={"offer_id": oid, "post_id": pid1}, headers=H)
    check("达人不能领自己推广的券", r.status_code == 400, r.text)
    r = cl["owner"].post("/api/td/claim", json={"offer_id": oid, "post_id": pid1}, headers=H)
    check("商家不能领本店达人券", r.status_code == 400, r.text)
    r = cl["tour"].post("/api/td/claim", json={"offer_id": oid}, headers=H)
    check("没有达人来源不能领", r.status_code == 400, r.text)
    r = cl["tour"].post("/api/td/claim", json={"offer_id": oid2, "post_id": pid1}, headers=H)
    check("帖子没关联的店不能从帖子领", r.status_code == 400, r.text)
    r = cl["tour"].post("/api/td/claim", json={"offer_id": oid, "post_id": pid1}, headers=H)
    check("游客从探店帖领券", r.status_code == 200 and r.json().get("claim_id"), r.text)
    cid1 = r.json().get("claim_id")
    r = cl["tour"].post("/api/td/claim", json={"offer_id": oid, "post_id": pid1}, headers=H)
    check("重复领取返回已领", r.status_code == 200 and r.json().get("already") and r.json()["claim_id"] == cid1, r.text)
    mine = cl["tour"].get("/api/td/my/claims").json()["items"]
    check("我的探店券有券码和二维码", len(mine) == 1 and len(mine[0]["code"]) == 9 and mine[0]["qr"] and mine[0]["creator"]["nickname"] == "测试达人", mine)
    code1 = mine[0]["code"]
    qr = cl["tour"].get(mine[0]["qr"])
    check("券二维码 PNG", qr.status_code == 200 and qr.content[:4] == b"\x89PNG", qr.status_code)
    check("别人看不到我的二维码", cl["tour2"].get(mine[0]["qr"]).status_code == 404)
    # 达人专属链接领券
    me = cl["creator"].get("/api/td/me").json()
    code_c = me["code"]
    check("达人码与专属链接", code_c.startswith("D") and me["footprint"][0]["link"].endswith("/shops/p/%d?td=%s" % (shop, code_c)), me.get("footprint"))
    d = cl["tour2"].get("/api/td/shops/%d?td=%s" % (shop, code_c)).json()
    check("店铺页带达人码显示推荐人", d["ref"] and d["ref"]["nickname"] == "测试达人", d.get("ref"))
    r = cl["tour2"].post("/api/td/claim", json={"offer_id": oid, "td": code_c}, headers=H)
    check("游客二从专属链接领券", r.status_code == 200, r.text)
    cid2 = r.json().get("claim_id")
    code2 = cl["tour2"].get("/api/td/my/claims").json()["items"][0]["code"]

    # ---------- 核销 ----------
    check("扫码入口跳到本店核销页", cl["anon"].get("/td/v/" + code1.replace("-", ""), follow_redirects=False).headers.get("location", "").startswith("/shops/p/%d/verify?code=" % shop))
    r = cl["owner2"].get("/api/td/merchant/%d/lookup?code=%s" % (shop, code1))
    check("别的商家不能查本店券", r.status_code == 403, r.text)
    r = cl["owner2"].get("/api/td/merchant/%d/lookup?code=%s" % (shop2, code1))
    check("在别的店查询提示不是本店券", r.status_code == 400 and "不是本店" in r.text, r.text)
    r = cl["owner"].get(base + "/lookup?code=" + code1.lower())
    check("店主查询券（小写也可）", r.status_code == 200 and r.json()["state"] == "claimed", r.text)
    check("券码格式错误 400", cl["owner"].get(base + "/lookup?code=123").status_code == 400)
    check("未填消费金额不能核销", cl["owner"].post(base + "/redeem", json={"code": code1}, headers=H).status_code == 400)
    r = cl["owner"].post(base + "/redeem", json={"code": code1, "spend_krw": "58,000"}, headers=H)
    js = r.json()
    check("核销成功，Lv0 佣金 5%", r.status_code == 200 and js["level"] == 0 and js["commission_krw"] == 2900, r.text)
    check("重复核销 409", cl["owner"].post(base + "/redeem", json={"code": code1, "spend_krw": 1000}, headers=H).status_code == 409)
    # 拍照识别二维码
    r = cl["owner"].post(base + "/scan", files={"image": ("qr.png", qr.content, "image/png")}, headers=H)
    check("拍照识别券二维码", r.status_code == 200 and r.json()["code"] == code1, r.text)
    # 归因与等级
    me = cl["creator"].get("/api/td/me").json()
    check("核销归因到达人", me["this_month"]["redeems"] == 1 and me["this_month"]["commission"] == 2900 and me["records"][0]["spend_krw"] == 58000, me["this_month"])
    check("1家探店+1家核销 → Lv1", me["level"] == 1 and me["pct"] == 6.0 and me["next"]["lv"] == 2, (me["level"], me["next"]))
    check("权益解锁状态", {r["key"]: r["unlocked"] for r in me["rights"]} == {"guide": True, "coupon": True, "trial": True, "bonus": True, "deal": False, "event": False}, me["rights"])
    r = cl["owner"].post(base + "/redeem", json={"code": code2, "spend_krw": 100000}, headers=H)
    check("第二单按核销时的 Lv1 6% 计佣", r.status_code == 200 and r.json()["level"] == 1 and r.json()["commission_krw"] == 6000, r.text)
    m = cl["owner"].get(base).json()
    check("商家月度汇总", m["summary"]["redeemed"] == 2 and m["summary"]["spend_krw"] == 158000 and m["summary"]["commission_krw"] == 8900 and m["summary"]["visitors"] == 1, m["summary"])
    check("刚核销的可以撤销", all(x["can_undo"] for x in m["records"]), m["records"])
    r = cl["owner"].post(base + "/undo/%d" % cid2, headers=H)
    check("撤销核销", r.status_code == 200, r.text)
    st = cl["tour2"].get("/api/td/my/claims").json()["items"][0]["state"]
    check("撤销后券恢复待使用", st == "claimed", st)
    with psycopg.connect(dsn) as pc:
        logs = [x[0] for x in pc.execute("SELECT action FROM c_td_log WHERE claim_id=%s ORDER BY id", (cid2,)).fetchall()]
        pc.execute("UPDATE c_td_claims SET redeemed_at=now()-interval '31 minutes' WHERE id=%s", (cid1,))
    check("领券/核销/撤销都有日志", logs == ["claim", "redeem", "undo"], logs)
    check("超过 30 分钟不能撤销", cl["owner"].post(base + "/undo/%d" % cid1, headers=H).status_code == 400)

    # ---------- 库存 ----------
    r = cl["tour"].post("/api/td/claim", json={"offer_id": oid, "td": code_c}, headers=H)
    check("同一张券每人只能领一次（换来源也一样）", r.json().get("already"), r.text)
    with psycopg.connect(dsn) as pc:
        pc.execute("UPDATE c_td_offers SET stock=2 WHERE id=%s", (oid,))
    r = cl["creator2"].post("/api/td/claim", json={"offer_id": oid, "post_id": pid1}, headers=H)
    check("领完 409", r.status_code == 409, r.text)

    # ---------- 管理员 ----------
    check("非管理员不能看佣金", cl["owner"].get("/api/admin/td").status_code == 401)
    a = cl["adm"].get("/api/admin/td").json()
    check("管理员看到核销与佣金汇总", len(a["records"]) == 1 and a["by_creator"][0]["pending_krw"] == 2900, a.get("by_creator"))
    bad = [{"shops": 0, "redeem_shops": 0, "pct": 5}, {"shops": 0, "redeem_shops": 0, "pct": 6}]
    check("Lv0 门槛必须为 0", cl["adm"].post("/api/admin/td/levels", json={"levels": [{"shops": 1, "redeem_shops": 0, "pct": 5}] + bad[1:]}, headers=H).status_code == 400)
    check("佣金超过 50% 被拒", cl["adm"].post("/api/admin/td/levels", json={"levels": [{"shops": 0, "redeem_shops": 0, "pct": 60}, {"shops": 1, "redeem_shops": 1, "pct": 6}]}, headers=H).status_code == 400)
    new = [{"shops": 0, "redeem_shops": 0, "pct": 4}, {"shops": 1, "redeem_shops": 1, "pct": 7.5}, {"shops": 2, "redeem_shops": 2, "pct": 9}]
    r = cl["adm"].post("/api/admin/td/levels", json={"levels": new}, headers=H)
    check("管理员修改等级佣金", r.status_code == 200 and r.json()["levels"][1]["pct"] == 7.5, r.text)
    me = cl["creator"].get("/api/td/me").json()
    check("达人中心按新比例显示", me["pct"] == 7.5 and len(me["levels"]) == 3, (me["pct"], me["levels"]))
    a = cl["adm"].get("/api/admin/td").json()
    check("改比例不影响已核销记录", a["records"][0]["commission_krw"] == 2900 and a["records"][0]["pct"] == 5.0, a["records"][0])
    r = cl["adm"].post("/api/admin/td/claims/%d/settle" % cid1, json={"status": "paid", "note": "测试结算"}, headers=H)
    check("标记已结算", r.status_code == 200 and cl["creator"].get("/api/td/me").json()["records"][0]["settle"] == "已结算", r.text)

    # ---------- 删帖后不再显示 ----------
    r = cl["creator"].delete("/api/community/posts/%d" % pid1, headers=H)
    d = cl["anon"].get("/api/td/shops/%d" % shop).json()
    check("删帖后谁来探过不再显示", r.status_code == 200 and d["visitors_total"] == 0, d)
    check("删帖后帖子领券入口关闭", cl["anon"].get("/api/td/posts/%d" % pid1).json()["linked"] is False)
    check("删帖后足迹为 0", cl["anon"].get("/api/td/users/%d/footprint" % ids["测试达人"]).json()["shops"] == 0)
    check("已核销记录保留（只加不删）", cl["adm"].get("/api/admin/td").json()["records"][0]["id"] == cid1)
    print("---- %d passed, %d failed ----" % (ok, fail))
    return 1 if fail else 0


def _jpg():
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (64, 48), (200, 120, 80)).save(b, "JPEG")
    return b.getvalue()


if __name__ == "__main__":
    sys.exit(main())
