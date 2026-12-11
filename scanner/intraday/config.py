"""Settings for the validation engine. Override any key in scanner/intraday_config.json."""
from __future__ import annotations

import copy
import json
from pathlib import Path

DEFAULTS: dict = {
    # --- account / risk (the app lets you override these on your phone) ---
    "capital": 100000,              # trading capital in rupees
    "risk_pct": 1.0,                # risk per trade, % of capital (clamped to 0.5-1.0)
    "max_leverage": 1.0,            # position value <= capital x this (1 = no leverage)
    "daily_loss_limit_pct": 2.0,    # stop taking trades once today's loss reaches this % of capital
    "realised_pnl_today": 0.0,      # entered in the app; 0 for the published report
    "max_open_positions": 3,
    "max_positions_per_sector": 1,  # correlated exposure limit
    "open_positions": [],           # e.g. ["NSE:INFY"]; entered in the app
    "lot_sizes": {"IDX:NIFTY": None, "IDX:BANKNIFTY": None},   # set current NSE lot sizes

    # --- approval thresholds ---
    "min_score": 75,                # 75-84 good, 85+ high confidence; below this = NO TRADE
    "min_rr": 2.0,                  # minimum reward:risk to Target 1
    "entry_window": ["09:30", "14:45"],   # IST; no new intraday entries outside this window
    "min_turnover_cr": 50,          # min 20-day average traded value (rupees crore)
    "vix_max": 25.0,                # India VIX above this = excessive volatility, no trades
    "vix_warn": 20.0,
    "max_day_range_atr": 2.5,       # today's range > 2.5x daily ATR = excessive volatility
    "max_data_age_min": 35,         # last completed 15-min candle must be newer than this
    "stop_atr_min": 0.5,            # stop distance limits, in 15-min ATRs
    "stop_atr_max": 3.0,
    "target_cap_datr": 1.0,         # Target 1 <= entry +/- 1.0 x daily ATR
    "target2_cap_datr": 1.5,
    "volume_expansion": 1.5,        # signal candle volume vs same time-slot average
    "min_day_rvol": 0.8,            # day's relative volume below this = low-volume day

    "derivatives_enabled": True,    # try NSE option chain; marked UNAVAILABLE if it fails
}

CONFIG_FILE = Path(__file__).resolve().parent.parent / "intraday_config.json"


def load_config(path: Path | None = None, **overrides) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    p = path or CONFIG_FILE
    if p.exists():
        cfg.update(json.loads(p.read_text()))
    cfg.update(overrides)
    cfg["risk_pct"] = min(max(float(cfg["risk_pct"]), 0.5), 1.0)   # spec: 0.5-1% per trade
    return cfg
