"""邀请有奖新规则：金额、有效邀请条件、退款期、月上限、旧券保留。
python test/test_ref_rewards.py
"""
import datetime
import os
import random
import sys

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
        print("FAIL", name, str(info)[:500])


def rd(*p):
    from pathlib import Path
    return Path(ROOT).joinpath(*p).read_text(encoding="utf-8")


def static_checks():
    inv = rd("static", "invite.html")
    cfg = rd("static", "opening-promos.json")
    mepy = rd("me.py")
    check("页面标题仍为邀请同行一起用旅韩助手", "邀请同行一起用旅韩助手" in inv)
    check("顶部累计 ¥50 邀满 5 人", "累计 ¥50" in inv and "你得 · 邀满 5 人" in inv)
    check("好友满 80 可用", "好友得 · 满 80 可用" in inv)
    check("页面不再写累计 ¥135 或满 50 可用", "¥135" not in inv and "满 50 可用" not in inv)
    check("进度档 ¥10 / +¥15 / +¥25", "'¥10'" in inv and "'+¥15'" in inv and "'+¥25'" in inv)
    check("规则改为完成代订或接送机订单", "完成第一笔代订或接送机订单" in inv)
    check("查地铁收藏不再计入", "查地铁、收藏优惠不再计入" in inv)
    check("规则含 30 天、每月 10 个、同一手机号", "30 天有效" in inv and "每月最多计 10 个" in inv and "同一手机号只计一次" in inv)
    import re
    rules = re.search(r'<ol class="rules"[^>]*>(.*?)</ol>', inv, re.S)
    rules_txt = rules.group(1) if rules else ""
    check("规则不含绝对词", rules_txt and all(w not in rules_txt for w in ("保证", "一定", "永久", "百分之百")))
    check("开业活动文案同步新规则", "累计 50 元" in cfg and "满 80 元可用" in cfg and "查地铁、收藏优惠不再计入" in cfg)
    check("开业文案不再写 40/80/150 旧档", "80 元抵用券" not in cfg and "上限 150" not in cfg)
    check("后端新档位 kind 不覆盖旧券", "ref_inviter_p15" in mepy and "ref_inviter_p25" in mepy and "OLD_INVITER_KINDS" in mepy)
    check("查地铁接口不再单独发券", "不再算作有效邀请" in mepy)
    check("未擅自打开手机验证码开关", "PHONE_OTP_REQUIRED" not in mepy)
    check("退款期 7 天、月上限 10", "REFUND_DAYS = 7" in mepy and "MONTHLY_VALID_CAP = 10" in mepy)


