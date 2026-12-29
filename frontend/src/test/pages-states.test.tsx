import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import App from '../App'
import { AgentMonitorPage } from '../pages/AgentMonitor'
import { AuditCenterPage } from '../pages/AuditCenter'
import { DashboardPage } from '../pages/Dashboard'
import { FindingsPage } from '../pages/Findings'
import { ProjectsPage } from '../pages/Projects'
import { RepairCenterPage } from '../pages/RepairCenter'
import { ReportsPage } from '../pages/Reports'
import { SettingsPage } from '../pages/Settings'
import {
  agentFixtures, configFixture, doctorFixture, eventFixtures, findingFixtures, healthFixture, page,
  projectFixture, repairFixture, reportFixture, taskFixture,
} from './fixtures'

const future = { v7_startTransition: true, v7_relativeSplatPath: true }

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

const unavailable = () => jsonResponse({ error: { code: 'fixture_down', message: 'Fixture API deliberately unavailable' } }, 503)

type Handler = (url: string, init?: RequestInit) => Response | Promise<Response> | null

function mockApi(handler?: Handler) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const custom = handler?.(url, init)
    if (custom) return custom
    if (url.includes('/api/v1/health')) return jsonResponse(healthFixture)
    if (url.endsWith('/api/v1/audits') && init?.method === 'POST') return jsonResponse(taskFixture, 201)
    if (url.includes('/api/v1/projects/proj-fixture-1')) return jsonResponse(projectFixture)
    if (url.includes('/api/v1/projects')) return jsonResponse(page([projectFixture]))
    if (url.includes('/api/v1/audits/task-fixture-1/findings')) return jsonResponse(page(findingFixtures))
    if (url.includes('/api/v1/audits/task-fixture-1/agents')) return jsonResponse({ items: agentFixtures })
    if (url.includes('/api/v1/audits/task-fixture-1/events')) return jsonResponse({ items: eventFixtures })
    if (url.includes('/api/v1/audits/task-fixture-1')) return jsonResponse(taskFixture)
    if (url.includes('/api/v1/audits')) return jsonResponse(page([taskFixture]))
    if (url.includes('/api/v1/findings/finding-fixture-1/status') && init?.method === 'PATCH') return jsonResponse({ ...findingFixtures[0], status: 'confirmed' })
    if (url.includes('/api/v1/findings/finding-fixture-1/suppress')) return jsonResponse({ ...findingFixtures[0], status: 'suppressed' })
    if (url.includes('/api/v1/findings/finding-fixture-1/repair')) return jsonResponse({ finding: findingFixtures[0], outcome: { status: 'succeeded', message: 'fixture repair applied', verified: true } })
    if (url.includes('/api/v1/findings/finding-fixture-1')) return jsonResponse(findingFixtures[0])
    if (url.includes('/api/v1/findings/finding-fixture-2')) return jsonResponse(findingFixtures[1])
    if (url.includes('/api/v1/findings')) {
      const sp = new URL(url, 'http://localhost').searchParams
      const severity = sp.get('severity')
      const search = sp.get('search') ?? ''
      let items = severity ? findingFixtures.filter((f) => f.severity === severity) : findingFixtures
      if (search && !items.some((f) => f.title.toLowerCase().includes(search.toLowerCase()))) items = []
      return jsonResponse(page(items, items.length))
    }
    if (url.includes('/api/v1/repairs/repair-fixture-1')) return jsonResponse(repairFixture)
    if (url.includes('/api/v1/repairs')) return jsonResponse(page([repairFixture]))
    if (url.includes('/api/v1/reports/by-task/task-fixture-1')) return jsonResponse(reportFixture)
    if (url.includes('/api/v1/reports/report-fixture-1')) return jsonResponse(reportFixture)
    if (url.includes('/api/v1/reports')) return jsonResponse(page([reportFixture]))
    if (url.includes('/api/v1/config') && init?.method === 'PUT') {
      const body = JSON.parse(String(init.body)) as { key: string; value: unknown }
      const updated = { ...configFixture, audit: { ...configFixture.audit, max_files: body.key === 'audit.max_files' ? body.value : configFixture.audit.max_files } }
      return jsonResponse(updated)
    }
    if (url.includes('/api/v1/config')) return jsonResponse(configFixture)
    if (url.includes('/api/v1/providers')) return jsonResponse({ providers: [], router: {} })
    if (url.includes('/api/v1/doctor')) return jsonResponse(doctorFixture)
    return jsonResponse(page([]))
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function renderWithRouter(ui: React.ReactNode, initialEntries: string[] = ['/']) {
  return render(<MemoryRouter future={future} initialEntries={initialEntries}>{ui}</MemoryRouter>)
}

