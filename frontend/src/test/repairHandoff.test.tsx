import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { RepairAttempt, RepairHandoff } from '../api/types'
import { RepairCenterPage } from '../pages/RepairCenter'
import { repairFixture } from './fixtures'

const future = { v7_startTransition: true, v7_relativeSplatPath: true }
const SHA = 'a'.repeat(64)
const SOURCE_SHA = 'b'.repeat(64)

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function pageOf<T>(
  items: T[],
  { page = 1, total = items.length, pageSize = 20 }: { page?: number; total?: number; pageSize?: number } = {},
) {
  return { items, total, page, page_size: pageSize, pages: total === 0 ? 0 : Math.ceil(total / pageSize) }
}

function makeHandoff(overrides: Partial<RepairHandoff> = {}): RepairHandoff {
  return {
    available: true,
    reason: 'ready',
    sha256: SHA,
    source_sha256: SOURCE_SHA,
    bytes: 1234,
    baseline: { passed: 10, failed: 1, errors: 0, skipped: 2 },
    regression: { passed: 12, failed: 0, errors: 0, skipped: 2 },
    ...overrides,
  }
}

function makeRepair(overrides: Partial<RepairAttempt> = {}): RepairAttempt {
  return { ...repairFixture, ...overrides }
}

function LocationProbe() {
  const location = useLocation()
  return <div data-testid="location">{location.search}</div>
}

function renderPage(entry = '/repairs') {
  return render(
    <MemoryRouter future={future} initialEntries={[entry]}>
      <RepairCenterPage />
      <LocationProbe />
    </MemoryRouter>,
  )
}

type ApiHandler = (url: URL, init?: RequestInit) => Response | Promise<Response> | null

