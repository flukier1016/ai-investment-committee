"""Black-Litterman 数学性质防线。

防止融合公式被改坏而权重仍“看起来合理”：无观点时后验等于先验、与手算两资产
例子逐项对拍、与信息矩阵形式的独立公式对拍、置信度单调、方向纪律和上限与融合一起求解。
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


def test_a_nearly_certain_view_is_taken_at_its_word():
    """上例把 Ω 降到 1e-6：τPΣPᵀ=0.0025，后验利差离观点只剩 2.25%×1e-6/0.002501。"""
    order, sigma, w = ["one", "two"], np.diag([0.04, 0.01]), np.array([0.5, 0.5])
    result = run_bl(w, sigma, [_view("spread", {"one": 1.0, "two": -1.0}, 0.06, 1e-6)],
                    order, DELTA, TAU, max_view_tilt=1.0)
    assert result.mu_bl[0] - result.mu_bl[1] == pytest.approx(0.06 - 0.0225 * 1e-6 / 0.002501, abs=1e-12)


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
    # 没有观点碰到界限时，“实际采纳”的后验就是教科书后验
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


@pytest.mark.parametrize("cap,expected", [(1.0, [0.30, 0.0]), (0.25, [0.25, 0.0]), (0.05, [0.05, 0.025])])
def test_limits_are_solved_together_with_the_views_by_hand(cap, expected):
    """同一资产（方差 4%）上两条看多观点，想加 6% 和 1% 的收益，Ω 都等于 τσ²=0.002。
    H=δ(σ²+Ω/τ)：对角 0.2、非对角 0.1。不设限时 λ=(0.367, −0.133)：第二条被第一条推过了头。
    第二条按方向纪律取 0 之后，第一条必须重解成 0.06/0.2=0.30，留着 0.367 就把倾斜加过了头；
    第一条碰到 5% 的上限后，第二条又有了空间：(0.01−0.1×0.05)/0.2=0.025。"""
    order, sigma, w = ["one", "two"], np.diag([0.04, 0.01]), np.array([0.5, 0.5])
    views = [_view("strong", {"one": 1.0}, 0.05 + 0.06, 0.002), _view("mild", {"one": 1.0}, 0.05 + 0.01, 0.002)]
    result = run_bl(w, sigma, views, order, DELTA, TAU, max_view_tilt=cap)
    assert result.lambdas_raw == pytest.approx([0.011 / 0.03, -0.004 / 0.03], abs=1e-12)
    assert result.lambdas == pytest.approx(expected, abs=1e-12)


def test_a_solve_that_has_not_settled_is_an_error_not_an_answer(monkeypatch):
    order, sigma, w, views, *_ = _random_case(1, k=4)
    monkeypatch.setattr("app.domain.black_litterman.MAX_SWEEPS", 1)
    with pytest.raises(np.linalg.LinAlgError, match="没有收敛"):
        run_bl(w, sigma, views, order, DELTA, TAU, max_view_tilt=0.03)


@pytest.mark.parametrize("seed", range(20))
def test_direction_discipline_cap_and_budget_neutral_contributions(seed):
    order, sigma, w, views, pick, q, omega = _random_case(seed, k=4)
    cap = 0.03
    result = run_bl(w, sigma, views, order, DELTA, TAU, max_view_tilt=cap)
    direction = np.sign(q - pick @ (DELTA * sigma @ w))
    # 其他观点不动时，这条观点还想要的 λ：与它的目标离采纳后的后验还差多少成正比
    wanted = TAU / DELTA * (q - pick @ result.mu_adopted) / omega * direction
    for lam, ideal in zip(np.array(result.lambdas) * direction, wanted, strict=True):
        assert 0 <= lam <= cap, "观点不得反向出现在归因里，也不得超过上限"
        if lam == 0:
            assert ideal <= 1e-9, "只有后验已越过目标的观点才能弃用"
        elif lam == cap:
            assert ideal >= cap - 1e-9, "还想要更多的观点才会停在上限"
        else:
            assert lam == pytest.approx(ideal, abs=1e-9)
    for contribution in result.view_contribs:
        assert contribution.sum() == pytest.approx(0.0, abs=1e-12)
    np.testing.assert_allclose(w + np.sum(result.view_contribs, axis=0), result.w_uncon, atol=1e-12)
    assert result.w_uncon.sum() == pytest.approx(1.0, abs=1e-12)


@pytest.mark.parametrize("seed", range(20))
def test_views_at_a_limit_equal_textbook_views_with_less_confidence(seed):
    """上限不是另加的规则：把碰到上限的观点调低置信度、把未采纳的拿掉，教科书 BL 给出同一个答案。"""
    order, sigma, w, views, pick, q, omega = _random_case(seed, k=4)
    result = run_bl(w, sigma, views, order, DELTA, TAU, max_view_tilt=0.03)
    kept = [k for k, lam in enumerate(result.lambdas) if lam != 0]
    implied = [TAU / DELTA * (q[k] - pick[k] @ result.mu_adopted) / result.lambdas[k] for k in kept]
    assert all(after >= omega[k] * (1 - 1e-9) for k, after in zip(kept, implied)), "只会调低置信度"
    textbook = run_bl(w, sigma, [views[k].model_copy(update={"Omega": om}) for k, om in zip(kept, implied)],
                      order, DELTA, TAU, max_view_tilt=1e9)
    np.testing.assert_allclose(textbook.lambdas, [result.lambdas[k] for k in kept], rtol=1e-7, atol=1e-12)
    np.testing.assert_allclose(textbook.mu_bl, result.mu_adopted, rtol=1e-9, atol=1e-12)


@pytest.mark.parametrize("seed", range(20))
def test_raising_confidence_never_weakens_the_view(seed):
    """其他观点都在、上限也生效时仍要成立：先解再逐条截断的旧做法在这里会倒退。"""
    order, sigma, w, views, pick, q, _ = _random_case(seed, k=4)
    direction = np.sign(q - pick @ (DELTA * sigma @ w))
    for k, view in enumerate(views):
        variance = float(3 * TAU * pick[k] @ sigma @ pick[k])
        pushes, returns = [], []
        for confidence in (0.05, 0.2, 0.4, 0.6, 0.8, 0.95):
            changed = view.model_copy(update={"Omega": (1 - confidence) / confidence * variance})
            result = run_bl(w, sigma, [*views[:k], changed, *views[k + 1:]], order, DELTA, TAU, max_view_tilt=0.03)
            pushes.append(result.lambdas[k] * direction[k])
            returns.append(float(pick[k] @ result.mu_adopted) * direction[k])
        assert all(b >= a - 1e-12 for a, b in zip(pushes, pushes[1:])), pushes
        assert all(b >= a - 1e-12 for a, b in zip(returns, returns[1:])), returns


@pytest.mark.parametrize("seed", range(10))
def test_the_order_of_the_views_does_not_matter(seed):
    order, sigma, w, views, *_ = _random_case(seed, k=6)
    shuffled = np.random.default_rng(seed).permutation(len(views))
    result = run_bl(w, sigma, views, order, DELTA, TAU, max_view_tilt=0.03)
    again = run_bl(w, sigma, [views[i] for i in shuffled], order, DELTA, TAU, max_view_tilt=0.03)
    np.testing.assert_allclose(again.lambdas, np.array(result.lambdas)[shuffled], atol=1e-11)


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
    assert truncated >= 15, "对照：样本里确实有碰到界限的观点"
