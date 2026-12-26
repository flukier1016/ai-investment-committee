import shutil
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pandas as pd
import pytest

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))

from app.api import guard  # noqa: E402
from app.domain import market_data, pipeline  # noqa: E402
from app.domain.pipeline import run_decision  # noqa: E402
from app.schemas.config import AllocationConfig  # noqa: E402
from app.services import outcomes, store  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def isolated_runs(tmp_path_factory) -> Iterator[Path]:
    """整套测试写自己的临时目录：不污染、也不依赖本机 data/runs 里已有的记录和缓存。"""
    runs = tmp_path_factory.mktemp("runs")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(store, "RUNS", runs)
        patch.setattr(outcomes, "OUTCOMES_PATH", runs / "outcomes.json")
        yield runs


@pytest.fixture(autouse=True)
def fresh_rate_gate(monkeypatch) -> None:
    """每个测试各有自己的限流额度，结果不随运行顺序和前面调用了多少次接口而变。"""
    for name in ("compute_gate", "replay_gate"):
        used = getattr(guard, name)
        monkeypatch.setattr(guard, name, guard.RateGate(
            used.per_client, used.client_window, used.total, used.total_window))


@pytest.fixture(scope="session")
def config() -> AllocationConfig:
    return AllocationConfig()


@pytest.fixture(scope="session")
def record(config):
    return run_decision("recovery_2026", "2026-07-09", config)


@pytest.fixture(scope="session")
def record_stagflation(config):
    return run_decision("stagflation_2022", "2022-10-14", config)


def _clear_data_caches() -> None:
    for cached in (market_data._prices, market_data._macro, market_data._erp_inputs,
                   market_data.dataset_digest, pipeline._run_cached):
        cached.cache_clear()


@pytest.fixture
def rewrite_demo_data(tmp_path) -> Iterator[Callable[[str, Callable], None]]:
    """换掉某个输入文件再跑引擎：rewrite("market_prices.csv", lambda df: 新表)。

    只改临时副本；引擎的数据缓存前后都清空，不影响其他测试。
    """
    demo = tmp_path / "demo"
    shutil.copytree(market_data.DEMO, demo)

    def rewrite(name: str, change: Callable[[pd.DataFrame], pd.DataFrame]) -> None:
        dated = name != "macro.csv"
        frame = pd.read_csv(demo / name, index_col=0 if dated else None, parse_dates=dated)
        change(frame).to_csv(demo / name, index=dated)
        _clear_data_caches()

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(market_data, "DEMO", demo)
        _clear_data_caches()
        yield rewrite
    _clear_data_caches()
