import { useEffect, useMemo, useRef, useState } from 'react'
import { ColorType, createChart, LineSeries, LineStyle, type IChartApi, type ISeriesApi, type Time } from 'lightweight-charts'
import { useMe } from '../auth'
import { formatPrice } from '../market/bars'
import { isoDay } from '../money'
import { contractLines, formatCount, LEG_COLORS, MEASURES, rangeStart, type Measure, type Point } from './logic'
import type { History, LegKey, Pair } from './types'

/** One colour per contract; each measure its own line style, the same for every contract. */
const STYLE: Record<Measure, { width: 1 | 2 | 3 | 4; style: LineStyle; css: string; alpha: string }> = {
  stock: { width: 2, style: LineStyle.LargeDashed, css: 'dashed', alpha: 'cc' },
  price: { width: 1, style: LineStyle.Solid, css: 'solid thin', alpha: 'ff' },
  oi: { width: 2, style: LineStyle.Dotted, css: 'dotted', alpha: 'cc' },
  iv: { width: 3, style: LineStyle.Solid, css: 'solid', alpha: 'ff' },
  median: { width: 1, style: LineStyle.Dashed, css: 'dashed thin', alpha: 'ff' },
}
const RANGES = ['1M', '3M', '6M', '1Y', 'ALL'] as const
const DEFAULT_ON: Measure[] = ['price', 'iv', 'median']

type Key = `${LegKey}-${Measure}`
const keyOf = (leg: LegKey, m: Measure): Key => `${leg}-${m}`

function cssVar(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim()
}

function format(m: Measure, v: number | undefined): string {
  if (v == null) return '—'
  if (m === 'iv' || m === 'median') return `${v.toFixed(1)}%`
  if (m === 'oi') return formatCount(v)
  return formatPrice(v)
}

function loadShown(pairId: number, legs: LegKey[]): Set<Key> {
  try {
    const raw = localStorage.getItem(`arpb-swap-chart-${pairId}`)
    if (raw) return new Set(JSON.parse(raw) as Key[])
  } catch {
    // storage blocked or bad value: defaults
  }
  return new Set(legs.flatMap((l) => DEFAULT_ON.map((m) => keyOf(l, m))))
}

/** Every contract of the group on one chart: stock price, contract price, open interest, implied
 * volatility and the median IV for each, every line switchable. Each line fits its own height so the
 * shapes overlay; the IV lines and medians share one scale (left axis, %) so their levels compare. */
