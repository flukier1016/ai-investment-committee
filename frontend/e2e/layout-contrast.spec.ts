/**
 * 防线：九个页面的版面与可读性。
 * 1) 手机、平板、笔记本、大屏四档宽度都不横向溢出，文字不被裁掉，也不被别的元素盖住。
 * 2) 日间、夜间两套主题里，文字与底色的对比度都不低于 WCAG AA（正文 4.5:1，大字 3:1）。
 * 中文配日间、英文配夜间各走一遍：英文更长，容易放不下。
 */
import { expect, test, type Page } from '@playwright/test'

const PAGES = ['overview', 'config', 'trace', 'cockpit', 'scenarios', 'backtest', 'daily', 'weekly', 'spread-desk']
const WIDTHS = [390, 820, 1366, 1920]

async function open(page: Page, path: string, theme: 'light' | 'dark', lang: 'zh' | 'en') {
  await page.addInitScript(([t, l]) => {
    localStorage.setItem('ai_committee_theme_v1', t)
    localStorage.setItem('ai_committee_lang_v1', l)
  }, [theme, lang])
  await page.goto(`/${path}`)
  await expect(page.locator('html')).toHaveAttribute('data-theme', theme)
  await expect(page.locator('main :is(.app-card, .panel)').first()).toBeVisible({ timeout: 45_000 })
  await expect(page.locator('.loading-block')).toHaveCount(0, { timeout: 45_000 })
}

/** 右边缘超出视口、又不在可横向滚动容器里的元素。 */
const overflowing = () => {
  const width = document.documentElement.clientWidth
  const scrollable = (e: Element) => {
    for (let n = e.parentElement; n && n !== document.body; n = n.parentElement) {
      if (/auto|scroll/.test(getComputedStyle(n).overflowX)) return true
    }
    return false
  }
  return [...document.body.querySelectorAll('*')]
    .filter((e) => {
      const box = e.getBoundingClientRect()
      return box.width > 0 && box.right > width + 1 && !scrollable(e)
    })
    .map((e) => `${e.tagName.toLowerCase()}.${e.className} 右边缘 ${Math.round(e.getBoundingClientRect().right)} > ${width}`)
}

/** 每段可见文字与它实际底色的对比度，返回不达标的。 */
const lowContrast = () => {
  type Rgba = [number, number, number, number]
  const parse = (color: string): Rgba => {
    const [r, g, b, a = 1] = (color.match(/[\d.]+/g) ?? ['0', '0', '0', '0']).map(Number)
    return [r, g, b, a]
  }
  const over = (top: Rgba, under: Rgba): Rgba => {
    const mix = (i: number) => top[i] * top[3] + under[i] * (1 - top[3])
    return [mix(0), mix(1), mix(2), 1]
  }
  const luminance = (color: Rgba) => {
    const [r, g, b] = color.slice(0, 3).map((v) => v / 255)
      .map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b
  }
  const failures: string[] = []
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
  while (walker.nextNode()) {
    const text = walker.currentNode.textContent?.trim()
    const element = walker.currentNode.parentElement
    if (!text || !element) continue
    const box = element.getBoundingClientRect()
    const style = getComputedStyle(element)
    if (!box.width || !box.height || style.visibility === 'hidden') continue
    const layers: Rgba[] = []
    let opacity = 1
    for (let n: Element | null = element; n; n = n.parentElement) {
      const s = getComputedStyle(n)
      opacity *= Number(s.opacity)
      const background = parse(s.backgroundColor)
      if (background[3] > 0 && layers.at(-1)?.[3] !== 1) layers.push(background)
    }
    if (opacity === 0) continue
    const background = layers.reduceRight((under, layer) => over(layer, under), [255, 255, 255, 1] as Rgba)
    const ink = parse(style.color)
    const [bright, dim] = [luminance(over([ink[0], ink[1], ink[2], ink[3] * opacity], background)), luminance(background)]
      .sort((a, b) => b - a)
    const ratio = (bright + 0.05) / (dim + 0.05)
    const size = parseFloat(style.fontSize)
    const large = size >= 24 || (size >= 18.66 && Number(style.fontWeight) >= 700)
    if (ratio < (large ? 3 : 4.5)) failures.push(`${ratio.toFixed(2)} ${element.tagName.toLowerCase()}.${element.className} “${text.slice(0, 20)}”`)
  }
  return [...new Set(failures)]
}

