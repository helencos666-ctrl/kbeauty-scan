"""一次性：删除「首尔国际电影大奖 邀请5人领入场名额」活动的专属数据（2026-11-28 主办方取消，用户已确认删除）。

幂等（c_data_purge_log 有记录就不再跑），只打印行数，不打印账号/密钥信息：
  1) c_event_claims            —— 入场名额申请记录，整表删除（先数行数，再 DROP TABLE）
  2) c_ref_backfill            —— 邀请补录审计记录（全部，都是这次活动的补录）
  3) c_ref_invites 中 flags='管理员补录' 的行 —— 为活动补录进去的邀请绑定
  4) 小编发布的活动资讯帖「2026 第14届首尔国际电影大奖」—— 软删除（deleted=TRUE，站内通用的删除方式）
不碰：c_users、其它邀请绑定（普通「邀请有奖」）、c_ref_devices、优惠券、高级会员发放、其它功能的数据。
"""
from fastapi import HTTPException

JOB = "movie-event-purge-20261128"
POST_TITLE = "2026 第14届首尔国际电影大奖"


def _log(msg):
    print("purge movie event: " + msg, flush=True)


def _by(rows, key):
    out = {}
    for r in rows:
        out[r[key]] = out.get(r[key], 0) + 1
    return out


def purge_once():
    try:
        from community import _db_url, db, q
        if not _db_url():
            _log("skipped: database not configured")
            return
        with db() as conn:
            q(conn, """CREATE TABLE IF NOT EXISTS c_data_purge_log (
                         job TEXT PRIMARY KEY, detail TEXT NOT NULL DEFAULT '', created_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
            if q(conn, "SELECT 1 AS x FROM c_data_purge_log WHERE job=%s", (JOB,), one=True):
                return
            parts = []
            if q(conn, "SELECT to_regclass('public.c_event_claims') AS t", one=True)["t"]:
                claims = q(conn, "SELECT status FROM c_event_claims")
                q(conn, "DROP TABLE c_event_claims")
                parts.append("c_event_claims=%d %s (table dropped)" % (len(claims), _by(claims, "status")))
            else:
                parts.append("c_event_claims=absent")
            audit = q(conn, "DELETE FROM c_ref_backfill RETURNING outcome")
            parts.append("c_ref_backfill=%d %s" % (len(audit), _by(audit, "outcome")))
            inv = q(conn, "DELETE FROM c_ref_invites WHERE flags=%s RETURNING status", ("管理员补录",))
            parts.append("c_ref_invites(管理员补录)=%d %s" % (len(inv), _by(inv, "status")))
            from retention import OFFICIAL_NICK
            posts = q(conn, """UPDATE c_posts SET deleted=TRUE WHERE title=%s AND NOT deleted
                               AND user_id IN (SELECT id FROM c_users WHERE nickname=%s) RETURNING id""", (POST_TITLE, OFFICIAL_NICK))
            parts.append("official post hidden=%d" % len(posts))
            detail = "; ".join(parts)
            q(conn, "INSERT INTO c_data_purge_log(job,detail) VALUES (%s,%s)", (JOB, detail))
            _log(detail)
    except HTTPException:
        _log("skipped: database unavailable")
    except Exception as e:  # noqa: BLE001
        _log("failed: " + type(e).__name__)
