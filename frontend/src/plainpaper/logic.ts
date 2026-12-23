import type { PlainPaper, Status } from './types'

export const STATUS_WORD: Record<Status, string> = { starting: 'Starting', running: 'Running', waiting: 'Waiting', stopped: 'Stopped' }

export function pct(v: number, digits = 1): string {
  const s = (Math.abs(v) * 100).toFixed(digits)
  return `${v < 0 && Number(s) !== 0 ? '−' : ''}${s}%`
}

/** The headline numbers. Before the first trades the account is simply its starting cash. */
export function sumUp(d: Pick<PlainPaper, 'size' | 'days'>) {
  const last = d.days.at(-1)
  const equity = last?.equity ?? d.size
  const expected = last?.expected ?? d.size
  return { equity, expected, result: equity - d.size, resultPct: equity / d.size - 1, gap: equity - expected, worstDrop: Math.min(0, ...d.days.map((x) => x.drawdown)) }
}
