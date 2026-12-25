"""按编号取决策记录：落库的优先，没有就重放。

回测、日更、周报和驾驶舱展示的编号来自现算的决策，不会逐条落库；没有重放，
用户看得到编号却查不到记录，血缘链就断在这里。决策由日期、情景、参数和数据唯一
确定：日期和情景写在编号里，默认参数不用查，自定义回测的参数按编号里的摘要另存
一份，所以都能还原。编号对不上就如实说没有，不拿别的结果顶替。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext

from ..domain.guardrails import InfeasibleConstraintsError
from ..domain.market_data import DataError, load_slice, trading_dates
from ..domain.pipeline import decision_id_for, run_decision_cached
from ..domain.versioning import ENGINE_VERSION
from ..schemas.config import AllocationConfig
from ..schemas.decision import DecisionRecord
from . import store

# 末段 = 数据指纹前 6 位 + 参数摘要：默认参数 6 位，自定义参数 12 位（见 decision_id_for）
REPLAYABLE_ID = re.compile(r"dec_(\d{4})(\d{2})(\d{2})_([a-z0-9_]+)_[0-9a-f]{6}([0-9a-f]{6}(?:[0-9a-f]{6})?)")
SIMULATION_MODES = {"backtest": "backtest", "daily": "daily"}


Admit = Callable[[], AbstractContextManager]  # 要开算时进入：记名额、排队；默认直接放行


def load(decision_id: str, scenario_ids: set[str], admit: Admit = nullcontext) -> DecisionRecord | None:
    """按编号取记录；没有时返回 None，文件损坏又还原不了时抛出读取错误。

    落库之后历史数据被修订或引擎升级，别的页面显示的已经是新结果，这里也换成新的，
    不让同一个编号在两个页面上是两套数字。
    """
    stored, damaged = None, None
    try:
        stored = store.get(decision_id)
    except (OSError, ValueError) as exc:  # 校验错误和编码错误都是 ValueError
        damaged = exc
    if stored is not None and _is_current(stored):
        return stored
    fresh = replay(decision_id, scenario_ids, stored.config if stored is not None else None, admit)
    if fresh is None and damaged is not None:
        raise damaged
    if fresh is None or (stored is not None and stored.basis == fresh.basis):
        return stored
    return fresh


def current(decision_id: str) -> DecisionRecord | None:
    """已落库、读得出、依据也没过时的记录：不用再跑引擎。"""
    try:
        record = store.get(decision_id)
    except (OSError, ValueError):
        return None
    return record if record is not None and _is_current(record) else None


def _is_current(record: DecisionRecord) -> bool:
    """记录用的引擎口径和输入数据，是否就是现在的。

    当时缺过输入的一律重算：缺的那份后来可能补上了，而编号不一定会变。
    """
    if record.engine_version != ENGINE_VERSION or record.degraded_inputs:
        return False
    try:
        slice_ = load_slice(record.asof[:10])
        return all(slice_.content_hash(i.data_id) == i.content_hash
                   for s in record.signals_by_id.values() for i in s.inputs)
    except (DataError, KeyError, ValueError):
        return False


def remember_config(config: AllocationConfig, digest: str) -> None:
    """自定义回测的参数按摘要留一份，回测列出的每个编号才点得开。"""
    if store.read_json(f"config_{digest}") is None:
        store.write_json(f"config_{digest}", config.model_dump())


def replay(decision_id: str, scenario_ids: set[str], config_payload: dict | None = None,
           admit: Admit = nullcontext) -> DecisionRecord | None:
    """编号对不上当前数据和参数时返回 None；先核对编号，再跑完整决策。"""
    match = REPLAYABLE_ID.fullmatch(decision_id)
    if match is None or match[4] not in scenario_ids | set(SIMULATION_MODES):
        return None
    asof, scenario_id, digest = "-".join(match.groups()[:3]), match[4], match[5]
    if config_payload is None and len(digest) > 6:
        config_payload = store.read_json(f"config_{digest}")
        if config_payload is None:
            return None
    try:
        config = AllocationConfig.model_validate(config_payload or {})
        slice_ = load_slice(asof)
    except (DataError, ValueError):  # 参数已不合法、日期不存在，或早于可用历史
        return None
    if slice_.asof > trading_dates()[-1] \
            or decision_id_for(slice_, scenario_id, config) != decision_id:
        return None
    try:
        with admit():
            return run_decision_cached(scenario_id, asof, config,
                                       mode=SIMULATION_MODES.get(scenario_id, "demo"))
    except InfeasibleConstraintsError:  # 旧记录的参数在新口径下无解
        return None
