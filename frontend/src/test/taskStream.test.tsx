import { act, renderHook } from '@testing-library/react'
import { afterEach, it, expect, vi } from 'vitest'
import { useTaskSocket } from '../hooks/useTaskSocket'

class FakeSocket {
  static opened: FakeSocket[] = []
  onopen = () => {}
  onclose = () => {}
  onmessage = (_: { data: string }) => {}
  constructor(public url: string) { FakeSocket.opened.push(this) }
  emit(id: number) { this.onmessage({data: JSON.stringify({ kind: 'event', id })}) }
  close() { /* a close event can arrive late */ }
}

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  FakeSocket.opened = []
})

it('renders every event but batches refresh signals, ignoring frames from obsolete tasks', () => {
  vi.useFakeTimers()
  vi.stubGlobal('WebSocket', FakeSocket)
  const update = vi.fn()
  const hook = renderHook(({ id }) => useTaskSocket(id,update), {initialProps: {id:'first'}})
  const one = FakeSocket.opened[0]
  act(() => { one.onopen(); for(let i=1;i<48;i++) one.emit(i) })
  expect(hook.result.current.events).toHaveLength(47)
  act(() => { vi.advanceTimersByTime(300) })
  expect(update).toHaveBeenCalledTimes(1)
  expect(update).toHaveBeenLastCalledWith(expect.objectContaining({id:47}))
  act(() => { one.emit(48) })
  hook.rerender({id:'second'})
  const two = FakeSocket.opened[1]
  act(() => { two.onopen(); one.onclose(); one.emit(49); two.emit(50); vi.advanceTimersByTime(3000) })
  expect(FakeSocket.opened).toHaveLength(2)
  expect(update).toHaveBeenCalledTimes(2)
  expect(hook.result.current.connected).toBe(true)
  expect(hook.result.current.events.map(e => e.id)).toEqual([50])
  act(() => { two.onclose(); vi.advanceTimersByTime(1100) })
  expect(FakeSocket.opened).toHaveLength(3)
  expect(hook.result.current.connected).toBe(false)
  hook.unmount()
})
