"""亮点打通（旅韩助手 × 点亮首尔）端到端测试：汇总、拍照打卡、管理员复核、两个小程序共用账号、页面入口、合规字样。
本机无密码测试 Postgres（127.0.0.1:54329），每次重建独立测试库；不连生产库，不访问微信。
python test/test_liangdian_bridge.py
"""
import io
import os
import random
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

ok = fail = 0
BANNED = ["挖矿", "发币", "旅行币", "空投", "区块链", "返利", "多级分销", "1000 亿", "1000亿", "1,000 亿", "总量"]


def check(name, cond, info=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS", name)
    else:
        fail += 1
        print("FAIL", name, str(info)[:400])


def jpeg(color=(200, 30, 60)):
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (64, 48), color).save(b, "JPEG")
    return b.getvalue()


def main():
    dbname = "lvhan_ld_bridge_test"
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
    os.environ["WX_MP_SECRET"] = "test-only-not-real"
    os.environ.pop("LIGHT_SEOUL_MP_APPID", None)
    os.environ.pop("LIGHT_SEOUL_MP_SECRET", None)

    import app as APP
    import community as C
    import mp_auth as M
    from fastapi.testclient import TestClient

    rnd = random.randint(100000, 999999)
    ipn = [40]

    def client():
        ipn[0] += 1
        c = TestClient(APP.app)
        c.headers.update({"X-LH": "1", "CF-Connecting-IP": "198.51.100.%d" % (ipn[0] % 250)})
        return c

    def register(c, tag):
        r = c.post("/api/community/register", json={"account": "br%s%d@example.com" % (tag, rnd), "password": "Passw0rd!xyz",
                                                    "nickname": "旅人" + tag, "agree": True})
        assert r.status_code == 200, r.text
        return c.get("/api/community/me").json()["user"]["id"]

    anon = client()
    check("开关关闭时汇总接口 404", anon.get("/api/liangdian/summary").status_code == 404)
    check("开关关闭时打卡页 404", anon.get("/light-seoul/checkin").status_code == 404)
    r = anon.get("/me")
    check("开关关闭时「我的」页仍正常", r.status_code == 200, r.status_code)
    os.environ["LIGHT_SEOUL_PROTO"] = "true"

    adm = client()
    adm.post("/api/admin/login", json={"password": "test-admin-pw-1234"})
    mid = adm.post("/api/admin/tp/merchant", json={"slug": "demo-myeongdong", "name": "明洞示例咖啡（样板）", "area": "明洞",
                                                   "pin": "246810", "active": True, "reason": "本地样板"}).json()["id"]
    with C.db() as conn:
        C.q(conn, "INSERT INTO ls_offers(merchant_id,title,terms,cost) VALUES (%s,'美式咖啡一杯','到店出示抵扣码',20)", (mid,))
        offer = C.q(conn, "SELECT id FROM ls_offers WHERE merchant_id=%s", (mid,), one=True)["id"]

    s = anon.get("/api/liangdian/summary")
    sj = s.json()
    check("未登录汇总 200 且 logged_in=false", s.status_code == 200 and sj["logged_in"] is False, s.text[:200])
    check("对外口径：首期 10 亿亮点，全部开放给大家领", sj["issue_note"] == "首期 10 亿亮点，全部开放给大家领" and sj["phase"]["total"] == 1_000_000_000, sj)
    check("汇总不暴露内部总盘", "100000000000" not in s.text and "internal" not in s.text, s.text[:300])
    o = anon.get("/api/liangdian/checkin/options").json()
    check("打卡选项：12 个地标 + 韩国城市 + 合作店铺", len(o["landmarks"]) == 12 and "首尔" in o["areas"] and any(m["id"] == mid for m in o["merchants"]), o)

    a = client()
    uid = register(a, "A")
    check("未登录不能打卡", anon.post("/api/liangdian/checkin", files={"image": ("a.jpg", jpeg(), "image/jpeg")},
                                       data={"merchant_id": str(mid), "landmark": "namsan"}).status_code == 401)
    r = a.post("/api/liangdian/checkin", files={"image": ("a.jpg", jpeg(), "image/jpeg")}, data={"merchant_id": "0", "landmark": "namsan"})
    check("不选合作店铺被拒", r.status_code == 400, r.text[:200])
    r = a.post("/api/liangdian/checkin", files={"image": ("a.txt", b"not an image at all, definitely not" * 3, "text/plain")},
               data={"merchant_id": str(mid), "landmark": "namsan"})
    check("非图片被拒", r.status_code == 400, r.text[:200])
    r = a.post("/api/liangdian/checkin", files={"image": ("a.jpg", jpeg(), "image/jpeg")}, data={"merchant_id": str(mid), "landmark": "nowhere"})
    check("不存在的地标被拒", r.status_code == 400, r.text[:200])
    r = a.post("/api/liangdian/checkin", files={"image": ("a.jpg", jpeg(), "image/jpeg")},
               data={"merchant_id": str(mid), "landmark": "namsan", "app": "web"})
    check("地标拍照打卡 +5", r.status_code == 200 and r.json()["points"] == 5 and r.json()["balance"] == 5, r.text[:200])
    ck1 = r.json().get("id")
    r = a.post("/api/liangdian/checkin", files={"image": ("a.jpg", jpeg(), "image/jpeg")}, data={"merchant_id": str(mid), "landmark": "namsan"})
    check("同一地点同一天只能打卡一次", r.status_code == 400 and "已经在这里打过卡" in r.json()["detail"], r.text[:200])
    r = a.post("/api/liangdian/checkin", files={"image": ("a.jpg", jpeg(), "image/jpeg")}, data={"merchant_id": str(mid), "place_name": "广藏市场"})
    check("任意店铺打卡必须选城市", r.status_code == 400, r.text[:200])
    r = a.post("/api/liangdian/checkin", files={"image": ("a.jpg", jpeg(), "image/jpeg")}, data={"merchant_id": str(mid), "place_name": "x", "area": "首尔"})
    check("店名太短被拒", r.status_code == 400, r.text[:200])
    r = a.post("/api/liangdian/checkin", files={"image": ("a.jpg", jpeg(), "image/jpeg")},
               data={"merchant_id": str(mid), "place_name": "广藏市场", "area": "首尔", "app": "lvhan"})
    check("韩国任意店铺拍照打卡 +5", r.status_code == 200 and r.json()["points"] == 5, r.text[:200])
    r = a.post("/api/liangdian/checkin", files={"image": ("a.jpg", jpeg(), "image/jpeg")},
               data={"merchant_id": str(mid), "place_name": " 广藏 市场 ", "area": "首尔"})
    check("同名地点（空格不同）也算同一地点", r.status_code == 400, r.text[:200])
    r = a.post("/api/liangdian/checkin", files={"image": ("a.png", jpeg((10, 200, 10)), "image/jpeg")},
               data={"merchant_id": str(mid), "place_name": "海云台海水浴场", "area": "釜山"})
    check("第 3 次打卡（釜山）成功", r.status_code == 200, r.text[:200])
    r = a.post("/api/liangdian/checkin", files={"image": ("a.jpg", jpeg(), "image/jpeg")},
               data={"merchant_id": str(mid), "place_name": "城山日出峰", "area": "济州"})
    check("每天最多 3 次", r.status_code == 400 and "领满" in r.json()["detail"], r.text[:200])

    lst = a.get("/api/liangdian/checkins").json()["checkins"]
    check("我的打卡记录 3 条", len(lst) == 3, lst)
    ph = a.get(lst[0]["photo"])
    check("本人可看打卡照片（JPEG）", ph.status_code == 200 and ph.content[:2] == b"\xff\xd8", ph.status_code)
    with C.db() as conn:
        raw = bytes(C.q(conn, "SELECT photo FROM ld_checkins WHERE id=%s", (ck1,), one=True)["photo"])
    check("照片已去掉 EXIF", b"Exif" not in raw[:200])
    b = client()
    register(b, "B")
    check("别人看不到我的打卡照片", b.get(lst[0]["photo"]).status_code == 404)
    check("管理员可看打卡照片", adm.get(lst[0]["photo"] + "?size=full").status_code == 200)
    hist = a.get("/api/liangdian/history").json()["history"]
    check("亮点明细显示「拍照打卡」", any(h["label"] == "拍照打卡" and h["points"] == 5 for h in hist), hist[:3])
    sm = a.get("/api/liangdian/summary").json()
    check("汇总：余额 15、今天还能打卡 0 次", sm["logged_in"] and sm["total"] == 15 and sm["checkins_left"] == 0, sm)

    # 点亮 + 抵扣 联动
    r = a.post("/api/light-seoul/tap", json={"merchant_id": mid})
    check("每日点亮 +10", r.status_code == 200 and r.json()["awarded"] == 10, r.text[:200])
    sm = a.get("/api/liangdian/summary").json()
    check("汇总：已点亮、连续 1 天、余额 25", sm["tapped_today"] and sm["streak"] == 1 and sm["total"] == 25, sm)
    check("汇总：首期已领数量增加", sm["phase"]["released"] >= 10, sm["phase"])
    r = a.post("/api/liangdian/redeem", json={"merchant_id": mid, "offer_id": offer, "app": "lvhan", "idempotency_key": "k1"})
    check("用亮点在合作店抵扣，生成抵扣码", r.status_code == 200 and re.fullmatch(r"[A-Z0-9]{8}", str(r.json().get("code") or "")), r.text[:300])
    code = r.json().get("code")
    st = client()
    st.post("/api/tp/merchant/login", json={"m": "demo-myeongdong", "pin": "246810", "staff": "小王"})
    r = st.post("/api/light-seoul/merchant/confirm", json={"code": code})
    check("合作店员工核销抵扣码", r.status_code == 200, r.text[:300])

    # 管理员复核
    check("非管理员看不到复核列表", a.get("/api/admin/liangdian/checkins").status_code in (401, 403))
    al = adm.get("/api/admin/liangdian/checkins").json()
    check("管理员复核列表 3 条、今天 3 次", len(al["checkins"]) == 3 and al["today"] == 3, al.get("today"))
    r = adm.post("/api/admin/liangdian/checkins/%d/revoke" % ck1, json={"reason": ""})
    check("作废必须写原因", r.status_code == 400)
    bal0 = a.get("/api/liangdian/balance").json()["total"]
    r = adm.post("/api/admin/liangdian/checkins/%d/revoke" % ck1, json={"reason": "非现场照片"})
    check("管理员作废打卡并扣回 5", r.status_code == 200 and r.json()["deducted"] == 5, r.text[:200])
    check("余额扣回 5", a.get("/api/liangdian/balance").json()["total"] == bal0 - 5)
    r = adm.post("/api/admin/liangdian/checkins/%d/revoke" % ck1, json={"reason": "非现场照片"})
    check("重复作废不重复扣", r.status_code == 200 and r.json().get("already") is True, r.text[:200])
    check("复核列表可按已作废筛选", len(adm.get("/api/admin/liangdian/checkins?status=revoked").json()["checkins"]) == 1)
    check("作废的打卡在我的记录里显示已作废", any(c["status"] == "revoked" for c in a.get("/api/liangdian/checkins").json()["checkins"]))

    # 页面与入口
    r = anon.get("/light-seoul/checkin")
    check("拍照打卡页可打开（noindex）", r.status_code == 200 and "noindex" in r.headers.get("x-robots-tag", ""), r.status_code)
    r = adm.get("/admin/liangdian-checkins")
    check("管理员复核页可打开", r.status_code == 200 and "拍照打卡复核" in r.text, r.status_code)
    r = anon.get("/light-seoul")
    check("点亮首尔首页有回旅韩助手入口", r.status_code == 200 and 'id="backLvhan"' in r.text and 'href="/"' in r.text)
    check("点亮首尔首页有拍照打卡、合作商家入口", 'href="/light-seoul/checkin"' in r.text and 'id="shopApp"' in r.text)
    check("点亮首尔首页写首期 10 亿", "首期 10 亿亮点，全部开放给大家领" in r.text)
    r = anon.get("/")
    check("旅韩助手首页有点亮首尔入口", r.status_code == 200 and 'id="ldBar"' in r.text and "/api/liangdian/summary" in r.text, r.status_code)
    r = anon.get("/me")
    check("旅韩助手「我的」有点亮首尔 · 亮点入口", r.status_code == 200 and 'id="ldTile"' in r.text, r.status_code)
    check("页面里没有错误转义的脚本结束标签", "<\\/script>" not in r.text)
    r = adm.get("/admin")
    check("管理后台有拍照打卡复核入口", 'href="/admin/liangdian-checkins"' in r.text, r.status_code)

    # 合规字样
    pages = ["/light-seoul", "/light-seoul/checkin", "/light-seoul/wallet", "/light-seoul/shops", "/light-seoul/invite"]
    bad = []
    for pth in pages:
        tx = anon.get(pth).text
        bad += [(pth, w) for w in BANNED if w in tx]
    src = open(os.path.join(ROOT, "static", "light-seoul-checkin.html"), encoding="utf-8").read()
    bad += [("checkin.html", w) for w in BANNED if w in src]
    check("用户页面没有违规字样", not bad, bad)

    # ---------- 小程序：两个小程序共用账号 ----------
    LSAPP = "wxls00000000000000"
    MP_LV = {"X-LH": "1", "Referer": "https://servicewechat.com/wx8945b6772e6cbe0c/12/page-frame.html"}
    MP_LS = {"X-LH": "1", "Referer": "https://servicewechat.com/%s/1/page-frame.html" % LSAPP}
    fake = {"lvcode000001": {"openid": "o-lv-U1", "unionid": "u-same-1"},
            "lscode000001": {"openid": "o-ls-U1", "unionid": "u-same-1"},
            "lvcode000002": {"openid": "o-lv-U2", "unionid": ""},
            "lscode000002": {"openid": "o-ls-U2", "unionid": ""}}
    seen = []

    async def fake_c2s(code, app="lvhan"):
        seen.append(app)
        if code not in fake:
            raise M.HTTPException(401, "微信登录已过期，请重新打开小程序再试")
        return fake[code]
    M.code2session = fake_c2s
    cl = client()
    check("点亮首尔未配置 AppID/Secret：微信登录不开放", cl.get("/api/mp/login/status?app=light_seoul").json() == {"enabled": False})
    r = cl.post("/api/mp/login", json={"code": "lscode000001", "app": "light_seoul"}, headers=MP_LS)
    check("点亮首尔未配置：登录 503", r.status_code == 503, r.text[:200])
    check("旅韩助手微信登录不受影响", cl.get("/api/mp/login/status").json() == {"enabled": True})
    os.environ["LIGHT_SEOUL_MP_APPID"] = LSAPP
    os.environ["LIGHT_SEOUL_MP_SECRET"] = "test-only-not-real-2"
    check("配置后点亮首尔微信登录开放", cl.get("/api/mp/login/status?app=light_seoul").json() == {"enabled": True})
    r1 = cl.post("/api/mp/login", json={"code": "lvcode000001"}, headers=MP_LV)
    check("旅韩助手小程序微信登录", r1.status_code == 200, r1.text[:200])
    r2 = cl.post("/api/mp/login", json={"code": "lscode000001"}, headers=MP_LS)
    check("点亮首尔小程序微信登录（按 Referer 识别）", r2.status_code == 200 and seen[-1] == "light_seoul", (r2.text[:200], seen))
    check("同一 UnionID → 两个小程序同一个账号", r1.json()["user"]["id"] == r2.json()["user"]["id"], (r1.json()["user"], r2.json()["user"]))
    t_lv = {"Authorization": "Bearer " + r1.json()["token"]}
    t_ls = {"Authorization": "Bearer " + r2.json()["token"]}
    bare = TestClient(APP.app)
    bare.headers.update({"CF-Connecting-IP": "198.51.100.201"})
    r = bare.post("/api/light-seoul/tap", json={"merchant_id": mid}, headers=dict(MP_LS, **t_ls))
    check("点亮首尔小程序：每日点亮", r.status_code == 200 and r.json()["awarded"] > 0, r.text[:200])
    r = bare.post("/api/liangdian/checkin", files={"image": ("a.jpg", jpeg(), "image/jpeg")},
                  data={"merchant_id": str(mid), "landmark": "myeongdong", "app": "light_seoul"}, headers=dict(MP_LS, **t_ls))
    check("点亮首尔小程序：拍照打卡（multipart）", r.status_code == 200 and r.json()["points"] == 5, r.text[:200])
    s_lv = bare.get("/api/liangdian/summary", headers=dict(MP_LV, **t_lv)).json()
    s_ls = bare.get("/api/liangdian/summary", headers=dict(MP_LS, **t_ls)).json()
    check("旅韩助手小程序看到同一份亮点", s_lv["logged_in"] and s_lv["total"] == s_ls["total"] == 15, (s_lv.get("total"), s_ls.get("total")))
    r = bare.post("/api/liangdian/redeem", json={"merchant_id": mid, "offer_id": offer, "app": "light_seoul", "idempotency_key": "mp1"},
                  headers=dict(MP_LS, **t_ls))
    check("点亮首尔小程序：合作店抵扣", r.status_code in (200, 400), r.text[:200])
    r = bare.post("/api/liangdian/checkin", files={"image": ("a.jpg", jpeg(), "image/jpeg")},
                  data={"merchant_id": str(mid), "landmark": "bukchon"},
                  headers={"X-LH": "1", "Referer": "https://evil.example/x", "Authorization": t_ls["Authorization"]})
    check("外站来源打卡被拒", r.status_code == 403, r.status_code)

    # 没有 UnionID：用互通码把两个小程序合到一个账号
    q1 = cl.post("/api/mp/login", json={"code": "lvcode000002"}, headers=MP_LV).json()
    q2 = cl.post("/api/mp/login", json={"code": "lscode000002"}, headers=MP_LS).json()
    check("无 UnionID 时两个小程序先是两个账号", q1["user"]["id"] != q2["user"]["id"])
    r = bare.post("/api/mp/link-code", json={}, headers=dict(MP_LV, **{"Authorization": "Bearer " + q1["token"]}))
    check("旅韩助手小程序生成 6 位互通码", r.status_code == 200 and re.fullmatch(r"\d{6}", r.json()["code"]), r.text[:200])
    lc = r.json()["code"]
    r = bare.post("/api/mp/bind", json={"code": lc}, headers=dict(MP_LS, **{"Authorization": "Bearer " + q2["token"]}))
    check("点亮首尔小程序输入互通码 → 同一个账号", r.status_code == 200 and r.json()["user"]["id"] == q1["user"]["id"], r.text[:300])
    nt = r.json().get("token")
    me = bare.get("/api/mp/me", headers=dict(MP_LS, **{"Authorization": "Bearer " + (nt or "")})).json()
    check("互通后点亮首尔用的是旅韩助手账号", me["user"]["id"] == q1["user"]["id"], me)
    r = cl.post("/api/mp/login", json={"code": "lscode000002"}, headers=MP_LS)
    check("再次打开点亮首尔仍是同一账号", r.json()["user"]["id"] == q1["user"]["id"], r.text[:200])
    r = bare.post("/api/mp/bind", json={"code": lc}, headers=dict(MP_LS, **{"Authorization": "Bearer " + q2["token"]}))
    check("互通码只能用一次", r.status_code in (400, 401), r.text[:200])
    r = bare.post("/api/mp/link-code", json={}, headers={"X-LH": "1", "Referer": "https://evil.example/"})
    check("外站不能生成互通码", r.status_code == 403)

    print("RESULT: %d passed, %d failed" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
