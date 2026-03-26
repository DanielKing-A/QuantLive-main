"""Tests for FVG detection helpers."""

from __future__ import annotations

import pandas as pd
from app.strategies.helpers.fvg import (
    detect_fvg,
    get_fresh_fvgs,
    is_price_in_fvg,
    mark_touched_fvgs,
)


def test_detect_bullish_fvg():
    """Detect a bullish FVG (gap up between candle 0 and 2)."""
    # c0 high = 100, c1 high = 115, c2 low = 110 -> FVG gap 100-110
    data = [
        {"timestamp": "t0", "open": 90, "high": 100, "low": 80, "close": 95},
        {"timestamp": "t1", "open": 95, "high": 115, "low": 90, "close": 115},
        {"timestamp": "t2", "open": 115, "high": 120, "low": 110, "close": 118},
    ]
    df = pd.DataFrame(data)
    fvgs = detect_fvg(df, direction="bullish", min_size=0.1)

    assert len(fvgs) == 1
    fvg = fvgs[0]
    assert fvg["direction"] == "bullish"
    assert fvg["low"] == 100.0   # c0 high
    assert fvg["high"] == 110.0  # c2 low
    assert fvg["size"] == 10.0


def test_detect_bearish_fvg():
    """Detect a bearish FVG (gap down between candle 0 and 2)."""
    # c0 low = 120, c1 low = 105, c2 high = 110 -> FVG gap 110-120
    data = [
        {"timestamp": "t0", "open": 130, "high": 140, "low": 120, "close": 125},
        {"timestamp": "t1", "open": 125, "high": 130, "low": 105, "close": 105},
        {"timestamp": "t2", "open": 105, "high": 110, "low": 100, "close": 102},
    ]
    df = pd.DataFrame(data)
    fvgs = detect_fvg(df, direction="bearish", min_size=0.1)

    assert len(fvgs) == 1
    fvg = fvgs[0]
    assert fvg["direction"] == "bearish"
    assert fvg["low"] == 110.0   # c2 high
    assert fvg["high"] == 120.0  # c0 low
    assert fvg["size"] == 10.0


def test_mark_touched_fvgs():
    """Verify FVGs are marked as touched when price re-enters the zone."""
    fvgs = [
        {"low": 100.0, "high": 110.0, "direction": "bullish", "touched": False},
        {"low": 50.0, "high": 60.0, "direction": "bullish", "touched": False},
    ]
    # Candle overlaps the 100-110 zone but not the 50-60 zone
    data = [{"timestamp": "t0", "open": 115, "high": 120, "low": 105, "close": 110}]
    df = pd.DataFrame(data)

    updated = mark_touched_fvgs(fvgs, df)

    assert updated[0]["touched"] is True
    assert updated[1]["touched"] is False

    fresh = get_fresh_fvgs(updated)
    assert len(fresh) == 1
    assert fresh[0]["low"] == 50.0


def test_is_price_in_fvg():
    fvg = {"low": 100.0, "high": 110.0}
    assert is_price_in_fvg(105.0, fvg) is True
    assert is_price_in_fvg(100.0, fvg) is True  # edge inclusive
    assert is_price_in_fvg(110.0, fvg) is True  # edge inclusive
    assert is_price_in_fvg(99.0, fvg) is False
    assert is_price_in_fvg(111.0, fvg) is False
