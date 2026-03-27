# AntiGravity — SMC Strategy Copilot Instructions
# Place this file at: .github/copilot-instructions.md in your QuantLive project root

---

## WHO YOU ARE HELPING

You are assisting a developer building **QuantLive** — an automated Gold (XAUUSD) trading signal system built in Python/FastAPI with PostgreSQL. The developer is upgrading the strategy logic to implement a professional **Smart Money Concepts (SMC)** approach called **AntiGravity**.

---

## PROJECT STRUCTURE (KNOW THIS)

```
app/
  config.py               ← env settings (DB, API keys, account balance)
  models/
    candle.py             ← OHLCV bars table
    signal.py             ← buy/sell signals with entry, SL, TP1, TP2
    strategy.py           ← strategy registry
    outcome.py            ← did signal hit TP or SL
    backtest_result.py    ← win rate, Sharpe, profit factor
    optimized_params.py   ← best params per strategy
    strategy_performance.py
  strategies/
    base.py               ← BaseStrategy class — ALL strategies inherit this
    liquidity_sweep.py    ← existing strategy (to be upgraded)
    trend_continuation.py
    breakout_expansion.py
    ema_momentum.py
  services/
    candle_ingestor.py    ← fetches OHLCV from Twelve Data API (M15, H1, H4, D1)
    signal_generator.py   ← runs strategies against candles, produces signals
    signal_pipeline.py    ← orchestrates: fetch → strategy → filter → save
    risk_manager.py       ← validates R:R ratio, position sizing, max risk %
    backtester.py         ← replays historical candles through strategy
    outcome_detector.py   ← checks every 90s if signal hit TP or SL
    feedback_controller.py← adjusts confidence scores from performance
    strategy_selector.py  ← picks which strategies to run based on conditions
    gold_intelligence.py  ← detects session (London/NY/Asian), trend, volatility
    param_optimizer.py    ← finds best strategy params via grid search
  workers/
    scheduler.py          ← APScheduler jobs (candle refresh, signal scan, etc.)
  api/
    health.py / status.py / candles.py / chart.py / dashboard.py
  templates/
    dashboard HTML
```

**Key rule:** Any new strategy file added to `app/strategies/` is **auto-registered** — no manual wiring needed.

---

## THE ANTIGRAVITY SMC STRATEGY (IMPLEMENT THIS)

This is the core trading logic you must help implement in code. Every suggestion should reinforce this framework.

### The 6-Point Go/No-Go Checklist

A signal is only valid when ALL 6 conditions are TRUE. Implement as a gating function that returns early with `None` if any check fails.

```
1. LIQUIDITY_SWEEP     → Price has raided Buy-Side Liquidity (BSL) or Sell-Side Liquidity (SSL)
                         BSL = previous swing HIGH broken and reclaimed
                         SSL = previous swing LOW broken and reclaimed
                         Detection: candle wick pierces prior swing, body closes back inside range

2. HTF_FVG_ALIGNMENT   → The sweep occurred INTO a Higher Timeframe Fair Value Gap
                         HTF = H4 or Daily candles
                         FVG = 3-candle pattern: gap between candle[i-2].high and candle[i].low (bullish)
                                                   gap between candle[i-2].low and candle[i].high (bearish)
                         Price must be touching or inside this FVG zone during the sweep

3. IFVG_CONFIRMATION   → After the sweep, price reverses and closes above a bearish FVG (BUY)
                         or below a bullish FVG (SELL) on the execution timeframe (M15 or H1)
                         This converts the FVG to an Inversion FVG (iFVG) — the entry zone

4. ENTRY_TRIGGER       → Entry is placed at the OPEN of the very next candle after iFVG confirms
                         No anticipation. No limit orders into the zone. Candle open only.

5. STOP_LOSS           → SL is strictly at the LOW of the iFVG candle (BUY trade)
                         or the HIGH of the iFVG candle (SELL trade)
                         Never wider. Never arbitrary.

6. TAKE_PROFIT         → TP targets the opposing liquidity pool
                         BUY → target nearest BSL (prior swing high, equal highs)
                         SELL → target nearest SSL (prior swing low, equal lows)
                         Minimum R:R must be 1:2 or trade is skipped
```

### Confluence Filters (apply AFTER the 6-point checklist passes)

```
KILLZONE_FILTER        → Only generate signals during:
                         London Open:   02:00 – 05:00 EST
                         New York Open: 08:00 – 11:00 EST
                         Outside these windows: log as "killzone_miss", do not emit signal

SMT_DIVERGENCE         → Smart Money Technique: correlated pair diverges during the sweep
                         If XAUUSD sweeps a high → DXY should NOT confirm (shows fake sweep)
                         Implement as a confidence score multiplier (+0.15 if present)

BREAK_EVEN_RULE        → Once price reaches the first "trouble area" (prior OB or swing),
                         flag the signal for BE management in outcome_detector.py

NEWS_BLACKOUT          → No signals within 15 min of high-impact events
                         Integrate with a news calendar check (add to gold_intelligence.py)
```

---

## HOW TO IMPLEMENT: CODE PATTERNS TO FOLLOW

### 1. Adding the AntiGravity strategy file

