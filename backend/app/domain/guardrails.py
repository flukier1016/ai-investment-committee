"""L3 风控闸门：把无约束 BL 目标投影到约束集内（CVXPY）。

设计：min (w − w_uncon)ᵀ (Σ + εI) (w − w_uncon)，ε = 0.002
      s.t. 长期约束集（long-only、单资产上限、桶/大类上限、债券底仓、
           现金下限、波动预算、权重闭合）。
无约束目标本身可行时解就是它本身（风控段为 0），
越界时给出离它最近（上述度量）的合规组合。被裁掉的权重按协方差挪给别的资产，
有时会让某一类的超低配变号；全部挪动单独记入风控段，归因仍闭合。
落库前的 6 位舍入也在约束内完成（round_within_constraints）。
"""

from __future__ import annotations

import cvxpy as cp
import numpy as np

from ..schemas.config import AllocationConfig
from ..schemas.decision import GuardrailAction
from . import universe

TOL = 1e-6
METRIC_RIDGE = 2e-3          # 投影度量 Σ + εI 的 ε
# 投影目标的量级只有 1e-9 左右，低于求解器默认容差：不放大就会提前停在离最优解
# 几个基点的地方，可行组合也会被挪动。放大不改变最优解，只让容差起作用。
OBJECTIVE_SCALE = 1e6
# 波动预算绑得很紧时，上面的写法会让求解器数值失败；换成等价的范数约束再解一次
FALLBACK_SCALE = 1e4
WEIGHT_UNITS = 1_000_000     # 落库精度：1 个单位 = 1e-6 权重
MAX_ROUNDING_UNITS = 100     # 舍入最多挪动 1 个基点；27 个资产的残差合计也不到 14 个单位


class InfeasibleConstraintsError(ValueError):
    """约束集不可行：宁可响亮失败，也不输出和≠1 或越界的权重。"""


def pct_label(value: float) -> str:
    """阈值的百分比写法：整数不带小数，7.5% 不会被写成 8%。"""
    return f"{value * 100:.4g}%"


def _short_name(asset_id: str) -> str:
    for a in universe.load_universe()["assets"]:
        if a["id"] == asset_id:
            return a["short_name"]
    return asset_id


def asset_caps(asset_order: list[str], config: AllocationConfig) -> np.ndarray:
    """明细资产上限：single_asset_cap 与（若配置）风险敞口上限（万元→比例）取小。"""
    idx = {a: i for i, a in enumerate(asset_order)}
    caps = np.full(len(asset_order), config.single_asset_cap)
    caps[idx["cash"]] = 1.0
    for aid, wan in config.risk_caps_wan.items():
        if aid in idx and config.principal > 0:
            caps[idx[aid]] = min(caps[idx[aid]], wan * 10_000 / config.principal)
    return caps


def project(w_target: np.ndarray, sigma: np.ndarray, asset_order: list[str],
            config: AllocationConfig, vol_cap: bool = True) -> np.ndarray:
    """把目标权重投影到约束集内（离目标最近的合规组合）。

    投影度量 Σ + εI：纯 Σ 度量下现金（方差≈0）的偏移零成本，会被求解器
    当作自由变量任意挪动；加 εI 让每单位权重偏移都有代价。
    """
    n = len(asset_order)
    caps = asset_caps(asset_order, config)
    groups = _group_members(asset_order)

    w = cp.Variable(n)
    limits = [
        cp.sum(w) == 1,
        w >= 0,
        w <= caps,
        cp.sum(w[groups["cn_equity"]]) <= config.cn_equity_cap,
        cp.sum(w[groups["equity"]]) <= config.equity_class_cap,
        cp.sum(w[groups["bond"]]) >= config.bond_floor,
        w[asset_order.index("cash")] >= config.cash_floor,
    ]
    metric = sigma + METRIC_RIDGE * np.eye(n)
    attempts = [(OBJECTIVE_SCALE, limits)]
    if vol_cap:
        variance = cp.quad_form(w, cp.psd_wrap(sigma / config.target_vol ** 2))
        values, vectors = np.linalg.eigh(sigma)
        root = (vectors * np.sqrt(np.maximum(values, 0.0))).T / config.target_vol
        attempts = [(OBJECTIVE_SCALE, [*limits, variance <= 1]),
                    (FALLBACK_SCALE, [*limits, cp.norm(root @ w) <= 1])]
    status = "未求解"
    for scale, constraints in attempts:
        problem = cp.Problem(
            cp.Minimize(cp.quad_form(w - w_target, cp.psd_wrap(scale * metric))), constraints)
        try:
            problem.solve(solver=cp.CLARABEL)
        except cp.SolverError:
            status = "solver_error"
            continue
        status = problem.status
        break
    if status not in ("optimal", "optimal_inaccurate") or w.value is None:
        raise InfeasibleConstraintsError(
            f"风控约束集无解（status={status}）：{_why_infeasible(w, limits, sigma, asset_order, config)}")
    w_proj = np.maximum(np.asarray(w.value).flatten(), 0.0)
    return w_proj / w_proj.sum()


