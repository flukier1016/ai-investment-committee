"""可追溯：页面上出现的每个决策编号都能打开，并且能回到输入数据和参数。"""

import json
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from app.cli import app as cli_app
from app.domain import universe
from app.domain.market_data import load_slice
from app.domain.pipeline import decision_id_for, run_decision
from app.domain.versioning import ENGINE_VERSION
from app.main import app
from app.schemas.config import AllocationConfig
from app.services import outcomes, store
from app.services.replay import current, load, replay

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


def test_custom_backtest_decisions_can_be_opened_with_their_own_parameters(tmp_path, monkeypatch):
    """自定义回测列出的编号原先一个都打不开：编号里只有参数摘要，参数本身没有留下。"""
    monkeypatch.setattr(store, "RUNS", tmp_path)
    config = {"rebalance": "quarterly", "target_vol": 0.07}
    log = client.post("/api/backtest/run", json={"config": config}).json()["rebalance_log"]
    for row in (log[0], log[-1]):
        opened = client.get(f"/api/decisions/{row['decision_id']}/record").json()
        assert opened["decision_id"] == row["decision_id"] and opened["mode"] == "backtest"
        assert opened["config"] == AllocationConfig(**config).model_dump()
    for kept in tmp_path.glob("config_*.json"):
        kept.unlink()
    gone = client.get(f"/api/decisions/{log[0]['decision_id']}")
    assert gone.status_code == 404 and "已被清理" in gone.json()["detail"]


@pytest.mark.parametrize("decision_id", [
    "dec_20260709_recovery_2026_d4e4fe000000",  # 配置摘要不是默认配置
    "dec_20260709_recovery_2026_d4e4fe000000000000",  # 自定义参数没有留下
    "dec_20260709_recovery_2026_000000e9e97d",  # 数据指纹对不上
    "dec_20260709_unknown_d4e4fee9e97d",        # 情景不存在
    "dec_20260230_backtest_d4e4fee9e97d",       # 日期不存在
    "dec_20200601_backtest_d4e4fee9e97d",       # 历史不足
    "dec_20990101_backtest_d4e4fee9e97d",       # 数据之后
])
def test_replay_never_answers_for_an_id_it_cannot_prove(decision_id):
    assert replay(decision_id, SCENARIOS) is None
    assert client.get(f"/api/decisions/{decision_id}").status_code == 404


def test_a_date_after_the_last_price_has_no_decision():
    """指纹只看已有数据，未来日期也能拼出一个对得上的编号，但不能答出一份“未来的决策”。"""
    future = decision_id_for(load_slice("2099-01-01"), "backtest", AllocationConfig())
    assert replay(future, SCENARIOS) is None


@pytest.mark.parametrize("config", [AllocationConfig(), AllocationConfig(target_vol=0.07)], ids=["default", "custom"])
def test_opening_a_record_from_an_older_engine_shows_todays_result(config, tmp_path, monkeypatch):
    """只改了引擎、数据没变：照记录自己的参数重算，不拿旧口径的权重当成现在的。"""
    monkeypatch.setattr(store, "RUNS", tmp_path)
    current = run_decision("recovery_2026", "2026-07-09", config)
    store.save(current.model_copy(update={"engine_version": "v0", "target_weights": {"cash": 1.0}}))
    opened = load(current.decision_id, SCENARIOS)
    assert opened.engine_version == ENGINE_VERSION and opened.config == current.config
    assert opened.target_weights == current.target_weights


def test_an_old_record_whose_parameters_no_longer_solve_still_opens(record, tmp_path, monkeypatch):
    """五只债券各限 4%，凑不出 25% 的底仓：重算不了就照旧展示留下的那份，不报错。"""
    monkeypatch.setattr(store, "RUNS", tmp_path)
    config = AllocationConfig(single_asset_cap=0.04, bond_floor=0.25)
    old = record.model_copy(update={
        "decision_id": decision_id_for(load_slice(record.asof), record.scenario_id, config),
        "config": config.model_dump(), "engine_version": "v0"})
    store.save(old)
    assert load(old.decision_id, SCENARIOS) == old


