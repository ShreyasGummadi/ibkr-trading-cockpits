# IBKR Canada API & Account Setup Guide

## 1. Account Eligibility & Canadian Tax/Margin Rules
- **Non-Registered Margin Only**: Run automated options day trading only in an **IBKR Canada Non-Registered Margin** account with **Level 3+ Options Permissions** (required for spreads and iron condors).
- **Never Trade in TFSA / RRSP / FHSA**: CRA treats high-frequency / automated day trading in a TFSA as taxable business income, and registered Canadian accounts prohibit multi-leg margin spreads.
- **PDT Rule**: Accounts carried by **Interactive Brokers Canada Inc.** (CIRO-regulated) are exempt from the US FINRA \$25,000 Pattern Day Trader rule, though CIRO margin minimums (\$2,000 CAD) and real-time intraday liquidation still apply.
- **Keep a USD Cash Balance**: All target options (`SPY`, `QQQ`, US stocks) settle in **USD**. Holding converted USD cash avoids per-trade FX conversion fees and margin interest.

## 2. Market Data Subscriptions (Client Portal → Settings → Market Data)
Enable these in **Client Portal** (they automatically share to your **Paper Trading** account):
1. **OPRA (US Options) Level 1** (~ \$1.50 USD/mo, often waived with commissions) — required for live option bid/ask and Greeks.
2. **US Equity and Options Add-On Streaming Bundle** / NASDAQ & NYSE Network A/B/C Level 1 (~ \$4.50 USD/mo total non-pro) — required for real-time 5-minute bars and IBKR stock scanners.
3. **Optional News Key**: Set `export FINNHUB_API_KEY="your_key"` in your shell for Finnhub company news & US economic calendar; Yahoo/CNBC/SEC RSS feeds work with zero API keys.

## 3. TWS / IB Gateway API Configuration
In **Trader Workstation (TWS)** or **IB Gateway** → *Configure → Settings → API → Settings*:
1. Check **Enable ActiveX and Socket Clients**.
2. **Uncheck** **Read-Only API** (required for Paper/Live orders).
3. Verify Socket Ports:
   - **IB Gateway Paper**: `4002` (default probed first in `paper_auto`)
   - **TWS Paper**: `7497`
   - **IB Gateway Live**: `4001` (used only in `live_confirm` / `live_auto`)
   - **TWS Live**: `7496`
4. Add `127.0.0.1` to **Trusted IPs** so local Python connections do not stall on popup dialogs.

## 4. Safe Progression Path
1. Run `paper_auto` on Paper (`4002`/`7497`) for at least 2 weeks and review daily `audit` reports.
2. Switch `execution_mode = "live_confirm"` in `config/trading_config.toml` while running **TWS Live (`7496`)** so orders stage in TWS with `transmit=False` for 1-click visual review (or `trader_cli.py approve`).
3. Only switch to `"live_auto"` with `allow_live_auto = true` after verifying consistent paper and staged-live execution.
