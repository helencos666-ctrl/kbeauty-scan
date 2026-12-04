"""旅韩助手 · 旅行币积分（第 1 阶段：链下积分，不发币）

规则（对外口径）：积分不可购买、不可转让、不可兑换现金，仅用于兑换商家出资的优惠券。
没有代币、没有区块链、没有充值入口。

- 账本：沿用 c_points_ledger（只追加，不改写）。每行都是一笔分录：用户账户 ↔ 系统对方账户
  （counter_account，如 sys:issue:checkin / sys:redeem:offer:3 / sys:adjust），余额 = 流水求和。
  数据库触发器禁止 UPDATE；DELETE 只在「注销账号」时由 delete_user_data 显式放行。
- 赚取：每日签到（原有）、到店扫码（商家动态码 30 秒一换、60 秒内有效、HMAC 签名）、
  点评通过审核、邀请好友（好友首次到店扫码后，沿用一台设备一个账号的邀请规则）。
- 兑换：商家出资的优惠券，扣积分生成兑换码，到店由商家员工页核销；过期未用自动退回积分。
- 风控：用户/设备/IP 限流、每日总上限、同设备多账号拦截、同 IP 多账号标记与拦截、
  商家扫码异常集中标记、24 小时内多次标记自动冻结；管理员冻结/调整必须写理由并留日志。
- 签名密钥只在服务端：优先环境变量 TP_SIGNING_KEY，否则首次运行时随机生成存库（不出现在前端或日志）。
"""
from __future__ import annotations

import datetime, hashlib, hmac, os, re, secrets, time

from fastapi import APIRouter, HTTPException, Request, Response

from community import (KST, _json, _page, _ts, check_pw, clean_text, csrf, current_user, db, hash_pw,
                       ip_of, limit, need_admin, need_user, q)

router = APIRouter()

from feature_flags import POINTS_PUBLIC_NAME, UNIFIED_POINTS_OFF_MSG, unified_points_enabled
POINTS_NAME = POINTS_PUBLIC_NAME
DISCLAIMER = UNIFIED_POINTS_OFF_MSG
DAILY_TOTAL_CAP = 200          # 每人每天最多获得的积分（所有途径合计，不含管理员调整与退回）
NEW_USER_DAYS = 7              # 新账号前 7 天：到店/点评/邀请奖励减半（防批量注册）
IP_USERS_FLAG = 3              # 同一 IP 当天 ≥3 个账号领奖 → 标记
IP_USERS_BLOCK = 10            # 同一 IP 当天 ≥10 个账号领奖 → 暂停到店奖励（签到只提示不拦截）
MERCHANT_BURST = 30            # 同一商家 10 分钟内 ≥30 次扫码 → 标记
AUTO_FREEZE_FLAGS = 3          # 24 小时内 ≥3 条风控标记 → 自动冻结待人工复核
ADJUST_MAX = 1000              # 管理员单次调整上限
QR_STEP = 30                   # 商家动态码 30 秒一换，接受当前与上一个窗口（≤60 秒）
PIN_FAIL_LOCK = 5              # 商家 PIN 连错 5 次锁 15 分钟
CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"

DEFAULT_RULES = [
    # kind, label, points, daily_cap, monthly_cap, half_for_new
    ("scan", "到店扫码打卡", 50, 3, 0, True),
    ("review", "点评通过审核", 20, 2, 0, True),
    ("invite", "邀请好友（好友首次到店扫码后）", 100, 0, 10, True),
]
EARN_KINDS = {r[0] for r in DEFAULT_RULES}
NO_CAP_KINDS = ("admin_adjust", "redeem", "redeem_refund", "merchant_pay", "merchant_pay_void",
                "cashback", "cashback_void", "expire", "cap_trim")   # 返现另有每日上限（tp_lots 设置）