/** 看不全的文字：被自己的框裁掉一截，或者首尾被别的元素盖住。视口要先拉到整页高。 */
const cutOff = () => {
  const problems: string[] = []
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
  while (walker.nextNode()) {
    const node = walker.currentNode
    const element = node.parentElement
    if (!node.textContent?.trim() || !element?.checkVisibility()) continue
    let clip = [0, document.documentElement.clientWidth]
    let scrolls = false
    for (let n: Element | null = element; n && n !== document.body; n = n.parentElement) {
      const overflow = getComputedStyle(n).overflowX
      if (/auto|scroll/.test(overflow)) scrolls = true
      const box = n.getBoundingClientRect()
      if (overflow === 'hidden') clip = [Math.max(clip[0], box.left), Math.min(clip[1], box.right)]
    }
    if (scrolls) continue  // 可以横向滚动的表格，划过去就看得到
    const range = document.createRange()
    range.selectNodeContents(node)
    for (const box of range.getClientRects()) {
      const name = `${element.tagName.toLowerCase()}.${element.className} “${node.textContent.trim().slice(0, 24)}”`
      if (box.left < clip[0] - 1 || box.right > clip[1] + 1) { problems.push(`被裁 ${name}`); break }
      const covered = box.width > 6 && [box.left + 3, box.right - 3].some((x) => {
        const top = document.elementFromPoint(x, (box.top + box.bottom) / 2)
        return top !== null && !top.contains(element) && !element.contains(top)
      })
      if (covered) { problems.push(`被盖 ${name}`); break }
    }
  }
  return [...new Set(problems)]
}

async function inspectEveryPage(page: Page, theme: 'light' | 'dark', lang: 'zh' | 'en') {
  test.setTimeout(240_000)
  for (const path of PAGES) {
    await page.setViewportSize({ width: 1366, height: 900 })
    await open(page, path, theme, lang)
    expect.soft(await page.evaluate(lowContrast), `${path} 对比度`).toEqual([])
    expect.soft(await page.locator('body').innerText(), `${path} 不写 -0`).not.toMatch(/[-−]0(\.0+)?(%|个百分点|pp|基点| ?bp)/)
    for (const width of WIDTHS) {
      const where = { message: `${path} @ ${width}px`, timeout: 3_000 }
      await page.setViewportSize({ width, height: 900 })
      await expect.soft.poll(() => page.evaluate(overflowing), where).toEqual([])
      await page.setViewportSize({ width, height: await page.evaluate(() => document.documentElement.scrollHeight) })
      await expect.soft.poll(() => page.evaluate(cutOff), where).toEqual([])
    }
  }
}

test('九个页面四档宽度都不溢出，日间文字对比度达标', ({ page }) => inspectEveryPage(page, 'light', 'zh'))

test('九个页面夜间文字对比度达标', ({ page }) => inspectEveryPage(page, 'dark', 'en'))

test('往下翻页时侧栏留在原处', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 900 })
  await open(page, 'trace', 'light', 'zh')
  await page.evaluate(() => window.scrollTo(0, 2_000))
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(1_500)
  expect((await page.locator('.app-nav').boundingBox())!.y).toBe(0)
})

test('手机上：质询正文看得到，标题不压住层号，明细表横向滑动时资产名留着', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await open(page, 'trace', 'light', 'zh')
  await expect(page.locator('.committee-grid summary').first()).toContainText('是否低估了该观点')
  for (const heading of await page.locator('.section > h2').all()) {
    const gap = await heading.evaluate((h2) => {
      const range = document.createRange()
      range.selectNodeContents(h2)
      const section = h2.parentElement!
      const step = getComputedStyle(section, '::before')
      const stepLeft = section.getBoundingClientRect().right - parseFloat(step.right) - parseFloat(step.width)
      return stepLeft - Math.max(...[...range.getClientRects()].map((box) => box.right))
    })
    expect(gap).toBeGreaterThan(0)
  }
  const table = page.locator('.detail-table').first()
  const name = table.locator('tbody td').first()
  const before = (await name.boundingBox())!.x
  await table.evaluate((node) => { node.scrollLeft = 150 })
  expect(await table.evaluate((node) => node.scrollLeft)).toBeGreaterThan(100)
  expect((await name.boundingBox())!.x).toBeCloseTo(before, 0)
})

test('明细表展开后整张都看得到，不用在小框里滚', async ({ page }) => {
  await open(page, 'trace', 'light', 'zh')
  const table = page.locator('.detail-table')
  const hidden = () => table.evaluate((node) => node.scrollHeight - node.clientHeight)
  expect(await hidden()).toBeLessThanOrEqual(1)
  await page.getByRole('button', { name: '显示全部明细' }).click()
  await expect(table.locator('tbody tr')).toHaveCount(27)
  expect(await hidden()).toBeLessThanOrEqual(1)
})

