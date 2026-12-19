import { useState, type FormEvent, type ReactNode } from 'react'
import { api } from '../api'
import { StatusLine } from '../config/common'
import { useAction } from '../config/hooks'
import { changeClass, formatPct, formatPrice } from '../market/bars'
import { formatMoney } from '../money'
import HistoryCharts from './HistoryCharts'
import { formatCount, formatIv, formatPctPlain, formatPts, ivWord, legLabel, maxBuy, ordinal, rangePos, swapCash } from './logic'
import type { LegView, Listing, Pair } from './types'

const VERDICT_CLASS = { swap: 'verdict-swap', close: 'verdict-close', hold: 'verdict-hold', no_data: 'verdict-hold' } as const

function Stat({ label, value, cls = '', note }: { label: string; value: ReactNode; cls?: string; note?: ReactNode }) {
  return (
    <div className="stat">
      <span className="stat-label">{label}</span>
      <span className={`stat-value num ${cls}`}>{value}</span>
      {note && <span className="muted stat-note">{note}</span>}
    </div>
  )
}

/** Low — average — high of a leg's volatility over the past year, with today marked. */
function IvRange({ leg }: { leg: LegView }) {
  const s = leg.iv_stats
  const pos = s ? rangePos(s.current, s.low, s.high) : null
  const avg = s ? rangePos(s.average, s.low, s.high) : null
  const word = ivWord(s)
  return (
    <div className="iv-range">
      <div className="iv-range-head">
        <span className="leg-tag">{leg.leg.toUpperCase()}</span>
        <span className="num iv-now">{formatIv(s?.current ?? null)}</span>
        <span className={`iv-word iv-${word.tone}`}>{word.text}</span>
        {s?.percentile != null && s.days >= 10 && <span className="muted small">{ordinal(s.percentile)} percentile · rank {Math.round(s.rank ?? 0)}</span>}
      </div>
      <div className="iv-bar" aria-hidden="true">
        {avg != null && <span className="iv-avg" style={{ left: `${avg}%` }} />}
        {pos != null && <span className={`iv-dot iv-${word.tone}`} style={{ left: `${pos}%` }} />}
      </div>
      <div className="iv-range-foot num small muted">
        <span>low {formatIv(s?.low ?? null)}</span>
        <span>avg {formatIv(s?.average ?? null)}</span>
        <span>high {formatIv(s?.high ?? null)}</span>
      </div>
      <p className="muted small">
        {s && s.days > 0 ? `${s.days} market days since ${s.first_day}` : 'No history yet'} · today {formatPts(s?.change_1d ?? null)} · 5 days {formatPts(s?.change_5d ?? null)}
      </p>
    </div>
  )
}

type Row = { label: string; hint?: string; a: ReactNode; b: ReactNode }

