import { useEffect, useRef, useState } from 'react'
import { BaselineSeries, ColorType, createChart, LineSeries, type IChartApi, type Time, type UTCTimestamp } from 'lightweight-charts'
import { api, ApiError } from '../api'
import { useMe } from '../auth'
import { formatMoney } from '../money'
import type { History, Pair } from './types'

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

/** The swap edge through the session (a sample every few minutes) and both legs' daily volatility. */
export default function HistoryCharts({ pair }: { pair: Pair }) {
  const theme = useMe().settings.display.theme
  const [data, setData] = useState<History | null>(null)
  const [days, setDays] = useState(10)
  const [error, setError] = useState<string | null>(null)
  const edgeBox = useRef<HTMLDivElement>(null)
  const ivBox = useRef<HTMLDivElement>(null)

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
    const s = c.addSeries(BaselineSeries, {
      baseValue: { type: 'price', price: 0 },
      topLineColor: cssVar('--gain'), topFillColor1: cssVar('--gain') + '40', topFillColor2: cssVar('--gain') + '05',
      bottomLineColor: cssVar('--loss'), bottomFillColor1: cssVar('--loss') + '05', bottomFillColor2: cssVar('--loss') + '40',
      lineWidth: 2, priceLineVisible: false,
    })
    s.setData(data.marks.filter((m) => m.edge != null).map((m) => ({ time: m.time as UTCTimestamp, value: m.edge as number })))
    s.createPriceLine({ price: pair.alert_usd, color: cssVar('--paper'), lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: 'alert' })
    c.timeScale().fitContent()
    return () => c.remove()
  }, [data, theme, pair.alert_usd])

  useEffect(() => {
    if (!data || !ivBox.current) return
    const c = baseChart(ivBox.current, (v) => `${v.toFixed(1)}%`, false)
    const series = (leg: 'a' | 'b', color: string) => {
      const s = c.addSeries(LineSeries, { color, lineWidth: 2, priceLineVisible: false })
      s.setData(data.iv[leg].filter((d) => d.iv != null).map((d) => ({ time: d.day as Time, value: (d.iv as number) * 100 })))
    }
    series('a', cssVar('--series-1') || cssVar('--accent'))
    series('b', cssVar('--series-2') || cssVar('--paper'))
    c.timeScale().fitContent()
    return () => c.remove()
  }, [data, theme])

  const marks = data?.marks.length ?? 0
  return (
    <div className="history-charts">
      {error && <p className="msg msg-error">{error}</p>}
      <div className="chart-block">
        <div className="chart-legend">
          <b>Swap edge</b>
          <span className="muted small">held at the bid minus the reference at the ask, every 5 minutes in the session · dashed: your alert</span>
          <select className="select select-small" value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="Days shown">
            <option value={1}>1 day</option><option value={5}>5 days</option><option value={10}>10 days</option><option value={30}>30 days</option><option value={90}>90 days</option>
          </select>
        </div>
        <div ref={edgeBox} className="swap-chart-box" role="img" aria-label="Swap edge over time" />
        {data && marks === 0 && <p className="muted small">No samples yet. The worker records one every 5 minutes while the market is open.</p>}
      </div>
      <div className="chart-block">
        <div className="chart-legend">
          <b>Implied volatility by day</b>
          <span className="legend-item"><span className="swatch swatch-a" />A</span>
          <span className="legend-item"><span className="swatch swatch-b" />B</span>
          <span className="muted small">past days from closing prices, days the site watched from the live middle price</span>
        </div>
        <div ref={ivBox} className="swap-chart-box" role="img" aria-label="Implied volatility of both legs by day" />
      </div>
    </div>
  )
}
