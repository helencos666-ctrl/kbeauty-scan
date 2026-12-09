"""小程序微信登录 + 绑定网站账号（mp_auth.py）。

python test/test_mp_auth.py
需要本机 Postgres 测试库：LVHAN_TEST_DATABASE_URL_MPAUTH（默认 postgresql://postgres@127.0.0.1:54329/lvhan_mp_auth_v1）。
code2session 用假的，不访问微信；不需要也不读取真实 AppSecret。
"""
import os, sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

ok = fail = 0


def check(name, cond, info=""):
    global ok, fail
    if cond:
        ok += 1; print("PASS", name)
    else:
        fail += 1; print("FAIL", name, str(info)[:300])


MP = {"X-LH": "1", "Referer": "https://servicewechat.com/wx8945b6772e6cbe0c/7/page-frame.html"}


def static_checks():
    import security as S
    for p in ("/api/mp/login", "/api/mp/bind", "/api/mp/logout", "/api/mp/unbind", "/api/mp/account/delete"):
        check("中间件白名单含 " + p, p in S.MP_ALLOWED_PATHS)
    h = {"x-lh": "1", "referer": MP["Referer"]}
    check("小程序来源放行", S.mp_client_allowed("/api/mp/login", h))
    check("无 X-LH 不放行", not S.mp_client_allowed("/api/mp/login", {"referer": MP["Referer"]}))
    check("外站 Origin 不放行", not S.mp_client_allowed("/api/mp/login", dict(h, origin="https://evil.example")))
    check("外站 Referer 不放行", not S.mp_client_allowed("/api/mp/login", {"x-lh": "1", "referer": "https://evil.example/"}))
    src = open(os.path.join(ROOT, "mp_auth.py"), encoding="utf-8").read()
    check("AppSecret 只从环境变量读取", 'os.environ.get("WX_MP_SECRET")' in src and "secret=" not in src.replace('"secret":', ""))
    check("不保存 session_key", "session_key" not in src.split('"""', 2)[2].replace("session_key 丢弃", "").replace("session_key 不保存", ""))


