# 架构与运行说明

## 一句话

五方法三层：Risk Parity 唯一战略底仓 → Time Series Momentum / Merrill Lynch
Investment Clock / Equity Risk Premium 三种战术观点 → Black-Litterman Model
贝叶斯融合 → 风控投影 → 不可变 Decision Record；九个前端模块消费同一份结果。

## 运行

```bash
make install   # backend: uv sync；frontend: npm install
make data      # 重新生成确定性 Demo 数据（可选，仓库已含生成结果）
make dev       # 后端 8000 + 前端 5173
# 打开 http://localhost:5173
make test      # 后端完整验收测试
make e2e       # Playwright 交互测试（自动拉起前后端）
make build     # 构建 frontend/dist（backend 同端口托管，单进程部署）
```

## 端到端计算链路

```
data/demo（合成行情 / 宏观(point-in-time 发布日) / ERP 输入）
  → MarketSlice as-of 切片 + sha256 输入指纹        market_data.py
  → 协方差（对数收益 + 线性收缩 + 年化）             covariance.py
  → Risk Parity 战略底仓（桶内逆波动率 + 四大类
    风险预算 ERC + 约束式投影）                     risk_parity.py
  → TSMOM / Clock / ERP 战术信号（TracedSignal，
    无效资产显式 abstain）                          signals.py
  → 观点标准化：P 腿归一、Q = P·π + 信号倾斜、
    Ω = (1-c)/c · 3τ·PΣPᵀ（确定性映射）             views.py
  → Black-Litterman：π = δΣw_RP，μ_BL 后验，
    He-Litterman λ，方向纪律和倾斜上限一起求解      black_litterman.py
  → 风控投影：min ‖w−w_uncon‖_{Σ+εI} s.t. 约束集
    （long-only/单资产/桶/大类/债券底仓/现金下限/
    波动预算）                                      guardrails.py (CVXPY)
  → 27 明细资产 → 7 桶 → 5 大类（严格闭合）
  → 归因：prior + Σ观点段 + 风控段 = target          pipeline.py
  → 桶立场：target − Risk Parity prior 映射为五档      stance.py
  → 不可变 DecisionRecord（JSON 落库，输入指纹幂等）  services/store.py
```

**确定性承诺**：所有数字由代码计算；数据、配置和引擎版本都相同，结果就相同。
两层标识分工不同：

- `decision_id` 由日期、情景、输入指纹和配置摘要拼成，用来找到一份决策。输入指纹
  只取日期、行数和各数据集的最后一行，所以历史中间某天被修订时，编号不会变。
- `basis` 是引擎版本加每个输入的 `content_hash`（该数据集 as-of 前全部内容的摘要，价格面板
  连同每项资产的归类），用来判断一份结果还算不算数。编号相同而 `basis` 不同，旧记录另存
  留档，返回重算的结果；计算时缺过输入的记录，打开时一律重算。

配置默认值也经 Pydantic 类型校验，避免直跑/缓存路径因 int/float 表示差异产生不同
指纹。默认关闭 LLM 时有效配置 payload 与历史字节完全相同；启用时
provider/model/temperature 及重试、超时、固定 endpoint 版本进入配置指纹，但 API key
永不进入。LLM 不直接生成任何权重、收益率或 Ω 数字（Demo 中 `llm_used: false`）。

**时点口径**：`asof` 是数据日。决策用到这一天各市场的收盘价，并按同一个收盘价成交，
宏观数据按发布日过滤，发布当天可见。`asof` 落在休市日时（宏观数据常在周末公布），按下一个
交易日的收盘成交。Demo 面板把各市场同一日期的收盘当作同时发生；真实市场里美股收盘比 A 股
晚十三四个小时，接实盘行情时，A 股仓位只能用前一日的美股收盘。

### 记录的构造纪律（非教科书部分，全部落库可审计）

1. **约束式 Risk Parity**：底仓构建时即满足单资产/桶上限，否则超低波动资产
   （1-3 年国债）会吸走远超上限的权重，迫使风控层每次对底仓做大手术。
