import type { Order, PlainPaper } from '../plainpaper/types'
import type { Status } from '../paper41a/types'

export type Paper83A = Pick<PlainPaper, 'size' | 'lock_problem' | 'chain_ok'> & {
  first_decision: string
  run: { version: string; config_hash: string; start_day: string | null; status: Status; detail: string } | null
  days: { day: string; equity: number; spy: number; drawdown: number }[]
  orders: Order[]
  last: (NonNullable<PlainPaper['last']> & { gross: number }) | null
  decision: {
    day: string; trade_next: boolean; resets_sectors: boolean; trades_month_end: boolean; sells_next: string[]; cuts_to_limit: boolean
    target_weights: Record<string, number>
    month_end_flow: { signal_day?: string; bought_at?: string; sold_at?: string; buys?: string; SPY_month?: number; TLT_month?: number }
  } | null
}
