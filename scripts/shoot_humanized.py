"""Refresh humanized chat screenshots. Usage: BASE=http://127.0.0.1:18775 python scripts/shoot_humanized.py [outdir]"""
import asyncio, os, sys
from playwright.async_api import async_playwright
import httpx

BASE = os.environ.get("BASE", "http://127.0.0.1:18775")
OUT = sys.argv[1] if len(sys.argv) > 1 else "/workspace/lvhan-ai-chat-demo/humanized"
IDLE = "() => !document.querySelector('.cursor') && !document.getElementById('send').disabled && !document.getElementById('typing')"

async def idle(p, extra=500):
    await p.wait_for_timeout(300)
    await p.wait_for_function(IDLE, timeout=20000)
    await p.wait_for_timeout(extra)

async def open_shop(ctx, slug, clear=True):
    p = await ctx.new_page()
    if clear:
        await p.goto(BASE + "/ai/" + slug)
        await p.evaluate("localStorage.clear()")
    await p.goto(BASE + "/ai/" + slug)
    await idle(p, 800)
    return p

async def send(p, text):
    await p.click("#inp")
    await p.fill("#inp", "")
    await p.type("#inp", text, delay=20)
    await p.click("#send")
    await idle(p, 700)

async def main():
    os.makedirs(OUT, exist_ok=True)
    async with async_playwright() as pw:
        b = await pw.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        ctx = await b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2,
                                  is_mobile=True, has_touch=True, locale="zh-CN")
        # 1. Dayone greeting
        p = await open_shop(ctx, "dayone")
        await p.screenshot(path=os.path.join(OUT, "01-dayone-greeting.png"))

        # 4/2. hamcho greeting
        p2 = await open_shop(ctx, "hamcho")
        await p2.screenshot(path=os.path.join(OUT, "04-hamcho-greeting.png"))
        await p2.close()

        # 3. identity on a clean Dayone page
        p3 = await open_shop(ctx, "dayone")
        await send(p3, "你是真人吗")
        await p3.screenshot(path=os.path.join(OUT, "03-identity.png"))
        await p3.close()

        # 5. weekend booking
        httpx.post(BASE + "/api/ai-chat/_jobs/tick",
                   json={"set_now": "2026-12-06T11:00:00+09:00"}, timeout=5)
        p4 = await open_shop(ctx, "hamcho")
        await send(p4, "想订周六晚上4个人，能先确定吗？")
        await p4.evaluate("document.getElementById('msgs').scrollTop=1e6")
        await p4.wait_for_timeout(400)
        await p4.screenshot(path=os.path.join(OUT, "05-weekend-booking.png"))
        await p4.close()

        httpx.post(BASE + "/api/ai-chat/_jobs/tick", json={"reset_clock": True}, timeout=5)
        await p.close()
        await ctx.close()
        await b.close()
    print("wrote", OUT)

asyncio.run(main())
