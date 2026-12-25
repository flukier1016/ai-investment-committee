"""约束、舍入与再平衡的性质防线。

防止两类越界：投影解本身越界，以及“投影合规、落库舍入又把它推出界”。旧实现把
舍入残差一律加给最大权重资产，在单资产上限恰好绑定的配置下会越过上限。
所有上下限都在落库的 6 位小数上检查，用整数单位比较，不留容差。
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from app.domain import universe
from app.domain.covariance import shrunk_covariance
from app.domain.daily import _drift_weights, run_daily
from app.domain.guardrails import (
    METRIC_RIDGE,
    InfeasibleConstraintsError,
    apply_guardrails,
    asset_caps,
    pct_label,
    project,
    round_within_constraints,
)
from app.domain.market_data import _prices, load_slice, trading_dates
from app.domain.pipeline import run_decision, run_decision_cached
from app.schemas.config import AllocationConfig

SCENARIOS = {"recovery_2026": "2026-07-09", "overheat_2025": "2025-06-30",
             "stagflation_2022": "2022-10-14"}
ORDER = universe.asset_ids()
UNIT = 1_000_000


def _units(value: float) -> int:
    return round(value * UNIT)


def _assert_within_limits(weights: dict[str, float], config: AllocationConfig) -> None:
    units = {a: _units(w) for a, w in weights.items()}
    assert all(weights[a] == u / UNIT for a, u in units.items()), "落库权重必须恰为 6 位小数"
    assert sum(units.values()) == UNIT
    assert min(units.values()) >= 0
    for asset, cap in zip(ORDER, asset_caps(ORDER, config), strict=True):
        assert units[asset] <= math.floor(cap * UNIT + 1e-3), f"{asset} 越过单资产上限"
    buckets = universe.aggregate_to_buckets(weights)
    classes = universe.aggregate_to_classes(buckets)
    assert _units(buckets["cn_equity"]) <= math.floor(config.cn_equity_cap * UNIT + 1e-3)
    assert _units(classes["equity"]) <= math.floor(config.equity_class_cap * UNIT + 1e-3)
    assert _units(classes["bond"]) >= math.ceil(config.bond_floor * UNIT - 1e-3)


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_persisted_weights_never_cross_a_limit(scenario):
    """上限、下限取会恰好绑定的组合；每个情景 36 组，全部逐单位检查。"""
    checked = 0
    for single in (0.08, 0.10, 0.15):
        for bond in (0.20, 0.35):
            for equity, cn_equity in ((0.60, 0.35), (0.06, 0.03)):
                for vol in (0.03, 0.05, 0.08):
                    config = AllocationConfig(
                        single_asset_cap=single, bond_floor=bond, equity_class_cap=equity,
                        cn_equity_cap=cn_equity, target_vol=vol)
                    try:
                        record = run_decision(scenario, SCENARIOS[scenario], config)
                    except InfeasibleConstraintsError:
                        continue
                    checked += 1
                    _assert_within_limits(record.target_weights, config)
                    assert record.checks["portfolio_vol"] <= vol + 1e-4
                    assert record.checks["attribution_closure"] is True
                    assert record.checks["attribution_residual_max"] < 1e-5
    assert checked >= 30, "对照：绝大多数组合应当可行"


@pytest.mark.parametrize("scenario,target_vol", [
    ("stagflation_2022", 0.0095), ("overheat_2025", 0.008), ("recovery_2026", 0.0095)])
def test_tight_volatility_budget_is_solved_not_crashed(scenario, target_vol):
    """波动预算绑得很紧仍有合规组合：求解器数值失败时必须换写法解出来，不能变成 500。"""
    config = AllocationConfig(target_vol=target_vol)
    record = run_decision(scenario, SCENARIOS[scenario], config)
    _assert_within_limits(record.target_weights, config)
    assert record.checks["portfolio_vol"] <= target_vol + 1e-4
    assert record.checks["attribution_closure"] is True


@pytest.mark.parametrize("target_vol", [0.010, 0.015, 0.020])
def test_backtest_survives_a_tight_volatility_budget(target_vol):
    from app.domain.backtest import _compute
    result = _compute(AllocationConfig(target_vol=target_vol))
    assert len(result["nav"]["committee"]) == len(result["dates"])
    assert np.isfinite(result["nav"]["committee"]).all()


def test_rounding_residual_never_pushes_a_full_group_over_its_limit():
    """最大权重的资产没到自己的上限，但它所在的股票桶已满：残差只能给别的资产。"""
    config = AllocationConfig(single_asset_cap=0.40, cn_equity_cap=0.35, bond_floor=0.20)
    weights = np.zeros(len(ORDER))
    weights[ORDER.index("csi300")] = 0.35
    for name in ("cgb10y_fut", "cgb_1_3", "aaa_cp_3y"):
        weights[ORDER.index(name)] = 0.2166663
    rounded = round_within_constraints(weights, ORDER, config)
    _assert_within_limits(rounded, config)
    assert rounded["csi300"] == 0.35


def test_rounding_residual_skips_assets_that_are_already_full():
    """最大的几个资产都顶在 10% 上限：残差必须给仍有余量的资产。"""
    config = AllocationConfig()
    weights = np.zeros(len(ORDER))
    full = [ORDER.index(a) for a in ("cgb10y_fut", "cgb_1_3", "aaa_cp_3y", "gold", "usdcny",
                                     "eurusd", "usdjpy", "gbpusd")]
    weights[full] = 0.1
    # 3 个资产各 1/15：各舍入成 0.066667，合计多出 1 个单位
    for name in ("spy", "copper", "lqd"):
        weights[ORDER.index(name)] = 0.2 / 3
    rounded = round_within_constraints(weights, ORDER, config)
    _assert_within_limits(rounded, config)
    assert all(rounded[ORDER[i]] <= 0.1 for i in full)


def test_rounding_repairs_group_limits_or_fails_loudly():
    # 权益大类上限 6%：四个资产各 1.5000006% 会被舍入成 1.500001%，合计越界
    config = AllocationConfig(equity_class_cap=0.06, bond_floor=0.2)
    weights = np.zeros(len(ORDER))
    for name in ("csi300", "spy", "qqq", "ewj"):
        weights[ORDER.index(name)] = 0.0150000 + 6e-7
    for name in ("cgb10y_fut", "cgb_1_3"):
        weights[ORDER.index(name)] = 0.1
    weights[ORDER.index("cash")] = 1 - weights.sum()
    _assert_within_limits(round_within_constraints(weights, ORDER, config), config)
    # 五只债券全在 4% 上限，却要求 25% 底仓：没有合法解，必须报错而不是硬塞
    tight = AllocationConfig(single_asset_cap=0.04, bond_floor=0.25)
    with pytest.raises(InfeasibleConstraintsError, match="债券底仓"):
        round_within_constraints(np.full(len(ORDER), 1 / len(ORDER)), ORDER, tight)


@pytest.fixture(scope="module")
def sigma(config):
    return shrunk_covariance(load_slice("2026-07-09").prices, ORDER,
                             config.cov_window_days, config.shrinkage)


def test_projection_leaves_feasible_portfolios_untouched_and_is_idempotent(
        record, config, sigma):
    """可行组合的投影就是它自己。旧求解在这里会挪动 2 个基点，并记成风控动作。"""
    feasible = np.array([record.target_weights[a] for a in ORDER])
    projected, actions = apply_guardrails(feasible, sigma, ORDER, config)
    np.testing.assert_allclose(projected, feasible, atol=1e-6)
    assert not any(a.triggered for a in actions)

    # 越界目标：投影后全部合规，再投影一次不再移动
    greedy = np.zeros(len(ORDER))
    greedy[ORDER.index("csi300")] = 0.7
    greedy[ORDER.index("wti")] = 0.3
    once, actions = apply_guardrails(greedy, sigma, ORDER, config)
    assert any(a.triggered for a in actions)
    assert once.max() <= config.single_asset_cap + 1e-6 or ORDER[int(once.argmax())] == "cash"
    assert float(np.sqrt(once @ sigma @ once)) <= config.target_vol + 1e-6
    np.testing.assert_allclose(project(once, sigma, ORDER, config), once, atol=1e-6)


def test_projection_is_the_nearest_portfolio_not_just_a_compliant_one(config, sigma):
    """单资产上限加总和约束有闭式解：wᵢ = min(目标ᵢ − μ·(M⁻¹1)ᵢ, 上限)。

    用对角协方差、只让上限绑定，μ 由二分求出，与求解器逐资产对拍。
    """
    diagonal = np.diag(np.diag(sigma))
    target = np.full(len(ORDER), 0.7 / (len(ORDER) - 2))
    target[[ORDER.index("cgb10y_fut"), ORDER.index("gold")]] = 0.15
    pull = 1.0 / (np.diag(diagonal) + METRIC_RIDGE)
    caps = asset_caps(ORDER, config)
    low, high = -1.0, 1.0
    for _ in range(200):
        middle = (low + high) / 2
        total = np.minimum(target - middle * pull, caps).sum()
        low, high = (middle, high) if total > 1 else (low, middle)
    expected = np.minimum(target - low * pull, caps)
    assert expected.min() > 0
    np.testing.assert_allclose(
        project(target, diagonal, ORDER, config, vol_cap=False), expected, atol=1e-6)


def test_guardrail_labels_state_the_configured_limit_exactly():
    assert [pct_label(v) for v in (0.1, 0.075, 0.0525, 1.0)] == ["10%", "7.5%", "5.25%", "100%"]
    actions = run_decision("labels", "2026-07-09", AllocationConfig(
        single_asset_cap=0.125, target_vol=0.075)).guardrail_actions
    rules = {a.rule for a in actions}
    assert {"single_asset_cap_12.5%", "vol_budget_7.5%"} <= rules
    # 默认配置的规则标识不变，旧记录和前端引用继续有效
    default = {a.rule for a in run_decision("labels", "2026-07-09", AllocationConfig())
               .guardrail_actions}
    assert {"single_asset_cap_10%", "max_cn_equity_35%", "max_equity_60%",
            "bond_floor_20%", "vol_budget_8%"} <= default


@pytest.mark.parametrize("band", [0.0, 0.015, 0.10])
def test_no_trade_band_decides_every_rebalance(band):
    """逐日独立重放：桶级最大偏离严格大于免交易带才换成理想权重，否则随价格漂移。"""
    asof = "2025-06-30"
    config = AllocationConfig(no_trade_band=band)
    report = run_daily(asof, config)
    prices, dates = _prices(), trading_dates()
    dates = dates[dates <= asof][-len(report["history"]):]
    held: dict[str, float] = {}
    trades = 0
    for i, (day, row) in enumerate(zip(dates, report["history"], strict=True)):
        ideal = run_decision_cached("daily", day.date().isoformat(), config,
                                    mode="daily").target_weights
        if i == 0:
            held = dict(ideal)
            continue
        held = _drift_weights(prices, held, dates[i - 1], day)
        assert sum(held.values()) == pytest.approx(1.0, abs=1e-12)
        gap_ideal, gap_held = map(universe.aggregate_to_buckets, (ideal, held))
        drift = max(abs(gap_ideal[b] - gap_held[b]) for b in gap_ideal)
        assert row["max_drift"] == round(drift, 5)
        assert row["rebalanced"] is (drift > band)
        if drift > band:
            held, trades = dict(ideal), trades + 1
    assert report["rebalance_count"] == trades
    assert report["held_weights"] == pytest.approx(held, abs=1e-6)
    assert trades > 0 if band == 0.0 else trades < len(dates) - 1
