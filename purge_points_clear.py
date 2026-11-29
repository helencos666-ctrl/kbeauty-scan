"""一次性：全平台统一积分清零（2026-11-29，用户已确认：现有账号为内部/朋友号，不提前公告）。

幂等（c_data_purge_log 有记录就不再跑）。先把积分相关表备份到 bak_20261129_* 表，
若本机目录可写再写到 /workspace/lvhan-backup/points-clear-20261129/；然后把余额归零
（只追加 kind=platform_clear 的负数流水，不删历史表）。只打印汇总行数，不打印账号/密钥。

备份不含密钥：不导出 tp_kv（含签名密钥）、商家 PIN 哈希、会话、付款码原文、
ip/dev 哈希、邮箱和手机号。
"""
from __future__ import annotations

import csv
import datetime
import json
import os
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

JOB = "points-clear-20261129"
def backup_dir():
    raw = os.environ.get("POINTS_CLEAR_BACKUP_DIR") or "/workspace/lvhan-backup/points-clear-20261129"
    return Path(raw)

CLEAR_KIND = "platform_clear"
CLEAR_ITEM = "platform_clear:20261129"
CLEAR_NOTE = "平台统一积分清零（2026-11-29）。改由各店发放旅韩积分，只能在发放该积分的店铺使用。"
KST = datetime.timezone(datetime.timedelta(hours=9))

# (table, columns to copy/export, order)
BACKUP_SPECS = (
    ("c_points_ledger", "id,user_id,kind,points,day,item_key,note,counter_account,actor,created_at", "id"),
    ("tp_redemptions", "id,user_id,offer_id,merchant_id,code,cost,status,expires_at,redeemed_at,created_at", "id"),
    ("tp_payments", "id,user_id,merchant_id,bill_krw,amount,cashback_points,status,month,created_at", "id"),
    ("tp_pay_tokens", "id,user_id,status,expires_at,used_at,payment_id,created_at", "id"),
    ("tp_scans", "id,user_id,merchant_id,day,awarded,created_at", "id"),
    ("tp_settle_ledger", "id,account,merchant_id,kind,amount,ref,note,created_at", "id"),
    ("tp_fee_bills", "id,merchant_id,month,total_krw,status,created_at", "id"),
    ("tp_settlements", "id,merchant_id,month,total_krw,tx_count,settled_on,note,created_at", "id"),
    ("tp_offers", "id,merchant_id,title,terms,cost,stock,per_user_limit,valid_days,active,funded_by,created_at", "id"),
    ("tp_merchants", "id,slug,name,area,link,active,amount_redeem,per_tx_cap,daily_cap_krw,created_at", "id"),
    ("tp_user_state", "user_id,frozen,reason,updated_at", "user_id"),
    ("tp_flags", "id,user_id,merchant_id,kind,detail,status,created_at,closed_note", "id"),
    ("tp_admin_log", "id,action,user_id,target,amount,reason,created_at", "id"),
    ("tp_reviews", "id,user_id,merchant_id,body,status,review_note,created_at,reviewed_at", "id"),
)


def _log(msg):
    print("points clear 20261129: " + msg, flush=True)


def _bak_name(table):
    return "bak_20261129_" + table


def _table_exists(conn, name):
    from community import q
    r = q(conn, "SELECT to_regclass(%s) AS t", ("public." + name,), one=True)
    return bool(r and r["t"])


def _col_exists(conn, table, col):
    from community import q
    r = q(conn, """SELECT 1 AS x FROM information_schema.columns
                   WHERE table_schema='public' AND table_name=%s AND column_name=%s""",
          (table, col), one=True)
    return bool(r)


def _safe_cols(conn, table, cols):
    keep = []
    for c in cols.split(","):
        c = c.strip()
        if _col_exists(conn, table, c):
            keep.append(c)
    return keep


def _summary_balances(conn):
    from community import q
    if not _table_exists(conn, "c_points_ledger"):
        return {"users_with_balance": 0, "total_balance": 0, "ledger_rows": 0}
    tot = q(conn, "SELECT COUNT(*) AS n FROM c_points_ledger", one=True)
    bal = q(conn, """SELECT COUNT(*) AS users, COALESCE(SUM(s),0) AS total FROM (
                       SELECT SUM(points) AS s FROM c_points_ledger GROUP BY user_id HAVING SUM(points) <> 0
                     ) t""", one=True)
    return {
        "users_with_balance": int(bal["users"] or 0),
        "total_balance": int(bal["total"] or 0),
        "ledger_rows": int(tot["n"] or 0),
    }


