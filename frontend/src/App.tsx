import { lazy, Suspense } from 'react'
import { BrowserRouter, Navigate, Route, Routes, useLocation } from 'react-router'
import { AuthProvider, useAuth } from './auth'
import LoginPage from './LoginPage'
import { FeedProvider } from './market/feed'
import Shell from './Shell'

// Every page loads its own code only when opened, so the first screen stays small.
const ConfigPage = lazy(() => import('./config/ConfigPage'))
const InvitePage = lazy(() => import('./InvitePage'))
const DashboardPage = lazy(() => import('./dashboard/DashboardPage'))
const ChartsPage = lazy(() => import('./market/ChartsPage'))
const CapitalPage = lazy(() => import('./capital/CapitalPage'))
const AccountsPage = lazy(() => import('./accounts/AccountsPage'))
const LiveTraderPage = lazy(() => import('./live/LiveTraderPage'))
const MasterChartPage = lazy(() => import('./master/MasterChartPage'))
const BacktestPage = lazy(() => import('./backtest/BacktestPage'))
const SwapsPage = lazy(() => import('./swaps/SwapsPage'))
const LeapsPage = lazy(() => import('./leaps/LeapsPage'))
const IvHawkPage = lazy(() => import('./ivhawk/IvHawkPage'))
const PlainPaperPage = lazy(() => import('./plainpaper/PlainPaperPage'))
const Paper41APage = lazy(() => import('./paper41a/Paper41APage'))
const Paper83APage = lazy(() => import('./paper83a/Paper83APage'))
const DecisionPage = lazy(() => import('./decision/DecisionPage'))
const TaPage = lazy(() => import('./ta/TaPage'))
const FundamentalsPage = lazy(() => import('./fundamentals/FundamentalsPage'))

function SignedIn() {
  const { me, loading } = useAuth()
  const location = useLocation()
  if (loading) return <div className="boot" aria-busy="true" />
  if (!me) return <Navigate to="/login" replace state={{ from: location.pathname }} />
  return (
    <FeedProvider>
      <Shell />
    </FeedProvider>
  )
}

export default function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/invite/:token" element={<Suspense fallback={<div className="boot" aria-busy="true" />}><InvitePage /></Suspense>} />
          <Route element={<SignedIn />}>
            <Route index element={<DashboardPage />} />
            <Route path="capital" element={<CapitalPage />} />
            <Route path="accounts" element={<AccountsPage />} />
            <Route path="live" element={<LiveTraderPage />} />
            <Route path="charts" element={<ChartsPage />} />
            <Route path="master" element={<MasterChartPage />} />
            <Route path="backtest" element={<BacktestPage />} />
            <Route path="leaps" element={<LeapsPage />} />
            <Route path="iv-hawk" element={<IvHawkPage />} />
            <Route path="plain-paper" element={<PlainPaperPage />} />
            <Route path="paper-41a" element={<Paper41APage />} />
            <Route path="paper-83a" element={<Paper83APage />} />
            <Route path="decision" element={<DecisionPage />} />
            <Route path="technical" element={<TaPage />} />
            <Route path="fundamentals" element={<FundamentalsPage />} />
            <Route path="option-charts" element={<SwapsPage />} />
            <Route path="swaps" element={<Navigate to="/option-charts" replace />} />
            <Route path="config" element={<Navigate to="/config/profile" replace />} />
            <Route path="config/:section" element={<ConfigPage />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Route>
        </Routes>
      </BrowserRouter>
    </AuthProvider>
  )
}
