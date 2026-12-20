import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router'
import { api, ApiError } from '../api'
import { formatMoney } from '../money'
import type { Check, Config, LeapsData, Position, Row } from './types'
import './leaps.css'

const REFRESH_MS = 60_000

/** LEAPS: long-dated calls bought on paper from the cash pile when a stock pulls back into a buy zone on
 * low or falling IV; closed on a local top, high IV or a confirmed breakdown; rolled at 90 days if acceptable. */
export default function LeapsPage() {
  const [data, setData] = useState<LeapsData | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    if (document.visibilityState !== 'visible') return
    try {
      setData(await api<LeapsData>('GET', '/api/leaps'))
      setError(null)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Could not load LEAPS.')
    }
  }, [])

  useEffect(() => {
    void load()
    const t = window.setInterval(() => void load(), REFRESH_MS)
    return () => window.clearInterval(t)
  }, [load])

  const runNow = async () => {
    setBusy(true)
    try {
      await api('POST', '/api/leaps/run')
      await load()
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Could not run the engine.')
    } finally {
      setBusy(false)
    }
  }

  const rows = Object.values(data?.config.last_result.rows ?? {}).sort((a, b) => Number(b.ready) - Number(a.ready) || (b.pullback?.pct ?? 0) - (a.pullback?.pct ?? 0))
  const open = data?.positions.filter((p) => p.status === 'open') ?? []
  const closed = data?.positions.filter((p) => p.status === 'closed') ?? []

  return (
    <div className="page page-wide leaps-page">
      <div className="page-head">
        <h1 className="page-title">LEAPS</h1>
        <span className="badge">Paper</span>
      </div>
      <p className="muted leaps-intro">Long-dated calls from your cash pile. Buys when a stock pulls back into a buy zone with IV low or falling;
        closes on a local top, IV near its 1-year high, or a confirmed breakdown under support; rolls at 90 days left only if acceptable.</p>
      {error && <p className="msg msg-error" role="alert">{error}</p>}
      {data && !data.has_key && <p className="msg msg-warn">Add your Tradier key in <Link to="/config/keys">Config → Keys</Link>.</p>}
      {!data && !error && <p className="muted">Loading…</p>}
      {data && (
        <>
          <Settings config={data.config} onSaved={(c) => setData({ ...data, config: { ...data.config, ...c } })} />
          <div className="totals leaps-totals">
            <Stat label="Pile cash" value={formatMoney(data.totals.pile_cash)} note="not in a trade" />
            <Stat label="In LEAPS" value={formatMoney(data.totals.in_trades)} note={`${data.totals.open} open`} />
            <Stat label="Pile total" value={formatMoney(data.totals.pile_total)} big />
            <Stat label="Closed result" value={formatMoney(data.totals.closed_result, true)} note={`${data.totals.wins} of ${data.totals.closed} won`}
              cls={data.totals.closed_result >= 0 ? 'gain' : 'loss'} />
          </div>

          <section className="panel">
            <div className="leaps-head">
              <h2>Watchlist</h2>
              <span className="muted small">{data.config.last_run_at ? `Checked ${new Date(data.config.last_run_at).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}${data.config.last_result.traded ? '' : ' (looking only)'}` : 'Not checked yet'}</span>
              <button className="btn btn-small" disabled={busy || !data.has_key} onClick={() => void runNow()}>{busy ? 'Checking…' : 'Check now'}</button>
            </div>
            {rows.length === 0 ? <p className="muted">Press Check now, or wait for the engine's next pass (every 15 minutes in market hours while it's on).</p> : (
              <div className="table-wrap">
                <table className="table leaps-table">
                  <thead><tr><th>Stock</th><th className="num">Pullback</th><th>Checks</th><th>Would buy</th><th className="num">Size</th></tr></thead>
                  <tbody>{rows.map((r) => <WatchRow key={r.symbol} r={r} />)}</tbody>
                </table>
              </div>
            )}
            {(data.config.last_result.errors ?? []).map((e) => <p key={e} className="msg msg-error small">{e}</p>)}
          </section>

          <section className="panel">
            <h2>Open LEAPS</h2>
            {open.length === 0 ? <p className="muted">None open.</p> : (
              <div className="table-wrap">
                <table className="table leaps-table">
                  <thead><tr><th>Contract</th><th className="num">Qty</th><th className="num">Paid</th><th className="num">Now</th><th className="num">Value</th>
                    <th className="num">Result</th><th className="num">Days</th><th className="num">Support</th><th /></tr></thead>
                  <tbody>{open.map((p) => <OpenRow key={p.id} p={p} onClosed={load} />)}</tbody>
                </table>
              </div>
            )}
          </section>

          {closed.length > 0 && (
            <section className="panel">
              <h2>Closed</h2>
              <div className="table-wrap">
                <table className="table leaps-table">
                  <thead><tr><th>Contract</th><th className="num">Qty</th><th className="num">Paid</th><th className="num">Sold</th><th className="num">Result</th><th>Why</th></tr></thead>
                  <tbody>{closed.map((p) => (
                    <tr key={p.id}>
                      <td><strong>{p.symbol}</strong> <span className="muted small">{p.contract}</span>{p.rolls > 0 && <span className="badge">rolled {p.rolls}×</span>}</td>
                      <td className="num">{p.qty}</td><td className="num">{formatMoney(p.invested)}</td><td className="num">{formatMoney(p.returned)}</td>
                      <td className={`num ${(p.result ?? 0) >= 0 ? 'gain' : 'loss'}`}>{formatMoney(p.result, true)} <span className="small">{p.result_pct != null ? `${p.result_pct}%` : ''}</span></td>
                      <td className="small">{p.exit_reason}</td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>
            </section>
          )}

          <section className="panel">
            <h2>Log</h2>
            {data.events.length === 0 ? <p className="muted">No trades yet.</p> : (
              <ul className="leaps-log">
                {data.events.map((e) => (
                  <li key={e.id}>
                    <span className={`badge kind-${e.kind}`}>{e.kind}</span>
                    <span className="muted small">{new Date(e.at).toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })}</span>
                    <span>{e.text}</span>
                    {e.checks.length > 0 && <details className="why"><summary>Why</summary><Checks checks={e.checks} /></details>}
                  </li>
                ))}
              </ul>
            )}
          </section>
        </>
      )}
    </div>
  )
}

