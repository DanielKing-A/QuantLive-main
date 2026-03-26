"""Fair Value Gap (FVG) detection helpers for The King's Strategy (AntiGravity SMC).

A Fair Value Gap is a 3-candle imbalance pattern where price moves so fast
that it leaves an unfilled gap between the wick of candle[i-2] and candle[i]:

  Bullish FVG: candle[i].low > candle[i-2].high   (gap upward — demand zone)
  Bearish FVG: candle[i].high < candle[i-2].low   (gap downward — supply zone)

These zones are used by smart money to identify institutional order blocks.
"""

from __future__ import annotations

import logging
from typing import Literal

import pandas as pd

logger = logging.getLogger(__name__)

# Minimum gap sizes per timeframe (in price units / USD)
# XAUUSD typically moves $5–$30 on H4, so $0.10 is pure noise.
MIN_FVG_SIZE_M15: float = 0.50   # $0.50 on M15 — filters sub-spread noise
MIN_FVG_SIZE_H4:  float = 2.00   # $2.00 on H4  — meaningful institutional gap
MIN_FVG_SIZE_D1:  float = 5.00   # $5.00 on D1  — significant daily imbalance

# Default (used when no timeframe override is passed)
MIN_FVG_SIZE: float = MIN_FVG_SIZE_M15


def detect_fvg(
    candles: pd.DataFrame,
    direction: Literal["bullish", "bearish"],
    min_size: float = MIN_FVG_SIZE,
) -> list[dict]:
    """Detect all Fair Value Gaps in the candle DataFrame.

    Scans the full candle history and returns every FVG of the requested
    direction. Gaps smaller than `min_size` are filtered out as noise.

    Args:
        candles: DataFrame with columns [timestamp, open, high, low, close].
                 Must be sorted ascending (oldest first). Float values only.
        direction: 'bullish' to find upward gaps (demand zones),
                   'bearish' to find downward gaps (supply zones).
        min_size: Minimum price distance to qualify as a valid FVG.

    Returns:
        List of dicts, each representing one FVG zone:
            {
              'high':       float  — upper boundary of the gap,
              'low':        float  — lower boundary of the gap,
              'direction':  str    — 'bullish' or 'bearish',
              'candle_idx': int    — index of the triggering candle (i),
              'timestamp':  any    — timestamp of the triggering candle,
              'touched':    bool   — True once price re-enters the zone,
              'size':       float  — gap size in price units,
            }
    """
    if len(candles) < 3:
        return []

    fvgs: list[dict] = []

    for i in range(2, len(candles)):
        c0 = candles.iloc[i - 2]  # oldest of the trio
        c2 = candles.iloc[i]      # newest (the one that creates the gap)

        if direction == "bullish":
            # Bullish FVG: body of c2 leaves a gap above c0
            gap_low = float(c0["high"])
            gap_high = float(c2["low"])
            gap_size = gap_high - gap_low
            if gap_size >= min_size:
                fvgs.append({
                    "high": gap_high,
                    "low": gap_low,
                    "direction": "bullish",
                    "candle_idx": i,
                    "timestamp": c2["timestamp"],
                    "touched": False,
                    "size": gap_size,
                })
                logger.debug(
                    "Bullish FVG detected at idx=%d: %.2f–%.2f (size=%.2f)",
                    i, gap_low, gap_high, gap_size,
                )

        else:  # bearish
            # Bearish FVG: body of c2 leaves a gap below c0
            gap_high = float(c0["low"])
            gap_low = float(c2["high"])
            gap_size = gap_high - gap_low
            if gap_size >= min_size:
                fvgs.append({
                    "high": gap_high,
                    "low": gap_low,
                    "direction": "bearish",
                    "candle_idx": i,
                    "timestamp": c2["timestamp"],
                    "touched": False,
                    "size": gap_size,
                })
                logger.debug(
                    "Bearish FVG detected at idx=%d: %.2f–%.2f (size=%.2f)",
                    i, gap_low, gap_high, gap_size,
                )

    return fvgs


def is_price_in_fvg(price: float, fvg: dict) -> bool:
    """Return True if `price` is inside the FVG zone (inclusive boundaries).

    Args:
        price: Current market price.
        fvg:   FVG dict as returned by detect_fvg().

    Returns:
        True if fvg['low'] <= price <= fvg['high'].
    """
    return fvg["low"] <= price <= fvg["high"]


def mark_touched_fvgs(
    fvgs: list[dict],
    candles: pd.DataFrame,
    start_idx: int = 0,
) -> list[dict]:
    """Mark FVGs that have been touched (price re-entered the zone).

    Iterates candles from `start_idx` onwards and sets fvg['touched'] = True
    for any zone where the candle's low–high range overlaps the FVG.

    Args:
        fvgs:      List of FVG dicts from detect_fvg().
        candles:   Full candle DataFrame (ascending).
        start_idx: Only check candles at or after this index.

    Returns:
        The same fvgs list with 'touched' flags updated in place.
    """
    for i in range(start_idx, len(candles)):
        c_high = float(candles.iloc[i]["high"])
        c_low = float(candles.iloc[i]["low"])
        for fvg in fvgs:
            if not fvg["touched"]:
                # Any overlap between candle range and FVG zone counts as touched
                if c_low <= fvg["high"] and c_high >= fvg["low"]:
                    fvg["touched"] = True
                    logger.debug(
                        "%s FVG at %.2f–%.2f marked touched at candle idx=%d",
                        fvg["direction"].capitalize(), fvg["low"], fvg["high"], i,
                    )
    return fvgs


def get_fresh_fvgs(fvgs: list[dict]) -> list[dict]:
    """Return only FVGs that have NOT been touched (fresh/unmitigated zones).

    Args:
        fvgs: List of FVG dicts with 'touched' flag populated.

    Returns:
        Subset of fvgs where touched is False.
    """
    return [f for f in fvgs if not f["touched"]]


def nearest_fvg(price: float, fvgs: list[dict]) -> dict | None:
    """Return the FVG whose midpoint is closest to `price`.

    Args:
        price: Reference price level.
        fvgs:  List of FVG dicts.

    Returns:
        Nearest FVG dict, or None if the list is empty.
    """
    if not fvgs:
        return None
    return min(fvgs, key=lambda f: abs(((f["high"] + f["low"]) / 2) - price))