MIGRATE_TP = """
ALTER TABLE c_points_ledger ADD COLUMN IF NOT EXISTS counter_account TEXT;
ALTER TABLE c_points_ledger ADD COLUMN IF NOT EXISTS ip_hash TEXT;
ALTER TABLE c_points_ledger ADD COLUMN IF NOT EXISTS dev_hash TEXT;
ALTER TABLE c_points_ledger ADD COLUMN IF NOT EXISTS actor TEXT;
CREATE INDEX IF NOT EXISTS c_points_ledger_day_idx ON c_points_ledger(day, kind);
CREATE UNIQUE INDEX IF NOT EXISTS c_points_invite_uidx ON c_points_ledger(item_key) WHERE kind = 'invite';
CREATE UNIQUE INDEX IF NOT EXISTS c_points_review_uidx ON c_points_ledger(item_key) WHERE kind = 'review';
CREATE UNIQUE INDEX IF NOT EXISTS c_points_refund_uidx ON c_points_ledger(item_key) WHERE kind = 'redeem_refund';

DROP TRIGGER IF EXISTS c_points_ledger_guard_trg ON c_points_ledger;
UPDATE c_points_ledger SET counter_account = CASE WHEN points >= 0 THEN 'sys:issue:' || kind ELSE 'sys:burn:' || kind END
 WHERE counter_account IS NULL;
CREATE OR REPLACE FUNCTION c_points_ledger_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.counter_account IS NULL THEN
      NEW.counter_account := CASE WHEN NEW.points >= 0 THEN 'sys:issue:' || NEW.kind ELSE 'sys:burn:' || NEW.kind END;
    END IF;
    RETURN NEW;
  ELSIF TG_OP = 'UPDATE' THEN
    RAISE EXCEPTION 'c_points_ledger is append-only';
  ELSE
    IF current_setting('lvhan.ledger_purge', true) = '1' THEN RETURN OLD; END IF;
    RAISE EXCEPTION 'c_points_ledger is append-only';
  END IF;
END $$;
CREATE TRIGGER c_points_ledger_guard_trg BEFORE INSERT OR UPDATE OR DELETE ON c_points_ledger
  FOR EACH ROW EXECUTE FUNCTION c_points_ledger_guard();

CREATE TABLE IF NOT EXISTS tp_kv (k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tp_rules (
  kind TEXT PRIMARY KEY, label TEXT NOT NULL, points INT NOT NULL CHECK (points >= 0 AND points <= 500),
  daily_cap INT NOT NULL DEFAULT 0, monthly_cap INT NOT NULL DEFAULT 0,
  half_for_new BOOLEAN NOT NULL DEFAULT TRUE, enabled BOOLEAN NOT NULL DEFAULT TRUE,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS tp_merchants (
  id BIGSERIAL PRIMARY KEY, slug TEXT NOT NULL UNIQUE, name TEXT NOT NULL, area TEXT NOT NULL DEFAULT '',
  link TEXT NOT NULL DEFAULT '', active BOOLEAN NOT NULL DEFAULT FALSE, pin_hash TEXT,
  qr_version INT NOT NULL DEFAULT 1, pin_fail INT NOT NULL DEFAULT 0, locked_until TIMESTAMPTZ,
  daily_scan_cap INT NOT NULL DEFAULT 300, created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS tp_offers (
  id BIGSERIAL PRIMARY KEY, merchant_id BIGINT NOT NULL REFERENCES tp_merchants(id),
  title TEXT NOT NULL, terms TEXT NOT NULL DEFAULT '', cost INT NOT NULL CHECK (cost > 0 AND cost <= 100000),
  stock INT, per_user_limit INT NOT NULL DEFAULT 1, valid_days INT NOT NULL DEFAULT 14,
  active BOOLEAN NOT NULL DEFAULT FALSE, funded_by TEXT NOT NULL DEFAULT 'merchant',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE tp_offers ADD COLUMN IF NOT EXISTS value_krw INT;
CREATE TABLE IF NOT EXISTS tp_redemptions (
  id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES c_users(id) ON DELETE CASCADE,
  offer_id BIGINT NOT NULL REFERENCES tp_offers(id), merchant_id BIGINT NOT NULL REFERENCES tp_merchants(id),
  code TEXT NOT NULL UNIQUE, cost INT NOT NULL, status TEXT NOT NULL DEFAULT 'issued',
  idempotency_key TEXT, expires_at TIMESTAMPTZ NOT NULL, redeemed_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS tp_redemptions_idem_uidx ON tp_redemptions(user_id, idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS tp_redemptions_user_idx ON tp_redemptions(user_id, id DESC);
CREATE TABLE IF NOT EXISTS tp_scans (
  id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES c_users(id) ON DELETE CASCADE,
  merchant_id BIGINT NOT NULL REFERENCES tp_merchants(id), day DATE NOT NULL,
  dev_hash TEXT, ip_hash TEXT, awarded INT NOT NULL DEFAULT 0, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (user_id, merchant_id, day)
);
CREATE UNIQUE INDEX IF NOT EXISTS tp_scans_dev_uidx ON tp_scans(merchant_id, day, dev_hash) WHERE dev_hash IS NOT NULL;
CREATE INDEX IF NOT EXISTS tp_scans_m_idx ON tp_scans(merchant_id, created_at DESC);
CREATE TABLE IF NOT EXISTS tp_reviews (
  id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES c_users(id) ON DELETE CASCADE,
  merchant_id BIGINT NOT NULL REFERENCES tp_merchants(id), body TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending', review_note TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  reviewed_at TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS tp_user_state (
  user_id BIGINT PRIMARY KEY REFERENCES c_users(id) ON DELETE CASCADE,
  frozen BOOLEAN NOT NULL DEFAULT FALSE, reason TEXT NOT NULL DEFAULT '', updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS tp_flags (
  id BIGSERIAL PRIMARY KEY, user_id BIGINT REFERENCES c_users(id) ON DELETE CASCADE, merchant_id BIGINT,
  kind TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'open',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(), closed_note TEXT
);
CREATE INDEX IF NOT EXISTS tp_flags_status_idx ON tp_flags(status, id DESC);
CREATE TABLE IF NOT EXISTS tp_admin_log (
  id BIGSERIAL PRIMARY KEY, action TEXT NOT NULL, user_id BIGINT, target TEXT NOT NULL DEFAULT '',
  amount INT, reason TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- 第 1.5 阶段：到店按金额抵扣（1 积分 = 1 韩元，由运营方月底与商家结算）
ALTER TABLE tp_merchants ADD COLUMN IF NOT EXISTS amount_redeem BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE tp_merchants ADD COLUMN IF NOT EXISTS per_tx_cap INT NOT NULL DEFAULT 50000;
ALTER TABLE tp_merchants ADD COLUMN IF NOT EXISTS daily_cap_krw INT NOT NULL DEFAULT 300000;
CREATE TABLE IF NOT EXISTS tp_merchant_sessions (
  id BIGSERIAL PRIMARY KEY, merchant_id BIGINT NOT NULL REFERENCES tp_merchants(id),
  staff_name TEXT NOT NULL DEFAULT '', ip_hash TEXT, created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS tp_pay_tokens (
  id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES c_users(id) ON DELETE CASCADE,
  code TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active', expires_at TIMESTAMPTZ NOT NULL,
  used_at TIMESTAMPTZ, payment_id BIGINT, created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS tp_pay_tokens_active_code_uidx ON tp_pay_tokens(code) WHERE status = 'active';
CREATE INDEX IF NOT EXISTS tp_pay_tokens_user_idx ON tp_pay_tokens(user_id, id DESC);
CREATE TABLE IF NOT EXISTS tp_settlements (
  id BIGSERIAL PRIMARY KEY, merchant_id BIGINT NOT NULL REFERENCES tp_merchants(id), month DATE NOT NULL,
  total_krw BIGINT NOT NULL, tx_count INT NOT NULL, settled_on DATE NOT NULL, note TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(), UNIQUE (merchant_id, month)
);
CREATE TABLE IF NOT EXISTS tp_payments (
  id BIGSERIAL PRIMARY KEY, user_id BIGINT REFERENCES c_users(id) ON DELETE SET NULL,
  merchant_id BIGINT NOT NULL REFERENCES tp_merchants(id), session_id BIGINT REFERENCES tp_merchant_sessions(id),
  staff_name TEXT NOT NULL DEFAULT '', amount INT NOT NULL CHECK (amount > 0), token_id BIGINT,
  status TEXT NOT NULL DEFAULT 'done', idempotency_key TEXT, ledger_id BIGINT, void_ledger_id BIGINT,
  void_reason TEXT, voided_at TIMESTAMPTZ, month DATE NOT NULL, settlement_id BIGINT REFERENCES tp_settlements(id),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS tp_payments_idem_uidx ON tp_payments(merchant_id, idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS tp_payments_token_uidx ON tp_payments(token_id) WHERE token_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS tp_payments_m_month_idx ON tp_payments(merchant_id, month, id);
CREATE UNIQUE INDEX IF NOT EXISTS c_points_mpay_uidx ON c_points_ledger(item_key) WHERE kind IN ('merchant_pay', 'merchant_pay_void');
-- 满额才能用：每满 step_krw 消费可用 step_points 积分（全局在 tp_kv，商家可单独覆盖；NULL=跟随全局）
ALTER TABLE tp_merchants ADD COLUMN IF NOT EXISTS tier_step_krw INT;
ALTER TABLE tp_merchants ADD COLUMN IF NOT EXISTS tier_step_points INT;
ALTER TABLE tp_payments ADD COLUMN IF NOT EXISTS bill_krw INT;
-- 店长角色 + 推广费（按积分抵扣交易的消费额计，万分比；默认 0 = 未约定）+ 结算快照
ALTER TABLE tp_merchants ADD COLUMN IF NOT EXISTS manager_pin_hash TEXT;
ALTER TABLE tp_merchants ADD COLUMN IF NOT EXISTS promo_fee_bp INT NOT NULL DEFAULT 0;
ALTER TABLE tp_merchant_sessions ADD COLUMN IF NOT EXISTS role TEXT NOT NULL DEFAULT 'staff';
ALTER TABLE tp_settlements ADD COLUMN IF NOT EXISTS promo_fee_krw BIGINT;
ALTER TABLE tp_settlements ADD COLUMN IF NOT EXISTS net_krw BIGINT;
ALTER TABLE tp_settlements ADD COLUMN IF NOT EXISTS promo_fee_bp INT;
-- v4：消费返现（按消费额给积分）+ 返现推广费账单 + 延迟结算账本 + 积分批次过期/持有上限
ALTER TABLE tp_merchants ADD COLUMN IF NOT EXISTS cashback_bp INT NOT NULL DEFAULT 500;
ALTER TABLE tp_merchants ADD COLUMN IF NOT EXISTS cb_fee_bp INT NOT NULL DEFAULT 500;
ALTER TABLE tp_payments ADD COLUMN IF NOT EXISTS cashback_points INT NOT NULL DEFAULT 0;
ALTER TABLE tp_payments ADD COLUMN IF NOT EXISTS cashback_bp INT;
ALTER TABLE tp_payments ADD COLUMN IF NOT EXISTS cashback_ledger_id BIGINT;
ALTER TABLE tp_payments ADD COLUMN IF NOT EXISTS cashback_clawback INT;
ALTER TABLE tp_payments DROP CONSTRAINT IF EXISTS tp_payments_amount_check;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='tp_payments_amount_nonneg') THEN
    ALTER TABLE tp_payments ADD CONSTRAINT tp_payments_amount_nonneg CHECK (amount >= 0);
  END IF;
END $$;
CREATE UNIQUE INDEX IF NOT EXISTS c_points_cb_uidx ON c_points_ledger(item_key) WHERE kind IN ('cashback', 'cashback_void');
CREATE TABLE IF NOT EXISTS tp_fee_bills (
  id BIGSERIAL PRIMARY KEY, merchant_id BIGINT NOT NULL REFERENCES tp_merchants(id), month DATE NOT NULL,
  cb_basis_krw BIGINT NOT NULL, cb_fee_bp INT NOT NULL, cb_fee_krw BIGINT NOT NULL,
  rd_basis_krw BIGINT NOT NULL, rd_fee_bp INT NOT NULL, rd_fee_krw BIGINT NOT NULL, total_krw BIGINT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending', paid_via TEXT, confirmed_by TEXT, confirmed_at TIMESTAMPTZ,
  paid_on DATE, note TEXT NOT NULL DEFAULT '', created_at TIMESTAMPTZ NOT NULL DEFAULT now(), UNIQUE (merchant_id, month)
);
CREATE TABLE IF NOT EXISTS tp_settle_ledger (
  id BIGSERIAL PRIMARY KEY, account TEXT NOT NULL, merchant_id BIGINT, kind TEXT NOT NULL, amount BIGINT NOT NULL,
  ref TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS tp_settle_ledger_acct_idx ON tp_settle_ledger(account, created_at);
CREATE OR REPLACE FUNCTION tp_settle_ledger_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'tp_settle_ledger is append-only'; END $$;
DROP TRIGGER IF EXISTS tp_settle_ledger_guard_trg ON tp_settle_ledger;
CREATE TRIGGER tp_settle_ledger_guard_trg BEFORE UPDATE OR DELETE ON tp_settle_ledger
  FOR EACH ROW EXECUTE FUNCTION tp_settle_ledger_guard();

CREATE OR REPLACE FUNCTION tp_admin_log_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'tp_admin_log is append-only'; END $$;
DROP TRIGGER IF EXISTS tp_admin_log_guard_trg ON tp_admin_log;
CREATE TRIGGER tp_admin_log_guard_trg BEFORE UPDATE OR DELETE ON tp_admin_log
  FOR EACH ROW EXECUTE FUNCTION tp_admin_log_guard();
"""


