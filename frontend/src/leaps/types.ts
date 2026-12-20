export type Check = { key: string; name: string; pass: boolean; unknown?: boolean; text: string }

export type Row = {
  symbol: string
  spot?: number | null
  pullback?: { pct: number | null; high: number | null }
  checks: Check[]
  ready: boolean
  held?: boolean
  note?: string
  size_pct?: number | null
  support?: number | null
  contract?: { label: string; contract: string; dte: number; otm_pct: number; bid: number; ask: number; iv: number | null; open_interest: number | null } | null
}

export type Config = {
  enabled: boolean
  pile_cash: number
  base_pct: number
  max_pct: number
  max_open: number
  last_run_at: string | null
  last_result: { at?: string; traded?: boolean; done?: string[]; errors?: string[]; rows?: Record<string, Row> }
}

export type Position = {
  id: number
  symbol: string
  contract: string
  strike: number
  expiration: string
  dte: number
  qty: number
  entry_price: number
  entry_at: string
  opened_otm_pct: number
  support: number | null
  status: 'open' | 'closed'
  exit_price: number | null
  exit_at: string | null
  exit_reason: string
  invested: number
  returned: number
  rolls: number
  bid: number | null
  ask: number | null
  value: number | null
  result: number | null
  result_pct: number | null
}

export type LeapsData = {
  config: Config
  has_key: boolean
  totals: { pile_cash: number; in_trades: number; pile_total: number; open: number; closed_result: number; closed: number; wins: number }
  positions: Position[]
  events: { id: number; position_id: number | null; at: string; kind: string; text: string; checks: Check[] }[]
}
