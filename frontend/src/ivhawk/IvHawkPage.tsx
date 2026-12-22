import { Fragment, useCallback, useState } from 'react'
import { Link } from 'react-router'
import { api, errorText } from '../api'
import { useMe } from '../auth'
import { changeClass, formatPct, formatPrice } from '../market/bars'
import { occSymbol } from '../market/occ'
import { formatDay } from '../money'
import ChainPicker, { type ChainPick } from '../swaps/ChainPicker'
import { formatIv, formatPts, ordinal } from '../swaps/logic'
import { usePolling } from '../usePolling'
import { counts, linePath, place, STATUS_WORD } from './logic'
import type { HawkData, HawkRow } from './types'
import '../swaps/swaps.css'
import './ivhawk.css'

const REFRESH_MS = 30_000

/** IV Hawk: every contract the user follows, whether its IV is cheap or expensive against its own past, and
 * the two alerts (buy signal, IV went high). It never trades. */
export default function IvHawkPage() {
  const me = useMe()
  const [data, setData] = useState<HawkData | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [adding, setAdding] = useState(false)
  const [busy, setBusy] = useState(false)

  const load = useCallback((live: () => boolean) => {
    return api<HawkData>('GET', '/api/iv-hawk')
      .then((d) => { if (live()) { setData(d); setError(null) } })
      .catch((e) => live() && setError(errorText(e, 'Could not load IV Hawk.')))
  }, [])
  usePolling(load, REFRESH_MS)

  const change = async (run: () => Promise<HawkData>, fallback: string) => {
    setBusy(true)
    try {
      setData(await run())
      setError(null)
      setAdding(false)
    } catch (e) {
      setError(errorText(e, fallback))
    } finally {
      setBusy(false)
    }
  }
  const add = (p: ChainPick) => change(() => api<HawkData>('POST', '/api/iv-hawk/contracts',
    { contract: occSymbol(p.underlying, p.expiration, p.option_type, p.strike) }), 'Could not add the contract.')
  const remove = (contract: string) => change(() => api<HawkData>('DELETE', `/api/iv-hawk/contracts/${contract}`), 'Could not remove the contract.')

  const n = data ? counts(data.rows) : null
  return (
    <div className="page page-wide hawk-page">
      <div className="page-head">
        <h1 className="page-title">IV Hawk</h1>
        <button type="button" className={`btn ${adding ? '' : 'btn-primary'}`} disabled={busy} onClick={() => setAdding((a) => !a)}>
          {adding ? 'Close the chain' : 'Add a contract'}
        </button>
      </div>
      <p className="muted hawk-intro">
        Watches the contracts on your Dashboard, in your Option Charts groups, and any you add here. It alerts you when a contract gives a
        buy signal or its IV goes high. It never trades.
      </p>
      {error && <p className="msg msg-error" role="alert">{error}</p>}
      {data && !data.has_key && <p className="msg msg-warn">Add your Tradier key in <Link to="/config/keys">Config → Keys</Link>.</p>}
      {data?.has_key && data.detail && <p className="msg msg-warn">{data.detail}</p>}
      {adding && <div className="panel hawk-add"><ChainPicker defaultSymbol={me.settings.watchlist.default_ticker} value={null} onPick={(p) => void add(p)} /></div>}
      {!data && !error && <p className="muted">Loading…</p>}
      {data && n && data.rows.length === 0 && (
        <div className="panel empty"><p>No contracts yet. Add one here, on the Dashboard, or in Option Charts.</p></div>
      )}
      {data && n && data.rows.length > 0 && (
        <>
          <p className="hawk-counts">
            <span className="hawk-tag hawk-buy">{n.buy} buy signal{n.buy === 1 ? '' : 's'}</span>
            <span className="hawk-tag hawk-high">{n.high} high IV</span>
            <span className="hawk-tag hawk-low">{n.low} below median</span>
            <span className="muted small">{data.in_session ? 'Live prices' : 'Market closed: judged on the last close'}</span>
          </p>
          <div className="table-wrap">
            <table className="table hawk-table">
              <thead>
                <tr>
                  <th>Contract</th><th>Status</th><th className="right">IV now</th><th>Its last 6 months</th>
                  <th className="right">Rank, 3 months</th><th className="right">IV, 5 days</th><th className="right">From 5-day best</th><th className="right">Price</th>
                </tr>
              </thead>
              <tbody>{data.rows.map((r) => <Row key={r.contract} r={r} busy={busy} onRemove={() => void remove(r.contract)} />)}</tbody>
            </table>
          </div>
          <section className="panel hawk-rules">
            <h2>How it decides</h2>
            <ul>
              <li><b>High IV:</b> in the top {data.rules.high_top_pct}% of the contract's own last 3 months. Never buy. This beats a buy signal.</li>
              <li><b>Buy signal:</b> a call that fell {data.rules.drop_pct}% or more from its best close of the last {data.rules.drop_days} market days, while its IV is under its 6-month median.</li>
            </ul>
            <p className="muted small">
              In our study (7 big stocks, 2018 to 2026, calls about 18 months out and 20% out of the money) the buy signal did only slightly better
              than buying on any day. Treat it as a reason to look, not a reason to buy.
            </p>
          </section>
        </>
      )}
    </div>
  )
}