export default function ContractChart({ pair, data }: { pair: Pair; data: History }) {
  const theme = useMe().settings.display.theme
  const today = isoDay('America/New_York')
  const legKeys = useMemo(() => pair.legs.map((l) => l.key), [pair.legs])
  const legsSig = legKeys.join('')
  const [range, setRange] = useState<(typeof RANGES)[number]>('6M')
  const [shown, setShown] = useState<Set<Key>>(() => loadShown(pair.id, legKeys))
  const [hover, setHover] = useState<Partial<Record<Key, number>> | null>(null)
  const box = useRef<HTMLDivElement>(null)
  const chart = useRef<IChartApi | null>(null)
  const series = useRef<Partial<Record<Key, ISeriesApi<'Line'>>>>({})

  const from = rangeStart(range, today)
  const lines = useMemo(() => {
    const out: Partial<Record<LegKey, Record<Measure, Point[]>>> = {}
    for (const k of legKeys) out[k] = contractLines(data.iv[k] ?? [], from)
    return out
  }, [data, from, legKeys])
  const last = useMemo(() => {
    const out: Partial<Record<Key, number>> = {}
    for (const k of legKeys) for (const m of MEASURES) out[keyOf(k, m.key)] = lines[k]?.[m.key].at(-1)?.value
    return out
  }, [lines, legKeys])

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
    c.priceScale('left').applyOptions({ scaleMargins: { top: 0.08, bottom: 0.08 } })
    for (const leg of legsSig.split('') as LegKey[]) {
      for (const m of MEASURES) {
        const onIvScale = m.key === 'iv' || m.key === 'median'
        const st = STYLE[m.key]
        const s = c.addSeries(LineSeries, {
          color: LEG_COLORS[leg] + st.alpha,
          lineWidth: st.width,
          lineStyle: st.style,
          priceScaleId: onIvScale ? 'left' : keyOf(leg, m.key),
          priceLineVisible: false,
          lastValueVisible: m.key === 'iv',
          crosshairMarkerVisible: m.key !== 'median',
          priceFormat: onIvScale ? { type: 'custom', formatter: (v: number) => `${v.toFixed(1)}%`, minMove: 0.1 } : undefined,
        })
        if (!onIvScale) c.priceScale(keyOf(leg, m.key)).applyOptions({ scaleMargins: { top: 0.08, bottom: 0.08 } })
        series.current[keyOf(leg, m.key)] = s
      }
    }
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
  }, [legsSig])

  useEffect(() => {
    chart.current?.applyOptions({
      layout: { background: { type: ColorType.Solid, color: cssVar('--panel') }, textColor: cssVar('--text-2') },
      grid: { vertLines: { visible: false }, horzLines: { color: cssVar('--border') + '66' } },
    })
  }, [theme, legsSig])

  useEffect(() => {
    for (const k of legKeys) {
      for (const m of MEASURES) {
        series.current[keyOf(k, m.key)]?.setData((lines[k]?.[m.key] ?? []).map((p: Point) => ({ time: p.time as Time, value: p.value })))
      }
    }
    chart.current?.timeScale().fitContent()
  }, [lines, legKeys])

  useEffect(() => {
    for (const [k, s] of Object.entries(series.current) as [Key, ISeriesApi<'Line'>][]) s.applyOptions({ visible: shown.has(k) })
    try {
      localStorage.setItem(`arpb-swap-chart-${pair.id}`, JSON.stringify([...shown]))
    } catch {
      // storage blocked: the choice lasts for this visit
    }
  }, [shown, pair.id, legsSig])

  function setKeys(keys: Key[], on: boolean) {
    setShown((cur) => {
      const next = new Set(cur)
      for (const k of keys) {
        if (on) next.add(k)
        else next.delete(k)
      }
      return next
    })
  }
  const toggle = (k: Key) => setKeys([k], !shown.has(k))

  const values = hover ?? last
  const noOi = legKeys.every((k) => !lines[k]?.oi.length)

  return (
    <div className="contract-chart">
      <div className="chart-legend contract-chart-head">
        <b>All contracts</b>
        <div className="segmented segmented-small" role="group" aria-label="Range">
          {RANGES.map((r) => (
            <button key={r} type="button" aria-pressed={range === r} onClick={() => setRange(r)}>{r === 'ALL' ? 'All' : r}</button>
          ))}
        </div>
      </div>
      <div className="line-toggles">
        {pair.legs.map((leg) => {
          const keys = MEASURES.map((m) => keyOf(leg.key, m.key))
          const anyOn = keys.some((k) => shown.has(k))
          return (
            <div key={leg.key} className="toggle-group">
              <button type="button" className="toggle-group-title contract-toggle" onClick={() => setKeys(keys, !anyOn)}
                title={anyOn ? 'Hide all lines of this contract' : 'Show all lines of this contract'}>
                <span className="leg-tag" style={{ borderColor: LEG_COLORS[leg.key], color: LEG_COLORS[leg.key] }}>{leg.key.toUpperCase()}</span>
                <span className={anyOn ? '' : 'muted'}>{leg.label}</span>
                {leg.key === pair.held && <span className="badge badge-accent">Real</span>}
              </button>
              {MEASURES.map((m) => {
                const k = keyOf(leg.key, m.key)
                const on = shown.has(k)
                const empty = !lines[leg.key]?.[m.key].length
                return (
                  <button key={k} type="button" className={`line-toggle ${on ? 'on' : ''}`} aria-pressed={on} onClick={() => toggle(k)}
                    title={empty ? 'No data for this line in the range yet' : undefined}>
                    <span className={`line-swatch ${STYLE[m.key].css}`} style={{ borderColor: LEG_COLORS[leg.key] }} />
                    <span>{m.label}</span>
                    <b className="num">{empty ? '—' : format(m.key, values[k])}</b>
                  </button>
                )
              })}
            </div>
          )
        })}
        <div className="toggle-group toggle-all">
          <span className="toggle-group-title muted">All contracts</span>
          {MEASURES.map((m) => {
            const keys = legKeys.map((l) => keyOf(l, m.key))
            const allOn = keys.every((k) => shown.has(k))
            return (
              <button key={m.key} type="button" className="btn btn-small" onClick={() => setKeys(keys, !allOn)}>
                {allOn ? 'Hide' : 'Show'} {m.label.toLowerCase()}
              </button>
            )
          })}
        </div>
      </div>
      <div ref={box} className="contract-chart-box" role="img" aria-label="Stock price, contract price, open interest and implied volatility of every contract by day" />
      <p className="muted small">
        Colour = contract. Line style = measure: IV thick solid, contract price thin solid, stock long dashes, open interest dots, median IV
        short dashes. Each line fits the chart's height so shapes compare; the values are in the buttons (move over the chart for a given
        day). IV and median IV share the left axis. Click a contract's name to hide or show all its lines.
        {noOi && ' Open interest is not in Tradier\'s price history, so its lines start from the days the site records it.'}
      </p>
    </div>
  )
}
