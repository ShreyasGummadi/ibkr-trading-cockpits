"""HTML/Tailwind/Canvas UI renderer for the 5-Tab Live Cockpit and Side-Pane Artifact."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from .config import TradingConfig
from .journal import TradeJournal
from .pricing import compute_portfolio_greeks

ET_TZ = ZoneInfo("America/New_York")


def serialize_position_for_ui(pos) -> dict[str, Any]:
    return {
        "position_id": pos.position_id,
        "symbol": pos.symbol,
        "setup_type": pos.setup_type,
        "strategy_type": pos.strategy_type,
        "expiry": pos.expiry,
        "dte": pos.dte,
        "quantity": pos.quantity,
        "initial_quantity": pos.initial_quantity or pos.quantity,
        "entry_price": pos.entry_price,
        "is_credit": pos.is_credit,
        "max_loss_usd": pos.max_loss_usd,
        "max_profit_usd": pos.max_profit_usd,
        "stop_loss_price": pos.stop_loss_price,
        "take_profit_price": pos.take_profit_price,
        "opened_at": pos.opened_at.isoformat(),
        "closed_at": pos.closed_at.isoformat() if pos.closed_at else None,
        "close_price": pos.close_price,
        "gross_pnl_usd": pos.gross_pnl_usd,
        "commission_usd": pos.commission_usd,
        "realized_pnl_usd": pos.realized_pnl_usd,
        "close_reason": pos.close_reason,
        "status": pos.status,
        "origin": pos.origin,
        "direction": pos.direction,
        "rationale": pos.rationale,
        "thesis_note": pos.thesis_note,
        "catalyst_score": pos.catalyst_score,
        "catalyst_bias": pos.catalyst_bias,
        "catalyst_headline": pos.catalyst_headline,
        "catalyst_source": pos.catalyst_source,
        "catalyst_url": pos.catalyst_url,
        "catalyst_events": json.loads(pos.catalyst_events_json or "[]"),
        "underlying_entry_price": pos.underlying_entry_price,
        "iv_rank": pos.iv_rank,
        "iv_percentile": pos.iv_percentile,
        "iv_hv_ratio": pos.iv_hv_ratio,
        "indicators": json.loads(pos.indicators_json or "{}"),
        "entry_bars": json.loads(pos.entry_bars_json or "[]"),
        "scaled_out": pos.scaled_out,
        "auto_manage_exits": pos.auto_manage_exits,
        "last_mark_price": pos.last_mark_price,
        "unrealized_pnl_usd": pos.unrealized_pnl_usd,
        "mae_pct": round(pos.mae_pct * 100.0, 1),
        "mfe_pct": round(pos.mfe_pct * 100.0, 1),
        "post_exit_15m_price": pos.post_exit_15m_price,
        "post_exit_30m_price": pos.post_exit_30m_price,
        "review_tags": json.loads(pos.review_tags_json or "[]"),
        "review_note": pos.review_note,
        "legs": [
            {
                "con_id": l.con_id,
                "symbol": l.symbol,
                "expiry": l.expiry,
                "strike": l.strike,
                "right": l.right,
                "action": l.action,
                "ratio": l.ratio,
                "bid": l.bid,
                "ask": l.ask,
                "mid": l.mid,
                "delta": l.delta,
                "implied_vol": l.implied_vol,
                "open_interest": l.open_interest,
            }
            for l in pos.legs
        ],
    }


def render_cockpit_html(
    csrf_token: str,
    demo_mode: bool,
    cfg: TradingConfig,
) -> str:
    """Render the full 5-Tab Live Trading Cockpit & Manual Order Ticket HTML."""
    mode_label = cfg.mode.execution_mode.value.upper()
    is_live_mode = cfg.mode.execution_mode.value != "paper_auto" and not demo_mode
    boot_cfg = json.dumps(
        {
            "csrf_token": csrf_token,
            "demo_mode": demo_mode,
            "execution_mode": mode_label,
            "is_live_mode": is_live_mode,
            "max_risk_usd": cfg.risk.max_risk_usd_per_trade,
            "max_daily_loss_pct": cfg.risk.max_daily_loss_pct * 100.0,
            "max_open_positions": cfg.risk.max_open_positions,
            "max_same_dir": cfg.risk.max_same_direction_positions,
        }
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>IBKR Options Daytrader — Cockpit</title>
  <script src="https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js"></script>
  <style>
    :root {{
      --bg: #0b1120;
      --card: #111827;
      --card2: #1a2436;
      --border: #263248;
      --fg: #f1f5f9;
      --muted: #94a3b8;
      --primary: #3b82f6;
      --success: #10b981;
      --warning: #f59e0b;
      --error: #ef4444;
    }}
    body {{ background: var(--bg); color: var(--fg); font-family: -apple-system, BlinkMacSystemFont, "Inter", sans-serif; font-size: 13px; }}
    .panel {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; }}
    .subpanel {{ background: var(--card2); border: 1px solid var(--border); border-radius: 8px; }}
    .tab-btn.active {{ background: var(--primary); color: #fff; }}
    .tabular {{ font-variant-numeric: tabular-nums; }}
    ::-webkit-scrollbar {{ width: 6px; height: 6px; }}
    ::-webkit-scrollbar-thumb {{ background: #334155; border-radius: 4px; }}
  </style>
</head>
<body class="min-h-screen antialiased">
  <!-- Top Institutional Telemetry & Risk Bar -->
  <header class="sticky top-0 z-30 border-b border-[var(--border)] bg-[#0b1120]/95 backdrop-blur px-4 py-2.5">
    <div class="max-w-[1560px] mx-auto flex flex-wrap items-center justify-between gap-3">
      <div class="flex flex-wrap items-center gap-2.5">
        <span class="font-bold tracking-tight text-sm text-white">IBKR Options Cockpit</span>
        <span id="badge-mode" class="px-2 py-0.5 rounded text-xs font-semibold bg-emerald-500/20 text-emerald-300 border border-emerald-500/30">{'DEMO SIMULATOR' if demo_mode else mode_label}</span>
        <span id="badge-conn" class="px-2 py-0.5 rounded text-xs font-medium bg-slate-800 text-slate-300 border border-slate-700">Connecting...</span>
        <span id="badge-account" class="text-xs text-[var(--muted)] font-mono"></span>
      </div>

      <!-- Live Portfolio KPIs & Book Greeks -->
      <div class="flex flex-wrap items-center gap-4 text-xs tabular">
        <div><span class="text-[var(--muted)]">Net P&amp;L</span> <strong id="kpi-net-pnl" class="ml-1 font-mono">$0.00</strong></div>
        <div><span class="text-[var(--muted)]">Unrealized</span> <strong id="kpi-unrealized" class="ml-1 font-mono">$0.00</strong></div>
        <div><span class="text-[var(--muted)]">SPY $Δ</span> <strong id="kpi-spy-delta" class="ml-1 font-mono">$0</strong></div>
        <div><span class="text-[var(--muted)]">θ/hr</span> <strong id="kpi-theta-hr" class="ml-1 font-mono">$0.00</strong></div>
        <div><span class="text-[var(--muted)]">Vega</span> <strong id="kpi-vega" class="ml-1 font-mono">$0.00</strong></div>
        <div class="flex items-center gap-1.5">
          <span class="text-[var(--muted)]">DD</span>
          <div class="w-16 h-2 rounded bg-slate-800 overflow-hidden"><div id="dd-bar" class="h-full bg-emerald-500" style="width:0%"></div></div>
          <span id="kpi-dd-txt" class="font-mono">0/2.5%</span>
        </div>
        <div><span class="text-[var(--muted)]">Streak</span> <strong id="kpi-streak" class="ml-1 font-mono">0/3</strong></div>
        <div><span class="text-[var(--muted)]">Slots</span> <strong id="kpi-slots" class="ml-1 font-mono">0/3</strong></div>
      </div>

      <!-- Global Cockpit Action Controls -->
      <div class="flex flex-wrap items-center gap-2">
        <button id="btn-sound" onclick="toggleSound()" class="px-2.5 py-1.5 rounded text-xs bg-slate-800 hover:bg-slate-700 border border-slate-700" title="Toggle audio chimes">Sound: ON</button>
        <button id="btn-pause" onclick="togglePauseScanner()" class="px-2.5 py-1.5 rounded text-xs bg-amber-500/20 hover:bg-amber-500/30 text-amber-300 border border-amber-500/30">Pause Scanner</button>
        <button id="btn-new-order" onclick="openOrderDrawer()" class="px-3 py-1.5 rounded text-xs font-semibold bg-blue-600 hover:bg-blue-500 text-white">+ New Manual Order</button>
        <button id="btn-flatten" onclick="confirmFlattenAll()" class="px-3 py-1.5 rounded text-xs font-semibold bg-red-600/90 hover:bg-red-500 text-white">Flatten All</button>
      </div>
    </div>

    <!-- 5-Tab Navigation Bar -->
    <div class="max-w-[1560px] mx-auto mt-2.5 flex items-center gap-1.5 overflow-x-auto whitespace-nowrap">
      <button class="tab-btn active px-3 py-1.5 rounded text-xs font-medium text-slate-300 hover:bg-slate-800" data-tab="cockpit" onclick="switchTab('cockpit')">1. Live Cockpit</button>
      <button class="tab-btn px-3 py-1.5 rounded text-xs font-medium text-slate-300 hover:bg-slate-800" data-tab="trades" onclick="switchTab('trades')">2. Trades &amp; Attribution</button>
      <button class="tab-btn px-3 py-1.5 rounded text-xs font-medium text-slate-300 hover:bg-slate-800" data-tab="analytics" onclick="switchTab('analytics')">3. Performance Analytics</button>
      <button class="tab-btn px-3 py-1.5 rounded text-xs font-medium text-slate-300 hover:bg-slate-800" data-tab="scanner" onclick="switchTab('scanner')">4. Scanner &amp; RiskGate Log</button>
      <button class="tab-btn px-3 py-1.5 rounded text-xs font-medium text-slate-300 hover:bg-slate-800" data-tab="replay" onclick="switchTab('replay')">5. Replay &amp; Strategy Lab</button>
    </div>
  </header>

  <main class="max-w-[1560px] mx-auto p-4 space-y-4">
    <!-- TAB 1: LIVE COCKPIT -->
    <section id="tab-cockpit" class="tab-pane space-y-4">
      <div class="grid grid-cols-1 xl:grid-cols-3 gap-4">
        <div class="xl:col-span-2 panel p-4 space-y-3">
          <div class="flex items-center justify-between">
            <h2 class="text-sm font-semibold">Active, Working &amp; Staged Positions</h2>
            <span id="active-count-lbl" class="text-xs text-[var(--muted)]">0 positions</span>
          </div>
          <div id="active-positions-list" class="space-y-2.5"></div>
        </div>

        <div class="space-y-4">
          <div class="panel p-4 space-y-2.5">
            <div class="flex items-center justify-between">
              <h2 class="text-sm font-semibold">Recent RiskGate Decisions</h2>
              <button onclick="switchTab('scanner')" class="text-xs text-blue-400 hover:underline">View all</button>
            </div>
            <div id="cockpit-decisions" class="space-y-2 max-h-64 overflow-y-auto"></div>
          </div>

          <div class="panel p-4 space-y-2.5">
            <div class="flex items-center justify-between">
              <h2 class="text-sm font-semibold">Live Alerts Feed</h2>
              <span class="text-xs text-[var(--muted)]">SSE Live</span>
            </div>
            <div id="cockpit-alerts" class="space-y-1.5 max-h-56 overflow-y-auto text-xs"></div>
          </div>
        </div>
      </div>
    </section>

    <!-- TAB 2: TRADES & ATTRIBUTION -->
    <section id="tab-trades" class="tab-pane hidden space-y-4">
      <div class="panel p-4 space-y-3">
        <div class="flex flex-wrap items-center justify-between gap-3">
          <h2 class="text-sm font-semibold">Trades Blotter — Click any trade for "Why Was This Taken?" Attribution</h2>
          <div class="flex flex-wrap items-center gap-2 text-xs">
            <select id="flt-origin" onchange="renderTradesTable()" class="bg-slate-900 border border-[var(--border)] rounded px-2 py-1">
              <option value="ALL">Origin: All</option>
              <option value="AUTO">AUTO Bot</option>
              <option value="MANUAL">MANUAL Cockpit</option>
            </select>
            <select id="flt-status" onchange="renderTradesTable()" class="bg-slate-900 border border-[var(--border)] rounded px-2 py-1">
              <option value="ALL">Status: All</option>
              <option value="OPEN">OPEN / WORKING</option>
              <option value="STAGED">STAGED</option>
              <option value="CLOSED">CLOSED</option>
            </select>
            <select id="flt-strategy" onchange="renderTradesTable()" class="bg-slate-900 border border-[var(--border)] rounded px-2 py-1">
              <option value="ALL">Strategy: All</option>
              <option value="LONG_CALL">LONG_CALL</option>
              <option value="LONG_PUT">LONG_PUT</option>
              <option value="BULL_CALL_DEBIT_SPREAD">BULL_CALL_DEBIT_SPREAD</option>
              <option value="BEAR_PUT_DEBIT_SPREAD">BEAR_PUT_DEBIT_SPREAD</option>
              <option value="BULL_PUT_CREDIT_SPREAD">BULL_PUT_CREDIT_SPREAD</option>
              <option value="BEAR_CALL_CREDIT_SPREAD">BEAR_CALL_CREDIT_SPREAD</option>
              <option value="IRON_CONDOR">IRON_CONDOR</option>
            </select>
            <input id="flt-ticker" oninput="renderTradesTable()" placeholder="Filter ticker (e.g. SPY)" class="bg-slate-900 border border-[var(--border)] rounded px-2 py-1 w-36" />
          </div>
        </div>
        <div class="overflow-x-auto">
          <table class="w-full text-left text-xs tabular">
            <thead class="border-b border-[var(--border)] text-[var(--muted)]">
              <tr>
                <th class="py-2 pr-3">Time (ET)</th>
                <th class="py-2 pr-3">Origin</th>
                <th class="py-2 pr-3">Ticker</th>
                <th class="py-2 pr-3">Setup</th>
                <th class="py-2 pr-3">Strategy</th>
                <th class="py-2 pr-3">News</th>
                <th class="py-2 pr-3 text-right">Qty</th>
                <th class="py-2 pr-3 text-right">Entry</th>
                <th class="py-2 pr-3 text-right">Exit / Mark</th>
                <th class="py-2 pr-3 text-right">Comm</th>
                <th class="py-2 pr-3 text-right">Net P&amp;L</th>
                <th class="py-2">Status / Exit</th>
              </tr>
            </thead>
            <tbody id="trades-tbody" class="divide-y divide-[var(--border)]"></tbody>
          </table>
        </div>
      </div>
    </section>

    <!-- TAB 3: PERFORMANCE ANALYTICS -->
    <section id="tab-analytics" class="tab-pane hidden space-y-4">
      <div class="panel p-4 flex flex-wrap items-center justify-between gap-3">
        <div class="flex items-center gap-2">
          <h2 class="text-sm font-semibold">5-Angle Performance Analytics</h2>
          <span class="text-xs text-[var(--muted)]">Net after commissions</span>
        </div>
        <div class="flex items-center gap-2 text-xs">
          <select id="ana-days" onchange="loadAnalytics()" class="bg-slate-900 border border-[var(--border)] rounded px-2 py-1">
            <option value="1">Today</option>
            <option value="7">Last 7D</option>
            <option value="30" selected>Last 30D</option>
            <option value="0">All History</option>
          </select>
          <select id="ana-origin" onchange="loadAnalytics()" class="bg-slate-900 border border-[var(--border)] rounded px-2 py-1">
            <option value="ALL">Combined (Auto + Manual)</option>
            <option value="AUTO">AUTO Bot Only</option>
            <option value="MANUAL">MANUAL Cockpit Only</option>
          </select>
        </div>
      </div>

      <div id="ana-kpi-grid" class="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-3"></div>

      <div class="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <div class="lg:col-span-2 panel p-4 space-y-2">
          <h3 class="text-xs font-semibold uppercase tracking-wider text-[var(--muted)]">Cumulative Net Equity &amp; Drawdown (USD)</h3>
          <canvas id="equity-canvas" height="220" class="w-full"></canvas>
        </div>
        <div class="panel p-4 space-y-3">
          <h3 class="text-xs font-semibold uppercase tracking-wider text-[var(--muted)]">News Catalyst Score Edge</h3>
          <div id="ana-catalyst-buckets" class="space-y-2"></div>
          <h3 class="text-xs font-semibold uppercase tracking-wider text-[var(--muted)] pt-2">Exit-Reason Attribution</h3>
          <div id="ana-exit-reasons" class="space-y-1.5 text-xs"></div>
        </div>
      </div>

      <div class="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div class="panel p-4 space-y-2">
          <h3 class="text-xs font-semibold uppercase tracking-wider text-[var(--muted)]">7-Strategy Performance Matrix</h3>
          <div id="ana-strategy-table" class="overflow-x-auto"></div>
        </div>
        <div class="panel p-4 space-y-2">
          <h3 class="text-xs font-semibold uppercase tracking-wider text-[var(--muted)]">Setup, Ticker &amp; Time-of-Day Breakdown</h3>
          <div id="ana-setup-ticker" class="space-y-3"></div>
        </div>
      </div>
    </section>

    <!-- TAB 4: SCANNER & RISKGATE LOG -->
    <section id="tab-scanner" class="tab-pane hidden space-y-4">
      <div class="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div class="panel p-4 space-y-3">
          <h2 class="text-sm font-semibold">Active 12-Ticker Dynamic Watchlist (1-Click Order Pre-Fill)</h2>
          <div id="watchlist-table" class="overflow-x-auto"></div>
        </div>
        <div class="panel p-4 space-y-3">
          <h2 class="text-sm font-semibold">RiskGate Decision Stream (Taken vs. Blocked)</h2>
          <div id="decisions-full-list" class="space-y-2 max-h-[600px] overflow-y-auto"></div>
        </div>
      </div>
    </section>

    <!-- TAB 5: REPLAY & STRATEGY LAB -->
    <section id="tab-replay" class="tab-pane hidden space-y-4">
      <div class="panel p-4 space-y-4">
        <div class="flex flex-wrap items-end gap-3">
          <div>
            <label class="block text-xs text-[var(--muted)] mb-1">Symbol</label>
            <input id="rpl-symbol" value="SPY" class="bg-slate-900 border border-[var(--border)] rounded px-2.5 py-1.5 text-xs w-24 uppercase" />
          </div>
          <div>
            <label class="block text-xs text-[var(--muted)] mb-1">Sessions (Days)</label>
            <input id="rpl-days" type="number" min="1" max="30" value="6" class="bg-slate-900 border border-[var(--border)] rounded px-2.5 py-1.5 text-xs w-20" />
          </div>
          <div>
            <label class="block text-xs text-[var(--muted)] mb-1">Long Stop %</label>
            <input id="rpl-stop" type="number" step="0.01" value="0.28" class="bg-slate-900 border border-[var(--border)] rounded px-2.5 py-1.5 text-xs w-24" />
          </div>
          <div>
            <label class="block text-xs text-[var(--muted)] mb-1">Trail Trigger %</label>
            <input id="rpl-trail" type="number" step="0.01" value="0.35" class="bg-slate-900 border border-[var(--border)] rounded px-2.5 py-1.5 text-xs w-24" />
          </div>
          <div>
            <label class="block text-xs text-[var(--muted)] mb-1">Theta Time-Stop (m)</label>
            <input id="rpl-theta" type="number" min="10" max="180" value="45" class="bg-slate-900 border border-[var(--border)] rounded px-2.5 py-1.5 text-xs w-24" />
          </div>
          <button onclick="runReplayLab()" class="px-4 py-1.5 rounded text-xs font-semibold bg-blue-600 hover:bg-blue-500 text-white">Run 5m Session Replay</button>
        </div>
        <div id="rpl-kpis" class="grid grid-cols-2 sm:grid-cols-5 gap-3"></div>
        <canvas id="replay-canvas" height="190" class="w-full"></canvas>
        <div id="rpl-trades" class="overflow-x-auto"></div>
      </div>
    </section>
  </main>

  <!-- SLIDE-OVER: WHY WAS THIS TRADE TAKEN? ATTRIBUTION DRAWER -->
  <div id="attr-drawer" class="fixed inset-0 z-40 hidden bg-black/60 backdrop-blur-sm flex justify-end">
    <div class="w-full max-w-2xl bg-[#0f172a] border-l border-[var(--border)] h-full overflow-y-auto p-5 space-y-4">
      <div class="flex items-center justify-between border-b border-[var(--border)] pb-3">
        <div>
          <h2 id="attr-title" class="text-base font-bold">Trade Attribution</h2>
          <p id="attr-subtitle" class="text-xs text-[var(--muted)]"></p>
        </div>
        <button onclick="closeAttrDrawer()" class="px-2.5 py-1 rounded text-xs bg-slate-800 hover:bg-slate-700">Close</button>
      </div>
      <div id="attr-body" class="space-y-4"></div>
    </div>
  </div>

  <!-- SLIDE-OVER: MANUAL DEFINED-RISK ORDER TICKET -->
  <div id="order-drawer" class="fixed inset-0 z-40 hidden bg-black/60 backdrop-blur-sm flex justify-end">
    <div class="w-full max-w-2xl bg-[#0f172a] border-l border-[var(--border)] h-full overflow-y-auto p-5 space-y-4">
      <div class="flex items-center justify-between border-b border-[var(--border)] pb-3">
        <div>
          <h2 class="text-base font-bold">Manual Defined-Risk Option Ticket</h2>
          <p class="text-xs text-[var(--muted)]">Unified RiskGate enforced ($250 / 1% cap, zero naked shorts)</p>
        </div>
        <button onclick="closeOrderDrawer()" class="px-2.5 py-1 rounded text-xs bg-slate-800 hover:bg-slate-700">Close</button>
      </div>

      <div class="grid grid-cols-2 sm:grid-cols-4 gap-2.5 text-xs">
        <div>
          <label class="block text-[var(--muted)] mb-1">Ticker</label>
          <div class="flex gap-1">
            <input id="ord-symbol" value="SPY" class="bg-slate-900 border border-[var(--border)] rounded px-2 py-1.5 w-full uppercase font-mono" />
            <button onclick="loadChainForOrder()" class="px-2 py-1.5 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700">Load</button>
          </div>
        </div>
        <div>
          <label class="block text-[var(--muted)] mb-1">Strategy</label>
          <select id="ord-strategy" onchange="onStrategyOrExpChange()" class="bg-slate-900 border border-[var(--border)] rounded px-2 py-1.5 w-full">
            <option value="LONG_CALL">Long Call</option>
            <option value="LONG_PUT">Long Put</option>
            <option value="BULL_CALL_DEBIT_SPREAD">Bull Call Debit Spread</option>
            <option value="BEAR_PUT_DEBIT_SPREAD">Bear Put Debit Spread</option>
            <option value="BULL_PUT_CREDIT_SPREAD">Bull Put Credit Spread (SPY/QQQ)</option>
            <option value="BEAR_CALL_CREDIT_SPREAD">Bear Call Credit Spread (SPY/QQQ)</option>
            <option value="IRON_CONDOR">Iron Condor (SPY/QQQ)</option>
          </select>
        </div>
        <div>
          <label class="block text-[var(--muted)] mb-1">Guarded Expiry</label>
          <select id="ord-expiry" onchange="onExpiryChange()" class="bg-slate-900 border border-[var(--border)] rounded px-2 py-1.5 w-full font-mono"></select>
        </div>
        <div>
          <label class="block text-[var(--muted)] mb-1">Order Type</label>
          <select id="ord-type" class="bg-slate-900 border border-[var(--border)] rounded px-2 py-1.5 w-full">
            <option value="LIMIT">Limit @ Mid</option>
            <option value="ADAPTIVE">IBKR Adaptive</option>
            <option value="MARKET">Market</option>
          </select>
        </div>
      </div>

      <div id="ord-spot-bar" class="subpanel px-3 py-2 flex flex-wrap justify-between gap-2 text-xs"></div>

      <!-- Dynamic Leg Selectors -->
      <div id="ord-legs-box" class="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-xs"></div>

      <div class="grid grid-cols-2 sm:grid-cols-3 gap-2.5 text-xs">
        <div>
          <label class="block text-[var(--muted)] mb-1">Stop Loss Override ($)</label>
          <input id="ord-stop" type="number" step="0.01" placeholder="Auto playbook" class="bg-slate-900 border border-[var(--border)] rounded px-2 py-1.5 w-full font-mono" />
        </div>
        <div>
          <label class="block text-[var(--muted)] mb-1">Take Profit Override ($)</label>
          <input id="ord-target" type="number" step="0.01" placeholder="Auto playbook" class="bg-slate-900 border border-[var(--border)] rounded px-2 py-1.5 w-full font-mono" />
        </div>
        <div class="flex items-end pb-1">
          <label class="flex items-center gap-2 cursor-pointer">
            <input id="ord-auto-exit" type="checkbox" checked class="accent-blue-500" />
            <span>Auto-Manage Trail &amp; 45m Theta Stop</span>
          </label>
        </div>
      </div>

      <div class="text-xs">
        <label class="block text-[var(--muted)] mb-1">Trade Thesis Note (Saved to Attribution Log)</label>
        <input id="ord-thesis" placeholder="Why are you taking this trade? (e.g., VWAP reclaim + news momentum)" class="bg-slate-900 border border-[var(--border)] rounded px-2.5 py-1.5 w-full" />
      </div>

      <!-- Payoff Curve + Greeks + RiskGate Preview -->
      <div class="subpanel p-3 space-y-2.5">
        <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
          <span class="font-semibold">Black-Scholes Payoff (Expiration vs. T+2h Intraday)</span>
          <div id="payoff-metrics" class="flex flex-wrap gap-3 font-mono text-xs"></div>
        </div>
        <canvas id="payoff-canvas" height="175" class="w-full"></canvas>
        <div id="ord-risk-banner" class="p-2.5 rounded text-xs"></div>
      </div>

      <div class="flex justify-end gap-2 pt-2">
        <button onclick="closeOrderDrawer()" class="px-3 py-2 rounded text-xs bg-slate-800 hover:bg-slate-700">Cancel</button>
        <button id="btn-preview-order" onclick="openConfirmModal()" class="px-4 py-2 rounded text-xs font-semibold bg-blue-600 hover:bg-blue-500 text-white">Preview &amp; Submit Order</button>
      </div>
    </div>
  </div>

  <!-- PRE-TRADE RISK PREVIEW & CONFIRM MODAL -->
  <div id="confirm-modal" class="fixed inset-0 z-50 hidden bg-black/75 flex items-center justify-center p-4">
    <div class="panel max-w-lg w-full p-5 space-y-3">
      <div class="flex items-center justify-between">
        <h3 id="modal-title" class="text-base font-bold">Pre-Trade Risk Preview</h3>
        <span id="modal-env-badge" class="px-2 py-0.5 rounded text-xs font-bold"></span>
      </div>
      <div id="modal-content" class="space-y-2 text-xs"></div>
      <div id="modal-live-guard" class="hidden p-2.5 rounded bg-red-500/15 border border-red-500/40 text-xs">
        <label class="flex items-center gap-2 cursor-pointer text-red-200 font-semibold">
          <input id="modal-live-check" type="checkbox" class="accent-red-500" />
          <span>I confirm this is a LIVE brokerage order and accept the defined max risk above.</span>
        </label>
      </div>
      <div class="flex justify-end gap-2 pt-2">
        <button onclick="closeConfirmModal()" class="px-3 py-1.5 rounded text-xs bg-slate-800 hover:bg-slate-700">Back</button>
        <button id="modal-confirm-btn" onclick="submitConfirmedManualOrder()" class="px-4 py-1.5 rounded text-xs font-semibold bg-emerald-600 hover:bg-emerald-500 text-white">Confirm &amp; Place Order</button>
      </div>
    </div>
  </div>

  <!-- TOAST STACK -->
  <div id="toast-stack" class="fixed bottom-4 right-4 z-50 space-y-2 max-w-sm"></div>

  <script>
    const BOOT = {boot_cfg};
    let STATE = {{ overview: null, analytics: null, chain: null, preview: null, soundOn: true, lastAlertId: 0 }};

    function fmtUsd(v) {{
      if (v === null || v === undefined) return '-';
      const n = Number(v);
      return (n < 0 ? '-$' : '$') + Math.abs(n).toLocaleString(undefined, {{minimumFractionDigits: 2, maximumFractionDigits: 2}});
    }}
    function pnlCls(v) {{ return Number(v) > 0 ? 'text-emerald-400' : (Number(v) < 0 ? 'text-red-400' : 'text-slate-300'); }}

    async function apiPost(url, body, _retried = false) {{
      const res = await fetch(url, {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json', 'X-CSRF-Token': BOOT.csrf_token }},
        body: JSON.stringify(body || {{}})
      }});
      if (res.status === 403 && !_retried) {{
        try {{
          const r = await fetch('/');
          if (r.ok) {{
            const m = (await r.text()).match(/"csrf_token":[ ]*"([0-9a-f]+)"/);
            if (m && m[1]) {{
              BOOT.csrf_token = m[1];
              return await apiPost(url, body, true);
            }}
          }}
        }} catch (_) {{}}
      }}
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Request failed');
      return data;
    }}

    function playChime(kind) {{
      if (!STATE.soundOn) return;
      try {{
        const ctx = new (window.AudioContext || window.webkitAudioContext)();
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = kind === 'alert' ? 'triangle' : 'sine';
        osc.frequency.value = kind === 'alert' ? 440 : 660;
        gain.gain.setValueAtTime(0.05, ctx.currentTime);
        gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.22);
        osc.connect(gain); gain.connect(ctx.destination);
        osc.start(); osc.stop(ctx.currentTime + 0.22);
      }} catch (e) {{}}
    }}

    function toggleSound() {{
      STATE.soundOn = !STATE.soundOn;
      document.getElementById('btn-sound').textContent = 'Sound: ' + (STATE.soundOn ? 'ON' : 'OFF');
    }}

    function showToast(title, msg, sev) {{
      const el = document.createElement('div');
      const border = sev === 'error' ? 'border-red-500/50' : (sev === 'success' ? 'border-emerald-500/50' : 'border-blue-500/50');
      el.className = `panel p-3 text-xs border ${{border}} shadow-lg`;
      el.innerHTML = `<div class="font-semibold">${{title}}</div><div class="text-[var(--muted)] mt-0.5">${{msg}}</div>`;
      const stack = document.getElementById('toast-stack');
      stack.appendChild(el);
      setTimeout(() => el.remove(), 5000);
    }}

    function switchTab(name) {{
      document.querySelectorAll('.tab-pane').forEach(p => p.classList.add('hidden'));
      document.getElementById('tab-' + name).classList.remove('hidden');
      document.querySelectorAll('.tab-btn').forEach(b => b.classList.toggle('active', b.dataset.tab === name));
      if (name === 'analytics') loadAnalytics();
    }}

    function applyOverview(ov) {{
      STATE.overview = ov;
      const acct = ov.account || {{}};
      const ds = ov.daily_stats || {{}};
      const pg = ov.portfolio_greeks || {{}};
      const totalPnl = Number(ds.realized_pnl_usd || 0) + Number(ds.unrealized_pnl_usd || 0);

      document.getElementById('badge-conn').textContent = ov.connected ? `Connected :${{ov.port || 'SIM'}}` : 'Disconnected';
      document.getElementById('badge-account').textContent = acct.account_id ? `${{acct.account_id}} • NetLiq ${{fmtUsd(acct.net_liq_usd)}}` : '';
      const netEl = document.getElementById('kpi-net-pnl');
      netEl.textContent = fmtUsd(totalPnl); netEl.className = 'ml-1 font-mono ' + pnlCls(totalPnl);
      const unrEl = document.getElementById('kpi-unrealized');
      unrEl.textContent = fmtUsd(ds.unrealized_pnl_usd || 0); unrEl.className = 'ml-1 font-mono ' + pnlCls(ds.unrealized_pnl_usd || 0);

      document.getElementById('kpi-spy-delta').textContent = '$' + Math.round(pg.spy_beta_weighted_delta_usd || 0).toLocaleString();
      document.getElementById('kpi-theta-hr').textContent = fmtUsd(pg.net_theta_per_hour_usd || 0);
      document.getElementById('kpi-vega').textContent = fmtUsd(pg.net_vega_usd || 0);

      const ddPct = acct.net_liq_usd > 0 ? Math.max(0, (-totalPnl / acct.net_liq_usd) * 100.0) : 0;
      const ddRatio = Math.min(100, (ddPct / BOOT.max_daily_loss_pct) * 100);
      document.getElementById('dd-bar').style.width = ddRatio.toFixed(0) + '%';
      document.getElementById('dd-bar').className = 'h-full ' + (ddRatio > 75 ? 'bg-red-500' : (ddRatio > 40 ? 'bg-amber-500' : 'bg-emerald-500'));
      document.getElementById('kpi-dd-txt').textContent = `${{ddPct.toFixed(2)}}/${{BOOT.max_daily_loss_pct}}%`;
      document.getElementById('kpi-streak').textContent = `${{ds.consecutive_losses || 0}}/3`;

      const active = (ov.positions || []).filter(p => ['OPEN','WORKING','PARTIAL','STAGED'].includes(p.status));
      document.getElementById('kpi-slots').textContent = `${{active.length}}/${{BOOT.max_open_positions}}`;

      const pauseBtn = document.getElementById('btn-pause');
      pauseBtn.textContent = ov.scanner_paused ? 'Resume Scanner' : 'Pause Scanner';
      pauseBtn.className = ov.scanner_paused
        ? 'px-2.5 py-1.5 rounded text-xs bg-emerald-500/20 text-emerald-300 border border-emerald-500/30'
        : 'px-2.5 py-1.5 rounded text-xs bg-amber-500/20 text-amber-300 border border-amber-500/30';

      renderCockpitActive(active);
      renderDecisions(ov.decisions || []);
      renderWatchlist(ov.watchlist || []);
      renderTradesTable();
      renderAlerts(ov.alerts || []);
    }}

    function renderCockpitActive(active) {{
      document.getElementById('active-count-lbl').textContent = `${{active.length}} active/staged`;
      const container = document.getElementById('active-positions-list');
      if (!active.length) {{
        container.innerHTML = '<div class="subpanel p-4 text-xs text-[var(--muted)]">No open, working, or staged positions. Click "+ New Manual Order" or start the scanner during market hours.</div>';
        return;
      }}
      container.innerHTML = active.map(p => {{
        const legStr = (p.legs || []).map(l => `${{l.action}} ${{l.strike}}${{l.right}}`).join(' / ');
        const mark = p.last_mark_price ?? Math.abs(p.entry_price);
        const stBadge = p.status === 'STAGED' ? 'bg-amber-500/20 text-amber-300' : (p.status === 'WORKING' ? 'bg-blue-500/20 text-blue-300' : 'bg-emerald-500/20 text-emerald-300');
        const origBadge = p.origin === 'MANUAL' ? 'bg-purple-500/20 text-purple-300' : 'bg-slate-700 text-slate-200';
        const actionBtns = p.status === 'STAGED'
          ? `<button onclick="posAction('${{p.position_id}}','approve_staged')" class="px-2 py-1 rounded bg-emerald-600 hover:bg-emerald-500 text-white">Approve</button>
             <button onclick="posAction('${{p.position_id}}','cancel_staged')" class="px-2 py-1 rounded bg-red-600/80 hover:bg-red-500 text-white">Reject</button>`
          : `<button onclick="posAction('${{p.position_id}}','close_market')" class="px-2 py-1 rounded bg-red-600/80 hover:bg-red-500 text-white">Close Mkt</button>
             <button onclick="posAction('${{p.position_id}}','close_mid')" class="px-2 py-1 rounded bg-slate-700 hover:bg-slate-600">Close Mid</button>
             ${{p.quantity >= 2 ? `<button onclick="posAction('${{p.position_id}}','scale_half')" class="px-2 py-1 rounded bg-blue-600/80 hover:bg-blue-500 text-white">Scale 50%</button>` : ''}}
             <button onclick="posAction('${{p.position_id}}','move_be')" class="px-2 py-1 rounded bg-slate-700 hover:bg-slate-600">Move B/E</button>
             <button onclick="promptEditStops('${{p.position_id}}', ${{p.stop_loss_price}}, ${{p.take_profit_price}})" class="px-2 py-1 rounded bg-slate-700 hover:bg-slate-600">Edit Stop/TP</button>
             ${{p.status === 'WORKING' ? `<button onclick="posAction('${{p.position_id}}','recenter_mid')" class="px-2 py-1 rounded bg-amber-600/80 text-white">Re-Center Mid</button>` : ''}}`;

        return `<div class="subpanel p-3 space-y-2">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex flex-wrap items-center gap-2">
              <strong class="text-sm font-bold">${{p.symbol}}</strong>
              <span class="px-1.5 py-0.5 rounded text-xs ${{stBadge}}">${{p.status}}</span>
              <span class="px-1.5 py-0.5 rounded text-xs ${{origBadge}}">${{p.origin}}</span>
              <span class="text-xs font-mono text-slate-300">${{p.strategy_type}} • ${{p.expiry}} (${{p.dte}} DTE) • x${{p.quantity}}</span>
            </div>
            <div class="text-xs font-mono tabular">
              Entry <strong>${{fmtUsd(p.entry_price)}}</strong> • Mark <strong>${{fmtUsd(mark)}}</strong> • Unrl <strong class="${{pnlCls(p.unrealized_pnl_usd)}}">${{fmtUsd(p.unrealized_pnl_usd)}}</strong>
            </div>
          </div>
          <div class="text-xs text-[var(--muted)] flex flex-wrap justify-between gap-2">
            <span>Legs: ${{legStr}} | Stop: $${{p.stop_loss_price.toFixed(2)}} | Target: $${{p.take_profit_price.toFixed(2)}} | MaxRisk: $${{p.max_loss_usd.toFixed(0)}}</span>
            <button onclick="openAttrDrawer('${{p.position_id}}')" class="text-blue-400 hover:underline">Why taken? →</button>
          </div>
          <div class="flex flex-wrap gap-1.5 text-xs pt-1">${{actionBtns}}</div>
        </div>`;
      }}).join('');
    }}

    function renderDecisions(decisions) {{
      const shortBox = document.getElementById('cockpit-decisions');
      const fullBox = document.getElementById('decisions-full-list');
      const html = decisions.map(d => {{
        const badge = d.approved ? 'bg-emerald-500/20 text-emerald-300' : 'bg-red-500/20 text-red-300';
        const lbl = d.approved ? `TAKEN x${{d.quantity}}` : 'BLOCKED';
        const why = d.approved ? d.rationale : (d.reasons || []).join(' | ');
        return `<div class="subpanel p-2.5 text-xs space-y-1">
          <div class="flex items-center justify-between gap-2">
            <div class="flex items-center gap-1.5">
              <strong>${{d.symbol}}</strong>
              <span class="px-1.5 py-0.5 rounded ${{badge}}">${{lbl}}</span>
              <span class="text-[var(--muted)]">${{d.strategy_type}}</span>
            </div>
            <button onclick="prefillOrderFromWatchlist('${{d.symbol}}','${{d.strategy_type}}')" class="text-blue-400 hover:underline">Load Ticket</button>
          </div>
          <div class="text-[var(--muted)]">${{why}}</div>
        </div>`;
      }}).join('') || '<div class="text-xs text-[var(--muted)]">No RiskGate decisions recorded yet.</div>';
      shortBox.innerHTML = decisions.slice(0, 6).map((_, i) => html.split('</div></div>')[i]).join('</div></div>') || html;
      shortBox.innerHTML = decisions.slice(0, 6).map(d => {{
        const badge = d.approved ? 'bg-emerald-500/20 text-emerald-300' : 'bg-red-500/20 text-red-300';
        return `<div class="subpanel p-2 text-xs"><div class="flex justify-between"><span><strong>${{d.symbol}}</strong> <span class="px-1 rounded ${{badge}}">${{d.approved ? 'TAKEN' : 'BLOCKED'}}</span></span><span class="text-[var(--muted)]">${{d.strategy_type}}</span></div><div class="text-[var(--muted)] truncate mt-0.5">${{d.approved ? d.rationale : (d.reasons||[])[0] || ''}}</div></div>`;
      }}).join('') || '<div class="text-xs text-[var(--muted)]">No decisions yet.</div>';
      fullBox.innerHTML = html;
    }}

    function renderWatchlist(rows) {{
      const box = document.getElementById('watchlist-table');
      if (!rows.length) {{ box.innerHTML = '<div class="text-xs text-[var(--muted)]">No watchlist snapshot yet.</div>'; return; }}
      box.innerHTML = `<table class="w-full text-xs text-left tabular">
        <thead class="border-b border-[var(--border)] text-[var(--muted)]">
          <tr><th class="py-1.5 pr-2">Ticker</th><th class="py-1.5 pr-2 text-right">Spot</th><th class="py-1.5 pr-2 text-right">Gap%</th><th class="py-1.5 pr-2 text-right">RVOL</th><th class="py-1.5 pr-2 text-right">Cat</th><th class="py-1.5 pr-2">Headline</th><th class="py-1.5"></th></tr>
        </thead>
        <tbody class="divide-y divide-[var(--border)]">${{rows.map(r => `<tr>
          <td class="py-1.5 pr-2 font-bold">${{r.symbol}}${{r.pinned ? ' ★' : ''}}</td>
          <td class="py-1.5 pr-2 text-right font-mono">$${{Number(r.last_price).toFixed(2)}}</td>
          <td class="py-1.5 pr-2 text-right font-mono ${{pnlCls(r.gap_pct)}}">${{Number(r.gap_pct).toFixed(2)}}%</td>
          <td class="py-1.5 pr-2 text-right font-mono">${{Number(r.rvol).toFixed(2)}}x</td>
          <td class="py-1.5 pr-2 text-right font-mono">${{Number(r.catalyst_score).toFixed(1)}}</td>
          <td class="py-1.5 pr-2 text-[var(--muted)] max-w-[220px] truncate">${{r.top_headline}}</td>
          <td class="py-1.5 text-right"><button onclick="prefillOrderFromWatchlist('${{r.symbol}}','LONG_CALL')" class="px-2 py-0.5 rounded bg-blue-600/80 hover:bg-blue-500 text-white">Load</button></td>
        </tr>`).join('')}}</tbody></table>`;
    }}

    function renderTradesTable() {{
      if (!STATE.overview) return;
      const orig = document.getElementById('flt-origin').value;
      const stat = document.getElementById('flt-status').value;
      const strat = document.getElementById('flt-strategy').value;
      const tkr = document.getElementById('flt-ticker').value.trim().toUpperCase();

      const rows = (STATE.overview.positions || []).filter(p => {{
        if (orig !== 'ALL' && p.origin !== orig) return false;
        if (stat === 'OPEN' && !['OPEN','WORKING','PARTIAL'].includes(p.status)) return false;
        if (stat === 'STAGED' && p.status !== 'STAGED') return false;
        if (stat === 'CLOSED' && p.status !== 'CLOSED') return false;
        if (strat !== 'ALL' && p.strategy_type !== strat) return false;
        if (tkr && !p.symbol.includes(tkr)) return false;
        return true;
      }});

      document.getElementById('trades-tbody').innerHTML = rows.map(p => {{
        const pnl = p.status === 'CLOSED' ? p.realized_pnl_usd : p.unrealized_pnl_usd;
        const exitPx = p.status === 'CLOSED' ? p.close_price : p.last_mark_price;
        const newsCell = p.catalyst_score > 0 ? `${{p.catalyst_score.toFixed(1)}} ${{p.catalyst_bias}}` : 'Tech Only';
        return `<tr class="hover:bg-slate-800/50 cursor-pointer" onclick="openAttrDrawer('${{p.position_id}}')">
          <td class="py-2 pr-3 font-mono">${{p.opened_at.slice(5, 16).replace('T',' ')}}</td>
          <td class="py-2 pr-3"><span class="px-1.5 py-0.5 rounded ${{p.origin==='MANUAL'?'bg-purple-500/20 text-purple-300':'bg-slate-800 text-slate-300'}}">${{p.origin}}</span></td>
          <td class="py-2 pr-3 font-bold">${{p.symbol}}</td>
          <td class="py-2 pr-3 text-[var(--muted)]">${{p.setup_type}}</td>
          <td class="py-2 pr-3 font-mono">${{p.strategy_type}}</td>
          <td class="py-2 pr-3">${{newsCell}}</td>
          <td class="py-2 pr-3 text-right font-mono">${{p.quantity}}</td>
          <td class="py-2 pr-3 text-right font-mono">${{fmtUsd(p.entry_price)}}</td>
          <td class="py-2 pr-3 text-right font-mono">${{fmtUsd(exitPx)}}</td>
          <td class="py-2 pr-3 text-right font-mono text-[var(--muted)]">${{fmtUsd(p.commission_usd)}}</td>
          <td class="py-2 pr-3 text-right font-mono font-semibold ${{pnlCls(pnl)}}">${{fmtUsd(pnl)}}</td>
          <td class="py-2 text-[var(--muted)]">${{p.status}}${{p.close_reason ? ' — ' + p.close_reason.slice(0, 32) : ''}}</td>
        </tr>`;
      }}).join('') || '<tr><td colspan="12" class="py-4 text-center text-[var(--muted)]">No matching trades.</td></tr>';
    }}

    function renderAlerts(alerts) {{
      const box = document.getElementById('cockpit-alerts');
      for (const a of alerts) {{
        if (a.alert_id > STATE.lastAlertId) {{
          if (STATE.lastAlertId > 0) {{
            showToast(a.title, a.message, a.severity);
            if (a.chime !== 'none') playChime(a.chime);
          }}
          STATE.lastAlertId = a.alert_id;
        }}
      }}
      box.innerHTML = [...alerts].reverse().slice(0, 12).map(a => `<div class="subpanel p-2"><span class="font-semibold">${{a.title}}</span> <span class="text-[var(--muted)]">${{a.message}}</span></div>`).join('') || '<div class="text-[var(--muted)]">No alerts yet.</div>';
    }}

    // --- ATTRIBUTION DRAWER & MINI 5M CANVAS CHART ---
    function openAttrDrawer(posId) {{
      const p = (STATE.overview.positions || []).find(x => x.position_id === posId);
      if (!p) return;
      document.getElementById('attr-title').textContent = `${{p.symbol}} • ${{p.strategy_type}} (${{p.origin}})`;
      document.getElementById('attr-subtitle').textContent = `${{p.position_id}} | Expiry ${{p.expiry}} (${{p.dte}} DTE) | Status: ${{p.status}}`;

      const pnl = p.status === 'CLOSED' ? p.realized_pnl_usd : p.unrealized_pnl_usd;
      const ind = p.indicators || {{}};
      const newsHtml = p.catalyst_headline
        ? `<div class="subpanel p-3 space-y-1.5 text-xs">
            <div class="flex justify-between"><strong>Triggering News Catalyst</strong><span class="font-mono">Score ${{p.catalyst_score.toFixed(1)}}/10 (${{p.catalyst_bias}})</span></div>
            <div>${{p.catalyst_headline}}</div>
            <div class="text-[var(--muted)]">Source: ${{p.catalyst_source || 'Feed'}} ${{p.catalyst_url ? `• <a class="text-blue-400 underline" href="${{p.catalyst_url}}" target="_blank">Read link</a>` : ''}}</div>
          </div>` : '';
      const thesisHtml = p.thesis_note
        ? `<div class="subpanel p-3 text-xs"><strong>Manual Thesis Note:</strong> <span class="text-slate-200">${{p.thesis_note}}</span></div>` : '';

      const tagsList = ['A+ Setup', 'News Aligned', 'Clean Pullback', 'Chased Entry', 'Early Exit', 'Theta Stop Saved Capital'];
      const curTags = new Set(p.review_tags || []);
      const tagsBtns = tagsList.map(t => `<button type="button" onclick="this.classList.toggle('bg-blue-600'); this.classList.toggle('text-white')" data-tag="${{t}}" class="rev-tag-btn px-2 py-1 rounded text-xs border border-[var(--border)] ${{curTags.has(t)?'bg-blue-600 text-white':'bg-slate-900 text-slate-300'}}">${{t}}</button>`).join('');

      document.getElementById('attr-body').innerHTML = `
        <div class="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs tabular">
          <div class="subpanel p-2.5"><div class="text-[var(--muted)]">Net P&amp;L</div><div class="text-sm font-bold font-mono ${{pnlCls(pnl)}}">${{fmtUsd(pnl)}}</div></div>
          <div class="subpanel p-2.5"><div class="text-[var(--muted)]">MAE / MFE</div><div class="text-sm font-bold font-mono">${{p.mae_pct}}% / +${{p.mfe_pct}}%</div></div>
          <div class="subpanel p-2.5"><div class="text-[var(--muted)]">IV Rank / IV-HV</div><div class="text-sm font-bold font-mono">${{p.iv_rank}}% / ${{p.iv_hv_ratio}}x</div></div>
          <div class="subpanel p-2.5"><div class="text-[var(--muted)]">Post-Exit 15m/30m</div><div class="text-sm font-bold font-mono">${{fmtUsd(p.post_exit_15m_price)}} / ${{fmtUsd(p.post_exit_30m_price)}}</div></div>
        </div>
        <div class="subpanel p-3 text-xs space-y-1">
          <div class="font-semibold">Why Strategy Selected</div>
          <div class="text-[var(--muted)]">${{p.rationale || p.setup_type}}</div>
          <div class="font-mono text-slate-300 pt-1">VWAP: $${{ind.vwap || '-'}} | EMA9/21: ${{ind.ema9 || '-'}}/${{ind.ema21 || '-'}} | ADX: ${{ind.adx14 || '-'}} | RSI: ${{ind.rsi14 || '-'}} | RVOL: ${{ind.rvol || '-'}}x</div>
        </div>
        ${{newsHtml}}
        ${{thesisHtml}}
        <div class="subpanel p-3 space-y-2">
          <div class="flex justify-between text-xs"><strong>Mini 5m Entry Chart (Price, VWAP &amp; ORB)</strong><span class="font-mono text-[var(--muted)]">Underlying Entry: $${{p.underlying_entry_price}}</span></div>
          <canvas id="attr-mini-chart" height="150" class="w-full"></canvas>
        </div>
        <div class="subpanel p-3 text-xs space-y-1">
          <strong>Option Legs &amp; Costs</strong>
          ${{(p.legs||[]).map(l => `<div class="font-mono">${{l.action}} ${{l.ratio}}x ${{l.symbol}} ${{l.expiry}} ${{l.strike}}${{l.right}} @ $${{l.mid}} (Δ ${{l.delta}})</div>`).join('')}}
          <div class="text-[var(--muted)] pt-1">Gross P&amp;L: ${{fmtUsd(p.gross_pnl_usd)}} | Commissions: ${{fmtUsd(p.commission_usd)}} | Exit Reason: ${{p.close_reason || 'Still Active'}}</div>
        </div>
        <div class="subpanel p-3 space-y-2 text-xs">
          <strong>Playbook / Mistake Review Tags</strong>
          <div class="flex flex-wrap gap-1.5">${{tagsBtns}}</div>
          <input id="rev-note-input" value="${{(p.review_note || '').replace(/"/g, '&quot;')}}" placeholder="Add post-trade lesson..." class="bg-slate-900 border border-[var(--border)] rounded px-2.5 py-1.5 w-full" />
          <button onclick="saveReviewTags('${{p.position_id}}')" class="px-3 py-1.5 rounded bg-blue-600 hover:bg-blue-500 text-white font-semibold">Save Review</button>
        </div>
      `;
      document.getElementById('attr-drawer').classList.remove('hidden');
      drawMiniEntryChart(p);
    }}
    function closeAttrDrawer() {{ document.getElementById('attr-drawer').classList.add('hidden'); }}

    async function saveReviewTags(posId) {{
      const tags = [...document.querySelectorAll('.rev-tag-btn.bg-blue-600')].map(b => b.dataset.tag);
      const note = document.getElementById('rev-note-input').value;
      await apiPost(`/api/positions/${{posId}}/action`, {{ action: 'tag_review', tags, review_note: note }});
      showToast('Review Saved', 'Attribution tags updated.', 'success');
      refreshOverview();
    }}

    function drawMiniEntryChart(p) {{
      const c = document.getElementById('attr-mini-chart');
      if (!c) return;
      const bars = p.entry_bars || [];
      const ctx = c.getContext('2d');
      c.width = c.parentElement.clientWidth - 24;
      const w = c.width, h = c.height;
      ctx.clearRect(0, 0, w, h);
      if (!bars.length) {{ ctx.fillStyle = '#94a3b8'; ctx.fillText('No 5m entry bars stored.', 12, 30); return; }}

      const lows = bars.map(b => b.l), highs = bars.map(b => b.h);
      const lo = Math.min(...lows) * 0.999, hi = Math.max(...highs) * 1.001;
      const span = Math.max(0.01, hi - lo);
      const yOf = val => h - 18 - ((val - lo) / span) * (h - 32);
      const stepX = (w - 30) / Math.max(1, bars.length - 1);

      // VWAP & ORB overlays
      const ind = p.indicators || {{}};
      if (ind.vwap) {{
        ctx.strokeStyle = '#f59e0b'; ctx.setLineDash([4, 4]); ctx.beginPath();
        ctx.moveTo(15, yOf(ind.vwap)); ctx.lineTo(w - 15, yOf(ind.vwap)); ctx.stroke(); ctx.setLineDash([]);
      }}
      if (ind.orb15_high || ind.orb5_high) {{
        const oh = ind.orb15_high || ind.orb5_high;
        ctx.strokeStyle = '#3b82f6'; ctx.setLineDash([2, 3]); ctx.beginPath();
        ctx.moveTo(15, yOf(oh)); ctx.lineTo(w - 15, yOf(oh)); ctx.stroke(); ctx.setLineDash([]);
      }}

      // Price close line
      ctx.strokeStyle = '#10b981'; ctx.lineWidth = 2; ctx.beginPath();
      bars.forEach((b, i) => {{
        const x = 15 + i * stepX, y = yOf(b.c);
        if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      }});
      ctx.stroke();

      // Entry dot at latest captured entry bar
      const ex = 15 + (bars.length - 1) * stepX;
      const ey = yOf(p.underlying_entry_price || bars[bars.length - 1].c);
      ctx.fillStyle = '#38bdf8'; ctx.beginPath(); ctx.arc(ex, ey, 4.5, 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = '#cbd5e1'; ctx.font = '11px monospace';
      ctx.fillText(`Entry $${{p.underlying_entry_price}}`, Math.max(15, ex - 85), Math.max(14, ey - 8));
    }}

    // --- MANUAL ORDER TICKET + PAYOFF CURVE + PREVIEW MODAL ---
    function openOrderDrawer() {{
      document.getElementById('order-drawer').classList.remove('hidden');
      loadChainForOrder();
    }}
    function closeOrderDrawer() {{ document.getElementById('order-drawer').classList.add('hidden'); }}
    function prefillOrderFromWatchlist(sym, strat) {{
      document.getElementById('ord-symbol').value = sym;
      if (strat) document.getElementById('ord-strategy').value = strat;
      openOrderDrawer();
    }}

    async function loadChainForOrder() {{
      const sym = document.getElementById('ord-symbol').value.trim().toUpperCase() || 'SPY';
      document.getElementById('ord-symbol').value = sym;
      const isIdx = ['SPY', 'QQQ'].includes(sym);
      // Lock Credit Spreads & Iron Condor if non-SPY/QQQ
      const stratSel = document.getElementById('ord-strategy');
      for (const opt of stratSel.options) {{
        if (['BULL_PUT_CREDIT_SPREAD','BEAR_CALL_CREDIT_SPREAD','IRON_CONDOR'].includes(opt.value)) {{
          opt.disabled = !isIdx;
        }}
      }}
      if (!isIdx && ['BULL_PUT_CREDIT_SPREAD','BEAR_CALL_CREDIT_SPREAD','IRON_CONDOR'].includes(stratSel.value)) {{
        stratSel.value = 'LONG_CALL';
      }}

      const res = await fetch('/api/chain?symbol=' + encodeURIComponent(sym));
      STATE.chain = await res.json();
      document.getElementById('ord-spot-bar').innerHTML = `<span><strong>${{sym}}</strong> Spot: <strong class="font-mono">$${{STATE.chain.spot}}</strong></span><span>IV: <strong>${{(STATE.chain.iv*100).toFixed(1)}}%</strong> | 52w IVR: <strong>${{STATE.chain.iv_rank}}%</strong></span>`;

      const expSel = document.getElementById('ord-expiry');
      expSel.innerHTML = (STATE.chain.expirations || []).map(e => `<option value="${{e.expiry}}">${{e.expiry}} (${{e.dte}} DTE)</option>`).join('');
      const preferredExp = STATE.chain.selected_expiry || ((STATE.chain.expirations || [])[0] || {{}}).expiry || '';
      if (preferredExp) expSel.value = preferredExp;
      onStrategyOrExpChange();
    }}

    async function onExpiryChange() {{
      const sym = document.getElementById('ord-symbol').value.trim().toUpperCase() || 'SPY';
      const exp = document.getElementById('ord-expiry').value;
      if (!exp) return;
      if (!(STATE.chain.chains && STATE.chain.chains[exp] && STATE.chain.chains[exp].length)) {{
        const res = await fetch('/api/chain?symbol=' + encodeURIComponent(sym) + '&expiry=' + encodeURIComponent(exp));
        const data = await res.json();
        if (data.error) {{
          document.getElementById('ord-risk-banner').className = 'p-2.5 rounded text-xs bg-amber-950/60 border border-amber-700/50 text-amber-200';
          document.getElementById('ord-risk-banner').textContent = data.error;
          return;
        }}
        STATE.chain.chains = {{...(STATE.chain.chains || {{}}), ...(data.chains || {{}})}};
        if (data.spot) STATE.chain.spot = data.spot;
      }}
      onStrategyOrExpChange();
    }}

    function onStrategyOrExpChange() {{
      if (!STATE.chain) return;
      const exp = document.getElementById('ord-expiry').value;
      const strat = document.getElementById('ord-strategy').value;
      const rows = (STATE.chain.chains || {{}})[exp] || [];
      const calls = rows.filter(r => r.right === 'C');
      const puts = rows.filter(r => r.right === 'P');
      const spot = STATE.chain.spot;
      const box = document.getElementById('ord-legs-box');

      const optHtml = (list, targetDelta) => {{
        let bestIdx = 0, bestDiff = 99;
        list.forEach((r, i) => {{ const d = Math.abs(Math.abs(r.delta) - targetDelta); if (d < bestDiff) {{ bestDiff = d; bestIdx = i; }} }});
        return list.map((r, i) => `<option value="${{r.con_id}}" ${{i===bestIdx?'selected':''}}>${{r.strike}}${{r.right}} | mid $${{r.mid.toFixed(2)}} | Δ ${{r.delta.toFixed(2)}}</option>`).join('');
      }};

      if (strat === 'LONG_CALL') {{
        box.innerHTML = `<div><label class="block text-[var(--muted)] mb-1">Long Call (~0.50Δ)</label><select id="leg-0" onchange="updatePayoffPreview()" class="leg-sel bg-slate-900 border border-[var(--border)] rounded px-2 py-1.5 w-full font-mono" data-action="BUY">${{optHtml(calls, 0.50)}}</select></div>`;
      }} else if (strat === 'LONG_PUT') {{
        box.innerHTML = `<div><label class="block text-[var(--muted)] mb-1">Long Put (~0.50Δ)</label><select id="leg-0" onchange="updatePayoffPreview()" class="leg-sel bg-slate-900 border border-[var(--border)] rounded px-2 py-1.5 w-full font-mono" data-action="BUY">${{optHtml(puts, 0.50)}}</select></div>`;
      }} else if (strat === 'BULL_CALL_DEBIT_SPREAD') {{
        box.innerHTML = `<div><label class="block text-[var(--muted)] mb-1">Buy Call (Long Leg)</label><select id="leg-0" onchange="updatePayoffPreview()" class="leg-sel bg-slate-900 border border-[var(--border)] rounded px-2 py-1.5 w-full font-mono" data-action="BUY">${{optHtml(calls, 0.50)}}</select></div>
                         <div><label class="block text-[var(--muted)] mb-1">Sell Call (Short Cap)</label><select id="leg-1" onchange="updatePayoffPreview()" class="leg-sel bg-slate-900 border border-[var(--border)] rounded px-2 py-1.5 w-full font-mono" data-action="SELL">${{optHtml(calls, 0.28)}}</select></div>`;
      }} else if (strat === 'BEAR_PUT_DEBIT_SPREAD') {{
        box.innerHTML = `<div><label class="block text-[var(--muted)] mb-1">Buy Put (Long Leg)</label><select id="leg-0" onchange="updatePayoffPreview()" class="leg-sel bg-slate-900 border border-[var(--border)] rounded px-2 py-1.5 w-full font-mono" data-action="BUY">${{optHtml(puts, 0.50)}}</select></div>
                         <div><label class="block text-[var(--muted)] mb-1">Sell Put (Short Cap)</label><select id="leg-1" onchange="updatePayoffPreview()" class="leg-sel bg-slate-900 border border-[var(--border)] rounded px-2 py-1.5 w-full font-mono" data-action="SELL">${{optHtml(puts, 0.28)}}</select></div>`;
      }} else if (strat === 'BULL_PUT_CREDIT_SPREAD') {{
        box.innerHTML = `<div><label class="block text-[var(--muted)] mb-1">Sell Put (~0.22Δ)</label><select id="leg-0" onchange="updatePayoffPreview()" class="leg-sel bg-slate-900 border border-[var(--border)] rounded px-2 py-1.5 w-full font-mono" data-action="SELL">${{optHtml(puts, 0.22)}}</select></div>
                         <div><label class="block text-[var(--muted)] mb-1">Buy Wing Put (~0.10Δ)</label><select id="leg-1" onchange="updatePayoffPreview()" class="leg-sel bg-slate-900 border border-[var(--border)] rounded px-2 py-1.5 w-full font-mono" data-action="BUY">${{optHtml(puts, 0.10)}}</select></div>`;
      }} else if (strat === 'BEAR_CALL_CREDIT_SPREAD') {{
        box.innerHTML = `<div><label class="block text-[var(--muted)] mb-1">Sell Call (~0.22Δ)</label><select id="leg-0" onchange="updatePayoffPreview()" class="leg-sel bg-slate-900 border border-[var(--border)] rounded px-2 py-1.5 w-full font-mono" data-action="SELL">${{optHtml(calls, 0.22)}}</select></div>
                         <div><label class="block text-[var(--muted)] mb-1">Buy Wing Call (~0.10Δ)</label><select id="leg-1" onchange="updatePayoffPreview()" class="leg-sel bg-slate-900 border border-[var(--border)] rounded px-2 py-1.5 w-full font-mono" data-action="BUY">${{optHtml(calls, 0.10)}}</select></div>`;
      }} else {{
        box.innerHTML = `<div><label class="block text-[var(--muted)] mb-1">Sell Put (~0.20Δ)</label><select id="leg-0" onchange="updatePayoffPreview()" class="leg-sel bg-slate-900 border border-[var(--border)] rounded px-2 py-1.5 w-full font-mono" data-action="SELL">${{optHtml(puts, 0.20)}}</select></div>
                         <div><label class="block text-[var(--muted)] mb-1">Buy Put Wing (~0.10Δ)</label><select id="leg-1" onchange="updatePayoffPreview()" class="leg-sel bg-slate-900 border border-[var(--border)] rounded px-2 py-1.5 w-full font-mono" data-action="BUY">${{optHtml(puts, 0.10)}}</select></div>
                         <div><label class="block text-[var(--muted)] mb-1">Sell Call (~0.20Δ)</label><select id="leg-2" onchange="updatePayoffPreview()" class="leg-sel bg-slate-900 border border-[var(--border)] rounded px-2 py-1.5 w-full font-mono" data-action="SELL">${{optHtml(calls, 0.20)}}</select></div>
                         <div><label class="block text-[var(--muted)] mb-1">Buy Call Wing (~0.10Δ)</label><select id="leg-3" onchange="updatePayoffPreview()" class="leg-sel bg-slate-900 border border-[var(--border)] rounded px-2 py-1.5 w-full font-mono" data-action="BUY">${{optHtml(calls, 0.10)}}</select></div>`;
      }}
      updatePayoffPreview();
    }}

    function collectOrderPayload() {{
      const exp = document.getElementById('ord-expiry').value;
      const rows = (STATE.chain.chains || {{}})[exp] || [];
      const byCon = Object.fromEntries(rows.map(r => [String(r.con_id), r]));
      const legs = [...document.querySelectorAll('.leg-sel')]
        .filter(s => Boolean(byCon[s.value]))
        .map(s => ({{
          ...byCon[s.value],
          action: s.dataset.action,
          ratio: 1,
        }}));
      return {{
        symbol: document.getElementById('ord-symbol').value.trim().toUpperCase(),
        spot: Number(STATE.chain.spot || 0),
        strategy_type: document.getElementById('ord-strategy').value,
        expiry: exp,
        order_type: document.getElementById('ord-type').value,
        stop_override: document.getElementById('ord-stop').value ? Number(document.getElementById('ord-stop').value) : null,
        target_override: document.getElementById('ord-target').value ? Number(document.getElementById('ord-target').value) : null,
        auto_manage_exits: document.getElementById('ord-auto-exit').checked,
        thesis_note: document.getElementById('ord-thesis').value.trim(),
        legs,
      }};
    }}

    async function updatePayoffPreview() {{
      try {{
        const payload = collectOrderPayload();
        if (!payload.legs.length) {{
          document.getElementById('payoff-metrics').innerHTML = '';
          const banner = document.getElementById('ord-risk-banner');
          banner.className = 'p-2.5 rounded text-xs bg-amber-950/60 border border-amber-700/50 text-amber-200';
          banner.textContent = 'No quoted contracts loaded for this expiry yet. Choose another expiry or reload chain.';
          return;
        }}
        const prev = await apiPost('/api/payoff-preview', payload);
        STATE.preview = prev;
        const p = prev.payoff || {{}};
        const d = prev.decision || {{}};
        document.getElementById('payoff-metrics').innerHTML = `
          <span>PoP: <strong>${{p.prob_of_profit_pct}}%</strong></span>
          <span>B/E: <strong>${{(p.breakevens||[]).map(x => '$' + x).join(', ') || '-'}}</strong></span>
          <span>±1σ: <strong>$${{p.expected_move_1sigma}}</strong></span>
          <span>θ/hr: <strong>${{fmtUsd(p.net_theta_per_hour_usd)}}</strong></span>
        `;
        const banner = document.getElementById('ord-risk-banner');
        if (d.approved) {{
          banner.className = 'p-2.5 rounded text-xs bg-emerald-500/15 border border-emerald-500/40 text-emerald-200';
          banner.innerHTML = `<strong>RiskGate APPROVED</strong> • Qty: <strong>${{d.quantity}}</strong> • Entry: <strong>${{fmtUsd(prev.plan.entry_limit_price)}}</strong> • Max Risk: <strong>${{fmtUsd(d.total_max_risk_usd)}}</strong> / $${{d.allowed_risk_usd}} cap`;
        }} else {{
          banner.className = 'p-2.5 rounded text-xs bg-red-500/15 border border-red-500/40 text-red-200';
          banner.innerHTML = `<strong>RiskGate BLOCKED</strong>: ${{(d.reasons||[]).join(' | ')}}`;
        }}
        document.getElementById('btn-preview-order').disabled = !d.approved;
        drawPayoffCanvas(p, STATE.chain.spot);
      }} catch (e) {{
        document.getElementById('ord-risk-banner').className = 'p-2.5 rounded text-xs bg-red-500/15 border border-red-500/40 text-red-200';
        document.getElementById('ord-risk-banner').textContent = e.message;
      }}
    }}

    function drawPayoffCanvas(payoff, spot) {{
      const c = document.getElementById('payoff-canvas');
      if (!c || !(payoff.prices || []).length) return;
      const ctx = c.getContext('2d');
      c.width = c.parentElement.clientWidth - 24;
      const w = c.width, h = c.height;
      ctx.clearRect(0, 0, w, h);

      const allY = [...payoff.expiration_pnl_usd, ...payoff.intraday_t2h_pnl_usd, 0];
      const loY = Math.min(...allY), hiY = Math.max(...allY);
      const spanY = Math.max(10, hiY - loY);
      const yOf = val => h - 22 - ((val - loY) / spanY) * (h - 36);
      const xOf = idx => 28 + (idx / (payoff.prices.length - 1)) * (w - 44);

      // Zero P&L line
      const zy = yOf(0);
      ctx.strokeStyle = '#475569'; ctx.setLineDash([4, 4]); ctx.beginPath(); ctx.moveTo(28, zy); ctx.lineTo(w - 16, zy); ctx.stroke(); ctx.setLineDash([]);

      // Spot vertical marker
      const sIdx = payoff.prices.findIndex(px => px >= spot);
      if (sIdx >= 0) {{
        const sx = xOf(sIdx);
        ctx.strokeStyle = '#64748b'; ctx.setLineDash([2, 3]); ctx.beginPath(); ctx.moveTo(sx, 10); ctx.lineTo(sx, h - 20); ctx.stroke(); ctx.setLineDash([]);
      }}

      // Expiration Curve
      ctx.strokeStyle = '#3b82f6'; ctx.lineWidth = 2; ctx.beginPath();
      payoff.expiration_pnl_usd.forEach((v, i) => {{ if (i===0) ctx.moveTo(xOf(i), yOf(v)); else ctx.lineTo(xOf(i), yOf(v)); }});
      ctx.stroke();

      // T+2h Intraday Curve
      ctx.strokeStyle = '#10b981'; ctx.lineWidth = 2; ctx.beginPath();
      payoff.intraday_t2h_pnl_usd.forEach((v, i) => {{ if (i===0) ctx.moveTo(xOf(i), yOf(v)); else ctx.lineTo(xOf(i), yOf(v)); }});
      ctx.stroke();

      ctx.fillStyle = '#94a3b8'; ctx.font = '11px monospace';
      ctx.fillText(`$${{payoff.prices[0]}}`, 28, h - 5);
      ctx.fillText(`Spot $${{spot}}`, Math.max(80, w/2 - 30), h - 5);
      ctx.fillText(`$${{payoff.prices[payoff.prices.length - 1]}}`, w - 65, h - 5);
      ctx.fillStyle = '#3b82f6'; ctx.fillText('— Expiry', 34, 14);
      ctx.fillStyle = '#10b981'; ctx.fillText('— T+2h', 105, 14);
    }}

    function openConfirmModal() {{
      if (!STATE.preview || !STATE.preview.decision.approved) return;
      const p = STATE.preview.plan, d = STATE.preview.decision;
      const badge = document.getElementById('modal-env-badge');
      badge.textContent = BOOT.demo_mode ? 'PAPER DEMO' : BOOT.execution_mode;
      badge.className = BOOT.is_live_mode ? 'px-2 py-0.5 rounded text-xs font-bold bg-red-600 text-white' : 'px-2 py-0.5 rounded text-xs font-bold bg-emerald-500/20 text-emerald-300';

      document.getElementById('modal-content').innerHTML = `
        <div class="subpanel p-3 space-y-1">
          <div><strong>${{p.symbol}} ${{p.strategy_type}}</strong> • ${{p.expiry}} (${{p.dte}} DTE) • Qty <strong>${{d.quantity}}</strong></div>
          <div class="font-mono">Limit: ${{fmtUsd(p.entry_limit_price)}} | Stop: ${{fmtUsd(p.stop_loss_price)}} | Target: ${{fmtUsd(p.take_profit_price)}}</div>
          <div class="font-mono text-emerald-300">Max Risk: ${{fmtUsd(d.total_max_risk_usd)}} | Max Profit: ${{fmtUsd(p.max_profit_per_contract_usd * d.quantity)}}</div>
          ${{p.legs.map(l => `<div class="font-mono text-[var(--muted)]">${{l.action}} ${{l.strike}}${{l.right}} (mid $${{l.mid}}, Δ ${{l.delta}})</div>`).join('')}}
        </div>`;
      document.getElementById('modal-live-guard').classList.toggle('hidden', !BOOT.is_live_mode);
      document.getElementById('modal-live-check').checked = false;
      document.getElementById('confirm-modal').classList.remove('hidden');
    }}
    function closeConfirmModal() {{ document.getElementById('confirm-modal').classList.add('hidden'); }}

    async function submitConfirmedManualOrder() {{
      if (BOOT.is_live_mode && !document.getElementById('modal-live-check').checked) {{
        showToast('Confirmation Required', 'Please check the LIVE order confirmation box.', 'warning');
        return;
      }}
      const payload = collectOrderPayload();
      payload.live_confirmed = !BOOT.is_live_mode || document.getElementById('modal-live-check').checked;
      try {{
        const res = await apiPost('/api/orders/manual', payload);
        closeConfirmModal();
        closeOrderDrawer();
        showToast('Order Submitted', `${{res.position.symbol}} ${{res.position.strategy_type}} x${{res.position.quantity}} (${{res.position.status}})`, 'success');
        playChime('chime');
        refreshOverview();
      }} catch (e) {{
        showToast('Order Rejected', e.message, 'error');
      }}
    }}

    // --- POSITION & SESSION ACTIONS ---
    async function posAction(posId, action, extra) {{
      try {{
        await apiPost(`/api/positions/${{posId}}/action`, {{ action, ...(extra || {{}}) }});
        showToast('Action Executed', `${{action}} on ${{posId}}`, 'success');
        refreshOverview();
      }} catch (e) {{
        showToast('Action Error', e.message, 'error');
      }}
    }}
    function promptEditStops(posId, curStop, curTp) {{
      const s = prompt('New Stop Loss Price ($):', String(curStop));
      if (s === null) return;
      const t = prompt('New Take Profit Price ($):', String(curTp));
      if (t === null) return;
      posAction(posId, 'edit_stops', {{ stop_loss_price: Number(s), take_profit_price: Number(t) }});
    }}
    async function togglePauseScanner() {{
      const res = await apiPost('/api/session/pause-scanner', {{}});
      showToast('Scanner Status', res.scanner_paused ? 'Auto-scanner paused (stops & 15:50 flatten stay active).' : 'Auto-scanner resumed.', 'info');
      refreshOverview();
    }}
    async function confirmFlattenAll() {{
      if (!confirm('EMERGENCY FLATTEN ALL: Cancel all open orders and market-close all active option positions?')) return;
      await apiPost('/api/session/flatten-all', {{ reason: 'Cockpit Emergency Flatten' }});
      showToast('Flatten All Triggered', 'All working orders cancelled and open positions closed.', 'warning');
      playChime('alert');
      refreshOverview();
    }}

    // --- ANALYTICS & REPLAY ---
    async function loadAnalytics() {{
      const days = document.getElementById('ana-days').value;
      const origin = document.getElementById('ana-origin').value;
      const res = await fetch(`/api/analytics?days=${{days}}&origin=${{origin}}`);
      const data = await res.json();
      STATE.analytics = data;
      const s = data.summary || {{}};
      document.getElementById('ana-kpi-grid').innerHTML = [
        ['Net P&L', fmtUsd(s.net_pnl_usd), pnlCls(s.net_pnl_usd)],
        ['Win Rate', `${{s.win_rate_pct}}% (${{s.wins}}W/${{s.losses}}L)`, ''],
        ['Profit Factor', s.profit_factor, ''],
        ['Expectancy', fmtUsd(s.expectancy_usd), pnlCls(s.expectancy_usd)],
        ['Commissions', fmtUsd(s.commissions_usd), 'text-[var(--muted)]'],
        ['Max DD', fmtUsd(s.max_drawdown_usd), 'text-red-400'],
        ['Avg MAE / MFE', `${{s.avg_mae_pct}}% / +${{s.avg_mfe_pct}}%`, 'font-mono'],
      ].map(([k, v, cls]) => `<div class="panel p-3"><div class="text-xs text-[var(--muted)]">${{k}}</div><div class="text-sm font-bold mt-0.5 tabular ${{cls}}">${{v}}</div></div>`).join('');

      drawEquityCanvas(data.equity_curve || [], 'equity-canvas');

      document.getElementById('ana-catalyst-buckets').innerHTML = (data.by_catalyst_bucket || []).map(b => `
        <div class="subpanel p-2.5 flex justify-between text-xs tabular">
          <span><strong>${{b.bucket}}</strong> (${{b.trades}} tr)</span>
          <span>WR ${{b.win_rate_pct}}% • <strong class="${{pnlCls(b.net_pnl)}}">${{fmtUsd(b.net_pnl)}}</strong></span>
        </div>`).join('');

      document.getElementById('ana-exit-reasons').innerHTML = (data.by_exit || []).map(e => `
        <div class="flex justify-between border-b border-[var(--border)] py-1 tabular">
          <span>${{e.key}} (${{e.trades}})</span>
          <span class="font-mono ${{pnlCls(e.net_pnl)}}">${{fmtUsd(e.net_pnl)}}</span>
        </div>`).join('') || '<div class="text-[var(--muted)]">No closed trades yet.</div>';

      const tbl = (rows) => `<table class="w-full text-xs text-left tabular">
        <thead class="border-b border-[var(--border)] text-[var(--muted)]"><tr><th class="py-1.5">Name</th><th class="text-right">Tr</th><th class="text-right">WR%</th><th class="text-right">PF</th><th class="text-right">Hold</th><th class="text-right">Net P&amp;L</th></tr></thead>
        <tbody class="divide-y divide-[var(--border)]">${{rows.map(r => `<tr><td class="py-1.5 font-mono">${{r.key}}</td><td class="text-right">${{r.trades}}</td><td class="text-right">${{r.win_rate_pct}}%</td><td class="text-right">${{r.profit_factor}}</td><td class="text-right">${{r.avg_hold_mins}}m</td><td class="text-right font-semibold ${{pnlCls(r.net_pnl)}}">${{fmtUsd(r.net_pnl)}}</td></tr>`).join('')}}</tbody></table>`;

      document.getElementById('ana-strategy-table').innerHTML = tbl(data.by_strategy || []);
      document.getElementById('ana-setup-ticker').innerHTML = `
        <div><div class="text-xs font-semibold text-[var(--muted)] mb-1">By Setup</div>${{tbl(data.by_setup || [])}}</div>
        <div><div class="text-xs font-semibold text-[var(--muted)] mb-1">By Ticker</div>${{tbl(data.by_ticker || [])}}</div>
        <div><div class="text-xs font-semibold text-[var(--muted)] mb-1">By Entry Hour (ET)</div>${{tbl(data.by_hour || [])}}</div>
      `;
    }}

    function drawEquityCanvas(curve, canvasId) {{
      const c = document.getElementById(canvasId);
      if (!c) return;
      const ctx = c.getContext('2d');
      c.width = c.parentElement.clientWidth - 24;
      const w = c.width, h = c.height;
      ctx.clearRect(0, 0, w, h);
      if (!curve.length) {{ ctx.fillStyle = '#94a3b8'; ctx.fillText('No closed trades in range.', 12, 30); return; }}

      const vals = [0, ...curve.map(pt => pt.equity_usd)];
      const lo = Math.min(...vals, 0), hi = Math.max(...vals, 10);
      const span = Math.max(10, hi - lo);
      const yOf = v => h - 20 - ((v - lo) / span) * (h - 34);
      const xOf = i => 24 + (i / Math.max(1, vals.length - 1)) * (w - 40);

      ctx.strokeStyle = '#334155'; ctx.setLineDash([4, 4]); ctx.beginPath(); ctx.moveTo(24, yOf(0)); ctx.lineTo(w - 16, yOf(0)); ctx.stroke(); ctx.setLineDash([]);
      ctx.strokeStyle = '#10b981'; ctx.lineWidth = 2.5; ctx.beginPath();
      vals.forEach((v, i) => {{ if (i===0) ctx.moveTo(xOf(i), yOf(v)); else ctx.lineTo(xOf(i), yOf(v)); }});
      ctx.stroke();

      vals.forEach((v, i) => {{
        if (i === 0) return;
        ctx.fillStyle = v >= vals[i-1] ? '#10b981' : '#ef4444';
        ctx.beginPath(); ctx.arc(xOf(i), yOf(v), 3.5, 0, Math.PI * 2); ctx.fill();
      }});
    }}

    async function runReplayLab() {{
      const res = await apiPost('/api/replay/run', {{
        symbol: document.getElementById('rpl-symbol').value.trim().toUpperCase() || 'SPY',
        days: Number(document.getElementById('rpl-days').value || 6),
        long_stop_loss_pct: Number(document.getElementById('rpl-stop').value || 0.28),
        long_trail_activation_pct: Number(document.getElementById('rpl-trail').value || 0.35),
        long_stagnant_minutes: Number(document.getElementById('rpl-theta').value || 45),
      }});
      document.getElementById('rpl-kpis').innerHTML = [
        ['Replay Trades', res.total_trades, ''],
        ['Win Rate', `${{res.win_rate_pct}}%`, ''],
        ['Net P&L', fmtUsd(res.net_pnl_usd), pnlCls(res.net_pnl_usd)],
        ['Profit Factor', res.profit_factor, ''],
        ['Max DD / Comm', `${{fmtUsd(res.max_drawdown_usd)}} / ${{fmtUsd(res.commissions_usd)}}`, ''],
      ].map(([k,v,cls]) => `<div class="subpanel p-2.5 text-xs"><div class="text-[var(--muted)]">${{k}}</div><div class="font-bold font-mono ${{cls}}">${{v}}</div></div>`).join('');
      drawEquityCanvas(res.equity_curve || [], 'replay-canvas');
      document.getElementById('rpl-trades').innerHTML = `<table class="w-full text-xs text-left tabular">
        <thead class="border-b border-[var(--border)] text-[var(--muted)]"><tr><th class="py-1.5">Date</th><th>Time</th><th>Setup</th><th>Strategy</th><th class="text-right">Qty</th><th class="text-right">Entry</th><th class="text-right">Exit</th><th class="text-right">Net P&amp;L</th><th>Exit Reason</th></tr></thead>
        <tbody class="divide-y divide-[var(--border)]">${{(res.trades||[]).map(t => `<tr><td class="py-1.5 font-mono">${{t.date}}</td><td class="font-mono">${{t.opened_at}}→${{t.closed_at}}</td><td>${{t.setup_type}}</td><td class="font-mono">${{t.strategy_type}}</td><td class="text-right">${{t.qty}}</td><td class="text-right font-mono">${{fmtUsd(t.entry_price)}}</td><td class="text-right font-mono">${{fmtUsd(t.exit_price)}}</td><td class="text-right font-mono ${{pnlCls(t.net_pnl_usd)}}">${{fmtUsd(t.net_pnl_usd)}}</td><td class="text-[var(--muted)]">${{t.reason}}</td></tr>`).join('')}}</tbody></table>`;
    }}

    async function refreshOverview() {{
      const res = await fetch('/api/overview');
      applyOverview(await res.json());
    }}

    function startSSE() {{
      const es = new EventSource('/api/stream');
      es.onmessage = (evt) => {{
        try {{ applyOverview(JSON.parse(evt.data)); }} catch (e) {{}}
      }};
      es.onerror = () => {{ document.getElementById('badge-conn').textContent = 'Reconnecting SSE...'; }};
    }}

    refreshOverview();
    startSSE();
  </script>
</body>
</html>"""


