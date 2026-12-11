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
job runs the scan every 15 minutes during market hours and publishes the results and the app to
free **GitHub Pages**. You open that page on your phone and add it to your home screen.

```
GitHub Actions (every 15 min)  ──▶  Yahoo Finance (free)  ──▶  zone scan  ──▶  GitHub Pages  ──▶  📱 your phone
```

Stocks are highlighted by category:

| Section | Meaning |
|---|---|
| 🟢 **In Demand Zone** / 🔴 **In Supply Zone** | price is inside the zone now |
| **Reacting from Demand / Supply** | touched the zone in the last 3 candles and is moving away in the expected direction |
| **Approaching Demand / Supply** | within ~1 ATR of the zone |

| Tab | Zone timeframe | Trend filter | Extra rules |
|---|---|---|---|
| **Intraday** | 15 min (about 1 month) | daily EMA20 | both sides; today's VWAP; target capped at 1× daily ATR |
| **BTST** | 60 min (about 3 months) | daily EMA20 | demand only, close in top 40% of day's range **and not below today's VWAP**; target capped at 1.5× daily ATR. Check after 2:45 PM |
| **Weekly** | daily (about 2 years) | weekly EMA10 | both sides; 20-day VWAP; target capped at 4× daily ATR (swing of 1–2 weeks) |

Each card shows the zone range, pattern, how many times the zone has been tested, an entry,
a stop (beyond the zone), a target (the nearest opposite zone) and the risk:reward. Tap a card
to open a chart with the zones drawn on it.

### How zones are detected (`scanner/zones.py`)

* **Base** = 1–3 candles with body ≤ 50% of their range (price paused). Longer consolidations are ignored.
* **Leg-out** = a candle with body ≥ 60% of its range and range ≥ 1.2× ATR that closes beyond the base,
  on **volume ≥ 1.2× the average of the previous 20 candles**. A breakout without volume is ignored.
* Rally out of the base gives a **demand** zone (DBR / RBR). A drop out of the base gives a
  **supply** zone (RBD / DBD).
* Demand zone = highest base body (proximal) down to the lowest low (distal). Supply is the mirror.
* Each return of price into the zone counts as a **test**. A close beyond the distal line
  **breaks** the zone and removes it.
* Zones tested **more than 2 times** are dropped as exhausted. This includes a visit happening now,
  so a stock touching a zone for the 3rd time won't be listed.
* **VWAP:** today's session VWAP (Intraday, BTST) or 20-day VWAP (Weekly). For demand, VWAP supports the trade
  when price is above it or VWAP sits inside the zone. Supply is the mirror. Shown as an amber line on the chart.
* **Absorption** label: a candle inside the zone in the last 3 candles with ≥ 2× average volume but a range
  ≤ 0.7 ATR, meaning big orders absorbed the other side.
* **Score (0–100)**: leg strength 20, freshness 20, base candles 10 (1 = 10, 2 = 8, 3 = 5), reversal pattern 5,
  higher-timeframe trend 15, leg-out volume 15, VWAP agreement 15.
* **Stop** = beyond the distal line by 0.25 ATR, and never closer than 0.5 ATR to the entry. **Target** = nearest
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

After that it updates by itself every 15 minutes, 09:30–15:15 IST, plus once at 16:05 after the close.
Public repos get GitHub Actions minutes free.

**Your own stock list:** copy `scanner/watchlist.example.txt` to `scanner/watchlist.txt`, edit it and push.
Use NSE symbols (`RELIANCE`) or `BSE:` for BSE. The default list is NIFTY 50.

**My Stocks tab:** pick any stocks (search + checkboxes, saved on your phone) and see, for each one, the
nearest **demand zone below** and **supply zone above** the price on the 15‑min (Intraday), 60‑min (BTST)
and daily (Weekly) charts, with status *IN ZONE / REACTING / NEAR / x% away*. Stocks currently inside a zone
are listed first. Tap a stock for the chart, every valid zone and any zone setup (entry/stop/target).
You can pick from the main scan list plus the ~115 liquid F&O stocks in `scanner/my_stocks.txt`; to add any
other NSE stock, add its symbol to that file (the tab has an "edit on GitHub" link). The next scan includes it.

### Good to know

