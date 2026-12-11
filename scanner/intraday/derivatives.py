"""F&O confirmation from the NSE option chain: PCR, total/changed call & put OI,
writing/unwinding, max pain, option volume, bid-ask spread.

Derivatives are confirmation only, never a trade trigger. If data cannot be fetched, is
malformed or is stale, the result is UNAVAILABLE and no points are awarded."""
from __future__ import annotations

import gzip
import http.cookiejar
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from ..data import IST

log = logging.getLogger("scanner.derivatives")


def parse_nse_chain(payload: dict, expiry: str | None = None) -> dict:
    """Normalise an NSE option-chain JSON for one expiry. Accepts the current website layout
    (`/api/NextApi/apiClient/GetQuoteApi?functionName=getOptionChainData`: top-level `data`,
    `timestamp`, `underlyingValue`, already filtered to the requested expiry) and the older
    `records` layouts (option-chain-v3 / option-chain-indices|equities, nearest expiry kept)."""
    if "records" in payload:
        rec = payload["records"]
        expiries = rec.get("expiryDates") or []
        expiry = expiry or (expiries[0] if expiries else None)
        rows_raw = rec["data"]

        def exp_of(r):
            return r.get("expiryDate") or r.get("expiryDates")

        if expiry is not None:
            rows_raw = [r for r in rows_raw if exp_of(r) in (None, expiry)]
    else:
        rec = payload                     # NextApi: rows are for the expiry that was requested
        rows_raw = rec.get("data") or []
    ts = datetime.strptime(rec["timestamp"], "%d-%b-%Y %H:%M:%S").replace(tzinfo=IST)
    rows = []
    for r in rows_raw:
        ce, pe = r.get("CE") or {}, r.get("PE") or {}
        rows.append({
            "strike": float(r["strikePrice"]),
            "ce_oi": float(ce.get("openInterest") or 0), "ce_chg": float(ce.get("changeinOpenInterest") or 0),
            "ce_vol": float(ce.get("totalTradedVolume") or 0),
            "ce_bid": float(ce.get("bidprice") or ce.get("buyPrice1") or 0),
            "ce_ask": float(ce.get("askPrice") or ce.get("sellPrice1") or 0),
            "pe_oi": float(pe.get("openInterest") or 0), "pe_chg": float(pe.get("changeinOpenInterest") or 0),
            "pe_vol": float(pe.get("totalTradedVolume") or 0),
            "pe_bid": float(pe.get("bidprice") or pe.get("buyPrice1") or 0),
            "pe_ask": float(pe.get("askPrice") or pe.get("sellPrice1") or 0),
        })
    if not rows:
        raise ValueError("option chain has no rows")
    return {"timestamp": ts, "underlying": float(rec["underlyingValue"]), "expiry": expiry,
            "rows": sorted(rows, key=lambda x: x["strike"])}


def nearest_expiry(expiries: list[str], today) -> str | None:
    """First expiry (NSE 'DD-Mon-YYYY') on or after `today`; NSE lists them in date order."""
    for e in expiries or []:
        try:
            if datetime.strptime(e, "%d-%b-%Y").date() >= today:
                return e
        except ValueError:
            continue
    return None


def max_pain(rows: list[dict]) -> float:
    strikes = [r["strike"] for r in rows]

    def payout(k):
        return sum(r["ce_oi"] * max(0.0, k - r["strike"]) + r["pe_oi"] * max(0.0, r["strike"] - k) for r in rows)

    return min(strikes, key=payout)


def _spread_pct(bid, ask):
    mid = (bid + ask) / 2
    return None if bid <= 0 or ask <= 0 or mid <= 0 else (ask - bid) / mid * 100


