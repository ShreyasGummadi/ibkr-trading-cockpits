# Strategy Playbook & Exit Rules

## 1. Session Schedule (America/New_York)
- **09:15 ET**: Pre-market dynamic watchlist build (`SPY`, `QQQ` + up to 10 S&P 500 / Nasdaq-100 movers).
- **09:35 – 15:30 ET**: Active entry window (first 5 minutes `09:30–09:35` skipped to avoid wide opening option spreads).
- **10:30 – 14:30 ET**: Setup 3 window (`SPY`/`QQQ` range / high-IV credit spreads & iron condors).
- **15:50 ET**: Mandatory EOD flatten sweep (cancels all working orders and closes all intraday option positions).
- **15:55 ET**: Daily Markdown & SQLite/JSONL trade audit generation.

## 2. Guarded DTE Policy
| Asset Class | Default DTE | 0DTE Rule |
| :--- | :--- | :--- |
| **SPY / QQQ** | `1–4 DTE` | Allowed **strictly before 13:00 ET** |
| **Single-Name Stocks** | `5–14 DTE` | **Permanently banned** (prevents Friday pin & IBKR auto-liquidation) |

## 3. Three-Setup Entry Engine
1. **Setup 1 — News + ORB Breakout (5m / 15m)**:
   - Long trigger: `Price > max(ORB5_high, ORB15_high)`, `Price > VWAP`, `EMA9 > EMA21`, `RVOL >= 1.5`, catalyst not bearish.
   - Short trigger: `Price < min(ORB5_low, ORB15_low)`, `Price < VWAP`, `EMA9 < EMA21`, `RVOL >= 1.5`, catalyst not bullish.
   - Structure: `IV Rank < 50%` → Long Call / Put (`~0.52 Δ`); `IV Rank >= 50%` → Bull Call / Bear Put Debit Spread (`0.50 Δ` / `0.28 Δ`).
2. **Setup 2 — Trend Pullback to VWAP / 9-EMA**:
   - Requires `ADX(14) >= 22`, price pulling back within `0.25 * ATR(14)` of VWAP or EMA9 in trend direction (`RSI < 70` for longs, `RSI > 30` for shorts).
   - Same IV-aware single-leg vs. debit-spread selection.
3. **Setup 3 — Post-10:30 AM `SPY` / `QQQ` Range / High-IV Premium Selling**:
   - Strictly `SPY` or `QQQ`, `10:30–14:30 ET`, `ADX(14) < 20`, `IV Rank >= 45%`.
   - `40 <= RSI <= 60` → Iron Condor (`~0.20 Δ` short legs + `$3` protective wings).
   - `RSI < 40` near/below VWAP → Bull Put Credit Spread; `RSI > 60` near/above VWAP → Bear Call Credit Spread.

## 4. Exit & Risk Controls
- **Long Calls / Puts**: Hard stop `-28%`; trailing profit stop activates at `+35%` (trails `-12%` from peak); **45-minute stagnant theta time-stop** exits if held `>= 45m` with PnL in `[-10%, +10%]`.
- **Debit Spreads**: Stop at `-45%` of debit paid; take profit at `+65%` of max spread profit.
- **Credit Spreads / Iron Condors**: Take profit at `50%` of initial credit collected; stop-loss if debit-to-close reaches `2.0x` initial credit.
- **IBKR `BAG` Combo Convention**: Opening `BAG` always uses `Order.action = "BUY"` with per-leg `ComboLeg.action` (`BUY`/`SELL`); net debits use `+lmtPrice` and net credits use `-lmtPrice`. Closing reverses every leg (`BUY`↔`SELL`) with `Order.action = "BUY"` and positive debit limit.
