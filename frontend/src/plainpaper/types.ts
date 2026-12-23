export type Status = 'starting' | 'running' | 'waiting' | 'stopped'
export type Order = { day: string; fund: string; side: 'buy' | 'sell'; shares: number; fill: number; value: number; cost: number; why: string[] }
export type Dip = { rsi2: number; score: number; held: boolean }
export type PlainPaper = {
  size: number
  lock_problem: string | null
  chain_ok: boolean
  run: { version: string; config_hash: string; start_day: string | null; status: Status; detail: string } | null
  days: { day: string; equity: number; expected: number; drawdown: number }[]
  orders: Order[]
  last: { day: string; equity: number; cash: number; holdings: { fund: string; shares: number; close: number; value: number; weight: number }[] } | null
  decision: { day: string; exposure_next: number; reset_next: boolean; dip: Record<'SPY' | 'QQQ', Dip>; target_weights: Record<string, number> } | null
}
