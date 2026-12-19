import { useState, type KeyboardEvent } from 'react'
import { api, ApiError } from '../api'
import { SYMBOL_RE } from '../forms'
import { changeClass, formatPct, formatPrice } from '../market/bars'
import { formatDay } from '../money'
import ChainPicker from './ChainPicker'
import { formatCount, formatIv, formatPctPlain, formatPts, legLabel } from './logic'
import type { Candidate, Candidates, OptionType } from './types'

export type PickedLeg = { underlying: string; option_type: OptionType; strike: number; expiration: string; ask: number | null; bid: number | null }

type SortKey = 'strike' | 'iv_vs_exp' | 'spread_pct' | 'open_interest' | 'theta_pct' | 'leverage'
const SORTS: { key: SortKey; label: string }[] = [
  { key: 'strike', label: 'Expiration & strike' },
  { key: 'iv_vs_exp', label: 'Cheapest volatility' },
  { key: 'theta_pct', label: 'Slowest decay' },
  { key: 'leverage', label: 'Most leverage' },
  { key: 'spread_pct', label: 'Tightest spread' },
  { key: 'open_interest', label: 'Most open interest' },
]

/** Picks the contract for one leg: type a ticker and choose from its option chain (default), or search
 * out-of-the-money contracts of a ticker across a days-to-expiration window. */
