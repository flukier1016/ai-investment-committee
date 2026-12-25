"""接口输入校验：坏输入必须得到说明清楚的 4xx，绝不变成 500 或悄悄算出别的东西。"""

import json

import pytest
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app, raise_server_exceptions=False)
RUN, BACKTEST = "/api/decisions/run", "/api/backtest/run"


def _strict(response) -> dict:
    """响应体必须是标准 JSON：Python 默认会接受 NaN，浏览器的 JSON.parse 不会。"""
    def reject(token: str):
        raise AssertionError(f"响应含非标准 JSON 常量 {token}")
    return json.loads(response.text, parse_constant=reject)


def _raw(path: str, body: str):
    return client.post(path, content=body, headers={"content-type": "application/json"})


@pytest.mark.parametrize("asof", [
    "abc", "NaT", "now", "today", "1", "20260709", "2026/07/09", "July 9 2026", "2026-7-9",
    "2026-07-09T00:00:00Z", "2026-07-09T23:59", " 2026-07-09", "2026-02-30", "2026-13-01",
])
def test_only_calendar_dates_are_accepted_as_asof(asof):
    response = client.post(RUN, json={"asof": asof})
    assert response.status_code == 422
    assert "as-of" in _strict(response)["detail"][0]["msg"]


@pytest.mark.parametrize("asof", [None, ""])
def test_blank_asof_falls_back_to_the_scenario_date(asof):
    body = client.post(RUN, json={"scenario_id": "stagflation_2022", "asof": asof}).json()
    assert body["asof"].startswith("2022-10-14")


@pytest.mark.parametrize("asof,error_type", [
    ("2019-01-01", "NoDataError"), ("2020-06-01", "InsufficientHistoryError")])
def test_dates_without_enough_history_say_so(asof, error_type):
    response = client.post(RUN, json={"asof": asof})
    assert response.status_code == 400
    assert response.json()["detail"]["error_type"] == error_type


@pytest.mark.parametrize("path", [RUN, BACKTEST])
@pytest.mark.parametrize("config", [
    '{"principal":NaN}', '{"principal":Infinity}', '{"cost_bps_per_side":NaN}',
    '{"cost_bps_per_side":-Infinity}', '{"risk_caps_wan":{"gold":NaN}}',
    '{"risk_caps_wan":{"gold":1e999}}',
])
def test_non_finite_numbers_are_refused_with_valid_json(path, config):
    response = _raw(path, f'{{"config":{config}}}')
    assert response.status_code == 422
    assert _strict(response)["detail"][0]["type"] == "finite_number"


@pytest.mark.parametrize("config,field", [
    ({"principal": 1e14}, "principal"),
    ({"cost_bps_per_side": 501}, "cost_bps_per_side"),
    ({"risk_aversion": 101}, "risk_aversion"),
    ({"target_vol": 1e-160}, "target_vol"),
    ({"target_vol": 0.0004}, "target_vol"),
    ({"tau": 1e-16}, "tau"),
    ({"cov_window_days": 2521}, "cov_window_days"),
    ({"cov_window_days": 119}, "cov_window_days"),
    ({"risk_caps_wan": {"gold": -1}}, "risk_caps_wan"),
    ({"risk_caps_wan": {"not_an_asset": 100}}, "risk_caps_wan"),
    ({"risk_caps_wan": {f"x{i}": 1 for i in range(2000)}}, "risk_caps_wan"),
])
def test_out_of_range_parameters_name_the_offending_field(config, field):
    response = client.post(RUN, json={"config": config})
    assert response.status_code == 422
    detail = _strict(response)["detail"][0]
    assert field in detail["loc"] and len(response.content) < 1000, "不回显原始输入"


@pytest.mark.parametrize("path", [RUN, BACKTEST])
@pytest.mark.parametrize("config", [
    {"principal": True}, {"risk_caps_wan": {"gold": True}}, {"rebalance": False}])
def test_booleans_are_not_numbers(path, config):
    """true 原先被当成 1 收下：本金 1 元也能算出一份看似正常的结果。"""
    response = client.post(path, json={"config": config})
    assert response.status_code == 422
    assert "true/false" in response.json()["detail"][0]["msg"]


@pytest.mark.parametrize("path,body,ignored", [
    (RUN, {"scenario": "stagflation_2022", "config": {"target_volatility": 0.05}},
     ["scenario", "config.target_volatility"]),
    (BACKTEST, {"asof": "2022-10-14", "config": {"rebalance": "quarterly", "freq": "weekly"}},
     ["asof", "config.freq"]),
])
def test_unknown_fields_are_ignored_out_loud(path, body, ignored):
    assert client.post(path, json=body).json()["ignored_fields"] == ignored


@pytest.mark.parametrize("path", [RUN, BACKTEST])
def test_understood_requests_say_nothing_about_ignored_fields(path):
    assert "ignored_fields" not in client.post(path, json={"config": {}}).json()


@pytest.mark.parametrize("body,status", [
    ('{"config":{"risk_caps_wan":{"\\ud800":1}}}', 422),
    ('{"config":{"risk_caps_wan":{"\\ud800":"x"}}}', 422),
    ('{"scenario_id":"\\ud800"}', 422),
    ('{"\\ud800":1}', 200),
])
def test_broken_unicode_gets_a_readable_answer(body, status):
    """残缺的 Unicode 字符写不进响应 JSON，原先变成 500。"""
    response = _raw(RUN, body)
    assert response.status_code == status and _strict(response)


def test_a_body_full_of_mistakes_gets_a_short_answer():
    """上限内的请求体能写下几千处错误；逐条回复会比请求本身还大。"""
    caps = {f"x{i}": "?" for i in range(3000)}
    response = client.post(RUN, json={"config": {"risk_caps_wan": caps}})
    assert response.status_code == 422 and len(_strict(response)["detail"]) == 20


def test_zero_cap_removes_the_asset_and_the_review_still_works():
    body = client.post(RUN, json={"config": {"risk_caps_wan": {"gold": 0}}}).json()
    assert body["target_weights"].get("gold", 0.0) == 0.0
    assert sum(body["target_weights"].values()) == pytest.approx(1.0, abs=1e-9)
    assert body["committee_review"]["verdict"]["result"]


@pytest.mark.parametrize("path", [RUN, BACKTEST])
def test_contradictory_constraints_are_the_callers_problem(path):
    response = client.post(path, json={"config": {"bond_floor": 0.8, "single_asset_cap": 0.05}})
    assert response.status_code == 400
    assert response.json()["detail"]["error_type"] == "InfeasibleConstraints"


@pytest.mark.parametrize("decision_id", [
    "outcomes", "backtest_0123456789abcdef", "dec_", "dec_missing", "a" * 300, "dec_" + "a" * 250,
    "dec_%00", "..%2Foutcomes",
])
@pytest.mark.parametrize("view", ["", "/record", "/report"])
def test_ids_that_are_not_decisions_are_not_found(decision_id, view):
    assert client.get(f"/api/decisions/{decision_id}{view}").status_code == 404
