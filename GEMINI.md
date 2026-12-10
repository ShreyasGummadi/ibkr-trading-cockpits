# IBKR Options Daytrader Workspace Rules

These rules govern all AI-assisted operations and code changes in this workspace.

## Hard Safety Invariants
1. **Risk Gate Integrity**: NEVER weaken, bypass, or modify hard risk caps in `src/ibkr_daytrader/risk_gate.py` (1% / $250 risk cap, 2.5% / 3-loss daily circuit breaker, max 3 open positions, max 2 same-direction positions, 0DTE single-stock ban, `SPY`/`QQQ`-only credit spreads & iron condors, naked-short ban) without explicit user approval. All manual orders from the web cockpit must also pass `RiskGate.evaluate(...)` and `X-CSRF-Token` validation.
2. **Paper-First Lock**: NEVER change `execution_mode` in `config/trading_config.toml` from `"paper_auto"` to `"live_confirm"` or `"live_auto"`, or set `allow_live_auto = true`, unless the user explicitly instructs you to.
3. **No Naked Short Options**: NEVER construct or transmit naked short calls, naked short puts, or undefined-risk option combos. Every short option leg must be paired with a protective long leg of the same underlying, right, and expiration.
4. **Account Eligibility (IBKR Canada)**: Trade ONLY in a Non-registered Margin account (or Cash account for single-leg calls/puts). NEVER run automated day trading in a TFSA, RRSP, FHSA, or RESP.
5. **Pre-Flight Check**: Always verify connection and state with `trader_cli.py check-connection` and `trader_cli.py status` before launching or approving live/paper sessions.
6. **Runtime Dependencies**: Keep the Python engine compatible with Python 3.15+ using only `ib_async`, `numpy`, `aiohttp`, and the Python standard library. Do not use deprecated `asyncio.get_event_loop()` calls; use `asyncio.run(...)` or `asyncio.get_running_loop()`.
