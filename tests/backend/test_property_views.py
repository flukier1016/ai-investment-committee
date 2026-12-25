"""观点与信号的可复算防线：页面上写的算式，代进去必须等于落库的数字。

旧实现有三处断点：倾斜在 ±1.2% 截断却不说明；置信度只落两位小数，用它代回
Ω 的公式最多差 6%；ERP 文字里的符号与实际倾斜相反。这里只用落库字段复算。
"""

from __future__ import annotations

import math
import re

import numpy as np
import pandas as pd
import pytest

from app.domain import universe
from app.domain.black_litterman import run_bl
from app.domain.covariance import shrunk_covariance
from app.domain.guardrails import apply_guardrails
from app.domain.market_data import MarketSlice, load_slice
from app.domain.pipeline import run_decision
from app.domain.signals import TSMOM_SCORE_CAP, clock_signal, erp_signal, tsmom_signal
from app.domain.views import CLOCK_Q_SCALE, CONFIDENCE_BOUNDS, ERP_Q_SCALE, Q_CAP, TSMOM_Q_SCALE, build_views
from app.schemas.config import AllocationConfig
from app.schemas.decision import View
from app.services.committee import build_committee_review

SCENARIOS = {"recovery_2026": "2026-07-09", "overheat_2025": "2025-06-30",
             "stagflation_2022": "2022-10-14", "recession_2023": "2023-06-30"}


@pytest.fixture(scope="module", params=SCENARIOS)
def replay(request, config):
    """一份落库记录，加上它引用的行情切片算出的协方差。"""
    record = run_decision(request.param, SCENARIOS[request.param], config)
    order = record.bl_inputs["asset_order"]
    sigma = shrunk_covariance(load_slice(record.asof[:10]).prices, order,
                              config.cov_window_days, config.shrinkage)
    return record, order, sigma


def _exposure(view: dict, order: list[str]) -> np.ndarray:
    return np.array([view["P"].get(a, 0.0) for a in order])


def test_q_equals_prior_anchor_plus_capped_tilt(replay):
    record, order, _ = replay
    pi = np.array([record.prior.pi[a] for a in order])
    for view in record.bl_inputs["views"]:
        assert view["tilt"] == pytest.approx(np.clip(view["tilt_raw"], -Q_CAP, Q_CAP), abs=1e-6)
        anchor = float(_exposure(view, order) @ pi)
        assert view["Q"] == pytest.approx(anchor + view["tilt"], abs=1.5e-5), view["view_id"]


def test_q_text_states_the_raw_tilt_and_whether_it_was_capped(replay):
    record, *_ = replay
    for view in record.bl_inputs["views"]:
        text = view["Q_derivation"]
        assert f"= {view['tilt_raw']:+.3%}" in text
        assert ("截断为" in text) is (view["tilt"] != view["tilt_raw"]), text
        # 文字里的乘式代进去，等于截断前倾斜（分位、概率、动量均按显示精度，容差取 2%）
        formula = text.split("信号倾斜 = ")[1].split(f" = {view['tilt_raw']:+.3%}")[0]
        assert _evaluate(formula) == pytest.approx(view["tilt_raw"], rel=0.02, abs=2e-5), text


def test_signal_strength_is_the_share_of_the_tilt_limit_its_view_uses(replay):
    """信号卡片的强度和观点的倾斜是同一件事，两边各定各的口径，读的人就对不上。"""
    record, *_ = replay
    limits = {"tsmom": lambda bucket: TSMOM_SCORE_CAP * TSMOM_Q_SCALE,
              "clock": lambda bucket: CLOCK_Q_SCALE[bucket], "erp": lambda bucket: ERP_Q_SCALE}
    for view in record.bl_inputs["views"]:
        signal = record.signals_by_id[view["source_signal_ids"][0]]
        bucket = view["view_id"].removeprefix(f"view_{signal.method}_")
        strength = signal.strength.get(bucket, signal.strength.get("cn_equity_vs_cn_bond"))
        limit = limits[signal.method](bucket)
        assert 0 <= strength <= 1
        assert abs(view["tilt_raw"]) == pytest.approx(strength * limit, abs=6e-4 * limit), view["view_id"]


