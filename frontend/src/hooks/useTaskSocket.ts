import { useEffect, useRef, useState } from 'react'
import { taskSocketUrl } from '../api/client'
import type { TaskEvent } from '../api/types'

export interface TaskSocketState {
  connected: boolean
  events: TaskEvent[]
}

/** Subscribe to live task events with automatic reconnect. */
export function useTaskSocket(taskId: string | null, onEvent?: (event: TaskEvent) => void): TaskSocketState {
  const [connected, setConnected] = useState(false)
  const [events, setEvents] = useState<TaskEvent[]>([])
  const onEventRef = useRef(onEvent)
  onEventRef.current = onEvent

  useEffect(() => {
    setEvents([])
    setConnected(false)
    if (!taskId) return
    let socket: WebSocket | null = null
    let disposed = false
    let retries = 0
    let timer: number | undefined
    let refresh: number | undefined
    let last: TaskEvent | undefined

    const connect = () => {
      if (disposed) return
      const ws = new WebSocket(taskSocketUrl(taskId))
      socket = ws
      ws.onopen = () => {
        if (disposed || ws !== socket) return
        retries = 0
        setConnected(true)
      }
      ws.onmessage = (msg) => {
        if (disposed || ws !== socket) return
        let data: TaskEvent
        try {
          data = JSON.parse(String(msg.data)) as TaskEvent
        } catch {
          return
        }
        if (data?.kind !== 'event') return
        setEvents((prev) => [...prev.slice(-499), data])
        // Backlog frames arrive in bursts. Retain every row but notify the
        // snapshot fetcher at most once per window, including the last frame.
        last = data
        if (refresh === undefined) {
          refresh = window.setTimeout(() => {
            refresh = undefined
            if (!disposed && last) onEventRef.current?.(last)
          }, 250)
        }
      }
      ws.onclose = () => {
        if (disposed || ws !== socket) return
        socket = null
        setConnected(false)
        const delay = Math.min(1000 * 2 ** retries, 15000)
        retries += 1
        timer = window.setTimeout(connect, delay)
      }
      ws.onerror = () => ws.close()
    }
    connect()
    return () => {
      disposed = true
      window.clearTimeout(timer)
      window.clearTimeout(refresh)
      socket?.close()
    }
  }, [taskId])

  return { connected, events }
}
