import { useState, type FormEvent } from 'react'
import { api } from '../api'
import { StatusLine } from '../config/common'
import { useAction } from '../config/hooks'
import { formatMoney } from '../money'
import LegPicker, { type PickedLeg } from './LegPicker'
import { legLabel, maxBuy } from './logic'
import type { Listing } from './types'

/** A new pair: the home contract (A) and the one to rotate into (B), the home count and the alert. */
export default function NewPairForm({ onSaved, onCancel, defaultSymbol }: { onSaved: (l: Listing) => void; onCancel: () => void; defaultSymbol: string }) {
  const [a, setA] = useState<PickedLeg | null>(null)
  const [b, setB] = useState<PickedLeg | null>(null)
  const [name, setName] = useState('')
  const [homeQty, setHomeQty] = useState('')
  const [aCost, setACost] = useState('')
  const [alert, setAlert] = useState('1000')
  const [fee, setFee] = useState('0.65')
  const [held, setHeld] = useState<'a' | 'b'>('a')
  const [heldQty, setHeldQty] = useState('')
  const action = useAction()

  const qty = Number(homeQty) || 0
  const aPrice = Number(aCost) || a?.bid || 0
  const refPreview = a && b && b.ask && qty ? maxBuy(qty, aPrice, b.ask, 0) : null

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (!a || !b) return
    const leg = (l: PickedLeg) => ({ underlying: l.underlying, option_type: l.option_type, strike: l.strike, expiration: l.expiration })
    await action.run(async () => {
      const body: Record<string, unknown> = {
        name, a: leg(a), b: leg(b), home_qty: qty, held,
        alert_usd: Number(alert) || 1000, fee_per_contract: Number(fee) || 0,
      }
      if (aCost) body.a_cost = Number(aCost)
      if (held === 'b') body.held_qty = Number(heldQty) || 0
      onSaved(await api<Listing>('POST', '/api/swaps', body))
    })
  }

  return (
    <form className="panel new-pair" onSubmit={submit}>
      <div className="page-head">
        <h2>New swap pair</h2>
        <button type="button" className="btn btn-small" onClick={onCancel}>Cancel</button>
      </div>
      <LegPicker title="A · home contract" hint="The contract you hold and always come back to, with the same count." value={a} onPick={setA} defaultSymbol={defaultSymbol} />
      <LegPicker title="B · rotate into" hint="The contract you swap into when A is rich against it. Any ticker." value={b} onPick={setB} defaultSymbol={defaultSymbol} />
      <div className="form-grid">
        <label className="field"><span>Contracts of A (home count)</span>
          <input className="input num" inputMode="numeric" required value={homeQty} onChange={(e) => setHomeQty(e.target.value)} />
        </label>
        <label className="field"><span>What A cost per share (optional)</span>
          <input className="input num" inputMode="decimal" value={aCost} onChange={(e) => setACost(e.target.value)} placeholder="e.g. 36.00" />
          <span className="hint">For the overall result. Blank: not tracked.</span>
        </label>
        <label className="field"><span>Alert when the edge reaches ($)</span>
          <input className="input num" inputMode="decimal" value={alert} onChange={(e) => setAlert(e.target.value)} />
          <span className="hint">The swap is suggested once swapping beats the reference by this much.</span>
        </label>
        <label className="field"><span>Fee per contract ($)</span>
          <input className="input num" inputMode="decimal" value={fee} onChange={(e) => setFee(e.target.value)} />
        </label>
        <label className="field"><span>Name (optional)</span>
          <input className="input" value={name} maxLength={80} onChange={(e) => setName(e.target.value)} placeholder={a && b ? `${a.underlying} / ${b.underlying}` : ''} />
        </label>
        <label className="field"><span>Right now I hold</span>
          <select className="select" value={held} onChange={(e) => setHeld(e.target.value as 'a' | 'b')}>
            <option value="a">A (home)</option><option value="b">B (away)</option>
          </select>
        </label>
        {held === 'b' && (
          <label className="field"><span>Contracts of B held</span>
            <input className="input num" inputMode="numeric" required value={heldQty} onChange={(e) => setHeldQty(e.target.value)} />
          </label>
        )}
      </div>
      {a && b && qty > 0 && held === 'a' && refPreview != null && (
        <p className="muted">
          Reference: {qty} × {legLabel(a)} at {formatMoney(aPrice)} buys <b className="num">{refPreview}</b> × {legLabel(b)} at the ask
          today. A swap is suggested once selling A buys enough more B than that to be worth {formatMoney(Number(alert) || 0)}.
        </p>
      )}
      <StatusLine status={action.status} />
      <div className="actions">
        <button className="btn btn-primary" disabled={!a || !b || qty <= 0 || action.busy}>{action.busy ? 'Saving…' : 'Create pair'}</button>
        <span className="muted small">Past volatility for both contracts is filled in from closing prices when the pair is created.</span>
      </div>
    </form>
  )
}
