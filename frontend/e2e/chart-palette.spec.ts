/**
 * 防线：五个含 ECharts 的页面（回测 / 组合驾驶舱 / 日更 / 情景 / 利差台）的图表
 * 颜色只能取自 meta.ts 随主题取值的 chartTheme()，不得回退到写死的 hex；尤其禁止旧的
 * 亮色网格线 #dde4db 在暗色主题下刺穿背景。canvas 读不到 CSS 变量，所以 meta.ts 里镜像了
 * 一份两套主题的色值，另有一条用例逐个核对它和 mock.css 一致。
 * 附一条暗色渲染烟测，确保「网格/轴色随主题取值」的重构没有破坏图表渲染本身。
 */
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { expect, test, type Locator } from '@playwright/test'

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
    expect(colors).toHaveLength(15)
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

/** 画布绘图区里接近某个颜色的像素：每行有多少个、占了多少列。 */
const painted = (canvas: Locator, hex: string) => canvas.evaluate((node, color) => {
  const { width, height } = node as HTMLCanvasElement
  const { data } = (node as HTMLCanvasElement).getContext('2d')!.getImageData(0, 0, width, height)
  const rgb = [1, 3, 5].map((i) => parseInt(color.slice(i, i + 2), 16))
  const [left, right, top, bottom] = [60, width - 40, 45, height - 30]
  const rows: number[] = Array(height).fill(0)
  const columns = new Set<number>()
  for (let y = top; y < bottom; y += 1) {
    for (let x = left; x < right; x += 1) {
      const i = (y * width + x) * 4
      if (data[i + 3] > 60 && rgb.every((v, k) => Math.abs(data[i + k] - v) <= 10)) { rows[y] += 1; columns.add(x) }
    }
  }
  return { rows, columns: columns.size / (right - left) }
}, hex)

/** 取 meta.ts 里日间主题的色值。 */
const lightColor = (name: string) =>
  src('meta.ts').match(new RegExp(`light: \\{[^}]*?'?\\b${name}'?: '(#[0-9a-f]{6})'`))![1]

test('回测净值图里五条线都画出来了', async ({ page }) => {
  await page.goto('/backtest')
  const canvas = page.locator('.app-card canvas').first()
  await expect(canvas).toBeVisible({ timeout: 45_000 })
  for (const name of ['bl', 'method-risk-parity', 'muted', 'method-clock', 'cash']) {
    await expect.poll(async () => (await painted(canvas, lightColor(name))).columns, { message: name }).toBeGreaterThan(0.25)
  }
})

test('免交易带画在 1.5%，正好在 1% 和 2% 的中间', async ({ page }) => {
  let band = 0
  await page.route('**/api/daily?*', async (route) => {
    const response = await route.fetch()
    await route.fulfill({ response, json: { ...(await response.json()), no_trade_band: band } })
  })
  const lineY = async (value: number) => {
    band = value
    await page.goto('/daily')
    const canvas = page.locator('.app-card canvas').first()
    await expect(canvas).toBeVisible({ timeout: 45_000 })
    let y = -1
    await expect.poll(async () => {
      const { rows } = await painted(canvas, lightColor('amber'))
      const most = Math.max(...rows)
      y = rows.indexOf(most)
      return most
    }).toBeGreaterThan(100)
    return y
  }
  const [one, onePointFive, two] = [await lineY(0.01), await lineY(0.015), await lineY(0.02)]
  expect(one - two).toBeGreaterThan(20)
  expect(Math.abs(onePointFive - (one + two) / 2)).toBeLessThanOrEqual(1.5)
})

