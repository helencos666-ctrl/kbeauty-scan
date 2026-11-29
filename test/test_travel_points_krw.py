"""旅行币积分 · 到店按金额抵扣 + 月度结算：python test/test_travel_points_krw.py
本机无密码测试 Postgres（127.0.0.1:54329），独立测试库；不连生产库，不打印连接串或密钥。"""
import os, sys, random, secrets, datetime, re
from pathlib import Path

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
ok = fail = 0


def check(name, cond, info=""):
    global ok, fail
    if cond:
        ok += 1; print("PASS", name)
    else:
        fail += 1; print("FAIL", name, str(info)[:400])


def main():
    dbname = "lvhan_tp_krw_v1"
    dsn = "postgresql://postgres@127.0.0.1:54329/" + dbname
    try:
        import psycopg
        a = psycopg.connect("postgresql://postgres@127.0.0.1:54329/postgres", connect_timeout=3); a.autocommit = True
        a.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid<>pg_backend_pid()", (dbname,))
        a.execute("DROP DATABASE IF EXISTS " + dbname); a.execute("CREATE DATABASE " + dbname); a.close()
    except Exception as e:
        print("SKIP: no local postgres (%s)" % str(e)[:80]); return 0
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import community as C
    import travel_points as TP
    saved = {k: os.environ.get(k) for k in ("DATABASE_URL", "COOKIE_INSECURE", "ADMIN_PASSWORD", "TP_SIGNING_KEY")}
    os.environ.update({"DATABASE_URL": dsn, "COOKIE_INSECURE": "1", "ADMIN_PASSWORD": "test-admin-pw-1234"})
    os.environ.pop("TP_SIGNING_KEY", None)
    C._schema_ready = False; C._psycopg = None; TP._key_cache = None
    app = FastAPI(); app.include_router(C.router)
    rnd = random.randint(100000, 999999); ipn = [20]

    def client(dev=True):
        ipn[0] += 1
        c = TestClient(app)
        c.headers.update({"X-LH": "1", "CF-Connecting-IP": "198.51.100.%d" % ipn[0]})
        if dev:
            c.headers["X-LH-Dev"] = secrets.token_hex(16)
        return c

    def register(c, tag):
        r = c.post("/api/community/register", json={"account": "k%s%d@example.com" % (tag, rnd), "password": "Passw0rd!xyz", "nickname": "抵扣" + tag, "agree": True})
        assert r.status_code == 200, r.text
        uid = c.get("/api/community/me").json()["user"]["id"]
        with C.db() as conn:
            C.q(conn, "UPDATE c_users SET created_at=now() - interval '30 days' WHERE id=%s", (uid,))
        return uid

    def grant(uid, n, key):
        with C.db() as conn:
            TP.post_entry(conn, uid, "admin_adjust", n, counter="sys:adjust", idem="adj:" + key, note="测试")

    def idem():
        return "k" + secrets.token_hex(8)

    try:
        adm = client(False)
        adm.post("/api/admin/login", json={"password": "test-admin-pw-1234"})
        mid = adm.post("/api/admin/tp/merchant", json={"slug": "shop-a", "name": "测试A店", "pin": "246810", "active": True, "reason": "本地测试"}).json()["id"]
        mid2 = adm.post("/api/admin/tp/merchant", json={"slug": "shop-b", "name": "测试B店", "pin": "135790", "active": True, "amount_redeem": True, "reason": "本地测试"}).json()["id"]
        r = adm.post("/api/admin/tp/merchant", json={"slug": "shop-a", "name": "测试A店", "active": True, "amount_redeem": True, "per_tx_cap": 600000, "reason": "超上限"})
        check("单笔上限超范围被拒", r.status_code == 400, r.text)

        u = client(); uid = register(u, "u")
        check("0 积分不能生成付款码", u.post("/api/tp/pay-token").status_code == 400)
        grant(uid, 70000, "u1")
        ms = client(False)
        r = ms.post("/api/tp/merchant/login", json={"m": "shop-a", "pin": "246810", "staff": "김민수<script>"})
        check("店员登录（带店员名）", r.status_code == 200, r.text)
        me = ms.get("/api/tp/merchant/me").json()
        check("店员名已清洗记录", me["staff"] == "김민수script" and me["amount_redeem"] is False, me)

        t = u.post("/api/tp/pay-token").json()
        check("生成付款码", len(t["code"]) == 8 and t["qr"].startswith("data:image/svg+xml;base64,") and t["expires_in"] == 120, t.get("code"))
        r = ms.post("/api/tp/merchant/pay/preview", json={"code": t["code"]})
        check("未开通抵扣的店不能用", r.status_code == 403, r.text)
        adm.post("/api/admin/tp/merchant", json={"slug": "shop-a", "name": "测试A店", "active": True, "amount_redeem": True, "per_tx_cap": 50000, "daily_cap_krw": 100000, "reason": "商家同意（测试）"})
        r = ms.post("/api/tp/merchant/pay/preview", json={"code": t["code"]})
        check("预览：顾客打码、最多可抵=min(余额,单笔)", r.status_code == 200 and r.json()["max_amount"] == 50000 and "＊" in r.json()["customer"], r.text)
        anon = client(False)
        check("未登录店员不能抵扣", anon.post("/api/tp/merchant/pay", json={"code": t["code"], "amount": 100, "idempotency_key": idem()}).status_code == 401)
        check("普通用户不能调抵扣接口", u.post("/api/tp/merchant/pay", json={"code": t["code"], "amount": 100, "idempotency_key": idem()}).status_code == 401)
        check("超过单笔上限被拒", ms.post("/api/tp/merchant/pay", json={"code": t["code"], "amount": 50001, "idempotency_key": idem()}).status_code == 400)
        check("金额为负被拒", ms.post("/api/tp/merchant/pay", json={"code": t["code"], "amount": -5, "idempotency_key": idem()}).status_code == 400)
        check("金额非整数被拒", ms.post("/api/tp/merchant/pay", json={"code": t["code"], "amount": "1e3", "idempotency_key": idem()}).status_code == 400)
        k1 = idem()
        r = ms.post("/api/tp/merchant/pay", json={"code": t["code"], "amount": "10,000", "idempotency_key": k1})
        check("抵扣 ₩10,000 成功", r.status_code == 200 and r.json()["amount"] == 10000, r.text)
        pid1 = r.json()["payment_id"]
        check("余额扣 10000", u.get("/api/tp/me").json()["balance"] == 60000)
        r = ms.post("/api/tp/merchant/pay", json={"code": t["code"], "amount": 10000, "idempotency_key": k1})
        check("重复提交不重复扣", r.status_code == 200 and r.json().get("already") and u.get("/api/tp/me").json()["balance"] == 60000, r.text)
        r = ms.post("/api/tp/merchant/pay", json={"code": t["code"], "amount": 100, "idempotency_key": idem()})
        check("付款码只能用一次", r.status_code == 404, r.text)
        st = u.get("/api/tp/pay-token/%d" % t["id"]).json()
        check("用户端看到抵扣结果", st["status"] == "used" and st["amount"] == 10000 and st["merchant"] == "测试A店" and st["balance"] == 60000, st)
        u2 = client(); uid2 = register(u2, "u2")
        check("别人查不到我的付款码", u2.get("/api/tp/pay-token/%d" % t["id"]).status_code == 404)
        p = u.get("/api/tp/me").json()
        check("用户抵扣记录", p["payments"][0]["amount"] == 10000 and p["pay_merchants"] == ["测试A店", "测试B店"] or set(p["pay_merchants"]) == {"测试A店", "测试B店"}, p["payments"][:1])
        check("抵扣不计入每日获得", p["earned_today"] == 0, p["earned_today"])
        with C.db() as conn:
            row = C.q(conn, "SELECT * FROM c_points_ledger WHERE kind='merchant_pay' AND user_id=%s", (uid,), one=True)
            pay = C.q(conn, "SELECT * FROM tp_payments WHERE id=%s", (pid1,), one=True)
        check("流水记商家/店员/金额", row["points"] == -10000 and row["counter_account"] == "sys:merchant_pay:%d" % mid and "测试A店" in row["note"] and "김민수" in (row["actor"] or ""), row)
        check("付款记录记店员会话与月份", pay["staff_name"] == "김민수script" and pay["session_id"] and pay["month"].day == 1, pay)

        # 新码作废旧码、过期
        t1 = u.post("/api/tp/pay-token").json(); t2 = u.post("/api/tp/pay-token").json()
        check("生成新码后旧码作废", ms.post("/api/tp/merchant/pay/preview", json={"code": t1["code"]}).status_code == 404)
        with C.db() as conn:
            C.q(conn, "UPDATE tp_pay_tokens SET expires_at=now() - interval '1 second' WHERE id=%s", (t2["id"],))
        check("过期付款码被拒", ms.post("/api/tp/merchant/pay", json={"code": t2["code"], "amount": 100, "idempotency_key": idem()}).status_code == 404)
        check("乱码付款码被拒", ms.post("/api/tp/merchant/pay/preview", json={"code": "' or 1=1"}).status_code == 400)
        # 余额不足
        grant(uid2, 3000, "u2")
        t3 = u2.post("/api/tp/pay-token").json()
        r = ms.post("/api/tp/merchant/pay", json={"code": t3["code"], "amount": 3001, "idempotency_key": idem()})
        check("超过余额被拒", r.status_code == 400 and "不足" in r.text, r.text)
        r = ms.post("/api/tp/merchant/pay", json={"code": t3["code"], "amount": 3000, "idempotency_key": idem()})
        check("刚好用完余额", r.status_code == 200 and u2.get("/api/tp/me").json()["balance"] == 0, r.text)
        # 商家每日上限 100000：已用 13000，再 50000 + 50000 → 第二笔超
        tA = u.post("/api/tp/pay-token").json()
        r = ms.post("/api/tp/merchant/pay", json={"code": tA["code"], "amount": 50000, "idempotency_key": idem()})
        check("再抵 50000", r.status_code == 200, r.text)
        u3 = client(); uid3 = register(u3, "u3"); grant(uid3, 60000, "u3")
        tB = u3.post("/api/tp/pay-token").json()
        r = ms.post("/api/tp/merchant/pay/preview", json={"code": tB["code"]})
        check("预览按本店每日剩余额度给上限", r.json()["max_amount"] == 100000 - 63000, r.text)
        r = ms.post("/api/tp/merchant/pay", json={"code": tB["code"], "amount": 40000, "idempotency_key": idem()})
        check("超过本店每日上限被拒", r.status_code == 400 and "额度" in r.text, r.text)
        # 冻结用户
        adm.post("/api/admin/tp/freeze", json={"user_id": uid3, "frozen": True, "reason": "测试冻结"})
        check("冻结用户不能生成付款码", u3.post("/api/tp/pay-token").status_code == 403)
        r = ms.post("/api/tp/merchant/pay", json={"code": tB["code"], "amount": 100, "idempotency_key": idem()})
        check("冻结用户已生成的码也不能抵扣", r.status_code == 403, r.text)
        adm.post("/api/admin/tp/freeze", json={"user_id": uid3, "frozen": False, "reason": "测试解冻"})

        # 撤销
        mb = client(False); mb.post("/api/tp/merchant/login", json={"m": "shop-b", "pin": "135790", "staff": "B店员"})
        check("别家店不能撤销", mb.post("/api/tp/merchant/pay/%d/void" % pid1, json={"reason": "试试"}).status_code == 404)
        check("撤销需原因", ms.post("/api/tp/merchant/pay/%d/void" % pid1, json={}).status_code == 400)
        b0 = u.get("/api/tp/me").json()["balance"]
        r = ms.post("/api/tp/merchant/pay/%d/void" % pid1, json={"reason": "金额输错"})
        check("10 分钟内撤销成功", r.status_code == 200, r.text)
        pu = u.get("/api/tp/me").json()
        check("撤销退回积分且不计入每日获得", pu["balance"] == b0 + 10000 and pu["earned_today"] == 0, (pu["balance"], pu["earned_today"]))
        check("不能重复撤销", ms.post("/api/tp/merchant/pay/%d/void" % pid1, json={"reason": "再来"}).status_code == 400)
        pid_old = r and None
        with C.db() as conn:
            pid_old = C.q(conn, "SELECT id FROM tp_payments WHERE status='done' AND merchant_id=%s ORDER BY id LIMIT 1", (mid,), one=True)["id"]
            C.q(conn, "UPDATE tp_payments SET created_at=now() - interval '11 minutes' WHERE id=%s", (pid_old,))
        r = ms.post("/api/tp/merchant/pay/%d/void" % pid_old, json={"reason": "太晚了"})
        check("超过 10 分钟不能撤销", r.status_code == 400 and "10 分钟" in r.text, r.text)
        s = ms.get("/api/tp/merchant/pay/summary").json()
        check("商家看到本月合计（撤销不计）", s["total_krw"] == 53000 and s["count"] == 2 and s["void_count"] == 1 and not s["settled"], s)
        check("商家明细里顾客打码", all("＊" in x["customer"] for x in s["items"]), s["items"][:1])
        check("商家只能看本店", mb.get("/api/tp/merchant/pay/summary").json()["total_krw"] == 0)

        # 结算
        cur = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).date().replace(day=1)
        last = (cur - datetime.timedelta(days=1)).replace(day=1)
        check("普通用户不能看结算", u.get("/api/admin/tp/settlements").status_code == 401)
        r = adm.get("/api/admin/tp/settlements").json()
        rowA = [x for x in r["merchants"] if x["merchant_id"] == mid][0]
        check("后台本月应付", rowA["total_krw"] == 53000 and r["grand_total_krw"] == 53000, r)
        r = adm.post("/api/admin/tp/settlements", json={"merchant_id": mid, "month": cur.strftime("%Y-%m"), "settled_on": str(cur)})
        check("当月不能标记结算", r.status_code == 400, r.text)
        with C.db() as conn:   # 造一笔上个月的抵扣（测试库）
            C.q(conn, """INSERT INTO tp_payments(user_id,merchant_id,staff_name,amount,status,month,created_at)
                         VALUES (%s,%s,'老店员',7000,'done',%s,%s)""", (uid, mid, last, datetime.datetime.combine(last, datetime.time(12), tzinfo=datetime.timezone.utc)))
        csvr = adm.get("/api/admin/tp/settlements.csv?month=" + last.strftime("%Y-%m"))
        check("CSV 导出", csvr.status_code == 200 and "text/csv" in csvr.headers["content-type"] and "7000" in csvr.text and "合计" in csvr.text and csvr.text.startswith("\ufeff"), csvr.text[:200])
        check("CSV 不含手机号邮箱", "@example.com" not in csvr.text)
        it = adm.get("/api/admin/tp/settlements/%d?month=%s" % (mid, last.strftime("%Y-%m"))).json()
        check("后台明细", len(it["items"]) == 1 and it["summary"]["total_krw"] == 7000, it)
        r = adm.post("/api/admin/tp/settlements", json={"merchant_id": mid, "month": last.strftime("%Y-%m"), "settled_on": str(cur), "note": "银行转账"})
        check("标记上月已结算", r.status_code == 200 and r.json()["total_krw"] == 7000, r.text)
        check("不能重复结算", adm.post("/api/admin/tp/settlements", json={"merchant_id": mid, "month": last.strftime("%Y-%m"), "settled_on": str(cur)}).status_code == 400)
        s2 = ms.get("/api/tp/merchant/pay/summary?month=" + last.strftime("%Y-%m")).json()
        check("商家看到已结算", s2["settled"] and s2["settled_on"] == str(cur) and s2["total_krw"] == 7000, s2)
        ov = adm.get("/api/admin/tp/overview").json()
        acts = [x["action"] for x in ov["log"]]
        check("撤销与结算写入后台日志", "pay_void" in acts and "settle" in acts, acts)
        check("对账平衡", ov["reconcile"]["balanced"] and ov["reconcile"]["negative_users"] == 0, ov["reconcile"])
        check("用户仍无转让/提现/购买接口", all(u.post(x, json={"amount": 1}).status_code in (404, 405) for x in ("/api/tp/transfer", "/api/tp/cashout", "/api/tp/buy", "/api/tp/withdraw")))

        # 页面
        for path, word, title in (("/tp/scan", "到店打卡", "到店打卡 · 旅行币积分"), ("/tp/merchant", "积分抵扣", "商家店员页 · 旅行币积分"),
                                  ("/points/rules", "1 积分 = 1 韩元", "旅行币积分规则"), ("/admin/tp", "月度结算", "旅行币积分后台"), ("/points", "到店抵扣", "旅行币积分")):
            h = anon.get(path)
            t = re.search(r"<title>([^<]*)</title>", h.text)
            check(path + " 200 + 标题", h.status_code == 200 and word in h.text and t and title in t.group(1) and "noindex" in h.text, (h.status_code, t and t.group(1)))
        rules = Path(ROOT, "static/tp-rules.html").read_text(encoding="utf-8")
        check("规则页含中韩英三语说明", "1포인트를 1원" in rules and "1 point = ₩1" in rules and "运营方" in rules)
        for rel in ("static/points.html", "static/tp-rules.html", "static/tp-merchant.html", "static/tp-admin.html", "static/tp-scan.html"):
            txt = Path(ROOT, rel).read_text(encoding="utf-8")
            vis = re.sub(r"<script.*?</script>|<[^>]+>", " ", txt, flags=re.S)
            for w in ("旅行币积分", "人民币", "货币", "代币"):
                vis = vis.replace(w, "")
            check("无「币/coin」称呼 " + rel, not re.search(r"币|coin", vis, re.I), re.findall(r".{6}(?:币|coin).{4}", vis, re.I)[:3])
    finally:
        C._schema_ready = False
        for k, v in saved.items():
            if v is None: os.environ.pop(k, None)
            else: os.environ[k] = v
    print("%d passed, %d failed" % (ok, fail))
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