def _evaluate(formula: str) -> float:
    """按三种观点的固定写法，把说明文字里的数字代成乘式。"""
    numbers = [float(n) for n in re.findall(r"[+-]?\d+(?:\.\d+)?", formula)]
    if "动量" in formula:                       # 均值（截断 ±2）× 尺度%
        score, limit, scale = numbers
        return min(max(score, -limit), limit) * scale / 100
    if "强度" in formula:                       # 强度 × 尺度% × 方向
        strength = float(re.search(r"强度 (\d+\.\d+)", formula)[1])
        scale = float(re.search(r"收益尺度 (\d+\.\d+)%", formula)[1])
        return strength * scale / 100 * int(re.search(r"方向 ([+-]\d)", formula)[1])
    percentile, middle, double, scale = numbers  # |分位% − 50%| × 2 × 尺度%
    return abs(percentile - middle) / 100 * double * scale / 100


def test_omega_can_be_recomputed_from_persisted_confidence_and_variance(replay, config):
    record, order, sigma = replay
    for view in record.bl_inputs["views"]:
        c, p = view["confidence"], _exposure(view, order)
        assert CONFIDENCE_BOUNDS[0] <= c <= CONFIDENCE_BOUNDS[1]
        # 两个数都按 6 位有效数字落库
        assert view["Omega"] == pytest.approx((1 - c) / c * view["view_variance"], rel=1.1e-5)
        # P 落库 4 位小数，方差随之有约 1e-3 的相对误差
        assert view["view_variance"] == pytest.approx(3 * config.tau * p @ sigma @ p, rel=5e-3)
        assert f"{c:.2%}" in view["confidence_derivation"]


def test_black_litterman_can_be_replayed_from_the_record_alone(replay, config):
    record, order, sigma = replay
    views = [View.model_validate(v) for v in record.bl_inputs["views"]]
    prior = np.array([record.prior.w_strategic[a] for a in order])
    result = run_bl(prior, sigma, views, order, record.prior.delta, record.prior.tau,
                    config.max_view_tilt)
    np.testing.assert_allclose(result.pi, [record.prior.pi[a] for a in order], atol=2e-6)
    for view, lam, raw in zip(views, result.lambdas, result.lambdas_raw, strict=True):
        assert lam == pytest.approx(view.lam, abs=5e-6), view.view_id
        assert raw == pytest.approx(view.lam_raw, rel=1e-3, abs=5e-6), view.view_id


def test_view_sizes_use_the_documented_scales(replay):
    """把说明书里的数字直接写在这里：读代码里的同一个常量，常量改错了测试也跟着错。"""
    record, *_ = replay
    signals = {s.method: s for s in record.signals_by_id.values()}
    momentum = {b: float(score) for b, score in re.findall(r"(\w+): score=([+-][\d.]+)", signals["tsmom"].derivation)}
    clock_scale = {"cn_equity": 0.027, "cn_bond": 0.0136, "foreign_bond": 0.0136, "commodity": 0.0214}
    favoured = {"复苏": {"cn_equity": 1, "commodity": 1, "cn_bond": -1},
                "过热": {"commodity": 1, "cn_bond": -1, "foreign_bond": -1},
                "滞胀": {"commodity": 1, "cn_equity": -1, "cn_bond": -1},
                "衰退": {"cn_bond": 1, "foreign_bond": 1, "cn_equity": -1, "commodity": -1}}
    clock = signals["clock"].values
    spoken = set()
    for view in record.bl_inputs["views"]:
        method, bucket = re.fullmatch(r"view_(tsmom|clock|erp)_(\w+)", view["view_id"]).groups()
        if method == "tsmom":
            expected = min(max(momentum[bucket], -2), 2) * 0.005
            tolerance = 0.005 * 0.006  # 推导里的动量均值只写两位小数
        elif method == "clock":
            spoken.add(bucket)
            expected = favoured[clock["regime"]][bucket] * (clock["probability"] - 0.25) / 0.75 * clock_scale[bucket]
            tolerance = 0.027 / 0.75 * 6e-5
        else:
            expected = abs(signals["erp"].values["percentile"] - 0.5) * 2 * 0.0143
            tolerance = 2 * 0.0143 * 6e-4
        assert view["tilt_raw"] == pytest.approx(expected, abs=tolerance + 1e-6), view["view_id"]
        assert view["tilt"] == pytest.approx(min(max(expected, -0.012), 0.012), abs=tolerance + 1e-6)
        assert 0.05 <= view["confidence"] <= 0.95
    assert spoken == set(favoured[clock["regime"]]), "时钟只对这个象限受益和承压的类别发言"


