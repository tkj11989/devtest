"""Indian equity transaction costs for a BTST round trip (delivery-style billing)."""
from __future__ import annotations


def round_trip(buy_price: float, sell_price: float, qty: int, c: dict) -> dict:
    bv, sv = buy_price * qty, sell_price * qty

    def brk(v):
        flat = c["brokerage_per_order"]
        return min(flat, v * c["brokerage_pct"] / 100) if c.get("brokerage_pct") else flat
    brokerage = (brk(bv) + brk(sv)) if qty else 0.0
    stt = (bv + sv) * c["stt_pct"] / 100
    exch = (bv + sv) * c["exchange_pct"] / 100
    sebi = (bv + sv) * c["sebi_pct"] / 100
    stamp = bv * c["stamp_pct"] / 100
    gst = (brokerage + exch + sebi) * c["gst_pct"] / 100
    dp = c.get("dp_per_sell", 0.0) if qty else 0.0
    total = brokerage + stt + exch + sebi + stamp + gst + dp
    return {"brokerage": round(brokerage, 2), "stt": round(stt, 2), "exchange": round(exch, 2), "sebi": round(sebi, 2),
            "stamp": round(stamp, 2), "gst": round(gst, 2), "dp": round(dp, 2), "total": round(total, 2),
            "gross_pnl": round(sv - bv, 2), "net_pnl": round(sv - bv - total, 2)}


def slipped(price: float, side: str, c: dict) -> float:
    s = c["slippage_pct"] / 100
    return price * (1 + s) if side == "buy" else price * (1 - s)
