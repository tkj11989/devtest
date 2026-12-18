"""Run all scans and write a static website (app + JSON data) for GitHub Pages."""
from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path

from .scan import CATEGORIES, Scanner

log = logging.getLogger("scanner.build")
STATIC = Path(__file__).with_name("static")


def _safe(symbol: str) -> str:
    return symbol.replace(":", "_").replace("&", "and")


def build_site(scanner: Scanner, out: Path, demo: bool) -> dict:
    out = Path(out)
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(STATIC, out)
    data_dir = out / "data"
    summary = {"demo": demo, "universe": len(scanner.universe), "categories": {}}
    for cat in CATEGORIES:
        res = scanner.scan(cat)
        (data_dir / "charts" / cat).mkdir(parents=True, exist_ok=True)
        for sym in sorted({h["symbol"] for h in res["hits"]}):
            try:
                chart = scanner.chart(sym, cat)
            except Exception as e:  # noqa: BLE001
                log.warning("chart %s %s: %s", cat, sym, e)
                continue
            for h in res["hits"]:
                if h["symbol"] == sym:
                    h["chart"] = f"data/charts/{cat}/{_safe(sym)}.json"
            (data_dir / "charts" / cat / f"{_safe(sym)}.json").write_text(json.dumps(chart, separators=(",", ":")))
        (data_dir / f"{cat}.json").write_text(json.dumps({**res, "demo": demo}, separators=(",", ":")))
        summary["categories"][cat] = len(res["hits"])
        log.info("%s: %d hits, %d errors", cat, len(res["hits"]), len(res["errors"]))
    failed = [c for c in CATEGORIES if summary["categories"][c] == 0 and scanner.last_errors.get(c, 0) >= len(scanner.universe)]
    if len(failed) == len(CATEGORIES):
        raise SystemExit("Every symbol failed to download; not publishing (previous results stay live).")
    summary["momentum"] = _build_momentum(scanner, data_dir, demo)
    summary["btst"] = _build_btst(scanner, data_dir, demo)
    summary["stocks"] = _build_stocks(scanner, data_dir, demo)
    if not demo:
        try:
            from .nse_probe import probe
            summary["nse"] = probe()
        except Exception as e:  # noqa: BLE001 - diagnostics must never break the build
            log.warning("NSE probe failed: %s", e)
    (data_dir / "meta.json").write_text(json.dumps(summary))
    (out / ".nojekyll").touch()
    return summary


def _build_btst(scanner: Scanner, data_dir: Path, demo: bool) -> dict:
    """Run the BTST validation engine (data/btst_signals.json), keep the delivery cache and
    publish the weekly backtest (data/btst_backtest.json). Never breaks the rest of the site."""
    import os
    from datetime import datetime, timedelta

    from .btst import backtest as bt
    from .btst.config import load_config
    from .btst.delivery import DeliveryStore
    from .btst.institutional import NseInstitutional
    from .btst.runner import CONTEXT_SYMBOLS, fetch_json, run_btst, yahoo_calendar
    from .data import IST, YahooData
    pages = None if demo else os.environ.get("PAGES_URL", "").rstrip("/") or None
    try:
        cfg = load_config(**({"derivatives_enabled": False, "delivery_enabled": False} if demo else {}))
        ctx = scanner.data if demo else YahooData(CONTEXT_SYMBOLS)
        store = None
        if cfg["delivery_enabled"]:
            store = DeliveryStore.load(url=f"{pages}/data/btst_delivery.json") if pages else DeliveryStore()
        nse = NseInstitutional() if cfg["derivatives_enabled"] else None
        prev = fetch_json(f"{pages}/data/btst_signals.json") if pages else None
        run = run_btst(scanner.data, ctx, scanner.universe, cfg=cfg, now=scanner.data.now(), delivery_store=store, nse=nse,
                       calendar_fn=None if demo else yahoo_calendar,
                       prev_run=prev)
        run["demo"] = demo
        (data_dir / "btst_signals.json").write_text(json.dumps(run, separators=(",", ":"), default=str))
        if store is not None:
            store.save(data_dir / "btst_delivery.json")
        log.info("btst: %s", run["counts"])
        out = dict(run["counts"])
    except Exception as e:  # noqa: BLE001
        log.exception("btst validation failed")
        (data_dir / "btst_signals.json").write_text(json.dumps({"error": str(e), "results": [], "demo": demo}))
        out = {"error": str(e)}
    if demo:
        return out
    try:
        old = fetch_json(f"{pages}/data/btst_backtest.json") if pages else None
        age = (datetime.now(IST) - datetime.fromisoformat(old["generated"])) if old and old.get("generated") else None
        if old and age is not None and age < timedelta(days=7) and os.environ.get("BTST_BACKTEST") != "1":
            res = old
        else:
            from .universe import NIFTY50                      # reference backtest: NIFTY 50 (keeps the run short)
            stocks, hist_ctx = bt.download([f"NSE:{s}" for s in NIFTY50], 5)
            divs, earns = bt.corporate_events(list(stocks))
            res = bt.run(stocks, hist_ctx, divs=divs, earns=earns or None)
            log.info("btst backtest: %d signals", res["signals"])
        (data_dir / "btst_backtest.json").write_text(json.dumps(res, separators=(",", ":"), default=str))
    except Exception:  # noqa: BLE001
        log.exception("btst backtest failed")
    return out


