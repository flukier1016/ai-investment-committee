"""公网演示防护：限流、请求体上限、重算排队，以及各类文件的存储上限和损坏处理。"""

import errno
import json
import os
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import anyio
import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.datastructures import Headers

import app.main as main_module
from app.api import guard, routes
from app.domain import pipeline
from app.domain.market_data import load_slice
from app.schemas.config import AllocationConfig
from app.services import outcomes, store

RUN, BACKTEST = "/api/decisions/run", "/api/backtest/run"


def test_rate_gate_limits_per_client_and_in_total():
    g = guard.RateGate(per_client=2, client_window=600, total=3, total_window=3600)
    assert g.take("a") is None and g.take("a") is None
    assert "同一来源" in g.take("a")
    assert g.take("b") is None
    assert "全站" in g.take("c")


def _settings(target_vol: float) -> dict:
    return {"config": {"target_vol": target_vol, "rebalance": "quarterly"}}


def test_compute_posts_get_429_after_limit_but_reads_still_work(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS", tmp_path)
    monkeypatch.setattr(guard, "compute_gate", guard.RateGate(2, 600, 100, 3600))
    client = TestClient(main_module.app)
    assert [client.post(path, json=_settings(0.05)).status_code for path in (RUN, BACKTEST)] == [200, 200]
    for path in (RUN, BACKTEST):  # 两个计算接口合用一份额度
        blocked = client.post(path, json=_settings(0.06))
        assert blocked.status_code == 429 and "同一来源" in blocked.json()["detail"]
        assert 590 <= int(blocked.headers["Retry-After"]) <= 600, "说的是真要等多久"
        assert client.post(path, json=_settings(0.05)).status_code == 200, "算好的结果照常看得到"
    assert client.post(RUN, json=_settings(0.06), headers={"X-Real-IP": "203.0.113.9"}).status_code == 200
    assert client.get("/api/health").status_code == client.head("/api/health").status_code == 200


def test_requests_that_compute_nothing_do_not_use_up_the_allowance(tmp_path, monkeypatch):
    """填错参数、访问不存在的路径、再看一遍算好的结果都很便宜，算进额度就能用它们把全站的
    计算名额耗光：溯源页每打开一次都会请求一次默认决策。"""
    monkeypatch.setattr(store, "RUNS", tmp_path)
    monkeypatch.setattr(guard, "compute_gate", guard.RateGate(1, 600, 1, 3600))
    client = TestClient(main_module.app)
    for i in range(3):
        away = {"X-Forwarded-For": f"198.51.100.{i}"}
        assert client.post("/api/__probe__", json={}, headers=away).status_code in {404, 405}
        assert client.post(RUN, json={"config": {"principal": -1}}, headers=away).status_code == 422
        assert client.post(RUN, json={"scenario_id": "nope"}, headers=away).status_code == 404
        for impossible_date in ("2099-01-01", "2020-03-02", "1999-12-31"):
            assert client.post(RUN, json={"asof": impossible_date}, headers=away).status_code == 400
    assert client.post(RUN, json={}).status_code == 200  # 第一次要算，用掉唯一的名额
    for i in range(3):
        assert client.post(RUN, json={}, headers={"X-Real-IP": f"198.51.100.{i}"}).status_code == 200
    refused = client.post(RUN, json=_settings(0.06), headers={"X-Real-IP": "203.0.113.9"})
    assert refused.status_code == 429 and "全站" in refused.json()["detail"]
    assert int(refused.headers["Retry-After"]) > 3500


def test_a_backtest_counts_by_how_many_periods_it_runs(tmp_path, monkeypatch):
    """周频回测要跑两百多期、占几秒算力，和跑一次决策记得一样多，几个来源就能让别人一直排队。"""
    monkeypatch.setattr(store, "RUNS", tmp_path)
    monkeypatch.setattr(routes, "run_backtest", lambda config: {})
    monkeypatch.setattr(guard, "compute_gate", guard.RateGate(20, 600, 100, 3600))
    client = TestClient(main_module.app)
    for i, (rebalance, affordable) in enumerate({"weekly": 2, "monthly": 6, "quarterly": 20}.items()):
        answers = [client.post(BACKTEST, json={"config": {"rebalance": rebalance}},
                               headers={"X-Real-IP": f"198.51.100.{i}"}) for _ in range(affordable + 1)]
        assert [a.status_code for a in answers] == [200] * affordable + [429], rebalance
        assert ("按 10 次计" in answers[-1].json()["detail"]) == (rebalance == "weekly")


def test_readmes_state_the_limits_in_force():
    """两份 README 写的限额是部署的人唯一看得到的依据：改了代码里的数，文字要跟着改。"""
    each, everyone = guard.compute_gate.per_client, guard.compute_gate.total
    monthly, weekly = routes.BACKTEST_COST["monthly"], routes.BACKTEST_COST["weekly"]
    kept, entries, cached = store.MAX_RECORDS, outcomes.MAX_ENTRIES, store.MAX_DERIVED
    size = {m.cls: m.kwargs for m in main_module.app.user_middleware}[guard.BodyLimit]["limit"] // 1024
    patience = guard.BodyLimit(main_module.app, 1).patience
    assert (guard.replay_gate.per_client, guard.replay_gate.total) == (5 * each, 5 * everyone)
    expected = {"README.zh-CN.md": [
        f"10 分钟最多计算 {each} 次、全站每小时最多 {everyone} 次", f"月频回测计 {monthly} 次，周频计 {weekly} 次",
        "是前者的 5 倍", f"请求体最大 {size} KB，{patience} 秒内要发完",
        f"最多保留 {kept} 份、结果账本 {entries} 条、回测和日更缓存各 {cached} 份",
    ], "README.md": [
        f"{each} computations per client every 10 minutes and {everyone} per hour site-wide",
        f"a monthly backtest as {monthly} and a weekly one as {weekly}", "five times as large",
        f"capped at {size} KB (413) and must arrive within {patience} seconds",
        f"Stored decisions ({kept:,}), outcome entries ({entries}) and cached results ({cached} of each kind)",
    ]}
    for name, phrases in expected.items():
        text = (store.ROOT / name).read_text(encoding="utf-8")
        assert [p for p in phrases if p not in text] == [], name


def test_a_full_queue_does_not_cost_the_visitor_their_allowance(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS", tmp_path)
    monkeypatch.setattr(store, "CUSTOM", store.Lane(1))
    monkeypatch.setattr(guard, "compute_gate", guard.RateGate(10, 600, 10, 3600))
    client, weekly = TestClient(main_module.app), {"config": {"rebalance": "weekly"}}
    with store.CUSTOM.turn():
        assert [client.post(BACKTEST, json=weekly).status_code for _ in range(3)] == [503] * 3
    monkeypatch.setattr(routes, "run_backtest", lambda config: {})
    assert [client.post(BACKTEST, json=weekly).status_code for _ in range(2)] == [200, 429]


def test_opening_unsaved_decisions_has_its_own_allowance(tmp_path, monkeypatch):
    """回测列出的编号没有落库，打开一个要跑一次引擎；编号能离线推出来，不限量就能靠翻编号占满算力。"""
    monkeypatch.setattr(store, "RUNS", tmp_path)
    monkeypatch.setattr(guard, "replay_gate", guard.RateGate(2, 600, 100, 3600))
    client = TestClient(main_module.app)
    ids = [pipeline.decision_id_for(load_slice(day), "backtest", AllocationConfig())
           for day in ("2026-04-30", "2026-05-29", "2026-06-30")]
    assert [client.get(f"/api/decisions/{i}").status_code for i in ids] == [200, 200, 429]
    for part in ("", "/record", "/report"):
        assert client.get(f"/api/decisions/{ids[2]}{part}").status_code == 429
    assert client.get(f"/api/decisions/{ids[2]}", headers={"X-Real-IP": "203.0.113.9"}).status_code == 200
    # 没跑引擎的不受影响：编号不对、已经落库，或者去算新的
    assert client.get("/api/decisions/dec_20260709_recovery_2026_000000e9e97d").status_code == 404
    saved = client.post(RUN, json={}).json()["decision_id"]
    assert [client.get(f"/api/decisions/{saved}").status_code for _ in range(3)] == [200] * 3


def test_opening_unsaved_decisions_waits_in_its_own_queue(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS", tmp_path)
    monkeypatch.setattr(store, "REPLAYS", store.Lane(1))
    monkeypatch.setattr(guard, "replay_gate", guard.RateGate(1, 600, 100, 3600))
    client = TestClient(main_module.app)
    unsaved = pipeline.decision_id_for(load_slice("2026-06-30"), "backtest", AllocationConfig())
    with store.REPLAYS.turn():
        assert [client.get(f"/api/decisions/{unsaved}").status_code for _ in range(3)] == [503] * 3
        for path in ("/api/overview", "/api/cockpit"):
            assert client.get(path).status_code == 200, path
        assert client.post(BACKTEST, json=_settings(0.07)).status_code == 200
    assert [client.get(f"/api/decisions/{unsaved}").status_code for _ in range(2)] == [200, 429]


def test_a_limit_of_zero_turns_computing_off(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS", tmp_path)
    for gate, wait in ((guard.RateGate(0, 600, 600, 3600), "600"), (guard.RateGate(60, 600, 0, 3600), "3600")):
        monkeypatch.setattr(guard, "compute_gate", gate)
        refused = TestClient(main_module.app).post(RUN, json={})
        assert refused.status_code == 429 and refused.headers["Retry-After"] == wait


REAL, FORWARDED = "x-real-ip", "x-forwarded-for"


@pytest.mark.parametrize("lines,expected", [
    ([], "10.0.0.1"),
    ([(REAL, "203.0.113.9")], "203.0.113.9"),
    ([(REAL, "203.0.113.9"), (FORWARDED, "1.1.1.1, 2.2.2.2")], "203.0.113.9"),
    ([(FORWARDED, "1.1.1.1, 203.0.113.9")], "203.0.113.9"),  # 第一跳由访客自己填
    ([(FORWARDED, "1.1.1.1"), (FORWARDED, "203.0.113.9")], "203.0.113.9"),  # 自己填的那一行也在前
    ([(REAL, " "), (FORWARDED, "")], "10.0.0.1"),
    ([(FORWARDED, "203.0.113.9:51234")], "203.0.113.9"),  # 带端口时，每个连接的端口都不同
    ([(REAL, "::ffff:203.0.113.9")], "203.0.113.9"),
    ([(REAL, "2001:db8:1:2::1")], "2001:db8:1:2::/64"),  # 一户能随意换的地址都在同一段里
    ([(REAL, "2001:db8:1:2:ffff:ffff:ffff:ffff")], "2001:db8:1:2::/64"),
    ([(REAL, "[2001:db8:1:3::1]:443")], "2001:db8:1:3::/64"),
    ([(REAL, "x" * 5000)], "x" * 100),
])
def test_client_is_whoever_the_platform_says_it_is(lines, expected):
    headers = Headers(raw=[(name.encode(), value.encode()) for name, value in lines])
    assert guard.client_id(headers, "10.0.0.1") == expected


def test_health_answers_while_every_worker_thread_is_busy(monkeypatch):
    started, release = threading.Event(), threading.Event()

    def slow_backtest(_config) -> dict:
        started.set()
        release.wait(10)
        return {}

    monkeypatch.setattr(routes, "run_backtest", slow_backtest)

    async def visit() -> httpx.Response:
        anyio.to_thread.current_default_thread_limiter().total_tokens = 1
        transport = httpx.ASGITransport(app=main_module.app)
        async with (httpx.AsyncClient(transport=transport, base_url="http://test") as http,
                    anyio.create_task_group() as others):
            others.start_soon(lambda: http.post(BACKTEST, json={}))
            try:
                with anyio.fail_after(5):
                    while not started.is_set():
                        await anyio.sleep(0.01)
                    return await http.get("/api/health")
            finally:
                release.set()

    assert anyio.run(visit).status_code == 200


def test_store_evicts_oldest_records_beyond_cap(tmp_path, monkeypatch, record):
    monkeypatch.setattr(store, "RUNS", tmp_path)
    monkeypatch.setattr(store, "MAX_RECORDS", 3)
    ids = [f"dec_cap_{i}" for i in range(5)]
    for i, decision_id in enumerate(ids):
        store.save(record.model_copy(update={"decision_id": decision_id}))
        os.utime(tmp_path / f"{decision_id}.json", (1_000_000 + i, 1_000_000 + i))
    assert sorted(p.stem for p in tmp_path.glob("dec_*.json")) == ids[-3:]


def test_forged_clients_leave_no_state_once_refused():
    g = guard.RateGate(per_client=1, client_window=600, total=5, total_window=3600)
    for i in range(5000):
        g.take(f"198.51.100.{i}")
    assert len(g._by_client) == 5, "被拒的来源不留记录，否则换着地址刷会占满内存"


def test_window_slides_and_expired_clients_are_forgotten(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(guard.time, "monotonic", lambda: now[0])
    g = guard.RateGate(per_client=1, client_window=10, total=3, total_window=20)
    assert g.take("a") is None and "同一来源" in g.take("a")
    now[0] = 11.0
    assert g.take("a") is None, "过了窗口可以再来"
    assert g.take("b") is None and "全站" in g.take("c")
    now[0] = 50.0
    assert [g.take(c) for c in "cde"] == [None] * 3
    now[0] = 61.0
    assert "全站" in g.take("c"), "自己的窗口过了，全站的还没过"
    now[0] = 100.0
    assert g.take("f") is None
    assert set(g._by_client) == {"f"}, "窗口外的来源已清掉"


def test_simultaneous_requests_cannot_all_take_the_last_places():
    """查余额和记一次要在同一把锁里，否则同时到的请求都读到“还有名额”。"""
    class Slow(deque):
        def __len__(self) -> int:
            seen = super().__len__()
            threading.Event().wait(0.003)
            return seen

    g = guard.RateGate(per_client=9, client_window=60, total=3, total_window=60)
    g._all = Slow()
    with ThreadPoolExecutor(8) as pool:
        assert list(pool.map(g.take, "abcdefgh")).count(None) == 3


def _chunks(total_kb: int):
    yield b'{"note":"'
    for _ in range(total_kb):
        yield b"x" * 1024
    yield b'"}'


@pytest.mark.parametrize("body", [b'{"note":"' + b"x" * 70_000 + b'"}', _chunks(70)],
                         ids=["declared", "chunked"])
def test_oversized_bodies_are_refused(body):
    response = TestClient(main_module.app).post(
        "/api/decisions/run", content=body, headers={"content-type": "application/json"})
    assert response.status_code == 413 and "64 KB" in response.json()["detail"]


def test_body_limit_is_exact_to_the_byte():
    client = TestClient(main_module.app)
    frame = b'{"note":"%s"}'
    for size, status in ((64 * 1024, 200), (64 * 1024 + 1, 413)):
        body = frame % (b"x" * (size - len(frame) + 2))
        assert len(body) == size
        response = client.post("/api/decisions/run", content=body, headers={"content-type": "application/json"})
        assert response.status_code == status


def test_body_arriving_in_pieces_is_reassembled():
    response = TestClient(main_module.app).post(
        "/api/decisions/run", content=_chunks(3), headers={"content-type": "application/json"})
    assert response.status_code == 200, "没超限的分块请求照常处理，未知字段忽略"


def test_a_request_that_never_finishes_is_let_go():
    """只发一半就停住的请求会一直占着连接：过了时限回 408，不再等它。"""
    answers, pieces = [], [b"{", b"}"]

    def reach(patience: float, pause: float) -> list:
        async def receive() -> dict:
            await anyio.sleep(0 if len(pieces) == 2 else pause)
            return {"type": "http.request", "body": pieces.pop(0), "more_body": bool(pieces)}

        async def send(message: dict) -> None:
            answers.append(message.get("status"))

        async def app(_scope, receive, send) -> None:
            assert (await receive())["body"] + (await receive())["body"] == b"{}"
            await send({"type": "http.response.start", "status": 200})

        anyio.run(guard.BodyLimit(app, limit=1024, patience=patience), {"type": "http"}, receive, send)
        return answers

    assert reach(patience=5, pause=0.01) == [200], "慢一点但发完了的照常处理"
    pieces[:], answers[:] = [b"{", b"}"], []
    assert reach(patience=0.05, pause=30)[0] == 408


def test_derived_results_keep_what_is_still_being_read(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS", tmp_path)
    monkeypatch.setattr(store, "MAX_DERIVED", 3)
    for i in range(3):
        store.derived(f"backtest_{i}", lambda i=i: {"n": i})
        os.utime(tmp_path / f"backtest_{i}.json", (1_000_000 + i, 1_000_000 + i))
    store.derived("daily_0", lambda: {"n": 9})
    assert store.derived("backtest_0", lambda: {"n": -1}) == {"n": 0}, "命中缓存，不重算"
    store.derived("backtest_3", lambda: {"n": 3})
    assert sorted(p.stem for p in tmp_path.glob("*.json")) == [
        "backtest_0", "backtest_2", "backtest_3", "daily_0"], "淘汰最久没读的，不同类别分开计数"


def test_damaged_derived_cache_is_recomputed(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS", tmp_path)
    (tmp_path / "backtest_x.json").write_text('{"n": ', encoding="utf-8")
    assert store.derived("backtest_x", lambda: {"n": 1}) == {"n": 1}
    assert store.derived("backtest_x", lambda: {"n": 2}) == {"n": 1}


def test_identical_requests_share_one_computation(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS", tmp_path)
    started, release, calls = threading.Event(), threading.Event(), []

    def compute() -> dict:
        calls.append(1)
        started.set()
        assert release.wait(10)
        return {"n": 1}

    with ThreadPoolExecutor(4) as pool:
        first = pool.submit(store.derived, "backtest_x", compute)
        assert started.wait(10)
        others = [pool.submit(store.derived, "backtest_x", compute) for _ in range(3)]
        release.set()
        assert [f.result(10) for f in (first, *others)] == [{"n": 1}] * 4
    assert len(calls) == 1


def test_full_compute_queue_answers_503_instead_of_piling_up(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS", tmp_path)
    monkeypatch.setattr(store, "SHARED", store.Lane(1))
    client = TestClient(main_module.app)
    with store.SHARED.turn():
        refused = client.post(BACKTEST, json={})
        assert refused.status_code == 503 and refused.headers["Retry-After"] == "10"
        assert refused.json()["detail"]["error_type"] == "Busy"
        assert client.get("/api/health").status_code == 200
    with pytest.raises(ZeroDivisionError):
        store.derived("backtest_y", lambda: 1 / 0)
    assert store.derived("backtest_y", lambda: {"n": 1}) == {"n": 1}, "计算失败也要归还名额"


def test_custom_backtests_cannot_shut_out_the_pages_everyone_shares(tmp_path, monkeypatch):
    """有人连着提交自定义回测占满队列时，别人的总览、驾驶舱、日更照样打开。"""
    monkeypatch.setattr(store, "RUNS", tmp_path)
    monkeypatch.setattr(store, "CUSTOM", store.Lane(1))
    client = TestClient(main_module.app)
    with store.CUSTOM.turn():
        refused = client.post(BACKTEST, json={"config": {"target_vol": 0.07}})
        assert refused.status_code == 503
        for path in ("/api/overview", "/api/daily", "/api/cockpit", "/api/spread-desk"):
            assert client.get(path).status_code == 200, path
        assert client.post(BACKTEST, json={"config": {}}).status_code == 200


def test_full_queues_still_leave_threads_for_everyone_else():
    """每个排队的请求占一个工作线程：几条队列都排满，也要留出线程回应其他页面。"""
    async def threads() -> float:
        return anyio.to_thread.current_default_thread_limiter().total_tokens

    def places(lane: store.Lane) -> int:
        taken = 0
        while lane._places.acquire(blocking=False):
            taken += 1
        for _ in range(taken):
            lane._places.release()
        return taken

    assert 0 < sum(map(places, (store.SHARED, store.CUSTOM, store.REPLAYS))) <= anyio.run(threads) - 10


def test_simultaneous_first_visits_compute_the_history_once(tmp_path, monkeypatch, record):
    """命中率要先跑完 54 期决策：同时到的访客共用一次计算，之后再来不重算。"""
    monkeypatch.setattr(outcomes, "OUTCOMES_PATH", tmp_path / "outcomes.json")
    monkeypatch.setattr(outcomes, "_history", {})
    calls, together = [], threading.Barrier(4)

    def counted(_scenario_id, asof, _config, mode):
        calls.append(asof)
        threading.Event().wait(0.002)
        return record.model_copy(update={"decision_id": f"dec_{asof}", "mode": mode})

    monkeypatch.setattr(pipeline, "run_decision_cached", counted)

    def visit(_) -> int:
        together.wait(5)
        return outcomes.backfill_from_backtest(AllocationConfig())

    with ThreadPoolExecutor(4) as pool:
        added = list(pool.map(visit, range(4)))
    assert len(calls) == len(set(calls)) > 40
    assert sorted(added) == [0, 0, 0, len(calls)]


def test_index_reads_each_record_once(tmp_path, monkeypatch, record):
    monkeypatch.setattr(store, "RUNS", tmp_path)
    store.save(record)
    first = store.list_index()
    assert [row["decision_id"] for row in first] == [record.decision_id]
    with monkeypatch.context() as patch:
        patch.setattr(store.json, "loads", lambda *_: pytest.fail("没变的记录不该重读"))
        assert store.list_index() == first
    path = tmp_path / f"{record.decision_id}.json"
    path.write_text(record.model_copy(update={"conclusion": "换了依据之后的结论"}).model_dump_json(), encoding="utf-8")
    os.utime(path, (2_000_000, 2_000_000))
    assert [row["conclusion"] for row in store.list_index()] == ["换了依据之后的结论"]
    path.unlink()
    assert store.list_index() == [], "淘汰的记录立刻从索引消失"
    assert path not in store._index_rows, "内存里也不留，否则换着参数跑会一直涨"


def test_ledger_is_bounded_but_never_drops_backfilled_history(tmp_path, monkeypatch, record):
    monkeypatch.setattr(outcomes, "OUTCOMES_PATH", tmp_path / "outcomes.json")
    monkeypatch.setattr(outcomes, "MAX_ENTRIES", 4)
    history = [record.model_copy(update={"decision_id": f"dec_h{i}", "mode": "backtest"})
               for i in range(3)]
    visits = [record.model_copy(update={"decision_id": f"dec_v{i}"}) for i in range(5)]
    for r in (*history, *visits):
        outcomes.store_pending(r)
    assert set(outcomes._load()["entries"]) == {"dec_h0", "dec_h1", "dec_h2", "dec_v4"}


@pytest.mark.parametrize("content", [b'{"entries": {"dec', b"[]", b'{"entries": 3}', b"\xff\xfe"])
def test_damaged_ledger_is_set_aside_not_overwritten(content, tmp_path, monkeypatch, record):
    path = tmp_path / "outcomes.json"
    monkeypatch.setattr(outcomes, "OUTCOMES_PATH", path)
    path.write_bytes(content)
    outcomes.store_pending(record)
    assert (tmp_path / "outcomes.json.corrupt").read_bytes() == content
    assert outcomes.summarize()["pending_count"] == 1


@pytest.mark.parametrize("row", [
    None, [], {}, {"asof": "2026-01-01"}, {"status": "pending", "decision_id": "x", "scenario_id": "y", "asof": 3},
    {"status": "resolved", "decision_id": "x", "scenario_id": "y", "asof": "2022-01-03"},
])
def test_one_unreadable_ledger_row_does_not_break_the_rest(row, tmp_path, monkeypatch, record):
    path = tmp_path / "outcomes.json"
    monkeypatch.setattr(outcomes, "OUTCOMES_PATH", path)
    good = outcomes.make_pending(record)
    path.write_text(json.dumps({"entries": {"bad": row, record.decision_id: good}}), encoding="utf-8")
    assert outcomes.summarize()["pending_count"] == 1
    assert outcomes.resolve_pending() == 0
    client = TestClient(main_module.app)
    assert client.get("/api/outcomes").status_code == 200
    assert client.post(RUN, json={}).status_code == 200


def test_an_entry_whose_asset_was_delisted_does_not_stop_the_rest(tmp_path, monkeypatch, record_stagflation):
    """月度更新数据时下架一个资产，账本里还有用到它的旧条目：原先每次运行决策、打开命中率都报错。"""
    monkeypatch.setattr(outcomes, "OUTCOMES_PATH", tmp_path / "outcomes.json")
    good = outcomes.make_pending(record_stagflation)
    stale = {**good, "decision_id": "dec_stale", "target_weights": {**good["target_weights"], "delisted": 0.0}}
    outcomes._atomic_write(outcomes.OUTCOMES_PATH, {"entries": {"dec_stale": stale, good["decision_id"]: good}})
    assert outcomes.resolve_pending() == 1
    kept = outcomes._load()["entries"]
    assert kept["dec_stale"] == stale and kept[good["decision_id"]]["status"] == "resolved"
    client = TestClient(main_module.app)
    assert client.get("/api/outcomes?backfill=true").status_code == client.post(RUN, json={}).status_code == 200


BROKEN = [b"{", b"[]", b"{}", b"3", b"\xff\xfe", b"[" * 100_000]


@pytest.mark.parametrize("content", BROKEN)
def test_unreadable_files_are_recomputed_not_served_as_errors(content, tmp_path, monkeypatch, record):
    monkeypatch.setattr(store, "RUNS", tmp_path)
    path = tmp_path / f"{record.decision_id}.json"
    path.write_bytes(content)
    client = TestClient(main_module.app)
    assert client.get("/api/decisions").json() == []
    opened = client.get(f"/api/decisions/{record.decision_id}")
    assert opened.status_code == 200 and opened.json()["target_weights"] == record.target_weights
    assert client.post(RUN, json={}).status_code == 200
    assert store.get(record.decision_id) is not None, "重算的结果替换掉坏文件"
    # 自定义参数不在编号里，坏了就还原不了：如实说损坏，不冒充“不存在”
    custom = "dec_20260709_recovery_2026_d4e4fe000000000000"
    (tmp_path / f"{custom}.json").write_bytes(content)
    lost = client.get(f"/api/decisions/{custom}")
    assert lost.status_code == 500 and "损坏" in lost.json()["detail"]


@pytest.mark.parametrize("content", BROKEN)
def test_unreadable_derived_results_are_recomputed(content, tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS", tmp_path)
    (tmp_path / "backtest_x.json").write_bytes(content)
    assert store.derived("backtest_x", lambda: {"n": 1}) == {"n": 1}
    assert store.read_json("backtest_x") == {"n": 1}


def _writers(record):
    return {
        f"{record.decision_id}.json": lambda: store.save(record),
        "backtest_x.json": lambda: store.write_json("backtest_x", {"n": list(range(50))}),
        "outcomes.json": lambda: outcomes.store_pending(record),
    }


@pytest.mark.parametrize("which", range(3))
def test_nobody_ever_reads_a_half_written_file(which, tmp_path, monkeypatch, record):
    """把每次写文件拆成两半，中途去读最终路径：只能没有文件，或是一份完整的。"""
    monkeypatch.setattr(store, "RUNS", tmp_path)
    monkeypatch.setattr(outcomes, "OUTCOMES_PATH", tmp_path / "outcomes.json")
    name, write = list(_writers(record).items())[which]
    final, original, looks = tmp_path / name, Path.write_text, []

    def in_two_halves(self, text, **kwargs):
        original(self, text[:len(text) // 2], **kwargs)
        looks.append(json.loads(final.read_text(encoding="utf-8")) if final.exists() else None)
        return original(self, text, **kwargs)

    monkeypatch.setattr(Path, "write_text", in_two_halves)
    write()
    assert looks == [None] and json.loads(final.read_text(encoding="utf-8"))


def test_two_writers_never_share_a_temporary_file(tmp_path, monkeypatch):
    """临时名固定时，两个写者同时写，先写完的会把别人写到一半的内容换上去。"""
    swapped, swap = [], os.replace
    monkeypatch.setattr(store.os, "replace", lambda src, dst: (swapped.append(src), swap(src, dst)))
    for text in ("first", "second"):
        store.atomic_write(tmp_path / "x.json", text)
    assert len(set(swapped)) == 2


def test_full_disk_still_returns_the_result_and_leaves_no_debris(tmp_path, monkeypatch, record):
    monkeypatch.setattr(store, "RUNS", tmp_path)
    monkeypatch.setattr(outcomes, "OUTCOMES_PATH", tmp_path / "outcomes.json")
    original = Path.write_text

    def disk_full(self, text, **kwargs):
        original(self, text[:100], **kwargs)
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(Path, "write_text", disk_full)
    client = TestClient(main_module.app)
    answer = client.post(RUN, json={})
    assert answer.status_code == 200 and answer.json()["target_weights"] == record.target_weights
    for path in ("/api/overview", "/api/daily", "/api/scenarios/compare", "/api/outcomes?backfill=true"):
        assert client.get(path).status_code == 200, path
    assert client.post(BACKTEST, json={"config": {"rebalance": "quarterly"}}).status_code == 200
    assert not [p.name for p in tmp_path.iterdir() if p.suffix in {".tmp", ".json"}]


def test_identical_saves_agree_on_one_record(tmp_path, monkeypatch, record):
    """同一决策同时算出两份，只有耗时和创建时间不同：谁先落库就都返回谁的。"""
    monkeypatch.setattr(store, "RUNS", tmp_path)
    together, original = threading.Barrier(4), store.atomic_write

    def slow_write(path, text):
        threading.Event().wait(0.05)
        original(path, text)

    monkeypatch.setattr(store, "atomic_write", slow_write)

    def save(runtime: float) -> float:
        together.wait(5)
        return store.save(record.model_copy(update={"engine_runtime_ms": runtime})).engine_runtime_ms

    with ThreadPoolExecutor(4) as pool:
        assert len(set(pool.map(save, (1.0, 2.0, 3.0, 4.0)))) == 1


@pytest.mark.parametrize("lock,write", [("outcomes.json", outcomes.store_pending), ("records", store.save)])
def test_writers_wait_for_another_process_to_finish(lock, write, tmp_path, monkeypatch, record):
    """命令行和网站可能同时写：文件锁被别人拿着时要等，不能各读各的，再互相覆盖账本或同一份记录。"""
    fcntl = pytest.importorskip("fcntl")
    monkeypatch.setattr(store, "RUNS", tmp_path)
    monkeypatch.setattr(outcomes, "OUTCOMES_PATH", tmp_path / "outcomes.json")
    with open(tmp_path / f"{lock}.lock", "a+b") as other, ThreadPoolExecutor(1) as pool:
        fcntl.flock(other, fcntl.LOCK_EX)
        waiting = pool.submit(write, record)
        threading.Event().wait(0.2)
        assert not waiting.done() and not list(tmp_path.glob("*.json"))
        fcntl.flock(other, fcntl.LOCK_UN)
        waiting.result(5)
    assert len(list(tmp_path.glob("*.json"))) == 1


def test_a_read_only_volume_still_serves_every_page(tmp_path, monkeypatch, record):
    """平台的卷变成只读：存下的记录照看，新的照算，只是存不进去。"""
    runs = tmp_path / "runs"
    monkeypatch.setattr(store, "RUNS", runs)
    monkeypatch.setattr(outcomes, "OUTCOMES_PATH", runs / "outcomes.json")
    store.save(record.model_copy(update={"engine_runtime_ms": 12345.0}))
    client = TestClient(main_module.app)
    for path in runs.iterdir():
        path.chmod(0o400)
    runs.chmod(0o500)
    try:
        if os.access(runs, os.W_OK):
            pytest.skip("管理员账号不受目录权限限制")
        for path in ("/api/overview", "/api/decisions", "/api/outcomes", "/api/outcomes?backfill=true"):
            assert client.get(path).status_code == 200, path
        for shown in (client.post(RUN, json={}), client.get("/api/overview")):
            assert shown.json()["engine_runtime_ms"] == 12345.0, "显示的仍是存下的那份"
        assert client.post(RUN, json=_settings(0.06)).status_code == 200
        monkeypatch.setattr(store, "RUNS", runs / "missing")
        assert client.get("/api/decisions").json() == []
    finally:
        runs.chmod(0o700)


def test_a_cache_that_cannot_be_touched_is_still_used(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS", tmp_path)
    store.write_json("backtest_x", {"n": 1})

    def refuse(*_args):
        raise PermissionError

    monkeypatch.setattr(store.os, "utime", refuse)
    assert store.derived("backtest_x", lambda: pytest.fail("读得到就不该重算")) == {"n": 1}


def test_a_record_evicted_while_someone_opens_it_is_simply_gone(monkeypatch):
    """查的时候还在、读的时候刚被淘汰：如实说没有，不说成“文件损坏”。"""
    monkeypatch.setattr(Path, "exists", lambda *_args, **_kwargs: True)
    gone = "dec_20260709_recovery_2026_d4e4feabcdefabcdef"
    assert store.get(gone) is None
    assert TestClient(main_module.app).get(f"/api/decisions/{gone}").status_code == 404


def test_the_old_record_stays_when_its_replacement_cannot_be_written(tmp_path, monkeypatch, record):
    """原先先把旧记录挪走再写新的：磁盘一满，自定义参数的旧链接就再也打不开。"""
    monkeypatch.setattr(store, "RUNS", tmp_path)
    old = store.save(record.model_copy(update={"engine_version": "v0"}))
    write = store.atomic_write

    def full(path, text):
        if path.name.startswith("dec_"):
            raise OSError(errno.ENOSPC, "No space left on device")
        write(path, text)

    monkeypatch.setattr(store, "atomic_write", full)
    with pytest.raises(OSError):
        store.save(record)
    assert store.get(record.decision_id) == old


def test_what_a_killed_process_left_half_written_is_cleaned_up(tmp_path):
    abandoned, in_progress = tmp_path / "a.json.1.abc123.tmp", tmp_path / "b.json.2.def456.tmp"
    for path in (abandoned, in_progress):
        path.write_text("{", encoding="utf-8")
    os.utime(abandoned, (1_000_000, 1_000_000))
    store.atomic_write(tmp_path / "x.json", "{}")
    assert {p.name for p in tmp_path.iterdir()} == {in_progress.name, "x.json"}


def test_same_id_from_other_inputs_answers_409(tmp_path, monkeypatch, record):
    monkeypatch.setattr(store, "RUNS", tmp_path)
    store.save(record.model_copy(update={"config": {**record.config, "target_vol": 0.07}}))
    refused = TestClient(main_module.app).post(RUN, json={})
    assert refused.status_code == 409
    assert refused.json()["detail"]["error_type"] == "DecisionIdCollision"
