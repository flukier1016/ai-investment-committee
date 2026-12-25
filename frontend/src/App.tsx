import { lazy } from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'
import Layout from './components/Layout'
import TracePage from './pages/TracePage'

// 主页面直接打包；其余页面和图表库在打开时才下载
const OverviewPage = lazy(() => import('./pages/OverviewPage'))
const ConfigPage = lazy(() => import('./pages/ConfigPage'))
const CockpitPage = lazy(() => import('./pages/CockpitPage'))
const ScenariosPage = lazy(() => import('./pages/ScenariosPage'))
const BacktestPage = lazy(() => import('./pages/BacktestPage'))
const DailyPage = lazy(() => import('./pages/DailyPage'))
const WeeklyPage = lazy(() => import('./pages/WeeklyPage'))
const SpreadDeskPage = lazy(() => import('./pages/SpreadDeskPage'))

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
