"""决策-结果闭环账本 + 委员会正反检验。

对应 V3 第 7.4 节 outcomes analysis 与运行时监控「信号命中率」维度。
"""

import numpy as np
import pandas as pd
import pytest

from app.domain import universe
from app.domain.market_data import _prices, trading_dates
from app.domain.pipeline import run_decision
from app.schemas.config import AllocationConfig
from app.services import outcomes
from app.services.committee import build_committee_review


@pytest.fixture(scope="module")
def isolated_outcomes(tmp_path_factory):
    path = tmp_path_factory.mktemp("outcomes") / "outcomes.json"
    original = outcomes.OUTCOMES_PATH
    outcomes.OUTCOMES_PATH = path
    yield path
    outcomes.OUTCOMES_PATH = original


@pytest.fixture(scope="module")
def config():
    return AllocationConfig()


def test_pending_then_resolve_lifecycle(isolated_outcomes, config):
    # 历史情景（其后有充足价格数据）→ 可解算
    record = run_decision("stagflation_2022", "2022-10-14", config)
    outcomes.store_pending(record)
    # 幂等：重复写不产生第二条
    outcomes.store_pending(record)
    assert outcomes.resolve_pending() == 1
    summary = outcomes.summarize()
    assert summary["resolved_count"] == 1
    entry = summary["entries"][0]
    assert entry["status"] == "resolved"
    # α 口径自洽：realized − bench_equal == alpha_vs_equal
    assert abs(entry["realized_return"] - entry["benchmark_returns"]["bm_equal"]
               - entry["alpha_vs_equal"]) < 1e-9
    # 观点命中只统计被采纳的观点
    view_ids_adopted = {v["view_id"] for v in record.bl_inputs["views"]
                        if v.get("lambda", 0.0) != 0.0}
    for h in entry["view_hits"]:
        assert h["view_id"] in view_ids_adopted
        assert h["method"] in {"tsmom", "clock", "erp"}


def test_alpha_is_the_difference_of_the_two_stored_returns():
    """收益 2.1584%、基准 2.5186%：各自舍入后差 −0.361%，先相减再舍入却是 −0.360%。"""
    dates = pd.bdate_range("2026-01-01", periods=outcomes.HORIZON_DAYS + 1)
    prices = pd.DataFrame(1.0, index=dates, columns=universe.asset_ids())
    prices.iloc[-1] = 1.025186
    prices.loc[dates[-1], "cash"] = 1.021584
    entry = {"asof": dates[0].date().isoformat(), "target_weights": {"cash": 1.0}, "views": []}
    resolved = outcomes._resolve_entry(entry, prices, dates)
    assert resolved["realized_return"] == 0.02158
    assert resolved["benchmark_returns"]["bm_equal"] == resolved["benchmark_returns"]["bm_6040"] == 0.02519
    assert resolved["alpha_vs_equal"] == resolved["alpha_vs_6040"] == -0.00361


def test_zero_excess_is_not_a_view_hit_in_either_direction():
    """零超额不算命中：旧写法 (超额>0)==(方向>0) 会把看空观点的零超额记成命中。"""
    dates = pd.bdate_range("2026-01-01", periods=outcomes.HORIZON_DAYS + 1)
    flat = pd.DataFrame(1.0, index=dates, columns=universe.asset_ids())
    views = [{"view_id": f"v{sign}", "method": "tsmom", "P": {"gold": 1.0}, "Q": 0.0,
              "lambda": 0.01 * sign, "tilt_sign": sign} for sign in (1, -1)]
    entry = {"asof": dates[0].date().isoformat(), "target_weights": {"cash": 1.0},
             "views": views, "regime": None}
    resolved = outcomes._resolve_entry(entry, flat, dates)
    assert [h["hit"] for h in resolved["view_hits"]] == [False, False]


def test_view_direction_comes_from_the_persisted_tilt():
    view = {"P": {"gold": 1.0}, "Q": 0.02, "tilt": -0.001}
    assert outcomes._view_tilt_sign(view, {"gold": 0.0}) == -1
    legacy = {"P": {"gold": 1.0}, "Q": 0.02}
    assert outcomes._view_tilt_sign(legacy, {"gold": 0.0}) == 1


