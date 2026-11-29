"""今日旅韩速报：每天自动更新的首页信息卡（无需每天改代码或重新部署）。

内容全部来自可公开引用的数据源，取不到就不显示，不编造：
- 首尔天气：挪威气象局 MET Norway Locationforecast（CC BY 4.0，需注明来源）
- 参考汇率：欧洲央行（ECB）每日参考汇率，经 Frankfurter 公共接口读取
- 近期活动：static/events.json（人工核对的官方活动页面，带来源链接，按日期自动筛选）
- 每日贴士：static/daily-tips.json（取自本站已核对的攻略页，按日期轮换）
- 小编今日帖：数据库里官方账号最近发布的帖子

外部请求只在后台线程里做（keepalive 每小时一次，或缓存过期时触发），接口本身只读缓存，
所以不会因为外部网站慢而拖慢页面。日志不打印密钥或数据库地址。
"""
from __future__ import annotations

import datetime
import json
import os
import threading
import time

from fastapi import APIRouter

router = APIRouter()
KST = datetime.timezone(datetime.timedelta(hours=9))
BASE = os.path.dirname(os.path.abspath(__file__))
UA = "lvhanzhushou.com/1.0 (https://lvhanzhushou.com)"
SEOUL = (37.5665, 126.9780)

_cache = {"weather": None, "weather_t": 0.0, "fx": None, "fx_t": 0.0,
          "official": None, "official_t": 0.0, "visitseoul": None, "visitseoul_t": 0.0}
_lock = threading.Lock()
_refreshing = set()
WEATHER_TTL, FX_TTL, OFFICIAL_TTL, FAIL_RETRY = 3600, 3 * 3600, 600, 600

SYMBOL_ZH = [
    ("thunder", "雷阵雨"), ("heavysnow", "大雪"), ("lightsnow", "小雪"), ("snow", "下雪"),
    ("sleet", "雨夹雪"), ("heavyrain", "大雨"), ("lightrain", "小雨"), ("rain", "下雨"),
    ("fog", "有雾"), ("partlycloudy", "多云"), ("cloudy", "阴"), ("fair", "晴间多云"), ("clearsky", "晴"),
]


def today():
    return datetime.datetime.now(KST).date()


def _sym(code):
    code = (code or "").lower()
    for k, v in SYMBOL_ZH:
        if code.startswith(k):
            return v
    return ""


def _log(msg):
    print("daily brief: " + msg, flush=True)


# ---------------- fetchers (run in background) ----------------
def fetch_weather():
    import httpx
    r = httpx.get("https://api.met.no/weatherapi/locationforecast/2.0/compact",
                  params={"lat": SEOUL[0], "lon": SEOUL[1]}, headers={"User-Agent": UA}, timeout=10)
    r.raise_for_status()
    ts = r.json()["properties"]["timeseries"]
    now_kst = datetime.datetime.now(KST)
    d = now_kst.date()
    label = "今天"
    if now_kst.hour >= 18:          # 傍晚以后展示明天的预报，更有用
        d, label = d + datetime.timedelta(days=1), "明天"
    temps, rain, syms = [], 0.0, []
    now_t = None
    for row in ts:
        t = datetime.datetime.fromisoformat(row["time"].replace("Z", "+00:00")).astimezone(KST)
        det = row["data"]["instant"]["details"]
        if now_t is None:
            now_t = det.get("air_temperature")
        if t.date() != d:
            continue
        if det.get("air_temperature") is not None:
            temps.append(det["air_temperature"])
        n1 = row["data"].get("next_1_hours") or {}
        rain += float((n1.get("details") or {}).get("precipitation_amount") or 0)
        if 8 <= t.hour <= 20:
            s = _sym((n1.get("summary") or {}).get("symbol_code") or
                     ((row["data"].get("next_6_hours") or {}).get("summary") or {}).get("symbol_code"))
            if s:
                syms.append(s)
    if not temps and now_t is None:
        raise ValueError("empty forecast")
    desc = max(set(syms), key=syms.count) if syms else ""
    return {"date": today().isoformat(), "for_date": d.isoformat(), "label": label, "now": round(now_t, 1) if now_t is not None else None,
            "min": round(min(temps), 1) if temps else None, "max": round(max(temps), 1) if temps else None,
            "rain_mm": round(rain, 1), "desc": desc, "city": "首尔",
            "source": "挪威气象局 MET Norway（CC BY 4.0）", "source_url": "https://api.met.no/"}


