import { pct } from '../plainpaper/logic'
import type { Paper83A } from './types'

/** The headline numbers. Before the first trades the account is simply its starting cash. */
export function sumUp(d: Pick<Paper83A, 'size' | 'days'>) {
  const last = d.days.at(-1)
  const equity = last?.equity ?? d.size
  const spy = last?.spy ?? d.size
  return { equity, spy, result: equity - d.size, resultPct: equity / d.size - 1, gap: equity - spy, worstDrop: Math.min(0, ...d.days.map((x) => x.drawdown)) }
}

/** What the last decision means, in words. */
export function plan(q: NonNullable<Paper83A['decision']>, day: (iso: string) => string): [string, string][] {
  const m = q.month_end_flow
  const out: [string, string][] = [
    ['Next close', q.trade_next ? 'it trades.' : 'no trade is due.'],
    ['Nine sector funds', q.resets_sectors ? 'reset to equal sizes at the next close.' : 'no change until the next month begins.'],
  ]
  const held = ['SPY', 'TLT'].find((f) => q.target_weights[f])
  if (q.sells_next.length) out.push(['Month-end trade', `sells ${q.sells_next.join(', ')} at the next close.`])
  else if (held && q.trades_month_end) out.push(['Month-end trade', `buys ${held} at the next close, the weaker of the two this month (SPY ${pct(m.SPY_month!)}, TLT ${pct(m.TLT_month!)}).`])
  else if (held) out.push(['Month-end trade', `holds ${held}, to be sold at the ${day(m.sold_at!)} close.`])
  else if (m.signal_day && m.signal_day > q.day) out.push(['Month-end trade', `picks SPY or TLT at the ${day(m.signal_day)} close and buys at the ${day(m.bought_at!)} close.`])
  else out.push(['Month-end trade', 'none open.'])
  if (q.cuts_to_limit) out.push(['Limit', 'prices carried it past 1.5 times its value, so it is cut at the next close.'])
  return out
}
