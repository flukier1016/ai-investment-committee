"""按编号重放：没有落库的默认配置决策，也能原样算回来。

回测、日更、周报和驾驶舱展示的编号来自现算的决策，不会逐条落库；没有重放，
用户看得到编号却查不到记录，血缘链就断在这里。默认配置的决策由日期、情景和
数据唯一确定，所以能从编号还原；自定义配置的参数不在编号里，只能查落库记录。
"""

from __future__ import annotations

import re

from ..domain.market_data import DataError, load_slice, trading_dates
from ..domain.pipeline import decision_id_for, run_decision_cached
from ..schemas.config import AllocationConfig
from ..schemas.decision import DecisionRecord

REPLAYABLE_ID = re.compile(r"dec_(\d{4})(\d{2})(\d{2})_([a-z0-9_]+)_[0-9a-f]{12}")
SIMULATION_MODES = {"backtest": "backtest", "daily": "daily"}


def replay(decision_id: str, scenario_ids: set[str]) -> DecisionRecord | None:
    """编号对不上当前数据和默认配置时返回 None；先核对编号，再跑完整决策。"""
    match = REPLAYABLE_ID.fullmatch(decision_id)
    if match is None or match[4] not in scenario_ids | set(SIMULATION_MODES):
        return None
    asof, scenario_id, config = "-".join(match.groups()[:3]), match[4], AllocationConfig()
    try:
        slice_ = load_slice(asof)
    except (DataError, ValueError):  # 日期不存在，或早于可用历史
        return None
    if slice_.asof > trading_dates()[-1] \
            or decision_id_for(slice_, scenario_id, config) != decision_id:
        return None
    return run_decision_cached(scenario_id, asof, config,
                               mode=SIMULATION_MODES.get(scenario_id, "demo"))