def _volatility(daily) -> dict:
    """3-month average daily range % (the Focus-20 research ranked stocks by this) and 20-day turnover."""
    d = daily.iloc[-64:-1] if len(daily) > 64 else daily.iloc[:-1]
    if len(d) < 20:
        return {}
    rng = ((d["high"] - d["low"]) / d["close"] * 100).mean()
    turn = (d["close"] * d["volume"]).iloc[-20:].mean() / 1e7
    return {"range_pct_3m": round(float(rng), 2), "turnover_cr": round(float(turn), 0)}


def _build_momentum(scanner: Scanner, data_dir: Path, demo: bool) -> dict:
    """Focus-20 intraday momentum for every selectable stock (data/momentum.json + history log)."""
    import os

    from .data import YahooData
    from .momentum import BANKNIFTY, NIFTY, build
    try:
        ctx = scanner.data if demo else YahooData([NIFTY, BANKNIFTY])
        return build(scanner.data, ctx, scanner.universe, scanner.data.now(), data_dir,
                     None if demo else os.environ.get("PAGES_URL"))
    except Exception as e:  # noqa: BLE001 - never break the rest of the site
        log.exception("momentum failed")
        (data_dir / "momentum.json").write_text(json.dumps({"error": str(e), "results": [], "demo": demo}))
        return {"error": str(e)}


def _brief(z: dict | None) -> dict | None:
    return None if z is None else {k: z[k] for k in ("top", "bottom", "status", "distance_pct", "tests")}


def _build_stocks(scanner: Scanner, data_dir: Path, demo: bool, pick_list: list[str] | None = None) -> dict:
    """My Stocks tab: zone maps (all timeframes, both sides) for every selectable stock.
    data/stocks/index.json = compact summary per stock; data/stocks/<sym>.json = full zones + charts."""
    from .data import YahooData
    from .scan import zone_map
    from .universe import load_pick_list
    try:
        picks = pick_list if pick_list is not None else load_pick_list(scanner.universe)
        extra = [s for s in picks if s not in scanner.universe]
        extra_data = scanner.data if demo or not extra else YahooData(extra)
        (data_dir / "stocks").mkdir(parents=True, exist_ok=True)
        index, errors = [], []
        for sym in picks:
            src = scanner.data if sym in scanner.universe else extra_data
            full, summ, change = {}, {}, None
            for cat in CATEGORIES:
                if not CATEGORIES[cat].get("map", True):
                    continue                    # All-stocks Weekly / Daily lists: not in the My 20 zone maps
                try:
                    m = zone_map(src, sym, cat, scanner.params)
                except Exception as e:  # noqa: BLE001
                    log.warning("stocks %s %s: %s", cat, sym, e)
                    continue
                if m is None:
                    continue
                full[cat] = m
                summ[cat] = {"trend": m["trend"], "demand": _brief(m["demand"]), "supply": _brief(m["supply"]),
                             "setup": bool(m["setups"])}
            if not full:
                errors.append(sym)
                continue
            vol = {}
            try:
                from .scan import _day_stats
                daily = src.candles(sym, "D")
                change = _day_stats(daily)["change_pct"]
                vol = _volatility(daily)
            except Exception:  # noqa: BLE001
                pass
            price = next(iter(full.values()))["price"]
            if "intraday" in full:
                price = full["intraday"]["price"]
            (data_dir / "stocks" / f"{_safe(sym)}.json").write_text(json.dumps(
                {"symbol": sym, "ticker": sym.split(":", 1)[1], "price": price, "change_pct": change, "tf": full},
                separators=(",", ":"), default=str))
            index.append({"symbol": sym, "ticker": sym.split(":", 1)[1], "file": f"data/stocks/{_safe(sym)}.json",
                          "price": price, "change_pct": change, **vol, "tf": summ})
        updated = scanner.data.now().isoformat(timespec="seconds")
        (data_dir / "stocks" / "index.json").write_text(json.dumps(
            {"updated_at": updated, "demo": demo, "stocks": index, "errors": errors[:30]}, separators=(",", ":"), default=str))
        log.info("stocks: %d published, %d failed", len(index), len(errors))
        return {"published": len(index), "failed": len(errors)}
    except Exception as e:  # noqa: BLE001 - never break the rest of the site
        log.exception("my-stocks build failed")
        return {"error": str(e)}
