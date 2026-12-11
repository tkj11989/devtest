"""BTST settings. Override any key in scanner/btst_config.json."""
from __future__ import annotations

import copy
import json
from pathlib import Path

DEFAULTS: dict = {
    # --- account / risk (the app lets you override the account part on your phone) ---
    "capital": 100000,
    "risk_pct": 1.0,                 # clamped to 0.5-1.0
    "max_position_pct": 25.0,        # one BTST position <= 25% of capital (concentration)
    "max_overnight_exposure_pct": 60.0,   # all BTST positions together <= 60% of capital
    "max_open_btst": 3,
    "max_per_sector": 1,
    "gap_stress_mult": 1.0,          # size for max(stop distance, 95th-pct historical gap-down x this)

    # --- decision thresholds ---
    "buy_score": 80,                 # BUY needs >= 80 ("Strong") plus every mandatory check
    "watch_score": 60,               # 60-79 (or pending confirmations) = WATCHLIST, < 60 = NO TRADE
    "min_rr": 2.0,
    "entry_window": ["14:30", "15:20"],   # IST; BTST entries are taken late in the session
    "require_delivery_for_buy": True,     # delivery data is critical: without it, max WATCHLIST
    "min_price": 50.0,               # penny-stock filter
    "min_turnover_cr": 50.0,         # 20-day average traded value, rupees crore
    "max_day_move_pct": 8.0,         # abnormal move / near circuit
    "max_gap_up_atr": 1.5,           # abnormal gap-up at today's open
    "max_extension_atr": 3.0,        # close more than 3 ATR above EMA20 = extended
    "max_rsi": 80.0,
    "max_upper_wick": 0.4,           # upper wick > 40% of today's range = rejection
    "min_close_pos": 0.6,            # close in the top 40% of today's range
    "stop_atr_min": 0.4,             # stop distance in daily ATRs
    "stop_atr_max": 1.2,
    "target1_cap_atr": 1.5,          # realistic next-session move
    "target2_cap_atr": 2.5,
    "vix_moderate": 18.0, "vix_high": 22.0, "vix_extreme": 28.0,
    "max_data_age_min": 35,

    # --- costs (equity delivery-style charges; BTST is billed as delivery by most brokers) ---
    "costs": {
        "brokerage_per_order": 20.0, "brokerage_pct": 0.0,   # min(flat, pct) if pct > 0; 0 flat for Rs0-delivery brokers
        "stt_pct": 0.1,              # on buy and sell value (delivery)
        "exchange_pct": 0.00297,     # NSE transaction charge
        "sebi_pct": 0.0001,          # Rs10 per crore
        "stamp_pct": 0.015,          # buy side only
        "gst_pct": 18.0,             # on brokerage + exchange + SEBI
        "dp_per_sell": 0.0,          # many brokers skip DP charges on BTST (shares not yet in demat); set yours
        "slippage_pct": 0.05,        # per side
    },

    "derivatives_enabled": True,     # NSE option chain / FII-DII / bulk deals; UNAVAILABLE if blocked
    "delivery_enabled": True,        # NSE security-wise delivery (bhavcopy archives)
}

CONFIG_FILE = Path(__file__).resolve().parent.parent / "btst_config.json"


def load_config(path: Path | None = None, **overrides) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    p = path or CONFIG_FILE
    if p.exists():
        user = json.loads(p.read_text())
        costs = {**cfg["costs"], **user.pop("costs", {})}
        cfg.update(user)
        cfg["costs"] = costs
    cfg.update(overrides)
    cfg["risk_pct"] = min(max(float(cfg["risk_pct"]), 0.5), 1.0)
    return cfg