2. **Q 锚定 π**：绝对观点 Q = P·π + 信号倾斜。不锚定时“看多但 Q 低于均衡收益”
   的观点在贝叶斯融合中实际是看空。
3. **方向纪律**：别的观点已经把后验收益推过某条观点自己的目标时，它的 λ 会反号；此时取 0
   记“未采纳”，不让观点反向出现在归因里。
4. **倾斜上限**：低波动腿的 λ 天然放大，每条观点最多 ±max_view_tilt（默认 5pp）。它和方向纪律
   与融合写在同一个目标函数里一起求解，不是解完再截断：各条 λ 互相抵消，截掉一条却留下抵消
   它的那几条，桶的后验会与 BL 的判断相反，提高置信度也可能削弱观点自己。一起解的结果等于把
   碰到上限的观点调低置信度、把未采纳的拿掉之后的教科书 BL（与 Idzorek 用倾斜反推置信度同理）。
   上限本身仍会改变结论：月度回测 378 个桶里，后验的偏离方向与不设限时相反的有 53 个（逐条截断是 86 个）。
5. **预算中性归因**：c_k = λ_k(P_k − ΣP_k·w_prior)，每条观点贡献预算中性，
   prior + Σc_k 严格加总为 1。
6. **风控段入账**：投影产生的裁剪量作为归因的 `guardrail` 段，闭合不被破坏。
7. **五档立场单一口径**：以落库精度的 `target − Risk Parity prior` 为唯一
   输入，在 ±0.4pp / ±2pp 处映射为显著超配/超配/中性/低配/显著低配；
   权重先按落库十进制值相减，边界值进入外档。映射只定义在 `stance.py`，
   周报、L3 与结果账本只消费
   `DecisionRecord.bucket_stances`；旧记录缺字段时由同一函数确定性补算。

### 与规格的差异

规格指 `docs/reference/` 里的 V3 与前端交接说明。下面几处代码有意或暂时不同，改引擎前先看：

