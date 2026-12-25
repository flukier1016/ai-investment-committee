"""可追溯：页面上出现的每个决策编号都能打开，并且能回到输入数据和参数。"""

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from app.cli import app as cli_app
from app.domain.market_data import load_slice
from app.domain.pipeline import run_decision
from app.main import app
from app.schemas.config import AllocationConfig
from app.services import store
from app.services.replay import replay

client = TestClient(app)
SCENARIOS = {"recovery_2026", "stagflation_2022"}


def _shown_ids() -> dict[str, set[str]]:
    daily = client.get("/api/daily").json()
    return {
        "回测": {r["decision_id"] for r in client.post("/api/backtest/run", json={}).json()["rebalance_log"]},
        "日更": {h["decision_id"] for h in daily["history"]} | {daily["latest_decision_id"]},
        "周报": {client.get("/api/weekly-report").json()["decision_id"]},
        "驾驶舱": {client.get("/api/cockpit").json()["decision_id"]},
        "账本": {e["decision_id"] for e in client.get("/api/outcomes?backfill=true").json()["entries"]},
    }


def test_every_displayed_decision_id_can_be_opened():
    for page, ids in _shown_ids().items():
        assert ids, page
        for decision_id in ids:
            response = client.get(f"/api/decisions/{decision_id}")
            assert response.status_code == 200, f"{page} 展示的 {decision_id} 打不开"
            assert response.json()["decision_id"] == decision_id


def test_replay_reproduces_the_original_record():
    original = run_decision("stagflation_2022", "2022-10-14", AllocationConfig())
    replayed = replay(original.decision_id, SCENARIOS)
    volatile = {"created_at", "engine_runtime_ms"}
    assert replayed is not None
    assert replayed.model_dump(exclude=volatile) == original.model_dump(exclude=volatile)


@pytest.mark.parametrize("decision_id", [
    "dec_20260709_recovery_2026_d4e4fe000000",  # 配置摘要不是默认配置
    "dec_20260709_recovery_2026_000000e9e97d",  # 数据指纹对不上
    "dec_20260709_unknown_d4e4fee9e97d",        # 情景不存在
    "dec_20260230_backtest_d4e4fee9e97d",       # 日期不存在
    "dec_20200601_backtest_d4e4fee9e97d",       # 历史不足
    "dec_20990101_backtest_d4e4fee9e97d",       # 数据之后
])
def test_replay_never_answers_for_an_id_it_cannot_prove(decision_id):
    assert replay(decision_id, SCENARIOS) is None
    assert client.get(f"/api/decisions/{decision_id}").status_code == 404


def test_custom_config_ids_cannot_impersonate_the_default_decision(record):
    custom = run_decision("recovery_2026", "2026-07-09", AllocationConfig(target_vol=0.07))
    prefix, default_digest = record.decision_id.rsplit("_", 1)
    assert custom.decision_id.startswith(prefix + "_")
    assert len(default_digest) == 12 and len(custom.decision_id.rsplit("_", 1)[1]) == 18


def test_same_id_with_different_inputs_is_refused(record, tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS", tmp_path)
    store.save(record)
    assert store.save(record).decision_id == record.decision_id, "同一决策重复保存仍返回原记录"
    changed = {"config": {**record.config, "target_vol": 0.07}}
    with pytest.raises(store.DecisionIdCollision):
        store.save(record.model_copy(update=changed))
    assert store.get(record.decision_id).config == record.config, "原记录不受影响"


def test_content_hash_covers_one_dataset_and_ignores_the_future(rewrite_demo_data):
    asof, ids = "2025-06-30", ("px:27_assets", "macro:PMI_CN", "macro:CPI_CN",
                               "fundamental:CSI300_EP", "yield:CGB10Y")

    def hashes() -> dict[str, str]:
        return {i: load_slice(asof).input_meta(i)["content_hash"] for i in ids}

    def changed(before: dict) -> set[str]:
        return {i for i, h in hashes().items() if h != before[i]}

    before, fingerprint = hashes(), load_slice(asof).fingerprint
    assert len(set(before.values())) == len(ids)

    def revise(column, rows, bump):
        def apply(df):
            df = df.copy()
            df.loc[rows(df), column] += bump
            return df
        return apply

    rewrite_demo_data("market_prices.csv", revise("gold", lambda d: d.index > asof, 1.0))
    rewrite_demo_data("macro.csv", revise("pmi_cn", lambda d: d["publish_date"] > asof, 1.0))
    rewrite_demo_data("erp_inputs.csv", revise("csi300_ep", lambda d: d.index > asof, 0.01))
    assert changed(before) == set(), "as-of 之后的数据不影响摘要"

    rewrite_demo_data("market_prices.csv", revise("gold", lambda d: d.index == d.index[50], 1.0))
    assert changed(before) == {"px:27_assets"}
    assert load_slice(asof).fingerprint == fingerprint, "整份指纹只看最新一行，历史修订靠内容摘要发现"
    rewrite_demo_data("macro.csv", revise("pmi_cn", lambda d: d.index == 3, 0.1))
    assert changed(before) == {"px:27_assets", "macro:PMI_CN"}
    rewrite_demo_data("erp_inputs.csv", revise("cgb10y_yield", lambda d: d.index == d.index[9], 0.001))
    assert changed(before) == {"px:27_assets", "macro:PMI_CN", "yield:CGB10Y"}


def test_cli_opens_a_simulated_decision_that_was_never_saved():
    decision_id = client.get("/api/daily").json()["history"][3]["decision_id"]
    assert store.get(decision_id) is None
    result = CliRunner().invoke(cli_app, ["trace", decision_id])
    assert result.exit_code == 0, result.output
    assert decision_id in result.output


def test_report_and_cli_print_the_content_hash_of_every_input(record):
    store.save(record)
    report = client.get(f"/api/decisions/{record.decision_id}/report").text
    trace = CliRunner().invoke(cli_app, ["trace", record.decision_id]).output
    hashes = {i.content_hash for s in record.signals_by_id.values() for i in s.inputs}
    assert len(hashes) == 5
    for digest in hashes:
        assert digest in report and digest in trace
