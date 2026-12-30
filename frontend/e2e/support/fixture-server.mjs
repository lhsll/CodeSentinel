#!/usr/bin/env node
/**
 * Loopback-only export fixture server for the Playwright suite (127.0.0.1:8767).
 *
 * Chromium downloads bypass page.route interception, so the `vite preview` proxy is pointed at
 * this fixed local fixture server for export URLs. It is NOT a CodeSentinel backend: it only
 * serves static `[FIXTURE]` sample responses and binds exclusively to 127.0.0.1 (never external).
 */
import { createServer } from 'node:http'
import { createHash } from 'node:crypto'

const fixturePatch = '--- a/fixture.txt\n+++ b/fixture.txt\n@@ -1 +1 @@\n-FIXTURE old\n+FIXTURE new\n'
const digest = createHash('sha256').update(fixturePatch).digest('hex')

const HOST = '127.0.0.1'
const PORT = Number(process.env.FIXTURE_SERVER_PORT ?? 8767)
const LABEL = 'FIXTURE DATA — static local samples served by the loopback fixture server; not a live API'

const reportMarkdown = ['# FIXTURE Report (fixed local sample)', '', 'Static fixture markdown. **Not a live API response.**', '', '| Metric | Value |', '| --- | --- |', '| Findings | 2 |'].join('\n')

const server = createServer((req, res) => {
  const url = new URL(req.url ?? '/', `http://${HOST}:${PORT}`)
  const base = { 'X-Fixture-Data': 'true', 'Cache-Control': 'no-store' }
  if (url.pathname === '/api/v1/repairs/repair-fixture-1/patch' && url.search === `?sha256=${digest}`) {
    res.writeHead(200, { ...base, 'Content-Type': 'text/x-diff', 'Content-Disposition': 'attachment; filename="codesentinel.patch"' })
    res.end(fixturePatch)
    return
  }
  if (url.pathname === '/api/v1/health') {
    res.writeHead(200, { ...base, 'Content-Type': 'application/json' })
    res.end(JSON.stringify({ status: 'ok', version: '0.3.0-fixture', database: 'ok', providers_available: ['fixture-provider'], time: '2026-01-01T00:00:00Z' }))
    return
  }
  const exportMatch = url.pathname.match(/^\/api\/v1\/reports\/([^/]+)\/export$/)
  if (exportMatch) {
    const format = url.searchParams.get('format') ?? 'markdown'
    if (format === 'json') {
      res.writeHead(200, { ...base, 'Content-Type': 'application/json', 'Content-Disposition': 'attachment; filename="codesentinel-report-fixture.json"' })
      res.end(JSON.stringify({ fixture: true, note: LABEL, report_id: exportMatch[1], markdown: reportMarkdown }, null, 2))
      return
    }
    res.writeHead(200, { ...base, 'Content-Type': 'text/markdown; charset=utf-8', 'Content-Disposition': 'attachment; filename="codesentinel-report-fixture.md"' })
    res.end(`# FIXTURE DATA\n\n${LABEL}\n\n${reportMarkdown}\n`)
    return
  }
  res.writeHead(404, { ...base, 'Content-Type': 'application/json' })
  res.end(JSON.stringify({ error: { code: 'fixture_not_found', message: 'Loopback fixture server only serves export endpoints (not a live API)' } }))
})

server.listen(PORT, HOST, () => {
  console.log(`[fixture-server] ${LABEL} — listening on http://${HOST}:${PORT}`)
})
