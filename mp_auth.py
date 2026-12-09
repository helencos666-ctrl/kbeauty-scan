"""小程序微信登录 + 绑定网站账号（feat/wx-login，未部署）。

流程：
1. 小程序 wx.login() 拿到 code → POST /api/mp/login {code}
   后端用 code2session 换 openid（AppSecret 只从环境变量 WX_MP_SECRET 读取，AppID 用 WX_MP_APPID，未设置时用小程序公开 AppID）。
2. 按 openid（有 unionid 时也按 unionid）找到账号；没有就新建一个「微信用户」账号（无手机号/邮箱、无可用密码）。
3. 签发和网站相同的会话（c_sessions，30 天），以 token 返回；小程序之后用 Authorization: Bearer <token> 访问。
4. 已有网站账号的用户：POST /api/mp/bind {account, password}，校验网站账号密码后把这个微信绑定到网站账号，
   小程序和网站从此是同一个账号（会员、旅行豆、预约等都看网站账号）。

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
ALTER TABLE c_users ADD COLUMN IF NOT EXISTS wx_only BOOLEAN NOT NULL DEFAULT FALSE;
"""


def _appid() -> str:
    return (os.environ.get("WX_MP_APPID") or PUBLIC_APPID).strip()


def wx_login_configured() -> bool:
    return bool((os.environ.get("WX_MP_SECRET") or "").strip())


def _h(v: str) -> str:
    """openid / unionid 只存哈希（固定前缀，不随其他密钥轮换而失效），库里不出现原值。"""
    return hashlib.sha256(b"lvhan-wx-v1|" + (v or "").encode()).hexdigest()


def _require_mp(req: Request):
    from security import mp_client_allowed
    h = {k.lower(): v for k, v in req.headers.items()}
    if not mp_client_allowed(req.url.path, h):
        raise HTTPException(403, "请在旅韩助手小程序内使用")


async def code2session(code: str) -> dict:
    """调用微信 code2session。只返回 openid / unionid，session_key 丢弃。测试里可 monkeypatch。"""
    import httpx
    params = {"appid": _appid(), "secret": (os.environ.get("WX_MP_SECRET") or "").strip(),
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


def _user_view(conn, uid):
    from community import q
    u = q(conn, """SELECT u.id, u.nickname, u.member_no, u.tier, u.wx_only,
                          (u.phone IS NOT NULL OR u.email IS NOT NULL) AS has_site_login
                   FROM c_users u WHERE u.id=%s""", (uid,), one=True)
    if not u:
        return None
    return {"id": u["id"], "nickname": u["nickname"], "member_no": u["member_no"], "tier": u["tier"],
            "bound_site": bool(u["has_site_login"])}


def _new_wx_user(conn):
    from community import assign_member_no, q
    nick = "微信用户" + "".join(secrets.choice("23456789ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(4))
    row = q(conn, "INSERT INTO c_users(nickname,pw_hash,last_login,wx_only) VALUES (%s,%s,now(),TRUE) RETURNING id",
            (nick, WX_PLACEHOLDER_PW), one=True)
    assign_member_no(conn, row["id"])
    return row["id"]


@router.get("/api/mp/login/status")
def mp_login_status():
    """小程序据此决定是否显示「微信登录」按钮；不暴露任何配置值。"""
    return {"enabled": wx_login_configured()}


@router.post("/api/mp/login")
async def mp_login(req: Request):
    from community import _json, csrf, db, ip_of, limit, q
    _require_mp(req)
    csrf(req)
    limit("mplogin:" + ip_of(req), 20, 600, "登录太频繁，请稍后再试")
    if not wx_login_configured():
        raise HTTPException(503, "微信登录暂未开通")
    d = await _json(req)
    code = str(d.get("code") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_\-]{8,128}", code):
        raise HTTPException(400, "登录参数不正确，请重试")
    wx = await code2session(code)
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
                q(conn, "INSERT INTO c_wx_accounts(openid_hash,unionid_hash,user_id,created_via_wx) VALUES (%s,%s,%s,FALSE)",
                  (oh, uh, acc["user_id"]))
        if acc and acc["is_banned"]:
            raise HTTPException(403, "该账号已被封禁")
        if acc:
            uid = acc["user_id"]
            q(conn, "UPDATE c_wx_accounts SET last_login=now(), unionid_hash=COALESCE(unionid_hash,%s) WHERE openid_hash=%s", (uh, oh))
            q(conn, "UPDATE c_users SET last_login=now() WHERE id=%s", (uid,))
        else:
            uid = _new_wx_user(conn)
            q(conn, "INSERT INTO c_wx_accounts(openid_hash,unionid_hash,user_id,last_login) VALUES (%s,%s,%s,now())", (oh, uh, uid))
            is_new = True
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


@router.post("/api/mp/bind")
async def mp_bind(req: Request):
    """把当前微信绑定到已有网站账号（手机号/邮箱 + 密码）。成功后返回网站账号的新 token。"""
    from community import (_json, check_pw, csrf, current_user, db, dummy_check, ip_of, limit,
                           parse_account, q)
    _require_mp(req)
    csrf(req)
    limit("mpbind:" + ip_of(req), 10, 600, "尝试太多，请十分钟后再试")
    d = await _json(req)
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
        if target["id"] == me["id"]:
            return {"ok": True, "already": True, "user": _user_view(conn, me["id"])}
        other = q(conn, "SELECT 1 AS x FROM c_wx_accounts WHERE user_id=%s AND openid_hash <> ALL(%s) LIMIT 1",
                  (target["id"], [r["openid_hash"] for r in rows]), one=True)
        if other:
            raise HTTPException(409, "这个网站账号已绑定了另一个微信，请先在原微信里解除绑定")
        q(conn, "UPDATE c_wx_accounts SET user_id=%s, bound_at=now() WHERE user_id=%s", (target["id"], me["id"]))
        # 原来的微信临时账号：退出所有会话（数据保留，不自动合并）
        q(conn, "DELETE FROM c_sessions WHERE user_id=%s", (me["id"],))
        q(conn, "UPDATE c_users SET last_login=now() WHERE id=%s", (target["id"],))
        token = issue_token(conn, target["id"])
        user = _user_view(conn, target["id"])
    return {"ok": True, "token": token, "user": user}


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
