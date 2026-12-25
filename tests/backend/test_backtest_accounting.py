"""回测与行情口径防线。

防止三个已经发生过的口径错误：净值没有 1.0 起点（首日亏损不计入回撤）、
数据末日被当成调仓日（没有持有期却计入换手）、年内涨跌用当年首个交易日
做基数。另外锁定换手、成本和缓存键的定义。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.domain import market_data, versioning
from app.domain import universe
from app.domain.backtest import _benchmark_weights, _metrics, _nav, _turnover, run_backtest
from app.domain.market_data import _prices
from app.domain.pipeline import run_decision_cached
from app.main import app
from app.schemas.config import AllocationConfig


@pytest.fixture(scope="module")
def backtest(config):
    return run_backtest(config)


def test_nav_starts_at_one_and_first_day_loss_counts_as_drawdown(backtest):
    nav = _nav(pd.Series([-0.02, 0.01]), pd.Timestamp("2026-01-02"))
    assert list(nav) == pytest.approx([1.0, 0.98, 0.9898])
    assert (nav / nav.cummax() - 1).min() == pytest.approx(-0.02)
    for name, series in backtest["nav"].items():
        assert series[0] == 1.0, name
    assert backtest["dates"][0] == backtest["rebalance_log"][0]["date"]
    worst = {m["strategy"]: m["max_drawdown"] for m in backtest["metrics"]}
    assert worst["committee"] == pytest.approx(min(backtest["drawdown"]), abs=1e-4)


@pytest.mark.parametrize("frequency", ["weekly", "monthly", "quarterly"])
def test_every_rebalance_has_a_holding_period(frequency):
    from app.domain.backtest import _rebalance_dates
    dates = _rebalance_dates(frequency)
    assert dates == sorted(set(dates))
    assert dates[-1] < _prices().index[-1]


@pytest.mark.parametrize("book", ["committee", "risk_parity_only"])
def test_holding_period_turnover_and_cost_match_an_independent_replay(book, config, backtest):
    """用行情表和落库权重重算第二期：买入持有收益、漂移后换手、成本扣在次日。
    只做底仓的对照组合付的是它自己的换手成本，不是委员会组合的。"""
    prices, log = _prices(), backtest["rebalance_log"]
    first, second, third = (pd.Timestamp(log[i]["date"]) for i in range(3))
    records = [run_decision_cached("backtest", d.date().isoformat(), config, mode="backtest") for d in (first, second)]
    w1, w2 = (pd.Series(r.target_weights if book == "committee" else r.prior.w_strategic) for r in records)
    grown = w1 * prices.loc[second, w1.index] / prices.loc[first, w1.index]
    turnover = (w2 - grown / grown.sum()).abs().sum()
    cost = turnover * config.cost_bps_per_side / 10_000
    if book == "committee":
        assert log[1]["turnover"] == round(turnover, 4)
        assert log[1]["cost_bps"] == round(cost * 10_000, 1)

    nav = dict(zip(backtest["dates"], backtest["nav"][book], strict=True))
    assert nav[log[1]["date"]] == pytest.approx(grown.sum(), abs=2e-5)
    window = prices.loc[second:third]
    held = (window[w2.index] / window[w2.index].iloc[0] * w2).sum(axis=1)
    next_day = window.index[1].date().isoformat()
    assert nav[next_day] / nav[log[1]["date"]] == pytest.approx(held.iloc[1] - cost, abs=3e-5)


def test_annualised_figures_follow_the_calendar(backtest):
    """数据每年约 261 行，按 252 行一年折算会把等权 2023 年的 −11.42% 写成 −11.09%。"""
    navs = {name: pd.Series(values, index=pd.to_datetime(backtest["dates"]))
            for name, values in backtest["nav"].items()}
    folds = {f["year"]: f for f in backtest["walk_forward"]["folds"]}
    for year in (2023, 2024, 2025):  # 完整自然年：折收益就是当年收益，不再折算
        for key, name in (("committee_ann", "committee"), ("bm_equal_ann", "bm_equal")):
            nav = navs[name]
            actual = nav.loc[:str(year)].iloc[-1] / nav.loc[:str(year - 1)].iloc[-1] - 1
            assert folds[year][key] == pytest.approx(actual, abs=1.5e-4)
    last, first = navs["committee"].index[-1], navs["committee"].index[0]
    for row in backtest["metrics"]:
        growth = navs[row["strategy"]].iloc[-1]
        assert row["ann_return"] == pytest.approx(
            growth ** (365.25 / (last - first).days) - 1, abs=1e-4)
    # 不满一年的两端按日历天数折算
    nav = navs["bm_equal"]
    share = (last - pd.Timestamp(last.year, 1, 1)).days / 365
    part = nav.iloc[-1] / nav.loc[:str(last.year - 1)].iloc[-1]
    assert folds[last.year]["bm_equal_ann"] == pytest.approx(part ** (1 / share) - 1, abs=3e-4)


def test_performance_figures_follow_their_textbook_definitions():
    """两年里先跌一成、再涨到 1.21，现金每年 2%：年化 10%，波动按 √252，夏普减现金，Calmar 除以回撤。"""
    days = pd.date_range("2024-01-01", "2025-12-31", freq="D")
    steps = np.r_[np.linspace(0, np.log(0.9), 100), np.linspace(np.log(0.9), np.log(1.21), len(days) - 100)]
    nav = pd.Series(np.exp(steps), index=days)
    years = (days[-1] - days[0]).days / 365.25
    cash = pd.Series(1.02 ** ((days - days[0]).days / 365.25), index=days)
    row = _metrics(nav, cash)
    annual = 1.21 ** (1 / years) - 1
    daily = nav.to_numpy()[1:] / nav.to_numpy()[:-1] - 1
    volatility = np.sqrt(((daily - daily.mean()) ** 2).sum() / (len(daily) - 1)) * 252 ** 0.5
    assert row["ann_return"] == pytest.approx(annual, abs=5e-5)
    assert row["ann_vol"] == pytest.approx(volatility, abs=5e-5)
    assert row["sharpe"] == pytest.approx((annual - 0.02) / volatility, abs=5e-3)
    assert row["max_drawdown"] == pytest.approx(-0.1, abs=5e-5)
    assert row["calmar"] == pytest.approx(annual / 0.1, abs=5e-3)


def test_benchmarks_are_what_their_names_say():
    weights = _benchmark_weights()
    classes = {a: universe.class_of_bucket()[b] for a, b in universe.bucket_of().items()}
    for name, split in (("bm_6040", {"equity": 0.6, "bond": 0.4}), ("cash", {"cash": 1.0})):
        held = {c: sum(w for a, w in weights[name].items() if classes[a] == c) for c in split}
        assert held == pytest.approx(split), name
        assert sum(weights[name].values()) == pytest.approx(1.0)
    assert weights["bm_equal"] == pytest.approx(dict.fromkeys(universe.risky_asset_ids(), 1 / 26))


def test_annual_turnover_adds_up_the_log(backtest):
    log = backtest["rebalance_log"]
    years = (pd.Timestamp(backtest["dates"][-1]) - pd.Timestamp(backtest["dates"][0])).days / 365.25
    assert backtest["ann_turnover"] == pytest.approx(sum(row["turnover"] for row in log) / years, abs=2e-3)
    assert backtest["avg_rebalance_turnover"] == pytest.approx(
        np.mean([row["turnover"] for row in log[1:]]), abs=1e-4)


def test_turnover_is_two_sided_and_first_build_is_free():
    assert _turnover({"a": 0.6, "b": 0.4}, None) == 0.0
    assert _turnover({"a": 0.6, "b": 0.4}, {"a": 0.5, "b": 0.5}) == pytest.approx(0.2)
    assert _turnover({"a": 1.0}, {"b": 1.0}) == pytest.approx(2.0), "卖出已剔除的资产也算换手"


def test_higher_costs_never_improve_any_strategy():
    final = {bps: run_backtest(AllocationConfig(cost_bps_per_side=bps))["nav"]
             for bps in (0.0, 10.0, 50.0)}
    for name in ("committee", "risk_parity_only", "bm_6040", "bm_equal"):
        assert final[0.0][name][-1] > final[10.0][name][-1] > final[50.0][name][-1], name
    assert final[0.0]["cash"] == final[50.0]["cash"], "现金基准没有换手，不应付成本"


def test_cache_key_changes_with_config_data_and_engine(monkeypatch, rewrite_demo_data):
    payload = AllocationConfig().fingerprint_payload()
    key = versioning.result_cache_key("backtest", payload)
    assert key == versioning.result_cache_key("backtest", dict(reversed(payload.items())))
    assert key != versioning.result_cache_key("daily", payload)
    assert key != versioning.result_cache_key("backtest", {**payload, "tau": 0.06})
    with monkeypatch.context() as patch:
        patch.setattr(versioning, "ENGINE_VERSION", "v0")
        assert key != versioning.result_cache_key("backtest", payload)
    # 只改很早以前的一个价格：决策指纹看不出来，缓存键必须看得出来
    rewrite_demo_data("market_prices.csv", lambda df: df.assign(
        gold=df["gold"].where(df.index != df.index[5], df["gold"] * 1.01)))
    assert key != versioning.result_cache_key("backtest", payload)
    assert len(market_data.dataset_digest()) == 64


@pytest.mark.parametrize("scenario,asof", [("recovery_2026", "2026-07-09"),
                                           ("stagflation_2022", "2022-10-14")])
def test_cockpit_uses_previous_year_close_and_never_shows_later_nav(scenario, asof):
    data = TestClient(app).get("/api/cockpit", params={"scenario_id": scenario}).json()
    prices = _prices().loc[:asof]
    year_end = prices.loc[:f"{int(asof[:4]) - 1}-12-31"].iloc[-1]
    for row in data["market_snapshot"]:
        expected = prices[row["id"]].iloc[-1] / year_end[row["id"]] - 1
        assert row["ytd"] == pytest.approx(expected, abs=5e-5), row["id"]
    assert data["nav"]["dates"][-1] <= asof
    assert len(data["nav"]["dates"]) == len(data["nav"]["committee"]) == len(data["nav"]["bm_6040"])
