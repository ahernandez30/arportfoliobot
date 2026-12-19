import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router'
import { api, ApiError } from '../api'
import { LABEL_WORD, money } from './logic'
import TaChart, { type Tool } from './TaChart'
import type { Detail, Drawing, Point, Row } from './types'
import './ta.css'

const REFRESH_MS = 5 * 60 * 1000
const COLORS = ['#f5b83d', '#5b9dff', '#c084fc', '#e6eaf0']

/** Technical Analysis: each watchlist stock on a daily chart with support/resistance and trendlines,
 * labelled Good, Medium or Bad as a buying position from a classic indicator score. */
export default function TaPage() {
  const [rows, setRows] = useState<Row[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [symbol, setSymbol] = useState<string | null>(null)

  const loadRows = useCallback(async () => {
    if (document.visibilityState !== 'visible') return
    try {
      const r = await api<{ rows: Row[] }>('GET', '/api/ta')
      setRows(r.rows)
      setError(null)
      setSymbol((s) => s ?? r.rows[0]?.symbol ?? null)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Could not load Technical Analysis.')
    }
  }, [])

  useEffect(() => {
    void loadRows()
    const t = window.setInterval(() => void loadRows(), REFRESH_MS)
    return () => window.clearInterval(t)
  }, [loadRows])

  return (
    <div className="page page-wide ta-page">
      <h1 className="page-title">Technical Analysis</h1>
      {error && (
        <p className="msg msg-error" role="alert">
          {error} {error.includes('Tradier') && <Link to="/config/keys">Open Config → Keys</Link>}
        </p>
      )}
      {rows && rows.length === 0 && (
        <div className="panel empty"><p>Your watchlist is empty. Add tickers to the Dashboard watchlist and they show up here.</p></div>
      )}
      {rows && rows.length > 0 && (
        <div className="ta-layout">
          <StockList rows={rows} symbol={symbol} onPick={setSymbol} />
          {symbol && <StockView key={symbol} symbol={symbol} />}
        </div>
      )}
      {!rows && !error && <p className="muted">Loading…</p>}
    </div>
  )
}

function LabelChip({ label, score }: { label?: Row['label']; score?: number }) {
  if (!label) return <span className="badge">—</span>
  return <span className={`ta-chip ta-${label}`}>{LABEL_WORD[label]}{score != null && <span className="num"> {score}</span>}</span>
}

function StockList({ rows, symbol, onPick }: { rows: Row[]; symbol: string | null; onPick: (s: string) => void }) {
  return (
    <section className="panel ta-list" aria-label="Watchlist labels">
      <ul>
        {rows.map((r) => (
          <li key={r.symbol}>
            <button className={r.symbol === symbol ? 'active' : ''} onClick={() => onPick(r.symbol)} aria-pressed={r.symbol === symbol}>
              <span className="ta-list-top">
                <span className="ta-sym">{r.symbol}</span>
                {r.last != null && <span className="num">{money(r.last)}</span>}
                {r.change_pct != null && <span className={`num ${r.change_pct >= 0 ? 'gain' : 'loss'}`}>{r.change_pct >= 0 ? '+' : ''}{r.change_pct.toFixed(2)}%</span>}
                <LabelChip label={r.label} score={r.score} />
              </span>
              {r.error ? <span className="muted ta-small">{r.error}</span> : (
                <span className="muted ta-small">
                  {r.prev_label && r.label && r.prev_label !== r.label && <strong className="ta-changed">Was {LABEL_WORD[r.prev_label]} yesterday. </strong>}
                  {r.reason}
                </span>
              )}
            </button>
          </li>
        ))}
      </ul>
    </section>
  )
}

function StockView({ symbol }: { symbol: string }) {
  const [data, setData] = useState<Detail | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [show, setShow] = useState({ levels: true, trend: true, mine: true })
  const [tool, setTool] = useState<Tool>('none')
  const [pending, setPending] = useState<Point | null>(null)
  const [color, setColor] = useState(COLORS[0])
  const [msg, setMsg] = useState<string | null>(null)

  const load = useCallback(async () => {
    if (document.visibilityState !== 'visible') return
    try {
      setData(await api<Detail>('GET', `/api/ta/${encodeURIComponent(symbol)}`))
      setError(null)
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Could not load the chart.')
    }
  }, [symbol])

  useEffect(() => {
    void load()
    const t = window.setInterval(() => void load(), REFRESH_MS)
    return () => window.clearInterval(t)
  }, [load])

  const setDrawings = (f: (d: Drawing[]) => Drawing[]) => setData((d) => (d ? { ...d, drawings: f(d.drawings) } : d))

  const save = async (kind: 'trend' | 'hline', points: Point[]) => {
    try {
      const d = await api<Drawing>('POST', '/api/ta/drawings', { symbol, kind, points, color })
      setDrawings((list) => [...list, d])
      setMsg(null)
    } catch (e) {
      setMsg(e instanceof ApiError ? e.message : 'Could not save the line.')
    }
  }

  const onPoint = (p: Point) => {
    if (tool === 'hline') {
      void save('hline', [p])
      setTool('none')
    } else if (tool === 'trend') {
      if (!pending) setPending(p)
      else if (pending.time === p.time) setMsg('Pick the second point on a different day.')
      else {
        void save('trend', [pending, p])
        setPending(null)
        setTool('none')
      }
    }
  }

  const pickTool = (t: Tool) => {
    setPending(null)
    setMsg(null)
    setTool(tool === t ? 'none' : t)
  }

  const remove = async (id: number) => {
    await api('DELETE', `/api/ta/drawings/${id}`).catch(() => {})
    setDrawings((list) => list.filter((d) => d.id !== id))
  }

  const clear = async () => {
    if (!window.confirm(`Delete all your lines on ${symbol}?`)) return
    await api('DELETE', `/api/ta/drawings?symbol=${encodeURIComponent(symbol)}`).catch(() => {})
    setDrawings(() => [])
  }

  if (error) return <section className="panel ta-main"><p className="msg msg-error">{error}</p></section>
  if (!data) return <section className="panel ta-main"><p className="muted">Loading {symbol}…</p></section>
  const a = data.analysis

  return (
    <div className="ta-main">
      <section className="panel ta-chart-panel">
        <div className="ta-toolbar">
          <h2>{symbol} <span className="muted ta-small">Daily</span></h2>
          <div className="ta-toggles">
            <label className="check"><input type="checkbox" checked={show.levels} onChange={(e) => setShow({ ...show, levels: e.target.checked })} /> Support/resistance</label>
            <label className="check"><input type="checkbox" checked={show.trend} onChange={(e) => setShow({ ...show, trend: e.target.checked })} /> Auto trendlines</label>
            <label className="check"><input type="checkbox" checked={show.mine} onChange={(e) => setShow({ ...show, mine: e.target.checked })} /> My lines</label>
          </div>
          <div className="ta-tools">
            <button className={`btn btn-small ${tool === 'trend' ? 'btn-primary' : ''}`} onClick={() => pickTool('trend')}>Draw trendline</button>
            <button className={`btn btn-small ${tool === 'hline' ? 'btn-primary' : ''}`} onClick={() => pickTool('hline')}>Horizontal line</button>
            <span className="ta-colors" role="radiogroup" aria-label="Line color">
              {COLORS.map((c) => (
                <button key={c} role="radio" aria-checked={color === c} aria-label={`Color ${c}`} className={`ta-color ${color === c ? 'on' : ''}`}
                  style={{ background: c }} onClick={() => setColor(c)} />
              ))}
            </span>
          </div>
        </div>
        {tool !== 'none' && (
          <p className="ta-hint">
            {tool === 'hline' ? 'Click the chart where the line goes.' : pending ? 'Click the second point.' : 'Click the first point of the trendline.'}
            {' '}<button className="linklike" onClick={() => pickTool(tool)}>Cancel</button>
          </p>
        )}
        {msg && <p className="msg msg-error">{msg}</p>}
        <TaChart bars={data.bars} levels={a.enough ? a.levels : []} trendlines={a.enough ? a.trendlines : []} drawings={data.drawings}
          show={show} tool={tool} pending={pending} onPoint={onPoint} />
        <div className="ta-legend muted ta-small">
          <span><i className="ta-key gain" /> support</span>
          <span><i className="ta-key loss" /> resistance</span>
          <span>×N = times the price turned there</span>
          <span>Dotted trendline = broken</span>
        </div>
        {data.drawings.length > 0 && (
          <div className="ta-mine">
            <span className="muted ta-small">My lines:</span>
            {data.drawings.map((d) => (
              <span key={d.id} className="ta-mine-item">
                <i className="ta-key" style={{ background: d.color || 'var(--paper)' }} />
                {d.kind === 'hline' ? money(d.points[0].price) : `Trend ${money(d.points[0].price)} → ${money(d.points[1].price)}`}
                <button className="linklike" aria-label="Delete line" onClick={() => void remove(d.id)}>✕</button>
              </span>
            ))}
            <button className="linklike" onClick={() => void clear()}>Delete all</button>
          </div>
        )}
      </section>
      <ScorePanel analysis={a} />
    </div>
  )
}

function ScorePanel({ analysis: a }: { analysis: Detail['analysis'] }) {
  if (!a.enough) return <section className="panel ta-score"><p className="muted">{a.message}</p></section>
  const i = a.indicators
  return (
    <section className="panel ta-score">
      <div className={`ta-verdict ta-${a.label}`}>
        <span className="ta-verdict-word">{LABEL_WORD[a.label]} buying position</span>
        <span className="num ta-verdict-score">{a.score}<span className="muted">/100</span></span>
      </div>
      <div className="ta-scale" aria-hidden="true">
        <span className="ta-scale-bad" /><span className="ta-scale-med" /><span className="ta-scale-good" />
        <i style={{ left: `${a.score}%` }} />
      </div>
      <p className="ta-reason">{a.prev_label && a.prev_label !== a.label && <strong>Changed from {LABEL_WORD[a.prev_label]} yesterday. </strong>}{a.reason}</p>
      <ul className="ta-parts">
        {a.parts.map((p) => (
          <li key={p.key}>
            <div className="ta-part-head"><span>{p.name}</span><span className="num">{p.points}/{p.max}</span></div>
            <div className="ta-bar"><span style={{ width: `${(p.points / p.max) * 100}%` }} /></div>
            <div className="muted ta-small">{p.why}</div>
          </li>
        ))}
        {a.stretched && <li className="ta-small loss">−10 for being stretched far above the 20-day average.</li>}
      </ul>
      <dl className="ta-facts">
        <div><dt>Support</dt><dd className="gain">{a.support ? money(a.support.price) : '—'}</dd></div>
        <div><dt>Resistance</dt><dd className="loss">{a.resistance ? money(a.resistance.price) : '—'}</dd></div>
        <div><dt>50-day avg</dt><dd>{money(i.sma50)}</dd></div>
        <div><dt>200-day avg</dt><dd>{money(i.sma200)}</dd></div>
        <div><dt>RSI (14)</dt><dd>{i.rsi ?? '—'}</dd></div>
        <div><dt>Daily range (ATR)</dt><dd>{money(i.atr)} <span className="muted">({i.atr_pct}%)</span></dd></div>
      </dl>
      <p className="muted ta-small">Good is 65 and up, Medium 40–64, Bad under 40. This is a technical read, not advice.</p>
    </section>
  )
}
