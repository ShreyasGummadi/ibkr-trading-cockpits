"""Dynamic S&P 500 / Nasdaq-100 market-wide watchlist & option liquidity scanner."""

from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from .config import TradingConfig
from .indicators import compute_rvol
from .models import CatalystSummary, DirectionBias, WatchlistCandidate
from .news_catalyst import NewsCatalystService

ET_TZ = ZoneInfo("America/New_York")


def load_liquid_universe(cfg: TradingConfig) -> set[str]:
    path = cfg.resolve_path(cfg.watchlist.universe_path)
    if not path.exists():
        return {"AAPL", "MSFT", "NVDA", "AMZN", "META", "GOOGL", "TSLA", "AMD", "NFLX", "AVGO"}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {str(s).upper() for s in data.get("symbols", [])}


def option_liquidity_ok(
    cfg: TradingConfig,
    bid_ask_spread_pct: float,
    bid_ask_spread_abs: float,
    mid_price: float,
    open_interest: int,
    option_volume: int,
) -> bool:
    """Enforce option chain liquidity thresholds before admitting a symbol."""
    if mid_price < 2.0:
        spread_ok = bid_ask_spread_abs <= cfg.watchlist.max_sub2_option_spread_abs
    else:
        spread_ok = bid_ask_spread_pct <= cfg.watchlist.max_option_spread_pct

    depth_ok = (
        open_interest >= cfg.watchlist.min_option_open_interest
        or option_volume >= cfg.watchlist.min_option_volume
    )
    return spread_ok and depth_ok


def offline_demo_watchlist() -> list[WatchlistCandidate]:
    """Deterministic sample watchlist for offline diagnostics and verification."""
    return [
        WatchlistCandidate(
            symbol="SPY",
            pinned=True,
            last_price=602.45,
            gap_pct=0.42,
            rvol=1.35,
            catalyst_score=4.2,
            catalyst_bias=DirectionBias.BULLISH,
            top_headline="Broad US index futures hold gains ahead of session mid-day",
            option_spread_pct=0.65,
            atm_open_interest=48500,
            option_volume=112000,
            composite_score=99.0,
        ),
        WatchlistCandidate(
            symbol="QQQ",
            pinned=True,
            last_price=521.80,
            gap_pct=0.58,
            rvol=1.42,
            catalyst_score=4.5,
            catalyst_bias=DirectionBias.BULLISH,
            top_headline="Mega-cap tech leads Nasdaq-100 breadth higher",
            option_spread_pct=0.72,
            atm_open_interest=36200,
            option_volume=84500,
            composite_score=98.0,
        ),
        WatchlistCandidate(
            symbol="NVDA",
            pinned=False,
            last_price=144.20,
            gap_pct=3.15,
            rvol=2.45,
            catalyst_score=8.4,
            catalyst_bias=DirectionBias.BULLISH,
            top_headline="NVDA raises guidance on strong data-center GPU demand",
            option_spread_pct=1.10,
            atm_open_interest=24100,
            option_volume=63200,
            composite_score=14.0,
        ),
        WatchlistCandidate(
            symbol="AMD",
            pinned=False,
            last_price=141.60,
            gap_pct=2.40,
            rvol=2.05,
            catalyst_score=6.8,
            catalyst_bias=DirectionBias.BULLISH,
            top_headline="AMD announces new enterprise AI accelerator partnership",
            option_spread_pct=1.45,
            atm_open_interest=11800,
            option_volume=29400,
            composite_score=11.25,
        ),
        WatchlistCandidate(
            symbol="TSLA",
            pinned=False,
            last_price=368.90,
            gap_pct=-2.25,
            rvol=1.92,
            catalyst_score=7.1,
            catalyst_bias=DirectionBias.BEARISH,
            top_headline="TSLA faces delivery margin warning in European analyst downgrade",
            option_spread_pct=1.32,
            atm_open_interest=19400,
            option_volume=51000,
            composite_score=11.27,
        ),
        WatchlistCandidate(
            symbol="PLTR",
            pinned=False,
            last_price=72.40,
            gap_pct=4.10,
            rvol=2.75,
            catalyst_score=7.9,
            catalyst_bias=DirectionBias.BULLISH,
            top_headline="PLTR wins defense AI platform contract expansion",
            option_spread_pct=1.85,
            atm_open_interest=9600,
            option_volume=22100,
            composite_score=14.75,
        ),
    ]


