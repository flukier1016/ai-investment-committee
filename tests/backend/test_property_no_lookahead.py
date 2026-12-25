"""无前视防线：t 日的决策只能依赖 t 日及以前可见的数据。

做法是反证：把 t 日之后的行情、ERP、宏观全部换成乱数，或者干脆删掉，
t 日的整份记录必须一字不差；再把 t 日当天的数据改掉，结果必须变，
证明前一个断言不是因为引擎根本没读这份数据。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.domain.backtest import run_backtest
from app.domain.daily import run_daily
from app.domain.market_data import load_slice
from app.domain.pipeline import run_decision
from app.domain.signals import clock_signal
from app.domain.spread_desk import desk_report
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


def test_backtest_history_does_not_change_when_later_prices_change(config, rewrite_demo_data):
    before = run_backtest(config)
    cutoff = before["rebalance_log"][30]["date"]

    def shift_levels(frame: pd.DataFrame) -> pd.DataFrame:
        """之后的价格每个资产各抬高或压低一档；幅度有限，后续期次的波动约束仍可行。"""
        later = frame.index > pd.Timestamp(cutoff)
        frame.loc[later] = frame.loc[later] * np.linspace(0.9, 1.1, frame.shape[1])
        return frame

    rewrite_demo_data("market_prices.csv", shift_levels)
    after = run_backtest(config)

    kept = before["dates"].index(cutoff) + 1
    assert after["dates"][:kept] == before["dates"][:kept]
    for name, nav in before["nav"].items():
        assert after["nav"][name][:kept] == nav[:kept], f"{name} 的历史净值被后来的价格改写"
        assert after["nav"][name][kept:] != nav[kept:], "对照：后面的净值应当随价格变化"
    assert after["rebalance_log"][:31] == before["rebalance_log"][:31]
