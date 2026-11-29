"""「我的」页、开屏广告、购物优惠合集页、邀请有奖（一级邀请，站内抵用券）

- 账号沿用现有注册/登录（手机号或邮箱 + 密码，手机号非必填）。
- 等级只按真实累计获得的旅行币积分计算，不编造。
- 邀请有奖：好友经邀请链接注册、账号已填写唯一手机号，并完成第一笔代订或接送机订单
    （订单已完成且过退款期）后：好友得 10 元代订抵用券（满 80 可用，30 天有效）；
    邀请人第 1/3/5 位有效好友时分别得 10 / 再加 15 / 再加 25 元券，累计 50 元。
  查地铁、收藏优惠不再计入。只计一级；每人每月最多 10 个有效邀请；
  同设备、同一手机号只计一次；1 小时内 ≥3 人或同 IP 批量注册 → 冻结人工复核。
  站内暂无独立的门店代订/接送机订单完成状态时，用后台将代点订单标为已送达作为可核实条件；
  退款期按现有规则，没有则按 7 天。手机验证码尚未上线，不以 OTP 作为条件，也不启用该开关。
  已按旧规则生效的邀请记录和已发券保持原样，不删除、不收回。
- 设备/IP 只存加盐哈希，不存原始值。
"""
from __future__ import annotations

import datetime, hashlib, io, os, re, secrets

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile
from PIL import Image, ImageOps

from community import (POST_IMG_FMTS, _open_image, _json, _page, _ts, clean_text, csrf, current_user, db, ip_of, limit,
                       need_admin, need_user, q)

router = APIRouter()
KST = datetime.timezone(datetime.timedelta(hours=9))
UTC = datetime.timezone.utc