def _why_infeasible(w: cp.Variable, limits: list, sigma: np.ndarray, asset_order: list[str],
                    config: AllocationConfig) -> str:
    """指出是哪一条约束凑不齐。

    上下限是分组嵌套的：每组下限不超过上限、下限合计不超过 100%、上限合计不低于 100%，
    四条都满足就一定配得出来；还无解，就是目标波动率低于能做到的最低波动。
    """
    caps, groups = asset_caps(asset_order, config), _group_members(asset_order)
    bond, equity, cn = groups["bond"], groups["equity"], groups["cn_equity"]
    cash = asset_order.index("cash")
    room = {"bond": caps[bond].sum(), "cash": caps[cash]}
    if room["bond"] < config.bond_floor - TOL:
        return (f"{len(bond)} 只债券按各自上限最多配到 {pct_label(room['bond'])}，"
                f"低于债券底仓 {pct_label(config.bond_floor)}")
    if room["cash"] < config.cash_floor - TOL:
        return f"现金的敞口上限 {pct_label(room['cash'])} 低于现金下限 {pct_label(config.cash_floor)}"
    if config.bond_floor + config.cash_floor > 1 + TOL:
        return (f"债券底仓 {pct_label(config.bond_floor)} 加现金下限 "
                f"{pct_label(config.cash_floor)} 超过 100%")
    foreign = [i for i in equity if i not in cn]
    others = [i for i in range(len(asset_order)) if i not in equity]
    total = caps[others].sum() + min(
        config.equity_class_cap, min(config.cn_equity_cap, caps[cn].sum()) + caps[foreign].sum())
    if total < 1 - TOL:
        return f"各项上限合计只有 {pct_label(total)}，配不满 100%"
    calmest = cp.Problem(cp.Minimize(cp.quad_form(w, cp.psd_wrap(sigma / config.target_vol ** 2))), limits)
    try:
        calmest.solve(solver=cp.CLARABEL)
    except cp.SolverError:
        return "求解器没有收敛，请放宽约束再试"
    lowest = config.target_vol * float(np.sqrt(max(calmest.value or 0.0, 0.0)))
    if lowest > config.target_vol:
        return (f"满足其余约束时波动率最低也有 {pct_label(lowest)}，"
                f"高于目标波动率 {pct_label(config.target_vol)}")
    return "求解器没有收敛，请放宽约束再试"


def _group_members(asset_order: list[str]) -> dict[str, list[int]]:
    bucket_map = universe.bucket_of()
    class_map = universe.class_of_bucket()
    return {
        "cn_equity": [i for i, a in enumerate(asset_order) if bucket_map[a] == "cn_equity"],
        "equity": [i for i, a in enumerate(asset_order) if class_map[bucket_map[a]] == "equity"],
        "bond": [i for i, a in enumerate(asset_order) if class_map[bucket_map[a]] == "bond"],
    }


