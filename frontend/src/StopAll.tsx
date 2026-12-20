import { useCallback, useEffect, useState } from 'react'
import { api } from './api'
import './StopAll.css'

type Status = { halted: boolean; changed_at: string | null }

/** Stop all trading, on every page: halts every automatic trade (swap machine, LEAPS engine, signals)
 * and cancels working paper orders. Alerts keep coming. A red bar shows while trading is stopped. */
export default function StopAll() {
  const [s, setS] = useState<Status | null>(null)
  const [busy, setBusy] = useState(false)
  const load = useCallback(() => {
    if (document.visibilityState !== 'visible') return
    api<Status>('GET', '/api/trading/status').then(setS).catch(() => {})
  }, [])
  useEffect(() => {
    load()
    const t = window.setInterval(load, 30_000)
    return () => window.clearInterval(t)
  }, [load])

  const flip = async () => {
    if (!s) return
    if (!s.halted && !window.confirm('Stop all trading?\n\nEvery automatic trade stops (swap machine, LEAPS engine, signal trading) and working paper orders are cancelled. Alerts keep coming. You can resume any time.')) return
    setBusy(true)
    try {
      setS(await api<Status>('POST', s.halted ? '/api/trading/resume' : '/api/trading/stop'))
    } finally {
      setBusy(false)
    }
  }

  if (!s) return null
  return s.halted ? (
    <div className="stopall-bar" role="alert">
      <span><b>Trading is stopped.</b> No automatic trades until you resume. Alerts still come.</span>
      <button className="btn btn-small" disabled={busy} onClick={() => void flip()}>Resume trading</button>
    </div>
  ) : (
    <div className="stopall-line">
      <button className="btn btn-small btn-danger stopall-btn" disabled={busy} onClick={() => void flip()}>Stop all trading</button>
    </div>
  )
}
