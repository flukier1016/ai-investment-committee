# 资产配置方法论优化方案 V5（实施规格）

> 状态：Delivery Candidate，尚未替代 V3 权威规格。
> 实施状态（2026-12-25 对照代码）：**尚未实施**。Bounded Risk Parity、四环境均衡、黄金
> 防御子袖、压力协方差、数据质量门禁、`fingerprint_v2`、统一 ConstraintSet、杠杆与信用复制
> 在代码里都没有；当前引擎仍是四大类风险预算 ERC + 桶内逆波动率，约束见 `domain/guardrails.py`。
> 正文描述的“当前实现”有三处已经变了：现金硬下限已加上；单资产 10% 上限把三只中国债券封顶在 30%，
> 去掉它中国债券是 49% 至 51%，全部债券约 60%；历史数据被修订已能识别（`DecisionRecord.basis`），编号仍不变。
> 文档方法版本：5.1.0。V4.2 的固收真实风险与约束释放框架继续有效。
> 目标读者：负责修改战略底仓、风控投影、配置契约和回测门禁的工程 Agent。
> 核心目标：解决低波动中国债券吸收过多资本、商品风险源过度合并、黄金被工业品信号稀释、权益资本权重长期过低，以及名义敞口与资金占用混为一谈的问题。

## 1. 先给结论

当前实现是“资产类别风险预算 ERC + 桶内逆波动率”，不是严格意义上的宏观环境平衡。低波动中国债券为了取得与股票相近的风险贡献，会自然获得很高的资本权重；当前约束又只有债券下限、没有债券上限和权益下限，因此该偏置可以一直放大。

本次优化分两阶段，但必须区分“治理止血”和“方法修复”：

1. **Phase A：Bounded Risk Parity**。保持现有 Risk Parity 和 Black-Litterman 主链，补齐治理约束、政策权重区间、黄金防御子袖、压力协方差和战术偏离上限。该阶段优先止血，但中国债券最终落在 30% 不能被表述为方法论成功；如果去掉 cap 又回到 60%，说明只是约束在替模型做决定。
2. **Phase B：Macro-Factor & Risk-Source Balance**。无杠杆账户按四环境等资本构造底仓；允许衍生品的账户才在名义敞口空间做四环境等风险。中国债券权重由环境预算、久期、曲线、信用和流动性共同生成；黄金、能源、工业金属、黑色周期和白银混合属性分开建模。该阶段通过 feature flag 并行回测，验证通过后才是 V5 的目标战略模型。

不应只修改 `RISK_BUDGETS`，也不应把“中国债券刚好等于 30%”当作验收目标。单纯提高权益风险预算仍可能得到很低的权益资本权重，也无法解决债券行情平滑、同类债券被误认成多个独立机会、期货权重语义和治理上限被问卷覆盖的问题。

## 2. 方法论目标与边界

### 2.1 目标

- 战略组合不依赖单一低波动资产或单一宏观环境。
- 资本权重满足投资授权；风险权重尽量平衡宏观环境。
- 战略 Beta 与战术 Alpha 分离，战术观点不能重写战略资产结构。
- 真实数据异常必须在进入协方差前显式失败或降级，不能静默制造低波动。
- 所有计算保持确定性、可回放、可归因、可闭合。

### 2.2 非目标

- 不复制或声称复现 Bridgewater 的非公开持仓和优化器。
- 不引入 LLM 直接生成权重、风险预算、协方差或约束参数。
- 不在本次改造中接入自动下单、融资或真实杠杆。
- 不以提高历史收益作为唯一验收条件。

### 2.3 公开方法依据

Bridgewater 对 All Weather 的公开描述是平衡四类经济意外，而不是简单让每个资产类别风险贡献相等：

- 增长高于预期；
- 增长低于预期；
- 通胀高于预期；
- 通胀低于预期。

公开资料同时强调战略 Beta 与战术 Alpha 分离、全球液体市场分散、通胀保护资产、压力环境检验，以及在允许时用衍生品和适度杠杆让低波动资产达到目标风险。参考：

