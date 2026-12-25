"""Risk Parity 数学性质防线。

防止求解器悄悄停在半路：旧实现用数值梯度的 L-BFGS-B 且不检查收敛，风险贡献
误差到 1e-5 量级，协方差换个单位权重就会变。这里锁定预算相等、合计为 1、
整体缩放不变、特殊情形的闭式解，以及底仓如实披露投影后的风险贡献。
"""

from __future__ import annotations

import math
import statistics

import numpy as np
import pandas as pd
import pytest

from app.domain import universe
from app.domain.covariance import shrunk_covariance
from app.domain.market_data import load_slice
from app.domain.risk_parity import (
    INTRA_BUCKET_CAP,
    RISK_BUDGETS,
    _capped_inverse_vol,
    _risk_budget_weights,
    risk_contributions,
    strategic_weights,
)
from app.schemas.config import AllocationConfig


def _random_covariance(rng: np.random.Generator, n: int) -> np.ndarray:
    """波动率跨约 50 倍、相关性任意的正定协方差。"""
    factor = rng.normal(size=(n, n + 3))
    scale = np.diag(np.exp(rng.uniform(-3, 1, n)))
    return scale @ factor @ factor.T @ scale / (n + 3)


@pytest.mark.parametrize("seed", range(25))
def test_risk_contributions_equal_budgets_and_weights_sum_to_one(seed):
    rng = np.random.default_rng(seed)
    n = int(rng.integers(2, 9))
    sigma, budgets = _random_covariance(rng, n), rng.dirichlet(np.ones(n) * 3)
    weights = _risk_budget_weights(sigma, budgets)
    assert weights.sum() == pytest.approx(1.0, abs=1e-12)
    assert (weights > 0).all()
    np.testing.assert_allclose(risk_contributions(weights, sigma), budgets, atol=1e-10)


@pytest.mark.parametrize("scale", [1e-6, 1 / 252, 1e-2, 1e2, 1e6])
def test_weights_do_not_change_when_covariance_is_rescaled(scale):
    sigma = _random_covariance(np.random.default_rng(7), 6)
    budgets = np.array(list(RISK_BUDGETS.values()))
    np.testing.assert_allclose(_risk_budget_weights(sigma * scale, budgets),
                               _risk_budget_weights(sigma, budgets), atol=1e-12)


def test_covariance_matches_a_hand_calculation():
    """窗口、对数收益、ddof、年化、收缩方向、现金方差下限逐项对拍，不借用引擎自己的函数。"""
    moves = {"stock": [.05, -.04, .01, -.02, .015, .03, -.01],
             "bond": [-.01, .02, .002, -.001, .003, -.002, .001], "cash": [0.0] * 7}
    prices = pd.DataFrame({a: 100 * np.cumprod([1.0, *(1 + r for r in rs)]) for a, rs in moves.items()})
    window, shrinkage = 5, 0.2
    recent = {a: [math.log(1 + r) for r in rs[-window:]] for a, rs in moves.items()}
    sigma = shrunk_covariance(prices, ["stock", "bond", "cash"], window, shrinkage)
    assert sigma[0, 0] == pytest.approx(252 * statistics.variance(recent["stock"]), rel=1e-9)
    assert sigma[0, 1] == sigma[1, 0] == pytest.approx(
        (1 - shrinkage) * 252 * statistics.covariance(recent["stock"], recent["bond"]), rel=1e-9)
    assert sigma[2, 2] == 1e-8


def test_strategic_budget_is_a_quarter_per_class_split_evenly():
    """V3 规格的风险预算与桶内上限：改动它们是改方法，不是调参。"""
    assert RISK_BUDGETS == {"cn_equity": .125, "foreign_equity": .125, "cn_bond": .125,
                            "foreign_bond": .125, "commodity": .25, "fx": .25}
    assert INTRA_BUCKET_CAP == 0.50


def test_equal_budgets_match_closed_forms():
    # 两资产等预算：权重与相关系数无关，恒为波动率倒数之比（20% 与 5% → 1:4）
    for rho in (-0.9, 0.0, 0.6):
        sigma = np.array([[0.04, rho * 0.01], [rho * 0.01, 0.0025]])
        np.testing.assert_allclose(_risk_budget_weights(sigma, np.array([0.5, 0.5])),
                                   [0.2, 0.8], atol=1e-10)
    # 对角协方差：wᵢ ∝ √bᵢ / σᵢ
    vols, budgets = np.array([0.1, 0.2, 0.4]), np.array([0.5, 0.3, 0.2])
    expected = np.sqrt(budgets) / vols
    np.testing.assert_allclose(_risk_budget_weights(np.diag(vols ** 2), budgets),
                               expected / expected.sum(), atol=1e-10)


