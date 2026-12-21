"""对外功能开关。

HIDE_MEDICAL_AESTHETIC 默认开启：对外隐藏「皮肤科」（原医美）分类与相关入口，不删除任何用户或商家数据。
HIDE_DAZI / HIDE_BUSINESS_SERVICES / HIDE_KOREA_LIFE / HIDE_OPENING_PROMO 默认开启：对外隐藏「找搭子」「商业服务」「韩国生活」「开业活动」入口，不删除代码或数据。
恢复展示：设置对应环境变量为 false，或把下面的默认值改为 False。
后台 /api/admin/* 不受此开关影响。直达 URL（如 /dazi、/shops、/opening）仍可打开。
"""
from __future__ import annotations

import os

# 默认隐藏。改 False 即可在不设环境变量的情况下恢复对外展示。
HIDE_MEDICAL_AESTHETIC_DEFAULT = True

MEDICAL_AESTHETIC_CAT = "clinic"
MEDICAL_AESTHETIC_BOARD = "clinic"
UNAVAILABLE_MSG = "该项目暂未开放"
UNAVAILABLE_DETAIL = "皮肤科项目暂时不对外开放，给您带来不便，请见谅。"

_FEATURE_BLOCK = (
    r"<!--\s*feature:medical-aesthetic\s*-->"
    r".*?"
    r"<!--\s*/feature:medical-aesthetic\s*-->"
)


# 韩国皮肤科专区（/medical 专区页、我的预约、医生团队页、商家页「皮肤科」分类入口）默认关闭。
# 等微信小程序审核通过、用户说「上线」后再开：设环境变量 SKIN_SECTION_ENABLED=true，或把默认值改为 True，不用改代码。
SKIN_SECTION_ENABLED_DEFAULT = False
_SKIN_SECTION_BLOCK = (
    r"<!--\s*feature:skin-section\s*-->"
    r".*?"
    r"<!--\s*/feature:skin-section\s*-->"
)


# 默认关闭平台统一发放（签到/任务/跨店抵扣）。恢复：UNIFIED_POINTS_ENABLED=true
UNIFIED_POINTS_ENABLED_DEFAULT = False
POINTS_PUBLIC_NAME = "旅韩积分"
UNIFIED_POINTS_OFF_MSG = (
    "旅韩积分由合作店铺自行发放，只能在发放该积分的店铺抵扣，"
    "不可购买、转让、兑现或提现。平台不发行统一积分，也不替店家垫付。"
)

_UNIFIED_POINTS_BLOCK = (
    r"<!--\s*feature:unified-points\s*-->"
    r".*?"
    r"<!--\s*/feature:unified-points\s*-->"
)


# 默认隐藏首页/导航里的「找搭子」入口。恢复：HIDE_DAZI=false
HIDE_DAZI_DEFAULT = False   # 2026-12-21 用户要求网页版重新展示「在韩约饭／拼单／探店搭子」；设 HIDE_DAZI=true 可再次隐藏
_DAZI_BLOCK = (
    r"<!--\s*feature:dazi\s*-->"
    r".*?"
    r"<!--\s*/feature:dazi\s*-->"
)

# 默认隐藏底部导航「商业服务」、首页轮播与全部功能里的找商家入口。恢复：HIDE_BUSINESS_SERVICES=false
HIDE_BUSINESS_SERVICES_DEFAULT = True
_BUSINESS_SERVICES_BLOCK = (
    r"<!--\s*feature:business-services\s*-->"
    r".*?"
    r"<!--\s*/feature:business-services\s*-->"
)

# 默认隐藏商家页「韩国生活」区块。恢复：HIDE_KOREA_LIFE=false
HIDE_KOREA_LIFE_DEFAULT = True
_KOREA_LIFE_BLOCK = (
    r"<!--\s*feature:korea-life\s*-->"
    r".*?"
    r"<!--\s*/feature:korea-life\s*-->"
)


# 默认隐藏首页/我的/购物节等处的「开业活动」入口与弹层。恢复：HIDE_OPENING_PROMO=false
HIDE_OPENING_PROMO_DEFAULT = True
_OPENING_PROMO_BLOCK = (
    r"<!--\s*feature:opening-promo\s*-->"
    r".*?"
    r"<!--\s*/feature:opening-promo\s*-->"
)