def test_the_erp_view_is_long_the_cheaper_side(replay):
    record, *_ = replay
    [signal] = [s for s in record.signals_by_id.values() if s.method == "erp"]
    views = [v for v in record.bl_inputs["views"] if v["view_id"].startswith("view_erp_")]
    favoured = signal.values["cn_equity_vs_cn_bond"]  # +1：股票便宜；-1：债券便宜
    assert len(views) == (favoured != 0)
    for view in views:
        legs = universe.aggregate_to_buckets({a: view["P"].get(a, 0.0) for a in universe.asset_ids()})
        assert (legs["cn_equity"], legs["cn_bond"]) == pytest.approx((favoured, -favoured), abs=2e-4)
        assert view["tilt"] > 0, "方向只由两条腿表达"


@pytest.mark.parametrize("probability,used", [(0.999, 0.95), (0.60, 0.60), (0.01, 0.05)])
def test_confidence_never_reaches_certainty(probability, used, replay, config):
    """置信度 100% 会让 Ω 变成零、观点变成硬约束；0% 会除以零。"""
    record, order, sigma = replay
    [clock] = [s for s in record.signals_by_id.values() if s.method == "clock"]
    clock = clock.model_copy(update={"values": clock.values | {"probability": probability}})
    views = build_views({"clock": clock}, {}, {}, {}, {"intra_bucket_inverse_vol": {}}, sigma, order, config)
    assert views and all(view.confidence == used for view in views)
    assert all(("限制在 [5%, 95%] 内" in view.confidence_derivation) is (used != probability) for view in views)


def test_clock_and_erp_views_hold_the_prior_mix_inside_each_bucket(replay):
    record, *_ = replay
    prior = record.prior.w_strategic
    checked = 0
    for view in record.bl_inputs["views"]:
        if view["view_id"].startswith("view_tsmom_"):
            continue
        for bucket in {universe.bucket_of()[a] for a in view["P"]}:
            members = universe.assets_in_bucket(bucket)
            total = sum(prior[a] for a in members)
            legs = {a: abs(view["P"][a]) for a in members}
            assert legs == pytest.approx({a: prior[a] / total for a in members}, abs=2e-4), view["view_id"]
            checked += len(set(legs.values())) > 1
    assert checked, "对照：桶内份额并非等权"


def test_a_bucket_capped_at_zero_still_has_a_defined_mix(config):
    """上限把中国股票压到零之后，底仓里只剩 1e-12 的求解噪声：观点腿要用投影前的逆波动率份额。"""
    members = universe.assets_in_bucket("cn_equity")
    record = run_decision("recovery_2026", "2026-07-09", AllocationConfig(risk_caps_wan=dict.fromkeys(members, 0)))
    [view] = [v for v in record.bl_inputs["views"] if v["view_id"] == "view_clock_cn_equity"]
    order = record.bl_inputs["asset_order"]
    sigma = shrunk_covariance(load_slice("2026-07-09").prices, order, config.cov_window_days, config.shrinkage)
    inverse = {a: 1 / math.sqrt(sigma[order.index(a), order.index(a)]) for a in members}
    assert view["P"] == pytest.approx({a: v / sum(inverse.values()) for a, v in inverse.items()}, abs=1e-4)


