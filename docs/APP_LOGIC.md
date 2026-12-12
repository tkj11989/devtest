# Zone Scanner: every rule built into the app

Status as of 12 Dec 2026. The live app runs `master` (PR #9). The zone changes in **PR #10 (not merged yet)** are
marked **[PR #10]**. Rules that exist **only in the backtest scripts** are listed in section 9.

---

## 1. Data and schedule

| Item | Rule |
|---|---|
| Price data | Yahoo Finance via `yfinance` (free, can lag a few minutes) |
| Timeframes | 15‑min (last ~60 days), 60‑min (~2 years), daily (~2–5 years) |
| Refresh | GitHub Actions every 15 min, 09:30–15:15 IST, plus 16:05 after the close |
| Candles used | Only **closed** candles build zones. The forming candle only gives the current price |
| NSE data | Option chain and FII/DII are **blocked** by NSE from GitHub's servers (HTTP 403). Delivery % (NSE archives) works |
| Stale warning | App shows "Delayed" if results are older than 40 min during market hours |

## 2. Stock selection: "My 20"

* You pick **up to 20 stocks** on your phone (saved on the phone). The picker blocks the 21st.
* Every tab, badge and alert shows **only your 20**.
* The server scans the full pick list (~165 liquid stocks: NIFTY 50 / watchlist + `scanner/my_stocks.txt`), so a change
  to your 20 shows results immediately.
* Picker sort "Most volatile" = average daily range over the last 3 months (`(high − low) / close`, 63 sessions), shown
  with 20‑day average turnover in ₹ Cr.

## 3. Demand / supply zone detection (`scanner/zones.py`)

Demand is described below. **Supply is the exact mirror** (red candles, previous swing low, etc.).

**Candle definitions**
* **Small (base) candle:** body ≤ 50% of its range.
* **Strong candle:** body ≥ 60% of its range.
* **Explosive candle:** strong **and** range ≥ 1.2 × ATR(14).

**Step 1. Base** **[PR #10]**
* Base = the **last 1–2 small candles right where the green run starts**. Any earlier small candles are ignored.
* If there is **no small candle** there (a V‑turn), the **last red candle** before the green run is the base.
* *(master today: 1–3 base candles, and a zone is rejected if the quiet area is longer than that.)*

**Step 2. Leg‑out** **[PR #10]**
* Either **one explosive green candle**, or a **run of 2–5 consecutive green candles, each strong** (body ≥ 60%).
* Must close above the base's high.
* *(master today: one explosive candle only.)*

**Step 3. Previous high must be cut** **[PR #10]**
* A leg‑out candle must **close above the previous swing high**. A wick crossing it is not enough.
* Previous swing high = the most recent candle that is the highest of 2 candles on each side, above the base, confirmed
  before the base, within the last 100 candles. If there is none, the leg must make a new 100‑candle high.
* No structure break → no zone.
* *(master today: no structure‑break rule.)*

**Step 4. Volume**
* The leg‑out's highest volume must be ≥ **1.2 ×** the average of the 20 candles before it.
  (Not in your reference images; kept from the earlier "VWAP & volume" request.)

**Step 5. Zone lines**
* **Proximal** (top of a demand zone) = highest candle body in the base.
* **Distal** (bottom) = lowest low of the base and the first leg‑out candle.
* Zone height must be ≤ 1.8 × ATR, otherwise it is too vague and dropped.

**Step 6. Life of a zone**
* Each time price comes back into the zone counts as one **test**.
* A **close below the distal line breaks** the zone; it is removed.
* Overlapping zones of the same kind: the most recent one is kept.
* **Fresh / tested once** **[PR #10]**: only zones with **0 or 1 earlier test** are used for trades and shown in My 20.
  A touch in the last 3 candles is the visit being traded now and does not count against the zone.
  *(master today: zones with up to 2 tests are kept.)*

## 4. Turning a zone into a trade (`scanner/scan.py`)

**Zone status (price vs zone)**
* **In zone:** price inside the zone.
* **Reacting:** touched the zone in the last 3 candles and is within 1.5 ATR on the right side.
* **Approaching:** within the tab's approach distance (below) on the right side.
* Anything else is not shown as a setup. One zone per side per stock (best status, then best score).

**Plan**
* **Entry:** current price if in zone / reacting; the zone's proximal line if approaching.
* **Stop:** 0.25 ATR beyond the distal line, and never closer than 0.5 ATR to the entry.
* **Target:** nearest opposite zone; else the 60‑candle swing high/low if it is more than 1R away; else 2R.
  Capped at a typical move for the tab (below).
* **R:R** = target distance ÷ stop distance.

**Action label** **[PR #10]**
* **BUY / SELL**: price is in the zone or reacting, and R:R ≥ 1.5.
* **BUY LIMIT / SELL LIMIT**: price is approaching, R:R ≥ 1.5 (order at the proximal line).
* **WATCH**: R:R below 1.5.
* Card shows quantity and maximum loss for your capital per trade (default ₹10,000).

**Score (0–100), used for sorting only**
leg strength 20 · freshness 20 (fresh 20, tested once 10) · base candles 10 (1 = 10, 2 = 8) · reversal pattern 5
(DBR/RBD 5, RBR/DBD 3) · higher‑timeframe trend 15 · leg‑out volume 15 · VWAP agreement 15.

**Badges:** Fresh / Tested once, With trend, Above/Below VWAP, VWAP in zone, Absorption (≥ 2× volume on a small candle
inside the zone in the last 3 candles), Day vol ≥ 1.5×, Strong close (BTST).

## 5. Tab settings

| Tab | Zone chart | Trend filter (badge/score) | Sides | Approach distance | Target cap | Extra |
|---|---|---|---|---|---|---|
| **Intraday** | 15‑min | daily EMA20 | demand + supply | 1.0 ATR | 1 × daily ATR | today's VWAP |
| **BTST** | 60‑min | daily EMA20 | demand only | 0.6 ATR | 1.5 × daily ATR | close in top 40% of the day's range **and** not below today's VWAP; check after 2:45 PM |
| **Weekly** | daily | weekly EMA10 | demand + supply | 1.0 ATR | 4 × daily ATR | 20‑day VWAP |

Trend = close above EMA **and** EMA rising over the last 5 candles → up (mirror → down), else neutral.

## 6. Intraday tab: first‑hour momentum rule (`scanner/momentum.py`)

Shown on the Intraday tab (below the zone trades in PR #10). Not zone based.
1. **Market:** NIFTY's first hour (09:15–10:15) must close more than **+0.15%** above yesterday's close. Otherwise no
   trades that day.
2. **Stock:** first hour up more than **+1.34%**, closing in the **top 10%** of its first‑hour range.
3. **Trade:** buy at the **10:15 candle's open**, stop = **first‑hour low**, no target, exit at **15:15**. Long only.
4. The trade is tracked through the day (OPEN / STOP / CLOSED) and kept in a track record after costs.

## 7. BTST tab: "Validated BTST" engine (`scanner/btst/`)

A separate checklist engine (second option on the BTST tab in PR #10, default view on master).
* **Decision:** any **hard** check FAIL/UNAVAILABLE → NO TRADE. Any **confirm** check FAIL/UNAVAILABLE → at most
  WATCHLIST. Score ≥ **80** with all checks passing → **BUY**; 60–79 → WATCHLIST; < 60 → NO TRADE.
  Missing data never earns points.
* **Score weights (100):** market 10 · daily technicals 15 · price action 15 · delivery & volume 20 · sector 10 ·
  levels 10 · institutional 5 · overnight risk 15.
* **Hard checks (examples):** price ≥ ₹50, 20‑day turnover ≥ ₹50 Cr, day move < 8%, normal EQ series, not strongly bearish
  market, daily uptrend (or validated reversal), not > 3 ATR above EMA20 / RSI ≤ 80, upper wick ≤ 40% of range, no
  abnormal gap‑up (≤ 1.5 ATR), no exhaustion candle, not a weak stock in a weak sector, stop defined, **R:R ≥ 2**, room
  below resistance, position size possible.
* **Confirm checks (examples):** a real setup (breakout, retest, flag, EMA20 pullback, support bounce, VWAP reclaim),
  ≥ 60% of indicator checks bullish (EMA20/50/200, VWAP, RSI 55–75, MACD, ADX, Supertrend, Bollinger, weekly trend),
  close in top 40% of the day, relative volume ≥ 1.2×, **delivery data required for BUY**, entry window **14:30–15:20**,
  overnight risk not high.
* **Stop** 0.4–1.2 daily ATR below entry; targets capped at 1.5 and 2.5 daily ATR. Position sized for the bigger of
  the stop or a 95th‑percentile historical gap‑down.
* Institutional (option chain, FII/DII) is UNAVAILABLE because NSE blocks GitHub, so it scores 0.

## 8. Costs used in results

* **Intraday:** brokerage min(₹20, 0.03%) per order, STT 0.025% on sell, stamp 0.003% on buy, exchange + SEBI, GST 18%;
  slippage 0.05% per side. About **₹10.6 per ₹10k round trip**.
* **BTST / Weekly (delivery):** brokerage ₹20 per order, STT 0.1% on buy and sell, stamp 0.015%, exchange + SEBI, GST;
  slippage 0.05% per side. About **₹69 per ₹10k round trip** (about ₹22 with ₹0 brokerage).

## 9. Tested in backtests only (not in the app)

* **Exit 1% stop / 2% target**, held until one is hit (BTST and Weekly).
* **NIFTY + BANKNIFTY filter:** buys only when both are above yesterday's close at the signal, sells only when both are
  below, no trade when mixed.

## 10. Backtest results (₹10k per trade, all costs, no look‑ahead)

New zone rules (PR #10). "Target first" = share of trades that hit +2% before −1%. **Random entries reach the target
first 32–36% of the time**; breakeven needs about 60% (₹20 brokerage) or 44% (₹0 brokerage).

| Test | Top 20 volatile | All 165 |
|---|---|---|
| BTST, 1% SL / 2% TP | 52 trades, 29% target first, **−₹4,926** | 448 trades, 33%, **−₹37,623** |
| BTST, 1% / 2% + NIFTY/BANKNIFTY filter | 24 trades, 33%, **−₹2,000** | 208 trades, 33%, **−₹17,771** |
| Weekly, 1% SL / 2% TP | 925 trades, 37%, **−₹64,633** | 6,142 trades, 34%, **−₹488,524** |
| Weekly, 1% / 2% + filter | 362 trades, 38%, **−₹25,168** | 2,706 trades, 34%, **−₹213,564** |
| Intraday, app stop/target (60 days) | 570 trades, **−₹9,064** | 3,932 trades, **−₹80,175** |
| Weekly, app stop/target | 326 trades, **−₹388** | 2,299 trades, **−₹175,347** |
| First‑hour momentum rule (research, ~3 yrs) | 362 trades, 45% win, **+₹10 per trade**, positive every year | — |

**Conclusion so far:** the zone rules mark the zones shown in your reference charts, but across history price coming
back into those zones does not move in the expected direction more often than random entries, so costs make them lose.
The first‑hour momentum rule is the only one that tested positive, and its edge is small.
