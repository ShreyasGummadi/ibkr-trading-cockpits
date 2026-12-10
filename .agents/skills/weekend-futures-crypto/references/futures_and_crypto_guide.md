# Weekend Futures & 24/7 Crypto Reference Guide

## 1. Core Futures Universe (CME / COMEX / NYMEX Micros)
| Symbol | Exchange | Multiplier | Min Tick | Tick Value | Init Margin (Est) | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| `MES` | CME | `$5` / pt | `0.25` | `$1.25` | `~$2,400` | Micro E-mini S&P 500 |
| `MNQ` | CME | `$2` / pt | `0.25` | `$0.50` | `~$3,500` | Micro E-mini Nasdaq-100 |
| `MGC` | COMEX | `$10` / oz | `0.10` | `$1.00` | `~$1,800` | Micro Gold (watch volume rollover!) |
| `MCL` | NYMEX | `$100` / bbl | `0.01` | `$1.00` | `~$750` | Micro WTI Crude Oil |
| `MBT` | CME | `0.1 BTC` | `5.00` | `$0.50` | `~$2,000` | Micro Bitcoin Futures (Long/Short) |
| `MET` | CME | `0.1 ETH` | `0.50` | `$0.05` | `~$120` | Micro Ether Futures (Long/Short) |

* **Volume-Aware Front-Month Selection**: Delivery contracts near First Notice Day (such as `MGCZ6` on Dec 6) lose liquidity early. `resolve_active_futures()` checks 20-bar volume on the two nearest expirations and routes to the active month (`MGCG7`).
* **Globex Brackets**: All IBKR Paper Futures orders use `outsideRth = True` and snap Entry / Stop / Target to `min_tick`.

## 2. Hybrid 24/7 Crypto Routing
* **`IBKR_PAXOS` (`BTC`, `ETH`, `SOL`, `LINK` 1x Spot Long)**: Executes directly on IBKR Paper via marketable `LIMIT` orders with `tif="IOC"` (since `PAXOS` rejects `DAY`/`GTC` and server-side `STP` orders). The daemon runs a **Local OCO Guardian** on streaming `PAXOS` ticks every 1–2 seconds.
* **`LOCAL_CRYPTO_SIM` (`DOGE`, `XRP`, Short Crypto, or `2x–3x` Leverage)**: Uses live public Coinbase Exchange / Kraken quotes & top-of-book depth, simulating spread crossing, `2 bps` slippage, Maker (`0.12%`) / Taker (`0.26%`) fees, and exact liquidation levels.

## 3. Trade Coach (`A–D`) Grading Rubric
Every closed position is scored out of `100` (`A >= 85`, `B >= 70`, `C >= 55`, `D < 55`):
1. **15m Trend Alignment (25 pts)**: Rewarded when trading with the `15m` EMA9/EMA21 bias (exempt for Range Reversion scalps).
2. **Fee Drag vs. 1R (25 pts)**: Penalized when round-trip fees exceed `20%` of `1R` stop risk.
3. **Entry Timing vs. VWAP (25 pts)**: Penalized for chasing `> 1.5 ATR` beyond Session VWAP on momentum setups.
4. **MAE / MFE Management (25 pts)**: Rewards letting winners run and protecting `+1R` excursions via B/E stops or `50%` scale-outs.
