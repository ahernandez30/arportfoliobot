import { describe, expect, it } from 'vitest'
import { extendLine, snapTime } from './logic'

describe('ta logic', () => {
  it('extends a trendline to the last bar', () => {
    const pts = extendLine([{ time: 0, price: 10 }, { time: 10, price: 20 }], 30)
    expect(pts).toEqual([{ time: 0, price: 10 }, { time: 10, price: 20 }, { time: 30, price: 40 }])
    expect(extendLine([{ time: 0, price: 10 }, { time: 10, price: 20 }], 10)).toHaveLength(2)
  })
  it('snaps to the nearest bar', () => {
    expect(snapTime([0, 100, 200], 140)).toBe(100)
    expect(snapTime([0, 100, 200], 160)).toBe(200)
    expect(snapTime([], 5)).toBeNull()
  })
})
