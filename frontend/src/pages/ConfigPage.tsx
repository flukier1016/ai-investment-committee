import { useMemo, useState } from 'react'
import type { CSSProperties, ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api'
import { CHOICES, LIMITS, saveConfig, savedConfig } from '../config'
import { useScenario } from '../scenario'
import { ScenarioPicker } from '../components/Layout'
import Conclusion from '../components/Conclusion'
import EngineTextNote from '../components/EngineTextNote'
import LoadError from '../components/LoadError'
import { CLASS_META, CLASS_ORDER, fmtAsof, fmtDecisionId, fmtPct, fmtPp, triggeredRules } from '../meta'
import { t, tf, usePrefs } from '../prefs'
import type { AllocationConfig, AssetOption, DecisionTraceBundle } from '../types'
import { useLoad } from '../useLoad'

// ---------- 本地类型（问卷 fixture 结构以 config_defaults 样例为准，兼容 map/array 两种形态） ----------

interface PQuestion {
  dim?: number
  q: string
  options: string[]
}

interface PType {
  type: string
  type_name: string
  target_vol: number
  max_drawdown: number
  single_asset_cap: number
  bond_floor: number
  rebalance: string
}

interface CapRow {
  asset: string
  wan: number
}

const REBALANCE_ZH: Record<string, string> = { weekly: '每周', monthly: '每月', quarterly: '每季度' }

// 16 型四个维度的字母对：每维两题（1-4 分），均值 ≤2.5 判前一字母，否则判后一字母
const DIM_LETTERS: [string, string][] = [
  ['A', 'D'],
  ['L', 'S'],
  ['T', 'C'],
  ['R', 'P'],
]

function normalizeTypes(raw: unknown): PType[] {
  if (Array.isArray(raw)) {
    return (raw as Record<string, unknown>[]).map((v) => ({
      type: String(v.type ?? ''),
      type_name: String(v.type_name ?? v.name ?? v.type ?? ''),
      target_vol: Number(v.target_vol),
      max_drawdown: Number(v.max_drawdown),
      single_asset_cap: Number(v.single_asset_cap),
      bond_floor: Number(v.bond_floor),
      rebalance: String(v.rebalance ?? 'monthly'),
    }))
  }
  if (raw && typeof raw === 'object') {
    return Object.entries(raw as Record<string, Record<string, unknown>>).map(([code, v]) => ({
      type: code,
      type_name: String(v.type_name ?? v.name ?? code),
      target_vol: Number(v.target_vol),
      max_drawdown: Number(v.max_drawdown),
      single_asset_cap: Number(v.single_asset_cap),
      bond_floor: Number(v.bond_floor),
      rebalance: String(v.rebalance ?? 'monthly'),
    }))
  }
  return []
}

function computeTypeCode(questions: PQuestion[], answers: (number | null)[]): string {
  const acc: Record<number, { sum: number; n: number }> = {}
  questions.forEach((q, i) => {
    const dim = q.dim ?? Math.floor(i / 2) + 1
    const a = answers[i]
    if (a === null || a === undefined) return
    const cur = acc[dim] ?? { sum: 0, n: 0 }
    acc[dim] = { sum: cur.sum + (a + 1), n: cur.n + 1 }
  })
  return [1, 2, 3, 4]
    .map((d) => {
      const pair = DIM_LETTERS[d - 1]
      const s = acc[d]
      if (!s || s.n === 0) return pair[0]
      return s.sum / s.n <= 2.5 ? pair[0] : pair[1]
    })
    .join('')
}

// ---------- 共用输入样式 ----------

const inputStyle: CSSProperties = {
  font: 'inherit',
  fontSize: 13,
  padding: '6px 10px',
  border: '1px solid var(--line-strong)',
  borderRadius: 8,
  background: 'var(--paper)',
  color: 'var(--ink)',
  width: '100%',
  boxSizing: 'border-box',
}

const btnStyle: CSSProperties = {
  font: 'inherit',
  fontSize: 13,
  fontWeight: 600,
  padding: '8px 16px',
  borderRadius: 8,
  border: '1px solid var(--line-strong)',
  background: 'var(--paper)',
  color: 'var(--ink)',
  cursor: 'pointer',
}

const primaryBtnStyle: CSSProperties = {
  ...btnStyle,
  background: 'var(--teal)',
  border: '1px solid var(--teal)',
  color: 'var(--on-fill)',
}

// 不可用时换成浅底灰字；整体半透明会让按钮文字看不清
const disabledBtnStyle: CSSProperties = { ...btnStyle, background: 'var(--surface-1)', color: 'var(--muted)', cursor: 'not-allowed' }

function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12.5, minWidth: 0 }}>
      <span style={{ color: 'var(--muted)', fontSize: 11.5 }}>{label}</span>
      {children}
      {hint && <span style={{ color: 'var(--muted)', fontSize: 11 }}>{hint}</span>}
    </label>
  )
}