| 规格 | 现在的代码 | 影响 |
|---|---|---|
| 协方差用非线性收缩加随机矩阵去噪（7.3） | 向对角阵线性收缩，强度默认 20%、可调 | 504 日窗口、26 个资产，样本噪声不大；资产变多时要换 |
| 过去 12 个月收益的正负定方向（第三节） | 12-1 动量除以 60 日波动率，桶内取平均，绝对值不到 0.25 就弃权 | 跳过最近一个月，横盘时不发言 |
| 动量看超额收益（第三节信号示例） | 用总收益，没有减现金收益 | 短债的票息会被当成趋势：月度回测里中国债券有 53 期发言，减去现金收益后 12 期该弃权、4 期该反向。面板里期货价格本来就是超额收益，要先分清工具类型才能减 |
| 时钟对外汇有弱信号（第三节） | 时钟不对外汇和外国股票发言 | 这两类只由动量给观点 |
| 时钟在债、股、商品、现金之间轮动（第一、三节） | 没有现金观点；滞胀期看多商品、看空中国股债 | 现金波动率为零，写成观点会变成硬约束；防御靠现金下限和低配股债 |
| 象限判断由大模型读新闻得出（第四节） | 由 PMI、CPI 按固定公式算出 | 不读新闻，结果可复现 |
| 四类资产风险贡献相等（第一、三节） | 投影前相等，再满足单资产 10% 等上限 | 落库底仓的风险占比变成股 23%、债 24%、商品 21%、外汇 32%（54 期中位数） |
| 时钟观点以 50% 概率为中性（前端交接示例） | 以四象限均匀概率 25% 为中性 | 胜出象限的概率会低于 50%（月度回测 54 期里有 4 期），用 50% 会让观点反向 |
| Ω ∝ (1−c)·PΣPᵀ（第三节），另一处写 (1−c)/c·3τ·PΣPᵀ（5.2） | 用后者 | 置信度越低，观点越接近不起作用；用前者，零置信度的观点仍会推动权重 |
| 融合后再做均值方差或风险预算优化（第四节） | 直接用 He-Litterman 的 λ 合成权重；绝对观点所需资金按底仓比例由全部资产分摊 | 去掉分摊和观点的两条界限，就是无约束均值方差解 `(δΣ)⁻¹μ_BL`，但它的权重合计不为 1；分摊之后恒为 1，每条观点的贡献可加总。月度回测每一期都有观点碰到界限 |
| 按资产类别归因（5.2） | 按 7 个桶归因 | 27 个资产只有先验和目标两列 |
| 信号的输入逐个标的列出（5.2 示例） | 整张行情面板算一个输入 | 血缘能指到数据集、日期和内容摘要，指不到单个标的 |
| 信号卡上显示强度（5.5） | 强度放在血缘抽屉里，卡片只写方向和置信度 | 卡片少一组数字；强度与观点倾斜同一口径 |
| 记录审批人（5.1、5.2） | 固定写 `pending` | 没有审批流程 |
| 数据更新、信号、决策都写进事件日志（5.4） | 每次决策一份 JSON，最多留 1000 份 | 被清理的决策按编号从数据文件重放；数据修订只能从内容摘要看出，没有逐条记录 |
| 风控闸门含杠杆、换手、回撤（第四节） | 仓位与波动率上限；只做多、权重和为 1，因此没有杠杆 | 换手和回撤只统计不拦截，`max_drawdown_tolerance` 只落库 |
| 动量层波动率目标化、极端行情切换 CVaR、拥挤度监测、状态切换探测、跳变过滤、分批执行、权重置信区间（7.3） | 没有 | 目标波动率是上限，不会加杠杆去凑；调仓日固定，可预测 |
| 数据源断路器、运行时监控、熔断开关（7.4） | 没有；单个方法的输入缺失时只让它弃权 | 接实时行情之前要补 |
| 回测门禁 DSR、PBO、CPCV（7.4） | 只有逐月滚动回测和自然年分折 | 命中率接近 50%，不能当作有效性证据 |
| 时点写到 09:30（前端交接） | 只写日期 | 用了当天收盘价，写成开盘时刻等于自称提前知道 |

## 目录

```
backend/app/domain    信号、BL、优化、风控、回测、日更、利差台
backend/app/api       FastAPI 端点
backend/app/cli.py    Typer 直调命令行（run/backtest/trace/report）
backend/app/llm       固定 provider 注册表 / 惰性 transport / 内容寻址 trace
backend/app/schemas   Pydantic 数据契约（TracedSignal/View/DecisionRecord/Config）
backend/app/services  DecisionRecord 存储 / 按编号重放 / bundle 组装 / 结果账本 / 决策纪要 / 周报
Dockerfile/compose     Node 构建 + Python/uv 非 root 单服务及运行卷
data/demo             Demo 输入与情景（+ legacy/ 旧页迁移 fixture）
data/runs             运行期决策记录与派生缓存（gitignore，可重算）
frontend/src/pages    9 个模块页面（TracePage 为旗舰）
tests/backend         后端验收测试，一个文件守一道防线
frontend/e2e          Playwright 交互、版面与对比度测试
scripts               Demo 数据生成器 / 旧页数据抽取器 / 接口样例导出
docs                  本文档、数据迁移说明、API 样例
```

## API

交互式文档：后端启动后访问 `http://localhost:8000/docs`。
真实响应样例：`docs/api_samples/*.json`，由 `scripts/export_api_samples.py` 导出，
`test_api_samples.py` 核对样例与当前接口一致。

