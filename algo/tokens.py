"""Stores the daily access tokens (both brokers expire tokens every day)."""
from __future__ import annotations

import json
from datetime import date

from .config import ROOT

TOKEN_DIR = ROOT / ".tokens"


def save_token(broker: str, token: str) -> None:
    TOKEN_DIR.mkdir(exist_ok=True)
    path = TOKEN_DIR / f"{broker}.json"
    path.write_text(json.dumps({"date": date.today().isoformat(), "access_token": token}))
    path.chmod(0o600)


def load_token(broker: str) -> str:
    path = TOKEN_DIR / f"{broker}.json"
    if not path.exists():
        raise RuntimeError(f"No {broker} token. Run: python -m algo login {broker}")
    data = json.loads(path.read_text())
    if data.get("date") != date.today().isoformat():
        raise RuntimeError(f"{broker} token is from {data.get('date')} (expired). "
                           f"Run: python -m algo login {broker}")
    return data["access_token"]