def seed_rules(conn):
    """建表后执行（随迁移一起提交）：默认规则 + 服务端签名密钥（只存库，不出现在前端或日志）。"""
    q(conn, "INSERT INTO tp_kv(k,v) VALUES ('sign_key', %s) ON CONFLICT (k) DO NOTHING", (secrets.token_hex(32),))
    q(conn, "INSERT INTO tp_kv(k,v) VALUES ('pay_step_krw','100000'),('pay_step_points','10000') ON CONFLICT (k) DO NOTHING")
    for kind, label, pts, dcap, mcap, half in DEFAULT_RULES:
        q(conn, """INSERT INTO tp_rules(kind,label,points,daily_cap,monthly_cap,half_for_new)
                   VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (kind) DO NOTHING""", (kind, label, pts, dcap, mcap, half))


# ---------------- 工具 ----------------
def kst_today():
    return datetime.datetime.now(KST).date()


def _salt():
    return (os.environ.get("LVHAN_PII_KEY", "")[:16] or "lvhan")


def _h(kind, v):
    return hashlib.sha256((_salt() + "|" + kind + "|" + v).encode()).hexdigest()[:24]


DEV_RE = re.compile(r"^[a-f0-9]{16,64}$")


def ip_hash(req):
    return _h("ip", ip_of(req))


def dev_hash(req):
    d = (req.headers.get("x-lh-dev") or "").strip().lower()
    return _h("dev", d) if DEV_RE.match(d) else None


_key_cache = None


def _sign_key(conn):
    global _key_cache
    env = os.environ.get("TP_SIGNING_KEY") or ""
    if len(env) >= 32:
        return env.encode()
    if _key_cache:
        return _key_cache
    row = q(conn, "SELECT v FROM tp_kv WHERE k='sign_key'", one=True)
    if not row:
        raise HTTPException(503, "积分服务初始化中，请稍后再试")
    _key_cache = row["v"].encode()
    return _key_cache


def _mac(conn, msg):
    return hmac.new(_sign_key(conn), msg.encode(), hashlib.sha256).hexdigest()


