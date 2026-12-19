import { useEffect, useMemo, useRef, useState } from 'react'
import { ColorType, createChart, LineSeries, LineStyle, type IChartApi, type ISeriesApi, type Time } from 'lightweight-charts'
import { useMe } from '../auth'
import { formatPrice } from '../market/bars'
import { isoDay } from '../money'
import { contractLines, formatCount, MEASURES, rangeStart, type Measure, type Point } from './logic'
import type { History, LegKey, Pair } from './types'

/** Contract A in cool colours, B in warm ones, one colour per measure; the median IV is its IV colour, dashed. */
const COLORS: Record<LegKey, Record<Exclude<Measure, 'median'>, string>> = {
  a: { stock: '#4c8dff', price: '#22c3e6', oi: '#9b87f5', iv: '#19b98a' },
  b: { stock: '#ff8a3d', price: '#f05a5a', oi: '#e46fb4', iv: '#e0a21a' },
}
const RANGES = ['1M', '3M', '6M', '1Y', 'ALL'] as const
const DEFAULT_ON: Measure[] = ['stock', 'price', 'iv', 'median']

type Key = `${LegKey}-${Measure}`
const keyOf = (leg: LegKey, m: Measure): Key => `${leg}-${m}`
const colorOf = (leg: LegKey, m: Measure) => COLORS[leg][m === 'median' ? 'iv' : m]

function cssVar(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim()
}

function format(m: Measure, v: number | undefined): string {
  if (v == null) return '—'
  if (m === 'iv' || m === 'median') return `${v.toFixed(1)}%`
  if (m === 'oi') return formatCount(v)
  return formatPrice(v)
}

function loadShown(pairId: number): Set<Key> {
  try {
    const raw = localStorage.getItem(`arpb-swap-chart-${pairId}`)
    if (raw) return new Set(JSON.parse(raw) as Key[])
  } catch {
    // storage blocked or bad value: defaults
  }
  return new Set((['a', 'b'] as const).flatMap((l) => DEFAULT_ON.map((m) => keyOf(l, m))))
}

/** Both contracts on one chart: stock price, contract price, open interest, implied volatility and the
 * median IV for each, every line switchable. Each line fits its own height so the shapes overlay; the IV
 * lines and medians share one scale (left axis, %) so their levels compare directly. */
