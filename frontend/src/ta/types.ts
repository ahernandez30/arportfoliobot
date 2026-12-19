export type Label = 'good' | 'medium' | 'bad'

export type Row = {
  symbol: string
  last?: number | null
  change_pct?: number | null
  score?: number
  label?: Label
  prev_label?: Label | null
  reason?: string
  error?: string
}

export type Part = { key: string; name: string; points: number; max: number; why: string }
export type Level = { price: number; touches: number; last_time: number; kind: 'support' | 'resistance' }
export type Trendline = { kind: 'up' | 'down'; t1: number; p1: number; t2: number; p2: number; t_end: number; p_end: number; broken: boolean }

export type Analysis =
  | { enough: false; message: string }
  | {
      enough: true
      score: number
      label: Label
      prev_label: Label | null
      reason: string
      stretched: boolean
      parts: Part[]
      indicators: { last: number; sma20: number | null; sma50: number | null; sma200: number | null; rsi: number | null; macd_hist: number | null; atr: number | null; atr_pct: number | null }
      levels: Level[]
      trendlines: Trendline[]
      support: Level | null
      resistance: Level | null
    }

export type Bar = { time: number; open: number; high: number; low: number; close: number; volume: number }
export type Point = { time: number; price: number }
export type Drawing = { id: number; symbol: string; kind: 'trend' | 'hline'; points: Point[]; color: string }

export type Detail = { symbol: string; realtime: boolean; analysis: Analysis; bars: Bar[]; drawings: Drawing[] }
