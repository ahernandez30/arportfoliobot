import type { HawkRow, Status } from './types'

export const STATUS_WORD: Record<Status, string> = {
  buy: 'Buy signal',
  high: "High IV: don't buy",
  low: 'IV below median',
  normal: 'Normal',
  learning: 'Not enough data',
}

/** Where a value sits between low and high, 0 to 100, kept inside the bar. */
export function place(v: number, low: number, high: number): number {
  if (high <= low) return 50
  return Math.min(100, Math.max(0, ((v - low) / (high - low)) * 100))
}

/** "How many contracts are in each state", for the line at the top. */
export function counts(rows: HawkRow[]): Record<Status, number> {
  const out: Record<Status, number> = { buy: 0, high: 0, low: 0, normal: 0, learning: 0 }
  for (const r of rows) out[r.status] += 1
  return out
}

/** The IV history as an SVG path in a w × h box, and a function placing an IV on its height. */
export function linePath(values: number[], w: number, h: number): { d: string; y: (v: number) => number; low: number; high: number } {
  const low = Math.min(...values)
  const high = Math.max(...values)
  const y = (v: number) => h - (place(v, low, high) / 100) * h
  const step = values.length > 1 ? w / (values.length - 1) : 0
  return { d: values.map((v, i) => `${i ? 'L' : 'M'}${(i * step).toFixed(1)} ${y(v).toFixed(1)}`).join(''), y, low, high }
}
