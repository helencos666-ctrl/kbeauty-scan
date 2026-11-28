"""老的活动链接：活动已取消，只保留一个友好的「活动已结束」页（200、不收录），避免老链接 404。

活动的功能代码、数据表和后台入口都已移除；专属数据由 purge_movie_event.py 一次性清理。
"""
from __future__ import annotations

from fastapi import APIRouter

from community import _page

router = APIRouter()
EVENT_PATH = "/event/seoul-movie-awards"


@router.get(EVENT_PATH)
def p_event_ended():
    return _page("event-ended.html", EVENT_PATH, extra={"title": "活动已结束 · 旅韩助手", "description": "这个活动已经结束。"})