def qr_token(conn, m, window=None):
    w = int(time.time() // QR_STEP) if window is None else window
    dig = int(_mac(conn, "qr|%d|%d|%d" % (m["id"], m["qr_version"], w))[:12], 16)
    return "%06d" % (dig % 1000000)


def qr_valid(conn, m, token):
    token = str(token or "").strip()
    if not re.fullmatch(r"\d{6}", token):
        return False
    w = int(time.time() // QR_STEP)
    return any(hmac.compare_digest(qr_token(conn, m, x), token) for x in (w, w - 1))


def _rule(conn, kind):
    return q(conn, "SELECT * FROM tp_rules WHERE kind=%s", (kind,), one=True)


def balance(conn, uid):
    r = q(conn, "SELECT COALESCE(SUM(points),0) AS n FROM c_points_ledger WHERE user_id=%s", (uid,), one=True)
    return int(r["n"])


def earned_today(conn, uid, day=None):
    r = q(conn, """SELECT COALESCE(SUM(points),0) AS n FROM c_points_ledger
                   WHERE user_id=%s AND day=%s AND points>0 AND kind <> ALL(%s)""",
          (uid, day or kst_today(), list(NO_CAP_KINDS)), one=True)
    return int(r["n"])


def is_frozen(conn, uid):
    r = q(conn, "SELECT frozen, reason FROM tp_user_state WHERE user_id=%s", (uid,), one=True)
    return bool(r and r["frozen"]), (r["reason"] if r else "")


def need_not_frozen(conn, uid):
    fz, _ = is_frozen(conn, uid)
    if fz:
        raise HTTPException(403, "积分账户正在人工复核，暂时不能领取或兑换，请到「我的 → 意见反馈」联系我们")


def flag(conn, uid, kind, detail, merchant_id=None):
    q(conn, "INSERT INTO tp_flags(user_id,merchant_id,kind,detail) VALUES (%s,%s,%s,%s)",
      (uid, merchant_id, kind, detail[:300]))
    if uid:
        n = q(conn, """SELECT count(*) AS n FROM tp_flags WHERE user_id=%s AND status='open' AND kind <> 'ip_cluster'
                       AND created_at > now() - interval '24 hours'""", (uid,), one=True)["n"]
        if n >= AUTO_FREEZE_FLAGS and not is_frozen(conn, uid)[0]:
            _set_frozen(conn, uid, True, "风控自动冻结：24 小时内多次异常")
            q(conn, "INSERT INTO tp_admin_log(action,user_id,reason) VALUES ('auto_freeze',%s,%s)",
              (uid, "24 小时内 %d 条风控标记" % n))


def _set_frozen(conn, uid, frozen, reason):
    q(conn, """INSERT INTO tp_user_state(user_id,frozen,reason,updated_at) VALUES (%s,%s,%s,now())
               ON CONFLICT (user_id) DO UPDATE SET frozen=EXCLUDED.frozen, reason=EXCLUDED.reason, updated_at=now()""",
      (uid, frozen, reason[:200]))


def risk_check(conn, uid, req, kind):
    """返回 None 表示可以发放；否则返回拒绝原因（中文）。同时写风控标记。"""
    if req is None:
        return None
    day = kst_today()
    dh, ih = dev_hash(req), ip_hash(req)
    if dh:
        other = q(conn, """SELECT count(DISTINCT user_id) AS n FROM c_points_ledger
                           WHERE day=%s AND dev_hash=%s AND user_id<>%s AND kind IN ('checkin','scan')""",
                  (day, dh, uid), one=True)["n"]
        if other and kind in ("checkin", "scan"):
            flag(conn, uid, "same_device", "同一设备今天已有其他账号领取（%s）" % kind)
            return "一台设备只算一个账号，这台设备今天已经有账号领过了"
    n_ip = q(conn, """SELECT count(DISTINCT user_id) AS n FROM c_points_ledger
                      WHERE day=%s AND ip_hash=%s AND user_id<>%s AND points>0""", (day, ih, uid), one=True)["n"]
    if kind == "scan" and n_ip + 1 >= IP_USERS_BLOCK:
        flag(conn, uid, "ip_cluster_block", "同一网络今天 %d 个账号领取到店奖励" % (n_ip + 1))
        return "当前网络领取的账号过多，到店奖励暂停，已转人工复核"
    if n_ip + 1 >= IP_USERS_FLAG and not q(conn, """SELECT 1 AS x FROM tp_flags WHERE user_id=%s AND kind='ip_cluster'
                                                    AND created_at > now() - interval '24 hours'""", (uid,), one=True):
        # 仅提示，不拦截（旅行团、酒店共用网络很常见），不计入自动冻结
        q(conn, "INSERT INTO tp_flags(user_id,kind,detail) VALUES (%s,'ip_cluster',%s)",
          (uid, "同一网络今天 %d 个账号领取（仅提示）" % (n_ip + 1)))
    return None


def post_entry(conn, uid, kind, points, *, counter, item_key=None, idem=None, note=None, req=None, actor=None):
    """写一笔分录（不做规则判断）。返回 ledger id；冲突（重复）返回 None。"""
    row = q(conn, """INSERT INTO c_points_ledger(user_id,kind,points,day,item_key,idempotency_key,note,
                                                 counter_account,ip_hash,dev_hash,actor)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
            (uid, kind, int(points), kst_today(), item_key, idem, note, counter,
             ip_hash(req) if req is not None else None, dev_hash(req) if req is not None else None, actor), one=True)
    return row["id"] if row else None


def cap_points(conn, uid, pts):
    """按每日总上限裁剪，返回实际可发数。"""
    left = DAILY_TOTAL_CAP - earned_today(conn, uid)
    return max(0, min(pts, left))


def award(conn, uid, kind, *, item_key=None, idem=None, note=None, req=None, skip_risk=False):
    """新赚取途径（scan / review / invite）的统一发放：冻结、规则、上限、风控、减半、分录。"""
    if not unified_points_enabled():
        return {"awarded": 0, "reason": UNIFIED_POINTS_OFF_MSG}
    q(conn, "SELECT id FROM c_users WHERE id=%s FOR UPDATE", (uid,))
    if is_frozen(conn, uid)[0]:
        return {"awarded": 0, "reason": "积分账户正在人工复核，暂不发放"}
    rule = _rule(conn, kind)
    if not rule or not rule["enabled"]:
        return {"awarded": 0, "reason": "这项奖励暂未开放"}
    day = kst_today()
    if rule["daily_cap"]:
        n = q(conn, "SELECT count(*) AS n FROM c_points_ledger WHERE user_id=%s AND kind=%s AND day=%s",
              (uid, kind, day), one=True)["n"]
        if n >= rule["daily_cap"]:
            return {"awarded": 0, "reason": "今天这项奖励次数已用完（每天 %d 次）" % rule["daily_cap"]}
    if rule["monthly_cap"]:
        n = q(conn, """SELECT count(*) AS n FROM c_points_ledger WHERE user_id=%s AND kind=%s
                       AND day >= date_trunc('month', %s::date)""", (uid, kind, day), one=True)["n"]
        if n >= rule["monthly_cap"]:
            return {"awarded": 0, "reason": "本月这项奖励次数已用完（每月 %d 次）" % rule["monthly_cap"]}
    if not skip_risk:
        why = risk_check(conn, uid, req, kind)
        if why:
            return {"awarded": 0, "reason": why}
    pts = int(rule["points"])
    if rule["half_for_new"]:
        created = q(conn, "SELECT created_at FROM c_users WHERE id=%s", (uid,), one=True)["created_at"]
        if created > datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=NEW_USER_DAYS):
            pts = pts // 2
    pts = cap_points(conn, uid, pts)
    if pts <= 0:
        return {"awarded": 0, "reason": "今天获得的积分已达上限（%d），明天再来" % DAILY_TOTAL_CAP}
    lid = post_entry(conn, uid, kind, pts, counter="sys:issue:" + kind, item_key=item_key, idem=idem,
                     note=note or rule["label"], req=req)
    if not lid:
        return {"awarded": 0, "reason": "已经领取过了"}
    return {"awarded": pts, "reason": None, "ledger_id": lid}


def _code():
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))


def expire_redemptions(conn, uid=None):
    """过期未核销的兑换券：状态改 expired，积分原路退回（幂等），库存恢复。"""
    sql = """SELECT id,user_id,cost,offer_id FROM tp_redemptions WHERE status='issued' AND expires_at < now()"""
    args = ()
    if uid:
        sql += " AND user_id=%s"
        args = (uid,)
    for r in q(conn, sql + " FOR UPDATE SKIP LOCKED", args):
        q(conn, "UPDATE tp_redemptions SET status='expired' WHERE id=%s AND status='issued'", (r["id"],))
        post_entry(conn, r["user_id"], "redeem_refund", r["cost"], counter="sys:redeem:offer:%d" % r["offer_id"],
                   item_key="refund:%d" % r["id"], note="兑换券过期未使用，积分退回")
        q(conn, "UPDATE tp_offers SET stock=stock+1 WHERE id=%s AND stock IS NOT NULL", (r["offer_id"],))


# ---------------- 输出 ----------------
LABELS = {
    "checkin": "每日签到", "scan": "到店扫码打卡", "review": "点评通过审核", "invite": "邀请好友",
    "redeem": "兑换商家优惠", "redeem_refund": "兑换券退回", "admin_adjust": "人工调整",
    "merchant_pay": "到店抵扣", "merchant_pay_void": "抵扣撤销退回",
    "cashback": "消费返现", "cashback_void": "返现撤销", "expire": "积分过期", "cap_trim": "超过持有上限",
    "platform_clear": "平台统一积分清零",
}


def _offer_out(r, mine_used=0):
    left = None if r["stock"] is None else max(0, int(r["stock"]))
    return {"id": r["id"], "title": r["title"], "terms": r["terms"], "cost": r["cost"],
            "merchant": r["merchant_name"], "merchant_slug": r["slug"], "area": r["area"], "link": r["link"],
            "stock_left": left, "per_user_limit": r["per_user_limit"], "valid_days": r["valid_days"],
            "used": mine_used, "can_redeem": (left is None or left > 0) and mine_used < r["per_user_limit"]}


def _red_out(r):
    status = r["status"]
    return {"id": r["id"], "code": r["code"], "title": r["title"], "merchant": r["merchant_name"],
            "cost": r["cost"], "status": status,
            "status_label": {"issued": "待使用", "redeemed": "已核销", "expired": "已过期（积分已退回）",
                             "void": "已取消（积分已退回）"}.get(status, status),
            "expires_at": _ts(r["expires_at"]), "redeemed_at": _ts(r["redeemed_at"]), "created_at": _ts(r["created_at"])}


def offers_list(conn, uid=None):
    rows = q(conn, """SELECT o.*, m.name AS merchant_name, m.slug, m.area, m.link FROM tp_offers o
                      JOIN tp_merchants m ON m.id=o.merchant_id WHERE o.active AND m.active ORDER BY o.cost, o.id""")
    used = {}
    if uid:
        for r in q(conn, """SELECT offer_id, count(*) AS n FROM tp_redemptions
                            WHERE user_id=%s AND status IN ('issued','redeemed') GROUP BY offer_id""", (uid,)):
            used[r["offer_id"]] = int(r["n"])
    return [_offer_out(r, used.get(r["id"], 0)) for r in rows]


def my_redemptions(conn, uid):
    rows = q(conn, """SELECT r.*, o.title, m.name AS merchant_name FROM tp_redemptions r
                      JOIN tp_offers o ON o.id=r.offer_id JOIN tp_merchants m ON m.id=r.merchant_id
                      WHERE r.user_id=%s ORDER BY r.id DESC LIMIT 30""", (uid,))
    return [_red_out(r) for r in rows]


def rules_out(conn):
    from points import POINT_RULES
    out = [{"kind": "checkin", "label": "每日签到", "points": POINT_RULES["checkin"]["points"], "cap": "每天 1 次"}]
    for r in q(conn, "SELECT * FROM tp_rules WHERE enabled ORDER BY points"):
        cap = ("每天 %d 次" % r["daily_cap"]) if r["daily_cap"] else (("每月 %d 次" % r["monthly_cap"]) if r["monthly_cap"] else "")
        out.append({"kind": r["kind"], "label": r["label"], "points": r["points"], "cap": cap,
                    "half_for_new": r["half_for_new"]})
    return out


def payload(conn, uid):
    expire_redemptions(conn, uid)
    import tp_lots
    q(conn, "SELECT id FROM c_users WHERE id=%s FOR UPDATE", (uid,))
    tp_lots.enforce(conn, uid)
    fz, why = is_frozen(conn, uid)
    hist = q(conn, """SELECT id,kind,points,note,created_at FROM c_points_ledger WHERE user_id=%s
                      ORDER BY id DESC LIMIT 50""", (uid,))
    from points import POINT_RULES
    day = kst_today()
    ck = q(conn, "SELECT 1 AS x FROM c_points_ledger WHERE user_id=%s AND kind='checkin' AND day=%s", (uid, day), one=True)
    out = {
        "name": POINTS_NAME, "disclaimer": DISCLAIMER,
        "balance": balance(conn, uid), "earned_today": earned_today(conn, uid), "daily_cap": DAILY_TOTAL_CAP,
        "frozen": fz, "frozen_reason": why if fz else "",
        "checked_in_today": bool(ck),
        "rules": rules_out(conn),
        "offers": offers_list(conn, uid),
        "redemptions": my_redemptions(conn, uid),
        "payments": __import__("travel_points_krw").my_payments(conn, uid),
        "pay_merchants": [r["name"] for r in q(conn, "SELECT name FROM tp_merchants WHERE active AND amount_redeem ORDER BY id")],
        "pay_rule": __import__("travel_points_krw").global_rule(conn),
        "expiry": tp_lots.expiry_info(conn, uid),
        "history": [{"id": r["id"], "kind": r["kind"],
                     "label": LABELS.get(r["kind"]) or POINT_RULES.get(r["kind"], {}).get("label", r["kind"]),
                     "points": r["points"], "note": r["note"], "time": _ts(r["created_at"])} for r in hist],
        "unified_points": unified_points_enabled(),
    }
    if not unified_points_enabled():
        from shop_points import payload_for
        shop = payload_for(conn, uid)
        out["shop_points"] = shop["shop_points"]
        out["shop_points_total"] = shop["shop_points_total"]
        out["shop_history"] = shop["shop_history"]
        out["balance"] = shop["shop_points_total"]
        out["disclaimer"] = UNIFIED_POINTS_OFF_MSG
    return out


# ---------------- 用户接口 ----------------
@router.get("/api/tp/me")
def api_tp_me(req: Request):
    with db() as conn:
        u = need_user(conn, req)
        return payload(conn, u["id"])


@router.get("/api/tp/offers")
def api_tp_offers(req: Request):
    with db() as conn:
        u = current_user(conn, req)
        return {"offers": offers_list(conn, u["id"] if u else None), "rules": rules_out(conn),
                "daily_cap": DAILY_TOTAL_CAP, "disclaimer": DISCLAIMER,
                "unified_points": unified_points_enabled(), "name": POINTS_NAME}


@router.post("/api/tp/scan")
async def api_tp_scan(req: Request):
    """到店扫码：商家员工页的动态码（二维码链接或 6 位数字）。同一商家每人每天 1 次，同设备同店每天 1 次。"""
    csrf(req)
    d = await _json(req)
    slug = str(d.get("m") or "").strip().lower()[:40]
    token = str(d.get("t") or "").strip()[:12]
    if not re.fullmatch(r"[a-z0-9-]{2,40}", slug):
        raise HTTPException(400, "店铺码不正确")
    with db() as conn:
        u = need_user(conn, req)
        limit("tpscan:" + str(u["id"]), 6, 60, "操作太频繁，请稍后再试")
        limit("tpscanip:" + ip_of(req), 30, 60, "操作太频繁，请稍后再试")
        dh = dev_hash(req)
        if dh:
            limit("tpscand:" + dh, 10, 600, "操作太频繁，请稍后再试")
        else:
            raise HTTPException(400, "请用手机浏览器打开扫码页面（需要设备标识）")
        need_not_frozen(conn, u["id"])
        m = q(conn, "SELECT * FROM tp_merchants WHERE slug=%s AND active", (slug,), one=True)
        if not m:
            raise HTTPException(404, "这家店还没有加入旅韩积分")
        if not qr_valid(conn, m, token):
            limit("tpscanbad:" + str(u["id"]), 5, 600, "错误次数太多，请 10 分钟后再试")
            raise HTTPException(400, "店铺码已过期或不正确，请扫描店员手机上最新的二维码")
        day = kst_today()
        if q(conn, "SELECT 1 AS x FROM tp_scans WHERE user_id=%s AND merchant_id=%s AND day=%s", (u["id"], m["id"], day), one=True):
            return {"ok": True, "awarded": 0, "reason": "今天已经在这家店打过卡了", **payload(conn, u["id"])}
        n_today = q(conn, "SELECT count(*) AS n FROM tp_scans WHERE merchant_id=%s AND day=%s", (m["id"], day), one=True)["n"]
        if n_today >= m["daily_scan_cap"]:
            flag(conn, None, "merchant_cap", "商家 %s 今日扫码达上限" % m["slug"], m["id"])
            return {"ok": True, "awarded": 0, "reason": "这家店今天的打卡名额已满", **payload(conn, u["id"])}
        burst = q(conn, """SELECT count(*) AS n FROM tp_scans WHERE merchant_id=%s
                           AND created_at > now() - interval '10 minutes'""", (m["id"],), one=True)["n"]
        if burst + 1 >= MERCHANT_BURST:
            flag(conn, u["id"], "merchant_burst", "商家 %s 10 分钟内 %d 次扫码" % (m["slug"], burst + 1), m["id"])
        row = q(conn, """INSERT INTO tp_scans(user_id,merchant_id,day,dev_hash,ip_hash) VALUES (%s,%s,%s,%s,%s)
                         ON CONFLICT DO NOTHING RETURNING id""", (u["id"], m["id"], day, dh, ip_hash(req)), one=True)
        if not row:
            flag(conn, u["id"], "same_device", "同一设备今天已在 %s 用其他账号打卡" % m["slug"], m["id"])
            return {"ok": True, "awarded": 0, "reason": "一台设备只算一个账号，这台设备今天已在这家店打过卡",
                    **payload(conn, u["id"])}
        res = award(conn, u["id"], "scan", item_key="scan:%d:%s" % (m["id"], day), note="到店打卡 · " + m["name"], req=req)
        if res["awarded"]:
            q(conn, "UPDATE tp_scans SET awarded=%s WHERE id=%s", (res["awarded"], row["id"]))
        _maybe_invite_bonus(conn, u["id"])
        reason = res["reason"] or ("打卡成功，获得 %d %s" % (res["awarded"], POINTS_NAME))
        return {"ok": True, "awarded": res["awarded"], "reason": reason, "merchant": m["name"], **payload(conn, u["id"])}


def _maybe_invite_bonus(conn, invitee_id):
    """好友首次到店扫码 → 邀请人得积分（邀请记录须已按现有规则判定有效：同设备互邀、同设备复用都不算）。"""
    inv = q(conn, "SELECT * FROM c_ref_invites WHERE invitee_id=%s AND status='valid'", (invitee_id,), one=True)
    if not inv:
        return
    n = q(conn, "SELECT count(*) AS n FROM tp_scans WHERE user_id=%s", (invitee_id,), one=True)["n"]
    if n != 1:
        return
    award(conn, inv["inviter_id"], "invite", item_key="invite:%d" % invitee_id, note="邀请好友首次到店", skip_risk=True)


@router.post("/api/tp/redeem")
async def api_tp_redeem(req: Request):
    csrf(req)
    if not unified_points_enabled():
        raise HTTPException(400, UNIFIED_POINTS_OFF_MSG)
    d = await _json(req)
    try:
        oid = int(d.get("offer_id"))
    except Exception:
        raise HTTPException(400, "请选择要兑换的优惠")
    idem = str(d.get("idempotency_key") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._:-]{8,80}", idem):
        raise HTTPException(400, "请求无效，请刷新后重试")
    with db() as conn:
        u = need_user(conn, req)
        limit("tpred:" + str(u["id"]), 5, 60, "操作太频繁，请稍后再试")
        limit("tpredip:" + ip_of(req), 20, 60, "操作太频繁，请稍后再试")
        limit("tpredd:" + str(u["id"]), 20, 86400, "今天兑换次数太多，请明天再试")
        q(conn, "SELECT id FROM c_users WHERE id=%s FOR UPDATE", (u["id"],))
        need_not_frozen(conn, u["id"])
        __import__("tp_lots").enforce(conn, u["id"])
        prev = q(conn, "SELECT id FROM tp_redemptions WHERE user_id=%s AND idempotency_key=%s", (u["id"], idem), one=True)
        if prev:
            return {"ok": True, "already": True, "redemption_id": prev["id"], **payload(conn, u["id"])}
        o = q(conn, """SELECT o.*, m.active AS m_active, m.name AS merchant_name FROM tp_offers o
                       JOIN tp_merchants m ON m.id=o.merchant_id WHERE o.id=%s FOR UPDATE OF o""", (oid,), one=True)
        if not o or not o["active"] or not o["m_active"]:
            raise HTTPException(404, "这个优惠已下架")
        if o["stock"] is not None and o["stock"] <= 0:
            raise HTTPException(400, "已经兑完了")
        used = q(conn, """SELECT count(*) AS n FROM tp_redemptions WHERE user_id=%s AND offer_id=%s
                          AND status IN ('issued','redeemed')""", (u["id"], oid), one=True)["n"]
        if used >= o["per_user_limit"]:
            raise HTTPException(400, "这个优惠每人限兑 %d 次" % o["per_user_limit"])
        bal = balance(conn, u["id"])
        if bal < o["cost"]:
            raise HTTPException(400, "积分不够：需要 %d，当前 %d" % (o["cost"], bal))
        exp = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=o["valid_days"])
        for _ in range(5):
            code = _code()
            row = q(conn, """INSERT INTO tp_redemptions(user_id,offer_id,merchant_id,code,cost,idempotency_key,expires_at)
                             VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
                    (u["id"], oid, o["merchant_id"], code, o["cost"], idem, exp), one=True)
            if row:
                break
        else:
            raise HTTPException(500, "生成兑换码失败，请重试")
        post_entry(conn, u["id"], "redeem", -o["cost"], counter="sys:redeem:offer:%d" % oid,
                   item_key="redeem:%d" % row["id"], note="兑换 · " + o["merchant_name"] + " · " + o["title"], req=req)
        if o["stock"] is not None:
            q(conn, "UPDATE tp_offers SET stock=stock-1 WHERE id=%s", (oid,))
        if balance(conn, u["id"]) < 0:          # 双保险：不允许出现负余额
            raise HTTPException(409, "积分余额异常，请刷新后重试")
        return {"ok": True, "redemption_id": row["id"], "code": code, **payload(conn, u["id"])}


@router.post("/api/tp/redemptions/{rid}/cancel")
def api_tp_cancel(req: Request, rid: int):
    csrf(req)
    with db() as conn:
        u = need_user(conn, req)
        limit("tpcan:" + str(u["id"]), 10, 600)
        r = q(conn, "SELECT * FROM tp_redemptions WHERE id=%s AND user_id=%s FOR UPDATE", (rid, u["id"]), one=True)
        if not r:
            raise HTTPException(404, "找不到这张券")
        if r["status"] != "issued":
            raise HTTPException(400, "这张券已经不能取消")
        q(conn, "UPDATE tp_redemptions SET status='void' WHERE id=%s", (rid,))
        post_entry(conn, u["id"], "redeem_refund", r["cost"], counter="sys:redeem:offer:%d" % r["offer_id"],
                   item_key="refund:%d" % rid, note="取消兑换，积分退回")
        q(conn, "UPDATE tp_offers SET stock=stock+1 WHERE id=%s AND stock IS NOT NULL", (r["offer_id"],))
        return {"ok": True, **payload(conn, u["id"])}


def _qr_svg(text):
    """服务端生成二维码 SVG（zxing-cpp 已在依赖中），补 viewBox 便于缩放。"""
    import zxingcpp
    b = zxingcpp.create_barcode(text, zxingcpp.BarcodeFormat.QRCode)
    svg = zxingcpp.write_barcode_to_svg(b)
    m = re.search(r'<svg width="(\d+)" height="(\d+)"', svg)
    if m:
        svg = svg.replace(m.group(0), '<svg viewBox="0 0 %s %s" width="%s" height="%s" shape-rendering="crispEdges"'
                          % (m.group(1), m.group(2), m.group(1), m.group(2)), 1)
    return svg


def _origin(req):
    host = req.headers.get("host") or "lvhanzhushou.com"
    if not re.fullmatch(r"[A-Za-z0-9.:-]{1,100}", host):
        host = "lvhanzhushou.com"
    proto = "http" if host.startswith(("127.0.0.1", "localhost")) else "https"
    return proto + "://" + host


@router.get("/api/tp/redemptions/{rid}/qr.svg")
def api_tp_red_qr(req: Request, rid: int):
    with db() as conn:
        u = need_user(conn, req)
        r = q(conn, "SELECT code,status FROM tp_redemptions WHERE id=%s AND user_id=%s", (rid, u["id"]), one=True)
        if not r or r["status"] != "issued":
            raise HTTPException(404, "找不到可用的券")
    svg = _qr_svg(_origin(req) + "/tp/merchant?code=" + r["code"])
    return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "no-store"})