function mockApi(handler?: ApiHandler) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), 'http://localhost')
    const custom = handler?.(url, init)
    if (custom) return custom
    if (url.pathname === '/api/v1/health') {
      return jsonResponse({ status: 'ok', version: '0.3.0', database: 'ok', providers_available: [], time: '2026-01-01T00:00:00Z' })
    }
    if (url.pathname === '/api/v1/repairs') return jsonResponse(pageOf([repairFixture]))
    if (url.pathname === `/api/v1/repairs/${repairFixture.id}`) return jsonResponse(repairFixture)
    return jsonResponse(pageOf([]))
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function repairApi(repair: RepairAttempt, onList?: (url: URL) => Response | null): ApiHandler {
  return (url) => {
    if (url.pathname === '/api/v1/repairs') return onList ? onList(url) : jsonResponse(pageOf([repair]))
    if (url.pathname === `/api/v1/repairs/${repair.id}`) return jsonResponse(repair)
    return null
  }
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Repair Center list pagination and filters', () => {
  it('requests brief 20/page pages, preserves the selected repair ID and clears stale rows', async () => {
    const user = userEvent.setup()
    const page1Item = makeRepair({ id: 'repair-fixture-1' })
    const page2Item = makeRepair({ id: 'repair-page-2', attempt_no: 2, status: 'pending', strategy: 'retry' })
    const listCalls: string[] = []
    let releasePage2: (response: Response) => void = () => {}
    const page2 = new Promise<Response>((resolve) => { releasePage2 = resolve })
    const fetchMock = mockApi((url) => {
      if (url.pathname !== '/api/v1/repairs') return null
      listCalls.push(url.search)
      const pageNo = Number(url.searchParams.get('page') ?? '1')
      const task = url.searchParams.get('task_id')
      if (pageNo === 2) return page2
      if (task) return jsonResponse(pageOf([page1Item], { page: 1, total: 45 }))
      return jsonResponse(pageOf([page1Item], { page: 1, total: 1 }))
    })

    renderPage('/repairs?id=repair-fixture-1&task=task-fixture-1')
    const attempt1 = await screen.findByRole('button', { name: /attempt #1/ })
    expect(attempt1).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByTestId('repair-id-repair-fixture-1')).toHaveTextContent('repair-fixture-1')

    await waitFor(() => expect(listCalls.length).toBeGreaterThan(0))
    const firstParams = new URL(listCalls[0], 'http://localhost').searchParams
    expect(firstParams.get('brief')).toBe('1')
    expect(firstParams.get('page')).toBe('1')
    expect(firstParams.get('page_size')).toBe('20')
    expect(firstParams.get('task_id')).toBe('task-fixture-1')

    await user.click(screen.getByRole('button', { name: 'Next' }))
    await waitFor(() => expect(listCalls.some((call) => new URL(call, 'http://localhost').searchParams.get('page') === '2')).toBe(true))
    expect(screen.queryByTestId('repair-id-repair-fixture-1')).toBeNull()
    expect(new URLSearchParams(screen.getByTestId('location').textContent ?? '').get('id')).toBe('repair-fixture-1')

    const secondCall = listCalls.find((call) => new URL(call, 'http://localhost').searchParams.get('page') === '2')!
    const secondParams = new URL(secondCall, 'http://localhost').searchParams
    expect(secondParams.get('brief')).toBe('1')
    expect(secondParams.get('page_size')).toBe('20')
    expect(secondParams.get('task_id')).toBe('task-fixture-1')

    await act(async () => {
      releasePage2(jsonResponse(pageOf([page2Item], { page: 2, total: 45 })))
      await page2
    })
    expect(await screen.findByRole('button', { name: /attempt #2/ })).toBeInTheDocument()
    expect(screen.getByTestId('repair-id-repair-page-2')).toHaveTextContent('repair-page-2')
    expect(new URLSearchParams(screen.getByTestId('location').textContent ?? '').get('task')).toBe('task-fixture-1')

    await user.click(screen.getByRole('button', { name: 'Clear filter' }))
    await waitFor(() => {
      const cleared = listCalls[listCalls.length - 1]
      const params = new URL(cleared, 'http://localhost').searchParams
      expect(params.get('task_id')).toBeNull()
      expect(params.get('page')).toBe('1')
      expect(params.get('page_size')).toBe('20')
      expect(params.get('brief')).toBe('1')
    })
    const clearedLocation = new URLSearchParams(screen.getByTestId('location').textContent ?? '')
    expect(clearedLocation.get('task')).toBeNull()
    expect(clearedLocation.get('id')).toBe('repair-fixture-1')
    expect(fetchMock.mock.calls.every(([input]) => !String(input).includes('/patch'))).toBe(true)
  })

  it('shows a retryable error for a filtered list request', async () => {
    const user = userEvent.setup()
    let fail = true
    const repair = makeRepair()
    mockApi((url) => {
      if (url.pathname !== '/api/v1/repairs') return null
      if (fail) return jsonResponse({ error: { code: 'fixture_down', message: 'fixture list failed' } }, 503)
      return jsonResponse(pageOf([repair]))
    })
    renderPage('/repairs?task=task-fixture-1')
    expect(await screen.findByText('fixture list failed')).toBeInTheDocument()
    expect(screen.getByText(/Task filter:/)).toBeInTheDocument()
    fail = false
    await user.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByRole('button', { name: /attempt #1/ })).toBeInTheDocument()
  })
})

describe('Repair Center verified patch handoff', () => {
  it('shows evidence and only a native link to the exact patch bytes', async () => {
    const repair = makeRepair({ handoff: makeHandoff() })
    let listBrief: string | null = null
    const fetchMock = mockApi(repairApi(repair, (url) => {
      listBrief = url.searchParams.get('brief')
      return jsonResponse(pageOf([repair]))
    }))

    renderPage(`/repairs?id=${repair.id}`)
    const link = await screen.findByRole('link', { name: 'Download verified patch' })
    expect(link).toHaveAttribute('href', `/api/v1/repairs/${repair.id}/patch?sha256=${SHA}`)
    expect(link).toHaveAttribute('download', 'codesentinel.patch')
    expect(screen.getAllByRole('link', { name: 'Download verified patch' })).toHaveLength(1)
    expect(screen.getByText('Verified patch ready')).toBeInTheDocument()
    expect(screen.getByTestId('handoff-diff-hash')).toHaveTextContent(SHA)
    expect(screen.getByTestId('handoff-source-hash')).toHaveTextContent(SOURCE_SHA)
    expect(screen.getByTestId('handoff-bytes')).toHaveTextContent('1234 bytes')

    expect(screen.getByTestId('handoff-before-passed')).toHaveTextContent('10')
    expect(screen.getByTestId('handoff-before-failed')).toHaveTextContent('1')
    expect(screen.getByTestId('handoff-before-errors')).toHaveTextContent('0')
    expect(screen.getByTestId('handoff-before-skipped')).toHaveTextContent('2')
    expect(screen.getByTestId('handoff-after-passed')).toHaveTextContent('12')
    expect(screen.getByTestId('handoff-after-failed')).toHaveTextContent('0')
    expect(screen.getByTestId('handoff-after-errors')).toHaveTextContent('0')
    expect(screen.getByTestId('handoff-after-skipped')).toHaveTextContent('2')
    expect(within(screen.getByTestId('handoff-counts')).getByRole('columnheader', { name: 'Skipped' })).toBeInTheDocument()

    expect(screen.getByText(/Private snapshot/i)).toBeInTheDocument()
    expect(screen.getByText(/Not checked against the current file/i)).toBeInTheDocument()
    expect(screen.getByText(/Not merged/i)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'View task history' })).toHaveAttribute('href', '/audits/task-fixture-1')
    expect(listBrief).toBe('1')
    expect(fetchMock.mock.calls.some(([input]) => String(input).includes('/patch'))).toBe(false)
  })

  it('does not offer a download for a repair outside the filtered task', async () => {
    const repair = makeRepair({ handoff: makeHandoff() })
    mockApi(repairApi(repair, () => jsonResponse(pageOf([]))))
    renderPage(`/repairs?id=${repair.id}&task=different-task`)
    expect(await screen.findByText(/outside the selected task/i)).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Download verified patch' })).toBeNull()
    expect(screen.queryByTestId('repair-handoff')).toBeNull()
  })

  it('can refresh an unfinished repair, hiding a stale download on a failed refresh', async () => {
    const user = userEvent.setup()
    const repair = makeRepair({ handoff: makeHandoff() })
    let read = 0
    mockApi((url) => {
      if (url.pathname !== `/api/v1/repairs/${repair.id}`) return null
      read++
      if (read === 1) return jsonResponse(makeRepair({ status: 'applied', finished_at: null }))
      if (read === 3) return jsonResponse({ error: { code: 'offline', message: 'fixture offline' } }, 503)
      return jsonResponse(repair)
    })
    renderPage(`/repairs?id=${repair.id}`)
    await user.click(await screen.findByRole('button', { name: 'Refresh evidence' }))
    expect(await screen.findByRole('link', { name: 'Download verified patch' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Refresh evidence' }))
    expect(await screen.findByText('fixture offline')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Download verified patch' })).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByRole('link', { name: 'Download verified patch' })).toBeInTheDocument()
  })

  it('keeps legacy records without handoff metadata disabled with an explanation', async () => {
    const legacy = makeRepair()
    const fetchMock = mockApi(repairApi(legacy))
    renderPage(`/repairs?id=${legacy.id}`)
    expect(await screen.findByText(/legacy repair record has no verified patch handoff metadata/i)).toBeInTheDocument()
    expect(screen.getByText('Not recorded')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Download verified patch' })).toBeNull()
    expect(await screen.findByText(/Patch \(fixture-generator/)).toBeInTheDocument()
    expect(fetchMock.mock.calls.some(([input]) => String(input).includes('/patch'))).toBe(false)
  })

  it('shows the refusal reason and explanation without enabling download', async () => {
    const reason = 'Patch snapshot was not retained for this repair.'
    const repair = makeRepair({
      handoff: makeHandoff({ available: false, reason, sha256: null, source_sha256: null, bytes: 0, baseline: null, regression: null }),
    })
    mockApi(repairApi(repair))
    renderPage(`/repairs?id=${repair.id}`)
    expect(await screen.findByText(reason)).toBeInTheDocument()
    expect(screen.getByText('Verified patch unavailable')).toBeInTheDocument()
    expect(screen.getByText(/server did not certify these bytes/i)).toBeInTheDocument()
    expect(screen.getByText(/No counted before\/after test results/i)).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Download verified patch' })).toBeNull()
  })

  it.each<Partial<RepairHandoff>>([
    { sha256: 'not-a-sha256' }, { bytes: 0 }, { source_sha256: null }, { baseline: null },
    { regression: { passed: 1, failed: 0, errors: 0, skipped: -1 } },
    { regression: { passed: 12, failed: 1, errors: 0, skipped: 0 } },
    { regression: { passed: 0, failed: 0, errors: 0, skipped: 1 } },
    { reason: 1 as unknown as string },
  ])('blocks download with malformed handoff metadata: %j', async (fields) => {
    const repair = makeRepair({ handoff: makeHandoff(fields) })
    mockApi(repairApi(repair))
    renderPage(`/repairs?id=${repair.id}`)
    expect(await screen.findByText(/incomplete or invalid/i)).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Download verified patch' })).toBeNull()
  })

  it('blocks download when available is true but the reason is not ready', async () => {
    const repair = makeRepair({ handoff: makeHandoff({ reason: 'Pending verification' }) })
    mockApi(repairApi(repair))
    renderPage(`/repairs?id=${repair.id}`)
    expect(await screen.findByText('Pending verification')).toBeInTheDocument()
    expect(screen.getByText(/not marked ready/i)).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Download verified patch' })).toBeNull()
  })

  it('does not enable download when the handoff repair ID does not match the selected ID', async () => {
    const repair = makeRepair({ handoff: makeHandoff() })
    mockApi((url) => {
      if (url.pathname === '/api/v1/repairs') return jsonResponse(pageOf([repair]))
      if (url.pathname === '/api/v1/repairs/someone-else') return jsonResponse(repair)
      return null
    })
    renderPage('/repairs?id=someone-else')
    expect(await screen.findByText(/does not match the selected repair/i)).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Download verified patch' })).toBeNull()
  })
})
