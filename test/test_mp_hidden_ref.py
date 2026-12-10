"""小程序隐藏推荐（mp_auth.apply_ref / inherit_ref / share_ref）。

python test/test_mp_hidden_ref.py
需要本机 Postgres：LVHAN_TEST_DATABASE_URL_HIDREF（默认 postgresql://postgres@127.0.0.1:54329/lvhan_mp_hidref_v1）。
code2session 用假的，不访问微信；不读取任何真实密钥。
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
SH = {"X-LH": "1", "Origin": "http://testserver"}


def main():
    dsn = os.environ.get("LVHAN_TEST_DATABASE_URL_HIDREF", "postgresql://postgres@127.0.0.1:54329/lvhan_mp_hidref_v1")
    admin_dsn = dsn.rsplit("/", 1)[0] + "/postgres"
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
        print("SKIP: no local postgres (%s)" % str(e)[:80])
        return 0
    os.environ["DATABASE_URL"] = dsn
    os.environ["COOKIE_INSECURE"] = "1"
    os.environ.setdefault("ADMIN_PASSWORD", "test-admin-pw-hidref")
    os.environ["WX_MP_SECRET"] = "test-only-not-real"
    from fastapi.testclient import TestClient
    import community as C
    import mp_auth as M
    C._schema_ready = False
    C._psycopg = None
    from app import app

    async def fake_c2s(code):
        # code = "wxcode-<openid>"：每个 openid 代表一个微信
        if not code.startswith("wxcode-"):
            raise M.HTTPException(401, "微信登录已过期")
        return {"openid": "o-" + code[7:], "unionid": ""}
    M.code2session = fake_c2s

    def login(who, ref=None):
        C._rl.clear()
        body = {"code": "wxcode-" + who}
        if ref is not None:
            body["ref"] = ref
        cl = TestClient(app)
        r = cl.post("/api/mp/login", json=body, headers=MP)
        return r, (r.json() if r.status_code == 200 else {})

    def urow(uid):
        with C.db() as conn:
            u = C.q(conn, "SELECT promoter_code, referred_by, ref_via FROM c_users WHERE id=%s", (uid,), one=True)
            inv = C.q(conn, "SELECT inviter_id, status FROM c_ref_invites WHERE invitee_id=%s", (uid,), one=True)
        return u, inv

    # 推荐人 A：微信登录后拿到自己的邀请码（转发时静默带上）
    r, ja = login("A")
    uidA = ja["user"]["id"]
    sa = ja["user"].get("share_ref") or {}
    check("登录返回自己的分享参数 share_ref（邀请码 inv）", sa.get("k") == "inv" and len(sa.get("v") or "") == 6, ja)
    codeA = sa.get("v")
    tokA = ja["token"]
    me = TestClient(app).get("/api/mp/me", headers={"Authorization": "Bearer " + tokA}).json()
    check("/api/mp/me 返回同一个邀请码", (me["user"].get("share_ref") or {}).get("v") == codeA, me)
    with C.db() as conn:
        ic = C.q(conn, "SELECT invite_code FROM c_users WHERE id=%s", (uidA,), one=True)["invite_code"]
    check("邀请码就是网站邀请有奖用的 c_users.invite_code", ic == codeA)

    # 1. 带邀请码的新用户被记录
    r, jb = login("B", {"k": "inv", "v": codeA.lower()})
    uidB = jb["user"]["id"]
    u, inv = urow(uidB)
    check("带邀请码新用户：登录成功且是新账号", r.status_code == 200 and jb.get("is_new") is True, r.text)
    check("带邀请码新用户：referred_by 记为推荐人 A", u["referred_by"] == uidA and u["ref_via"] == "mp_share_inv", u)
    check("带邀请码新用户：邀请有奖关系写入 c_ref_invites（活动开启时）", inv and inv["inviter_id"] == uidA, inv)
    check("响应里不出现推荐人信息（被推荐人看不到码和推荐人）", "referred" not in r.text and codeA not in r.text and "promoter" not in r.text, r.text[:200])

    # 2. 无码不记录（自己搜索进来）
    r, jc = login("C")
    u, inv = urow(jc["user"]["id"])
    check("无码新用户：不记推荐人", r.status_code == 200 and not u["referred_by"] and not u["promoter_code"] and not inv, (u, inv))

    # 3. 老用户再次登录不被改：B 已有推荐人 A，带别人的码再登录
    codeC = jc["user"]["share_ref"]["v"]
    r, jb2 = login("B", {"k": "inv", "v": codeC})
    u, inv = urow(uidB)
    check("老用户再次登录：仍是同一账号", jb2.get("is_new") is False and jb2["user"]["id"] == uidB)
    check("老用户再次登录：推荐人不被改", u["referred_by"] == uidA and inv["inviter_id"] == uidA, (u, inv))
    # C 是没有推荐人的老用户，带码再登录也不补记
    r, jc2 = login("C", {"k": "inv", "v": codeA})
    u, inv = urow(jc["user"]["id"])
    check("无推荐人的老用户再登录带码：也不补记", not u["referred_by"] and not inv, (u, inv))

    # 4. 无效码不影响登录
    for i, bad in enumerate([{"k": "inv", "v": "ZZZZZZ"}, {"k": "inv", "v": "bad!!"}, {"k": "pc", "v": "NOPE99"},
                             {"k": "xx", "v": "ABCDEF"}, "inv=ABCDEF", {"k": "inv", "v": None}, ["x"]]):
        r, jx = login("BAD%d" % i, bad)
        u, inv = urow(jx["user"]["id"]) if jx else ({}, None)
        check("无效码 %r：登录成功且不记推荐人" % (bad,), r.status_code == 200 and jx.get("is_new") and not u.get("referred_by")
              and not u.get("promoter_code") and not inv, (r.status_code, r.text[:200]))

    # 5. 推广员：A 成为推广员 → share_ref 变成推广码；带推广码的新用户记 promoter_code
    with C.db() as conn:
        C.q(conn, "INSERT INTO c_promoters(code,name,user_id,active) VALUES ('TPC888','测试推广员',%s,TRUE)", (uidA,))
    r, ja2 = login("A")
    check("推广员转发：share_ref 带推广码 pc", ja2["user"].get("share_ref") == {"k": "pc", "v": "TPC888"}, ja2)
    r, jp = login("P", {"k": "pc", "v": "tpc888"})
    u, inv = urow(jp["user"]["id"])
    check("带推广码新用户：promoter_code=TPC888，referred_by=推广员本人", u["promoter_code"] == "TPC888" and u["referred_by"] == uidA, u)
    with C.db() as conn:
        C.q(conn, "INSERT INTO c_promoters(code,name,active) VALUES ('OFF777','停用码',FALSE)")
    r, jo = login("PO", {"k": "pc", "v": "OFF777"})
    u, _ = urow(jo["user"]["id"])
    check("停用的推广码：忽略，登录照常", r.status_code == 200 and not u["promoter_code"] and not u["referred_by"], u)

    # 6. 自邀不计（apply_ref 直接调用：用自己的码）
    with C.db() as conn:
        out = M.apply_ref(conn, None, jc["user"]["id"], ("inv", codeC))
        u = C.q(conn, "SELECT referred_by FROM c_users WHERE id=%s", (jc["user"]["id"],), one=True)
    check("自己的邀请码推荐自己：不计", out == "self" and not u["referred_by"], out)

    # 7. 绑定继承：网站账号 S 没有推荐人，微信临时账号 W 由 A 推荐 → 绑定后 S 记 A
    s1 = TestClient(app)
    r = s1.post("/api/community/register", json={"account": "hidref-s@example.com", "password": "Passw0rd!hs", "nickname": "网站用户S", "agree": True}, headers=SH)
    check("网站注册 S", r.status_code == 200, r.text)
    with C.db() as conn:
        uidS = C.q(conn, "SELECT id FROM c_users WHERE email='hidref-s@example.com'", one=True)["id"]
    r, jw = login("W", {"k": "pc", "v": "TPC888"})
    C._rl.clear()
    r = TestClient(app).post("/api/mp/bind", json={"account": "hidref-s@example.com", "password": "Passw0rd!hs"},
                             headers=dict(MP, Authorization="Bearer " + jw["token"]))
    u, _ = urow(uidS)
    check("绑定：网站账号无推荐人 → 继承微信账号的推荐人", r.status_code == 200 and u["promoter_code"] == "TPC888" and u["referred_by"] == uidA, (r.text[:200], u))

    # 邀请码 + 绑定：邀请记录也转到网站账号
    s1b = TestClient(app)
    s1b.post("/api/community/register", json={"account": "hidref-s2@example.com", "password": "Passw0rd!hs2", "nickname": "网站用户S2", "agree": True}, headers=SH)
    with C.db() as conn:
        uidS2 = C.q(conn, "SELECT id FROM c_users WHERE email='hidref-s2@example.com'", one=True)["id"]
    with C.db() as conn:
        codeC2 = M._share_ref(conn, jc["user"]["id"])["v"]
    r, jw2 = login("W2", {"k": "inv", "v": codeC2})
    C._rl.clear()
    r = TestClient(app).post("/api/mp/bind", json={"account": "hidref-s2@example.com", "password": "Passw0rd!hs2"},
                             headers=dict(MP, Authorization="Bearer " + jw2["token"]))
    u, inv = urow(uidS2)
    check("绑定（邀请码）：referred_by 与邀请记录都转到网站账号", r.status_code == 200 and u["referred_by"] == jc["user"]["id"]
          and inv and inv["inviter_id"] == jc["user"]["id"], (u, inv))

    # 网站账号已有推荐人（注册时填了推广码）→ 保留
    with C.db() as conn:
        C.q(conn, "INSERT INTO c_promoters(code,name,active) VALUES ('SITE01','网站推广员',TRUE)")
    C._promo_cache["t"] = 0
    s2 = TestClient(app)
    r = s2.post("/api/community/register", json={"account": "hidref-t@example.com", "password": "Passw0rd!ht", "nickname": "网站用户T",
                                                  "agree": True, "promoter": "SITE01"}, headers=SH)
    with C.db() as conn:
        uidT = C.q(conn, "SELECT id FROM c_users WHERE email='hidref-t@example.com'", one=True)["id"]
    check("网站注册 T 带推广码 SITE01", r.status_code == 200 and urow(uidT)[0]["promoter_code"] == "SITE01", r.text[:200])
    r, jw3 = login("W3", {"k": "inv", "v": codeC2})
    C._rl.clear()
    r = TestClient(app).post("/api/mp/bind", json={"account": "hidref-t@example.com", "password": "Passw0rd!ht"},
                             headers=dict(MP, Authorization="Bearer " + jw3["token"]))
    u, inv = urow(uidT)
    check("绑定：网站账号已有推荐人 → 保留，不覆盖", r.status_code == 200 and u["promoter_code"] == "SITE01" and not u["referred_by"] and not inv, (u, inv))

    # 绑定时推荐人就是网站账号自己 → 不带（自邀不计）
    s3 = TestClient(app)
    s3.post("/api/community/register", json={"account": "hidref-self@example.com", "password": "Passw0rd!hz", "nickname": "自邀", "agree": True}, headers=SH)
    with C.db() as conn:
        uidZ = C.q(conn, "SELECT id FROM c_users WHERE email='hidref-self@example.com'", one=True)["id"]
        codeZ = M._share_ref(conn, uidZ)["v"]
    r, jw4 = login("W4", {"k": "inv", "v": codeZ})
    check("网站账号 Z 的码带来的微信账号：先记 Z", urow(jw4["user"]["id"])[0]["referred_by"] == uidZ)
    C._rl.clear()
    r = TestClient(app).post("/api/mp/bind", json={"account": "hidref-self@example.com", "password": "Passw0rd!hz"},
                             headers=dict(MP, Authorization="Bearer " + jw4["token"]))
    u, inv = urow(uidZ)
    check("绑定到推荐人自己的网站账号：自邀不计", r.status_code == 200 and not u["referred_by"] and not inv, (r.text[:200], u, inv))

    # 8. 后台用户列表能看到推荐人
    adm = TestClient(app)
    r = adm.post("/api/admin/login", json={"password": os.environ["ADMIN_PASSWORD"]}, headers=SH)
    if r.status_code == 200:
        lst = adm.get("/api/admin/users", headers=SH).json().get("users", [])
        row = next((x for x in lst if x["id"] == uidB), None)
        check("后台用户列表显示推荐人", row and row.get("referrer") and "（" in row["referrer"], row)
    else:
        print("SKIP admin list (admin login %s)" % r.status_code)

    os.environ.pop("WX_MP_SECRET", None)
    print("%d passed, %d failed" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
