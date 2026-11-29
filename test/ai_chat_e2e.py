"""端到端：真实 HTTP 服务 + Postgres + DeepSeek 流式接口（本地 OpenAI 兼容替身）+ 定时任务快进。
覆盖两家自营饭店（咸草酱蟹 / 大家烤肉）完整旅程：咨询 → 订位 → 店方一键确认/改时间/不可以 → 前一天/2 小时提醒 → 到店签到 → D+1/D+7/D+30 回访，
以及沉默追问、出站价格过滤、模型断流回退、会话恢复。
运行：/workspace/lvhan-phone-otp/venv/bin/python test/ai_chat_e2e.py
需要 Postgres：AI_CHAT_TEST_DB（默认本地 postgresql://box@127.0.0.1:55433/aichat_test）。"""
import datetime, json, os, socket, subprocess, sys, time
import httpx, psycopg

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable
DB = os.environ.get("AI_CHAT_TEST_DB", "postgresql://box@127.0.0.1:55433/aichat_test")
KST = datetime.timezone(datetime.timedelta(hours=9))
fails = 0


def check(name, ok, extra=""):
    global fails
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  -> {extra}"))
    fails += 0 if ok else 1


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def wait(url):
    for _ in range(80):
        try:
            httpx.get(url, timeout=1); return
        except Exception:
            time.sleep(0.15)
    raise SystemExit("server did not start: " + url)


