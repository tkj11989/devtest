"""One quick check per scan: can this machine reach the NSE sources the engines use?

Logged as a single "NSE reachability" line and published in data/meta.json under "nse", so it
is easy to see whether option-chain OI, FII/DII and delivery data can work from GitHub Actions
(NSE blocks many cloud networks)."""
from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta

from .data import IST

log = logging.getLogger("scanner.nse")


def _timed(fn) -> dict:
    t = time.monotonic()
    try:
        detail = fn()
        return {"ok": True, "detail": detail, "ms": int((time.monotonic() - t) * 1000)}
    except Exception as e:  # noqa: BLE001
        code = getattr(e, "code", None)
        msg = f"HTTP {code}" if code else f"{type(e).__name__}: {e}"
        return {"ok": False, "detail": msg[:160], "ms": int((time.monotonic() - t) * 1000)}


def probe(timeout: float = 8, client=None, bhav_fetch=None, today: date | None = None) -> dict:
    from .btst import delivery
    from .btst.institutional import NseInstitutional, parse_fii_dii
    from .intraday.derivatives import nearest_expiry, parse_nse_chain

    c = client or NseInstitutional(timeout=timeout)
    today = today or datetime.now(IST).date()

    def home():
        c._prime(force=True)
        return "session cookies set"

    def chain():
        exp = nearest_expiry(c._quote_api("getOptionChainDropdown", symbol="NIFTY").get("expiryDates"), today)
        if not exp:
            raise ValueError("no live expiry")
        ch = parse_nse_chain(c._quote_api("getOptionChainData", symbol="NIFTY", params=f"expiryDate={exp}"), exp)
        return f"NIFTY {exp}: {len(ch['rows'])} strikes, as of {ch['timestamp']:%d-%b %H:%M}"

    def fii():
        rows = c._get("/api/fiidiiTradeReact")
        if isinstance(rows, str):
            import json
            rows = json.loads(rows)
        f = parse_fii_dii(rows)
        if not f:
            raise ValueError("unexpected FII/DII format")
        return f"{f['date']}: FII {f['fii']:+,.0f} Cr, DII {f['dii']:+,.0f} Cr"

    def bhav():
        fetch = bhav_fetch or delivery._download
        d = today
        for _ in range(6):                      # latest weekday with a file (holidays return 404 -> "")
            d -= timedelta(days=1)
            if d.weekday() >= 5:
                continue
            text = fetch(d)
            if text:
                return f"{d:%d-%b}: {len(text.splitlines()) - 1} rows"
        raise ValueError("no bhavcopy in the last 6 days")

    out = {"checked_at": datetime.now(IST).isoformat(timespec="seconds"),
           "home": _timed(home), "option_chain": _timed(chain), "fii_dii": _timed(fii), "delivery": _timed(bhav)}
    log.info("NSE reachability: %s", ", ".join(
        f"{k}={'OK' if v['ok'] else 'BLOCKED'} ({v['detail']})" for k, v in out.items() if isinstance(v, dict)))
    return out
