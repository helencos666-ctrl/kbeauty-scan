"""「点亮首尔」小游戏（样板）：每日首尔知识问答、集章打卡路线。

- 独立子模块，挂在 light_seoul 的 router 下，接口命名空间同为 /api/light-seoul/*。
- 问答：每天 3 题，每答对 1 题得 5 亮点；每天只能提交一次。
- 集章：到店铺或景点扫码 / 输入印章码，集齐一条路线得路线奖励。
- 亮点按店记账，记入用户选择的出资店铺；不可购买、转让、兑现或提现。
- 开关：需 LIGHT_SEOUL_PROTO 且 LIGHT_SEOUL_GAMES（默认关闭，暂缓；代码保留）。
"""
from __future__ import annotations

import datetime
import hashlib

from fastapi import APIRouter, HTTPException, Request

from community import KST, _json, csrf, current_user, db, ip_of, limit, need_user, q
import shop_points as SP
import light_seoul as LS

router = APIRouter()


def _need_games():
    LS._need_enabled()
    if not LS.games_enabled():
        raise HTTPException(404, "页面不存在")

QUIZ_PER_DAY = 3
QUIZ_POINTS_EACH = 5
CODE_RE_MAX = 32

MIGRATE_LS_GAMES = """
CREATE TABLE IF NOT EXISTS ls_quiz_answers (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT NOT NULL REFERENCES c_users(id) ON DELETE CASCADE,
  day DATE NOT NULL,
  merchant_id BIGINT NOT NULL REFERENCES tp_merchants(id),
  correct INT NOT NULL,
  points INT NOT NULL,
  answers TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (user_id, day)
);
CREATE TABLE IF NOT EXISTS ls_stamp_spots (
  id BIGSERIAL PRIMARY KEY,
  code TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'spot',
  area TEXT NOT NULL DEFAULT '',
  active BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE TABLE IF NOT EXISTS ls_stamp_routes (
  id BIGSERIAL PRIMARY KEY,
  slug TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  reward_points INT NOT NULL DEFAULT 0,
  active BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE TABLE IF NOT EXISTS ls_stamp_route_spots (
  route_id BIGINT NOT NULL REFERENCES ls_stamp_routes(id) ON DELETE CASCADE,
  spot_id BIGINT NOT NULL REFERENCES ls_stamp_spots(id) ON DELETE CASCADE,
  pos INT NOT NULL DEFAULT 0,
  PRIMARY KEY (route_id, spot_id)
);
CREATE TABLE IF NOT EXISTS ls_user_stamps (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT NOT NULL REFERENCES c_users(id) ON DELETE CASCADE,
  spot_id BIGINT NOT NULL REFERENCES ls_stamp_spots(id),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (user_id, spot_id)
);
CREATE TABLE IF NOT EXISTS ls_route_rewards (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT NOT NULL REFERENCES c_users(id) ON DELETE CASCADE,
  route_id BIGINT NOT NULL REFERENCES ls_stamp_routes(id),
  merchant_id BIGINT NOT NULL REFERENCES tp_merchants(id),
  points INT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (user_id, route_id)
);
"""

# 题库（样板题，内容为常识性介绍，上线前需人工核对）
QUIZ = [
    {"q": "南山首尔塔在哪座山上？", "opts": ["南山", "北汉山", "冠岳山", "仁王山"], "a": 0},
    {"q": "景福宫是哪个朝代修建的正宫？", "opts": ["高丽", "朝鲜", "新罗", "百济"], "a": 1},
    {"q": "明洞主要以什么闻名？", "opts": ["滑雪场", "购物与美妆", "海边浴场", "农田"], "a": 1},
    {"q": "清溪川是一条什么样的地方？", "opts": ["城市中的溪流步道", "山顶湖泊", "地下商场", "机场跑道"], "a": 0},
    {"q": "北村韩屋村可以看到什么传统建筑？", "opts": ["韩屋", "蒙古包", "石窟", "灯塔"], "a": 0},
    {"q": "汉江从首尔的哪个方向流过市区？", "opts": ["东西向横穿", "只在北边", "不经过首尔", "只在地下"], "a": 0},
    {"q": "东大门一带以什么闻名？", "opts": ["时装批发与设计广场（DDP）", "滑雪", "葡萄园", "渔港"], "a": 0},
    {"q": "仁寺洞以什么闻名？", "opts": ["传统工艺品和画廊", "汽车工厂", "海水浴场", "滑雪场"], "a": 0},
    {"q": "首尔的地铁线路通常用什么区分？", "opts": ["颜色和号线", "动物名字", "水果名字", "星座"], "a": 0},
    {"q": "南大门市场是什么样的地方？", "opts": ["传统市场", "高尔夫球场", "机场", "博物馆"], "a": 0},
    {"q": "弘大一带以什么氛围闻名？", "opts": ["年轻人文化和街头表演", "重工业", "农田", "港口"], "a": 0},
    {"q": "乐天世界是什么？", "opts": ["主题乐园", "火车站", "图书馆", "体育场"], "a": 0},
]


