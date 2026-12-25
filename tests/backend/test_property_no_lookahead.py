"""无前视防线：t 日的决策只能依赖 t 日及以前可见的数据。

做法是反证：把 t 日之后的行情、ERP、宏观全部换成乱数，或者干脆删掉，
t 日的整份记录必须一字不差；再把 t 日当天的数据改掉，结果必须变，
证明前一个断言不是因为引擎根本没读这份数据。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.domain.backtest import run_backtest
from app.domain.daily import run_daily
from app.domain.market_data import PriceGapError, load_slice
from app.domain.pipeline import run_decision
from app.domain.signals import clock_signal, erp_signal
from app.domain.spread_desk import desk_report
from app.main import app
from app.services import outcomes, store
from app.services.weekly import build_weekly

RUNTIME_ONLY = {"engine_runtime_ms", "created_at"}


def _facts(record) -> dict:
    return record.model_dump(by_alias=True, exclude=RUNTIME_ONLY)


def _scramble(asof: str, *, include_asof: bool = False):
    """把 as-of 之后（可选含当日）的每个数乘以 0.5 至 2 倍的乱数。"""
    def change(frame: pd.DataFrame) -> pd.DataFrame:
        cutoff = pd.Timestamp(asof)
        rows = frame.index >= cutoff if include_asof else frame.index > cutoff
        noise = np.random.default_rng(11).uniform(0.5, 2.0, (int(rows.sum()), frame.shape[1]))
        frame.loc[rows] = frame.loc[rows].to_numpy() * noise
        return frame
    return change


def _scramble_macro(asof: str):
    def change(frame: pd.DataFrame) -> pd.DataFrame:
        hidden = pd.to_datetime(frame["publish_date"]) > pd.Timestamp(asof)
        frame.loc[hidden, "pmi_cn"] = 40.0
        frame.loc[hidden, "cpi_yoy_cn"] = 9.0
        return frame
    return change


@pytest.mark.parametrize("asof", ["2022-10-14", "2024-06-28", "2025-12-31"])
def test_decision_is_unchanged_when_the_future_is_scrambled_or_missing(
        asof, config, rewrite_demo_data):
    baseline = _facts(run_decision("no_lookahead", asof, config))

    for name in ("market_prices.csv", "erp_inputs.csv"):
        rewrite_demo_data(name, _scramble(asof))
    rewrite_demo_data("macro.csv", _scramble_macro(asof))
    assert _facts(run_decision("no_lookahead", asof, config)) == baseline

    for name in ("market_prices.csv", "erp_inputs.csv"):
        rewrite_demo_data(name, lambda df: df.loc[:asof])
    rewrite_demo_data("macro.csv", lambda df: df[df["publish_date"] <= asof])
    assert _facts(run_decision("no_lookahead", asof, config)) == baseline

    # 对照组：改掉 as-of 当天的收盘，结果必须变
    rewrite_demo_data("market_prices.csv", _scramble(asof, include_asof=True))
    assert _facts(run_decision("no_lookahead", asof, config)) != baseline


def test_decision_stamp_does_not_predate_the_prices_it_used(config):
    """当天的收盘价进了决策，时点就不能写成当天开盘；只写日期，不带钟点。"""
    asof = "2026-07-09"
    assert load_slice(asof).prices.index[-1] == pd.Timestamp(asof)
    assert run_decision("no_lookahead", asof, config).asof == asof


def test_macro_release_is_invisible_until_its_publish_date(config, rewrite_demo_data):
    release = load_slice("2024-06-28").macro.iloc[-1]
    published = pd.Timestamp(release["publish_date"])
    before = (published - pd.Timedelta(days=1)).date().isoformat()
    on_day = published.date().isoformat()

    def probabilities(asof: str) -> dict:
        return clock_signal(load_slice(asof), config)[1]["probs"]

    old_before, old_on_day = probabilities(before), probabilities(on_day)
    rewrite_demo_data("macro.csv", lambda df: df.assign(
        pmi_cn=df["pmi_cn"].where(df["month"] != release["month"], 40.0)))
    assert probabilities(before) == old_before, "发布前一天不得看到该月数据"
    assert probabilities(on_day) != old_on_day, "发布当天必须看到该月数据"


def test_reports_as_of_a_past_date_ignore_later_prices(config, rewrite_demo_data):
    asof = "2025-06-30"
    reports = {
        "spread_desk": lambda: desk_report(asof),
        "daily": lambda: run_daily(asof, config),
        "weekly": lambda: build_weekly("overheat_2025", asof, config),
    }
    baseline = {name: build() for name, build in reports.items()}
    rewrite_demo_data("market_prices.csv", _scramble(asof))
    for name, build in reports.items():
        assert build() == baseline[name], f"{name} 用到了 {asof} 之后的价格"


def _shift_levels(asof: str):
    """之后的价格每个资产各抬高或压低一档；幅度有限，后续期次的波动约束仍可行。"""
    def change(frame: pd.DataFrame) -> pd.DataFrame:
        later = frame.index > pd.Timestamp(asof)
        frame.loc[later] = frame.loc[later] * np.linspace(0.9, 1.1, frame.shape[1])
        return frame
    return change


def test_backtest_history_does_not_change_when_later_prices_change(config, rewrite_demo_data):
    before = run_backtest(config)
    cutoff = before["rebalance_log"][30]["date"]
    rewrite_demo_data("market_prices.csv", _shift_levels(cutoff))
    after = run_backtest(config)

    kept = before["dates"].index(cutoff) + 1
    assert after["dates"][:kept] == before["dates"][:kept]
    for name, nav in before["nav"].items():
        assert after["nav"][name][:kept] == nav[:kept], f"{name} 的历史净值被后来的价格改写"
        assert after["nav"][name][kept:] != nav[kept:], "对照：后面的净值应当随价格变化"
    assert after["rebalance_log"][:31] == before["rebalance_log"][:31]


PAGES = ("overview", "cockpit", "daily", "weekly-report", "spread-desk", "outcomes")
STORE_ONLY = {"engine_runtime_ms", "history_count", "system_health"}  # 耗时和存了多少条，与数据无关


@pytest.fixture
def open_pages(tmp_path, monkeypatch):
    """从空的存储目录开始，依次打开几个情景的六个页面；几个情景共用同一份缓存。"""
    client = TestClient(app)
    visits = iter(range(100))

    def one(scenario: str) -> dict[str, dict]:
        pages = {}
        for name in PAGES:
            response = client.get(f"/api/{name}", params={"scenario_id": scenario, "backfill": True})
            assert response.status_code == 200, f"{name}: {response.text}"
            pages[name] = {k: v for k, v in response.json().items() if k not in STORE_ONLY}
        return pages

    def open_(*scenarios: str) -> list[dict[str, dict]]:
        runs = tmp_path / f"runs_{next(visits)}"
        monkeypatch.setattr(store, "RUNS", runs)
        monkeypatch.setattr(outcomes, "OUTCOMES_PATH", runs / "outcomes.json")
        return [one(scenario) for scenario in scenarios]
    return open_


@pytest.mark.parametrize("scenario,asof", [("stagflation_2022", "2022-10-14"),
                                           ("overheat_2025", "2025-06-30")])
def test_every_page_of_a_past_scenario_ignores_later_data(
        scenario, asof, rewrite_demo_data, open_pages):
    """页面层也不能漏：换掉或删掉 as-of 之后的数据，历史情景的六个页面必须一字不差。"""
    [baseline] = open_pages(scenario)

    for name in ("market_prices.csv", "erp_inputs.csv"):
        rewrite_demo_data(name, _shift_levels(asof))
    rewrite_demo_data("macro.csv", _scramble_macro(asof))
    # 先看最新情景再看历史情景：缓存不分时点的话，后一个会拿到前一个的页面
    latest, changed = open_pages("recovery_2026", scenario)

    for name in ("market_prices.csv", "erp_inputs.csv"):
        rewrite_demo_data(name, lambda df: df.loc[:asof])
    rewrite_demo_data("macro.csv", lambda df: df[df["publish_date"] <= asof])
    [deleted] = open_pages(scenario)

    for name in PAGES:
        assert changed[name] != latest[name], "对照：两个情景的页面本来就不同"
        assert changed[name] == baseline[name], f"{name} 用到了 {asof} 之后的数据"
        if name == "outcomes":  # 数据停在月末时还不知道当天就是调仓日，待解算会少一期
            for page in (deleted, baseline):
                page[name] = {k: v for k, v in page[name].items() if not k.startswith("pending")}
        assert deleted[name] == baseline[name], f"{name} 依赖 {asof} 之后还有数据"


@pytest.mark.parametrize("offset", [0, 21, 273])
def test_a_gap_in_visible_prices_stops_the_decision(offset, config, rewrite_demo_data):
    """价格是核心输入：缺了就中止，不能拿第二天的价格补上再往下算。"""
    asof = "2024-06-28"
    day = load_slice(asof).prices.index[-1 - offset]
    rewrite_demo_data("market_prices.csv", lambda df: df.assign(gold=df["gold"].where(df.index != day)))
    with pytest.raises(PriceGapError, match=f"{day.date()} 的 gold"):
        run_decision("gap", asof, config)
    if not offset:  # 缺口在 as-of 之后，与当时的决策无关
        run_decision("gap", load_slice("2024-06-27").asof.date().isoformat(), config)


@pytest.mark.parametrize("name,column,age,method", [
    ("macro.csv", "pmi_cn", 1, "clock"), ("macro.csv", "cpi_yoy_cn", 1, "clock"),
    ("macro.csv", "pmi_cn", 4, "clock"), ("macro.csv", "cpi_yoy_cn", 4, "clock"),
    ("erp_inputs.csv", "csi300_ep", 1, "erp"), ("erp_inputs.csv", "cgb10y_yield", 1, "erp")])
def test_a_missing_reading_abstains_instead_of_guessing(
        name, column, age, method, config, rewrite_demo_data):
    """缺值和任何数比较都是假：不拦住的话，国债收益率缺一天，ERP 会从看多翻成看空。"""
    asof = "2022-10-14"
    visible = load_slice(asof).macro if name == "macro.csv" else load_slice(asof).erp
    row = visible.index[-age]
    rewrite_demo_data(name, lambda df: df.assign(**{column: df[column].where(df.index != row)}))
    record = run_decision("missing", asof, config)
    assert [d["input"] for d in record.degraded_inputs] == [method]
    signal = next(s for s in record.signals_by_id.values() if s.method == method)
    assert signal.view_type == "abstain"
    assert all(v["source_signal_ids"] != [signal.signal_id] for v in record.bl_inputs["views"])
    assert record.checks["weight_sum_assets"] == pytest.approx(1.0)


def test_days_without_a_reading_do_not_enter_the_erp_ranking(config, rewrite_demo_data):
    asof = "2022-10-14"
    full = load_slice(asof).erp
    missing = full.index[-60:-10:2]
    rewrite_demo_data("erp_inputs.csv", lambda df: df.assign(
        cgb10y_yield=df["cgb10y_yield"].where(~df.index.isin(missing))))
    gap = (full["csi300_ep"] - full["cgb10y_yield"]).drop(missing)
    signal, detail = erp_signal(load_slice(asof), config)
    assert detail["percentile"] == pytest.approx((gap <= gap.iloc[-1]).mean())
    assert signal.params["percentile_observations"] == len(gap)
