import asyncio, os, sys
from playwright.async_api import async_playwright
BASE = os.environ.get("BASE", "http://127.0.0.1:18765")
OUT = sys.argv[1] if len(sys.argv) > 1 else "/workspace/lvhan-ai-chat-shots"
IDLE = "() => !document.querySelector('.cursor') && !document.getElementById('send').disabled && !document.getElementById('typing')"

async def idle(p, extra=500):
    await p.wait_for_timeout(300); await p.wait_for_function(IDLE, timeout=20000); await p.wait_for_timeout(extra)

async def main():
    async with async_playwright() as pw:
        b = await pw.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        ctx = await b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True,
                                  locale="zh-CN", record_video_dir=OUT + "/video", record_video_size={"width": 390, "height": 844})
        p = await ctx.new_page()
        await p.goto(BASE + "/ai/dayone"); await idle(p, 900)
        await p.screenshot(path=OUT + "/01-开场与快捷按钮.png")
        await p.click("#chips .chip:has-text('本月活动')"); await idle(p)
        await p.screenshot(path=OUT + "/02-本月活动-待商家提供.png")
        await p.click("#chips .chip:has-text('怎么预约')"); await idle(p)
        await p.screenshot(path=OUT + "/03-预约卡片.png")
        card = p.locator(".card").last
        await card.locator("input[name=name]").fill("WANG")
        await card.locator("select[name=item]").select_option("皮秒")
        await card.locator("[data-act=book]").click(); await p.wait_for_selector("text=已提交"); await p.wait_for_timeout(600)
        await p.evaluate("document.getElementById('msgs').scrollTop=1e6"); await p.wait_for_timeout(400)
        await p.screenshot(path=OUT + "/04-预约已提交.png")
        await p.click("#inp")
        await p.type("#inp", "去皮肤科怎么走？onda是啥？比别的皮肤科我们的优势是什么？又啥折扣？", delay=25)
        await p.click("#send"); await p.wait_for_selector("#typing", timeout=3000)
        await p.screenshot(path=OUT + "/05-正在输入.png")
        await idle(p, 700)
        await p.screenshot(path=OUT + "/06-用户四个问题的回答.png")
        await p.click(".card [data-origin='明洞站']"); await idle(p, 1500)
        await p.wait_for_selector(".card .leg", timeout=15000); await p.wait_for_timeout(500)
        await p.evaluate("document.getElementById('msgs').scrollTop=1e6"); await p.wait_for_timeout(400)
        await p.screenshot(path=OUT + "/07-路线卡-明洞站出发.png")
        await p.click("[data-act=show]"); await p.wait_for_timeout(600)
        await p.screenshot(path=OUT + "/08-给司机看的韩文地址.png")
        await p.click(".full button"); await p.wait_for_timeout(300)
        await p.click("#human"); await p.wait_for_timeout(900)
        await p.screenshot(path=OUT + "/09-转人工.png")
        p2 = await ctx.new_page()
        await p2.goto(BASE + "/ai/daega"); await idle(p2, 700)
        await p2.click("#chips .chip:has-text('价格')"); await idle(p2)
        await p2.click("#chips .chip:has-text('怎么预约')"); await idle(p2)
        await p2.screenshot(path=OUT + "/10-大家烤肉-价格与订位.png")
        await p2.goto(BASE + "/ai/hamcho"); await idle(p2, 700)
        await p2.click("#inp"); await p2.type("#inp", "我住弘大，怎么去？", delay=20); await p2.click("#send"); await idle(p2)
        await p2.click(".card [data-origin='弘大入口站']"); await p2.wait_for_selector(".card .leg", timeout=15000); await p2.wait_for_timeout(600)
        await p2.evaluate("document.getElementById('msgs').scrollTop=1e6"); await p2.wait_for_timeout(400)
        await p2.screenshot(path=OUT + "/11-咸草酱蟹-弘大出发路线.png")
        await ctx.close(); await b.close()
asyncio.run(main())
