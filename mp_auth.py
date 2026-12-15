"""小程序微信登录 + 绑定网站账号（feat/wx-login，未部署）。

流程：
1. 小程序 wx.login() 拿到 code → POST /api/mp/login {code, ref?}
   ref 是隐藏推荐：转发卡片 / 小程序码启动参数里的 {k: "pc"|"inv", v: 码}，只在新建账号时记录（见 apply_ref）。
   后端用 code2session 换 openid（AppSecret 只从环境变量 WX_MP_SECRET 读取，AppID 用 WX_MP_APPID，未设置时用小程序公开 AppID）。
2. 按 openid（有 unionid 时也按 unionid）找到账号；没有就新建一个「微信用户」账号（无手机号/邮箱、无可用密码）。
3. 签发和网站相同的会话（c_sessions，30 天），以 token 返回；小程序之后用 Authorization: Bearer <token> 访问。
4. 已有网站账号的用户：POST /api/mp/bind {account, password}，校验网站账号密码后把这个微信绑定到网站账号，
   小程序和网站从此是同一个账号（会员、旅行豆、预约等都看网站账号）。

   临时简单认证（免密码绑定）：网站已登录的用户在「我的」页生成一次性 6 位绑定码（10 分钟内有效、用过即失效），
   小程序在「登录与绑定」页输入绑定码即可绑定（POST /api/mp/bind {code}），不用输网站密码；绑定码只能绑定生成它的那个账号。
   原来的密码绑定（{account, password}）保留为备用入口。两种方式共用同一段绑定/合并逻辑（_do_bind）。

安全：
- 写接口只接受小程序来源（X-LH: 1 + Referer 为 servicewechat.com，若带 Origin 也须是 servicewechat.com），
  中间件白名单见 security.MP_ALLOWED_PATHS，这里再校验一次。
- 不在日志、响应里输出 openid / unionid / session_key / AppSecret。session_key 不保存。
- 登录、绑定都限流；绑定沿用网站登录的「账号或密码不对」统一提示。
"""
from __future__ import annotations

import datetime
import hashlib
import os
import re
import secrets

from fastapi import APIRouter, HTTPException, Request

router = APIRouter()

PUBLIC_APPID = "wx8945b6772e6cbe0c"          # 小程序 AppID（公开信息，不是密钥）
CODE2SESSION_URL = "https://api.weixin.qq.com/sns/jscode2session"
WX_PLACEHOLDER_PW = "disabled"               # 非 scrypt 格式，check_pw 恒失败：微信新建账号不能用密码登录

MIGRATE_MP_AUTH = """
CREATE TABLE IF NOT EXISTS c_wx_accounts (
  openid_hash TEXT PRIMARY KEY,
  unionid_hash TEXT,
  user_id BIGINT NOT NULL REFERENCES c_users(id) ON DELETE CASCADE,
  created_via_wx BOOLEAN NOT NULL DEFAULT TRUE,
  bound_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  last_login TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS c_wx_accounts_user_idx ON c_wx_accounts(user_id);
CREATE INDEX IF NOT EXISTS c_wx_accounts_union_idx ON c_wx_accounts(unionid_hash) WHERE unionid_hash IS NOT NULL;
-- 哪个小程序的 openid（旅韩助手 / 点亮首尔）；同一网站账号可同时绑两个小程序各一个微信身份
ALTER TABLE c_wx_accounts ADD COLUMN IF NOT EXISTS app TEXT NOT NULL DEFAULT 'lvhan';
ALTER TABLE c_users ADD COLUMN IF NOT EXISTS wx_only BOOLEAN NOT NULL DEFAULT FALSE;
CREATE TABLE IF NOT EXISTS c_mp_bind_codes (
  code_hash TEXT PRIMARY KEY,
  user_id BIGINT NOT NULL REFERENCES c_users(id) ON DELETE CASCADE,
  expires_at TIMESTAMPTZ NOT NULL,
  used_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS c_mp_bind_codes_user_idx ON c_mp_bind_codes(user_id);
-- 隐藏推荐：谁把这个用户带进来的（推荐人用户 id；推广码另记在 promoter_code，邀请奖励另记在 c_ref_invites）
ALTER TABLE c_users ADD COLUMN IF NOT EXISTS referred_by BIGINT REFERENCES c_users(id) ON DELETE SET NULL;
ALTER TABLE c_users ADD COLUMN IF NOT EXISTS ref_via TEXT;
ALTER TABLE c_users ADD COLUMN IF NOT EXISTS ref_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS c_users_referred_by_idx ON c_users(referred_by) WHERE referred_by IS NOT NULL;
"""

