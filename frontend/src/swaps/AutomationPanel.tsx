import { useEffect, useState, type FormEvent } from 'react'
import { api, ApiError } from '../api'
import { StatusLine } from '../config/common'
import { useAction } from '../config/hooks'
import { changeClass, formatPrice } from '../market/bars'
import { formatMoney } from '../money'
import { LEG_COLORS, formatCount, formatIv, formatPctPlain, ordinal } from './logic'
import type { LegKey, Listing, Pair, RollPreview } from './types'

function LegTag({ k }: { k: LegKey }) {
  return <span className="leg-tag" style={{ borderColor: LEG_COLORS[k], color: LEG_COLORS[k] }}>{k.toUpperCase()}</span>
}

/** Paper or real, the automatic switch, and when contracts roll. */
export function AutomationBar({ pair, onSaved }: { pair: Pair; onSaved: (l: Listing) => void }) {
  const [rollAt, setRollAt] = useState(String(pair.roll_at_dte))
  const action = useAction()
  const paper = pair.book === 'paper'

  async function makePaper() {
    if (!window.confirm(`Make a paper copy of "${pair.name}" that the machine trades by itself?\n\nIt starts from the same contracts and counts. It swaps only when every switch check passes (money edge, IV, option chart, stock chart, news; going home needs only the edge), and rolls at ${pair.roll_at_dte} days left once the new contract's IV isn't high (at 60 days left at the latest), all at live bid/ask prices. Nothing is sent to a broker, and this group stays as it is.`)) return
    await action.run(async () => onSaved(await api<Listing>('POST', `/api/swaps/${pair.id}/paper`)))
  }
  async function setAuto(on: boolean) {
    await action.run(async () => onSaved(await api<Listing>('PATCH', `/api/swaps/${pair.id}`, { auto: on })))
  }
  async function saveRoll(e: FormEvent) {
    e.preventDefault()
    await action.run(async () => onSaved(await api<Listing>('PATCH', `/api/swaps/${pair.id}`, { roll_at_dte: Number(rollAt) || 90 })), 'Saved.')
  }

  return (
    <div className={`auto-bar ${paper ? 'is-paper' : ''}`}>
      {paper ? (
        <>
          <span className={`book-badge ${pair.auto ? 'on' : ''}`}>{pair.auto ? 'Paper · automatic' : 'Paper · paused'}</span>
          <span className="muted small">
            {pair.auto ? 'The machine swaps when every switch check passes and rolls due contracts once IV allows, at live bid/ask. Each trade lists why in Swaps.' : 'The machine is paused for this paper group.'}
            {pair.last_auto_at && ` Last automatic swap ${new Date(pair.last_auto_at).toLocaleString('en-US', { dateStyle: 'medium', timeStyle: 'short' })}.`}
          </span>
          <button type="button" className={`btn btn-small ${pair.auto ? '' : 'btn-primary'}`} disabled={action.busy} onClick={() => void setAuto(!pair.auto)}>
            {pair.auto ? 'Pause' : 'Resume'}
          </button>
        </>
      ) : (
        <>
          <span className="book-badge real">Real</span>
          <span className="muted small">Your own positions: you get push and email when a switch becomes Ready (every check passes), a roll is due, or the home contract stops qualifying, and you trade at your broker.</span>
          <button type="button" className="btn btn-small" disabled={action.busy} onClick={() => void makePaper()}>Run on paper</button>
        </>
      )}
      <form className="roll-at" onSubmit={saveRoll}>
        <label className="muted small" htmlFor={`roll-${pair.id}`}>Roll at</label>
        <input id={`roll-${pair.id}`} className="input num input-small" inputMode="numeric" value={rollAt} onChange={(e) => setRollAt(e.target.value)} />
        <span className="muted small">days left</span>
        {rollAt !== String(pair.roll_at_dte) && <button className="btn btn-small">Save</button>}
      </form>
      <StatusLine status={action.status} />
    </div>
  )
}

