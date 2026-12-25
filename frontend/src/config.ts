import type { AllocationConfig } from './types'

/** 每个数字的可填范围。上限与后端 AllocationConfig 相同，tests/backend/test_api.py 逐个核对；
 *  后端只要求大于 0 的字段，这里取一个用得上的最小值。 */
export const LIMITS = {
  principal: [10_000, 1e13],
  target_vol: [0.01, 0.4],
  max_drawdown_tolerance: [0.01, 0.8],
  single_asset_cap: [0.01, 1],
  cn_equity_cap: [0.01, 1],
  equity_class_cap: [0.01, 1],
  bond_floor: [0, 0.8],
  cash_floor: [0, 0.5],
  no_trade_band: [0, 0.1],
  cost_bps_per_side: [0, 500],
  risk_aversion: [0.5, 100],
  tau: [0.01, 1],
  max_view_tilt: [0.01, 0.3],
  cov_window_days: [120, 2520],
  shrinkage: [0, 1],
} satisfies Partial<Record<keyof AllocationConfig, [number, number]>>

export const CHOICES = {
  currency: ['CNY', 'USD'],
  rebalance: ['weekly', 'monthly', 'quarterly'],
} satisfies Partial<Record<keyof AllocationConfig, string[]>>

const CONFIG_KEY = 'ai_committee_config_v1'

const usable = (field: string, value: unknown): boolean => {
  const limits = (LIMITS as Record<string, number[]>)[field]
  if (limits) return typeof value === 'number' && value >= limits[0] && value <= limits[1]
  const choices = (CHOICES as Record<string, string[]>)[field]
  if (choices) return choices.includes(value as string)
  return field === 'risk_caps_wan' && typeof value === 'object' && value !== null && !Array.isArray(value)
    && Object.values(value).every((cap) => typeof cap === 'number' && cap >= 0)
}

/** 上次保存的配置，只留下合规的字段，缺的由后端补默认值。
 *  它可能是旧版页面存的，也可能被手工改过，不能因为它让页面打不开。 */
export function savedConfig(): Partial<AllocationConfig> | null {
  let saved: unknown
  try {
    saved = JSON.parse(localStorage.getItem(CONFIG_KEY) ?? 'null')
  } catch {
    return null
  }
  if (!saved || typeof saved !== 'object') return null
  const fields = Object.entries(saved).filter(([field, value]) => usable(field, value))
  return fields.length > 0 ? Object.fromEntries(fields) : null
}

export function saveConfig(config: AllocationConfig | null): void {
  if (config === null) localStorage.removeItem(CONFIG_KEY)
  else localStorage.setItem(CONFIG_KEY, JSON.stringify(config))
}
