"""自营店铺 AI 即时客服（Dayone 皮肤科 / 元祖咸草酱蟹 / 崔家の大家烤肉）

- 与会员私信（chat.py / friends.py）分开：没有「对方回复前最多 3 条」限制，AI 即时回复。
- 开场自动声明 AI 身份（人工智能基本法第 31 条）。
- 只按店铺知识库回答；知识库里没有的（价格、活动、术语、优势）一律说「我去和店里确认」，标记 待商家提供。
- 回答以 SSE 流式返回；预约、路线以卡片形式内嵌在聊天里。
- 有 DEEPSEEK_API_KEY 且 AI_CHAT_LLM=1 时由大模型改写措辞（逐句过滤价格与违禁词）；默认用规则引擎，保证不编造。
- 预约申请、转人工目前存内存（本地演示）；上线前改为数据库表，见方案 Page。
"""
from __future__ import annotations

import asyncio, datetime, json, os, re, secrets, time
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse

router = APIRouter()
BASE = os.path.dirname(os.path.abspath(__file__))
KST = datetime.timezone(datetime.timedelta(hours=9))
TBD = "待商家提供"

FORBIDDEN = ["保证效果", "包效果", "百分百", "100%", "无副作用", "零风险", "无风险", "永久", "根治", "包满意",
             "立竿见影", "最好", "第一", "唯一", "首选", "全网最低"]


def _food(fid):
    try:
        with open(os.path.join(BASE, "static", "food.json"), encoding="utf-8") as f:
            d = json.load(f)
    except Exception:  # noqa: BLE001
        return {}
    items = d.get("items") if isinstance(d, dict) else d
    if isinstance(d, dict) and not items:
        for v in d.values():
            if isinstance(v, list):
                items = v
                break
    for x in items or []:
        if isinstance(x, dict) and x.get("id") == fid:
            return x
    return {}


def _restaurant(fid, slug, short):
    f = _food(fid)
    return {
        "slug": slug, "kind": "food", "name": f.get("name_zh") or short, "short": short,
        "name_ko": f.get("name_ko") or "", "address_ko": f.get("address") or "",
        "dest_station_ko": (f.get("station") or "").replace("역", ""),
        "walk_from_station": f.get("transport") or "",
        "hours": f.get("hours") or "", "map_query": f.get("map_query") or f.get("name_ko") or short,
        "intro": f.get("desc") or "", "tips": f.get("tips") or [],
        "items": [],                       # 价格表：待商家提供（来自店铺页价格表）
        "offers": [],                      # 本月活动：待商家提供
        "facts": [],                       # 「为什么选我们」只放可核实事实
        "points": {"rate_text": "消费额 5%", "expiry_months": 6},
        "source": f.get("source_note") or "food.json",
    }


