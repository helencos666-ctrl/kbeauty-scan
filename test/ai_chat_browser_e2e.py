"""手机宽度浏览器端到端 + 演示录屏：咸草酱蟹完整旅程（真实服务 + Postgres + DeepSeek 流式替身 + 时钟快进）。
咨询 → 订位卡 → 店方确认页一键「확정」→ 回到聊天（会话从库里恢复）→ 2 小时前提醒 + 路线 → 到店「我到了」→ D+1 回访。
运行：/workspace/lvhan-phone-otp/venv/bin/python test/ai_chat_browser_e2e.py [输出目录]"""
import datetime, os, sys, time
from pathlib import Path
import httpx
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ai_chat_e2e as E

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "/workspace/lvhan-ai-chat-demo")
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1")
KST = E.KST


def main():
    from playwright.sync_api import sync_playwright
    OUT.mkdir(parents=True, exist_ok=True)
    f, a, FAKE, BASE = E.start_servers()
    api = httpx.Client(base_url=BASE, timeout=20)
    check = E.check
    day = (datetime.datetime.now(KST) + datetime.timedelta(days=2)).strftime("%Y-%m-%d")
    slot = datetime.datetime.fromisoformat(f"{day}T19:00:00").replace(tzinfo=KST)
    n = [0]

    def shot(pg, name):
        n[0] += 1
        pg.screenshot(path=str(OUT / f"{n[0]:02d}-{name}.png"))

    def wake(pg):  # 模拟回到前台：立即拉取 AI 主动消息（线上每 8 秒也会拉）
        pg.evaluate("document.dispatchEvent(new Event('visibilitychange'))")

    def ff(pg, when):
        api.post("/api/ai-chat/_jobs/tick", json={"set_now": when.isoformat()})
        wake(pg)

    try:
        with sync_playwright() as p:
            br = p.chromium.launch(headless=True, channel="chrome", args=["--disable-gpu"])
            ctx = br.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, user_agent=UA, is_mobile=True,
                                 has_touch=True, record_video_dir=str(OUT / "raw"), record_video_size={"width": 390, "height": 844})
            pg = ctx.new_page()
            pg.goto(BASE + "/ai/hamcho")
            pg.wait_for_selector("text=咸草酱蟹·小蟹")
            check("浏览器：开场是咸草酱蟹·小蟹", "AI" not in pg.locator("#nm").inner_text() and "旅韩助手" not in pg.content())
            pg.wait_for_timeout(900); shot(pg, "greeting")
            pg.click("#chips .chip:has-text('价格')")
            pg.wait_for_selector(".row[data-engine='deepseek']", timeout=10000)
            check("浏览器：DeepSeek 流式回复上屏（价格未同步 → 待商家提供）", "待商家提供" in pg.locator(".row[data-engine] .msg").last.inner_text())
            pg.wait_for_timeout(700); shot(pg, "price-stream")
            pg.fill("#inp", "4个人，后天晚上7点能订吗？要包间")
            pg.wait_for_timeout(400); pg.click("#send")
            pg.wait_for_selector("[data-act='book']", timeout=10000)
            pg.wait_for_timeout(600); shot(pg, "booking-card")
            card = pg.locator(".card:has([data-act='book'])")
            pre = (card.locator("input[name=date]").input_value(), card.locator("select[name=time]").input_value(),
                   card.locator("select[name=party]").input_value(), card.locator("input[name=room]").is_checked())
            check("浏览器：订位卡按原话预填（后天/19:00/4 位/包间）", pre == (day, "19:00", "4", True), pre)
            card.locator("input[name=name]").fill("WANG")
            card.locator("input[name=marketing_ok]").check()
            pg.wait_for_timeout(500); shot(pg, "booking-filled")
            card.locator("[data-act='book']").click()
            pg.wait_for_selector("text=等待店里确认")
            check("浏览器：提交后出现「等待店里确认」卡", True)
            pg.wait_for_timeout(800); shot(pg, "pending")
            link = pg.get_attribute("#shoplink", "href")
            # 店方：同一部手机演示打开确认页（线上这个链接只通过 Kakao 发给店方）
            pg.goto(link)
            pg.wait_for_selector("text=4명")
            pg.wait_for_timeout(1000); shot(pg, "shop-confirm-page")
            pg.click("#bConfirm")
            pg.wait_for_selector("text=확정되었습니다")
            check("浏览器：店方一键确认", True)
            pg.wait_for_timeout(900); shot(pg, "shop-confirmed")
            pg.goto(BASE + "/ai/hamcho")
            pg.wait_for_selector("text=已确认您的预约", timeout=12000)
            check("浏览器：回到聊天，会话从库里恢复，看到「已确认」", pg.locator(".row.me").count() >= 2)
            pg.wait_for_timeout(900); shot(pg, "customer-confirmed")
            ff(pg, slot.replace(hour=20, minute=1) - datetime.timedelta(days=1))
            pg.wait_for_selector("text=明天 19:00", timeout=10000)
            pg.wait_for_timeout(900); shot(pg, "reminder-d1")
            ff(pg, slot - datetime.timedelta(hours=2) + datetime.timedelta(minutes=1))
            pg.wait_for_selector("text=还有 2 小时", timeout=10000)
            check("浏览器：2 小时前主动提醒并问出发地", True)
            pg.wait_for_timeout(900); shot(pg, "reminder-2h")
            pg.locator("[data-origin='明洞站']").last.click()
            pg.wait_for_selector(".card h4:has-text('路线')", timeout=15000)
            pg.wait_for_timeout(1500); shot(pg, "route")
            ff(pg, slot - datetime.timedelta(minutes=14))
            pg.wait_for_selector("text=快到了吗", timeout=10000)
            pg.wait_for_timeout(800); shot(pg, "arrive-prompt")
            pg.locator(".card [data-act='checkin']").last.click()
            pg.wait_for_selector("text=已通知店里您到了", timeout=10000)
            check("浏览器：「我到了」签到 → 预约号大字卡", pg.locator(".card:has-text('预约号')").count() >= 1)
            pg.wait_for_timeout(1200); shot(pg, "checked-in")
            ff(pg, (slot - datetime.timedelta(minutes=14)).replace(hour=11, minute=1) + datetime.timedelta(days=1))
            pg.wait_for_selector("text=吃得还满意", timeout=10000)
            check("浏览器：D+1 回访", True)
            pg.wait_for_timeout(1500); shot(pg, "followup-d1")
            vid = pg.video.path()
            ctx.close(); br.close()
        os.replace(vid, OUT / "demo-hamcho-journey.webm")
    finally:
        api.post("/api/ai-chat/_jobs/tick", json={"reset_clock": True})
        a.terminate(); f.terminate()
    print("FAILS", E.fails)
    sys.exit(1 if E.fails else 0)


if __name__ == "__main__":
    main()