def fetch_fx():
    import httpx
    r = httpx.get("https://api.frankfurter.dev/v1/latest", params={"base": "CNY", "symbols": "KRW,USD"},
                  headers={"User-Agent": UA}, timeout=10)
    r.raise_for_status()
    j = r.json()
    krw = float(j["rates"]["KRW"])
    if not (100 < krw < 400):
        raise ValueError("rate out of range")
    return {"cny_krw": round(krw, 2), "krw_1000_cny": round(1000 / krw, 2), "date": j.get("date"),
            "source": "欧洲央行参考汇率（经 Frankfurter）", "source_url": "https://www.frankfurter.app/"}


def fetch_official():
    from community import _db_url, db, q
    if not _db_url():
        return []
    with db() as conn:
        rows = q(conn, """SELECT p.id, p.title, p.board, p.created_at FROM c_posts p JOIN c_users u ON u.id=p.user_id
                          WHERE u.is_official AND NOT p.deleted AND COALESCE(p.status,'published')='published'
                          ORDER BY p.id DESC LIMIT 3""")
    return [{"id": r["id"], "title": r["title"], "board": r["board"],
             "date": r["created_at"].astimezone(KST).date().isoformat()} for r in rows]


VS_BASE = "https://chinese.visitseoul.net"


def fetch_visitseoul():
    """首尔市官方旅游网（VisitSeoul，首尔观光财团）的活动日历接口：今天起 4 周内的庆典 + 今天在展的展览。"""
    import httpx
    d = today()
    seen, events, exhibitions = set(), [], []
    with httpx.Client(timeout=10, headers={"User-Agent": UA, "Referer": VS_BASE + "/events-bk"}) as c:
        for off, typ in ((0, "events"), (7, "events"), (14, "events"), (21, "events"), (0, "exhibitions")):
            day = (d + datetime.timedelta(days=off)).strftime("%Y%m%d")
            r = c.post("%s/comm/api/eventListDay/zh-CN/%s/%s" % (VS_BASE, day, typ))
            r.raise_for_status()
            for e in (r.json().get("eventList") or []):
                key = e.get("cid") or e.get("postSj")
                if not key or key in seen or not e.get("postUri", "").startswith("/"):
                    continue
                seen.add(key)
                item = {"id": "vs-" + str(key), "title": (e.get("postSj") or "").strip(),
                        "start": e.get("schdulInfoBgnde"), "end": e.get("schdulInfoEndde"),
                        "place": (e.get("cmmnPlace") or "").strip() or "详见官方页面",
                        "fee": "详见官方页面", "tip": (e.get("sumry") or "").strip()[:80],
                        "source": "首尔市官方旅游网 VisitSeoul", "source_url": VS_BASE + e["postUri"], "auto": True}
                (exhibitions if e["postUri"].startswith("/exhibition/") else events).append(item)
    if not events and not exhibitions:
        raise ValueError("empty")
    return {"events": events, "exhibitions": exhibitions}


FETCHERS = {"weather": (fetch_weather, WEATHER_TTL), "fx": (fetch_fx, FX_TTL), "official": (fetch_official, OFFICIAL_TTL),
            "visitseoul": (fetch_visitseoul, 12 * 3600)}


def _refresh(name):
    fn, _ttl = FETCHERS[name]
    try:
        val = fn()
        with _lock:
            _cache[name], _cache[name + "_t"] = val, time.time()
    except Exception as e:  # noqa: BLE001
        _log("%s fetch failed %s" % (name, type(e).__name__))
        with _lock:   # keep the old value; retry after FAIL_RETRY
            _cache[name + "_t"] = time.time() - FETCHERS[name][1] + FAIL_RETRY
    finally:
        _refreshing.discard(name)


def get(name, background=True):
    """Return the cached value; if stale, refresh in a background thread (non-blocking)."""
    _fn, ttl = FETCHERS[name]
    with _lock:
        val, t = _cache[name], _cache[name + "_t"]
    stale = time.time() - t > ttl
    if name == "weather" and val and val.get("date") != today().isoformat():
        stale, val = True, None          # yesterday's forecast is not "today"
    if stale and name not in _refreshing:
        _refreshing.add(name)
        if background:
            threading.Thread(target=_refresh, args=(name,), daemon=True).start()
        else:
            _refresh(name)
            with _lock:
                val = _cache[name]
    return val


def warm():
    for n in FETCHERS:
        with _lock:
            _cache[n + "_t"] = 0.0
        get(n, background=False)


