import { expect, test } from 'vitest'
import { plan, sumUp } from './logic'

const q = { day: '2027-01-04', trade_next: false, resets_sectors: false, trades_month_end: false, sells_next: [] as string[], cuts_to_limit: false, target_weights: { XLK: 0.083333 } as Record<string, number>,
  month_end_flow: { signal_day: '2027-01-21', bought_at: '2027-01-22', sold_at: '2027-01-29' } as { signal_day: string; bought_at: string; sold_at: string; buys?: string; SPY_month?: number; TLT_month?: number } }
const line = (d: typeof q) => plan(d, (x) => x).at(-1)![1]
const picked = { ...q, day: '2027-01-21', trades_month_end: true, target_weights: { TLT: 0.75 } as Record<string, number>, month_end_flow: { ...q.month_end_flow, buys: 'TLT', SPY_month: 0.02, TLT_month: -0.01 } }

test('the month-end trade is told step by step', () => {
  expect(line(q)).toContain('picks SPY or TLT at the 2027-01-21 close')
  expect(line(picked)).toBe('buys TLT at the next close, the weaker of the two this month (SPY 2.0%, TLT −1.0%).')
  expect(line({ ...picked, day: '2027-01-25', trades_month_end: false })).toBe('holds TLT, to be sold at the 2027-01-29 close.')
  expect(line({ ...picked, day: '2027-01-28', target_weights: {}, sells_next: ['TLT'] })).toBe('sells TLT at the next close.')
  expect(line({ ...picked, day: '2027-01-29', trades_month_end: false, target_weights: {} })).toBe('none open.')
})
test('a December trade that was never joined is not shown as open', () => {
  expect(plan({ ...picked, day: '2026-12-31', resets_sectors: true, trade_next: true, trades_month_end: false, target_weights: {},
    month_end_flow: { ...picked.month_end_flow, signal_day: '2026-12-22', bought_at: '2026-12-23', sold_at: '2026-12-31' } }, (x) => x).at(-1)![1]).toBe('none open.')
})
test('compared with the same money in SPY', () => {
  expect(sumUp({ size: 500_000, days: [] })).toMatchObject({ equity: 500_000, gap: 0, worstDrop: 0 })
  expect(sumUp({ size: 500_000, days: [{ day: 'a', equity: 490_000, spy: 495_000, drawdown: -0.02 }] })).toMatchObject({ result: -10_000, gap: -5_000, worstDrop: -0.02 })
})