def round_within_constraints(weights: np.ndarray, asset_order: list[str],
                             config: AllocationConfig) -> dict[str, float]:
    """舍入到 6 位小数：合计恰为 1，且不因舍入越过单资产、桶、大类的上下限。

    全程用整数单位运算。先四舍五入，再修复被舍入推过界的分组，最后把合计残差
    交给仍有余量的最大权重资产（通常是现金）；没有合法去处时响亮失败，不硬塞。
    这里只修舍入误差：挪动超过 1 个基点说明投影结果本身越界，报错而不是悄悄改成合规。
    """
    exact = np.asarray(weights, dtype=float) * WEIGHT_UNITS
    if not np.isfinite(exact).all():
        raise ValueError("权重含有非有限值，不能落库")
    # +1e-3 个单位只吸收浮点表示误差（0.1×1e6 可能是 99999.999…），远小于 1 个单位
    caps = np.floor(asset_caps(asset_order, config) * WEIGHT_UNITS + 1e-3).astype(int)
    floors = np.zeros_like(caps)
    floors[asset_order.index("cash")] = int(np.ceil(config.cash_floor * WEIGHT_UNITS - 1e-3))
    units = np.clip(np.rint(exact).astype(int), floors, np.maximum(caps, floors))
    groups = _group_members(asset_order)
    ceilings = [
        (groups["cn_equity"], int(np.floor(config.cn_equity_cap * WEIGHT_UNITS + 1e-3))),
        (groups["equity"], int(np.floor(config.equity_class_cap * WEIGHT_UNITS + 1e-3))),
    ]
    bond = groups["bond"]
    bond_floor = int(np.ceil(config.bond_floor * WEIGHT_UNITS - 1e-3))

    for members, ceiling in ceilings:
        while units[members].sum() > ceiling:
            i = max((m for m in members if units[m] > 0), key=lambda m: (units[m] - exact[m], -m))
            units[i] -= 1
    while units[bond].sum() < bond_floor:
        room = [m for m in bond if units[m] < caps[m]]
        if not room:
            raise InfeasibleConstraintsError("6 位舍入后债券底仓无法满足：债券资产已全部触及上限")
        i = max(room, key=lambda m: (exact[m] - units[m], -m))
        units[i] += 1

    residual = WEIGHT_UNITS - int(units.sum())
    for i in sorted(range(len(units)), key=lambda m: (-units[m], m)):
        if residual == 0:
            break
        if residual > 0:
            room = int(caps[i] - units[i])
            for members, ceiling in ceilings:
                if i in members:
                    room = min(room, ceiling - int(units[members].sum()))
            step = min(residual, max(room, 0))
        else:
            room = int(units[i] - floors[i])
            if i in bond:
                room = min(room, int(units[bond].sum()) - bond_floor)
            step = -min(-residual, max(room, 0))
        units[i] += step
        residual -= step
    if residual != 0:
        raise InfeasibleConstraintsError("6 位舍入后找不到同时满足全部上下限且合计为 1 的权重")
    moved = np.abs(units - exact)
    if moved.max() > MAX_ROUNDING_UNITS:
        worst = int(moved.argmax())
        raise ValueError(f"待舍入的权重本身越界：{asset_order[worst]} 要挪动 "
                         f"{moved[worst] / WEIGHT_UNITS:.2%} 才合规")
    return {a: int(u) / WEIGHT_UNITS for a, u in zip(asset_order, units)}


def triggered_rules(actions: list[GuardrailAction]) -> list[GuardrailAction]:
    """越了界的规则。“风控投影”一行说的是它们触发之后做了什么，不算又一条规则。"""
    return [a for a in actions if a.triggered and a.rule != "projection"]


