# IBKR Options Daytrader (`ibkr-options-daytrader`)

Automated, risk-gated options day-trading skill and `ib_async` execution engine tailored for **IBKR Canada (Non-Registered Margin, Level 3+)**.

## Architecture
* **AI & Skill Layer (`.agents/skills/ibkr-options-daytrader/`)**: Antigravity runbook, CLI (`scripts/trader_cli.py`), and workspace safety rules (`GEMINI.md`).
* **Scanner & News Catalyst (`scanner.py`, `news_catalyst.py`)**: Pins `SPY` & `QQQ` and dynamically fills up to 10 S&P 500 / Nasdaq-100 movers via IBKR scanners + Finnhub/RSS catalysts, filtered for tight option spreads and high Open Interest.
* **3-Setup Strategy Engine (`strategy_engine.py`)**:
  1. **News + 5m/15m ORB Breakout** (Long Call/Put in low IV, Debit Vertical in high IV)
  2. **Trend Pullback to VWAP / 9-EMA** (`ADX >= 22`)
  3. **Post-10:30 AM `SPY`/`QQQ` Range / High-IV Credit Spreads & Iron Condors**
* **Deterministic Risk Gate (`risk_gate.py`)**: Pure Python non-overridable checks enforcing `min(1% equity, $250)` sizing, CAD→USD conversion, `2.5%` / `3`-loss daily circuit breakers, max `3` open positions (`max 2` same-direction cluster cap), `0DTE` single-stock ban, `SPY`/`QQQ`-only credit spreads, naked-short prohibition, and ±15m macro blackouts.
* **Execution & Daemon (`executor.py`, `trading_daemon.py`)**: Supports `paper_auto` (default), `live_confirm` (`transmit=False` staged orders), and `live_auto`, with 52w IV Rank, persistent streaming marks, 50% runner scale-out, trailing profit stops, **45-minute stagnant theta time-stops**, `MAE`/`MFE` & `15m`/`30m` post-exit tracking, and **mandatory 3:50 PM ET EOD flatten**.
* **5-Tab Live Cockpit & Replay Lab (`dashboard.py`, `pricing.py`, `replay.py`)**: Local web cockpit (`http://127.0.0.1:8765`) with live SSE telemetry, Portfolio Greeks, "Why Was This Trade Taken?" attribution drawer + mini 5m charts, Manual Defined-Risk Order Ticket with Black-Scholes payoff simulator, and historical 5m Session Replay Lab.

## Quick Start
```bash
# 1. Verify environment & run unit tests
python3 -m unittest discover -s tests -v

# 2. Launch the isolated 5-tab Demo Cockpit (safe Sunday simulator)
python3 .agents/skills/ibkr-options-daytrader/scripts/trader_cli.py dashboard --demo

# 3. Preview offline scanner, SPY setup analysis & 5m Session Replay
python3 .agents/skills/ibkr-options-daytrader/scripts/trader_cli.py scan --offline-demo
python3 .agents/skills/ibkr-options-daytrader/scripts/trader_cli.py analyze --symbol SPY --offline-demo
python3 .agents/skills/ibkr-options-daytrader/scripts/trader_cli.py replay --symbol SPY --days 5 --offline-demo

# 4. Check live/paper IBKR Gateway or TWS connection
python3 .agents/skills/ibkr-options-daytrader/scripts/trader_cli.py check-connection
```

---

## Weekend Futures & 24/7 Crypto Lab (`weekend-futures-crypto`)

An **isolated companion cockpit** on `http://127.0.0.1:8766` (IBKR `client_id` `27`/`28`/`29`, virtual `$10,000` bankroll, `logs/weekend_journal.db`) for 24/7 Crypto (`PAXOS` live on IBKR Paper + Coinbase/Kraken local leveraged/short sim) and Micro Futures (`MES`, `MNQ`, `MGC`, `MCL`, `MBT`, `MET` with `outsideRth=True` Globex brackets and an interactive Practice Tape bar stepper):

```bash
# 1. Verify IBKR Paper & active volume-resolved contracts
python3 .agents/skills/weekend-futures-crypto/scripts/weekend_cli.py check-connection
python3 .agents/skills/weekend-futures-crypto/scripts/weekend_cli.py contracts

# 2. Launch the isolated Weekend Cockpit (http://127.0.0.1:8766)
python3 .agents/skills/weekend-futures-crypto/scripts/weekend_cli.py cockpit --port 8766
```
