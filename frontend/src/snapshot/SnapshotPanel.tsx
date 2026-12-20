import { useState } from 'react'
import { Link } from 'react-router'
import { api, ApiError } from '../api'
import { formatMoney } from '../money'
import type { HoldingRow } from '../position/types'
import ChainPicker, { type ChainPick } from '../swaps/ChainPicker'
import '../swaps/swaps.css'
import './snapshot.css'

type Leg = { underlying: string; option_type: 'call' | 'put'; strike: number; expiration: string }

type Home = { label: string; underlying: string; option_type: string; strike: number; expiration: string; spot: number; otm_pct: number; price: number; qty: number; value: number; iv: number | null }

type Row = {
  symbol: string
  error?: string
  underlying?: string
  option_type?: 'call' | 'put'
  strike?: number
  expiration?: string
  label?: string
  spot?: number
  otm_pct?: number
  dte?: number
  bid?: number | null
  ask?: number | null
  iv?: number | null
  open_interest?: number | null
  spread_pct?: number | null
  qty?: number
  flags?: string[]
}

type Preview = { home: Home; rows: Row[]; as_of: string; note: string | null }

const legOf = (r: Row): Leg => ({ underlying: r.underlying!, option_type: r.option_type!, strike: r.strike!, expiration: r.expiration! })

/** Add snapshot: pick the home contract and how many you hold; see how many of the comparable contract on
 * every watchlist stock the same money buys right now; save it as the reference for switching. */
