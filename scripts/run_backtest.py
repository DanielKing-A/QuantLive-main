import asyncio
import sys
import os
import logging
import pandas as pd
from sqlalchemy import select
from datetime import datetime
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import async_session_factory
from app.models.candle import Candle
from app.services.backtester import BacktestRunner
from app.strategies.antigravity_smc import AntiGravitySMC
from app.strategies.base import candles_to_dataframe

logging.basicConfig(level=logging.INFO, stream=sys.stdout)

async def run():
    async with async_session_factory() as session:
        print("Fetching candles for 1-year backtest...")
        # 1 year of M15 candles = 365d * 24h * 4 bars ≈ 35,040 candles
        stmt = select(Candle).where(
            Candle.symbol == "XAUUSD",
            Candle.timeframe == "M15"
        ).order_by(Candle.timestamp.desc()).limit(35_040)
        
        result = await session.execute(stmt)
        candles = result.scalars().all()
        
        # 1 year of H4 candles = 365d * 6 bars ≈ 2,190 candles
        htf_stmt = select(Candle).where(
            Candle.symbol == "XAUUSD",
            Candle.timeframe == "H4"
        ).order_by(Candle.timestamp.desc()).limit(2_190)
        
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
        
        # Use a 7-day sliding window (M15 = 672 bars/window).
        # This lets the backtester generate ~45 windows across the 53-day dataset.
        # For a true 1-year backtest, ingest more M15 history first.
        window_days = 7
        
        print(f"Loaded {len(df)} M15 candles and {len(htf_df)} H4 candles.")
        print(f"Date range: {date_min} → {date_max} ({available_days} days available)")
        print(f"Backtest window: {window_days} days (sliding across all {available_days} days)")

        
        runner = BacktestRunner()
        strategy = AntiGravitySMC()
        
        print(f"Running backtest on strategy: {strategy.name}...")
        metrics, trades = runner.run_full_backtest(
            strategy, df, window_days=window_days, htf_candles=htf_df
        )
        
        print("\nBacktest Complete!")
        print(metrics)

if __name__ == "__main__":
    asyncio.run(run())
