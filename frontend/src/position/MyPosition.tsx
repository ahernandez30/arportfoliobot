import { useState } from 'react'
import { api } from '../api'
import { useAction } from '../config/hooks'
import { StatusLine } from '../config/common'
import { changeClass, formatPct, formatPrice } from '../market/bars'
import { formatMoney } from '../money'
import HoldingForm from './HoldingForm'
import type { HoldingRow, PositionSummary } from './types'
import './position.css'

/** Account total, cash, what is invested, today's change and the gain. */
export function PositionTotals({ data, compact = false }: { data: PositionSummary | null; compact?: boolean }) {
  const t = data?.totals
  const items = [
    { label: 'Account total', value: t ? formatMoney(t.total) : '—', note: t ? `${t.count} line${t.count === 1 ? '' : 's'}` : '', cls: '', big: true },
    { label: 'Today', value: t ? formatMoney(t.day_change, true) : '—', note: t?.day_change_pct != null ? formatPct(t.day_change_pct) : '', cls: t ? changeClass(t.day_change) : '' },
    { label: 'Cash', value: t ? formatMoney(t.cash) : '—', cls: '',
      note: t && t.swap_cash > 0 ? `${formatMoney(t.cash_pile)} cash pile · ${formatMoney(t.swap_cash)} swap cash`
        : t && t.total > 0 ? `${((t.cash / t.total) * 100).toFixed(1)}% of the account` : '' },
    { label: 'Invested', value: t ? formatMoney(t.invested) : '—', note: 'shares and contracts at market', cls: '' },
    { label: 'Gain', value: t?.gain != null ? formatMoney(t.gain, true) : '—', note: t?.gain_pct != null ? `${formatPct(t.gain_pct)} on ${formatMoney(t.cost)} cost` : 'where a cost was entered', cls: changeClass(t?.gain) },
  ]
  return (
    <div className={`totals position-totals ${compact ? 'compact' : ''}`}>
      {items.map((i) => (
        <div key={i.label} className={`stat ${i.big ? 'stat-big' : ''}`}>
          <span className="stat-label">{i.label}</span>
          <span className={`stat-value num ${i.cls}`}>{i.value}</span>
          {i.note && <span className="muted stat-note">{i.note}</span>}
        </div>
      ))}
    </div>
  )
}

const SOURCE: Record<HoldingRow['price_source'], string> = {
  cash: '', last: 'last trade', mid: 'middle of bid and ask', expired: 'expired: value in the money', none: 'no price right now',
}

function qtyText(h: HoldingRow): string {
  if (h.kind === 'cash') return ''
  const n = h.quantity.toLocaleString('en-US', { maximumFractionDigits: 4 })
  return h.kind === 'option' ? `${n} contract${h.quantity === 1 ? '' : 's'}` : `${n} share${h.quantity === 1 ? '' : 's'}`
}

/** What the user owns, live, and where it is added, changed or removed: the only place capital is entered. */
export default function MyPosition({ data, onSaved, open, onClose, defaultSymbol }: {
  data: PositionSummary | null
  onSaved: (s: PositionSummary) => void
  open: boolean
  onClose: () => void
  defaultSymbol: string
}) {
  const [form, setForm] = useState<'none' | 'add' | number>('none')
  const action = useAction()
  if (!open) return null
  const editing = typeof form === 'number' ? data?.holdings.find((h) => h.id === form) ?? null : null

  async function remove(h: HoldingRow) {
    if (!window.confirm(`Remove ${h.kind === 'cash' ? formatMoney(h.quantity) + ' ' : ''}${h.label} from My Position?`)) return
    await action.run(async () => onSaved(await api<PositionSummary>('DELETE', `/api/position/holdings/${h.id}`)))
  }

  return (
    <div className="panel my-position">
      <div className="page-head">
        <div>
          <h2>My Position</h2>
          <p className="muted small">Everything you own. This is where your capital is entered: the account total is the cash plus everything else at today's market price, and it updates with the market.</p>
        </div>
        <div className="actions">
          {form === 'none' && <button className="btn btn-primary" onClick={() => setForm('add')}>+ Add cash, shares or contracts</button>}
          <button className="btn btn-small" onClick={onClose}>Close</button>
        </div>
      </div>
      {data?.prices.detail && <p className="msg msg-warn">{data.prices.detail}</p>}
      {form !== 'none' && (
        <HoldingForm key={String(form)} editing={editing} defaultSymbol={defaultSymbol}
          onSaved={(s) => { onSaved(s); setForm('none') }} onCancel={() => setForm('none')} />
      )}
      {data && data.holdings.length === 0 && form === 'none' && <p className="muted">Nothing yet. Add your cash, shares and option contracts.</p>}
      {data && data.holdings.length > 0 && (
        <div className="table-wrap">
          <table className="table compact holdings-table">
            <thead>
              <tr>
                <th>Holding</th><th className="right">Quantity</th><th className="right">Cost</th><th className="right">Price</th>
                <th className="right">Value</th><th className="right">Today</th><th className="right">Gain</th><th className="right">Of account</th><th />
              </tr>
            </thead>
            <tbody>
              {data.holdings.map((h) => (
                <tr key={h.id}>
                  <td>
                    <span className="sym">{h.label}</span>
                    {h.kind === 'option' && h.days_left != null && <span className={`muted small ${h.days_left < 60 ? 'loss' : ''}`}> · {h.days_left < 0 ? 'expired' : `${h.days_left} days left`}</span>}
                    {h.kind !== 'cash' && h.underlying_last != null && h.kind === 'option' && <span className="muted small"> · {h.symbol} {formatPrice(h.underlying_last)}</span>}
                  </td>
                  <td className="num right">{qtyText(h)}</td>
                  <td className="num right">{h.cost == null ? '—' : formatPrice(h.cost)}</td>
                  <td className="num right" title={SOURCE[h.price_source]}>{h.kind === 'cash' ? '—' : formatPrice(h.price)}</td>
                  <td className="num right"><b>{formatMoney(h.value)}</b></td>
                  <td className={`num right ${changeClass(h.day_change)}`}>{h.kind === 'cash' ? '—' : formatMoney(h.day_change, true)}</td>
                  <td className={`num right ${changeClass(h.gain)}`}>{h.gain == null ? '—' : <>{formatMoney(h.gain, true)} <span className="small">{formatPct(h.gain_pct)}</span></>}</td>
                  <td className="num right">{h.pct == null ? '—' : `${h.pct.toFixed(1)}%`}</td>
                  <td className="right">
                    <div className="actions">
                      <button className="btn btn-small" onClick={() => setForm(h.id)}>Change</button>
                      <button className="btn btn-small btn-danger" onClick={() => void remove(h)}>Remove</button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <StatusLine status={action.status} />
      {data && (
        <p className="muted small">
          Shares at the last trade, options at the middle of the bid and ask, "Today" against yesterday's close. Refreshes every 15 seconds
          {data.prices.realtime ? '' : '; prices delayed 15 minutes (sandbox key)'}.
          {data.totals.unpriced > 0 && ` ${data.totals.unpriced} line${data.totals.unpriced === 1 ? ' has' : 's have'} no price right now and ${data.totals.unpriced === 1 ? 'is' : 'are'} left out of the total.`}
        </p>
      )}
    </div>
  )
}