| 端点 | 用途 |
|---|---|
| POST /api/decisions/run | 执行完整链路，落 DecisionRecord，返回 DecisionTraceBundle |
| GET /api/decisions[/{id}[/record]] | 决策索引 / bundle / 原始记录 |
| GET /api/decisions/{id}/report | 从不可变记录导出确定性 Markdown 决策纪要 |
| GET /api/outcomes | 默认配置逐期回测的命中率与 α，截至 `scenario_id` 的 as-of；`backfill=true` 先回填 |
| GET /api/overview · /api/cockpit | 总览 / 驾驶舱（与溯源同数据源） |
| POST /api/backtest/run | walk-forward 回测（按配置指纹缓存），只认 `config` |
| GET /api/daily | 日更模拟（免交易带） |
| GET /api/weekly-report | 周度纪要（结构化 + Markdown） |
| GET /api/spread-desk | 利差台 + 风控官（独立叠加账本） |
| GET /api/scenarios/compare | 双情景 as-of 重算对比 |
| GET /api/meta · /api/config/defaults · /api/health | 元数据 |

请求里不认识的字段不会报错，但会列在响应的 `ignored_fields` 里，免得写错名字的参数
看起来像生效了。

决策纪要由 `services/report.py` 只读 `DecisionRecord` 与静态资产宇宙生成，不重查
行情、不重跑引擎、不写文件。报告顺序固定为摘要 → 5 大类/7 桶/27 资产三层
权重 → 逐观点 P/Q/置信度与归因 → 风控与闭合 → 完整血缘索引，相同记录输出
逐字节一致。桶/大类中文名由 `domain/labels.py` 单一定义。

## CLI

`invest` 由 `backend/pyproject.toml` 注册到 `app.cli:app`。`run` 与 API 使用同一
pipeline、原子存储与结果账本生命周期，`backtest` 直调 walk-forward
回测；两者都不通过 HTTP。`trace` 按桶归因 → 观点 → 信号 → 输入哈希下钻，
`report` 原样复用确定性 Markdown 纪要，两者都先读已落库的不可变
`DecisionRecord`。没有落库的编号由 `services/replay.py` 重放：先核对编号与当前
数据、参数一致，再重跑引擎原样算回；核对不上就报错，不拿别的结果顶替。自定义回测的
参数按编号里的摘要另存为 `config_<摘要>.json`（最多 100 份），列出的编号因此点得开。
落库之后数据或引擎变过的记录，按编号打开时同样重算，与其他页面保持一套数字。

## 容器化

`Dockerfile` 保留引擎的仓库相对路径契约：`/app/backend/app` 向上回到
`/app`，同根读取 `data/demo`、`frontend/dist`，仅向 `data/runs` 写入。
前端由 Node 22 阶段构建，运行阶段为 Python 3.12 slim + 官方固定版本 uv；
项目保持 editable 源码安装，避免 `__file__` 落到 site-packages 后破坏上述路径。

运行用户固定 UID/GID 10001，根文件系统只读，`data/runs` 预建为可写目录并
由 Compose 本地命名卷持久化（不挂载整个 `data`，防止遮住 Demo 输入）。健康
检查同时验证 `/api/health`、Demo manifest 可读与运行卷可写。构建参数
`APP_REVISION` 经格式校验后进入 `code_version`，即使构建上下文排除 `.git`
也保留提交血缘。

前端生产托管的 SPA fallback 仅适用于 GET/HEAD、非 `/api/`、无扩展名路由；
缺失静态资源与未知 API 仍返回 404，不会被 `index.html` 伪装成成功。

## Demo 数据

`scripts/generate_demo_data.py` 固定种子生成 2020-01 ~ 2026-07 的 27 资产
日频总回报面板，内置 8 段宏观 regime（新冠崩盘→再通胀→扩张→滞胀→衰退触底→
复苏→过热→复苏确认），月频 PMI/CPI 带发布日（point-in-time），三个 Demo 情景
在不同 as-of 产生方向不同的真实信号。合成数据仅用于演示，非任何真实行情。

