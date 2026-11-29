"""DeepSeek /chat/completions 流式接口的本地替身（OpenAI 兼容 SSE），只用于本地演示和端到端测试。
- 把【本轮要点】改成口语后逐字流出，模拟真实模型的流式输出。
- 客人消息含「测试编价」：故意输出知识库外价格，验证逐句过滤会拦下。
- 客人消息含「测试断流」：输出半句后断开，验证会退回规则草稿。
- 记录最后一次请求到 /last，测试可检查 system prompt、thinking 关闭等参数。"""
import asyncio, json, os, re
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
import uvicorn

app = FastAPI()
LAST = {}


@app.get("/last")
def last():
    return LAST


@app.post("/chat/completions")
async def cc(req: Request):
    body = await req.json()
    LAST.clear()
    LAST.update(body)
    LAST["auth"] = bool(req.headers.get("authorization", "").startswith("Bearer "))
    user = body["messages"][-1]["content"]
    ask, _, draft = user.partition("【本轮要点（系统给出，必须据此回答，不得增加事实）】\n")
    if "测试编价" in ask:
        reply = "好的！这家的套餐只要 ₩99,000，很划算。其他问题随时问我。"
    else:
        d = re.sub(r"\n{2,}", "\n", draft.strip())
        reply = d if d.startswith(("好的", "好消息", "可以", "抱歉", "非常抱歉", "您好")) else "好的～ " + d

    async def gen():
        for i in range(0, len(reply), 2):
            if "测试断流" in ask and i > 6:
                raise RuntimeError("stream cut")
            chunk = {"choices": [{"index": 0, "delta": {"content": reply[i:i + 2]}}]}
            yield "data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n"
            await asyncio.sleep(0.02)
        yield "data: [DONE]\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", "18799")))
