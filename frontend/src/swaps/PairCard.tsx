import type { GroupRow } from '../decision/types'
import { CheckDots, CheckList } from './SwitchChecks'
import { useState, type FormEvent, type ReactNode } from 'react'
import { api } from '../api'
import { StatusLine } from '../config/common'
import { useAction } from '../config/hooks'
import { changeClass, formatPct, formatPrice } from '../market/bars'
import { formatMoney } from '../money'
import { AutomationBar, CandidatesPanel, RollBanner } from './AutomationPanel'
import HistoryCharts from './HistoryCharts'
import LegPicker, { type PickedLeg } from './LegPicker'
import { DIRECTION_WORD, LEG_COLORS, formatCount, formatIv, formatPctPlain, formatPts, ivWord, maxBuy, ordinal, rangePos, swapCash } from './logic'
import type { LegInfo, LegKey, LegView, Listing, Pair, Target } from './types'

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

function LegTag({ k }: { k: LegKey }) {
  return <span className="leg-tag" style={{ borderColor: LEG_COLORS[k], color: LEG_COLORS[k] }}>{k.toUpperCase()}</span>
}

function edgeFill(edge: number | null, alert: number) {
  const sh = edge != null ? Math.max(-100, Math.min(100, (edge / alert) * 100)) : 0
  return sh >= 0 ? { left: '50%', width: `${sh / 2}%` } : { right: '50%', width: `${-sh / 2}%` }
}

