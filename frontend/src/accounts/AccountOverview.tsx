import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router'
import { api, ApiError } from '../api'
import { changeClass, formatPct } from '../market/bars'
import { formatMoney } from '../money'
import CapitalChart from './CapitalChart'
import './overview.css'

type Holding = {
  id: number; kind: 'cash' | 'stock' | 'option'; symbol: string; label: string; name: string; quantity: number
  cost: number | null; price: number | null; value: number | null; day_change: number | null; gain: number | null
  gain_pct: number | null; pct: number | null; days_left?: number | null; price_source: string
}
type Alloc = { symbol: string; value: number; pct: number | null; gain: number | null; gain_pct: number | null; lines: number; options: number; shares: number; unpriced: number }
type Group = { id: number; name: string; status: string; linked: boolean; cash: number; kept: number; ytd: number; swaps: number; rolls: number }
type Swaps = { total: number; ytd: number; swaps: number; groups: Group[] }
type Overview = {
  as_of: string
  prices: { available: boolean; detail?: string | null }
  real: {
    total: number; day_change: number; day_change_pct: number | null; cash: number; cash_pile: number; swap_cash: number
    invested: number; invested_pct: number | null; unrealized: number | null; unrealized_pct: number | null; cost: number | null; unpriced: number
    options_value: number; shares_value: number; realized: number; realized_ytd: number
    allocation: Alloc[]; cash_lines: { name: string; amount: number; swap: boolean }[]; positions: Holding[]
    expiring: { label: string; days_left: number; quantity: number; value: number | null }[]
    swaps: Swaps; trades: { total: number; ytd: number; count: number; wins: number; win_rate: number | null }
  }
  paper: {
    swaps: Swaps
    leaps: { enabled: boolean; pile_cash: number; open: number; open_at_cost: number; closed: number; realized: number; wins: number } | null
    account: { total: number; cash: number; positions_value: number; open_pl: number; realized_today: number; starting_balance: number } | null
  }
}

const COLORS = ['#4c8dff', '#ff8a3d', '#19b98a', '#a78bfa', '#f472b6', '#facc15', '#22d3ee', '#fb7185', '#a3e635', '#94a3b8']

function Stat({ label, value, note, cls = '', big = false }: { label: string; value: string; note?: string; cls?: string; big?: boolean }) {
  return (
    <div className={`stat ${big ? 'stat-big' : ''}`}>
      <span className="stat-label">{label}</span>
      <span className={`stat-value num ${cls}`}>{value}</span>
      {note && <span className="muted stat-note">{note}</span>}
    </div>
  )
}

