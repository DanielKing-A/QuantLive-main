# The King's Strategy — Master Trading Logic Skill

> **This is the master prompt / canonical reference for all trading logic in QuantLive.**
> All strategy implementation, signal generation, risk management, and code suggestions
> must conform to the rules and framework defined in this document.

---

## Source of Truth

The full specification lives in:
```
copilot-instructions.md   ← master prompt (AntiGravity SMC strategy spec)
```

This SKILL.md exists to mark that file as the **authoritative source** for:
- Trading rules and entry conditions
- Signal format and schema
- Risk management constraints
- Multi-timeframe logic (HTF + LTF)
- Killzone session filters
- Confidence scoring rules

---

## Strategy: AntiGravity SMC

**Symbol:** XAUUSD (Gold)
**Approach:** Smart Money Concepts (SMC) — price action only, no indicators

### The 6-Point Go/No-Go Checklist

| # | Gate | Description |
|---|---|---|
| 1 | `LIQUIDITY_SWEEP` | Price wicks above/below a swing high/low and body closes back inside (reclaim) |
| 2 | `HTF_FVG_ALIGNMENT` | The sweep happened into an H4 or D1 Fair Value Gap zone |
| 3 | `IFVG_CONFIRMATION` | Price then inverts the FVG on M15/H1 — this becomes the entry zone |
| 4 | `ENTRY_TRIGGER` | Entry = open of next candle after iFVG confirms. No limit orders |
| 5 | `STOP_LOSS` | SL = low of iFVG candle (BUY) or high of iFVG candle (SELL). Never wider |
| 6 | `TAKE_PROFIT` | TP = opposing liquidity pool. Minimum R:R 1:2 or skip |

### Confluence Filters

| Filter | Rule |
|---|---|
| `KILLZONE` | London Open 02:00–05:00 EST / NY Open 08:00–11:00 EST only |
| `SMT_DIVERGENCE` | DXY diverges during XAUUSD sweep → +0.15 confidence |
| `BREAK_EVEN_RULE` | Flag signal for BE when price reaches first trouble area |
| `NEWS_BLACKOUT` | No signals within 15 min of high-impact news events |

### Confidence Scoring

```
Base confidence: 0.60
+ 0.15  if SMT divergence confirmed
+ 0.10  if HTF FVG is fresh (untouched)
+ 0.10  if inside killzone
- 0.20  if news event within 15 minutes
```

---

## Non-Negotiable Rules

1. **SL is always at the iFVG extremity** — never wider, never arbitrary
2. **Entry = candle open only** — no limit orders anticipating the zone
3. **Signals only during London/NY killzones** — log `killzone_miss` otherwise
4. **No EMA/RSI/TA indicators** — pure price action (OHLCV) only
5. **Minimum R:R = 1:2** — signals below this are discarded silently
6. **Multi-timeframe required** — strategies need both HTF (H4/D1) AND LTF (M15/H1) candles
7. **No lookahead bias** in backtesting — never use future bars to validate past signals

---

## Files to Implement

```
app/strategies/antigravity_smc.py     ← NEW — main strategy class
app/strategies/helpers/fvg.py         ← NEW — FVG detection helper
app/services/signal_generator.py      ← MODIFY — add HTF candle support
app/services/gold_intelligence.py     ← MODIFY — add get_htf_fvg_zones()
app/services/risk_manager.py          ← MODIFY — enforce 1:2 R:R + iFVG SL
app/services/outcome_detector.py      ← MODIFY — add break-even trigger
```

---

*For full spec, code patterns and rules, see [`copilot-instructions.md`](./copilot-instructions.md)*
