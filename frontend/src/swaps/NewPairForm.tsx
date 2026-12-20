import { useState, type FormEvent } from 'react'
import { api } from '../api'
import { StatusLine } from '../config/common'
import { useAction } from '../config/hooks'
import { formatMoney } from '../money'
import LegPicker, { type PickedLeg } from './LegPicker'
import { LEG_COLORS, legLabel, maxBuy } from './logic'
import type { LegKey, Listing } from './types'

const KEYS = 'abcdefghijkl'.split('') as LegKey[]

/** A new swap group: two to twelve contracts, which one is the Real Position (held now) and which is home. */
export default function NewPairForm({ onSaved, onCancel, defaultSymbol, maxLegs = 5 }: {
  onSaved: (l: Listing) => void
  onCancel: () => void
  defaultSymbol: string
  maxLegs?: number
}) {
  const [legs, setLegs] = useState<(PickedLeg | null)[]>([null, null])
  const [real, setReal] = useState(0)
  const [home, setHome] = useState(0)
  const [name, setName] = useState('')
  const [homeQty, setHomeQty] = useState('')
  const [heldQty, setHeldQty] = useState('')
  const [homeCost, setHomeCost] = useState('')
  const [alert, setAlert] = useState('1000')
  const [fee, setFee] = useState('0.65')
  const action = useAction()

  const qty = Number(homeQty) || 0
  const homeLeg = legs[home]
  const homePx = Number(homeCost) || homeLeg?.bid || 0
  const ready = legs.every((l) => l != null) && qty > 0 && (real === home || Number(heldQty) > 0)

  function setLeg(i: number, l: PickedLeg) {
    setLegs((cur) => cur.map((x, j) => (j === i ? l : x)))
  }
  function removeLeg(i: number) {
    setLegs((cur) => cur.filter((_, j) => j !== i))
    const fix = (v: number) => (v === i ? 0 : v > i ? v - 1 : v)
    setReal(fix)
    setHome(fix)
  }

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (!ready) return
    await action.run(async () => {
      const body: Record<string, unknown> = {
        name, real, home, home_qty: qty, alert_usd: Number(alert) || 1000, fee_per_contract: Number(fee) || 0,
        legs: legs.map((l) => ({ underlying: l!.underlying, option_type: l!.option_type, strike: l!.strike, expiration: l!.expiration })),
      }
      if (homeCost) body.home_cost = Number(homeCost)
      if (real !== home) body.held_qty = Number(heldQty) || 0
      onSaved(await api<Listing>('POST', '/api/swaps', body))
    })
  }

  return (
    <form className="panel new-pair" onSubmit={submit}>
      <div className="page-head">
        <h2>New swap group</h2>
        <button type="button" className="btn btn-small" onClick={onCancel}>Cancel</button>
      </div>
      <p className="muted small">
        Two to {maxLegs} contracts, any tickers. Mark the one you hold now as your <b>Real Position</b>, and the one you always come
        back to (with the same count) as <b>Home</b>. Usually they are the same contract.
      </p>

      {legs.map((l, i) => (
        <div key={i} className="leg-slot" style={{ borderLeftColor: LEG_COLORS[KEYS[i]] }}>
          <div className="leg-slot-head">
            <span className="leg-tag" style={{ borderColor: LEG_COLORS[KEYS[i]], color: LEG_COLORS[KEYS[i]] }}>{KEYS[i].toUpperCase()}</span>
            <label className="check"><input type="radio" name="real" checked={real === i} onChange={() => setReal(i)} /> Real Position</label>
            <label className="check"><input type="radio" name="home" checked={home === i} onChange={() => setHome(i)} /> Home</label>
            {legs.length > 2 && <button type="button" className="btn btn-small btn-danger" onClick={() => removeLeg(i)}>Remove</button>}
          </div>
          <LegPicker title={`Contract ${KEYS[i].toUpperCase()}`} hint={i === 0 ? 'Type a ticker, pick an expiration, click a strike.' : 'Any ticker.'}
            value={l} onPick={(p) => setLeg(i, p)} defaultSymbol={l?.underlying ?? legs[0]?.underlying ?? defaultSymbol} />
        </div>
      ))}
      {legs.length < maxLegs && (
        <button type="button" className="btn add-leg" onClick={() => setLegs((cur) => [...cur, null])}>+ Add contract {KEYS[legs.length].toUpperCase()}</button>
      )}

      <div className="form-grid">
        <label className="field"><span>Home count{homeLeg ? ` (${legLabel(homeLeg)})` : ''}</span>
          <input className="input num" inputMode="numeric" required value={homeQty} onChange={(e) => setHomeQty(e.target.value)} />
          <span className="hint">The number of home contracts you always come back to.</span>
        </label>
        {real !== home && (
          <label className="field"><span>Contracts of the Real Position held</span>
            <input className="input num" inputMode="numeric" required value={heldQty} onChange={(e) => setHeldQty(e.target.value)} />
          </label>
        )}
        <label className="field"><span>What home cost per share (optional)</span>
          <input className="input num" inputMode="decimal" value={homeCost} onChange={(e) => setHomeCost(e.target.value)} placeholder="e.g. 36.00" />
          <span className="hint">For the overall result. Blank: not tracked.</span>
        </label>
        <label className="field"><span>Alert when the edge reaches ($)</span>
          <input className="input num" inputMode="decimal" value={alert} onChange={(e) => setAlert(e.target.value)} />
          <span className="hint">A swap is suggested once it beats the reference by this much.</span>
        </label>
        <label className="field"><span>Fee per contract ($)</span>
          <input className="input num" inputMode="decimal" value={fee} onChange={(e) => setFee(e.target.value)} />
        </label>
        <label className="field"><span>Name (optional)</span>
          <input className="input" value={name} maxLength={80} onChange={(e) => setName(e.target.value)} />
        </label>
      </div>
      {homeLeg && qty > 0 && legs.some((l, i) => l && i !== home) && (
        <div className="muted small">
          References (the same money as {qty} × {legLabel(homeLeg)} at {formatMoney(homePx)}):{' '}
          {legs.map((l, i) => (l && i !== home && l.ask ? (
            <span key={i} className="ref-chip"><b className="num">{maxBuy(qty, homePx, l.ask, 0)}</b> × {legLabel(l)}</span>
          ) : null))}
          . A swap is suggested once selling buys enough more than that to be worth {formatMoney(Number(alert) || 0)}.
        </div>
      )}
      <StatusLine status={action.status} />
      <div className="actions">
        <button className="btn btn-primary" disabled={!ready || action.busy}>{action.busy ? 'Saving…' : 'Create group'}</button>
        <span className="muted small">Past volatility for every contract is filled in from closing prices when the group is created.</span>
      </div>
    </form>
  )
}