MIGRATE_ME = """
ALTER TABLE c_users ADD COLUMN IF NOT EXISTS bio TEXT;
ALTER TABLE c_users ADD COLUMN IF NOT EXISTS invite_code TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS c_users_invite_code_uidx ON c_users(invite_code) WHERE invite_code IS NOT NULL;
CREATE TABLE IF NOT EXISTS c_splash (
  id INT PRIMARY KEY DEFAULT 1,
  image BYTEA,
  link TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL DEFAULT '',
  enabled BOOLEAN NOT NULL DEFAULT FALSE,
  freq TEXT NOT NULL DEFAULT 'daily',
  starts_on DATE,
  ends_on DATE,
  show_label BOOLEAN NOT NULL DEFAULT TRUE,
  version INT NOT NULL DEFAULT 0,
  shows INT NOT NULL DEFAULT 0,
  clicks INT NOT NULL DEFAULT 0,
  skips INT NOT NULL DEFAULT 0,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS c_ref_config (
  id INT PRIMARY KEY DEFAULT 1,
  enabled BOOLEAN NOT NULL DEFAULT TRUE,
  starts_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  ends_at TIMESTAMPTZ NOT NULL DEFAULT (now() + interval '90 days'),
  total_cap_cents INT NOT NULL DEFAULT 300000,
  person_cap_cents INT NOT NULL DEFAULT 15000
);
INSERT INTO c_ref_config(id) VALUES (1) ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS c_ref_invites (
  id BIGSERIAL PRIMARY KEY,
  inviter_id BIGINT NOT NULL REFERENCES c_users(id) ON DELETE CASCADE,
  invitee_id BIGINT NOT NULL UNIQUE REFERENCES c_users(id) ON DELETE CASCADE,
  status TEXT NOT NULL DEFAULT 'pending',
  reason TEXT NOT NULL DEFAULT '',
  flags TEXT NOT NULL DEFAULT '',
  dev_hash TEXT,
  ip_hash TEXT,
  first_use_kind TEXT,
  first_use_at TIMESTAMPTZ,
  validated_at TIMESTAMPTZ,
  reviewed_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS c_ref_invites_inviter_idx ON c_ref_invites(inviter_id, created_at DESC);
CREATE TABLE IF NOT EXISTS c_ref_devices (
  user_id BIGINT NOT NULL REFERENCES c_users(id) ON DELETE CASCADE,
  dev_hash TEXT NOT NULL,
  ip_hash TEXT,
  last_seen TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, dev_hash)
);
CREATE INDEX IF NOT EXISTS c_ref_devices_dev_idx ON c_ref_devices(dev_hash);
CREATE UNIQUE INDEX IF NOT EXISTS c_coupons_ref_uidx ON c_coupons(user_id, kind) WHERE kind LIKE 'ref_%';
CREATE TABLE IF NOT EXISTS c_ref_backfill (
  id BIGSERIAL PRIMARY KEY,
  job_key TEXT NOT NULL DEFAULT '',
  target TEXT NOT NULL DEFAULT '',
  inviter_code TEXT NOT NULL,
  inviter_id BIGINT,
  invitee_id BIGINT,
  outcome TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  actor TEXT NOT NULL DEFAULT 'system',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS c_ref_backfill_job_idx ON c_ref_backfill(job_key, target);
CREATE TABLE IF NOT EXISTS c_feedback (
  id BIGSERIAL PRIMARY KEY,
  user_id BIGINT REFERENCES c_users(id) ON DELETE SET NULL,
  body TEXT NOT NULL,
  page TEXT NOT NULL DEFAULT '',
  ip_hash TEXT,
  status TEXT NOT NULL DEFAULT 'new',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""

# ---------------- 工具 ----------------
def _salt():
    return (os.environ.get("LVHAN_PII_KEY", "")[:16] or "lvhan")

def _h(kind, v):
    return hashlib.sha256((_salt() + "|" + kind + "|" + v).encode()).hexdigest()[:24]

def _ip_h(req):
    return _h("ip", ip_of(req))

DEV_RE = re.compile(r"^[a-f0-9]{16,64}$")

def _dev_h(req):
    d = (req.headers.get("x-lh-dev") or "").strip().lower()
    return _h("dev", d) if DEV_RE.match(d) else None

def _touch_device(conn, uid, req):
    dh = _dev_h(req)
    if not dh:
        return None
    q(conn, """INSERT INTO c_ref_devices(user_id,dev_hash,ip_hash) VALUES (%s,%s,%s)
               ON CONFLICT (user_id,dev_hash) DO UPDATE SET last_seen=now(), ip_hash=EXCLUDED.ip_hash""",
      (uid, dh, _ip_h(req)))
    return dh

LEVELS = [(0, 1), (100, 2), (300, 3), (800, 4), (2000, 5), (5000, 6)]

def level_of(earned: int):
    lv, nxt = 1, None
    for i, (th, l) in enumerate(LEVELS):
        if earned >= th:
            lv = l
            nxt = LEVELS[i + 1][0] if i + 1 < len(LEVELS) else None
    return {"lv": lv, "earned": earned, "next": nxt}

# ---------------- 页面 ----------------
@router.get("/me")
def p_me():
    return _page("me.html", "/me", extra={"title": "我的 · 旅韩助手", "description": "我的旅行币积分、卡券、帖子与常用工具。"})

@router.get("/deals")
def p_deals():
    return _page("deals.html", "/deals", extra={"title": "购物优惠合集｜免税店、药妆、退税与韩国购物季 · 旅韩助手",
                                                 "description": "汇总官方公开的韩国购物优惠：Korea Grand Sale、免税店会员活动、退税要点与大促提醒，每条注明来源。"})

@router.get("/festival")
def p_festival():
    return _page("festival.html", "/festival", extra={"title": "韩国购物节｜Korea Grand Sale 冬季购物季 · 旅韩助手",
                                                       "description": "Korea Grand Sale 冬季购物季（2026-12-23 至 2027-02-13）：官方活动、免税店、药妆与退税入口，每条注明来源。"})

@router.get("/invite")
def p_invite():
    return _page("invite.html", "/invite", extra={"title": "邀请有奖 · 旅韩助手",
                                                   "description": "邀请同行一起用旅韩助手，好友完成代订或接送机订单后双方都可获得站内抵用券。"})

@router.get("/opening")
def p_opening():
    return _page("opening.html", "/opening", extra={"title": "开业活动 · 旅韩助手",
                                                     "description": "旅韩助手开业活动：邀请有奖、电话卡、到店优惠和商家入驻免费。规则以本页和店家现场说明为准。"})

# ---------------- 我的 ----------------
@router.get("/api/me/summary")
def api_me_summary(req: Request):
    with db() as conn:
        u = current_user(conn, req)
        if not u:
            from premium_promo import public_state as premium_public
            return {"user": None, "premium_promo": premium_public()}
        _touch_device(conn, u["id"], req)
        from points import user_points_summary
        pts = user_points_summary(conn, u["id"])
        r = q(conn, """SELECT bio,
                         (SELECT COALESCE(sum(points),0) FROM c_points_ledger WHERE user_id=%s AND points>0) AS earned,
                         (SELECT count(*) FROM c_posts WHERE user_id=%s AND NOT deleted) AS posts
                       FROM c_users WHERE id=%s""", (u["id"], u["id"], u["id"]), one=True)
        from retention import notif_unread
        nun = notif_unread(conn, u["id"])
        unread = q(conn, "SELECT count(*) AS n FROM c_messages WHERE recipient_id=%s AND read_at IS NULL AND NOT deleted",
                   (u["id"],), one=True)["n"]
        from merch import consult_unread
        cun = consult_unread(conn, u["id"])
    from community import TIER_NAMES
    from premium_promo import promo_fields, public_state as premium_public
    pu = promo_fields(u)
    disp = 3 if u.get("merchant") else u["tier"]
    return {"user": {"id": u["id"], "member_no": u.get("member_no") or u["id"], "nickname": u["nickname"],
                     "bio": r["bio"] or "", "has_avatar": bool(u.get("has_avatar")), "joined": _ts(u["created_at"]),
                     "level": level_of(int(r["earned"])), "points": pts["balance"], "points_name": pts["name"],
                     "coupons": pts["coupon_available"], "posts": int(r["posts"]), "notif_unread": nun, "msg_unread": int(unread),
                     "consult_unread": cun,
                     "tier": u["tier"], "display_tier": disp, "tier_name": TIER_NAMES.get(disp, ""),
                     "promo_premium": pu["promo_premium"], "promo_premium_until": pu["promo_premium_until"],
                     "promo_notice": pu["promo_notice"]},
            "premium_promo": premium_public()}

BAD_NICK = re.compile(r"管理员|官方|admin|旅韩小助手", re.I)

@router.post("/api/me/profile")
async def api_me_profile(req: Request):
    csrf(req)
    d = await _json(req)
    with db() as conn:
        u = need_user(conn, req)
        limit("prof:" + str(u["id"]), 20, 3600, "修改太频繁，请稍后再试")
        nick = clean_text(d.get("nickname"), 16, "昵称", 2)
        if BAD_NICK.search(nick):
            raise HTTPException(400, "昵称不能包含“管理员/官方/旅韩小助手”")
        bio = (str(d.get("bio") or "")).replace("\n", " ").strip()
        if len(bio) > 40:
            raise HTTPException(400, "简介最多 40 个字")
        from contact_guard import guard_text, guard_medical
        guard_text(conn, u["id"], "profile", nick, bio)
        guard_medical(bio)
        q(conn, "UPDATE c_users SET nickname=%s, bio=%s WHERE id=%s", (nick, bio or None, u["id"]))
    return {"ok": True, "nickname": nick, "bio": bio}

@router.post("/api/me/feedback")
async def api_feedback(req: Request):
    csrf(req)
    limit("fb:" + ip_of(req), 5, 3600, "反馈太频繁，请稍后再试")
    d = await _json(req)
    body = clean_text(d.get("body"), 500, "反馈内容", 4)
    page = str(d.get("page") or "")[:80]
    with db() as conn:
        u = current_user(conn, req)
        q(conn, "INSERT INTO c_feedback(user_id,body,page,ip_hash) VALUES (%s,%s,%s,%s)",
          (u["id"] if u else None, body, page, _ip_h(req)))
    return {"ok": True}

# ---------------- 开屏广告 ----------------
FREQS = {"daily": "每人每天 1 次", "session": "每次打开 1 次", "always": "每次进入首页"}

def _splash_live(r):
    if not r or not r["enabled"] or not r["has_img"]:
        return False
    today = datetime.datetime.now(KST).date()
    if r["starts_on"] and today < r["starts_on"]:
        return False
    if r["ends_on"] and today > r["ends_on"]:
        return False
    return True

@router.get("/api/splash")
def api_splash():
    with db() as conn:
        r = q(conn, "SELECT enabled,(image IS NOT NULL) AS has_img,link,title,freq,starts_on,ends_on,show_label,version FROM c_splash WHERE id=1", one=True)
    if not _splash_live(r):
        return {"on": False}
    return {"on": True, "v": r["version"], "link": r["link"], "title": r["title"], "freq": r["freq"], "label": r["show_label"],
            "img": "/api/splash/img?v=%d" % r["version"]}

@router.get("/api/splash/img")
def api_splash_img(v: int = 0):
    with db() as conn:
        r = q(conn, "SELECT image FROM c_splash WHERE id=1", one=True)
    if not r or r["image"] is None:
        raise HTTPException(404, "没有图片")
    return Response(bytes(r["image"]), media_type="image/jpeg", headers={"Cache-Control": "public, max-age=604800"})

@router.post("/api/splash/ev")
async def api_splash_ev(req: Request):
    d = await _json(req)
    col = {"show": "shows", "click": "clicks", "skip": "skips"}.get(str(d.get("e")))
    if not col:
        raise HTTPException(400, "参数错误")
    try:
        limit("spl:" + col + ":" + ip_of(req), 30, 3600)
    except HTTPException:
        return {"ok": True}
    with db() as conn:
        q(conn, f"UPDATE c_splash SET {col}={col}+1 WHERE id=1")
    return {"ok": True}

def _splash_img(raw: bytes) -> bytes:
    if len(raw) > 8 * 1024 * 1024:
        raise HTTPException(413, "图片不能超过 8MB")
    im = _open_image(raw, POST_IMG_FMTS, "图片无法识别，请换 JPG/PNG/WebP")
    im = ImageOps.exif_transpose(im)
    if im.mode != "RGB":
        bg = Image.new("RGB", im.size, (255, 255, 255))
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA"); bg.paste(im, mask=im.split()[-1])
        else:
            bg.paste(im.convert("RGB"))
        im = bg
    im.thumbnail((1080, 1920))
    b = io.BytesIO(); im.save(b, "JPEG", quality=84, optimize=True, progressive=True)
    return b.getvalue()

def _date(s):
    s = (s or "").strip()
    if not s:
        return None
    try:
        return datetime.date.fromisoformat(s)
    except ValueError:
        raise HTTPException(400, "日期格式应为 YYYY-MM-DD")

@router.get("/api/admin/splash")
def api_admin_splash(req: Request):
    with db() as conn:
        need_admin(conn, req)
        r = q(conn, """SELECT enabled,(image IS NOT NULL) AS has_img,octet_length(image) AS size,link,title,freq,starts_on,ends_on,
                              show_label,version,shows,clicks,skips,updated_at FROM c_splash WHERE id=1""", one=True)
    if not r:
        return {"splash": None, "freqs": FREQS}
    o = dict(r)
    o["starts_on"] = r["starts_on"].isoformat() if r["starts_on"] else ""
    o["ends_on"] = r["ends_on"].isoformat() if r["ends_on"] else ""
    o["updated_at"] = _ts(r["updated_at"])
    o["img"] = "/api/splash/img?v=%d" % r["version"] if r["has_img"] else ""
    o["live"] = _splash_live(r)
    return {"splash": o, "freqs": FREQS}

@router.post("/api/admin/splash")
async def api_admin_splash_save(req: Request, link: str = Form(""), title: str = Form(""), freq: str = Form("daily"),
                                starts_on: str = Form(""), ends_on: str = Form(""), enabled: str = Form(""),
                                show_label: str = Form("1"), image: UploadFile | None = File(None)):
    csrf(req)
    with db() as conn:
        need_admin(conn, req)
    link = link.strip()
    if link and (not link.startswith("/") or link.startswith("//") or len(link) > 200 or re.search(r"[\s<>\"']", link)):
        raise HTTPException(400, "跳转只能是站内页面，例如 /deals")
    if freq not in FREQS:
        raise HTTPException(400, "展示频率不对")
    s, e = _date(starts_on), _date(ends_on)
    if s and e and e < s:
        raise HTTPException(400, "结束日期不能早于开始日期")
    data = None
    if image is not None and image.filename:
        data = _splash_img(await image.read(8 * 1024 * 1024 + 1))
    with db() as conn:
        need_admin(conn, req)
        q(conn, "INSERT INTO c_splash(id) VALUES (1) ON CONFLICT DO NOTHING")
        if data is not None:
            q(conn, "UPDATE c_splash SET image=%s, version=version+1, shows=0, clicks=0, skips=0 WHERE id=1", (data,))
        r = q(conn, "SELECT image IS NOT NULL AS has FROM c_splash WHERE id=1", one=True)
        on = enabled in ("1", "true", "on")
        if on and not r["has"]:
            raise HTTPException(400, "请先上传广告图片再启用")
        q(conn, """UPDATE c_splash SET link=%s,title=%s,freq=%s,starts_on=%s,ends_on=%s,enabled=%s,show_label=%s,updated_at=now(),
                   version=CASE WHEN freq<>%s OR link<>%s THEN version+1 ELSE version END WHERE id=1""",
          (link, title.strip()[:40], freq, s, e, on, show_label in ("1", "true", "on"), freq, link))
    return {"ok": True}

# ---------------- 邀请有奖 ----------------
# 新档位用新 kind，避免与旧规则已发的 ref_inviter_15/40/80 冲突；旧券不收回。
REF_TIERS = [(1, "ref_inviter_10", 1000, "邀请奖励抵用券 ¥10（代订/接送机可用）"),
             (3, "ref_inviter_p15", 1500, "邀请奖励抵用券 ¥15（代订/接送机可用）"),
             (5, "ref_inviter_p25", 2500, "邀请奖励抵用券 ¥25（代订/接送机可用）")]
OLD_INVITER_KINDS = ("ref_inviter_15", "ref_inviter_40", "ref_inviter_80")
INVITEE_KIND, INVITEE_CENTS, INVITEE_TITLE = "ref_invitee_10", 1000, "新客代订抵用券 ¥10（满80可用，30天有效）"
SCOPE = "用于旅韩助手站内门店代订/接送机服务费抵扣（服务陆续上线）；每单限 1 张，不可折现、不可转让、不找零，过期作废。"
COUPON_DAYS = 60
INVITEE_COUPON_DAYS = 30
REFUND_DAYS = 7
MONTHLY_VALID_CAP = 10
INVITER_PROGRAM_CAP_CENTS = 5000
QUALIFYING_ORDER_KINDS = ("chicken", "booking", "airport", "transfer")
CODE_ABC = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
REF_TIERS_PUBLIC = [{"need": 1, "amount": 10, "label": "¥10"},
                    {"need": 3, "amount": 15, "label": "+¥15"},
                    {"need": 5, "amount": 25, "label": "+¥25"}]
REF_REWARDS_PUBLIC = {"invitee": 10, "invitee_min": 80, "invitee_days": INVITEE_COUPON_DAYS,
                      "inviter_total": 50, "monthly_cap": MONTHLY_VALID_CAP, "refund_days": REFUND_DAYS}
REF_QUALIFY_PUBLIC = {
    "need_phone": True,
    "phone_otp_live": False,
    "order": "admin_confirmed_delivered_chicken",
    "refund_days": REFUND_DAYS,
    "order_note": "站内暂无独立的门店代订/接送机订单完成状态，现用后台将代点订单标为已送达作为可核实条件；手机验证码尚未上线，以账号已填写唯一手机号为准（同一手机号只计一次）。退款期按 7 天计。",
}

def _cfg(conn):
    return q(conn, "SELECT * FROM c_ref_config WHERE id=1", one=True)

def _active(c):
    now = datetime.datetime.now(UTC)
    return bool(c and c["enabled"] and c["starts_at"] <= now <= c["ends_at"])

def _issued_total(conn):
    return int(q(conn, "SELECT COALESCE(sum(amount_cents),0) AS s FROM c_coupons WHERE kind LIKE 'ref_%%' AND status<>'revoked'", one=True)["s"])

def _user_ref_total(conn, uid):
    return int(q(conn, "SELECT COALESCE(sum(amount_cents),0) AS s FROM c_coupons WHERE user_id=%s AND kind LIKE 'ref_inviter_%%' AND status<>'revoked'",
                 (uid,), one=True)["s"])

def _issue(conn, c, uid, kind, cents, title, staff, days=None):
    if _issued_total(conn) + cents > c["total_cap_cents"]:
        return False
    exp = datetime.datetime.now(UTC) + datetime.timedelta(days=COUPON_DAYS if days is None else days)
    r = q(conn, """INSERT INTO c_coupons(user_id,kind,title,amount_cents,status,scope_note,staff_note,expires_at)
                   VALUES (%s,%s,%s,%s,'available',%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
          (uid, kind, title, cents, SCOPE, staff, exp), one=True)
    return bool(r)

