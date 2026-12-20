export type Verdict = 'strong_buy' | 'buy' | 'wait' | 'avoid' | 'strong_avoid'
export type Action = 'swap' | 'roll' | 'hold' | 'reduce'

export type Part = { key: string; name: string; points: number; max: number; missing: boolean; why: string }

export type StockRow = {
  symbol: string
  in_watchlist: boolean
  verdict: Verdict | null
  word?: string
  score: number | null
  basis?: string
  flags?: string[]
  message?: string
  technical?: { score: number; label: 'good' | 'medium' | 'bad'; reason: string; support: number | null; resistance: number | null; rsi: number | null } | null
  fundamental?: { score: number; parts: Part[] } | null
  days_to_earnings?: number | null
  note_key: string | null
}

export type Check = { key: string; name: string; pass: boolean; unknown: boolean; text: string }
export type Checklist = { leg: string; label: string; direction: 'away' | 'home' | 'across' | null; edge: number | null; checks: Check[]; all_pass: boolean; blocked_by: string[] }

export type GroupRow = {
  id: number
  name: string
  action: Action | null
  title: string
  reasons: { tone: 'good' | 'bad' | 'warn' | 'info'; text: string }[]
  held?: string
  underlying?: string
  dte?: number | null
  iv_rank?: number | null
  edge?: number | null
  stock_verdict?: Verdict | null
  checklists: Checklist[]
  home_checks: Check[]
  home_ok: boolean | null
  home_label?: string | null
  note_key: string | null
}

export type DecisionData = {
  as_of: string
  detail: string | null
  keys: { tradier: boolean; finnhub: boolean; anthropic: boolean }
  scale: { min: number; verdict: Verdict; word: string }[]
  stocks: StockRow[]
  groups: GroupRow[]
  notes: Record<string, string>
}
