import type { Kind, Sentiment } from './types'

export const KIND_LABEL: Record<Kind, string> = {
  news: 'News', rating: 'Analysts', earnings: 'Earnings', filing: 'SEC filing', insider: 'Insider', event: 'Event',
}

export const INTERVALS = [15, 30, 60, 120, 240, 480]

export function intervalLabel(m: number): string {
  return m < 60 ? `${m} min` : m === 60 ? '1 hour' : `${m / 60} hours`
}

/** "2h ago", "3d ago" — how long since a time. */
export function ago(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return 'never'
  const s = Math.max(0, (now - new Date(iso).getTime()) / 1000)
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.floor(s / 60)}m ago`
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`
  return `${Math.floor(s / 86400)}d ago`
}

/** Days from today to a YYYY-MM-DD date, read as a calendar day. */
export function daysUntil(date: string, today = new Date()): number {
  const [y, m, d] = date.split('-').map(Number)
  const t = Date.UTC(today.getFullYear(), today.getMonth(), today.getDate())
  return Math.round((Date.UTC(y, m - 1, d) - t) / 86400000)
}

/** One word for the last 7 days of summaries: more bullish than bearish, or the reverse, or mixed. */
export function toneWord(t: Record<Sentiment, number> | undefined): { word: string; cls: string } {
  if (!t || t.bullish + t.bearish + t.neutral === 0) return { word: 'No read yet', cls: '' }
  if (t.bullish >= 2 * Math.max(1, t.bearish)) return { word: 'Bullish', cls: 'gain' }
  if (t.bearish >= 2 * Math.max(1, t.bullish)) return { word: 'Bearish', cls: 'loss' }
  return { word: 'Mixed', cls: '' }
}

export function pct(v: number | null | undefined, digits = 1): string {
  return v == null ? '—' : `${v > 0 ? '+' : ''}${v.toFixed(digits)}%`
}

export function plain(v: number | null | undefined, digits = 2): string {
  return v == null ? '—' : v.toLocaleString('en-US', { maximumFractionDigits: digits, minimumFractionDigits: 0 })
}

/** Market cap in millions → "$1.2T", "$85.3B". */
export function cap(m: number | null | undefined): string {
  if (m == null) return '—'
  if (m >= 1e6) return `$${(m / 1e6).toFixed(2)}T`
  if (m >= 1e3) return `$${(m / 1e3).toFixed(1)}B`
  return `$${m.toFixed(0)}M`
}

/** Where today's price sits in the 52-week range, 0 to 1. */
export function rangeSpot(low?: number, high?: number, last?: number): number | null {
  if (low == null || high == null || last == null || high <= low) return null
  return Math.min(1, Math.max(0, (last - low) / (high - low)))
}
