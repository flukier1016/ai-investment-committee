"""API 层测试：11 个端点的契约与一致性。"""

import re
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.domain.labels import CLASS_ZH
from app.main import app
from app.schemas.config import AllocationConfig

ROOT = Path(__file__).resolve().parents[2]

client = TestClient(app)


def test_health():
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"


def test_meta():
    data = client.get("/api/meta").json()
    assert len(data["universe"]["assets"]) == 27
    assert len(data["universe"]["display_buckets"]) == 7
    assert len(data["universe"]["asset_classes"]) == 5
    assert len(data["scenarios"]["scenarios"]) >= 2
    names = {m["name"] for m in data["methods"]}
    assert names == {"Risk Parity", "Time Series Momentum",
                     "Merrill Lynch Investment Clock", "Equity Risk Premium",
                     "Black-Litterman Model"}


def test_config_defaults():
    data = client.get("/api/config/defaults").json()
    assert data["config"]["single_asset_cap"] == 0.10
    types = data["personality"]["all_types"]
    assert len(types) == 16
    # 每个类型给出的参数都要能直接保存；单一资产上限最多放宽到 35%
    assert max(t["single_asset_cap"] for t in types) == 0.35
    for t in types:
        AllocationConfig(target_vol=t["target_vol"], max_drawdown_tolerance=t["max_drawdown"],
                         single_asset_cap=t["single_asset_cap"], bond_floor=t["bond_floor"],
                         rebalance=t["rebalance"])


def test_config_page_limits_match_the_schema():
    """配置页按 config.ts 的范围收输入：上限要和后端一样，下限不能低于后端。"""
    source = (ROOT / "frontend/src/config.ts").read_text(encoding="utf-8")
    limits = {name: (float(low.replace("_", "")), float(high.replace("_", "")))
              for name, low, high in re.findall(r"^  (\w+): \[([\d._]+), ([\de._]+)\],", source, re.M)}
    choices = {name: re.findall(r"'(\w+)'", values)
               for name, values in re.findall(r"^  (\w+): \[('.+)\],", source, re.M)}
    schema = AllocationConfig.model_json_schema()["properties"]
    assert set(limits) | set(choices) | {"risk_caps_wan"} == set(schema)
    for name, (low, high) in limits.items():
        assert high == schema[name]["maximum"], name
        assert low >= schema[name].get("minimum", 0), name
        assert low > schema[name].get("exclusiveMinimum", -1), name
        assert low <= schema[name]["default"] <= high, name
    for name, values in choices.items():
        assert schema[name]["pattern"] == f"^({'|'.join(values)})$"


def test_run_decision_and_fetch():
    bundle = client.post("/api/decisions/run",
                         json={"scenario_id": "recovery_2026"}).json()
    assert abs(sum(bundle["target_weights"].values()) - 1) < 1e-6
    assert bundle["checks"]["attribution_closure"] is True
    decision_id = bundle["decision_id"]

    again = client.get(f"/api/decisions/{decision_id}").json()
    assert again["target_weights"] == bundle["target_weights"]

    record = client.get(f"/api/decisions/{decision_id}/record").json()
    assert record["decision_id"] == decision_id

    index = client.get("/api/decisions").json()
    assert any(d["decision_id"] == decision_id for d in index)


def test_run_with_custom_config_changes_result():
    base = client.post("/api/decisions/run",
                       json={"scenario_id": "recovery_2026"}).json()
    custom = dict(base["config"])
    custom["cash_floor"] = 0.15
    custom["single_asset_cap"] = 0.08
    changed = client.post("/api/decisions/run",
                          json={"scenario_id": "recovery_2026", "config": custom}).json()
    assert changed["decision_id"] != base["decision_id"]
    assert changed["target_weights"] != base["target_weights"]
    assert abs(sum(changed["target_weights"].values()) - 1) < 1e-6
    assert max(changed["target_weights"].values()) <= 0.08 + 1e-6 or \
        changed["target_weights"]["cash"] > 0.08  # 现金不受单资产上限约束


def test_overview():
    data = client.get("/api/overview?scenario_id=recovery_2026").json()
    assert abs(sum(data["class_weights"].values()) - 1) < 1e-6
    assert data["risk"]["vol_budget_use"] > 0


