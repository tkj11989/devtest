# Zone Scanner — free stock scanner app (+ optional algo tools)

This repo has two parts:

1. **Zone Scanner app** (`scanner/`): a mobile app that lists stocks sitting in or near
   **demand / supply zones**, grouped for **Intraday**, **BTST** and **Weekly** trades.
2. **Algo trading system** (`algo/`): optional and separate. A backtester plus a paper/live
   order engine for Zerodha/Fyers. The scanner doesn't use it.

---

# Zone Scanner (mobile app)

<p>
<img src="docs/screenshots/intraday.png" width="220">
<img src="docs/screenshots/detail.png" width="220">
<img src="docs/screenshots/weekly.png" width="220">
</p>

**Free, no server, no broker account, no API key.** Prices come from Yahoo Finance via the
open-source [`yfinance`](https://github.com/ranaroussi/yfinance) library. A free **GitHub Actions**
job runs the scan every 5 minutes during market hours and publishes the results and the app to
free **GitHub Pages**. You open that page on your phone and add it to your home screen.

```
GitHub Actions (every 5 min)  ──▶  Yahoo Finance (free)  ──▶  zone scan  ──▶  GitHub Pages  ──▶  📱 your phone
```

Stocks are highlighted by category:

| Section | Meaning |
|---|---|
| 🟢 **In Demand Zone** / 🔴 **In Supply Zone** | price is inside the zone now |
| **Reacting from Demand / Supply** | touched the zone in the last 3 candles and is moving away in the expected direction |
| **Approaching Demand / Supply** | within ~1 ATR of the zone |

| Tab | Zone timeframe | Trend filter | Extra rules |
|---|---|---|---|
| **Intraday** | daily first, then 1 h / 30 min / 15 min inside it | daily EMA20 | both sides; **only zones inside a daily zone of the same kind; one best zone per stock**; today's VWAP; target capped at 1× daily ATR |
| **BTST** | 60 min (about 3 months) | daily EMA20 | demand only, close in top 40% of day's range **and not below today's VWAP**; target capped at 1.5× daily ATR. Check after 2:45 PM |
| **Weekly** | weekly first, then daily inside it (about 5 years) | none (the weekly zone sets the direction) | both sides; **only daily zones that sit inside a weekly zone of the same kind**; 20-day VWAP; target capped at 4× daily ATR (swing of 1–2 weeks) |
| **All stocks** | monthly (full history), weekly (~5 years) or daily (~5 years), switch at the top | none | both sides; **all scanned stocks (~165), not only My 20**; target capped at 3× monthly ATR; supply = avoid / exit longs |

**Intraday tab, top-down:** the app first marks the **daily** demand / supply zones, then finds zones on the
**1 hour, 30 min and 15 min** charts and keeps only those fully inside a daily zone of the same kind. Of those it shows
only the **highest-probability zone per stock**: a tradable setup first, then the highest zone score plus 10 points for
each other timeframe that has a zone in the same area ("Also a zone on 15m"), then the nearest. The chart opens on the
winning timeframe with the daily zones as dashed bands.

**All stocks tab (Monthly / Weekly / Daily):** a switch at the top picks the timeframe. Weekly candles are built
from the daily history (Monday–Friday). Demand / supply zones on monthly (or weekly, or daily) candles for every stock the server scans (the main list
plus `scanner/my_stocks.txt`, about 165), not only your 20. Same zone and trade rules, no trend or index filter.
It is a positional list: price at a monthly demand zone is a long-term buy area, at a monthly supply zone an area to
avoid or take profit. The current month's candle is left out until the month closes.

**Weekly tab, top-down:** the app first finds demand / supply zones on completed **weekly** candles (same rules as
below) and marks those levels (dashed bands on the chart). Then it finds **daily** zones and keeps only those that lie
fully inside a weekly zone of the same kind (daily demand inside weekly demand, daily supply inside weekly supply).
The daily zone gives the entry and stop; the weekly zone is shown as a badge. Setting `parent_zone_mode`:
`inside` (default), `overlap`, or `off`.

**Trades come from the zones**, for your 20 stocks only. Each tab groups them by what to do:

* **Confirmed (BUY / SELL):** the zone was touched in the last 3 candles and the last closed candle confirmed the
  reversal: it closed back above the zone's top (demand), or closed above the prior 2 candles' high after a touch
  candle with a lower wick ≥ 35% of its range. Supply is the mirror. There are no blind limit orders.
* **Setup ready:** price is at the zone; wait for that confirming close.
* **Watch:** price is approaching the zone.
* **Skipped:** the reward after costs and slippage is less than 1.8× the risk after costs (SKIP · FEES), or the
  setup is too small even before costs (NO TRADE).

Only **with‑trend** setups are shown: demand when the higher‑timeframe trend is up (close above its EMA and the EMA
rising), supply when it is down. The stop is 0.35 ATR beyond the zone (at least 0.75 ATR from the entry).

A zone is only traded when its **base is 1–2 candles** and it is **fresh** (price has not come back to it
before) or **tested once** before the current visit. Each card shows the zone, Fresh / Tested once, base
candles, entry, stop (beyond the zone), target (nearest opposite zone), net R:R and the quantity and maximum loss
for your capital per trade (₹10,000 by default). Tap a card to open a chart with the zones drawn on it.

### How zones are detected (`scanner/zones.py`)

* **Base** = max 2 small candles (body ≤ 50% of their range) right where the rally (or drop) starts. Only those are
  the base; any earlier small candles are ignored. If there is no small candle (a V‑turn), the last red candle before
  the green run is the base. The demand zone is drawn where the green candles start.
* **Leg-out** = either one **explosive** candle (body ≥ 60% of its range, range ≥ 1.2× ATR) or a **run of 2+
  consecutive green (red for supply) candles, each with body ≥ 60%** of its range (up to 5 candles), on
  **volume ≥ 1.2× the average of the previous 20 candles**.
* **Structure break:** the leg-out must **close above the previous swing high** (demand) or below the previous swing
  low (supply). A swing high is the highest candle of 2 on each side, confirmed before the base; if there is none above
  the base in the last 100 candles, the leg must make a new 100-candle high. No break, no zone.
* Rally out of the base gives a **demand** zone (DBR / RBR). A drop out of the base gives a
  **supply** zone (RBD / DBD).
* Demand zone = highest base body (proximal) down to the lowest low (distal). Supply is the mirror.
* Each return of price into the zone counts as a **test**. A close beyond the distal line
  **breaks** the zone and removes it.
* Only **fresh** zones (no earlier test) or zones **tested once** are used for trades and shown in My 20. A touch
  in the last 3 candles is the visit being traded now and does not count against the zone. A zone that has
  already been tested twice before is ignored.
* **VWAP:** today's session VWAP (Intraday, BTST) or 20-day VWAP (Weekly). For demand, VWAP supports the trade
  when price is above it or VWAP sits inside the zone. Supply is the mirror. Shown as an amber line on the chart.
* **Absorption** label: a candle inside the zone in the last 3 candles with ≥ 2× average volume but a range
  ≤ 0.7 ATR, meaning big orders absorbed the other side.
* **Score (0–100)**: leg strength 20, freshness 20, base candles 10 (1 = 10, 2 = 8), reversal pattern 5,
  higher-timeframe trend 15, leg-out volume 15, VWAP agreement 15.
* **Stop** = beyond the distal line by 0.35 ATR, and never closer than 0.75 ATR to the entry. **Target** = nearest
  opposite zone (else recent swing, else 2R), capped at a typical move for the timeframe.
* App filters **VWAP ✓** (VWAP supports the trade) and **Volume ✓** (leg-out volume ≥ 1.5× or absorption).

All the thresholds are in `ZoneParams` and `CATEGORIES` (`scanner/scan.py`), so you can tune them.

### One-time setup (about 5 minutes)

1. **Merge this branch into `master`.** GitHub only runs scheduled workflows from the default branch.
2. In the repo, go to **Settings → Pages → Build and deployment → Source** and choose **GitHub Actions**.
3. Go to **Actions → Zone scanner → Run workflow** to run the first scan now.
4. When it finishes, open **`https://<your-github-username>.github.io/devtest/`** on your phone:
   * **Android (Chrome):** menu ⋮ → *Add to Home screen*
   * **iPhone (Safari):** Share → *Add to Home Screen*

After that it updates by itself every 5 minutes, 09:15–15:30 IST, plus once at 16:05 after the close. The app reloads
the results every 5 minutes while it is open. GitHub's own schedule is best-effort (runs can be late or skipped), so
a second workflow, `ticker.yml`, starts at 09:10 IST and itself starts the scan every 5 minutes until 15:35;
backup start times take over if one is skipped. Schedules run only from the default branch (`master`).
Public repos get GitHub Actions minutes free.

**Your own stock list:** copy `scanner/watchlist.example.txt` to `scanner/watchlist.txt`, edit it and push.
Use NSE symbols (`RELIANCE`) or `BSE:` for BSE. The default list is NIFTY 50.

**My 20 (you choose, max 20).** Everything in the app runs only on the stocks you pick in the **My 20** tab
(checkboxes, saved on your phone). The picker stops at 20. Sort it by **Most volatile** (average daily range
over the last 3 months, with 20‑day turnover in ₹ Cr) or A–Z. The Intraday, BTST and Weekly tabs, their badges
and their alerts show only your 20. The server still scans the whole pick list (the main list plus the ~115
liquid F&O stocks in `scanner/my_stocks.txt`, about 165 stocks), so you can change your 20 at any time and see
results straight away. To make another NSE stock available, add its symbol to `scanner/my_stocks.txt`.

For each of your stocks, My 20 shows the nearest **demand zone below** and **supply zone above** on the 15‑min,
60‑min and daily charts, with status *IN ZONE / REACTING / NEAR / x% away*. Tap a stock for the chart and zones.

### Good to know

* **Delays:** Yahoo data for NSE can lag the live market by a few minutes, and GitHub can start scheduled
  runs late at busy times (the ticker workflow keeps it close to every 5 minutes). The app shows **"Delayed"**
  when results are older than 15 minutes during market hours. That's fine for Weekly and BTST (check BTST after 2:45 PM). For fast
  intraday entries, confirm on your broker's live chart.
* **Unofficial API:** Yahoo's endpoint is free but unofficial, so it can change or rate-limit. If a whole
  scan fails, nothing is published and the last good results stay up.
* **Inactivity:** GitHub pauses scheduled workflows after 60 days with no commits. Re-enable it from the
  Actions tab if that happens.
* **Public data:** the app URL is public (like the repo), but it only contains scan results.
* **NSE data check:** every live scan logs one `NSE reachability:` line (Actions → latest run → build step) and
  saves it in `data/meta.json` → `nse`: home page, option chain (NIFTY), FII/DII and delivery archive, each
  OK or BLOCKED. NSE blocks many cloud networks; when it blocks GitHub's servers, OI / FII / delivery stay
  UNAVAILABLE and score 0. The option-chain client uses NSE's current website API first
  (`/api/NextApi/apiClient/GetQuoteApi`), then the older v3 and legacy endpoints.

### Also on the Intraday tab: first‑hour momentum rule

Below the zone trades, the Intraday tab also shows a separate rule that is not zone based. It held up in
testing and runs on your 20 stocks (`scanner/momentum.py`).

* **Market first:** NIFTY's first hour (09:15–10:15) must close more than **+0.15%** above yesterday's close.
  If not, there are no trades that day.
* **Stock:** its first hour must be up more than **+1.34%**, closing in the top 10% of its first‑hour range.
* **Trade:** BUY at the open of the 10:15 candle. Stop = first‑hour low. No target. Exit at 15:15. Long only.
* The card shows entry, stop, risk per share and quantity for your capital per trade (default ₹10,000, change
  it under *Rules & settings*). Every trade is tracked through the day (OPEN, STOP or CLOSED) and kept in
  `data/momentum_history.json`. The tab shows the track record net of costs per ₹10k trade.

**Research result (honest numbers).** About 3 years of hourly data, a top‑20 list re‑picked monthly by 3‑month
volatility (turnover ≥ ₹100 Cr), full Indian costs plus 0.05% slippage each side: 362 trades, 45% winners,
about **+₹10 net per ₹10k trade**, profit factor 1.15, positive every year. The edge is small. Volatility on its
own, without the market filter, lost money. Re‑ranking every day, or using only the most liquid stocks, came out
about breakeven. Your own 20 may do better or worse than the tested list. Past results do not guarantee anything.

The older intraday checklist engine (`scanner/intraday/`) is no longer shown in the app. It is still available
from the terminal (`python -m scanner validate`) and is used by the intraday backtest.

### BTST Trade Validation (BTST tab → "Validated BTST")

A separate engine (`scanner/btst/`) for Buy Today, Sell Tomorrow. The old BTST demand-zone list is still there
under **"Demand zones"**. Each scan checks every stock and publishes **BUY**, **WATCHLIST** or **NO TRADE**.

**Mandatory: any failure means NO TRADE, whatever the score**
- price ≥ ₹50; average turnover ≥ ₹50 cr;
- normal EQ series (from the NSE bhavcopy);
- no move above 8% (abnormal / near circuit);
- fresh data;
- market not Strong Bearish;
- a daily uptrend (price > EMA50, EMA20 > EMA50, Supertrend up), or a validated reversal at support on 1.5× volume;
- not over-extended (≤ 3 ATR above EMA20, RSI ≤ 80);
- no upper-wick rejection, abnormal gap-up or exhaustion candle;
- not a weak stock in a weak sector;
- a defined stop-loss (0.4–1.2 daily ATR);
- R:R ≥ 1:2 with targets set at resistance or 1.5–2.5 ATR;
- no strong resistance within 1R;
- overnight risk not Extreme;
- quantity ≥ 1;
- your account limits.

**Confirmations: if one is pending, the most you get is WATCHLIST**
- a confirmed setup: resistance breakout with candle-close confirmation, flag breakout, base breakout, breakout retest, EMA20 pullback, support bounce, or VWAP reclaim;
- price holding in the top 40% of the day's range;
- relative volume ≥ 1.2× and daily technicals ≥ 60% favourable;
- delivery data available and not "price up on falling delivery";
- market not Bearish;
- overnight risk not High;
- the **14:30–15:20 IST** entry window.

**Score.** Market 10, technicals 15, price action 15, delivery & volume 20, sector RS 10, S/R 10, institutional 5,
overnight 15. Unavailable data earns 0, and the app shows *data completeness*. 90+ excellent, 80–89 strong
(**BUY needs 80+**), 70–79 moderate, 60–69 weak (WATCHLIST), < 60 reject.

**Overnight risk** (Low / Moderate / High / Extreme) looks at:
- India VIX level and change;
- US futures, Asian markets and the last US session;
- RBI / Budget / Fed dates from `scanner/events.json`;
- results within the next session (Extreme) and ex-dividend tomorrow;
- weekends;
- whether the stock's 95th-percentile overnight gap-down is bigger than the stop.

**Sizing** risks 0.5–1% of capital, sized against the bigger of the stop distance and a 95th-percentile gap-down.
Concentration is capped at 25% per position and 60% total overnight exposure.

**Data sources**
- Yahoo: prices, indices, sectors, VIX, global, results and ex-dividend dates.
- NSE security-wise delivery archive. This is published in the evening, so only *previous* sessions' delivery is used.
- NSE FII/DII, bulk/block deals and option chain (best effort).
- Anything NSE blocks shows **UNAVAILABLE** and scores 0. Futures OI, promoter disclosures, news and ASM/GSM lists
  have no free reliable feed and are not checked.

**On your phone**
- **⚙ Account**: capital, risk, limits and brokerage. Every signal is re-sized and re-checked against these.
- **Record this BTST trade** saves the entry, quantity, stop, targets and validation report on the phone.
- *My BTST trades* tracks Day 1 → overnight → Day 2. It shows gap-up / gap-down guidance (a gap-up is not automatic
  profit-booking; a gap through the stop means exit near the open), stop approaching, targets, below VWAP, exit time
  and R:R recalculation. **Record exit** computes net P&L after costs.
- Alerts list new candidates, score jumps, confirmed breakouts, delivery confirmation, entry opportunities and
  overnight-risk increases. Browser notifications work only while the app is open.

**Backtest** (`python -m scanner btst-backtest`, also published weekly in the app)
- Runs the same engine on 1, 3 and 5 years of daily data.
- Net of brokerage, STT, exchange, SEBI, GST, stamp duty and slippage.
- Point-in-time features; gap-aware exits at the open.
- Limitations are listed with the results: survivorship bias (today's NIFTY 50), and no historical delivery or
  F&O data, so setups are ranked on the score re-scaled over the available data.

```bash
python -m scanner btst                       # live BTST checklist summary
python -m scanner btst --symbol NSE:INFY     # full checklist + report
python -m scanner btst-backtest --years 1 3 5
```

Tune thresholds and costs in `scanner/btst_config.json` (keys from `scanner/btst/config.py`).

### Run it on your PC (optional)

```bash
pip install -r scanner/requirements.txt
python -m scanner scan btst                 # print a scan in the terminal
python -m scanner build --out site          # build the app with live data
python -m http.server -d site 8000          # open http://localhost:8000
python -m scanner build --demo --out site   # synthetic data, works offline
```

> Zones are a screening aid, not advice. Confirm on the chart and always use a stop-loss.

---

# Algo Trading System

Python system for backtesting and running rule-based strategies on NSE/BSE through
**Zerodha Kite Connect** and **Fyers API v3**, with paper trading and risk controls.

> ⚠️ Personal use only. Algo trading can lose money fast. Run in `paper` mode for
> weeks before going live, start with tiny size, and watch it while it runs.

## How it fits together

```
           ┌──────────────┐   candles/LTP   ┌──────────┐  target ±1/0  ┌──────────┐
 data ───▶ │ data_broker  │ ──────────────▶ │ Strategy │ ────────────▶ │  Engine  │
           │ (fyers/kite) │                 └──────────┘               └────┬─────┘
           └──────────────┘                                     RiskManager │ checks
                                                                            ▼
                                           ┌─────────────────────────────────────┐
                                           │ exec_broker: Paper | Zerodha | Fyers │
                                           └─────────────────────────────────────┘
```

* **Use Fyers for data, either broker to place orders.** Fyers historical candles are
  free; Kite historical data is a paid add-on. Set `data_broker` / `exec_broker` in config.
* Strategies only say *where they want to be* (+1 long, −1 short, 0 flat). The engine
  works out the orders, so the same strategy code is used for backtest, paper and live.
* Symbols use one format everywhere: `NSE:RELIANCE`. The Fyers adapter converts to
  `NSE:RELIANCE-EQ` automatically (F&O symbols pass through unchanged).

```
algo/
  brokers/base.py      common Broker interface
  brokers/zerodha.py   Kite Connect adapter
  brokers/fyers.py     Fyers API v3 adapter
  brokers/paper.py     simulated fills at live prices
  strategies/          ema_crossover, rsi_reversion (+ add your own)
  indicators.py        ema, sma, rsi, atr, vwap
  risk.py              daily loss limit, position/order caps, time windows, kill switch
  backtest.py          next-bar-open execution, costs, intraday square-off, stats
  engine.py            live/paper loop aligned to candle closes
  cli.py               python -m algo ...
```

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # add API keys
cp config.example.yaml config.yaml
```

**API apps:**
* Zerodha: create an app at <https://developers.kite.trade> (paid subscription).
  Set the redirect URL to e.g. `https://127.0.0.1/`.
* Fyers: create an app at <https://myapi.fyers.in/dashboard>. Client ID looks like
  `XXXXXXXX-100`; use the same redirect URI as in `.env`.

**Daily login** (both brokers' tokens expire every day):

```bash
python -m algo login fyers
python -m algo login zerodha
```
It prints a URL; log in, then paste the URL you were redirected to.
Tokens are saved in `.tokens/` (git-ignored).

## Usage

```bash
python -m algo status zerodha                         # funds + positions
python -m algo fetch NSE:RELIANCE --from 2026-06-01   # candles -> data/*.csv
python -m algo backtest --csv data/NSE_RELIANCE_5.csv --trades
python -m algo backtest --symbol NSE:INFY --from 2026-06-01 --strategy rsi_reversion --param low=25
python -m algo run --dry-run                          # signals only, no orders
python -m algo run                                    # paper trading (mode: paper)
python -m algo run --live                             # REAL orders (mode: live)
```

Logs go to `logs/YYYY-MM-DD.log`.

**Emergency stop:** `touch KILL` in the project folder. The engine squares off
intraday positions and stops opening new ones. Delete the file to resume.

## Risk controls (config.yaml → `risk`)

| Setting | Effect |
|---|---|
| `max_daily_loss` | when day P&L ≤ −limit: square off and stop for the day |
| `max_qty_per_order`, `max_open_positions`, `max_orders_per_day` | caps on new entries |
| `trade_start` / `trade_end` | no new entries outside this window |
| `square_off` | flatten INTRADAY positions (before broker auto-square-off ~15:20) |
| `kill_switch_file` | halt immediately if the file exists |

Exits are never blocked by risk checks, so the system can always get flat.

## Writing a strategy

```python
# algo/strategies/my_strategy.py
import numpy as np
import pandas as pd

from ..indicators import ema
from .base import Strategy


class MyStrategy(Strategy):
    name = "my_strategy"

    def __init__(self, period=20):
        super().__init__(period=period)
        self.period = period

    @property
    def warmup(self):
        return self.period * 3

    def signals(self, df):  # must only use past data at each row
        return pd.Series(np.where(df.close > ema(df.close, self.period), 1, 0), index=df.index)
```
Register it in `algo/strategies/__init__.py` → `REGISTRY`, then backtest it.

## Regulatory notes (India)

* SEBI's retail algo framework applies to API trading. Brokers require API orders to
  come from a **static IP registered with them**, and strategies above the exchange
  order-rate threshold need to be registered. Check the current rules with Zerodha/Fyers
  before going live.
* Kite market orders are sent with `market_protection=-1` (auto), as exchanges now require.

## Tests

```bash
pytest -q
```

## Limitations / next steps

* The engine polls REST candles at each bar close. For tick-level strategies, add
  WebSocket feeds (`KiteTicker` / Fyers `data_ws`).
* Orders are MARKET only. There are no broker-side stop-loss orders yet, so add SL
  orders for anything you leave unattended.
* The paper broker ignores brokerage/taxes (the backtest uses `cost_bps`).
* Telegram alerts, multiple strategies per symbol, and position reconciliation after a
  restart are not built yet.