function legRows(a: LegView, b: LegView): Row[] {
  const both = (f: (l: LegView) => ReactNode) => ({ a: f(a), b: f(b) })
  const under = (l: LegView) => (
    <>{formatPrice(l.under_price)} <span className={changeClass(l.under_change_pct)}>{formatPct(l.under_change_pct)}</span></>
  )
  return [
    { label: 'Stock', ...both(under) },
    { label: 'Bid / ask', ...both((l) => `${formatPrice(l.bid)} / ${formatPrice(l.ask)}`) },
    { label: 'Middle price', ...both((l) => formatPrice(l.mid)) },
    { label: 'Spread', hint: 'share of the middle price', ...both((l) => <span className={l.spread_pct != null && l.spread_pct >= 8 ? 'loss' : ''}>{formatPctPlain(l.spread_pct)}</span>) },
    { label: 'Open interest', hint: 'change since the previous day', ...both((l) => (
      <><span className={l.open_interest != null && l.open_interest < 100 ? 'loss' : ''}>{formatCount(l.open_interest)}</span>
        {l.oi_change != null && <span className={`small ${changeClass(l.oi_change)}`}> {l.oi_change > 0 ? '+' : ''}{formatCount(l.oi_change)}</span>}</>
    )) },
    { label: 'Volume today', ...both((l) => formatCount(l.volume)) },
    { label: 'Days to expiration', ...both((l) => <span className={l.dte != null && l.dte < 60 ? 'loss' : ''}>{l.dte ?? '—'}</span>) },
    { label: 'Out of the money', ...both((l) => formatPctPlain(l.otm_pct)) },
    { label: 'Extrinsic value', hint: 'share of the price that is time and volatility', ...both((l) => (
      <>{l.extrinsic == null ? '—' : formatMoney(l.extrinsic * 100)} <span className="muted small">{formatPctPlain(l.extrinsic_pct, 0)}</span></>
    )) },
    { label: 'Implied volatility', hint: 'ours, from the middle price · Tradier in grey', ...both((l) => (
      <>{formatIv(l.iv)} <span className="muted small">{formatIv(l.iv_provider)}</span></>
    )) },
    { label: 'IV average / high / low', hint: 'past year', ...both((l) => `${formatIv(l.iv_stats?.average)} / ${formatIv(l.iv_stats?.high)} / ${formatIv(l.iv_stats?.low)}`) },
    { label: 'IV percentile', hint: 'share of past days with lower volatility', ...both((l) => l.iv_stats?.percentile == null ? '—' : ordinal(l.iv_stats.percentile)) },
    { label: 'Delta', ...both((l) => l.delta == null ? '—' : l.delta.toFixed(3)) },
    { label: 'Decay per day', hint: 'theta, per contract and share of the price', ...both((l) => (
      <>{l.theta == null ? '—' : formatMoney(l.theta * 100)} <span className="muted small">{l.theta_pct == null ? '' : `${Math.abs(l.theta_pct).toFixed(2)}%`}</span></>
    )) },
    { label: 'Leverage', hint: '% the option moves per 1% of the stock', ...both((l) => l.leverage == null ? '—' : `${l.leverage.toFixed(1)}×`) },
  ]
}

/** Record a swap: prices default to the live bid (sold) and ask (bought). */
function SwapTicket({ pair, onSaved }: { pair: Pair; onSaved: (l: Listing) => void }) {
  const t = pair.view!.ticket
  const legs = pair.view!.legs
  const [sell, setSell] = useState(t.sell_price?.toString() ?? '')
  const [buy, setBuy] = useState(t.buy_price?.toString() ?? '')
  const [qty, setQty] = useState(t.suggested_qty?.toString() ?? '')
  const [note, setNote] = useState('')
  const action = useAction()
  const sp = Number(sell) || 0
  const bp = Number(buy) || 0
  const q = Number(qty) || 0
  const cash = sp && bp && q ? swapCash(pair.held_qty, sp, q, bp, pair.fee_per_contract) : null
  const most = sp && bp ? maxBuy(pair.held_qty, sp, bp, pair.fee_per_contract) : null

  async function submit(e: FormEvent) {
    e.preventDefault()
    const what = `Sell ${pair.held_qty} × ${legs[t.sell_leg].label} at ${formatPrice(sp)} and buy ${q} × ${legs[t.buy_leg].label} at ${formatPrice(bp)}?`
    if (!window.confirm(`${what}\n\nThis records the swap you made at your broker. It does not send an order.`)) return
    await action.run(async () => onSaved(await api<Listing>('POST', `/api/swaps/${pair.id}/swap`, { sell_price: sp, buy_price: bp, buy_qty: q, note })))
  }

  return (
    <form className="swap-ticket" onSubmit={submit}>
      <h3>{t.direction === 'home' ? 'Return home' : 'Swap away'}: record it</h3>
      <div className="ticket-grid">
        <label className="field"><span>Sold {pair.held_qty} × {legs[t.sell_leg].underlying} {t.sell_leg.toUpperCase()} at</span>
          <input className="input num" inputMode="decimal" value={sell} onChange={(e) => setSell(e.target.value)} />
        </label>
        <label className="field"><span>Bought {legs[t.buy_leg].underlying} {t.buy_leg.toUpperCase()} at</span>
          <input className="input num" inputMode="decimal" value={buy} onChange={(e) => setBuy(e.target.value)} />
        </label>
        <label className="field"><span>Contracts bought</span>
          <input className="input num" inputMode="numeric" value={qty} onChange={(e) => setQty(e.target.value)} />
          <span className="hint">
            {t.direction === 'home' ? `Home count is ${pair.home_qty}.` : 'As many as the sale buys.'}
            {most != null && <> Most it buys: <button type="button" className="link-btn" onClick={() => setQty(String(most))}>{most}</button></>}
          </span>
        </label>
        <label className="field"><span>Note</span><input className="input" maxLength={200} value={note} onChange={(e) => setNote(e.target.value)} /></label>
      </div>
      <div className="actions">
        <span className="muted">Cash from this swap: <b className={`num ${changeClass(cash)}`}>{formatMoney(cash, true)}</b></span>
        <button className="btn btn-primary" disabled={!sp || !bp || !q || action.busy}>Record swap</button>
      </div>
      <StatusLine status={action.status} />
    </form>
  )
}

