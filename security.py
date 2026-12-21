"""旅韩助手 · 安全加固（push17）
- 安全响应头：CSP（脚本用每次请求随机 nonce）、HSTS、nosniff、禁止被嵌入、Referrer-Policy、Permissions-Policy、COOP
- 经代理的 http 请求 301 跳转到 https
- 写操作同源校验（Origin / Referer 必须是本站），配合 X-LH 请求头双重防 CSRF
- 请求体流式限长（没有 Content-Length 的分块上传也会被截断）
- 统一取客户端 IP：只信任 Cloudflare 写入的 CF-Connecting-IP，其次是代理链最右侧地址
- 不读取、不记录任何密钥。
"""
import ipaddress, os, re, secrets
from urllib.parse import urlsplit

from starlette.requests import Request

HSTS = "max-age=31536000; includeSubDomains"
PERMISSIONS = ("camera=(self), microphone=(self), geolocation=(self), payment=(), usb=(), serial=(), "
               "magnetometer=(), gyroscope=(), accelerometer=(), midi=()")
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}


def csp(nonce: str = "") -> str:
    script = "'self'" + (f" 'nonce-{nonce}'" if nonce else "")
    return ("default-src 'self'; "
            f"script-src {script}; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; "
            "media-src 'self' data: blob:; "
            "font-src 'self' data:; "
            "connect-src 'self'; "
            "manifest-src 'self'; "
            "worker-src 'self'; "
            "frame-src 'none'; "
            "object-src 'none'; "
            "base-uri 'none'; "
            "form-action 'self'; "
            "frame-ancestors 'none'; "
            "upgrade-insecure-requests")


API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"

_SCRIPT_TAG = re.compile(r"<script\b(?![^>]*\bnonce=)", re.I)


def new_nonce() -> str:
    return secrets.token_urlsafe(18)


def add_nonce(html_text: str, nonce: str) -> str:
    """给页面里每个 <script> 标签加 nonce；内联脚本因此可以在不开 unsafe-inline 的情况下运行。"""
    return _SCRIPT_TAG.sub(f'<script nonce="{nonce}"', html_text)


# ---------------- 客户端 IP ----------------
def _valid_ip(s: str) -> str:
    s = (s or "").strip()
    if not s or len(s) > 64:
        return ""
    try:
        return str(ipaddress.ip_address(s))
    except ValueError:
        return ""


def client_ip(req: Request) -> str:
    """Render 前面是 Cloudflare：CF-Connecting-IP 由 Cloudflare 覆盖写入，客户端伪造无效。
    X-Forwarded-For 的第一个值可以被客户端伪造，所以只取最右侧（最后一跳代理加上的）地址。"""
    h = req.headers
    ip = _valid_ip(h.get("cf-connecting-ip"))
    if ip:
        return ip
    xff = [p.strip() for p in (h.get("x-forwarded-for") or "").split(",") if p.strip()]
    if xff:
        ip = _valid_ip(xff[-1])
        if ip:
            return ip
    return _valid_ip(req.client.host if req.client else "") or "unknown"


# ---------------- 同源校验 ----------------
def _host_only(netloc: str) -> str:
    return (netloc or "").strip().lower().rstrip(".")


def _allowed_hosts(h: dict) -> set:
    """本站自己的主机名：请求 Host / X-Forwarded-Host、PUBLIC_BASE_URL、正式域名和 Render 默认域名。"""
    out = {_host_only(h.get("host", "")), _host_only(h.get("x-forwarded-host", ""))}
    base = os.environ.get("PUBLIC_BASE_URL") or os.environ.get("SITE_URL") or ""
    if base:
        out.add(_host_only(urlsplit(base).netloc))
    out.update({"lvhanzhushou.com", "www.lvhanzhushou.com", "kbeauty-scan.onrender.com"})
    out.discard("")
    return out