def render_standalone_artifact_html(
    journal: TradeJournal, cfg: TradingConfig, demo_mode: bool = True
) -> str:
    """Export a self-contained Antigravity side-pane HTML dashboard using generative_ui theme tokens."""
    all_pos = [serialize_position_for_ui(p) for p in journal.get_all_positions()]
    open_pos = journal.get_positions(statuses=("OPEN", "WORKING", "PARTIAL"))
    greeks = compute_portfolio_greeks(open_pos)
    stats = journal.get_daily_stats()
    analytics = journal.compute_analytics_summary(days=30, origin="ALL")
    watchlist = journal.get_latest_watchlist()
    decisions = journal.get_recent_decisions(limit=50)

    snapshot = {
        "generated_at": datetime.now(ET_TZ).strftime("%Y-%m-%d %H:%M %Z"),
        "mode": "DEMO SNAPSHOT" if demo_mode else cfg.mode.execution_mode.value.upper(),
        "daily_stats": {
            "realized_pnl_usd": stats.realized_pnl_usd,
            "unrealized_pnl_usd": stats.unrealized_pnl_usd,
            "consecutive_losses": stats.consecutive_losses,
        },
        "portfolio_greeks": {
            "spy_beta_weighted_delta_usd": greeks.spy_beta_weighted_delta_usd,
            "net_theta_per_hour_usd": greeks.net_theta_per_hour_usd,
            "net_vega_usd": greeks.net_vega_usd,
        },
        "positions": all_pos,
        "analytics": analytics,
        "watchlist": watchlist,
        "decisions": decisions,
    }
    snap_json = json.dumps(snapshot)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>IBKR Options Daytrader — Attribution Snapshot</title>
  <script src="https://www.gstatic.com/antigravity/web/dev/tailwindcss.min.js"></script>
