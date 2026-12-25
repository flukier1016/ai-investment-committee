/**
 * 防线：决策编号的深链接、接口报错与本地存储过期时的页面行为、配置页输入。
 */
import { expect, test, type Page } from '@playwright/test'

const CONFIG_KEY = 'ai_committee_config_v1'

const remember = (page: Page, key: string, value: string) =>
  page.addInitScript(([k, v]) => { if (!sessionStorage.getItem(k)) localStorage.setItem(k, v); sessionStorage.setItem(k, '1') }, [key, value])

/** 让接口先报错，调用返回的函数后恢复正常。 */
async function breakApi(page: Page, url: string, response: { status: number; headers?: Record<string, string>; json?: unknown; body?: string }) {
  let broken = true
  await page.route(url, (route) => (broken ? route.fulfill(response) : route.continue()))
  return () => { broken = false }
}

const lastRun = (page: Page) => page.waitForRequest((r) => r.url().endsWith('/api/decisions/run') && r.method() === 'POST')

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

test('本地保存的配置损坏时页面照常打开', async ({ context }) => {
  for (const [saved, sent] of [
    ['{broken', undefined],
    ['{"principal":null}', undefined],
    // 旧版页面存的、手工改过的：只丢掉不合规的字段
    ['{"rebalance":"daily","target_vol":"abc","risk_caps_wan":[1],"bond_floor":0.3,"horizon":12}', { bond_floor: 0.3 }],
  ] as const) {
    const page = await context.newPage()
    await remember(page, CONFIG_KEY, saved)
    const request = lastRun(page)
    await page.goto('/trace')
    expect((await request).postDataJSON().config).toEqual(sent)
    await expect(page.locator('.summary')).toBeVisible({ timeout: 45_000 })
    await page.goto('/config')
    await expect(page.getByRole('button', { name: '恢复默认' })).toBeVisible({ timeout: 45_000 })
    await page.close()
  }
})

test('保存的配置算不出来时，可以一键改用默认配置', async ({ page }) => {
  await remember(page, CONFIG_KEY, '{"risk_caps_wan":{"retired_asset":100}}')
  await page.goto('/trace')
  const error = page.locator('.error-block')
  await expect(error).toContainText('retired_asset', { timeout: 45_000 })
  await error.getByRole('button', { name: '改用默认配置' }).click()
  await expect(page.locator('.summary')).toBeVisible({ timeout: 45_000 })
  expect(await page.evaluate((key) => localStorage.getItem(key), CONFIG_KEY)).toBeNull()
})

test('已经下线的情景换成默认情景', async ({ page }) => {
  await remember(page, 'ai_committee_scenario_v1', 'retired_1999')
  await page.goto('/trace')
  await expect(page.locator('.summary')).toBeVisible({ timeout: 45_000 })
  await expect(page.locator('.scenario-picker select')).toHaveValue('recovery_2026')
})

test('服务忙时说明原因，情景选择还在，重试后恢复', async ({ page }) => {
  const recover = await breakApi(page, '**/api/decisions/run', { status: 503, json: { detail: '计算繁忙，请稍后再试' } })
  await page.goto('/trace')
  await expect(page.locator('.error-block')).toContainText('计算繁忙，请稍后再试', { timeout: 45_000 })
  await expect(page.locator('.scenario-picker select')).toBeVisible()
  recover()
  await page.getByRole('button', { name: '重试' }).click()
  await expect(page.locator('.summary')).toBeVisible({ timeout: 45_000 })
})

test('情景列表没取到时可以重试', async ({ page }) => {
  const recover = await breakApi(page, '**/api/meta', { status: 502, body: '<html>Bad Gateway</html>' })
  await page.goto('/overview')
  const retry = page.getByRole('button', { name: /情景列表没有加载出来/ })
  await expect(retry).toBeVisible({ timeout: 45_000 })
  recover()
  await retry.click()
  await expect(page.locator('.scenario-picker option')).toHaveCount(3)
})

