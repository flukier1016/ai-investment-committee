import { Suspense } from 'react'
import { NavLink, Outlet, useLocation } from 'react-router-dom'
import { savedConfig } from '../config'
import { useScenario } from '../scenario'
import { t, tf, usePrefs } from '../prefs'
import ErrorBoundary from './ErrorBoundary'

const NAV = [
  { path: '/overview', label: '总览', index: '01' },
  { path: '/config', label: '配置', index: '02' },
  { path: '/trace', label: '决策溯源', index: '03', flagship: true },
  { path: '/cockpit', label: '组合驾驶舱', index: '04' },
  { path: '/scenarios', label: '情景回放', index: '05' },
  { path: '/backtest', label: '回测分析', index: '06' },
  { path: '/daily', label: '日更驾驶舱', index: '07' },
  { path: '/weekly', label: '周度纪要', index: '08' },
  { path: '/spread-desk', label: '利差台与风控', index: '09' },
]

// 这几页的接口只算默认配置：保存过自定义配置的人会看到两套数字，要说明白
const DEFAULT_CONFIG_PAGES = ['/overview', '/cockpit', '/scenarios', '/daily', '/weekly', '/spread-desk']

/** 情景列表没取到时的提示，点一下重取。 */
export function ScenarioListError({ error, reload }: { error: Error; reload: () => void }) {
  return (
    <button className="pref-btn status-warn" type="button" title={error.message} onClick={reload}>
      {tf('情景列表没有加载出来，点此重试', 'Scenarios failed to load. Try again')}
    </button>
  )
}

export function ScenarioPicker() {
  const { scenarioId, setScenarioId, scenarios, error, reload } = useScenario()
  usePrefs()
  if (error) return <ScenarioListError error={error} reload={reload} />
  return (
    <label className="scenario-picker">
      {t('当前情景')}
      <select value={scenarioId} onChange={(e) => setScenarioId(e.target.value)}>
        {scenarios.map((s) => (
          <option key={s.id} value={s.id}>{t(s.label)}</option>
        ))}
      </select>
    </label>
  )
}

export default function Layout() {
  const { theme, lang, toggleTheme, toggleLang } = usePrefs()
  const { pathname } = useLocation()
  return (
    <div className="app-shell">
      <nav className="app-nav">
        <div className="brand-block">
          <h1>{t('智策 AI投委会')}</h1>
          <span className="tag">{t('五方法三层 · Demo 研究推演')}</span>
          <div className="pref-toggles">
            <button className="pref-btn" onClick={toggleTheme}
              title={theme === 'light' ? t('夜间') : t('日间')}
              aria-label={theme === 'light' ? t('夜间') : t('日间')}>
              {theme === 'light' ? '🌙' : '☀️'} {theme === 'light' ? t('夜间') : t('日间')}
            </button>
            <button className="pref-btn" onClick={toggleLang}
              title={lang === 'zh' ? 'Switch to English' : '切换到中文'}
              aria-label={lang === 'zh' ? 'English' : '中文'}>
              {lang === 'zh' ? 'EN' : '中'}
            </button>
          </div>
        </div>
        <div className="nav-group-label">{t('导航')}</div>
        {NAV.map((item) => (
          <NavLink
            key={item.path}
            to={item.path}
            end={false}
            className={({ isActive }) => `${isActive ? 'active' : ''} ${item.flagship ? 'flagship' : ''}`}
          >
            <span className="nav-index">{item.index}</span>
            {t(item.label)}
            {item.flagship && <span style={{ marginLeft: 'auto', fontSize: 10, color: 'var(--bl)' }}>{t('旗舰')}</span>}
          </NavLink>
        ))}
      </nav>
      <main className="app-main">
        {DEFAULT_CONFIG_PAGES.includes(pathname.replace(/\/+$/, '')) && savedConfig() && (
          <p className="demo-banner" role="note">
            {tf('本页始终按默认配置计算；你保存的配置只用于决策溯源和回测。',
              'This page always uses the default settings. Your saved settings apply only to Decision Trace and Backtest.')}
          </p>
        )}
        <ErrorBoundary key={pathname}>
          <Suspense fallback={<div className="loading-block" role="status">{tf('正在打开页面…', 'Opening the page…')}</div>}>
            <Outlet />
          </Suspense>
        </ErrorBoundary>
      </main>
    </div>
  )
}
