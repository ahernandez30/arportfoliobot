import type { IvStats, LegInfo, LegKey, Pair } from './types'

/** Volatility as a percent with one decimal: 0.4412 -> "44.1%". */
export function formatIv(v: number | null | undefined): string {
  return v == null ? '—' : `${(v * 100).toFixed(1)}%`
}

/** Points of volatility, signed: +1.2 pts. */
export function formatPts(v: number | null | undefined): string {
  if (v == null) return '—'
  return `${v > 0 ? '+' : v < 0 ? '−' : ''}${Math.abs(v).toFixed(1)} pts`
}

export function formatPctPlain(v: number | null | undefined, digits = 1): string {
  return v == null ? '—' : `${v.toFixed(digits)}%`
}

export function formatCount(v: number | null | undefined): string {
  return v == null ? '—' : Math.round(v).toLocaleString('en-US')
}

export function ordinal(n: number): string {
  const r = Math.round(n)
  const s = r % 100 >= 11 && r % 100 <= 13 ? 'th' : ({ 1: 'st', 2: 'nd', 3: 'rd' } as Record<number, string>)[r % 10] ?? 'th'
  return `${r}${s}`
}

/** "TSLA 500C Jan 21 2028" from a leg. */
export function legLabel(l: Pick<LegInfo, 'underlying' | 'option_type' | 'strike' | 'expiration'>): string {
  const d = new Date(`${l.expiration}T12:00:00Z`)
  const day = d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' }).replace(',', '')
  return `${l.underlying} ${l.strike}${l.option_type === 'call' ? 'C' : 'P'} ${day}`
}

/** Where a value sits in its year range, 0 to 100, for the range bar. */
export function rangePos(v: number | null, lo: number | null, hi: number | null): number | null {
  if (v == null || lo == null || hi == null) return null
  const l = Math.min(lo, v)
  const h = Math.max(hi, v)
  if (h <= l) return 50
  return ((v - l) / (h - l)) * 100
}

/** How rich or cheap a leg's volatility is for itself, in words. */
export function ivWord(s: IvStats | null): { text: string; tone: 'rich' | 'cheap' | 'mid' | 'none' } {
  if (!s || s.percentile == null || s.days < 10) return { text: 'not enough history', tone: 'none' }
  if (s.percentile >= 70) return { text: 'rich for it', tone: 'rich' }
  if (s.percentile <= 30) return { text: 'cheap for it', tone: 'cheap' }
  return { text: 'middle of its range', tone: 'mid' }
}

/** Cash change of a swap with the counts and prices typed in (fees on every contract). */
export function swapCash(sellQty: number, sellPrice: number, buyQty: number, buyPrice: number, fee: number): number {
  return sellQty * sellPrice * 100 - buyQty * buyPrice * 100 - fee * (sellQty + buyQty)
}

/** Most of the other contract a sale buys. */
export function maxBuy(sellQty: number, sellPrice: number, buyPrice: number, fee: number): number {
  if (buyPrice <= 0) return 0
  const proceeds = sellQty * sellPrice * 100 - fee * sellQty
  return proceeds > 0 ? Math.floor(proceeds / (buyPrice * 100 + fee) + 1e-9) : 0
}

/** Groups where a swap from the real position has crossed the alert, for the page header. */
export function alerting(pairs: Pair[]): Pair[] {
  return pairs.filter((p) => p.view?.targets.some((t) => t.suggestion.verdict === 'swap'))
}

/** One colour per contract of a group, the same everywhere on the page (table, chart, edge lines). */
export const LEG_COLORS: Record<LegKey, string> = {
  a: '#4c8dff', b: '#ff8a3d', c: '#19b98a', d: '#a78bfa', e: '#f472b6', f: '#facc15',
  g: '#22d3ee', h: '#fb7185', i: '#a3e635', j: '#e879f9', k: '#fdba74', l: '#94a3b8',
}

export const DIRECTION_WORD = { away: 'Swap away', home: 'Return home', across: 'Swap across' } as const

// ---------- the contract chart ----------

export type Measure = 'stock' | 'price' | 'oi' | 'iv' | 'median'
export const MEASURES: { key: Measure; label: string }[] = [
  { key: 'stock', label: 'Stock price' },
  { key: 'price', label: 'Contract price' },
  { key: 'oi', label: 'Open interest' },
  { key: 'iv', label: 'Implied volatility' },
  { key: 'median', label: 'Median IV' },
]

export type Point = { time: string; value: number }
type DailyRow = { day: string; iv: number | null; price: number | null; underlying: number | null; open_interest: number | null }

export function median(values: number[]): number | null {
  if (!values.length) return null
  const s = [...values].sort((a, b) => a - b)
  const m = Math.floor(s.length / 2)
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2
}

/** One line per measure for one contract, from its daily rows (oldest first). IV in percent. The median
 * IV is over all the history there is (about a year), drawn flat across the days shown. */
export function contractLines(rows: DailyRow[], fromDay: string | null): Record<Measure, Point[]> {
  const all = rows.filter((r) => r.iv != null).map((r) => (r.iv as number) * 100)
  const med = median(all)
  const shown = fromDay ? rows.filter((r) => r.day >= fromDay) : rows
  const pick = (f: (r: DailyRow) => number | null) =>
    shown.flatMap((r) => { const v = f(r); return v == null ? [] : [{ time: r.day, value: v }] })
  return {
    stock: pick((r) => r.underlying),
    price: pick((r) => r.price),
    oi: pick((r) => r.open_interest),
    iv: pick((r) => (r.iv == null ? null : r.iv * 100)),
    median: med == null ? [] : shown.map((r) => ({ time: r.day, value: med })),
  }
}

/** The first day of a range ending today ("1M", "3M", "6M", "1Y", "ALL"). */
export function rangeStart(range: string, today: string): string | null {
  const months = { '1M': 1, '3M': 3, '6M': 6, '1Y': 12 }[range]
  if (!months) return null
  const d = new Date(`${today}T12:00:00Z`)
  d.setUTCMonth(d.getUTCMonth() - months)
  return d.toISOString().slice(0, 10)
}

/** Rows to show: the `around` strikes nearest the price on each side, or all of them. */
export function nearPrice<T extends { strike: number }>(rows: T[], last: number | null, around: number, all: boolean): T[] {
  if (all || last == null || rows.length <= around * 2 + 1) return rows
  let atm = 0
  rows.forEach((r, i) => {
    if (Math.abs(r.strike - last) < Math.abs(rows[atm].strike - last)) atm = i
  })
  return rows.slice(Math.max(0, atm - around), atm + around + 1)
}

