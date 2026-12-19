import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react'
import { api, ApiError } from '../api'
import { SYMBOL_RE } from '../forms'
import { changeClass, formatPct, formatPrice } from '../market/bars'
import { formatDay, isoDay } from '../money'
import { formatCount, formatIv, formatPctPlain, nearPrice } from './logic'
import type { Candidate, Candidates, OptionType } from './types'

const AROUND = 12 // strikes shown on each side of the stock price until "All strikes"

export type ChainPick = { underlying: string; option_type: OptionType; strike: number; expiration: string; bid: number | null; ask: number | null }

function daysTo(exp: string, today: string): number {
  return Math.round((Date.parse(`${exp}T12:00:00Z`) - Date.parse(`${today}T12:00:00Z`)) / 86_400_000)
}

/** Type a ticker, pick an expiration, click a strike: the option chain for one leg. */
export default function ChainPicker({ defaultSymbol, value, onPick }: { defaultSymbol: string; value: ChainPick | null; onPick: (p: ChainPick) => void }) {
  const today = isoDay('America/New_York')
  const [text, setText] = useState(value?.underlying ?? defaultSymbol)
  const [symbol, setSymbol] = useState(value?.underlying ?? defaultSymbol)
  const [type, setType] = useState<OptionType>(value?.option_type ?? 'call')
  const [expirations, setExpirations] = useState<string[] | null>(null)
  const [expiration, setExpiration] = useState<string | null>(value?.expiration ?? null)
  const [chain, setChain] = useState<Candidates | null>(null)
  const [all, setAll] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    api<{ expirations: string[] }>('GET', `/api/market/expirations?symbol=${encodeURIComponent(symbol)}`)
      .then((r) => {
        if (cancelled) return
        setExpirations(r.expirations)
        setExpiration((cur) => (cur && r.expirations.includes(cur) ? cur : r.expirations[0] ?? null))
        if (!r.expirations.length) setError(`No listed options for ${symbol}.`)
      })
      .catch((e) => !cancelled && setError(e instanceof ApiError ? e.message : 'Could not load expirations.'))
    return () => { cancelled = true }
  }, [symbol])

  useEffect(() => {
    if (!expiration) return
    let cancelled = false
    const q = new URLSearchParams({ symbol, option_type: type, expiration, min_otm: '-50', max_otm: '300' })
    api<Candidates>('GET', `/api/swaps/candidates?${q}`)
      .then((c) => { if (!cancelled) { setChain(c); setError(c.rows.length ? null : 'No strikes listed for this expiration.') } })
      .catch((e) => !cancelled && setError(e instanceof ApiError ? e.message : 'Could not load the chain.'))
    return () => { cancelled = true }
  }, [symbol, type, expiration])

  // Inside the New pair form, so no <form> of its own: Enter and the button load the chain.
  function load() {
    const s = text.trim().toUpperCase()
    if (!SYMBOL_RE.test(s)) { setError('Type a valid ticker.'); return }
    if (s !== symbol) {
      setExpiration(null)
      setExpirations(null)
      setChain(null)
      setError(null)
      setSymbol(s)
    }
  }

  // Still showing the previous chain while the one picked loads.
  const loading = chain != null && (chain.expirations[0] !== expiration || chain.rows[0]?.option_type !== type)
  const last = chain?.underlying.last ?? null
  const rows = useMemo(() => (chain ? nearPrice(chain.rows, last, AROUND, all) : []), [chain, last, all])
  // Where the stock price falls between strikes, for the marker row.
  const splitAt = last == null ? -1 : rows.findIndex((r) => r.strike >= last)
  const wrap = useRef<HTMLDivElement>(null)
  const scrolledFor = useRef<string | null>(null)
  useEffect(() => {
    // Open each chain at the stock price rather than the deepest in-the-money strike.
    const key = chain ? `${chain.symbol}-${chain.expirations[0]}-${type}-${all}` : null
    if (!key || scrolledFor.current === key || !wrap.current) return
    const line = wrap.current.querySelector<HTMLElement>('.price-line-row')
    if (line) wrap.current.scrollTop = Math.max(0, line.offsetTop - wrap.current.clientHeight / 2)
    scrolledFor.current = key
  }, [chain, type, all, rows])

  return (
    <div className="chain-picker">
      <div className="chain-picker-head">
        <label className="field"><span>Ticker</span>
          <input className="input symbol-input" value={text} onChange={(e) => setText(e.target.value.toUpperCase())} spellCheck={false} autoComplete="off"
            onKeyDown={(e: KeyboardEvent) => { if (e.key === 'Enter') { e.preventDefault(); load() } }} />
        </label>
        <button type="button" className="btn" onClick={load}>Load chain</button>
        <div className="segmented" role="group" aria-label="Calls or puts">
          <button type="button" aria-pressed={type === 'call'} onClick={() => setType('call')}>Calls</button>
          <button type="button" aria-pressed={type === 'put'} onClick={() => setType('put')}>Puts</button>
        </div>
        {chain && (
          <span className="chain-under">
            <span className="sym">{chain.symbol}</span> <span className="num">{formatPrice(last)}</span>{' '}
            <span className={`num ${changeClass(chain.underlying.change_pct)}`}>{formatPct(chain.underlying.change_pct)}</span>
          </span>
        )}
      </div>

      {expirations && expirations.length > 0 && (
        <div className="exp-strip" role="group" aria-label="Expiration">
          {expirations.map((d) => (
            <button key={d} type="button" className={`exp-btn ${d === expiration ? 'on' : ''}`} aria-pressed={d === expiration} onClick={() => setExpiration(d)}>
              <span>{formatDay(d)}</span>
              <span className="muted">{daysTo(d, today)}d</span>
            </button>
          ))}
        </div>
      )}
      {error && <p className="msg msg-warn">{error}</p>}
      {!expirations && !error && <p className="muted">Loading expirations…</p>}

      {chain && rows.length > 0 && (
        <>
          <div ref={wrap} className={`table-wrap picker-table ${loading ? 'is-loading' : ''}`}>
            <table className="table compact chain-pick-table">
              <thead>
                <tr>
                  <th className="right">Strike</th><th className="right">OTM</th><th className="right">Bid</th><th className="right">Ask</th>
                  <th className="right">Mid</th><th className="right">Spread</th><th className="right">Open int.</th><th className="right">Volume</th>
                  <th className="right">IV</th><th className="right">Delta</th><th className="right">Decay/day</th><th />
                </tr>
              </thead>
              <tbody>
                {rows.map((c, i) => {
                  const itm = c.otm_pct < 0
                  const chosen = value && value.underlying === c.underlying && value.option_type === c.option_type && value.strike === c.strike && value.expiration === c.expiration
                  return (
                    <ChainRowView key={c.contract} c={c} itm={itm} chosen={!!chosen} priceLine={i === splitAt ? last : null}
                      onPick={() => onPick({ underlying: c.underlying, option_type: c.option_type, strike: c.strike, expiration: c.expiration, bid: c.bid, ask: c.ask })} />
                  )
                })}
              </tbody>
            </table>
          </div>
          <div className="actions">
            {chain.rows.length > AROUND * 2 + 1 && (
              <button type="button" className="btn btn-small" onClick={() => setAll((a) => !a)}>{all ? 'Strikes near the price' : `All ${chain.rows.length} strikes`}</button>
            )}
            <span className="muted small">
              Click a row to pick it. Shaded: in the money. Red: spread 8%+ of the price or under 100 open contracts.
              {!chain.realtime && ' Prices delayed 15 minutes (sandbox key).'}
            </span>
          </div>
        </>
      )}
    </div>
  )
}

