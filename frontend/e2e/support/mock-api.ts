import type { Page, Route } from '@playwright/test'
import * as fx from '../fixtures'

const JSON_HEADERS = { 'Content-Type': 'application/json', 'X-Fixture-Data': 'true', 'Cache-Control': 'no-store' }

export interface FixtureOptions {
  /** When true every API call answers with the fixture error (503) to exercise error states. */
  fail?: boolean
}

/**
 * Intercept every /api/v1 request in the browser and answer from fixed local fixtures.
 * No real backend is contacted; all responses carry `X-Fixture-Data: true` and `[FIXTURE]` markers.
 */
export async function installFixtures(page: Page, options: FixtureOptions = {}) {
  const state = {
    findings: fx.findings.map((f) => ({ ...f })),
    config: JSON.parse(JSON.stringify(fx.config)) as typeof fx.config,
  }

  const json = (route: Route, body: unknown, status = 200) =>
    route.fulfill({ status, headers: JSON_HEADERS, body: JSON.stringify(body) })

  await page.route('**/api/v1/**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const path = url.pathname
    const method = request.method()

    if (options.fail) return json(route, fx.fixtureError, 503)

    if (path === '/api/v1/health') return json(route, fx.health)
    if (path === '/api/v1/projects' && method === 'POST') {
      const body = request.postDataJSON() as { path?: string; name?: string }
      return json(route, { ...fx.project, id: 'proj-fixture-new', root_path: body.path ?? '/fixtures/new', name: body.name ?? '[FIXTURE] new-repo' }, 201)
    }
    if (path.startsWith('/api/v1/projects/')) return json(route, fx.project)
    if (path === '/api/v1/projects') return json(route, fx.page([fx.project]))

    if (path === '/api/v1/audits' && method === 'POST') return json(route, fx.task, 201)
    if (path.startsWith('/api/v1/audits/') && path.endsWith('/findings')) return json(route, fx.page(state.findings))
    if (path.startsWith('/api/v1/audits/') && path.endsWith('/agents')) return json(route, { items: fx.agents })
    if (path.startsWith('/api/v1/audits/') && path.endsWith('/events')) return json(route, { items: fx.events })
    if (path.startsWith('/api/v1/audits/') && path.endsWith('/resume')) return json(route, fx.task)
    if (path.startsWith('/api/v1/audits/')) return json(route, fx.task)
    if (path === '/api/v1/audits') return json(route, fx.page([fx.task]))

    const findingAction = path.match(/^\/api\/v1\/findings\/([^/]+)\/(status|suppress|repair)$/)
    if (findingAction) {
      const finding = state.findings.find((f) => f.id === findingAction[1]) ?? state.findings[0]
      if (findingAction[2] === 'status') finding.status = 'confirmed'
      if (findingAction[2] === 'suppress') finding.status = 'suppressed'
      if (findingAction[2] === 'repair') {
        return json(route, { finding, outcome: { status: 'succeeded', message: 'fixture repair applied', verified: true } })
      }
      return json(route, finding)
    }
    const findingDetail = path.match(/^\/api\/v1\/findings\/([^/]+)$/)
    if (findingDetail) {
      const finding = state.findings.find((f) => f.id === findingDetail[1])
      return finding ? json(route, finding) : json(route, { error: { code: 'not_found', message: 'fixture finding not found' } }, 404)
    }
    if (path === '/api/v1/findings') {
      const severity = url.searchParams.get('severity') ?? ''
      const search = (url.searchParams.get('search') ?? '').toLowerCase()
      let items = state.findings.filter((f) => !severity || f.severity === severity)
      if (search) items = items.filter((f) => f.title.toLowerCase().includes(search) || f.message.toLowerCase().includes(search))
      return json(route, fx.page(items, items.length))
    }

    if (path === '/api/v1/repairs/repair-fixture-1') return json(route, fx.repair)
    if (path === '/api/v1/repairs') return json(route, fx.page([fx.repair]))

    const exportMatch = path.match(/^\/api\/v1\/reports\/([^/]+)\/export$/)
    if (exportMatch) {
      const format = url.searchParams.get('format') ?? 'markdown'
      if (format === 'json') {
        return route.fulfill({
          status: 200,
          headers: { ...JSON_HEADERS, 'Content-Disposition': 'attachment; filename="fixture-report.json"' },
          body: JSON.stringify({ fixture: true, note: fx.FIXTURE_LABEL, report: fx.report }, null, 2),
        })
      }
      return route.fulfill({
        status: 200,
        headers: { 'Content-Type': 'text/markdown; charset=utf-8', 'X-Fixture-Data': 'true', 'Content-Disposition': 'attachment; filename="fixture-report.md"' },
        body: `# FIXTURE DATA\n\n${fx.FIXTURE_LABEL}\n\n${fx.reportMarkdown}\n`,
      })
    }
    if (path === '/api/v1/reports/by-task/task-fixture-1') return json(route, fx.report)
    if (path.startsWith('/api/v1/reports/by-task/')) return json(route, { error: { code: 'not_found', message: 'fixture report not found for task' } }, 404)
    if (path === '/api/v1/reports/report-fixture-1') return json(route, fx.report)
    if (path === '/api/v1/reports') return json(route, fx.page([fx.report]))

    if (path === '/api/v1/config' && method === 'PUT') {
      const body = request.postDataJSON() as { key: string; value: unknown }
      if (body.key !== 'audit.max_files') return json(route, { error: { code: 'config_error', message: 'fixture: field is locked' } }, 400)
      state.config.audit = { ...state.config.audit, max_files: body.value as number }
      return json(route, state.config)
    }
    if (path === '/api/v1/config') return json(route, state.config)
    if (path === '/api/v1/providers') return json(route, { providers: [], router: {} })
    if (path === '/api/v1/doctor') return json(route, fx.doctor)

    return json(route, fx.page([]))
  })

  // Live task socket is also answered locally so the UI never touches a real WebSocket server.
  const routeWebSocket = (page as unknown as { routeWebSocket?: (url: string, handler: (ws: { send: (data: string) => void; onMessage: (fn: (m: string) => void) => void }) => void) => Promise<void> }).routeWebSocket
  if (typeof routeWebSocket === 'function') {
    await routeWebSocket.call(page, '**/api/v1/ws/tasks/**', (ws) => {
      ws.onMessage(() => {})
      ws.send(JSON.stringify({ kind: 'event', id: 99, type: 'fixture_event', task_id: 'task-fixture-1', payload: { fixture: true, note: 'fixed local fixture event' }, ts: '2026-01-01T00:06:00Z' }))
    })
  }

  return state
}

/** Collect console errors and uncaught page errors for assertions. */
export function trackPageErrors(page: Page): string[] {
  const errors: string[] = []
  page.on('pageerror', (err) => errors.push(`pageerror: ${err.message}`))
  page.on('console', (msg) => {
    if (msg.type() === 'error') errors.push(`console: ${msg.text()}`)
  })
  return errors
}