def _has_old_inviter_coupons(conn, uid):
    return bool(q(conn, """SELECT 1 AS x FROM c_coupons WHERE user_id=%s AND kind = ANY(%s) AND status<>'revoked'""",
                    (uid, list(OLD_INVITER_KINDS)), one=True))

def _reward(conn, inv):
    """有效邀请后发券（总额度、单人上限都满足才发）。已有旧档位券的邀请人不再发新档位，旧券不收回。"""
    c = _cfg(conn)
    q(conn, "SELECT pg_advisory_xact_lock(424242)")
    _issue(conn, c, inv["invitee_id"], INVITEE_KIND, INVITEE_CENTS, INVITEE_TITLE,
           "邀请活动·新客券（邀请记录 #%d）" % inv["id"], days=INVITEE_COUPON_DAYS)
    if _has_old_inviter_coupons(conn, inv["inviter_id"]):
        return
    n = q(conn, "SELECT count(*) AS n FROM c_ref_invites WHERE inviter_id=%s AND status='valid'", (inv["inviter_id"],), one=True)["n"]
    cap = min(int(c["person_cap_cents"]), INVITER_PROGRAM_CAP_CENTS)
    for need, kind, cents, title in REF_TIERS:
        if n >= need and _user_ref_total(conn, inv["inviter_id"]) + cents <= cap:
            _issue(conn, c, inv["inviter_id"], kind, cents, title, "邀请活动·第 %d 位有效好友" % need, days=COUPON_DAYS)

