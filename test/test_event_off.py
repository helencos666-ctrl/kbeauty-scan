"""电影大奖活动已取消并删除：python test/test_event_off.py
- 用户侧入口全部消失，老链接是 200 的「活动已结束」页
- 活动专属数据一次性删除（旧表整表删、补录审计和补录邀请删、活动资讯帖软删除），用户和普通邀请不动
- 普通邀请（注册即绑定、同设备只计一个）和管理员补录接口仍可用
没有本机 Postgres 时只跑静态检查。"""
import json, os, random, sys
from pathlib import Path

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
ok = fail = 0


def check(name, cond, info=""):
    global ok, fail
    if cond:
        ok += 1; print("PASS", name)
    else:
        fail += 1; print("FAIL", name, str(info)[:400])


def rd(*p):
    return Path(ROOT).joinpath(*p).read_text(encoding="utf-8")


def static_checks():
    check("活动页/申请/二维码/后台文件都已删除", not Path(ROOT, "static", "event-gma.html").exists() and "claim" not in rd("event_gma.py") and "qr" not in rd("event_gma.py").lower())
    served = ""
    for f in ("static/opening-promos.json", "static/events.json", "official_daily.json", "static/me.html", "static/admin.html", "static/index.html",
              "static/festival.html", "static/opening.html", "static/invite.html", "static/event-ended.html", "static/ref.js", "static/pwa.js", "static/sw.js", "static/promo.html"):
        served += rd(*f.split("/"))
    for w in ("电影大奖", "电影节", "入场名额", "seoul-movie", "event/gma", "event-gma", "Movie Awards", "myGma"):
        check("站点页面/配置里没有「%s」" % w, w not in served, w)
    check("电影大奖信息卡图片已删除", not Path(ROOT, "static", "official-daily", "2026-11-28-seoul-movie-awards.jpg").exists())
    check("咖啡优惠券图片已删除", not Path(ROOT, "static", "food-photos", "beansbins-myeongdong-coupon.jpg").exists())
    check("sitemap 不再列活动页", "/event/seoul-movie-awards" not in rd("seo.py").split("SITEMAP_PATHS = [")[1].split("]")[0])
    ended = rd("static", "event-ended.html")
    check("已结束页：回首页、noindex、不提活动名", "回首页" in ended and "noindex" in ended and "电影" not in ended.replace("🎬", ""))
    check("缓存版本 v103", "lvhan-shell-v103" in rd("static", "sw.js"))


