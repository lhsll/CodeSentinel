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
  // Bumped whenever the selection changes or the hook unmounts. A response for an older
  // selection is dropped even if it settles after the newer selection already rendered.
  const generationRef = useRef(0)
  // Single-flight: at most one request per selection is in flight, so a slow API cannot pile up
  // one request per poll tick. A poll tick that arrives while a request runs is dropped (that
  // request already reads current server state); an explicit reload is remembered and issued as
  // soon as the running request settles.
  const inflightRef = useRef<{ generation: number } | null>(null)
  const pendingReloadRef = useRef(false)
  const reloadRequestedRef = useRef(false)

  // A polling tick or an incoming event refreshes the same record. Only a
  // different selection invalidates the last successful response.
  useEffect(() => {
    if (resetOnChange) setData(undefined)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, resetOnChange])

  useEffect(() => {
    generationRef.current += 1
    pendingReloadRef.current = false
    return () => {
      generationRef.current += 1
      pendingReloadRef.current = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps)

  useEffect(() => {
    const generation = generationRef.current
    const force = reloadRequestedRef.current
    reloadRequestedRef.current = false
    const running = inflightRef.current
    if (running && running.generation === generation) {
      if (force) pendingReloadRef.current = true
      return
    }
    const token = { generation }
    inflightRef.current = token
    setLoading(true)
    setError(null)
    const finish = (apply: () => void) => {
      if (inflightRef.current === token) inflightRef.current = null
      // A response for a previous selection never touches the newer selection's state.
      if (token.generation !== generationRef.current) return
      const followUp = pendingReloadRef.current
      pendingReloadRef.current = false
      apply()
      if (followUp) {
        reloadRequestedRef.current = true
        setTick((t) => t + 1)
        return
      }
      setLoading(false)
    }
    loaderRef
      .current()
      .then(
        (result) => finish(() => {
          setData(result)
          setError(null)
        }),
        (err: unknown) => finish(() => {
          setError(err instanceof Error ? err.message : String(err))
        }),
      )
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick])

  useEffect(() => {
    if (!intervalMs) return
    const id = window.setInterval(() => setTick((t) => t + 1), intervalMs)
    return () => window.clearInterval(id)
  }, [intervalMs])

  const reload = useCallback(() => {
    reloadRequestedRef.current = true
    setTick((t) => t + 1)
  }, [])
  return { data, error, loading, reload, setData }
}
