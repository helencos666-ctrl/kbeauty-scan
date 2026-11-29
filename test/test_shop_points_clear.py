"""旅韩积分：平台统一积分清零 + 按店分账。python test/test_shop_points_clear.py

使用本机无密码测试 Postgres（127.0.0.1:54329），每次重建独立测试库；不连生产库，不打印连接串或密钥。
静态检查（无「旅行币」、新图标）即使没有 Postgres 也会跑。
"""
import os, sys, random, json, tempfile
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


def check_static():
    static = Path(ROOT, "static")
    public = []
    for p in static.rglob("*"):
        if p.suffix.lower() not in {".html", ".js", ".css"}:
            continue
        public.append(p)
    hit = []
    for p in public:
        t = p.read_text(encoding="utf-8")
        if "旅行币" in t or "Travel Coin" in t:
            hit.append(str(p.relative_to(ROOT)))
    check("公开静态文件无「旅行币」或 Travel Coin", not hit, hit)
    for name, needle in (
        ("static/points.html", "lvhan-points-256.webp"),
        ("static/me.html", "lvhan-points-256.webp"),
        ("static/tp-rules.html", "lvhan-points-512.webp"),
        ("static/me.html", "我的旅韩积分"),
        ("static/points.html", "各店旅韩积分"),
        ("static/tp-rules.html", "只能在发放该积分的店铺"),
    ):
        t = Path(ROOT, name).read_text(encoding="utf-8")
        check(name + " 含 " + needle, needle in t)
    for size in (128, 256, 512):
        f = Path(ROOT, "static/travel-points/lvhan-points-%d.webp" % size)
        check("图标 webp %d 存在" % size, f.is_file() and f.stat().st_size > 1000, f)


