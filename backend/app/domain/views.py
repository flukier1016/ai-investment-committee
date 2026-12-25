"""观点标准化：三种战术信号 → Black-Litterman 观点行 (P, Q, Ω)。

纪律（V3 第三节）：
- P 腿内权重来自确定性规则（TSMOM 只取与观点同向的动量分数归一，
  Clock/ERP 用 Risk Parity 桶内战略权重），多头腿归一为 +1、空头腿为 -1；
- Q 由信号分数 × 校准尺度得到，单条信号倾斜截断在 ±Q_CAP，每条观点写明
  数值代入和是否截断（Q_derivation、tilt、tilt_raw）；
- Ω 的确定性映射：view_variance = 3τ·PΣPᵀ，Ω = (1-c)/c · view_variance，
  绝不让 LLM 直接编 Ω 数字。Ω 只由落库精度的 c 和 view_variance 算出，
  拿记录里的数字就能复算。
"""

from __future__ import annotations

import numpy as np

from ..schemas.config import AllocationConfig
from ..schemas.decision import TracedSignal, View
from . import universe
from .labels import BUCKET_ZH
from .signals import TSMOM_SCORE_CAP, clock_strength, tsmom_confidence

# Q 校准尺度（年化观点收益 / 单位信号分数），Demo 校准值并写入推导
TSMOM_Q_SCALE = 0.005
CLOCK_Q_SCALE = {"cn_equity": 0.027, "foreign_equity": 0.020, "cn_bond": 0.0136,
                 "foreign_bond": 0.0136, "commodity": 0.0214, "cash": 0.005}
ERP_Q_SCALE = 0.0143
Q_CAP = 0.012
CONFIDENCE_BOUNDS = (0.05, 0.95)
MIN_VARIANCE = 1e-16


def _significant(value: float, digits: int = 6) -> float:
    """按有效位数落库：国债观点的 Ω 只有 1e-6 量级，固定小数位会丢掉有效数字。"""
    return float(f"{value:.{digits}g}")


def _leg(entries: dict[str, float], sign: int = 1) -> dict[str, float]:
    total = sum(abs(v) for v in entries.values())
    if total <= 0:
        n = len(entries)
        return {k: sign / n for k in entries}
    return {k: sign * abs(v) / total for k, v in entries.items()}


def _omega(P: dict[str, float], sigma: np.ndarray, asset_index: dict[str, int],
           confidence: float, tau: float) -> tuple[float, float]:
    p = np.zeros(len(asset_index))
    for a, w in P.items():
        p[asset_index[a]] = w
    pvar = float(p @ sigma @ p)
    # 下限只防零方差。Ω 与 τ 同比例，所以 τ 在 λ 里约掉；下限太高会让很小的 τ 改变权重
    view_variance = _significant(max(3 * tau * pvar, MIN_VARIANCE))
    omega = _significant(max((1 - confidence) / confidence * view_variance, MIN_VARIANCE))
    return view_variance, omega


def _fmt_leg(leg: dict[str, float]) -> str:
    return "/".join(f"{abs(v) * 100:.0f}" for v in leg.values())


