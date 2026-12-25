"""利差台口径防线：状态、腿、敞口、净值必须来自同一套仓位。

旧实现状态写“做收敛”（应当做空比价）时腿却显示做多分子，空仓策略也计入
总敞口，叠加净值按每个策略 100% 名义滚动。这里用手算路径和独立重放锁定。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from app.domain.market_data import _prices
from app.domain.spread_desk import (
    COST_PER_SIDE,
    GROSS_PER_STRATEGY,
    STRATEGIES,
    _leg_shares,
    _simulate,
    _zscore,
    desk_report,
)

HISTORY = ["2022-10-14", "2023-12-29", "2025-06-30", "2026-07-09"]
HALF = GROSS_PER_STRATEGY / 2
COST = COST_PER_SIDE * GROSS_PER_STRATEGY


def _run(z: list[float], long_ret: list[float], short_ret: list[float]):
    index = pd.bdate_range("2026-01-05", periods=len(z))
    returns = pd.DataFrame({"long": long_ret, "short": short_ret}, index=index)
    shares = pd.DataFrame(0.5, index=index, columns=["long", "short"])
    return _simulate(pd.Series(z, index=index), returns, shares)


def test_convergence_trade_matches_hand_calculation():
    """z=2 当日收盘做收敛：空 long 腿、多 short 腿；z 回到 0.4 当日收盘平仓。"""
    sim = _run(z=[0.0, 2.0, 1.0, 0.4, 0.0],
               long_ret=[0.0, 0.05, -0.02, 0.01, 0.30],
               short_ret=[0.0, 0.00, 0.01, 0.00, 0.30])
    assert list(sim.pnl) == pytest.approx([
        0.0,
        -COST,                                   # 开仓日只付成本，不吃当天 5% 的涨幅
        -HALF * -0.02 + HALF * 0.01,             # 比价回落，空 long 腿赚钱
        -HALF * 0.01 - COST,                     # 平仓日先结当天损益，再付成本
        0.0])                                    # 空仓不受后面 30% 波动影响
    assert (sim.position, sim.legs, len(sim.trades)) == (0, (0.0, 0.0), 1)
    assert sim.trades[0]["direction"] == "做收敛"
    assert sim.trades[0]["pnl_bps"] == pytest.approx(float(sim.pnl.sum()) * 10_000, abs=0.05)


def test_widening_trade_takes_the_opposite_legs():
    sim = _run(z=[0.0, -1.6, -1.2], long_ret=[0, 0, 0.02], short_ret=[0, 0, 0.0])
    assert sim.position == 1
    assert sim.legs == pytest.approx((HALF, -HALF))
    assert sim.pnl.iloc[-1] == pytest.approx(HALF * 0.02)


def test_jump_through_the_close_band_still_closes_the_trade():
    """z 一天之内从 2 跳到 −2：旧规则只看 |z|≤0.5，会一直拿着反向仓位。"""
    sim = _run(z=[2.0, -2.0, -2.0], long_ret=[0, 0, 0], short_ret=[0, 0, 0])
    assert [t["direction"] for t in sim.trades] == ["做收敛"]
    assert sim.position == 1, "次日按新信号重新开仓"


@pytest.mark.parametrize("asof", HISTORY)
def test_state_legs_and_exposure_describe_the_same_position(asof):
    report = desk_report(asof)
    signs = {"做收敛": -1, "做走阔": 1, "观望": 0}
    for s in report["strategies"]:
        long_leg, short_leg = s["legs"][s["long"]], s["legs"][s["short"]]
        assert np.sign(long_leg) == s["position"] == -np.sign(short_leg)
        assert abs(long_leg) + abs(short_leg) == pytest.approx(
            GROSS_PER_STRATEGY * abs(s["position"]), abs=1e-4)
        if s["state"] in signs:
            assert s["position"] == signs[s["state"]]
        if s["state"] in ("做收敛", "做走阔"):
            assert s["position"] * s["z"] < 0, "只逆着偏离方向开仓"
    legs = [v for s in report["strategies"] for v in s["legs"].values()]
    ledger, limits = report["overlay_ledger"], report["constraints"]
    assert ledger["gross_exposure"] == pytest.approx(sum(map(abs, legs)), abs=1e-3)
    assert ledger["net_exposure"] == pytest.approx(sum(legs), abs=1e-3)
    assert limits["within_gross_cap"] is (ledger["gross_exposure"] <= limits["gross_exposure_cap"])
    assert limits["within_risk_budget"] is (
        ledger["realized_vol"] <= limits["overlay_risk_budget"])
    assert ledger["realized_vol"] < 0.05, "每个策略 10% 名义，叠加波动不可能到两位数"


def test_open_position_pnl_can_be_replayed_from_prices_and_legs():
    """叠加净值最后一天的变化，必须等于昨日各腿乘以今日涨跌（当天无开平仓时）。"""
    prices = _prices()
    days = prices.loc["2026-03-02":"2026-04-10"].index
    reports = [desk_report(day.date().isoformat()) for day in days]
    replayed = 0
    for before, after, previous, today in zip(days, days[1:], reports, reports[1:]):
        if [s["position"] for s in previous["strategies"]] != [
                s["position"] for s in today["strategies"]]:
            continue
        move = prices.loc[after] / prices.loc[before] - 1
        expected = sum(leg * move[a] for s in previous["strategies"]
                       for a, leg in s["legs"].items())
        nav = today["overlay_ledger"]["nav"]
        assert nav[-1] / nav[-2] - 1 == pytest.approx(expected, abs=3e-5)
        replayed += 1
    assert replayed >= 15
    assert {s["id"] for s in STRATEGIES} == {s["id"] for s in today["strategies"]}


def test_positions_opened_before_the_window_are_not_forgotten():
    """窗口只截取展示：2021 年开的仓到 2022 年 10 月还拿着，不能因为窗口从空仓开始就漏掉。"""
    def cn_us(asof: str) -> dict:
        return next(s for s in desk_report(asof)["strategies"] if s["id"] == "s4_cn_us_10y")

    held = [cn_us(asof) for asof in ("2021-12-31", "2022-06-30", "2022-10-14")]
    assert all(s["position"] != 0 for s in held)
    trades = [s["recent_trades"][-1] for s in held]
    assert {t["opened"] for t in trades} == {trades[0]["opened"]}, "同一笔交易的开仓日不随 as-of 变"
    assert trades[0]["opened"] < "2021-12-31" and all(t["closed"] is None for t in trades)
    # 有未平仓交易的策略，最后一行就是它；空仓的策略每一行都已平仓
    for asof in HISTORY:
        for s in desk_report(asof)["strategies"]:
            is_open = [t["closed"] is None for t in s["recent_trades"]]
            assert is_open.count(True) == abs(s["position"]) and not any(is_open[:-1])


@pytest.mark.parametrize("earlier,later", [("2024-06-28", "2024-12-31"), ("2025-12-31", "2026-07-09")])
def test_past_trades_do_not_depend_on_when_you_look(earlier, later):
    before = {s["id"]: s["recent_trades"] for s in desk_report(earlier)["strategies"]}
    after = {s["id"]: s["recent_trades"] for s in desk_report(later)["strategies"]}
    shared = 0
    for name, trades in after.items():
        known = {t["opened"]: t for t in before[name] if t["closed"]}
        for trade in trades:
            if trade["opened"] in known:
                assert trade == known[trade["opened"]]
                shared += 1
    assert shared >= 1


def test_lower_volatility_leg_gets_the_larger_share():
    steps = np.where(np.arange(200) % 2, 1.0, -1.0)
    pair = pd.DataFrame({"calm": np.exp(np.cumsum(.01 * steps)), "wild": np.exp(np.cumsum(.03 * steps))})
    shares = _leg_shares(pair).iloc[-1]
    assert shares["calm"] == pytest.approx(0.75)
    assert shares["wild"] == pytest.approx(0.25)


@pytest.mark.parametrize("asof", HISTORY)
def test_annualised_return_follows_the_calendar(asof):
    """年化 = 窗口内损益合计 ÷ 日历年数，只算能算出 z 的日子；独立从价格重算。"""
    prices = _prices().loc[:asof]
    for row in desk_report(asof)["strategies"]:
        pair = prices[[row["long"], row["short"]]]
        z = _zscore(pair[row["long"]] / pair[row["short"]])
        pnl = _simulate(z, pair.pct_change().fillna(0.0), _leg_shares(pair)).pnl
        tradable = pnl[z.notna()].tail(504)
        years = (tradable.index[-1] - tradable.index[0]).days / 365.25
        assert row["trailing_2y"]["ann"] == pytest.approx(tradable.sum() / years, abs=6e-5)
        if row["trailing_2y"]["trades"]:
            assert np.sign(row["trailing_2y"]["ann"]) == np.sign(row["trailing_2y"]["sharpe"])
