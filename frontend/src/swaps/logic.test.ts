import { describe, expect, it } from 'vitest'
import { formatIv, formatPts, ivWord, legLabel, maxBuy, ordinal, rangePos, swapCash } from './logic'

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
