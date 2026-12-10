---
name: weekend-futures-crypto
description: Launch, monitor, or control the isolated Weekend Futures & 24/7 Crypto Lab (port 8766, IBKR Paper 7497/4002), check active volume-aware Micro Futures contracts and PAXOS crypto pairs, inspect the virtual $10,000 bankroll, reset wallet epochs, or emergency-flatten weekend positions.
---

# Weekend Futures & 24/7 Crypto Lab (`weekend-futures-crypto`)

Completely isolated companion system to `ibkr-options-daytrader`, designed for 24/7 crypto and CME/COMEX/NYMEX Micro Futures (`Sun 18:00 ET – Fri 16:50 ET` Globex + Practice Tape when closed).

## Safety Invariants
1. **Paper-Only Port Lock**: Locked to `execution_mode = "paper_auto"` and IBKR Paper ports (`7497` TWS / `4002` Gateway). Never connects to Live ports (`7496`/`4001`).
2. **Isolated Virtual `$10,000` Sub-Ledger**: [WeekendRiskGate](../../../src/weekend_trader/risk_gate.py) enforces `$100` (`1%`) max risk per trade, `$300` (`3%`) session drawdown halt, max `3` open positions (`2` auto cap), and initial margin limits regardless of total IBKR Paper NetLiq.
3. **Isolation**: Uses `src/weekend_trader/`, [weekend_config.toml](../../../config/weekend_config.toml), `logs/weekend_journal.db`, IBKR `clientId` `27`/`28`/`29`, and `http://127.0.0.1:8766` (zero shared state with weekday `8765`).

## CLI Commands

Run from the repository root:

```bash
# 1. Verify IBKR Paper connectivity & Globex schedule
python3 .agents/skills/weekend-futures-crypto/scripts/weekend_cli.py check-connection

# 2. Inspect volume-resolved Micro Futures & PAXOS crypto pairs
python3 .agents/skills/weekend-futures-crypto/scripts/weekend_cli.py contracts

# 3. Launch the live Indigo/Cyan Cockpit on http://127.0.0.1:8766 (IBKR Paper + Auto-Bot)
python3 .agents/skills/weekend-futures-crypto/scripts/weekend_cli.py cockpit --port 8766

# 4. Inspect virtual $10k wallet, open positions & You-vs-AutoBot stats
python3 .agents/skills/weekend-futures-crypto/scripts/weekend_cli.py status

# 5. Reset virtual $10k wallet epoch or emergency-flatten open positions
python3 .agents/skills/weekend-futures-crypto/scripts/weekend_cli.py reset-wallet
python3 .agents/skills/weekend-futures-crypto/scripts/weekend_cli.py flatten
```

See [futures_and_crypto_guide.md](references/futures_and_crypto_guide.md) for Micro Futures contract specs, IBKR `PAXOS` order rules, and Trade Coach grading criteria.
