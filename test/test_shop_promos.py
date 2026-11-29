"""店铺页升级：本月活动 / 菜单价目表 / 本月折扣 的创建、展示、过期下架与权限。

python test/test_shop_promos.py
使用本机 Postgres 独立测试库；测试里的店铺都写明「测试」，只存在于临时测试库，不写线上。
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
    dsn = os.environ.get("LVHAN_TEST_DATABASE_URL", "postgresql://postgres@127.0.0.1:54329/lvhan_shop_promos_v1")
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
    os.environ["SKIN_SECTION_ENABLED"] = "true"   # 这里测皮肤科专区功能本身；关闭时的表现见 test_skin_section_flag.py
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import community as C
    import shop_promos as SP
    C._schema_ready = False
    C._psycopg = None
    app = FastAPI()
    app.include_router(C.router)
    H = {"X-LH": "1"}
    rnd = random.randint(100000, 999999)
    real_today = SP.today_kst

    owner = TestClient(app)
    other = TestClient(app)
    anon = TestClient(app)
    adm = TestClient(app)
    r = owner.post("/api/community/register", json={"account": f"own{rnd}@example.com", "password": "Passw0rd!xyz", "nickname": "测试店主", "agree": True}, headers=H)
    check("register owner", r.status_code == 200, r.text)
    r = other.post("/api/community/register", json={"account": f"oth{rnd}@example.com", "password": "Passw0rd!xyz", "nickname": "测试路人", "agree": True}, headers=H)
    check("register other", r.status_code == 200, r.text)
    r = adm.post("/api/admin/login", json={"password": "test-admin-pw-1234"}, headers=H)
    check("admin login", r.status_code == 200, r.text)
    import psycopg
    with psycopg.connect(dsn) as pc:
        uid = pc.execute("SELECT id FROM c_users WHERE nickname='测试店主'").fetchone()[0]
        food = pc.execute("""INSERT INTO c_providers(category,name,area,address,services,price,hours,contact_enc,status,user_id,reviewed_at)
                             VALUES ('food','测试餐厅（测试库）','明洞','서울 중구 명동길 1','测试服务','入驻时填写的价格说明','11:00-22:00',%s,'approved',%s,now())
                             RETURNING id""", (b"x", uid)).fetchone()[0]
        clinic = pc.execute("""INSERT INTO c_providers(category,name,area,services,price,hours,contact_enc,status,user_id,reviewed_at)
                               VALUES ('clinic','测试皮肤科（测试库）','江南','测试','','10:00-19:00',%s,'approved',%s,now()) RETURNING id""",
                            (b"x", uid)).fetchone()[0]
        pending = pc.execute("""INSERT INTO c_providers(category,name,area,services,price,hours,contact_enc,status,user_id)
                                VALUES ('food','测试待审核店','弘大','测试','','',%s,'pending',%s) RETURNING id""", (b"x", uid)).fetchone()[0]

    # ---- 空状态 ----
    r = anon.get("/api/providers/%d/extras" % food)
    js = r.json()
    check("extras 200", r.status_code == 200, r.text)
    check("空状态：无活动无菜单", js["activities"] == [] and js["menu"] == [] and js["price_mode"] == "menu", js)
    check("访客不可编辑", js["can_edit"] is False and js["manage_url"] == "", js)
    check("地图链接", "map.naver.com" in (js["info"]["map_links"] or {}).get("naver", ""), js["info"])
    check("未关联积分商户", js["linked"] is False and js["coupons"] == [], js)
    check("待审核店铺 extras 404", anon.get("/api/providers/%d/extras" % pending).status_code == 404)
    r = owner.get("/api/providers/%d/extras" % food)
    check("店主可编辑", r.json()["can_edit"] is True and r.json()["manage_url"].endswith("/manage"), r.text)

    # ---- 权限 ----
    t = real_today()
    body = {"title": "测试活动：到店满额赠饮品", "starts_on": t.isoformat(), "ends_on": (t + datetime.timedelta(days=1)).isoformat(),
            "detail": "测试内容", "conditions": "每人限一次"}
    check("创建活动需 CSRF", owner.post("/api/providers/%d/activities" % food, json=body).status_code == 403)
    check("未登录 401", anon.post("/api/providers/%d/activities" % food, json=body, headers=H).status_code == 401)
    check("非店主 403", other.post("/api/providers/%d/activities" % food, json=body, headers=H).status_code == 403)
    check("待审核店铺店主也不可编辑", owner.post("/api/providers/%d/activities" % pending, json=body, headers=H).status_code == 403)
    check("非店主看不到管理数据", other.get("/api/providers/%d/manage" % food).status_code == 403)

    # ---- 校验 ----
    bad = dict(body, ends_on=(t - datetime.timedelta(days=1)).isoformat(), starts_on=(t - datetime.timedelta(days=3)).isoformat())
    check("结束日期已过被拒", owner.post("/api/providers/%d/activities" % food, json=bad, headers=H).status_code == 400)
    bad = dict(body, ends_on=(t + datetime.timedelta(days=120)).isoformat())
    check("活动超过 92 天被拒", owner.post("/api/providers/%d/activities" % food, json=bad, headers=H).status_code == 400)
    bad = dict(body, detail="加微信 abc12345 详聊")
    check("活动含联系方式被拒", owner.post("/api/providers/%d/activities" % food, json=bad, headers=H).status_code == 400)

    # ---- 创建 + 展示 ----
    r = owner.post("/api/providers/%d/activities" % food, json=body, headers=H)
    check("店主创建活动", r.status_code == 200 and r.json()["item"]["state"] == "active", r.text)
    aid = r.json()["item"]["id"]
    js = anon.get("/api/providers/%d/extras" % food).json()
    check("店铺页显示活动", len(js["activities"]) == 1 and js["activities"][0]["title"].startswith("测试活动") and js["activities"][0]["days_left"] == 1, js["activities"])
    lst = anon.get("/api/providers?cat=food").json()["items"]
    me = [x for x in lst if x["id"] == food][0]
    check("列表页有本月活动角标数据", me["has_activity"] is True and me["activity"]["title"].startswith("测试活动"), me)
    future = dict(body, title="测试未来活动", starts_on=(t + datetime.timedelta(days=10)).isoformat(), ends_on=(t + datetime.timedelta(days=12)).isoformat())
    r = owner.post("/api/providers/%d/activities" % food, json=future, headers=H)
    check("可提前发布未来活动", r.status_code == 200 and r.json()["item"]["state"] == "upcoming", r.text)
    js = anon.get("/api/providers/%d/extras" % food).json()
    check("未开始的活动不展示", [a["title"] for a in js["activities"]] == [body["title"]], js["activities"])

    # 菜单
    r = owner.post("/api/providers/%d/prices" % food, json={"kind": "menu", "item": "测试菜品A", "price_krw": "18,000", "note": "1 人份"}, headers=H)
    check("添加菜单（千分位）", r.status_code == 200 and r.json()["item"]["price_krw"] == 18000, r.text)
    mid = r.json()["item"]["id"]
    check("菜单价格非数字被拒", owner.post("/api/providers/%d/prices" % food, json={"kind": "menu", "item": "x", "price_krw": "很便宜"}, headers=H).status_code == 400)
    r = owner.post("/api/providers/%d/prices" % food, json={"kind": "menu", "item": "测试限时菜", "price_krw": 9000, "valid_to": (t + datetime.timedelta(days=1)).isoformat()}, headers=H)
    check("添加带有效期的菜单", r.status_code == 200, r.text)
    js = anon.get("/api/providers/%d/extras" % food).json()
    check("店铺页显示菜单 + 人民币参考", len(js["menu"]) == 2 and js["menu"][0]["price_cny"] is not None, js["menu"])
    # 菜品照片
    from PIL import Image
    b = io.BytesIO(); Image.new("RGB", (300, 200), (200, 120, 60)).save(b, "JPEG")
    r = owner.post("/api/providers/%d/prices/%d/photo" % (food, mid), files={"photo": ("a.jpg", b.getvalue(), "image/jpeg")}, headers=H)
    check("上传菜品照片", r.status_code == 200, r.text)
    js = anon.get("/api/providers/%d/extras" % food).json()
    ph = [m for m in js["menu"] if m["id"] == mid][0]["photo"]
    check("菜品照片可公开访问", ph and anon.get(ph).status_code == 200, ph)

    # 医美 本月折扣
    js = adm.get("/api/providers/%d/manage" % clinic).json()
    check("管理员可代录入（医美默认折扣模式）", js.get("price_mode") == "discount" and js.get("medical") is True, js)
    month = SP.month_str(t)
    disc = {"kind": "discount", "item": "测试项目甲", "orig_krw": 100000, "promo_krw": 80000, "valid_month": month}
    check("折扣活动价须低于原价", owner.post("/api/providers/%d/prices" % clinic, json=dict(disc, promo_krw=120000), headers=H).status_code == 400)
    check("折扣写效果承诺被拒", owner.post("/api/providers/%d/prices" % clinic, json=dict(disc, note="保证效果"), headers=H).status_code == 400)
    check("活动写效果承诺被拒（医疗）", owner.post("/api/providers/%d/activities" % clinic, json=dict(body, detail="无副作用立竿见影"), headers=H).status_code == 400)
    prev = SP.month_str(datetime.date(t.year, t.month, 1) - datetime.timedelta(days=1))
    check("过去月份被拒", owner.post("/api/providers/%d/prices" % clinic, json=dict(disc, valid_month=prev), headers=H).status_code == 400)
    r = owner.post("/api/providers/%d/prices" % clinic, json=disc, headers=H)
    check("添加本月折扣", r.status_code == 200 and r.json()["item"]["off_pct"] == 20, r.text)
    nxt = SP.month_str(SP.month_end(month) + datetime.timedelta(days=1))
    r = owner.post("/api/providers/%d/prices" % clinic, json=dict(disc, item="测试下月项目", valid_month=nxt), headers=H)
    check("可提前填写下月折扣", r.status_code == 200 and r.json()["item"]["state"] == "upcoming", r.text)
    # 医美对外隐藏开关
    os.environ["HIDE_MEDICAL_AESTHETIC"] = "false"
    js = anon.get("/api/providers/%d/extras" % clinic).json()
    check("医美显示本月折扣 + 免责声明", [d["item"] for d in js["discounts"]] == ["测试项目甲"] and "以到店确认为准" in js["disclaimer"], js)
    os.environ["HIDE_MEDICAL_AESTHETIC"] = "true"
    js = anon.get("/api/providers/%d/extras" % clinic).json()
    check("医美隐藏时 extras 不对外", js.get("unavailable") is True, js)
    # ---- 医美专区 /medical ----
    os.environ["HIDE_MEDICAL_AESTHETIC"] = "true"
    check("医美隐藏时专区不开放", anon.get("/api/medical/hub").json().get("unavailable") is True)
    os.environ["HIDE_MEDICAL_AESTHETIC"] = "false"
    hub = anon.get("/api/medical/hub").json()
    check("专区只列入驻诊所", [c["id"] for c in hub["clinics"]] == [clinic] and hub["clinics"][0]["href"] == "/shops/p/%d" % clinic, hub["clinics"])
    check("专区 10 个项目分类", [c["label"] for c in hub["cats"]] == ["基础护肤", "皮肤水光", "头皮护理", "瘦脸瘦身", "干细胞", "肉毒", "填充", "提升", "激光", "其他"])
    check("专区项目跨诊所带分类", all(it["clinic_id"] == clinic and it["cat"] for it in hub["items"]) and sum(c["count"] for c in hub["cats"]) == len(hub["items"]), hub["items"][:2])
    check("专区活动只含进行中", all(a["state"] == "active" for a in hub["activities"]), hub["activities"])
    from medical_hub import cat_of
    check("项目分类关键词", (cat_of("Shrink 超声提升"), cat_of("丽珠兰"), cat_of("肉毒注射"), cat_of("皮秒"), cat_of("别的")) == ("lifting", "booster", "botox", "laser", "other"))
    check("/medical 200", anon.get("/medical").status_code == 200)
    med_html = anon.get("/medical").text
    check("专区页面标题为韩国皮肤科", "韩国皮肤科" in med_html and "韩国医美" not in med_html and "医美专区" not in med_html)
    check("专区免责声明用皮肤科", "韩国皮肤科专区" in hub["disclaimer"] and "医美" not in hub["disclaimer"], hub["disclaimer"])
    from medical_hub import BOOKED_DISPLAY_MIN
    check("已约展示门槛是常量 10", BOOKED_DISPLAY_MIN == 10 and hub["booked_display_min"] == 10)
    check("专区有综合/预约最多/价格最低排序", all(s in med_html for s in ("综合", "预约最多", "价格最低")) and 'data-s="booked"' in med_html, med_html[med_html.find("m-sort"):med_html.find("m-sort")+400] if "m-sort" in med_html else "no m-sort")
    check("专区无预约数据时不显示已约", hub["clinics"][0]["booked"] is None and hub["clinics"][0]["booked_n"] == 0 and hub["bookings_ready"] is False, hub["clinics"][0])
    check("起步价=本月最低活动价", hub["clinics"][0]["from_krw"] == min(it["promo_krw"] for it in hub["items"]), hub["clinics"][0])
    mb = owner.get("/api/me/bookings").json()
    check("我的预约：无预约数据时说明", mb["ready"] is False and [t["label"] for t in mb["tabs"]] == ["待服务", "已完成", "已取消"] and "AI 咨询" in mb["note"], mb)

    # ---- 真实评价 + 案例分享 ----
    js = anon.get("/api/providers/%d/extras" % clinic).json()
    check("0 条评价不显示评分", js["ugc"]["enabled"] and js["ugc"]["rating"] is None and js["ugc"]["reviews"] == [], js["ugc"])
    def form(fields, n=0):
        files = [("photos", ("p%d.jpg" % i, b.getvalue(), "image/jpeg")) for i in range(n)]
        return {"data": fields, "files": files or None}
    rv = {"stars": "5", "body": "翻译很耐心，等待时间短，环境干净。", "item": "示例项目"}
    r = other.post("/api/providers/%d/reviews" % clinic, headers=H, **form(rv, 1))
    check("未到店不能评价", r.status_code == 403, r.text)
    r = anon.post("/api/providers/%d/reviews" % clinic, headers=H, **form(rv, 1))
    check("未登录不能评价", r.status_code == 401, r.text)
    # 到店核实方式一：在本店扫过旅韩积分到店码
    with psycopg.connect(dsn) as pc:
        oid = pc.execute("SELECT id FROM c_users WHERE nickname='测试路人'").fetchone()[0]
        mid = pc.execute("INSERT INTO tp_merchants(slug,name,area,link,active) VALUES (%s,'测试诊所商户','江南',%s,TRUE) RETURNING id",
                         ("c%d" % rnd, "/shops/p/%d" % clinic)).fetchone()[0]
        pc.execute("INSERT INTO tp_scans(user_id,merchant_id,day) VALUES (%s,%s,current_date)", (oid, mid))
    check("到店后可写", other.get("/api/providers/%d/ugc" % clinic).json()["can_write"] is True)
    r = other.post("/api/providers/%d/reviews" % clinic, headers=H, **form(rv, 1))
    check("医疗机构评价不能带照片", r.status_code == 400 and "照片" in r.text, r.text)
    r = other.post("/api/providers/%d/reviews" % clinic, headers=H, **form(dict(rv, body="保证效果，100%有效，韩国最好"), 0))
    check("评价写效果承诺被拒", r.status_code == 400, r.text)
    r = other.post("/api/providers/%d/reviews" % clinic, headers=H, **form(rv, 0))
    check("医疗机构：已到店顾客提交服务评价（待审）", r.status_code == 200, r.text)
    rid = r.json()["id"]
    check("待审评价不公开", anon.get("/api/providers/%d/ugc" % clinic).json()["reviews"] == [])
    lst = adm.get("/api/admin/shop-reviews?status=pending&kind=provider").json()["items"]
    check("后台评价审核能看到（含店名）", any(x["id"] == rid and x["shop_name"] == "测试皮肤科（测试库）" for x in lst), lst[:1])
    adm.post("/api/admin/shop-reviews/%d" % rid, json={"action": "approve"}, headers=H)
    u = anon.get("/api/providers/%d/ugc" % clinic).json()
    check("医疗机构：只展示服务评价（无照片、无项目）", u["service_only"] and not u["cases_enabled"] and len(u["reviews"]) == 1 and u["reviews"][0]["photos"] == [] and u["reviews"][0]["item"] == "" and u["reviews"][0]["verified"] == "已核实到店", u["reviews"])
    check("评分与条数", u["rating"] == {"count": 1, "avg": 5.0}, u["rating"])
    hub = anon.get("/api/medical/hub").json()
    check("医院卡显示评分", hub["clinics"][0]["rating"] == {"count": 1, "avg": 5.0}, hub["clinics"][0].get("rating"))
    cs = {"item": "示例项目", "body": "从预约到到店都有中文翻译，服务员很耐心，整体流程顺利，下次还会再来。", "consent": "1"}
    r = other.post("/api/providers/%d/cases" % clinic, headers=H, **form(cs, 1))
    check("医疗机构不开放案例分享", r.status_code == 403, r.text)
    # 饭店：照片评价 + 案例分享保持不变
    with psycopg.connect(dsn) as pc:
        fm = pc.execute("INSERT INTO tp_merchants(slug,name,area,link,active) VALUES (%s,'测试饭店商户','明洞',%s,TRUE) RETURNING id",
                        ("f%d" % rnd, "/shops/p/%d" % food)).fetchone()[0]
        pc.execute("INSERT INTO tp_scans(user_id,merchant_id,day) VALUES (%s,%s,current_date) ON CONFLICT DO NOTHING", (oid, fm))
    r = other.post("/api/providers/%d/reviews" % food, headers=H, **form(dict(rv, body="酱蟹很新鲜，中文菜单方便，服务员热情。"), 7))
    check("评价最多 6 张照片", r.status_code == 400, r.text)
    r = other.post("/api/providers/%d/reviews" % food, headers=H, **form(dict(rv, body="酱蟹很新鲜，中文菜单方便，服务员热情。", item="示例·五花肉"), 2))
    check("饭店：带照片评价", r.status_code == 200, r.text)
    adm.post("/api/admin/shop-reviews/%d" % r.json()["id"], json={"action": "approve"}, headers=H)
    u = anon.get("/api/providers/%d/ugc" % food).json()
    check("饭店评价公开 + 2 张照片 + 项目", len(u["reviews"]) == 1 and len(u["reviews"][0]["photos"]) == 2 and u["reviews"][0]["item"] == "示例·五花肉" and u["reviews"][0]["author"].endswith("**"), u["reviews"])
    check("评价照片可访问", anon.get(u["reviews"][0]["photos"][0]).status_code == 200)
    check("案例必须同意公开", other.post("/api/providers/%d/cases" % food, headers=H, **form(dict(cs, consent=""), 1)).status_code == 400)
    check("不接受对比拼图模板", other.post("/api/providers/%d/cases" % food, headers=H, **form(dict(cs, layout="compare"), 1)).status_code == 400)
    check("未到店不能分享案例", owner.post("/api/providers/%d/cases" % food, headers=H, **form(cs, 1)).status_code == 403)
    r = other.post("/api/providers/%d/cases" % food, headers=H, **form(cs, 3))
    check("饭店：提交案例（待审）", r.status_code == 200, r.text)
    cid = r.json()["id"]
    check("待审案例不公开", anon.get("/api/providers/%d/ugc" % food).json()["cases"] == [])
    cl = adm.get("/api/admin/provider-cases?status=pending").json()
    check("后台案例审核列表", cl["pending"] == 1 and cl["items"][0]["id"] == cid and len(cl["items"][0]["photos"]) == 3, cl)
    check("非管理员不能审核案例", other.post("/api/admin/provider-cases/%d" % cid, json={"action": "approve"}, headers=H).status_code in (401, 403))
    adm.post("/api/admin/provider-cases/%d" % cid, json={"action": "approve"}, headers=H)
    u = anon.get("/api/providers/%d/ugc" % food).json()
    check("审核后案例公开（含项目）", len(u["cases"]) == 1 and u["cases"][0]["item"] == "示例项目" and len(u["cases"][0]["photos"]) == 3 and u["cases_enabled"], u["cases"])
    os.environ["HIDE_PROVIDER_UGC"] = "true"
    check("应急开关可整体隐藏评价案例", anon.get("/api/providers/%d/ugc" % clinic).json()["enabled"] is False)
    os.environ.pop("HIDE_PROVIDER_UGC", None)

    # ---- 预约数据（AI 咨询的 ai_bookings 上线后）：已约数、我的预约、预约到店也可评价 ----
    adm.post("/api/admin/providers/%d/managed" % clinic, json={"managed": True, "note": "测试", "ai_chat_slug": "tclinic"}, headers=H)
    with psycopg.connect(dsn) as pc:
        pc.execute("""CREATE TABLE IF NOT EXISTS ai_sessions(id TEXT PRIMARY KEY, shop TEXT NOT NULL, user_id BIGINT, state JSONB NOT NULL DEFAULT '{}'::jsonb,
                      created_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
        pc.execute("""CREATE TABLE IF NOT EXISTS ai_bookings(id BIGSERIAL PRIMARY KEY, no TEXT UNIQUE NOT NULL, session_id TEXT NOT NULL REFERENCES ai_sessions(id),
                      shop TEXT NOT NULL, slot_at TIMESTAMPTZ NOT NULL, party INT NOT NULL DEFAULT 1, item TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'requested')""")
        pc.execute("INSERT INTO ai_sessions(id,shop,user_id) VALUES ('s1','tclinic',%s)", (uid,))
        pc.execute("INSERT INTO ai_bookings(no,session_id,shop,slot_at,item,status) VALUES ('B1','s1','tclinic',now()-interval '1 day','示例项目','arrived'),"
                   "('B2','s1','tclinic',now()+interval '2 day','示例项目','confirmed'),('B3','s1','tclinic',now()+interval '3 day','','cancelled')")
        # 待确认不计入已约；挂在其他用户会话上，避免影响店主「我的预约」分栏
        pc.execute("INSERT INTO ai_sessions(id,shop,user_id) VALUES ('s0','tclinic',%s)", (oid,))
        pc.execute("INSERT INTO ai_bookings(no,session_id,shop,slot_at,item,status) VALUES ('B0','s0','tclinic',now()+interval '4 day','','requested')")
        clinic2 = pc.execute("""INSERT INTO c_providers(category,name,area,services,price,hours,contact_enc,status,user_id,reviewed_at,ai_chat_slug)
                                VALUES ('clinic','测试皮肤科乙（测试库）','明洞','测试','','10:00-19:00',%s,'approved',%s,now(),'tclinic2') RETURNING id""",
                             (b"x", uid)).fetchone()[0]
        month2 = SP.month_str(t)
        pc.execute("INSERT INTO c_provider_prices(provider_id,kind,item,orig_krw,promo_krw,valid_month,note) VALUES (%s,'discount','测试项目乙',60000,50000,%s,'')",
                   (clinic2, month2))
        pc.execute("INSERT INTO ai_sessions(id,shop,user_id) VALUES ('s2','tclinic2',%s)", (oid,))
        pc.execute("INSERT INTO ai_bookings(no,session_id,shop,slot_at,item,status) VALUES ('C1','s2','tclinic2',now()-interval '1 day','示例项目','arrived'),"
                   "('C2','s2','tclinic2',now()+interval '1 day','示例项目','confirmed'),('C3','s2','tclinic2',now()+interval '2 day','示例项目','confirmed')")
    hub = anon.get("/api/medical/hub").json()
    a = [c for c in hub["clinics"] if c["id"] == clinic][0]
    c2 = [c for c in hub["clinics"] if c["id"] == clinic2][0]
    check("已约真实计数=已确认+已到店（不含取消/待确认）", a["booked_n"] == 2 and a["booked"] is None, a)
    check("不满展示门槛不显示已约", a["booked"] is None and a["booked_n"] < BOOKED_DISPLAY_MIN, a)
    # 再补到满 10 次（8 条 confirmed），写在其他用户会话上，店主「我的预约」仍是原来的 3 条
    with psycopg.connect(dsn) as pc:
        pc.execute("INSERT INTO ai_sessions(id,shop,user_id) VALUES ('s3','tclinic',%s)", (oid,))
        for i in range(8):
            pc.execute("INSERT INTO ai_bookings(no,session_id,shop,slot_at,item,status) VALUES (%s,'s3','tclinic',now()+interval '5 day','示例项目','confirmed')",
                       ("B%02d" % (10 + i),))
    hub = anon.get("/api/medical/hub").json()
    a = [c for c in hub["clinics"] if c["id"] == clinic][0]
    c2 = [c for c in hub["clinics"] if c["id"] == clinic2][0]
    check("满 10 次展示已约", a["booked"] == 10 and a["booked_n"] == 10, a)
    check("乙诊所未满 10 次只保留真实计数", c2["booked"] is None and c2["booked_n"] == 3, c2)
    check("预约最多按真实计数排序", [c["id"] for c in sorted(hub["clinics"], key=lambda x: -x["booked_n"])] == [clinic, clinic2], [c["booked_n"] for c in hub["clinics"]])
    check("价格最低按起步价排序", [c["id"] for c in sorted([x for x in hub["clinics"] if x.get("from_krw")], key=lambda x: x["from_krw"])] == [clinic2, clinic], [(c["id"], c.get("from_krw")) for c in hub["clinics"]])
    mb = owner.get("/api/me/bookings").json()
    check("我的预约三个分栏", mb["ready"] and [len(t["items"]) for t in mb["tabs"]] == [1, 1, 1] and mb["tabs"][0]["items"][0]["shop"] == "测试皮肤科（测试库）", mb)
    check("预约到店后可评价", owner.get("/api/providers/%d/ugc" % clinic).json()["can_write"] is True)
    check("我的预约页 200", anon.get("/me/bookings").status_code == 200 and anon.get("/shops/p/%d/review" % clinic).status_code == 200)
    os.environ.pop("HIDE_MEDICAL_AESTHETIC", None)

    # ---- 过期自动下架 ----
    SP.today_kst = lambda: t + datetime.timedelta(days=2)
    try:
        js = anon.get("/api/providers/%d/extras" % food).json()
        check("活动过期后不再展示", js["activities"] == [], js["activities"])
        check("过期菜单不展示、长期菜单保留", [m["item"] for m in js["menu"]] == ["测试菜品A"], js["menu"])
        lst = anon.get("/api/providers?cat=food").json()["items"]
        me = [x for x in lst if x["id"] == food][0]
        check("过期后列表角标消失", me["has_activity"] is False, me)
        man = owner.get("/api/providers/%d/manage" % food).json()
        st = {a["id"]: a["state"] for a in man["activities"]}
        check("店主后台显示已过期", st.get(aid) == "expired", man["activities"])
    finally:
        SP.today_kst = real_today
    SP.today_kst = lambda: SP.month_end(month) + datetime.timedelta(days=1)
    try:
        os.environ["HIDE_MEDICAL_AESTHETIC"] = "false"
        js = anon.get("/api/providers/%d/extras" % clinic).json()
        check("月份结束后本月折扣自动换成下月", [d["item"] for d in js["discounts"]] == ["测试下月项目"], js["discounts"])
    finally:
        SP.today_kst = real_today
        os.environ.pop("HIDE_MEDICAL_AESTHETIC", None)

    # ---- 下架 / 恢复（不物理删除） ----
    r = owner.post("/api/providers/%d/activities/%d" % (food, aid), json={"action": "hide"}, headers=H)
    check("下架活动", r.status_code == 200 and r.json()["item"]["state"] == "hidden", r.text)
    check("下架后不展示", anon.get("/api/providers/%d/extras" % food).json()["activities"] == [])
    r = owner.post("/api/providers/%d/activities/%d" % (food, aid), json={"action": "show"}, headers=H)
    check("恢复活动", r.status_code == 200 and r.json()["item"]["state"] == "active", r.text)
    r = owner.post("/api/providers/%d/prices/%d" % (food, mid), json={"action": "hide"}, headers=H)
    check("下架菜单条目", r.status_code == 200 and r.json()["item"]["state"] == "hidden", r.text)
    with psycopg.connect(dsn) as pc:
        n = pc.execute("SELECT count(*) FROM c_provider_prices WHERE id=%s", (mid,)).fetchone()[0]
    check("下架不删除数据", n == 1)

    # ---- 店铺信息 ----
    r = owner.post("/api/providers/%d/info" % food, json={"cn_service": "yes", "pay_methods": ["card", "wechat", "bogus"]}, headers=H)
    check("保存中文服务/支付方式", r.status_code == 200 and r.json()["info"]["pay_methods"] == ["card", "wechat"], r.text)
    js = anon.get("/api/providers/%d/extras" % food).json()
    check("店铺页显示支付方式", js["info"]["pay_names"] == ["银行卡/信用卡", "微信支付"] and js["info"]["cn_service"] == "yes", js["info"])

    # ---- 券与积分（关联 tp 商户） ----
    with psycopg.connect(dsn) as pc:
        ex = pc.execute("SELECT id FROM tp_merchants WHERE link=%s ORDER BY id LIMIT 1", ("/shops/p/%d" % food,)).fetchone()
        m = ex[0] if ex else pc.execute("INSERT INTO tp_merchants(slug,name,area,link,active) VALUES (%s,'测试商户','明洞',%s,TRUE) RETURNING id",
                                        ("t%d" % rnd, "/shops/p/%d" % food)).fetchone()[0]
        pc.execute("INSERT INTO tp_offers(merchant_id,title,terms,cost,active) VALUES (%s,'测试券','测试条款',100,TRUE)", (m,))
    js = owner.get("/api/providers/%d/extras" % food).json()
    check("显示本店优惠券与积分", js["linked"] and js["coupons"][0]["title"] == "测试券" and js["points"]["balance"] == 0, js)

    # ---- 代管：管理员代为编辑 + 留痕 + 标记 ----
    r = owner.post("/api/admin/providers/%d/managed" % food, json={"managed": True, "note": "测试授权"}, headers=H)
    check("商家不能自己开代管", r.status_code == 401, r.text)
    r = adm.post("/api/admin/providers/%d/managed" % food, json={"managed": True}, headers=H)
    check("开代管必须写授权说明", r.status_code == 400, r.text)
    r = adm.post("/api/admin/providers/%d/managed" % food, json={"managed": True, "note": "测试：店长站内咨询同意", "ai_chat_slug": "hamcho"}, headers=H)
    check("管理员开启代管 + AI 入口", r.status_code == 200 and r.json()["managed_by"] == "platform" and r.json()["ai_chat_slug"] == "hamcho", r.text)
    r = adm.post("/api/providers/%d/activities" % food, json=dict(body, title="测试代管活动"), headers=H)
    check("管理员代发活动", r.status_code == 200, r.text)
    js = anon.get("/api/providers/%d/extras" % food).json()
    check("店铺页显示代管标记", js["managed_by"] == "platform" and "代为维护" in js["managed_label"], js.get("managed_label"))
    check("主按钮进 AI 咨询", js["cta"]["href"] == "/ai/hamcho" and js["cta"]["label"] == "咨询/预约", js["cta"])
    check("怎么走：站内路线 + 地图", js["directions"]["route"].startswith("/?tab=sub&to=") and "map.naver.com" in js["directions"]["naver"], js["directions"])
    au = owner.get("/api/providers/%d/audit" % food).json()["items"]
    kinds = [(x["actor_kind"], x["action"]) for x in au]
    check("修改记录区分商家与管理员", ("admin", "activity_create") in kinds and ("merchant", "activity_create") in kinds and ("admin", "managed_on") in kinds, kinds[:8])
    check("非店主看不到修改记录", other.get("/api/providers/%d/audit" % food).status_code == 403)
    man = owner.get("/api/providers/%d/manage" % food).json()
    check("店主后台看到代管状态但看不到内部备注", man["managed_by"] == "platform" and man["managed_note"] == "" and len(man["audit"]) >= 3, man.get("managed_note"))
    r = adm.post("/api/admin/providers/%d/managed" % food, json={"managed": False, "ai_chat_slug": ""}, headers=H)
    js = anon.get("/api/providers/%d/extras" % food).json()
    check("关闭代管后回到站内咨询", js["managed_by"] == "" and js["cta"]["kind"] == "consult", js["cta"])

    # ---- 医生团队 ----
    os.environ["HIDE_MEDICAL_AESTHETIC"] = "true"
    check("医美隐藏时医生页 404", anon.get("/api/providers/%d/doctors" % clinic).status_code == 404)
    os.environ["HIDE_MEDICAL_AESTHETIC"] = "false"
    js = anon.get("/api/providers/%d/doctors" % clinic).json()
    check("医生列表空状态", js.get("items") == [] and "面诊" in js.get("note", ""), js)
    dd = {"name": "金测试", "title": "院长 · 整形外科专科医生", "specialties": "埋线提升、皮肤诊疗", "bio": "测试履历", "consent_note": "测试：院方同意展示"}
    check("非店主不能加医生", other.post("/api/providers/%d/doctors" % clinic, json=dd, headers=H).status_code == 403)
    check("没写授权说明被拒", owner.post("/api/providers/%d/doctors" % clinic, json=dict(dd, consent_note=""), headers=H).status_code == 400)
    check("最高级说法被拒", owner.post("/api/providers/%d/doctors" % clinic, json=dict(dd, bio="韩国最好的医生"), headers=H).status_code == 400)
    r = owner.post("/api/providers/%d/doctors" % clinic, json=dd, headers=H)
    check("店主添加医生", r.status_code == 200 and r.json()["item"]["specialties"] == ["埋线提升", "皮肤诊疗"], r.text)
    d1 = r.json()["item"]["id"]
    r = adm.post("/api/providers/%d/doctors" % clinic, json=dict(dd, name="李测试", title="医生"), headers=H)
    check("管理员代加医生", r.status_code == 200, r.text)
    d2 = r.json()["item"]["id"]
    r = owner.post("/api/providers/%d/doctors/%d/photo" % (clinic, d1), files={"photo": ("a.jpg", b.getvalue(), "image/jpeg")}, headers=H)
    check("上传医生照片", r.status_code == 200, r.text)
    js = anon.get("/api/providers/%d/extras" % clinic).json()
    check("首页头像行数据", [d["name"] for d in js["doctors"]] == ["金测试", "李测试"] and js["doctors"][0]["photo"].startswith("/api/provider-doctor-photo/") and js["doctors_url"].endswith("/doctors"), js["doctors"])
    check("公开数据不含授权备注", "consent_note" not in js["doctors"][0], js["doctors"][0])
    check("医生照片可访问", anon.get(js["doctors"][0]["photo"]).status_code == 200)
    owner.post("/api/providers/%d/doctors/%d" % (clinic, d2), json={"action": "up"}, headers=H)
    check("调整顺序", [d["name"] for d in anon.get("/api/providers/%d/doctors" % clinic).json()["items"]] == ["李测试", "金测试"])
    owner.post("/api/providers/%d/doctors/%d" % (clinic, d2), json={"action": "hide"}, headers=H)
    check("隐藏医生后不展示", [d["name"] for d in anon.get("/api/providers/%d/doctors" % clinic).json()["items"]] == ["金测试"])
    au = [x["action"] for x in owner.get("/api/providers/%d/audit" % clinic).json()["items"]]
    check("医生修改留痕", {"doctor_create", "doctor_photo", "doctor_order", "doctor_hide"} <= set(au), au[:10])
    for path in ("/shops/p/%d/doctors" % clinic, "/shops/p/%d/doctors/%d" % (clinic, d1)):
        check("%s 200" % path, anon.get(path).status_code == 200)
    os.environ.pop("HIDE_MEDICAL_AESTHETIC", None)

    # ---- 页面 ----
    for path in ("/shops/p/%d" % food, "/shops/p/%d/manage" % food):
        r = anon.get(path)
        check("%s 200" % path, r.status_code == 200, r.status_code)
    page = anon.get("/shops/p/%d" % food).text
    check("详情页含新区块脚本", "本月活动" in page and "shop-v2.css" in page and "/extras" in page)
    print("%d passed, %d failed" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