@router.post("/api/tp/reviews")
async def api_tp_review(req: Request):
    csrf(req)
    d = await _json(req)
    slug = str(d.get("m") or "").strip().lower()[:40]
    body = clean_text(d.get("body"), 300, "点评", 10)
    from points import _reject_contacts
    _reject_contacts(body)
    with db() as conn:
        u = need_user(conn, req)
        limit("tprev:" + str(u["id"]), 5, 3600)
        need_not_frozen(conn, u["id"])
        m = q(conn, "SELECT id,name FROM tp_merchants WHERE slug=%s AND active", (slug,), one=True)
        if not m:
            raise HTTPException(404, "找不到这家店")
        been = q(conn, """SELECT 1 AS x FROM tp_scans WHERE user_id=%s AND merchant_id=%s
                          UNION SELECT 1 FROM tp_redemptions WHERE user_id=%s AND merchant_id=%s AND status='redeemed'""",
                 (u["id"], m["id"], u["id"], m["id"]), one=True)
        if not been:
            raise HTTPException(403, "到店打卡或核销过优惠后才能写点评")
        if q(conn, """SELECT 1 AS x FROM tp_reviews WHERE user_id=%s AND merchant_id=%s
                      AND created_at > now() - interval '30 days'""", (u["id"], m["id"]), one=True):
            raise HTTPException(400, "同一家店 30 天内只能写一条点评")
        row = q(conn, "INSERT INTO tp_reviews(user_id,merchant_id,body) VALUES (%s,%s,%s) RETURNING id",
                (u["id"], m["id"], body), one=True)
    return {"ok": True, "id": row["id"], "message": "已提交，审核通过后发放积分"}


