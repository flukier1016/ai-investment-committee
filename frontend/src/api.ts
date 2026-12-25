import type { AllocationConfig, DecisionTraceBundle, Scenario } from './types'

/** 把接口的错误响应变成给人看的一句话：字段校验逐条列出，业务错误直接用说明。 */
async function failure(url: string, res: Response): Promise<Error> {
  const text = await res.text()
  try {
    const { detail } = JSON.parse(text)
    const reason = Array.isArray(detail)
      ? detail.map((d) => `${d.loc.at(-1)}: ${d.msg}`).join('; ')
      : detail?.message ?? detail
    if (typeof reason === 'string' && reason) return new Error(reason)
  } catch {
    // 不是 JSON（例如网关错误页）：下面给出地址和状态码
  }
  return new Error(`${url} → ${res.status} ${text.slice(0, 200)}`)
}

async function get<T>(url: string): Promise<T> {
  const res = await fetch(url)
  if (!res.ok) throw await failure(url, res)
  return res.json() as Promise<T>
}

async function post<T>(url: string, body: unknown): Promise<T> {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  if (!res.ok) throw await failure(url, res)
  return res.json() as Promise<T>
}

const CONFIG_KEY = 'ai_committee_config_v1'
const SCENARIO_KEY = 'ai_committee_scenario_v1'

export function savedConfig(): AllocationConfig | null {
  try {
    const config = JSON.parse(localStorage.getItem(CONFIG_KEY) ?? 'null')
    return config && typeof config === 'object' ? (config as AllocationConfig) : null
  } catch {
    return null  // 本地存的配置损坏：当作没有保存过，页面照常打开
  }
}

export function saveConfig(config: AllocationConfig | null): void {
  if (config === null) localStorage.removeItem(CONFIG_KEY)
  else localStorage.setItem(CONFIG_KEY, JSON.stringify(config))
}

export function savedScenario(): string {
  return localStorage.getItem(SCENARIO_KEY) ?? 'recovery_2026'
}

export function saveScenario(id: string): void {
  localStorage.setItem(SCENARIO_KEY, id)
}

export const api = {
  meta: () => get<{ universe: unknown; scenarios: { default_scenario: string; scenarios: Scenario[] }; methods: { id: string; name: string; layer: string; color: string }[]; data_span: { start: string; end: string } }>('/api/meta'),
  configDefaults: () => get<{ config: AllocationConfig; personality: Record<string, unknown>; note: string }>('/api/config/defaults'),
  runDecision: (scenario_id: string, config?: AllocationConfig | null, asof?: string) =>
    post<DecisionTraceBundle>('/api/decisions/run', { scenario_id, config: config ?? undefined, asof }),
  decisions: () => get<Array<Record<string, unknown>>>('/api/decisions'),
  decision: (id: string) => get<DecisionTraceBundle>(`/api/decisions/${encodeURIComponent(id)}`),
  decisionRecord: (id: string) => get<Record<string, unknown>>(`/api/decisions/${id}/record`),
  overview: (scenario: string) => get<Record<string, any>>(`/api/overview?scenario_id=${scenario}`),
  cockpit: (scenario: string) => get<Record<string, any>>(`/api/cockpit?scenario_id=${scenario}`),
  backtest: (config?: AllocationConfig | null) =>
    post<Record<string, any>>('/api/backtest/run', { scenario_id: 'recovery_2026', config: config ?? undefined }),
  daily: (scenario: string) => get<Record<string, any>>(`/api/daily?scenario_id=${scenario}`),
  weekly: (scenario: string) => get<Record<string, any>>(`/api/weekly-report?scenario_id=${scenario}`),
  outcomes: (backfill = false) =>
    get<Record<string, any>>(`/api/outcomes${backfill ? '?backfill=true' : ''}`),
  spreadDesk: (scenario: string) => get<Record<string, any>>(`/api/spread-desk?scenario_id=${scenario}`),
  compare: (base: string, other: string) =>
    get<{ base: DecisionTraceBundle; other: DecisionTraceBundle; bucket_diff: Record<string, number> }>(`/api/scenarios/compare?base=${base}&other=${other}`),
}