test('免交易带的文字不被曲线穿过', async ({ context }) => {
  await Promise.all(['/daily', '/cockpit'].map(async (path) => {
    const page = await context.newPage()
    await page.goto(path)
    const canvas = page.locator('.app-card', { hasText: '虚线是免交易带' }).locator('canvas')
    await expect(canvas).toBeVisible({ timeout: 45_000 })
    let y = -1
    await expect.poll(async () => {
      const { rows } = await painted(canvas, lightColor('amber'))
      y = rows.indexOf(Math.max(...rows))
      return Math.max(...rows)
    }).toBeGreaterThan(100)
    // 带宽写在绘图区右边：先确认那里确实有字，再数有没有曲线和调仓圆点的颜色
    const count = (hex: string, tolerance: number) => canvas.evaluate((node, { middle, color, near }) => {
      const canvas = node as HTMLCanvasElement
      const { data } = canvas.getContext('2d')!.getImageData(canvas.width - 38, middle - 8, 38, 16)
      const rgb = [1, 3, 5].map((i) => parseInt(color.slice(i, i + 2), 16))
      let hits = 0
      for (let i = 0; i < data.length; i += 4) if (data[i + 3] > 60 && rgb.every((v, k) => Math.abs(data[i + k] - v) <= near)) hits += 1
      return hits
    }, { middle: y, color: hex, near: tolerance })
    await expect.poll(() => count(lightColor('amber'), 40), { message: path }).toBeGreaterThan(40)  // 字比线晚一点淡入
    expect(await count(lightColor('bl'), 40), path).toBe(0)
    expect(await count(lightColor('method-clock'), 10), path).toBe(0)
  }))
})

/** 图表浮出来的提示框：ECharts 把它放在画布那一层的后面。 */
const tooltipOf = (canvas: Locator) => canvas.locator('xpath=../following-sibling::div[last()]')

test('手机上回测图的提示框五条线都在，数字就是当天的', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const { dates, nav } = await (await page.request.post('/api/backtest/run', { data: {}, timeout: 60_000 })).json()
  await page.goto('/backtest')
  const canvas = page.locator('.app-card canvas').first()
  await expect(canvas).toBeVisible({ timeout: 45_000 })
  await canvas.scrollIntoViewIfNeeded()
  const names = { committee: '委员会组合', risk_parity_only: '纯 Risk Parity', bm_6040: '60·40 基准', bm_equal: '等权基准', cash: '现金' }
  for (const x of [90, 170, 250, 330]) {
    await canvas.hover({ position: { x, y: 150 } })
    const tooltip = tooltipOf(canvas)
    await expect(tooltip).toContainText(/\d{4}-\d{2}-\d{2}/)
    const text = (await tooltip.innerText()).replace(/\s+/g, ' ')
    const i = dates.indexOf(text.match(/\d{4}-\d{2}-\d{2}/)![0])
    for (const [key, name] of Object.entries(names)) expect(text, `${dates[i]} ${name}`).toContain(`${name} ${nav[key][i].toFixed(4)}`)
  }
})

test('手机上图表的提示框不出屏', async ({ context }) => {
  await Promise.all(['/scenarios', '/spread-desk', '/daily', '/cockpit'].map(async (path) => {
    const page = await context.newPage()
    await page.setViewportSize({ width: 390, height: 844 })
    await page.goto(path)
    const canvases = page.locator('.app-card canvas')
    await expect(canvases.first()).toBeVisible({ timeout: 45_000 })
    for (const canvas of await canvases.all()) {
      await canvas.scrollIntoViewIfNeeded()
      const { width, height } = (await canvas.boundingBox())!
      for (const share of [0.35, 0.6, 0.85]) {
        await canvas.hover({ position: { x: width * share, y: height * 0.55 } })
        const tooltip = tooltipOf(canvas)
        await expect(tooltip).toHaveCSS('visibility', 'visible')
        await expect.poll(async () => {  // 提示框是滑过去的，等它停下
          const box = (await tooltip.boundingBox())!
          return box.x >= 0 && box.x + box.width <= 390
        }, { message: `${path} ${share}` }).toBe(true)
      }
    }
  }))
})

/** 落在画布最边上一圈像素里的笔画：有就说明文字或图形被画布边缘切掉了。 */
const cutByEdge = (canvas: Locator) => canvas.evaluate((node) => {
  const { width, height } = node as HTMLCanvasElement
  const context = (node as HTMLCanvasElement).getContext('2d')!
  return [[0, 0, 1, height], [width - 1, 0, 1, height], [0, 0, width, 1], [0, height - 1, width, 1]]
    .some(([x, y, w, h]) => context.getImageData(x, y, w, h).data.some((value, i) => i % 4 === 3 && value > 40))
})

