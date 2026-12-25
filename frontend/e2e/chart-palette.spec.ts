/**
 * 防线：五个含 ECharts 的页面（回测 / 组合驾驶舱 / 日更 / 情景 / 利差台）的图表
 * 颜色只能取自 meta.ts 随主题取值的 chartTheme()，不得回退到写死的 hex；尤其禁止旧的
 * 亮色网格线 #dde4db 在暗色主题下刺穿背景。canvas 读不到 CSS 变量，所以 meta.ts 里镜像了
 * 一份两套主题的色值，另有一条用例逐个核对它和 mock.css 一致。
 * 附一条暗色渲染烟测，确保「网格/轴色随主题取值」的重构没有破坏图表渲染本身。
 */
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { expect, test } from '@playwright/test'

const src = (rel: string) =>
  readFileSync(fileURLToPath(new URL(`../src/${rel}`, import.meta.url)), 'utf8')

const CHART_PAGES = [
  'BacktestPage.tsx', 'CockpitPage.tsx', 'DailyPage.tsx', 'ScenariosPage.tsx', 'SpreadDeskPage.tsx',
]

// 迁移前散落在图表 option 里的写死颜色：亮色网格 + 各系列身份色的字面 hex。
// 迁移后这些字面量都应改为 chartTheme(theme) 的取值，任何一个重新出现即回归。
const FORBIDDEN_HEX = [
  '#dde4db', '#405d88', '#16806b', '#66706c', '#9f6500', '#4f5964',
  '#b84c48', '#0b7668', '#8a5b06', '#247a54',
]

test('图表色值与两套主题的 CSS 变量逐个一致', () => {
  const meta = src('meta.ts')
  const css = src('styles/mock.css')
  const blocks = {
    light: css.slice(css.indexOf(':root {'), css.indexOf('}', css.indexOf(':root {'))),
    dark: css.slice(css.indexOf(':root[data-theme="dark"] {'), css.indexOf('}', css.indexOf(':root[data-theme="dark"] {'))),
  }
  for (const [theme, block] of Object.entries(blocks)) {
    const palette = meta.match(new RegExp(`${theme}: \\{([^}]*)\\}`))![1]
    const colors = [...palette.matchAll(/'?([\w-]+)'?: '(#[0-9a-f]{6})'/g)]
    expect(colors).toHaveLength(14)
    for (const [, name, hex] of colors) {
      expect(block, `${theme} 主题的 --${name} 与 meta.ts 不一致`).toMatch(new RegExp(`--${name}:\\s*${hex};`, 'i'))
    }
  }
})

test('图表页颜色只走 SOLID / chartTheme，无写死 hex 与亮色网格', () => {
  for (const pageFile of CHART_PAGES) {
    const code = src(`pages/${pageFile}`)
    for (const hex of FORBIDDEN_HEX) {
      expect(code.includes(hex), `${pageFile} 不应再包含写死颜色 ${hex}`).toBeFalsy()
    }
    expect(code.includes('chartTheme'), `${pageFile} 应引入 chartTheme 以随主题取网格/轴色`).toBeTruthy()
  }
})

test('图表在暗色主题下正常渲染（网格随主题重构未破坏图表）', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('ai_committee_theme_v1', 'dark'))
  await page.goto('/backtest')
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  // 回测页净值图应渲染出 ECharts canvas，且没有错误块
  await expect(page.locator('.app-card canvas').first()).toBeVisible({ timeout: 45_000 })
  await expect(page.locator('.error-block')).toHaveCount(0)
  await page.evaluate(() => localStorage.clear())
})

test('免交易带画在它自己的数值上，不被取整到 1% 或 2%', () => {
  // ECharts 的 markLine 默认只留两位小数：1.5% 即 0.015，会被取成 0.01 或 0.02
  for (const page of ['CockpitPage.tsx', 'DailyPage.tsx']) {
    const code = src(`pages/${page}`)
    const markLine = code.slice(code.indexOf('markLine: {'), code.indexOf('yAxis: band'))
    expect(markLine, page).toContain('precision: 6')
  }
})
