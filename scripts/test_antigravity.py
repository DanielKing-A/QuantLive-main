import asyncio
import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import async_session_factory
from app.models.candle import Candle
from sqlalchemy import select
import pandas as pd
from app.strategies.antigravity_smc import AntiGravitySMC
import logging
import sys

logging.basicConfig(level=logging.DEBUG, stream=sys.stdout)

async def test_strategy():
    async with async_session_factory() as session:
        print("Fetching candles...")
        ltf_stmt = select(Candle).where(Candle.symbol == "XAUUSD", Candle.timeframe == "H1").order_by(Candle.timestamp.desc()).limit(100)
        htf_stmt = select(Candle).where(Candle.symbol == "XAUUSD", Candle.timeframe == "H4").order_by(Candle.timestamp.desc()).limit(20)
        
        ltf_res = await session.execute(ltf_stmt)
        htf_res = await session.execute(htf_stmt)
        
        ltf_candles = ltf_res.scalars().all()
        htf_candles = htf_res.scalars().all()
        
        if not ltf_candles or not htf_candles:
            print("Missing candles in DB")
            return
            
        ltf_df = pd.DataFrame([{
            'timestamp': c.timestamp, 'open': float(c.open), 'high': float(c.high),
            'low': float(c.low), 'close': float(c.close), 'volume': float(c.volume) if c.volume is not None else 0.0
        } for c in reversed(ltf_candles)])
        
        htf_df = pd.DataFrame([{
            'timestamp': c.timestamp, 'open': float(c.open), 'high': float(c.high),
            'low': float(c.low), 'close': float(c.close), 'volume': float(c.volume) if c.volume is not None else 0.0
        } for c in reversed(htf_candles)])
        
        print(f"Loaded {len(ltf_df)} LTF, {len(htf_df)} HTF candles.")
        
        strat = AntiGravitySMC()
        print("Running strategy analysis...")
        res = strat.analyze(ltf_df, htf_df=htf_df)
        print(f"Result: {res}")

if __name__ == "__main__":
    asyncio.run(test_strategy())