test('图表的刻度文字不被画布边缘切掉', async ({ context }) => {
  test.setTimeout(120_000)
  await Promise.all(['/cockpit', '/backtest', '/daily', '/scenarios', '/spread-desk'].map(async (path) => {
    const page = await context.newPage()
    await page.goto(path)
    const charts = page.locator('.app-card canvas')
    await expect(charts.first()).toBeVisible({ timeout: 45_000 })
    for (const width of [390, 820, 1024, 1366, 1440, 1920]) {
      await page.setViewportSize({ width, height: 900 })
      await page.waitForTimeout(400) // 画布跟着容器重画
      for (const chart of await charts.all()) expect.soft(await cutByEdge(chart), `${path} @ ${width}px`).toBe(false)
    }
  }))
})

/** 记下画布上每段文字画在哪里；整块清空时重新记，留下的就是最后一帧。 */
const recordTexts = () => {
  type Box = { text: string; left: number; right: number; top: number; bottom: number }
  const drawn = new Map<HTMLCanvasElement, Box[]>()
  const { fillText, clearRect } = CanvasRenderingContext2D.prototype
  CanvasRenderingContext2D.prototype.fillText = function (text, x, y, ...rest) {
    const m = this.getTransform()
    const size = this.measureText(text)
    const corners = [x - size.actualBoundingBoxLeft, x + size.actualBoundingBoxRight].flatMap((px) =>
      [y - size.actualBoundingBoxAscent, y + size.actualBoundingBoxDescent].map((py) => m.transformPoint({ x: px, y: py })))
    const [xs, ys] = [corners.map((p) => p.x), corners.map((p) => p.y)]
    drawn.get(this.canvas)?.push({ text, left: Math.min(...xs), right: Math.max(...xs), top: Math.min(...ys), bottom: Math.max(...ys) })
    return fillText.call(this, text, x, y, ...rest)
  }
  CanvasRenderingContext2D.prototype.clearRect = function (x, y, width, height) {
    if (width >= this.canvas.width - 1 && height >= this.canvas.height - 1) drawn.set(this.canvas, [])
    return clearRect.call(this, x, y, width, height)
  }
  Object.assign(window, { chartTexts: () => [...drawn].filter(([canvas]) => canvas.isConnected).map(([, texts]) => texts) })
}

test('图表里的文字互不压住', async ({ browser }) => {
  test.setTimeout(150_000)
  for (const lang of ['zh', 'en']) {
    const context = await browser.newContext()
    await context.addInitScript((value) => localStorage.setItem('ai_committee_lang_v1', value), lang)
    await context.addInitScript(recordTexts)
    await Promise.all(['/cockpit', '/backtest', '/daily', '/scenarios', '/spread-desk'].map(async (path) => {
      const page = await context.newPage()
      await page.goto(path)
      await expect(page.locator('.app-card canvas').first()).toBeVisible({ timeout: 45_000 })
      for (const width of [390, 1024, 1366]) {
        await page.setViewportSize({ width, height: 900 })
        await page.waitForTimeout(400)
        const { count, clashes } = await page.evaluate(() => {
          const charts = (window as unknown as { chartTexts: () => { text: string; left: number; right: number; top: number; bottom: number }[][] }).chartTexts()
          // 翻页图例本来就会把放不下的名字裁掉，页码（1/3）旁边的不算
          return { count: charts.flat().length, clashes: charts.flatMap((all) => {
            const texts = all.filter(({ text }) => !/^\d+\/\d+$/.test(text))
            return texts.flatMap((a, i) => texts.slice(i + 1)
              .filter((b) => Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1)
              .map((b) => `${a.text} × ${b.text}`))
          }) }
        })
        expect(count, `${lang} ${path} @ ${width}px 记到了文字`).toBeGreaterThan(8)
        expect.soft(clashes, `${lang} ${path} @ ${width}px`).toEqual([])
      }
    }))
    await context.close()
  }
})
