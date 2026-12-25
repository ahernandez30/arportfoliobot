import { useCallback, useState } from 'react'
import { api, errorText } from '../api'
import { formatDay, formatMoney } from '../money'
import { usePolling } from '../usePolling'
import { pct, sumUp } from '../plainpaper/logic'
import { STATUS_WORD, type Paper41A } from './types'
import '../plainpaper/plainpaper.css'

const FILES = [
  ['daily.csv', 'Daily log'], ['orders.csv', 'Orders'], ['holdings.csv', 'Holdings'], ['log.json', 'Full log for the Auditor'],
] as const

/** The frozen 41A strategy on its own paper account: what it holds, what it did, what it does next, and the audit files. No real money. */
export default function Paper41APage() {
  const [data, setData] = useState<Paper41A | null>(null)
  const [error, setError] = useState<string | null>(null)
  const load = useCallback((live: () => boolean) => api<Paper41A>('GET', '/api/paper-41a')
    .then((d) => { if (live()) { setData(d); setError(null) } })
    .catch((e) => live() && setError(errorText(e, 'Could not load the 41A account.'))), [])
  usePolling(load, 300_000)

  const run = data?.run ?? null
  const s = data ? sumUp(data) : null
  return (
    <div className="page page-wide plain-page">
      <div className="page-head">
        <h1 className="page-title">41A Paper</h1>
        <span className="badge badge-paper">Paper</span>
        {run && <span className={`plain-status plain-${run.status}`}>{STATUS_WORD[run.status]}</span>}
      </div>
      <p className="muted plain-intro">
        A second, separate test account: the 41A fund strategy on {formatMoney(data?.size ?? 500_000)} of paper money. It can borrow, up to 1.5 times its value.
        It updates once an evening after 5 PM New York time, and its rules are locked. No broker is connected.
      </p>
      {error && <p className="msg msg-error" role="alert">{error}</p>}
      {!data && !error && <p className="muted">Loading…</p>}
      {data && !data.last && !data.decision && <p className="msg msg-warn">Not started yet. It decides for the first time at the {formatDay(data.first_decision)} close and trades at the next close.</p>}
      {data?.lock_problem && <p className="msg msg-error" role="alert">{data.lock_problem} The account will not run.</p>}
      {data && !data.chain_ok && <p className="msg msg-error" role="alert">A stored day was changed after it was written. Do not trust this log until it is checked.</p>}
      {run?.detail && <p className={`msg ${run.status === 'stopped' ? 'msg-error' : 'msg-warn'}`}>{run.detail}</p>}

      {data && s && (
        <>
          <div className="totals">
            <Stat label="Value" value={formatMoney(s.equity)} note={data.last ? `at the ${formatDay(data.last.day)} close` : 'waiting for the first trades'} big />
            <Stat label="Result" value={formatMoney(s.result, true)} note={pct(s.resultPct)} cls={s.result > 0 ? 'gain' : s.result < 0 ? 'loss' : ''} />
            <Stat label="Largest drop" value={pct(s.worstDrop)} note="worst in testing: −10.7%" />
            <Stat label="Against the tested rules" value={formatMoney(s.gap, true)} note={`tested account: ${formatMoney(s.expected)}`} />
          </div>

          <section className="panel">
            <h2>Holdings</h2>
            {!data.last || data.last.holdings.length === 0 ? <p className="muted">All in cash.</p> : (
              <div className="table-wrap"><table className="table">
                <thead><tr><th>Fund</th><th className="num">Shares</th><th className="num">Close</th><th className="num">Value</th><th className="num">Share of account</th></tr></thead>
                <tbody>
                  {data.last.holdings.map((h) => (
                    <tr key={h.fund}><td className="sym">{h.fund}</td><td className="num">{h.shares.toLocaleString('en-US')}</td><td className="num">{formatMoney(h.close)}</td>
                      <td className="num">{formatMoney(h.value)}</td><td className="num">{pct(h.weight)}</td></tr>
                  ))}
                  <tr><td>{data.last.cash < 0 ? 'Borrowed' : 'Cash'}</td><td /><td /><td className="num">{formatMoney(data.last.cash)}</td><td className="num">{pct(data.last.cash / data.last.equity)}</td></tr>
                </tbody>
              </table></div>
            )}
          </section>

          {data.decision && (
            <section className="panel">
              <h2>Decided at the {formatDay(data.decision.day)} close</h2>
              <ul className="plain-list">
                <li><b>Size from the next close:</b> {data.decision.exposure_next.toFixed(2)} times the strategy's normal weights.{data.decision.trade_next ? ' It trades at the next close.' : ' No trade is due.'}</li>
                <li><b>Month-end part:</b> {data.decision.month_end_flow.buys ? `picked ${data.decision.month_end_flow.buys}, sold at the ${formatDay(data.decision.month_end_flow.sold_at!)} close` : data.decision.month_end_flow.signal_day ? `picks SPY or TLT at the ${formatDay(data.decision.month_end_flow.signal_day)} close` : 'not used this month'}</li>
                {data.decision.capped.length > 0 && <li><b>Cut by a limit:</b> {data.decision.capped.join(', ')}</li>}
                <li><b>Dips:</b> {(['SPY', 'QQQ'] as const).map((k) => { const d = data.decision!.dip[k]; return `${k} ${d.held ? 'held' : 'not held'} (RSI ${d.rsi2.toFixed(0)}, score ${d.score.toFixed(0)})` }).join('; ')}</li>
                <li><b>Targets:</b> {Object.entries(data.decision.target_weights).map(([k, v]) => `${k} ${pct(v)}`).join(', ') || 'all cash'}</li>
              </ul>
            </section>
          )}

          <section className="panel">
            <h2>Orders</h2>
            {data.orders.length === 0 ? <p className="muted">None yet.</p> : (
              <div className="table-wrap plain-scroll"><table className="table">
                <thead><tr><th>Day</th><th>Order</th><th className="num">Fill</th><th className="num">Value</th><th className="num">Cost</th><th>Why</th></tr></thead>
                <tbody>{data.orders.map((o) => (
                  <tr key={o.day + o.fund}><td>{formatDay(o.day)}</td><td>{o.side === 'buy' ? 'Buy' : 'Sell'} {o.shares.toLocaleString('en-US')} <span className="sym">{o.fund}</span></td>
                    <td className="num">{formatMoney(o.fill)}</td><td className="num">{formatMoney(o.value)}</td><td className="num">{formatMoney(o.cost)}</td><td className="muted small">{o.why.join(', ')}</td></tr>
                ))}</tbody>
              </table></div>
            )}
          </section>

          <section className="panel">
            <h2>Audit files</h2>
            <div className="plain-files">{FILES.map(([f, label]) => <a key={f} className="btn btn-small" href={`/api/paper-41a/${f}`} download={`paper_41a_${f}`}>{label}</a>)}</div>
            {run && <p className="muted small plain-hash">Version {run.version} · rules fingerprint {run.config_hash}</p>}
          </section>
        </>
      )}
    </div>
  )
}

function Stat({ label, value, note, big, cls }: { label: string; value: string; note: string; big?: boolean; cls?: string }) {
  return (
    <div className={`stat ${big ? 'stat-big' : ''}`}>
      <span className="stat-label">{label}</span>
      <span className={`stat-value num ${cls ?? ''}`}>{value}</span>
      <span className="muted stat-note">{note}</span>
    </div>
  )
}