def main():
    static_checks()
    os.environ.setdefault("PUBLIC_BASE_URL", "https://lvhanzhushou.com")
    dsn = os.environ.get("LVHAN_TEST_DATABASE_URL", "postgresql://postgres@127.0.0.1:54329/lvhan_event_off_v1")
    dbname = dsn.rsplit("/", 1)[-1].split("?")[0]
    if not dbname.isidentifier() or not dbname.isascii():
        raise RuntimeError("bad test db name")
    try:
        import psycopg
        a = psycopg.connect("postgresql://postgres@127.0.0.1:54329/postgres", connect_timeout=3)
        a.autocommit = True
        with a.cursor() as cur:
            cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid<>pg_backend_pid()", (dbname,))
            cur.execute("DROP DATABASE IF EXISTS " + dbname)
            cur.execute("CREATE DATABASE " + dbname)
        a.close()
    except Exception as e:
        print("SKIP integration: no local postgres (%s)" % type(e).__name__)
        return 0 if fail == 0 else 1
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import community as C
    os.environ["DATABASE_URL"] = dsn
    os.environ["COOKIE_INSECURE"] = "1"
    os.environ["ADMIN_PASSWORD"] = "test-admin-pw-1234"
    C._schema_ready = False
    C._psycopg = None
    app = FastAPI()
    app.include_router(C.router)
    H = {"X-LH": "1"}
    rnd = random.randint(100000, 999999)
    seq = [0]

    def dev():
        seq[0] += 1
        return "%032x" % (rnd * 1000 + seq[0])

    def reg(nick, inv=None, device=None):
        C._rl.clear()
        cli = TestClient(app)
        cli.headers.update({"X-LH-Dev": device or dev()})
        body = {"account": "%s%d@example.com" % (nick, rnd), "password": "Passw0rd!xyz", "nickname": nick, "agree": True}
        if inv:
            body["inv"] = inv
        r = cli.post("/api/community/register", json=body, headers=H)
        assert r.status_code == 200, r.text
        return cli, r.json(), cli.get("/api/community/me").json()["user"]["id"]

    g = TestClient(app)
    for u in ("/event/seoul-movie-awards", "/event/seoul-movie-awards?inv=ABCDEF"):
        r = g.get(u)
        check("老活动链接 %s：200「活动已结束」页" % u, r.status_code == 200 and "活动已结束" in r.text and "入场名额" not in r.text and "noindex" in r.text, r.status_code)
    for u in ("/api/event/gma/me", "/api/event/gma/qr.png", "/api/admin/event-gma"):
        check("旧接口 %s 已不存在" % u, g.get(u).status_code in (404, 405))

    alice, _, uid_a = reg("alice")
    code = alice.get("/api/ref/me").json()["code"]
    b, jr, ub = reg("bob", inv=code)
    check("普通邀请：注册即绑定仍有效", jr.get("ref") in ("pending", "frozen"), jr)
    d2 = dev()
    reg("twin1", inv=code, device=d2)
    _, jr, _ = reg("twin2", inv=code, device=d2)
    check("同一设备只计一个号仍有效", jr.get("ref") == "excluded", jr)
    _, jr, _ = reg("same", inv=code, device=alice.headers["X-LH-Dev"])
    check("与邀请人同设备仍不计入", jr.get("ref") == "excluded", jr)
    check("普通邀请页 /invite 仍可访问", g.get("/invite").status_code == 200)

    # 模拟线上现状：旧活动表、补录审计、补录邀请、活动资讯帖
    import psycopg
    adm = TestClient(app)
    check("admin login", adm.post("/api/admin/login", json={"password": "test-admin-pw-1234"}, headers=H).status_code == 200)
    lost, _, ulost = reg("lost")
    r = adm.post("/api/admin/referral/backfill", json={"code": code, "invitee": str(ulost), "evidence": "补录测试依据"}, headers=H)
    check("管理员补录接口可用（造一条补录邀请和审计）", r.status_code == 200 and r.json()["outcome"] == "added", r.text)
    from retention import OFFICIAL_NICK
    import purge_movie_event as P
    with psycopg.connect(dsn) as c2:
        c2.execute("CREATE TABLE IF NOT EXISTS c_event_claims (id BIGSERIAL PRIMARY KEY, event TEXT, user_id BIGINT, status TEXT NOT NULL DEFAULT 'pending')")
        c2.execute("INSERT INTO c_event_claims(event,user_id) VALUES ('x',%s)", (uid_a,))
        oid = c2.execute("INSERT INTO c_users(nickname,pw_hash) VALUES (%s,'x') RETURNING id", (OFFICIAL_NICK,)).fetchone()[0]
        pid = c2.execute("INSERT INTO c_posts(user_id,board,title,body) VALUES (%s,'news',%s,'正文') RETURNING id", (oid, P.POST_TITLE)).fetchone()[0]
        other = c2.execute("INSERT INTO c_posts(user_id,board,title,body) VALUES (%s,'news','别的官方帖','正文') RETURNING id", (oid,)).fetchone()[0]
        c2.commit()
        n_users = c2.execute("SELECT count(*) FROM c_users").fetchone()[0]
        n_norm = c2.execute("SELECT count(*) FROM c_ref_invites WHERE flags<>'管理员补录'").fetchone()[0]
        n_flag = c2.execute("SELECT count(*) FROM c_ref_invites WHERE flags='管理员补录'").fetchone()[0]
        n_aud = c2.execute("SELECT count(*) FROM c_ref_backfill").fetchone()[0]
    check("清理前：补录邀请、审计、活动申请都有数据", n_flag >= 1 and n_aud >= 1, (n_flag, n_aud))
    P.purge_once()
    with psycopg.connect(dsn) as c2:
        users = c2.execute("SELECT count(*) FROM c_users").fetchone()[0]
        norm = c2.execute("SELECT count(*) FROM c_ref_invites WHERE flags<>'管理员补录'").fetchone()[0]
        flag = c2.execute("SELECT count(*) FROM c_ref_invites WHERE flags='管理员补录'").fetchone()[0]
        aud = c2.execute("SELECT count(*) FROM c_ref_backfill").fetchone()[0]
        tbl = c2.execute("SELECT to_regclass('public.c_event_claims')").fetchone()[0]
        mark = c2.execute("SELECT detail FROM c_data_purge_log WHERE job=%s", (P.JOB,)).fetchone()
        d1 = c2.execute("SELECT deleted FROM c_posts WHERE id=%s", (pid,)).fetchone()[0]
        d2_ = c2.execute("SELECT deleted FROM c_posts WHERE id=%s", (other,)).fetchone()[0]
    check("清理后：活动申请表已删除", tbl is None, tbl)
    check("清理后：补录审计和补录邀请全部删除", aud == 0 and flag == 0, (aud, flag))
    check("清理后：活动资讯帖被隐藏，其它官方帖不动", d1 is True and d2_ is False, (d1, d2_))
    check("清理后：用户账号一个没少，普通邀请绑定一个没少", users == n_users and norm == n_norm, (users, n_users, norm, n_norm))
    check("清理有记录行（含各表删除行数）", mark and "c_event_claims=1" in mark[0] and "c_ref_backfill=" in mark[0], mark)
    P.purge_once()
    with psycopg.connect(dsn) as c2:
        n = c2.execute("SELECT count(*) FROM c_data_purge_log WHERE job=%s", (P.JOB,)).fetchone()[0]
    check("幂等：再跑不重复", n == 1, n)
    r = adm.post("/api/admin/referral/backfill", json={"code": code, "invitee": str(ulost), "evidence": "清理后补录测试"}, headers=H)
    check("清理后管理员补录接口仍可用", r.status_code == 200, r.text)
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    code = main()
    print("%s passed, %s failed" % (ok, fail))
    sys.exit(code)
