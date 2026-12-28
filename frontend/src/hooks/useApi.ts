import { useCallback, useEffect, useRef, useState } from 'react'

export interface ApiState<T> {
  data: T | undefined
  error: string | null
  loading: boolean
  reload: () => void
  setData: (value: T) => void
}

/**
 * Run an async loader with loading / error states and manual reload.
 * When `resetOnChange` is enabled, stale data is cleared as soon as the deps change so a detail
 * pane never shows the previously selected record while the new one is loading.
 */
export function useApi<T>(loader: () => Promise<T>, deps: unknown[], options: { intervalMs?: number; resetOnChange?: boolean } = {}): ApiState<T> {
  const [data, setData] = useState<T | undefined>(undefined)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [tick, setTick] = useState(0)
  const loaderRef = useRef(loader)
  loaderRef.current = loader
  const intervalMs = options.intervalMs
  const resetOnChange = options.resetOnChange

  // A polling tick or an incoming event refreshes the same record. Only a
  // different selection invalidates the last successful response.
  useEffect(() => {
    if (resetOnChange) setData(undefined)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, resetOnChange])

  useEffect(() => {
    let alive = true
    setLoading(true)
    setError(null)
    loaderRef
      .current()
      .then((result) => {
        if (!alive) return
        setData(result)
        setError(null)
      })
      .catch((err: unknown) => {
        if (!alive) return
        setError(err instanceof Error ? err.message : String(err))
      })
      .finally(() => {
        if (alive) setLoading(false)
      })
    return () => {
      alive = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick])

  useEffect(() => {
    if (!intervalMs) return
    const id = window.setInterval(() => setTick((t) => t + 1), intervalMs)
    return () => window.clearInterval(id)
  }, [intervalMs])

  const reload = useCallback(() => setTick((t) => t + 1), [])
  return { data, error, loading, reload, setData }
}