afterEach(() => {
  vi.unstubAllGlobals()
})

const ROUTES: Array<[string, string]> = [
  ['Dashboard', '/'],
  ['Projects', '/projects'],
  ['Audit Center', '/audits'],
  ['Audit detail', '/audits/task-fixture-1'],
  ['Findings', '/findings'],
  ['Repair Center', '/repairs'],
  ['Reports', '/reports'],
  ['Agent Monitor', '/agents'],
  ['Settings', '/settings'],
]

describe('all pages error handling', () => {
  it.each(ROUTES)('%s renders an alert with retry when the API fails', async (_name, path) => {
    vi.stubGlobal('fetch', vi.fn(async () => unavailable()))
    render(<MemoryRouter future={future} initialEntries={[path]}><App /></MemoryRouter>)
    await waitFor(() => expect(screen.getAllByRole('alert').length).toBeGreaterThan(0))
    expect(screen.getAllByText('Fixture API deliberately unavailable').length).toBeGreaterThan(0)
    expect(screen.getAllByRole('button', { name: 'Retry' }).length).toBeGreaterThan(0)
  })

  it('recovers after retrying a failed audits request', async () => {
    let fail = true
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (fail) return unavailable()
      if (url.includes('/api/v1/health')) return jsonResponse(healthFixture)
      return jsonResponse(page([]))
    })
    vi.stubGlobal('fetch', fetchMock)
    renderWithRouter(<DashboardPage />)
    const auditsSection = (await screen.findByText('Recent audits')).closest('section')!
    await waitFor(() => expect(within(auditsSection).getByRole('alert')).toBeInTheDocument())
    fail = false
    fireEvent.click(within(auditsSection).getByRole('button', { name: 'Retry' }))
    await waitFor(() => expect(within(auditsSection).getByText('No audits yet')).toBeInTheDocument())
  })
})

describe('Layout accessibility', () => {
  it('exposes skip link, labelled navigation, main landmark and moves focus on navigation', async () => {
    mockApi()
    const user = userEvent.setup()
    render(<MemoryRouter future={future} initialEntries={['/']}><App /></MemoryRouter>)
    const nav = screen.getByRole('navigation', { name: 'Primary navigation' })
    expect(within(nav).getAllByRole('link')).toHaveLength(8)
    const skip = screen.getByRole('link', { name: 'Skip to main content' })
    expect(skip).toHaveAttribute('href', '#main-content')
    const main = screen.getByRole('main')
    expect(main).toHaveAttribute('id', 'main-content')
    await user.click(within(nav).getByRole('link', { name: 'Projects' }))
    expect(await screen.findByRole('heading', { name: 'Projects' })).toBeInTheDocument()
    await waitFor(() => expect(main).toHaveFocus())
    expect(within(nav).getByRole('link', { name: 'Projects' })).toHaveAttribute('aria-current', 'page')
  })
})

describe('Dashboard page', () => {
  it('renders fixture data and starts an audit through the form', async () => {
    const fetchMock = mockApi()
    const user = userEvent.setup()
    renderWithRouter(<App />, ['/'])
    const auditsSection = (await screen.findByText('Recent audits')).closest('section')!
    expect(await within(auditsSection).findByRole('link', { name: 'task-fixture-1' })).toBeInTheDocument()
    expect(screen.getByRole('listitem', { name: 'P1: 1' })).toBeInTheDocument()
    await user.type(screen.getByLabelText('Project path'), '/fixtures/new-project')
    await user.click(screen.getByRole('button', { name: 'Run audit' }))
    expect(await screen.findByRole('heading', { name: /Audit task-fixture-1/ })).toBeInTheDocument()
    expect(fetchMock.mock.calls.some(([u, init]) => String(u).endsWith('/api/v1/audits') && init?.method === 'POST')).toBe(true)
  })

  it('flags the path input as invalid after an empty submit', async () => {
    mockApi()
    renderWithRouter(<DashboardPage />)
    fireEvent.click(screen.getByRole('button', { name: 'Run audit' }))
    expect(await screen.findByText('Enter a project path on the server filesystem.')).toBeInTheDocument()
    expect(screen.getByLabelText('Project path')).toHaveAttribute('aria-invalid', 'true')
  })
})