function Settings({ pair, onSaved, onClose }: { pair: Pair; onSaved: (l: Listing) => void; onClose: () => void }) {
  const [f, setF] = useState({
    name: pair.name, alert_usd: String(pair.alert_usd), fee_per_contract: String(pair.fee_per_contract), home_qty: String(pair.home_qty),
    held: pair.held, held_qty: String(pair.held_qty), ref_qty: String(pair.ref_qty), cash: String(pair.cash), a_cost: pair.a_cost == null ? '' : String(pair.a_cost), note: pair.note,
  })
  const action = useAction()
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value })
  async function save(e: FormEvent) {
    e.preventDefault()
    await action.run(async () => {
      onSaved(await api<Listing>('PATCH', `/api/swaps/${pair.id}`, {
        name: f.name, alert_usd: Number(f.alert_usd), fee_per_contract: Number(f.fee_per_contract), home_qty: Number(f.home_qty),
        held: f.held, held_qty: Number(f.held_qty), ref_qty: Number(f.ref_qty), cash: Number(f.cash), a_cost: f.a_cost === '' ? null : Number(f.a_cost), note: f.note,
      }))
      onClose()
    })
  }
  async function archive() {
    await action.run(async () => onSaved(await api<Listing>('PATCH', `/api/swaps/${pair.id}`, { status: pair.status === 'active' ? 'archived' : 'active' })))
  }
  async function remove() {
    if (!window.confirm(`Delete "${pair.name}" with its ${pair.swaps} recorded swap(s) and its edge history? This cannot be undone.`)) return
    await action.run(async () => onSaved(await api<Listing>('DELETE', `/api/swaps/${pair.id}`)))
  }
  return (
    <form className="pair-settings" onSubmit={save}>
      <div className="form-grid">
        <label className="field"><span>Name</span><input className="input" value={f.name} maxLength={80} onChange={set('name')} /></label>
        <label className="field"><span>Alert at edge ($)</span><input className="input num" value={f.alert_usd} onChange={set('alert_usd')} /></label>
        <label className="field"><span>Fee per contract ($)</span><input className="input num" value={f.fee_per_contract} onChange={set('fee_per_contract')} /></label>
        <label className="field"><span>Home count of A</span><input className="input num" value={f.home_qty} onChange={set('home_qty')} /></label>
        <label className="field"><span>Holding</span>
          <select className="select" value={f.held} onChange={set('held')}><option value="a">A (home)</option><option value="b">B (away)</option></select>
        </label>
        <label className="field"><span>Contracts held</span><input className="input num" value={f.held_qty} onChange={set('held_qty')} /></label>
        <label className="field"><span>Reference count of the other leg</span><input className="input num" value={f.ref_qty} onChange={set('ref_qty')} />
          <span className="hint">The swap is measured against buying this many.</span></label>
        <label className="field"><span>Cash kept ($)</span><input className="input num" value={f.cash} onChange={set('cash')} /></label>
        <label className="field"><span>A cost per share</span><input className="input num" value={f.a_cost} onChange={set('a_cost')} /></label>
        <label className="field"><span>Note</span><input className="input" value={f.note} maxLength={300} onChange={set('note')} /></label>
      </div>
      <StatusLine status={action.status} />
      <div className="actions">
        <button className="btn btn-primary" disabled={action.busy}>Save</button>
        <button type="button" className="btn" onClick={onClose}>Cancel</button>
        <button type="button" className="btn" onClick={() => void archive()}>{pair.status === 'active' ? 'Archive' : 'Make active'}</button>
        <button type="button" className="btn btn-danger" onClick={() => void remove()}>Delete pair</button>
      </div>
    </form>
  )
}