def _user_phone(conn, uid):
    r = q(conn, "SELECT phone FROM c_users WHERE id=%s", (uid,), one=True)
    return (r["phone"] or "").strip() if r and r["phone"] else ""

def _same_phone(conn, uid_a, uid_b):
    pa, pb = _user_phone(conn, uid_a), _user_phone(conn, uid_b)
    return bool(pa and pb and pa == pb)

def _month_valid_count(conn, inviter_id):
    return int(q(conn, """SELECT count(*) AS n FROM c_ref_invites
                          WHERE inviter_id=%s AND status='valid'
                            AND validated_at IS NOT NULL
                            AND (validated_at AT TIME ZONE 'Asia/Seoul') >= date_trunc('month', timezone('Asia/Seoul', now()))
                            AND (validated_at AT TIME ZONE 'Asia/Seoul') < date_trunc('month', timezone('Asia/Seoul', now())) + interval '1 month'""",
                 (inviter_id,), one=True)["n"])

def _qualifying_order(conn, uid):
    """现有最接近的可核实完成订单：后台将代点订单标为已送达。尚无独立的门店代订/接送机完成状态。"""
    try:
        return q(conn, """SELECT id, updated_at FROM c_chicken_orders
                          WHERE user_id=%s AND status='delivered'
                          ORDER BY updated_at ASC, id ASC LIMIT 1""", (uid,), one=True)
    except Exception:
        return None

