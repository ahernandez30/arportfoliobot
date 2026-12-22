import { useCallback, useState } from 'react'
import { api, errorText } from '../api'
import { usePolling } from '../usePolling'
import type { PositionSummary } from './types'

const REFRESH_MS = 15_000

/** Loads My Position and keeps it fresh while the page is visible. */
export function usePosition() {
  const [data, setData] = useState<PositionSummary | null>(null)
  const [error, setError] = useState<string | null>(null)
  const load = useCallback(async () => {
    try {
      setData(await api<PositionSummary>('GET', '/api/position'))
      setError(null)
    } catch (e) {
      setError(errorText(e, 'Could not load My Position.'))
    }
  }, [])
  usePolling(load, REFRESH_MS)
  return { data, setData, error }
}

