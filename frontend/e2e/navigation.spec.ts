/**
 * 防线：决策编号的深链接、接口报错与本地存储损坏时的页面行为、配置页数字输入。
 */
import { expect, test } from '@playwright/test'

test('回测调仓日点进去就是当天那次决策的溯源', async ({ page }) => {
  await page.goto('/backtest')
  const link = page.locator('.decision-link').first()
  await expect(link).toBeVisible({ timeout: 45_000 })
  const day = await link.innerText()
  await link.click()
  await expect(page).toHaveURL(/\/trace\?decision=dec_\d{8}_\w+/)
  await expect(page.locator('.summary')).toBeVisible({ timeout: 45_000 })
  await expect(page.locator('.meta .badge').first()).toContainText(day)
  await expect(page.locator('.scenario-picker')).toHaveCount(0)
  await page.getByRole('link', { name: /回到当前情景/ }).click()
  await expect(page).toHaveURL(/\/trace$/)
  await expect(page.locator('.scenario-picker')).toBeVisible({ timeout: 45_000 })
})

test('打不开的决策编号说明原因并给出退路', async ({ page }) => {
  await page.goto('/trace?decision=dec_20260709_recovery_2026_000000000000')
  const error = page.locator('.error-block')
  await expect(error).toBeVisible({ timeout: 45_000 })
  await expect(error).not.toContainText('{')  // 不把接口的 JSON 原样甩给用户
  await error.getByRole('link').click()
  await expect(page.locator('.summary')).toBeVisible({ timeout: 45_000 })
})

test('先发后到的旧响应不会盖掉当前页面', async ({ page }) => {
  const { decision_id } = await (await page.request.post('/api/decisions/run', { data: { scenario_id: 'stagflation_2022' } })).json()
  let answered = false
  await page.route(`**/api/decisions/${decision_id}`, async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 1_500))
    await route.continue()
    answered = true
  })
  await page.goto(`/trace?decision=${decision_id}`)
  await page.locator('.app-nav a', { hasText: '决策溯源' }).click()  // 不等它返回就回到当前情景
  await expect(page.locator('.meta .badge').first()).toContainText('2026年', { timeout: 45_000 })
  await expect.poll(() => answered).toBe(true)
  await page.waitForTimeout(300)
  await expect(page.locator('.meta .badge').first()).toContainText('2026年')
})

test('本地保存的配置损坏时页面照常打开', async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem('ai_committee_config_v1', '{broken'))
  await page.goto('/trace')
  await expect(page.locator('.summary')).toBeVisible({ timeout: 45_000 })
})

test('配置页可以逐字输入数字，离开时才拉回边界', async ({ page }) => {
  await page.goto('/config')
  const days = page.getByLabel('协方差窗口（交易日）')
  await page.locator('details', { has: days }).locator('summary').click({ timeout: 45_000 })  // 高级参数默认折叠
  await days.fill('')
  await days.pressSequentially('300')
  await expect(days).toHaveValue('300')
  await days.fill('5')
  await expect(days).toHaveValue('5')
  await days.blur()
  await expect(days).toHaveValue('120')
})