test('报错跟着界面语言走，不贴网关原文', async ({ page }) => {
  await remember(page, 'ai_committee_lang_v1', 'en')
  await breakApi(page, '**/api/overview?*', { status: 429, headers: { 'Retry-After': '30' }, json: { detail: '计算次数过多' } })
  await breakApi(page, '**/api/weekly-report?*', { status: 502, body: '<html>Bad Gateway</html>' })
  await page.route('**/api/daily?*', (route) => route.abort())
  for (const [path, sentence] of [
    ['/overview', 'too many computations, please slow down; try again in 30 s'],
    ['/weekly', 'the service is temporarily unavailable (502)'],
    ['/daily', 'cannot reach the server, please check your connection'],
  ]) {
    await page.goto(path)
    const error = page.locator('.error-block')
    await expect(error).toContainText(sentence, { timeout: 45_000 })
    expect(await error.innerText()).not.toMatch(/[\u4e00-\u9fff<]/)
  }
})

test('不认识的网址回到决策溯源', async ({ page }) => {
  await page.goto('/traces')
  await expect(page).toHaveURL(/\/trace$/)
  await expect(page.locator('.app-nav')).toBeVisible()
})

test('页面文件没下到时说明原因，重新加载就能打开', async ({ page }) => {
  let missing = true  // 网站更新后，还开着的旧页面会去要已经不在的文件
  await page.route(/\/CockpitPage[^/]*\.(js|tsx)/, (route) => (missing ? route.fulfill({ status: 404 }) : route.continue()))
  await page.goto('/trace')
  await page.locator('.app-nav a', { hasText: '组合驾驶舱' }).click()
  const error = page.locator('.error-block')
  await expect(error).toContainText('没有下载下来', { timeout: 45_000 })
  missing = false
  await error.getByRole('button', { name: '重新加载' }).click()
  await expect(page.locator('.app-card').first()).toBeVisible({ timeout: 45_000 })
})

test('浏览器禁用站点存储时照常打开，语言仍能切换', async ({ page }) => {
  await page.addInitScript(() => Object.defineProperty(window, 'localStorage', {
    get() { throw new DOMException('The operation is insecure.', 'SecurityError') },
  }))
  await page.goto('/overview')
  await expect(page.locator('.app-card').first()).toBeVisible({ timeout: 45_000 })
  await page.locator('.scenario-picker select').selectOption('stagflation_2022')
  await expect(page.getByText('2022年10月14日').first()).toBeVisible({ timeout: 45_000 })
  await page.locator('.pref-btn').nth(1).click()
  await expect(page.locator('.page-head h2')).toHaveText('Overview')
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
  await days.fill('504')
  await days.blur()
  await days.press('ArrowUp')  // 每步 21 个交易日，从现在的值往上加，不从下限数起
  await expect(days).toHaveValue('525')
})

test('敞口上限可以清空重填，填 0 就不持有', async ({ page }) => {
  await page.goto('/config')
  await page.getByRole('button', { name: '新增一行' }).click({ timeout: 45_000 })
  const asset = page.getByLabel('设上限的资产')
  await asset.selectOption('cgb10y_fut')
  const cap = page.getByLabel('10年期国债期货（主力连续）上限（万元）')
  await cap.fill('')
  await cap.pressSequentially('300')
  await expect(cap).toHaveValue('300')
  await cap.fill('0')
  const request = lastRun(page)
  await page.getByRole('button', { name: /重新计算/ }).click()
  expect((await request).postDataJSON().config.risk_caps_wan).toEqual({ cgb10y_fut: 0 })

  await page.getByRole('link', { name: /查看这次计算/ }).click({ timeout: 60_000 })
  await page.getByText('显示全部明细').click({ timeout: 45_000 })
  await expect(page.locator('.detail-table tr', { hasText: '10年期国债期货' }).locator('td').nth(3)).toHaveText('0.0%')

  await page.goto('/config')  // 刷新后这一行还在，可以删掉
  await expect(cap).toHaveValue('0', { timeout: 45_000 })
  await page.getByRole('button', { name: '删除10年期国债期货（主力连续）的上限' }).click()
  await expect(cap).toHaveCount(0)
})