describe('Projects page', () => {
  it('validates, loads details and reports detail errors', async () => {
    const fetchMock = mockApi()
    renderWithRouter(<ProjectsPage />)
    expect(await screen.findByRole('button', { name: '[FIXTURE] demo-repo' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Register' }))
    expect(await screen.findByText('Enter a project path on the server filesystem.')).toBeInTheDocument()
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: '[FIXTURE] demo-repo' }))
    expect(await screen.findByText('Project detail — [FIXTURE] demo-repo')).toBeInTheDocument()
    expect(screen.getByText('vitest')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '[FIXTURE] demo-repo' })).toHaveAttribute('aria-expanded', 'true')
  })

  it('shows a project detail error with retry', async () => {
    mockApi((url) => (url.includes('/api/v1/projects/proj-fixture-1') ? jsonResponse({ error: { code: 'not_found', message: 'fixture project missing' } }, 404) : null))
    renderWithRouter(<ProjectsPage />)
    fireEvent.click(await screen.findByRole('button', { name: '[FIXTURE] demo-repo' }))
    expect(await screen.findByText('fixture project missing')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
  })

  it('gives audit buttons accessible names that include the project name', async () => {
    mockApi()
    renderWithRouter(<ProjectsPage />)
    expect(await screen.findByRole('button', { name: 'Audit [FIXTURE] demo-repo' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Audit and auto repair [FIXTURE] demo-repo' })).toBeInTheDocument()
  })
})

describe('Audit Center page', () => {
  it('validates the new-audit form and lists audits with readable stage labels', async () => {
    mockApi()
    renderWithRouter(<AuditCenterPage />)
    fireEvent.click(screen.getByRole('button', { name: 'Start' }))
    expect(await screen.findByText('Enter a project path on the server filesystem.')).toBeInTheDocument()
    expect(await screen.findByRole('link', { name: 'task-fixture-1' })).toBeInTheDocument()
    expect(screen.getByText('final reporting')).toBeInTheDocument()
  })

  it('renders workflow progress, stage errors, findings and events', async () => {
    mockApi()
    renderWithRouter(<Routes><Route path="/audits/:taskId" element={<AuditCenterPage />} /></Routes>, ['/audits/task-fixture-1'])
    expect(await screen.findByRole('heading', { name: /Audit task-fixture-1/ })).toBeInTheDocument()
    expect(screen.getByRole('progressbar', { name: 'Workflow progress' })).toHaveAttribute('aria-valuenow', '13')
    expect(screen.getByText('fixture analyzer timeout')).toBeInTheDocument()
    expect(await screen.findByRole('link', { name: '[FIXTURE] Off-by-one in pagination helper' })).toBeInTheDocument()
    await waitFor(() => expect(screen.getByText('task_completed')).toBeInTheDocument())
    expect(screen.getByRole('link', { name: 'View report' })).toHaveAttribute('href', '/reports?task=task-fixture-1')
  })

  it.each([0, 1, 2])('orders %i repair rounds before reporting without phantom rows', async (rounds) => {
    const order = ['initialize','project_discovery','project_understanding','static_analysis','ai_audit',
      'finding_validation','finding_deduplication','severity_assessment','repair_planning']
    for(let i=1;i<=rounds;i++) {
      for(const key of ['patch_generation','patch_validation','isolated_execution','regression_testing','independent_review']) order.push(`${key}#r${i}`)
    }
    order.push('final_reporting')
    const stages = order.map(key => ({key, stage:key.split('#')[0], status: key === 'ai_audit' || (!rounds && key === 'repair_planning') ? 'skipped':'succeeded'})).reverse()
    mockApi(url => url.endsWith('/api/v1/audits/task-fixture-1') ? jsonResponse({
      ...taskFixture, mode:rounds ? 'audit_fix':'audit', workflow:{...taskFixture.workflow,stages},
    }) : null)
    renderWithRouter(<Routes><Route path="/audits/:taskId" element={<AuditCenterPage />} /></Routes>, ['/audits/task-fixture-1'])
    const list = await screen.findByRole('list', {name:'Workflow stages'})
    const rows = within(list).getAllByRole('listitem')
    expect(rows).toHaveLength(order.length)
    order.forEach((key,i) => {
      const [name,round] = key.split('#')
      expect(rows[i]).toHaveTextContent(name.replaceAll('_',' '))
      if(round) expect(rows[i]).toHaveTextContent(round)
    })
    expect(within(list).queryByText('pending')).toBeNull()
    expect(screen.getByRole('progressbar')).toHaveAttribute('aria-valuenow','100')
  })

  it('shows an error state with retry when the audit cannot be loaded', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => unavailable()))
    renderWithRouter(<Routes><Route path="/audits/:taskId" element={<AuditCenterPage />} /></Routes>, ['/audits/task-fixture-1'])
    expect(await screen.findByText('Fixture API deliberately unavailable')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
  })
})