def test_weekend_decision_is_bought_at_the_next_close(config):
    """周日公布的数据已经用进决策，收益只能从周一收盘起算，不能倒回上周五。"""
    prices, dates = _prices(), trading_dates()
    for asof, start in (("2023-09-08", "2023-09-08"), ("2023-09-10", "2023-09-11")):
        entry = outcomes.make_pending(run_decision("weekend", asof, config))
        resolved = outcomes._resolve_entry(entry, prices, dates)
        assert resolved["resolved_span"]["start"] == start
        held = dates.get_loc(resolved["resolved_span"]["end"]) - dates.get_loc(start)
        assert held == outcomes.HORIZON_DAYS


def test_revised_prices_reopen_resolved_entries(tmp_path, monkeypatch, config, rewrite_demo_data):
    """持有期里的价格后来修订了，命中率和 α 要跟着变，不能一直停在旧价格上。"""
    record = run_decision("stagflation_2022", "2022-10-14", config)

    def resolved(name: str) -> dict:
        monkeypatch.setattr(outcomes, "OUTCOMES_PATH", tmp_path / f"{name}.json")
        outcomes.store_pending(record)
        outcomes.resolve_pending()
        return outcomes._load()["entries"][record.decision_id]

    before = resolved("ledger")
    assert outcomes.resolve_pending() == 0, "行情没变就不重算"
    end = before["resolved_span"]["end"]

    def revise(frame: pd.DataFrame) -> pd.DataFrame:
        frame.loc[end] = frame.loc[end] * np.linspace(0.97, 1.03, frame.shape[1])
        return frame

    rewrite_demo_data("market_prices.csv", revise)
    after = resolved("ledger")
    assert after == resolved("fresh"), "旧账本重算后应与从头解算一致"
    assert after["realized_return"] != before["realized_return"]
    assert after["target_weights"] == before["target_weights"], "决策本身不变"

    # 数据退回到还没到期的时候，或到期日缺价：回到待解算，不留过时的结果
    rewrite_demo_data("market_prices.csv", lambda df: df.assign(gold=df["gold"].where(df.index != end)))
    assert resolved("ledger")["status"] == "pending"
    assert outcomes.summarize()["resolved_count"] == 0


def test_a_decision_is_settled_on_the_last_day_of_its_holding_period(config):
    """持有期满的那天正好是最新一天：当天就算得出；晚一天的决策还差一天，继续等。"""
    prices, dates = _prices(), trading_dates()
    due, early = dates[-1 - outcomes.HORIZON_DAYS], dates[-outcomes.HORIZON_DAYS]
    settled, waiting = (outcomes._resolve_entry(
        outcomes.make_pending(run_decision("horizon", day.date().isoformat(), config)), prices, dates)
        for day in (due, early))
    assert settled["resolved_span"]["end"] == dates[-1].date().isoformat()
    assert waiting is None


def test_panel_end_decision_stays_pending(isolated_outcomes, config):
    # as-of = 数据终点的决策没有未来价格 → 必须保持 pending，不得硬解算
    record = run_decision("recovery_2026", "2026-07-09", config)
    outcomes.store_pending(record)
    outcomes.resolve_pending()
    summary = outcomes.summarize()
    assert any(p["decision_id"] == record.decision_id for p in summary["pending"])


def test_backfill_idempotent(isolated_outcomes, config):
    added_first = outcomes.backfill_from_backtest(config)
    assert added_first > 40  # 55 期回测决策
    assert outcomes.backfill_from_backtest(config) == 0  # 幂等
    summary = outcomes.summarize()
    assert summary["resolved_count"] >= added_first - 2  # 最后一两期无未来数据
    for method, s in summary["method_hit_rates"].items():
        assert 0.0 <= s["hit_rate"] <= 1.0
        assert s["total"] > 0


def _public_outcomes(client, scenario_id: str) -> dict:
    return client.get("/api/outcomes", params={"scenario_id": scenario_id, "backfill": True}).json()


def test_opening_the_ledger_settles_what_has_come_due(tmp_path, monkeypatch, config):
    """行情更新之后，不用再跑决策或回填，打开结果页就能看到到期的那几期。"""
    from fastapi.testclient import TestClient

    from app.main import app

    monkeypatch.setattr(outcomes, "OUTCOMES_PATH", tmp_path / "outcomes.json")
    outcomes.store_pending(run_decision("backtest", "2025-06-30", config, mode="backtest"))
    shown = TestClient(app).get("/api/outcomes").json()
    assert (shown["resolved_count"], shown["pending_count"]) == (1, 0)