def build_kb():
    kb = {
        "dayone": {
            "slug": "dayone", "kind": "clinic", "name": "DAYONE CLINIC 데이원의원", "short": "DAYONE 皮肤科",
            "name_ko": "데이원의원", "address_ko": "서울 서초구 강남대로 437 대원빌딩 5층 (1층 스타약국)",
            "dest_station_ko": "강남",
            "walk_from_station": "2号线江南站10号出口，或9号线/新盆唐线新论岘站8号出口，步行约300米（诊所官网介绍）。大元大厦5层，1层是 Star 药局。",
            "hours": "周一/二/五 10:30–21:00；周三/四 10:30–20:00；周六 10:30–16:00；工作日午休 13:00–14:00；周日及法定节假日休诊（诊所官网，待诊所确认）",
            "map_query": "데이원의원 강남대로 437",
            "intro": "以埋线提升为核心，同时提供联合提升、填充及皮肤诊疗（诊所官网介绍）。",
            "items": [{"name": n, "aliases": a, "price": None} for n, a in [
                ("热玛吉", ["thermage", "써마지"]), ("超声刀（Ulthera）", ["ulthera", "울쎄라", "超声刀"]),
                ("埋线提升", ["实线", "线雕", "thread", "실리프팅"]), ("Shrink 超声提升", ["shrink", "슈링크"]),
                ("水光类注射", ["水光", "skinbooster"]), ("丽珠兰（Rejuran）", ["rejuran", "리쥬란", "丽珠兰"]),
                ("皮秒", ["picosecond", "pico", "피코"]), ("LDM", ["ldm"])]],
            "offers": [],
            "facts": ["获得韩国保健福祉部“外国患者接诊医疗机构评价认证（KAHF）”，有效期 2026-11-01 至 2030-10-31（官网）",
                      "官网称可提供中文、英语、日语翻译，从咨询到术后护理协助沟通",
                      "官网称由面诊医生先评估，再由面诊医生亲自操作并跟进恢复",
                      "江南站10号出口步行约300米（官网）"],
            "points": {"rate_text": "普通项目 10%、活动项目 5%", "expiry_months": 12},
            "source": "/workspace/dayone/copy_zh.md（诊所官网自述，2026-11-28 整理）",
        },
        "hamcho": _restaurant("hamcho-myeongdong", "hamcho", "元祖咸草酱蟹"),
        "daega": _restaurant("daega-myeongdong", "daega", "崔家の大家烤肉"),
    }
    for s in kb.values():
        q = quote(s["map_query"])
        s["maps"] = {
            "naver": "https://map.naver.com/p/search/" + q,
            "kakao": "https://map.kakao.com/link/search/" + q,
            "amap": "https://uri.amap.com/search?keyword=" + q + "&callnative=1",
        }
    return kb


KB = build_kb()
BOOKINGS: dict = {}
HANDOFFS: list = []


def greeting(s):
    if s["kind"] == "clinic":
        return (f"您好！我是 {s['short']} 的中文智能助手（AI），由旅韩助手代为运营。"
                "我可以帮您看本月活动、价格、预约和路线；是否适合、副作用等医疗问题由医生面诊解答。需要真人可以随时点右上角「转人工」。")
    return (f"您好！我是 {s['short']} 的中文智能助手（AI），由旅韩助手代为运营。"
            "订位、菜单价格、怎么走都可以问我，需要真人可以随时点右上角「转人工」。")


def chips(s):
    return ["本月活动", "价格", "怎么预约", "怎么走", "为什么选我们"]


def public_meta(s):
    return {"slug": s["slug"], "kind": s["kind"], "name": s["name"], "short": s["short"], "greeting": greeting(s),
            "chips": chips(s), "address_ko": s["address_ko"], "maps": s["maps"], "dest_station_ko": s["dest_station_ko"],
            "walk_from_station": s["walk_from_station"], "map_query": s["map_query"],
            "items": [i["name"] for i in s["items"]], "points": s["points"]}


# ---------------- 规则引擎：只用知识库 ----------------
INTENTS = [
    ("human", r"人工|真人|客服|投诉|退款|退钱"),
    ("medical", r"副作用|适合我|适不适合|疼不疼|会不会疼|过敏|怀孕|哺乳|吃药|用药|恢复期|红肿|禁忌|效果"),
    ("route", r"怎么走|怎么去|路线|在哪|地址|交通|地铁|打车|出租车|坐车|导航"),
    ("offer", r"活动|折扣|优惠|打折|特价|便宜点"),
    ("price", r"价格|多少钱|价目|费用|收费|人均|菜单"),
    ("booking", r"预约|订位|订座|预订|怎么约|约一下|想约|几点可以"),
    ("why", r"优势|为什么选|好在哪|比别的|区别|靠谱"),
    ("term", r"是啥|是什么|什么意思|啥意思"),
]
SPLIT = re.compile(r"[？?。！!；;\n]+")


def detect(text):
    parts = [p.strip() for p in SPLIT.split(text or "") if p.strip()] or [text or ""]
    out = []
    for p in parts:
        hit = None
        for name, pat in INTENTS:
            if re.search(pat, p, re.I):
                hit = name
                break
        out.append((hit or "other", p))
    return out


