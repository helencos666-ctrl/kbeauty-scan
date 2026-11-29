"""本地演示服务器：只挂载 AI 店铺客服路由 + 静态文件（不连数据库、不读任何密钥）。
运行：/workspace/lvhan-phone-otp/venv/bin/python scripts/dev_ai_chat.py  → http://127.0.0.1:8765/ai/dayone
/api/translate、/api/place/search 在这里返回 503（线上走网站现有接口），路线自动回落到离线地铁数据。"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.pop("DEEPSEEK_API_KEY", None)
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
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", "8765")))