def test_visitors_cannot_move_the_published_hit_rate(tmp_path, monkeypatch):
    """命中率的样本固定为默认配置逐期回测：访客换着本金反复运行，别人看到的数字不变。"""
    from fastapi.testclient import TestClient

    from app.main import app
    from app.services import store

    monkeypatch.setattr(store, "RUNS", tmp_path)
    monkeypatch.setattr(outcomes, "OUTCOMES_PATH", tmp_path / "outcomes.json")
    client = TestClient(app)
    before = _public_outcomes(client, "recovery_2026")
    assert before["resolved_count"] > 40
    for i in range(12):  # 只换本金：权重完全相同，编号各不相同
        response = client.post("/api/decisions/run", json={
            "scenario_id": "recovery_2026", "asof": f"2025-06-{16 + i:02d}",
            "config": {"principal": 1_000_000 + i}})
        assert response.status_code == 200
    assert len(outcomes._load()["entries"]) == before["resolved_count"] + before["pending_count"] + 12
    assert _public_outcomes(client, "recovery_2026") == before


def test_historical_scenario_only_sees_outcomes_known_by_then(tmp_path, monkeypatch):
    """2022 年的情景不能显示 2023 至 2026 年才知道的命中率；到期日在 as-of 之后的算待解算。"""
    from fastapi.testclient import TestClient

    from app.main import app
    from app.services import store

    monkeypatch.setattr(store, "RUNS", tmp_path)
    monkeypatch.setattr(outcomes, "OUTCOMES_PATH", tmp_path / "outcomes.json")
    client = TestClient(app)
    full = _public_outcomes(client, "recovery_2026")
    then = _public_outcomes(client, "stagflation_2022")
    assert then["asof"] == "2022-10-14"
    entries = outcomes._load()["entries"].values()
    known = [e for e in entries
             if e["status"] == "resolved" and e["resolved_span"]["end"] <= "2022-10-14"]
    made = [e for e in entries if e["asof"] <= "2022-10-14"]
    assert 0 < then["resolved_count"] == len(known) < full["resolved_count"]
    assert then["pending_count"] == len(made) - len(known)
    assert all(e["resolved_span"]["end"] <= "2022-10-14" for e in then["entries"])
    assert then["avg_alpha_vs_equal"] == pytest.approx(
        sum(e["alpha_vs_equal"] for e in known) / len(known), abs=1e-5)


def test_backfill_drops_entries_of_a_retired_default_config(tmp_path, monkeypatch, config):
    monkeypatch.setattr(outcomes, "OUTCOMES_PATH", tmp_path / "outcomes.json")
    retired = run_decision("backtest", "2024-03-29", AllocationConfig(target_vol=0.07), mode="backtest")
    visitor = run_decision("recovery_2026", "2024-03-29", AllocationConfig(target_vol=0.07))
    for record in (retired, visitor):
        outcomes.store_pending(record)
    outcomes.backfill_from_backtest(config)
    entries = outcomes._load()["entries"]
    assert retired.decision_id not in entries and visitor.decision_id in entries


def test_committee_review_refs_are_traceable(config):
    record = run_decision("stagflation_2022", "2022-10-14", config)
    review = build_committee_review(record)
    valid_view_ids = {v["view_id"] for v in record.bl_inputs["views"]}
    valid_rules = {a.rule for a in record.guardrail_actions}
    assert review["verdict"]["result"] in {"clean_pass", "pass_with_notes", "blocked"}
    assert review["verdict"]["score"]["closure_ok"] is True
    for c in review["challenges"]:
        assert c["response"]["text"], "每条质疑必须有回应"
        refs = c["refs"]
        if "view_id" in refs:
            assert refs["view_id"] in valid_view_ids
        if "view_ids" in refs:
            assert set(refs["view_ids"]).issubset(valid_view_ids)
        if "rule" in refs:
            assert refs["rule"] in valid_rules


