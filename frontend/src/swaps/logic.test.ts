import { describe, expect, it } from 'vitest'
import { contractLines, formatIv, formatPts, ivWord, legLabel, maxBuy, median, ordinal, rangePos, rangeStart, swapCash } from './logic'

describe('swaps logic', () => {
  it('formats volatility', () => {
    expect(formatIv(0.4412)).toBe('44.1%')
    expect(formatIv(null)).toBe('—')
    expect(formatPts(1.234)).toBe('+1.2 pts')
    expect(formatPts(-0.5)).toBe('−0.5 pts')
  })

  it('labels a contract', () => {
    expect(legLabel({ underlying: 'TSLA', option_type: 'call', strike: 500, expiration: '2028-01-21' })).toBe('TSLA 500C Jan 21 2028')
    expect(legLabel({ underlying: 'SPY', option_type: 'put', strike: 512.5, expiration: '2027-06-17' })).toBe('SPY 512.5P Jun 17 2027')
  })

  it('places a value in its range', () => {
    expect(rangePos(0.5, 0.4, 0.6)).toBeCloseTo(50)
    expect(rangePos(0.7, 0.4, 0.6)).toBe(100)
    expect(rangePos(null, 0.4, 0.6)).toBeNull()
  })

  it('reads rich or cheap', () => {
    const s = { current: 0.5, average: 0.5, high: 0.6, low: 0.4, rank: 80, percentile: 80, days: 40, change_1d: 0, change_5d: 0, first_day: null }
    expect(ivWord(s).tone).toBe('rich')
    expect(ivWord({ ...s, percentile: 20 }).tone).toBe('cheap')
    expect(ivWord({ ...s, days: 3 }).tone).toBe('none')
  })

  it('works out swap cash and counts', () => {
    expect(swapCash(10, 41, 40, 10.2, 0.65)).toBeCloseTo(167.5)
    expect(maxBuy(10, 46, 10, 0)).toBe(46)
    expect(maxBuy(10, 40, 10, 0.65)).toBe(39)
    expect(ordinal(1)).toBe('1st')
    expect(ordinal(12)).toBe('12th')
    expect(ordinal(83)).toBe('83rd')
  })
})

describe('contract chart lines', () => {
  const rows = [
    { day: '2026-12-01', iv: 0.4, price: 10, underlying: 100, open_interest: null },
    { day: '2026-12-02', iv: 0.5, price: 11, underlying: 101, open_interest: 500 },
    { day: '2026-12-03', iv: 0.6, price: 12, underlying: 102, open_interest: 520 },
    { day: '2026-12-04', iv: null, price: null, underlying: 103, open_interest: 530 },
  ]
  it('builds each measure, skipping missing days', () => {
    const l = contractLines(rows, null)
    expect(l.stock.map((p) => p.value)).toEqual([100, 101, 102, 103])
    expect(l.oi.map((p) => p.time)).toEqual(['2026-12-02', '2026-12-03', '2026-12-04'])
    expect(l.iv.map((p) => p.value)).toEqual([40, 50, 60])
    expect(l.median.every((p) => p.value === 50)).toBe(true)
    expect(l.median).toHaveLength(4)
  })
  it('keeps the median over all history when the range is shorter', () => {
    const l = contractLines(rows, '2026-12-03')
    expect(l.stock).toHaveLength(2)
    expect(l.median[0].value).toBe(50)
  })
  it('works out medians and ranges', () => {
    expect(median([3, 1, 2])).toBe(2)
    expect(median([1, 2, 3, 4])).toBe(2.5)
    expect(median([])).toBeNull()
    expect(rangeStart('3M', '2026-12-19')).toBe('2026-09-19')
    expect(rangeStart('ALL', '2026-12-19')).toBeNull()
  })
})

describe('chain picker', () => {
  it('shows the strikes nearest the price', async () => {
    const { nearPrice } = await import('./logic')
    const rows = Array.from({ length: 40 }, (_, i) => ({ strike: 100 + i * 5 }))
    const shown = nearPrice(rows, 201, 3, false)
    expect(shown.map((r) => r.strike)).toEqual([185, 190, 195, 200, 205, 210, 215])
    expect(nearPrice(rows, 201, 3, true)).toHaveLength(40)
  })
})