/** 数字输入框。输入过程中不改写正在打的字（想打 252，会先经过低于下限的 2 和 25）：
 *  在范围内立即生效，离开输入框时才把越界的值拉回边界。 */
function NumberInput({ value, step, min, max = Infinity, label, onChange }: {
  value: number
  step?: number
  min: number
  max?: number
  /** 没有可见标签时给读屏用的名称 */
  label?: string
  onChange: (v: number) => void
}) {
  const [draft, setDraft] = useState<string | null>(null)
  const clamp = (n: number) => Math.min(Math.max(n, min), max)
  return (
    <input
      type="number"
      aria-label={label}
      style={inputStyle}
      value={draft ?? value}
      step={step} // 不写 min：浏览器按“min 加整数个步长”取值，504 加一步会变成 519
      onChange={(e) => {
        setDraft(e.target.value)
        const n = e.target.valueAsNumber
        if (!Number.isNaN(n) && clamp(n) === n) onChange(n)
      }}
      onBlur={(e) => {
        const n = e.target.valueAsNumber
        if (!Number.isNaN(n)) onChange(clamp(n))
        setDraft(null)
      }}
    />
  )
}

type NumericField = keyof typeof LIMITS

/** 一个数字参数。scale 是表单单位换算：百分比 100，万元 1/10000。 */
function NumField({ field, label, form, set, scale = 1, step, unit = '', hint, integer = false }: {
  field: NumericField
  label: string
  form: AllocationConfig
  set: (patch: Partial<AllocationConfig>) => void
  scale?: number
  step: number
  unit?: string
  hint?: string
  integer?: boolean
}) {
  const shown = (v: number) => Number((v * scale).toFixed(4))
  const [min, max] = LIMITS[field].map(shown)
  const range = `${tf('可填', 'Allowed')} ${min.toLocaleString('en-US')}${unit} ~ ${max.toLocaleString('en-US')}${unit}`
  return (
    <Field label={label} hint={hint ? `${range} · ${hint}` : range}>
      <NumberInput value={shown(form[field])} step={step} min={min} max={max}
        onChange={(v) => set({ [field]: Number(((integer ? Math.round(v) : v) / scale).toPrecision(12)) })} />
    </Field>
  )
}

function PctField({ label, step = 0.5, ...rest }: Omit<Parameters<typeof NumField>[0], 'scale' | 'unit' | 'step'> & { step?: number }) {
  return <NumField label={tf(`${label}（%）`, `${label} (%)`)} scale={100} step={step} unit="%" {...rest} />
}

const fieldGrid: CSSProperties = { display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(150px, 1fr))', gap: 10 }

// ---------- 页面 ----------

export default function ConfigPage() {
  usePrefs() // 订阅语言/主题切换
  const { data, error, loading, reload } = useLoad(api.configDefaults)
  const personality = data?.personality as { questionnaire?: PQuestion[]; all_types?: unknown } | undefined

  return (
    <>
      <div className="page-head">
        <div>
          <h2>{t('配置')}</h2>
          <p className="page-sub">{t('编辑账户、风险与执行参数，保存后重新执行完整决策计算链路')}</p>
        </div>
        <ScenarioPicker />
      </div>

      {loading && <div className="loading-block" role="status">{t('正在加载默认配置…')}</div>}
      {error && <LoadError error={error} reload={reload} />}
      {data && (
        <ConfigForm defaults={data.config} questions={personality?.questionnaire ?? []}
          types={normalizeTypes(personality?.all_types)} />
      )}
    </>
  )
}

const toRows = (caps: Record<string, number> = {}): CapRow[] =>
  Object.entries(caps).map(([asset, wan]) => ({ asset, wan }))

