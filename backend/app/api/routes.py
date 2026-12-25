"""API 层：前端所有页面消费同一套决策结果。"""

from __future__ import annotations

import json
import logging
import re
from bisect import bisect_right
from collections.abc import Callable
from contextlib import contextmanager, nullcontext
from datetime import date
from functools import lru_cache
from pathlib import Path

import pandas as pd
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, PrivateAttr, field_validator, model_validator

from ..domain import universe
from ..domain.backtest import run_backtest
from ..domain.daily import run_daily
from ..domain.market_data import _prices, load_slice, trading_dates
from ..domain.pipeline import config_digest, decision_id_for, run_decision_cached
from ..domain.spread_desk import desk_report
from ..domain.versioning import result_cache_key
from ..schemas.config import AllocationConfig
from ..schemas.decision import DecisionRecord
from ..services import outcomes, replay, store
from ..services.bundle import to_bundle
from ..services.report import write_decision_report
from ..services.weekly import build_weekly
from . import guard

router = APIRouter(prefix="/api")

ROOT = Path(__file__).resolve().parents[3]
DEMO = ROOT / "data" / "demo"
LEGACY = DEMO / "legacy"
EVENT_WINDOW_DAYS = 14
BACKTEST_COST = {"weekly": 10, "monthly": 3, "quarterly": 1}  # 占几个计算名额：大致按要跑多少期


@lru_cache(maxsize=1)
def _scenarios() -> dict:
    return json.loads((DEMO / "scenarios.json").read_text(encoding="utf-8"))


def _scenario(scenario_id: str) -> dict:
    for s in _scenarios()["scenarios"]:
        if s["id"] == scenario_id:
            return s
    raise HTTPException(404, f"未知情景: {scenario_id}")


def _legacy(name: str) -> dict:
    path = LEGACY / f"{name}.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


class BacktestRequest(BaseModel):
    """不认识的字段照旧忽略，但在响应的 ignored_fields 里列出来。

    写错名字的参数原先悄悄不生效，看结果还以为已经按新参数算了。
    """
    config: AllocationConfig | None = None
    _ignored: list[str] = PrivateAttr(default_factory=list)

    @model_validator(mode="wrap")
    @classmethod
    def _note_unknown_fields(cls, data, handler):
        request = handler(data)
        if isinstance(data, dict):
            config = data.get("config")
            unknown = [k for k in data if k not in cls.model_fields]
            if isinstance(config, dict):
                unknown += [f"config.{k}" for k in config if k not in AllocationConfig.model_fields]
            request._ignored = [guard.printable(name)[:60] for name in unknown[:20]]
        return request

    def answer(self, payload: dict) -> dict:
        return {**payload, "ignored_fields": self._ignored} if self._ignored else payload


class RunRequest(BacktestRequest):
    scenario_id: str = Field(default="recovery_2026", max_length=64)
    asof: str | None = None

    @field_validator("asof")
    @classmethod
    def _calendar_date(cls, value: str | None) -> str | None:
        """只收 YYYY-MM-DD：“now”“20260709”或带时区的写法会被解析成意料之外的时点。"""
        if not value:
            return None  # 留空沿用情景自己的 as-of
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError("as-of 必须是 YYYY-MM-DD")
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError as exc:
            raise ValueError("as-of 不是有效日历日期") from exc


def _events(asof: str) -> list[dict]:
    """演示日历里 as-of 起两周内的事件。

    日历只有 2026 年 7 月的一周；历史情景显示它，等于把几年后的日程当成当天的。
    """
    start = date.fromisoformat(asof)
    events = [{**e, "days_to": (date.fromisoformat(e["date"]) - start).days}
              for e in _legacy("risk_officer_report").get("events", [])]
    return [e for e in events if 0 <= e["days_to"] <= EVENT_WINDOW_DAYS]


