"""Black-Litterman 整合层（整合主席，非第五张普通信号卡）。

π = δ·Σ·w_strategic          （Risk Parity 先验，非教科书市值先验，属注明的定制变体）
A = P·τΣ·Pᵀ + Ω
x = A⁻¹(Q − P·π)
μ_BL = π + τΣ·Pᵀ·x           （后验期望收益）
λ_k = (τ/δ)·x_k              （He-Litterman：最优组合 = 先验组合 + Σ λ_k·P_k）

采纳的 λ 与上面的 λ 是同一个目标函数的解，只多了两条界限：

    max  λᵀ(Q − Pπ) − ½·λᵀHλ，  H = δ(PΣPᵀ + Ω/τ) = (δ/τ)·A
    方向纪律：λ_k 只能朝 Q_k − P_k·π 的方向，否则取 0（“未采纳”）
    倾斜上限：|λ_k| ≤ max_view_tilt

μ_采纳 = π + δΣ·Pᵀ·λ         （没有观点碰到界限时就是 μ_BL）

界限必须和观点一起解。各条 λ 互相抵消：先解出来再逐条截断，会留下“用来抵消被截掉那部分”
的反向推力，桶的后验收益可能与 BL 的判断相反，提高一条观点的置信度也可能削弱它自己。
一起解出来的 λ 仍是教科书 BL：碰到上限的观点等于把置信度调低到刚好用满上限，未采纳的观点
等于没有提出，因此置信度越高，|λ_k| 和 P_k·μ_采纳 向 Q_k 的移动都不会变小。

预算闭合：绝对观点会注入净权重，按「向整个先验组合融资」处理：
c_k = λ_k·(P_k − sum(P_k)·w_prior)，则 Σc_k 每条观点均预算中性，
w_uncon = w_prior + Σ c_k 严格加总为 1，归因可加、可闭合、可审计。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..schemas.decision import View


NO_DIRECTION = 1e-9          # |Q_k − P_k·π| 不超过它，视为观点与先验一致，λ 不限方向
MAX_SWEEPS = 10_000


@dataclass(frozen=True)
class BLResult:
    pi: np.ndarray                     # 先验隐含收益
    mu_bl: np.ndarray                  # 教科书后验期望收益（观点全部按原始 λ 计入）
    mu_adopted: np.ndarray             # 与目标权重对应的后验：只计入实际采纳的 λ
    lambdas: list[float]               # 每条观点采纳的 λ（在方向与上限之内）
    lambdas_raw: list[float]           # He-Litterman 原始 λ
    view_contribs: list[np.ndarray]    # 每条观点的预算中性权重贡献 c_k
    w_uncon: np.ndarray                # 无约束目标权重（prior + Σc_k）


def _solve_within_limits(hessian: np.ndarray, excess: np.ndarray, lam: np.ndarray,
                         cap: float) -> np.ndarray:
    """在每条观点的方向与上限之内重新求解；lam 是不设限的解，没有越界就原样返回。

    逐条取最优再收回界内，直到不再变动。Ω > 0 时 hessian 正定，解唯一，与观点先后无关。
    """
    lower = np.where(excess > NO_DIRECTION, 0.0, -cap)
    upper = np.where(excess < -NO_DIRECTION, 0.0, cap)
    if ((lam >= lower) & (lam <= upper)).all():
        return lam
    lam = np.clip(lam, lower, upper)
    for _ in range(MAX_SWEEPS):
        largest_move = 0.0
        for k in range(len(lam)):
            best = lam[k] + (excess[k] - hessian[k] @ lam) / hessian[k, k]
            best = min(max(best, lower[k]), upper[k])
            largest_move = max(largest_move, abs(best - lam[k]))
            lam[k] = best
        if largest_move < 1e-13:
            return lam
    raise np.linalg.LinAlgError("观点上限内的求解没有收敛")


def run_bl(w_prior: np.ndarray, sigma: np.ndarray, views: list[View],
           asset_order: list[str], delta: float, tau: float,
           max_view_tilt: float = 0.05) -> BLResult:
    pi = delta * sigma @ w_prior
    if not views:
        return BLResult(pi=pi, mu_bl=pi.copy(), mu_adopted=pi.copy(), lambdas=[], lambdas_raw=[],
                        view_contribs=[], w_uncon=w_prior.copy())
    idx = {a: i for i, a in enumerate(asset_order)}
    k, n = len(views), len(asset_order)
    P = np.zeros((k, n))
    Q = np.zeros(k)
    omega_diag = np.zeros(k)
    for r, v in enumerate(views):
        for a, w in v.P.items():
            P[r, idx[a]] = w
        Q[r] = v.Q
        omega_diag[r] = max(v.Omega, 1e-10)
    A = P @ (tau * sigma) @ P.T + np.diag(omega_diag)
    x = np.linalg.solve(A, Q - P @ pi)
    mu_bl = pi + tau * sigma @ P.T @ x
    lam_raw = tau / delta * x
    lam = _solve_within_limits(delta / tau * A, Q - P @ pi, lam_raw, max_view_tilt)
    lambdas, lambdas_raw = [float(v) for v in lam], [float(v) for v in lam_raw]
    contribs = [value * (P[r] - P[r].sum() * w_prior) for r, value in enumerate(lambdas)]
    w_uncon = w_prior + np.sum(contribs, axis=0)
    mu_adopted = pi + delta * sigma @ P.T @ lam
    return BLResult(pi=pi, mu_bl=mu_bl, mu_adopted=mu_adopted, lambdas=lambdas, lambdas_raw=lambdas_raw,
                    view_contribs=contribs, w_uncon=w_uncon)
