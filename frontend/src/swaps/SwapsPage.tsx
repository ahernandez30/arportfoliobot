import { useCallback, useEffect, useState } from 'react'
import { api, ApiError } from '../api'
import { useMe } from '../auth'
import { alerting } from './logic'
import NewPairForm from './NewPairForm'
import NotificationsPanel from './NotificationsPanel'
import PairCard from './PairCard'
import type { GroupRow } from '../decision/types'
import type { Listing } from './types'
import './swaps.css'

const REFRESH_MS = 10_000

/** Swaps: track pairs of option contracts to rotate capital between, and when to swap. */
export default function SwapsPage() {
  const me = useMe()
  const [data, setData] = useState<Listing | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [adding, setAdding] = useState(false)
  const [archived, setArchived] = useState(false)
  const [checks, setChecks] = useState<Record<number, GroupRow>>({})

  const load = useCallback(async () => {
    if (document.visibilityState !== 'visible') return
    try {
      setData(await api<Listing>('GET', `/api/swaps${archived ? '?archived=true' : ''}`))
      setError(null)
      // The same switch checks the Decision tab uses, so both pages agree.
      api<{ groups: GroupRow[] }>('GET', '/api/decision')
        .then((d) => setChecks(Object.fromEntries(d.groups.map((g) => [g.id, g]))))
        .catch(() => {})
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Could not load the swaps.')
    }
  }, [archived])

  useEffect(() => {
    void load()
    const timer = window.setInterval(() => void load(), REFRESH_MS)
    return () => window.clearInterval(timer)
  }, [load])

  const pairs = data?.pairs ?? []
  // Ready means every switch check passed (same as the Decision tab); the edge alone is not enough.
  const hot = pairs.filter((p) => checks[p.id]?.checklists.some((c) => c.all_pass))
  const blocked = alerting(pairs).filter((p) => !hot.includes(p))

  return (
    <div className="page page-wide swaps-page">
      <div className="page-head">
        <div>
          <h1 className="page-title">Option Charts</h1>
          <p className="muted">
            Rotate capital between up to twelve option contracts: sell your Real Position when it is rich against another, and come back
            to your home contract with the same count, keeping the difference as cash. The Real Position is priced at the bid, the others at the ask.
          </p>
        </div>
        <div className="actions">
          <label className="check"><input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} /> Show archived</label>
          {!adding && <button className="btn btn-primary" onClick={() => setAdding(true)}>New group</button>}
        </div>
      </div>

      {hot.length > 0 && (
        <p className="msg msg-ok swap-alert" role="status">
          {hot.map((p) => p.name).join(', ')}: every check passes: swap ready.
        </p>
      )}
      {blocked.length > 0 && (
        <p className="msg msg-warn" role="status">
          {blocked.map((p) => p.name).join(', ')}: past the money alert, but blocked by a check. See the Checks column.
        </p>
      )}
      <NotificationsPanel />
      {data?.detail && <p className="msg msg-warn">{data.detail}</p>}
      {error && <p className="msg msg-error">{error}</p>}

      {adding && <NewPairForm maxLegs={data?.max_legs ?? 5} defaultSymbol={me.settings.watchlist.default_ticker || 'TSLA'} onCancel={() => setAdding(false)} onSaved={(l) => { setData(l); setAdding(false) }} />}

      {data && pairs.length === 0 && !adding && (
        <div className="panel empty">
          <p>No swap groups yet. Create one: pick two to twelve contracts (or take a snapshot from the Dashboard) and mark the one you hold now as your Real Position.</p>
          <button className="btn btn-primary" onClick={() => setAdding(true)}>New group</button>
        </div>
      )}
      {pairs.map((p) => <PairCard key={p.id} pair={p} onSaved={setData} maxLegs={data?.max_legs ?? 12} decision={checks[p.id]} />)}

      {data && pairs.length > 0 && (
        <p className="muted small">
          Updated {new Date(data.as_of).toLocaleTimeString('en-US', { timeStyle: 'medium' })} · refreshes every 10 seconds
          {!data.realtime && ' · prices delayed 15 minutes (sandbox key)'} · recording a swap here does not send an order to a broker.
        </p>
      )}
      {!data && !error && <p className="muted">Loading…</p>}
    </div>
  )
}