def test_every_attribution_segment_is_that_views_own_push(replay):
    """只查合计闭合，段与段互换也看不出来：逐条按 λ·(P − ΣP·底仓) 重算。"""
    record, order, sigma = replay
    prior = universe.aggregate_to_buckets(record.prior.w_strategic)
    pushed = dict.fromkeys(prior, 0.0)
    for view in record.bl_inputs["views"]:
        legs = universe.aggregate_to_buckets({a: view["P"].get(a, 0.0) for a in order})
        for bucket, base in prior.items():
            expected = view["lambda"] * (legs[bucket] - sum(view["P"].values()) * base)
            pushed[bucket] += expected
            booked = record.attribution[bucket].get(view["view_id"], 0.0)
            assert booked == pytest.approx(expected, abs=2e-5), (view["view_id"], bucket)
    for bucket, base in prior.items():
        guardrail = record.bucket_weights[bucket] - base - pushed[bucket]
        assert record.attribution[bucket].get("guardrail", 0.0) == pytest.approx(guardrail, abs=4e-5)


def test_the_text_says_what_became_of_each_views_lambda(record, config):
    """未采纳、到上限、一起重解各写各的，写出的两个数就是落库的 λ 和两条界限都不设时的 λ。"""
    seen = set()
    for view in record.bl_inputs["views"]:
        adopted, raw, text = view["lambda"], view["lambda_raw"], view["derivation"]
        if adopted == 0:
            seen.add("dropped")
            note = f"按方向纪律未采纳（两条界限都不设时 λ={raw:+.4f}）"
        elif abs(adopted) == config.max_view_tilt:
            seen.add("capped")
            note = f"λ 达到单观点倾斜上限，取 {adopted:+.4f}（两条界限都不设时为 {raw:+.4f}）"
        else:
            seen.add("solved again")
            note = f"其他观点碰到上限或未被采纳后一起重解，λ 由 {raw:+.4f} 变为 {adopted:+.4f}"
        assert text.endswith(note), (view["view_id"], text)
    assert seen == {"dropped", "capped", "solved again"}, "默认情景应三种都有，否则这条测试查不到什么"


def test_the_committee_says_only_what_the_figures_show(replay):
    """逐句对账：到上限的观点后验确实没到目标，反号才写反号，冲突给的是风控之后的偏离。
    原先一律写“判断比采纳量更强”，15 条反号的也这么写；冲突给的是风控之前的数，有 5 处连方向都反了。"""
    record, order, sigma = replay
    views = {v["view_id"]: v for v in record.bl_inputs["views"]}
    prior = np.array([record.prior.w_strategic[a] for a in order])
    posterior = record.prior.delta * sigma @ (prior + sum(v["lambda"] * _exposure(v, order) for v in views.values()))
    base = universe.aggregate_to_buckets(record.prior.w_strategic)
    challenges = build_committee_review(record)["challenges"]
    for challenge in (c for c in challenges if c["kind"] == "capped"):
        view, reply = views[challenge["refs"]["view_id"]], challenge["response"]["text"]
        missing = (view["Q"] - _exposure(view, order) @ posterior) * np.sign(view["lambda"])
        assert missing > -1e-5 and "还没到它的目标" in challenge["text"], challenge["id"]
        assert f"两条界限都不设时它的 λ 是 {view['lambda_raw']:+.4f}" in reply
        assert ("反号" in reply) is (view["lambda_raw"] * view["lambda"] < 0), challenge["id"]
    for challenge in (c for c in challenges if c["kind"] == "conflict"):
        bucket, reply = challenge["refs"]["bucket"], challenge["response"]["text"]
        said = re.search(r"最终比底仓 ([+-][\d.]+) 个百分点(?:，其中风控投影 ([+-][\d.]+))?", reply)
        assert float(said[1]) == pytest.approx((record.bucket_weights[bucket] - base[bucket]) * 100, abs=0.051)
        clipped = record.attribution[bucket].get("guardrail", 0.0)
        assert float(said[2] or 0) == pytest.approx(clipped * 100, abs=0.051), bucket
        assert "-0.0" not in reply
    assert {"capped", "conflict"} <= {c["kind"] for c in challenges}


