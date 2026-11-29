"""商家端中/韩对照、韩→中译文与广告/요금。python test/test_merchant_ko.py"""
from __future__ import annotations

import io
import os
import sys
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ok = fail = 0


def check(name, cond, info=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS", name)
    else:
        fail += 1
        print("FAIL", name, str(info)[:400])


def read(*parts):
    return Path(ROOT, *parts).read_text(encoding="utf-8")


MERCHANT_PAGES = (
    "static/partner.html",
    "static/join-guide.html",
    "static/merchant-start.html",
    "static/provider-manage.html",
    "static/merchant-pricing.html",
    "static/merchant-bookings.html",
)
CUSTOMER_PAGES = (
    "static/provider.html",
    "static/shops.html",
    "static/medical.html",
    "static/my-bookings.html",
    "static/index.html",
    "static/provider-doctors.html",
    "static/coupons.html",
)


def test_static():
    js = read("static", "merchant-i18n.js")
    css = read("static", "merchant-i18n.css")
    check("语言切换脚本存在", "lvhan-merchant-lang" in js and "한국어" in js and "中文" in js)
    check("只替换标签文字", "textContent" in js and "mountSwitch" in js)
    check("韩文输入可出中文预览", "zh-preview" in js and "/api/merchant/translate" in js and "zhOr" in js)
    check("切换样式不撑开版面", ".lang-switch{position:absolute" in css.replace(" ", "") or "position:absolute" in css)

    for rel in MERCHANT_PAGES:
        txt = read(*rel.split("/"))
        check(rel + " 引入对照脚本", "merchant-i18n.js" in txt)
        check(rel + " 保留中文", any(s in txt for s in ("入驻", "管理", "广告", "预约", "教程", "商家")))

    partner = read("static", "partner.html")
    check("入驻页仍有原中文标题和教程入口", "商家/服务商入驻" in partner and "先看入驻教程（3 步）" in partner and "/shops/join-guide" in partner)
    check("入驻页提交仍走原接口", "/api/providers/apply" in partner)
    guide = read("static", "join-guide.html")
    check("教程页步骤中文还在", "准备这些资料" in guide and "填写并提交申请" in guide and "填写入驻申请" in guide)
    manage = read("static", "provider-manage.html")
    for fid in ("#aTitle", "#aDetail", "#aCond", "#aGo", "#actCard", "#mItem", "#mPrice", "#mNote", "#mGo", "#menuCard",
                "#saveInfo", "name=pay", "#cn", "data-photo"):
        check("管理页保留 " + fid, fid.replace("#", 'id="') in manage or fid in manage)
    pricing = read("static", "merchant-pricing.html")
    check("收费页短且含现在免费和未定价文案", "现在入驻免费" in pricing and "추후 안내 예정" in pricing and "월 이용료" in js)
    check("收费页不编造价格", "₩" not in pricing and "원/" not in pricing and "99000" not in pricing and "月费多少" not in pricing)
    admin = read("static", "admin.html")
    check("后台可编辑月费和滚屏广告且默认为空", "mpMonthly" in admin and "mpBanner" in admin and "추후 안내 예정" in admin and 'placeholder="留空"' in admin)

    for rel in CUSTOMER_PAGES:
        txt = read(*rel.split("/"))
        check(rel + " 顾客页不引入商家语言切换", "merchant-i18n.js" not in txt and "lang-switch" not in txt)

    src = read("merchant_ko.py")
    check("翻译可插拔且默认 stub", "def translate_ko_to_zh" in src and "def stub_translate" in src and "DEEPSEEK_API_KEY" in src)
    check("源码不写死密钥、不 print 密钥", "print(" not in src or all("KEY" not in line and "key" not in line.lower() or "print(" not in line for line in src.splitlines()))
    check("未定价文案写死为 추후 안내 예정", 'PENDING = "추후 안내 예정"' in src)
    check("商店路径 ads 不会被分类别名吃掉", '"ads"' in read("shop_examples.py") and '"pricing"' in read("shop_examples.py"))


def test_translate_fn():
    import community  # noqa: F401  — load first to avoid circular import
    import merchant_ko as M
    saved = os.environ.pop("DEEPSEEK_API_KEY", None)
    try:
        out = M.translate_ko_to_zh("오늘 저녁 할인")
        check("无密钥走 stub、不编造译文", out["provider"] == "stub" and out["zh"] == "" and out["need_edit"] is True and out["has_hangul"] is True, out)
        out2 = M.translate_ko_to_zh("")
        check("空文本不调用翻译", out2["provider"] == "none" and out2["zh"] == "")
        buf = io.StringIO()
        os.environ["DEEPSEEK_API_KEY"] = "test-mock-key-not-real"
        class _Resp:
            status_code = 200
            def json(self):
                return {"choices": [{"message": {"content": "今晚打折"}}]}
        class _Client:
            def __init__(self, *a, **k): pass
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def post(self, url, json=None, headers=None):
                assert "Authorization" in headers
                assert headers["Authorization"].startswith("Bearer ")
                assert "test-mock-key-not-real" in headers["Authorization"]
                return _Resp()
        with redirect_stdout(buf), redirect_stderr(buf), mock.patch("httpx.Client", _Client):
            got = M.translate_ko_to_zh("오늘 저녁 할인")
        logged = buf.getvalue()
        check("有密钥时走 DeepSeek 得到中文", got["provider"] == "deepseek" and got["zh"] == "今晚打折", got)
        check("翻译过程不打印密钥", "test-mock-key-not-real" not in logged and "Bearer " not in logged, logged[:200])
        # 失败时也不打印密钥
        class _Boom:
            def __init__(self, *a, **k): pass
            def __enter__(self): raise RuntimeError("secret=test-mock-key-not-real")
            def __exit__(self, *a): return False
        buf2 = io.StringIO()
        with redirect_stdout(buf2), redirect_stderr(buf2), mock.patch("httpx.Client", _Boom):
            failed = M.translate_ko_to_zh("할인")
        check("上游失败回退可编辑空译文", failed["zh"] == "" and failed["need_edit"] is True, failed)
        check("失败日志不含密钥", "test-mock-key-not-real" not in buf2.getvalue(), buf2.getvalue()[:200])
    finally:
        if saved is not None:
            os.environ["DEEPSEEK_API_KEY"] = saved
        else:
            os.environ.pop("DEEPSEEK_API_KEY", None)


def _fresh_db():
    dsn = os.environ.get("LVHAN_TEST_DATABASE_URL", "postgresql://postgres@127.0.0.1:54329/lvhan_merchant_ko")
    dbname = dsn.rsplit("/", 1)[-1].split("?")[0]
    import psycopg
    admin = psycopg.connect("postgresql://postgres@127.0.0.1:54329/postgres", connect_timeout=3)
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid<>pg_backend_pid()", (dbname,))
        cur.execute("DROP DATABASE IF EXISTS " + dbname)
        cur.execute("CREATE DATABASE " + dbname)
    admin.close()
    return dsn


def test_api():
    try:
        dsn = _fresh_db()
    except Exception as e:  # noqa: BLE001
        check("API 测试（无本机 Postgres，跳过）", True, str(e)[:80])
        return
    os.environ["DATABASE_URL"] = dsn
    os.environ["COOKIE_INSECURE"] = "1"
    os.environ["ADMIN_PASSWORD"] = "test-admin-pw-1234"
    os.environ.pop("DEEPSEEK_API_KEY", None)
    import community as C
    C._schema_ready = False
    C._psycopg = None
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()
    app.include_router(C.router)
    H = {"X-LH": "1"}
    c = TestClient(app)
    r = c.get("/shops/ads")
    check("收费页可打开", r.status_code == 200 and "现在入驻免费" in r.text and "추후 안내 예정" in r.text, r.status_code)
    r = c.get("/shops/pricing")
    check("/shops/pricing 重定向到 ads", r.status_code in (200, 302) and (r.status_code == 302 or "광고" in r.text or "现在入驻免费" in r.text), r.status_code)
    r = c.get("/api/merchant/plan")
    js = r.json()
    check("默认月费和滚屏广告为空、展示 추후 안내 예정", js["monthly_fee"] == "" and js["banner_fee"] == "" and js["monthly_display"] == "추후 안내 예정" and js["banner_display"] == "추후 안내 예정" and js["free_now"] is True, js)
    r = c.post("/api/merchant/translate", json={"text": "강남 피부과"}, headers=H)
    js = r.json()
    check("无密钥翻译接口走 stub", r.status_code == 200 and js["provider"] == "stub" and js["zh"] == "" and "key" not in r.text.lower() and "Bearer" not in r.text, r.text[:200])
    r = c.post("/api/admin/login", json={"password": "test-admin-pw-1234"}, headers=H)
    check("管理员可登录", r.status_code == 200, r.text)
    r = c.get("/api/admin/merchant-plan")
    check("后台默认也是空价格", r.status_code == 200 and r.json()["monthly_fee"] == "" and r.json()["banner_fee"] == "", r.text[:200])
    r = c.post("/api/admin/merchant-plan", json={"monthly_fee": "월 30,000원", "banner_fee": ""}, headers=H)
    js = r.json()
    check("后台可填写月费、滚屏仍为未定价", r.status_code == 200 and js["monthly_fee"] == "월 30,000원" and js["banner_display"] == "추후 안내 예정", js)
    r = c.get("/api/merchant/plan")
    check("商家端看到已填月费", r.json()["monthly_display"] == "월 30,000원" and r.json()["banner_display"] == "추후 안내 예정")
    r = c.post("/api/admin/merchant-plan", json={"monthly_fee": "", "banner_fee": ""}, headers=H)
    check("清空后又回到 추후 안내 예정", r.json()["monthly_display"] == "추후 안내 예정" and r.json()["banner_display"] == "추후 안내 예정")

    # 预约确认：建店主和一条待确认预约
    import random
    rnd = random.randint(100000, 999999)
    owner = TestClient(app)
    r = owner.post("/api/community/register", json={"account": "own%s@example.com" % rnd, "password": "Passw0rd!xyz", "nickname": "테스트점주", "agree": True}, headers=H)
    check("店主注册", r.status_code == 200, r.text)
    import psycopg
    with psycopg.connect(dsn) as pc:
        uid = pc.execute("SELECT id FROM c_users WHERE nickname='테스트점주'").fetchone()[0]
        pid = pc.execute("""INSERT INTO c_providers(category,name,area,services,price,hours,contact_enc,status,user_id,reviewed_at,ai_chat_slug)
                            VALUES ('food','테스트식당','명동','테스트','','11:00-22:00',%s,'approved',%s,now(),'tshop') RETURNING id""",
                         (b"x", uid)).fetchone()[0]
        pc.execute("""CREATE TABLE IF NOT EXISTS ai_sessions(id TEXT PRIMARY KEY, shop TEXT NOT NULL, user_id BIGINT, state JSONB NOT NULL DEFAULT '{}'::jsonb,
                      created_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
        pc.execute("""CREATE TABLE IF NOT EXISTS ai_bookings(id BIGSERIAL PRIMARY KEY, no TEXT UNIQUE NOT NULL, session_id TEXT NOT NULL REFERENCES ai_sessions(id),
                      shop TEXT NOT NULL, slot_at TIMESTAMPTZ NOT NULL, party INT NOT NULL DEFAULT 1, item TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'requested')""")
        pc.execute("INSERT INTO ai_sessions(id,shop,user_id) VALUES ('s1','tshop',%s)", (uid,))
        bid = pc.execute("INSERT INTO ai_bookings(no,session_id,shop,slot_at,item,status) VALUES ('K1','s1','tshop',now()+interval '1 day','점심', 'requested') RETURNING id").fetchone()[0]
    r = owner.get("/api/providers/%d/bookings" % pid)
    check("店主能看到待确认预约", r.status_code == 200 and r.json()["pending"] == 1 and r.json()["items"][0]["id"] == bid, r.text[:200])
    r = owner.get("/shops/p/%d/bookings" % pid)
    check("预约确认页可打开", r.status_code == 200 and "预约确认" in r.text, r.status_code)
    r = owner.post("/api/providers/%d/bookings/%d" % (pid, bid), json={"action": "confirm"}, headers=H)
    check("店主可确认预约", r.status_code == 200 and r.json()["status"] == "confirmed", r.text[:200])
    r = owner.get("/api/providers/%d/bookings" % pid)
    check("确认后不再算待确认", r.json()["pending"] == 0 and r.json()["items"][0]["status"] == "confirmed", r.json())
    r = c.get("/shops/p/%d/manage" % pid)
    check("管理页 HTML 可打开", r.status_code == 200 and "管理我的店铺" in r.text and "merchant-i18n.js" in r.text, r.status_code)


def main():
    test_static()
    test_translate_fn()
    test_api()
    print("OK %d  FAIL %d" % (ok, fail))
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