def main():
    check_static()
    dbname = "lvhan_shop_points_v1"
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
        print("SKIP db tests: no local postgres (%s)" % str(e)[:80])
        print("%d passed, %d failed" % (ok, fail))
        return 1 if fail else 0

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import community as C
    import purge_points_clear as PC

    saved = {k: os.environ.get(k) for k in
             ("DATABASE_URL", "COOKIE_INSECURE", "ADMIN_PASSWORD", "UNIFIED_POINTS_ENABLED")}
    os.environ["DATABASE_URL"] = dsn
    os.environ["COOKIE_INSECURE"] = "1"
    os.environ["ADMIN_PASSWORD"] = "test-admin-pw-1234"
    os.environ.pop("UNIFIED_POINTS_ENABLED", None)  # default off
    tmp_bak = tempfile.mkdtemp(prefix="points-clear-test-")
    os.environ["POINTS_CLEAR_BACKUP_DIR"] = tmp_bak
    if "POINTS_CLEAR_BACKUP_DIR" not in saved:
        saved["POINTS_CLEAR_BACKUP_DIR"] = None
    C._schema_ready = False
    C._psycopg = None
    app = FastAPI()
    app.include_router(C.router)
    H = {"X-LH": "1"}
    rnd = random.randint(100000, 999999)

    try:
        cli = TestClient(app)
        r = cli.post("/api/community/register", json={
            "account": "sp%d@example.com" % rnd, "password": "Passw0rd!xyz",
            "nickname": "积分用户", "agree": True
        }, headers=H)
        check("register ok", r.status_code == 200, r.text)
        r = cli.post("/api/points/checkin", json={}, headers=H)
        check("默认关闭时签到不发放", r.status_code == 200 and r.json().get("awarded") == 0, r.text[:300])
        me = cli.get("/api/community/me").json()
        check("对外名称是旅韩积分、余额 0", me.get("user", {}).get("points_name") == "旅韩积分"
              and me["user"].get("points_balance") == 0, me.get("user"))

        # 打开统一积分，人为记一笔，再清零
        os.environ["UNIFIED_POINTS_ENABLED"] = "true"
        with C.db() as conn:
            uid = me["user"]["id"]
            C.q(conn, """INSERT INTO c_points_ledger(user_id,kind,points,day,item_key,note)
                         VALUES (%s,'checkin',42,(timezone('Asia/Seoul', now()))::date,'checkin','测试余额')""",
                (uid,))
            before = C.q(conn, "SELECT COALESCE(SUM(points),0) AS n FROM c_points_ledger WHERE user_id=%s",
                         (uid,), one=True)["n"]
        check("清零前有测试余额", int(before) == 42, before)

        info = PC.run_once(write_files=True)
        check("清零返回汇总", info and info.get("before", {}).get("total_balance") == 42
              and info.get("cleared_users") == 1, info)
        check("清零后总余额为 0", info.get("after", {}).get("total_balance") == 0, info)
        check("备份 summary 已写到本机目录", (PC.backup_dir() / "summary.json").is_file())
        summary = json.loads((PC.backup_dir() / "summary.json").read_text(encoding="utf-8"))
        check("备份不含密钥字段", "sign_key" not in json.dumps(summary) and "pin_hash" not in json.dumps(summary))
        ledger_csv = PC.backup_dir() / "c_points_ledger.csv"
        check("流水备份存在且含测试余额", ledger_csv.is_file() and "42" in ledger_csv.read_text(encoding="utf-8"))
        info2 = PC.run_once(write_files=True)
        check("清零幂等，不重复扣减", info2 and info2.get("job") == PC.JOB, info2)
        with C.db() as conn:
            bal = C.q(conn, "SELECT COALESCE(SUM(points),0) AS n FROM c_points_ledger WHERE user_id=%s",
                      (uid,), one=True)["n"]
            nclear = C.q(conn, "SELECT count(*) AS n FROM c_points_ledger WHERE user_id=%s AND kind=%s",
                         (uid, PC.CLEAR_KIND), one=True)["n"]
        check("清零后余额仍为 0，只一条清零流水", int(bal) == 0 and int(nclear) == 1, (bal, nclear))

        # 关回默认，管理员代录入按店积分
        os.environ.pop("UNIFIED_POINTS_ENABLED", None)
        adm = TestClient(app)
        check("管理员登录", adm.post("/api/admin/login", json={"password": "test-admin-pw-1234"}, headers=H).status_code == 200)
        r = adm.post("/api/admin/tp/merchant", json={
            "slug": "shop-a", "name": "测试皮肤管理店", "area": "明洞", "active": True,
            "reason": "测试代录入"
        }, headers=H)
        check("创建测试店", r.status_code == 200, r.text[:300])
        mid = (r.json().get("merchant") or r.json()).get("id") or r.json().get("id")
        if not mid:
            with C.db() as conn:
                mid = C.q(conn, "SELECT id FROM tp_merchants WHERE slug=%s", ("shop-a",), one=True)["id"]
        r = adm.post("/api/admin/tp/shop-issue", json={
            "account": "sp%d@example.com" % rnd, "merchant_id": mid, "points": 1500,
            "months": 6, "note": "测试发放", "idempotency_key": "iss-1500"
        }, headers=H)
        check("管理员代录入 1500", r.status_code == 200 and r.json().get("awarded") == 1500
              and r.json().get("balance") == 1500, r.text[:400])
        r2 = adm.post("/api/admin/tp/shop-issue", json={
            "account": "sp%d@example.com" % rnd, "merchant_id": mid, "points": 1500,
            "months": 6, "note": "测试发放", "idempotency_key": "iss-1500"
        }, headers=H)
        check("代录入幂等", r2.status_code == 200 and r2.json().get("already") is True
              and r2.json().get("awarded") == 0, r2.text[:300])
        tp = cli.get("/api/tp/me").json()
        check("用户总览为按店余额且名称为旅韩积分", tp.get("name") == "旅韩积分" and tp.get("balance") == 1500
              and tp.get("unified_points") is False and tp.get("shop_points"), tp)
        check("按店分账显示店名和余额", tp["shop_points"][0]["balance"] == 1500
              and "测试皮肤管理店" in tp["shop_points"][0]["merchant"], tp["shop_points"])
        check("文案不再写跨店或兑现", "兑现" in (tp.get("disclaimer") or "") and "统一积分" in (tp.get("disclaimer") or ""),
              tp.get("disclaimer"))

        st = adm.get("/api/admin/tp/points-clear-20261129")
        check("管理员可看清零汇总且无密钥", st.status_code == 200 and st.json().get("done") is True
              and "DATABASE" not in st.text and "password" not in st.text.lower(), st.text[:200])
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
    raise SystemExit(main())