BIND_CODE_TTL_MIN = 10                       # 绑定码有效分钟数
_BIND_CODE_RE = re.compile(r"\d{6}")


# 同一公司主体下的多个小程序共用网站账号：旅韩助手（默认）+ 点亮首尔（独立小程序）。
# 点亮首尔的 AppID / AppSecret 只从环境变量 LIGHT_SEOUL_MP_APPID / LIGHT_SEOUL_MP_SECRET 读取；没配就不开放它的微信登录。
# 两个小程序绑在同一个微信开放平台账号下时，code2session 会返回同一个 unionid → 自动对应同一个网站账号。
MP_APPS = ("lvhan", "light_seoul")


def _appid(app: str = "lvhan") -> str:
    if app == "light_seoul":
        return (os.environ.get("LIGHT_SEOUL_MP_APPID") or "").strip()
    return (os.environ.get("WX_MP_APPID") or PUBLIC_APPID).strip()


def _secret(app: str = "lvhan") -> str:
    if app == "light_seoul":
        return (os.environ.get("LIGHT_SEOUL_MP_SECRET") or "").strip()
    return (os.environ.get("WX_MP_SECRET") or "").strip()


def wx_login_configured(app: str = "lvhan") -> bool:
    if app == "light_seoul":
        return bool(_appid("light_seoul") and _secret("light_seoul"))
    return bool((os.environ.get("WX_MP_SECRET") or "").strip())


def mp_app_of(req, d=None) -> str:
    """判断请求来自哪个小程序：请求体 / 查询参数 app=light_seoul，或 Referer 里的 AppID 是点亮首尔的 AppID。"""
    v = ""
    if isinstance(d, dict):
        v = str(d.get("app") or "")
    if not v:
        try:
            v = str(req.query_params.get("app") or "")
        except Exception:  # noqa: BLE001
            v = ""
    if v in MP_APPS:
        return v
    ls_id = _appid("light_seoul")
    ref = (req.headers.get("referer") or "") if hasattr(req, "headers") else ""
    m = re.match(r"^https://servicewechat\.com/([A-Za-z0-9_]+)/", ref)
    if ls_id and m and m.group(1) == ls_id:
        return "light_seoul"
    return "lvhan"


def _h(v: str) -> str:
    """openid / unionid 只存哈希（固定前缀，不随其他密钥轮换而失效），库里不出现原值。"""
    return hashlib.sha256(b"lvhan-wx-v1|" + (v or "").encode()).hexdigest()


def _code_h(code: str) -> str:
    """绑定码只存哈希；6 位数字只在网站「我的」页展示一次。"""
    return hashlib.sha256(b"lvhan-bindcode-v1|" + (code or "").encode()).hexdigest()


def _require_mp(req: Request):
    from security import mp_client_allowed
    h = {k.lower(): v for k, v in req.headers.items()}
    if not mp_client_allowed(req.url.path, h):
        raise HTTPException(403, "请在旅韩助手小程序内使用")


async def code2session(code: str, app: str = "lvhan") -> dict:
    """调用微信 code2session。只返回 openid / unionid，session_key 丢弃。测试里可 monkeypatch。"""
    import httpx
    params = {"appid": _appid(app), "secret": (os.environ.get("WX_MP_SECRET") or "").strip() if app == "lvhan" else _secret(app),
              "js_code": code, "grant_type": "authorization_code"}
    try:
        async with httpx.AsyncClient(timeout=8) as c:
            r = await c.get(CODE2SESSION_URL, params=params)
        d = r.json()
    except Exception as e:  # noqa: BLE001
        print("wx code2session error", type(e).__name__, flush=True)
        raise HTTPException(502, "微信登录暂时连不上，请稍后再试")
    if d.get("errcode"):
        print("wx code2session errcode", d.get("errcode"), flush=True)
        raise HTTPException(401, "微信登录已过期，请重新打开小程序再试")
    if not d.get("openid"):
        raise HTTPException(502, "微信登录暂时连不上，请稍后再试")
    return {"openid": d["openid"], "unionid": d.get("unionid") or ""}


