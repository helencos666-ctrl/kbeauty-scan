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


def _append_only(C):
    try:
        with C.db() as conn:
            C.q(conn, "UPDATE tp_settle_ledger SET amount=amount+1")
        return False
    except Exception:
        return True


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
    saved = {k: os.environ.get(k) for k in ("DATABASE_URL", "COOKIE_INSECURE", "ADMIN_PASSWORD", "TP_SIGNING_KEY", "UNIFIED_POINTS_ENABLED")}
    os.environ.update({"DATABASE_URL": dsn, "COOKIE_INSECURE": "1", "ADMIN_PASSWORD": "test-admin-pw-1234", "UNIFIED_POINTS_ENABLED": "true"})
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
        mid = adm.post("/api/admin/tp/merchant", json={"slug": "shop-a", "name": "测试A店", "pin": "246810", "active": True, "cashback_pct": 0, "reason": "本地测试"}).json()["id"]
        mid2 = adm.post("/api/admin/tp/merchant", json={"slug": "shop-b", "name": "测试B店", "pin": "135790", "active": True, "amount_redeem": True, "cashback_pct": 0, "reason": "本地测试"}).json()["id"]
        r = adm.post("/api/admin/tp/merchant", json={"slug": "shop-a", "name": "测试A店", "active": True, "amount_redeem": True, "per_tx_cap": 600000, "reason": "超上限"})
        check("单笔上限超范围被拒", r.status_code == 400, r.text)

        r = adm.post("/api/admin/tp/pay-rule", json={"step_krw": 10000, "step_points": 10000, "reason": "测试用宽松规则"})
        check("管理员可改全局满额规则", r.status_code == 200, r.text)
        u = client(); uid = register(u, "u")
        check("0 积分也能生成付款码（结账拿返现）", u.post("/api/tp/pay-token").status_code == 200)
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
        r = ms.post("/api/tp/merchant/pay/preview", json={"code": t["code"], "bill": 1000000})
        check("预览：顾客打码、最多可抵=min(余额,单笔)", r.status_code == 200 and r.json()["max_amount"] == 50000 and "＊" in r.json()["customer"], r.text)
        anon = client(False)
        check("未登录店员不能抵扣", anon.post("/api/tp/merchant/pay", json={"code": t["code"], "bill": 1000000, "amount": 100, "idempotency_key": idem()}).status_code == 401)
        check("普通用户不能调抵扣接口", u.post("/api/tp/merchant/pay", json={"code": t["code"], "bill": 1000000, "amount": 100, "idempotency_key": idem()}).status_code == 401)
        check("超过单笔上限被拒", ms.post("/api/tp/merchant/pay", json={"code": t["code"], "bill": 1000000, "amount": 50001, "idempotency_key": idem()}).status_code == 400)
        check("金额为负被拒", ms.post("/api/tp/merchant/pay", json={"code": t["code"], "bill": 1000000, "amount": -5, "idempotency_key": idem()}).status_code == 400)
        check("金额非整数被拒", ms.post("/api/tp/merchant/pay", json={"code": t["code"], "bill": 1000000, "amount": "1e3", "idempotency_key": idem()}).status_code == 400)
        k1 = idem()
        r = ms.post("/api/tp/merchant/pay", json={"code": t["code"], "bill": 1000000, "amount": "10,000", "idempotency_key": k1})
        check("抵扣 ₩10,000 成功", r.status_code == 200 and r.json()["amount"] == 10000, r.text)
        pid1 = r.json()["payment_id"]
        check("余额扣 10000", u.get("/api/tp/me").json()["balance"] == 60000)
        r = ms.post("/api/tp/merchant/pay", json={"code": t["code"], "bill": 1000000, "amount": 10000, "idempotency_key": k1})
        check("重复提交不重复扣", r.status_code == 200 and r.json().get("already") and u.get("/api/tp/me").json()["balance"] == 60000, r.text)
        r = ms.post("/api/tp/merchant/pay", json={"code": t["code"], "bill": 1000000, "amount": 100, "idempotency_key": idem()})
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
        check("过期付款码被拒", ms.post("/api/tp/merchant/pay", json={"code": t2["code"], "bill": 1000000, "amount": 100, "idempotency_key": idem()}).status_code == 404)
        check("乱码付款码被拒", ms.post("/api/tp/merchant/pay/preview", json={"code": "' or 1=1"}).status_code == 400)
        # 余额不足
        grant(uid2, 3000, "u2")
        t3 = u2.post("/api/tp/pay-token").json()
        r = ms.post("/api/tp/merchant/pay", json={"code": t3["code"], "bill": 1000000, "amount": 3001, "idempotency_key": idem()})
        check("超过余额被拒", r.status_code == 400 and "不足" in r.text, r.text)
        r = ms.post("/api/tp/merchant/pay", json={"code": t3["code"], "bill": 1000000, "amount": 3000, "idempotency_key": idem()})
        check("刚好用完余额", r.status_code == 200 and u2.get("/api/tp/me").json()["balance"] == 0, r.text)
        # 商家每日上限 100000：已用 13000，再 50000 + 50000 → 第二笔超
        tA = u.post("/api/tp/pay-token").json()
        r = ms.post("/api/tp/merchant/pay", json={"code": tA["code"], "bill": 1000000, "amount": 50000, "idempotency_key": idem()})
        check("再抵 50000", r.status_code == 200, r.text)
        u3 = client(); uid3 = register(u3, "u3"); grant(uid3, 60000, "u3")
        tB = u3.post("/api/tp/pay-token").json()
        r = ms.post("/api/tp/merchant/pay/preview", json={"code": tB["code"], "bill": 1000000})
        check("预览按本店每日剩余额度给上限", r.json()["max_amount"] == 100000 - 63000, r.text)
        r = ms.post("/api/tp/merchant/pay", json={"code": tB["code"], "bill": 1000000, "amount": 40000, "idempotency_key": idem()})
        check("超过本店每日上限被拒", r.status_code == 400 and "额度" in r.text, r.text)
        # 冻结用户
        adm.post("/api/admin/tp/freeze", json={"user_id": uid3, "frozen": True, "reason": "测试冻结"})
        check("冻结用户不能生成付款码", u3.post("/api/tp/pay-token").status_code == 403)
        r = ms.post("/api/tp/merchant/pay", json={"code": tB["code"], "bill": 1000000, "amount": 100, "idempotency_key": idem()})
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

        # ---- 满额规则：每满 ₩100,000 可用 10,000 积分 ----
        check("非管理员不能改满额规则", u.post("/api/admin/tp/pay-rule", json={"step_krw": 100000, "step_points": 10000, "reason": "试试看的"}).status_code == 401)
        check("积分不能多于每满金额", adm.post("/api/admin/tp/pay-rule", json={"step_krw": 100000, "step_points": 100001, "reason": "非法规则"}).status_code == 400)
        check("规则缺项被拒", adm.post("/api/admin/tp/pay-rule", json={"step_krw": 100000, "reason": "缺积分项"}).status_code == 400)
        r = adm.post("/api/admin/tp/pay-rule", json={"step_krw": 100000, "step_points": 10000, "reason": "恢复默认 10万用1万"})
        check("恢复默认满额规则", r.status_code == 200 and adm.get("/api/admin/tp/pay-rule").json()["step_krw"] == 100000, r.text)
        check("用户端拿到满额规则", u.get("/api/tp/me").json()["pay_rule"] == {"step_krw": 100000, "step_points": 10000, "source": "global"})
        # 新的一天额度：清掉本店今天的抵扣额度影响（把今天前面几笔挪到昨天，仅测试库）
        with C.db() as conn:
            C.q(conn, "UPDATE tp_payments SET created_at=created_at - interval '1 day' WHERE merchant_id=%s AND (created_at AT TIME ZONE 'Asia/Seoul')::date=%s", (mid, TP.kst_today()))
        u4 = client(); uid4 = register(u4, "u4"); grant(uid4, 45000, "u4")
        t4 = u4.post("/api/tp/pay-token").json()
        check("付款码响应带规则", t4["rule"]["step_krw"] == 100000, t4.get("rule"))
        def pv(bill):
            return ms.post("/api/tp/merchant/pay/preview", json={"code": t4["code"], "bill": bill}).json()
        check("消费 ₩99,999 → 最多 0", pv(99999)["max_amount"] == 0)
        check("消费 ₩100,000 → 最多 10,000", pv(100000)["max_amount"] == 10000)
        check("消费 ₩199,000 → 最多 10,000", pv(199000)["max_amount"] == 10000)
        check("消费 ₩200,000 → 最多 20,000", pv(200000)["max_amount"] == 20000)
        p9 = pv(900000)
        check("消费 ₩900,000 → 受余额/单笔限制", p9["max_amount"] == min(45000, 50000) and p9["limit_other"] == 45000, p9)
        check("不填消费额预览 max=0 但给出规则", pv("")["max_amount"] == 0 and pv("")["rule"]["step_points"] == 10000)
        r = ms.post("/api/tp/merchant/pay", json={"code": t4["code"], "amount": 5000, "idempotency_key": idem()})
        check("不填消费总额不能抵扣", r.status_code == 400, r.text)
        r = ms.post("/api/tp/merchant/pay", json={"code": t4["code"], "bill": 99999, "amount": 5000, "idempotency_key": idem()})
        check("不满 10 万不能用（服务端）", r.status_code == 400 and "100,000" in r.text, r.text)
        r = ms.post("/api/tp/merchant/pay", json={"code": t4["code"], "bill": 199000, "amount": 10001, "idempotency_key": idem()})
        check("19.9 万抵 10,001 被拒（服务端）", r.status_code == 400 and "10,000" in r.text, r.text)
        r = ms.post("/api/tp/merchant/pay", json={"code": t4["code"], "bill": "abc", "amount": 1000, "idempotency_key": idem()})
        check("消费总额非数字被拒", r.status_code == 400)
        r = ms.post("/api/tp/merchant/pay", json={"code": t4["code"], "bill": "199,000", "amount": 8000, "idempotency_key": idem()})
        check("19.9 万抵 8,000 成功（可改小）", r.status_code == 200 and r.json()["bill"] == 199000 and r.json()["to_pay"] == 191000, r.text)
        pid4 = r.json()["payment_id"]
        with C.db() as conn:
            pr = C.q(conn, "SELECT bill_krw, amount FROM tp_payments WHERE id=%s", (pid4,), one=True)
            lr = C.q(conn, "SELECT note FROM c_points_ledger WHERE item_key=%s", ("pay:%d" % pid4,), one=True)
        check("消费总额记入抵扣记录与流水", pr["bill_krw"] == 199000 and "消费 ₩199,000" in lr["note"], (pr, lr))
        st4 = u4.get("/api/tp/pay-token/%d" % t4["id"]).json()
        check("用户端看到消费总额", st4["bill"] == 199000 and st4["amount"] == 8000, st4)
        check("用户抵扣记录带消费额", u4.get("/api/tp/me").json()["payments"][0]["bill"] == 199000)
        sm = ms.get("/api/tp/merchant/pay/summary").json()
        check("商家账单带消费额", any(x["bill"] == 199000 for x in sm["items"]) and sm["bill_total_krw"] >= 199000, sm.get("bill_total_krw"))
        csv2 = adm.get("/api/admin/tp/settlements.csv").text
        check("CSV 有消费金额列和数值", "消费金额(韩元)" in csv2 and ",199000,8000," in csv2, csv2[:300])
        # 商家单独规则：每满 5 万可用 1 万
        r = adm.post("/api/admin/tp/merchant", json={"slug": "shop-a", "name": "测试A店", "active": True, "amount_redeem": True, "per_tx_cap": 50000,
                     "daily_cap_krw": 300000, "tier_step_krw": 50000, "tier_step_points": 10000, "reason": "单店规则测试"})
        check("设置商家单独满额规则", r.status_code == 200, r.text)
        check("商家单独规则只填一项被拒", adm.post("/api/admin/tp/merchant", json={"slug": "shop-a", "name": "测试A店", "active": True, "amount_redeem": True,
              "tier_step_krw": 50000, "reason": "缺一项测试"}).status_code == 400)
        check("店员页显示本店规则", ms.get("/api/tp/merchant/me").json()["pay_rule"] == {"step_krw": 50000, "step_points": 10000, "source": "merchant"})
        u5 = client(); uid5 = register(u5, "u5"); grant(uid5, 45000, "u5")
        t5 = u5.post("/api/tp/pay-token").json()
        check("单店规则：消费 10 万 → 最多 20,000", ms.post("/api/tp/merchant/pay/preview", json={"code": t5["code"], "bill": 100000}).json()["max_amount"] == 20000)
        check("B 店仍按全局规则", mb.get("/api/tp/merchant/me").json()["pay_rule"]["source"] == "global")
        r = ms.post("/api/tp/merchant/pay", json={"code": t5["code"], "bill": 100000, "amount": 20001, "idempotency_key": idem()})
        check("单店规则服务端也限制", r.status_code == 400, r.text)
        adm.post("/api/admin/tp/merchant", json={"slug": "shop-a", "name": "测试A店", "active": True, "amount_redeem": True, "per_tx_cap": 50000,
                 "daily_cap_krw": 300000, "tier_step_krw": "", "tier_step_points": "", "reason": "恢复跟随全局"})
        check("清空后跟随全局", ms.get("/api/tp/merchant/me").json()["pay_rule"]["source"] == "global")
        acts2 = [x["action"] for x in adm.get("/api/admin/tp/overview").json()["log"]]
        check("规则修改写入后台日志", "pay_rule" in acts2)

        # ---- 月度对账单：店长页与后台数字一致 ----
        check("店员不能看对账单", ms.get("/api/tp/merchant/statement").status_code == 403)
        r = adm.post("/api/admin/tp/merchant", json={"slug": "shop-a", "name": "测试A店", "active": True, "amount_redeem": True, "per_tx_cap": 50000,
                     "daily_cap_krw": 300000, "manager_pin": "246810", "reason": "店长PIN与店员相同"})
        check("店长 PIN 不能与店员 PIN 相同", r.status_code == 400, r.text)
        check("推广费超过 30% 被拒", adm.post("/api/admin/tp/merchant", json={"slug": "shop-a", "name": "测试A店", "active": True, "amount_redeem": True,
              "promo_fee_pct": "31", "reason": "推广费过高"}).status_code == 400)
        r = adm.post("/api/admin/tp/merchant", json={"slug": "shop-a", "name": "测试A店", "active": True, "amount_redeem": True, "per_tx_cap": 50000,
                     "daily_cap_krw": 300000, "manager_pin": "975318", "promo_fee_pct": "3", "reason": "设置店长PIN和推广费（测试）"})
        check("设置店长 PIN 和推广费 3%", r.status_code == 200, r.text)
        ovm = [x for x in adm.get("/api/admin/tp/overview").json()["merchants"] if x["slug"] == "shop-a"][0]
        check("后台不返回 PIN 哈希", "manager_pin_hash" not in ovm and "pin_hash" not in ovm and ovm["has_manager_pin"] and ovm["promo_fee_bp"] == 300, list(ovm)[:30])
        ms = client(False)   # 改 PIN 后旧会话失效，重新登录
        check("店员 PIN 登录 → staff", ms.post("/api/tp/merchant/login", json={"m": "shop-a", "pin": "246810", "staff": "김민수"}).json().get("role") == "staff")
        mg = client(False)
        r = mg.post("/api/tp/merchant/login", json={"m": "shop-a", "pin": "975318", "staff": "점장"})
        check("店长 PIN 登录 → manager", r.status_code == 200 and r.json()["role"] == "manager", r.text)
        check("店长 me 显示角色", mg.get("/api/tp/merchant/me").json()["role"] == "manager" and ms.get("/api/tp/merchant/me").json()["role"] == "staff")
        check("店员仍不能看对账单", ms.get("/api/tp/merchant/statement").status_code == 403)
        # 造本月数据：打卡发积分、兑换券核销（本地测试库）
        u6 = client(); uid6 = register(u6, "u6")
        tok = mg.get("/api/tp/merchant/qr").json()["token"]
        r = u6.post("/api/tp/scan", json={"m": "shop-a", "t": tok})
        check("本店打卡发积分", r.status_code == 200 and r.json().get("awarded", 0) > 0, r.text)
        oid = adm.post("/api/admin/tp/offer", json={"merchant_id": mid, "title": "测试券", "terms": "测试", "cost": 100, "stock": 10,
                       "per_user_limit": 3, "valid_days": 7, "active": True, "reason": "本地测试券"}).json()["id"]
        grant(uid6, 500, "u6")
        rc = u6.post("/api/tp/redeem", json={"offer_id": oid, "idempotency_key": "red-u6-0001"}).json()
        r = ms.post("/api/tp/merchant/redeem", json={"code": rc["code"]})
        check("本店核销兑换券", r.status_code == 200, r.text)
        rv = u6.post("/api/tp/reviews", json={"m": "shop-a", "body": "咖啡很好喝，店员也很热情，推荐给大家"})
        if rv.status_code == 200 and rv.json().get("id"):
            adm.post("/api/admin/tp/reviews/%d" % rv.json()["id"], json={"action": "approve"})
        sm_ = mg.get("/api/tp/merchant/statement").json()
        sa_ = adm.get("/api/admin/tp/statement/%d" % mid).json()
        check("店长对账单 == 后台对账单（本月）", sm_ == sa_, (sm_, sa_))
        with C.db() as conn:
            exp_scan = C.q(conn, "SELECT COALESCE(SUM(points),0) AS s FROM c_points_ledger WHERE kind='scan' AND item_key LIKE %s", ("scan:%d:%%" % mid,), one=True)["s"]
            exp_rev = C.q(conn, "SELECT COALESCE(SUM(l.points),0) AS s FROM c_points_ledger l JOIN tp_reviews r ON l.item_key='review:'||r.id WHERE l.kind='review' AND r.merchant_id=%s", (mid,), one=True)["s"]
            pays = C.q(conn, "SELECT COALESCE(SUM(amount),0) AS a, COALESCE(SUM(bill_krw),0) AS b, count(*) AS n FROM tp_payments WHERE merchant_id=%s AND status='done' AND month=date_trunc('month', (now() AT TIME ZONE 'Asia/Seoul'))::date", (mid,), one=True)
        check("发放积分与流水一致", sm_["points_issued"]["total_points"] == exp_scan + exp_rev and sm_["points_issued"]["checkins"] >= 1, sm_["points_issued"])
        check("抵扣交易与付款记录一致", sm_["point_payments"]["points_used"] == pays["a"] and sm_["point_payments"]["bill_total_krw"] == pays["b"] and sm_["point_payments"]["count"] == pays["n"], (sm_["point_payments"], pays))
        check("推广费 = 消费额 × 3%（向下取整）", sm_["promo_fee"]["fee_krw"] == pays["b"] * 300 // 10000 and sm_["promo_fee"]["rate_pct"] == 3, sm_["promo_fee"])
        check("兑换券核销计数", sm_["coupon_redemptions"] == {"count": 1, "points": 100}, sm_["coupon_redemptions"])
        check("净结算 = 抵扣 − 推广费", sm_["net_krw"] == pays["a"] - pays["b"] * 300 // 10000 and not sm_["settled"], sm_["net_krw"])
        lst = adm.get("/api/admin/tp/settlements").json()
        rowA2 = [x for x in lst["merchants"] if x["merchant_id"] == mid][0]
        check("后台月度列表净额与对账单一致", rowA2["net_krw"] == sm_["net_krw"] and rowA2["promo_fee_krw"] == sm_["promo_fee"]["fee_krw"] and rowA2["statement"] == sm_, rowA2.get("net_krw"))
        check("店长看不到别家店", mg.get("/api/admin/tp/statement/%d" % mid2).status_code == 401)
        # 上月：B 店推广费 5%，结算后改费率，快照不变，两边仍一致
        adm.post("/api/admin/tp/merchant", json={"slug": "shop-b", "name": "测试B店", "active": True, "amount_redeem": True, "manager_pin": "864209",
                 "promo_fee_pct": "5", "reason": "B店店长与推广费（测试）"})
        with C.db() as conn:
            C.q(conn, """INSERT INTO tp_payments(user_id,merchant_id,staff_name,amount,bill_krw,status,month,created_at)
                         VALUES (%s,%s,'B店员',20000,210000,'done',%s,%s)""", (uid, mid2, last, datetime.datetime.combine(last, datetime.time(5), tzinfo=datetime.timezone.utc)))
        mgb = client(False); mgb.post("/api/tp/merchant/login", json={"m": "shop-b", "pin": "864209"})
        lm = last.strftime("%Y-%m")
        b1 = mgb.get("/api/tp/merchant/statement?month=" + lm).json()
        check("B 店上月：推广费 10,500，净额 9,500", b1["promo_fee"]["fee_krw"] == 10500 and b1["net_krw"] == 9500, b1)
        r = adm.post("/api/admin/tp/settlements", json={"merchant_id": mid2, "month": lm, "settled_on": str(cur), "note": "净额转账"})
        check("结算返回净额", r.status_code == 200 and r.json()["net_krw"] == 9500 and r.json()["promo_fee_krw"] == 10500, r.text)
        adm.post("/api/admin/tp/merchant", json={"slug": "shop-b", "name": "测试B店", "active": True, "amount_redeem": True, "promo_fee_pct": "10", "reason": "改费率（测试）"})
        mgb = client(False); mgb.post("/api/tp/merchant/login", json={"m": "shop-b", "pin": "864209"})
        b2 = mgb.get("/api/tp/merchant/statement?month=" + lm).json()
        a2 = adm.get("/api/admin/tp/statement/%d?month=%s" % (mid2, lm)).json()
        check("结算后改费率不影响已结算月份", b2["net_krw"] == 9500 and b2["promo_fee"]["rate_pct"] == 5 and b2["settled"], b2)
        check("店长对账单 == 后台对账单（已结算月）", b2 == a2, (b2, a2))
        csv3 = adm.get("/api/admin/tp/settlements.csv?month=" + lm).text
        check("CSV 含对账行（推广费、净结算、账单状态）", "抵扣5.0%=10500" in csv3 and "净结算 9500" in csv3 and "账单 已收款" in csv3, csv3[-400:])
        mh2 = Path(ROOT, "static/tp-merchant.html").read_text(encoding="utf-8")
        check("店长对账卡韩中双语", all(w in mh2 for w in ("월 정산서", "本月对账单", "매장 지급 포인트", "本店发放积分", "홍보비", "推广费", "쿠폰 사용", "兑换券核销", "정산 상태", "结算状态")))

        # ======== v4：消费返现 ========
        with C.db() as conn:   # 清掉今天的额度影响（仅测试库）
            C.q(conn, "UPDATE tp_payments SET created_at=created_at - interval '1 day' WHERE (created_at AT TIME ZONE 'Asia/Seoul')::date=%s", (TP.kst_today(),))
        check("返现比例超过 20% 被拒", adm.post("/api/admin/tp/merchant", json={"slug": "shop-a", "name": "测试A店", "active": True, "amount_redeem": True,
              "cashback_pct": "25", "reason": "返现过高"}).status_code == 400)
        r = adm.post("/api/admin/tp/merchant", json={"slug": "shop-a", "name": "测试A店", "active": True, "amount_redeem": True, "per_tx_cap": 50000,
                     "daily_cap_krw": 300000, "cashback_pct": "5", "reason": "开返现 5%（测试）"})
        check("本店返现 5%", r.status_code == 200 and [x for x in adm.get("/api/admin/tp/overview").json()["merchants"] if x["slug"] == "shop-a"][0]["cashback_bp"] == 500)
        with C.db() as conn:
            dflt = C.q(conn, "SELECT column_default FROM information_schema.columns WHERE table_name='tp_merchants' AND column_name IN ('cashback_bp','cb_fee_bp') ORDER BY column_name", ())
        check("新商家默认返现 5%、返现推广费 5%", [x["column_default"] for x in dflt] == ["500", "500"], dflt)
        ms = client(False); ms.post("/api/tp/merchant/login", json={"m": "shop-a", "pin": "246810", "staff": "김민수"})
        u7 = client(); uid7 = register(u7, "u7")
        t7 = u7.post("/api/tp/pay-token").json()
        pv7 = ms.post("/api/tp/merchant/pay/preview", json={"code": t7["code"], "bill": 80000}).json()
        check("预览返现：₩80,000 × 5% = 4,000", pv7["cashback"] == 4000 and pv7["cashback_pct"] == 5 and pv7["max_amount"] == 0, pv7)
        r = ms.post("/api/tp/merchant/pay", json={"code": t7["code"], "bill": 80000, "amount": 0, "idempotency_key": idem()})
        check("只返现不抵扣（不满 10 万也能返现）", r.status_code == 200 and r.json()["cashback"] == 4000 and r.json()["amount"] == 0, r.text)
        pcb = r.json()["payment_id"]
        b7 = u7.get("/api/tp/me").json()
        check("返现到账、不计入每日 200 上限", b7["balance"] == 4000 and b7["earned_today"] == 0, (b7["balance"], b7["earned_today"]))
        check("用户付款码状态显示返现", u7.get("/api/tp/pay-token/%d" % t7["id"]).json()["cashback"] == 4000)
        with C.db() as conn:
            lr7 = C.q(conn, "SELECT counter_account, points, kind FROM c_points_ledger WHERE item_key=%s", ("cb:%d" % pcb,), one=True)
            sl7 = C.q(conn, "SELECT count(*) AS n FROM tp_settle_ledger WHERE ref=%s", ("pay:%d" % pcb,), one=True)["n"]
        check("返现流水：对方账户 sys:cashback:<店>", lr7["counter_account"] == "sys:cashback:%d" % mid and lr7["points"] == 4000, lr7)
        check("只返现时商家应付不变（无 payable 记录）", sl7 == 0)
        check("付款码只能用一次（返现也一样）", ms.post("/api/tp/merchant/pay", json={"code": t7["code"], "bill": 80000, "amount": 0, "idempotency_key": idem()}).status_code == 404)
        grant(uid7, 20000, "u7b")
        t8 = u7.post("/api/tp/pay-token").json()
        r = ms.post("/api/tp/merchant/pay", json={"code": t8["code"], "bill": 200000, "amount": 20000, "idempotency_key": idem()})
        check("同一笔既抵扣又返现：抵 20,000 + 返 10,000", r.status_code == 200 and r.json()["amount"] == 20000 and r.json()["cashback"] == 10000, r.text)
        pboth = r.json()["payment_id"]
        check("余额 = 4000 + 20000 − 20000 + 10000", u7.get("/api/tp/me").json()["balance"] == 14000)
        t9 = u7.post("/api/tp/pay-token").json()
        pv9 = ms.post("/api/tp/merchant/pay/preview", json={"code": t9["code"], "bill": 500000}).json()
        check("用户每日返现上限 20,000（已得 14,000 → 再最多 6,000）", pv9["cashback"] == 6000 and pv9["cashback_raw"] == 25000, pv9)
        r = ms.post("/api/tp/merchant/pay", json={"code": t9["code"], "bill": 500000, "amount": 0, "idempotency_key": idem()})
        check("返现受每日上限裁剪", r.status_code == 200 and r.json()["cashback"] == 6000, r.text)
        t10 = u7.post("/api/tp/pay-token").json()
        r = ms.post("/api/tp/merchant/pay", json={"code": t10["code"], "bill": 100000, "amount": 0, "idempotency_key": idem()})
        check("返现上限用完且不抵扣 → 拒绝", r.status_code == 400, r.text)
        # 撤销：退回抵扣 + 收回返现
        bal_before = u7.get("/api/tp/me").json()["balance"]
        r = ms.post("/api/tp/merchant/pay/%d/void" % pboth, json={"reason": "金额输错"})
        check("撤销抵扣+返现", r.status_code == 200, r.text)
        check("撤销后余额 = +20000 −10000", u7.get("/api/tp/me").json()["balance"] == bal_before + 20000 - 10000)
        with C.db() as conn:
            pv_ = C.q(conn, "SELECT cashback_clawback FROM tp_payments WHERE id=%s", (pboth,), one=True)
            pay_bal = C.q(conn, "SELECT COALESCE(SUM(amount),0) AS s FROM tp_settle_ledger WHERE ref=%s", ("pay:%d" % pboth,), one=True)["s"]
        check("撤销记录返现收回量、商家应付冲回为 0", pv_["cashback_clawback"] == 10000 and pay_bal == 0, (pv_, pay_bal))
        with C.db() as conn:
            C.q(conn, "UPDATE tp_payments SET created_at=created_at - interval '11 minutes' WHERE id=%s", (pcb,))
        check("返现交易超 10 分钟不能撤销", ms.post("/api/tp/merchant/pay/%d/void" % pcb, json={"reason": "太晚了"}).status_code == 400)
        adm.post("/api/admin/tp/freeze", json={"user_id": uid7, "frozen": True, "reason": "测试冻结返现"})
        check("冻结用户不能拿返现", u7.post("/api/tp/pay-token").status_code == 403)
        adm.post("/api/admin/tp/freeze", json={"user_id": uid7, "frozen": False, "reason": "测试解冻返现"})
        # 撤销时余额不足（返现已被花掉）→ 尽量收回并标记风控
        u11 = client(); uid11 = register(u11, "u11"); grant(uid11, 1000, "u11")
        t11 = u11.post("/api/tp/pay-token").json()
        p11 = ms.post("/api/tp/merchant/pay", json={"code": t11["code"], "bill": 100000, "amount": 0, "idempotency_key": idem()}).json()["payment_id"]
        with C.db() as conn:
            TP.post_entry(conn, uid11, "redeem", -5500, counter="sys:redeem:test", note="测试：花掉积分")
        r = ms.post("/api/tp/merchant/pay/%d/void" % p11, json={"reason": "测试余额不足"})
        with C.db() as conn:
            fl = C.q(conn, "SELECT count(*) AS n FROM tp_flags WHERE user_id=%s AND kind='cashback_short'", (uid11,), one=True)["n"]
        check("返现已花掉：撤销不让余额变负，并标记风控", r.status_code == 200 and u11.get("/api/tp/me").json()["balance"] == 0 and fl == 1)

        # ======== v4：推广费账单 待确认 → 已确认 → 已收款 ========
        smA = mg2 = None
        mg2 = client(False); mg2.post("/api/tp/merchant/login", json={"m": "shop-a", "pin": "975318", "staff": "점장"})
        smA = mg2.get("/api/tp/merchant/statement").json()
        saA = adm.get("/api/admin/tp/statement/%d" % mid).json()
        check("本月对账（含返现、两种推广费）店长 == 后台", smA == saA, (smA, saA))
        with C.db() as conn:
            agg = C.q(conn, """SELECT COALESCE(SUM(cashback_points),0) AS cb, COALESCE(SUM(bill_krw) FILTER (WHERE cashback_points>0),0) AS cbb,
                               count(*) FILTER (WHERE cashback_points>0) AS n
                               FROM tp_payments WHERE merchant_id=%s AND status='done' AND month=date_trunc('month', (now() AT TIME ZONE 'Asia/Seoul'))::date""", (mid,), one=True)
        check("发放积分含返现", smA["points_issued"]["cashback_points"] == agg["cb"] and smA["points_issued"]["cashback_tx"] == agg["n"] and
              smA["points_issued"]["total_points"] == smA["points_issued"]["checkin_points"] + smA["points_issued"]["review_points"] + agg["cb"], smA["points_issued"])
        check("返现推广费 = 返现交易消费额 × 5%", smA["cashback_fee"]["basis_krw"] == agg["cbb"] and smA["cashback_fee"]["fee_krw"] == agg["cbb"] * 500 // 10000, smA["cashback_fee"])
        check("推广费账单合计 = 抵扣推广费 + 返现推广费", smA["fee_bill"]["total_krw"] == smA["promo_fee"]["fee_krw"] + smA["cashback_fee"]["fee_krw"] and smA["fee_bill"]["status"] == "none")
        check("净结算 = 应付 − 推广费合计", smA["net_krw"] == smA["point_payments"]["owed_to_merchant_krw"] - smA["fee_bill"]["total_krw"])
        check("兑换合计 = 抵扣 + 兑换券", smA["redeemed_total_points"] == smA["point_payments"]["points_used"] + smA["coupon_redemptions"]["points"])
        check("当月不能出账", adm.post("/api/admin/tp/fee-bills", json={"merchant_id": mid, "month": cur.strftime("%Y-%m")}).status_code == 400)
        # 上月 A 店：造一笔返现交易（测试库）
        with C.db() as conn:
            C.q(conn, """INSERT INTO tp_payments(user_id,merchant_id,staff_name,amount,bill_krw,cashback_points,cashback_bp,status,month,created_at)
                         VALUES (%s,%s,'老店员',0,300000,15000,500,'done',%s,%s)""", (uid7, mid, last, datetime.datetime.combine(last, datetime.time(6), tzinfo=datetime.timezone.utc)))
        # A 店上月已结算（早前测试），新建 C 店测试完整账单流转
        mid3 = adm.post("/api/admin/tp/merchant", json={"slug": "shop-c", "name": "测试C店", "pin": "112233", "manager_pin": "445566", "active": True,
                        "amount_redeem": True, "reason": "本地测试C店"}).json()["id"]
        with C.db() as conn:
            C.q(conn, """INSERT INTO tp_payments(user_id,merchant_id,staff_name,amount,bill_krw,cashback_points,cashback_bp,status,month,created_at)
                         VALUES (%s,%s,'C店员',10000,150000,7500,500,'done',%s,%s),(%s,%s,'C店员',0,60000,3000,500,'done',%s,%s)""",
                 (uid7, mid3, last, datetime.datetime.combine(last, datetime.time(6), tzinfo=datetime.timezone.utc),
                  uid7, mid3, last, datetime.datetime.combine(last, datetime.time(7), tzinfo=datetime.timezone.utc)))
        mgc = client(False); mgc.post("/api/tp/merchant/login", json={"m": "shop-c", "pin": "445566"})
        lm = last.strftime("%Y-%m")
        c0 = mgc.get("/api/tp/merchant/statement?month=" + lm).json()
        check("C 店上月未出账：返现推广费 (150000+60000)×5%=10,500", c0["cashback_fee"]["fee_krw"] == 10500 and c0["fee_bill"]["status"] == "none" and c0["net_krw"] == 10000 - 10500, c0)
        r = adm.post("/api/admin/tp/fee-bills", json={"merchant_id": mid3, "month": lm})
        check("出账 → 待确认", r.status_code == 200 and r.json()["fee_bill"]["status"] == "pending" and r.json()["fee_bill"]["status_zh"] == "待确认", r.text)
        check("不能重复出账", adm.post("/api/admin/tp/fee-bills", json={"merchant_id": mid3, "month": lm}).status_code == 400)
        bid = r.json()["fee_bill"]["id"]
        adm.post("/api/admin/tp/merchant", json={"slug": "shop-c", "name": "测试C店", "active": True, "amount_redeem": True, "cb_fee_pct": "8", "reason": "改费率测试"})
        mgc = client(False); mgc.post("/api/tp/merchant/login", json={"m": "shop-c", "pin": "445566"})
        check("出账后改费率不影响账单", mgc.get("/api/tp/merchant/statement?month=" + lm).json()["cashback_fee"]["fee_krw"] == 10500)
        check("未确认不能标记已收款", adm.post("/api/admin/tp/fee-bills/%d" % bid, json={"action": "paid", "paid_on": str(cur)}).status_code == 400)
        msc = client(False); msc.post("/api/tp/merchant/login", json={"m": "shop-c", "pin": "112233"})
        check("店员不能确认账单", msc.post("/api/tp/merchant/fee-bill/confirm", json={"month": lm}).status_code == 403)
        r = mgc.post("/api/tp/merchant/fee-bill/confirm", json={"month": lm})
        check("店长确认 → 已确认", r.status_code == 200 and r.json()["fee_bill"]["status"] == "confirmed", r.text)
        check("不能重复确认", mgc.post("/api/tp/merchant/fee-bill/confirm", json={"month": lm}).status_code == 400)
        r = adm.post("/api/admin/tp/fee-bills/%d" % bid, json={"action": "paid", "paid_on": str(cur), "note": "现金收款"})
        check("后台标记 → 已收款", r.status_code == 200, r.text)
        c3 = mgc.get("/api/tp/merchant/statement?month=" + lm).json(); a3 = adm.get("/api/admin/tp/statement/%d?month=%s" % (mid3, lm)).json()
        check("已收款（单独收款）后净结算不再冲抵推广费", c3["fee_bill"]["status"] == "paid" and c3["fee_bill"]["status_zh"] == "已收款" and c3["net_krw"] == 10000 and c3 == a3, c3)
        r = adm.post("/api/admin/tp/settlements", json={"merchant_id": mid3, "month": lm, "settled_on": str(cur), "note": "付抵扣面值"})
        check("结算 C 店：净额 10,000", r.status_code == 200 and r.json()["net_krw"] == 10000, r.text)
        # 未单独收款的月份：结算时自动出账并冲抵
        mid4 = adm.post("/api/admin/tp/merchant", json={"slug": "shop-d", "name": "测试D店", "pin": "778899", "active": True, "amount_redeem": True, "reason": "本地测试D店"}).json()["id"]
        with C.db() as conn:
            C.q(conn, """INSERT INTO tp_payments(user_id,merchant_id,staff_name,amount,bill_krw,cashback_points,cashback_bp,status,month,created_at)
                         VALUES (%s,%s,'D店员',20000,200000,10000,500,'done',%s,%s)""", (uid7, mid4, last, datetime.datetime.combine(last, datetime.time(6), tzinfo=datetime.timezone.utc)))
        r = adm.post("/api/admin/tp/settlements", json={"merchant_id": mid4, "month": lm, "settled_on": str(cur), "note": "净额"})
        d4 = adm.get("/api/admin/tp/statement/%d?month=%s" % (mid4, lm)).json()
        check("结算自动出账并冲抵：净额 20000 − 10000", r.status_code == 200 and d4["net_krw"] == 10000 and d4["fee_bill"]["paid_via"] == "netted" and d4["fee_bill"]["status"] == "paid", d4)
        # 延迟结算账本
        lg = adm.get("/api/admin/tp/ledger?month=" + lm).json()
        bals = {x["account"]: x["balance"] for x in lg["settle_balances"]}
        check("账本：C 店推广费已收清（fee_recv=0）", bals.get("fee_recv:%d" % mid3, 0) == 0, bals)
        check("账本：D 店推广费冲抵后为 0", bals.get("fee_recv:%d" % mid4, 0) == 0, bals)
        lgc = adm.get("/api/admin/tp/ledger").json()
        bals2 = {x["account"]: x["balance"] for x in lgc["settle_balances"]}
        with C.db() as conn:
            unpaid = C.q(conn, "SELECT COALESCE(SUM(amount),0) AS s FROM tp_payments WHERE merchant_id=%s AND status='done' AND settlement_id IS NULL AND ledger_id IS NOT NULL", (mid,), one=True)["s"]
            unpaid -= C.q(conn, "SELECT COALESCE(SUM(amount),0) AS s FROM tp_payments WHERE merchant_id=%s AND status='done' AND settlement_id IS NOT NULL AND ledger_id IS NULL", (mid,), one=True)["s"]   # 测试里直接插入的历史单
        check("账本：A 店平台应付余额 = 未结算的真实抵扣", bals2.get("payable:%d" % mid, 0) == unpaid, (bals2, unpaid))
        check("账本：积分负债期初+发放−消耗−释放=期末", lgc["points_liability"]["balanced"], lgc["points_liability"])
        with C.db() as conn:
            all_bal = C.q(conn, "SELECT COALESCE(SUM(points),0) AS s FROM c_points_ledger", one=True)["s"]
        check("账本：积分负债期末 = 全部用户余额", lgc["points_liability"]["closing"] == all_bal)
        check("账本只追加（不能改删）", _append_only(C))

        # ======== v4：过期（默认 1 年）+ 持有上限（FIFO）+ 30 天提醒 + 过期收益 ========
        st0 = adm.get("/api/admin/tp/settings").json()
        check("默认：有效期 365 天、持有上限 100,000", st0["expiry_days"] == 365 and st0["hold_cap"] == 100000, st0)
        check("设置越界被拒", adm.post("/api/admin/tp/settings", json={"hold_cap": 10, "reason": "越界测试"}).status_code == 400)
        check("非管理员不能改设置", u.post("/api/admin/tp/settings", json={"hold_cap": 5000, "reason": "试试看的"}).status_code == 401)
        u12 = client(); uid12 = register(u12, "u12")
        with C.db() as conn:
            for i, (age, pts) in enumerate(((400, 300), (350, 200), (10, 500))):
                lid = TP.post_entry(conn, uid12, "admin_adjust", pts, counter="sys:adjust", idem="lot%d" % i, note="测试批次")
                C.q(conn, "ALTER TABLE c_points_ledger DISABLE TRIGGER USER")
                C.q(conn, "UPDATE c_points_ledger SET created_at=now() - (%s || ' days')::interval WHERE id=%s", (str(age), lid))
                C.q(conn, "ALTER TABLE c_points_ledger ENABLE TRIGGER USER")
            TP.post_entry(conn, uid12, "redeem", -100, counter="sys:redeem:test", note="先用掉 100（FIFO 扣最早批次）")
        p12 = u12.get("/api/tp/me").json()
        check("满 1 年的批次过期：300−100 = 200 过期（FIFO 先扣最早）", p12["balance"] == 700, p12["balance"])
        h12 = [x for x in p12["history"] if x["kind"] == "expire"]
        check("过期流水", len(h12) == 1 and h12[0]["points"] == -200, h12)
        check("30 天内到期提醒（韩中双语）", p12["expiry"]["reminder"] and p12["expiry"]["reminder"]["points"] == 200 and
              "소멸" in p12["expiry"]["reminder"]["ko"] and "过期" in p12["expiry"]["reminder"]["zh"], p12["expiry"])
        check("到期日列表", p12["expiry"]["next"][0]["points"] == 200 and len(p12["expiry"]["next"]) == 2, p12["expiry"]["next"])
        check("再看一次不重复过期（幂等）", u12.get("/api/tp/me").json()["balance"] == 700)
        u13 = client(); uid13 = register(u13, "u13"); grant(uid13, 300, "u13")
        check("没有快到期的积分就不提醒", u13.get("/api/tp/me").json()["expiry"]["reminder"] is None)
        lgb = adm.get("/api/admin/tp/ledger").json()
        check("过期释放负债并记过期积分收益（两边一致）", lgb["breakage_income"]["expired"] >= 200 and lgb["breakage_income"]["total"] == lgb["breakage_income"]["ledger_total"] and lgb["points_liability"]["balanced"], lgb["breakage_income"])
        sett = adm.get("/api/admin/tp/settlements").json()
        check("后台月度视图显示过期积分收益", sett["breakage"]["total"] == lgb["breakage_income"]["total"])
        # 持有上限
        adm.post("/api/admin/tp/settings", json={"hold_cap": 5000, "reason": "测试持有上限"})
        u14 = client(); uid14 = register(u14, "u14")
        grant(uid14, 1000, "u14a"); grant(uid14, 1000, "u14b")
        with C.db() as conn:
            TP.post_entry(conn, uid14, "admin_adjust", 4000, counter="sys:adjust", idem="u14c", note="测试大额")
        p14 = u14.get("/api/tp/me").json()
        check("超过持有上限 5,000 → 余额裁到 5,000", p14["balance"] == 5000, p14["balance"])
        check("超上限流水 cap_trim −1000", [x["points"] for x in p14["history"] if x["kind"] == "cap_trim"] == [-1000])
        with C.db() as conn:
            import tp_lots
            lots = tp_lots._lots(conn, uid14)
        check("FIFO：被挤掉的是最早的批次", [x[3] for x in lots] == [0, 1000, 4000], [x[3] for x in lots])
        t14 = u14.post("/api/tp/pay-token").json()
        r = ms.post("/api/tp/merchant/pay", json={"code": t14["code"], "bill": 100000, "amount": 0, "idempotency_key": idem()})
        check("返现后也受持有上限（5000 + 5000 返现 → 仍 5000）", r.status_code == 200 and u14.get("/api/tp/me").json()["balance"] == 5000, r.text)
        adm.post("/api/admin/tp/settings", json={"hold_cap": 100000, "expiry_days": 365, "reason": "恢复默认"})
        r = adm.post("/api/admin/tp/expire-run", json={})
        check("后台批量执行过期", r.status_code == 200 and "users" in r.json(), r.text)
        lgz = adm.get("/api/admin/tp/ledger").json()
        check("超上限也记过期积分收益", lgz["breakage_income"]["cap_trim"] >= 6000 and lgz["points_liability"]["balanced"], lgz["breakage_income"])
        ph2 = Path(ROOT, "static/points.html").read_text(encoding="utf-8")
        check("积分页有效期/提醒韩中双语", all(w in ph2 for w in ("유효기간", "有效期", "소멸 예정", "即将过期", "보유 한도", "持有上限")))
        mh3 = Path(ROOT, "static/tp-merchant.html").read_text(encoding="utf-8")
        check("店员页返现韩中双语", all(w in mh3 for w in ("적립", "返现", "포인트 사용 안 함", "不用积分")) and "fee-bill/confirm" in mh3)
        rl = Path(ROOT, "static/tp-rules.html").read_text(encoding="utf-8")
        check("规则页说明返现/有效期/持有上限（中韩英）", all(w in rl for w in ("消费返现", "5%", "有效期 1 年", "持有上限", "적립", "1년", "cashback", "expire")))

        # ---- 柜台卡 ----
        with C.db() as conn:
            n_m = C.q(conn, "SELECT count(*) AS n FROM tp_merchants", one=True)["n"]
        cd = adm.get("/api/admin/tp/card?sample=1").json()
        check("样卡数据", cd["name"] == "SAMPLE 샘플" and cd["url"].endswith("/tp/merchant?m=sample") and cd["qr"].startswith("data:image/svg+xml") and cd["sample"], cd.get("url"))
        with C.db() as conn:
            check("样卡不创建商家", C.q(conn, "SELECT count(*) AS n FROM tp_merchants", one=True)["n"] == n_m)
        ca = adm.get("/api/admin/tp/card?merchant_id=%d" % mid).json()
        check("商家柜台卡二维码只带店铺码不带 PIN", ca["url"].endswith("/tp/merchant?m=shop-a") and "246810" not in str(ca) and "pin" not in str(ca).lower(), ca["url"])
        check("非管理员不能取柜台卡", u.get("/api/admin/tp/card?sample=1").status_code == 401 and anon.get("/api/admin/tp/card?merchant_id=%d" % mid).status_code == 401)
        check("不存在的商家 404", adm.get("/api/admin/tp/card?merchant_id=999999").status_code == 404)

        # 页面
        for path, word, title in (("/tp/scan", "到店打卡", "到店打卡 · 旅韩积分"), ("/tp/merchant", "积分抵扣", "商家店员页 · 旅韩积分"),
                                  ("/points/rules", "1 积分 = 1 韩元", "旅韩积分规则"), ("/admin/tp", "月度结算", "旅韩积分后台"), ("/points", "到店抵扣", "旅韩积分"),
                                  ("/admin/tp/card", "柜台卡", "商家柜台卡")):
            h = anon.get(path)
            t = re.search(r"<title>([^<]*)</title>", h.text)
            check(path + " 200 + 标题", h.status_code == 200 and word in h.text and t and title in t.group(1) and "noindex" in h.text, (h.status_code, t and t.group(1)))
        rules = Path(ROOT, "static/tp-rules.html").read_text(encoding="utf-8")
        check("规则页说明满额规则（中韩英）", "每消费满 10 万韩元，可用 1 万积分" in rules and "10만원마다 최대 1만 포인트" in rules and "every full ₩100,000" in rules)
        mh = Path(ROOT, "static/tp-merchant.html").read_text(encoding="utf-8")
        check("店员页韩中双语", all(w in mh for w in ("결제 총액", "消费总额", "결제 확정", "确认（返现 / 抵扣）", "직원 로그인", "店员登录", "최대 사용 가능", "最多可抵")))
        ph = Path(ROOT, "static/points.html").read_text(encoding="utf-8")
        check("用户抵扣卡韩中双语+满额说明", "10만원 결제마다 1만 포인트" in ph and "消费满 10 万韩元可用 1 万积分" in ph)
        cdh = Path(ROOT, "static/tp-card.html").read_text(encoding="utf-8")
        check("柜台卡三步韩文在上中文在下", cdh.index("결제할 때 직원에게") < cdh.index("结账时把付款码给店员扫") and "lvhan-points-512.webp" in cdh and "application/pdf" in cdh)
        check("规则页含中韩英三语说明", "1포인트를 1원" in rules and "1 point = ₩1" in rules and "运营方" in rules)
        for rel in ("static/points.html", "static/tp-rules.html", "static/tp-merchant.html", "static/tp-admin.html", "static/tp-scan.html", "static/tp-card.html"):
            txt = Path(ROOT, rel).read_text(encoding="utf-8")
            vis = re.sub(r"<script.*?</script>|<[^>]+>", " ", txt, flags=re.S)
            for w in ("旅行币", "Travel Coin", "人民币", "货币", "代币"):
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