def _record(decision_id: str, request: Request) -> DecisionRecord:
    @contextmanager
    def admit():
        """没落库的要重算一期：编号可以离线推出来，不限量就能靠翻编号占满算力。"""
        with guard.charged(request, guard.replay_gate), store.REPLAYS.turn():
            yield

    try:
        record = replay.load(decision_id, {s["id"] for s in _scenarios()["scenarios"]}, admit)
    except (OSError, ValueError) as exc:
        raise HTTPException(500, "决策记录文件损坏，无法解析") from exc
    if record is None:
        raise HTTPException(404, "决策记录不存在：编号有误，或自定义参数的旧结果已被清理")
    return record


def _persist(write: Callable, *args):
    """落库、记账这类写盘步骤：磁盘满或只读时只记日志，算出来的结果照常返回。"""
    try:
        return write(*args)
    except OSError as exc:
        logging.getLogger(__name__).warning("%s 写不进磁盘：%s", write.__name__, exc)
        return None


def _default_decision(scenario: dict) -> DecisionRecord:
    """情景按默认参数的决策。已落库的以落库那份为准：各页看到的耗时和创建时间才一致。"""
    record = run_decision_cached(scenario["id"], scenario["asof"], AllocationConfig())
    return _persist(store.save, record) or record


@router.api_route("/health", methods=["GET", "HEAD"])
async def health() -> dict:
    """async：不占线程池，别的请求都在排队算数时，健康检查照样答得上来。"""
    return {"status": "ok", "mode": "demo"}


@router.get("/meta")
def meta() -> dict:
    uni = universe.load_universe()
    return {
        "universe": uni,
        "scenarios": _scenarios(),
        "methods": [
            {"id": "risk_parity", "name": "Risk Parity", "layer": "strategic", "color": "#16806b"},
            {"id": "tsmom", "name": "Time Series Momentum", "layer": "tactical", "color": "#247da8"},
            {"id": "clock", "name": "Merrill Lynch Investment Clock", "layer": "tactical", "color": "#9f6500"},
            {"id": "erp", "name": "Equity Risk Premium", "layer": "tactical", "color": "#aa4168"},
            {"id": "black_litterman", "name": "Black-Litterman Model", "layer": "integration", "color": "#59666f"},
        ],
        "data_span": {"start": trading_dates()[0].date().isoformat(),
                      "end": trading_dates()[-1].date().isoformat()},
    }


@router.get("/config/defaults")
def config_defaults() -> dict:
    quiz = _legacy("personality_quiz")
    # 性格类型可以放宽默认的单一资产上限，但最多到 35%
    types = [{**t, "single_asset_cap": min(t["single_asset_cap"], 0.35)} for t in quiz.get("all_types", [])]
    return {
        "config": AllocationConfig().model_dump(),
        "personality": {**quiz, "all_types": types},
        "note": "投资性格问卷只透明映射到风险参数与约束，不改变方法话语权",
    }


@router.post("/decisions/run")
def run(req: RunRequest, request: Request) -> dict:
    scenario = _scenario(req.scenario_id)
    config = req.config or AllocationConfig()
    asof = req.asof or scenario["asof"]
    if pd.Timestamp(asof) > trading_dates()[-1]:
        raise HTTPException(400, "as-of 超出数据范围")
    slice_ = load_slice(asof)  # 太早的日期算不了，不占计算名额
    record = replay.current(decision_id_for(slice_, req.scenario_id, config))
    if record is None or record.config != config.model_dump():
        with guard.charged(request, guard.compute_gate):
            record = run_decision_cached(req.scenario_id, asof, config)
        # 不可变记录已存在时，以落库版本为准；避免 schema 演进后
        # 同一 decision_id 的 POST 新内存结果与随后 GET 旧记录不一致。
        record = _persist(store.save, record) or record
    _persist(outcomes.store_pending, record)
    _persist(outcomes.resolve_pending)
    return req.answer(to_bundle(record))


@router.get("/decisions")
def decisions() -> list[dict]:
    return store.list_index()


@router.get("/decisions/{decision_id}")
def decision(decision_id: str, request: Request) -> dict:
    return to_bundle(_record(decision_id, request))


