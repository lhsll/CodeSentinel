import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Report, ReportComparison, ReportComparisonItem, SnapshotHit } from '../api/types'
import { ReportsPage } from '../pages/Reports'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function report(id: string, overrides: Partial<Report> = {}): Report {
  return {
    id,
    task_id: `task-${id}`,
    format: 'markdown',
    path: null,
    created_at: '2026-01-01T00:00:00Z',
    summary: { total_findings: 1 },
    project_name: 'Demo project',
    project_id: 'proj-1',
    task_status: 'completed',
    markdown: `# ${id}`,
    ...overrides,
  }
}

function historyPage(items: Report[], page = 1, pages = 1) {
  return { items, total: items.length, page, page_size: 20, pages }
}

function snapshot(overrides: Partial<SnapshotHit> = {}): SnapshotHit {
  return {
    id: 'hit-1',
    rule_id: 'CS-F001',
    category: 'bug',
    path: 'src/a.ts',
    line: 10,
    column: 0,
    severity: 'P1',
    status: 'detected',
    verified: false,
    title: 'Snapshot hit',
    ...overrides,
  }
}

function comparison(overrides: Partial<ReportComparison> = {}): ReportComparison {
  return {
    report_id: 'report-target',
    baseline_id: 'report-baseline',
    counts: { added: 0, removed: 0, changed: 0, unchanged: 0 },
    warnings: [],
    items: [],
    page: 1,
    page_size: 20,
    total: 0,
    pages: 0,
    ...overrides,
  }
}

