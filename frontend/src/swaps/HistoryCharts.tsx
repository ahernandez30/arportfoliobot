import { useEffect, useRef, useState } from 'react'
import { ColorType, createChart, LineSeries, type IChartApi, type UTCTimestamp } from 'lightweight-charts'
import { api, ApiError } from '../api'
import { useMe } from '../auth'
import { formatMoney } from '../money'
import ContractChart from './ContractChart'
import { LEG_COLORS } from './logic'
import type { History, LegKey, Pair } from './types'

function cssVar(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim()
}

function baseChart(el: HTMLElement, priceFormatter: (v: number) => string, timeVisible: boolean): IChartApi {
  return createChart(el, {
    autoSize: true,
    layout: {
      attributionLogo: true, fontFamily: 'Hanken Grotesk Variable, system-ui, sans-serif', fontSize: 12,
      background: { type: ColorType.Solid, color: cssVar('--panel') }, textColor: cssVar('--text-2'),
    },
    grid: { vertLines: { visible: false }, horzLines: { color: cssVar('--border') + '66' } },
    rightPriceScale: { borderVisible: false },
    timeScale: { borderVisible: false, timeVisible, secondsVisible: false },
    localization: { priceFormatter },
  })
}

/** Every contract on one chart (stock, contract price, open interest, IV, median IV), and the swap edge
 * from the real position into each other contract through the session (a sample every few minutes). */
export default function HistoryCharts({ pair }: { pair: Pair }) {
  const theme = useMe().settings.display.theme
  const [data, setData] = useState<History | null>(null)
  const [days, setDays] = useState(10)
  const [error, setError] = useState<string | null>(null)
  const edgeBox = useRef<HTMLDivElement>(null)

  useEffect(() => {
    let cancelled = false
    api<History>('GET', `/api/swaps/${pair.id}/history?days=${days}`)
      .then((h) => !cancelled && setData(h))
      .catch((e) => !cancelled && setError(e instanceof ApiError ? e.message : 'Could not load the history.'))
    return () => { cancelled = true }
  }, [pair.id, days, pair.swaps])

  useEffect(() => {
    if (!data || !edgeBox.current) return
    const c = baseChart(edgeBox.current, (v) => formatMoney(v), true)
    let first = true
    for (const leg of pair.legs) {
      const pts = data.marks.flatMap((m) => {
        const e = m.held === leg.key ? null : m.legs[leg.key as LegKey]?.edge
        return e == null ? [] : [{ time: m.time as UTCTimestamp, value: e }]
      })
      if (!pts.length) continue
      const s = c.addSeries(LineSeries, { color: LEG_COLORS[leg.key], lineWidth: 2, priceLineVisible: false, title: leg.key.toUpperCase() })
      s.setData(pts)
      if (first) {
        s.createPriceLine({ price: 0, color: cssVar('--text-2'), lineWidth: 1, lineStyle: 0, axisLabelVisible: false, title: '' })
        s.createPriceLine({ price: pair.alert_usd, color: cssVar('--paper'), lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: 'alert' })
        first = false
      }
    }
    c.timeScale().fitContent()
    return () => c.remove()
  }, [data, theme, pair.alert_usd, pair.legs])

  const marks = data?.marks.length ?? 0
  return (
    <div className="history-charts">
      {error && <p className="msg msg-error">{error}</p>}
      {data && <ContractChart pair={pair} data={data} />}
      <div className="chart-block">
        <div className="chart-legend">
          <b>Swap edge</b>
          <span className="muted small">from your Real Position into each other contract (its colour), every 5 minutes in the session · dashed: your alert</span>
          <select className="select select-small" value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="Days shown">
            <option value={1}>1 day</option><option value={5}>5 days</option><option value={10}>10 days</option><option value={30}>30 days</option><option value={90}>90 days</option>
          </select>
        </div>
        <div ref={edgeBox} className="swap-chart-box" role="img" aria-label="Swap edge over time" />
        {data && marks === 0 && <p className="muted small">No samples yet. The worker records one every 5 minutes while the market is open.</p>}
      </div>
    </div>
  )
}
