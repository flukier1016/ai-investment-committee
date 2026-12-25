"""约束、舍入与再平衡的性质防线。

防止两类越界：投影解本身越界，以及“投影合规、落库舍入又把它推出界”。旧实现把
舍入残差一律加给最大权重资产，在单资产上限恰好绑定的配置下会越过上限。
所有上下限都在落库的 6 位小数上检查，用整数单位比较，不留容差。
"""

from __future__ import annotations

import math

import cvxpy as cp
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
    assert units["cash"] >= math.ceil(config.cash_floor * UNIT - 1e-3)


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


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_cash_floor_is_a_limit_not_just_a_starting_point(scenario):
    """配置页写的是“现金下限”：战术观点和债券底仓都不能把现金压到它下面。"""
    for cash, bond, single in ((0.30, 0.50, 0.10), (0.40, 0.50, 0.15), (0.15, 0.20, 0.10)):
        config = AllocationConfig(cash_floor=cash, bond_floor=bond, single_asset_cap=single)
        record = run_decision(scenario, SCENARIOS[scenario], config)
        _assert_within_limits(record.target_weights, config)
        assert record.prior.w_strategic["cash"] >= cash - 1e-6
        line = next(a for a in record.guardrail_actions if a.rule.startswith("cash_floor_"))
        assert line.rule == f"cash_floor_{pct_label(cash)}"
        assert line.detail.startswith(f"现金 {record.target_weights['cash']:.1%}，下限")
    # 债券底仓 60% 加现金下限 50% 超过 100%：说明原因，不悄悄放弃其中一条
    with pytest.raises(InfeasibleConstraintsError, match="现金下限"):
        run_decision(scenario, SCENARIOS[scenario], AllocationConfig(
            cash_floor=0.50, bond_floor=0.60, single_asset_cap=0.20))


@pytest.mark.parametrize("settings, reason, relaxed", [
    ({"single_asset_cap": 0.03}, "5 只债券按各自上限最多配到 15%，低于债券底仓 20%",
     {"single_asset_cap": 0.04}),
    ({"risk_caps_wan": {"cash": 100}}, "现金的敞口上限 2% 低于现金下限 5%",
     {"risk_caps_wan": {"cash": 250}}),
    ({"bond_floor": 0.6, "cash_floor": 0.45, "single_asset_cap": 0.5},
     "债券底仓 60% 加现金下限 45% 超过 100%", {"cash_floor": 0.4}),
    ({"risk_caps_wan": {"cash": 500}, "single_asset_cap": 0.03, "bond_floor": 0.1},
     "各项上限合计只有 88%，配不满 100%", {"single_asset_cap": 0.035}),
    ({"target_vol": 0.0005}, "高于目标波动率 0.05%", {"target_vol": 0.01}),
])
def test_infeasible_limits_name_the_one_that_does_not_fit(settings, reason, relaxed, sigma):
    """只说“约束无解”，填表的人不知道该松哪一条，说错了更糟：点到的那一条放宽就要有解。"""
    target = np.full(len(ORDER), 1 / len(ORDER))
    with pytest.raises(InfeasibleConstraintsError, match=reason):
        project(target, sigma, ORDER, AllocationConfig(**settings))
    config = AllocationConfig(**settings | relaxed)
    _assert_within_limits(round_within_constraints(project(target, sigma, ORDER, config), ORDER, config), config)


def test_rounding_never_takes_the_residual_below_the_cash_floor():
    config = AllocationConfig(cash_floor=0.40, bond_floor=0.20, single_asset_cap=0.15)
    weights = np.zeros(len(ORDER))
    weights[ORDER.index("cash")] = 0.40
    # 九个资产各 1/15：都舍入成 0.066667，合计多出 3 个单位；现金权重最大，却已经在下限上
    for name in ("cgb10y_fut", "cgb_1_3", "aaa_cp_3y", "gold", "usdcny", "eurusd", "spy",
                 "copper", "usdjpy"):
        weights[ORDER.index(name)] = 0.2 / 3
    rounded = round_within_constraints(weights, ORDER, config)
    _assert_within_limits(rounded, config)
    assert rounded["cash"] == 0.40


def test_projection_line_agrees_with_the_rules_it_summarises(config, sigma):
    """“已触发”和“未发生裁剪”不能同时出现：小幅越界也算裁剪。"""
    target = np.array([run_decision("labels", "2026-07-09", config).target_weights[a] for a in ORDER])
    gold = ORDER.index("gold")
    for overshoot in (0.0, 5e-5, 5e-3):
        # 其余资产等比缩小让出空间，别的约束都还有余量，只有单资产上限会被碰到
        moved = target * (1 - config.single_asset_cap - overshoot) / (1 - target[gold])
        moved[gold] = config.single_asset_cap + overshoot
        _, actions = apply_guardrails(moved, sigma, ORDER, config)
        by_rule = {a.rule: a.triggered for a in actions}
        assert by_rule["projection"] is by_rule["single_asset_cap_10%"] is (overshoot > 0)


