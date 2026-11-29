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

for s in ("dayone", "hamcho", "daega"):
    m = c.get(f"/api/ai-chat/{s}/meta").json()
    check(f"{s} 开场声明 AI", "智能助手（AI）" in m["greeting"])
    check(f"{s} 快捷按钮", m["chips"] == ["本月活动", "价格", "怎么预约", "怎么走", "为什么选我们"])
    check(f"{s} 有韩文地址和地图链接", m["address_ko"] and m["maps"]["naver"].startswith("https://map.naver.com"))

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
check("医疗问题转人工", "handoff" in cards and "医生" in t)
t, cards, _ = ask("hamcho", "我要投诉，退款")
check("投诉/退款转人工", "handoff" in cards and "人工" in t)
t, cards, _ = ask("hamcho", "找人工客服")
check("普通要人工 → AI 继续全程负责，不转", "handoff" not in cards and "全程" in t)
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
print("FAILS", fails); sys.exit(1 if fails else 0)
