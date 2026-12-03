from .base import Broker


def get_broker(name: str) -> Broker:
    try:
        return _get(name.lower())
    except ImportError as e:
        raise SystemExit(f"{name} SDK not installed ({e}). Run: pip install -r requirements.txt")


def _get(name: str) -> Broker:
    if name == "zerodha":
        from .zerodha import ZerodhaBroker
        return ZerodhaBroker()
    if name == "fyers":
        from .fyers import FyersBroker
        return FyersBroker()
    raise ValueError(f"Unknown broker {name!r} (use 'zerodha' or 'fyers')")
