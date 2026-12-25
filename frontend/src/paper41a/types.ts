import type { Dip, Order, PlainPaper } from '../plainpaper/types'

export type Status = 'starting' | 'ready' | 'running' | 'waiting' | 'stopped'
export type Paper41A = Omit<PlainPaper, 'run' | 'last' | 'decision'> & {
  first_decision: string
  run: { version: string; config_hash: string; start_day: string | null; status: Status; detail: string } | null
  orders: Order[]
  last: (NonNullable<PlainPaper['last']> & { gross: number }) | null
  decision: {
    day: string; exposure_next: number; trade_next: boolean; capped: string[]; dip: Record<'SPY' | 'QQQ', Dip>
    month_end_flow: { signal_day?: string; sold_at?: string; buys?: string }; target_weights: Record<string, number>
  } | null
}
export const STATUS_WORD: Record<Status, string> = { starting: 'Starting', ready: 'Ready', running: 'Running', waiting: 'Waiting', stopped: 'Stopped' }
