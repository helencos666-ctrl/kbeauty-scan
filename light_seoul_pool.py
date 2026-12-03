"""「点亮首尔」内部发放池（仅内部配置，不对外展示）

- 对外统一说法：「首期 10 亿亮点，全部开放给大家领」。对外不说总量；以后再开放要作为新一期单独公布。

- 内部设定：亮点总量 1,000 亿；第 1 年最多发放其中 1%。
- 每日点亮（含好友加速、连续奖励）和邀请奖励从发放池扣。
- 发放进度到达里程碑时，每次点亮/邀请的发放量自动减半（按累计发放量的比例设里程碑）。
- 这里的数字只在内部配置和后台接口出现；任何用户页面、接口都不返回总量或"稀缺"之类说法。
- 亮点仍是店铺抵扣积分：不可购买、转让、兑现或提现，不承诺价值。
"""
from __future__ import annotations

import datetime

from community import KST, db, need_admin, q
from fastapi import APIRouter, HTTPException, Request

router = APIRouter()

INTERNAL_TOTAL_SUPPLY = 100_000_000_000          # 内部：1,000 亿
YEAR1_MAX_RELEASE_BP = 100                       # 内部：第 1 年最多 1%（万分比 100 = 1%）
# 减半里程碑：累计发放量达到「总量」的这些比例（万分比）时，发放量依次减半
HALVING_MILESTONES_BP = [25, 50, 75]             # 0.25%、0.5%、0.75%

PUBLIC_WORDING = "首期 10 亿亮点，全部开放给大家领"

POOL_KINDS = ("ls_tap", "ls_invite_inviter", "ls_invite_invitee")

MIGRATE_LS_POOL = """
CREATE TABLE IF NOT EXISTS ls_pool_releases (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT REFERENCES c_users(id) ON DELETE SET NULL,
  kind TEXT NOT NULL,
  amount BIGINT NOT NULL CHECK (amount >= 0),
  halving_level INT NOT NULL DEFAULT 0,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS ls_pool_meta (
  k TEXT PRIMARY KEY,
  v TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ls_invite_rewards (
  invitee_id BIGINT PRIMARY KEY REFERENCES c_users(id) ON DELETE CASCADE,
  inviter_id BIGINT NOT NULL REFERENCES c_users(id) ON DELETE CASCADE,
  merchant_id BIGINT NOT NULL,
  inviter_points INT NOT NULL,
  invitee_points INT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""

INVITE_INVITER_BASE = 50
INVITE_INVITEE_BASE = 20
INVITE_MONTHLY_CAP = 10


def year1_cap():
    return INTERNAL_TOTAL_SUPPLY * YEAR1_MAX_RELEASE_BP // 10000


def _program_start(conn):
    r = q(conn, "SELECT v FROM ls_pool_meta WHERE k='start'", one=True)
    if r:
        return datetime.datetime.fromisoformat(r["v"])
    now = datetime.datetime.now(datetime.timezone.utc)
    q(conn, "INSERT INTO ls_pool_meta(k,v) VALUES ('start',%s) ON CONFLICT (k) DO NOTHING", (now.isoformat(),))
    return now


def released(conn):
    return int(q(conn, "SELECT COALESCE(SUM(amount),0) AS s FROM ls_pool_releases", one=True)["s"])


def halving_level(rel):
    lvl = 0
    for bp in HALVING_MILESTONES_BP:
        if rel >= INTERNAL_TOTAL_SUPPLY * bp // 10000:
            lvl += 1
    return lvl


def scaled(base, lvl):
    """按减半次数缩小，向下取整，最少 1（base>0 时）。"""
    if base <= 0:
        return 0
    return max(1, int(base) >> lvl)


def allowance(conn, want):
    """本次最多能从池里发多少：受第 1 年上限约束（第 2 年起暂沿用同一上限，待定）。"""
    _program_start(conn)
    left = year1_cap() - released(conn)
    return max(0, min(int(want), left))


def record(conn, uid, kind, amount, lvl):
    if amount > 0:
        q(conn, "INSERT INTO ls_pool_releases(user_id,kind,amount,halving_level) VALUES (%s,%s,%s,%s)",
          (uid, kind, int(amount), int(lvl)))


def lock_pool(conn):
    q(conn, "SELECT pg_advisory_xact_lock(hashtext('ls_pool'))")


@router.get("/api/light-seoul/admin/pool")
def api_pool(req: Request):
    """内部后台：发放池状态。只给管理员。"""
    from light_seoul import enabled
    if not enabled():
        raise HTTPException(404, "页面不存在")
    with db() as conn:
        need_admin(conn, req)
        rel = released(conn)
        lvl = halving_level(rel)
        start = _program_start(conn)
        return {
            "internal_total_supply": INTERNAL_TOTAL_SUPPLY,
            "year1_cap": year1_cap(),
            "released": rel,
            "year1_left": max(0, year1_cap() - rel),
            "halving_level": lvl,
            "next_milestone": next((INTERNAL_TOTAL_SUPPLY * bp // 10000 for bp in HALVING_MILESTONES_BP
                                    if rel < INTERNAL_TOTAL_SUPPLY * bp // 10000), None),
            "tap_base_now": scaled(10, lvl),
            "program_start": start.astimezone(KST).isoformat(),
            "public_wording": PUBLIC_WORDING,
        }


def invite_reward_on_first_tap(conn, invitee_id, merchant_id, ledger_insert, expiry_for):
    """好友（被邀请人）第一次点亮时：邀请人和好友各得一次邀请奖励（单层），从发放池扣。
    沿用邀请有奖的排除规则：excluded / invalid / frozen 不发。"""
    inv = q(conn, """SELECT inviter_id, status FROM c_ref_invites WHERE invitee_id=%s""", (invitee_id,), one=True)
    if not inv or inv["status"] not in ("pending", "valid"):
        return None
    if q(conn, "SELECT 1 AS x FROM ls_invite_rewards WHERE invitee_id=%s", (invitee_id,), one=True):
        return None
    month_n = q(conn, """SELECT count(*) AS n FROM ls_invite_rewards WHERE inviter_id=%s
                         AND (created_at AT TIME ZONE 'Asia/Seoul') >= date_trunc('month', timezone('Asia/Seoul', now()))""",
                (inv["inviter_id"],), one=True)["n"]
    if month_n >= INVITE_MONTHLY_CAP:
        return None
    lock_pool(conn)
    lvl = halving_level(released(conn))
    left = max(0, year1_cap() - released(conn))
    a = min(scaled(INVITE_INVITER_BASE, lvl), left)
    b = min(scaled(INVITE_INVITEE_BASE, lvl), left - a)
    exp = expiry_for(conn, merchant_id)
    if a > 0:
        ledger_insert(conn, inv["inviter_id"], merchant_id, a, "ls_invite_inviter", "邀请奖励：好友首次点亮", exp,
                      idem="ls_inv_a:%d" % invitee_id)
    if b > 0:
        ledger_insert(conn, invitee_id, merchant_id, b, "ls_invite_invitee", "受邀奖励：首次点亮", exp,
                      idem="ls_inv_b:%d" % invitee_id)
    record(conn, inv["inviter_id"], "ls_invite_inviter", a, lvl)
    record(conn, invitee_id, "ls_invite_invitee", b, lvl)
    q(conn, """INSERT INTO ls_invite_rewards(invitee_id,inviter_id,merchant_id,inviter_points,invitee_points)
               VALUES (%s,%s,%s,%s,%s)""", (invitee_id, inv["inviter_id"], merchant_id, a, b))
    return {"inviter_points": a, "invitee_points": b}