def issue_token(conn, user_id) -> str:
    """签发与网站相同的会话（c_sessions），返回给小程序作为 Bearer token。"""
    from community import SESSION_DAYS, _th, q
    token = secrets.token_urlsafe(32)
    exp = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=SESSION_DAYS)
    q(conn, "INSERT INTO c_sessions(token_hash,user_id,is_admin,expires_at) VALUES (%s,%s,FALSE,%s)",
      (_th(token), user_id, exp))
    q(conn, "DELETE FROM c_sessions WHERE expires_at < now()")
    return token


def _share_ref(conn, uid):
    """这个用户转发小程序时静默带上的推荐参数：是推广员（c_promoters 绑定且启用）带推广码 pc，否则带个人邀请码 inv
    （和网站「邀请有奖」同一个 c_users.invite_code）。取不到就返回 None（分享照常，只是不带码），不影响登录。
    全程用 SAVEPOINT，出错只回滚这一小段，不会回滚登录本身。"""
    from community import q
    q(conn, "SAVEPOINT mp_share_ref")
    try:
        p = q(conn, "SELECT code FROM c_promoters WHERE user_id=%s AND active", (uid,), one=True)
        if p and p.get("code"):
            q(conn, "RELEASE SAVEPOINT mp_share_ref")
            return {"k": "pc", "v": p["code"]}
        r = q(conn, "SELECT invite_code FROM c_users WHERE id=%s", (uid,), one=True)
        code = r and r.get("invite_code")
        if not code:
            from me import CODE_ABC
            for _ in range(20):
                c = "".join(secrets.choice(CODE_ABC) for _ in range(6))
                if q(conn, "SELECT 1 AS x FROM c_users WHERE invite_code=%s", (c,), one=True):
                    continue
                q(conn, "UPDATE c_users SET invite_code=%s WHERE id=%s AND invite_code IS NULL", (c, uid))
                code = (q(conn, "SELECT invite_code FROM c_users WHERE id=%s", (uid,), one=True) or {}).get("invite_code")
                break
        q(conn, "RELEASE SAVEPOINT mp_share_ref")
        return {"k": "inv", "v": code} if code else None
    except Exception as e:  # noqa: BLE001
        q(conn, "ROLLBACK TO SAVEPOINT mp_share_ref")
        print("mp share_ref skipped", type(e).__name__, flush=True)
        return None


def _user_view(conn, uid):
    from community import q
    u = q(conn, """SELECT u.id, u.nickname, u.member_no, u.tier, u.wx_only,
                          (u.phone IS NOT NULL OR u.email IS NOT NULL) AS has_site_login
                   FROM c_users u WHERE u.id=%s""", (uid,), one=True)
    if not u:
        return None
    return {"id": u["id"], "nickname": u["nickname"], "member_no": u["member_no"], "tier": u["tier"],
            "bound_site": bool(u["has_site_login"]), "share_ref": _share_ref(conn, uid)}


# ---------------- 隐藏推荐 ----------------
# 只认启动参数里带来的码（转发卡片 path 上的 ?pc= / ?inv=，或小程序码 scene=pc%3DXXX）。
# 自己搜索进入的没有码，就没有推荐人：不补记、不猜。
_INV_RE = re.compile(r"[23456789ABCDEFGHJKMNPQRSTUVWXYZ]{6}")


def parse_ref(d) -> tuple | None:
    """从登录请求里取推荐码：{"ref": {"k": "pc"|"inv", "v": "..."}}。格式不对返回 None（忽略，不报错）。"""
    from community import norm_code
    r = d.get("ref") if isinstance(d, dict) else None
    if not isinstance(r, dict):
        return None
    k = str(r.get("k") or "")
    v = str(r.get("v") or "").strip().upper()[:16]
    if k == "pc" and norm_code(v):
        return ("pc", norm_code(v))
    if k == "inv" and _INV_RE.fullmatch(v):
        return ("inv", v)
    return None


