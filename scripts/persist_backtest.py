import asyncio
import sys
import os
import logging
from sqlalchemy import select
from datetime import datetime

# Add project root to sys.path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import async_session_factory
from app.models.candle import Candle
from app.models.strategy import Strategy as StrategyModel
from app.models.backtest_result import BacktestResult
from app.services.backtester import BacktestRunner
from app.strategies.antigravity_smc import AntiGravitySMC
from app.strategies.base import candles_to_dataframe

logging.basicConfig(level=logging.INFO, stream=sys.stdout)
logger = logging.getLogger(__name__)

async def run():
    async with async_session_factory() as session:
        # Get Strategy ID for AntiGravity SMC
        strat_stmt = select(StrategyModel).where(StrategyModel.name == "antigravity_smc")
        strat_result = await session.execute(strat_stmt)
        strategy_row = strat_result.scalar_one_or_none()
        
        if not strategy_row:
            logger.error("Strategy 'antigravity_smc' not found in database. Seed it first using /debug/seed-strategies.")
            return

        strategy_id = strategy_row.id
        logger.info(f"Found strategy 'antigravity_smc' with ID: {strategy_id}")

        print("Fetching candles for backtest (M15)...")
        # Get M15 candles
        stmt = select(Candle).where(
            Candle.symbol == "XAUUSD",
            Candle.timeframe == "M15"
        ).order_by(Candle.timestamp.asc())
        
        result = await session.execute(stmt)
        candles = result.scalars().all()
        
        # Get H4 candles
        htf_stmt = select(Candle).where(
            Candle.symbol == "XAUUSD",
            Candle.timeframe == "H4"
        ).order_by(Candle.timestamp.asc())
        
        htf_res = await session.execute(htf_stmt)
        htf_candles = htf_res.scalars().all()
        
        if not candles or not htf_candles:
            print("Missing DB candles — run the candle ingestor first.")
            return
            
        df = candles_to_dataframe(list(candles))
        htf_df = candles_to_dataframe(list(htf_candles))
        
        date_min = df['timestamp'].min()
        date_max = df['timestamp'].max()
        available_days = (date_max - date_min).days
        
        # Consistent with run_backtest.py: 7d sliding window
        window_days = 7
        
        print(f"Loaded {len(df)} M15 candles and {len(htf_df)} H4 candles.")
        print(f"Date range: {date_min} → {date_max} ({available_days} days available)")
        
        runner = BacktestRunner()
        strategy = AntiGravitySMC()
        
        print(f"Running backtest on strategy: {strategy.name}...")
        metrics, trades = runner.run_full_backtest(
            strategy, df, window_days=window_days, htf_candles=htf_df
        )
        
        print("\nBacktest Complete!")
        print(metrics)

        # Persist results to database
        logger.info("Persisting results to database...")
        backtest_result = BacktestResult(
            strategy_id=strategy_id,
            timeframe="M15",
            window_days=window_days,
            start_date=date_min,
            end_date=date_max,
            win_rate=metrics.win_rate,
            profit_factor=metrics.profit_factor,
            sharpe_ratio=metrics.sharpe_ratio,
            max_drawdown=metrics.max_drawdown,
            expectancy=metrics.expectancy,
            total_trades=metrics.total_trades,
            is_walk_forward=False,
            is_overfitted=None,
            walk_forward_efficiency=None,
            spread_model="session_aware",
        )
        
        session.add(backtest_result)
        await session.commit()
        logger.info(f"Saved backtest result ID: {backtest_result.id}")

if __name__ == "__main__":
    asyncio.run(run())