- [Bridgewater: The All Weather Story](https://www.bridgewater.com/research-and-insights/the-all-weather-story)
- [Bridgewater: Investing in a New World](https://www.bridgewater.com/research-and-insights/investing-in-a-new-world-capturing-opportunity-and-weathering-uncertainty)
- [Bridgewater: A New Era of Higher Inflation Risks](https://www.bridgewater.com/research-and-insights/a-new-era-of-higher-inflation-risks)
- [World Gold Council: Gold as a strategic asset](https://www.gold.org/goldhub/research/relevance-of-gold-as-a-strategic-asset-2025)
- [NBER: The Golden Dilemma](https://www.nber.org/papers/w18706)
- [Roncalli & Weisang: Risk Parity Portfolios with Risk Factors](https://www.thierry-roncalli.com/download/risk-factor-parity.pdf)
- [Getmansky, Lo & Makarov: Serial Correlation and Illiquidity](https://www.nber.org/papers/w9571)
- [BIS: Interest-rate risk, duration and PV01](https://www.bis.org/basel_framework/chapter/SRP/98.htm)
- [López de Prado: Hierarchical Risk Parity](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2708678)
- [Meucci, Santangelo & Deguest: Effective Number of Bets](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2276632)

黄金行业研究强调其流动性和分散作用，但 NBER 的长期研究也提醒：黄金在实用投资期限内并不是稳定、机械的通胀对冲。因此本方案只把黄金定义为**有上限的防御分散器**，不把它写成必然上涨的通胀资产，也不根据单个年份的事后收益反推长期权重。

本方案只能称为 **All Weather-inspired macro balance**。

### 2.4 核心方法选择

V5 的目标方法不是“给资产桶做更多硬约束”，而是以下四层：

```text
真实风险层      债券 DV01/关键期限/信用/流动性 + 商品各来源独立情景 + 去平滑收益
来源结构层      B 多重暴露 + G 主风险源 + H 风险家族；黄金与工业商品完全分离
结构配置层      无杠杆四环境等资本；杠杆模式四环境等风险；重复风险源只计一次
资本/执行层     信用只作因子复制/战术覆盖；名义敞口、保证金和资金占用分账
```

硬约束继续存在，但只承担投资授权、极端输入和求解错误的最后防线。正常月份中 `cn_bond_cap`、总债券上限和单资产上限应保持明显松弛；若长期贴边，模型不得继续标记为“方法已修复”。

## 3. 当前问题的确定性定位

### 3.1 Risk Parity 平衡的是风险，不是资本

当前桶间优化：

```text
min 0.5 × y'Σy - Σ bᵢ ln(yᵢ)
```

中国债券波动越低，为取得给定风险预算 `bᵢ` 所需的资金权重越高。这是算法属性，不是求解器故障。

### 3.2 约束方向不对称

当前约束包含：

- long-only；
- 单资产上限；
- 中国股票上限；
- 权益大类上限；
- 债券大类下限；
- 组合波动率上限。

缺少：

- 中国债券桶上限；
- 债券大类上限；
- 权益大类下限；
- 现金硬下限；
- 战术层相对战略底仓的累计偏离上限。

因此系统限制“股票不能太多、债券不能太少”，却不限制“债券不能太多”。

### 3.3 性格问卷混淆风险偏好与治理权限

问卷目前可以把默认 10% 的单资产上限提高到 25%—35%。风险偏好可以改变目标波动率和战略风险预算，但不应放宽机构级集中度红线。

必须拆分：

```text
effective_cap = min(governance_cap, profile_cap, asset_specific_cap)
```

任何用户画像只能收紧、不能放宽 `governance_cap`。

后端下发性格类型时（`routes.py` 的 `config_defaults()`，现在取 `min(类型的上限, 0.35)`）至少改为：

```python
"single_asset_cap": min(AllocationConfig().single_asset_cap, t["single_asset_cap"])
```

前端 `applyType()` 不再直接写入更大的 `single_asset_cap`；可以展示画像建议值，但保存配置时必须保留当前更严格值。启用 V5 后还要再与 `governance_single_asset_cap` 取最小值。

### 3.4 真实债券数据可能产生“假低波动”

以下情况会系统性抬高中国债券权重：

- 估值型债券指数连续零收益或价格平滑；
- 缺失数据被上游前值填充；
- 中外交易日不一致后直接拼接；
- 期货连续合约换月跳点未处理；
- 国债期货价格风险被错误解释为资金占比；
- 信用债指数没有流动性和信用压力期；
- 仅使用近期样本协方差，没有长期或压力状态。

数据质量门禁必须先于任何优化器调整。

### 3.5 黄金被普通商品桶稀释

当前商品桶包含螺纹钢、铜、原油、黄金和白银等不同经济暴露。若商品政策中枢为 10% 并在六项资产内等权展开，黄金的战略中枢只有约 1.67%；TSMOM 又先把资产分数平均成商品桶方向，强黄金信号可能被弱原油或黑色商品稀释。

对提供的 v3 历史数据做严格 point-in-time 检查，截点为 2023-12-29：

- 黄金 12-1 动量约 `+12.36%`；
- 60 日年化波动约 `14.00%`；
- 标准化动量分数约 `+0.88`，在六项商品中最高；
- 近 504 个观测中，黄金与沪深 300、标普 500 的相关系数约为 `0.11`、`0.08`，与三项中国债券约为 `-0.10` 至 `-0.06`。

这些都是 2024-01-01 当时可见的信息，足以支持“黄金具有不同于工业品和能源的组合角色”。黄金在 2024 年随后上涨约 27.5% 只能作为事后验证，禁止进入政策中枢、阈值或回测筛选条件，也不能证明 3% 是普适最优权重。

### 3.6 三只中国债券不是三个独立风险来源

`cgb10y_fut`、`cgb_1_3`、`aaa_cp_3y` 虽是三个资产 ID，但主要共同暴露于中国利率曲线；信用债只是在共同久期之外增加信用利差与流动性暴露。按资产数或桶内逆波动率分配，会把“多了两个载体”误判成“多了两个独立风险机会”。

V5 必须同时维护：

- 多重因子暴露矩阵 `B`：资产可以同时加载中国曲线 level/slope、信用利差、权益增长、工业通胀、黄金货币属性和外汇因子；
- 唯一主风险源映射 `G`：每项资产只归属一个用于资本分散统计的 `primary_risk_source`，避免一个资产重复增加资本有效赌注数。
- 风险家族映射 `H`：每个主风险源只归属一个更高层 `risk_family`，避免通过把商品拆成更多标签就机械获得更多总资本预算。

风险预算使用 `B` 和宏观 sleeve；来源资本使用 `G`；家族资本使用 `H`。三者不能用“资产桶名称”代替。

### 3.7 无杠杆等风险与低债券资本不可同时免费获得

Bridgewater 的公开例子明确说明：低波动债券需要更多名义敞口，若要在保持收益目标的同时平衡风险，通常还需适度杠杆。当前项目是 long-only、无杠杆资金权重模型，因此不可能同时保证：

1. 四环境严格等风险；
2. 中国债券资本很低；
3. 组合仍达到与高风险资产相近的收益/波动目标。

V5 必须显式选择运行模式：

- `unlevered_capital_balanced`：四环境各占等额风险资本，接受环境风险贡献不等；波动率不得跨环境重分资本；
- `notional_risk_balanced`：允许受治理的期货/衍生品名义敞口，在 exposure 空间平衡风险，再单独核算保证金和抵押现金。

禁止在无杠杆模式下声称完全复现 All Weather，也禁止把高债券名义敞口直接显示成同等比例的资金占用。

## 4. Phase A：Bounded Risk Parity

### 4.1 推荐的初始政策区间

以下参数只作为“无杠杆、平衡型多资产账户”的起始候选，必须允许投资授权覆盖：

| 维度 | 中枢 | 下限 | 上限 |
|---|---:|---:|---:|
| 权益大类 | 30% | 20% | 45% |
| 债券大类 | 45% | 30% | 60% |
| 商品大类 | 10% | 5% | 20% |
| 黄金防御子袖 | 3% | 1% | 5% |
| 外汇风险 | 10% | 0% | 15% |
| 现金 | 5% | 5% | 15% |
| 中国债券桶 | — | — | 40% |
| 中国股票桶 | — | — | 35% |
| 单一明细资产 | — | — | 10% |

对应的初始桶级政策中枢为：

```text
cn_equity       15%
foreign_equity  15%
cn_bond         30%
foreign_bond    15%
commodity       10%
fx              10%
cash             5%
```

以上 `cn_bond=30%` 只属于 `bounded_risk_parity` 的过渡政策锚和可行性基线，不是 `macro_factor_balanced` 的目标、下限或期望输出。Phase B 不把任何中国债券资本中枢写入目标函数；页面也必须把它标注为“Fallback policy”，不能展示成模型发现。

表中的黄金是商品大类内部子袖，不是额外大类；预检大类下限合计时只能计入商品一次，禁止把商品 10% 与黄金 3% 相加成 13%。

`policy_bucket_targets` 必须完整覆盖当前 universe 的展示桶并严格加总为 1。Phase A 原型原则上按桶内等权展开，但增加唯一、版本化的黄金防御子袖例外：先从 `commodity` 目标中分配 `gold_policy_target` 给 universe 中唯一标记为 `strategic_role=defensive_gold` 的资产，再把剩余商品目标等权分配给非黄金商品。Phase A 不开放任意资产级覆盖字典，避免形成未经治理的权重入口。

默认商品目标为 10% 时，展开结果为黄金 3%，其余五项商品合计 7%（每项 1.4%）。若黄金角色缺失、重复，或剩余商品目标在单资产上限下不可行，Phase A 必须失败；不得回退到按资产 ID 猜测，也不得临时提高单资产上限。展开结果仍须经过同一套硬约束投影，得到真正可行的 `w_policy`。

说明：

- “外汇风险”不是外币现金余额，也不应机械获得 25% 风险预算；货币配置与资产 Beta 应分开记录。
- 若账户明确是固收增强型，应通过一套命名场景覆盖上述区间，而不是让问卷临时放宽集中度红线。
- 三只中国债券在 10% 单资产上限下最多合计 30%；如果希望桶上限为 40%，应增加真正不同风险来源的债券工具，而不是放宽单券上限。
- 黄金是商品大类中的独立治理子袖，不新增第八个展示桶；白银具有更强工业属性，第一版仍归入普通商品，不得自动并入黄金子袖。
- `gold_floor/gold_cap` 同时作用于战略政策投影和最终战术投影；黄金仍受更严格的有效单资产上限约束。
- 非现金资产受 10% 单资产上限约束；基础货币现金不受该上限约束，但受现金上下限约束。
- 如果一个现金桶包含多个币种，默认现金中枢只能分配给 `AllocationConfig.currency` 对应的基础货币现金；其他币种现金属于外汇风险，必须显式配置。

### 4.2 新增配置字段

为保持历史配置指纹、默认 decision ID 和旧 DecisionRecord JSON 形状不变，不要把所有 V5 字段直接平铺到 `AllocationConfig`。使用一个默认值为 `None` 的可选嵌套配置：

```python
from typing import Literal

from pydantic import BaseModel, Field, model_validator


def default_policy_targets() -> dict[str, float]:
    return {
        "cn_equity": 0.15, "foreign_equity": 0.15,
        "cn_bond": 0.30, "foreign_bond": 0.15,
        "commodity": 0.10, "fx": 0.10, "cash": 0.05,
    }


def default_environment_capital_budgets() -> dict[str, float]:
    return {
        "growth_up": 0.25, "growth_down": 0.25,
        "inflation_up": 0.25, "inflation_down": 0.25,
    }


class MethodologyV5Config(BaseModel):
    model_config = {"validate_default": True}

    schema_version: Literal["v5"] = "v5"
    method_version: Literal["5.1.0"] = "5.1.0"
    strategic_model: Literal["bounded_risk_parity", "macro_factor_balanced"] = \
        "bounded_risk_parity"
    implementation_mode: Literal["unlevered_capital_balanced", "notional_risk_balanced"] = \
        "unlevered_capital_balanced"
    risk_source_schema_version: Literal["source_v3"] = "source_v3"
    environment_anchor_schema_version: Literal["anchors_v3"] = "anchors_v3"
    environment_budget_mode: Literal["equal_capital", "equal_risk"] = "equal_capital"
    credit_role: Literal["replication_only"] = "replication_only"
    within_environment_allocator: Literal["equal_source_capital"] = \
        "equal_source_capital"
    environment_capital_budgets: dict[str, float] = Field(
        default_factory=default_environment_capital_budgets
    )
    bond_risk_model: Literal["factor_scenario_hac"] = "factor_scenario_hac"
    bond_hac_lags: int = Field(default=5, ge=1, le=21)
    scenario_cov_weight: float = Field(default=0.30, ge=0, le=1)
    min_effective_environments: float = Field(default=4.0, ge=1, le=4)
    min_effective_families: float = Field(default=3.0, ge=1)
    min_effective_sources: float = Field(default=6.0, ge=1)
    governance_single_asset_cap: float = Field(default=0.10, gt=0, le=1)
    cn_bond_cap: float = Field(default=0.40, gt=0, le=1)
    bond_class_floor: float = Field(default=0.30, ge=0, le=1)
    bond_class_cap: float = Field(default=0.60, gt=0, le=1)
    equity_class_floor: float = Field(default=0.20, ge=0, le=1)
    equity_class_cap: float = Field(default=0.45, gt=0, le=1)
    commodity_floor: float = Field(default=0.05, ge=0, le=1)
    commodity_cap: float = Field(default=0.20, gt=0, le=1)
    gold_policy_target: float = Field(default=0.03, ge=0, le=1)
    gold_floor: float = Field(default=0.01, ge=0, le=1)
    gold_cap: float = Field(default=0.05, ge=0, le=1)
    fx_floor: float = Field(default=0.00, ge=0, le=1)
    fx_cap: float = Field(default=0.15, gt=0, le=1)
    cash_hard_floor: float = Field(default=0.05, ge=0, le=1)
    cash_policy_target: float = Field(default=0.05, ge=0, le=1)
    cash_cap: float = Field(default=0.15, gt=0, le=1)
    leverage_mode: Literal["disabled", "derivative_notional"] = "disabled"
    gross_exposure_cap: float = Field(default=1.50, ge=1.0, le=3.0)
    min_unencumbered_liquidity: float = Field(default=0.15, ge=0, le=1)
    max_initial_margin_use: float = Field(default=0.25, gt=0, le=1)
    min_margin_call_coverage: float = Field(default=2.0, ge=1.0, le=5.0)
    policy_anchor_weight: float = Field(default=0.50, ge=0, le=1)
    max_bucket_tactical_tilt: float = Field(default=0.05, ge=0, le=0.30)
    max_total_tactical_deviation: float = Field(default=0.15, ge=0, le=1)
    stress_cov_weight: float = Field(default=0.30, ge=0, le=1)
    stress_vol_window_days: int = Field(default=60, ge=20)
    stress_history_days: int = Field(default=1260, ge=120)
    stress_vol_quantile: float = Field(default=0.90, gt=0.50, lt=1)
    min_stress_windows: int = Field(default=120, ge=30)
    policy_bucket_targets: dict[str, float] = Field(default_factory=default_policy_targets)

class AllocationConfig(BaseModel):
    # 原有字段保持不变。
    methodology_v5: MethodologyV5Config | None = None
```

`MethodologyV5Config` 必须使用 `model_validator(mode="after")` 校验各组 floor/cap、政策目标加总和基础字段关系；还必须校验 `gold_floor ≤ gold_policy_target ≤ gold_cap ≤ commodity_cap`、`gold_policy_target ≤ policy_bucket_targets["commodity"]`、`cash_hard_floor ≤ cash_policy_target ≤ cash_cap`，以及四项 `environment_capital_budgets` 非负且严格加总为 1。`unlevered_capital_balanced` 必须搭配 `environment_budget_mode="equal_capital"` 和 `leverage_mode="disabled"`；`notional_risk_balanced` 必须搭配 `environment_budget_mode="equal_risk"`、`derivative_notional`，并具备保证金、抵押品和压力流动性数据。依赖 universe 的主风险源数量和剩余商品容量由求解前的结构预检校验。

兼容纪律：

- `methodology_v5 is None` 是唯一 legacy 开关；此时不得执行任何 V5 逻辑。
- `policy_anchor_weight`、`policy_bucket_targets`、`gold_policy_target/gold_floor/gold_cap` 只供 `bounded_risk_parity`；`macro_factor_balanced` 不得把 `cn_bond=30%` 或黄金 3%/1%—5% 读入战略目标函数。Phase B 黄金由 `monetary_gold` 来源生成，只受机构级单资产和商品大类治理边界。
- `stress_cov_weight` 只供 Phase A 的 price-based recent/stress 混合；`scenario_cov_weight` 只供 Phase B 的 factor/scenario 混合。两条路径不得先后套用两个权重，避免压力风险被重复计算。
- `macro_factor_balanced` 的无杠杆资本中性先验来自四环境等资本，再在环境内按独立锚来源等分；不来自资产数量、地区市值、历史波动率或历史最优权重。
- `cn_credit/global_credit` 不得作为第五、第六个环境锚取得独立资本预算；信用工具只能复制已存在的增长/久期锚，或使用单独批准的主动风险预算。
- `fingerprint_payload()` 使用 `model_dump(exclude_none=True)`；`pipeline.py` 写入 `DecisionRecord.config` 时必须复用 `fingerprint_payload()`，不能另调裸 `model_dump()`。
- `/api/config/defaults`、`run_decision_cached` 和所有配置哈希调用点都要审计 `model_dump()` / `model_dump_json()`，确保 `methodology_v5=None` 不进入历史默认 payload。
- V5 非空时，完整嵌套配置必须进入配置指纹、缓存键和 DecisionRecord。
- `method_version` 覆盖压力协方差、政策投影、约束修复和 sleeve 构造的数值语义；任一规则发生不兼容变化都必须升级版本，禁止原地改义。
- 原有 `single_asset_cap` 继续保留；V5 生效上限为 `min(single_asset_cap, governance_single_asset_cap, asset_specific_cap)`。
- 原有上限类字段与 V5 上限取较小值；原有下限类字段与 V5 下限取较大值。这样启用 V5 不会放宽用户已有约束。
- 旧 DecisionRecord 只读取和展示，不用当前配置重算；旧记录反序列化不得自动补一个非空 V5 对象。
- API 和前端必须明确区分“投资偏好”与“治理红线”。

提交配置改造前先执行：

```bash
rg -n "model_dump\\(|model_dump_json\\(" backend tests
```

逐个确认默认 `None` 是否会改变序列化、指纹、缓存键或固定 fixture。

### 4.3 战略底仓构造

先把当前 `strategic_weights()` 拆成“计算原始 RP”与“投影”两个内部步骤。legacy 路径必须按原顺序调用并保持结果不变；V5 使用尚未经过 legacy 约束投影的 `w_rp_raw`，避免把两套约束叠加后误称为原始 RP。

桶级政策中枢按规则展开为 `w_policy_requested`，再解：

```text
min ||w - w_policy_requested||²
s.t. 全部 V5 硬约束（包括波动率上限）
```

得到已知可行点 `w_policy`。若该问题不可行，直接输出第 4.8 节的诊断，不再运行正式战略优化。随后计算：

```text
min_w
    (1 - α) × (w - w_rp_raw)' M_norm (w - w_rp_raw)
  + α × ||w - w_policy||²

s.t.
    Σw = 1
    w ≥ 0
    单资产、桶、大类上下限
    gold_floor ≤ w_gold ≤ gold_cap
    cash ≥ cash_hard_floor
```

其中：

- `M_norm = Σ_effective / max(trace(Σ_effective), 1e-12) + εI`，避免协方差量纲使政策项完全支配或完全失效；
- `α = policy_anchor_weight ∈ [0,1]`，建议初始 0.50；
- `α=0` 仍受硬约束，不等同 legacy；`α=1` 为最接近政策锚的组合；
- `ε` 使用固定常量并写入方法版本，不能随机器环境变化；
- 战略投影阶段不使用战术观点；
- 输出必须同时保存 `policy_target_requested`、`w_rp_raw`、`w_policy`、`w_strategic` 和战略投影差异；
- `w_strategic` 必须先满足全部 V5 硬约束，确保最终战术投影至少存在一个已知可行点。

上述目标是凸二次目标，配合线性边界和现有二次波动率约束满足 CVXPY DCP 规则，可继续使用 CLARABEL。

### 4.4 压力协方差

将当前单一滚动样本协方差升级为：

```text
Σ_effective = (1 - ρ) × Σ_recent + ρ × Σ_stress
```

- `ρ = stress_cov_weight`，建议初始 30%。
- `Σ_recent` 继续使用 point-in-time 收缩协方差。
- 第一版使用可直接实现且天然 PSD 的压力波动放大法：
  1. 从 `Σ_recent` 得到经 eigenvalue floor 修复的相关矩阵 `R_recent`；
  2. 对每个资产在截至 as-of、最多 `stress_history_days` 的窗口内计算 `stress_vol_window_days` 日滚动年化波动率序列；
  3. `stress_volᵢ = max(recent_volᵢ, rolling_volᵢ 的 90% 分位)`；
  4. `Σ_stress = diag(stress_vol) × R_recent × diag(stress_vol)`；
  5. 对 `Σ_effective` 再做对称化与固定 eigenvalue floor，并记录修复前最小特征值。
- 压力分位只使用 as-of 前可见历史；有效滚动窗口数不得少于 `min_stress_windows`。
- 压力历史不足时，V5 计算必须失败并给出 `InsufficientStressHistoryError`；影子阶段可以捕获并显示失败，但不能静默使用普通协方差冒充压力协方差。
- 后续可以加入历史压力窗口相关性，但必须作为独立版本，不能修改同一 `schema_version` 的含义。
- 不允许对单个资产直接手填较大波动率后与原协方差混用。

### 4.5 数据质量门禁

每个风险资产至少检查：

| 检查 | 建议规则 | 失败动作 |
|---|---|---|
| 新鲜度 | 最新价格与 as-of 差值不超过资产日历阈值 | 核心资产失败则中止 |
| 缺失率 | 窗口内缺失率低于配置阈值 | 失败或剔除并记录 |
| 连续零收益 | 最长连续零收益不超过资产阈值 | 标记平滑风险，禁止直接进协方差 |
| 价格跳点 | 超过历史稳健尺度的异常跳点 | 要求换月/复权说明 |
| 重复序列 | 相关系数近 1 且收益逐点相同 | 拒绝重复风险来源 |
| 交易日历 | 使用资产日历对齐策略 | 禁止无记录的全局前值填充 |
| 期货语义 | 合约乘数、保证金、展期、目标名义敞口完整 | 不完整则不可投资 |
| 黄金币种与载体 | 明确本币总回报、外币未对冲或期货连续合约口径 | 口径不明则黄金子袖不可投资 |

所有门禁结果进入 DecisionRecord 的输入血缘或独立 `data_quality` 区块。

对于 CNY 账户，禁止把未换算的美元黄金价格与人民币资产直接拼成“人民币组合收益”。黄金输入必须选择以下一种并写入血缘：人民币可投资总回报载体；美元黄金收益叠加明确的 USD/CNY 敞口；或带抵押品、展期和保证金账本的期货收益。独立外汇桶不得与黄金载体中的同一货币风险重复计算。

协方差输入的第一版对齐规则固定为：

1. 上游保留原始缺失，不允许跨交易日历做无记录的全局 `ffill`。
2. 每个资产先按自身交易日历判定“正常休市”与“异常缺失”。
3. 生成收益后再取所有入选资产的共同有效日期；不得把休市日收益写成 0。
4. `effective_cov_observations` 使用最终收益矩阵的真实行数，而不是价格表行数。
5. 有效观测不足 `cov_window_days` 时，按现有契约记录 `cov_window_full=false`；少于配置最低值则中止战略计算。
6. 若共同有效日期损失过多，第二版可以增加“周频协方差”作为独立模型版本；第一版禁止临时切换频率。

不要直接改成 pairwise covariance：不同资产对使用不同样本会使矩阵不一定 PSD，并破坏后续二次规划。

当前输入指纹只依赖价格表长度和最后一行，无法识别历史窗口中间值被修订；但协方差、压力波动率和动量都会消费历史序列。为了同时保持 legacy decision ID 不变，MarketSlice 必须并存两套指纹：

- `fingerprint_v1`：完全保留当前算法，只供 `methodology_v5=None` 使用；
- `fingerprint_v2`：对实际参与计算的可见价格、宏观和 ERP 窗口做 canonical hash，只供 V5/影子模型使用；
- hash 必须包含日期、列顺序、缺失位置和数值；
- 任一被消费历史值改变，都必须改变 `input_fingerprint`、decision ID 和缓存键；
- 不允许只 hash 最后一行或文件修改时间；
- V5 DecisionRecord 的 `input_fingerprint` 使用带 `v2:` 前缀的指纹；旧记录和 legacy 新决策继续使用原 v1 字节值；
- `fingerprint_v2` 还必须包含 universe 文件的 canonical hash；资产归属、币种或工具类型变化必须使 V5 决策失效重算；
- `MarketSlice.input_meta()` 必须由 pipeline 显式传入或选择指纹版本，禁止默认拿错版本。

### 4.6 期货与现金资产的权重语义

不得把期货“名义风险敞口”与 ETF/指数“资金占用权重”混在同一字段中。

至少拆分：

```text
target_exposure_weight   # 参与收益与风险计算的名义敞口
capital_allocation       # 真实资金占用/保证金/现金抵押
dv01_or_contracts        # 固收期货执行口径
collateral_currency      # 抵押品币种
```

在执行层完成 `target_exposure_weight → 合约数/DV01/保证金` 转换；战略优化器不得假设 10% 国债期货等于占用 10% 现金。

### 4.7 战术层约束

Black-Litterman 继续负责观点融合，但最终战术偏离必须满足：

```text
|bucket_target - bucket_strategic| ≤ max_bucket_tactical_tilt
0.5 × Σ|w_target - w_strategic| ≤ max_total_tactical_deviation
```

建议初始：

- 单桶累计偏离不超过 5pp；
- 全组合理论单边换手不超过 15%；
- 每条观点现有 `max_view_tilt` 继续保留，但不能替代累计偏离约束。

这样可以防止多条各自合规的观点叠加后共同重写战略底仓。

黄金 TSMOM 在进入 BL 前单独构造一条确定性观点，不再参与非黄金商品桶的分数平均：

```text
P_gold = {gold_asset: 1.0}
tilt_gold = clip(score_gold, -2, 2) × TSMOM_Q_SCALE
Q_gold = P_gold · π + tilt_gold
Ω_gold = 与现有 TSMOM 相同的 confidence → view variance 规则
```

- `score_gold` 仍使用现有 12-1 动量和 60 日波动率，不新增黄金专用回看期或阈值；
- `|score_gold| < 0.25` 时黄金战术观点弃权；
- 非黄金商品桶的 TSMOM 分数、P 腿和归因必须排除黄金，避免同一信号重复进入两条观点；
- 只新增一条 P 行，不修改现有 BL 的 Q/Ω、联合求解、方向纪律或单观点倾斜公式；
- 最终黄金权重仍受 `gold_floor/gold_cap`、商品大类边界、单桶偏离和全组合总偏离共同约束。

这样既能响应 2024-01-01 当时已经存在的黄金强趋势，又不会因为 2024 年事后上涨而永久提高整个商品桶。

这里的第二项是“目标相对战略底仓的理论单边偏离”，不是目标相对漂移后真实持仓的成交换手；字段和前端都不得使用 `turnover` 命名。

### 4.8 约束预检、求解与落库修复

新增 `ConstraintSet` 和 `validate_constraint_set()`，战略投影与最终投影复用同一个约束构造器，禁止复制两套索引逻辑。

调用 CVXPY 前至少完成以下确定性预检：

- 所有 floor/cap 均在 `[0,1]` 且 `floor ≤ cap`；
- 各大类下限合计不超过 1，各大类上限合计不低于 1；
- 每个桶/大类的下限不超过其成员单资产 cap 之和；
- `cn_bond_cap ≤ bond_class_cap`；
- `policy_bucket_targets` 的键与当前 universe 完全一致且加总误差小于 `1e-9`；
- universe 中 `strategic_role=defensive_gold` 必须唯一，且黄金目标、上下限和商品剩余容量可行；
- 基础货币现金资产唯一可识别；
- `cash_hard_floor ≤ cash_policy_target ≤ cash_cap`，风险资本总额严格等于 `1-cash_policy_target`；
- 每个风险资产在 `G` 中恰有一个主风险源、每个来源在 `H` 中恰有一个家族；可投资集合至少覆盖 4 个家族和 6 个来源；有效数量门槛在生成权重后校验；
- `macro_factor_balanced` 所需债券均具备完整 DV01/CS01/情景版本，`B/G/H/V` 维度与资产顺序一致；
- 资产级风险金额上限换算后仍能满足各类下限。

之后先解一个零目标可行性问题，再解正式目标。若加入波动率上限后不可行，错误必须至少返回：

```text
status
target_vol
minimum_feasible_vol（用同约束另解最小方差组合得到）
binding floors/caps
bucket/class capacity
```

不得自动放宽权益下限、债券上限或治理 cap 来换取可行。

当前 `project()` 在求解后执行 `maximum(0)` 再整体除以权重和，这可能把单资产或大类重新推过上限。V5 必须改为：

1. 不做无条件归一化；
2. 对原始解按统一容差验证权重和、非负、单资产、桶、大类和波动率；
3. 仅修复容差内的微小负数和闭合残差；
4. 闭合残差只能分配给仍具有单资产、桶和大类共同剩余空间的资产；减残差只能从不破坏任何下限的资产扣除；候选按资产 ID 排序保证确定性；
5. 修复后再次完整验证；没有合法修复路径就响亮失败；
6. 落库到 6 位小数后再验证一次。舍入残差只给仍有余量的资产，这一步已经实现（`guardrails.round_within_constraints`）；求解后的归一化还没改。

建议把这些步骤封装为：

```text
build_constraint_set(...)
preflight_constraints(...)
solve_projection(...)
repair_and_validate_solution(...)
round_with_constraints(...)
```

求解器状态只接受 `optimal`；`optimal_inaccurate` 只有在全部后验校验通过且误差低于独立严格容差时才允许，否则视为失败。

### 4.9 历史 Demo universe 的 Phase A 可行性快照

在当前 27 资产 universe、2026-07-09 的现有收缩协方差上，对 V4.0 默认政策目标和 Phase A 约束做过只读原型求解，基线结果为：

```text
policy projection status   optimal
equity                     30.00%
bond                       45.00%
commodity                  10.00%
fx                         10.00%
cash                        5.00%
max non-cash asset         10.00%以内
portfolio vol               5.06%
minimum feasible vol        2.91%
target vol 7% / 8% / 15%   均为 optimal
30% 压力协方差混合后       仍为 optimal，组合波动约 5.23%
```

V4.1 新增黄金 3% 政策中枢和 1%—5% 边界后，Phase A 结构容量仍然可行。但上面的 5.06%/5.23% 数字只属于 V4.0 的历史 fallback 基线，不得冒充 V5 数值验证；V5 的 2024-01-01 新 fixture 见下一节。

该快照只证明结构约束存在可行候选，不代表真实数据、压力协方差或未来资产池一定可行，也不构成收益表现证据。正式实现必须把同类检查写成自动测试，不能依赖此处静态数字。

### 4.10 2024-01-01 时点 V5 price-only 影子审计

使用 `资产历史数据_2020-2024.xlsx` 的 `v3_28资产价格`，严格截断到 2023-12-29。V5.1 无杠杆影子算法固定为：现金 5%；其余 95% 在增长上行、增长下行、通胀上行、通胀下行四环境各分配 25%；环境内按独立锚来源等资本；来源内部才用 504 日逆波动率选择载体；最后只对通过价格数据门禁的增长与五类商品来源运行独立 TSMOM/BL。债券趋势因缺少真实风险数据不进入战术层，信用债因无法从价格表可靠拆出 duration/credit spread 而不取得独立战略预算。

商品来源在决策日的可见信号为：

| 来源 | 资产 | 12-1/60 日波动标准化分数 | 战术动作 |
|---|---|---:|---|
| 货币黄金 | 黄金 | `+0.883` | 独立看多 |
| 工业金属 | 沪铜 | `+0.378` | 独立看多 |
| 能源 | WTI/Brent | `+0.047` | 中性 |
| 黑色周期 | 螺纹钢 | `-0.040` | 中性 |
| 白银混合 | 白银 | `+0.237` | 低于 0.25 阈值，弃权 |

V5.1 的大类结果为：

| 大类/来源 | 战略权重 | 加入来源级 TSMOM 后 |
|---|---:|---:|
| 中国股票 | 11.88% | 10.91% |
| 海外股票 | 11.88% | 12.75% |
| **股票合计** | **23.75%** | **23.66%** |
| 中国国债/久期 | 23.75% | 23.15% |
| 中国信用债 | 0.00% | 0.00% |
| 海外国债/久期 | 23.75% | 23.15% |
| 海外信用债 | 0.00% | 0.00% |
| 能源 | 4.75% | 4.63% |
| 工业金属 | 4.75% | 5.08% |
| 黑色周期 | 4.75% | 4.63% |
| 货币黄金 | 4.75% | **6.07%** |
| 白银混合 | 4.75% | 4.63% |
| 主动外汇 | 0.00% | 0.00% |
| 人民币现金 | 5.00% | 5.00% |

战术后的明细资产权重为：

| 资产 | 权重 | 资产 | 权重 |
|---|---:|---|---:|
| 美国国债期货 | 23.15% | 中债 1—3 年国债 | 12.68% |
| 中国国债期货 | 10.47% | 黄金 | 6.07% |
| 沪铜 | 5.08% | 现金人民币 | 5.00% |
| 白银 | 4.63% | 螺纹钢 | 4.63% |
| 红利指数 | 3.30% | 沪深 300 | 3.19% |
| 日经 225 | 3.06% | 标普 500 | 2.86% |
| 中证 500 | 2.69% | 纳斯达克 100 | 2.42% |
| Brent | 2.37% | 欧洲 Stoxx 50 | 2.31% |
| WTI | 2.26% | 韩国综合 | 2.11% |
| 恒生指数 | 1.73% | 信用债/主动外汇 | 0.00% |

```text
                                        V5.1 战略影子   V5.1 + 来源 TSMOM
2024-01-01 price-sample 事前波动率           6.27%             6.35%
2024 年固定目标、月度再平衡累计收益           6.39%             6.72%
按日历天数折算年化收益                        6.37%             6.70%
2024 年实现年化波动率                         5.36%             5.41%
2024 年最大回撤                              -3.08%            -3.15%
```

战略影子的 `N_eff_environment=4.00`、`N_eff_family≈3.21`、`N_eff_source≈7.11`；来源级 TSMOM 后后两项约为 `3.30` 和 `7.24`，均通过第 5.4 节定义的初始广度门禁。

旧 V5.0 先在来源内 ERC、再在环境间 ERC，相当于把低波偏好使用两次；1.5% tracking-error 的 KL 投影无法推翻前级结果，最终仅有 4.04% 股票、59.39% 中国债。该结果是必须保留的负面 fixture，状态为 `rejected_double_low_vol_bias`，不得进入 UI 推荐值。

新结果没有使用中国债、总债券或股票上下限来生成权重；股票回到约 23.7%，中国债约 23.2%。信用债为 0 不是永久看空信用，而是执行数据门禁：信用工具只有完成因子复制和预算回充后才能替换增长/久期载体，不能靠平滑净价额外取得一份环境资本。

若机械按 8% 目标波动缩放，战略 price-only 影子会给出约 `8% / 6.27% = 1.28x` 理论名义杠杆。该数字仍缺少保证金、融资、展期和抵押品数据，必须标记为 `unapproved_theoretical_leverage`；不能据此交易或推导收益承诺。

这仍是**方法目标 fixture，不是可直接交易的生产权重**：当前中国/海外 duration 的可执行载体数量不足，部分单载体权重超过 10% 治理上限；正式实现应返回 `InsufficientCarrierCapacityError`，直到增加合格载体或获得书面授权。真实 DV01/CS01 缺失时还应同时保留 `InsufficientFixedIncomeRiskDataError`。

上述收益均为 2024 年事后、样本外观察，不是 2024-01-01 可知的预期收益。历史导出还明确写有“价格未做货币折算”，并混合 ETF、指数、商品/外汇价格和合成现金净值；结果未计交易成本、税费、期货展期、融资、保证金和人民币汇兑，只可用于算法审计。旧 V4.0 的 6.21%/4.07% 使用不同目标，不得与 V5 直接归因比较。

## 5. Phase B：Macro-Factor & Risk-Source Balance

### 5.1 先重建债券“真实风险”，再谈配置

中国债券不能只用 ETF/估值净价的日波动率计风险。对每项债券至少维护 modified duration、关键期限 DV01、信用 CS01、币种、流动性等级和可执行载体。情景损失近似为：

```text
ΔP/P ≈ -D_mod × Δy + 0.5 × Convexity × (Δy)² - CS01 × Δspread + liquidity_loss
```

统计风险使用因子模型，而不是对每个债券价格序列单独算低波动：

```text
r = B f + ε
Σ_stat = B F B' + D_HAC
```

- `B` 包含中国曲线 level/slope、海外曲线、信用利差、权益增长、工业通胀、黄金货币属性和外汇等暴露；
- `F` 是 point-in-time 因子协方差；
- `D_HAC` 使用带自相关修正的残差长期方差，不能让估值平滑把风险压到零；
- 对连续零收益或显著正自相关的债券，普通样本方差只作诊断，不参与生产权重。

把版本化利率、信用和流动性情景损失写成矩阵 `L`，情景概率对角矩阵为 `Π`；`Π` 的非负对角元素严格加总为 1：

```text
Σ_scenario = L' Π L
Σ_method = (1 - ρ_scn) × Σ_stat + ρ_scn × Σ_scenario
```

这里的 `Σ_scenario` 是未中心化的压力损失二阶矩，不是历史收益的样本协方差；保留共同不利冲击是有意设计。该构造天然 PSD，并让“曲线突然上移、变陡、信用走阔、流动性折价”进入风险。不得通过给中国债手填更大波动率来压权重。若缺少 DV01/CS01/曲线历史或无法解释 `L`，`macro_factor_balanced` 必须保持影子失败，不能退回平滑价格协方差后继续生产。

### 5.2 区分多重因子暴露、主风险源与风险家族

设 `B ∈ R^(n×k)` 为多重因子暴露，设 `G ∈ {0,1}^(g×n)` 为唯一主风险源映射，每列只允许一个 1；再设 `H ∈ {0,1}^(h×g)` 为来源到风险家族的映射，每个来源只属于一个家族。V5 主风险源固定为：

```text
cn_growth              中国权益增长
global_growth          海外权益增长
cn_duration            中国利率曲线
global_duration        海外利率曲线
cn_credit              中国信用利差
global_credit          海外信用利差
energy                 原油/能源供给冲击
industrial_metals      铜等工业金属需求
ferrous_cycle          螺纹钢等黑色制造周期
silver_hybrid          白银的贵金属/工业混合属性
monetary_gold          黄金货币/危机分散
currency               主动外汇风险
```

风险家族固定为 `growth`、`duration`、`credit`、`real_asset_inflation`、`monetary_gold` 和 `currency`。`energy/industrial_metals/ferrous_cycle/silver_hybrid` 同属 `real_asset_inflation`，但保留独立来源；`monetary_gold` 必须是单独家族。黄金不得并入 `real_asset_inflation`，白银不得并入 `monetary_gold`。

`aaa_cp_3y` 可以在 `B` 中同时加载中国 duration、growth 和 credit spread，但 `cn_credit` 不是独立环境锚。信用工具若被选作实现载体，必须把其资本和风险按复制系数回充到已经存在的 duration/growth 来源；未被复制部分只能进入有独立主动风险限额的 spread overlay。`cgb10y_fut` 与 `cgb_1_3` 同属 `cn_duration`，增加第二只同类债券不会增加新的资本风险源。WTI 与 Brent 同属 `energy`，不会取得两份来源预算；铜和螺纹因经济驱动不同分别进入 `industrial_metals` 与 `ferrous_cycle`。

主风险源由版本化 universe 元数据决定，层次聚类只做反证诊断：若经验相关簇长期与元数据严重冲突，触发人工复核；禁止每月根据聚类结果自动改标签，造成结构漂移。

### 5.3 先按风险源构造四个环境 sleeve

建立四个战略环境 sleeve：

| 环境 | 主要受益风险源 | 当前结构性缺口 |
|---|---|---|
| 增长上行 | 中国/海外增长 | 当前权益载体覆盖足够，地区仍须分散 |
| 增长下行 | 中国/海外 duration | 债券必须使用 DV01/情景风险 |
| 通胀上行 | 能源、工业金属、黑色周期、白银混合、货币黄金 | 当前缺少通胀挂钩债券 |
| 通胀下行 | 中国/海外 duration | 与增长下行共用载体，须报告覆盖退化 |

设四个 sleeve 组成 `V ∈ R^(n×4)`：

1. 每个环境只选择表内允许的**锚来源**，再在来源内部选择资产；不能把信用、现金或已有载体数量当成新的环境。
2. 环境内锚来源等资本。拆分或新增同义标签不能改变环境总预算；taxonomy 升级必须证明独立冲击、独立载体和治理批准。
3. 同一来源内部才允许用 `Σ_method` 的压力波动率倒数分配，并叠加流动性/成本排序；多个同类载体共同分享一份 source allocation。
4. 每列 `vⱼ` long-only 且加总为 1，计算 `Σ_sleeve = V' Σ_method V`，用于风险归因和杠杆模式。
5. 信用工具不直接进入 `V`。对候选信用工具 `i`，用 `B_i` 对环境锚因子做非负复制，得到 `α_i`；持有 `x_i` 时分别占用 `x_i α_ik` 的对应锚预算，不能产生额外预算。
6. 主动外汇默认不进入 `V`；只有明确授权的 hedge/alpha overlay 才可使用。

```text
min_{α_i ≥ 0, 1'α_i = 1} ||B_i - B_anchor α_i||²_W
```

复制残差高于批准阈值、缺少 CS01 或流动性情景时，该信用工具不可进入战略层。必须保存 `B`、`G`、`H`、`V`、`Σ_method`、`Σ_sleeve`、复制系数/残差和 source/family-level 归因。Phase B 不把结果投影到 `cn_bond=30%` 的政策锚。

缺少任一环境锚或通胀上行保护时抛 `MacroSleeveCoverageError`。增长下行与通胀下行可以暂时共用 duration 载体，但两列相似度超过 0.98 时必须记录 `inflation_down_coverage_degraded=true`；在补齐通胀挂钩债券前不得宣称四环境具有完全独立的实现。

主动外汇默认不进入四环境战略 sleeve：海外资产的汇率暴露先进入 `B` 并按对冲状态归因，独立货币对只作为明确授权的 hedge/alpha overlay。无主动外汇授权时 `currency` 不属于当期可投资来源集合，也不取得环境预算；不得因为现有 universe 有六个货币对就获得六份资本预算。

### 5.4 无杠杆按环境等资本，杠杆才按环境等风险

V5.0 失败的根因不是缺少又一个惩罚项，而是先在环境内、再在环境间连续做 ERC，使低波来源获得两次资本优势。V5.1 删除全局 KL tracking 投影，明确采用两个互斥模式。

无杠杆模式固定战略现金为 `c_cash`，其余资本在四环境等分：

```text
a_capital = [0.25, 0.25, 0.25, 0.25]
w_method = (1 - c_cash) × V a_capital + c_cash × e_cash
```

这是一条宏观环境预算规则，不是股票或中国债硬上下限。波动率只用于来源内部选择载体、风险归因、压力测试和最终可行性判断，不得再反向改变四环境资本。以当前锚集合和 5% 现金为例，战略结构自然得到：增长资产 23.75%、duration 47.50%、通胀资产 23.75%、现金 5%；中国与海外来源如何拆分由环境内来源规则决定，而不是由中国债目标决定。

杠杆模式则在名义敞口空间求四环境等风险：

```text
Σ_sleeve = V' Σ_method V
RC_env_j(a) = a_j × (Σ_sleeve a)_j / (a' Σ_sleeve a)
solve RC_env_j(a) = 0.25,  a ≥ 0
x_method = V a
```

两种模式都报告环境、家族和来源的熵有效数量：

```text
c = G w_risky / sum(w_risky);  C = H c
N_eff_environment = exp(-Σ a_e ln(a_e))
N_eff_family      = exp(-Σ C_f ln(C_f))
N_eff_source      = exp(-Σ c_g ln(c_g))
```

无杠杆模式的合格标准是环境**资本**闭合，杠杆模式的合格标准才是环境**风险**闭合。禁止用无杠杆等资本结果声称复现 All Weather 等风险。当前 duration 同时服务两个环境，因此 family 有效数量低于 4 并不等于环境预算失败；初始门槛分别为 `N_eff_environment=4`、`N_eff_family≥3`、`N_eff_source≥6`。

来源数门槛不得因为 taxonomy 拆细自动提高；无法达到批准的真实来源广度时报告 `InsufficientRiskSourceBreadthError`，而不是拆更多 ID 凑数量。KL/熵正则如保留，只能在同一环境、同一来源的多个可执行载体之间作稳定性 tie-breaker，不能跨环境把资本重新推回低波债券。

#### 中国债权重如何在没有目标上限时下降

以当前三只中国债为例，方法链必须产生以下效果：

1. `cgb10y_fut` 与 `cgb_1_3` 共享中国曲线 level/slope 风险，不能因为有两个资产 ID 获得两份环境预算；`aaa_cp_3y` 的共同久期和额外信用风险通过 `B` 同时体现。
2. 曲线、信用和流动性情景会把估值平滑遗漏的尾部损失补进 `Σ_method`，不再把“近期净值平稳”直接解释为“几乎无风险”。
3. 无杠杆模式先固定四环境资本，低波 duration 不能再通过跨环境 ERC 吞噬增长和通胀环境的资本；增长下行和通胀下行虽共用久期，但共享同一 `cn_duration` 来源，不被报告成两个独立机会。
4. 信用债不再因平滑价格获得独立环境预算；只有完成因子复制后才能占用并替换既有 duration/growth 预算。
5. 最终仍可能得到高于或低于 30% 的中国债权重；合格标准不是某个整数，而是解除集中度上限后结果基本不变、来源资本和压力风险可解释。

因此方法论降低的是中国债获得资本的三个错误理由——低估风险、重复计算来源、忽略资本机会成本；它不会为了得到预设的 30% 而反向调参。

### 5.5 两种实现模式

#### 无杠杆资本平衡

`unlevered_capital_balanced` 直接以上述 `w_method` 作为方法目标资金权重。它接受四环境风险贡献相对 25% 有偏差，并同时报告：

- `environment_capital_budget_error`；
- `environment_risk_contribution`，仅作披露；
- `N_eff_family` 与 `N_eff_source`；
- `vol_budget_utilization`。

#### 名义风险平衡

`notional_risk_balanced` 在名义敞口 `x` 空间运行第 5.3 节的环境风险平衡，允许 `Σx > 1`，再通过合约乘数、DV01、保证金率和抵押币种转换为：

```text
target_exposure_weight
capital_allocation
initial_and_stress_margin
collateral_cash
gross_exposure
```

该模式更接近 Bridgewater 公开描述的风险平衡，但必须先实现 `gross_exposure_cap`、压力保证金、流动性折扣和去杠杆瀑布。在这些模块上线前，只能影子运行。Bridgewater 的公开材料只能支持“低波动资产可通过衍生品提高名义风险敞口”的原则，不能据此推断其当前真实倍数或持仓。

### 5.6 杠杆如何进入：先求风险敞口，再做资金与保证金映射

杠杆不得通过把资金权重乘一个常数后再归一化实现。正确顺序是：

1. 在名义敞口空间求得来源平衡向量 `u`，其相对风险贡献已经通过第 5.3—5.4 节。
2. 为每个来源选择可执行载体；实物 ETF 使用全额资金，期货/掉期使用名义敞口、初始保证金、逐日变动保证金和抵押现金。
3. 计算多个独立上限，取最小值作为实际杠杆 `L*`。
4. 生成 `x = L* × u`，再映射为合约数、DV01、保证金和抵押品；不得把 `Σ|x|` 显示为资金占用。

```text
L_vol       = target_vol / sqrt(u' Σ_method u)
L_gross     = gross_exposure_cap / Σ|u_i|
L_IM        = max_initial_margin_use / Σ(margin_rate_i × |u_i|)
L_liquidity = available_liquid_collateral
              / (stressed_VM(u) + stressed_IM_uplift(u))
L_stress    = max_stress_loss / max_s loss_s(u)

L* = min(L_vol, L_gross, L_IM, L_liquidity, L_stress, instrument_limit)
x  = L* × u
```

至少维护三本账：

```text
exposure_ledger    x、gross/net、DV01/CS01、来源/环境风险贡献
capital_ledger     ETF 实付、initial margin、collateral cash、未占用流动性
liquidity_ledger   variation margin、压力保证金上调、可变现抵押品和 haircut
```

组合收益口径为“抵押品收益 + 衍生品超额收益 − 融资/展期/交易成本”，不能把期货价格收益直接当成全资金收益：

```text
r_portfolio = r_collateral + x' r_excess - financing_cost - roll_cost - trading_cost
```

V5 初始治理候选为 `gross_exposure_cap=1.50`、未占用高流动性资产不低于 NAV 的 15%、初始保证金占用不超过 NAV 的 25%、压力追加保证金覆盖倍数不低于 2.0。它们是等待投资授权批准的影子参数，不是普适最优值。

上线必须分级：`1.00x shadow → 1.15x paper → 1.30x limited capital → 最多 1.50x`。每级至少观察一个完整再平衡周期；出现压力保证金覆盖不足、数据陈旧、来源集中、gross 越界或 realized/forecast vol 比超过批准阈值时，按“先平高保证金商品和低流动性腿、再降整体 `L*`、最后回到 1.00x”的瀑布去杠杆。

杠杆只能提高已经合格的风险组合的名义风险，不能修复坏的风险模型。即使 V5.1 price-only 数据给出约 1.28x，DV01/CS01、压力保证金或 collateral ledger 缺失时，动作仍必须是拒绝杠杆。

期货保证金是履约保证金而非购买标的的首付款，且会随波动变化；系统必须每日同步交易所和经纪商要求。压力测试还必须覆盖初始保证金上调与变动保证金现金流，参考 [CME futures margins](https://www.cmegroup.com/education/courses/understanding-the-benefits-of-futures/the-benefits-of-futures-margins) 与 [BIS/FSB margin liquidity guidance](https://www.bis.org/fsi/fsisummaries/exsum_23913.htm)。

### 5.7 证明不是硬约束在替模型做决定

每个决策必须额外运行一次只读 `constraint_release_shadow`：保留 long-only、现金、数据可投资性和波动预算，但解除中国债、总债券和相关单资产集中度上限，重新求解方法组合 `w_release`。

至少落库：

```text
cn_bond_constraint_release_delta = sum_cn_bond(w_release) - sum_cn_bond(w_final)
guardrail_projection_distance = 0.5 × Σ|w_final - w_method|
binding_constraint_count
binding_frequency_rolling_24m
```

初始验收建议：

- 中国债约束释放后权重变化不超过 2pp；
- 风控投影单边距离不超过 5%；
- 任一集中度上限在 24 个月内贴边比例不超过 10%；
- `N_eff_environment = 4`、`N_eff_family ≥ 3` 且 `N_eff_source ≥ 6`；
- 无杠杆模式的四环境资本预算误差、杠杆模式的四环境风险预算误差，以及压力损失均不劣于批准阈值。

只要中国债长期等于 30%、约束释放后又跳回约 60%，就必须判定 `methodology_concentration_failure=true`；不得用“最终合规”掩盖方法失败。

### 5.8 当前数据下的上线边界

提供的历史 Excel 只有价格/净值，不包含中国债关键期限 DV01、收益率曲线、信用 CS01、可执行保证金和完整 point-in-time 宏观 surprise。它足以暴露现有方法的问题，但不足以让 `macro_factor_balanced` 成为生产默认。

最低可运行数据契约：

| 数据 | 最低要求 | 主要用途 |
|---|---|---|
| 中国国债曲线 | 1Y/3Y/5Y/7Y/10Y point-in-time 日变化 | level/slope 因子与关键期限冲击 |
| 信用利差 | 与信用债久期匹配的 AAA/政策金融债利差 | CS01 与信用走阔情景 |
| 债券载体 | duration、convexity、key-rate DV01、CS01、成交/估值属性 | 从曲线冲击映射到资产损失 |
| 流动性 | 买卖价差、成交量或版本化保守折价 | liquidity loss 与执行优先级 |
| 商品来源 | 能源库存/期限结构、工业金属/黑色需求、贵金属属性标签及各自压力情景 | 防止商品内部错误对冲或重复预算 |
| 海外资产 | 基础币种总回报及对冲状态 | 避免把汇率重复算成独立收益 |
| 期货 | 合约乘数、point value、初始/维持保证金、历史保证金上调、展期、抵押币种 | 区分名义风险和资金占用 |
| 抵押品 | 可用数量、币种、haircut、结算时点、日内可转移性 | 压力追加保证金与流动性覆盖 |

所有字段必须带 `effective_date`、`available_at` 和来源指纹，决策日只能消费当时已发布版本。

在补齐上述数据前：

- `bounded_risk_parity` 只作为受约束的过渡生产路径；
- `macro_factor_balanced` 只做影子权重、来源归因和 constraint-release 诊断；
- `derivative_notional` 杠杆模式必须保持失败状态；
- 不得用 ETF 平滑波动率替代 DV01 风险，也不得把 Phase A 的中国债 30% 结果称为 Phase B 输出。

## 6. 代码改造地图

建议按以下顺序实施：

1. `backend/app/schemas/config.py`
   - 新增可选 `methodology_v5` 嵌套配置、校验器和稳定序列化入口。
   - 性格画像只能收紧治理上限。
2. `data/demo/assets.json` 与真实 universe schema
   - 增加 `instrument_type`、`currency`、`base_currency_cash`、`strategic_role`、`primary_risk_source`、`risk_family`、因子暴露先验、交易日历、数据质量阈值、期货合约乘数和连续合约处理标识。
   - 债券增加 duration、key-rate DV01、CS01、流动性等级、估值/成交价属性和风险数据来源。
   - 黄金载体必须且只能有一个 `strategic_role=defensive_gold`；不得在算法中硬编码 `gold` 资产 ID。
3. `backend/app/domain/market_data.py`
   - 增加真实数据质量报告、收益率曲线/信用利差输入、类型化失败和 v1/v2 双版本输入指纹。
4. `backend/app/domain/fixed_income_risk.py`
   - 新文件，计算 DV01/CS01、HAC 残差方差和版本化情景损失矩阵 `L`。
5. `backend/app/domain/risk_sources.py`
   - 新文件，构造并校验多重因子暴露 `B`、主风险源 `G`、风险家族 `H`、版本化环境锚和环境/家族/来源有效数量。
6. `backend/app/domain/commodity_risk.py`
   - 新文件，维护 energy/industrial_metals/ferrous_cycle/silver_hybrid/monetary_gold 的独立情景、期限结构和来源内载体映射。
7. `backend/app/domain/covariance.py`
   - 构造 `B F B' + D_HAC`、情景协方差、recent/stress 组合、eigenvalue floor 和 PSD 检查。
8. `backend/app/domain/guardrails.py`
   - 新增共享 `ConstraintSet`、预检、可行性诊断、解修复和落库精度校验。
   - 增加中国债、总债券、权益、商品、外汇、现金与战术偏离约束。
   - 约束必须同时用于战略底仓投影和最终目标投影。
9. `backend/app/domain/risk_parity.py`
   - 保留 legacy 路径。
   - 新增政策目标构造、黄金子袖展开、可行政策锚和 bounded 路径。
10. `backend/app/domain/macro_balance.py`
   - 构造按独立风险源组织的四环境 `V`；无杠杆输出等环境资本 `w_method`，杠杆模式输出等环境风险 `x_method`。
11. `backend/app/domain/credit_replication.py`
    - 新文件，计算信用工具对环境锚的非负复制系数、残差和预算回充；同时生成 constraint-release shadow。
12. `backend/app/domain/leverage.py`
    - 新文件，计算 `L_vol/L_gross/L_IM/L_liquidity/L_stress`、三本账、合约映射和去杠杆瀑布。
13. `backend/app/domain/signals.py`
   - legacy TSMOM 保持逐字节不变；V5 按主风险源分别计算黄金、能源、工业金属、黑色周期和白银混合信号。
14. `backend/app/domain/views.py`
   - 每个合格商品来源使用相同 Q/Ω 规则构造独立 P 行；黄金不再进入任何其他商品观点。
15. `backend/app/domain/pipeline.py`
   - `methodology_v5 is None` 走原路径；非空时按嵌套 `strategic_model` 和 `leverage_mode` 选择新模型。
   - 使用同一配置序列化入口，保持归因闭合；同时保存 method、release shadow 和最终 guardrail 三组权重。
16. `backend/app/schemas/decision.py`
   - 新增战略模型版本、`B/G/H/V` 版本、商品/债券风险来源、环境/家族/来源有效数量、三本杠杆账、constraint-release 和约束利用率字段。
17. `frontend/src/pages/ConfigPage.tsx`
   - 分开展示风险偏好与治理红线；问卷不能覆盖治理字段。
18. `frontend/src/pages/TracePage.tsx`
    - 展示真实债券风险、商品来源资本、环境贡献、方法原始权重、constraint-release、黄金战略/战术贡献、exposure/capital/liquidity 三本账和 cap 是否真正非绑定。

### 6.1 建议拆成十二个可独立回滚的提交

1. **Config compatibility**：只加可选嵌套配置、序列化测试和问卷 cap 修复，不改变默认权重。
2. **Constraint engine**：共享约束构造器、预检、债券/权益/现金边界和精度安全落库；仍由 legacy RP 提供目标。
3. **Data quality report**：先通过独立诊断端点或影子结果报告真实数据质量，不写入 legacy DecisionRecord、不 fail-closed、不改变权重。
4. **Bounded strategic model**：政策锚、标准化目标函数和压力协方差，通过 V5 feature flag 启用。
5. **Gold defensive sleeve**：universe 角色、3% 政策展开、1%—5% 边界、独立 TSMOM P 行和确定性测试；不改 BL 数学。
6. **Fixed-income risk**：DV01/CS01、HAC、曲线/信用/流动性情景和因子协方差，只生成诊断。
7. **Commodity-source schema**：energy/industrial_metals/ferrous_cycle/silver_hybrid/monetary_gold、独立情景和独立 TSMOM。
8. **Hierarchical risk-source schema**：`B/G/H`、版本化环境锚、环境/家族/来源有效数量和 taxonomy 冲突诊断。
9. **Macro sleeves**：按风险源构造 `V`，分别实现无杠杆等资本与杠杆等风险，启用 `macro_factor_balanced` 影子模型。
10. **Credit replication**：信用工具因子复制、预算回充、constraint-release shadow 和方法失败标记。
11. **Leverage ledger**：五重 `L*` 门槛、保证金/抵押品账和去杠杆瀑布，只做影子。
12. **Shadow comparison and UI**：并列展示 bounded、macro-factor 和 leverage shadow，不切默认。

禁止把上述十二项压成一次提交，否则出现权重变化时无法区分是序列化、债券风险、商品来源、环境预算、信用复制、杠杆账、约束还是战术观点导致。

引擎行为改变后同步更新：

- `docs/reference/AI资产配置投委会_五方法三层_AgentSKILL_V3.md` 或新建正式 V5；
- `docs/architecture.md`；
- `docs/HANDOFF.md`；
- `docs/CHANGELOG.md`；
- `docs/api_samples/*.json`。

## 7. 必须新增的测试

### 7.1 约束测试

- 非现金资产满足 `single_asset ≤ effective governance cap`。
- 中国债券桶不超过 `cn_bond_cap`。
- 债券大类不超过 `bond_class_cap`。
- 权益大类不低于 `equity_class_floor`。
- 黄金权重位于 `gold_floor/gold_cap`，且黄金与其余商品之和仍满足商品大类边界。
- 现金不低于 `cash_hard_floor`。
- 不可行约束必须抛 `InfeasibleConstraintsError`。
- 性格问卷对单资产上限只能收紧，不能放宽。
- 求解结果经过修复与 6 位落库后仍满足全部约束。
- `optimal_inaccurate` 但后验校验失败时必须拒绝结果。
- 对当前 27 资产 universe，本文默认政策目标和约束必须通过结构预检与 CVXPY 可行性求解。
- 缺失或重复 `strategic_role=defensive_gold`、黄金目标超过商品目标、非黄金商品剩余容量不足时必须预检失败。

### 7.2 数据质量测试

- 连续零价格、连续零收益、缺失、重复列、未来数据、陈旧数据分别有明确失败路径。
- 中国/海外节假日错位不会因静默前值填充制造零波动。
- 期货连续合约换月异常在进入协方差前被识别。
- 美元黄金未转换为基础币种且没有独立 FX/抵押品账本时，不得报告基础币种组合收益。
- 债券缺少 duration/key-rate DV01/CS01 或情景版本时，`macro_factor_balanced` 必须类型化失败，禁止回退到价格低波动率。
- 黄金、能源、工业金属、黑色周期和白银混合任一来源标签缺失或冲突时，V5 必须类型化失败；WTI/Brent 增加第二载体不得增加来源数量。
- 对带正自相关的平滑债券 fixture，`D_HAC` 风险必须高于未修正样本残差风险。
- `Σ_stat`、`Σ_scenario` 和 `Σ_method` 必须分别对称、PSD 且可复算。
- 压力协方差必须对称、PSD、确定性可复现。
- legacy `fingerprint_v1` 保持固定 fixture 不变；修改历史消费窗口中的任意一个价格值都会改变 V5 `fingerprint_v2`、V5 decision ID 和 V5 缓存键。

### 7.3 战略与归因测试

- `methodology_v5=None` 时默认配置 payload、配置摘要、默认 decision ID、固定 API fixture 和目标权重保持逐字节兼容。
- `methodology_v5` 非空时，其全部字段进入配置摘要，任一字段变化都会改变缓存键/decision ID。
- `bounded_risk_parity` 保存 raw RP、policy anchor、strategic projection 三段且闭合。
- `macro_factor_balanced` 保存 `B/G/H/V` 版本，四环境贡献可加总回战略权重，每项资产在 `G` 中恰有一个主风险源、每个来源在 `H` 中恰有一个家族。
- `unlevered_capital_balanced` 的四环境资本预算各为 25%，现金 5% fixture 中增长、duration、通胀保护、现金分别为 23.75%/47.50%/23.75%/5.00%；风险贡献只披露，不反向改变资本预算。
- `notional_risk_balanced` 才校验四环境风险贡献各为 25%，且缺少保证金/抵押品数据时不得产出可交易资金权重。
- 增加第二只完全相同的中国国债载体不会增加独立风险源数量，也不会获得一份新的 source allocation。
- 把 commodity 拆成更多同义标签不会提高家族先验；黄金观点只包含黄金，能源/工业金属/黑色/白银观点均不包含黄金。
- 信用工具在完成因子复制前战略权重为 0；完成后其全部资本/风险按复制系数回充既有增长/久期预算，复制残差只可使用显式主动风险限额。
- 同一环境内增加同义来源或第二载体不得改变该环境总资本；环境内 tie-breaker 不得跨环境搬运资本。
- constraint-release shadow 解除集中度边界后不得改变其他数据、风险模型或战术观点。
- 黄金政策中枢能从商品桶确定性展开；黄金 TSMOM 只生成一条 P 行，普通商品 P 行不再包含黄金。
- 固定截至 2023-12-29 的 point-in-time fixture 应复算 `score_gold≈0.883`，并证明修改任意 2024 年价格不会改变 2024-01-01 决策。
- 同一 fixture 应复算股票战略 23.75%/战术约 23.66%、中国债战略 23.75%/战术约 23.15%、黄金战略 4.75%/战术约 6.07%，以及战术组合 2024 年年化收益约 6.70%、实现波动率约 5.41%。
- 旧 V5.0 fixture 的股票约 4.04%、中国债约 59.39% 必须标记 `rejected_double_low_vol_bias`；修改 2024 年价格不得改变两版在 2024-01-01 的目标权重。
- 当前单一海外久期和两只中国久期载体无法承接方法目标且满足 10% 单载体上限时，必须抛 `InsufficientCarrierCapacityError`，不得静默放宽 cap。
- `leverage_mode=disabled` 时 exposure 与 capital 语义保持无杠杆；启用但缺少任一期货保证金/抵押品字段时抛 `InsufficientLeverageDataError`。
- `L*` 必须等于五重门槛最小值；初始保证金上调、变动保证金冲击或 collateral haircut 加大只能降低、不能提高 `L*`。
- exposure/capital/liquidity 三本账分别闭合，压力追加保证金覆盖不足必须触发确定性去杠杆顺序。
- 战术桶偏离和总偏离均不超过配置。
- 最终 `prior + views + guardrail = target` 继续在 1e-6 内闭合。
- 同一输入跨 direct/cached/API 三条路径得到完全相同结果。

### 7.4 Walk-forward 门禁

不能只看年化收益。至少比较：

- 最大单资产、最大桶、最大大类权重；
- 权益处于下限、债券处于上限的月份比例；
- 事前/事后波动率与波动预算利用率；
- 最大回撤、最差月、压力窗口损失；
- 换手和交易成本；
- 参数微扰后的桶权重 L1 变化；
- 相对旧模型的环境暴露集中度。
- `N_eff_environment/family/source`、环境资本/风险预算误差、信用复制残差、方法权重到风控权重的投影距离；
- 中国债约束释放变化、上限贴边频率，以及 `methodology_concentration_failure` 次数；
- 黄金战略/战术权重、黄金对组合风险和压力窗口损失的边际贡献；不得只比较加入黄金后的历史收益。

新模型只有在集中度显著改善、压力风险没有恶化、换手可控且确定性测试通过后，才允许成为默认值。历史收益更高不是必要条件，也不是充分条件。

### 7.5 建议测试文件

```text
tests/backend/test_v4_config_compat.py
tests/backend/test_v4_constraint_feasibility.py
tests/backend/test_v4_solution_rounding.py
tests/backend/test_data_quality_real_inputs.py
tests/backend/test_stress_covariance.py
tests/backend/test_bounded_risk_parity.py
tests/backend/test_gold_defensive_sleeve.py
tests/backend/test_fixed_income_factor_risk.py
tests/backend/test_risk_source_mapping.py
tests/backend/test_commodity_source_mapping.py
tests/backend/test_commodity_source_tsmom.py
tests/backend/test_macro_factor_balance.py
tests/backend/test_capital_diversification.py
tests/backend/test_leverage_limit_stack.py
tests/backend/test_margin_liquidity_ledger.py
tests/backend/test_constraint_release_shadow.py
tests/backend/test_v4_walk_forward.py
```

### 7.6 每个提交的验证命令

```bash
# 快速定向测试
cd backend
pytest -q ../tests/backend/test_v4_config_compat.py \
  ../tests/backend/test_v4_constraint_feasibility.py \
  ../tests/backend/test_v4_solution_rounding.py

# 后端完整回归
cd ..
make test

# 前端类型与构建；只有修改前端时必跑
make build

# 修改交互或展示后必跑
make e2e

# 补丁卫生
git diff --check
git status --short
```

实现新测试文件之前，命令中不存在的文件应从定向列表暂时移除；完整 `make test` 始终必须通过。

## 8. 迁移与回滚

### 8.1 发布顺序

1. 合并配置兼容层，确认 `methodology_v5=None` 的历史摘要和 fixture 完全不变。
2. 先发布独立数据质量报告，不改变权重、不写 legacy DecisionRecord、不 fail-closed。
3. 发布共享约束引擎；legacy 默认路径仍使用原配置，V5 路径才启用新增边界。
4. 启用 `bounded_risk_parity` 影子计算；影子失败不得影响主决策，只记录类型化错误。
5. 完成 walk-forward 与至少一个完整再平衡周期的真实数据并行观察后，由人工审批切换默认配置为非空 V5。
6. 补齐 DV01/CS01、风险源元数据和情景风险后，上线 `macro_factor_balanced` 影子模型；不得与 bounded 同时切默认。
7. constraint-release 指标和来源归因连续通过后，才允许人工审批把 `strategic_model` 从 bounded 切到 macro-factor。
8. macro-factor 无杠杆模型成为默认并稳定运行后，才按 `1.00x → 1.15x → 1.30x → 1.50x` 独立审批杠杆；不得在同一次发布同时切战略模型与开启杠杆。

影子结果必须使用独立 `decision_id`/缓存命名空间，不得覆盖 legacy DecisionRecord，也不得进入实际日更、周报、结果账本或调仓提示。

### 8.2 回滚条件

出现以下任一情况立即把 `methodology_v5` 设回 `None`：

- 约束集频繁不可行；
- 数据质量门禁造成核心资产大面积不可用且无明确原因；
- 权重闭合或归因闭合失败；
- 同输入无法产生相同结果；
- 实际换手显著超过配置；
- 压力窗口损失显著恶化。
- `N_eff_environment/family/source` 持续低于门槛、集中度边界频繁贴边，或 constraint-release 证明结果主要由 cap 生成。
- 保证金/抵押品任一数据陈旧，压力追加保证金覆盖不足，或 exposure/capital/liquidity 任一账本不闭合。

旧 DecisionRecord 永远按其记录的模型版本重放，不使用当前默认模型重算。

### 8.3 切换默认值前的书面确认

负责人必须确认：

- 投资授权接受本文政策区间；
- 对权益下限和债券上限造成的风险变化知情；
- 真实数据质量报告连续通过；
- 影子模型没有不可解释的边界常驻；
- 中国债、总债券和单资产 cap 的 release delta 与贴边频率通过第 5.7 节门禁；
- DV01/CS01、`B/G/H/V`、情景矩阵和资本有效来源数量能够在 Trace 页面复算；
- 商品五来源和黄金独立观点能够逐项复算；开启杠杆时，五重 `L*` 门槛、三本账和去杠杆瀑布已通过书面授权；
- 压力协方差、政策锚和硬约束的归因能够在 Trace 页面复算；
- 回滚只需把 `methodology_v5` 设回 `None`，不需要迁移或删除历史记录。

## 9. 给实现 Agent 的执行指令

按以下顺序工作，不要一次性实现全部 V5：

1. 先提交 Phase A 的配置契约、硬约束和测试。
2. 不改 Black-Litterman 的 Q/Ω、联合求解和归因数学；黄金只按第 4.7 节增加一条确定性 P 行，并从普通商品 P 行排除。
3. 不删除 legacy Risk Parity；所有新行为置于 feature flag 后。
4. 性格问卷不得再提高单资产治理上限。
5. 所有新约束必须同时进入战略投影和最终投影。
6. 新增数据质量诊断时先只报告，再单独提交 fail-closed 行为。
7. 不得保留求解后的无条件归一化或无约束最大余数修复。
8. 每个提交都运行后端测试、API 测试和适用的 walk-forward 稳定性比较。
9. 若投资授权参数不明确，只允许在显式 V5 Demo/影子配置中使用本文候选值；生产默认仍保持 legacy，参数不得表述为普适最优值。
10. 不得把 Phase A 的政策锚传入 `macro_factor_balanced`；Phase B 的中国债资本权重只能来自版本化环境预算、真实风险和来源内载体选择。
11. 若真实 DV01/CS01 和曲线历史尚未接入，停止在 Phase B 影子失败状态，不得用价格协方差补洞。
12. 商品必须按 V5 五来源生成独立战略归因与 TSMOM 观点；不得重新聚合成一个商品均值后进入 BL。
13. 杠杆模块必须最后实施；若任一来源缺少可执行载体、保证金或抵押品数据，保持 `leverage_mode="disabled"`。
14. 信用债不得作为独立环境锚；未完成因子复制和预算回充时战略权重必须为 0，不得因平滑波动获得额外预算。

Phase A 最小完成定义：

```text
非现金单资产 ≤ 10%
中国债券 ≤ 40%
债券大类 ≤ 60%
权益大类 ≥ 20%
现金 ≥ 5%
黄金战略/最终权重位于 1%—5%，且商品大类总权重仍满足 5%—20%
问卷不能放宽上述治理红线
战术单桶相对战略底仓偏离 ≤ 5pp
目标相对战略底仓的理论单边偏离 ≤ 15%
methodology_v5=None 时历史默认 payload/ID/权重不变
求解、修复、6 位落库后三次约束校验均通过
全部闭合、确定性、不可行约束和回测测试通过
```

Phase B 方法完成定义：

```text
债券风险由 B F B' + D_HAC 与版本化情景协方差共同生成
每项资产具有多重因子暴露 B 和唯一主风险源 G
每个来源具有唯一风险家族 H；黄金、能源、工业金属、黑色周期、白银混合分别归因
同类中国债载体不会增加独立风险源数量
四环境 sleeve 在风险源层构造并保存可复算贡献
无杠杆模式四环境等资本；杠杆模式才四环境等风险
信用工具只作锚来源复制或主动 spread overlay，全部预算回充可复算
环境内新增同义标签/载体不会改变环境总预算
N_eff_environment=4、N_eff_family≥3、N_eff_source≥6，且环境资本/风险归因可复算
macro_factor_balanced 不读取 cn_bond=30% 政策锚
constraint-release 后中国债变化 ≤ 2pp
风控投影单边距离 ≤ 5%，集中度边界 24 月贴边频率 ≤ 10%
未满足上述条件时 methodology_concentration_failure=true，禁止切默认
```

杠杆完成定义：

```text
L* = min(L_vol, L_gross, L_IM, L_liquidity, L_stress, instrument_limit)
exposure/capital/liquidity 三本账分别闭合
保证金和 collateral 数据 point-in-time、可重放
压力追加保证金覆盖倍数 ≥ 配置，任何压力恶化只会降低 L*
先完成 1.00x shadow，再逐级审批，最高不超过批准的 gross_exposure_cap
```

## 10. 交付前检查表

交付这份规格或后续实现补丁前逐项确认：

- [ ] `methodology_v5=None` 是唯一且可测试的 legacy 路径。
- [ ] 所有 V5 默认值都在嵌套对象内，没有污染旧配置 payload。
- [ ] 政策桶目标加总为 1，并能在当前 universe 下投影为可行资产权重。
- [ ] `macro_factor_balanced` 不读取 fallback policy 的中国债 30% 中枢。
- [ ] 债券 DV01/CS01、HAC 修正和曲线/信用/流动性情景均有版本与输入血缘。
- [ ] `B/G/H/V` 可复算，同类债券不会因为资产 ID 数量增加而取得更多风险预算。
- [ ] 黄金、能源、工业金属、黑色周期和白银混合来源完全分开；拆分标签不会凭空增加家族预算。
- [ ] `N_eff_environment/family/source`、环境资本/风险预算误差和信用复制残差均进入 DecisionRecord。
- [ ] constraint-release shadow 证明中国债结果不是由 cap 生成。
- [ ] 黄金角色唯一，3% 政策中枢从商品桶内扣除，普通商品剩余目标仍可行。
- [ ] 共享约束构造器同时服务战略和最终投影。
- [ ] V5 不会通过问卷、个性画像或风险金额配置放宽治理上限。
- [ ] 协方差矩阵经过真实 PSD 检查，而不是只用 `psd_wrap` 声明。
- [ ] 求解后没有无条件归一化；落库舍入不会造成二次越界。
- [ ] `max_total_tactical_deviation` 没有被错误表述为实际成交换手。
- [ ] 黄金 TSMOM 与普通商品 TSMOM 没有重复使用黄金分数，2024 年事后价格没有进入 2024-01-01 fixture。
- [ ] 无杠杆模式严格按四环境等资本，杠杆模式才按四环境等风险；两种口径没有混报。
- [ ] 信用债未取得独立环境预算，信用载体的资本和风险已按复制系数回充既有锚来源。
- [ ] 期货的名义敞口、资金占用和 DV01 没有混用。
- [ ] 开启杠杆时五重门槛取最小值，三本账闭合，保证金上调和 collateral haircut 压力已覆盖。
- [ ] 影子模型失败不会阻断 legacy 主决策或污染结果账本。
- [ ] Phase B 的 `V`、无杠杆 `Va_capital` 和杠杆 `V'ΣV` 等风险解均可复算，不靠人工合并重叠资产。
- [ ] 文档、固定 API 样例、CHANGELOG 和测试名同步更新。
