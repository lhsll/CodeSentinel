import { act, render, screen, waitFor } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { useApi } from '../hooks/useApi'

function Probe({ loader, resetOnChange }: { loader: (id: string) => Promise<string>; resetOnChange: boolean }) {
  const [id, setId] = useState('a')
  const state = useApi(() => loader(id), [id], { resetOnChange })
  return (
    <div>
      <button onClick={() => setId('b')}>switch</button>
      <button onClick={state.reload}>refresh</button>
      <span data-testid="loading">{String(state.loading)}</span>
      <span data-testid="data">{state.data ?? 'none'}</span>
      <span data-testid="error">{state.error ?? 'none'}</span>
    </div>
  )
}

function PollProbe({ loader }: { loader: (id: string) => Promise<string> }) {
  const [id, setId] = useState('a')
  const state = useApi(() => loader(id), [id], { intervalMs: 4000, resetOnChange: true })
  return (
    <div>
      <button onClick={() => setId('b')}>switch</button>
      <button onClick={state.reload}>refresh</button>
      <span data-testid="loading">{String(state.loading)}</span>
      <span data-testid="data">{state.data ?? 'none'}</span>
      <span data-testid="error">{state.error ?? 'none'}</span>
    </div>
  )
}

type Deferred = {
  id: string
  resolve: (value: string) => void
  reject: (reason: unknown) => void
}

function deferredLoader() {
  const pending: Deferred[] = []
  const loader = vi.fn((id: string) => new Promise<string>((resolve, reject) => { pending.push({ id, resolve, reject }) }))
  return { loader, pending }
}

afterEach(() => {
  vi.useRealTimers()
})

describe('useApi', () => {
  it('keeps visible detail during same-id reloads and after a network interruption', async () => {
    let rejectReload: (reason: Error) => void = () => {}
    const loader = vi.fn().mockResolvedValueOnce('A').mockImplementationOnce(() => new Promise<string>((_,reject) => { rejectReload = reject }))
    render(<Probe loader={loader} resetOnChange />)
    await waitFor(() => expect(screen.getByTestId('data')).toHaveTextContent('A'))
    act(() => screen.getByText('refresh').click())
    expect(screen.getByTestId('loading')).toHaveTextContent('true')
    expect(screen.getByTestId('data')).toHaveTextContent('A')
    act(() => rejectReload(new Error('offline')))
    await waitFor(() => expect(screen.getByTestId('error')).toHaveTextContent('offline'))
    expect(screen.getByTestId('data')).toHaveTextContent('A')
  })

  it('clears stale data when deps change with resetOnChange', async () => {
    let resolveB: (value: string) => void = () => {}
    const loader = vi.fn((id: string) => (id === 'a' ? Promise.resolve('A') : new Promise<string>((resolve) => { resolveB = resolve })))
    render(<Probe loader={loader} resetOnChange />)
    await waitFor(() => expect(screen.getByTestId('data')).toHaveTextContent('A'))
    act(() => screen.getByText('switch').click())
    expect(screen.getByTestId('data')).toHaveTextContent('none')
    expect(screen.getByTestId('loading')).toHaveTextContent('true')
    act(() => resolveB('B'))
    await waitFor(() => expect(screen.getByTestId('data')).toHaveTextContent('B'))
    expect(screen.getByTestId('loading')).toHaveTextContent('false')
  })

  it('keeps previous data when resetOnChange is false and reports errors', async () => {
    const loader = vi.fn((id: string) => (id === 'a' ? Promise.resolve('A') : Promise.reject(new Error('fixture failure'))))
    render(<Probe loader={loader} resetOnChange={false} />)
    await waitFor(() => expect(screen.getByTestId('data')).toHaveTextContent('A'))
    act(() => screen.getByText('switch').click())
    await waitFor(() => expect(screen.getByTestId('error')).toHaveTextContent('fixture failure'))
    expect(screen.getByTestId('data')).toHaveTextContent('A')
  })
})