def find_item(s, word):
    w = (word or "").lower()
    for it in s["items"]:
        if w and (w in it["name"].lower() or any(w == a.lower() or w in a.lower() for a in it["aliases"])):
            return it
    return None


def term_of(part):
    m = re.search(r"([A-Za-z][A-Za-z0-9\- ]{1,20}|[\u4e00-\u9fff]{2,8})\s*(?:是啥|是什么|什么意思|啥意思)", part)
    return (m.group(1).strip() if m else "").strip()


def answer(s, text, state):
    """返回 (文字段落列表, 卡片列表, 新状态)"""
    paras, cards = [], []
    clinic = s["kind"] == "clinic"
    if state.get("await") == "origin":
        cards.append({"type": "route", "origin": text.strip()[:40]})
        paras.append(f"好的，我按「{text.strip()[:40]}」出发帮您查去 {s['short']} 的路线，结果在下面的卡片里。")
        return paras, cards, {}
    new_state = {}
    seen = set()
    for intent, part in detect(text):
        if intent in seen and intent != "term":
            continue
        seen.add(intent)
        if intent == "human":
            paras.append("好的，我这就帮您转人工客服。人工接入前您可以继续留言，我会把聊天记录一起交给同事。")
            cards.append({"type": "handoff"})
        elif intent == "medical":
            paras.append("这个需要医生判断，我不能替医生回答，也不能承诺效果。我会把您的问题记下来，转给诊所在面诊时重点说明。"
                         if clinic else "这个问题我需要和店里确认后再回复您。")
            cards.append({"type": "handoff", "reason": "medical" if clinic else "unknown"})
        elif intent == "route":
            paras.append(f"可以！请问您从哪里出发？发酒店名、地铁站或地址都行（比如「明洞站」）。我查好路线后给您一张路线卡。"
                         f"{'诊所' if clinic else '店'}的韩文地址是：{s['address_ko']}，打车时直接给司机看就行。")
            cards.append({"type": "origin_ask"})
            new_state = {"await": "origin"}
        elif intent == "offer":
            if s["offers"]:
                paras.append("本月活动：\n" + "\n".join("· " + o for o in s["offers"]))
            else:
                paras.append(f"本月活动{('诊所' if clinic else '店里')}还没有发给我（{TBD}），我先帮您问一下，确认后第一时间告诉您。"
                             "我不会自己编折扣。")
                cards.append({"type": "ask_shop", "topic": "本月活动"})
        elif intent == "price":
            priced = [i for i in s["items"] if i.get("price")]
            if priced:
                paras.append("按店里价目表：\n" + "\n".join(f"· {i['name']} ₩{i['price']:,}" for i in priced))
            elif clinic:
                paras.append("诊所官网列出的项目有：" + "、".join(i["name"] for i in s["items"]) +
                             f"。具体价格诊所还没给我（{TBD}），我去确认。最终价格以医生面诊后的方案为准。")
                cards.append({"type": "ask_shop", "topic": "价目表"})
            else:
                paras.append(f"菜单价格店里还没同步给我（{TBD}），我去问店里，避免报错价。" +
                             (("店里介绍：" + s["tips"][0]) if s["tips"] else ""))
                cards.append({"type": "ask_shop", "topic": "菜单价格"})
        elif intent == "booking":
            if clinic:
                paras.append("预约很简单：在下面卡片里选日期、时间、想了解的项目和是否需要中文翻译，我把申请发给诊所负责预约的室长，"
                             "诊所确认后通过消息通知您（营业时间内一般较快）。到店后扫诊所柜台的码完成核销。")
            else:
                paras.append("订位很简单：在下面卡片里填日期、时间和人数，我发给店里确认，确认后通知您。到店扫柜台的码核销即可。")
            paras.append(f"到店消费核销后可获得本店积分（{s['points']['rate_text']}），只能在本店抵扣，不能提现或转让，"
                         f"有效期 {s['points']['expiry_months']} 个月。")
            cards.append({"type": "booking"})
        elif intent == "why":
            if s["facts"]:
                paras.append(f"我不和其他{'诊所' if clinic else '店'}做比较，只说可以核实的情况：\n" + "\n".join("· " + f for f in s["facts"]))
            else:
                paras.append(f"店里的特色资料还没整理给我（{TBD}），我只能先告诉您公开介绍：{s['intro'][:80]}…")
        elif intent == "term":
            t = term_of(part)
            it = find_item(s, t) if t else None
            if it:
                paras.append(f"「{t}」对应诊所项目「{it['name']}」。项目细节和是否适合您，请以医生面诊说明为准。")
            else:
                paras.append(f"「{t or part}」在{('诊所' if clinic else '店里')}给我的资料里没有找到（{TBD}），"
                             "我去确认这是不是店里的项目，确认后再告诉您，不乱猜。")
                cards.append({"type": "ask_shop", "topic": f"{t or part} 是什么"})
        else:
            if re.search(r"^(你好|您好|hi|hello|在吗)", part, re.I):
                paras.append("您好！想先了解本月活动、价格、预约还是路线？点上面的按钮也可以。")
            else:
                paras.append("这个问题我手上的资料里没有，我去和店里确认后回复您。")
                cards.append({"type": "ask_shop", "topic": part[:30]})
    # 去重卡片
    uniq, keys = [], set()
    for c in cards:
        k = (c["type"], c.get("topic"))
        if k not in keys:
            keys.add(k)
            uniq.append(c)
    return paras, uniq, new_state


