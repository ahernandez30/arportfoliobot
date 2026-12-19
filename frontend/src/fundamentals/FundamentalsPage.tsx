import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router'
import { api, ApiError } from '../api'
import type { WatchRow } from '../market/Watchlist'
import { ago, cap, daysUntil, INTERVALS, intervalLabel, KIND_LABEL, pct, plain, rangeSpot, toneWord } from './logic'
import type { Item, Kind, Listing, Sentiment, Snapshot, Status } from './types'
import './fundamentals.css'

const REFRESH_MS = 60_000

/** Fundamentals: a search during the day for news, analysts, earnings, filings, insider trades and coming
 * events on every watchlist ticker, each read by Claude as bullish, bearish or neutral. */
export default function FundamentalsPage() {
  const [data, setData] = useState<Listing | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [symbol, setSymbol] = useState('')
  const [kind, setKind] = useState<Kind | ''>('')
  const [sentiment, setSentiment] = useState<Sentiment | ''>('')
  const [prices, setPrices] = useState<Record<string, number | null>>({})

  const load = useCallback(async () => {
    if (document.visibilityState !== 'visible') return
    const q = new URLSearchParams()
    if (symbol) q.set('symbol', symbol)
    if (kind) q.set('kind', kind)
    if (sentiment) q.set('sentiment', sentiment)
    try {
      setData(await api<Listing>('GET', `/api/fundamentals${q.size ? `?${q}` : ''}`))
      setError(null)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Could not load Fundamentals.')
    }
  }, [symbol, kind, sentiment])

  useEffect(() => {
    void load()
    const t = window.setInterval(() => void load(), REFRESH_MS)
    return () => window.clearInterval(t)
  }, [load])

  useEffect(() => {
    api<{ rows: WatchRow[] }>('GET', '/api/market/watchlist')
      .then((r) => setPrices(Object.fromEntries(r.rows.map((row) => [row.symbol, row.last]))))
      .catch(() => {})
  }, [])

  const setStatus = (status: Status) => setData((d) => (d ? { ...d, status } : d))

  return (
    <div className="page page-wide fund-page">
      <h1 className="page-title">Fundamentals</h1>
      {error && <p className="msg msg-error" role="alert">{error}</p>}
      {!data ? (
        !error && <p className="muted">Loading…</p>
      ) : (
        <>
          <StatusBar status={data.status} onChange={setStatus} />
          {data.watchlist.length === 0 ? (
            <div className="panel empty"><p>Your watchlist is empty. Add tickers to the Dashboard watchlist and they show up here.</p></div>
          ) : (
            <>
              <div className="fund-cards">
                {data.watchlist.map((s) => (
                  <TickerCard key={s} symbol={s} snap={data.snapshots[s]} tone={data.tone_7d[s]} last={prices[s] ?? null}
                    active={symbol === s} onPick={() => setSymbol(symbol === s ? '' : s)} />
                ))}
              </div>
              <div className="fund-cols">
                <Upcoming items={data.upcoming} undated={data.undated_events} />
                <Feed items={data.items} watchlist={data.watchlist} symbol={symbol} kind={kind} sentiment={sentiment}
                  setSymbol={setSymbol} setKind={setKind} setSentiment={setSentiment} />
              </div>
            </>
          )}
        </>
      )}
    </div>
  )
}

