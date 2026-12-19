import { useEffect, useState } from 'react'
import { api, ApiError } from '../api'
import { changeClass, formatPct, formatPrice } from './bars'
import ChainPicker, { type ChainPick } from '../swaps/ChainPicker'
import { occSymbol } from './occ'
import '../swaps/swaps.css'
import './market.css'

type Row = {
  contract: string
  found: boolean
  label: string
  underlying: string | null
  underlying_last: number | null
  days_left: number | null
  price: number | null
  bid: number | null
  ask: number | null
  change: Record<'1D' | '1W' | '1M' | '3M' | '6M', number | null>
}

const PERIODS = [['1D', '1 day'], ['1W', '1 week'], ['1M', '1 month'], ['3M', '3 months'], ['6M', '6 months']] as const
const REFRESH_MS = 15_000

/** A watchlist of option contracts: price now and how much each moved over 1 day, 1 week, 1 month,
 * 3 months and 6 months. Type a ticker, pick from the option chain, add it. */
export default function ContractWatchlist({ contracts, onChange, defaultSymbol }: {
  contracts: string[]
  onChange: (next: string[]) => void
  defaultSymbol: string
}) {
  const [rows, setRows] = useState<Row[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [adding, setAdding] = useState(contracts.length === 0)
  const key = contracts.join(',')

  useEffect(() => {
    if (!key) return
    let cancelled = false
    const load = () => {
      if (document.visibilityState !== 'visible') return
      api<{ rows: Row[] }>('GET', `/api/market/contracts?symbols=${encodeURIComponent(key)}`)
        .then((r) => { if (!cancelled) { setRows(r.rows); setError(null) } })
        .catch((e) => !cancelled && setError(e instanceof ApiError ? e.message : 'Could not load the contracts.'))
    }
    load()
    const t = window.setInterval(load, REFRESH_MS)
    return () => { cancelled = true; window.clearInterval(t) }
  }, [key])

  function add(p: ChainPick) {
    const sym = occSymbol(p.underlying, p.expiration, p.option_type, p.strike)
    if (!contracts.includes(sym)) onChange([...contracts, sym])
    setAdding(false)
  }

  const shown = key ? rows?.filter((r) => contracts.includes(r.contract)) ?? null : []
  return (
    <div className="contract-watch">
      <div className="actions">
        <button type="button" className={`btn btn-small ${adding ? '' : 'btn-primary'}`} onClick={() => setAdding((a) => !a)}>
          {adding ? 'Close the chain' : '+ Add a contract'}
        </button>
        {contracts.length > 0 && <span className="muted small">{contracts.length} contract{contracts.length === 1 ? '' : 's'} · price is the middle of bid and ask</span>}
      </div>
      {adding && <ChainPicker defaultSymbol={defaultSymbol} value={null} onPick={add} />}
      {error && <p className="msg msg-warn">{error}</p>}
      {contracts.length === 0 && !adding && <p className="muted">No contracts yet. Add one from the option chain.</p>}
      {shown && shown.length > 0 && (
        <div className="table-wrap">
          <table className="table watchlist compact">
            <thead>
              <tr>
                <th>Contract</th><th className="right">Price</th>
                {PERIODS.map(([, label]) => <th key={label} className="right">{label}</th>)}
                <th className="right">Days left</th><th />
              </tr>
            </thead>
            <tbody>
              {shown.map((r) => (
                <tr key={r.contract}>
                  <td>
                    <span className="sym">{r.label}</span>
                    {!r.found && <span className="muted"> not found</span>}
                    {r.underlying_last != null && <span className="muted small"> · {r.underlying} {formatPrice(r.underlying_last)}</span>}
                  </td>
                  <td className="num right" title={r.bid != null ? `bid ${formatPrice(r.bid)} / ask ${formatPrice(r.ask)}` : undefined}>{formatPrice(r.price)}</td>
                  {PERIODS.map(([p]) => (
                    <td key={p} className={`num right ${changeClass(r.change[p])}`}>{formatPct(r.change[p])}</td>
                  ))}
                  <td className={`num right ${r.days_left != null && r.days_left < 60 ? 'loss' : ''}`}>{r.days_left ?? '—'}</td>
                  <td className="right">
                    <button type="button" className="btn btn-small" aria-label={`Remove ${r.label}`}
                      onClick={() => onChange(contracts.filter((c) => c !== r.contract))}>Remove</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {key && !rows && !error && <p className="muted">Loading…</p>}
    </div>
  )
}