def db_checks():
    dsn = os.environ.get("LVHAN_TEST_DATABASE_URL_MPAUTH", "postgresql://postgres@127.0.0.1:54329/lvhan_mp_auth_v1")
    admin_dsn = os.environ.get("LVHAN_TEST_ADMIN_DSN", dsn.rsplit("/", 1)[0] + "/postgres")
    dbname = dsn.rsplit("/", 1)[-1].split("?")[0]
    try:
        import psycopg
        a = psycopg.connect(admin_dsn, connect_timeout=3)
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
    os.environ.setdefault("ADMIN_PASSWORD", "test-admin-pw-mpauth")
    os.environ.pop("WX_MP_SECRET", None)
    from fastapi.testclient import TestClient
    import community as C
    import mp_auth as M
    C._schema_ready = False
    C._psycopg = None
    from app import app
    cl = TestClient(app)

    check("未配置 WX_MP_SECRET：status enabled=false", cl.get("/api/mp/login/status").json() == {"enabled": False})
    r = cl.post("/api/mp/login", json={"code": "abcdefgh1234"}, headers=MP)
    check("未配置 WX_MP_SECRET：登录 503 暂未开通", r.status_code == 503 and "暂未开通" in r.text, r.text)

    os.environ["WX_MP_SECRET"] = "test-only-not-real"
    fake = {"abcdefgh0001": {"openid": "o-user-A", "unionid": ""},
            "abcdefgh0002": {"openid": "o-user-A", "unionid": ""},
            "abcdefgh0003": {"openid": "o-user-B", "unionid": "u-B"},
            "abcdefgh0004": {"openid": "o-user-C", "unionid": ""}}

    async def fake_c2s(code):
        if code not in fake:
            raise M.HTTPException(401, "微信登录已过期，请重新打开小程序再试")
        return fake[code]
    M.code2session = fake_c2s

    check("配置后 status enabled=true", cl.get("/api/mp/login/status").json() == {"enabled": True})
    r = cl.post("/api/mp/login", json={"code": "abcdefgh0001"}, headers={"X-LH": "1", "Referer": "https://lvhanzhushou.com/"})
    check("网站来源调用 /api/mp/login 被拒", r.status_code == 403, r.text)
    r = cl.post("/api/mp/login", json={"code": "abcdefgh0001"}, headers={"X-LH": "1", "Referer": "https://evil.example/"})
    check("外站来源调用被中间件拒绝", r.status_code == 403, r.text)
    r = cl.post("/api/mp/login", json={"code": "bad code!"}, headers=MP)
    check("非法 code 400", r.status_code == 400)
    r = cl.post("/api/mp/login", json={"code": "abcdefgh9999"}, headers=MP)
    check("微信拒绝的 code 401", r.status_code == 401)

    r = cl.post("/api/mp/login", json={"code": "abcdefgh0001"}, headers=MP)
    j = r.json()
    check("首次微信登录新建账号", r.status_code == 200 and j.get("is_new") is True and j.get("token") and j["user"]["bound_site"] is False, j)
    check("响应不含 openid", "o-user-A" not in r.text and "openid" not in r.text)
    tokA = j["token"]; uidA = j["user"]["id"]
    r = cl.post("/api/mp/login", json={"code": "abcdefgh0002"}, headers=MP)
    check("同一微信再次登录是同一账号", r.json().get("is_new") is False and r.json()["user"]["id"] == uidA, r.text)

    me = cl.get("/api/mp/me", headers={"Authorization": "Bearer " + tokA}).json()
    check("Bearer token 可访问 /api/mp/me", me.get("user", {}).get("id") == uidA, me)
    cm = cl.get("/api/community/me", headers={"Authorization": "Bearer " + tokA})
    cu = (cm.json() or {}).get("user") if cm.status_code == 200 else None
    check("Bearer token 在网站接口也识别为同一用户", cu is not None and cu.get("nickname") == j["user"]["nickname"], cm.text[:200])
    check("无 token 401", cl.get("/api/mp/me").status_code == 401)
    check("伪造 token 401", cl.get("/api/mp/me", headers={"Authorization": "Bearer " + "x" * 43}).status_code == 401)

    with C.db() as conn:
        row = C.q(conn, "SELECT pw_hash, phone, email, wx_only FROM c_users WHERE id=%s", (uidA,), one=True)
        check("微信新建账号无密码、无手机号邮箱", row["pw_hash"] == "disabled" and not row["phone"] and not row["email"] and row["wx_only"])
        raw = C.q(conn, "SELECT count(*) AS n FROM c_wx_accounts WHERE openid_hash='o-user-A'", one=True)["n"]
        check("库里不存 openid 原值", raw == 0)

    # 网站注册账号
    site = TestClient(app)
    r = site.post("/api/community/register", json={"account": "wxbind@example.com", "password": "Passw0rd!site", "nickname": "网站老用户", "agree": True},
                  headers={"X-LH": "1", "Origin": "http://testserver"})
    check("网站注册成功", r.status_code == 200, r.text)
    with C.db() as conn:
        site_uid = C.q(conn, "SELECT id FROM c_users WHERE email='wxbind@example.com'", one=True)["id"]

    bh = dict(MP, Authorization="Bearer " + tokA)
    r = cl.post("/api/mp/bind", json={"account": "wxbind@example.com", "password": "wrong-password"}, headers=bh)
    check("绑定：密码错 401 统一提示", r.status_code == 401 and "账号或密码不对" in r.text, r.text)
    r = cl.post("/api/mp/bind", json={"account": "wxbind@example.com", "password": "Passw0rd!site"}, headers=MP)
    check("绑定：未微信登录 401", r.status_code == 401, r.text)
    r = cl.post("/api/mp/bind", json={"account": "wxbind@example.com", "password": "Passw0rd!site"},
                headers={"X-LH": "1", "Authorization": "Bearer " + tokA, "Referer": "https://lvhanzhushou.com/"})
    check("绑定：网站来源被拒", r.status_code == 403, r.text)
    r = cl.post("/api/mp/bind", json={"account": "wxbind@example.com", "password": "Passw0rd!site"}, headers=bh)
    j = r.json()
    check("绑定成功，返回网站账号", r.status_code == 200 and j["user"]["id"] == site_uid and j["user"]["bound_site"] is True, j)
    tokS = j["token"]
    check("绑定后旧微信临时 token 失效", cl.get("/api/mp/me", headers={"Authorization": "Bearer " + tokA}).status_code == 401)
    check("新 token 是网站账号", cl.get("/api/mp/me", headers={"Authorization": "Bearer " + tokS}).json()["user"]["id"] == site_uid)
    r = cl.post("/api/mp/login", json={"code": "abcdefgh0002"}, headers=MP)
    check("绑定后再次微信登录直接进网站账号", r.json()["user"]["id"] == site_uid and r.json()["is_new"] is False, r.text)
    r = site.post("/api/community/login", json={"account": "wxbind@example.com", "password": "Passw0rd!site"}, headers={"X-LH": "1", "Origin": "http://testserver"})
    check("网站账号仍可在网站密码登录", r.status_code == 200, r.text)

    # 另一个微信不能抢绑同一网站账号
    r = cl.post("/api/mp/login", json={"code": "abcdefgh0004"}, headers=MP)
    tokC = r.json()["token"]
    r = cl.post("/api/mp/bind", json={"account": "wxbind@example.com", "password": "Passw0rd!site"}, headers=dict(MP, Authorization="Bearer " + tokC))
    check("网站账号已绑其他微信：409", r.status_code == 409, r.text)

    # unionid：先由 B 登录，库里只存哈希
    r = cl.post("/api/mp/login", json={"code": "abcdefgh0003"}, headers=MP)
    check("带 unionid 的登录正常", r.status_code == 200 and r.json()["is_new"] is True)
    with C.db() as conn:
        n = C.q(conn, "SELECT count(*) AS n FROM c_wx_accounts WHERE unionid_hash IS NOT NULL", one=True)["n"]
        check("unionid 以哈希保存", n == 1)

    # 退出
    r = cl.post("/api/mp/logout", headers=dict(MP, Authorization="Bearer " + tokS))
    check("退出登录 200", r.status_code == 200)
    check("退出后 token 失效", cl.get("/api/mp/me", headers={"Authorization": "Bearer " + tokS}).status_code == 401)

    # 解除绑定：网站账号仍在，微信再登录会新建微信账号
    r = cl.post("/api/mp/login", json={"code": "abcdefgh0002"}, headers=MP)
    tokS2 = r.json()["token"]
    r = cl.post("/api/mp/unbind", headers=dict(MP, Authorization="Bearer " + tokS2), json={})
    check("解除绑定 200", r.status_code == 200, r.text)
    r = cl.post("/api/mp/login", json={"code": "abcdefgh0002"}, headers=MP)
    check("解绑后微信再登录是新的微信账号", r.json()["is_new"] is True and r.json()["user"]["id"] != site_uid, r.text)
    tokA2 = r.json()["token"]; uidA2 = r.json()["user"]["id"]
    r = cl.post("/api/mp/unbind", headers=dict(MP, Authorization="Bearer " + tokA2), json={})
    check("微信账号不能解绑", r.status_code == 400)
    # 注销：微信账号确认即可
    r = cl.post("/api/mp/account/delete", headers=dict(MP, Authorization="Bearer " + tokA2), json={"confirm": "x"})
    check("注销需确认", r.status_code == 400)
    r = cl.post("/api/mp/account/delete", headers=dict(MP, Authorization="Bearer " + tokA2), json={"confirm": "注销"})
    check("微信账号注销成功", r.status_code == 200, r.text)
    with C.db() as conn:
        gone = C.q(conn, "SELECT 1 AS x FROM c_users WHERE id=%s", (uidA2,), one=True) is None
        nolink = C.q(conn, "SELECT count(*) AS n FROM c_wx_accounts WHERE user_id=%s", (uidA2,), one=True)["n"] == 0
    check("注销后账号与微信关联都已删除", gone and nolink)
    check("注销后 token 失效", cl.get("/api/mp/me", headers={"Authorization": "Bearer " + tokA2}).status_code == 401)
    # 已绑定网站账号的注销需要网站密码
    r = cl.post("/api/mp/login", json={"code": "abcdefgh0004"}, headers=MP)
    tokC2 = r.json()["token"]
    r = cl.post("/api/mp/bind", json={"account": "wxbind@example.com", "password": "Passw0rd!site"}, headers=dict(MP, Authorization="Bearer " + tokC2))
    check("另一个微信在原微信解绑后可以绑定", r.status_code == 200, r.text)
    tokS3 = r.json()["token"]
    r = cl.post("/api/mp/account/delete", headers=dict(MP, Authorization="Bearer " + tokS3), json={"confirm": "注销", "password": "wrong"})
    check("网站账号注销：密码错 400", r.status_code == 400)
    check("网站账号仍在", cl.get("/api/mp/me", headers={"Authorization": "Bearer " + tokS3}).status_code == 200)
    os.environ.pop("WX_MP_SECRET", None)


def main():
    static_checks()
    db_checks()
    print("%d passed, %d failed" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