def analyse_chain(chain: dict | None, direction: int, now: datetime, max_age_min: int = 35,
                  market_open: bool = True) -> dict:
    if chain is None:
        return {"status": "UNAVAILABLE", "detail": "option chain could not be fetched", "fraction": 0.0}
    age = (now - chain["timestamp"]).total_seconds() / 60
    if market_open and age > max_age_min:
        return {"status": "UNAVAILABLE", "detail": f"option chain is stale ({age:.0f} min old)", "fraction": 0.0,
                "timestamp": chain["timestamp"].isoformat()}
    rows, u = chain["rows"], chain["underlying"]
    call_oi, put_oi = sum(r["ce_oi"] for r in rows), sum(r["pe_oi"] for r in rows)
    if call_oi <= 0:
        return {"status": "UNAVAILABLE", "detail": "no call open interest", "fraction": 0.0}
    pcr = put_oi / call_oi
    atm_i = min(range(len(rows)), key=lambda i: abs(rows[i]["strike"] - u))
    win = rows[max(0, atm_i - 5): atm_i + 6]
    ce_chg, pe_chg = sum(r["ce_chg"] for r in win), sum(r["pe_chg"] for r in win)
    bias, notes = 0.0, []
    if pcr >= 1.2:
        bias += 1; notes.append(f"PCR {pcr:.2f} (put-heavy, supportive)")
    elif pcr <= 0.8:
        bias -= 1; notes.append(f"PCR {pcr:.2f} (call-heavy, capping)")
    else:
        notes.append(f"PCR {pcr:.2f} (neutral)")
    put_act = "put writing" if pe_chg > 0 else "put unwinding" if pe_chg < 0 else "puts flat"
    call_act = "call writing" if ce_chg > 0 else "call unwinding" if ce_chg < 0 else "calls flat"
    if pe_chg > 0 >= ce_chg:
        bias += 1
    elif ce_chg > 0 >= pe_chg:
        bias -= 1
    elif pe_chg > 0 and ce_chg > 0:
        bias += 0.5 if pe_chg > 1.5 * ce_chg else -0.5 if ce_chg > 1.5 * pe_chg else 0
    notes.append(f"near ATM: {put_act} ({pe_chg:+,.0f}), {call_act} ({ce_chg:+,.0f})")
    mp = max_pain(rows)
    atm = rows[atm_i]
    ce_sp, pe_sp = _spread_pct(atm["ce_bid"], atm["ce_ask"]), _spread_pct(atm["pe_bid"], atm["pe_ask"])
    liquid = (ce_sp is not None and pe_sp is not None and ce_sp <= 2 and pe_sp <= 2
              and atm["ce_vol"] > 0 and atm["pe_vol"] > 0)
    positioning = "bullish" if bias >= 1 else "bearish" if bias <= -1 else "neutral"
    align = (max(-2.0, min(2.0, bias)) * direction + 2) / 4          # 0 = opposed, 0.5 neutral, 1 aligned
    frac = 0.8 * align + 0.2 * (1.0 if liquid else 0.0)
    agrees = (positioning == "bullish" and direction > 0) or (positioning == "bearish" and direction < 0)
    opposes = (positioning == "bullish" and direction < 0) or (positioning == "bearish" and direction > 0)
    return {
        "status": "PASS" if agrees else "WARN" if not opposes else "FAIL",
        "positioning": positioning, "fraction": round(frac, 3),
        "pcr": round(pcr, 2), "call_oi": call_oi, "put_oi": put_oi, "call_oi_chg_atm": ce_chg, "put_oi_chg_atm": pe_chg,
        "max_pain": mp, "atm_strike": atm["strike"], "atm_ce_spread_pct": None if ce_sp is None else round(ce_sp, 2),
        "atm_pe_spread_pct": None if pe_sp is None else round(pe_sp, 2), "atm_ce_volume": atm["ce_vol"],
        "atm_pe_volume": atm["pe_vol"], "options_liquid": liquid, "expiry": chain["expiry"],
        "timestamp": chain["timestamp"].isoformat(), "futures": "UNAVAILABLE (no free live futures OI feed)",
        "detail": "; ".join(notes) + f"; max pain {mp:,.0f}; ATM options {'liquid' if liquid else 'illiquid/wide spread'}",
    }