* **Delays:** Yahoo data for NSE can lag the live market by a few minutes, and GitHub can start scheduled
  runs 5–20 minutes late at busy times. The app shows **"Delayed"** when results are older than
  40 minutes during market hours. That's fine for Weekly and BTST (check BTST after 2:45 PM). For fast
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

### Intraday Trade Validation (Signals tab)

Intraday trades only. Every 15-min scan runs NIFTY, BANKNIFTY and each stock through a mandatory checklist
(`scanner/intraday/`). The output is always **BUY**, **SELL** or **NO TRADE**, and NO TRADE is the default.

**Mandatory gates.** Any one FAIL or UNAVAILABLE means NO TRADE, whatever the score:

| Area | Rule |
|---|---|
| Data | candles consistent, last completed 15-min candle ≤ 35 min old, ≥ 20 days of daily history; only completed candles are used (no look-ahead), swings are confirmed fractals (no repainting) |
| Time | new entries only 09:30–14:45 IST |
| Market | NIFTY must be available. BUY needs Bullish or Strong Bullish, SELL needs Bearish or Strong Bearish (NIFTY 30%, BANKNIFTY 20%, breadth 25%, global futures 15%, VIX 10%; missing parts are listed and their weight redistributed) |
| Technical | ≥ 3 of 4 directional votes (VWAP, EMA, Supertrend, MACD). Price on the right side of VWAP, EMA20 vs EMA50 aligned, Supertrend aligned, plus ≥ 2 of RSI (55–75 BUY / 25–45 SELL), ADX ≥ 25 with DI agreeing, MACD |
| Price action | HH/HL (or LH/LL) structure, a confirmed breakout/breakdown with follow-through, a retest or fresh zone retest (false breakouts rejected), a confirmation candle, signal-candle volume ≥ 1.5× its time-slot average |
| Volume / liquidity | day RVOL ≥ 0.8 with expansion; stocks ≥ ₹50 cr average daily turnover |
| Volatility | VIX ≤ 25; today's range ≤ 2.5× daily ATR |
| Events | results or a market event (from `scanner/events.json`) **today** = NO TRADE; within 3 days = warning |
| Risk | stop-loss beyond the structure (0.5–3 × 15-min ATR); R:R to Target 1 ≥ 1:2; no strong opposite level within 1R (no BUY right under resistance, no SELL right above support); quantity ≥ 1 |
| Account (re-checked on your phone) | risk 0.5–1% of capital per trade; daily loss limit; max open positions; never add to or average an open position; max 1 position per sector |

**Score.** Market 15, Technical 20, Price action 20, S/R 10, Volume/liquidity 10, F&O 10, R:R 15. F&O weight is
redistributed for non-F&O instruments. Missing F&O data for an F&O instrument scores 0 and is never assumed.
85+ high confidence, 75–84 good, 60–74 weak, < 60 reject; **75 is the minimum to trade**. The score measures setup
quality, not the probability of profit.

**F&O (confirmation only).** PCR, call/put OI and change near ATM (writing vs unwinding), max pain and ATM option
spread/volume come from the free NSE option chain. NSE often blocks cloud servers. When it does, or when the data is
older than 35 minutes, the check shows **UNAVAILABLE** and earns no points. Futures OI is not available from a free feed.

**In the app:** tap **⚙ Account** to enter capital, risk %, leverage, daily loss limit, today's P&L, open
positions and NIFTY/BANKNIFTY lot sizes. These stay on your phone. Every signal is re-checked against them, and they
can only make a decision stricter. Signals older than 35 minutes are never shown as trades. Tap any card for the
full PASS/FAIL/WARNING/UNAVAILABLE checklist and the validation report (why considered, confirmations, failures,
risks, invalidation, final decision).

**Events file.** Copy `scanner/events.example.json` to `scanner/events.json` and list RBI policy, Budget, Fed dates
and so on. Results dates come from Yahoo automatically. Live news is **not** checked, so check headlines yourself.

**History.** Each scan's decisions are logged once per candle in `data/history/<date>.json` (last 30 days) on the site.

```bash
python -m scanner validate                    # live checklist summary in the terminal
python -m scanner validate --symbol NSE:INFY  # full checklist + report for one instrument
```

Tune thresholds in `scanner/intraday_config.json` (any key from `scanner/intraday/config.py`).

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
