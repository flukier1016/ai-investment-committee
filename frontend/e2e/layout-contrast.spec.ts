/**
 * 防线：九个页面的版面与可读性。
 * 1) 手机、平板、笔记本、大屏四档宽度都不横向溢出（藏在屏幕外的溯源抽屉除外）。
 * 2) 日间、夜间两套主题里，文字与底色的对比度都不低于 WCAG AA（正文 4.5:1，大字 3:1）。
 */
import { expect, test, type Page } from '@playwright/test'

const PAGES = ['overview', 'config', 'trace', 'cockpit', 'scenarios', 'backtest', 'daily', 'weekly', 'spread-desk']
const WIDTHS = [390, 820, 1366, 1920]

async function open(page: Page, path: string, theme: 'light' | 'dark') {
  await page.addInitScript((value) => localStorage.setItem('ai_committee_theme_v1', value), theme)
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
      return box.width > 0 && box.right > width + 1 && !e.closest('.drawer') && !scrollable(e)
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

test('九个页面四档宽度都不溢出，日间文字对比度达标', async ({ page }) => {
  test.setTimeout(240_000)
  for (const path of PAGES) {
    await page.setViewportSize({ width: 1366, height: 900 })
    await open(page, path, 'light')
    expect.soft(await page.evaluate(lowContrast), `${path} 日间`).toEqual([])
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: 900 })
      await expect.soft.poll(() => page.evaluate(overflowing), { message: `${path} @ ${width}px` }).toEqual([])
    }
  }
})

test('九个页面夜间文字对比度达标', async ({ page }) => {
  test.setTimeout(240_000)
  for (const path of PAGES) {
    await open(page, path, 'dark')
    expect.soft(await page.evaluate(lowContrast), `${path} 夜间`).toEqual([])
  }
})