function StatusBar({ status, onChange }: { status: Status; onChange: (s: Status) => void }) {
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const r = status.last_result
  const save = async (body: Partial<Pick<Status, 'enabled' | 'interval_minutes'>>) => {
    setBusy(true)
    try {
      onChange(await api<Status>('PATCH', '/api/fundamentals/config', body))
      setErr(null)
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : 'Could not save.')
    } finally {
      setBusy(false)
    }
  }
  const runNow = async () => {
    setBusy(true)
    try {
      onChange(await api<Status>('POST', '/api/fundamentals/run'))
      setErr(null)
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : 'Could not start the search.')
    } finally {
      setBusy(false)
    }
  }
  const errors = [...(r.error ? [r.error] : []), ...(r.errors ?? [])]
  return (
    <section className="panel fund-status">
      <div className="fund-status-row">
        <div className="fund-status-main">
          <span className={`badge ${status.enabled ? 'badge-on' : 'badge-off'}`}>{status.enabled ? 'Searching' : 'Paused'}</span>
          <span>
            Last search <strong>{ago(status.last_run_at)}</strong>
            {r.ok && r.at && <span className="muted"> · {r.new ?? 0} new, {r.summarized ?? 0} read by Claude, {r.tickers ?? 0} tickers</span>}
          </span>
          {r.requested && <span className="badge badge-accent">Starting within a minute</span>}
        </div>
        <div className="fund-status-ctrl">
          <label className="fund-inline">
            <span className="muted">Every</span>
            <select className="select" value={status.interval_minutes} disabled={busy}
              onChange={(e) => void save({ interval_minutes: Number(e.target.value) })}>
              {INTERVALS.map((m) => <option key={m} value={m}>{intervalLabel(m)}</option>)}
            </select>
          </label>
          <button className="btn" disabled={busy} onClick={() => void save({ enabled: !status.enabled })}>
            {status.enabled ? 'Pause' : 'Resume'}
          </button>
          <button className="btn btn-primary" disabled={busy || !status.keys.finnhub || r.requested} onClick={() => void runNow()}>
            Run now
          </button>
        </div>
      </div>
      <p className="muted fund-small">Runs on market days from 9:30 AM to 4:05 PM New York time. Run now works at any hour.</p>
      {!status.keys.finnhub && (
        <p className="msg msg-warn">Add your Finnhub key in <Link to="/config/keys">Config → Keys</Link> to start the search.</p>
      )}
      {status.keys.finnhub && !status.keys.anthropic && (
        <p className="msg msg-warn">Add your Claude API key in <Link to="/config/keys">Config → Keys</Link> to get summaries and the bullish/bearish read.</p>
      )}
      {errors.map((e) => <p key={e} className="msg msg-error">{e}</p>)}
      {r.note && status.keys.anthropic && <p className="muted fund-small">{r.note}</p>}
      {err && <p className="msg msg-error">{err}</p>}
    </section>
  )
}

function TickerCard({ symbol, snap, tone, last, active, onPick }: {
  symbol: string; snap?: Snapshot; tone?: Record<Sentiment, number>; last: number | null; active: boolean; onPick: () => void
}) {
  const m = snap?.metrics ?? {}
  const t = toneWord(tone)
  const ne = snap?.next_earnings
  const le = snap?.last_earnings
  const c = snap?.consensus
  const pt = snap?.price_target
  const spot = rangeSpot(m.low_52w, m.high_52w, last ?? undefined)
  const days = ne ? daysUntil(ne.date) : null
  return (
    <button className={`panel fund-card ${active ? 'active' : ''}`} onClick={onPick} aria-pressed={active}>
      <div className="fund-card-head">
        <span className="fund-sym">{symbol}</span>
        {last != null && <span className="num">${plain(last)}</span>}
        <span className={`fund-tone ${t.cls}`}>{t.word}</span>
      </div>
      {!snap ? (
        <p className="muted fund-small">No data yet. It fills in after the next search.</p>
      ) : (
        <dl className="fund-facts">
          <div><dt>Next earnings</dt><dd>{ne ? <>{ne.date}{days != null && days >= 0 && <span className="muted"> · {days}d</span>}</> : '—'}</dd></div>
          <div><dt>Last EPS surprise</dt><dd className={le?.surprisePercent == null ? '' : le.surprisePercent >= 0 ? 'gain' : 'loss'}>{pct(le?.surprisePercent)}</dd></div>
          <div><dt>Analysts</dt><dd>{c ? <><span className="gain">{c.buys ?? c.buy}</span> buy / {c.hold} / <span className="loss">{c.sells ?? c.sell}</span> sell</> : '—'}</dd></div>
          <div><dt>Price target</dt><dd>{pt?.targetMean != null ? `$${plain(pt.targetMean, 0)}` : '—'}</dd></div>
          <div><dt>P/E</dt><dd>{plain(m.pe, 1)}</dd></div>
          <div><dt>Market cap</dt><dd>{cap(m.market_cap_m)}</dd></div>
          <div><dt>Revenue growth</dt><dd>{pct(m.revenue_growth)}</dd></div>
          <div><dt>Net margin</dt><dd>{m.net_margin == null ? '—' : `${m.net_margin.toFixed(1)}%`}</dd></div>
        </dl>
      )}
      {m.low_52w != null && m.high_52w != null && (
        <div className="fund-range" title="Where the price sits in its 52-week range">
          <span className="num">{plain(m.low_52w, 0)}</span>
          <span className="fund-range-bar">{spot != null && <span className="fund-range-dot" style={{ left: `${spot * 100}%` }} />}</span>
          <span className="num">{plain(m.high_52w, 0)}</span>
        </div>
      )}
      {tone && <div className="fund-small muted">7 days: {tone.bullish} bullish · {tone.bearish} bearish · {tone.neutral} neutral</div>}
    </button>
  )
}

