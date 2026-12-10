---
name: ibkr-options-daytrader
description: >-
  Use this skill when the user asks to scan US markets for liquid options or news catalysts,
  analyze SPY/QQQ or top S&P 500/Nasdaq-100 intraday option setups, run or monitor the IBKR
  day-trading daemon, check IBKR Canada connectivity, approve staged live orders, emergency-flatten
  positions, or generate a daily options trading P&L audit.
---

# IBKR Options Daytrader Skill

Operates the workspace's deterministic `ib_async` options day-trading engine for **IBKR Canada (Non-Registered Margin, Level 3+)** across **Paper (`paper_auto`)**, **Staged Live (`live_confirm`)**, and **Guarded Live (`live_auto`)** modes.

## Safety Rules (Always Enforce)
1. **Paper-First**: Keep `execution_mode = "paper_auto"` in [trading_config.toml](../../../config/trading_config.toml) unless the user explicitly asks to stage (`live_confirm`) or automate (`live_auto`) on Live.
2. **Never Bypass `risk_gate.py`**: All trades must pass deterministic sizing (`min(1% equity, $250)`), daily circuit breakers (`2.5%` drawdown / `3` losses in a row), `0DTE` single-stock bans, and `SPY`/`QQQ`-only credit-spread restrictions.
3. **Human Confirmation on Live Staging**: In `live_confirm` mode, orders are staged with `transmit=False`. Never run `approve` without explicit user confirmation of the ticker, strategy, strikes, expiry, and max risk.

## Core CLI Commands

Run via [trader_cli.py](./scripts/trader_cli.py):

1. **Pre-flight IBKR Connection & CAD→USD Check**:
   ```bash
   python3 .agents/skills/ibkr-options-daytrader/scripts/trader_cli.py check-connection
   ```
2. **Dynamic Watchlist & News Catalyst Scan** (`SPY`, `QQQ` + up to 10 S&P 500/NDX movers):
   ```bash
   python3 .agents/skills/ibkr-options-daytrader/scripts/trader_cli.py scan
   # Offline preview without TWS/Gateway running:
   python3 .agents/skills/ibkr-options-daytrader/scripts/trader_cli.py scan --offline-demo
   ```
3. **Analyze Single Ticker Setup, Guarded DTE & RiskGate**:
   ```bash
   python3 .agents/skills/ibkr-options-daytrader/scripts/trader_cli.py analyze --symbol SPY
   ```
4. **Check Active / Staged Positions & Daily Circuit Breaker Status**:
   ```bash
   python3 .agents/skills/ibkr-options-daytrader/scripts/trader_cli.py status
   ```
5. **Run Trading Daemon** (live stops, trailing profit, 50% scale-out, 45m theta time-stop, 3:50 PM ET flatten):
   ```bash
   python3 .agents/skills/ibkr-options-daytrader/scripts/trader_cli.py daemon --with-dashboard
   # Single cycle test:
   python3 .agents/skills/ibkr-options-daytrader/scripts/trader_cli.py daemon --once
   ```
6. **Launch 5-Tab Live Trading & Attribution Cockpit**:
   ```bash
   python3 .agents/skills/ibkr-options-daytrader/scripts/trader_cli.py dashboard --demo
   # Live Paper/IBKR cockpit on 127.0.0.1:8765:
   python3 .agents/skills/ibkr-options-daytrader/scripts/trader_cli.py dashboard
   ```
7. **Run Intraday 5m Session Replay Simulator**:
   ```bash
   python3 .agents/skills/ibkr-options-daytrader/scripts/trader_cli.py replay --symbol SPY --days 6 --offline-demo
   ```
8. **Approve Staged `live_confirm` Orders** (only after user confirmation):
   ```bash
   python3 .agents/skills/ibkr-options-daytrader/scripts/trader_cli.py approve
   ```
9. **Emergency Kill-Switch (Flatten All Positions & Cancel Open Orders)**:
   ```bash
   python3 .agents/skills/ibkr-options-daytrader/scripts/trader_cli.py flatten --reason "User requested flatten"
   ```
10. **Generate End-of-Day Audit Report**:
   ```bash
   python3 .agents/skills/ibkr-options-daytrader/scripts/trader_cli.py audit
   ```

## Optional Weekday Morning Automation
To schedule an automated weekday pre-market scan & health check at 9:15 AM ET, recommend the `/schedule` command with:
`CRON_TZ=America/New_York 15 9 * * 1-5`

## Reference Manuals
- Strategy rules, entry/exit math, and `BAG` combo conventions: [Strategy Playbook](./references/strategy_playbook.md)
- IBKR Canada TWS / IB Gateway, OPRA market data, and CAD/USD FX setup: [IBKR Canada Setup Guide](./references/ibkr_canada_guide.md)
