/** Shapes returned by /api/position (see backend app/position.py). */

export type HoldingKind = 'cash' | 'stock' | 'option'

export type HoldingRow = {
  id: number
  kind: HoldingKind
  symbol: string
  option_type: 'call' | 'put' | null
  strike: number | null
  expiration: string | null
  label: string
  name: string
  quantity: number
  cost: number | null
  price: number | null
  price_source: 'cash' | 'last' | 'mid' | 'expired' | 'none'
  prev_close?: number | null
  value: number | null
  day_change: number | null
  gain: number | null
  gain_pct: number | null
  pct: number | null
  underlying_last?: number | null
  days_left?: number | null
}

export type PositionSummary = {
  totals: {
    total: number
    cash: number
    swap_cash: number
    cash_pile: number
    invested: number
    day_change: number
    day_change_pct: number | null
    cost: number | null
    gain: number | null
    gain_pct: number | null
    unpriced: number
    count: number
  }
  holdings: HoldingRow[]
  prices: { available: boolean; realtime: boolean; detail: string | null }
  as_of: string
}

export type HoldingInput = {
  kind: HoldingKind
  symbol?: string
  option_type?: 'call' | 'put' | null
  strike?: number | null
  expiration?: string | null
  quantity: number
  cost?: number | null
  label?: string
}
