"""本地演示服务器：只挂载 AI 店铺客服路由 + 静态文件。不读任何真实密钥。
运行：DATABASE_URL=postgresql://box@127.0.0.1:55433/aichat \
      FAKE_DEEPSEEK_URL=http://127.0.0.1:18799 \
      /workspace/lvhan-phone-otp/venv/bin/python scripts/dev_ai_chat.py → http://127.0.0.1:18765/ai/hamcho
- FAKE_DEEPSEEK_URL：指向 scripts/fake_deepseek.py（OpenAI 兼容流式接口的本地替身），走与线上完全相同的流式代码路径。
- 不设 FAKE_DEEPSEEK_URL 时走规则引擎。
- AI_CHAT_DEV=1：允许 /api/ai-chat/_jobs/tick 「快进时钟」，用于演示提醒和回访。
/api/translate、/api/place/search 在这里返回 503（线上走网站现有接口），路线自动回落到离线地铁数据。"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.pop("DEEPSEEK_API_KEY", None)
os.environ.setdefault("DATABASE_URL", "postgresql://box@127.0.0.1:55433/aichat")
os.environ["AI_CHAT_DEV"] = "1"
if os.environ.get("FAKE_DEEPSEEK_URL"):
    os.environ["DEEPSEEK_API_KEY"] = "fake-local"
    os.environ["DEEPSEEK_BASE_URL"] = os.environ["FAKE_DEEPSEEK_URL"]
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
import uvicorn
import ai_shop_chat

app = FastAPI()
app.include_router(ai_shop_chat.router)
app.mount("/static", StaticFiles(directory=os.path.join(ai_shop_chat.BASE, "static")), name="static")

@app.post("/api/translate")
async def tr():
    raise HTTPException(503, "本地演示未接翻译服务（线上调用网站现有 /api/translate）")

@app.get("/api/place/search")
async def ps():
    raise HTTPException(503, "本地演示未接 Kakao")

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", "18765")))