MP_ALLOWED_PATHS = {
    "/api/card",            # 沟通卡 / 翻译页：文字翻译
    "/api/translate",       # 翻译
    "/api/back",            # 回译
    "/api/photo-translate", # 拍照翻译
    "/api/scan",            # 拍照识妆
    "/api/providers/apply", # 商家入驻（小程序表单提交）
    "/api/merchant/translate", # 商家入驻页：中文→韩文翻译
    "/api/points/checkin",  # 旅行豆：签到（仍需用户登录）
    "/api/points/event",    # 旅行豆：任务
    "/api/shops",           # 推荐店铺提交（仍需用户登录）
    "/api/shop-reviews",    # 店铺评价（仍需用户登录）
    "/api/chicken/orders",  # 炸鸡/点餐下单（仍需用户登录）
    "/api/points/redeem",   # 旅行豆兑换（仍需用户登录）
    "/api/mp/login",        # 微信登录：wx.login 的 code 换会话
    "/api/mp/bind",         # 微信绑定已有网站账号
    "/api/mp/logout",       # 小程序退出登录
    "/api/mp/unbind",       # 解除微信与网站账号绑定
    "/api/mp/account/delete", # 小程序内注销账号
    # ---- 小程序 1.0.9 ----
    "/api/route/plan",      # 地铁·路线：地点→地点（Kakao 公交路线）
    "/api/subway",          # 地铁看图
    "/api/station",         # 站名转换
    "/api/asr",             # 翻译页：按住说话（录音识别）
    "/api/asr/warm",        # 翻译页：预热语音识别
    "/api/community/posts", # 达人/会员公开发帖（仍需登录；接口原有审核与内容检查不变）
    "/api/community/report", # 举报帖子（审核要求的举报入口）
    "/api/promo/apply",     # 推广员申请（需登录；接口原有校验与限流不变）
    "/api/td/claim",        # 达人探店券领取（需登录）
    # ---- 点亮首尔 / 亮点互通（独立小程序 + 旅韩助手 1.0.10）----
    "/api/mp/link-code",    # 两个小程序互通：生成一次性互通码
    "/api/ref/bind",        # 点亮首尔：48 小时内补填好友邀请码（只算一层）
    "/api/liangdian/checkin",
    "/api/light-seoul/tap",
    "/api/light-seoul/redeem",
    "/api/liangdian/earn",
    "/api/liangdian/redeem",
    # ---- 在韩约饭 / 拼单 / 探店搭子（需登录；接口自身的联系方式拦截、限流、拉黑校验不变）----
    "/api/dazi/posts",
    "/api/dazi/report",
    "/api/dazi/check",
    "/api/mp/buddy/posts",
    "/api/mp/buddy/report",
}
MP_ALLOWED_PATTERNS = (
    # 预约：小程序「预约到店」先建会话，再提交预约；只允许这两类，不含 stream / 设置 / 店方操作
    re.compile(r"^/api/ai-chat/[a-z0-9_-]{1,40}/session$"),
    re.compile(r"^/api/ai-chat/[a-z0-9_-]{1,40}/booking$"),
    # 商家后台（小程序「我的店铺」）：改资料 / 活动 / 价目 / 医生 / 处理预约。
    # 只放行这一层来源校验；接口本身仍用 _need_editor 校验必须是该店店主登录。
    re.compile(r"^/api/providers/[0-9]{1,12}/(info|activities|prices|doctors|bookings)(/[0-9]{1,12})?$"),
    # 商家后台：价目照片 / 医生照片上传
    re.compile(r"^/api/providers/[0-9]{1,12}/(prices|doctors)/[0-9]{1,12}/photo$"),
    # 商家页：用户提交评价 / 案例分享（仍需用户登录；提交后待审核）
    re.compile(r"^/api/providers/[0-9]{1,12}/(reviews|cases)$"),
    # 小程序 1.0.9：关注作者 / 点赞 / 收藏 / 评论（均需登录，接口自身限流不变）
    re.compile(r"^/api/community/follow/[0-9]{1,12}$"),
    re.compile(r"^/api/community/posts/[0-9]{1,12}/(like|favorite|comments)$"),
    # 搭子报名 / 取消 / 发起人处理报名；拉黑
    re.compile(r"^/api/(mp/buddy|dazi)/posts/[0-9]{1,12}/(join|cancel|join/cancel)$"),
    re.compile(r"^/api/(mp/buddy|dazi)/posts/[0-9]{1,12}/joins/[0-9]{1,12}$"),
    re.compile(r"^/api/(mp/buddy/block|friends/block)/[0-9]{1,12}$"),
)
MP_REFERER_HOST = "servicewechat.com"


def mp_client_allowed(path: str, h: dict) -> bool:
    """微信小程序发来的写请求：路径在白名单、Referer 主机是 servicewechat.com（或其子域）、带 X-LH 头。"""
    if path not in MP_ALLOWED_PATHS and not any(p.match(path) for p in MP_ALLOWED_PATTERNS):
        return False
    if (h.get("x-lh") or "") != "1":
        return False
    # 带了 Origin（浏览器跨站请求）时，Origin 也必须来自 servicewechat.com，否则不放行
    origin = h.get("origin")
    if origin:
        ohost = _host_only(urlsplit(origin).netloc)
        if not (ohost == MP_REFERER_HOST or ohost.endswith("." + MP_REFERER_HOST)):
            return False
    ref = h.get("referer") or h.get("referrer") or ""
    host = _host_only(urlsplit(ref).netloc) if ref else ""
    return host == MP_REFERER_HOST or host.endswith("." + MP_REFERER_HOST)


