/** Shapes returned by /api/swaps (see backend app/swaps.py for what each number means). */

export type LegKey = 'a' | 'b'
export type OptionType = 'call' | 'put'

export type IvStats = {
  current: number | null
  average: number | null
  high: number | null
  low: number | null
  rank: number | null
  percentile: number | null
  days: number
  change_1d: number | null
  change_5d: number | null
  first_day: string | null
}

export type LegView = {
  leg: LegKey
  contract: string
  underlying: string
  option_type: OptionType
  strike: number
  expiration: string
  label: string
  held: boolean
  found: boolean
  bid: number | null
  ask: number | null
  last: number | null
  mid: number | null
  spread_pct: number | null
  open_interest: number | null
  oi_change: number | null
  volume: number | null
  under_price: number | null
  under_change_pct: number | null
  dte: number | null
  otm_pct: number | null
  intrinsic: number | null
  extrinsic: number | null
  extrinsic_pct: number | null
  iv: number | null
  iv_provider: number | null
  delta: number | null
  theta: number | null
  theta_pct: number | null
  leverage: number | null
  iv_stats: IvStats | null
}

export type Ticket = {
  direction: 'away' | 'home'
  sell_leg: LegKey
  sell_qty: number
  sell_price: number | null
  buy_leg: LegKey
  buy_price: number | null
  proceeds: number | null
  ref_qty: number
  ref_cost: number | null
  edge: number | null
  edge_pct: number | null
  max_qty: number | null
  extra_qty: number | null
  suggested_qty: number | null
  suggested_cash: number | null
  breakeven_ratio: number | null
  ratio_now: number | null
}

export type Reason = { tone: 'good' | 'bad' | 'warn' | 'info'; text: string }
export type Suggestion = { verdict: 'swap' | 'close' | 'hold' | 'no_data'; title: string; score: number; reasons: Reason[] }

export type PairView = {
  legs: Record<LegKey, LegView>
  ticket: Ticket
  suggestion: Suggestion
  position: { held_value_bid: number | null; held_value_mid: number | null; cash: number; total_bid: number | null; cost: number | null; result: number | null }
}

export type LegInfo = { contract: string; underlying: string; option_type: OptionType; strike: number; expiration: string }

export type SwapEventRow = {
  id: number
  at: string
  from_leg: LegKey
  sold_qty: number
  sold_price: number
  bought_qty: number
  bought_price: number
  fees: number
  cash_change: number
  note: string
}

export type Pair = {
  id: number
  name: string
  status: 'active' | 'archived'
  held: LegKey
  home_qty: number
  held_qty: number
  ref_qty: number
  cash: number
  a_cost: number | null
  alert_usd: number
  fee_per_contract: number
  note: string
  created_at: string | null
  a: LegInfo
  b: LegInfo
  swaps: number
  events: SwapEventRow[]
  view: PairView | null
}

export type Listing = { as_of: string; realtime: boolean; detail: string | null; pairs: Pair[] }

export type Candidate = {
  contract: string
  underlying: string
  option_type: OptionType
  strike: number
  expiration: string
  dte: number
  otm_pct: number
  bid: number | null
  ask: number | null
  mid: number | null
  spread_pct: number | null
  open_interest: number | null
  volume: number | null
  iv: number | null
  iv_provider: number | null
  delta: number | null
  theta_pct: number | null
  leverage: number | null
  iv_vs_exp: number | null
}

export type Candidates = {
  symbol: string
  underlying: { last: number | null; change_pct: number | null }
  expirations: string[]
  rows: Candidate[]
  realtime: boolean
}

export type History = {
  marks: { time: number; held: LegKey; edge: number | null; a_bid: number | null; a_ask: number | null; b_bid: number | null; b_ask: number | null; a_iv: number | null; b_iv: number | null }[]
  iv: Record<LegKey, { day: string; iv: number | null; price: number | null; underlying: number | null; open_interest: number | null; source: 'close' | 'live' }[]>
  events: { at: string; from_leg: LegKey }[]
}
