"""Stocks to scan. Put your own list in scanner/watchlist.txt (one EXCHANGE:SYMBOL per line)."""
from pathlib import Path

NIFTY50 = """ADANIENT ADANIPORTS APOLLOHOSP ASIANPAINT AXISBANK BAJAJ-AUTO BAJFINANCE BAJAJFINSV
BEL BHARTIARTL CIPLA COALINDIA DRREDDY EICHERMOT ETERNAL GRASIM HCLTECH HDFCBANK HDFCLIFE
HEROMOTOCO HINDALCO HINDUNILVR ICICIBANK INDUSINDBK INFY ITC JIOFIN JSWSTEEL KOTAKBANK LT M&M
MARUTI NESTLEIND NTPC ONGC POWERGRID RELIANCE SBILIFE SBIN SHRIRAMFIN SUNPHARMA TATACONSUM
TATAMOTORS TATASTEEL TCS TECHM TITAN TRENT ULTRACEMCO WIPRO""".split()

WATCHLIST = Path(__file__).with_name("watchlist.txt")


def load_universe() -> list[str]:
    if WATCHLIST.exists():
        syms = [ln.split("#")[0].strip() for ln in WATCHLIST.read_text().splitlines()]
        syms = [s if ":" in s else f"NSE:{s}" for s in syms if s]
        if syms:
            return syms
    return [f"NSE:{s}" for s in NIFTY50]
