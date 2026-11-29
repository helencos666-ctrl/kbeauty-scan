"""AI 店铺客服：只按知识库回答、不编造价格/活动/术语，流式与卡片、预约申请（规则引擎，不调大模型）。
需要 Postgres：AI_CHAT_TEST_DB（默认本地 postgresql://box@127.0.0.1:55433/aichat_test）。"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATABASE_URL"] = os.environ.get("AI_CHAT_TEST_DB", "postgresql://box@127.0.0.1:55433/aichat_test")
os.environ.pop("DEEPSEEK_API_KEY", None)
os.environ.pop("AI_CHAT_DEV", None)
from fastapi import FastAPI
from fastapi.testclient import TestClient
import ai_shop_chat as A

app = FastAPI(); app.include_router(A.router); c = TestClient(app)
fails = 0
def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name); fails += 0 if ok else 1

SID = {}
def sid(slug, new=False):
    if new or slug not in SID:
        SID[slug] = c.post(f"/api/ai-chat/{slug}/session", json={}).json()["sid"]
    return SID[slug]

def ask(slug, text, new=False):
    r = c.post(f"/api/ai-chat/{slug}/stream", json={"text": text, "sid": sid(slug, new)})
    txt, cards, done = "", [], {}
    for blk in r.text.split("\n\n"):
        if not blk.strip(): continue
        ev = blk.split("\n")[0][7:]; data = json.loads(blk.split("\n")[1][6:])
        if ev == "delta": txt += data["t"]
        elif ev == "card": cards.append(data)
        elif ev == "done": done = data
    return txt, [x["type"] for x in cards], done

HOST = {"dayone": "Dayone·小D", "hamcho": "咸草酱蟹·小蟹", "daega": "大家烤肉·小烤"}
NICK = {"dayone": "小D", "hamcho": "小蟹", "daega": "小烤"}
for s in ("dayone", "hamcho", "daega"):
    m = c.get(f"/api/ai-chat/{s}/meta").json()
    check(f"{s} 店长名称", m["host_name"] == HOST[s] and m["assistant_nickname"] == NICK[s] and m["host_name"] in m["greeting"])
    check(f"{s} 开场不出现 AI/平台/转人工字样", "AI" not in m["greeting"] and "旅韩助手" not in m["greeting"] and "官方" not in m["greeting"] and "转人工" not in m["greeting"] and "小韩" not in m["greeting"])
    check(f"{s} 有本店头像", m["avatar"].startswith("/static/") and "icon-" not in m["avatar"])
    check(f"{s} 快捷按钮", m["chips"] == ["本月活动", "价格", "怎么预约", "怎么走", "为什么选我们"])
    check(f"{s} 有韩文地址和地图链接", m["address_ko"] and m["maps"]["naver"].startswith("https://map.naver.com"))

check("新店从店名派生两字昵称，不共用小韩",
      A.derive_nickname("釜山海鲜汤", "haesundang") == "小汤" and
      A.derive_nickname("Sunny Chicken", "sunny") == "小S" and
      A.derive_nickname("明洞炸鸡店", "fried") == "小鸡" and
      len({A.derive_nickname("海鲜汤","a"), A.derive_nickname("Sunny Chicken","b"), A.derive_nickname("炸鸡店","c")}) == 3 and
      "小韩" not in (A.derive_nickname("海鲜汤","a") + A.derive_nickname("Sunny Chicken","b") + A.host_name({"slug":"newshop","brand":"弘大咖啡","kind":"food","name":"弘大咖啡","short":"弘大咖啡"})))
os.environ["AI_CHAT_SETTINGS_KEY"] = "test-settings-key"
r = c.get("/api/ai-chat/hamcho/settings")
check("无密钥不能读设置", r.status_code == 401)
r = c.post("/api/ai-chat/hamcho/settings", json={"assistant_nickname": "蟹蟹"}, headers={"X-Shop-Key": "test-settings-key"})
check("可在设置里改昵称", r.status_code == 200 and r.json()["assistant_nickname"] == "蟹蟹" and r.json()["host_name"] == "咸草酱蟹·蟹蟹")
check("改完后开场用新昵称", c.get("/api/ai-chat/hamcho/meta").json()["host_name"] == "咸草酱蟹·蟹蟹")
r = c.post("/api/ai-chat/hamcho/settings", json={"assistant_nickname": "小蟹"}, headers={"X-Shop-Key": "test-settings-key"})
check("改回默认昵称", r.status_code == 200 and r.json()["host_name"] == "咸草酱蟹·小蟹")

t, cards, _ = ask("dayone", "皮肤科有什么活动")
check("活动未提供 → 待商家提供，不编折扣", "待商家提供" in t and "ask_shop" in cards)
t, cards, _ = ask("dayone", "怎么预约")
check("怎么预约 → 预约卡片", "booking" in cards and "室长" in t)
t, cards, st = ask("dayone", "去皮肤科怎么走？onda是啥？比别的皮肤科我们的优势是什么？又啥折扣？")
check("多问：路线先问出发地", "从哪里出发" in t and "origin_ask" in cards and st["engine"] == "kb")
check("onda 不在资料 → 待商家提供", "onda" in t and "没有找到" in t)
check("优势只讲官网事实、不比较", "做比较" in t and "KAHF" in t)
check("折扣 → 待商家提供", t.count("待商家提供") >= 2)
check("没有编造价格数字", "₩" not in t)
t, cards, st = ask("dayone", "明洞站")
check("给出发地 → 路线卡（会话状态存库）", "route" in cards)
t, cards, _ = ask("dayone", "超声刀是什么")
check("知识库里的术语可以对应", "超声刀（Ulthera）" in t)
t, cards, _ = ask("dayone", "做完有副作用吗")
check("医疗问题：口头跟进，不出现转人工卡片", "我确认一下马上回您" in t and "handoff" not in cards and "转人工" not in t and "转给" not in t)
t, cards, _ = ask("hamcho", "我要投诉，退款")
check("投诉/退款：口头跟进，不出现转人工", "我确认一下马上回您" in t and "handoff" not in cards and "转人工" not in t)
t, cards, _ = ask("hamcho", "你是真人吗")
check("认真问是不是真人 → 线上小助手，不称真人、不提AI/转人工",
      "线上小助手" in t and "第一时间" in t and "handoff" not in cards and "转人工" not in t and "AI" not in t and "真人" not in t)
# identity is user message not in reply - "真人" might not be in reply. Good.
t, cards, _ = ask("hamcho", "找人工客服")
check("客人要找人时不提供转人工", "转人工" not in t and "handoff" not in cards and ("跟进" in t or "跟我说" in t))
t, cards, _ = ask("hamcho", "有花生过敏能吃吗")
check("饭店过敏问题 → 去问店里，不转医疗", "ask_shop" in cards and "handoff" not in cards)
t, cards, _ = ask("hamcho", "4个人多少钱")
check("饭店价格未同步 → 不报价", "待商家提供" in t and "₩" not in t)
t, cards, _ = ask("daega", "订位")
check("饭店订位 → 卡片 + 积分 5% 本店使用", "booking" in cards and "5%" in t and "不能提现或转让" in t)
check("出站过滤拦截未知价格", "价格以店里价目表为准" in A.guard_out("这个 ₩99,000", A.KB["dayone"]))
check("出站过滤去掉违禁词", "保证效果" not in A.guard_out("保证效果", A.KB["dayone"]))
r = c.post("/api/ai-chat/dayone/booking", json={"sid": sid("dayone"), "date": "2099-12-09", "time": "15:00", "party": 1, "item": "皮秒", "interp": True, "name": "WANG"})
check("诊所预约申请（线上不把店方链接返回给客人）", r.status_code == 200 and "shop_link" not in r.json() and r.json()["message"]["cards"][0]["type"] == "pending")
b = {"no": "LH0000", "slot_at": A.datetime.datetime(2099, 12, 9, 15, 0, tzinfo=A.KST), "name": "WANG", "party": 1,
     "item": "皮秒", "item_kind": "regular", "interp": True, "note": ""}
ko = A.shop_message_ko(A.KB["dayone"], b, "https://x/ai/shop/t")
check("韩文模板：通译、普通/活动标记、确认链接", "신규 예약 요청" in ko and "통역 필요: 예" in ko and "[일반]" in ko and "https://x/ai/shop/t" in ko)
r = c.post("/api/ai-chat/dayone/booking", json={"sid": sid("dayone"), "date": "2099-12-09", "time": "15:00", "item": "瞎编项目"})
check("拒绝知识库外项目", r.status_code == 400)
r = c.post("/api/ai-chat/dayone/booking", json={"sid": sid("dayone"), "date": "2000-01-01", "time": "15:00"})
check("拒绝过去日期", r.status_code == 400)
r = c.post("/api/ai-chat/dayone/booking", json={"sid": "bogus", "date": "2099-12-09", "time": "15:00"})
check("无效会话不能下单", r.status_code == 401)
check("静默时段顺延到 08:30", A._quiet_shift(A.datetime.datetime(2026, 12, 1, 23, 10, tzinfo=A.KST)).strftime("%d %H:%M") == "02 08:30")
check("页面路由", c.get("/ai/dayone").status_code == 200 and c.get("/ai/nope").status_code == 404)
check("输入停顿随字数增加但有上限", A.typing_ms(10) < A.typing_ms(80) <= 1600 and A.typing_ms(0) == 400)
page = c.get("/ai/dayone").text
check("聊天页不露出 AI/官方/旅韩助手/转人工字样", "AI" not in page and "旅韩助手" not in page and "官方" not in page and "转人工" not in page)
check("设置页可打开", c.get("/ai/dayone/settings").status_code == 200)

import json, threading, time
import psycopg
from http.server import HTTPServer, BaseHTTPRequestHandler

def handoff_rows(sess):
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        return list(conn.execute("SELECT reason, shop, question, detail FROM ai_handoffs WHERE session_id=%s ORDER BY id", (sess,)))

# ---- 店主提醒：缺价格 + webhook ----
got = {}
class _Hook(BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        got["body"] = json.loads(self.rfile.read(n) or b"{}")
        self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
    def log_message(self, *args):
        pass
httpd = HTTPServer(("127.0.0.1", 0), _Hook)
threading.Thread(target=httpd.serve_forever, daemon=True).start()
os.environ["AI_CHAT_OWNER_WEBHOOK_URL"] = f"http://127.0.0.1:{httpd.server_address[1]}/alert"
t, cards, _ = ask("dayone", "皮秒大概多少钱？", new=True)
time.sleep(0.4)
rows = handoff_rows(sid("dayone"))
check("缺价格口头说马上回您", "我确认一下马上回您" in t and "转人工" not in t)
check("缺信息写入 owner_alert 并带上问题", any(r[0]=="owner_alert" and r[1]=="dayone" and "皮秒" in (r[2] or "") for r in rows), )
check("webhook 含店铺、问题和会话链接",
      got.get("body", {}).get("shop")=="dayone" and "皮秒" in (got["body"].get("question") or "") and
      got["body"].get("sid")==sid("dayone") and "/ai/dayone" in (got["body"].get("link") or ""))
httpd.shutdown()
os.environ.pop("AI_CHAT_OWNER_WEBHOOK_URL", None)
check("未配置通知渠道时只写日志", A.notify_owner({"shop":"dayone","question":"测试","sid":"s","link":"/ai/dayone?sid=s"}) == "log")
rows = handoff_rows(sid("dayone"))  # medical was earlier on a different sid? dayone sid was reused then new=True reset
# 投诉会话应有 owner_alert + complaint
comp_sid = sid("hamcho")
# 上面已对 hamcho 问过投诉
rows_h = handoff_rows(comp_sid)
check("投诉在后台静默标记 complaint 和 owner_alert",
      {r[0] for r in rows_h} >= {"complaint", "owner_alert"})

# ---- 周末预约 ----
sun = A.datetime.datetime(2026, 12, 6, 11, 0, tzinfo=A.KST)  # Sunday
A._CLOCK["offset"] = sun - A.datetime.datetime.now(A.KST)
try:
    t, cards, _ = ask("hamcho", "预约成功了吗？", new=True)
    check("周末无预约时说明还没有记录，不假称已确认", "预约记录" in t or "还没" in t)
    t, cards, _ = ask("hamcho", "想订周六晚上4个人")
    check("周末提出订位 → 告知周一确认", "周末店里休息哦" in t and "周一" in t and "booking" in cards)
    r = c.post("/api/ai-chat/hamcho/booking", json={"sid": sid("hamcho"), "date": "2099-12-09", "time": "19:00", "party": 4, "name": "WANG"})
    check("周末提交预约也说明周一再确认", r.status_code == 200 and "周末店里休息哦" in r.json()["message"]["body"] and "周一" in r.json()["message"]["body"])
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        conn.execute("UPDATE ai_bookings SET status='confirmed', confirmed_at=now() WHERE no=%s", (r.json()["booking_no"],))
        conn.commit()
    t, cards, _ = ask("hamcho", "预约成功了吗？")
    check("店里已确认则转达结果，不再说周末再等", "已经确认" in t and "周末店里休息" not in t)
    c.post("/api/ai-chat/hamcho/settings", json={"weekend_can_reply": True}, headers={"X-Shop-Key": "test-settings-key"})
    t, cards, _ = ask("hamcho", "想再订位")
    check("打开周末可回复后不再说周末休息", "周末店里休息" not in t and "booking" in cards)
    c.post("/api/ai-chat/hamcho/settings", json={"weekend_can_reply": False, "assistant_nickname": "小蟹"},
           headers={"X-Shop-Key": "test-settings-key"})
finally:
    A._CLOCK["offset"] = A.datetime.timedelta(0)

# 线上全站 CSP 只放行带 nonce 的脚本：客服页、店家确认页、设置页的内联脚本都要带 nonce
import re as _re
for _path in ("/ai/hamcho", "/ai/dayone", "/ai/hamcho/settings"):
    _r = c.get(_path)
    _csp = _r.headers.get("content-security-policy", "")
    _m = _re.search(r"'nonce-([^']+)'", _csp)
    _tags = _re.findall(r"<script[^>]*>", _r.text)
    check(f"{_path} 带 CSP nonce，内联脚本可运行", _r.status_code == 200 and bool(_m) and bool(_tags) and all(('nonce="%s"' % _m.group(1)) in t for t in _tags))
    check(f"{_path} 不用 javascript: 链接", "javascript:" not in _r.text)
print("FAILS", fails); sys.exit(1 if fails else 0)