def _has_referrer(conn, uid) -> bool:
    from community import q
    u = q(conn, "SELECT promoter_code, referred_by FROM c_users WHERE id=%s", (uid,), one=True)
    if u and (u.get("promoter_code") or u.get("referred_by")):
        return True
    return bool(q(conn, "SELECT 1 AS x FROM c_ref_invites WHERE invitee_id=%s", (uid,), one=True))


def apply_ref(conn, req, uid, ref) -> str:
    """把新建的微信账号 uid 记到推荐人名下。返回结果说明（测试用）；任何问题都只返回说明，不抛错、不影响登录。
    - 推广码 pc：必须是启用中的推广码 → c_users.promoter_code（佣金照网站推广码规则算）；推广员绑了用户的，referred_by 记该用户。
    - 邀请码 inv：必须是存在且未封禁的用户 → c_users.referred_by；同时按网站「邀请有奖」规则写 c_ref_invites（活动未开启时只记推荐人）。
    - 自己推荐自己不计；已有推荐人不覆盖。"""
    from community import q
    if not ref:
        return "none"
    kind, code = ref
    q(conn, "SAVEPOINT mp_ref")
    try:
        if _has_referrer(conn, uid):
            out = "already"
        elif kind == "pc":
            p = q(conn, "SELECT code, user_id FROM c_promoters WHERE code=%s AND active", (code,), one=True)
            if not p:
                out = "bad_code"
            elif p.get("user_id") and int(p["user_id"]) == int(uid):
                out = "self"
            else:
                q(conn, """UPDATE c_users SET promoter_code=%s, referred_by=%s, ref_via='mp_share_pc', ref_at=now()
                           WHERE id=%s AND promoter_code IS NULL AND referred_by IS NULL""", (p["code"], p.get("user_id"), uid))
                out = "promoter"
        else:
            inviter = q(conn, "SELECT id, is_banned FROM c_users WHERE invite_code=%s", (code,), one=True)
            if not inviter or inviter["is_banned"]:
                out = "bad_code"
            elif int(inviter["id"]) == int(uid):
                out = "self"
            else:
                q(conn, """UPDATE c_users SET referred_by=%s, ref_via='mp_share_inv', ref_at=now()
                           WHERE id=%s AND referred_by IS NULL""", (inviter["id"], uid))
                out = "invite"
                try:
                    from me import _bind
                    u = q(conn, "SELECT id, created_at FROM c_users WHERE id=%s", (uid,), one=True)
                    q(conn, "SAVEPOINT mp_ref_inv")
                    st = _bind(conn, req, u, code)
                    q(conn, "RELEASE SAVEPOINT mp_ref_inv")
                    out = "invite:" + str(st)
                except Exception as e:  # noqa: BLE001  邀请奖励记录失败不影响推荐人记录
                    q(conn, "ROLLBACK TO SAVEPOINT mp_ref_inv")
                    print("mp ref invite bind skipped", type(e).__name__, flush=True)
        q(conn, "RELEASE SAVEPOINT mp_ref")
        return out
    except Exception as e:  # noqa: BLE001
        q(conn, "ROLLBACK TO SAVEPOINT mp_ref")
        print("mp ref skipped", type(e).__name__, flush=True)
        return "error"


