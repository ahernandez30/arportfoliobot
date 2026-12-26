import { Suspense, useState } from 'react'
import { NavLink, Outlet } from 'react-router'
import { useMe, useAuth } from './auth'
import NewVersion from './NewVersion'
import StopAll from './StopAll'
import './Shell.css'

// Capital Tracking, Live Trader, Master Chart and Backtest are off the menu (Rafa, 2026-12-20); their pages
// still open by address and their data is kept.
const TABS: { to: string; label: string; icon: string; admin?: boolean }[] = [
  { to: '/', label: 'Dashboard', icon: 'M3 3h7v9H3zM14 3h7v5h-7zM14 12h7v9h-7zM3 16h7v5H3z' },
  { to: '/option-charts', label: 'Option Charts', icon: 'M7 4 3 8l4 4M3 8h14M17 20l4-4-4-4M21 16H7' },
  { to: '/iv-hawk', label: 'IV Hawk', icon: 'M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12zM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z' },
  { to: '/fundamentals', label: 'Fundamentals', icon: 'M6 3h9l4 4v14H6zM14 3v5h5M9 13h7M9 17h5' },
  { to: '/technical', label: 'Technical Analysis', icon: 'M3 20h18M5 16l4-5 4 3 6-8M17 6h2v2' },
  { to: '/decision', label: 'Decision', icon: 'M12 3v18M5 7h14M7 7l-3 7h6zM17 7l-3 7h6z' },
  { to: '/leaps', label: 'LEAPS', icon: 'M4 18l5-6 4 3 7-9M20 6v5M20 6h-5' },
  { to: '/plain-paper', label: 'Paper Strategy', icon: 'M7 3h10v18l-5-3-5 3zM10 8h4M10 12h4', admin: true },
  { to: '/paper-41a', label: '41A Paper', icon: 'M7 3h10v18l-5-3-5 3zM9 12h6M12 9v6', admin: true },
  { to: '/paper-83a', label: '83A Paper', icon: 'M7 3h10v18l-5-3-5 3zM9 14l2-3 2 2 2-4', admin: true },
  { to: '/accounts', label: 'Account Manager', icon: 'M4 5h16M4 10h16M4 15h10M4 20h7' },
  { to: '/charts', label: 'Charts', icon: 'M3 3h8v8H3zM13 3h8v8h-8zM3 13h8v8H3zM13 13h8v8h-8z' },
  { to: '/config', label: 'Config', icon: 'M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM4 12h2M18 12h2M12 4v2M12 18v2M6.3 6.3l1.4 1.4M16.3 16.3l1.4 1.4M6.3 17.7l1.4-1.4M16.3 7.7l1.4-1.4' },
]

function Icon({ d }: { d: string }) {
  return (
    <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.8"
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={d} />
    </svg>
  )
}

export default function Shell() {
  const me = useMe()
  const { signOut } = useAuth()
  const [open, setOpen] = useState(false)

  return (
    <div className={`shell ${open ? 'menu-open' : ''}`}>
      <header className="topbar">
        <button className="menu-btn" aria-label={open ? 'Close menu' : 'Open menu'} aria-expanded={open}
          onClick={() => setOpen((o) => !o)}>
          <Icon d={open ? 'M6 6l12 12M18 6 6 18' : 'M4 7h16M4 12h16M4 17h16'} />
        </button>
        <img src="/favicon.svg" alt="" width={28} height={28} />
        <span className="topbar-title">AR Portfolio Bot</span>
      </header>

      <nav className="sidemenu" aria-label="Main">
        <div className="side-brand">
          <img src="/favicon.svg" alt="" width={30} height={30} />
          <span>AR Portfolio Bot</span>
        </div>
        <ul>
          {TABS.filter((t) => !t.admin || me.role === 'admin').map((t) => (
            <li key={t.to}>
              <NavLink
                to={t.to}
                end={t.to === '/'}
                className={({ isActive }) => (isActive ? 'active' : '')}
                onClick={() => setOpen(false)}
              >
                <Icon d={t.icon} />
                <span>{t.label}</span>
              </NavLink>
            </li>
          ))}
        </ul>
        <div className="side-user">
          <div className="side-user-name">
            <span>{me.display_name}</span>
            {me.role === 'admin' && <span className="badge badge-accent">Admin</span>}
          </div>
          <span className="muted side-user-email">{me.email}</span>
          <button className="btn btn-small" onClick={() => void signOut()}>
            Sign out
          </button>
        </div>
      </nav>
      <div className="scrim" onClick={() => setOpen(false)} aria-hidden="true" />

      <main className="content">
        <NewVersion />
        <StopAll />
        <Suspense fallback={<p className="muted">Loading…</p>}>
          <Outlet />
        </Suspense>
      </main>
    </div>
  )
}
