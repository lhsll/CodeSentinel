import { act, render, screen, waitFor } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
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
