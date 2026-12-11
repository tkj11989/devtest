"""Stocks to scan. Put your own list in scanner/watchlist.txt (one EXCHANGE:SYMBOL per line)."""
from pathlib import Path

NIFTY50 = """ADANIENT ADANIPORTS APOLLOHOSP ASIANPAINT AXISBANK BAJAJ-AUTO BAJFINANCE BAJAJFINSV
BEL BHARTIARTL CIPLA COALINDIA DRREDDY EICHERMOT ETERNAL GRASIM HCLTECH HDFCBANK HDFCLIFE
HEROMOTOCO HINDALCO HINDUNILVR ICICIBANK INDUSINDBK INFY ITC JIOFIN JSWSTEEL KOTAKBANK LT M&M
MARUTI NESTLEIND NTPC ONGC POWERGRID RELIANCE SBILIFE SBIN SHRIRAMFIN SUNPHARMA TATACONSUM
TMPV TATASTEEL TCS TECHM TITAN TRENT ULTRACEMCO WIPRO""".split()

WATCHLIST = Path(__file__).with_name("watchlist.txt")
MY_STOCKS = Path(__file__).with_name("my_stocks.txt")


def load_universe() -> list[str]:
    if WATCHLIST.exists():
        syms = [ln.split("#")[0].strip() for ln in WATCHLIST.read_text().splitlines()]
        syms = [s if ":" in s else f"NSE:{s}" for s in syms if s]
        if syms:
            return syms
    return [f"NSE:{s}" for s in NIFTY50]


def _read(path: Path) -> list[str]:
    syms = [ln.split("#")[0].strip().upper() for ln in path.read_text().splitlines()] if path.exists() else []
    return [s if ":" in s else f"NSE:{s}" for s in syms if s]


def load_pick_list(universe: list[str] | None = None) -> list[str]:
    """Stocks selectable in the app's My Stocks tab: the scan universe plus scanner/my_stocks.txt (deduplicated)."""
    out = []
    for s in (universe if universe is not None else load_universe()) + _read(MY_STOCKS):
        if s not in out:
            out.append(s)
    return out
