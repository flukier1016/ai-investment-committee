"""AI 资产配置投委会 · FastAPI 入口。

开发：uvicorn app.main:app --reload --port 8000（前端 Vite 代理 /api）
生产/一体：构建 frontend/dist 后由本服务同端口托管静态文件。
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import JSONResponse, Response
from starlette.types import Scope

from .api.guard import BodyLimit, client_id, compute_gate
from .api.routes import router
from .domain.guardrails import InfeasibleConstraintsError
from .domain.market_data import DataError
from .services.store import Busy, DecisionIdCollision

MAX_BODY_BYTES = 64 * 1024  # 一份完整配置不到 2 KB


class SPAStaticFiles(StaticFiles):
    """为 BrowserRouter 提供受限 index fallback，不吞掉 API/静态资源 404。"""

    @staticmethod
    def _can_fallback(path: str, scope: Scope) -> bool:
        normalized = path.lstrip("/")
        return (
            scope.get("method") in {"GET", "HEAD"}
            and normalized != "api"
            and not normalized.startswith("api/")
            and not Path(normalized).suffix
        )

    async def get_response(self, path: str, scope: Scope) -> Response:
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code != 404 or not self._can_fallback(path, scope):
                raise
        else:
            if response.status_code != 404 or not self._can_fallback(path, scope):
                return response
        return await super().get_response("index.html", scope)


app = FastAPI(title="AI 资产配置投委会", version="1.0.0",
              description="五方法三层：Risk Parity 战略底仓 + 三种战术信号 + Black-Litterman Model 整合")
app.add_middleware(
    CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"], allow_headers=["*"],
)
app.include_router(router)


@app.exception_handler(RequestValidationError)
async def invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
    """只回位置和原因，不回显原始输入：输入可能是 NaN（无法写进 JSON）或整段大文本。"""
    detail = [{"loc": e["loc"], "msg": e["msg"].removeprefix("Value error, "), "type": e["type"]}
              for e in exc.errors()[:20]]
    return JSONResponse({"detail": detail}, status_code=422)


def _typed_error(status: int, error_type: str, headers: dict[str, str] | None = None):
    async def respond(_: Request, exc: Exception) -> JSONResponse:
        name = error_type or type(exc).__name__
        return JSONResponse({"detail": {"error_type": name, "message": str(exc)}},
                            status_code=status, headers=headers)
    return respond


# 引擎的类型化错误：调用方改输入或参数就能解决的回 4xx，不冒充服务故障
app.add_exception_handler(DataError, _typed_error(400, ""))  # 用具体子类名：无数据、历史不足等
app.add_exception_handler(InfeasibleConstraintsError, _typed_error(400, "InfeasibleConstraints"))
app.add_exception_handler(DecisionIdCollision, _typed_error(409, "DecisionIdCollision"))
app.add_exception_handler(Busy, _typed_error(503, "Busy", {"Retry-After": "10"}))


@app.middleware("http")
async def limit_compute_posts(request: Request, call_next):
    """计算类 POST（决策运行、回测）限流：公网演示时防止被反复触发占满算力。"""
    if request.method == "POST" and request.url.path.startswith("/api/"):
        why = compute_gate.take(client_id(request.headers, request.client.host if request.client else None))
        if why:
            return JSONResponse({"detail": why}, status_code=429, headers={"Retry-After": "60"})
    return await call_next(request)


app.add_middleware(BodyLimit, limit=MAX_BODY_BYTES)  # 最后添加，位于最外层

_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if _dist.exists():
    app.mount("/", SPAStaticFiles(directory=_dist, html=True), name="frontend")