function Stat({ label, value, note, big, cls = '' }: { label: string; value: string; note?: string; big?: boolean; cls?: string }) {
  return (
    <div className={`stat ${big ? 'stat-big' : ''}`}>
      <span className="stat-label">{label}</span>
      <span className={`stat-value num ${cls}`}>{value}</span>
      {note && <span className="muted stat-note">{note}</span>}
    </div>
  )
}

function Settings({ config, onSaved }: { config: Config; onSaved: (c: Partial<Config>) => void }) {
  const [f, setF] = useState({ pile_cash: String(config.pile_cash), base_pct: String(config.base_pct), max_pct: String(config.max_pct), max_open: String(config.max_open) })
  const [msg, setMsg] = useState<string | null>(null)
  const save = async (extra: Partial<Config> = {}) => {
    try {
      const c = await api<Config>('PATCH', '/api/leaps/config', {
        pile_cash: Number(f.pile_cash) || 0, base_pct: Number(f.base_pct), max_pct: Number(f.max_pct), max_open: Number(f.max_open), ...extra,
      })
      onSaved(c)
      setMsg('Saved.')
    } catch (e) {
      setMsg(e instanceof ApiError ? e.message : 'Could not save.')
    }
  }
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value.replace(/[^0-9.]/g, '') })
  return (
    <section className="panel leaps-settings">
      <div className="leaps-switch">
        <span className={`badge ${config.enabled ? 'badge-on' : 'badge-off'}`}>{config.enabled ? 'Engine on (paper)' : 'Engine off'}</span>
        <button className={`btn ${config.enabled ? '' : 'btn-primary'}`} onClick={() => void save({ enabled: !config.enabled })}>{config.enabled ? 'Turn off' : 'Turn on'}</button>
        <span className="muted small">On: it checks every 15 minutes in market hours and trades on paper at the bid and ask.</span>
      </div>
      <div className="leaps-fields">
        <label className="field"><span className="field-label">Cash pile ($, paper)</span><input className="input num" value={f.pile_cash} onChange={set('pile_cash')} /></label>
        <label className="field"><span className="field-label">Base size (% of pile)</span><input className="input num" value={f.base_pct} onChange={set('base_pct')} /></label>
        <label className="field"><span className="field-label">Cap (% of pile)</span><input className="input num" value={f.max_pct} onChange={set('max_pct')} /></label>
        <label className="field"><span className="field-label">Most open at once</span><input className="input num" value={f.max_open} onChange={set('max_open')} /></label>
        <button className="btn" onClick={() => void save()}>Save</button>
        {msg && <span className="muted small">{msg}</span>}
      </div>
      <p className="muted small">Each buy starts at the base size and grows with how deep the pullback is (up to double at a 20% pullback) and how low IV is (up to +50%), never past the cap.</p>
    </section>
  )
}