function ChainRowView({ c, itm, chosen, priceLine, onPick }: { c: Candidate; itm: boolean; chosen: boolean; priceLine: number | null; onPick: () => void }) {
  return (
    <>
      {priceLine != null && (
        <tr className="price-line-row" aria-hidden="true"><td colSpan={12}><span>Stock {formatPrice(priceLine)}</span></td></tr>
      )}
      <tr className={`chain-pick-row ${itm ? 'itm' : ''} ${chosen ? 'row-picked' : ''}`} onClick={onPick}>
        <td className="num right strike">{formatPrice(c.strike)}</td>
        <td className="num right">{formatPctPlain(c.otm_pct)}</td>
        <td className="num right">{formatPrice(c.bid)}</td>
        <td className="num right">{formatPrice(c.ask)}</td>
        <td className="num right">{formatPrice(c.mid)}</td>
        <td className={`num right ${c.spread_pct != null && c.spread_pct >= 8 ? 'loss' : ''}`}>{formatPctPlain(c.spread_pct)}</td>
        <td className={`num right ${c.open_interest != null && c.open_interest < 100 ? 'loss' : ''}`}>{formatCount(c.open_interest)}</td>
        <td className="num right">{formatCount(c.volume)}</td>
        <td className="num right">{formatIv(c.iv ?? c.iv_provider)}</td>
        <td className="num right">{c.delta == null ? '—' : c.delta.toFixed(2)}</td>
        <td className="num right">{c.theta_pct == null ? '—' : `${Math.abs(c.theta_pct).toFixed(2)}%`}</td>
        <td className="right">
          <button type="button" className={`btn btn-small ${chosen ? 'btn-primary' : ''}`} onClick={(e) => { e.stopPropagation(); onPick() }}>
            {chosen ? 'Picked' : 'Pick'}
          </button>
        </td>
      </tr>
    </>
  )
}
