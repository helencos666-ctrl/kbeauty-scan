"""自营店铺即时客服（Dayone 皮肤科 / 元祖咸草酱蟹 / 崔家の大家烤肉）

- 与会员私信（chat.py / friends.py）分开：没有「对方回复前最多 3 条」限制，即时回复。
- 每家店有自己的可爱昵称（可在店家设置里改）；开场不出现「AI」「转人工」或平台字样。
- 只按店铺知识库回答；知识库里没有的（价格、活动、术语、优势）告诉客人「我确认一下马上回您」，并静默通知平台负责人。
- 回答以 SSE 流式返回；预约、路线以卡片形式内嵌在聊天里。
- 全程负责：咨询 → 推荐 → 路线 → 预约 → 提醒 → 到店签到 → 回访；店里/室长只点 确定/改时间/不可以。
- 投诉、退款、医疗问题不在聊天里提「转人工」，只说店里会跟进；后台静默记入 ai_handoffs。
- 周末或休息日问预约进度：默认告知「周末店里休息，周一确认」；店里已经回复的，转达店里的答复。可在设置里打开「周末也能回复」。
- 有 DEEPSEEK_API_KEY 时由 DeepSeek 流式生成（知识库 + 规则要点做依据，逐句过滤价格与违禁词）；
  没有 key 或调用失败时退回规则引擎原文，保证不编造。AI_CHAT_LLM=0 可强制关闭。
- 会话、消息、预约、定时任务（沉默追问、前一天/2 小时提醒、到店签到、D+1/D+7/D+30 回访）存 Postgres（DATABASE_URL），
  表名都以 ai_ 开头，与社区库共用连接串但互不影响。
"""
from __future__ import annotations

import asyncio, datetime, json, logging, os, re, secrets, time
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


