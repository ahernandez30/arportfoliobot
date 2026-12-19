import { useEffect, useRef } from 'react'
import {
  CandlestickSeries, ColorType, createChart, HistogramSeries, LineSeries, LineStyle,
  type IChartApi, type IPriceLine, type ISeriesApi, type MouseEventParams, type Time, type UTCTimestamp,
} from 'lightweight-charts'
import { useMe } from '../auth'
import { extendLine, snapTime } from './logic'
import type { Bar, Drawing, Level, Point, Trendline } from './types'

function cssVar(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim()
}

export type Tool = 'none' | 'trend' | 'hline'

/** Daily candles with the automatic levels and trendlines and the user's own lines. In a drawing tool,
 * clicks on the chart place points: one for a horizontal line, two for a trendline. */
export default function TaChart({ bars, levels, trendlines, drawings, show, tool, pending, onPoint }: {
  bars: Bar[]; levels: Level[]; trendlines: Trendline[]; drawings: Drawing[]
  show: { levels: boolean; trend: boolean; mine: boolean }
  tool: Tool; pending: Point | null; onPoint: (p: Point) => void
}) {
  const theme = useMe().settings.display.theme
  const box = useRef<HTMLDivElement>(null)
  const chart = useRef<IChartApi | null>(null)
  const candles = useRef<ISeriesApi<'Candlestick'> | null>(null)
  const volume = useRef<ISeriesApi<'Histogram'> | null>(null)
  const lines = useRef<ISeriesApi<'Line'>[]>([])
  const priceLines = useRef<IPriceLine[]>([])
  const fitted = useRef('')
  const click = useRef<(p: MouseEventParams<Time>) => void>(() => {})

  useEffect(() => {
    if (!box.current) return
    const c = createChart(box.current, {
      autoSize: true,
      layout: { attributionLogo: true, fontFamily: 'Hanken Grotesk Variable, system-ui, sans-serif', fontSize: 12 },
      rightPriceScale: { borderVisible: false },
      timeScale: { borderVisible: false, rightOffset: 6 },
      crosshair: { mode: 0 },
    })
    candles.current = c.addSeries(CandlestickSeries, { priceLineVisible: false })
    volume.current = c.addSeries(HistogramSeries, { priceScaleId: 'vol', priceFormat: { type: 'volume' }, lastValueVisible: false, priceLineVisible: false })
    c.priceScale('vol').applyOptions({ scaleMargins: { top: 0.85, bottom: 0 } })
    c.subscribeClick((p) => click.current(p))
    chart.current = c
    return () => {
      c.remove()
      chart.current = null
      candles.current = null
      volume.current = null
      lines.current = []
      priceLines.current = []
    }
  }, [])

  useEffect(() => {
    const gain = cssVar('--gain')
    const loss = cssVar('--loss')
    chart.current?.applyOptions({
      layout: { background: { type: ColorType.Solid, color: cssVar('--panel') }, textColor: cssVar('--text-2') },
      grid: { vertLines: { color: cssVar('--border') + '66' }, horzLines: { color: cssVar('--border') + '66' } },
    })
    candles.current?.applyOptions({ upColor: gain, downColor: loss, borderUpColor: gain, borderDownColor: loss, wickUpColor: gain, wickDownColor: loss })
    volume.current?.applyOptions({ color: cssVar('--text-2') + '44' })
  }, [theme])

  // Candles; zoom to the last ~9 months when a new stock loads.
  useEffect(() => {
    if (!candles.current || !volume.current) return
    candles.current.setData(bars.map((b) => ({ time: b.time as UTCTimestamp, open: b.open, high: b.high, low: b.low, close: b.close })))
    volume.current.setData(bars.map((b) => ({ time: b.time as UTCTimestamp, value: b.volume })))
    const key = `${bars[0]?.time}|${bars.length}`
    if (fitted.current !== key && bars.length) {
      fitted.current = key
      chart.current?.timeScale().setVisibleLogicalRange({ from: Math.max(0, bars.length - 190), to: bars.length + 6 })
    }
  }, [bars])

  // Levels, trendlines, drawings and the half-drawn point.
  useEffect(() => {
    const c = chart.current
    const series = candles.current
    if (!c || !series) return
    for (const l of lines.current) c.removeSeries(l)
    lines.current = []
    for (const p of priceLines.current) series.removePriceLine(p)
    priceLines.current = []
    const gain = cssVar('--gain')
    const loss = cssVar('--loss')
    const accent = cssVar('--accent')
    const paper = cssVar('--paper')
    const lastTime = bars[bars.length - 1]?.time ?? 0
    const addLine = (pts: Point[], color: string, style: LineStyle, width: 1 | 2 = 2) => {
      const s = c.addSeries(LineSeries, { color, lineWidth: width, lineStyle: style, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, pointMarkersVisible: false })
      s.setData(pts.map((p) => ({ time: p.time as UTCTimestamp, value: p.price })))
      lines.current.push(s)
    }
    if (show.levels) {
      for (const lv of levels) {
        priceLines.current.push(series.createPriceLine({
          price: lv.price, color: lv.kind === 'support' ? gain : loss, lineWidth: lv.touches >= 3 ? 2 : 1,
          lineStyle: LineStyle.Dashed, axisLabelVisible: true, title: `${lv.kind === 'support' ? 'S' : 'R'} ×${lv.touches}`,
        }))
      }
    }
    if (show.trend) {
      for (const t of trendlines) {
        const pts = [{ time: t.t1, price: t.p1 }, { time: t.t2, price: t.p2 }]
        if (t.t_end > t.t2) pts.push({ time: t.t_end, price: t.p_end })
        addLine(pts, t.kind === 'up' ? gain : loss, t.broken ? LineStyle.Dotted : LineStyle.Solid)
      }
    }
    if (show.mine) {
      for (const d of drawings) {
        const color = d.color || paper
        if (d.kind === 'hline') {
          priceLines.current.push(series.createPriceLine({ price: d.points[0].price, color, lineWidth: 2, lineStyle: LineStyle.Solid, axisLabelVisible: true, title: '' }))
        } else {
          addLine(extendLine(d.points, lastTime), color, LineStyle.Solid)
        }
      }
    }
    if (pending) {
      priceLines.current.push(series.createPriceLine({ price: pending.price, color: accent, lineWidth: 1, lineStyle: LineStyle.SparseDotted, axisLabelVisible: true, title: 'point 1' }))
    }
  }, [bars, levels, trendlines, drawings, show, pending, theme])

  // Clicks place points while a tool is on (the handler is refreshed after every render).
  useEffect(() => {
    const times = bars.map((b) => b.time)
    click.current = (p) => {
    if (tool === 'none' || !p.point || !candles.current) return
    const price = candles.current.coordinateToPrice(p.point.y)
    const raw = p.time as number | undefined ?? (chart.current?.timeScale().coordinateToTime(p.point.x) as number | null)
    const time = raw == null ? times[times.length - 1] : snapTime(times, raw)
    if (price == null || time == null || price <= 0) return
    onPoint({ time, price: Math.round(price * 100) / 100 })
    }
  })

  return <div ref={box} className={`ta-chart ${tool !== 'none' ? 'drawing' : ''}`} />
}
