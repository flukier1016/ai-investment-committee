/**
 * 防线：可访问性与暗色可见性。
 * M4 利差台策略行必须键盘可达且可回车/空格展开，不只鼠标可点。
 * M3 技术工作台 aria-label 走 tf()，读屏在 EN 下不念中文。
 * M1 信号卡与高亮行背景走主题令牌（--surface-*），不写死暗色 rgba（暗色下不可见）。
 * 溯源页的抽屉和工作台：焦点进得去、回得来，工作台打开时背景不可用。
 */
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { expect, test } from '@playwright/test'

const src = (rel: string) =>
  readFileSync(fileURLToPath(new URL(`../src/${rel}`, import.meta.url)), 'utf8')

test('利差台策略行键盘可达并可回车展开（M4）', async ({ page }) => {
  await page.goto('/spread-desk')
  const firstRow = page.locator('tbody tr[tabindex="0"]').first()
  await expect(firstRow).toBeVisible({ timeout: 45_000 })
  await expect(firstRow).toHaveAttribute('aria-expanded', 'false')
  await firstRow.focus()
  await page.keyboard.press('Enter')
  await expect(firstRow).toHaveAttribute('aria-expanded', 'true')
  await expect(page.getByText('近期交易').first()).toBeVisible()
})

test('技术工作台 aria-label 走 tf 而非硬编码中文（M3）', () => {
  const trace = src('pages/TracePage.tsx')
  expect(trace).not.toContain('aria-label="Black-Litterman Model 技术细节"')
  expect(trace).not.toContain('aria-label="技术细节视图"')
  expect(trace).toContain("tf('技术细节视图'")
})

test('信号卡与高亮行背景走主题令牌而非写死 rgba（M1）', () => {
  expect(src('pages/ScenariosPage.tsx')).not.toContain('rgba(29,41,37')
  expect(src('pages/BacktestPage.tsx')).not.toContain('rgba(64, 93, 136')
})

test('工作台打开时背景不可用，Esc 一次只退一层，焦点回到原处', async ({ page }) => {
  await page.goto('/trace')
  await page.locator('.view-card').first().click({ timeout: 45_000 })
  const drawer = page.locator('.drawer')
  const workbench = page.getByRole('dialog', { name: 'Black-Litterman Model 技术细节' })
  await expect(drawer).toBeVisible()
  const opener = page.getByRole('button', { name: '打开技术工作台' })
  await opener.press('Enter')
  await expect(workbench).toBeVisible()
  for (let i = 0; i < 30; i += 1) {
    await page.keyboard.press('Tab')
    expect(await page.evaluate(() => document.activeElement === document.body || !!document.activeElement?.closest('.modal'))).toBe(true)
  }
  await page.keyboard.press('Escape')
  await expect(workbench).toBeHidden()
  await expect(drawer).toBeVisible()
  await expect(opener).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(drawer).toBeHidden()

  await opener.click()
  await expect(workbench).toBeVisible()
  await page.mouse.click(6, 6)  // 点卡片外的半透明底也能关
  await expect(workbench).toBeHidden()

  // 连按两下：浏览器刚关掉工作台、页面还没收到通知时，第二下也要关掉抽屉
  await page.locator('.view-card').first().click()
  await expect(drawer).toBeVisible()
  await opener.press('Enter')
  await expect(workbench).toBeVisible()
  await page.evaluate(() => {
    document.querySelector<HTMLDialogElement>('dialog.modal')!.close()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
  })
  await expect(workbench).toBeHidden()
  await expect(drawer).toBeHidden()
})

test('从抽屉跳到工作台，直接停在这条观点上', async ({ page }) => {
  await page.goto('/trace')
  const cards = page.locator('.view-card').filter({ visible: true })  // 其余的在折叠的类别里
  await expect(cards.first()).toBeVisible({ timeout: 45_000 })
  await cards.last().click()
  const id = (await page.locator('.drawer-body .kv', { hasText: '观点ID' }).innerText()).match(/view_\w+/)![0]
  await page.getByRole('button', { name: '在技术工作台查看完整计算' }).click()
  await expect(page.locator(`#trace-${id}`)).toHaveClass(/focused/)
  await expect(page.locator(`#trace-${id}`)).toBeInViewport()
})
