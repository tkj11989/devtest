# Zone Scanner: every rule built into the app

Status as of 12 Dec 2026 (confirmation, HTF filter and cost‑aware R:R added). The live app runs `master` (PR #9). The zone changes in **PR #10 (not merged yet)** are
marked **[PR #10]**. Rules that exist **only in the backtest scripts** are listed in section 9.

---

## 1. Data and schedule

| Item | Rule |
|---|---|
| Price data | Yahoo Finance via `yfinance` (free, can lag a few minutes) |
| Timeframes | 15‑min (last ~60 days), 60‑min (~2 years), daily (~2–5 years) |
| Refresh | every 5 min, 09:15–15:30 IST (`ticker.yml` starts the scan; `scanner.yml` cron as backup), plus 16:05 after the close; the app reloads every 5 min |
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
* **Tier A** = 1–2 true small base candles. **Tier B** = V‑turn. Tier B zones are shown (tagged "B") but **not traded**
  unless `allow_tier_b` is switched on.
* *(master today: 1–3 base candles, and a zone is rejected if the quiet area is longer than that.)*

**Step 2. Leg‑out** **[PR #10]**
* A run of **1–5 consecutive green candles, each strong** (body ≥ 60%), with **clear displacement**: at least one
  **explosive** candle (range ≥ 1.2 ATR) **or** a move of **≥ 1.5 ATR** from the first candle's open to the last close.
* Must close above the base's high.
* **Pause candles inside the rally** **[new]:** up to 2 small candles (body < 60%) may sit inside the run if they close
  above the base's high. The zone stays where the rally **started**; a pause inside a rally is never its own zone.
  The candle that cuts the previous high must be a strong green candle. (Example: EXIDEIND monthly 2026, rally from
  the March low 287 with pauses in May–June, high cut in July → zone 287.00–315.35, not 333.50–390.45.)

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
* **Any wick below the distal line breaks** the zone (above it for supply); it is removed. **[new]**
  This includes the candle **still forming** (today's day, this week, this month, the current 15 min): zones are
  built from closed candles, but a live wick through the zone removes it straight away. So a demand zone is always
  below the current price (or price is inside it) and a supply zone always above. (Example: DRREDDY monthly supply
  1303.5–1414.9 is removed by December 2026's high of 1452.3.)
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

**Higher‑timeframe trend is a hard filter** **[PR #10]**
* Demand (long) setups only when the HTF trend is **up**: close above the HTF EMA and the EMA rising over the last
  5 candles. Supply (short) only when it is **down**. Neutral trend → no setup. (Setting `require_htf_trend`.)
* HTF = daily EMA20 for the 15‑min and 60‑min tabs, weekly EMA10 for the daily tab. The score only ranks valid setups.

**Confirmation before any trade (no blind limit orders)** **[PR #10]**
Demand (supply is the mirror):
* The zone was touched in the **last 3 closed candles**, with no close below **distal − 0.25 ATR** in that window, and
* the **last closed candle** confirms, either:
  * **close back above the proximal line** (that candle or the one before was at/below it), or
  * **close above the high of the prior 2 candles**, after a touch candle whose **lower wick ≥ 35%** of its range.
* The confirming candle's **volume ≥ 1.1 ×** its 20‑candle average. Otherwise it stays SETUP READY
  ("Confirming candle volume low").

**Index regime gate (NIFTY + BANKNIFTY)** **[PR #10]**
* **Intraday:** each index's 15‑min close above its EMA20, EMA20 rising over 5 candles, and close above the session's
  average price (VWAP stand‑in: Yahoo index data has no volume). Mirror for "down".
* **BTST:** each index's daily close above EMA20 and EMA20 rising (mirror for "down"). Off on the Weekly tab.
* Both up → "up"; both down → "down"; otherwise "mixed"; missing data → "unknown".
* Mode `hard` (default): longs only when "up", shorts only when "down", else **SKIP · INDICES**.
  Mode `size`: full size when aligned, half size when mixed, no trade when opposing or unknown. Mode `off`.

**Plan**
* **Entry:** current price after the confirming close (approaching zones: the proximal line, plan only).
* **Stop:** **distal − 0.35 ATR** of the zone's timeframe, and never closer than **0.75 ATR** to the entry.
* **Target:** nearest opposite zone; else the 60‑candle swing high/low if it is more than 1R away; else 2R.
  Capped at a typical move for the tab (below). No fixed 1% / 2% levels.
* **Net R:R** = (reward − round‑trip costs) ÷ (risk + round‑trip costs) for a ₹10,000 trade, costs as in section 8
  (intraday or delivery charges + 0.05% slippage each side). Must be **≥ 1.8**.

**Action label** **[PR #10]**
* **BUY / SELL**: confirmed (above) and net R:R ≥ 1.8.
* **SETUP READY**: price is at the zone, net R:R ≥ 1.8, waiting for the confirming close.
* **WATCH**: price is approaching the zone.
* **SKIP · FEES** (`SKIP_FEE_DRAG`): gross R:R ≥ 1.8 but costs push net R:R below 1.8.
* **SKIP · INDICES** (`SKIP_REGIME`): NIFTY + BANKNIFTY not aligned with the trade.
* **NO TRADE**: R:R too low even before costs.
* Card shows quantity and maximum loss for your capital per trade (default ₹10,000) on BUY / SELL only.

**Score (0–100), used for sorting only**
leg strength 20 · freshness 20 (fresh 20, tested once 10) · base candles 10 (1 = 10, 2 = 8) · reversal pattern 5
(DBR/RBD 5, RBR/DBD 3) · higher‑timeframe trend 15 · leg‑out volume 15 · VWAP agreement 15.

**Badges:** Fresh / Tested once, With trend, Above/Below VWAP, VWAP in zone, Absorption (≥ 2× volume on a small candle
inside the zone in the last 3 candles), Day vol ≥ 1.5×, Strong close (BTST).

## 5. Tab settings

| Tab | Zone chart | Trend filter (badge/score) | Sides | Approach distance | Target cap | Extra |
|---|---|---|---|---|---|---|
| **Intraday** | daily → 1 h / 30 m / 15 m | daily EMA20 | demand + supply | 1.0 ATR | 1 × daily ATR | today's VWAP; zone inside a daily zone; best zone per stock |
| **BTST** | 60‑min | daily EMA20 | demand only | 0.6 ATR | 1.5 × daily ATR | close in top 40% of the day's range **and** not below today's VWAP; check after 2:45 PM |
| **Weekly** | weekly → daily | none (the weekly zone sets the direction) | demand + supply | 1.0 ATR | 4 × daily ATR | 20‑day VWAP; daily zone must sit inside a weekly zone |
| **All stocks: Monthly / Weekly / Daily** | monthly / weekly / daily | none | demand + supply | 0.5 ATR of that timeframe | 3 × ATR of that timeframe | **all ~165 scanned stocks**, not only My 20; no index gate |

Trend = close above EMA **and** EMA rising over the last 5 candles → up (mirror → down), else neutral.

**All stocks tab (Monthly / Weekly / Daily)** **[new]:** the same rules on three timeframes, switch at the top.
Weekly candles are built from daily data (labelled Friday; the week in progress is left out, but its wicks can
break a zone). Monthly details: monthly candles from Yahoo (`interval=1mo`, full history; the month in progress is left
out). Zone rules as section 3; trade rules as section 4 without the trend filter and index gate. Lists every scanned
stock. Not backtested yet (a monthly test needs decades of data per trade signal).

**Intraday tab, top‑down zones** **[PR #10]:**
1. Detect daily demand / supply zones (section 3 rules) on completed daily candles. These are the marked levels
   (dashed "Daily demand" / "Daily supply" bands on the chart).
2. Detect zones on 1‑hour (~3 months), 30‑min and 15‑min (~1 month) candles. Keep a zone only if it lies **fully
   inside** a daily zone of the same kind.
3. Each kept zone goes through the normal trade rules (fresh / tested once, daily trend, confirmation, net R:R ≥ 1.8,
   NIFTY + BANKNIFTY gate). Entry and stop come from that timeframe's zone and ATR.
4. **Only one zone per stock is shown**, the highest probability: (a) tradable setups (BUY / SELL / SETUP_READY /
   WATCH) before skipped ones; (b) highest zone score + 10 per other child timeframe with a zone of the same kind
   overlapping it (badge "Also a zone on 15m"); (c) nearest status. Fields `tf`, `tf_label`, `tf_confluence`,
   `parent_zone`.

**Weekly tab, top‑down zones** **[PR #10]:**
1. Build weekly candles from about 5 years of daily data; drop the week still in progress. Need at least 30 weeks.
2. Detect weekly demand / supply zones with the same rules as section 3. These are the marked levels (dashed bands
   on the chart, labelled "W demand" / "W supply").
3. Detect daily zones. Keep a daily zone only if it lies **fully inside** a weekly zone of the same kind
   (`parent_zone_mode`: `inside` default, `overlap` = any overlap, `off` = old behaviour).
4. Entry, stop, confirmation and R:R come from the daily zone. Badge "Inside weekly demand A–B"; field `parent_zone`.
   Targets may still be any opposite daily zone.
5. The weekly‑trend hard filter is **off** on this tab (tab setting `require_htf_trend: False`): price comes back
   into a weekly demand zone during a pullback, when the weekly trend is rarely "up", so with the filter on the tab
   found 0 trades. The NIFTY + BANKNIFTY gate is also **off** here (`regime_mode: off`): its best trades were bought
   near market lows while both indices fell. Intraday and BTST keep both filters.

## 6. Intraday tab: first‑hour momentum rule (`scanner/momentum.py`)

Shown on the Intraday tab (below the zone trades in PR #10). Not zone based.
1. **Market:** NIFTY's first hour (09:15–10:15) must close more than **+0.15%** above yesterday's close. Otherwise no
   trades that day.
2. **Index regime** **[PR #10]**: at 10:15, NIFTY and BANKNIFTY both in an intraday uptrend (15‑min close above EMA20,
   EMA20 rising, close above the session average price). Setting `regime_gate`.
3. **Stock:** first hour up more than **+1.34%**, closing in the **top 10%** of its first‑hour range.
4. **First‑hour volume** **[PR #10]**: at least **1.3 ×** the stock's average first‑hour volume of the last 20 sessions.
   Setting `first_hour_rvol_min` (0 = off). (A NIFTY volume check is not possible: Yahoo index volume is always 0.)
5. **Trade:** buy at the **10:15 candle's open**, stop = **first‑hour low**, no target. Long only.
6. **Exit** (setting `exit`, default `eod`):
   * `eod`: exit at **15:15**;
   * `be`: move the stop to the entry once price reaches **+1R** (R = entry − first‑hour low);
   * `be_trail`: also trail the stop to the previous 15‑min candle's low after **+1.5R**;
   * `be_trail_vwap`: also exit when a 15‑min candle ending after **13:00** closes below VWAP;
   * `vwap13`: only the VWAP exit after 13:00.
7. Each trade is tracked through the day (OPEN, STOPPED, STOP AT ENTRY, TRAILING STOP, CLOSED BELOW VWAP, CLOSED) and
   kept in a track record after costs.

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
| First‑hour momentum rule (research, ~3 yrs, top 20 **re‑picked monthly** by volatility) | 362 trades, 45% win, **+₹10 per trade**, positive every year | — |
| Momentum, ~3 yrs hourly, **fixed** list, exit 15:15 | 431 trades, **−₹0.2 per trade** | 3,034 trades, **−₹0.2 per trade** |
| Momentum, same, stop to entry at +1R | **+₹0.5 per trade** | **−₹0.1 per trade** |
| Momentum, same, VWAP exit after 13:00 | **−₹6.6 per trade** | **−₹4.9 per trade** |
| Zones with tiers, displacement, confirmation volume + index gate (Intraday, 60 days) | 10 trades, **+₹344** | 50 trades, **−₹658** |
| Same, Weekly (~2 yrs) | 0 trades | 13 trades, **−₹710** |
| Same without the index gate, Weekly | 5 trades, **+₹1,919** | 48 trades, **−₹1,961** (+₹29 per trade before costs) |
| Weekly, daily zone **inside a weekly zone** (default app rules) | 0 trades | 0 trades (with or without the index gate) |
| Weekly, daily zone **overlapping** a weekly zone, no index gate | 1 trade, −₹383 | 2 trades, −₹823 |
| **Weekly app default now**: inside a weekly zone, no index gate, no HTF trend filter | 4 trades, **+₹5,083** | 24 trades, 42% win, **+₹5,748** (+₹240 per trade) |
| **Intraday daily → 1h/30m/15m, best zone per stock** (app default, 60 days) | 0 trades | 2 trades, **−₹139** |
| Same, no index gate | 3 trades, −₹360 | 12 trades, 17% win, **−₹924** |
| Same, no index gate, no daily‑trend filter | 6 trades, −₹173 | 38 trades, 21% win, **−₹2,075** (−₹55 per trade) |
| Weekly, inside weekly zone, no HTF trend filter, index gate on | 0 trades | 3 trades, **+₹208** |
| Same, index gate as half size instead of skip | 0 trades | 11 trades, 27% win, **+₹1,073** |
| Weekly, no weekly-zone rule, no index gate, no HTF trend filter (for comparison) | 31 trades, +₹7,737 | 264 trades, **−₹8,564** (−₹32 per trade) |

**Conclusion so far:** the zone rules mark the zones shown in your reference charts, but across history price coming
back into those zones does not move in the expected direction more often than random entries, so costs make them lose.
The first‑hour momentum rule is the only one that tested positive, and its edge is small.