def test_scenario_compare():
    data = client.get("/api/scenarios/compare?base=recovery_2026&other=stagflation_2022").json()
    assert data["base"]["input_fingerprint"] != data["other"]["input_fingerprint"]
    assert any(abs(v) > 1e-4 for v in data["bucket_diff"].values())


def test_daily():
    data = client.get("/api/daily?scenario_id=recovery_2026").json()
    assert len(data["history"]) > 0
    assert abs(sum(data["ideal_weights"].values()) - 1) < 1e-6
    assert data["no_trade_band"] == 0.015


def test_weekly():
    data = client.get("/api/weekly-report?scenario_id=recovery_2026").json()
    assert data["markdown"].startswith("# 周度投资纪要")
    assert len(data["signals"]) == 4
    assert "Risk Parity" in data["markdown"]
    assert "CTA" not in data["markdown"]
    # 导出的纪要写中文大类名，不写 equity 这样的代号
    for name in CLASS_ZH.values():
        assert f"\n| {name} | " in data["markdown"], name
    assert not re.search(r"\| (equity|bond|commodity|fx|cash) \|", data["markdown"])


def test_pages_get_the_stored_numbers_not_a_rounded_copy():
    """先舍到 0.01% 再按 0.1% 显示，等于舍入两次：同一个权重在两页上会差 0.1。"""
    weekly = client.get("/api/weekly-report?scenario_id=recovery_2026").json()
    bundle = client.get(f"/api/decisions/{weekly['decision_id']}").json()
    prior = {b: parts["prior"] for b, parts in bundle["attribution"].items()}
    signals = {s["method"]: s for s in bundle["signals_by_id"].values()}
    for bucket, base in prior.items():
        assert weekly["strategic_base"][bucket] == pytest.approx(base, abs=2e-6), bucket
        assert signals["risk_parity"]["values"][bucket] == pytest.approx(base, abs=2e-6), bucket
        if bucket in weekly["tactical_tilts"]:
            tilt = bundle["bucket_weights"][bucket] - base
            assert weekly["tactical_tilts"][bucket] == pytest.approx(tilt, abs=2e-6), bucket
    assert signals["clock"]["confidence"] == signals["clock"]["values"]["probability"]
    views = [v["confidence"] for v in bundle["bl_inputs"]["views"] if v["view_id"].startswith("view_tsmom_")]
    assert signals["tsmom"]["confidence"] == pytest.approx(sum(views) / len(views), abs=1e-4)


def test_spread_desk_isolated():
    data = client.get("/api/spread-desk?scenario_id=recovery_2026").json()
    assert len(data["strategies"]) == 5
    assert "独立叠加账本" in data["constraints"]["isolation"]
    assert all("z" in s for s in data["strategies"])


@pytest.mark.parametrize("scenario,asof", [("recovery_2026", "2026-07-09"),
                                           ("stagflation_2022", "2022-10-14")])
def test_event_calendar_only_covers_the_two_weeks_after_the_decision(scenario, asof):
    """演示日历只有 2026 年 7 月的一周：2022 年的情景不能显示它，更不能写成“几天后”。"""
    for path in ("/api/cockpit", "/api/spread-desk"):
        events = client.get(path, params={"scenario_id": scenario}).json()["events"]
        assert bool(events) is asof.startswith("2026")
        for event in events:
            gap = (date.fromisoformat(event["date"]) - date.fromisoformat(asof)).days
            assert event["days_to"] == gap and 0 <= gap <= 14


def test_backtest():
    data = client.post("/api/backtest/run", json={}).json()
    assert "committee" in data["nav"]
    assert len(data["dates"]) == len(data["nav"]["committee"])
    strategies = {m["strategy"] for m in data["metrics"]}
    assert {"committee", "bm_6040", "bm_equal", "cash"}.issubset(strategies)


def test_unknown_scenario_404():
    res = client.post("/api/decisions/run", json={"scenario_id": "nope"})
    assert res.status_code == 404


@pytest.mark.parametrize("path", ["/api/decisions/dec_not_exist"])
def test_missing_decision_404(path):
    assert client.get(path).status_code == 404
