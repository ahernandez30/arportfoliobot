import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router'
import { api, ApiError } from '../api'
import type { Action, Check, Checklist, DecisionData, GroupRow, StockRow, Verdict } from './types'
import './decision.css'

const REFRESH_MS = 5 * 60 * 1000
const ACTION_WORD: Record<Action, string> = { swap: 'Swap', roll: 'Roll', hold: 'Hold', reduce: 'Reduce' }
const SCALE: Verdict[] = ['strong_avoid', 'avoid', 'wait', 'buy', 'strong_buy']

/** Decision: one verdict per watchlist stock and per Option Charts group, from the other tabs, with
 * Claude's plain-English explanation of each. */
export default function DecisionPage() {
  const [data, setData] = useState<DecisionData | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [explaining, setExplaining] = useState(false)
  const [explainError, setExplainError] = useState<string | null>(null)
  const asked = useRef('')

  const explain = useCallback(async () => {
    setExplaining(true)
    try {
      const r = await api<{ notes: Record<string, string>; error: string | null }>('POST', '/api/decision/explain')
      setData((d) => (d ? { ...d, notes: r.notes } : d))
      setExplainError(r.error)
    } catch (e) {
      setExplainError(e instanceof ApiError ? e.message : 'Could not get the explanations.')
    } finally {
      setExplaining(false)
    }
  }, [])

  const load = useCallback(async () => {
    if (document.visibilityState !== 'visible') return
    try {
      const d = await api<DecisionData>('GET', '/api/decision')
      setData(d)
      setError(null)
      // Ask Claude once for any verdict without an explanation yet.
      const missing = [...d.stocks, ...d.groups].map((r) => r.note_key).filter((k): k is string => !!k && !d.notes[k])
      const sig = missing.join('|')
      if (d.keys.anthropic && missing.length && asked.current !== sig) {
        asked.current = sig
        void explain()
      }
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Could not load the Decision tab.')
    }
  }, [explain])

  useEffect(() => {
    void load()
    const t = window.setInterval(() => void load(), REFRESH_MS)
    return () => window.clearInterval(t)
  }, [load])

  return (
    <div className="page page-wide dec-page">
      <h1 className="page-title">Decision</h1>
      {error && <p className="msg msg-error" role="alert">{error}</p>}
      {!data && !error && <p className="muted">Gathering every tab…</p>}
      {data && (
        <>
          <KeyNotes keys={data.keys} />
          {data.detail && <p className="msg msg-warn">{data.detail}</p>}
          {explainError && <p className="msg msg-warn">{explainError}</p>}

          <section className="dec-section">
            <div className="dec-head">
              <h2>Stocks</h2>
              <span className="muted dec-small">60% Technical Analysis + 40% Fundamentals · updated {new Date(data.as_of).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}</span>
            </div>
            {data.stocks.length === 0 ? (
              <div className="panel empty"><p>Your watchlist is empty. Add tickers on the Dashboard.</p></div>
            ) : (
              <div className="dec-stocks">
                {data.stocks.map((s) => <StockCard key={s.symbol} s={s} note={s.note_key ? data.notes[s.note_key] : undefined} writing={explaining && data.keys.anthropic} />)}
              </div>
            )}
          </section>

          <section className="dec-section">
            <div className="dec-head">
              <h2>Option groups</h2>
              <span className="muted dec-small">From Option Charts, checked against each stock's verdict</span>
            </div>
            {data.groups.length === 0 ? (
              <div className="panel empty"><p>No active groups. Make one in <Link to="/option-charts">Option Charts</Link>.</p></div>
            ) : (
              <div className="dec-groups">
                {data.groups.map((g) => <GroupCard key={g.id} g={g} note={g.note_key ? data.notes[g.note_key] : undefined} writing={explaining && data.keys.anthropic} />)}
              </div>
            )}
          </section>
          <p className="muted dec-small">Verdicts come from a fixed formula on the data in the other tabs; Claude only explains them. This is a technical and fundamental read, not financial advice.</p>
        </>
      )}
    </div>
  )
}

function KeyNotes({ keys }: { keys: DecisionData['keys'] }) {
  const missing = [
    !keys.tradier && 'Tradier (prices and charts)',
    !keys.finnhub && 'Finnhub (fundamentals)',
    !keys.anthropic && 'Claude API (explanations)',
  ].filter(Boolean)
  if (!missing.length) return null
  return <p className="msg msg-warn">Missing keys: {missing.join(', ')}. Add them in <Link to="/config/keys">Config → Keys</Link>; the verdicts use whatever data is there.</p>
}

function Note({ text, writing }: { text?: string; writing: boolean }) {
  if (text) return <p className="dec-note"><span className="dec-claude">Claude</span>{text}</p>
  if (writing) return <p className="dec-note muted">Claude is writing the explanation…</p>
  return null
}

