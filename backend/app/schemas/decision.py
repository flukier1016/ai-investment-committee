"""决策链数据契约：TracedSignal / View / DecisionRecord / DecisionTraceBundle。

字段口径以《AI资产配置投委会_五方法三层_AgentSKILL_V3.md》第 3/5 节为准，
前端消费形状以《AI前端实现交接_三层溯源看板.md》第 6 节为准。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Literal

from pydantic import BaseModel, Field

Method = Literal["risk_parity", "tsmom", "clock", "erp"]
Layer = Literal["strategic", "tactical"]
ViewType = Literal["risk_budget", "direction", "regime", "percentile", "abstain"]


class DataInput(BaseModel):
    data_id: str
    source: str
    asof: str
    hash: str
    content_hash: str | None = Field(
        default=None, description="仅该数据集可见内容的摘要；旧记录没有")


class TracedSignal(BaseModel):
    """信号 + 血缘（谁 / 何时 / 基于什么 / 怎么算）。"""

    signal_id: str
    method: Method
    method_name: str
    layer: Layer
    view_type: ViewType
    asof: str
    values: dict[str, Any]
    strength: dict[str, float] = Field(
        default_factory=dict, description="观点倾斜占该方法倾斜上限的比例，0 到 1；先验没有")
    confidence: float = Field(description="0 到 1，映射成观点的 Ω；战略底仓是先验，固定为 1，不参与计算")
    horizon_days: int = 60
    rationale: str
    abstain: list[str] = Field(default_factory=list)
    agent_id: str
    agent_version: str
    code_version: str
    params: dict[str, Any] = Field(default_factory=dict)
    inputs: list[DataInput]
    derivation: str
    source_refs: list[str] = Field(default_factory=list)


class View(BaseModel):
    """Black-Litterman 观点行。Ω 由确定性代码从 confidence 映射，绝不由 LLM 生成。"""

    view_id: str
    label: str
    source_signal_ids: list[str]
    P: dict[str, float]
    P_derivation: str
    Q: float
    Q_derivation: str
    tilt: float | None = Field(default=None, description="信号倾斜（截断后），Q = P·π + tilt")
    tilt_raw: float | None = Field(default=None, description="截断前的信号倾斜")
    confidence: float
    confidence_derivation: str = ""
    view_variance: float
    Omega: float
    lam: float = Field(alias="lambda", description="采纳的观点推力 λ（在方向与上限之内联合求解）")
    lam_raw: float = Field(default=0.0, alias="lambda_raw",
                           description="He-Litterman 原始 λ（全部观点都不设限时的联合解）")
    derivation: str

    model_config = {"populate_by_name": True}


class GuardrailAction(BaseModel):
    rule: str
    label: str
    triggered: bool
    detail: str


class PriorBlock(BaseModel):
    w_strategic: dict[str, float]
    pi: dict[str, float] = Field(description="先验隐含的年化超额收益（相对现金）")
    delta: float
    tau: float


class DecisionRecord(BaseModel):
    """一次完整决策的不可变记录（落库对象）。"""

    decision_id: str
    asof: str = Field(description="数据日：用到的行情截至这一天各市场的收盘价，不带钟点")
    scenario_id: str
    mode: str = "demo"
    config: dict[str, Any]
    input_fingerprint: str
    input_signals: list[str]
    signals_by_id: dict[str, TracedSignal]
    prior: PriorBlock
    bl_inputs: dict[str, Any]  # {"asset_order": [...], "views": [View...]}
    posterior_ER: dict[str, float] = Field(description="桶级后验年化超额收益（相对现金）")
    target_weights: dict[str, float]  # 27 明细资产
    bucket_weights: dict[str, float]  # 7 桶
    bucket_stances: dict[str, str] = Field(
        default_factory=dict, description="目标权重相对 Risk Parity 先验的五档立场")
    class_weights: dict[str, float]  # 5 大类
    attribution: dict[str, dict[str, float]]  # bucket -> {prior, view_id..., guardrail?}
    guardrail_actions: list[GuardrailAction]
    conclusion: str
    checks: dict[str, Any]
    degraded_inputs: list[dict] = Field(default_factory=list,
                                        description="可选输入缺失导致的降级记录（信号弃权等）")
    engine_runtime_ms: float
    code_version: str
    engine_version: str = Field(default="", description="引擎数值口径版本；旧记录没有")
    created_at: str
    llm_traces: list[str] = Field(default_factory=list)
    approver: str = "pending"

    @property
    def basis(self) -> str:
        """结果的计算依据：引擎数值口径加每个输入数据集的内容摘要。

        编号里没有这两项。历史数据被修订或引擎改了算法，同一编号会算出另一份结果，
        新旧两份靠它区分。
        """
        contents = {i.data_id: i.content_hash for s in self.signals_by_id.values() for i in s.inputs}
        payload = json.dumps([self.engine_version, contents], sort_keys=True)
        return hashlib.sha256(payload.encode()).hexdigest()[:16]