@router.get("/decisions/{decision_id}/record")
def decision_record(decision_id: str, request: Request) -> dict:
    return json.loads(_record(decision_id, request).model_dump_json())


@router.get("/decisions/{decision_id}/report")
def decision_report(decision_id: str, request: Request) -> Response:
    return Response(
        content=write_decision_report(_record(decision_id, request)),
        media_type="text/markdown",
    )


@router.get("/overview")
def overview(scenario_id: str = "recovery_2026") -> dict:
    scenario = _scenario(scenario_id)
    config = AllocationConfig()
    record = run_decision_cached(scenario_id, scenario["asof"], config)
    record = _persist(store.save, record) or record
    bundle = to_bundle(record)
    daily = run_daily(scenario["asof"], config)
    return {
        "scenario": scenario,
        "decision_id": record.decision_id,
        "asof": record.asof,
        "class_weights": record.class_weights,
        "bucket_weights": record.bucket_weights,
        "prior_bucket_weights": bundle["prior"]["bucket_weights"],
        "conclusion": record.conclusion,
        "checks": record.checks,
        "guardrail_actions": bundle["guardrail_actions"],
        "risk": {
            "portfolio_vol": record.checks.get("portfolio_vol"),
            "target_vol": config.target_vol,
            "vol_budget_use": round(record.checks.get("portfolio_vol", 0) / config.target_vol, 3),
        },
        "rebalance": {
            "last": daily["last_rebalance"],
            "rebalanced_today": daily["rebalanced_today"],
            "max_drift": daily["max_drift"],
            "no_trade_band": daily["no_trade_band"],
        },
        "engine_runtime_ms": record.engine_runtime_ms,
        "views_count": len(record.bl_inputs["views"]),
        "history_count": store.count(),
    }


@router.get("/cockpit")
def cockpit(scenario_id: str = "recovery_2026") -> dict:
    scenario = _scenario(scenario_id)
    config = AllocationConfig()
    asof = pd.Timestamp(scenario["asof"])
    record = run_decision_cached(scenario_id, scenario["asof"], config)
    slice_ = load_slice(scenario["asof"])
    prices = _prices()
    window = prices.loc[:asof]

    snapshot = []
    uni = universe.load_universe()
    for a in uni["assets"]:
        aid = a["id"]
        s = window[aid]
        # 年内涨跌以上年末收盘为基数；数据里没有上年时退回首个可见收盘
        previous_year = s[s.index.year < asof.year]
        ytd_base = float(previous_year.iloc[-1] if len(previous_year) else s.iloc[0])
        snapshot.append({
            "id": aid, "name": a["name"], "short_name": a["short_name"],
            "bucket": a["bucket"], "px": round(float(s.iloc[-1]), 2),
            "chg_1w": round(float(s.iloc[-1] / s.iloc[-6] - 1), 4) if len(s) > 6 else None,
            "ytd": round(float(s.iloc[-1]) / ytd_base - 1, 4),
            "vol_3m": round(float((s.pct_change().iloc[-63:]).std() * (252 ** 0.5)), 4),
        })

    bt = run_backtest(config)
    daily = run_daily(scenario["asof"], config)
    # 历史情景只展示到自己的 as-of：净值和当前回撤都不能带出之后的走势
    seen = bisect_right(bt["dates"], scenario["asof"])
    shown = slice(max(seen - 252, 0), seen)
    dd_now = bt["drawdown"][seen - 1] if seen else 0.0

    return {
        "scenario": scenario,
        "asof": scenario["asof"],
        "decision_id": record.decision_id,
        "market_snapshot": snapshot,
        "nav": {"dates": bt["dates"][shown],
                "committee": bt["nav"]["committee"][shown],
                "bm_6040": bt["nav"]["bm_6040"][shown]},
        "current_drawdown": dd_now,
        "risk_budget_use": round(record.checks.get("portfolio_vol", 0) / config.target_vol, 3),
        "portfolio_vol": record.checks.get("portfolio_vol"),
        "target_vol": config.target_vol,
        "drift": {"max_drift": daily["max_drift"], "band": daily["no_trade_band"],
                  "history": daily["history"][-30:]},
        "data_freshness": {
            "prices_asof": slice_.prices.index[-1].date().isoformat(),
            "macro_latest_publish": slice_.macro["publish_date"].max().date().isoformat()
            if len(slice_.macro) else None,
            "macro_staleness_days": record.checks.get("macro_staleness_days"),
        },
        "engine_runtime_ms": record.engine_runtime_ms,
        "closure": {
            "weights": record.checks["weight_sum_assets"],
            "attribution": record.checks["attribution_closure"],
        },
        "events": _events(scenario["asof"]),
        "events_note": "演示日历来自旧版静态页；引擎用的 PMI 和 CPI 按次月 10 日公布计",
        "system_health": {"engine": "ok", "store": "ok",
                          "decisions_stored": store.count()},
    }


