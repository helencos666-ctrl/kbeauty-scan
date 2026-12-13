"""支付、退税、签证、行程等说明页路由。"""
from fastapi import APIRouter
from fastapi.responses import RedirectResponse

from community import _page

router = APIRouter()


@router.get("/pay")
def p_pay():
    return _page("pay.html", "/pay")


@router.get("/tax-refund")
def p_tax():
    return _page("tax-refund.html", "/tax-refund")


@router.get("/visa")
def p_visa():
    return _page("visa.html", "/visa")


@router.get("/itineraries")
def p_itineraries():
    return _page("itineraries.html", "/itineraries")


@router.get("/voice-guide")
def p_voice_guide():
    return _page("voice-guide.html", "/voice-guide")


@router.get("/trips")
def p_trips():
    return _page("trips.html", "/trips")


@router.get("/local")
@router.get("/local/")
def p_local():
    return RedirectResponse("/trips", status_code=302)


@router.get("/rate")
def p_rate_alias():
    return _page("rate.html", "/community/rate")
