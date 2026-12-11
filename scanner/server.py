"""FastAPI backend + serves the mobile web app from ./static."""
from __future__ import annotations

import logging
import os
import secrets
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .scan import CATEGORIES, Scanner, market_open

log = logging.getLogger("scanner.server")
STATIC = Path(__file__).with_name("static")


def create_app(scanner: Scanner, demo: bool, token: str | None = None, refresh_min: float = 5) -> FastAPI:
    def auth(x_token: str | None = Header(default=None), token_q: str | None = Query(default=None, alias="token")):
        if token and not secrets.compare_digest((x_token or token_q or ""), token):
            raise HTTPException(401, "bad token")

    def loop():
        scanner.scan_all()                       # initial scan
        while True:
            time.sleep(refresh_min * 60)
            if demo or market_open(scanner.data.now()):
                try:
                    scanner.scan_all()
                except Exception:  # noqa: BLE001
                    log.exception("scan failed")

    @asynccontextmanager
    async def lifespan(_app):
        threading.Thread(target=loop, daemon=True).start()
        yield

    app = FastAPI(title="Zone Scanner", docs_url=None, redoc_url=None, lifespan=lifespan)

    @app.get("/api/meta", dependencies=[Depends(auth)])
    def meta():
        return {"demo": demo, "universe": len(scanner.universe), "running": scanner.running,
                "categories": {k: {"label": v["label"], "hint": v["hint"]} for k, v in CATEGORIES.items()}}

    @app.get("/api/scan/{category}", dependencies=[Depends(auth)])
    def scan(category: str):
        if category not in CATEGORIES:
            raise HTTPException(404, "unknown category")
        res = scanner.results.get(category)
        if res is None:
            return {"category": category, "pending": True, "hits": [], "running": scanner.running}
        return {**res, "running": scanner.running, "demo": demo}

    @app.post("/api/refresh", dependencies=[Depends(auth)])
    def refresh():
        if not scanner.running:
            threading.Thread(target=scanner.scan_all, daemon=True).start()
        return {"started": True}

    @app.get("/api/chart", dependencies=[Depends(auth)])
    def chart(symbol: str, category: str = "intraday"):
        if category not in CATEGORIES:
            raise HTTPException(404, "unknown category")
        return scanner.chart(symbol, category)

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount("/", StaticFiles(directory=STATIC), name="static")
    return app


def build(demo: bool):
    from algo.config import load_env
    from .data import DemoData, LiveData
    from .universe import load_universe
    load_env()
    if demo:
        data = DemoData()
    else:
        from algo.brokers import get_broker
        data = LiveData(get_broker(os.environ.get("SCANNER_DATA_BROKER", "fyers")))
    return Scanner(data, load_universe())