</head>
<body class="bg-[var(--background)] text-[var(--foreground)] antialiased p-4 space-y-4">
  <div class="max-w-6xl mx-auto space-y-4">
    <div class="bg-[var(--card)] border border-[var(--border)] rounded-lg p-4 flex flex-wrap items-center justify-between gap-3">
      <div>
        <div class="flex items-center gap-2">
          <h1 class="text-base font-bold">IBKR Options Daytrader — Attribution Snapshot</h1>
          <span class="px-2 py-0.5 rounded text-xs font-semibold bg-[var(--primary)] text-[var(--primary-foreground)]">{snapshot["mode"]}</span>
        </div>
        <p class="text-xs text-[var(--muted-foreground)] mt-0.5">Generated {snapshot["generated_at"]} • Run <code class="font-mono">trader_cli.py dashboard --demo</code> for live manual order placement</p>
      </div>
      <div class="flex flex-wrap gap-4 text-xs tabular-nums">
        <div><span class="text-[var(--muted-foreground)]">30D Net P&amp;L</span> <strong id="snap-net" class="ml-1 font-mono"></strong></div>
        <div><span class="text-[var(--muted-foreground)]">Win Rate</span> <strong id="snap-wr" class="ml-1 font-mono"></strong></div>
        <div><span class="text-[var(--muted-foreground)]">Profit Factor</span> <strong id="snap-pf" class="ml-1 font-mono"></strong></div>
        <div><span class="text-[var(--muted-foreground)]">SPY $Δ</span> <strong class="ml-1 font-mono">${snapshot["portfolio_greeks"]["spy_beta_weighted_delta_usd"]:,.0f}</strong></div>
      </div>
    </div>

    <div class="flex items-center gap-2 overflow-x-auto whitespace-nowrap pb-1 text-xs">
      <button class="stab active px-3 py-1.5 rounded font-medium bg-[var(--primary)] text-[var(--primary-foreground)]" onclick="showPane('trades', this)">Trades &amp; Why Taken</button>
      <button class="stab px-3 py-1.5 rounded font-medium bg-[var(--card)] border border-[var(--border)]" onclick="showPane('analytics', this)">Strategy &amp; News Analytics</button>
      <button class="stab px-3 py-1.5 rounded font-medium bg-[var(--card)] border border-[var(--border)]" onclick="showPane('watchlist', this)">Watchlist &amp; RiskGate Log</button>
    </div>

    <section id="pane-trades" class="spane grid grid-cols-1 lg:grid-cols-5 gap-4">
      <div class="lg:col-span-3 bg-[var(--card)] border border-[var(--border)] rounded-lg p-3 overflow-x-auto">
        <div class="flex items-center justify-between mb-2">
          <h2 class="text-xs font-semibold uppercase tracking-wider text-[var(--muted-foreground)]">Trade Blotter (Click row to inspect)</h2>
          <select id="s-orig" onchange="renderBlotter()" class="text-xs bg-[var(--background)] border border-[var(--border)] rounded px-2 py-1">
            <option value="ALL">All Origins</option>
            <option value="AUTO">AUTO</option>
            <option value="MANUAL">MANUAL</option>
          </select>
        </div>
        <table class="w-full text-xs text-left tabular-nums">
          <thead class="border-b border-[var(--border)] text-[var(--muted-foreground)]">
            <tr><th class="py-1.5 pr-2">Ticker</th><th class="py-1.5 pr-2">Origin</th><th class="py-1.5 pr-2">Strategy</th><th class="py-1.5 pr-2">News</th><th class="py-1.5 pr-2 text-right">Net P&amp;L</th><th class="py-1.5">Status</th></tr>
          </thead>
          <tbody id="s-tbody" class="divide-y divide-[var(--border)]"></tbody>
        </table>
      </div>
      <div id="s-detail" class="lg:col-span-2 bg-[var(--card)] border border-[var(--border)] rounded-lg p-4 space-y-3 text-xs"></div>
    </section>

    <section id="pane-analytics" class="spane hidden space-y-4">
      <div class="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div class="bg-[var(--card)] border border-[var(--border)] rounded-lg p-4 space-y-2">
          <h2 class="text-xs font-semibold uppercase tracking-wider text-[var(--muted-foreground)]">Cumulative Equity Curve (USD)</h2>
          <canvas id="s-eq-canvas" height="190" class="w-full"></canvas>
        </div>
        <div class="bg-[var(--card)] border border-[var(--border)] rounded-lg p-4 space-y-2">
          <h2 class="text-xs font-semibold uppercase tracking-wider text-[var(--muted-foreground)]">News Catalyst Score Edge</h2>
          <div id="s-cat-buckets" class="space-y-2 text-xs"></div>
        </div>
      </div>
      <div class="bg-[var(--card)] border border-[var(--border)] rounded-lg p-4 space-y-2 overflow-x-auto">
        <h2 class="text-xs font-semibold uppercase tracking-wider text-[var(--muted-foreground)]">7-Strategy Performance Matrix</h2>
        <div id="s-strat-tbl"></div>
      </div>
    </section>

    <section id="pane-watchlist" class="spane hidden grid grid-cols-1 lg:grid-cols-2 gap-4">
      <div class="bg-[var(--card)] border border-[var(--border)] rounded-lg p-4 space-y-2 overflow-x-auto">
        <h2 class="text-xs font-semibold uppercase tracking-wider text-[var(--muted-foreground)]">Dynamic Watchlist Snapshot</h2>
        <div id="s-wl"></div>
      </div>
      <div class="bg-[var(--card)] border border-[var(--border)] rounded-lg p-4 space-y-2">
        <h2 class="text-xs font-semibold uppercase tracking-wider text-[var(--muted-foreground)]">RiskGate Taken vs. Blocked Log</h2>
        <div id="s-dec" class="space-y-2 text-xs"></div>
      </div>
    </section>
  </div>

  <script>
    const SNAP = {snap_json};
    let SELECTED = (SNAP.positions || [])[0] || null;

    function fmtUsd(v) {{ const n = Number(v || 0); return (n < 0 ? '-$' : '$') + Math.abs(n).toFixed(2); }}
    function showPane(id, btn) {{
      document.querySelectorAll('.spane').forEach(p => p.classList.add('hidden'));
      document.getElementById('pane-' + id).classList.remove('hidden');
      document.querySelectorAll('.stab').forEach(b => {{
        b.className = 'stab px-3 py-1.5 rounded font-medium bg-[var(--card)] border border-[var(--border)]';
      }});
      btn.className = 'stab active px-3 py-1.5 rounded font-medium bg-[var(--primary)] text-[var(--primary-foreground)]';
      drawAllCharts();
    }}

    function renderHeader() {{
      const s = SNAP.analytics.summary || {{}};
      document.getElementById('snap-net').textContent = fmtUsd(s.net_pnl_usd);
      document.getElementById('snap-wr').textContent = (s.win_rate_pct || 0) + '%';
      document.getElementById('snap-pf').textContent = s.profit_factor || 0;
    }}

    function renderBlotter() {{
      const orig = document.getElementById('s-orig').value;
      const rows = (SNAP.positions || []).filter(p => orig === 'ALL' || p.origin === orig);
      document.getElementById('s-tbody').innerHTML = rows.map(p => {{
        const pnl = p.status === 'CLOSED' ? p.realized_pnl_usd : p.unrealized_pnl_usd;
        return `<tr class="cursor-pointer hover:opacity-80" onclick="selectTrade('${{p.position_id}}')">
          <td class="py-1.5 pr-2 font-bold">${{p.symbol}}</td>
          <td class="py-1.5 pr-2">${{p.origin}}</td>
          <td class="py-1.5 pr-2 font-mono">${{p.strategy_type}}</td>
          <td class="py-1.5 pr-2">${{p.catalyst_score ? p.catalyst_score.toFixed(1) + ' ' + p.catalyst_bias : 'Tech'}}</td>
          <td class="py-1.5 pr-2 text-right font-mono">${{fmtUsd(pnl)}}</td>
          <td class="py-1.5">${{p.status}}</td>
        </tr>`;
      }}).join('');
      if (SELECTED) selectTrade(SELECTED.position_id);
    }}

    function selectTrade(id) {{
      const p = (SNAP.positions || []).find(x => x.position_id === id);
      if (!p) return;
      SELECTED = p;
      const ind = p.indicators || {{}};
      document.getElementById('s-detail').innerHTML = `
        <div class="flex justify-between items-center border-b border-[var(--border)] pb-2">
          <strong class="text-sm">${{p.symbol}} • ${{p.strategy_type}}</strong>
          <span>${{p.origin}} • ${{p.status}}</span>
        </div>
        <div><strong>Why Taken:</strong> <span class="text-[var(--muted-foreground)]">${{p.thesis_note || p.rationale}}</span></div>
        ${{p.catalyst_headline ? `<div><strong>News (${{p.catalyst_score}}/10):</strong> ${{p.catalyst_headline}}</div>` : ''}}
        <div class="font-mono text-[var(--muted-foreground)]">VWAP $${{ind.vwap || '-'}} | ADX ${{ind.adx14 || '-'}} | IVR ${{p.iv_rank}}% | MAE ${{p.mae_pct}}% / MFE +${{p.mfe_pct}}%</div>
        <canvas id="s-mini-canvas" height="130" class="w-full border border-[var(--border)] rounded"></canvas>
        <div class="text-[var(--muted-foreground)]">Exit: ${{p.close_reason || 'Active'}} | Comm: ${{fmtUsd(p.commission_usd)}}</div>
      `;
      drawMini();
    }}

    function drawMini() {{
      const c = document.getElementById('s-mini-canvas');
      if (!c || !SELECTED) return;
      const bars = SELECTED.entry_bars || [];
      const ctx = c.getContext('2d');
      c.width = c.parentElement.clientWidth - 28;
      const w = c.width, h = c.height;
      ctx.clearRect(0, 0, w, h);
      if (!bars.length) return;
      const style = getComputedStyle(document.documentElement);
      const colLine = style.getPropertyValue('--chart-1').trim() || '#10b981';
      const colVwap = style.getPropertyValue('--chart-3').trim() || '#f59e0b';
      const lo = Math.min(...bars.map(b => b.l)), hi = Math.max(...bars.map(b => b.h));
      const span = Math.max(0.01, hi - lo);
      const yOf = v => h - 14 - ((v - lo) / span) * (h - 28);
      const stepX = (w - 20) / Math.max(1, bars.length - 1);
      if ((SELECTED.indicators || {{}}).vwap) {{
        ctx.strokeStyle = colVwap; ctx.setLineDash([4, 4]); ctx.beginPath();
        ctx.moveTo(10, yOf(SELECTED.indicators.vwap)); ctx.lineTo(w - 10, yOf(SELECTED.indicators.vwap)); ctx.stroke(); ctx.setLineDash([]);
      }}
      ctx.strokeStyle = colLine; ctx.lineWidth = 2; ctx.beginPath();
      bars.forEach((b, i) => {{ const x = 10 + i * stepX, y = yOf(b.c); if (i===0) ctx.moveTo(x,y); else ctx.lineTo(x,y); }});
      ctx.stroke();
    }}

    function drawEquity() {{
      const c = document.getElementById('s-eq-canvas');
      if (!c) return;
      const curve = SNAP.analytics.equity_curve || [];
      const ctx = c.getContext('2d');
      c.width = c.parentElement.clientWidth - 28;
      const w = c.width, h = c.height;
      ctx.clearRect(0, 0, w, h);
      if (!curve.length) return;
      const style = getComputedStyle(document.documentElement);
      const col = style.getPropertyValue('--chart-1').trim() || '#10b981';
      const vals = [0, ...curve.map(x => x.equity_usd)];
      const lo = Math.min(...vals, 0), hi = Math.max(...vals, 10);
      const span = Math.max(10, hi - lo);
      const yOf = v => h - 16 - ((v - lo) / span) * (h - 30);
      const xOf = i => 18 + (i / Math.max(1, vals.length - 1)) * (w - 36);
      ctx.strokeStyle = col; ctx.lineWidth = 2.5; ctx.beginPath();
      vals.forEach((v, i) => {{ if (i===0) ctx.moveTo(xOf(i), yOf(v)); else ctx.lineTo(xOf(i), yOf(v)); }});
      ctx.stroke();
    }}

    function renderAnalytics() {{
      document.getElementById('s-cat-buckets').innerHTML = (SNAP.analytics.by_catalyst_bucket || []).map(b =>
        `<div class="flex justify-between border-b border-[var(--border)] py-1.5"><span><strong>${{b.bucket}}</strong> (${{b.trades}})</span><span class="font-mono">WR ${{b.win_rate_pct}}% • ${{fmtUsd(b.net_pnl)}}</span></div>`
      ).join('');
      document.getElementById('s-strat-tbl').innerHTML = `<table class="w-full text-xs text-left tabular-nums">
        <thead class="border-b border-[var(--border)] text-[var(--muted-foreground)]"><tr><th class="py-1.5">Strategy</th><th class="text-right">Trades</th><th class="text-right">Win%</th><th class="text-right">PF</th><th class="text-right">Net P&amp;L</th></tr></thead>
        <tbody class="divide-y divide-[var(--border)]">${{(SNAP.analytics.by_strategy || []).map(r => `<tr><td class="py-1.5 font-mono">${{r.key}}</td><td class="text-right">${{r.trades}}</td><td class="text-right">${{r.win_rate_pct}}%</td><td class="text-right">${{r.profit_factor}}</td><td class="text-right font-mono">${{fmtUsd(r.net_pnl)}}</td></tr>`).join('')}}</tbody></table>`;
      document.getElementById('s-wl').innerHTML = `<table class="w-full text-xs text-left tabular-nums">
        <thead class="border-b border-[var(--border)] text-[var(--muted-foreground)]"><tr><th class="py-1.5">Ticker</th><th class="text-right">Spot</th><th class="text-right">RVOL</th><th class="text-right">Cat</th><th>Headline</th></tr></thead>
        <tbody class="divide-y divide-[var(--border)]">${{(SNAP.watchlist || []).map(w => `<tr><td class="py-1.5 font-bold">${{w.symbol}}</td><td class="text-right font-mono">$${{Number(w.last_price).toFixed(2)}}</td><td class="text-right">${{Number(w.rvol).toFixed(2)}}x</td><td class="text-right">${{Number(w.catalyst_score).toFixed(1)}}</td><td class="text-[var(--muted-foreground)]">${{w.top_headline}}</td></tr>`).join('')}}</tbody></table>`;
      document.getElementById('s-dec').innerHTML = (SNAP.decisions || []).map(d =>
        `<div class="border-b border-[var(--border)] py-1.5"><strong>${{d.symbol}}</strong> [${{d.approved ? 'TAKEN' : 'BLOCKED'}}] ${{d.strategy_type}} — <span class="text-[var(--muted-foreground)]">${{d.approved ? d.rationale : (d.reasons||[]).join('; ')}}</span></div>`
      ).join('');
    }}

    function drawAllCharts() {{ drawMini(); drawEquity(); }}
    window.addEventListener('themechange', drawAllCharts);
    renderHeader(); renderBlotter(); renderAnalytics(); drawAllCharts();
  </script>
</body>
</html>"""