function ConfigForm({ defaults, questions, types }: { defaults: AllocationConfig; questions: PQuestion[]; types: PType[] }) {
  const { scenarioId, assets } = useScenario()
  const [form, setForm] = useState<AllocationConfig>(() => ({ ...defaults, ...savedConfig() }))
  const [capRows, setCapRows] = useState(() => toRows(form.risk_caps_wan))
  const [running, setRunning] = useState(false)
  const [runErr, setRunErr] = useState<Error | null>(null)
  const [result, setResult] = useState<{ bundle: DecisionTraceBundle; inputs: string } | null>(null)
  const [answers, setAnswers] = useState<(number | null)[]>(() => questions.map(() => null))
  const [myType, setMyType] = useState<PType | null>(null)

  const set = (patch: Partial<AllocationConfig>) => setForm((f) => ({ ...f, ...patch }))

  // 上限为 0 表示剔除该资产，也要带上
  const config = { ...form, risk_caps_wan: Object.fromEntries(capRows.map((r) => [r.asset, r.wan])) }
  const inputs = JSON.stringify([scenarioId, config])

  const onRun = async () => {
    setRunning(true)
    setRunErr(null)
    setResult(null)
    try {
      setResult({ bundle: await api.runDecision(scenarioId, config), inputs })
      // 只保存后端算得通的配置；和默认一样就不算自定义，别的页面不必再提示
      const custom = Object.entries(defaults).some(([field, value]) =>
        JSON.stringify(value) !== JSON.stringify(config[field as keyof AllocationConfig]))
      saveConfig(custom ? config : null)
    } catch (e) {
      setRunErr(e as Error)
    } finally {
      setRunning(false)
    }
  }

  const onReset = () => {
    setForm(defaults)
    setCapRows(toRows(defaults.risk_caps_wan))
    saveConfig(null)
    setResult(null)
    setRunErr(null)
  }

  const applyType = (type: PType) => set({
    target_vol: type.target_vol,
    max_drawdown_tolerance: type.max_drawdown,
    single_asset_cap: type.single_asset_cap,
    bond_floor: type.bond_floor,
    rebalance: type.rebalance,
  })

  return (
    <div className="page-grid">
      <div className="page-grid grid-3">
        <AccountCard form={form} set={set} />
        <ExecutionCard form={form} set={set} />
        <ModelCard form={form} set={set} />
      </div>

      <RiskCard form={form} set={set} />

      <CapsCard capRows={capRows} setCapRows={setCapRows} assets={assets} />

      <ActionCard running={running} onRun={onRun} onReset={onReset} runErr={runErr} />

      {result && result.inputs !== inputs && (
        <p className="demo-banner" role="status" style={{ margin: 0 }}>
          {tf('情景或参数在上次计算之后改过，要看新结果请再算一次。', 'The scenario or settings changed after the last run. Run it again to see the new result.')}
        </p>
      )}
      {/* 换了情景，上一个情景的结果就不再摆在这里 */}
      {result?.bundle.scenario_id === scenarioId && <ResultCard result={result.bundle} />}

      <QuizCard
        questions={questions}
        answers={answers}
        setAnswers={setAnswers}
        allAnswered={answers.length > 0 && answers.every((a) => a !== null)}
        onSubmit={() => setMyType(types.find((type) => type.type === computeTypeCode(questions, answers)) ?? null)}
        myType={myType}
        form={form}
        applyType={applyType}
      />

      <div className="demo-banner">
        {t('Demo 演示数据 · 非投资建议 · 问卷题目来自旧版静态页；点“应用到配置”会改目标波动、回撤容忍、单资产上限、债券底仓和调仓频率，不改变任何方法的话语权')}
      </div>
    </div>
  )
}

// ---------- 分组卡片 ----------

function AccountCard({ form, set }: { form: AllocationConfig; set: (p: Partial<AllocationConfig>) => void }) {
  return (
    <div className="app-card">
      <h3>{t('账户')}</h3>
      <div style={fieldGrid}>
        <NumField field="principal" label={t('本金（万元）')} form={form} set={set} scale={1 / 10_000} step={100}
          hint={tf(`现为 ${form.principal.toLocaleString('zh-CN')} 元`, `now ${form.principal.toLocaleString('en-US')} yuan`)} />
        <Field label={t('计价币种')} hint={t('只随决策存档，不做汇率换算')}>
          <select style={inputStyle} value={form.currency} onChange={(e) => set({ currency: e.target.value })}>
            {CHOICES.currency.map((c) => (
              <option key={c} value={c}>{c}</option>
            ))}
          </select>
        </Field>
      </div>
    </div>
  )
}