def _daily_questions(day: datetime.date):
    """按日期确定当天 3 题（所有人同一套），返回题库下标。"""
    seed = int(hashlib.sha256(("ls-quiz|" + day.isoformat()).encode()).hexdigest(), 16)
    idx = list(range(len(QUIZ)))
    # 简单确定性洗牌
    for i in range(len(idx) - 1, 0, -1):
        seed, j = divmod(seed, i + 1)
        idx[i], idx[j] = idx[j], idx[i]
    return idx[:QUIZ_PER_DAY]


def _merchant_ok(conn, mid):
    m = q(conn, "SELECT id, name FROM tp_merchants WHERE id=%s AND active", (mid,), one=True)
    if not m:
        raise HTTPException(400, "请选择一家合作店铺")
    return m


def _award(conn, uid, mid, pts, kind, note, idem):
    if pts <= 0:
        return None
    return LS._ledger_insert(conn, uid, mid, pts, kind, note, LS._expiry_for(conn, mid), idem=idem)


@router.get("/api/light-seoul/quiz")
def api_quiz(req: Request):
    _need_games()
    today = LS.kst_today()
    ids = _daily_questions(today)
    with db() as conn:
        u = current_user(conn, req)
        done = None
        if u:
            done = q(conn, "SELECT correct, points, answers FROM ls_quiz_answers WHERE user_id=%s AND day=%s",
                     (u["id"], today), one=True)
        qs = []
        for i, qi in enumerate(ids):
            item = {"n": i, "q": QUIZ[qi]["q"], "opts": QUIZ[qi]["opts"]}
            if done:
                item["answer"] = QUIZ[qi]["a"]
            qs.append(item)
        out = {"unit": LS.UNIT, "today": today.isoformat(), "questions": qs,
               "points_each": QUIZ_POINTS_EACH, "logged_in": bool(u),
               "merchants": [{"id": m["id"], "name": m["name"]} for m in LS._merchants(conn)]}
        if done:
            picks = [int(x) if x not in ("", "None") else None for x in (done["answers"] or "").split(",")]
            out["done"] = {"correct": int(done["correct"]), "points": int(done["points"]), "picks": picks}
        return out


@router.post("/api/light-seoul/quiz/submit")
async def api_quiz_submit(req: Request):
    _need_games()
    csrf(req)
    d = await _json(req)
    with db() as conn:
        u = need_user(conn, req)
        uid = u["id"]
        limit("lsquiz:" + str(uid), 10, 60, "操作太频繁，请稍后再试")
        m = _merchant_ok(conn, int(d.get("merchant_id") or 0))
        today = LS.kst_today()
        q(conn, "SELECT id FROM c_users WHERE id=%s FOR UPDATE", (uid,), one=True)
        if q(conn, "SELECT 1 AS x FROM ls_quiz_answers WHERE user_id=%s AND day=%s", (uid, today), one=True):
            raise HTTPException(400, "今天的问答已经做过了，明天再来")
        picks = d.get("answers")
        if not isinstance(picks, list) or len(picks) != QUIZ_PER_DAY:
            raise HTTPException(400, "请回答全部 %d 题" % QUIZ_PER_DAY)
        ids = _daily_questions(today)
        correct = 0
        detail = []
        norm = []
        for i, qi in enumerate(ids):
            try:
                p = int(picks[i])
            except (TypeError, ValueError):
                p = -1
            ok = p == QUIZ[qi]["a"]
            correct += 1 if ok else 0
            norm.append(str(p))
            detail.append({"n": i, "correct": ok, "answer": QUIZ[qi]["a"]})
        pts = correct * QUIZ_POINTS_EACH
        q(conn, """INSERT INTO ls_quiz_answers(user_id,day,merchant_id,correct,points,answers)
                   VALUES (%s,%s,%s,%s,%s,%s)""", (uid, today, m["id"], correct, pts, ",".join(norm)))
        _award(conn, uid, m["id"], pts, "ls_quiz", "每日首尔问答：答对 %d 题" % correct, "ls_quiz:%s" % today.isoformat())
        return {"ok": True, "correct": correct, "points": pts, "detail": detail, "merchant": m["name"],
                "balance": SP.balance(conn, uid, m["id"])}


