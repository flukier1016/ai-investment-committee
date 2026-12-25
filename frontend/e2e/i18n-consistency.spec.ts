/**
 * 防线：界面文案国际化一致性。
 * 1) 方法全称：EN 下 Black-Litterman 不得被截成 "Assembly / fusion / views /
 *    Bayesian"（丢 Model）；可见方法名只能是五个英文全称。
 * 2) 组合驾驶舱「未来事件带」事件名必须走 t()，EN 下不残留中文短标签。
 * 3) 基点单位随语言取值（基点 / bp），不写死。
 * 4) 源码里每个 t('…') 和接口里每段固定文字都有英文词条。
 * 5) 九个页面在英文界面里不露中文；引擎写进决策记录的原文除外，它们标了 lang="zh-CN"。
 */
import { readdirSync, readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { expect, test, type Page } from '@playwright/test'

const src = (rel: string) =>
  readFileSync(fileURLToPath(new URL(`../src/${rel}`, import.meta.url)), 'utf8')
const sample = (name: string) =>
  JSON.parse(readFileSync(fileURLToPath(new URL(`../../docs/api_samples/${name}.json`, import.meta.url)), 'utf8'))
const DICTIONARIES = ['core', 'a', 'b', 'data'].map((name) => `i18n/dict-${name}.ts`)
const inDictionary = (text: string) => DICTIONARIES.some((file) => src(file).includes(`'${text}':`))

async function startInEnglish(page: Page) {
  await page.addInitScript(() => localStorage.setItem('ai_committee_lang_v1', 'en'))
}

test('EN 词典里 Black-Litterman 始终带 Model 全称', () => {
  for (const f of DICTIONARIES) {
    const dropped = src(f).match(/Black-Litterman(?! Model)/g)
    expect(dropped, `${f} 存在丢失 Model 的 Black-Litterman 串：${dropped}`).toBeNull()
  }
})

test('决策溯源 EN 下显示 Black-Litterman Model 全称而非缩写装配', async ({ page }) => {
  await startInEnglish(page)
  await page.goto('/trace')
  await expect(page.locator('html')).toHaveAttribute('lang', 'en')
  await expect(page.locator('.summary')).toBeVisible({ timeout: 45_000 })
  const body = await page.locator('body').innerText()
  expect(body).toContain('Black-Litterman Model')
  expect(body).not.toContain('Black-Litterman Assembly')
  await page.evaluate(() => localStorage.clear())
})

test('组合驾驶舱未来事件名随语言翻译（H3）', async ({ page }) => {
  await startInEnglish(page)
  await page.goto('/cockpit')
  await expect(page.locator('html')).toHaveAttribute('lang', 'en')
  // 事件名走 t()：EN 下应出现英文短标签而非中文原串
  await expect(page.getByText('China CPI/PPI Release').first()).toBeVisible({ timeout: 45_000 })
  expect(await page.locator('body').innerText()).not.toContain('中国 CPI/PPI 发布')
  // 源码守卫：事件名必须走 t()，防止回退成裸 {ev.name}
  expect(src('pages/CockpitPage.tsx')).toContain('t(ev.name)')
  await page.evaluate(() => localStorage.clear())
})

test('基点单位随语言取值，不写死 bp（M5）', () => {
  const cockpit = src('pages/CockpitPage.tsx')
  const spread = src('pages/SpreadDeskPage.tsx')
  // 组合驾驶舱月均 α 复用 meta.fmtBp（内部 tf 基点/bp）
  expect(cockpit).toContain('fmtBp(data.avg_alpha_vs_equal)')
  // 利差台两处基点单位走 tf('基点', 'bp')
  expect(spread).toContain("tf('基点', 'bp')")
})

test('源码里每个 t() 文案都有英文词条', () => {
  const files = ['App.tsx', 'prefs.tsx', 'scenario.tsx', 'meta.ts']
  for (const folder of ['components', 'pages']) {
    files.push(...readdirSync(fileURLToPath(new URL(`../src/${folder}`, import.meta.url))).map((f) => `${folder}/${f}`))
  }
  const missing = files.flatMap((file) =>
    [...src(file).matchAll(/\bt\(\s*'((?:[^'\\]|\\.)*[\u4e00-\u9fff](?:[^'\\]|\\.)*)'\s*\)/g)]
      .map(([, text]) => text)
      .filter((text) => !inDictionary(text))
      .map((text) => `${file}: ${text}`))
  expect(missing).toEqual([])
})

test('接口里的固定文字都有英文词条', () => {
  const [meta, config, spread] = [sample('meta'), sample('config_defaults'), sample('spread_desk')]
  const texts: string[] = [
    ...meta.universe.assets.flatMap((a: any) => [a.name, a.short_name]),
    ...meta.scenarios.scenarios.flatMap((s: any) => [s.label, s.description]),
    ...config.personality.questionnaire.flatMap((q: any) => [q.q, ...q.options]),
    ...config.personality.all_types.map((v: any) => v.type_name),
    ...spread.strategies.flatMap((s: any) => [s.name, s.note, s.state]),
    ...spread.events.map((e: any) => e.name),
    ...spread.core_guardrails.map((g: any) => g.label),
    spread.thresholds.rule, spread.overlay_ledger.accounting, spread.constraints.isolation, spread.legacy_note,
    sample('backtest').note, sample('backtest').walk_forward.oos_note, sample('outcomes').note, sample('weekly').data_note,
  ]
  expect(texts.length).toBeGreaterThan(150)
  expect(texts.filter((text) => /[\u4e00-\u9fff]/.test(text) && !inDictionary(text))).toEqual([])
})

/** 当前页面里露出的中文：正文和 title、aria-label、placeholder；引擎原文和语言开关除外。 */
function leftoverChinese() {
  const chinese = /[\u4e00-\u9fff]/
  const found = new Set<string>()
  const allowed = (el: Element) => el.closest('[lang="zh-CN"]:not(html), .pref-btn, script, style') !== null
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
  while (walker.nextNode()) {
    const text = walker.currentNode.textContent ?? ''
    if (chinese.test(text) && !allowed(walker.currentNode.parentElement!)) found.add(text.trim())
  }
  for (const el of document.querySelectorAll('[title], [aria-label], [placeholder]')) {
    for (const name of ['title', 'aria-label', 'placeholder']) {
      const text = el.getAttribute(name) ?? ''
      if (chinese.test(text) && !allowed(el)) found.add(`${name}: ${text}`)
    }
  }
  return [...found]
}

async function visitInEnglish(page: Page, scenario: string) {
  const check = async (where: string) =>
    expect.soft(await page.evaluate(leftoverChinese), `${scenario} ${where}`).toEqual([])
  await startInEnglish(page)
  await page.addInitScript((id) => localStorage.setItem('ai_committee_scenario_v1', id), scenario)
  for (const path of ['overview', 'config', 'cockpit', 'scenarios', 'backtest', 'daily', 'weekly', 'spread-desk', 'trace']) {
    await page.goto(`/${path}`)
    await expect(page.locator('.app-main h1, .app-main h2').first()).toBeVisible({ timeout: 45_000 })
    await expect(page.locator('.loading-block')).toHaveCount(0, { timeout: 45_000 })
    await page.evaluate(() => document.querySelectorAll('details').forEach((d) => { d.open = true }))
    await check(path)
    expect.soft(await page.locator('body').innerText(), path).not.toMatch(/Black-Litterman(?! Model)/)
  }
  await page.locator('.signal-card').first().click()
  await check('信号抽屉')
  await page.keyboard.press('Escape')
  await page.locator('.view-card').first().click()
  await check('观点抽屉')
  await page.keyboard.press('Escape')
  await page.getByRole('button', { name: 'Open Workbench' }).click()
  await check('技术工作台')
  await page.locator('.matrix-trace-link').first().click()
  await expect(page.locator('.trace-view-card.focused')).toBeVisible()
  await check('计算过程与溯源')
}

test('九个页面的英文界面不露中文', async ({ context }) => {
  test.setTimeout(240_000)
  await Promise.all(['recovery_2026', 'stagflation_2022', 'overheat_2025'].map(async (scenario) =>
    visitInEnglish(await context.newPage(), scenario)))
})

test('最终结论在英文界面里写成英文', async ({ page }) => {
  await startInEnglish(page)
  const conclusion = async (scenario: string) => {
    await page.goto('/overview')
    await page.evaluate((id) => localStorage.setItem('ai_committee_scenario_v1', id), scenario)
    await page.goto('/trace')
    await expect(page.locator('.final-copy p')).toBeVisible({ timeout: 45_000 })
    return page.locator('.final-copy p').innerText()
  }
  const stance = String.raw`(?:strong )?(?:over|under)weight [A-Z][\w ]+ \([+−]\d+\.\dpp\)`
  const tilted = new RegExp(String.raw`^Macro regime: \w+; ${stance}(?:[,;] ${stance})*; \d+\.\d% held in cash as a liquidity buffer\.$`)
  for (const scenario of ['recovery_2026', 'stagflation_2022', 'overheat_2025']) {
    expect(await conclusion(scenario), scenario).toMatch(tilted)
  }
  // 观点倾斜压到 0.1%，引擎改说“接近中性”
  await page.route('**/api/decisions/run', (route) =>
    route.continue({ postData: { ...route.request().postDataJSON(), config: { max_view_tilt: 0.001 } } }))
  expect(await conclusion('recovery_2026'))
    .toMatch(/^Macro regime: Recovery; tactical views are close to neutral, .*; \d+\.\d% held in cash as a liquidity buffer\.$/)
  // 五个页面都用同一个组件，没有哪页直接贴原文
  for (const name of readdirSync(fileURLToPath(new URL('../src/pages', import.meta.url)))) {
    expect(src(`pages/${name}`), name).not.toMatch(/>\{\w+\.conclusion\}</)
  }
})