function ExecutionCard({ form, set }: { form: AllocationConfig; set: (p: Partial<AllocationConfig>) => void }) {
  return (
    <div className="app-card">
      <h3>{t('执行')}</h3>
      <div style={fieldGrid}>
        <Field label={t('调仓频率')}>
          <select style={inputStyle} value={form.rebalance} onChange={(e) => set({ rebalance: e.target.value })}>
            <option value="weekly">{t('每周')}</option>
            <option value="monthly">{t('每月')}</option>
            <option value="quarterly">{t('每季度')}</option>
          </select>
        </Field>
        <PctField field="no_trade_band" label={t('免交易带')} form={form} set={set} step={0.1} hint={t('只随决策存档；日更模拟固定用默认值，回测按固定周期调仓')} />
        <NumField field="cost_bps_per_side" label={t('单边成本（基点）')} form={form} set={set} step={1} />
      </div>
    </div>
  )
}

function ModelCard({ form, set }: { form: AllocationConfig; set: (p: Partial<AllocationConfig>) => void }) {
  return (
    <div className="app-card">
      <h3>{t('模型参数')}</h3>
      <details>
        <summary style={{ cursor: 'pointer', fontSize: 12.5, color: 'var(--muted)' }}>{t('高级参数（一般无需调整）')}</summary>
        <div style={{ ...fieldGrid, marginTop: 10 }}>
          <NumField field="risk_aversion" label={t('风险厌恶系数 δ')} form={form} set={set} step={0.1} />
          <NumField field="tau" label={t('先验不确定性 τ')} form={form} set={set} step={0.01} hint={t('Ω 随它同比例变化，单独调整不改变权重')} />
          <PctField field="max_view_tilt" label={t('单观点最大倾斜')} form={form} set={set} />
          <NumField field="cov_window_days" label={t('协方差窗口（交易日）')} form={form} set={set} step={21} integer />
          <NumField field="shrinkage" label={t('协方差收缩系数')} form={form} set={set} step={0.05} />
        </div>
      </details>
    </div>
  )
}

function RiskCard({ form, set }: { form: AllocationConfig; set: (p: Partial<AllocationConfig>) => void }) {
  return (
    <div className="app-card">
      <h3>{t('风险与约束')}</h3>
      <div style={fieldGrid}>
        <PctField field="target_vol" label={t('目标波动率')} form={form} set={set} hint={t('只作上限，低于它时不会加仓凑足')} />
        <PctField field="max_drawdown_tolerance" label={t('最大回撤容忍')} form={form} set={set} hint={t('只随决策存档，不约束权重')} />
        <PctField field="single_asset_cap" label={t('单一资产上限')} form={form} set={set} />
        <PctField field="cn_equity_cap" label={t('中国股票桶上限')} form={form} set={set} />
        <PctField field="equity_class_cap" label={t('权益大类上限')} form={form} set={set} />
        <PctField field="bond_floor" label={t('债券底仓下限')} form={form} set={set} />
        <PctField field="cash_floor" label={t('现金下限')} form={form} set={set} />
      </div>
    </div>
  )
}

