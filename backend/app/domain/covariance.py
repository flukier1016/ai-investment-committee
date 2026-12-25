"""收益协方差估计：对数收益 → 线性收缩（向对角阵）→ 年化。

Σ_shrunk = (1-s)·S + s·diag(S)，s 由配置给定（默认 0.20），保证正定、可复现。
与 Ledoit-Wolf (2004) 一样是向结构化目标收缩，但他们的强度从样本估计，这里是固定值。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

TRADING_DAYS = 252


def log_returns(prices: pd.DataFrame, window_days: int) -> pd.DataFrame:
    px = prices.iloc[-(window_days + 1):]
    return np.log(px / px.shift(1)).dropna()


def shrunk_covariance(prices: pd.DataFrame, asset_order: list[str],
                      window_days: int, shrinkage: float) -> np.ndarray:
    rets = log_returns(prices[asset_order], window_days)
    sample = np.cov(rets.to_numpy(), rowvar=False, ddof=1) * TRADING_DAYS
    diag = np.diag(np.diag(sample))
    sigma = (1 - shrinkage) * sample + shrinkage * diag
    # 现金列波动极小，加下限保证数值稳定
    floor = 1e-8
    np.fill_diagonal(sigma, np.maximum(np.diag(sigma), floor))
    return sigma