test('结果卡只属于算它的那个情景，链接打开的就是那一份', async ({ page }) => {
  await page.goto('/config')
  await page.getByRole('button', { name: /重新计算/ }).click({ timeout: 45_000 })
  const link = page.getByRole('link', { name: /查看这次计算/ })
  await expect(link).toHaveAttribute('href', /^\/trace\?decision=dec_20260709_recovery_2026_/, { timeout: 60_000 })
  // 算完再改参数，旧结果还在，但要说明它是改之前的；改回去就不用说
  const outdated = page.getByText('在上次计算之后改过')
  await expect(outdated).toHaveCount(0)
  const vol = page.getByLabel(/^目标波动率/)
  await vol.fill('5')
  await expect(outdated).toBeVisible()
  await expect(link).toHaveCount(1)
  await vol.fill('8')
  await expect(outdated).toHaveCount(0)
  await page.locator('.scenario-picker select').selectOption('stagflation_2022')
  await expect(link).toHaveCount(0)
  await expect(outdated).toBeVisible()
})

test('协方差窗口比历史长时，结果里说明没有取满', async ({ page }) => {
  await page.goto('/config')
  const days = page.getByLabel('协方差窗口（交易日）')
  await page.locator('details', { has: days }).locator('summary').click({ timeout: 45_000 })
  await days.fill('2520')
  await page.getByRole('button', { name: /重新计算/ }).click()
  await expect(page.getByText(/只有 \d+ 个交易日的数据，协方差窗口没有取满/)).toBeVisible({ timeout: 60_000 })
})

test('情景回放两边选同一个情景，不说输入指纹不同', async ({ page }) => {
  await page.goto('/scenarios')
  await expect(page.getByText('输入指纹不同')).toBeVisible({ timeout: 45_000 })
  await page.getByLabel('对比情景 other').selectOption('recovery_2026')
  await expect(page.getByText('输入指纹相同，结果也相同')).toBeVisible({ timeout: 45_000 })
  await expect(page.getByText('输入指纹不同')).toHaveCount(0)
})

test('只有改过的配置才算自定义，固定按默认配置算的页面会说明', async ({ page }) => {
  const notice = page.getByRole('note').filter({ hasText: '始终按默认配置计算' })
  await page.goto('/config')
  await page.getByRole('button', { name: /重新计算/ }).click({ timeout: 45_000 })
  await expect(page.getByText(/决策批次/).first()).toBeVisible({ timeout: 60_000 })
  await page.goto('/overview')
  await expect(page.locator('.app-card').first()).toBeVisible({ timeout: 45_000 })
  await expect(notice).toHaveCount(0)

  await page.goto('/config')
  await page.getByLabel(/^目标波动率/).fill('5', { timeout: 45_000 })
  await page.getByRole('button', { name: /重新计算/ }).click()
  await expect(page.getByText(/决策批次/).first()).toBeVisible({ timeout: 60_000 })
  for (const path of ['/overview', '/cockpit', '/scenarios', '/daily', '/weekly', '/spread-desk']) {
    await page.goto(path)
    await expect(notice, path).toBeVisible()
  }
  await page.goto('/trace')
  await expect(page.getByRole('link', { name: '按你保存的配置计算' })).toBeVisible({ timeout: 45_000 })
  await expect(notice).toHaveCount(0)
})

test('问卷每题是一组，读屏能读到题目', async ({ page }) => {
  await page.goto('/config')
  const questions = page.locator('fieldset')
  await expect(questions).toHaveCount(8, { timeout: 45_000 })
  for (const question of await questions.all()) {
    await expect(question.locator('legend')).toHaveText(/\S/)
    await expect(question.getByRole('radio')).toHaveCount(4)
  }
})