# ---------------- 商家员工页（PIN 登录，核销兑换码 + 显示动态打卡码） ----------------
MCOOKIE = "lh_tpm"
MSESSION_HOURS = 12


def _m_cookie_value(conn, mid, ver, sid):
    exp = int(time.time()) + MSESSION_HOURS * 3600
    body = "%d.%d.%d.%d" % (sid, mid, ver, exp)
    return body + "." + _mac(conn, "msess|" + body)[:32]


def need_merchant(conn, req):
    raw = req.cookies.get(MCOOKIE) or ""
    p = raw.split(".")
    if len(p) != 5 or not all(x.isdigit() for x in p[:4]):
        raise HTTPException(401, "请先用店铺 PIN 登录")
    body = ".".join(p[:4])
    if not hmac.compare_digest(_mac(conn, "msess|" + body)[:32], p[4]) or int(p[3]) < time.time():
        raise HTTPException(401, "登录已过期，请重新输入 PIN")
    m = q(conn, "SELECT * FROM tp_merchants WHERE id=%s AND active", (int(p[1]),), one=True)
    if not m or m["qr_version"] != int(p[2]):
        raise HTTPException(401, "请重新登录")
    sess = q(conn, "SELECT id, staff_name, role FROM tp_merchant_sessions WHERE id=%s AND merchant_id=%s", (int(p[0]), m["id"]), one=True)
    if not sess:
        raise HTTPException(401, "请重新登录")
    m["_sid"], m["_staff"] = sess["id"], sess["staff_name"]
    m["_role"] = "manager" if sess["role"] == "manager" and m.get("manager_pin_hash") else "staff"
    return m


@router.post("/api/tp/merchant/login")
async def api_tp_m_login(req: Request, resp: Response):
    csrf(req)
    d = await _json(req)
    slug = str(d.get("m") or "").strip().lower()[:40]
    pin = str(d.get("pin") or "")[:32]
    staff = re.sub(r"[\x00-\x1f<>]", "", str(d.get("staff") or "")).strip()[:20]
    limit("tpmlog:" + ip_of(req), 10, 600, "尝试太多，请 10 分钟后再试")
    with db() as conn:
        m = q(conn, "SELECT * FROM tp_merchants WHERE slug=%s AND active FOR UPDATE", (slug,), one=True)
        if not m or not m["pin_hash"]:
            check_pw(pin, hash_pw("x" * 8))
            raise HTTPException(400, "店铺码或 PIN 不对")
        if m["locked_until"] and m["locked_until"] > datetime.datetime.now(datetime.timezone.utc):
            raise HTTPException(429, "PIN 错误次数太多，请 15 分钟后再试")
        role = "staff" if check_pw(pin, m["pin_hash"]) else (
            "manager" if m.get("manager_pin_hash") and check_pw(pin, m["manager_pin_hash"]) else None)
        if not role:
            fails = m["pin_fail"] + 1
            q(conn, """UPDATE tp_merchants SET pin_fail=%s,
                       locked_until=CASE WHEN %s THEN now() + interval '15 minutes' ELSE locked_until END
                       WHERE id=%s""", (0 if fails >= PIN_FAIL_LOCK else fails, fails >= PIN_FAIL_LOCK, m["id"]))
            if fails >= PIN_FAIL_LOCK:
                flag(conn, None, "merchant_pin_lock", "商家 %s PIN 连错锁定" % m["slug"], m["id"])
            val = None          # 先提交失败计数，再返回错误（在事务里抛异常会回滚计数）
        else:
            q(conn, "UPDATE tp_merchants SET pin_fail=0, locked_until=NULL WHERE id=%s", (m["id"],))
            sid = q(conn, "INSERT INTO tp_merchant_sessions(merchant_id,staff_name,ip_hash,role) VALUES (%s,%s,%s,%s) RETURNING id",
                    (m["id"], staff, ip_hash(req), role), one=True)["id"]
            val = _m_cookie_value(conn, m["id"], m["qr_version"], sid)
    if val is None:
        raise HTTPException(400, "店铺码或 PIN 不对")
    from community import _secure
    resp.set_cookie(MCOOKIE, val, max_age=MSESSION_HOURS * 3600, httponly=True, secure=_secure(req),
                    samesite="strict", path="/")
    return {"ok": True, "merchant": m["name"], "role": role}


@router.post("/api/tp/merchant/logout")
def api_tp_m_logout(req: Request, resp: Response):
    csrf(req)
    resp.delete_cookie(MCOOKIE, path="/")
    return {"ok": True}


@router.get("/api/tp/merchant/me")
def api_tp_m_me(req: Request):
    with db() as conn:
        m = need_merchant(conn, req)
        day = kst_today()
        n = q(conn, "SELECT count(*) AS n FROM tp_scans WHERE merchant_id=%s AND day=%s", (m["id"], day), one=True)["n"]
        r = q(conn, """SELECT count(*) AS n FROM tp_redemptions WHERE merchant_id=%s AND status='redeemed'
                       AND (redeemed_at AT TIME ZONE 'Asia/Seoul')::date=%s""", (m["id"], day), one=True)["n"]
        return {"merchant": m["name"], "slug": m["slug"], "scans_today": n, "redeemed_today": r,
                "staff": m["_staff"], "amount_redeem": m["amount_redeem"], "per_tx_cap": m["per_tx_cap"],
                "pay_rule": __import__("travel_points_krw").merchant_rule(conn, m), "role": m["_role"]}


@router.get("/api/tp/merchant/qr")
def api_tp_m_qr(req: Request):
    """员工手机上显示的动态打卡码：30 秒一换。"""
    with db() as conn:
        m = need_merchant(conn, req)
        limit("tpmqr:" + str(m["id"]), 120, 600)
        tok = qr_token(conn, m)
    url = _origin(req) + "/tp/scan?m=%s&t=%s" % (m["slug"], tok)
    left = QR_STEP - int(time.time()) % QR_STEP
    import base64
    data = "data:image/svg+xml;base64," + base64.b64encode(_qr_svg(url).encode()).decode()
    return {"token": tok, "url": url, "expires_in": left, "qr": data}