function Dots({ checks }: { checks: Check[] }) {
  return <span className="leaps-dots">{checks.map((k) => <i key={k.key} title={`${k.name}: ${k.pass ? 'pass' : 'fail'}`} className={k.pass ? 'p' : k.unknown ? 'u' : 'f'} />)}</span>
}

function Checks({ checks }: { checks: Check[] }) {
  return (
    <ul className="leaps-checks">
      {checks.map((k) => (
        <li key={k.key} className={k.pass ? 'p' : k.unknown ? 'u' : 'f'}><span className="mark">{k.pass ? '✓' : k.unknown ? '?' : '✗'}</span><b>{k.name}</b> <span className="muted">{k.text}</span></li>
      ))}
    </ul>
  )
}

function WatchRow({ r }: { r: Row }) {
  const [open, setOpen] = useState(false)
  const word = r.held ? 'Held' : r.ready ? 'Ready' : 'Waiting'
  return (
    <>
      <tr className="leaps-row" onClick={() => setOpen((o) => !o)}>
        <td><strong>{r.symbol}</strong> {r.spot != null && <span className="muted small">{formatMoney(r.spot)}</span>}</td>
        <td className="num">{r.pullback?.pct != null ? `${r.pullback.pct.toFixed(1)}%` : '—'}</td>
        <td><Dots checks={r.checks} /> <b className={`leaps-word ${r.held ? 'held' : r.ready ? 'ready' : ''}`}>{word}</b></td>
        <td className="small">{r.contract ? `${r.contract.label} · ${r.contract.otm_pct}% OTM · ${r.contract.dte}d · ask ${r.contract.ask.toFixed(2)}` : <span className="muted">{r.note ?? '—'}</span>}</td>
        <td className="num">{r.size_pct != null ? `${r.size_pct}%` : '—'}</td>
      </tr>
      {open && <tr><td colSpan={5}><Checks checks={r.checks} />{r.note && <p className="muted small">{r.note}</p>}</td></tr>}
    </>
  )
}

function OpenRow({ p, onClosed }: { p: Position; onClosed: () => void }) {
  const close = async () => {
    if (!window.confirm(`Close ${p.qty} × ${p.contract} on paper at the bid now?`)) return
    await api('POST', `/api/leaps/positions/${p.id}/close`).catch(() => {})
    onClosed()
  }
  return (
    <tr>
      <td><strong>{p.symbol}</strong> <span className="muted small">{p.contract}</span>{p.rolls > 0 && <span className="badge">rolled {p.rolls}×</span>}</td>
      <td className="num">{p.qty}</td>
      <td className="num">{p.entry_price.toFixed(2)}</td>
      <td className="num">{p.bid != null && p.ask != null ? `${p.bid.toFixed(2)} / ${p.ask.toFixed(2)}` : '—'}</td>
      <td className="num">{formatMoney(p.value)}</td>
      <td className={`num ${(p.result ?? 0) >= 0 ? 'gain' : 'loss'}`}>{formatMoney(p.result, true)} <span className="small">{p.result_pct != null ? `${p.result_pct}%` : ''}</span></td>
      <td className={`num ${p.dte <= 90 ? 'warn' : ''}`}>{p.dte}</td>
      <td className="num">{p.support != null ? formatMoney(p.support) : '—'}</td>
      <td><button className="btn btn-small" onClick={() => void close()}>Close</button></td>
    </tr>
  )
}
