# Personal Algo Trading System — Zerodha + Fyers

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