export default function SnapshotPanel({ holdings, defaultSymbol, onClose }: { holdings: HoldingRow[]; defaultSymbol: string; onClose: () => void }) {
  const [pick, setPick] = useState<ChainPick | null>(null)
  const [qty, setQty] = useState('')
  const [cost, setCost] = useState('')
  const [preview, setPreview] = useState<Preview | null>(null)
  const [chosen, setChosen] = useState<Set<string>>(new Set())
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState<string | null>(null)
  const [choosing, setChoosing] = useState(true)
  const [linked, setLinked] = useState(false)
  const options = holdings.filter((h) => h.kind === 'option' && h.strike != null && h.expiration && h.option_type)

  const home = (): Leg | null => pick && { underlying: pick.underlying, option_type: pick.option_type, strike: pick.strike, expiration: pick.expiration }
  const body = () => ({ home: home(), home_qty: Number(qty), ...(cost ? { home_cost: Number(cost) } : {}) })

  const fromPosition = (h: HoldingRow) => {
    setPick({ underlying: h.symbol, option_type: h.option_type!, strike: h.strike!, expiration: h.expiration!, bid: null, ask: null })
    setQty(String(h.quantity))
    setPreview(null)
    setChoosing(false)
    setLinked(true)
  }

  const take = async () => {
    if (!pick || !(Number(qty) > 0)) { setError('Pick the home contract and how many you hold.'); return }
    setBusy(true)
    setError(null)
    try {
      const p = await api<Preview>('POST', '/api/snapshots/preview', body())
      setPreview(p)
      setChosen(new Set(p.rows.filter((r) => !r.error).map((r) => r.symbol)))
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Could not take the snapshot.')
    } finally {
      setBusy(false)
    }
  }

  const save = async () => {
    if (!preview) return
    const legs = preview.rows.filter((r) => !r.error && chosen.has(r.symbol)).map(legOf)
    if (!legs.length) { setError('Keep at least one comparable.'); return }
    setBusy(true)
    setError(null)
    try {
      await api('POST', '/api/snapshots', { ...body(), legs, linked })
      setSaved(`Saved. ${legs.length + 1} contracts, counts frozen at ${new Date().toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}.`)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Could not save the snapshot.')
    } finally {
      setBusy(false)
    }
  }

  const toggle = (s: string) => setChosen((cur) => { const n = new Set(cur); if (n.has(s)) n.delete(s); else n.add(s); return n })

  return (
    <div className="panel snapshot-panel">
      <div className="page-head">
        <div>
          <h2>Add snapshot</h2>
          <p className="muted small">Pick your home contract and how many you hold. Every stock on your watchlist gets its comparable contract
            (same type, closest expiration, same % out of the money) and how many of it the same money buys right now. That becomes the
            reference for switching: going back home always gets your home contracts back.</p>
        </div>
        <div className="actions"><button className="btn btn-small" onClick={onClose}>Close</button></div>
      </div>

      {saved ? (
        <div className="snap-saved">
          <p className="msg msg-ok">{saved}</p>
          <p>It's now a group in <Link to="/option-charts">Option Charts</Link>, where it's tracked for swaps, and the Decision tab gives it a verdict.</p>
          <button className="btn" onClick={() => { setSaved(null); setPreview(null) }}>Take another</button>
        </div>
      ) : (
        <>
          {options.length > 0 && (
            <div className="snap-quick">
              <span className="muted small">From My Position:</span>
              {options.map((h) => (
                <button key={h.id} className="btn btn-small" onClick={() => fromPosition(h)}>{h.quantity} × {h.label}</button>
              ))}
            </div>
          )}
          <div className="snap-home">
            <div className="snap-picker">
              <span className="field-label">Home contract</span>
              {pick && !choosing ? (
                <div className="snap-chosen">
                  <strong>{pick.underlying} {pick.strike}{pick.option_type === 'call' ? 'C' : 'P'} {new Date(`${pick.expiration}T12:00:00Z`).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })}</strong>
                  <button className="btn btn-small" onClick={() => setChoosing(true)}>Change</button>
                </div>
              ) : (
                <ChainPicker defaultSymbol={pick?.underlying ?? defaultSymbol} value={pick}
                  onPick={(p) => { setPick(p); setPreview(null); setChoosing(false) }} />
              )}
            </div>
            <div className="snap-fields">
              <label className="field"><span className="field-label">Contracts you hold</span>
                <input className="input num" inputMode="numeric" value={qty} onChange={(e) => { setQty(e.target.value.replace(/[^0-9]/g, '')); setPreview(null) }} placeholder="107" />
              </label>
              <label className="field"><span className="field-label">Price per contract <span className="muted">(blank: the bid now)</span></span>
                <input className="input num" inputMode="decimal" value={cost} onChange={(e) => { setCost(e.target.value.replace(/[^0-9.]/g, '')); setPreview(null) }} placeholder="e.g. 41.20" />
              </label>
              <button className="btn btn-primary" disabled={busy || !pick || !qty} onClick={() => void take()}>{busy && !preview ? 'Taking snapshot…' : 'Take snapshot'}</button>
            </div>
          </div>
          {error && <p className="msg msg-error">{error}</p>}
          {preview && (
            <>
              <p className="snap-summary">
                <strong>{preview.home.qty} × {preview.home.label}</strong> at {formatMoney(preview.home.price)} = <strong>{formatMoney(preview.home.value)}</strong>
                <span className="muted"> · {preview.home.underlying} at {formatMoney(preview.home.spot)}, {preview.home.otm_pct}% out of the money</span>
              </p>
              {preview.note && <p className="msg msg-warn">{preview.note}</p>}
              <div className="table-wrap">
                <table className="table snap-table">
                  <thead>
                    <tr><th /><th>Stock</th><th>Comparable</th><th className="num">% OTM</th><th className="num">Days</th><th className="num">Ask</th>
                      <th className="num">You'd have</th><th className="num">IV</th><th className="num">OI</th><th className="num">Spread</th></tr>
                  </thead>
                  <tbody>
                    {preview.rows.map((r) => r.error ? (
                      <tr key={r.symbol} className="muted"><td /><td>{r.symbol}</td><td colSpan={8}>{r.error}</td></tr>
                    ) : (
                      <tr key={r.symbol} className={chosen.has(r.symbol) ? '' : 'snap-off'}>
                        <td><input type="checkbox" aria-label={`Include ${r.symbol}`} checked={chosen.has(r.symbol)} onChange={() => toggle(r.symbol)} /></td>
                        <td><strong>{r.symbol}</strong> <span className="muted small">{formatMoney(r.spot)}</span></td>
                        <td>{r.label}{r.flags?.map((f) => <div key={f} className="snap-flag">{f}</div>)}</td>
                        <td className="num">{r.otm_pct}%</td>
                        <td className="num">{r.dte}</td>
                        <td className="num">{r.ask != null ? formatMoney(r.ask) : '—'}</td>
                        <td className="num"><strong>{r.qty?.toLocaleString()}</strong></td>
                        <td className="num">{r.iv != null ? `${(r.iv * 100).toFixed(0)}%` : '—'}</td>
                        <td className="num">{r.open_interest?.toLocaleString() ?? '—'}</td>
                        <td className="num">{r.spread_pct != null ? `${r.spread_pct}%` : '—'}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <label className="check snap-linked">
                <input type="checkbox" checked={linked} onChange={(e) => setLinked(e.target.checked)} />
                <span>Keep My Position in step: swaps recorded on this snapshot update My Position, with leftover cash in its own “Swap cash” line.</span>
              </label>
              <div className="actions">
                <button className="btn btn-primary" disabled={busy || chosen.size === 0} onClick={() => void save()}>{busy ? 'Saving…' : `Save snapshot (${chosen.size + 1} contracts)`}</button>
                <span className="muted small">Counts are frozen at the prices when you save.</span>
              </div>
            </>
          )}
        </>
      )}
    </div>
  )
}