describe('Findings page', () => {
  it('supports keyboard selection and confirm actions', async () => {
    const fetchMock = mockApi()
    const user = userEvent.setup()
    renderWithRouter(<FindingsPage />)
    const titleButton = await screen.findByRole('button', { name: '[FIXTURE] Off-by-one in pagination helper' })
    titleButton.focus()
    await user.keyboard('{Enter}')
    expect(await screen.findByRole('heading', { level: 3, name: '[FIXTURE] Off-by-one in pagination helper' })).toBeInTheDocument()
    expect(titleButton).toHaveAttribute('aria-pressed', 'true')
    await user.click(screen.getByRole('button', { name: 'Confirm' }))
    expect(await screen.findByText('Finding confirmed')).toBeInTheDocument()
    expect(fetchMock.mock.calls.some(([u, init]) => String(u).includes('/findings/finding-fixture-1/status') && init?.method === 'PATCH')).toBe(true)
  })

  it('clears the previous finding while the next detail loads', async () => {
    let resolveSecond: (r: Response) => void = () => {}
    mockApi((url) => {
      if (url.endsWith('/api/v1/findings/finding-fixture-2')) return new Promise<Response>((resolve) => { resolveSecond = resolve })
      return null
    })
    renderWithRouter(<FindingsPage />, ['/findings?focus=finding-fixture-1'])
    expect(await screen.findByRole('heading', { level: 3, name: '[FIXTURE] Off-by-one in pagination helper' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '[FIXTURE] Redundant array copy in hot loop' }))
    expect(await screen.findByText('Loading finding…')).toBeInTheDocument()
    expect(screen.queryByRole('heading', { level: 3, name: '[FIXTURE] Off-by-one in pagination helper' })).not.toBeInTheDocument()
    resolveSecond(jsonResponse(findingFixtures[1]))
    expect(await screen.findByRole('heading', { level: 3, name: '[FIXTURE] Redundant array copy in hot loop' })).toBeInTheDocument()
    expect(screen.getByText(/generator: fixture-generator/)).toBeInTheDocument()
    expect(screen.getAllByText('+const view = items').length).toBeGreaterThan(0)
  })

  it('sends filter values to the API and shows an empty state', async () => {
    const fetchMock = mockApi()
    const user = userEvent.setup()
    renderWithRouter(<FindingsPage />)
    await screen.findByRole('button', { name: '[FIXTURE] Off-by-one in pagination helper' })
    await user.selectOptions(screen.getByLabelText('Severity'), 'P2')
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).includes('severity=P2'))).toBe(true))
    await waitFor(() => expect(screen.queryByRole('button', { name: '[FIXTURE] Off-by-one in pagination helper' })).not.toBeInTheDocument())
    await user.type(screen.getByLabelText('Search'), 'no-match')
    expect(await screen.findByText('No findings match these filters')).toBeInTheDocument()
  })

  it('does not show a late confirm result on the finding selected afterwards', async () => {
    let resolveConfirm: (r: Response) => void = () => {}
    mockApi((url, init) => {
      if (url.includes('/findings/finding-fixture-1/status') && init?.method === 'PATCH') {
        return new Promise<Response>((resolve) => { resolveConfirm = resolve })
      }
      return null
    })
    renderWithRouter(<FindingsPage />, ['/findings?focus=finding-fixture-1'])
    expect(await screen.findByRole('heading', { level: 3, name: '[FIXTURE] Off-by-one in pagination helper' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }))
    fireEvent.click(screen.getByRole('button', { name: '[FIXTURE] Redundant array copy in hot loop' }))
    expect(await screen.findByRole('heading', { level: 3, name: '[FIXTURE] Redundant array copy in hot loop' })).toBeInTheDocument()
    await act(async () => {
      resolveConfirm(jsonResponse({ ...findingFixtures[0], status: 'confirmed' }))
      await new Promise((resolve) => setTimeout(resolve, 20))
    })
    expect(screen.queryByText('Finding confirmed')).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 3, name: '[FIXTURE] Redundant array copy in hot loop' })).toBeInTheDocument()
  })

  it('does not show a late action failure or busy state on the finding selected afterwards', async () => {
    let resolveRepair: (r: Response) => void = () => {}
    mockApi((url, init) => {
      if (url.includes('/findings/finding-fixture-2/repair') && init?.method === 'POST') {
        return new Promise<Response>((resolve) => { resolveRepair = resolve })
      }
      return null
    })
    renderWithRouter(<FindingsPage />, ['/findings?focus=finding-fixture-2'])
    fireEvent.click(await screen.findByRole('button', { name: 'Repair now' }))
    expect(screen.getByRole('button', { name: 'Repairing…' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '[FIXTURE] Off-by-one in pagination helper' }))
    expect(await screen.findByRole('heading', { level: 3, name: '[FIXTURE] Off-by-one in pagination helper' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Repairing…' })).not.toBeInTheDocument()
    await act(async () => {
      resolveRepair(jsonResponse({ error: { code: 'repair_conflict', message: 'fixture repair rejected' } }, 409))
      await new Promise((resolve) => setTimeout(resolve, 20))
    })
    expect(screen.queryByText('fixture repair rejected')).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 3, name: '[FIXTURE] Off-by-one in pagination helper' })).toBeInTheDocument()
  })

  it('keeps a repair disabled when returning to its finding and drops its old banner after A -> B -> A', async () => {
    const repairs: Array<(r: Response) => void> = []
    mockApi((url, init) => {
      if (url.includes('/findings/finding-fixture-2/repair') && init?.method === 'POST') {
        return new Promise<Response>((resolve) => { repairs.push(resolve) })
      }
      return null
    })
    renderWithRouter(<FindingsPage />, ['/findings?focus=finding-fixture-2'])
    fireEvent.click(await screen.findByRole('button', { name: 'Repair now' }))
    expect(screen.getByRole('button', { name: 'Repairing…' })).toBeDisabled()
    expect(repairs).toHaveLength(1)

    fireEvent.click(screen.getByRole('button', { name: '[FIXTURE] Off-by-one in pagination helper' }))
    expect(await screen.findByRole('heading', { level: 3, name: '[FIXTURE] Off-by-one in pagination helper' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Repair/ })).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: '[FIXTURE] Redundant array copy in hot loop' }))
    expect(await screen.findByRole('heading', { level: 3, name: '[FIXTURE] Redundant array copy in hot loop' })).toBeInTheDocument()
    const stillBusy = screen.getByRole('button', { name: 'Repairing…' })
    expect(stillBusy).toBeDisabled()
    fireEvent.click(stillBusy)
    expect(repairs).toHaveLength(1)

    await act(async () => {
      repairs[0](jsonResponse({ finding: { ...findingFixtures[1], status: 'fixed' }, outcome: { status: 'succeeded', message: 'first fixture repair', verified: true } }))
      await new Promise((resolve) => setTimeout(resolve, 20))
    })
    expect(screen.queryByText(/first fixture repair/)).not.toBeInTheDocument()
    const again = screen.getByRole('button', { name: 'Repair now' })
    expect(again).toBeEnabled()

    fireEvent.click(again)
    expect(repairs).toHaveLength(2)
    expect(screen.getByRole('button', { name: 'Repairing…' })).toBeDisabled()
    await act(async () => {
      repairs[1](jsonResponse({ finding: { ...findingFixtures[1], status: 'fixed' }, outcome: { status: 'succeeded', message: 'second fixture repair', verified: true } }))
      await new Promise((resolve) => setTimeout(resolve, 20))
    })
    expect(await screen.findByText(/second fixture repair/)).toBeInTheDocument()
    expect(screen.queryByText(/first fixture repair/)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Repair now' })).toBeEnabled()
  })

  it('shows an action error when repair fails', async () => {
    mockApi((url) => (url.includes('/findings/finding-fixture-2/repair') ? jsonResponse({ error: { message: 'fixture repair rejected' } }, 409) : null))
    const user = userEvent.setup()
    renderWithRouter(<FindingsPage />, ['/findings?focus=finding-fixture-2'])
    const repair = await screen.findByRole('button', { name: 'Repair now' })
    await user.click(repair)
    expect(await screen.findByText('fixture repair rejected')).toBeInTheDocument()
  })
})