function CapsCard({
  capRows,
  setCapRows,
  assets,
}: {
  capRows: CapRow[]
  setCapRows: (rows: CapRow[]) => void
  assets: AssetOption[]
}) {
  const usedIds = new Set(capRows.map((r) => r.asset))
  const firstUnused = assets.find((a) => !usedIds.has(a.id))
  const change = (index: number, patch: Partial<CapRow>) =>
    setCapRows(capRows.map((row, j) => (j === index ? { ...row, ...patch } : row)))

  return (
    <div className="app-card">
      <h3>{t('明细资产风险敞口上限（万元）')}</h3>
      <p style={{ margin: '0 0 10px', fontSize: 12, color: 'var(--muted)' }}>
        {t('给单个资产设金额上限，填 0 表示不持有；没列出的资产只受单一资产上限约束。')}
      </p>
      {capRows.length === 0 && (
        <div style={{ fontSize: 12.5, color: 'var(--muted)', marginBottom: 10 }}>{t('暂无明细上限，点击下方按钮新增。')}</div>
      )}
      <div style={{ display: 'grid', gap: 8, maxWidth: 560 }}>
        {capRows.map((row, i) => {
          const known = assets.find((a) => a.id === row.asset)
          const name = known ? t(known.name) : row.asset
          return (
            <div key={i} style={{ display: 'grid', gridTemplateColumns: 'minmax(0,1fr) 130px auto', gap: 8, alignItems: 'center' }}>
              <select style={inputStyle} aria-label={tf('设上限的资产', 'Asset to cap')} value={row.asset}
                onChange={(e) => change(i, { asset: e.target.value })}>
                {!known && <option value={row.asset}>{row.asset}</option>}
                {assets
                  .filter((a) => a.id === row.asset || !usedIds.has(a.id))
                  .map((a) => (
                    <option key={a.id} value={a.id}>{t(a.name)}</option>
                  ))}
              </select>
              <NumberInput value={row.wan} min={0} step={100} label={tf(`${name}上限（万元）`, `Cap for ${name} (10k yuan)`)}
                onChange={(wan) => change(i, { wan })} />
              <button type="button" aria-label={tf(`删除${name}的上限`, `Remove the cap for ${name}`)}
                style={{ ...btnStyle, padding: '6px 10px', fontWeight: 400 }} onClick={() => setCapRows(capRows.filter((_, j) => j !== i))}>
                {t('删除')}
              </button>
            </div>
          )
        })}
      </div>
      <button
        type="button"
        style={{ ...btnStyle, marginTop: 10, fontWeight: 400 }}
        disabled={!firstUnused}
        onClick={() => firstUnused && setCapRows([...capRows, { asset: firstUnused.id, wan: 500 }])}
      >
        {t('＋ 新增一行')}
      </button>
    </div>
  )
}

function ActionCard({
  running,
  onRun,
  onReset,
  runErr,
}: {
  running: boolean
  onRun: () => void
  onReset: () => void
  runErr: Error | null
}) {
  return (
    <div className="app-card">
      <h3>{t('重新计算')}</h3>
      <p style={{ margin: '0 0 10px', fontSize: 12, color: 'var(--muted)' }}>
        {t('保存当前配置后重新执行完整决策链路：数据输入 → 四方法信号 → 观点 → Black-Litterman Model 整合 → 风控投影。')}
      </p>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10, alignItems: 'center' }}>
        <button type="button" style={running ? disabledBtnStyle : primaryBtnStyle} disabled={running} onClick={onRun}>
          {running ? t('正在执行完整计算链路…') : t('保存配置并重新计算')}
        </button>
        <button type="button" style={btnStyle} disabled={running} onClick={onReset}>
          {t('恢复默认')}
        </button>
        {running && <span style={{ fontSize: 12.5, color: 'var(--muted)' }}>{t('正在执行完整计算链路，请稍候…')}</span>}
      </div>
      {runErr && <div className="error-block" style={{ padding: '14px 0 0', textAlign: 'left' }}>{t('计算失败：')}{runErr.message}</div>}
    </div>
  )
}