def inherit_ref(conn, from_uid, to_uid) -> str:
    """绑定网站账号时：网站账号还没有任何推荐人，而微信临时账号有，就把推荐关系带过去；网站账号已有推荐人则一律保留。
    推荐人就是网站账号自己（自己推荐自己）不带。返回结果说明；出错不影响绑定。"""
    from community import q
    q(conn, "SAVEPOINT mp_ref_inh")
    try:
        if _has_referrer(conn, to_uid):
            out = "kept"
        else:
            src = q(conn, "SELECT promoter_code, referred_by, ref_via FROM c_users WHERE id=%s", (from_uid,), one=True) or {}
            inv = q(conn, "SELECT id, inviter_id FROM c_ref_invites WHERE invitee_id=%s", (from_uid,), one=True)
            pc, rb = src.get("promoter_code"), src.get("referred_by")
            if pc:
                p = q(conn, "SELECT user_id FROM c_promoters WHERE code=%s", (pc,), one=True)
                if p and p.get("user_id") and int(p["user_id"]) == int(to_uid):
                    pc = None
            if rb and int(rb) == int(to_uid):
                rb = None
            if inv and int(inv["inviter_id"]) == int(to_uid):
                inv = None
            if not (pc or rb or inv):
                out = "none"
            else:
                q(conn, """UPDATE c_users SET promoter_code=%s, referred_by=%s, ref_via=%s, ref_at=now()
                           WHERE id=%s AND promoter_code IS NULL AND referred_by IS NULL""",
                  (pc, rb, (src.get("ref_via") or "mp_share") + "+bind", to_uid))
                if inv:
                    q(conn, "UPDATE c_ref_invites SET invitee_id=%s WHERE id=%s", (to_uid, inv["id"]))
                out = "inherited"
        q(conn, "RELEASE SAVEPOINT mp_ref_inh")
        return out
    except Exception as e:  # noqa: BLE001
        q(conn, "ROLLBACK TO SAVEPOINT mp_ref_inh")
        print("mp ref inherit skipped", type(e).__name__, flush=True)
        return "error"