function StockCard({ s, note, writing }: { s: StockRow; note?: string; writing: boolean }) {
  const [open, setOpen] = useState(false)
  if (!s.verdict) {
    return (
      <article className="panel dec-card">
        <div className="dec-card-head"><span className="dec-sym">{s.symbol}</span><span className="badge">No verdict</span></div>
        <p className="muted dec-small">{s.message}</p>
      </article>
    )
  }
  const t = s.technical
  const f = s.fundamental
  return (
    <article className={`panel dec-card dec-${s.verdict}`}>
      <div className="dec-card-head">
        <span className="dec-sym">{s.symbol}</span>
        {!s.in_watchlist && <span className="badge">From Option Charts</span>}
        <span className="dec-verdict">{s.word}</span>
      </div>
      <div className="dec-scale" aria-label={`Score ${s.score} of 100`}>
        {SCALE.map((v) => <span key={v} className={`seg seg-${v} ${v === s.verdict ? 'on' : ''}`} />)}
        <i style={{ left: `${s.score}%` }} />
      </div>
      <div className="dec-scores">
        <span><span className="num dec-big">{s.score}</span><span className="muted">/100</span></span>
        {t && <Link to="/technical" className="dec-sub">Technical <strong className="num">{t.score}</strong></Link>}
        {f && <Link to="/fundamentals" className="dec-sub">Fundamentals <strong className="num">{f.score}</strong></Link>}
      </div>
      {s.flags?.map((x) => <p key={x} className="dec-flag">{x}</p>)}
      <Note text={note} writing={writing} />
      <button className="linklike" onClick={() => setOpen((o) => !o)} aria-expanded={open}>{open ? 'Hide' : 'Show'} the breakdown</button>
      {open && (
        <div className="dec-breakdown">
          {t && (
            <div>
              <div className="dec-part-head"><span>Technical Analysis</span><span className="num">{t.score}/100 · {t.label}</span></div>
              <p className="muted dec-small">{t.reason}</p>
            </div>
          )}
          {f?.parts.map((p) => (
            <div key={p.key}>
              <div className="dec-part-head"><span>{p.name}</span><span className="num">{p.missing ? 'no data' : `${p.points}/${p.max}`}</span></div>
              <div className="dec-bar"><span className={p.missing ? 'missing' : ''} style={{ width: `${(p.points / p.max) * 100}%` }} /></div>
              <p className="muted dec-small">{p.why}</p>
            </div>
          ))}
          <p className="muted dec-small">{s.basis}.</p>
        </div>
      )}
    </article>
  )
}

function GroupCard({ g, note, writing }: { g: GroupRow; note?: string; writing: boolean }) {
  return (
    <article className={`panel dec-group act-${g.action ?? 'none'}`}>
      <div className="dec-card-head">
        <span className="dec-action">{g.action ? ACTION_WORD[g.action] : '—'}</span>
        <span className="dec-gname">{g.name}</span>
        <Link to="/option-charts" className="dec-small dec-open">Open in Option Charts</Link>
      </div>
      <p className="dec-gtitle">{g.title}</p>
      {g.action && (
        <div className="dec-gfacts muted dec-small">
          {g.dte != null && <span>{g.dte} days left</span>}
          {g.iv_rank != null && <span>IV rank {Math.round(g.iv_rank)}</span>}
          {g.edge != null && <span>Best swap edge {g.edge < 0 ? '-' : ''}${Math.abs(Math.round(g.edge)).toLocaleString()}</span>}
        </div>
      )}
      <ul className="dec-reasons">
        {g.reasons.map((r, i) => <li key={i} className={`tone-${r.tone}`}>{r.text}</li>)}
      </ul>
      {g.checklists.length > 0 && (
        <div className="dec-checklists">
          <div className="dec-small muted">Possible switches from {g.held}</div>
          {g.checklists.map((c) => <SwitchRow key={c.leg} c={c} />)}
        </div>
      )}
      {g.home_checks.length > 0 && (
        <div className={`dec-home ${g.home_ok ? 'ok' : 'bad'}`}>
          <div className="dec-switch-head">
            <span>Home contract {g.home_label}</span>
            <span className={`dec-ready ${g.home_ok ? 'yes' : 'no'}`}>{g.home_ok ? 'Qualifies' : "Doesn't qualify"}</span>
          </div>
          <Checks checks={g.home_checks} />
        </div>
      )}
      <Note text={note} writing={writing} />
    </article>
  )
}

const DIR_WORD = { away: 'Swap to', home: 'Return home to', across: 'Swap across to' } as const

function SwitchRow({ c }: { c: Checklist }) {
  const [open, setOpen] = useState(false)
  return (
    <div className={`dec-switch ${c.all_pass ? 'ready' : ''}`}>
      <button className="dec-switch-head" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
        <span>{c.direction ? DIR_WORD[c.direction] : 'Switch to'} <strong>{c.label}</strong></span>
        {c.edge != null && <span className="num muted">{c.edge < 0 ? '-' : ''}${Math.abs(Math.round(c.edge)).toLocaleString()}</span>}
        <span className="dec-pills" aria-hidden="true">
          {c.checks.map((k) => <i key={k.key} title={`${k.name}: ${k.pass ? 'pass' : 'fail'}`} className={k.pass ? 'p' : k.unknown ? 'u' : 'f'} />)}
        </span>
        <span className={`dec-ready ${c.all_pass ? 'yes' : 'no'}`}>{c.all_pass ? 'Ready' : `Blocked: ${c.blocked_by.join(', ')}`}</span>
      </button>
      {open && <Checks checks={c.checks} />}
    </div>
  )
}

function Checks({ checks }: { checks: Check[] }) {
  return (
    <ul className="dec-checks">
      {checks.map((k) => (
        <li key={k.key} className={k.pass ? 'p' : k.unknown ? 'u' : 'f'}>
          <span className="dec-mark">{k.pass ? '✓' : k.unknown ? '?' : '✗'}</span>
          <strong>{k.name}</strong> <span className="muted">{k.text}</span>
        </li>
      ))}
    </ul>
  )
}
