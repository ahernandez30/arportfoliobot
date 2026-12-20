import type { Checklist } from '../decision/types'

/** The five switch checks from the Decision tab, as dots and a word. */
export function CheckDots({ c }: { c?: Checklist }) {
  if (!c) return <span className="muted small">checking…</span>
  return (
    <span className="switch-dots" title={c.checks.map((k) => `${k.name}: ${k.pass ? 'pass' : 'fail'}`).join('\n')}>
      {c.checks.map((k) => <i key={k.key} className={k.pass ? 'p' : k.unknown ? 'u' : 'f'} />)}
      <b className={c.all_pass ? 'ready' : 'blocked'}>{c.all_pass ? 'Ready' : 'Blocked'}</b>
    </span>
  )
}

export function CheckList({ c }: { c?: Checklist }) {
  if (!c) return null
  return (
    <ul className="switch-checks">
      {c.checks.map((k) => (
        <li key={k.key} className={k.pass ? 'p' : k.unknown ? 'u' : 'f'}>
          <span className="mark">{k.pass ? '✓' : k.unknown ? '?' : '✗'}</span><b>{k.name}</b> <span className="muted">{k.text}</span>
        </li>
      ))}
    </ul>
  )
}
