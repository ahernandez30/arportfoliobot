# 41A paper account: specification
**Status: FROZEN v1.0, 24 Dec 2026.** No rule may change after this. Any change is a new version with its own account and needs Rafael's approval. Written from the tested code (r12 27A, r14 30A, r18 39A, r21 `book` and `gov21`, r6/r4lib for P). No trading rule was changed for it.

| Backtest 2009-2023, $500,000 | With interest | Without |
|---|---|---|
| Per year | +9.93% | +9.78% |
| Worst drop (17 Jan - 18 Mar 2020) | -10.73% | -10.73% |
| Worst year (2015) | -2.60% | -2.60% |
| Years at +10% / +15% | 9 / 5 of 15 | |
| Sharpe | 0.949 | |
| At 0.10% a trade and T-bill + 3% borrowing | +8.28%, drop -10.94%, worst year -4.27%, Sharpe 0.791 | |

**It misses the goal** (+15% every year, no losing year). With 516 versions tried, the chance test gives it 24%, far below 95%. Expect live results to be weaker.

## 1. Account
Paper only, $500,000, separate from plain-1.0, which stays untouched. US-listed funds and cash. No options, no shorting. **It borrows:** above 1.00x on 52% of days, up to 1.5x. A real version would need a margin account.

## 2. Parts and weights
| Part | Weight | Funds |
|---|---|---|
| P rotation | 26.667% | SPY QQQ IWM MDY EFA EEM XLB XLE XLF XLI XLK XLP XLU XLV XLY SMH TLT IEF GLD SLV |
| P dip swap | 3.333% | SPY QQQ |
| P trend A | 10.000% | GLD SLV TLT IEF |
| 27A bonds | 20.000% | HYG LQD EMB TIP SHY IEF TLT |
| 30A canary | 20.000% | SPY EFA EEM AGG LQD IEF SHY |
| 39A month-end | 20.000% | SPY TLT |

AGG is priced for the 30A signal but was never held in the backtest: 25 funds held, 26 priced.

Signals use closes adjusted for splits and dividends, data up to and including the close of day t. n-day return = close(t)/close(t-n) - 1. Volatility = sample standard deviation of daily returns x sqrt(252).

