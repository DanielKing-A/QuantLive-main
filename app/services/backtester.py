"""BacktestRunner: orchestrates strategy backtesting on rolling windows.

Runs any strategy's analyze() method on sliding windows of H1 candle data,
collects SimulatedTrades, and computes BacktestMetrics. Uses the EXACT same
strategy.analyze() code path as live signal generation -- no separate
backtest-only implementations.
"""

import pandas as pd
from loguru import logger

from app.services.metrics_calculator import BacktestMetrics, MetricsCalculator
from app.services.spread_model import SessionSpreadModel
from app.services.trade_simulator import SimulatedTrade, TradeSimulator
from app.strategies.base import BaseStrategy, InsufficientDataError

# Candles-per-day by timeframe (forex market ~24h/day Monday-Friday)
TIMEFRAME_BARS: dict[str, int] = {
    "M1":  1440,
    "M5":  288,
    "M15": 96,
    "M30": 48,
    "H1":  24,
    "H4":  6,
    "D1":  1,
}


def _infer_bars_per_day(candles: pd.DataFrame) -> int:
    """Infer bars-per-day from the median spacing between candle timestamps."""
    if len(candles) < 2:
        return 24  # fallback: H1
    deltas = candles["timestamp"].diff().dropna()
    median_minutes = deltas.median().total_seconds() / 60.0
    # Map to nearest known resolution
    for tf, bars in sorted(TIMEFRAME_BARS.items(), key=lambda x: -x[1]):
        expected_minutes = 1440 / bars
        if abs(median_minutes - expected_minutes) <= expected_minutes * 0.1:
            logger.debug(f"Inferred timeframe: {tf} ({bars} bars/day)")
            return bars
    # Fallback: compute directly
    return max(1, round(1440 / median_minutes))


