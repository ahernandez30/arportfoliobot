import { useEffect, useRef, useState } from 'react'
import { AreaSeries, ColorType, createChart, LineSeries, type IChartApi, type ISeriesApi } from 'lightweight-charts'
import { api } from '../api'
import { useMe } from '../auth'
import { changeClass, formatPct } from '../market/bars'
import { formatMoney } from '../money'

type Point = { day: string; total: number; cash: number; invested: number; gain: number | null; live?: boolean }
const RANGES = ['1M', '3M', '1Y', 'All'] as const

function cssVar(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim()
}

/** My Position's value after each close (and today, live), with what was invested under it. */
export default function CapitalChart() {
  const theme = useMe().settings.display.theme
  const [range, setRange] = useState<(typeof RANGES)[number]>('1Y')
  const [pts, setPts] = useState<Point[] | null>(null)
  const box = useRef<HTMLDivElement>(null)
  const chart = useRef<IChartApi | null>(null)
  const total = useRef<ISeriesApi<'Area'> | null>(null)
  const invested = useRef<ISeriesApi<'Line'> | null>(null)

  useEffect(() => {
    let cancel = false
    api<{ points: Point[] }>('GET', `/api/account/history?range=${range}`).then((r) => !cancel && setPts(r.points)).catch(() => !cancel && setPts([]))
    return () => { cancel = true }
  }, [range])

  useEffect(() => {
    if (!box.current) return
    const c = createChart(box.current, { autoSize: true, layout: { attributionLogo: true, fontFamily: 'Hanken Grotesk Variable, system-ui, sans-serif', fontSize: 12 },
      rightPriceScale: { borderVisible: false }, timeScale: { borderVisible: false }, handleScroll: false, handleScale: false })
    total.current = c.addSeries(AreaSeries, { lineWidth: 2, priceLineVisible: false })
    invested.current = c.addSeries(LineSeries, { lineWidth: 1, lineStyle: 2, priceLineVisible: false, lastValueVisible: false })
    chart.current = c
    return () => { c.remove(); chart.current = null }
  }, [])

  useEffect(() => {
    const accent = cssVar('--accent')
    chart.current?.applyOptions({ layout: { background: { type: ColorType.Solid, color: cssVar('--panel') }, textColor: cssVar('--text-2') },
      grid: { vertLines: { visible: false }, horzLines: { color: cssVar('--border') + '66' } } })
    total.current?.applyOptions({ lineColor: accent, topColor: accent + '44', bottomColor: accent + '05' })
    invested.current?.applyOptions({ color: cssVar('--text-2') })
  }, [theme])

  useEffect(() => {
    if (!pts || !total.current || !invested.current) return
    total.current.setData(pts.map((p) => ({ time: p.day, value: p.total })))
    invested.current.setData(pts.map((p) => ({ time: p.day, value: p.invested })))
    chart.current?.timeScale().fitContent()
  }, [pts])

  const first = pts?.[0]
  const last = pts?.[pts.length - 1]
  const change = first && last ? last.total - first.total : null
  return (
    <section className="panel capital-chart">
      <div className="acct-head">
        <h3>Capital over time</h3>
        {change != null && pts && pts.length > 1 && (
          <span className={`num ${changeClass(change)}`}>{formatMoney(change, true)} ({formatPct(first!.total ? (change / first!.total) * 100 : 0)}) over the range</span>
        )}
        <span className="seg-mini">
          {RANGES.map((r) => <button key={r} className={`btn btn-small ${range === r ? 'btn-primary' : ''}`} onClick={() => setRange(r)}>{r}</button>)}
        </span>
      </div>
      <div ref={box} className="capital-chart-box" />
      {pts && pts.length < 2 && <p className="muted small">My Position's value is recorded after every market close, so this fills in day by day. Solid: account value. Dashed: invested.</p>}
      {pts && pts.length >= 2 && <p className="muted small">Solid: account value. Dashed: invested. Recorded after every market close; the last point is today, live.</p>}
    </section>
  )
}