def test_rounding_residual_never_pushes_a_full_group_over_its_limit():
    """最大权重的资产没到自己的上限，但它所在的股票桶已满：残差只能给别的资产。"""
    config = AllocationConfig(single_asset_cap=0.40, cn_equity_cap=0.35, bond_floor=0.20,
                              cash_floor=0.0)
    weights = np.zeros(len(ORDER))
    weights[ORDER.index("csi300")] = 0.35
    for name in ("cgb10y_fut", "cgb_1_3", "aaa_cp_3y"):
        weights[ORDER.index(name)] = 0.2166663
    rounded = round_within_constraints(weights, ORDER, config)
    _assert_within_limits(rounded, config)
    assert rounded["csi300"] == 0.35


def test_rounding_residual_skips_assets_that_are_already_full():
    """最大的几个资产都顶在 10% 上限：残差必须给仍有余量的资产。"""
    config = AllocationConfig(cash_floor=0.0)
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


def test_rounding_residual_goes_to_the_largest_holding_with_room():
    """多出的 1 个单位从现金里扣：对 40% 的仓位是四十万分之一，对最小的一只就大六倍。"""
    weights = _overweight(cgb10y_fut=0.1, cgb_1_3=0.1, aaa_cp_3y=0.1, gold=0.1,
                          spy=0.2 / 3, copper=0.2 / 3, lqd=0.2 / 3, cash=0.4)
    rounded = round_within_constraints(weights, ORDER, AllocationConfig())
    assert rounded["cash"] == 0.399999
    assert rounded["spy"] == rounded["copper"] == rounded["lqd"] == 0.066667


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


def _overweight(**weights) -> np.ndarray:
    target = np.zeros(len(ORDER))
    for asset, weight in weights.items():
        target[ORDER.index(asset)] = weight
    return target


def test_group_limits_are_enforced_by_the_projection_not_by_rounding(sigma):
    """原先少写一条分组上限也能过：舍入会悄悄把越界的几个百分点改回来，却不是最近的合规组合。"""
    config = AllocationConfig(cn_equity_cap=0.02, equity_class_cap=0.07, bond_floor=0.45)
    greedy = _overweight(csi300=0.1, csi500=0.1, spy=0.1, qqq=0.1, gold=0.1, wti=0.1, cash=0.4)
    held = dict(zip(ORDER, project(greedy, sigma, ORDER, config), strict=True))
    buckets = universe.aggregate_to_buckets(held)
    classes = universe.aggregate_to_classes(buckets)
    assert buckets["cn_equity"] == pytest.approx(0.02, abs=1e-6)
    assert classes["equity"] == pytest.approx(0.07, abs=1e-6)
    assert classes["bond"] == pytest.approx(0.45, abs=1e-6)
    # 换成越界的权重再舍入：必须报错，不能替投影遮掩
    with pytest.raises(ValueError, match="本身越界"):
        round_within_constraints(greedy, ORDER, config)


def test_a_risk_cap_can_only_tighten_the_asset_cap():
    """本金 5000 万：黄金敞口上限 100 万是 2%；沪铜 4000 万是 80%，仍受单资产 10% 约束。"""
    caps = dict(zip(ORDER, asset_caps(ORDER, AllocationConfig(
        risk_caps_wan={"gold": 100, "copper": 4000})), strict=True))
    assert caps["gold"] == pytest.approx(0.02)
    assert caps["copper"] == caps["silver"] == 0.10


@pytest.mark.parametrize("line", ["single_asset_cap", "cn_equity_cap", "equity_class_cap", "bond_floor",
                                  "cash_floor", "target_vol", "long_only"])
def test_each_rule_reports_only_its_own_line_and_only_when_crossed(line, sigma):
    """压在线上不算触发，越过 5 个基点就算；看的是投影之前的目标，别的规则不跟着亮。"""
    wanted = _overweight(csi300=0.05, csi500=0.03, spy=0.05, qqq=0.05, cgb10y_fut=0.09, cgb_1_3=0.09,
                         aaa_cp_3y=0.09, gold=0.10, cash=0.45)
    on_the_line = {"single_asset_cap": 0.10, "cn_equity_cap": 0.08, "equity_class_cap": 0.18, "bond_floor": 0.27,
                   "cash_floor": 0.45, "target_vol": math.sqrt(wanted @ sigma @ wanted)}
    roomy = {"single_asset_cap": 0.5, "cn_equity_cap": 0.5, "equity_class_cap": 0.9, "bond_floor": 0.05,
             "cash_floor": 0.01, "target_vol": 0.4}
    rules = {"cn_equity_cap": "max_cn_equity", "equity_class_cap": "max_equity", "target_vol": "vol_budget"}

    def lit(target, limits):
        _, actions = apply_guardrails(target, sigma, ORDER, AllocationConfig(**limits))
        return {a.rule.rsplit("_", 1)[0] if a.rule[-1] == "%" else a.rule for a in actions if a.triggered}

    if line == "long_only":
        crossed = wanted + _overweight(wti=-0.0005, cash=0.0005)
        assert lit(wanted, roomy) == set()
        assert lit(crossed, roomy) == {"long_only", "projection"}
        return
    step = 0.0005 if line.endswith("floor") else -0.0005
    assert lit(wanted, roomy | {line: on_the_line[line]}) == set()
    assert lit(wanted, roomy | {line: on_the_line[line] + step}) == {rules.get(line, line), "projection"}