def _restaurant(fid, slug, short, brand):
    f = _food(fid)
    cover = (f.get("cover") or "").split("?")[0]
    return {
        "slug": slug, "kind": "food", "name": f.get("name_zh") or short, "short": short,
        "brand": brand, "avatar": cover,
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
            "brand": "Dayone", "avatar": "/static/shop-photos/dayone-avatar.jpg",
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
        "hamcho": _restaurant("hamcho-myeongdong", "hamcho", "元祖咸草酱蟹", "咸草酱蟹"),
        "daega": _restaurant("daega-myeongdong", "daega", "崔家の大家烤肉", "大家烤肉"),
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


DOW = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DOW_CN = {"mon": "周一", "tue": "周二", "wed": "周三", "thu": "周四", "fri": "周五", "sat": "周六", "sun": "周日"}
DEFAULT_NICKNAMES = {"dayone": "小D", "hamcho": "小蟹", "daega": "小烤"}
NICK_KEYS = ["酱蟹", "烤肉", "皮肤科", "皮肤", "火锅", "海鲜", "咖啡", "蛋糕",
             "鸡", "蟹", "烤", "锅", "面", "鱼", "虾", "茶", "酒", "汤", "饼"]
NICK_SKIP = set("的之の店店铺舖馆館科院所堂楼樓家元祖崔明洞首尔와은이과점관  ")
FOLLOW_UP = "我确认一下马上回您"
IDENTITY_REPLY = "我是店里的线上小助手，店里确认的事我会第一时间帮您跟进哦"


def default_open_hours(slug, kind=None):
    if slug == "dayone":
        return {
            "mon": ["10:30", "21:00"], "tue": ["10:30", "21:00"],
            "wed": ["10:30", "20:00"], "thu": ["10:30", "20:00"],
            "fri": ["10:30", "21:00"], "sat": ["10:30", "16:00"], "sun": None,
            "break": ["13:00", "14:00"], "break_days": ["mon", "tue", "wed", "thu", "fri"],
        }
    if slug == "hamcho":
        return {d: ["11:30", "22:00"] for d in DOW}
    if slug == "daega":
        return {d: ["08:30", "24:00"] for d in DOW}
    hours = {d: ["10:00", "22:00"] for d in DOW}
    if kind == "clinic":
        hours["sun"] = None
    return hours


def derive_nickname(name, slug=""):
    """从店名取一个好听的两字昵称（小+关键字），各店不共用同一个名字。"""
    name = (name or "").strip()
    slug = (slug or "").strip()
    first = name.split()[0] if name else ""
    if first and re.match(r"^[A-Za-z0-9]", first) and not re.search(r"[\u4e00-\u9fff]", first):
        return "小" + first[0].upper()
    hits = []
    for kw in NICK_KEYS:
        pos = name.rfind(kw)
        if pos >= 0:
            hits.append((pos + len(kw), len(kw), kw))
    if hits:
        kw = max(hits)[2]
        if kw in ("皮肤科", "皮肤"):
            return "小肤"
        if kw == "烤肉":
            return "小烤"
        return "小" + kw[-1]
    chars = [c for c in name if "\u4e00" <= c <= "\u9fff" and c not in NICK_SKIP]
    if chars:
        return "小" + chars[-1]
    letter = next((c for c in slug if c.isalpha()), "")
    if letter:
        return "小" + letter.upper()
    if name:
        return "小" + name[-1]
    return "小店"


def assistant_nick(s):
    n = (s.get("assistant_nickname") or "").strip()
    if n:
        return n[:12]
    slug = s.get("slug") or ""
    if slug in DEFAULT_NICKNAMES:
        return DEFAULT_NICKNAMES[slug]
    return derive_nickname(s.get("brand") or s.get("short") or s.get("name") or "", slug)


def host_name(s):
    brand = s.get("brand") or s.get("short") or s.get("name") or "本店"
    return f"{brand}·{assistant_nick(s)}"


def greeting(s):
    who = host_name(s)
    if s["kind"] == "clinic":
        return f"您好，我是{who}。预约、怎么走直接跟我说就行～"
    return f"您好，我是{who}。订位、菜单、怎么走直接跟我说就行哈。"


def _hm(val):
    if not val:
        return None
    if str(val).startswith("24:00"):
        return 24 * 60
    try:
        h, m = map(int, str(val).split(":")[:2])
        return h * 60 + m
    except ValueError:
        return None


def open_hours(s):
    h = s.get("open_hours") or default_open_hours(s.get("slug") or "", s.get("kind"))
    return h if isinstance(h, dict) else default_open_hours(s.get("slug") or "", s.get("kind"))


def is_weekend(at=None):
    return (at or now()).astimezone(KST).weekday() >= 5


def staff_can_reply(s, at=None):
    """店员现在能不能确认预约。周末默认不能，除非设置了 weekend_can_reply。"""
    at = (at or now()).astimezone(KST)
    if is_weekend(at) and not s.get("weekend_can_reply"):
        return False
    key = DOW[at.weekday()]
    hours = open_hours(s)
    return hours.get(key) not in (None, [], "")


def next_staff_day_cn(s, at=None):
    at = (at or now()).astimezone(KST)
    for i in range(1, 8):
        t = at + datetime.timedelta(days=i)
        if staff_can_reply(s, t):
            return DOW_CN[DOW[t.weekday()]]
    return "上班后"


def closed_followup_text(s, at=None):
    at = at or now()
    nxt = next_staff_day_cn(s, at)
    if is_weekend(at):
        return f"周末店里休息哦，{nxt}上班确认好马上告诉您～"
    return f"今天店里休息哦，{nxt}上班确认好马上告诉您～"


def relay_booking(s, booking):
    """店里已经有答复时，把结果转给客人。"""
    if not booking:
        return None
    st = booking.get("status")
    slot = booking.get("slot_at")
    when = slot.astimezone(KST).strftime("%m月%d日 %H:%M") if slot else ""
    no = booking.get("no") or ""
    if st == "confirmed":
        return f"店里已经确认啦，时间是 {when}（#{no}），到时候见～"
    if st == "reschedule_proposed":
        alts = booking.get("alt_times") or []
        extra = "、".join(str(x) for x in alts[:4]) if alts else "店里给了新时间"
        return f"店里已经回了，想请您看这几个时间：{extra}。点一下就能定，不合适再告诉我。"
    if st == "declined":
        reason = booking.get("decline_reason") or ""
        tail = f"（{reason}）" if reason else ""
        return f"店里回了，这次约不上{tail}。您要不要换个时间？我帮您再问问。"
    if st == "cancelled":
        return f"这条预约（#{no}）已经取消了。要重新订的话直接跟我说就行。"
    return None


def chips(s):
    return ["本月活动", "价格", "怎么预约", "怎么走", "为什么选我们"]


def public_meta(s):
    return {"slug": s["slug"], "kind": s["kind"], "name": s["name"], "short": s["short"],
            "brand": s["brand"], "host_name": host_name(s), "assistant_nickname": assistant_nick(s),
            "avatar": s.get("avatar") or "",
            "greeting": greeting(s), "chips": chips(s), "address_ko": s["address_ko"], "maps": s["maps"],
            "dest_station_ko": s["dest_station_ko"], "walk_from_station": s["walk_from_station"],
            "map_query": s["map_query"], "items": [i["name"] for i in s["items"]], "points": s["points"]}


def typing_ms(n):
    """按回复长度估算「正在输入」停顿，避免秒回。"""
    n = n if isinstance(n, int) else len(n or '')
    return min(1600, 400 + max(0, n) * 16)


# ---------------- 规则引擎：只用知识库 ----------------
INTENTS = [
    ("complaint", r"投诉|退款|退钱|差评|太差|被坑|骗人|不满意"),
    ("identity", r"你是(不是)?(真人|人工|机器人|人工智能|智能助手|ai|AI)|是不是(真人|机器人|人工|ai|AI|人)|你是机器人|是ai吗|是AI吗|是真人吗|你是人吗|是不是人"),
    ("human", r"转人工|转店员|找人工|找真人|找店员|人工客服|接人工|要人工|帮我转人工"),
    ("medical", r"副作用|适合我|适不适合|疼不疼|会不会疼|过敏|怀孕|哺乳|吃药|用药|恢复期|红肿|禁忌|效果"),
    ("route", r"怎么走|怎么去|路线|在哪|地址|交通|地铁|打车|出租车|坐车|导航"),
    ("offer", r"活动|折扣|优惠|打折|特价|便宜点"),
    ("price", r"价格|多少钱|价目|费用|收费|人均|菜单"),
    ("booking_status", r"预约(成功|确认|好了|定了)|订(上|好|成功)了吗|确认了吗|有回(复|音)了吗|店里回了吗|约好了吗|订位成功|有没有确认"),
    ("booking", r"预约|订位|订座|预订|订吗|能订|想订|要订|帮我订|再订|订一个|订一位|怎么约|约一下|想约|几点可以|包间"),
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


CN_NUM = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _num(x):
    return int(x) if x.isdigit() else CN_NUM.get(x)


def booking_prefill(text):
    """从客人原话里预填订位卡：人数、日期（今天/明天/后天）、时间（晚上7点、19:30）。只填能确定的。"""
    out = {}
    m = re.search(r"(\d{1,2}|[一两二三四五六七八九十])\s*(?:个人|位|人|名)", text)
    if m and _num(m.group(1)):
        out["party"] = _num(m.group(1))
    off = {"今天": 0, "今晚": 0, "明天": 1, "明晚": 1, "后天": 2}
    for k, v in off.items():
        if k in text:
            out["date"] = (now() + datetime.timedelta(days=v)).strftime("%Y-%m-%d")
            break
    m = re.search(r"(\d{1,2})[:：](\d{2})", text) or re.search(r"(\d{1,2}|[一两二三四五六七八九十]{1,2})\s*点(半)?", text)
    if m:
        h = _num(m.group(1)) if m.group(1) in CN_NUM or m.group(1).isdigit() else None
        if m.group(1) == "十一":
            h = 11
        elif m.group(1) == "十二":
            h = 12
        if h is not None:
            mm = m.group(2) if (m.lastindex or 0) >= 2 and m.group(2) and m.group(2).isdigit() else ("30" if "半" in (m.group(0)) else "00")
            if h < 12 and re.search(r"晚上|下午|今晚|明晚|傍晚", text):
                h += 12
            if 0 <= h <= 23:
                out["time"] = f"{h:02d}:{mm}"
    if "包间" in text or "包厢" in text:
        out["room"] = True
    return out


def _booking_note(s, booking=None):
    """休息日预约说明：店里已回复则转达；待确认且店员休息则告知何时能确认。"""
    relayed = relay_booking(s, booking)
    if relayed:
        return relayed, False
    if booking and booking.get("status") == "requested" and not staff_can_reply(s):
        return closed_followup_text(s), True
    return None, not staff_can_reply(s)


def answer(s, text, state, booking=None):
    """返回 (文字段落列表, 卡片列表, 新状态)。booking 为当前会话中的预约（可能为空）。"""
    paras, cards = [], []
    clinic = s["kind"] == "clinic"
    if state.get("await") == "origin":
        cards.append({"type": "route", "origin": text.strip()[:40]})
        paras.append(f"好的，我按「{text.strip()[:40]}」出发帮您查去 {s['short']} 的路线，结果在下面的卡片里哦。")
        return paras, cards, {}
    new_state = {}
    seen = set()
    for intent, part in detect(text):
        if intent in seen and intent != "term":
            continue
        seen.add(intent)
        if intent == "complaint":
            paras.append(f"真抱歉给您添麻烦了。{FOLLOW_UP}，店里会跟进处理。")
            cards.append({"type": "handoff", "reason": "complaint"})
        elif intent == "identity":
            paras.append(IDENTITY_REPLY)
        elif intent == "human":
            paras.append("您直接跟我说就行，店里确认的事我会第一时间帮您跟进哦。")
        elif intent == "medical":
            paras.append(("这个得店里确认一下，我不能替医生判断，也不能承诺效果。" + FOLLOW_UP + "。")
                         if clinic else ("这个问题我先去和店里对一下，" + FOLLOW_UP + "。"))
            cards.append({"type": "handoff", "reason": "medical"} if clinic else {"type": "ask_shop", "topic": part[:30]})
        elif intent == "route":
            paras.append(f"可以呀，您从哪里出发呢？发酒店名、地铁站或地址都行。{'诊所' if clinic else '店'}的韩文地址是：{s['address_ko']}，打车时直接给司机看就行。")
            cards.append({"type": "origin_ask"})
            new_state = {"await": "origin"}
        elif intent == "offer":
            if s["offers"]:
                paras.append("本月活动是这样的：" + "；".join(s["offers"]) + "。")
            else:
                paras.append(f"本月活动{('诊所' if clinic else '店里')}还没告诉我呢（{TBD}），{FOLLOW_UP}，不会自己编折扣。")
                cards.append({"type": "ask_shop", "topic": "本月活动"})
        elif intent == "price":
            priced = [i for i in s["items"] if i.get("price")]
            if priced:
                paras.append("按店里价目表：" + "，".join(f"{i['name']} ₩{i['price']:,}" for i in priced) + "。")
            elif clinic:
                paras.append("诊所官网列出的项目有：" + "、".join(i["name"] for i in s["items"]) +
                             f"。具体价格诊所还没给我（{TBD}），{FOLLOW_UP}。最终价格以医生面诊后的方案为准哦。")
                cards.append({"type": "ask_shop", "topic": "价目表"})
            else:
                paras.append(f"菜单价格店里还没同步给我（{TBD}），{FOLLOW_UP}，避免报错价。" +
                             (("店里介绍：" + s["tips"][0]) if s["tips"] else ""))
                cards.append({"type": "ask_shop", "topic": "菜单价格"})
        elif intent == "booking_status":
            if not booking:
                paras.append("还没看到您的预约记录呢。要现在订的话，在下面卡片里填一下就行。")
                cards.append({"type": "booking", "prefill": booking_prefill(text)})
            else:
                note, _off = _booking_note(s, booking)
                if note:
                    paras.append(note)
                elif booking.get("status") == "requested":
                    paras.append("已经发给店里了，一确认我就在这里告诉您，您先不用一直等着～")
                else:
                    paras.append("还没看到您的预约记录呢。要现在订的话，在下面卡片里填一下就行。")
                    cards.append({"type": "booking", "prefill": booking_prefill(text)})
        elif intent == "booking":
            note, _off = _booking_note(s, booking)
            if clinic:
                paras.append("预约的话，在下面卡片里选日期、时间和想了解的项目就行，我发给诊所室长确认。"
                             "确认后我会在这儿通知您，前一天和到店前 2 小时也会提醒。")
            else:
                paras.append("订位很简单：在下面卡片里填日期、时间和人数，我发给店里确认，确认后马上在这里通知您。"
                             "前一天和到店前 2 小时我会提醒您，到了门口点「我到了」就行。")
            if note and booking and booking.get("status") in ("confirmed", "reschedule_proposed", "declined"):
                paras.append(note)
            elif not staff_can_reply(s):
                paras.append(closed_followup_text(s))
            paras.append(f"到店消费核销后可获得本店积分（{s['points']['rate_text']}），只能在本店抵扣，不能提现或转让，"
                         f"有效期 {s['points']['expiry_months']} 个月。")
            cards.append({"type": "booking", "prefill": booking_prefill(text)})
        elif intent == "why":
            if s["facts"]:
                paras.append("我不和其他" + ("诊所" if clinic else "店") + "做比较，只说可以核实的情况。" + " ".join(s["facts"]))
            else:
                paras.append(f"店里的特色资料还没整理给我（{TBD}），{FOLLOW_UP}。我先告诉您公开介绍：{s['intro'][:80]}…")
                cards.append({"type": "ask_shop", "topic": "店铺特色"})
        elif intent == "term":
            tterm = term_of(part)
            it = find_item(s, tterm) if tterm else None
            if it:
                paras.append(f"「{tterm}」对应诊所项目「{it['name']}」。项目细节和是否适合您，请以医生面诊说明为准。")
            else:
                paras.append(f"「{tterm or part}」在{('诊所' if clinic else '店里')}给我的资料里没有找到（{TBD}），"
                             f"{FOLLOW_UP}，不乱猜。")
                cards.append({"type": "ask_shop", "topic": f"{tterm or part} 是什么"})
        else:
            if re.search(r"^(你好|您好|hi|hello|在吗)", part, re.I):
                paras.append("您好，想先了解本月活动、价格、预约还是路线？点上面的按钮也可以。")
            else:
                paras.append(f"这个问题我手上的资料里没有，{FOLLOW_UP}。")
                cards.append({"type": "ask_shop", "topic": part[:30]})
    # 去重卡片
    uniq, keys = [], set()
    for c in cards:
        k = (c["type"], c.get("topic") or c.get("reason"))
        if k not in keys:
            keys.add(k)
            uniq.append(c)
    return paras, uniq, new_state


def guard_out(text, s):
    """出站过滤：违禁词替换；知识库外的价格数字一律拦截。「第一时间」不是广告用语，予以保留。"""
    text = (text or "").replace("第一时间", "[[PROMPTLY]]")
    for w in FORBIDDEN:
        text = text.replace(w, "")
    text = text.replace("[[PROMPTLY]]", "第一时间")
    known = {str(i["price"]) for i in s["items"] if i.get("price")}
    def chk(m):
        num = re.sub(r"[^\d]", "", m.group(0))
        return m.group(0) if num in known or any(num == k.replace(",", "") for k in known) else "（价格以店里价目表为准）"
    return re.sub(r"(₩\s?[\d,]{3,}|[\d,]{3,}\s?(?:韩元|원|元|块))", chk, text)


# ======================================================================
# 时钟、数据库
# ======================================================================
_CLOCK = {"offset": datetime.timedelta(0)}   # 仅 AI_CHAT_DEV=1 时可调，用于端到端测试「快进时间」


def now():
    return datetime.datetime.now(KST) + _CLOCK["offset"]


SCHEMA = """
CREATE TABLE IF NOT EXISTS ai_sessions(
  id TEXT PRIMARY KEY, shop TEXT NOT NULL, user_id BIGINT,
  state JSONB NOT NULL DEFAULT '{}'::jsonb, marketing_ok BOOLEAN NOT NULL DEFAULT FALSE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(), last_user_at TIMESTAMPTZ, last_ai_at TIMESTAMPTZ);
CREATE TABLE IF NOT EXISTS ai_messages(
  id BIGSERIAL PRIMARY KEY, session_id TEXT NOT NULL REFERENCES ai_sessions(id) ON DELETE CASCADE,
  role TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'chat', body TEXT NOT NULL DEFAULT '',
  cards JSONB NOT NULL DEFAULT '[]'::jsonb, engine TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS ai_messages_sid ON ai_messages(session_id, id);
CREATE TABLE IF NOT EXISTS ai_bookings(
  id BIGSERIAL PRIMARY KEY, no TEXT UNIQUE NOT NULL, session_id TEXT NOT NULL REFERENCES ai_sessions(id) ON DELETE CASCADE,
  shop TEXT NOT NULL, slot_at TIMESTAMPTZ NOT NULL, party INT NOT NULL DEFAULT 1, item TEXT NOT NULL DEFAULT '',
  item_kind TEXT, name TEXT NOT NULL DEFAULT '', interp BOOLEAN NOT NULL DEFAULT FALSE, room BOOLEAN NOT NULL DEFAULT FALSE,
  note TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'requested', shop_token_hash TEXT UNIQUE,
  alt_times JSONB NOT NULL DEFAULT '[]'::jsonb, decline_reason TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(), confirmed_at TIMESTAMPTZ, arrived_at TIMESTAMPTZ, cancelled_at TIMESTAMPTZ);
CREATE INDEX IF NOT EXISTS ai_bookings_sid ON ai_bookings(session_id);
CREATE TABLE IF NOT EXISTS ai_jobs(
  id BIGSERIAL PRIMARY KEY, session_id TEXT NOT NULL REFERENCES ai_sessions(id) ON DELETE CASCADE,
  booking_id BIGINT NOT NULL DEFAULT 0, kind TEXT NOT NULL, due_at TIMESTAMPTZ NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending', done_at TIMESTAMPTZ, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE(session_id, booking_id, kind));
CREATE INDEX IF NOT EXISTS ai_jobs_due ON ai_jobs(status, due_at);
CREATE TABLE IF NOT EXISTS ai_handoffs(
  id BIGSERIAL PRIMARY KEY, session_id TEXT NOT NULL REFERENCES ai_sessions(id) ON DELETE CASCADE,
  reason TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), resolved_at TIMESTAMPTZ);
CREATE TABLE IF NOT EXISTS ai_kb_gaps(
  id BIGSERIAL PRIMARY KEY, shop TEXT NOT NULL, session_id TEXT, topic TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(), answered_at TIMESTAMPTZ, answer TEXT);
CREATE TABLE IF NOT EXISTS ai_shop_notices(
  id BIGSERIAL PRIMARY KEY, shop TEXT NOT NULL, booking_id BIGINT NOT NULL, kind TEXT NOT NULL, body_ko TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(), sent_at TIMESTAMPTZ);
CREATE TABLE IF NOT EXISTS ai_shop_settings(
  shop TEXT PRIMARY KEY,
  assistant_nickname TEXT NOT NULL DEFAULT '',
  weekend_can_reply BOOLEAN NOT NULL DEFAULT FALSE,
  hours JSONB,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now());
ALTER TABLE ai_handoffs ADD COLUMN IF NOT EXISTS shop TEXT;
ALTER TABLE ai_handoffs ADD COLUMN IF NOT EXISTS question TEXT NOT NULL DEFAULT '';
ALTER TABLE ai_handoffs ADD COLUMN IF NOT EXISTS detail TEXT NOT NULL DEFAULT '';
"""
_schema_done = set()


def _db_url():
    return os.environ.get("DATABASE_URL", "").strip()


class _DB:
    def __enter__(self):
        url = _db_url()
        if not url:
            raise HTTPException(503, "客服暂时连不上，请稍后再试")
        import psycopg
        try:
            self.conn = psycopg.connect(url, connect_timeout=8)
        except Exception:  # noqa: BLE001
            raise HTTPException(503, "客服暂时连不上，请稍后再试")
        if url not in _schema_done:
            with self.conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_xact_lock(424243)")
                cur.execute(SCHEMA)
            self.conn.commit()
            _schema_done.add(url)
        return self.conn

    def __exit__(self, et, ev, tb):
        try:
            if et is None:
                self.conn.commit()
            else:
                self.conn.rollback()
        finally:
            self.conn.close()


def db():
    return _DB()


def q(conn, sql, args=(), one=False):
    with conn.cursor() as cur:
        cur.execute(sql, args)
        if cur.description is None:
            return None
        cols = [d.name for d in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    return (rows[0] if rows else None) if one else rows


def _j(v):
    return json.dumps(v, ensure_ascii=False)


def _msg_out(m):
    return {"id": m["id"], "role": m["role"], "kind": m["kind"], "body": m["body"], "cards": m["cards"] or [],
            "at": m["created_at"].astimezone(KST).strftime("%m-%d %H:%M")}


def add_msg(conn, sid, role, body, cards=None, kind="chat", engine=None, at=None):
    at = at or now()
    m = q(conn, "INSERT INTO ai_messages(session_id, role, kind, body, cards, engine, created_at) "
                "VALUES (%s,%s,%s,%s,%s::jsonb,%s,%s) RETURNING *", (sid, role, kind, body, _j(cards or []), engine, at), one=True)
    col = "last_user_at" if role == "user" else "last_ai_at"
    q(conn, f"UPDATE ai_sessions SET {col}=%s WHERE id=%s", (at, sid))
    return m


def get_session(conn, slug, sid, lock=False):
    if not sid or not isinstance(sid, str) or len(sid) > 64:
        raise HTTPException(401, "会话已失效，请刷新")
    r = q(conn, "SELECT * FROM ai_sessions WHERE id=%s AND shop=%s" + (" FOR UPDATE" if lock else ""), (sid, slug), one=True)
    if not r:
        raise HTTPException(401, "会话已失效，请刷新")
    return r


def _quiet_shift(t):
    """22:00–08:30（韩国时间）不打扰：顺延到 08:30。"""
    t = t.astimezone(KST)
    if t.hour >= 22:
        t = (t + datetime.timedelta(days=1)).replace(hour=8, minute=30, second=0, microsecond=0)
    elif t.hour < 8 or (t.hour == 8 and t.minute < 30):
        t = t.replace(hour=8, minute=30, second=0, microsecond=0)
    return t


def schedule(conn, sid, kind, due, booking_id=0, quiet=True):
    due = _quiet_shift(due) if quiet else due
    q(conn, "INSERT INTO ai_jobs(session_id, booking_id, kind, due_at) VALUES (%s,%s,%s,%s) "
            "ON CONFLICT (session_id, booking_id, kind) DO UPDATE SET due_at=EXCLUDED.due_at, status='pending', done_at=NULL",
      (sid, booking_id, kind, due))


def cancel_jobs(conn, sid, kinds, booking_id=None):
    sql = "UPDATE ai_jobs SET status='cancelled', done_at=%s WHERE session_id=%s AND status='pending' AND kind = ANY(%s)"
    args = [now(), sid, list(kinds)]
    if booking_id is not None:
        sql += " AND booking_id=%s"
        args.append(booking_id)
    q(conn, sql, args)


NUDGE_MIN = lambda: int(os.environ.get("AI_CHAT_NUDGE_MIN", "10"))  # noqa: E731


# ======================================================================
# DeepSeek 流式生成（知识库 + 规则要点做依据）
# ======================================================================
def llm_enabled():
    return bool(os.environ.get("DEEPSEEK_API_KEY", "").strip()) and os.environ.get("AI_CHAT_LLM", "1") != "0"


def kb_public(s):
    keys = ["name", "short", "name_ko", "address_ko", "walk_from_station", "hours", "intro", "tips", "facts", "points"]
    d = {k: s.get(k) for k in keys}
    d["items"] = [{"name": i["name"], "price": i.get("price") or TBD} for i in s["items"]] or TBD
    d["offers"] = s["offers"] or TBD
    return d


def system_prompt(s):
    who = "诊所" if s["kind"] == "clinic" else "餐厅"
    hours = s.get("hours") or ""
    can_weekend = "可以" if s.get("weekend_can_reply") else "不可以"
    return (f"你是{host_name(s)}，代表本店（{s['short']}，{who}）用微信聊天的口气回复中国客人。"
            "回复要像店里的人在回消息，不要像平台官方客服，不要出现「旅韩助手」「官方」或平台字样。"
            "不要自称是真人，也不要编自己的姓名、经历或故事。"
            f"如果客人认真问你是不是真人、是不是机器人，就温和如实说：「{IDENTITY_REPLY}」。不要说自己是真人，也不要提「AI」或「转人工」。\n"
            "硬性规则：\n"
            "1. 只能使用【店铺资料】和每轮【本轮要点】里的事实，不得新增任何价格、折扣、活动、优势、路线、营业时间或数字。\n"
            f"2. 要点里写「{TBD}」或「去确认」或「我确认一下马上回您」的地方必须保留这个意思，不能猜。资料不够、医疗问题、投诉退款或预约说不清时，用口语告诉客人「{FOLLOW_UP}」。\n"
            "3. 不做医疗判断，不承诺效果，不与其他店比较，不给店外联系方式或微信号。\n"
            "4. 按客人需要推荐，不为了提成推贵的项目。\n"
            "5. 短、口语、暖和，一次回 1 到 3 句短句；不要用列表或 markdown，不要说「作为 AI」或「我是 AI」或「转人工」。一次只问一个问题。"
            "可以偶尔用呢、哈、哦，但不要每句都用。表情只用在很自然的时候，而且要少。"
            "不要再自我介绍；不要复述卡片里的表单或路线细节（卡片由系统显示）。\n"
            f"6. 营业时间：{hours or '以店铺资料为准'}。周末店员默认{can_weekend}回复确认预约。"
            f"如果本轮要点写了休息日说明，必须保留「{closed_followup_text(s) if not staff_can_reply(s) else '店里正常确认'}」的意思；"
            "店里已经确认或改期的，转达店里的答复，不要再说还没确认。\n"
            "7. 只输出给客人的中文回复正文。\n"
            "【店铺资料】" + _j(kb_public(s)))


async def llm_stream(s, history, text, draft):
    """逐段产出 DeepSeek 文本；任何异常向上抛，由调用方退回规则草稿。"""
    import httpx
    base = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
    msgs = [{"role": "system", "content": system_prompt(s)}]
    for m in history[-8:]:
        if m["body"]:
            msgs.append({"role": "user" if m["role"] == "user" else "assistant", "content": m["body"][:600]})
    msgs.append({"role": "user", "content": f"{text}\n\n【本轮要点（系统给出，必须据此回答，不得增加事实）】\n{draft}"})
    body = {"model": os.environ.get("AI_CHAT_MODEL", "deepseek-flash"), "stream": True, "max_tokens": 500,
            "thinking": {"type": "disabled"}, "messages": msgs}
    headers = {"Authorization": "Bearer " + os.environ["DEEPSEEK_API_KEY"].strip()}
    timeout = httpx.Timeout(20, connect=5)
    async with httpx.AsyncClient(timeout=timeout) as c:
        async with c.stream("POST", base + "/chat/completions", json=body, headers=headers) as r:
            if r.status_code != 200:
                raise RuntimeError(f"deepseek {r.status_code}")
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    delta = json.loads(data)["choices"][0].get("delta") or {}
                except Exception:  # noqa: BLE001
                    continue
                t = delta.get("content")
                if t:
                    yield t


SENT_END = re.compile(r"[。！？!?\n]")


async def guarded(s, chunks):
    """按句过滤：凑满一句再过 guard_out，价格/违禁词不会漏出。"""
    buf = ""
    async for t in chunks:
        buf += t
        while True:
            m = SENT_END.search(buf)
            if not m:
                break
            sent, buf = buf[:m.end()], buf[m.end():]
            yield guard_out(sent, s)
    if buf:
        yield guard_out(buf, s)


async def draft_chunks(text):
    i = 0
    while i < len(text):
        n = 3 if text[i] != "\n" else 1
        yield text[i:i + n]
        i += n
        await asyncio.sleep(0.015)


# ======================================================================
# 页面与会话
# ======================================================================
def conversation_link(slug, sid, base=""):
    base = (base or os.environ.get("AI_CHAT_PUBLIC_BASE", "")).rstrip("/")
    path = f"/ai/{slug}?sid={sid}"
    return (base + path) if base else path


def notify_owner(payload):
    """立刻通知平台负责人：webhook 或 Telegram，地址和密钥只来自环境变量。未配置则写日志。"""
    hook = os.environ.get("AI_CHAT_OWNER_WEBHOOK_URL", "").strip()
    tg_token = os.environ.get("AI_CHAT_OWNER_TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat = os.environ.get("AI_CHAT_OWNER_TELEGRAM_CHAT_ID", "").strip()
    text = ("【店主提醒】{shop} 有一条需要跟进的咨询\n问题：{question}\n会话：{link}"
            .format(shop=payload.get("shop") or "", question=payload.get("question") or "",
                    link=payload.get("link") or ""))
    try:
        if hook:
            import httpx
            httpx.post(hook, json=payload, timeout=5)
            logging.info("owner_alert sent via webhook shop=%s sid=%s", payload.get("shop"), payload.get("sid"))
            return "webhook"
        if tg_token and tg_chat:
            import httpx
            url = f"https://api.telegram.org/bot{tg_token}/sendMessage"
            httpx.post(url, json={"chat_id": tg_chat, "text": text}, timeout=5)
            logging.info("owner_alert sent via telegram shop=%s sid=%s", payload.get("shop"), payload.get("sid"))
            return "telegram"
    except Exception:  # noqa: BLE001
        logging.exception("owner_alert notify failed shop=%s sid=%s", payload.get("shop"), payload.get("sid"))
        return "error"
    logging.info("owner_alert (no notify channel) shop=%s sid=%s q=%s link=%s",
                 payload.get("shop"), payload.get("sid"), payload.get("question"), payload.get("link"))
    return "log"


def public_cards(cards):
    """发给客人的卡片里不出现转人工或内部标记。"""
    return [c for c in (cards or []) if c.get("type") not in ("handoff",)]


def record_followups(conn, s, sid, text, cards, base=""):
    """静默写入 ai_handoffs，并在需要时通知平台负责人。不向客人展示。"""
    reasons = []
    details = []
    for c in cards or []:
        if c.get("type") == "handoff":
            reasons.append(c.get("reason") or "user")
            details.append(c.get("reason") or "user")
        elif c.get("type") == "ask_shop":
            details.append("missing_info")
    if any(r in ("complaint", "medical", "unclear_booking") or d == "missing_info" for r, d in
           [(x, x) for x in reasons] + [("", x) for x in details]):
        if "owner_alert" not in reasons:
            reasons.append("owner_alert")
    # missing_info only in details
    if "missing_info" in details and "owner_alert" not in reasons:
        reasons.append("owner_alert")
    slug = s.get("slug") or ""
    seen = set()
    for r in reasons:
        if r in seen:
            continue
        seen.add(r)
        detail = ",".join(sorted(set(details))) if r == "owner_alert" else (r or "")
        q(conn, "INSERT INTO ai_handoffs(session_id, reason, shop, question, detail) VALUES (%s,%s,%s,%s,%s)",
          (sid, r, slug, (text or "")[:300], detail[:80]))
    channel = None
    if "owner_alert" in seen:
        payload = {"type": "owner_alert", "shop": slug, "shop_name": s.get("short") or s.get("name") or slug,
                   "question": (text or "")[:300], "sid": sid, "link": conversation_link(slug, sid, base),
                   "detail": ",".join(sorted(set(details)))}
        channel = notify_owner(payload)
    return list(seen), channel


def _settings_auth(req):
    key = os.environ.get("AI_CHAT_SETTINGS_KEY", "").strip()
    got = (req.headers.get("x-shop-key") or req.query_params.get("key") or "").strip()
    if key:
        return bool(got) and secrets.compare_digest(got, key)
    return os.environ.get("AI_CHAT_DEV") == "1"


def _shop_settings_row(slug):
    if not _db_url():
        return None
    try:
        with db() as conn:
            return q(conn, "SELECT * FROM ai_shop_settings WHERE shop=%s", (slug,), one=True)
    except Exception:  # noqa: BLE001
        return None


def _shop(slug):
    base = KB.get(slug)
    if not base:
        raise HTTPException(404, "店铺不存在")
    s = dict(base)
    s.setdefault("assistant_nickname", DEFAULT_NICKNAMES.get(slug, ""))
    s.setdefault("weekend_can_reply", False)
    s.setdefault("open_hours", default_open_hours(slug, s.get("kind")))
    row = _shop_settings_row(slug)
    if row:
        if (row.get("assistant_nickname") or "").strip():
            s["assistant_nickname"] = row["assistant_nickname"].strip()[:12]
        s["weekend_can_reply"] = bool(row.get("weekend_can_reply"))
        if row.get("hours"):
            s["open_hours"] = row["hours"]
    return s


def _nonce_page(name, cache):
    """线上全站 CSP 只允许带 nonce 的脚本：页面内联脚本加 nonce 后再返回（和站内其它页面一致）。"""
    from fastapi.responses import HTMLResponse
    from security import add_nonce, csp, new_nonce
    with open(os.path.join(BASE, "static", name), encoding="utf-8") as f:
        html_text = f.read()
    nonce = new_nonce()
    return HTMLResponse(add_nonce(html_text, nonce), headers={"Cache-Control": cache, "Content-Security-Policy": csp(nonce)})


@router.get("/ai/shop/{token}")
def p_shop_confirm(token: str):
    return _nonce_page("ai-shop-confirm.html", "no-store")


@router.get("/ai/{slug}/settings")
def p_ai_settings(slug: str):
    _shop(slug)
    return _nonce_page("ai-shop-settings.html", "no-store")


@router.get("/ai/{slug}")
def p_ai_chat(slug: str):
    _shop(slug)
    return _nonce_page("ai-chat.html", "no-cache")


@router.get("/api/ai-chat/{slug}/meta")
def api_meta(slug: str):
    return public_meta(_shop(slug))


def settings_public(s):
    hours = open_hours(s)
    return {
        "slug": s["slug"], "name": s["name"], "short": s["short"], "brand": s["brand"],
        "assistant_nickname": assistant_nick(s), "host_name": host_name(s),
        "weekend_can_reply": bool(s.get("weekend_can_reply")),
        "open_hours": hours, "hours_text": s.get("hours") or "",
    }


@router.get("/api/ai-chat/{slug}/settings")
def api_settings_get(slug: str, req: Request):
    if not _settings_auth(req):
        raise HTTPException(401, "需要店家设置密钥")
    return settings_public(_shop(slug))


@router.post("/api/ai-chat/{slug}/settings")
async def api_settings_set(slug: str, req: Request):
    if not _settings_auth(req):
        raise HTTPException(401, "需要店家设置密钥")
    _shop(slug)
    d = await _body(req)
    nick = str(d.get("assistant_nickname") or "").strip()[:12]
    hours = d.get("hours") or d.get("open_hours")
    if hours is not None and not isinstance(hours, dict):
        raise HTTPException(400, "营业时间格式不正确")
    weekend = d.get("weekend_can_reply")
    weekend = None if weekend is None else bool(weekend)

    def work():
        with db() as conn:
            row = q(conn, "SELECT * FROM ai_shop_settings WHERE shop=%s", (slug,), one=True)
            cur_nick = nick if nick else ((row or {}).get("assistant_nickname") or "")
            cur_week = (row or {}).get("weekend_can_reply") if weekend is None else weekend
            cur_hours = hours if hours is not None else ((row or {}).get("hours"))
            q(conn, "INSERT INTO ai_shop_settings(shop, assistant_nickname, weekend_can_reply, hours, updated_at) "
                    "VALUES (%s,%s,%s,%s::jsonb,%s) "
                    "ON CONFLICT (shop) DO UPDATE SET assistant_nickname=EXCLUDED.assistant_nickname, "
                    "weekend_can_reply=EXCLUDED.weekend_can_reply, hours=EXCLUDED.hours, updated_at=EXCLUDED.updated_at",
              (slug, cur_nick, bool(cur_week), _j(cur_hours) if cur_hours is not None else None, now()))
        return settings_public(_shop(slug))
    return await asyncio.to_thread(work)


def _booking_out(b):
    if not b:
        return None
    t = b["slot_at"].astimezone(KST)
    return {"no": b["no"], "status": b["status"], "date": t.strftime("%Y-%m-%d"), "time": t.strftime("%H:%M"),
            "party": b["party"], "item": b["item"], "alt_times": b["alt_times"] or []}


def _active_booking(conn, sid):
    return q(conn, "SELECT * FROM ai_bookings WHERE session_id=%s AND status IN "
                   "('requested','confirmed','reschedule_proposed','arrived') ORDER BY id DESC LIMIT 1", (sid,), one=True)


async def _body(req):
    try:
        d = await req.json()
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


@router.post("/api/ai-chat/{slug}/session")
async def api_session(slug: str, req: Request):
    s = _shop(slug)
    d = await _body(req)

    def work():
        with db() as conn:
            sid = d.get("sid")
            row = q(conn, "SELECT * FROM ai_sessions WHERE id=%s AND shop=%s", (sid, slug), one=True) if isinstance(sid, str) else None
            if not row:
                sid = secrets.token_urlsafe(18)
                q(conn, "INSERT INTO ai_sessions(id, shop) VALUES (%s,%s)", (sid, slug))
                add_msg(conn, sid, "ai", greeting(s), kind="greeting")
            msgs = q(conn, "SELECT * FROM (SELECT * FROM ai_messages WHERE session_id=%s ORDER BY id DESC LIMIT 80) x ORDER BY id", (sid,))
            return {"sid": sid, "messages": [_msg_out(m) for m in msgs], "booking": _booking_out(_active_booking(conn, sid))}
    return await asyncio.to_thread(work)


@router.get("/api/ai-chat/{slug}/session/{sid}/poll")
def api_poll(slug: str, sid: str, after: int = 0):
    _shop(slug)
    with db() as conn:
        get_session(conn, slug, sid)
        msgs = q(conn, "SELECT * FROM ai_messages WHERE session_id=%s AND id>%s ORDER BY id LIMIT 50", (sid, after))
        return {"messages": [_msg_out(m) for m in msgs], "booking": _booking_out(_active_booking(conn, sid))}


def _waiting(cards, state):
    kinds = {c.get("type") for c in cards}
    return bool(state.get("await")) or bool(kinds & {"booking", "origin_ask"})


@router.post("/api/ai-chat/{slug}/stream")
async def api_stream(slug: str, req: Request):
    s = _shop(slug)
    d = await _body(req)
    text = str(d.get("text") or "").strip()[:300]
    if not text:
        raise HTTPException(400, "请输入问题")
    sid = d.get("sid")

    def before():
        with db() as conn:
            sess = get_session(conn, slug, sid, lock=True)
            hist = q(conn, "SELECT role, body FROM (SELECT * FROM ai_messages WHERE session_id=%s ORDER BY id DESC LIMIT 10) x "
                           "ORDER BY id", (sid,))
            um = add_msg(conn, sid, "user", text)
            cancel_jobs(conn, sid, ["nudge1", "nudge2"])
            booking = _active_booking(conn, sid)
            paras, cards, new_state = answer(s, text, sess["state"] or {}, booking=booking)
            q(conn, "UPDATE ai_sessions SET state=%s::jsonb WHERE id=%s", (_j(new_state), sid))
            for c in cards:
                if c["type"] == "ask_shop":
                    q(conn, "INSERT INTO ai_kb_gaps(shop, session_id, topic) VALUES (%s,%s,%s)", (slug, sid, c.get("topic") or ""))
            record_followups(conn, s, sid, text, cards, base=_base_url(req))
            return hist, paras, public_cards(cards), new_state, um["id"]
    hist, paras, cards, new_state, uid = await asyncio.to_thread(before)
    draft = guard_out("\n\n".join(paras), s)

    async def gen():
        yield "event: start\ndata: " + _j({"uid": uid}) + "\n\n"
        out, engine = "", "kb"
        if llm_enabled():
            try:
                async for t in guarded(s, llm_stream(s, hist, text, draft)):
                    out += t
                    yield "event: delta\ndata: " + _j({"t": t}) + "\n\n"
                engine = "deepseek"
                if TBD in draft and not re.search("确认|" + TBD, out):
                    extra = "\n\n具体信息我去和店里确认后再告诉您。"
                    out += extra
                    yield "event: delta\ndata: " + _j({"t": extra}) + "\n\n"
            except Exception:  # noqa: BLE001
                engine = "kb-fallback"
                if out:                               # 已经输出一部分：补一句收尾，不重复
                    tail = "\n\n" + draft
                    out += tail
                    yield "event: delta\ndata: " + _j({"t": tail}) + "\n\n"
        if not out:
            await asyncio.sleep(0.3)
            async for t in draft_chunks(draft):
                out += t
                yield "event: delta\ndata: " + _j({"t": t}) + "\n\n"
        for c in cards:
            yield "event: card\ndata: " + _j(c) + "\n\n"

        def after():
            with db() as conn:
                m = add_msg(conn, sid, "ai", out.strip(), cards, engine=engine)
                if _waiting(cards, new_state):
                    schedule(conn, sid, "nudge1", now() + datetime.timedelta(minutes=NUDGE_MIN()))
                return m["id"]
        mid = await asyncio.to_thread(after)
        yield "event: done\ndata: " + _j({"engine": engine, "id": mid, "typing_ms": typing_ms(out)}) + "\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ======================================================================
# 预约：AI 提交 → 店里/室长 一键 确定/改时间/不可以
# ======================================================================
def _base_url(req):
    return os.environ.get("AI_CHAT_PUBLIC_BASE", "").rstrip("/") or str(req.base_url).rstrip("/")


def shop_message_ko(s, b, link="{확인 링크}"):
    t = b["slot_at"].astimezone(KST)
    lines = [f"[여한도우미] 신규 예약 요청 #{b['no']}", "",
             f"고객: {b['name'] or '미기재'} / 중국 관광객 / {b['party']}명",
             f"희망 일시: {t.strftime('%Y-%m-%d (%a) %H:%M')}"]
    if s["kind"] == "clinic":
        kind = {"activity": "이벤트", "regular": "일반"}.get(b.get("item_kind") or "", "상담 후 결정")
        lines += [f"상담 희망 항목: {b['item'] or '상담 후 결정'} [{kind}] (최종 금액은 원장님 상담 후 결정)",
                  f"중국어 통역 필요: {'예' if b.get('interp') else '아니오'}"]
    else:
        lines += [f"룸 희망: {'예' if b.get('room') else '아니오'}"]
    if b.get("note"):
        lines += [f"고객 메모: {b['note']}"]
    lines += ["", "아래 링크에서 [확정] / [시간 변경] / [불가] 중 하나만 눌러 주세요. 이후 안내·리마인드·길안내는 AI가 모두 처리합니다.",
              link, "※ 본 예약은 여한도우미 AI 상담을 통해 접수되었습니다."]
    return "\n".join(lines)


def _tok_hash(tok):
    import hashlib
    return hashlib.sha256(tok.encode()).hexdigest()


def _slot(date, tm):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date or "") or not re.fullmatch(r"\d{2}:\d{2}", tm or ""):
        raise HTTPException(400, "请选择日期和时间")
    try:
        return datetime.datetime.fromisoformat(f"{date}T{tm}:00").replace(tzinfo=KST)
    except ValueError:
        raise HTTPException(400, "日期或时间不正确")


@router.post("/api/ai-chat/{slug}/booking")
async def api_booking(slug: str, req: Request):
    s = _shop(slug)
    d = await _body(req)
    slot = _slot(str(d.get("date") or ""), str(d.get("time") or ""))
    if slot < now() - datetime.timedelta(minutes=5):
        raise HTTPException(400, "时间不能早于现在")
    try:
        party = max(1, min(30, int(d.get("party") or 1)))
    except (TypeError, ValueError):
        party = 1
    item = str(d.get("item") or "")[:40]
    names = [i["name"] for i in s["items"]]
    if item and s["kind"] == "clinic" and item not in names + ["面诊后决定"]:
        raise HTTPException(400, "项目不在诊所项目列表里")
    item_kind = None
    if s["kind"] == "clinic" and item in names:
        item_kind = "activity" if any(item in o for o in s["offers"]) else "regular"
    name = re.sub(r"[^A-Za-z \u4e00-\u9fff]", "", str(d.get("name") or ""))[:30]
    note = str(d.get("note") or "")[:120]
    base = _base_url(req)

    def work():
        with db() as conn:
            get_session(conn, slug, d.get("sid"), lock=True)
            sid = d["sid"]
            old = _active_booking(conn, sid)
            if old and old["status"] in ("requested", "reschedule_proposed", "confirmed"):
                q(conn, "UPDATE ai_bookings SET status='cancelled', cancelled_at=%s WHERE id=%s", (now(), old["id"]))
                cancel_jobs(conn, sid, ["d1", "h2", "arrive", "noshow_check", "noshow_mark"], old["id"])
            tok = secrets.token_urlsafe(16)
            no = "LH" + now().strftime("%m%d") + secrets.token_hex(2).upper()
            b = q(conn, "INSERT INTO ai_bookings(no, session_id, shop, slot_at, party, item, item_kind, name, interp, room, note, shop_token_hash) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                  (no, sid, slug, slot, party, item, item_kind, name, bool(d.get("interp")), bool(d.get("room")), note, _tok_hash(tok)), one=True)
            if d.get("marketing_ok"):
                q(conn, "UPDATE ai_sessions SET marketing_ok=TRUE WHERE id=%s", (sid,))
            cancel_jobs(conn, sid, ["nudge1", "nudge2"])
            link = f"{base}/ai/shop/{tok}"
            msg_ko = shop_message_ko(s, b, link)
            q(conn, "INSERT INTO ai_shop_notices(shop, booking_id, kind, body_ko) VALUES (%s,%s,'request',%s)", (slug, b["id"], msg_ko))
            who = "室长" if s["kind"] == "clinic" else "店里"
            body = (f"已把预约 #{no}（{slot.strftime('%m月%d日 %H:%M')} · {party}位）发给{who}，"
                    f"{who}一确认我就在这里通知您。您可以先逛别的，不用一直等着～")
            if not staff_can_reply(s):
                body += "\n" + closed_followup_text(s)
            m = add_msg(conn, sid, "ai", body,
                        [{"type": "pending", **_booking_out(b)}], kind="booking")
            out = {"ok": True, "booking_no": no, "status": "requested", "message": _msg_out(m)}
            if os.environ.get("AI_CHAT_DEV") == "1":       # 只在本地演示返回店方链接；线上只发给店方
                out.update(shop_link=link, shop_message_ko=msg_ko)
            return out
    return await asyncio.to_thread(work)


def _shop_booking(conn, token, lock=False):
    b = q(conn, "SELECT * FROM ai_bookings WHERE shop_token_hash=%s" + (" FOR UPDATE" if lock else ""), (_tok_hash(token),), one=True)
    if not b or b["slot_at"] < now() - datetime.timedelta(days=1):
        raise HTTPException(404, "링크가 만료되었거나 존재하지 않습니다")
    return b


@router.get("/api/ai-chat/shop/{token}")
def api_shop_view(token: str):
    with db() as conn:
        b = _shop_booking(conn, token)
        s = _shop(b["shop"])
        t = b["slot_at"].astimezone(KST)
        return {"shop": s["name_ko"] or s["name"], "kind": s["kind"], "no": b["no"], "status": b["status"],
                "date": t.strftime("%Y-%m-%d"), "time": t.strftime("%H:%M"), "party": b["party"], "item": b["item"],
                "item_kind": b["item_kind"], "name": b["name"], "interp": b["interp"], "room": b["room"], "note": b["note"],
                "alt_times": b["alt_times"]}


def _confirm_card(s, b):
    return {"type": "confirmed", **_booking_out(b), "address_ko": s["address_ko"], "maps": s["maps"]}


def on_confirmed(conn, s, b):
    """确认后排好全部提醒。"""
    sid, slot = b["session_id"], b["slot_at"].astimezone(KST)
    d1 = (slot - datetime.timedelta(days=1)).replace(hour=20, minute=0, second=0, microsecond=0)
    if d1 > now() + datetime.timedelta(hours=1):
        schedule(conn, sid, "d1", d1, b["id"], quiet=False)
    if slot - datetime.timedelta(hours=2) > now():
        schedule(conn, sid, "h2", slot - datetime.timedelta(hours=2), b["id"], quiet=False)
    schedule(conn, sid, "arrive", max(now(), slot - datetime.timedelta(minutes=15)), b["id"], quiet=False)
    schedule(conn, sid, "noshow_check", slot + datetime.timedelta(minutes=30), b["id"], quiet=False)
    schedule(conn, sid, "noshow_mark", slot + datetime.timedelta(hours=3), b["id"], quiet=False)


@router.post("/api/ai-chat/shop/{token}")
async def api_shop_action(token: str, req: Request):
    d = await _body(req)
    action = d.get("action")
    if action not in ("confirm", "reschedule", "decline"):
        raise HTTPException(400, "잘못된 요청")

    def work():
        with db() as conn:
            b = _shop_booking(conn, token, lock=True)
            s = _shop(b["shop"])
            if b["status"] not in ("requested", "reschedule_proposed"):
                return {"ok": True, "status": b["status"], "already": True}
            sid = b["session_id"]
            who = "室长" if s["kind"] == "clinic" else "店里"
            if action == "confirm":
                b = q(conn, "UPDATE ai_bookings SET status='confirmed', confirmed_at=%s WHERE id=%s RETURNING *", (now(), b["id"]), one=True)
                t = b["slot_at"].astimezone(KST)
                add_msg(conn, sid, "ai", f"好消息！{who}已确认您的预约 ✓\n{t.strftime('%m月%d日 %H:%M')} · {b['party']}位 · 预约号 {b['no']}\n"
                                         f"前一天晚上 8 点和到店前 2 小时我会提醒您，到时也会帮您查路线；到了门口点「我到了」就行。",
                        [_confirm_card(s, b)], kind="confirm")
                on_confirmed(conn, s, b)
            elif action == "reschedule":
                times = [t for t in (d.get("times") or []) if isinstance(t, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", t)][:3]
                if not times:
                    raise HTTPException(400, "변경 가능한 시간을 1개 이상 입력해 주세요")
                b = q(conn, "UPDATE ai_bookings SET status='reschedule_proposed', alt_times=%s::jsonb WHERE id=%s RETURNING *",
                      (_j(times), b["id"]), one=True)
                add_msg(conn, sid, "ai", f"{who}说原来的时间排满了，可以改到下面的时间。点一下就直接帮您定好：",
                        [{"type": "resched", **_booking_out(b)}], kind="reschedule")
                schedule(conn, sid, "nudge1", now() + datetime.timedelta(minutes=NUDGE_MIN()))
            else:
                reason = str(d.get("reason") or "")[:60]
                b = q(conn, "UPDATE ai_bookings SET status='declined', decline_reason=%s WHERE id=%s RETURNING *", (reason, b["id"]), one=True)
                add_msg(conn, sid, "ai", f"抱歉，{who}这个时间排不开。换个日期或时间，我马上再帮您约：",
                        [{"type": "booking"}], kind="decline")
                schedule(conn, sid, "nudge1", now() + datetime.timedelta(minutes=NUDGE_MIN()))
            return {"ok": True, "status": b["status"]}
    return await asyncio.to_thread(work)


def _my_booking(conn, slug, sid, no, lock=True):
    get_session(conn, slug, sid)
    b = q(conn, "SELECT * FROM ai_bookings WHERE session_id=%s AND no=%s" + (" FOR UPDATE" if lock else ""), (sid, no), one=True)
    if not b:
        raise HTTPException(404, "预约不存在")
    return b


@router.post("/api/ai-chat/{slug}/booking/{no}/pick")
async def api_pick(slug: str, no: str, req: Request):
    s = _shop(slug)
    d = await _body(req)

    def work():
        with db() as conn:
            b = _my_booking(conn, slug, d.get("sid"), no)
            t = str(d.get("time") or "")
            if b["status"] != "reschedule_proposed" or t not in (b["alt_times"] or []):
                raise HTTPException(400, "这个时间已失效，请重新选择")
            slot = _slot(*t.split(" "))
            b = q(conn, "UPDATE ai_bookings SET slot_at=%s, status='confirmed', confirmed_at=%s WHERE id=%s RETURNING *",
                  (slot, now(), b["id"]), one=True)
            add_msg(conn, b["session_id"], "user", f"选 {t}")
            cancel_jobs(conn, b["session_id"], ["nudge1", "nudge2"])
            m = add_msg(conn, b["session_id"], "ai", f"好的，已帮您改到 {slot.strftime('%m月%d日 %H:%M')}，店里提出的时间，已直接确认 ✓",
                        [_confirm_card(s, b)], kind="confirm")
            q(conn, "INSERT INTO ai_shop_notices(shop, booking_id, kind, body_ko) VALUES (%s,%s,'picked',%s)",
              (slug, b["id"], f"[여한도우미] 예약 #{b['no']} 고객이 {t} 로 확정했습니다."))
            on_confirmed(conn, s, b)
            return {"ok": True, "message": _msg_out(m)}
    return await asyncio.to_thread(work)


@router.post("/api/ai-chat/{slug}/booking/{no}/cancel")
async def api_cancel(slug: str, no: str, req: Request):
    _shop(slug)
    d = await _body(req)

    def work():
        with db() as conn:
            b = _my_booking(conn, slug, d.get("sid"), no)
            if b["status"] not in ("requested", "confirmed", "reschedule_proposed"):
                raise HTTPException(400, "这个预约已不能取消")
            q(conn, "UPDATE ai_bookings SET status='cancelled', cancelled_at=%s WHERE id=%s", (now(), b["id"]))
            cancel_jobs(conn, b["session_id"], ["d1", "h2", "arrive", "noshow_check", "noshow_mark"], b["id"])
            q(conn, "INSERT INTO ai_shop_notices(shop, booking_id, kind, body_ko) VALUES (%s,%s,'cancel',%s)",
              (slug, b["id"], f"[여한도우미] 예약 #{b['no']} 고객 요청으로 취소되었습니다."))
            m = add_msg(conn, b["session_id"], "ai", "已帮您取消，并通知了店里。想换时间随时告诉我～", kind="cancel")
            return {"ok": True, "message": _msg_out(m)}
    return await asyncio.to_thread(work)


@router.post("/api/ai-chat/{slug}/checkin")
async def api_checkin(slug: str, req: Request):
    s = _shop(slug)
    d = await _body(req)

    def work():
        with db() as conn:
            b = _my_booking(conn, slug, d.get("sid"), str(d.get("no") or ""))
            sid = b["session_id"]
            add_msg(conn, sid, "user", "我到了")
            if b["status"] == "arrived":
                m = add_msg(conn, sid, "ai", f"已经帮您签到过了，直接告诉前台预约号 {b['no']} 就行。", kind="checkin")
                return {"ok": True, "message": _msg_out(m)}
            slot = b["slot_at"]
            if b["status"] != "confirmed":
                m = add_msg(conn, sid, "ai", "这个预约店里还没确认，我先帮您催一下；您也可以直接进店报名字。", kind="checkin")
                return {"ok": False, "message": _msg_out(m)}
            if not (slot - datetime.timedelta(minutes=90) <= now() <= slot + datetime.timedelta(minutes=120)):
                m = add_msg(conn, sid, "ai", f"您的预约是 {slot.astimezone(KST).strftime('%m月%d日 %H:%M')}，现在还不在签到时间（前 90 分钟到后 2 小时）。"
                                             "需要改时间告诉我就行。", kind="checkin")
                return {"ok": False, "message": _msg_out(m)}
            b = q(conn, "UPDATE ai_bookings SET status='arrived', arrived_at=%s WHERE id=%s RETURNING *", (now(), b["id"]), one=True)
            cancel_jobs(conn, sid, ["arrive", "noshow_check", "noshow_mark", "h2"], b["id"])
            q(conn, "INSERT INTO ai_shop_notices(shop, booking_id, kind, body_ko) VALUES (%s,%s,'arrived',%s)",
              (slug, b["id"], f"[여한도우미] 예약 #{b['no']} 고객({b['name'] or '미기재'}, {b['party']}명)이 도착했습니다."))
            where = "前台" if s["kind"] == "clinic" else "店员"
            m = add_msg(conn, sid, "ai", f"已通知店里您到了 ✓\n把预约号 {b['no']} 给{where}看就行。结账后扫柜台的码，"
                                         f"本店积分（{s['points']['rate_text']}）会自动到账，下次来可以直接抵扣。",
                        [{"type": "arrived", **_booking_out(b)}], kind="checkin")
            day = now().replace(hour=11, minute=0, second=0, microsecond=0)
            schedule(conn, sid, "fu_d1", day + datetime.timedelta(days=1), b["id"])
            schedule(conn, sid, "fu_d7", day + datetime.timedelta(days=7), b["id"])
            schedule(conn, sid, "fu_d30", day + datetime.timedelta(days=30), b["id"])
            return {"ok": True, "message": _msg_out(m)}
    return await asyncio.to_thread(work)


@router.post("/api/ai-chat/{slug}/handoff")
async def api_handoff(slug: str, req: Request):
    """后台静默标记，不再对客人说「转人工」。"""
    s = _shop(slug)
    d = await _body(req)
    reason = str(d.get("reason") or "owner_alert")[:30]

    def work():
        with db() as conn:
            get_session(conn, slug, d.get("sid"))
            q(conn, "INSERT INTO ai_handoffs(session_id, reason, shop, question, detail) VALUES (%s,%s,%s,%s,%s)",
              (d["sid"], reason, slug, str(d.get("question") or "")[:300], reason))
            msg = FOLLOW_UP + "，店里确认的事我会第一时间告诉您。"
            m = add_msg(conn, d["sid"], "ai", msg)
            return {"ok": True, "message": msg, "msg": _msg_out(m)}
    return await asyncio.to_thread(work)


# ======================================================================
# 定时任务：沉默追问、提醒、到店、回访
# ======================================================================
def job_message(conn, job, s, sess, b):
    """返回 (正文, 卡片, 后续动作) ；返回 None 表示跳过。"""
    clinic = s["kind"] == "clinic"
    k = job["kind"]
    if k in ("nudge1", "nudge2"):
        if sess["last_user_at"] and sess["last_user_at"] > job["created_at"]:
            return None
        last = q(conn, "SELECT cards FROM ai_messages WHERE session_id=%s AND role='ai' AND kind NOT IN ('nudge') "
                       "ORDER BY id DESC LIMIT 1", (sess["id"],), one=True)
        types = {c.get("type") for c in (last["cards"] if last else [])}
        if k == "nudge2":
            return (f"早上好～ 今天要去{s['short']}吗？订位、查路线随时叫我，一句话就行。", [], None)
        if "resched" in types:
            return ("店里给的新时间还留着，点一下就能定好；都不合适的话告诉我想要的时间，我再去问。", [], "nudge2")
        if "booking" in types:
            return ("刚才的预约还没提交～ 不确定具体时间也没关系，告诉我大概哪天、几点、几位，我帮您填好发给店里。", [], "nudge2")
        if "origin_ask" in types or (sess["state"] or {}).get("await") == "origin":
            return ("还需要路线吗？发我酒店名或附近地铁站，我马上查好。", [{"type": "origin_ask"}], "nudge2")
        return ("还有什么想了解的吗？订位、价格、怎么走都可以直接问我。", [], "nudge2")
    if not b:
        return None
    t = b["slot_at"].astimezone(KST)
    hm = t.strftime("%H:%M")
    if k == "d1":
        if b["status"] != "confirmed":
            return None
        return (f"明天 {hm} 在{s['short']}有预约（{b['party']}位，预约号 {b['no']}）。到店前 2 小时我会再提醒并帮您查路线；"
                "要改时间直接告诉我。", [_confirm_card(s, b)], None)
    if k == "h2":
        if b["status"] != "confirmed":
            return None
        q(conn, "UPDATE ai_sessions SET state=%s::jsonb WHERE id=%s", (_j({"await": "origin"}), sess["id"]))
        return (f"还有 2 小时就到预约时间（{hm}）啦。告诉我您现在在哪（酒店、地铁站都行），我帮您查好路线；"
                f"打车的话把这个地址给司机看：{s['address_ko']}", [{"type": "origin_ask"}], None)
    if k == "arrive":
        if b["status"] != "confirmed":
            return None
        return ("快到了吗？到店门口点下面的「我到了」，我马上通知店里。", [{"type": "checkin", **_booking_out(b)}], None)
    if k == "noshow_check":
        if b["status"] != "confirmed":
            return None
        return (f"已经过了预约时间 {hm}，您还在路上吗？需要改时间直接告诉我，我帮您和店里改；到了就点「我到了」。",
                [{"type": "checkin", **_booking_out(b)}], None)
    if k == "noshow_mark":
        if b["status"] == "confirmed":
            q(conn, "UPDATE ai_bookings SET status='no_show' WHERE id=%s", (b["id"],))
        return None
    if b["status"] not in ("arrived", "visited"):
        return None
    if k == "fu_d1":
        if clinic:
            return (f"昨天在{s['short']}还顺利吗？如有任何不舒服，直接告诉我，我马上转给诊所医生。", [], None)
        return (f"昨天在{s['short']}吃得还满意吗？有任何问题直接告诉我。结账扫码的本店积分已到账，下次来可以直接抵扣。", [], None)
    if k == "fu_d7":
        return (f"方便的话，给{s['short']}留一条真实评价吧，能帮到后面来的朋友～ 有任何问题也可以直接跟我说。",
                [{"type": "review", "no": b["no"]}], None)
    if k == "fu_d30":
        txt = f"您在{s['short']}的本店积分有效期 {s['points']['expiry_months']} 个月，下次来韩国记得用。"
        if sess["marketing_ok"] and s["offers"]:
            txt += "本月活动：" + "；".join(s["offers"]) + "。"
        return (txt + "要订位随时叫我。", [], None)
    return None


def run_due_jobs(at=None, limit=200):
    """处理到期任务；多实例下用 SKIP LOCKED 防重复。返回已发送条数。"""
    at = at or now()
    sent = 0
    with db() as conn:
        jobs = q(conn, "SELECT * FROM ai_jobs WHERE status='pending' AND due_at<=%s ORDER BY due_at LIMIT %s FOR UPDATE SKIP LOCKED",
                 (at, limit))
        for job in jobs:
            sess = q(conn, "SELECT * FROM ai_sessions WHERE id=%s", (job["session_id"],), one=True)
            s = KB.get(sess["shop"]) if sess else None
            b = q(conn, "SELECT * FROM ai_bookings WHERE id=%s", (job["booking_id"],), one=True) if job["booking_id"] else None
            res = job_message(conn, job, s, sess, b) if s else None
            if res:
                body, cards, follow = res
                add_msg(conn, sess["id"], "ai", body, cards, kind="nudge" if job["kind"].startswith("nudge") else job["kind"], at=at)
                if follow == "nudge2":
                    nxt = (at + datetime.timedelta(days=1)).astimezone(KST).replace(hour=10, minute=0, second=0, microsecond=0)
                    schedule(conn, sess["id"], "nudge2", nxt)
                sent += 1
            q(conn, "UPDATE ai_jobs SET status=%s, done_at=%s WHERE id=%s", ("sent" if res else "skipped", at, job["id"]))
    return sent


@router.post("/api/ai-chat/_jobs/tick")
async def api_tick(req: Request):
    key = os.environ.get("AI_CHAT_TICK_KEY", "")
    dev = os.environ.get("AI_CHAT_DEV") == "1"
    if not dev and (not key or not secrets.compare_digest(req.headers.get("x-tick-key", ""), key)):
        raise HTTPException(403, "forbidden")
    d = await _body(req)
    if dev and d.get("set_now"):
        target = datetime.datetime.fromisoformat(d["set_now"])
        if target.tzinfo is None:
            target = target.replace(tzinfo=KST)
        _CLOCK["offset"] = target - datetime.datetime.now(KST)
    if dev and d.get("reset_clock"):
        _CLOCK["offset"] = datetime.timedelta(0)
    n = await asyncio.to_thread(run_due_jobs)
    return {"ok": True, "sent": n, "now": now().isoformat(timespec="minutes")}


async def _job_loop():
    while True:
        try:
            await asyncio.to_thread(run_due_jobs)
        except Exception:  # noqa: BLE001
            pass
        await asyncio.sleep(60)


@router.on_event("startup")
async def _start_jobs():
    if os.environ.get("AI_CHAT_JOBS") == "1" and _db_url():
        asyncio.create_task(_job_loop())