@pytest.mark.parametrize("asof", ["2022-10-14", "2024-02-29", "2025-06-30", "2026-07-09"])
def test_conflict_means_two_views_disagree_about_the_same_bucket(asof, config):
    """归因含预算中性的资金腾挪：一条观点加仓，别的桶都会小额减仓，那不算专家意见冲突。"""
    record = run_decision("conflict", asof, config)
    flagged = {c["refs"]["bucket"]: c["refs"]["view_ids"]
               for c in build_committee_review(record)["challenges"] if c["kind"] == "conflict"}
    for bucket in universe.bucket_ids():
        members = set(universe.assets_in_bucket(bucket))
        push = {v["view_id"]: sum(w for a, w in v["P"].items() if a in members) * v["lambda"]
                for v in record.bl_inputs["views"]}
        opinions = {k: x for k, x in push.items() if abs(x) > 5e-4}
        disagree = min(opinions.values(), default=0) < 0 < max(opinions.values(), default=0)
        assert (bucket in flagged) is disagree, bucket
        if disagree:
            assert set(flagged[bucket]) == set(opinions)
    assert "cash" not in flagged and 1 <= len(flagged) < 7


def test_committee_counts_match_record(config):
    record = run_decision("recovery_2026", "2026-07-09", config)
    review = build_committee_review(record)
    score = review["verdict"]["score"]
    views = record.bl_inputs["views"]
    assert score["views_total"] == len(views)
    assert score["views_adopted"] == sum(1 for v in views if v.get("lambda", 0.0) != 0.0)
    lit = {a.rule for a in record.guardrail_actions if a.triggered}
    assert "projection" in lit and score["guardrails_triggered"] == len(lit - {"projection"})


def test_every_page_counts_the_same_triggered_rules(tmp_path, monkeypatch):
    """“风控投影”说的是触发之后做了什么，不是又一条规则：原先各处都把它多算了一条。"""
    from app.services import store
    from app.services.report import write_decision_report
    from app.services.weekly import build_weekly

    monkeypatch.setattr(store, "RUNS", tmp_path)
    relaxed = AllocationConfig(single_asset_cap=0.4, cn_equity_cap=0.9, equity_class_cap=0.9, bond_floor=0.0)
    for config in (AllocationConfig(), relaxed):
        record = run_decision("recovery_2026", "2026-07-09", config)
        store.save(record)
        rules = [a for a in record.guardrail_actions if a.rule != "projection"]
        lit = sum(a.triggered for a in rules)
        assert lit == (0 if config is relaxed else 1)
        review = build_committee_review(record)
        assert [c["kind"] for c in review["challenges"]].count("guardrail") == lit
        assert ("风控无触发" if not lit else f"风控触发 {lit} 项") in review["verdict"]["text"]
        weekly = build_weekly("recovery_2026", "2026-07-09", config)
        assert weekly["guardrail_summary"] == {"total": len(rules), "triggered": lit}
        assert len(weekly["risk_events"]) == lit
        assert f"风控规则 {len(rules)} 条，触发 {lit} 条" in weekly["markdown"]
        assert f"风控规则：共 {len(rules)} 条，触发 {lit} 条" in write_decision_report(record)
        row = next(r for r in store.list_index() if r["decision_id"] == record.decision_id)
        assert row["guardrails_triggered"] == lit


def test_outcomes_concurrent_writes(isolated_outcomes, config, monkeypatch):
    """不同决策并发追加必须全保留，防 read-modify-replace 丢更新。"""
    import threading
    import time

    base = run_decision("stagflation_2022", "2022-10-14", config)
    records = [base.model_copy(update={
        "decision_id": f"{base.decision_id}_concurrent_{i}",
        "scenario_id": f"concurrent_{i}",
    }) for i in range(8)]
    barrier = threading.Barrier(len(records))
    errors: list[Exception] = []
    original_atomic_write = outcomes._atomic_write

    def delayed_atomic_write(path, payload):
        # 放大无锁实现中“所有线程读到同一旧快照后依次覆盖”的竞态窗口。
        time.sleep(0.02)
        original_atomic_write(path, payload)

    monkeypatch.setattr(outcomes, "_atomic_write", delayed_atomic_write)

    def worker(record):
        try:
            barrier.wait(timeout=5)
            outcomes.store_pending(record)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(record,)) for record in records]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=10)
    assert all(not th.is_alive() for th in threads), "并发写线程未按期结束"
    assert not errors, f"并发写账本异常: {errors[:2]}"
    assert {record.decision_id for record in records}.issubset(outcomes._load()["entries"])