def guard_out(text, s):
    """出站过滤：违禁词替换；知识库外的价格数字一律拦截。"""
    for w in FORBIDDEN:
        text = text.replace(w, "")
    known = {str(i["price"]) for i in s["items"] if i.get("price")}
    def chk(m):
        num = re.sub(r"[^\d]", "", m.group(0))
        return m.group(0) if num in known or any(num == k.replace(",", "") for k in known) else "（价格以店里价目表为准）"
    return re.sub(r"(₩\s?[\d,]{3,}|[\d,]{3,}\s?(?:韩元|원|元|块))", chk, text)


async def llm_rewrite(s, user_text, draft):
    """可选：大模型只负责把规则草稿说得更自然，不允许新增事实。默认关闭。"""
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not key or os.environ.get("AI_CHAT_LLM") != "1":
        return None
    import httpx
    sys = ("你是店铺的中文智能助手（AI）。把【草稿】改写得更自然亲切，保持简短。严禁新增草稿里没有的价格、折扣、优势、医疗判断或效果承诺；"
           "草稿说「待商家提供」或「去确认」的地方必须保留这个意思。只输出改写后的中文。")
    body = {"model": os.environ.get("AI_CHAT_MODEL", "deepseek-flash"), "stream": False, "temperature": 0.3,
            "messages": [{"role": "system", "content": sys}, {"role": "user", "content": f"客人：{user_text}\n【草稿】{draft}"}]}
    try:
        async with httpx.AsyncClient(timeout=12) as c:
            r = await c.post("https://api.deepseek.com/chat/completions", json=body, headers={"Authorization": "Bearer " + key})
            out = r.json()["choices"][0]["message"]["content"].strip()
            return guard_out(out, s) if out else None
    except Exception:  # noqa: BLE001
        return None


def _shop(slug):
    s = KB.get(slug)
    if not s:
        raise HTTPException(404, "店铺不存在")
    return s


@router.get("/ai/{slug}")
def p_ai_chat(slug: str):
    _shop(slug)
    return FileResponse(os.path.join(BASE, "static", "ai-chat.html"), headers={"Cache-Control": "no-cache"})


@router.get("/api/ai-chat/{slug}/meta")
def api_meta(slug: str):
    return public_meta(_shop(slug))