def _maybe_mark_first_use(conn, inv):
    kind = inv.get("first_use_kind") or ""
    if inv.get("first_use_at") is not None and kind in QUALIFYING_ORDER_KINDS:
        return
    order = _qualifying_order(conn, inv["invitee_id"])
    if not order:
        return
    q(conn, """UPDATE c_ref_invites SET first_use_at=%s, first_use_kind='chicken'
               WHERE id=%s AND (first_use_at IS NULL OR COALESCE(first_use_kind,'') <> ALL(%s))""",
      (order["updated_at"], inv["id"], list(QUALIFYING_ORDER_KINDS)))

def settle_invitee(conn, uid):
    """好友满足新规则且过退款期后，把 pending 标为 valid 并发券。不改 already valid/invalid/excluded，不收回已发券。"""
    inv = q(conn, "SELECT * FROM c_ref_invites WHERE invitee_id=%s FOR UPDATE", (uid,), one=True)
    if not inv:
        return None
    if inv["status"] not in ("pending", "frozen"):
        return inv["status"]
    _maybe_mark_first_use(conn, inv)
    inv = q(conn, "SELECT * FROM c_ref_invites WHERE id=%s", (inv["id"],), one=True)
    if inv["status"] == "frozen":
        return "frozen"
    if _same_phone(conn, inv["inviter_id"], uid):
        q(conn, "UPDATE c_ref_invites SET status='excluded', reason='与邀请人同一手机号，不计入' WHERE id=%s AND status='pending'",
          (inv["id"],))
        return "excluded"
    if not _user_phone(conn, uid):
        return inv["status"]
    if inv["first_use_at"] is None or (inv.get("first_use_kind") or "") not in QUALIFYING_ORDER_KINDS:
        return inv["status"]
    ready_at = inv["first_use_at"]
    if ready_at.tzinfo is None:
        ready_at = ready_at.replace(tzinfo=UTC)
    if datetime.datetime.now(UTC) < ready_at + datetime.timedelta(days=REFUND_DAYS):
        q(conn, "UPDATE c_ref_invites SET reason='待过退款期（完成后 7 天）' WHERE id=%s AND status='pending'", (inv["id"],))
        return "pending"
    if not _active(_cfg(conn)):
        return inv["status"]
    if _month_valid_count(conn, inv["inviter_id"]) >= MONTHLY_VALID_CAP:
        q(conn, "UPDATE c_ref_invites SET reason='本月有效邀请已达 10 人上限，下月再计' WHERE id=%s AND status='pending'", (inv["id"],))
        return "pending"
    q(conn, "UPDATE c_ref_invites SET status='valid', validated_at=now(), reason='' WHERE id=%s", (inv["id"],))
    inv = q(conn, "SELECT * FROM c_ref_invites WHERE id=%s", (inv["id"],), one=True)
    _reward(conn, inv)
    return "valid"

def settle_inviter_pending(conn, inviter_id):
    rows = q(conn, "SELECT invitee_id FROM c_ref_invites WHERE inviter_id=%s AND status='pending' ORDER BY id",
             (inviter_id,))
    for r in rows:
        settle_invitee(conn, r["invitee_id"])

def _invite_label(status, reason=""):
    if status == "pending" and "待过退款期" in (reason or ""):
        return "待过退款期"
    if status == "pending" and "本月有效邀请已达" in (reason or ""):
        return "待下月计入"
    label = {"pending": "待完成订单", "valid": "有效", "frozen": "复核中", "excluded": "不计入", "invalid": "无效"}
    return label.get(status, status)

def _code(conn, uid):
    r = q(conn, "SELECT invite_code FROM c_users WHERE id=%s", (uid,), one=True)
    if r and r["invite_code"]:
        return r["invite_code"]
    for _ in range(20):
        code = "".join(secrets.choice(CODE_ABC) for _ in range(6))
        try:
            q(conn, "UPDATE c_users SET invite_code=%s WHERE id=%s AND invite_code IS NULL", (code, uid))
            r = q(conn, "SELECT invite_code FROM c_users WHERE id=%s", (uid,), one=True)
            if r["invite_code"]:
                return r["invite_code"]
        except Exception:
            conn.rollback()
    raise HTTPException(500, "生成邀请码失败，请重试")

def _mask(nick):
    nick = nick or ""
    return (nick[:1] + "**") if nick else "**"