def start_servers():
    with psycopg.connect(DB) as c:
        c.execute("DROP TABLE IF EXISTS ai_shop_notices, ai_kb_gaps, ai_handoffs, ai_jobs, ai_bookings, ai_messages, ai_sessions, ai_shop_settings CASCADE")
    fp, ap = free_port(), free_port()
    env = dict(os.environ, PORT=str(fp))
    f = subprocess.Popen([PY, "scripts/fake_deepseek.py"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wait(f"http://127.0.0.1:{fp}/last")
    env = dict(os.environ, PORT=str(ap), DATABASE_URL=DB, FAKE_DEEPSEEK_URL=f"http://127.0.0.1:{fp}", AI_CHAT_NUDGE_MIN="10")
    a = subprocess.Popen([PY, "scripts/dev_ai_chat.py"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wait(f"http://127.0.0.1:{ap}/api/ai-chat/hamcho/meta")
    return f, a, f"http://127.0.0.1:{fp}", f"http://127.0.0.1:{ap}"


def main():
    f, a, FAKE, BASE = start_servers()
    c = httpx.Client(base_url=BASE, timeout=30)
    try:
        run(c, FAKE)
    finally:
        c.post("/api/ai-chat/_jobs/tick", json={"reset_clock": True})
        a.terminate(); f.terminate()
    print("FAILS", fails)
    sys.exit(1 if fails else 0)


def ask(c, slug, sid, text):
    t0 = time.time(); first = None
    txt, cards, done = "", [], {}
    with c.stream("POST", f"/api/ai-chat/{slug}/stream", json={"sid": sid, "text": text}) as r:
        buf = ""
        for chunk in r.iter_text():
            buf += chunk
            while "\n\n" in buf:
                blk, buf = buf.split("\n\n", 1)
                ev = blk.split("\n")[0][7:]; data = json.loads(blk.split("\n")[1][6:])
                if ev == "delta":
                    first = first or time.time() - t0; txt += data["t"]
                elif ev == "card": cards.append(data)
                elif ev == "done": done = data
    return txt, [x["type"] for x in cards], done, first


def tick(c, when):
    return c.post("/api/ai-chat/_jobs/tick", json={"set_now": when.isoformat()}).json()


def poll(c, slug, sid, after=0):
    return c.get(f"/api/ai-chat/{slug}/session/{sid}/poll", params={"after": after}).json()


def q(sql, args=()):
    with psycopg.connect(DB) as conn:
        return conn.execute(sql, args).fetchall()


def run(c, FAKE):
    real_now = datetime.datetime.now(KST)
    c.post("/api/ai-chat/_jobs/tick", json={"reset_clock": True})
    # ---------- 1. 会话 + DeepSeek 流式 ----------
    s = c.post("/api/ai-chat/hamcho/session", json={}).json(); sid = s["sid"]
    check("新会话：开场是咸草酱蟹·小蟹，不出现 AI/平台/转人工字样", s["messages"][0]["kind"] == "greeting" and "咸草酱蟹·小蟹" in s["messages"][0]["body"] and "AI" not in s["messages"][0]["body"] and "旅韩助手" not in s["messages"][0]["body"] and "转人工" not in s["messages"][0]["body"] and "小韩" not in s["messages"][0]["body"])
    txt, cards, done, first = ask(c, "hamcho", sid, "4个人多少钱？")
    last = httpx.get(FAKE + "/last").json()
    check("走 DeepSeek 流式（engine=deepseek）", done.get("engine") == "deepseek", done)
    check("流式：首字节 < 1.5s", first is not None and first < 1.5, first)
    check("DeepSeek 请求：stream=True、关闭 thinking、带 Bearer", last.get("stream") is True and last.get("thinking") == {"type": "disabled"} and last.get("auth"))
    sysmsg = last["messages"][0]["content"]
    check("系统提示带店铺知识库（韩文地址）与不编造规则", "명동" in sysmsg or "중구" in sysmsg, sysmsg[:200])
    check("系统提示禁止新增价格", "不得新增任何价格" in sysmsg)
    check("价格未同步 → 回复保留「待商家提供/去确认」", "待商家提供" in txt or "确认" in txt, txt)
    txt, cards, done, _ = ask(c, "hamcho", sid, "测试编价")
    check("模型编出知识库外价格 → 逐句过滤拦截", "99,000" not in txt and "价格以店里价目表为准" in txt, txt)
    txt, cards, done, _ = ask(c, "hamcho", sid, "测试断流 怎么预约")
    check("模型中途断流 → 退回规则原文，仍给预约卡", done.get("engine") == "kb-fallback" and "booking" in cards and "订位很简单" in txt, (done, txt))
    hist = q("SELECT role, engine FROM ai_messages WHERE session_id=%s ORDER BY id", (sid,))
    check("消息全部持久化（含引擎标记）", len(hist) == 7 and [h[1] for h in hist if h[0] == "ai"][1:] == ["deepseek", "deepseek", "kb-fallback"], hist)
    again = c.post("/api/ai-chat/hamcho/session", json={"sid": sid}).json()
    check("会话恢复：刷新页面后历史还在", again["sid"] == sid and len(again["messages"]) == 7)
    other = c.post("/api/ai-chat/daega/session", json={"sid": sid}).json()
    check("会话按店隔离：拿咸草酱蟹的 sid 打开大家烤肉 → 新会话", other["sid"] != sid)

    # ---------- 2. 沉默追问 ----------
    jobs = q("SELECT kind, due_at FROM ai_jobs WHERE session_id=%s AND status='pending'", (sid,))
    check("给出预约卡后客人沉默 → 排了 nudge1", [j[0] for j in jobs] == ["nudge1"], jobs)
    due = jobs[0][1].astimezone(KST)
    tick(c, due + datetime.timedelta(minutes=1))
    p = poll(c, "hamcho", sid, 0)["messages"]
    check("10 分钟后 AI 主动追问（预约还没提交）", p[-1]["kind"] == "nudge" and "预约还没提交" in p[-1]["body"], p[-1])
    n2 = q("SELECT due_at FROM ai_jobs WHERE session_id=%s AND kind='nudge2' AND status='pending'", (sid,))
    check("第二次追问排在次日 10:00（不在深夜打扰）", n2 and n2[0][0].astimezone(KST).strftime("%H:%M") == "10:00", n2)
    c.post("/api/ai-chat/_jobs/tick", json={"reset_clock": True})
    ask(c, "hamcho", sid, "好的我想订位")
    st = q("SELECT status FROM ai_jobs WHERE session_id=%s AND kind='nudge2'", (sid,))
    check("客人一回复，未发的追问自动取消", st and st[0][0] == "cancelled", st)

    # ---------- 3. 订位 → 店方确认 → 提醒 → 到店 → 回访（咸草酱蟹） ----------
    day = (real_now + datetime.timedelta(days=2)).strftime("%Y-%m-%d")
    r = c.post("/api/ai-chat/hamcho/booking", json={"sid": sid, "date": day, "time": "19:00", "party": 4, "name": "WANG", "room": True, "marketing_ok": True})
    bj = r.json()
    check("订位提交 → AI 消息「已发给店里」+ 待确认卡", r.status_code == 200 and bj["message"]["cards"][0]["type"] == "pending", bj)
    check("店方韩文消息含一键确认链接", "/ai/shop/" in bj.get("shop_message_ko", "") and "[확정] / [시간 변경] / [불가]" in bj["shop_message_ko"])
    tok = bj["shop_link"].rsplit("/", 1)[1]
    check("店方确认页可打开", c.get(f"/ai/shop/{tok}").status_code == 200)
    v = c.get(f"/api/ai-chat/shop/{tok}").json()
    check("店方看到：日期/人数/包间", v["date"] == day and v["party"] == 4 and v["room"] is True, v)
    check("确认链接只存哈希", q("SELECT count(*) FROM ai_bookings WHERE shop_token_hash=%s", (tok,))[0][0] == 0)
    check("店方乱写的 token → 404", c.get("/api/ai-chat/shop/nope").status_code == 404)
    after = poll(c, "hamcho", sid)["messages"][-1]["id"]
    r = c.post(f"/api/ai-chat/shop/{tok}", json={"action": "confirm"})
    check("店方点「확정」", r.json().get("status") == "confirmed", r.text)
    r2 = c.post(f"/api/ai-chat/shop/{tok}", json={"action": "decline"})
    check("重复点击不改状态", r2.json().get("already") is True)
    new = poll(c, "hamcho", sid, after)["messages"]
    check("客人聊天里马上收到「已确认」+ 确认卡（地址、我到了）",
          new and new[-1]["kind"] == "confirm" and new[-1]["cards"][0]["type"] == "confirmed" and new[-1]["cards"][0]["address_ko"], new)
    bid = q("SELECT id FROM ai_bookings WHERE no=%s", (bj["booking_no"],))[0][0]
    kinds = sorted(k for (k,) in q("SELECT kind FROM ai_jobs WHERE booking_id=%s AND status='pending'", (bid,)))
    check("确认后排好：前一天、2 小时前、到店提示、未到追问、未到标记", kinds == ["arrive", "d1", "h2", "noshow_check", "noshow_mark"], kinds)
    slot = datetime.datetime.fromisoformat(f"{day}T19:00:00").replace(tzinfo=KST)
    check("签到太早会被拒绝", c.post("/api/ai-chat/hamcho/checkin", json={"sid": sid, "no": bj["booking_no"]}).json()["ok"] is False)
    tick(c, slot.replace(hour=20, minute=1) - datetime.timedelta(days=1))
    m = poll(c, "hamcho", sid, after)["messages"]
    d1 = [x for x in m if x["kind"] == "d1"]
    check("前一天 20:00 提醒", d1 and "明天 19:00" in d1[0]["body"], [x["kind"] for x in m])
    tick(c, slot - datetime.timedelta(hours=2) + datetime.timedelta(minutes=1))
    m = poll(c, "hamcho", sid, after)["messages"]
    h2 = [x for x in m if x["kind"] == "h2"]
    check("2 小时前提醒 + 主动问出发地（准备查路线）", h2 and "2 小时" in h2[0]["body"] and h2[0]["cards"][0]["type"] == "origin_ask", h2)
    txt, cards, done, _ = ask(c, "hamcho", sid, "明洞站")
    check("回复出发地 → 路线卡", "route" in cards, cards)
    tick(c, slot - datetime.timedelta(minutes=14))
    m = poll(c, "hamcho", sid, after)["messages"]
    check("到店前 15 分钟：「我到了」签到卡", any(x["kind"] == "arrive" and x["cards"][0]["type"] == "checkin" for x in m))
    r = c.post("/api/ai-chat/hamcho/checkin", json={"sid": sid, "no": bj["booking_no"]}).json()
    check("点「我到了」→ 已通知店里 + 预约号卡", r["ok"] and r["message"]["cards"][0]["type"] == "arrived", r)
    check("店方收到到店通知（待接 Kakao 发送）", q("SELECT count(*) FROM ai_shop_notices WHERE booking_id=%s AND kind='arrived'", (bid,))[0][0] == 1)
    st = dict(q("SELECT kind, status FROM ai_jobs WHERE booking_id=%s", (bid,)))
    check("到店后取消未到追问/标记", st["noshow_check"] == "cancelled" and st["noshow_mark"] == "cancelled", st)
    arrived_day = (slot - datetime.timedelta(minutes=14)).replace(hour=11, minute=0)
    for k, dd, word in (("fu_d1", 1, "吃得还满意"), ("fu_d7", 7, "真实评价"), ("fu_d30", 30, "有效期")):
        tick(c, arrived_day + datetime.timedelta(days=dd, minutes=1))
        m = poll(c, "hamcho", sid, after)["messages"]
        hit = [x for x in m if x["kind"] == k]
        check(f"回访 {k}", hit and word in hit[0]["body"], [x["kind"] for x in m])
    c.post("/api/ai-chat/_jobs/tick", json={"reset_clock": True})

    # ---------- 4. 大家烤肉：店方改时间 → 客人一点就定；不可以 → 重新约；客人取消 ----------
    sid2 = c.post("/api/ai-chat/daega/session", json={}).json()["sid"]
    txt, cards, done, _ = ask(c, "daega", sid2, "订位")
    check("大家烤肉：订位卡 + 本店积分 5%", "booking" in cards and "5%" in txt, txt)
    r = c.post("/api/ai-chat/daega/booking", json={"sid": sid2, "date": day, "time": "18:00", "party": 2}).json()
    tok2 = r["shop_link"].rsplit("/", 1)[1]
    alt = [f"{day} 19:30", f"{day} 20:00"]
    rr = c.post(f"/api/ai-chat/shop/{tok2}", json={"action": "reschedule", "times": alt})
    check("店方提出新时间", rr.json().get("status") == "reschedule_proposed", rr.text)
    m = poll(c, "daega", sid2)["messages"][-1]
    check("客人收到可点的新时间", m["kind"] == "reschedule" and m["cards"][0]["alt_times"] == alt, m)
    bad = c.post(f"/api/ai-chat/daega/booking/{r['booking_no']}/pick", json={"sid": sid2, "time": f"{day} 23:00"})
    check("不能选店方没给的时间", bad.status_code == 400)
    ok = c.post(f"/api/ai-chat/daega/booking/{r['booking_no']}/pick", json={"sid": sid2, "time": alt[0]}).json()
    check("客人点一下 → 直接确认", ok["message"]["cards"][0]["type"] == "confirmed" and ok["message"]["cards"][0]["time"] == "19:30", ok)
    check("别人的 sid 不能动这个预约", c.post(f"/api/ai-chat/daega/booking/{r['booking_no']}/cancel", json={"sid": sid}).status_code in (401, 404))
    cc = c.post(f"/api/ai-chat/daega/booking/{r['booking_no']}/cancel", json={"sid": sid2}).json()
    check("客人取消 → 提醒全部撤销 + 通知店里", "已帮您取消" in cc["message"]["body"] and
          q("SELECT count(*) FROM ai_jobs j JOIN ai_bookings b ON b.id=j.booking_id WHERE b.no=%s AND j.status='pending'", (r["booking_no"],))[0][0] == 0)
    r = c.post("/api/ai-chat/daega/booking", json={"sid": sid2, "date": day, "time": "18:00", "party": 2}).json()
    tok3 = r["shop_link"].rsplit("/", 1)[1]
    c.post(f"/api/ai-chat/shop/{tok3}", json={"action": "decline", "reason": "만석"})
    m = poll(c, "daega", sid2)["messages"][-1]
    check("店方「불가」→ AI 道歉并直接给新的订位卡", m["kind"] == "decline" and m["cards"][0]["type"] == "booking", m)

    # ---------- 5. 未到店 ----------
    sid3 = c.post("/api/ai-chat/daega/session", json={}).json()["sid"]
    r = c.post("/api/ai-chat/daega/booking", json={"sid": sid3, "date": day, "time": "12:00", "party": 3}).json()
    c.post(f"/api/ai-chat/shop/{r['shop_link'].rsplit('/', 1)[1]}", json={"action": "confirm"})
    slot3 = datetime.datetime.fromisoformat(f"{day}T12:00:00").replace(tzinfo=KST)
    tick(c, slot3 + datetime.timedelta(minutes=31))
    m = poll(c, "daega", sid3)["messages"]
    check("过了预约时间 30 分钟没签到 → AI 主动问还来不来", any(x["kind"] == "noshow_check" for x in m))
    tick(c, slot3 + datetime.timedelta(hours=3, minutes=1))
    check("3 小时后标记 no_show（供结算/统计）", q("SELECT status FROM ai_bookings WHERE no=%s", (r["booking_no"],))[0][0] == "no_show")
    c.post("/api/ai-chat/_jobs/tick", json={"reset_clock": True})
    os.environ.pop("AI_CHAT_DEV", None)


if __name__ == "__main__":
    main()
