"""Risk Parity 战略底仓（唯一战略层方法）。

结构（诚实声明：Roncalli 风险预算式定制，非教科书单层 ERC）：
1. 桶内：按波动率倒数分配到明细资产，单资产不超过桶内 50%（防止
   超低波动资产吸走整桶权重），超出部分按比例回灌。
2. 桶间：用上一步的桶内份额把资产级收缩协方差聚合成 6 个风险桶的桶级协方差，
   再求风险预算组合：四个风险大类（权益/债券/商品/外汇）各承担 25% 风险贡献
   （V3 第三节“让四类风险贡献相等”），大类内两个桶各分一半预算。解通过凸的
   log-barrier 等价形式求出：min ½ y'Σy − Σ bᵢ·ln(yᵢ)（Maillard-Roncalli-Teïletche
   2010 的预算推广），归一后风险贡献占比即等于预算 bᵢ。求解用循环坐标下降
   （Griveau-Billion-Richard-Roncalli 2013）：每个坐标有闭式解，收敛到
   机器精度，且协方差整体乘以常数时权重不变。
现金取配置的 cash_floor，风险桶合计 1 - cash_floor。
3. 投影：再投影到单资产、桶、大类约束内。投影会改变风险贡献，落库底仓
   因此不再是严格的等风险贡献；detail 同时给出投影前后的风险贡献占比。
"""

from __future__ import annotations

import numpy as np

from ..schemas.config import AllocationConfig
from . import universe
from .guardrails import project

# 风险预算：四大类各 25%，类内两桶均分
RISK_BUDGETS = {
    "cn_equity": 0.125, "foreign_equity": 0.125,
    "cn_bond": 0.125, "foreign_bond": 0.125,
    "commodity": 0.25, "fx": 0.25,
}
INTRA_BUCKET_CAP = 0.50


def risk_contributions(weights: np.ndarray, sigma: np.ndarray) -> np.ndarray:
    """各成分的风险贡献占比 wᵢ(Σw)ᵢ / w'Σw，加总为 1。"""
    marginal = sigma @ weights
    return weights * marginal / float(weights @ marginal)


def _risk_budget_weights(sigma: np.ndarray, budgets: np.ndarray,
                         tol: float = 1e-12, max_sweeps: int = 5000) -> np.ndarray:
    """风险预算组合：循环坐标下降求解，未收敛到容差时响亮失败。"""
    variances = np.diag(sigma)
    if not np.isfinite(sigma).all() or (variances <= 0).any():
        raise ValueError("风险预算求解要求协方差有限且对角元素为正")
    if (budgets <= 0).any():
        raise ValueError("风险预算必须全部为正")
    budgets = budgets / budgets.sum()
    y = 1.0 / np.sqrt(variances)
    for _ in range(max_sweeps):
        for i in range(len(budgets)):
            cross = float(sigma[i] @ y) - variances[i] * y[i]
            y[i] = (-cross + np.sqrt(cross * cross + 4.0 * variances[i] * budgets[i])) \
                / (2.0 * variances[i])
        weights = y / y.sum()
        if np.abs(risk_contributions(weights, sigma) - budgets).max() <= tol:
            return weights
    raise RuntimeError(f"风险预算求解 {max_sweeps} 轮未收敛到 {tol:g}")


def _capped_inverse_vol(vols: dict[str, float], cap: float) -> dict[str, float]:
    inv = {a: 1.0 / max(v, 1e-6) for a, v in vols.items()}
    total = sum(inv.values())
    w = {a: v / total for a, v in inv.items()}
    for _ in range(4):
        over = {a: v for a, v in w.items() if v > cap + 1e-12}
        if not over:
            break
        excess = sum(v - cap for v in over.values())
        under_total = sum(v for a, v in w.items() if a not in over)
        w = {a: cap if a in over else v + excess * v / under_total for a, v in w.items()}
    return w


def strategic_weights(sigma: np.ndarray, asset_order: list[str],
                      config: AllocationConfig) -> tuple[dict[str, float], dict]:
    """返回 (27 明细资产战略权重, 推导细节)。

    桶级协方差由桶内实际份额聚合得到（M'ΣM，M 的一列是一个桶的桶内份额），所以
    投影前每个桶在资产级协方差上的风险贡献就等于预算。换成别的桶内组合（例如等权）
    去估桶级协方差，算出的“等风险”属于一个没有人持有的组合。

    末步做约束式投影（single_asset_cap 等），保证战略底仓本身可投资：
    否则超低波动资产（如 1-3 年国债）会吸走远超单资产上限的权重，
    迫使风控层每次决策都对底仓做大手术，战术观点反而失焦。
    """
    index = {a: i for i, a in enumerate(asset_order)}
    vols = np.sqrt(np.diag(sigma))
    buckets = list(RISK_BUDGETS)
    shares = np.zeros((len(asset_order), len(buckets)))
    for j, b in enumerate(buckets):
        members = {a: float(vols[index[a]]) for a in universe.assets_in_bucket(b)}
        for a, share in _capped_inverse_vol(members, INTRA_BUCKET_CAP).items():
            shares[index[a], j] = share
    bucket_weights = _risk_budget_weights(shares.T @ sigma @ shares,
                                          np.array(list(RISK_BUDGETS.values())))
    raw = (1.0 - config.cash_floor) * shares @ bucket_weights
    raw[index["cash"]] = config.cash_floor
    adopted = project(raw, sigma, asset_order, config, vol_cap=False)
    weights = {a: float(w) for a, w in zip(asset_order, adopted)}

    # 桶内份额（观点 P 腿使用与底仓一致的份额）。桶被上限压到零时用投影前的份额：
    # 剩下的 1e-12 是求解噪声，拿它归一会得到随机的腿
    intra: dict[str, dict[str, float]] = {}
    for j, b in enumerate(buckets):
        members = universe.assets_in_bucket(b)
        total = sum(weights[a] for a in members)
        intra[b] = {a: round(weights[a] / total if total > 1e-6 else shares[index[a], j], 4)
                    for a in members}

    def by_bucket(w: np.ndarray) -> dict[str, float]:
        contrib = universe.aggregate_to_buckets(
            {a: float(c) for a, c in zip(asset_order, risk_contributions(w, sigma))})
        return {b: round(contrib[b], 4) for b in buckets}

    return weights, {
        "bucket_risk_contrib": by_bucket(raw),         # 投影前：等于风险预算
        "adopted_risk_contrib": by_bucket(adopted),    # 投影后：落库底仓的真实分布
        "intra_bucket_inverse_vol": intra,
    }