def _bind(conn, req, u, code):
    """把新用户绑定到邀请人。返回状态说明（不抛错，避免影响正常使用）。"""
    code = (code or "").strip().upper()
    if not re.fullmatch(r"[%s]{6}" % CODE_ABC, code):
        return "bad_code"
    c = _cfg(conn)
    if not _active(c):
        return "inactive"
    if q(conn, "SELECT 1 AS x FROM c_ref_invites WHERE invitee_id=%s", (u["id"],), one=True):
        return "already"
    inviter = q(conn, "SELECT id,is_banned FROM c_users WHERE invite_code=%s", (code,), one=True)
    if not inviter or inviter["is_banned"]:
        return "bad_code"
    if inviter["id"] == u["id"]:
        return "self"
    if u["created_at"] < datetime.datetime.now(UTC) - datetime.timedelta(hours=48) or u["created_at"] < c["starts_at"]:
        return "not_new"
    dh, ih = _touch_device(conn, u["id"], req), _ip_h(req)
    status, reason, flags = "pending", "", []
    if _same_phone(conn, inviter["id"], u["id"]):
        status, reason = "excluded", "与邀请人同一手机号，不计入"
    elif dh and q(conn, "SELECT 1 AS x FROM c_ref_devices WHERE user_id=%s AND dev_hash=%s", (inviter["id"], dh), one=True):
        status, reason = "excluded", "与邀请人同一设备，不计入"
    elif dh and q(conn, """SELECT 1 AS x FROM c_ref_invites WHERE dev_hash=%s AND invitee_id<>%s""", (dh, u["id"]), one=True):
        status, reason = "excluded", "该设备已被其他邀请使用，不计入"
    else:
        if q(conn, "SELECT 1 AS x FROM c_ref_devices WHERE user_id=%s AND ip_hash=%s", (inviter["id"], ih), one=True):
            flags.append("与邀请人同网络")
        recent = q(conn, "SELECT count(*) AS n FROM c_ref_invites WHERE inviter_id=%s AND created_at>now()-interval '1 hour'",
                   (inviter["id"],), one=True)["n"]
        same_ip = q(conn, "SELECT count(*) AS n FROM c_ref_invites WHERE ip_hash=%s AND created_at>now()-interval '24 hours'",
                    (ih,), one=True)["n"]
        if recent >= 2:
            status, reason = "frozen", "1 小时内 ≥3 人，冻结待复核"
        elif same_ip >= 2:
            status, reason = "frozen", "同一网络 24 小时内批量注册，冻结待复核"
    q(conn, """INSERT INTO c_ref_invites(inviter_id,invitee_id,status,reason,flags,dev_hash,ip_hash)
               VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (invitee_id) DO NOTHING""",
      (inviter["id"], u["id"], status, reason, "、".join(flags), dh, ih))
    return status

@router.get("/api/ref/me")
def api_ref_me(req: Request):
    with db() as conn:
        c = _cfg(conn)
        def _prog():
            return {"active": _active(c), "ends": _ts(c["ends_at"])[:10], "starts": _ts(c["starts_at"])[:10],
                    "budget_left": max(0, c["total_cap_cents"] - _issued_total(conn)) > 0}
        u = current_user(conn, req)
        if not u:
            return {"user": None, "program": _prog(), "tiers": REF_TIERS_PUBLIC,
                    "rewards": REF_REWARDS_PUBLIC, "qualify": REF_QUALIFY_PUBLIC}
        _touch_device(conn, u["id"], req)
        settle_invitee(conn, u["id"])
        settle_inviter_pending(conn, u["id"])
        prog = _prog()
        code = _code(conn, u["id"])
        rows = q(conn, """SELECT i.status,i.reason,i.created_at,i.first_use_at,u.nickname FROM c_ref_invites i JOIN c_users u ON u.id=i.invitee_id
                          WHERE i.inviter_id=%s ORDER BY i.id DESC LIMIT 50""", (u["id"],))
        valid = sum(1 for r in rows if r["status"] == "valid")
        cps = q(conn, """SELECT kind,title,amount_cents,status,expires_at FROM c_coupons WHERE user_id=%s AND kind LIKE 'ref_%%'
                         ORDER BY id""", (u["id"],))
        mine = q(conn, "SELECT status,reason FROM c_ref_invites WHERE invitee_id=%s", (u["id"],), one=True)
    return {"user": {"id": u["id"]}, "program": prog, "code": code, "link": "/invite?inv=" + code, "valid": valid,
            "tiers": REF_TIERS_PUBLIC, "rewards": REF_REWARDS_PUBLIC, "qualify": REF_QUALIFY_PUBLIC,
            "invites": [{"name": _mask(r["nickname"]), "joined": _ts(r["created_at"])[:10], "status": r["status"],
                         "label": _invite_label(r["status"], r.get("reason") or "")} for r in rows],
            "coupons": [{"kind": r["kind"], "title": r["title"], "amount": r["amount_cents"] // 100, "status": r["status"],
                         "expires": _ts(r["expires_at"])[:10]} for r in cps],
            "invited_status": mine["status"] if mine else None,
            "invited_label": _invite_label(mine["status"], mine.get("reason") or "") if mine else None}

@router.post("/api/ref/bind")
async def api_ref_bind(req: Request):
    csrf(req)
    d = await _json(req)
    with db() as conn:
        if d.get("soft"):
            u = current_user(conn, req)
            if not u:                       # 每个页面的自动补绑：没登录就静默跳过，不报错
                return {"ok": True, "status": "guest"}
        else:
            u = need_user(conn, req)
        limit("refb:" + str(u["id"]), 30 if d.get("soft") else 10, 3600)
        st = _bind(conn, req, u, d.get("code"))
    return {"ok": True, "status": st}

@router.post("/api/ref/use")
async def api_ref_use(req: Request):
    """兼容旧客户端：查地铁 / 收藏优惠仍可上报，但不再算作有效邀请，也不发券。
    若好友已满足新规则（手机号 + 已完成代点/代订订单且过退款期），这里也会结算。"""
    csrf(req)
    d = await _json(req)
    kind = d.get("kind") if d.get("kind") in ("subway", "deal") else None
    if not kind:
        raise HTTPException(400, "参数错误")
    with db() as conn:
        u = current_user(conn, req)
        if not u:
            return {"ok": True, "status": "guest"}
        limit("refu:" + str(u["id"]), 30, 3600)
        if d.get("code"):
            _bind(conn, req, u, d.get("code"))
        st = settle_invitee(conn, u["id"])
        if st:
            return {"ok": True, "status": st, "counted": st == "valid"}
        return {"ok": True, "status": "none"}

# ---------------- 补录漏绑的邀请（有审计记录） ----------------
BACKFILL_WINDOW = (datetime.timedelta(seconds=6), datetime.timedelta(seconds=2))   # 日志时间前 6 秒 ~ 后 2 秒内创建的账号

