import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { expect, test } from '@playwright/test'
import { repair } from './fixtures'
import { installFixtures } from './support/mock-api'

const source = 'FIXTURE old\n'
const bytes = Buffer.from(`--- a/fixture.txt\n+++ b/fixture.txt\n@@ -1 +1 @@\n-${source}+FIXTURE new\n`)
const digest = createHash('sha256').update(bytes).digest('hex')
const name = 'Download verified patch'

test('legacy fixture remains readable without a download', async ({ page }) => {
  await installFixtures(page)
  await page.goto(`/repairs?id=${repair.id}`)
  await expect(page.getByTestId('repair-handoff')).toContainText('legacy repair record')
  await expect(page.getByText(/Patch \(fixture-generator/)).toBeVisible()
  await expect(page.getByRole('link', { name })).toHaveCount(0)
})

test('repair history opens a digest-pinned download, not regenerated preview bytes', async ({ page }) => {
  await installFixtures(page)
  const endpoint = `/api/v1/repairs/${repair.id}`
  const handoff = {
    available: true, reason: 'ready', bytes: bytes.length, sha256: digest,
    source_sha256: createHash('sha256').update(source).digest('hex'),
    baseline: { passed: 1, failed: 1, errors: 0, skipped: 1 },
    regression: { passed: 2, failed: 0, errors: 0, skipped: 1 },
  }
  // The legacy preview intentionally differs from the download fixture.
  await page.route(`**${endpoint}`, route => route.fulfill({ json: { ...repair, handoff } }))
  await page.goto(`/audits/${repair.task_id}`)
  await page.getByRole('link', { name: 'Repair history' }).click()
  await expect(page.getByText(`Task filter: ${repair.task_id}`)).toBeVisible()
  await page.getByRole('button', { name: /attempt #1/ }).click()
  const link = page.getByRole('link', { name })
  await expect(link).toHaveAttribute('href', `${endpoint}/patch?sha256=${digest}`)
  await expect(page.getByTestId('handoff-before-failed')).toHaveText('1')
  await expect(page.getByTestId('handoff-after-passed')).toHaveText('2')
  await expect(page.getByTestId('handoff-after-skipped')).toHaveText('1')
  for (const width of [1440, 768, 390, 360, 320]) {
    await page.setViewportSize({ width, height: 844 })
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `overflow at ${width}`).toBe(true)
  }
  const download = page.waitForEvent('download')
  await link.click()
  const file = await download
  expect(file.suggestedFilename()).toBe('codesentinel.patch')
  expect(readFileSync(await file.path())).toEqual(bytes)
})
