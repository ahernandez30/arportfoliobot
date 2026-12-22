export type Status = 'buy' | 'high' | 'low' | 'normal' | 'learning'

export type HawkRow = {
  contract: string
  label: string
  underlying: string
  underlying_price: number | null
  days_left: number
  otm_pct: number | null
  sources: string[]
  added: boolean
  live: boolean
  as_of: string | null
  iv: number | null
  price: number | null
  status: Status
  reason: string
  three_months: { pctile: number | null; days: number; median: number | null; low?: number; high?: number } | null
  six_months: { days: number; median: number | null; low: number | null; high: number | null } | null
  change5: number | null
  trend: 'rising' | 'falling' | 'flat' | null
  drop_pct: number | null
  /** Inside what the study covered: a call about 18 months out and 20% out of the money. */
  tested: boolean
  history: [string, number][]
}

export type HawkData = {
  as_of: string
  in_session: boolean
  has_key: boolean
  detail: string | null
  rules: { high_top_pct: number; drop_pct: number; drop_days: number }
  rows: HawkRow[]
}