def _new_wx_user(conn):
    from community import assign_member_no, q
    nick = "微信用户" + "".join(secrets.choice("23456789ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(4))
    row = q(conn, "INSERT INTO c_users(nickname,pw_hash,last_login,wx_only) VALUES (%s,%s,now(),TRUE) RETURNING id",
            (nick, WX_PLACEHOLDER_PW), one=True)
    assign_member_no(conn, row["id"])
    return row["id"]


@router.get("/api/mp/login/status")
def mp_login_status(req: Request):
    """小程序据此决定是否显示「微信登录」按钮；不暴露任何配置值。点亮首尔小程序带 ?app=light_seoul。"""
    return {"enabled": wx_login_configured(mp_app_of(req))}


@router.post("/api/mp/login")
async def mp_login(req: Request):
    from community import _json, csrf, db, ip_of, limit, q
    _require_mp(req)
    csrf(req)
    limit("mplogin:" + ip_of(req), 20, 600, "登录太频繁，请稍后再试")
    d = await _json(req)
    app = mp_app_of(req, d)
    if not wx_login_configured(app):
        raise HTTPException(503, "微信登录暂未开通")
    code = str(d.get("code") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_\-]{8,128}", code):
        raise HTTPException(400, "登录参数不正确，请重试")
    wx = await (code2session(code) if app == "lvhan" else code2session(code, app))
    oh = _h(wx["openid"])
    uh = _h(wx["unionid"]) if wx["unionid"] else None
    is_new = False
    with db() as conn:
        acc = q(conn, "SELECT a.user_id, u.is_banned FROM c_wx_accounts a JOIN c_users u ON u.id=a.user_id WHERE a.openid_hash=%s",
                (oh,), one=True)
        if not acc and uh:
            # 同一微信开放平台下的其他入口（以后网站微信登录）已建过账号：按 unionid 关联
            acc = q(conn, """SELECT a.user_id, u.is_banned FROM c_wx_accounts a JOIN c_users u ON u.id=a.user_id
                             WHERE a.unionid_hash=%s ORDER BY a.created_at LIMIT 1""", (uh,), one=True)
            if acc:
                q(conn, "INSERT INTO c_wx_accounts(openid_hash,unionid_hash,user_id,created_via_wx,app) VALUES (%s,%s,%s,FALSE,%s)",
                  (oh, uh, acc["user_id"], app))
        if acc and acc["is_banned"]:
            raise HTTPException(403, "该账号已被封禁")
        if acc:
            uid = acc["user_id"]
            q(conn, "UPDATE c_wx_accounts SET last_login=now(), unionid_hash=COALESCE(unionid_hash,%s) WHERE openid_hash=%s", (uh, oh))
            q(conn, "UPDATE c_users SET last_login=now() WHERE id=%s", (uid,))
        else:
            uid = _new_wx_user(conn)
            q(conn, "INSERT INTO c_wx_accounts(openid_hash,unionid_hash,user_id,last_login,app) VALUES (%s,%s,%s,now(),%s)", (oh, uh, uid, app))
            is_new = True
            # 隐藏推荐：只有新建账号才记；老用户再次登录不改已有推荐人
            apply_ref(conn, req, uid, parse_ref(d))
        token = issue_token(conn, uid)
        user = _user_view(conn, uid)
    return {"ok": True, "token": token, "is_new": is_new, "user": user}


@router.get("/api/mp/me")
def mp_me(req: Request):
    from community import current_user, db
    with db() as conn:
        u = current_user(conn, req)
        if not u:
            raise HTTPException(401, "请先登录")
        return {"ok": True, "user": _user_view(conn, u["id"])}


def _do_bind(conn, me, target_id):
    """把当前微信临时账号 me 绑定到网站账号 target_id（密码绑定与绑定码绑定共用）。
    调用方已校验过：me 是微信账号、target 是正常（未封禁、非系统）账号。"""
    from community import q
    rows = q(conn, "SELECT openid_hash, app FROM c_wx_accounts WHERE user_id=%s", (me["id"],))
    if not rows:
        raise HTTPException(400, "请先用微信登录")
    if target_id == me["id"]:
        return {"ok": True, "already": True, "user": _user_view(conn, me["id"])}
    # 只有「同一个小程序」里已绑了别的微信才算冲突；旅韩助手与点亮首尔各绑一个微信身份是允许的（两边互通）
    other = q(conn, "SELECT 1 AS x FROM c_wx_accounts WHERE user_id=%s AND openid_hash <> ALL(%s) AND app = ANY(%s) LIMIT 1",
              (target_id, [r["openid_hash"] for r in rows], list({r["app"] or "lvhan" for r in rows})), one=True)
    if other:
        raise HTTPException(409, "这个网站账号已绑定了另一个微信，请先在原微信里解除绑定")
    inherit_ref(conn, me["id"], target_id)   # 网站账号没有推荐人时，沿用微信临时账号的推荐人
    q(conn, "UPDATE c_wx_accounts SET user_id=%s, bound_at=now() WHERE user_id=%s", (target_id, me["id"]))
    # 原来的微信临时账号：退出所有会话（数据保留，不自动合并）
    q(conn, "DELETE FROM c_sessions WHERE user_id=%s", (me["id"],))
    q(conn, "UPDATE c_users SET last_login=now() WHERE id=%s", (target_id,))
    token = issue_token(conn, target_id)
    user = _user_view(conn, target_id)
    return {"ok": True, "token": token, "user": user}


@router.post("/api/me/mp-bind-code")
async def mp_bind_code_create(req: Request):
    """网站「我的」页：已登录的网站账号生成一次性 6 位绑定码（10 分钟有效；再次生成会让旧码失效）。"""
    from community import csrf, current_user, db, limit, q
    csrf(req)
    with db() as conn:
        me = current_user(conn, req)
        if not me:
            raise HTTPException(401, "请先登录旅韩助手网站")
        u = q(conn, "SELECT wx_only, is_bot FROM c_users WHERE id=%s", (me["id"],), one=True)
        if not u or u["wx_only"] or u["is_bot"] or not (me.get("phone") or me.get("email")):
            raise HTTPException(400, "这个账号是微信账号，不需要绑定；请用手机号或邮箱注册的网站账号生成绑定码")
        limit("mpbindcode-new:" + str(me["id"]), 10, 600, "生成太频繁，请稍后再试")
        q(conn, "DELETE FROM c_mp_bind_codes WHERE created_at < now() - interval '1 day'")
        # 旧码立刻失效
        q(conn, "UPDATE c_mp_bind_codes SET expires_at=now() WHERE user_id=%s AND used_at IS NULL AND expires_at>now()", (me["id"],))
        code = None
        for _ in range(20):
            c = "%06d" % secrets.randbelow(1000000)
            if not q(conn, "SELECT 1 AS x FROM c_mp_bind_codes WHERE code_hash=%s", (_code_h(c),), one=True):
                code = c
                break
        if not code:
            raise HTTPException(503, "暂时生成不了绑定码，请稍后再试")
        exp = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=BIND_CODE_TTL_MIN)
        q(conn, "INSERT INTO c_mp_bind_codes(code_hash,user_id,expires_at) VALUES (%s,%s,%s)", (_code_h(code), me["id"], exp))
    return {"ok": True, "code": code, "expires_in": BIND_CODE_TTL_MIN * 60}


@router.post("/api/mp/link-code")
async def mp_link_code_create(req: Request):
    """旅韩助手 / 点亮首尔两个小程序之间互通：任一边已登录（含纯微信账号）都可生成一次性 6 位互通码，
    在另一个小程序「登录与互通」里输入（POST /api/mp/bind {code}），两边就是同一个账号、同一份亮点。
    与网站绑定码共用 c_mp_bind_codes（10 分钟有效、用过即失效、再次生成旧码失效）。"""
    from community import csrf, current_user, db, limit, q
    csrf(req)
    with db() as conn:
        me = current_user(conn, req)
        if not me:
            raise HTTPException(401, "请先登录")
        u = q(conn, "SELECT is_bot, is_banned FROM c_users WHERE id=%s", (me["id"],), one=True)
        if not u or u["is_bot"] or u["is_banned"]:
            raise HTTPException(400, "这个账号不能生成互通码")
        limit("mpbindcode-new:" + str(me["id"]), 10, 600, "生成太频繁，请稍后再试")
        q(conn, "DELETE FROM c_mp_bind_codes WHERE created_at < now() - interval '1 day'")
        q(conn, "UPDATE c_mp_bind_codes SET expires_at=now() WHERE user_id=%s AND used_at IS NULL AND expires_at>now()", (me["id"],))
        code = None
        for _ in range(20):
            c = "%06d" % secrets.randbelow(1000000)
            if not q(conn, "SELECT 1 AS x FROM c_mp_bind_codes WHERE code_hash=%s", (_code_h(c),), one=True):
                code = c
                break
        if not code:
            raise HTTPException(503, "暂时生成不了互通码，请稍后再试")
        exp = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=BIND_CODE_TTL_MIN)
        q(conn, "INSERT INTO c_mp_bind_codes(code_hash,user_id,expires_at) VALUES (%s,%s,%s)", (_code_h(code), me["id"], exp))
    return {"ok": True, "code": code, "expires_in": BIND_CODE_TTL_MIN * 60}


