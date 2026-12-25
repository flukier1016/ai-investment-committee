"""Black-Litterman 数学性质防线。

防止融合公式被改坏而权重仍“看起来合理”：无观点时后验等于先验、与手算两资产
例子逐项对拍、与信息矩阵形式的独立公式对拍、置信度单调、方向纪律与截断。
"""

from __future__ import annotations

import numpy as np
import pytest

from app.domain.black_litterman import run_bl
from app.schemas.decision import View

DELTA, TAU = 2.5, 0.05


def _view(name: str, exposures: dict[str, float], q: float, omega: float) -> View:
    return View(view_id=name, label=name, source_signal_ids=["sig"], P=exposures, P_derivation="",
                Q=q, Q_derivation="", confidence=0.5, view_variance=omega, Omega=omega,
                derivation="", **{"lambda": 0.0})


def _random_case(seed: int, n: int = 5, k: int = 3):
    rng = np.random.default_rng(seed)
    factor = rng.normal(size=(n, n + 4)) * 0.1
    sigma, w = factor @ factor.T / (n + 4), rng.dirichlet(np.ones(n))
    order = [f"a{i}" for i in range(n)]
    pick = rng.normal(size=(k, n))
    pi = DELTA * sigma @ w
    q = pick @ pi + rng.normal(size=k) * 0.01
    omega = np.exp(rng.uniform(-9, -5, k))
    views = [_view(f"v{r}", dict(zip(order, pick[r])), float(q[r]), float(omega[r]))
             for r in range(k)]
    return order, sigma, w, views, pick, q, omega


def test_without_views_posterior_equals_prior():
    order, sigma, w, *_ = _random_case(0)
    result = run_bl(w, sigma, [], order, DELTA, TAU)
    np.testing.assert_allclose(result.mu_bl, DELTA * sigma @ w, atol=1e-15)
    np.testing.assert_array_equal(result.w_uncon, w)


def test_view_that_agrees_with_the_prior_changes_nothing():
    order, sigma, w, *_ = _random_case(1)
    pi = DELTA * sigma @ w
    view = _view("agree", {order[0]: 1.0, order[1]: -1.0}, float(pi[0] - pi[1]), 1e-4)
    result = run_bl(w, sigma, [view], order, DELTA, TAU)
    np.testing.assert_allclose(result.mu_bl, pi, atol=1e-15)
    np.testing.assert_allclose(result.w_uncon, w, atol=1e-12)


def test_matches_two_asset_example_worked_by_hand():
    """Σ=diag(4%,1%)、w=(½,½)、δ=2.5 → π=(5%, 1.25%)。
    观点“资产一比资产二多 6%”，Ω=τPΣPᵀ=0.0025（置信度一半），
    A=0.005，x=(6%−3.75%)/0.005=4.5 → μ=(5.9%, 1.025%)，λ=τ/δ·x=0.09。
    后验利差 4.875% 恰在先验 3.75% 与观点 6% 的正中间。"""
    order, sigma, w = ["one", "two"], np.diag([0.04, 0.01]), np.array([0.5, 0.5])
    result = run_bl(w, sigma, [_view("spread", {"one": 1.0, "two": -1.0}, 0.06, 0.0025)],
                    order, DELTA, TAU, max_view_tilt=1.0)
    np.testing.assert_allclose(result.pi, [0.05, 0.0125], atol=1e-15)
    np.testing.assert_allclose(result.mu_bl, [0.059, 0.01025], atol=1e-15)
    assert result.lambdas == pytest.approx([0.09], abs=1e-14)
    np.testing.assert_allclose(result.w_uncon, [0.59, 0.41], atol=1e-14)


