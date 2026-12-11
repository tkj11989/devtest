"""BTST (Buy Today, Sell Tomorrow) trade validation engine.

Separate from the intraday engine; shares indicators, zones and data loaders.
Every check is computed only from data that existed at the evaluation time, so the
same code drives live recommendations and the historical backtest."""