@router.post("/api/mp/bind")
async def mp_bind(req: Request):
    """把当前微信绑定到已有网站账号。两种方式：
    - {code}：网站「我的」页生成的一次性 6 位绑定码（临时简单认证，不用密码）；
    - {account, password}：网站手机号/邮箱 + 密码（备用）。
    成功后返回网站账号的新 token。"""
    from community import (_json, check_pw, csrf, current_user, db, dummy_check, ip_of, limit,
                           parse_account, q)
    _require_mp(req)
    csrf(req)
    limit("mpbind:" + ip_of(req), 10, 600, "尝试太多，请十分钟后再试")
    d = await _json(req)
    if d.get("code") is not None:
        code = re.sub(r"\s+", "", str(d.get("code") or ""))[:12]
        if not _BIND_CODE_RE.fullmatch(code):
            raise HTTPException(400, "请输入 6 位数字绑定码")
        with db() as conn:
            me = current_user(conn, req)
            if not me:
                raise HTTPException(401, "请先用微信登录")
            # 每个微信账号 15 分钟内最多试 8 次（6 位码 + 10 分钟有效期，无法靠猜）
            limit("mpbindcode:" + str(me["id"]), 8, 900, "绑定码尝试次数太多，请 15 分钟后再试")
            row = q(conn, """SELECT c.user_id, c.used_at, c.expires_at <= now() AS expired, u.is_banned, u.is_bot
                             FROM c_mp_bind_codes c JOIN c_users u ON u.id=c.user_id
                             WHERE c.code_hash=%s""", (_code_h(code),), one=True)
            if not row:
                raise HTTPException(400, "绑定码不对，请检查后重新输入")
            if row["used_at"] is not None:
                raise HTTPException(400, "这个绑定码已经用过了，请回到网站「我的」页重新生成")
            if row["expired"]:
                raise HTTPException(400, "绑定码已过期，请回到网站「我的」页重新生成")
            if row["is_banned"]:
                raise HTTPException(403, "该账号已被封禁")
            if row["is_bot"]:
                raise HTTPException(400, "绑定码不对，请检查后重新输入")
            # 原子标记用过（并发时只有一个能成功）；之后的绑定失败会让整个事务回滚，绑定码仍可再用
            used = q(conn, "UPDATE c_mp_bind_codes SET used_at=now() WHERE code_hash=%s AND used_at IS NULL AND expires_at>now() RETURNING 1 AS x",
                     (_code_h(code),), one=True)
            if not used:
                raise HTTPException(400, "这个绑定码已经用过了，请回到网站「我的」页重新生成")
            return _do_bind(conn, me, row["user_id"])
    kind, acct = parse_account(str(d.get("account") or ""))
    pw = str(d.get("password") or "")[:256]
    limit("login-acct:" + acct, 8, 900, "这个账号尝试次数太多，请 15 分钟后再试")
    with db() as conn:
        me = current_user(conn, req)
        if not me:
            raise HTTPException(401, "请先用微信登录")
        rows = q(conn, "SELECT openid_hash FROM c_wx_accounts WHERE user_id=%s", (me["id"],))
        if not rows:
            raise HTTPException(400, "请先用微信登录")
        target = q(conn, f"SELECT id,pw_hash,is_banned,is_bot FROM c_users WHERE {kind}=%s", (acct,), one=True)
        if not target:
            dummy_check(pw)
            raise HTTPException(401, "账号或密码不对")
        if target.get("is_bot") or not check_pw(pw, target["pw_hash"]):
            raise HTTPException(401, "账号或密码不对")
        if target["is_banned"]:
            raise HTTPException(403, "该账号已被封禁")
        return _do_bind(conn, me, target["id"])


