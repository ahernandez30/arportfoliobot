/** Shapes returned by /api/swaps (see backend app/swaps.py for what each number means). */

export type LegKey = 'a' | 'b' | 'c' | 'd' | 'e' | 'f' | 'g' | 'h' | 'i' | 'j' | 'k' | 'l'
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
  direction: 'away' | 'home' | 'across'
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

export type Target = { leg: LegKey; ticket: Ticket; suggestion: Suggestion }

export type PairView = {
  legs: Partial<Record<LegKey, LegView>>
  targets: Target[]
  best: LegKey | null
  roll_due: LegKey[]
  position: { held_value_bid: number | null; held_value_mid: number | null; cash: number; total_bid: number | null; cost: number | null; result: number | null }
}

export type LegInfo = { key: LegKey; contract: string; underlying: string; option_type: OptionType; strike: number; expiration: string; ref_qty: number; label: string; opened_dte: number | null; opened_otm_pct: number | null }

export type SwapEventRow = {
  id: number
  at: string
  from_leg: LegKey
  to_leg: LegKey
  from_label: string
  to_label: string
  sold_qty: number
  sold_price: number
  bought_qty: number
  bought_price: number
  fees: number
  cash_change: number
  note: string
  kind: 'swap' | 'roll'
  checks?: { key: string; name: string; pass: boolean; unknown?: boolean; text: string }[]
  auto: boolean
}

export type CandidateRow = {
  id: number
  contract: string
  underlying: string
  option_type: OptionType
  strike: number
  expiration: string
  score: number
  found_at: string | null
  label: string
  dte: number
  otm_pct: number
  bid: number
  ask: number
  mid: number
  spread_pct: number
  open_interest: number | null
  volume: number | null
  iv: number
  iv_median: number
  iv_high: number
  iv_low: number | null
  iv_percentile: number | null
  history_days: number
}

/** A swap group: two to twelve contracts, one of them the Real Position (`held`). */
export type Pair = {
  id: number
  name: string
  status: 'active' | 'archived'
  home: LegKey
  held: LegKey
  home_qty: number
  held_qty: number
  cash: number
  home_cost: number | null
  alert_usd: number
  linked: boolean
  fee_per_contract: number
  note: string
  created_at: string | null
  legs: LegInfo[]
  book: 'real' | 'paper'
  auto: boolean
  source_id: number | null
  roll_at_dte: number
  last_auto_at: string | null
  candidates: CandidateRow[]
  scanned: string | null
  swaps: number
  events: SwapEventRow[]
  view: PairView | null
}

export type Listing = { as_of: string; realtime: boolean; detail: string | null; pairs: Pair[]; max_legs: number; scan?: { new: number } }

export type RollPreview = { underlying: string; option_type: OptionType; strike: number; expiration: string; contract: string; bid: number; ask: number; dte: number; otm_pct: number | null; label: string; old_bid: number | null; old_ask: number | null; held: boolean; qty: number }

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

export type DailyRow = { day: string; iv: number | null; price: number | null; underlying: number | null; open_interest: number | null; source: 'close' | 'live' }

export type History = {
  marks: { time: number; held: LegKey; legs: Partial<Record<LegKey, { bid: number | null; ask: number | null; iv: number | null; edge: number | null }>> }[]
  iv: Partial<Record<LegKey, DailyRow[]>>
  events: { at: string; from_leg: LegKey; to_leg: LegKey }[]
}
