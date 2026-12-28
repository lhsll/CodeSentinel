#!/usr/bin/env node
/**
 * Playwright preflight for Linux (no root required).
 *
 * Checks that the Chromium headless shell binary is present and whether its shared library
 * dependencies resolve on this machine. Never installs anything. Exit code 0 = launch prerequisites
 * appear satisfied, 1 = missing libraries, 2 = browser not downloaded.
 */
import { execFileSync, spawnSync } from 'node:child_process'
import { createRequire } from 'node:module'
import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { dirname, join } from 'node:path'

const require = createRequire(import.meta.url)
let browserPath
try {
  const coreEntry = require.resolve('playwright-core')
  const pw = JSON.parse(readFileSync(join(dirname(coreEntry), 'browsers.json'), 'utf8'))
  const shell = pw.browsers.find((b) => b.name === 'chromium-headless-shell')
  const browsersRoot = process.env.PLAYWRIGHT_BROWSERS_PATH || join(homedir(), '.cache', 'ms-playwright')
  const dirs = existsSync(browsersRoot) ? readdirSync(browsersRoot).filter((d) => d.startsWith('chromium_headless_shell-')) : []
  if (dirs.length && shell) {
    const dir = join(browsersRoot, dirs.sort().pop())
    const sub = readdirSync(dir).find((d) => d.startsWith('chrome-headless-shell-')) || 'chrome-headless-shell-linux64'
    const bin = join(dir, sub, 'chrome-headless-shell')
    if (existsSync(bin)) browserPath = bin
  }
  if (!browserPath) {
    console.error(`[playwright:check] Chromium headless shell not found. Run: npx playwright install chromium-headless-shell`)
    process.exit(2)
  }
  console.log('[playwright:check] Chromium headless shell found')
  const ldd = spawnSync('ldd', [browserPath], { encoding: 'utf8' })
  if (ldd.error) {
    console.log('[playwright:check] ldd unavailable; cannot inspect shared libraries')
    process.exit(2)
  }
  const missing = [...new Set((ldd.stdout.match(/^\s*(\S+)\s+=>\s+not found/gm) || []).map((line) => line.trim().split(/\s+/)[0]).map(name => /^[\w.+-]+$/.test(name) ? name : '[private library]'))]
  if (missing.length) {
    console.error(`[playwright:check] missing shared libraries (${missing.length}): ${missing.join(', ')}`)
    console.error('[playwright:check] Playwright cannot launch headless Chromium on this machine without those system libraries.')
    console.error('[playwright:check] With root/sudo run: npx playwright install-deps chromium (or install the packages matching the libraries above), then rerun.')
    process.exit(1)
  }
  console.log('[playwright:check] all shared library dependencies resolved')
  try {
    execFileSync(browserPath, ['--version'], { stdio: 'pipe', timeout: 15_000 })
  } catch {
    console.error('[playwright:check] Chromium failed to start; check permissions and dependencies')
    process.exit(1)
  }
  console.log('[playwright:check] headless shell starts successfully')
  process.exit(0)
} catch {
  console.error('[playwright:check] cannot inspect Playwright installation; check packages and cache access')
  process.exit(2)
}