def apply_guardrails(w_uncon: np.ndarray, sigma: np.ndarray, asset_order: list[str],
                     config: AllocationConfig) -> tuple[np.ndarray, list[GuardrailAction]]:
    caps = asset_caps(asset_order, config)
    groups = _group_members(asset_order)
    cash = asset_order.index("cash")

    w_final = project(w_uncon, sigma, asset_order, config, vol_cap=True)

    port_vol_uncon = float(np.sqrt(max(w_uncon @ sigma @ w_uncon, 0.0)))
    port_vol_final = float(np.sqrt(max(w_final @ sigma @ w_final, 0.0)))
    cn_eq_w, eq_w, bond_w = (float(w_final[groups[g]].sum()) for g in ("cn_equity", "equity", "bond"))
    # 余量按落库精度比较：几只资产同时触顶时取上限最大的一只，不让 1e-12 的求解噪声决定显示谁
    max_asset_i = max(range(len(asset_order)),
                      key=lambda i: (round(float(w_final[i] - caps[i]), 6), caps[i]))

    actions = [
        GuardrailAction(rule="long_only", label="禁止做空",
                        triggered=bool((w_uncon < -TOL).any()),
                        detail="无约束目标出现负权重，已投影回多头区" if (w_uncon < -TOL).any()
                        else "所有明细资产目标权重均不低于 0"),
        GuardrailAction(rule=f"single_asset_cap_{pct_label(config.single_asset_cap)}", label="单一资产上限",
                        triggered=bool((w_uncon > caps + TOL).any()),
                        detail=f"最接近上限：{_short_name(asset_order[max_asset_i])} "
                               f"{w_final[max_asset_i]:.1%}（上限 {pct_label(caps[max_asset_i])}）"),
        GuardrailAction(rule=f"max_cn_equity_{pct_label(config.cn_equity_cap)}", label="中国股票桶上限",
                        triggered=bool(w_uncon[groups["cn_equity"]].sum() > config.cn_equity_cap + TOL),
                        detail=f"中国股票 {cn_eq_w:.1%}，上限 {pct_label(config.cn_equity_cap)}"),
        GuardrailAction(rule=f"max_equity_{pct_label(config.equity_class_cap)}", label="权益大类上限",
                        triggered=bool(w_uncon[groups["equity"]].sum() > config.equity_class_cap + TOL),
                        detail=f"权益大类 {eq_w:.1%}，上限 {pct_label(config.equity_class_cap)}"),
        GuardrailAction(rule=f"bond_floor_{pct_label(config.bond_floor)}", label="债券底仓下限",
                        triggered=bool(w_uncon[groups["bond"]].sum() < config.bond_floor - TOL),
                        detail=f"债券大类 {bond_w:.1%}，下限 {pct_label(config.bond_floor)}"),
        GuardrailAction(rule=f"cash_floor_{pct_label(config.cash_floor)}", label="现金下限",
                        triggered=bool(w_uncon[cash] < config.cash_floor - TOL),
                        detail=f"现金 {w_final[cash]:.1%}，下限 {pct_label(config.cash_floor)}"),
        GuardrailAction(rule=f"vol_budget_{pct_label(config.target_vol)}", label="波动预算",
                        triggered=bool(port_vol_uncon > config.target_vol + TOL),
                        detail=f"组合事前波动 {port_vol_final:.2%}，预算 {pct_label(config.target_vol)}"
                               + (f"（裁剪前 {port_vol_uncon:.2%}）" if port_vol_uncon > config.target_vol else "")),
    ]
    # 合规的目标投影后还是它自己：是否裁剪由上面的约束决定，不另设一个阈值
    clipped = any(a.triggered for a in actions)
    actions += [
        GuardrailAction(rule="weight_sum", label="权重闭合",
                        triggered=False,
                        detail=f"明细权重加总 {w_final.sum():.6f}，闭合误差 < 1e-6"),
        GuardrailAction(rule="projection", label="风控投影",
                        triggered=clipped,
                        detail="约束触发，已按协方差度量投影到最近合规组合" if clipped
                        else "无约束目标本身合规，未发生裁剪"),
    ]
    return w_final, actions
