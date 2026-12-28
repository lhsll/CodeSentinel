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
    if (!taskId) return
    let socket: WebSocket | null = null
    let disposed = false
    let retries = 0
    let timer: number | undefined

    const connect = () => {
      if (disposed) return
      socket = new WebSocket(taskSocketUrl(taskId))
      socket.onopen = () => {
        retries = 0
        setConnected(true)
      }
      socket.onmessage = (msg) => {
        try {
          const data = JSON.parse(String(msg.data)) as TaskEvent
          if (data.kind === 'event') {
            setEvents((prev) => [...prev.slice(-499), data])
            onEventRef.current?.(data)
          }
        } catch {
          /* ignore malformed frame */
        }
      }
      socket.onclose = () => {
        setConnected(false)
        if (disposed) return
        const delay = Math.min(1000 * 2 ** retries, 15000)
        retries += 1
        timer = window.setTimeout(connect, delay)
      }
      socket.onerror = () => {
        socket?.close()
      }
    }
    connect()
    return () => {
      disposed = true
      if (timer) window.clearTimeout(timer)
      socket?.close()
    }
  }, [taskId])

  return { connected, events }
}