## 3. Rules of each part
**P (three parts).** Sections 2, 3 and 4 of plain_candidate_spec.md, SHA-256 4f936dfedcbccd6e6afa49e5513801b517eeb270360f61b956b407774edba1b3, with the same yearly rotation picks as plain-1.0. The setting for a new year is read from the plain-1.0 account, which works it out and stores it at each year-end close. 41A never writes there; if the setting is not there yet, 41A waits. Section 5 of that file (P's own 12% target) is NOT used; section 4 below replaces it.

**27A.** Last trading day of each month.
1. Excess = 126-day return - prior calendar year's average 3-month T-bill rate (FRED DTB3, mean of all its days) x 126/252.
2. Take the two funds with the highest excess, only if above zero.
3. Two funds: weights in proportion to 1 / 63-day volatility, each cut to 50%; the cut part stays in cash. One fund: 50%, rest cash. None: cash.

**30A.** Last trading day of each month. M = 12 x 21-day + 4 x 63-day + 2 x 126-day + 1 x 252-day return.
1. If M > 0 for all of SPY, EFA, EEM and AGG: 100% in the one of these four with the highest M.
2. Otherwise 100% in the one of LQD, IEF and SHY with the highest M, if that M > 0. Otherwise cash.

**39A.** T = the month's last scheduled trading day, T-1 the one before, and so on.
1. At the close of T-6 compare SPY's and TLT's returns since the last close of the previous month.
2. Buy the weaker one (TLT if equal) with 100% of this part at the close of T-5.
3. Sell at the close of T. Otherwise cash. Months with fewer than 8 trading days are skipped.
4. An unplanned market closure does not move T. The exit is decided at the last open day up to T-1.

## 4. Exposure
1. A **shadow account** holds the six parts at the weights above, reset monthly, with costs, never scaled.
2. **E = min(1.5, 12% / 20-day volatility of the shadow's daily returns).** In the backtest E averaged 1.41 and sat at 1.5 on 75% of days, because the parts are often in cash.
3. E changes at each month's last close, and at other week-end closes only if it would move by more than 0.05.
4. After each month-end and each change of E, every part is reset to account value x weight x E.

## 5. Caps (38A), in this order, on the whole account
1. Decided at the close of t on the weights planned for t+1, funds added up across parts.
2. Any fund other than SHY above 50% is cut to 50%.
3. TLT IEF LQD HYG EMB TIP AGG together above 65% are all cut by the same factor to 65%.
4. The cut part goes to cash, not to other funds. The caps cut something on about 20% of days.
5. After trading, if total holdings exceed 1.5x equity, all are cut by the same factor to 1.5x.
6. Prices can carry a holding slightly past a cap until the next close (highest seen: 51% one fund, 66% bonds). It is cut the next day.

## 6. Timing and accounting
| Item | Rule |
|---|---|
| Decision / fill | Close of t / official close of t+1 |
| Order of work on t+1 | Mark holdings, interest, part signals, resets, caps, 1.5x limit. One net order per fund |
| Trading cost | 0.03% of every dollar bought or sold (assumption) |
| Cash | Actual 3-month T-bill rate / 252 each day |
| Borrowing | The same rate + 1.5% a year, charged daily (assumption; the broker's rate must be checked) |
| Results shown | With and without interest on cash. Borrowing is charged in both |
| Dividends | Credited on the ex-date and kept in cash |
| Shares | Whole shares, rounded down. If orders would pass 1.5x, the largest buy is trimmed |
| Small orders | Under $250 skipped unless they close a position. Tested on 2009-2023 with whole shares: +9.931% with it, +9.930% without; limit for keeping it was 0.05 points |

**Trading load in the backtest:** about 33 orders on 8 days a month, 159% of the account in a typical month and 241% in a busy one. About 20 times the account a year, roughly 0.6 points a year in costs at 0.03%. Taxes are in no result; almost all gains would be short-term.

## 7. Before the first day
- [ ] Rafael's yes to deploy
- [ ] This file, the code and all settings frozen by SHA-256
- [ ] The paper code reproduces the backtest: +9.932%, -10.726%, -2.604%, final $2,068,844
- [ ] Look-ahead scramble test on the paper code, planted cheats caught in at least 25%
- [ ] Yahoo and Tradier closes agree within 0.5% for all 26 funds on every day loaded. The account checks this itself and does not start otherwise
- [ ] **2024+ prices, only what the signals need:** 24 funds from 1 Oct 2025. SPY and QQQ from 16 Dec 2024, because P's dip score uses the last 400 daily bars. The shadow account starts at the 30 Oct 2026 close, only to have 20 days of volatility. On 2009-2023 this short start gave the same exposure as the full history (largest gap 0.000001 over 25 random months). No 2024-2026 return of 41A is computed for display, shown or stored. A one-shot test on 2024+ would be a separate decision
- [ ] **First decision: the close of 31 Dec 2026. First fills: the close of 4 Jan 2027.** If the decision is not on record before the next close, the start moves to the next month's last close. Nothing is backdated

## 8. Daily record
Signals and weights of each part, shadow value, E, planned weights before and after caps, orders, fills, costs, interest, borrowing, equity, drop from the high, missing data. Each day's row carries the hash of the row before it. No past row is changed.

## 9. Stops (not tested)
| Event | Action |
|---|---|
| A price is missing or two sources differ by more than 0.5% | The day waits, unrecorded, until both agree; then it is filled at that day's official close. Reported. If Yahoo still has a past day blank after 10:00 the next trading day, Tradier's close may stand in, only if the two agreed to 0.05% on the 5 days before (same rule as plain-1.0) |
| Gross above 1.5x after trading, or a cap breached by a decided weight | Halt: it is a code error |
| A frozen file changed, or an earlier day no longer recomputes to what was stored | Halt |
| Drop beyond -10.7% (worst in the backtest) | Review |
| Drop beyond -16% (1.5 times that) | Halt and ask Rafael |

No rule change after the start. A change means a new version and a new account.

## 10. What to expect
In 2015, 2016, 2018 and 2022 the account averaged +1.1% a year against +13.4% in the other eleven. P explains 8.6 of the 12.3 points of difference. A few flat or slightly negative years should be expected, and a year of paper results cannot tell skill from luck.
