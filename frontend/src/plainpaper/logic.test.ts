import { expect, test } from 'vitest'
import { pct, sumUp } from './logic'

test('percent never shows a negative zero', () => {
  expect([pct(-0.0001), pct(-0.133), pct(0.5)]).toEqual(['0.0%', '−13.3%', '50.0%'])
})
test('before the first trade it is just cash', () => {
  expect(sumUp({ size: 500_000, days: [] })).toMatchObject({ equity: 500_000, result: 0, gap: 0, worstDrop: 0 })
})
test('result, gap and worst drop', () => {
  const d = [{ day: 'a', equity: 495_000, expected: 495_010, drawdown: -0.01 }, { day: 'b', equity: 505_000, expected: 505_020, drawdown: 0 }]
  expect(sumUp({ size: 500_000, days: d })).toMatchObject({ result: 5_000, gap: -20, worstDrop: -0.01 })
})
