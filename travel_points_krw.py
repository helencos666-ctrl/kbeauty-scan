"""旅行币积分 · 到店按金额抵扣（1 积分 = 1 韩元）与月度结算

- 用户在「我的积分 → 抵扣」生成一次性付款码（二维码 + 8 位码，120 秒有效，只能用一次，新码生成后旧码作废）。
- 已登录的店员（/tp/merchant，店铺码 + PIN + 店员名）扫码后输入韩元金额确认；金额 ≤ 用户余额、≤ 单笔上限、≤ 本店当日剩余额度。
- 扣分与付款记录在同一事务里完成；流水记商家、店员、时间、金额、用户（对方账户 sys:merchant_pay:<商家ID>，即运营方应付商家）。
- 店员 10 分钟内可撤销（退回积分、留记录）；已结算月份不可撤销。
- 抵扣的钱由运营方月底按商家汇总、以韩元线下结算，后台可导出 CSV、标记「已结算」。
- 满额才能用：每满 step_krw（默认 ₩100,000）消费可用 step_points（默认 10,000）积分；不满不可用。
  店员先输入消费总额，服务端按规则算出最多可抵（再取余额、单笔、每日上限的最小值）；全局规则在后台可调，商家可单独覆盖。
- 用户仍不能购买、转让或提现积分；没有任何充值或提现接口。
"""
from __future__ import annotations

import csv, datetime, io, re, secrets, base64

from fastapi import APIRouter, HTTPException, Request, Response

from community import KST, _json, _ts, csrf, db, ip_of, limit, need_admin, need_user, q
import travel_points as TP

router = APIRouter()

PAY_TOKEN_SECONDS = 120
VOID_MINUTES = 10
USER_DAILY_PAYS = 5
CODE_RE = re.compile("^[%s]{8}$" % TP.CODE_ALPHABET)
IDEM_RE = re.compile(r"^[A-Za-z0-9._:-]{8,80}$")
MONTH_RE = re.compile(r"^(20\d\d)-(0[1-9]|1[0-2])$")
DEFAULT_STEP_KRW = 100000
DEFAULT_STEP_POINTS = 10000
BILL_MAX = 100_000_000


def parse_tier(step_krw, step_points, allow_empty=False):
    """校验「每满 X 韩元可用 Y 积分」。allow_empty=True 时两项都空表示跟随全局（返回 None, None）。"""
    e1, e2 = step_krw in (None, ""), step_points in (None, "")
    if allow_empty and e1 and e2:
        return None, None
    try:
        a = int(str(step_krw).replace(",", "").strip())
        b = int(str(step_points).replace(",", "").strip())
    except Exception:
        raise HTTPException(400, "满额规则要同时填「每满多少韩元」和「可用多少积分」（整数）")
    if not (10000 <= a <= 10_000_000 and 100 <= b <= a):
        raise HTTPException(400, "满额规则：每满 10,000–10,000,000 韩元，可用 100 积分到同等金额之间")
    return a, b


def global_rule(conn):
    rows = {r["k"]: r["v"] for r in q(conn, "SELECT k, v FROM tp_kv WHERE k IN ('pay_step_krw','pay_step_points')")}
    try:
        a, b = parse_tier(rows.get("pay_step_krw", DEFAULT_STEP_KRW), rows.get("pay_step_points", DEFAULT_STEP_POINTS))
    except HTTPException:
        a, b = DEFAULT_STEP_KRW, DEFAULT_STEP_POINTS
    return {"step_krw": a, "step_points": b, "source": "global"}


def merchant_rule(conn, m):
    if m.get("tier_step_krw") and m.get("tier_step_points"):
        return {"step_krw": int(m["tier_step_krw"]), "step_points": int(m["tier_step_points"]), "source": "merchant"}
    return global_rule(conn)