def _audit(conn, job_key, target, code, inviter_id, invitee_id, outcome, detail, actor):
    q(conn, """INSERT INTO c_ref_backfill(job_key,target,inviter_code,inviter_id,invitee_id,outcome,detail,actor)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""", (job_key, target, code, inviter_id, invitee_id, outcome, detail[:300], actor))
    print("ref backfill", job_key or "manual", target, "inviter=%s" % code, "invitee=%s" % invitee_id, outcome, flush=True)

def backfill_invite(conn, code, invitee_id, evidence, actor="admin", job_key="", target=""):
    """补录一条被漏绑的邀请。规则与 _bind 完全一致（邀请有奖未开启 / 邀请码无效 / 自邀 / 已绑 / 账号超过 48 小时 /
    同一设备 / 设备已被其他邀请使用 都不补），通过后写入 pending 并留审计。返回 (outcome, detail)。"""
    code = (code or "").strip().upper()
    def done(outcome, detail, inviter_id=None):
        _audit(conn, job_key, target, code, inviter_id, invitee_id, outcome, detail, actor)
        return outcome, detail
    c = _cfg(conn)
    if not _active(c):
        return done("skipped", "邀请有奖未开启")
    inviter = q(conn, "SELECT id,is_banned FROM c_users WHERE invite_code=%s", (code,), one=True)
    if not inviter or inviter["is_banned"]:
        return done("skipped", "邀请码无效或邀请人已封禁")
    u = q(conn, "SELECT id,created_at,is_banned,is_bot FROM c_users WHERE id=%s", (invitee_id,), one=True) if invitee_id else None
    if not u:
        return done("skipped", "找不到被邀请账号", inviter["id"])
    if u["is_banned"] or u.get("is_bot"):
        return done("skipped", "被邀请账号已封禁或是系统账号", inviter["id"])
    if u["id"] == inviter["id"]:
        return done("skipped", "自己邀请自己", inviter["id"])
    if q(conn, "SELECT 1 AS x FROM c_ref_invites WHERE invitee_id=%s", (u["id"],), one=True):
        return done("skipped", "该账号已有邀请记录", inviter["id"])
    if u["created_at"] < datetime.datetime.now(UTC) - datetime.timedelta(hours=48) or u["created_at"] < c["starts_at"]:
        return done("skipped", "账号创建已超过 48 小时", inviter["id"])
    devs = [r["dev_hash"] for r in q(conn, "SELECT dev_hash FROM c_ref_devices WHERE user_id=%s", (u["id"],))]
    if devs:
        if q(conn, "SELECT 1 AS x FROM c_ref_devices WHERE user_id=%s AND dev_hash = ANY(%s)", (inviter["id"], devs), one=True):
            return done("skipped", "与邀请人同一设备", inviter["id"])
        if q(conn, "SELECT 1 AS x FROM c_ref_invites WHERE dev_hash = ANY(%s) AND invitee_id<>%s", (devs, u["id"]), one=True):
            return done("skipped", "该设备已被其他邀请使用", inviter["id"])
    q(conn, """INSERT INTO c_ref_invites(inviter_id,invitee_id,status,reason,flags,dev_hash,ip_hash)
               VALUES (%s,%s,'pending',%s,'管理员补录',%s,NULL) ON CONFLICT (invitee_id) DO NOTHING""",
      (inviter["id"], u["id"], ("补录：" + evidence)[:120], devs[0] if devs else None))
    return done("added", evidence, inviter["id"])

@router.post("/api/admin/referral/backfill")
async def api_admin_referral_backfill(req: Request):
    """管理员补录：填邀请码 + 被邀请人（会员编号 / 邮箱 / 手机）+ 依据。规则同自动绑定，留审计。"""
    csrf(req)
    d = await _json(req)
    with db() as conn:
        need_admin(conn, req)
        evidence = clean_text(d.get("evidence"), 100, "补录依据", 4)
        from promo import find_user_for_bind
        u = find_user_for_bind(conn, d.get("invitee"))
        out, detail = backfill_invite(conn, d.get("code"), u["id"], evidence, "admin")
    return {"ok": True, "outcome": out, "detail": detail}

@router.get("/api/admin/referral/backfill")
def api_admin_referral_backfill_list(req: Request):
    with db() as conn:
        need_admin(conn, req)
        rows = q(conn, """SELECT b.*, a.nickname AS inviter, a.member_no AS inviter_no, i.nickname AS invitee, i.member_no AS invitee_no
                          FROM c_ref_backfill b LEFT JOIN c_users a ON a.id=b.inviter_id LEFT JOIN c_users i ON i.id=b.invitee_id
                          ORDER BY b.id DESC LIMIT 200""")
    return {"items": [{"id": r["id"], "job": r["job_key"], "code": r["inviter_code"], "outcome": r["outcome"], "detail": r["detail"],
                       "actor": r["actor"], "time": _ts(r["created_at"]),
                       "inviter": ("#%s %s" % (r["inviter_no"] or r["inviter_id"], r["inviter"])) if r["inviter_id"] else "",
                       "invitee": ("#%s %s" % (r["invitee_no"] or r["invitee_id"], r["invitee"])) if r["invitee_id"] else ""} for r in rows]}