def same_origin(scope_headers: dict) -> bool:
    allowed = _allowed_hosts(scope_headers)
    origin = scope_headers.get("origin")
    if origin is not None:
        if origin == "null":
            return False
        return _host_only(urlsplit(origin).netloc) in allowed
    ref = scope_headers.get("referer")
    if ref:
        return _host_only(urlsplit(ref).netloc) in allowed
    # 没有 Origin/Referer（部分老浏览器、命令行工具）：放行，仍需 X-LH 头 + SameSite Cookie
    return True


# ---------------- ASGI 中间件 ----------------
class SecurityMiddleware:
    def __init__(self, app, max_body: int = 8 * 1024 * 1024 + 100_000, big_paths=None, big_body: int = 20 * 1024 * 1024):
        self.app = app
        self.max_body = max_body
        self.big_paths = set(big_paths or ())
        self.big_body = big_body

    async def _send_simple(self, send, status, body: bytes, ctype=b"application/json; charset=utf-8", extra=()):
        headers = [(b"content-type", ctype), (b"content-length", str(len(body)).encode()),
                   (b"cache-control", b"no-store"), (b"x-content-type-options", b"nosniff"),
                   (b"content-security-policy", API_CSP.encode()), (b"x-frame-options", b"DENY")] + list(extra)
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        path = scope.get("path", "")
        method = scope.get("method", "GET").upper()
        host = _host_only(headers.get("host", "")).split(":")[0]

        # 1) 经代理的明文 http → https（Render 也会做，这里兜底）
        proto = (headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
        if proto == "http" and host and host not in LOCAL_HOSTS and path != "/healthz":
            qs = scope.get("query_string", b"").decode("latin-1")
            loc = "https://" + headers.get("host", host) + path + (("?" + qs) if qs else "")
            return await self._send_simple(send, 301, b"", b"text/plain", [(b"location", loc.encode("latin-1", "ignore"))])

        # 1b) 微信小程序请求：Referer 固定为 https://servicewechat.com/<appid>/...，不是本站域名。
        #     只对白名单里的小程序公开接口、且带小程序会发送的 X-LH 头时放行；其他路径仍按同源校验。
        #     （本地分支 feat/mp-referer-allow，未推送、未部署）
        if method in UNSAFE_METHODS and mp_client_allowed(path, headers):
            pass
        # 2) 写操作必须同源
        elif method in UNSAFE_METHODS and not same_origin(headers):
            return await self._send_simple(send, 403, '{"detail":"请求无效，请刷新页面重试"}'.encode())

        # 3) 请求体限长（声明的长度 + 实际流式字节数）
        cap = self.big_body if path in self.big_paths else self.max_body
        cl = headers.get("content-length")
        if cl and cl.isdigit() and int(cl) > cap:
            return await self._send_simple(send, 413, '{"detail":"内容太大，请少选几张或换小一点的图"}'.encode())
        received = 0
        too_big = False

        async def limited_receive():
            nonlocal received, too_big
            msg = await receive()
            if msg["type"] == "http.request":
                received += len(msg.get("body", b""))
                if received > cap:
                    too_big = True
                    raise _BodyTooLarge()
            return msg

        started = False

        async def send_wrapper(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                hs = list(message.get("headers", []))
                names = {k.lower() for k, _ in hs}
                ctype = next((v for k, v in hs if k.lower() == b"content-type"), b"").lower()

                def add(k, v):
                    if k not in names:
                        hs.append((k, v)); names.add(k)
                add(b"strict-transport-security", HSTS.encode())
                add(b"x-content-type-options", b"nosniff")
                add(b"x-frame-options", b"DENY")
                add(b"referrer-policy", b"strict-origin-when-cross-origin")
                add(b"permissions-policy", PERMISSIONS.encode())
                add(b"cross-origin-opener-policy", b"same-origin")
                add(b"x-permitted-cross-domain-policies", b"none")
                if b"text/html" in ctype:
                    add(b"content-security-policy", csp().encode())   # 带 nonce 的页面已经自己设置
                else:
                    add(b"content-security-policy", API_CSP.encode() if path.startswith("/api/") else csp().encode())
                if path.startswith("/api/"):
                    add(b"cache-control", b"no-store")
                    add(b"cross-origin-resource-policy", b"same-origin")
                message["headers"] = hs
            await send(message)

        try:
            await self.app(scope, limited_receive, send_wrapper)
        except _BodyTooLarge:
            if not started:
                await self._send_simple(send, 413, '{"detail":"内容太大，请少选几张或换小一点的图"}'.encode())
        except Exception:
            if too_big and not started:
                await self._send_simple(send, 413, '{"detail":"内容太大，请少选几张或换小一点的图"}'.encode())
            else:
                raise


class _BodyTooLarge(Exception):
    pass