/** A due roll: the suggested contract, and (real groups) recording the roll you made. */
export function RollBanner({ pair, legKey, onSaved }: { pair: Pair; legKey: LegKey; onSaved: (l: Listing) => void }) {
  const leg = pair.legs.find((l) => l.key === legKey)!
  const view = pair.view?.legs[legKey]
  const [preview, setPreview] = useState<RollPreview | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [open, setOpen] = useState(false)
  const [sell, setSell] = useState('')
  const [buy, setBuy] = useState('')
  const action = useAction()

  useEffect(() => {
    if (!open || preview) return
    let cancelled = false
    api<RollPreview>('GET', `/api/swaps/${pair.id}/legs/${legKey}/roll`)
      .then((r) => { if (!cancelled) { setPreview(r); setSell(r.old_bid?.toString() ?? ''); setBuy(r.ask?.toString() ?? '') } })
      .catch((e) => !cancelled && setError(e instanceof ApiError ? e.message : 'Could not find a contract to roll into.'))
    return () => { cancelled = true }
  }, [open, preview, pair.id, legKey])

  async function record(e: FormEvent) {
    e.preventDefault()
    if (!preview) return
    const held = preview.held
    const msg = held
      ? `Record that you sold ${preview.qty} × ${leg.label} at ${sell} and bought ${preview.qty} × ${preview.label} at ${buy}?`
      : `Switch this group's contract ${legKey.toUpperCase()} from ${leg.label} to ${preview.label}? You do not hold it, so nothing is traded.`
    if (!window.confirm(`${msg}\n\nThis records it here; it does not send an order.`)) return
    const body = held ? { sell_price: Number(sell), buy_price: Number(buy) } : {}
    await action.run(async () => onSaved(await api<Listing>('POST', `/api/swaps/${pair.id}/legs/${legKey}/roll`, body)))
  }

  const cash = preview && preview.held && Number(sell) && Number(buy) ? (Number(sell) - Number(buy)) * preview.qty * 100 - pair.fee_per_contract * preview.qty * 2 : null
  return (
    <div className="roll-banner">
      <div className="roll-banner-head">
        <span className="roll-tag">Roll due</span>
        <LegTag k={legKey} /> <b>{leg.label}</b>
        <span className="muted small">{view?.dte ?? '—'} days left (rolls at {pair.roll_at_dte}); goes back to {leg.opened_dte ?? '—'} days, {leg.opened_otm_pct == null ? '—' : `${leg.opened_otm_pct.toFixed(1)}%`} out of the money</span>
        {pair.book === 'paper' && pair.auto
          ? <span className="muted small">The machine rolls it after 10:00 New York time.</span>
          : <button type="button" className="btn btn-small" onClick={() => setOpen((o) => !o)}>{open ? 'Hide' : 'See the roll'}</button>}
      </div>
      {open && error && <p className="msg msg-warn">{error}</p>}
      {open && preview && (
        <form className="roll-form" onSubmit={record}>
          <p>
            Into <b>{preview.label}</b>: {preview.dte} days, {formatPctPlain(preview.otm_pct)} out of the money, bid {formatPrice(preview.bid)} / ask {formatPrice(preview.ask)}.
          </p>
          {preview.held ? (
            <div className="ticket-grid">
              <label className="field"><span>Sold {preview.qty} × {leg.label} at</span><input className="input num" value={sell} onChange={(e) => setSell(e.target.value)} /></label>
              <label className="field"><span>Bought {preview.qty} × {preview.label} at</span><input className="input num" value={buy} onChange={(e) => setBuy(e.target.value)} /></label>
            </div>
          ) : <p className="muted small">You do not hold this contract, so recording just switches the group to the later one (its reference count keeps the same money).</p>}
          <div className="actions">
            {cash != null && <span className="muted">Cash: <b className={`num ${changeClass(cash)}`}>{formatMoney(cash, true)}</b></span>}
            <button className="btn btn-primary" disabled={action.busy}>Record roll</button>
          </div>
          <StatusLine status={action.status} />
        </form>
      )}
    </div>
  )
}

/** Contracts the scanner suggests adding: volatility low against its own median and high, busy, tight. */
export function CandidatesPanel({ pair, onSaved, maxLegs }: { pair: Pair; onSaved: (l: Listing) => void; maxLegs: number }) {
  const action = useAction()
  const full = pair.legs.length >= maxLegs
  async function scan() {
    await action.run(async () => {
      const l = await api<Listing>('POST', `/api/swaps/${pair.id}/scan`)
      onSaved(l)
      action.setStatus({ kind: 'ok', text: l.scan?.new ? `${l.scan.new} new contract${l.scan.new === 1 ? '' : 's'} found.` : 'No new contracts this time.' })
    })
  }
  async function add(id: number) {
    await action.run(async () => onSaved(await api<Listing>('POST', `/api/swaps/${pair.id}/candidates/${id}/add`)))
  }
  async function dismiss(id: number) {
    await action.run(async () => onSaved(await api<Listing>('POST', `/api/swaps/${pair.id}/candidates/${id}/dismiss`)))
  }
  return (
    <div className="candidates">
      <div className="actions">
        <b>Suggested contracts</b>
        <span className="muted small">
          Same tickers and range as this group. Implied volatility under its median and far from its high, at least 500 open, spread under 6%.
          {pair.scanned ? ` Last scan ${pair.scanned}; the machine scans after every close.` : ' The machine scans after every close.'}
        </span>
        <button type="button" className="btn btn-small" disabled={action.busy} onClick={() => void scan()}>{action.busy ? 'Scanning…' : 'Scan now'}</button>
      </div>
      <StatusLine status={action.status} />
      {pair.candidates.length === 0 ? <p className="muted small">No suggestions right now.</p> : (
        <div className="table-wrap">
          <table className="table compact">
            <thead>
              <tr>
                <th>Contract</th><th className="right">Days</th><th className="right">OTM</th><th className="right">IV now</th><th className="right">Median</th>
                <th className="right">High</th><th className="right">Percentile</th><th className="right">Open int.</th><th className="right">Spread</th>
                <th className="right">Bid / ask</th><th className="right">Score</th><th />
              </tr>
            </thead>
            <tbody>
              {pair.candidates.map((c) => (
                <tr key={c.id}>
                  <td className="sym">{c.label}</td>
                  <td className="num right">{c.dte}</td>
                  <td className="num right">{formatPctPlain(c.otm_pct)}</td>
                  <td className="num right gain">{formatIv(c.iv)}</td>
                  <td className="num right">{formatIv(c.iv_median)}</td>
                  <td className="num right">{formatIv(c.iv_high)}</td>
                  <td className="num right">{c.iv_percentile == null ? '—' : ordinal(c.iv_percentile)}</td>
                  <td className="num right">{formatCount(c.open_interest)}</td>
                  <td className="num right">{formatPctPlain(c.spread_pct)}</td>
                  <td className="num right">{formatPrice(c.bid)} / {formatPrice(c.ask)}</td>
                  <td className="num right"><b>{Math.round(c.score)}</b></td>
                  <td className="right">
                    <div className="actions">
                      <button type="button" className="btn btn-small btn-primary" disabled={action.busy || full} title={full ? `A group holds at most ${maxLegs} contracts` : undefined} onClick={() => void add(c.id)}>Add</button>
                      <button type="button" className="btn btn-small" disabled={action.busy} onClick={() => void dismiss(c.id)}>Dismiss</button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
