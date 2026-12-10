"""Indigo/Cyan 4-Tab HTML5/Canvas UI for the Weekend Futures & 24/7 Crypto Lab (port 8766)."""

from __future__ import annotations

import json
from .config import WeekendConfig


def render_weekend_cockpit_html(csrf_token: str, cfg: WeekendConfig) -> str:
    cfg_json = json.dumps({
        "csrf": csrf_token,
        "port": cfg.cockpit.port,
        "bankroll": cfg.bankroll.virtual_bankroll_usd,
        "max_risk_usd": cfg.bankroll.max_risk_usd_per_trade,
        "max_dd_usd": cfg.bankroll.max_session_drawdown_usd,
    })

    return f"""<!DOCTYPE html>
<html lang="en" class="dark">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>Weekend Futures &amp; 24/7 Crypto Lab · Port {cfg.cockpit.port}</title>
<script src="https://cdn.tailwindcss.com"></script>
<script>
tailwind.config = {{
  darkMode: 'class',
  theme: {{
    extend: {{
      colors: {{
        slatebg: '#080d1a',
        panel: '#0f172a',
        panel2: '#131d35',
        accent: '#6366f1',
        cyanaccent: '#06b6d4'
      }}
    }}
  }}
}};
</script>
<style>
  body {{ background: radial-gradient(circle at top right, #141e38 0%, #070b15 55%, #050811 100%); color: #e2e8f0; font-family: ui-sans-serif, system-ui, -apple-system, sans-serif; }}
  .card {{ background: rgba(15, 23, 42, 0.88); border: 1px solid rgba(99, 102, 241, 0.22); border-radius: 0.75rem; backdrop-filter: blur(8px); }}
  .tab-btn.active {{ background: linear-gradient(90deg, rgba(99,102,241,0.28), rgba(6,182,212,0.22)); color: #fff; border-color: #22d3ee; }}
  .pill {{ font-size: 11px; padding: 2px 8px; border-radius: 9999px; font-weight: 600; }}
  ::-webkit-scrollbar {{ width: 6px; height: 6px; }}
  ::-webkit-scrollbar-thumb {{ background: #334155; border-radius: 9999px; }}
  canvas {{ image-rendering: auto; }}
</style>
</head>
<body class="min-h-screen text-xs">
<script>window.__WT_BOOT__ = {cfg_json};</script>

<!-- TOP STATUS HEADER -->
<header class="sticky top-0 z-30 border-b border-indigo-500/25 bg-slate-950/90 backdrop-blur px-4 py-2.5">
  <div class="max-w-[1600px] mx-auto flex flex-wrap items-center justify-between gap-2">
    <div class="flex items-center gap-3">
      <div class="h-8 w-8 rounded-lg bg-gradient-to-br from-indigo-500 to-cyan-400 flex items-center justify-center font-black text-slate-950 text-sm">WL</div>
      <div>
        <div class="flex items-center gap-2">
          <span class="font-bold text-sm text-white tracking-tight">Weekend Futures &amp; 24/7 Crypto Lab</span>
          <span id="badge-ibkr" onclick="reconnectIbkr()" title="Click to force IBKR reconnect" class="pill cursor-pointer bg-slate-800 text-slate-300 border border-slate-700 hover:border-cyan-400">Connecting...</span>
          <span id="badge-globex" class="pill bg-indigo-950 text-cyan-300 border border-cyan-500/30">GLOBEX --</span>
        </div>
        <div class="text-[11px] text-slate-400 flex items-center gap-3 mt-0.5">
          <span id="hdr-account">Account: --</span>
          <span>Epoch #<span id="hdr-epoch">1</span></span>
          <span>Free Margin: <b id="hdr-free" class="text-cyan-300">$10,000</b></span>
          <span>Max 1R: <b id="hdr-1r" class="text-indigo-300">$100</b></span>
        </div>
      </div>
    </div>

    <!-- WALLET & CONTROLS -->
    <div class="flex flex-wrap items-center gap-2">
      <div class="px-3 py-1.5 rounded-lg bg-slate-900 border border-indigo-500/30 flex items-center gap-4">
        <div>
          <div class="text-[10px] uppercase text-slate-400">Virtual Equity</div>
          <div id="hdr-equity" class="text-sm font-bold text-white">$10,000.00</div>
        </div>
        <div>
          <div class="text-[10px] uppercase text-slate-400">Session P&amp;L</div>
          <div id="hdr-sess-pnl" class="text-sm font-bold">$0.00</div>
        </div>
        <div>
          <div class="text-[10px] uppercase text-slate-400">Drawdown Guard</div>
          <div id="hdr-dd" class="text-[11px] font-semibold text-slate-300">$0 / $300</div>
        </div>
      </div>

      <button id="btn-autobot" onclick="toggleAutoBot()" class="px-3 py-1.5 rounded-lg font-semibold border border-indigo-500/40 bg-indigo-950/70 text-indigo-200 hover:bg-indigo-900/70">Auto-Bot: ON</button>
      <button onclick="resetWallet()" class="px-3 py-1.5 rounded-lg font-semibold border border-cyan-500/40 bg-cyan-950/50 text-cyan-200 hover:bg-cyan-900/60">Reset $10k Wallet</button>
      <button onclick="flattenAll()" class="px-3 py-1.5 rounded-lg font-bold border border-rose-500/50 bg-rose-950/80 text-rose-200 hover:bg-rose-900">FLATTEN ALL</button>
    </div>
  </div>

  <!-- RIBBON: ROLLOVER BANNER + LEAD-LAG STRIP + PRACTICE TAPE BAR -->
  <div class="max-w-[1600px] mx-auto mt-2 pt-2 border-t border-slate-800/80 flex flex-wrap items-center justify-between gap-2">
    <div id="lead-lag-strip" class="flex flex-wrap items-center gap-2 text-[11px]">
      <span class="text-slate-400 font-semibold uppercase tracking-wider">Lead-Lag:</span>
    </div>
    <div id="tape-bar" class="flex flex-wrap items-center gap-1.5 bg-slate-900/90 border border-slate-700/70 rounded-lg px-2.5 py-1">
      <button id="btn-force-tape" onclick="tapeAction('toggle_force_tape')" class="px-2 py-0.5 rounded text-[11px] font-semibold bg-slate-800 text-slate-300 border border-slate-600">Tape: Auto</button>
      <button onclick="tapeAction('play', 1)" class="px-2 py-0.5 rounded bg-emerald-900/70 text-emerald-200 hover:bg-emerald-800">Play 1x</button>
      <button onclick="tapeAction('play', 5)" class="px-2 py-0.5 rounded bg-emerald-900/70 text-emerald-200 hover:bg-emerald-800">5x</button>
      <button onclick="tapeAction('play', 15)" class="px-2 py-0.5 rounded bg-emerald-900/70 text-emerald-200 hover:bg-emerald-800">15x</button>
      <button onclick="tapeAction('pause')" class="px-2 py-0.5 rounded bg-slate-800 text-slate-200 hover:bg-slate-700">Pause</button>
      <button onclick="tapeAction('step')" class="px-2 py-0.5 rounded bg-indigo-900/80 text-indigo-200 hover:bg-indigo-800">Step +1 Bar</button>
      <button onclick="tapeAction('jump_signal')" class="px-2 py-0.5 rounded bg-cyan-900/80 text-cyan-200 hover:bg-cyan-800">Jump Signal</button>
      <button onclick="tapeAction('rewind')" class="px-2 py-0.5 rounded bg-slate-800 text-slate-300 hover:bg-slate-700">Rewind</button>
      <span id="tape-status" class="text-[11px] text-slate-400 ml-1">Bar --</span>
    </div>
  </div>
  <div id="rollover-banner" class="hidden max-w-[1600px] mx-auto mt-2 px-3 py-1.5 rounded-lg bg-amber-950/70 border border-amber-500/40 text-amber-200 text-[11px]"></div>
</header>

<!-- NAVIGATION TABS -->
<nav class="max-w-[1600px] mx-auto px-4 pt-3 flex flex-wrap gap-2">
  <button id="tab-btn-1" onclick="switchTab(1)" class="tab-btn active px-3.5 py-1.5 rounded-lg border border-slate-700 text-slate-300 font-semibold">1. Live Chart, Signal Anatomy &amp; DOM Ticket</button>
  <button id="tab-btn-2" onclick="switchTab(2)" class="tab-btn px-3.5 py-1.5 rounded-lg border border-slate-700 text-slate-300 font-semibold">2. Strategy Lab &amp; Live Sliders</button>
  <button id="tab-btn-3" onclick="switchTab(3)" class="tab-btn px-3.5 py-1.5 rounded-lg border border-slate-700 text-slate-300 font-semibold">3. Trades, Attribution &amp; Trade Coach</button>
  <button id="tab-btn-4" onclick="switchTab(4)" class="tab-btn px-3.5 py-1.5 rounded-lg border border-slate-700 text-slate-300 font-semibold">4. You vs. Auto-Bot &amp; Analytics</button>
</nav>

<main class="max-w-[1600px] mx-auto px-4 py-3 space-y-3">

<!-- ======================== TAB 1: LIVE LAB ======================== -->
<section id="tab-1" class="space-y-3">
  <div class="grid grid-cols-1 lg:grid-cols-12 gap-3">
    <!-- WATCHLIST -->
    <div class="lg:col-span-3 card p-3 flex flex-col max-h-[680px]">
      <div class="flex items-center justify-between mb-2">
        <h2 class="font-bold text-slate-100 uppercase tracking-wider text-[11px]">Watchlist · 6 Futures + 6 Crypto</h2>
        <span id="wl-count" class="text-[11px] text-cyan-300">12 live</span>
      </div>
      <div id="watchlist-body" class="space-y-1.5 overflow-y-auto pr-1"></div>
    </div>

    <!-- CENTER: INTERACTIVE CANDLE CHART + SIGNAL ANATOMY -->
    <div class="lg:col-span-6 space-y-3">
      <div class="card p-3">
        <div class="flex flex-wrap items-center justify-between gap-2 mb-2">
          <div>
            <div class="flex items-center gap-2">
              <span id="chart-symbol" class="text-base font-black text-white">MES</span>
              <span id="chart-contract" class="pill bg-slate-800 text-cyan-300 border border-slate-700">--</span>
              <span id="chart-price" class="text-base font-bold text-cyan-300">--</span>
              <span id="chart-venue-pill" class="pill bg-indigo-950 text-indigo-200 border border-indigo-500/40">--</span>
            </div>
            <div id="chart-legend" class="text-[11px] text-slate-400 mt-0.5 flex flex-wrap gap-3"></div>
          </div>
          <div class="flex items-center gap-1.5">
            <button onclick="setBarSize('1m')" id="tf-1m" class="px-2 py-1 rounded bg-slate-800 text-slate-300 text-[11px] font-semibold">1m</button>
            <button onclick="setBarSize('5m')" id="tf-5m" class="px-2 py-1 rounded bg-indigo-600 text-white text-[11px] font-semibold">5m</button>
            <span id="chart-hover" class="text-[11px] text-slate-300 ml-2 font-mono"></span>
          </div>
        </div>
        <canvas id="candle-canvas" class="w-full h-[340px] rounded-lg bg-slate-950/90 border border-slate-800 cursor-crosshair"></canvas>
      </div>

      <!-- SIGNAL ANATOMY CHECKLIST -->
      <div class="card p-3">
        <div class="flex items-center justify-between mb-2">
          <h3 class="font-bold text-slate-100 uppercase tracking-wider text-[11px]">Live Signal Anatomy (<span id="ana-sym">MES</span>)</h3>
          <span id="ana-mtf" class="pill bg-slate-800 text-slate-300">15m MTF: --</span>
        </div>
        <div id="signal-anatomy-grid" class="grid grid-cols-1 md:grid-cols-3 gap-2"></div>
      </div>
    </div>

    <!-- RIGHT: FAST DOM BRACKET TICKET + CONTRACT SPECS -->
    <div class="lg:col-span-3 space-y-3">
      <div class="card p-3 space-y-2.5">
        <div class="flex items-center justify-between">
          <h3 class="font-bold text-white uppercase tracking-wider text-[11px]">Fast DOM Bracket Ticket</h3>
          <span id="tk-venue" class="text-[10px] text-cyan-300 font-semibold">--</span>
        </div>

        <div class="grid grid-cols-2 gap-1.5">
          <button id="side-long" onclick="setSide('LONG')" class="py-2 rounded-lg font-bold bg-emerald-600 text-white">BUY LONG</button>
          <button id="side-short" onclick="setSide('SHORT')" class="py-2 rounded-lg font-bold bg-slate-800 text-slate-300 border border-slate-700">SELL SHORT</button>
        </div>

        <div id="tk-short-futures-hint" class="hidden p-2 rounded bg-indigo-950/80 border border-indigo-500/40 text-[11px] text-indigo-200 flex items-center justify-between gap-2">
          <span>Want IBKR Paper futures short instead of local crypto sim?</span>
          <button onclick="switchShortToMicroFuture()" class="px-2 py-1 rounded bg-indigo-600 text-white font-semibold shrink-0">Use <span id="tk-micro-alt">MBT</span></button>
        </div>

        <div class="grid grid-cols-2 gap-2">
          <div>
            <label class="text-[10px] text-slate-400">Order Type</label>
            <select id="tk-otype" onchange="refreshPreview()" class="w-full mt-0.5 px-2 py-1.5 rounded bg-slate-900 border border-slate-700 text-slate-100">
              <option value="MARKET">MARKET</option>
              <option value="LIMIT">LIMIT</option>
            </select>
          </div>
          <div>
            <label class="text-[10px] text-slate-400">Limit Price (opt)</label>
            <input id="tk-limit" type="number" step="any" oninput="refreshPreview()" placeholder="Auto Ask/Bid" class="w-full mt-0.5 px-2 py-1.5 rounded bg-slate-900 border border-slate-700 text-slate-100" />
          </div>
        </div>

        <div class="grid grid-cols-3 gap-1.5">
          <div>
            <label class="text-[10px] text-slate-400">Stop Mode</label>
            <select id="tk-smode" onchange="refreshPreview()" class="w-full mt-0.5 px-1.5 py-1.5 rounded bg-slate-900 border border-slate-700 text-slate-100">
              <option value="ATR">ATR</option>
              <option value="TICKS">TICKS</option>
              <option value="PCT">%</option>
              <option value="PRICE">PRICE</option>
            </select>
          </div>
          <div>
            <label class="text-[10px] text-slate-400">Stop Val</label>
            <input id="tk-sval" type="number" step="any" value="1.2" oninput="refreshPreview()" class="w-full mt-0.5 px-2 py-1.5 rounded bg-slate-900 border border-slate-700 text-slate-100" />
          </div>
          <div>
            <label class="text-[10px] text-slate-400">Target R</label>
            <div class="flex gap-1 mt-0.5">
              <input id="tk-tr" type="number" step="0.5" value="2.0" oninput="refreshPreview()" class="w-full px-1.5 py-1.5 rounded bg-slate-900 border border-slate-700 text-slate-100" />
            </div>
          </div>
        </div>

        <div class="flex gap-1">
          <button onclick="setTargetR(1.5)" class="flex-1 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-200">1.5R</button>
          <button onclick="setTargetR(2.0)" class="flex-1 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-200">2R</button>
          <button onclick="setTargetR(3.0)" class="flex-1 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-200">3R</button>
        </div>

        <div id="tk-crypto-opts" class="grid grid-cols-2 gap-2">
          <div>
            <label class="text-[10px] text-slate-400">Leverage (Crypto Sim)</label>
            <select id="tk-lev" onchange="refreshPreview()" class="w-full mt-0.5 px-2 py-1.5 rounded bg-slate-900 border border-slate-700 text-slate-100">
              <option value="1">1x (Spot / PAXOS)</option>
              <option value="2">2x (Local Sim)</option>
              <option value="3">3x (Local Sim)</option>
            </select>
          </div>
          <div class="flex items-end pb-1">
            <label class="flex items-center gap-1.5 cursor-pointer text-slate-300">
              <input id="tk-maker" type="checkbox" onchange="refreshPreview()" class="rounded bg-slate-900 border-slate-700" />
              <span>Maker Fee (0.12%)</span>
            </label>
          </div>
        </div>

        <div>
          <label class="text-[10px] text-slate-400">Qty (blank = auto risk-sized for $100 1R)</label>
          <input id="tk-qty" type="number" step="any" oninput="refreshPreview()" placeholder="Auto-sized" class="w-full mt-0.5 px-2 py-1.5 rounded bg-slate-900 border border-slate-700 text-slate-100" />
        </div>

        <div>
          <label class="text-[10px] text-slate-400">Thesis Note</label>
          <input id="tk-note" type="text" placeholder="Why am I taking this trade?" class="w-full mt-0.5 px-2 py-1.5 rounded bg-slate-900 border border-slate-700 text-slate-100" />
        </div>

        <!-- PREVIEW EXPOSURE / LIQUIDATION / FEE DRAG -->
        <div id="tk-preview" class="p-2.5 rounded-lg bg-slate-950/90 border border-slate-800 space-y-1 text-[11px]"></div>

        <button onclick="submitOrder()" class="w-full py-2.5 rounded-lg font-black text-white bg-gradient-to-r from-indigo-600 to-cyan-600 hover:from-indigo-500 hover:to-cyan-500 shadow-lg shadow-indigo-500/20">SUBMIT PAPER BRACKET</button>
        <div id="tk-msg" class="text-[11px] min-h-[16px]"></div>
      </div>

      <!-- CONTRACT SPECS & IMBALANCE -->
      <div class="card p-3 space-y-1.5">
        <div class="flex items-center justify-between">
          <h3 class="font-bold text-slate-100 uppercase tracking-wider text-[11px]">Contract Specs &amp; Book Pressure</h3>
          <span id="spec-desc" class="text-[10px] text-slate-400">--</span>
        </div>
        <div id="spec-body" class="grid grid-cols-2 gap-1.5 text-[11px]"></div>
        <div class="pt-1">
          <div class="flex justify-between text-[10px] text-slate-400 mb-0.5">
            <span>Ask Pressure</span>
            <span id="imb-label">Book Imbalance: 0%</span>
            <span>Bid Pressure</span>
          </div>
          <div class="h-2 rounded-full bg-slate-800 overflow-hidden relative">
            <div id="imb-bar" class="h-full bg-cyan-400 transition-all" style="width:50%"></div>
          </div>
        </div>
      </div>
    </div>
  </div>

  <!-- ACTIVE POSITIONS -->
  <div class="card p-3">
    <div class="flex items-center justify-between mb-2">
      <h3 class="font-bold text-slate-100 uppercase tracking-wider text-[11px]">Open &amp; Working Positions</h3>
      <span id="open-count" class="text-[11px] text-slate-400">0/3 slots used</span>
    </div>
    <div class="overflow-x-auto">
      <table class="w-full text-left border-collapse">
        <thead>
          <tr class="text-[10px] uppercase text-slate-400 border-b border-slate-800">
            <th class="py-1.5 pr-2">Symbol</th>
            <th class="py-1.5 pr-2">Origin / Venue</th>
            <th class="py-1.5 pr-2">Side · Qty</th>
            <th class="py-1.5 pr-2">Entry / Mark</th>
            <th class="py-1.5 pr-2">Stop / Target</th>
            <th class="py-1.5 pr-2">Unrealized / Fees</th>
            <th class="py-1.5 pr-2">MAE / MFE</th>
            <th class="py-1.5">Pro Controls</th>
          </tr>
        </thead>
        <tbody id="open-positions-body"></tbody>
      </table>
    </div>
  </div>
</section>

<!-- ======================== TAB 2: STRATEGY LAB ======================== -->
<section id="tab-2" class="hidden space-y-3">
  <div class="grid grid-cols-1 lg:grid-cols-12 gap-3">
    <div class="lg:col-span-5 card p-4 space-y-4">
      <div class="flex items-center justify-between">
        <h2 class="font-bold text-sm text-white">3 Setups &amp; 15m MTF Filter</h2>
        <div class="flex items-center gap-3">
          <label class="flex items-center gap-1.5 text-slate-200 cursor-pointer">
            <input id="st-mtf" type="checkbox" onchange="pushStrategySettings()" />
            <span class="font-semibold">15m MTF Filter</span>
          </label>
          <select id="st-barsize" onchange="pushStrategySettings()" class="px-2 py-1 rounded bg-slate-900 border border-slate-700 text-slate-100">
            <option value="5m">5m bars</option>
            <option value="1m">1m bars</option>
          </select>
        </div>
      </div>

      <div class="space-y-2">
        <div class="p-2.5 rounded-lg bg-slate-900/90 border border-slate-800 flex items-center justify-between">
          <div>
            <div class="font-bold text-slate-100">1. Volatility / Donchian Squeeze Breakout</div>
            <div class="text-[11px] text-slate-400">20-bar breakout + Keltner/BB squeeze + RVOL expansion</div>
          </div>
          <select id="mode-squeeze" onchange="pushStrategySettings()" class="px-2 py-1 rounded bg-slate-950 border border-slate-700 text-cyan-300 font-semibold">
            <option value="AUTO">AUTO</option>
            <option value="SIGNAL_ONLY">SIGNAL ONLY</option>
            <option value="OFF">OFF</option>
          </select>
        </div>
        <div class="p-2.5 rounded-lg bg-slate-900/90 border border-slate-800 flex items-center justify-between">
          <div>
            <div class="font-bold text-slate-100">2. Trend Pullback to VWAP / 9-21 EMA</div>
            <div class="text-[11px] text-slate-400">ADX trend confirmation + pullback within ATR tolerance</div>
          </div>
          <select id="mode-pullback" onchange="pushStrategySettings()" class="px-2 py-1 rounded bg-slate-950 border border-slate-700 text-cyan-300 font-semibold">
            <option value="AUTO">AUTO</option>
            <option value="SIGNAL_ONLY">SIGNAL ONLY</option>
            <option value="OFF">OFF</option>
          </select>
        </div>
        <div class="p-2.5 rounded-lg bg-slate-900/90 border border-slate-800 flex items-center justify-between">
          <div>
            <div class="font-bold text-slate-100">3. Range RSI / Bollinger 2σ Scalp</div>
            <div class="text-[11px] text-slate-400">Low ADX chop + RSI extreme at 2σ Bollinger/VWAP band</div>
          </div>
          <select id="mode-range" onchange="pushStrategySettings()" class="px-2 py-1 rounded bg-slate-950 border border-slate-700 text-cyan-300 font-semibold">
            <option value="AUTO">AUTO</option>
            <option value="SIGNAL_ONLY">SIGNAL ONLY</option>
            <option value="OFF">OFF</option>
          </select>
        </div>
      </div>

      <div class="grid grid-cols-2 gap-3 pt-2 border-t border-slate-800" id="strategy-sliders"></div>
    </div>

    <div class="lg:col-span-7 card p-4">
      <h2 class="font-bold text-sm text-white mb-2">Live Signal &amp; RiskGate Decision Feed</h2>
      <div class="overflow-y-auto max-h-[540px]">
        <table class="w-full text-left">
          <thead>
            <tr class="text-[10px] uppercase text-slate-400 border-b border-slate-800">
              <th class="py-1.5 pr-2">Time</th>
              <th class="py-1.5 pr-2">Symbol</th>
              <th class="py-1.5 pr-2">Origin / Setup</th>
              <th class="py-1.5 pr-2">Status</th>
              <th class="py-1.5">Reasons / Notes</th>
            </tr>
          </thead>
          <tbody id="decision-log-body"></tbody>
        </table>
      </div>
    </div>
  </div>
</section>

<!-- ======================== TAB 3: TRADES & COACH ======================== -->
<section id="tab-3" class="hidden space-y-3">
  <div class="grid grid-cols-1 lg:grid-cols-12 gap-3">
    <div class="lg:col-span-7 card p-4">
      <div class="flex items-center justify-between mb-2">
        <h2 class="font-bold text-sm text-white">Closed Trades &amp; Attribution Blotter</h2>
        <select id="blotter-filter" onchange="renderBlotter()" class="px-2 py-1 rounded bg-slate-900 border border-slate-700 text-slate-200">
          <option value="ALL">All Origins</option>
          <option value="MANUAL">You (Manual)</option>
          <option value="AUTO">Auto-Bot</option>
        </select>
      </div>
      <div class="overflow-y-auto max-h-[560px]">
        <table class="w-full text-left">
          <thead>
            <tr class="text-[10px] uppercase text-slate-400 border-b border-slate-800">
              <th class="py-1.5 pr-2">Closed</th>
              <th class="py-1.5 pr-2">Sym · Side</th>
              <th class="py-1.5 pr-2">Origin / Setup</th>
              <th class="py-1.5 pr-2">Net P&amp;L</th>
              <th class="py-1.5 pr-2">R · MAE/MFE</th>
              <th class="py-1.5 pr-2">Coach</th>
              <th class="py-1.5">Reason</th>
            </tr>
          </thead>
          <tbody id="closed-trades-body"></tbody>
        </table>
      </div>
    </div>

    <div class="lg:col-span-5 card p-4 space-y-3" id="coach-drawer">
      <h2 class="font-bold text-sm text-white">Trade Coach &amp; "Why Taken?" Autopsy</h2>
      <p class="text-slate-400">Select any closed trade on the left to inspect its A-D Trade Coach grade, coaching tips, fee drag, and entry candle snapshot.</p>
    </div>
  </div>
</section>

<!-- ======================== TAB 4: YOU VS AUTO-BOT ======================== -->
<section id="tab-4" class="hidden space-y-3">
  <div class="card p-4">
    <div class="flex flex-wrap items-center justify-between gap-2 mb-3">
      <div>
        <h2 class="font-bold text-sm text-white">You (Manual) vs. Auto-Bot Equity &amp; Expectancy</h2>
        <p class="text-[11px] text-slate-400">Cyan = Manual · Indigo = Auto-Bot · Slate = Combined</p>
      </div>
      <div id="grade-pills" class="flex gap-2"></div>
    </div>
    <canvas id="equity-canvas" class="w-full h-[240px] rounded-lg bg-slate-950/90 border border-slate-800"></canvas>
  </div>

  <div class="grid grid-cols-1 md:grid-cols-3 gap-3" id="scoreboard-cards"></div>

  <div class="grid grid-cols-1 lg:grid-cols-2 gap-3">
    <div class="card p-4">
      <h3 class="font-bold text-slate-100 mb-2 uppercase text-[11px] tracking-wider">Performance by Setup</h3>
      <div id="matrix-setup"></div>
    </div>
    <div class="card p-4">
      <h3 class="font-bold text-slate-100 mb-2 uppercase text-[11px] tracking-wider">Performance by Symbol</h3>
      <div id="matrix-symbol"></div>
    </div>
  </div>
</section>

</main>

<!-- EDIT STOP/TARGET MODAL -->
<div id="edit-modal" class="hidden fixed inset-0 z-50 bg-black/65 flex items-center justify-center p-4">
  <div class="card p-4 w-full max-w-sm space-y-3">
    <h3 class="font-bold text-white text-sm">Edit Stop / Target (<span id="em-sym"></span>)</h3>
    <input type="hidden" id="em-pid" />
    <div>
      <label class="text-[11px] text-slate-400">New Stop Price</label>
      <input id="em-stop" type="number" step="any" class="w-full mt-1 px-2 py-1.5 rounded bg-slate-900 border border-slate-700 text-white" />
    </div>
    <div>
      <label class="text-[11px] text-slate-400">New Target Price</label>
      <input id="em-target" type="number" step="any" class="w-full mt-1 px-2 py-1.5 rounded bg-slate-900 border border-slate-700 text-white" />
    </div>
    <div class="flex justify-end gap-2">
      <button onclick="closeEditModal()" class="px-3 py-1.5 rounded bg-slate-800 text-slate-300">Cancel</button>
      <button onclick="saveEditStops()" class="px-3 py-1.5 rounded bg-indigo-600 text-white font-bold">Save Bracket</button>
    </div>
  </div>
</div>

<script>
const BOOT = window.__WT_BOOT__;
const state = {{
  tab: 1,
  symbol: 'MES',
  side: 'LONG',
  barSize: '5m',
  overview: null,
  analytics: null,
  preview: null,
  selectedTradeId: null,
  hoverIdx: -1,
  slidersBuilt: false,
}};

function escHtml(s) {{
  return String(s ?? '').replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
}}
function fmtUsd(v) {{
  const n = Number(v || 0);
  return (n < 0 ? '-$' : '$') + Math.abs(n).toLocaleString(undefined, {{minimumFractionDigits:2, maximumFractionDigits:2}});
}}
function fmtPx(v, tick) {{
  if (v === null || v === undefined) return '--';
  const s = String(tick || 0.01);
  const nd = s.includes('.') ? Math.min(s.split('.')[1].length, 5) : 2;
  return Number(v).toLocaleString(undefined, {{minimumFractionDigits:nd, maximumFractionDigits:nd}});
}}
async function apiPost(path, body, _retried = false) {{
  const r = await fetch(path, {{
    method: 'POST',
    headers: {{'Content-Type': 'application/json', 'X-CSRF-Token': BOOT.csrf}},
    body: JSON.stringify(body || {{}}),
  }});
  if (r.status === 403 && !_retried) {{
    try {{
      const idx = await fetch('/');
      if (idx.ok) {{
        const m = (await idx.text()).match(/"csrf":[ ]*"([0-9a-f]+)"/);
        if (m && m[1]) {{
          BOOT.csrf = m[1];
          return await apiPost(path, body, true);
        }}
      }}
    }} catch (_) {{}}
  }}
  const data = await r.json();
  if (!r.ok && !data.decision) throw new Error(data.error || 'Request failed');
  return {{ok: r.ok, data}};
}}

function switchTab(n) {{
  state.tab = n;
  for (let i = 1; i <= 4; i++) {{
    document.getElementById('tab-' + i).classList.toggle('hidden', i !== n);
    document.getElementById('tab-btn-' + i).classList.toggle('active', i === n);
  }}
  if (n === 1) drawCandleChart();
  if (n === 4) loadAnalytics();
}}

function selectSymbol(sym) {{
  state.symbol = sym;
  state.hoverIdx = -1;
  fetchChart(sym);
  refreshPreview();
}}

async function fetchChart(sym) {{
  const r = await fetch('/api/chart?symbol=' + encodeURIComponent(sym) + '&bar_size=' + encodeURIComponent(state.barSize));
  if (!r.ok) return;
  const chart = await r.json();
  if (state.overview) state.overview.active_chart = chart;
  renderChartSection();
  refreshPreview();
}}

function setSide(s) {{
  state.side = s;
  const l = document.getElementById('side-long');
  const sh = document.getElementById('side-short');
  l.className = s === 'LONG' ? 'py-2 rounded-lg font-bold bg-emerald-600 text-white' : 'py-2 rounded-lg font-bold bg-slate-800 text-slate-300 border border-slate-700';
  sh.className = s === 'SHORT' ? 'py-2 rounded-lg font-bold bg-rose-600 text-white' : 'py-2 rounded-lg font-bold bg-slate-800 text-slate-300 border border-slate-700';
  refreshPreview();
}}

function setTargetR(r) {{
  document.getElementById('tk-tr').value = r;
  refreshPreview();
}}

function setBarSize(tf) {{
  state.barSize = tf;
  document.getElementById('tf-1m').className = tf === '1m' ? 'px-2 py-1 rounded bg-indigo-600 text-white text-[11px] font-semibold' : 'px-2 py-1 rounded bg-slate-800 text-slate-300 text-[11px] font-semibold';
  document.getElementById('tf-5m').className = tf === '5m' ? 'px-2 py-1 rounded bg-indigo-600 text-white text-[11px] font-semibold' : 'px-2 py-1 rounded bg-slate-800 text-slate-300 text-[11px] font-semibold';
  apiPost('/api/strategy/settings', {{bar_size: tf}}).then(() => fetchChart(state.symbol));
}}

function switchShortToMicroFuture() {{
  const alt = state.symbol === 'ETH' ? 'MET' : 'MBT';
  selectSymbol(alt);
}}

function ticketBody() {{
  return {{
    symbol: state.symbol,
    side: state.side,
    order_type: document.getElementById('tk-otype').value,
    limit_price: document.getElementById('tk-limit').value || null,
    stop_mode: document.getElementById('tk-smode').value,
    stop_value: document.getElementById('tk-sval').value,
    target_r: document.getElementById('tk-tr').value,
    leverage: document.getElementById('tk-lev').value,
    maker: document.getElementById('tk-maker').checked,
    quantity: document.getElementById('tk-qty').value || null,
    thesis_note: document.getElementById('tk-note').value,
  }};
}}

async function refreshPreview() {{
  const wl = state.overview ? state.overview.watchlist.find(x => x.symbol === state.symbol) : null;
  const isCrypto = wl && wl.asset_class === 'CRYPTO';
  document.getElementById('tk-crypto-opts').classList.toggle('hidden', !isCrypto);
  const showMicroHint = isCrypto && state.side === 'SHORT' && (state.symbol === 'BTC' || state.symbol === 'ETH');
  document.getElementById('tk-short-futures-hint').classList.toggle('hidden', !showMicroHint);
  document.getElementById('tk-micro-alt').textContent = state.symbol === 'ETH' ? 'MET' : 'MBT';

  try {{
    const {{data}} = await apiPost('/api/orders/preview', ticketBody());
    state.preview = data;
    document.getElementById('tk-venue').textContent = data.venue.replace(/_/g, ' ');
    const d = data.decision;
    const p = d.preview;
    const box = document.getElementById('tk-preview');
    const tick = wl ? wl.spec.min_tick : 0.01;
    let html = '';
    if (p) {{
      const feeCls = p.fee_warning ? 'text-rose-400 font-bold' : 'text-slate-300';
      html += `<div class="grid grid-cols-2 gap-x-2 gap-y-0.5">
        <span class="text-slate-400">Size / Risk:</span><span class="text-right font-semibold text-white">${{p.quantity}} · ${{fmtUsd(p.risk_usd)}} (1R)</span>
        <span class="text-slate-400">Entry / Stop:</span><span class="text-right font-mono">${{fmtPx(p.entry_price, tick)}} / <span class="text-rose-400">${{fmtPx(p.stop_price, tick)}}</span></span>
        <span class="text-slate-400">Target (${{p.reward_r}}R):</span><span class="text-right font-mono text-emerald-400">${{fmtPx(p.target_price, tick)}} (+${{fmtUsd(p.reward_usd)}})</span>
        <span class="text-slate-400">Notional / Eff. Lev:</span><span class="text-right">${{fmtUsd(p.notional_usd)}} (${{p.effective_leverage}}x)</span>
        <span class="text-slate-400">Margin / Liq:</span><span class="text-right">${{fmtUsd(p.initial_margin_usd)}} / ${{p.liquidation_price ? fmtPx(p.liquidation_price, tick) : 'Spot 1x'}}</span>
        <span class="text-slate-400">Est. Fees / Drag:</span><span class="text-right ${{feeCls}}">${{fmtUsd(p.round_trip_fee_usd)}} (${{p.fee_drag_pct_of_1r}}% of 1R)</span>
      </div>`;
    }}
    if (d.reasons && d.reasons.length) {{
      html += `<div class="mt-1.5 text-rose-400 font-semibold">${{d.reasons.map(escHtml).join('<br>')}}</div>`;
    }}
    if (d.warnings && d.warnings.length) {{
      html += `<div class="mt-1 text-amber-300">${{d.warnings.map(escHtml).join('<br>')}}</div>`;
    }}
    box.innerHTML = html || '<span class="text-slate-500">Waiting for quote...</span>';
    drawCandleChart();
  }} catch (e) {{}}
}}

async function submitOrder() {{
  const msg = document.getElementById('tk-msg');
  msg.textContent = 'Submitting...';
  msg.className = 'text-[11px] text-cyan-300';
  try {{
    const {{ok, data}} = await apiPost('/api/orders/submit', ticketBody());
    if (!ok) {{
      const rs = (data.decision && data.decision.reasons) ? data.decision.reasons.join('; ') : 'Rejected';
      msg.textContent = 'Blocked: ' + rs;
      msg.className = 'text-[11px] text-rose-400 font-semibold';
    }} else {{
      msg.textContent = 'Filled ' + data.position.symbol + ' ' + data.position.side + ' (' + data.position.quantity + ' @ ' + data.position.entry_price + ')';
      msg.className = 'text-[11px] text-emerald-400 font-semibold';
      document.getElementById('tk-note').value = '';
    }}
    await refreshOverview();
  }} catch (e) {{
    msg.textContent = e.message;
    msg.className = 'text-[11px] text-rose-400';
  }}
}}

async function posAction(pid, action, extra) {{
  try {{
    await apiPost('/api/positions/' + encodeURIComponent(pid) + '/action', Object.assign({{action}}, extra || {{}}));
    await refreshOverview();
  }} catch (e) {{
    alert(e.message);
  }}
}}

function openEditModal(pid, sym, stop, target) {{
  document.getElementById('em-pid').value = pid;
  document.getElementById('em-sym').textContent = sym;
  document.getElementById('em-stop').value = stop;
  document.getElementById('em-target').value = target;
  document.getElementById('edit-modal').classList.remove('hidden');
}}
function closeEditModal() {{ document.getElementById('edit-modal').classList.add('hidden'); }}
async function saveEditStops() {{
  const pid = document.getElementById('em-pid').value;
  await posAction(pid, 'edit_stops', {{
    stop_price: document.getElementById('em-stop').value,
    target_price: document.getElementById('em-target').value,
  }});
  closeEditModal();
}}

async function tapeAction(action, speed) {{
  await apiPost('/api/tape/action', {{symbol: state.symbol, action, speed}});
  await refreshOverview();
}}
async function toggleAutoBot() {{
  const cur = state.overview ? state.overview.auto_bot_enabled : true;
  await apiPost('/api/strategy/settings', {{auto_bot_enabled: !cur}});
  await refreshOverview();
}}
async function flattenAll() {{
  if (!confirm('Flatten all open weekend positions immediately?')) return;
  await apiPost('/api/session/flatten-all', {{}});
  await refreshOverview();
}}
async function resetWallet() {{
  if (!confirm('Start a fresh $10,000 virtual wallet epoch (flattens open positions)?')) return;
  await apiPost('/api/session/reset-wallet', {{flatten_open: true}});
  await refreshOverview();
}}

function buildSlidersOnce(st) {{
  if (state.slidersBuilt) return;
  state.slidersBuilt = true;
  const defs = [
    ['donchian_len', 'Donchian Length', 10, 40, 1],
    ['rvol_min', 'RVOL Min (x)', 1.0, 3.0, 0.1],
    ['adx_trend_min', 'Trend ADX Min', 15, 35, 1],
    ['adx_range_max', 'Range ADX Max', 12, 30, 1],
    ['rsi_low', 'RSI Oversold', 15, 35, 1],
    ['rsi_high', 'RSI Overbought', 65, 85, 1],
    ['pullback_atr', 'Pullback ATR Tol', 0.1, 1.0, 0.05],
    ['atr_stop_mult', 'Stop ATR Mult', 0.5, 3.0, 0.1],
    ['reward_r', 'Default Target R', 1.0, 4.0, 0.5],
  ];
  const host = document.getElementById('strategy-sliders');
  host.innerHTML = defs.map(([k, lbl, mn, mx, step]) => `
    <div>
      <div class="flex justify-between text-[11px] mb-0.5">
        <span class="text-slate-300">${{lbl}}</span>
        <span id="sl-val-${{k}}" class="text-cyan-300 font-bold">${{st[k]}}</span>
      </div>
      <input id="sl-${{k}}" type="range" min="${{mn}}" max="${{mx}}" step="${{step}}" value="${{st[k]}}"
        oninput="document.getElementById('sl-val-${{k}}').textContent=this.value"
        onchange="pushStrategySettings()" class="w-full accent-indigo-500" />
    </div>
  `).join('');
}}

async function pushStrategySettings() {{
  const payload = {{
    mtf_filter: document.getElementById('st-mtf').checked,
    bar_size: document.getElementById('st-barsize').value,
    modes: {{
      SQUEEZE_BREAKOUT: document.getElementById('mode-squeeze').value,
      TREND_PULLBACK: document.getElementById('mode-pullback').value,
      RANGE_REVERSION: document.getElementById('mode-range').value,
    }},
  }};
  ['donchian_len','rvol_min','adx_trend_min','adx_range_max','rsi_low','rsi_high','pullback_atr','atr_stop_mult','reward_r'].forEach(k => {{
    const el = document.getElementById('sl-' + k);
    if (el) payload[k] = Number(el.value);
  }});
  state.barSize = payload.bar_size;
  await apiPost('/api/strategy/settings', payload);
  await refreshOverview();
}}

// ---------------- RENDERING ----------------

function renderOverview(ov) {{
  state.overview = ov;
  const w = ov.wallet;

  const ibBadge = document.getElementById('badge-ibkr');
  ibBadge.title = (ov.ibkr_status_note ? ov.ibkr_status_note + ' — ' : '') + 'Click to force IBKR reconnect';
  if (ov.ibkr_connected && ov.ibkr_upstream_degraded) {{
    ibBadge.textContent = 'IBKR LINK LOST (1100) · RETRYING';
    ibBadge.className = 'pill cursor-pointer bg-amber-950 text-amber-300 border border-amber-500/40 hover:border-cyan-400';
  }} else if (ov.ibkr_connected && ov.ibkr_competing_session) {{
    ibBadge.textContent = 'IBKR PAPER · :' + ov.ibkr_port + ' (10197 MOBILE/WEB)';
    ibBadge.className = 'pill cursor-pointer bg-amber-950 text-amber-300 border border-amber-500/40 hover:border-cyan-400';
  }} else if (ov.ibkr_connected) {{
    ibBadge.textContent = 'IBKR PAPER · PORT ' + ov.ibkr_port;
    ibBadge.className = 'pill cursor-pointer bg-emerald-950 text-emerald-300 border border-emerald-500/40 hover:border-cyan-400';
  }} else {{
    ibBadge.textContent = 'IBKR OFFLINE · CLICK TO RECONNECT';
    ibBadge.className = 'pill cursor-pointer bg-amber-950 text-amber-300 border border-amber-500/40 hover:border-cyan-400';
  }}

  const gb = ov.globex;
  const gbBadge = document.getElementById('badge-globex');
  const mins = Math.floor(gb.seconds_to_change / 60);
  const hrs = Math.floor(mins / 60);
  const remM = mins % 60;
  gbBadge.textContent = gb.is_open
    ? ('GLOBEX LIVE · Close in ' + hrs + 'h ' + remM + 'm')
    : ('GLOBEX CLOSED · Open in ' + hrs + 'h ' + remM + 'm');

  document.getElementById('hdr-account').textContent = 'Account: ' + (ov.account_id || '--');
  document.getElementById('hdr-epoch').textContent = w.epoch;
  document.getElementById('hdr-free').textContent = fmtUsd(w.free_equity_usd);
  document.getElementById('hdr-1r').textContent = fmtUsd(w.allowed_risk_usd);
  document.getElementById('hdr-equity').textContent = fmtUsd(w.equity_usd);
  const sp = document.getElementById('hdr-sess-pnl');
  sp.textContent = (w.session_pnl_usd >= 0 ? '+' : '') + fmtUsd(w.session_pnl_usd);
  sp.className = 'text-sm font-bold ' + (w.session_pnl_usd >= 0 ? 'text-emerald-400' : 'text-rose-400');
  const ddAmt = Math.max(-w.session_pnl_usd, 0);
  document.getElementById('hdr-dd').textContent = fmtUsd(ddAmt) + ' / ' + fmtUsd(w.drawdown_limit_usd);

  const ab = document.getElementById('btn-autobot');
  ab.textContent = 'Auto-Bot: ' + (ov.auto_bot_enabled ? 'ON' : 'PAUSED');
  ab.className = ov.auto_bot_enabled
    ? 'px-3 py-1.5 rounded-lg font-semibold border border-indigo-500/40 bg-indigo-950/70 text-indigo-200'
    : 'px-3 py-1.5 rounded-lg font-semibold border border-amber-500/40 bg-amber-950/70 text-amber-200';

  const rb = document.getElementById('rollover-banner');
  if (ov.rollovers && ov.rollovers.length) {{
    rb.classList.remove('hidden');
    rb.innerHTML = '<b>Front-Month Volume Rollover Active:</b> ' + ov.rollovers.map(r =>
      `${{escHtml(r.root)}} rolled ahead to <b>${{escHtml(r.local_symbol)}}</b> (20-bar vol ${{r.vol20.toLocaleString()}} vs ${{escHtml(r.next_local_symbol)}} ${{r.next_vol20.toLocaleString()}})`
    ).join(' · ');
  }} else {{
    rb.classList.add('hidden');
  }}

  // Lead-Lag Strip
  const lls = document.getElementById('lead-lag-strip');
  lls.innerHTML = '<span class="text-slate-400 font-semibold uppercase tracking-wider">Lead-Lag:</span>' +
    (ov.lead_lag || []).map(l => {{
      const cls = l.bias === 'LONG' ? 'bg-emerald-950/80 text-emerald-300 border-emerald-500/30'
        : l.bias === 'SHORT' ? 'bg-rose-950/80 text-rose-300 border-rose-500/30'
        : 'bg-slate-900 text-slate-300 border-slate-700';
      return `<span class="px-2 py-0.5 rounded border ${{cls}}">${{escHtml(l.leader)}}→${{escHtml(l.follower)}}: <b>${{l.leader_change_15m_pct >= 0 ? '+' : ''}}${{l.leader_change_15m_pct}}%</b> vs ${{l.follower_change_15m_pct >= 0 ? '+' : ''}}${{l.follower_change_15m_pct}}% (r=${{l.correlation}})</span>`;
    }}).join('');

  // Tape bar
  const ftBtn = document.getElementById('btn-force-tape');
  ftBtn.textContent = ov.force_tape ? 'Tape: FORCED' : 'Tape: Auto';
  ftBtn.className = ov.force_tape
    ? 'px-2 py-0.5 rounded text-[11px] font-semibold bg-amber-900 text-amber-200 border border-amber-500/40'
    : 'px-2 py-0.5 rounded text-[11px] font-semibold bg-slate-800 text-slate-300 border border-slate-600';
  document.getElementById('tape-status').textContent = ov.tape
    ? `${{ov.tape.symbol}} · Bar ${{ov.tape.cursor + 1}}/${{ov.tape.total}} (${{ov.tape.playing ? ov.tape.speed + 'x' : 'Paused'}})`
    : 'No tape';

  renderWatchlist(ov.watchlist || []);
  renderChartSection();
  renderOpenPositions(ov.positions || []);
  renderStrategyTab(ov);
  renderBlotter();
}}

function renderWatchlist(list) {{
  const el = document.getElementById('watchlist-body');
  el.innerHTML = list.map(item => {{
    const q = item.quote;
    const active = item.symbol === state.symbol;
    const px = q ? fmtPx(q.last, item.spec.min_tick) : '--';
    const chgCls = item.chg_15m_pct >= 0 ? 'text-emerald-400' : 'text-rose-400';
    const trig = (item.triggered || []).length
      ? `<span class="pill bg-cyan-500/20 text-cyan-300 border border-cyan-500/40">${{item.triggered.length}} SIG</span>`
      : '';
    return `<div onclick="selectSymbol('${{item.symbol}}')" class="p-2 rounded-lg cursor-pointer border transition ${{active ? 'bg-indigo-950/80 border-cyan-400/70' : 'bg-slate-900/70 border-slate-800 hover:border-indigo-500/40'}}">
      <div class="flex items-center justify-between">
        <div class="flex items-center gap-1.5">
          <span class="font-bold text-white">${{escHtml(item.symbol)}}</span>
          <span class="text-[10px] text-slate-400">${{escHtml(item.local_symbol)}}</span>
          ${{item.rolled_ahead ? '<span class="text-[9px] px-1 rounded bg-amber-500/20 text-amber-300">ROLL</span>' : ''}}
          ${{trig}}
        </div>
        <span class="font-mono font-bold text-slate-100">${{px}}</span>
      </div>
      <div class="flex items-center justify-between mt-1 text-[10px] text-slate-400">
        <span>${{escHtml(item.venue_label)}}</span>
        <span class="${{chgCls}} font-semibold">${{item.chg_15m_pct >= 0 ? '+' : ''}}${{item.chg_15m_pct}}% (15m)</span>
      </div>
    </div>`;
  }}).join('');
}}

function renderChartSection() {{
  const ov = state.overview;
  if (!ov || !ov.active_chart) return;
  const ch = ov.active_chart;
  if (ch.symbol !== state.symbol) return;
  const wl = ov.watchlist.find(x => x.symbol === ch.symbol);
  const q = wl ? wl.quote : null;

  document.getElementById('chart-symbol').textContent = ch.symbol;
  document.getElementById('chart-contract').textContent = wl ? (wl.local_symbol + ' · ' + wl.exchange) : '--';
  document.getElementById('chart-price').textContent = q ? fmtPx(q.last, ch.min_tick) : '--';
  document.getElementById('chart-venue-pill').textContent = wl ? wl.venue_label : '--';

  const lv = ch.levels || {{}};
  const sn = ch.snapshot || {{}};
  document.getElementById('chart-legend').innerHTML = [
    `<span class="text-cyan-300">VWAP: ${{fmtPx(sn.vwap, ch.min_tick)}}</span>`,
    `<span class="text-amber-300">EMA9/21: ${{fmtPx(sn.ema9, ch.min_tick)}} / ${{fmtPx(sn.ema21, ch.min_tick)}}</span>`,
    `<span>ADX: <b>${{(sn.adx14||0).toFixed(1)}}</b></span>`,
    `<span>RSI: <b>${{(sn.rsi14||50).toFixed(1)}}</b></span>`,
    lv.ref_close ? `<span>CME Gap Ref: <b>${{fmtPx(lv.ref_close, ch.min_tick)}}</b> (${{lv.gap_pct >= 0 ? '+' : ''}}${{lv.gap_pct}}%)</span>` : '',
  ].filter(Boolean).join('');

  // Signal Anatomy
  document.getElementById('ana-sym').textContent = ch.symbol;
  document.getElementById('ana-mtf').textContent = '15m MTF: ' + (sn.mtf_bias || 'NEUTRAL');
  document.getElementById('signal-anatomy-grid').innerHTML = (ch.anatomies || []).map(a => {{
    const hdrCls = a.triggered ? 'border-cyan-400/70 bg-cyan-950/30' : 'border-slate-800 bg-slate-900/70';
    return `<div class="p-2.5 rounded-lg border ${{hdrCls}}">
      <div class="flex items-center justify-between mb-1.5">
        <span class="font-bold text-slate-100">${{escHtml(a.label)}}</span>
        <span class="pill ${{a.triggered ? 'bg-emerald-500/20 text-emerald-300' : 'bg-slate-800 text-slate-300'}}">${{a.direction}} · ${{a.score}}</span>
      </div>
      <div class="space-y-1">
        ${{a.conditions.map(c => `<div class="flex items-start justify-between gap-2 text-[11px]">
          <span class="${{c.passed ? 'text-emerald-400' : 'text-slate-400'}}">${{c.passed ? '✓' : '✗'}} ${{escHtml(c.name)}}</span>
          <span class="font-mono text-[10px] text-slate-300 shrink-0">${{escHtml(c.current_value)}} / ${{escHtml(c.target_value)}}</span>
        </div>`).join('')}}
      </div>
    </div>`;
  }}).join('');

  // Contract specs
  if (wl) {{
    const s = wl.spec;
    document.getElementById('spec-desc').textContent = s.description;
    document.getElementById('spec-body').innerHTML = s.asset_class === 'FUTURE'
      ? `<div><span class="text-slate-400">Multiplier:</span> <b>$${{s.multiplier}}/pt</b></div>
         <div><span class="text-slate-400">Tick / Val:</span> <b>${{s.min_tick}} / $${{s.tick_value_usd.toFixed(2)}}</b></div>
         <div><span class="text-slate-400">Init Margin:</span> <b>${{fmtUsd(s.initial_margin_usd)}}</b></div>
         <div><span class="text-slate-400">Fee / Side:</span> <b>${{fmtUsd(s.fee_per_side_usd)}}</b></div>`
      : `<div><span class="text-slate-400">Qty Step:</span> <b>${{s.qty_step}}</b></div>
         <div><span class="text-slate-400">Min Tick:</span> <b>${{s.min_tick}}</b></div>
         <div><span class="text-slate-400">PAXOS Spot:</span> <b>${{s.paxos_supported ? 'Live Long' : 'Local Sim'}}</b></div>
         <div><span class="text-slate-400">Fees M/T:</span> <b>0.12% / 0.26%</b></div>`;
    const imb = q ? q.imbalance : 0;
    document.getElementById('imb-label').textContent = 'Book Imbalance: ' + Math.round(imb * 100) + '%';
    const pct = Math.max(5, Math.min(95, 50 + imb * 45));
    const bar = document.getElementById('imb-bar');
    bar.style.width = pct + '%';
    bar.className = 'h-full transition-all ' + (imb >= 0 ? 'bg-emerald-400' : 'bg-rose-400');
  }}

  drawCandleChart();
}}

function drawCandleChart() {{
  const ov = state.overview;
  if (!ov || !ov.active_chart) return;
  const ch = ov.active_chart;
  const bars = ch.bars || [];
  const canvas = document.getElementById('candle-canvas');
  const dpr = window.devicePixelRatio || 1;
  const W = canvas.clientWidth || 720;
  const H = canvas.clientHeight || 340;
  if (canvas.width !== W * dpr || canvas.height !== H * dpr) {{
    canvas.width = W * dpr;
    canvas.height = H * dpr;
  }}
  const ctx = canvas.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);
  if (!bars.length) return;

  const padL = 10, padR = 64, padT = 14, padB = 22;
  const cw = W - padL - padR, cH = H - padT - padB;
  const ovy = ch.overlays || {{}};
  const lv = ch.levels || {{}};

  // Collect price range across visible bars + active bracket lines
  let lo = Infinity, hi = -Infinity;
  bars.forEach(b => {{ if (b.l < lo) lo = b.l; if (b.h > hi) hi = b.h; }});
  const openOnSym = (ov.positions || []).find(p => p.symbol === ch.symbol && (p.status === 'OPEN' || p.status === 'WORKING'));
  const prevP = (state.preview && state.preview.decision && state.preview.decision.preview && state.preview.decision.preview.symbol === ch.symbol)
    ? state.preview.decision.preview : null;
  const lines = [];
  if (openOnSym) {{
    lines.push({{px: openOnSym.entry_price, color: '#10b981', label: 'POS ENTRY'}});
    lines.push({{px: openOnSym.stop_price, color: '#f43f5e', label: 'POS STOP'}});
    lines.push({{px: openOnSym.target_price, color: '#22d3ee', label: 'POS TP'}});
  }} else if (prevP) {{
    lines.push({{px: prevP.entry_price, color: '#10b981', label: 'ENTRY'}});
    lines.push({{px: prevP.stop_price, color: '#f43f5e', label: 'STOP'}});
    lines.push({{px: prevP.target_price, color: '#22d3ee', label: 'TARGET'}});
  }}
  if (lv.ref_close) lines.push({{px: lv.ref_close, color: '#a855f7', label: 'CME GAP', dash: [4,4]}});
  if (lv.globex_open) lines.push({{px: lv.globex_open, color: '#64748b', label: 'GLOBEX', dash: [2,3]}});

  lines.forEach(l => {{
    if (l.px && Math.abs(l.px - bars[bars.length-1].c) / Math.max(bars[bars.length-1].c, 1) < 0.08) {{
      if (l.px < lo) lo = l.px;
      if (l.px > hi) hi = l.px;
    }}
  }});
  const pad = Math.max((hi - lo) * 0.08, ch.min_tick * 4);
  lo -= pad; hi += pad;
  const yOf = px => padT + (1 - (px - lo) / (hi - lo)) * cH;
  const stepX = cw / bars.length;

  // Grid & price axis
  ctx.strokeStyle = 'rgba(51,65,85,0.35)';
  ctx.fillStyle = '#94a3b8';
  ctx.font = '10px ui-monospace, monospace';
  for (let i = 0; i <= 4; i++) {{
    const px = lo + (hi - lo) * (i / 4);
    const y = yOf(px);
    ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(W - padR, y); ctx.stroke();
    ctx.fillText(fmtPx(px, ch.min_tick), W - padR + 5, y + 3);
  }}

  // Helper line plotter
  function plotSeries(arr, color, width, dash) {{
    if (!arr || !arr.length) return;
    ctx.save();
    ctx.strokeStyle = color; ctx.lineWidth = width;
    if (dash) ctx.setLineDash(dash);
    ctx.beginPath();
    let started = false;
    arr.forEach((v, i) => {{
      if (v === null || v === undefined) return;
      const x = padL + (i + 0.5) * stepX;
      const y = yOf(v);
      if (!started) {{ ctx.moveTo(x, y); started = true; }} else ctx.lineTo(x, y);
    }});
    ctx.stroke();
    ctx.restore();
  }}
  plotSeries(ovy.vwap_u1, 'rgba(34,211,238,0.28)', 1, [3,3]);
  plotSeries(ovy.vwap_l1, 'rgba(34,211,238,0.28)', 1, [3,3]);
  plotSeries(ovy.vwap_u2, 'rgba(99,102,241,0.30)', 1, [2,4]);
  plotSeries(ovy.vwap_l2, 'rgba(99,102,241,0.30)', 1, [2,4]);
  plotSeries(ovy.vwap, '#22d3ee', 1.5);
  plotSeries(ovy.ema9, '#f59e0b', 1.1);
  plotSeries(ovy.ema21, '#818cf8', 1.1);

  // Candlesticks
  const bw = Math.max(stepX * 0.65, 2);
  bars.forEach((b, i) => {{
    const x = padL + (i + 0.5) * stepX;
    const up = b.c >= b.o;
    ctx.strokeStyle = up ? '#10b981' : '#f43f5e';
    ctx.fillStyle = up ? '#10b981' : '#f43f5e';
    ctx.beginPath(); ctx.moveTo(x, yOf(b.h)); ctx.lineTo(x, yOf(b.l)); ctx.stroke();
    const top = yOf(Math.max(b.o, b.c));
    const bot = yOf(Math.min(b.o, b.c));
    ctx.fillRect(x - bw / 2, top, bw, Math.max(bot - top, 1.5));
  }});

  // Reference & Bracket Lines
  lines.forEach(l => {{
    const y = yOf(l.px);
    if (y < padT || y > H - padB) return;
    ctx.save();
    ctx.strokeStyle = l.color;
    ctx.lineWidth = 1.2;
    ctx.setLineDash(l.dash || [6, 3]);
    ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(W - padR, y); ctx.stroke();
    ctx.fillStyle = l.color;
    ctx.fillRect(W - padR + 2, y - 7, padR - 4, 14);
    ctx.fillStyle = '#020617';
    ctx.font = 'bold 9px ui-sans-serif, sans-serif';
    ctx.fillText(l.label, W - padR + 5, y + 3);
    ctx.restore();
  }});

  // Hover crosshair
  if (state.hoverIdx >= 0 && state.hoverIdx < bars.length) {{
    const x = padL + (state.hoverIdx + 0.5) * stepX;
    ctx.strokeStyle = 'rgba(226,232,240,0.35)';
    ctx.beginPath(); ctx.moveTo(x, padT); ctx.lineTo(x, H - padB); ctx.stroke();
  }}
}}

document.getElementById('candle-canvas').addEventListener('mousemove', e => {{
  const ov = state.overview;
  if (!ov || !ov.active_chart || !ov.active_chart.bars.length) return;
  const r = e.target.getBoundingClientRect();
  const x = e.clientX - r.left - 10;
  const cw = r.width - 74;
  const bars = ov.active_chart.bars;
  const idx = Math.max(0, Math.min(bars.length - 1, Math.floor((x / Math.max(cw, 1)) * bars.length)));
  state.hoverIdx = idx;
  const b = bars[idx];
  const d = new Date(b.t * 1000).toLocaleTimeString([], {{hour:'2-digit', minute:'2-digit'}});
  document.getElementById('chart-hover').textContent = `${{d}}  O:${{b.o}} H:${{b.h}} L:${{b.l}} C:${{b.c}}`;
  drawCandleChart();
}});

function renderOpenPositions(all) {{
  const open = all.filter(p => p.status === 'OPEN' || p.status === 'WORKING');
  document.getElementById('open-count').textContent = open.length + '/3 slots used';
  const tb = document.getElementById('open-positions-body');
  if (!open.length) {{
    tb.innerHTML = '<tr><td colspan="8" class="py-4 text-center text-slate-500">No open positions — click Buy Long / Sell Short or enable Auto-Bot.</td></tr>';
    return;
  }}
  tb.innerHTML = open.map(p => {{
    const upnl = p.unrealized_pnl_usd || 0;
    const cls = upnl >= 0 ? 'text-emerald-400' : 'text-rose-400';
    return `<tr class="border-b border-slate-800/70">
      <td class="py-2 pr-2 font-bold text-white">${{escHtml(p.symbol)}} <span class="text-[10px] text-slate-400">${{escHtml(p.local_symbol)}}</span></td>
      <td class="py-2 pr-2"><span class="pill ${{p.origin==='MANUAL' ? 'bg-cyan-950 text-cyan-300' : 'bg-indigo-950 text-indigo-300'}}">${{p.origin}}</span> <span class="text-[10px] text-slate-400">${{escHtml(p.venue_label)}}</span></td>
      <td class="py-2 pr-2 font-semibold ${{p.side==='LONG'?'text-emerald-400':'text-rose-400'}}">${{p.side}} · ${{p.quantity}} (${{p.leverage}}x)</td>
      <td class="py-2 pr-2 font-mono">${{p.entry_price}} → <b>${{p.last_price}}</b></td>
      <td class="py-2 pr-2 font-mono"><span class="text-rose-400">${{p.stop_price}}</span> / <span class="text-emerald-400">${{p.target_price}}</span></td>
      <td class="py-2 pr-2 font-bold ${{cls}}">${{(upnl>=0?'+':'') + fmtUsd(upnl)}} <span class="text-[10px] text-slate-400 font-normal">(-${{p.fees_usd.toFixed(2)}} fee)</span></td>
      <td class="py-2 pr-2 font-mono text-[11px]">${{p.mae_r.toFixed(2)}}R / +${{p.mfe_r.toFixed(2)}}R</td>
      <td class="py-2 flex flex-wrap gap-1">
        <button onclick="posAction('${{p.position_id}}','move_be')" class="px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-200">Move B/E</button>
        <button onclick="posAction('${{p.position_id}}','scale_half')" class="px-2 py-0.5 rounded bg-indigo-900/80 hover:bg-indigo-800 text-indigo-200">Scale 50%</button>
        <button onclick="openEditModal('${{p.position_id}}','${{p.symbol}}',${{p.stop_price}},${{p.target_price}})" class="px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-200">Edit S/T</button>
        <button onclick="posAction('${{p.position_id}}','reverse')" class="px-2 py-0.5 rounded bg-amber-900/80 hover:bg-amber-800 text-amber-200">Reverse</button>
        <button onclick="posAction('${{p.position_id}}','close')" class="px-2 py-0.5 rounded bg-rose-900/80 hover:bg-rose-800 text-rose-200">Flatten</button>
      </td>
    </tr>`;
  }}).join('');
}}

function renderStrategyTab(ov) {{
  const st = ov.settings;
  if (!st) return;
  buildSlidersOnce(st);
  document.getElementById('st-mtf').checked = !!st.mtf_filter;
  document.getElementById('st-barsize').value = st.bar_size;
  document.getElementById('mode-squeeze').value = st.modes.SQUEEZE_BREAKOUT;
  document.getElementById('mode-pullback').value = st.modes.TREND_PULLBACK;
  document.getElementById('mode-range').value = st.modes.RANGE_REVERSION;

  const tb = document.getElementById('decision-log-body');
  tb.innerHTML = (ov.decisions || []).map(d => `<tr class="border-b border-slate-800/70">
    <td class="py-1.5 pr-2 text-slate-400">${{new Date(d.ts).toLocaleTimeString()}}</td>
    <td class="py-1.5 pr-2 font-bold text-white">${{escHtml(d.symbol)}} (${{escHtml(d.direction)}})</td>
    <td class="py-1.5 pr-2">${{escHtml(d.origin)}} · ${{escHtml(d.setup)}}</td>
    <td class="py-1.5 pr-2"><span class="pill ${{d.approved ? 'bg-emerald-950 text-emerald-300' : 'bg-rose-950 text-rose-300'}}">${{d.approved ? 'APPROVED' : 'BLOCKED'}}</span></td>
    <td class="py-1.5 text-slate-300">${{escHtml((d.reasons||[]).join('; ') || (d.data && d.data.rationale) || 'OK')}}</td>
  </tr>`).join('');
}}

function renderBlotter() {{
  if (!state.overview) return;
  const f = document.getElementById('blotter-filter').value;
  let closed = (state.overview.positions || []).filter(p => p.status === 'CLOSED').slice().reverse();
  if (f !== 'ALL') closed = closed.filter(p => p.origin === f);
  const tb = document.getElementById('closed-trades-body');
  if (!closed.length) {{
    tb.innerHTML = '<tr><td colspan="7" class="py-6 text-center text-slate-500">No closed trades in this wallet epoch yet.</td></tr>';
    return;
  }}
  tb.innerHTML = closed.map(p => {{
    const pnl = p.realized_pnl_usd || 0;
    const gCls = p.coach_grade === 'A' ? 'bg-emerald-500/20 text-emerald-300'
      : p.coach_grade === 'B' ? 'bg-cyan-500/20 text-cyan-300'
      : p.coach_grade === 'C' ? 'bg-amber-500/20 text-amber-300'
      : 'bg-rose-500/20 text-rose-300';
    return `<tr onclick="inspectTrade('${{p.position_id}}')" class="border-b border-slate-800/70 cursor-pointer hover:bg-slate-800/40 ${{state.selectedTradeId===p.position_id ? 'bg-indigo-950/50' : ''}}">
      <td class="py-1.5 pr-2 text-slate-400">${{p.closed_at ? new Date(p.closed_at).toLocaleTimeString() : '--'}}</td>
      <td class="py-1.5 pr-2 font-bold text-white">${{escHtml(p.symbol)}} · <span class="${{p.side==='LONG'?'text-emerald-400':'text-rose-400'}}">${{p.side}}</span></td>
      <td class="py-1.5 pr-2">${{escHtml(p.origin)}} · ${{escHtml(p.setup_label)}}</td>
      <td class="py-1.5 pr-2 font-bold ${{pnl>=0?'text-emerald-400':'text-rose-400'}}">${{(pnl>=0?'+':'') + fmtUsd(pnl)}}</td>
      <td class="py-1.5 pr-2 font-mono">${{(p.realized_r||0).toFixed(2)}}R <span class="text-slate-400">(${{p.mae_r.toFixed(1)}}/+${{p.mfe_r.toFixed(1)}})</span></td>
      <td class="py-1.5 pr-2"><span class="pill ${{gCls}}">${{p.coach_grade || '--'}}</span></td>
      <td class="py-1.5 text-slate-300">${{escHtml(p.close_reason)}}</td>
    </tr>`;
  }}).join('');
  if (state.selectedTradeId) inspectTrade(state.selectedTradeId);
}}

function inspectTrade(pid) {{
  state.selectedTradeId = pid;
  const p = (state.overview.positions || []).find(x => x.position_id === pid);
  if (!p) return;
  const tips = JSON.parse(p.coach_tips_json || '[]');
  const bars = JSON.parse(p.entry_bars_json || '[]');
  const drawer = document.getElementById('coach-drawer');
  drawer.innerHTML = `
    <div class="flex items-center justify-between">
      <h2 class="font-bold text-sm text-white">${{escHtml(p.symbol)}} ${{escHtml(p.side)}} · Trade Coach Autopsy</h2>
      <span class="pill bg-indigo-500/20 text-cyan-300 text-xs">Grade ${{escHtml(p.coach_grade || '--')}} (${{p.coach_score || 0}}/100)</span>
    </div>
    <div class="grid grid-cols-2 gap-2 p-2.5 rounded-lg bg-slate-950/80 border border-slate-800">
      <div>Gross P&amp;L: <b>${{fmtUsd(p.gross_pnl_usd)}}</b></div>
      <div>Fees Paid: <b class="text-amber-300">-${{fmtUsd(p.fees_usd)}}</b></div>
      <div>Net P&amp;L: <b class="${{(p.realized_pnl_usd||0)>=0?'text-emerald-400':'text-rose-400'}}">${{fmtUsd(p.realized_pnl_usd)}}</b></div>
      <div>R-Multiple: <b>${{(p.realized_r||0).toFixed(2)}}R</b></div>
      <div>Entry → Exit: <b>${{p.entry_price}} → ${{p.close_price}}</b></div>
      <div>MAE / MFE: <b>${{p.mae_r.toFixed(2)}}R / +${{p.mfe_r.toFixed(2)}}R</b></div>
    </div>
    <div class="p-2.5 rounded-lg bg-slate-900/90 border border-slate-800 space-y-1">
      <div class="font-bold text-slate-200">Coach Feedback</div>
      ${{tips.map(t => `<div class="text-[11px] text-slate-300">${{escHtml(t)}}</div>`).join('') || '<div class="text-slate-500">No coach notes</div>'}}
    </div>
    <div class="p-2.5 rounded-lg bg-slate-900/90 border border-slate-800">
      <div class="font-bold text-slate-200 mb-1">Rationale / Thesis</div>
      <div class="text-slate-300">${{escHtml(p.thesis_note || p.rationale || p.setup_label)}}</div>
    </div>
    <canvas id="mini-entry-canvas" class="w-full h-[140px] rounded-lg bg-slate-950 border border-slate-800"></canvas>
  `;
  if (bars.length) {{
    const c = document.getElementById('mini-entry-canvas');
    c.width = c.clientWidth || 380; c.height = 140;
    const ctx = c.getContext('2d');
    const lo = Math.min(...bars.map(b => b.l));
    const hi = Math.max(...bars.map(b => b.h));
    const rng = Math.max(hi - lo, 1e-6);
    const sx = (c.width - 16) / bars.length;
    bars.forEach((b, i) => {{
      const x = 8 + (i + 0.5) * sx;
      const yH = 10 + (1 - (b.h - lo) / rng) * 120;
      const yL = 10 + (1 - (b.l - lo) / rng) * 120;
      const yO = 10 + (1 - (b.o - lo) / rng) * 120;
      const yC = 10 + (1 - (b.c - lo) / rng) * 120;
      ctx.strokeStyle = b.c >= b.o ? '#10b981' : '#f43f5e';
      ctx.fillStyle = ctx.strokeStyle;
      ctx.beginPath(); ctx.moveTo(x, yH); ctx.lineTo(x, yL); ctx.stroke();
      ctx.fillRect(x - sx * 0.3, Math.min(yO, yC), Math.max(sx * 0.6, 2), Math.max(Math.abs(yO - yC), 1.5));
    }});
  }}
}}

async function loadAnalytics() {{
  const r = await fetch('/api/analytics');
  if (!r.ok) return;
  const res = await r.json();
  const a = res.analytics;
  state.analytics = a;

  const gp = document.getElementById('grade-pills');
  gp.innerHTML = ['A','B','C','D'].map(g => `<span class="pill bg-slate-900 border border-slate-700 text-slate-200">${{g}}: <b>${{a.grades[g] || 0}}</b></span>`).join('');

  const cards = [
    ['You (Manual)', a.manual, 'border-cyan-500/40 text-cyan-300'],
    ['Auto-Bot', a.auto, 'border-indigo-500/40 text-indigo-300'],
    ['Combined Epoch #' + a.epoch, a.overall, 'border-slate-700 text-white'],
  ];
  document.getElementById('scoreboard-cards').innerHTML = cards.map(([title, s, cls]) => `
    <div class="card p-3 border ${{cls.split(' ')[0]}}">
      <div class="font-bold text-sm ${{cls.split(' ')[1]}} mb-2">${{title}}</div>
      <div class="grid grid-cols-3 gap-2 text-[11px]">
        <div><div class="text-slate-400">Trades</div><b>${{s.trades}} (${{s.win_rate}}% W)</b></div>
        <div><div class="text-slate-400">Net P&amp;L</div><b class="${{s.net_pnl_usd>=0?'text-emerald-400':'text-rose-400'}}">${{fmtUsd(s.net_pnl_usd)}}</b></div>
        <div><div class="text-slate-400">Expectancy</div><b>${{s.expectancy_r}}R</b></div>
        <div><div class="text-slate-400">Profit Factor</div><b>${{s.profit_factor !== null && s.profit_factor !== undefined ? s.profit_factor : (s.wins > 0 ? '∞' : '--')}}</b></div>
        <div><div class="text-slate-400">Fees / Drag</div><b>${{fmtUsd(s.fees_usd)}} (${{s.fee_drag_pct}}%)</b></div>
        <div><div class="text-slate-400">Coach Avg</div><b>${{s.avg_coach_score ?? '--'}}</b></div>
      </div>
    </div>
  `).join('');

  const renderMatrix = (obj) => {{
    const entries = Object.entries(obj || {{}});
    if (!entries.length) return '<div class="text-slate-500 py-3">No closed trades yet.</div>';
    return `<table class="w-full text-left"><thead><tr class="text-[10px] uppercase text-slate-400 border-b border-slate-800">
      <th class="py-1">Key</th><th class="py-1">Trades</th><th class="py-1">Win%</th><th class="py-1">Net P&amp;L</th><th class="py-1">Exp R</th>
    </tr></thead><tbody>${{entries.map(([k, s]) => `<tr class="border-b border-slate-800/60">
      <td class="py-1 font-semibold text-white">${{escHtml(k)}}</td>
      <td class="py-1">${{s.trades}}</td>
      <td class="py-1">${{s.win_rate}}%</td>
      <td class="py-1 font-bold ${{s.net_pnl_usd>=0?'text-emerald-400':'text-rose-400'}}">${{fmtUsd(s.net_pnl_usd)}}</td>
      <td class="py-1">${{s.expectancy_r}}R</td>
    </tr>`).join('')}}</tbody></table>`;
  }};
  document.getElementById('matrix-setup').innerHTML = renderMatrix(a.by_setup);
  document.getElementById('matrix-symbol').innerHTML = renderMatrix(a.by_symbol);

  drawEquityCurves(a.curves);
}}

function drawEquityCurves(curves) {{
  const c = document.getElementById('equity-canvas');
  c.width = c.clientWidth || 900; c.height = 240;
  const ctx = c.getContext('2d');
  ctx.clearRect(0, 0, c.width, c.height);
  const allPts = [0, ...(curves.ALL||[]).map(x=>x.pnl), ...(curves.MANUAL||[]).map(x=>x.pnl), ...(curves.AUTO||[]).map(x=>x.pnl)];
  const lo = Math.min(...allPts) - 25, hi = Math.max(...allPts) + 25;
  const zeroY = 16 + (1 - (0 - lo) / (hi - lo)) * (c.height - 32);
  ctx.strokeStyle = 'rgba(148,163,184,0.35)';
  ctx.beginPath(); ctx.moveTo(20, zeroY); ctx.lineTo(c.width - 20, zeroY); ctx.stroke();

  const drawSeries = (pts, color) => {{
    if (!pts || !pts.length) return;
    const ys = [0, ...pts.map(p => p.pnl)];
    ctx.strokeStyle = color; ctx.lineWidth = 2.2;
    ctx.beginPath();
    ys.forEach((v, i) => {{
      const x = 20 + (i / Math.max(ys.length - 1, 1)) * (c.width - 40);
      const y = 16 + (1 - (v - lo) / (hi - lo)) * (c.height - 32);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    }});
    ctx.stroke();
  }};
  drawSeries(curves.ALL, '#94a3b8');
  drawSeries(curves.AUTO, '#6366f1');
  drawSeries(curves.MANUAL, '#22d3ee');
}}

async function reconnectIbkr() {{
  const ibBadge = document.getElementById('badge-ibkr');
  ibBadge.textContent = 'RECONNECTING...';
  try {{
    await apiPost('/api/session/reconnect', {{}});
  }} catch (_) {{}}
  await refreshOverview();
}}

async function refreshOverview() {{
  const r = await fetch('/api/overview');
  if (r.ok) renderOverview(await r.json());
}}

(function boot() {{
  refreshOverview().then(() => refreshPreview());
  let es = null;
  function connectStream() {{
    es = new EventSource('/api/stream');
    es.onmessage = e => {{
      try {{ renderOverview(JSON.parse(e.data)); }} catch (_) {{}}
    }};
    es.onerror = () => {{
      if (es && es.readyState === 2) {{
        setTimeout(connectStream, 3000);
      }}
    }};
  }}
  connectStream();
  setInterval(() => {{
    if (!es || es.readyState !== 1) refreshOverview();
  }}, 5000);
}})();
</script>
</body>
</html>
"""