新闻时间边界独立定义在 `domain/news.py::news_asof_filter()`，暂不接入
MarketSlice、决策指纹或权重链。带有效 `publish_ts` 的文章只有在
`publish_ts <= asof` 时可见；无时间文章在回测中 fail-closed 剔除，live 模式
才原样保留；非空但非法的时间戳响亮失败，未来调用方必须降级为 abstain。
过滤保持输入顺序与重复项，返回深拷贝，不读取当前时间。带 offset 的时间统一
转 UTC；naive/date-only 按固定 UTC+8 的当日 00:00 解释，不依赖宿主机时区。

`data/demo/legacy/news_library.json` 的 195 条展示资讯只有日期，因此保留
`published` 并补 `23:59:59Z` 的保守日末 `publish_ts` 代理；该策略不代表真实
发布时间，并写入 fixture 元数据。接真实新闻/LLM 前的固定顺序必须是
`news_asof_filter → 编号上下文 → 结构化象限契约`，过滤前文本不得进入 prompt。

## LLM 客户端瘦身基建（Phase 3 前置）

`backend/app/llm/` 只保留一套 OpenAI-compatible Chat Completions transport，
provider 注册表是不可变的三项：`openai_compatible`、`deepseek`、`ollama`。
三者 endpoint 固定，不开放请求级 `base_url`，避免第四类隐式 provider 与 SSRF；
云端 key 只从约定环境变量读取，本地 Ollama 使用其官方兼容层要求但会忽略的占位
key。默认 `uv sync` 不安装 OpenAI SDK，只有 `uv sync --extra llm` 才安装；SDK
在 build client 时惰性导入，`max_retries` 和有界 timeout 原样透传，外层不重试。

