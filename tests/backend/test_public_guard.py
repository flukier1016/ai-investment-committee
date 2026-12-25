"""公网演示防护：限流、请求体上限、重算排队，以及各类文件的存储上限和损坏处理。"""

import os
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.api import guard
from app.services import outcomes, store


def test_rate_gate_limits_per_client_and_in_total():
    g = guard.RateGate(per_client=2, client_window=600, total=3, total_window=3600)
    assert g.take("a") is None and g.take("a") is None
    assert "同一来源" in g.take("a")
    assert g.take("b") is None
    assert "全站" in g.take("c")


def test_compute_posts_get_429_after_limit_but_reads_still_work(monkeypatch):
    monkeypatch.setattr(main_module, "compute_gate", guard.RateGate(2, 600, 100, 3600))
    client = TestClient(main_module.app)
    first = [client.post("/api/__probe__", json={}).status_code for _ in range(2)]
    assert 429 not in first
    blocked = client.post("/api/__probe__", json={})
    assert blocked.status_code == 429 and blocked.headers["Retry-After"] == "60"
    assert client.post("/api/__probe__", json={}, headers={"X-Forwarded-For": "203.0.113.9"}).status_code != 429
    assert client.get("/api/health").status_code == 200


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
    now[0] = 100.0
    assert g.take("f") is None
    assert set(g._by_client) == {"f"}, "窗口外的来源已清掉"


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


def test_body_arriving_in_pieces_is_reassembled():
    response = TestClient(main_module.app).post(
        "/api/decisions/run", content=_chunks(3), headers={"content-type": "application/json"})
    assert response.status_code == 200, "没超限的分块请求照常处理，未知字段忽略"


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
    monkeypatch.setattr(store, "_derived_queue", threading.BoundedSemaphore(1))
    assert store._derived_queue.acquire(blocking=False)
    client = TestClient(main_module.app)
    refused = client.post("/api/backtest/run", json={})
    assert refused.status_code == 503 and refused.headers["Retry-After"] == "10"
    assert refused.json()["detail"]["error_type"] == "Busy"
    assert client.get("/api/health").status_code == 200
    store._derived_queue.release()
    with pytest.raises(ZeroDivisionError):
        store.derived("backtest_y", lambda: 1 / 0)
    assert store.derived("backtest_y", lambda: {"n": 1}) == {"n": 1}, "计算失败也要归还名额"


def test_index_reads_each_record_once(tmp_path, monkeypatch, record):
    monkeypatch.setattr(store, "RUNS", tmp_path)
    store.save(record)
    first = store.list_index()
    assert [row["decision_id"] for row in first] == [record.decision_id]
    with monkeypatch.context() as patch:
        patch.setattr(store.json, "loads", lambda *_: pytest.fail("没变的记录不该重读"))
        assert store.list_index() == first
    (tmp_path / f"{record.decision_id}.json").unlink()
    assert store.list_index() == [], "淘汰的记录立刻从索引消失"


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
