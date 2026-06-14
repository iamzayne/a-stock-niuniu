import logging
from pathlib import Path

# 自动加载 .env（可选依赖，未装也不报错）
try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).parent / ".env")
except ImportError:
    pass

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

from api.routes import router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)

app = FastAPI(title="A股诊断系统", version="1.0.0")

app.include_router(router)


@app.on_event("startup")
async def _preload_market_caches():
    """启动后台线程预热全市场名称/质押/龙虎榜缓存，不阻塞服务启动。"""
    from engine import cache
    cache.preload_async()
    logging.info("启动后台缓存预热（名称/质押/龙虎榜，约 15-30 秒）")

static_dir = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


@app.get("/")
async def index():
    return FileResponse(str(static_dir / "index.html"))


if __name__ == "__main__":
    import uvicorn
    # 绑 0.0.0.0 允许同 WiFi 的手机访问 http://<电脑IP>:8000
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