def test_solver_fails_loudly_on_unusable_input():
    with pytest.raises(ValueError, match="对角"):
        _risk_budget_weights(np.diag([0.04, 0.0]), np.array([0.5, 0.5]))
    with pytest.raises(ValueError, match="有限"):
        _risk_budget_weights(np.array([[0.04, np.nan], [np.nan, 0.01]]), np.array([0.5, 0.5]))
    with pytest.raises(ValueError, match="为正"):
        _risk_budget_weights(np.diag([0.04, 0.01]), np.array([1.0, 0.0]))
    with pytest.raises(RuntimeError, match="未收敛"):
        _risk_budget_weights(_random_covariance(np.random.default_rng(1), 6),
                             np.array(list(RISK_BUDGETS.values())), max_sweeps=1)


def test_intra_bucket_inverse_vol_respects_cap_and_sums_to_one():
    weights = _capped_inverse_vol({"bill": 0.001, "bond": 0.05, "credit": 0.04}, INTRA_BUCKET_CAP)
    assert weights["bill"] == pytest.approx(INTRA_BUCKET_CAP)
    assert sum(weights.values()) == pytest.approx(1.0, abs=1e-12)
    # 未触顶的资产之间仍按波动率倒数分配
    assert weights["credit"] / weights["bond"] == pytest.approx(0.05 / 0.04)


@pytest.mark.parametrize("asof", ["2022-10-14", "2024-04-30", "2026-07-09"])
@pytest.mark.parametrize("shrinkage", [0.0, 0.2, 1.0])
def test_unconstrained_book_really_has_the_budgeted_risk(asof, shrinkage):
    """约束都不绑定时，落库底仓本身在资产级协方差上的桶风险贡献就等于预算。

    旧实现用桶内等权组合去求桶权重，实际持有的却是逆波动率组合：中国债券的风险贡献
    只有约 8%，不到预算 12.5% 的七成，页面却写着“等于风险预算”。
    """
    order = universe.asset_ids()
    config = AllocationConfig(single_asset_cap=1.0, cn_equity_cap=1.0, equity_class_cap=1.0,
                              bond_floor=0.0, shrinkage=shrinkage)
    sigma = shrunk_covariance(load_slice(asof).prices, order, config.cov_window_days, shrinkage)
    weights, detail = strategic_weights(sigma, order, config)
    held = np.array([weights[a] for a in order])
    by_bucket = universe.aggregate_to_buckets(
        dict(zip(order, held * (sigma @ held) / (held @ sigma @ held), strict=True)))
    for bucket, budget in RISK_BUDGETS.items():
        assert by_bucket[bucket] == pytest.approx(budget, abs=2e-5), bucket
    assert detail["bucket_risk_contrib"] == detail["adopted_risk_contrib"] == RISK_BUDGETS
    assert weights["cash"] == pytest.approx(config.cash_floor, abs=2e-6)
    # 桶内：没有触到 50% 上限的资产之间，权重与波动率的乘积相等
    vols = dict(zip(order, np.sqrt(np.diag(sigma)), strict=True))
    for bucket in RISK_BUDGETS:
        members = universe.assets_in_bucket(bucket)
        total = sum(weights[a] for a in members)
        free = [weights[a] * vols[a] for a in members if weights[a] / total < INTRA_BUCKET_CAP - 1e-4]
        assert max(free, default=1.0) == pytest.approx(min(free, default=1.0), rel=2e-3)


def test_strategic_signal_discloses_contributions_before_and_after_projection(record, config):
    slice_, order = load_slice("2026-07-09"), universe.asset_ids()
    sigma = shrunk_covariance(slice_.prices, order, config.cov_window_days, config.shrinkage)
    _, detail = strategic_weights(sigma, order, config)
    assert detail["bucket_risk_contrib"] == RISK_BUDGETS
    # 投影后的数字必须能由落库底仓独立复算，且确实偏离了风险预算
    prior = np.array([record.prior.w_strategic[a] for a in order])
    by_bucket = universe.aggregate_to_buckets(
        dict(zip(order, risk_contributions(prior, sigma), strict=True)))
    for bucket, value in detail["adopted_risk_contrib"].items():
        assert value == pytest.approx(by_bucket[bucket], abs=2e-4)
    assert abs(detail["adopted_risk_contrib"]["cn_bond"] - RISK_BUDGETS["cn_bond"]) > 0.03
    derivation = record.signals_by_id[record.input_signals[0]].derivation
    assert "投影前" in derivation and str(detail["adopted_risk_contrib"]) in derivation
