"""FII/DII flows, bulk/block deals and option-chain sentiment from NSE (best effort).
Each source is confirmation only. Anything that can't be fetched is UNAVAILABLE and earns
no points. Futures OI and promoter disclosures have no free reliable feed: always UNAVAILABLE."""
from __future__ import annotations

from datetime import date, datetime

from ..intraday.derivatives import NseOptionChain, analyse_chain

SHARE = {"fii_dii": 1.5, "deals": 1.5, "options": 2.0}       # of the 5 institutional points


class NseInstitutional(NseOptionChain):
    """Adds FII/DII and large-deal endpoints to the option-chain client (same cookies,
    same circuit breaker)."""

    def _api(self, path):
        if self.failed:
            return None
        try:
            return self._get(path)                  # primes the session and retries once on 401/403
        except Exception as e:  # noqa: BLE001
            self.failed = f"{type(e).__name__}: {e}"[:200]
            return None

    def fii_dii(self):
        rows = self._api("/api/fiidiiTradeReact")
        if isinstance(rows, str):
            import json
            rows = json.loads(rows)
        return parse_fii_dii(rows) if rows else None

    def large_deals(self):
        return self._api("/api/snapshot-capital-market-largedeal")


def parse_fii_dii(rows: list) -> dict | None:
    out = {}
    for r in rows or []:
        cat = str(r.get("category", "")).upper()
        key = "fii" if "FII" in cat or "FPI" in cat else "dii" if "DII" in cat else None
        if key:
            out[key] = float(str(r.get("netValue", "0")).replace(",", ""))
            out["date"] = datetime.strptime(r["date"], "%d-%b-%Y").date().isoformat()
    return out if "fii" in out and "dii" in out else None


def deals_for(payload: dict | None, ticker: str, before_or_on: date) -> dict | None:
    if not payload:
        return None
    rows = []
    for k in ("BULK_DEALS_DATA", "BLOCK_DEALS_DATA"):
        for r in payload.get(k) or []:
            if str(r.get("symbol", "")).upper() == ticker:
                rows.append({"kind": "bulk" if k.startswith("BULK") else "block", "side": str(r.get("buySell", "")).upper(),
                             "qty": r.get("qty"), "price": r.get("watp"), "client": r.get("clientName")})
    return {"rows": rows}


def analyse(fii: dict | None, deals: dict | None, chain: dict | None, chain_attempted: bool, is_fno: bool,
            now: datetime, market_open: bool, max_age: int) -> dict:
    parts, pts, avail, notes = {}, 0.0, 0.0, []
    if fii is not None and fii.get("date", "9999") < now.date().isoformat():
        net = fii["fii"] + fii["dii"]
        f = 1.0 if net > 0 and fii["fii"] > 0 else 0.6 if net > 0 else 0.2
        pts += f * SHARE["fii_dii"]; avail += SHARE["fii_dii"]
        parts["fii_dii"] = {"status": "PASS" if f >= 0.6 else "WARN", **fii}
        notes.append(f"FII {fii['fii']:+,.0f} cr, DII {fii['dii']:+,.0f} cr ({fii['date']})")
    else:
        parts["fii_dii"] = {"status": "UNAVAILABLE"}
    if deals is not None:
        buys = [r for r in deals["rows"] if r["side"].startswith("B")]
        sells = [r for r in deals["rows"] if r["side"].startswith("S")]
        f = 1.0 if buys and not sells else 0.0 if sells and not buys else 0.5
        pts += f * SHARE["deals"]; avail += SHARE["deals"]
        parts["deals"] = {"status": "PASS" if f == 1 else "FAIL" if f == 0 else "WARN", "rows": deals["rows"][:5]}
        notes.append(f"bulk/block deals today: {len(buys)} buy, {len(sells)} sell" if deals["rows"] else "no bulk/block deals today")
    else:
        parts["deals"] = {"status": "UNAVAILABLE"}
    if is_fno and chain_attempted:
        a = analyse_chain(chain, 1, now, max_age, market_open)
        if a["status"] != "UNAVAILABLE":
            pts += a["fraction"] * SHARE["options"]; avail += SHARE["options"]
            notes.append("options: " + a["detail"])
        parts["options"] = a
    else:
        parts["options"] = {"status": "NA" if not is_fno else "UNAVAILABLE"}
    parts["futures_oi"] = {"status": "UNAVAILABLE", "detail": "no free reliable futures OI feed"}
    parts["promoter"] = {"status": "UNAVAILABLE", "detail": "promoter disclosures not fetched"}
    total = sum(v for k, v in SHARE.items() if is_fno or k != "options")
    frac = pts / total
    status = ("UNAVAILABLE" if avail == 0 else "PASS" if frac >= 0.6 else "WARN" if frac >= 0.3 else "FAIL")
    return {"status": status, "fraction": round(frac, 3), "available_share": round(avail / total, 3), "parts": parts,
            "detail": ("; ".join(notes) if notes else "no institutional data available")
            + ". OI or deal data alone does not prove institutional buying."}
