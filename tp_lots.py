"""旅行币积分 · 积分批次（FIFO）：过期 + 持有上限。

- 每笔正数流水就是一个「批次」（lot），按入账时间先进先出：任何扣减（抵扣、兑换、过期、超上限）都先消耗最早的批次。
- 过期：批次入账满 expiry_days（默认 365 天）仍未用完的部分，记一笔 kind='expire' 的负数流水。
- 持有上限：余额超过 hold_cap（默认 100,000 积分）时，记一笔 kind='cap_trim' 的负数流水把超出部分扣掉；
  按 FIFO，被挤掉的是最早的批次（新积分挤掉最老的积分）。
- 只追加流水，不改历史；可重复执行（幂等）。调用前应已锁住用户行（SELECT ... FOR UPDATE）。
"""
from __future__ import annotations

import datetime

from community import q

DEFAULTS = {"expiry_days": 365, "hold_cap": 100000, "cb_user_daily_cap": 20000, "cb_merchant_daily_cap": 200000}
LIMITS = {"expiry_days": (30, 3650), "hold_cap": (1000, 10_000_000), "cb_user_daily_cap": (0, 1_000_000),
          "cb_merchant_daily_cap": (0, 10_000_000)}


def setting(conn, key):
    r = q(conn, "SELECT v FROM tp_kv WHERE k=%s", ("set:" + key,), one=True)
    try:
        v = int(r["v"]) if r else DEFAULTS[key]
    except Exception:
        v = DEFAULTS[key]
    lo, hi = LIMITS[key]
    return v if lo <= v <= hi else DEFAULTS[key]


def settings(conn):
    return {k: setting(conn, k) for k in DEFAULTS}


def _lots(conn, uid):
    """返回 [(id, created_at, points, remaining)]，按 FIFO 分摊所有负数流水后的剩余量。"""
    pos = q(conn, "SELECT id, created_at, points FROM c_points_ledger WHERE user_id=%s AND points>0 ORDER BY created_at, id", (uid,))
    used = -int(q(conn, "SELECT COALESCE(SUM(points),0) AS s FROM c_points_ledger WHERE user_id=%s AND points<0", (uid,), one=True)["s"])
    out = []
    for r in pos:
        take = min(used, int(r["points"]))
        used -= take
        out.append((r["id"], r["created_at"], int(r["points"]), int(r["points"]) - take))
    return out


def enforce(conn, uid):
    """过期 + 持有上限。返回 {"expired": n, "trimmed": n}。"""
    from travel_points import post_entry, balance
    days = setting(conn, "expiry_days")
    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)
    expired = sum(rem for _, ts, _, rem in _lots(conn, uid) if rem > 0 and ts < cutoff)
    if expired > 0:
        lid = post_entry(conn, uid, "expire", -expired, counter="sys:expire", note="积分过期（入账满 %d 天）" % days)
        from feature_flags import unified_points_enabled
        if unified_points_enabled():
            settle_entry(conn, "points_liability", "expire_release", -expired, ref="ledger:%s" % lid, note="过期积分释放平台负债")
            settle_entry(conn, "breakage_income", "expire_breakage", expired, ref="ledger:%s" % lid, note="过期积分收益")
    cap = setting(conn, "hold_cap")
    over = balance(conn, uid) - cap
    if over > 0:
        lid = post_entry(conn, uid, "cap_trim", -over, counter="sys:cap_trim",
                         note="超过持有上限 %s，最早的积分被新积分替换" % "{:,}".format(cap))
        from feature_flags import unified_points_enabled
        if unified_points_enabled():
            settle_entry(conn, "points_liability", "cap_trim_release", -over, ref="ledger:%s" % lid, note="超上限作废释放平台负债")
            settle_entry(conn, "breakage_income", "cap_trim_breakage", over, ref="ledger:%s" % lid, note="超上限作废积分收益")
    return {"expired": max(0, expired), "trimmed": max(0, over)}


def settle_entry(conn, account, kind, amount, *, merchant_id=None, ref="", note=""):
    """延迟结算账本（只记账、不动钱；只追加）。account：points_liability / breakage_income /
    payable:<商家>（平台欠商家）/ fee_recv:<商家>（商家欠平台推广费）。"""
    if amount:
        q(conn, "INSERT INTO tp_settle_ledger(account,merchant_id,kind,amount,ref,note) VALUES (%s,%s,%s,%s,%s,%s)",
          (account, merchant_id, kind, int(amount), ref, note[:200]))


REMIND_DAYS = 30


def expiry_info(conn, uid):
    days = setting(conn, "expiry_days")
    soon = {}
    for _, ts, _, rem in _lots(conn, uid):
        if rem > 0:
            d = (ts + datetime.timedelta(days=days)).astimezone(datetime.timezone(datetime.timedelta(hours=9))).date().isoformat()
            soon[d] = soon.get(d, 0) + rem
    nxt = sorted(soon.items())[:3]
    today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).date()
    lim = (today + datetime.timedelta(days=REMIND_DAYS)).isoformat()
    due = [(d, p) for d, p in sorted(soon.items()) if d <= lim]
    remind = None
    if due:
        remind = {"points": sum(p for _, p in due), "first_date": due[0][0], "days": REMIND_DAYS,
                  "ko": "30일 안에 %s 포인트가 소멸됩니다 (첫 소멸일 %s). 기한 전에 사용하세요." % ("{:,}".format(sum(p for _, p in due)), due[0][0]),
                  "zh": "有 %s 积分将在 %s 起陆续过期（30 天内），请尽快使用。" % ("{:,}".format(sum(p for _, p in due)), due[0][0])}
    return {"expiry_days": days, "hold_cap": setting(conn, "hold_cap"),
            "next": [{"date": d, "points": p} for d, p in nxt], "reminder": remind}


def run_all(conn):
    """批量：对所有有余额的用户执行过期与上限（后台按钮/定时任务用）。"""
    rows = q(conn, "SELECT user_id FROM c_points_ledger GROUP BY user_id HAVING SUM(points) > 0")
    tot = {"users": 0, "expired": 0, "trimmed": 0}
    for r in rows:
        q(conn, "SELECT id FROM c_users WHERE id=%s FOR UPDATE", (r["user_id"],))
        x = enforce(conn, r["user_id"])
        if x["expired"] or x["trimmed"]:
            tot["users"] += 1
        tot["expired"] += x["expired"]; tot["trimmed"] += x["trimmed"]
    return tot