def build_views(signals: dict[str, TracedSignal], tsmom_detail: dict,
                clock_detail: dict, erp_detail: dict,
                rp_detail: dict, sigma: np.ndarray, asset_order: list[str],
                config: AllocationConfig,
                w_prior_map: dict[str, float] | None = None) -> list[View]:
    asset_index = {a: i for i, a in enumerate(asset_order)}
    intra = rp_detail["intra_bucket_inverse_vol"]
    views: list[View] = []

    # 先验隐含收益 π = δΣw_RP：绝对观点的 Q 必须锚定 π（Q = P·π + 信号倾斜），
    # 否则一个“看多但 Q 低于均衡收益”的观点在贝叶斯融合中实际是看空。
    if w_prior_map is not None:
        w_prior_vec = np.array([w_prior_map[a] for a in asset_order])
        pi_vec = config.risk_aversion * sigma @ w_prior_vec
    else:
        pi_vec = np.zeros(len(asset_order))

    def p_dot_pi(P: dict[str, float]) -> float:
        return float(sum(w * pi_vec[asset_index[a]] for a, w in P.items()))

    def add(view_id: str, label: str, sources: list[str], P: dict[str, float],
            p_deriv: str, raw_tilt: float, tilt_deriv: str, conf: float, conf_deriv: str,
            deriv: str) -> None:
        raw_tilt = round(raw_tilt, 6)  # 先落到落库精度再用：文字、字段、计算是同一个数
        tilt = float(np.clip(raw_tilt, -Q_CAP, Q_CAP))
        capped = f"，超出单条信号倾斜上限 ±{Q_CAP:.1%}，截断为 {tilt:+.3%}" \
            if tilt != raw_tilt else ""
        anchor = p_dot_pi(P)
        q = anchor + tilt
        low, high = CONFIDENCE_BOUNDS
        used_conf = round(min(max(conf, low), high), 4)
        if used_conf != round(conf, 4):
            conf_deriv += f"，限制在 [{low:.0%}, {high:.0%}] 内取 {used_conf:.2%}"
        vv, om = _omega(P, sigma, asset_index, used_conf, config.tau)
        views.append(View(
            view_id=view_id, label=label, source_signal_ids=sources,
            P={k: round(v, 4) for k, v in P.items()}, P_derivation=p_deriv,
            Q=round(q, 5),
            Q_derivation=f"先验隐含收益 P·π = {anchor:+.3%}；信号倾斜 = {tilt_deriv} = "
                         f"{raw_tilt:+.3%}{capped}；Q = {q:+.3%}（年化）。",
            tilt=tilt, tilt_raw=raw_tilt,
            confidence=used_conf, confidence_derivation=conf_deriv,
            view_variance=vv, Omega=om,
            **{"lambda": 0.0}, derivation=deriv,
        ))

    # ---- Time Series Momentum：每个非零方向的桶一条绝对观点 ----
    ts = signals.get("tsmom")
    if ts is not None:
        scores = tsmom_detail["asset_scores"]
        for b, direction in ts.values.items():
            if b == "cash" or not isinstance(direction, (int, float)) or direction == 0:
                continue
            # 只用与观点同向的分数：按绝对值加权会让“看多”买进正在下跌的资产，跌得越多买得越多
            aligned = {a: max(scores.get(a, 0.0) * direction, 0.0) for a in universe.assets_in_bucket(b)}
            P = {a: w for a, w in _leg(aligned).items() if w > 0}
            mean_score = tsmom_detail["bucket_scores"][b]
            q = float(np.clip(mean_score, -TSMOM_SCORE_CAP, TSMOM_SCORE_CAP)) * TSMOM_Q_SCALE
            conf = tsmom_confidence(mean_score)
            zh = BUCKET_ZH[b]
            trend = "转强" if direction > 0 else "偏弱"
            add(
                f"view_tsmom_{b}", f"{zh}趋势{trend}", [ts.signal_id], P,
                f"{zh}桶内 {len(aligned)} 项资产中 {len(P)} 项的 12-1 动量与观点同向，"
                f"按动量/60日波动率归一为 {_fmt_leg(P)}。",
                q,
                f"桶内标准化动量均值 {mean_score:+.3f}（截断 ±{TSMOM_SCORE_CAP:g}）"
                f"× 收益尺度 {TSMOM_Q_SCALE:.2%}",
                conf,
                f"min(75%, 50% + 10% × |动量均值 {mean_score:+.3f}|) = {conf:.2%}",
                f"{zh} 12-1 动量{trend} → {'超配' if direction > 0 else '低配'}",
            )

    # ---- Merrill Lynch Investment Clock：每个非零 tilt 的桶一条绝对观点 ----
    # 观点强度以四象限均匀概率 25% 为零点（见 clock_strength），方向永远与象限 tilt 一致；
    # 若以 50% 为零点，胜出概率低于 50% 时（四类 softmax 下会出现）观点会反向进入 BL。
    ck = signals.get("clock")
    if ck is not None and ck.view_type != "abstain":
        prob = float(ck.values.get("probability", 0.5))
        regime_zh = ck.values.get("regime", "")
        strength = clock_strength(prob)
        for b, tilt in ck.values.items():
            if b in ("regime", "probability", "cash") or not isinstance(tilt, (int, float)) or tilt == 0:
                continue
            P = _leg({a: intra.get(b, {}).get(a, 1.0) for a in universe.assets_in_bucket(b)}, 1)
            scale = CLOCK_Q_SCALE.get(b, 0.015)
            q = tilt * strength * scale
            zh = BUCKET_ZH[b]
            action = "受益" if tilt > 0 else "承压"
            add(
                f"view_clock_{b}", f"{zh}{regime_zh}{action}", [ck.signal_id], P,
                f"{zh}桶按 Risk Parity 桶内战略权重映射为 {_fmt_leg(P)}，归一为观点腿；倾斜符号表达方向。",
                q,
                f"({regime_zh}概率 {prob:.2%} − 均匀先验 25%) ÷ 75%（强度 {strength:.3f}）"
                f"× 收益尺度 {scale:.2%} × 方向 {tilt:+d}",
                prob, f"取{regime_zh}象限概率 {prob:.2%}",
                f"{regime_zh}象限概率 {prob:.0%} → {zh}{'超配' if tilt > 0 else '低配'}",
            )

    # ---- Equity Risk Premium：仅中国股债相对观点（两腿） ----
    ep = signals.get("erp")
    if ep is not None and ep.view_type != "abstain":
        direction = int(ep.values["cn_equity_vs_cn_bond"])
        pct = float(ep.values["percentile"])
        long_b, short_b = ("cn_equity", "cn_bond") if direction > 0 else ("cn_bond", "cn_equity")
        P_long = _leg({a: intra.get(long_b, {}).get(a, 1.0)
                       for a in universe.assets_in_bucket(long_b)}, 1)
        P_short = _leg({a: intra.get(short_b, {}).get(a, 1.0)
                        for a in universe.assets_in_bucket(short_b)}, -1)
        P = {**P_long, **P_short}
        q = abs(pct - 0.5) * 2 * ERP_Q_SCALE
        zh_l, zh_s = BUCKET_ZH[long_b], BUCKET_ZH[short_b]
        add(
            "view_erp_cn_equity_bond", f"{zh_l}相对{zh_s}更具性价比", [ep.signal_id], P,
            f"相对观点两腿：{zh_l}多头按桶内战略权重 {_fmt_leg(P_long)}，"
            f"{zh_s}空头 {_fmt_leg(P_short)}；两腿分别归一。",
            q,
            f"|股债利差分位 {pct:.0%} − 中性 50%| × 2 × 收益尺度 {ERP_Q_SCALE:.2%}"
            "（方向由 P 的多空腿表达）",
            ep.confidence, f"沿用信号置信度 {ep.confidence:.2%}",
            f"股债利差处于 {pct:.0%} 分位 → {zh_l}相对{zh_s}超配",
        )

    return views
