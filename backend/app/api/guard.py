"""公网演示部署的防护：计算类接口限流、请求体上限。

决策运行和回测都会占用算力；开发 API 没有认证，部署到公网后任何人都能反复触发。
这里按“同一来源”和“全站”各设一个滑动窗口上限，额度放宽到正常浏览完全够用，
超限返回 429。只有马上要开算的请求才计数：参数不合法、日期超出范围、访问不存在的
路径、结果已经算好的，都不占名额，也就没法用便宜的请求把全站额度耗光；参数合法但
约束无解的照样计数，它和正常请求一样要跑求解器。周频回测要跑两百多期，按 10 次计。
"""

from __future__ import annotations

import ipaddress
import math
import os
import re
import threading
import time
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager

import anyio
from fastapi import HTTPException, Request
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ..services.store import Busy


class RateGate:
    def __init__(self, per_client: int, client_window: float, total: int, total_window: float) -> None:
        self.per_client, self.client_window = per_client, client_window
        self.total, self.total_window = total, total_window
        self._lock = threading.Lock()
        self._by_client: dict[str, deque[float]] = {}
        self._all: deque[float] = deque()

    def _affordable(self, cost: int) -> int:
        """一次计算的名额数不超过整份额度，否则额度调小之后就再也算不了。"""
        return max(min(cost, self.per_client, self.total), 1)

    def take(self, client: str, cost: int = 1) -> str | None:
        """记一次计算，占 cost 个名额；超限时不记，返回原因。"""
        now, cost = time.monotonic(), self._affordable(cost)
        with self._lock:
            while self._all and now - self._all[0] > self.total_window:
                self._all.popleft()
            q = self._by_client.get(client, deque())
            while q and now - q[0] > self.client_window:
                q.popleft()
            if len(q) + cost > self.per_client:
                return (f"请求太频繁：同一来源 {self.client_window / 60:g} 分钟最多 {self.per_client} 次计算"
                        + (f"，这次按 {cost} 次计" if cost > 1 else ""))
            if len(self._all) + cost > self.total:
                return f"全站计算请求太多：每 {self.total_window / 3600:g} 小时最多 {self.total} 次，请稍后再试"
            q.extend([now] * cost)
            self._by_client[client] = q
            self._all.extend([now] * cost)
            if len(self._by_client) > self.total:  # 过了窗口的来源不再占位
                self._by_client = {k: v for k, v in self._by_client.items()
                                   if v and now - v[-1] <= self.client_window}
            return None

    def give_back(self, client: str, cost: int = 1) -> None:
        """记了名额却没算成（排队已满），退回去。"""
        with self._lock:
            mine = self._by_client.get(client, deque())
            for queue in (mine, self._all):
                for _ in range(min(self._affordable(cost), len(queue))):
                    queue.pop()
            if not mine:
                self._by_client.pop(client, None)

    def retry_after(self, client: str, cost: int = 1) -> int:
        """还要等多少秒才有名额；写进 429 的 Retry-After。"""
        now, cost = time.monotonic(), self._affordable(cost)
        with self._lock:
            for queue, limit, window in (
                    (self._by_client.get(client, ()), self.per_client, self.client_window),
                    (self._all, self.total, self.total_window)):
                short = len(queue) + cost - limit  # 还差几个名额，等最早的几个过期
                if short > len(queue):
                    return math.ceil(window)  # 额度设成 0，就是关掉计算
                if short > 0:
                    return max(math.ceil(queue[short - 1] + window - now), 1)
            return 1


class BodyLimit:
    """请求体上限：按实际收到的字节数算，不信声明的长度（分块上传也没有声明）。

    上限很小，直接收完再交给应用；超限立即回 413，不再往下读。迟迟不发完的回 408：
    不设时限，只发一半的请求会一直占着连接。
    """

    def __init__(self, app: ASGIApp, limit: int, patience: float = 10) -> None:
        self.app, self.limit, self.patience = app, limit, patience

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        buffered: deque[Message] = deque()
        size = 0
        with anyio.move_on_after(self.patience) as clock:
            while size <= self.limit and (not buffered or buffered[-1].get("more_body")):
                buffered.append(await receive())
                size += len(buffered[-1].get("body", b""))
        if size > self.limit or clock.cancelled_caught:
            status, reason = (413, f"请求体过大：最多 {self.limit // 1024} KB") if size > self.limit \
                else (408, f"请求体没有在 {self.patience:g} 秒内发完")
            await JSONResponse({"detail": reason}, status_code=status)(scope, receive, send)
            return

        async def replay() -> Message:
            return buffered.popleft() if buffered else await receive()

        await self.app(scope, replay, send)


# 平台入口写真实来源地址用的请求头；换了部署平台按它的文档改
CLIENT_IP_HEADER = os.getenv("AIC_CLIENT_IP_HEADER", "x-real-ip")


def client_id(headers: Headers, fallback: str | None) -> str:
    """来源地址：平台入口写的真实地址，其次转发链的最后一跳，再次直连地址。

    转发链的第一跳由访客自己填，换着写就能冒充无数来源，不能用来计数；同名的头可以有
    好几行，访客写的在前，离我们最近的代理写的在最后。直接暴露在公网、前面没有代理时，
    这几个头都能伪造，只剩全站上限兜底。
    """
    real, last_hop = ((headers.getlist(name) or [""])[-1].split(",")[-1].strip()
                      for name in (CLIENT_IP_HEADER, "x-forwarded-for"))
    return _source(real or last_hop or fallback or "unknown")


def _source(address: str) -> str:
    """同一来源归成一个：去掉端口；IPv6 一户至少分到一个 /64，按整段算。"""
    bare = re.sub(r"^\[(.+)\](:\d+)?$|^([\d.]+):\d+$", r"\1\3", address)
    try:
        ip = ipaddress.ip_address(bare)
    except ValueError:
        return address[:100]
    if ip.version == 6 and ip.ipv4_mapped is None:
        return str(ipaddress.ip_network((ip, 64), strict=False))
    return str(getattr(ip, "ipv4_mapped", None) or ip)


def new_gate(times: int = 1) -> RateGate:
    return RateGate(
        per_client=times * int(os.getenv("AIC_POST_LIMIT_PER_CLIENT", "60")), client_window=600,
        total=times * int(os.getenv("AIC_POST_LIMIT_PER_HOUR", "600")), total_window=3600,
    )


compute_gate = new_gate()
# 按编号打开没落库的决策只跑一期，另记一本账，额度是计算的 5 倍：把整段回测逐期点开也够用
replay_gate = new_gate(5)


@contextmanager
def charged(request: Request, gate: RateGate, cost: int = 1) -> Iterator[None]:
    """要开算时进入：先记名额，超限回 429；排队已满没算成的，把名额退回去。"""
    client = client_id(request.headers, request.client.host if request.client else None)
    why = gate.take(client, cost)
    if why:
        raise HTTPException(429, why, headers={"Retry-After": str(gate.retry_after(client, cost))})
    try:
        yield
    except Busy:
        gate.give_back(client, cost)
        raise


def printable(text: str) -> str:
    """错误说明里会带上对方填的内容；残缺的 Unicode 字符写不进 JSON，换成问号。"""
    return text.encode("utf-8", "replace").decode()
