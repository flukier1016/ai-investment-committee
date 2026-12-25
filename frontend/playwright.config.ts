import { defineConfig } from '@playwright/test'

// Playwright 自己启动后端 8000 和前端 5173。端口上已有服务时会直接复用：
// 如果那是 make dev 起的后端，整套用例会撞上公开演示的限流（429），先关掉它。
export default defineConfig({
  testDir: './e2e',
  timeout: 60_000,
  retries: 0,
  use: {
    baseURL: process.env.E2E_BASE_URL ?? 'http://localhost:5173',
    viewport: { width: 1600, height: 1000 },
  },
  webServer: [
    {
      command: 'cd ../backend && uv run uvicorn app.main:app --port 8000',
      // 全部用例来自同一地址，会用满公开演示的限流；限流本身由后端 test_public_guard.py 覆盖
      env: { AIC_POST_LIMIT_PER_CLIENT: '2000', AIC_POST_LIMIT_PER_HOUR: '5000' },
      url: 'http://localhost:8000/api/health',
      reuseExistingServer: true,
      timeout: 30_000,
    },
    {
      command: 'npm run dev -- --port 5173 --strictPort',
      url: 'http://localhost:5173',
      reuseExistingServer: true,
      timeout: 30_000,
    },
  ],
})