def _serialize_row(row, keys):
    out = {}
    for k in keys:
        v = row[k]
        if hasattr(v, "isoformat"):
            v = v.isoformat()
        out[k] = v
    return out


def _write_files(conn, before, after, table_counts):
    """把备份表写到本机目录（Render 上该路径通常不可写，失败只记日志）。不含密钥。"""
    from community import q
    try:
        backup_dir().mkdir(parents=True, exist_ok=True)
    except OSError as e:
        _log("backup dir not writable: " + type(e).__name__)
        return False
    wrote = []
    for table, cols, order in BACKUP_SPECS:
        bak = _bak_name(table)
        if not _table_exists(conn, bak):
            continue
        keep = _safe_cols(conn, bak, cols)
        if not keep:
            continue
        ord_col = order if order in keep else keep[0]
        rows = q(conn, "SELECT " + ",".join(keep) + " FROM " + bak + " ORDER BY " + ord_col)
        path = backup_dir() / (table + ".csv")
        with path.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=keep, extrasaction="ignore")
            w.writeheader()
            for r in rows:
                w.writerow(_serialize_row(r, keep))
        wrote.append({"file": path.name, "rows": len(rows)})
    summary = {
        "job": JOB,
        "cleared_at": datetime.datetime.now(KST).isoformat(),
        "before": before,
        "after": after,
        "tables": table_counts,
        "files": wrote,
        "note": "No secrets. Excluded: tp_kv, pin hashes, sessions, pay-token codes, ip/dev hashes, emails, phones.",
    }
    (backup_dir() / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _log("wrote %d files to backup dir" % (len(wrote) + 1))
    return True


def export_rows(conn):
    """供管理员下载：优先从备份表读出；尚未清零时从源表读当前快照。不含密钥。"""
    from community import q
    out = {}
    for table, cols, order in BACKUP_SPECS:
        src = _bak_name(table) if _table_exists(conn, _bak_name(table)) else table
        if not _table_exists(conn, src):
            out[table] = []
            continue
        keep = _safe_cols(conn, src, cols)
        if not keep:
            out[table] = []
            continue
        ord_col = order if order in keep else keep[0]
        rows = q(conn, "SELECT " + ",".join(keep) + " FROM " + src + " ORDER BY " + ord_col)
        out[table] = [_serialize_row(r, keep) for r in rows]
    return out


def _insert_clear_row(conn, user_id, amount, today):
    """amount 为要扣掉的正数（即当前余额）。"""
    from community import q
    cols = ["user_id", "kind", "points", "day", "item_key", "note"]
    vals = [user_id, CLEAR_KIND, -int(amount), today, CLEAR_ITEM, CLEAR_NOTE]
    if _col_exists(conn, "c_points_ledger", "counter_account"):
        cols.append("counter_account")
        vals.append("sys:platform_clear")
    if _col_exists(conn, "c_points_ledger", "actor"):
        cols.append("actor")
        vals.append("system:points-clear-20261129")
    q(conn, "INSERT INTO c_points_ledger(" + ",".join(cols) + ") VALUES (" +
      ",".join(["%s"] * len(cols)) + ")", tuple(vals))


def run_once(write_files=True):
    """先备份再清零。已跑过则跳过。返回汇总字典；库未配置时返回 None。"""
    try:
        from community import _db_url, db, q
        if not _db_url():
            _log("skipped: database not configured")
            return None
        with db() as conn:
            q(conn, """CREATE TABLE IF NOT EXISTS c_data_purge_log (
                         job TEXT PRIMARY KEY, detail TEXT NOT NULL DEFAULT '', created_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
            prev = q(conn, "SELECT detail, created_at FROM c_data_purge_log WHERE job=%s", (JOB,), one=True)
            if prev:
                _log("already done")
                try:
                    info = json.loads(prev["detail"])
                except Exception:
                    info = {"job": JOB, "already": True}
                if write_files and not (backup_dir() / "summary.json").exists():
                    before = info.get("before") or _summary_balances(conn)
                    after = info.get("after") or {"users_with_balance": 0, "total_balance": 0, "ledger_rows": 0}
                    _write_files(conn, before, after, info.get("tables") or {})
                return info

            if not _table_exists(conn, "c_points_ledger"):
                info = {
                    "job": JOB,
                    "before": {"users_with_balance": 0, "total_balance": 0, "ledger_rows": 0},
                    "after": {"users_with_balance": 0, "total_balance": 0, "ledger_rows": 0},
                    "tables": {}, "cleared_users": 0, "voided_redemptions": 0, "voided_tokens": 0,
                }
                q(conn, "INSERT INTO c_data_purge_log(job,detail) VALUES (%s,%s)",
                  (JOB, json.dumps(info, ensure_ascii=False)))
                _log("no ledger table")
                return info

            table_counts = {}
            for table, cols, _order in BACKUP_SPECS:
                bak = _bak_name(table)
                if not _table_exists(conn, table):
                    table_counts[table] = 0
                    continue
                keep = _safe_cols(conn, table, cols)
                if not keep:
                    table_counts[table] = 0
                    continue
                if not _table_exists(conn, bak):
                    q(conn, "CREATE TABLE " + bak + " AS SELECT " + ",".join(keep) + " FROM " + table)
                n = q(conn, "SELECT COUNT(*) AS n FROM " + bak, one=True)["n"]
                table_counts[table] = int(n)

            before = _summary_balances(conn)

            voided_red = 0
            if _table_exists(conn, "tp_redemptions") and _col_exists(conn, "tp_redemptions", "status"):
                rows = q(conn, """UPDATE tp_redemptions SET status='void_clear'
                                  WHERE status='issued' RETURNING id""")
                voided_red = len(rows)

            voided_tok = 0
            if _table_exists(conn, "tp_pay_tokens") and _col_exists(conn, "tp_pay_tokens", "status"):
                rows = q(conn, """UPDATE tp_pay_tokens SET status='void_clear'
                                  WHERE status='active' RETURNING id""")
                voided_tok = len(rows)

            users = q(conn, """SELECT user_id, SUM(points)::int AS bal FROM c_points_ledger
                               GROUP BY user_id HAVING SUM(points) <> 0""")
            today = datetime.datetime.now(KST).date()
            cleared = 0
            for u in users:
                bal = int(u["bal"])
                if not bal:
                    continue
                q(conn, "SELECT id FROM c_users WHERE id=%s FOR UPDATE", (u["user_id"],))
                _insert_clear_row(conn, u["user_id"], bal, today)
                cleared += 1

            after = _summary_balances(conn)
            info = {
                "job": JOB,
                "before": before,
                "after": after,
                "tables": table_counts,
                "cleared_users": cleared,
                "voided_redemptions": voided_red,
                "voided_tokens": voided_tok,
            }
            q(conn, "INSERT INTO c_data_purge_log(job,detail) VALUES (%s,%s)",
              (JOB, json.dumps(info, ensure_ascii=False)))
            if write_files:
                info["files_written"] = _write_files(conn, before, after, table_counts)
            _log("users=%d balance_before=%d balance_after=%d ledger=%d" % (
                before["users_with_balance"], before["total_balance"],
                after["total_balance"], before["ledger_rows"]))
            return info
    except HTTPException:
        _log("skipped: database unavailable")
        return None
    except Exception as e:  # noqa: BLE001
        _log("failed: " + type(e).__name__)
        raise


router = APIRouter()


@router.get("/api/admin/tp/points-clear-20261129")
def api_admin_points_clear_status(req: Request):
    """清零汇总（只含行数与总余额，不含账号或密钥）。"""
    from community import db, need_admin, q
    with db() as conn:
        need_admin(conn, req)
        q(conn, """CREATE TABLE IF NOT EXISTS c_data_purge_log (
                     job TEXT PRIMARY KEY, detail TEXT NOT NULL DEFAULT '', created_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
        prev = q(conn, "SELECT detail, created_at FROM c_data_purge_log WHERE job=%s", (JOB,), one=True)
        summary = _summary_balances(conn)
        out = {"job": JOB, "done": bool(prev), "current": summary}
        if prev:
            try:
                out["log"] = json.loads(prev["detail"])
            except Exception:
                out["log"] = {"detail": prev["detail"]}
        return out


@router.get("/api/admin/tp/points-backup-20261129")
def api_admin_points_backup(req: Request):
    """下载积分备份（备份表优先；不含密钥、邮箱、手机号、PIN 和签名密钥）。"""
    from community import db, need_admin
    with db() as conn:
        need_admin(conn, req)
        return {"job": JOB, "tables": export_rows(conn),
                "note": "No secrets. Excluded: tp_kv, pin hashes, sessions, pay-token codes, ip/dev hashes, emails, phones."}