function Row({ r, busy, onRemove }: { r: HawkRow; busy: boolean; onRemove: () => void }) {
  const [open, setOpen] = useState(r.status === 'buy')
  const pctile = r.three_months?.pctile
  return (
    <Fragment>
      <tr className="hawk-row" onClick={() => setOpen((o) => !o)}>
        <td>
          <button type="button" className="hawk-open" aria-expanded={open} aria-label={`${open ? 'Hide' : 'Show'} details for ${r.label}`}>{open ? '▾' : '▸'}</button>
          <span className="sym">{r.label}</span>
          <div className="muted small hawk-from">{[...r.sources, ...(r.added ? ['Added here'] : [])].join(' · ')}</div>
        </td>
        <td><span className={`hawk-tag hawk-${r.status}`}>{STATUS_WORD[r.status]}</span></td>
        <td className="num right">{formatIv(r.iv)}</td>
        <td><RangeBar r={r} /></td>
        <td className="num right">{pctile != null ? ordinal(pctile) : '—'}</td>
        <td className="num right">{formatPts(r.change5)}{r.trend && r.trend !== 'flat' && <span className="muted small"> {r.trend}</span>}</td>
        <td className={`num right ${changeClass(r.drop_pct)}`}>{formatPct(r.drop_pct)}</td>
        <td className="num right">{formatPrice(r.price)}</td>
      </tr>
      {open && (
        <tr className="hawk-detail">
          <td colSpan={8}>
            <p>{r.reason}</p>
            {r.status === 'buy' && !r.tested && <p className="msg msg-warn">This contract is outside what we tested: calls about 18 months out, 20% out of the money.</p>}
            {r.history.length > 1 && <IvChart r={r} />}
            <p className="muted small">
              {r.days_left} days left{r.otm_pct != null && ` · ${Math.abs(r.otm_pct).toFixed(1)}% ${r.otm_pct >= 0 ? 'out of' : 'in'} the money`}
              {r.underlying_price != null && ` · ${r.underlying} ${formatPrice(r.underlying_price)}`}
              {r.as_of && (r.live ? ' · live price' : ` · as of the ${formatDay(r.as_of)} close`)}
            </p>
            <p className="small hawk-phone">
              {pctile != null && <>Rank over 3 months: {ordinal(pctile)}. </>}IV over 5 days: {formatPts(r.change5)}. From its 5-day best: {formatPct(r.drop_pct)}. Price: {formatPrice(r.price)}.
            </p>
            {r.added && <button type="button" className="btn btn-small" disabled={busy} onClick={onRemove}>Remove from IV Hawk</button>}
          </td>
        </tr>
      )}
    </Fragment>
  )
}

/** Low to high of 6 months, with the median as a tick and today as a dot. */
function RangeBar({ r }: { r: HawkRow }) {
  const s = r.six_months
  if (!s || s.low == null || s.high == null || s.median == null || r.iv == null) return <span className="muted">—</span>
  const low = Math.min(s.low, r.iv)
  const high = Math.max(s.high, r.iv)
  return (
    <div className="hawk-range" title={`Low ${formatIv(s.low)}, median ${formatIv(s.median)}, high ${formatIv(s.high)}, over ${s.days} market days`}>
      <span className="num small muted">{formatIv(low)}</span>
      <span className="hawk-bar">
        <i className="hawk-median" style={{ left: `${place(s.median, low, high)}%` }} />
        <i className={`hawk-dot hawk-dot-${r.status}`} style={{ left: `${place(r.iv, low, high)}%` }} />
      </span>
      <span className="num small muted">{formatIv(high)}</span>
    </div>
  )
}

const W = 900
const H = 120

function IvChart({ r }: { r: HawkRow }) {
  const p = linePath(r.history.map((h) => h[1]), W, H)
  const median = r.six_months?.median
  const first = r.history[0][0]
  const last = r.history[r.history.length - 1][0]
  return (
    <figure className="hawk-chart">
      <figcaption className="muted small">IV by day, {formatDay(first)} to {formatDay(last)}. Low {formatIv(p.low)}, high {formatIv(p.high)}{median != null && `, dashed line: median ${formatIv(median)}`}.</figcaption>
      <svg viewBox={`0 -4 ${W} ${H + 8}`} preserveAspectRatio="none" role="img" aria-label={`IV history of ${r.label}`}>
        {median != null && <line x1="0" x2={W} y1={p.y(median)} y2={p.y(median)} className="hawk-chart-median" />}
        <path d={p.d} className="hawk-chart-line" />
      </svg>
    </figure>
  )
}
