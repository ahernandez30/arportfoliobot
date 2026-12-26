# 83A paper account: specification
**Status: FROZEN v1.0, 25 Dec 2026. Paper account approved by Rafael on 25 Dec 2026.** No rule may change after this. Any change is a new version with its own account and needs Rafael's approval. Written from the tested code: r38.py (SHA-256 651992ae5f5ecedc0e273c9074a6243328e923043946e8be054b3b75a2fd834a), planned in PREREG_round38.md (d8d507b6ac4b63ea4ba5cd60389b5947b362d03a9cefc05a20628894b9099284). No trading rule was changed for it.

| Backtest, $500,000 | 83A | SPY |
|---|---|---|
| 2009-2023, per year (with / without interest on cash) | +15.56% / +15.37% | +13.86% |
| Worst drop 2009-2023 | -26.4% | -33.7% |
| Worst year 2009-2023 | +1.22% | |
| Worst drop when 2008 is included | -37.8% | |
| At 0.10% a trade, 2009-2023 | +14.09%, one year just below zero (-0.06%) | |

**It has failed some tests.** Decided and traded one day late, 2009-2023 falls to +13.34% a year with a losing year (-4.14%), behind SPY. It depends on the month-end trade: with T-bills in its place it made +10.19% a year. Its one look at 2024-2026 beat SPY by a small margin and was behind SPY at the end of October 2026. Thousands of versions were tried before it, so expect live results to be weaker.

## 1. Account
Paper only, $500,000, separate from plain-1.0 and 41A, which stay untouched. US-listed funds and cash. No options, no shorting. **It borrows** on the days it holds the month-end trade, up to 1.5x. A real version would need a margin account. No broker is connected.

## 2. The two parts
| Part | Size | Funds | Trades |
|---|---|---|---|
| Sectors | 0.75 x the account's value, 1/9 each (8.333%) | XLB XLE XLF XLI XLK XLP XLU XLV XLY | At the close after each month's last close: reset to equal sizes |
| Month-end trade (39A) | 0.75 x the account's value | SPY or TLT | Its own two closes a month |

**Month-end trade.** T = the month's last scheduled trading day, T-1 the one before, and so on.
1. At the close of T-6 compare SPY's and TLT's total returns since the last close of the previous month.
2. Buy the weaker one (TLT if equal) at the close of T-5.
3. Sell it at the close of T. Otherwise that part is in cash.
4. Months with fewer than 8 trading days are skipped. An unplanned market closure does not move T. The sale is decided at the last open day up to T-1.

## 3. The 1.5x limit
1. Sectors keep their size. If both parts together would pass 1.5x, the month-end part is cut to fit, with 0.05% and twice the trading cost kept free.
2. Prices can carry holdings slightly past 1.5x until the next close (highest in the backtest: 1.53x). It is cut the next day.

## 4. Timing and accounting
| Item | Rule |
|---|---|
| Decision / fill | Close of t / official close of t+1. **Never at the open**: at the next open 2008 lost 21.4% against 10.8% at the close |
| Order of work on t+1 | Interest, splits and dividends, value, sectors if due, month-end trade if due, limit. One order per fund |
| Trading cost | 0.03% of every dollar bought or sold (assumption) |
| Cash | Actual 3-month T-bill rate (FRED DTB3, the last one known before the day) / 252 each day |
| Borrowing | The same rate + 1.5% a year, charged daily (assumption; a broker's rate must be checked) |
| Dividends | Credited on the ex-date and kept in cash |
| Shares | Whole shares, rounded down. No minimum order size, as tested |
| SPY for comparison | $500,000 of SPY with dividends, bought at the same close as the account's first trades, no costs |

## 5. Before the first day
- [ ] The paper code gives the tested account's share counts on every day of 2003-2007, 2008-2009 and 2009-2023 on the same prices
- [ ] Look-ahead scramble test on the paper code, planted cheats caught in at least 25%
- [ ] Yahoo and Tradier closes agree within 0.5% for all 11 funds on every day loaded. The account checks this itself and does not start otherwise
- [ ] **Prices loaded before the start: 30 Nov to 30 Dec 2026 only.** No 2024-2026 result of 83A is computed, shown or stored by the site
- [ ] **First decision: the close of 31 Dec 2026. First fills: the close of 4 Jan 2027**, sectors only. December's month-end trade began on 22 Dec and is not joined midway. The first one is in January 2027. If the decision is not on record before the next close, the start moves to the next month's last close. Nothing is backdated

## 6. Daily record
Prices from both sources, T-bill rate, the month-end signal and pick, orders, fills, costs, interest, borrowing, holdings, value, drop from the high, SPY for comparison. Each day's row carries the hash of the row before it. No past row is changed.

## 7. Stops (not tested)
| Event | Action |
|---|---|
| A price is missing or two sources differ by more than 0.5% | The day waits, unrecorded, until both agree; then it is filled at that day's official close. Reported. If Yahoo still has a past day blank after 10:00 the next trading day, Tradier's close may stand in, only if the two agreed to 0.05% on the 5 days before (same rule as the other accounts) |
| Holdings above 1.5x after an order, or the month-end position still held after the month's last close | Halt: it is a code error |
| A frozen file changed, or an earlier day no longer recomputes to what was stored | Halt |
| Drop of 26.4% (the worst in 2009-2023) | Review |
| Drop of 38% (just past the worst in the backtest, 2008 included) | Halt and ask Rafael |

No rule change after the start. A change means a new version and a new account.

## 8. How to judge it
On drops and on whether the closes could be traded, not on beating SPY quickly. A year of paper results cannot tell skill from luck.