def _env_flag(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None or not str(v).strip():
        return default
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def unified_points_enabled() -> bool:
    return _env_flag("UNIFIED_POINTS_ENABLED", UNIFIED_POINTS_ENABLED_DEFAULT)


def skin_section_enabled() -> bool:
    return _env_flag("SKIN_SECTION_ENABLED", SKIN_SECTION_ENABLED_DEFAULT)


def hide_medical_aesthetic() -> bool:
    return _env_flag("HIDE_MEDICAL_AESTHETIC", HIDE_MEDICAL_AESTHETIC_DEFAULT)


def hide_dazi() -> bool:
    return _env_flag("HIDE_DAZI", HIDE_DAZI_DEFAULT)


def hide_business_services() -> bool:
    return _env_flag("HIDE_BUSINESS_SERVICES", HIDE_BUSINESS_SERVICES_DEFAULT)


def hide_korea_life() -> bool:
    return _env_flag("HIDE_KOREA_LIFE", HIDE_KOREA_LIFE_DEFAULT)


def hide_opening_promo() -> bool:
    return _env_flag("HIDE_OPENING_PROMO", HIDE_OPENING_PROMO_DEFAULT)


def hidden_cats() -> frozenset:
    return frozenset({MEDICAL_AESTHETIC_CAT}) if hide_medical_aesthetic() else frozenset()


def hidden_boards() -> frozenset:
    return frozenset({MEDICAL_AESTHETIC_BOARD}) if hide_medical_aesthetic() else frozenset()


def is_hidden_cat(cat: str) -> bool:
    c = (cat or "").strip()
    if c in ("booking", "transfer", "assist"):
        return False
    return c in hidden_cats()


def is_hidden_board(board: str) -> bool:
    return (board or "").strip() in hidden_boards()


def is_hidden_post(row) -> bool:
    if not row:
        return False
    return is_hidden_board(row.get("board")) or is_hidden_cat(row.get("merchant_cat") or "")


def public_flags() -> dict:
    return {
        "hide_medical_aesthetic": hide_medical_aesthetic(),
        "hidden_cats": sorted(hidden_cats()),
        "hidden_boards": sorted(hidden_boards()),
        "unavailable_message": UNAVAILABLE_MSG,
        "unavailable_detail": UNAVAILABLE_DETAIL,
        "unified_points": unified_points_enabled(),
        "points_name": POINTS_PUBLIC_NAME,
        "skin_section": skin_section_enabled(),
        "hide_dazi": hide_dazi(),
        "hide_business_services": hide_business_services(),
        "hide_korea_life": hide_korea_life(),
        "hide_opening_promo": hide_opening_promo(),
    }


def apply_public_html_flags(html_text: str, filename: str = "") -> str:
    """去掉公开页里标记为皮肤科入口（以及未开放功能）的 HTML 片段。管理后台页面不处理。"""
    import re
    name = (filename or "").replace("\\", "/").split("/")[-1]
    if name in ("admin.html", "admin-ops.js", "tp-admin.html"):
        return html_text
    if hide_medical_aesthetic():
        html_text = re.sub(_FEATURE_BLOCK, "", html_text, flags=re.S)
    if not unified_points_enabled():
        html_text = re.sub(_UNIFIED_POINTS_BLOCK, "", html_text, flags=re.S)
    if not skin_section_enabled():
        html_text = re.sub(_SKIN_SECTION_BLOCK, "", html_text, flags=re.S)
    if hide_dazi():
        html_text = re.sub(_DAZI_BLOCK, "", html_text, flags=re.S)
    if hide_business_services():
        html_text = re.sub(_BUSINESS_SERVICES_BLOCK, "", html_text, flags=re.S)
    if hide_korea_life():
        html_text = re.sub(_KOREA_LIFE_BLOCK, "", html_text, flags=re.S)
    if hide_opening_promo():
        html_text = re.sub(_OPENING_PROMO_BLOCK, "", html_text, flags=re.S)
    return html_text


def unavailable_payload(**extra):
    out = {"unavailable": True, "message": UNAVAILABLE_MSG, "detail": UNAVAILABLE_DETAIL}
    out.update(extra)
    return out