```python
# app/strategies/antigravity_smc.py
from app.strategies.base import BaseStrategy
from app.models.candle import Candle
from typing import Optional

class AntiGravitySMC(BaseStrategy):
    name = "antigravity_smc"
    
    def analyze(self, candles: list[Candle]) -> list[dict]:
        signals = []
        # Need: htf_candles (H4/D1) + ltf_candles (M15/H1) passed in
        # Step 1: detect_liquidity_sweep(ltf_candles)
        # Step 2: check_htf_fvg_alignment(sweep, htf_candles)
        # Step 3: confirm_ifvg(ltf_candles, sweep)
        # Step 4-6: build signal dict with entry/sl/tp
        return signals
```

### 2. FVG Detection helper (reusable)

```python
def detect_fvg(candles: list, direction: str) -> list[dict]:
    """
    Returns list of Fair Value Gaps.
    Bullish FVG: candle[i].low > candle[i-2].high  (gap up)
    Bearish FVG: candle[i].high < candle[i-2].low  (gap down)
    """
```

### 3. Liquidity Sweep Detection

```python
def detect_liquidity_sweep(candles: list, lookback: int = 20) -> Optional[dict]:
    """
    Checks if the most recent candle:
    - Wicked above the highest high in last `lookback` candles (BSL sweep)
    - Wicked below the lowest low in last `lookback` candles (SSL sweep)
    - AND the candle body closed back inside the range (reclaim = confirmation)
    Returns: { type: 'BSL'|'SSL', swept_level: float, candle_index: int }
    """
```

### 4. iFVG Confirmation

```python
def confirm_ifvg(candles: list, sweep: dict) -> Optional[dict]:
    """
    After sweep candle, look at the next 1-3 candles.
    Bullish iFVG (after SSL sweep): price closes ABOVE a prior bearish FVG
    Bearish iFVG (after BSL sweep): price closes BELOW a prior bullish FVG
    The FVG that gets 'inverted' becomes the entry zone.
    Returns: { ifvg_high: float, ifvg_low: float, direction: 'BUY'|'SELL' }
    """
```

### 5. Signal dict format (matches existing schema)

```python
signal = {
    "strategy": "antigravity_smc",
    "symbol": "XAUUSD",
    "direction": "BUY",          # or "SELL"
    "entry_price": float,
    "stop_loss": float,          # iFVG low (BUY) or iFVG high (SELL)
    "take_profit_1": float,      # opposing liquidity level
    "take_profit_2": float,      # extended liquidity (optional)
    "confidence": float,         # 0.0 – 1.0
    "reasoning": str,            # human-readable explanation
    "timeframe": "M15",
    "checklist": {               # audit trail — which gates passed
        "liquidity_sweep": bool,
        "htf_fvg_alignment": bool,
        "ifvg_confirmed": bool,
        "killzone": bool,
        "smt_divergence": bool,
    }
}
```

---

## RULES FOR COPILOT WHEN SUGGESTING CODE

1. **Always preserve the BaseStrategy interface** — `analyze(candles)` returns `list[dict]`
2. **Multi-timeframe aware** — AntiGravity needs BOTH H4/D1 candles (HTF) AND M15/H1 candles (LTF). If you see `candles` being passed, ask/assume both are available or suggest refactoring `signal_generator.py` to pass both
3. **Never hardcode lot sizes** — always derive from `risk_manager.py` (account_balance × risk_pct ÷ sl_distance)
4. **Session awareness is in `gold_intelligence.py`** — use `get_current_session()` from there, do not reimplement
5. **Signals go through `risk_manager.py` validation** before being saved — don't bypass this
6. **Confidence scoring** — base confidence starts at 0.6, add:
   - +0.15 if SMT divergence confirmed
   - +0.10 if HTF FVG is a fresh (untouched) zone
   - +0.10 if inside killzone
   - -0.20 if news event within 15 minutes
7. **Logging** — use `logger = logging.getLogger(__name__)` and log each checklist gate result at DEBUG level
8. **Type hints** — always include them (this project follows typed Python)
9. **When backtesting** — the strategy must work with historical candles passed in sequence (no lookahead bias — never use future candles to validate past signals)

---

## UPGRADE PRIORITIES (WHAT TO WORK ON)

In order of impact:

1. **`app/strategies/antigravity_smc.py`** — create the new strategy file implementing all 6 checklist points
2. **`app/strategies/liquidity_sweep.py`** — upgrade existing basic sweep detection to the full AntiGravity sweep logic (wick + reclaim pattern)
3. **`app/services/signal_generator.py`** — refactor to pass both HTF and LTF candles to strategies that need multi-timeframe context
4. **`app/services/gold_intelligence.py`** — add `get_htf_fvg_zones()` method that returns active H4/Daily FVGs
5. **`app/services/risk_manager.py`** — enforce minimum 1:2 R:R check, add iFVG-based SL validation
6. **`app/services/outcome_detector.py`** — add break-even trigger logic when price hits first trouble area
7. **`app/services/feedback_controller.py`** — wire AntiGravity checklist scores into confidence adjustment loop

---

## WHAT NOT TO DO

- Do NOT suggest EMA crossovers or RSI as signal triggers — this strategy is purely price action / SMC
- Do NOT suggest "wider stops for safety" — SL is always at iFVG extremity, non-negotiable
- Do NOT generate signals outside of London/NY killzones unless the killzone filter is explicitly disabled
- Do NOT use external indicator libraries (TA-Lib, pandas_ta) for the core logic — implement from raw OHLCV
- Do NOT refactor the scheduler or API layer unless specifically asked