def test_volatility_rule_reports_what_the_views_asked_for(config, sigma, record):
    """投影之后当然合规：规则是否触发要看投影之前。"""
    wanted = np.array([record.target_weights[a] for a in ORDER])
    asked = math.sqrt(wanted @ sigma @ wanted)
    for budget, triggered in ((asked * 1.05, False), (asked * 0.8, True)):
        final, actions = apply_guardrails(wanted, sigma, ORDER, config.model_copy(update={"target_vol": budget}))
        [rule] = [a for a in actions if a.rule.startswith("vol_budget_")]
        assert rule.triggered is triggered
        assert (f"裁剪前 {asked:.2%}" in rule.detail) is triggered
        assert math.sqrt(final @ sigma @ final) <= budget * (1 + 1e-5)


def test_fallback_solve_gives_the_same_answer(config, sigma, record, monkeypatch):
    """第一种写法数值失败时换第二种：两种写法必须是同一个问题。"""
    wanted = np.array([record.target_weights[a] for a in ORDER])
    tight = config.model_copy(update={"target_vol": 0.8 * math.sqrt(wanted @ sigma @ wanted)})
    usual = project(wanted, sigma, ORDER, tight)
    solve, attempts = cp.Problem.solve, []

    def first_attempt_fails(self, *args, **kwargs):
        attempts.append(1)
        if len(attempts) == 1:
            raise cp.SolverError("数值失败")
        return solve(self, *args, **kwargs)
    monkeypatch.setattr(cp.Problem, "solve", first_attempt_fails)
    np.testing.assert_allclose(project(wanted, sigma, ORDER, tight), usual, atol=2e-5)
    assert len(attempts) == 2


def test_distance_counts_correlations_and_a_small_ridge(config, sigma):
    """度量是 Σ + 0.002·I。用完整协方差核对最优性条件：没有碰到界限的资产，
    M(w − 目标) 必须是同一个数；碰到上限的更小，压在零上的更大。"""
    config = config.model_copy(update={"bond_floor": 0.0, "cash_floor": 0.0})  # 只留单资产上限和合计为 1
    target = _overweight(gold=0.2, silver=0.2, wti=0.1, cgb10y_fut=0.1, cgb_1_3=0.1, spy=0.05, cash=0.25)
    w = project(target, sigma, ORDER, config, vol_cap=False)
    pull = (sigma + 0.002 * np.eye(len(ORDER))) @ (w - target)
    caps = asset_caps(ORDER, config)
    free = (w > 1e-5) & (w < caps - 1e-5)
    assert free.sum() >= 5
    level = pull[free].mean()
    np.testing.assert_allclose(pull[free], level, atol=2e-7)
    assert (pull[w >= caps - 1e-5] <= level + 2e-7).all() and (w >= caps - 1e-5).any()
    assert (pull[w <= 1e-5] >= level - 2e-7).all() and (w <= 1e-5).any()


def test_projection_is_the_nearest_portfolio_not_just_a_compliant_one(config, sigma):
    """单资产上限加总和约束有闭式解：wᵢ = min(目标ᵢ − μ·(M⁻¹1)ᵢ, 上限)。

    用对角协方差、只让上限绑定，μ 由二分求出，与求解器逐资产对拍。
    """
    config = config.model_copy(update={"cash_floor": 0.0})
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
            "bond_floor_20%", "cash_floor_5%", "vol_budget_8%"} <= default


@pytest.mark.parametrize("band", [0.0, 0.015, 0.10])
def test_no_trade_band_decides_every_rebalance(band):
    """逐日独立重放：桶级最大偏离严格大于免交易带才换成理想权重，否则随价格漂移。"""
    asof = "2025-06-30"
    config = AllocationConfig(no_trade_band=band)
    report = run_daily(asof, config)
    prices, dates = _prices(), trading_dates()
    dates = dates[dates <= asof][-len(report["history"]):]
    held: dict[str, float] = {}
    trades, last_trade = 0, None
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
            held, trades, last_trade = dict(ideal), trades + 1, row["date"]
    assert report["rebalance_count"] == trades
    assert report["last_rebalance"] == last_trade, "窗口首日建仓不算调仓，没有调仓就是空"
    assert last_trade is None if band == 0.10 else last_trade is not None
    assert report["held_weights"] == pytest.approx(held, abs=1e-6)
    assert trades > 0 if band == 0.0 else trades < len(dates) - 1
