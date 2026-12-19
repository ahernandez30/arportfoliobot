import type { Label, Point } from './types'

export const LABEL_WORD: Record<Label, string> = { good: 'Good', medium: 'Medium', bad: 'Bad' }

/** A drawn trendline as chart points: from its first point, through its second, out to the last bar. */
export function extendLine(points: Point[], lastTime: number): Point[] {
  const [a, b] = points
  if (!a || !b || b.time === a.time) return points
  const slope = (b.price - a.price) / (b.time - a.time)
  const out = [a, b]
  if (lastTime > b.time) out.push({ time: lastTime, price: b.price + slope * (lastTime - b.time) })
  return out
}

/** The bar time nearest to a clicked time, so drawn points sit on real candles. */
export function snapTime(times: number[], t: number): number | null {
  if (!times.length) return null
  let best = times[0]
  for (const x of times) if (Math.abs(x - t) < Math.abs(best - t)) best = x
  return best
}

export function money(v: number | null | undefined): string {
  return v == null ? '—' : `$${v.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}
