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
        print("Fetching candles for backtest...")
        # Get last 180 days of H1 candles (~4320 candles)
        stmt = select(Candle).where(
            Candle.symbol == "XAUUSD",
            Candle.timeframe == "H1"
        ).order_by(Candle.timestamp.desc()).limit(5000)
        
        result = await session.execute(stmt)
        candles = result.scalars().all()
        
        # Get HTF candles (H4)
        htf_stmt = select(Candle).where(
            Candle.symbol == "XAUUSD",
            Candle.timeframe == "H4"
        ).order_by(Candle.timestamp.desc()).limit(2000)
        
        htf_res = await session.execute(htf_stmt)
        htf_candles = htf_res.scalars().all()
        
        if not candles or not htf_candles:
            print("Missing DB candles.")
            return
            
        df = candles_to_dataframe(list(candles))
        htf_df = candles_to_dataframe(list(htf_candles))
        print(f"Loaded {len(df)} H1 candles and {len(htf_df)} H4 candles.")
        
        runner = BacktestRunner()
        strategy = AntiGravitySMC()
        
        print(f"Running full metric backtest on strategy: {strategy.name}...")
        metrics, trades = runner.run_full_backtest(
            strategy, df, window_days=60, htf_candles=htf_df
        )
        
        print("\nBacktest Complete!")
        print(metrics)

if __name__ == "__main__":
    asyncio.run(run())
