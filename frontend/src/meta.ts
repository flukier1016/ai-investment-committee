// 展示层统一口径：英文全称方法名 + 固定方法色（交接 MD 第 5 节）
// 展示层禁止出现 CTA / TSMOM / ERP / BL 等简称。

export const METHOD_META: Record<string, { name: string; color: string; layer: string }> = {
  risk_parity: { name: 'Risk Parity', color: 'var(--method-risk-parity)', layer: 'strategic' },
  tsmom: { name: 'Time Series Momentum', color: 'var(--method-cta)', layer: 'tactical' },
  clock: { name: 'Merrill Lynch Investment Clock', color: 'var(--method-clock)', layer: 'tactical' },
  erp: { name: 'Equity Risk Premium', color: 'var(--method-erp)', layer: 'tactical' },
  black_litterman: { name: 'Black-Litterman Model', color: 'var(--bl)', layer: 'integration' },
}

export const BUCKET_META: Record<string, { label: string; color: string; classId: string }> = {
  cn_equity: { label: '中国股票', color: 'var(--teal)', classId: 'equity' },
  foreign_equity: { label: '外国股票', color: 'var(--cyan)', classId: 'equity' },
  cn_bond: { label: '中国债券', color: 'var(--amber)', classId: 'bond' },
  foreign_bond: { label: '外国债券', color: 'var(--slate)', classId: 'bond' },
  commodity: { label: '商品', color: 'var(--rose)', classId: 'commodity' },
  fx: { label: '外汇', color: 'var(--violet)', classId: 'fx' },
  cash: { label: '现金', color: 'var(--cash)', classId: 'cash' },
}

export const CLASS_META: Record<string, { label: string; color: string }> = {
  equity: { label: '权益', color: 'var(--teal)' },
  bond: { label: '债券', color: 'var(--amber)' },
  commodity: { label: '商品', color: 'var(--rose)' },
  fx: { label: '外汇', color: 'var(--violet)' },
  cash: { label: '现金', color: 'var(--cash)' },
}

/** 越了界的规则。“风控投影”一行说的是这些规则触发之后做了什么，不算又一条规则。 */
export const triggeredRules = <A extends { rule: string; triggered: boolean }>(actions: A[]) =>
  actions.filter((a) => a.triggered && a.rule !== 'projection')

export const BUCKET_ORDER = ['cn_equity', 'foreign_equity', 'cn_bond', 'foreign_bond', 'commodity', 'fx', 'cash']
export const CLASS_ORDER = ['equity', 'bond', 'commodity', 'fx', 'cash']

export const LAYER_ZH: Record<string, string> = { strategic: '战略底仓', tactical: '战术偏离', integration: '整合' }

// ECharts 画在 canvas 上，读不到 CSS 变量：这里镜像 styles/mock.css 两套主题的同名变量。
// e2e/chart-palette.spec.ts 逐个核对，只改一边会失败。
const PALETTE = {
  light: {
    teal: '#0b7668', cyan: '#176f9d', amber: '#8a5b06', slate: '#59666f', rose: '#a33f64',
    violet: '#6f63c8', cash: '#4f5964', green: '#247a54', red: '#b84c48', bl: '#405d88',
    'method-risk-parity': '#16806b', 'method-clock': '#9f6500', muted: '#66706c', line: '#dde4db', paper: '#ffffff',
  },
  dark: {
    teal: '#3aa691', cyan: '#58aad8', amber: '#d3a049', slate: '#9aa8b4', rose: '#d97d9d',
    violet: '#a49af0', cash: '#aab4bf', green: '#4fb586', red: '#e2837d', bl: '#8ba9d6',
    'method-risk-parity': '#35b294', 'method-clock': '#dfa945', muted: '#93a09a', line: '#29323b', paper: '#181f27',
  },
} as const

export type PaletteColor = keyof typeof PALETTE.light

/** 图表随主题取色：solid 按变量名，bucket 按资产桶。 */
export function chartTheme(theme: Theme) {
  const solid: Record<PaletteColor, string> = PALETTE[theme]
  const bucket = Object.fromEntries(Object.entries(BUCKET_META)
    .map(([id, meta]) => [id, solid[meta.color.slice('var(--'.length, -1) as PaletteColor]]))
  return { grid: solid.line, axisLabel: solid.muted, solid, bucket }
}

import { tf, type Theme } from './prefs'

export const fmtPct = (v: number | null | undefined, digits = 1): string =>
  v === null || v === undefined || Number.isNaN(v) ? '—' : `${(v * 100).toFixed(digits)}%`

/** 先取整再定正负号：-0.0004 取一位小数是 0.0，既不写 -0.0 也不写 +0.0。 */
export const signed = (v: number, digits: number): string => {
  const rounded = Number(v.toFixed(digits))
  return `${rounded > 0 ? '+' : rounded < 0 ? '-' : ''}${Math.abs(rounded).toFixed(digits)}`
}

/** 红正绿负；按显示的小数位取整后是零就用中性色，免得 0.00% 看着像在涨。v 是小数，digits 是百分数的位数。 */
const shownSign = (v: number, digits: number) => Math.sign(Number((v * 100).toFixed(digits)))
export const signColor = (v: number, digits = 1) => ['var(--green)', 'var(--muted)', 'var(--red)'][shownSign(v, digits) + 1]
export const signClass = (v: number, digits = 1) => ['neg', '', 'pos'][shownSign(v, digits) + 1]

export const fmtPp = (v: number, digits = 1): string => `${signed(v * 100, digits)}${tf('个百分点', 'pp')}`

export const fmtSignedPct = (v: number, digits = 1): string => `${signed(v * 100, digits)}%`

export const fmtBp = (v: number): string => `${Math.round(v * 10000) + 0}${tf('基点', 'bp')}`

const EN_MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

// dec_YYYYMMDD_xxx → 决策批次 YYYYMMDD / Batch YYYYMMDD
export function fmtDecisionId(id: string): string {
  const m = id.match(/^dec_(\d{4})(\d{2})(\d{2})/)
  return m ? `${tf('决策批次', 'Batch')} ${m[1]}${m[2]}${m[3]}` : id
}

export function fmtAsof(iso: string): string {
  const m = String(iso).match(/^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}))?/)
  if (!m) return iso
  const base = tf(
    `${m[1]}年${Number(m[2])}月${Number(m[3])}日`,
    `${EN_MONTHS[Number(m[2]) - 1]} ${Number(m[3])}, ${m[1]}`,
  )
  return m[4] ? `${base} ${m[4]}:${m[5]}` : base
}
