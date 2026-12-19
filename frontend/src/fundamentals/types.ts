export type Kind = 'news' | 'rating' | 'earnings' | 'filing' | 'insider' | 'event'
export type Sentiment = 'bullish' | 'bearish' | 'neutral'

export type Item = {
  id: number
  symbol: string
  kind: Kind
  title: string
  url: string
  source: string
  published_at: string
  event_date: string | null
  summary: string
  sentiment: Sentiment | null
  importance: number | null
  summarized: boolean
  body: string
}

export type Snapshot = {
  updated_at: string
  metrics?: Partial<Record<
    'market_cap_m' | 'pe' | 'pe_basic' | 'ps' | 'pb' | 'revenue_growth' | 'eps_growth' | 'gross_margin' |
    'operating_margin' | 'net_margin' | 'high_52w' | 'low_52w' | 'beta' | 'dividend_yield' | 'current_ratio' |
    'debt_to_equity', number>>
  consensus?: { period: string | null; buy: number; hold: number; sell: number; buys?: number; sells?: number; prev?: { buy: number; hold: number; sell: number } }
  price_target?: { targetHigh?: number; targetLow?: number; targetMean?: number; targetMedian?: number; lastUpdated?: string }
  last_earnings?: { actual?: number | null; estimate?: number | null; surprisePercent?: number | null; period?: string; quarter?: number; year?: number }
  next_earnings?: { date: string; hour?: string; epsEstimate?: number | null; revenueEstimate?: number | null }
}

export type LastResult = {
  at?: string
  ok?: boolean
  tickers?: number
  new?: number
  summarized?: number
  errors?: string[]
  error?: string
  note?: string
  calls?: number
  requested?: boolean
}

export type Status = {
  enabled: boolean
  interval_minutes: number
  last_run_at: string | null
  last_result: LastResult
  keys: { finnhub: boolean; anthropic: boolean }
}

export type Listing = {
  status: Status
  watchlist: string[]
  snapshots: Record<string, Snapshot>
  tone_7d: Record<string, Record<Sentiment, number>>
  items: Item[]
  upcoming: Item[]
  undated_events: Item[]
}