def main():
    static_checks()
    os.environ.setdefault("PUBLIC_BASE_URL", "https://lvhanzhushou.com")
    dsn = os.environ.get("LVHAN_TEST_DATABASE_URL", "postgresql://postgres@127.0.0.1:54329/lvhan_ref_rewards_v1")
    dbname = dsn.rsplit("/", 1)[-1].split("?")[0] or "lvhan_ref_rewards_v1"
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
        print("RESULT", "ok", ok, "fail", fail)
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
    phone_seq = [0]

    def dev():
        seq[0] += 1
        return "%032x" % (rnd * 1000 + seq[0])

    def reg(nick, inv=None, account=None, device=None):
        C._rl.clear()
        cli = TestClient(app)
        cli.headers.update({"X-LH-Dev": device or dev()})
        if account is None:
            phone_seq[0] += 1
            account = "138%08d" % (rnd * 10 + phone_seq[0])
        body = {"account": account, "password": "Passw0rd!xyz", "nickname": nick, "agree": True}
        if inv:
            body["inv"] = inv
        r = cli.post("/api/community/register", json=body, headers=H)
        assert r.status_code == 200, r.text
        uid = cli.get("/api/community/me").json()["user"]["id"]
        return cli, r.json(), uid

    def unfreeze(uid):
        import psycopg
        with psycopg.connect(dsn) as c:
            c.execute("""UPDATE c_ref_invites SET status='pending', reason='', created_at=now()-interval '2 days'
                         WHERE invitee_id=%s AND status='frozen'""", (uid,))
            c.commit()

    def deliver(uid, days_ago=8, shop_id=None):
        import psycopg, json
        with psycopg.connect(dsn) as c:
            c.row_factory = psycopg.rows.dict_row
            if shop_id is None:
                shop = c.execute("SELECT id,name FROM c_chicken_shops ORDER BY id LIMIT 1").fetchone()
                if not shop:
                    c.execute("""INSERT INTO c_chicken_shops(name,area,is_example,menu,notes,active,sort_order)
                                 VALUES ('测试店','明洞',TRUE,'[]','',TRUE,1) RETURNING id,name""")
                    shop = c.execute("SELECT id,name FROM c_chicken_shops ORDER BY id LIMIT 1").fetchone()
                shop_id, shop_name = shop["id"], shop["name"]
            else:
                shop_name = "测试店"
            c.execute("""INSERT INTO c_chicken_orders(
                            user_id,shop_id,shop_name,items,hotel_name,hotel_address,
                            subtotal_krw,fee_krw,total_krw,status,updated_at)
                         VALUES (%s,%s,%s,'[]','酒店','地址',10000,2000,12000,'delivered', now()-(%s || ' days')::interval)
                         RETURNING id""", (uid, shop_id, shop_name, str(int(days_ago))))
            c.commit()

    alice, _, uid_a = reg("alice")
    guest = TestClient(app)
    g = guest.get("/api/ref/me").json()
    check("未登录接口返回新档位和资格说明", g.get("rewards", {}).get("inviter_total") == 50
          and g.get("rewards", {}).get("invitee_min") == 80
          and g.get("qualify", {}).get("phone_otp_live") is False
          and g.get("qualify", {}).get("refund_days") == 7, g)
    check("未登录档位为 10/15/25", [t["amount"] for t in g.get("tiers") or []] == [10, 15, 25], g.get("tiers"))

    code = alice.get("/api/ref/me").json()["code"]

    # 查地铁不再算有效邀请
    bob, j, uid_b = reg("bob", inv=code)
    unfreeze(uid_b)
    r = bob.post("/api/ref/use", json={"kind": "subway"}, headers=H)
    st = r.json()
    meb = bob.get("/api/ref/me").json()
    mea = alice.get("/api/ref/me").json()
    check("查地铁不把邀请标为有效", st.get("status") in ("pending", "none") and st.get("counted") is not True, st)
    check("查地铁后邀请人有效数仍为 0", mea.get("valid") == 0, mea)
    check("查地铁不发新客券", not any(c["kind"] == "ref_invitee_10" for c in meb.get("coupons") or []), meb.get("coupons"))

    r = bob.post("/api/ref/use", json={"kind": "deal"}, headers=H)
    check("收藏优惠也不再发券", r.json().get("counted") is not True and alice.get("/api/ref/me").json()["valid"] == 0, r.text)

    # 有手机号但订单未完成
    check("仅注册待完成订单", alice.get("/api/ref/me").json()["invites"][0]["label"] in ("待完成订单", "复核中"),
          alice.get("/api/ref/me").json()["invites"])

    # 已送达但未过退款期
    deliver(uid_b, days_ago=0)
    mea = alice.get("/api/ref/me").json()
    row = next(i for i in mea["invites"] if i["name"].startswith("b") or i["name"].startswith("B") or True)
    # just find pending
    labels = [i["label"] for i in mea["invites"]]
    check("未过退款期不发券", mea["valid"] == 0 and "待过退款期" in labels, (mea["valid"], labels, mea.get("coupons")))
    check("未过退款期双方都没有新券", not (alice.get("/api/ref/me").json().get("coupons") or []) and
          not any(c["kind"] == "ref_invitee_10" for c in bob.get("/api/ref/me").json().get("coupons") or []))

    # 过退款期后结算
    import psycopg
    with psycopg.connect(dsn) as c:
        c.execute("UPDATE c_chicken_orders SET updated_at=now()-interval '8 days' WHERE user_id=%s", (uid_b,))
        c.execute("UPDATE c_ref_invites SET first_use_at=now()-interval '8 days' WHERE invitee_id=%s", (uid_b,))
        c.commit()
    mea = alice.get("/api/ref/me").json()
    meb = bob.get("/api/ref/me").json()
    check("过退款期后计为 1 个有效邀请", mea["valid"] == 1, mea)
    inv_cpn = [c for c in mea.get("coupons") or [] if c["kind"] == "ref_inviter_10"]
    ee_cpn = [c for c in meb.get("coupons") or [] if c["kind"] == "ref_invitee_10"]
    check("邀请人得到 ¥10 券", inv_cpn and inv_cpn[0]["amount"] == 10, mea.get("coupons"))
    check("好友得到满 80、30 天新客券", ee_cpn and ee_cpn[0]["amount"] == 10 and "满80" in ee_cpn[0]["title"] and "30天" in ee_cpn[0]["title"], meb.get("coupons"))
    # expiry about 30 days
    if ee_cpn:
        exp = datetime.datetime.strptime(ee_cpn[0]["expires"], "%Y-%m-%d").date()
        delta = (exp - datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).date()).days
        check("好友券有效期约 30 天", 28 <= delta <= 31, delta)

    # 邮箱注册 + 已送达：没有手机号，不计有效
    evan, j, uid_e = reg("evan", inv=code, account="evan%d@example.com" % rnd)
    unfreeze(uid_e)
    deliver(uid_e, days_ago=8)
    alice.get("/api/ref/me")
    ev = evan.get("/api/ref/me").json()
    check("仅邮箱账号即使订单完成也不计有效", ev.get("invited_status") == "pending" and alice.get("/api/ref/me").json()["valid"] == 1, ev)

    # 同一手机号：phone unique so second register fails; 与邀请人同号在绑定被排除
    # 再邀 2、4 人，凑满 3、5
    def add_valid(nick):
        cli, j, uid = reg(nick, inv=code)
        unfreeze(uid)
        deliver(uid, days_ago=8)
        alice.get("/api/ref/me")
        return uid

    add_valid("c2")
    add_valid("c3")
    mea = alice.get("/api/ref/me").json()
    kinds = {c["kind"]: c["amount"] for c in mea.get("coupons") or []}
    check("3 个有效邀请后有 +¥15", mea["valid"] == 3 and kinds.get("ref_inviter_10") == 10 and kinds.get("ref_inviter_p15") == 15, (mea["valid"], kinds))

    add_valid("c4")
    add_valid("c5")
    mea = alice.get("/api/ref/me").json()
    kinds = {c["kind"]: c["amount"] for c in mea.get("coupons") or []}
    check("5 个有效邀请累计 ¥50", mea["valid"] == 5 and sum(kinds.values()) == 50
          and kinds.get("ref_inviter_p25") == 25, (mea["valid"], kinds))

    # 每月最多 10 个：再加 6 个应有 5 个停下？当前已 5，再加 6 = 11 尝试，第 11 个待下月
    for i in range(6):
        add_valid("m%d" % i)
    mea = alice.get("/api/ref/me").json()
    pending_month = [i for i in mea["invites"] if i["label"] == "待下月计入"]
    check("每月最多计 10 个有效邀请", mea["valid"] == 10 and len(pending_month) >= 1, (mea["valid"], [i["label"] for i in mea["invites"]]))
    check("满 10 人后邀请人券仍是 ¥50，不再加发", sum(c["amount"] for c in mea.get("coupons") or []) == 50, mea.get("coupons"))

    # 旧规则券保留，且不再发新档位
    zoe, _, uid_z = reg("zoe")
    zcode = zoe.get("/api/ref/me").json()["code"]
    with psycopg.connect(dsn) as c:
        c.execute("""INSERT INTO c_coupons(user_id,kind,title,amount_cents,status,scope_note,staff_note,expires_at)
                     VALUES (%s,'ref_inviter_15','旧规则¥15',1500,'available','旧','旧', now()+interval '60 days'),
                            (%s,'ref_inviter_40','旧规则¥40',4000,'available','旧','旧', now()+interval '60 days'),
                            (%s,'ref_inviter_80','旧规则¥80',8000,'available','旧','旧', now()+interval '60 days')""",
                  (uid_z, uid_z, uid_z))
        c.commit()
    old_sum = sum(c["amount"] for c in zoe.get("/api/ref/me").json()["coupons"] if c["status"] == "available")
    friend, _, uid_f = reg("zoef", inv=zcode)
    unfreeze(uid_f)
    deliver(uid_f, days_ago=8)
    zoe.get("/api/ref/me")
    zme = zoe.get("/api/ref/me").json()
    new_kinds = [c["kind"] for c in zme.get("coupons") or []]
    check("旧规则已发券不删除不收回", old_sum == 135 and all(k in new_kinds for k in ("ref_inviter_15", "ref_inviter_40", "ref_inviter_80")), zme.get("coupons"))
    check("已有旧档位券的邀请人不再发新档位", "ref_inviter_10" not in new_kinds, new_kinds)
    fme = friend.get("/api/ref/me").json()
    check("旧规则邀请人名下新好友仍可领新客券", any(c["kind"] == "ref_invitee_10" for c in fme.get("coupons") or []), fme.get("coupons"))

    # 同设备仍排除（旧规则保留）
    same, j, _ = reg("samedev", inv=code, device=alice.headers["X-LH-Dev"])
    check("与邀请人同设备仍不计入", j.get("ref") == "excluded", j)

    print("RESULT", "ok", ok, "fail", fail)
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    code = main()
    print("%s passed, %s failed" % (ok, fail))
    sys.exit(code)