@router.post("/api/ai-chat/{slug}/stream")
async def api_stream(slug: str, req: Request):
    s = _shop(slug)
    try:
        d = await req.json()
    except Exception:  # noqa: BLE001
        d = {}
    text = str(d.get("text") or "").strip()[:300]
    if not text:
        raise HTTPException(400, "请输入问题")
    state = d.get("state") if isinstance(d.get("state"), dict) else {}
    paras, cards, new_state = answer(s, text, state)
    draft = "\n\n".join(paras)
    rewritten = await llm_rewrite(s, text, draft)
    final = guard_out(rewritten or draft, s)

    async def gen():
        yield "event: start\ndata: {}\n\n"
        await asyncio.sleep(0.35)          # 「正在输入」
        i = 0
        while i < len(final):
            n = 3 if final[i] != "\n" else 1
            yield "event: delta\ndata: " + json.dumps({"t": final[i:i + n]}, ensure_ascii=False) + "\n\n"
            i += n
            await asyncio.sleep(0.018)
        for c in cards:
            yield "event: card\ndata: " + json.dumps(c, ensure_ascii=False) + "\n\n"
        yield "event: done\ndata: " + json.dumps({"state": new_state, "engine": "llm" if rewritten else "kb"}) + "\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def shop_message_ko(s, b):
    lines = [f"[여한도우미] 신규 예약 요청 #{b['no']}", "",
             f"고객: {b['name'] or '미기재'} / 중국 관광객 / {b['party']}명",
             f"희망 일시: {b['date']} {b['time']}"]
    if s["kind"] == "clinic":
        lines += [f"상담 희망 항목: {b['item'] or '상담 후 결정'} (최종 금액은 원장님 상담 후 결정)",
                  f"중국어 통역 필요: {'예' if b.get('interp') else '아니오'}"]
    else:
        lines += [f"룸 희망: {'예' if b.get('room') else '아니오'}"]
    if b.get("note"):
        lines += [f"고객 메모: {b['note']}"]
    lines += ["", "아래 링크에서 [확정] / [시간 변경] / [불가] 중 선택해 주세요.", "{확인 링크}",
              "※ 본 예약은 여한도우미 AI 상담을 통해 접수되었습니다."]
    return "\n".join(lines)


@router.post("/api/ai-chat/{slug}/booking")
async def api_booking(slug: str, req: Request):
    s = _shop(slug)
    d = await req.json()
    date, tm = str(d.get("date") or ""), str(d.get("time") or "")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) or not re.fullmatch(r"\d{2}:\d{2}", tm):
        raise HTTPException(400, "请选择日期和时间")
    try:
        party = max(1, min(30, int(d.get("party") or 1)))
    except (TypeError, ValueError):
        party = 1
    if datetime.date.fromisoformat(date) < datetime.datetime.now(KST).date():
        raise HTTPException(400, "日期不能早于今天")
    item = str(d.get("item") or "")[:40]
    if item and s["kind"] == "clinic" and item not in [i["name"] for i in s["items"]] + ["面诊后决定"]:
        raise HTTPException(400, "项目不在诊所项目列表里")
    b = {"no": "LH" + datetime.datetime.now(KST).strftime("%m%d") + secrets.token_hex(2).upper(), "shop": slug,
         "date": date, "time": tm, "party": party, "item": item, "interp": bool(d.get("interp")), "room": bool(d.get("room")),
         "name": re.sub(r"[^A-Za-z \u4e00-\u9fff]", "", str(d.get("name") or ""))[:30],
         "note": str(d.get("note") or "")[:120], "status": "requested", "hold_until": time.time() + 7200}
    BOOKINGS[b["no"]] = b
    return {"ok": True, "booking_no": b["no"], "status": "requested", "hold_minutes": 120,
            "shop_message_ko": shop_message_ko(s, b)}


@router.post("/api/ai-chat/{slug}/handoff")
async def api_handoff(slug: str, req: Request):
    s = _shop(slug)
    try:
        d = await req.json()
    except Exception:  # noqa: BLE001
        d = {}
    HANDOFFS.append({"shop": slug, "reason": str(d.get("reason") or "user")[:30], "at": time.time()})
    return {"ok": True, "message": f"已为您转接 {s['short']} 的人工客服，营业时间内会尽快回复；聊天记录已一并转交。"}
