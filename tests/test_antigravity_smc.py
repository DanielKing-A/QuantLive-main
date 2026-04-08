from datetime import datetime, timezone
from decimal import Decimal

import pandas as pd
import pytest

from app.strategies.antigravity_smc import AntiGravitySMC
from app.strategies.base import CandidateSignal, Direction, InsufficientDataError


def generate_candle_data(prices, start_time="2023-01-01 10:00:00"):
    """Helper to generate a DataFrame for testing."""
    dt = pd.to_datetime(start_time).tz_localize(timezone.utc)
    data = []
    for p in prices:
        data.append({
            "timestamp": dt,
            "open": p["o"],
            "high": p["h"],
            "low": p["l"],
            "close": p["c"],
        })
        dt += pd.Timedelta(minutes=15)
    return pd.DataFrame(data)


def test_antigravity_smc_insufficient_data():
    strategy = AntiGravitySMC()
    df = generate_candle_data([{"o": 100, "h": 101, "l": 99, "c": 100}] * 10)
    with pytest.raises(InsufficientDataError):
        strategy.analyze(df)


def test_detect_liquidity_sweep():
    strategy = AntiGravitySMC()
    # 21 candles to satisfy SWEEP_LOOKBACK=20
    # First 20 candles range from 100-110
    prices = [{"o": 105, "h": 110, "l": 100, "c": 105}] * 20
    # Candle 21: wick to 115 (BSL sweep), close at 108 (reclaim inside 110)
    prices.append({"o": 108, "h": 115, "l": 105, "c": 108})
    
    df = generate_candle_data(prices)
    sweep = strategy._detect_liquidity_sweep(df, lookback=20)
    
    assert sweep is not None
    assert sweep["type"] == "BSL"
    assert sweep["swept_level"] == 110.0


def test_tp_calculation_buy():
    strategy = AntiGravitySMC()
    
    # Build enough candles to satisfy swing_detection (order=5)
    prices = []
    
    # Base flat candles
    base_candle = {"o": 100, "h": 100, "l": 100, "c": 100}
    
    prices.extend([base_candle] * 5)
    prices.append({"o": 100, "h": 120, "l": 100, "c": 110})  # Peak at 120
    prices.extend([base_candle] * 5)
    prices.append({"o": 100, "h": 115, "l": 100, "c": 110})  # Peak at 115 (closest valid TP)
    prices.extend([base_candle] * 5)
    prices.append({"o": 100, "h": 130, "l": 100, "c": 110})  # Peak at 130 
    prices.extend([base_candle] * 5)
    
    df = generate_candle_data(prices)
    
    # Entry=105, SL=100 (dist=5). Min TP = 105 + (2*5) = 115
    tp1, tp2 = strategy._calculate_take_profits(df, entry=105.0, stop_loss=100.0, direction="BUY", lookback=20)
    
    assert tp1 == 115.0  # nearest valid high
    assert tp2 == 120.0  # next nearest valid high
