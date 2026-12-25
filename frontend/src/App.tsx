import { lazy, type ComponentType } from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'
import { PageNotDownloaded } from './components/ErrorBoundary'
import Layout from './components/Layout'
import TracePage from './pages/TracePage'

// 主页面直接打包；其余页面和图表库在打开时才下载。没下到多半是断网，或网站更新后旧文件已不在
const onDemand = (load: () => Promise<{ default: ComponentType }>) =>
  lazy(() => load().catch(() => { throw new PageNotDownloaded() }))

const OverviewPage = onDemand(() => import('./pages/OverviewPage'))
const ConfigPage = onDemand(() => import('./pages/ConfigPage'))
const CockpitPage = onDemand(() => import('./pages/CockpitPage'))
const ScenariosPage = onDemand(() => import('./pages/ScenariosPage'))
const BacktestPage = onDemand(() => import('./pages/BacktestPage'))
const DailyPage = onDemand(() => import('./pages/DailyPage'))
const WeeklyPage = onDemand(() => import('./pages/WeeklyPage'))
const SpreadDeskPage = onDemand(() => import('./pages/SpreadDeskPage'))

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        {/* V3 第5.5节：三层溯源看板是进入系统后的主页面 */}
        <Route path="/" element={<Navigate to="/trace" replace />} />
        <Route path="/overview" element={<OverviewPage />} />
        <Route path="/config" element={<ConfigPage />} />
        <Route path="/trace" element={<TracePage />} />
        <Route path="/cockpit" element={<CockpitPage />} />
        <Route path="/scenarios" element={<ScenariosPage />} />
        <Route path="/backtest" element={<BacktestPage />} />
        <Route path="/daily" element={<DailyPage />} />
        <Route path="/weekly" element={<WeeklyPage />} />
        <Route path="/spread-desk" element={<SpreadDeskPage />} />
        <Route path="*" element={<Navigate to="/trace" replace />} />
      </Route>
    </Routes>
  )
}
