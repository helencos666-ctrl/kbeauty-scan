"""韩国皮肤科专区开关 SKIN_SECTION_ENABLED：默认关闭，关闭时专区入口和页面都不对外。

python test/test_skin_section_flag.py
使用本机 Postgres 临时测试库（店铺都带「测试」字样，不写线上）。
"""
import io, os, re, sys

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


def read(*p):
    return open(os.path.join(ROOT, *p), encoding="utf-8").read()


def static_checks():
    os.environ.pop("SKIN_SECTION_ENABLED", None)
    import feature_flags as F
    check("默认值为关闭", F.SKIN_SECTION_ENABLED_DEFAULT is False and F.skin_section_enabled() is False)
    check("public_flags 带 skin_section=false", F.public_flags().get("skin_section") is False)
    shops = read("static", "shops.html")
    check("商家页皮肤科入口用 skin-section 标记包住", re.search(r"<!-- feature:skin-section -->[^<]*<a[^>]*data-cat=\"clinic\".*?<!-- /feature:skin-section -->", shops, re.S))
    os.environ["HIDE_MEDICAL_AESTHETIC"] = "false"   # 即使医美/皮肤科分类不隐藏，专区开关关闭也要去掉入口
    out = F.apply_public_html_flags(shops, "shops.html")
    check("开关关闭：商家页不含皮肤科入口", 'data-cat="clinic"' not in out and "cat=clinic" not in out)
    os.environ["SKIN_SECTION_ENABLED"] = "true"
    out2 = F.apply_public_html_flags(shops, "shops.html")
    check("开关打开：商家页出现皮肤科入口", 'data-cat="clinic"' in out2 and "<b>皮肤科</b>" in out2)
    os.environ.pop("SKIN_SECTION_ENABLED", None)
    os.environ.pop("HIDE_MEDICAL_AESTHETIC", None)
    js = read("static", "shops.js")
    check("shops.js 关闭时把 clinic 当隐藏分类", "skin_section === false" in js and "hiddenList" in js)
    check("shops.js 不再显示「医美」", "医美" not in js)
    prov = read("static", "provider.html")
    check("店铺页默认方案 D", "var DEFAULT_STYLE = 'd'" in prov)
    check("店铺页不出现「问 AI」", "问 AI" not in prov and "问问怎么走" in prov)
    check("医生团队区块受开关控制", "disc && x && x.skin_section" in prov)
    check("店家管理页医生卡片受开关控制", "D.skin_section" in read("static", "provider-manage.html"))
    for rel in (("static", "shops.html"), ("static", "partner.html"), ("static", "join-guide.html"), ("seo.py",)):
        txt = read(*rel)
        # 违规词检测列表里保留「医美中介」等关键词，那不是对外显示的文字
        vis = re.sub(r"EXCLUDED = \[.*?\]|COMMERCIAL_WORDS = \[.*?\]", "", txt, flags=re.S)
        check("%s 无对外「医美」字样" % "/".join(rel), "医美" not in vis)
    import community  # noqa: F401  先导入 community，避免循环导入
    import providers as P
    check("分类名改为皮肤科", P.CATS["clinic"][0] == "皮肤科")


def db_checks():
    dsn = os.environ.get("LVHAN_TEST_DATABASE_URL_SKIN", "postgresql://postgres@127.0.0.1:54329/lvhan_skin_flag_v1")
    dbname = dsn.rsplit("/", 1)[-1]
    try:
        import psycopg
        a = psycopg.connect("postgresql://postgres@127.0.0.1:54329/postgres", connect_timeout=3)
        a.autocommit = True
        a.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid<>pg_backend_pid()", (dbname,))
        a.execute("DROP DATABASE IF EXISTS " + dbname)
        a.execute("CREATE DATABASE " + dbname)
        a.close()
    except Exception as e:  # noqa: BLE001
        print("SKIP db checks: no local postgres (%s)" % str(e)[:80])
        return
    os.environ["DATABASE_URL"] = dsn
    os.environ["COOKIE_INSECURE"] = "1"
    os.environ["ADMIN_PASSWORD"] = "test-admin-pw-skin"
    os.environ["HIDE_MEDICAL_AESTHETIC"] = "false"
    os.environ.pop("SKIN_SECTION_ENABLED", None)
    from fastapi.testclient import TestClient
    import community as C
    C._schema_ready = False
    C._psycopg = None
    from app import app
    cl = TestClient(app)
    with C.db() as conn:
        uid = C.q(conn, "INSERT INTO c_users(nickname, email, pw_hash) VALUES ('测试店主','skin-flag@example.com','x') RETURNING id", one=True)["id"]
        clinic = C.q(conn, """INSERT INTO c_providers(category,name,area,address,services,price,hours,contact_enc,status,user_id,reviewed_at)
                  VALUES ('clinic','测试皮肤科','江南','测试地址','测试','','',%s,'approved',%s,now()) RETURNING id""", (b"x", uid), one=True)["id"]
    for path in ("/medical", "/me/bookings", "/api/me/bookings", "/shops/p/%d/doctors" % clinic, "/api/providers/%d/doctors" % clinic):
        r = cl.get(path)
        check("开关关闭：%s 返回 404" % path, r.status_code == 404, r.status_code)
    js = cl.get("/api/medical/hub").json()
    check("开关关闭：专区接口不开放", js.get("unavailable") is True, js)
    js = cl.get("/api/providers/%d/extras" % clinic).json()
    check("开关关闭：店铺 extras 不带医生数据", js.get("skin_section") is False and js.get("doctors") == [] and not js.get("doctors_url"), js)
    page = cl.get("/shops").text
    check("开关关闭：/shops 页面无皮肤科入口", 'data-cat="clinic"' not in page)
    check("开关关闭：页面 LH_FLAGS 带 skin_section=false", '"skin_section": false' in page)
    os.environ["SKIN_SECTION_ENABLED"] = "true"
    check("开关打开：/medical 200", cl.get("/medical").status_code == 200)
    check("开关打开：医生页 200", cl.get("/shops/p/%d/doctors" % clinic).status_code == 200)
    check("开关打开：/shops 出现皮肤科入口", 'data-cat="clinic"' in cl.get("/shops").text)
    os.environ.pop("SKIN_SECTION_ENABLED", None)
    os.environ.pop("HIDE_MEDICAL_AESTHETIC", None)


def main():
    static_checks()
    db_checks()
    print("%d passed, %d failed" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
