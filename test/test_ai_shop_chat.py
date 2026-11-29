"""AI 店铺客服：只按知识库回答、不编造价格/活动/术语，流式与卡片、预约申请。"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from fastapi import FastAPI
from fastapi.testclient import TestClient
import ai_shop_chat as A

app = FastAPI(); app.include_router(A.router); c = TestClient(app)
fails = 0
def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name); fails += 0 if ok else 1

def ask(slug, text, state=None):
    r = c.post(f"/api/ai-chat/{slug}/stream", json={"text": text, "state": state or {}})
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
check("多问：路线先问出发地", "从哪里出发" in t and "origin_ask" in cards and st["state"] == {"await": "origin"})
check("onda 不在资料 → 待商家提供", "onda" in t and "没有找到" in t)
check("优势只讲官网事实、不比较", "做比较" in t and "KAHF" in t)
check("折扣 → 待商家提供", t.count("待商家提供") >= 2)
check("没有编造价格数字", "₩" not in t)
t, cards, st = ask("dayone", "明洞站", {"await": "origin"})
check("给出发地 → 路线卡", "route" in cards and st["state"] == {})
t, cards, _ = ask("dayone", "超声刀是什么")
check("知识库里的术语可以对应", "超声刀（Ulthera）" in t)
t, cards, _ = ask("dayone", "做完有副作用吗")
check("医疗问题转人工", "handoff" in cards and "医生" in t)
t, cards, _ = ask("hamcho", "4个人多少钱")
check("饭店价格未同步 → 不报价", "待商家提供" in t and "₩" not in t)
t, cards, _ = ask("daega", "订位")
check("饭店订位 → 卡片 + 积分 5% 本店使用", "booking" in cards and "5%" in t and "不能提现或转让" in t)
check("出站过滤拦截未知价格", "价格以店里价目表为准" in A.guard_out("这个 ₩99,000", A.KB["dayone"]))
check("出站过滤去掉违禁词", "保证效果" not in A.guard_out("保证效果", A.KB["dayone"]))
r = c.post("/api/ai-chat/dayone/booking", json={"date": "2099-12-09", "time": "15:00", "party": 1, "item": "皮秒", "interp": True, "name": "WANG"})
check("诊所预约申请 + 韩文模板", r.status_code == 200 and "신규 예약 요청" in r.json()["shop_message_ko"] and "통역 필요: 예" in r.json()["shop_message_ko"])
r = c.post("/api/ai-chat/dayone/booking", json={"date": "2099-12-09", "time": "15:00", "item": "瞎编项目"})
check("拒绝知识库外项目", r.status_code == 400)
r = c.post("/api/ai-chat/dayone/booking", json={"date": "2000-01-01", "time": "15:00"})
check("拒绝过去日期", r.status_code == 400)
check("页面路由", c.get("/ai/dayone").status_code == 200 and c.get("/ai/nope").status_code == 404)
print("FAILS", fails); sys.exit(1 if fails else 0)