function Upcoming({ items, undated }: { items: Item[]; undated: Item[] }) {
  return (
    <section className="panel fund-upcoming">
      <h2>Coming up</h2>
      {items.length === 0 && undated.length === 0 ? (
        <p className="muted">No dated events yet. Earnings dates, product launches and other events show here as they are found.</p>
      ) : (
        <ol className="fund-timeline">
          {items.map((it) => {
            const d = it.event_date ? daysUntil(it.event_date) : null
            return (
              <li key={it.id}>
                <div className="fund-when"><span className="num">{it.event_date}</span>{d != null && <span className="muted">{d === 0 ? 'today' : `in ${d}d`}</span>}</div>
                <div><span className="fund-chip-sym">{it.symbol}</span> {it.title}</div>
              </li>
            )
          })}
        </ol>
      )}
      {undated.length > 0 && (
        <>
          <h3>Mentioned, no date yet</h3>
          <ul className="fund-undated">
            {undated.map((it) => <li key={it.id}><span className="fund-chip-sym">{it.symbol}</span> {it.title}</li>)}
          </ul>
        </>
      )}
    </section>
  )
}

const KINDS: Kind[] = ['news', 'rating', 'earnings', 'filing', 'insider', 'event']

function Feed({ items, watchlist, symbol, kind, sentiment, setSymbol, setKind, setSentiment }: {
  items: Item[]; watchlist: string[]; symbol: string; kind: Kind | ''; sentiment: Sentiment | ''
  setSymbol: (s: string) => void; setKind: (k: Kind | '') => void; setSentiment: (s: Sentiment | '') => void
}) {
  return (
    <section className="panel fund-feed">
      <div className="fund-feed-head">
        <h2>Feed</h2>
        <div className="fund-filters">
          <select className="select" aria-label="Ticker" value={symbol} onChange={(e) => setSymbol(e.target.value)}>
            <option value="">All tickers</option>
            {watchlist.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
          <select className="select" aria-label="Type" value={kind} onChange={(e) => setKind(e.target.value as Kind | '')}>
            <option value="">All types</option>
            {KINDS.map((k) => <option key={k} value={k}>{KIND_LABEL[k]}</option>)}
          </select>
          <select className="select" aria-label="Read" value={sentiment} onChange={(e) => setSentiment(e.target.value as Sentiment | '')}>
            <option value="">Any read</option>
            <option value="bullish">Bullish</option>
            <option value="bearish">Bearish</option>
            <option value="neutral">Neutral</option>
          </select>
        </div>
      </div>
      {items.length === 0 ? (
        <p className="muted">Nothing here yet.</p>
      ) : (
        <ul className="fund-items">
          {items.map((it) => <FeedItem key={it.id} it={it} />)}
        </ul>
      )}
    </section>
  )
}

function FeedItem({ it }: { it: Item }) {
  const [open, setOpen] = useState(false)
  const text = it.summary || it.body
  return (
    <li className={`fund-item ${it.importance && it.importance >= 4 ? 'big' : ''}`}>
      <div className="fund-item-meta">
        <span className="fund-chip-sym">{it.symbol}</span>
        <span className="badge">{KIND_LABEL[it.kind]}</span>
        {it.sentiment && <span className={`badge sent-${it.sentiment}`}>{it.sentiment}</span>}
        {it.importance != null && it.importance >= 4 && <span className="badge badge-accent">Important</span>}
        <span className="muted fund-small">{ago(it.published_at)}{it.source && ` · ${it.source}`}</span>
      </div>
      <div className="fund-item-title">
        {it.url ? <a href={it.url} target="_blank" rel="noreferrer noopener">{it.title}</a> : it.title}
      </div>
      {text && (
        <p className={`fund-item-text ${open ? 'open' : ''}`} onClick={() => setOpen((o) => !o)}>
          {it.summary ? text : <span className="muted">{text}</span>}
        </p>
      )}
    </li>
  )
}