/** Low — average — high of a contract's volatility over the past year, with today marked. */
function IvRange({ leg, role }: { leg: LegView; role: string }) {
  const s = leg.iv_stats
  const pos = s ? rangePos(s.current, s.low, s.high) : null
  const avg = s ? rangePos(s.average, s.low, s.high) : null
  const word = ivWord(s)
  return (
    <div className="iv-range" style={{ borderLeft: `3px solid ${LEG_COLORS[leg.leg]}` }}>
      <div className="iv-range-head">
        <LegTag k={leg.leg} />
        <span className="muted small">{role}</span>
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

type Row = { label: string; hint?: string; cell: (l: LegView) => ReactNode }

const ROWS: Row[] = [
  { label: 'Stock', cell: (l) => <>{formatPrice(l.under_price)} <span className={changeClass(l.under_change_pct)}>{formatPct(l.under_change_pct)}</span></> },
  { label: 'Bid / ask', cell: (l) => `${formatPrice(l.bid)} / ${formatPrice(l.ask)}` },
  { label: 'Middle price', cell: (l) => formatPrice(l.mid) },
  { label: 'Spread', hint: 'share of the middle price', cell: (l) => <span className={l.spread_pct != null && l.spread_pct >= 8 ? 'loss' : ''}>{formatPctPlain(l.spread_pct)}</span> },
  { label: 'Open interest', hint: 'change since the previous day', cell: (l) => (
    <><span className={l.open_interest != null && l.open_interest < 100 ? 'loss' : ''}>{formatCount(l.open_interest)}</span>
      {l.oi_change != null && <span className={`small ${changeClass(l.oi_change)}`}> {l.oi_change > 0 ? '+' : ''}{formatCount(l.oi_change)}</span>}</>
  ) },
  { label: 'Volume today', cell: (l) => formatCount(l.volume) },
  { label: 'Days to expiration', cell: (l) => <span className={l.dte != null && l.dte < 60 ? 'loss' : ''}>{l.dte ?? '—'}</span> },
  { label: 'Out of the money', cell: (l) => formatPctPlain(l.otm_pct) },
  { label: 'Extrinsic value', hint: 'per contract · share of the price', cell: (l) => (
    <>{l.extrinsic == null ? '—' : formatMoney(l.extrinsic * 100)} <span className="muted small">{formatPctPlain(l.extrinsic_pct, 0)}</span></>
  ) },
  { label: 'Implied volatility', hint: 'ours · Tradier in grey', cell: (l) => <>{formatIv(l.iv)} <span className="muted small">{formatIv(l.iv_provider)}</span></> },
  { label: 'IV avg / high / low', hint: 'past year', cell: (l) => `${formatIv(l.iv_stats?.average)} / ${formatIv(l.iv_stats?.high)} / ${formatIv(l.iv_stats?.low)}` },
  { label: 'IV percentile', cell: (l) => (l.iv_stats?.percentile == null ? '—' : ordinal(l.iv_stats.percentile)) },
  { label: 'Delta', cell: (l) => (l.delta == null ? '—' : l.delta.toFixed(3)) },
  { label: 'Decay per day', hint: 'per contract · share of the price', cell: (l) => (
    <>{l.theta == null ? '—' : formatMoney(l.theta * 100)} <span className="muted small">{l.theta_pct == null ? '' : `${Math.abs(l.theta_pct).toFixed(2)}%`}</span></>
  ) },
  { label: 'Leverage', hint: '% move per 1% of the stock', cell: (l) => (l.leverage == null ? '—' : `${l.leverage.toFixed(1)}×`) },
]

/** Record a swap from the real position into one contract: prices default to the live bid and ask. */
function SwapTicket({ pair, target, onSaved }: { pair: Pair; target: Target; onSaved: (l: Listing) => void }) {
  const t = target.ticket
  const legs = pair.view!.legs
  const sellLeg = legs[t.sell_leg]!
  const buyLeg = legs[t.buy_leg]!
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
    const what = `Sell ${pair.held_qty} × ${sellLeg.label} at ${formatPrice(sp)} and buy ${q} × ${buyLeg.label} at ${formatPrice(bp)}?`
    if (!window.confirm(`${what}\n\n${buyLeg.label} becomes your Real Position. This records the swap you made at your broker; it does not send an order.`)) return
    await action.run(async () => onSaved(await api<Listing>('POST', `/api/swaps/${pair.id}/swap`, { to_leg: t.buy_leg, sell_price: sp, buy_price: bp, buy_qty: q, note })))
  }

  return (
    <form className="swap-ticket" onSubmit={submit}>
      <h3>{DIRECTION_WORD[t.direction]}: <LegTag k={t.sell_leg} /> → <LegTag k={t.buy_leg} />, record it</h3>
      <div className="ticket-grid">
        <label className="field"><span>Sold {pair.held_qty} × {sellLeg.label} at</span>
          <input className="input num" inputMode="decimal" value={sell} onChange={(e) => setSell(e.target.value)} />
        </label>
        <label className="field"><span>Bought {buyLeg.label} at</span>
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

/** Mark which contract is the Real Position (held now) and how many, without recording a swap. */
function RealPositionForm({ pair, onSaved, onClose }: { pair: Pair; onSaved: (l: Listing) => void; onClose: () => void }) {
  const [held, setHeld] = useState<LegKey>(pair.held)
  const [qty, setQty] = useState(String(pair.held_qty))
  const action = useAction()
  async function save(e: FormEvent) {
    e.preventDefault()
    await action.run(async () => {
      onSaved(await api<Listing>('PATCH', `/api/swaps/${pair.id}`, { held, held_qty: Number(qty) || 0 }))
      onClose()
    })
  }
  return (
    <form className="pair-settings" onSubmit={save}>
      <h3>Real Position: the contract you hold now</h3>
      <div className="real-choices">
        {pair.legs.map((l) => (
          <label key={l.key} className={`real-choice ${held === l.key ? 'on' : ''}`} style={{ borderColor: held === l.key ? LEG_COLORS[l.key] : undefined }}>
            <input type="radio" name={`real-${pair.id}`} checked={held === l.key} onChange={() => setHeld(l.key)} />
            <LegTag k={l.key} /> <span>{l.label}</span>{l.key === pair.home && <span className="badge">home</span>}
          </label>
        ))}
      </div>
      <label className="field narrow"><span>Contracts held</span>
        <input className="input num" inputMode="numeric" value={qty} onChange={(e) => setQty(e.target.value)} />
      </label>
      <p className="muted small">Use this to set or correct what you hold. A swap you made is better recorded with "Record a swap", which also keeps the cash and the history.</p>
      <StatusLine status={action.status} />
      <div className="actions">
        <button className="btn btn-primary" disabled={action.busy}>Save</button>
        <button type="button" className="btn" onClick={onClose}>Cancel</button>
      </div>
    </form>
  )
}

function Settings({ pair, onSaved, onClose, maxLegs }: { pair: Pair; onSaved: (l: Listing) => void; onClose: () => void; maxLegs: number }) {
  const [f, setF] = useState({
    name: pair.name, alert_usd: String(pair.alert_usd), fee_per_contract: String(pair.fee_per_contract), home: pair.home, home_qty: String(pair.home_qty),
    cash: String(pair.cash), home_cost: pair.home_cost == null ? '' : String(pair.home_cost), note: pair.note,
  })
  const [linked, setLinked] = useState(pair.linked)
  const [refs, setRefs] = useState<Record<string, string>>(Object.fromEntries(pair.legs.map((l) => [l.key, String(l.ref_qty)])))
  const [adding, setAdding] = useState<PickedLeg | null>(null)
  const [showAdd, setShowAdd] = useState(false)
  const action = useAction()
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value })

  async function save(e: FormEvent) {
    e.preventDefault()
    await action.run(async () => {
      let l = await api<Listing>('PATCH', `/api/swaps/${pair.id}`, {
        name: f.name, alert_usd: Number(f.alert_usd), fee_per_contract: Number(f.fee_per_contract), home: f.home, home_qty: Number(f.home_qty),
        cash: Number(f.cash), home_cost: f.home_cost === '' ? null : Number(f.home_cost), note: f.note, linked,
      })
      for (const leg of pair.legs) {
        if (leg.key !== f.home && refs[leg.key] !== String(leg.ref_qty)) {
          l = await api<Listing>('PATCH', `/api/swaps/${pair.id}/legs/${leg.key}`, { ref_qty: Number(refs[leg.key]) || 0 })
        }
      }
      onSaved(l)
      onClose()
    })
  }
  async function addLeg() {
    if (!adding) return
    await action.run(async () => {
      onSaved(await api<Listing>('POST', `/api/swaps/${pair.id}/legs`, { underlying: adding.underlying, option_type: adding.option_type, strike: adding.strike, expiration: adding.expiration }))
      setAdding(null)
      setShowAdd(false)
    })
  }
  async function removeLeg(l: LegInfo) {
    if (!window.confirm(`Remove ${l.label} from this group?`)) return
    await action.run(async () => onSaved(await api<Listing>('DELETE', `/api/swaps/${pair.id}/legs/${l.key}`)))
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
      <h3>Contracts</h3>
      <div className="table-wrap">
        <table className="table compact">
          <thead><tr><th>Contract</th><th>Role</th><th className="right">Reference count</th><th /></tr></thead>
          <tbody>
            {pair.legs.map((l) => (
              <tr key={l.key}>
                <td><LegTag k={l.key} /> {l.label}</td>
                <td>{[l.key === pair.held && 'Real Position', l.key === pair.home && 'Home'].filter(Boolean).join(' · ') || '—'}</td>
                <td className="right">
                  {l.key === f.home ? <span className="muted small">home count</span> : (
                    <input className="input num input-small" value={refs[l.key]} onChange={(e) => setRefs({ ...refs, [l.key]: e.target.value })} aria-label={`Reference count for ${l.label}`} />
                  )}
                </td>
                <td className="right">
                  {l.key !== pair.held && l.key !== pair.home && pair.legs.length > 2 && (
                    <button type="button" className="btn btn-small btn-danger" onClick={() => void removeLeg(l)}>Remove</button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted small">Reference count: how many of that contract a swap into it is measured against. It updates by itself when you swap.</p>
      {pair.legs.length < maxLegs && (showAdd ? (
        <div className="add-leg-box">
          <LegPicker title="Add a contract" hint="Type a ticker, pick an expiration, click a strike." value={adding} onPick={setAdding} defaultSymbol={pair.legs[0].underlying} />
          <div className="actions">
            <button type="button" className="btn btn-primary" disabled={!adding || action.busy} onClick={() => void addLeg()}>Add to group</button>
            <button type="button" className="btn" onClick={() => { setShowAdd(false); setAdding(null) }}>Cancel</button>
          </div>
        </div>
      ) : <button type="button" className="btn btn-small" onClick={() => setShowAdd(true)}>+ Add contract ({pair.legs.length} of {maxLegs})</button>)}

      <h3>Group</h3>
      <div className="form-grid">
        <label className="field"><span>Name</span><input className="input" value={f.name} maxLength={80} onChange={set('name')} /></label>
        <label className="field"><span>Alert at edge ($)</span><input className="input num" value={f.alert_usd} onChange={set('alert_usd')} /></label>
        <label className="field"><span>Fee per contract ($)</span><input className="input num" value={f.fee_per_contract} onChange={set('fee_per_contract')} /></label>
        <label className="check sync-check">
          <input type="checkbox" checked={linked} onChange={(e) => setLinked(e.target.checked)} />
          <span>Keep My Position in step: each swap recorded here takes the sold contracts off My Position, adds the bought ones,
            and puts the cash left over in its own line, “Swap cash · {pair.name}”, apart from your other cash.</span>
        </label>
        <label className="field"><span>Home contract</span>
          <select className="select" value={f.home} onChange={set('home')}>
            {pair.legs.map((l) => <option key={l.key} value={l.key}>{l.key.toUpperCase()} · {l.label}</option>)}
          </select>
        </label>
        <label className="field"><span>Home count</span><input className="input num" value={f.home_qty} onChange={set('home_qty')} /></label>
        <label className="field"><span>Cash kept ($)</span><input className="input num" value={f.cash} onChange={set('cash')} /></label>
        <label className="field"><span>Home cost per share</span><input className="input num" value={f.home_cost} onChange={set('home_cost')} /></label>
        <label className="field"><span>Note</span><input className="input" value={f.note} maxLength={300} onChange={set('note')} /></label>
      </div>
      <StatusLine status={action.status} />
      <div className="actions">
        <button className="btn btn-primary" disabled={action.busy}>Save</button>
        <button type="button" className="btn" onClick={onClose}>Cancel</button>
        <button type="button" className="btn" onClick={() => void archive()}>{pair.status === 'active' ? 'Archive' : 'Make active'}</button>
        <button type="button" className="btn btn-danger" onClick={() => void remove()}>Delete group</button>
      </div>
    </form>
  )
}

type Panel = 'none' | 'ticket' | 'real' | 'charts' | 'history' | 'settings' | 'candidates'

export default function PairCard({ pair, onSaved, maxLegs, decision }: { pair: Pair; onSaved: (l: Listing) => void; maxLegs: number; decision?: GroupRow }) {
  const [panel, setPanel] = useState<Panel>('charts')
  const [picked, setPicked] = useState<LegKey | null>(null)
  const action = useAction()
  const v = pair.view
  const toggle = (p: Panel) => setPanel((cur) => (cur === p ? 'none' : p))

  async function undo() {
    if (!window.confirm('Undo the last recorded swap or roll? The group goes back to what it had before it.')) return
    await action.run(async () => onSaved(await api<Listing>('POST', `/api/swaps/${pair.id}/undo`)))
  }

  if (!v) {
    return (
      <div className="panel pair-card archived">
        <div className="pair-head">
          <div><h2>{pair.name}</h2><p className="muted small">{pair.legs.map((l) => l.label).join(' · ')} · archived · {pair.swaps} swaps · cash {formatMoney(pair.cash)}</p></div>
          <button className="btn btn-small" onClick={() => toggle('settings')}>Settings</button>
        </div>
        {panel === 'settings' && <Settings pair={pair} onSaved={onSaved} onClose={() => setPanel('none')} maxLegs={maxLegs} />}
      </div>
    )
  }

  const held = v.legs[pair.held]
  const targets = v.targets
  const sel = targets.find((t) => t.leg === (picked ?? v.best)) ?? targets[0]
  const best = targets.find((t) => t.leg === v.best) ?? sel
  const selLeg = sel ? v.legs[sel.leg] : undefined
  const homeInfo = pair.legs.find((l) => l.key === pair.home)
  const legsInOrder = pair.legs.map((l) => v.legs[l.key]).filter((l): l is LegView => l != null)
  const edgeVerdict = best?.suggestion ?? { verdict: 'no_data' as const, title: 'No price', score: 0, reasons: [] }
  const checklist = (leg?: LegKey) => decision?.checklists.find((c) => c.leg === leg)
  // The money edge alone never calls a swap: a "Swap now" whose checks fail shows as blocked.
  const bestChecks = checklist(best?.leg)
  const ready = decision?.checklists.find((c) => c.all_pass)
  const verdict = ready
    ? { ...edgeVerdict, verdict: 'swap' as const, title: ready.direction === 'home' ? 'Return home' : 'Swap now' }
    : edgeVerdict.verdict === 'swap' && bestChecks && !bestChecks.all_pass
      ? { ...edgeVerdict, verdict: 'close' as const, title: `Blocked: ${bestChecks.blocked_by.join(', ')}` }
      : edgeVerdict
  const verdictLeg = ready ? (ready.leg as LegKey) : best?.leg

  return (
    <div className={`panel pair-card ${VERDICT_CLASS[verdict.verdict]}`}>
      <div className="pair-head">
        <div>
          <h2>{pair.name}{pair.book === 'paper' && <span className="book-badge small-badge">Paper</span>}</h2>
          <p className="real-line">
            <span className="real-badge">{pair.book === 'paper' ? 'Paper Position' : 'Real Position'}</span>
            <LegTag k={pair.held} /> <b>{pair.held_qty} × {held?.label}</b>
            {pair.held === pair.home ? <span className="muted small"> (home)</span> : <span className="muted small"> · home is {pair.home_qty} × {homeInfo?.label}</span>}
            <button className="link-btn small" onClick={() => toggle('real')}>change</button>
            {pair.linked && <span className="badge sync-badge" title="Swaps here update My Position">In step with My Position</span>}
          </p>
        </div>
        <div className={`verdict ${VERDICT_CLASS[verdict.verdict]}`} title="The best swap from your Real Position">
          <span className="verdict-title">{verdict.title}{verdictLeg && (verdict.verdict === 'swap' || edgeVerdict.verdict === 'close') ? ` → ${verdictLeg.toUpperCase()}` : ''}</span>
          <span className="verdict-score num" title="How strongly the numbers favour swapping now (0-100)">{verdict.score}</span>
        </div>
      </div>
      {panel === 'real' && <RealPositionForm pair={pair} onSaved={onSaved} onClose={() => setPanel('none')} />}
      <AutomationBar pair={pair} onSaved={onSaved} />
      {v.roll_due.map((k) => <RollBanner key={`${k}-${pair.legs.find((l) => l.key === k)?.contract}`} pair={pair} legKey={k} onSaved={onSaved} />)}

      {targets.length > 0 && (
        <div className="table-wrap">
          <table className="table compact targets-table">
            <thead>
              <tr><th>Swap your Real Position into</th><th>Move</th><th className="right">Edge</th><th className="right">Buys</th><th className="right">vs. reference</th><th>Money edge</th><th>Checks</th><th /></tr>
            </thead>
            <tbody>
              {targets.map((t) => {
                const l = v.legs[t.leg]
                const on = sel?.leg === t.leg
                return (
                  <tr key={t.leg} className={`target-row ${on ? 'row-picked' : ''}`} onClick={() => setPicked(t.leg)}>
                    <td><LegTag k={t.leg} /> {l?.label}{t.leg === pair.home && <span className="badge">home</span>}</td>
                    <td className="muted">{DIRECTION_WORD[t.ticket.direction]}</td>
                    <td className={`num right ${changeClass(t.ticket.edge)}`}><b>{formatMoney(t.ticket.edge, true)}</b>
                      <span className="muted small"> {t.ticket.edge_pct == null ? '' : `${t.ticket.edge_pct > 0 ? '+' : ''}${t.ticket.edge_pct.toFixed(1)}%`}</span></td>
                    <td className="num right">{t.ticket.direction === 'home' ? `${pair.home_qty} + ${formatMoney(t.ticket.suggested_cash)}` : t.ticket.max_qty ?? '—'}</td>
                    <td className={`num right ${changeClass(t.ticket.extra_qty)}`}>{t.ticket.extra_qty == null || t.ticket.direction === 'home' ? '—' : `${t.ticket.extra_qty >= 0 ? '+' : ''}${t.ticket.extra_qty} (ref ${t.ticket.ref_qty})`}</td>
                    <td><span className={`chip ${VERDICT_CLASS[t.suggestion.verdict]}`}>{t.suggestion.title}</span> <span className="muted small num">{t.suggestion.score}</span></td>
                    <td><CheckDots c={checklist(t.leg)} /></td>
                    <td className="right"><button type="button" className={`btn btn-small ${on ? 'btn-primary' : ''}`} onClick={(e) => { e.stopPropagation(); setPicked(t.leg) }}>{on ? 'Shown' : 'Details'}</button></td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      {sel && (
        <div className="edge-row">
          <div className="edge-main">
            <span className="stat-label">Edge into <LegTag k={sel.leg} /> {sel.ticket.direction === 'home' ? '(cash left after buying back home)' : '(vs. its reference count)'}</span>
            <span className={`edge-value num ${changeClass(sel.ticket.edge)}`}>{formatMoney(sel.ticket.edge, true)}</span>
            <span className="muted small num">alert {formatMoney(pair.alert_usd)}</span>
            <div className="edge-meter" aria-hidden="true">
              <span className="edge-zero" />
              <span className={`edge-fill ${sel.ticket.edge != null && sel.ticket.edge >= 0 ? 'pos' : 'neg'}`} style={edgeFill(sel.ticket.edge, pair.alert_usd)} />
              <span className="edge-alert" />
            </div>
          </div>
          <div className="totals edge-stats">
            <Stat label={`Sell ${sel.ticket.sell_qty} ${sel.ticket.sell_leg.toUpperCase()} at the bid`} value={formatMoney(sel.ticket.proceeds)} note={`${formatPrice(sel.ticket.sell_price)} each, after fees`} />
            {sel.ticket.direction === 'home'
              ? <Stat label={`Buy back ${pair.home_qty} at ${formatPrice(sel.ticket.buy_price)}`} value={formatMoney(sel.ticket.ref_cost)} note="with fees" />
              : <Stat label={`Buys of ${sel.leg.toUpperCase()} at ${formatPrice(sel.ticket.buy_price)}`} value={sel.ticket.max_qty ?? '—'} cls={changeClass(sel.ticket.extra_qty)} note={sel.ticket.extra_qty == null ? undefined : `${sel.ticket.extra_qty >= 0 ? '+' : ''}${sel.ticket.extra_qty} vs. reference ${sel.ticket.ref_qty}`} />}
            <Stat label="Cash kept so far" value={formatMoney(pair.cash)} cls={changeClass(pair.cash)} note={`${pair.swaps} swap${pair.swaps === 1 ? '' : 's'}`} />
            <Stat label="Real Position + cash" value={formatMoney(v.position.total_bid)} note={v.position.result != null ? <span className={changeClass(v.position.result)}>{formatMoney(v.position.result, true)} vs. home cost</span> : 'at the bid'} />
          </div>
        </div>
      )}

      <div className={`pair-body ${legsInOrder.length > 2 ? "many" : ""}`}>
        <div className="table-wrap">
          <table className="table compact legs-table">
            <thead>
              <tr>
                <th />
                {legsInOrder.map((l) => (
                  <th key={l.leg} className={`right ${l.leg === pair.held ? 'held-col' : ''}`} style={{ borderTop: `3px solid ${LEG_COLORS[l.leg]}` }}>
                    <div className="leg-head"><LegTag k={l.leg} /> <span>{l.label}</span></div>
                    <div className="leg-badges">
                      {l.leg === pair.held && <span className="badge badge-accent">Real</span>}
                      {l.leg === pair.home && <span className="badge">home</span>}
                      {!l.found && <span className="badge badge-off">no quote</span>}
                    </div>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {ROWS.map((r) => (
                <tr key={r.label}>
                  <td>{r.label}{r.hint && <span className="muted small row-hint"> · {r.hint}</span>}</td>
                  {legsInOrder.map((l) => <td key={l.leg} className={`num right ${l.leg === pair.held ? 'held-col' : ''}`}>{r.cell(l)}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="pair-side">
          {held && <IvRange leg={held} role="Real Position" />}
          {selLeg && <IvRange leg={selLeg} role="swap into" />}
          {sel && (
            <ul className="reasons">
              {sel.suggestion.reasons.map((r, i) => <li key={i} className={`reason reason-${r.tone}`}>{r.text}</li>)}
            </ul>
          )}
          {sel && checklist(sel.leg) && (
            <div>
              <span className="stat-label">Switch checks into <LegTag k={sel.leg} /></span>
              <CheckList c={checklist(sel.leg)} />
            </div>
          )}
          {decision?.home_ok === false && <p className="msg msg-warn small">Home contract {decision.home_label} doesn't qualify right now. See the Decision tab.</p>}
          {sel && sel.ticket.ratio_now != null && sel.ticket.breakeven_ratio != null && (
            <p className="muted small">
              Price ratio real bid ÷ {sel.leg.toUpperCase()} ask: <b className="num">{sel.ticket.ratio_now.toFixed(3)}</b> now; the edge turns positive above{' '}
              <b className="num">{sel.ticket.breakeven_ratio.toFixed(3)}</b>.
            </p>
          )}
        </div>
      </div>

      <div className="actions pair-actions">
        <button className={`btn btn-small ${panel === 'ticket' ? 'btn-primary' : ''}`} onClick={() => toggle('ticket')} disabled={!sel}>Record a swap{sel ? ` → ${sel.leg.toUpperCase()}` : ''}</button>
        <button className={`btn btn-small ${panel === 'real' ? 'btn-primary' : ''}`} onClick={() => toggle('real')}>Real Position</button>
        <button className={`btn btn-small ${panel === 'charts' ? 'btn-primary' : ''}`} onClick={() => toggle('charts')}>Charts</button>
        <button className={`btn btn-small ${panel === 'candidates' ? 'btn-primary' : ''}`} onClick={() => toggle('candidates')}>Suggested contracts{pair.candidates.length ? ` (${pair.candidates.length})` : ''}</button>
        <button className={`btn btn-small ${panel === 'history' ? 'btn-primary' : ''}`} onClick={() => toggle('history')}>Swaps & rolls ({pair.swaps})</button>
        <button className={`btn btn-small ${panel === 'settings' ? 'btn-primary' : ''}`} onClick={() => toggle('settings')}>Contracts & settings</button>
      </div>
      <StatusLine status={action.status} />
      {panel === 'ticket' && sel && <SwapTicket key={`${pair.held}-${pair.swaps}-${sel.leg}`} pair={pair} target={sel} onSaved={(l) => { setPanel('none'); setPicked(null); onSaved(l) }} />}
      {panel === 'charts' && <HistoryCharts pair={pair} />}
      {panel === 'candidates' && <CandidatesPanel pair={pair} onSaved={onSaved} maxLegs={maxLegs} />}
      {panel === 'settings' && <Settings pair={pair} onSaved={onSaved} onClose={() => setPanel('none')} maxLegs={maxLegs} />}
      {panel === 'history' && (
        <div className="swap-history">
          {pair.events.length === 0 ? <p className="muted">No swaps recorded yet.</p> : (
            <div className="table-wrap">
              <table className="table compact">
                <thead><tr><th>When</th><th>What</th><th>Sold</th><th className="right">Price</th><th>Bought</th><th className="right">Price</th><th className="right">Fees</th><th className="right">Cash</th><th>Note</th></tr></thead>
                <tbody>
                  {[...pair.events].reverse().map((e) => (
                    <tr key={e.id}>
                      <td>{new Date(e.at).toLocaleString('en-US', { dateStyle: 'medium', timeStyle: 'short' })}</td>
                      <td>{e.kind === 'roll' ? 'Roll' : 'Swap'}{e.auto && <span className="badge">auto</span>}</td>
                      <td><LegTag k={e.from_leg} /> {e.sold_qty} × {e.from_label}</td>
                      <td className="num right">{formatPrice(e.sold_price)}</td>
                      <td><LegTag k={e.to_leg} /> {e.bought_qty} × {e.to_label}</td>
                      <td className="num right">{formatPrice(e.bought_price)}</td>
                      <td className="num right">{formatMoney(e.fees)}</td>
                      <td className={`num right ${changeClass(e.cash_change)}`}>{formatMoney(e.cash_change, true)}</td>
                      <td className="muted">{e.note}
                        {e.checks && e.checks.length > 0 && (
                          <details className="why"><summary>Why</summary>
                            <ul className="switch-checks">
                              {e.checks.map((k) => (
                                <li key={k.key} className={k.pass ? 'p' : k.unknown ? 'u' : 'f'}>
                                  <span className="mark">{k.pass ? '✓' : k.unknown ? '?' : '✗'}</span><b>{k.name}</b> <span className="muted">{k.text}</span>
                                </li>
                              ))}
                            </ul>
                          </details>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {pair.events.length > 0 && <button className="btn btn-small btn-danger" onClick={() => void undo()}>Undo the last one</button>}
        </div>
      )}
    </div>
  )
}
