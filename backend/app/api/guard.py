"""公网演示部署的防护：计算类接口限流、请求体上限。

决策运行和回测都会占用算力；开发 API 没有认证，部署到公网后任何人都能反复触发。
这里按“同一来源”和“全站”各设一个滑动窗口上限，额度放宽到正常浏览完全够用，
超限返回 429。只有马上要开算的请求才计数：参数不合法、日期超出范围或访问不存在的
路径不占名额，也就没法用便宜的坏请求把全站额度耗光；参数合法但约束无解的照样计数，
它和正常请求一样要跑求解器。
"""

from __future__ import annotations

import math
import os
import threading
import time
from collections import deque

from fastapi import HTTPException, Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class RateGate:
    def __init__(self, per_client: int, client_window: float, total: int, total_window: float) -> None:
        self.per_client, self.client_window = per_client, client_window
        self.total, self.total_window = total, total_window
        self._lock = threading.Lock()
        self._by_client: dict[str, deque[float]] = {}
        self._all: deque[float] = deque()

    def take(self, client: str) -> str | None:
        """记一次调用；超限时不记，返回原因。"""
        now = time.monotonic()
        with self._lock:
            while self._all and now - self._all[0] > self.total_window:
                self._all.popleft()
            q = self._by_client.get(client, deque())
            while q and now - q[0] > self.client_window:
                q.popleft()
            if len(q) >= self.per_client:
                return f"请求太频繁：同一来源 {self.client_window / 60:g} 分钟最多 {self.per_client} 次计算"
            if len(self._all) >= self.total:
                return f"全站计算请求太多：每 {self.total_window / 3600:g} 小时最多 {self.total} 次，请稍后再试"
            q.append(now)
            self._by_client[client] = q
            self._all.append(now)
            if len(self._by_client) > self.total:  # 过了窗口的来源不再占位
                self._by_client = {k: v for k, v in self._by_client.items()
                                   if now - v[-1] <= self.client_window}
            return None

    def retry_after(self, client: str) -> int:
        """还要等多少秒才有名额；写进 429 的 Retry-After。"""
        now = time.monotonic()
        with self._lock:
            q = self._by_client.get(client, ())
            if len(q) >= self.per_client:
                return max(math.ceil(q[0] + self.client_window - now), 1)
            if len(self._all) >= self.total:
                return max(math.ceil(self._all[0] + self.total_window - now), 1)
            return 1


class BodyLimit:
    """请求体上限：按实际收到的字节数算，不信声明的长度（分块上传也没有声明）。

    上限很小，直接收完再交给应用；超限立即回 413，不再往下读。
    """

    def __init__(self, app: ASGIApp, limit: int) -> None:
        self.app, self.limit = app, limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        buffered: deque[Message] = deque()
        size = 0
        while not buffered or buffered[-1].get("more_body"):
            buffered.append(await receive())
            size += len(buffered[-1].get("body", b""))
            if size > self.limit:
                reason = {"detail": f"请求体过大：最多 {self.limit // 1024} KB"}
                await JSONResponse(reason, status_code=413)(scope, receive, send)
                return

        async def replay() -> Message:
            return buffered.popleft() if buffered else await receive()

        await self.app(scope, replay, send)


# 平台入口写真实来源地址用的请求头；换了部署平台按它的文档改
CLIENT_IP_HEADER = os.getenv("AIC_CLIENT_IP_HEADER", "x-real-ip")


def client_id(headers, fallback: str | None) -> str:
    """来源地址：平台入口写的真实地址，其次转发链的最后一跳，再次直连地址。

    转发链的第一跳由访客自己填，换着写就能冒充无数来源，不能用来计数。直接暴露在
    公网、前面没有代理时，这几个头都能伪造，只剩全站上限兜底。
    """
    last_hop = (headers.get("x-forwarded-for") or "").split(",")[-1]
    real = headers.get(CLIENT_IP_HEADER) or ""
    return (real.strip() or last_hop.strip() or fallback or "unknown")[:100]


def new_gate() -> RateGate:
    return RateGate(
        per_client=int(os.getenv("AIC_POST_LIMIT_PER_CLIENT", "60")), client_window=600,
        total=int(os.getenv("AIC_POST_LIMIT_PER_HOUR", "600")), total_window=3600,
    )


compute_gate = new_gate()


def charge(request: Request) -> None:
    """决策运行和回测在开算前调用：记一次，超限回 429。"""
    client = client_id(request.headers, request.client.host if request.client else None)
    why = compute_gate.take(client)
    if why:
        raise HTTPException(429, why, headers={"Retry-After": str(compute_gate.retry_after(client))})


def printable(text: str) -> str:
    """错误说明里会带上对方填的内容；残缺的 Unicode 字符写不进 JSON，换成问号。"""
    return text.encode("utf-8", "replace").decode()