class DynamicWatchlistScanner:
    """Pins SPY/QQQ and fills up to 10 dynamic S&P 500 / Nasdaq-100 catalyst movers."""

    def __init__(self, cfg: TradingConfig, catalyst_svc: NewsCatalystService | None = None) -> None:
        self.cfg = cfg
        self.universe = load_liquid_universe(cfg)
        self.catalyst_svc = catalyst_svc or NewsCatalystService(cfg)

    async def build_watchlist(
        self, ibkr_client, now_et: datetime | None = None
    ) -> list[WatchlistCandidate]:
        ref = now_et or datetime.now(ET_TZ)
        pinned = [s.upper() for s in self.cfg.watchlist.pinned_symbols]

        scanner_hits = await ibkr_client.run_market_scanners()
        dynamic_pool = [s for s in scanner_hits if s in self.universe and s not in pinned]
        # Supplement with top liquid names if scanner returned fewer than 10
        if len(dynamic_pool) < 12:
            for fallback_sym in sorted(self.universe):
                if fallback_sym not in pinned and fallback_sym not in dynamic_pool:
                    dynamic_pool.append(fallback_sym)
                if len(dynamic_pool) >= 20:
                    break

        all_to_check = pinned + dynamic_pool[:18]
        catalysts: dict[str, CatalystSummary] = await self.catalyst_svc.collect_catalysts(
            all_to_check, now_et=ref
        )

        pinned_candidates: list[WatchlistCandidate] = []
        dynamic_candidates: list[WatchlistCandidate] = []

        for sym in all_to_check:
            is_pinned = sym in pinned
            try:
                bars = await ibkr_client.fetch_intraday_bars(sym, bar_size="5 mins", duration="2 D")
            except Exception:
                continue
            if len(bars) < 5:
                continue

            last_price = bars[-1].close
            if last_price < self.cfg.watchlist.min_underlying_price:
                continue

            # Approximate previous session close from earliest bar of prior day if available
            latest_date = bars[-1].timestamp.date()
            prior_bars = [b for b in bars if b.timestamp.date() < latest_date]
            prev_close = prior_bars[-1].close if prior_bars else bars[0].open
            gap_pct = ((last_price - prev_close) / prev_close) * 100.0 if prev_close > 0 else 0.0
            rvol = compute_rvol(bars, 20)

            cat = catalysts.get(sym) or CatalystSummary(
                symbol=sym,
                score=0.0,
                bias=DirectionBias.NEUTRAL,
                top_headline="No recent catalyst",
                event_count=0,
            )

            if not is_pinned:
                if (
                    rvol < self.cfg.watchlist.min_rvol
                    and abs(gap_pct) < self.cfg.watchlist.min_gap_pct
                    and cat.score < 3.0
                ):
                    continue

            # Validate ATM option liquidity
            target_dte = 1 if is_pinned else self.cfg.dte.stock_min_dte
            exp_approx = (ref.date()).strftime("%Y%m%d")
            # Fetch quotes using nearest valid expiry discovered via IBKR
            from .strategy_engine import select_valid_expirations

            # Query option params cleanly through fetch_option_chain_quotes helper
            try:
                stock_exp_quotes = await ibkr_client.fetch_option_chain_quotes(
                    sym,
                    underlying_price=last_price,
                    valid_expirations=self._candidate_expiry_dates(ref, is_pinned),
                    rights=("C",),
                    strike_band_pct=0.03,
                    allow_delayed_fallback=(ibkr_client.market_data_type == 3),
                )
            except Exception:
                stock_exp_quotes = []

            if not stock_exp_quotes:
                if is_pinned:
                    pinned_candidates.append(
                        WatchlistCandidate(
                            symbol=sym,
                            pinned=True,
                            last_price=round(last_price, 2),
                            gap_pct=round(gap_pct, 2),
                            rvol=rvol,
                            catalyst_score=cat.score,
                            catalyst_bias=cat.bias,
                            top_headline=cat.top_headline,
                            option_spread_pct=0.0,
                            atm_open_interest=0,
                            option_volume=0,
                            composite_score=99.0 if sym == "SPY" else 98.0,
                        )
                    )
                continue

            atm_q = min(stock_exp_quotes, key=lambda q: abs(q.strike - last_price))
            if not is_pinned and not option_liquidity_ok(
                self.cfg,
                atm_q.spread_pct,
                atm_q.spread_abs,
                atm_q.mid,
                atm_q.open_interest,
                atm_q.volume,
            ):
                continue

            comp = round(rvol * 2.0 + abs(gap_pct) + cat.score, 2)
            cand = WatchlistCandidate(
                symbol=sym,
                pinned=is_pinned,
                last_price=round(last_price, 2),
                gap_pct=round(gap_pct, 2),
                rvol=rvol,
                catalyst_score=cat.score,
                catalyst_bias=cat.bias,
                top_headline=cat.top_headline,
                option_spread_pct=atm_q.spread_pct,
                atm_open_interest=atm_q.open_interest,
                option_volume=atm_q.volume,
                composite_score=99.0 if sym == "SPY" else (98.0 if is_pinned else comp),
            )
            if is_pinned:
                pinned_candidates.append(cand)
            else:
                dynamic_candidates.append(cand)

        dynamic_candidates.sort(key=lambda c: c.composite_score, reverse=True)
        slots_for_dynamic = max(0, self.cfg.watchlist.max_total_symbols - len(pinned_candidates))
        return pinned_candidates + dynamic_candidates[:slots_for_dynamic]

    def _candidate_expiry_dates(self, ref: datetime, is_index: bool) -> list[str]:
        from datetime import timedelta

        min_d = 0 if is_index else self.cfg.dte.stock_min_dte
        max_d = self.cfg.dte.index_max_dte if is_index else self.cfg.dte.stock_max_dte
        return [(ref.date() + timedelta(days=d)).strftime("%Y%m%d") for d in range(min_d, max_d + 1)]