def test_a_segment_that_is_off_by_one_basis_point_is_not_reported_as_closed(monkeypatch, config):
    """残差会并进最大的一段，页面上合计总是对的；算错了只能靠并入之前的残差看出来。"""
    def shifted(*args):
        result = run_bl(*args)
        result.view_contribs[0][0] += 1e-4
        return result

    monkeypatch.setattr("app.domain.pipeline.run_bl", shifted)
    checks = run_decision("recovery_2026", "2026-07-09", config).checks
    assert checks["attribution_closure"] is False
    assert checks["attribution_residual_max"] == pytest.approx(1e-4, rel=0.05)


def test_rounding_leftovers_go_to_the_largest_segment(monkeypatch, config):
    """每段照实四舍五入，凑整的零头只给最大的一段；给最小的一段，它的数字就不可信了。"""
    exact = []
    monkeypatch.setattr("app.domain.pipeline.run_bl", lambda *args: exact.append(run_bl(*args)) or exact[-1])
    record = run_decision("recovery_2026", "2026-07-09", config)
    order, bucket_of = record.bl_inputs["asset_order"], universe.bucket_of()
    for bucket, segments in record.attribution.items():
        largest = max(segments, key=lambda name: abs(segments[name]))
        for view, contribution in zip(record.bl_inputs["views"], exact[0].view_contribs, strict=True):
            push = sum(c for a, c in zip(order, contribution) if bucket_of[a] == bucket)
            if view["view_id"] != largest:
                assert segments.get(view["view_id"], 0.0) == pytest.approx(push, abs=5.1e-7)


def test_posterior_and_volatility_are_rebuilt_from_the_stored_figures(replay):
    record, order, sigma = replay
    prior = np.array([record.prior.w_strategic[a] for a in order])
    pushes = sum(view["lambda"] * _exposure(view, order) for view in record.bl_inputs["views"])
    posterior = record.prior.delta * sigma @ (prior + pushes)
    for bucket, stored in record.posterior_ER.items():
        inside = [i for i, a in enumerate(order) if universe.bucket_of()[a] == bucket]
        assert stored == pytest.approx(np.average(posterior[inside], weights=prior[inside]), abs=1.5e-5), bucket
    target = np.array([record.target_weights[a] for a in order])
    assert record.checks["portfolio_vol"] == pytest.approx(math.sqrt(target @ sigma @ target), abs=1.5e-5)


@pytest.mark.parametrize("tau", [1e-7, 0.01, 0.5])
def test_tau_cancels_out_of_the_weights(tau, record):
    """Ω 与 τ 同比例，τ 在 λ 里约掉：调它不该改变任何权重，再小也一样。"""
    changed = run_decision(record.scenario_id, record.asof, AllocationConfig(tau=tau))
    assert changed.target_weights == pytest.approx(record.target_weights, abs=2e-5)


def test_more_confidence_moves_the_final_weights_the_views_way(replay, config):
    """只调高一条观点的置信度，它看好（看空）的资产在风控之后的合计仓位不能减少（增加）。
    先解再截断的旧做法在滞胀情景里相反：越看空中国股票，仓位越高，从 0 加到 4.4%。"""
    record, order, sigma = replay
    views = [View.model_validate(v) for v in record.bl_inputs["views"]]
    prior = np.array([record.prior.w_strategic[a] for a in order])
    for k, view in enumerate(views):
        legs = np.sign(_exposure(record.bl_inputs["views"][k], order)) * np.sign(view.tilt)
        held = []
        for confidence in (0.05, 0.5, 0.95):
            omega = (1 - confidence) / confidence * view.view_variance
            changed = [*views[:k], view.model_copy(update={"Omega": omega}), *views[k + 1:]]
            result = run_bl(prior, sigma, changed, order, record.prior.delta, record.prior.tau, config.max_view_tilt)
            held.append(float(legs @ apply_guardrails(result.w_uncon, sigma, order, config)[0]))
        assert all(b >= a - 1e-6 for a, b in zip(held, held[1:])), (view.view_id, held)