@router.post("/api/mp/logout")
def mp_logout(req: Request):
    from community import _th, bearer_token, csrf, db, q
    _require_mp(req)
    csrf(req)
    tok = bearer_token(req)
    if tok:
        with db() as conn:
            q(conn, "DELETE FROM c_sessions WHERE token_hash=%s", (_th(tok),))
    return {"ok": True}


@router.post("/api/mp/unbind")
def mp_unbind(req: Request):
    """解除微信与网站账号的绑定：删除该账号的微信关联和当前会话。之后微信再登录会新建一个微信账号。"""
    from community import _th, bearer_token, csrf, current_user, db, q
    _require_mp(req)
    csrf(req)
    with db() as conn:
        me = current_user(conn, req)
        if not me:
            raise HTTPException(401, "请先登录")
        u = q(conn, "SELECT wx_only FROM c_users WHERE id=%s", (me["id"],), one=True)
        if u and u["wx_only"]:
            raise HTTPException(400, "当前是微信账号，没有绑定网站账号")
        q(conn, "DELETE FROM c_wx_accounts WHERE user_id=%s", (me["id"],))
        tok = bearer_token(req)
        if tok:
            q(conn, "DELETE FROM c_sessions WHERE token_hash=%s", (_th(tok),))
    return {"ok": True}


@router.post("/api/mp/account/delete")
async def mp_account_delete(req: Request):
    """小程序内注销账号（彻底删除，与网站注销相同）。微信新建账号：确认「注销」即可；
    已绑定的网站账号：还需网站登录密码。"""
    from community import (_json, check_pw, csrf, current_user, db, delete_user_data, is_bot_uid,
                           limit, q)
    _require_mp(req)
    csrf(req)
    d = await _json(req)
    if str(d.get("confirm") or "") != "注销":
        raise HTTPException(400, "请确认“注销”")
    with db() as conn:
        me = current_user(conn, req)
        if not me:
            raise HTTPException(401, "请先登录")
        limit("del:" + str(me["id"]), 5, 3600, "尝试太多，请稍后再试")
        if is_bot_uid(conn, me["id"]):
            raise HTTPException(403, "系统账号不可注销")
        row = q(conn, "SELECT pw_hash, wx_only FROM c_users WHERE id=%s", (me["id"],), one=True)
        if not row["wx_only"] and not check_pw(str(d.get("password") or "")[:256], row["pw_hash"]):
            raise HTTPException(400, "网站登录密码不对")
        delete_user_data(conn, me["id"])
    return {"ok": True}
