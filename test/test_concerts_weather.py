"""演唱会场次与两周天气预报：单元测试（天气预报接口打桩，不把失败当成联网依赖）。"""
import datetime, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.pop("DATABASE_URL", None)
os.environ.pop("RENDER", None)

ok = fail = 0
def check(name, cond, info=""):
    global ok, fail
    if cond:
        ok += 1
        print("PASS", name)
    else:
        fail += 1
        print("FAIL", name, str(info)[:400])

import daily_brief as B
from fastapi.testclient import TestClient
import app as A

ev = json.load(open(os.path.join(B.BASE, "static", "events.json"), encoding="utf-8"))
concerts = [e for e in ev["items"] if e.get("category") == "concert"]
check("at least 8 curated concerts", len(concerts) >= 8, len(concerts))
check("concerts have official https sources", all((e.get("source_url") or "").startswith("https://") for e in concerts))
check("concert dates valid and in window", all(
    datetime.date.fromisoformat(e["start"]) <= datetime.date.fromisoformat(e["end"])
    and datetime.date.fromisoformat(e["end"]) <= datetime.date(2027, 2, 28)
    and datetime.date.fromisoformat(e["start"]) >= datetime.date(2026, 12, 1)
    for e in concerts
), [(e["id"], e["start"], e["end"]) for e in concerts])
check("ticket fields present", all(
    isinstance(e.get("ticket"), dict)
    and e["ticket"].get("channels")
    and all((c.get("url") or "").startswith("https://") for c in e["ticket"]["channels"])
    and e["ticket"].get("foreigners")
    and e["ticket"].get("checked")
    for e in concerts
))
ABS = ("保证抢到", "一定能买到", "最便宜", "第一官方")
blob = json.dumps(concerts, ensure_ascii=False)
check("concert copy avoids hype phrases", all(w not in blob for w in ABS), [w for w in ABS if w in blob])
check("no scalper or resale ticket links", "黄牛代抢" not in blob and "二手票" not in blob)

# concerts_for excludes festivals and past shows
d = datetime.date(2026, 11, 29)
items = B.concerts_for(d)
check("concerts_for returns upcoming curated shows", items and all(e.get("category") == "concert" for e in items), len(items))
fest = B.events_for(d)
check("events_for skips concerts", all(e.get("category") != "concert" for e in fest), [e.get("title") for e in fest])

# stub forecast so tests don't depend on live Open-Meteo
fake_days = []
for i in range(16):
    day = d + datetime.timedelta(days=i)
    fake_days.append({"date": day.isoformat(), "weekday": "周" + "一二三四五六日"[day.weekday()],
                      "desc": "多云", "icon": "⛅", "min": 0 + i, "max": 8 + i,
                      "precip_prob": 20, "precip_mm": 0.0, "wind_kmh": 10, "feels_min": -1, "feels_max": 7})
fake = {"city": "seoul", "city_zh": "首尔", "days": fake_days, "source": "Open-Meteo",
        "source_url": "https://open-meteo.com/", "note": "远期预报仅供参考，出门前请再核对。", "updated": "2026-11-29 20:00"}
B.fetch_open_meteo = lambda city: dict(fake, city=city, city_zh=B.CITIES[city]["zh"])
B._wx16.clear()

c = TestClient(A.app)
r = c.get("/api/daily-brief")
check("daily-brief 200 includes concerts and weather_url", r.status_code == 200
      and isinstance(r.json().get("concerts"), list) and r.json().get("concerts_url") == "/concerts"
      and r.json().get("weather_url") == "/weather", r.text[:200])
r = c.get("/api/concerts")
check("api/concerts lists items and warning", r.status_code == 200 and r.json().get("items")
      and "谨防黄牛" in (r.json().get("warning") or ""), r.text[:200])
r = c.get("/api/weather?city=seoul")
j = r.json()
check("api/weather returns 14+ days", r.status_code == 200 and len(j.get("days") or []) >= 14
      and j["days"][0].get("min") is not None and "仅供参考" in (j.get("note") or ""), (len(j.get("days") or []), j.get("note")))
r = c.get("/api/weather?city=busan")
check("api/weather supports busan", r.status_code == 200 and r.json().get("city") == "busan")
r = c.get("/api/weather?city=nowhere")
check("api/weather unknown city 404", r.status_code == 404)

r = c.get("/concerts")
check("concerts page 200 with official-ticket warning", r.status_code == 200 and "谨防黄牛" in r.text
      and 'id="list"' in r.text and "/api/concerts" in r.text)
check("concerts page loads ticket helper and copy fallback", r.status_code == 200
      and "/static/concert-tix.js" in r.text and "LHConcerts.revealHash" in r.text
      and "复制链接" in r.text and "tix-copy" in r.text, r.text[:200])
r = c.get("/weather")
check("weather page 200 with source note", r.status_code == 200 and "远期预报仅供参考" in r.text
      and "/api/weather" in r.text and "釜山" in r.text)
r = c.get("/")
check("homepage wires weather and concert UI", r.status_code == 200 and 'href="/weather"' in r.text
      and "briefConcerts" in r.text and "购票信息" in r.text)
check("homepage concert cards link to /concerts#id and copy ticket urls", r.status_code == 200
      and "/static/concert-tix.js" in r.text and "brief-con-link" in r.text
      and "/concerts#" in r.text and "tix-copy" in r.text and "复制链接" in r.text, r.text[r.text.find("briefConcerts"):r.text.find("briefConcerts")+400] if "briefConcerts" in r.text else r.text[:200])
r = c.get("/static/concert-tix.js")
check("concert-tix helper is served", r.status_code == 200 and "openOfficial" in r.text
      and "MicroMessenger" in r.text and "channelsHTML" in r.text)

# fallback path: Open-Meteo fails, MET daily used
def boom(city):
    raise RuntimeError("offline")
B.fetch_open_meteo = boom
B.fetch_met_daily = lambda city: dict(fake, source="挪威气象局 MET Norway（CC BY 4.0）", days=fake_days[:10], city=city, city_zh=B.CITIES[city]["zh"])
B._wx16.clear()
r = c.get("/api/weather?city=seoul")
check("weather falls back to MET when Open-Meteo fails", r.status_code == 200 and "MET Norway" in (r.json().get("source") or "")
      and 3 <= len(r.json().get("days") or []) <= 16, r.json().get("source"))

print("%s passed, %s failed" % (ok, fail))
sys.exit(1 if fail else 0)
