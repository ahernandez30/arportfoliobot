import { useCallback, useEffect, useState } from 'react'
import { api, ApiError } from '../api'
import type { PositionSummary } from './types'

const REFRESH_MS = 15_000

/** Loads My Position and keeps it fresh while the page is visible. */
export function usePosition() {
  const [data, setData] = useState<PositionSummary | null>(null)
  const [error, setError] = useState<string | null>(null)
  const load = useCallback(async () => {
    if (document.visibilityState !== 'visible') return
    try {
      setData(await api<PositionSummary>('GET', '/api/position'))
      setError(null)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Could not load My Position.')
    }
  }, [])
  useEffect(() => {
    void load()
    const t = window.setInterval(() => void load(), REFRESH_MS)
    return () => window.clearInterval(t)
  }, [load])
  return { data, setData, error }
}