export default function PairCard({ pair, onSaved }: { pair: Pair; onSaved: (l: Listing) => void }) {
  const [panel, setPanel] = useState<'none' | 'ticket' | 'charts' | 'history' | 'settings'>('charts')
  const action = useAction()
  const v = pair.view
  const toggle = (p: typeof panel) => setPanel((cur) => (cur === p ? 'none' : p))

  async function undo() {
    if (!window.confirm('Undo the last recorded swap? The pair goes back to what it held before it.')) return
    await action.run(async () => onSaved(await api<Listing>('POST', `/api/swaps/${pair.id}/undo`)))
  }

  if (!v) {
    return (
      <div className="panel pair-card archived">
        <div className="pair-head">
          <div><h2>{pair.name}</h2><p className="muted small">{legLabel(pair.a)} ⇄ {legLabel(pair.b)} · archived · {pair.swaps} swaps · cash {formatMoney(pair.cash)}</p></div>
          <button className="btn btn-small" onClick={() => toggle('settings')}>Settings</button>
        </div>
        {panel === 'settings' && <Settings pair={pair} onSaved={onSaved} onClose={() => setPanel('none')} />}
      </div>
    )
  }

  const t = v.ticket
  const s = v.suggestion
  const held = v.legs[pair.held]
  const other = v.legs[pair.held === 'a' ? 'b' : 'a']
  const rows = legRows(v.legs.a, v.legs.b)
  const edgeShare = t.edge != null ? Math.max(-100, Math.min(100, (t.edge / pair.alert_usd) * 100)) : 0

  return (
    <div className={`panel pair-card ${VERDICT_CLASS[s.verdict]}`}>
      <div className="pair-head">
        <div>
          <h2>{pair.name}</h2>
          <p className="muted small">
            Holding <b>{pair.held_qty} × {held.label}</b>{pair.held === 'a' ? ' (home)' : ` · home is ${pair.home_qty} × ${v.legs.a.label}`}
          </p>
        </div>
        <div className={`verdict ${VERDICT_CLASS[s.verdict]}`}>
          <span className="verdict-title">{s.title}</span>
          <span className="verdict-score num" title="How strongly the numbers favour swapping now (0-100)">{s.score}</span>
        </div>
      </div>

      <div className="edge-row">
        <div className="edge-main">
          <span className="stat-label">Swap edge {t.direction === 'home' ? '(cash left after buying back A)' : '(vs. the reference B count)'}</span>
          <span className={`edge-value num ${changeClass(t.edge)}`}>{formatMoney(t.edge, true)}</span>
          <span className="muted small num">{t.edge_pct == null ? '' : `${t.edge_pct > 0 ? '+' : ''}${t.edge_pct.toFixed(1)}% of the held value`} · alert {formatMoney(pair.alert_usd)}</span>
          <div className="edge-meter" aria-hidden="true">
            <span className="edge-zero" />
            <span className={`edge-fill ${t.edge != null && t.edge >= 0 ? 'pos' : 'neg'}`} style={edgeShare >= 0 ? { left: '50%', width: `${edgeShare / 2}%` } : { right: '50%', width: `${-edgeShare / 2}%` }} />
            <span className="edge-alert" />
          </div>
        </div>
        <div className="totals edge-stats">
          <Stat label={`Sell ${t.sell_qty} ${t.sell_leg.toUpperCase()} at the bid`} value={formatMoney(t.proceeds)} note={`${formatPrice(t.sell_price)} each, after fees`} />
          {t.direction === 'away'
            ? <Stat label={`Buys of B at ${formatPrice(t.buy_price)}`} value={t.max_qty ?? '—'} note={t.extra_qty == null ? undefined : `${t.extra_qty >= 0 ? '+' : ''}${t.extra_qty} vs. reference ${t.ref_qty}`} cls={changeClass(t.extra_qty)} />
            : <Stat label={`Buy back ${pair.home_qty} A at ${formatPrice(t.buy_price)}`} value={formatMoney(t.ref_cost)} note="with fees" />}
          <Stat label="Cash kept so far" value={formatMoney(pair.cash)} cls={changeClass(pair.cash)} note={`${pair.swaps} swap${pair.swaps === 1 ? '' : 's'}`} />
          <Stat label="Position + cash" value={formatMoney(v.position.total_bid)} note={v.position.result != null ? <span className={changeClass(v.position.result)}>{formatMoney(v.position.result, true)} vs. A's cost</span> : 'held leg at the bid'} />
        </div>
      </div>

      <div className="pair-body">
        <div className="table-wrap">
          <table className="table compact legs-table">
            <thead>
              <tr>
                <th />
                {(['a', 'b'] as const).map((k) => (
                  <th key={k} className={`right ${pair.held === k ? 'held-col' : ''}`}>
                    <span className="leg-tag">{k.toUpperCase()}</span> {v.legs[k].label}
                    {pair.held === k && <span className="badge badge-accent">held</span>}
                    {!v.legs[k].found && <span className="badge badge-off">no quote</span>}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.label}>
                  <td>{r.label}{r.hint && <span className="muted small row-hint"> · {r.hint}</span>}</td>
                  <td className={`num right ${pair.held === 'a' ? 'held-col' : ''}`}>{r.a}</td>
                  <td className={`num right ${pair.held === 'b' ? 'held-col' : ''}`}>{r.b}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="pair-side">
          <IvRange leg={held} />
          <IvRange leg={other} />
          <ul className="reasons">
            {s.reasons.map((r, i) => <li key={i} className={`reason reason-${r.tone}`}>{r.text}</li>)}
          </ul>
          {t.ratio_now != null && t.breakeven_ratio != null && (
            <p className="muted small">
              Price ratio held bid ÷ other ask: <b className="num">{t.ratio_now.toFixed(3)}</b> now; the edge turns positive above{' '}
              <b className="num">{t.breakeven_ratio.toFixed(3)}</b>.
            </p>
          )}
        </div>
      </div>

      <div className="actions pair-actions">
        <button className={`btn btn-small ${panel === 'ticket' ? 'btn-primary' : ''}`} onClick={() => toggle('ticket')}>Record a swap</button>
        <button className={`btn btn-small ${panel === 'charts' ? 'btn-primary' : ''}`} onClick={() => toggle('charts')}>Charts</button>
        <button className={`btn btn-small ${panel === 'history' ? 'btn-primary' : ''}`} onClick={() => toggle('history')}>Swaps ({pair.swaps})</button>
        <button className={`btn btn-small ${panel === 'settings' ? 'btn-primary' : ''}`} onClick={() => toggle('settings')}>Settings</button>
      </div>
      <StatusLine status={action.status} />
      {panel === 'ticket' && <SwapTicket key={`${pair.held}-${pair.swaps}`} pair={pair} onSaved={(l) => { setPanel('none'); onSaved(l) }} />}
      {panel === 'charts' && <HistoryCharts pair={pair} />}
      {panel === 'settings' && <Settings pair={pair} onSaved={onSaved} onClose={() => setPanel('none')} />}
      {panel === 'history' && (
        <div className="swap-history">
          {pair.events.length === 0 ? <p className="muted">No swaps recorded yet.</p> : (
            <div className="table-wrap">
              <table className="table compact">
                <thead><tr><th>When</th><th>Sold</th><th className="right">Price</th><th>Bought</th><th className="right">Price</th><th className="right">Fees</th><th className="right">Cash</th><th>Note</th></tr></thead>
                <tbody>
                  {[...pair.events].reverse().map((e) => (
                    <tr key={e.id}>
                      <td>{new Date(e.at).toLocaleString('en-US', { dateStyle: 'medium', timeStyle: 'short' })}</td>
                      <td>{e.sold_qty} × {e.from_leg.toUpperCase()}</td>
                      <td className="num right">{formatPrice(e.sold_price)}</td>
                      <td>{e.bought_qty} × {e.from_leg === 'a' ? 'B' : 'A'}</td>
                      <td className="num right">{formatPrice(e.bought_price)}</td>
                      <td className="num right">{formatMoney(e.fees)}</td>
                      <td className={`num right ${changeClass(e.cash_change)}`}>{formatMoney(e.cash_change, true)}</td>
                      <td className="muted">{e.note}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {pair.events.length > 0 && <button className="btn btn-small btn-danger" onClick={() => void undo()}>Undo last swap</button>}
        </div>
      )}
    </div>
  )
}