def tier_allowance(bill, rule):
    """消费 bill 韩元时按满额规则最多可用的积分：floor(bill/step)*points。"""
    if bill <= 0:
        return 0
    return (int(bill) // rule["step_krw"]) * rule["step_points"]


def _parse_bill(raw, required=True):
    if raw in (None, "") and not required:
        return None
    try:
        b = int(str(raw).replace(",", "").replace("₩", "").strip())
    except Exception:
        raise HTTPException(400, "请输入消费总额（整数韩元）/ 결제 총액을 입력하세요")
    if b <= 0 or b > BILL_MAX:
        raise HTTPException(400, "消费总额不对 / 결제 금액 오류")
    return b


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _month_start(dt=None):
    d = (dt or _now()).astimezone(KST).date()
    return d.replace(day=1)


def _parse_month(raw):
    raw = str(raw or "").strip()
    if not raw:
        return _month_start()
    m = MONTH_RE.match(raw)
    if not m:
        raise HTTPException(400, "月份格式应为 YYYY-MM")
    return datetime.date(int(m.group(1)), int(m.group(2)), 1)


def _mask(nick):
    nick = str(nick or "")
    return (nick[:1] + "＊" * max(1, min(3, len(nick) - 1))) if nick else "用户"


def _origin(req):
    return TP._origin(req)


def _qr_data(text):
    return "data:image/svg+xml;base64," + base64.b64encode(TP._qr_svg(text).encode()).decode()


# ---------------- 用户：一次性付款码 ----------------
@router.post("/api/tp/pay-token")
def api_pay_token(req: Request):
    csrf(req)
    with db() as conn:
        u = need_user(conn, req)
        limit("tppt:" + str(u["id"]), 10, 600, "生成太频繁，请稍后再试")
        limit("tpptip:" + ip_of(req), 60, 600, "操作太频繁，请稍后再试")
        TP.need_not_frozen(conn, u["id"])
        if TP.balance(conn, u["id"]) <= 0:
            raise HTTPException(400, "积分为 0，暂时不能抵扣")
        q(conn, "UPDATE tp_pay_tokens SET status='expired' WHERE status='active' AND expires_at < now()")
        q(conn, "UPDATE tp_pay_tokens SET status='replaced' WHERE user_id=%s AND status='active'", (u["id"],))
        exp = _now() + datetime.timedelta(seconds=PAY_TOKEN_SECONDS)
        row = None
        for _ in range(5):
            code = TP._code()
            row = q(conn, """INSERT INTO tp_pay_tokens(user_id,code,expires_at) VALUES (%s,%s,%s)
                             ON CONFLICT DO NOTHING RETURNING id""", (u["id"], code, exp), one=True)
            if row:
                break
        if not row:
            raise HTTPException(500, "生成失败，请重试")
        bal = TP.balance(conn, u["id"])
        rule = global_rule(conn)
    url = _origin(req) + "/tp/merchant?pay=" + code
    return {"ok": True, "id": row["id"], "code": code, "expires_in": PAY_TOKEN_SECONDS, "qr": _qr_data(url), "balance": bal,
            "rule": rule}


@router.get("/api/tp/pay-token/{tid}")
def api_pay_token_status(req: Request, tid: int):
    with db() as conn:
        u = need_user(conn, req)
        t = q(conn, "SELECT * FROM tp_pay_tokens WHERE id=%s AND user_id=%s", (tid, u["id"]), one=True)
        if not t:
            raise HTTPException(404, "找不到付款码")
        out = {"status": t["status"], "expires_in": max(0, int((t["expires_at"] - _now()).total_seconds()))}
        if t["status"] == "active" and out["expires_in"] <= 0:
            out["status"] = "expired"
        if t["payment_id"]:
            p = q(conn, """SELECT p.amount, p.bill_krw, p.status, p.created_at, m.name FROM tp_payments p
                           JOIN tp_merchants m ON m.id=p.merchant_id WHERE p.id=%s""", (t["payment_id"],), one=True)
            out.update({"amount": p["amount"], "bill": p["bill_krw"], "merchant": p["name"], "payment_status": p["status"], "time": _ts(p["created_at"])})
        out["balance"] = TP.balance(conn, u["id"])
        return out


def my_payments(conn, uid):
    rows = q(conn, """SELECT p.id, p.amount, p.bill_krw, p.status, p.created_at, p.voided_at, m.name FROM tp_payments p
                      JOIN tp_merchants m ON m.id=p.merchant_id WHERE p.user_id=%s ORDER BY p.id DESC LIMIT 20""", (uid,))
    return [{"id": r["id"], "amount": r["amount"], "bill": r["bill_krw"], "status": r["status"], "merchant": r["name"],
             "time": _ts(r["created_at"]), "voided_at": _ts(r["voided_at"])} for r in rows]


# ---------------- 店员：扫码 → 输入金额 → 确认 ----------------
def _token_for_merchant(conn, m, code, lock=False):
    code = re.sub(r"[\s-]", "", str(code or "")).upper()[:16]
    if not CODE_RE.match(code):
        raise HTTPException(400, "付款码格式不对（8 位字母数字）")
    t = q(conn, "SELECT * FROM tp_pay_tokens WHERE code=%s AND status='active'" + (" FOR UPDATE" if lock else ""),
          (code,), one=True)
    if not t or t["expires_at"] < _now():
        limit("tpmpaybad:" + str(m["id"]), 15, 600, "错误次数太多，请 10 分钟后再试")
        raise HTTPException(404, "付款码已失效或已使用，请让顾客刷新付款码")
    return t


def _need_amount_merchant(conn, req):
    m = TP.need_merchant(conn, req)
    if not m["amount_redeem"]:
        raise HTTPException(403, "本店尚未开通积分抵扣，请联系旅韩助手")
    return m


def _merchant_today_total(conn, mid):
    return int(q(conn, """SELECT COALESCE(SUM(amount),0) AS s FROM tp_payments WHERE merchant_id=%s AND status='done'
                          AND (created_at AT TIME ZONE 'Asia/Seoul')::date=%s""", (mid, TP.kst_today()), one=True)["s"])


def _max_amount(conn, m, uid):
    left_day = m["daily_cap_krw"] - _merchant_today_total(conn, m["id"])
    return max(0, min(TP.balance(conn, uid), m["per_tx_cap"], left_day))


@router.post("/api/tp/merchant/pay/preview")
async def api_m_pay_preview(req: Request):
    csrf(req)
    d = await _json(req)
    with db() as conn:
        m = _need_amount_merchant(conn, req)
        limit("tpmpv:" + str(m["id"]), 60, 600)
        t = _token_for_merchant(conn, m, d.get("code"))
        u = q(conn, "SELECT nickname FROM c_users WHERE id=%s", (t["user_id"],), one=True)
        bill = _parse_bill(d.get("bill"), required=False)
        rule = merchant_rule(conn, m)
        other = _max_amount(conn, m, t["user_id"])
        return {"ok": True, "customer": _mask(u["nickname"] if u else ""), "balance": TP.balance(conn, t["user_id"]),
                "limit_other": other, "rule": rule, "bill": bill,
                "max_amount": min(other, tier_allowance(bill, rule), bill) if bill else 0,
                "per_tx_cap": m["per_tx_cap"], "expires_in": max(0, int((t["expires_at"] - _now()).total_seconds()))}


@router.post("/api/tp/merchant/pay")
async def api_m_pay(req: Request):
    csrf(req)
    d = await _json(req)
    idem = str(d.get("idempotency_key") or "").strip()
    if not IDEM_RE.match(idem):
        raise HTTPException(400, "请求无效，请刷新后重试")
    try:
        amount = int(str(d.get("amount") or "").replace(",", "").strip())
    except Exception:
        raise HTTPException(400, "请输入整数韩元金额")
    if amount <= 0:
        raise HTTPException(400, "金额必须大于 0")
    bill = _parse_bill(d.get("bill"))
    with db() as conn:
        m = _need_amount_merchant(conn, req)
        limit("tpmpay:" + str(m["id"]), 30, 600, "操作太频繁，请稍后再试")
        limit("tpmpayip:" + ip_of(req), 60, 600, "操作太频繁，请稍后再试")
        prev = q(conn, "SELECT * FROM tp_payments WHERE merchant_id=%s AND idempotency_key=%s", (m["id"], idem), one=True)
        if prev:
            return {"ok": True, "already": True, "payment_id": prev["id"], "amount": prev["amount"], "bill": prev["bill_krw"],
                    "to_pay": (prev["bill_krw"] or 0) - prev["amount"],
                    "message": "已抵扣 ₩{:,}".format(prev["amount"])}
        t = _token_for_merchant(conn, m, d.get("code"), lock=True)
        uid = t["user_id"]
        q(conn, "SELECT id FROM c_users WHERE id=%s FOR UPDATE", (uid,))
        if TP.is_frozen(conn, uid)[0]:
            raise HTTPException(403, "该顾客积分账户正在复核，暂不能抵扣")
        n = q(conn, """SELECT count(*) AS n FROM tp_payments WHERE user_id=%s AND status='done'
                       AND (created_at AT TIME ZONE 'Asia/Seoul')::date=%s""", (uid, TP.kst_today()), one=True)["n"]
        if n >= USER_DAILY_PAYS:
            TP.flag(conn, uid, "pay_many", "当天抵扣次数达到 %d" % USER_DAILY_PAYS, m["id"])
            raise HTTPException(400, "该顾客今天抵扣次数已达上限")
        rule = merchant_rule(conn, m)
        allow = tier_allowance(bill, rule)
        if allow <= 0:
            raise HTTPException(400, "消费满 ₩{0:,} 才能用积分 / ₩{0:,} 이상 결제 시 사용 가능".format(rule["step_krw"]))
        if amount > allow or amount > bill:
            raise HTTPException(400, "消费 ₩{0:,} 最多可用 {1:,} 积分 / 최대 {1:,}P".format(bill, min(allow, bill)))
        if amount > m["per_tx_cap"]:
            raise HTTPException(400, "单笔最多抵扣 ₩{:,}".format(m["per_tx_cap"]))
        if amount > m["daily_cap_krw"] - _merchant_today_total(conn, m["id"]):
            raise HTTPException(400, "本店今日抵扣额度已用完，请明天再试或联系旅韩助手")
        bal = TP.balance(conn, uid)
        if amount > bal:
            raise HTTPException(400, "顾客积分不足：最多可抵 ₩{:,}".format(bal))
        month = _month_start()
        if q(conn, "SELECT 1 AS x FROM tp_settlements WHERE merchant_id=%s AND month=%s", (m["id"], month), one=True):
            raise HTTPException(400, "本月账单已结算，暂不能抵扣，请联系旅韩助手")
        pay = q(conn, """INSERT INTO tp_payments(user_id,merchant_id,session_id,staff_name,amount,bill_krw,token_id,idempotency_key,month)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id, created_at""",
                (uid, m["id"], m["_sid"], m["_staff"], amount, bill, t["id"], idem, month), one=True)
        lid = TP.post_entry(conn, uid, "merchant_pay", -amount, counter="sys:merchant_pay:%d" % m["id"],
                            item_key="pay:%d" % pay["id"], note="到店抵扣 · %s · ₩%s（消费 ₩%s）" % (m["name"], "{:,}".format(amount), "{:,}".format(bill)),
                            req=req, actor="merchant:%d:%s" % (m["id"], m["_staff"] or "店员"))
        if not lid or TP.balance(conn, uid) < 0:
            raise HTTPException(409, "抵扣失败，请重试")
        q(conn, "UPDATE tp_payments SET ledger_id=%s WHERE id=%s", (lid, pay["id"]))
        q(conn, "UPDATE tp_pay_tokens SET status='used', used_at=now(), payment_id=%s WHERE id=%s", (pay["id"], t["id"]))
        return {"ok": True, "payment_id": pay["id"], "amount": amount, "bill": bill, "to_pay": bill - amount, "time": _ts(pay["created_at"]),
                "message": "抵扣成功 ₩{:,}".format(amount), "void_minutes": VOID_MINUTES}


@router.post("/api/tp/merchant/pay/{pid}/void")
async def api_m_pay_void(req: Request, pid: int):
    csrf(req)
    d = await _json(req)
    reason = re.sub(r"[\x00-\x1f<>]", "", str(d.get("reason") or "")).strip()[:100]
    if len(reason) < 2:
        raise HTTPException(400, "请填写撤销原因")
    with db() as conn:
        m = TP.need_merchant(conn, req)
        limit("tpmvoid:" + str(m["id"]), 20, 600)
        p = q(conn, "SELECT * FROM tp_payments WHERE id=%s AND merchant_id=%s FOR UPDATE", (pid, m["id"]), one=True)
        if not p:
            raise HTTPException(404, "找不到这笔抵扣")
        if p["status"] != "done":
            raise HTTPException(400, "这笔已经撤销过了")
        if p["settlement_id"]:
            raise HTTPException(400, "这笔所在月份已结算，不能撤销")
        if p["created_at"] < _now() - datetime.timedelta(minutes=VOID_MINUTES):
            raise HTTPException(400, "超过 %d 分钟不能撤销，请联系旅韩助手" % VOID_MINUTES)
        lid = None
        if p["user_id"]:
            lid = TP.post_entry(conn, p["user_id"], "merchant_pay_void", p["amount"], counter="sys:merchant_pay:%d" % m["id"],
                                item_key="payvoid:%d" % pid, note="店员撤销抵扣 · %s：%s" % (m["name"], reason), req=None,
                                actor="merchant:%d:%s" % (m["id"], m["_staff"] or "店员"))
        q(conn, "UPDATE tp_payments SET status='void', voided_at=now(), void_reason=%s, void_ledger_id=%s WHERE id=%s",
          (reason, lid, pid))
        q(conn, "INSERT INTO tp_admin_log(action,user_id,target,amount,reason) VALUES ('pay_void',%s,%s,%s,%s)",
          (p["user_id"], "payment:%d merchant:%d staff:%s" % (pid, m["id"], m["_staff"]), p["amount"], reason))
    return {"ok": True, "message": "已撤销，积分已退回顾客"}


def _month_rows(conn, mid, month):
    return q(conn, """SELECT p.id, p.user_id, u.member_no, u.nickname, p.amount, p.bill_krw, p.status, p.staff_name, p.created_at,
                             p.voided_at, p.void_reason, p.settlement_id
                      FROM tp_payments p LEFT JOIN c_users u ON u.id=p.user_id
                      WHERE p.merchant_id=%s AND p.month=%s ORDER BY p.id""", (mid, month))


def _summary(conn, mid, month):
    r = q(conn, """SELECT COALESCE(SUM(amount) FILTER (WHERE status='done'),0) AS total,
                          COALESCE(SUM(bill_krw) FILTER (WHERE status='done'),0) AS bills,
                          count(*) FILTER (WHERE status='done') AS n, count(*) FILTER (WHERE status='void') AS nvoid
                   FROM tp_payments WHERE merchant_id=%s AND month=%s""", (mid, month), one=True)
    st = q(conn, "SELECT * FROM tp_settlements WHERE merchant_id=%s AND month=%s", (mid, month), one=True)
    return {"month": month.strftime("%Y-%m"), "total_krw": int(r["total"]), "bill_total_krw": int(r["bills"]), "count": int(r["n"]), "void_count": int(r["nvoid"]),
            "settled": bool(st), "settled_on": st["settled_on"].isoformat() if st else None,
            "settled_total": int(st["total_krw"]) if st else None, "note": st["note"] if st else ""}


@router.get("/api/tp/merchant/pay/summary")
def api_m_pay_summary(req: Request, month: str = ""):
    mo = _parse_month(month)
    with db() as conn:
        m = TP.need_merchant(conn, req)
        out = _summary(conn, m["id"], mo)
        cutoff = _now() - datetime.timedelta(minutes=VOID_MINUTES)
        out["items"] = [{"id": r["id"], "amount": r["amount"], "bill": r["bill_krw"], "status": r["status"], "staff": r["staff_name"],
                         "customer": _mask(r["nickname"]), "time": _ts(r["created_at"]),
                         "can_void": r["status"] == "done" and not r["settlement_id"] and r["created_at"] >= cutoff}
                        for r in reversed(_month_rows(conn, m["id"], mo)[-100:])]
        out["merchant"] = m["name"]
        return out


# ---------------- 管理员：月度结算 ----------------
@router.get("/api/admin/tp/settlements")
def api_admin_settlements(req: Request, month: str = ""):
    mo = _parse_month(month)
    with db() as conn:
        need_admin(conn, req)
        ms = q(conn, "SELECT id, slug, name, amount_redeem, per_tx_cap, daily_cap_krw, promo_fee_bp FROM tp_merchants ORDER BY id")
        rows = []
        for m in ms:
            s = _summary(conn, m["id"], mo)
            stm = statement(conn, m, mo)
            if s["count"] or s["void_count"] or m["amount_redeem"] or s["settled"] or stm["points_issued"]["total_points"] or stm["coupon_redemptions"]["count"]:
                rows.append(dict(s, merchant_id=m["id"], merchant=m["name"], slug=m["slug"], amount_redeem=m["amount_redeem"],
                                 promo_fee_krw=stm["promo_fee"]["fee_krw"], net_krw=stm["net_krw"], statement=stm))
        return {"month": mo.strftime("%Y-%m"), "merchants": rows, "grand_total_krw": sum(r["total_krw"] for r in rows),
                "grand_net_krw": sum(r["net_krw"] for r in rows),
                "current_month": _month_start().strftime("%Y-%m")}


@router.get("/api/admin/tp/settlements/{mid}")
def api_admin_settlement_items(req: Request, mid: int, month: str = ""):
    mo = _parse_month(month)
    with db() as conn:
        need_admin(conn, req)
        rows = _month_rows(conn, mid, mo)
        return {"summary": _summary(conn, mid, mo), "items": [
            {"id": r["id"], "time": _ts(r["created_at"]), "amount": r["amount"], "bill": r["bill_krw"], "status": r["status"],
             "staff": r["staff_name"], "member_no": r["member_no"], "user_id": r["user_id"],
             "voided_at": _ts(r["voided_at"]), "void_reason": r["void_reason"]} for r in rows]}


def _csv_cell(v):
    s = "" if v is None else str(v)
    return ("'" + s) if s[:1] in ("=", "+", "-", "@") else s   # 防 CSV 公式注入


@router.get("/api/admin/tp/settlements.csv")
def api_admin_settlement_csv(req: Request, month: str = "", merchant_id: int = 0):
    mo = _parse_month(month)
    with db() as conn:
        need_admin(conn, req)
        ms = q(conn, "SELECT id, name FROM tp_merchants" + (" WHERE id=%s" if merchant_id else "") + " ORDER BY id",
               (merchant_id,) if merchant_id else ())
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["月份", "商家", "抵扣ID", "时间(韩国)", "消费金额(韩元)", "抵扣金额(韩元)", "状态", "店员", "会员编号", "撤销时间", "撤销原因"])
        for m in ms:
            for r in _month_rows(conn, m["id"], mo):
                w.writerow([_csv_cell(x) for x in (mo.strftime("%Y-%m"), m["name"], r["id"], _ts(r["created_at"]), r["bill_krw"], r["amount"],
                            "有效" if r["status"] == "done" else "已撤销", r["staff_name"], r["member_no"],
                            _ts(r["voided_at"]), r["void_reason"])])
            stm = statement(conn, dict(m, promo_fee_bp=q(conn, "SELECT promo_fee_bp FROM tp_merchants WHERE id=%s", (m["id"],), one=True)["promo_fee_bp"]), mo)
            pi, rd, pf = stm["points_issued"], stm["coupon_redemptions"], stm["promo_fee"]
            if pi["total_points"] or rd["count"] or pf["fee_krw"]:
                w.writerow([_csv_cell(x) for x in (mo.strftime("%Y-%m"), m["name"], "对账", "", "", "",
                            "发放积分 %d（打卡 %d 次 / 点评 %d 条）" % (pi["total_points"], pi["checkins"], pi["reviews"]),
                            "兑换券核销 %d 张 / %d 积分" % (rd["count"], rd["points"]),
                            "推广费 %s%% = %d" % (pf["rate_pct"], pf["fee_krw"]), "净结算 %d" % stm["net_krw"], "")])
            s = _summary(conn, m["id"], mo)
            if s["count"] or s["void_count"]:
                w.writerow([_csv_cell(x) for x in (mo.strftime("%Y-%m"), m["name"], "合计", "", s["bill_total_krw"], s["total_krw"], "%d 笔有效" % s["count"],
                            "", "", "", "已结算 " + s["settled_on"] if s["settled"] else "未结算")])
    data = "\ufeff" + buf.getvalue()
    fn = "travel-points-settlement-%s.csv" % mo.strftime("%Y-%m")
    return Response(data, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="%s"' % fn, "Cache-Control": "no-store"})


@router.post("/api/admin/tp/settlements")
async def api_admin_settle(req: Request):
    csrf(req)
    d = await _json(req)
    mo = _parse_month(d.get("month"))
    if mo >= _month_start():
        raise HTTPException(400, "只能结算已经结束的月份")
    try:
        mid = int(d.get("merchant_id"))
        settled_on = datetime.date.fromisoformat(str(d.get("settled_on") or ""))
    except Exception:
        raise HTTPException(400, "请选择商家和结算日期（YYYY-MM-DD）")
    note = re.sub(r"[\x00-\x1f<>]", "", str(d.get("note") or "")).strip()[:200]
    with db() as conn:
        need_admin(conn, req)
        mrow = q(conn, "SELECT id, name, promo_fee_bp FROM tp_merchants WHERE id=%s", (mid,), one=True)
        if not mrow:
            raise HTTPException(404, "找不到商家")
        s = _summary(conn, mid, mo)
        stm = statement(conn, mrow, mo)
        if s["settled"]:
            raise HTTPException(400, "这个月已经标记结算过了")
        row = q(conn, """INSERT INTO tp_settlements(merchant_id,month,total_krw,tx_count,settled_on,note,promo_fee_krw,net_krw,promo_fee_bp)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (mid, mo, s["total_krw"], s["count"], settled_on, note, stm["promo_fee"]["fee_krw"], stm["net_krw"],
                 int(round(stm["promo_fee"]["rate_pct"] * 100))), one=True)
        q(conn, "UPDATE tp_payments SET settlement_id=%s WHERE merchant_id=%s AND month=%s AND status='done'", (row["id"], mid, mo))
        q(conn, "INSERT INTO tp_admin_log(action,target,amount,reason) VALUES ('settle',%s,%s,%s)",
          ("merchant:%d month:%s" % (mid, mo.strftime("%Y-%m")), s["total_krw"], ("已结算 %s %s" % (settled_on, note)).strip()))
    return {"ok": True, "settlement_id": row["id"], "total_krw": s["total_krw"], "count": s["count"],
            "promo_fee_krw": stm["promo_fee"]["fee_krw"], "net_krw": stm["net_krw"]}


# ---------------- 管理员：满额规则 + 柜台卡 ----------------
@router.get("/api/admin/tp/pay-rule")
def api_admin_pay_rule(req: Request):
    with db() as conn:
        need_admin(conn, req)
        return global_rule(conn)


@router.post("/api/admin/tp/pay-rule")
async def api_admin_pay_rule_set(req: Request):
    csrf(req)
    d = await _json(req)
    a, b = parse_tier(d.get("step_krw"), d.get("step_points"))
    reason = TP._reason(d)
    with db() as conn:
        need_admin(conn, req)
        q(conn, "INSERT INTO tp_kv(k,v) VALUES ('pay_step_krw',%s),('pay_step_points',%s) ON CONFLICT (k) DO UPDATE SET v=EXCLUDED.v",
          (str(a), str(b)))
        q(conn, "INSERT INTO tp_admin_log(action,target,reason) VALUES ('pay_rule',%s,%s)", ("global %d/%d" % (a, b), reason))
    return {"ok": True, "step_krw": a, "step_points": b}


SAMPLE_CARD = {"name": "SAMPLE 샘플", "slug": "sample"}


@router.get("/api/admin/tp/card")
def api_admin_card(req: Request, merchant_id: int = 0, sample: int = 0):
    """柜台卡数据：店名 + 打开店员页（已填店铺码，不含 PIN）的二维码 + 满额规则。样卡不建任何商家。"""
    with db() as conn:
        need_admin(conn, req)
        if sample:
            m, rule = dict(SAMPLE_CARD), global_rule(conn)
        else:
            m = q(conn, "SELECT * FROM tp_merchants WHERE id=%s", (merchant_id,), one=True)
            if not m:
                raise HTTPException(404, "找不到商家")
            rule = merchant_rule(conn, m)
    url = _origin(req) + "/tp/merchant?m=" + m["slug"]
    return {"name": m["name"], "slug": m["slug"], "url": url, "qr": _qr_data(url), "rule": rule, "sample": bool(sample)}


# ---------------- 月度对账单（商家店长与后台看同一份数字） ----------------
def _next_month(mo):
    return (mo.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)


def statement(conn, m, mo):
    """某商家某月对账：本店发放积分、积分抵扣交易、推广费、兑换券核销、净结算与状态。
    商家店长页与后台都只调用这一个函数，保证数字完全一致。已结算月份的推广费与净额取结算快照。"""
    nxt = _next_month(mo)
    kst = "(%s AT TIME ZONE 'Asia/Seoul')::date >= %%s AND (%s AT TIME ZONE 'Asia/Seoul')::date < %%s"
    sc = q(conn, """SELECT count(*) AS n, COALESCE(SUM(points),0) AS pts FROM c_points_ledger
                    WHERE kind='scan' AND item_key LIKE %s AND """ + kst % ("created_at", "created_at"),
           ("scan:%d:%%" % m["id"], mo, nxt), one=True)
    rv = q(conn, """SELECT count(*) AS n, COALESCE(SUM(l.points),0) AS pts FROM c_points_ledger l
                    JOIN tp_reviews r ON l.item_key = 'review:' || r.id
                    WHERE l.kind='review' AND r.merchant_id=%s AND """ + kst % ("l.created_at", "l.created_at"),
           (m["id"], mo, nxt), one=True)
    rd = q(conn, """SELECT count(*) AS n, COALESCE(SUM(cost),0) AS pts FROM tp_redemptions
                    WHERE merchant_id=%s AND status='redeemed' AND """ + kst % ("redeemed_at", "redeemed_at"),
           (m["id"], mo, nxt), one=True)
    s = _summary(conn, m["id"], mo)
    st = q(conn, "SELECT * FROM tp_settlements WHERE merchant_id=%s AND month=%s", (m["id"], mo), one=True)
    if st and st["net_krw"] is not None:
        fee_bp, fee = int(st["promo_fee_bp"] or 0), int(st["promo_fee_krw"] or 0)
    else:
        fee_bp = int(m.get("promo_fee_bp") or 0)
        fee = s["bill_total_krw"] * fee_bp // 10000
    paid = s["settled_total"] if (st and st["net_krw"] is not None) else s["total_krw"]
    net = paid - fee
    return {
        "merchant_id": m["id"], "merchant": m["name"], "month": mo.strftime("%Y-%m"),
        "points_issued": {"checkins": int(sc["n"]), "checkin_points": int(sc["pts"]),
                          "reviews": int(rv["n"]), "review_points": int(rv["pts"]),
                          "total_points": int(sc["pts"]) + int(rv["pts"])},
        "point_payments": {"count": s["count"], "void_count": s["void_count"], "bill_total_krw": s["bill_total_krw"],
                           "points_used": s["total_krw"], "owed_to_merchant_krw": paid},
        "promo_fee": {"rate_pct": fee_bp / 100, "basis_krw": s["bill_total_krw"], "fee_krw": fee},
        "coupon_redemptions": {"count": int(rd["n"]), "points": int(rd["pts"])},
        "net_krw": net, "net_direction": "operator_pays" if net >= 0 else "merchant_pays",
        "settled": s["settled"], "settled_on": s["settled_on"], "note": s["note"],
    }


@router.get("/api/tp/merchant/statement")
def api_m_statement(req: Request, month: str = ""):
    mo = _parse_month(month)
    with db() as conn:
        m = TP.need_merchant(conn, req)
        if m["_role"] != "manager":
            raise HTTPException(403, "只有店长可以查看对账单 / 점장만 볼 수 있습니다")
        return statement(conn, m, mo)


@router.get("/api/admin/tp/statement/{mid}")
def api_admin_statement(req: Request, mid: int, month: str = ""):
    mo = _parse_month(month)
    with db() as conn:
        need_admin(conn, req)
        m = q(conn, "SELECT id, name, promo_fee_bp FROM tp_merchants WHERE id=%s", (mid,), one=True)
        if not m:
            raise HTTPException(404, "找不到商家")
        return statement(conn, m, mo)