function ResultCard({ result }: { result: DecisionTraceBundle }) {
  const triggered = triggeredRules(result.guardrail_actions)
  const maxW = Math.max(
    ...CLASS_ORDER.map((id) => Math.max(result.class_weights[id] ?? 0, result.prior.class_weights[id] ?? 0)),
    0.0001,
  )
  return (
    <div className="app-card" style={{ borderColor: 'var(--teal)' }}>
      <h3>
        {t('计算完成')} <span className="status-ok" style={{ fontSize: 12 }}>✓ {t('新决策已生成')}</span>
      </h3>
      <div style={{ fontSize: 13, marginBottom: 4 }}>
        {fmtDecisionId(result.decision_id)} · {fmtAsof(result.asof)} · {t('引擎耗时')}{' '}
        <span className="mono">{result.engine_runtime_ms.toFixed(1)}ms</span>
      </div>
      <div className="mono" style={{ color: 'var(--muted)', marginBottom: 12, overflowWrap: 'anywhere' }}>{result.decision_id}</div>

      <div style={{ fontSize: 11.5, color: 'var(--muted)', marginBottom: 6 }}>
        {t('五大类权重（上粗条为新目标，下细条为战略底仓，同一长度基准）')}
      </div>
      <div style={{ display: 'grid', gap: 8, maxWidth: 640, marginBottom: 12 }}>
        {CLASS_ORDER.map((id) => {
          const meta = CLASS_META[id]
          const w = result.class_weights[id] ?? 0
          const prior = result.prior.class_weights[id] ?? 0
          const d = w - prior
          const flat = Math.abs(d) < 0.001
          return (
            <div key={id} style={{ display: 'grid', gridTemplateColumns: `${tf('52px', '86px')} minmax(0,1fr) ${tf('190px', '170px')}`, gap: 10, alignItems: 'center' }}>
              <div style={{ fontSize: 12.5 }}>{t(meta.label)}</div>
              <div title={tf(`${meta.label}：战略底仓 ${fmtPct(prior)} → 目标 ${fmtPct(w)}`, `${t(meta.label)}: strategic base ${fmtPct(prior)} → target ${fmtPct(w)}`)}>
                <div style={{ width: `${(w / maxW) * 100}%`, height: 10, borderRadius: 3, background: meta.color, marginBottom: 3 }} />
                <div style={{ width: `${(prior / maxW) * 100}%`, height: 5, borderRadius: 3, background: meta.color, opacity: 0.35 }} />
              </div>
              <div style={{ fontSize: 11.5, color: 'var(--muted)', fontVariantNumeric: 'tabular-nums' }}>
                {fmtPct(prior)} → <span style={{ color: 'var(--ink)', fontWeight: 600 }}>{fmtPct(w)}</span>{' '}
                {flat ? <span>{t('≈ 持平')}</span> : (
                  <span className={d > 0 ? 'pos' : 'neg'}>
                    {d > 0 ? '↑' : '↓'} {fmtPp(d)}
                  </span>
                )}
              </div>
            </div>
          )
        })}
      </div>

      <Conclusion text={result.conclusion} style={{ margin: '0 0 10px', fontSize: 13, lineHeight: 1.7 }} />
      {result.checks.cov_window_full === false && (
        <p className="status-warn" style={{ margin: '0 0 10px', fontSize: 12.5 }}>
          {tf(`这个日期之前只有 ${result.checks.cov_observations} 个交易日的数据，协方差窗口没有取满。`,
            `Only ${result.checks.cov_observations} trading days of data exist before this date, so the covariance window is not full.`)}
        </p>
      )}

      <div style={{ fontSize: 11.5, color: 'var(--muted)', marginBottom: 4 }}>{t('风控触发情况')}</div>
      {triggered.length === 0 ? (
        <div className="status-ok" style={{ fontSize: 12.5, marginBottom: 10 }}>✓ {t('风控全部通过')}</div>
      ) : (
        <ul style={{ margin: '0 0 10px', paddingLeft: 18, fontSize: 12.5, display: 'grid', gap: 4 }}>
          {triggered.map((g) => (
            <li key={g.rule}>
              <span className="status-warn">⚠ {t(g.label)}</span>
              <span style={{ color: 'var(--muted)' }} lang="zh-CN"> · {g.detail}</span>
            </li>
          ))}
        </ul>
      )}

      <EngineTextNote />
      <Link to={`/trace?decision=${result.decision_id}`} style={{ fontSize: 13, fontWeight: 600, color: 'var(--bl)' }}>
        {t('前往决策溯源，查看这次计算的完整三层链路 →')}
      </Link>
    </div>
  )
}