class BacktestRunner:
    """Runs strategies on rolling windows and collects simulated trades.

    The runner slides a window of `window_days` across H1 candle data,
    calling strategy.analyze() on each window (same code path as live),
    then simulates resulting signals on bars AFTER the analysis window.

    Attributes:
        simulator: TradeSimulator for simulating individual trades.
        spread_model: SessionSpreadModel for realistic spread costs.
        metrics_calculator: MetricsCalculator for computing performance metrics.
    """

    def __init__(
        self,
        simulator: TradeSimulator | None = None,
        spread_model: SessionSpreadModel | None = None,
        metrics_calculator: MetricsCalculator | None = None,
    ) -> None:
        self.simulator = simulator or TradeSimulator()
        self.spread_model = spread_model or SessionSpreadModel()
        self.metrics_calculator = metrics_calculator or MetricsCalculator()

    def run_rolling_backtest(
        self,
        strategy: BaseStrategy,
        candles: pd.DataFrame,
        window_days: int,
        step_days: int = 1,
        htf_candles: pd.DataFrame | None = None,
    ) -> list[SimulatedTrade]:
        """Run a strategy on rolling windows and collect simulated trades.

        Slides a window of `window_days` across candle data, calling strategy.analyze() on each window (same code path as live),
        then simulates resulting signals on bars AFTER the analysis window.

        Args:
            strategy: Strategy instance to evaluate.
            candles: DataFrame with columns [timestamp, open, high, low, close].
                     Must be sorted by timestamp ascending. Timeframe is inferred
                     automatically from candle spacing.
            window_days: Number of days per analysis window.
            step_days: Number of days to advance between windows (default 1).
            htf_candles: Optional DataFrame with HTF candles for MTF strategies.

        Returns:
            List of SimulatedTrade results from all windows.
        """
        bars_per_day = _infer_bars_per_day(candles)
        window_candles = window_days * bars_per_day
        step_candles = step_days * bars_per_day
        logger.info(f"Backtester: inferred {bars_per_day} bars/day | window={window_candles} bars | step={step_candles} bars")

        min_required = TradeSimulator.MAX_BARS_FORWARD + step_candles
        if len(candles) <= min_required:
            logger.warning(
                "Insufficient candles for rolling backtest: "
                f"have {len(candles)}, need at least {min_required + 1} "
                f"({TradeSimulator.MAX_BARS_FORWARD} forward + 1 step)"
            )
            return []

        # Clamp window to available data (leave room for forward simulation)
        usable_bars = len(candles) - TradeSimulator.MAX_BARS_FORWARD
        if window_candles > usable_bars:
            clamped_days = usable_bars // bars_per_day
            logger.warning(
                f"Requested {window_days}d window ({window_candles} bars) exceeds available data. "
                f"Clamping to {clamped_days}d ({usable_bars} bars)."
            )
            window_candles = usable_bars


        trades: list[SimulatedTrade] = []

        for start_idx in range(
            0,
            len(candles) - window_candles - TradeSimulator.MAX_BARS_FORWARD,
            step_candles,
        ):
            end_idx = start_idx + window_candles
            window = candles.iloc[start_idx:end_idx].reset_index(drop=True)

            try:
                if htf_candles is not None:
                    # Filter HTF candles to only those preceding the end of the current window
                    # to prevent look-ahead bias in HTF analysis
                    window_end_time = window.iloc[-1]["timestamp"]
                    window_htf = htf_candles[htf_candles["timestamp"] <= window_end_time]
                    signals = strategy.analyze(window, htf_candles=window_htf)
                else:
                    signals = strategy.analyze(window)
            except InsufficientDataError:
                logger.debug(
                    f"Skipping window at idx {start_idx}: insufficient data "
                    f"for strategy '{strategy.name}'"
                )
                continue
            except Exception:
                logger.exception(
                    f"Error in strategy '{strategy.name}' at window idx {start_idx}"
                )
                continue

            for signal in signals:
                try:
                    spread = self.spread_model.get_spread(signal.timestamp)
                    trade = self.simulator.simulate_trade(
                        signal, candles, end_idx - 1, spread
                    )
                    trades.append(trade)
                except Exception:
                    logger.exception(
                        f"Error simulating trade for signal at {signal.timestamp}"
                    )

        return trades

    def run_full_backtest(
        self,
        strategy: BaseStrategy,
        candles: pd.DataFrame,
        window_days: int,
        step_days: int = 1,
        htf_candles: pd.DataFrame | None = None,
    ) -> tuple[BacktestMetrics, list[SimulatedTrade]]:
        """Run a rolling backtest and compute aggregate metrics.

        Calls run_rolling_backtest() to collect trades, then computes
        performance metrics via MetricsCalculator.

        Args:
            strategy: Strategy instance to evaluate.
            candles: DataFrame with H1 OHLC data.
            window_days: Number of days per analysis window.
            step_days: Number of days to advance between windows (default 1).
            htf_candles: Optional DataFrame with HTF candles for MTF strategies.

        Returns:
            Tuple of (BacktestMetrics, list[SimulatedTrade]).
        """
        trades = self.run_rolling_backtest(
            strategy, candles, window_days, step_days, htf_candles=htf_candles
        )
        metrics = self.metrics_calculator.compute(trades)

        logger.info(
            f"Backtest complete: strategy={strategy.name}, "
            f"window={window_days}d, "
            f"total_trades={metrics.total_trades}, "
            f"win_rate={metrics.win_rate}, "
            f"profit_factor={metrics.profit_factor}"
        )

        return metrics, trades

    def run_all_strategies(
        self,
        candles: pd.DataFrame,
        window_days_list: list[int] | None = None,
    ) -> dict[str, dict[int, tuple[BacktestMetrics, list[SimulatedTrade]]]]:
        """Run all registered strategies on multiple window sizes.

        Iterates over all strategies in BaseStrategy.get_registry(),
        running a full backtest for each strategy and window size.

        Args:
            candles: DataFrame with H1 OHLC data.
            window_days_list: List of window sizes in days (default [30, 60]).

        Returns:
            Nested dict: {strategy_name: {window_days: (metrics, trades)}}.
        """
        if window_days_list is None:
            window_days_list = [30, 60]

        registry = BaseStrategy.get_registry()
        results: dict[str, dict[int, tuple[BacktestMetrics, list[SimulatedTrade]]]] = {}

        for name, strategy_cls in registry.items():
            strategy = strategy_cls()
            results[name] = {}

            for window_days in window_days_list:
                try:
                    metrics, trades = self.run_full_backtest(
                        strategy, candles, window_days
                    )
                    results[name][window_days] = (metrics, trades)
                except Exception:
                    logger.exception(
                        f"Error running backtest for strategy '{name}' "
                        f"with window={window_days}d"
                    )

        return results