# ---- 信号公式：用自造行情手算 ----

def _slice(prices: pd.DataFrame, **frames) -> MarketSlice:
    empty = pd.DataFrame()
    return MarketSlice(asof=prices.index[-1], prices=prices,
                       macro=frames.get("macro", empty), erp=frames.get("erp", empty),
                       fingerprint="0" * 64)


def _prices(drift: float, days: int = 400) -> pd.DataFrame:
    """每日漂移固定、叠加 ±0.5% 交替波动的 27 条行情。"""
    index = pd.bdate_range("2025-01-01", periods=days)
    wiggle = np.where(np.arange(days) % 2, 0.005, 0.0)
    path = np.exp(drift * np.arange(days) + wiggle)
    return pd.DataFrame({a: path for a in universe.asset_ids()}, index=index)


def test_momentum_matches_its_definition_and_skips_the_last_month(config):
    prices = _prices(0.001)
    scores = tsmom_signal(_slice(prices), config)[1]["asset_scores"]
    path = prices["gold"].to_numpy()
    momentum = path[-22] / path[-274] - 1
    volatility = np.diff(np.log(path))[-60:].std(ddof=1) * math.sqrt(252)
    assert scores["gold"] == pytest.approx(momentum / volatility, rel=1e-12)
    # 价格换单位不改变分数；最近 21 日暴涨只影响波动率分母，不影响动量分子
    rescaled = tsmom_signal(_slice(prices * 100), config)[1]["asset_scores"]
    assert rescaled["gold"] == pytest.approx(scores["gold"], rel=1e-9)
    spiked = prices.copy()
    spiked.iloc[-21:] *= 1.5
    spiked_vol = np.diff(np.log(spiked["gold"].to_numpy()))[-60:].std(ddof=1) * math.sqrt(252)
    assert tsmom_signal(_slice(spiked), config)[1]["asset_scores"]["gold"] == pytest.approx(
        momentum / spiked_vol, rel=1e-12)


@pytest.mark.parametrize("drift,direction", [(0.001, 1), (-0.001, -1), (0.0, 0)])
def test_momentum_direction_follows_the_trend(drift, direction, config):
    values = tsmom_signal(_slice(_prices(drift)), config)[0].values
    assert set(values.values()) == {direction}


def test_a_bucket_speaks_from_a_quarter_of_a_standard_unit(replay, config):
    """桶内平均分的绝对值到 0.25 才发言，到不了就不说话。"""
    record, *_ = replay
    signal, detail = tsmom_signal(load_slice(record.asof), config)
    for bucket, score in detail["bucket_scores"].items():
        assert signal.values[bucket] == (np.sign(score) if abs(score) >= 0.25 else 0), bucket


def test_momentum_view_only_holds_assets_moving_with_it(replay, config):
    """设计稿写的是“正分截面归一”：看多观点不买正在下跌的资产，更不能跌得越多买得越多。"""
    record, order, _ = replay
    detail = tsmom_signal(load_slice(record.asof[:10]), config)[1]
    seen = 0
    for view in record.bl_inputs["views"]:
        bucket = view["view_id"].removeprefix("view_tsmom_")
        if bucket not in detail["bucket_scores"]:
            continue
        direction = np.sign(view["tilt_raw"])
        aligned = {a: detail["asset_scores"][a] * direction for a in universe.assets_in_bucket(bucket)}
        total = sum(v for v in aligned.values() if v > 0)
        expected = {a: v / total for a, v in aligned.items() if v > 0}
        assert view["P"] == pytest.approx(expected, abs=1e-4), view["view_id"]
        seen += 1
    assert seen >= 3


def test_signal_card_shows_the_confidence_that_reaches_omega(replay):
    """卡片和观点原先各有一套动量置信度公式，卡片写 48%，进 Ω 的是 53% 至 57%。"""
    record, *_ = replay
    for signal in record.signals_by_id.values():
        used = [v["confidence"] for v in record.bl_inputs["views"]
                if v["source_signal_ids"] == [signal.signal_id]]
        if used:
            assert signal.confidence == pytest.approx(np.mean(used), abs=0.0051), signal.method


