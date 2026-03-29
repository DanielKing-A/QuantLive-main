"""The King's Strategy — AntiGravity SMC.

A 6-point Smart Money Concepts signal engine for XAUUSD.
All six gates must pass for a signal to be emitted.

Gate order (fail-fast):
    1. LIQUIDITY_SWEEP     — wick raid + body reclaim
    2. HTF_FVG_ALIGNMENT   — sweep occurred inside an H4/D1 FVG
    3. IFVG_CONFIRMATION   — FVG inverts on the LTF after the sweep
    4. ENTRY_TRIGGER       — open of the next candle after iFVG confirms
    5. STOP_LOSS           — iFVG extremity (non-negotiable)
    6. TAKE_PROFIT         — opposing liquidity pool; R:R >= 2.0 required

Confluence modifiers applied to confidence score:
    +0.15  SMT divergence confirmed (DXY diverges during sweep)
    +0.10  HTF FVG is fresh (untouched)
    +0.10  Inside London/NY killzone
    -0.20  News blackout within 15 minutes
"""

from __future__ import annotations

import logging
from datetime import datetime
from decimal import Decimal
from typing import ClassVar

import pandas as pd

from app.strategies.base import (
    BaseStrategy,
    CandidateSignal,
    Direction,
    InsufficientDataError,
)
from app.strategies.helpers.fvg import (
    MIN_FVG_SIZE_H4,
    MIN_FVG_SIZE_M15,
    detect_fvg,
    get_fresh_fvgs,
    is_price_in_fvg,
    mark_touched_fvgs,
)
from app.strategies.helpers.session_filter import is_in_session
from app.strategies.helpers.swing_detection import (
    detect_swing_highs,
    detect_swing_lows,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Tuneable parameters (override via optimized_params)
# ---------------------------------------------------------------------------

SWEEP_LOOKBACK: int = 20        # Bars to scan for prior swing high/low
IFVG_LOOKBACK: int = 5          # Bars after sweep to find iFVG confirmation
MIN_RR: float = 2.0             # Minimum risk:reward ratio (The King's Rule)
BASE_CONFIDENCE: float = 60.0   # Base confidence percentage
# Killzone sessions are defined in session_filter.py (UTC-based, DST-safe)


class AntiGravitySMC(BaseStrategy):
    """The King's Strategy — AntiGravity SMC entry model for XAUUSD.

    Implements the full 6-point checklist. Operates on M15 as the primary
    execution timeframe with H4 candles for HTF FVG alignment (Gate 2).
    HTF candles are passed via the `htf_candles` keyword argument on `analyze()`.
    """

    name: ClassVar[str] = "antigravity_smc"
    required_timeframes: ClassVar[list[str]] = ["M15", "H4"]  # M15 entry, H4 HTF confluence
    min_candles: ClassVar[int] = 100  # ~25 hours of M15 bars for reliable swing detection

    DEFAULT_PARAMS: ClassVar[dict[str, float]] = {
        "sweep_lookback": float(SWEEP_LOOKBACK),
        "ifvg_lookback": float(IFVG_LOOKBACK),
        "min_rr": MIN_RR,
        "base_confidence": BASE_CONFIDENCE,
    }

    # ------------------------------------------------------------------
    # BaseStrategy interface
    # ------------------------------------------------------------------

    def analyze(
        self,
        candles: pd.DataFrame,
        htf_candles: pd.DataFrame | None = None,
        **kwargs
    ) -> list[CandidateSignal]:
        """Run The King's Strategy 6-point checklist.

        Args:
            candles:     LTF DataFrame (M15), ascending, float columns.
            htf_candles: HTF DataFrame (H4), ascending, float columns.
                         If not provided, HTF FVG gate is skipped with a warning.

        Returns:
            List of CandidateSignal instances (0 or 1 per call in practice).

        Raises:
            InsufficientDataError: If fewer than min_candles LTF bars provided.
        """
        # Bug 6: ensure clean 0-based integer index throughout (safe against sliced DFs)
        candles = candles.reset_index(drop=True)
        if htf_candles is not None:
            htf_candles = htf_candles.reset_index(drop=True)

        self.validate_data(candles)

        # Bug 7: round() before int() so optimizer floats like 20.9 → 21, not 20
        lookback = max(5, int(round(self.params["sweep_lookback"])))
        ifvg_lookback = max(1, int(round(self.params["ifvg_lookback"])))
        min_rr = float(self.params["min_rr"])
        base_conf = float(self.params["base_confidence"])

        # ── Gate 1: Liquidity Sweep ──────────────────────────────────────
        sweep = self._detect_liquidity_sweep(candles, lookback)
        if sweep is None:
            logger.debug("[KingsStrategy] Gate 1 FAIL — no liquidity sweep")
            return []
        logger.debug(
            "[KingsStrategy] Gate 1 PASS — %s sweep at %.2f",
            sweep["type"], sweep["swept_level"],
        )

        # ── Gate 2: HTF FVG Alignment ───────────────────────────────────
        # Bug 1: hard-fail when HTF candles are absent — no HTF = no trade
        if htf_candles is None or len(htf_candles) < 3:
            logger.warning(
                "[KingsStrategy] Gate 2 FAIL — htf_candles not provided or too short "
                "(%d bars). Signal generator must pass H4 candles.",
                len(htf_candles) if htf_candles is not None else 0,
            )
            return []

        htf_fvg = self._check_htf_fvg_alignment(sweep, htf_candles)
        if htf_fvg is None:
            logger.debug("[KingsStrategy] Gate 2 FAIL — sweep not inside HTF FVG")
            return []
        logger.debug(
            "[KingsStrategy] Gate 2 PASS — inside HTF %s FVG %.2f–%.2f",
            htf_fvg["direction"], htf_fvg["low"], htf_fvg["high"],
        )

        # ── Gate 3: iFVG Confirmation ────────────────────────────────────
        sweep_idx = sweep["candle_index"]
        look_from = sweep_idx + 1
        look_to = min(look_from + ifvg_lookback, len(candles))
        post_sweep = candles.iloc[look_from:look_to]

        ifvg = self._confirm_ifvg(candles, sweep, post_sweep)
        if ifvg is None:
            logger.debug("[KingsStrategy] Gate 3 FAIL — no iFVG confirmation")
            return []
        logger.debug(
            "[KingsStrategy] Gate 3 PASS — iFVG %s %.2f–%.2f",
            ifvg["direction"], ifvg["low"], ifvg["high"],
        )

        # ── Gate 4: Entry Trigger ────────────────────────────────────────
        # Entry = open of the candle immediately after iFVG confirms
        ifvg_candle_idx = ifvg["candle_idx"]
        entry_candle_idx = ifvg_candle_idx + 1
        if entry_candle_idx >= len(candles):
            logger.debug(
                "[KingsStrategy] Gate 4 FAIL — no candle after iFVG (need next bar)"
            )
            return []

        entry_candle = candles.iloc[entry_candle_idx]
        entry_price = float(entry_candle["open"])
        signal_timestamp: datetime = entry_candle["timestamp"]
        logger.debug(
            "[KingsStrategy] Gate 4 PASS — entry at %.2f (candle idx=%d)",
            entry_price, entry_candle_idx,
        )

        # ── Gate 5: Stop Loss ────────────────────────────────────────────
        direction_str = ifvg["direction"]  # 'BUY' or 'SELL'
        if direction_str == "BUY":
            stop_loss = ifvg["low"]       # iFVG low — non-negotiable
        else:
            stop_loss = ifvg["high"]      # iFVG high — non-negotiable

        sl_distance = abs(entry_price - stop_loss)
        if sl_distance < 0.01:
            logger.debug(
                "[KingsStrategy] Gate 5 FAIL — SL distance too small (%.4f)",
                sl_distance,
            )
            return []
        logger.debug(
            "[KingsStrategy] Gate 5 PASS — SL at %.2f (distance=%.2f)",
            stop_loss, sl_distance,
        )

        # ── Gate 6: Take Profit + R:R check ──────────────────────────────
        tp1, tp2 = self._calculate_take_profits(
            candles, entry_price, stop_loss, direction_str, lookback
        )
        if tp1 is None:
            logger.debug("[KingsStrategy] Gate 6 FAIL — no opposing liquidity found")
            return []

        rr = abs(tp1 - entry_price) / sl_distance
        if rr < min_rr:
            logger.debug(
                "[KingsStrategy] Gate 6 FAIL — R:R %.2f below minimum %.2f",
                rr, min_rr,
            )
            return []
        logger.debug(
            "[KingsStrategy] Gate 6 PASS — TP1=%.2f TP2=%.2f R:R=%.2f",
            tp1, tp2 or 0, rr,
        )

        # ── Confidence Scoring ────────────────────────────────────────────
        confidence = base_conf

        # +10% if inside killzone
        in_killzone = self._in_killzone(signal_timestamp)
        if in_killzone:
            confidence += 10.0
            logger.debug("[KingsStrategy] +10 killzone bonus")
        else:
            logger.debug(
                "[KingsStrategy] killzone_miss — signal outside London/NY hours"
            )
            # Per spec: killzone miss means do NOT emit signal
            return []

        # +10% if HTF FVG is fresh (untouched)
        if htf_fvg and not htf_fvg.get("touched", True):
            confidence += 10.0
            logger.debug("[KingsStrategy] +10 fresh HTF FVG bonus")

        # Note: SMT divergence (+15) requires DXY data — checked externally
        # and injected as a checklist item by the signal pipeline if available.

        confidence = min(confidence, 100.0)

        # ── Build checklist audit trail ───────────────────────────────────
        checklist = {
            "liquidity_sweep": True,
            "htf_fvg_alignment": htf_fvg is not None,
            "ifvg_confirmed": True,
            "killzone": in_killzone,
            "smt_divergence": False,  # Updated by pipeline if DXY data available
        }

        reasoning = (
            f"{direction_str} signal | "
            f"Sweep: {sweep['type']} at {sweep['swept_level']:.2f} | "
            f"iFVG: {ifvg['low']:.2f}–{ifvg['high']:.2f} | "
            f"Entry: {entry_price:.2f} | SL: {stop_loss:.2f} | "
            f"TP1: {tp1:.2f} | R:R: {rr:.2f} | "
            f"Checklist: {checklist}"
        )

        signal = CandidateSignal(
            strategy_name=self.name,
            symbol="XAUUSD",
            timeframe="M15",
            direction=Direction.BUY if direction_str == "BUY" else Direction.SELL,
            entry_price=Decimal(str(round(entry_price, 2))),
            stop_loss=Decimal(str(round(stop_loss, 2))),
            take_profit_1=Decimal(str(round(tp1, 2))),
            take_profit_2=Decimal(str(round(tp2 or tp1, 2))),
            risk_reward=Decimal(str(round(rr, 2))),
            confidence=Decimal(str(round(confidence, 2))),
            reasoning=reasoning,
            timestamp=signal_timestamp,
        )

        logger.info(
            "[KingsStrategy] ✅ Signal generated: %s entry=%.2f sl=%.2f "
            "tp1=%.2f rr=%.2f confidence=%.1f%%",
            direction_str, entry_price, stop_loss, tp1, rr, confidence,
        )
        return [signal]

    # ------------------------------------------------------------------
    # Gate 1 — Liquidity Sweep Detection
    # ------------------------------------------------------------------

    def _detect_liquidity_sweep(
        self, candles: pd.DataFrame, lookback: int
    ) -> dict | None:
        """Detect a Buy-Side or Sell-Side Liquidity sweep on the most recent candle.

        A valid sweep requires:
          - The candle WICK breaks above the highest high (BSL) or below
            the lowest low (SSL) of the prior `lookback` candles.
          - The candle BODY closes back INSIDE that range (reclaim).

        Returns:
            Dict with keys: type ('BSL'|'SSL'), swept_level, candle_index.
            None if no valid sweep found.
        """
        if len(candles) < lookback + 1:
            return None

        last_idx = len(candles) - 1
        last = candles.iloc[last_idx]
        prior = candles.iloc[max(0, last_idx - lookback): last_idx]

        prior_high = float(prior["high"].max())
        prior_low = float(prior["low"].min())

        last_high = float(last["high"])
        last_low = float(last["low"])
        last_open = float(last["open"])
        last_close = float(last["close"])

        body_high = max(last_open, last_close)
        body_low = min(last_open, last_close)

        # BSL sweep: wick above prior high, body closes back below it
        if last_high > prior_high and body_high < prior_high:
            logger.debug(
                "BSL sweep: wick=%.2f > prior_high=%.2f, body_high=%.2f",
                last_high, prior_high, body_high,
            )
            return {
                "type": "BSL",
                "swept_level": prior_high,
                "candle_index": last_idx,
            }

        # SSL sweep: wick below prior low, body closes back above it
        if last_low < prior_low and body_low > prior_low:
            logger.debug(
                "SSL sweep: wick=%.2f < prior_low=%.2f, body_low=%.2f",
                last_low, prior_low, body_low,
            )
            return {
                "type": "SSL",
                "swept_level": prior_low,
                "candle_index": last_idx,
            }

        return None

    # ------------------------------------------------------------------
    # Gate 2 — HTF FVG Alignment
    # ------------------------------------------------------------------

    def _check_htf_fvg_alignment(
        self, sweep: dict, htf_candles: pd.DataFrame
    ) -> dict | None:
        """Check if the sweep level is inside an active HTF FVG zone.

        For a BSL sweep (bearish reversal) we want price inside a BEARISH FVG.
        For an SSL sweep (bullish reversal) we want price inside a BULLISH FVG.

        Returns the FVG dict if aligned, None otherwise.
        """
        fvg_direction = "bearish" if sweep["type"] == "BSL" else "bullish"
        swept_price = sweep["swept_level"]

        # Bug 5: use H4-appropriate min_size ($2.00) — $0.10 is sub-spread noise on Gold H4
        fvgs = detect_fvg(htf_candles, fvg_direction, min_size=MIN_FVG_SIZE_H4)
        fvgs = mark_touched_fvgs(fvgs, htf_candles)

        # Check if swept level is inside any HTF FVG (prefer fresh zones)
        fresh = get_fresh_fvgs(fvgs)
        for fvg in fresh:
            if is_price_in_fvg(swept_price, fvg):
                return fvg

        # Fallback: touched FVGs (still valid but lower confidence bonus)
        for fvg in fvgs:
            if is_price_in_fvg(swept_price, fvg):
                fvg["touched"] = True  # already touched, no fresh bonus
                return fvg

        return None

    # ------------------------------------------------------------------
    # Gate 3 — iFVG Confirmation
    # ------------------------------------------------------------------

    def _confirm_ifvg(
        self,
        all_candles: pd.DataFrame,
        sweep: dict,
        post_sweep: pd.DataFrame,
    ) -> dict | None:
        """Detect an Inversion FVG after the liquidity sweep.

        After an SSL sweep (BUY setup):
          - Look for a prior BEARISH FVG in the recent candles
          - Price must CLOSE ABOVE that bearish FVG → it becomes the iFVG
          - The iFVG zone is the entry zone

        After a BSL sweep (SELL setup):
          - Look for a prior BULLISH FVG
          - Price must CLOSE BELOW it → it becomes the iFVG

        Returns:
            Dict with keys: direction ('BUY'|'SELL'), high, low, candle_idx.
            None if no iFVG confirmation found.
        """
        if len(post_sweep) == 0:
            return None

        sweep_type = sweep["type"]

        # For SSL sweep → BUY signal: look for bearish FVGs that get inverted
        if sweep_type == "SSL":
            fvg_dir = "bearish"
            signal_dir = "BUY"
        else:  # BSL sweep → SELL signal
            fvg_dir = "bullish"
            signal_dir = "SELL"

        # Look at recent pre-sweep candles for FVG formation
        lookback_start = max(0, sweep["candle_index"] - 30)
        pre_sweep = all_candles.iloc[lookback_start: sweep["candle_index"] + 1]
        # Bug 5: use M15-appropriate min_size for LTF iFVG detection
        candidate_fvgs = detect_fvg(pre_sweep, fvg_dir, min_size=MIN_FVG_SIZE_M15)

        if not candidate_fvgs:
            return None

        # Check each post-sweep candle for iFVG confirmation
        for i, (_, candle) in enumerate(post_sweep.iterrows()):
            close = float(candle["close"])
            candle_idx = sweep["candle_index"] + 1 + i

            for fvg in candidate_fvgs:
                if sweep_type == "SSL" and close > fvg["high"]:
                    # Bullish iFVG confirmed — close above bearish FVG
                    logger.debug(
                        "iFVG confirmed (BUY): close %.2f > bearish FVG high %.2f",
                        close, fvg["high"],
                    )
                    return {
                        "direction": signal_dir,
                        "high": fvg["high"],
                        "low": fvg["low"],
                        "candle_idx": candle_idx,
                    }
                elif sweep_type == "BSL" and close < fvg["low"]:
                    # Bearish iFVG confirmed — close below bullish FVG
                    logger.debug(
                        "iFVG confirmed (SELL): close %.2f < bullish FVG low %.2f",
                        close, fvg["low"],
                    )
                    return {
                        "direction": signal_dir,
                        "high": fvg["high"],
                        "low": fvg["low"],
                        "candle_idx": candle_idx,
                    }

        return None

    # ------------------------------------------------------------------
    # Gate 6 — Take Profit Calculation
    # ------------------------------------------------------------------

    def _calculate_take_profits(
        self,
        candles: pd.DataFrame,
        entry: float,
        stop_loss: float,
        direction: str,
        lookback: int,
    ) -> tuple[float | None, float | None]:
        """Find opposing liquidity pools as TP targets using real swing highs/lows.

        Bug 3 fix: uses detect_swing_highs/lows (scipy argrelextrema) instead
        of scanning all candle highs/lows. This ensures only genuine swing
        points (opposing liquidity pools) are used as TP targets.

        BUY  → nearest swing HIGH (BSL pool) above entry + 2×SL
        SELL → nearest swing LOW  (SSL pool) below entry − 2×SL

        Returns:
            (tp1, tp2) price levels, or (None, None) if no valid target found.
        """
        sl_distance = abs(entry - stop_loss)
        min_tp_dist = 2.0 * sl_distance

        if direction == "BUY":
            # Real swing highs as opposing BSL liquidity pools
            swing_idxs = detect_swing_highs(candles["high"], order=5)
            swing_prices = [float(candles.iloc[i]["high"]) for i in swing_idxs]
            targets = sorted([p for p in swing_prices if p >= entry + min_tp_dist])
        else:
            # Real swing lows as opposing SSL liquidity pools
            swing_idxs = detect_swing_lows(candles["low"], order=5)
            swing_prices = [float(candles.iloc[i]["low"]) for i in swing_idxs]
            targets = sorted(
                [p for p in swing_prices if p <= entry - min_tp_dist],
                reverse=True,
            )

        if not targets:
            return None, None

        tp1 = targets[0]
        tp2 = targets[1] if len(targets) > 1 else (
            tp1 * 1.003 if direction == "BUY" else tp1 * 0.997
        )
        return tp1, tp2

    # ------------------------------------------------------------------
    # Confluence — Killzone Check
    # ------------------------------------------------------------------

    @staticmethod
    def _in_killzone(timestamp: datetime) -> bool:
        """Return True if timestamp falls within London or NY Open killzone.

        Bug 2 + Bug 4 fix: delegates to session_filter.py — the shared, UTC-
        based, DST-safe session authority used by the rest of the app.
        Eliminates the duplicate hardcoded EST offset (was off by 1h during DST).

        London session: 07:00–16:00 UTC
        New York session: 12:00–21:00 UTC

        Args:
            timestamp: UTC-aware or naive datetime.

        Returns:
            True if inside a killzone window.
        """
        in_london = is_in_session(timestamp, "london_killzone")
        in_ny = is_in_session(timestamp, "new_york_killzone")

        if in_london:
            logger.debug(
                "[KingsStrategy] Inside London killzone (UTC hour=%d)",
                timestamp.hour,
            )
        elif in_ny:
            logger.debug(
                "[KingsStrategy] Inside NY killzone (UTC hour=%d)",
                timestamp.hour,
            )
        else:
            logger.debug(
                "[KingsStrategy] Outside killzone — UTC hour=%d "
                "(London: 07-16, NY: 12-21)",
                timestamp.hour,
            )

        return in_london or in_ny
