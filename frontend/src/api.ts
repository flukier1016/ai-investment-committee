import { tf } from './prefs'
import type { AllocationConfig, AssetOption, DecisionTraceBundle, Scenario } from './types'

/** Pydantic 自带的校验原因是英文，中文界面按类型换成中文；自定义校验（value_error）的原因本来就是中文。 */
const REASON_ZH: Record<string, string> = {
  greater_than: '数值太小', greater_than_equal: '数值太小', less_than_equal: '数值太大',
  string_pattern_mismatch: '不是可选的值', missing: '没有填写',
}

/** 后端的业务说明是中文，英文界面按状态码给固定句子。 */
const REASON_EN: Record<number, string> = {
  400: 'these settings or dates cannot be computed',
  404: 'this decision or scenario does not exist',
  409: 'this decision ID already belongs to different inputs',
  413: 'the request is too large',
  429: 'too many computations, please slow down',
  503: 'the server is busy computing for others',
}

interface FieldProblem { loc: (string | number)[]; msg: string; type: string }

/** 接口出错时给人看的一句话；网关错误页之类不是 JSON 的响应只报状态码，不贴原文。 */
async function failure(res: Response): Promise<Error> {
  const detail = await res.json().then((body) => body?.detail, () => null)
  if (Array.isArray(detail)) {
    return new Error((detail as FieldProblem[]).map(({ loc, msg, type }) => {
      const custom = type === 'value_error'
      return `${loc.at(-1)}${tf('：', ': ')}${tf(custom ? msg : REASON_ZH[type] ?? '取值不合规', custom ? 'invalid value' : msg)}`
    }).join(tf('；', '; ')))
  }
  const reason: string | undefined = detail?.message ?? detail ?? undefined
  const wait = res.headers.get('Retry-After')
  return new Error(tf(
    reason ?? `服务暂时不可用（${res.status}）`,
    (REASON_EN[res.status] ?? `the service is temporarily unavailable (${res.status})`)
      + (res.status === 400 && reason ? ` (${reason})` : '')  // 哪几条约束冲突只有原文说得清
      + (wait ? `; try again in ${wait} s` : ''),
  ))
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  let res: Response
  try {
    res = await fetch(url, init)
  } catch {
    throw new Error(tf('连不上服务器，请检查网络后重试', 'cannot reach the server, please check your connection'))
  }
  if (!res.ok) throw await failure(res)
  return res.json() as Promise<T>
}

const get = <T>(url: string) => request<T>(url)
const post = <T>(url: string, body: unknown) => request<T>(url, {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
})

const SCENARIO_KEY = 'ai_committee_scenario_v1'

export function savedScenario(): string {
  return localStorage.getItem(SCENARIO_KEY) ?? 'recovery_2026'
}

export function saveScenario(id: string): void {
  localStorage.setItem(SCENARIO_KEY, id)
}

export const api = {
  meta: () => get<{ universe: { assets: AssetOption[] }; scenarios: { default_scenario: string; scenarios: Scenario[] }; methods: { id: string; name: string; layer: string; color: string }[]; data_span: { start: string; end: string } }>('/api/meta'),
  configDefaults: () => get<{ config: AllocationConfig; personality: Record<string, unknown>; note: string }>('/api/config/defaults'),
  runDecision: (scenario_id: string, config?: Partial<AllocationConfig> | null) =>
    post<DecisionTraceBundle>('/api/decisions/run', { scenario_id, config: config ?? undefined }),
  decisions: () => get<Array<Record<string, unknown>>>('/api/decisions'),
  decision: (id: string) => get<DecisionTraceBundle>(`/api/decisions/${encodeURIComponent(id)}`),
  decisionRecord: (id: string) => get<Record<string, unknown>>(`/api/decisions/${id}/record`),
  overview: (scenario: string) => get<Record<string, any>>(`/api/overview?scenario_id=${scenario}`),
  cockpit: (scenario: string) => get<Record<string, any>>(`/api/cockpit?scenario_id=${scenario}`),
  backtest: (config?: Partial<AllocationConfig> | null) =>
    post<Record<string, any>>('/api/backtest/run', { config: config ?? undefined }),
  daily: (scenario: string) => get<Record<string, any>>(`/api/daily?scenario_id=${scenario}`),
  weekly: (scenario: string) => get<Record<string, any>>(`/api/weekly-report?scenario_id=${scenario}`),
  outcomes: (scenario: string) => get<Record<string, any>>(`/api/outcomes?backfill=true&scenario_id=${scenario}`),
  spreadDesk: (scenario: string) => get<Record<string, any>>(`/api/spread-desk?scenario_id=${scenario}`),
  compare: (base: string, other: string) =>
    get<{ base: DecisionTraceBundle; other: DecisionTraceBundle; bucket_diff: Record<string, number> }>(`/api/scenarios/compare?base=${base}&other=${other}`),
}