class NseOptionChain:
    """Best-effort fetch from nseindia.com (free, unofficial; NSE blocks many cloud servers).
    Session handling follows NSE's current website: load the home page for cookies, send
    browser-like headers, space requests >= 350 ms apart, refresh the session once on 401/403.
    Tries the current NextApi endpoints first, then option-chain-v3, then the legacy endpoint.
    After a source fails completely it stops trying for the rest of the run (circuit breaker)."""

    BASE = "https://www.nseindia.com"
    QUOTE_API = "/api/NextApi/apiClient/GetQuoteApi"
    UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
          "Chrome/124.0 Safari/537.36")
    HEADERS = {"User-Agent": UA, "Accept": "application/json, text/plain, */*", "Accept-Language": "en-US,en;q=0.9",
               "Accept-Encoding": "gzip", "Referer": "https://www.nseindia.com/"}
    MIN_INTERVAL = 0.35

    def __init__(self, timeout: float = 10):
        self.timeout = timeout
        self.failed: str | None = None
        self.source: str | None = None          # which endpoint family last worked
        self._jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self._jar))
        self._primed = False
        self._last = 0.0

    def _open(self, path: str, accept: str | None = None) -> bytes:
        wait = self.MIN_INTERVAL - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        headers = dict(self.HEADERS, **({"Accept": accept} if accept else {}))
        req = urllib.request.Request(self.BASE + path, headers=headers)
        try:
            with self.opener.open(req, timeout=self.timeout) as r:
                raw = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                return raw
        finally:
            self._last = time.monotonic()

    def _prime(self, force: bool = False) -> None:
        if self._primed and not force:
            return
        self._open("/", accept="text/html,application/xhtml+xml,*/*;q=0.8")   # sets the session cookies
        self._primed = True

    def _get(self, path: str):
        """GET an NSE path with a primed session; on 401/403 refresh the cookies and retry once."""
        self._prime()
        try:
            raw = self._open(path)
        except urllib.error.HTTPError as e:
            if e.code not in (401, 403):
                raise
            self._prime(force=True)
            raw = self._open(path)
        return json.loads(raw) if path.startswith("/api/") else raw

    def _quote_api(self, function: str, **params) -> dict:
        q = urllib.parse.urlencode({"functionName": function, **params})
        data = self._get(f"{self.QUOTE_API}?{q}")
        if isinstance(data, str):                # NextApi sometimes double-encodes
            data = json.loads(data)
        return data

    def fetch(self, symbol: str, is_index: bool) -> dict | None:
        if self.failed:
            return None
        errors = []
        today = datetime.now(IST).date()
        try:                                     # 1) current website API
            exp = nearest_expiry(self._quote_api("getOptionChainDropdown", symbol=symbol).get("expiryDates"), today)
            if not exp:
                raise ValueError("no live expiry")
            chain = parse_nse_chain(self._quote_api("getOptionChainData", symbol=symbol, params=f"expiryDate={exp}"), exp)
            self.source = "nextapi"
            return chain
        except Exception as e:  # noqa: BLE001
            errors.append(f"nextapi {type(e).__name__}: {e}"[:120])
        sym = urllib.parse.quote(symbol)
        try:                                     # 2) option-chain-v3
            info = self._get(f"/api/option-chain-contract-info?symbol={sym}")
            exp = nearest_expiry(info["expiryDates"], today) or info["expiryDates"][0]
            payload = self._get(f"/api/option-chain-v3?type={'Indices' if is_index else 'Equity'}"
                                f"&symbol={sym}&expiry={urllib.parse.quote(exp)}")
            self.source = "v3"
            return parse_nse_chain(payload, exp)
        except Exception as e:  # noqa: BLE001
            errors.append(f"v3 {type(e).__name__}: {e}"[:120])
        try:                                     # 3) legacy endpoint
            payload = self._get(f"/api/option-chain-{'indices' if is_index else 'equities'}?symbol={sym}")
            self.source = "legacy"
            return parse_nse_chain(payload)
        except Exception as e:  # noqa: BLE001
            errors.append(f"legacy {type(e).__name__}: {e}"[:120])
        self.failed = "; ".join(errors)[:400]
        log.warning("NSE option chain unavailable (%s); derivatives marked UNAVAILABLE", self.failed)
        return None