# ---------------- 后台：邀请奖励 / 意见反馈 ----------------
@router.get("/api/admin/referral")
def api_admin_referral(req: Request):
    with db() as conn:
        need_admin(conn, req)
        c = _cfg(conn)
        st = q(conn, """SELECT count(*) AS total, count(*) FILTER (WHERE status='valid') AS valid,
                               count(*) FILTER (WHERE status='frozen') AS frozen, count(*) FILTER (WHERE status='excluded') AS excluded
                        FROM c_ref_invites""", one=True)
        cp = q(conn, """SELECT count(*) AS issued, count(*) FILTER (WHERE status='used') AS used,
                               COALESCE(sum(amount_cents) FILTER (WHERE status<>'revoked'),0) AS cents
                        FROM c_coupons WHERE kind LIKE 'ref_%%'""", one=True)
        review = q(conn, """SELECT i.id,i.status,i.reason,i.flags,i.created_at,i.first_use_at,i.inviter_id,i.invitee_id,
                                   a.nickname AS inviter, b.nickname AS invitee, a.member_no AS inviter_no, b.member_no AS invitee_no
                            FROM c_ref_invites i JOIN c_users a ON a.id=i.inviter_id JOIN c_users b ON b.id=i.invitee_id
                            WHERE i.status IN ('frozen','excluded') OR i.flags<>'' ORDER BY (i.status='frozen') DESC, i.id DESC LIMIT 100""")
        top = q(conn, """SELECT i.inviter_id, u.nickname, u.member_no, count(*) FILTER (WHERE i.status='valid') AS valid, count(*) AS total,
                                (SELECT COALESCE(sum(amount_cents),0) FROM c_coupons c WHERE c.user_id=i.inviter_id AND c.kind LIKE 'ref_inviter_%%' AND c.status<>'revoked') AS cents
                         FROM c_ref_invites i JOIN c_users u ON u.id=i.inviter_id GROUP BY i.inviter_id,u.nickname,u.member_no
                         ORDER BY valid DESC, total DESC LIMIT 50""")
    return {"config": {"enabled": c["enabled"], "starts": _ts(c["starts_at"])[:10], "ends": _ts(c["ends_at"])[:10],
                       "total_cap": c["total_cap_cents"] // 100, "person_cap": c["person_cap_cents"] // 100, "active": _active(c)},
            "stats": {k: int(v) for k, v in st.items()}, "coupons": {"issued": int(cp["issued"]), "used": int(cp["used"]), "amount": int(cp["cents"]) // 100},
            "review": [{"id": r["id"], "status": r["status"], "reason": r["reason"], "flags": r["flags"], "time": _ts(r["created_at"]),
                        "used": bool(r["first_use_at"]), "inviter": "#%s %s" % (r["inviter_no"] or r["inviter_id"], r["inviter"]),
                        "invitee": "#%s %s" % (r["invitee_no"] or r["invitee_id"], r["invitee"])} for r in review],
            "top": [{"who": "#%s %s" % (r["member_no"] or r["inviter_id"], r["nickname"]), "valid": int(r["valid"]), "total": int(r["total"]),
                     "amount": int(r["cents"]) // 100} for r in top]}

@router.post("/api/admin/referral/config")
async def api_admin_referral_cfg(req: Request):
    csrf(req)
    d = await _json(req)
    with db() as conn:
        need_admin(conn, req)
        if "enabled" in d:
            q(conn, "UPDATE c_ref_config SET enabled=%s WHERE id=1", (bool(d["enabled"]),))
        if d.get("ends"):
            e = _date(d["ends"])
            q(conn, "UPDATE c_ref_config SET ends_at=%s WHERE id=1",
              (datetime.datetime.combine(e, datetime.time(23, 59, 59), KST),))
    return {"ok": True}

@router.post("/api/admin/referral/invite/{iid}")
async def api_admin_referral_invite(iid: int, req: Request):
    csrf(req)
    d = await _json(req)
    act = d.get("action")
    if act not in ("valid", "invalid"):
        raise HTTPException(400, "参数错误")
    with db() as conn:
        need_admin(conn, req)
        inv = q(conn, "SELECT * FROM c_ref_invites WHERE id=%s FOR UPDATE", (iid,), one=True)
        if not inv:
            raise HTTPException(404, "记录不存在")
        if act == "valid":
            if inv["first_use_at"] is None:
                q(conn, "UPDATE c_ref_invites SET status='pending', reason='人工放行，待完成订单', reviewed_at=now() WHERE id=%s", (iid,))
            else:
                q(conn, "UPDATE c_ref_invites SET status='valid', validated_at=COALESCE(validated_at,now()), reason='人工判为有效', reviewed_at=now() WHERE id=%s", (iid,))
                _reward(conn, inv)
        else:
            q(conn, "UPDATE c_ref_invites SET status='invalid', reason='人工判为无效', reviewed_at=now() WHERE id=%s", (iid,))
            # 追回：好友券（未使用）+ 邀请人超出档位的未使用券
            q(conn, "UPDATE c_coupons SET status='revoked' WHERE user_id=%s AND kind=%s AND status='available'", (inv["invitee_id"], INVITEE_KIND))
            n = q(conn, "SELECT count(*) AS n FROM c_ref_invites WHERE inviter_id=%s AND status='valid'", (inv["inviter_id"],), one=True)["n"]
            for need, kind, _c, _t in REF_TIERS:
                if n < need:
                    q(conn, "UPDATE c_coupons SET status='revoked' WHERE user_id=%s AND kind=%s AND status='available'", (inv["inviter_id"], kind))
    return {"ok": True}

@router.get("/api/admin/feedback")
def api_admin_feedback(req: Request):
    with db() as conn:
        need_admin(conn, req)
        rows = q(conn, """SELECT f.id,f.body,f.page,f.status,f.created_at,u.nickname,u.member_no FROM c_feedback f
                          LEFT JOIN c_users u ON u.id=f.user_id ORDER BY f.id DESC LIMIT 100""")
    return {"items": [{"id": r["id"], "body": r["body"], "page": r["page"], "status": r["status"], "time": _ts(r["created_at"]),
                       "who": ("#%s %s" % (r["member_no"], r["nickname"])) if r["nickname"] else "游客"} for r in rows]}

@router.post("/api/admin/feedback/{fid}")
async def api_admin_feedback_done(fid: int, req: Request):
    csrf(req)
    with db() as conn:
        need_admin(conn, req)
        q(conn, "UPDATE c_feedback SET status='done' WHERE id=%s", (fid,))
    return {"ok": True}