function mockFetch(handler: (url: string, init?: RequestInit) => Response | Promise<Response> | undefined) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const response = await handler(url, init)
    if (response) return response
    throw new Error(`Unexpected fetch: ${url}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function compareUrls(fetchMock: ReturnType<typeof mockFetch>): string[] {
  return fetchMock.mock.calls.map(([input]) => String(input)).filter((url) => url.includes('/compare'))
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Reports comparison, history pagination and counts-only export', () => {
  it('paginates history without losing the selected report or pinned baseline, and filters ineligible baselines', async () => {
    const target = report('report-target')
    const baselineReport = report('report-baseline')
    const running = report('report-running', { task_status: 'running' })
    const otherProject = report('report-other', { project_id: 'proj-2' })
    const pageTwoReport = report('report-page2')
    const details = new Map([target, baselineReport, running, otherProject, pageTwoReport].map((r) => [r.id, r]))

    const fetchMock = mockFetch((url) => {
      if (url === '/api/v1/reports?page=1&page_size=20') return jsonResponse(historyPage([target, baselineReport, running, otherProject, report('same-run', { task_id: target.task_id })], 1, 2))
      if (url === '/api/v1/reports?page=2&page_size=20') return jsonResponse(historyPage([pageTwoReport], 2, 2))
      if (url.includes('/compare?')) {
        const params = new URL(url, 'http://localhost').searchParams
        return jsonResponse(comparison({
          report_id: url.split('/api/v1/reports/')[1].split('/')[0],
          baseline_id: params.get('baseline') ?? '',
          counts: { added: 1, removed: 0, changed: 0, unchanged: 0 },
        }))
      }
      const detailMatch = url.match(/^\/api\/v1\/reports\/([^/?]+)$/)
      if (detailMatch) {
        const found = details.get(detailMatch[1])
        if (found) return jsonResponse(found)
      }
      return undefined
    })

    render(<MemoryRouter initialEntries={['/reports']}><ReportsPage /></MemoryRouter>)

    expect(await screen.findByRole('heading', { name: 'Report report-target' })).toBeInTheDocument()
    const baselineButton = await screen.findByTestId('report-baseline-report-baseline')
    expect(screen.queryByTestId('report-baseline-report-target')).not.toBeInTheDocument()
    expect(screen.queryByTestId('report-baseline-report-running')).not.toBeInTheDocument()
    expect(screen.queryByTestId('report-baseline-report-other')).not.toBeInTheDocument()
    expect(screen.getByTestId('report-select-same-run')).toBeInTheDocument()
    expect(screen.queryByTestId('report-baseline-same-run')).not.toBeInTheDocument()

    fireEvent.click(baselineButton)
    await waitFor(() => expect(screen.getByTestId('report-baseline-report-baseline')).toHaveTextContent('Unpin baseline'))
    expect(within(screen.getByTestId('report-comparison')).getByText('report-baseline')).toBeInTheDocument()
    expect(compareUrls(fetchMock)).toHaveLength(0)

    fireEvent.change(screen.getByLabelText('Category'), { target: { value: 'changed' } })
    fireEvent.change(screen.getByLabelText('Category'), { target: { value: 'all' } })
    expect(compareUrls(fetchMock)).toHaveLength(0)

    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    await waitFor(() => expect(fetchMock.mock.calls.some(([input]) => String(input) === '/api/v1/reports?page=2&page_size=20')).toBe(true))
    expect(await screen.findByRole('heading', { name: 'Report report-target' })).toBeInTheDocument()
    await waitFor(() => expect(screen.getByTestId('report-baseline-report-page2')).toBeInTheDocument())
    expect(within(screen.getByTestId('report-comparison')).getByText('report-baseline')).toBeInTheDocument()
    expect(compareUrls(fetchMock)).toHaveLength(0)

    fireEvent.click(screen.getByTestId('report-select-report-page2'))
    expect(await screen.findByRole('heading', { name: 'Report report-page2' })).toBeInTheDocument()
    expect(within(screen.getByTestId('report-comparison')).getByText('report-baseline')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Compare' }))
    await waitFor(() => expect(compareUrls(fetchMock)).toContain(
      '/api/v1/reports/report-page2/compare?baseline=report-baseline&page=1&page_size=20&kind=all',
    ))
    expect(await screen.findByTestId('compare-count-added')).toHaveTextContent('1')

    fireEvent.click(screen.getByRole('button', { name: 'Clear baseline' }))
    expect(await screen.findByText(/No baseline pinned/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Compare' })).not.toBeInTheDocument()
    expect(compareUrls(fetchMock)).toHaveLength(1)
  })

  it('sends only explicit compare requests and renders server counts, warnings, categories and column handling', async () => {
    const target = report('report-target')
    const baselineReport = report('report-baseline')
    const items: ReportComparisonItem[] = [
      {
        kind: 'added',
        before: null,
        after: snapshot({ id: 'hit-added', rule_id: 'CS-F010', category: 'bug', path: 'src/a.ts', line: 10, column: 0, title: 'Added at column zero' }),
      },
      {
        kind: 'removed',
        before: snapshot({ id: 'hit-removed', rule_id: 'CS-F020', category: 'performance', path: 'src/b.ts', line: 7, column: null, verified: true, status: 'confirmed', title: 'Removed at null column' }),
        after: null,
      },
      {
        kind: 'changed',
        before: snapshot({ id: 'hit-changed', rule_id: 'CS-F030', category: 'quality', path: 'src/c.ts', line: 3, column: 5, verified: false, status: 'detected', title: 'Changed title before' }),
        after: snapshot({ id: 'hit-changed', rule_id: 'CS-F030', category: 'quality', path: 'src/c.ts', line: 3, column: 5, verified: true, status: 'confirmed', title: 'Changed title after' }),
      },
    ]
    const result = comparison({
      counts: { added: 2, removed: 1, changed: 1, unchanged: 3 },
      warnings: ['Comparison truncated to the first 500 matching items.'],
      items,
      total: 4,
      pages: 1,
    })

    const fetchMock = mockFetch((url) => {
      if (url === '/api/v1/reports?page=1&page_size=20') return jsonResponse(historyPage([target, baselineReport]))
      if (url.includes('/compare?')) {
        const params = new URL(url, 'http://localhost').searchParams
        if (params.get('kind') === 'removed') {
          return jsonResponse(comparison({ counts: { added: 0, removed: 0, changed: 0, unchanged: 0 }, items: [], pages: 0 }))
        }
        return jsonResponse(result)
      }
      if (url === '/api/v1/reports/report-target') return jsonResponse(target)
      if (url === '/api/v1/reports/report-baseline') return jsonResponse(baselineReport)
      return undefined
    })

    render(<MemoryRouter initialEntries={['/reports?id=report-target']}><ReportsPage /></MemoryRouter>)
    expect(await screen.findByRole('heading', { name: 'Report report-target' })).toBeInTheDocument()
    fireEvent.click(await screen.findByTestId('report-baseline-report-baseline'))
    expect(compareUrls(fetchMock)).toHaveLength(0)

    fireEvent.change(screen.getByLabelText('Category'), { target: { value: 'changed' } })
    fireEvent.change(screen.getByLabelText('Category'), { target: { value: 'all' } })
    expect(compareUrls(fetchMock)).toHaveLength(0)

    fireEvent.click(screen.getByRole('button', { name: 'Compare' }))
    expect(await screen.findByText('Comparison truncated to the first 500 matching items.')).toBeInTheDocument()
    expect(compareUrls(fetchMock)[0]).toBe('/api/v1/reports/report-target/compare?baseline=report-baseline&page=1&page_size=20&kind=all')

    expect(screen.getByTestId('compare-count-added')).toHaveTextContent('2')
    expect(screen.getByTestId('compare-count-removed')).toHaveTextContent('1')
    expect(screen.getByTestId('compare-count-changed')).toHaveTextContent('1')
    expect(screen.getByTestId('compare-count-unchanged')).toHaveTextContent('3')
    expect(screen.getByText(/Changed means status, severity or evidence match \(verified\) changed/)).toBeInTheDocument()
    expect(screen.getByText(/it is not the same as fixed/)).toBeInTheDocument()

    expect(screen.getByText('src/a.ts:10:0')).toBeInTheDocument()
    expect(screen.getByText('bug')).toBeInTheDocument()
    expect(screen.getByText('src/b.ts:7')).toBeInTheDocument()
    expect(screen.queryByText(/src\/b\.ts:7:/)).not.toBeInTheDocument()
    expect(screen.getByText('performance')).toBeInTheDocument()

    const removedItem = screen.getByText('Removed at null column').closest('li')
    expect(removedItem).not.toBeNull()
    expect(within(removedItem as HTMLElement).getByText(/not marked as fixed/)).toBeInTheDocument()

    const changedItem = screen.getByText('Changed title after').closest('li')
    expect(changedItem).not.toBeNull()
    const changedScope = within(changedItem as HTMLElement)
    expect(changedScope.getByText('Before')).toBeInTheDocument()
    expect(changedScope.getByText('After')).toBeInTheDocument()
    expect(changedScope.getByText('Evidence matched')).toBeInTheDocument()
    expect(changedScope.getByText('Evidence not matched')).toBeInTheDocument()
    expect(changedScope.getAllByText('quality')).toHaveLength(2)

    fireEvent.change(screen.getByLabelText('Category'), { target: { value: 'removed' } })
    expect(await screen.findByText('No items for this category')).toBeInTheDocument()
    expect(compareUrls(fetchMock)[1]).toBe('/api/v1/reports/report-target/compare?baseline=report-baseline&page=1&page_size=20&kind=removed')
    expect(screen.getByText(/does not mean findings were fixed/)).toBeInTheDocument()
  })

  it('ignores a stale comparison response after switching to another target report', async () => {
    const target = report('report-target')
    const baselineReport = report('report-baseline')
    const otherTarget = report('report-other-target')
    const details = new Map([target, baselineReport, otherTarget].map((r) => [r.id, r]))
    let resolveSlow: ((value: Response) => void) | undefined
    const slowResponse = new Promise<Response>((resolve) => { resolveSlow = resolve })

    const fetchMock = mockFetch((url) => {
      if (url === '/api/v1/reports?page=1&page_size=20') return jsonResponse(historyPage([target, baselineReport, otherTarget]))
      if (url.includes('/compare?')) {
        if (url.startsWith('/api/v1/reports/report-target/compare')) return slowResponse
        return jsonResponse(comparison({
          report_id: 'report-other-target',
          baseline_id: 'report-baseline',
          counts: { added: 7, removed: 0, changed: 0, unchanged: 0 },
          items: [{ kind: 'added', before: null, after: snapshot({ id: 'fresh', title: 'Fresh item' }) }],
          total: 1,
          pages: 1,
        }))
      }
      const detailMatch = url.match(/^\/api\/v1\/reports\/([^/?]+)$/)
      if (detailMatch) {
        const found = details.get(detailMatch[1])
        if (found) return jsonResponse(found)
      }
      return undefined
    })

    render(<MemoryRouter initialEntries={['/reports?id=report-target']}><ReportsPage /></MemoryRouter>)
    expect(await screen.findByRole('heading', { name: 'Report report-target' })).toBeInTheDocument()
    fireEvent.click(await screen.findByTestId('report-baseline-report-baseline'))
    fireEvent.click(screen.getByRole('button', { name: 'Compare' }))
    expect(await screen.findByText('Comparing reports…')).toBeInTheDocument()

    fireEvent.click(screen.getByTestId('report-select-report-other-target'))
    expect(await screen.findByRole('heading', { name: 'Report report-other-target' })).toBeInTheDocument()

    await act(async () => {
      resolveSlow?.(jsonResponse(comparison({
        counts: { added: 999, removed: 0, changed: 0, unchanged: 0 },
        items: [{ kind: 'added', before: null, after: snapshot({ id: 'stale', title: 'Stale item' }) }],
        total: 1,
        pages: 1,
      })))
      await new Promise((resolve) => setTimeout(resolve, 10))
    })

    expect(screen.queryByText('Stale item')).not.toBeInTheDocument()
    expect(screen.queryByTestId('compare-count-added')).not.toBeInTheDocument()
    expect(screen.getByTestId('report-comparison')).toHaveTextContent('report-baseline')

    fireEvent.click(screen.getByRole('button', { name: 'Compare' }))
    expect(await screen.findByText('Fresh item')).toBeInTheDocument()
    expect(screen.getByTestId('compare-count-added')).toHaveTextContent('7')
    expect(compareUrls(fetchMock)).toEqual([
      '/api/v1/reports/report-target/compare?baseline=report-baseline&page=1&page_size=20&kind=all',
      '/api/v1/reports/report-other-target/compare?baseline=report-baseline&page=1&page_size=20&kind=all',
    ])
  })

  it('ignores an older category response that resolves after a newer category response', async () => {
    const target = report('report-target')
    const baselineReport = report('report-baseline')
    let resolveOld: ((value: Response) => void) | undefined
    const oldResponse = new Promise<Response>((resolve) => { resolveOld = resolve })

    const fetchMock = mockFetch((url) => {
      if (url === '/api/v1/reports?page=1&page_size=20') return jsonResponse(historyPage([target, baselineReport]))
      if (url.includes('/compare?')) {
        const params = new URL(url, 'http://localhost').searchParams
        if (params.get('kind') === 'all') return oldResponse
        return jsonResponse(comparison({
          counts: { added: 5, removed: 0, changed: 0, unchanged: 0 },
          items: [{ kind: 'added', before: null, after: snapshot({ id: 'new', title: 'Newer category item' }) }],
          total: 1,
          pages: 1,
        }))
      }
      if (url === '/api/v1/reports/report-target') return jsonResponse(target)
      if (url === '/api/v1/reports/report-baseline') return jsonResponse(baselineReport)
      return undefined
    })

    render(<MemoryRouter initialEntries={['/reports?id=report-target']}><ReportsPage /></MemoryRouter>)
    expect(await screen.findByRole('heading', { name: 'Report report-target' })).toBeInTheDocument()
    fireEvent.click(await screen.findByTestId('report-baseline-report-baseline'))
    fireEvent.click(screen.getByRole('button', { name: 'Compare' }))
    expect(await screen.findByText('Comparing reports…')).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText('Category'), { target: { value: 'changed' } })
    expect(await screen.findByText('Newer category item')).toBeInTheDocument()
    expect(screen.getByTestId('compare-count-added')).toHaveTextContent('5')

    await act(async () => {
      resolveOld?.(jsonResponse(comparison({
        counts: { added: 111, removed: 0, changed: 0, unchanged: 0 },
        items: [{ kind: 'added', before: null, after: snapshot({ id: 'old', title: 'Older category item' }) }],
        total: 1,
        pages: 1,
      })))
      await new Promise((resolve) => setTimeout(resolve, 10))
    })

    expect(screen.queryByText('Older category item')).not.toBeInTheDocument()
    expect(screen.getByTestId('compare-count-added')).toHaveTextContent('5')
    expect(compareUrls(fetchMock)).toEqual([
      '/api/v1/reports/report-target/compare?baseline=report-baseline&page=1&page_size=20&kind=all',
      '/api/v1/reports/report-target/compare?baseline=report-baseline&page=1&page_size=20&kind=changed',
    ])
  })

  it('shows a comparison error with retry and re-requests the same page and category', async () => {
    const target = report('report-target')
    const baselineReport = report('report-baseline')
    let attempts = 0
    const fetchMock = mockFetch((url) => {
      if (url === '/api/v1/reports?page=1&page_size=20') return jsonResponse(historyPage([target, baselineReport]))
      if (url.includes('/compare?')) {
        attempts += 1
        if (attempts === 1) return jsonResponse({ error: { code: 'compare_failed', message: 'comparison backend unavailable' } }, 503)
        return jsonResponse(comparison({
          counts: { added: 0, removed: 0, changed: 4, unchanged: 0 },
          items: [{ kind: 'changed', before: snapshot({ id: 'r', title: 'Before retry' }), after: snapshot({ id: 'r', title: 'After retry' }) }],
          total: 1,
          pages: 1,
        }))
      }
      if (url === '/api/v1/reports/report-target') return jsonResponse(target)
      if (url === '/api/v1/reports/report-baseline') return jsonResponse(baselineReport)
      return undefined
    })

    render(<MemoryRouter initialEntries={['/reports?id=report-target']}><ReportsPage /></MemoryRouter>)
    expect(await screen.findByRole('heading', { name: 'Report report-target' })).toBeInTheDocument()
    fireEvent.click(await screen.findByTestId('report-baseline-report-baseline'))
    fireEvent.click(screen.getByRole('button', { name: 'Compare' }))

    expect(await screen.findByText('comparison backend unavailable')).toBeInTheDocument()
    expect(compareUrls(fetchMock)).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('After retry')).toBeInTheDocument()
    expect(screen.getByTestId('compare-count-changed')).toHaveTextContent('4')
    expect(compareUrls(fetchMock)).toEqual([
      '/api/v1/reports/report-target/compare?baseline=report-baseline&page=1&page_size=20&kind=all',
      '/api/v1/reports/report-target/compare?baseline=report-baseline&page=1&page_size=20&kind=all',
    ])
  })

  it('paginates comparison items on the server', async () => {
    const target = report('report-target')
    const baselineReport = report('report-baseline')
    const fetchMock = mockFetch((url) => {
      if (url === '/api/v1/reports?page=1&page_size=20') return jsonResponse(historyPage([target, baselineReport]))
      if (url.includes('/compare?')) {
        const params = new URL(url, 'http://localhost').searchParams
        const page = Number(params.get('page'))
        return jsonResponse(comparison({
          page,
          pages: 2,
          total: 25,
          counts: { added: 25, removed: 0, changed: 0, unchanged: 0 },
          items: [{
            kind: 'added',
            before: null,
            after: snapshot({ id: `item-${page}`, title: page === 1 ? 'First page item' : 'Second page item' }),
          }],
        }))
      }
      if (url === '/api/v1/reports/report-target') return jsonResponse(target)
      if (url === '/api/v1/reports/report-baseline') return jsonResponse(baselineReport)
      return undefined
    })

    render(<MemoryRouter initialEntries={['/reports?id=report-target']}><ReportsPage /></MemoryRouter>)
    expect(await screen.findByRole('heading', { name: 'Report report-target' })).toBeInTheDocument()
    fireEvent.click(await screen.findByTestId('report-baseline-report-baseline'))
    fireEvent.click(screen.getByRole('button', { name: 'Compare' }))
    expect(await screen.findByText('First page item')).toBeInTheDocument()

    const comparisonNav = screen.getByRole('navigation', { name: 'Comparison pagination' })
    expect(within(comparisonNav).getByText('Page 1 / 2')).toBeInTheDocument()
    fireEvent.click(within(comparisonNav).getByRole('button', { name: 'Next page' }))
    expect(await screen.findByText('Second page item')).toBeInTheDocument()
    expect(within(screen.getByRole('navigation', { name: 'Comparison pagination' })).getByText('Page 2 / 2')).toBeInTheDocument()

    fireEvent.click(within(screen.getByRole('navigation', { name: 'Comparison pagination' })).getByRole('button', { name: 'Previous page' }))
    expect(await screen.findByText('First page item')).toBeInTheDocument()
    expect(compareUrls(fetchMock)).toEqual([
      '/api/v1/reports/report-target/compare?baseline=report-baseline&page=1&page_size=20&kind=all',
      '/api/v1/reports/report-target/compare?baseline=report-baseline&page=2&page_size=20&kind=all',
      '/api/v1/reports/report-target/compare?baseline=report-baseline&page=1&page_size=20&kind=all',
    ])
  })

  it('supports ?task deep links, preserves existing download links and adds a counts-only summary download', async () => {
    const target = report('report-target', { task_id: 'task-fixture-1' })
    const baselineReport = report('report-baseline')
    const fetchMock = mockFetch((url) => {
      if (url === '/api/v1/reports/by-task/task-fixture-1') return jsonResponse(target)
      if (url === '/api/v1/reports?page=1&page_size=20') return jsonResponse(historyPage([target, baselineReport]))
      if (url.includes('/compare?')) return jsonResponse(comparison({ baseline_id: 'report-baseline' }))
      if (url === '/api/v1/reports/report-target') return jsonResponse(target)
      if (url === '/api/v1/reports/report-baseline') return jsonResponse(baselineReport)
      return undefined
    })

    render(<MemoryRouter initialEntries={['/reports?task=task-fixture-1']}><ReportsPage /></MemoryRouter>)
    expect(await screen.findByRole('heading', { name: 'Report report-target' })).toBeInTheDocument()
    expect(fetchMock.mock.calls.some(([input]) => String(input) === '/api/v1/reports/by-task/task-fixture-1')).toBe(true)

    const markdownLink = screen.getByRole('link', { name: 'Download report as Markdown' })
    expect(markdownLink).toHaveAttribute('href', '/api/v1/reports/report-target/export?format=markdown')
    expect(markdownLink).toHaveAttribute('download', 'codesentinel-report-report-target.md')
    const jsonLink = screen.getByRole('link', { name: 'Download report as JSON' })
    expect(jsonLink).toHaveAttribute('href', '/api/v1/reports/report-target/export?format=json')
    expect(jsonLink).toHaveAttribute('download', 'codesentinel-report-report-target.json')

    const summaryLink = screen.getByRole('link', { name: 'Download counts only' })
    expect(summaryLink).toHaveAttribute('href', '/api/v1/reports/report-target/export?format=summary')
    expect(summaryLink).toHaveAttribute('download', 'codesentinel-summary.json')
    expect(summaryLink).toHaveAttribute('aria-describedby', 'summary-export-note')
    const note = document.getElementById('summary-export-note')
    expect(note).not.toBeNull()
    expect(note).toHaveTextContent(/fixed summary counts only/)
    expect(note).toHaveTextContent(/no code, file paths, or finding IDs/)
    expect(note).toHaveTextContent(/Full reports remain private/)

    fireEvent.click(await screen.findByTestId('report-baseline-report-baseline'))
    fireEvent.click(screen.getByRole('button', { name: 'Compare' }))
    await waitFor(() => expect(compareUrls(fetchMock)).toEqual([
      '/api/v1/reports/report-target/compare?baseline=report-baseline&page=1&page_size=20&kind=all',
    ]))
  })

  it('hides the counts-only link for reports whose task is not completed', async () => {
    const running = report('report-running', { task_status: 'running' })
    mockFetch((url) => {
      if (url === '/api/v1/reports?page=1&page_size=20') return jsonResponse(historyPage([running]))
      if (url === '/api/v1/reports/report-running') return jsonResponse(running)
      return undefined
    })

    render(<MemoryRouter initialEntries={['/reports?id=report-running']}><ReportsPage /></MemoryRouter>)
    expect(await screen.findByRole('heading', { name: 'Report report-running' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Download report as Markdown' })).toHaveAttribute(
      'href',
      '/api/v1/reports/report-running/export?format=markdown',
    )
    expect(screen.getByRole('link', { name: 'Download report as JSON' })).toHaveAttribute(
      'href',
      '/api/v1/reports/report-running/export?format=json',
    )
    expect(screen.queryByRole('link', { name: 'Download counts only' })).not.toBeInTheDocument()
    expect(document.getElementById('summary-export-note')).toBeNull()
    expect(screen.getByText(/Comparison is only available for completed reports/)).toBeInTheDocument()
  })
})
