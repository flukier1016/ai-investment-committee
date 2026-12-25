// 重拍 README 用的截图，写进 docs/images/。改了界面或数值口径之后跑一遍。
// 用法：先 make build && make backend，再 node scripts/capture_screenshots.mjs [baseURL] [图名…]，不写图名就全拍
// 本机没装 Playwright 自带的浏览器时，前面加 PW_CHANNEL=chrome 用已安装的 Chrome
import { chromium } from '@playwright/test'
import { fileURLToPath } from 'node:url'

const [, , base = 'http://127.0.0.1:8000', ...only] = process.argv
const outDir = fileURLToPath(new URL('../../docs/images/', import.meta.url))
const desktop = { width: 1440, height: 900 }
const phone = { width: 390, height: 844 }

// 文件名 → 页面、窗口、语言；英文版给 README.md 用
const shots = [
  ['trace', '/trace', desktop, 'zh'],
  ['overview', '/overview', desktop, 'zh'],
  ['cockpit', '/cockpit', desktop, 'zh'],
  ['backtest', '/backtest', desktop, 'zh'],
  ['spread', '/spread-desk', desktop, 'zh'],
  ['mobile', '/trace', phone, 'zh'],
  ['trace.en', '/trace', desktop, 'en'],
  ['cockpit.en', '/cockpit', desktop, 'en'],
  ['backtest.en', '/backtest', desktop, 'en'],
]

const browser = await chromium.launch({ channel: process.env.PW_CHANNEL })
for (const [name, path, viewport, lang] of shots) {
  if (only.length > 0 && !only.includes(name)) continue
  const context = await browser.newContext({ viewport, deviceScaleFactor: 2, colorScheme: 'light' })
  await context.addInitScript((value) => localStorage.setItem('ai_committee_lang_v1', value), lang)
  const page = await context.newPage()
  await page.goto(`${base}${path}`, { waitUntil: 'networkidle' })
  await page.locator('.app-main h1, .app-main h2').first().waitFor({ timeout: 60_000 })
  await page.waitForFunction(() => !document.querySelector('.loading-block, .error-block'), null, { timeout: 60_000 })
  await page.waitForTimeout(1500) // 等图表动画走完
  await page.screenshot({ path: `${outDir}${name}.jpg`, type: 'jpeg', quality: 82 })
  console.log(`${name}.jpg`)
  await context.close()
}
await browser.close()