/** Everything about the money: real (My Position) first, then paper, never added together. */
export default function AccountOverview() {
  const [d, setD] = useState<Overview | null>(null)
  const [error, setError] = useState<string | null>(null)
  const load = useCallback(async () => {
    if (document.visibilityState !== 'visible') return
    try {
      setD(await api<Overview>('GET', '/api/account/overview'))
      setError(null)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Could not load the account.')
    }
  }, [])
  useEffect(() => {
    void load()
    const t = window.setInterval(() => void load(), 60_000)
    return () => window.clearInterval(t)
  }, [load])

  if (error) return <p className="msg msg-error">{error}</p>
  if (!d) return <p className="muted">Loading the account…</p>
  const r = d.real
  const empty = r.positions.length === 0

  return (
    <div className="acct">
      <section className="panel">
        <div className="acct-head">
          <h2>Real account</h2>
          <span className="muted small">From <Link to="/">My Position</Link> · updated {new Date(d.as_of).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}</span>
        </div>
        {empty ? <p className="muted">Nothing in My Position yet. Add your cash, shares and contracts on the Dashboard.</p> : (
          <>
            <div className="totals acct-totals">
              <Stat big label="Account value" value={formatMoney(r.total)} note={r.day_change_pct != null ? `${formatMoney(r.day_change, true)} today (${formatPct(r.day_change_pct)})` : undefined}
                cls="" />
              <Stat label="Invested" value={formatMoney(r.invested)} note={`${r.invested_pct ?? 0}% · options ${formatMoney(r.options_value)} · shares ${formatMoney(r.shares_value)}`} />
              <Stat label="Cash" value={formatMoney(r.cash)} note={`${formatMoney(r.cash_pile)} cash pile · ${formatMoney(r.swap_cash)} swap cash`} />
              <Stat label="Unrealized P/L" value={formatMoney(r.unrealized, true)} cls={changeClass(r.unrealized)}
                note={r.unrealized_pct != null ? `${formatPct(r.unrealized_pct)} on ${formatMoney(r.cost)} cost` : 'Enter costs in My Position to see it'} />
              <Stat label="Realized P/L" value={formatMoney(r.realized, true)} cls={changeClass(r.realized)} note={`${formatMoney(r.realized_ytd, true)} this year`} />
            </div>
            {r.unpriced > 0 && <p className="msg msg-warn small">{r.unpriced} line{r.unpriced === 1 ? ' has' : 's have'} no price right now, so the totals leave {r.unpriced === 1 ? 'it' : 'them'} out.</p>}
            {d.prices.detail && <p className="msg msg-warn small">{d.prices.detail}</p>}
          </>
        )}
      </section>

      {!empty && <CapitalChart />}

      {!empty && (
        <div className="acct-cols">
          <section className="panel">
            <h3>Where the money is</h3>
            <div className="acct-bar" aria-hidden="true">
              {r.allocation.map((a, i) => <span key={a.symbol} style={{ width: `${a.pct ?? 0}%`, background: COLORS[i % COLORS.length] }} title={`${a.symbol} ${a.pct}%`} />)}
              {r.total > 0 && <span className="cash" style={{ width: `${(r.cash / r.total) * 100}%` }} title="Cash" />}
            </div>
            <div className="table-wrap">
            <table className="table compact">
              <thead><tr><th>Stock</th><th className="num">Value</th><th className="num">Of account</th><th className="num">Unrealized</th></tr></thead>
              <tbody>
                {r.allocation.map((a, i) => (
                  <tr key={a.symbol}>
                    <td><i className="acct-key" style={{ background: COLORS[i % COLORS.length] }} /><strong>{a.symbol}</strong></td>
                    <td className="num">{formatMoney(a.value)}</td>
                    <td className="num">{a.pct != null ? `${a.pct}%` : '—'}</td>
                    <td className={`num ${changeClass(a.gain)}`}>{formatMoney(a.gain, true)} <span className="small">{a.gain_pct != null ? formatPct(a.gain_pct) : ''}</span></td>
                  </tr>
                ))}
                {r.cash_lines.map((c) => (
                  <tr key={c.name} className="muted">
                    <td><i className="acct-key cash" />{c.name}{c.swap && <span className="badge">swap cash</span>}</td>
                    <td className="num">{formatMoney(c.amount)}</td>
                    <td className="num">{r.total > 0 ? `${((c.amount / r.total) * 100).toFixed(1)}%` : '—'}</td>
                    <td />
                  </tr>
                ))}
              </tbody>
            </table>
            </div>
          </section>

          <section className="panel">
            <h3>Realized P/L</h3>
            <div className="totals compact">
              <Stat label="Swaps kept" value={formatMoney(r.swaps.total, true)} cls={changeClass(r.swaps.total)} note={`${r.swaps.swaps} swaps · ${formatMoney(r.swaps.ytd, true)} this year`} />
              <Stat label="Closed trades" value={formatMoney(r.trades.total, true)} cls={changeClass(r.trades.total)}
                note={`${r.trades.count} trades${r.trades.win_rate != null ? ` · ${r.trades.win_rate.toFixed(0)}% won` : ''} · ${formatMoney(r.trades.ytd, true)} this year`} />
            </div>
            {r.swaps.groups.length > 0 && (
              <div className="table-wrap">
              <table className="table compact">
                <thead><tr><th>Swap group</th><th className="num">Swaps</th><th className="num">Cash kept</th><th className="num">This year</th></tr></thead>
                <tbody>
                  {r.swaps.groups.map((g) => (
                    <tr key={g.id}>
                      <td>{g.name}{g.linked && <span className="badge">in step</span>}{g.status !== 'active' && <span className="badge">archived</span>}</td>
                      <td className="num">{g.swaps}{g.rolls ? ` + ${g.rolls} roll${g.rolls === 1 ? '' : 's'}` : ''}</td>
                      <td className={`num ${changeClass(g.kept)}`}>{formatMoney(g.kept, true)}</td>
                      <td className={`num ${changeClass(g.ytd)}`}>{formatMoney(g.ytd, true)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              </div>
            )}
            {r.expiring.length > 0 && (
              <>
                <h3>Expiring within 120 days</h3>
                <ul className="acct-expiring">
                  {r.expiring.map((e) => (
                    <li key={e.label} className={e.days_left <= 90 ? 'roll' : ''}>
                      <strong>{e.days_left}d</strong> {e.quantity} × {e.label} <span className="muted">{formatMoney(e.value)}</span>
                      {e.days_left <= 90 && <span className="badge">roll due</span>}
                    </li>
                  ))}
                </ul>
              </>
            )}
          </section>
        </div>
      )}

      {!empty && (
        <section className="panel">
          <h3>Positions</h3>
          <div className="table-wrap">
            <table className="table compact">
              <thead><tr><th>Position</th><th className="num">Qty</th><th className="num">Price</th><th className="num">Value</th><th className="num">Of account</th>
                <th className="num">Cost</th><th className="num">Unrealized</th><th className="num">Today</th><th className="num">Days left</th></tr></thead>
              <tbody>
                {r.positions.filter((h) => h.kind !== 'cash').map((h) => (
                  <tr key={h.id}>
                    <td><strong>{h.label}</strong>{h.name && <span className="muted small"> {h.name}</span>}</td>
                    <td className="num">{h.quantity.toLocaleString()}</td>
                    <td className="num">{h.price != null ? h.price.toFixed(2) : '—'}</td>
                    <td className="num">{formatMoney(h.value)}</td>
                    <td className="num">{h.pct != null ? `${h.pct.toFixed(1)}%` : '—'}</td>
                    <td className="num">{h.cost != null ? h.cost.toFixed(2) : '—'}</td>
                    <td className={`num ${changeClass(h.gain)}`}>{formatMoney(h.gain, true)} <span className="small">{h.gain_pct != null ? formatPct(h.gain_pct) : ''}</span></td>
                    <td className={`num ${changeClass(h.day_change)}`}>{formatMoney(h.day_change, true)}</td>
                    <td className={`num ${h.days_left != null && h.days_left <= 90 ? 'warn' : ''}`}>{h.days_left ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <section className="panel acct-paper">
        <div className="acct-head"><h2>Paper</h2><span className="badge badge-paper">PAPER</span><span className="muted small">Kept apart: never added to the real numbers.</span></div>
        <div className="totals compact">
          <Stat label="Paper swap groups" value={formatMoney(d.paper.swaps.total, true)} cls={changeClass(d.paper.swaps.total)}
            note={`${d.paper.swaps.groups.length} group${d.paper.swaps.groups.length === 1 ? '' : 's'} · ${d.paper.swaps.swaps} swaps`} />
          {d.paper.leaps ? (
            <Stat label="LEAPS engine" value={formatMoney(d.paper.leaps.pile_cash + d.paper.leaps.open_at_cost)}
              note={`${d.paper.leaps.enabled ? 'on' : 'off'} · ${d.paper.leaps.open} open · realized ${formatMoney(d.paper.leaps.realized, true)} (${d.paper.leaps.wins}/${d.paper.leaps.closed} won)`} />
          ) : <Stat label="LEAPS engine" value="—" note={'Not set up'} />}
          {d.paper.account && (
            <Stat label="Live Trader paper account" value={formatMoney(d.paper.account.total)}
              note={`open P/L ${formatMoney(d.paper.account.open_pl, true)} · started at ${formatMoney(d.paper.account.starting_balance)}`} />
          )}
        </div>
      </section>
    </div>
  )
}
