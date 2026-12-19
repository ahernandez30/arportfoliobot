import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router'
import { api } from '../api'
import { StatusLine } from '../config/common'
import { useAction } from '../config/hooks'
import { disablePush, enablePush, pushState, type PushState } from './push'

type Item = { id: number; kind: string; title: string; body: string; url: string; read: boolean; delivery: { push?: string; email?: string }; created_at: string }
type Status = { unread: number; push_devices: number; email_from: string | null; email_to: string; items: Item[]; test?: { push: string; email: string } }

const PUSH_TEXT: Record<PushState, string> = {
  unsupported: 'This browser cannot receive push notifications.',
  'needs-install': 'On iPhone, first add this site to your Home Screen (Share → Add to Home Screen), open it from there, then turn notifications on.',
  denied: 'Notifications are blocked for this site in this browser. Allow them in the browser settings, then come back.',
  off: 'Off on this device.',
  on: 'On for this device.',
}

/** Where alerts go: push to this device, email from Gmail, and the latest ones sent. */
export default function NotificationsPanel() {
  const [status, setStatus] = useState<Status | null>(null)
  const [push, setPush] = useState<PushState | null>(null)
  const [open, setOpen] = useState(false)
  const action = useAction()

  const load = useCallback(async () => {
    setStatus(await api<Status>('GET', '/api/notifications'))
    setPush(await pushState())
  }, [])
  useEffect(() => {
    void load().catch(() => undefined)
    const t = window.setInterval(() => { if (document.visibilityState === 'visible') void load().catch(() => undefined) }, 30_000)
    return () => window.clearInterval(t)
  }, [load])

  async function togglePush() {
    await action.run(async () => {
      if (push === 'on') await disablePush()
      else await enablePush()
      await load()
    }, push === 'on' ? 'Push turned off for this device.' : 'Push is on for this device.')
  }
  async function test() {
    await action.run(async () => {
      const s = await api<Status>('POST', '/api/notifications/test')
      setStatus(s)
      action.setStatus({ kind: 'ok', text: `Test sent. Push: ${s.test?.push}. Email: ${s.test?.email}.` })
    })
  }
  async function markRead() {
    setStatus(await api<Status>('POST', '/api/notifications/read'))
  }

  return (
    <div className="panel notif-panel">
      <div className="notif-head">
        <button type="button" className="notif-toggle" onClick={() => { setOpen((o) => !o); if (!open && status?.unread) void markRead() }} aria-expanded={open}>
          <b>Notifications</b>
          {status && status.unread > 0 && <span className="notif-count">{status.unread}</span>}
          <span className="muted small">
            Push: {push === 'on' ? 'on here' : 'off here'}{status ? ` (${status.push_devices} device${status.push_devices === 1 ? '' : 's'})` : ''} ·
            Email: {status?.email_from ? `from ${status.email_from}` : 'not set up'}
          </span>
        </button>
        <div className="actions">
          {push && push !== 'unsupported' && push !== 'needs-install' && push !== 'denied' && (
            <button type="button" className={`btn btn-small ${push === 'on' ? '' : 'btn-primary'}`} disabled={action.busy} onClick={() => void togglePush()}>
              {push === 'on' ? 'Turn off push here' : 'Turn on push here'}
            </button>
          )}
          <button type="button" className="btn btn-small" disabled={action.busy} onClick={() => void test()}>Send a test</button>
        </div>
      </div>
      {push && push !== 'on' && push !== 'off' && <p className="muted small">{PUSH_TEXT[push]}</p>}
      {status && !status.email_from && (
        <p className="muted small">
          Email: add a Gmail app password in <Link to="/config/keys">Config → Keys</Link> (service "Gmail"). Alerts go to {status.email_to}.
        </p>
      )}
      <StatusLine status={action.status} />
      {open && status && (
        <ul className="notif-list">
          {status.items.length === 0 && <li className="muted">Nothing sent yet.</li>}
          {status.items.map((n) => (
            <li key={n.id} className={`notif-item notif-${n.kind}`}>
              <div className="notif-item-head">
                <b>{n.title}</b>
                <span className="muted small">{new Date(n.created_at).toLocaleString('en-US', { dateStyle: 'medium', timeStyle: 'short' })}</span>
              </div>
              <p className="notif-body">{n.body}</p>
              <span className="muted small">push: {n.delivery.push ?? '—'} · email: {n.delivery.email ?? '—'}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