describe('useApi polling', () => {
  it('keeps a single request in flight and still shows data when the API is slower than the interval', async () => {
    vi.useFakeTimers()
    const { loader, pending } = deferredLoader()
    render(<PollProbe loader={loader} />)
    expect(loader).toHaveBeenCalledTimes(1)

    // Poll ticks while the first request is still running never stack a second request.
    await act(async () => { vi.advanceTimersByTime(12000) })
    expect(loader).toHaveBeenCalledTimes(1)

    await act(async () => { pending[0].resolve('A') })
    expect(screen.getByTestId('data')).toHaveTextContent('A')
    expect(screen.getByTestId('loading')).toHaveTextContent('false')

    // The next tick starts one fresh request; the visible record stays during the refresh.
    await act(async () => { vi.advanceTimersByTime(4000) })
    expect(loader).toHaveBeenCalledTimes(2)
    expect(screen.getByTestId('data')).toHaveTextContent('A')
    expect(screen.getByTestId('loading')).toHaveTextContent('true')

    await act(async () => { pending[1].resolve('B') })
    expect(screen.getByTestId('data')).toHaveTextContent('B')
    expect(screen.getByTestId('loading')).toHaveTextContent('false')
  })

  it('keeps the last data and clears loading through a slow success, failure and recovery', async () => {
    vi.useFakeTimers()
    const { loader, pending } = deferredLoader()
    render(<PollProbe loader={loader} />)

    await act(async () => { vi.advanceTimersByTime(10000) })
    await act(async () => { pending[0].resolve('A') })
    expect(screen.getByTestId('data')).toHaveTextContent('A')
    expect(screen.getByTestId('loading')).toHaveTextContent('false')

    await act(async () => { vi.advanceTimersByTime(4000) })
    await act(async () => { vi.advanceTimersByTime(12000) })
    expect(loader).toHaveBeenCalledTimes(2)
    await act(async () => { pending[1].reject(new Error('offline')) })
    expect(screen.getByTestId('error')).toHaveTextContent('offline')
    expect(screen.getByTestId('data')).toHaveTextContent('A')
    expect(screen.getByTestId('loading')).toHaveTextContent('false')

    await act(async () => { vi.advanceTimersByTime(4000) })
    expect(loader).toHaveBeenCalledTimes(3)
    await act(async () => { pending[2].resolve('B') })
    expect(screen.getByTestId('data')).toHaveTextContent('B')
    expect(screen.getByTestId('error')).toHaveTextContent('none')
    expect(screen.getByTestId('loading')).toHaveTextContent('false')
    expect(pending).toHaveLength(3)
  })

  it('runs a reload requested during an in-flight request right after it settles', async () => {
    vi.useFakeTimers()
    const { loader, pending } = deferredLoader()
    render(<PollProbe loader={loader} />)
    expect(loader).toHaveBeenCalledTimes(1)

    act(() => screen.getByText('refresh').click())
    expect(loader).toHaveBeenCalledTimes(1)
    expect(screen.getByTestId('loading')).toHaveTextContent('true')

    await act(async () => { pending[0].resolve('A') })
    expect(loader).toHaveBeenCalledTimes(2)
    expect(screen.getByTestId('data')).toHaveTextContent('A')
    expect(screen.getByTestId('loading')).toHaveTextContent('true')

    await act(async () => { pending[1].resolve('B') })
    expect(screen.getByTestId('data')).toHaveTextContent('B')
    expect(screen.getByTestId('loading')).toHaveTextContent('false')
  })

  it('drops a late response and a late error from a previous selection', async () => {
    vi.useFakeTimers()
    const { loader, pending } = deferredLoader()
    render(<PollProbe loader={loader} />)

    act(() => screen.getByText('switch').click())
    await act(async () => {})
    expect(pending.map((p) => p.id)).toEqual(['a', 'b'])

    await act(async () => { pending[1].resolve('B') })
    expect(screen.getByTestId('data')).toHaveTextContent('B')
    expect(screen.getByTestId('loading')).toHaveTextContent('false')

    await act(async () => { pending[0].resolve('A') })
    expect(screen.getByTestId('data')).toHaveTextContent('B')
    expect(screen.getByTestId('error')).toHaveTextContent('none')
  })

  it('never lets a stale rejection replace the newer selection data', async () => {
    vi.useFakeTimers()
    const { loader, pending } = deferredLoader()
    render(<PollProbe loader={loader} />)

    act(() => screen.getByText('switch').click())
    await act(async () => {})
    await act(async () => { pending[1].resolve('B') })
    expect(screen.getByTestId('data')).toHaveTextContent('B')

    await act(async () => { pending[0].reject(new Error('stale failure')) })
    expect(screen.getByTestId('data')).toHaveTextContent('B')
    expect(screen.getByTestId('error')).toHaveTextContent('none')
    expect(screen.getByTestId('loading')).toHaveTextContent('false')
  })

  it('stops polling and ignores responses after unmount', async () => {
    vi.useFakeTimers()
    const { loader, pending } = deferredLoader()
    const view = render(<PollProbe loader={loader} />)
    expect(loader).toHaveBeenCalledTimes(1)

    view.unmount()
    await act(async () => { pending[0].resolve('A') })
    await act(async () => { vi.advanceTimersByTime(20000) })
    expect(loader).toHaveBeenCalledTimes(1)
  })
})