@router.post("/backtest/run")
def backtest(req: BacktestRequest, request: Request) -> dict:
    config = req.config or AllocationConfig()
    done = store.read_json(result_cache_key("backtest", config.fingerprint_payload())) is not None
    with nullcontext() if done else guard.charged(  # 早就算好的不占名额
            request, guard.compute_gate, BACKTEST_COST[config.rebalance]):
        result = run_backtest(config)
    if config != AllocationConfig():
        _persist(replay.remember_config, config, config_digest(config))
    return req.answer(result)


@router.get("/daily")
def daily(scenario_id: str = "recovery_2026") -> dict:
    scenario = _scenario(scenario_id)
    return run_daily(scenario["asof"], AllocationConfig())


@router.get("/weekly-report")
def weekly(scenario_id: str = "recovery_2026") -> dict:
    scenario = _scenario(scenario_id)
    return build_weekly(scenario_id, scenario["asof"], AllocationConfig())


@router.get("/spread-desk")
def spread(scenario_id: str = "recovery_2026") -> dict:
    scenario = _scenario(scenario_id)
    report = store.derived(result_cache_key("spread", {"asof": scenario["asof"]}),
                           lambda: desk_report(scenario["asof"]))
    config = AllocationConfig()
    record = run_decision_cached(scenario_id, scenario["asof"], config)
    report["core_guardrails"] = [a.model_dump() for a in record.guardrail_actions]
    report["core_class_weights"] = record.class_weights
    report["events"] = _events(scenario["asof"])
    report["legacy_note"] = "宏观事件日历来自旧版静态页；策略数字由当前引擎从价格面板现算"
    return report


@router.get("/outcomes")
def outcomes_view(scenario_id: str = "recovery_2026", backfill: bool = False) -> dict:
    """决策-结果闭环账本：默认配置逐期回测的命中率与 α，只看到情景 as-of 为止。

    样本由回测固定，访客换着参数反复运行改变不了别人看到的命中率。
    backfill=true 时先用回测逐期决策回填全历史。
    """
    scenario = _scenario(scenario_id)
    if backfill:
        _persist(outcomes.backfill_from_backtest, AllocationConfig())
    _persist(outcomes.resolve_pending)
    return {"asof": scenario["asof"], "sample": "默认配置逐期回测",
            **outcomes.summarize(mode="backtest", asof=scenario["asof"])}


@router.get("/scenarios/compare")
def compare(base: str = "recovery_2026", other: str = "stagflation_2022") -> dict:
    config = AllocationConfig()
    res = {}
    for key, sid in [("base", base), ("other", other)]:
        sc = _scenario(sid)
        record = run_decision_cached(sid, sc["asof"], config)
        record = _persist(store.save, record) or record
        res[key] = to_bundle(record)
    diff = {b: round(res["base"]["bucket_weights"][b] - res["other"]["bucket_weights"][b], 6)
            for b in res["base"]["bucket_weights"]}
    return {**res, "bucket_diff": diff}