export default function LegPicker({ title, hint, value, onPick, defaultSymbol }: {
  title: string
  hint: string
  value: PickedLeg | null
  onPick: (l: PickedLeg) => void
  defaultSymbol: string
}) {
  const [symbol, setSymbol] = useState(defaultSymbol)
  const [type, setType] = useState<OptionType>('call')
  const [minDte, setMinDte] = useState('90')
  const [maxDte, setMaxDte] = useState('800')
  const [minOtm, setMinOtm] = useState('0')
  const [maxOtm, setMaxOtm] = useState('60')
  const [minOi, setMinOi] = useState('0')
  const [data, setData] = useState<Candidates | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [sort, setSort] = useState<SortKey>('strike')
  const [open, setOpen] = useState(value == null)
  const [mode, setMode] = useState<'chain' | 'find'>('chain')

  async function search() {
    const s = symbol.trim().toUpperCase()
    if (!SYMBOL_RE.test(s)) { setError('Type a valid symbol.'); return }
    setBusy(true)
    setError(null)
    try {
      const q = new URLSearchParams({ symbol: s, option_type: type, min_dte: minDte || '0', max_dte: maxDte || '1500', min_otm: minOtm || '0', max_otm: maxOtm || '300', min_oi: minOi || '0' })
      const r = await api<Candidates>('GET', `/api/swaps/candidates?${q}`)
      setData(r)
      if (!r.rows.length) setError('No contracts match. Widen the days or the out-of-the-money range.')
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not load contracts.')
    } finally {
      setBusy(false)
    }
  }

  const rows = data ? sorted(data.rows, sort) : []

  function pick(c: Candidate) {
    onPick({ underlying: c.underlying, option_type: c.option_type, strike: c.strike, expiration: c.expiration, ask: c.ask, bid: c.bid })
    setOpen(false)
  }

  return (
    <div className="leg-picker">
      <div className="leg-picker-head">
        <div>
          <h3>{title}</h3>
          <p className="muted small">{hint}</p>
        </div>
        {value && (
          <div className="picked">
            <span className="sym">{legLabel(value)}</span>
            <span className="muted num">bid {formatPrice(value.bid)} · ask {formatPrice(value.ask)}</span>
            <button type="button" className="btn btn-small" onClick={() => setOpen((o) => !o)}>{open ? 'Hide list' : 'Change'}</button>
          </div>
        )}
      </div>
      {open && (
        <div className="segmented segmented-small picker-mode" role="group" aria-label="How to pick">
          <button type="button" aria-pressed={mode === 'chain'} onClick={() => setMode('chain')}>Option chain</button>
          <button type="button" aria-pressed={mode === 'find'} onClick={() => setMode('find')}>Search across expirations</button>
        </div>
      )}
      {open && mode === 'chain' && (
        <ChainPicker defaultSymbol={value?.underlying ?? defaultSymbol} value={value}
          onPick={(p) => { onPick(p); setOpen(false) }} />
      )}
      {open && mode === 'find' && (
        <>
          {/* Inside the New pair form, so no <form> of its own: Enter in a box or the button searches. */}
          <div className="picker-filters" onKeyDown={(e: KeyboardEvent) => { if (e.key === 'Enter') { e.preventDefault(); void search() } }}>
            <label className="field"><span>Symbol</span>
              <input className="input symbol-input" value={symbol} onChange={(e) => setSymbol(e.target.value.toUpperCase())} spellCheck={false} />
            </label>
            <label className="field"><span>Type</span>
              <select className="select" value={type} onChange={(e) => setType(e.target.value as OptionType)}>
                <option value="call">Call</option><option value="put">Put</option>
              </select>
            </label>
            <label className="field"><span>Days to exp. from</span><input className="input num" inputMode="numeric" value={minDte} onChange={(e) => setMinDte(e.target.value)} /></label>
            <label className="field"><span>to</span><input className="input num" inputMode="numeric" value={maxDte} onChange={(e) => setMaxDte(e.target.value)} /></label>
            <label className="field"><span>% out of the money from</span><input className="input num" inputMode="decimal" value={minOtm} onChange={(e) => setMinOtm(e.target.value)} /></label>
            <label className="field"><span>to</span><input className="input num" inputMode="decimal" value={maxOtm} onChange={(e) => setMaxOtm(e.target.value)} /></label>
            <label className="field"><span>Min. open interest</span><input className="input num" inputMode="numeric" value={minOi} onChange={(e) => setMinOi(e.target.value)} /></label>
            <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void search()}>{busy ? 'Loading…' : 'Find contracts'}</button>
          </div>
          {error && <p className="msg msg-warn">{error}</p>}
          {data && rows.length > 0 && (
            <>
              <div className="actions picker-sort">
                <span className="muted small">
                  <span className="sym">{data.symbol}</span> <span className="num">{formatPrice(data.underlying.last)}</span>{' '}
                  <span className={`num ${changeClass(data.underlying.change_pct)}`}>{formatPct(data.underlying.change_pct)}</span>
                  {' · '}{rows.length} contracts in {data.expirations.length} expirations
                </span>
                <label className="sort-by"><span className="muted small">Sort</span>
                  <select className="select select-small" value={sort} onChange={(e) => setSort(e.target.value as SortKey)}>
                    {SORTS.map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}
                  </select>
                </label>
              </div>
              <div className="table-wrap picker-table">
                <table className="table compact">
                  <thead>
                    <tr>
                      <th>Expiration</th><th className="right">Days</th><th className="right">Strike</th><th className="right">OTM</th>
                      <th className="right">Bid</th><th className="right">Ask</th><th className="right">Spread</th><th className="right">Open int.</th>
                      <th className="right">IV</th><th className="right" title="Volatility against the middle of the same expiration's strikes">IV vs exp.</th>
                      <th className="right">Delta</th><th className="right">Decay/day</th><th className="right" title="% the option moves per 1% of the stock">Leverage</th><th />
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((c) => {
                      const chosen = value && value.strike === c.strike && value.expiration === c.expiration && value.underlying === c.underlying && value.option_type === c.option_type
                      return (
                        <tr key={c.contract} className={chosen ? 'row-picked' : ''}>
                          <td>{formatDay(c.expiration)}</td>
                          <td className="num right">{c.dte}</td>
                          <td className="num right">{formatPrice(c.strike)}</td>
                          <td className="num right">{formatPctPlain(c.otm_pct)}</td>
                          <td className="num right">{formatPrice(c.bid)}</td>
                          <td className="num right">{formatPrice(c.ask)}</td>
                          <td className={`num right ${c.spread_pct != null && c.spread_pct >= 8 ? 'loss' : ''}`}>{formatPctPlain(c.spread_pct)}</td>
                          <td className={`num right ${c.open_interest != null && c.open_interest < 100 ? 'loss' : ''}`}>{formatCount(c.open_interest)}</td>
                          <td className="num right">{formatIv(c.iv ?? c.iv_provider)}</td>
                          <td className={`num right ${c.iv_vs_exp == null ? '' : c.iv_vs_exp < -0.5 ? 'gain' : c.iv_vs_exp > 0.5 ? 'loss' : ''}`}>{formatPts(c.iv_vs_exp)}</td>
                          <td className="num right">{c.delta == null ? '—' : c.delta.toFixed(2)}</td>
                          <td className="num right">{c.theta_pct == null ? '—' : `${Math.abs(c.theta_pct).toFixed(2)}%`}</td>
                          <td className="num right">{c.leverage == null ? '—' : `${c.leverage.toFixed(1)}×`}</td>
                          <td className="right"><button type="button" className={`btn btn-small ${chosen ? 'btn-primary' : ''}`} onClick={() => pick(c)}>{chosen ? 'Picked' : 'Pick'}</button></td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
              <p className="muted small">
                Red: spread 8% or more of the price, or fewer than 100 open contracts. Green IV: cheaper than the middle of its expiration.
                Decay/day: share of the price lost in a day with nothing else moving.{!data.realtime && ' Prices delayed 15 minutes (sandbox key).'}
              </p>
            </>
          )}
        </>
      )}
    </div>
  )
}

function sorted(rows: Candidate[], key: SortKey): Candidate[] {
  const out = [...rows]
  const val = (c: Candidate): number | null => {
    if (key === 'theta_pct') return c.theta_pct == null ? null : Math.abs(c.theta_pct)
    return c[key] as number | null
  }
  if (key === 'strike') return out
  const desc = key === 'open_interest' || key === 'leverage'
  out.sort((x, y) => {
    const a = val(x)
    const b = val(y)
    if (a == null) return 1
    if (b == null) return -1
    return desc ? b - a : a - b
  })
  return out
}
