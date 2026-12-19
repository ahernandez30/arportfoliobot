import { describe, expect, it } from 'vitest'
import { ago, cap, daysUntil, intervalLabel, rangeSpot, toneWord } from './logic'

describe('fundamentals logic', () => {
  it('labels intervals', () => {
    expect(intervalLabel(15)).toBe('15 min')
    expect(intervalLabel(60)).toBe('1 hour')
    expect(intervalLabel(240)).toBe('4 hours')
  })
  it('says how long ago', () => {
    const now = Date.parse('2026-12-15T16:00:00Z')
    expect(ago(null, now)).toBe('never')
    expect(ago('2026-12-15T15:30:00Z', now)).toBe('30m ago')
    expect(ago('2026-12-13T16:00:00Z', now)).toBe('2d ago')
  })
  it('counts days to a date', () => {
    expect(daysUntil('2026-12-20', new Date(2026, 11, 15))).toBe(5)
    expect(daysUntil('2026-12-15', new Date(2026, 11, 15, 23))).toBe(0)
  })
  it('reads the tone', () => {
    expect(toneWord(undefined).word).toBe('No read yet')
    expect(toneWord({ bullish: 4, bearish: 1, neutral: 3 }).word).toBe('Bullish')
    expect(toneWord({ bullish: 0, bearish: 2, neutral: 0 }).word).toBe('Bearish')
    expect(toneWord({ bullish: 2, bearish: 2, neutral: 0 }).word).toBe('Mixed')
  })
  it('formats market cap and range', () => {
    expect(cap(1_250_000)).toBe('$1.25T')
    expect(cap(85_300)).toBe('$85.3B')
    expect(rangeSpot(100, 200, 150)).toBe(0.5)
    expect(rangeSpot(100, 200, 250)).toBe(1)
    expect(rangeSpot(undefined, 200, 150)).toBeNull()
  })
})