@router.post("/api/tp/merchant/redeem")
async def api_tp_m_redeem(req: Request):
    """核销：只能核销本店的券；错误次数受限。"""
    csrf(req)
    d = await _json(req)
    code = re.sub(r"[\s-]", "", str(d.get("code") or "")).upper()[:16]
    with db() as conn:
        m = need_merchant(conn, req)
        limit("tpmred:" + str(m["id"]), 60, 600, "操作太频繁，请稍后再试")
        limit("tpmredip:" + ip_of(req), 60, 600, "操作太频繁，请稍后再试")
        if not re.fullmatch("[%s]{8}" % CODE_ALPHABET, code):
            raise HTTPException(400, "兑换码格式不对（8 位字母数字）")
        r = q(conn, """SELECT r.*, o.title FROM tp_redemptions r JOIN tp_offers o ON o.id=r.offer_id
                       WHERE r.code=%s AND r.merchant_id=%s FOR UPDATE OF r""", (code, m["id"]), one=True)
        if not r:
            limit("tpmbad:" + str(m["id"]), 10, 600, "错误次数太多，请 10 分钟后再试")
            raise HTTPException(404, "没有找到本店的这张券")
        if r["status"] == "issued" and r["expires_at"] < datetime.datetime.now(datetime.timezone.utc):
            expire_redemptions(conn, r["user_id"])
            raise HTTPException(400, "这张券已过期")
        if r["status"] != "issued":
            raise HTTPException(400, {"redeemed": "这张券已经核销过了", "expired": "这张券已过期",
                                      "void": "这张券已取消"}.get(r["status"], "这张券不可用"))
        q(conn, "UPDATE tp_redemptions SET status='redeemed', redeemed_at=now() WHERE id=%s", (r["id"],))
    return {"ok": True, "title": r["title"], "message": "核销成功：" + r["title"]}


# ---------------- 管理员 ----------------
def _reason(d, minlen=4):
    s = str(d.get("reason") or "").strip()
    if len(s) < minlen:
        raise HTTPException(400, "请填写理由（至少 %d 个字）" % minlen)
    return s[:200]


def reconcile(conn):
    rows = q(conn, "SELECT counter_account, -SUM(points) AS bal FROM c_points_ledger GROUP BY counter_account ORDER BY 1")
    users = q(conn, "SELECT COALESCE(SUM(points),0) AS s FROM c_points_ledger", one=True)["s"]
    neg = q(conn, """SELECT count(*) AS n FROM (SELECT user_id FROM c_points_ledger GROUP BY user_id
                     HAVING SUM(points) < 0) t""", one=True)["n"]
    sys_total = sum(int(r["bal"]) for r in rows)
    return {"user_total": int(users), "system_total": sys_total, "balanced": int(users) + sys_total == 0,
            "negative_users": int(neg), "accounts": [{"account": r["counter_account"], "balance": int(r["bal"])} for r in rows]}


@router.get("/api/admin/tp/overview")
def api_admin_tp_overview(req: Request):
    with db() as conn:
        need_admin(conn, req)
        return {
            "reconcile": reconcile(conn),
            "rules": q(conn, "SELECT kind,label,points,daily_cap,monthly_cap,half_for_new,enabled FROM tp_rules ORDER BY kind"),
            "daily_total_cap": DAILY_TOTAL_CAP,
            "merchants": [{k: v for k, v in r.items() if k not in ("pin_hash", "manager_pin_hash")} | {"has_pin": bool(r["pin_hash"]), "has_manager_pin": bool(r.get("manager_pin_hash"))}
                          for r in q(conn, "SELECT * FROM tp_merchants ORDER BY id")],
            "offers": q(conn, "SELECT id,merchant_id,title,cost,value_krw,stock,per_user_limit,valid_days,active FROM tp_offers ORDER BY id"),
            "flags": [dict(r, created_at=_ts(r["created_at"])) for r in
                      q(conn, "SELECT id,user_id,merchant_id,kind,detail,status,created_at FROM tp_flags WHERE status='open' ORDER BY id DESC LIMIT 100")],
            "frozen": [dict(r, updated_at=_ts(r["updated_at"])) for r in
                       q(conn, "SELECT user_id,reason,updated_at FROM tp_user_state WHERE frozen ORDER BY updated_at DESC")],
            "log": [dict(r, created_at=_ts(r["created_at"])) for r in
                    q(conn, "SELECT id,action,user_id,target,amount,reason,created_at FROM tp_admin_log ORDER BY id DESC LIMIT 50")],
            "reviews_pending": q(conn, "SELECT id,user_id,merchant_id,body FROM tp_reviews WHERE status='pending' ORDER BY id LIMIT 50"),
        }