describe('Repair Center page', () => {
  it('loads a repair attempt with patch, tests and review checks', async () => {
    mockApi()
    const user = userEvent.setup()
    renderWithRouter(<RepairCenterPage />)
    const attempt = await screen.findByRole('button', { name: /attempt #1/ })
    await user.click(attempt)
    expect(await screen.findByText(/Patch \(fixture-generator/)).toBeInTheDocument()
    expect(screen.getAllByText('+const view = items').length).toBeGreaterThan(0)
    expect(screen.getByText('unit')).toBeInTheDocument()
    expect(screen.getAllByText('passed').length).toBeGreaterThan(0)
    expect(screen.getByText('tests pass')).toBeInTheDocument()
    expect(screen.getByText('patch scoped')).toBeInTheDocument()
    expect(attempt).toHaveAttribute('aria-pressed', 'true')
  })

  it('shows an empty state when there are no repair attempts', async () => {
    mockApi((url) => (url.includes('/api/v1/repairs') ? jsonResponse(page([])) : null))
    renderWithRouter(<RepairCenterPage />)
    expect(await screen.findByText('No repair attempts yet')).toBeInTheDocument()
  })
})

describe('Reports page', () => {
  it('renders sanitized markdown and export links', async () => {
    mockApi()
    const { container } = renderWithRouter(<ReportsPage />)
    expect(await screen.findByText('Fixture Report')).toBeInTheDocument()
    const report = container.querySelector<HTMLElement>('.report-md')!
    expect(report.querySelector('script')).toBeNull()
    expect(report.querySelector('img[onerror]')).toBeNull()
    expect(report.innerHTML).not.toContain('javascript:')
    expect(within(report).getByText('unsafe').closest('a')?.getAttribute('href')).toBeNull()
    expect(within(report).getByText('safe').closest('a')).toHaveAttribute('rel', 'noopener noreferrer')
    expect(screen.getByRole('link', { name: 'Download report as Markdown' })).toHaveAttribute('href', '/api/v1/reports/report-fixture-1/export?format=markdown')
  })

  it('resolves a report by task filter and reports missing task reports', async () => {
    const fetchMock = mockApi()
    renderWithRouter(<ReportsPage />, ['/reports?task=task-fixture-1'])
    expect(await screen.findByRole('heading', { name: 'Report report-fixture-1' })).toBeInTheDocument()
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes('/api/v1/reports/by-task/task-fixture-1'))).toBe(true)
  })

  it('shows an error when the task report lookup fails', async () => {
    mockApi((url) => (url.includes('/api/v1/reports/by-task/missing-task') ? jsonResponse({ error: { code: 'not_found', message: 'fixture report not found' } }, 404) : null))
    renderWithRouter(<ReportsPage />, ['/reports?task=missing-task'])
    expect(await screen.findByText('fixture report not found')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
  })
})

describe('Agent Monitor page', () => {
  it('auto-selects the first task and renders executions with summary', async () => {
    mockApi()
    renderWithRouter(<AgentMonitorPage />)
    expect(await screen.findByText('[FIXTURE] correctness-reviewer')).toBeInTheDocument()
    expect(screen.getByLabelText('Audit task')).toHaveValue('task-fixture-1')
    expect(screen.getByText('fixture provider unavailable')).toBeInTheDocument()
    expect(screen.getByText('Reviewed 12 fixture files')).toBeInTheDocument()
    expect(screen.getByText('1,500')).toBeInTheDocument()
  })

  it('uses the task query parameter and shows an audits error', async () => {
    mockApi((url) => (url.includes('/api/v1/audits') && !url.includes('/agents') && !url.includes('/events') && !url.includes('/findings') ? jsonResponse({ error: { message: 'fixture audits unavailable' } }, 503) : null))
    renderWithRouter(<AgentMonitorPage />, ['/agents?task=task-fixture-1'])
    expect(await screen.findByText('fixture audits unavailable')).toBeInTheDocument()
    expect(await screen.findByText('[FIXTURE] correctness-reviewer')).toBeInTheDocument()
  })

  it('shows the empty state when no tasks exist', async () => {
    mockApi((url) => (url.includes('/api/v1/audits') && !url.includes('/agents') && !url.includes('/events') && !url.includes('/findings') ? jsonResponse(page([])) : null))
    renderWithRouter(<AgentMonitorPage />)
    expect(await screen.findByText('No audit task selected')).toBeInTheDocument()
  })
})

describe('Settings page', () => {
  it('validates number fields, saves config and runs doctor', async () => {
    const fetchMock = mockApi()
    const user = userEvent.setup()
    renderWithRouter(<SettingsPage />)
    const input = await screen.findByLabelText('max_files')
    expect(input).toHaveValue('100')
    await user.clear(input)
    await user.type(input, 'abc')
    await user.click(screen.getByRole('button', { name: 'Save max_files' }))
    expect(await screen.findByText('Expected a number')).toBeInTheDocument()
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'PUT')).toBe(false)
    await user.clear(input)
    await user.type(input, '55')
    await user.click(screen.getByRole('button', { name: 'Save max_files' }))
    expect(await screen.findByText('saved')).toBeInTheDocument()
    const putCall = fetchMock.mock.calls.find(([, init]) => init?.method === 'PUT')
    expect(putCall).toBeTruthy()
    expect(JSON.parse(String(putCall![1]!.body))).toEqual({ key: 'audit.max_files', value: 55 })
    await user.click(screen.getByRole('button', { name: 'Run doctor' }))
    expect(await screen.findByText('fixture database reachable')).toBeInTheDocument()
    expect(screen.getByText('sandbox')).toBeInTheDocument()
  })

  it('respects policy locks and runs offline diagnostics unless explicitly opted in', async () => {
    const fetchMock = mockApi()
    const user = userEvent.setup()
    renderWithRouter(<SettingsPage />)
    expect(await screen.findByLabelText('allow_network')).toBeDisabled()
    expect(screen.getByLabelText('require_review')).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Save run_tests' })).toBeNull()
    const box = screen.getByLabelText(/Contact model providers/)
    expect(box).not.toBeChecked()
    await user.click(screen.getByRole('button', { name: 'Run doctor' }))
    expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith('check_providers=false'))).toBe(true)
    expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith('check_providers=true'))).toBe(false)
    await user.click(box)
    await user.click(screen.getByRole('button', { name: 'Run doctor' }))
    expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith('check_providers=true'))).toBe(true)
    expect(box).not.toBeChecked()
  })

  it('shows config load errors with retry', async () => {
    mockApi((url) => (url.includes('/api/v1/config') ? jsonResponse({ error: { message: 'fixture config unavailable' } }, 500) : null))
    renderWithRouter(<SettingsPage />)
    expect(await screen.findByText('fixture config unavailable')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
  })
})