test('涨跌幅按显示的位数是零，就不标红绿', async ({ page }) => {
  await page.route('**/api/daily?*', async (route) => {
    const response = await route.fetch()
    const body = await response.json()
    await route.fulfill({ response, json: { ...body, held_weights: Object.fromEntries(
      Object.entries(body.ideal_weights as Record<string, number>).map(([id, weight], i) => [id, weight + (i % 2 ? 0.00004 : -0.00004)])) } })
  })
  await open(page, 'daily', 'light', 'zh')
  const cells = page.locator('.data-table tbody td:last-child')
  await expect(cells.first()).toHaveText('0.00%')
  for (const cell of await cells.all()) {
    await expect(cell).toHaveText('0.00%')
    await expect(cell).not.toHaveClass(/pos|neg/)
  }
})

test('观点矩阵滑动时标题栏、资产名和观点名都看得到，换标签从头看起', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 800 })
  await open(page, 'trace', 'light', 'zh')
  await page.getByRole('button', { name: '打开技术工作台' }).click()
  await page.getByRole('tab', { name: '计算过程与溯源' }).click()
  await page.locator('.trace-view-card').last().scrollIntoViewIfNeeded()
  await page.getByRole('tab', { name: '观点矩阵' }).click()
  await expect(page.locator('.matrix-intro')).toBeInViewport()

  // 滑到最右下角：那一格属于哪个资产、哪条观点，还得看得出来
  await page.locator('.wide-matrix tbody td').last().scrollIntoViewIfNeeded()
  for (const selector of ['.modal-head b', '.wide-matrix .matrix-asset-head', '.wide-matrix tbody .matrix-row-label b']) {
    const uncovered = await page.locator(selector).last().evaluate((node) => {
      const box = node.getBoundingClientRect()
      return node.contains(document.elementFromPoint(box.x + 8, box.y + box.height / 2))
    })
    expect(uncovered, selector).toBe(true)
  }
})

test('命中率还在算的时候，驾驶舱的版面已经定好', async ({ page }) => {
  for (const [width, lang, title] of [[1366, 'zh', '净值走势（模拟期）'], [390, 'zh', '净值走势（模拟期）'], [390, 'en', 'NAV Trend (Simulated Period)']] as const) {
    let answer = () => {}
    const computed = new Promise<void>((resolve) => { answer = resolve })
    await page.unrouteAll()
    await page.route('**/api/outcomes**', async (route) => { await computed; await route.continue() })
    await page.setViewportSize({ width, height: 900 })
    await open(page, 'cockpit', 'light', lang)
    const chart = page.locator('.app-card', { has: page.getByRole('heading', { name: title }) })
    await expect(page.getByRole('status')).toBeVisible()
    const before = (await chart.boundingBox())!
    answer()
    await expect(page.locator('.app-card[aria-busy="false"]')).toBeVisible({ timeout: 45_000 })
    await expect(page.getByRole('status')).toHaveCount(0)
    const after = (await chart.boundingBox())!
    expect(Math.abs(after.x - before.x) + Math.abs(after.y - before.y), `${width} ${lang}`).toBeLessThan(8)  // 数字和汉字混排，行高差几个像素
  }
})

test('手机上新增的上限行、展开的交易明细都在屏幕里', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('ai_committee_lang_v1', 'en'))
  await page.setViewportSize({ width: 390, height: 844 })
  /** 元素右边缘离所在卡片内容区右边缘还有多远，负数就是被切掉。 */
  const room = (selector: string) => page.locator(selector).last().evaluate((node) => {
    const card = node.closest('.app-card')!
    return card.getBoundingClientRect().right - parseFloat(getComputedStyle(card).paddingRight) - node.getBoundingClientRect().right
  })
  await page.goto('/config')
  await page.getByRole('button', { name: '+ Add Row' }).click()
  await expect(page.getByRole('button', { name: /^Remove the cap for/ })).toBeVisible()
  expect(await room('button[aria-label^="Remove the cap for"]')).toBeGreaterThanOrEqual(-0.5)

  await page.goto('/spread-desk')
  await page.locator('tbody tr[tabindex="0"]').first().click()
  await expect(page.locator('.row-detail table')).toBeVisible()
  expect(await room('.row-detail tbody td:last-child')).toBeGreaterThanOrEqual(-0.5)
})