export default function ContractChart({ pair, data }: { pair: Pair; data: History }) {
  const theme = useMe().settings.display.theme
  const today = isoDay('America/New_York')
  const [range, setRange] = useState<(typeof RANGES)[number]>('6M')
  const [shown, setShown] = useState<Set<Key>>(() => loadShown(pair.id))
  const [hover, setHover] = useState<Partial<Record<Key, number>> | null>(null)
  const box = useRef<HTMLDivElement>(null)
  const chart = useRef<IChartApi | null>(null)
  const series = useRef<Partial<Record<Key, ISeriesApi<'Line'>>>>({})

  const from = rangeStart(range, today)
  const lines = useMemo(() => ({ a: contractLines(data.iv.a, from), b: contractLines(data.iv.b, from) }), [data, from])
  const last = useMemo(() => {
    const out: Partial<Record<Key, number>> = {}
    for (const leg of ['a', 'b'] as const) for (const m of MEASURES) out[keyOf(leg, m.key)] = lines[leg][m.key].at(-1)?.value
    return out
  }, [lines])

  useEffect(() => {
    if (!box.current) return
    const c = createChart(box.current, {
      autoSize: true,
      layout: { attributionLogo: true, fontFamily: 'Hanken Grotesk Variable, system-ui, sans-serif', fontSize: 12 },
      leftPriceScale: { visible: true, borderVisible: false },
      rightPriceScale: { visible: false },
      timeScale: { borderVisible: false },
      crosshair: { horzLine: { visible: false, labelVisible: false } },
    })
    for (const leg of ['a', 'b'] as const) {
      for (const m of MEASURES) {
        const onIvScale = m.key === 'iv' || m.key === 'median'
        const s = c.addSeries(LineSeries, {
          color: colorOf(leg, m.key),
          lineWidth: m.key === 'median' ? 1 : 2,
          lineStyle: m.key === 'median' ? LineStyle.Dashed : LineStyle.Solid,
          priceScaleId: onIvScale ? 'left' : keyOf(leg, m.key),
          priceLineVisible: false,
          lastValueVisible: onIvScale,
          crosshairMarkerVisible: m.key !== 'median',
          priceFormat: onIvScale ? { type: 'custom', formatter: (v: number) => `${v.toFixed(1)}%`, minMove: 0.1 } : undefined,
        })
        if (!onIvScale) c.priceScale(keyOf(leg, m.key)).applyOptions({ scaleMargins: { top: 0.08, bottom: 0.08 } })
        series.current[keyOf(leg, m.key)] = s
      }
    }
    c.priceScale('left').applyOptions({ scaleMargins: { top: 0.08, bottom: 0.08 } })
    c.subscribeCrosshairMove((p) => {
      if (!p.time) { setHover(null); return }
      const vals: Partial<Record<Key, number>> = {}
      for (const [k, s] of Object.entries(series.current) as [Key, ISeriesApi<'Line'>][]) {
        const d = p.seriesData.get(s) as { value?: number } | undefined
        if (d?.value != null) vals[k] = d.value
      }
      setHover(vals)
    })
    chart.current = c
    return () => {
      c.remove()
      chart.current = null
      series.current = {}
    }
  }, [])

  useEffect(() => {
    chart.current?.applyOptions({
      layout: { background: { type: ColorType.Solid, color: cssVar('--panel') }, textColor: cssVar('--text-2') },
      grid: { vertLines: { visible: false }, horzLines: { color: cssVar('--border') + '66' } },
    })
  }, [theme])

  useEffect(() => {
    for (const leg of ['a', 'b'] as const) {
      for (const m of MEASURES) {
        series.current[keyOf(leg, m.key)]?.setData(lines[leg][m.key].map((p: Point) => ({ time: p.time as Time, value: p.value })))
      }
    }
    chart.current?.timeScale().fitContent()
  }, [lines])

  useEffect(() => {
    for (const [k, s] of Object.entries(series.current) as [Key, ISeriesApi<'Line'>][]) s.applyOptions({ visible: shown.has(k) })
    try {
      localStorage.setItem(`arpb-swap-chart-${pair.id}`, JSON.stringify([...shown]))
    } catch {
      // storage blocked: the choice lasts for this visit
    }
  }, [shown, pair.id])

  function toggle(k: Key) {
    setShown((cur) => {
      const next = new Set(cur)
      if (next.has(k)) next.delete(k)
      else next.add(k)
      return next
    })
  }
  function setMeasure(m: Measure, on: boolean) {
    setShown((cur) => {
      const next = new Set(cur)
      for (const leg of ['a', 'b'] as const) {
        if (on) next.add(keyOf(leg, m))
        else next.delete(keyOf(leg, m))
      }
      return next
    })
  }

  const values = hover ?? last
  const noOi = !lines.a.oi.length && !lines.b.oi.length

  return (
    <div className="contract-chart">
      <div className="chart-legend contract-chart-head">
        <b>Both contracts</b>
        <div className="segmented segmented-small" role="group" aria-label="Range">
          {RANGES.map((r) => (
            <button key={r} type="button" aria-pressed={range === r} onClick={() => setRange(r)}>{r === 'ALL' ? 'All' : r}</button>
          ))}
        </div>
      </div>
      <div className="line-toggles">
        {(['a', 'b'] as const).map((leg) => (
          <div key={leg} className="toggle-group">
            <span className="toggle-group-title"><span className="leg-tag">{leg.toUpperCase()}</span> {pair.view?.legs[leg].label ?? pair[leg].contract}</span>
            {MEASURES.map((m) => {
              const k = keyOf(leg, m.key)
              const on = shown.has(k)
              const empty = !lines[leg][m.key].length
              return (
                <button key={k} type="button" className={`line-toggle ${on ? 'on' : ''}`} aria-pressed={on} onClick={() => toggle(k)}
                  title={empty ? 'No data for this line in the range yet' : undefined}>
                  <span className={`line-swatch ${m.key === 'median' ? 'dashed' : ''}`} style={{ borderColor: colorOf(leg, m.key) }} />
                  <span>{m.label}</span>
                  <b className="num">{empty ? '—' : format(m.key, values[k])}</b>
                </button>
              )
            })}
          </div>
        ))}
        <div className="toggle-group toggle-all">
          <span className="toggle-group-title muted">Both</span>
          {MEASURES.map((m) => {
            const allOn = shown.has(keyOf('a', m.key)) && shown.has(keyOf('b', m.key))
            return (
              <button key={m.key} type="button" className="btn btn-small" onClick={() => setMeasure(m.key, !allOn)}>
                {allOn ? 'Hide' : 'Show'} {m.label.toLowerCase()}
              </button>
            )
          })}
        </div>
      </div>
      <div ref={box} className="contract-chart-box" role="img" aria-label="Stock price, contract price, open interest and implied volatility of both contracts by day" />
      <p className="muted small">
        Each line fits the chart's height so the shapes can be compared; the values are in the buttons above (move over the chart for a
        given day). IV lines and the dashed median IV share the left axis. One point per market day: past days from closing prices,
        days the site watched from the live middle price.
        {noOi && ' Open interest is not in Tradier\'s price history, so its line starts from the days the site records it (every market day from now on).'}
      </p>
    </div>
  )
}
