import { useState, type FormEvent } from 'react'
import { api } from '../api'
import { StatusLine } from '../config/common'
import { useAction } from '../config/hooks'
import { formatPrice } from '../market/bars'
import { formatMoney } from '../money'
import ChainPicker, { type ChainPick } from '../swaps/ChainPicker'
import { legLabel } from '../swaps/logic'
import type { HoldingInput, HoldingKind, HoldingRow, PositionSummary } from './types'
import '../swaps/swaps.css'

const KINDS: { value: HoldingKind; label: string }[] = [
  { value: 'cash', label: 'Cash' },
  { value: 'stock', label: 'Shares' },
  { value: 'option', label: 'Option contracts' },
]

/** Add or change one thing you own: cash, shares of a stock or fund, or option contracts. */
export default function HoldingForm({ editing, defaultSymbol, onSaved, onCancel }: {
  editing: HoldingRow | null
  defaultSymbol: string
  onSaved: (s: PositionSummary) => void
  onCancel: () => void
}) {
  const [kind, setKind] = useState<HoldingKind>(editing?.kind ?? 'cash')
  const [symbol, setSymbol] = useState(editing?.kind === 'stock' ? editing.symbol : '')
  const [pick, setPick] = useState<ChainPick | null>(editing?.kind === 'option' && editing.option_type && editing.strike && editing.expiration
    ? { underlying: editing.symbol, option_type: editing.option_type, strike: editing.strike, expiration: editing.expiration, bid: null, ask: null }
    : null)
  const [quantity, setQuantity] = useState(editing ? String(editing.quantity) : '')
  const [cost, setCost] = useState(editing?.cost != null ? String(editing.cost) : '')
  const [name, setName] = useState(editing?.kind === 'cash' ? editing.name : '')
  const [showChain, setShowChain] = useState(!pick)
  const action = useAction()

  const qty = Number(quantity)
  const ready = qty > 0 && (kind === 'cash' || (kind === 'stock' && symbol.trim()) || (kind === 'option' && pick))

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (!ready) return
    const body: HoldingInput = { kind, quantity: qty, label: kind === 'cash' ? name : '' }
    if (kind === 'stock') Object.assign(body, { symbol: symbol.trim().toUpperCase(), cost: cost ? Number(cost) : null })
    if (kind === 'option' && pick) Object.assign(body, { symbol: pick.underlying, option_type: pick.option_type, strike: pick.strike, expiration: pick.expiration, cost: cost ? Number(cost) : null })
    await action.run(async () => {
      onSaved(editing
        ? await api<PositionSummary>('PUT', `/api/position/holdings/${editing.id}`, body)
        : await api<PositionSummary>('POST', '/api/position/holdings', body))
    })
  }

  return (
    <form className="holding-form" onSubmit={submit}>
      <div className="holding-form-head">
        <h3>{editing ? `Change ${editing.label}` : 'Add to My Position'}</h3>
        <div className="segmented" role="group" aria-label="What it is">
          {KINDS.map((k) => (
            <button key={k.value} type="button" aria-pressed={kind === k.value} onClick={() => setKind(k.value)}>{k.label}</button>
          ))}
        </div>
      </div>

      {kind === 'cash' && (
        <div className="form-grid">
          <label className="field"><span>Amount ($)</span>
            <input className="input num" inputMode="decimal" required value={quantity} onChange={(e) => setQuantity(e.target.value)} placeholder="25000" />
          </label>
          <label className="field"><span>Where it is (optional)</span>
            <input className="input" maxLength={80} value={name} onChange={(e) => setName(e.target.value)} placeholder="Tradier cash, bank…" />
          </label>
        </div>
      )}

      {kind === 'stock' && (
        <div className="form-grid">
          <label className="field"><span>Ticker</span>
            <input className="input symbol-input" value={symbol} onChange={(e) => setSymbol(e.target.value.toUpperCase())} spellCheck={false} autoComplete="off" placeholder="TSLA, SPY, QQQ…" />
          </label>
          <label className="field"><span>Shares</span>
            <input className="input num" inputMode="decimal" required value={quantity} onChange={(e) => setQuantity(e.target.value)} />
            <span className="hint">Fractions allowed.</span>
          </label>
          <label className="field"><span>Cost per share (optional)</span>
            <input className="input num" inputMode="decimal" value={cost} onChange={(e) => setCost(e.target.value)} />
            <span className="hint">For the gain. Blank: not tracked.</span>
          </label>
        </div>
      )}

      {kind === 'option' && (
        <>
          {pick && (
            <div className="picked">
              <span className="sym">{legLabel(pick)}</span>
              {(pick.bid != null || pick.ask != null) && <span className="muted num">bid {formatPrice(pick.bid)} · ask {formatPrice(pick.ask)}</span>}
              <button type="button" className="btn btn-small" onClick={() => setShowChain((s) => !s)}>{showChain ? 'Hide chain' : 'Change'}</button>
            </div>
          )}
          {showChain && (
            <ChainPicker defaultSymbol={pick?.underlying ?? defaultSymbol} value={pick}
              onPick={(p) => { setPick(p); setShowChain(false) }} />
          )}
          <div className="form-grid">
            <label className="field"><span>Contracts</span>
              <input className="input num" inputMode="numeric" required value={quantity} onChange={(e) => setQuantity(e.target.value)} />
            </label>
            <label className="field"><span>Cost per share (optional)</span>
              <input className="input num" inputMode="decimal" value={cost} onChange={(e) => setCost(e.target.value)} placeholder="e.g. 36.00 = $3,600 a contract" />
              <span className="hint">As quoted: 36.00 means $3,600 for one contract.</span>
            </label>
          </div>
        </>
      )}

      {ready && kind !== 'cash' && cost && (
        <p className="muted small">Cost: {formatMoney(qty * Number(cost) * (kind === 'option' ? 100 : 1))}</p>
      )}
      <StatusLine status={action.status} />
      <div className="actions">
        <button className="btn btn-primary" disabled={!ready || action.busy}>{action.busy ? 'Saving…' : editing ? 'Save' : 'Add'}</button>
        <button type="button" className="btn" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  )
}
