import { readFileSync } from 'node:fs'
import { test, expect } from '@playwright/test'
import { installFixtures, trackPageErrors } from './support/mock-api'

/**
 * Browser regression suite for the eight CodeSentinel pages.
 *
 * IMPORTANT: every API response comes from fixed local fixtures intercepted with `page.route`
 * (see e2e/fixtures.ts). These tests do NOT contact a real backend, do NOT use production APIs and
 * never claim fixture data is a live interface. All fixture entities are labelled `[FIXTURE]`.
 */

const ROUTES = [
  { name: 'Dashboard', path: '/' },
  { name: 'Projects', path: '/projects' },
  { name: 'Audit Center', path: '/audits' },
  { name: 'Audit detail', path: '/audits/task-fixture-1' },
  { name: 'Findings', path: '/findings' },
  { name: 'Repair Center', path: '/repairs' },
  { name: 'Reports', path: '/reports' },
  { name: 'Agent Monitor', path: '/agents' },
  { name: 'Settings', path: '/settings' },
]

const FIXTURE_ERROR_TEXT = 'Fixture API deliberately unavailable (fixed local fixture, not a live API)'

test.describe('fixture-backed smoke', () => {
  for (const route of ROUTES) {
    test(`${route.name} renders fixture data without runtime errors`, async ({ page }) => {
      const errors = trackPageErrors(page)
      await installFixtures(page)
      await page.goto(route.path)
      await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
      await expect(page.getByRole('main')).toBeVisible()
      // Fixture data is explicitly labelled, so the page text must mention "fixture".
      await expect(page.locator('body')).toContainText(/fixture/i)
      // The live task socket is optional in this environment; ignore only websocket transport noise.
      const unexpected = errors.filter((e) => !/websocket/i.test(e))
      expect(unexpected).toEqual([])
    })
  }
})

