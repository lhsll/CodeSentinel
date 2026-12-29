import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { TaskEvent } from '../api/types'
import { AuditCenterPage } from '../pages/AuditCenter'
import { page, taskFixture } from './fixtures'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

/**
 * Events exactly as `GET /api/v1/audits/{id}/events` and the task WebSocket emit them from
 * `serializers.event_to_dict`: an `id`, `task_id`, `type`, `payload` and `created_at` stamp.
 * There is no `ts` field on the wire.
 */
const persistedEvents = [
  { id: 1, task_id: 'task-fixture-1', type: 'task_started', payload: { fixture: true }, created_at: '2026-01-01T00:00:01Z' },
  { id: 2, task_id: 'task-fixture-1', type: 'task_completed', payload: { fixture: true, findings: 2 }, created_at: '2026-01-01T00:05:00Z' },
] as unknown as TaskEvent[]

class SilentSocket {
  onopen = () => {}
  onclose = () => {}
  onmessage = (_: { data: string }) => {}
  onerror = () => {}
  close() {}
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('Audit Center live event log', () => {
  it('renders persisted event times from the API timestamp field', async () => {
    vi.stubGlobal('WebSocket', SilentSocket)
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/api/v1/audits/task-fixture-1/events')) return jsonResponse({ items: persistedEvents })
      if (url.includes('/api/v1/audits/task-fixture-1/findings')) return jsonResponse(page([]))
      if (url.includes('/api/v1/audits/task-fixture-1/agents')) return jsonResponse({ items: [] })
      if (url.includes('/api/v1/audits/task-fixture-1')) return jsonResponse(taskFixture)
      return jsonResponse(page([]))
    }))

    render(
      <MemoryRouter initialEntries={['/audits/task-fixture-1']}>
        <Routes>
          <Route path="/audits/:taskId" element={<AuditCenterPage />} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByText('task_completed')).toBeInTheDocument()
    expect(screen.getByText('task_started')).toBeInTheDocument()
    expect(screen.queryByText('Invalid Date')).not.toBeInTheDocument()
    const expected = new Date('2026-01-01T00:05:00Z').toLocaleTimeString()
    expect(screen.getAllByText(expected).length).toBeGreaterThan(0)
  })

  it('still uses the ts field when a stream frame provides it', async () => {
    vi.stubGlobal('WebSocket', SilentSocket)
    const streamed = [{ id: 1, type: 'task_started', task_id: 'task-fixture-1', payload: {}, ts: '2026-01-01T00:00:01Z', kind: 'event' }]
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.includes('/api/v1/audits/task-fixture-1/events')) return jsonResponse({ items: streamed })
      if (url.includes('/api/v1/audits/task-fixture-1/findings')) return jsonResponse(page([]))
      if (url.includes('/api/v1/audits/task-fixture-1')) return jsonResponse(taskFixture)
      return jsonResponse(page([]))
    }))

    render(
      <MemoryRouter initialEntries={['/audits/task-fixture-1']}>
        <Routes>
          <Route path="/audits/:taskId" element={<AuditCenterPage />} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByText('task_started')).toBeInTheDocument()
    expect(screen.queryByText('Invalid Date')).not.toBeInTheDocument()
    const expected = new Date('2026-01-01T00:00:01Z').toLocaleTimeString()
    expect(screen.getAllByText(expected).length).toBeGreaterThan(0)
  })
})
