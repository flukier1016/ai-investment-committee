import { createContext, useContext, useState, type ReactNode } from 'react'
import { api, savedScenario, saveScenario } from './api'
import type { AssetOption, Scenario } from './types'
import { useLoad } from './useLoad'

interface ScenarioCtx {
  scenarioId: string
  setScenarioId: (id: string) => void
  scenarios: Scenario[]
  /** 资产目录：由资产编号查名称 */
  assets: AssetOption[]
  /** 情景与资产目录没取到时的原因 */
  error: Error | null
  reload: () => void
}

const Ctx = createContext<ScenarioCtx | null>(null)

export function ScenarioProvider({ children }: { children: ReactNode }) {
  const [chosen, setChosen] = useState(savedScenario())
  const { data: meta, error, reload } = useLoad(api.meta)
  const scenarios = meta?.scenarios.scenarios ?? []
  // 本地存的可能是已经下线的情景：换成默认情景，不让页面停在“未知情景”
  const retired = meta !== null && !scenarios.some((s) => s.id === chosen)
  const scenarioId = retired ? meta.scenarios.default_scenario : chosen

  const setScenarioId = (id: string) => {
    setChosen(id)
    saveScenario(id)
  }

  return (
    <Ctx.Provider value={{ scenarioId, setScenarioId, scenarios, assets: meta?.universe.assets ?? [], error, reload }}>
      {children}
    </Ctx.Provider>
  )
}

export function useScenario(): ScenarioCtx {
  const ctx = useContext(Ctx)
  if (!ctx) throw new Error('useScenario 只能在 ScenarioProvider 里用')
  return ctx
}
