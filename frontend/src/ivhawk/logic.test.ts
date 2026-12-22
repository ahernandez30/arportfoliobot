import { describe, expect, it } from 'vitest'
import { counts, linePath, place } from './logic'
import type { HawkRow } from './types'

describe('IV Hawk display', () => {
  it('places a value on the bar and keeps it inside', () => {
    expect(place(0.4, 0.3, 0.5)).toBeCloseTo(50)
    expect(place(0.9, 0.3, 0.5)).toBe(100)
    expect(place(0.1, 0.3, 0.5)).toBe(0)
    expect(place(0.4, 0.4, 0.4)).toBe(50)
  })
  it('counts each state', () => {
    const c = counts([{ status: 'high' }, { status: 'high' }, { status: 'buy' }] as HawkRow[])
    expect([c.high, c.buy, c.normal]).toEqual([2, 1, 0])
  })
  it('draws low at the bottom and high at the top', () => {
    const p = linePath([0.3, 0.5, 0.4], 100, 40)
    expect(p.d).toBe('M0.0 40.0L50.0 0.0L100.0 20.0')
    expect(p.y(0.4)).toBeCloseTo(20)
  })
})