@pytest.mark.parametrize("seed", range(20))
def test_matches_information_form_and_reverse_optimization(seed):
    order, sigma, w, views, pick, q, omega = _random_case(seed)
    result = run_bl(w, sigma, views, order, DELTA, TAU, max_view_tilt=1e9)
    # 独立公式：μ = [(τΣ)⁻¹ + PᵀΩ⁻¹P]⁻¹ [(τΣ)⁻¹π + PᵀΩ⁻¹Q]
    prior_info = np.linalg.inv(TAU * sigma)
    view_info = pick.T @ np.diag(1 / omega)
    expected = np.linalg.solve(prior_info + view_info @ pick,
                               prior_info @ (DELTA * sigma @ w) + view_info @ q)
    np.testing.assert_allclose(result.mu_bl, expected, rtol=1e-7, atol=1e-12)
    # 没有观点被截断或弃用时，“实际采纳”的后验就是教科书后验
    if result.lambdas == result.lambdas_raw:
        np.testing.assert_allclose(result.mu_adopted, expected, rtol=1e-7, atol=1e-12)
    # He-Litterman：(δΣ)⁻¹μ = w + Σ λ_raw·P，后验收益反推的组合就是先验加各观点
    np.testing.assert_allclose(np.linalg.solve(DELTA * sigma, result.mu_bl),
                               w + np.array(result.lambdas_raw) @ pick, atol=1e-8)


@pytest.mark.parametrize("seed", range(10))
def test_higher_confidence_moves_posterior_monotonically_toward_the_view(seed):
    order, sigma, w, views, pick, q, _ = _random_case(seed, k=1)
    variance = float(3 * TAU * pick[0] @ sigma @ pick[0])
    prior_view = float(pick[0] @ (DELTA * sigma @ w))
    gaps, tilts = [], []
    for confidence in (0.05, 0.2, 0.4, 0.6, 0.8, 0.95):
        omega = (1 - confidence) / confidence * variance
        result = run_bl(w, sigma, [views[0].model_copy(update={"Omega": omega})],
                        order, DELTA, TAU, max_view_tilt=1e9)
        gaps.append(abs(float(pick[0] @ result.mu_bl) - q[0]))
        tilts.append(abs(result.lambdas_raw[0]))
    assert all(a > b for a, b in zip(gaps, gaps[1:])), "置信度越高，后验应越靠近观点"
    assert all(a < b for a, b in zip(tilts, tilts[1:])), "置信度越高，观点推力应越大"
    assert gaps[0] < abs(prior_view - q[0]), "再低的置信度也应朝观点方向移动"


@pytest.mark.parametrize("seed", range(20))
def test_direction_discipline_cap_and_budget_neutral_contributions(seed):
    order, sigma, w, views, pick, q, _ = _random_case(seed, k=4)
    cap = 0.03
    result = run_bl(w, sigma, views, order, DELTA, TAU, max_view_tilt=cap)
    excess = q - pick @ (DELTA * sigma @ w)
    for lam, raw, sign in zip(result.lambdas, result.lambdas_raw, np.sign(excess), strict=True):
        assert abs(lam) <= cap
        assert lam * sign >= 0, "观点不得反向出现在归因里"
        assert lam == (0.0 if raw * sign < 0 else pytest.approx(np.clip(raw, -cap, cap)))
    for contribution in result.view_contribs:
        assert contribution.sum() == pytest.approx(0.0, abs=1e-12)
    np.testing.assert_allclose(w + np.sum(result.view_contribs, axis=0), result.w_uncon, atol=1e-12)
    assert result.w_uncon.sum() == pytest.approx(1.0, abs=1e-12)


@pytest.mark.parametrize("cap", [0.005, 0.03])
def test_reported_posterior_only_counts_the_views_that_moved_the_weights(cap):
    """页面写“后验收益 → 目标权重”：反推出来的组合必须是先验加上实际采纳的观点。"""
    truncated = 0
    for seed in range(20):
        order, sigma, w, views, pick, *_ = _random_case(seed, k=4)
        result = run_bl(w, sigma, views, order, DELTA, TAU, max_view_tilt=cap)
        np.testing.assert_allclose(np.linalg.solve(DELTA * sigma, result.mu_adopted),
                                   w + np.array(result.lambdas) @ pick, atol=1e-8)
        truncated += result.lambdas != result.lambdas_raw
    assert truncated >= 15, "对照：样本里确实有被截断或弃用的观点"