共同兼容面选择 `response_format={"type":"json_object"}`，client 不暗加 system
prompt；JSON 内容随后必须通过调用方给定的 Pydantic schema。这个取舍低于 OpenAI
专属 JSON Schema 的服务端严格度，但同时覆盖 DeepSeek/Ollama 明确承诺的 JSON
mode；空内容、截断、自由文本、非法 JSON 或 schema 不符均抛类型化错误，统一进入
既有 abstain 边界。参考：[OpenAI Chat Completions JSON mode](https://platform.openai.com/docs/api-reference/chat)、
[DeepSeek JSON Output](https://api-docs.deepseek.com/guides/json_mode/)、
[Ollama OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility)。

可信 `LLMRuntimeConfig` 不属于公开 `AllocationConfig`，防止匿名 API 请求借服务器
密钥触发计费；只有 provider/model/temperature/max_retries/timeout 与 ProviderSpec
版本合并进 effective config。关闭时不增加任何字段，保留旧配置 hash、默认
decision_id 与旧记录 JSON 形状；启用时使用更长配置摘要降低模型字符串碰撞面。

每个逻辑调用的 `trace_id` 由 provider/spec/model/temperature/retry/timeout、调用键、
prompt SHA、response schema SHA 与允许引用集合共同做 canonical SHA-256，禁止 UUID
和墙钟进入 ID。`data/runs/llm_traces/` 使用 0700 目录、0600 文件、同目录完整 UUID
临时名 + `os.replace`；同 trace 跨线程/进程锁住“读缓存 → 调用 → 写入”，首次结果
胜出，后续直接重放。trace 仅保存脱敏 prompt 与已验证结构化输出，不保存 SDK 原始
自由文本、隐藏推理或密钥；同 ID 不同输出响亮报碰撞，损坏文件不覆盖。

本阶段仍不从 pipeline 发起任何 LLM 网络请求，DecisionRecord 的 `llm_traces` 继续
为空。下一项接入真实象限时必须复用 trace cache，并把所选 trace/output SHA 纳入
决策输入血缘；否则空缓存机器上的首次非确定响应仍可能与既有 decision_id 冲突。


## 借鉴 TradingAgents 的工程与产品补强（2026-07）

对照 [TauricResearch/TradingAgents](https://github.com/tauricresearch/tradingagents)
（arXiv:2412.20138）做了差距分析后引入 8 项改进。其多 agent 自由辩论/反思记忆
是 V3 第七节点名的 Prompt Infection 攻击面，刻意不搬；引入的是其工程纪律的
确定性版本：

1. **决策-结果闭环账本**（`services/outcomes.py`，`GET /api/outcomes`）：
   pending→resolved 生命周期；到期用 point-in-time 价格解算实现收益、
   vs 等权/60·40 α、逐观点方向命中（P 加权超额收益方向 vs 观点倾斜方向）、
   五档桶立场方向命中（中性不计分）与象限命中；回测各期一键回填（当前 54 期）。
   账本读-改-原子替换全段由线程锁 + Unix 文件锁串行化，防止并发不同决策
   相互覆盖。接口只统计默认配置的逐期回测，访客自己跑的决策照常入账但不进命中率；
   历史情景只看得到当时已经到期的结果。行情修订后，解算过的条目按新价格重算。
   α 未扣交易成本，扣过成本的收益看回测。对应 V3 7.4 outcomes analysis。
2. **委员会正反检验**（`services/committee.py`，bundle.committee_review）：
   TradingAgents 辩论形态的去 LLM 化——质疑/回应论据全部由规则从
   DecisionRecord 抽取（触及上限/未采纳/方向冲突/风控触发/输入降级），
   每条可回跳血缘，裁决由计分规则给出。论据池同时派生固定顺序的激进/保守/
   中性三视角：激进只读 `portfolio_vol / target_vol`；保守复用
   `guardrails.asset_caps()` 并和中国股票桶、权益大类上限一起找最小绝对余量；
   中性以 `0.5 × Σ|target − Risk Parity prior|` 作为理论单边换手代理，并用
   `0.5 × Σ|bucket target − bucket prior|` 量化桶级可解释比例；两个代理都只由
   落库的 6 位小数权重派生并落回 6 位精度，桶级 prior 取 `prior.w_strategic` 的
   桶聚合（而非全精度聚合后再舍入的 `attribution.prior`）。这样相同 6 位权重必得
   逐字节相同的派生值，避免优化器 1e-7 级硬件差异经近似相等两量的比值放大成
   1e-5、与只存 6 位的固定 fixture 精确相等时偶发不等（换手代理、桶级偏离、
   可解释比例、桶内残余全部按落库精度稳定）。记录没有漂移后当前持仓，因此该
   代理不得表述为实际成交。三视角只按硬边界与 1e-6 闭合容差分类，不另造经验
   阈值，不改裁决计分、权重、DecisionRecord 或 decision_id；前端只展示后端数值，
   三卡共用中性色。
3. **防前视双重断言**：load_slice 末尾对价格/宏观/ERP 三路数据硬断言
   不含未来（不信任上游预过滤）。
4. **类型化数据错误**：NoData/InsufficientHistory/PriceGap/Stale/ProviderNotConfigured
   异常树；API 统一回 400 并带上类型名。后两种留给接入真实行情时用，目前不会抛出。
5. **核心/可选数据分级**：价格（核心）缺失或中间有缺口，整次中止，不用前后的价格去补；
   战术信号（可选）要用的读数缺一个就显式弃权，`degraded_inputs` 入记录并在前端标注，
   没有观点时 BL 退回先验。
6. **LLM 结构化输出契约与可选客户端基建**（`schemas/llm.py`、
   `services/llm_views.py`、`llm/`）：
   象限枚举 + 置信度档位（数值由代码映射进 Ω）+ citations 防幻觉校验；
   任何失败降级为 abstain，绝不回退自由文本。默认路径零 LLM 依赖；可选 SDK
   只提供固定三 provider 的 JSON transport，本阶段不接决策链。
7. **测试盲区补强**：+31 项（输入变坏弃权、参数微扰有界、不可行约束
   响亮失败、回测口径不变量、存储容错、同形异义字对抗样本）。
8. **CI 门禁**（`.github/workflows/ci.yml`）：后端验收 / 前端构建+e2e /
   确定性承诺 CI 级断言（重跑数据生成器 diff、同 as-of 重放 decision_id 不变）。
