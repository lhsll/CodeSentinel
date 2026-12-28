import { defineConfig } from '@playwright/test'

const PORT = Number(process.env.E2E_PORT ?? 4173)
const FIXTURE_PORT = Number(process.env.E2E_FIXTURE_PORT ?? 8767)
const BASE_URL = `http://127.0.0.1:${PORT}`

/**
 * Browser regression configuration.
 *
 * Tests run against the built frontend served by `vite preview` on localhost and intercept every
 * `/api/v1/**` call with fixed local fixtures (see e2e/fixtures.ts). No backend or account is used.
 *
 * Browser binaries are installed with `npx playwright install chromium-headless-shell` and can be
 * placed in a custom directory with `PLAYWRIGHT_BROWSERS_PATH`.
 */
export default defineConfig({
  testDir: './e2e',
  outputDir: './test-results',
  timeout: 30_000,
  expect: { timeout: 7_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [['list']],
  use: {
    baseURL: BASE_URL,
    trace: 'off',
    screenshot: 'off',
    video: 'off',
    acceptDownloads: true,
  },
  webServer: [
    {
      // Loopback-only fixed export fixture server (Chromium download requests bypass page.route).
      command: 'node e2e/support/fixture-server.mjs',
      url: `http://127.0.0.1:${FIXTURE_PORT}/api/v1/health`,
      env: { FIXTURE_SERVER_PORT: String(FIXTURE_PORT) },
      reuseExistingServer: false,
      timeout: 30_000,
    },
    {
      command: `VITE_API_TARGET=http://127.0.0.1:${FIXTURE_PORT} npm run preview -- --host 127.0.0.1 --port ${PORT} --strictPort`,
      url: BASE_URL,
      reuseExistingServer: false,
      timeout: 60_000,
    },
  ],
  projects: [
    {
      name: 'desktop-chromium',
      use: { browserName: 'chromium', viewport: { width: 1280, height: 900 } },
    },
    {
      name: 'mobile-chromium',
      use: {
        browserName: 'chromium',
        viewport: { width: 412, height: 915 },
        deviceScaleFactor: 2.625,
        isMobile: true,
        hasTouch: true,
      },
    },
  ],
})