@router.post("/api/admin/tp/merchant")
async def api_admin_tp_merchant(req: Request):
    csrf(req)
    d = await _json(req)
    slug = str(d.get("slug") or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9-]{2,40}", slug):
        raise HTTPException(400, "店铺码只能用小写字母、数字和横线（2–40 位）")
    name = clean_text(d.get("name"), 40, "店名")
    area = clean_text(d.get("area") or "", 20, "区域", 0)
    link = str(d.get("link") or "").strip()[:200]
    if link and not re.fullmatch(r"/[A-Za-z0-9/_#?=&.-]{0,199}", link):
        raise HTTPException(400, "链接只能是站内路径")
    pin = str(d.get("pin") or "")
    if pin and not re.fullmatch(r"\d{6,12}", pin):
        raise HTTPException(400, "PIN 需为 6–12 位数字")
    mpin = str(d.get("manager_pin") or "")
    if mpin and not re.fullmatch(r"\d{6,12}", mpin):
        raise HTTPException(400, "店长 PIN 需为 6–12 位数字")
    if mpin and pin and mpin == pin:
        raise HTTPException(400, "店长 PIN 不能和店员 PIN 相同")
    def _pct(key, hi, label):
        if key not in d or d.get(key) in (None, ""):
            return None
        try:
            v = int(round(float(str(d.get(key)).strip()) * 100))
        except Exception:
            raise HTTPException(400, label + "格式不对")
        if not (0 <= v <= hi):
            raise HTTPException(400, "%s 0–%d%%" % (label, hi // 100))
        return v
    fee_bp = _pct("promo_fee_pct", 3000, "抵扣推广费比例")
    cb_bp = _pct("cashback_pct", 2000, "返现比例")
    cbfee_bp = _pct("cb_fee_pct", 3000, "返现推广费比例")
    reason = _reason(d)
    try:
        per_tx = int(d.get("per_tx_cap") or 50000)
        day_cap = int(d.get("daily_cap_krw") or 300000)
    except Exception:
        raise HTTPException(400, "金额格式不对")
    if not (1000 <= per_tx <= 500000 and 1000 <= day_cap <= 5000000 and per_tx <= day_cap):
        raise HTTPException(400, "单笔上限 1,000–500,000 韩元，每日上限 1,000–5,000,000 韩元，且单笔不超过每日")
    from travel_points_krw import parse_tier
    t_krw, t_pts = parse_tier(d.get("tier_step_krw"), d.get("tier_step_points"), allow_empty=True)
    with db() as conn:
        need_admin(conn, req)
        row = q(conn, """INSERT INTO tp_merchants(slug,name,area,link,active) VALUES (%s,%s,%s,%s,%s)
                         ON CONFLICT (slug) DO UPDATE SET name=EXCLUDED.name, area=EXCLUDED.area, link=EXCLUDED.link,
                         active=EXCLUDED.active RETURNING id""", (slug, name, area, link, bool(d.get("active"))), one=True)
        q(conn, "UPDATE tp_merchants SET amount_redeem=%s, per_tx_cap=%s, daily_cap_krw=%s, tier_step_krw=%s, tier_step_points=%s WHERE id=%s",
          (bool(d.get("amount_redeem")), per_tx, day_cap, t_krw, t_pts, row["id"]))
        points_cat = str(d.get("points_cat") or "").strip().lower()
        if "points_cat" in d:
            if points_cat and points_cat not in ("restaurant", "food", "cafe", "skincare", "beauty", "cosmetics"):
                raise HTTPException(400, "类目不对")
            q(conn, "UPDATE tp_merchants SET points_cat=%s WHERE id=%s", (points_cat, row["id"]))
        cur = q(conn, "SELECT pin_hash, manager_pin_hash FROM tp_merchants WHERE id=%s", (row["id"],), one=True)
        if (mpin and cur["pin_hash"] and not pin and check_pw(mpin, cur["pin_hash"])) or \
           (pin and cur["manager_pin_hash"] and not mpin and check_pw(pin, cur["manager_pin_hash"])):
            bad_pin = True
        else:
            bad_pin = False
            for col, v in (("promo_fee_bp", fee_bp), ("cashback_bp", cb_bp), ("cb_fee_bp", cbfee_bp)):
                if v is not None:
                    q(conn, "UPDATE tp_merchants SET " + col + "=%s WHERE id=%s", (v, row["id"]))
            if pin:
                q(conn, "UPDATE tp_merchants SET pin_hash=%s, pin_fail=0, locked_until=NULL, qr_version=qr_version+1 WHERE id=%s",
                  (hash_pw(pin), row["id"]))
            if mpin:
                q(conn, "UPDATE tp_merchants SET manager_pin_hash=%s, pin_fail=0, locked_until=NULL, qr_version=qr_version+1 WHERE id=%s",
                  (hash_pw(mpin), row["id"]))
        q(conn, "INSERT INTO tp_admin_log(action,target,reason) VALUES ('merchant_upsert',%s,%s)",
          ("merchant:%s%s amount_redeem=%s cap=%d/%d tier=%s" % (slug, " +pin" if pin else "", bool(d.get("amount_redeem")), per_tx, day_cap,
                                                                 "%d/%d" % (t_krw, t_pts) if t_krw else "global")
           + (" +manager_pin" if mpin else "") + " fee=%s cb=%s cbfee=%s" % (fee_bp, cb_bp, cbfee_bp), reason))
    if bad_pin:
        raise HTTPException(400, "店长 PIN 不能和店员 PIN 相同（其他设置已保存，PIN 未改）")
    return {"ok": True, "id": row["id"]}


@router.post("/api/admin/tp/merchant/{mid}/rotate")
async def api_admin_tp_rotate(req: Request, mid: int):
    """换码：动态码密钥版本 +1，员工需重新登录（例如员工离职或怀疑码外泄）。"""
    csrf(req)
    d = await _json(req)
    reason = _reason(d)
    with db() as conn:
        need_admin(conn, req)
        q(conn, "UPDATE tp_merchants SET qr_version=qr_version+1 WHERE id=%s", (mid,))
        q(conn, "INSERT INTO tp_admin_log(action,target,reason) VALUES ('merchant_rotate',%s,%s)", ("merchant:%d" % mid, reason))
    return {"ok": True}


@router.post("/api/admin/tp/offer")
async def api_admin_tp_offer(req: Request):
    csrf(req)
    d = await _json(req)
    reason = _reason(d)
    title = clean_text(d.get("title"), 60, "优惠名称")
    terms = clean_text(d.get("terms") or "", 300, "使用说明", 0)
    try:
        mid = int(d.get("merchant_id"))
        cost = int(d.get("cost"))
        per = int(d.get("per_user_limit") or 1)
        days = int(d.get("valid_days") or 14)
        stock = None if d.get("stock") in (None, "") else int(d.get("stock"))
        value_krw = None if d.get("value_krw") in (None, "") else int(str(d.get("value_krw")).replace(",", ""))
    except Exception:
        raise HTTPException(400, "数字格式不对")
    if value_krw is not None and not (1000 <= value_krw <= 10000000):
        raise HTTPException(400, "券面值（韩元）超出范围")
    if not (1 <= cost <= 100000 and 1 <= per <= 50 and 1 <= days <= 365 and (stock is None or 0 <= stock <= 100000)):
        raise HTTPException(400, "数值超出范围")
    with db() as conn:
        need_admin(conn, req)
        if d.get("id"):
            q(conn, """UPDATE tp_offers SET merchant_id=%s,title=%s,terms=%s,cost=%s,stock=%s,per_user_limit=%s,
                       valid_days=%s,active=%s WHERE id=%s""",
              (mid, title, terms, cost, stock, per, days, bool(d.get("active")), int(d["id"])))
            oid = int(d["id"])
        else:
            oid = q(conn, """INSERT INTO tp_offers(merchant_id,title,terms,cost,stock,per_user_limit,valid_days,active)
                             VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                    (mid, title, terms, cost, stock, per, days, bool(d.get("active"))), one=True)["id"]
        q(conn, "UPDATE tp_offers SET value_krw=%s WHERE id=%s", (value_krw, oid))
        q(conn, "INSERT INTO tp_admin_log(action,target,amount,reason) VALUES ('offer_upsert',%s,%s,%s)",
          ("offer:%d" % oid, cost, reason))
    return {"ok": True, "id": oid}


@router.post("/api/admin/tp/rules")
async def api_admin_tp_rules(req: Request):
    csrf(req)
    d = await _json(req)
    reason = _reason(d)
    kind = str(d.get("kind") or "")
    if kind not in EARN_KINDS:
        raise HTTPException(400, "未知规则")
    try:
        pts, dcap, mcap = int(d.get("points")), int(d.get("daily_cap") or 0), int(d.get("monthly_cap") or 0)
    except Exception:
        raise HTTPException(400, "数字格式不对")
    if not (0 <= pts <= 500 and 0 <= dcap <= 20 and 0 <= mcap <= 100):
        raise HTTPException(400, "数值超出范围")
    with db() as conn:
        need_admin(conn, req)
        q(conn, """UPDATE tp_rules SET points=%s,daily_cap=%s,monthly_cap=%s,enabled=%s,updated_at=now() WHERE kind=%s""",
          (pts, dcap, mcap, bool(d.get("enabled", True)), kind))
        q(conn, "INSERT INTO tp_admin_log(action,target,amount,reason) VALUES ('rule_update',%s,%s,%s)",
          ("rule:" + kind, pts, reason))
    return {"ok": True}


@router.post("/api/admin/tp/freeze")
async def api_admin_tp_freeze(req: Request):
    csrf(req)
    d = await _json(req)
    reason = _reason(d)
    try:
        uid = int(d.get("user_id"))
    except Exception:
        raise HTTPException(400, "用户 ID 不对")
    frozen = bool(d.get("frozen"))
    with db() as conn:
        need_admin(conn, req)
        if not q(conn, "SELECT 1 AS x FROM c_users WHERE id=%s", (uid,), one=True):
            raise HTTPException(404, "找不到用户")
        _set_frozen(conn, uid, frozen, reason)
        q(conn, "INSERT INTO tp_admin_log(action,user_id,reason) VALUES (%s,%s,%s)",
          ("freeze" if frozen else "unfreeze", uid, reason))
    return {"ok": True, "frozen": frozen}


@router.post("/api/admin/tp/adjust")
async def api_admin_tp_adjust(req: Request):
    csrf(req)
    d = await _json(req)
    reason = _reason(d)
    idem = str(d.get("idempotency_key") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._:-]{8,80}", idem):
        raise HTTPException(400, "缺少防重复编号")
    try:
        uid, amt = int(d.get("user_id")), int(d.get("amount"))
    except Exception:
        raise HTTPException(400, "数字格式不对")
    if amt == 0 or abs(amt) > ADJUST_MAX:
        raise HTTPException(400, "单次调整范围 1–%d" % ADJUST_MAX)
    with db() as conn:
        need_admin(conn, req)
        if not q(conn, "SELECT id FROM c_users WHERE id=%s FOR UPDATE", (uid,), one=True):
            raise HTTPException(404, "找不到用户")
        if amt < 0 and balance(conn, uid) + amt < 0:
            raise HTTPException(400, "扣减后余额不能为负")
        lid = post_entry(conn, uid, "admin_adjust", amt, counter="sys:adjust", idem="adj:" + idem,
                         note="人工调整：" + reason, actor="admin")
        if not lid:
            return {"ok": True, "already": True}
        q(conn, "INSERT INTO tp_admin_log(action,user_id,amount,target,reason) VALUES ('adjust',%s,%s,%s,%s)",
          (uid, amt, "ledger:%d" % lid, reason))
        return {"ok": True, "ledger_id": lid, "balance": balance(conn, uid)}


@router.post("/api/admin/tp/flags/{fid}/close")
async def api_admin_tp_flag_close(req: Request, fid: int):
    csrf(req)
    d = await _json(req)
    reason = _reason(d)
    with db() as conn:
        need_admin(conn, req)
        q(conn, "UPDATE tp_flags SET status='closed', closed_note=%s WHERE id=%s", (reason, fid))
        q(conn, "INSERT INTO tp_admin_log(action,target,reason) VALUES ('flag_close',%s,%s)", ("flag:%d" % fid, reason))
    return {"ok": True}


@router.post("/api/admin/tp/reviews/{rid}")
async def api_admin_tp_review(req: Request, rid: int):
    csrf(req)
    d = await _json(req)
    act = d.get("action")
    if act not in ("approve", "reject"):
        raise HTTPException(400, "未知操作")
    with db() as conn:
        need_admin(conn, req)
        r = q(conn, "SELECT * FROM tp_reviews WHERE id=%s FOR UPDATE", (rid,), one=True)
        if not r or r["status"] != "pending":
            raise HTTPException(400, "这条已经审核过了")
        q(conn, "UPDATE tp_reviews SET status=%s, reviewed_at=now(), review_note=%s WHERE id=%s",
          ("approved" if act == "approve" else "rejected", str(d.get("reason") or "")[:100], rid))
        res = {"awarded": 0}
        if act == "approve":
            res = award(conn, r["user_id"], "review", item_key="review:%d" % rid, note="点评通过审核", skip_risk=True)
        q(conn, "INSERT INTO tp_admin_log(action,user_id,target,reason) VALUES (%s,%s,%s,%s)",
          ("review_" + act, r["user_id"], "review:%d" % rid, str(d.get("reason") or act)[:200]))
    return {"ok": True, "awarded": res["awarded"]}


# ---------------- 页面 ----------------
@router.get("/points/rules")
def p_tp_rules():
    return _page("tp-rules.html", "/points/rules")


@router.get("/tp/scan")
def p_tp_scan():
    return _page("tp-scan.html", "/tp/scan")


@router.get("/tp/merchant")
def p_tp_merchant():
    return _page("tp-merchant.html", "/tp/merchant")


@router.get("/admin/tp")
def p_tp_admin():
    return _page("tp-admin.html", "/admin/tp")


@router.get("/admin/tp/card")
def p_tp_card():
    return _page("tp-card.html", "/admin/tp/card")


from travel_points_krw import router as _krw_router   # noqa: E402
router.include_router(_krw_router)
