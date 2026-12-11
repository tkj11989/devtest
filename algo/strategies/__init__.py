from .base import Strategy
from .ema_crossover import EmaCrossover
from .rsi_reversion import RsiReversion

REGISTRY: dict[str, type[Strategy]] = {
    EmaCrossover.name: EmaCrossover,
    RsiReversion.name: RsiReversion,
}


def get_strategy(name: str, params: dict | None = None) -> Strategy:
    if name not in REGISTRY:
        raise ValueError(f"Unknown strategy {name!r}. Available: {sorted(REGISTRY)}")
    return REGISTRY[name](**(params or {}))
