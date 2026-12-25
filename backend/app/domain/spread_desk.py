"""利差台（相对价值研究叠加模块）：与核心配置账本完全分离。

从同一 Demo 价格面板确定性计算五个 RV 策略的 z-score、持仓与叠加账本；
默认不改变核心配置权重（研究叠加，独立记账）。

一套仓位、一套口径：页面上的腿、总敞口和叠加净值都来自同一次逐日模拟。
- 比价 = long 腿 / short 腿。z ≥ 1.5 做收敛（空 long 腿、多 short 腿），
  z ≤ −1.5 做走阔（方向相反）；z 回到 0.5 以内或越过它即平仓。
- 每个策略两腿名义合计占组合净值 10%，按开仓日可见的 120 日波动率倒数分配，
  持有期内不调整。
- 当日收盘定仓，下一交易日起计损益；开仓、平仓各按成交名义收取 10bp。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .market_data import _prices

Z_OPEN, Z_CLOSE = 1.5, 0.5
Z_WINDOW = 252
LEG_VOL_WINDOW = 120
SIM_WINDOW = 504
COST_PER_SIDE = 1e-3  # 10bp × 成交名义
GROSS_PER_STRATEGY = 0.10
GROSS_CAP = 1.2
RISK_BUDGET = 0.10  # 叠加账本年化波动预算

STRATEGIES = [
    {"id": "s1_gold_silver", "name": "金银比价回归", "long": "gold", "short": "silver",
     "note": "贵金属内部相对价值：金银对数比价的 1 年 z-score"},
    {"id": "s2_wti_brent", "name": "WTI-布伦特价差", "long": "wti", "short": "brent",
     "note": "同一能源链两端的价差回归"},
    {"id": "s3_csi_style", "name": "A股大小盘风格", "long": "csi300", "short": "csi500",
     "note": "沪深300 / 中证500 风格轮动比价"},
    {"id": "s4_cn_us_10y", "name": "中美10Y期货收敛", "long": "cgb10y_fut", "short": "us10y_zn",
     "note": "中美利率期货比价（利差代理）"},
    {"id": "s5_metal_ferrous", "name": "有色-黑色比价", "long": "copper", "short": "rebar",
     "note": "工业金属对黑色系的相对强弱"},
]


@dataclass
class DeskSimulation:
    """逐日模拟结果：pnl 以组合净值为 1 计，position 是期末持仓方向。"""

    pnl: pd.Series
    position: int = 0                       # +1 做走阔（多比价）/ −1 做收敛（空比价）/ 0 空仓
    legs: tuple[float, float] = (0.0, 0.0)  # (long 腿, short 腿) 的带符号名义
    trades: list[dict] = field(default_factory=list)


def _zscore(ratio: pd.Series) -> pd.Series:
    log_ratio = np.log(ratio)
    mean = log_ratio.rolling(Z_WINDOW).mean()
    std = log_ratio.rolling(Z_WINDOW).std(ddof=1)
    return (log_ratio - mean) / std


def _leg_shares(pair: pd.DataFrame) -> pd.DataFrame:
    """每个交易日收盘可见的两腿名义占比：波动率倒数归一，合计为 1。"""
    vol = np.log(pair / pair.shift(1)).rolling(LEG_VOL_WINDOW).std(ddof=1)
    inverse = 1.0 / vol.clip(lower=1e-6)
    return inverse.div(inverse.sum(axis=1), axis=0)


def _direction_label(position: int) -> str:
    return "做收敛" if position < 0 else "做走阔"


def _simulate(z: pd.Series, pair_ret: pd.DataFrame, shares: pd.DataFrame) -> DeskSimulation:
    """z 穿越开平仓的逐日损益；三个输入同索引，列顺序为 (long 腿, short 腿)。"""
    sim = DeskSimulation(pnl=pd.Series(0.0, index=z.index))
    entry = 0
    for i, day in enumerate(z.index):
        zv = float(z.iloc[i])
        if sim.position:  # 昨日收盘的仓位 × 今日收益
            sim.pnl.iloc[i] += float(np.dot(sim.legs, pair_ret.iloc[i]))
        if np.isnan(zv):
            continue
        if sim.position:
            # 回到平仓带，或一天之内直接越过平仓带，都要平仓
            if sim.position * zv >= -Z_CLOSE:
                sim.pnl.iloc[i] -= COST_PER_SIDE * GROSS_PER_STRATEGY
                sim.trades.append({
                    "opened": z.index[entry].date().isoformat(),
                    "closed": day.date().isoformat(),
                    "direction": _direction_label(sim.position),
                    "pnl_bps": round(float(sim.pnl.iloc[entry:i + 1].sum()) * 10_000, 1)})
                sim.position, sim.legs = 0, (0.0, 0.0)
        elif abs(zv) >= Z_OPEN and shares.iloc[i].notna().all():
            sim.position, entry = (-1 if zv > 0 else 1), i
            long_share, short_share = (float(v) for v in shares.iloc[i])
            sim.legs = (sim.position * GROSS_PER_STRATEGY * long_share,
                        -sim.position * GROSS_PER_STRATEGY * short_share)
            sim.pnl.iloc[i] -= COST_PER_SIDE * GROSS_PER_STRATEGY
    return sim


def _state(position: int, z: float) -> str:
    if position == 0:
        return "观望"
    return _direction_label(position) if abs(z) >= Z_OPEN else "持仓/跟踪"


def desk_report(asof: str) -> dict:
    prices = _prices().loc[:pd.Timestamp(asof)]
    strategies: list[dict] = []
    scoreboard: list[dict] = []
    overlay_pnl: pd.Series | None = None
    for s in STRATEGIES:
        pair = prices[[s["long"], s["short"]]]
        z = _zscore(pair[s["long"]] / pair[s["short"]])
        zv = float(z.iloc[-1])
        if np.isnan(zv):
            continue
        window = z.iloc[-SIM_WINDOW:]
        sim = _simulate(window, pair.pct_change().loc[window.index].fillna(0.0),
                        _leg_shares(pair).loc[window.index])
        ann = float(sim.pnl.mean() * 252)
        vol = float(sim.pnl.std(ddof=1) * np.sqrt(252))
        sharpe = ann / vol if vol > 0 else 0.0
        state = _state(sim.position, zv)
        strategies.append({
            **s, "z": round(zv, 2), "state": state, "position": sim.position,
            "legs": {s["long"]: round(sim.legs[0], 4), s["short"]: round(sim.legs[1], 4)},
            "trailing_2y": {"sharpe": round(sharpe, 2), "ann": round(ann, 4),
                            "trades": len(sim.trades)},
            "recent_trades": sim.trades[-3:],
        })
        scoreboard.append({"id": s["id"], "name": s["name"], "sharpe": round(sharpe, 2),
                           "ann_bps": round(ann * 10_000), "trades": len(sim.trades),
                           "state": state})
        overlay_pnl = sim.pnl if overlay_pnl is None else overlay_pnl.add(sim.pnl, fill_value=0.0)

    if overlay_pnl is None:
        overlay_pnl = pd.Series(dtype=float)
    overlay_nav = (1 + overlay_pnl).cumprod()
    legs = [v for s in strategies for v in s["legs"].values()]
    gross, net = sum(abs(v) for v in legs), sum(legs)
    overlay_vol = float(overlay_pnl.std(ddof=1) * np.sqrt(252)) if len(overlay_pnl) > 1 else 0.0
    return {
        "asof": asof,
        "thresholds": {"open": Z_OPEN, "close": Z_CLOSE, "z_window_days": Z_WINDOW,
                       "rule": "|z|≥1.5 开仓 · z 回到 0.5 以内平仓 · 腿按波动率倒数配平"},
        "strategies": strategies,
        "scoreboard": sorted(scoreboard, key=lambda x: -x["sharpe"]),
        "overlay_ledger": {
            "dates": [d.date().isoformat() for d in overlay_nav.index[-252:]],
            "nav": [round(float(v), 5) for v in overlay_nav.iloc[-252:]],
            "gross_exposure": round(gross, 4),
            "net_exposure": round(net, 4),
            "gross_cap": GROSS_CAP,
            "realized_vol": round(overlay_vol, 4),
            "accounting": f"昨仓×今日收益，每个策略两腿名义合计 {GROSS_PER_STRATEGY:.0%} 净值，"
                          "开平仓按成交名义收取 10bp，无前视",
        },
        "constraints": {
            "gross_exposure_cap": GROSS_CAP,
            "overlay_risk_budget": RISK_BUDGET,
            "within_gross_cap": gross <= GROSS_CAP + 1e-9,
            "within_risk_budget": overlay_vol <= RISK_BUDGET + 1e-9,
            "isolation": "独立叠加账本，默认不改变核心配置权重",
        },
    }
