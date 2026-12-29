import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { DashboardPage } from '../pages/Dashboard'
import { FindingsPage } from '../pages/Findings'
import { ReportsPage } from '../pages/Reports'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

const emptyPage = { items: [], total: 0, page: 1, page_size: 50, pages: 0 }
const health = { status: 'ok', version: '0.2.0', database: 'ok', providers_available: [], time: '2026-01-01T00:00:00Z' }

function mockApi(handler?: (url: string) => Response | null) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    if (handler) {
      const custom = handler(url)
      if (custom) return custom
    }
    if (url.includes('/api/v1/health')) return jsonResponse(health)
    return jsonResponse(emptyPage)
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Dashboard page', () => {
  it('renders stats and empty states from the API', async () => {
    mockApi()
    render(<MemoryRouter><DashboardPage /></MemoryRouter>)
    expect(screen.getByText('Dashboard')).toBeInTheDocument()
    await waitFor(() => expect(screen.getByText('No audits yet')).toBeInTheDocument())
    expect(screen.getByText('No findings recorded yet')).toBeInTheDocument()
  })

  it('shows an error state when the API is unreachable', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('offline') }))
    render(<MemoryRouter><DashboardPage /></MemoryRouter>)
    await waitFor(() => expect(screen.getAllByText(/Network error/).length).toBeGreaterThan(0))
  })

  it('validates the audit form before sending a request', async () => {
    const fetchMock = mockApi()
    render(<MemoryRouter><DashboardPage /></MemoryRouter>)
    await waitFor(() => expect(screen.getByText('No audits yet')).toBeInTheDocument())
    const before = fetchMock.mock.calls.length
    fireEvent.click(screen.getByRole('button', { name: 'Run audit' }))
    expect(await screen.findByText('Enter a project path on the server filesystem.')).toBeInTheDocument()
    expect(fetchMock.mock.calls.length).toBe(before)
  })
})

describe('Findings page', () => {
  it('shows filter controls and empty state', async () => {
    mockApi()
    render(<MemoryRouter><FindingsPage /></MemoryRouter>)
    await waitFor(() => expect(screen.getByText('No findings match these filters')).toBeInTheDocument())
    expect(screen.getByLabelText('Severity')).toBeInTheDocument()
    expect(screen.getByLabelText('Category')).toBeInTheDocument()
    expect(screen.getByLabelText('Search')).toBeInTheDocument()
  })

  it('shows the API error message', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse({ error: { code: 'boom', message: 'database is down' } }, 503)))
    render(<MemoryRouter><FindingsPage /></MemoryRouter>)
    await waitFor(() => expect(screen.getAllByText('database is down').length).toBeGreaterThan(0))
  })
})

describe('Reports page', () => {
  it('shows an empty history message', async () => {
    mockApi()
    render(<MemoryRouter><ReportsPage /></MemoryRouter>)
    await waitFor(() => expect(screen.getByText('No reports yet')).toBeInTheDocument())
  })
})