def _routes_payload(conn, uid):
    routes = q(conn, "SELECT id, slug, name, reward_points FROM ls_stamp_routes WHERE active ORDER BY id")
    got = set()
    rewarded = {}
    if uid:
        got = {r["spot_id"] for r in q(conn, "SELECT spot_id FROM ls_user_stamps WHERE user_id=%s", (uid,))}
        rewarded = {r["route_id"]: r for r in q(conn, "SELECT * FROM ls_route_rewards WHERE user_id=%s", (uid,))}
    out = []
    for r in routes:
        spots = q(conn, """SELECT s.id, s.name, s.kind, s.area, rs.pos FROM ls_stamp_route_spots rs
                           JOIN ls_stamp_spots s ON s.id=rs.spot_id WHERE rs.route_id=%s AND s.active
                           ORDER BY rs.pos, s.id""", (r["id"],))
        items = [{"id": s["id"], "name": s["name"], "kind": s["kind"], "area": s["area"], "got": s["id"] in got}
                 for s in spots]
        n_got = sum(1 for s in items if s["got"])
        out.append({"id": r["id"], "slug": r["slug"], "name": r["name"], "reward_points": int(r["reward_points"]),
                    "spots": items, "got": n_got, "total": len(items),
                    "complete": len(items) > 0 and n_got == len(items),
                    "rewarded": r["id"] in rewarded})
    return out


@router.get("/api/light-seoul/stamps")
def api_stamps(req: Request):
    _need_games()
    with db() as conn:
        u = current_user(conn, req)
        return {"unit": LS.UNIT, "logged_in": bool(u), "routes": _routes_payload(conn, u["id"] if u else None),
                "merchants": [{"id": m["id"], "name": m["name"]} for m in LS._merchants(conn)]}


@router.post("/api/light-seoul/stamps/collect")
async def api_stamp_collect(req: Request):
    _need_games()
    csrf(req)
    d = await _json(req)
    code = str(d.get("code") or "").strip().upper()[:CODE_RE_MAX]
    with db() as conn:
        u = need_user(conn, req)
        uid = u["id"]
        limit("lsstamp:" + str(uid), 10, 60, "操作太频繁，请稍后再试")
        limit("lsstampip:" + ip_of(req), 30, 600, "尝试次数太多，请稍后再试")
        spot = q(conn, "SELECT * FROM ls_stamp_spots WHERE code=%s AND active", (code,), one=True)
        if not spot:
            limit("lsstampbad:" + ip_of(req), 10, 600, "错误次数太多，请 10 分钟后再试")
            raise HTTPException(404, "印章码不对，请核对后再试")
        ins = q(conn, """INSERT INTO ls_user_stamps(user_id,spot_id) VALUES (%s,%s)
                         ON CONFLICT (user_id, spot_id) DO NOTHING RETURNING id""", (uid, spot["id"]), one=True)
        return {"ok": True, "already": ins is None, "spot": spot["name"],
                "routes": _routes_payload(conn, uid)}


@router.post("/api/light-seoul/stamps/claim")
async def api_stamp_claim(req: Request):
    _need_games()
    csrf(req)
    d = await _json(req)
    with db() as conn:
        u = need_user(conn, req)
        uid = u["id"]
        m = _merchant_ok(conn, int(d.get("merchant_id") or 0))
        route = q(conn, "SELECT * FROM ls_stamp_routes WHERE id=%s AND active", (int(d.get("route_id") or 0),), one=True)
        if not route:
            raise HTTPException(404, "路线不存在")
        q(conn, "SELECT id FROM c_users WHERE id=%s FOR UPDATE", (uid,), one=True)
        routes = {r["id"]: r for r in _routes_payload(conn, uid)}
        info = routes.get(route["id"])
        if not info or not info["complete"]:
            raise HTTPException(400, "这条路线还没集齐")
        if info["rewarded"]:
            raise HTTPException(400, "这条路线的奖励已经领过了")
        pts = int(route["reward_points"])
        q(conn, """INSERT INTO ls_route_rewards(user_id,route_id,merchant_id,points) VALUES (%s,%s,%s,%s)""",
          (uid, route["id"], m["id"], pts))
        _award(conn, uid, m["id"], pts, "ls_route", "集章路线完成：%s" % route["name"], "ls_route:%d" % route["id"])
        return {"ok": True, "points": pts, "route": route["name"], "merchant": m["name"],
                "routes": _routes_payload(conn, uid)}
