"""Intraday Trade Validation Engine.

Every candidate is run through mandatory gates (market, technical, price action,
volume, liquidity, volatility, events, stop-loss, risk/reward, account limits) and a
weighted 0-100 setup-quality score. The final decision is always one of
BUY, SELL or NO TRADE, and a high score never overrides a failed mandatory gate.
"""