test.describe('page interactions', () => {
  test('Dashboard validates input and navigates to the fixture audit detail', async ({ page }) => {
    await installFixtures(page)
    await page.goto('/')
    await expect(page.getByRole('heading', { name: 'Recent audits' })).toBeVisible()
    await page.getByRole('button', { name: 'Run audit' }).click()
    await expect(page.getByRole('alert')).toContainText('Enter a project path on the server filesystem.')
    await page.getByLabel('Project path').fill('/fixtures/new-project')
    await page.getByRole('button', { name: 'Run audit' }).click()
    await expect(page).toHaveURL(/\/audits\/task-fixture-1$/)
    await expect(page.getByRole('progressbar', { name: 'Workflow progress' })).toHaveAttribute('aria-valuenow', '13')
    await expect(page.getByText('fixture analyzer timeout')).toBeVisible()
    await expect(page.getByText('task_completed')).toBeVisible()
    await expect(page.getByText('mode: audit_fix')).toBeVisible()
  })

  test('Projects validates registration and opens fixture project details', async ({ page }) => {
    await installFixtures(page)
    await page.goto('/projects')
    await expect(page.getByRole('button', { name: 'Audit [FIXTURE] demo-repo' })).toBeVisible()
    await page.getByRole('button', { name: 'Register' }).click()
    await expect(page.getByRole('alert')).toContainText('Enter a project path on the server filesystem.')
    await page.getByRole('button', { name: '[FIXTURE] demo-repo', exact: true }).click()
    await expect(page.getByText('Project detail — [FIXTURE] demo-repo')).toBeVisible()
    await expect(page.getByText('vitest')).toBeVisible()
    await expect(page.getByRole('button', { name: '[FIXTURE] demo-repo', exact: true })).toHaveAttribute('aria-expanded', 'true')
  })

  test('Findings are keyboard selectable, confirmable and filterable', async ({ page }) => {
    await installFixtures(page)
    await page.goto('/findings')
    const first = page.getByRole('button', { name: '[FIXTURE] Off-by-one in pagination helper' })
    await expect(first).toBeVisible()
    await first.focus()
    await page.keyboard.press('Enter')
    await expect(page.getByRole('heading', { level: 3, name: '[FIXTURE] Off-by-one in pagination helper' })).toBeVisible()
    await expect(first).toHaveAttribute('aria-pressed', 'true')
    await page.getByRole('button', { name: 'Confirm' }).click()
    await expect(page.getByText('Finding confirmed')).toBeVisible()
    await page.getByLabel('Severity').selectOption('P2')
    await expect(page.getByRole('button', { name: '[FIXTURE] Off-by-one in pagination helper' })).toHaveCount(0)
    await expect(page.getByRole('button', { name: '[FIXTURE] Redundant array copy in hot loop' })).toBeVisible()
  })

  test('Repair Center shows fixture patch, tests and review checks', async ({ page }) => {
    await installFixtures(page)
    await page.goto('/repairs')
    const attempt = page.getByRole('button', { name: /attempt #1/ })
    await attempt.click()
    await expect(attempt).toHaveAttribute('aria-pressed', 'true')
    await expect(page.getByText(/Patch \(fixture-generator/)).toBeVisible()
    await expect(page.getByText('tests pass')).toBeVisible()
    await expect(page.getByText('patch scoped')).toBeVisible()
    await expect(page.getByText('unit')).toBeVisible()
  })

  test('Reports sanitize fixture markdown and allow markdown download', async ({ page }) => {
    await installFixtures(page)
    await page.goto('/reports?task=task-fixture-1')
    await expect(page.getByRole('heading', { name: 'Report report-fixture-1' })).toBeVisible()
    const report = page.locator('.report-md')
    await expect(report.getByRole('heading', { level: 3, name: 'FIXTURE Report (fixed local sample)' })).toBeVisible()
    await expect(page.getByRole('heading', { level: 1 })).toHaveCount(1)
    await expect(page.getByRole('heading', { level: 1, name: 'Reports', exact: true })).toBeVisible()
    await expect(report.locator('img')).toHaveCount(0)
    await expect(report.locator('script')).toHaveCount(0)
    await expect(report.locator('img[onerror]')).toHaveCount(0)
    await expect(report.locator('a', { hasText: 'unsafe link' })).not.toHaveAttribute('href', /javascript:/i)
    expect(await page.evaluate(() => (window as unknown as Record<string, unknown>).__fixtureXss)).toBeUndefined()
    const [download] = await Promise.all([
      page.waitForEvent('download'),
      page.getByRole('link', { name: 'Download report as Markdown' }).click(),
    ])
    expect(download.suggestedFilename()).toBe('codesentinel-report-fixture.md')
    const filePath = await download.path()
    expect(filePath).toBeTruthy()
    const content = readFileSync(filePath as string, 'utf8')
    expect(content).toContain('FIXTURE DATA')
    expect(content).toContain('not a live API')
  })

  test('Agent Monitor and Settings work against fixture data', async ({ page }) => {
    await installFixtures(page)
    await page.goto('/agents')
    await expect(page.getByLabel('Audit task')).toHaveValue('task-fixture-1')
    await expect(page.getByText('[FIXTURE] correctness-reviewer')).toBeVisible()
    await expect(page.getByText('fixture provider unavailable')).toBeVisible()
    await expect(page.getByText('1,500')).toBeVisible()

    await page.goto('/settings')
    const input = page.getByRole('textbox', { name: 'max_files' })
    await expect(input).toHaveValue('100')
    await input.fill('abc')
    await page.getByRole('button', { name: 'Save max_files' }).click()
    await expect(page.getByText('Expected a number')).toBeVisible()
    await input.fill('55')
    await page.getByRole('button', { name: 'Save max_files' }).click()
    await expect(page.getByText('saved')).toBeVisible()
    await expect(input).toHaveValue('55')
    await expect(page.getByLabel('allow_network')).toBeDisabled()
    await expect(page.getByLabel('require_review')).toBeDisabled()
    await expect(page.getByLabel(/Contact model providers/)).not.toBeChecked()
    const diagnostic = page.waitForRequest(req => req.url().includes('/api/v1/doctor?'))
    await page.getByRole('button', { name: 'Run doctor' }).click()
    expect(new URL((await diagnostic).url()).searchParams.get('check_providers')).toBe('false')
    await expect(page.getByText('fixture database reachable')).toBeVisible()
  })
})

test.describe('error states', () => {
  for (const route of ROUTES) {
    test(`${route.name} shows an error alert with retry when the fixture API fails`, async ({ page }) => {
      await installFixtures(page, { fail: true })
      await page.goto(route.path)
      await expect(page.getByRole('alert').first()).toContainText(FIXTURE_ERROR_TEXT)
      await expect(page.getByRole('button', { name: 'Retry' }).first()).toBeVisible()
    })
  }
})

test.describe('accessibility and responsive layout', () => {
  for (const route of ROUTES) {
    test(`${route.name} exposes landmarks, touch-sized navigation and no horizontal overflow`, async ({ page }) => {
      await installFixtures(page)
      await page.goto(route.path)
      await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
      await expect(page.getByRole('link', { name: 'Skip to main content' })).toHaveAttribute('href', '#main-content')
      const nav = page.getByRole('navigation', { name: 'Primary navigation' })
      await expect(nav.getByRole('link')).toHaveCount(8)
      const heights = await nav.getByRole('link').evaluateAll((els) => els.map((el) => el.getBoundingClientRect().height))
      for (const height of heights) expect(height).toBeGreaterThanOrEqual(44)
      await expect(page.getByRole('main')).toBeVisible()
      const overflow = await page.evaluate(() => ({
        scrollWidth: document.documentElement.scrollWidth,
        clientWidth: document.documentElement.clientWidth,
      }))
      expect(overflow.scrollWidth).toBeLessThanOrEqual(overflow.clientWidth + 1)
    })
  }

  test('keyboard focus reaches the skip link and the main landmark', async ({ page }) => {
    await installFixtures(page)
    await page.goto('/')
    await page.keyboard.press('Tab')
    await expect(page.getByRole('link', { name: 'Skip to main content' })).toBeFocused()
  })
})