function QuizCard({
  questions,
  answers,
  setAnswers,
  allAnswered,
  onSubmit,
  myType,
  form,
  applyType,
}: {
  questions: PQuestion[]
  answers: (number | null)[]
  setAnswers: (a: (number | null)[]) => void
  allAnswered: boolean
  onSubmit: () => void
  myType: PType | null
  form: AllocationConfig
  applyType: (t: PType) => void
}) {
  const paramRows = useMemo(
    () =>
      myType
        ? [
            { label: '目标波动率', typeVal: fmtPct(myType.target_vol, 2), curVal: fmtPct(form.target_vol, 2) },
            { label: '最大回撤容忍', typeVal: fmtPct(myType.max_drawdown, 2), curVal: fmtPct(form.max_drawdown_tolerance, 2) },
            { label: '单一资产上限', typeVal: fmtPct(myType.single_asset_cap), curVal: fmtPct(form.single_asset_cap) },
            { label: '债券底仓下限', typeVal: fmtPct(myType.bond_floor), curVal: fmtPct(form.bond_floor) },
            {
              label: '调仓频率',
              typeVal: REBALANCE_ZH[myType.rebalance] ?? myType.rebalance,
              curVal: REBALANCE_ZH[form.rebalance] ?? form.rebalance,
            },
          ]
        : [],
    [myType, form],
  )

  if (questions.length === 0) return null

  return (
    <div className="app-card">
      <h3>{t('投资性格问卷（可选 Demo）')}</h3>
      <p style={{ margin: '0 0 12px', fontSize: 12, color: 'var(--muted)' }}>
        {t('8 题判定 16 型。激进或防守、求收益或求保本决定风险参数，长线或短线决定调仓频率，顺势或逆向只影响类型名称；不改变任何方法的话语权。')}
      </p>
      <div className="page-grid grid-2" style={{ gap: 10 }}>
        {questions.map((q, i) => (
          <fieldset key={i} style={{ border: '1px solid var(--line)', borderRadius: 8, padding: '10px 12px', margin: 0, minWidth: 0 }}>
            <legend style={{ float: 'left', width: '100%', padding: 0, fontSize: 12.5, fontWeight: 600, marginBottom: 6 }}>
              {i + 1}. {t(q.q)}
            </legend>
            <div style={{ display: 'grid', gap: 4, clear: 'both' }}>
              {q.options.map((opt, oi) => (
                <label key={oi} style={{ display: 'flex', alignItems: 'flex-start', gap: 6, fontSize: 12, cursor: 'pointer' }}>
                  <input
                    type="radio"
                    name={`pq_${i}`}
                    checked={answers[i] === oi}
                    onChange={() => setAnswers(answers.map((a, j) => (j === i ? oi : a)))}
                    style={{ marginTop: 2 }}
                  />
                  {t(opt)}
                </label>
              ))}
            </div>
          </fieldset>
        ))}
      </div>
      <button type="button" style={{ ...(allAnswered ? primaryBtnStyle : disabledBtnStyle), marginTop: 12 }} disabled={!allAnswered} onClick={onSubmit}>
        {t('计算我的类型')}
      </button>
      {!allAnswered && <span style={{ fontSize: 11.5, color: 'var(--muted)', marginLeft: 10 }}>{t('答完全部 8 题后可计算')}</span>}

      {myType && (
        <div style={{ marginTop: 14, border: '1px solid var(--line-strong)', borderRadius: 8, padding: '12px 14px' }}>
          <div style={{ fontSize: 14, fontWeight: 700 }}>
            {t('你的类型：')}<span className="mono" style={{ fontSize: 13 }}>{myType.type}</span> · {t(myType.type_name)}
          </div>
          <div style={{ fontSize: 11.5, color: 'var(--muted)', margin: '6px 0 8px' }}>{t('透明映射的风险参数对照（类型建议值 vs 当前表单值）')}</div>
          <div className="table-scroll">
            <table className="data-table wordy" style={{ maxWidth: 480 }}>
              <thead>
                <tr>
                  <th>{t('参数')}</th>
                  <th>{t('类型建议值')}</th>
                  <th>{t('当前表单值')}</th>
                </tr>
              </thead>
              <tbody>
                {paramRows.map((r) => (
                  <tr key={r.label}>
                    <td>{t(r.label)}</td>
                    <td>{t(r.typeVal)}</td>
                    <td>{t(r.curVal)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <button type="button" style={{ ...btnStyle, marginTop: 10 }} onClick={() => applyType(myType)}>
            {t('应用到配置')}
          </button>
          <span style={{ fontSize: 11.5, color: 'var(--muted)', marginLeft: 10 }}>
            {t('只改上限、下限和调仓频率：没碰到限制时权重不变，也不改变任何方法的话语权')}
          </span>
        </div>
      )}
    </div>
  )
}
