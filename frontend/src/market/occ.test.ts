import { describe, expect, it } from 'vitest'
import { occSymbol } from './occ'

describe('occSymbol', () => {
  it('builds the Tradier option symbol', () => {
    expect(occSymbol('TSLA', '2028-01-21', 'call', 500)).toBe('TSLA280121C00500000')
    expect(occSymbol('spy', '2027-06-17', 'put', 512.5)).toBe('SPY270617P00512500')
    expect(occSymbol('BRK.B', '2027-01-15', 'call', 7.5)).toBe('BRKB270115C00007500')
  })
})