def test_every_bucket_is_either_spoken_for_or_abstained(replay):
    """既没有方向也没有弃权标记的桶，看起来像漏算。"""
    record, *_ = replay
    for signal in record.signals_by_id.values():
        if signal.layer == "strategic":
            continue
        spoken = {b for v in record.bl_inputs["views"] if v["source_signal_ids"] == [signal.signal_id]
                  for b in {universe.bucket_of()[a] for a in v["P"]}}
        assert spoken | set(signal.abstain) == set(universe.bucket_ids()), signal.method
        assert not spoken & set(signal.abstain), signal.method


def test_clock_probabilities_are_a_distribution_and_rise_with_growth(config):
    prices = _prices(0.0)

    def probabilities(pmi: float) -> dict:
        macro = pd.DataFrame({"month": [f"2026-0{m}" for m in range(1, 7)],
                              "publish_date": pd.date_range("2026-01-31", periods=6, freq="ME"),
                              "pmi_cn": [50.0] * 5 + [pmi], "cpi_yoy_cn": [2.5] * 6})
        return clock_signal(_slice(prices, macro=macro), config)[1]["probs"]

    flat = probabilities(50.0)
    assert set(flat.values()) == {0.25}, "增长与通胀都在中性点时四象限等概率"
    growth = [sum(probabilities(p)[r] for r in ("recovery", "overheat"))
              for p in (48.0, 49.0, 50.0, 51.0, 52.0)]
    assert growth == sorted(growth) and growth[0] < 0.5 < growth[-1]
    for pmi in (48.0, 51.0):
        assert sum(probabilities(pmi).values()) == pytest.approx(1.0, abs=2e-4)


@pytest.mark.parametrize("pmi,cpi,regime,tilts", [
    (52.0, 0.5, "复苏", {"cn_equity": 1, "commodity": 1, "cn_bond": -1}),
    (52.0, 4.5, "过热", {"commodity": 1, "cn_bond": -1, "foreign_bond": -1}),
    (48.0, 4.5, "滞胀", {"commodity": 1, "cn_equity": -1, "cn_bond": -1}),
    (48.0, 0.5, "衰退", {"cn_bond": 1, "foreign_bond": 1, "cn_equity": -1, "commodity": -1}),
])
def test_each_quadrant_tilts_the_documented_way(pmi, cpi, regime, tilts, config):
    """四个象限各造一份宏观数据，不靠演示数据碰巧覆盖到哪一个。"""
    macro = pd.DataFrame({"month": [f"2026-0{m}" for m in range(1, 7)],
                          "publish_date": pd.date_range("2026-01-31", periods=6, freq="ME"),
                          "pmi_cn": [50.0] * 5 + [pmi], "cpi_yoy_cn": [2.5] * 5 + [cpi]})
    signal, _ = clock_signal(_slice(_prices(0.0), macro=macro), config)
    assert signal.values["regime"] == regime
    assert {b: signal.values.get(b, 0) for b in tilts} == tilts
    assert not [b for b in universe.bucket_ids() if b not in tilts and signal.values.get(b)]


@pytest.mark.parametrize("last,direction,percentile", [
    (0.09, 1, 1.0),       # 股债利差历史最高：股便宜，超配股票
    (0.01, -1, 1 / 200),  # 历史最低：股贵，低配股票
])
def test_erp_direction_and_percentile(last, direction, percentile, config):
    index = pd.bdate_range("2025-01-01", periods=200)
    spread = np.linspace(0.03, 0.06, 200)
    spread[-1] = last
    erp = pd.DataFrame({"csi300_ep": spread + 0.02, "cgb10y_yield": 0.02}, index=index)
    signal, detail = erp_signal(_slice(_prices(0.0), erp=erp), config)
    assert detail["direction"] == direction
    assert detail["percentile"] == pytest.approx(percentile)
    assert signal.params["percentile_observations"] == 200
    assert "近 200 个交易日" in signal.rationale and "不足三年" in signal.rationale