# ---------------- static data ----------------
def _load(name):
    try:
        with open(os.path.join(BASE, "static", name), encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


def _norm(t):
    import re
    return re.sub(r"[\s·・\-—–:：()（）《》<>“”\"']", "", t or "").lower()


def events_for(d, horizon=21, limit=6, extra=None):
    out, seen = [], set()
    for e in list(_load("events.json").get("items", [])) + list(extra or []):
        if (e.get("category") or "") == "concert":
            continue
        n = _norm(e.get("title"))
        if not n or any(n in x or x in n for x in seen):
            continue
        seen.add(n)
        try:
            s, t = datetime.date.fromisoformat(e["start"]), datetime.date.fromisoformat(e["end"])
        except Exception:  # noqa: BLE001
            continue
        if t < d or (s - d).days > horizon:
            continue
        item = dict(e)
        item["status"] = "ongoing" if s <= d else "upcoming"
        item["days_to_start"] = max(0, (s - d).days)
        item["days_left"] = (t - d).days
        out.append(item)
    out.sort(key=lambda x: (x["status"] != "ongoing", x["days_to_start"], x["days_left"]))
    return out[:limit]


def concerts_for(d, horizon=100, limit=20):
    """即将到来的演唱会（来自 events.json 里 category=concert 的人工核对条目）。"""
    out = []
    end_cap = datetime.date(2027, 2, 28)
    for e in _load("events.json").get("items", []):
        if (e.get("category") or "") != "concert":
            continue
        try:
            s, t_end = datetime.date.fromisoformat(e["start"]), datetime.date.fromisoformat(e["end"])
        except Exception:  # noqa: BLE001
            continue
        if t_end < d or t_end > end_cap or (s - d).days > horizon:
            continue
        item = dict(e)
        item["status"] = "ongoing" if s <= d else "upcoming"
        item["days_to_start"] = max(0, (s - d).days)
        item["days_left"] = (t_end - d).days
        out.append(item)
    out.sort(key=lambda x: (x["status"] != "ongoing", x["days_to_start"], x["start"], x["title"]))
    return out[:limit]


def tip_for(d):
    tips = _load("daily-tips.json").get("items", [])
    if not tips:
        return None
    return tips[d.toordinal() % len(tips)]


@router.get("/api/daily-brief")
def api_daily_brief():
    d = today()
    wd = "一二三四五六日"[d.weekday()]
    vs = get("visitseoul") or {}
    exh = [x for x in (vs.get("exhibitions") or []) if (x.get("end") or "") >= d.isoformat()]
    if exh:   # 每天换两个在展展览
        k = d.toordinal() % len(exh)
        exh = (exh[k:] + exh[:k])[:2]
    return {"date": d.isoformat(), "weekday": "周" + wd, "weather": get("weather"), "fx": get("fx"),
            "events": events_for(d, extra=vs.get("events")), "exhibitions": exh,
            "concerts": concerts_for(d),
            "more_events_url": VS_BASE + "/events-bk",
            "concerts_url": "/concerts", "weather_url": "/weather",
            "tip": tip_for(d), "official": get("official") or [],
            "note": "天气、汇率每天自动更新，仅供参考；活动与演唱会以主办方官方公告为准。谨防黄牛与诈骗，只在官方渠道购票。"}


# ---------------- 16-day forecast (Open-Meteo, fallback MET Norway) ----------------
CITIES = {
    "seoul": {"zh": "首尔", "lat": 37.5665, "lon": 126.9780},
    "busan": {"zh": "釜山", "lat": 35.1796, "lon": 129.0756},
    "jeju": {"zh": "济州", "lat": 33.4996, "lon": 126.5312},
}
WX16_TTL = 2 * 3600
_wx16 = {}  # city -> {"v": ..., "t": ...}
_wx16_lock = threading.Lock()

# WMO Weather interpretation codes used by Open-Meteo
_WMO = [
    ((0,), "晴", "☀️"),
    ((1,), "晴间多云", "🌤️"),
    ((2,), "多云", "⛅"),
    ((3,), "阴", "☁️"),
    ((45, 48), "有雾", "🌫️"),
    ((51, 53, 56), "小雨", "🌦️"),
    ((55, 57), "雨", "🌧️"),
    ((61, 80), "小雨", "🌦️"),
    ((63, 81), "中雨", "🌧️"),
    ((65, 82), "大雨", "🌧️"),
    ((66, 67), "冻雨", "🌧️"),
    ((71, 85), "小雪", "🌨️"),
    ((73, 86), "中雪", "🌨️"),
    ((75, 77), "大雪", "❄️"),
    ((95, 96, 99), "雷阵雨", "⛈️"),
]


def _wmo(code):
    try:
        code = int(code)
    except (TypeError, ValueError):
        return "", "🌡️"
    for keys, desc, icon in _WMO:
        if code in keys:
            return desc, icon
    return "天气代码 %s" % code, "🌡️"


def _http_client(timeout=12):
    import httpx
    try:
        return httpx.Client(timeout=timeout, headers={"User-Agent": UA},
                            transport=httpx.HTTPTransport(local_address="0.0.0.0"))
    except Exception:  # noqa: BLE001
        return httpx.Client(timeout=timeout, headers={"User-Agent": UA})


def fetch_open_meteo(city):
    import httpx
    info = CITIES[city]
    url = "https://api.open-meteo.com/v1/forecast"
    params = {
        "latitude": info["lat"], "longitude": info["lon"],
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,precipitation_sum,wind_speed_10m_max,apparent_temperature_max,apparent_temperature_min",
        "timezone": "Asia/Seoul", "forecast_days": 16,
    }
    last = None
    for attempt, to in enumerate((15, 25), 1):
        try:
            with _http_client(timeout=to) as c:
                r = c.get(url, params=params)
                r.raise_for_status()
                j = r.json()
            break
        except Exception as e:  # noqa: BLE001
            last = e
            if attempt == 2:
                raise
    else:
        raise last
    daily = j.get("daily") or {}
    dates = daily.get("time") or []
    if len(dates) < 7:
        raise ValueError("short forecast")
    days = []
    wdnames = "一二三四五六日"
    for i, ds in enumerate(dates):
        d = datetime.date.fromisoformat(ds)
        desc, icon = _wmo((daily.get("weather_code") or [None])[i] if i < len(daily.get("weather_code") or []) else None)
        def _num(key):
            arr = daily.get(key) or []
            if i >= len(arr) or arr[i] is None:
                return None
            try:
                return float(arr[i])
            except (TypeError, ValueError):
                return None
        tmin, tmax = _num("temperature_2m_min"), _num("temperature_2m_max")
        if tmin is None and tmax is None:
            continue
        pop = _num("precipitation_probability_max")
        days.append({
            "date": ds, "weekday": "周" + wdnames[d.weekday()],
            "desc": desc, "icon": icon,
            "min": None if tmin is None else round(tmin, 1),
            "max": None if tmax is None else round(tmax, 1),
            "precip_prob": None if pop is None else int(round(pop)),
            "precip_mm": (lambda v: None if v is None else round(v, 1))(_num("precipitation_sum")),
            "wind_kmh": (lambda v: None if v is None else round(v, 1))(_num("wind_speed_10m_max")),
            "feels_min": (lambda v: None if v is None else round(v, 1))(_num("apparent_temperature_min")),
            "feels_max": (lambda v: None if v is None else round(v, 1))(_num("apparent_temperature_max")),
        })
    if len(days) < 7:
        raise ValueError("too few days")
    return {
        "city": city, "city_zh": info["zh"], "days": days,
        "source": "Open-Meteo", "source_url": "https://open-meteo.com/",
        "note": "远期预报仅供参考，出门前请再核对。",
        "updated": datetime.datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
    }


def fetch_met_daily(city):
    """MET Norway compact：通常约 9–10 天，无降水概率时该字段留空。"""
    import httpx
    info = CITIES[city]
    with _http_client(timeout=12) as c:
        r = c.get("https://api.met.no/weatherapi/locationforecast/2.0/compact",
                  params={"lat": info["lat"], "lon": info["lon"]})
        r.raise_for_status()
        ts = r.json()["properties"]["timeseries"]
    by = {}
    for row in ts:
        t = datetime.datetime.fromisoformat(row["time"].replace("Z", "+00:00")).astimezone(KST)
        det = row["data"]["instant"]["details"]
        bucket = by.setdefault(t.date(), {"temps": [], "rain": 0.0, "syms": [], "winds": [], "feels": []})
        if det.get("air_temperature") is not None:
            bucket["temps"].append(det["air_temperature"])
        if det.get("wind_speed") is not None:
            bucket["winds"].append(det["wind_speed"] * 3.6)  # m/s -> km/h
        n1 = row["data"].get("next_1_hours") or {}
        bucket["rain"] += float((n1.get("details") or {}).get("precipitation_amount") or 0)
        if 8 <= t.hour <= 20:
            s = _sym((n1.get("summary") or {}).get("symbol_code") or
                     ((row["data"].get("next_6_hours") or {}).get("summary") or {}).get("symbol_code"))
            if s:
                bucket["syms"].append(s)
    ICON = {"晴": "☀️", "晴间多云": "🌤️", "多云": "⛅", "阴": "☁️", "有雾": "🌫️",
            "小雨": "🌦️", "下雨": "🌧️", "大雨": "🌧️", "小雪": "🌨️", "下雪": "🌨️", "大雪": "❄️",
            "雨夹雪": "🌨️", "雷阵雨": "⛈️"}
    wdnames = "一二三四五六日"
    days = []
    for d in sorted(by):
        b = by[d]
        if not b["temps"]:
            continue
        desc = max(set(b["syms"]), key=b["syms"].count) if b["syms"] else ""
        days.append({
            "date": d.isoformat(), "weekday": "周" + wdnames[d.weekday()],
            "desc": desc, "icon": ICON.get(desc, "🌡️"),
            "min": round(min(b["temps"]), 1), "max": round(max(b["temps"]), 1),
            "precip_prob": None,
            "precip_mm": round(b["rain"], 1),
            "wind_kmh": round(max(b["winds"]), 1) if b["winds"] else None,
            "feels_min": None, "feels_max": None,
        })
    if len(days) < 3:
        raise ValueError("short met forecast")
    return {
        "city": city, "city_zh": info["zh"], "days": days,
        "source": "挪威气象局 MET Norway（CC BY 4.0）", "source_url": "https://api.met.no/",
        "note": "当前为较短预报（未能取到完整两周数据），远期预报仅供参考，出门前请再核对。",
        "updated": datetime.datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
    }


def get_forecast(city="seoul", background=True):
    if city not in CITIES:
        city = "seoul"
    with _wx16_lock:
        rec = dict(_wx16.get(city) or {})
    val, t0 = rec.get("v"), rec.get("t") or 0.0
    stale = time.time() - t0 > WX16_TTL
    key = "wx16:" + city
    if stale and key not in _refreshing:
        _refreshing.add(key)

        def _run():
            try:
                try:
                    val2 = fetch_open_meteo(city)
                except Exception as e1:  # noqa: BLE001
                    _log("open-meteo %s failed %s, try MET" % (city, type(e1).__name__))
                    val2 = fetch_met_daily(city)
                with _wx16_lock:
                    _wx16[city] = {"v": val2, "t": time.time()}
            except Exception as e2:  # noqa: BLE001
                _log("forecast %s failed %s" % (city, type(e2).__name__))
                with _wx16_lock:
                    old = _wx16.get(city) or {}
                    # keep last good value; retry sooner
                    if old.get("v"):
                        _wx16[city] = {"v": old["v"], "t": time.time() - WX16_TTL + FAIL_RETRY}
            finally:
                _refreshing.discard(key)

        if background:
            threading.Thread(target=_run, daemon=True).start()
        else:
            _run()
            with _wx16_lock:
                rec = dict(_wx16.get(city) or {})
            val = rec.get("v")
    return val


@router.get("/api/weather")
def api_weather(city: str = "seoul"):
    city = (city or "seoul").strip().lower()
    if city not in CITIES:
        from fastapi import HTTPException
        raise HTTPException(404, "unknown city")
    data = get_forecast(city, background=False)
    if not data:
        return {"city": city, "city_zh": CITIES[city]["zh"], "days": [],
                "source": "", "source_url": "", "note": "暂时取不到预报，请稍后再看，或出门前查当地天气预报。",
                "updated": None, "cities": {k: v["zh"] for k, v in CITIES.items()}}
    out = dict(data)
    out["cities"] = {k: v["zh"] for k, v in CITIES.items()}
    return out


@router.get("/api/concerts")
def api_concerts():
    d = today()
    ev = _load("events.json")
    return {"date": d.isoformat(), "items": concerts_for(d),
            "disclaimer": ev.get("disclaimer") or "",
            "warning": "谨防黄牛与诈骗，只在官方渠道购票，转卖实名票可能无法入场。日期、票价和余票可能调整，请以官方售票页为准。",
            "updated": ev.get("updated")}


@router.get("/concerts")
def concerts_page():
    from seo import html_file_response
    return html_file_response("concerts.html", "/concerts")


@router.get("/weather")
def weather_page():
    from seo import html_file_response
    return html_file_response("weather.html", "/weather")