def test_custom_config_ids_cannot_impersonate_the_default_decision(record):
    custom = run_decision("recovery_2026", "2026-07-09", AllocationConfig(target_vol=0.07))
    prefix, default_digest = record.decision_id.rsplit("_", 1)
    assert custom.decision_id.startswith(prefix + "_")
    assert len(default_digest) == 12 and len(custom.decision_id.rsplit("_", 1)[1]) == 18


def test_same_id_with_different_inputs_is_refused(record, tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS", tmp_path)
    store.save(record)
    assert store.save(record).decision_id == record.decision_id, "同一决策重复保存仍返回原记录"
    for changed in ({"config": {**record.config, "target_vol": 0.07}},
                    {"input_fingerprint": "0" * 64}, {"scenario_id": "stagflation_2022"},
                    {"asof": "2026-07-08T09:30:00+08:00"}):
        with pytest.raises(store.DecisionIdCollision):
            store.save(record.model_copy(update=changed))
    assert store.get(record.decision_id) == record, "原记录不受影响"


def test_revised_history_replaces_the_stored_result(tmp_path, monkeypatch, rewrite_demo_data):
    """编号只含最新一行的指纹：历史价格被修订后编号不变，返回的必须是新数据算出的结果。"""
    monkeypatch.setattr(store, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(outcomes, "OUTCOMES_PATH", tmp_path / "runs" / "outcomes.json")
    request = {"scenario_id": "stagflation_2022"}
    before = client.post("/api/decisions/run", json=request).json()

    def revise(frame):
        frame = frame.copy()
        frame.loc["2021-11-01":"2022-09-30", "gold"] *= 1.05
        return frame

    rewrite_demo_data("market_prices.csv", revise)
    opened = client.get(f"/api/decisions/{before['decision_id']}").json()
    after = client.post("/api/decisions/run", json=request).json()
    assert opened["target_weights"] == after["target_weights"], "先打开链接也不能看到旧数字"
    fresh = run_decision("stagflation_2022", "2022-10-14", AllocationConfig())
    assert after["decision_id"] == before["decision_id"]
    assert after["target_weights"] == fresh.target_weights != before["target_weights"]
    assert client.get(f"/api/decisions/{fresh.decision_id}").json()["target_weights"] == fresh.target_weights
    # 旧记录留档而不是抹掉；同一依据再跑一次不再产生新的留档
    kept = [json.loads(p.read_text(encoding="utf-8")) for p in (tmp_path / "runs").glob("superseded_*")]
    assert [k["target_weights"] for k in kept] == [before["target_weights"]]
    client.post("/api/decisions/run", json=request)
    assert len(list((tmp_path / "runs").glob("superseded_*"))) == 1
    entries = outcomes._load()["entries"]
    assert entries[fresh.decision_id]["target_weights"] == fresh.target_weights


def test_engine_upgrade_replaces_records_and_ledger_entries(record_stagflation, tmp_path, monkeypatch):
    """引擎口径升级后，同一编号不能继续返回旧口径的权重，账本也不能混着两种口径。"""
    monkeypatch.setattr(store, "RUNS", tmp_path)
    monkeypatch.setattr(outcomes, "OUTCOMES_PATH", tmp_path / "outcomes.json")
    old = record_stagflation.model_copy(update={
        "engine_version": "v0", "target_weights": {"cash": 1.0}})
    # 更早的记录没有 engine_version 字段，同样算旧口径
    oldest = json.loads(old.model_dump_json())
    del oldest["engine_version"]
    (tmp_path / f"{old.decision_id}.json").write_text(json.dumps(oldest), encoding="utf-8")
    outcomes.store_pending(old)
    assert outcomes.resolve_pending() == 1

    assert store.save(record_stagflation).target_weights == record_stagflation.target_weights
    assert store.get(old.decision_id).engine_version == ENGINE_VERSION
    outcomes.store_pending(record_stagflation)
    entry = outcomes._load()["entries"][old.decision_id]
    assert entry["status"] == "pending" and entry["target_weights"] == record_stagflation.target_weights
    assert outcomes.resolve_pending() == 1
    outcomes.store_pending(record_stagflation)
    assert outcomes._load()["entries"][old.decision_id]["status"] == "resolved", "同一依据不重算"


def test_every_page_shows_the_stored_record(record, tmp_path, monkeypatch):
    """各页和溯源读同一份落库记录：不能一页是落库的，另一页是刚算的。"""
    monkeypatch.setattr(store, "RUNS", tmp_path)
    store.save(record.model_copy(update={"engine_runtime_ms": 12345.0}))
    pages = [client.get(path).json() for path in
             ("/api/overview", "/api/cockpit", f"/api/decisions/{record.decision_id}")]
    pages += [client.get("/api/scenarios/compare").json()["base"], client.post("/api/decisions/run", json={}).json()]
    assert [page["engine_runtime_ms"] for page in pages] == [12345.0] * 5
    assert [row["engine_version"] for row in client.get("/api/decisions").json()
            if row["decision_id"] == record.decision_id] == [ENGINE_VERSION]


def test_moving_an_asset_to_another_bucket_outdates_stored_records(record, tmp_path, monkeypatch):
    """资产改了归类，权重就不是原来那份了；编号和价格都没变，靠价格面板的内容摘要发现。"""
    monkeypatch.setattr(store, "RUNS", tmp_path)
    store.save(record)
    assert current(record.decision_id) == record
    moved = deepcopy(universe.load_universe())
    next(a for a in moved["assets"] if a["id"] == "aaa_cp_3y")["bucket"] = "foreign_bond"
    monkeypatch.setattr(universe, "load_universe", lambda: moved)
    assert current(record.decision_id) is None


def test_a_record_made_while_an_input_was_missing_is_redone_when_it_arrives(tmp_path, monkeypatch, rewrite_demo_data):
    """ERP 的历史当时没到齐、后来补上：最后一行没变，编号就不变，缺一路信号的旧结果不能一直用下去。"""
    monkeypatch.setattr(store, "RUNS", tmp_path / "runs")
    whole = {}

    def cut(frame):
        whole["erp"] = frame
        return frame.iloc[-30:]

    rewrite_demo_data("erp_inputs.csv", cut)
    before = client.post("/api/decisions/run", json={}).json()
    assert [d["input"] for d in before["degraded_inputs"]] == ["erp"]
    saved = store.get(before["decision_id"]).model_copy(update={"engine_runtime_ms": 12345.0})
    store.atomic_write(store._path(saved.decision_id), saved.model_dump_json())
    again = client.get(f"/api/decisions/{before['decision_id']}").json()
    assert again["engine_runtime_ms"] == 12345.0, "还缺着就仍是存下的那一份"
    rewrite_demo_data("erp_inputs.csv", lambda _: whole["erp"])
    opened = client.get(f"/api/decisions/{before['decision_id']}").json()
    after = client.post("/api/decisions/run", json={}).json()
    assert opened["degraded_inputs"] == after["degraded_inputs"] == []
    assert opened["target_weights"] == after["target_weights"] != before["target_weights"]


def test_superseded_records_are_bounded(record, tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNS", tmp_path)
    monkeypatch.setattr(store, "MAX_DERIVED", 3)
    for i in range(6):
        store.save(record.model_copy(update={"engine_version": f"v{i}"}))
    assert len(list(tmp_path.glob("superseded_*"))) == 3
    assert store.get(record.decision_id).engine_version == "v5"
    assert store.count() == len(store.list_index()) == 1, "留档不出现在索引里"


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
